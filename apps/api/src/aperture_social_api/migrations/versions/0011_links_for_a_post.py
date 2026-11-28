"""A measured link can belong to one post: the QR code on a flyer, say.

Revision ID: 0011
Revises: 0010
"""

import sqlalchemy as sa
from alembic import op

revision = "0011"
down_revision = "0010"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "links", sa.Column("post_id", sa.Uuid(), sa.ForeignKey("posts.id", ondelete="SET NULL"))
    )
    op.create_index("ix_links_post", "links", ["post_id"])


def downgrade() -> None:
    op.drop_index("ix_links_post", "links")
    op.drop_column("links", "post_id")
