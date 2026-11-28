"""Outbound HTTP to servers a person names (a Mastodon instance, a Bluesky PDS).

The services have a route into the private network, so a hostname typed into
the app must never be allowed to reach it: only public HTTPS hosts pass."""

import asyncio
import ipaddress
import logging
import socket
from urllib.parse import urlsplit

import httpx

# httpx logs every request URL at INFO. Some carry credentials in the query.
logging.getLogger("httpx").setLevel(logging.WARNING)

# Tests replace these two.
transport: httpx.AsyncBaseTransport | None = None


async def resolve(host: str) -> list[str]:
    infos = await asyncio.get_running_loop().getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    return [info[4][0] for info in infos]


class UnsafeUrl(ValueError):
    pass


def normalise_origin(value: str) -> str:
    """'mastodon.social', 'https://mastodon.social/' -> 'https://mastodon.social'."""
    value = value.strip()
    if "://" not in value:
        value = "https://" + value
    parts = urlsplit(value)
    if parts.scheme != "https" or not parts.hostname:
        raise UnsafeUrl("Use an https address")
    if parts.username or parts.password or parts.port not in (None, 443):
        raise UnsafeUrl("Use a plain https address with no port or sign-in details")
    host = parts.hostname.lower().rstrip(".")
    try:
        ipaddress.ip_address(host)
    except ValueError:
        pass
    else:
        raise UnsafeUrl("Use a hostname, not an IP address")
    if "." not in host:
        raise UnsafeUrl("Use a full hostname")
    return f"https://{host}"


async def require_public(origin: str) -> str:
    """Normalise and confirm every address the host resolves to is public."""
    origin = normalise_origin(origin)
    host = urlsplit(origin).hostname or ""
    try:
        addresses = await resolve(host)
    except OSError as exc:
        raise UnsafeUrl(f"Could not find {host}") from exc
    if not addresses or not all(ipaddress.ip_address(a).is_global for a in addresses):
        raise UnsafeUrl(f"{host} is not a public server")
    return origin


def client() -> httpx.AsyncClient:
    # No redirects: a public host must not be able to bounce us somewhere private.
    return httpx.AsyncClient(
        timeout=httpx.Timeout(20.0, connect=10.0), follow_redirects=False, transport=transport
    )
