"""Create reviewable RuoYi MVP-1 assets through the running authenticated HTTP API.

Uses already authorized local source credentials. Only read-only business queries.
"""

import json
import uuid

import requests

from platform_app.factory import ROOT

BASE = "http://127.0.0.1:5100/api/v1"


def main():
    session = requests.Session()
    credentials = json.loads((ROOT / ".local/credentials.json").read_text(encoding="utf-8"))["tester"]
    login = session.post(BASE + "/auth/login", json=credentials, timeout=10)
    login.raise_for_status()
    session.headers["Authorization"] = "Bearer " + login.json()["data"]["access_token"]

    def call(method, path, data=None, key=None):
        result = session.request(
            method, BASE + path, json=data, headers={"Idempotency-Key": key} if key else {}, timeout=20
        )
        if result.status_code >= 400:
            error = result.json()
            raise RuntimeError(f"{method} {path}: {error['code']} {error['message']}")
        return result.json()["data"]

    dest = ROOT / ".local/demo.json"
    if dest.exists():
        print("Existing demo assets preserved; use UI to run them again")
        return
    project = call(
        "POST",
        "/projects",
        {
            "name": "RuoYi · 登录与公告查询",
            "description": "MVP-1 真实环境验收。只读查询；包含六个关键字、状态迁移及故意失败用例。",
        },
    )
    pid = project["id"]
    call(
        "PUT",
        f"/projects/{pid}/environment",
        {
            "base_url": "http://127.0.0.1",
            "allowed_origins": ["http://127.0.0.1"],
            "description": "已核实本机 RuoYi-Vue / Vue3 3.9.2；本轮允许默认测试账号只读访问",
        },
    )
    ruoyi = json.loads((ROOT / ".local/ruoyi.json").read_text(encoding="utf-8"))
    for key, value in ruoyi.items():
        call("POST", f"/projects/{pid}/secrets", {"name": "ruoyi." + key, "value": value})
    login_page = call(
        "POST", f"/projects/{pid}/pages", {"name": "登录页", "purpose": "专用部署身份验证", "path": "/login"}
    )
    notice_page = call(
        "POST",
        f"/projects/{pid}/pages",
        {"name": "公告查询", "purpose": "只读验证公告查询及类型筛选", "path": "/system/notice"},
    )
    elements = {}

    def element(key, name, page_id, selector, control, actions, sensitive=False):
        elements[key] = call(
            "POST",
            f"/pages/{page_id}/elements",
            {
                "name": name,
                "purpose": name,
                "control_type": control,
                "locator_type": "css",
                "locator_value": selector,
                "allowed_actions": actions,
                "sensitive": sensitive,
            },
        )
        return elements[key]["id"]

    user = element(
        "username",
        "登录账号",
        login_page["id"],
        'input[placeholder="账号"]',
        "input",
        ["INPUT", "WAIT", "ASSERT"],
        True,
    )
    pwd = element(
        "password",
        "登录密码",
        login_page["id"],
        'input[placeholder="密码"]',
        "input",
        ["INPUT", "WAIT", "ASSERT"],
        True,
    )
    button = element(
        "login",
        "登录按钮",
        login_page["id"],
        ".login-form button.el-button--primary",
        "button",
        ["CLICK", "WAIT", "ASSERT"],
    )
    layout = element("layout", "登录后工作区", login_page["id"], ".app-wrapper", "text", ["WAIT", "ASSERT"])
    query = element(
        "query",
        "公告标题查询",
        notice_page["id"],
        'input[placeholder="请输入公告标题"]',
        "input",
        ["INPUT", "WAIT", "ASSERT"],
    )
    select = element(
        "select",
        "公告类型筛选",
        notice_page["id"],
        "form.el-form .el-select",
        "element_select",
        ["SELECT", "WAIT", "ASSERT"],
    )
    search = element(
        "search",
        "查询按钮",
        notice_page["id"],
        "form.el-form button.el-button--primary",
        "button",
        ["CLICK", "WAIT", "ASSERT"],
    )
    empty = element(
        "empty", "查询无匹配数据", notice_page["id"], ".el-table__empty-text", "text", ["WAIT", "ASSERT"]
    )

    def state(code, name, page, conditions):
        return call(
            "POST",
            f"/pages/{page}/states",
            {"code": code, "name": name, "purpose": name, "rule": {"match": "all", "conditions": conditions}},
        )["id"]

    ready = state(
        "LoginReady",
        "登录表单可用",
        login_page["id"],
        [{"type": "url_contains", "value": "/login"}, {"type": "element_visible", "element_id": user}],
    )
    logged = state(
        "DashboardReady",
        "登录后页面稳定",
        login_page["id"],
        [{"type": "url_contains", "value": "/index"}, {"type": "element_visible", "element_id": layout}],
    )
    query_ready = state(
        "QueryReady",
        "公告查询页可用",
        notice_page["id"],
        [
            {"type": "url_contains", "value": "/system/notice"},
            {"type": "element_visible", "element_id": query},
            {"type": "element_visible", "element_id": select},
        ],
    )
    empty_state = state(
        "QueryEmpty",
        "本次唯一查询无匹配",
        notice_page["id"],
        [{"type": "text_present", "element_id": empty, "expected_text": "暂无数据"}],
    )
    impossible = state(
        "ExpectedFailure",
        "故意不满足的状态",
        login_page["id"],
        [{"type": "url_contains", "value": "/AI_AUTO_TEST_NOT_A_REAL_PAGE"}],
    )

    def step(code, params, element_id=None, pre=None, post=None, timeout=None, enabled=True):
        return {
            "step_no": 1,
            "keyword_code": code,
            "params": params,
            "element_id": element_id,
            "precondition_state_id": pre,
            "expected_state_id": post,
            "timeout_ms": timeout,
            "enabled": enabled,
        }

    def case(name, steps):
        row = call("POST", "/test-cases", {"project_id": pid, "name": name})
        for no, item in enumerate(steps, 1):
            item["step_no"] = no
        call("PUT", f"/test-cases/{row['id']}/steps", {"steps": steps})
        return row["id"]

    passed = case(
        "01 真实登录与公告查询（预期通过）",
        [
            step("OPEN", {"path": "/login"}, post=ready),
            step("INPUT", {"value": {"secret_ref": "ruoyi.username"}}, user, pre=ready),
            step("INPUT", {"value": {"secret_ref": "ruoyi.password"}}, pwd),
            step("CLICK", {}, button, post=logged),
            step("WAIT", {"kind": "visible"}, layout),
            step("OPEN", {"path": "/system/notice"}, pre=logged, post=query_ready),
            step("INPUT", {"value": "AI_AUTO_TEST_${CASE_RUN_ID}"}, query, pre=query_ready),
            step("SELECT", {"by": "label", "option": "通知"}, select),
            step("CLICK", {}, search, post=empty_state),
            step("ASSERT", {"kind": "text_equals", "expected": "暂无数据"}, empty),
        ],
    )
    prefailed = case(
        "02 前置状态故意失败（预期 FAIL）",
        [
            step("OPEN", {"path": "/login"}, post=ready),
            step("WAIT", {"kind": "fixed", "duration_ms": 0}, pre=impossible, timeout=800),
            step("ASSERT", {"kind": "visible"}, user),
        ],
    )
    postfailed = case(
        "03 后置状态故意失败（预期 FAIL）",
        [
            step("OPEN", {"path": "/login"}, post=impossible, timeout=1500),
            step("WAIT", {"kind": "fixed", "duration_ms": 0}),
        ],
    )
    task = call(
        "POST", "/tasks", {"project_id": pid, "case_ids": [passed, prefailed, postfailed]}, str(uuid.uuid4())
    )
    submitted = call("POST", f"/tasks/{task['id']}/submit", {})
    info = {
        "project_id": pid,
        "case_ids": [passed, prefailed, postfailed],
        "task_id": submitted["id"],
        "elements": {k: v["id"] for k, v in elements.items()},
    }
    dest.write_text(json.dumps(info, ensure_ascii=False, indent=2), encoding="utf-8")
    print(
        f"Created real RuoYi configuration through HTTP: project={pid}, task={submitted['id']}, three independent cases; no business writes"
    )


if __name__ == "__main__":
    main()
