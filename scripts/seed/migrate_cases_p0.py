# -*- coding: utf-8 -*-
"""P0 数据迁移：页面键 / 登录元素键 / 变体 Profile / 角色绑定 / 术语字典，
并把 034 现有用例改写为 OPEN_PAGE + LOGIN + 术语断言。

    python scripts/seed/migrate_cases_p0.py --dry
    python scripts/seed/migrate_cases_p0.py --apply
"""
import json
import sys
from pathlib import Path

import pymysql

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

from mvp2_client import Client  # noqa: E402

DB = dict(host="127.0.0.1", port=3306, user="root", password=json.loads((Path(__file__).resolve().parents[2] / ".local" / "ruoyi-db-credentials.json").read_text(encoding="utf-8-sig"))["password"],
          database="gp_webautotest", charset="utf8mb4", autocommit=False)
PROJECT = 17

PAGE_KEYS = {
    31: "login.form", 32: "dashboard.home", 33: "device.list", 34: "loan.list",
    35: "loan.return", 36: "maintenance.list", 37: "maintenance.records",
    38: "lab.list", 39: "category.list", 40: "dept.list", 41: "dashboard.member",
    42: "device.acceptance", 43: "device.handover", 44: "loan.return_inspection",
    45: "loan.return_exception", 46: "ph1.acceptance_check", 47: "ph1.handover_check",
    48: "ph1.maintenance_check", 49: "ph1.handover_write", 50: "ph1.return_check",
    51: "ph1.return_write", 52: "ph1.return_pass", 53: "ph1.return_pass_fresh",
    54: "ph1.maintenance_action", 55: "ph1.maintenance_action_fresh",
    56: "device.available", 57: "reservation.list", 58: "reservation.review",
    59: "usage.records", 60: "device.technical", 61: "device.attachment",
    62: "transfer.list", 63: "transfer.detail", 64: "transfer.history",
    65: "scrap.list", 66: "maintenance.plan", 67: "calibration.list",
    68: "safety.list", 69: "inventory.list", 70: "reports.overview",
}

ELEMENT_KEYS = {
    178: "login.form.account",
    179: "login.form.password",
    180: "login.form.submit",
    181: "app.workspace",
}

ROLE_BINDINGS = {
    "reviewer": "manager",
    "applicant": "teacher",
    "auditor": "auditor",
    "technician": "technician",
    "student": "student",
    "lab_manager": "lab_manager",
    "member": "member",
    "administrator": "admin",
}

SECRET_TO_ROLE = {v: k for k, v in ROLE_BINDINGS.items()}

TERMS = {
    "status.loan.approved": "已批准",
    "status.loan.submitted": "待审批",
    "status.loan.rejected": "已拒绝",
    "status.loan.cancelled": "已取消",
    "status.maintenance.processing": "处理中",
    "status.maintenance.pending": "待处理",
    "status.maintenance.acceptance": "待验收",
    "status.common.completed": "已完成",
    "status.common.passed": "通过",
}
TERM_BY_VALUE = {v: k for k, v in TERMS.items()}

CAPABILITIES = [
    "module.loan", "module.maintenance", "module.reservation", "module.transfer",
    "module.scrap", "module.safety", "module.inventory", "module.archive",
    "module.calibration", "module.reports",
]

PROFILE = {
    "variant_code": "RUOYI_LAB_A",
    "org_depth": 2,
    "login_strategy": {
        "page": "login.form",
        "username": "login.form.account",
        "password": "login.form.password",
        "submit": "login.form.submit",
        "success": "app.workspace",
    },
    "locator_strategy": ["testid", "role_text", "xpath"],
    "capabilities": CAPABILITIES,
    "variables": {},
}


