# -*- coding: utf-8 -*-
"""SUT-A 写链路体检（第三批）：类别 / 实验室 / 设备台账 CRUD、导出、提醒任务。

用法： .venv\\Scripts\\python.exe -B scripts\\audit\\probe_a_flows3.py [--port 18092]
"""
import argparse
import json
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

import pymysql

ROOT = Path(__file__).resolve().parents[2]
ENV = json.loads((ROOT / ".local" / "env.json").read_text(encoding="utf-8"))
CRED = json.loads((ROOT / ".local" / "ruoyi-domain-runtime" / "credentials.json").read_text(encoding="utf-8"))
DB_NAME = "ry_asset_env_a"
RESULTS = []
STAMP = time.strftime("%H%M%S")


def conn():
    m = ENV["mysql"]
    return pymysql.connect(host=m["host"], port=m["port"], user=m["root_user"],
                           password=m["root_password"], database=DB_NAME,
                           charset="utf8mb4", autocommit=True)


def http(base, path, method="GET", payload=None, token=None, raw=False):
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(base + path, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", "Bearer " + token)
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            body = resp.read()
            if raw:
                return resp.status, {"_bytes": len(body), "_type": resp.headers.get("Content-Type")}
            return resp.status, json.loads(body.decode("utf-8"))
    except urllib.error.HTTPError as exc:
        try:
            return exc.code, json.loads(exc.read().decode("utf-8"))
        except Exception:
            return exc.code, {}


def login(base, role):
    a = CRED[role]
    _, body = http(base, "/login", "POST", {"username": a["userName"], "password": a["password"]})
    return body.get("token")


def step(base, name, path, method, payload, token, raw=False):
    status, body = http(base, path, method, payload, token, raw)
    if raw:
        ok = status == 200 and body.get("_bytes", 0) > 1000
        RESULTS.append((name, ok, f"http={status} bytes={body.get('_bytes')} type={body.get('_type')}"))
        print(f"  {'OK ' if ok else 'BAD'} {name:26s} {body.get('_bytes')} bytes {body.get('_type')}")
        return body
    code = body.get("code")
    ok = status == 200 and code == 200
    RESULTS.append((name, ok, f"{code} {body.get('msg') or ''}"[:160]))
    print(f"  {'OK ' if ok else 'BAD'} {name:26s} code={code} {str(body.get('msg') or '')[:60]}")
    return body


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=18092)
    args = ap.parse_args()
    base = f"http://127.0.0.1:{args.port}"
    admin = login(base, "admin")
    if not admin:
        print("登录失败")
        return 1
    c = conn()
    cur = c.cursor()

    # ---------- 类别 ----------
    print("\n[设备类别] 新增 -> 修改 -> 停用")
    code_cat = f"PIPE_CAT_{STAMP}"
    step(base, "类别新增", "/asset/category", "POST",
         {"categoryCode": code_cat, "categoryName": "流水线体检类别", "parentId": 0}, admin)
    cur.execute("SELECT category_id FROM asset_category WHERE category_code=%s", (code_cat,))
    cat_id = cur.fetchone()[0]
    step(base, "类别修改", "/asset/category", "PUT",
         {"categoryId": cat_id, "categoryCode": code_cat, "categoryName": "流水线体检类别(改)"}, admin)

    # ---------- 实验室 ----------
    print("\n[实验室] 新增 -> 修改")
    code_lab = f"PIPE_LAB_{STAMP}"
    cur.execute("SELECT user_id FROM sys_user WHERE user_name='lab_manager01'")
    lab_mgr = cur.fetchone()[0]
    step(base, "实验室新增", "/asset/lab", "POST",
         {"labCode": code_lab, "labName": "流水线体检实验室", "building": "体检楼", "managerUserId": lab_mgr}, admin)
    cur.execute("SELECT lab_id FROM asset_lab WHERE lab_code=%s", (code_lab,))
    lab_id = cur.fetchone()[0]
    step(base, "实验室修改", "/asset/lab", "PUT",
         {"labId": lab_id, "labCode": code_lab, "labName": "流水线体检实验室(改)"}, admin)

    # ---------- 设备台账 ----------
    print("\n[设备台账] 新增 -> 修改 -> 状态变更 -> 停用")
    code_dev = f"PIPE_DEV_{STAMP}"
    _, dep = http(base, "/asset/department/options", token=admin)
    dept_id = (dep.get("data") or [{}])[0].get("deptId") or (dep.get("data") or [{}])[0].get("id")
    step(base, "设备新增", "/asset/device", "POST",
         {"assetCode": code_dev, "deviceName": "流水线体检设备", "categoryId": cat_id, "labId": lab_id,
          "departmentId": dept_id, "purchaseDate": "2026-01-01", "purchasePrice": 1000, "warrantyUntil": "2028-01-01",
          "location": "体检楼101", "keeperUserId": lab_mgr}, admin)
    cur.execute("SELECT device_id, device_status FROM asset_device WHERE asset_code=%s", (code_dev,))
    row = cur.fetchone()
    dev_id = row[0] if row else None
    print(f"     DB: 新增设备={row}")
    if dev_id:
        step(base, "设备修改", "/asset/device", "PUT",
             {"deviceId": dev_id, "deviceName": "流水线体检设备(改)", "categoryId": cat_id, "labId": lab_id, "departmentId": dept_id, "remark": "体检"}, admin)
        step(base, "设备状态变更(转维修中)", f"/asset/device/{dev_id}/status", "PUT",
             {"targetStatus": "IN_MAINTENANCE", "reason": "体检：定期点检"}, admin)
        cur.execute("SELECT device_status FROM asset_device WHERE device_id=%s", (dev_id,))
        print(f"     DB: 状态={cur.fetchone()[0]}")
        step(base, "设备状态变更(回库存)", f"/asset/device/{dev_id}/status", "PUT",
             {"targetStatus": "IN_STOCK", "reason": "体检：点检完成"}, admin)
        step(base, "设备停用", f"/asset/device/deactivate/{dev_id}", "PUT", {}, admin)
        cur.execute("SELECT device_status FROM asset_device WHERE device_id=%s", (dev_id,))
        print(f"     DB: 停用后状态={cur.fetchone()[0]}")

    # 类别/实验室停用（此时已无在用设备）
    step(base, "类别停用", f"/asset/category/deactivate/{cat_id}", "PUT", {}, admin)
    step(base, "实验室停用", f"/asset/lab/deactivate/{lab_id}", "PUT", {}, admin)

    # ---------- 导出与提醒 ----------
    print("\n[导出 / 提醒]")
    step(base, "设备台账导出", "/asset/device/export", "GET", None, admin, raw=True)
    step(base, "报表汇总", "/asset/reports/summary", "GET", None, admin)
    body = step(base, "提醒任务执行", "/asset/reminders/run", "POST", {}, admin)
    print(f"     提醒结果={str(body.get('data'))[:200]}")

    c.close()
    bad = [r for r in RESULTS if not r[1]]
    print(f"\n失败 {len(bad)} / {len(RESULTS)}")
    for name, _ok, detail in bad:
        print(f"  - {name}: {detail}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
