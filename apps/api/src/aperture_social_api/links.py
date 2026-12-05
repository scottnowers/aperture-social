"""Measured links.

A link is a short address on the install's own domain. Following it sends the
visitor on to its destination and counts the visit. A QR code is the same
address drawn as a picture, so a scan is counted like a click and the
destination can change after the code is printed.

Two halves, as with agents: `public` is the redirect, served alone by the
links service to anyone; `signed_in` is how the team makes and reads links.

What a click keeps: the time, the referring site's hostname, the kind of
device, and a visitor hash made from that day's secret. No cookie is set and
no address is stored. The day's secret is deleted after two days and single
clicks after thirty, leaving daily totals.
"""

import hashlib
import re
import secrets
import uuid
from datetime import UTC, date, datetime, timedelta
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, PlainTextResponse, RedirectResponse, Response
from pydantic import BaseModel, Field
from sqlalchemy import delete, func, select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import selectinload

from . import db, publishing, qr
from .api import MANUAL_HOSTS, from_this_app, person
from .config import Settings, get_settings
from .models import Ask, Campaign, Click, Link, LinkDay, LinkSalt, Post, PostTarget, User, Workspace
from .platforms import ADAPTERS

KEEP_CLICKS = timedelta(days=30)
# Letters and digits that cannot be mistaken for each other when read off a poster.
ALPHABET = "abcdefghjkmnpqrstuvwxyz23456789"
SLUG = re.compile(r"[a-z0-9][a-z0-9-]{1,62}")
RESERVED = {"health", "robots.txt", "favicon.ico", "api", "admin", "index.html"}
CHANNELS = (*ADAPTERS, "print", "email", "other")
ROBOT = re.compile(
    r"bot|crawl|spider|preview|facebookexternalhit|slack|discord|whatsapp|telegram|"
    r"bsky|cardyb|mastodon|embedly|curl|wget|python|httpx|go-http|okhttp|headless|"
    r"lighthouse|inspectiontool|scanner|monitor",
    re.I,
)

NOT_IN_USE = HTMLResponse(
    "<!doctype html><meta charset=utf-8><meta name=robots content=noindex>"
    "<title>Not in use</title><p style='font:16px system-ui;margin:3em'>This link is not in use.",
    status_code=404,
)


def short_url(settings: Settings, slug: str) -> str:
    return f"{settings.links_url}/{slug}"


def new_slug() -> str:
    return "".join(secrets.choice(ALPHABET) for _ in range(6))


def tracked(link: Link) -> str:
    """The destination, with what the visitor's own analytics need to say where
    they came from. Parameters the destination already carries are left alone."""
    parts = urlsplit(link.destination)
    have = dict(parse_qsl(parts.query, keep_blank_values=True))
    add = {}
    if link.channel:
        add["utm_source"] = link.channel
        if MANUAL_HOSTS.get(link.channel, ()) is None:
            add["utm_medium"] = "offline"  # in person: a flyer, a poster
        else:
            add["utm_medium"] = (
                "social" if link.channel in ADAPTERS or link.channel in MANUAL_HOSTS else link.channel
            )
    if link.ask is not None:
        # Made for a partner: a visit is theirs, whichever network it came through.
        add["utm_source"], add["utm_medium"] = link.ask.partner.slug, "partner"
    if link.campaign is not None:
        add["utm_campaign"] = link.campaign.slug
    query = [*parse_qsl(parts.query, keep_blank_values=True), *((k, v) for k, v in add.items() if k not in have)]
    return urlunsplit(parts._replace(query=urlencode(query)))


def device_of(agent: str) -> str:
    if re.search(r"ipad|tablet", agent, re.I):
        return "tablet"
    return "phone" if re.search(r"mobi|iphone|android", agent, re.I) else "desktop"


async def _salt(s, day: date) -> str:
    """Today's secret, made the first time it is needed."""
    await s.execute(
        insert(LinkSalt).values(day=day, salt=secrets.token_hex(32)).on_conflict_do_nothing()
    )
    return await s.scalar(select(LinkSalt.salt).where(LinkSalt.day == day))


# --- the public half: the redirect ------------------------------------------------

public = APIRouter()


@public.get("/robots.txt", include_in_schema=False)
async def robots() -> PlainTextResponse:
    return PlainTextResponse("User-agent: *\nDisallow: /\n")


