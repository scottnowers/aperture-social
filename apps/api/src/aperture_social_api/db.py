"""Postgres. In the cloud: the Cloud SQL Python Connector with IAM auth over the
private IP, no passwords. Locally and in tests: DATABASE_URL. The engine is
created on first use so the app starts without a database."""

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import asyncpg
from google.cloud.sql.connector import Connector, IPTypes
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, create_async_engine
from sqlalchemy.pool import NullPool

from .config import Settings

_engine: AsyncEngine | None = None
_connector: Connector | None = None


def build_engine(settings: Settings, *, password: str | None = None) -> AsyncEngine:
    """Engine for the configured database. `password` logs in as a built-in
    user (the one-off bootstrap); otherwise the login is IAM-authenticated."""
    global _connector
    if settings.database_url:
        # NullPool: tests run each client on its own event loop.
        return create_async_engine(settings.database_url, poolclass=NullPool)
    if not settings.instance_connection_name:
        raise RuntimeError("No database is configured")

    # Bound to the serving loop: without loop= the connector starts its own
    # background loop and connect_async refuses to run on ours.
    _connector = Connector(loop=asyncio.get_running_loop(), refresh_strategy="lazy")
    connector = _connector

    async def connect() -> asyncpg.Connection:
        login = (
            {"user": "postgres", "password": password}
            if password
            else {"user": settings.db_user, "enable_iam_auth": True}
        )
        return await connector.connect_async(
            settings.instance_connection_name,
            "asyncpg",
            db=settings.db_name,
            ip_type=IPTypes[settings.instance_ip_type],
            **login,
        )

    return create_async_engine(
        "postgresql+asyncpg://",
        async_creator=connect,
        pool_size=2,  # db-f1-micro allows about 25 connections in total
        max_overflow=2,
        pool_pre_ping=True,
    )


async def get_engine(settings: Settings) -> AsyncEngine:
    global _engine
    if _engine is None:
        _engine = build_engine(settings)
    return _engine


@asynccontextmanager
async def session(settings: Settings) -> AsyncIterator[AsyncSession]:
    """One transaction: commits on success, rolls back on error."""
    engine = await get_engine(settings)
    async with AsyncSession(engine, expire_on_commit=False) as s, s.begin():
        yield s


async def check(settings: Settings) -> dict[str, str]:
    """Connect and report who we are. Used by the status panel and the tick."""
    engine = await get_engine(settings)
    async with engine.connect() as conn:
        row = (
            await conn.execute(
                text("select current_user, current_database(), current_setting('server_version')")
            )
        ).one()
        migrated = (
            await conn.execute(text("select to_regclass('public.alembic_version') is not null"))
        ).scalar_one()
    return {
        "user": row[0],
        "database": row[1],
        "version": row[2],
        "schema": "installed" if migrated else "not installed",
    }


async def close() -> None:
    global _engine, _connector
    if _engine is not None:
        await _engine.dispose()
        _engine = None
    if _connector is not None:
        await _connector.close_async()
        _connector = None
