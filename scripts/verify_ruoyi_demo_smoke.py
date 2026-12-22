"""RuoYi device and loan smoke test for the already verified isolated deployment.

Run from the repository root: python -B -m scripts.verify_ruoyi_demo_smoke
--isolated-fixtures (on the same line). The flag confirms the operator has
verified that 18080 proxies 18082 and the latter uses ry_asset_verify_20261121.
The only ordinary RuoYi API writes are the loan fixture's separate device
creation/activation and the member's initial loan submission. Device form
creation/edit/scrapping and loan approval/checkout/return run through Worker.
No fixture is deleted or reused. No global settings are changed.
"""

import argparse
from collections import Counter
from datetime import datetime, timedelta, timezone
import json
import uuid

import requests

from scripts.verify_ruoyi_demo import (
    BASE,
    FIXTURE_PORT,
    FRONTEND_PORT,
    LOCAL,
    Client,
    Plan,
    exact,
    login,
    prepare_device,
    ruoyi,
    tid,
)

DATABASE = "ry_asset_verify_20261122"
ORIGIN = f"http://127.0.0.1:{FRONTEND_PORT}"
BACKEND = f"http://127.0.0.1:{FIXTURE_PORT}"
DEVICE = "设备档案"
LOAN = "设备借用"
DEVICE_PATH = "/asset/device"
LOAN_PATH = "/asset/loan"
DEVICE_NAME = "答辩设备烟测"
EDIT_NAME = "答辩设备烟测（已修改）"
EDIT_LOCATION = "隔离工位-B"
SCRAP_REASON = "隔离验收：专用设备报废"
APPROVE_REMARK = "隔离验收：批准借用"
RETURN_REMARK = "隔离验收：已核对设备并归还"


def rows(session, path, **query):
    return ruoyi("GET", f"{path}/list", session=session, query={"pageNum": 1, "pageSize": 20, **query})[
        "rows"
    ]


def preflight(manager):
    direct = ruoyi("GET", "/captchaImage", session=manager)
    proxy = manager.get(ORIGIN + "/dev-api/captchaImage", timeout=10, allow_redirects=False)
    if (
        proxy.status_code != 200
        or proxy.json().get("code") != 200
        or proxy.json().get("captchaEnabled") is not False
        or direct.get("captchaEnabled") is not False
    ):
        raise RuntimeError("Isolated RuoYi frontend/backend or existing login policy does not match")
    # A token obtained at 18082 must also read the same fixture via the frontend proxy.
    params = {"assetCode": "SEED_DEV_01", "pageNum": 1, "pageSize": 10}
    proxied = manager.get(
        ORIGIN + "/dev-api/asset/device/list", params=params, timeout=10, allow_redirects=False
    )
    if proxied.status_code != 200 or proxied.json().get("code") != 200:
        raise RuntimeError("RuoYi frontend proxy cannot read the expected backend fixture")
    device = exact(rows(manager, DEVICE_PATH, assetCode="SEED_DEV_01"), "assetCode", "SEED_DEV_01")
    if exact(proxied.json()["rows"], "assetCode", "SEED_DEV_01") != device:
        raise RuntimeError("RuoYi frontend proxy and backend returned different fixtures")
    health = requests.get(BASE + "/health", timeout=10)
    health.raise_for_status()
    if not all(health.json()["data"].get(name) for name in ("api", "database", "worker")):
        raise RuntimeError("GPA local API/database/Worker must be healthy")
    category = exact(
        rows(manager, "/asset/category", categoryCode="SEED_CAT_01"), "categoryCode", "SEED_CAT_01"
    )
    lab = exact(rows(manager, "/asset/lab", labCode="SEED_LAB_01"), "labCode", "SEED_LAB_01")
    departments = ruoyi("GET", "/asset/department/options", session=manager)["data"]
    dept = exact(departments, "deptId", device["departmentId"])
    return category["categoryName"], lab["labName"], dept["deptName"]


