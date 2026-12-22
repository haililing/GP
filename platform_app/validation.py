"""测试步骤合法性校验与执行快照组装模块（validation.py）。

职责概述：
1. 校验环境来源白名单、CSS/XPath 定位器语法、元素控件允许动作及正则约束。
2. 校验测试步骤序列（序号连续、板块连续、关键字参数 Schema、管理员策略、敏感凭据保护与运行期变量引用）。
3. 将步骤引用的动态资源（元素主备定位器链、页面路径、登录角色策略、前后置页面状态、只读数据源）展开为自包含的冻结快照（validate_steps），并对已落库快照提供执行前完整性复核（validate_frozen_snapshot）。
"""

import copy
import json
import re
from urllib.parse import urljoin, urlsplit

import cssselect2
import jsonschema
import regex
from lxml import etree

from .contracts import KEYWORD_SCHEMAS, RULE_SCHEMA, LoginPaths, StepInput
from .datasource import DatasourceError, config_of, validate_sql
from .errors import AppError
from .models import (
    Element,
    ElementLocator,
    EnvironmentConfig,
    Keyword,
    Page,
    PageState,
    ProjectProfile,
    RoleBinding,
    SecretConfig,
    Term,
    db,
    public,
)
from .security import decrypt_secret
from . import keyword_policy

VARIABLES = {"TASK_ID", "RUN_ID", "CASE_RUN_ID"}
PLACEHOLDER = re.compile(r"(?<!\$)\$\{([^{}]*)\}")
KEY_PATTERN = re.compile(r"^[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)*$")


# region 通用校验、访问来源与变量
def fail(message):
    raise AppError("VALIDATION_ERROR", message)


# 同一个 params 字段可装不同操作的参数，必须按关键字选择对应的结构规则。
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


# 页面路径可能是相对地址，先结合项目入口解析，再核对允许来源。
def allowed_url(value, env):
    url = urljoin(env["base_url"], value)
    if origin(url) not in env["allowed_origins"]:
        raise AppError("ORIGIN_NOT_ALLOWED", "导航目标超出项目允许来源")
    # URL credentials, sensitive query data and fragment tokens must never become configuration/evidence.
    if urlsplit(url).query or urlsplit(url).fragment:
        fail("MVP-1 导航路径不得包含查询或片段；通过页面控件输入查询条件")
    return url


# 保存时仅校验变量是否已声明。提交时替换已知的任务和数据集变量，保留需由前序步骤提取的值。
def variables(value, mapping=None, allowed=None):
    names = allowed if allowed is not None else VARIABLES
    if isinstance(value, str):
        for name in PLACEHOLDER.findall(value):
            if name not in names:
                fail("包含未知或表达式形式的运行占位符")
        if mapping is None:
            return value
        return PLACEHOLDER.sub(
            lambda m: str(mapping[m[1]]) if m[1] in mapping else m.group(0), value
        ).replace("$${", "${")
    if isinstance(value, dict):
        return {k: variables(v, mapping, names) for k, v in value.items()}
    if isinstance(value, list):
        return [variables(v, mapping, names) for v in value]
    return value
# endregion


# region 界面元素 · 定位器、控件类型与允许操作
# 定位表达式校验只检查类型和语法。能否在当前页面唯一命中由执行引擎判定。
def validate_locator(kind, value):
    if kind not in {"id", "css", "xpath", "text"}:
        fail("定位类型不支持")
    if not isinstance(value, str) or not value.strip():
        fail("定位值不能为空白")
    try:
        if kind == "css":
            cssselect2.compile_selector_list(value)
        if kind == "xpath":
            etree.XPath(value)
    except Exception:
        fail("CSS 或 XPath 定位语法不合法；CSS 请使用标准选择器")


