# -*- coding: utf-8 -*-
"""构建第二套被测系统变体（同一实现、不同配置与数据）：

    python scripts/env/build_variant.py --base snapshot_v1 --db ry_asset_variant --code variant_v1

变体差异：
 1. 组织树多一层「校区」：新建校区节点，把原有顶层部门挂到它下面；
 2. 隐藏「设备附件档案」菜单（侧边栏不再出现该模块）；
 3. 把「实验室管理」改名为「实验场所管理」。
"""
import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from scripts.env.build_snapshot import dump_schema  # noqa: E402
from scripts.env.env_common import (  # noqa: E402
    auto_increment, checksums, connect, copy_uploads, dump, fingerprint, import_sql, load_config,
    normalize_auto_increment, row_counts, schema_fingerprint, tables,
    uploads_manifest,
)


def ensure_database(name, config):
    conn = connect("mysql", config)
    cur = conn.cursor()
    cur.execute(f"CREATE DATABASE IF NOT EXISTS `{name}` DEFAULT CHARACTER SET utf8mb4 "
                "COLLATE utf8mb4_general_ci")
    cur.close()
    conn.close()


def clear(conn, db):
    cur = conn.cursor()
    cur.execute("SET FOREIGN_KEY_CHECKS=0")
    for table in tables(conn, db):
        cur.execute(f"DELETE FROM `{table}`")
    cur.execute("SET FOREIGN_KEY_CHECKS=1")
    conn.commit()
    cur.close()


def transform(conn):
    cur = conn.cursor()
    # 1) 校区层
    cur.execute("SELECT dept_id FROM sys_dept WHERE dept_name='东校区' LIMIT 1")
    row = cur.fetchone()
    if row:
        campus_id = row[0]
    else:
        # 固定时间基准：变体快照也要可重复（P12 两次重建必须得到同一指纹）。
        # 用 NOW() 会让「同结构同数据」的快照每次重建都换一个 checksum，无法证明幂等。
        cur.execute(
            "INSERT INTO sys_dept (parent_id, ancestors, dept_name, order_num, leader, status, "
            "del_flag, create_by, create_time) VALUES (0, '0', '东校区', 1, '校区负责人', '0', '0', "
            "'variant', '2026-12-01 09:00:00')"
        )
        campus_id = cur.lastrowid
    cur.execute("SELECT dept_id FROM sys_dept WHERE parent_id=0 AND dept_id<>%s AND del_flag='0'",
                (campus_id,))
    tops = [r[0] for r in cur.fetchall()]
    for dept_id in tops:
        cur.execute("UPDATE sys_dept SET parent_id=%s, ancestors=CONCAT('0,', %s) WHERE dept_id=%s",
                    (campus_id, campus_id, dept_id))
    # 2) 隐藏附件档案菜单
    cur.execute("UPDATE sys_menu SET visible='1' WHERE menu_name LIKE '%附件%'")
    hidden = cur.rowcount
    # 3) 实验室 → 实验场所
    cur.execute("UPDATE sys_menu SET menu_name='实验场所管理' WHERE menu_name='实验室管理'")
    renamed = cur.rowcount
    conn.commit()
    cur.close()
    return {"campus_id": campus_id, "reparented": len(tops),
            "hidden_menus": hidden, "renamed": renamed}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", default="snapshot_v1")
    parser.add_argument("--db", default="ry_asset_variant")
    parser.add_argument("--code", default="variant_v1")
    args = parser.parse_args()

    config = load_config()
    base_dir = Path(config["snapshot_dir"]) / args.base
    meta = json.loads((base_dir / "meta.json").read_text(encoding="utf-8"))

    ensure_database(args.db, config)
    conn = connect(args.db, config)
    clear(conn, args.db)
    conn.close()
    import_sql(args.db, base_dir / "schema.sql", config, init="SET FOREIGN_KEY_CHECKS=0")
    import_sql(args.db, base_dir / "data.sql", config, init="SET FOREIGN_KEY_CHECKS=0",
               single_transaction=True)

    conn = connect(args.db, config)
    cur = conn.cursor()
    for table, value in meta["auto_increment"].items():
        cur.execute(f"ALTER TABLE `{table}` AUTO_INCREMENT={int(value)}")
    cur.close()
    stats = transform(conn)
    conn.close()
    print("变体转换：", stats)

    conn = connect(args.db, config)
    variant_meta = {
        "code": args.code,
        "base": args.base,
        "source": args.db,
        "built_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        # P12：变体与基线共用结构与策略，但组织树/菜单不同（只改数据，不改 DDL）。
        # 这三个字段必须从基线继承，否则恢复前的兼容性预检会把变体快照判成旧快照。
        "schema_version": meta.get("schema_version"),
        "schema_fingerprint": meta.get("schema_fingerprint"),
        "policy_fingerprint": meta.get("policy_fingerprint"),
        "seed_version": meta.get("seed_version"),
        "profile": "env_variant",
        "row_counts": row_counts(conn, args.db),
        "auto_increment": auto_increment(conn, args.db),
        "checksums": checksums(conn, args.db),
        "fingerprint": fingerprint(conn, args.db),
        "tables": tables(conn, args.db),
        "variant": stats,
    }
    conn.close()

    # 变体转换会新增 sys_dept 行；若基线自增起点恰好等于新行 ID，下一次插入会撞主键。
    conn = connect(args.db, config)
    variant_meta["auto_increment"], raised = normalize_auto_increment(
        conn, args.db, variant_meta["auto_increment"])
    variant_meta["auto_increment_raised"] = raised
    actual_schema = schema_fingerprint(conn, args.db)
    conn.close()
    if meta.get("schema_fingerprint") and actual_schema != meta["schema_fingerprint"]:
        raise SystemExit("变体库结构指纹与基线不一致：先对齐迁移再重建变体")

    out = Path(config["snapshot_dir"]) / args.code
    out.mkdir(parents=True, exist_ok=True)
    # 变体与基线共用同一份上传内容（变体只改组织树与菜单，不产生新附件）
    upload_files, upload_bytes = copy_uploads(base_dir / "uploads", out / "uploads")
    variant_meta["uploads"] = {
        "files": upload_files,
        "bytes": upload_bytes,
        "source": str(base_dir / "uploads"),
        "manifest": uploads_manifest(out / "uploads"),
    }
    # schema 也要从变体库重新导出：只写 data.sql 会让 out/schema.sql 停在上一次构建，
    # 恢复时用旧结构导入新数据（P7 加列后 059 的列会直接丢）。2026-12-07 实测发现。
    dump_schema(args.db, out / "schema.sql", config)
    dump(args.db, out / "data.sql", config)
    (out / "meta.json").write_text(json.dumps(variant_meta, ensure_ascii=False, indent=2),
                                   encoding="utf-8")
    print(f"变体快照 {args.code}：指纹 {variant_meta['fingerprint'][:16]}… → {out}")
    print(f"  上传目录 {upload_files} 个文件 / {upload_bytes} 字节（继承 {args.base}）")


if __name__ == "__main__":
    main()
