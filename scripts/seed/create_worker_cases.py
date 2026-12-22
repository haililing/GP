# -*- coding: utf-8 -*-
"""034：按 800 台新数据重建一批 Worker 用例（只读 + 权限边界）。

- 全部断言相对化：只看「页面可达 / 首行可见 / 按钮隐藏」，不断言精确条数
- 复用既有元素，缺的按 data-testid 补建
- 用法：python scripts/seed/create_worker_cases.py [--run]
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

from mvp2_client import Client  # noqa: E402

PROJECT = 17
api = Client("admin")
pages = {p["name"]: p["id"] for p in api.all(f"/projects/{PROJECT}/pages")}


def page(name, path):
    if name in pages:
        return pages[name]
    pid = api.call("POST", f"/projects/{PROJECT}/pages",
                   {"name": name, "path": path, "purpose": "034 真实数据回归"})["id"]
    pages[name] = pid
    return pid


def el(pid, name, locator, control="text", actions=("WAIT", "ASSERT"), lt="css"):
    for e in api.call("GET", f"/pages/{pid}/elements")["items"]:
        if e["name"] == name:
            return e["id"]
    return api.call("POST", f"/pages/{pid}/elements", {
        "name": name, "purpose": "034 真实数据回归", "control_type": control,
        "locator_type": lt, "locator_value": locator, "allowed_actions": list(actions),
    })["id"]


def step(no, kw, e=None, params=None, timeout=None):
    return {"step_no": no, "keyword_code": kw, "element_id": e, "params": params or {},
            "precondition_state_id": None, "expected_state_id": None,
            "timeout_ms": timeout, "enabled": True}


# ---------- 登录页元素（复用既有 31 号页面） ----------
login_page = pages.get("登录") or api.call("POST", f"/projects/{PROJECT}/pages",
                                           {"name": "登录", "path": "/login", "purpose": "登录"})["id"]
L_ACCOUNT = el(login_page, "登录账号", '.login-form input[placeholder="账号"]', "input", ("INPUT",))
L_PASSWORD = el(login_page, "登录密码", '.login-form input[placeholder="密码"]', "input", ("INPUT",))
L_BUTTON = el(login_page, "登录按钮", ".login-form button.el-button--primary", "button", ("CLICK", "WAIT", "ASSERT"))
L_WORKSPACE = el(login_page, "登录后工作区", ".app-wrapper", "text", ("WAIT", "ASSERT"))


def login(user):
    return [
        step(1, "OPEN", None, {"path": "/login"}, 20000),
        step(2, "WAIT", L_BUTTON, {"kind": "visible"}, 15000),
        step(3, "INPUT", L_ACCOUNT, {"value": {"secret_ref": f"{user}.username"}}),
        step(4, "INPUT", L_PASSWORD, {"value": {"secret_ref": f"{user}.password"}}),
        step(5, "CLICK", L_BUTTON),
        step(6, "WAIT", L_WORKSPACE, {"kind": "visible"}, 20000),
    ]


def screen(pname, route, marker, table=None, marker_control="text", extra=None, extra_hidden=None):
    pid = page(pname, route)
    page_el = el(pid, f"{pname}页面", marker, marker_control, ("WAIT", "ASSERT"))
    steps = login("manager") + [
        step(7, "OPEN", None, {"path": route}, 20000),
        step(8, "WAIT", page_el, {"kind": "visible"}, 15000),
    ]
    n = 9
    if table:
        row = el(pid, f"{pname}首行", f"(//*[@data-testid=\"{table}\"]//tbody/tr)[1]", "text", ("WAIT", "ASSERT"), "xpath")
        steps.append(step(n, "WAIT", row, {"kind": "visible"}, 15000))
        n += 1
    if extra:
        steps.append(step(n, "ASSERT", extra, {"kind": "visible"}, 10000))
        n += 1
    if extra_hidden:
        steps.append(step(n, "ASSERT", extra_hidden, {"kind": "hidden"}, 10000))
    return steps


CASES = {}

# 工作台
dash = page("工作台", "/index")
CASES["034·设备管理员工作台统计可见"] = login("manager") + [
    step(7, "OPEN", None, {"path": "/index"}, 20000),
    step(8, "WAIT", el(dash, "工作台页面", '[data-testid="asset-dashboard"]'), {"kind": "visible"}, 15000),
    step(9, "ASSERT", el(dash, "工作台角色标题", '[data-testid="dashboard-role-title"]'), {"kind": "visible"}, 10000),
    step(10, "ASSERT", el(dash, "工作台设备总数", '[data-testid="dashboard-count-deviceTotal"]'), {"kind": "visible"}, 10000),
    step(11, "ASSERT", el(dash, "工作台刷新按钮", '[data-testid="dashboard-refresh"]', "button", ("CLICK", "WAIT", "ASSERT")), {"kind": "visible"}, 10000),
]

# 各业务列表
CASES["034·设备台账首屏可达"] = screen("设备台账", "/asset/device", '[data-testid="device-page"]', "device-table")
CASES["034·借用列表在途单可见"] = screen("设备借用", "/asset/loan", '[data-testid="loan-page"]', "loan-table")
CASES["034·维修工单首屏可达"] = screen("维修工单", "/maintenance/order", '[data-testid="maintenance-page"]', "maintenance-table")
CASES["034·预约列表首屏可达"] = screen("设备预约", "/asset/reservations", '[data-testid="reservation-page"]', "reservation-table")
CASES["034·调拨列表首屏可达"] = screen("设备调拨", "/asset/transfer", '[data-testid="transfer-page"]', "transfer-table")
CASES["034·报废列表首屏可达"] = screen("设备报废", "/asset/scrap", '[data-testid="scrap-page"]', "scrap-table")
CASES["034·安全检查首屏可达"] = screen("安全检查", "/asset/safety", '[data-testid="safety-page"]', "safety-check-table")
CASES["034·盘点任务首屏可达"] = screen("资产盘点", "/asset/inventory", '[data-testid="inventory-page"]', "inventory-table")

# 权限边界：审计只读
dev_page = pages["设备台账"]
device_create = el(dev_page, "设备新增按钮", '[data-testid="device-create"]', "button", ("CLICK", "WAIT", "ASSERT"))
CASES["034·权限边界·审计无新增设备入口"] = login("auditor") + [
    step(7, "OPEN", None, {"path": "/asset/device"}, 20000),
    step(8, "WAIT", el(dev_page, "设备台账页面", '[data-testid="device-page"]'), {"kind": "visible"}, 15000),
    step(9, "WAIT", el(dev_page, "设备台账首行", '(//*[@data-testid="device-table"]//tbody/tr)[1]', "text", ("WAIT", "ASSERT"), "xpath"),
         {"kind": "visible"}, 15000),
    step(10, "ASSERT", device_create, {"kind": "hidden"}, 10000),
]

# 权限边界：教师无借用审批按钮
loan_page_el = pages["设备借用"]
loan_approve = el(loan_page_el, "借用批准按钮", '[data-testid="loan-approve"]', "button", ("CLICK", "WAIT", "ASSERT"))
CASES["034·权限边界·教师无借用审批入口"] = login("teacher") + [
    step(7, "OPEN", None, {"path": "/asset/loan"}, 20000),
    step(8, "WAIT", el(loan_page_el, "设备借用页面", '[data-testid="loan-page"]'), {"kind": "visible"}, 15000),
    step(9, "WAIT", el(loan_page_el, "设备借用首行", '(//*[@data-testid="loan-table"]//tbody/tr)[1]', "text", ("WAIT", "ASSERT"), "xpath"),
         {"kind": "visible"}, 15000),
    step(10, "ASSERT", loan_approve, {"kind": "hidden"}, 10000),
]


def main():
    listed = api.call("GET", f"/test-cases?project_id={PROJECT}&page_size=100")
    rows = listed["items"] if isinstance(listed, dict) and "items" in listed else listed
    existing = {c["name"]: c["id"] for c in rows if isinstance(c, dict) and "id" in c}
    ids = []
    for name, steps in CASES.items():
        cid = existing.get(name) or api.call(
            "POST", "/test-cases",
            {"project_id": PROJECT, "name": name, "description": "034 真实数据回归"})["id"]
        api.call("PUT", f"/test-cases/{cid}/steps", {"steps": steps})
        ids.append(cid)
        print(f"{cid:>5} {name} ({len(steps)} 步)")
    print("cases:", len(ids))
    if "--run" in sys.argv:
        tester = Client("admin")
        task = tester.task(PROJECT, ids)
        print("task", task["id"], task["status"])
        report = tester.wait(task["id"], 240)
        print("status", report["task"]["status"])
        for r in report.get("case_results", []):
            print(" ", r.get("case_name"), r.get("status"), r.get("message") or "")


if __name__ == "__main__":
    main()




