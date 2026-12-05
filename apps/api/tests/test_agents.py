"""Another Claude connecting: the sign-in only a signed-in person can approve,
and the tools it then has, acting as that person."""

import base64
import dataclasses
import hashlib
from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from fastapi.testclient import TestClient

from aperture_social_api.main import create_app

from test_app import connect_bluesky
from test_people import as_

AGENTS = "https://agents.test"
CALLBACK = "https://claude.ai/api/mcp/auth_callback"
VERIFIER = "v" * 64
CHALLENGE = base64.urlsafe_b64encode(hashlib.sha256(VERIFIER.encode()).digest()).rstrip(b"=").decode()
SENT = httpx.Response(200, json={"uri": "at://x", "cid": "c"})


@pytest.fixture
def settings(settings):
    return dataclasses.replace(settings, agents_url=AGENTS, public_url="https://social.test")


@pytest.fixture
def agents(settings):
    """The public service agents connect to."""
    app = create_app(dataclasses.replace(settings, role="agents"))
    with TestClient(app, base_url=AGENTS, follow_redirects=False) as c:
        yield c


def register(agents, uris=(CALLBACK,)) -> str:
    made = agents.post("/oauth/register", json={"client_name": "Claude", "redirect_uris": list(uris)})
    assert made.status_code == 201, made.text
    return made.json()["client_id"]


def ask(agents, client_id: str, redirect_uri: str = CALLBACK, **changes) -> httpx.Response:
    params = {
        "response_type": "code",
        "client_id": client_id,
        "redirect_uri": redirect_uri,
        "code_challenge": CHALLENGE,
        "code_challenge_method": "S256",
        "state": "s1",
        "resource": f"{AGENTS}/mcp",
        **changes,
    }
    return agents.get("/oauth/authorize", params=params)


def query(response_or_url) -> dict[str, str]:
    url = response_or_url if isinstance(response_or_url, str) else response_or_url.headers["location"]
    return {k: v[0] for k, v in parse_qs(urlsplit(url).query).items()}


def exchange(agents, client: str, code: str, **changes) -> httpx.Response:
    form = {
        "grant_type": "authorization_code",
        "client_id": client,
        "code": code,
        "redirect_uri": CALLBACK,
        "code_verifier": VERIFIER,
        **changes,
    }
    return agents.post("/oauth/token", data=form)


def connect(client, agents, *, may_schedule: bool = False) -> dict:
    """The whole round trip; `client` is the signed-in person who approves."""
    client_id = register(agents)
    sent = ask(agents, client_id)
    assert sent.status_code == 302 and sent.headers["location"].startswith("https://social.test/agents/approve")
    request_id = query(sent)["request"]
    seen = client.get(f"/api/agents/requests/{request_id}").json()
    assert seen["client_name"] == "Claude" and seen["returns_to"] == "claude.ai"
    approved = client.post(
        f"/api/agents/requests/{request_id}/approve", json={"may_schedule": may_schedule}
    )
    assert approved.status_code == 200, approved.text
    back = query(approved.json()["redirect"])
    assert back["state"] == "s1"
    tokens = exchange(agents, client_id, back["code"])
    assert tokens.status_code == 200, tokens.text
    return {"client_id": client_id, "code": back["code"], **tokens.json()}


def rpc(agents, token: str | None, method: str, params: dict | None = None) -> httpx.Response:
    return agents.post(
        "/mcp",
        json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}},
        headers={
            "Accept": "application/json, text/event-stream",
            **({"Authorization": f"Bearer {token}"} if token else {}),
        },
    )


def call(agents, token: str, tool: str, **arguments):
    """A tool's answer, or the sentence it failed with."""
    answer = rpc(agents, token, "tools/call", {"name": tool, "arguments": arguments})
    assert answer.status_code == 200, answer.text
    result = answer.json()["result"]
    if result.get("isError"):
        return result["content"][0]["text"]
    return result["structuredContent"]


def soon(days: int = 3) -> str:
    return (datetime.now(UTC) + timedelta(days=days)).isoformat()


# --- getting in -----------------------------------------------------------------


