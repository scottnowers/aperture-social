"""The tools an agent has. Each is a thin wrapper over the function the pages
call, run as the person the connection acts for, so the same rules apply and
the same sentences come back when one is broken."""

import uuid
from contextlib import contextmanager
from datetime import date, datetime
from typing import Annotated, Any, Literal

from fastapi import HTTPException
from mcp.server import MCPServer
from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.server.auth.provider import AccessToken
from mcp.server.auth.settings import AuthSettings
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import Field, ValidationError
from sqlalchemy import select

from .. import api, db, links, partners, planning, publishing
from ..config import Settings
from ..models import PlanItem, Post, User
from . import oauth
from .guide import INSTRUCTIONS, ask_actions, guide, name_of, next_actions, step_of

READ = ToolAnnotations(readOnlyHint=True)
WRITE = ToolAnnotations(readOnlyHint=False, destructiveHint=False)

Id = Annotated[str, Field(description="An id, as given by another tool.")]
When = Annotated[str, Field(description="ISO 8601 with a time zone, e.g. 2027-06-14T09:00:00-07:00")]
Day = Annotated[str, Field(description="A date, YYYY-MM-DD")]


class Verifier:
    """Access tokens are ours: look the connection up."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    async def verify_token(self, token: str) -> AccessToken | None:
        connection = await oauth.identify(self.settings, token)
        if connection is None:
            return None
        return AccessToken(
            token=token,
            client_id=str(connection.client_id),
            scopes=[oauth.SCOPE],
            resource=oauth.mcp_url(self.settings),
            subject=str(connection.id),
        )


@contextmanager
def plain():
    """A broken rule reaches the agent as the sentence a person would see."""
    try:
        yield
    except HTTPException as exc:
        raise ToolError(str(exc.detail)) from None
    except ValidationError as exc:
        problems = (f"{'.'.join(str(p) for p in e['loc'])}: {e['msg']}" for e in exc.errors())
        raise ToolError("; ".join(problems)) from None


def _id(value: str, what: str) -> uuid.UUID:
    try:
        return uuid.UUID(value)
    except ValueError:
        raise ToolError(f"{value!r} is not a {what} id") from None


def _day(value: str) -> date:
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise ToolError(f"{value!r} is not a date. Use YYYY-MM-DD.") from None


def _given(**fields: Any) -> dict:
    """Only what the agent actually passed: a missing field is left as it is."""
    return {k: v for k, v in fields.items() if v is not None}


def show(post: dict, user: User) -> dict:
    """A post as an agent sees it: where it stands and what can be done next."""
    return {
        "id": post["id"],
        "step": step_of(post),
        "text": post["text"],
        "brief": post["brief"],
        "when": post["scheduled_at"],
        "campaign": (
            {"id": post["campaign"]["id"], "name": post["campaign"]["name"]}
            if post["campaign"]
            else None
        ),
        "responsible": name_of(post["assignee"] or post["author"]),
        "has_image": post["media"] is not None,
        "accounts": [
            {
                "target_id": t["id"],
                "account_id": t["account_id"],
                "platform": t["platform"],
                "handle": t["handle"],
                "by_hand": t["by_hand"],
                "status": t["status"],
                **({"url": t["url"]} if t["url"] else {}),
                **({"error": t["error"]} if t["error"] else {}),
            }
            for t in post["targets"]
        ],
        # Measured links made for it; `list_links` with this post gives their addresses and counts.
        **({"links": [{"id": k["id"], "label": k["label"], "destination": k["destination"]} for k in post["links"]]} if post["links"] else {}),
        "next": next_actions(post, user),
    }


def show_partner(p: dict) -> dict:
    return {
        "id": p["id"],
        "name": p["name"],
        "notes": p["notes"],
        "channels": [{"platform": c["platform"], "handle": c["handle"]} for c in p["channels"]],
        **({"archived": True} if p["archived"] else {}),
        **(
            {
                "asks_open": p["counts"]["asks_open"],
                "asks_done": p["counts"]["asks_done"],
                "posts_recorded": p["counts"]["posts"],
            }
            if "counts" in p
            else {}
        ),
    }


def show_ask(a: dict) -> dict:
    """An ask of a partner as an agent sees it."""
    return {
        "id": a["id"],
        "step": a["status"],
        "asks_for": a["kind"],
        "note": a["note"],
        "partner": show_partner(a["partner"]),
        "campaign": {"id": a["campaign"]["id"], "name": a["campaign"]["name"]},
        "about_post_id": a["post"]["id"] if a["post"] else None,
        "asking": name_of(a["owner"]),
        "due_on": a["due_on"],
        "posted": [{"platform": e["platform"], "url": e["url"]} for e in a["engagements"]],
        # Measured links made for this partner: visits to them count as theirs.
        "links": [
            {"id": k["id"], "url": k["url"], "destination": k["destination"], "clicks": k["clicks"], "visitors": k["visitors"]}
            for k in a["links"]
        ],
        "next": ask_actions(a),
    }


def _campaign(c: dict) -> dict:
    return {
        "id": c["id"],
        "name": c["name"],
        "tag": c["slug"],
        "status": c["status"],
        "starts_on": c["starts_on"],
        "ends_on": c["ends_on"],
        "owner": name_of(c["owner"]),
        "brief": c["brief"],
        **(
            {
                "posts_planned": c["counts"]["posts_planned"],
                "posts_published": c["counts"]["posts_published"],
                "asks_open": c["counts"]["asks_open"],
                "partner_posts": c["counts"]["partner_posts"],
            }
            if "counts" in c
            else {}
        ),
    }


def _event(i: dict) -> dict:
    return {
        "id": i["id"],
        "title": i["title"],
        "starts_at": i["starts_at"],
        "ends_at": i["ends_at"],
        "place": i["place"],
        "notes": i["notes"],
        "campaign": {"id": i["campaign"]["id"], "name": i["campaign"]["name"]} if i["campaign"] else None,
    }


def build(settings: Settings) -> MCPServer:
    server = MCPServer(
        "Aperture Social",
        instructions=INSTRUCTIONS,
        token_verifier=Verifier(settings),
        auth=AuthSettings(
            issuer_url=settings.agents_url,
            resource_server_url=oauth.mcp_url(settings),
            required_scopes=[oauth.SCOPE],
            # Our tokens are only ever issued for this server.
            validate_token_resource=False,
        ),
    )

    async def me() -> User:
        token = get_access_token()
        connection = _id(token.subject, "connection") if token and token.subject else None
        user = await oauth.acting(settings, connection) if connection else None
        if user is None:
            raise ToolError("This connection has been closed. Connect again.")
        return user

    async def accounts_for(user: User) -> list[dict]:
        rows = await api.list_accounts(user, settings)
        people = {p["id"]: p["name"] for p in await api.list_people(user, settings)}
        return [
            {
                "id": a["id"],
                "platform": a["platform"],
                "handle": a["handle"],
                "whose": (
                    "official"
                    if not a["owner_id"]
                    else "yours"
                    if a["owner_id"] == str(user.id)
                    else f"{people.get(a['owner_id'], 'someone else')}'s own"
                ),
                "posting": "by hand" if a["manual"] else "by the app",
                **({"needs": "reconnecting by a person"} if a["status"] != "active" else {}),
            }
            for a in rows
        ]

    async def one_post(user: User, post_id: str) -> dict:
        async with db.session(settings) as s:
            post = await s.get(Post, _id(post_id, "post"), options=api._POST_OPTIONS)
            if post is None or post.workspace_id != user.workspace_id:
                raise ToolError("No such post")
            return api._post(post)

    async def edit(user: User, post_id: str, **fields: Any) -> dict:
        body = api.PostEdit.model_validate(fields)
        return show(await api.update_post(_id(post_id, "post"), body, user, settings), user)

    # --- understand -------------------------------------------------------------

    @server.tool(name="guide", annotations=READ)
    async def guide_() -> dict[str, Any]:
        """Read this first. Who you act as and what you may do, the team's
        voice (how its content should sound), how a post moves from planned to
        reviewed, the accounts and what each network accepts."""
        with plain():
            user = await me()
            mine = name_of(api._person(user, user.id))
            voice = (await planning.get_voice(user, settings))["text"]
            return guide(settings, user, mine, await accounts_for(user), voice)

    @server.tool(annotations=READ)
    async def list_people() -> dict[str, Any]:
        """The people on the team, for naming who is responsible for a post or
        mentioning someone in a comment."""
        with plain():
            user = await me()
            return {
                "people": [
                    {**name_of(p), **({"official_identity": True} if p["official"] else {})}
                    for p in await api.list_people(user, settings)
                ]
            }

    @server.tool(annotations=READ)
    async def list_accounts() -> dict[str, Any]:
        """The social accounts posts can go to: whose each is, and whether the
        app posts to it or its person does by hand."""
        with plain():
            return {"accounts": await accounts_for(await me())}

    # --- campaigns --------------------------------------------------------------

    @server.tool(annotations=READ)
    async def list_campaigns() -> dict[str, Any]:
        """Every campaign, with its dates, status, brief and how many posts are
        planned and out."""
        with plain():
            user = await me()
            return {"campaigns": [_campaign(c) for c in await planning.list_campaigns(user, settings)]}

    @server.tool(annotations=READ)
    async def get_campaign(campaign_id: Id) -> dict[str, Any]:
        """One campaign in full: its brief and dates, its dated events, its
        posts (each with its step and what can be done next), what has been
        asked of partners, and which of these are waiting on you."""
        with plain():
            user, cid = await me(), _id(campaign_id, "campaign")
            campaign = await planning.get_campaign(cid, user, settings)
            items = await planning.list_items(cid, False, user, settings)
            posts = await api.list_posts(cid, user, settings)
            todo = await planning.inbox(None, False, cid, user, settings)
            asks = await partners.list_asks(cid, None, None, user, settings)
            return {
                **_campaign(campaign),
                "events": [_event(i) for i in items if i["kind"] == "event"],
                "posts": [show(p, user) for p in posts],
                "partner_asks": [show_ask(a) for a in asks],
                "waiting_on_you": [p["id"] for p in todo["posts"]],
                "asks_waiting_on_you": [a["id"] for a in todo["asks"]],
            }

    @server.tool(annotations=WRITE)
    async def create_campaign(
        name: str,
        brief: Annotated[str, Field(description="What the campaign is for. Plain text.")] = "",
        starts_on: Day | None = None,
        ends_on: Day | None = None,
    ) -> dict[str, Any]:
        """Start a campaign. It begins in `planning`, owned by the person you act as."""
        with plain():
            user = await me()
            body = planning.CampaignIn.model_validate(
                _given(name=name, brief=brief, starts_on=starts_on, ends_on=ends_on)
            )
            return _campaign(await planning.create_campaign(body, user, settings))

    @server.tool(annotations=WRITE)
    async def update_campaign(
        campaign_id: Id,
        name: str | None = None,
        brief: Annotated[str | None, Field(description="Replaces the whole brief.")] = None,
        starts_on: Day | None = None,
        ends_on: Day | None = None,
        status: Literal["planning", "active", "completed", "archived"] | None = None,
    ) -> dict[str, Any]:
        """Change a campaign. Anything you leave out stays as it is."""
        with plain():
            user = await me()
            body = planning.CampaignIn.model_validate(
                _given(name=name, brief=brief, starts_on=starts_on, ends_on=ends_on, status=status)
            )
            return _campaign(
                await planning.update_campaign(_id(campaign_id, "campaign"), body, user, settings)
            )

    @server.tool(annotations=WRITE)
    async def add_event(
        title: str,
        starts_at: When,
        ends_at: When | None = None,
        place: str = "",
        notes: str = "",
        campaign_id: Id | None = None,
    ) -> dict[str, Any]:
        """Put a real-world date on the calendar: a launch, an awareness week,
        the start of a phase. An event is a date only; nobody is assigned to it
        and it is never "done"."""
        with plain():
            user = await me()
            body = planning.ItemIn.model_validate(
                {
                    "kind": "event",
                    "title": title,
                    "starts_at": starts_at,
                    "place": place,
                    "notes": notes,
                    **_given(ends_at=ends_at, campaign_id=campaign_id),
                }
            )
            return _event(await planning.create_item(body, user, settings))

    @server.tool(annotations=WRITE)
    async def update_event(
        event_id: Id,
        title: str | None = None,
        starts_at: When | None = None,
        ends_at: When | None = None,
        place: str | None = None,
        notes: str | None = None,
        campaign_id: Id | None = None,
    ) -> dict[str, Any]:
        """Change an event. Anything you leave out stays as it is."""
        with plain():
            user, eid = await me(), _id(event_id, "event")
            async with db.session(settings) as s:
                kind = await s.scalar(
                    select(PlanItem.kind).where(
                        PlanItem.id == eid, PlanItem.workspace_id == user.workspace_id
                    )
                )
            if kind != "event":
                raise ToolError("No such event")
            body = planning.ItemIn.model_validate(
                _given(
                    title=title,
                    starts_at=starts_at,
                    ends_at=ends_at,
                    place=place,
                    notes=notes,
                    campaign_id=campaign_id,
                )
            )
            return _event(await planning.update_item(eid, body, user, settings))

    @server.tool(annotations=READ)
    async def get_calendar(start: Day, end: Day, campaign_id: Id | None = None) -> dict[str, Any]:
        """Everything dated between two days (up to 100 apart): posts, events
        and the campaigns running then."""
        with plain():
            user = await me()
            found = await planning.calendar(_day(start), _day(end), user, settings)
            within = lambda row: not campaign_id or (row["campaign"] or {}).get("id") == campaign_id  # noqa: E731
            return {
                "posts": [show(p, user) for p in found["posts"] if within(p)],
                "events": [_event(i) for i in found["items"] if within(i)],
                "campaigns": [
                    _campaign(c) for c in found["campaigns"] if not campaign_id or c["id"] == campaign_id
                ],
            }

    # --- content ----------------------------------------------------------------

    @server.tool(annotations=READ)
    async def list_todo(
        who: Annotated[
            str, Field(description='"me" (the person you act as), "everyone", or a person id')
        ] = "me",
        campaign_id: Id | None = None,
    ) -> dict[str, Any]:
        """The content waiting on someone: posts to write, to finish, to post
        by hand and to review, soonest first; the partners they still have to
        ask or hear back from; and recent comments that mention them."""
        with plain():
            user = await me()
            person_id = None if who in ("me", "everyone") else _id(who, "person")
            found = await planning.inbox(
                person_id,
                who == "everyone",
                _id(campaign_id, "campaign") if campaign_id else None,
                user,
                settings,
            )
            return {
                "posts": [show(p, user) for p in found["posts"]],
                "partner_asks": [show_ask(a) for a in found["asks"]],
                "mentions": [
                    {
                        "from": name_of(c["author"]),
                        "on": {"type": c["subject_type"], "id": c["subject_id"]},
                        "body": c["body"],
                        "at": c["created_at"],
                    }
                    for c in found["mentions"]
                ],
            }

    @server.tool(annotations=READ)
    async def list_posts(
        campaign_id: Id | None = None,
        step: Annotated[
            str | None, Field(description="Only posts at this step, e.g. 'to write' (see guide).")
        ] = None,
    ) -> dict[str, Any]:
        """The most recent 100 posts, optionally of one campaign or at one step."""
        with plain():
            user = await me()
            rows = await api.list_posts(
                _id(campaign_id, "campaign") if campaign_id else None, user, settings
            )
            posts = [show(p, user) for p in rows]
            return {"posts": [p for p in posts if not step or p["step"] == step]}

    @server.tool(annotations=READ)
    async def get_post(post_id: Id) -> dict[str, Any]:
        """One post, where it stands, what can be done next, and its comments."""
        with plain():
            user = await me()
            post = await one_post(user, post_id)
            comments = await planning.list_comments("post", _id(post_id, "post"), user, settings)
            return {
                **show(post, user),
                "comments": [
                    {"from": name_of(c["author"]), "body": c["body"], "at": c["created_at"]}
                    for c in comments
                ],
            }

    @server.tool(annotations=WRITE)
    async def plan_post(
        brief: Annotated[str, Field(description="One line: what the post is for.", max_length=500)],
        when: Annotated[
            str | None, Field(description="When it should go out (ISO 8601 with a time zone).")
        ] = None,
        text: Annotated[
            str, Field(description="Its words, if you have them. Without them it is a place held on the plan.")
        ] = "",
        campaign_id: Id | None = None,
        responsible_id: Annotated[
            str | None, Field(description="Who is to write it. Left out: the person you act as.")
        ] = None,
        account_ids: Annotated[
            list[str] | None, Field(description="The accounts it is meant for (see list_accounts).")
        ] = None,
    ) -> dict[str, Any]:
        """Add a post to the plan. Nothing is sent: it is saved as a place held
        (no words yet) or as a draft (with words)."""
        with plain():
            user = await me()
            body = api.NewPost.model_validate(
                {
                    "brief": brief,
                    "text": text,
                    "stub": not text.strip(),
                    "draft": True,
                    "account_ids": account_ids or [],
                    **_given(scheduled_at=when, campaign_id=campaign_id, assignee_id=responsible_id),
                }
            )
            return show(await api.create_post(body, user, settings), user)

    @server.tool(annotations=WRITE)
    async def write_post(
        post_id: Id,
        text: Annotated[str | None, Field(description="The post's words, in full.")] = None,
        brief: str | None = None,
        when: Annotated[
            str | None, Field(description="When it should go out (ISO 8601 with a time zone).")
        ] = None,
        account_ids: Annotated[
            list[str] | None, Field(description="Replaces the accounts it is meant for.")
        ] = None,
        campaign_id: Id | None = None,
        responsible_id: Id | None = None,
    ) -> dict[str, Any]:
        """Write or edit a post that has not gone out. Anything you leave out
        stays as it is. Giving a planned post its words makes it a draft. This
        never sends anything; a scheduled post can be edited only if this
        connection may schedule."""
        with plain():
            user = await me()
            return await edit(
                user,
                post_id,
                **_given(
                    text=text,
                    brief=brief,
                    scheduled_at=when,
                    account_ids=account_ids,
                    campaign_id=campaign_id,
                    assignee_id=responsible_id,
                ),
            )

    @server.tool(annotations=WRITE)
    async def mark_ready(post_id: Id, ready: bool = True) -> dict[str, Any]:
        """Say a draft is ready to be scheduled (or, with ready=false, that it
        is not after all). A person then schedules it."""
        with plain():
            return await edit(await me(), post_id, ready=ready)

    @server.tool(annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=True, openWorldHint=True))
    async def schedule_post(
        post_id: Id,
        when: Annotated[
            str | None,
            Field(
                description='When to publish: ISO 8601 with a time zone, or "now". '
                "Left out: the time the post already has."
            ),
        ] = None,
    ) -> dict[str, Any]:
        """Schedule a post to be published. This is public: at that time the
        app posts it to its accounts (accounts posted to by hand wait for their
        person). Allowed only when the connection's person has switched on
        "may schedule"; otherwise mark the post ready and a person schedules it."""
        with plain():
            user = await me()
            post = await one_post(user, post_id)
            if when is None:
                at = post["scheduled_at"]
                if at is None or datetime.fromisoformat(at) <= publishing.now():
                    raise ToolError('The post has no time ahead of it. Give `when`: a time, or "now".')
                return await edit(user, post_id, draft=False)
            if when == "now":
                return await edit(user, post_id, draft=False, scheduled_at=publishing.now().isoformat())
            return await edit(user, post_id, draft=False, scheduled_at=when)

    @server.tool(annotations=WRITE)
    async def record_posted(
        url: Annotated[
            str | None,
            Field(description="The https link to the post on the network. Leave out for in person."),
        ] = None,
        post_id: Annotated[
            str | None,
            Field(
                description="The post in the plan that this was. Left out, with `text` or "
                "`brief`: a post that was never in the plan is added as already out."
            ),
        ] = None,
        target_id: Annotated[
            str | None,
            Field(
                description="Instead of `post_id`, for a post waiting to be posted by hand: "
                "the `target_id` of the account, from the post's `accounts`."
            ),
        ] = None,
        posted_at: Annotated[
            str | None,
            Field(description="When it was posted (ISO 8601 with a time zone). Left out: now."),
        ] = None,
        account_id: Annotated[
            str | None,
            Field(
                description="Which account posted it. Only needed when the link does not "
                "settle it, or for in person."
            ),
        ] = None,
        text: Annotated[
            str | None, Field(description="The words that were posted, if the post has none yet.")
        ] = None,
        brief: Annotated[
            str | None, Field(description="For a post not in the plan: one line on what it was.")
        ] = None,
        campaign_id: Annotated[str | None, Field(description="For a post not in the plan.")] = None,
        note: Annotated[
            str | None,
            Field(description="In person only: where it went, e.g. which noticeboards (200 characters)."),
        ] = None,
    ) -> dict[str, Any]:
        """Record that a post was made by hand: the link to it on its network,
        or, for something done in person, that it was done. Works on a post at
        any step before it is out (planned, draft, scheduled): it becomes
        published on the account the link is on, dated `posted_at`, and any
        other accounts are taken off it. Nothing is sent. Use only once a
        person has really posted it."""
        with plain():
            user = await me()
            if target_id:
                body = api.Posted.model_validate({"url": url or "", "note": note or ""})
                return show(await api.mark_posted(_id(target_id, "target"), body, user, settings), user)
            body = api.Recorded.model_validate(
                {
                    "url": url or "",
                    "note": note or "",
                    **_given(
                        posted_at=posted_at,
                        account_id=account_id,
                        text=text,
                        brief=brief,
                        campaign_id=campaign_id,
                    ),
                }
            )
            if post_id:
                return show(await api.record_post(_id(post_id, "post"), body, user, settings), user)
            return show(await api.record_new_post(body, user, settings), user)

    @server.tool(annotations=WRITE)
    async def mark_reviewed(post_id: Id) -> dict[str, Any]:
        """Say a post that has gone out has been looked at. It leaves the to-do list."""
        with plain():
            return await edit(await me(), post_id, reviewed=True)

    @server.tool(annotations=WRITE)
    async def add_comment(
        on: Literal["campaign", "post", "event"],
        id: Id,
        body: str,
        mention_ids: Annotated[
            list[str] | None, Field(description="People to bring it to the attention of.")
        ] = None,
    ) -> dict[str, Any]:
        """Leave a note for the team on a campaign, a post or an event: a
        question, a reason, something a person needs to do (attach an image,
        schedule it)."""
        with plain():
            user = await me()
            comment = planning.CommentIn.model_validate(
                {
                    "subject_type": "item" if on == "event" else on,
                    "subject_id": id,
                    "body": body,
                    "mentions": mention_ids or [],
                }
            )
            made = await planning.create_comment(comment, user, settings)
            return {"id": made["id"], "body": made["body"], "at": made["created_at"]}

    # --- links ------------------------------------------------------------------

    def _short(link: dict) -> dict:
        return {
            "id": link["id"],
            "url": link["url"],
            "destination": link["destination"],
            "label": link["label"],
            "channel": link["channel"] or None,
            "post_id": link["post_id"],
            "ask_id": link["ask_id"],
            "campaign": (
                {"id": link["campaign"]["id"], "name": link["campaign"]["name"]}
                if link["campaign"]
                else None
            ),
            "clicks": link["clicks"],
            "visitors": link["visitors"],
            "clicks_last_7_days": link["last_7_days"],
        }

    @server.tool(annotations=READ)
    async def list_links(
        campaign_id: Id | None = None, post_id: Id | None = None, ask_id: Id | None = None
    ) -> dict[str, Any]:
        """The team's measured short links, with how many times each has been
        followed. Give `post_id` for the links made for one post (the QR code
        on its flyer), or `ask_id` for those made for one partner. Use an
        existing link for a destination before making another."""
        with plain():
            user = await me()
            rows = await links.list_links(
                _id(campaign_id, "campaign") if campaign_id else None,
                False,
                _id(post_id, "post") if post_id else None,
                _id(ask_id, "ask") if ask_id else None,
                user,
                settings,
            )
            return {"links": [_short(r) for r in rows]}

    @server.tool(annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False, openWorldHint=True))
    async def create_link(
        destination: Annotated[str, Field(description="The full https address the link leads to.")],
        label: Annotated[str, Field(description="What the link is for, so the team can tell it from others.")],
        campaign_id: Id | None = None,
        post_id: Annotated[
            str | None,
            Field(
                description="The post it is for, e.g. an in-person post whose flyer carries its QR "
                "code. The link then takes that post's campaign, and is marked in person if the post is."
            ),
        ] = None,
        ask_id: Annotated[
            str | None,
            Field(
                description="The ask of a partner it is for. The link then takes that ask's "
                "campaign, and visits to it are counted as that partner's."
            ),
        ] = None,
        channel: Annotated[
            str | None,
            Field(
                description='Where it will be used: a network (e.g. "bluesky"), "inperson", "print", '
                '"email" or "other".'
            ),
        ] = None,
        name: Annotated[
            str | None,
            Field(
                description="Only when a readable address is wanted, e.g. \"mhw\": lower-case letters, "
                "digits and hyphens. Leave out for a generated six-character address."
            ),
        ] = None,
    ) -> dict[str, Any]:
        """Make a measured short link on the team's own domain. Visits to it are
        counted, and it can be drawn as a QR code from the Assets page. Its
        address is public, permanent and never reused; make one link per place
        it will appear (one per network, one per printed item) so they can be told apart."""
        with plain():
            user = await me()
            body = links.LinkIn.model_validate(
                {"destination": destination, "label": label, **_given(campaign_id=campaign_id, post_id=post_id, ask_id=ask_id, channel=channel, slug=name)}
            )
            return _short(await links.create_link(body, user, settings))

    # --- partners ---------------------------------------------------------------

    Channels = Annotated[
        list[dict[str, str]] | None,
        Field(
            description='Their accounts, each {"platform": ..., "handle": ...}, e.g. '
            '{"platform": "bluesky", "handle": "name.bsky.social"}. Mastodon and Mobilizon '
            'need the server too: {"platform": "mastodon", "handle": "name@example.social"}.'
        ),
    ]

    @server.tool(annotations=READ)
    async def list_partners() -> dict[str, Any]:
        """The organisations and people the team asks to pass its content on,
        with their channels and how many asks each has open and done."""
        with plain():
            user = await me()
            return {"partners": [show_partner(p) for p in await partners.list_partners(False, user, settings)]}

    @server.tool(annotations=WRITE)
    async def add_partner(
        name: str,
        notes: Annotated[str, Field(description="Who they are and why they fit. No personal contact details.")] = "",
        channels: Channels = None,
        partner_id: Annotated[
            str | None, Field(description="Give this to add channels or change the note of a partner already listed.")
        ] = None,
    ) -> dict[str, Any]:
        """Add a partner, or with `partner_id` add channels to one already
        listed. Look in `list_partners` first: a partner is listed once."""
        with plain():
            user = await me()
            if partner_id:
                body = partners.PartnerIn.model_validate(
                    {"name": name, "channels": channels or [], **({"notes": notes} if notes else {})}
                )
                return show_partner(
                    await partners.update_partner(_id(partner_id, "partner"), body, user, settings)
                )
            body = partners.PartnerIn.model_validate({"name": name, "notes": notes, "channels": channels or []})
            return show_partner(await partners.create_partner(body, user, settings))

    @server.tool(annotations=READ)
    async def list_asks(
        campaign_id: Id | None = None,
        partner_id: Id | None = None,
        step: Literal["to_ask", "asked", "agreed", "done", "declined"] | None = None,
    ) -> dict[str, Any]:
        """What has been asked of partners: of one campaign, of one partner, or
        at one step. Each carries the links to what the partner posted and `next`."""
        with plain():
            user = await me()
            rows = await partners.list_asks(
                _id(campaign_id, "campaign") if campaign_id else None,
                _id(partner_id, "partner") if partner_id else None,
                step,
                user,
                settings,
            )
            return {"asks": [show_ask(a) for a in rows]}

    AskFor = Literal["repost", "quote", "shoutout", "own_post", "other"]

    @server.tool(annotations=WRITE)
    async def add_ask(
        campaign_id: Id,
        partner_id: Id,
        asks_for: AskFor = "repost",
        note: Annotated[str, Field(description="What exactly is asked, in a line.", max_length=500)] = "",
        about_post_id: Annotated[
            str | None, Field(description="The team's post it is about, e.g. the one to repost.")
        ] = None,
        asking_id: Annotated[
            str | None, Field(description="Who on the team will ask. Left out: the person you act as.")
        ] = None,
        due_on: Day | None = None,
    ) -> dict[str, Any]:
        """Add something to ask of a partner in a campaign. Nothing is sent to
        the partner: it appears on the to-do list of the person who will ask."""
        with plain():
            user = await me()
            body = partners.AskIn.model_validate(
                {
                    "campaign_id": campaign_id,
                    "partner_id": partner_id,
                    "kind": asks_for,
                    "note": note,
                    **_given(post_id=about_post_id, owner_id=asking_id, due_on=due_on),
                }
            )
            return show_ask(await partners.create_ask(body, user, settings))

    @server.tool(annotations=WRITE)
    async def update_ask(
        ask_id: Id,
        status: Literal["to_ask", "asked", "agreed", "declined"] | None = None,
        asks_for: AskFor | None = None,
        note: str | None = None,
        about_post_id: Id | None = None,
        asking_id: Id | None = None,
        due_on: Day | None = None,
    ) -> dict[str, Any]:
        """Move an ask on as a person reports it (asked, agreed, declined), or
        change what it asks. Anything you leave out stays as it is. An ask
        becomes done only through `record_engagement`."""
        with plain():
            user = await me()
            body = partners.AskIn.model_validate(
                _given(
                    status=status,
                    kind=asks_for,
                    note=note,
                    post_id=about_post_id,
                    owner_id=asking_id,
                    due_on=due_on,
                )
            )
            return show_ask(await partners.update_ask(_id(ask_id, "ask"), body, user, settings))

    @server.tool(annotations=WRITE)
    async def record_engagement(
        ask_id: Id,
        url: Annotated[str, Field(description="The https link to what the partner posted, on their channel.")],
    ) -> dict[str, Any]:
        """Record what a partner posted in answer to an ask: the link to it.
        The ask is then done. Use only for a post that really exists."""
        with plain():
            user = await me()
            body = partners.EngagementIn.model_validate({"url": url})
            return show_ask(await partners.add_engagement(_id(ask_id, "ask"), body, user, settings))

    return server
