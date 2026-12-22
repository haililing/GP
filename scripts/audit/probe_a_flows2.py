# -*- coding: utf-8 -*-
"""SUT-A 写链路体检（第二批）：盘点 / 保养计划 / 校准 / 安全检查 / 到货验收。

在 env_a(18092) 上真跑，跑完用 scripts/env/restore.py 还原。

用法： .venv\\Scripts\\python.exe -B scripts\\audit\\probe_a_flows2.py [--port 18092]
"""
import argparse
import json
import sys
import urllib.error
import urllib.request
from pathlib import Path

import pymysql

ROOT = Path(__file__).resolve().parents[2]
ENV = json.loads((ROOT / ".local" / "env.json").read_text(encoding="utf-8"))
CRED = json.loads((ROOT / ".local" / "ruoyi-domain-runtime" / "credentials.json").read_text(encoding="utf-8"))
DB_NAME = "ry_asset_env_a"

RESULTS = []


def conn():
    m = ENV["mysql"]
    return pymysql.connect(host=m["host"], port=m["port"], user=m["root_user"],
                           password=m["root_password"], database=DB_NAME,
                           charset="utf8mb4", autocommit=True)


def http(base, path, method="GET", payload=None, token=None):
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(base + path, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", "Bearer " + token)
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        try:
            return exc.code, json.loads(exc.read().decode("utf-8"))
        except Exception:
            return exc.code, {}


def login(base, role):
    a = CRED[role]
    _, body = http(base, "/login", "POST", {"username": a["userName"], "password": a["password"]})
    return body.get("token")


def step(base, name, path, method, payload, token, expect=200, quiet=False):
    status, body = http(base, path, method, payload, token)
    code = body.get("code")
    ok = status == 200 and code == expect
    RESULTS.append((name, ok, f"{code} {body.get('msg') or ''}"[:160]))
    if not quiet:
        print(f"  {'OK ' if ok else 'BAD'} {name:30s} code={code} {str(body.get('msg') or '')[:60]}")
    return body


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=18092)
    args = ap.parse_args()
    base = f"http://127.0.0.1:{args.port}"

    admin, mgr = login(base, "admin"), login(base, "asset_mgr")
    if not (admin and mgr):
        print("登录失败")
        return 1
    c = conn()
    cur = c.cursor()
    cur.execute("SELECT user_id FROM sys_user WHERE user_name='technician01'")
    tech_id = cur.fetchone()[0]

    # ---------- 盘点：全对 ----------
    print("\n[盘点] 建任务 -> 全部核对 -> 结束")
    step(base, "创建盘点任务(全对)", "/asset/inventory/tasks", "POST",
         {"labId": 12, "taskName": "流水线体检盘点-全对"}, admin)
    cur.execute("SELECT task_id FROM asset_inventory_task WHERE task_name='流水线体检盘点-全对' ORDER BY task_id DESC LIMIT 1")
    task1 = cur.fetchone()[0]
    cur.execute("SELECT item_id FROM asset_inventory_item WHERE task_id=%s ORDER BY item_id", (task1,))
    items = [r[0] for r in cur.fetchall()]
    for item_id in items:
        step(base, f"核对 {item_id}", f"/asset/inventory/tasks/{task1}/items/{item_id}", "POST",
             {"actualStatus": "FOUND"}, admin, quiet=True)
    step(base, "结束盘点(全对)", f"/asset/inventory/tasks/{task1}/complete", "POST", {}, admin)
    cur.execute("SELECT task_status FROM asset_inventory_task WHERE task_id=%s", (task1,))
    print(f"     DB: 任务状态={cur.fetchone()[0]} 明细={len(items)} 项")

    # ---------- 盘点：一件缺失 -> 差异处置 ----------
    print("\n[盘点] 建任务 -> 一件缺失 -> 结束 -> 处置 -> 审批")
    step(base, "创建盘点任务(缺失)", "/asset/inventory/tasks", "POST",
         {"labId": 12, "taskName": "流水线体检盘点-缺失"}, admin)
    cur.execute("SELECT task_id FROM asset_inventory_task WHERE task_name='流水线体检盘点-缺失' ORDER BY task_id DESC LIMIT 1")
    task2 = cur.fetchone()[0]
    cur.execute("SELECT item_id, device_id FROM asset_inventory_item WHERE task_id=%s ORDER BY item_id", (task2,))
    pairs = cur.fetchall()
    missing_item, missing_device = pairs[0]
    for item_id, _dev in pairs:
        body = {"actualStatus": "MISSING" if item_id == missing_item else "FOUND"}
        step(base, f"核对 {item_id}", f"/asset/inventory/tasks/{task2}/items/{item_id}", "POST", body, admin, quiet=True)
    step(base, "结束盘点(缺失)", f"/asset/inventory/tasks/{task2}/complete", "POST", {}, admin)
    cur.execute("SELECT device_status FROM asset_device WHERE device_id=%s", (missing_device,))
    print(f"     DB: 缺失设备状态={cur.fetchone()[0]}")
    cur.execute("SELECT discrepancy_id, status FROM asset_inventory_discrepancy WHERE device_id=%s ORDER BY discrepancy_id DESC LIMIT 1", (missing_device,))
    row = cur.fetchone()
    disc_id = row[0] if row else None
    print(f"     DB: 差异记录={row}")
    if disc_id:
        step(base, "差异处置申请(找回)", f"/asset/inventory/discrepancies/{disc_id}/apply", "POST",
             {"resolution": "FOUND", "remark": "已找回"}, admin)
        step(base, "差异审批", f"/asset/inventory/discrepancies/{disc_id}/approve", "POST",
             {"pass": True, "remark": "同意"}, mgr)
        cur.execute("SELECT status, resolution FROM asset_inventory_discrepancy WHERE discrepancy_id=%s", (disc_id,))
        print(f"     DB: 差异={cur.fetchone()}")
        cur.execute("SELECT device_status FROM asset_device WHERE device_id=%s", (missing_device,))
        print(f"     DB: 设备状态={cur.fetchone()[0]}")

    # ---------- 保养计划 ----------
    print("\n[保养计划] 新增 -> 执行")
    cur.execute("SELECT device_id FROM asset_device WHERE del_flag='0' ORDER BY device_id LIMIT 1")
    dev = cur.fetchone()[0]
    step(base, "新增保养计划", "/asset/maintenance-plans", "POST",
         {"deviceId": dev, "planName": "流水线体检保养", "cycleDays": 30,
          "nextDueDate": "2026-12-20", "assigneeUserId": tech_id}, admin)
    cur.execute("SELECT plan_id FROM asset_maintenance_plan WHERE plan_name='流水线体检保养' ORDER BY plan_id DESC LIMIT 1")
    plan_id = cur.fetchone()[0]
    step(base, "执行保养", f"/asset/maintenance-plans/{plan_id}/execute", "POST",
         {"result": "清洁与润滑完成", "cost": 80, "remark": "运行正常"}, admin)
    cur.execute("SELECT plan_status, last_executed_at, next_due_date FROM asset_maintenance_plan WHERE plan_id=%s", (plan_id,))
    print(f"     DB: 计划={cur.fetchone()}")
    cur.execute("SELECT COUNT(*) FROM asset_maintenance_execution WHERE plan_id=%s", (plan_id,))
    print(f"     DB: 执行记录={cur.fetchone()[0]} 条")

    # ---------- 校准 ----------
    print("\n[校准] 新增 -> 校准执行")
    step(base, "新增校准计划", "/asset/calibrations", "POST",
         {"deviceId": dev, "calibrationType": "INTERNAL", "organization": "计量中心",
          "cycleDays": 365, "nextDueDate": "2027-11-30"}, admin)
    cur.execute("SELECT plan_id FROM asset_calibration_plan WHERE device_id=%s ORDER BY plan_id DESC LIMIT 1", (dev,))
    cal_id = cur.fetchone()[0]
    step(base, "执行校准", f"/asset/calibrations/{cal_id}/calibrate", "POST",
         {"calibratedAt": "2026-11-30 10:00:00", "result": "PASS", "certificateNo": "CERT-PIPE-001", "cost": 200}, admin)
    cur.execute("SELECT plan_status, last_calibrated_at, next_due_date FROM asset_calibration_plan WHERE plan_id=%s", (cal_id,))
    print(f"     DB: 计划={cur.fetchone()}")
    cur.execute("SELECT COUNT(*) FROM asset_calibration_record WHERE plan_id=%s", (cal_id,))
    print(f"     DB: 校准记录={cur.fetchone()[0]} 条")

    # ---------- 安全检查 ----------
    print("\n[安全检查] 新建检查(含不合格项) -> 指派 -> 关闭")
    body = step(base, "新建安全检查", "/asset/safety/checks", "POST",
                {"deviceId": dev, "items": [
                    {"itemId": 1, "itemName": "外观", "passed": True},
                    {"itemId": 2, "itemName": "漏电保护", "passed": False, "remark": "测试不跳闸"}]}, admin)
    cur.execute("SELECT check_id, result FROM asset_safety_check WHERE device_id=%s ORDER BY check_id DESC LIMIT 1", (dev,))
    print(f"     DB: 检查单={cur.fetchone()}")
    cur.execute("SELECT issue_id, status FROM asset_safety_issue WHERE device_id=%s ORDER BY issue_id DESC LIMIT 1", (dev,))
    issue = cur.fetchone()
    print(f"     DB: 由检查生成的隐患={issue}")
    if issue:
        step(base, "隐患指派", f"/asset/safety/issues/{issue[0]}/assign", "POST",
             {"ownerUserId": tech_id, "dueDate": "2026-12-10"}, admin)
        step(base, "隐患关闭", f"/asset/safety/issues/{issue[0]}/close", "POST",
             {"closeRemark": "已更换漏电保护器"}, admin)
        cur.execute("SELECT status, closed_at FROM asset_safety_issue WHERE issue_id=%s", (issue[0],))
        print(f"     DB: 隐患终态={cur.fetchone()}")

    # ---------- 到货验收 ----------
    print("\n[到货验收] 到货登记 -> 验收通过 -> 生成台账")
    step(base, "到货登记", "/asset/device-acceptances", "POST",
         {"assetCode": "PIPE-ACC-001", "deviceName": "流水线体检设备", "categoryId": 1,
          "labId": 1, "arrivalDate": "2026-11-30", "model": "T-1", "purchasePrice": 12000}, admin)
    cur.execute("SELECT acceptance_id FROM asset_device_acceptance WHERE asset_code='PIPE-ACC-001' ORDER BY acceptance_id DESC LIMIT 1")
    acc = cur.fetchone()
    if acc:
        step(base, "验收通过", f"/asset/device-acceptances/{acc[0]}/pass", "POST", {"result": "验收合格"}, admin)
        cur.execute("SELECT acceptance_status FROM asset_device_acceptance WHERE acceptance_id=%s", (acc[0],))
        print(f"     DB: 验收单={cur.fetchone()[0]}")
        cur.execute("SELECT device_id, device_status FROM asset_device WHERE asset_code='PIPE-ACC-001'")
        print(f"     DB: 台账={cur.fetchone()}")
    else:
        print("     DB: 未生成到货单（上一步失败）")

    c.close()
    bad = [r for r in RESULTS if not r[1]]
    print(f"\n失败 {len(bad)} / {len(RESULTS)}")
    for name, _ok, detail in bad:
        print(f"  - {name}: {detail}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
