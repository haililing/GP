# -*- coding: utf-8 -*-
"""把环境恢复成快照状态：先校验兼容性 → 清表 → 灌数据 → 恢复自增 → 写环境探针 →
清 Redis/上传目录 → 逐项校验。

    python scripts/env/restore.py --env env_a --snapshot snapshot_v1
    python scripts/env/restore.py --env env_a --snapshot snapshot_v1 --target-db ry_asset_p12_rehearsal --create

P12 起恢复前必须先过「兼容性三件套」，任一不通过就**在删任何数据之前**拒绝：

1. 结构指纹（信息模式里的列 + 索引）与快照 meta 一致；
2. 业务策略指纹（`asset_approval_policy` 的阈值/节点顺序）与快照 meta 一致；
3. 上传目录清单（文件数/字节/内容 sha256）与快照 meta 一致。

为什么必须先校验再删：`restore` 的第一步是整库 DELETE。等导完 data.sql 才发现表结构是旧快照，
数据已经没了，只能靠备份回滚 —— 这正是「旧快照不能悄悄恢复旧规则」要防的事。
"""
import argparse
import json
import time
from pathlib import Path
import sys

import pymysql

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from scripts.env.env_common import (  # noqa: E402
    SnapshotError,
    clear_upload,
    connect,
    fingerprint,
    flush_redis,
    import_sql,
    load_config,
    policy_fingerprint,
    restore_uploads,
    schema_fingerprint,
    tables,
    uploads_manifest,
)


def _db_exists(db, config):
    conn = connect("information_schema", config)
    cur = conn.cursor()
    cur.execute("SELECT SCHEMA_NAME FROM information_schema.SCHEMATA WHERE SCHEMA_NAME=%s", (db,))
    found = cur.fetchone() is not None
    cur.close()
    conn.close()
    return found


def _create_database(db, snapshot_dir, config):
    if not _db_exists(db, config):
        conn = connect("information_schema", config)
        cur = conn.cursor()
        cur.execute(
            f"CREATE DATABASE `{db}` DEFAULT CHARACTER SET utf8mb4 COLLATE utf8mb4_general_ci")
        cur.close()
        conn.close()
    import_sql(db, snapshot_dir / "schema.sql", config, init="SET FOREIGN_KEY_CHECKS=0")


def preflight(db, snapshot_dir, meta, config, force=False, check_policy=True):
    """兼容性预检：不通过就不许进入删除阶段。返回可写入证据的字典。

    ``check_policy=False`` 只用于「目标库刚按快照 schema 新建」的演练：那时库里还没有
    数据，策略表必然为空，拿空表指纹去比快照的策略指纹只会得到假拒绝。真实环境恢复
    一律 check_policy=True。
    """
    conn = connect(db, config)
    try:
        current_schema = schema_fingerprint(conn, db)
        current_policy = policy_fingerprint(conn, db) if check_policy else ""
        current_tables = tables(conn, db)
    finally:
        conn.close()
    problems = []
    expected_schema = meta.get("schema_fingerprint") or ""
    expected_policy = meta.get("policy_fingerprint") or ""
    if not expected_schema:
        problems.append("快照 meta 缺少 schema_fingerprint（P12 之前的旧快照）")
    elif expected_schema != current_schema:
        problems.append(
            f"结构指纹不一致：当前库 {current_schema[:16]}… / 快照 {expected_schema[:16]}…")
    if check_policy and expected_policy and current_policy and expected_policy != current_policy:
        problems.append(
            f"审批策略指纹不一致：当前 {current_policy[:16]}… / 快照 {expected_policy[:16]}…")
    missing_tables = sorted(set(meta.get("tables") or []) - set(current_tables))
    if missing_tables:
        problems.append(f"当前库缺少快照中的表：{missing_tables[:6]}")
    detail = {
        "schema_match": bool(expected_schema) and expected_schema == current_schema,
        "policy_match": (not check_policy) or (not expected_policy) or (not current_policy)
        or expected_policy == current_policy,
        "policy_checked": check_policy,
        "current_schema": current_schema,
        "expected_schema": expected_schema,
        "current_policy": current_policy,
        "expected_policy": expected_policy,
        "missing_tables": missing_tables,
        "problems": problems,
    }
    if problems and not force:
        raise SnapshotError(
            "快照与当前运行服务不兼容，已在删除数据之前拒绝恢复：" + "；".join(problems)
            + "。请先对齐迁移并重建快照（bootstrap_env.py --all <code>），不要用 --force 掩盖。")
    return detail


