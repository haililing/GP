"""Seed and clean PH2 acceptance fixtures in the unified RuoYi verification database."""

import argparse
import json
import re
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path

import pymysql

ROOT = Path(__file__).resolve().parents[2]
CREDS = json.loads(
    (ROOT / ".local/ruoyi-domain-runtime/credentials.json").read_text(encoding="utf-8")
)
DB_CREDS_PATH = ROOT / ".local/ruoyi-db-credentials.json"
YML = Path(r"D:\RuoYi-Vue\ruoyi-admin\src\main\resources\application-druid.yml")
DB = "ry_asset_verify_20261122"
BASE = "http://127.0.0.1:18082"
UPLOAD_ROOT = Path(r"D:\RuoYi-Vue\uploads")
PDF_BYTES = (
    b"%PDF-1.4\n1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj\n"
    b"2 0 obj<</Type/Pages/Kids[]/Count 0>>endobj\ntrailer<</Root 1 0 R>>\n%%EOF\n"
)


def yml_value(key):
    """Fallback reader for the checked-in datasource YAML (password is a placeholder there)."""
    text = YML.read_text(encoding="utf-8")
    match = re.search(rf"^\s*{key}:\s*(\S+)\s*$", text, re.M)
    if match is None:
        raise SystemExit(f"datasource key {key} not found in {YML}")
    return match.group(1).strip().strip('"')


def db_credentials():
    if DB_CREDS_PATH.exists():
        data = json.loads(DB_CREDS_PATH.read_text(encoding="utf-8"))
        return data["user"], data["password"]
    return yml_value("username"), yml_value("password")


def db():
    user, password = db_credentials()
    return pymysql.connect(
        host="127.0.0.1",
        port=3306,
        user=user,
        password=password,
        database=DB,
        charset="utf8mb4",
        autocommit=True,
    )


def delete_photo_files(conn):
    """删掉已不存在隐患的照片文件：DROP/DELETE 都带不走磁盘文件。"""
    cur = conn.cursor()
    cur.execute(
        "SELECT a.storage_path FROM asset_safety_issue_attachment a "
        "LEFT JOIN asset_safety_issue i ON i.issue_id = a.issue_id WHERE i.issue_id IS NULL"
    )
    removed = 0
    for (relative,) in cur.fetchall():
        path = (UPLOAD_ROOT / relative).resolve() if relative else None
        if path and str(path).startswith(str(UPLOAD_ROOT.resolve())) and path.is_file():
            path.unlink()
            removed += 1
            try:
                parent = path.parent
                if parent.is_dir() and not any(parent.iterdir()):
                    parent.rmdir()
            except OSError:
                pass
    return removed


