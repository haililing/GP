"""被测数据库状态字段枚举值分布探测服务（state_probe.py）。

职责概述：
复用只读数据源通道对指定业务表与状态列执行 GROUP BY 聚合查询，对比预期状态枚举列表识别“已定义但库中无样本（死状态）”与“库中存在但未在状态机登记（幽灵状态）”。
"""

from __future__ import annotations

from . import datasource
from .errors import AppError
from .models import SecretConfig, db
from .security import decrypt_secret
from .validation import freeze_datasource


def _session(project_id):
    """冻结项目数据源并解出密码。未配置数据源时 freeze 会直接报错，不让人跑到一半才炸。"""
    frozen = freeze_datasource(project_id)
    secret = db.session.get(SecretConfig, frozen["secret_id"])
    return frozen, decrypt_secret(secret)


# 返回当前页面的条件实测，方便与预期逐项比较。完整任务的历史证据由 Worker 记录。
def run(project_id, table, column, expected=None, limit=500):
    """对一张表的一列做 GROUP BY，与 `expected` 对照。

    `expected` 为空时只报"实际出现过的值"，不算 dead/ghost——没有声明过状态机，
    就没有"幽灵"可言。
    """
    expected = [str(item).strip() for item in (expected or []) if str(item).strip()]
    config, password = _session(project_id)
    # 标识符由 pydantic 的 pattern 卡过一遍；这里再挡一次，防止将来有新调用方绕过 schema。
    for name in (table, column):
        if not name.islower() or not name.replace("_", "").isalnum():
            raise AppError("VALIDATION_ERROR", f"非法标识符：{name}", 400)
    sql = (
        f"SELECT `{column}` AS value, COUNT(*) AS row_count "
        f"FROM `{table}` GROUP BY `{column}` ORDER BY row_count DESC"
    )
    try:
        rows = datasource.query(config, password, sql, max_rows=int(limit))
    except datasource.DatasourceError as exc:
        raise AppError(exc.code, str(exc), 400) from None

    observed, null_rows, total = [], 0, 0
    for row in rows:
        count = int(row.get("row_count") or 0)
        total += count
        value = row.get("value")
        if value is None:
            null_rows += count
            continue
        observed.append({"value": str(value), "rows": count})

    seen = {item["value"] for item in observed}
    dead = [item for item in expected if item not in seen]
    ghost = [item for item in observed if item["value"] not in set(expected)] if expected else []

    return {
        "table": table,
        "column": column,
        "expected": expected,
        "observed": observed,
        "dead": dead,
        "ghost": ghost,
        "total": total,
        "distinct": len(observed),
        "null_rows": null_rows,
        "truncated": len(rows) >= int(limit),
        "sql": sql,
        # 判据写进返回体：这张表是"死状态 / 幽灵状态"的唯一定义来源，报告里要能复述。
        "verdict": {
            "complete": bool(expected) and not dead and not ghost,
            "note": "dead=定义过但库里没有；ghost=库里有但没在 expected 里声明"
            if expected
            else "未声明 expected：只报实际出现过的值",
        },
    }