def widget(plan, page, hook, control="text", child=None, scope=""):
    selector = tid(hook)
    if child:  # el-input can put data-testid on the actual input/textarea.
        selector = f":is({selector} {child}, {child}{selector})"
    return plan.element(page, hook, scope + selector, control)


def login_ui(plan):
    plan.page("登录", "/login")
    plan.step("OPEN", path="/login")
    for key, placeholder in (("username", "账号"), ("password", "密码")):
        el = plan.element(
            "登录", placeholder, f'.login-form input[placeholder="{placeholder}"]', "input", sensitive=True
        )
        plan.step("INPUT", el, value={"secret_ref": f"manager.{key}"})
    plan.step("CLICK", plan.element("登录", "登录按钮", ".login-form button.el-button--primary", "button"))
    plan.step("WAIT", plan.element("登录", "登录后工作区", ".app-wrapper"), kind="visible")


def enter(plan, page, path, prefix, filter_hook, code_hook, code):
    plan.page(page, path)
    ready = plan.state(page, f"SMOKE_{prefix.upper()}_READY", path)
    plan.step("OPEN", path=path)
    filter_el = widget(plan, page, filter_hook, "input", "input")
    plan.step("INPUT", filter_el, value=code, expected_state=ready)
    plan.step("CLICK", widget(plan, page, f"{prefix}-search", "button"))
    row_scope = tid(f"{prefix}-table") + " tbody tr:only-child "
    # Matching an exact code in the already unique result row gates every mutation.
    plan.step("ASSERT", widget(plan, page, code_hook, scope=row_scope), kind="text_equals", expected=code)
    return row_scope


def device_plan(plan, asset_code, options):
    login_ui(plan)
    plan.page(DEVICE, DEVICE_PATH)
    plan.step("OPEN", path=DEVICE_PATH)

    def el(hook, control="text", child=None, scope=""):
        return widget(plan, DEVICE, f"device-{hook}", control, child, scope)

    plan.step("CLICK", el("create", "button"))
    form = el("form")
    submit = el("form-submit", "button")
    plan.step("WAIT", form, kind="visible")
    plan.step("CLICK", submit)
    required = plan.element(
        DEVICE,
        "资产编号必填",
        f"{tid('device-form')} .el-form-item:has({tid('device-form-asset-code')}) .el-form-item__error",
    )
    plan.step("ASSERT", required, kind="text_equals", expected="资产编号不能为空")
    plan.step("INPUT", el("form-asset-code", "input", "input"), value=asset_code)
    name = el("form-name", "input", "input")
    location = el("form-location", "input", "input")
    plan.step("INPUT", name, value=DEVICE_NAME)
    for hook, label in zip(("category", "lab", "department"), options, strict=True):
        plan.step(
            "SELECT", el(f"form-{hook}", "element_select", '[role="combobox"]'), by="label", option=label
        )
    plan.step("INPUT", location, value="隔离工位-A")
    plan.step("CLICK", submit)
    plan.step("WAIT", form, kind="hidden")
    row_scope = enter(
        plan, DEVICE, DEVICE_PATH, "device", "device-filter-asset-code", "device-asset-code", asset_code
    )
    row = plan.element(DEVICE, "精确查询的设备行", row_scope.strip())
    status = el("status", scope=row_scope)
    plan.step("ASSERT", row, kind="text_contains", expected=DEVICE_NAME)
    plan.step("ASSERT", status, kind="text_equals", expected="在库")
    plan.step("CLICK", el("edit", "button", scope=row_scope))
    plan.step("ASSERT", el("form-asset-code", "input", "input"), kind="value_equals", expected=asset_code)
    plan.step("INPUT", name, value=EDIT_NAME)
    plan.step("INPUT", location, value=EDIT_LOCATION)
    plan.step("CLICK", submit)
    plan.step("WAIT", form, kind="hidden")
    plan.step("ASSERT", row, kind="text_contains", expected=EDIT_NAME)
    plan.step("ASSERT", row, kind="text_contains", expected=EDIT_LOCATION)
    # IN_STOCK has a DELETE compatibility button. Activate first to use the
    # explicit status-change form (PUT), preserving the archive and history.
    reason = el("status-reason", "input", "textarea")
    status_submit = el("status-submit", "button")
    plan.step("CLICK", el("activate", "button", scope=row_scope))
    plan.step("INPUT", reason, value="隔离验收：领用新建设备")
    plan.step("CLICK", status_submit)
    plan.step("ASSERT", status, kind="text_equals", expected="在用")
    plan.step("CLICK", el("scrap", "button", scope=row_scope))
    plan.step("ASSERT", el("scrap-notice"), kind="text_contains", expected="历史借用与维修记录保留")
    plan.step("INPUT", reason, value=SCRAP_REASON)
    plan.step("CLICK", status_submit)
    plan.step("ASSERT", status, kind="text_equals", expected="已报废")
    plan.step("CLICK", el("open-archive", "button", scope=row_scope))
    plan.step("ASSERT", el("archive-asset-code"), kind="text_equals", expected=asset_code)
    plan.step("ASSERT", el("archive-status"), kind="text_equals", expected="已报废")


