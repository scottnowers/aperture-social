"""Instagram and Facebook Pages, and the images that posts carry."""

import asyncio
import json
from urllib.parse import parse_qs, parse_qsl, urlsplit

import httpx
from sqlalchemy import text

from aperture_social_api import appsecrets, db, media, publishing

from test_app import connect_bluesky

JPEG = b"\xff\xd8\xff\xe0" + b"j" * 200
PNG = b"\x89PNG\r\n\x1a\n" + b"p" * 200
GONE = httpx.Response(
    400, json={"error": {"code": 100, "error_subcode": 33, "message": "Object does not exist"}}
)


def run(coro):
    return asyncio.run(coro)


class Graph:
    """A small stand-in for Meta's Graph API. Tests override `answers` by
    "METHOD path-suffix" to make one call fail."""

    def __init__(self, network) -> None:
        self.network = network
        self.answers: dict[str, object] = {}
        self.container_status = "FINISHED"
        self.recent: list[dict] = []  # what the account's recent-posts listing returns
        network.routes["graph.facebook.com"] = self

    def __call__(self, request: httpx.Request) -> httpx.Response:
        path = urlsplit(str(request.url)).path.split("/", 2)[2]  # drop the version
        for key, answer in self.answers.items():
            method, suffix = key.split(" ")
            if request.method == method and path.endswith(suffix):
                if isinstance(answer, Exception):
                    raise answer
                return answer
        ok = lambda body: httpx.Response(200, json=body)  # noqa: E731
        if path == "oauth/access_token":
            query = parse_qs(urlsplit(str(request.url)).query)
            return ok({"access_token": "long-user" if "fb_exchange_token" in query else "short-user"})
        if path == "me/accounts":
            return ok(
                {
                    "data": [
                        {
                            "id": "PAGE1",
                            "name": "The Institute",
                            "access_token": "page-token",
                            "instagram_business_account": {"id": "IG1", "username": "institute"},
                        }
                    ]
                }
            )
        if request.method == "GET" and path in ("IG1/media", "PAGE1/feed"):
            return ok({"data": self.recent})
        if path == "IG1/media":
            return ok({"id": "CONTAINER1"})
        if path == "CONTAINER1":
            return ok({"status_code": self.container_status, "status": "bad aspect ratio"})
        if path == "IG1/media_publish":
            return ok({"id": "MEDIA1"})
        if path == "MEDIA1":
            return ok({"id": "MEDIA1", "permalink": "https://www.instagram.com/p/abc/"})
        if path == "PAGE1/photos":
            return ok({"id": "PHOTO1"})
        if path == "PAGE1/feed":
            return ok({"id": "PAGE1_77"})
        if path == "PAGE1_77":
            return ok({"id": "PAGE1_77", "permalink_url": "https://www.facebook.com/PAGE1/posts/77"})
        return httpx.Response(404, json={"error": {"message": f"no route for {path}"}})

    def calls(self, method: str, suffix: str) -> list[httpx.Request]:
        return [
            r
            for r in self.network.requests
            if r.method == method and urlsplit(str(r.url)).path.endswith(suffix)
        ]


def connect_meta(client, network) -> tuple[Graph, dict[str, str]]:
    """Connect through the fake Graph API. Returns it and account ids by platform."""
    graph = Graph(network)
    url = client.post("/api/accounts/meta/start").json()["authorize_url"]
    state = parse_qs(urlsplit(url).query)["state"][0]
    back = client.get(f"/connect/meta/callback?state={state}&code=c1")
    assert back.status_code == 303 and "Connected" in back.headers["location"], back.headers
    return graph, {a["platform"]: a["id"] for a in client.get("/api/accounts").json()}


def upload(client, data: bytes = JPEG) -> str:
    response = client.post("/api/media", content=data, headers={"Content-Type": "image/jpeg"})
    assert response.status_code == 200, response.text
    return response.json()["id"]


def form(request: httpx.Request) -> dict[str, str]:
    return dict(parse_qsl(request.content.decode()))


