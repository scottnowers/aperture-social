"""Campaigns, plan items, drafts, the calendar, comments and the activity log."""

from datetime import UTC, date, datetime, timedelta

import httpx

from test_app import connect_bluesky

SENT = httpx.Response(200, json={"uri": "at://x", "cid": "c"})


def soon(**delta) -> str:
    return (datetime.now(UTC) + timedelta(**delta)).isoformat()


def campaign(client, **fields) -> dict:
    response = client.post("/api/campaigns", json={"name": "Spring Demonstration", **fields})
    assert response.status_code == 200, response.text
    return response.json()


def me(client) -> str:
    return client.get("/api/people").json()[0]["id"]


# --- campaigns ----------------------------------------------------------------


def test_campaign_gets_a_link_safe_slug_and_its_creator_as_owner(client):
    first = campaign(client, starts_on="2027-03-01", ends_on="2027-03-21")
    assert first["slug"] == "spring-demonstration"
    assert first["status"] == "planning" and first["owner"]["email"] == "pat@example.org"
    assert campaign(client)["slug"] == "spring-demonstration-2"  # never two the same

    changed = client.patch(
        f"/api/campaigns/{first['id']}", json={"status": "active", "brief": "Fill the square."}
    ).json()
    assert (changed["status"], changed["brief"], changed["starts_on"]) == (
        "active",
        "Fill the square.",
        "2027-03-01",
    )


def test_campaign_dates_colour_and_status_are_checked(client):
    assert client.post("/api/campaigns", json={"name": "  "}).status_code == 400
    bad = {"name": "x", "starts_on": "2027-03-02", "ends_on": "2027-03-01"}
    assert "before it starts" in client.post("/api/campaigns", json=bad).json()["detail"]
    assert client.post("/api/campaigns", json={"name": "x", "color": "blue"}).status_code == 400
    assert client.post("/api/campaigns", json={"name": "x", "status": "secret"}).status_code == 400


def test_only_an_empty_campaign_can_be_deleted(client):
    c = campaign(client)
    item = client.post("/api/items", json={"title": "Book the square", "campaign_id": c["id"]}).json()
    assert client.get("/api/campaigns").json()[0]["counts"]["items_open"] == 1
    assert client.delete(f"/api/campaigns/{c['id']}").status_code == 409

    client.delete(f"/api/items/{item['id']}")
    assert client.delete(f"/api/campaigns/{c['id']}").status_code == 200
    assert client.get("/api/campaigns").json() == []


# --- plan items -----------------------------------------------------------------


def test_items_move_across_the_board_and_record_who_finished_them(client):
    c = campaign(client)
    item = client.post(
        "/api/items",
        json={
            "title": "Print 200 placards",
            "campaign_id": c["id"],
            "assignee_id": me(client),
            "starts_at": soon(days=3),
            "status": "idea",
        },
    ).json()
    assert item["status"] == "idea" and item["campaign"]["name"] == "Spring Demonstration"
    assert item["assignee"]["email"] == "pat@example.org"

    done = client.patch(f"/api/items/{item['id']}", json={"status": "done"}).json()
    assert done["completed_via"] == "person" and done["completed_at"]
    reopened = client.patch(f"/api/items/{item['id']}", json={"status": "doing"}).json()
    assert reopened["completed_at"] is None and reopened["completed_via"] is None

    assert client.post("/api/items", json={"title": "x", "status": "soon"}).status_code == 400
    assert client.post("/api/items", json={"title": "x", "kind": "party"}).status_code == 400


def test_an_event_has_a_place_and_cannot_end_before_it_starts(client):
    event = client.post(
        "/api/items",
        json={
            "kind": "event",
            "title": "Demonstration at City Hall",
            "place": "City Hall steps",
            "starts_at": soon(days=10),
            "ends_at": soon(days=10, hours=3),
        },
    ).json()
    assert event["kind"] == "event" and event["place"] == "City Hall steps"
    backwards = {"ends_at": soon(days=9)}
    assert client.patch(f"/api/items/{event['id']}", json=backwards).status_code == 400


