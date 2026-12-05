"""The API people use, behind IAP: connect accounts, schedule posts, see results."""

import re
import secrets
import uuid
from datetime import UTC, datetime, timedelta
from urllib.parse import quote, urlsplit

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from fastapi.responses import RedirectResponse, Response
from pydantic import BaseModel, Field
from sqlalchemy import delete, select, text, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import selectinload

from . import __version__, appsecrets, crypto, db, media, publishing
from .auth import User as SignedIn
from .auth import current_user
from .config import Settings, get_settings
from .models import (
    DEFAULT_WORKSPACE,
    Account,
    Campaign,
    Comment,
    MastodonApp,
    Media,
    OAuthState,
    Post,
    PostTarget,
    User,
)
from . import platforms
from .platforms import ADAPTERS, bluesky, enabled_networks, mastodon, meta, net, x
from .platforms.base import AmbiguousError, Identity, PublishError

router = APIRouter()
STATE_LIFETIME = timedelta(minutes=10)


async def person(
    signed_in: SignedIn = Depends(current_user), settings: Settings = Depends(get_settings)
) -> User:
    """The person behind this sign-in. A sign-in is recorded the first time it
    is seen. One that has been linked to another person's profile acts as that
    person; `via` then carries the sign-in used, for the activity log."""
    async with db.session(settings) as s:
        row = await s.scalar(
            insert(User)
            .values(workspace_id=DEFAULT_WORKSPACE, email=signed_in.email)
            .on_conflict_do_update(
                index_elements=["workspace_id", "email"], set_={"last_seen_at": publishing.now()}
            )
            .returning(User)
        )
        who = await s.get(User, row.person_id) if row.person_id else row
        who.via = row.email if row.person_id else None
        return who


def from_this_app(x_requested_with: str = Header(default="")) -> None:
    """Changes must come from our own pages. A browser will not let another
    site add this header to a request made with the person's sign-in."""
    if x_requested_with != "aperture-social":
        raise HTTPException(403, "Requests that change things must come from the app")


def _may_schedule(user: User) -> None:
    """Sending is a person's decision. An agent acting for them may only do it
    when they have said so for that connection."""
    agent = getattr(user, "agent", None)
    if agent is not None and not agent.may_schedule:
        raise HTTPException(
            403,
            "This agent connection may not schedule posts or change scheduled ones. "
            "A person schedules from Publish, or switches on “may schedule” for the "
            "connection on the Claude connections page.",
        )


def _require(platform: str, settings: Settings) -> None:
    if platform not in settings.enabled_platforms:
        raise HTTPException(404, f"{platform} is not enabled on this install")


# --- status -------------------------------------------------------------------


def network_rules(settings: Settings) -> dict[str, dict]:
    """What each network this install can post to accepts."""
    return {
        n: {
            "max_length": ADAPTERS[n].max_length,
            "needs_image": ADAPTERS[n].needs_image,
            "image_types": list(ADAPTERS[n].image_types),
            "max_image_bytes": ADAPTERS[n].max_image_bytes,
            # No connection exists: every account on it is posted to by hand.
            **({"by_hand_only": True} if n in platforms.BY_HAND_ONLY else {}),
            # Nothing goes online: a post is recorded as done, with no link.
            **({"no_link": True} if n in MANUAL_HOSTS and MANUAL_HOSTS[n] is None else {}),
            **(
                {"price": {"post": x.PRICE_POST, "post_with_link": x.PRICE_POST_WITH_LINK}}
                if n == "x"
                else {}
            ),
        }
        for n in dict.fromkeys((*enabled_networks(settings.enabled_platforms), *MANUAL_HOSTS))
    }


@router.get("/api/status")
async def status(
    signed_in: SignedIn = Depends(current_user), settings: Settings = Depends(get_settings)
) -> dict:
    try:
        database = {"state": "CONFIRMED", **await db.check(settings)}
    except Exception as exc:  # noqa: BLE001 - reported, not swallowed
        database = {"state": "FAILED", "error": f"{type(exc).__name__}: {exc}"}
    return {
        "version": __version__,
        "build": {"commit": settings.build_commit, "built_at": settings.build_time},
        "user": signed_in.email,  # the sign-in; /api/people says whose it is
        "platforms": list(settings.enabled_platforms),
        # Networks an account can be added to without the app holding its
        # credentials: its person posts there by hand.
        "manual_platforms": list(MANUAL_HOSTS),
        # The address other Claude clients connect to. Empty: not offered here.
        "agents_url": f"{settings.agents_url}/mcp" if settings.agents_url else "",
        # The hostname short links live on. Empty: not offered here.
        "links_url": settings.links_url,
        # What each network accepts, so the composer can say so before sending.
        "networks": network_rules(settings),
        "database": database,
    }


# --- people -------------------------------------------------------------------
# Everyone who can sign in is a full member: there are no roles.


def _person(u: User, me: uuid.UUID | None = None) -> dict:
    return {
        "id": str(u.id),
        "email": u.email,
        "name": u.display_name or u.email.split("@")[0],
        "display_name": u.display_name,
        "last_seen_at": u.last_seen_at.isoformat(),
        # The organisation's own identity, which the official channels belong to.
        "official": u.official,
        **({"me": u.id == me} if me else {}),
    }


@router.get("/api/people")
async def list_people(
    user: User = Depends(person), settings: Settings = Depends(get_settings)
) -> list[dict]:
    """The people on the team. Each lists the sign-ins that belong to them:
    their own, then any linked to their profile."""
    async with db.session(settings) as s:
        rows = (
            await s.scalars(
                select(User).where(User.workspace_id == user.workspace_id).order_by(User.email)
            )
        ).all()
    linked: dict[uuid.UUID, list[User]] = {}
    for u in rows:
        if u.person_id:
            linked.setdefault(u.person_id, []).append(u)

    def sign_in(u: User) -> dict:
        return {"id": str(u.id), "email": u.email, "last_seen_at": u.last_seen_at.isoformat()}

    return [
        {
            **_person(u, user.id),
            "sign_ins": [sign_in(x) for x in (u, *linked.get(u.id, []))],
            **({"signed_in_as": user.via} if u.id == user.id and user.via else {}),
        }
        for u in rows
        if not u.person_id
    ]


class Official(BaseModel):
    official: bool


@router.patch("/api/people/{user_id}/official", dependencies=[Depends(from_this_app)])
async def set_official(
    user_id: uuid.UUID,
    body: Official,
    user: User = Depends(person),
    settings: Settings = Depends(get_settings),
) -> dict:
    """Say that this identity is the organisation itself (its shared sign-in),
    or undo that. There is one at most. The official channels belong to it, so
    any account marked as its own becomes an official channel."""
    async with db.session(settings) as s:
        row = await s.get(User, user_id, with_for_update=True)
        if row is None or row.workspace_id != user.workspace_id:
            raise HTTPException(404, "No such person")
        if row.person_id:
            raise HTTPException(400, f"{row.email} is one person's sign-in. Unlink it first.")
        if body.official:
            await s.execute(
                update(User)
                .where(User.workspace_id == row.workspace_id, User.official, User.id != row.id)
                .values(official=False)
            )
            await s.execute(update(Account).where(Account.owner_id == row.id).values(owner_id=None))
        row.official = body.official
        return _person(row, user.id)


