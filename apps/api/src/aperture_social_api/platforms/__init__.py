"""One adapter per network, behind a shared interface."""

from .base import Adapter
from .bluesky import BlueskyAdapter
from .byhand import ByHandAdapter
from .mastodon import MastodonAdapter
from .meta import FacebookAdapter, InstagramAdapter
from .x import XAdapter

ADAPTERS: dict[str, Adapter] = {
    "mastodon": MastodonAdapter(),
    "bluesky": BlueskyAdapter(),
    "x": XAdapter(),
    "instagram": InstagramAdapter(),
    "facebook": FacebookAdapter(),
    "tiktok": ByHandAdapter(
        "tiktok", "TikTok", "The text is the caption; its person uploads the video themselves."
    ),
    "youtube": ByHandAdapter(
        "youtube", "YouTube", "The text is the description; its person uploads the video themselves."
    ),
    "reddit": ByHandAdapter(
        "reddit",
        "Reddit",
        "The first line is the title and the rest is the body; say which subreddit it is for "
        "in the post's plan.",
    ),
    "mobilizon": ByHandAdapter(
        "mobilizon",
        "Mobilizon",
        "The text is the event's description or a group post; its person creates it on their "
        "Mobilizon server.",
    ),
    "inperson": ByHandAdapter(
        "inperson",
        "In person",
        "Nothing is posted online. The text is the copy for what is handed out or put up (a "
        "flyer, a poster) or a brief for whoever does it; there is no link to record afterwards.",
    ),
}

# No connection exists for these: an account on one is always posted to by hand.
BY_HAND_ONLY = tuple(n for n, a in ADAPTERS.items() if isinstance(a, ByHandAdapter))

# An install enables "meta" once, for the one developer app behind both networks.
_ENABLED_BY = {"instagram": "meta", "facebook": "meta"}


def length(network: str, text: str) -> int:
    """How long the network considers this text. X has its own way of counting."""
    return getattr(ADAPTERS[network], "length", len)(text)


def enabled_networks(enabled_platforms: tuple[str, ...]) -> list[str]:
    return [n for n in ADAPTERS if _ENABLED_BY.get(n, n) in enabled_platforms]
