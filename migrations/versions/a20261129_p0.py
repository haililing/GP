"""P0 可移植化：项目变体配置、术语字典、角色绑定、元素定位器链与跳过字段。"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import mysql

revision = "a20261129_p0"
down_revision = "f20261102_p1"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "project_profile",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("created_at", mysql.DATETIME(fsp=6), nullable=False),
        sa.Column("project_id", sa.Integer(), sa.ForeignKey("project.id"), nullable=False),
        sa.Column("variant_code", sa.String(64), nullable=False),
        sa.Column("org_depth", sa.Integer(), nullable=False),
        sa.Column("login_strategy", sa.JSON(), nullable=False),
        sa.Column("locator_strategy", sa.JSON(), nullable=False),
        sa.Column("capabilities", sa.JSON(), nullable=False),
        sa.Column("variables", sa.JSON(), nullable=False),
        sa.UniqueConstraint("project_id", name="uq_profile_project"),
    )
    op.create_index("ix_project_profile_project_id", "project_profile", ["project_id"])
    op.create_index("ix_project_profile_created_at", "project_profile", ["created_at"])

    op.create_table(
        "term",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("created_at", mysql.DATETIME(fsp=6), nullable=False),
        sa.Column("project_id", sa.Integer(), sa.ForeignKey("project.id"), nullable=False),
        sa.Column("term_key", sa.String(96), nullable=False),
        sa.Column("term_value", sa.String(190), nullable=False),
        sa.Column("remark", sa.String(255), nullable=False, server_default=""),
        sa.UniqueConstraint("project_id", "term_key", name="uq_term_project_key"),
    )
    op.create_index("ix_term_project_id", "term", ["project_id"])
    op.create_index("ix_term_created_at", "term", ["created_at"])

    op.create_table(
        "role_binding",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("created_at", mysql.DATETIME(fsp=6), nullable=False),
        sa.Column("project_id", sa.Integer(), sa.ForeignKey("project.id"), nullable=False),
        sa.Column("role_key", sa.String(64), nullable=False),
        sa.Column("secret_name", sa.String(96), nullable=False),
        sa.UniqueConstraint("project_id", "role_key", name="uq_role_project_key"),
    )
    op.create_index("ix_role_binding_project_id", "role_binding", ["project_id"])
    op.create_index("ix_role_binding_created_at", "role_binding", ["created_at"])

    op.create_table(
        "element_locator",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("created_at", mysql.DATETIME(fsp=6), nullable=False),
        sa.Column("element_id", sa.Integer(), sa.ForeignKey("element.id"), nullable=False),
        sa.Column("priority", sa.Integer(), nullable=False),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("value", sa.String(1024), nullable=False),
        sa.UniqueConstraint("element_id", "priority", name="uq_locator_element_priority"),
    )
    op.create_index("ix_element_locator_element_id", "element_locator", ["element_id"])
    op.create_index("ix_element_locator_created_at", "element_locator", ["created_at"])

    op.add_column("page", sa.Column("page_key", sa.String(96), nullable=True))
    op.create_unique_constraint("uq_page_key", "page", ["project_id", "page_key"])
    op.add_column("element", sa.Column("element_key", sa.String(128), nullable=True))
    op.create_unique_constraint("uq_element_key", "element", ["page_id", "element_key"])
    op.add_column("test_case", sa.Column("requires", sa.JSON(), nullable=True))

    op.add_column("case_result", sa.Column("skip_reason", sa.String(190), nullable=True))
    op.add_column("case_result", sa.Column("failure_category", sa.String(24), nullable=True))
    op.add_column("step_result", sa.Column("locator_level", sa.Integer(), nullable=True))
    op.add_column("step_result", sa.Column("resolved_locator", sa.String(512), nullable=True))

    op.execute(
        "INSERT INTO keyword (code, description, version, enabled) VALUES "
        "('OPEN_PAGE', '按逻辑页面键导航；路由由页面库解析，步骤不含字面路径。', 1, 1),"
        "('LOGIN', '按逻辑角色登录；账号、字段与成功标志由项目 Profile 决定。', 1, 1)"
    )


def downgrade():
    op.execute("DELETE FROM keyword WHERE code IN ('OPEN_PAGE','LOGIN')")
    op.drop_column("step_result", "resolved_locator")
    op.drop_column("step_result", "locator_level")
    op.drop_column("case_result", "failure_category")
    op.drop_column("case_result", "skip_reason")
    op.drop_column("test_case", "requires")
    op.drop_constraint("uq_element_key", "element", type_="unique")
    op.drop_column("element", "element_key")
    op.drop_constraint("uq_page_key", "page", type_="unique")
    op.drop_column("page", "page_key")
    op.drop_table("element_locator")
    op.drop_table("role_binding")
    op.drop_table("term")
    op.drop_table("project_profile")