class Link(BaseModel):
    person_id: uuid.UUID | None  # None: this sign-in is its own person again


# Every column that names a user. Linking moves these to the person, so their
# posts, tasks and accounts are in one place whichever sign-in made them.
_USER_COLUMNS = (
    ("posts", "author_id"),
    ("posts", "assignee_id"),
    ("media", "created_by"),
    ("accounts", "created_by"),
    ("accounts", "owner_id"),
    ("oauth_states", "user_id"),
    ("campaigns", "owner_id"),
    ("campaigns", "created_by"),
    ("plan_items", "assignee_id"),
    ("plan_items", "created_by"),
    ("plan_items", "completed_by"),
    ("comments", "author_id"),
    ("agent_connections", "user_id"),
    ("links", "created_by"),
)


@router.patch("/api/people/{user_id}/link", dependencies=[Depends(from_this_app)])
async def link_sign_in(
    user_id: uuid.UUID,
    body: Link,
    user: User = Depends(person),
    settings: Settings = Depends(get_settings),
) -> dict:
    """Say that a sign-in belongs to a person who already has a profile (for
    example a shared mailbox someone also signs in with), or undo that.

    Linking moves everything the sign-in did to the person. Unlinking makes it
    a separate person again from then on; what was moved stays moved."""
    async with db.session(settings) as s:
        row = await s.get(User, user_id, with_for_update=True)
        if row is None or row.workspace_id != user.workspace_id:
            raise HTTPException(404, "No such sign-in")
        if body.person_id is None:
            row.person_id = None
            return {"linked": None}
        target = await s.get(User, body.person_id)
        if target is None or target.workspace_id != user.workspace_id:
            raise HTTPException(404, "No such person")
        if target.id == row.id:
            raise HTTPException(400, "A sign-in cannot be linked to itself")
        if row.official:
            raise HTTPException(
                400, f"{row.email} is the official identity, not one person's sign-in"
            )
        if target.person_id:
            raise HTTPException(400, f"{target.email} is itself a linked sign-in. Link to its person.")
        if await s.scalar(select(User.id).where(User.person_id == row.id).limit(1)):
            raise HTTPException(400, f"Other sign-ins are linked to {row.email}. Unlink them first.")
        row.person_id = target.id
        moved = {"old": row.id, "new": target.id}
        for table, column in _USER_COLUMNS:  # names from the constant above, never from a request
            await s.execute(text(f"update {table} set {column} = :new where {column} = :old"), moved)
        # The log keeps which sign-in it was.
        await s.execute(
            text(
                "update activity set actor_id = :new, via = coalesce(via, :email) "
                "where actor_id = :old"
            ),
            {**moved, "email": row.email},
        )
        mentioned = await s.scalars(
            select(Comment).where(Comment.mentions.contains([str(row.id)])).with_for_update()
        )
        for comment in mentioned:
            comment.mentions = list(
                dict.fromkeys(str(target.id) if m == str(row.id) else m for m in comment.mentions)
            )
        return {"linked": str(target.id)}


class Me(BaseModel):
    display_name: str = Field(max_length=120)


@router.patch("/api/me", dependencies=[Depends(from_this_app)])
async def update_me(
    body: Me, user: User = Depends(person), settings: Settings = Depends(get_settings)
) -> dict:
    async with db.session(settings) as s:
        row = await s.get(User, user.id)
        row.display_name = " ".join(body.display_name.split())
        await s.flush()
        return _person(row, user.id)


# --- accounts -----------------------------------------------------------------


def _account(a: Account) -> dict:
    return {
        "id": str(a.id),
        "platform": a.platform,
        "handle": a.handle,
        "display_name": a.display_name,
        "service_url": a.service_url,
        "status": a.status,
        # Posted to by hand: the app holds no credentials for it.
        "manual": a.manual,
        # Null: an official channel. Otherwise the person whose own account it is.
        "owner_id": str(a.owner_id) if a.owner_id else None,
    }


async def _must_own(s, user: User, account: Account, doing: str) -> None:
    """A personal account is its owner's to act on."""
    if account.owner_id and account.owner_id != user.id:
        owner = await s.get(User, account.owner_id)
        name = owner.display_name or owner.email.split("@")[0]
        raise HTTPException(403, f"{account.handle} is {name}'s own account. Only they can {doing}.")


class Ownership(BaseModel):
    owner_id: uuid.UUID | None  # None: an official channel


@router.patch("/api/accounts/{account_id}", dependencies=[Depends(from_this_app)])
async def set_account_owner(
    account_id: uuid.UUID,
    body: Ownership,
    user: User = Depends(person),
    settings: Settings = Depends(get_settings),
) -> dict:
    """Mark an account as official or as one person's own. Anyone can say an
    official account is a person's; only its owner can change a personal one."""
    async with db.session(settings) as s:
        account = await s.get(Account, account_id, with_for_update=True)
        if account is None or account.workspace_id != user.workspace_id:
            raise HTTPException(404, "No such account")
        await _must_own(s, user, account, "change who it belongs to")
        if body.owner_id:
            owner = await s.get(User, body.owner_id)
            if owner is None or owner.workspace_id != user.workspace_id or owner.person_id:
                raise HTTPException(400, "Choose a person on the team")
            if owner.official:
                raise HTTPException(
                    400, "That is the official identity. Make the account an official channel."
                )
        account.owner_id = body.owner_id
        return _account(account)


@router.get("/api/accounts")
async def list_accounts(
    user: User = Depends(person), settings: Settings = Depends(get_settings)
) -> list[dict]:
    async with db.session(settings) as s:
        rows = await s.scalars(
            select(Account)
            .where(Account.workspace_id == user.workspace_id)
            .order_by(Account.platform, Account.handle)
        )
        return [_account(a) for a in rows]


async def _save_account(
    settings: Settings, user: User, platform: str, identity: Identity, credentials: dict
) -> Account:
    """Insert, or refresh the credentials of an account connected before."""
    draft = Account(
        workspace_id=user.workspace_id, platform=platform, remote_id=identity.remote_id
    )
    sealed = await crypto.seal(settings, credentials, publishing.account_context_key(draft))
    values = {
        "workspace_id": user.workspace_id,
        "platform": platform,
        "service_url": identity.service_url,
        "remote_id": identity.remote_id,
        "handle": identity.handle,
        "display_name": identity.display_name,
        "credentials_enc": sealed,
        "status": "active",
        "created_by": user.id,
    }
    refreshed = {k: values[k] for k in ("handle", "display_name", "credentials_enc", "status")}
    async with db.session(settings) as s:
        return await s.scalar(
            insert(Account)
            .values(**values)
            .on_conflict_do_update(
                index_elements=["workspace_id", "platform", "service_url", "remote_id"],
                set_={**refreshed, "updated_at": publishing.now()},
            )
            .returning(Account)
        )