# 控件种类会限制能选的操作，例如文本标签不能像输入框一样填写。
def permitted_actions(control_type):
    """控件类型允许的操作集合。

    `validate_element`（配元素时）与自动生成器（挑选关键字时）必须用同一份真理：
    生成器如果自己再列一遍，元素能配出什么动作和生成器认为能生成什么动作就会漂移。
    """
    # HOVER / SCROLL 对所有控件都成立：任何可见元素都能被悬停或滚动到。
    # 它们原来不在基础集合里，于是「允许操作」永远配不出这两个关键字——
    # 关键字有实现、有 Schema、有文档，就是配不出来，而 keyword_help 还写着
    # "元素必须把 HOVER 写进允许操作"。文档和校验各说一套，是这里最坑的地方。
    permitted = {"CLICK", "WAIT", "ASSERT", "EXTRACT", "HOVER", "SCROLL"}
    if control_type in {"input", "textarea"}:
        permitted.add("INPUT")
    if control_type == "input":
        # 文件输入也是 input：UPLOAD 只该落在它上面（此前这里漏了 UPLOAD，
        # 于是"元素允许操作"永远配不出上传步骤——关键字存在但没法用）
        permitted.add("UPLOAD")
    if control_type in {"native_select", "element_select"}:
        permitted.add("SELECT")
    return permitted


# 关键字管理 · 判断动作是否依赖控件
# 是否需要元素取决于具体动作及参数。例如检查地址无需定位控件，检查单元格则必须指定表格。
def keyword_needs_element(code, params):
    """这条关键字在这个参数分支上是否需要元素引用。

    同一份判定同时服务于「保存步骤」和「自动生成」：两边各写一遍，
    生成器就会产出 validate_steps 必然拒绝的步骤，而错误出现在保存那一刻。
    """
    return (
        code in {"CLICK", "INPUT", "SELECT", "HOVER", "UPLOAD"}
        or (code in {"WAIT", "ASSERT"} and params["kind"] not in {"fixed", "url_contains", "load_state"})
        or (code == "EXTRACT" and params["source"] != "url")
        or (code == "SCROLL" and params["mode"] == "element")
    )


TABLE_KINDS = {"row_exists","row_missing","row_count","cell_equals","cell_contains"}


def validate_business_step(element, code, params):
    meta = getattr(element, "business", None) or {}
    if code == "CLICK" and "check_state" in params and not meta.get("checkbox"):
        fail("勾选操作只能用于已登记的复选框")
    if code != "ASSERT" or params.get("kind") not in TABLE_KINDS:
        return
    columns = meta.get("columns") or []
    if not columns or element.sensitive:
        fail("请在资源库选择配置了字段的非敏感表格")
    for key in ("key_field", "column"):
        if key in params and params[key] not in columns:
            fail(f"表格「{element.name}」未登记字段「{params[key]}」")


# 界面元素 · 校验元素配置
# 页面与元素管理保存控件前检查主备定位、允许的操作和输入限制。定位表达式通过校验后，仍需在浏览器中验证唯一性。
def validate_element(data):
    meta = data.get("business") or {}
    if meta.get("columns") and (data["sensitive"] or "ASSERT" not in data["allowed_actions"]):
        fail("表格须允许断言且不能标记为敏感元素")
    if meta.get("checkbox") and "CLICK" not in data["allowed_actions"]:
        fail("复选框须允许点击")
    validate_locator(data["locator_type"], data["locator_value"])
    extra = data.get("locators") or []
    if len({item["priority"] for item in extra}) != len(extra):
        fail("定位器优先级不能重复")
    for item in extra:
        validate_locator(item["kind"], item["value"])
    permitted = permitted_actions(data["control_type"])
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
# endregion


# region 项目资源引用、业务术语与页面规则
# 先核对资源所属项目，再判断启停状态，防止步骤通过外部编号引用其他项目的配置。
# 校验并读取项目内资源引用：确保目标记录属于当前项目、未被停用，且所属页面也处于启用状态。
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


def profile(project_id):
    return db.session.scalar(db.select(ProjectProfile).where(ProjectProfile.project_id == project_id))


def page_by_key(project_id, key):
    if not isinstance(key, str) or not KEY_PATTERN.match(key):
        raise AppError("PAGE_KEY_INVALID", f"页面键格式不合法：{key}")
    row = db.session.scalar(db.select(Page).where(Page.project_id == project_id, Page.page_key == key))
    if row is None:
        raise AppError("PAGE_KEY_UNKNOWN", f"页面键未登记：{key}")
    if not row.enabled:
        raise AppError("PAGE_KEY_DISABLED", f"页面已停用：{key}")
    return row


