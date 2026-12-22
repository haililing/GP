"""apply_sql.py — 把 sql/domain 下的迁移脚本按顺序应用到多个 A 库。

A 改造的结构同时存在于 4 个库（`ry_asset_verify_20261122` 主库 + `ry_asset_env_a` / `ry_asset_env_b` /
`ry_asset_variant` 三个环境库），手改一处就会漂移，所以迁移一律：

```powershell
# 1) 演练库先走 apply → rollback → re-apply（全 exit 0 才算合格）
.venv\\Scripts\\python.exe scripts\\a\\apply_sql.py 057_xxx.sql ry_asset_p6_rehearsal
.venv\\Scripts\\python.exe scripts\\a\\apply_sql.py 057_xxx_rollback.sql ry_asset_p6_rehearsal
.venv\\Scripts\\python.exe scripts\\a\\apply_sql.py 057_xxx.sql ry_asset_p6_rehearsal

# 2) 四个真实 A 库一起应用
.venv\\Scripts\\python.exe scripts\\a\\apply_sql.py 057_xxx.sql ry_asset_env_a ry_asset_verify_20261122 ry_asset_env_b ry_asset_variant

# 3) 结构变了就重建快照，否则 Worker 恢复后回到升级前
.venv\\Scripts\\python.exe scripts/verify/sut_a_redesign/bootstrap_env.py --all snapshot_v1
```

行为：按库连接（凭据从 `.local` 读、不打印）→ 把 SQL 文件切成单条语句 → 逐条执行；
某条失败就打印「第几条 + MySQL 原文」并跳过这个库的剩余语句，最后逐库汇总 OK/FAIL。
迁移文件自带守卫（`information_schema` 判断列/索引/表是否存在），所以同一个文件可以重复执行，
修好失败点后直接重跑即可。

用法：
    .venv\\Scripts\\python.exe scripts\\a\\apply_sql.py <sql 文件名或绝对路径> <db> [db...]
"""
from __future__ import annotations

import os
import pathlib
import re
import sys

# 脚本从 .local/aredesign/tools/ 移到 scripts/a/：仓库根从 parents[3] 变成 parents[2]。
# 这里两种位置都认，避免有人在旧位置留副本时读到错的根。
_here = pathlib.Path(__file__).resolve()
PF = _here.parents[2] if _here.parent.name == "a" else _here.parents[3]

# 迁移文件在被测系统仓库（D:\RuoYi-Vue\sql\domain），平台仓库只放脚本。
# 换机器/换盘时用环境变量 SUT_SQL_DIR 覆盖，不用改代码。
SUT_SQL_DIR = pathlib.Path(os.environ.get("SUT_SQL_DIR", r"D:\RuoYi-Vue\sql\domain"))


def _dsn() -> dict:
    """从 .local 读 A 库连接（与 pytest 用的同一份），不打印任何口令。"""
    sys.path.insert(0, str(PF / "scripts" / "verify" / "sut_a_redesign"))
    from config import load_runtime  # noqa: PLC0415

    raw = load_runtime().db
    return {
        "host": raw.host,
        "port": int(raw.port),
        "user": raw.user,
        "password": raw.password or "",
        "charset": "utf8mb4",
        "autocommit": True,
    }


def split_sql(sql_text: str) -> list[str]:
    """按分号切语句，跳过注释与字符串内的分号（迁移里有中文注释、JSON 字面量与 CHECK 字符串）。"""
    statements: list[str] = []
    buf: list[str] = []
    in_single = in_double = in_line = in_block = False
    i = 0
    while i < len(sql_text):
        ch = sql_text[i]
        nxt = sql_text[i + 1] if i + 1 < len(sql_text) else ""
        if in_line:
            buf.append(ch)
            if ch == "\n":
                in_line = False
            i += 1
            continue
        if in_block:
            buf.append(ch)
            if ch == "*" and nxt == "/":
                buf.append(nxt)
                i += 2
                in_block = False
                continue
            i += 1
            continue
        if in_single:
            buf.append(ch)
            if ch == "\\" and nxt:
                buf.append(nxt)
                i += 2
                continue
            if ch == "'" and nxt == "'":
                buf.append(nxt)
                i += 2
                continue
            if ch == "'":
                in_single = False
            i += 1
            continue
        if in_double:
            buf.append(ch)
            if ch == '"':
                in_double = False
            i += 1
            continue
        if ch == "-" and nxt == "-":
            in_line = True
            buf.extend([ch, nxt])
            i += 2
            continue
        if ch == "#":
            in_line = True
            buf.append(ch)
            i += 1
            continue
        if ch == "/" and nxt == "*":
            in_block = True
            buf.extend([ch, nxt])
            i += 2
            continue
        if ch == "'":
            in_single = True
            buf.append(ch)
            i += 1
            continue
        if ch == '"':
            in_double = True
            buf.append(ch)
            i += 1
            continue
        if ch == ";":
            _push(statements, buf)
            i += 1
            continue
        buf.append(ch)
        i += 1
    _push(statements, buf)
    return statements


def _push(statements: list[str], buf: list[str]) -> None:
    stmt = "".join(buf).strip()
    buf.clear()
    if not stmt:
        return
    without_comments = re.sub(r"/\*.*?\*/", "", stmt, flags=re.S)
    without_comments = re.sub(r"(?m)^\s*(--|#).*$", "", without_comments)
    if without_comments.strip():
        statements.append(stmt)


def main() -> int:
    if len(sys.argv) < 3:
        print(__doc__)
        return 2
    path = pathlib.Path(sys.argv[1])
    if not path.is_absolute():
        # 迁移文件在被测系统仓库里（SUT_SQL_DIR，默认 D:\RuoYi-Vue\sql\domain），平台仓库只放脚本
        for base in (SUT_SQL_DIR, PF / "sql" / "domain"):
            if (base / path).exists():
                path = base / path
                break
        else:
            path = SUT_SQL_DIR / path
    if not path.exists():
        print(f"找不到 SQL 文件：{path}")
        return 2

    import pymysql  # noqa: PLC0415

    statements = split_sql(path.read_text(encoding="utf-8"))
    dsn = _dsn()
    failed: list[str] = []
    for db_name in sys.argv[2:]:
        conn = pymysql.connect(database=db_name, **dsn)
        try:
            with conn.cursor() as cur:
                for index, stmt in enumerate(statements, start=1):
                    try:
                        cur.execute(stmt)
                    except Exception as exc:  # noqa: BLE001 - 要 MySQL 原文，不要包一层
                        print(f"FAIL {db_name} <- {path.name} 第 {index} 条：{exc}")
                        print("  语句：" + " ".join(stmt.split())[:400])
                        failed.append(db_name)
                        break
        finally:
            conn.close()
        if db_name not in failed:
            print(f"OK   {db_name} <- {path.name}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