async def _new_state(settings: Settings, user: User, platform: str, payload: dict) -> str:
    """Remember that this person started a sign-in round trip."""
    state = secrets.token_urlsafe(32)
    async with db.session(settings) as s:
        await s.execute(
            delete(OAuthState).where(OAuthState.created_at < publishing.now() - STATE_LIFETIME)
        )
        s.add(
            OAuthState(
                state=state,
                workspace_id=user.workspace_id,
                user_id=user.id,
                platform=platform,
                payload=payload,
            )
        )
    return state


async def _take_state(
    settings: Settings, user: User, platform: str, state: str
) -> OAuthState | None:
    """Use up the state a callback presents. None unless this person started
    this sign-in, for this network, recently."""
    async with db.session(settings) as s:
        pending = await s.get(OAuthState, state) if state else None
        if pending is not None:
            await s.delete(pending)
    if (
        pending is None
        or pending.user_id != user.id
        or pending.platform != platform
        or pending.created_at < publishing.now() - STATE_LIFETIME
    ):
        return None
    return pending


def _back(message: str) -> RedirectResponse:
    return RedirectResponse(f"/accounts?notice={quote(message)}", status_code=303)


class MastodonStart(BaseModel):
    instance: str = Field(min_length=3, max_length=255)


@router.post("/api/accounts/mastodon/start", dependencies=[Depends(from_this_app)])
async def mastodon_start(
    body: MastodonStart, user: User = Depends(person), settings: Settings = Depends(get_settings)
) -> dict:
    """Begin connecting a Mastodon account: returns where to send the browser."""
    _require("mastodon", settings)
    try:
        instance = await net.require_public(body.instance)
    except net.UnsafeUrl as exc:
        raise HTTPException(400, str(exc)) from exc

    async with db.session(settings) as s:
        app = await s.scalar(
            select(MastodonApp).where(
                MastodonApp.workspace_id == user.workspace_id, MastodonApp.instance_url == instance
            )
        )
    if app is None:
        try:
            async with net.client() as http:
                client_id, client_secret = await mastodon.register_app(
                    http, instance, settings.platform_app_name, settings.public_url
                )
        except (PublishError, OSError, ValueError, KeyError) as exc:
            raise HTTPException(502, f"Could not register with {instance}: {exc}") from exc
        sealed = await crypto.seal(settings, client_secret, f"mastodon-app:{instance}")
        async with db.session(settings) as s:
            app = MastodonApp(
                workspace_id=user.workspace_id,
                instance_url=instance,
                client_id=client_id,
                client_secret_enc=sealed,
            )
            s.add(app)

    state = await _new_state(settings, user, "mastodon", {"instance": instance})
    return {
        "authorize_url": mastodon.authorize_url(instance, app.client_id, settings.public_url, state)
    }


@router.get("/connect/mastodon/callback")
async def mastodon_callback(
    state: str = "",
    code: str = "",
    error: str = "",
    user: User = Depends(person),
    settings: Settings = Depends(get_settings),
) -> RedirectResponse:
    """Where Mastodon sends the browser back. The state proves we started it."""

    back = _back
    pending = await _take_state(settings, user, "mastodon", state)
    if pending is None:
        return back("That sign-in link has expired. Start the connection again.")
    if error or not code:
        return back("Mastodon did not grant access.")

    instance = pending.payload["instance"]
    async with db.session(settings) as s:
        app = await s.scalar(
            select(MastodonApp).where(
                MastodonApp.workspace_id == user.workspace_id, MastodonApp.instance_url == instance
            )
        )
    try:
        client_secret = await crypto.unseal(
            settings, app.client_secret_enc, f"mastodon-app:{instance}"
        )
        async with net.client() as http:
            token = await mastodon.exchange_code(
                http, instance, app.client_id, client_secret, settings.public_url, code
            )
            identity = await mastodon.identify(http, instance, token)
    except (PublishError, OSError, ValueError, KeyError) as exc:
        return back(f"Could not finish connecting: {exc}")

    await _save_account(settings, user, "mastodon", identity, {"access_token": token})
    return back(f"Connected {identity.handle}.")


async def _x_app(settings: Settings) -> tuple[str, str]:
    """The installer's X developer app: (client id, client secret)."""
    try:
        return (
            await appsecrets.read(settings, "x-client-id"),
            await appsecrets.read(settings, "x-client-secret"),
        )
    except appsecrets.MissingSecret as exc:
        raise HTTPException(
            400,
            f"The X app is not set up yet: the secret {exc} has no value. "
            "An operator adds it in Secret Manager.",
        ) from exc


@router.post("/api/accounts/x/start", dependencies=[Depends(from_this_app)])
async def x_start(user: User = Depends(person), settings: Settings = Depends(get_settings)) -> dict:
    """Begin connecting an X account: returns where to send the browser."""
    _require("x", settings)
    client_id, _ = await _x_app(settings)
    verifier = x.new_verifier()
    state = await _new_state(settings, user, "x", {"verifier": verifier})
    return {"authorize_url": x.authorize_url(client_id, settings.public_url, state, verifier)}


@router.get("/connect/x/callback")
async def x_callback(
    state: str = "",
    code: str = "",
    error: str = "",
    user: User = Depends(person),
    settings: Settings = Depends(get_settings),
) -> RedirectResponse:
    """Where X sends the browser back. The state proves we started it."""
    pending = await _take_state(settings, user, "x", state)
    if pending is None:
        return _back("That sign-in link has expired. Start the connection again.")
    if error or not code:
        return _back("X did not grant access.")
    try:
        client_id, client_secret = await _x_app(settings)
        async with net.client() as http:
            credentials = await x.exchange_code(
                http, client_id, client_secret, settings.public_url, code, pending.payload["verifier"]
            )
            identity = await x.identify(http, credentials["access_token"])
    except HTTPException as exc:
        return _back(str(exc.detail))
    except (PublishError, AmbiguousError, OSError, ValueError, KeyError) as exc:
        return _back(f"Could not finish connecting: {exc}")
    await _save_account(settings, user, "x", identity, credentials)
    return _back(f"Connected {identity.handle}.")


async def _meta_app(settings: Settings) -> tuple[str, str, str]:
    """The installer's Meta app: (app id, app secret, login configuration id)."""
    try:
        return (
            await appsecrets.read(settings, "meta-app-id"),
            await appsecrets.read(settings, "meta-app-secret"),
            await appsecrets.read(settings, "meta-login-config-id"),
        )
    except appsecrets.MissingSecret as exc:
        raise HTTPException(
            400,
            f"The Meta app is not set up yet: the secret {exc} has no value. "
            "An operator adds it in Secret Manager.",
        ) from exc


@router.post("/api/accounts/meta/start", dependencies=[Depends(from_this_app)])
async def meta_start(
    user: User = Depends(person), settings: Settings = Depends(get_settings)
) -> dict:
    """Begin connecting Instagram accounts and Facebook Pages."""
    _require("meta", settings)
    app_id, _, config_id = await _meta_app(settings)
    state = await _new_state(settings, user, "meta", {})
    return {"authorize_url": meta.authorize_url(app_id, config_id, settings.public_url, state)}


