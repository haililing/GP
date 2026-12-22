"""项目 Profile 增加只读数据源与不变量。

两个字段都是 JSON：
- `datasource`：{enabled, host, port, database, user, secret_name, timeout_ms, max_rows}
  密码不在里面——只存 `secret_name`，运行时从 `secret_config` 解密。平台库里不留明文。
- `invariants`：[{code, title, sql, expect_rows}]
  `ASSERT_DB` 的 invariants 模式会逐条跑，用来验账实恒等式。

可空：没有数据源的项目（例如只做界面用例的）不需要填。
"""

from alembic import op
import sqlalchemy as sa

revision = "x20261205_profile_datasource"
down_revision = "w20261205_datasource_keywords"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("project_profile", sa.Column("datasource", sa.JSON(), nullable=True))
    op.add_column("project_profile", sa.Column("invariants", sa.JSON(), nullable=True))


def downgrade():
    op.drop_column("project_profile", "invariants")
    op.drop_column("project_profile", "datasource")
