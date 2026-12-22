# -*- coding: utf-8 -*-
"""生成 033 真实感业务流水：借用 / 维修 / 报废 / 调拨 / 预约 / 校准 / 保养 / 安全检查 / 盘点。

前提：目标库已应用 031 + 032（800 台设备、16 个实验室、90 个账号）。
用法：
    python generate_realistic_flows.py --db ry_asset_verify_20261122_stage           # 只校验
    python generate_realistic_flows.py --db ry_asset_verify_20261122_stage --write    # 写 033 SQL
之后把 033 应用到同一个库，再跑 --verify 做一致性检查。
"""
import argparse
import json
import random
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

import pymysql

ROOT = Path(r"D:\RuoYi-Vue")
OUT = ROOT / "sql" / "domain"
RNG = random.Random(20261201)
NOW = datetime(2026, 11, 28, 18, 0, 0)
START = datetime(2024, 1, 1, 9, 0, 0)

DDL_ORDER = [
    "asset_loan", "asset_loan_handover", "asset_loan_return_inspection",
    "asset_maintenance_order", "asset_device_scrap", "asset_device_transfer",
    "asset_device_reservation", "asset_calibration_plan", "asset_calibration_record",
    "asset_maintenance_plan", "asset_safety_check", "asset_safety_issue",
    "asset_inventory_task", "asset_inventory_item", "asset_inventory_discrepancy",
]


def _db_credentials():
    """口令只从 .local/env.json 读，不落脚本（AQ-13）。"""
    config = json.loads((Path(__file__).resolve().parents[2] / ".local" / "env.json").read_text(encoding="utf-8"))
    mysql = config["mysql"]
    return mysql["host"], mysql["port"], mysql["root_user"], mysql["root_password"]


def connect(db):
    host, port, user, password = _db_credentials()
    return pymysql.connect(host=host, port=port, user=user, password=password,
                           database=db, charset="utf8mb4", autocommit=False)


def load(conn):
    cur = conn.cursor(pymysql.cursors.DictCursor)
    cur.execute("SELECT device_id, lab_id, department_id, keeper_user_id, device_status, category_id, location "
                "FROM asset_device ORDER BY device_id")
    devices = cur.fetchall()
    cur.execute("SELECT lab_id, manager_user_id FROM asset_lab ORDER BY lab_id")
    labs = {r["lab_id"]: r for r in cur.fetchall()}
    cur.execute("SELECT u.user_id, u.dept_id, r.role_key FROM sys_user u "
                "JOIN sys_user_role ur ON ur.user_id=u.user_id JOIN sys_role r ON r.role_id=ur.role_id")
    users = cur.fetchall()
    cur.close()
    return devices, labs, users


def pools(users):
    p = {"student": [], "teacher": [], "lab_user": [], "technician": [], "lab_manager": [], "asset_manager": []}
    for u in users:
        if u["role_key"] in p:
            p[u["role_key"]].append(u)
    return p


def rnd_dt(a, b):
    return a + timedelta(seconds=RNG.randint(0, int((b - a).total_seconds())))


def f(dt):
    return dt.strftime("%Y-%m-%d %H:%M:%S")


def d(dt):
    return dt.strftime("%Y-%m-%d")


def q(v):
    if v is None:
        return "NULL"
    if isinstance(v, (int, float)):
        return str(v)
    return "'" + str(v).replace("\\", "\\\\").replace("'", "''") + "'"