def test_a_client_is_told_where_to_sign_in(agents):
    refused = rpc(agents, None, "tools/list")
    assert refused.status_code == 401
    pointer = f'resource_metadata="{AGENTS}/.well-known/oauth-protected-resource/mcp"'
    assert pointer in refused.headers["www-authenticate"]
    resource = agents.get("/.well-known/oauth-protected-resource/mcp").json()
    assert resource["resource"] == f"{AGENTS}/mcp"
    assert [u.rstrip("/") for u in resource["authorization_servers"]] == [AGENTS]
    server = agents.get("/.well-known/oauth-authorization-server").json()
    assert server["issuer"] == AGENTS
    assert server["code_challenge_methods_supported"] == ["S256"]
    assert server["registration_endpoint"] == f"{AGENTS}/oauth/register"
    # Nothing of the API is on the public service.
    assert agents.get("/api/status").status_code == 404
    assert agents.get("/api/posts").status_code == 404


def test_only_claude_return_addresses_can_register(agents):
    refused = agents.post("/oauth/register", json={"redirect_uris": ["https://evil.example/cb"]})
    assert refused.status_code == 400 and refused.json()["error"] == "invalid_redirect_uri"
    assert agents.post("/oauth/register", json={"redirect_uris": []}).status_code == 400
    assert agents.post("/oauth/register", content=b"nope").status_code == 400
    # Claude Code: a loopback address, whatever port it is listening on this time.
    client_id = register(agents, ["http://localhost/callback", "http://127.0.0.1/callback"])
    assert ask(agents, client_id, "http://localhost:51234/callback").status_code == 302
    assert ask(agents, client_id, "http://localhost:51234/elsewhere").status_code == 400
    assert ask(agents, client_id, "https://evil.example/cb").status_code == 400
    assert ask(agents, "not-a-client").status_code == 400


def test_a_request_must_be_well_formed(agents):
    client_id = register(agents)
    assert query(ask(agents, client_id, code_challenge_method="plain"))["error"] == "invalid_request"
    assert query(ask(agents, client_id, response_type="token"))["error"] == "unsupported_response_type"
    assert query(ask(agents, client_id, resource="https://other.example/mcp"))["error"] == "invalid_target"


def test_connecting_and_refreshing(client, agents):
    got = connect(client, agents)
    assert got["token_type"] == "Bearer" and got["expires_in"] == 3600
    assert rpc(agents, got["access_token"], "tools/list").status_code == 200
    assert rpc(agents, "made-up", "tools/list").status_code == 401

    listed = client.get("/api/agents/connections").json()
    assert [c["name"] for c in listed] == ["Claude"]
    assert listed[0]["person"]["email"] == "pat@example.org" and not listed[0]["may_schedule"]

    fresh = agents.post(
        "/oauth/token",
        data={"grant_type": "refresh_token", "refresh_token": got["refresh_token"], "client_id": got["client_id"]},
    )
    assert fresh.status_code == 200, fresh.text
    # The old access token went with the old refresh token.
    assert rpc(agents, got["access_token"], "tools/list").status_code == 401
    assert rpc(agents, fresh.json()["access_token"], "tools/list").status_code == 200

    # The old refresh token again: it leaked, so the connection is closed.
    again = agents.post(
        "/oauth/token", data={"grant_type": "refresh_token", "refresh_token": got["refresh_token"]}
    )
    assert again.status_code == 400 and again.json()["error"] == "invalid_grant"
    assert rpc(agents, fresh.json()["access_token"], "tools/list").status_code == 401
    assert client.get("/api/agents/connections").json() == []


def test_a_code_is_exchanged_once_with_its_proof(client, agents):
    client_id = register(agents)
    request_id = query(ask(agents, client_id))["request"]
    code = query(client.post(f"/api/agents/requests/{request_id}/approve", json={}).json()["redirect"])["code"]
    # Already answered: it cannot be approved or declined again.
    assert client.post(f"/api/agents/requests/{request_id}/approve", json={}).status_code == 409
    for wrong in ({"code_verifier": "w" * 64}, {"redirect_uri": "http://localhost/callback"}, {"client_id": register(agents)}):
        refused = exchange(agents, client_id, code, **wrong)
        assert refused.status_code == 400 and refused.json()["error"] == "invalid_grant"
    assert exchange(agents, client_id, "made-up").status_code == 400
    tokens = exchange(agents, client_id, code).json()
    assert rpc(agents, tokens["access_token"], "tools/list").status_code == 200
    # The code again: refused, and what it gave is taken back.
    assert exchange(agents, client_id, code).status_code == 400
    assert rpc(agents, tokens["access_token"], "tools/list").status_code == 401


