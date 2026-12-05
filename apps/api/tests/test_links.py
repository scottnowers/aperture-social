"""Measured links: the short address, what a visit records, and the QR code."""

import asyncio
import dataclasses
import re
import uuid
from xml.etree import ElementTree as ET
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, update

from aperture_social_api import db, links, publishing
from aperture_social_api.main import create_app
from aperture_social_api.models import Click, LinkDay, LinkSalt

from test_agents import AGENTS, call, connect

GO = "https://go.test"
PHONE = {"user-agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0) Mobile Safari", "x-forwarded-for": "203.0.113.7, 10.0.0.1"}


@pytest.fixture
def settings(settings):
    return dataclasses.replace(settings, links_url=GO, agents_url=AGENTS, public_url="https://social.test")


@pytest.fixture
def go(settings):
    """The public redirect service."""
    app = create_app(dataclasses.replace(settings, role="links"))
    return TestClient(app, base_url=GO, follow_redirects=False)


def make(client, **fields) -> dict:
    made = client.post("/api/links", json={"destination": "https://example.org/join", "label": "Join", **fields})
    assert made.status_code == 200, made.text
    return made.json()


def test_a_link_gets_a_generated_address_or_a_chosen_name(client):
    assert client.get("/api/status").json()["links_url"] == GO
    link = make(client)
    assert len(link["slug"]) == 6 and set(link["slug"]) <= set(links.ALPHABET)
    assert link["url"] == f"{GO}/{link['slug']}" and link["clicks"] == 0

    named = make(client, slug="MHW")
    assert named["url"] == f"{GO}/mhw"
    taken = client.post("/api/links", json={"destination": "https://example.org", "slug": "mhw"})
    assert taken.status_code == 409 and "never reused" in taken.json()["detail"]
    for bad in ("a", "has space", "-lead", "health", "x" * 64):
        refused = client.post("/api/links", json={"destination": "https://example.org", "slug": bad})
        assert refused.status_code in (400, 422), bad
    for bad in ("http://example.org", "javascript:alert(1)", "https://localhost", "example.org", ""):
        assert client.post("/api/links", json={"destination": bad}).status_code == 400, bad
    assert client.post("/api/links", json={"destination": "https://example.org", "channel": "carrier-pigeon"}).status_code == 400

    # The address never changes; where it goes can.
    assert client.patch(f"/api/links/{named['id']}", json={"slug": "other"}).status_code == 400
    moved = client.patch(f"/api/links/{named['id']}", json={"destination": "https://example.org/new"}).json()
    assert moved["destination"] == "https://example.org/new" and moved["slug"] == "mhw"
    assert [l["slug"] for l in client.get("/api/links").json()] == ["mhw", link["slug"]]


def test_a_link_made_for_an_in_person_post_takes_its_campaign_and_channel(client, go):
    campaign = client.post("/api/campaigns", json={"name": "Walk Week"}).json()
    flyers = client.post("/api/accounts/manual", json={"platform": "inperson", "handle": "Flyers"}).json()
    post = client.post(
        "/api/posts",
        json={"text": "Walk with us", "account_ids": [flyers["id"]], "campaign_id": campaign["id"], "draft": True},
    ).json()
    assert post["links"] == []

    link = make(client, slug="walk", post_id=post["id"], label="Flyer QR")
    assert link["post_id"] == post["id"] and link["channel"] == "inperson"
    assert link["campaign"]["id"] == campaign["id"]
    assert go.get("/walk", headers=PHONE).headers["location"] == (
        "https://example.org/join?utm_source=inperson&utm_medium=offline&utm_campaign=walk-week"
    )
    other = make(client)
    assert [l["id"] for l in client.get(f"/api/links?post_id={post['id']}").json()] == [link["id"]]
    assert len(client.get("/api/links").json()) == 2 and other["post_id"] is None
    shown = next(p for p in client.get("/api/posts").json() if p["id"] == post["id"])
    assert [(l["slug"], l["label"]) for l in shown["links"]] == [("walk", "Flyer QR")]

    assert client.post(
        "/api/links", json={"destination": "https://example.org", "post_id": str(uuid.uuid4())}
    ).status_code == 400
    # A link that stops working leaves the post.
    client.patch(f"/api/links/{link['id']}", json={"archived": True})
    assert next(p for p in client.get("/api/posts").json() if p["id"] == post["id"])["links"] == []


def test_a_link_used_in_person_is_tagged_offline(client, go):
    make(client, slug="flyer", channel="inperson", destination="https://example.org/join")
    sent = go.get("/flyer", headers=PHONE)
    assert sent.headers["location"] == "https://example.org/join?utm_source=inperson&utm_medium=offline"


