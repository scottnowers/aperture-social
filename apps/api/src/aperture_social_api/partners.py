"""Partners: other organisations and people a campaign asks to pass its content
on, what was asked of each, and the links to what they then posted.

A partner is a name, a note and their channels. No contact details are kept:
the team reaches a partner through the partner's own channel. The app tracks
the asking; it never contacts anyone.
"""

import re
import uuid
from datetime import date
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from . import db, links, publishing
from .api import MANUAL_HOSTS, _host, _person, from_this_app, network_identity, person
from .config import Settings, get_settings
from .models import Ask, Campaign, Engagement, Link, Partner, PartnerChannel, Post, User
from .planning import _mine, slugify

router = APIRouter()

# The networks a partner can have a channel on, and the hosts a link to one of
# their posts may be on. Empty: many servers, so the link is on the channel's own.
POST_HOSTS: dict[str, tuple[str, ...]] = {
    "bluesky": ("bsky.app",),
    "mastodon": (),
    **{name: hosts for name, hosts in MANUAL_HOSTS.items() if hosts is not None},
}
KINDS = {
    "repost": "a repost",
    "quote": "a quote post",
    "shoutout": "a shoutout",
    "own_post": "a post of their own",
    "other": "something else",
}
OPEN = ("to_ask", "asked", "agreed")
STATUSES = (*OPEN, "done", "declined")


# --- partners -----------------------------------------------------------------


def _channel(c: PartnerChannel) -> dict:
    return {"id": str(c.id), "platform": c.platform, "handle": c.handle, "service_url": c.service_url}


def _partner(p: Partner, counts: dict | None = None) -> dict:
    return {
        "id": str(p.id),
        "name": p.name,
        "slug": p.slug,
        "notes": p.notes,
        "archived": p.archived_at is not None,
        "channels": [_channel(c) for c in p.channels],
        **({"counts": counts} if counts is not None else {}),
    }


_NONE = {"asks_open": 0, "asks_done": 0, "posts": 0}
_PARTNER_OPTIONS = (selectinload(Partner.channels),)


async def _partner_counts(s: AsyncSession, workspace_id: uuid.UUID) -> dict[uuid.UUID, dict]:
    """Per partner: asks still open, asks done, and links to posts recorded."""
    out: dict[uuid.UUID, dict] = {}
    asks = await s.execute(
        select(Ask.partner_id, Ask.status, func.count())
        .where(Ask.workspace_id == workspace_id)
        .group_by(Ask.partner_id, Ask.status)
    )
    for partner_id, status, n in asks:
        slot = out.setdefault(partner_id, dict(_NONE))
        if status in OPEN:
            slot["asks_open"] += n
        elif status == "done":
            slot["asks_done"] += n
    posts = await s.execute(
        select(Ask.partner_id, func.count())
        .join(Engagement, Engagement.ask_id == Ask.id)
        .where(Ask.workspace_id == workspace_id)
        .group_by(Ask.partner_id)
    )
    for partner_id, n in posts:
        out.setdefault(partner_id, dict(_NONE))["posts"] = n
    return out


class ChannelIn(BaseModel):
    platform: str
    handle: str = Field(min_length=1, max_length=100)
    # The server the account is on, for a network that is many servers.
    instance: str = Field("", max_length=253)


class PartnerIn(BaseModel):
    name: str | None = Field(default=None, max_length=200)
    notes: str | None = Field(default=None, max_length=5000)
    channels: list[ChannelIn] = Field(default_factory=list, max_length=20)
    archived: bool | None = None


def _identity(body: ChannelIn) -> tuple[str, str]:
    """(service_url, handle) for a partner's channel."""
    if body.platform not in POST_HOSTS:
        raise HTTPException(400, f"A partner's channel is on one of: {', '.join(POST_HOSTS)}")
    service_url, _, handle = network_identity(
        body.platform, POST_HOSTS[body.platform], body.handle, body.instance
    )
    return service_url, handle


def _add_channel(partner: Partner, body: ChannelIn) -> None:
    service_url, handle = _identity(body)
    same = (body.platform, service_url, handle.lower())
    if any((c.platform, c.service_url, c.handle.lower()) == same for c in partner.channels):
        return  # already there: adding it again changes nothing
    partner.channels.append(
        PartnerChannel(
            workspace_id=partner.workspace_id,
            platform=body.platform,
            service_url=service_url,
            handle=handle,
        )
    )