@public.api_route("/{slug}", methods=["GET", "HEAD"], include_in_schema=False)
async def follow(slug: str, request: Request, settings: Settings = Depends(get_settings)) -> Response:
    slug = slug.lower()
    if not SLUG.fullmatch(slug) or slug in RESERVED:
        return NOT_IN_USE
    agent = request.headers.get("user-agent", "")
    async with db.session(settings) as s:
        link = await s.scalar(
            select(Link)
            .where(Link.slug == slug)
            .options(selectinload(Link.campaign), selectinload(Link.ask).selectinload(Ask.partner))
        )
        if link is None or link.archived_at is not None:
            return NOT_IN_USE
        at = publishing.now()
        # The first address in the list is the visitor's, as Google's front end saw it.
        address = request.headers.get("x-forwarded-for", "").split(",")[0].strip()
        salt = await _salt(s, at.date())
        s.add(
            Click(
                link_id=link.id,
                at=at,
                referrer_host=(urlsplit(request.headers.get("referer", "")).hostname or "")[:255],
                device=device_of(agent),
                robot=request.method == "HEAD" or not agent or bool(ROBOT.search(agent)),
                visitor=hashlib.sha256(f"{salt}|{address}|{agent}".encode()).hexdigest(),
            )
        )
        return RedirectResponse(
            tracked(link),
            status_code=302,
            # Never cached, so every visit comes back here to be counted.
            headers={"Cache-Control": "no-store", "X-Robots-Tag": "noindex"},
        )


async def tidy(settings: Settings) -> None:
    """Fold clicks older than thirty days into daily totals, and forget old secrets."""
    cutoff = (publishing.now() - KEEP_CLICKS).date()
    async with db.session(settings) as s:
        await s.execute(
            text(
                "insert into link_days (link_id, day, clicks, visitors) "
                "select link_id, (at at time zone 'UTC')::date, count(*), count(distinct visitor) "
                "from clicks where not robot and (at at time zone 'UTC')::date < :cutoff "
                "group by 1, 2 "
                "on conflict (link_id, day) do update set "
                "clicks = link_days.clicks + excluded.clicks, "
                "visitors = link_days.visitors + excluded.visitors"
            ),
            {"cutoff": cutoff},
        )
        await s.execute(
            text("delete from clicks where (at at time zone 'UTC')::date < :cutoff"), {"cutoff": cutoff}
        )
        await s.execute(
            delete(LinkSalt).where(LinkSalt.day < publishing.now().date() - timedelta(days=1))
        )


# --- the signed-in half ------------------------------------------------------------

signed_in = APIRouter()
_OPTIONS = (selectinload(Link.campaign),)


async def _counts(s, link_ids: list[uuid.UUID]) -> dict[uuid.UUID, dict]:
    """Per link: all clicks and visitors, and the clicks of the last seven days."""
    out = {i: {"clicks": 0, "visitors": 0, "last_7_days": 0} for i in link_ids}
    if not link_ids:
        return out
    week_ago = publishing.now() - timedelta(days=7)
    recent = await s.execute(
        select(
            Click.link_id,
            func.count(),
            # Visitors are counted per day: the hash changes at midnight.
            func.count(func.distinct(func.concat(func.date(Click.at), Click.visitor))),
            func.count().filter(Click.at >= week_ago),
        )
        .where(Click.link_id.in_(link_ids), Click.robot.is_(False))
        .group_by(Click.link_id)
    )
    for link_id, clicks, visitors, week in recent:
        out[link_id] = {"clicks": clicks, "visitors": visitors, "last_7_days": week}
    older = await s.execute(
        select(LinkDay.link_id, func.sum(LinkDay.clicks), func.sum(LinkDay.visitors))
        .where(LinkDay.link_id.in_(link_ids))
        .group_by(LinkDay.link_id)
    )
    for link_id, clicks, visitors in older:
        out[link_id]["clicks"] += clicks
        out[link_id]["visitors"] += visitors
    return out


