"""Run the real RuoYi repair workflow through GP-WebAutoTest's independent Worker.

Use only the dedicated local fixture deployment, never the normal RuoYi ports.
Each run creates its own device in that deployment through the ordinary RuoYi API.
Keep the isolated fixture records alongside their task evidence; this script never
tries to remove business records or modify existing sample data.
"""

import argparse
import json
import uuid
from datetime import datetime
from pathlib import Path

import requests

from scripts.mvp2_client import BASE, Client

ROOT = Path(__file__).resolve().parents[1]
LOCAL = ROOT / ".local/ruoyi-domain-runtime"
TERMINAL = {"COMPLETED", "FAILED", "INTERRUPTED", "CANCELLED"}
FIXTURE_PORT = 18082
FRONTEND_PORT = 18080


def ruoyi(method, path, *, session=None, body=None, query=None):
    session = session or requests.Session()
    response = session.request(
        method, f"http://127.0.0.1:{FIXTURE_PORT}{path}", json=body, params=query, timeout=12
    )
    response.raise_for_status()
    data = response.json()
    if data.get("code") != 200:
        error = data.get("data") or {}
        code = error.get("errorCode", data.get("code")) if isinstance(error, dict) else data.get("code")
        raise RuntimeError(f"RuoYi {method} {path}: code {code}")
    return data


def login(credentials):
    session = requests.Session()
    response = ruoyi(
        "POST",
        "/login",
        session=session,
        body={"username": credentials["userName"], "password": credentials["password"]},
    )
    session.headers["Authorization"] = "Bearer " + response["token"]
    return session


def exact(rows, field, value):
    matches = [row for row in rows if row.get(field) == value]
    if len(matches) != 1:
        raise RuntimeError(f"Expected one exact fixture for {field}={value}, found {len(matches)}")
    return matches[0]


def prepare_device(session, code):
    def rows(path, **params):
        return ruoyi("GET", path, session=session, query={"pageNum": 1, "pageSize": 100, **params})["rows"]

    lab = exact(rows("/asset/lab/list", labCode="SEED_LAB_01"), "labCode", "SEED_LAB_01")
    category = exact(rows("/asset/category/list", categoryCode="SEED_CAT_01"), "categoryCode", "SEED_CAT_01")
    reference = exact(rows("/asset/device/list", assetCode="SEED_DEV_01"), "assetCode", "SEED_DEV_01")
    if rows("/asset/device/list", assetCode=code):
        raise RuntimeError("Fixture identifier already exists")
    ruoyi(
        "POST",
        "/asset/device",
        session=session,
        body={
            "assetCode": code,
            "deviceName": "绝缘电阻测试仪（验收）",
            "categoryId": category["categoryId"],
            "labId": lab["labId"],
            "departmentId": reference["departmentId"],
            "location": "验收工位",
        },
    )
    device_id = exact(rows("/asset/device/list", assetCode=code), "assetCode", code)["deviceId"]
    ruoyi(
        "PUT",
        f"/asset/device/{device_id}/status",
        session=session,
        body={
            "targetStatus": "IN_USE",
            "reason": "隔离验收准备：领用设备",
        },
    )
    return device_id


class Plan:
    def __init__(self, api, project):
        self.api = api
        self.project = project
        self.steps = []
        self.pages = {}
        self.elements = {}

    def ensure(self, path, key, data, list_path=None, unique=None, update_path=None):
        query = list_path or path
        delimiter = "&" if "?" in query else "?"
        matched = [
            item
            for item in self.api.call("GET", f"{query}{delimiter}page_size=100")["items"]
            if item[key] == data[key]
        ]
        if len(matched) > 1:
            raise RuntimeError(f"Duplicate acceptance asset: {data[key]}")
        if not matched:
            return self.api.call("POST", path, data)["id"]
        item = matched[0]
        if unique and any(item.get(field) != data[field] for field in unique):
            if update_path:
                return self.api.call("PATCH", f"{update_path}/{item['id']}", data)["id"]
            raise RuntimeError(f"Existing acceptance asset differs: {data[key]}")
        return item["id"]

    def page(self, name, path):
        self.pages[name] = self.ensure(
            f"/projects/{self.project}/pages",
            "name",
            {
                "name": name,
                "purpose": f"领域演示验收：{name}",
                "path": path,
                "enabled": True,
            },
            unique=("path",),
            update_path="/pages",
        )

    def element(self, page, name, selector, control="text", sensitive=False):
        locator_type = "css"
        if selector.startswith("text="):
            locator_type, selector = "text", selector[5:]
        cache_key = (page, name)
        if cache_key not in self.elements:
            actions = {
                "input": ["INPUT", "WAIT", "ASSERT"],
                "button": ["CLICK", "WAIT", "ASSERT"],
                "element_select": ["CLICK", "SELECT", "WAIT", "ASSERT"],
                "text": ["WAIT", "ASSERT"],
            }[control]
            if sensitive:
                actions = ["INPUT"]
            self.elements[cache_key] = self.ensure(
                f"/pages/{self.pages[page]}/elements",
                "name",
                {
                    "name": name,
                    "purpose": f"领域验收：{name}",
                    "control_type": control,
                    "locator_type": locator_type,
                    "locator_value": selector,
                    "allowed_actions": actions,
                    "input_constraints": {},
                    "sensitive": sensitive,
                    "required": False,
                    "enabled": True,
                },
                unique=("locator_type", "locator_value", "control_type", "sensitive"),
                update_path="/elements",
            )
        return self.elements[cache_key]

    def state(self, page, code, path):
        return self.ensure(
            f"/pages/{self.pages[page]}/states",
            "code",
            {
                "code": code,
                "name": f"到达{page}",
                "purpose": "真实页面路径校验",
                "rule": {"match": "all", "conditions": [{"type": "url_contains", "value": path}]},
                "enabled": True,
            },
            unique=("rule", "enabled"),
            update_path="/states",
        )

    def step(self, code, target=None, *, expected_state=None, **params):
        self.steps.append(
            {
                "step_no": len(self.steps) + 1,
                "keyword_code": code,
                "element_id": target,
                "params": params,
                "expected_state_id": expected_state,
                "timeout_ms": 15000,
                "enabled": True,
            }
        )