def element_by_key(project_id, key):
    if not isinstance(key, str) or not KEY_PATTERN.match(key):
        raise AppError("ELEMENT_KEY_INVALID", f"元素键格式不合法：{key}")
    row = db.session.scalar(
        db.select(Element).where(Element.project_id == project_id, Element.element_key == key)
    )
    if row is None:
        raise AppError("ELEMENT_KEY_UNKNOWN", f"元素键未登记：{key}")
    if not row.enabled:
        raise AppError("ELEMENT_KEY_DISABLED", f"元素已停用：{key}")
    page = db.session.get(Page, row.page_id)
    if page is None or not page.enabled:
        raise AppError("PAGE_KEY_DISABLED", f"元素所在页面已停用：{key}")
    return row


def term_text(project_id, key):
    if not isinstance(key, str) or not KEY_PATTERN.match(key):
        raise AppError("TERM_KEY_INVALID", f"术语键格式不合法：{key}")
    row = db.session.scalar(db.select(Term).where(Term.project_id == project_id, Term.term_key == key))
    if row is None:
        raise AppError("TERM_MISSING", f"术语未登记：{key}")
    return row.term_value


def text_value(value, project_id):
    """Resolve {term: key} to the variant's wording; plain strings pass through."""
    if isinstance(value, dict):
        return term_text(project_id, value["term"])
    return value


# 界面元素 · 读取备用定位
# 备用定位按优先级进入快照，保证 Worker 的查找顺序不受数据库返回顺序影响。
def element_locators(element):
    rows = db.session.scalars(
        db.select(ElementLocator)
        .where(ElementLocator.element_id == element.id)
        .order_by(ElementLocator.priority)
    ).all()
    return [{"priority": r.priority, "kind": r.kind, "value": r.value} for r in rows]


def missing_capabilities(project_id, requires):
    if not requires:
        return []
    current = profile(project_id)
    declared = set(current.capabilities or []) if current else set()
    return [item for item in requires if item not in declared]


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
# endregion


# region 界面元素 · 页面状态、元素、登录与数据源快照
# 冻结前后置页面状态规则：将状态条件内引用的 element_id 一并展开为元素快照，避免历史任务受后续元素库修改影响。
def freeze_state(state_id, project_id):
    state = reference(PageState, state_id, project_id)
    validate_rule(state.rule, project_id)
    result = public(state)
    result["rule"] = copy.deepcopy(state.rule)
    for condition in result["rule"]["conditions"]:
        if "element_id" in condition:
            condition["element"] = public(reference(Element, condition["element_id"], project_id))
    return result


# 界面元素 · 冻结元素定位信息
# 页面与元素管理中的主定位和备用定位按提交时的定义写进快照。随后修改元素库不会影响已排队的任务。
def frozen_element(element):
    data = public(element)
    data["locators"] = element_locators(element)
    return data


def secret_by_name(project_id, name):
    secret = db.session.scalar(
        db.select(SecretConfig).where(SecretConfig.project_id == project_id, SecretConfig.name == name)
    )
    if secret is None:
        raise AppError("SECRET_MISSING", f"凭据未配置：{name}")
    return secret


# 冻结角色登录配置：校验项目 Profile 登录策略与 RoleBinding 绑定关系，验证加密凭据可正常解密；
# 快照中仅保存凭据记录元信息（id/name），不落盘明文口令，真正解密推迟到 Worker 执行时刻。
def freeze_login(project_id, role):
    current = profile(project_id)
    if current is None:
        raise AppError("PROFILE_MISSING", "项目尚未配置变体 Profile")
    strategy = current.login_strategy or {}
    paths = LoginPaths.model_validate(strategy) if "login_path" in strategy else None
    missing = [] if paths else [f for f in ("username", "password", "submit", "success") if not strategy.get(f)]
    if missing:
        raise AppError("PROFILE_INCOMPLETE", "登录策略缺少字段：" + "、".join(missing))
    binding = db.session.scalar(
        db.select(RoleBinding).where(RoleBinding.project_id == project_id, RoleBinding.role_key == role)
    )
    if binding is None:
        raise AppError("ROLE_NOT_BOUND", f"逻辑角色未绑定凭据：{role}")
    user_secret = secret_by_name(project_id, binding.secret_name + ".username")
    pwd_secret = secret_by_name(project_id, binding.secret_name + ".password")
    decrypt_secret(user_secret)
    decrypt_secret(pwd_secret)
    login = {
        "role": role,
        "username_secret": public(user_secret),
        "password_secret": public(pwd_secret),
    }
    if paths:
        return {**login, "page_path": paths.login_path, "success_path": paths.success_path}
    login["page_key"] = strategy.get("page")
    for field in ("username", "password", "submit", "success"):
        login[field] = frozen_element(element_by_key(project_id, strategy[field]))
    if strategy.get("page"):
        login["page_path"] = page_by_key(project_id, strategy["page"]).path
    return login


