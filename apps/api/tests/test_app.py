import asyncio
import base64
import json
import time
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from aperture_social_api import auth, db, links, ops, publishing
from aperture_social_api.config import Settings
from aperture_social_api.main import create_app
from aperture_social_api.platforms import bluesky, net

from conftest import HEADERS


def jwt(expires_in: float) -> str:
    payload = base64.urlsafe_b64encode(json.dumps({"exp": time.time() + expires_in}).encode())
    return f"h.{payload.decode().rstrip('=')}.s"


def bluesky_session(_: httpx.Request = None) -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "did": "did:plc:abc",
            "handle": "pat.bsky.social",
            "accessJwt": jwt(3600),
            "refreshJwt": jwt(86400),
        },
    )


def connect_bluesky(client: TestClient, network) -> str:
    network.routes["createSession"] = bluesky_session
    response = client.post(
        "/api/accounts/bluesky", json={"handle": "@pat.bsky.social", "app_password": "abcd-efgh-ijkl"}
    )
    assert response.status_code == 200, response.text
    return response.json()["id"]


def run(coro):
    return asyncio.run(coro)


# --- sign-in and request safety -----------------------------------------------


def test_health_needs_no_sign_in(client):
    assert client.get("/health", headers={}).json()["status"] == "ok"


def test_requests_without_a_valid_iap_header_are_refused(settings, monkeypatch):
    monkeypatch.undo()  # the real verifier
    c = TestClient(create_app(settings))
    assert c.get("/api/status").status_code == 401
    assert c.get("/api/status", headers={auth.IAP_HEADER: "not-a-jwt"}).status_code == 401
    assert c.get("/api/status", headers={auth.FORWARDED_HEADER: "not-a-jwt"}).status_code == 401
    assert (
        c.get("/api/people", headers={"x-goog-authenticated-user-email": "pat@example.org"}).status_code
        == 401
    )


def test_changes_must_come_from_the_app(client):
    response = client.post(
        "/api/posts", json={"text": "x", "account_ids": []}, headers={"X-Requested-With": ""}
    )
    assert response.status_code == 403


def test_status_reports_user_database_and_limits(client):
    body = client.get("/api/status").json()
    assert body["user"] == "pat@example.org"
    assert body["database"]["schema"] == "installed"
    assert {n: r["max_length"] for n, r in body["networks"].items()} == {
        "mastodon": 500, "bluesky": 300, "x": 280, "instagram": 2200, "facebook": 5000,
        "tiktok": 5000, "youtube": 5000, "reddit": 5000, "mobilizon": 5000, "inperson": 5000,
    }
    assert body["networks"]["instagram"]["needs_image"] is True


def test_worker_has_no_user_pages_and_app_has_no_worker_routes(settings, client):
    worker = TestClient(create_app(Settings(**{**settings.__dict__, "role": "worker"})))
    assert worker.get("/api/accounts", headers=HEADERS).status_code == 404
    assert client.post("/internal/tick").status_code == 404
    assert client.post("/internal/publish", json={}).status_code == 404


def test_the_web_service_passes_the_sign_in_on_under_its_own_header(settings):
    c = TestClient(create_app(settings))
    assert c.get("/api/status", headers={auth.FORWARDED_HEADER: "signed"}).json()["user"] == "pat@example.org"


# --- people -------------------------------------------------------------------


def test_people_are_listed_and_can_name_themselves(client):
    [me] = client.get("/api/people").json()
    assert me["email"] == "pat@example.org" and me["me"] is True
    assert me["name"] == "pat"  # the email stands in until a name is set

    assert client.patch("/api/me", json={"display_name": "  Pat   Example "}).json()["name"] == "Pat Example"
    assert client.get("/api/people").json()[0]["display_name"] == "Pat Example"


# --- connecting accounts ------------------------------------------------------


