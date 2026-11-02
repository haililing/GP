"""Read-only help shipped with executable schemas; management cannot change these rules."""

HELP = {
    "OPEN": {
        "parameters": ["path：项目内路径，默认 /；允许白名单运行变量。解析后再次检查精确 origin。"],
        "elements": "不引用元素。",
        "success": "导航完成且地址在允许来源内；若需要证明登录或业务结果，配置后置状态。",
        "errors": [
            "ORIGIN_NOT_ALLOWED：路径或跳转越界",
            "STEP_TIMEOUT / TASK_TIMEOUT：预算耗尽",
            "ACTION_TIMEOUT / BROWSER_ACTION_ERROR：页面无法打开或浏览器调用失败",
        ],
        "examples": [{"path": "/login"}],
    },
    "CLICK": {
        "parameters": ["params 必须为空对象 {}。"],
        "elements": "引用允许 CLICK 的启用元素；必须唯一、可见、可操作。",
        "success": "在剩余预算内点击成功，且已配置的后置状态成立；多匹配不得任取。",
        "errors": [
            "ELEMENT_NOT_FOUND / ELEMENT_NOT_VISIBLE",
            "LOCATOR_NOT_UNIQUE",
            "ELEMENT_NOT_ACTIONABLE",
            "STEP_TIMEOUT",
        ],
        "examples": [{}],
    },
    "INPUT": {
        "parameters": [
            "value 为普通字符串或仅含 secret_ref 的对象；先清空再填入。",
            "敏感元素必须使用同项目启用凭据引用；秘密不能拼接普通字符串或用于明文断言。",
        ],
        "elements": "允许 INPUT 的 input / textarea（含已适配可编辑区）；校验长度等输入约束。",
        "success": "唯一可编辑目标填入成功并满足后置状态；敏感值不进入日志或快照。",
        "errors": [
            "CREDENTIAL_UNAVAILABLE",
            "ELEMENT_NOT_ACTIONABLE",
            "LOCATOR_NOT_UNIQUE",
            "VALIDATION_ERROR：输入约束或安全参数不合法",
        ],
        "examples": [{"value": "AI_AUTO_TEST_${CASE_RUN_ID}"}, {"value": {"secret_ref": "ruoyi.password"}}],
    },
    "WAIT": {
        "parameters": [
            "fixed：duration_ms 0–10000，无元素。",
            "visible / hidden：必须元素，无其他分支参数。",
            "url_contains：expected 字符串，无元素。",
            "load_state：state 仅 domcontentloaded / load，无元素。",
        ],
        "elements": "仅 visible / hidden 引用允许 WAIT 的元素。hidden：0个或唯一且不可见；多匹配仍失败。",
        "success": "条件在剩余预算内成立；前置、等待及后置共用一个步骤预算。",
        "errors": [
            "WAIT_TIMEOUT / ACTION_TIMEOUT / TASK_TIMEOUT",
            "LOCATOR_NOT_UNIQUE",
            "ORIGIN_NOT_ALLOWED",
        ],
        "examples": [
            {"kind": "fixed", "duration_ms": 500},
            {"kind": "visible"},
            {"kind": "url_contains", "expected": "/system/notice"},
            {"kind": "load_state", "state": "domcontentloaded"},
        ],
    },
    "SELECT": {
        "parameters": [
            "by 为 label 或 value；option 为非空字符串，可使用运行变量。",
            "Element Plus 只支持 label；原生 select 支持 label/value。",
        ],
        "elements": "允许 SELECT 的 native_select / element_select。Element Plus 仅在当前控件 aria-controls 关联面板内选唯一选项。",
        "success": "唯一选项选择成功并验证实际选中值/名称；不承诺任意第三方下拉控件。",
        "errors": [
            "OPTION_NOT_FOUND",
            "LOCATOR_NOT_UNIQUE",
            "SELECT_FAILED",
            "UNSUPPORTED_CONTROL",
            "ACTION_TIMEOUT",
        ],
        "examples": [{"by": "label", "option": "通知"}, {"by": "value", "option": "1"}],
    },
    "ASSERT": {
        "parameters": [
            "kind：visible、hidden、text_equals、text_contains、value_equals、url_contains。",
            "文本/值/URL分支必须expected；visible/hidden禁止expected；url_contains不引用元素。",
            "文本去两端空白、连续空白折叠为一个空格，区分大小写；value_equals比较完整值。",
        ],
        "elements": "除 url_contains 外引用允许 ASSERT 的元素；敏感元素不能明文文本/值断言。",
        "success": "可重试判断在剩余预算内成立；记录实际、期望与前后状态实测。",
        "errors": [
            "ASSERTION_FAILED",
            "LOCATOR_NOT_UNIQUE",
            "PRECONDITION_FAILED / POSTCONDITION_FAILED",
            "STEP_TIMEOUT / TASK_TIMEOUT",
        ],
        "examples": [
            {"kind": "visible"},
            {"kind": "hidden"},
            {"kind": "text_equals", "expected": "AI_AUTO_TEST_${CASE_RUN_ID}"},
            {"kind": "url_contains", "expected": "/system/notice"},
        ],
    },
}


def keyword_view(row):
    from .contracts import KEYWORD_SCHEMAS
    from .models import public

    return {**public(row), "schema": KEYWORD_SCHEMAS[row.code], "help": HELP[row.code]}
