"""P1：运行变量、数据集、套件与依赖、夹具登记的骨架。"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import mysql

revision = "b20261129_p1"
down_revision = "a20261129_p0"
branch_labels = None
depends_on = None


def upgrade():
    op.execute(
        "INSERT INTO keyword (code, description, version, enabled) VALUES "
        "('EXTRACT', '从页面元素或当前地址提取文本并按正则取值，写入本次运行的变量供后续步骤使用。', 1, 1)"
    )

    op.create_table(
        "dataset",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("created_at", mysql.DATETIME(fsp=6), nullable=False),
        sa.Column("project_id", sa.Integer(), sa.ForeignKey("project.id"), nullable=False),
        sa.Column("code", sa.String(64), nullable=False),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("columns", sa.JSON(), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.UniqueConstraint("project_id", "code", name="uq_dataset_project_code"),
    )
    op.create_index("ix_dataset_project_id", "dataset", ["project_id"])
    op.create_index("ix_dataset_created_at", "dataset", ["created_at"])

    op.create_table(
        "dataset_row",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("created_at", mysql.DATETIME(fsp=6), nullable=False),
        sa.Column("dataset_id", sa.Integer(), sa.ForeignKey("dataset.id"), nullable=False),
        sa.Column("row_no", sa.Integer(), nullable=False),
        sa.Column("values_json", sa.JSON(), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.UniqueConstraint("dataset_id", "row_no", name="uq_dataset_row_no"),
    )
    op.create_index("ix_dataset_row_dataset_id", "dataset_row", ["dataset_id"])
    op.create_index("ix_dataset_row_created_at", "dataset_row", ["created_at"])

    op.create_table(
        "suite",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("created_at", mysql.DATETIME(fsp=6), nullable=False),
        sa.Column("project_id", sa.Integer(), sa.ForeignKey("project.id"), nullable=False),
        sa.Column("code", sa.String(64), nullable=False),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.UniqueConstraint("project_id", "code", name="uq_suite_project_code"),
    )
    op.create_index("ix_suite_project_id", "suite", ["project_id"])
    op.create_index("ix_suite_created_at", "suite", ["created_at"])

    op.create_table(
        "suite_case",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("created_at", mysql.DATETIME(fsp=6), nullable=False),
        sa.Column("suite_id", sa.Integer(), sa.ForeignKey("suite.id"), nullable=False),
        sa.Column("case_id", sa.Integer(), sa.ForeignKey("test_case.id"), nullable=False),
        sa.Column("sort_no", sa.Integer(), nullable=False),
        sa.UniqueConstraint("suite_id", "case_id", name="uq_suite_case"),
    )
    op.create_index("ix_suite_case_suite_id", "suite_case", ["suite_id"])
    op.create_index("ix_suite_case_created_at", "suite_case", ["created_at"])

    op.create_table(
        "case_dependency",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("created_at", mysql.DATETIME(fsp=6), nullable=False),
        sa.Column("case_id", sa.Integer(), sa.ForeignKey("test_case.id"), nullable=False),
        sa.Column("depends_on", sa.Integer(), sa.ForeignKey("test_case.id"), nullable=False),
        sa.Column("var_name", sa.String(64), nullable=True),
        sa.UniqueConstraint("case_id", "depends_on", name="uq_case_dependency"),
    )
    op.create_index("ix_case_dependency_case_id", "case_dependency", ["case_id"])
    op.create_index("ix_case_dependency_created_at", "case_dependency", ["created_at"])

    op.create_table(
        "fixture",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("created_at", mysql.DATETIME(fsp=6), nullable=False),
        sa.Column("project_id", sa.Integer(), sa.ForeignKey("project.id"), nullable=False),
        sa.Column("code", sa.String(64), nullable=False),
        sa.Column("kind", sa.String(32), nullable=False),
        sa.Column("setup", sa.JSON(), nullable=False),
        sa.Column("cleanup", sa.JSON(), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.UniqueConstraint("project_id", "code", name="uq_fixture_project_code"),
    )
    op.create_index("ix_fixture_project_id", "fixture", ["project_id"])
    op.create_index("ix_fixture_created_at", "fixture", ["created_at"])

    op.add_column("test_case", sa.Column("dataset_id", sa.Integer(), nullable=True))
    op.create_foreign_key(
        "fk_case_dataset", "test_case", "dataset", ["dataset_id"], ["id"]
    )
    op.add_column("test_case", sa.Column("fixture_code", sa.String(64), nullable=True))
    op.add_column("task_case", sa.Column("dataset_row_no", sa.Integer(), nullable=True))
    op.add_column("case_result", sa.Column("dataset_row_no", sa.Integer(), nullable=True))


def downgrade():
    op.drop_column("case_result", "dataset_row_no")
    op.drop_column("task_case", "dataset_row_no")
    op.drop_column("test_case", "fixture_code")
    op.drop_constraint("fk_case_dataset", "test_case", type_="foreignkey")
    op.drop_column("test_case", "dataset_id")
    op.drop_table("fixture")
    op.drop_table("case_dependency")
    op.drop_table("suite_case")
    op.drop_table("suite")
    op.drop_table("dataset_row")
    op.drop_table("dataset")
    op.execute("DELETE FROM keyword WHERE code='EXTRACT'")
