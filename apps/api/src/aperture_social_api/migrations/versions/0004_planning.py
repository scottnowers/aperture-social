"""Planning: campaigns, plan items, drafts, comments and the activity log.

Revision ID: 0004
Revises: 0003
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def _id() -> sa.Column:
    return sa.Column("id", sa.Uuid(), primary_key=True)


def _workspace() -> sa.Column:
    return sa.Column("workspace_id", sa.Uuid(), sa.ForeignKey("workspaces.id"), nullable=False)


def _created() -> sa.Column:
    return sa.Column(
        "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
    )


def _user(name: str, nullable: bool = True) -> sa.Column:
    return sa.Column(name, sa.Uuid(), sa.ForeignKey("users.id"), nullable=nullable)


def _campaign() -> sa.Column:
    return sa.Column("campaign_id", sa.Uuid(), sa.ForeignKey("campaigns.id", ondelete="SET NULL"))


def upgrade() -> None:
    op.create_table(
        "campaigns",
        _id(),
        _workspace(),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("slug", sa.String(80), nullable=False),
        sa.Column("color", sa.String(7), nullable=False, server_default="#4EB3E8"),
        sa.Column("status", sa.String(20), nullable=False, server_default="planning"),
        sa.Column("starts_on", sa.Date()),
        sa.Column("ends_on", sa.Date()),
        _user("owner_id"),
        sa.Column("brief", sa.Text(), nullable=False, server_default=""),
        _user("created_by", nullable=False),
        _created(),
        sa.UniqueConstraint("workspace_id", "slug"),
    )

    op.add_column("posts", _campaign())
    # A draft may not have a time yet.
    op.alter_column("posts", "scheduled_at", nullable=True)

    op.create_table(
        "plan_items",
        _id(),
        _workspace(),
        _campaign(),
        sa.Column("kind", sa.String(20), nullable=False, server_default="task"),
        sa.Column("title", sa.String(300), nullable=False),
        sa.Column("notes", sa.Text(), nullable=False, server_default=""),
        sa.Column("status", sa.String(20), nullable=False, server_default="todo"),
        _user("assignee_id"),
        sa.Column("starts_at", sa.DateTime(timezone=True)),
        sa.Column("ends_at", sa.DateTime(timezone=True)),
        sa.Column("place", sa.String(300), nullable=False, server_default=""),
        sa.Column("post_id", sa.Uuid(), sa.ForeignKey("posts.id", ondelete="SET NULL")),
        _user("created_by", nullable=False),
        _created(),
        sa.Column("completed_at", sa.DateTime(timezone=True)),
        _user("completed_by"),
        sa.Column("completed_via", sa.String(20)),
    )
    op.create_index("ix_plan_items_when", "plan_items", ["workspace_id", "starts_at"])

    op.create_table(
        "comments",
        _id(),
        _workspace(),
        sa.Column("subject_type", sa.String(20), nullable=False),
        sa.Column("subject_id", sa.Uuid(), nullable=False),
        _user("author_id", nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("mentions", postgresql.JSONB(), nullable=False, server_default="[]"),
        _created(),
    )
    op.create_index("ix_comments_subject", "comments", ["subject_type", "subject_id", "created_at"])

    op.create_table(
        "activity",
        _id(),
        _workspace(),
        _user("actor_id"),
        _campaign(),
        sa.Column("subject_type", sa.String(20), nullable=False),
        sa.Column("subject_id", sa.Uuid(), nullable=False),
        sa.Column("action", sa.String(40), nullable=False),
        sa.Column("summary", sa.String(400), nullable=False),
        _created(),
    )
    op.create_index("ix_activity_recent", "activity", ["workspace_id", "created_at"])


def downgrade() -> None:
    op.drop_table("activity")
    op.drop_table("comments")
    op.drop_table("plan_items")
    op.drop_column("posts", "campaign_id")
    op.drop_table("campaigns")
