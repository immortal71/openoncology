"""Record the assigned reviewer, decision and review time.

Revision ID: 0021
Revises: 0020
"""

from alembic import op
import sqlalchemy as sa

revision = "0021"
down_revision = "0020"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("results", sa.Column("oncologist_assigned_at", sa.DateTime(), nullable=True))
    op.add_column("results", sa.Column("oncologist_approved", sa.Boolean(), nullable=True))
    op.add_column("results", sa.Column("oncologist_reviewed_at", sa.DateTime(), nullable=True))


def downgrade() -> None:
    op.drop_column("results", "oncologist_reviewed_at")
    op.drop_column("results", "oncologist_approved")
    op.drop_column("results", "oncologist_assigned_at")
