"""Partners: who a campaign asks to pass its content on, and what they posted.

Revision ID: 0012
Revises: 0011
"""

import sqlalchemy as sa
from alembic import op

revision = "0012"
down_revision = "0011"
branch_labels = None
depends_on = None


def _common() -> list[sa.Column]:
    return [
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("workspace_id", sa.Uuid(), sa.ForeignKey("workspaces.id"), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
    ]


def upgrade() -> None:
    op.create_table(
        "partners",
        *_common(),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("slug", sa.String(80), nullable=False),
        sa.Column("notes", sa.Text(), nullable=False, server_default=""),
        sa.Column("created_by", sa.Uuid(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("archived_at", sa.DateTime(timezone=True)),
        sa.UniqueConstraint("workspace_id", "slug"),
    )
    op.create_table(
        "partner_channels",
        *_common(),
        sa.Column(
            "partner_id", sa.Uuid(), sa.ForeignKey("partners.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column("platform", sa.String(20), nullable=False),
        sa.Column("service_url", sa.String(300), nullable=False),
        sa.Column("handle", sa.String(300), nullable=False),
        sa.UniqueConstraint("partner_id", "platform", "service_url", "handle"),
    )
    op.create_table(
        "asks",
        *_common(),
        sa.Column(
            "campaign_id", sa.Uuid(), sa.ForeignKey("campaigns.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column("partner_id", sa.Uuid(), sa.ForeignKey("partners.id"), nullable=False),
        sa.Column("post_id", sa.Uuid(), sa.ForeignKey("posts.id", ondelete="SET NULL")),
        sa.Column("kind", sa.String(20), nullable=False, server_default="repost"),
        sa.Column("note", sa.String(500), nullable=False, server_default=""),
        sa.Column("status", sa.String(20), nullable=False, server_default="to_ask"),
        sa.Column("owner_id", sa.Uuid(), sa.ForeignKey("users.id")),
        sa.Column("due_on", sa.Date()),
        sa.Column("created_by", sa.Uuid(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("asked_at", sa.DateTime(timezone=True)),
        sa.Column("done_at", sa.DateTime(timezone=True)),
    )
    op.create_index("ix_asks_campaign", "asks", ["campaign_id"])
    op.create_index("ix_asks_partner", "asks", ["partner_id"])
    op.create_table(
        "engagements",
        *_common(),
        sa.Column("ask_id", sa.Uuid(), sa.ForeignKey("asks.id", ondelete="CASCADE"), nullable=False),
        sa.Column(
            "channel_id", sa.Uuid(), sa.ForeignKey("partner_channels.id", ondelete="SET NULL")
        ),
        sa.Column("platform", sa.String(20), nullable=False),
        sa.Column("url", sa.String(600), nullable=False),
        sa.Column("recorded_by", sa.Uuid(), sa.ForeignKey("users.id"), nullable=False),
        sa.UniqueConstraint("ask_id", "url"),
    )
    op.add_column(
        "links", sa.Column("ask_id", sa.Uuid(), sa.ForeignKey("asks.id", ondelete="SET NULL"))
    )
    op.create_index("ix_links_ask", "links", ["ask_id"])


def downgrade() -> None:
    op.drop_index("ix_links_ask", "links")
    op.drop_column("links", "ask_id")
    op.drop_table("engagements")
    op.drop_index("ix_asks_partner", "asks")
    op.drop_index("ix_asks_campaign", "asks")
    op.drop_table("asks")
    op.drop_table("partner_channels")
    op.drop_table("partners")