# 需要只读数据源的两个关键字。冻结时把连接参数写进步骤快照，
# 密码只留 secret_id——与 LOGIN 的 username_secret 同一套约定。
# REQUEST 不在此列：它走浏览器上下文，不碰数据库。
DATASOURCE_KEYWORDS = {"ASSERT_DB", "PICK_DATA"}


def freeze_datasource(project_id):
    """冻结项目数据源。未配置或未启用时直接拒绝，不让任务跑到一半才炸。"""
    current = db.session.scalar(db.select(ProjectProfile).where(ProjectProfile.project_id == project_id))
    raw = (current.datasource if current else None) or {}
    try:
        config = config_of(raw)
    except DatasourceError as exc:
        fail(f"数据源配置不合法：{exc}")
    if not config:
        fail("项目尚未启用只读数据源，库断言与数据准备不可用")
    secret_name = raw.get("secret_name")
    if not secret_name:
        fail("数据源缺少 secret_name：密码必须走项目凭据，不能写在配置里")
    secret = secret_by_name(project_id, secret_name)
    decrypt_secret(secret)
    return {**config, "secret_id": secret.id}


def validate_sql_params(params, keyword):
    """校验 SQL 与变量映射。

    `${}` 拼接被明确禁止：一旦允许，SQL 注入就从"不可能"变成"迟早"。
    值一律走 `:NAME` 占位符。
    """
    sql = params.get("sql") or ""
    if "${" in sql:
        fail(f"{keyword} 的 SQL 不能用 ${{}} 拼接变量，请改用 :NAME 占位符")
    try:
        validate_sql(sql)
    except DatasourceError as exc:
        fail(f"{keyword}：{exc}")
    for item in params.get("params") or []:
        if "=" not in item:
            fail(f"{keyword} 的 params 每一项必须是 名字=变量名")
        left, _, right = item.partition("=")
        if not left.strip() or not right.strip():
            fail(f"{keyword} 的 params 每一项必须是 名字=变量名")
# endregion


