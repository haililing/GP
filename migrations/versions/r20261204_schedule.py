"""定时回归：任意间隔触发，且绝不重叠。"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import mysql

revision = "r20261204_schedule"
down_revision = "q20261204_defect"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "regression_schedule",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("created_at", mysql.DATETIME(fsp=6), nullable=False),
        sa.Column("project_id", sa.Integer(), sa.ForeignKey("project.id"), nullable=False),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("case_ids", db_json(), nullable=False),
        sa.Column("viewports", db_json(), nullable=False),
        sa.Column("repeat_count", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("interval_seconds", sa.Integer(), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.text("1")),
        sa.Column("next_run_at", mysql.DATETIME(fsp=6), nullable=False),
        sa.Column("last_task_id", sa.Integer(), sa.ForeignKey("task.id"), nullable=True),
        sa.Column("last_fired_at", mysql.DATETIME(fsp=6), nullable=True),
        sa.Column("skipped_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("created_by", sa.Integer(), sa.ForeignKey("user.id"), nullable=False),
    )
    op.create_index("ix_schedule_created_at", "regression_schedule", ["created_at"])
    op.create_index("ix_schedule_project_id", "regression_schedule", ["project_id"])
    op.create_index("ix_schedule_due", "regression_schedule", ["enabled", "next_run_at"])

    op.create_table(
        "regression_run",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("created_at", mysql.DATETIME(fsp=6), nullable=False),
        sa.Column(
            "schedule_id",
            sa.Integer(),
            sa.ForeignKey("regression_schedule.id"),
            nullable=False,
        ),
        sa.Column("task_id", sa.Integer(), sa.ForeignKey("task.id"), nullable=True),
        sa.Column("status", sa.String(16), nullable=False, server_default="QUEUED"),
        sa.Column("fired_at", mysql.DATETIME(fsp=6), nullable=False),
        sa.Column("finished_at", mysql.DATETIME(fsp=6), nullable=True),
        sa.Column("open_slot", sa.Integer(), nullable=True),
        sa.Column("trigger", sa.String(16), nullable=False, server_default="SCHEDULED"),
        sa.UniqueConstraint("open_slot", name="uq_regression_open_slot"),
    )
    op.create_index("ix_run_created_at", "regression_run", ["created_at"])
    op.create_index("ix_run_schedule_id", "regression_run", ["schedule_id"])
    op.create_index("ix_run_task_id", "regression_run", ["task_id"])
    op.create_index("ix_run_schedule", "regression_run", ["schedule_id", "id"])


def db_json():
    return sa.JSON()


def downgrade():
    op.drop_index("ix_run_schedule", table_name="regression_run")
    op.drop_index("ix_run_task_id", table_name="regression_run")
    op.drop_index("ix_run_schedule_id", table_name="regression_run")
    op.drop_index("ix_run_created_at", table_name="regression_run")
    op.drop_table("regression_run")
    op.drop_index("ix_schedule_due", table_name="regression_schedule")
    op.drop_index("ix_schedule_project_id", table_name="regression_schedule")
    op.drop_index("ix_schedule_created_at", table_name="regression_schedule")
    op.drop_table("regression_schedule")
