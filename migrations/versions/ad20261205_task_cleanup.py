"""cleanup 接进执行链：`task` 加一列 `cleanup`。

存"这次任务收尾时自动清理做了什么"：

```json
{"status": "APPLIED", "deleted": 12, "results": [{"table": "asset_device", "where": "asset_code like 'PH2_%'", "matched": 12, "deleted": 12}]}
```

**为什么落库而不是只写日志**：清理结果是任务结论的一部分，报告里要能回答
"这条用例写进去的数据清干净没有"。为什么要单列一列而不是并进 `message`：
清理失败**不许**把任务判定改红（清不掉是平台的问题，不是被测系统的问题），
所以它需要一个不参与结论计算的落点。
"""

from alembic import op
import sqlalchemy as sa

revision = "ad20261205_task_cleanup"
down_revision = "ac20261205_project_gov"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("task", sa.Column("cleanup", sa.JSON(), nullable=True))


def downgrade():
    op.drop_column("task", "cleanup")
