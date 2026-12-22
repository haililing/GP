"""板块（section）：一条用例里的步骤按业务阶段分组。

**为什么不是 UI 层的分组标签**：一条完整业务链路（申请 → 审批 → 交接 → 归还 → 验收）
有几十步，平铺时"第 23 步到底在哪个阶段"只能靠人记。板块要能进冻结快照
（`TaskCase.snapshot`）、进步骤结果（`StepResult`），报告才答得出
"第 3 个板块失败，卡在第 2 步"，而不是"第 23 步失败"。

两处都加列，而不是只从快照里读：报告按板块聚合是要能被查询的，
从 JSON 里现取等于每次都在 Python 里重算一遍分组。
"""

from alembic import op
import sqlalchemy as sa

revision = "ae20261205_section"
down_revision = "ad20261205_task_cleanup"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("test_case_step", sa.Column("section", sa.String(60), nullable=True))
    op.add_column("step_result", sa.Column("section", sa.String(60), nullable=True))


def downgrade():
    op.drop_column("step_result", "section")
    op.drop_column("test_case_step", "section")