def test_following_a_link_redirects_and_counts_people_not_robots(client, go, settings):
    campaign = client.post("/api/campaigns", json={"name": "Men's Health Week"}).json()
    link = make(client, slug="mhw", campaign_id=campaign["id"], channel="print", destination="https://example.org/join?ref=a&utm_source=keep")

    sent = go.get("/mhw", headers={**PHONE, "referer": "https://news.example.com/story"})
    assert sent.status_code == 302 and sent.headers["cache-control"] == "no-store"
    # The campaign's tag is added; what the destination already says is left alone.
    assert sent.headers["location"] == (
        "https://example.org/join?ref=a&utm_source=keep&utm_medium=print&utm_campaign=mens-health-week"
    )
    assert go.get("/MHW", headers=PHONE).status_code == 302  # the same person again
    assert go.get("/mhw", headers={**PHONE, "x-forwarded-for": "198.51.100.9"}).status_code == 302

    # Programs are sent on too, and kept out of the numbers.
    assert go.head("/mhw", headers=PHONE).status_code == 302
    assert go.get("/mhw", headers={"user-agent": "Twitterbot/1.0"}).status_code == 302
    assert go.get("/mhw", headers={"user-agent": "facebookexternalhit/1.1"}).status_code == 302
    assert go.get("/mhw", headers={"user-agent": ""}).status_code == 302

    seen = client.get(f"/api/links/{link['id']}").json()
    assert (seen["clicks"], seen["visitors"], seen["last_7_days"]) == (3, 2, 3)
    assert seen["devices"] == {"phone": 3}
    assert seen["referrers"][0] == {"host": "direct, or not given", "clicks": 2}
    assert {"host": "news.example.com", "clicks": 1} in seen["referrers"]
    assert seen["days"][0]["clicks"] == 3 and seen["days"][0]["visitors"] == 2

    # Nothing that identifies anyone is kept.
    async def rows():
        async with db.session(settings) as s:
            return (await s.scalars(select(Click))).all()

    for row in asyncio.run(rows()):
        assert "203.0.113.7" not in row.visitor and len(row.visitor) == 64

def test_what_is_not_a_link(client, go):
    make(client, slug="mhw")
    for path in ("/nope", "/a", "/health-check-not", "/has%20space"):
        assert go.get(path, headers=PHONE).status_code == 404
    assert "not in use" in go.get("/nope").text
    assert go.get("/robots.txt").text.startswith("User-agent: *\nDisallow: /")
    assert go.get("/health").json()["role"] == "links"
    # Nothing else of the app is on the public service.
    assert go.get("/api/links").status_code == 404
    assert go.post("/api/links", json={"destination": "https://example.org"}).status_code in (404, 405)

    link = client.get("/api/links").json()[0]
    assert client.patch(f"/api/links/{link['id']}", json={"archived": True}).json()["archived"] is True
    assert go.get("/mhw", headers=PHONE).status_code == 404
    assert client.get("/api/links").json() == []
    assert [l["slug"] for l in client.get("/api/links?archived=true").json()] == ["mhw"]
    # Archived, its name is still taken.
    assert client.post("/api/links", json={"destination": "https://example.org", "slug": "mhw"}).status_code == 409


def test_old_clicks_become_daily_totals(client, go, settings):
    link = make(client, slug="old")
    for address in ("203.0.113.1", "203.0.113.2", "203.0.113.1"):
        go.get("/old", headers={**PHONE, "x-forwarded-for": address})
    go.get("/old", headers={"user-agent": "Slackbot"})

    async def age_and_tidy():
        async with db.session(settings) as s:
            await s.execute(update(Click).values(at=publishing.now() - timedelta(days=40)))
            await s.execute(update(LinkSalt).values(day=publishing.now().date() - timedelta(days=40)))
        await links.tidy(settings)
        await links.tidy(settings)  # a second run adds nothing
        async with db.session(settings) as s:
            return (
                (await s.scalars(select(Click))).all(),
                (await s.scalars(select(LinkDay))).all(),
                (await s.scalars(select(LinkSalt))).all(),
            )

    clicks, days, salts = asyncio.run(age_and_tidy())
    assert clicks == [] and salts == []
    assert [(d.clicks, d.visitors) for d in days] == [(3, 2)]
    go.get("/old", headers=PHONE)  # today's
    seen = client.get(f"/api/links/{link['id']}").json()
    assert (seen["clicks"], seen["visitors"], seen["last_7_days"]) == (4, 3, 1)


def test_the_qr_code_draws_the_short_address(client, settings):
    link = make(client, slug="mhw")
    svg = client.get(f"/api/links/{link['id']}/qr")
    assert svg.status_code == 200 and svg.headers["content-type"].startswith("image/svg+xml")
    assert svg.text.startswith("<svg")
    png = client.get(f"/api/links/{link['id']}/qr?format=png")
    assert png.headers["content-type"] == "image/png" and png.content.startswith(b"\x89PNG")
    assert client.get(f"/api/links/{link['id']}/qr?format=gif").status_code == 400
    # Without a hostname for links, nothing can be made or drawn.
    bare = TestClient(create_app(dataclasses.replace(settings, links_url="")), headers=client.headers)
    assert bare.post("/api/links", json={"destination": "https://example.org"}).status_code == 404
    assert bare.get(f"/api/links/{link['id']}/qr").status_code == 404