def loan_plan(plan, asset_code, loan_code):
    login_ui(plan)
    row_scope = enter(plan, LOAN, LOAN_PATH, "loan", "loan-filter-code", "loan-code", loan_code)

    def el(hook, control="text", child=None, scope=""):
        return widget(plan, LOAN, f"loan-{hook}", control, child, scope)

    status = el("status", scope=row_scope)
    row = plan.element(LOAN, "精确查询的借用行", row_scope.strip())
    plan.step("ASSERT", row, kind="text_contains", expected=asset_code)
    plan.step("ASSERT", status, kind="text_equals", expected="待审批")
    plan.step("CLICK", el("approve", "button", scope=row_scope))
    plan.step("INPUT", el("review-remark", "input", "textarea"), value=APPROVE_REMARK)
    plan.step("CLICK", el("review-submit", "button"))
    plan.step("ASSERT", status, kind="text_equals", expected="已批准")
    plan.step("CLICK", el("borrow", "button", scope=row_scope))
    confirm = plan.element(LOAN, "确认对话框主按钮", ".el-message-box button.el-button--primary", "button")
    message = plan.element(LOAN, "借出确认目标", ".el-message-box .el-message-box__message")
    plan.step("ASSERT", message, kind="text_contains", expected=loan_code)
    plan.step("CLICK", confirm)
    plan.step("ASSERT", status, kind="text_equals", expected="使用中")
    device_scope = enter(
        plan, DEVICE, DEVICE_PATH, "device", "device-filter-asset-code", "device-asset-code", asset_code
    )
    device_status = widget(plan, DEVICE, "device-status", scope=device_scope)
    plan.step("ASSERT", device_status, kind="text_equals", expected="借出")
    enter(plan, LOAN, LOAN_PATH, "loan", "loan-filter-code", "loan-code", loan_code)
    plan.step("ASSERT", status, kind="text_equals", expected="使用中")
    plan.step("CLICK", el("return", "button", scope=row_scope))
    prompt = plan.element(LOAN, "归还说明", ".el-message-box .el-message-box__input input", "input")
    plan.step("INPUT", prompt, value=RETURN_REMARK)
    plan.step("CLICK", confirm)
    plan.step("ASSERT", status, kind="text_equals", expected="已归还")
    plan.step("CLICK", el("open-detail", "button", scope=row_scope))
    plan.step("ASSERT", el("detail-code"), kind="text_equals", expected=loan_code)
    plan.step("ASSERT", el("detail-status"), kind="text_equals", expected="已归还")
    plan.step("ASSERT", el("detail"), kind="text_contains", expected=RETURN_REMARK)
    enter(plan, DEVICE, DEVICE_PATH, "device", "device-filter-asset-code", "device-asset-code", asset_code)
    plan.step("ASSERT", device_status, kind="text_equals", expected="在用")


