# -*- coding: utf-8 -*-
"""SUT-A 全量只读探针：把所有 GET 接口按真实 id 打一遍，看有没有 500 / 空实现 / 参数错。

只读，不写任何数据。默认打 env_a（18092），失败再打主库实例（18082）。

用法： .venv\\Scripts\\python.exe -B scripts\\audit\\probe_a_get.py [--port 18092] [--role admin]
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


def db():
    m = ENV["mysql"]
    return pymysql.connect(host=m["host"], port=m["port"], user=m["root_user"],
                           password=m["root_password"], charset="utf8mb4")


def ids():
    """从主库取一批真实主键；快照恢复会保留 id，所以 env 库同样适用。"""
    conn = db()
    cur = conn.cursor()
    out = {}
    queries = {
        "device": "SELECT device_id FROM ry_asset_verify_20261122.asset_device WHERE del_flag='0' ORDER BY device_id LIMIT 1",
        "category": "SELECT category_id FROM ry_asset_verify_20261122.asset_category WHERE del_flag='0' ORDER BY category_id LIMIT 1",
        "lab": "SELECT lab_id FROM ry_asset_verify_20261122.asset_lab WHERE del_flag='0' ORDER BY lab_id LIMIT 1",
        "loan": "SELECT loan_id FROM ry_asset_verify_20261122.asset_loan WHERE del_flag='0' ORDER BY loan_id DESC LIMIT 1",
        "order": "SELECT order_id FROM ry_asset_verify_20261122.asset_maintenance_order WHERE del_flag='0' ORDER BY order_id DESC LIMIT 1",
        "cal_plan": "SELECT plan_id FROM ry_asset_verify_20261122.asset_calibration_plan WHERE del_flag='0' ORDER BY plan_id LIMIT 1",
        "mnt_plan": "SELECT plan_id FROM ry_asset_verify_20261122.asset_maintenance_plan WHERE del_flag='0' ORDER BY plan_id LIMIT 1",
        "scrap": "SELECT scrap_id FROM ry_asset_verify_20261122.asset_device_scrap WHERE del_flag='0' ORDER BY scrap_id LIMIT 1",
        "transfer": "SELECT transfer_id FROM ry_asset_verify_20261122.asset_device_transfer WHERE del_flag='0' ORDER BY transfer_id LIMIT 1",
        "resv": "SELECT reservation_id FROM ry_asset_verify_20261122.asset_device_reservation WHERE del_flag='0' ORDER BY reservation_id LIMIT 1",
        "inv_task": "SELECT task_id FROM ry_asset_verify_20261122.asset_inventory_task WHERE del_flag='0' ORDER BY task_id LIMIT 1",
        "check": "SELECT check_id FROM ry_asset_verify_20261122.asset_safety_check WHERE del_flag='0' ORDER BY check_id LIMIT 1",
        "issue": "SELECT issue_id FROM ry_asset_verify_20261122.asset_safety_issue WHERE del_flag='0' ORDER BY issue_id LIMIT 1",
        "acceptance": "SELECT acceptance_id FROM ry_asset_verify_20261122.asset_device_acceptance ORDER BY acceptance_id LIMIT 1",
        "document": "SELECT document_id FROM ry_asset_verify_20261122.asset_device_document WHERE del_flag='0' ORDER BY document_id LIMIT 1",
    }
    for key, sql in queries.items():
        cur.execute(sql)
        row = cur.fetchone()
        out[key] = row[0] if row else None
    conn.close()
    return out


def call(base, path, token=None):
    req = urllib.request.Request(base + path)
    if token:
        req.add_header("Authorization", "Bearer " + token)
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            body = resp.read()
            try:
                return resp.status, json.loads(body.decode("utf-8"))
            except Exception:
                return resp.status, {"_binary": len(body)}
    except urllib.error.HTTPError as exc:
        raw = exc.read()
        try:
            return exc.code, json.loads(raw.decode("utf-8"))
        except Exception:
            return exc.code, {"_raw": raw[:200].decode("utf-8", "ignore")}


def login(base, role):
    acct = CRED[role]
    status, body = call_post(base, "/login", {"username": acct["userName"], "password": acct["password"]})
    return body.get("token"), body.get("msg")


def call_post(base, path, payload):
    data = json.dumps(payload).encode()
    req = urllib.request.Request(base + path, data=data, method="POST")
    req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        try:
            return exc.code, json.loads(exc.read().decode("utf-8"))
        except Exception:
            return exc.code, {}


def build_cases(i):
    page = "?pageNum=1&pageSize=10"
    cases = [
        ("校准计划列表", "/asset/calibrations/list" + page),
        ("校准计划详情", f"/asset/calibrations/{i['cal_plan']}"),
        ("校准记录", f"/asset/calibrations/{i['cal_plan']}/records"),
        ("设备类别列表", "/asset/category/list" + page),
        ("设备类别详情", f"/asset/category/{i['category']}"),
        ("工作台统计", "/asset/dashboard/summary"),
        ("部门下拉", "/asset/department/options"),
        ("验收上架列表", "/asset/device-acceptances" + page),
        ("设备台账列表", "/asset/device/list" + page),
        ("设备详情", f"/asset/device/{i['device']}"),
        ("保管变更历史", f"/asset/devices/{i['device']}/custody-history"),
        ("设备附件列表", f"/asset/devices/{i['device']}/documents"),
        ("预约列表", "/asset/reservations" + page),
        ("可预约设备", "/asset/reservations/available-devices?pageNum=1&pageSize=10"),
        ("预约使用记录", "/asset/reservations/usage-records?pageNum=1&pageSize=10"),
        ("预约详情", f"/asset/reservations/{i['resv']}"),
        ("报废列表", "/asset/scrap/list" + page),
        ("报废详情", f"/asset/scrap/{i['scrap']}"),
        ("调拨列表", "/asset/transfers" + page),
        ("调拨详情", f"/asset/transfers/{i['transfer']}"),
        ("设备调拨历史", f"/asset/transfers/device/{i['device']}/history"),
        ("盘点任务列表", "/asset/inventory/tasks" + page),
        ("盘点任务详情", f"/asset/inventory/tasks/{i['inv_task']}"),
        ("盘点差异列表", "/asset/inventory/discrepancies" + page),
        ("实验室列表", "/asset/lab/list" + page),
        ("实验室详情", f"/asset/lab/{i['lab']}"),
        ("借用列表", "/asset/loan/list" + page),
        ("借用详情", f"/asset/loan/{i['loan']}"),
        ("领取交接记录", f"/asset/loan/{i['loan']}/handover"),
        ("归还验收记录", f"/asset/loan/{i['loan']}/return-inspection"),
        ("维修工单列表", "/asset/maintenance/list" + page),
        ("维修工单详情", f"/asset/maintenance/{i['order']}"),
        ("维修处理记录", f"/asset/maintenance/{i['order']}/records"),
        ("维修时间线", f"/asset/maintenance/{i['order']}/timeline"),
        ("保养计划列表", "/asset/maintenance-plans/list" + page),
        ("保养计划详情", f"/asset/maintenance-plans/{i['mnt_plan']}"),
        ("保养执行记录", f"/asset/maintenance-plans/{i['mnt_plan']}/executions"),
        ("人员下拉", "/asset/people/options?purpose=keeper"),
        ("报表汇总", "/asset/reports/summary"),
        ("安全项清单", "/asset/safety/items"),
        ("安全检查列表", "/asset/safety/checks" + page),
        ("安全检查详情", f"/asset/safety/checks/{i['check']}"),
        ("安全隐患列表", "/asset/safety/issues" + page),
        ("隐患照片列表", f"/asset/safety/issues/{i['issue']}/photos"),
    ]
    if i.get("acceptance"):
        cases.append(("验收上架详情", f"/asset/device-acceptances/{i['acceptance']}"))
    if i.get("document"):
        cases.append(("设备附件详情", f"/asset/devices/{i['device']}/documents/{i['document']}"))
    return cases


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=18092)
    ap.add_argument("--role", default="admin")
    args = ap.parse_args()
    base = f"http://127.0.0.1:{args.port}"

    token, msg = login(base, args.role)
    if not token:
        print(f"登录失败：{msg}")
        return 1
    print(f"登录 {args.role} @ {base} 成功\n")

    i = ids()
    bad = []
    for name, path in build_cases(i):
        status, body = call(base, path, token)
        code = body.get("code")
        ok = status == 200 and code == 200
        detail = ""
        if not ok:
            detail = f"{body.get('code')}/{body.get('msg') or body.get('_raw') or body.get('_binary')}"
            bad.append((name, path, detail))
        flag = "OK " if ok else "BAD"
        rows = body.get("total", body.get("rows", "") if not isinstance(body.get("rows"), list) else len(body["rows"]))
        print(f"  {flag} {name:14s} {path.split('?')[0]:52s} {detail if not ok else rows}")

    print(f"\n失败 {len(bad)} / {len(build_cases(i))}")
    for name, path, detail in bad:
        print(f"  - {name} {path} -> {detail}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