def test_a_task_linked_to_a_post_completes_when_the_post_is_published(client, network):
    account = connect_bluesky(client, network)
    network.routes["createRecord"] = SENT
    c = campaign(client)
    draft = client.post(
        "/api/posts", json={"text": "Join us Saturday", "draft": True, "campaign_id": c["id"]}
    ).json()
    task = client.post(
        "/api/items",
        json={"title": "Announce the date", "campaign_id": c["id"], "post_id": draft["id"]},
    ).json()
    other = client.post("/api/items", json={"title": "Unrelated", "campaign_id": c["id"]}).json()

    sent = client.patch(
        f"/api/posts/{draft['id']}", json={"draft": False, "account_ids": [account]}
    ).json()
    assert sent["status"] == "published"

    items = {i["id"]: i for i in client.get("/api/items").json()}
    assert items[task["id"]]["status"] == "done"
    assert items[task["id"]]["completed_via"] == "published"
    assert items[other["id"]]["status"] == "todo"

    log = [a["summary"] for a in client.get(f"/api/activity?campaign_id={c['id']}").json()]
    assert any("completed: its post was published" in line for line in log)
    assert any(line.endswith("published") for line in log)
    # The app did it, not a person.
    closed = [a for a in client.get("/api/activity").json() if "completed" in a["summary"]]
    assert closed[0]["actor"] is None


# --- drafts and editing ---------------------------------------------------------


def test_a_draft_needs_no_account_or_time_and_is_never_sent(client, network, settings):
    connect_bluesky(client, network)
    network.routes["createRecord"] = SENT
    draft = client.post("/api/posts", json={"text": "Not yet", "draft": True}).json()
    assert draft["status"] == "draft" and draft["scheduled_at"] is None and draft["targets"] == []

    import asyncio

    from aperture_social_api import publishing

    assert asyncio.run(publishing.tick(settings))["queued"] == 0
    assert network.count("createRecord") == 0
    # Sending is refused until it names an account.
    refused = client.patch(f"/api/posts/{draft['id']}", json={"draft": False})
    assert refused.status_code == 400 and "account" in refused.json()["detail"]
    assert client.delete(f"/api/posts/{draft['id']}").status_code == 200


def test_a_draft_is_checked_against_the_network_when_it_is_scheduled(client, network):
    account = connect_bluesky(client, network)
    draft = client.post(
        "/api/posts", json={"text": "x" * 301, "draft": True, "account_ids": [account]}
    ).json()
    assert draft["status"] == "draft"  # too long for Bluesky, but only a draft
    refused = client.patch(
        f"/api/posts/{draft['id']}", json={"draft": False, "scheduled_at": soon(hours=1)}
    )
    assert refused.status_code == 400 and "Too long" in refused.json()["detail"]

    ok = client.patch(
        f"/api/posts/{draft['id']}",
        json={"text": "Short enough", "draft": False, "scheduled_at": soon(hours=1)},
    ).json()
    assert ok["status"] == "scheduled" and ok["text"] == "Short enough"


def test_moving_a_scheduled_post_keeps_its_target_and_never_sends_it_early(client, network):
    account = connect_bluesky(client, network)
    network.routes["createRecord"] = SENT
    post = client.post(
        "/api/posts", json={"text": "Later", "account_ids": [account], "scheduled_at": soon(days=1)}
    ).json()
    target = post["targets"][0]["id"]

    moved = client.patch(f"/api/posts/{post['id']}", json={"scheduled_at": soon(days=2)}).json()
    assert moved["status"] == "scheduled" and moved["targets"][0]["id"] == target

    past = client.patch(f"/api/posts/{post['id']}", json={"scheduled_at": soon(days=-1)})
    assert past.status_code == 400 and "future" in past.json()["detail"]
    assert network.count("createRecord") == 0


