"""Instagram and Facebook Pages, through one Meta developer app that the
installing organisation registers itself.

Sign-in is Facebook Login for Business: a login configuration in the Meta app
names the permissions, and the person chooses which Pages and Instagram
accounts to share. Each Page comes back with its own token, which does not
expire and also works for the Instagram account linked to that Page.

Meta offers no idempotency key, so an attempt with an unknown outcome is
resolved by looking for the post in the account's recent posts."""

import asyncio
import os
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

VERSION = os.environ.get("META_GRAPH_VERSION", "v27.0")
GRAPH = f"https://graph.facebook.com/{VERSION}"
DIALOG = f"https://www.facebook.com/{VERSION}/dialog/oauth"

# A just-published post can take a moment to show up in listings.
SETTLE = timedelta(minutes=2)
CLOCK_SKEW = timedelta(minutes=1)
POLL_SECONDS = 5.0
POLL_TRIES = 12


def redirect_uri(public_url: str) -> str:
    return f"{public_url}/connect/meta/callback"


def authorize_url(app_id: str, config_id: str, public_url: str, state: str) -> str:
    query = urlencode(
        {
            "client_id": app_id,
            "redirect_uri": redirect_uri(public_url),
            "state": state,
            # The configuration replaces `scope`; these two ask for a code.
            "config_id": config_id,
            "response_type": "code",
            "override_default_response_type": "true",
        }
    )
    return f"{DIALOG}?{query}"


# --- errors ---------------------------------------------------------------------


def _error(response: httpx.Response) -> dict:
    try:
        return response.json().get("error") or {}
    except ValueError:
        return {}


def _gone(response: httpx.Response) -> bool:
    """Meta's answer for an object that no longer exists."""
    error = _error(response)
    return error.get("code") == 100 and error.get("error_subcode") == 33


def check(response: httpx.Response, what: str) -> None:
    """Turn a Graph API error into the right outcome. 2xx returns normally."""
    if response.is_success:
        return
    error = _error(response)
    detail = f"{what}: {error.get('message') or response.text[:300]}"
    if error.get("code") in (102, 190):  # the token is invalid, expired or revoked
        raise ReauthRequired(detail)
    if response.status_code >= 500 or error.get("code") in (1, 2):  # Meta's own failure
        raise AmbiguousError(detail)
    raise PublishError(detail)


def _auth(account: AccountContext) -> dict[str, str]:
    return {"Authorization": f"Bearer {account.credentials['access_token']}"}


async def _read(http: httpx.AsyncClient, url: str, what: str, **kwargs) -> httpx.Response:
    try:
        return await http.get(url, **kwargs)
    except httpx.HTTPError as exc:
        raise AmbiguousError(f"{what}: {type(exc).__name__}") from exc


async def _prepare(http: httpx.AsyncClient, what: str, url: str, **kwargs) -> dict:
    """A step that creates nothing anyone can see. If it fails, nothing was posted."""
    try:
        response = await http.post(url, **kwargs)
        check(response, what)
    except ReauthRequired:
        raise
    except (httpx.HTTPError, AmbiguousError) as exc:
        reason = str(exc) or type(exc).__name__
        raise PublishError(f"{what}: {reason}. Nothing was posted.") from exc
    return response.json()


async def _write(http: httpx.AsyncClient, what: str, url: str, **kwargs) -> dict:
    """The step that makes the post visible. A dropped connection is ambiguous."""
    try:
        response = await http.post(url, **kwargs)
    except httpx.ConnectError as exc:
        raise PublishError(f"{what}: could not connect ({exc})") from exc  # nothing was sent
    except httpx.HTTPError as exc:
        raise AmbiguousError(f"{what}: {type(exc).__name__}") from exc
    check(response, what)
    return response.json()


# --- connecting -----------------------------------------------------------------


async def exchange_code(
    http: httpx.AsyncClient, app_id: str, app_secret: str, public_url: str, code: str
) -> str:
    """Trade the sign-in code for a long-lived user token."""
    app = {"client_id": app_id, "client_secret": app_secret}
    response = await http.get(
        f"{GRAPH}/oauth/access_token",
        params={**app, "redirect_uri": redirect_uri(public_url), "code": code},
    )
    check(response, "Signing in to Meta")
    # Page tokens only last if they come from a long-lived user token.
    response = await http.get(
        f"{GRAPH}/oauth/access_token",
        params={
            **app,
            "grant_type": "fb_exchange_token",
            "fb_exchange_token": response.json()["access_token"],
        },
    )
    check(response, "Signing in to Meta")
    return response.json()["access_token"]


