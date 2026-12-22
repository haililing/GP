"""P6：环境归属项目（避免不同项目的环境池互相租用）。"""

from alembic import op
import sqlalchemy as sa

revision = "g20261129_p6"
down_revision = "f20261129_p2"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("environment", sa.Column("project_id", sa.Integer(), nullable=True))
    op.create_foreign_key(
        "fk_environment_project", "environment", "project", ["project_id"], ["id"]
    )
    op.create_index("ix_environment_project", "environment", ["project_id"])


def downgrade():
    op.drop_index("ix_environment_project", table_name="environment")
    op.drop_constraint("fk_environment_project", "environment", type_="foreignkey")
    op.drop_column("environment", "project_id")