def tid(name):
    return f'[data-testid="{name}"]'


def make_plan(plan, asset_code):
    for label, path in [
        ("登录", "/login"),
        ("维修工单", "/maintenance/order"),
        ("设备档案", "/asset/device"),
    ]:
        plan.page(label, path)

    device_ready = plan.state("设备档案", "DEMO_DEVICE_READY", "/asset/device")
    maintenance_ready = plan.state("维修工单", "DEMO_MAINTENANCE_READY", "/maintenance/order")

    def el(page, key, control="text", suffix="", scope=""):
        selector = tid(key)
        if suffix:
            # Element Plus sends non-prop attributes either to the wrapper or to the input.
            selector = f":is({selector}{suffix}, {suffix.strip()}{selector})"
        return plan.element(page, key, scope + selector, control)

    def login_ui(role):
        page = "登录"
        plan.step("OPEN", path="/login")
        user = plan.element(page, "账号", '.login-form input[placeholder="账号"]', "input", sensitive=True)
        pwd = plan.element(page, "密码", '.login-form input[placeholder="密码"]', "input", sensitive=True)
        button = plan.element(page, "登录按钮", ".login-form button.el-button--primary", "button")
        wrapper = plan.element(page, "登录后工作区", ".app-wrapper")
        plan.step("INPUT", user, value={"secret_ref": f"{role}.username"})
        plan.step("INPUT", pwd, value={"secret_ref": f"{role}.password"})
        plan.step("CLICK", button)
        plan.step("WAIT", wrapper, kind="visible")

    def logout_ui():
        page = "登录"
        avatar = plan.element(page, "账号菜单", ".avatar-container .avatar-wrapper", "button")
        logout = plan.element(page, "退出登录", "text=退出登录", "button")
        confirm = plan.element(page, "确认退出", ".el-message-box .el-button--primary", "button")
        fields = plan.element(page, "登录表单", ".login-form")
        plan.step("CLICK", avatar)
        plan.step("CLICK", logout)
        plan.step("CLICK", confirm)
        plan.step("WAIT", fields, kind="visible")

    def search_device():
        page = "设备档案"
        plan.step("OPEN", path="/asset/device")
        plan.step(
            "INPUT",
            el(page, "device-filter-asset-code", "input", " input"),
            value=asset_code,
            expected_state=device_ready,
        )
        plan.step("CLICK", el(page, "device-search", "button"))
        plan.step("ASSERT", el(page, "device-table"), kind="text_contains", expected=asset_code)

    def filter_orders():
        page = "维修工单"
        plan.step("OPEN", path="/maintenance/order")
        plan.step(
            "INPUT",
            el(page, "maintenance-filter-asset-code", "input", " input"),
            value=asset_code,
            expected_state=maintenance_ready,
        )
        plan.step("CLICK", el(page, "maintenance-search", "button"))
        plan.step("ASSERT", el(page, "maintenance-table"), kind="text_contains", expected=asset_code)

    page = "维修工单"
    search_result = el(page, "maintenance-status", scope=tid("maintenance-table") + " tbody tr:only-child ")
    action_result = el(page, "maintenance-action-result", "input", " textarea")
    action_remark = el(page, "maintenance-action-remark", "input", " textarea")
    accept_remark = el(page, "maintenance-action-acceptance-remark", "input", " textarea")
    cost = el(page, "maintenance-action-cost", "input", " input")
    action_submit = el(page, "maintenance-action-submit", "button")

    def assert_order_status(value):
        plan.step("ASSERT", search_result, kind="text_equals", expected=value)

    def action(key, next_value, fields):
        plan.step("CLICK", el(page, key, "button", scope=tid("maintenance-table") + " tbody tr:only-child "))
        for target, value in fields:
            plan.step("INPUT", target, value=value)
        plan.step("CLICK", action_submit)
        assert_order_status(next_value)

    login_ui("member")
    search_device()
    plan.step(
        "CLICK",
        el(
            "设备档案",
            "device-report-maintenance",
            "button",
            scope=tid("device-table") + " tbody tr:only-child ",
        ),
    )
    plan.step("WAIT", el(page, "maintenance-create-form"), kind="visible")
    plan.step(
        "SELECT",
        el(page, "maintenance-create-fault-level", "element_select", ' [role="combobox"]'),
        by="label",
        option="高",
    )
    description = "绝缘电阻读数漂移 ${CASE_RUN_ID}"
    plan.step("INPUT", el(page, "maintenance-create-description", "input", " textarea"), value=description)
    plan.step("CLICK", el(page, "maintenance-create-submit", "button"))
    plan.step("WAIT", el(page, "maintenance-create-form"), kind="hidden")
    filter_orders()
    assert_order_status("待处理")
    plan.step("ASSERT", el(page, "maintenance-fault-description"), kind="text_contains", expected=description)
    logout_ui()
    login_ui("manager")
    filter_orders()
    assert_order_status("待处理")
    action(
        "maintenance-start",
        "处理中",
        [(action_result, "已接单，准备检查"), (action_remark, "检查探头和连接线")],
    )
    action("maintenance-submit-acceptance", "待验收", [(action_result, "更换测试线，仍需复测")])
    action("maintenance-return", "处理中", [(accept_remark, "高量程漂移，退回复测")])
    action("maintenance-submit-acceptance", "待验收", [(action_result, "重新校准，高量程复测通过")])
    action(
        "maintenance-complete",
        "已完成",
        [
            (action_result, "重新校准，高量程复测通过"),
            (accept_remark, "量程误差合格"),
            (cost, "75"),
        ],
    )
    search_device()
    plan.step(
        "CLICK",
        el("设备档案", "device-open-archive", "button", scope=tid("device-table") + " tbody tr:only-child "),
    )
    plan.step(
        "ASSERT", el("设备档案", "device-archive-asset-code"), kind="text_contains", expected=asset_code
    )
    plan.step("ASSERT", el("设备档案", "device-archive-status"), kind="text_equals", expected="在用")
    plan.step(
        "ASSERT", el("设备档案", "device-archive-maintenance-status"), kind="text_equals", expected="已完成"
    )
    plan.step("CLICK", el("设备档案", "device-archive-maintenance-detail", "button"))
    plan.step("ASSERT", el(page, "maintenance-detail-status"), kind="text_equals", expected="已完成")
    plan.step(
        "ASSERT", el(page, "maintenance-records"), kind="text_contains", expected="高量程漂移，退回复测"
    )
    plan.step("ASSERT", el(page, "maintenance-records"), kind="text_contains", expected="量程误差合格")


