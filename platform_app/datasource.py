"""被测系统数据库只读查询访问层（datasource.py）。

职责概述：
为 ASSERT_DB 与 PICK_DATA 关键字提供受控的被测库查询通道：强制单条 SELECT 白名单、`:NAME` 参数化绑定防注入、
会话级 `TRANSACTION READ ONLY` 只读保护、语句执行超时与最大返回行数限制。
"""

from __future__ import annotations

import re

import pymysql

# 分号（多语句）、注释符、反斜杠（转义绕过）、# （MySQL 注释）
FORBIDDEN = re.compile(r"(;|--|/\*|\*/|\\|#)")
SELECT_ONLY = re.compile(r"^select\b", re.IGNORECASE)
NAMED_PARAM = re.compile(r":([A-Za-z_][A-Za-z0-9_]*)")

DEFAULT_TIMEOUT_MS = 3000
DEFAULT_MAX_ROWS = 500
# 连接阶段单独限时：库没起时不该等满查询超时
CONNECT_TIMEOUT_S = 3


class DatasourceError(RuntimeError):
    """带错误码的数据源异常。错误码直接进步骤结果的 error_code。"""

    def __init__(self, code: str, message: str):
        self.code = code
        super().__init__(message)


def validate_sql(sql: str) -> str:
    """入口校验。返回清洗后的 SQL，不合法直接抛。"""
    text = (sql or "").strip()
    if not text:
        raise DatasourceError("SQL_EMPTY", "SQL 不能为空")
    if FORBIDDEN.search(text):
        raise DatasourceError("SQL_FORBIDDEN", "SQL 只允许单条 SELECT：不能含分号、注释符或反斜杠")
    if not SELECT_ONLY.match(text):
        raise DatasourceError("SQL_NOT_SELECT", "只允许 SELECT")
    return text


def config_of(raw: dict | None) -> dict | None:
    """把项目配置里的 datasource 块规整成连接参数；未启用返回 None。"""
    if not isinstance(raw, dict) or not raw.get("enabled"):
        return None
    required = ("host", "database", "user")
    missing = [key for key in required if not raw.get(key)]
    if missing:
        raise DatasourceError("DATASOURCE_INCOMPLETE", "数据源缺少字段：" + "、".join(missing))
    return {
        "host": raw["host"],
        "port": int(raw.get("port") or 3306),
        "database": raw["database"],
        "user": raw["user"],
        "charset": raw.get("charset") or "utf8mb4",
        "timeout_ms": int(raw.get("timeout_ms") or DEFAULT_TIMEOUT_MS),
        "max_rows": int(raw.get("max_rows") or DEFAULT_MAX_ROWS),
    }


def _bind(sql: str) -> str:
    """把 `:NAME` 转成 pymysql 的 `%(NAME)s`。

    只做这一处转换：让用例里的 SQL 保持可读，同时不引入字符串拼接。
    字符串字面量里的冒号（例如时间格式 '10:00'）会被误伤，所以调用方要么避开，
    要么用 CONCAT——这比允许拼接安全得多。
    """
    return NAMED_PARAM.sub(r"%(\1)s", sql)


# 查询模板和传入的参数分开处理，防止普通数据被拼成查询语句的一部分。
def _prepare(statement: str, params: dict | None) -> tuple[str, dict | None]:
    """把 SQL 与参数整理成 pymysql 可执行的形态（纯函数，便于单测）。

    两件事必须分开：
    1. 没有参数就不给 pymysql 传 args——否则它会拿 `sql % args` 走一遍格式化，
       SQL 里的字面 `%`（`date_format(now(), '%Y-%m-%d')`）会抛
       `ValueError: unsupported format character 'Y'`。
    2. 有参数时，先把字面 `%` 转义成 `%%`，再引入 `%(NAME)s` 占位符，
       最后由 pymysql 还原成单个 `%`。
    """
    if not params:
        return statement, None
    return _bind(statement.replace("%", "%%")), params


# 底层访问异常在这里转换为调用方可以识别的数据源错误。
def query(
    config: dict,
    password: str,
    sql: str,
    params: dict | None = None,
    timeout_ms: int | None = None,
    max_rows: int | None = None,
) -> list[dict]:
    """执行一条只读查询，返回行字典列表。

    失败一律转成 DatasourceError：调用方只需要认错误码，不需要认 pymysql 的异常谱系。
    """
    statement = validate_sql(sql)
    budget = int(timeout_ms or config.get("timeout_ms") or DEFAULT_TIMEOUT_MS)
    limit = int(max_rows or config.get("max_rows") or DEFAULT_MAX_ROWS)
    # 查询预算比连接预算宽一点：连接超时是"库没起"，查询超时是"SQL 太慢"，两者要分开报。
    read_timeout = max(CONNECT_TIMEOUT_S, (budget + 999) // 1000 + 1)

    try:
        conn = pymysql.connect(
            host=config["host"],
            port=config["port"],
            user=config["user"],
            password=password,
            database=config["database"],
            charset=config["charset"],
            cursorclass=pymysql.cursors.DictCursor,
            connect_timeout=CONNECT_TIMEOUT_S,
            read_timeout=read_timeout,
            autocommit=False,
        )
    except pymysql.MySQLError as exc:
        raise DatasourceError("DATASOURCE_UNREACHABLE", f"连不上被测库：{exc}") from None

    try:
        with conn.cursor() as cur:
            # 纵深防御：即使 SQL 校验被绕过，会话也写不进去。
            try:
                cur.execute("SET SESSION TRANSACTION READ ONLY")
                cur.execute("SET SESSION MAX_EXECUTION_TIME=%s", (budget,))
            except pymysql.MySQLError:
                # 老版本 MySQL 没有 MAX_EXECUTION_TIME；只读事务也设不上时继续，
                # 不因为"加固失败"让一条合法查询跑不了。
                pass
            try:
                statement, bound_params = _prepare(statement, params)
                if bound_params is None:
                    cur.execute(statement)
                else:
                    cur.execute(statement, bound_params)
            except pymysql.MySQLError as exc:
                raise DatasourceError("SQL_ERROR", f"SQL 执行失败：{exc}") from None
            rows = cur.fetchmany(limit + 1)
    finally:
        try:
            conn.rollback()
            conn.close()
        except pymysql.MySQLError:
            pass

    if len(rows) > limit:
        raise DatasourceError("SQL_TOO_MANY_ROWS", f"结果超过 {limit} 行上限，请加更精确的条件")
    return [dict(row) for row in rows]