def test_a_published_post_can_only_change_campaign(client, network):
    account = connect_bluesky(client, network)
    network.routes["createRecord"] = SENT
    c = campaign(client)
    post = client.post("/api/posts", json={"text": "Out", "account_ids": [account]}).json()

    assert client.patch(f"/api/posts/{post['id']}", json={"text": "Edited"}).status_code == 409
    tagged = client.patch(f"/api/posts/{post['id']}", json={"campaign_id": c["id"]}).json()
    assert tagged["campaign"]["id"] == c["id"] and tagged["text"] == "Out"
    assert [p["id"] for p in client.get(f"/api/posts?campaign_id={c['id']}").json()] == [post["id"]]
    assert client.get("/api/campaigns").json()[0]["counts"]["posts_published"] == 1


# --- calendar -------------------------------------------------------------------


def test_calendar_shows_posts_items_and_campaign_spans_in_range(client, network):
    account = connect_bluesky(client, network)
    today = date.today()
    c = campaign(
        client,
        starts_on=(today + timedelta(days=2)).isoformat(),
        ends_on=(today + timedelta(days=20)).isoformat(),
    )
    campaign(client, name="Next year", starts_on=(today + timedelta(days=300)).isoformat())
    client.post(
        "/api/posts",
        json={"text": "In range", "account_ids": [account], "scheduled_at": soon(days=5)},
    )
    client.post(
        "/api/posts",
        json={"text": "Far off", "account_ids": [account], "scheduled_at": soon(days=90)},
    )
    client.post("/api/posts", json={"text": "No date", "draft": True})
    client.post("/api/items", json={"title": "Permit due", "starts_at": soon(days=6)})
    client.post("/api/items", json={"title": "Rally", "kind": "event", "starts_at": soon(days=7)})
    client.post("/api/items", json={"title": "Someday"})

    view = client.get(
        f"/api/calendar?start={today.isoformat()}&end={(today + timedelta(days=30)).isoformat()}"
    ).json()
    assert [p["text"] for p in view["posts"]] == ["In range"]
    assert [i["title"] for i in view["items"]] == ["Rally"]  # dated events only, not tasks
    assert [x["id"] for x in view["campaigns"]] == [c["id"]]

    too_wide = f"/api/calendar?start={today.isoformat()}&end={(today + timedelta(days=200)).isoformat()}"
    assert client.get(too_wide).status_code == 400


# --- comments, mentions and the inbox -------------------------------------------


def test_comments_mention_people_and_reach_their_inbox(client):
    c = campaign(client)
    item = client.post(
        "/api/items", json={"title": "Call the venue", "campaign_id": c["id"], "assignee_id": me(client)}
    ).json()
    comment = client.post(
        "/api/comments",
        json={
            "subject_type": "item",
            "subject_id": item["id"],
            "body": " They close at five. ",
            "mentions": [me(client), "00000000-0000-0000-0000-00000000dead"],
        },
    ).json()
    assert comment["body"] == "They close at five." and comment["mentions"] == [me(client)]

    listed = client.get(f"/api/comments?subject_type=item&subject_id={item['id']}").json()
    assert [x["id"] for x in listed] == [comment["id"]]

    inbox = client.get("/api/inbox").json()
    assert "items" not in inbox  # the list is content only
    assert [m["id"] for m in inbox["mentions"]] == [comment["id"]]

    missing = {"subject_type": "item", "subject_id": c["id"], "body": "x"}
    assert client.post("/api/comments", json=missing).status_code == 404
    assert client.post("/api/comments", json={**missing, "subject_type": "account"}).status_code == 400
    assert client.delete(f"/api/comments/{comment['id']}").status_code == 200


def as_other(settings, email: str):
    from fastapi.testclient import TestClient

    from aperture_social_api import auth
    from aperture_social_api.main import create_app
    from conftest import HEADERS

    return TestClient(
        create_app(settings), headers={**HEADERS, auth.IAP_HEADER: email}, follow_redirects=False
    )


# --- stubs, readiness and the to-do list ----------------------------------------