async def _free_slug(s: AsyncSession, workspace_id: uuid.UUID, name: str) -> str:
    base = slugify(name) if re.search(r"[a-z0-9]", name.lower()) else "partner"
    taken = set(
        await s.scalars(
            select(Partner.slug).where(
                Partner.workspace_id == workspace_id, Partner.slug.like(f"{base}%")
            )
        )
    )
    slug, n = base, 2
    while slug in taken:
        slug, n = f"{base[:76]}-{n}", n + 1
    return slug


async def _name_is_free(s: AsyncSession, user: User, name: str, but: uuid.UUID | None = None) -> None:
    query = select(Partner.id).where(
        Partner.workspace_id == user.workspace_id, func.lower(Partner.name) == name.lower()
    )
    if but:
        query = query.where(Partner.id != but)
    clash = await s.scalar(query.limit(1))
    if clash:
        raise HTTPException(409, f"“{name}” is already a partner")


@router.get("/api/partners")
async def list_partners(
    archived: bool = False,
    user: User = Depends(person),
    settings: Settings = Depends(get_settings),
) -> list[dict]:
    query = select(Partner).where(Partner.workspace_id == user.workspace_id)
    if not archived:
        query = query.where(Partner.archived_at.is_(None))
    async with db.session(settings) as s:
        rows = await s.scalars(query.order_by(func.lower(Partner.name)).options(*_PARTNER_OPTIONS))
        counts = await _partner_counts(s, user.workspace_id)
        return [_partner(p, counts.get(p.id, _NONE)) for p in rows]


@router.post("/api/partners", dependencies=[Depends(from_this_app)])
async def create_partner(
    body: PartnerIn, user: User = Depends(person), settings: Settings = Depends(get_settings)
) -> dict:
    name = " ".join((body.name or "").split())
    if not name:
        raise HTTPException(400, "Name the partner")
    async with db.session(settings) as s:
        await _name_is_free(s, user, name)
        partner = Partner(
            workspace_id=user.workspace_id,
            name=name,
            slug=await _free_slug(s, user.workspace_id, name),
            notes=(body.notes or "").strip(),
            created_by=user.id,
            channels=[],
        )
        for channel in body.channels:
            _add_channel(partner, channel)
        s.add(partner)
        await s.flush()
        return _partner(partner, _NONE)


async def _one(s: AsyncSession, partner_id: uuid.UUID, user: User) -> Partner:
    partner = await s.get(Partner, partner_id, options=_PARTNER_OPTIONS, populate_existing=True)
    if partner is None or partner.workspace_id != user.workspace_id:
        raise HTTPException(404, "No such partner")
    return partner


@router.get("/api/partners/{partner_id}")
async def get_partner(
    partner_id: uuid.UUID, user: User = Depends(person), settings: Settings = Depends(get_settings)
) -> dict:
    """One partner, with everything asked of them in every campaign."""
    async with db.session(settings) as s:
        partner = await _one(s, partner_id, user)
        counts = await _partner_counts(s, user.workspace_id)
        rows = await s.scalars(
            select(Ask)
            .where(Ask.partner_id == partner.id)
            .order_by(Ask.created_at.desc())
            .limit(500)
            .options(*_ASK_OPTIONS)
        )
        return {
            **_partner(partner, counts.get(partner.id, _NONE)),
            "asks": await _asks(s, settings, rows.all()),
        }


@router.patch("/api/partners/{partner_id}", dependencies=[Depends(from_this_app)])
async def update_partner(
    partner_id: uuid.UUID,
    body: PartnerIn,
    user: User = Depends(person),
    settings: Settings = Depends(get_settings),
) -> dict:
    """Rename a partner, change the note, add channels, or archive them. The tag
    on their measured links never changes: it may already be in someone's reports."""
    sent = body.model_fields_set
    async with db.session(settings) as s:
        partner = await _one(s, partner_id, user)
        if "name" in sent:
            name = " ".join((body.name or "").split())
            if not name:
                raise HTTPException(400, "Name the partner")
            await _name_is_free(s, user, name, partner.id)
            partner.name = name
        if "notes" in sent:
            partner.notes = (body.notes or "").strip()
        for channel in body.channels:
            _add_channel(partner, channel)
        if body.archived is not None:
            partner.archived_at = (partner.archived_at or publishing.now()) if body.archived else None
        await s.flush()
        counts = await _partner_counts(s, user.workspace_id)
        return _partner(partner, counts.get(partner.id, _NONE))


