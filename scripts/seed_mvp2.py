"""Configure the explicitly authorized notice acceptance chain; browsers run in Worker."""

import copy
import json

from platform_app.factory import ROOT
from .mvp2_client import Client

MANIFEST = ROOT / ".local/mvp2.json"


def main():
    if MANIFEST.exists():
        print("MVP-2 assets already exist; preserved. Run scripts.verify_mvp2 to execute again.")
        return
    client = Client()
    call = client.call
    project = call(
        "POST",
        "/projects",
        {
            "name": "RuoYi · MVP-2 六类业务与定位诊断",
            "description": "明确授权：仅通过页面操作本次 AI_AUTO_TEST_ 前缀的专用公告，独立登录、唯一数据、精确清理。",
        },
    )
    pid = project["id"]
    call(
        "PUT",
        f"/projects/{pid}/environment",
        {
            "base_url": "http://127.0.0.1",
            "allowed_origins": ["http://127.0.0.1"],
            "description": "本机 RuoYi-Vue/Vue3 3.9.2；专用公告验收授权见 DECISIONS.md",
        },
    )
    ruoyi = json.loads((ROOT / ".local/ruoyi.json").read_text(encoding="utf-8"))
    for key, value in ruoyi.items():
        call("POST", f"/projects/{pid}/secrets", {"name": f"ruoyi.{key}", "value": value})
    login_page = call("POST", f"/projects/{pid}/pages", {"name": "登录", "path": "/login"})["id"]
    notice_page = call("POST", f"/projects/{pid}/pages", {"name": "通知公告", "path": "/system/notice"})["id"]
    elements = {}

    def element(key, name, selector, control="text", actions=None, sensitive=False, page=None, kind="css"):
        elements[key] = call(
            "POST",
            f"/pages/{page or notice_page}/elements",
            {
                "name": name,
                "purpose": name,
                "control_type": control,
                "locator_type": kind,
                "locator_value": selector,
                "allowed_actions": actions or ["WAIT", "ASSERT", "CLICK"],
                "sensitive": sensitive,
            },
        )["id"]
        return elements[key]

    user = element(
        "username",
        "登录账号",
        'input[placeholder="账号"]',
        "input",
        ["INPUT", "WAIT", "ASSERT"],
        True,
        login_page,
    )
    password = element(
        "password",
        "登录密码",
        'input[placeholder="密码"]',
        "input",
        ["INPUT", "WAIT", "ASSERT"],
        True,
        login_page,
    )
    login = element("login", "登录按钮", ".login-form button.el-button--primary", "button", page=login_page)
    layout = element("layout", "登录后工作区", ".app-wrapper", page=login_page)
    query = element(
        "query",
        "公告标题查询",
        '.app-main form input[placeholder="请输入公告标题"]',
        "input",
        ["INPUT", "WAIT", "ASSERT"],
    )
    search = element("search", "搜索公告", ".app-main form button.el-button--primary", "button")
    add = element(
        "add",
        "新增公告",
        "//section[contains(@class,'app-main')]//button[normalize-space(.)='新增']",
        "button",
        kind="xpath",
    )
    dialog = element("dialog", "公告表单", ".el-dialog")
    title = element(
        "title",
        "表单公告标题",
        '.el-dialog input[placeholder="请输入公告标题"]',
        "input",
        ["INPUT", "WAIT", "ASSERT"],
    )
    notice_type = element(
        "type", "表单公告类型", ".el-dialog .el-select", "element_select", ["SELECT", "WAIT", "ASSERT"]
    )
    content = element(
        "content",
        "公告内容",
        ".el-dialog .ql-editor[contenteditable=true]",
        "textarea",
        ["INPUT", "WAIT", "ASSERT"],
    )
    submit = element(
        "submit", "确定保存公告", ".el-dialog .dialog-footer button.el-button--primary", "button"
    )
    validation = element(
        "validation",
        "公告标题必填提示",
        '.el-dialog .el-form-item:has(input[placeholder="请输入公告标题"]) .el-form-item__error',
    )
    row_title = element(
        "row_title", "唯一查询结果公告标题", ".app-main .el-table__body-wrapper tbody tr a.link-type"
    )
    row = element("row", "唯一查询结果行", ".app-main .el-table__body-wrapper tbody tr")
    edit = element(
        "edit",
        "修改唯一测试公告",
        "//section[contains(@class,'app-main')]//div[contains(@class,'el-table__body-wrapper')]//tbody/tr//button[normalize-space(.)='修改']",
        "button",
        kind="xpath",
    )
    delete = element(
        "delete",
        "删除唯一测试公告",
        "//section[contains(@class,'app-main')]//div[contains(@class,'el-table__body-wrapper')]//tbody/tr//button[normalize-space(.)='删除']",
        "button",
        kind="xpath",
    )
    confirmation = element("confirmation", "精确删除确认", ".el-message-box__message")
    confirm = element("confirm", "确认删除测试公告", ".el-message-box button.el-button--primary", "button")
    empty = element("empty", "查询无数据", ".app-main .el-table__empty-text")
    element("loading", "查询数据加载中", ".app-main .el-table .el-loading-mask")
    element("missing", "故意不存在的诊断目标", "#AI_AUTO_TEST_LOCATOR_MISSING")
    element("multiple", "故意多匹配的诊断目标", ".app-main form input")

    def state(code, name, conditions, page=notice_page):
        return call(
            "POST",
            f"/pages/{page}/states",
            {"code": code, "name": name, "purpose": name, "rule": {"match": "all", "conditions": conditions}},
        )["id"]

    ready = state(
        "LoginReady",
        "登录表单就绪",
        [{"type": "url_contains", "value": "/login"}, {"type": "element_visible", "element_id": user}],
        login_page,
    )
    logged = state(
        "Logged",
        "成功登录工作区",
        [{"type": "url_contains", "value": "/index"}, {"type": "element_visible", "element_id": layout}],
        login_page,
    )
    query_ready = state(
        "QueryReady",
        "通知公告查询就绪",
        [
            {"type": "url_contains", "value": "/system/notice"},
            {"type": "element_visible", "element_id": query},
        ],
    )
    form_open = state(
        "FormOpen",
        "公告表单可见",
        [{"type": "element_visible", "element_id": dialog}, {"type": "element_visible", "element_id": title}],
    )
    form_closed = state("FormClosed", "公告表单已关闭", [{"type": "element_hidden", "element_id": dialog}])
    invalid = state(
        "RequiredRejected",
        "必填校验阻止提交",
        [
            {"type": "text_present", "element_id": validation, "expected_text": "公告标题不能为空"},
            {"type": "element_visible", "element_id": dialog},
        ],
    )
    empty_state = state(
        "NoData",
        "本次查询无数据",
        [{"type": "text_present", "element_id": empty, "expected_text": "暂无数据"}],
    )
    title_template = "AI_AUTO_TEST_${CASE_RUN_ID}"
    edited = title_template + "_EDIT"

    def step(code, params, eid=None, pre=None, post=None, timeout=None):
        return {
            "step_no": 1,
            "keyword_code": code,
            "params": params,
            "element_id": eid,
            "precondition_state_id": pre,
            "expected_state_id": post,
            "timeout_ms": timeout,
        }

    def assertion(eid, value, kind="text_equals"):
        return step("ASSERT", {"kind": kind, "expected": value}, eid)

    login_steps = [
        step("OPEN", {"path": "/login"}, post=ready),
        step("INPUT", {"value": {"secret_ref": "ruoyi.username"}}, user, pre=ready),
        step("INPUT", {"value": {"secret_ref": "ruoyi.password"}}, password),
        step("CLICK", {}, login, post=logged),
        step("WAIT", {"kind": "visible"}, layout),
        step("OPEN", {"path": "/system/notice"}, pre=logged, post=query_ready),
    ]
    chain = login_steps + [
        step("INPUT", {"value": title_template}, query),
        step("CLICK", {}, search, post=empty_state),
        step("CLICK", {}, add, pre=query_ready, post=form_open),
        step("CLICK", {}, submit, pre=form_open, post=invalid),
        assertion(validation, "公告标题不能为空"),
        step("INPUT", {"value": title_template}, title),
        step("SELECT", {"by": "label", "option": "通知"}, notice_type),
        step("INPUT", {"value": "AI_AUTO_TEST_本次专用内容_${CASE_RUN_ID}"}, content),
        step("CLICK", {}, submit, pre=form_open, post=form_closed),
        assertion(row_title, title_template),
        step("INPUT", {"value": title_template}, query),
        step("CLICK", {}, search),
        assertion(row_title, title_template),
        assertion(row, "通知", "text_contains"),
        step("CLICK", {}, edit, post=form_open),
        assertion(title, title_template, "value_equals"),
        step("INPUT", {"value": edited}, title),
        step("INPUT", {"value": "AI_AUTO_TEST_修改后内容_${CASE_RUN_ID}"}, content),
        step("CLICK", {}, submit, post=form_closed),
        assertion(row_title, edited),
        step("INPUT", {"value": edited}, query),
        step("CLICK", {}, search),
        assertion(row_title, edited),
        step("CLICK", {}, delete),
        assertion(confirmation, "是否确认删除公告编号为", "text_contains"),
        step("CLICK", {}, confirm),
        assertion(empty, "暂无数据"),
        step("INPUT", {"value": title_template}, query),
        step("CLICK", {}, search, post=empty_state),
        assertion(empty, "暂无数据"),
    ]

    def case(name, steps):
        cid = call("POST", "/test-cases", {"project_id": pid, "name": name})["id"]
        steps = copy.deepcopy(steps)
        for no, item in enumerate(steps, 1):
            item["step_no"] = no
        call("PUT", f"/test-cases/{cid}/steps", {"steps": steps})
        return cid

    full_case = case("六类业务：登录、查询、新增、修改、删除与必填校验", chain)
    preparation = case("诊断准备：独立登录并打开通知公告（只读）", login_steps)
    preparation_failed = case(
        "诊断准备故意失败：登录页断言未出现元素",
        [
            step("OPEN", {"path": "/login"}, post=ready),
            step("ASSERT", {"kind": "visible"}, elements["missing"], timeout=600),
        ],
    )
    manifest = {
        "project_id": pid,
        "case_id": full_case,
        "preparation_case_id": preparation,
        "preparation_failed_case_id": preparation_failed,
        "elements": elements,
        "notice_page_id": notice_page,
        "login_steps": login_steps,
        "step_count": len(chain),
        "title_template": title_template,
        "authorization": "2026-11-02 explicit approval for dedicated notice data via UI only",
    }
    MANIFEST.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    print(
        f"MVP-2 assets configured: project={pid}, business_case={full_case}, {len(chain)} steps; no business writes yet"
    )


if __name__ == "__main__":
    main()
