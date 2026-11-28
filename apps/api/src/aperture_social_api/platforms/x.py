"""X, through a developer app the installing organisation registers itself.

Sign-in is OAuth 2.0 with PKCE as a confidential client. Access tokens last
about two hours; the refresh token is replaced each time it is used, so it is
refreshed and stored under a lock on the account (see publishing.refresh).

X bills per request and offers no idempotency key. An attempt with an unknown
outcome is resolved by reading the account's own recent posts, which X bills
at its lowest rate."""

import base64
import hashlib
import html
import re
import secrets
import time
import uuid
from datetime import UTC, datetime, timedelta
from urllib.parse import urlencode

import httpx

from .base import (
    AccountContext,
    AmbiguousError,
    Content,
    Identity,
    Published,
    PublishError,
    ReauthRequired,
)

API = "https://api.x.com/2"
AUTHORIZE = "https://x.com/i/oauth2/authorize"
SCOPES = "tweet.read tweet.write users.read media.write offline.access"

# What X charges, in US dollars (docs.x.com/x-api/getting-started/pricing).
PRICE_POST = 0.015
PRICE_POST_WITH_LINK = 0.20

SETTLE = timedelta(minutes=2)  # a new post can take a moment to show in listings
CLOCK_SKEW = timedelta(minutes=1)
REFRESH_BEFORE = 300  # seconds of life below which a token is replaced

_URL = re.compile(r"https?://\S+")
_LINK_LENGTH = 23  # every link counts the same, whatever its length


def redirect_uri(public_url: str) -> str:
    return f"{public_url}/connect/x/callback"


def new_verifier() -> str:
    return secrets.token_urlsafe(64)


def authorize_url(client_id: str, public_url: str, state: str, verifier: str) -> str:
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest())
    query = urlencode(
        {
            "response_type": "code",
            "client_id": client_id,
            "redirect_uri": redirect_uri(public_url),
            "scope": SCOPES,
            "state": state,
            "code_challenge": challenge.decode().rstrip("="),
            "code_challenge_method": "S256",
        }
    )
    return f"{AUTHORIZE}?{query}"


def weighted_length(text: str) -> int:
    """Length as X counts it: a link is 23, and most characters outside
    Latin scripts (emoji, CJK) count double."""

    def weight(char: str) -> int:
        code = ord(char)
        single = code <= 4351 or 8192 <= code <= 8205 or 8208 <= code <= 8223 or 8242 <= code <= 8247
        return 1 if single else 2

    links = _URL.findall(text)
    return len(links) * _LINK_LENGTH + sum(weight(c) for c in _URL.sub("", text))


# --- errors ---------------------------------------------------------------------


def _detail(response: httpx.Response) -> str:
    try:
        body = response.json()
    except ValueError:
        return response.text[:300]
    first = (body.get("errors") or [{}])[0]
    return (
        body.get("detail")
        or first.get("detail")
        or first.get("message")
        or body.get("error_description")
        or body.get("title")
        or response.text[:300]
    )


def check(response: httpx.Response, what: str) -> None:
    """Turn an X API error into the right outcome. 2xx returns normally."""
    if response.is_success:
        return
    message = f"{what}: {_detail(response)} (HTTP {response.status_code})"
    if response.status_code == 401:
        raise ReauthRequired(message)
    if response.status_code >= 500:
        raise AmbiguousError(message)
    # Everything else is a refusal: duplicate text, no credits, rate limit.
    raise PublishError(message)


def _auth(account: AccountContext) -> dict[str, str]:
    return {"Authorization": f"Bearer {account.credentials['access_token']}"}


# --- tokens ---------------------------------------------------------------------


def _credentials(body: dict) -> dict:
    return {
        "access_token": body["access_token"],
        "refresh_token": body.get("refresh_token", ""),
        "expires_at": time.time() + float(body.get("expires_in", 7200)),
    }


async def exchange_code(
    http: httpx.AsyncClient,
    client_id: str,
    client_secret: str,
    public_url: str,
    code: str,
    verifier: str,
) -> dict:
    response = await http.post(
        f"{API}/oauth2/token",
        auth=(client_id, client_secret),
        data={
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": redirect_uri(public_url),
            "code_verifier": verifier,
        },
    )
    if not response.is_success:
        raise PublishError(f"X refused the sign-in: {_detail(response)}")
    credentials = _credentials(response.json())
    if not credentials["refresh_token"]:
        raise PublishError("X did not issue a refresh token. Check the app's permissions.")
    return credentials


async def identify(http: httpx.AsyncClient, access_token: str) -> Identity:
    response = await http.get(
        f"{API}/users/me", headers={"Authorization": f"Bearer {access_token}"}
    )
    check(response, "Checking the X account")
    user = response.json()["data"]
    return Identity(
        remote_id=user["id"],
        handle=f"@{user['username']}",
        display_name=user.get("name") or user["username"],
        service_url="https://x.com",
    )


# --- adapter --------------------------------------------------------------------


