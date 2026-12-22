"""P2：重复执行（repeat）与 flaky 统计所需的列。"""

from alembic import op
import sqlalchemy as sa

revision = "f20261129_p2"
down_revision = "e20261129_p5b"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "task", sa.Column("repeat_count", sa.Integer(), nullable=False, server_default=sa.text("1"))
    )
    op.add_column(
        "task_case", sa.Column("repeat_no", sa.Integer(), nullable=False, server_default=sa.text("1"))
    )
    op.add_column("case_result", sa.Column("repeat_no", sa.Integer(), nullable=True))


def downgrade():
    op.drop_column("case_result", "repeat_no")
    op.drop_column("task_case", "repeat_no")
    op.drop_column("task", "repeat_count")
