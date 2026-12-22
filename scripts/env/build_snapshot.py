# -*- coding: utf-8 -*-
"""构建环境快照：从基准库导出结构+数据，写入 env_a，并落元数据（行数/自增/指纹）。

    python scripts/env/build_snapshot.py --code snapshot_v1 [--env env_a]
"""
import argparse
import json
import shutil
import subprocess
from datetime import datetime, timezone
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from scripts.env.env_common import (  # noqa: E402
    MYSQLDUMP, auto_increment, checksums, connect, copy_uploads, dump, fingerprint,
    import_sql, load_config, normalize_auto_increment, policy_fingerprint, row_counts,
    schema_fingerprint, tables, uploads_manifest,
)


def dump_schema(db, target, config):
    mysql = config["mysql"]
    cmd = [
        MYSQLDUMP, f"--host={mysql['host']}", f"--port={mysql['port']}",
        f"--user={mysql['root_user']}", f"--password={mysql['root_password']}",
        "--no-data", "--skip-triggers", "--no-tablespaces", "--skip-add-locks",
        "--default-character-set=utf8mb4", db,
    ]
    with Path(target).open("wb") as handle:
        result = subprocess.run(cmd, stdout=handle, stderr=subprocess.PIPE)
    if result.returncode != 0:
        raise SystemExit(result.stderr.decode("utf-8", "ignore")[:400])


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--code", default="snapshot_v1")
    parser.add_argument("--env", default="env_a")
    parser.add_argument("--source", default=None)
    parser.add_argument(
        "--uploads",
        default=None,
        help="把这个上传目录整份带进快照（库里的附件行要有对应文件，否则恢复后是有行无图）",
    )
    parser.add_argument("--seed-version", default="",
                        help="种子/演示数据版本标识（如 demo-p12-v1），写入 meta 与平台快照行")
    parser.add_argument("--profile", default=None,
                        help="适用 profile（默认取环境 code），恢复前用它和当前运行实例比对")
    args = parser.parse_args()

    config = load_config()
    source = args.source or config["source_db"]
    env = config["environments"][args.env]
    target_db = env["db"]
    out = Path(config["snapshot_dir"]) / args.code

    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True, exist_ok=True)

    meta = capture_snapshot(source, out, config, args.code, args.uploads, args.seed_version, args.profile or args.env)
    install_snapshot(target_db, out, config, meta, args.env)


def capture_snapshot(source, out, config, code, uploads, seed_version, profile):
    """只导出基线，登记环境时不执行导入。"""
    with connect(source, config) as src:
        return _capture(src, source, out, config, code, uploads, seed_version, profile)


def _capture(src, source, out, config, code, uploads, seed_version, profile):
    upload_files, upload_bytes = (
        copy_uploads(uploads, out / "uploads") if uploads else (0, 0)
    )
    schema_fp = schema_fingerprint(src, source)
    policy_fp = policy_fingerprint(src, source)
    raw_auto = auto_increment(src, source)
    normalized_auto, auto_raised = normalize_auto_increment(src, source, raw_auto)
    meta = {
        "code": code,
        "source": source,
        "built_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        "schema_version": "a-schema-" + schema_fp[:12],
        "schema_fingerprint": schema_fp,
        "policy_fingerprint": policy_fp,
        "seed_version": seed_version,
        "profile": profile,
        "row_counts": row_counts(src, source),
        "auto_increment": normalized_auto,
        "auto_increment_raised": auto_raised,
        "checksums": checksums(src, source),
        "fingerprint": fingerprint(src, source),
        "tables": tables(src, source),
        "uploads": {
            "files": upload_files,
            "bytes": upload_bytes,
            "source": uploads,
            "manifest": uploads_manifest(out / "uploads"),
        },
    }
    dump_schema(source, out / "schema.sql", config)
    dump(source, out / "data.sql", config)
    if fingerprint(src, source) != meta["fingerprint"] or schema_fingerprint(src, source) != schema_fp:
        raise RuntimeError("导出期间源环境发生变化，请重新保存")
    (out / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    return meta


def install_snapshot(target_db, out, config, meta, env_code):
    schema_fp = meta["schema_fingerprint"]
    print(f"导入到 {target_db} …")
    target = connect(target_db, config)
    cur = target.cursor()
    cur.execute("SET FOREIGN_KEY_CHECKS=0")
    for table in tables(target, target_db):
        cur.execute(f"TRUNCATE TABLE `{table}`")
    target.close()
    import_sql(target_db, out / "schema.sql", config, init="SET FOREIGN_KEY_CHECKS=0")
    import_sql(target_db, out / "data.sql", config, init="SET FOREIGN_KEY_CHECKS=0")

    target = connect(target_db, config)
    cur = target.cursor()
    for table, value in meta["auto_increment"].items():
        cur.execute(f"ALTER TABLE `{table}` AUTO_INCREMENT={int(value)}")
    cur.close()
    env_fingerprint = fingerprint(target, target_db)
    env_schema = schema_fingerprint(target, target_db)
    target.close()

    ok = env_fingerprint == meta["fingerprint"]
    print(f"环境 {env_code} 指纹 {env_fingerprint[:16]}…  一致={ok}")
    print(f"环境结构指纹 {env_schema[:16]}…  一致={env_schema == schema_fp}")
    print(f"快照目录：{out}")
    if not ok:
        raise SystemExit("指纹不一致：快照与目标环境数据不同")
    if env_schema != schema_fp:
        raise SystemExit("结构指纹不一致：目标环境结构已与基准库漂移，先对齐迁移再重建快照")


if __name__ == "__main__":
    main()
