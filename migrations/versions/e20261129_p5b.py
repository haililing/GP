"""P5b：用例声明 mutates 与场景快照。"""

from alembic import op
import sqlalchemy as sa

revision = "e20261129_p5b"
down_revision = "d20261129_p5"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "test_case", sa.Column("mutates", sa.Boolean(), nullable=False, server_default=sa.text("0"))
    )
    op.add_column("test_case", sa.Column("snapshot_code", sa.String(64), nullable=True))


def downgrade():
    op.drop_column("test_case", "snapshot_code")
    op.drop_column("test_case", "mutates")