def apply_assets(dry):
    conn = pymysql.connect(**DB)
    cur = conn.cursor()
    for page_id, key in PAGE_KEYS.items():
        cur.execute("UPDATE page SET page_key=%s WHERE id=%s AND project_id=%s", (key, page_id, PROJECT))
    for element_id, key in ELEMENT_KEYS.items():
        cur.execute("UPDATE element SET element_key=%s WHERE id=%s AND project_id=%s", (key, element_id, PROJECT))
    if not dry:
        cur.execute("DELETE FROM project_profile WHERE project_id=%s", (PROJECT,))
        cur.execute(
            "INSERT INTO project_profile (project_id, variant_code, org_depth, login_strategy,"
            " locator_strategy, capabilities, variables, created_at) VALUES (%s,%s,%s,%s,%s,%s,%s,NOW(6))",
            (
                PROJECT, PROFILE["variant_code"], PROFILE["org_depth"],
                __import__("json").dumps(PROFILE["login_strategy"], ensure_ascii=False),
                __import__("json").dumps(PROFILE["locator_strategy"], ensure_ascii=False),
                __import__("json").dumps(PROFILE["capabilities"], ensure_ascii=False),
                __import__("json").dumps(PROFILE["variables"]),
            ),
        )
        for role, secret in ROLE_BINDINGS.items():
            cur.execute("DELETE FROM role_binding WHERE project_id=%s AND role_key=%s", (PROJECT, role))
            cur.execute(
                "INSERT INTO role_binding (project_id, role_key, secret_name, created_at) VALUES (%s,%s,%s,NOW(6))",
                (PROJECT, role, secret),
            )
        for key, value in TERMS.items():
            cur.execute(
                "INSERT INTO term (project_id, term_key, term_value, remark, created_at)"
                " VALUES (%s,%s,%s,'',NOW(6)) ON DUPLICATE KEY UPDATE term_value=VALUES(term_value)",
                (PROJECT, key, value),
            )
    conn.commit()
    cur.close()
    conn.close()
    print("assets:", "dry" if dry else "applied")


def rewrite_steps(dry):
    api = Client("admin")
    pages = {p["path"]: p.get("page_key") for p in api.call("GET", f"/projects/{PROJECT}/pages?page_size=100")["items"]}
    cases = [c for c in api.call("GET", f"/test-cases?project_id={PROJECT}&page_size=100")["items"]
             if c["name"].startswith("034·")]
    for case in cases:
        steps = api.call("GET", f"/test-cases/{case['id']}/steps")
        rows = steps["steps"] if isinstance(steps, dict) else steps
        if not rows:
            continue
        if any(s["keyword_code"] in {"LOGIN", "OPEN_PAGE"} for s in rows):
            print(f"  {case['id']} 已迁移，跳过")
            continue
        role = None
        for s in rows:
            value = s["params"].get("value")
            if isinstance(value, dict) and value.get("secret_ref", "").endswith(".username"):
                role = SECRET_TO_ROLE.get(value["secret_ref"].split(".")[0])
        head = rows[:6]
        is_login = (
            len(rows) >= 7
            and head[0]["keyword_code"] == "OPEN"
            and head[0]["params"].get("path") == "/login"
            and head[5]["element_id"] == 181
            and role
        )
        out = []
        if is_login:
            out.append({"keyword_code": "LOGIN", "element_id": None, "params": {"role": role},
                        "precondition_state_id": None, "expected_state_id": None,
                        "timeout_ms": 45000, "enabled": True})
            rest = rows[6:]
        else:
            rest = rows
        for s in rest:
            params = dict(s["params"])
            code = s["keyword_code"]
            if code == "OPEN" and params.get("path") in pages and pages[params["path"]]:
                code, params = "OPEN_PAGE", {"page": pages[params["path"]]}
            expected = params.get("expected")
            if isinstance(expected, str) and expected in TERM_BY_VALUE and s["keyword_code"] == "ASSERT":
                params["expected"] = {"term": TERM_BY_VALUE[expected]}
            out.append({"keyword_code": code, "element_id": s["element_id"], "params": params,
                        "precondition_state_id": s["precondition_state_id"],
                        "expected_state_id": s["expected_state_id"],
                        "timeout_ms": s["timeout_ms"], "enabled": s["enabled"]})
        for index, item in enumerate(out, start=1):
            item["step_no"] = index
        print(f"  {case['id']} {case['name']}: {len(rows)} -> {len(out)} 步"
              f"{' [LOGIN ' + role + ']' if is_login else ''}")
        if not dry:
            api.call("PUT", f"/test-cases/{case['id']}/steps", {"steps": out})


def main():
    dry = "--apply" not in sys.argv
    print("mode:", "dry" if dry else "apply")
    apply_assets(dry)
    rewrite_steps(dry)


if __name__ == "__main__":
    main()

