"""能力补齐 B1：接口断言 / 主动请求 / 库断言 / 数据准备。

四个关键字的共同点：它们都在回答"界面之后发生了什么"。
`ASSERT` 只能看到元素，看不到响应体里的业务码，也看不到库里的终态——
而这两处正是 RuoYi 这类系统真正出错的地方（HTTP 200 + body.code=403）。

版本号为 2：给后续"按版本区分新旧关键字"留出空间。执行器同时接受 1 和 2，
旧快照不需要重写。
"""

from alembic import op
import sqlalchemy as sa

revision = "w20261205_datasource_keywords"
down_revision = "v20261204_case_version"
branch_labels = None
depends_on = None

DESCRIPTIONS = {
    "REQUEST": "以当前登录态在页面上下文发一次同源请求（只收相对路径）；状态码与响应体写入变量。",
    "ASSERT_RESPONSE": "断言某个已发生的接口响应的状态码或响应体字段；RuoYi 的 403 藏在 body.code 里。",
    "ASSERT_DB": "只读 SQL 断言：期望若干字段值或行数，支持轮询与项目级不变量。",
    "PICK_DATA": "按业务条件从被测库挑一行数据写入变量；挑不到记 SKIP，不是失败。",
}


def upgrade():
    for code, description in DESCRIPTIONS.items():
        op.execute(
            sa.text(
                "INSERT INTO keyword (code, description, version, enabled) "
                "VALUES (:code, :description, 2, 1) "
                "ON DUPLICATE KEY UPDATE description = VALUES(description), version = 2, enabled = 1"
            ).bindparams(code=code, description=description)
        )


def downgrade():
    # 已有步骤引用时外键会阻止删除——那正是应该被阻止的情况。
    op.execute(
        sa.text("DELETE FROM keyword WHERE code IN :codes")
        .bindparams(sa.bindparam("codes", expanding=True))
        .bindparams(codes=list(DESCRIPTIONS))
    )