MARK = """<?xml version="1.0"?>
<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" viewBox="0 0 100 100" onload="alert(1)">
  <title>Our mark</title>
  <defs><clipPath id="c"><circle cx="50" cy="50" r="44"/></clipPath></defs>
  <circle cx="50" cy="50" r="46" fill="#fff" stroke="#000" stroke-width="4" onclick="alert(2)"/>
  <g clip-path="url(#c)"><polygon points="46,80 46,42 57,21 68,42 68,80" fill="url(https://example.org/x.svg#p)"/></g>
</svg>"""


def test_a_team_puts_its_own_mark_in_the_middle_of_its_qr_codes(client):
    link = make(client, slug="mhw")
    plain = client.get(f"/api/links/{link['id']}/qr").text
    assert client.get("/api/qr-mark").json()["svg"] is None

    saved = client.put("/api/qr-mark", json={"svg": MARK, "size": 0.3, "pad": "round"}).json()
    assert (saved["size"], saved["pad"]) == (0.3, "round")
    # Only shapes are kept: nothing that runs, and nothing fetched from elsewhere.
    kept = saved["svg"]
    assert "<polygon" in kept and 'clip-path="url(#c)"' in kept and 'viewBox="0 0 100 100"' in kept
    for gone in ("onload", "onclick", "alert", "example.org", "title", "xlink"):
        assert gone not in kept

    code = client.get(f"/api/links/{link['id']}/qr")
    assert code.headers["content-type"].startswith("image/svg+xml")
    assert "default-src 'none'" in code.headers["content-security-policy"]
    assert "<polygon" in code.text and code.text != plain
    # Squares under the mark are left out, at the highest error correction to make up for it.
    squares = ET.fromstring(code.text)
    side = int(squares.get("viewBox").split()[2])
    assert int(squares.get("width")) > int(ET.fromstring(plain).get("width"))
    runs = [(int(x), int(y), int(w)) for x, y, w in re.findall(r"M(\d+) (\d+)h(\d+)", squares[0].get("d"))]
    assert runs and not any(y == side // 2 and x <= side // 2 < x + w for x, y, w in runs)
    inner = squares[1]
    assert abs(float(inner.get("x")) + float(inner.get("width")) / 2 - side / 2) < 0.01
    assert 0.25 * (side - 8) < float(inner.get("width")) <= 0.3 * (side - 8) + 0.01

    assert client.get(f"/api/links/{link['id']}/qr?plain=true").text == plain
    assert client.get(f"/api/links/{link['id']}/qr?format=png").content.startswith(b"\x89PNG")
    assert "<polygon" in client.get("/api/qr-mark/preview").text

    # Its size and edge change without sending the file again.
    assert client.put("/api/qr-mark", json={"size": 0.2, "pad": "square"}).json()["svg"] == kept
    assert client.put("/api/qr-mark", json={"svg": MARK, "size": 0.9}).status_code == 422

    assert client.delete("/api/qr-mark").json()["svg"] is None
    assert client.get(f"/api/links/{link['id']}/qr").text == plain
    assert client.put("/api/qr-mark", json={"size": 0.2}).status_code == 400


@pytest.mark.parametrize(
    ("svg", "said"),
    [
        ("hello", "not a readable SVG"),
        ("<html xmlns='http://www.w3.org/1999/xhtml'/>", "not an SVG"),
        ("<svg xmlns='http://www.w3.org/2000/svg'><rect width='1' height='1'/></svg>", "viewBox"),
        ("<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 10 10'><script>alert(1)</script></svg>", "<script>"),
        ("<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 10 10'><image href='https://example.org/a.png'/></svg>", "<image>"),
        ("<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 10 10'><text>Hi</text></svg>", "outlines"),
        ("<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 10 10'><g/></svg>", "no shapes"),
        ("<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 100 10'><rect width='1' height='1'/></svg>", "four times"),
        ("<!DOCTYPE svg [<!ENTITY a 'b'>]><svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 1 1'><rect/></svg>", "DOCTYPE"),
    ],
)
def test_a_mark_that_is_not_plain_shapes_is_refused_with_what_to_change(client, svg, said):
    refused = client.put("/api/qr-mark", json={"svg": svg})
    assert refused.status_code == 400 and said in refused.json()["detail"]
    assert client.get("/api/qr-mark").json()["svg"] is None


def test_an_agent_makes_and_reads_links(client, settings, go):
    app = create_app(dataclasses.replace(settings, role="agents"))
    with TestClient(app, base_url=AGENTS, follow_redirects=False) as agents:
        token = connect(client, agents)["access_token"]
        assert any("create_link" in line for line in call(agents, token, "guide")["you_may"])
        made = call(agents, token, "create_link", destination="https://example.org/join", label="Poster, Eastgate", channel="print", name="eastgate")
        assert made["url"] == f"{GO}/eastgate" and made["channel"] == "print"
        go.get("/eastgate", headers=PHONE)
        listed = call(agents, token, "list_links")["links"]
        assert [(l["label"], l["clicks"]) for l in listed] == [("Poster, Eastgate", 1)]
        assert "already in use" in call(agents, token, "create_link", destination="https://example.org", label="Again", name="eastgate")
        assert "https address" in call(agents, token, "create_link", destination="http://example.org", label="Plain")
