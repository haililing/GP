import copy
import json
import re
from urllib.parse import urljoin, urlsplit

import cssselect2
import jsonschema
import regex
from lxml import etree

from .contracts import KEYWORD_SCHEMAS, RULE_SCHEMA, StepInput
from .errors import AppError
from .models import Element, EnvironmentConfig, Keyword, Page, PageState, SecretConfig, db, public
from .security import decrypt_secret

VARIABLES = {"TASK_ID", "RUN_ID", "CASE_RUN_ID"}
PLACEHOLDER = re.compile(r"(?<!\$)\$\{([^{}]*)\}")


def fail(message):
    raise AppError("VALIDATION_ERROR", message)


def check_schema(value, schema):
    try:
        jsonschema.Draft202012Validator(schema).validate(value)
    except jsonschema.ValidationError:
        fail("参数分支、必填字段或未知字段不符合 Schema")


def origin(url):
    try:
        p = urlsplit(url)
        if p.scheme not in {"http", "https"} or not p.hostname or p.username or p.password:
            fail("仅允许明确的 http/https 地址且不得包含账号信息")
        port = p.port or (443 if p.scheme == "https" else 80)
        return f"{p.scheme}://{p.hostname.lower()}:{port}"
    except ValueError:
        fail("URL 端口或格式不合法")


def validate_environment(data):
    allowed = []
    for item in data["allowed_origins"]:
        parsed = urlsplit(item)
        if parsed.path not in {"", "/"} or parsed.query or parsed.fragment:
            fail("allowed_origins 只能包含来源，不能含路径、查询或片段")
        if parsed.hostname not in {"127.0.0.1", "localhost", "::1"}:
            fail("本轮仅授权本机测试来源")
        allowed.append(origin(item))
    if origin(data["base_url"]) not in allowed:
        fail("base_url 必须属于允许来源")
    if len(allowed) != len(set(allowed)):
        fail("允许来源不能重复")
    data["allowed_origins"] = allowed
    if urlsplit(data["base_url"]).query or urlsplit(data["base_url"]).fragment:
        fail("base_url 不得包含查询或片段")


def allowed_url(value, env):
    url = urljoin(env["base_url"], value)
    if origin(url) not in env["allowed_origins"]:
        raise AppError("ORIGIN_NOT_ALLOWED", "导航目标超出项目允许来源")
    # URL credentials, sensitive query data and fragment tokens must never become configuration/evidence.
    if urlsplit(url).query or urlsplit(url).fragment:
        fail("MVP-1 导航路径不得包含查询或片段；通过页面控件输入查询条件")
    return url


def variables(value, mapping=None):
    if isinstance(value, str):
        for name in PLACEHOLDER.findall(value):
            if name not in VARIABLES:
                fail("包含未知或表达式形式的运行占位符")
        if mapping is None:
            return value
        return PLACEHOLDER.sub(lambda m: str(mapping[m[1]]), value).replace("$${", "${")
    if isinstance(value, dict):
        return {k: variables(v, mapping) for k, v in value.items()}
    if isinstance(value, list):
        return [variables(v, mapping) for v in value]
    return value


def validate_element(data):
    if not data["locator_value"].strip():
        fail("定位值不能为空白")
    try:
        if data["locator_type"] == "css":
            cssselect2.compile_selector_list(data["locator_value"])
        if data["locator_type"] == "xpath":
            etree.XPath(data["locator_value"])
    except Exception:
        fail("CSS 或 XPath 定位语法不合法；CSS 请使用标准选择器")
    permitted = {"CLICK", "WAIT", "ASSERT"}
    control = data["control_type"]
    if control in {"input", "textarea"}:
        permitted.add("INPUT")
    if control in {"native_select", "element_select"}:
        permitted.add("SELECT")
    if not set(data["allowed_actions"]) <= permitted or len(set(data["allowed_actions"])) != len(
        data["allowed_actions"]
    ):
        fail("允许操作与控件类型不符或存在重复")
    cons = data["input_constraints"]
    if set(cons) - {"min_length", "max_length", "pattern"}:
        fail("输入约束只支持 min_length、max_length、pattern")
    for key in ["min_length", "max_length"]:
        if key in cons and (type(cons[key]) is not int or not 0 <= cons[key] <= 4096):
            fail("长度约束必须为 0–4096 的整数")
    if cons.get("min_length", 0) > cons.get("max_length", 4096):
        fail("最小长度不能超过最大长度")
    if "pattern" in cons:
        validate_regex(cons["pattern"])


