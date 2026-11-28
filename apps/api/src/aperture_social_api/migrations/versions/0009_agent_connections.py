"""Agent connections: another Claude connects by URL and acts as the person
who approved it. And the team's voice: standing guidance for whoever writes.

Revision ID: 0009
Revises: 0008
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None


def _created() -> sa.Column:
    return sa.Column(
        "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
    )


def _when(name: str, nullable: bool = True) -> sa.Column:
    return sa.Column(name, sa.DateTime(timezone=True), nullable=nullable)


def upgrade() -> None:
    op.add_column("workspaces", sa.Column("voice", sa.Text(), nullable=False, server_default=""))
    op.add_column("workspaces", _when("voice_updated_at"))
    op.add_column(
        "workspaces", sa.Column("voice_updated_by", sa.Uuid(), sa.ForeignKey("users.id"))
    )
    op.create_table(
        "agent_clients",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("name", sa.String(200), nullable=False, server_default=""),
        sa.Column("redirect_uris", postgresql.JSONB(), nullable=False),
        _created(),
    )
    op.create_table(
        "agent_connections",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("workspace_id", sa.Uuid(), sa.ForeignKey("workspaces.id"), nullable=False),
        sa.Column("client_id", sa.Uuid(), sa.ForeignKey("agent_clients.id"), nullable=False),
        sa.Column("user_id", sa.Uuid(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("may_schedule", sa.Boolean(), nullable=False, server_default="false"),
        _created(),
        _when("last_used_at"),
        _when("revoked_at"),
    )
    op.create_table(
        "agent_requests",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("client_id", sa.Uuid(), sa.ForeignKey("agent_clients.id"), nullable=False),
        sa.Column("redirect_uri", sa.String(600), nullable=False),
        sa.Column("state", sa.Text()),
        sa.Column("code_challenge", sa.String(128), nullable=False),
        _created(),
        _when("expires_at", nullable=False),
        sa.Column("code_hash", sa.String(64), unique=True),
        sa.Column(
            "connection_id", sa.Uuid(), sa.ForeignKey("agent_connections.id", ondelete="CASCADE")
        ),
        _when("closed_at"),
    )
    op.create_table(
        "agent_tokens",
        sa.Column("hash", sa.String(64), primary_key=True),
        sa.Column(
            "connection_id",
            sa.Uuid(),
            sa.ForeignKey("agent_connections.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("kind", sa.String(10), nullable=False),
        _when("expires_at", nullable=False),
        _when("used_at"),
        _created(),
    )
    op.create_index("ix_agent_tokens_connection", "agent_tokens", ["connection_id"])


def downgrade() -> None:
    op.drop_table("agent_tokens")
    op.drop_table("agent_requests")
    op.drop_table("agent_connections")
    op.drop_table("agent_clients")
    op.drop_column("workspaces", "voice_updated_by")
    op.drop_column("workspaces", "voice_updated_at")
    op.drop_column("workspaces", "voice")
