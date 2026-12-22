# -*- coding: utf-8 -*-
"""034 第二批：写操作链路（借用审批 / 维修报修 / 维修开始），依赖 fixtures_batch2.py。"""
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
                   {"name": name, "path": path, "purpose": "034 写链路"})["id"]
    pages[name] = pid
    return pid


def el(pid, name, locator, control="text", actions=("WAIT", "ASSERT"), lt="css"):
    for e in api.call("GET", f"/pages/{pid}/elements")["items"]:
        if e["name"] == name:
            return e["id"]
    return api.call("POST", f"/pages/{pid}/elements", {
        "name": name, "purpose": "034 写链路", "control_type": control,
        "locator_type": lt, "locator_value": locator, "allowed_actions": list(actions),
    })["id"]


def step(no, kw, e=None, params=None, timeout=None):
    return {"step_no": no, "keyword_code": kw, "element_id": e, "params": params or {},
            "precondition_state_id": None, "expected_state_id": None,
            "timeout_ms": timeout, "enabled": True}


login_page = pages["登录"]


def login(user):
    L_ACC = el(login_page, "登录账号", '.login-form input[placeholder="账号"]', "input", ("INPUT",))
    L_PWD = el(login_page, "登录密码", '.login-form input[placeholder="密码"]', "input", ("INPUT",))
    L_BTN = el(login_page, "登录按钮", ".login-form button.el-button--primary", "button", ("CLICK", "WAIT", "ASSERT"))
    L_WS = el(login_page, "登录后工作区", ".app-wrapper", "text", ("WAIT", "ASSERT"))
    return [
        step(1, "OPEN", None, {"path": "/login"}, 20000),
        step(2, "WAIT", L_BTN, {"kind": "visible"}, 15000),
        step(3, "INPUT", L_ACC, {"value": {"secret_ref": f"{user}.username"}}),
        step(4, "INPUT", L_PWD, {"value": {"secret_ref": f"{user}.password"}}),
        step(5, "CLICK", L_BTN),
        step(6, "WAIT", L_WS, {"kind": "visible"}, 20000),
    ]


# ---------- 借用审批 ----------
loan = pages["设备借用"]
L_FILTER = el(loan, "借用单号筛选", '[data-testid="loan-filter-code"]', "input", ("INPUT",))
L_SEARCH = el(loan, "借用查询按钮", '[data-testid="loan-search"]', "button", ("CLICK", "WAIT", "ASSERT"))
L_ROW = el(loan, "PH2借用单行", '(//*[@data-testid="loan-table"]//tbody/tr[contains(., "PH2_LOAN_034")])[1]',
           "text", ("WAIT", "ASSERT"), "xpath")
L_APPROVE = el(loan, "PH2借用批准按钮",
               '(//*[@data-testid="loan-table"]//tbody/tr[contains(., "PH2_LOAN_034")]//*[@data-testid="loan-approve"])[1]',
               "button", ("CLICK", "WAIT", "ASSERT"), "xpath")
L_REMARK = el(loan, "借用审批意见", '[data-testid="loan-review-remark"]', "input", ("INPUT",))
L_SUBMIT = el(loan, "借用审批提交", '[data-testid="loan-review-submit"]', "button", ("CLICK", "WAIT", "ASSERT"))

# ---------- 维修 ----------
maint = pages["维修工单"]
M_CREATE = el(maint, "维修新增按钮", '[data-testid="maintenance-create"]', "button", ("CLICK", "WAIT", "ASSERT"))
M_DEVICE = el(maint, "维修设备下拉", '[data-testid="maintenance-create-device"]', "element_select", ("SELECT", "WAIT", "ASSERT"))
M_DESC = el(maint, "维修故障描述", '[data-testid="maintenance-create-description"]', "input", ("INPUT",))
M_SUBMIT = el(maint, "维修提交按钮", '[data-testid="maintenance-create-submit"]', "button", ("CLICK", "WAIT", "ASSERT"))
M_FILTER = el(maint, "维修资产编号筛选", '[data-testid="maintenance-filter-asset-code"]', "input", ("INPUT",))
M_SEARCH = el(maint, "维修查询按钮", '[data-testid="maintenance-search"]', "button", ("CLICK", "WAIT", "ASSERT"))
M_ROW = el(maint, "PH2维修行", '(//*[@data-testid="maintenance-table"]//tbody/tr[contains(., "PH2_DEV_REPAIR")])[1]',
           "text", ("WAIT", "ASSERT"), "xpath")