def validate_regex(value):
    if not isinstance(value, str) or not 1 <= len(value) <= 256:
        fail("正则长度必须为 1–256")
    if "${" in value:
        fail("正则不支持运行变量；请使用文本或 URL 等值条件")
    try:
        regex.compile(value)
    except regex.error:
        fail("正则表达式不合法")


def reference(model, row_id, project_id, enabled=True):
    row = db.session.get(model, row_id)
    if not row or row.project_id != project_id:
        fail("引用不存在或不属于当前项目")
    if enabled and not row.enabled:
        fail("引用已停用")
    if hasattr(row, "page_id"):
        page = db.session.get(Page, row.page_id)
        if enabled and not page.enabled:
            fail("引用所在页面已停用")
    return row


def validate_rule(rule, project_id):
    check_schema(rule, RULE_SCHEMA)
    variables(rule)
    for condition in rule["conditions"]:
        if condition["type"] == "url_regex":
            validate_regex(condition["value"])
        if "element_id" in condition:
            element = reference(Element, condition["element_id"], project_id)
            if element.sensitive and condition["type"].startswith("text_"):
                fail("敏感元素不支持文本状态断言")


def freeze_state(state_id, project_id):
    state = reference(PageState, state_id, project_id)
    validate_rule(state.rule, project_id)
    result = public(state)
    result["rule"] = copy.deepcopy(state.rule)
    for condition in result["rule"]["conditions"]:
        if "element_id" in condition:
            condition["element"] = public(reference(Element, condition["element_id"], project_id))
    return result


def validate_steps(steps, project_id, mapping=None, execution=None):
    if [s["step_no"] for s in steps] != list(range(1, len(steps) + 1)):
        fail("步骤序号必须从 1 连续排列且不能重复")
    env = db.session.scalar(db.select(EnvironmentConfig).where(EnvironmentConfig.project_id == project_id))
    snapshots = []
    for raw in steps:
        step = StepInput.model_validate(raw).model_dump()
        code, params = step["keyword_code"], step["params"]
        check_schema(params, KEYWORD_SCHEMAS[code])
        variables(params)
        keyword = db.session.get(Keyword, code)
        if not keyword or (step["enabled"] and not keyword.enabled):
            fail("关键字不存在或已停用")
        needs_element = code in {"CLICK", "INPUT", "SELECT"} or (
            code in {"WAIT", "ASSERT"} and params["kind"] not in {"fixed", "url_contains", "load_state"}
        )
        if needs_element != (step["element_id"] is not None):
            fail("关键字参数分支的元素引用要求不符")
        snap = copy.deepcopy(step)
        snap["keyword_version"] = keyword.version
        snap["element"] = None
        if needs_element:
            element = reference(Element, step["element_id"], project_id)
            if code not in element.allowed_actions:
                fail("元素不允许该操作")
            if code == "INPUT":
                val = params["value"]
                if element.sensitive and not isinstance(val, dict):
                    fail("敏感元素 INPUT 必须使用 secret_ref，禁止明文保存")
                if isinstance(val, dict):
                    if not element.sensitive:
                        fail("凭据引用目标必须标记为敏感元素，以保证截图遮罩")
                    secret = db.session.scalar(
                        db.select(SecretConfig).where(
                            SecretConfig.project_id == project_id, SecretConfig.name == val["secret_ref"]
                        )
                    )
                    decrypt_secret(secret)
                    snap["secret"] = public(secret)
                else:
                    resolved = variables(val, mapping)
                    cons = element.input_constraints
                    if not cons.get("min_length", 0) <= len(resolved) <= cons.get("max_length", 4096):
                        fail("输入值长度不符合元素约束")
                    if "pattern" in cons:
                        try:
                            if not regex.fullmatch(cons["pattern"], resolved, timeout=0.02):
                                fail("输入值不符合元素格式")
                        except TimeoutError:
                            fail("输入格式正则超时")
            if code == "SELECT" and element.control_type == "element_select" and params["by"] != "label":
                fail("Element Plus 下拉只支持按 label 选择")
            if code == "ASSERT" and element.sensitive and "expected" in params:
                fail("敏感元素不允许普通值或文本断言")
            snap["element"] = public(element)
        for field, target in [
            ("precondition_state_id", "precondition"),
            ("expected_state_id", "expected_state"),
        ]:
            snap[target] = freeze_state(step[field], project_id) if step[field] is not None else None
            if snap[target]:
                snap[target]["rule"] = variables(snap[target]["rule"], mapping)
        snap["params_template"] = copy.deepcopy(params)
        snap["params"] = variables(params, mapping)
        if code == "OPEN":
            if not env:
                fail("项目默认环境尚未配置")
            if mapping is not None or not PLACEHOLDER.search(params.get("path", "/")):
                allowed_url(snap["params"].get("path", "/"), public(env))
        if code == "WAIT" and params["kind"] == "fixed":
            budget = step["timeout_ms"] or (execution or {}).get("step_timeout_ms", 10000)
            if params["duration_ms"] > budget:
                fail("固定等待不能超过步骤总预算")
        snapshots.append(snap)
    return snapshots