def test_a_stub_holds_a_place_until_someone_writes_it(client, network, settings):
    account = connect_bluesky(client, network)
    network.routes["createRecord"] = SENT
    assert client.post("/api/posts", json={"stub": True}).status_code == 400  # what is it for?
    stub = client.post(
        "/api/posts",
        json={
            "stub": True,
            "brief": "Launch day announcement",
            "scheduled_at": "2031-06-01T16:00:00Z",
            "assignee_id": me(client),
        },
    ).json()
    assert stub["status"] == "stub" and stub["text"] == "" and stub["brief"] == "Launch day announcement"
    assert stub["assignee"]["id"] == me(client) and stub["ready"] is False

    # It is on the calendar and on its person's list, and it cannot be sent or called ready.
    days = client.get("/api/calendar?start=2031-06-01&end=2031-06-01").json()
    assert [p["id"] for p in days["posts"]] == [stub["id"]]
    assert [p["id"] for p in client.get("/api/inbox").json()["posts"]] == [stub["id"]]
    assert client.patch(f"/api/posts/{stub['id']}", json={"ready": True}).status_code == 400
    assert client.patch(f"/api/posts/{stub['id']}", json={"draft": False}).status_code == 400

    # Moving it keeps it a stub; words make it a draft, which can be marked ready.
    moved = client.patch(f"/api/posts/{stub['id']}", json={"scheduled_at": "2031-06-02T16:00:00Z"}).json()
    assert moved["status"] == "stub"
    draft = client.patch(f"/api/posts/{stub['id']}", json={"text": "We are live."}).json()
    assert draft["status"] == "draft" and draft["brief"] == "Launch day announcement"
    ready = client.patch(f"/api/posts/{stub['id']}", json={"ready": True}).json()
    assert ready["status"] == "draft" and ready["ready"] is True
    log = [a["action"] for a in client.get("/api/activity").json()]
    assert {"drafted", "ready"} <= set(log)

    # Nothing has gone out; scheduling it is still a separate step.
    assert network.count("createRecord") == 0
    sent = client.patch(f"/api/posts/{stub['id']}", json={"draft": False, "account_ids": [account]}).json()
    assert sent["status"] == "scheduled" and sent["ready"] is False

    # A draft with its words taken away is a stub again, and no longer ready.
    other = client.post("/api/posts", json={"text": "x", "brief": "Thank-you post", "draft": True}).json()
    client.patch(f"/api/posts/{other['id']}", json={"ready": True})
    back = client.patch(f"/api/posts/{other['id']}", json={"text": ""}).json()
    assert back["status"] == "stub" and back["ready"] is False
    assert client.delete(f"/api/posts/{other['id']}").json() == {"outcome": "removed"}


def test_the_to_do_list_is_per_person(client, settings):
    sam = as_other(settings, "sam@example.org")
    sam_id = [p["id"] for p in sam.get("/api/people").json() if p["me"]][0]
    c = client.post("/api/campaigns", json={"name": "June"}).json()
    mine = client.post("/api/posts", json={"stub": True, "brief": "Mine"}).json()
    theirs = client.post(
        "/api/posts",
        json={"stub": True, "brief": "Theirs", "assignee_id": sam_id, "campaign_id": c["id"]},
    ).json()

    assert [p["id"] for p in client.get("/api/inbox").json()["posts"]] == [mine["id"]]
    theirs_list = client.get(f"/api/inbox?person_id={sam_id}").json()
    assert [p["id"] for p in theirs_list["posts"]] == [theirs["id"]]
    assert [p["id"] for p in sam.get("/api/inbox").json()["posts"]] == [theirs["id"]]

    everyone = client.get("/api/inbox?everyone=true").json()
    assert {p["id"] for p in everyone["posts"]} == {mine["id"], theirs["id"]}
    in_campaign = client.get(f"/api/inbox?everyone=true&campaign_id={c['id']}").json()
    assert [p["id"] for p in in_campaign["posts"]] == [theirs["id"]]


def test_an_apostrophe_does_not_split_a_campaign_tag():
    from aperture_social_api.planning import slugify

    assert slugify("Men's Health Month 2027") == "mens-health-month-2027"


# --- posting by hand, and reviewing what went out --------------------------------