def test_bluesky_connect_stores_credentials_encrypted(client, network, settings):
    connect_bluesky(client, network)
    accounts = client.get("/api/accounts").json()
    assert [a["handle"] for a in accounts] == ["@pat.bsky.social"]
    assert "credentials" not in json.dumps(accounts)

    async def stored() -> bytes:
        async with db.session(settings) as s:
            return (await s.execute(text("select credentials_enc from accounts"))).scalar_one()

    blob = run(stored())
    assert b"abcd-efgh-ijkl" not in blob and b"accessJwt" not in blob


def test_bluesky_wrong_password_is_a_clear_error(client, network):
    network.routes["createSession"] = httpx.Response(401, json={"error": "AuthenticationRequired"})
    response = client.post(
        "/api/accounts/bluesky", json={"handle": "pat.bsky.social", "app_password": "wrong-password"}
    )
    assert response.status_code == 400
    assert "did not accept" in response.json()["detail"]


@pytest.mark.parametrize("instance", ["10.0.0.1", "http://mastodon.social", "internal.example.org", "localhost"])
def test_private_or_insecure_servers_are_refused(client, network, instance):
    response = client.post("/api/accounts/mastodon/start", json={"instance": instance})
    assert response.status_code == 400
    assert network.requests == []


def test_mastodon_connect_registers_once_and_checks_state(client, network):
    network.routes["/api/v1/apps"] = httpx.Response(200, json={"client_id": "cid", "client_secret": "sec"})
    network.routes["/oauth/token"] = httpx.Response(200, json={"access_token": "tok"})
    network.routes["verify_credentials"] = httpx.Response(
        200, json={"id": "42", "username": "pat", "display_name": "Pat"}
    )

    start = client.post("/api/accounts/mastodon/start", json={"instance": "Mastodon.Example/"})
    url = start.json()["authorize_url"]
    assert url.startswith("https://mastodon.example/oauth/authorize?client_id=cid")
    assert "redirect_uri=https%3A%2F%2Fsocial.example.org%2Fconnect%2Fmastodon%2Fcallback" in url
    registration = json.loads(network.requests[0].content)
    assert registration["client_name"] == "Social Publisher"  # plain name, no branding

    # A callback with a state we never issued is refused before any network call.
    before = len(network.requests)
    forged = client.get("/connect/mastodon/callback?state=forged&code=c")
    assert "expired" in forged.headers["location"]
    assert len(network.requests) == before

    state = url.split("state=")[1]
    done = client.get(f"/connect/mastodon/callback?state={state}&code=c")
    assert done.status_code == 303 and "Connected" in done.headers["location"]
    assert client.get("/api/accounts").json()[0]["handle"] == "@pat@mastodon.example"

    # The state is single-use, and a second connection reuses the registration.
    assert "expired" in client.get(f"/connect/mastodon/callback?state={state}&code=c").headers["location"]
    client.post("/api/accounts/mastodon/start", json={"instance": "mastodon.example"})
    assert network.count("/api/v1/apps") == 1


# --- publishing ---------------------------------------------------------------


def test_publish_now_posts_once_with_a_link_facet(client, network):
    account = connect_bluesky(client, network)
    network.routes["createRecord"] = httpx.Response(200, json={"uri": "at://x", "cid": "c"})

    post = client.post(
        "/api/posts", json={"text": "Read https://example.org/a.", "account_ids": [account]}
    ).json()

    assert post["status"] == "published"
    target = post["targets"][0]
    assert target["status"] == "published"
    assert target["url"].startswith("https://bsky.app/profile/pat.bsky.social/post/")
    assert network.count("createRecord") == 1
    sent = json.loads([r for r in network.requests if "createRecord" in str(r.url)][0].content)
    assert sent["repo"] == "did:plc:abc" and len(sent["rkey"]) == 13
    facet = sent["record"]["facets"][0]
    assert facet["features"][0]["uri"] == "https://example.org/a"  # trailing full stop left out
    assert (facet["index"]["byteStart"], facet["index"]["byteEnd"]) == (5, 26)


