"""项目协作：project_member 只存额外协作者，owner 仍由 project.owner_id 表达。

不回填历史数据——19 个项目的 owner 都已由 owner_id 表达，回填只会制造两份真相。
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import mysql

revision = "u20261204_project_member"
down_revision = "t20261204_keyword_width"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "project_member",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("created_at", mysql.DATETIME(fsp=6), nullable=False),
        sa.Column("project_id", sa.Integer(), sa.ForeignKey("project.id"), nullable=False),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("user.id"), nullable=False),
        sa.Column("role", sa.String(16), nullable=False),
        sa.Column("added_by", sa.Integer(), sa.ForeignKey("user.id"), nullable=True),
        sa.UniqueConstraint("project_id", "user_id", name="uq_member_project_user"),
    )
    op.create_index("ix_project_member_created_at", "project_member", ["created_at"])
    op.create_index("ix_member_user", "project_member", ["user_id"])


def downgrade():
    op.drop_index("ix_member_user", table_name="project_member")
    op.drop_index("ix_project_member_created_at", table_name="project_member")
    op.drop_table("project_member")