def age_attempts(settings) -> None:
    """Make the last attempt old enough for Meta's listings to be trusted."""

    async def go():
        async with db.session(settings) as s:
            await s.execute(text("update post_targets set attempted_at = now() - interval '3 minutes'"))

    run(go())


# --- connecting -----------------------------------------------------------------


def test_meta_connect_uses_the_login_configuration_and_adds_every_shared_account(
    client, network, settings
):
    url = client.post("/api/accounts/meta/start").json()["authorize_url"]
    query = parse_qs(urlsplit(url).query)
    assert url.startswith("https://www.facebook.com/")
    assert query["client_id"] == ["app1"] and query["config_id"] == ["cfg1"]
    assert query["redirect_uri"] == ["https://social.example.org/connect/meta/callback"]
    assert query["response_type"] == ["code"] and "scope" not in query

    graph = Graph(network)
    client.get(f"/connect/meta/callback?state={query['state'][0]}&code=c1")
    accounts = {a["platform"]: a for a in client.get("/api/accounts").json()}
    assert accounts["facebook"]["handle"] == "The Institute"
    assert accounts["instagram"]["handle"] == "@institute"
    # The Page list was read with the long-lived token, not the first one.
    assert graph.calls("GET", "me/accounts")[0].headers["Authorization"] == "Bearer long-user"

    async def stored():
        async with db.session(settings) as s:
            return (await s.execute(text("select credentials_enc from accounts"))).scalars().all()

    assert all(b"page-token" not in blob for blob in run(stored()))


def test_meta_callback_refuses_a_state_it_did_not_issue(client, network):
    graph = Graph(network)
    back = client.get("/connect/meta/callback?state=made-up&code=c1")
    assert "expired" in back.headers["location"]
    assert graph.calls("GET", "oauth/access_token") == [] and client.get("/api/accounts").json() == []


def test_meta_connect_says_so_when_the_app_credentials_are_missing(client, monkeypatch):
    monkeypatch.delenv("META_APP_SECRET")
    appsecrets.forget()
    response = client.post("/api/accounts/meta/start")
    assert response.status_code == 400 and "meta-app-secret" in response.json()["detail"]


# --- images ---------------------------------------------------------------------


def test_upload_takes_only_real_images_and_serves_them_back(client):
    assert client.post("/api/media", content=b"<html>").status_code == 400
    assert client.post("/api/media", content=b"x", headers={"X-Requested-With": ""}).status_code == 403
    media_id = upload(client)
    shown = client.get(f"/api/media/{media_id}")
    assert shown.content == JPEG and shown.headers["content-type"] == "image/jpeg"


def test_cancelling_a_scheduled_post_removes_its_image(client, network, settings):
    _, ids = connect_meta(client, network)
    media_id = upload(client)
    post = client.post(
        "/api/posts",
        json={
            "text": "later",
            "account_ids": [ids["instagram"]],
            "media_id": media_id,
            "scheduled_at": "2999-01-01T00:00:00Z",
        },
    ).json()
    assert post["media"]["id"] == media_id
    assert len(media.storage(settings).objects) == 1
    client.delete(f"/api/posts/{post['id']}")
    assert media.storage(settings).objects == {}
    assert client.get(f"/api/media/{media_id}").status_code == 404


def test_an_abandoned_upload_is_cleared_after_a_day(client, settings):
    upload(client)

    async def age():
        async with db.session(settings) as s:
            await s.execute(text("update media set created_at = now() - interval '2 days'"))

    run(publishing.tick(settings))
    assert len(media.storage(settings).objects) == 1  # too recent to judge
    run(age())
    run(publishing.tick(settings))
    assert media.storage(settings).objects == {}


def test_each_network_says_what_is_wrong_with_the_image(client, network):
    _, ids = connect_meta(client, network)
    bluesky_id = connect_bluesky(client, network)

    def refusal(account, **extra):
        response = client.post("/api/posts", json={"text": "x", "account_ids": [account], **extra})
        assert response.status_code == 400
        return response.json()["detail"]

    assert "need an image" in refusal(ids["instagram"])
    png = client.post("/api/media", content=PNG).json()["id"]
    assert "must be JPEG" in refusal(ids["instagram"], media_id=png)
    big = client.post("/api/media", content=JPEG + b"x" * 1_000_000).json()["id"]
    assert "too large (limit 1 MB)" in refusal(bluesky_id, media_id=big)
    assert "no longer available" in refusal(bluesky_id, media_id="00000000-0000-0000-0000-000000000009")


