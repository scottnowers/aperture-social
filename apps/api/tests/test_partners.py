"""Partners: who a campaign asks to pass its content on, what was asked, and
the links to what they posted."""

import dataclasses

import pytest
from fastapi.testclient import TestClient

from aperture_social_api.main import create_app

from test_agents import AGENTS, call, connect

GO = "https://go.test"
PHONE = {"user-agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0) Mobile Safari", "x-forwarded-for": "203.0.113.7"}


@pytest.fixture
def settings(settings):
    return dataclasses.replace(settings, links_url=GO, agents_url=AGENTS, public_url="https://social.test")


def ok(response) -> dict:
    assert response.status_code == 200, response.text
    return response.json()


def partner(client, name="Riverside Food Bank", **fields) -> dict:
    return ok(client.post("/api/partners", json={"name": name, **fields}))


def campaign(client, name="Spring drive") -> dict:
    return ok(client.post("/api/campaigns", json={"name": name}))


def ask(client, c, p, **fields) -> dict:
    return ok(client.post("/api/asks", json={"campaign_id": c["id"], "partner_id": p["id"], **fields}))


def test_a_partner_is_a_name_a_note_and_channels(client):
    made = partner(
        client,
        notes="Shares our volunteer calls.",
        channels=[
            {"platform": "bluesky", "handle": "@riverside.example.org"},
            {"platform": "reddit", "handle": "u/riverside"},
            {"platform": "mastodon", "handle": "riverside@example.social"},
        ],
    )
    assert made["slug"] == "riverside-food-bank"
    assert [(c["platform"], c["handle"], c["service_url"]) for c in made["channels"]] == [
        ("bluesky", "@riverside.example.org", "https://bsky.app"),
        ("reddit", "u/riverside", "https://reddit.com"),
        ("mastodon", "@riverside@example.social", "https://example.social"),
    ]
    # Listed once: the same name again is refused, the same channel again changes nothing.
    assert client.post("/api/partners", json={"name": "riverside food bank"}).status_code == 409
    again = ok(client.post(f"/api/partners/{made['id']}/channels", json={"platform": "reddit", "handle": "Riverside"}))
    assert len(again["channels"]) == 3
    for bad in (
        {"platform": "mastodon", "handle": "riverside"},  # which server?
        {"platform": "inperson", "handle": "Noticeboard"},
        {"platform": "bluesky", "handle": "not a handle"},
    ):
        assert client.post(f"/api/partners/{made['id']}/channels", json=bad).status_code == 400, bad
    assert client.post("/api/partners", json={"name": "  "}).status_code == 400

    # Renaming keeps the tag on their links; archiving hides them from the list.
    renamed = ok(client.patch(f"/api/partners/{made['id']}", json={"name": "Riverside Pantry"}))
    assert (renamed["name"], renamed["slug"]) == ("Riverside Pantry", "riverside-food-bank")
    gone = renamed["channels"][1]["id"]
    assert ok(client.delete(f"/api/partner-channels/{gone}")) == {"outcome": "removed"}
    ok(client.patch(f"/api/partners/{made['id']}", json={"archived": True}))
    assert client.get("/api/partners").json() == []
    assert [p["name"] for p in client.get("/api/partners?archived=true").json()] == ["Riverside Pantry"]