@router.post("/api/partners/{partner_id}/channels", dependencies=[Depends(from_this_app)])
async def add_channel(
    partner_id: uuid.UUID,
    body: ChannelIn,
    user: User = Depends(person),
    settings: Settings = Depends(get_settings),
) -> dict:
    async with db.session(settings) as s:
        partner = await _one(s, partner_id, user)
        _add_channel(partner, body)
        await s.flush()
        return _partner(partner)


@router.delete("/api/partner-channels/{channel_id}", dependencies=[Depends(from_this_app)])
async def remove_channel(
    channel_id: uuid.UUID, user: User = Depends(person), settings: Settings = Depends(get_settings)
) -> dict:
    """Remove a channel. Links already recorded on it are kept."""
    async with db.session(settings) as s:
        channel = await _mine(s, PartnerChannel, channel_id, user, "channel")
        await s.delete(channel)
    return {"outcome": "removed"}


# --- asks -----------------------------------------------------------------------

_ASK_OPTIONS = (
    selectinload(Ask.partner).selectinload(Partner.channels),
    selectinload(Ask.campaign),
    selectinload(Ask.post),
    selectinload(Ask.owner),
    selectinload(Ask.engagements).selectinload(Engagement.channel),
    selectinload(Ask.links).selectinload(Link.campaign),
)


def _ask(settings: Settings, a: Ask, counts: dict) -> dict:
    return {
        "id": str(a.id),
        "kind": a.kind,
        "note": a.note,
        "status": a.status,
        "due_on": a.due_on.isoformat() if a.due_on else None,
        "campaign": {"id": str(a.campaign.id), "name": a.campaign.name, "color": a.campaign.color},
        "partner": _partner(a.partner),
        "post": (
            {"id": str(a.post.id), "text": a.post.text or a.post.brief, "status": a.post.status}
            if a.post
            else None
        ),
        "owner": _person(a.owner) if a.owner else None,
        "engagements": [
            {
                "id": str(e.id),
                "platform": e.platform,
                "url": e.url,
                "handle": e.channel.handle if e.channel else "",
                "created_at": e.created_at.isoformat(),
            }
            for e in a.engagements
        ],
        # Measured links made for this partner in this campaign, with their visits.
        "links": [
            links._link(settings, k, counts[k.id]) for k in a.links if k.archived_at is None
        ],
        "asked_at": a.asked_at.isoformat() if a.asked_at else None,
        "done_at": a.done_at.isoformat() if a.done_at else None,
        "created_at": a.created_at.isoformat(),
    }


async def _asks(s: AsyncSession, settings: Settings, rows: list[Ask]) -> list[dict]:
    counts = await links._counts(s, [k.id for a in rows for k in a.links])
    return [_ask(settings, a, counts) for a in rows]


async def _one_ask(s: AsyncSession, settings: Settings, ask_id: uuid.UUID) -> dict:
    ask = await s.get(Ask, ask_id, options=_ASK_OPTIONS, populate_existing=True)
    return (await _asks(s, settings, [ask]))[0]


async def waiting(
    s: AsyncSession,
    settings: Settings,
    user: User,
    who: uuid.UUID,
    everyone: bool,
    campaign_id: uuid.UUID | None,
) -> list[dict]:
    """The asks still open that one person is doing (or everyone's): for To do."""
    query = select(Ask).where(Ask.workspace_id == user.workspace_id, Ask.status.in_(OPEN))
    if not everyone:
        query = query.where(Ask.owner_id == who)
    if campaign_id:
        query = query.where(Ask.campaign_id == campaign_id)
    rows = await s.scalars(
        query.order_by(Ask.due_on.asc().nulls_last(), Ask.created_at).limit(200).options(*_ASK_OPTIONS)
    )
    return await _asks(s, settings, rows.all())


@router.get("/api/asks")
async def list_asks(
    campaign_id: uuid.UUID | None = None,
    partner_id: uuid.UUID | None = None,
    status: str | None = None,
    user: User = Depends(person),
    settings: Settings = Depends(get_settings),
) -> list[dict]:
    query = select(Ask).where(Ask.workspace_id == user.workspace_id)
    if campaign_id:
        query = query.where(Ask.campaign_id == campaign_id)
    if partner_id:
        query = query.where(Ask.partner_id == partner_id)
    if status:
        query = query.where(Ask.status == status)
    async with db.session(settings) as s:
        rows = await s.scalars(query.order_by(Ask.created_at).limit(500).options(*_ASK_OPTIONS))
        return await _asks(s, settings, rows.all())


