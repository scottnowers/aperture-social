"""People behind sign-ins, and accounts that are one person's own."""

import httpx
from fastapi.testclient import TestClient

from aperture_social_api import auth
from aperture_social_api.main import create_app

from conftest import HEADERS
from test_app import connect_bluesky

SENT = httpx.Response(200, json={"uri": "at://x", "cid": "c"})


def as_(settings, email: str) -> TestClient:
    """A client signed in with another address."""
    return TestClient(
        create_app(settings), headers={**HEADERS, auth.IAP_HEADER: email}, follow_redirects=False
    )


def person_id(client, email: str) -> str:
    for p in client.get("/api/people").json():
        for sign_in in p["sign_ins"]:
            if sign_in["email"] == email:
                return sign_in["id"]
    raise AssertionError(f"{email} has not signed in")


# --- sign-ins roll up to people -------------------------------------------------


def test_a_linked_sign_in_acts_as_its_person(client, settings):
    shared = as_(settings, "social@example.org")
    campaign = shared.post("/api/campaigns", json={"name": "Made as social"}).json()
    task = shared.post(
        "/api/items",
        json={"title": "Old task", "assignee_id": person_id(shared, "social@example.org")},
    ).json()
    assert campaign["owner"]["email"] == "social@example.org"
    pat, social = person_id(client, "pat@example.org"), person_id(client, "social@example.org")
    assert len(client.get("/api/people").json()) == 2

    assert client.patch(f"/api/people/{social}/link", json={"person_id": pat}).json() == {"linked": pat}

    # One person now, with both sign-ins; what social@ did belongs to Pat.
    [only] = client.get("/api/people").json()
    assert [s["email"] for s in only["sign_ins"]] == ["pat@example.org", "social@example.org"]
    assert client.get("/api/campaigns").json()[0]["owner"]["email"] == "pat@example.org"
    assert client.get(f"/api/items").json()[0]["assignee"]["email"] == "pat@example.org"

    # Signing in as social@ is signing in as Pat, and the log says which was used.
    [me] = shared.get("/api/people").json()
    assert me["me"] is True and me["signed_in_as"] == "social@example.org"
    made = shared.post("/api/items", json={"title": "New task"}).json()
    line = [a for a in client.get("/api/activity").json() if made["title"] in a["summary"]][0]
    assert line["actor"]["email"] == "pat@example.org" and line["via"] == "social@example.org"
    older = [a for a in client.get("/api/activity").json() if "Old task" in a["summary"]][0]
    assert older["actor"]["email"] == "pat@example.org" and older["via"] == "social@example.org"

    # Undone: a separate person again from here on.
    client.patch(f"/api/people/{social}/link", json={"person_id": None})
    assert len(client.get("/api/people").json()) == 2


def test_links_cannot_chain_or_loop(client, settings):
    as_(settings, "social@example.org").get("/api/people")
    as_(settings, "sam@example.org").get("/api/people")
    pat, social, sam = (person_id(client, f"{n}@example.org") for n in ("pat", "social", "sam"))

    assert client.patch(f"/api/people/{pat}/link", json={"person_id": pat}).status_code == 400
    client.patch(f"/api/people/{social}/link", json={"person_id": pat})
    # Not to a sign-in that is itself linked, and not a person who has sign-ins.
    assert client.patch(f"/api/people/{sam}/link", json={"person_id": social}).status_code == 400
    assert client.patch(f"/api/people/{pat}/link", json={"person_id": sam}).status_code == 400


# --- personal accounts ----------------------------------------------------------