# region 测试用例 · 步骤校验与执行参数展开
# replace_steps 只需确认步骤有效，仍保存可编辑的引用。submit_task 会使用返回的 snapshots，固定本次实际采用的定位和参数。
# 自动生成测试步骤与用例时，预览和正式保存共用这套校验。提交任务时还会解析项目资源，生成每一步的执行数据。
def validate_steps(steps, project_id, mapping=None, execution=None, extra_vars=None):
    # 序号是后续运行与报告定位的共同依据，先排除跳号和重复编号。
    if [s["step_no"] for s in steps] != list(range(1, len(steps) + 1)):
        fail("步骤序号必须从 1 连续排列且不能重复")
    # 板块必须连续：同一个板块名只能出现在一条连续的步骤段里。
    # 否则"第 3 个板块失败"这句话没有唯一含义——同一个名字下面挂着两段不相邻的步骤，
    # 报告按板块聚合时会把它们算成一段，读的人会以为中间那些步骤也属于这个板块。
    seen_sections, current = set(), None
    # 同名板块的步骤应连续排列，避免保存后再打开时出现多个同名分组。
    for raw in steps:
        label = (
            (raw.get("section") if isinstance(raw, dict) else getattr(raw, "section", None)) or ""
        ).strip()
        label = label or None
        if label is not None and label != current:
            if label in seen_sections:
                fail(f"板块「{label}」的步骤必须连续，不能拆成两段")
            seen_sections.add(label)
        current = label
        # 归一化写回：落库用的就是这份 dict（`replace_steps`），
        # 只在快照里 trim 会让库里的板块名带空白，聚合时又对不上。
        if isinstance(raw, dict):
            raw["section"] = label

    # env 是项目允许访问的网站配置，snapshots 用来收集每一步校验完成后的结果。
    env = db.session.scalar(db.select(EnvironmentConfig).where(EnvironmentConfig.project_id == project_id))
    snapshots = []

    # declared 是目前已知的变量名集合。内置变量、
    # 这次运行的编号和外部传入的数据列都可以成为合法来源。
    declared = set(VARIABLES) | set((mapping or {}).keys()) | set(extra_vars or ())
    policies = keyword_policy.policies()
    # 关键字管理 · 逐步检查参数和启停状态
    # 第二次遍历负责逐步检查操作参数。即使两个步骤使用同一元素，允许的输入也可能不同。
    for raw in steps:
        # 先由 StepInput 确认每条记录都有正确的基础字段，
        # 再按关键字检查 params 中不同的业务参数。
        step = StepInput.model_validate(raw).model_dump()
        code, params = step["keyword_code"], step["params"]
        check_schema(params, KEYWORD_SCHEMAS[code])

        # 测试关键字目录管理允许收紧参数规则。先校验内置结构，再应用自定义限制，并拒绝启用已停用的关键字。
        keyword_policy.enforce(step, policies.get(code))
        variables(params, None, declared)
        keyword = db.session.get(Keyword, code)
        if not keyword or (step["enabled"] and not keyword.enabled):
            fail("关键字不存在或已停用")
        needs_element = keyword_needs_element(code, params)
        # 有的操作面向整张页面，有的必须先定位元素。根据关键字检查目标是否配置得当。
        if needs_element != (step["element_id"] is not None):
            fail("关键字参数分支的元素引用要求不符")

        # 深拷贝会连同内部的 params 一起复制。下文要把编号展开成真实配置，
        # 不能连带修改上游正在使用的原始步骤。
        snap = copy.deepcopy(step)
        # 板块名归一化后再冻结：前后空白会造出「申请」与「申请 」两个板块，
        # 报告里的板块数就永远对不上。
        snap["section"] = (step.get("section") or "").strip() or None

        # 记录关键字版本。引擎执行前可以据此发现旧配置和当前实现不兼容的情况。
        snap["keyword_version"] = keyword.version
        snap["element"] = None
        snap["term"] = None

        # 界面元素 · 检查步骤引用的控件
        # 第一层检查元素是否属于这个项目，第二层检查它能否执行当前动作。按钮能被找到，
        # 不一定允许填写文字。
        if needs_element:
            element = reference(Element, step["element_id"], project_id)
            if code not in element.allowed_actions:
                fail("元素不允许该操作")
            validate_business_step(element, code, params)
            if code == "INPUT":
                val = params["value"]
                # 敏感输入应使用凭据引用，不能把真实内容作为普通参数保存在步骤中。
                if element.sensitive and not isinstance(val, dict):
                    fail("敏感元素 INPUT 必须使用 secret_ref，禁止明文保存")

                # 引用凭据时保留引用所指的资料，不把解密后的值写进任务历史。
                # 变量输入和普通文本在后续分支分别处理。
                if isinstance(val, dict) and "secret_ref" in val:
                    if not element.sensitive:
                        fail("凭据引用目标必须标记为敏感元素，以保证截图遮罩")
                    secret = secret_by_name(project_id, val["secret_ref"])
                    decrypt_secret(secret)
                    snap["secret"] = public(secret)
                elif isinstance(val, dict):
                    resolved = text_value(val, project_id)
                    snap["term"] = val["term"]
                    snap["params"] = {**params, "value": resolved}
                    cons = element.input_constraints
                    if not cons.get("min_length", 0) <= len(resolved) <= cons.get("max_length", 4096):
                        fail("输入值长度不符合元素约束")
                    if "pattern" in cons and not regex.fullmatch(cons["pattern"], resolved, timeout=0.02):
                        fail("输入值不符合元素格式")
                else:
                    resolved = variables(val, mapping, declared)
                    cons = element.input_constraints
                    if not cons.get("min_length", 0) <= len(resolved) <= cons.get("max_length", 4096):
                        fail("输入值长度不符合元素约束")
                    if "pattern" in cons:
                        try:
                            if not regex.fullmatch(cons["pattern"], resolved, timeout=0.02):
                                fail("输入值不符合元素格式")
                        except TimeoutError:
                            fail("输入格式正则超时")

            # 组件下拉框与浏览器原生下拉框支持的选择方式不同。提前在保存阶段指出错误，
            # 省去启动浏览器后才发现配置无效。
            if code == "SELECT" and element.control_type == "element_select" and params["by"] != "label":
                fail("Element Plus 下拉只支持按 label 选择")
            if code == "ASSERT" and element.sensitive and "expected" in params:
                fail("敏感元素不允许普通值或文本断言")

            # 界面元素 · 写入步骤快照
            # 把定位信息复制进快照。即使下周有人更新元素库，也可以回查本次运行采用的定位。
            snap["element"] = frozen_element(element)
        # 前置条件和后置条件都属于当时的测试设计，提交时应连同状态规则一起保存。
        for field, target in [
            ("precondition_state_id", "precondition"),
            ("expected_state_id", "expected_state"),
        ]:
            snap[target] = freeze_state(step[field], project_id) if step[field] is not None else None
            if snap[target]:
                snap[target]["rule"] = variables(snap[target]["rule"], mapping, declared)

        # 保留未经本轮替换的参数模板，便于将用户填写的变量表达式与执行时实际得到的参数对照。
        snap["params_template"] = copy.deepcopy(params)

        # 页面、登录和数据类步骤除了 params 以外还需要额外资源。
        # 下面的分支分别准备执行时所需的资料。
        if code == "OPEN_PAGE":
            page = page_by_key(project_id, params["page"])
            snap["page"] = public(page)
        if code == "LOGIN":
            snap["login"] = freeze_login(project_id, params["role"])
        if code == "ASSERT" and isinstance(params.get("expected"), dict):
            snap["term"] = params["expected"]["term"]
            snap["params"] = {**params, "expected": text_value(params["expected"], project_id)}
        if code in DATASOURCE_KEYWORDS:
            if not params.get("invariants"):
                validate_sql_params(params, code)
            snap["datasource"] = freeze_datasource(project_id)
            if code == "ASSERT_DB" and params.get("invariants"):
                # 不变量属于项目级配置，一并冻结：改了 Profile 不该影响已经提交的任务
                current = db.session.scalar(
                    db.select(ProjectProfile).where(ProjectProfile.project_id == project_id)
                )
                snap["invariants"] = copy.deepcopy((current.invariants if current else None) or [])
        if code == "REQUEST":
            # 只允许同源相对路径：绝对地址会让平台变成转发器
            target = params["url"]
            if target.startswith(("http://", "https://", "//")):
                fail("REQUEST 只允许同源相对路径，不接受绝对地址")
        if code == "REPEAT_REQUEST":
            target = params["url"]
            if target.startswith(("http://", "https://", "//")):
                fail("REPEAT_REQUEST 只允许同源相对路径，不接受绝对地址")

        # 测试用例 · 登记后续步骤可引用的变量
        # 先处理当前步骤引用的变量，再登记当前步骤将输出的变量。
        # 这样后面的步骤才能引用前面提取到的单号。
        snap["params"] = variables(snap["params"], mapping, declared)
        # 当前步骤的输出变量在参数解析后才加入可用集合，后续步骤可以引用，当前步骤不能依赖自己的结果。
        if code == "EXTRACT":
            declared.add(params["var"])
        if code in {"REQUEST", "REPEAT_REQUEST"}:
            # 响应变量在后续步骤可用；状态码单独给一个，免得每次都要解析 JSON
            declared.add(params["var"])
            declared.add(params["var"] + "_STATUS")
        if code == "PICK_DATA":
            # PICK_DATA 挑出来的变量必须进声明表，否则后面 `${LOAN_ID}` 拼进 URL 时
            # 会被判成"运行变量未定义"——那正是"挑真实单据"这条路的拦路石。
            for item in params.get("into") or []:
                name = item.partition("=")[0].strip()
                if name:
                    declared.add(name)

        # 两种打开页面的操作虽然从不同字段取路径，最后都需要按项目允许来源校验地址。
        if code in {"OPEN", "OPEN_PAGE"}:
            if not env:
                fail("项目默认环境尚未配置")
            path = snap["page"]["path"] if code == "OPEN_PAGE" else snap["params"].get("path", "/")
            if mapping is not None or not PLACEHOLDER.search(path):
                allowed_url(path, public(env))

        # 固定等待有明确时长。如果这个时长已经超过整步的时间上限，
        # 就没有必要交给 Worker 再等一次。
        if code == "WAIT" and params["kind"] == "fixed":
            budget = step["timeout_ms"] or (execution or {}).get("step_timeout_ms", 10000)
            if params["duration_ms"] > budget:
                fail("固定等待不能超过步骤总预算")

        # 只有通过前面检查的步骤才加入列表。函数返回整组快照，是否写入数据库由上层调用者决定。
        snapshots.append(snap)
    return snapshots