class AskIn(BaseModel):
    campaign_id: uuid.UUID | None = None
    partner_id: uuid.UUID | None = None
    # The post of ours it is about. Left out: the campaign in general.
    post_id: uuid.UUID | None = None
    kind: str | None = None
    note: str | None = Field(default=None, max_length=500)
    status: str | None = None
    owner_id: uuid.UUID | None = None
    due_on: date | None = None


def _check_ask(body: AskIn) -> None:
    if body.kind is not None and body.kind not in KINDS:
        raise HTTPException(400, f"An ask is for one of: {', '.join(KINDS)}")
    if body.status is not None and body.status not in STATUSES:
        raise HTTPException(400, f"An ask's status is one of: {', '.join(STATUSES)}")
    if body.status == "done":
        raise HTTPException(
            400, "An ask is done when the link to what the partner posted is recorded"
        )


async def _check_refs(s: AsyncSession, user: User, body: AskIn) -> None:
    if body.owner_id:
        await _mine(s, User, body.owner_id, user, "person")
    if body.post_id:
        await _mine(s, Post, body.post_id, user, "post")


def _words(ask: Ask) -> str:
    return KINDS.get(ask.kind, "something")


def _move(s: AsyncSession, ask: Ask, status: str, user: User) -> None:
    if status == ask.status:
        return
    if ask.engagements:
        raise HTTPException(409, "This ask has a link to what they posted. Remove the link first.")
    ask.status = status
    if status == "asked" and ask.asked_at is None:
        ask.asked_at = publishing.now()
    name = ask.partner.name
    summary = {
        "to_ask": f"{name} is still to be asked for {_words(ask)}",
        "asked": f"{name} was asked for {_words(ask)}",
        "agreed": f"{name} agreed to {_words(ask)}",
        "declined": f"{name} declined {_words(ask)}",
    }[status]
    publishing.note(s, ask, status, summary, actor=user)


@router.post("/api/asks", dependencies=[Depends(from_this_app)])
async def create_ask(
    body: AskIn, user: User = Depends(person), settings: Settings = Depends(get_settings)
) -> dict:
    """Add something to ask of a partner in a campaign. It starts as `to_ask`,
    with the person adding it doing the asking unless another is named."""
    _check_ask(body)
    if not body.campaign_id or not body.partner_id:
        raise HTTPException(400, "An ask needs a campaign and a partner")
    async with db.session(settings) as s:
        await _mine(s, Campaign, body.campaign_id, user, "campaign")
        partner = await _one(s, body.partner_id, user)
        if partner.archived_at is not None:
            raise HTTPException(400, f"{partner.name} is archived. Restore them first.")
        await _check_refs(s, user, body)
        ask = Ask(
            workspace_id=user.workspace_id,
            campaign_id=body.campaign_id,
            partner_id=partner.id,
            post_id=body.post_id,
            kind=body.kind or "repost",
            note=" ".join((body.note or "").split()),
            status="to_ask",
            owner_id=body.owner_id or user.id,
            due_on=body.due_on,
            created_by=user.id,
            engagements=[],
        )
        ask.partner = partner
        s.add(ask)
        await s.flush()
        publishing.note(s, ask, "created", f"Ask added: {_words(ask)} from {partner.name}", actor=user)
        if body.status and body.status != "to_ask":
            _move(s, ask, body.status, user)
            await s.flush()
        return await _one_ask(s, settings, ask.id)


async def _locked(s: AsyncSession, ask_id: uuid.UUID, user: User) -> Ask:
    ask = await s.get(
        Ask,
        ask_id,
        with_for_update=True,
        options=[
            selectinload(Ask.partner).selectinload(Partner.channels),
            selectinload(Ask.engagements),
        ],
        populate_existing=True,
    )
    if ask is None or ask.workspace_id != user.workspace_id:
        raise HTTPException(404, "No such ask")
    return ask


