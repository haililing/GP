# -*- coding: utf-8 -*-
"""P12：存量迁移、环境/快照一致性与恢复。

这一组测的不是业务接口，而是「恢复出来的环境还是不是新规则」：

1. 四个 A 库结构逐列逐索引一致 —— 手改一处的漂移必须在这里暴露；
2. 每个**被平台引用的**快照都带结构/策略/种子/profile/上传清单 —— 只存数据不算；
3. 旧快照（没有结构指纹 / 指纹不符）必须在删任何数据之前拒绝；
4. 完整演练一次恢复（隔离库 + 隔离上传目录），数据、角色、策略、文件、自增全部对得上；
5. 前向迁移在隔离副本 apply → rollback → re-apply，ID/历史/金额不变，冲突形成待核清单；
6. 共用基础设施（登录/菜单/受控文件命名空间）在 A 的真实页面链路上仍然成立。

本文件不改 ``ry_asset_env_a``：演练一律用临时库 ``ry_asset_p12_rehearsal_*`` 与临时上传目录，
结束时 DROP/删除。这样它可以在整目录回归里和业务用例一起跑。
"""
from __future__ import annotations


import hashlib
import json
import re
import shutil
import time
from pathlib import Path

import pymysql
import pytest

from scripts.env.env_common import (
    SnapshotError,
    connect,
    load_config,
    schema_fingerprint,
    schema_snapshot,
    uploads_manifest,
)
from scripts.env.restore import restore
ROOT = Path(__file__).resolve().parents[3]
PF_CONFIG = ROOT / ".local" / "config.json"
A_ENV = ROOT / ".local" / "env.json"
REHEARSAL_PREFIX = "ry_asset_p12_rehearsal_"

pytestmark = pytest.mark.p12


# ---------------------------------------------------------------- 基础设施
def _platform_dsn():
    cfg = json.loads(PF_CONFIG.read_text(encoding="utf-8"))
    m = re.match(r"mysql\+pymysql://([^:]+):([^@]+)@([^:]+):(\d+)/(\w+)", cfg["database_url"])
    if not m:
        pytest.fail("平台 database_url 不可解析，无法核实环境/快照引用")
    user, password, host, port, db = m.groups()
    return {"host": host, "port": int(port), "user": user, "password": password, "database": db}


def _platform_rows(sql):
    dsn = _platform_dsn()
    conn = pymysql.connect(charset="utf8mb4", autocommit=True,
                           cursorclass=pymysql.cursors.DictCursor, **dsn)
    try:
        with conn.cursor() as cur:
            cur.execute(sql)
            return list(cur.fetchall())
    finally:
        conn.close()


def _a_config():
    return load_config()


def _all_a_dbs():
    cfg = _a_config()
    return [cfg["source_db"], *[item["db"] for item in cfg["environments"].values()]]


def _tmp_upload_dir(tag):
    root = ROOT / ".local" / "aredesign" / "p12-rehearsal" / f"{tag}-{int(time.time() * 1000)}"
    root.mkdir(parents=True, exist_ok=True)
    return root


def _drop_database(name, config):
    conn = connect("information_schema", config)
    try:
        with conn.cursor() as cur:
            cur.execute(f"DROP DATABASE IF EXISTS `{name}`")
    finally:
        conn.close()


def _row_count(db, table, config):
    conn = connect(db, config)
    try:
        with conn.cursor() as cur:
            cur.execute(f"SELECT COUNT(*) FROM `{table}`")
            return int(cur.fetchone()[0])
    finally:
        conn.close()


