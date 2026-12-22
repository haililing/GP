# -*- coding: utf-8 -*-
"""环境快照公共工具：配置、表清单、指纹、dump/restore、Redis 与上传目录。"""
import hashlib
import json
import subprocess
from pathlib import Path

import pymysql

ROOT = Path(r"D:\GP-WebAutoTest")
CONFIG = ROOT / ".local" / "env.json"
MYSQL = r"C:\Program Files\MySQL\MySQL Server 8.0\bin\mysql.exe"
MYSQLDUMP = r"C:\Program Files\MySQL\MySQL Server 8.0\bin\mysqldump.exe"
FINGERPRINT_TABLES = [
    "asset_device", "asset_lab", "asset_category", "asset_loan",
    "asset_maintenance_order", "asset_device_scrap", "asset_device_reservation",
    "asset_inventory_item",
]

# 登录/操作审计表：每次登录或每个 @Log 动作都会写一行，与「快照是否恢复正确」无关。
# 把它们算进指纹，会让「恢复窗口里有任何一个客户端登录过」直接判成快照不一致
# —— Worker 租环境时正好赶上验收脚本用同一个库就会假失败（2026-12-07 实测）。
VOLATILE_TABLES = frozenset({
    "sys_logininfor", "sys_oper_log", "sys_job_log",
})

# 环境探针表（迁移 073）：`restore` 之后按环境写一行 `marker='AREDESIGN-<env_code>'`，
# 用途是让 Worker 的库断言能证明「连的是这台环境的库」（`select marker, database()`）。
# 它记录的是「这个库是谁」这件元信息，不是业务数据：
#   - 恢复时写入，而快照 meta 里的数据指纹是**恢复前**在源库上算的，算进去必然对不上；
#   - 三个环境的探针值本来就不同，算进去会让 env_a/env_b/env_variant「同快照不同指纹」。
# 所以与登录审计表同一机制排除；表不存在时排除是 no-op，历史快照指纹不受影响。
PROBE_TABLE = "asset_env_probe"
FINGERPRINT_EXCLUDED = VOLATILE_TABLES | {PROBE_TABLE}

# sys_user 的登录时间/来源 IP 由登录动作改写，其余列才是账号本身的身份事实。
SYS_USER_STABLE_COLUMNS = ("user_id", "user_name", "nick_name", "password", "dept_id",
                           "status", "del_flag")


class SnapshotError(RuntimeError):
    """快照构建/恢复失败。

    必须是 Exception 的子类：Worker 用它做环境恢复时只捕获 Exception，
    早期这里抛 SystemExit，会直接穿透 Worker 主循环，导致任务永久 RUNNING、
    环境永久 RESTORING、租约不释放，日志里一条失败都没有。
    """


def load_config(create=False):
    if CONFIG.exists():
        return json.loads(CONFIG.read_text(encoding="utf-8"))
    if not create:
        raise SystemExit("缺少 .local/env.json，先运行 scripts/env/setup_envs.py")
    return None


def save_config(config):
    CONFIG.parent.mkdir(parents=True, exist_ok=True)
    CONFIG.write_text(json.dumps(config, ensure_ascii=False, indent=2), encoding="utf-8")


def connect(db, config=None):
    config = config or load_config()
    mysql = config["mysql"]
    return pymysql.connect(
        host=mysql["host"], port=mysql["port"], user=mysql["root_user"],
        password=mysql["root_password"], database=db, charset="utf8mb4", autocommit=True,
    )


def tables(conn, db):
    cur = conn.cursor()
    cur.execute(
        "SELECT table_name FROM information_schema.tables WHERE table_schema=%s "
        "AND table_type='BASE TABLE' ORDER BY table_name", (db,)
    )
    rows = [r[0] for r in cur.fetchall()]
    cur.close()
    return rows


def auto_increment(conn, db):
    cur = conn.cursor()
    cur.execute(
        "SELECT table_name, auto_increment FROM information_schema.tables "
        "WHERE table_schema=%s AND auto_increment IS NOT NULL ORDER BY table_name", (db,)
    )
    rows = {name: int(value) for name, value in cur.fetchall()}
    cur.close()
    return rows