async def shared_accounts(
    http: httpx.AsyncClient, user_token: str
) -> list[tuple[str, Identity, dict]]:
    """Every Page the person shared, and the Instagram account linked to each,
    as (platform, identity, credentials to store)."""
    found: list[tuple[str, Identity, dict]] = []
    after = None
    for _ in range(10):
        params = {
            "fields": "id,name,access_token,instagram_business_account{id,username,name}",
            "limit": "100",
        }
        if after:
            params["after"] = after
        response = await http.get(
            f"{GRAPH}/me/accounts",
            params=params,
            headers={"Authorization": f"Bearer {user_token}"},
        )
        check(response, "Listing the Pages shared with the app")
        body = response.json()
        for page in body.get("data", []):
            token = page.get("access_token")
            if not token:
                continue
            found.append(
                (
                    "facebook",
                    Identity(
                        remote_id=page["id"],
                        handle=page["name"],
                        display_name=page["name"],
                        service_url="https://www.facebook.com",
                    ),
                    {"access_token": token},
                )
            )
            if instagram := page.get("instagram_business_account"):
                username = instagram.get("username") or instagram["id"]
                found.append(
                    (
                        "instagram",
                        Identity(
                            remote_id=instagram["id"],
                            handle=f"@{username}",
                            display_name=instagram.get("name") or username,
                            service_url="https://www.instagram.com",
                        ),
                        {"access_token": token, "page_id": page["id"]},
                    )
                )
        after = (body.get("paging") or {}).get("cursors", {}).get("after")
        if not after or not (body.get("paging") or {}).get("next"):
            break
    return found


# --- adapters -------------------------------------------------------------------


def _when(value: str) -> datetime:
    return datetime.strptime(value, "%Y-%m-%dT%H:%M:%S%z")


class _GraphAdapter:
    name = ""
    listing = ""  # edge listing the account's recent posts
    text_field = ""
    time_field = ""
    link_field = ""

    def new_idempotency_key(self) -> str:
        return uuid.uuid4().hex  # Meta takes no key; this only fills the column

    def _fallback_url(self, account: AccountContext, remote_id: str) -> str:
        raise NotImplementedError

    async def _published(
        self, http: httpx.AsyncClient, account: AccountContext, remote_id: str
    ) -> Published:
        """The post is up. Failing to learn its link must not undo that."""
        url = ""
        try:
            response = await http.get(
                f"{GRAPH}/{remote_id}", params={"fields": self.link_field}, headers=_auth(account)
            )
            if response.is_success:
                url = response.json().get(self.link_field) or ""
        except (httpx.HTTPError, ValueError):
            pass
        return Published(remote_id=remote_id, remote_url=url or self._fallback_url(account, remote_id))

    async def reconcile(
        self,
        http: httpx.AsyncClient,
        account: AccountContext,
        post: Content,
        key: str,
        attempted_at: datetime,
    ) -> Published | None:
        if datetime.now(UTC) - attempted_at < SETTLE:
            raise AmbiguousError(f"Waiting before checking {self.name}")
        what = f"Checking {self.name}"
        response = await _read(
            http,
            f"{GRAPH}/{account.remote_id}/{self.listing}",
            what,
            params={
                "fields": f"id,{self.text_field},{self.time_field},{self.link_field}",
                "limit": "10",
            },
            headers=_auth(account),
        )
        try:
            check(response, what)
        except PublishError as exc:  # could not look: still unknown, not "absent"
            raise AmbiguousError(str(exc)) from exc
        for item in response.json().get("data", []):
            same_text = (item.get(self.text_field) or "").strip() == post.text.strip()
            if same_text and _when(item[self.time_field]) >= attempted_at - CLOCK_SKEW:
                return Published(
                    remote_id=item["id"],
                    remote_url=item.get(self.link_field) or self._fallback_url(account, item["id"]),
                )
        return None

    async def exists(
        self, http: httpx.AsyncClient, account: AccountContext, remote_id: str, key: str
    ) -> bool:
        what = f"Checking {self.name}"
        response = await _read(
            http, f"{GRAPH}/{remote_id}", what, params={"fields": "id"}, headers=_auth(account)
        )
        if _gone(response):
            return False
        check(response, what)
        return True

    async def delete(
        self, http: httpx.AsyncClient, account: AccountContext, remote_id: str, key: str
    ) -> None:
        what = f"Deleting from {self.name}"
        try:
            response = await http.delete(f"{GRAPH}/{remote_id}", headers=_auth(account))
        except httpx.HTTPError as exc:
            raise AmbiguousError(f"{what}: {type(exc).__name__}") from exc
        if not _gone(response):
            check(response, what)