def _link(settings: Settings, link: Link, counts: dict) -> dict:
    return {
        "id": str(link.id),
        "slug": link.slug,
        "url": short_url(settings, link.slug),
        "destination": link.destination,
        "label": link.label,
        "channel": link.channel,
        "post_id": str(link.post_id) if link.post_id else None,
        "ask_id": str(link.ask_id) if link.ask_id else None,
        "campaign": (
            {"id": str(link.campaign.id), "name": link.campaign.name, "color": link.campaign.color}
            if link.campaign
            else None
        ),
        "archived": link.archived_at is not None,
        "created_at": link.created_at.isoformat(),
        **counts,
    }


def _need_links(settings: Settings) -> None:
    if not settings.links_url:
        raise HTTPException(404, "This install has no hostname for short links yet")


def _destination(value: str) -> str:
    value = value.strip()
    parts = urlsplit(value)
    if parts.scheme != "https" or not parts.hostname or "." not in parts.hostname:
        raise HTTPException(400, "The destination must be a full https address")
    return value


class LinkIn(BaseModel):
    destination: str | None = Field(default=None, max_length=2000)
    label: str | None = Field(default=None, max_length=200)
    campaign_id: uuid.UUID | None = None
    channel: str | None = None
    # The post it is for: the QR code on that post's flyer, say.
    post_id: uuid.UUID | None = None
    # The ask of a partner it is for: visits then count as that partner's.
    ask_id: uuid.UUID | None = None
    # A name to use in the address, for a link people will read. Left out: six characters.
    slug: str | None = Field(default=None, max_length=64)
    archived: bool | None = None


async def _checked(s, user: User, body: LinkIn) -> tuple[Post | None, Ask | None]:
    """Refuse what does not exist. Returns the post and the partner ask the
    link is for, where one is named."""
    if body.channel and body.channel not in CHANNELS:
        raise HTTPException(400, f"A link's channel is one of: {', '.join(CHANNELS)}")
    post = None
    if body.post_id:
        post = await s.get(
            Post, body.post_id, options=[selectinload(Post.targets).selectinload(PostTarget.account)]
        )
        if post is None or post.workspace_id != user.workspace_id:
            raise HTTPException(400, "That post no longer exists")
    if body.campaign_id:
        campaign = await s.get(Campaign, body.campaign_id)
        if campaign is None or campaign.workspace_id != user.workspace_id:
            raise HTTPException(400, "That campaign no longer exists")
    ask = None
    if body.ask_id:
        ask = await s.get(Ask, body.ask_id, options=[selectinload(Ask.partner)])
        if ask is None or ask.workspace_id != user.workspace_id:
            raise HTTPException(400, "That ask no longer exists")
    return post, ask


@signed_in.get("/api/links")
async def list_links(
    campaign_id: uuid.UUID | None = None,
    archived: bool = False,
    post_id: uuid.UUID | None = None,
    ask_id: uuid.UUID | None = None,
    user: User = Depends(person),
    settings: Settings = Depends(get_settings),
) -> list[dict]:
    query = select(Link).where(Link.workspace_id == user.workspace_id)
    if post_id:
        query = query.where(Link.post_id == post_id)
    if ask_id:
        query = query.where(Link.ask_id == ask_id)
    if campaign_id:
        query = query.where(Link.campaign_id == campaign_id)
    if not archived:
        query = query.where(Link.archived_at.is_(None))
    async with db.session(settings) as s:
        rows = (await s.scalars(query.order_by(Link.created_at.desc()).limit(500).options(*_OPTIONS))).all()
        counts = await _counts(s, [r.id for r in rows])
        return [_link(settings, r, counts[r.id]) for r in rows]


