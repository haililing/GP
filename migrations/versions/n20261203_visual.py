"""视觉回归：基线版本、截图稳定化、比对与差异入库。"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import mysql

revision = "n20261203_visual"
down_revision = "m20261203_finding"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "visual_baseline",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("created_at", mysql.DATETIME(fsp=6), nullable=False),
        sa.Column("project_id", sa.Integer(), sa.ForeignKey("project.id"), nullable=False),
        sa.Column("baseline_key", sa.String(190), nullable=False),
        sa.Column("shot_name", sa.String(64), nullable=False),
        sa.Column("page_key", sa.String(96), nullable=True),
        sa.Column("viewport", sa.String(16), nullable=False),
        sa.Column("browser", sa.String(16), nullable=False),
        sa.Column("artifact_id", sa.Integer(), sa.ForeignKey("artifact.id"), nullable=False),
        sa.Column("checksum", sa.String(64), nullable=False),
        sa.Column("width", sa.Integer(), nullable=False),
        sa.Column("height", sa.Integer(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("approved_by", sa.Integer(), sa.ForeignKey("user.id"), nullable=True),
        sa.Column("approved_at", mysql.DATETIME(fsp=6), nullable=True),
        sa.Column("note", sa.String(255), nullable=False, server_default=""),
        sa.UniqueConstraint("project_id", "baseline_key", "version", name="uq_visual_baseline_version"),
    )
    op.create_index("ix_visual_baseline_project_id", "visual_baseline", ["project_id"])
    op.create_index("ix_visual_baseline_lookup", "visual_baseline", ["project_id", "baseline_key"])

    op.create_table(
        "visual_diff",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("created_at", mysql.DATETIME(fsp=6), nullable=False),
        sa.Column("project_id", sa.Integer(), sa.ForeignKey("project.id"), nullable=False),
        sa.Column("task_id", sa.Integer(), sa.ForeignKey("task.id"), nullable=False),
        sa.Column("case_result_id", sa.Integer(), sa.ForeignKey("case_result.id"), nullable=True),
        sa.Column("step_result_id", sa.Integer(), sa.ForeignKey("step_result.id"), nullable=True),
        sa.Column("baseline_id", sa.Integer(), sa.ForeignKey("visual_baseline.id"), nullable=True),
        sa.Column("actual_artifact_id", sa.Integer(), sa.ForeignKey("artifact.id"), nullable=False),
        sa.Column("diff_artifact_id", sa.Integer(), sa.ForeignKey("artifact.id"), nullable=True),
        sa.Column("pixel_total", sa.Integer(), nullable=False),
        sa.Column("pixel_diff", sa.Integer(), nullable=False),
        sa.Column("diff_ratio", sa.Float(), nullable=False),
        sa.Column("max_region_px", sa.Integer(), nullable=False),
        sa.Column("regions", sa.JSON(), nullable=False),
        sa.Column("threshold", sa.Float(), nullable=False),
        sa.Column("passed", sa.Boolean(), nullable=False),
        sa.Column("reason", sa.String(32), nullable=False),
    )
    op.create_index("ix_visual_diff_project_id", "visual_diff", ["project_id"])
    op.create_index("ix_visual_diff_task_id", "visual_diff", ["task_id"])
    op.create_index("ix_visual_diff_task", "visual_diff", ["task_id", "case_result_id"])


def downgrade():
    op.drop_index("ix_visual_diff_task", table_name="visual_diff")
    op.drop_index("ix_visual_diff_task_id", table_name="visual_diff")
    op.drop_index("ix_visual_diff_project_id", table_name="visual_diff")
    op.drop_table("visual_diff")
    op.drop_index("ix_visual_baseline_lookup", table_name="visual_baseline")
    op.drop_index("ix_visual_baseline_project_id", table_name="visual_baseline")
    op.drop_table("visual_baseline")
