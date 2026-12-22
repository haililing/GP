"""需求矩阵：需求条目 + 用例关联。

要不要新增表这件事上一版设计已经拍过（design-v1 L2：这是本轮唯一建议新增的表）。
理由不是"矩阵好看"，是验收对话里缺主语：现在只能回答"跑了多少条用例"，
回答不了"A 的借用域 12 条需求，几条通过、几条从没测过"。需求条目补的就是这个主语。

case_requirement 只存关联，不存 last_result：结论从 case_result 现算，
存一份就得在每次任务收尾时同步，漏一次矩阵就开始说谎。
"""

from alembic import op
import sqlalchemy as sa

revision = "zc20261211_requirement"
down_revision = "ae20261205_section"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "requirement",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("project_id", sa.Integer(), sa.ForeignKey("project.id"), nullable=False, index=True),
        sa.Column("code", sa.String(length=40), nullable=False),
        sa.Column("domain", sa.String(length=60), nullable=False, server_default=""),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("role", sa.String(length=60), nullable=False, server_default=""),
        sa.Column("precondition", sa.Text(), nullable=False),
        sa.Column("action", sa.Text(), nullable=False),
        sa.Column("expect_ui", sa.Text(), nullable=False),
        sa.Column("expect_code", sa.Text(), nullable=False),
        sa.Column("expect_db", sa.Text(), nullable=False),
        sa.Column("priority", sa.String(length=4), nullable=False, server_default="P1"),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.text("1")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("project_id", "code", name="uq_requirement_project_code"),
    )
    op.create_table(
        "case_requirement",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column(
            "case_id", sa.Integer(), sa.ForeignKey("test_case.id"), nullable=False, index=True
        ),
        sa.Column(
            "requirement_id",
            sa.Integer(),
            sa.ForeignKey("requirement.id"),
            nullable=False,
            index=True,
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("case_id", "requirement_id", name="uq_case_requirement"),
    )


def downgrade():
    op.drop_table("case_requirement")
    op.drop_table("requirement")