class XAdapter:
    platform = "x"
    max_length = 280
    needs_image = False
    image_types = ("image/jpeg", "image/png")
    max_image_bytes = 5_000_000
    # Needed to refresh tokens; publishing loads them into AccountContext.app.
    app_secrets = ("x-client-id", "x-client-secret")

    def new_idempotency_key(self) -> str:
        return uuid.uuid4().hex  # X takes no key; this only fills the column

    def length(self, text: str) -> int:
        return weighted_length(text)

    def stale(self, credentials: dict) -> bool:
        return credentials.get("expires_at", 0) < time.time() + REFRESH_BEFORE

    async def refresh(self, http: httpx.AsyncClient, account: AccountContext) -> None:
        """Replace the tokens. The caller holds a lock on the account and stores
        the result before anything else can use the old refresh token."""
        try:
            response = await http.post(
                f"{API}/oauth2/token",
                auth=(account.app["x-client-id"], account.app["x-client-secret"]),
                data={
                    "grant_type": "refresh_token",
                    "refresh_token": account.credentials["refresh_token"],
                },
            )
        except httpx.HTTPError as exc:
            raise PublishError(f"Could not reach X to sign in ({type(exc).__name__})") from exc
        if response.status_code in (400, 401):
            raise ReauthRequired(f"X no longer accepts the stored sign-in: {_detail(response)}")
        check(response, "Signing in to X")
        account.credentials = _credentials(response.json())
        account.credentials_changed = True

    def _url(self, account: AccountContext, remote_id: str) -> str:
        return f"https://x.com/{account.handle.lstrip('@')}/status/{remote_id}"

    async def publish(
        self, http: httpx.AsyncClient, account: AccountContext, post: Content, key: str
    ) -> Published:
        body: dict = {"text": post.text}
        if post.image:
            body["media"] = {"media_ids": [await self._upload(http, account, post)]}
        try:
            response = await http.post(f"{API}/tweets", json=body, headers=_auth(account))
        except httpx.ConnectError as exc:
            raise PublishError(f"Posting to X: could not connect ({exc})") from exc
        except httpx.HTTPError as exc:
            raise AmbiguousError(f"Posting to X: {type(exc).__name__}") from exc
        check(response, "Posting to X")
        remote_id = response.json()["data"]["id"]
        return Published(remote_id=remote_id, remote_url=self._url(account, remote_id))

    async def _upload(self, http: httpx.AsyncClient, account: AccountContext, post: Content) -> str:
        """An uploaded image is invisible until a post uses it, so a failure
        here means nothing was posted."""
        image = post.image
        try:
            response = await http.post(
                f"{API}/media/upload",
                headers=_auth(account),
                data={"media_category": "tweet_image"},
                files={"media": ("image", await image.load(), image.content_type)},
            )
            check(response, "Uploading the image to X")
        except ReauthRequired:
            raise
        except (httpx.HTTPError, AmbiguousError) as exc:
            reason = str(exc) or type(exc).__name__
            raise PublishError(f"Could not upload the image to X ({reason})") from exc
        media_id = response.json()["data"]["id"]
        if image.alt:
            try:  # a missing description must not stop the post
                await http.post(
                    f"{API}/media/metadata",
                    headers=_auth(account),
                    json={"id": media_id, "metadata": {"alt_text": {"text": image.alt}}},
                )
            except httpx.HTTPError:
                pass
        return media_id

    async def reconcile(
        self,
        http: httpx.AsyncClient,
        account: AccountContext,
        post: Content,
        key: str,
        attempted_at: datetime,
    ) -> Published | None:
        if datetime.now(UTC) - attempted_at < SETTLE:
            raise AmbiguousError("Waiting before checking X")
        try:
            response = await http.get(
                f"{API}/users/{account.remote_id}/tweets",
                params={"max_results": "5", "tweet.fields": "created_at", "exclude": "retweets"},
                headers=_auth(account),
            )
            check(response, "Checking X")
        except (httpx.HTTPError, PublishError) as exc:  # could not look: still unknown
            raise AmbiguousError(f"Checking X: {exc}") from exc

        def plain(value: str) -> str:
            # X rewrites links and escapes a few characters in what it returns.
            return _URL.sub("URL", html.unescape(value)).strip()

        for item in response.json().get("data") or []:
            created = datetime.fromisoformat(item["created_at"].replace("Z", "+00:00"))
            same_text = plain(item.get("text", "")) == plain(post.text)
            if same_text and created >= attempted_at - CLOCK_SKEW:
                return Published(remote_id=item["id"], remote_url=self._url(account, item["id"]))
        return None

    async def exists(
        self, http: httpx.AsyncClient, account: AccountContext, remote_id: str, key: str
    ) -> bool:
        try:
            response = await http.get(f"{API}/tweets/{remote_id}", headers=_auth(account))
        except httpx.HTTPError as exc:
            raise AmbiguousError(f"Checking X: {type(exc).__name__}") from exc
        if response.status_code == 404:
            return False
        check(response, "Checking X")
        body = response.json()
        if body.get("data"):
            return True
        # A missing post comes back as 200 with an error in place of the data.
        if any("resource-not-found" in (e.get("type") or "") for e in body.get("errors") or []):
            return False
        raise AmbiguousError("Checking X: the answer was not clear")

    async def delete(
        self, http: httpx.AsyncClient, account: AccountContext, remote_id: str, key: str
    ) -> None:
        try:
            response = await http.delete(f"{API}/tweets/{remote_id}", headers=_auth(account))
        except httpx.HTTPError as exc:
            raise AmbiguousError(f"Deleting from X: {type(exc).__name__}") from exc
        if response.status_code != 404:
            check(response, "Deleting from X")
