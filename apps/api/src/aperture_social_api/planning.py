"""Planning: campaigns, the items on a plan, the calendar that shows them beside
posts, and the comments and activity log a team coordinates through.

Everyone who can sign in can do everything here: there are no roles."""

import re
import uuid
from datetime import date, datetime, time, timedelta, UTC

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import delete, func, or_, select
from sqlalchemy import false as sa_false
from sqlalchemy import true as sa_true
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from . import db, publishing
from .api import _POST_OPTIONS, _person, _post, from_this_app, person
from .config import Settings, get_settings
from .models import (
    Account,
    Activity,
    Ask,
    Campaign,
    Comment,
    Engagement,
    PlanItem,
    Post,
    PostTarget,
    User,
    Workspace,
)

router = APIRouter()

CAMPAIGN_STATUSES = ("planning", "active", "completed", "archived")
ITEM_KINDS = ("task", "event")
ITEM_STATUSES = ("idea", "todo", "doing", "done", "cancelled")
SUBJECTS = {"campaign": Campaign, "item": PlanItem, "post": Post}
COLOR = re.compile(r"^#[0-9A-Fa-f]{6}$")


def slugify(name: str) -> str:
    """Lower case words joined by hyphens: safe in a link's campaign tag."""
    plain = re.sub(r"['’]", "", name.lower())  # men's -> mens, not men-s
    return re.sub(r"[^a-z0-9]+", "-", plain).strip("-")[:80] or "campaign"


async def _mine(s: AsyncSession, model, row_id: uuid.UUID, user: User, what: str):
    """A row of this workspace, or a 404 that says what is missing."""
    row = await s.get(model, row_id)
    if row is None or row.workspace_id != user.workspace_id:
        raise HTTPException(404, f"No such {what}")
    return row


async def _check_refs(
    s: AsyncSession, user: User, *, campaign_id=None, assignee_id=None, post_id=None
) -> None:
    if campaign_id:
        await _mine(s, Campaign, campaign_id, user, "campaign")
    if assignee_id:
        await _mine(s, User, assignee_id, user, "person")
    if post_id:
        await _mine(s, Post, post_id, user, "post")


def _aware(when: datetime | None, what: str) -> datetime | None:
    if when is not None and when.tzinfo is None:
        raise HTTPException(400, f"The {what} needs a time zone")
    return when.astimezone(UTC) if when else None


# --- voice --------------------------------------------------------------------
# One document for the whole team: how its content should sound, what to say
# and what to avoid. People read it; connected agents are given it before they write.


async def _voice(s: AsyncSession, workspace: Workspace) -> dict:
    by = await s.get(User, workspace.voice_updated_by) if workspace.voice_updated_by else None
    return {
        "text": workspace.voice,
        "updated_at": workspace.voice_updated_at.isoformat() if workspace.voice_updated_at else None,
        "updated_by": _person(by) if by else None,
    }


@router.get("/api/voice")
async def get_voice(user: User = Depends(person), settings: Settings = Depends(get_settings)) -> dict:
    async with db.session(settings) as s:
        return await _voice(s, await s.get(Workspace, user.workspace_id))


class VoiceIn(BaseModel):
    text: str = Field(max_length=20_000)


@router.put("/api/voice", dependencies=[Depends(from_this_app)])
async def set_voice(
    body: VoiceIn, user: User = Depends(person), settings: Settings = Depends(get_settings)
) -> dict:
    async with db.session(settings) as s:
        workspace = await s.get(Workspace, user.workspace_id, with_for_update=True)
        workspace.voice = body.text.strip()
        workspace.voice_updated_at, workspace.voice_updated_by = publishing.now(), user.id
        return await _voice(s, workspace)


# --- campaigns ----------------------------------------------------------------