def build(devices, labs, p):
    out = {k: [] for k in DDL_ORDER}
    updates = []
    code_seq = {}

    def code(prefix, dt, width=3):
        key = (prefix, dt.strftime("%Y%m%d"))
        code_seq[key] = code_seq.get(key, 0) + 1
        return f"{prefix}{dt:%Y%m%d}{code_seq[key]:0{width}d}"

    on_loan = [x for x in devices if x["device_status"] == "ON_LOAN"]
    in_maint = [x for x in devices if x["device_status"] == "IN_MAINTENANCE"]
    scrapped = [x for x in devices if x["device_status"] == "SCRAPPED"]
    usable = [x for x in devices if x["device_status"] in ("IN_USE", "IN_STOCK")]

    # ---------- 借用 ----------
    borrowers = p["student"] + p["teacher"]
    for i, dev in enumerate(on_loan):
        borrower = RNG.choice(borrowers)
        borrow = rnd_dt(NOW - timedelta(days=45), NOW - timedelta(days=3))
        expected = borrow + timedelta(days=RNG.randint(14, 30))
        status = "RETURN_PENDING" if i % 6 == 0 else "BORROWED"
        # RETURN_PENDING 表示"人已经把设备还回来了，等管理员验收"：
        # 必须有归还时间，且必须有对应的待验收登记（否则单据永久卡死，见 034 迁移）。
        returned_at = None
        if status == "RETURN_PENDING":
            returned_at = min(borrow + timedelta(days=RNG.randint(5, 25)), NOW - timedelta(days=1))
        out["asset_loan"].append({
            "loan_code": code("JY", borrow), "device_id": dev["device_id"],
            "borrower_user_id": borrower["user_id"], "borrower_department_id": borrower["dept_id"],
            "purpose": RNG.choice(["实验课教学使用", "毕业设计数据采集", "科研项目测试", "课程设计验证"]),
            "borrow_time": f(borrow), "expected_return_time": f(expected),
            "actual_return_time": f(returned_at) if returned_at else None,
            "loan_status": status, "approver_user_id": labs[dev["lab_id"]]["manager_user_id"],
            "approve_time": f(borrow - timedelta(days=RNG.randint(1, 2))),
            "approve_remark": "同意借用，请注意按期归还", "renew_count": 0, "max_renew_times": 2,
        })
        # 领取交接：所有真正借出过的单据都应有交接记录（借用单与交接记录 1:1）
        out["asset_loan_handover"].append({
            "loan_code": out["asset_loan"][-1]["loan_code"],
            "recipient_user_id": borrower["user_id"],
            "handover_by": labs[dev["lab_id"]]["manager_user_id"],
            "handover_at": f(borrow),
            "handover_status": "HANDED_OVER",
            "accessory_check": "附件齐全",
        })
        if status == "RETURN_PENDING":
            out["asset_loan_return_inspection"].append({
                "loan_code": out["asset_loan"][-1]["loan_code"],
                "inspection_status": "PENDING",
                "returned_at": f(returned_at),
                "accessory_status": "附件齐全",
                "condition_note": "借用期间外观完好",
            })

    for _ in range(180):
        dev = RNG.choice(usable)
        borrower = RNG.choice(borrowers)
        borrow = rnd_dt(START, NOW - timedelta(days=20))
        expected = borrow + timedelta(days=RNG.randint(7, 30))
        actual = expected + timedelta(days=RNG.randint(-5, 12))
        if actual > NOW:
            actual = NOW - timedelta(days=RNG.randint(1, 5))
        out["asset_loan"].append({
            "loan_code": code("JY", borrow), "device_id": dev["device_id"],
            "borrower_user_id": borrower["user_id"], "borrower_department_id": borrower["dept_id"],
            "purpose": RNG.choice(["实验课教学使用", "科研项目测试", "毕业设计数据采集", "设备功能验证"]),
            "borrow_time": f(borrow), "expected_return_time": f(expected), "actual_return_time": f(actual),
            "loan_status": "RETURNED", "approver_user_id": labs[dev["lab_id"]]["manager_user_id"],
            "approve_time": f(borrow - timedelta(days=1)), "approve_remark": "同意",
            "return_remark": RNG.choice(["设备完好，附件齐全", "归还正常", "外观有轻微使用痕迹"]),
            "renew_count": RNG.choice([0, 0, 0, 1, 2]),
        })
        out["asset_loan_handover"].append({
            "loan_code": out["asset_loan"][-1]["loan_code"],
            "recipient_user_id": borrower["user_id"],
            "handover_by": labs[dev["lab_id"]]["manager_user_id"],
            "handover_at": f(borrow),
            "handover_status": "HANDED_OVER",
            "accessory_check": "附件齐全",
        })

    for _ in range(30):
        dev = RNG.choice(devices)
        borrow = rnd_dt(START, NOW - timedelta(days=40))
        out["asset_loan"].append({
            "loan_code": code("JY", borrow), "device_id": dev["device_id"],
            "borrower_user_id": RNG.choice(borrowers)["user_id"], "borrower_department_id": RNG.choice(borrowers)["dept_id"],
            "purpose": "临时借用", "borrow_time": f(borrow),
            "expected_return_time": f(borrow + timedelta(days=14)), "actual_return_time": None,
            "loan_status": "REJECTED", "approver_user_id": labs[dev["lab_id"]]["manager_user_id"],
            "approve_time": f(borrow + timedelta(hours=6)),
            "approve_remark": RNG.choice(["设备处于预约占用期", "借用理由不充分", "设备状态不满足外借条件"]),
        })

    for _ in range(30):
        dev = RNG.choice(devices)
        borrow = rnd_dt(START, NOW - timedelta(days=30))
        out["asset_loan"].append({
            "loan_code": code("JY", borrow), "device_id": dev["device_id"],
            "borrower_user_id": RNG.choice(borrowers)["user_id"], "borrower_department_id": RNG.choice(borrowers)["dept_id"],
            "purpose": "课程实验", "borrow_time": f(borrow),
            "expected_return_time": f(borrow + timedelta(days=10)), "actual_return_time": None,
            "loan_status": "CANCELLED", "approver_user_id": labs[dev["lab_id"]]["manager_user_id"],
            "approve_time": f(borrow + timedelta(hours=3)), "approve_remark": "申请人已撤销",
        })

    # ---------- 维修 ----------
    techs = p["technician"] or p["lab_manager"]
    for i, dev in enumerate(in_maint):
        reported = rnd_dt(NOW - timedelta(days=20), NOW - timedelta(days=1))
        status = "ACCEPTANCE" if i % 4 == 0 else "PROCESSING"
        out["asset_maintenance_order"].append({
            "order_code": code("WX", reported), "device_id": dev["device_id"],
            "reporter_user_id": RNG.choice(p["teacher"] + p["lab_user"])["user_id"],
            "fault_level": RNG.choice(["HIGH", "MEDIUM", "LOW"]),
            "fault_description": RNG.choice(["开机无显示，电源指示灯不亮", "测量结果漂移超出允许范围",
                                             "机械传动异响，疑似轴承磨损", "通讯接口无法识别上位机"]),
            "assigned_user_id": RNG.choice(techs)["user_id"], "maintenance_status": status,
            "reported_time": f(reported), "started_time": f(reported + timedelta(hours=RNG.randint(2, 20))),
        })

    for _ in range(90):
        dev = RNG.choice(usable)
        reported = rnd_dt(START, NOW - timedelta(days=10))
        started = reported + timedelta(hours=RNG.randint(2, 30))
        completed = started + timedelta(days=RNG.randint(1, 6))
        out["asset_maintenance_order"].append({
            "order_code": code("WX", reported), "device_id": dev["device_id"],
            "reporter_user_id": RNG.choice(p["teacher"] + p["lab_user"])["user_id"],
            "fault_level": RNG.choice(["HIGH", "MEDIUM", "LOW"]),
            "fault_description": RNG.choice(["电源模块故障，更换后恢复正常", "传感器老化，重新标定后通过",
                                             "软件通讯异常，重装驱动解决", "机械部件松动，紧固并校准"]),
            "assigned_user_id": RNG.choice(techs)["user_id"], "maintenance_status": "COMPLETED",
            "reported_time": f(reported), "started_time": f(started), "completed_time": f(completed),
            "handling_result": RNG.choice(["更换电源模块，测试正常", "完成标定，误差在允许范围内",
                                           "重新安装驱动并验证通讯", "紧固机械部件并复测"]),
            "maintenance_cost": round(RNG.uniform(200, 8000), 2),
            "acceptance_remark": RNG.choice(["验收合格", "功能恢复，同意验收"]),
        })

    for _ in range(10):
        dev = RNG.choice(devices)
        reported = rnd_dt(START, NOW - timedelta(days=20))
        out["asset_maintenance_order"].append({
            "order_code": code("WX", reported), "device_id": dev["device_id"],
            "reporter_user_id": RNG.choice(p["teacher"])["user_id"], "fault_level": "LOW",
            "fault_description": "误报，设备实际正常", "assigned_user_id": RNG.choice(techs)["user_id"],
            "maintenance_status": "CANCELLED", "reported_time": f(reported),
        })

    # ---------- 报废 ----------
    for dev in scrapped:
        applied = rnd_dt(START + timedelta(days=120), NOW - timedelta(days=15))
        out["asset_device_scrap"].append({
            "scrap_code": code("BF", applied), "device_id": dev["device_id"],
            "applicant_user_id": labs[dev["lab_id"]]["manager_user_id"],
            "reason": RNG.choice(["使用年限届满，性能不满足教学要求", "主要部件损坏，维修成本高于残值",
                                  "技术淘汰，无配件供应"]),
            "scrap_status": "COMPLETED",
            "reviewer_user_id": p["asset_manager"][0]["user_id"],
            "reviewed_at": f(applied + timedelta(days=RNG.randint(3, 10))),
            "review_remark": "同意报废，按规定办理资产核销",
            "completed_at": f(applied + timedelta(days=RNG.randint(11, 20))),
        })

    # ---------- 调拨 ----------
    lab_ids = sorted(labs)
    lab_dept = {x["lab_id"]: x["department_id"] for x in devices}
    for dev in RNG.sample(usable, 25):
        targets = [x for x in lab_ids if x != dev["lab_id"]]
        to_lab = RNG.choice(targets)
        applied = rnd_dt(START + timedelta(days=60), NOW - timedelta(days=5))
        out["asset_device_transfer"].append({
            "transfer_code": code("DB", applied), "device_id": dev["device_id"],
            "from_lab_id": dev["lab_id"], "to_lab_id": to_lab,
            "from_location": dev["location"], "to_location": f"实验台{RNG.randint(1, 8)}",
            "from_keeper_user_id": dev["keeper_user_id"],
            "to_keeper_user_id": labs[to_lab]["manager_user_id"],
            "applicant_user_id": labs[dev["lab_id"]]["manager_user_id"],
            "reviewer_user_id": p["asset_manager"][0]["user_id"],
            "reviewed_at": f(applied + timedelta(days=RNG.randint(1, 4))),
            "transfer_status": "COMPLETED",
            "reason": RNG.choice(["教学任务调整，设备随课程转移", "实验室改造，设备腾挪",
                                  "学科平台整合，集中管理"]),
            "review_remark": "同意调拨", "completed_at": f(applied + timedelta(days=RNG.randint(5, 9))),
        })
        updates.append((to_lab, lab_dept[to_lab], dev["device_id"], labs[to_lab]["manager_user_id"]))

    # ---------- 预约 ----------
    for _ in range(120):
        dev = RNG.choice(usable)
        applicant = RNG.choice(borrowers)
        start = rnd_dt(START, NOW - timedelta(days=1))
        end = start + timedelta(hours=RNG.randint(2, 6))
        out["asset_device_reservation"].append({
            "reservation_code": code("YY", start), "device_id": dev["device_id"],
            "applicant_user_id": applicant["user_id"], "applicant_department_id": applicant["dept_id"],
            "purpose": RNG.choice(["实验课分组使用", "毕业设计测试", "科研数据采集"]),
            "start_time": f(start), "end_time": f(end), "reservation_status": "COMPLETED",
            "reviewer_user_id": labs[dev["lab_id"]]["manager_user_id"],
            "reviewed_at": f(start - timedelta(days=1)), "review_remark": "同意",
            "actual_start_time": f(start), "actual_end_time": f(end), "completed_at": f(end),
        })
    for _ in range(30):
        dev = RNG.choice(usable)
        applicant = RNG.choice(borrowers)
        start = rnd_dt(NOW + timedelta(days=1), NOW + timedelta(days=30))
        out["asset_device_reservation"].append({
            "reservation_code": code("YY", start), "device_id": dev["device_id"],
            "applicant_user_id": applicant["user_id"], "applicant_department_id": applicant["dept_id"],
            "purpose": "预约实验时段", "start_time": f(start), "end_time": f(start + timedelta(hours=3)),
            "reservation_status": "APPROVED", "reviewer_user_id": labs[dev["lab_id"]]["manager_user_id"],
            "reviewed_at": f(start - timedelta(days=1)), "review_remark": "同意",
        })
    for _ in range(30):
        dev = RNG.choice(usable)
        applicant = RNG.choice(borrowers)
        start = rnd_dt(START, NOW - timedelta(days=2))
        out["asset_device_reservation"].append({
            "reservation_code": code("YY", start), "device_id": dev["device_id"],
            "applicant_user_id": applicant["user_id"], "applicant_department_id": applicant["dept_id"],
            "purpose": "课程实验", "start_time": f(start), "end_time": f(start + timedelta(hours=2)),
            "reservation_status": "CANCELLED", "reviewer_user_id": labs[dev["lab_id"]]["manager_user_id"],
            "reviewed_at": f(start - timedelta(days=1)),
        })
    for _ in range(20):
        dev = RNG.choice(usable)
        applicant = RNG.choice(borrowers)
        start = rnd_dt(START, NOW - timedelta(days=2))
        out["asset_device_reservation"].append({
            "reservation_code": code("YY", start), "device_id": dev["device_id"],
            "applicant_user_id": applicant["user_id"], "applicant_department_id": applicant["dept_id"],
            "purpose": "临时使用", "start_time": f(start), "end_time": f(start + timedelta(hours=2)),
            "reservation_status": "REJECTED", "reviewer_user_id": labs[dev["lab_id"]]["manager_user_id"],
            "reviewed_at": f(start - timedelta(days=1)), "review_remark": "与教学安排冲突",
        })

    # ---------- 校准 ----------
    instruments = [x for x in devices if x["category_id"] in (1, 4, 5, 6, 3)]
    for i, dev in enumerate(instruments[:40], start=1):
        last = rnd_dt(START, NOW - timedelta(days=30))
        cycle = 365
        nxt = last + timedelta(days=cycle)
        if i < 8:  # 让 8 条在 2026-12 到期，喂到期提醒
            last = datetime(2025, 12, RNG.randint(1, 20), 10, 0, 0)
            nxt = last + timedelta(days=cycle)
        out["asset_calibration_plan"].append({
            "plan_id": i, "plan_code": code("XD", last), "device_id": dev["device_id"],
            "calibration_type": RNG.choice(["周期检定", "首次检定", "修后检定"]),
            "organization": RNG.choice(["省计量科学研究院", "市计量测试所", "中国计量院"]),
            "cycle_days": cycle, "last_calibrated_at": d(last), "next_due_date": d(nxt),
            "plan_status": "ENABLED",
        })
    for i, plan in enumerate(out["asset_calibration_plan"][:30]):
        out["asset_calibration_record"].append({
            "plan_id": plan["plan_id"], "device_id": plan["device_id"], "calibrated_at": plan["last_calibrated_at"],
            "result": "FAIL" if i in (7, 19) else "PASS",
            "certificate_no": f"JD{plan['last_calibrated_at'][:4]}{RNG.randint(1000, 9999)}",
            "cost": round(RNG.uniform(500, 3000), 2),
            "executor_user_id": RNG.choice(p["technician"])["user_id"],
        })

    # ---------- 保养计划 ----------
    for _ in range(60):
        dev = RNG.choice(devices)
        last = rnd_dt(START, NOW - timedelta(days=10))
        cycle = RNG.choice([180, 365])
        out["asset_maintenance_plan"].append({
            "plan_code": code("BY", last), "device_id": dev["device_id"],
            "plan_name": RNG.choice(["季度保养", "年度保养", "学期巡检"]),
            "cycle_days": cycle, "last_executed_at": d(last), "next_due_date": d(last + timedelta(days=cycle)),
            "assignee_user_id": RNG.choice(techs)["user_id"], "plan_status": "ENABLED",
        })

    # ---------- 安全检查 ----------
    items = [
        "用电线路与插头无破损、无过热", "设备接地良好，接地标识清晰", "防护罩、急停按钮齐全有效",
        "安全警示标识完整、可辨识", "周边消防通道畅通、灭火器在有效期", "设备及周边整洁，无渗漏与积尘",
    ]
    for ci in range(1, 81):
        dev = RNG.choice(devices)
        when = rnd_dt(START, NOW - timedelta(days=1))
        issue = RNG.random() < 0.18
        payload = []
        for idx, name in enumerate(items, start=1):
            failed = issue and idx == RNG.randint(1, 6)
            payload.append({"itemId": idx, "itemName": name, "passed": not failed,
                            "remark": "存在隐患" if failed else ""})
        out["asset_safety_check"].append({
            "check_id": ci, "check_code": code("AQ", when), "device_id": dev["device_id"], "check_date": d(when),
            "checker_user_id": RNG.choice(p["technician"] + p["lab_manager"])["user_id"],
            "result": "ISSUE" if issue else "PASS",
            "items_json": json.dumps(payload, ensure_ascii=False),
            "remark": "发现隐患，已登记整改" if issue else "",
        })
    issue_checks = [c for c in out["asset_safety_check"] if c["result"] == "ISSUE"]
    for i in range(25):
        base = issue_checks[i % len(issue_checks)] if issue_checks else out["asset_safety_check"][0]
        opened = datetime.strptime(base["check_date"], "%Y-%m-%d") + timedelta(hours=2)
        closed = i < 5
        out["asset_safety_issue"].append({
            "check_id": base["check_id"], "device_id": base["device_id"],
            "description": RNG.choice(["电源线外皮脆化，插头有烧蚀痕迹", "消防通道被周转箱占用",
                                       "接地线松脱", "防护罩缺失", "灭火器超期未检"]),
            "severity": RNG.choice(["HIGH", "MEDIUM", "LOW"]), "status": "CLOSED" if closed else "OPEN",
            "owner_user_id": RNG.choice(p["technician"])["user_id"],
            "due_date": d(opened + timedelta(days=RNG.randint(7, 20))),
            "closed_at": f(opened + timedelta(days=RNG.randint(1, 6))) if closed else None,
            "close_remark": "已完成整改并复查" if closed else None,
        })

    # ---------- 盘点 ----------
    plans = [(1, date(2025, 6, 15)), (4, date(2026, 3, 20)), (10, date(2026, 10, 12))]
    item_no = 0
    for ti, (lab, when) in enumerate(plans, start=1):
        out["asset_inventory_task"].append({
            "task_id": ti,
            "task_code": f"PD{when:%Y%m%d}", "task_name": f"{when.year} 年度资产盘点（第 {lab} 实验室）",
            "lab_id": lab, "task_status": "COMPLETED", "planned_date": d(datetime.combine(when, datetime.min.time())),
            "started_at": f(datetime.combine(when, datetime.min.time()) + timedelta(hours=9)),
            "completed_at": f(datetime.combine(when, datetime.min.time()) + timedelta(hours=17)),
        })
        lab_devices = [x for x in devices if x["lab_id"] == lab]
        for j, dev in enumerate(lab_devices):
            item_no += 1
            status = "FOUND" if j % 17 else ("MISSING" if j % 34 else "DAMAGED")
            out["asset_inventory_item"].append({
                "item_id": item_no, "task_id": ti, "device_id": dev["device_id"],
                "expected_lab_id": lab, "actual_status": status,
                "checked_at": f(datetime.combine(when, datetime.min.time()) + timedelta(hours=10)),
                "checker_user_id": labs[lab]["manager_user_id"],
            })
    disc_no = 0
    bad_items = [x for x in out["asset_inventory_item"] if x["actual_status"] != "FOUND"]
    for it in bad_items[:12]:
        disc_no += 1
        out["asset_inventory_discrepancy"].append({
            "task_id": it["task_id"], "item_id": it["item_id"], "device_id": it["device_id"],
            "discrepancy_type": "MISSING" if it["actual_status"] == "MISSING" else "DAMAGED",
            "status": "OPEN", "proposed_resolution": "核实设备下落并补充台账" if it["actual_status"] == "MISSING" else "安排维修后复检",
            "proposed_by": labs[it["expected_lab_id"]]["manager_user_id"],
            "proposed_at": f(datetime.strptime(it["checked_at"], "%Y-%m-%d %H:%M:%S")),
        })
    # 补齐借用单的默认列（max_renew_times 无默认值，显式 NULL 会触发约束）
    for ln in out["asset_loan"]:
        ln.setdefault("max_renew_times", 2)
        ln.setdefault("renew_count", 0)

    return out, updates