def seed_loan(member, device_id, loan_code):
    if rows(member, LOAN_PATH, loanCode=loan_code):
        raise RuntimeError("Loan fixture code already exists")
    now = datetime.now(timezone(timedelta(hours=8)))
    ruoyi(
        "POST",
        LOAN_PATH,
        session=member,
        body={
            "deviceId": device_id,
            "loanCode": loan_code,
            "purpose": f"{loan_code} 隔离借用烟测",
            "borrowTime": now.strftime("%Y-%m-%d %H:%M:%S"),
            "expectedReturnTime": (now + timedelta(days=1)).strftime("%Y-%m-%d %H:%M:%S"),
        },
    )
    loan = exact(rows(member, LOAN_PATH, loanCode=loan_code), "loanCode", loan_code)
    if loan["loanStatus"] != "SUBMITTED" or loan["deviceId"] != device_id:
        raise RuntimeError("Loan fixture was not submitted for the dedicated device")
    return loan["loanId"]


def case_config(api, project, name, plan, summary):
    summary["case_id"] = api.call(
        "POST", "/test-cases", {"project_id": project, "name": name, "description": name, "enabled": True}
    )["id"]
    summary["steps_planned"] = len(plan.steps)
    api.call("PUT", f"/test-cases/{summary['case_id']}/steps", {"steps": plan.steps})


def collect_report(report, evidence):
    evidence["task"].update(
        {
            "status": report["task"]["status"],
            "run_id": report["task"]["run_id"],
            "duration_ms": report["summary"]["task_duration_ms"],
        }
    )
    for result, case in zip(evidence["cases"].values(), report["cases"], strict=True):
        result.update(
            {
                "case_status": case["status"],
                "case_run_id": case["case_run_id"],
                "step_counts": dict(Counter(step["status"] for step in case["steps"])),
                "screenshots": dict(Counter(step["screenshot_status"] for step in case["steps"])),
                "failures": [
                    {
                        key: step.get(key)
                        for key in (
                            "step_no",
                            "keyword_code",
                            "error_code",
                            "screenshot_status",
                            "artifact_id",
                        )
                    }
                    for step in case["steps"]
                    if step["status"] in {"FAIL", "INTERRUPTED"}
                ],
            }
        )


