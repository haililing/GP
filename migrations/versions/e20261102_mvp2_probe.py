"""Persist locator diagnostic observations without changing existing results.

Revision ID: e20261102_probe
Revises: 376aead8d174
"""

from alembic import op
import sqlalchemy as sa

revision = "e20261102_probe"
down_revision = "376aead8d174"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("task", sa.Column("probe_result", sa.JSON(), nullable=True))


def downgrade():
    # Back up first: this removes diagnostic observations, not tasks/evidence.
    op.drop_column("task", "probe_result")
