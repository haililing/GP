"""P1 templates and queryable system audit, preserving all previous execution facts."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import mysql

revision = "f20261102_p1"
down_revision = "e20261102_probe"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "step_template",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("created_at", mysql.DATETIME(fsp=6), nullable=False),
        sa.Column("project_id", sa.Integer(), sa.ForeignKey("project.id"), nullable=False),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("steps", sa.JSON(), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False),
    )
    op.create_index("ix_step_template_project_id", "step_template", ["project_id"])
    op.create_index("ix_step_template_created_at", "step_template", ["created_at"])
    op.add_column("run_log", sa.Column("source", sa.String(20), nullable=False, server_default="WORKER"))
    op.add_column("run_log", sa.Column("actor_id", sa.Integer(), nullable=True))
    op.create_foreign_key("fk_run_log_actor", "run_log", "user", ["actor_id"], ["id"])
    op.create_index("ix_run_log_source", "run_log", ["source"])
    op.create_index("ix_run_log_actor_id", "run_log", ["actor_id"])
    op.execute("UPDATE run_log SET source='API' WHERE event='TASK_SUBMITTED'")
    op.create_index("ix_task_status_created", "task", ["status", "created_at"])
    op.create_index("ix_task_case_case_id", "task_case", ["case_id"])


def downgrade():
    op.drop_index("ix_task_case_case_id", table_name="task_case")
    op.drop_index("ix_task_status_created", table_name="task")
    op.drop_index("ix_run_log_actor_id", table_name="run_log")
    op.drop_index("ix_run_log_source", table_name="run_log")
    op.drop_constraint("fk_run_log_actor", "run_log", type_="foreignkey")
    op.drop_column("run_log", "actor_id")
    op.drop_column("run_log", "source")
    op.drop_table("step_template")
