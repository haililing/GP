"""v3 地基：统一发现（finding）、任务质量结论、检查器与门禁配置。

与 P0–P2 的关系：不改变既有的执行语义（CaseResult 仍是功能判定），
新增的是与它并列的第二个结论维度。quality_status 为空表示"该任务产生前还没有质量结论"，
不使用默认值冒充 PASS。
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import mysql

revision = "m20261203_finding"
down_revision = "g20261129_p6"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "finding",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("created_at", mysql.DATETIME(fsp=6), nullable=False),
        sa.Column("project_id", sa.Integer(), sa.ForeignKey("project.id"), nullable=False),
        sa.Column("task_id", sa.Integer(), sa.ForeignKey("task.id"), nullable=False),
        sa.Column("case_id", sa.Integer(), sa.ForeignKey("test_case.id"), nullable=True),
        sa.Column("case_result_id", sa.Integer(), sa.ForeignKey("case_result.id"), nullable=True),
        sa.Column("step_result_id", sa.Integer(), sa.ForeignKey("step_result.id"), nullable=True),
        sa.Column("dimension", sa.String(16), nullable=False),
        sa.Column("rule_id", sa.String(96), nullable=False),
        sa.Column("severity", sa.String(8), nullable=False),
        sa.Column("target_key", sa.String(190), nullable=False),
        sa.Column("fingerprint", sa.String(32), nullable=False),
        sa.Column("status", sa.String(10), nullable=False),
        sa.Column("title", sa.String(200), nullable=False),
        sa.Column("detail", sa.JSON(), nullable=False),
        sa.Column("occurrences", sa.Integer(), nullable=False),
        sa.Column("first_seen_at", mysql.DATETIME(fsp=6), nullable=False),
        sa.Column("last_seen_at", mysql.DATETIME(fsp=6), nullable=False),
        sa.Column("defect_id", sa.Integer(), nullable=True),
        sa.UniqueConstraint("task_id", "fingerprint", name="uq_finding_task_fingerprint"),
    )
    op.create_index("ix_finding_created_at", "finding", ["created_at"])
    op.create_index("ix_finding_project_id", "finding", ["project_id"])
    op.create_index("ix_finding_task_id", "finding", ["task_id"])
    op.create_index("ix_finding_status", "finding", ["status"])
    op.create_index("ix_finding_project_fingerprint", "finding", ["project_id", "fingerprint"])
    op.create_index("ix_finding_project_last_seen", "finding", ["project_id", "last_seen_at"])
    op.create_index("ix_finding_task_dimension", "finding", ["task_id", "dimension", "severity"])

    op.add_column("task", sa.Column("quality_status", sa.String(8), nullable=True))
    op.add_column("task", sa.Column("quality_summary", sa.JSON(), nullable=True))

    # 既有 Profile 行为 NULL，读取侧统一按 `or {}` 合并默认值；不用默认值把"没配"说成"配了"。
    op.add_column("project_profile", sa.Column("quality_gate", sa.JSON(), nullable=True))
    op.add_column("project_profile", sa.Column("inspector_cfg", sa.JSON(), nullable=True))


def downgrade():
    op.drop_column("project_profile", "inspector_cfg")
    op.drop_column("project_profile", "quality_gate")
    op.drop_column("task", "quality_summary")
    op.drop_column("task", "quality_status")
    op.drop_index("ix_finding_task_dimension", table_name="finding")
    op.drop_index("ix_finding_project_last_seen", table_name="finding")
    op.drop_index("ix_finding_project_fingerprint", table_name="finding")
    op.drop_index("ix_finding_status", table_name="finding")
    op.drop_index("ix_finding_task_id", table_name="finding")
    op.drop_index("ix_finding_project_id", table_name="finding")
    op.drop_index("ix_finding_created_at", table_name="finding")
    op.drop_table("finding")
