"""能力补齐 B3：接口清单。

批量越权要能回答"这个角色能不能调那个接口"，前提是平台知道有哪些接口。
清单不来自平台对源码的猜测——由扫描脚本导入一次，之后跟着项目走。

`mutating` 是唯一需要判断的字段：只有写接口才参与"低权角色必须被拒"，
读接口低权角色本来就该看得见，撞了也不算越权。
"""

from alembic import op
import sqlalchemy as sa

revision = "z20261205_authz_endpoint"
down_revision = "y20261205_repeat_request"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "authz_endpoint",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("project_id", sa.Integer(), sa.ForeignKey("project.id"), nullable=False, index=True),
        sa.Column("method", sa.String(length=8), nullable=False),
        sa.Column("path", sa.String(length=300), nullable=False),
        sa.Column("perm", sa.String(length=120), nullable=False, server_default=""),
        sa.Column("mutating", sa.Boolean(), nullable=False, server_default=sa.text("0")),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.text("1")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("project_id", "method", "path", name="uq_authz_endpoint"),
    )


def downgrade():
    op.drop_table("authz_endpoint")