def test_declining_and_approval_needs_the_app(client, agents, settings):
    client_id = register(agents)
    request_id = query(ask(agents, client_id))["request"]
    # Approval is a signed-in person's, from our own pages.
    bare = TestClient(create_app(settings), follow_redirects=False)
    assert bare.post(f"/api/agents/requests/{request_id}/approve", json={}).status_code in (401, 403)
    assert agents.post(f"/api/agents/requests/{request_id}/approve", json={}).status_code == 404
    back = query(client.post(f"/api/agents/requests/{request_id}/deny").json()["redirect"])
    assert back["error"] == "access_denied" and back["state"] == "s1"
    assert client.get(f"/api/agents/requests/{request_id}").status_code == 404
    assert client.get("/api/agents/connections").json() == []


def test_revoking(client, agents, settings):
    got = connect(client, agents)
    connection = client.get("/api/agents/connections").json()[0]
    # It acts as Pat, so only Pat lets it schedule; anyone can cut it off.
    sam = as_(settings, "sam@example.org")
    assert sam.patch(f"/api/agents/connections/{connection['id']}", json={"may_schedule": True}).status_code == 403
    assert client.patch(f"/api/agents/connections/{connection['id']}", json={"may_schedule": True}).json()["may_schedule"]
    assert sam.delete(f"/api/agents/connections/{connection['id']}").json() == {"outcome": "revoked"}
    assert rpc(agents, got["access_token"], "tools/list").status_code == 401
    refused = agents.post(
        "/oauth/token", data={"grant_type": "refresh_token", "refresh_token": got["refresh_token"]}
    )
    assert refused.status_code == 400


# --- the tools --------------------------------------------------------------------


def test_the_guide_says_who_and_what(client, agents, network):
    connect_bluesky(client, network)
    token = connect(client, agents)["access_token"]
    tools = {t["name"]: t for t in rpc(agents, token, "tools/list").json()["result"]["tools"]}
    assert {"guide", "plan_post", "write_post", "mark_ready", "schedule_post", "get_campaign"} <= set(tools)
    assert not {"delete_post", "delete_campaign"} & set(tools)
    assert tools["guide"]["annotations"]["readOnlyHint"] is True

    told = call(agents, token, "guide")
    assert told["you_act_as"]["name"] == "pat" and told["you_act_as"]["connection"] == "Claude"
    assert "email" not in told["you_act_as"]
    assert any("schedule a post" in line for line in told["you_may_not"])
    assert told["networks"]["bluesky"] == {"max_length": 300, "needs_image": False}
    assert told["accounts"][0]["whose"] == "official" and told["accounts"][0]["posting"] == "by the app"
    assert "to write" in told["post_steps"]
    # The team's voice reaches the agent as soon as a person writes it.
    assert told["voice"]["text"] is None and "not written one" in told["voice"]["note"]
    assert client.get("/api/voice").json() == {"text": "", "updated_at": None, "updated_by": None}
    saved = client.put("/api/voice", json={"text": "  Plain and warm. Never use exclamation marks.\n"}).json()
    assert saved["text"] == "Plain and warm. Never use exclamation marks."
    assert saved["updated_by"]["email"] == "pat@example.org" and saved["updated_at"]
    voice = call(agents, token, "guide")["voice"]
    assert voice["text"] == saved["text"] and "note" not in voice
    assert client.put("/api/voice", json={"text": "x" * 20_001}).status_code == 422
    assert "set_voice" not in tools
    people = call(agents, token, "list_people")["people"]
    assert people == [{"id": people[0]["id"], "name": "pat", "me": True}]


