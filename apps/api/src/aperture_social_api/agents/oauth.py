"""How an agent gets in.

The public half (`public`, served by the agents service) is a small OAuth 2.1
authorization server: a client registers itself, asks for a connection, and
exchanges a one-time code for tokens. The approval in between happens on the
install's own pages, behind Google sign-in (`signed_in`, served by the API), so
only someone who can already sign in can let an agent in, and the agent then
acts as that person.

Tokens are random, kept only as hashes, and bound to one connection. An access
token lasts an hour. A refresh token is used once and replaced; using an old
one again closes the connection, since it means the token leaked.
"""

import base64
import hashlib
import secrets
import uuid
from datetime import timedelta
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse, RedirectResponse
from pydantic import BaseModel, Field
from sqlalchemy import delete, select
from sqlalchemy.orm import selectinload

from .. import db, publishing
from ..api import _person, from_this_app, person
from ..config import Settings, get_settings
from ..models import AgentClient, AgentConnection, AgentRequest, AgentToken, User

REQUEST_LIFETIME = timedelta(minutes=15)  # to approve
CODE_LIFETIME = timedelta(minutes=5)  # to exchange, once approved
ACCESS_LIFETIME = timedelta(hours=1)
REFRESH_LIFETIME = timedelta(days=90)
SCOPE = "content"

# Where a client may be sent back to: Claude's hosted apps, or a program on the
# person's own machine (Claude Code), whose port changes every time.
HOSTED_REDIRECTS = (
    "https://claude.ai/api/mcp/auth_callback",
    "https://claude.com/api/mcp/auth_callback",
)
LOOPBACK = ("localhost", "127.0.0.1")


def mcp_url(settings: Settings) -> str:
    return f"{settings.agents_url}/mcp"


def digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _loopback(uri: str) -> tuple[str, str] | None:
    """(host, path) of a redirect to the person's own machine, else None."""
    try:
        parts = urlsplit(uri)
        parts.port  # noqa: B018 - raises on a port that is not a number
    except ValueError:
        return None
    if parts.scheme == "http" and parts.hostname in LOOPBACK and not parts.query and not parts.fragment:
        return parts.hostname, parts.path
    return None


def redirect_allowed(uri: str) -> bool:
    return uri in HOSTED_REDIRECTS or _loopback(uri) is not None


def redirect_registered(uri: str, registered: list[str]) -> bool:
    """Exact, except that a loopback address matches whatever its port."""
    if uri in registered:
        return True
    here = _loopback(uri)
    return here is not None and any(_loopback(r) == here for r in registered)


def _with_query(uri: str, **params: str | None) -> str:
    parts = urlsplit(uri)
    query = [*parse_qsl(parts.query), *((k, v) for k, v in params.items() if v is not None)]
    return urlunsplit(parts._replace(query=urlencode(query)))


def _uuid(value: str | None) -> uuid.UUID | None:
    try:
        return uuid.UUID(value or "")
    except ValueError:
        return None


class OAuthError(Exception):
    def __init__(self, error: str, description: str, status: int = 400) -> None:
        self.error, self.description, self.status = error, description, status


def _refused(exc: OAuthError) -> JSONResponse:
    return JSONResponse(
        {"error": exc.error, "error_description": exc.description},
        status_code=exc.status,
        headers={"Cache-Control": "no-store"},
    )


# --- the public half ------------------------------------------------------------

public = APIRouter()


@public.get("/.well-known/oauth-authorization-server")
async def metadata(settings: Settings = Depends(get_settings)) -> dict:
    base = settings.agents_url
    return {
        "issuer": base,
        "authorization_endpoint": f"{base}/oauth/authorize",
        "token_endpoint": f"{base}/oauth/token",
        "registration_endpoint": f"{base}/oauth/register",
        "response_types_supported": ["code"],
        "grant_types_supported": ["authorization_code", "refresh_token"],
        "code_challenge_methods_supported": ["S256"],
        "token_endpoint_auth_methods_supported": ["none"],
        "scopes_supported": [SCOPE],
    }