def test_an_ask_moves_from_to_ask_to_done_when_their_link_is_recorded(client):
    c = campaign(client)
    p = partner(client, channels=[{"platform": "x", "handle": "riverside"}, {"platform": "mastodon", "handle": "riverside@example.social"}])
    a = ask(client, c, p, kind="quote", note="Quote our launch post")
    me = client.get("/api/people").json()[0]["id"]
    assert (a["status"], a["kind"], a["owner"]["id"], a["partner"]["name"]) == ("to_ask", "quote", me, p["name"])
    assert [x["id"] for x in client.get("/api/inbox").json()["asks"]] == [a["id"]]
    assert client.get(f"/api/campaigns/{c['id']}").json()["counts"]["asks_open"] == 1

    # Done is not something a person sets: it follows from the link.
    assert client.patch(f"/api/asks/{a['id']}", json={"status": "done"}).status_code == 400
    assert client.patch(f"/api/asks/{a['id']}", json={"status": "maybe"}).status_code == 400
    assert client.post("/api/asks", json={"campaign_id": c["id"], "partner_id": p["id"], "kind": "favour"}).status_code == 400
    asked = ok(client.patch(f"/api/asks/{a['id']}", json={"status": "asked"}))
    assert asked["status"] == "asked" and asked["asked_at"]
    assert ok(client.patch(f"/api/asks/{a['id']}", json={"status": "agreed"}))["status"] == "agreed"

    post = f"/api/asks/{a['id']}/engagements"
    for bad in (
        "http://x.com/riverside/status/1",  # not https
        "https://example.org/blog/us",  # not a network
        "https://other.social/@riverside/1",  # not a server they are on
    ):
        assert client.post(post, json={"url": bad}).status_code == 400, bad
    done = ok(client.post(post, json={"url": "https://x.com/riverside/status/1"}))
    assert done["status"] == "done" and done["done_at"]
    assert [(e["platform"], e["handle"]) for e in done["engagements"]] == [("x", "@riverside")]
    assert client.post(post, json={"url": "https://x.com/riverside/status/1"}).status_code == 409
    # A second network: the link is on the server of their Mastodon channel.
    both = ok(client.post(post, json={"url": "https://example.social/@riverside/112"}))
    assert [e["platform"] for e in both["engagements"]] == ["x", "mastodon"]

    assert client.get("/api/inbox").json()["asks"] == []
    counts = client.get(f"/api/campaigns/{c['id']}").json()["counts"]
    assert (counts["asks_open"], counts["partner_posts"]) == (0, 2)
    seen = client.get(f"/api/partners/{p['id']}").json()
    assert seen["counts"] == {"asks_open": 0, "asks_done": 1, "posts": 2} and len(seen["asks"]) == 1
    said = [a["summary"] for a in client.get(f"/api/activity?campaign_id={c['id']}").json()]
    assert "Riverside Food Bank agreed to a quote post" in said
    assert "Riverside Food Bank posted on mastodon: a quote post" in said

    # An ask with a link is kept; with its links taken back it is agreed again.
    assert client.delete(f"/api/asks/{a['id']}").status_code == 409
    assert client.patch(f"/api/asks/{a['id']}", json={"status": "declined"}).status_code == 409
    for e in both["engagements"]:
        back = ok(client.delete(f"/api/engagements/{e['id']}"))
    assert back["status"] == "agreed" and back["engagements"] == []
    assert ok(client.delete(f"/api/asks/{a['id']}")) == {"outcome": "removed"}
    # A campaign with an ask in it is archived, not deleted.
    ask(client, c, p)
    assert client.delete(f"/api/campaigns/{c['id']}").status_code == 409


def test_an_ask_can_be_about_one_of_our_posts_and_given_to_a_teammate(client):
    c, p = campaign(client), partner(client)
    post = ok(client.post("/api/posts", json={"text": "We launch on Friday", "draft": True, "account_ids": [], "campaign_id": c["id"]}))
    mate = TestClient(client.app, headers={**client.headers, "x-goog-iap-jwt-assertion": "sam@example.org"})
    sam = next(x for x in mate.get("/api/people").json() if x["email"] == "sam@example.org")["id"]
    a = ask(client, c, p, post_id=post["id"], owner_id=sam, due_on="2027-03-01")
    assert a["post"]["text"] == "We launch on Friday" and a["due_on"] == "2027-03-01"
    assert client.get("/api/inbox").json()["asks"] == []
    assert [x["id"] for x in mate.get("/api/inbox").json()["asks"]] == [a["id"]]
    assert [x["id"] for x in client.get("/api/inbox?everyone=true").json()["asks"]] == [a["id"]]
    # It keeps its campaign and partner.
    other = partner(client, "Eastgate Library")
    assert client.patch(f"/api/asks/{a['id']}", json={"partner_id": other["id"]}).status_code == 400
    # An archived partner is not asked again.
    ok(client.patch(f"/api/partners/{other['id']}", json={"archived": True}))
    assert client.post("/api/asks", json={"campaign_id": c["id"], "partner_id": other["id"]}).status_code == 400


