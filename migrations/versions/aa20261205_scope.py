"""能力补齐 B4：作用域（`SCOPE`）。

一个关键字解决两件一直卡着的事：

1. **对话框 / 抽屉作用域**——Element Plus 的弹窗渲染在 `body` 下的独立容器里，页面上
   往往还有同名的「确定」「取消」。不限定范围，`CLICK 确定` 点的是页面主体那个。
   原来只能靠把元素定位器写成 `.el-dialog >> ...` 硬编码，换一个弹窗就要重配一次。

2. **表格行内操作**——"先按行内文本找到那一行，再在行内找按钮"。
   `css=.el-table__row:has-text('DEV-2017-0004')` 之下解析，等于把两段式定位
   交给 Playwright 的选择器引擎，不必给元素模型加"行锚点"字段。

只插一行关键字，不改表结构：作用域是引擎里的运行状态（`Engine.scope_chain`），
像 `FRAME` 一样不进快照。
"""

from alembic import op
import sqlalchemy as sa

revision = "aa20261205_scope"
down_revision = "z20261205_authz_endpoint"
branch_labels = None
depends_on = None

DESCRIPTION = "限定后续步骤的元素查找范围：进入弹窗/抽屉/表格行，或回到整页。"


def upgrade():
    op.execute(
        sa.text(
            "INSERT INTO keyword (code, description, version, enabled) "
            "VALUES (:code, :description, 2, 1) "
            "ON DUPLICATE KEY UPDATE description = VALUES(description), version = 2, enabled = 1"
        ).bindparams(code="SCOPE", description=DESCRIPTION)
    )


def downgrade():
    op.execute(sa.text("DELETE FROM keyword WHERE code = 'SCOPE'"))