def to_sql(out, updates):
    s = ["-- 033 真实感业务流水：借用 / 维修 / 报废 / 调拨 / 预约 / 校准 / 保养 / 安全检查 / 盘点",
         "-- 前提：已应用 031（主数据）与 032（800 台设备）。",
         "-- 回滚：033_realistic_flows_rollback.sql",
         "-- 说明：状态与设备台账严格联动（借出设备有在途借用单、维修中设备有处理中工单、报废设备有已完成报废单）。",
         "SET NAMES utf8mb4;", ""]

    def rows(table, items, cols, audit=True):
        if not items:
            return
        use = list(cols) + (["create_by", "create_time"] if audit else [])
        s.append(f"-- {table} ({len(items)} 行)")
        for it in items:
            if audit:
                it.setdefault("create_by", "seed-033")
                it.setdefault("create_time", f(NOW))
            vals = [q(it.get(c)) for c in use]
            s.append(f"INSERT INTO `{table}` ({','.join('`'+c+'`' for c in use)}) VALUES ({','.join(vals)});")
        s.append("")

    rows("asset_loan", out["asset_loan"], [
        "loan_code", "device_id", "borrower_user_id", "borrower_department_id", "purpose",
        "borrow_time", "expected_return_time", "actual_return_time", "loan_status",
        "approver_user_id", "approve_time", "approve_remark", "return_remark", "renew_count", "max_renew_times"])

    def child_rows(table, items, cols):
        """子表按 loan_code 关联主表：借用单主键由 AUTO_INCREMENT 生成，生成器拿不到 id。"""
        if not items:
            return
        s.append(f"-- {table} ({len(items)} 行，按 loan_code 关联 asset_loan)")
        for it in items:
            vals = ",".join(q(it.get(c)) for c in cols)
            s.append(
                f"INSERT INTO `{table}` ({','.join('`' + c + '`' for c in cols)},`create_by`,`create_time`) "
                f"SELECT loan_id,{vals},'seed-033',{q(f(NOW))} FROM `asset_loan` "
                f"WHERE loan_code={q(it['loan_code'])};"
            )
        s.append("")

    child_rows("asset_loan_handover", out["asset_loan_handover"],
               ["handover_status", "handover_at", "handover_by", "recipient_user_id", "accessory_check"])
    child_rows("asset_loan_return_inspection", out["asset_loan_return_inspection"],
               ["inspection_status", "returned_at", "accessory_status", "condition_note"])
    rows("asset_maintenance_order", out["asset_maintenance_order"], [
        "order_code", "device_id", "reporter_user_id", "fault_level", "fault_description",
        "assigned_user_id", "maintenance_status", "reported_time", "started_time", "completed_time",
        "handling_result", "maintenance_cost", "acceptance_remark"])
    rows("asset_device_scrap", out["asset_device_scrap"], [
        "scrap_code", "device_id", "applicant_user_id", "reason", "scrap_status",
        "reviewer_user_id", "reviewed_at", "review_remark", "completed_at"])
    rows("asset_device_transfer", out["asset_device_transfer"], [
        "transfer_code", "device_id", "from_lab_id", "to_lab_id", "from_location", "to_location",
        "from_keeper_user_id", "to_keeper_user_id", "applicant_user_id", "reviewer_user_id",
        "reviewed_at", "transfer_status", "reason", "review_remark", "completed_at"])
    rows("asset_device_reservation", out["asset_device_reservation"], [
        "reservation_code", "device_id", "applicant_user_id", "applicant_department_id", "purpose",
        "start_time", "end_time", "reservation_status", "reviewer_user_id", "reviewed_at",
        "review_remark", "actual_start_time", "actual_end_time", "completed_at"])
    rows("asset_calibration_plan", out["asset_calibration_plan"], [
        "plan_id", "plan_code", "device_id", "calibration_type", "organization", "cycle_days",
        "last_calibrated_at", "next_due_date", "plan_status"])
    rows("asset_calibration_record", out["asset_calibration_record"], [
        "plan_id", "device_id", "calibrated_at", "result", "certificate_no", "cost", "executor_user_id"])
    rows("asset_maintenance_plan", out["asset_maintenance_plan"], [
        "plan_code", "device_id", "plan_name", "cycle_days", "last_executed_at", "next_due_date",
        "assignee_user_id", "plan_status"])
    rows("asset_safety_check", out["asset_safety_check"], [
        "check_id", "check_code", "device_id", "check_date", "checker_user_id", "result", "items_json", "remark"])
    rows("asset_safety_issue", out["asset_safety_issue"], [
        "check_id", "device_id", "description", "severity", "status", "owner_user_id",
        "due_date", "closed_at", "close_remark"])
    rows("asset_inventory_task", out["asset_inventory_task"], [
        "task_id", "task_code", "task_name", "lab_id", "task_status", "planned_date", "started_at", "completed_at"])
    rows("asset_inventory_item", out["asset_inventory_item"], [
        "item_id", "task_id", "device_id", "expected_lab_id", "actual_status", "checked_at", "checker_user_id"], audit=False)
    rows("asset_inventory_discrepancy", out["asset_inventory_discrepancy"], [
        "task_id", "item_id", "device_id", "discrepancy_type", "status", "proposed_resolution",
        "proposed_by", "proposed_at"])

    if updates:
        s.append(f"-- 调拨完成：{len(updates)} 台设备改归属")
        for to_lab, to_dept, device_id, keeper in updates:
            s.append(f"UPDATE `asset_device` SET lab_id={to_lab}, department_id={to_dept}, "
                     f"keeper_user_id={keeper} WHERE device_id={device_id};")
        s.append("")
    return "\n".join(s) + "\n"


