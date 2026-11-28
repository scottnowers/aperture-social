"""The service's own Google identity, for the few calls made without a client library."""

import asyncio

import google.auth
from google.auth.transport import requests as google_requests

_credentials = None


def credentials():
    """Application default credentials with a current access token. Blocking."""
    global _credentials
    if _credentials is None:
        _credentials, _ = google.auth.default(
            scopes=["https://www.googleapis.com/auth/cloud-platform"]
        )
    if not _credentials.valid:
        _credentials.refresh(google_requests.Request())
    return _credentials


async def access_token() -> str:
    return (await asyncio.to_thread(credentials)).token
