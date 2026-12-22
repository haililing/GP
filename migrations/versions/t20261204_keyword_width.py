"""把关键字编码列补到 varchar(24)。

`s20261204_keywords` 只改了 `keyword.code`，但真正写步骤的是
`test_case_step.keyword_code` 与 `step_result.keyword_code`——两处仍是 varchar(10)，
写入 `WAIT_NETWORK`（12 字符）时在 MySQL 严格模式下直接 DataError。

三处必须一起改：`keyword` 是主表，另外两处是引用它的业务列。
"""

from alembic import op
import sqlalchemy as sa

revision = "t20261204_keyword_width"
down_revision = "s20261204_keywords"
branch_labels = None
depends_on = None

COLUMNS = (
    ("test_case_step", "keyword_code"),
    ("step_result", "keyword_code"),
    ("step_template", "keyword_code"),
    ("keyword", "code"),
)


def upgrade():
    bind = op.get_bind()
    # 只有"表在、列也在"的组合才处理——不同版本的库结构不完全一致。
    present = {
        (row[0], row[1])
        for row in bind.execute(
            sa.text(
                "SELECT TABLE_NAME, COLUMN_NAME FROM information_schema.COLUMNS "
                "WHERE TABLE_SCHEMA = DATABASE() AND COLUMN_NAME LIKE '%keyword%'"
            )
        )
    }
    for table, column in COLUMNS:
        if (table, column) not in present:
            continue
        op.alter_column(
            table,
            column,
            existing_type=sa.String(10),
            type_=sa.String(24),
            existing_nullable=False,
        )


def downgrade():
    # 只放宽不收紧：列里可能已经有超过 10 字符的合法值，缩回去会直接截断数据。
    pass
