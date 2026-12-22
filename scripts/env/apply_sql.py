# -*- coding: utf-8 -*-
"""按语句应用一份编号 SQL（SUT 库）。

为什么不用 `mysql < file`：Windows 控制台与重定向会把 UTF-8 中的中文变成 GBK；
这里读文件用 UTF-8、连接用 utf8mb4，注释先剥掉，再逐条执行。

用法：
  .venv\\Scripts\\python.exe -B scripts\\env\\apply_sql.py --db ry_asset_env_a --file D:\\RuoYi-Vue\\sql\\domain\\047_x.sql
  ... --dry-run     只打印将执行的语句数与前两条
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import pymysql

ROOT = Path(__file__).resolve().parents[2]


def statements(sql_text: str) -> list[str]:
    # 去掉整行注释（本项目 SQL 注释一律单独成行）
    lines = []
    for line in sql_text.splitlines():
        if line.strip().startswith("--"):
            continue
        lines.append(line)
    body = "\n".join(lines)
    return [s.strip() for s in body.split(";") if s.strip()]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", required=True)
    ap.add_argument("--file", required=True)
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    path = Path(args.file)
    stmts = statements(path.read_text(encoding="utf-8"))
    print(f"file={path.name} statements={len(stmts)} db={args.db}")
    if args.dry_run:
        for s in stmts[:2]:
            print("---")
            print(s[:400])
        return 0

    env = json.loads((ROOT / ".local" / "env.json").read_text(encoding="utf-8"))
    cred = json.loads((ROOT / ".local" / "ruoyi-db-credentials.json").read_text(encoding="utf-8"))
    sys.path.insert(0, str(ROOT))
    from scripts.env.dblock import db_write_lock

    # 编号 SQL 会改结构/数据：和整库恢复共用同一把命名锁，Worker 跑任务时这里直接失败。
    with db_write_lock(args.db, config=env, timeout=600.0, owner=f"apply_sql:{path.name}"):
        return _apply(args, path, stmts, env, cred)


def _apply(args, path, stmts, env, cred) -> int:
    conn = pymysql.connect(host=env["mysql"]["host"], port=env["mysql"]["port"], user=cred["user"],
                           password=cred["password"], database=args.db, charset="utf8mb4",
                           autocommit=False)
    done = 0
    try:
        with conn.cursor() as cur:
            for idx, stmt in enumerate(stmts, 1):
                cur.execute(stmt)
                done = idx
        conn.commit()
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print(f"FAILED at statement {done + 1}: {exc}")
        print("rolled back")
        return 1
    finally:
        conn.close()
    print(f"applied {done} statements -> {args.db}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