def test_bluesky_post_carries_the_image_and_its_description(client, network):
    account = connect_bluesky(client, network)
    network.routes["uploadBlob"] = httpx.Response(200, json={"blob": {"ref": "b1"}})
    network.routes["createRecord"] = httpx.Response(200, json={})
    post = client.post(
        "/api/posts",
        json={"text": "look", "account_ids": [account], "media_id": upload(client), "media_alt": "A cube"},
    ).json()
    assert post["status"] == "published"
    sent = [r for r in network.requests if "uploadBlob" in str(r.url)][0]
    assert sent.content == JPEG and sent.headers["Content-Type"] == "image/jpeg"
    record = json.loads([r for r in network.requests if "createRecord" in str(r.url)][0].content)
    assert record["record"]["embed"]["images"] == [{"alt": "A cube", "image": {"ref": "b1"}}]


# --- Instagram ------------------------------------------------------------------


def instagram_post(client, ids, text_="Testing is the future") -> dict:
    return client.post(
        "/api/posts",
        json={"text": text_, "account_ids": [ids["instagram"]], "media_id": upload(client), "media_alt": "A cube"},
    ).json()


def test_instagram_publishes_through_a_container_with_a_signed_image_link(client, network):
    graph, ids = connect_meta(client, network)
    post = instagram_post(client, ids)
    assert post["status"] == "published"
    assert post["targets"][0]["url"] == "https://www.instagram.com/p/abc/"

    container = graph.calls("POST", "IG1/media")[0]
    fields = form(container)
    assert fields["caption"] == "Testing is the future" and fields["alt_text"] == "A cube"
    assert fields["image_url"].startswith("https://media.invalid/") and fields["image_url"].endswith(".jpg?signed")
    assert container.headers["Authorization"] == "Bearer page-token"
    assert "page-token" not in str(container.url)
    assert form(graph.calls("POST", "media_publish")[0]) == {"creation_id": "CONTAINER1"}


def test_instagram_image_rejected_in_processing_is_failed_and_never_published(client, network):
    graph, ids = connect_meta(client, network)
    graph.container_status = "ERROR"
    post = instagram_post(client, ids)
    assert post["status"] == "failed" and "bad aspect ratio" in post["targets"][0]["error"]
    assert graph.calls("POST", "media_publish") == []


def test_instagram_failure_before_publishing_is_never_ambiguous(client, network):
    graph, ids = connect_meta(client, network)
    graph.answers["POST IG1/media"] = httpx.ReadTimeout("timed out")
    post = instagram_post(client, ids)
    assert post["targets"][0]["status"] == "failed" and "Nothing was posted" in post["targets"][0]["error"]


def test_instagram_unknown_outcome_is_looked_up_not_resent(client, network, settings):
    graph, ids = connect_meta(client, network)
    graph.answers["POST media_publish"] = httpx.ReadTimeout("timed out")
    post = instagram_post(client, ids)
    assert post["targets"][0]["status"] == "needs_reconcile"

    # Too soon to trust the listing: nothing is decided.
    assert run(publishing.tick(settings))["reconciled"] == 0
    age_attempts(settings)
    graph.recent = [
        {"id": "OLD", "caption": "Testing is the future", "timestamp": "2020-01-01T00:00:00+0000"},
        {
            "id": "MEDIA9",
            "caption": "Testing is the future",
            "timestamp": "2999-01-01T00:00:00+0000",
            "permalink": "https://www.instagram.com/p/found/",
        },
    ]
    assert run(publishing.tick(settings))["reconciled"] == 1
    found = client.get("/api/posts").json()[0]
    assert found["status"] == "published" and found["targets"][0]["url"].endswith("/p/found/")
    assert len(graph.calls("POST", "media_publish")) == 1


