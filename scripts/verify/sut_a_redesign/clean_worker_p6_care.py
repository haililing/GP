# -*- coding: utf-8 -*-
"""P6 保养/校准 Worker 夹具清理（按 MARK，默认 dry-run）。

为什么单独一个脚本
------------------
Worker 任务结束后会整库恢复快照，但「释放后恢复」是异步的：任务 COMPLETED 时库里仍留着
本轮夹具（HANDOVER §4「任务 COMPLETED ≠ 环境已恢复」）。清理按**业务标识**反查，不用裸 id：

  保养：asset_maintenance_plan.plan_name 含 MARK → plan_id → asset_maintenance_task → 
        task_review / execution → 最后删 plan；
  校准：asset_calibration_plan.organization 含 MARK → plan_id → asset_calibration_record →
        记录建立的 CALIBRATION 限制（source_id = record_id）→ 最后删 plan；
  预约：asset_device_reservation.purpose 含 MARK；
  设备：只把「因为本计划才变成必须校准」的设备恢复成 calibration_required=0 / valid_until=NULL，
        并且仅当该设备没有别的校准计划、没有未结限制时才把 service_status 回 READY。

用法
----
    .venv\\Scripts\\python.exe scripts/verify/sut_a_redesign/clean_worker_p6_care.py --mark <MARK>
    ... --apply      真删（不带 --apply 只打印将要删的行数）
"""
from __future__ import annotations

import argparse
import json
import pathlib
import sys

PF = pathlib.Path(r"D:\GP-WebAutoTest")
sys.path.insert(0, str(PF))

from scripts.verify.sut_a_redesign.client import SutClient  # noqa: E402
from scripts.verify.sut_a_redesign.config import DbConfig, RuntimeConfig  # noqa: E402


