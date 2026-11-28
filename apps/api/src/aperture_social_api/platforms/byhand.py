"""Channels the app has no connection to at all: TikTok, YouTube, Reddit and
Mobilizon for now, and anything done in person (flyers, a noticeboard).

An account on one can only be added as posted to by hand. Its posts are
planned, scheduled and tracked like any other; when one is due it waits for its
person to post it there and paste the link back, or, in person, to say it is
done. Nothing here talks to the network, so there is nothing to enforce.
"""

import uuid

from .base import PublishError


class ByHandAdapter:
    needs_image = False
    # A post's words are a caption or description; its video never comes here.
    # An image may be attached as a note for whoever uploads (a thumbnail, say).
    max_length = 5000
    image_types = ("image/jpeg", "image/png")
    max_image_bytes = 8_000_000

    def __init__(self, platform: str, name: str, words: str) -> None:
        # words: what a post's text is on this channel, for whoever writes it.
        self.platform, self.name, self.words = platform, name, words

    def new_idempotency_key(self) -> str:
        return uuid.uuid4().hex  # nothing is sent; this only fills the column

    async def _never(self, *args, **kwargs):
        raise PublishError(f"{self.name} is posted to by hand: the app has no connection to it")

    publish = reconcile = exists = delete = _never
