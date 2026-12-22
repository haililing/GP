"""Create the complete current RuoYi domain UI test suite in GP-WebAutoTest.

This is configuration-only: it creates/updates platform pages, elements, states,
secrets, and test cases. It does not submit a task or mutate RuoYi business data.
It is safe to re-run against the same platform database.
"""

from __future__ import annotations

import json
from pathlib import Path

from scripts.mvp2_client import Client
from scripts.verify_ruoyi_demo import Plan

ROOT = Path(__file__).resolve().parents[1]
PLATFORM = "http://127.0.0.1:5100"
ORIGIN = "http://127.0.0.1:18080"
PROJECT_NAME = "高校实验室资产与维修平台 · 全业务UI测试"


def ensure_project(api: Client) -> int:
    rows = api.all("/projects")
    for row in rows:
        if row["name"] == PROJECT_NAME:
            project = row["id"]
            break
    else:
        project = api.call(
            "POST",
            "/projects",
            {
                "name": PROJECT_NAME,
                "description": "覆盖高校实验室资产业务现有全部领域页面的 UI 测试配置",
                "enabled": True,
            },
        )["id"]
    api.call(
        "PUT",
        f"/projects/{project}/environment",
        {
            "base_url": ORIGIN,
            "allowed_origins": [ORIGIN],
            "description": "本机 RuoYi 领域演示实例；页面 UI 执行由独立 Worker 完成",
        },
    )
    return project


def ensure_secret(api: Client, project: int, name: str, value: str) -> None:
    current = api.call("GET", f"/projects/{project}/secrets?page=1&page_size=100")["items"]
    if any(row["name"] == name and row.get("enabled") for row in current):
        return
    api.call(
        "POST",
        f"/projects/{project}/secrets",
        {"name": name, "value": value, "enabled": True},
    )


def load_ruoyi_credentials() -> dict:
    return json.loads((ROOT / ".local/ruoyi-domain-runtime/credentials.json").read_text(encoding="utf-8-sig"))


def configure_case(api: Client, project: int, name: str, description: str, build) -> int:
    plan = Plan(api, project)
    build(plan)
    rows = api.call("GET", f"/test-cases?project_id={project}&page=1&page_size=100")["items"]
    hit = next((row for row in rows if row["name"] == name), None)
    if hit:
        case_id = hit["id"]
    else:
        case_id = api.call(
            "POST",
            "/test-cases",
            {"project_id": project, "name": name, "description": description, "enabled": True},
        )["id"]
    if not plan.steps:
        raise RuntimeError(f"No steps generated for {name}")
    api.call("PUT", f"/test-cases/{case_id}/steps", {"steps": plan.steps})
    return case_id


STATE_CODES = {
    "工作台": "DASHBOARD",
    "普通用户工作台": "MEMBER_DASHBOARD",
    "设备台账": "DEVICE",
    "设备借用": "LOAN",
    "设备归还": "RETURN",
    "维修工单": "MAINTENANCE",
    "维修记录": "MAINTENANCE_RECORD",
    "实验室管理": "LAB",
    "设备类别": "CATEGORY",
    "使用部门": "DEPARTMENT",
}


def page(plan: Plan, key: str, path: str, root_hook: str, root_selector: str | None = None):
    plan.page(key, path)
    state = plan.state(key, f"ALL_UI_{STATE_CODES[key]}_READY", path)
    root_selector = root_selector or f'[data-testid="{root_hook}"]'
    root = plan.element(key, root_hook, root_selector)
    return state, root


def login(plan: Plan, role: str):
    plan.page("登录", "/login")
    user = plan.element("登录", "登录账号", '.login-form input[placeholder="账号"]', "input", True)
    password = plan.element("登录", "登录密码", '.login-form input[placeholder="密码"]', "input", True)
    submit = plan.element("登录", "登录按钮", ".login-form button.el-button--primary", "button")
    workspace = plan.element("登录", "登录后工作区", ".app-wrapper")
    plan.step("OPEN", path="/login")
    plan.step("INPUT", user, value={"secret_ref": f"{role}.username"})
    plan.step("INPUT", password, value={"secret_ref": f"{role}.password"})
    plan.step("CLICK", submit)
    plan.step("WAIT", workspace, kind="visible")