def test_only_the_owner_publishes_to_a_personal_account_others_draft(client, network, settings):
    account = connect_bluesky(client, network)
    network.routes["createRecord"] = SENT
    sam = as_(settings, "sam@example.org")
    pat = person_id(client, "pat@example.org")
    assert client.get("/api/accounts").json()[0]["owner_id"] is None  # official until said otherwise

    assert client.patch(f"/api/accounts/{account}", json={"owner_id": pat}).json()["owner_id"] == pat

    refused = sam.post("/api/posts", json={"text": "As Pat", "account_ids": [account]})
    assert refused.status_code == 403
    assert "pat's own account" in refused.json()["detail"] and "draft" in refused.json()["detail"]
    assert network.count("createRecord") == 0

    draft = sam.post("/api/posts", json={"text": "For Pat", "account_ids": [account], "draft": True}).json()
    assert draft["status"] == "draft" and draft["targets"][0]["owner_id"] == pat
    assert sam.patch(f"/api/posts/{draft['id']}", json={"draft": False}).status_code == 403

    # It waits for Pat, who sends it.
    assert [p["id"] for p in client.get("/api/inbox").json()["posts"]] == [draft["id"]]
    # It is still Sam's to finish writing; a third person has nothing to do with it.
    assert [p["id"] for p in sam.get("/api/inbox").json()["posts"]] == [draft["id"]]
    assert as_(settings, "lee@example.org").get("/api/inbox").json()["posts"] == []
    sent = client.patch(f"/api/posts/{draft['id']}", json={"draft": False}).json()
    assert sent["status"] == "published" and network.count("createRecord") == 1

    # Live on Pat's account: Pat's to take down, and the account Pat's to change.
    assert sam.delete(f"/api/posts/{sent['id']}").status_code == 403
    assert sam.patch(f"/api/accounts/{account}", json={"owner_id": None}).status_code == 403
    assert sam.delete(f"/api/accounts/{account}").status_code == 403
    assert client.patch(f"/api/accounts/{account}", json={"owner_id": None}).json()["owner_id"] is None


def test_an_official_account_is_open_to_the_whole_team(client, network, settings):
    account = connect_bluesky(client, network)
    network.routes["createRecord"] = SENT
    sam = as_(settings, "sam@example.org")
    assert sam.post("/api/posts", json={"text": "Official", "account_ids": [account]}).json()["status"] == "published"


def test_a_personal_account_follows_its_owner_through_a_link(client, network, settings):
    """Connected while signed in as social@, owned by social@, then social@ is linked to Pat."""
    shared = as_(settings, "social@example.org")
    account = connect_bluesky(shared, network)
    network.routes["createRecord"] = SENT
    social = person_id(shared, "social@example.org")
    shared.patch(f"/api/accounts/{account}", json={"owner_id": social})
    assert client.post("/api/posts", json={"text": "x", "account_ids": [account]}).status_code == 403

    client.patch(f"/api/people/{social}/link", json={"person_id": person_id(client, "pat@example.org")})
    for who in (client, shared):  # either of Pat's sign-ins
        assert who.post("/api/posts", json={"text": "Mine", "account_ids": [account]}).json()["status"] == "published"
    # A linked sign-in is not a person an account can belong to.
    assert client.patch(f"/api/accounts/{account}", json={"owner_id": social}).status_code == 400


# --- the official identity ------------------------------------------------------


def test_one_identity_can_be_the_organisation(client, settings, network):
    shared = as_(settings, "social@example.org")
    account = connect_bluesky(shared, network)
    pat, social = person_id(client, "pat@example.org"), person_id(client, "social@example.org")
    # The shared sign-in had marked the channel as its own.
    assert shared.patch(f"/api/accounts/{account}", json={"owner_id": social}).status_code == 200

    made = client.patch(f"/api/people/{social}/official", json={"official": True})
    assert made.status_code == 200 and made.json()["official"] is True
    # Its accounts are the official channels, open to the team.
    assert client.get("/api/accounts").json()[0]["owner_id"] is None
    # It is not a person: it cannot own a personal account or be someone's sign-in.
    assert client.patch(f"/api/accounts/{account}", json={"owner_id": social}).status_code == 400
    assert client.patch(f"/api/people/{social}/link", json={"person_id": pat}).status_code == 400

    # There is one at most: naming another moves the mark.
    assert client.patch(f"/api/people/{pat}/official", json={"official": True}).status_code == 200
    marks = {p["email"]: p["official"] for p in client.get("/api/people").json()}
    assert marks == {"pat@example.org": True, "social@example.org": False}
    assert client.patch(f"/api/people/{pat}/official", json={"official": False}).json()["official"] is False


def test_a_linked_sign_in_cannot_be_the_organisation(client, settings):
    as_(settings, "social@example.org").get("/api/people")
    pat, social = person_id(client, "pat@example.org"), person_id(client, "social@example.org")
    client.patch(f"/api/people/{social}/link", json={"person_id": pat})
    assert client.patch(f"/api/people/{social}/official", json={"official": True}).status_code == 400
