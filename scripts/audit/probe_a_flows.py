# -*- coding: utf-8 -*-
"""SUT-A 写链路体检：维修 / 报废 / 调拨 / 预约 四条主流程，在环境库上真跑一遍。

默认打 env_a(18092)，跑完可用 scripts/env/restore.py 还原。
每一步打印 接口 -> code/msg；最后用 SQL 校验终态（订单状态、设备状态、过程记录）。

用法： .venv\\Scripts\\python.exe -B scripts\\audit\\probe_a_flows.py [--port 18092]
"""
import argparse
import json
import sys
import urllib.error
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path

import pymysql

ROOT = Path(__file__).resolve().parents[2]
ENV = json.loads((ROOT / ".local" / "env.json").read_text(encoding="utf-8"))
CRED = json.loads((ROOT / ".local" / "ruoyi-domain-runtime" / "credentials.json").read_text(encoding="utf-8"))
DB_NAME = "ry_asset_env_a"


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
        with urllib.request.urlopen(req, timeout=30) as resp:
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


RESULTS = []


def step(base, name, path, method, payload, token, expect_code=200):
    status, body = http(base, path, method, payload, token)
    code = body.get("code")
    ok = status == 200 and code == expect_code
    RESULTS.append((name, ok, f"{code} {body.get('msg') or body.get('data') or ''}"[:160]))
    print(f"  {'OK ' if ok else 'BAD'} {name:26s} code={code} {str(body.get('msg') or '')[:70]}")
    return body


