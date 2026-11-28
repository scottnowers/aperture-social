"""Tests run against a real Postgres (see README): the publishing loop relies
on row locks and upserts that a stand-in database would not exercise.

    docker run -d --name as-test-pg -e POSTGRES_PASSWORD=test \
      -e POSTGRES_DB=aperture_test -p 55432:5432 postgres:17-alpine
"""

import asyncio
import os

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

URL = os.environ.get(
    "TEST_DATABASE_URL", "postgresql+asyncpg://postgres:test@localhost:55432/aperture_test"
)
os.environ["DATABASE_URL"] = URL
os.environ["DB_NAME"] = "aperture_test"

from aperture_social_api import appsecrets, auth, crypto, db, media, ops  # noqa: E402
from aperture_social_api.config import Settings  # noqa: E402
from aperture_social_api.main import create_app  # noqa: E402
from aperture_social_api.platforms import meta, net  # noqa: E402

SETTINGS = Settings(
    iap_audience="/projects/1/test",
    public_url="https://social.example.org",
    enabled_platforms=("bluesky", "mastodon", "meta", "x"),
    database_url=URL,
    db_name="aperture_test",
    local_tokens_key="test-key",
)
HEADERS = {auth.IAP_HEADER: "signed", "X-Requested-With": "aperture-social"}


async def _reset() -> None:
    engine = db.build_engine(SETTINGS)
    async with engine.begin() as conn:
        await conn.execute(text("drop schema public cascade"))
        await conn.execute(text("create schema public"))
    await engine.dispose()


@pytest.fixture
def settings(monkeypatch) -> Settings:
    try:
        asyncio.run(_reset())
    except OSError as exc:
        pytest.skip(f"No test database at {URL}: {exc}")
    ops.migrate()  # the real migration, so it is tested too
    asyncio.run(db.close())
    crypto.set_wrapper(None)
    media.set_storage(media.MemoryStorage())
    appsecrets.forget()
    for name, value in (
        ("META_APP_ID", "app1"),
        ("META_APP_SECRET", "shh"),
        ("META_LOGIN_CONFIG_ID", "cfg1"),
        ("X_CLIENT_ID", "xid"),
        ("X_CLIENT_SECRET", "xsecret"),
    ):
        monkeypatch.setenv(name, value)
    monkeypatch.setattr(meta, "POLL_SECONDS", 0)
    # Any header signs in as Pat; a header that is an email signs in as that person.
    monkeypatch.setattr(
        auth,
        "verify_iap_jwt",
        lambda token, aud: auth.User(token if "@" in token else "pat@example.org", "1"),
    )

    async def resolve(host: str) -> list[str]:
        return ["10.0.0.5"] if host.startswith("internal.") else ["93.184.216.34"]

    monkeypatch.setattr(net, "resolve", resolve)
    yield SETTINGS
    asyncio.run(db.close())


class Network:
    """A fake internet: records every request and answers from `routes`."""

    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []
        self.routes: dict[str, object] = {}

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        for fragment, answer in self.routes.items():
            if fragment in str(request.url):
                if isinstance(answer, Exception):
                    raise answer
                return answer(request) if callable(answer) else answer
        return httpx.Response(404, json={"error": "no route"})

    def count(self, fragment: str) -> int:
        return sum(fragment in str(r.url) for r in self.requests)


@pytest.fixture
def network(monkeypatch) -> Network:
    fake = Network()
    monkeypatch.setattr(net, "transport", httpx.MockTransport(fake))
    return fake


@pytest.fixture
def client(settings, network) -> TestClient:
    return TestClient(create_app(settings), headers=HEADERS, follow_redirects=False)
