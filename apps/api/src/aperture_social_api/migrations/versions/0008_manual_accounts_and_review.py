"""Accounts posted to by hand, and reviewing a post after it has gone out.

Revision ID: 0008
Revises: 0007
"""

import sqlalchemy as sa
from alembic import op

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "accounts", sa.Column("manual", sa.Boolean(), nullable=False, server_default="false")
    )
    op.add_column("posts", sa.Column("reviewed_at", sa.DateTime(timezone=True)))
    # Posts that went out before reviews existed are not waiting on anyone.
    op.execute(
        "update posts set reviewed_at = now() "
        "where status in ('published', 'partial', 'failed', 'archived')"
    )


def downgrade() -> None:
    op.drop_column("posts", "reviewed_at")
    op.drop_column("accounts", "manual")