@public.post("/oauth/register")
async def register(request: Request, settings: Settings = Depends(get_settings)) -> JSONResponse:
    """A client introduces itself. Only Claude's own return addresses are
    taken, so nothing else can be registered here."""
    try:
        body = await request.json()
        uris = body.get("redirect_uris")
        if not isinstance(uris, list) or not uris or len(uris) > 10:
            raise OAuthError("invalid_redirect_uri", "Give one to ten redirect_uris")
        if not all(isinstance(u, str) and len(u) <= 600 and redirect_allowed(u) for u in uris):
            raise OAuthError(
                "invalid_redirect_uri",
                "Only Claude's return addresses are accepted: "
                f"{HOSTED_REDIRECTS[0]} or a loopback address",
            )
    except OAuthError as exc:
        return _refused(exc)
    except Exception:  # noqa: BLE001 - not JSON, or not an object
        return _refused(OAuthError("invalid_client_metadata", "Send a JSON object"))
    name = " ".join(str(body.get("client_name") or "").split())[:200]
    async with db.session(settings) as s:
        client = AgentClient(name=name or "An MCP client", redirect_uris=uris)
        s.add(client)
        await s.flush()
        return JSONResponse(
            {
                "client_id": str(client.id),
                "client_id_issued_at": int(publishing.now().timestamp()),
                "client_name": client.name,
                "redirect_uris": uris,
                "grant_types": ["authorization_code", "refresh_token"],
                "response_types": ["code"],
                "token_endpoint_auth_method": "none",
                "scope": SCOPE,
            },
            status_code=201,
            headers={"Cache-Control": "no-store"},
        )


@public.get("/oauth/authorize")
async def authorize(
    request: Request, settings: Settings = Depends(get_settings)
) -> RedirectResponse:
    """Note what is being asked for, then hand the person to the install's own
    pages, where they sign in with Google and decide."""
    q = request.query_params
    client_id, redirect_uri = _uuid(q.get("client_id")), q.get("redirect_uri") or ""
    async with db.session(settings) as s:
        client = await s.get(AgentClient, client_id) if client_id else None
        # Until the return address is known to be the client's, nobody is sent to it.
        if client is None:
            raise HTTPException(400, "This client is not registered here. Connect again from Claude.")
        if not redirect_registered(redirect_uri, client.redirect_uris):
            raise HTTPException(400, "The return address is not one this client registered.")

        def back(error: str, description: str) -> RedirectResponse:
            return RedirectResponse(
                _with_query(
                    redirect_uri, error=error, error_description=description, state=q.get("state")
                ),
                status_code=302,
            )

        if q.get("response_type") != "code":
            return back("unsupported_response_type", "Only response_type=code is supported")
        challenge = q.get("code_challenge") or ""
        if q.get("code_challenge_method") != "S256" or not 43 <= len(challenge) <= 128:
            return back("invalid_request", "A S256 code_challenge is required")
        resource = (q.get("resource") or "").rstrip("/")
        if resource and resource not in (mcp_url(settings), settings.agents_url):
            return back("invalid_target", f"This server issues tokens only for {mcp_url(settings)}")
        asked = AgentRequest(
            client_id=client.id,
            redirect_uri=redirect_uri,
            state=q.get("state"),
            code_challenge=challenge,
            expires_at=publishing.now() + REQUEST_LIFETIME,
        )
        s.add(asked)
        await s.flush()
        return RedirectResponse(
            f"{settings.public_url}/agents/approve?request={asked.id}", status_code=302
        )


async def _issue(s, connection_id: uuid.UUID) -> dict:
    access, refresh = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
    at = publishing.now()
    s.add(
        AgentToken(
            hash=digest(access),
            connection_id=connection_id,
            kind="access",
            expires_at=at + ACCESS_LIFETIME,
        )
    )
    s.add(
        AgentToken(
            hash=digest(refresh),
            connection_id=connection_id,
            kind="refresh",
            expires_at=at + REFRESH_LIFETIME,
        )
    )
    return {
        "access_token": access,
        "token_type": "Bearer",
        "expires_in": int(ACCESS_LIFETIME.total_seconds()),
        "refresh_token": refresh,
        "scope": SCOPE,
    }


async def _close(s, connection_id: uuid.UUID) -> None:
    """End a connection: it and every token of it stop working."""
    connection = await s.get(AgentConnection, connection_id)
    if connection is not None and connection.revoked_at is None:
        connection.revoked_at = publishing.now()
    await s.execute(delete(AgentToken).where(AgentToken.connection_id == connection_id))


async def _exchange_code(s, form) -> dict | uuid.UUID:
    """Tokens for a code. A connection id instead means: close it, a used code
    was presented again."""
    code = str(form.get("code") or "")
    asked = await s.scalar(
        select(AgentRequest).where(AgentRequest.code_hash == digest(code)).with_for_update()
    )
    bad = OAuthError("invalid_grant", "The code is not valid. Connect again.")
    if not code or asked is None or asked.connection_id is None:
        raise bad
    if asked.closed_at is not None:
        return asked.connection_id
    if asked.expires_at < publishing.now():
        raise bad
    if str(asked.client_id) != str(form.get("client_id") or ""):
        raise bad
    if str(form.get("redirect_uri") or "") != asked.redirect_uri:
        raise bad
    verifier = str(form.get("code_verifier") or "")
    expected = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=")
    if not secrets.compare_digest(expected.decode(), asked.code_challenge):
        raise bad
    connection = await s.get(AgentConnection, asked.connection_id)
    if connection is None or connection.revoked_at is not None:
        raise bad
    asked.closed_at = publishing.now()
    return await _issue(s, connection.id)