@signed_in.post("/api/links", dependencies=[Depends(from_this_app)])
async def create_link(
    body: LinkIn, user: User = Depends(person), settings: Settings = Depends(get_settings)
) -> dict:
    _need_links(settings)
    destination = _destination(body.destination or "")
    named = (body.slug or "").strip().lower()
    if named and (not SLUG.fullmatch(named) or named in RESERVED):
        raise HTTPException(
            400, "A link's name is 2 to 63 lower-case letters, digits and hyphens, starting with a letter or digit"
        )
    for _ in range(5):
        try:
            async with db.session(settings) as s:
                post, ask = await _checked(s, user, body)
                # A link made for a post takes that post's campaign, and is
                # in-person if the post is: what a flyer's QR code needs.
                campaign_id, channel = body.campaign_id, body.channel or ""
                if post is not None:
                    campaign_id = campaign_id or post.campaign_id
                    in_person = [
                        t.account.platform
                        for t in post.targets
                        if MANUAL_HOSTS.get(t.account.platform, ()) is None
                    ]
                    channel = channel or (in_person[0] if in_person else "")
                label = " ".join((body.label or "").split())
                if ask is not None:
                    # A link made for a partner belongs to the campaign they were asked in.
                    campaign_id, label = ask.campaign_id, label or ask.partner.name
                link = Link(
                    workspace_id=user.workspace_id,
                    slug=named or new_slug(),
                    destination=destination,
                    label=label,
                    campaign_id=campaign_id,
                    channel=channel,
                    post_id=post.id if post is not None else None,
                    ask_id=ask.id if ask is not None else None,
                    created_by=user.id,
                )
                s.add(link)
                await s.flush()
                if campaign_id:
                    campaign = await s.get(Campaign, campaign_id)
                    publishing.note(
                        s, campaign, "link", f"Link “{link.label or link.slug}” created", actor=user
                    )
                await s.refresh(link, ["campaign"])
                return _link(settings, link, {"clicks": 0, "visitors": 0, "last_7_days": 0})
        except IntegrityError:
            if named:
                raise HTTPException(
                    409, f"“{named}” is already in use, or was. A link's name is never reused."
                ) from None
    raise HTTPException(503, "Could not find a free address. Try again.")


async def _mine(s, link_id: uuid.UUID, user: User) -> Link:
    link = await s.get(Link, link_id, options=_OPTIONS)
    if link is None or link.workspace_id != user.workspace_id:
        raise HTTPException(404, "No such link")
    return link


@signed_in.get("/api/links/{link_id}")
async def show_link(
    link_id: uuid.UUID, user: User = Depends(person), settings: Settings = Depends(get_settings)
) -> dict:
    """One link, with its last thirty days day by day and where its visitors came from."""
    async with db.session(settings) as s:
        link = await _mine(s, link_id, user)
        counts = await _counts(s, [link.id])
        seen = Click.link_id == link.id, Click.robot.is_(False)
        days = await s.execute(
            select(func.date(Click.at), func.count(), func.count(func.distinct(Click.visitor)))
            .where(*seen)
            .group_by(func.date(Click.at))
            .order_by(func.date(Click.at))
        )
        referrers = await s.execute(
            select(Click.referrer_host, func.count())
            .where(*seen)
            .group_by(Click.referrer_host)
            .order_by(func.count().desc())
            .limit(10)
        )
        devices = await s.execute(select(Click.device, func.count()).where(*seen).group_by(Click.device))
        return {
            **_link(settings, link, counts[link.id]),
            "days": [{"day": d.isoformat(), "clicks": c, "visitors": v} for d, c, v in days],
            "referrers": [{"host": h or "direct, or not given", "clicks": c} for h, c in referrers],
            "devices": {d or "unknown": c for d, c in devices},
        }


@signed_in.patch("/api/links/{link_id}", dependencies=[Depends(from_this_app)])
async def update_link(
    link_id: uuid.UUID,
    body: LinkIn,
    user: User = Depends(person),
    settings: Settings = Depends(get_settings),
) -> dict:
    """Change where a link goes, what it is called, or stop it working. Its
    address never changes: it may already be in print."""
    sent = body.model_fields_set
    if "slug" in sent:
        raise HTTPException(400, "A link's address cannot change. Make a new link.")
    async with db.session(settings) as s:
        link = await _mine(s, link_id, user)
        await _checked(s, user, body)
        if "destination" in sent:
            link.destination = _destination(body.destination or "")
        if "label" in sent:
            link.label = " ".join((body.label or "").split())
        if "channel" in sent:
            link.channel = body.channel or ""
        if "campaign_id" in sent:
            link.campaign_id = body.campaign_id
        if "post_id" in sent:
            link.post_id = body.post_id
        if "ask_id" in sent:
            link.ask_id = body.ask_id
        if body.archived is not None:
            link.archived_at = (link.archived_at or publishing.now()) if body.archived else None
        await s.flush()
        await s.refresh(link, ["campaign"])
        counts = await _counts(s, [link.id])
        return _link(settings, link, counts[link.id])