class InstagramAdapter(_GraphAdapter):
    platform = "instagram"
    name = "Instagram"
    max_length = 2200
    needs_image = True
    image_types = ("image/jpeg",)
    max_image_bytes = 8_000_000
    listing, text_field, time_field, link_field = "media", "caption", "timestamp", "permalink"

    def _fallback_url(self, account: AccountContext, remote_id: str) -> str:
        return f"https://www.instagram.com/{account.handle.lstrip('@')}/"

    async def publish(
        self, http: httpx.AsyncClient, account: AccountContext, post: Content, key: str
    ) -> Published:
        if post.image is None:
            raise PublishError("Instagram posts need an image")
        auth = _auth(account)

        # 1. A container: Instagram downloads the image and checks it.
        fields = {"image_url": await post.image.url(), "caption": post.text}
        if post.image.alt:
            fields["alt_text"] = post.image.alt
        container = (
            await _prepare(
                http,
                "Preparing the Instagram post",
                f"{GRAPH}/{account.remote_id}/media",
                data=fields,
                headers=auth,
            )
        )["id"]

        # 2. Wait until it is ready. Images usually are at once.
        for attempt in range(POLL_TRIES):
            try:
                response = await http.get(
                    f"{GRAPH}/{container}",
                    params={"fields": "status_code,status"},
                    headers=auth,
                )
                state = response.json() if response.is_success else {}
            except (httpx.HTTPError, ValueError):
                state = {}  # nothing is posted yet; ask again
            code = state.get("status_code")
            if code == "FINISHED":
                break
            if code in ("ERROR", "EXPIRED"):
                raise PublishError(f"Instagram rejected the image: {state.get('status') or code}")
            if attempt < POLL_TRIES - 1:
                await asyncio.sleep(POLL_SECONDS)
        else:
            raise PublishError("Instagram took too long to process the image. Nothing was posted.")

        # 3. Publish it.
        published = await _write(
            http,
            "Posting to Instagram",
            f"{GRAPH}/{account.remote_id}/media_publish",
            data={"creation_id": container},
            headers=auth,
        )
        return await self._published(http, account, published["id"])


class FacebookAdapter(_GraphAdapter):
    platform = "facebook"
    name = "Facebook"
    max_length = 5000  # this app's own ceiling; Facebook allows far more
    needs_image = False
    image_types = ("image/jpeg", "image/png")
    max_image_bytes = 8_000_000
    listing, text_field, time_field, link_field = "feed", "message", "created_time", "permalink_url"

    def _fallback_url(self, account: AccountContext, remote_id: str) -> str:
        return f"https://www.facebook.com/{remote_id}"

    async def publish(
        self, http: httpx.AsyncClient, account: AccountContext, post: Content, key: str
    ) -> Published:
        auth = _auth(account)
        body: dict = {"message": post.text}
        if post.image:
            # Upload the photo unpublished, then attach it to the post, so the
            # post is the only thing that ever appears on the Page.
            fields = {"url": await post.image.url(), "published": "false"}
            if post.image.alt:
                fields["alt_text_custom"] = post.image.alt
            photo = await _prepare(
                http,
                "Uploading the image to Facebook",
                f"{GRAPH}/{account.remote_id}/photos",
                data=fields,
                headers=auth,
            )
            body["attached_media"] = [{"media_fbid": photo["id"]}]
        published = await _write(
            http, "Posting to Facebook", f"{GRAPH}/{account.remote_id}/feed", json=body, headers=auth
        )
        return await self._published(http, account, published["id"])