@router.get("/connect/meta/callback")
async def meta_callback(
    state: str = "",
    code: str = "",
    error: str = "",
    user: User = Depends(person),
    settings: Settings = Depends(get_settings),
) -> RedirectResponse:
    """Where Meta sends the browser back. Every Page the person chose to share
    is connected, along with the Instagram account linked to each."""
    if await _take_state(settings, user, "meta", state) is None:
        return _back("That sign-in link has expired. Start the connection again.")
    if error or not code:
        return _back("Meta did not grant access.")
    try:
        app_id, app_secret, _ = await _meta_app(settings)
        async with net.client() as http:
            token = await meta.exchange_code(http, app_id, app_secret, settings.public_url, code)
            shared = await meta.shared_accounts(http, token)
    except HTTPException as exc:
        return _back(str(exc.detail))
    except (PublishError, AmbiguousError, OSError, ValueError, KeyError) as exc:
        return _back(f"Could not finish connecting: {exc}")
    if not shared:
        return _back(
            "Meta granted access but shared no Pages. Start again and choose the Pages "
            "and Instagram accounts to share."
        )
    for platform, identity, credentials in shared:
        await _save_account(settings, user, platform, identity, credentials)
    names = ", ".join(f"{identity.handle} ({platform})" for platform, identity, _ in shared)
    return _back(f"Connected {names}.")


# Networks posted to by hand, and the hosts a pasted link to a post may be on.
# Empty: the network is many servers, and the link is on the account's own.
# None: nothing goes online (in person), so there is no link at all.
MANUAL_HOSTS: dict[str, tuple[str, ...] | None] = {
    "x": ("x.com", "twitter.com"),
    "instagram": ("instagram.com",),
    "facebook": ("facebook.com", "fb.com", "fb.watch"),
    "tiktok": ("tiktok.com", "vm.tiktok.com", "vt.tiktok.com"),
    "youtube": ("youtube.com", "youtu.be"),
    "reddit": ("reddit.com", "old.reddit.com", "new.reddit.com", "redd.it"),
    "mobilizon": (),
    "inperson": None,
}

# Every network a post can be on, and the hosts a link to one may be on. Empty:
# many servers, so the link is on the account's own.
POST_HOSTS: dict[str, tuple[str, ...]] = {
    "bluesky": ("bsky.app",),
    "mastodon": (),
    **{name: hosts for name, hosts in MANUAL_HOSTS.items() if hosts is not None},
}

_HOSTNAME = re.compile(r"(?=.{4,253}$)([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}")


def _host(url: str) -> str:
    host = (urlsplit(url).hostname or "").lower()
    return host.removeprefix("www.").removeprefix("m.").removeprefix("mobile.")


class ManualAccount(BaseModel):
    platform: str
    handle: str = Field(min_length=1, max_length=100)
    # The server the account is on, for a network that is many servers.
    instance: str = Field("", max_length=253)


def _manual_identity(body: ManualAccount) -> tuple[str, str, str]:
    """(service_url, remote_id, handle) for an account posted to by hand."""
    hosts = MANUAL_HOSTS[body.platform]
    if hosts is None:  # in person: a plain name for the kind of thing it is
        name = " ".join(body.handle.split())
        if not re.fullmatch(r"[^\W_][\w .,&'’/()-]{0,99}", name):
            raise HTTPException(400, "Give it a plain name, like Flyers or Campus noticeboards")
        return "", f"manual:{name.lower()}", name
    service_url, name, handle = network_identity(body.platform, hosts, body.handle, body.instance)
    return service_url, f"manual:{name.lower()}", handle


def network_identity(
    platform: str, hosts: tuple[str, ...], handle: str, instance: str = ""
) -> tuple[str, str, str]:
    """(service_url, name, handle) for an account named as it appears in its
    address. `hosts` empty: the network is many servers, and one must be given."""
    name = handle.strip().removeprefix("u/").removeprefix("/u/").lstrip("@").strip("/")
    name, _, on = name.partition("@")  # @name@server names its server too
    if not re.fullmatch(r"[A-Za-z0-9._-]{1,100}", name):
        raise HTTPException(400, "Give the account's name as it appears in its address")
    if hosts:
        return f"https://{hosts[0]}", name, f"u/{name}" if platform == "reddit" else f"@{name}"
    server = (instance or on).strip().lower()
    server = server.removeprefix("https://").removeprefix("http://").strip("/")
    if not _HOSTNAME.fullmatch(server):
        example = "mobilizon.fr" if platform == "mobilizon" else "mastodon.social"
        raise HTTPException(400, f"Give the server the account is on, like {example}")
    return f"https://{server}", name, f"@{name}@{server}"


@router.post("/api/accounts/manual", dependencies=[Depends(from_this_app)])
async def add_manual_account(
    body: ManualAccount, user: User = Depends(person), settings: Settings = Depends(get_settings)
) -> dict:
    """Add an account the app holds no credentials for. A post to it waits on
    its person's to-do list with a link to the network; they post it there and
    paste the post's link back."""
    if body.platform not in MANUAL_HOSTS:
        raise HTTPException(400, f"An account posted to by hand is one of: {', '.join(MANUAL_HOSTS)}")
    service_url, remote_id, handle = _manual_identity(body)
    async with db.session(settings) as s:
        account = await s.scalar(
            insert(Account)
            .values(
                workspace_id=user.workspace_id,
                platform=body.platform,
                service_url=service_url,
                remote_id=remote_id,
                handle=handle,
                display_name="",
                credentials_enc=b"",
                manual=True,
                status="active",
                created_by=user.id,
            )
            .on_conflict_do_update(
                index_elements=["workspace_id", "platform", "service_url", "remote_id"],
                set_={"handle": handle, "updated_at": publishing.now()},
            )
            .returning(Account)
        )
        return _account(account)


class Posted(BaseModel):
    url: str = Field("", max_length=600)
    # Where it went, for something done in person. Kept in Activity.
    note: str = Field("", max_length=200)


@router.post("/api/targets/{target_id}/posted", dependencies=[Depends(from_this_app)])
async def mark_posted(
    target_id: uuid.UUID,
    body: Posted,
    user: User = Depends(person),
    settings: Settings = Depends(get_settings),
) -> dict:
    """Record that a post was made by hand: the link to it on the network, or,
    for something done in person, that it was done."""
    async with db.session(settings) as s:
        target = await s.get(
            PostTarget, target_id, with_for_update=True, options=[selectinload(PostTarget.account)]
        )
        if target is None or target.workspace_id != user.workspace_id:
            raise HTTPException(404, "No such post")
        account = target.account
        if target.status != "manual":
            raise HTTPException(409, "This is not waiting to be posted by hand")
        post = await s.get(Post, target.post_id, with_for_update=True)
        if post.status not in ("scheduled", "publishing"):
            raise HTTPException(409, "Schedule the post first")
        await _must_own(s, user, account, "post to it")
        hosts, url, where = MANUAL_HOSTS[account.platform], body.url.strip(), ""
        if hosts is None:
            if url:
                raise HTTPException(400, "Nothing done in person has a link. Say where it went in the note")
            url, where = None, " ".join(body.note.split())
        else:
            allowed = hosts or (_host(account.service_url),)
            if urlsplit(url).scheme != "https" or _host(url) not in allowed:
                raise HTTPException(400, f"Paste the link to the post on {allowed[0]}")
        target.status, target.remote_url, target.error = "published", url, None
        target.published_at = publishing.now()
        publishing.note(
            s,
            post,
            "posted",
            f"Post {_short(post.text)} done in person as {account.handle}" + (f": {where}" if where else "")
            if hosts is None
            else f"Post {_short(post.text)} posted by hand to {account.handle}",
            actor=user,
        )
        await s.flush()
        if post.status == "publishing":
            await publishing._settle_post(s, post.id)
    async with db.session(settings) as s:
        return _post(await s.get(Post, target.post_id, options=_POST_OPTIONS, populate_existing=True))