# --- QR codes -----------------------------------------------------------------
# One mark for the whole team, drawn in the middle of every code. People set it;
# a code already printed is not changed by it, only what is drawn from then on.

# The code is a file a browser may open on its own: nothing in it may run or load.
_QR_HEADERS = {
    "Cache-Control": "private, no-cache",
    "X-Content-Type-Options": "nosniff",
    "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; sandbox",
}


def _mark(workspace: Workspace) -> dict:
    return {
        "svg": workspace.qr_mark or None,
        "size": workspace.qr_mark_size,
        "pad": workspace.qr_mark_pad,
        "sizes": {"smallest": qr.SIZES[0], "largest": qr.SIZES[1]},
    }


def _draw(text: str, workspace: Workspace, kind: str, plain: bool) -> Response:
    # A picture of the mark needs a drawing library the app does not carry, so
    # with a mark the PNG is made from the SVG by the page, and this one is plain.
    if kind == "svg" and workspace.qr_mark and not plain:
        drawn = qr.marked(text, workspace.qr_mark, workspace.qr_mark_size, workspace.qr_mark_pad)
    else:
        drawn = qr.plain(text, kind)
    return Response(
        drawn, media_type="image/svg+xml" if kind == "svg" else "image/png", headers=_QR_HEADERS
    )


@signed_in.get("/api/qr-mark")
async def get_qr_mark(user: User = Depends(person), settings: Settings = Depends(get_settings)) -> dict:
    async with db.session(settings) as s:
        return _mark(await s.get(Workspace, user.workspace_id))


class QrMarkIn(BaseModel):
    # Left out: the mark already saved is kept, and only its size or edge changes.
    svg: str | None = Field(default=None, max_length=qr.MAX_MARK * 2)
    size: float = Field(default=qr.DEFAULT_SIZE, ge=qr.SIZES[0], le=qr.SIZES[1])
    pad: str = Field(default="round", pattern="^(round|square)$")


@signed_in.put("/api/qr-mark", dependencies=[Depends(from_this_app)])
async def set_qr_mark(
    body: QrMarkIn, user: User = Depends(person), settings: Settings = Depends(get_settings)
) -> dict:
    """The team's mark for the middle of its QR codes: an SVG of plain shapes."""
    async with db.session(settings) as s:
        workspace = await s.get(Workspace, user.workspace_id, with_for_update=True)
        if body.svg is not None:
            try:
                workspace.qr_mark = qr.clean_mark(body.svg)
            except qr.BadMark as exc:
                raise HTTPException(400, str(exc)) from exc
        elif not workspace.qr_mark:
            raise HTTPException(400, "Give the mark as an SVG file")
        workspace.qr_mark_size, workspace.qr_mark_pad = body.size, body.pad
        return _mark(workspace)


@signed_in.delete("/api/qr-mark", dependencies=[Depends(from_this_app)])
async def remove_qr_mark(user: User = Depends(person), settings: Settings = Depends(get_settings)) -> dict:
    async with db.session(settings) as s:
        workspace = await s.get(Workspace, user.workspace_id, with_for_update=True)
        workspace.qr_mark = ""
        return _mark(workspace)


@signed_in.get("/api/qr-mark/preview")
async def preview_qr_mark(
    user: User = Depends(person), settings: Settings = Depends(get_settings)
) -> Response:
    """What the team's codes look like now, on an address that leads nowhere."""
    _need_links(settings)
    async with db.session(settings) as s:
        workspace = await s.get(Workspace, user.workspace_id)
    return _draw(short_url(settings, "example"), workspace, "svg", plain=False)


@signed_in.get("/api/links/{link_id}/qr")
async def qr_code(
    link_id: uuid.UUID,
    format: str = "svg",
    plain: bool = False,
    user: User = Depends(person),
    settings: Settings = Depends(get_settings),
) -> Response:
    """The link as a QR code: SVG for print, PNG for screens. The SVG carries
    the team's mark in the middle if one is set; `plain` leaves it out."""
    _need_links(settings)
    if format not in ("svg", "png"):
        raise HTTPException(400, "A QR code comes as svg or png")
    async with db.session(settings) as s:
        link = await _mine(s, link_id, user)
        workspace = await s.get(Workspace, user.workspace_id)
    return _draw(short_url(settings, link.slug), workspace, format, plain)
