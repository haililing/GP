# -*- coding: utf-8 -*-
"""只回写一个快照行的元数据（checksum / row_counts / auto_increment）。

为什么不跑 `env_cli.py register`：那个命令会把三个环境的 snapshot_code 全改成同一个、
并把 project_id 置空（HANDOVER §7 第 9 条踩过），这里只动指定 code 的那一行。

用法：
  .venv\\Scripts\\python.exe -B scripts\\env\\update_snapshot_row.py --code snapshot_v1
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--code", required=True)
    args = ap.parse_args()

    env = json.loads((ROOT / ".local" / "env.json").read_text(encoding="utf-8"))
    snap_dir = Path(env["snapshot_dir"]) / args.code
    meta_path = snap_dir / "meta.json"
    if not meta_path.exists():
        print(f"meta.json 不存在：{meta_path}")
        return 1
    meta = json.loads(meta_path.read_text(encoding="utf-8"))

    from platform_app.factory import create_app
    from platform_app.env_service import register_snapshot

    app = create_app()
    with app.app_context():
        row = register_snapshot(
            args.code,
            dump_path=str(snap_dir),
            checksum=meta["fingerprint"],
            row_counts=meta.get("row_counts", {}),
            auto_increment=meta.get("auto_increment", {}),
            schema_version=meta.get("schema_version", ""),
            seed_version=meta.get("seed_version", ""),
        )
        print(f"snapshot {args.code} -> checksum {str(row.checksum)[:16]}…  rows_tables={len(meta.get('row_counts', {}))}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
