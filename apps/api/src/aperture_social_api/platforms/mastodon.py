"""Mastodon. No developer app to set up: the install registers its own OAuth
client on each instance the first time someone connects an account there."""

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
    classify,
    send,
)

SCOPES = "read:accounts read:statuses write:statuses write:media"
# Mastodon honours an Idempotency-Key for one hour; stay well inside it.
IDEMPOTENCY_WINDOW = timedelta(minutes=50)


def redirect_uri(public_url: str) -> str:
    return f"{public_url}/connect/mastodon/callback"


async def register_app(
    http: httpx.AsyncClient, instance: str, app_name: str, public_url: str
) -> tuple[str, str]:
    """Register an OAuth client on the instance. Returns (client_id, client_secret)."""
    response = await http.post(
        f"{instance}/api/v1/apps",
        json={
            "client_name": app_name,
            "redirect_uris": [redirect_uri(public_url)],
            "scopes": SCOPES,
        },
    )
    if not response.is_success:
        raise PublishError(f"{instance} would not register the app (HTTP {response.status_code})")
    body = response.json()
    return body["client_id"], body["client_secret"]


def authorize_url(instance: str, client_id: str, public_url: str, state: str) -> str:
    query = urlencode(
        {
            "client_id": client_id,
            "redirect_uri": redirect_uri(public_url),
            "response_type": "code",
            "scope": SCOPES,
            "state": state,
        }
    )
    return f"{instance}/oauth/authorize?{query}"


async def exchange_code(
    http: httpx.AsyncClient,
    instance: str,
    client_id: str,
    client_secret: str,
    public_url: str,
    code: str,
) -> str:
    response = await http.post(
        f"{instance}/oauth/token",
        data={
            "grant_type": "authorization_code",
            "code": code,
            "client_id": client_id,
            "client_secret": client_secret,
            "redirect_uri": redirect_uri(public_url),
            "scope": SCOPES,
        },
    )
    if not response.is_success:
        raise PublishError(f"{instance} refused the sign-in (HTTP {response.status_code})")
    return response.json()["access_token"]


async def identify(http: httpx.AsyncClient, instance: str, token: str) -> Identity:
    response = await http.get(
        f"{instance}/api/v1/accounts/verify_credentials",
        headers={"Authorization": f"Bearer {token}"},
    )
    classify(response, "Checking the Mastodon account")
    body = response.json()
    host = instance.removeprefix("https://")
    return Identity(
        remote_id=str(body["id"]),
        handle=f"@{body['username']}@{host}",
        display_name=body.get("display_name") or body["username"],
        service_url=instance,
    )


class MastodonAdapter:
    platform = "mastodon"
    max_length = 500  # the default; instances may allow more
    needs_image = False
    image_types: tuple[str, ...] = ()  # images are not built for Mastodon yet
    max_image_bytes = 0

    def new_idempotency_key(self) -> str:
        return uuid.uuid4().hex

    async def publish(
        self, http: httpx.AsyncClient, account: AccountContext, post: Content, key: str
    ) -> Published:
        request = http.build_request(
            "POST",
            f"{account.service_url}/api/v1/statuses",
            headers={
                "Authorization": f"Bearer {account.credentials['access_token']}",
                "Idempotency-Key": key,
            },
            json={"status": post.text},
        )
        body = (await send(http, request, "Posting to Mastodon")).json()
        return Published(remote_id=str(body["id"]), remote_url=body.get("url") or "")

    async def reconcile(
        self,
        http: httpx.AsyncClient,
        account: AccountContext,
        post: Content,
        key: str,
        attempted_at: datetime,
    ) -> Published | None:
        # Within the window, repeating the request with the same key returns
        # the original status if it exists and creates it if it does not:
        # exactly one post either way.
        if datetime.now(UTC) - attempted_at < IDEMPOTENCY_WINDOW:
            return await self.publish(http, account, post, key)
        # Too late for the key to protect us. Do not guess.
        raise PublishError(
            "The first attempt had no clear result and it is too late to repeat it safely. "
            "Check the account before posting again."
        )

    def _auth(self, account: AccountContext) -> dict[str, str]:
        return {"Authorization": f"Bearer {account.credentials['access_token']}"}

    async def exists(
        self, http: httpx.AsyncClient, account: AccountContext, remote_id: str, key: str
    ) -> bool:
        try:
            response = await http.get(
                f"{account.service_url}/api/v1/statuses/{remote_id}", headers=self._auth(account)
            )
        except httpx.HTTPError as exc:
            raise AmbiguousError(f"Checking Mastodon: {type(exc).__name__}") from exc
        if response.status_code == 404:
            return False
        classify(response, "Checking Mastodon")
        return True

    async def delete(
        self, http: httpx.AsyncClient, account: AccountContext, remote_id: str, key: str
    ) -> None:
        try:
            response = await http.delete(
                f"{account.service_url}/api/v1/statuses/{remote_id}", headers=self._auth(account)
            )
        except httpx.HTTPError as exc:
            raise AmbiguousError(f"Deleting from Mastodon: {type(exc).__name__}") from exc
        if response.status_code != 404:
            classify(response, "Deleting from Mastodon")