PAGE = (
    b'<html><head><title>Plain title</title><meta property="og:title" content="Spring drive &amp; fair">'
    b'<meta property="og:description" content="Join us."><meta property="og:image" content="/card.png">'
    b"</head><body>hello</body></html>"
)


def sent_record(network) -> dict:
    return json.loads([r for r in network.requests if "createRecord" in str(r.url)][0].content)["record"]


def test_a_bluesky_post_with_a_link_carries_its_preview_card_and_picture(client, network):
    account = connect_bluesky(client, network)
    network.routes["createRecord"] = httpx.Response(200, json={"uri": "at://x", "cid": "c"})
    network.routes["uploadBlob"] = httpx.Response(200, json={"blob": {"ref": "thumb1"}})
    # A short link first, as the install's own links are: it leads on to the page.
    network.routes["go.example.org/spring"] = httpx.Response(302, headers={"location": "https://example.org/drive"})
    network.routes["example.org/drive"] = httpx.Response(200, headers={"content-type": "text/html; charset=utf-8"}, content=PAGE)
    network.routes["example.org/card.png"] = httpx.Response(200, headers={"content-type": "image/png"}, content=b"\x89PNG")

    post = client.post(
        "/api/posts", json={"text": "Come along: https://go.example.org/spring", "account_ids": [account]}
    ).json()

    assert post["status"] == "published"
    assert sent_record(network)["embed"] == {
        "$type": "app.bsky.embed.external",
        "external": {
            "uri": "https://go.example.org/spring",  # the link as posted, so its visits are still counted
            "title": "Spring drive & fair",
            "description": "Join us.",
            "thumb": {"ref": "thumb1"},
        },
    }
    upload = [r for r in network.requests if "uploadBlob" in str(r.url)][0]
    assert upload.headers["content-type"] == "image/png" and upload.content == b"\x89PNG"
    fetched = [r for r in network.requests if "go.example.org" in str(r.url)][0]
    assert links.ROBOT.search(fetched.headers["user-agent"])  # not counted as a visit


def test_a_link_whose_page_or_picture_cannot_be_read_never_stops_the_post(client, network):
    account = connect_bluesky(client, network)
    network.routes["createRecord"] = httpx.Response(200, json={"uri": "at://x", "cid": "c"})
    network.routes["uploadBlob"] = httpx.Response(200, json={"blob": {"ref": "thumb1"}})
    network.routes["example.org/drive"] = httpx.Response(200, headers={"content-type": "text/html"}, content=PAGE)
    network.routes["example.org/card.png"] = httpx.Response(
        200, headers={"content-type": "image/png"}, content=b"x" * 1_000_001
    )
    network.routes["example.org/inside"] = httpx.Response(302, headers={"location": "https://internal.example.org/x"})
    network.routes["internal.example.org"] = httpx.Response(200, headers={"content-type": "text/html"}, content=PAGE)
    network.routes["example.org/down"] = httpx.ConnectError("down")

    def embed(text: str) -> dict | None:
        network.requests.clear()
        post = client.post("/api/posts", json={"text": text, "account_ids": [account]}).json()
        assert post["status"] == "published"
        return sent_record(network).get("embed")

    # A picture too large for Bluesky: the card goes without it.
    assert embed("See https://example.org/drive") == {
        "$type": "app.bsky.embed.external",
        "external": {"uri": "https://example.org/drive", "title": "Spring drive & fair", "description": "Join us."},
    }
    assert network.count("uploadBlob") == 0
    # A page that leads into the private network is not followed.
    assert embed("See https://example.org/inside") is None
    assert network.count("internal.example.org") == 0
    assert embed("See https://example.org/down") is None
    assert embed("See https://example.org/missing") is None