def row_counts(conn, db):
    conn.select_db(db)
    cur = conn.cursor()
    counts = {}
    for table in tables(conn, db):
        cur.execute(f"SELECT COUNT(*) FROM `{table}`")
        counts[table] = int(cur.fetchone()[0])
    cur.close()
    return counts


def checksums(conn, db):
    conn.select_db(db)
    cur = conn.cursor()
    cur.execute("CHECKSUM TABLE " + ", ".join(f"`{t}`" for t in tables(conn, db)))
    rows = {name.split(".")[-1]: int(value) if value is not None else 0
            for name, value in cur.fetchall()}
    cur.close()
    return rows


def _sys_user_stable_digest(conn, db):
    """账号表的稳定摘要：只算身份列，排除 login_date/login_ip 这类登录即变的列。

    没有这张表（极老库）就返回空串，指纹仍然可用。
    """
    conn.select_db(db)
    cur = conn.cursor()
    try:
        cur.execute("SHOW COLUMNS FROM `sys_user`")
        existing = {row[0] for row in cur.fetchall()}
    except pymysql.err.ProgrammingError:
        cur.close()
        return ""
    columns = [c for c in SYS_USER_STABLE_COLUMNS if c in existing]
    if not columns:
        cur.close()
        return ""
    projection = ", ".join(f"IFNULL(`{c}`, '')" for c in columns)
    cur.execute(
        "SELECT COALESCE(MD5(GROUP_CONCAT(CONCAT_WS('|', " + projection + ") ORDER BY user_id "
        "SEPARATOR ';')), '') FROM `sys_user`"
    )
    digest = cur.fetchone()[0] or ""
    cur.close()
    return digest


def fingerprint(conn, db, include_all=True):
    """对全部表（或核心表）做「表名:校验和」的 sha256，作为可比较的业务指纹。

    `sys_logininfor` / `sys_oper_log` / `sys_job_log` 三张纯审计表不进指纹，
    `sys_user` 用「身份列摘要」代替整表校验和 —— 这三处都是登录/记录动作就会变的，
    算进去会让「恢复窗口里有别的人登录过」被判成快照不一致（假故障）。
    `asset_env_probe`（环境探针）同样排除：它是恢复时按环境写的元信息，见 `PROBE_TABLE`。
    """
    conn.select_db(db)
    names = tables(conn, db) if include_all else FINGERPRINT_TABLES
    names = [t for t in names if t not in FINGERPRINT_EXCLUDED]
    cur = conn.cursor()
    cur.execute("CHECKSUM TABLE " + ", ".join(f"`{t}`" for t in names))
    parts = [f"{name.split('.')[-1]}:{value}" for name, value in sorted(cur.fetchall())
             if name.split('.')[-1] != "sys_user"]
    cur.close()
    parts.append("sys_user:" + _sys_user_stable_digest(conn, db))
    return hashlib.sha256("|".join(sorted(parts)).encode()).hexdigest()


def schema_snapshot(conn, db):
    """结构快照：列定义 + 索引定义，按名字排序。

    为什么不用 `SHOW CREATE TABLE`：4 个库的 AUTO_INCREMENT 会随数据变化，字符集/注释也可能
    在人工修复时被顺手改掉；列与索引才是「业务能不能跑」的事实。这个字典既做指纹，也做
    「4 个 A 库是否同结构」的逐项差异（P12 要能指出差在哪个表的哪一列）。
    """
    cur = conn.cursor()
    cur.execute(
        "SELECT table_name, column_name, ordinal_position, column_type, is_nullable, "
        "       IFNULL(column_default, ''), extra, IFNULL(generation_expression, '') "
        "FROM information_schema.columns WHERE table_schema=%s "
        "ORDER BY table_name, ordinal_position", (db,))
    columns = [
        {"table": r[0], "column": r[1], "position": int(r[2]), "type": r[3],
         "nullable": r[4], "default": r[5], "extra": r[6], "generated": r[7]}
        for r in cur.fetchall()
    ]
    cur.execute(
        "SELECT table_name, index_name, non_unique, seq_in_index, column_name, "
        "       IFNULL(sub_part, 0), index_type "
        "FROM information_schema.statistics WHERE table_schema=%s "
        "ORDER BY table_name, index_name, seq_in_index", (db,))
    indexes = [
        {"table": r[0], "index": r[1], "unique": int(r[2]) == 0, "seq": int(r[3]),
         "column": r[4], "sub_part": int(r[5]), "type": r[6]}
        for r in cur.fetchall()
    ]
    cur.close()
    return {"columns": columns, "indexes": indexes}


