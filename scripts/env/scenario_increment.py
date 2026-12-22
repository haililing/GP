# -*- coding: utf-8 -*-
"""场景快照的增量定义：为写链路用例造独立对象（PH2_ 前缀）。

运行时不再调用本脚本（夹具已由环境快照承担）；它只在构建场景快照时执行一次：
    python scripts/env/build_scenario.py --code scenario_loan_pending --env env_a
"""
import json
import sys
from pathlib import Path
from datetime import datetime, timedelta

import pymysql

DB = dict(host="127.0.0.1", port=3306, user="root", password=json.loads((Path(__file__).resolve().parents[2] / ".local" / "ruoyi-db-credentials.json").read_text(encoding="utf-8-sig"))["password"],
          database="ry_asset_verify_20261122", charset="utf8mb4", autocommit=False)
LAB_ID, DEPT_ID = 16, 111            # 化学基础实验室
KEEPER = "lab_manager16"
BORROWER = "teacher01"

DEVICES = [
    # asset_code, name, status, model, serial
    ("PH2_DEV_REPAIR", "测试设备-维修", "IN_USE", "PH2-M1", "PH2_SN_REPAIR"),
    ("PH2_DEV_LOAN", "测试设备-借用", "IN_USE", "PH2-M2", "PH2_SN_LOAN"),
]
LOAN_CODE = "PH2_LOAN_034"


def cleanup(cur):
    cur.execute("SELECT device_id FROM asset_device WHERE asset_code LIKE 'PH2\\_DEV\\_%'")
    ids = [r[0] for r in cur.fetchall()]
    if ids:
        marks = ",".join(["%s"] * len(ids))
        cur.execute(f"SELECT loan_id FROM asset_loan WHERE device_id IN ({marks})", ids)
        loan_ids = [r[0] for r in cur.fetchall()]
        if loan_ids:
            lm = ",".join(["%s"] * len(loan_ids))
            for table in ("asset_loan_handover", "asset_loan_return_inspection"):
                cur.execute(f"DELETE FROM {table} WHERE loan_id IN ({lm})", loan_ids)
        cur.execute(f"DELETE FROM asset_loan WHERE device_id IN ({marks})", ids)
        cur.execute(f"SELECT order_id FROM asset_maintenance_order WHERE device_id IN ({marks})", ids)
        order_ids = [r[0] for r in cur.fetchall()]
        if order_ids:
            om = ",".join(["%s"] * len(order_ids))
            cur.execute(f"DELETE FROM asset_maintenance_record WHERE order_id IN ({om})", order_ids)
        cur.execute(f"DELETE FROM asset_maintenance_execution WHERE device_id IN ({marks})", ids)
        cur.execute(f"DELETE FROM asset_maintenance_order WHERE device_id IN ({marks})", ids)
        for table in ("asset_device_scrap", "asset_device_transfer", "asset_device_reservation",
                      "asset_device_document", "asset_device_custody"):
            cur.execute(f"DELETE FROM {table} WHERE device_id IN ({marks})", ids)
    cur.execute("DELETE FROM asset_loan WHERE loan_code LIKE 'PH2\\_%'")
    cur.execute("DELETE FROM asset_maintenance_order WHERE order_code LIKE 'PH2\\_%'")
    cur.execute("DELETE FROM asset_device WHERE asset_code LIKE 'PH2\\_DEV\\_%'")


def main():
    if "--db" in sys.argv:
        DB["database"] = sys.argv[sys.argv.index("--db") + 1]
    conn = pymysql.connect(**DB)
    cur = conn.cursor()
    cleanup(cur)
    if "--clean" in sys.argv:
        conn.commit()
        print("cleaned")
        return
    cur.execute("SELECT user_id FROM sys_user WHERE user_name=%s", (KEEPER,))
    keeper = cur.fetchone()[0]
    cur.execute("SELECT user_id, dept_id FROM sys_user WHERE user_name=%s", (BORROWER,))
    borrower, borrower_dept = cur.fetchone()
    for code, name, status, model, serial in DEVICES:
        cur.execute(
            "INSERT INTO asset_device (asset_code,device_name,category_id,model,serial_no,lab_id,"
            "department_id,keeper_user_id,location,purchase_date,purchase_price,device_status,"
            "manufacturer,create_by,create_time) VALUES (%s,%s,1,%s,%s,%s,%s,%s,%s,'2025-03-01',1000.00,"
            "%s,'PH2 夹具','fixture-batch2',NOW())",
            (code, name, model, serial, LAB_ID, DEPT_ID, keeper, "基础实验楼G002 · 测试位", status))
    cur.execute(
        "INSERT INTO asset_loan (loan_code,device_id,borrower_user_id,borrower_department_id,purpose,"
        "borrow_time,expected_return_time,loan_status,max_renew_times,create_by,create_time) "
        "SELECT %s,device_id,%s,%s,'PH2 借用审批用例',%s,%s,'SUBMITTED',2,'fixture-batch2',NOW() "
        "FROM asset_device WHERE asset_code='PH2_DEV_LOAN'",
        (LOAN_CODE, borrower, borrower_dept, datetime.now(), datetime.now() + timedelta(days=7)))
    conn.commit()
    cur.execute("SELECT asset_code, device_id, device_status FROM asset_device WHERE asset_code LIKE 'PH2\\_%'")
    for row in cur.fetchall():
        print("device", row)
    cur.execute("SELECT loan_code, loan_id, loan_status FROM asset_loan WHERE loan_code=%s", (LOAN_CODE,))
    print("loan", cur.fetchone())
    conn.close()


if __name__ == "__main__":
    main()