def pick_free_device(cursor, exclude=()):
    marks = ",".join(str(x) for x in exclude) or "0"
    cursor.execute(
        "SELECT device_id FROM asset_device d WHERE d.del_flag='0' AND d.device_status='IN_USE' "
        f"AND d.device_id NOT IN ({marks}) "
        "AND NOT EXISTS (SELECT 1 FROM asset_loan l WHERE l.device_id=d.device_id "
        "  AND l.loan_status IN ('SUBMITTED','APPROVED','BORROWED','RETURN_PENDING') AND l.del_flag='0') "
        "AND NOT EXISTS (SELECT 1 FROM asset_maintenance_order o WHERE o.device_id=d.device_id "
        "  AND o.maintenance_status IN ('PENDING','PROCESSING','ACCEPTANCE') AND o.del_flag='0') "
        "ORDER BY d.device_id LIMIT 1")
    row = cursor.fetchone()
    return row[0] if row else None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=18092)
    args = ap.parse_args()
    base = f"http://127.0.0.1:{args.port}"

    admin = login(base, "admin")
    mgr = login(base, "asset_mgr")
    tech = login(base, "technician01")
    if not (admin and mgr and tech):
        print("登录失败")
        return 1

    c = conn()
    cur = c.cursor()
    cur.execute("SELECT user_id FROM sys_user WHERE user_name='technician01'")
    tech_id = cur.fetchone()[0]
    cur.execute("SELECT lab_id FROM asset_lab WHERE del_flag='0' ORDER BY lab_id DESC LIMIT 1")
    other_lab = cur.fetchone()[0]
    used = []

    # ---------- 维修 ----------
    print("\n[维修] 报修 -> 开始 -> 提交验收 -> 完成")
    dev = pick_free_device(cur, used)
    used.append(dev)
    body = step(base, "报修", "/asset/maintenance", "POST",
                {"deviceId": dev, "faultLevel": "HIGH", "faultDescription": "流水线体检：开机无反应"}, admin)
    cur.execute("SELECT order_id FROM asset_maintenance_order WHERE device_id=%s AND del_flag='0' ORDER BY order_id DESC LIMIT 1", (dev,))
    order_id = cur.fetchone()[0]
    step(base, "开始维修", f"/asset/maintenance/{order_id}/start", "POST",
         {"assignedUserId": tech_id, "remark": "已开始检查电源"}, tech)
    step(base, "提交验收", f"/asset/maintenance/{order_id}/submit-acceptance", "POST",
         {"handlingResult": "更换电源模块并测试通过"}, tech)
    step(base, "完成维修", f"/asset/maintenance/{order_id}/complete", "POST",
         {"handlingResult": "更换电源模块并测试通过", "acceptanceRemark": "验收合格", "maintenanceCost": 320}, admin)
    cur.execute("SELECT maintenance_status, maintenance_cost, completed_time FROM asset_maintenance_order WHERE order_id=%s", (order_id,))
    row = cur.fetchone()
    print(f"     DB: status={row[0]} cost={row[1]} completed={row[2]}")
    cur.execute("SELECT device_status FROM asset_device WHERE device_id=%s", (dev,))
    print(f"     DB: device_status={cur.fetchone()[0]}")
    cur.execute("SELECT COUNT(*) FROM asset_maintenance_record WHERE order_id=%s", (order_id,))
    print(f"     DB: 处理记录 {cur.fetchone()[0]} 条")

    # 负向：处理中工单取消
    print("\n[维修] 负向：处理中的工单能否取消")
    dev2 = pick_free_device(cur, used)
    used.append(dev2)
    step(base, "报修(第二单)", "/asset/maintenance", "POST",
         {"deviceId": dev2, "faultLevel": "LOW", "faultDescription": "流水线体检：异响"}, admin)
    cur.execute("SELECT order_id FROM asset_maintenance_order WHERE device_id=%s AND del_flag='0' ORDER BY order_id DESC LIMIT 1", (dev2,))
    order2 = cur.fetchone()[0]
    step(base, "开始维修(第二单)", f"/asset/maintenance/{order2}/start", "POST",
         {"assignedUserId": tech_id, "remark": "开始排查"}, tech)
    body = http(base, f"/asset/maintenance/{order2}/cancel", "POST",
                {"remark": "备件长期缺货，取消工单", "handlingResult": "已拆检，待备件"}, admin)[1]
    print(f"     取消结果: code={body.get('code')} msg={body.get('msg')}")
    RESULTS.append(("处理中工单取消", body.get("code") == 200, f"{body.get('code')} {body.get('msg')}"))

    # ---------- 报废 ----------
    print("\n[报废] 申请 -> 审批 -> 完成")
    dev3 = pick_free_device(cur, used)
    used.append(dev3)
    step(base, "报废申请", "/asset/scrap", "POST",
         {"deviceId": dev3, "reason": "流水线体检：主板烧毁无维修价值"}, admin)
    cur.execute("SELECT scrap_id FROM asset_device_scrap WHERE device_id=%s AND del_flag='0' ORDER BY scrap_id DESC LIMIT 1", (dev3,))
    scrap_id = cur.fetchone()[0]
    step(base, "报废审批", f"/asset/scrap/{scrap_id}/approve", "POST", {"reviewRemark": "同意报废"}, mgr)
    step(base, "报废完成", f"/asset/scrap/{scrap_id}/complete", "POST", {}, mgr)
    cur.execute("SELECT scrap_status FROM asset_device_scrap WHERE scrap_id=%s", (scrap_id,))
    cur.execute("SELECT device_status FROM asset_device WHERE device_id=%s", (dev3,))
    print(f"     DB: 报废单={cur.fetchone()[0]} 设备=" + str(cur.fetchone()))

    # ---------- 调拨 ----------
    print("\n[调拨] 申请 -> 审批 -> 完成")
    dev4 = pick_free_device(cur, used)
    used.append(dev4)
    cur.execute("SELECT lab_id, location, keeper_user_id FROM asset_device WHERE device_id=%s", (dev4,))
    from_lab, from_loc, from_keeper = cur.fetchone()
    step(base, "调拨申请", "/asset/transfers", "POST",
         {"deviceId": dev4, "toLabId": other_lab, "toLocation": "流水线体检-新位置", "reason": "实验室调整"}, admin)
    cur.execute("SELECT transfer_id FROM asset_device_transfer WHERE device_id=%s AND del_flag='0' ORDER BY transfer_id DESC LIMIT 1", (dev4,))
    transfer_id = cur.fetchone()[0]
    step(base, "调拨审批", f"/asset/transfers/{transfer_id}/approve", "POST", {"reviewRemark": "同意"}, mgr)
    step(base, "调拨完成", f"/asset/transfers/{transfer_id}/complete", "POST", {}, mgr)
    cur.execute("SELECT transfer_status FROM asset_device_transfer WHERE transfer_id=%s", (transfer_id,))
    st = cur.fetchone()[0]
    cur.execute("SELECT lab_id, location FROM asset_device WHERE device_id=%s", (dev4,))
    print(f"     DB: 调拨单={st} 设备归属={cur.fetchone()} (原 {from_lab}/{from_loc})")
    cur.execute("SELECT COUNT(*) FROM asset_device_custody WHERE device_id=%s", (dev4,))
    print(f"     DB: 保管记录 {cur.fetchone()[0]} 条")

    # ---------- 预约 ----------
    print("\n[预约] 申请 -> 审批 -> 完成")
    dev5 = pick_free_device(cur, used)
    used.append(dev5)
    start = (datetime.now() + timedelta(days=2)).strftime("%Y-%m-%d %H:%M:%S")
    end = (datetime.now() + timedelta(days=2, hours=2)).strftime("%Y-%m-%d %H:%M:%S")
    step(base, "预约申请", "/asset/reservations", "POST",
         {"deviceId": dev5, "purpose": "流水线体检：教学使用", "startTime": start, "endTime": end}, admin)
    cur.execute("SELECT reservation_id FROM asset_device_reservation WHERE device_id=%s AND del_flag='0' ORDER BY reservation_id DESC LIMIT 1", (dev5,))
    resv = cur.fetchone()[0]
    step(base, "预约审批", f"/asset/reservations/{resv}/approve", "POST", {"reviewRemark": "同意"}, mgr)
    step(base, "预约完成", f"/asset/reservations/{resv}/complete", "POST", {}, mgr)
    cur.execute("SELECT reservation_status FROM asset_device_reservation WHERE reservation_id=%s", (resv,))
    print(f"     DB: 预约状态={cur.fetchone()[0]}")

    c.close()
    bad = [r for r in RESULTS if not r[1]]
    print(f"\n失败 {len(bad)} / {len(RESULTS)}")
    for name, _ok, detail in bad:
        print(f"  - {name}: {detail}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
