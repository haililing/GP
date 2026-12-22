"""关键字扩容：悬停 / 滚动 / 上传 / 切帧 / 等网络。

`WAIT_NETWORK` 有 12 个字符，而 `keyword` / `test_case_step` / `step_result`
三处的 code 列原来都是 varchar(10)。三处必须一起改——只改一处，
写入步骤时会在 MySQL 严格模式下直接 DataError（实测踩过）。
"""

from alembic import op
import sqlalchemy as sa

revision = "s20261204_keywords"
down_revision = "r20261204_schedule"
branch_labels = None
depends_on = None

DESCRIPTIONS = {
    "HOVER": "把鼠标移到元素中心并停住；用于悬浮菜单、提示气泡这类不悬停就看不见的交互。",
    "SCROLL": "滚动页面或元素：滚到元素可见 / 回顶 / 到底 / 按像素增量。",
    "UPLOAD": "向文件控件写入文件；路径只能是 uploads/ 下的相对路径，绝对路径与越界一律拒绝。",
    "FRAME": "切换作用域到 iframe（按 url 或 name）或切回主文档。",
    "WAIT_NETWORK": "等网络安静（超时不算失败）或等某个响应真的回来；后者可精确到状态码。",
}

COLUMNS = (
    ("keyword", "code"),
    ("test_case_step", "keyword_code"),
    ("step_result", "keyword_code"),
)


def upgrade():
    for table, column in COLUMNS:
        op.alter_column(
            table,
            column,
            existing_type=sa.String(10),
            type_=sa.String(24),
            existing_nullable=False,
        )
    for code, description in DESCRIPTIONS.items():
        op.execute(
            sa.text(
                "INSERT INTO keyword (code, description, version, enabled) "
                "VALUES (:code, :description, 1, 1) "
                "ON DUPLICATE KEY UPDATE description = VALUES(description)"
            ).bindparams(code=code, description=description)
        )


def downgrade():
    # 只回退本次新增的关键字行；列宽由 t20261204_keyword_width 负责，这里不动。
    # 若已有步骤引用这些关键字，外键会阻止删除——那正是应该被阻止的情况。
    op.execute(
        sa.text("DELETE FROM keyword WHERE code IN :codes")
        .bindparams(sa.bindparam("codes", expanding=True))
        .bindparams(codes=list(DESCRIPTIONS))
    )
