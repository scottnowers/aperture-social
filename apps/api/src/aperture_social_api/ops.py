"""Operator commands, run as Cloud Run jobs under the DBA identity.

  python -m aperture_social_api.ops bootstrap   once per install
  python -m aperture_social_api.ops migrate     each release
"""

import asyncio
import base64
import os
import re
import sys
from importlib import resources

import google.auth
import httpx
from alembic import command
from alembic.config import Config
from google.auth.transport import requests as google_requests
from sqlalchemy import text

from . import db
from .config import Settings, get_settings

_IDENTIFIER = re.compile(r"^[A-Za-z0-9_@.\-]{1,63}$")


def _quoted(name: str) -> str:
    """Role and database names go into DDL, which cannot take parameters."""
    if not _IDENTIFIER.match(name):
        raise ValueError(f"Unsafe identifier: {name!r}")
    return '"' + name + '"'


def bootstrap_statements(settings: Settings, dba: str, runtime_users: list[str]) -> list[str]:
    """What the built-in postgres user must grant once, because nobody else can.

    - the DBA identity may create objects in this database (migrations)
    - one runtime role per database holds data access; the app and worker join it
    - nobody else may connect to this database
    """
    database, role = _quoted(settings.db_name), _quoted(settings.runtime_role)
    statements = [
        f"DO $$ BEGIN CREATE ROLE {role} NOLOGIN; "
        "EXCEPTION WHEN duplicate_object THEN NULL; END $$",
        f"GRANT CONNECT, CREATE, TEMPORARY ON DATABASE {database} TO {_quoted(dba)}",
        f"GRANT ALL ON SCHEMA public TO {_quoted(dba)}",
        f"REVOKE ALL ON DATABASE {database} FROM PUBLIC",
        f"GRANT CONNECT ON DATABASE {database} TO {role}",
        f"GRANT USAGE ON SCHEMA public TO {role}",
    ]
    statements += [f"GRANT {role} TO {_quoted(user)}" for user in runtime_users]
    return statements


def _read_secret(secret: str) -> str:
    """Latest version of a Secret Manager secret (projects/*/secrets/*)."""
    credentials, _ = google.auth.default(scopes=["https://www.googleapis.com/auth/cloud-platform"])
    credentials.refresh(google_requests.Request())
    response = httpx.get(
        f"https://secretmanager.googleapis.com/v1/{secret}/versions/latest:access",
        headers={"Authorization": f"Bearer {credentials.token}"},
        timeout=20,
    )
    response.raise_for_status()
    return base64.b64decode(response.json()["payload"]["data"]).decode().strip()


async def bootstrap(settings: Settings) -> None:
    password = os.environ.get("DB_BOOTSTRAP_PASSWORD") or _read_secret(os.environ["DB_BOOTSTRAP_SECRET"])
    runtime_users = [u for u in os.environ["RUNTIME_DB_USERS"].split(",") if u]
    engine = db.build_engine(settings, password=password)
    try:
        async with engine.begin() as conn:
            for statement in bootstrap_statements(settings, settings.db_user, runtime_users):
                await conn.execute(text(statement))
    finally:
        await engine.dispose()
        await db.close()
    print(f"bootstrap: grants applied to {settings.db_name} for {settings.db_user} and {runtime_users}")


def alembic_config() -> Config:
    config = Config()
    config.set_main_option("script_location", str(resources.files(__package__) / "migrations"))
    return config


def migrate() -> None:
    command.upgrade(alembic_config(), "head")
    print("migrate: schema is at head")


def main() -> None:
    action = sys.argv[1] if len(sys.argv) > 1 else ""
    if action == "bootstrap":
        asyncio.run(bootstrap(get_settings()))
    elif action == "migrate":
        migrate()
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main()