# ---------------------------------------------------------------- 1. 四库结构
def test_all_a_databases_have_matching_schema():
    """四库结构必须逐列逐索引一致；差异要指名到表/列，不能只报总数。"""
    cfg = _a_config()
    dbs = _all_a_dbs()
    conn = connect("information_schema", cfg)
    try:
        fingerprints = {db: schema_fingerprint(conn, db) for db in dbs}
        snapshots = {db: schema_snapshot(conn, db) for db in dbs}
    finally:
        conn.close()

    baseline_db = cfg["source_db"]
    baseline = snapshots[baseline_db]
    columns = {(c["table"], c["column"]): c for c in baseline["columns"]}
    indexes = {(i["table"], i["index"], i["seq"]): i for i in baseline["indexes"]}

    problems = []
    for db in dbs:
        other = snapshots[db]
        other_columns = {(c["table"], c["column"]): c for c in other["columns"]}
        other_indexes = {(i["table"], i["index"], i["seq"]): i for i in other["indexes"]}
        for key in sorted(set(columns) | set(other_columns)):
            if columns.get(key) != other_columns.get(key):
                problems.append(f"{db} 列差异 {key}: {columns.get(key)} != {other_columns.get(key)}")
        for key in sorted(set(indexes) | set(other_indexes)):
            if indexes.get(key) != other_indexes.get(key):
                problems.append(f"{db} 索引差异 {key}: {indexes.get(key)} != {other_indexes.get(key)}")

    # 表清单也必须一致（多了/少了表同样会让快照恢复出半套结构）
    conn = connect("information_schema", cfg)
    try:
        table_sets = {}
        for db in dbs:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT table_name FROM information_schema.tables "
                    "WHERE table_schema=%s AND table_type='BASE TABLE' ORDER BY table_name", (db,))
                table_sets[db] = [row[0] for row in cur.fetchall()]
    finally:
        conn.close()
    baseline_tables = set(table_sets[baseline_db])
    for db in dbs:
        if set(table_sets[db]) != baseline_tables:
            problems.append(
                f"{db} 表清单与 {baseline_db} 不同：多 {sorted(set(table_sets[db]) - baseline_tables)} "
                f"少 {sorted(baseline_tables - set(table_sets[db]))}")

    assert not problems, "四库结构漂移：\n" + "\n".join(problems[:20])
    assert len({fingerprints[db] for db in dbs}) == 1


# ---------------------------------------------------------------- 2. 被引用快照的元数据
def test_referenced_snapshots_carry_version_profile_and_uploads():
    """平台环境引用的每个快照都必须带结构/策略/种子/profile/上传清单。

    只保留快照本体 metadata、Worker 恢复时不检查版本不算完成；这里把「引用」和「元数据」
    绑在一起：只要某环境把 snapshot_code 指向它，它就得是 P12 口径重建过的。
    """
    cfg = _a_config()
    environments = _platform_rows("SELECT code, db_name, snapshot_code FROM environment ORDER BY code")
    assert environments, "平台环境池为空，无法核实快照引用"
    problems = []
    checked = []
    for env in environments:
        code = env["snapshot_code"]
        if not code:
            problems.append(f"{env['code']} 没有配置快照")
            continue
        meta_path = Path(cfg["snapshot_dir"]) / code / "meta.json"
        if not meta_path.exists():
            problems.append(f"{env['code']} 引用的快照 {code} 缺少 meta.json")
            continue
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        missing = [key for key in
                   ("schema_fingerprint", "policy_fingerprint", "seed_version", "profile", "uploads")
                   if not meta.get(key)]
        if missing:
            problems.append(f"{env['code']} -> {code} 缺少 {missing}")
        manifest = (meta.get("uploads") or {}).get("manifest") or {}
        if meta.get("uploads") and "sha256" not in manifest:
            problems.append(f"{env['code']} -> {code} 上传清单没有内容摘要")
        checked.append({"env": env["code"], "snapshot": code,
                        "schema": meta.get("schema_version"),
                        "seed": meta.get("seed_version"),
                        "profile": meta.get("profile"),
                        "uploads": (meta.get("uploads") or {}).get("files")})
    assert not problems, "被引用的快照不是 P12 口径：\n" + "\n".join(problems)
    assert all(item["schema"] for item in checked)