def test_a_link_made_for_a_partner_counts_their_visitors(client, settings):
    go = TestClient(create_app(dataclasses.replace(settings, role="links")), base_url=GO, follow_redirects=False)
    c, p = campaign(client), partner(client)
    a = ask(client, c, p, kind="shoutout")
    link = ok(client.post("/api/links", json={"destination": "https://example.org/join", "ask_id": a["id"], "slug": "rfb"}))
    assert (link["label"], link["campaign"]["id"], link["ask_id"]) == ("Riverside Food Bank", c["id"], a["id"])
    sent = go.get("/rfb", headers=PHONE)
    assert sent.headers["location"] == (
        "https://example.org/join?utm_source=riverside-food-bank&utm_medium=partner&utm_campaign=spring-drive"
    )
    seen = client.get(f"/api/asks?campaign_id={c['id']}").json()[0]["links"]
    assert [(k["slug"], k["clicks"]) for k in seen] == [("rfb", 1)]
    assert [k["slug"] for k in client.get(f"/api/links?ask_id={a['id']}").json()] == ["rfb"]
    assert client.post("/api/links", json={"destination": "https://example.org", "ask_id": c["id"]}).status_code == 400


def test_an_agent_keeps_partners_and_records_what_they_posted(client, settings):
    app = create_app(dataclasses.replace(settings, role="agents"))
    with TestClient(app, base_url=AGENTS, follow_redirects=False) as agents:
        token = connect(client, agents)["access_token"]
        guide = call(agents, token, "guide")
        assert any("partners" in line for line in guide["you_may"])
        assert any("contact a partner" in line for line in guide["you_may_not"])
        assert set(guide["partners"]["ask_steps"]) == {"to_ask", "asked", "agreed", "done", "declined"}

        c = campaign(client)
        p = call(agents, token, "add_partner", name="Riverside Food Bank", channels=[{"platform": "bluesky", "handle": "riverside.example.org"}])
        assert p["channels"] == [{"platform": "bluesky", "handle": "@riverside.example.org"}]
        assert "already a partner" in call(agents, token, "add_partner", name="Riverside Food Bank")
        more = call(agents, token, "add_partner", name="Riverside Food Bank", partner_id=p["id"], channels=[{"platform": "mastodon", "handle": "riverside@example.social"}])
        assert len(more["channels"]) == 2
        assert [x["name"] for x in call(agents, token, "list_partners")["partners"]] == ["Riverside Food Bank"]

        a = call(agents, token, "add_ask", campaign_id=c["id"], partner_id=p["id"], asks_for="repost", note="Repost the launch")
        assert a["step"] == "to_ask" and a["next"][0]["tool"] == "update_ask" and a["asking"]["name"] == "pat"
        assert [x["id"] for x in call(agents, token, "list_todo")["partner_asks"]] == [a["id"]]
        agreed = call(agents, token, "update_ask", ask_id=a["id"], status="agreed")
        assert agreed["step"] == "agreed" and agreed["next"][0]["tool"] == "record_engagement"
        link = call(agents, token, "create_link", destination="https://example.org/join", label="", ask_id=a["id"])
        assert link["ask_id"] == a["id"] and link["label"] == "Riverside Food Bank"
        assert "not a network" in call(agents, token, "record_engagement", ask_id=a["id"], url="https://example.org/x")
        done = call(agents, token, "record_engagement", ask_id=a["id"], url="https://bsky.app/profile/riverside.example.org/post/3k")
        assert done["step"] == "done" and done["posted"] == [
            {"platform": "bluesky", "url": "https://bsky.app/profile/riverside.example.org/post/3k"}
        ]
        seen = call(agents, token, "get_campaign", campaign_id=c["id"])
        assert [x["id"] for x in seen["partner_asks"]] == [a["id"]] and seen["partner_posts"] == 1
        assert seen["asks_waiting_on_you"] == []
        assert call(agents, token, "list_asks", step="done")["asks"][0]["links"][0]["url"] == link["url"]
