"""Images attached to posts, kept in the install's private bucket.

Nothing in the bucket is public. Instagram and Facebook fetch an image through
a signed URL that works for a few minutes; the URL is signed through IAM, so no
key file exists anywhere."""

import asyncio
from datetime import timedelta
from typing import Protocol

from . import gcp
from .config import Settings

MAX_BYTES = 8_000_000  # Instagram's limit, and plenty for the others
URL_LIFETIME = timedelta(minutes=15)


def sniff(data: bytes) -> str | None:
    """The image type, from the bytes themselves and not what the browser claimed."""
    if data[:3] == b"\xff\xd8\xff":
        return "image/jpeg"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    return None


class Storage(Protocol):
    async def put(self, name: str, data: bytes, content_type: str) -> None: ...
    async def get(self, name: str) -> bytes: ...
    async def delete(self, name: str) -> None: ...
    async def signed_url(self, name: str) -> str: ...


class GcsStorage:
    def __init__(self, project: str, bucket: str) -> None:
        from google.cloud import storage

        self._bucket = storage.Client(project=project, credentials=gcp.credentials()).bucket(bucket)

    async def put(self, name: str, data: bytes, content_type: str) -> None:
        blob = self._bucket.blob(name)
        await asyncio.to_thread(blob.upload_from_string, data, content_type=content_type)

    async def get(self, name: str) -> bytes:
        return await asyncio.to_thread(self._bucket.blob(name).download_as_bytes)

    async def delete(self, name: str) -> None:
        from google.api_core.exceptions import NotFound

        try:
            await asyncio.to_thread(self._bucket.blob(name).delete)
        except NotFound:
            pass

    async def signed_url(self, name: str) -> str:
        def sign() -> str:
            identity = gcp.credentials()  # refreshed, so the email and token are real
            return self._bucket.blob(name).generate_signed_url(
                version="v4",
                method="GET",
                expiration=URL_LIFETIME,
                service_account_email=identity.service_account_email,
                access_token=identity.token,
            )

        return await asyncio.to_thread(sign)


class MemoryStorage:
    """Development and tests only."""

    def __init__(self) -> None:
        self.objects: dict[str, bytes] = {}

    async def put(self, name: str, data: bytes, content_type: str) -> None:
        self.objects[name] = data

    async def get(self, name: str) -> bytes:
        return self.objects[name]

    async def delete(self, name: str) -> None:
        self.objects.pop(name, None)

    async def signed_url(self, name: str) -> str:
        return f"https://media.invalid/{name}?signed"


_storage: Storage | None = None


def storage(settings: Settings) -> Storage:
    global _storage
    if _storage is None:
        if settings.media_bucket:
            _storage = GcsStorage(settings.gcp_project, settings.media_bucket)
        else:
            _storage = MemoryStorage()
    return _storage


def set_storage(value: Storage | None) -> None:
    global _storage
    _storage = value
