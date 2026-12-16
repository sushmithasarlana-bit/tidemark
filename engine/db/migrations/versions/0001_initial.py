"""initial schema

Revision ID: 0001
Revises:
"""
from alembic import op

from engine.db.models import Base

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    # The pilot's first migration materialises the full schema from the models at this commit.
    # Any later change MUST be an explicit, hand-written migration (see docs/DECISIONS.md D-03).
    Base.metadata.create_all(bind=op.get_bind())


def downgrade() -> None:
    Base.metadata.drop_all(bind=op.get_bind())
