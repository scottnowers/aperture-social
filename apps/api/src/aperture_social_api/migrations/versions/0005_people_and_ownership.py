"""People and ownership: a sign-in can belong to another person's profile, an
account can be one person's own, and the log records which sign-in acted.

Revision ID: 0005
Revises: 0004
"""

import sqlalchemy as sa
from alembic import op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("users", sa.Column("person_id", sa.Uuid(), sa.ForeignKey("users.id")))
    op.add_column("accounts", sa.Column("owner_id", sa.Uuid(), sa.ForeignKey("users.id")))
    op.add_column("activity", sa.Column("via", sa.String(320)))


def downgrade() -> None:
    op.drop_column("activity", "via")
    op.drop_column("accounts", "owner_id")
    op.drop_column("users", "person_id")
