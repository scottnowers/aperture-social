"""The official identity: one sign-in can be marked as the organisation itself,
the identity its official channels belong to.

Revision ID: 0006
Revises: 0005
"""

import sqlalchemy as sa
from alembic import op

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "users", sa.Column("official", sa.Boolean(), nullable=False, server_default="false")
    )
    op.create_index(
        "users_one_official",
        "users",
        ["workspace_id"],
        unique=True,
        postgresql_where=sa.text("official"),
    )


def downgrade() -> None:
    op.drop_index("users_one_official", table_name="users")
    op.drop_column("users", "official")