def _campaign(c: Campaign, counts: dict | None = None) -> dict:
    return {
        "id": str(c.id),
        "name": c.name,
        "slug": c.slug,
        "color": c.color,
        "status": c.status,
        "starts_on": c.starts_on.isoformat() if c.starts_on else None,
        "ends_on": c.ends_on.isoformat() if c.ends_on else None,
        "owner": _person(c.owner) if c.owner else None,
        "brief": c.brief,
        **({"counts": counts} if counts is not None else {}),
    }


async def _counts(s: AsyncSession, workspace_id: uuid.UUID) -> dict[uuid.UUID, dict]:
    """Per campaign: items open and done, posts planned and published, asks of
    partners still open, and links to what partners posted."""
    out: dict[uuid.UUID, dict] = {}

    def slot(campaign_id: uuid.UUID) -> dict:
        return out.setdefault(campaign_id, dict(_EMPTY))

    items = await s.execute(
        select(PlanItem.campaign_id, PlanItem.status, func.count())
        .where(PlanItem.workspace_id == workspace_id, PlanItem.campaign_id.is_not(None))
        .group_by(PlanItem.campaign_id, PlanItem.status)
    )
    for campaign_id, status, n in items:
        if status == "done":
            slot(campaign_id)["items_done"] += n
        elif status != "cancelled":
            slot(campaign_id)["items_open"] += n
    posts = await s.execute(
        select(Post.campaign_id, Post.status, func.count())
        .where(Post.workspace_id == workspace_id, Post.campaign_id.is_not(None))
        .group_by(Post.campaign_id, Post.status)
    )
    for campaign_id, status, n in posts:
        if status in ("published", "partial"):
            slot(campaign_id)["posts_published"] += n
        elif status in ("stub", "draft", "scheduled", "publishing"):
            slot(campaign_id)["posts_planned"] += n
    asks = await s.execute(
        select(Ask.campaign_id, func.count())
        .where(Ask.workspace_id == workspace_id, Ask.status.in_(("to_ask", "asked", "agreed")))
        .group_by(Ask.campaign_id)
    )
    for campaign_id, n in asks:
        slot(campaign_id)["asks_open"] = n
    partner_posts = await s.execute(
        select(Ask.campaign_id, func.count())
        .join(Engagement, Engagement.ask_id == Ask.id)
        .where(Ask.workspace_id == workspace_id)
        .group_by(Ask.campaign_id)
    )
    for campaign_id, n in partner_posts:
        slot(campaign_id)["partner_posts"] = n
    return out


_EMPTY = {
    "items_open": 0,
    "items_done": 0,
    "posts_planned": 0,
    "posts_published": 0,
    "asks_open": 0,
    "partner_posts": 0,
}
_CAMPAIGN_OPTIONS = (selectinload(Campaign.owner),)


@router.get("/api/campaigns")
async def list_campaigns(
    user: User = Depends(person), settings: Settings = Depends(get_settings)
) -> list[dict]:
    async with db.session(settings) as s:
        rows = await s.scalars(
            select(Campaign)
            .where(Campaign.workspace_id == user.workspace_id)
            .order_by(Campaign.starts_on.desc().nulls_first(), Campaign.created_at.desc())
            .options(*_CAMPAIGN_OPTIONS)
        )
        counts = await _counts(s, user.workspace_id)
        return [_campaign(c, counts.get(c.id, _EMPTY)) for c in rows]