def test_an_agent_plans_writes_and_marks_ready_but_a_person_schedules(client, agents, network):
    network.routes["createRecord"] = SENT
    account = connect_bluesky(client, network)
    token = connect(client, agents)["access_token"]

    campaign = call(agents, token, "create_campaign", name="Men's Health Month", starts_on="2027-06-01")
    assert campaign["tag"] == "mens-health-month" and campaign["status"] == "planning"
    event = call(agents, token, "add_event", title="Men's Health Week", starts_at="2027-06-14T00:00:00+00:00", campaign_id=campaign["id"])
    assert call(agents, token, "update_event", event_id=event["id"], place="Online")["place"] == "Online"

    planned = call(agents, token, "plan_post", brief="Launch announcement", when=soon(), campaign_id=campaign["id"])
    assert planned["step"] == "to write"
    assert planned["next"][0] == {"tool": "write_post", "allowed": True, "note": "Give it its words. It becomes a draft."}
    assert [n["tool"] for n in planned["next"]] == ["write_post", "record_posted"]

    draft = call(agents, token, "write_post", post_id=planned["id"], text="It starts today.", account_ids=[account])
    assert draft["step"] == "to finish" and draft["text"] == "It starts today."
    ready = call(agents, token, "mark_ready", post_id=planned["id"])
    assert ready["step"] == "ready to schedule"
    blocked = next(n for n in ready["next"] if n["tool"] == "schedule_post")
    assert blocked["allowed"] is False and "may not schedule" in blocked["why"]

    # The rule itself, not only the advice.
    assert "may not schedule" in call(agents, token, "schedule_post", post_id=planned["id"])
    assert "may not schedule" in call(agents, token, "schedule_post", post_id=planned["id"], when="now")
    assert network.count("createRecord") == 0

    whole = call(agents, token, "get_campaign", campaign_id=campaign["id"])
    assert [e["title"] for e in whole["events"]] == ["Men's Health Week"]
    assert [p["step"] for p in whole["posts"]] == ["ready to schedule"]
    assert whole["waiting_on_you"] == [planned["id"]]
    assert [p["id"] for p in call(agents, token, "list_todo")["posts"]] == [planned["id"]]
    assert call(agents, token, "list_posts", step="to write")["posts"] == []

    # A person schedules it; the agent may then no longer change it.
    assert client.patch(f"/api/posts/{planned['id']}", json={"draft": False}).status_code == 200
    assert "may not schedule" in call(agents, token, "write_post", post_id=planned["id"], text="Changed")
    seen = call(agents, token, "get_post", post_id=planned["id"])
    assert seen["step"] == "scheduled" and seen["next"][0]["allowed"] is False

    # What it did is in the log as Pat, through the agent.
    log = client.get("/api/activity").json()
    drafted = next(a for a in log if a["action"] == "drafted")
    assert drafted["actor"]["email"] == "pat@example.org" and drafted["via"] == "agent Claude"
    by_person = next(a for a in log if a["action"] == "scheduled")
    assert by_person["via"] is None


def test_an_agent_allowed_to_schedule(client, agents, network):
    network.routes["createRecord"] = SENT
    account = connect_bluesky(client, network)
    token = connect(client, agents, may_schedule=True)["access_token"]
    assert any("schedule posts" in line for line in call(agents, token, "guide")["you_may"])

    post = call(agents, token, "plan_post", brief="News", text="Hello", account_ids=[account])
    assert "no time ahead" in call(agents, token, "schedule_post", post_id=post["id"])
    assert "future" in call(agents, token, "schedule_post", post_id=post["id"], when="2020-01-01T00:00:00+00:00")
    assert network.count("createRecord") == 0
    scheduled = call(agents, token, "schedule_post", post_id=post["id"], when=soon())
    assert scheduled["step"] == "scheduled"
    assert [(n["tool"], n["allowed"]) for n in scheduled["next"]] == [("write_post", True), ("record_posted", True)]
    assert network.count("createRecord") == 0  # not until its time


def test_an_agent_records_something_done_in_person_without_a_link(client, agents):
    flyers = client.post("/api/accounts/manual", json={"platform": "inperson", "handle": "Flyers"}).json()
    token = connect(client, agents)["access_token"]
    told = call(agents, token, "guide")["networks"]["inperson"]
    assert told["no_link"] is True and "Nothing is posted online" in told["by_hand_only"]
    post = call(agents, token, "plan_post", brief="Flyer run", text="Walk with us", account_ids=[flyers["id"]])
    assert client.patch(f"/api/posts/{post['id']}", json={"draft": False}).status_code == 200

    waiting = call(agents, token, "get_post", post_id=post["id"])
    record = next(n for n in waiting["next"] if n["tool"] == "record_posted")
    target = waiting["accounts"][0]["target_id"]
    assert "no link" in record["note"]
    out = call(agents, token, "record_posted", target_id=target, note="Library, both cafes")
    assert out["accounts"][0]["status"] == "published" and out["step"] == "to review"


