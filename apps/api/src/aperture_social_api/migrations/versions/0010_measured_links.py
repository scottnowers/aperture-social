"""Measured links: short addresses that count who follows them.

Revision ID: 0010
Revises: 0009
"""

import sqlalchemy as sa
from alembic import op

revision = "0010"
down_revision = "0009"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "links",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("workspace_id", sa.Uuid(), sa.ForeignKey("workspaces.id"), nullable=False),
        sa.Column("slug", sa.String(64), nullable=False, unique=True),
        sa.Column("destination", sa.String(2000), nullable=False),
        sa.Column("label", sa.String(200), nullable=False, server_default=""),
        sa.Column("campaign_id", sa.Uuid(), sa.ForeignKey("campaigns.id", ondelete="SET NULL")),
        sa.Column("channel", sa.String(20), nullable=False, server_default=""),
        sa.Column("created_by", sa.Uuid(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("archived_at", sa.DateTime(timezone=True)),
    )
    op.create_table(
        "clicks",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "link_id", sa.Uuid(), sa.ForeignKey("links.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column("at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("referrer_host", sa.String(255), nullable=False, server_default=""),
        sa.Column("device", sa.String(10), nullable=False, server_default=""),
        sa.Column("robot", sa.Boolean(), nullable=False, server_default="false"),
        sa.Column("visitor", sa.String(64), nullable=False, server_default=""),
    )
    op.create_index("ix_clicks_link", "clicks", ["link_id", "at"])
    op.create_table(
        "link_days",
        sa.Column(
            "link_id", sa.Uuid(), sa.ForeignKey("links.id", ondelete="CASCADE"), primary_key=True
        ),
        sa.Column("day", sa.Date(), primary_key=True),
        sa.Column("clicks", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("visitors", sa.Integer(), nullable=False, server_default="0"),
    )
    op.create_table(
        "link_salts",
        sa.Column("day", sa.Date(), primary_key=True),
        sa.Column("salt", sa.String(64), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("link_salts")
    op.drop_table("link_days")
    op.drop_table("clicks")
    op.drop_table("links")
