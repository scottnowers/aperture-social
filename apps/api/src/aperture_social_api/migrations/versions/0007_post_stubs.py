"""Post stubs and readiness: a post can be a place held on the plan before it
is written, has someone responsible for it, and can be marked ready.

Revision ID: 0007
Revises: 0006
"""

import sqlalchemy as sa
from alembic import op

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("posts", sa.Column("brief", sa.String(500), nullable=False, server_default=""))
    op.add_column("posts", sa.Column("assignee_id", sa.Uuid(), sa.ForeignKey("users.id")))
    op.add_column("posts", sa.Column("ready_at", sa.DateTime(timezone=True)))


def downgrade() -> None:
    op.drop_column("posts", "ready_at")
    op.drop_column("posts", "assignee_id")
    op.drop_column("posts", "brief")