def input_hook(plan: Plan, page_name: str, hook: str):
    return plan.element(
        page_name, hook, f':is([data-testid="{hook}"] input, input[data-testid="{hook}"])', "input"
    )


def textarea_hook(plan: Plan, page_name: str, hook: str):
    return plan.element(
        page_name, hook, f':is([data-testid="{hook}"] textarea, textarea[data-testid="{hook}"])', "input"
    )


def select_hook(plan: Plan, page_name: str, hook: str):
    return plan.element(page_name, hook, f'[data-testid="{hook}"]', "element_select")


def button_hook(plan: Plan, page_name: str, hook: str, scope: str = ""):
    selector = f'[data-testid="{hook}"]'
    return plan.element(page_name, hook, scope + selector, "button")


def dashboard_case(plan: Plan):
    login(plan, "manager")
    state, root = page(plan, "工作台", "/index", "asset-dashboard")
    plan.step("OPEN", path="/index")
    plan.step("WAIT", root, kind="visible", expected_state=state)
    plan.step(
        "ASSERT",
        plan.element("工作台", "角色标题", '[data-testid="dashboard-role-title"]'),
        kind="text_equals",
        expected="管理工作台",
    )
    plan.step(
        "ASSERT",
        plan.element("工作台", "设备统计标题", '[data-testid="asset-dashboard"]'),
        kind="text_contains",
        expected="设备总数",
    )
    plan.step("CLICK", button_hook(plan, "工作台", "dashboard-link-devices"))


def device_case(plan: Plan):
    login(plan, "manager")
    state, root = page(plan, "设备台账", "/asset/device", "device-page")
    plan.step("OPEN", path="/asset/device")
    plan.step("WAIT", root, kind="visible", expected_state=state)
    code = input_hook(plan, "设备台账", "device-filter-asset-code")
    plan.step("INPUT", code, value="DEMO_DEV_CAMPUS_POWER_BENCH")
    plan.step("CLICK", button_hook(plan, "设备台账", "device-search"))
    plan.step(
        "ASSERT",
        plan.element("设备台账", "设备查询结果", '[data-testid="device-table"]'),
        kind="text_contains",
        expected="DEMO_DEV_CAMPUS_POWER_BENCH",
    )
    row = '[data-testid="device-table"] tbody tr:only-child '
    plan.step(
        "ASSERT",
        plan.element("设备台账", "设备状态", row + '[data-testid="device-status"]'),
        kind="text_contains",
        expected="维修中",
    )
    plan.step("CLICK", button_hook(plan, "设备台账", "device-open-archive", row))
    plan.step(
        "ASSERT",
        plan.element("设备台账", "档案资产编号", '[data-testid="device-archive-asset-code"]'),
        kind="text_equals",
        expected="DEMO_DEV_CAMPUS_POWER_BENCH",
    )
    plan.step("CLICK", button_hook(plan, "设备台账", "device-archive-close"))


def loan_case(plan: Plan):
    login(plan, "manager")
    state, root = page(plan, "设备借用", "/asset/loan", "loan-page")
    plan.step("OPEN", path="/asset/loan")
    plan.step("WAIT", root, kind="visible", expected_state=state)
    code = input_hook(plan, "设备借用", "loan-filter-code")
    plan.step("INPUT", code, value="DEMO_LOAN_CAMPUS_POWER_BENCH_RETURNED")
    plan.step("CLICK", button_hook(plan, "设备借用", "loan-search"))
    row = '[data-testid="loan-table"] tbody tr:only-child '
    plan.step(
        "ASSERT",
        plan.element("设备借用", "借用查询结果", '[data-testid="loan-table"]'),
        kind="text_contains",
        expected="DEMO_LOAN_CAMPUS_POWER_BENCH_RETURNED",
    )
    plan.step(
        "ASSERT",
        plan.element("设备借用", "借用状态", row + '[data-testid="loan-status"]'),
        kind="text_equals",
        expected="已归还",
    )
    plan.step("CLICK", button_hook(plan, "设备借用", "loan-open-detail", row))
    plan.step(
        "ASSERT",
        plan.element("设备借用", "借用详情单号", '[data-testid="loan-detail-code"]'),
        kind="text_equals",
        expected="DEMO_LOAN_CAMPUS_POWER_BENCH_RETURNED",
    )
    plan.step("CLICK", button_hook(plan, "设备借用", "loan-detail-close"))


