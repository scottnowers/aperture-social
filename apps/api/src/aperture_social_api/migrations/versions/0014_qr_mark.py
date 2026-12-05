"""A team can put its own mark in the middle of its QR codes.

Revision ID: 0014
Revises: 0013
"""

import sqlalchemy as sa
from alembic import op

revision = "0014"
down_revision = "0013"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("workspaces", sa.Column("qr_mark", sa.Text(), server_default="", nullable=False))
    op.add_column("workspaces", sa.Column("qr_mark_size", sa.Float(), server_default="0.24", nullable=False))
    op.add_column(
        "workspaces", sa.Column("qr_mark_pad", sa.String(10), server_default="round", nullable=False)
    )


def downgrade() -> None:
    op.drop_column("workspaces", "qr_mark_pad")
    op.drop_column("workspaces", "qr_mark_size")
    op.drop_column("workspaces", "qr_mark")