def test_scheduled_post_waits_for_its_time_and_can_be_cancelled(client, network, settings):
    account = connect_bluesky(client, network)
    network.routes["createRecord"] = httpx.Response(200, json={})
    later = (datetime.now(UTC) + timedelta(hours=1)).isoformat()

    post = client.post("/api/posts", json={"text": "later", "account_ids": [account], "scheduled_at": later}).json()
    assert post["status"] == "scheduled"
    assert run(publishing.tick(settings)) == {"queued": 0, "reconciled": 0}
    assert network.count("createRecord") == 0

    assert client.delete(f"/api/posts/{post['id']}").status_code == 200
    assert client.get("/api/posts").json() == []


def test_tick_publishes_a_post_when_it_falls_due(client, network, settings):
    account = connect_bluesky(client, network)
    network.routes["createRecord"] = httpx.Response(200, json={})
    later = (datetime.now(UTC) + timedelta(hours=1)).isoformat()
    post = client.post("/api/posts", json={"text": "due", "account_ids": [account], "scheduled_at": later}).json()

    async def make_due():
        async with db.session(settings) as s:
            await s.execute(text("update posts set scheduled_at = now() - interval '1 minute'"))

    run(make_due())
    assert run(publishing.tick(settings))["queued"] == 1
    assert client.get("/api/posts").json()[0]["status"] == "published"
    assert post["status"] == "scheduled"


def test_a_duplicate_task_never_posts_twice(client, network, settings):
    account = connect_bluesky(client, network)
    network.routes["createRecord"] = httpx.Response(200, json={})
    post = client.post("/api/posts", json={"text": "once", "account_ids": [account]}).json()

    import uuid

    target = uuid.UUID(post["targets"][0]["id"])
    assert run(publishing.publish(settings, target)) == "published"  # a redelivered task
    assert network.count("createRecord") == 1


def test_refused_post_is_failed_and_a_person_can_retry(client, network):
    account = connect_bluesky(client, network)
    network.routes["createRecord"] = httpx.Response(400, json={"error": "InvalidRequest"})
    post = client.post("/api/posts", json={"text": "no", "account_ids": [account]}).json()
    assert post["status"] == "failed" and "HTTP 400" in post["targets"][0]["error"]

    network.routes["createRecord"] = httpx.Response(200, json={})
    assert client.post(f"/api/targets/{post['targets'][0]['id']}/retry").status_code == 200
    assert client.get("/api/posts").json()[0]["status"] == "published"


def test_unknown_outcome_is_checked_not_resent_bluesky(client, network, settings):
    account = connect_bluesky(client, network)
    network.routes["createRecord"] = httpx.ReadTimeout("timed out")
    post = client.post("/api/posts", json={"text": "maybe", "account_ids": [account]}).json()
    assert post["targets"][0]["status"] == "needs_reconcile"

    # The post did in fact land: the tick finds it and never sends it again.
    network.routes["getRecord"] = httpx.Response(200, json={"uri": "at://x"})
    assert run(publishing.tick(settings))["reconciled"] == 1
    assert client.get("/api/posts").json()[0]["status"] == "published"
    assert network.count("createRecord") == 1


def test_unknown_outcome_confirmed_absent_is_failed_not_resent(client, network, settings):
    account = connect_bluesky(client, network)
    network.routes["createRecord"] = httpx.Response(502)
    client.post("/api/posts", json={"text": "maybe", "account_ids": [account]})

    network.routes["getRecord"] = httpx.Response(400, json={"error": "RecordNotFound"})
    run(publishing.tick(settings))
    post = client.get("/api/posts").json()[0]
    assert post["status"] == "failed" and "not posted" in post["targets"][0]["error"]
    assert network.count("createRecord") == 1


