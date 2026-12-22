"""用例归档保留步骤、版本与执行历史。"""
from pathlib import Path

from alembic import op

revision = "zd20261214_case_archive"
down_revision = "zc20261211_requirement"
branch_labels = None
depends_on = None


def run_sql(suffix):
    path = Path(__file__).resolve().parents[2] / "sql" / "domain" / f"083_platform_case_archive{suffix}.sql"
    op.execute(path.read_text(encoding="utf-8"))


def upgrade():
    run_sql("")


def downgrade():
    run_sql("_rollback")