class BlueskyConnect(BaseModel):
    handle: str = Field(min_length=3, max_length=255)
    app_password: str = Field(min_length=8, max_length=200)
    service: str = bluesky.DEFAULT_SERVICE


@router.post("/api/accounts/bluesky", dependencies=[Depends(from_this_app)])
async def bluesky_connect(
    body: BlueskyConnect, user: User = Depends(person), settings: Settings = Depends(get_settings)
) -> dict:
    _require("bluesky", settings)
    try:
        service = await net.require_public(body.service)
        async with net.client() as http:
            identity, credentials = await bluesky.connect(
                http, service, body.handle.strip(), body.app_password.strip()
            )
    except net.UnsafeUrl as exc:
        raise HTTPException(400, str(exc)) from exc
    except PublishError as exc:
        raise HTTPException(400, str(exc)) from exc
    except OSError as exc:
        raise HTTPException(502, f"Could not reach Bluesky: {exc}") from exc
    return _account(await _save_account(settings, user, "bluesky", identity, credentials))


@router.delete("/api/accounts/{account_id}", dependencies=[Depends(from_this_app)])
async def remove_account(
    account_id: uuid.UUID, user: User = Depends(person), settings: Settings = Depends(get_settings)
) -> dict:
    async with db.session(settings) as s:
        account = await s.get(Account, account_id)
        if account is None or account.workspace_id != user.workspace_id:
            raise HTTPException(404, "No such account")
        await _must_own(s, user, account, "remove it")
        used = await s.scalar(select(PostTarget.id).where(PostTarget.account_id == account_id).limit(1))
        if used:
            raise HTTPException(409, "This account has posts. Remove or finish them first.")
        await s.delete(account)
    return {"removed": str(account_id)}


# --- posts --------------------------------------------------------------------


def _post(p: Post) -> dict:
    return {
        "id": str(p.id),
        "text": p.text,
        "brief": p.brief,
        "status": p.status,
        # On a draft: the person responsible has said it is ready to schedule.
        "ready": p.status == "draft" and p.ready_at is not None,
        # Out, and its person has looked at how it did.
        "reviewed": p.reviewed_at is not None,
        "assignee": _person(p.assignee) if p.assignee else None,
        "scheduled_at": p.scheduled_at.isoformat() if p.scheduled_at else None,
        "campaign": (
            {"id": str(p.campaign.id), "name": p.campaign.name, "color": p.campaign.color}
            if p.campaign
            else None
        ),
        "author": _person(p.author),
        "media": {"id": str(p.media_id), "alt": p.media_alt} if p.media_id else None,
        # Measured links made for this post. Its address is the links hostname and the slug.
        "links": [
            {"id": str(link.id), "slug": link.slug, "label": link.label, "destination": link.destination}
            for link in p.links
            if link.archived_at is None
        ],
        "targets": [
            {
                "id": str(t.id),
                "account_id": str(t.account_id),
                "platform": t.account.platform,
                "handle": t.account.handle,
                # The server the account is on, where a network is many servers.
                "service_url": t.account.service_url,
                "owner_id": str(t.account.owner_id) if t.account.owner_id else None,
                # Posted by hand: `manual` status means it is waiting for that.
                "manual": t.account.manual,
                # Recorded from a link to a post a person made themselves.
                "by_hand": t.account.manual or t.by_hand,
                "status": t.status,
                "url": t.remote_url,
                "error": t.error,
            }
            for t in p.targets
        ],
    }


_POST_OPTIONS = (
    selectinload(Post.targets).selectinload(PostTarget.account),
    selectinload(Post.author),
    selectinload(Post.assignee),
    selectinload(Post.campaign),
    selectinload(Post.links),
)

_TYPE_NAMES = {"image/jpeg": "JPEG", "image/png": "PNG"}


def _image_problem(adapter, image: Media | None) -> str | None:
    """Why this network would refuse the post's image (or its absence)."""
    if image is None:
        return "posts here need an image" if adapter.needs_image else None
    if not adapter.image_types:
        return "images are not supported for this network yet"
    if image.content_type not in adapter.image_types:
        wanted = " or ".join(_TYPE_NAMES[t] for t in adapter.image_types)
        return f"the image must be {wanted}"
    if image.size > adapter.max_image_bytes:
        return f"the image is too large (limit {adapter.max_image_bytes / 1_000_000:g} MB)"
    return None


# --- media --------------------------------------------------------------------


@router.post("/api/media", dependencies=[Depends(from_this_app)])
async def upload_media(
    request: Request, user: User = Depends(person), settings: Settings = Depends(get_settings)
) -> dict:
    """Store an image for a post. The request body is the image file itself."""
    declared = int(request.headers.get("content-length") or 0)
    if declared > media.MAX_BYTES:
        raise HTTPException(413, f"Images can be at most {media.MAX_BYTES // 1_000_000} MB")
    data = await request.body()
    if len(data) > media.MAX_BYTES:
        raise HTTPException(413, f"Images can be at most {media.MAX_BYTES // 1_000_000} MB")
    content_type = media.sniff(data)
    if content_type is None:
        raise HTTPException(400, "Use a JPEG or PNG image")

    media_id = uuid.uuid4()
    suffix = "jpg" if content_type == "image/jpeg" else "png"
    name = f"{user.workspace_id}/{media_id}.{suffix}"
    await media.storage(settings).put(name, data, content_type)
    async with db.session(settings) as s:
        s.add(
            Media(
                id=media_id,
                workspace_id=user.workspace_id,
                object_name=name,
                content_type=content_type,
                size=len(data),
                created_by=user.id,
            )
        )
    return {"id": str(media_id), "content_type": content_type, "size": len(data)}


@router.get("/api/media/{media_id}")
async def show_media(
    media_id: uuid.UUID, user: User = Depends(person), settings: Settings = Depends(get_settings)
) -> Response:
    async with db.session(settings) as s:
        item = await s.get(Media, media_id)
    if item is None or item.workspace_id != user.workspace_id:
        raise HTTPException(404, "No such image")
    data = await media.storage(settings).get(item.object_name)
    return Response(
        data,
        media_type=item.content_type,
        headers={"Cache-Control": "private, max-age=86400", "X-Content-Type-Options": "nosniff"},
    )