def test_mastodon_repeat_reuses_the_idempotency_key(client, network, settings):
    network.routes["/api/v1/apps"] = httpx.Response(200, json={"client_id": "cid", "client_secret": "sec"})
    network.routes["/oauth/token"] = httpx.Response(200, json={"access_token": "tok"})
    network.routes["verify_credentials"] = httpx.Response(200, json={"id": "42", "username": "pat"})
    url = client.post("/api/accounts/mastodon/start", json={"instance": "mastodon.example"}).json()["authorize_url"]
    client.get(f"/connect/mastodon/callback?state={url.split('state=')[1]}&code=c")
    account = client.get("/api/accounts").json()[0]["id"]

    network.routes["/api/v1/statuses"] = httpx.ReadTimeout("timed out")
    client.post("/api/posts", json={"text": "toot", "account_ids": [account]})
    network.routes["/api/v1/statuses"] = httpx.Response(200, json={"id": "9", "url": "https://mastodon.example/@pat/9"})
    run(publishing.tick(settings))

    post = client.get("/api/posts").json()[0]
    assert post["targets"][0]["url"] == "https://mastodon.example/@pat/9"
    keys = [r.headers["Idempotency-Key"] for r in network.requests if "/api/v1/statuses" in str(r.url)]
    assert len(keys) == 2 and keys[0] == keys[1]


def test_rejected_credentials_mark_the_account_for_reconnection(client, network):
    account = connect_bluesky(client, network)
    network.routes["createRecord"] = httpx.Response(401, json={"error": "ExpiredToken"})
    client.post("/api/posts", json={"text": "x", "account_ids": [account]})
    assert client.get("/api/accounts").json()[0]["status"] == "needs_reauth"
    again = client.post("/api/posts", json={"text": "y", "account_ids": [account]})
    assert again.status_code == 400 and "reconnected" in again.json()["detail"]


def test_post_too_long_for_the_network_is_refused(client, network):
    account = connect_bluesky(client, network)
    response = client.post("/api/posts", json={"text": "x" * 301, "account_ids": [account]})
    assert response.status_code == 400 and "301 of 300" in response.json()["detail"]


# --- delete and sync -----------------------------------------------------------


def test_sync_archives_a_post_deleted_on_the_network(client, network):
    account = connect_bluesky(client, network)
    network.routes["createRecord"] = httpx.Response(200, json={})
    post = client.post("/api/posts", json={"text": "here", "account_ids": [account]}).json()

    network.routes["getRecord"] = httpx.Response(200, json={"uri": "at://x"})
    still = client.post(f"/api/posts/{post['id']}/sync").json()
    assert (still["checked"], still["deleted"], still["post"]["status"]) == (1, 0, "published")

    network.routes["getRecord"] = httpx.Response(400, json={"error": "RecordNotFound"})
    gone = client.post(f"/api/posts/{post['id']}/sync").json()
    assert gone["deleted"] == 1
    assert gone["post"]["status"] == "archived"
    assert gone["post"]["targets"][0]["status"] == "deleted"


def test_sync_changes_nothing_when_the_network_cannot_be_reached(client, network):
    account = connect_bluesky(client, network)
    network.routes["createRecord"] = httpx.Response(200, json={})
    post = client.post("/api/posts", json={"text": "here", "account_ids": [account]}).json()
    network.routes["getRecord"] = httpx.Response(503)
    result = client.post(f"/api/posts/{post['id']}/sync").json()
    assert (result["unknown"], result["post"]["status"]) == (1, "published")


def test_delete_removes_from_the_network_then_archives_then_removes(client, network):
    account = connect_bluesky(client, network)
    network.routes["createRecord"] = httpx.Response(200, json={})
    network.routes["deleteRecord"] = httpx.Response(200, json={})
    post = client.post("/api/posts", json={"text": "bye", "account_ids": [account]}).json()
    key = json.loads([r for r in network.requests if "createRecord" in str(r.url)][0].content)["rkey"]

    assert client.delete(f"/api/posts/{post['id']}").json() == {"outcome": "archived"}
    sent = json.loads([r for r in network.requests if "deleteRecord" in str(r.url)][0].content)
    assert sent == {"repo": "did:plc:abc", "collection": "app.bsky.feed.post", "rkey": key}
    assert client.get("/api/posts").json()[0]["status"] == "archived"

    # Nothing is left on any network: a second delete removes it from the app.
    assert client.delete(f"/api/posts/{post['id']}").json() == {"outcome": "removed"}
    assert client.get("/api/posts").json() == []
    assert network.count("deleteRecord") == 1