def test_reddit_mobilizon_and_in_person_are_by_hand(client):
    told = client.get("/api/status").json()
    assert {"reddit", "mobilizon", "inperson"} <= set(told["manual_platforms"])
    assert told["networks"]["inperson"] == {**told["networks"]["reddit"], "no_link": True}

    def add(**body):
        return client.post("/api/accounts/manual", json=body)

    reddit = add(platform="reddit", handle="u/institute").json()
    assert reddit["handle"] == "u/institute" and reddit["service_url"] == "https://reddit.com"
    # Mobilizon is many servers: an account says which one it is on.
    assert add(platform="mobilizon", handle="institute").status_code == 400
    assert add(platform="mobilizon", handle="institute", instance="not a server").status_code == 400
    mobilizon = add(platform="mobilizon", handle="institute", instance="https://Mobilizon.example/").json()
    assert mobilizon["handle"] == "@institute@mobilizon.example"
    assert add(platform="mobilizon", handle="@institute@mobilizon.example").json()["id"] == mobilizon["id"]
    # In person is a plain name, not an address.
    assert add(platform="inperson", handle="@@").status_code == 400
    flyers = add(platform="inperson", handle="  Campus   noticeboards ").json()
    assert flyers["handle"] == "Campus noticeboards" and flyers["manual"] and flyers["service_url"] == ""

    post = client.post(
        "/api/posts",
        json={"text": "Walk with us on Saturday", "account_ids": [reddit["id"], mobilizon["id"], flyers["id"]]},
    ).json()
    targets = {t["platform"]: t for t in post["targets"]}
    assert targets["mobilizon"]["service_url"] == "https://mobilizon.example"
    assert all(t["status"] == "manual" for t in post["targets"])

    def posted(network: str, **body):
        return client.post(f"/api/targets/{targets[network]['id']}/posted", json=body)

    assert posted("reddit").status_code == 400  # a network post needs its link
    assert posted("reddit", url="https://example.org/r/town/1").status_code == 400
    assert posted("reddit", url="https://old.reddit.com/r/town/comments/1/walk/").status_code == 200
    wrong = posted("mobilizon", url="https://mobilizon.fr/events/1")
    assert wrong.status_code == 400 and "mobilizon.example" in wrong.json()["detail"]
    assert posted("mobilizon", url="https://mobilizon.example/events/1").status_code == 200
    assert posted("inperson", url="https://example.org/photo").status_code == 400
    done = posted("inperson", note="Library and  both cafes").json()
    assert done["status"] == "published"
    assert {t["platform"]: t["url"] for t in done["targets"]}["inperson"] is None
    said = [a["summary"] for a in client.get("/api/activity").json()]
    assert any(line.endswith("done in person as Campus noticeboards: Library and both cafes") for line in said)


def test_tiktok_and_youtube_are_by_hand_only(client):
    told = client.get("/api/status").json()
    assert {"tiktok", "youtube"} <= set(told["manual_platforms"])
    assert told["networks"]["tiktok"]["by_hand_only"] is True
    assert "by_hand_only" not in told["networks"]["x"]
    assert "tiktok" not in told["platforms"]  # nothing to enable: there is no connection

    tiktok = client.post("/api/accounts/manual", json={"platform": "tiktok", "handle": "@institute"}).json()
    youtube = client.post("/api/accounts/manual", json={"platform": "youtube", "handle": "institute"}).json()
    assert tiktok["manual"] and youtube["manual"] and youtube["service_url"] == "https://youtube.com"

    post = client.post(
        "/api/posts", json={"text": "The week in 30 seconds", "account_ids": [tiktok["id"], youtube["id"]]}
    ).json()
    targets = {t["platform"]: t for t in post["targets"]}
    assert targets["tiktok"]["status"] == "manual" and post["status"] == "publishing"
    assert [p["id"] for p in client.get("/api/inbox").json()["posts"]] == [post["id"]]

    def posted(network: str, url: str):
        return client.post(f"/api/targets/{targets[network]['id']}/posted", json={"url": url})

    assert posted("tiktok", "https://youtube.com/watch?v=1").status_code == 400
    assert posted("tiktok", "https://vm.tiktok.com/ZM123/").status_code == 200
    assert posted("youtube", "https://tiktok.com/@institute/video/1").status_code == 400
    done = posted("youtube", "https://youtu.be/abc123").json()
    assert done["status"] == "published" and all(t["status"] == "published" for t in done["targets"])


