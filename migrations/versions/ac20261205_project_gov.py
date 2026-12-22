"""L0 项目治理：`sut_key` / `env_code` / `archived_at`。

左栏原来 7 个项目并列，#44 / #45 / #17 三个名字几乎一样，看一眼分不出谁是谁——
"选错项目"于是变成一件很容易发生、而且不报错的事。

三列各管一件事：
- `sut_key`：测的是哪套被测系统（A / B / VARIANT / SELFCHECK），左栏据此分组折叠
- `env_code`：默认环境代号，卡片上直接显示，不用点进去才知道打的是哪一台
- `archived_at`：归档时间。与 `enabled` 分开——`enabled=False` 是"不能跑"，
  归档是"不想看见"；归档不删任何历史任务、证据与报告

回填按名字判断并留有 `SELFCHECK` 兜底：老项目名里带"SELFCHECK"的一律进自证分组，
其余默认 A（本轮之前只有 A 和 B 两套真系统在跑）。
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.mysql import DATETIME as MySQLDateTime

revision = "ac20261205_project_gov"
down_revision = "ab20261205_cleanup"
branch_labels = None
depends_on = None


def upgrade():
    # 幂等：MySQL 的 DDL 不进事务，上一次执行到一半失败会留下部分列而版本号没动。
    # 先看实际表结构再补，重跑才不会撞 "Duplicate column name"。
    existing = {column["name"] for column in sa.inspect(op.get_bind()).get_columns("project")}
    if "sut_key" not in existing:
        op.add_column(
            "project", sa.Column("sut_key", sa.String(length=16), nullable=False, server_default="A")
        )
    if "env_code" not in existing:
        op.add_column(
            "project", sa.Column("env_code", sa.String(length=32), nullable=False, server_default="")
        )
    if "archived_at" not in existing:
        op.add_column("project", sa.Column("archived_at", MySQLDateTime(fsp=6), nullable=True))
    # 名字里带 SELFCHECK / 自证 的进自证分组；带"共享"或"仪器"的进 B
    op.execute(
        sa.text(
            "UPDATE project SET sut_key = 'SELFCHECK' "
            "WHERE name LIKE '%SELFCHECK%' OR name LIKE '%自证%'"
        )
    )
    op.execute(
        sa.text(
            "UPDATE project SET sut_key = 'B' "
            "WHERE sut_key = 'A' AND (name LIKE '%共享%' OR name LIKE '%仪器%' OR name LIKE '%安全%')"
        )
    )
    op.execute(
        sa.text(
            "UPDATE project SET sut_key = 'VARIANT' "
            "WHERE sut_key = 'A' AND name LIKE '%变体%'"
        )
    )
    op.execute(
        sa.text(
            "UPDATE project SET env_code = CASE sut_key "
            "WHEN 'A' THEN 'env_a' WHEN 'B' THEN 'env_b' WHEN 'VARIANT' THEN 'env_variant' ELSE '' END"
        )
    )


def downgrade():
    for column in ("archived_at", "env_code", "sut_key"):
        op.drop_column("project", column)
