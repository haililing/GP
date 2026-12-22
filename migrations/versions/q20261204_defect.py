"""缺陷工单闭环：从发现立项、状态流转、回归自动验证。"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import mysql

revision = "q20261204_defect"
down_revision = "p20261203_perf"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "defect",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("created_at", mysql.DATETIME(fsp=6), nullable=False),
        sa.Column("project_id", sa.Integer(), sa.ForeignKey("project.id"), nullable=False),
        sa.Column("code", sa.String(16), nullable=False),
        sa.Column("title", sa.String(200), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("dimension", sa.String(16), nullable=False),
        sa.Column("severity", sa.String(8), nullable=False),
        sa.Column("status", sa.String(12), nullable=False),
        sa.Column("fingerprint", sa.String(32), nullable=False),
        sa.Column("source_finding_id", sa.Integer(), sa.ForeignKey("finding.id"), nullable=True),
        sa.Column("case_id", sa.Integer(), sa.ForeignKey("test_case.id"), nullable=True),
        sa.Column("assignee_id", sa.Integer(), sa.ForeignKey("user.id"), nullable=True),
        sa.Column("created_by", sa.Integer(), sa.ForeignKey("user.id"), nullable=False),
        sa.Column("confirmed_at", mysql.DATETIME(fsp=6), nullable=True),
        sa.Column("fixed_at", mysql.DATETIME(fsp=6), nullable=True),
        sa.Column("verified_at", mysql.DATETIME(fsp=6), nullable=True),
        sa.Column("closed_at", mysql.DATETIME(fsp=6), nullable=True),
        sa.Column("verified_task_id", sa.Integer(), sa.ForeignKey("task.id"), nullable=True),
        sa.UniqueConstraint("project_id", "code", name="uq_defect_code"),
    )
    op.create_index("ix_defect_created_at", "defect", ["created_at"])
    op.create_index("ix_defect_project_id", "defect", ["project_id"])
    op.create_index("ix_defect_status", "defect", ["status"])
    op.create_index("ix_defect_project_status", "defect", ["project_id", "status"])
    op.create_index("ix_defect_fingerprint", "defect", ["project_id", "fingerprint"])


def downgrade():
    op.drop_index("ix_defect_fingerprint", table_name="defect")
    op.drop_index("ix_defect_project_status", table_name="defect")
    op.drop_index("ix_defect_status", table_name="defect")
    op.drop_index("ix_defect_project_id", table_name="defect")
    op.drop_index("ix_defect_created_at", table_name="defect")
    op.drop_table("defect")