def test_a_post_to_an_account_posted_by_hand_waits_for_its_link(client, network, settings):
    import asyncio

    from aperture_social_api import publishing

    assert client.post("/api/accounts/manual", json={"platform": "mastodon", "handle": "x"}).status_code == 400
    by_hand = client.post("/api/accounts/manual", json={"platform": "x", "handle": "@Institute"}).json()
    assert by_hand["manual"] is True and by_hand["handle"] == "@Institute"
    api = connect_bluesky(client, network)
    network.routes["createRecord"] = SENT

    post = client.post("/api/posts", json={"text": "Out now", "account_ids": [by_hand["id"], api]}).json()
    asyncio.run(publishing.tick(settings))
    post = [p for p in client.get("/api/posts").json() if p["id"] == post["id"]][0]
    states = {t["platform"]: t["status"] for t in post["targets"]}
    assert states["x"] == "manual" and post["status"] == "publishing"  # the rest does not wait on it
    assert network.count("createRecord") == 1

    # It is on the list until its link is pasted; the link must be on the network.
    assert [p["id"] for p in client.get("/api/inbox").json()["posts"]] == [post["id"]]
    target = [t["id"] for t in post["targets"] if t["platform"] == "x"][0]
    wrong = client.post(f"/api/targets/{target}/posted", json={"url": "https://example.org/status/1"})
    assert wrong.status_code == 400
    done = client.post(
        f"/api/targets/{target}/posted", json={"url": "https://x.com/Institute/status/123"}
    ).json()
    assert done["status"] == "published" and done["reviewed"] is False
    assert {t["url"] for t in done["targets"]} >= {"https://x.com/Institute/status/123"}

    # Now it waits to be looked at, and then it is off the list.
    assert [p["id"] for p in client.get("/api/inbox").json()["posts"]] == [post["id"]]
    assert client.patch(f"/api/posts/{post['id']}", json={"reviewed": True}).json()["reviewed"] is True
    assert client.get("/api/inbox").json()["posts"] == []
    assert {"posted", "reviewed"} <= {a["action"] for a in client.get("/api/activity").json()}


def test_a_post_only_by_hand_can_be_given_up(client, settings):
    import asyncio

    from aperture_social_api import publishing

    by_hand = client.post("/api/accounts/manual", json={"platform": "facebook", "handle": "institute"}).json()
    post = client.post("/api/posts", json={"text": "Never posted", "account_ids": [by_hand["id"]]}).json()
    asyncio.run(publishing.tick(settings))
    assert client.get("/api/posts").json()[0]["status"] == "publishing"
    assert client.delete(f"/api/posts/{post['id']}").json() == {"outcome": "removed"}
    assert client.get("/api/posts").json() == []


# --- a post that is already out --------------------------------------------------