def test_instagram_unknown_outcome_with_no_such_post_is_failed(client, network, settings):
    graph, ids = connect_meta(client, network)
    graph.answers["POST media_publish"] = httpx.Response(500, json={"error": {"code": 2, "message": "try later"}})
    instagram_post(client, ids)
    age_attempts(settings)
    run(publishing.tick(settings))
    assert client.get("/api/posts").json()[0]["status"] == "failed"

    # But if the listing itself cannot be read, nothing is concluded.
    graph.answers["POST media_publish"] = httpx.ReadTimeout("timed out")
    instagram_post(client, ids, "second")
    age_attempts(settings)
    graph.answers["GET IG1/media"] = httpx.Response(400, json={"error": {"code": 10, "message": "no permission"}})
    assert run(publishing.tick(settings))["reconciled"] == 0


def test_a_revoked_meta_token_marks_the_account_for_reconnection(client, network):
    graph, ids = connect_meta(client, network)
    graph.answers["POST IG1/media"] = httpx.Response(400, json={"error": {"code": 190, "message": "Session expired"}})
    instagram_post(client, ids)
    statuses = {a["platform"]: a["status"] for a in client.get("/api/accounts").json()}
    assert statuses == {"instagram": "needs_reauth", "facebook": "active"}


# --- Facebook Pages ---------------------------------------------------------------


def test_facebook_text_post(client, network):
    graph, ids = connect_meta(client, network)
    post = client.post("/api/posts", json={"text": "Science.", "account_ids": [ids["facebook"]]}).json()
    assert post["status"] == "published"
    assert post["targets"][0]["url"] == "https://www.facebook.com/PAGE1/posts/77"
    assert json.loads(graph.calls("POST", "PAGE1/feed")[0].content) == {"message": "Science."}
    assert graph.calls("POST", "PAGE1/photos") == []


def test_facebook_image_is_uploaded_unpublished_then_attached(client, network):
    graph, ids = connect_meta(client, network)
    client.post(
        "/api/posts",
        json={"text": "Cube.", "account_ids": [ids["facebook"]], "media_id": upload(client), "media_alt": "A cube"},
    )
    photo = form(graph.calls("POST", "PAGE1/photos")[0])
    assert photo["published"] == "false" and photo["alt_text_custom"] == "A cube"
    assert json.loads(graph.calls("POST", "PAGE1/feed")[0].content) == {
        "message": "Cube.",
        "attached_media": [{"media_fbid": "PHOTO1"}],
    }


def test_one_post_goes_to_instagram_facebook_and_bluesky(client, network):
    _, ids = connect_meta(client, network)
    bluesky_id = connect_bluesky(client, network)
    network.routes["uploadBlob"] = httpx.Response(200, json={"blob": {"ref": "b1"}})
    network.routes["createRecord"] = httpx.Response(200, json={})
    post = client.post(
        "/api/posts",
        json={"text": "Everywhere.", "account_ids": [*ids.values(), bluesky_id], "media_id": upload(client)},
    ).json()
    assert post["status"] == "published"
    assert {t["platform"]: t["status"] for t in post["targets"]} == {
        "instagram": "published", "facebook": "published", "bluesky": "published",
    }


def test_meta_sync_and_delete(client, network):
    graph, ids = connect_meta(client, network)
    post = client.post("/api/posts", json={"text": "Here.", "account_ids": [ids["facebook"]]}).json()
    assert client.post(f"/api/posts/{post['id']}/sync").json()["deleted"] == 0

    # A rate limit is not "gone": nothing changes.
    graph.answers["GET PAGE1_77"] = httpx.Response(400, json={"error": {"code": 4, "message": "limit"}})
    assert client.post(f"/api/posts/{post['id']}/sync").json()["unknown"] == 1

    graph.answers["GET PAGE1_77"] = GONE
    gone = client.post(f"/api/posts/{post['id']}/sync").json()
    assert gone["deleted"] == 1 and gone["post"]["status"] == "archived"

    second = instagram_post(client, ids)
    graph.answers["DELETE MEDIA1"] = httpx.Response(200, json={"success": True})
    assert client.delete(f"/api/posts/{second['id']}").json() == {"outcome": "archived"}
    assert len(graph.calls("DELETE", "MEDIA1")) == 1