def cleanup():
    conn = db()
    cur = conn.cursor()
    cur.execute("SELECT device_id FROM asset_device WHERE asset_code LIKE 'PH2\\_%' OR asset_code LIKE 'PH3\\_%'")
    ids = [row[0] for row in cur.fetchall()]
    cur.execute(
        "DELETE x FROM asset_inventory_discrepancy x JOIN asset_inventory_task t "
        "ON t.task_id = x.task_id WHERE t.task_name LIKE 'PH2_%'"
    )
    cur.execute(
        "DELETE i FROM asset_inventory_item i JOIN asset_inventory_task t "
        "ON t.task_id = i.task_id WHERE t.task_name LIKE 'PH2_%'"
    )
    cur.execute("DELETE FROM asset_inventory_task WHERE task_name LIKE 'PH2_%'")
    # 023 隐患照片挂在隐患上，没有 device_id：先按设备删文件与记录，再删隐患本身
    if ids:
        placeholders = ",".join(["%s"] * len(ids))
        cur.execute(
            f"SELECT a.storage_path FROM asset_safety_issue_attachment a JOIN asset_safety_issue i "
            f"ON i.issue_id = a.issue_id WHERE i.device_id IN ({placeholders})",
            ids,
        )
        for (relative,) in cur.fetchall():
            path = (UPLOAD_ROOT / relative).resolve() if relative else None
            if path and str(path).startswith(str(UPLOAD_ROOT.resolve())) and path.is_file():
                path.unlink()
        cur.execute(
            f"DELETE a FROM asset_safety_issue_attachment a JOIN asset_safety_issue i "
            f"ON i.issue_id = a.issue_id WHERE i.device_id IN ({placeholders})",
            ids,
        )
    for device_id in ids:
        folder = UPLOAD_ROOT / "asset" / str(device_id)
        if folder.is_dir():
            for path in folder.iterdir():
                if path.is_file():
                    path.unlink()
            try:
                folder.rmdir()
            except OSError:
                pass
    if ids:
        placeholders = ",".join(["%s"] * len(ids))
        # 维修记录挂的是 order_id，没有 device_id，得先按订单删，否则订单删了记录留成孤儿
        cur.execute(
            f"DELETE r FROM asset_maintenance_record r JOIN asset_maintenance_order o "
            f"ON o.order_id = r.order_id WHERE o.device_id IN ({placeholders})",
            ids,
        )
        for table in (
            "asset_device_reservation",
            "asset_device_document",
            "asset_device_transfer",
            "asset_device_custody",
            "asset_device_scrap",
            "asset_maintenance_execution",
            "asset_maintenance_plan",
            "asset_maintenance_order",
            "asset_calibration_record",
            "asset_calibration_plan",
            "asset_inventory_item",
            "asset_device_acceptance",
            "asset_safety_issue",
            "asset_safety_check",
            "asset_loan",
        ):
            cur.execute(f"DELETE FROM {table} WHERE device_id IN ({placeholders})", ids)
        cur.execute(f"DELETE FROM asset_device WHERE device_id IN ({placeholders})", ids)
    # 用例 82 的到货单在设备生成前也可能存在，按编目资产编号兜底清一次
    cur.execute("DELETE FROM asset_device_acceptance WHERE asset_code LIKE 'PH2%' OR asset_code LIKE 'PH3%'")
    # 顺序很重要：设备删完之后再扫一遍孤儿单据，否则本轮刚删掉的设备会留下孤儿借用/调拨
    cur.execute(
        "DELETE t FROM asset_device_transfer t LEFT JOIN asset_device d ON d.device_id = t.device_id "
        "WHERE d.device_id IS NULL AND (t.to_location LIKE 'PH2%' OR t.reason LIKE 'PH2%')"
    )
    cur.execute(
        "DELETE l FROM asset_loan l LEFT JOIN asset_device d ON d.device_id = l.device_id "
        "WHERE d.device_id IS NULL AND (l.loan_code LIKE 'PH2L%' OR l.loan_code LIKE 'PH3L%')"
    )
    # 借用删掉以后，交接与归还验收还挂在 loan_id 上；这两张表此前没人清，每轮回归各留 24 条
    cur.execute(
        "DELETE h FROM asset_loan_handover h LEFT JOIN asset_loan l ON l.loan_id = h.loan_id "
        "WHERE l.loan_id IS NULL"
    )
    cur.execute(
        "DELETE r FROM asset_loan_return_inspection r LEFT JOIN asset_loan l ON l.loan_id = r.loan_id "
        "WHERE l.loan_id IS NULL"
    )
    # 安全类记录（检查 / 隐患 / 照片）此前完全不在清理范围内：设备删了它们留着，
    # 页面上就是「设备 /」的孤儿行，而且每跑一轮回归再增 2 条检查 + 1 条隐患。
    delete_photo_files(conn)
    cur.execute(
        "DELETE a FROM asset_safety_issue_attachment a LEFT JOIN asset_safety_issue i "
        "ON i.issue_id = a.issue_id WHERE i.issue_id IS NULL"
    )
    cur.execute(
        "DELETE i FROM asset_safety_issue i LEFT JOIN asset_device d ON d.device_id = i.device_id "
        "WHERE d.device_id IS NULL"
    )
    cur.execute(
        "DELETE c FROM asset_safety_check c LEFT JOIN asset_device d ON d.device_id = c.device_id "
        "WHERE d.device_id IS NULL"
    )
    # 保养计划的 plan_code 被服务端改写成 M<uuid>，按前缀清不到，只能按设备与孤儿判定
    cur.execute(
        "DELETE e FROM asset_maintenance_execution e LEFT JOIN asset_maintenance_plan p "
        "ON p.plan_id = e.plan_id WHERE p.plan_id IS NULL"
    )
    cur.execute(
        "DELETE p FROM asset_maintenance_plan p LEFT JOIN asset_device d ON d.device_id = p.device_id "
        "WHERE d.device_id IS NULL"
    )
    # 档案的 document_name 保留上传时的原始文件名，所以 PH2 前缀能清到；这几条挂在非 PH2 设备上
    cur.execute("SELECT document_id, storage_path FROM asset_device_document WHERE document_name LIKE 'PH2\\_%'")
    ph2_docs = cur.fetchall()
    for _, relative in ph2_docs:
        path = (UPLOAD_ROOT / relative).resolve() if relative else None
        if path and str(path).startswith(str(UPLOAD_ROOT.resolve())) and path.is_file():
            path.unlink()
    cur.execute("DELETE FROM asset_device_document WHERE document_name LIKE 'PH2\\_%'")
    # 兜底：记录清干净后，磁盘上不该再有没被引用的文件（回滚演练、手工清库最容易留）
    try:
        sys.path.insert(0, str(ROOT / "scripts"))
        from scan_orphan_files import sweep_orphan_files

        sweep = sweep_orphan_files(conn, apply=True)
    except Exception as exc:  # 清理失败要报出来，但不能让 --clean 直接中断
        sweep = {"error": f"{type(exc).__name__}: {exc}"}
    conn.close()
    if sweep.get("deleted"):
        print(json.dumps({"orphan_files_removed": sweep}, ensure_ascii=False), flush=True)
    return len(ids)