def schema_fingerprint(conn, db):
    """结构指纹（sha256）。4 个 A 库与快照 meta 用同一个口径。"""
    payload = json.dumps(schema_snapshot(conn, db), ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(payload.encode()).hexdigest()


def policy_fingerprint(conn, db):
    """业务策略指纹：审批策略行（阈值/节点顺序/标记）的稳定摘要。

    快照不只带结构，还带着「当时生效的审批策略」。策略变了而快照没重建，恢复出来的环境会
    按旧阈值路由——结构指纹一样，行为却不同。没有这张表（极老库）返回空串。
    """
    conn.select_db(db)
    cur = conn.cursor()
    try:
        cur.execute(
            "SELECT policy_key, business_type, policy_version, argument_threshold, "
            "       school_threshold, argument_for_imported, argument_for_controlled, "
            "       require_school_for_imported, require_school_for_controlled, nodes, status "
            "FROM asset_approval_policy ORDER BY policy_key")
        rows = cur.fetchall()
    except pymysql.err.ProgrammingError:
        cur.close()
        return ""
    cur.close()
    payload = json.dumps([[str(v) for v in row] for row in rows], ensure_ascii=False)
    return hashlib.sha256(payload.encode()).hexdigest()


def uploads_manifest(path):
    """上传目录清单：文件数、字节数与「相对路径+大小+内容 sha256」的稳定摘要。

    恢复只校验「指纹一致」是不够的：库里的附件行还在、文件被换成了另一份同大小内容时，
    数据指纹完全看不出差异。清单让「快照里的文件」与「恢复出来的文件」可以逐字节比较。

    目录不存在按空目录处理（同样的 `[]` 摘要）：快照不带 uploads 时 `out/uploads` 压根不会创建，
    若缺席算 `sha256("")`、存在但空算 `sha256("[]")`，同一份空清单会永远对不上。
    """
    root = Path(path)
    items = []
    if root.exists():
        for item in sorted(root.rglob("*")):
            if not item.is_file():
                continue
            rel = item.relative_to(root).as_posix()
            digest = hashlib.sha256(item.read_bytes()).hexdigest()
            items.append({"path": rel, "size": item.stat().st_size, "sha256": digest})
    payload = json.dumps(items, ensure_ascii=False, sort_keys=True)
    return {
        "files": len(items),
        "bytes": sum(item["size"] for item in items),
        "sha256": hashlib.sha256(payload.encode()).hexdigest(),
        "items": items,
    }


def auto_increment_columns(conn, db):
    """表 -> 自增列名（没有自增列的表不在结果里）。"""
    cur = conn.cursor()
    cur.execute(
        "SELECT table_name, column_name FROM information_schema.columns "
        "WHERE table_schema=%s AND extra LIKE '%%auto_increment%%'", (db,))
    rows = {name: column for name, column in cur.fetchall()}
    cur.close()
    return rows


def normalize_auto_increment(conn, db, values):
    """把「自增起点」抬到 `max(id)+1` 以上，返回 (规范化后的字典, 被抬高的表)。

    为什么必须做：源库里曾有显式 ID 插入（夹具/迁移）把 max(id) 顶到自增起点之上，
    恢复出来的环境下一次插入就会撞已有主键。快照 meta 里记的是「以后新插入从哪开始」，
    不是历史值——所以构快照时就该把它规范成可用的起点。
    """
    columns = auto_increment_columns(conn, db)
    conn.select_db(db)
    cur = conn.cursor()
    fixed = {}
    raised = {}
    for table, value in values.items():
        column = columns.get(table)
        if column is None:
            continue
        cur.execute(f"SELECT IFNULL(MAX(`{column}`), 0) FROM `{table}`")
        maximum = int(cur.fetchone()[0] or 0)
        start = max(int(value), maximum + 1)
        if start != int(value):
            raised[table] = {"snapshot": int(value), "normalized": start, "max_id": maximum}
        fixed[table] = start
    cur.close()
    return fixed, raised


def dump(db, target, config=None):
    config = config or load_config()
    mysql = config["mysql"]
    target = Path(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        MYSQLDUMP, f"--host={mysql['host']}", f"--port={mysql['port']}",
        f"--user={mysql['root_user']}", f"--password={mysql['root_password']}",
        "--single-transaction", "--no-tablespaces", "--skip-add-locks",
        "--no-create-info", "--complete-insert",
        "--default-character-set=utf8mb4", "--skip-triggers", db,
    ]
    with target.open("wb") as handle:
        result = subprocess.run(cmd, stdout=handle, stderr=subprocess.PIPE)
    if result.returncode != 0:
        raise SnapshotError(f"mysqldump 失败：{result.stderr.decode('utf-8', 'ignore')[:400]}")
    return target


def import_sql(db, sql_path, config=None, init=None, single_transaction=False):
    if single_transaction:
        source = Path(sql_path)
        combined = source.with_suffix(".txn.sql")
        with combined.open("wb") as handle:
            handle.write(b"SET autocommit=0;\n")
            handle.write(source.read_bytes())
            handle.write(b"\nCOMMIT;\n")
        sql_path = combined
    config = config or load_config()
    mysql = config["mysql"]
    cmd = [
        MYSQL, f"--host={mysql['host']}", f"--port={mysql['port']}",
        f"--user={mysql['root_user']}", f"--password={mysql['root_password']}",
        "--default-character-set=utf8mb4", db,
    ]
    if init:
        cmd.insert(1, f"--init-command={init}")
    with Path(sql_path).open("rb") as handle:
        result = subprocess.run(cmd, stdin=handle, stderr=subprocess.PIPE)
    if result.returncode != 0:
        raise SnapshotError(f"mysql 导入失败：{result.stderr.decode('utf-8', 'ignore')[:400]}")


def flush_redis(index, config=None):
    import redis

    config = config or load_config()
    client = redis.Redis(host=config["redis"]["host"], port=config["redis"]["port"], db=index)
    client.flushdb()
    return index


def clear_upload(path):
    import shutil

    target = Path(path)
    if not target.exists():
        target.mkdir(parents=True, exist_ok=True)
        return 0
    removed = 0
    for item in target.iterdir():
        if item.is_dir():
            shutil.rmtree(item, ignore_errors=True)
        else:
            item.unlink(missing_ok=True)
        removed += 1
    return removed


def upload_stats(path):
    target = Path(path)
    if not target.exists():
        return 0, 0
    files = size = 0
    for item in target.rglob("*"):
        if item.is_file():
            files += 1
            size += item.stat().st_size
    return files, size


def copy_uploads(src_dir, dst_dir):
    """把上传目录整份复制进快照。返回 (文件数, 字节数)。

    为什么快照要带上传目录：`restore` 会清空 uploads（否则上一条运行留下的文件会串到下一次），
    但库里的附件行（隐患现场照片、设备技术档案）还在 —— 于是页面变成"有行无图"。先前的表现是
    "隐患照片种子里 0 张"，看起来像没数据，其实是**文件在一次 restore 之后就没了**。
    """
    import shutil

    src = Path(src_dir)
    dst = Path(dst_dir)
    if dst.exists():
        shutil.rmtree(dst)
    if src.exists():
        shutil.copytree(src, dst)
    else:
        dst.mkdir(parents=True, exist_ok=True)
    return upload_stats(dst)


def restore_uploads(snapshot_dir, dst_dir):
    """把快照里的 uploads 恢复回环境目录（`clear_upload` 之后调用）。返回 (文件数, 字节数)。"""
    src = Path(snapshot_dir) / "uploads"
    if not src.exists():
        return 0, 0
    dst_root = Path(dst_dir)
    for item in src.rglob("*"):
        if not item.is_file():
            continue
        target = dst_root / item.relative_to(src)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(item.read_bytes())
    return upload_stats(dst_root)


