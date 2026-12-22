# -*- coding: utf-8 -*-
"""环境租约 CLI：注册、查看、租用、归还、回收孤儿。

    python scripts/env/env_cli.py register
    python scripts/env/env_cli.py status
    python scripts/env/env_cli.py acquire --snapshot snapshot_v1 [--no-health]
    python scripts/env/env_cli.py release --lease 3
    python scripts/env/env_cli.py sweep
"""
import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from platform_app.env_service import (  # noqa: E402
    acquire, default_healthcheck, register_environment, register_snapshot, release, status, sweep,
)
from platform_app.factory import create_app  # noqa: E402
from platform_app.models import db  # noqa: E402
from scripts.env.env_common import load_config  # noqa: E402


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=["register", "status", "acquire", "release", "sweep"])
    parser.add_argument("--snapshot", default="snapshot_v1")
    parser.add_argument("--lease", type=int)
    parser.add_argument("--no-health", action="store_true")
    args = parser.parse_args()

    config = load_config()
    app = create_app()
    with app.app_context():
        if args.command == "register":
            snapshot_dir = Path(config["snapshot_dir"]) / args.snapshot
            meta = json.loads((snapshot_dir / "meta.json").read_text(encoding="utf-8"))
            register_snapshot(
                meta["code"], snapshot_dir / "data.sql", meta["fingerprint"],
                meta["row_counts"], meta["auto_increment"],
            )
            for code, env in config["environments"].items():
                register_environment(
                    code, env["db"], env["redis_db"],
                    f"http://127.0.0.1:{env['backend_port']}",
                    f"http://127.0.0.1:{env['frontend_port']}",
                    env["upload_dir"], args.snapshot,
                    note="本地环境池",
                )
            print("已注册快照与环境")
            for row in status():
                print(" ", row)
            return

        if args.command == "status":
            for row in status():
                print(row)
            return

        if args.command == "acquire":
            lease_id = acquire(
                task_id=None, snapshot=args.snapshot, purpose="MANUAL",
                health_fn=(lambda env: True) if args.no_health else default_healthcheck,
            )
            print("lease", lease_id)
            for row in status():
                print(row)
            return

        if args.command == "release":
            print("released", release(args.lease))
            for row in status():
                print(row)
            return

        if args.command == "sweep":
            print("recovered", sweep())
            for row in status():
                print(row)
            db.session.remove()


if __name__ == "__main__":
    main()