def return_case(plan: Plan):
    login(plan, "manager")
    state, root = page(plan, "设备归还", "/asset/return", "loan-return-page")
    plan.step("OPEN", path="/asset/return")
    plan.step("WAIT", root, kind="visible", expected_state=state)
    plan.step(
        "ASSERT",
        plan.element("设备归还", "归还列表", '[data-testid="loan-table"]'),
        kind="text_contains",
        expected="借用",
    )
    plan.step("CLICK", button_hook(plan, "设备归还", "loan-search"))


def maintenance_case(plan: Plan):
    login(plan, "manager")
    state, root = page(plan, "维修工单", "/maintenance/order", "maintenance-page")
    plan.step("OPEN", path="/maintenance/order")
    plan.step("WAIT", root, kind="visible", expected_state=state)
    code = input_hook(plan, "维修工单", "maintenance-filter-asset-code")
    plan.step("INPUT", code, value="DEMO_DEV_CAMPUS_POWER_BENCH")
    plan.step("CLICK", button_hook(plan, "维修工单", "maintenance-search"))
    row = '[data-testid="maintenance-table"] tbody tr:only-child '
    plan.step(
        "ASSERT",
        plan.element("维修工单", "维修查询结果", '[data-testid="maintenance-table"]'),
        kind="text_contains",
        expected="DEMO_ORDER_CAMPUS_POWER_BENCH",
    )
    plan.step(
        "ASSERT",
        plan.element("维修工单", "维修状态", row + '[data-testid="maintenance-status"]'),
        kind="text_equals",
        expected="待验收",
    )
    plan.step("CLICK", button_hook(plan, "维修工单", "maintenance-open-detail", row))
    plan.step(
        "ASSERT",
        plan.element("维修工单", "维修详情状态", '[data-testid="maintenance-detail-status"]'),
        kind="text_equals",
        expected="待验收",
    )
    plan.step("CLICK", button_hook(plan, "维修工单", "maintenance-detail-close"))
    plan.step("CLICK", button_hook(plan, "维修工单", "maintenance-open-records", row))
    plan.step(
        "ASSERT",
        plan.element("维修工单", "维修记录面板", '[data-testid="maintenance-records"]'),
        kind="text_contains",
        expected="处理",
    )


def maintenance_record_case(plan: Plan):
    login(plan, "manager")
    state, root = page(plan, "维修记录", "/maintenance/record", "maintenance-record-page")
    plan.step("OPEN", path="/maintenance/record")
    plan.step("WAIT", root, kind="visible", expected_state=state)
    code = input_hook(plan, "维修记录", "maintenance-filter-order-code")
    plan.step("INPUT", code, value="DEMO_ORDER_CAMPUS_POWER_BENCH")
    plan.step("CLICK", button_hook(plan, "维修记录", "maintenance-search"))
    plan.step(
        "ASSERT",
        plan.element("维修记录", "维修记录列表", '[data-testid="maintenance-table"]'),
        kind="text_contains",
        expected="DEMO_ORDER_CAMPUS_POWER_BENCH",
    )
    row = '[data-testid="maintenance-table"] tbody tr:only-child '
    plan.step("CLICK", button_hook(plan, "维修记录", "maintenance-open-records", row))
    plan.step(
        "ASSERT",
        plan.element("维修记录", "维修记录详情", '[data-testid="maintenance-records"]'),
        kind="text_contains",
        expected="提交验收",
    )


