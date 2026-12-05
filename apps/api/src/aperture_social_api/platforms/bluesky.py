"""Bluesky, through an app password. OAuth is not possible here: it needs a
client metadata document that Bluesky can fetch without signing in, and
everything in this app sits behind IAP."""

import base64
import json
import re
import secrets
import time
from datetime import UTC, datetime

import httpx

from . import preview
from .base import (
    AccountContext,
    AmbiguousError,
    Content,
    Identity,
    Published,
    PublishError,
    ReauthRequired,
    classify,
    send,
)

DEFAULT_SERVICE = "https://bsky.social"
COLLECTION = "app.bsky.feed.post"
_TID_ALPHABET = "234567abcdefghijklmnopqrstuvwxyz"
_URL = re.compile(rb"https?://[^\s<>\"')\]]+")


def new_tid() -> str:
    """A record key in AT Protocol's TID format: 53 bits of microsecond time
    and 10 random bits, base32-sortable, 13 characters."""
    value = (int(time.time() * 1_000_000) << 10) | secrets.randbits(10)
    return "".join(_TID_ALPHABET[(value >> shift) & 31] for shift in range(60, -1, -5))


def _jwt_expiry(token: str) -> float:
    try:
        payload = token.split(".")[1]
        return float(json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))["exp"])
    except (IndexError, KeyError, ValueError):
        return 0.0


def link_facets(text: str) -> list[dict]:
    """Bluesky only makes a link clickable if the post says where it is, in bytes."""
    facets = []
    for match in _URL.finditer(text.encode()):
        url = match.group().rstrip(b".,;:!?")
        facets.append(
            {
                "index": {"byteStart": match.start(), "byteEnd": match.start() + len(url)},
                "features": [{"$type": "app.bsky.richtext.facet#link", "uri": url.decode()}],
            }
        )
    return facets


async def connect(
    http: httpx.AsyncClient, service: str, identifier: str, app_password: str
) -> tuple[Identity, dict]:
    """Sign in with an app password. Returns the identity and credentials to store."""
    response = await http.post(
        f"{service}/xrpc/com.atproto.server.createSession",
        json={"identifier": identifier.lstrip("@"), "password": app_password},
    )
    if response.status_code in (400, 401):
        raise PublishError("Bluesky did not accept that handle and app password")
    classify(response, "Signing in to Bluesky")
    body = response.json()
    identity = Identity(
        remote_id=body["did"],
        handle=f"@{body['handle']}",
        display_name=body["handle"],
        service_url=service,
    )
    credentials = {
        "access_jwt": body["accessJwt"],
        "refresh_jwt": body["refreshJwt"],
        # Kept so a session can be re-created when the refresh token expires.
        "app_password": app_password,
    }
    return identity, credentials


