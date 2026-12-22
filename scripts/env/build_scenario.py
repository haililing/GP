# -*- coding: utf-8 -*-
"""构建场景快照：基线快照 + 确定性增量（PH2 夹具对象），并登记到平台。

    python scripts/env/build_scenario.py --code scenario_loan_pending --env env_a

步骤：恢复 env 到基线快照 → 在 env 库执行夹具脚本 → 导出为场景快照（data.sql + meta）。
"""
import argparse
import json
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from scripts.env.env_common import (  # noqa: E402
    auto_increment, checksums, connect, copy_uploads, dump, fingerprint, load_config, row_counts,
    tables,
)
from scripts.env.restore import restore  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = ROOT / "scripts" / "env" / "scenario_increment.py"


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--code", default="scenario_loan_pending")
    parser.add_argument("--base", default="snapshot_v1")
    parser.add_argument("--env", default="env_a")
    args = parser.parse_args()

    config = load_config()
    env = config["environments"][args.env]
    db = env["db"]

    print(f"恢复 {args.env} 到基线 {args.base} …")
    restore(args.env, args.base)

    print("在环境库执行夹具增量 …")
    result = subprocess.run(
        [sys.executable, "-B", str(FIXTURES), "--db", db],
        cwd=str(ROOT), capture_output=True, text=True, encoding="utf-8",
    )
    if result.returncode != 0:
        raise SystemExit(f"夹具脚本失败：{result.stderr[:400]}")
    for line in (result.stdout or "").splitlines():
        print("  ", line)

    conn = connect(db, config)
    meta = {
        "code": args.code,
        "base": args.base,
        "source": db,
        "built_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        "row_counts": row_counts(conn, db),
        "auto_increment": auto_increment(conn, db),
        "checksums": checksums(conn, db),
        "fingerprint": fingerprint(conn, db),
        "tables": tables(conn, db),
        "fixtures": ["PH2_DEV_LOAN", "PH2_DEV_REPAIR", "PH2_LOAN_034"],
    }
    conn.close()

    out = Path(config["snapshot_dir"]) / args.code
    out.mkdir(parents=True, exist_ok=True)
    # 场景快照也要带上上传目录：库里的附件行要有文件，否则恢复后页面是"有行无图"。
    upload_files, upload_bytes = copy_uploads(env["upload_dir"], out / "uploads")
    meta["uploads"] = {"files": upload_files, "bytes": upload_bytes}
    dump(db, out / "data.sql", config)
    (out / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"场景快照 {args.code}：指纹 {meta['fingerprint'][:16]}… → {out}")
    print(f"  上传目录 {upload_files} 个文件 / {upload_bytes} 字节")


if __name__ == "__main__":
    main()

