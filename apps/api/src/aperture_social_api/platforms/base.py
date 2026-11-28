"""What every network adapter provides, and how it reports outcomes."""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Protocol

import httpx


class PublishError(Exception):
    """The platform refused. Nothing was published; a person may fix and retry."""


class ReauthRequired(PublishError):
    """The stored credentials no longer work; the account must be reconnected."""


class AmbiguousError(Exception):
    """The outcome is unknown (timeout, dropped connection, server error).
    The post may or may not exist, so it must be reconciled, never resent blind."""


@dataclass(frozen=True)
class Identity:
    remote_id: str
    handle: str
    display_name: str
    service_url: str


@dataclass(frozen=True)
class Published:
    remote_id: str
    remote_url: str


@dataclass(frozen=True)
class Image:
    """A post's image. Networks take it one of two ways, both fetched only
    when asked: Instagram and Facebook download it from `url()`, a link that
    works for a few minutes; the others are sent the bytes from `load()`."""

    content_type: str
    size: int
    alt: str
    url: Callable[[], Awaitable[str]]
    load: Callable[[], Awaitable[bytes]]


@dataclass(frozen=True)
class Content:
    text: str
    image: Image | None = None


@dataclass
class AccountContext:
    """An account as an adapter sees it. Adapters that refresh tokens update
    `credentials` and set `credentials_changed`; the caller stores them."""

    service_url: str
    remote_id: str
    handle: str
    credentials: dict[str, Any]
    credentials_changed: bool = field(default=False)
    # The installer's developer app credentials, for adapters that name any.
    app: dict[str, str] = field(default_factory=dict)


class Adapter(Protocol):
    platform: str
    max_length: int
    needs_image: bool  # Instagram has no text-only posts
    image_types: tuple[str, ...]  # empty: this adapter cannot attach images
    max_image_bytes: int

    def new_idempotency_key(self) -> str:
        """Chosen before the first attempt and reused for every repeat."""
        ...

    async def publish(
        self, http: httpx.AsyncClient, account: AccountContext, post: Content, key: str
    ) -> Published: ...

    async def reconcile(
        self,
        http: httpx.AsyncClient,
        account: AccountContext,
        post: Content,
        key: str,
        attempted_at: datetime,
    ) -> Published | None:
        """After an ambiguous attempt: the post if it exists, None if it
        definitely does not. Raises AmbiguousError if still unknown."""
        ...

    async def exists(
        self, http: httpx.AsyncClient, account: AccountContext, remote_id: str, key: str
    ) -> bool:
        """Whether a published post is still on the network."""
        ...

    async def delete(
        self, http: httpx.AsyncClient, account: AccountContext, remote_id: str, key: str
    ) -> None:
        """Remove a published post from the network. Already gone counts as done."""
        ...


def classify(response: httpx.Response, what: str) -> None:
    """Turn an HTTP error into the right outcome. 2xx returns normally."""
    if response.is_success:
        return
    detail = response.text[:300]
    if response.status_code in (401, 403):
        raise ReauthRequired(f"{what}: the network rejected the stored credentials ({detail})")
    if response.status_code == 429 or response.status_code >= 500:
        raise AmbiguousError(f"{what}: HTTP {response.status_code} ({detail})")
    raise PublishError(f"{what}: HTTP {response.status_code} ({detail})")


async def send(http: httpx.AsyncClient, request: httpx.Request, what: str) -> httpx.Response:
    """Send a write. A transport failure after sending is ambiguous."""
    try:
        response = await http.send(request)
    except httpx.ConnectError as exc:
        raise PublishError(f"{what}: could not connect ({exc})") from exc  # nothing was sent
    except httpx.HTTPError as exc:
        raise AmbiguousError(f"{what}: {type(exc).__name__}") from exc
    classify(response, what)
    return response