async def _exchange_refresh(s, form) -> dict | uuid.UUID:
    token = str(form.get("refresh_token") or "")
    row = await s.get(AgentToken, digest(token), with_for_update=True) if token else None
    bad = OAuthError("invalid_grant", "The refresh token is not valid. Connect again.")
    if row is None or row.kind != "refresh":
        raise bad
    if row.used_at is not None:
        return row.connection_id
    connection = await s.get(AgentConnection, row.connection_id)
    if row.expires_at < publishing.now() or connection is None or connection.revoked_at is not None:
        raise bad
    if str(connection.client_id) != str(form.get("client_id") or connection.client_id):
        raise bad
    row.used_at = publishing.now()
    # The access tokens that came with it go too.
    await s.execute(
        delete(AgentToken).where(
            AgentToken.connection_id == connection.id, AgentToken.kind == "access"
        )
    )
    return await _issue(s, connection.id)


@public.post("/oauth/token")
async def token(request: Request, settings: Settings = Depends(get_settings)) -> JSONResponse:
    form = await request.form()
    grant = form.get("grant_type")
    try:
        if grant not in ("authorization_code", "refresh_token"):
            raise OAuthError("unsupported_grant_type", "Use authorization_code or refresh_token")
        async with db.session(settings) as s:
            exchange = _exchange_code if grant == "authorization_code" else _exchange_refresh
            result = await exchange(s, form)
        if isinstance(result, uuid.UUID):
            # Its own transaction, so the closing is kept although the request fails.
            async with db.session(settings) as s:
                await _close(s, result)
            raise OAuthError("invalid_grant", "That was already used. The connection is closed.")
    except OAuthError as exc:
        return _refused(exc)
    return JSONResponse(result, headers={"Cache-Control": "no-store", "Pragma": "no-cache"})


async def identify(settings: Settings, access_token: str) -> AgentConnection | None:
    """The live connection an access token belongs to."""
    async with db.session(settings) as s:
        row = await s.get(AgentToken, digest(access_token))
        if row is None or row.kind != "access" or row.expires_at < publishing.now():
            return None
        connection = await s.get(AgentConnection, row.connection_id)
        if connection is None or connection.revoked_at is not None:
            return None
        if not connection.last_used_at or connection.last_used_at < publishing.now() - timedelta(minutes=1):
            connection.last_used_at = publishing.now()
        return connection


async def acting(settings: Settings, connection_id: uuid.UUID) -> User | None:
    """The person a connection acts as, marked so the log and the scheduling
    rule can tell it was an agent."""
    async with db.session(settings) as s:
        connection = await s.get(AgentConnection, connection_id)
        if connection is None or connection.revoked_at is not None:
            return None
        who = await s.get(User, connection.user_id)
        who.via = f"agent {connection.name}"[:320]
        who.agent = connection
        return who


async def purge(settings: Settings) -> None:
    """Drop what can no longer be used."""
    at = publishing.now()
    async with db.session(settings) as s:
        await s.execute(delete(AgentToken).where(AgentToken.expires_at < at))
        await s.execute(
            delete(AgentRequest).where(AgentRequest.expires_at < at - timedelta(days=1))
        )
        # Clients that registered and were never approved.
        await s.execute(
            delete(AgentClient).where(
                AgentClient.created_at < at - timedelta(days=2),
                AgentClient.id.not_in(select(AgentConnection.client_id)),
                AgentClient.id.not_in(select(AgentRequest.client_id)),
            )
        )


# --- the signed-in half ---------------------------------------------------------

signed_in = APIRouter()


def _connection(c: AgentConnection, me: uuid.UUID) -> dict:
    return {
        "id": str(c.id),
        "name": c.name,
        "person": _person(c.user, me),
        "may_schedule": c.may_schedule,
        "created_at": c.created_at.isoformat(),
        "last_used_at": c.last_used_at.isoformat() if c.last_used_at else None,
    }


async def _pending(s, request_id: uuid.UUID) -> AgentRequest:
    asked = await s.get(
        AgentRequest, request_id, with_for_update=True, options=[selectinload(AgentRequest.client)]
    )
    if asked is None or asked.closed_at is not None or asked.expires_at < publishing.now():
        raise HTTPException(404, "This request has expired. Connect again from Claude.")
    return asked