M_START = el(maint, "PH2开始维修按钮",
             '(//*[@data-testid="maintenance-table"]//tbody/tr[contains(., "PH2_DEV_REPAIR")]//*[@data-testid="maintenance-start"])[1]',
             "button", ("CLICK", "WAIT", "ASSERT"), "xpath")
M_ACTION = el(maint, "维修动作提交", '[data-testid="maintenance-action-submit"]', "button", ("CLICK", "WAIT", "ASSERT"))
M_RESULT = el(maint, "维修处理结果", '[data-testid="maintenance-action-result"]', "input", ("INPUT",))

CASES = {}
CASES["034·写链路·借用审批通过"] = login("manager") + [
    step(7, "OPEN", None, {"path": "/asset/loan"}, 20000),
    step(8, "WAIT", el(loan, "设备借用页面", '[data-testid="loan-page"]'), {"kind": "visible"}, 15000),
    step(9, "INPUT", L_FILTER, {"value": "PH2_LOAN_034"}),
    step(10, "CLICK", L_SEARCH),
    step(11, "WAIT", L_ROW, {"kind": "visible"}, 15000),
    step(12, "CLICK", L_APPROVE),
    step(13, "INPUT", L_REMARK, {"value": "PH2 用例：同意借用"}),
    step(14, "CLICK", L_SUBMIT),
    step(15, "ASSERT", L_ROW, {"kind": "text_contains", "expected": "已批准"}, 20000),
]

CASES["034·写链路·教师提交维修报修"] = login("teacher") + [
    step(7, "OPEN", None, {"path": "/maintenance/order"}, 20000),
    step(8, "WAIT", el(maint, "维修页面", '[data-testid="maintenance-page"]'), {"kind": "visible"}, 15000),
    step(9, "CLICK", M_CREATE),
    step(10, "SELECT", M_DEVICE, {"by": "label", "option": "PH2_DEV_REPAIR / 测试设备-维修"}, 15000),
    step(11, "INPUT", M_DESC, {"value": "PH2 用例：开机无显示，电源指示灯不亮"}),
    step(12, "CLICK", M_SUBMIT),
    step(13, "INPUT", M_FILTER, {"value": "PH2_DEV_REPAIR"}),
    step(14, "CLICK", M_SEARCH),
    step(15, "WAIT", M_ROW, {"kind": "visible"}, 20000),
]

CASES["034·写链路·设备管理员开始维修"] = login("manager") + [
    step(7, "OPEN", None, {"path": "/maintenance/order"}, 20000),
    step(8, "WAIT", el(maint, "维修页面", '[data-testid="maintenance-page"]'), {"kind": "visible"}, 15000),
    step(9, "INPUT", M_FILTER, {"value": "PH2_DEV_REPAIR"}),
    step(10, "CLICK", M_SEARCH),
    step(11, "WAIT", M_ROW, {"kind": "visible"}, 15000),
    step(12, "CLICK", M_START),
    step(13, "INPUT", M_RESULT, {"value": "PH2 用例：已开始处理，更换电源模块"}),
    step(14, "CLICK", M_ACTION),
    step(15, "ASSERT", M_ROW, {"kind": "text_contains", "expected": "处理中"}, 20000),
]


def main():
    listed = api.call("GET", f"/test-cases?project_id={PROJECT}&page_size=100")
    rows = listed["items"] if isinstance(listed, dict) and "items" in listed else listed
    existing = {c["name"]: c["id"] for c in rows if isinstance(c, dict) and "id" in c}
    ids = []
    for name, steps in CASES.items():
        cid = existing.get(name) or api.call("POST", "/test-cases", {
            "project_id": PROJECT, "name": name, "description": "034 写链路"})["id"]
        api.call("PUT", f"/test-cases/{cid}/steps", {"steps": steps})
        ids.append(cid)
        print(cid, name, len(steps))
    if "--run" in sys.argv:
        task = api.task(PROJECT, ids)
        print("task", task["id"])
        report = api.wait(task["id"], 300)
        print("status", report["task"]["status"])
        for r in report.get("case_results", []):
            print(" ", r.get("case_name"), r.get("status"), r.get("message") or "")


if __name__ == "__main__":
    main()