class BlueskyAdapter:
    platform = "bluesky"
    max_length = 300
    needs_image = False
    image_types = ("image/jpeg", "image/png")
    max_image_bytes = 1_000_000  # the size Bluesky's image record accepts

    def new_idempotency_key(self) -> str:
        return new_tid()

    async def _ensure_session(self, http: httpx.AsyncClient, account: AccountContext) -> str:
        """A usable access token: the stored one, a refreshed one, or a new session."""
        creds = account.credentials
        if _jwt_expiry(creds["access_jwt"]) > time.time() + 60:
            return creds["access_jwt"]

        if _jwt_expiry(creds["refresh_jwt"]) > time.time() + 60:
            response = await http.post(
                f"{account.service_url}/xrpc/com.atproto.server.refreshSession",
                headers={"Authorization": f"Bearer {creds['refresh_jwt']}"},
            )
            if response.is_success:
                body = response.json()
                creds["access_jwt"], creds["refresh_jwt"] = body["accessJwt"], body["refreshJwt"]
                account.credentials_changed = True
                return creds["access_jwt"]

        response = await http.post(
            f"{account.service_url}/xrpc/com.atproto.server.createSession",
            json={"identifier": account.remote_id, "password": creds["app_password"]},
        )
        if response.status_code in (400, 401):
            raise ReauthRequired("Bluesky no longer accepts the stored app password")
        classify(response, "Signing in to Bluesky")
        body = response.json()
        creds["access_jwt"], creds["refresh_jwt"] = body["accessJwt"], body["refreshJwt"]
        account.credentials_changed = True
        return creds["access_jwt"]

    def _published(self, account: AccountContext, key: str) -> Published:
        return Published(
            remote_id=f"at://{account.remote_id}/{COLLECTION}/{key}",
            remote_url=f"https://bsky.app/profile/{account.handle.lstrip('@')}/post/{key}",
        )

    async def publish(
        self, http: httpx.AsyncClient, account: AccountContext, post: Content, key: str
    ) -> Published:
        try:
            token = await self._ensure_session(http, account)
        except httpx.HTTPError as exc:
            raise PublishError(f"Could not reach Bluesky to sign in ({type(exc).__name__})") from exc

        record: dict = {
            "$type": COLLECTION,
            "text": post.text,
            "createdAt": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
        }
        if facets := link_facets(post.text):
            record["facets"] = facets
        if post.image:
            # An uploaded image is invisible until a post refers to it, so a
            # failure here means nothing was posted.
            try:
                uploaded = await http.post(
                    f"{account.service_url}/xrpc/com.atproto.repo.uploadBlob",
                    headers={
                        "Authorization": f"Bearer {token}",
                        "Content-Type": post.image.content_type,
                    },
                    content=await post.image.load(),
                )
                classify(uploaded, "Uploading the image to Bluesky")
            except (httpx.HTTPError, AmbiguousError) as exc:
                raise PublishError(f"Could not upload the image to Bluesky ({exc})") from exc
            record["embed"] = {
                "$type": "app.bsky.embed.images",
                "images": [{"alt": post.image.alt, "image": uploaded.json()["blob"]}],
            }
        elif facets:
            # Bluesky builds no preview for a link: the sender supplies it. A
            # page that cannot be read leaves a plain link, never a failed post.
            link = facets[0]["features"][0]["uri"]
            if found := await preview.card(http, link, self.max_image_bytes):
                external: dict = {"uri": link, "title": found.title, "description": found.description}
                if found.image:
                    try:
                        thumb = await http.post(
                            f"{account.service_url}/xrpc/com.atproto.repo.uploadBlob",
                            headers={"Authorization": f"Bearer {token}", "Content-Type": found.image_type},
                            content=found.image,
                        )
                        if thumb.is_success:
                            external["thumb"] = thumb.json()["blob"]
                    except (httpx.HTTPError, KeyError, ValueError):
                        pass
                record["embed"] = {"$type": "app.bsky.embed.external", "external": external}

        # The record key is ours and fixed before the first attempt, so a
        # repeat can only ever collide with the first, never add a second post.
        request = http.build_request(
            "POST",
            f"{account.service_url}/xrpc/com.atproto.repo.createRecord",
            headers={"Authorization": f"Bearer {token}"},
            json={"repo": account.remote_id, "collection": COLLECTION, "rkey": key, "record": record},
        )
        await send(http, request, "Posting to Bluesky")
        return self._published(account, key)

    async def reconcile(
        self,
        http: httpx.AsyncClient,
        account: AccountContext,
        post: Content,
        key: str,
        attempted_at: datetime,
    ) -> Published | None:
        return self._published(account, key) if await self.exists(http, account, "", key) else None

    async def exists(
        self, http: httpx.AsyncClient, account: AccountContext, remote_id: str, key: str
    ) -> bool:
        # The record key is the idempotency key; reading a record needs no sign-in.
        try:
            response = await http.get(
                f"{account.service_url}/xrpc/com.atproto.repo.getRecord",
                params={"repo": account.remote_id, "collection": COLLECTION, "rkey": key},
            )
        except httpx.HTTPError as exc:
            raise AmbiguousError(f"Checking Bluesky: {type(exc).__name__}") from exc
        if response.is_success:
            return True
        if response.status_code == 400 and "RecordNotFound" in response.text:
            return False
        raise AmbiguousError(f"Checking Bluesky: HTTP {response.status_code}")

    async def delete(
        self, http: httpx.AsyncClient, account: AccountContext, remote_id: str, key: str
    ) -> None:
        try:
            token = await self._ensure_session(http, account)
            response = await http.post(
                f"{account.service_url}/xrpc/com.atproto.repo.deleteRecord",
                headers={"Authorization": f"Bearer {token}"},
                json={"repo": account.remote_id, "collection": COLLECTION, "rkey": key},
            )
        except httpx.HTTPError as exc:
            raise AmbiguousError(f"Deleting from Bluesky: {type(exc).__name__}") from exc
        # Deleting a record that is already gone succeeds on Bluesky.
        classify(response, "Deleting from Bluesky")