def validate(conn):
    cur = conn.cursor()
    checks = []

    def sc(sql):
        cur.execute(sql)
        return cur.fetchone()[0]

    checks.append(("设备 800", sc("SELECT COUNT(*) FROM asset_device") == 800))
    checks.append(("在途借用 == 借出设备", sc(
        "SELECT COUNT(*) FROM asset_loan WHERE loan_status IN ('BORROWED','RETURN_PENDING')") == sc(
        "SELECT COUNT(*) FROM asset_device WHERE device_status='ON_LOAN'")))
    checks.append(("借出设备都有在途单", sc(
        "SELECT COUNT(*) FROM asset_device d WHERE d.device_status='ON_LOAN' AND NOT EXISTS "
        "(SELECT 1 FROM asset_loan l WHERE l.device_id=d.device_id AND l.loan_status IN ('BORROWED','RETURN_PENDING'))") == 0))
    checks.append(("非借出设备无在途单", sc(
        "SELECT COUNT(*) FROM asset_loan l JOIN asset_device d ON d.device_id=l.device_id "
        "WHERE l.loan_status IN ('BORROWED','RETURN_PENDING') AND d.device_status<>'ON_LOAN'") == 0))
    # RETURN_PENDING = 人已归还、等验收：必须有归还时间且有 PENDING 验收登记，否则单据永久卡死。
    checks.append(("借出中单据没有归还时间", sc(
        "SELECT COUNT(*) FROM asset_loan WHERE loan_status='BORROWED' AND actual_return_time IS NOT NULL") == 0))
    checks.append(("待验收单据都有归还时间", sc(
        "SELECT COUNT(*) FROM asset_loan WHERE loan_status='RETURN_PENDING' AND actual_return_time IS NULL") == 0))
    checks.append(("待验收单据都有待验收登记", sc(
        "SELECT COUNT(*) FROM asset_loan l WHERE l.loan_status='RETURN_PENDING' AND NOT EXISTS "
        "(SELECT 1 FROM asset_loan_return_inspection i WHERE i.loan_id=l.loan_id AND i.inspection_status='PENDING')") == 0))
    checks.append(("借出过的单据都有交接记录", sc(
        "SELECT COUNT(*) FROM asset_loan l WHERE l.loan_status IN ('BORROWED','RETURN_PENDING','RETURNED') "
        "AND NOT EXISTS (SELECT 1 FROM asset_loan_handover h WHERE h.loan_id=l.loan_id)") == 0))
    checks.append(("维修中设备都有处理中工单", sc(
        "SELECT COUNT(*) FROM asset_device d WHERE d.device_status='IN_MAINTENANCE' AND NOT EXISTS "
        "(SELECT 1 FROM asset_maintenance_order m WHERE m.device_id=d.device_id AND m.maintenance_status IN ('PROCESSING','ACCEPTANCE','PENDING'))") == 0))
    checks.append(("报废设备都有已完成报废单", sc(
        "SELECT COUNT(*) FROM asset_device d WHERE d.device_status='SCRAPPED' AND NOT EXISTS "
        "(SELECT 1 FROM asset_device_scrap s WHERE s.device_id=d.device_id AND s.scrap_status='COMPLETED')") == 0))
    checks.append(("归还时间 >= 借出时间", sc(
        "SELECT COUNT(*) FROM asset_loan WHERE actual_return_time IS NOT NULL AND actual_return_time < borrow_time") == 0))
    checks.append(("日期均在 2024-01-01 之后", sc(
        "SELECT COUNT(*) FROM asset_loan WHERE borrow_time < '2024-01-01'") == 0))
    checks.append(("借用单号唯一", sc("SELECT COUNT(*)-COUNT(DISTINCT loan_code) FROM asset_loan") == 0))
    checks.append(("盘点任务都有明细", sc(
        "SELECT COUNT(*) FROM asset_inventory_task t WHERE NOT EXISTS "
        "(SELECT 1 FROM asset_inventory_item i WHERE i.task_id=t.task_id)") == 0))
    checks.append(("盘点明细都挂在任务上", sc(
        "SELECT COUNT(*) FROM asset_inventory_item i LEFT JOIN asset_inventory_task t ON t.task_id=i.task_id "
        "WHERE t.task_id IS NULL") == 0))
    checks.append(("校准记录都能对上计划", sc(
        "SELECT COUNT(*) FROM asset_calibration_record r LEFT JOIN asset_calibration_plan p ON p.plan_id=r.plan_id "
        "WHERE p.plan_id IS NULL") == 0))
    checks.append(("安全隐患都能对上检查", sc(
        "SELECT COUNT(*) FROM asset_safety_issue s LEFT JOIN asset_safety_check c ON c.check_id=s.check_id "
        "WHERE c.check_id IS NULL") == 0))
    checks.append(("调拨后设备归属一致", sc(
        "SELECT COUNT(*) FROM asset_device_transfer t JOIN asset_device d ON d.device_id=t.device_id "
        "WHERE t.transfer_status='COMPLETED' AND d.lab_id<>t.to_lab_id") == 0))
    for name, ok in checks:
        print(("  PASS " if ok else "  FAIL ") + name)
    return all(ok for _, ok in checks)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", required=True)
    ap.add_argument("--write", action="store_true")
    ap.add_argument("--verify", action="store_true")
    args = ap.parse_args()
    conn = connect(args.db)
    if args.verify:
        ok = validate(conn)
        conn.close()
        sys.exit(0 if ok else 1)
    devices, labs, users = load(conn)
    conn.close()
    if len(devices) != 800:
        print("目标库不是 800 台设备，先应用 031/032")
        sys.exit(1)
    out, updates = build(devices, labs, pools(users))
    print("生成行数:", {k: len(v) for k, v in out.items()}, "调拨改归属:", len(updates))
    if args.write:
        (OUT / "033_realistic_flows.sql").write_text(to_sql(out, updates), encoding="utf-8", newline="\n")
        tables = DDL_ORDER
        (OUT / "033_realistic_flows_rollback.sql").write_text(
            "-- 033-R 回滚：清空业务流水\nSET NAMES utf8mb4;\n"
            + "".join(f"DELETE FROM `{t}`;\n" for t in tables), encoding="utf-8", newline="\n")
        print("已写入 033 及回滚")


if __name__ == "__main__":
    main()





