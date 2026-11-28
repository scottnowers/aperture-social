"""Developer app credentials (the Meta app id and secret, and so on).

An operator adds them to Secret Manager by hand; they never pass through
Terraform. They are read when first needed and re-read every few minutes, so a
new value takes effect without a redeploy."""

import base64
import os
import time

import httpx

from . import gcp
from .config import Settings

_TTL = 300.0
_cache: dict[str, tuple[float, str]] = {}


class MissingSecret(Exception):
    """The secret has no value yet, or this service may not read it."""


async def read(settings: Settings, name: str) -> str:
    """The latest value of the secret `<prefix>-<name>`, e.g. name="meta-app-id"."""
    secret_id = f"{settings.secret_prefix}-{name}"
    cached = _cache.get(secret_id)
    if cached and cached[0] > time.monotonic():
        return cached[1]

    if not settings.gcp_project:  # local development and tests
        value = os.environ.get(name.upper().replace("-", "_"), "")
    else:
        async with httpx.AsyncClient(timeout=20) as http:
            response = await http.get(
                f"https://secretmanager.googleapis.com/v1/projects/{settings.gcp_project}"
                f"/secrets/{secret_id}/versions/latest:access",
                headers={"Authorization": f"Bearer {await gcp.access_token()}"},
            )
        if response.status_code in (403, 404):
            raise MissingSecret(secret_id)
        response.raise_for_status()
        value = base64.b64decode(response.json()["payload"]["data"]).decode().strip()
    if not value:
        raise MissingSecret(secret_id)
    _cache[secret_id] = (time.monotonic() + _TTL, value)
    return value


def forget() -> None:
    _cache.clear()
