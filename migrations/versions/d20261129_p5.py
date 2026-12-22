"""P5：环境注册、快照登记与租约。"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import mysql

revision = "d20261129_p5"
down_revision = "c20261129_p1b"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "snapshot",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("created_at", mysql.DATETIME(fsp=6), nullable=False),
        sa.Column("code", sa.String(64), nullable=False),
        sa.Column("schema_version", sa.String(64), nullable=False),
        sa.Column("seed_version", sa.String(64), nullable=False),
        sa.Column("dump_path", sa.String(500), nullable=False),
        sa.Column("checksum", sa.String(64), nullable=False),
        sa.Column("row_counts", sa.JSON(), nullable=False),
        sa.Column("auto_increment", sa.JSON(), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.UniqueConstraint("code", name="uq_snapshot_code"),
    )
    op.create_index("ix_snapshot_created_at", "snapshot", ["created_at"])

    op.create_table(
        "environment",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("created_at", mysql.DATETIME(fsp=6), nullable=False),
        sa.Column("code", sa.String(32), nullable=False),
        sa.Column("db_name", sa.String(64), nullable=False),
        sa.Column("redis_db", sa.Integer(), nullable=False),
        sa.Column("backend_url", sa.String(255), nullable=False),
        sa.Column("frontend_url", sa.String(255), nullable=False),
        sa.Column("upload_dir", sa.String(255), nullable=False),
        sa.Column("snapshot_code", sa.String(64), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("last_ready_at", mysql.DATETIME(fsp=6), nullable=True),
        sa.Column("note", sa.String(255), nullable=False, server_default=""),
        sa.UniqueConstraint("code", name="uq_environment_code"),
    )
    op.create_index("ix_environment_status", "environment", ["status"])
    op.create_index("ix_environment_created_at", "environment", ["created_at"])

    op.create_table(
        "environment_lease",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("created_at", mysql.DATETIME(fsp=6), nullable=False),
        sa.Column("environment_id", sa.Integer(), sa.ForeignKey("environment.id"), nullable=False),
        sa.Column("task_id", sa.Integer(), sa.ForeignKey("task.id"), nullable=True),
        sa.Column("purpose", sa.String(32), nullable=False),
        sa.Column("snapshot_code", sa.String(64), nullable=False),
        sa.Column("started_at", mysql.DATETIME(fsp=6), nullable=False),
        sa.Column("ready_at", mysql.DATETIME(fsp=6), nullable=True),
        sa.Column("released_at", mysql.DATETIME(fsp=6), nullable=True),
        sa.Column("restore_ms", sa.Integer(), nullable=True),
        sa.Column("result", sa.String(16), nullable=False),
        sa.Column("fingerprint", sa.String(64), nullable=True),
        sa.Column("detail", sa.JSON(), nullable=False),
    )
    op.create_index("ix_lease_environment_id", "environment_lease", ["environment_id"])
    op.create_index("ix_lease_task_id", "environment_lease", ["task_id"])
    op.create_index("ix_lease_created_at", "environment_lease", ["created_at"])


def downgrade():
    op.drop_table("environment_lease")
    op.drop_table("environment")
    op.drop_table("snapshot")