@router.get("/api/posts")
async def list_posts(
    campaign_id: uuid.UUID | None = None,
    user: User = Depends(person),
    settings: Settings = Depends(get_settings),
) -> list[dict]:
    query = select(Post).where(Post.workspace_id == user.workspace_id)
    if campaign_id:
        query = query.where(Post.campaign_id == campaign_id)
    async with db.session(settings) as s:
        rows = await s.scalars(
            # Drafts with no time yet come first.
            query.order_by(Post.scheduled_at.desc().nulls_first(), Post.created_at.desc())
            .limit(100)
            .options(*_POST_OPTIONS)
        )
        return [_post(p) for p in rows]


class NewPost(BaseModel):
    text: str = Field(default="", max_length=5000)
    account_ids: list[uuid.UUID] = Field(default_factory=list)
    scheduled_at: datetime | None = None  # None = now; on a draft, no time yet
    media_id: uuid.UUID | None = None
    media_alt: str = Field(default="", max_length=1000)
    campaign_id: uuid.UUID | None = None
    draft: bool = False  # saved for later: nothing is sent until it is scheduled
    # A place held on the plan for a post that is not written yet: a line on
    # what it is for, when it should be ready, and who is responsible.
    stub: bool = False
    brief: str = Field(default="", max_length=500)
    assignee_id: uuid.UUID | None = None


def _when(value: datetime | None) -> datetime | None:
    if value is not None and value.tzinfo is None:
        raise HTTPException(400, "The scheduled time needs a time zone")
    return value.astimezone(UTC) if value else None


async def _checked(
    s,
    user: User,
    text: str,
    account_ids: list[uuid.UUID],
    media_id: uuid.UUID | None,
    campaign_id: uuid.UUID | None,
    *,
    draft: bool,
    stub: bool = False,
    assignee_id: uuid.UUID | None = None,
) -> tuple[list[Account], Media | None]:
    """The accounts and image a post names, checked against what each network
    accepts. A draft only has to name things that exist; the limits are
    enforced when it is scheduled. A stub has no words yet."""
    if not text and not stub:
        raise HTTPException(400, "Write something to post")
    if assignee_id:
        assignee = await s.get(User, assignee_id)
        if assignee is None or assignee.workspace_id != user.workspace_id or assignee.person_id:
            raise HTTPException(400, "Choose a person on the team")
    if not draft and not account_ids:
        raise HTTPException(400, "Choose at least one account")
    accounts = (
        await s.scalars(
            select(Account).where(
                Account.workspace_id == user.workspace_id, Account.id.in_(set(account_ids))
            )
        )
    ).all()
    if len(accounts) != len(set(account_ids)):
        raise HTTPException(400, "One of those accounts is not connected")
    image = await s.get(Media, media_id) if media_id else None
    if media_id and (image is None or image.workspace_id != user.workspace_id):
        raise HTTPException(400, "That image is no longer available. Add it again.")
    if campaign_id:
        campaign = await s.get(Campaign, campaign_id)
        if campaign is None or campaign.workspace_id != user.workspace_id:
            raise HTTPException(400, "That campaign no longer exists")
    if draft:
        return accounts, image
    for account in accounts:
        await _must_own(s, user, account, "publish to it. Save a draft for them instead")
        if account.status != "active":
            raise HTTPException(400, f"{account.handle} needs to be reconnected first")
        adapter = ADAPTERS[account.platform]
        length = platforms.length(account.platform, text)
        if length > adapter.max_length:
            raise HTTPException(
                400, f"Too long for {account.handle}: {length} of {adapter.max_length} characters"
            )
        if problem := _image_problem(adapter, image):
            raise HTTPException(400, f"{account.handle}: {problem}")
    return accounts, image


def _target(user: User, account: Account) -> PostTarget:
    return PostTarget(
        workspace_id=user.workspace_id,
        account_id=account.id,
        status="manual" if account.manual else "pending",
        idempotency_key=ADAPTERS[account.platform].new_idempotency_key(),
    )


def _short(text: str) -> str:
    text = " ".join(text.split())
    return f"“{text[:60]}{'…' if len(text) > 60 else ''}”"


async def _start_if_due(settings: Settings, when: datetime | None) -> None:
    """Due now: start it without waiting for the next minute's tick."""
    if when and when <= publishing.now():
        for target_id in await publishing.claim_due(settings):
            await publishing.enqueue(settings, target_id)


@router.post("/api/posts", dependencies=[Depends(from_this_app)])
async def create_post(
    body: NewPost, user: User = Depends(person), settings: Settings = Depends(get_settings)
) -> dict:
    text = "" if body.stub else body.text.strip()
    brief = " ".join(body.brief.split())
    when = _when(body.scheduled_at)
    held = body.draft or body.stub  # nothing is sent
    if body.stub and not brief:
        raise HTTPException(400, "Say what the post is for")
    if not held:
        _may_schedule(user)
        when = max(when or publishing.now(), publishing.now())

    async with db.session(settings) as s:
        accounts, image = await _checked(
            s,
            user,
            text,
            body.account_ids,
            body.media_id,
            body.campaign_id,
            draft=held,
            stub=body.stub,
            assignee_id=body.assignee_id,
        )
        post = Post(
            workspace_id=user.workspace_id,
            author_id=user.id,
            text=text,
            brief=brief,
            assignee_id=body.assignee_id,
            scheduled_at=when,
            status="stub" if body.stub else "draft" if body.draft else "scheduled",
            campaign_id=body.campaign_id,
            media_id=image.id if image else None,
            media_alt=body.media_alt.strip() if image else "",
        )
        post.targets = [_target(user, a) for a in accounts]
        s.add(post)
        await s.flush()
        publishing.note(
            s,
            post,
            "created",
            f"Post {_short(text or brief)} "
            + ("planned" if body.stub else "saved as a draft" if body.draft else "scheduled"),
            actor=user,
        )

    if not held:
        await _start_if_due(settings, when)

    async with db.session(settings) as s:
        return _post(await s.get(Post, post.id, options=_POST_OPTIONS, populate_existing=True))


class PostEdit(BaseModel):
    text: str | None = Field(default=None, max_length=5000)
    brief: str | None = Field(default=None, max_length=500)
    assignee_id: uuid.UUID | None = None
    ready: bool | None = None  # a draft, said to be ready to schedule
    reviewed: bool | None = None  # out, and its person has looked at how it did
    account_ids: list[uuid.UUID] | None = None
    scheduled_at: datetime | None = None
    media_id: uuid.UUID | None = None
    media_alt: str | None = Field(default=None, max_length=1000)
    campaign_id: uuid.UUID | None = None
    draft: bool | None = None


