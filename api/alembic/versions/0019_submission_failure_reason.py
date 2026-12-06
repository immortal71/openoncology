"""Record why a submission failed.

A worker that raised left the submission in whatever state it had reached, or
set it to failed with nothing to say why, and the progress page polled forever
or showed an unexplained stop. This column carries a short, fixed, user-facing
sentence chosen by the worker stage that failed. It never holds exception text:
that can carry file paths, credentials from a connection string, or patient
data, and it belongs in the worker logs.

Nullable, no backfill. Null means the submission has not failed, or failed
before this column existed and no reason was recorded.

Revision ID: 0019
Revises: 0018
Create Date: 2026-12-05
"""

import sqlalchemy as sa
from alembic import op

revision = "0019"
down_revision = "0018"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "submissions",
        sa.Column("failure_reason", sa.String(length=255), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("submissions", "failure_reason")
