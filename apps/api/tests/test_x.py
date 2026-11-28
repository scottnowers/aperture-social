"""X: sign-in with PKCE, posting, tokens that expire, and what it costs."""

import asyncio
import base64
import hashlib
import json
from urllib.parse import parse_qs, parse_qsl, urlsplit

import httpx
from sqlalchemy import text

from aperture_social_api import appsecrets, crypto, db, publishing
from aperture_social_api.models import Account
from aperture_social_api.platforms import x

from test_meta import JPEG, age_attempts, upload


def run(coro):
    return asyncio.run(coro)


class X:
    """A small stand-in for the X API. Tests override `answers` by
    "METHOD path-suffix" to make one call fail."""

    def __init__(self, network) -> None:
        self.network = network
        self.answers: dict[str, object] = {}
        self.recent: list[dict] = []
        self.tokens = 0  # how many token pairs have been issued
        network.routes["api.x.com"] = self

    def __call__(self, request: httpx.Request) -> httpx.Response:
        path = urlsplit(str(request.url)).path.removeprefix("/2/")
        for key, answer in self.answers.items():
            method, suffix = key.split(" ")
            if request.method == method and path.endswith(suffix):
                if isinstance(answer, Exception):
                    raise answer
                return answer
        ok = lambda body: httpx.Response(200, json=body)  # noqa: E731
        if path == "oauth2/token":
            self.tokens += 1
            return ok(
                {
                    "access_token": f"access{self.tokens}",
                    "refresh_token": f"refresh{self.tokens}",
                    "expires_in": 7200,
                }
            )
        if path == "users/me":
            return ok({"data": {"id": "U1", "username": "institute", "name": "The Institute"}})
        if path == "users/U1/tweets":
            return ok({"data": self.recent})
        if path == "media/upload":
            return ok({"data": {"id": "M1"}})
        if path == "media/metadata":
            return ok({"data": {"id": "M1"}})
        if path == "tweets" and request.method == "POST":
            return ok({"data": {"id": "T1", "text": "x"}})
        if path == "tweets/T1" and request.method == "GET":
            return ok({"data": {"id": "T1"}})
        if path == "tweets/T1" and request.method == "DELETE":
            return ok({"data": {"deleted": True}})
        return httpx.Response(404, json={"title": "Not Found", "detail": f"no route for {path}"})

    def calls(self, method: str, suffix: str) -> list[httpx.Request]:
        return [
            r
            for r in self.network.requests
            if r.method == method and urlsplit(str(r.url)).path.endswith(suffix)
        ]


def connect_x(client, network) -> tuple[X, str]:
    api = X(network)
    url = client.post("/api/accounts/x/start").json()["authorize_url"]
    state = parse_qs(urlsplit(url).query)["state"][0]
    back = client.get(f"/connect/x/callback?state={state}&code=c1")
    assert back.status_code == 303 and "Connected%20%40institute" in back.headers["location"]
    return api, client.get("/api/accounts").json()[0]["id"]


def expire_token(settings) -> None:
    """Make the stored access token look two hours old."""

    async def go():
        async with db.session(settings) as s:
            account = (await s.execute(text("select id from accounts"))).scalar_one()
            row = await s.get(Account, account)
            key = publishing.account_context_key(row)
            credentials = await crypto.unseal(settings, row.credentials_enc, key)
            credentials["expires_at"] = 0
            row.credentials_enc = await crypto.seal(settings, credentials, key)

    run(go())


# --- connecting -----------------------------------------------------------------


def test_x_connect_uses_pkce_and_keeps_the_secret_out_of_the_url(client, network):
    url = client.post("/api/accounts/x/start").json()["authorize_url"]
    query = parse_qs(urlsplit(url).query)
    assert url.startswith("https://x.com/i/oauth2/authorize?")
    assert query["client_id"] == ["xid"] and query["code_challenge_method"] == ["S256"]
    assert query["redirect_uri"] == ["https://social.example.org/connect/x/callback"]
    assert "offline.access" in query["scope"][0] and "media.write" in query["scope"][0]

    api = X(network)
    client.get(f"/connect/x/callback?state={query['state'][0]}&code=c1")
    exchange = api.calls("POST", "oauth2/token")[0]
    sent = dict(parse_qsl(exchange.content.decode()))
    # The verifier X receives must hash to the challenge the browser carried.
    digest = base64.urlsafe_b64encode(hashlib.sha256(sent["code_verifier"].encode()).digest())
    assert digest.decode().rstrip("=") == query["code_challenge"][0]
    assert exchange.headers["Authorization"] == "Basic " + base64.b64encode(b"xid:xsecret").decode()
    assert "xsecret" not in str(exchange.url) and "client_secret" not in sent

    account = client.get("/api/accounts").json()[0]
    assert (account["platform"], account["handle"]) == ("x", "@institute")


def test_x_callback_refuses_a_state_it_did_not_issue(client, network):
    api = X(network)
    back = client.get("/connect/x/callback?state=made-up&code=c1")
    assert "expired" in back.headers["location"] and api.calls("POST", "oauth2/token") == []


def test_x_connect_says_so_when_the_app_credentials_are_missing(client, monkeypatch):
    monkeypatch.delenv("X_CLIENT_SECRET")
    appsecrets.forget()
    # Starting only needs the client id; the secret is asked for at the callback.
    monkeypatch.delenv("X_CLIENT_ID")
    response = client.post("/api/accounts/x/start")
    assert response.status_code == 400 and "x-client-id" in response.json()["detail"]


# --- posting --------------------------------------------------------------------