def _auto_increment_issues(conn, db, meta):
    """自增不能落后于实际最大 ID：恢复后新插入若撞旧 ID，会静默复用历史主键。"""
    conn.select_db(db)
    cur = conn.cursor()
    cur.execute(
        "SELECT table_name, column_name FROM information_schema.columns "
        "WHERE table_schema=%s AND extra LIKE '%%auto_increment%%'", (db,))
    columns = cur.fetchall()
    issues = []
    for table, column in columns:
        expected = (meta.get("auto_increment") or {}).get(table)
        if expected is None:
            continue
        cur.execute(f"SELECT IFNULL(MAX(`{column}`), 0) FROM `{table}`")
        maximum = int(cur.fetchone()[0] or 0)
        if int(expected) <= maximum:
            issues.append({"table": table, "auto_increment": int(expected), "max_id": maximum})
    cur.close()
    return issues


def _probe_table_exists(conn, db):
    cur = conn.cursor()
    cur.execute(
        "SELECT COUNT(*) FROM information_schema.tables "
        "WHERE table_schema=%s AND table_name='asset_env_probe'", (db,))
    found = int((cur.fetchone() or [0])[0]) > 0
    cur.close()
    return found


def seed_env_probe(db, env_code, config):
    """在目标库写「环境探针」：`asset_env_probe(env_code, marker, seeded_at)`。

    作用只有一个——让 Worker 的库断言能自证数据来源：`select marker, database() ...`
    必须同时给出 `AREDESIGN-<env_code>` 和本环境的库名。没有它，"这条断言到底连的是哪台
    环境的库"只能靠人回忆；`ry_asset_env_a` 被冻结在每条用例里的那段时间，就是这么错的。

    三种结果必须分得开（否则"迁移没应用"会伪装成"恢复成功"）：

    - `seeded=True`：写成功；
    - `seeded=False` + `reason`：表不存在 → 迁移 073 还没应用到该库。恢复继续，但结果里
      明写 `table_missing`，验收时要把它当"依赖未满足"看待；
    - 表存在但写入失败 → 直接抛 `SnapshotError`，让恢复失败。**不许静默**：
      表在、却没写进去，等于环境探针是坏的，而后面任何"来源正确"的验证都会是假的。

    演练（`--target-db`）同样写，`env_code` 用被演练的环境名（不是目标库名）：探针回答的是
    「这份数据属于哪个环境」，代跑库只是同一份环境的替身。
    """
    env_code = (env_code or "").strip()
    if not env_code:
        raise SnapshotError("环境探针缺少 env_code，拒绝写入无法追溯来源的标记")
    # 与 platform_app.env_service.env_marker 必须逐字一致（大写、前缀 AREDESIGN-）：
    # 恢复端写什么，Worker 的库断言就拿同一个字符串去比，两边不一致等于探针作废。
    marker = f"AREDESIGN-{env_code.upper()}"
    conn = connect(db, config)
    try:
        if not _probe_table_exists(conn, db):
            return {
                "seeded": False,
                "table_missing": True,
                "env_code": env_code,
                "marker": marker,
                "reason": "asset_env_probe 不存在（迁移 073 未应用到该库）；恢复继续，"
                          "但环境探针断言不可用",
            }
        conn.select_db(db)
        cur = conn.cursor()
        try:
            cur.execute("DELETE FROM `asset_env_probe`")
            cur.execute(
                "INSERT INTO `asset_env_probe` (env_code, marker, seeded_at) "
                "VALUES (%s, %s, NOW())", (env_code, marker))
        except pymysql.MySQLError as exc:
            raise SnapshotError(
                f"环境探针写入失败（表存在但标记没落地，恢复不可信）：{exc}") from None
        finally:
            cur.close()
    finally:
        conn.close()
    return {
        "seeded": True,
        "table_missing": False,
        "env_code": env_code,
        "marker": marker,
    }