def lab_case(plan: Plan):
    login(plan, "manager")
    state, root = page(plan, "实验室管理", "/basic/lab", "lab-page")
    plan.step("OPEN", path="/basic/lab")
    plan.step("WAIT", root, kind="visible", expected_state=state)
    plan.step("INPUT", input_hook(plan, "实验室管理", "lab-filter-code"), value="DEMO_LAB_CAMPUS_ELECTRONICS")
    plan.step("CLICK", button_hook(plan, "实验室管理", "lab-search"))
    plan.step(
        "ASSERT",
        plan.element("实验室管理", "实验室列表", '[data-testid="lab-table"]'),
        kind="text_contains",
        expected="DEMO_LAB_CAMPUS_ELECTRONICS",
    )
    plan.step(
        "CLICK", button_hook(plan, "实验室管理", "lab-edit", '[data-testid="lab-table"] tbody tr:only-child ')
    )
    plan.step(
        "ASSERT",
        plan.element("实验室管理", "实验室表单", '[data-testid="lab-form"]'),
        kind="text_contains",
        expected="实验室编码",
    )


def category_case(plan: Plan):
    login(plan, "manager")
    state, root = page(plan, "设备类别", "/basic/category", "类别页面", ".app-container")
    plan.step("OPEN", path="/basic/category")
    plan.step("WAIT", root, kind="visible", expected_state=state)
    category_code = plan.element("设备类别", "类别编码筛选", 'input[placeholder="请输入类别编码"]', "input")
    search = plan.element("设备类别", "类别搜索", "text=搜索", "button")
    plan.step("INPUT", category_code, value="DEMO_CAT_CAMPUS_ELECTRICAL")
    plan.step("CLICK", search)
    plan.step(
        "ASSERT",
        plan.element("设备类别", "类别列表", ".el-table"),
        kind="text_contains",
        expected="DEMO_CAT_CAMPUS_ELECTRICAL",
    )


def department_case(plan: Plan):
    login(plan, "manager")
    state, root = page(plan, "使用部门", "/basic/dept", "部门页面", ".app-container")
    plan.step("OPEN", path="/basic/dept")
    plan.step("WAIT", root, kind="visible", expected_state=state)
    plan.step(
        "ASSERT", plan.element("使用部门", "部门列表", ".el-table"), kind="text_contains", expected="研发部门"
    )


def member_permission_case(plan: Plan):
    login(plan, "member")
    state, root = page(plan, "普通用户工作台", "/index", "asset-dashboard")
    plan.step("OPEN", path="/index")
    plan.step("WAIT", root, kind="visible", expected_state=state)
    plan.step(
        "ASSERT",
        plan.element("普通用户工作台", "角色标题", '[data-testid="dashboard-role-title"]'),
        kind="text_equals",
        expected="我的工作台",
    )
    plan.step("OPEN", path="/asset/device")
    hidden = plan.element("普通用户工作台", "设备新增按钮", '[data-testid="device-create"]', "button")
    plan.step("ASSERT", hidden, kind="hidden")


def main():
    api = Client("admin")
    creds = load_ruoyi_credentials()
    project = ensure_project(api)
    ensure_secret(api, project, "manager.username", creds["asset_mgr"]["userName"])
    ensure_secret(api, project, "manager.password", creds["asset_mgr"]["password"])
    ensure_secret(api, project, "member.username", creds["lab_user01"]["userName"])
    ensure_secret(api, project, "member.password", creds["lab_user01"]["password"])
    cases = [
        ("工作台登录与统计", "登录、角色工作台、统计卡片和导航入口", dashboard_case),
        ("设备台账查询与设备档案", "设备筛选、状态、设备档案及历史入口", device_case),
        ("设备借用查询与借用详情", "借用筛选、状态及借用详情", loan_case),
        ("设备归还页面", "归还页面加载、列表和查询入口", return_case),
        ("维修工单查询与维修详情", "维修筛选、状态、工单详情和处理记录", maintenance_case),
        ("维修记录查询", "维修记录页面筛选和记录详情", maintenance_record_case),
        ("实验室管理页面", "实验室查询与编辑表单入口", lab_case),
        ("设备类别页面", "设备类别查询与列表", category_case),
        ("使用部门只读页面", "使用部门列表加载与展示", department_case),
        ("普通使用人员权限页面", "普通用户工作台及设备管理入口隐藏", member_permission_case),
    ]
    result = []
    for name, description, builder in cases:
        case_id = configure_case(api, project, name, description, builder)
        result.append({"name": name, "case_id": case_id})
    print(
        json.dumps(
            {"project_id": project, "project_name": PROJECT_NAME, "cases": result},
            ensure_ascii=False,
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