def fixture_evidence(session, device_id):
    device = ruoyi("GET", f"/asset/device/{device_id}", session=session)["data"]
    orders = ruoyi(
        "GET", "/asset/maintenance/list", session=session, query={"deviceId": device_id, "pageSize": 10}
    )["rows"]
    if len(orders) != 1:
        raise RuntimeError(f"Expected one repair order, found {len(orders)}")
    order = orders[0]
    records = ruoyi("GET", f"/asset/maintenance/{order['orderId']}/records", session=session)["data"]
    transitions = [f"{r.get('fromStatus') or '-'}>{r['toStatus']}" for r in records]
    final = {
        "device_status": device["deviceStatus"],
        "order_status": order["maintenanceStatus"],
        "order_id": order["orderId"],
        "order_code": order["orderCode"],
        "record_count": len(records),
        "transitions": transitions,
        "cost": order["maintenanceCost"],
    }
    expected = [
        "->PENDING",
        "PENDING>PROCESSING",
        "PROCESSING>ACCEPTANCE",
        "ACCEPTANCE>PROCESSING",
        "PROCESSING>ACCEPTANCE",
        "ACCEPTANCE>COMPLETED",
    ]
    if final["device_status"] != "IN_USE" or final["order_status"] != "COMPLETED" or final["cost"] != 75:
        raise RuntimeError(f"Final fixture state mismatch: {final}")
    if sorted(transitions) != sorted(expected):
        raise RuntimeError(f"Fixture repair transitions mismatch: {transitions}")
    return final


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runs", type=int, default=3, choices=range(1, 11))
    parser.add_argument(
        "--isolated-fixtures",
        action="store_true",
        required=True,
        help="Confirm that ports belong to the isolated verification deployment.",
    )
    args = parser.parse_args()
    # Never use the normal target, and verify the front-end is really pointing to the fixture API.
    origin = f"http://127.0.0.1:{FRONTEND_PORT}"
    captcha = ruoyi("GET", "/captchaImage")
    if captcha.get("captchaEnabled") is not False:
        raise RuntimeError(
            "Use the existing CAPTCHA-disabled verification fixture; login policy is unchanged"
        )
    proxy = requests.get(origin + "/dev-api/captchaImage", timeout=10)
    if not proxy.ok or proxy.json().get("captchaEnabled") is not False:
        raise RuntimeError("RuoYi verification site is not ready")
    health = requests.get(BASE + "/health", timeout=10).json()["data"]
    if not all(health.get(component) for component in ("api", "database", "worker")):
        raise RuntimeError("Start the local GP-WebAutoTest Worker first")
    credentials = json.loads((LOCAL / "credentials.json").read_text(encoding="utf-8-sig"))
    session = login(credentials["asset_mgr"])
    api = Client("admin")
    project = Plan(api, None).ensure(
        "/projects",
        "name",
        {
            "name": "实验室领域答辩 · 隔离验收",
            "description": "独立领域验证数据与真实 Worker 证据",
            "enabled": True,
        },
    )
    api.call(
        "PUT",
        f"/projects/{project}/environment",
        {
            "base_url": origin,
            "allowed_origins": [origin],
            "description": "本机独立领域验证实例",
        },
    )
    for role, account in (("manager", "asset_mgr"), ("member", "lab_user01")):
        for name, field in (("username", "userName"), ("password", "password")):
            Plan(api, project).ensure(
                f"/projects/{project}/secrets",
                "name",
                {
                    "name": f"{role}.{name}",
                    "value": credentials[account][field],
                    "enabled": True,
                },
            )
    case_id = Plan(api, project).ensure(
        "/test-cases",
        "name",
        {
            "project_id": project,
            "name": "设备报修、验收退回与设备档案回查",
            "description": "使用人员报修，设备管理员处理并完成，最后回查状态和维修历史",
            "enabled": True,
        },
        list_path=f"/test-cases?project_id={project}",
    )
    output = LOCAL / f"demo-worker-{datetime.now():%Y%m%d-%H%M%S}-{uuid.uuid4().hex[:6]}.json"
    evidence = {"project_id": project, "case_id": case_id, "fixture_origin": origin, "runs": []}
    print(f"Evidence: {output}", flush=True)
    for run in range(1, args.runs + 1):
        asset_code = "AI_AUTO_TEST_" + uuid.uuid4().hex[:16]
        result = {"sequence": run, "fixture_asset_code": asset_code, "retention": "isolated_fixture_database"}
        evidence["runs"].append(result)
        try:
            device_id = prepare_device(session, asset_code)
            result["fixture_device_id"] = device_id
            plan = Plan(api, project)
            make_plan(plan, asset_code)
            api.call("PUT", f"/test-cases/{case_id}/steps", {"steps": plan.steps})
            task = api.task(project, [case_id], screenshots=True)
            task_id = task.get("task_id", task.get("id"))
            result["task_id"] = task_id
            print(f"Run {run}: submitted task {task_id}, {len(plan.steps)} steps", flush=True)
            report = api.wait(task_id, seconds=240)
            case = report["cases"][0]
            result.update(
                {
                    "task_status": report["task"]["status"],
                    "run_id": report["task"]["run_id"],
                    "case_run_id": case["case_run_id"],
                    "case_status": case["status"],
                    "duration_ms": report["summary"]["task_duration_ms"],
                    "steps": {
                        status: sum(s["status"] == status for s in case["steps"])
                        for status in ("PASS", "FAIL", "SKIPPED", "INTERRUPTED")
                    },
                    "screenshots": sum(s["screenshot_status"] == "CAPTURED" for s in case["steps"]),
                    "failures": [
                        {"step_no": s["step_no"], "keyword": s["keyword_code"], "error": s.get("error_code")}
                        for s in case["steps"]
                        if s["status"] == "FAIL"
                    ],
                }
            )
            if result["task_status"] != "COMPLETED" or case["status"] != "PASS":
                raise RuntimeError(f"Task {task_id}: {result['failures']}")
            result["business_state"] = fixture_evidence(session, device_id)
            print(f"Run {run}: PASS; task {task_id}; {result['screenshots']} screenshots", flush=True)
        finally:
            output.write_text(json.dumps(evidence, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
