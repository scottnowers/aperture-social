"""Alembic environment. Runs as the DBA identity, through the same engine
factory as the app (IAM auth in the cloud, DATABASE_URL locally)."""

import asyncio

from alembic import context
from sqlalchemy.engine import Connection

from aperture_social_api import db
from aperture_social_api.config import get_settings
from aperture_social_api.models import Base


def _run(connection: Connection) -> None:
    context.configure(connection=connection, target_metadata=Base.metadata, compare_type=True)
    with context.begin_transaction():
        context.run_migrations()


async def _online() -> None:
    engine = db.build_engine(get_settings())
    try:
        async with engine.connect() as connection:
            await connection.run_sync(_run)
            await connection.commit()
    finally:
        await engine.dispose()
        await db.close()


if context.is_offline_mode():
    context.configure(url="postgresql+asyncpg://", target_metadata=Base.metadata, literal_binds=True)
    with context.begin_transaction():
        context.run_migrations()
else:
    asyncio.run(_online())
