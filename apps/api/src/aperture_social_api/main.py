"""Entrypoint. ROLE picks the surface: "app" is the API the web service calls
for a signed-in person, "worker" serves Cloud Scheduler and Cloud Tasks
(internal ingress only), and "agents" is the public address other Claude
clients connect to. The pages themselves live in apps/web."""

import json
import logging
import uuid
from contextlib import asynccontextmanager
from urllib.parse import urlsplit

from fastapi import FastAPI
from pydantic import BaseModel

from . import __version__, api, db, links, partners, planning, publishing
from .agents import oauth
from .config import Settings, get_settings

log = logging.getLogger("uvicorn.error")


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    agents = _agents_app(settings) if settings.role == "agents" else None

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        if agents is None:
            yield
        else:
            # A mounted app's own startup is not run for it.
            async with agents.router.lifespan_context(agents):
                yield
        await db.close()

    app = FastAPI(
        title="Aperture Social",
        version=__version__,
        lifespan=lifespan,
        # The public service describes itself to agents, not to browsers.
        **(
            {"docs_url": None, "redoc_url": None, "openapi_url": None}
            if agents or settings.role == "links"
            else {}
        ),
    )
    app.dependency_overrides[get_settings] = lambda: settings

    @app.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "ok", "role": settings.role, "version": __version__}

    if settings.role == "worker":
        _worker_routes(app, settings)
    elif settings.role == "links":
        # The redirect behind short links, and nothing else.
        app.include_router(links.public)
    elif agents is not None:
        # Sign-in for agents, then the MCP endpoint itself. Nothing of /api.
        app.include_router(oauth.public)
        app.mount("/", agents)
    else:
        app.include_router(api.router)
        app.include_router(planning.router)
        app.include_router(oauth.signed_in)
        app.include_router(links.signed_in)
        app.include_router(partners.router)
    return app


def _agents_app(settings: Settings):
    """The MCP endpoint at /mcp, and the document that tells a client where to
    sign in. Stateless: any instance can answer any request."""
    from mcp.server.transport_security import TransportSecuritySettings

    from .agents import tools

    if not settings.agents_url:
        raise RuntimeError("ROLE=agents needs AGENTS_URL, the public address of this service")
    host = urlsplit(settings.agents_url).netloc
    return tools.build(settings).streamable_http_app(
        streamable_http_path="/mcp",
        json_response=True,
        stateless_http=True,
        # Only our own name is answered to. Clients are other servers and
        # programs, which send no Origin.
        transport_security=TransportSecuritySettings(
            enable_dns_rebinding_protection=True, allowed_hosts=[host], allowed_origins=[]
        ),
    )


class PublishTask(BaseModel):
    target_id: uuid.UUID


def _worker_routes(app: FastAPI, settings: Settings) -> None:
    # Cloud Run IAM admits only the invoker identity; nothing else can reach these.

    @app.post("/internal/tick")
    async def tick() -> dict[str, object]:
        try:
            result: dict[str, object] = {"tick": "ok", **await publishing.tick(settings)}
            await oauth.purge(settings)
            await links.tidy(settings)
        except Exception as exc:  # noqa: BLE001 - a failed tick must not page; the next one retries
            log.exception("tick failed")
            result = {"tick": "failed", "error": f"{type(exc).__name__}: {exc}"}
        if result.get("queued") or result.get("reconciled") or result["tick"] != "ok":
            log.info("tick %s", json.dumps(result))
        return result

    @app.post("/internal/publish")
    async def publish(task: PublishTask) -> dict[str, str]:
        # Always 200: the outcome is recorded on the target, and Cloud Tasks
        # must never deliver the same publish twice.
        try:
            status = await publishing.publish(settings, task.target_id)
        except Exception as exc:  # noqa: BLE001
            log.exception("publish %s failed", task.target_id)
            status = f"error: {type(exc).__name__}"
        log.info("publish %s", json.dumps({"target": str(task.target_id), "status": status}))
        return {"status": status}


app = create_app()