@router.patch("/api/posts/{post_id}", dependencies=[Depends(from_this_app)])
async def update_post(
    post_id: uuid.UUID,
    body: PostEdit,
    user: User = Depends(person),
    settings: Settings = Depends(get_settings),
) -> dict:
    """Change a post that has not gone out: its words, accounts, time, image or
    campaign, who is responsible for it, or whether it is a draft. A post that
    has gone out can only be moved to another campaign.

    A stub becomes a draft when it is given words, and a draft with its words
    removed is a stub again. A draft can be marked ready.

    Scheduling a draft with no time publishes it now. A time in the past is
    refused, so dragging a post backwards on the calendar never sends it."""
    sent = body.model_fields_set
    dropped: uuid.UUID | None = None
    async with db.session(settings) as s:
        post = await s.get(Post, post_id, options=_POST_OPTIONS, with_for_update=True)
        if post is None or post.workspace_id != user.workspace_id:
            raise HTTPException(404, "No such post")
        if post.status not in ("stub", "draft", "scheduled"):
            if sent - {"campaign_id", "reviewed"}:
                raise HTTPException(409, "Only a post that has not gone out can be changed")
            if "campaign_id" in sent:
                await _checked(s, user, post.text, [], None, body.campaign_id, draft=True)
                post.campaign_id = body.campaign_id
            if body.reviewed is not None and body.reviewed != (post.reviewed_at is not None):
                post.reviewed_at = publishing.now() if body.reviewed else None
                if body.reviewed:
                    publishing.note(s, post, "reviewed", f"Post {_short(post.text)} reviewed", actor=user)
            await s.flush()
            return _post(await s.get(Post, post.id, options=_POST_OPTIONS, populate_existing=True))

        draft = body.draft if body.draft is not None else post.status != "scheduled"
        if not draft or post.status == "scheduled":
            _may_schedule(user)
        text = (body.text or "").strip() if "text" in sent else post.text
        brief = " ".join((body.brief or "").split()) if "brief" in sent else post.brief
        stub = draft and not text
        if stub and not brief:
            raise HTTPException(400, "Write the post, or say what it is for")
        assignee_id = body.assignee_id if "assignee_id" in sent else post.assignee_id
        ready = body.ready if body.ready is not None else post.ready_at is not None
        if body.ready and stub:
            raise HTTPException(400, "Write the post before marking it ready")
        account_ids = (
            list(body.account_ids)
            if body.account_ids is not None
            else [t.account_id for t in post.targets]
        )
        media_id = body.media_id if "media_id" in sent else post.media_id
        campaign_id = body.campaign_id if "campaign_id" in sent else post.campaign_id
        when = _when(body.scheduled_at) if "scheduled_at" in sent else post.scheduled_at
        if not draft:
            if when is None:
                when = publishing.now()
            elif "scheduled_at" in sent and when < publishing.now() - timedelta(minutes=1):
                raise HTTPException(400, "Choose a time in the future")

        accounts, image = await _checked(
            s,
            user,
            text,
            account_ids,
            media_id,
            campaign_id,
            draft=draft,
            stub=stub,
            assignee_id=assignee_id if "assignee_id" in sent else None,
        )
        was, was_ready = post.status, post.ready_at is not None
        post.brief, post.assignee_id = brief, assignee_id
        if stub or not ready:
            post.ready_at = None
        elif not was_ready:
            post.ready_at = publishing.now()
        if post.media_id and post.media_id != (image.id if image else None):
            dropped = post.media_id
        post.text, post.scheduled_at, post.campaign_id = text, when, campaign_id
        post.media_id = image.id if image else None
        if "media_alt" in sent or not image:
            post.media_alt = (body.media_alt or "").strip() if image else ""
        post.status = "stub" if stub else "draft" if draft else "scheduled"
        # Keep the targets that stay, so their idempotency keys do not change.
        wanted = {a.id: a for a in accounts}
        for target in list(post.targets):
            if target.account_id not in wanted:
                post.targets.remove(target)
        have = {t.account_id for t in post.targets}
        post.targets.extend(_target(user, a) for a in accounts if a.id not in have)
        if was != "scheduled" and not draft:
            publishing.note(s, post, "scheduled", f"Post {_short(text)} scheduled", actor=user)
        elif was == "stub" and not stub:
            publishing.note(s, post, "drafted", f"Post {_short(text)} drafted", actor=user)
        if draft and not stub and ready != was_ready:
            publishing.note(
                s,
                post,
                "ready" if ready else "not_ready",
                f"Post {_short(text)} " + ("marked ready" if ready else "is no longer marked ready"),
                actor=user,
            )

    if dropped:
        await publishing.drop_media(settings, dropped)
    if not draft:
        await _start_if_due(settings, when)
    async with db.session(settings) as s:
        return _post(await s.get(Post, post.id, options=_POST_OPTIONS, populate_existing=True))


@router.delete("/api/posts/{post_id}", dependencies=[Depends(from_this_app)])
async def delete_post(
    post_id: uuid.UUID, user: User = Depends(person), settings: Settings = Depends(get_settings)
) -> dict:
    """Cancel a scheduled post, remove a published one from its networks
    (keeping it here as archived), or remove an archived or failed one.
    A post that is live on someone's own account is theirs to take down."""
    async with db.session(settings) as s:
        post = await s.get(Post, post_id, options=_POST_OPTIONS)
        if post is not None and post.workspace_id == user.workspace_id:
            for target in post.targets:
                if target.status == "published":
                    await _must_own(s, user, target.account, "take its posts down")
    try:
        outcome = await publishing.delete_post(settings, post_id, user.workspace_id)
    except publishing.PostBusy as exc:
        raise HTTPException(409, "This post is being published. Try again in a moment.") from exc
    except PublishError as exc:
        raise HTTPException(400, str(exc)) from exc
    except AmbiguousError as exc:
        raise HTTPException(502, f"{exc}. Use Sync to see whether it was removed.") from exc
    if outcome is None:
        raise HTTPException(404, "No such post")
    return {"outcome": outcome}


@router.post("/api/posts/{post_id}/sync", dependencies=[Depends(from_this_app)])
async def sync_post(
    post_id: uuid.UUID, user: User = Depends(person), settings: Settings = Depends(get_settings)
) -> dict:
    """Check each network for the post and record any that have been deleted there."""
    result = await publishing.sync_post(settings, post_id, user.workspace_id)
    if result is None:
        raise HTTPException(404, "No such post")
    async with db.session(settings) as s:
        post = await s.get(Post, post_id, options=_POST_OPTIONS, populate_existing=True)
        return {**result, "post": _post(post)}


@router.post("/api/targets/{target_id}/retry", dependencies=[Depends(from_this_app)])
async def retry_target(
    target_id: uuid.UUID, user: User = Depends(person), settings: Settings = Depends(get_settings)
) -> dict:
    """A person decides to send a failed target again. It gets a fresh key:
    `failed` means the network confirmed nothing was posted."""
    async with db.session(settings) as s:
        target = await s.get(
            PostTarget, target_id, with_for_update=True, options=[selectinload(PostTarget.account)]
        )
        if target is None or target.workspace_id != user.workspace_id:
            raise HTTPException(404, "No such post")
        if target.status != "failed":
            raise HTTPException(409, "Only a failed post can be retried")
        if target.account.manual:
            await _must_own(s, user, target.account, "retry it")
            target.status, target.error = "manual", None
            post = await s.get(Post, target.post_id)
            post.status = "publishing"
            return {"retrying": str(target_id)}
        if target.account.status != "active":
            raise HTTPException(400, f"{target.account.handle} needs to be reconnected first")
        await _must_own(s, user, target.account, "retry it")
        target.status, target.queued_at, target.error = "queued", publishing.now(), None
        target.idempotency_key = ADAPTERS[target.account.platform].new_idempotency_key()
        post = await s.get(Post, target.post_id)
        post.status = "publishing"
    await publishing.enqueue(settings, target_id)
    return {"retrying": str(target_id)}


