"""能力补齐 B4：按谓词清理（`cleanup`）。

`project_profile` 加一列 `cleanup`，存这个项目**允许按谓词删哪些表**：

```json
{"tables": ["asset_device"], "max_rows": 200}
```

为什么必须落库而不是请求里现传：删数据是平台唯一不可逆的动作。表名白名单跟着项目走，
才谈得上"这个项目能清到哪儿"有据可查；请求里现传等于每次都能临时扩大范围。
"""

from alembic import op
import sqlalchemy as sa

revision = "ab20261205_cleanup"
down_revision = "aa20261205_scope"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("project_profile", sa.Column("cleanup", sa.JSON(), nullable=True))


def downgrade():
    op.drop_column("project_profile", "cleanup")
