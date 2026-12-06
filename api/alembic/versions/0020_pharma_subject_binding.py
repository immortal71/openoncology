"""Bind verified pharma access to a stable identity-provider subject.

Revision ID: 0020
Revises: 0019
"""

from alembic import op
import sqlalchemy as sa

revision = "0020"
down_revision = "0019"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("pharma_companies", sa.Column("keycloak_id", sa.String(length=128), nullable=True))
    op.create_unique_constraint("uq_pharma_companies_keycloak_id", "pharma_companies", ["keycloak_id"])


def downgrade() -> None:
    op.drop_constraint("uq_pharma_companies_keycloak_id", "pharma_companies", type_="unique")
    op.drop_column("pharma_companies", "keycloak_id")