def test_delete_that_the_network_refuses_leaves_the_post_alone(client, network):
    account = connect_bluesky(client, network)
    network.routes["createRecord"] = httpx.Response(200, json={})
    network.routes["deleteRecord"] = httpx.Response(500)
    post = client.post("/api/posts", json={"text": "stay", "account_ids": [account]}).json()
    assert client.delete(f"/api/posts/{post['id']}").status_code == 502
    assert client.get("/api/posts").json()[0]["status"] == "published"


def test_mastodon_delete_and_sync_use_the_status_id(client, network):
    network.routes["/api/v1/apps"] = httpx.Response(200, json={"client_id": "cid", "client_secret": "sec"})
    network.routes["/oauth/token"] = httpx.Response(200, json={"access_token": "tok"})
    network.routes["verify_credentials"] = httpx.Response(200, json={"id": "42", "username": "pat"})
    url = client.post("/api/accounts/mastodon/start", json={"instance": "mastodon.example"}).json()["authorize_url"]
    client.get(f"/connect/mastodon/callback?state={url.split('state=')[1]}&code=c")
    account = client.get("/api/accounts").json()[0]["id"]
    network.routes["/api/v1/statuses"] = lambda r: httpx.Response(
        404 if r.method == "GET" else 200, json={"id": "9", "url": "https://mastodon.example/@pat/9"}
    )
    post = client.post("/api/posts", json={"text": "toot", "account_ids": [account]}).json()

    synced = client.post(f"/api/posts/{post['id']}/sync").json()
    assert synced["post"]["status"] == "archived"
    assert [str(r.url) for r in network.requests if r.method == "GET" and "statuses" in str(r.url)] == [
        "https://mastodon.example/api/v1/statuses/9"
    ]


def test_failed_post_is_removed_without_touching_the_network(client, network):
    account = connect_bluesky(client, network)
    network.routes["createRecord"] = httpx.Response(400, json={"error": "InvalidRequest"})
    post = client.post("/api/posts", json={"text": "no", "account_ids": [account]}).json()
    assert client.delete(f"/api/posts/{post['id']}").json() == {"outcome": "removed"}
    assert network.count("deleteRecord") == 0


# --- operator commands and helpers ---------------------------------------------


def test_bootstrap_grants_are_scoped_to_this_database():
    settings = Settings(db_name="aperture_social")
    sql = ops.bootstrap_statements(
        settings, "sa-dba@p.iam", ["sa-app@p.iam", "sa-worker@p.iam"]
    )
    assert 'REVOKE ALL ON DATABASE "aperture_social" FROM PUBLIC' in sql
    assert 'GRANT "aperture_social_runtime" TO "sa-app@p.iam"' in sql
    assert 'GRANT "aperture_social_runtime" TO "sa-worker@p.iam"' in sql
    with pytest.raises(ValueError):
        ops.bootstrap_statements(settings, 'x"; DROP ROLE postgres; --', [])


def test_tid_is_13_sortable_characters():
    first, second = bluesky.new_tid(), None
    time.sleep(0.002)
    second = bluesky.new_tid()
    assert len(first) == 13 and first < second


def test_origin_normalisation():
    assert net.normalise_origin("Mastodon.Social/") == "https://mastodon.social"
    for bad in ["http://a.example", "https://user@a.example", "https://a.example:8443", "https://127.0.0.1"]:
        with pytest.raises(net.UnsafeUrl):
            net.normalise_origin(bad)