def build_runtime(env_code: str) -> RuntimeConfig:
    env = json.loads((PF / ".local" / "env.json").read_text(encoding="utf-8"))
    base = json.loads((PF / ".local" / "a-redesign-runtime.json").read_text(encoding="utf-8"))
    cfg = (env.get("environments") or {})[env_code]
    db = base["db"]
    return RuntimeConfig(
        base_url=f"http://127.0.0.1:{int(cfg['backend_port'])}",
        db=DbConfig(host=db["host"], port=int(db["port"]), user=db["user"],
                    password=db["password"], database=cfg["db"]),
        users=base.get("users") or {}, run_key=env_code,
    )


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--mark", required=True, help="用例 MARK（plan_name / organization 里带的标识）")
    parser.add_argument("--env", default="env_a", help="env_a / env_b / env_variant（默认 env_a，与项目绑定环境一致）")
    parser.add_argument("--apply", action="store_true", help="真删；不带只打印计数")
    args = parser.parse_args()

    client = SutClient(build_runtime(args.env))
    mark = args.mark
    print(f"env={args.env} db={client.runtime.db.database} mark={mark} apply={args.apply}")

    plans = client.db_read("SELECT plan_id, plan_name FROM asset_maintenance_plan "
                           "WHERE locate(%s, plan_name) > 0", (mark,))
    cal_plans = client.db_read("SELECT plan_id, organization, device_id FROM asset_calibration_plan "
                               "WHERE locate(%s, organization) > 0", (mark,))
    plan_ids = [int(r["plan_id"]) for r in plans]
    cal_ids = [int(r["plan_id"]) for r in cal_plans]
    print(f"plans={plan_ids} cal_plans={cal_ids}")

    counts: dict[str, int] = {}
    if plan_ids:
        ph = ",".join(["%s"] * len(plan_ids))
        args_ = tuple(plan_ids)
        counts["task_review"] = client.db_read(
            f"SELECT COUNT(*) n FROM asset_maintenance_task_review WHERE task_id IN "
            f"(SELECT task_id FROM asset_maintenance_task WHERE plan_id IN ({ph}))", args_)[0]["n"]
        counts["execution"] = client.db_read(
            f"SELECT COUNT(*) n FROM asset_maintenance_execution WHERE plan_id IN ({ph})", args_)[0]["n"]
        counts["task"] = client.db_read(
            f"SELECT COUNT(*) n FROM asset_maintenance_task WHERE plan_id IN ({ph})", args_)[0]["n"]

    if cal_ids:
        ph = ",".join(["%s"] * len(cal_ids))
        args_ = tuple(cal_ids)
        counts["cal_record"] = client.db_read(
            f"SELECT COUNT(*) n FROM asset_calibration_record WHERE plan_id IN ({ph})", args_)[0]["n"]
        counts["cal_restriction"] = client.db_read(
            "SELECT COUNT(*) n FROM asset_device_restriction WHERE source_type = 'CALIBRATION' "
            f"AND source_id IN (SELECT record_id FROM asset_calibration_record WHERE plan_id IN ({ph}))",
            args_)[0]["n"]

    counts["reservation"] = client.db_read(
        "SELECT COUNT(*) n FROM asset_device_reservation WHERE locate(%s, purpose) > 0", (mark,))[0]["n"]
    print("counts", json.dumps(counts, ensure_ascii=False))

    if not args.apply:
        print("dry-run：没删任何行（加 --apply 才执行）")
        return 0

    # ---- 真删（顺序：复核/执行/记录/限制 → 计划） ----
    if plan_ids:
        ph = ",".join(["%s"] * len(plan_ids))
        args_ = tuple(plan_ids)
        client.db_exec(f"DELETE FROM asset_maintenance_task_review WHERE task_id IN "
                       f"(SELECT task_id FROM asset_maintenance_task WHERE plan_id IN ({ph}))", args_)
        client.db_exec(f"DELETE FROM asset_maintenance_execution WHERE plan_id IN ({ph})", args_)
        client.db_exec(f"DELETE FROM asset_maintenance_task WHERE plan_id IN ({ph})", args_)
    if cal_ids:
        ph = ",".join(["%s"] * len(cal_ids))
        args_ = tuple(cal_ids)
        client.db_exec("DELETE FROM asset_device_restriction WHERE source_type = 'CALIBRATION' "
                       f"AND source_id IN (SELECT record_id FROM asset_calibration_record WHERE plan_id IN ({ph}))",
                       args_)
        client.db_exec(f"DELETE FROM asset_calibration_record WHERE plan_id IN ({ph})", args_)
    client.db_exec("DELETE FROM asset_device_reservation WHERE locate(%s, purpose) > 0", (mark,))
    if plan_ids:
        ph = ",".join(["%s"] * len(plan_ids))
        client.db_exec(f"DELETE FROM asset_maintenance_plan WHERE plan_id IN ({ph})", tuple(plan_ids))
    # 设备恢复：只对「本计划带来的校准要求」且没有其它校准计划的设备
    # 注意：这里必须在删掉本批计划之后判「还有没有别的计划」，否则本批自己的行会被当成
    # “其它计划”，设备永远恢复不到 0（2026-12-10 修复：先删计划再判，或用 NOT IN 排除本批）。
    cal_ph = ",".join(["%s"] * len(cal_ids)) if cal_ids else None
    for row in cal_plans:
        device_id = int(row["device_id"])
        if cal_ph:
            others = client.db_scalar(
                f"SELECT COUNT(*) FROM asset_calibration_plan WHERE device_id = %s "
                f"AND plan_id NOT IN ({cal_ph})", (device_id, *cal_ids))
        else:
            others = client.db_scalar("SELECT COUNT(*) FROM asset_calibration_plan WHERE device_id = %s", (device_id,))
        if int(others or 0) > 0:
            continue
        active = client.db_scalar("SELECT COUNT(*) FROM asset_device_restriction "
                                  "WHERE device_id = %s AND active_marker = 0", (device_id,))
        if int(active or 0) > 0:
            client.db_exec("UPDATE asset_device SET calibration_required = 0, calibration_valid_until = NULL, "
                           "update_by = %s, update_time = sysdate() WHERE device_id = %s", (mark, device_id))
        else:
            client.db_exec("UPDATE asset_device SET calibration_required = 0, calibration_valid_until = NULL, "
                           "service_status = 'READY', device_status = 'IN_USE', "
                           "update_by = %s, update_time = sysdate() WHERE device_id = %s", (mark, device_id))
    if cal_ids:
        ph = ",".join(["%s"] * len(cal_ids))
        client.db_exec(f"DELETE FROM asset_calibration_plan WHERE plan_id IN ({ph})", tuple(cal_ids))

    left = {
        "plan": client.db_scalar("SELECT COUNT(*) FROM asset_maintenance_plan WHERE locate(%s, plan_name) > 0", (mark,)),
        "cal_plan": client.db_scalar("SELECT COUNT(*) FROM asset_calibration_plan WHERE locate(%s, organization) > 0", (mark,)),
        "reservation": client.db_scalar("SELECT COUNT(*) FROM asset_device_reservation WHERE locate(%s, purpose) > 0", (mark,)),
    }
    print("after cleanup", left)
    return 0 if not any(int(v or 0) for v in left.values()) else 1


if __name__ == "__main__":
    sys.exit(main())