@router.patch("/api/asks/{ask_id}", dependencies=[Depends(from_this_app)])
async def update_ask(
    ask_id: uuid.UUID,
    body: AskIn,
    user: User = Depends(person),
    settings: Settings = Depends(get_settings),
) -> dict:
    """Move an ask on, or change what it asks, who is asking and by when. Its
    campaign and partner do not change: add another ask instead."""
    sent = body.model_fields_set
    _check_ask(body)
    async with db.session(settings) as s:
        ask = await _locked(s, ask_id, user)
        if (body.campaign_id and body.campaign_id != ask.campaign_id) or (
            body.partner_id and body.partner_id != ask.partner_id
        ):
            raise HTTPException(400, "An ask keeps its campaign and partner. Add another ask.")
        await _check_refs(s, user, body)
        if "kind" in sent and body.kind:
            ask.kind = body.kind
        if "note" in sent:
            ask.note = " ".join((body.note or "").split())
        for field in ("post_id", "owner_id", "due_on"):
            if field in sent:
                setattr(ask, field, getattr(body, field))
        if "status" in sent and body.status:
            _move(s, ask, body.status, user)
        await s.flush()
        return await _one_ask(s, settings, ask.id)


@router.delete("/api/asks/{ask_id}", dependencies=[Depends(from_this_app)])
async def delete_ask(
    ask_id: uuid.UUID, user: User = Depends(person), settings: Settings = Depends(get_settings)
) -> dict:
    """Remove an ask added by mistake. One with a link recorded is kept."""
    async with db.session(settings) as s:
        ask = await _locked(s, ask_id, user)
        if ask.engagements:
            raise HTTPException(409, "This ask has a link to what they posted, so it is kept")
        await s.delete(ask)
    return {"outcome": "removed"}


# --- what the partner posted ------------------------------------------------------


class EngagementIn(BaseModel):
    url: str = Field(min_length=1, max_length=600)


def _placed(url: str, partner: Partner) -> tuple[str, PartnerChannel | None]:
    """Which network a link to a partner's post is on, and which of their
    channels it belongs to when that can be told."""
    host = _host(url)
    if urlsplit(url).scheme != "https" or not host:
        raise HTTPException(400, "Paste the full https link to what they posted")
    platform = next((name for name, hosts in POST_HOSTS.items() if host in hosts), None)
    if platform is None:
        # A network of many servers: the link is on the server of one of their channels.
        on = [c for c in partner.channels if not POST_HOSTS[c.platform] and _host(c.service_url) == host]
        if not on:
            raise HTTPException(
                400,
                f"{host} is not a network this app knows, or a server {partner.name} has a "
                "channel on. If it is their Mastodon or Mobilizon server, add that channel first.",
            )
        return on[0].platform, on[0] if len(on) == 1 else None
    theirs = [c for c in partner.channels if c.platform == platform]
    return platform, theirs[0] if len(theirs) == 1 else None


@router.post("/api/asks/{ask_id}/engagements", dependencies=[Depends(from_this_app)])
async def add_engagement(
    ask_id: uuid.UUID,
    body: EngagementIn,
    user: User = Depends(person),
    settings: Settings = Depends(get_settings),
) -> dict:
    """Record the link to what a partner posted. The first one makes the ask
    done; more can follow when they posted on several networks."""
    url = body.url.strip()
    async with db.session(settings) as s:
        ask = await _locked(s, ask_id, user)
        platform, channel = _placed(url, ask.partner)
        if any(e.url == url for e in ask.engagements):
            raise HTTPException(409, "That link is already recorded")
        ask.engagements.append(
            Engagement(
                workspace_id=ask.workspace_id,
                channel_id=channel.id if channel else None,
                platform=platform,
                url=url,
                recorded_by=user.id,
            )
        )
        if ask.status != "done":
            ask.status, ask.done_at = "done", publishing.now()
        publishing.note(
            s, ask, "posted", f"{ask.partner.name} posted on {platform}: {_words(ask)}", actor=user
        )
        await s.flush()
        return await _one_ask(s, settings, ask.id)


@router.delete("/api/engagements/{engagement_id}", dependencies=[Depends(from_this_app)])
async def remove_engagement(
    engagement_id: uuid.UUID,
    user: User = Depends(person),
    settings: Settings = Depends(get_settings),
) -> dict:
    """Take back a link recorded by mistake. With none left, the ask is agreed again."""
    async with db.session(settings) as s:
        found = await _mine(s, Engagement, engagement_id, user, "link")
        ask = await _locked(s, found.ask_id, user)
        ask.engagements.remove(next(e for e in ask.engagements if e.id == engagement_id))
        if not ask.engagements:
            ask.status, ask.done_at = "agreed", None
        await s.flush()
        return await _one_ask(s, settings, ask.id)
