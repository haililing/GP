"""按标识谓词清理被测库自动化测试数据服务（cleanup.py）。

职责概述：
在项目显式声明的允许表白名单（cleanup.tables）与单表最大行数阈值（max_rows）约束下，
校验 WHERE 条件必须包含非通配的可判定字面量前缀（拒绝 1=1 或全量通配），支持 dry_run 预统计命中行数及单规则独立事务删除。
"""

from __future__ import annotations

import re

import pymysql

from .datasource import CONNECT_TIMEOUT_S, DEFAULT_TIMEOUT_MS, FORBIDDEN, DatasourceError

TABLE_NAME = re.compile(r"^[a-z][a-z0-9_]{0,63}$")
# 单引号字面量，允许里面的 '' 转义
LITERAL = re.compile(r"'((?:[^']|'')*)'")
DEFAULT_MAX_ROWS = 200


class CleanupError(RuntimeError):
    def __init__(self, code: str, message: str):
        self.code = code
        super().__init__(message)


def config_of(raw: dict | None) -> dict:
    """项目的清理声明。没声明就是"不许清理"，不是"随便清"。

    `auto` 默认 **关**：自动删数据是平台唯一不可逆的自动化动作，
    不写 `auto: true` 就不该发生——"装完就有一把上膛的枪"不能是默认状态。
    `rules` 是收尾时要跑的那几条；没有规则时 `auto` 打开也没事可做（记一条什么都没做）。
    """
    raw = raw if isinstance(raw, dict) else {}
    tables = [str(item) for item in (raw.get("tables") or []) if str(item).strip()]
    rules = []
    for rule in raw.get("rules") or []:
        if isinstance(rule, dict) and str(rule.get("table") or "").strip() and str(rule.get("where") or "").strip():
            rules.append(
                {"table": str(rule["table"]).strip(), "where": str(rule["where"]).strip()}
            )
    return {
        "tables": tables,
        "max_rows": int(raw.get("max_rows") or DEFAULT_MAX_ROWS),
        "auto": bool(raw.get("auto")),
        "rules": rules,
    }


# 提前检查规则格式和范围，避免等到任务结束才发现规则无法执行。
def validate_rule(rule: dict, allowed: list[str], max_rows: int) -> tuple[str, str]:
    """校验一条规则。返回 (table, where)，不合法直接抛。"""
    table = str(rule.get("table") or "").strip()
    where = str(rule.get("where") or "").strip()
    if not TABLE_NAME.match(table):
        raise CleanupError("CLEANUP_TABLE_INVALID", f"表名不合法：{table or '（空）'}")
    if table not in allowed:
        raise CleanupError(
            "CLEANUP_TABLE_NOT_ALLOWED",
            f"表 {table} 不在项目的清理范围内（profile.cleanup.tables）",
        )
    if not where:
        raise CleanupError("CLEANUP_WHERE_EMPTY", "清理条件不能为空——不带条件的删除就是清空表")
    if FORBIDDEN.search(where):
        raise CleanupError(
            "CLEANUP_WHERE_FORBIDDEN",
            "清理条件不能含分号、注释符或反斜杠（多语句与转义绕过的入口）",
        )
    literals = [item.strip() for item in LITERAL.findall(where)]
    if not literals:
        raise CleanupError(
            "CLEANUP_NO_LITERAL",
            "清理条件必须锚定到一个字面量标识（例如 asset_code like 'PH2_%'）；"
            "只写 1=1 之类等于清空表",
        )
    if all(item == "" or item.startswith("%") for item in literals):
        raise CleanupError(
            "CLEANUP_UNSAFE_PREDICATE",
            "清理条件里的字面量不能以 % 开头：那会匹配整张表，不是清理某批数据",
        )
    return table, where