class CampaignIn(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    color: str | None = None
    status: str | None = None
    starts_on: date | None = None
    ends_on: date | None = None
    owner_id: uuid.UUID | None = None
    brief: str | None = Field(default=None, max_length=50_000)


def _check_campaign(body: CampaignIn, starts: date | None, ends: date | None) -> None:
    if body.color is not None and not COLOR.match(body.color):
        raise HTTPException(400, "The colour must look like #4EB3E8")
    if body.status is not None and body.status not in CAMPAIGN_STATUSES:
        raise HTTPException(400, f"A campaign is one of: {', '.join(CAMPAIGN_STATUSES)}")
    if starts and ends and ends < starts:
        raise HTTPException(400, "A campaign cannot end before it starts")


async def _free_slug(s: AsyncSession, workspace_id: uuid.UUID, name: str) -> str:
    base = slugify(name)
    taken = set(
        await s.scalars(
            select(Campaign.slug).where(
                Campaign.workspace_id == workspace_id, Campaign.slug.like(f"{base}%")
            )
        )
    )
    slug, n = base, 2
    while slug in taken:
        slug, n = f"{base[:76]}-{n}", n + 1
    return slug


@router.post("/api/campaigns", dependencies=[Depends(from_this_app)])
async def create_campaign(
    body: CampaignIn, user: User = Depends(person), settings: Settings = Depends(get_settings)
) -> dict:
    name = " ".join((body.name or "").split())
    if not name:
        raise HTTPException(400, "Name the campaign")
    _check_campaign(body, body.starts_on, body.ends_on)
    async with db.session(settings) as s:
        await _check_refs(s, user, assignee_id=body.owner_id)
        campaign = Campaign(
            workspace_id=user.workspace_id,
            name=name,
            slug=await _free_slug(s, user.workspace_id, name),
            color=body.color or "#4EB3E8",
            status=body.status or "planning",
            starts_on=body.starts_on,
            ends_on=body.ends_on,
            owner_id=body.owner_id or user.id,
            brief=body.brief or "",
            created_by=user.id,
        )
        s.add(campaign)
        await s.flush()
        publishing.note(s, campaign, "created", f"Campaign “{name}” created", actor=user)
        await s.refresh(campaign, ["owner"])
        return _campaign(campaign, _EMPTY)


@router.get("/api/campaigns/{campaign_id}")
async def get_campaign(
    campaign_id: uuid.UUID,
    user: User = Depends(person),
    settings: Settings = Depends(get_settings),
) -> dict:
    async with db.session(settings) as s:
        campaign = await _mine(s, Campaign, campaign_id, user, "campaign")
        await s.refresh(campaign, ["owner"])
        counts = await _counts(s, user.workspace_id)
        return _campaign(campaign, counts.get(campaign.id, _EMPTY))


@router.patch("/api/campaigns/{campaign_id}", dependencies=[Depends(from_this_app)])
async def update_campaign(
    campaign_id: uuid.UUID,
    body: CampaignIn,
    user: User = Depends(person),
    settings: Settings = Depends(get_settings),
) -> dict:
    sent = body.model_fields_set
    async with db.session(settings) as s:
        campaign = await _mine(s, Campaign, campaign_id, user, "campaign")
        _check_campaign(
            body,
            body.starts_on if "starts_on" in sent else campaign.starts_on,
            body.ends_on if "ends_on" in sent else campaign.ends_on,
        )
        await _check_refs(s, user, assignee_id=body.owner_id)
        was = campaign.status
        if "name" in sent and body.name:
            campaign.name = " ".join(body.name.split())
        for field in ("color", "status", "brief"):
            if field in sent and getattr(body, field) is not None:
                setattr(campaign, field, getattr(body, field))
        for field in ("starts_on", "ends_on", "owner_id"):
            if field in sent:
                setattr(campaign, field, getattr(body, field))
        if campaign.status != was:
            publishing.note(
                s, campaign, "status", f"Campaign “{campaign.name}” is now {campaign.status}", actor=user
            )
        await s.flush()
        await s.refresh(campaign, ["owner"])
        counts = await _counts(s, user.workspace_id)
        return _campaign(campaign, counts.get(campaign.id, _EMPTY))


@router.delete("/api/campaigns/{campaign_id}", dependencies=[Depends(from_this_app)])
async def delete_campaign(
    campaign_id: uuid.UUID,
    user: User = Depends(person),
    settings: Settings = Depends(get_settings),
) -> dict:
    """Only an empty campaign can be deleted. One with work in it is archived."""
    async with db.session(settings) as s:
        campaign = await _mine(s, Campaign, campaign_id, user, "campaign")
        counts = (await _counts(s, user.workspace_id)).get(campaign.id)
        if counts and any(counts.values()):
            raise HTTPException(409, "This campaign has posts, plan items or asks of partners. Archive it instead.")
        await s.execute(
            delete(Comment).where(Comment.subject_type == "campaign", Comment.subject_id == campaign.id)
        )
        await s.delete(campaign)
    return {"outcome": "removed"}


# --- plan items -----------------------------------------------------------------

_ITEM_OPTIONS = (selectinload(PlanItem.campaign), selectinload(PlanItem.assignee))


def _item(i: PlanItem) -> dict:
    return {
        "id": str(i.id),
        "kind": i.kind,
        "title": i.title,
        "notes": i.notes,
        "status": i.status,
        "campaign": (
            {"id": str(i.campaign.id), "name": i.campaign.name, "color": i.campaign.color}
            if i.campaign
            else None
        ),
        "assignee": _person(i.assignee) if i.assignee else None,
        "starts_at": i.starts_at.isoformat() if i.starts_at else None,
        "ends_at": i.ends_at.isoformat() if i.ends_at else None,
        "place": i.place,
        "post_id": str(i.post_id) if i.post_id else None,
        "completed_at": i.completed_at.isoformat() if i.completed_at else None,
        "completed_via": i.completed_via,
    }


@router.get("/api/items")
async def list_items(
    campaign_id: uuid.UUID | None = None,
    mine: bool = False,
    user: User = Depends(person),
    settings: Settings = Depends(get_settings),
) -> list[dict]:
    """The plan. Finished and cancelled items drop off after 30 days."""
    recent = publishing.now() - timedelta(days=30)
    query = select(PlanItem).where(
        PlanItem.workspace_id == user.workspace_id,
        or_(
            PlanItem.status.not_in(("done", "cancelled")),
            func.coalesce(PlanItem.completed_at, PlanItem.created_at) >= recent,
        ),
    )
    if campaign_id:
        query = query.where(PlanItem.campaign_id == campaign_id)
    if mine:
        query = query.where(PlanItem.assignee_id == user.id)
    async with db.session(settings) as s:
        rows = await s.scalars(
            query.order_by(PlanItem.starts_at.asc().nulls_last(), PlanItem.created_at)
            .limit(500)
            .options(*_ITEM_OPTIONS)
        )
        return [_item(i) for i in rows]


class ItemIn(BaseModel):
    kind: str | None = None
    title: str | None = Field(default=None, min_length=1, max_length=300)
    notes: str | None = Field(default=None, max_length=20_000)
    status: str | None = None
    campaign_id: uuid.UUID | None = None
    assignee_id: uuid.UUID | None = None
    starts_at: datetime | None = None
    ends_at: datetime | None = None
    place: str | None = Field(default=None, max_length=300)
    post_id: uuid.UUID | None = None


def _check_item(body: ItemIn) -> None:
    if body.kind is not None and body.kind not in ITEM_KINDS:
        raise HTTPException(400, f"An item is one of: {', '.join(ITEM_KINDS)}")
    if body.status is not None and body.status not in ITEM_STATUSES:
        raise HTTPException(400, f"An item's status is one of: {', '.join(ITEM_STATUSES)}")


def _close(item: PlanItem, user: User | None, via: str) -> None:
    item.completed_at, item.completed_by, item.completed_via = (
        publishing.now(),
        user.id if user else None,
        via,
    )


def _set_status(s: AsyncSession, item: PlanItem, status: str, user: User) -> None:
    if status == item.status:
        return
    item.status = status
    if status == "done":
        _close(item, user, "person")
    else:
        item.completed_at = item.completed_by = item.completed_via = None
    publishing.note(s, item, "status", f"“{item.title}” moved to {status}", actor=user)


@router.post("/api/items", dependencies=[Depends(from_this_app)])
async def create_item(
    body: ItemIn, user: User = Depends(person), settings: Settings = Depends(get_settings)
) -> dict:
    title = " ".join((body.title or "").split())
    if not title:
        raise HTTPException(400, "Give the item a title")
    _check_item(body)
    starts, ends = _aware(body.starts_at, "start"), _aware(body.ends_at, "end")
    if starts and ends and ends < starts:
        raise HTTPException(400, "An event cannot end before it starts")
    async with db.session(settings) as s:
        await _check_refs(
            s, user, campaign_id=body.campaign_id, assignee_id=body.assignee_id, post_id=body.post_id
        )
        item = PlanItem(
            workspace_id=user.workspace_id,
            campaign_id=body.campaign_id,
            kind=body.kind or "task",
            title=title,
            notes=body.notes or "",
            status=body.status or "todo",
            assignee_id=body.assignee_id,
            starts_at=starts,
            ends_at=ends,
            place=body.place or "",
            post_id=body.post_id,
            created_by=user.id,
        )
        if item.status == "done":
            _close(item, user, "person")
        s.add(item)
        await s.flush()
        publishing.note(s, item, "created", f"“{title}” added to the plan", actor=user)
        return _item(await s.get(PlanItem, item.id, options=_ITEM_OPTIONS, populate_existing=True))


@router.patch("/api/items/{item_id}", dependencies=[Depends(from_this_app)])
async def update_item(
    item_id: uuid.UUID,
    body: ItemIn,
    user: User = Depends(person),
    settings: Settings = Depends(get_settings),
) -> dict:
    sent = body.model_fields_set
    _check_item(body)
    async with db.session(settings) as s:
        item = await _mine(s, PlanItem, item_id, user, "item")
        await _check_refs(
            s, user, campaign_id=body.campaign_id, assignee_id=body.assignee_id, post_id=body.post_id
        )
        if "title" in sent and body.title:
            item.title = " ".join(body.title.split())
        for field in ("kind", "notes", "place"):
            if field in sent and getattr(body, field) is not None:
                setattr(item, field, getattr(body, field))
        for field in ("campaign_id", "assignee_id", "post_id"):
            if field in sent:
                setattr(item, field, getattr(body, field))
        if "starts_at" in sent:
            item.starts_at = _aware(body.starts_at, "start")
        if "ends_at" in sent:
            item.ends_at = _aware(body.ends_at, "end")
        if item.starts_at and item.ends_at and item.ends_at < item.starts_at:
            raise HTTPException(400, "An event cannot end before it starts")
        if "status" in sent and body.status:
            _set_status(s, item, body.status, user)
        await s.flush()
        return _item(await s.get(PlanItem, item.id, options=_ITEM_OPTIONS, populate_existing=True))


@router.delete("/api/items/{item_id}", dependencies=[Depends(from_this_app)])
async def delete_item(
    item_id: uuid.UUID, user: User = Depends(person), settings: Settings = Depends(get_settings)
) -> dict:
    async with db.session(settings) as s:
        item = await _mine(s, PlanItem, item_id, user, "item")
        await s.execute(
            delete(Comment).where(Comment.subject_type == "item", Comment.subject_id == item.id)
        )
        await s.delete(item)
    return {"outcome": "removed"}


# --- calendar -------------------------------------------------------------------


@router.get("/api/calendar")
async def calendar(
    start: date,
    end: date,
    user: User = Depends(person),
    settings: Settings = Depends(get_settings),
) -> dict:
    """Everything with a date between `start` and `end` (both included): posts,
    plan items, and the campaigns whose span touches the range."""
    if end < start or (end - start).days > 100:
        raise HTTPException(400, "Ask for a range of up to 100 days")
    # A day either side, so a day in the viewer's time zone is always covered.
    lo = datetime.combine(start, time.min, UTC) - timedelta(days=1)
    hi = datetime.combine(end, time.max, UTC) + timedelta(days=1)
    async with db.session(settings) as s:
        posts = await s.scalars(
            select(Post)
            .where(
                Post.workspace_id == user.workspace_id,
                Post.scheduled_at.between(lo, hi),
                Post.status != "archived",
            )
            .order_by(Post.scheduled_at)
            .options(*_POST_OPTIONS)
        )
        items = await s.scalars(
            select(PlanItem)
            .where(
                PlanItem.workspace_id == user.workspace_id,
                PlanItem.starts_at.between(lo, hi),
                PlanItem.kind == "event",  # the plan is posts and dated events only
            )
            .order_by(PlanItem.starts_at)
            .options(*_ITEM_OPTIONS)
        )
        campaigns = await s.scalars(
            select(Campaign)
            .where(
                Campaign.workspace_id == user.workspace_id,
                Campaign.status != "archived",
                Campaign.starts_on <= end,
                func.coalesce(Campaign.ends_on, Campaign.starts_on) >= start,
            )
            .order_by(Campaign.starts_on)
            .options(*_CAMPAIGN_OPTIONS)
        )
        return {
            "posts": [_post(p) for p in posts],
            "items": [_item(i) for i in items],
            "campaigns": [_campaign(c) for c in campaigns],
        }


# --- comments -------------------------------------------------------------------


def _comment(c: Comment) -> dict:
    return {
        "id": str(c.id),
        "subject_type": c.subject_type,
        "subject_id": str(c.subject_id),
        "author": _person(c.author),
        "body": c.body,
        "mentions": c.mentions,
        "created_at": c.created_at.isoformat(),
    }


async def _subject(s: AsyncSession, user: User, subject_type: str, subject_id: uuid.UUID):
    if subject_type not in SUBJECTS:
        raise HTTPException(400, f"Comments go on one of: {', '.join(SUBJECTS)}")
    return await _mine(s, SUBJECTS[subject_type], subject_id, user, subject_type)


@router.get("/api/comments")
async def list_comments(
    subject_type: str,
    subject_id: uuid.UUID,
    user: User = Depends(person),
    settings: Settings = Depends(get_settings),
) -> list[dict]:
    async with db.session(settings) as s:
        await _subject(s, user, subject_type, subject_id)
        rows = await s.scalars(
            select(Comment)
            .where(Comment.subject_type == subject_type, Comment.subject_id == subject_id)
            .order_by(Comment.created_at)
            .options(selectinload(Comment.author))
        )
        return [_comment(c) for c in rows]


class CommentIn(BaseModel):
    subject_type: str
    subject_id: uuid.UUID
    body: str = Field(min_length=1, max_length=5000)
    mentions: list[uuid.UUID] = Field(default_factory=list, max_length=50)


def _label(subject) -> str:
    if isinstance(subject, Post):
        text = " ".join((subject.text or subject.brief).split())
        return f"the post “{text[:60]}{'…' if len(text) > 60 else ''}”"
    return f"“{subject.name if isinstance(subject, Campaign) else subject.title}”"


@router.post("/api/comments", dependencies=[Depends(from_this_app)])
async def create_comment(
    body: CommentIn, user: User = Depends(person), settings: Settings = Depends(get_settings)
) -> dict:
    text = body.body.strip()
    if not text:
        raise HTTPException(400, "Write a comment")
    async with db.session(settings) as s:
        subject = await _subject(s, user, body.subject_type, body.subject_id)
        known = set(
            await s.scalars(
                select(User.id).where(
                    User.workspace_id == user.workspace_id, User.id.in_(set(body.mentions))
                )
            )
        )
        comment = Comment(
            workspace_id=user.workspace_id,
            subject_type=body.subject_type,
            subject_id=body.subject_id,
            author_id=user.id,
            body=text,
            mentions=[str(m) for m in body.mentions if m in known],
        )
        s.add(comment)
        await s.flush()
        publishing.note(s, subject, "comment", f"Comment on {_label(subject)}", actor=user)
        await s.refresh(comment, ["author"])
        return _comment(comment)


@router.delete("/api/comments/{comment_id}", dependencies=[Depends(from_this_app)])
async def delete_comment(
    comment_id: uuid.UUID,
    user: User = Depends(person),
    settings: Settings = Depends(get_settings),
) -> dict:
    async with db.session(settings) as s:
        comment = await _mine(s, Comment, comment_id, user, "comment")
        if comment.author_id != user.id:
            raise HTTPException(403, "Only its author can remove a comment")
        await s.delete(comment)
    return {"outcome": "removed"}


# --- for you, and what happened -------------------------------------------------


@router.get("/api/inbox")
async def inbox(
    person_id: uuid.UUID | None = None,
    everyone: bool = False,
    campaign_id: uuid.UUID | None = None,
    user: User = Depends(person),
    settings: Settings = Depends(get_settings),
) -> dict:
    """A to-do list of content: the posts one person still has to write,
    finish, post by hand or review, the partners they still have to ask or
    hear back from, plus recent comments that mention them. The signed-in
    person's by default; `person_id` names a teammate and `everyone` lists the
    whole team's."""
    from . import partners  # it builds on this module

    who = person_id or user.id
    def targets(*where):
        """Posts with a target matching `where` (on PostTarget and Account)."""
        return (
            select(PostTarget.post_id)
            .join(Account, Account.id == PostTarget.account_id)
            .where(*where)
        )

    by_hand = PostTarget.status == "manual"  # waiting for someone to post it
    unwritten = Post.status.in_(("stub", "draft"))
    waiting = Post.status.in_(("scheduled", "publishing"))
    out = Post.status.in_(("published", "partial")) & Post.reviewed_at.is_(None)
    if everyone:
        wanted = or_(unwritten, waiting & Post.id.in_(targets(by_hand)), out)
    else:
        theirs = or_(Post.assignee_id == who, Post.assignee_id.is_(None) & (Post.author_id == who))
        wanted = or_(
            # To write or finish: theirs, or written for their own account.
            unwritten & or_(theirs, Post.id.in_(targets(Account.owner_id == who))),
            # To post by hand: on their own account, or theirs on an official one.
            waiting & Post.id.in_(targets(by_hand, Account.owner_id == who)),
            waiting & theirs & Post.id.in_(targets(by_hand, Account.owner_id.is_(None))),
            # Out, and not yet looked at.
            out & theirs,
        )
    post_filter = [Post.workspace_id == user.workspace_id, wanted]
    if campaign_id:
        post_filter.append(Post.campaign_id == campaign_id)
    async with db.session(settings) as s:
        mentions = await s.scalars(
            select(Comment)
            .where(
                Comment.workspace_id == user.workspace_id,
                Comment.mentions.contains([str(who)]),
                # Mentions are shown on one person's list, not the team's.
                sa_false() if everyone or campaign_id else sa_true(),
                Comment.created_at >= publishing.now() - timedelta(days=30),
            )
            .order_by(Comment.created_at.desc())
            .limit(50)
            .options(selectinload(Comment.author))
        )
        posts = await s.scalars(
            select(Post)
            .where(*post_filter)
            .order_by(Post.scheduled_at.asc().nulls_last(), Post.created_at)
            .limit(200)
            .options(*_POST_OPTIONS)
        )
        return {
            "mentions": [_comment(c) for c in mentions],
            "posts": [_post(p) for p in posts],
            "asks": await partners.waiting(s, settings, user, who, everyone, campaign_id),
        }


@router.get("/api/activity")
async def activity(
    campaign_id: uuid.UUID | None = None,
    user: User = Depends(person),
    settings: Settings = Depends(get_settings),
) -> list[dict]:
    query = select(Activity).where(Activity.workspace_id == user.workspace_id)
    if campaign_id:
        query = query.where(Activity.campaign_id == campaign_id)
    async with db.session(settings) as s:
        rows = await s.scalars(
            query.order_by(Activity.created_at.desc()).limit(100).options(selectinload(Activity.actor))
        )
        return [
            {
                "id": str(a.id),
                "actor": _person(a.actor) if a.actor else None,
                "subject_type": a.subject_type,
                "subject_id": str(a.subject_id),
                "action": a.action,
                "summary": a.summary,
                "via": a.via,
                "created_at": a.created_at.isoformat(),
            }
            for a in rows
        ]
