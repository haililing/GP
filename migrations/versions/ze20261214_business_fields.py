"""页面的角色菜单名与业务字段。"""
from pathlib import Path

from alembic import op

revision = "ze20261214_business_fields"
down_revision = "zd20261214_case_archive"
branch_labels = None
depends_on = None


def apply_file(suffix):
    path = Path(__file__).resolve().parents[2] / "sql" / "domain" / f"084_platform_business_fields{suffix}.sql"
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.startswith("ALTER TABLE "):
            op.execute(line)


def upgrade():
    apply_file("")


def downgrade():
    apply_file("_rollback")