def test_x_post_and_its_link(client, network):
    api, account = connect_x(client, network)
    post = client.post("/api/posts", json={"text": "Science.", "account_ids": [account]}).json()
    assert post["status"] == "published"
    assert post["targets"][0]["url"] == "https://x.com/institute/status/T1"
    sent = api.calls("POST", "/tweets")[0]
    assert json.loads(sent.content) == {"text": "Science."}
    assert sent.headers["Authorization"] == "Bearer access1"


def test_x_post_with_an_image_and_description(client, network):
    api, account = connect_x(client, network)
    client.post(
        "/api/posts",
        json={"text": "Cube.", "account_ids": [account], "media_id": upload(client), "media_alt": "A cube"},
    )
    uploaded = api.calls("POST", "media/upload")[0]
    assert JPEG in uploaded.content and b"tweet_image" in uploaded.content
    assert json.loads(api.calls("POST", "media/metadata")[0].content) == {
        "id": "M1",
        "metadata": {"alt_text": {"text": "A cube"}},
    }
    assert json.loads(api.calls("POST", "/tweets")[0].content) == {
        "text": "Cube.",
        "media": {"media_ids": ["M1"]},
    }


def test_x_counts_a_link_as_23_and_emoji_as_two(client, network):
    assert x.weighted_length("a" * 280) == 280
    assert x.weighted_length("see https://example.org/" + "p" * 300) == 4 + 23
    assert x.weighted_length("🧪") == 2

    _, account = connect_x(client, network)
    long_link = "x" * 250 + " https://example.org/" + "p" * 300  # 274 as X counts it
    assert client.post("/api/posts", json={"text": long_link, "account_ids": [account]}).status_code == 200
    too_long = client.post("/api/posts", json={"text": "x" * 281, "account_ids": [account]})
    assert too_long.status_code == 400 and "281 of 280" in too_long.json()["detail"]


def test_status_carries_x_prices_for_the_estimate(client):
    price = client.get("/api/status").json()["networks"]["x"]["price"]
    assert price == {"post": 0.015, "post_with_link": 0.2}


def test_x_refusals_are_failures_not_reconnections(client, network):
    api, account = connect_x(client, network)
    api.answers["POST tweets"] = httpx.Response(
        403, json={"title": "Forbidden", "detail": "You are not allowed to create a Tweet with duplicate content."}
    )
    post = client.post("/api/posts", json={"text": "Again.", "account_ids": [account]}).json()
    assert post["status"] == "failed" and "duplicate content" in post["targets"][0]["error"]
    assert client.get("/api/accounts").json()[0]["status"] == "active"


# --- tokens ---------------------------------------------------------------------


def test_an_expired_x_token_is_refreshed_once_and_stored(client, network, settings):
    api, account = connect_x(client, network)
    expire_token(settings)
    client.post("/api/posts", json={"text": "One.", "account_ids": [account]})
    client.post("/api/posts", json={"text": "Two.", "account_ids": [account]})

    refreshes = [
        dict(parse_qsl(r.content.decode()))
        for r in api.calls("POST", "oauth2/token")
        if b"grant_type=refresh_token" in r.content
    ]
    # One refresh, spending the first refresh token; the second post used the stored result.
    assert refreshes == [{"grant_type": "refresh_token", "refresh_token": "refresh1"}]
    posts = api.calls("POST", "/tweets")
    assert [p.headers["Authorization"] for p in posts] == ["Bearer access2", "Bearer access2"]


def test_a_refused_x_refresh_marks_the_account_and_posts_nothing(client, network, settings):
    api, account = connect_x(client, network)
    expire_token(settings)
    api.answers["POST oauth2/token"] = httpx.Response(
        400, json={"error": "invalid_request", "error_description": "Value passed for the token was invalid."}
    )
    post = client.post("/api/posts", json={"text": "No.", "account_ids": [account]}).json()
    assert post["status"] == "failed" and "no longer accepts" in post["targets"][0]["error"]
    assert client.get("/api/accounts").json()[0]["status"] == "needs_reauth"
    assert api.calls("POST", "/tweets") == []


# --- unknown outcomes, sync and delete ------------------------------------------


def test_x_unknown_outcome_is_looked_up_despite_rewritten_links(client, network, settings):
    api, account = connect_x(client, network)
    api.answers["POST tweets"] = httpx.ReadTimeout("timed out")
    written = "Read this & more https://example.org/a-long-address"
    post = client.post("/api/posts", json={"text": written, "account_ids": [account]}).json()
    assert post["targets"][0]["status"] == "needs_reconcile"

    assert run(publishing.tick(settings))["reconciled"] == 0  # too soon to trust the listing
    age_attempts(settings)
    api.recent = [
        {"id": "T9", "text": "Read this &amp; more https://t.co/abc123", "created_at": "2999-01-01T00:00:00.000Z"}
    ]
    assert run(publishing.tick(settings))["reconciled"] == 1
    found = client.get("/api/posts").json()[0]
    assert found["status"] == "published" and found["targets"][0]["url"].endswith("/status/T9")
    assert len(api.calls("POST", "/tweets")) == 1


def test_x_sync_and_delete(client, network):
    api, account = connect_x(client, network)
    post = client.post("/api/posts", json={"text": "Here.", "account_ids": [account]}).json()
    assert client.post(f"/api/posts/{post['id']}/sync").json()["deleted"] == 0

    api.answers["GET tweets/T1"] = httpx.Response(
        200, json={"errors": [{"type": "https://api.twitter.com/2/problems/resource-not-found"}]}
    )
    gone = client.post(f"/api/posts/{post['id']}/sync").json()
    assert gone["deleted"] == 1 and gone["post"]["status"] == "archived"

    del api.answers["GET tweets/T1"]
    second = client.post("/api/posts", json={"text": "There.", "account_ids": [account]}).json()
    assert client.delete(f"/api/posts/{second['id']}").json() == {"outcome": "archived"}
    assert len(api.calls("DELETE", "tweets/T1")) == 1
