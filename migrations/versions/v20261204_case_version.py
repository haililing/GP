"""用例版本表：编辑前的冻结快照。

用例可以重写，但"改坏了"必须能退回去。只存历史，当前状态仍在 test_case / test_case_step。
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import mysql

revision = "v20261204_case_version"
down_revision = "u20261204_project_member"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "case_version",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("created_at", mysql.DATETIME(fsp=6), nullable=False),
        sa.Column("project_id", sa.Integer(), sa.ForeignKey("project.id"), nullable=False),
        sa.Column("case_id", sa.Integer(), sa.ForeignKey("test_case.id"), nullable=False),
        sa.Column("reason", sa.String(40), nullable=False),
        sa.Column("created_by", sa.Integer(), sa.ForeignKey("user.id"), nullable=True),
        sa.Column("payload", sa.JSON(), nullable=False),
    )
    op.create_index("ix_case_version_created_at", "case_version", ["created_at"])
    op.create_index("ix_case_version_project_id", "case_version", ["project_id"])
    op.create_index("ix_case_version_case", "case_version", ["case_id", "id"])


def downgrade():
    op.drop_index("ix_case_version_case", table_name="case_version")
    op.drop_index("ix_case_version_project_id", table_name="case_version")
    op.drop_index("ix_case_version_created_at", table_name="case_version")
    op.drop_table("case_version")
