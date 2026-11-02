"""microsecond_columns

Revision ID: 376aead8d174
Revises: c1951785625a
Create Date: 2026-11-02 14:53:31.052634

"""

from alembic import op
from sqlalchemy.dialects import mysql


# revision identifiers, used by Alembic.
revision = "376aead8d174"
down_revision = "c1951785625a"
branch_labels = None
depends_on = None


COLUMNS = [
    ("user", "created_at", False),
    ("auth_session", "created_at", False),
    ("auth_session", "expires_at", False),
    ("project", "created_at", False),
    ("environment_config", "created_at", False),
    ("page", "created_at", False),
    ("page_state", "created_at", False),
    ("element", "created_at", False),
    ("test_case", "created_at", False),
    ("test_case_step", "created_at", False),
    ("secret_config", "created_at", False),
    ("task", "last_heartbeat", True),
    ("task", "submitted_at", True),
    ("task", "started_at", True),
    ("task", "finished_at", True),
    ("task", "interrupted_at", True),
    ("task", "cancel_requested_at", True),
    ("task", "created_at", False),
    ("task_case", "created_at", False),
    ("case_result", "started_at", True),
    ("case_result", "finished_at", True),
    ("case_result", "created_at", False),
    ("step_result", "started_at", True),
    ("step_result", "finished_at", True),
    ("step_result", "created_at", False),
    ("artifact", "created_at", False),
    ("run_log", "created_at", False),
    ("worker_status", "last_heartbeat", False),
]


def upgrade():
    for table, column, nullable in COLUMNS:
        op.alter_column(
            table,
            column,
            existing_type=mysql.DATETIME(),
            type_=mysql.DATETIME(fsp=6),
            existing_nullable=nullable,
        )


def downgrade():
    for table, column, nullable in reversed(COLUMNS):
        op.alter_column(
            table,
            column,
            existing_type=mysql.DATETIME(fsp=6),
            type_=mysql.DATETIME(),
            existing_nullable=nullable,
        )