def api(method, path, token=None, body=None):
    import urllib.error
    import urllib.request

    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(BASE + path, data=data, method=method)
    if data:
        req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", "Bearer " + token)
    try:
        with urllib.request.urlopen(req, timeout=15) as response:
            return json.loads(response.read().decode())
    except urllib.error.HTTPError as error:
        return json.loads(error.read().decode() or "{}")


def api_upload(path, token, files, data):
    import requests

    response = requests.post(
        BASE + path,
        headers={"Authorization": "Bearer " + token},
        files=files,
        data=data,
        timeout=30,
    )
    return response.json()


def login(who, password=None):
    cred = CREDS[who]
    return api(
        "POST",
        "/login",
        body={"username": cred["userName"], "password": password or cred["password"]},
    )["token"]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--clean", action="store_true", help="only remove PH2_ fixtures")
    args = parser.parse_args()

    removed = cleanup()
    if args.clean:
        print(json.dumps({"removed_previous": removed, "mode": "clean"}, ensure_ascii=False))
        return

    manager = login("asset_mgr")
    member = login("lab_user01")
    admin = login("admin")
    technician = login("technician01")
    labs = api("GET", "/asset/lab/list?pageSize=20", manager)["rows"]
    categories = api("GET", "/asset/category/list?pageSize=20", manager)["rows"]
    departments = api("GET", "/asset/department/options", manager)["data"]
    lab_a = labs[0]
    lab_b = next(lab for lab in labs if lab["labId"] != lab_a["labId"])
    stamp = time.strftime("%H%M%S")

    def create_device(code, lab, location="PH2_工位"):
        api(
            "POST",
            "/asset/device",
            manager,
            {
                "assetCode": code,
                "deviceName": code,
                "categoryId": categories[0]["categoryId"],
                "labId": lab["labId"],
                "departmentId": departments[0]["deptId"],
                "location": location,
                "deviceStatus": "IN_STOCK",
                "purchasePrice": 1000,
                "purchaseDate": "2026-11-01",
            },
        )
        rows = api("GET", "/asset/device/list?pageSize=20&assetCode=" + code, manager)["rows"]
        return rows[0]["deviceId"] if rows else None

    def find_transfer(device_id):
        rows = api("GET", "/asset/transfers?pageSize=20", manager)["rows"]
        return next((row for row in rows if row["deviceId"] == device_id), None)

    # 预约 / 完成预约 / 待审批调拨（用例 53–57，用例 56 的档案来自 d1）
    device_res = create_device(f"PH2_RES_{stamp}", lab_a)
    device_tr = create_device(f"PH2_TR_{stamp}", lab_a)
    reservation_pending = api(
        "POST",
        "/asset/reservations",
        member,
        {
            "deviceId": device_res,
            "purpose": f"PH2_PENDING_{stamp}",
            "startTime": "2027-03-01 09:00:00",
            "endTime": "2027-03-01 11:00:00",
        },
    )
    reservation_done = api(
        "POST",
        "/asset/reservations",
        member,
        {
            "deviceId": device_res,
            "purpose": f"PH2_DONE_{stamp}",
            "startTime": "2027-03-05 09:00:00",
            "endTime": "2027-03-05 11:00:00",
        },
    )
    pending = [
        row
        for row in api("GET", "/asset/reservations?pending=true&pageSize=20", manager)["rows"]
        if row["deviceId"] == device_res
    ]
    if pending:
        api("POST", f"/asset/reservations/{pending[0]['reservationId']}/approve", admin, {"reviewRemark": "fixture"})
        api("POST", f"/asset/reservations/{pending[0]['reservationId']}/complete", admin)
    transfer_pending = api(
        "POST",
        "/asset/transfers",
        manager,
        {"deviceId": device_tr, "toLabId": lab_b["labId"], "toLocation": "PH2_目标位", "reason": f"PH2_TRANSFER_{stamp}"},
    )
    pending_transfer = find_transfer(device_tr)
    if pending_transfer:
        api("POST", f"/asset/transfers/{pending_transfer['transferId']}/approve", admin, {"reviewRemark": "fixture"})

    # 调拨历史（用例 58）：独立设备，走完 申请 → 批准 → 执行，历史页才有完成记录
    device_his = create_device("PH2_HIS_FIX", lab_a, location="PH2_原位置")
    api(
        "POST",
        "/asset/transfers",
        manager,
        {"deviceId": device_his, "toLabId": lab_b["labId"], "toLocation": "PH2_目标位置", "reason": "PH2_HIS_TRANSFER"},
    )
    history_transfer = find_transfer(device_his)
    if history_transfer:
        api("POST", f"/asset/transfers/{history_transfer['transferId']}/approve", admin, {"reviewRemark": "fixture"})
        api("POST", f"/asset/transfers/{history_transfer['transferId']}/complete", manager)

    # 技术档案（用例 56）
    document = api(
        "POST",
        f"/asset/devices/{device_res}/documents",
        manager,
        {"documentType": "MANUAL", "documentName": f"PH2_DOC_{stamp}", "description": "fixture"},
    )
    doc_device = create_device("PH2_DOC", lab_a)

    # 报废 / 保养 / 校准（用例 59–61）
    device_scrap = create_device("PH2_SCRAP_FIX", lab_a)
    api("POST", "/asset/scrap", manager, {"deviceId": device_scrap, "reason": "PH2_平台报废验收"})
    # 用例 83：manager 提交的报废单，由 admin 在页面审批 + 执行（后端禁止申请人自审）
    case83_device = create_device("PH2_SCRAP_CASE83", lab_a)
    api("POST", "/asset/scrap", manager,
        {"deviceId": case83_device, "reason": "PH2_报废闭环：设备老化，维修成本超过重置价值"})
    # 用例 84：留给 manager 在页面上自己发起报废申请
    create_device("PH2_SCRAP_APPLY", lab_a)
    device_plan = create_device("PH2_PLAN_FIX", lab_a)
    api(
        "POST",
        "/asset/maintenance-plans",
        manager,
        {
            "deviceId": device_plan,
            "planName": "PH2_平台保养计划",
            "cycleDays": 90,
            "nextDueDate": (datetime.now() - timedelta(days=1)).strftime("%Y-%m-%d"),
            "assigneeUserId": 6,
        },
    )
    device_cal = create_device("PH2_CAL_FIX", lab_a)
    api(
        "POST",
        "/asset/calibrations",
        manager,
        {
            "deviceId": device_cal,
            "calibrationType": "INTERNAL",
            "organization": "PH2_内部",
            "cycleDays": 365,
            "nextDueDate": (datetime.now() - timedelta(days=1)).strftime("%Y-%m-%d"),
        },
    )

    # 安全检查与隐患（用例 62）
    device_safe = create_device("PH2_SAFE_FIX", lab_a)
    items = api("GET", "/asset/safety/items", manager)["data"]
    api(
        "POST",
        "/asset/safety/checks",
        technician,
        {
            "deviceId": device_safe,
            "items": [{"itemId": item["itemId"], "itemName": item["itemName"], "passed": True} for item in items],
        },
    )
    device_issue = create_device("PH2_SAFE_ISSUE", lab_a)
    api(
        "POST",
        "/asset/safety/checks",
        technician,
        {
            "deviceId": device_issue,
            "items": [
                {"itemId": item["itemId"], "itemName": item["itemName"], "passed": item["itemCode"] != "FIRE"}
                for item in items
            ],
        },
    )

    # 盘点（用例 63）与盘点差异（用例 65/66/70/71）
    api("POST", "/asset/inventory/tasks", manager, {"labId": lab_a["labId"], "taskName": "PH2_盘点任务"})
    tasks = api("GET", "/asset/inventory/tasks?pageSize=20", manager)["rows"]
    task_id = next(row for row in tasks if row["taskName"] == "PH2_盘点任务")["taskId"]
    detail = api("GET", f"/asset/inventory/tasks/{task_id}", manager)["data"]
    for item in detail["items"]:
        api("POST", f"/asset/inventory/tasks/{task_id}/items/{item['itemId']}", technician, {"actualStatus": "FOUND"})

    create_device("PH2_DISC_FIX", lab_a)
    api("POST", "/asset/inventory/tasks", manager, {"labId": lab_a["labId"], "taskName": "PH2_差异用例"})
    tasks = api("GET", "/asset/inventory/tasks?pageSize=20", manager)["rows"]
    task_id = next(row for row in tasks if row["taskName"] == "PH2_差异用例")["taskId"]
    detail = api("GET", f"/asset/inventory/tasks/{task_id}", manager)["data"]
    for item in detail["items"]:
        missing = item.get("assetCode") == "PH2_DISC_FIX"
        api(
            "POST",
            f"/asset/inventory/tasks/{task_id}/items/{item['itemId']}",
            technician,
            {"actualStatus": "MISSING" if missing else "FOUND", "remark": "PH2_用例现场缺失" if missing else ""},
        )
    api("POST", f"/asset/inventory/tasks/{task_id}/complete", manager)

    # 70/71 走「申请 → 驳回」分支，需要一条独立的 OPEN 差异，不能和 65/66 复用同一条
    create_device("PH2_DISC_REJ", lab_a)
    api("POST", "/asset/inventory/tasks", manager, {"labId": lab_a["labId"], "taskName": "PH2_差异驳回用例"})
    tasks = api("GET", "/asset/inventory/tasks?pageSize=20", manager)["rows"]
    task_id = next(row for row in tasks if row["taskName"] == "PH2_差异驳回用例")["taskId"]
    detail = api("GET", f"/asset/inventory/tasks/{task_id}", manager)["data"]
    for item in detail["items"]:
        missing = item.get("assetCode") == "PH2_DISC_REJ"
        api(
            "POST",
            f"/asset/inventory/tasks/{task_id}/items/{item['itemId']}",
            technician,
            {"actualStatus": "MISSING" if missing else "FOUND", "remark": "PH2_驳回用例缺失" if missing else ""},
        )
    api("POST", f"/asset/inventory/tasks/{task_id}/complete", manager)

    # 附件真实上传（用例 56 的下载前置）
    api_upload(
        f"/asset/devices/{doc_device}/documents/upload",
        manager,
        {"file": ("PH2_附件_合同.pdf", PDF_BYTES, "application/pdf")},
        {"documentType": "MANUAL", "documentName": "PH2_附件_合同.pdf", "description": "fixture upload"},
    )

    # 借用续借与催还（用例 72）：直接用 SQL 造借出中单据，避免依赖完整借还流程
    conn = db()
    cur = conn.cursor()
    cur.execute("select category_id from asset_category order by category_id limit 1")
    category_id = cur.fetchone()[0]
    cur.execute("select dept_id from sys_dept order by dept_id limit 1")
    dept_id = cur.fetchone()[0]

    def sql_device(code):
        cur.execute(
            "insert into asset_device(asset_code,device_name,category_id,lab_id,department_id,location,"
            "device_status,purchase_price,purchase_date,create_by,create_time,del_flag) "
            "values(%s,%s,%s,%s,%s,'PH2_续借工位','IN_USE',1000,'2026-11-01','fixture',sysdate(),'0')",
            (code, code, category_id, lab_a["labId"], dept_id),
        )
        return cur.lastrowid

    def sql_loan(device_id, offset_days, code):
        cur.execute(
            "insert into asset_loan(loan_code,device_id,borrower_user_id,borrower_department_id,purpose,"
            "borrow_time,expected_return_time,loan_status,create_by,create_time,del_flag) "
            "values(%s,%s,4,%s,'PH2_续借催还验收',date_sub(sysdate(),interval 2 day),"
            "date_add(sysdate(),interval %s day),'BORROWED','fixture',sysdate(),'0')",
            (code, device_id, dept_id, offset_days),
        )
        return cur.lastrowid

    renew_device = sql_device("PH2_RENEW_CASE")
    overdue_device = sql_device("PH2_RENEW_OVD")
    renew_loan = sql_loan(renew_device, 6, f"PH2L_CASE_{stamp}")
    overdue_loan = sql_loan(overdue_device, -1, f"PH2L_OVD_{stamp}")

    # ---------- PH3：早期用例（39–43、52）自己的业务对象 ----------
    # 这些用例原先是照着 PH1 的静态数据写的，元素与状态文案都过期了；这里给它们一套独立夹具，
    # 按 testing-conventions 第 3 条「每条用例持有自己的业务对象」，互相不抢数据。
    def sql_device3(code, status="IN_USE"):
        cur.execute(
            "insert into asset_device(asset_code,device_name,category_id,lab_id,department_id,location,"
            "device_status,purchase_price,purchase_date,create_by,create_time,del_flag) "
            "values(%s,%s,%s,%s,%s,'PH3_工位',%s,2000,'2026-11-01','fixture',sysdate(),'0')",
            (code, code, category_id, lab_a["labId"], dept_id, status),
        )
        return cur.lastrowid

    def sql_loan3(device_id, code, status):
        cur.execute(
            "insert into asset_loan(loan_code,device_id,borrower_user_id,borrower_department_id,purpose,"
            "borrow_time,expected_return_time,loan_status,approver_user_id,approve_time,approve_remark,"
            "create_by,create_time,del_flag) "
            "values(%s,%s,4,%s,'PH3_早期用例夹具',date_sub(sysdate(),interval 2 day),"
            "date_add(sysdate(),interval 7 day),%s,3,sysdate(),'同意借出','fixture',sysdate(),'0')",
            (code, device_id, dept_id, status),
        )
        return cur.lastrowid

    def sql_order3(device_id, code):
        cur.execute(
            "insert into asset_maintenance_order(order_code,device_id,reporter_user_id,fault_level,"
            "fault_description,assigned_user_id,maintenance_status,reported_time,create_by,create_time,del_flag) "
            "values(%s,%s,4,'MEDIUM','PH3_早期用例夹具：开机自检报错',6,'PENDING',sysdate(),'fixture',sysdate(),'0')",
            (code, device_id),
        )
        return cur.lastrowid

    ph3 = {
        "lend_device": sql_device3("PH3_DEV_LEND"),
        "ret_device": sql_device3("PH3_DEV_RET"),
        "exc_device": sql_device3("PH3_DEV_EXC"),
        "mo_read_device": sql_device3("PH3_DEV_MO_READ"),
        "mo_flow_device": sql_device3("PH3_DEV_MO_FLOW"),
    }
    ph3["lend_loan"] = sql_loan3(ph3["lend_device"], "PH3L_LEND", "APPROVED")
    ph3["ret_loan"] = sql_loan3(ph3["ret_device"], "PH3L_RET", "BORROWED")
    ph3["exc_loan"] = sql_loan3(ph3["exc_device"], "PH3L_EXC", "BORROWED")
    ph3["read_order"] = sql_order3(ph3["mo_read_device"], "PH3_MO_READ")
    ph3["flow_order"] = sql_order3(ph3["mo_flow_device"], "PH3_MO_FLOW")
    # 到货单：device_id 为空，只有编目信息
    cur.execute(
        "insert into asset_device_acceptance(device_id,acceptance_code,acceptance_status,arrival_date,"
        "create_by,create_time,remark,del_flag,asset_code,device_name,category_id,lab_id,location,"
        "purchase_price,model,serial_no,manufacturer) "
        "values(null,'PH3_ACC_001','PENDING',date_sub(curdate(),interval 3 day),'fixture',sysdate(),"
        "'到货验收登记','0','PH3_ARRIVAL_001','PH3 便携式频谱分析仪',%s,%s,'PH3_待验收区',36000,'FSW-26',"
        "'SNPH3ARR001','R&S')",
        (category_id, lab_a["labId"]),
    )
    conn.close()

    print(
        json.dumps(
            {
                "removed_previous": removed,
                "d1": device_res,
                "d2": device_tr,
                "reservation_pending": reservation_pending.get("code"),
                "reservation_done": reservation_done.get("code"),
                "transfer": transfer_pending.get("code") if isinstance(transfer_pending, dict) else None,
                "document": document.get("code"),
                "doc_device": doc_device,
                "history_device": device_his,
                "history_transfer": history_transfer["transferId"] if history_transfer else None,
                "renew_loan": renew_loan,
                "overdue_loan": overdue_loan,
                "ph3": ph3,
                "labs": [lab_a["labId"], lab_b["labId"]],
                "ts": stamp,
            },
            ensure_ascii=False,
        )
    )


if __name__ == "__main__":
    main()