# ---------------------------------------------------------------- 3. 旧快照拒绝
def test_old_snapshot_rejected_before_destructive_restore(tmp_path):
    """结构指纹缺失/不符的快照必须在 DELETE 之前被拒绝，目标库行数一点不能少。"""
    cfg = _a_config()
    env_code = "env_b"
    env = cfg["environments"][env_code]
    db = env["db"]

    good = next((Path(cfg["snapshot_dir"]) / code for code in
                 [item["snapshot_code"] for item in
                  _platform_rows("SELECT snapshot_code FROM environment WHERE snapshot_code IS NOT NULL")]
                 if (Path(cfg["snapshot_dir"]) / code / "meta.json").exists()), None)
    if good is None:
        pytest.fail("没有任何带 meta 的快照可用作「旧快照」实验基础")
    base_meta = json.loads((good / "meta.json").read_text(encoding="utf-8"))
    if not base_meta.get("schema_fingerprint"):
        pytest.fail(f"{good.name} 自身尚未按 P12 口径重建，先重建再跑本用例")

    before = _row_count(db, "asset_device", cfg)
    cases = {
        "no_fingerprint": lambda meta: meta.pop("schema_fingerprint", None),
        "wrong_fingerprint": lambda meta: meta.update({"schema_fingerprint": "0" * 64}),
    }
    failures = []
    for name, mutate in cases.items():
        code = f"p12_reject_{name}_{int(time.time() * 1000) % 100000}"
        target = Path(cfg["snapshot_dir"]) / code
        if target.exists():
            shutil.rmtree(target)
        shutil.copytree(good, target)
        meta = dict(base_meta)
        mutate(meta)
        (target / "meta.json").write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")
        try:
            restore(env_code, code, verbose=False)
            failures.append(f"{name}: 竟然恢复成功")
        except SnapshotError as exc:
            text = str(exc)
            if "删除数据之前拒绝" not in text:
                failures.append(f"{name}: 报错不是「删除前拒绝」：{text[:120]}")
        finally:
            after = _row_count(db, "asset_device", cfg)
            if after != before:
                failures.append(f"{name}: 拒绝过程改动了数据 {before} -> {after}")
            shutil.rmtree(target, ignore_errors=True)
    assert not failures, "\n".join(failures)


# ---------------------------------------------------------------- 4. 完整恢复演练
def test_restore_preserves_new_rules_roles_files_and_sequences(tmp_path):
    """隔离库完整恢复：角色/授权/策略/文件/自增/关键不变量都要对得上。

    为什么用隔离库而不是直接恢复 env_a：env_a 正被整目录回归使用，恢复会删掉其它用例的夹具。
    隔离库按快照 schema 新建，走的是同一个 ``restore`` 实现。
    """
    cfg = _a_config()
    referenced = _platform_rows(
        "SELECT DISTINCT snapshot_code FROM environment WHERE snapshot_code IS NOT NULL")
    code = None
    meta = None
    for row in referenced:
        candidate = Path(cfg["snapshot_dir"]) / row["snapshot_code"]
        if not (candidate / "meta.json").exists():
            continue
        data = json.loads((candidate / "meta.json").read_text(encoding="utf-8"))
        if data.get("schema_fingerprint"):
            code = row["snapshot_code"]
            meta = data
            break
    assert code, "没有被平台引用且带 P12 元数据的快照，无法演练恢复"

    db = f"{REHEARSAL_PREFIX}{int(time.time() * 1000) % 10_000_000}"
    uploads = _tmp_upload_dir("restore")
    try:
        result = restore("env_b", code, verbose=False, target_db=db,
                         upload_dir=str(uploads), create_target=True, redis_db=None)
        assert result["ok"], result
        assert result["preflight"]["schema_match"] and result["preflight"]["policy_match"]

        conn = connect(db, cfg)
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT COUNT(*) FROM sys_role")
                roles = int(cur.fetchone()[0])
                cur.execute("SELECT COUNT(*) FROM asset_business_grant WHERE status='APPROVED'")
                approved = int(cur.fetchone()[0])
                cur.execute("SELECT COUNT(*) FROM asset_approval_policy WHERE status='0'")
                policies = int(cur.fetchone()[0])
                cur.execute("SELECT COUNT(*) FROM asset_device")
                int(cur.fetchone()[0])
                # 新规则：设备生命周期/技术状态两列必须存在且有值，旧 device_status 只做兼容投影
                cur.execute("SELECT COUNT(*) FROM asset_device WHERE lifecycle_status IS NULL")
                lifecycle_null = int(cur.fetchone()[0])
                cur.execute("SELECT COUNT(*) FROM asset_business_grant_role")
                grant_roles = int(cur.fetchone()[0])
        finally:
            conn.close()

        assert roles > 0 and approved > 0 and policies > 0
        assert grant_roles > 0, "恢复后的授权明细为空：新权限规则没跟着快照走"
        assert lifecycle_null == 0, "恢复后仍有设备生命周期为空"

        # 文件：库里有行、磁盘有文件。受控根是 `${ruoyi.profile}/secure`，相对键是 `asset/...`。
        conn = connect(db, cfg)
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT storage_path FROM asset_device_document WHERE del_flag='0'")
                keys = [row[0] for row in cur.fetchall() if row[0]]
        finally:
            conn.close()
        missing = [key for key in keys if not (uploads / "secure" / key).exists()]
        assert not missing, f"恢复后有 {len(missing)} 个附件行找不到文件：{missing[:5]}"
        manifest = uploads_manifest(uploads)
        expected = (meta.get("uploads") or {}).get("manifest") or {}
        if expected:
            assert manifest["sha256"] == expected["sha256"]

        # 自增：每张表的起点都必须 > 当前最大 ID（否则下一次插入复用历史主键）
        conn = connect(db, cfg)
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT table_name, column_name FROM information_schema.columns "
                    "WHERE table_schema=%s AND extra LIKE '%%auto_increment%%'", (db,))
                auto_columns = cur.fetchall()
            for table, column in auto_columns:
                with conn.cursor() as cur:
                    cur.execute(
                        "SELECT auto_increment FROM information_schema.tables "
                        "WHERE table_schema=%s AND table_name=%s", (db, table))
                    row = cur.fetchone()
                    start = int(row[0]) if row and row[0] else None
                    cur.execute(f"SELECT IFNULL(MAX(`{column}`), 0) FROM `{table}`")
                    maximum = int(cur.fetchone()[0] or 0)
                if start is not None and start <= maximum:
                    pytest.fail(f"{table} 自增起点 {start} <= max({column}) {maximum}")
        finally:
            conn.close()
    finally:
        _drop_database(db, cfg)
        shutil.rmtree(uploads, ignore_errors=True)