# --- already posted -----------------------------------------------------------
# A post a person made on the network themselves, outside the plan or ahead of
# it. Recording its link lines the plan up with what is out. Nothing is sent.


class Recorded(BaseModel):
    url: str = Field("", max_length=600)
    # Where it went, for something done in person. Kept in Activity.
    note: str = Field("", max_length=200)
    posted_at: datetime | None = None  # None: now
    # Only needed when the link does not settle which account it was.
    account_id: uuid.UUID | None = None
    text: str | None = Field(None, max_length=5000)
    # For a post that is not in the plan yet.
    brief: str = Field("", max_length=500)
    campaign_id: uuid.UUID | None = None


def _named_in(url: str, account: Account) -> bool:
    """The account's name is part of the link's address."""
    name = account.handle.removeprefix("u/").lstrip("@").partition("@")[0].lower()
    return name in {part.lstrip("@").lower() for part in urlsplit(url).path.split("/") if part}


async def _account_of(s, user: User, post: Post, body: Recorded) -> tuple[Account, str | None, str]:
    """The account a recorded post was made on, its link, and for something
    done in person where it went. The link's hostname gives the network; then
    the post's own account there, the account named in the link, or the only one."""
    url = body.url.strip()
    accounts = (
        await s.scalars(
            select(Account).where(Account.workspace_id == user.workspace_id).order_by(Account.handle)
        )
    ).all()
    chosen = next((a for a in accounts if a.id == body.account_id), None)
    if body.account_id and chosen is None:
        raise HTTPException(400, "That account is not connected")
    in_person = chosen is not None and MANUAL_HOSTS.get(chosen.platform, ()) is None
    if in_person:
        if url:
            raise HTTPException(400, "Nothing done in person has a link. Say where it went in the note")
        return chosen, None, " ".join(body.note.split())
    host = _host(url)
    if urlsplit(url).scheme != "https" or not host:
        raise HTTPException(400, "Paste the full https link to the post")
    platform = next((name for name, hosts in POST_HOSTS.items() if host in hosts), None)

    def there(a: Account) -> bool:
        if platform:
            return a.platform == platform
        return POST_HOSTS.get(a.platform) == () and _host(a.service_url) == host

    if chosen is not None:
        if not there(chosen):
            raise HTTPException(400, f"That link is not to a post by {chosen.handle}")
        return chosen, url, ""
    on = [a for a in accounts if there(a)]
    if not on:
        raise HTTPException(
            400,
            f"No account here is on {platform or host}. Add the account on Accounts first, "
            "then record the link.",
        )
    planned = {t.account_id for t in post.targets}
    for narrowed in (
        [a for a in on if a.id in planned and _named_in(url, a)],
        [a for a in on if a.id in planned],
        [a for a in on if _named_in(url, a)],
        on,
    ):
        if len(narrowed) == 1:
            return narrowed[0], url, ""
    names = ", ".join(f"{a.handle} ({a.id})" for a in on)
    raise HTTPException(400, f"Which account posted it? Give account_id, one of: {names}")


async def _record(s, user: User, post: Post, body: Recorded) -> None:
    """Mark a post as out on one account, from the link to it. `post` is locked."""
    when = _when(body.posted_at) or publishing.now()
    if when > publishing.now() + timedelta(minutes=1):
        raise HTTPException(400, "Give the time it was posted, which cannot be in the future")
    if post.status == "archived":
        raise HTTPException(409, "This post is archived")
    account, url, where = await _account_of(s, user, post, body)
    await _must_own(s, user, account, "record its post")
    target = next((t for t in post.targets if t.account_id == account.id), None)
    if post.status == "publishing":
        if target is None or target.status != "manual":
            raise HTTPException(409, "This post is going out now. Record the link once it has finished")
    elif post.status in ("published", "partial", "failed"):
        if target is not None and target.status == "published":
            raise HTTPException(409, f"This post already has its link for {account.handle}")
    else:  # stub | draft | scheduled: it is out now, on this account only
        for other in list(post.targets):
            if other is not target:
                post.targets.remove(other)
        if body.text is not None and body.text.strip():
            post.text = body.text.strip()
        post.scheduled_at, post.ready_at = when, None
        post.status = "publishing"  # settled below
    if target is None:
        target = _target(user, account)
        post.targets.append(target)
    target.status, target.remote_url, target.error = "published", url, None
    target.by_hand, target.published_at = True, when
    what = f"Post {_short(post.text or post.brief)}"
    publishing.note(
        s,
        post,
        "posted",
        f"{what} done in person as {account.handle}" + (f": {where}" if where else "")
        if url is None
        else f"{what} posted by hand to {account.handle}",
        actor=user,
    )
    await s.flush()
    await publishing._settle_post(s, post.id)


@router.post("/api/posts/posted", dependencies=[Depends(from_this_app)])
async def record_new_post(
    body: Recorded, user: User = Depends(person), settings: Settings = Depends(get_settings)
) -> dict:
    """Add a post that is already out and was never in the plan: its link, and
    its words or a line on what it was. Nothing is sent."""
    text, brief = (body.text or "").strip(), " ".join(body.brief.split())
    if not text and not brief:
        raise HTTPException(400, "Give the post's words, or a line on what it was")
    async with db.session(settings) as s:
        await _checked(s, user, text, [], None, body.campaign_id, draft=True, stub=not text)
        post = Post(
            workspace_id=user.workspace_id,
            author_id=user.id,
            text=text,
            brief=brief,
            status="draft" if text else "stub",
            campaign_id=body.campaign_id,
        )
        post.targets = []
        s.add(post)
        await s.flush()
        await _record(s, user, post, body)
    async with db.session(settings) as s:
        return _post(await s.get(Post, post.id, options=_POST_OPTIONS, populate_existing=True))


@router.post("/api/posts/{post_id}/posted", dependencies=[Depends(from_this_app)])
async def record_post(
    post_id: uuid.UUID,
    body: Recorded,
    user: User = Depends(person),
    settings: Settings = Depends(get_settings),
) -> dict:
    """Say a post in the plan is already out: a person made it on the network
    themselves, and this is its link. A post that had not gone out becomes
    published on that account alone, dated when it was posted; one that is out
    gains the account. Nothing is sent."""
    async with db.session(settings) as s:
        post = await s.get(Post, post_id, options=_POST_OPTIONS, with_for_update=True)
        if post is None or post.workspace_id != user.workspace_id:
            raise HTTPException(404, "No such post")
        await _record(s, user, post, body)
    async with db.session(settings) as s:
        return _post(await s.get(Post, post_id, options=_POST_OPTIONS, populate_existing=True))
