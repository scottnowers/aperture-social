"""Initial schema: workspaces, users, accounts, posts and their targets.

Revision ID: 0001
Revises:
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from aperture_social_api.config import get_settings
from aperture_social_api.models import DEFAULT_WORKSPACE

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def _id() -> sa.Column:
    return sa.Column("id", sa.Uuid(), primary_key=True)


def _workspace() -> sa.Column:
    return sa.Column("workspace_id", sa.Uuid(), sa.ForeignKey("workspaces.id"), nullable=False)


def _created(name: str = "created_at") -> sa.Column:
    return sa.Column(name, sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False)


def upgrade() -> None:
    # Everything this identity creates from now on is usable by the runtime
    # role. The role exists once scripts/db-bootstrap.sh has run; locally and
    # in tests there is no such role and the owner does everything.
    role = get_settings().runtime_role
    bind = op.get_bind()
    if bind.scalar(sa.text("select 1 from pg_roles where rolname = :r"), {"r": role}):
        op.execute(
            f'ALTER DEFAULT PRIVILEGES IN SCHEMA public '
            f'GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO "{role}"'
        )

    workspaces = op.create_table(
        "workspaces",
        _id(),
        sa.Column("name", sa.String(200), nullable=False),
        _created(),
    )
    op.bulk_insert(workspaces, [{"id": DEFAULT_WORKSPACE, "name": "Default"}])

    op.create_table(
        "users",
        _id(),
        _workspace(),
        sa.Column("email", sa.String(320), nullable=False),
        _created(),
        _created("last_seen_at"),
        sa.UniqueConstraint("workspace_id", "email"),
    )

    op.create_table(
        "mastodon_apps",
        _id(),
        _workspace(),
        sa.Column("instance_url", sa.String(300), nullable=False),
        sa.Column("client_id", sa.String(300), nullable=False),
        sa.Column("client_secret_enc", sa.LargeBinary(), nullable=False),
        _created(),
        sa.UniqueConstraint("workspace_id", "instance_url"),
    )

    op.create_table(
        "oauth_states",
        sa.Column("state", sa.String(64), primary_key=True),
        _workspace(),
        sa.Column("user_id", sa.Uuid(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("platform", sa.String(20), nullable=False),
        sa.Column("payload", postgresql.JSONB(), nullable=False),
        _created(),
    )

    op.create_table(
        "accounts",
        _id(),
        _workspace(),
        sa.Column("platform", sa.String(20), nullable=False),
        sa.Column("service_url", sa.String(300), nullable=False),
        sa.Column("remote_id", sa.String(300), nullable=False),
        sa.Column("handle", sa.String(300), nullable=False),
        sa.Column("display_name", sa.String(300), nullable=False, server_default=""),
        sa.Column("credentials_enc", sa.LargeBinary(), nullable=False),
        sa.Column("status", sa.String(20), nullable=False, server_default="active"),
        sa.Column("created_by", sa.Uuid(), sa.ForeignKey("users.id"), nullable=False),
        _created(),
        _created("updated_at"),
        sa.UniqueConstraint("workspace_id", "platform", "service_url", "remote_id"),
    )

    op.create_table(
        "posts",
        _id(),
        _workspace(),
        sa.Column("author_id", sa.Uuid(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("scheduled_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("status", sa.String(20), nullable=False, server_default="scheduled"),
        _created(),
    )
    op.create_index("ix_posts_due", "posts", ["status", "scheduled_at"])

    op.create_table(
        "post_targets",
        _id(),
        _workspace(),
        sa.Column(
            "post_id", sa.Uuid(), sa.ForeignKey("posts.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column("account_id", sa.Uuid(), sa.ForeignKey("accounts.id"), nullable=False),
        sa.Column("status", sa.String(20), nullable=False, server_default="pending"),
        sa.Column("idempotency_key", sa.String(64), nullable=False),
        sa.Column("remote_id", sa.String(300)),
        sa.Column("remote_url", sa.String(600)),
        sa.Column("error", sa.Text()),
        sa.Column("queued_at", sa.DateTime(timezone=True)),
        sa.Column("attempted_at", sa.DateTime(timezone=True)),
        sa.Column("published_at", sa.DateTime(timezone=True)),
        _created(),
        sa.UniqueConstraint("post_id", "account_id"),
    )
    op.create_index("ix_post_targets_status", "post_targets", ["status", "attempted_at"])


def downgrade() -> None:
    for table in (
        "post_targets",
        "posts",
        "accounts",
        "oauth_states",
        "mastodon_apps",
        "users",
        "workspaces",
    ):
        op.drop_table(table)