def canonical_hash(body):
    import hashlib

    return hashlib.sha256(
        json.dumps(body, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def validate_frozen_snapshot(snapshot, project_id):
    """Validate frozen definitions without consulting editable asset/keyword rows."""
    from .contracts import ElementInput, EnvironmentInput, ExecutionInput

    if not isinstance(snapshot, dict) or snapshot.get("version") != 1:
        fail("任务快照版本不支持")
    ExecutionInput.model_validate(snapshot["execution"])
    env = EnvironmentInput.model_validate(
        {k: snapshot["environment"][k] for k in EnvironmentInput.model_fields}
    ).model_dump()
    validate_environment(env)

    def element(el):
        if not el or el.get("project_id") != project_id or not el.get("enabled"):
            fail("快照元素归属或启用状态不合法")
        data = ElementInput.model_validate({k: el[k] for k in ElementInput.model_fields}).model_dump()
        validate_element(data)

    def state(value):
        if value is None:
            return
        if value.get("project_id") != project_id or not value.get("enabled"):
            fail("快照状态归属或启用状态不合法")
        rule = value["rule"]
        check_schema(
            {
                **rule,
                "conditions": [{k: v for k, v in c.items() if k != "element"} for c in rule["conditions"]],
            },
            RULE_SCHEMA,
        )
        for cond in rule["conditions"]:
            if cond["type"] == "url_regex":
                validate_regex(cond["value"])
            if "element_id" in cond:
                element(cond.get("element"))
                if cond["element"]["id"] != cond["element_id"]:
                    fail("快照状态元素引用不一致")

    diagnostic = snapshot.get("diagnostic")
    if diagnostic is not None:
        from .contracts import LocatorCheckInput, PageInput

        LocatorCheckInput.model_validate({k: diagnostic[k] for k in LocatorCheckInput.model_fields})
        element(diagnostic.get("target"))
        page = diagnostic["page"]
        PageInput.model_validate({k: page[k] for k in PageInput.model_fields})
        if (
            page.get("project_id") != project_id
            or not page.get("enabled")
            or page.get("id") != diagnostic["target"]["page_id"]
            or not page["path"].startswith("/")
            or page["path"].startswith("//")
        ):
            fail("诊断快照页面与目标归属不一致")
        allowed_url(page["path"], env)

    if not snapshot.get("cases"):
        fail("快照没有用例")
    for case in snapshot["cases"]:
        if not case.get("steps") or not any(s.get("enabled") for s in case["steps"]):
            fail("快照没有启用步骤")
        if [s["step_no"] for s in case["steps"]] != list(range(1, len(case["steps"]) + 1)):
            fail("快照步骤顺序不合法")
        for step in case["steps"]:
            StepInput.model_validate({k: step[k] for k in StepInput.model_fields})
            code = step["keyword_code"]
            if step.get("keyword_version") != 1:
                fail("快照关键字版本不支持")
            check_schema(step["params"], KEYWORD_SCHEMAS[code])
            if variables(step["params_template"], case["variables"]) != step["params"]:
                fail("快照实际参数和模板不一致")
            if step.get("element"):
                element(step["element"])
                if (
                    step["element"]["id"] != step["element_id"]
                    or code not in step["element"]["allowed_actions"]
                ):
                    fail("快照元素引用或操作不合法")
            if code == "OPEN":
                allowed_url(step["params"].get("path", "/"), env)
            if "secret" in step and (
                step["secret"]["project_id"] != project_id or not step["element"]["sensitive"]
            ):
                fail("快照凭据归属或遮罩标记不合法")
            state(step.get("precondition"))
            state(step.get("expected_state"))