@signed_in.get("/api/agents/requests/{request_id}")
async def show_request(
    request_id: uuid.UUID, user: User = Depends(person), settings: Settings = Depends(get_settings)
) -> dict:
    async with db.session(settings) as s:
        asked = await _pending(s, request_id)
        host = urlsplit(asked.redirect_uri).hostname or ""
        return {
            "id": str(asked.id),
            "client_name": asked.client.name,
            # Where the person is sent afterwards: Claude, or their own machine.
            "returns_to": "this computer" if host in LOOPBACK else host,
            "person": _person(user, user.id),
        }


class Approval(BaseModel):
    name: str = Field(default="", max_length=200)
    may_schedule: bool = False


@signed_in.post("/api/agents/requests/{request_id}/approve", dependencies=[Depends(from_this_app)])
async def approve(
    request_id: uuid.UUID,
    body: Approval,
    user: User = Depends(person),
    settings: Settings = Depends(get_settings),
) -> dict:
    """Let the client in, acting as the person approving. Returns where to
    send the browser: back to the client, with its one-time code."""
    code = secrets.token_urlsafe(32)
    async with db.session(settings) as s:
        asked = await _pending(s, request_id)
        if asked.connection_id is not None:
            raise HTTPException(409, "This request was already answered")
        connection = AgentConnection(
            workspace_id=user.workspace_id,
            client_id=asked.client_id,
            user_id=user.id,
            name=" ".join(body.name.split()) or asked.client.name,
            may_schedule=body.may_schedule,
        )
        s.add(connection)
        await s.flush()
        asked.connection_id, asked.code_hash = connection.id, digest(code)
        asked.expires_at = publishing.now() + CODE_LIFETIME
        return {"redirect": _with_query(asked.redirect_uri, code=code, state=asked.state)}


@signed_in.post("/api/agents/requests/{request_id}/deny", dependencies=[Depends(from_this_app)])
async def deny(
    request_id: uuid.UUID, user: User = Depends(person), settings: Settings = Depends(get_settings)
) -> dict:
    async with db.session(settings) as s:
        asked = await _pending(s, request_id)
        if asked.connection_id is not None:
            raise HTTPException(409, "This request was already answered")
        asked.closed_at = publishing.now()
        return {
            "redirect": _with_query(
                asked.redirect_uri,
                error="access_denied",
                error_description="The request was declined",
                state=asked.state,
            )
        }


@signed_in.get("/api/agents/connections")
async def list_connections(
    user: User = Depends(person), settings: Settings = Depends(get_settings)
) -> list[dict]:
    async with db.session(settings) as s:
        rows = await s.scalars(
            select(AgentConnection)
            .where(
                AgentConnection.workspace_id == user.workspace_id,
                AgentConnection.revoked_at.is_(None),
            )
            .order_by(AgentConnection.created_at.desc())
            .options(selectinload(AgentConnection.user))
        )
        return [_connection(c, user.id) for c in rows]


class ConnectionEdit(BaseModel):
    may_schedule: bool


async def _live(s, connection_id: uuid.UUID, user: User) -> AgentConnection:
    connection = await s.get(
        AgentConnection,
        connection_id,
        with_for_update=True,
        options=[selectinload(AgentConnection.user)],
    )
    if (
        connection is None
        or connection.workspace_id != user.workspace_id
        or connection.revoked_at is not None
    ):
        raise HTTPException(404, "No such connection")
    return connection


@signed_in.patch("/api/agents/connections/{connection_id}", dependencies=[Depends(from_this_app)])
async def update_connection(
    connection_id: uuid.UUID,
    body: ConnectionEdit,
    user: User = Depends(person),
    settings: Settings = Depends(get_settings),
) -> dict:
    """Whether the agent may schedule. It schedules as its person, so only
    they can allow it."""
    async with db.session(settings) as s:
        connection = await _live(s, connection_id, user)
        if connection.user_id != user.id:
            raise HTTPException(
                403, f"This agent acts as {_person(connection.user)['name']}. Only they can change that."
            )
        connection.may_schedule = body.may_schedule
        return _connection(connection, user.id)


@signed_in.delete("/api/agents/connections/{connection_id}", dependencies=[Depends(from_this_app)])
async def revoke_connection(
    connection_id: uuid.UUID,
    user: User = Depends(person),
    settings: Settings = Depends(get_settings),
) -> dict:
    """Anyone on the team can cut an agent off."""
    async with db.session(settings) as s:
        connection = await _live(s, connection_id, user)
        await _close(s, connection.id)
    return {"outcome": "revoked"}
