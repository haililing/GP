"""能力补齐 B2：重复提交（`REPEAT_REQUEST`）。

同时给 `test_case_step` / `step_result` / `step_template` 加 `session` 列——
一条用例里要能有两个不同身份的浏览器会话，步骤必须知道自己属于哪一个。

默认值 `'default'`：旧用例与旧快照不需要任何改动就能继续跑。
"""

from alembic import op
import sqlalchemy as sa

revision = "y20261205_repeat_request"
down_revision = "x20261205_profile_datasource"
branch_labels = None
depends_on = None

DESCRIPTION = "同一请求连发 N 次，按成功次数判定幂等；结果逐次记入变量与证据。"

TABLES = ("test_case_step", "step_result")


def upgrade():
    for table in TABLES:
        op.add_column(
            table,
            sa.Column("session", sa.String(length=16), nullable=False, server_default="default"),
        )
    op.execute(
        sa.text(
            "INSERT INTO keyword (code, description, version, enabled) "
            "VALUES (:code, :description, 2, 1) "
            "ON DUPLICATE KEY UPDATE description = VALUES(description), version = 2, enabled = 1"
        ).bindparams(code="REPEAT_REQUEST", description=DESCRIPTION)
    )


def downgrade():
    op.execute(sa.text("DELETE FROM keyword WHERE code = 'REPEAT_REQUEST'"))
    for table in TABLES:
        op.drop_column(table, "session")