def restore(env_code, snapshot_code, verbose=True, target_db=None, upload_dir=None,
            force=False, create_target=False, redis_db="auto"):
    """对外入口。整库恢复是「DELETE 全表 + 导入」，必须独占目标库的写权。

    互斥为什么放在这一层：`scripts/verify` 的探针、pytest 夹具、初始化/清理脚本都会写同一个库，
    它们和恢复分处不同进程，靠 threading.Lock 拦不住。锁的细节与「为什么用 MySQL 命名锁」
    见 `scripts/env/dblock.py`。

    重入说明：Worker 任务期间已经以 `lease:{id}` 持有同一把锁，任务内的用例级恢复会走同进程
    重入路径（不重新 GET_LOCK），不会被自己锁死。
    """
    from scripts.env.dblock import db_write_lock

    config = load_config()
    db = target_db or config["environments"][env_code]["db"]
    with db_write_lock(db, config=config, timeout=900.0,
                       owner=f"restore:{env_code}:{snapshot_code}"):
        return _restore(env_code, snapshot_code, verbose=verbose, target_db=target_db,
                        upload_dir=upload_dir, force=force, create_target=create_target,
                        redis_db=redis_db)


def _restore(env_code, snapshot_code, verbose=True, target_db=None, upload_dir=None,
             force=False, create_target=False, redis_db="auto"):
    config = load_config()
    env = config["environments"][env_code]
    db = target_db or env["db"]
    up_dir = Path(upload_dir or env["upload_dir"])
    snapshot_dir = Path(config["snapshot_dir"]) / snapshot_code
    meta_path = snapshot_dir / "meta.json"
    if not meta_path.exists():
        raise SnapshotError(f"快照不存在或缺少 meta.json：{snapshot_dir}")
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    for name in ("data.sql", "schema.sql"):
        if not (snapshot_dir / name).exists():
            raise SnapshotError(f"快照缺少 {name}：{snapshot_dir}")

    started = time.monotonic()
    if create_target and target_db:
        _create_database(db, snapshot_dir, config)

    check = preflight(db, snapshot_dir, meta, config, force=force,
                      check_policy=not create_target)

    mark = time.monotonic()
    conn = connect(db, config)
    cur = conn.cursor()
    cur.execute("SET autocommit=0")
    cur.execute("SET FOREIGN_KEY_CHECKS=0")
    for table in tables(conn, db):
        cur.execute(f"DELETE FROM `{table}`")
    cur.execute("SET FOREIGN_KEY_CHECKS=1")
    conn.commit()
    cur.close()
    conn.close()
    truncate_ms = int((time.monotonic() - mark) * 1000)

    mark = time.monotonic()
    import_sql(db, snapshot_dir / "data.sql", config, init="SET FOREIGN_KEY_CHECKS=0", single_transaction=True)
    import_ms = int((time.monotonic() - mark) * 1000)

    mark = time.monotonic()
    conn = connect(db, config)
    cur = conn.cursor()
    for table, value in meta["auto_increment"].items():
        cur.execute(f"ALTER TABLE `{table}` AUTO_INCREMENT={int(value)}")
    cur.close()
    conn.close()
    auto_ms = int((time.monotonic() - mark) * 1000)

    mark = time.monotonic()
    # 环境探针必须在**指纹校验之前**写：它随后会被指纹排除，但顺序写反（先校验后写）
    # 会让「探针没写进去」在恢复报告里完全看不出来——而探针就是"数据来源"的唯一证据。
    env_probe = seed_env_probe(db, env_code, config)
    probe_ms = int((time.monotonic() - mark) * 1000)

    mark = time.monotonic()
    # 演练（--target-db）默认不碰环境的 Redis：验证的是快照内容，不是替身环境的缓存。
    index = env["redis_db"] if redis_db == "auto" and not target_db else redis_db
    if index is not None and index != "auto":
        flush_redis(index, config)
    clear_upload(up_dir)
    # 清空之后必须把快照里的文件放回来：库里的附件行还在，文件没了就是"有行无图"。
    upload_files, upload_bytes = restore_uploads(snapshot_dir, up_dir)
    side_ms = int((time.monotonic() - mark) * 1000)

    mark = time.monotonic()
    conn = connect(db, config)
    actual = fingerprint(conn, db)
    actual_schema = schema_fingerprint(conn, db)
    auto_issues = _auto_increment_issues(conn, db, meta)
    conn.close()
    verify_ms = int((time.monotonic() - mark) * 1000)

    expected_uploads = (meta.get("uploads") or {}).get("manifest") or {}
    actual_uploads = uploads_manifest(up_dir)
    uploads_ok = (
        not expected_uploads
        or (expected_uploads.get("sha256") == actual_uploads["sha256"]
            and expected_uploads.get("files") == actual_uploads["files"])
    )

    total_ms = int((time.monotonic() - started) * 1000)
    ok = actual == meta["fingerprint"]
    schema_ok = actual_schema == meta.get("schema_fingerprint")
    if verbose:
        print(f"[{env_code}] 恢复 {snapshot_code}：总 {total_ms} ms "
              f"(清表 {truncate_ms} / 导入 {import_ms} / 自增 {auto_ms} / "
              f"探针 {probe_ms} / Redis+目录 {side_ms} / 校验 {verify_ms})")
        print(f"  上传目录 {upload_files} 个文件 / {upload_bytes} 字节（来自快照）")
        print(f"  环境探针 {env_probe['marker']} → {'已写入' if env_probe['seeded'] else '未写入'}"
              + ("（asset_env_probe 不存在：迁移 073 未应用）" if env_probe["table_missing"] else ""))
        print(f"  数据指纹 {actual[:16]}…  期望 {meta['fingerprint'][:16]}…  一致={ok}")
        print(f"  结构指纹 {actual_schema[:16]}…  一致={schema_ok}")
        print(f"  文件清单 {actual_uploads['sha256'][:16]}…  一致={uploads_ok}")
        if auto_issues:
            print(f"  自增落后 {len(auto_issues)} 张表：{auto_issues[:3]}")
    if not ok:
        raise SnapshotError(f"恢复后指纹不一致：实际 {actual[:16]}… 期望 {meta['fingerprint'][:16]}…")
    if not schema_ok:
        raise SnapshotError("恢复后结构指纹不一致：快照结构没有真正落到目标库")
    if not uploads_ok:
        raise SnapshotError(
            "恢复后上传文件清单不一致：库里的附件行与磁盘文件不是同一份快照")
    if auto_issues:
        raise SnapshotError(f"恢复后自增落后于数据（会复用历史主键）：{auto_issues[:5]}")
    return {
        "env": env_code,
        "target_db": db,
        "snapshot": snapshot_code,
        "total_ms": total_ms,
        "fingerprint": actual,
        "schema_fingerprint": actual_schema,
        "uploads": {"files": actual_uploads["files"], "bytes": actual_uploads["bytes"],
                    "sha256": actual_uploads["sha256"], "manifest_ok": uploads_ok},
        # 环境探针结果：`seeded=False` 只应出现在「073 未应用到该库」，验收时要当依赖未满足看
        "env_probe": env_probe,
        "preflight": check,
        "ok": ok and schema_ok and uploads_ok and not auto_issues,
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--env", default="env_a")
    parser.add_argument("--snapshot", default="snapshot_v1")
    parser.add_argument("--target-db", default=None, help="演练用目标库（不动环境库）")
    parser.add_argument("--upload-dir", default=None, help="演练用上传目录")
    parser.add_argument("--create", action="store_true", help="目标库不存在时按快照 schema 新建")
    parser.add_argument("--force", action="store_true", help="跳过兼容性预检（仅用于已确认的修复）")
    args = parser.parse_args()
    try:
        result = restore(args.env, args.snapshot, target_db=args.target_db,
                         upload_dir=args.upload_dir, force=args.force, create_target=args.create)
        print(json.dumps(result, ensure_ascii=False, indent=2, default=str))
    except SnapshotError as exc:
        print(f"恢复失败：{exc}", flush=True)
        raise SystemExit(1) from exc


if __name__ == "__main__":
    main()