def canonical_hash(body):
    import hashlib

    return hashlib.sha256(
        json.dumps(body, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
# endregion


# region 执行任务 · 执行前快照复核
# 按冻结内容复核版本、允许来源、页面归属和变量传递。校验执行计划时不重新生成步骤。
def validate_frozen_snapshot(snapshot, project_id):
    """独立校验已冻结的任务快照结构完整性与来源安全性。"""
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
        data = ElementInput.model_validate({k: el[k] for k in ElementInput.model_fields if k in el or k != "business"}).model_dump()
        data["locators"] = el.get("locators") or []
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
        PageInput.model_validate({k: page[k] for k in PageInput.model_fields if k in page or k != "menu_labels"})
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
        declared = set(case.get("variables") or {}) | set(VARIABLES)
        for step in case["steps"]:
            # 用 items() 过滤而不是按下标取：老快照没有 session 等新字段，
            # 按下标取会 KeyError——那会让所有历史任务在升级后集体失效。
            StepInput.model_validate({k: v for k, v in step.items() if k in StepInput.model_fields})
            code = step["keyword_code"]
            if step.get("keyword_version") not in (1, 2):
                fail("快照关键字版本不支持")
            check_schema(step["params"], KEYWORD_SCHEMAS[code])
            template = variables(step["params_template"], case["variables"], declared)
            if step.get("term"):
                if not isinstance(step["params"], dict) or not isinstance(step["term"], str):
                    fail("术语冻结结果不合法")
                expected = dict(template)
                for key in ("value", "expected"):
                    if isinstance(step["params"].get(key), str) and isinstance(template.get(key), dict):
                        expected[key] = step["params"][key]
                if expected != step["params"]:
                    fail("术语替换后的快照参数与模板不一致")
            elif template != step["params"]:
                fail("快照实际参数和模板不一致")
            if step.get("element"):
                element(step["element"])
                from types import SimpleNamespace
                validate_business_step(SimpleNamespace(**step["element"]), code, step["params"])
                if (
                    step["element"]["id"] != step["element_id"]
                    or code not in step["element"]["allowed_actions"]
                ):
                    fail("快照元素引用或操作不合法")
            # 累加这一步产生的变量：EXTRACT / REQUEST / PICK_DATA 的产物要给后面几步用。
            # 不累加的话，"挑一张真实单据 → 把它的 id 拼进 URL"会在提交时被判未定义，
            # 而保存用例时又是通过的——同一个引用两处判定不同，最难查。
            produced = []
            if code == "EXTRACT":
                produced.append(step["params"].get("var"))
            if code in {"REQUEST", "REPEAT_REQUEST"}:
                produced.extend([step["params"].get("var"), str(step["params"].get("var")) + "_STATUS"])
            if code == "PICK_DATA":
                for item in step["params"].get("into") or []:
                    produced.append(item.partition("=")[0].strip())
            declared.update(name for name in produced if name)
            if code == "OPEN":
                allowed_url(step["params"].get("path", "/"), env)
            if code == "OPEN_PAGE":
                page = step.get("page") or {}
                if page.get("project_id") != project_id or not page.get("enabled"):
                    fail("快照页面引用不一致")
                allowed_url(page.get("path", "/"), env)
            if code == "LOGIN":
                login = step.get("login") or {}
                if "success_path" in login:
                    paths = LoginPaths(login_path=login["page_path"], success_path=login["success_path"])
                    allowed_url(paths.login_path, env)
                    allowed_url(paths.success_path, env)
                else:
                    for field in ("username", "password", "submit", "success"):
                        element(login.get(field))
                for field in ("username_secret", "password_secret"):
                    secret = login.get(field) or {}
                    if secret.get("project_id") != project_id or not secret.get("id"):
                        fail("登录凭据归属不合法")
                if not isinstance(login.get("role"), str):
                    fail("登录角色不合法")
            if "secret" in step and (
                step["secret"]["project_id"] != project_id or not step["element"]["sensitive"]
            ):
                fail("快照凭据归属或遮罩标记不合法")
            state(step.get("precondition"))
            state(step.get("expected_state"))
            if code == "EXTRACT":
                declared.add(step["params"]["var"])
# endregion
