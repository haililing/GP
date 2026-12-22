# -*- coding: utf-8 -*-
"""扫描 SUT 数据库里的中文乱码（U+FFFD 替换字符），有命中就以非 0 退出。

背景：2026-11-30 发现 SUT-B 的中文全部损坏成 U+FFFD —— 002_seed.sql 是「GBK 文本被
当作 UTF-8 解码」的产物，导入后菜单/仪器名/部门名等 347 个单元格不可读，而 UI 用例按
data-testid 定位、不断言中文，所以 9/9 全绿也没报错。这个检查补的就是这个盲区。
（SUT-B 已于 2026-12-06 整体退役；这段事故史保留，因为 A 的库同样可能被这样写坏。）

    python scripts/verify/scan_mojibake.py                  # 扫全部 SUT 库（A 主库 + 各环境库）
    python scripts/verify/scan_mojibake.py --db ry_asset_env_a
    python scripts/verify/scan_mojibake.py --quiet          # 只打结论行

退出码：0 = 干净；1 = 有命中；2 = 连不上库。
"""
import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from scripts.env.env_common import connect, load_config  # noqa: E402

TEXT_TYPES = ("varchar", "char", "text", "mediumtext", "longtext", "tinytext")
REPLACEMENT = "CONVERT(0xEFBFBD USING utf8mb4)"


def default_dbs(config):
    dbs = [config.get("source_db")]
    dbs += [env["db"] for env in config.get("environments", {}).values()]
    seen = []
    for db in dbs:
        if db and db not in seen:
            seen.append(db)
    return seen


def scan(db):
    """返回 (表数, [(表, 列, 命中行数)])。"""
    conn = connect(db)
    cur = conn.cursor()
    cur.execute(
        "SELECT table_name FROM information_schema.tables "
        "WHERE table_schema=%s AND table_type='BASE TABLE' ORDER BY table_name", (db,))
    tables = [r[0] for r in cur.fetchall()]
    hits = []
    try:
        for table in tables:
            cur.execute(
                "SELECT column_name FROM information_schema.columns "
                "WHERE table_schema=%s AND table_name=%s AND data_type IN %s",
                (db, table, TEXT_TYPES))
            for (column,) in cur.fetchall():
                cur.execute(
                    "SELECT COUNT(*) FROM `%s` WHERE INSTR(`%s`, %s) > 0" % (table, column, REPLACEMENT))
                count = cur.fetchone()[0]
                if count:
                    hits.append((table, column, count))
    finally:
        conn.close()
    return len(tables), hits


def main(argv=None):
    parser = argparse.ArgumentParser(description="扫描 SUT 库中文乱码（U+FFFD）")
    parser.add_argument("--db", action="append", dest="dbs", help="只扫指定库，可重复")
    parser.add_argument("--quiet", action="store_true", help="只输出结论行")
    parser.add_argument("--json", action="store_true", help="输出 JSON")
    args = parser.parse_args(argv)

    try:
        config = load_config()
    except SystemExit:
        print("缺少 .local/env.json，无法确定数据库清单", file=sys.stderr)
        return 2

    dbs = args.dbs or default_dbs(config)
    report = {}
    total = 0
    try:
        for db in dbs:
            try:
                table_count, hits = scan(db)
            except Exception as exc:  # noqa: BLE001
                print("FAIL %s: 连不上或查不了（%s）" % (db, exc), file=sys.stderr)
                return 2
            report[db] = {"tables": table_count, "hits": hits}
            total += sum(h[2] for h in hits)
            if args.quiet:
                # 给脚本/CI 吃：纯 ASCII，避开控制台代码页（X-3）
                for table, column, count in hits:
                    print("BAD %s.%s.%s=%d" % (db, table, column, count))
            elif hits:
                print("-- %s（%d 张表）" % (db, table_count))
                for table, column, count in hits:
                    print("   BAD %-28s %-22s %d 行" % (table, column, count))
            else:
                print("OK %s（%d 张表，0 命中）" % (db, table_count))
    except KeyboardInterrupt:
        return 2

    if args.json:
        print(json.dumps({"total": total, "databases": report}, ensure_ascii=False, indent=2))
        return 0 if total == 0 else 1

    if args.quiet:
        if total:
            print("mojibake: %d cells in %d databases" % (total, len(dbs)))
            return 1
        print("clean: %d databases, 0 U+FFFD" % len(dbs))
        return 0

    if total:
        print("\n乱码命中 %d 处：先修数据源（种子/SQL 生成脚本），再重建快照，"
              "用 --quiet 复核。" % total)
        return 1
    print("\n全部干净：%d 个库，0 处 U+FFFD" % len(dbs))
    return 0


if __name__ == "__main__":
    sys.exit(main())
