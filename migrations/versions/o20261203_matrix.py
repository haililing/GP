"""执行矩阵：一个用例可以在多组 (浏览器 × 视口) 下各跑一次。

矩阵在提交时展开成多条 TaskCase，与"数据集一行一次执行""重复 N 轮"是同一套展开机制——
所以它不引入新的执行语义，只是把"跑几次"的维度从两个变成四个。
"""

from alembic import op
import sqlalchemy as sa

revision = "o20261203_matrix"
down_revision = "n20261203_visual"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("task", sa.Column("matrix", sa.JSON(), nullable=True))
    for table in ("task_case", "case_result"):
        op.add_column(
            table, sa.Column("browser", sa.String(16), nullable=False, server_default="chromium")
        )
        op.add_column(
            table, sa.Column("viewport", sa.String(16), nullable=False, server_default="1440x900")
        )


def downgrade():
    for table in ("task_case", "case_result"):
        op.drop_column(table, "viewport")
        op.drop_column(table, "browser")
    op.drop_column("task", "matrix")
