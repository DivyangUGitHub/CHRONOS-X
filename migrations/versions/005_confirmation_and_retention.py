"""recent-confirmation time on sessions, and a marker for expired raw files

Revision ID: 005
Revises: 004
"""

import sqlalchemy as sa
from alembic import op

revision = "005"
down_revision = "004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("sessions", sa.Column("confirmed_at", sa.DateTime(timezone=True),
                                        server_default=sa.func.now(), nullable=False))  # fmt: skip
    op.add_column("imports", sa.Column("raw_deleted_at", sa.DateTime(timezone=True)))


def downgrade() -> None:
    op.drop_column("imports", "raw_deleted_at")
    op.drop_column("sessions", "confirmed_at")