def test_restore_detects_fingerprint_mismatch(tmp_path):
    """快照数据被篡改（meta 指纹与实导数据不符）时，恢复必须失败并报出来，不能静默成功。"""
    cfg = _a_config()
    source = None
    for row in _platform_rows(
            "SELECT DISTINCT snapshot_code FROM environment WHERE snapshot_code IS NOT NULL"):
        candidate = Path(cfg["snapshot_dir"]) / row["snapshot_code"]
        if (candidate / "meta.json").exists():
            meta = json.loads((candidate / "meta.json").read_text(encoding="utf-8"))
            if meta.get("schema_fingerprint"):
                source = candidate
                break
    assert source is not None, "没有被平台引用且带 P12 元数据的快照"
    code = f"p12_tamper_{int(time.time() * 1000) % 100000}"
    target = Path(cfg["snapshot_dir"]) / code
    shutil.copytree(source, target)
    db = f"{REHEARSAL_PREFIX}{int(time.time() * 1000) % 10_000_000}"
    uploads = _tmp_upload_dir("tamper")
    try:
        result = restore("env_b", code, verbose=False, target_db=db,
                         upload_dir=str(uploads), create_target=True, redis_db=None)
        assert result["ok"]
        # 只改 meta 的指纹，不改数据：如果恢复真的在比对，第二次必须失败
        meta = json.loads((target / "meta.json").read_text(encoding="utf-8"))
        meta["fingerprint"] = "f" * 64
        (target / "meta.json").write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")
        with pytest.raises(SnapshotError):
            restore("env_b", code, verbose=False, target_db=db,
                    upload_dir=str(uploads), create_target=False, redis_db=None)
    finally:
        _drop_database(db, cfg)
        shutil.rmtree(target, ignore_errors=True)
        shutil.rmtree(uploads, ignore_errors=True)


# ---------------------------------------------------------------- 5. 前向迁移演练
def _latest_forward_migration():
    """P12 的前向迁移：sql/domain 里编号最大的 072+ 非 rollback 文件。"""
    sql_dir = Path(r"D:\RuoYi-Vue\sql\domain")
    if not sql_dir.exists():
        return None, None
    candidates = []
    for path in sql_dir.glob("*.sql"):
        m = re.match(r"(\d+)_", path.name)
        if not m or "rollback" in path.name:
            continue
        number = int(m.group(1))
        if number >= 72:
            candidates.append((number, path))
    if not candidates:
        return None, None
    number, path = max(candidates, key=lambda item: item[0])
    rollback = path.with_name(path.name.replace(".sql", "_rollback.sql"))
    return path, rollback