def test_posting_by_hand_review_and_comments(client, agents):
    account = client.post("/api/accounts/manual", json={"platform": "facebook", "handle": "ourpage"}).json()
    token = connect(client, agents)["access_token"]
    post = call(agents, token, "plan_post", brief="Page post", text="Hello page", account_ids=[account["id"]])
    # A person schedules it for now: it waits only for its page to be posted to.
    assert client.patch(f"/api/posts/{post['id']}", json={"draft": False}).status_code == 200

    waiting = call(agents, token, "get_post", post_id=post["id"])
    assert waiting["step"] == "to post by hand"
    record = next(n for n in waiting["next"] if n["tool"] == "record_posted")
    target = waiting["accounts"][0]["target_id"]
    assert record["allowed"] and target in record["note"]
    assert "Paste the link" in call(agents, token, "record_posted", target_id=target, url="https://example.org/x")
    out = call(agents, token, "record_posted", target_id=target, url="https://facebook.com/ourpage/posts/1")
    assert out["accounts"][0]["status"] == "published"
    # Nothing is left to send, so it is out, and waits for a look.
    assert out["step"] == "to review" and out["next"] == [{"tool": "mark_reviewed", "allowed": True}]
    done = call(agents, token, "mark_reviewed", post_id=post["id"])
    assert done["step"] == "done" and done["next"] == []
    assert call(agents, token, "list_todo")["posts"] == []

    made = call(agents, token, "add_comment", on="post", id=post["id"], body="Posted it.")
    assert made["body"] == "Posted it."
    assert call(agents, token, "get_post", post_id=post["id"])["comments"][0]["from"]["name"] == "pat"
    assert "not a post id" in call(agents, token, "get_post", post_id="nope")
    assert call(agents, token, "get_post", post_id="00000000-0000-0000-0000-000000000009").endswith("No such post")


def test_the_calendar_and_bad_input(client, agents):
    token = connect(client, agents)["access_token"]
    campaign = call(agents, token, "create_campaign", name="Spring")
    call(agents, token, "add_event", title="Launch", starts_at="2027-03-02T10:00:00+00:00", campaign_id=campaign["id"])
    call(agents, token, "add_event", title="Other", starts_at="2027-03-03T10:00:00+00:00")
    found = call(agents, token, "get_calendar", start="2027-03-01", end="2027-03-31")
    assert [e["title"] for e in found["events"]] == ["Launch", "Other"]
    only = call(agents, token, "get_calendar", start="2027-03-01", end="2027-03-31", campaign_id=campaign["id"])
    assert [e["title"] for e in only["events"]] == ["Launch"]
    assert "not a date" in call(agents, token, "get_calendar", start="March", end="2027-03-31")
    assert "time zone" in call(agents, token, "add_event", title="No zone", starts_at="2027-03-02T10:00:00")
    assert "cannot end before" in call(agents, token, "update_campaign", campaign_id=campaign["id"], starts_on="2027-03-10", ends_on="2027-03-01")
    updated = call(agents, token, "update_campaign", campaign_id=campaign["id"], status="active", brief="Why we do it")
    assert updated["status"] == "active" and updated["brief"] == "Why we do it"
    # A task is not an event, and an agent has no way to make one.
    task = client.post("/api/items", json={"title": "A task"}).json()
    assert call(agents, token, "update_event", event_id=task["id"], title="x").endswith("No such event")


def test_an_agent_records_a_post_a_person_already_made(client, agents):
    client.post("/api/accounts/manual", json={"platform": "tiktok", "handle": "@institute"})
    token = connect(client, agents)["access_token"]
    post = call(agents, token, "plan_post", brief="Clip from the rally")
    offered = next(n for n in post["next"] if n["tool"] == "record_posted")
    assert offered["allowed"] and "already posted" in offered["note"]

    link = "https://www.tiktok.com/@institute/video/7300000000000000001"
    out = call(agents, token, "record_posted", post_id=post["id"], url=link, posted_at="2026-01-05T09:00:00-08:00")
    assert out["step"] == "to review" and out["when"].startswith("2026-01-05T17:00")
    assert [(a["handle"], a["by_hand"], a["url"]) for a in out["accounts"]] == [("@institute", True, link)]

    # One that was never in the plan, in a single call.
    extra = call(agents, token, "record_posted", url=link.replace("001", "002"), text="Behind the scenes")
    assert extra["step"] == "to review" and extra["id"] != post["id"]
    assert "words" in call(agents, token, "record_posted", url=link.replace("001", "003"))
