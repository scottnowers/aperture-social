"""A link's preview card: the title, description and picture its page offers.

Some networks build this themselves when a post arrives (Mastodon). Bluesky
does not: whoever sends the post must send the card with it, or the link shows
as bare text. Reading a page is never a reason for a post to fail, so every
problem here means "no card", or a card with no picture."""

import asyncio
from dataclasses import dataclass
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit

import httpx

from . import net

# "preview" in the name keeps the install's own short links from counting this as a visit.
HEADERS = {"User-Agent": "ApertureSocial-link-preview/1.0", "Accept": "text/html,image/*;q=0.9,*/*;q=0.5"}
TIMEOUT = httpx.Timeout(8.0, connect=5.0)
SECONDS = 15  # for the whole card: a slow page must not hold a post back
MAX_PAGE = 512_000  # the head of a page is at its start
MAX_HOPS = 4
REDIRECTS = (301, 302, 303, 307, 308)
IMAGE_TYPES = ("image/jpeg", "image/png", "image/webp")


@dataclass(frozen=True)
class Card:
    title: str
    description: str
    image: bytes | None = None
    image_type: str = ""


class _NoCard(Exception):
    pass


class _Head(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.meta: dict[str, str] = {}
        self.title = ""
        self._in_title = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "title":
            self._in_title = True
        if tag != "meta":
            return
        given = dict(attrs)
        key = (given.get("property") or given.get("name") or "").lower()
        content = (given.get("content") or "").strip()
        if key and content:
            self.meta.setdefault(key, content)

    def handle_endtag(self, tag: str) -> None:
        if tag == "title":
            self._in_title = False

    def handle_data(self, data: str) -> None:
        if self._in_title:
            self.title += data


async def _get(http: httpx.AsyncClient, url: str, limit: int, whole: bool) -> tuple[str, str, bytes]:
    """Fetch a public https address, following a few redirects, each one checked
    to be public. Returns where it ended, its type and at most `limit` bytes;
    `whole` refuses anything longer instead of cutting it."""
    for _ in range(MAX_HOPS):
        parts = urlsplit(url)
        try:
            await net.require_public(f"{parts.scheme}://{parts.netloc}")
        except net.UnsafeUrl as exc:
            raise _NoCard(str(exc)) from exc
        async with http.stream("GET", url, headers=HEADERS, timeout=TIMEOUT) as response:
            if response.status_code in REDIRECTS and response.headers.get("location"):
                url = urljoin(url, response.headers["location"])
                continue
            if not response.is_success:
                raise _NoCard(f"HTTP {response.status_code}")
            body = b""
            async for chunk in response.aiter_bytes():
                body += chunk
                if len(body) > limit:
                    if whole:
                        raise _NoCard("too large")
                    body = body[:limit]
                    break
            kind = response.headers.get("content-type", "").split(";")[0].strip().lower()
            return url, kind, body
    raise _NoCard("too many redirects")


async def _card(http: httpx.AsyncClient, url: str, max_image: int) -> Card | None:
    where, kind, body = await _get(http, url, MAX_PAGE, whole=False)
    if kind and "html" not in kind:
        return None
    head = _Head()
    head.feed(body.decode("utf-8", errors="replace"))
    meta = head.meta
    title = meta.get("og:title") or meta.get("twitter:title") or " ".join(head.title.split())
    description = meta.get("og:description") or meta.get("twitter:description") or meta.get("description") or ""
    if not title:
        return None
    card = Card(title=title[:300], description=description[:1000])

    picture = meta.get("og:image:secure_url") or meta.get("og:image") or meta.get("twitter:image")
    if not picture:
        return card
    try:
        _, image_type, image = await _get(http, urljoin(where, picture), max_image, whole=True)
    except (_NoCard, httpx.HTTPError, ValueError):
        return card
    if image_type not in IMAGE_TYPES or not image:
        return card
    return Card(card.title, card.description, image, image_type)


async def card(http: httpx.AsyncClient, url: str, max_image: int) -> Card | None:
    """The card for a link, or None if its page offers none or cannot be read."""
    try:
        async with asyncio.timeout(SECONDS):
            return await _card(http, url, max_image)
    except (_NoCard, httpx.HTTPError, ValueError, TimeoutError):
        return None