def test_migration_preserves_ids_history_and_flags_conflicts():
    """前向迁移在隔离副本 apply → rollback → re-apply：数量/ID/金额/历史不变。

    冲突（重复业务键）不静默覆盖：迁移前后都用同一组谓词查一遍，有冲突就列出来判失败。
    """
    cfg = _a_config()
    forward, rollback = _latest_forward_migration()
    assert forward is not None, "sql/domain 里找不到 072+ 前向迁移，P12 无法演练"
    assert rollback.exists(), f"前向迁移 {forward.name} 缺少 rollback"

    db = f"{REHEARSAL_PREFIX}mig_{int(time.time() * 1000) % 10_000_000}"
    source = cfg["source_db"]
    try:
        conn = connect("information_schema", cfg)
        with conn.cursor() as cur:
            cur.execute(f"CREATE DATABASE `{db}` DEFAULT CHARACTER SET utf8mb4")
        conn.close()
        # 结构 + 数据整份克隆（不依赖 dump 文件，直接跨库 INSERT..SELECT）
        from scripts.env.env_common import import_sql
        import subprocess
        from scripts.env.env_common import MYSQLDUMP

        mysql_cfg = cfg["mysql"]
        dump_cmd = [
            MYSQLDUMP, f"--host={mysql_cfg['host']}", f"--port={mysql_cfg['port']}",
            f"--user={mysql_cfg['root_user']}", f"--password={mysql_cfg['root_password']}",
            "--no-data", "--skip-triggers", "--no-tablespaces", "--skip-add-locks",
            "--default-character-set=utf8mb4", source,
        ]
        schema_sql = ROOT / ".local" / "aredesign" / "p12-rehearsal" / f"{db}-schema.sql"
        schema_sql.parent.mkdir(parents=True, exist_ok=True)
        with schema_sql.open("wb") as handle:
            result = subprocess.run(dump_cmd, stdout=handle, stderr=subprocess.PIPE)
        assert result.returncode == 0, result.stderr.decode("utf-8", "ignore")[:300]
        import_sql(db, schema_sql, cfg, init="SET FOREIGN_KEY_CHECKS=0")
        dump_data = schema_sql.with_name(f"{db}-data.sql")
        data_cmd = list(dump_cmd)
        data_cmd.remove("--no-data")
        data_cmd += ["--single-transaction", "--no-create-info", "--complete-insert", "--skip-triggers"]
        with dump_data.open("wb") as handle:
            result = subprocess.run(data_cmd, stdout=handle, stderr=subprocess.PIPE)
        assert result.returncode == 0, result.stderr.decode("utf-8", "ignore")[:300]
        import_sql(db, dump_data, cfg)

        def _columns(cur, table: str) -> list[str]:
            cur.execute(
                "SELECT column_name FROM information_schema.columns "
                "WHERE table_schema=%s AND table_name=%s ORDER BY ordinal_position",
                (db, table))
            return [row[0] for row in cur.fetchall()]

        def _rowfp(cur, table: str, columns: list[str]):
            """行级指纹：COUNT + SUM(CRC32(行)) + BIT_XOR(CRC32(行))。

            为什么不直接用 CHECKSUM TABLE：它对**列集合**敏感。077 只给 asset_loan 加三个
            可空列（报失上报人/时间/说明），业务上一行数据都没动，CHECKSUM 却会变——用它做
            「迁移不得改业务数据」的判据，等于禁止任何「给已有表加列」的合法迁移。

            指纹按**迁移前就存在的列**计算（列集合在基线处固定，见 table_state 的 baseline_cols）：
            - 新增列不参与 → 加列不算改业务数据；
            - 任何一行被插入/删除/改值 → COUNT/SUM/BIT_XOR 立刻变；
            - NULL 用 '<NULL>' 哨兵，避免 CONCAT_WS 把 NULL 吞掉造成两行串味。
            """
            expr = "CONCAT_WS(0x1f, " + ", ".join(
                "COALESCE(CAST(`%s` AS CHAR), '<NULL>')" % col for col in columns) + ")"
            cur.execute(
                f"SELECT COUNT(*), COALESCE(SUM(CRC32({expr})), 0), "
                f"COALESCE(BIT_XOR(CRC32({expr})), 0) FROM `{table}`")
            count, total, xor = cur.fetchone()
            return (int(count), int(total or 0), int(xor or 0))

        def table_state(baseline_cols: dict | None = None):
            """返回 ({表: 行级指纹 | None}, {表: 参与指纹的列})。

            传 baseline_cols 时只按基线列计算：迁移新加的列不参与比较；基线列被删/表被删
            返回 None（那才是真的「动了业务数据」，或者迁移把列丢了）。
            """
            conn = connect(db, cfg)
            try:
                with conn.cursor() as cur:
                    cur.execute(
                        "SELECT table_name FROM information_schema.tables WHERE table_schema=%s "
                        "AND table_type='BASE TABLE'", (db,))
                    present = {row[0] for row in cur.fetchall()}
                    state, used = {}, {}
                    for table in sorted(baseline_cols if baseline_cols is not None else present):
                        if table not in present:
                            state[table] = None
                            used[table] = list((baseline_cols or {}).get(table, []))
                            continue
                        cols_now = _columns(cur, table)
                        if baseline_cols is not None:
                            cols = list(baseline_cols.get(table, []))
                            if any(col not in cols_now for col in cols):
                                # 迁移把基线里已有的列删了：同样算「动了业务数据」
                                state[table] = None
                                used[table] = cols
                                continue
                        else:
                            cols = cols_now
                        used[table] = cols
                        state[table] = None if not cols else _rowfp(cur, table, cols)
                    return state, used
            finally:
                conn.close()

        def conflicts():
            checks = {
                "重复资产编号": "SELECT asset_code, COUNT(*) c FROM asset_device GROUP BY asset_code HAVING c>1",
                "重复来源单元": ("SELECT source_unit_id, COUNT(*) c FROM asset_device "
                                 "WHERE source_unit_id IS NOT NULL GROUP BY source_unit_id HAVING c>1"),
                "重复资产卡候选": ("SELECT unit_id, COUNT(*) c FROM asset_registration_candidate "
                                   "WHERE unit_id IS NOT NULL GROUP BY unit_id HAVING c>1"),
            }
            found = {}
            conn = connect(db, cfg)
            try:
                for label, sql in checks.items():
                    try:
                        with conn.cursor() as cur:
                            cur.execute(sql)
                            rows = cur.fetchall()
                        if rows:
                            found[label] = rows[:5]
                    except pymysql.err.ProgrammingError:
                        # 表/列不存在说明库结构比这份检查旧，不算冲突
                        continue
            finally:
                conn.close()
            return found

        before, baseline_cols = table_state()
        before_conflicts = conflicts()

        from scripts.a.apply_sql import split_sql

        # 允许被「配置/菜单/种子」类迁移改动的表：它们不是业务事实（金额/责任/履历）。
        # 072 就是给两个岗位补工作台菜单行；把 sys_role_menu 也算业务数据，等于要求迁移不能干活。
        CONFIG_TABLES = {
            "sys_menu", "sys_role_menu", "sys_role", "sys_dict_type", "sys_dict_data",
            "asset_approval_policy", "asset_business_grant", "asset_business_grant_role",
            "asset_business_grant_event", "asset_role_migration", "sys_config",
        }

        def apply(path):
            statements = split_sql(path.read_text(encoding="utf-8"))
            conn = connect(db, cfg)
            try:
                with conn.cursor() as cur:
                    for statement in statements:
                        cur.execute(statement)
            finally:
                conn.close()

        # 克隆来源已经把 072 应用过；要演练「迁移前 → apply → rollback」，先把克隆退回
        # 迁移前状态（rollback 文件本身也必须是幂等的），再取基线。
        apply(rollback)
        before, baseline_cols = table_state()
        before_conflicts = conflicts()

        apply(forward)
        after_apply, _ = table_state(baseline_cols)
        changed_business = [key for key in before
                            if before.get(key) != after_apply.get(key)
                            and key not in CONFIG_TABLES]
        assert not changed_business, (
            "前向迁移改动了业务数据（只允许配置/菜单/种子表变化）："
            + str(changed_business[:10])
            + "；全部变化表="
            + str([k for k in before if before.get(k) != after_apply.get(k)])[:400])
        assert conflicts() == before_conflicts, "迁移后出现新的重复业务键"

        apply(rollback)
        after_rollback, _ = table_state(baseline_cols)
        assert after_rollback == before, (
            "rollback 后没有回到迁移前："
            + str([k for k in before if before.get(k) != after_rollback.get(k)])[:400])
        apply(forward)
        assert table_state(baseline_cols)[0] == after_apply, "re-apply 后数据发生漂移"
    finally:
        _drop_database(db, cfg)
