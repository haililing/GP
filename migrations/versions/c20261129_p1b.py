"""P1b：既有元素补授 EXTRACT 操作（幂等）。"""

from alembic import op

revision = "c20261129_p1b"
down_revision = "b20261129_p1"
branch_labels = None
depends_on = None


def upgrade():
    op.execute(
        "UPDATE element SET allowed_actions = JSON_ARRAY_APPEND(allowed_actions, '$', 'EXTRACT') "
        "WHERE control_type IN ('text','input','textarea','link','button') "
        "AND JSON_CONTAINS(allowed_actions, '\"WAIT\"') "
        "AND NOT JSON_CONTAINS(allowed_actions, '\"EXTRACT\"')"
    )


def downgrade():
    op.execute(
        "UPDATE element SET allowed_actions = JSON_REMOVE(allowed_actions, "
        "JSON_UNQUOTE(JSON_SEARCH(allowed_actions, 'one', 'EXTRACT'))) "
        "WHERE JSON_SEARCH(allowed_actions, 'one', 'EXTRACT') IS NOT NULL"
    )
