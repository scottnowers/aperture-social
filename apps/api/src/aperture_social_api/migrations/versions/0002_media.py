"""Images on posts: a media table and a post's optional image.

Revision ID: 0002
Revises: 0001
"""

import sqlalchemy as sa
from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "media",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("workspace_id", sa.Uuid(), sa.ForeignKey("workspaces.id"), nullable=False),
        sa.Column("object_name", sa.String(300), nullable=False),
        sa.Column("content_type", sa.String(50), nullable=False),
        sa.Column("size", sa.Integer(), nullable=False),
        sa.Column("created_by", sa.Uuid(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
    )
    op.add_column("posts", sa.Column("media_id", sa.Uuid(), sa.ForeignKey("media.id")))
    op.add_column(
        "posts", sa.Column("media_alt", sa.String(1000), nullable=False, server_default="")
    )


def downgrade() -> None:
    op.drop_column("posts", "media_alt")
    op.drop_column("posts", "media_id")
    op.drop_table("media")