def test_a_planned_post_made_by_hand_is_recorded_from_its_link_and_never_sent(client, network, settings):
    import asyncio

    from aperture_social_api import publishing

    bluesky = connect_bluesky(client, network)
    x = client.post("/api/accounts/manual", json={"platform": "x", "handle": "@Institute"}).json()["id"]
    network.routes["createRecord"] = SENT
    link = "https://bsky.app/profile/pat.bsky.social/post/3kabc"
    posted_at = (datetime.now(UTC) - timedelta(days=2)).isoformat()

    # A draft meant for two accounts was posted by hand on the connected one.
    draft = client.post(
        "/api/posts", json={"text": "Doors at six", "draft": True, "account_ids": [bluesky, x]}
    ).json()

    def record(post_id: str, **body):
        return client.post(f"/api/posts/{post_id}/posted", json=body)

    assert record(draft["id"], url="http://bsky.app/profile/pat.bsky.social/post/1").status_code == 400
    nowhere = record(draft["id"], url="https://www.tiktok.com/@institute/video/1")
    assert nowhere.status_code == 400 and "Add the account" in nowhere.json()["detail"]
    late = record(draft["id"], url=link, posted_at=soon(hours=2))
    assert late.status_code == 400 and "future" in late.json()["detail"]

    out = record(draft["id"], url=link, posted_at=posted_at)
    assert out.status_code == 200, out.text
    out = out.json()
    assert out["status"] == "published" and out["reviewed"] is False
    assert [(t["platform"], t["status"], t["url"], t["by_hand"]) for t in out["targets"]] == [
        ("bluesky", "published", link, True)
    ]
    assert datetime.fromisoformat(out["scheduled_at"]) == datetime.fromisoformat(posted_at)
    assert [p["id"] for p in client.get("/api/inbox").json()["posts"]] == [draft["id"]]  # to review
    assert record(draft["id"], url=link).status_code == 409

    # Made on another network as well: the post gains that account.
    both = record(draft["id"], url="https://x.com/Institute/status/9").json()
    assert {t["platform"] for t in both["targets"]} == {"bluesky", "x"} and both["status"] == "published"

    # A place held with no words, and a scheduled post: neither is sent afterwards.
    stub = client.post("/api/posts", json={"stub": True, "brief": "Thank the volunteers"}).json()
    done = record(stub["id"], url=link.replace("3kabc", "3kdef")).json()
    assert done["status"] == "published" and done["text"] == "" and done["brief"] == "Thank the volunteers"
    planned = client.post(
        "/api/posts", json={"text": "Last call", "account_ids": [bluesky, x], "scheduled_at": soon(minutes=30)}
    ).json()
    done = record(planned["id"], url="https://x.com/Institute/status/10").json()
    assert done["status"] == "published" and [t["platform"] for t in done["targets"]] == ["x"]
    asyncio.run(publishing.tick(settings))
    assert network.count("createRecord") == 0

    # The app made none of these, so it neither asks the network about them nor deletes there.
    checked = client.post(f"/api/posts/{draft['id']}/sync").json()
    assert checked["checked"] == 0 and checked["post"]["status"] == "published"
    assert client.delete(f"/api/posts/{draft['id']}").status_code == 200
    assert network.count("deleteRecord") == 0
    gone = [p for p in client.get("/api/posts").json() if p["id"] == draft["id"]][0]
    assert gone["status"] == "archived"
    assert record(draft["id"], url="https://x.com/Institute/status/11").status_code == 409


def test_a_post_that_was_never_planned_is_added_as_out_and_its_account_is_told_from_the_link(client):
    def add(handle: str) -> str:
        return client.post("/api/accounts/manual", json={"platform": "x", "handle": handle}).json()["id"]

    first, second = add("@Institute"), add("@InstituteNews")
    home = campaign(client)

    def record(**body):
        return client.post("/api/posts/posted", json=body)

    assert record(url="https://x.com/InstituteNews/status/1").status_code == 400  # what was it?
    out = record(url="https://x.com/InstituteNews/status/1", text="We are hiring", campaign_id=home["id"])
    assert out.status_code == 200, out.text
    out = out.json()
    assert out["status"] == "published" and out["campaign"]["id"] == home["id"]
    assert [t["account_id"] for t in out["targets"]] == [second]

    # A link that names neither account: the choices are listed, and one can be given.
    unclear = record(url="https://x.com/i/status/2", brief="Photo from the march")
    assert unclear.status_code == 400 and first in unclear.json()["detail"]
    chosen = record(url="https://x.com/i/status/2", brief="Photo from the march", account_id=first).json()
    assert [t["account_id"] for t in chosen["targets"]] == [first] and chosen["text"] == ""
    wrong = record(url="https://bsky.app/profile/a.example/post/1", text="Hello", account_id=first)
    assert wrong.status_code == 400
    assert len(client.get("/api/posts").json()) == 2  # a refused record leaves nothing behind
