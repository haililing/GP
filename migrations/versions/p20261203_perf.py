"""前端性能：第一次只采样，第二次开始比对。"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import mysql

revision = "p20261203_perf"
down_revision = "o20261203_matrix"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "perf_sample",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("created_at", mysql.DATETIME(fsp=6), nullable=False),
        sa.Column("project_id", sa.Integer(), sa.ForeignKey("project.id"), nullable=False),
        sa.Column("task_id", sa.Integer(), sa.ForeignKey("task.id"), nullable=False),
        sa.Column("case_result_id", sa.Integer(), sa.ForeignKey("case_result.id"), nullable=True),
        sa.Column("step_result_id", sa.Integer(), sa.ForeignKey("step_result.id"), nullable=True),
        sa.Column("page_key", sa.String(96), nullable=False),
        sa.Column("viewport", sa.String(16), nullable=False),
        sa.Column("browser", sa.String(16), nullable=False),
        sa.Column("url_path", sa.String(500), nullable=False),
        sa.Column("ttfb_ms", sa.Float(), nullable=True),
        sa.Column("dom_ms", sa.Float(), nullable=True),
        sa.Column("load_ms", sa.Float(), nullable=True),
        sa.Column("fp_ms", sa.Float(), nullable=True),
        sa.Column("fcp_ms", sa.Float(), nullable=True),
        sa.Column("lcp_ms", sa.Float(), nullable=True),
        sa.Column("cls", sa.Float(), nullable=True),
        sa.Column("tbt_ms", sa.Float(), nullable=True),
        sa.Column("long_tasks", sa.Integer(), nullable=True),
        sa.Column("request_count", sa.Integer(), nullable=True),
        sa.Column("transfer_bytes", sa.Integer(), nullable=True),
    )
    op.create_index("ix_perf_created_at", "perf_sample", ["created_at"])
    op.create_index("ix_perf_project_id", "perf_sample", ["project_id"])
    op.create_index("ix_perf_task_id", "perf_sample", ["task_id"])
    op.create_index("ix_perf_lookup", "perf_sample", ["project_id", "page_key", "viewport", "browser"])
    op.create_index("ix_perf_task", "perf_sample", ["task_id"])


def downgrade():
    op.drop_index("ix_perf_task", table_name="perf_sample")
    op.drop_index("ix_perf_lookup", table_name="perf_sample")
    op.drop_index("ix_perf_task_id", table_name="perf_sample")
    op.drop_index("ix_perf_project_id", table_name="perf_sample")
    op.drop_index("ix_perf_created_at", table_name="perf_sample")
    op.drop_table("perf_sample")
