# -*- coding: utf-8 -*-
"""P12-05 校准停用/到期筛选 Worker 夹具清理（按 MARK，默认 dry-run）。

只碰本用例自己造的行：`asset_calibration_plan.organization like 'CALGATE-<MARK>%'`
（plan_code 由后端 `P3Support.nextCode("CP")` 生成，不是我们能定的，所以按 organization 标识）。
本用例不提交校准记录、不改设备可用性（blockOnExpire=false），所以没有记录/限制需要连带删；
清理后断言计划归零。

用法：
    .venv\\Scripts\\python.exe scripts/verify/sut_a_redesign/clean_worker_calgate.py --mark <MARK>
    ... --apply      真删
"""
from __future__ import annotations

import argparse
import json
import pathlib
import sys

PF = pathlib.Path(r"D:\GP-WebAutoTest")
sys.path.insert(0, str(PF))

from scripts.verify.sut_a_redesign.clean_worker_p6_care import build_runtime  # noqa: E402
from scripts.verify.sut_a_redesign.client import SutClient  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--mark", required=True)
    parser.add_argument("--env", default="env_a")
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()

    client = SutClient(build_runtime(args.env))
    mark = args.mark
    like = f"CALGATE-{mark}%"
    print(f"env={args.env} db={client.runtime.db.database} mark={mark} apply={args.apply}")

    plans = client.db_read(
        "SELECT plan_id, plan_code, plan_status, device_id FROM asset_calibration_plan "
        "WHERE organization LIKE %s ORDER BY plan_id", (like,))
    ids = [int(r["plan_id"]) for r in plans]
    print(f"plans={len(ids)} ids={ids}")
    evidence = {"mark": mark, "env": args.env, "plans": plans, "applied": bool(args.apply)}

    records = 0
    if ids:
        ph = ",".join(["%s"] * len(ids))
        records = int(client.db_read(
            f"SELECT COUNT(*) n FROM asset_calibration_record WHERE plan_id IN ({ph})", tuple(ids))[0]["n"] or 0)
    print(f"cal_records={records}")
    evidence["records"] = records

    if not args.apply:
        print("dry-run：没删任何行（加 --apply 才执行）")
        print(json.dumps(evidence, ensure_ascii=False, default=str))
        return 0

    if ids:
        ph = ",".join(["%s"] * len(ids))
        client.db_exec(f"DELETE FROM asset_calibration_record WHERE plan_id IN ({ph})", tuple(ids))
        client.db_exec(f"DELETE FROM asset_calibration_plan WHERE plan_id IN ({ph})", tuple(ids))

    left = int(client.db_scalar(
        "SELECT COUNT(*) FROM asset_calibration_plan WHERE organization LIKE %s", (like,)) or 0)
    dirty = int(client.db_scalar(
        "SELECT COUNT(*) FROM asset_device WHERE update_by = %s", (mark,)) or 0)
    evidence.update({"left_plans": left, "devices_touched_by_mark": dirty})
    print("after cleanup", json.dumps(evidence, ensure_ascii=False, default=str))
    return 0 if left == 0 and dirty == 0 else 1


if __name__ == "__main__":
    sys.exit(main())