def collect_business(manager, evidence):
    cases = evidence["cases"]
    device = cases["device"]
    loan = cases["loan"]
    for result in (device, loan):
        devices = rows(manager, DEVICE_PATH, assetCode=result["asset_code"])
        if devices:
            info = exact(devices, "assetCode", result["asset_code"])
            result["device_id"] = info["deviceId"]
            result["device_status"] = info["deviceStatus"]
            if result is device:
                result["updated_fields_verified"] = (info["deviceName"], info["location"]) == (
                    EDIT_NAME,
                    EDIT_LOCATION,
                )
    detail = ruoyi("GET", f"{LOAN_PATH}/{loan['loan_id']}", session=manager)["data"]
    loan["loan_status"] = detail["loanStatus"]
    loan["persisted_fields_verified"] = (
        detail["loanCode"] == loan["loan_code"]
        and detail["deviceId"] == loan["device_id"]
        and detail["approveRemark"] == APPROVE_REMARK
        and detail["returnRemark"] == RETURN_REMARK
        and bool(detail["actualReturnTime"])
    )
    return (
        device.get("device_status") == "SCRAPPED"
        and device.get("updated_fields_verified") is True
        and loan.get("device_status") == "IN_USE"
        and loan["loan_status"] == "RETURNED"
        and loan["persisted_fields_verified"] is True
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--isolated-fixtures",
        action="store_true",
        required=True,
        help=f"Confirm the active 18082 backend has been verified against {DATABASE}.",
    )
    parser.parse_args()
    nonce = uuid.uuid4().hex[:18]
    run_name = f"ruoyi-smoke-{datetime.now():%Y%m%d-%H%M%S}-{nonce}"
    output = LOCAL / f"{run_name}.json"
    evidence = {
        "project_name": f"实验室领域答辩 · 设备借用烟测 {nonce}",
        "ruoyi_frontend": ORIGIN,
        "ruoyi_backend": BACKEND,
        "confirmed_database": DATABASE,
        "fixture_preparation": {
            "device_case": "none; all business writes via Worker UI, including status-only scrapping",
            "loan_case": "prepare_device via manager API; POST /asset/loan via dedicated member API only",
            "excluded_ui_scope": "loan application form and date pickers were not exercised",
            "retention": "all isolated fixtures retained; no data deletion",
        },
        "task": {},
        "cases": {
            "device": {"asset_code": f"AI_AUTO_TEST_D_{nonce}"},
            "loan": {"asset_code": f"AI_AUTO_TEST_B_{nonce}", "loan_code": f"AI_AUTO_TEST_L_{nonce}"},
        },
        "outcome": "INCOMPLETE",
    }

    stage = "preflight"
    try:
        credentials = json.loads((LOCAL / "credentials.json").read_text(encoding="utf-8-sig"))
        with login(credentials["asset_mgr"]) as manager, login(credentials["lab_user01"]) as member:
            options = preflight(manager)
            device, loan = evidence["cases"].values()
            if rows(manager, DEVICE_PATH, assetCode=device["asset_code"]):
                raise RuntimeError("Device fixture code already exists")
            stage = "project_config"
            api = Client("admin")
            project = api.call(
                "POST",
                "/projects",
                {
                    "name": evidence["project_name"],
                    "enabled": True,
                    "description": "隔离设备表单与借用烟测（本次数据保留）",
                },
            )["id"]
            evidence["project_id"] = project
            api.call(
                "PUT",
                f"/projects/{project}/environment",
                {
                    "base_url": ORIGIN,
                    "allowed_origins": [ORIGIN],
                    "description": DATABASE,
                },
            )
            for name, field in (("username", "userName"), ("password", "password")):
                api.call(
                    "POST",
                    f"/projects/{project}/secrets",
                    {
                        "name": f"manager.{name}",
                        "value": credentials["asset_mgr"][field],
                        "enabled": True,
                    },
                )
            stage = "device_plan"
            plan = Plan(api, project)
            device_plan(plan, device["asset_code"], options)
            case_config(api, project, "设备表单新增、修改与报废", plan, device)
            stage = "loan_fixture"
            loan["device_id"] = prepare_device(manager, loan["asset_code"])
            loan["loan_id"] = seed_loan(member, loan["device_id"], loan["loan_code"])
            stage = "loan_plan"
            plan = Plan(api, project)
            loan_plan(plan, loan["asset_code"], loan["loan_code"])
            case_config(api, project, "借用审批、借出与归还", plan, loan)
            stage = "submit"
            task = api.task(project, [device["case_id"], loan["case_id"]], screenshots=False)
            task_id = task.get("task_id") or task["id"]
            evidence["task"]["id"] = task_id
            output.write_text(json.dumps(evidence, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            stage = "report"
            collect_report(api.wait(task_id, seconds=600), evidence)
            stage = "business_readback"
            matches = collect_business(manager, evidence)
            worker_pass = all(case["case_status"] == "PASS" for case in evidence["cases"].values())
            evidence["outcome"] = (
                "PASS" if evidence["task"]["status"] == "COMPLETED" and worker_pass and matches else "FAIL"
            )
    except Exception as exc:
        # Deliberately omit exception messages, response bodies, and credentials.
        evidence["failure"] = {"stage": stage, "type": type(exc).__name__}
    finally:
        output.write_text(json.dumps(evidence, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return 0 if evidence["outcome"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