def _connect(config: dict, password: str):
    try:
        return pymysql.connect(
            host=config["host"],
            port=int(config.get("port") or 3306),
            user=config["user"],
            password=password,
            database=config["database"],
            charset=config.get("charset") or "utf8mb4",
            connect_timeout=CONNECT_TIMEOUT_S,
            read_timeout=max(CONNECT_TIMEOUT_S, 10),
            autocommit=False,
        )
    except pymysql.MySQLError as exc:
        raise CleanupError("DATASOURCE_UNREACHABLE", f"连不上被测库：{exc}") from None


def run(
    config: dict,
    password: str,
    rules: list[dict],
    allowed: list[str],
    dry_run: bool = True,
    max_rows: int | None = None,
) -> dict:
    """执行清理。`dry_run=True` 时只数不删——默认就是它。

    返回 `{"dry_run":…, "results":[{table, where, matched, deleted}]}`：
    "会删多少"和"真删了多少"是两件事，报告里必须分得开。

    另返回 `database_before` / `database_after`：连接上真正在用的库名（`SELECT DATABASE()`）。
    调用方要能证明"删的是目标库"——库名拼错或连到另一台环境时，这两个值就是唯一的现场证据，
    光靠报数分不出来。
    """
    limit = int(max_rows or DEFAULT_MAX_ROWS)
    prepared = [validate_rule(rule, allowed, limit) for rule in rules]
    if not prepared:
        raise CleanupError("CLEANUP_NO_RULES", "至少要给一条清理规则")
    if dry_run:
        return _run_locked(config, password, prepared, dry_run, limit)
    import sys
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))
    from scripts.env.dblock import db_write_lock

    # 真删必须持「目标库写锁」：清理可能在任务结束后、归还恢复之前的窗口里跑，
    # 与整库恢复撞车就是一边 DELETE 明细、一边 DELETE 全表。
    with db_write_lock(config["database"], creds=config, timeout=600.0,
                       owner="auto_cleanup"):
        return _run_locked(config, password, prepared, dry_run, limit)


# 进入实际清理前已取得互斥保护，阅读这里时一起检查事务和错误处理。
def _run_locked(config: dict, password: str, prepared: list[tuple[str, str]],
                dry_run: bool, limit: int) -> dict:
    conn = _connect(config, password)
    results = []
    database_before = database_after = None
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT DATABASE()")
            database_before = (cur.fetchone() or [None])[0]
            for table, where in prepared:
                try:
                    cur.execute(f"SELECT COUNT(*) FROM `{table}` WHERE {where}")
                    matched = int((cur.fetchone() or [0])[0])
                except pymysql.MySQLError as exc:
                    raise CleanupError("CLEANUP_QUERY_FAILED", f"{table} 条件不成立：{exc}") from None
                entry = {"table": table, "where": where, "matched": matched, "deleted": 0}
                if dry_run:
                    results.append(entry)
                    continue
                if matched > limit:
                    # 超上限一条都不删：删一半的数据比不删更难判断
                    raise CleanupError(
                        "CLEANUP_TOO_MANY_ROWS",
                        f"{table} 命中 {matched} 行，超过上限 {limit}；请收窄条件而不是调大上限",
                    )
                try:
                    cur.execute(f"DELETE FROM `{table}` WHERE {where}")
                    entry["deleted"] = int(cur.rowcount)
                except pymysql.MySQLError as exc:
                    raise CleanupError("CLEANUP_DELETE_FAILED", f"{table} 删除失败：{exc}") from None
                results.append(entry)
        if dry_run:
            conn.rollback()
        else:
            conn.commit()
        with conn.cursor() as cur:
            cur.execute("SELECT DATABASE()")
            database_after = (cur.fetchone() or [None])[0]
    finally:
        try:
            conn.close()
        except pymysql.MySQLError:
            pass
    return {
        "dry_run": dry_run,
        "results": results,
        "database_before": database_before,
        "database_after": database_after,
    }


__all__ = ["CleanupError", "config_of", "run", "validate_rule", "DatasourceError", "DEFAULT_TIMEOUT_MS"]
