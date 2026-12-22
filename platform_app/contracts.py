"""平台请求与关键字参数契约定义（contracts.py）。

职责概述：
1. 定义对外 HTTP 接口的 Pydantic 请求入参模型（严格拒绝未声明字段）。
2. 定义关键字驱动引擎内置 20 个操作关键字的 JSON Schema 参数结构（KEYWORD_SCHEMAS）。
3. 定义规则式用例生成、页面状态断言规则（RULE_SCHEMA）与全局执行配置的数据结构。
"""

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

# 执行矩阵的合法取值。视口上限按本机单屏能力设，超过 3840 宽没有意义也跑不动。
BROWSER_ENGINES = ("chromium", "firefox", "webkit")
MIN_VIEWPORT, MAX_VIEWPORT = 320, 3840
DEFAULT_VIEWPORT = "1440x900"


def parse_viewport(value: str) -> tuple[int, int]:
    """把 `1440x900` 解析成宽高；非法格式一律抛 ValueError（由 pydantic 转成 400）。"""
    import re

    matched = re.fullmatch(r"(\d{3,4})x(\d{3,4})", str(value or ""))
    if not matched:
        raise ValueError("视口格式必须是 宽x高，例如 1440x900")
    width, height = int(matched.group(1)), int(matched.group(2))
    if not (MIN_VIEWPORT <= width <= MAX_VIEWPORT and MIN_VIEWPORT <= height <= MAX_VIEWPORT):
        raise ValueError(f"视口边长必须在 {MIN_VIEWPORT}–{MAX_VIEWPORT} 之间")
    return width, height


# region 通用输入、项目与成员
# 公共输入模型集中约束未声明字段，减少拼错字段却被默默忽略的情况。
class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


# 平台登录输入。被测网站的角色凭据由项目单独绑定。
class Login(Strict):
    username: str = Field(min_length=1, max_length=80)
    password: str = Field(min_length=1, max_length=256, repr=False, json_schema_extra={"writeOnly": True})


class WorkspaceResetInput(Strict):
    confirmation: str
    password: str = Field(min_length=1, max_length=256, repr=False, json_schema_extra={"writeOnly": True})
    counts: dict[str, int]


class RegisterCopyInput(Strict):
    use_current: bool = False
    source: str = Field(min_length=1, max_length=80)
    target: str = Field(min_length=1, max_length=80)


# 项目资料只记录默认环境代号。访问地址与允许来源由 EnvironmentInput 单独校验。
class ProjectInput(Strict):
    name: str = Field(min_length=1, max_length=120)
    description: str = Field(default="", max_length=2000)
    enabled: bool = True
    # 只在 PATCH 时有意义：转移所有者。创建时忽略——新项目永远归创建者
    owner_id: int | None = Field(default=None, ge=1)
    # 项目治理：左栏分组与卡片显示靠它们，不再靠名字猜。
    # **默认 None 而不是 A / ""**：PATCH 只改名时不该顺手把分组和环境重置掉——
    # 那种错不报错，只会在下一次打开左栏时发现项目跑到了别的组里。
    sut_key: Literal["A", "B", "VARIANT", "SELFCHECK"] | None = None
    env_code: str | None = Field(default=None, max_length=32)
    archived: bool | None = None


class ProjectOwnerInput(Strict):
    owner_id: int = Field(ge=1)


class PackImportInput(Strict):
    # 包体结构由 packs 模块校验：格式/版本/引用错要有具体错误码，
    # 走 pydantic 层层建模只会把"引用不上"报成一句 "请求参数不合法"。
    pack: dict[str, Any]
    name: str | None = Field(default=None, max_length=120)


class MemberInput(Strict):
    # 二选一：user_id 精确，username 方便 owner 直接填账号（平台只对 admin 开放用户列表）
    user_id: int | None = Field(default=None, ge=1)
    username: str | None = Field(default=None, min_length=1, max_length=80)
    role: Literal["editor", "viewer"]


class BulkElementInput(Strict):
    """把步骤上的元素引用批量换掉：定位器彻底变了时，一条条进去改不现实。"""

    source_element_id: int = Field(ge=1)
    target_element_id: int = Field(ge=1)
    case_ids: list[int] = Field(default_factory=list, max_length=200)
# endregion


# region 界面元素 · 页面、元素、定位器与扫描配置
class EnvironmentInput(Strict):
    base_url: str = Field(min_length=1, max_length=2048)
    allowed_origins: list[str] = Field(min_length=1, max_length=10)
    description: str = Field(default="", max_length=2000)


class PageInput(Strict):
    menu_labels: dict[str, str] | None = Field(default=None,max_length=64)

    @field_validator("menu_labels")
    @classmethod
    def check_menu(cls, menus):
        if menus and any(not k.strip() or not v.strip() or len(v)>120 for k,v in menus.items()):
            raise ValueError("角色与菜单名称须成对填写")
        return menus
    name: str = Field(min_length=1, max_length=120)
    page_key: str | None = Field(default=None, pattern=r"^[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)*$")
    purpose: str = Field(default="", max_length=2000)
    path: str = Field(default="/", max_length=2048)
    enabled: bool = True


# 备用定位只描述查找方式和优先级，控件类型与业务约束继承所属元素。
class ElementLocatorInput(Strict):
    priority: int = Field(ge=1, le=9)
    kind: Literal["id", "css", "xpath", "text"]
    value: str = Field(min_length=1, max_length=1024)


# 控件业务属性单独建模，便于在配置阶段检查表头名称与可选值。
# 定位方式描述如何找 DOM 节点，控件类型决定能对它执行哪些操作。
class BusinessControl(Strict):
    region: str = Field(default="",max_length=60)
    columns: list[str] = Field(default_factory=list,max_length=80)
    choices: list[str] = Field(default_factory=list,max_length=100)
    checkbox: bool = False
    remote: bool = False

    @field_validator("columns","choices")
    @classmethod
    def names(cls, values):
        values=[v.strip() for v in values]
        if len(set(values))!=len(values) or any(not v or len(v)>120 for v in values):
            raise ValueError("字段或选项名称不能为空或重复")
        return values


# 界面元素 · 控件输入字段
# 主定位由 locator_type 和 locator_value 描述。allowed_actions 约束可引用该元素的动作，实际组合由 validation 检查。
class ElementInput(Strict):
    business: BusinessControl | None = None
    name: str = Field(min_length=1, max_length=120)
    element_key: str | None = Field(default=None, pattern=r"^[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)*$")
    purpose: str = Field(default="", max_length=2000)
    control_type: Literal["input", "textarea", "button", "link", "text", "native_select", "element_select"]
    locator_type: Literal["id", "css", "xpath", "text"]
    locator_value: str = Field(min_length=1, max_length=2000)
    allowed_actions: list[
        Literal["CLICK", "INPUT", "WAIT", "SELECT", "ASSERT", "EXTRACT", "HOVER", "UPLOAD", "SCROLL"]
    ] = Field(min_length=1)
    locators: list[ElementLocatorInput] = Field(default_factory=list, max_length=4)
    input_constraints: dict[str, Any] = Field(default_factory=dict)
    sensitive: bool = False
    required: bool = False
    enabled: bool = True


class StateInput(Strict):
    code: str = Field(min_length=1, max_length=80, pattern=r"^[A-Za-z][A-Za-z0-9_]*$")
    name: str = Field(min_length=1, max_length=120)
    purpose: str = Field(default="", max_length=2000)
    rule: dict[str, Any]
    enabled: bool = True


class ElementScanInput(Strict):
    """扫描一个页面：必须给角色。

    不同角色看到的 DOM 不同（`v-hasPermi` 直接删元素），去掉 role 就会把
    "审计看不到新增"这类权限边界扫没。
    """

    page_id: int = Field(ge=1)
    role: str = Field(min_length=1, max_length=64, pattern=r"^[a-z][a-z0-9_]*$")
    timeout_ms: int | None = Field(default=None, ge=1000, le=120000)


class ElementImportInput(Strict):
    page_id: int = Field(ge=1)
    # 直接贴扫描结果即可：`testid` / `reason` / `occurrences` 这些给人看的元数据
    # 由 `element_capture.apply()` 剪掉，前端不必把 20 个字段逐一挑出来。
    items: list[dict[str, Any]] = Field(min_length=1, max_length=500)


class ElementPickStartInput(Strict):
    page_id: int = Field(ge=1)
    role: str = Field(min_length=1, max_length=64, pattern=r"^[a-z][a-z0-9_]*$")


class ElementPickCommandInput(Strict):
    # capture_all：把当前窗口（含已打开的弹窗）里所有元素一次收走。
    # 这是"弹窗里的表单"唯一可行的采集方式——el-dialog 没打开前内容根本不在 DOM 里。
    action: Literal["capture_all", "clear", "rescan"]


class StateProbeInput(Strict):
    """状态枚举探测：只读，出"定义过但库里没有"与"库里有但没定义"两张清单。"""

    table: str = Field(min_length=1, max_length=64, pattern=r"^[a-z][a-z0-9_]*$")
    column: str = Field(min_length=1, max_length=64, pattern=r"^[a-z][a-z0-9_]*$")
    expected: list[str] = Field(default_factory=list, max_length=100)
    limit: int = Field(default=500, ge=1, le=5000)
# endregion


# region 项目适配、登录与权限测试
class ProfileInput(Strict):
    variant_code: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")
    org_depth: int = Field(ge=1, le=5)
    login_strategy: dict[str, Any] = Field(default_factory=dict)
    locator_strategy: list[Literal["testid", "role_text", "xpath", "css", "text"]] = Field(
        default_factory=list, max_length=5
    )
    capabilities: list[str] = Field(default_factory=list, max_length=50)
    variables: dict[str, str] = Field(default_factory=dict)
    # 只读数据源：给 ASSERT_DB / PICK_DATA 用。密码不在这里，走 SecretConfig 的加密引用。
    # 形如 {enabled, host, port, database, user, secret_name, timeout_ms, max_rows}
    datasource: dict[str, Any] = Field(default_factory=dict)
    # 项目级不变量：ASSERT_DB 的 invariants 模式逐条跑，任一不成立即产出 finding。
    # 形如 [{code, title, sql, expect_rows: 0}]
    invariants: list[dict[str, Any]] = Field(default_factory=list, max_length=50)
    # 清理范围：这个项目允许按谓词删哪些表。没声明的表一律不许删——
    # 形如 {tables: ["asset_device"], max_rows: 200}
    cleanup: dict[str, Any] = Field(default_factory=dict)


class CleanupRule(Strict):
    table: str = Field(min_length=1, max_length=64, pattern=r"^[a-z][a-z0-9_]*$")
    # 必须带可判定标识；`1=1` / `like '%'` 由 cleanup.validate_rule 拒绝
    where: str = Field(min_length=1, max_length=1000)


class CleanupInput(Strict):
    rules: list[CleanupRule] = Field(min_length=1, max_length=20)
    # 默认只报数不删：删数据是不可逆动作，"先看一眼会删多少"必须是默认路径
    dry_run: bool = True
    max_rows: int | None = Field(default=None, ge=1, le=5000)


class TermInput(Strict):
    term_key: str = Field(min_length=1, max_length=96, pattern=r"^[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)*$")
    term_value: str = Field(min_length=1, max_length=190)
    remark: str = Field(default="", max_length=255)


class LoginPaths(Strict):
    login_path: str = Field(default="/login", max_length=512)
    success_path: str = Field(default="/index", max_length=512, validate_default=True)

    @field_validator("login_path", "success_path")
    @classmethod
    def local_path(cls, value):
        import re

        if not re.fullmatch(r"/(?:[\w.-]+/)*[\w.-]*", value) or any(
            part in {".", ".."} for part in value.split("/")
        ):
            raise ValueError("请填写以 / 开头的站内路径，例如 /login")
        return value

    @field_validator("success_path")
    @classmethod
    def different_path(cls, value, info):
        if value.rstrip("/") == info.data.get("login_path", "/login").rstrip("/"):
            raise ValueError("登录路径与成功路径必须不同")
        return value


class LoginAccount(Strict):
    paths: LoginPaths | None = None
    role_key: str = Field(max_length=64, pattern=r"^[a-z][a-z0-9_]*$")
    username: str = Field(min_length=1, max_length=128, repr=False)
    password: str = Field(min_length=1, max_length=256, repr=False)


class RoleBindingInput(Strict):
    role_key: str = Field(min_length=1, max_length=64, pattern=r"^[a-z][a-z0-9_]*$")
    secret_name: str = Field(min_length=1, max_length=96, pattern=r"^[A-Za-z][A-Za-z0-9_.-]*$")


class AuthzEndpointInput(Strict):
    method: Literal["GET", "POST", "PUT", "PATCH", "DELETE"]
    path: str = Field(min_length=1, max_length=300)
    perm: str = Field(default="", max_length=120)
    # 写接口才参与纵向越权：读接口低权角色本来就该看得见
    mutating: bool = False


class AuthzEndpointsInput(Strict):
    items: list[AuthzEndpointInput] = Field(min_length=1, max_length=500)


class AuthzGenerateInput(Strict):
    role: str = Field(min_length=1, max_length=64, pattern=r"^[a-z][a-z0-9_]*$")
    # 前端 dev server 的代理前缀；生产部署换成实际前缀
    api_prefix: str = Field(default="/dev-api", max_length=40, pattern=r"^/[A-Za-z0-9_/-]*$")
    expect_code: int = Field(default=403, ge=100, le=599)
    only_mutating: bool = True
# endregion


# region 测试用例 · 用例、数据集与步骤编排
# 用例主记录与步骤列表独立提交，允许先创建用例再进入编排器补齐动作。
class CaseInput(Strict):
    project_id: int = Field(gt=0)
    name: str = Field(min_length=1, max_length=120)
    description: str = Field(default="", max_length=2000)
    requires: list[str] = Field(default_factory=list, max_length=20)
    dataset_id: int | None = Field(default=None, gt=0)
    mutates: bool = False
    snapshot_code: str | None = Field(default=None, max_length=64)
    enabled: bool = True


class RequirementInput(Strict):
    code: str = Field(min_length=1, max_length=40, pattern=r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
    domain: str = Field(default="", max_length=60)
    title: str = Field(min_length=1, max_length=200)
    role: str = Field(default="", max_length=60)
    precondition: str = Field(default="", max_length=4000)
    action: str = Field(default="", max_length=4000)
    expect_ui: str = Field(default="", max_length=4000)
    expect_code: str = Field(default="", max_length=4000)
    expect_db: str = Field(default="", max_length=4000)
    priority: Literal["P0", "P1", "P2"] = "P1"
    enabled: bool = True


class RequirementCasesInput(Strict):
    case_ids: list[int] = Field(default_factory=list, max_length=300)


class DatasetInput(Strict):
    code: str = Field(min_length=1, max_length=64, pattern=r"^[a-z][a-z0-9_]*$")
    name: str = Field(min_length=1, max_length=120)
    columns: list[str] = Field(min_length=1, max_length=20)
    enabled: bool = True


class DatasetRowInput(Strict):
    row_no: int = Field(gt=0, le=1000)
    values: dict[str, str] = Field(default_factory=dict)
    enabled: bool = True


class DatasetRowsInput(Strict):
    rows: list[DatasetRowInput] = Field(min_length=1, max_length=200)


class SuiteInput(Strict):
    code: str = Field(min_length=1, max_length=64, pattern=r"^[a-z][a-z0-9_]*$")
    name: str = Field(min_length=1, max_length=120)
    description: str = Field(default="", max_length=2000)
    enabled: bool = True


class SuiteCasesInput(Strict):
    case_ids: list[int] = Field(min_length=1, max_length=100)


class CaseDependenciesInput(Strict):
    depends_on: list[int] = Field(default_factory=list, max_length=20)


# 测试用例 · 单步输入结构
# step_no 指定顺序，keyword_code 指定动作，element_id 指向目标控件。需要哪些参数由动作和所选分支共同决定。
# 编排器保存或校验的单条测试步骤模型：关键字决定动作类型，params 按 KEYWORD_SCHEMAS 二次校验。
class StepInput(Strict):
    # 步骤序号（1..500），决定用例内的串行执行顺序；Literal 约束仅接受已注册的 20 个关键字编码。
    step_no: int = Field(gt=0, le=500)
    keyword_code: Literal[
        "OPEN",
        "OPEN_PAGE",
        "LOGIN",
        "CLICK",
        "INPUT",
        "WAIT",
        "SELECT",
        "ASSERT",
        "EXTRACT",
        "HOVER",
        "SCROLL",
        "UPLOAD",
        "FRAME",
        "WAIT_NETWORK",
        # ---- 能力补齐 B1：接口断言、主动请求、库断言、数据准备 ----
        "REQUEST",
        "ASSERT_RESPONSE",
        "ASSERT_DB",
        "PICK_DATA",
        # ---- 能力补齐 B2：重复提交 / 幂等 ----
        "REPEAT_REQUEST",
        # ---- 能力补齐 B4：作用域（弹窗 / 抽屉 / 表格行）----
        "SCOPE",
    ]
    # 步骤归属哪个浏览器会话。同名会话共用一个 browser context（也就共用一份登录态）；
    # 不同名 = 不同的人。默认 default，旧用例不用改。
    session: str = Field(default="default", pattern=r"^[a-z][a-z0-9_]{0,15}$")
    # 板块：这条步骤属于哪个业务阶段（申请 / 审批 / 交接 / 归还 / 验收）。
    # 只是分组标签，不改变执行顺序（执行仍按 step_no），但报告按它聚合。
    # 同一板块的步骤必须连续——否则"第 3 板块失败"这句话就没有唯一含义。
    section: str | None = Field(default=None, max_length=60)

    # 有些动作直接操作浏览器，例如打开网址，无需引用元素；
    # CLICK 等操作是否需要元素由 validation 再判断。
    element_id: int | None = Field(default=None, gt=0)

    # params 是各操作共用的参数容器。INPUT 存要填写的值，
    # ASSERT 则存比较方式及期望。每种结构都有独立规则。
    params: dict[str, Any]

    # 两个状态编号分别约束执行前和执行后。留空只表示不额外检查该阶段，动作本身仍可能失败。
    precondition_state_id: int | None = Field(default=None, gt=0)
    expected_state_id: int | None = Field(default=None, gt=0)
    timeout_ms: int | None = Field(default=None, ge=100, le=120000)
    enabled: bool = True


class StepsInput(Strict):
    steps: list[StepInput] = Field(max_length=500)
# endregion


# region 测试用例 · 生成器输入、操作行与预览结果
ScenarioCode = Literal["LOGIN", "QUERY", "CREATE", "UPDATE", "DELETE", "FORM", "CUSTOM"]
GENERATE_SCENARIOS = ("LOGIN", "QUERY", "CREATE", "UPDATE", "DELETE", "FORM", "CUSTOM")

# 自动生成器只构造"通过浏览器页面操作"的步骤。REQUEST / ASSERT_RESPONSE / ASSERT_DB /
# PICK_DATA / OPEN / OPEN_PAGE / LOGIN / SCOPE 由场景规则或人工编排负责，不开放给操作行：
# 生成器的价值是让业务测试人员描述"点哪里、填什么、期望看到什么"，不是绕过前端。
GeneratedKeyword = Literal[
    "CLICK", "INPUT", "SELECT", "WAIT", "ASSERT", "HOVER", "SCROLL", "EXTRACT", "UPLOAD"
]
GENERATED_KEYWORDS = (
    "CLICK",
    "INPUT",
    "SELECT",
    "WAIT",
    "ASSERT",
    "HOVER",
    "SCROLL",
    "EXTRACT",
    "UPLOAD",
)

AssertKind = Literal[
    "row_exists", "row_missing", "row_count", "cell_equals", "cell_contains",
    "visible",
    "hidden",
    "text_equals",
    "text_contains",
    "value_equals",
    "url_contains",
    "text_matches",
    "number_equals",
    "number_between",
    "count_equals",
    "count_between",
]
ASSERT_KINDS = (
    "row_exists", "row_missing", "row_count", "cell_equals", "cell_contains",
    "visible",
    "hidden",
    "text_equals",
    "text_contains",
    "value_equals",
    "url_contains",
    "text_matches",
    "number_equals",
    "number_between",
    "count_equals",
    "count_between",
)


# 期望条件会被转换成 ASSERT 的参数。表格检查还要区分用于定位记录的列和要核对的列。
class GeneratedExpectation(Strict):
    """一条期望结果。

    断言目标与操作目标是两件事：点"删除"按钮，断言的却是那一行记录。
    所以 `target_element_id` 独立于操作行；不填才退回请求级 target_element_id / 操作元素。
    """

    kind: AssertKind
    key_field: str | None = Field(default=None,max_length=120)
    key_value: str | None = Field(default=None,max_length=512)
    column: str | None = Field(default=None,max_length=120)
    value: str | int | float | None = None
    tolerance: float | None = Field(default=None, ge=0, le=1000000)
    minimum: float | int | None = None
    maximum: float | int | None = None
    pattern: str | None = Field(default=None, max_length=256)
    target_element_id: int | None = Field(default=None, gt=0)


# 操作行描述用户意图。生成器可在其前面插入导航或等待，因此操作行序号不能直接作为步骤号。
# ── 从业务配置展开成可编辑的步骤 ──
# 用户配置中的一行可能展开为多步，例如先等元素出现，再执行输入。
class GeneratedOperation(Strict):
    """一条业务操作配置（不是最终步骤）。"""

    # 可选元素编号只是引用。生成时还要在当前项目目录里找到对应元素，
    # 才能判断这个操作是否允许。
    element_id: int | None = Field(default=None, gt=0)
    keyword_code: GeneratedKeyword
    params: dict[str, Any] = Field(default_factory=dict)
    # 只有 ASSERT 行用它：同一行既可以是"点/填"，也可以是"断言"，但断言内容不塞进 params。
    expectation: GeneratedExpectation | None = None
    # 该操作期望落在哪个页面。与当前页面不一致时必须由用户显式 navigate=True，
    # 生成器不根据元素 page_id 差异猜"这里应该跳转"——猜错就是刷新页面丢掉已填内容。
    page_id: int | None = Field(default=None, gt=0)
    navigate: bool = False

    # 主页、弹窗和抽屉可能同时出现同名按钮。scope 限定在哪个区域寻找，
    # 标题和序号进一步区分多个容器。
    scope: Literal["main", "dialog", "drawer"] = "main"
    scope_title: str | None = Field(default=None, max_length=120)
    scope_index: int | None = Field(default=None, ge=0, le=20)
    # 这一行在业务上负责什么。生成器不再靠"最后一条点击"猜语义：
    # 删除入口、确认、查询触发、提交、入口都由这里显式声明。
    purpose: Literal["entry", "edit", "trigger", "submit", "confirm", "delete"] | None = None
    # 点了这一行之后被测系统自己跳到了新页面：只更新页面上下文，不生成 OPEN_PAGE。
    # 没有这个声明的跨页操作仍然报错，避免把"配错页面"当成"系统会跳转"。
    expects_navigation: bool = False


# 自动生成测试步骤与用例所需的场景配置。操作行描述元素、关键字与测试数据，期望结果单独声明，供生成器补充断言。
class GenerateCaseInput(Strict):
    project_id: int = Field(gt=0)

    # 同一个场景代码在三处使用，前端选择配置字段，生成器选择规则，保存时用于追溯来源。
    scenario: ScenarioCode
    name: str = Field(min_length=1, max_length=120)
    description: str = Field(default="", max_length=2000)
    role_key: str | None = Field(default=None, min_length=1, max_length=64, pattern=r"^[a-z][a-z0-9_]*$")
    # LOGIN 场景可以不给页面：登录走项目的登录策略。其余场景必须有目标页面。
    page_id: int | None = Field(default=None, gt=0)
    auto_login: bool = True
    auto_navigate: bool = True
    auto_wait: bool = True
    section: str | None = Field(default=None, max_length=60)
    session: str = Field(default="default", pattern=r"^[a-z][a-z0-9_]{0,15}$")
    # FORM 专用：submit = 正常提交；validation = 故意留空后提交并验证提示文案。
    mode: Literal["submit", "validation"] = "submit"
    # None = 按场景默认（CREATE/UPDATE/DELETE/FORM 会改数据）。显式 false 只关掉标记，
    # 不关掉环境恢复——恢复与否是任务提交时的策略，不由用例自己决定。
    mutates: bool | None = None
    # 删除/更新场景里"被操作的那条记录"：用来先断言它存在，再断言它消失。
    target_element_id: int | None = Field(default=None, gt=0)
    # 场景专用的"业务用途元素"。规则靠它们展开入口、查询、提交、删除、确认，
    # 而不是从操作行顺序里推断语义；同一元素若已在操作行里点击，不会重复生成。
    entry_element_id: int | None = Field(default=None, gt=0)  # CREATE 新增入口 / UPDATE 编辑入口
    trigger_element_id: int | None = Field(default=None, gt=0)  # QUERY 查询按钮
    submit_element_id: int | None = Field(default=None, gt=0)  # CREATE/UPDATE/FORM 提交或保存
    delete_element_id: int | None = Field(default=None, gt=0)  # DELETE 删除按钮
    confirm_element_id: int | None = Field(default=None, gt=0)  # DELETE 确认按钮
    result_element_id: int | None = Field(default=None, gt=0)  # QUERY 查询结果（列表/统计文本）
    # QUERY 的查询触发方式：button = 点按钮触发；auto = 进入页面即自动查询。
    query_trigger: Literal["button", "auto"] = "button"
    # 确认按钮所在作用域：多数确认框是弹窗，少数是行内二次确认。
    confirm_scope: Literal["main", "dialog", "drawer"] = "dialog"
    confirm_scope_title: str | None = Field(default=None, max_length=120)
    confirm_scope_index: int | None = Field(default=None, ge=0, le=20)
    operations: list[GeneratedOperation] = Field(default_factory=list, max_length=80)
    assertions: list[GeneratedExpectation] = Field(default_factory=list, max_length=20)


# 确认保存时接收编辑后的完整步骤，避免重新生成时覆盖用户对预览的调整。
# 保存阶段接收最终步骤，不需要客户端把预览时的警告和来源当成执行指令。
class GeneratedCaseSaveInput(Strict):
    project_id: int = Field(gt=0)
    scenario: ScenarioCode
    name: str = Field(min_length=1, max_length=120)
    description: str = Field(default="", max_length=2000)
    mutates: bool
    steps: list[StepInput] = Field(min_length=1, max_length=500)


# 给预览界面解释某一步为什么出现。保存后的执行顺序由步骤本身决定，
# 不需要靠这些标签重新推断。
class GeneratedStepMeta(Strict):
    step_no: int = Field(gt=0, le=500)
    origin: Literal["USER", "AUTO_LOGIN", "AUTO_NAV", "AUTO_WAIT", "AUTO_ASSERT", "SCENARIO"]
    element_id: int | None = Field(default=None, gt=0)
    note: str = Field(default="", max_length=200)


class GeneratedWarning(Strict):
    code: str = Field(min_length=1, max_length=40)
    message: str = Field(min_length=1, max_length=300)
    step_no: int | None = Field(default=None, gt=0, le=500)
    element_id: int | None = Field(default=None, gt=0)
    operation_index: int | None = Field(default=None, ge=0, le=80)


class GeneratedSummary(Strict):
    total: int = Field(ge=0, le=500)
    auto_steps: int = Field(ge=0, le=500)
    user_steps: int = Field(ge=0, le=500)
    by_keyword: dict[str, int]


# 预览响应既要让用户能继续编辑，也要告诉用户哪些内容是平台补齐的，
# 因而步骤与说明分开传输。
class GeneratedCaseResult(Strict):
    scenario: ScenarioCode
    name: str = Field(min_length=1, max_length=120)
    description: str = Field(default="", max_length=2000)
    mutates: bool
    steps: list[StepInput] = Field(max_length=500)
    step_meta: list[GeneratedStepMeta] = Field(max_length=500)
    warnings: list[GeneratedWarning]
    summary: GeneratedSummary
# endregion


# region 关键字管理 · 关键字策略、执行配置与任务请求
# 测试关键字目录管理允许修改分类和收紧参数范围。KeywordPolicy 约束可选值、长度与超时，内置参数结构见 KEYWORD_SCHEMAS。
class KeywordPolicy(Strict):
    category: str = Field(min_length=1, max_length=30)
    excluded: list[str] = Field(default_factory=list, max_length=40)
    max_literal_length: int | None = Field(default=None, ge=1, le=20000)
    max_timeout_ms: int | None = Field(default=None, ge=100, le=120000)


class KeywordInput(Strict):
    description: str = Field(max_length=2000)
    enabled: bool
    policy: KeywordPolicy | None = None


# 自动化执行环境管理支持 Chromium、Firefox，以及有头和无头模式。默认超时时间和失败截图策略随任务冻结。
# 并发任务数量在领取时读取，修改上限无需重建排队中的任务。
class ExecutionInput(Strict):
    # 单 Worker 进程内最大并发任务数（1 或 2）；为 2 时仍要求分配在不同隔离环境上，同环境严格互斥。
    max_concurrent_tasks: int = Field(default=1, ge=1, le=2)
    browser: Literal["chromium", "firefox"] = "chromium"
    headless: bool = True
    step_timeout_ms: int = Field(default=10000, ge=100, le=120000)

    # 浏览器启动、整任务总耗时上限与单次截图采集的超时预算（单位：ms）。
    browser_start_timeout_ms: int = Field(default=30000, ge=1000, le=120000)
    task_timeout_ms: int = Field(default=1800000, ge=1000, le=3600000)
    screenshot_timeout_ms: int = Field(default=5000, ge=100, le=10000)

    # 截图策略：failure 仅在失败步骤取证，all 为每一步操作均保存页面截图。
    screenshot_policy: Literal["failure", "all"] = "failure"


# 执行任务 · 创建请求
# 提交测试任务前，先用 TaskInput 校验所选用例、执行轮次及环境。保存草稿后仍可由提交接口复核用例状态。
class TaskInput(Strict):
    project_id: int = Field(gt=0)
    repeat: int = Field(default=1, ge=1, le=10)
    case_ids: list[int] = Field(default_factory=list, max_length=100)
    suite_id: int | None = Field(default=None, gt=0)
    # 指定这次任务跑在哪台环境上（env_a/env_b/env_variant）。不给就由环境池按空闲顺序分配。
    # 定了就必须执行在它上面：指定的环境不空闲时明确失败，不悄悄改租别的环境——
    # 否则"这条证据来自 env_b"永远只是巧合。
    environment_code: str | None = Field(
        default=None, min_length=1, max_length=32, pattern=r"^[a-z][a-z0-9_]{0,31}$"
    )
    # 工作台的新提交入口用：true 表示"这次任务必须跑在受管环境上，结束后恢复默认数据"。
    # 冻结在任务快照里的策略与旧任务分开：旧用例的 mutates/snapshot_code 不再改变起点，
    # 也不在用例之间再次恢复。默认 false 走旧策略，历史请求的幂等指纹不受影响。
    restore_after_task: bool = False
    # 任务选择视口，浏览器由管理员统一配置，在提交时冻结。
    viewports: list[str] = Field(default_factory=lambda: [DEFAULT_VIEWPORT], min_length=1, max_length=6)

    # 逐个验证视口字符串。页面上显示的宽和高最终会用于创建浏览器窗口。
    @field_validator("viewports")
    @classmethod
    def _check_viewports(cls, value):
        for item in value:
            parse_viewport(item)
        if len(set(value)) != len(value):
            raise ValueError("视口不能重复")
        return value


class LocatorCheckInput(Strict):
    preparation_case_id: int | None = Field(default=None, gt=0)
    timeout_ms: int = Field(default=120000, ge=1000, le=120000)
# endregion


# region 账号、调度、缺陷和模板
# 用户与权限管理把创建、编辑和重置密码分成三种输入，避免修改角色时意外覆盖密码。
class UserCreate(Strict):
    username: str = Field(min_length=1, max_length=80, pattern=r"^[A-Za-z0-9_.-]+$")
    password: str = Field(min_length=12, max_length=256, repr=False, json_schema_extra={"writeOnly": True})
    role: Literal["admin", "tester"] = "tester"
    enabled: bool = True


class UserEdit(Strict):
    username: str = Field(min_length=1, max_length=80, pattern=r"^[A-Za-z0-9_.-]+$")
    role: Literal["admin", "tester"]
    enabled: bool


class PasswordReset(Strict):
    password: str = Field(min_length=12, max_length=256, repr=False, json_schema_extra={"writeOnly": True})


class CancelInput(Strict):
    reason: str = Field(min_length=1, max_length=500)


class ProbeInput(Strict):
    """单步试运行：跑到第几步、单步超时多少。"""

    step_no: int | None = Field(default=None, ge=1, le=50)
    timeout_ms: int | None = Field(default=None, ge=500, le=30000)


class ScheduleInput(Strict):
    """定时回归计划。间隔按秒存，界面负责换算成 秒/分/时/天。"""

    name: str = Field(min_length=1, max_length=120)
    case_ids: list[int] = Field(min_length=1, max_length=100)
    viewports: list[str] = Field(default_factory=lambda: [DEFAULT_VIEWPORT], min_length=1, max_length=6)
    repeat: int = Field(default=1, ge=1, le=10)
    interval_seconds: int = Field(ge=10, le=2592000)
    enabled: bool = True

    @field_validator("viewports")
    @classmethod
    def _check_viewports(cls, value):
        for item in value:
            parse_viewport(item)
        if len(set(value)) != len(value):
            raise ValueError("视口不能重复")
        return value


class ScheduleEdit(Strict):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    case_ids: list[int] | None = Field(default=None, min_length=1, max_length=100)
    viewports: list[str] | None = Field(default=None, min_length=1, max_length=6)
    repeat: int | None = Field(default=None, ge=1, le=10)
    interval_seconds: int | None = Field(default=None, ge=10, le=2592000)
    enabled: bool | None = None


class DefectCreate(Strict):
    """从一条发现立项。标题默认取发现标题，指纹由服务端从发现复制。"""

    finding_id: int = Field(gt=0)
    title: str | None = Field(default=None, max_length=200)
    description: str = Field(default="", max_length=4000)
    assignee_id: int | None = Field(default=None, gt=0)


class DefectEdit(Strict):
    status: Literal["NEW", "CONFIRMED", "FIXING", "FIXED", "VERIFIED", "CLOSED", "REJECTED"]
    description: str | None = Field(default=None, max_length=4000)
    assignee_id: int | None = Field(default=None, gt=0)


class CopyInput(Strict):
    name: str = Field(min_length=1, max_length=120)


class TemplateInput(Strict):
    project_id: int = Field(gt=0)
    name: str = Field(min_length=1, max_length=120)
    description: str = Field(default="", max_length=2000)
    steps: list[StepInput] = Field(min_length=1, max_length=500)
    enabled: bool = True


class ApplyTemplate(Strict):
    case_id: int = Field(gt=0)
    insert_after: int | None = Field(default=None, ge=0, le=500)


class SecretInput(Strict):
    name: str = Field(min_length=1, max_length=100, pattern=r"^[A-Za-z][A-Za-z0-9_.-]*$")
    value: str = Field(min_length=1, max_length=4096, repr=False, json_schema_extra={"writeOnly": True})
    enabled: bool = True
# endregion


# 关键字管理 · 参数对象的字段约束
# 默认拒绝未声明的关键字参数，拼写错误会在校验阶段暴露。
def obj(properties=None, required=None):
    return {
        "type": "object",
        "properties": properties or {},#如果传入非空只点就使用传入的,如果没有传入就返回空字典
        "required": required or [],#定义必填参数,如果没有必填参数就返回空列表
        "additionalProperties": False,#禁止传入没有在properties中定义的参数,防止用户填写错误的参数名
    }


STR = {"type": "string"}
NONEMPTY = {"type": "string", "minLength": 1, "maxLength": 4096}
KEY = {"type": "string", "pattern": r"^[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)*$"}
SECRET = obj({"secret_ref": {"type": "string", "pattern": "^[A-Za-z][A-Za-z0-9_.-]*$"}}, ["secret_ref"])
TERM_REF = obj({"term": KEY}, ["term"])
TEXT_VALUE = {"oneOf": [STR, TERM_REF]}
# 关键字管理 · 关键字参数规则
# KEYWORD_SCHEMAS 以操作编码索引。obj 声明对象字段和必填项，oneOf 用于区分同一操作的不同参数组合。
KEYWORD_SCHEMAS = {
    # 直接打开允许来源内的相对路径
    "OPEN": obj({"path": {"type": "string", "maxLength": 2048}}),
    # 按页面库登记的逻辑页面键（page_key）导航，解耦硬编码 URL
    "OPEN_PAGE": obj({"page": KEY}, ["page"]),
    # 按项目角色绑定（role_key）自动填充加密凭据并完成登录校验
    "LOGIN": obj({"role": {"type": "string", "pattern": "^[a-z][a-z0-9_]*$"}}, ["role"]),
    # 点击唯一可见元素；可选 check_state 用于复选框幂等勾选/取消勾选
    "CLICK": obj({"check_state":{"enum":["checked","unchecked"]}}),
    # 文本框输入：支持字面字符串、项目加密凭据引用（secret_ref）或业务术语（term）三种来源
    "INPUT": obj({"value": {"oneOf": [STR, SECRET, TERM_REF]}}, ["value"]),
    # 下拉框选择：支持原生 <select> 与 Element Plus 下拉面板，可选 query 触发远程搜索
    "SELECT": obj(
        {
            "by": {"enum": ["label", "value"]},
            "option": NONEMPTY,
            # 远程下拉：先输入这段文字触发 remote-method，再从面板里选
            "query": {"type": "string", "minLength": 1, "maxLength": 200},
        },
        ["by", "option"],
    ),
    "WAIT": {
        "oneOf": [
            obj(
                {
                    "kind": {"const": "fixed"},
                    "duration_ms": {"type": "integer", "minimum": 0, "maximum": 10000},
                },
                ["kind", "duration_ms"],
            ),
            obj({"kind": {"enum": ["visible", "hidden"]}}, ["kind"]),
            obj({"kind": {"const": "url_contains"}, "expected": NONEMPTY}, ["kind", "expected"]),
            obj(
                {"kind": {"const": "load_state"}, "state": {"enum": ["domcontentloaded", "load"]}},
                ["kind", "state"],
            ),
        ]
    },
    # 页面断言：覆盖表格同行核对（row_*/cell_*）、可见性、文本/输入值/URL、正则、数值容差与元素计数
    "ASSERT": {
        "oneOf": [
            # 表格行存在性断言：按定位列（key_field=key_value）检查当前页记录唯一存在或已不存在
            obj({"kind":{"enum":["row_exists","row_missing"]},"key_field":NONEMPTY,"key_value":NONEMPTY},
                ["kind","key_field","key_value"]),
            # 表格行数断言：检查当前页数据行总数
            obj({"kind":{"const":"row_count"},"expected":{"type":"integer","minimum":0}},["kind","expected"]),
            # 表格同行单元格断言：先按唯一键锁定同一行，再核对该行目标列（column）的值，防止跨行误判
            obj({"kind":{"enum":["cell_equals","cell_contains"]},"key_field":NONEMPTY,"key_value":NONEMPTY,
                 "column":NONEMPTY,"expected":NONEMPTY},["kind","key_field","key_value","column","expected"]),
            obj({"kind": {"enum": ["visible", "hidden"]}}, ["kind"]),
            obj(
                {
                    "kind": {"enum": ["text_equals", "text_contains", "value_equals", "url_contains"]},
                    "expected": TEXT_VALUE,
                },
                ["kind", "expected"],
            ),
            # 正则断言：用于"格式必须成立"的场合（编号、日期、金额格式）
            obj(
                {
                    "kind": {"const": "text_matches"},
                    "pattern": {"type": "string", "minLength": 1, "maxLength": 256},
                },
                ["kind", "pattern"],
            ),
            # 数值断言：只断言"元素存在"会漏掉金额算错、统计为 0、显示 NaN 这类问题
            obj(
                {
                    "kind": {"const": "number_equals"},
                    "expected": {"type": "number"},
                    "tolerance": {"type": "number", "minimum": 0, "maximum": 1000000},
                },
                ["kind", "expected"],
            ),
            obj(
                {
                    "kind": {"const": "number_between"},
                    "min": {"type": "number"},
                    "max": {"type": "number"},
                },
                ["kind", "min", "max"],
            ),
            # 集合断言：一段区域里匹配到几条（行数、卡片数、条目数）
            obj(
                {"kind": {"const": "count_equals"}, "expected": {"type": "integer", "minimum": 0}},
                ["kind", "expected"],
            ),
            obj(
                {
                    "kind": {"const": "count_between"},
                    "min": {"type": "integer", "minimum": 0},
                    "max": {"type": "integer", "minimum": 0},
                },
                ["kind", "min", "max"],
            ),
        ]
    },
    "EXTRACT": {
        "oneOf": [
            obj(
                {
                    "var": {"type": "string", "pattern": "^[A-Z][A-Z0-9_]{1,31}$"},
                    "source": {"const": "url"},
                    "pattern": {"type": "string", "maxLength": 256},
                    "group": {"type": "integer", "minimum": 0, "maximum": 9},
                },
                ["var", "source"],
            ),
            obj(
                {
                    "var": {"type": "string", "pattern": "^[A-Z][A-Z0-9_]{1,31}$"},
                    "source": {"enum": ["text", "value", "attr"]},
                    "attr": {"type": "string", "minLength": 1, "maxLength": 64},
                    "pattern": {"type": "string", "maxLength": 256},
                    "group": {"type": "integer", "minimum": 0, "maximum": 9},
                },
                ["var", "source"],
            ),
        ]
    },
    # 悬停：用于展开悬浮菜单、提示气泡这类"不点开就看不见"的交互
    "HOVER": obj(),
    # 滚动：四种模式各自能用一句话说清
    "SCROLL": {
        "oneOf": [
            # 滚到元素可见（需要引用元素）
            obj({"mode": {"const": "element"}}, ["mode"]),
            obj({"mode": {"const": "top"}}, ["mode"]),
            obj({"mode": {"const": "bottom"}}, ["mode"]),
            obj(
                {
                    "mode": {"const": "delta"},
                    "delta_y": {"type": "integer", "minimum": -20000, "maximum": 20000},
                },
                ["mode", "delta_y"],
            ),
        ]
    },
    # 上传：路径只能是"上传根目录"下的相对路径，绝对路径与越界路径一律拒绝
    "UPLOAD": obj(
        {
            "files": {
                "type": "array",
                "items": {"type": "string", "minLength": 1, "maxLength": 320},
                "minItems": 1,
                "maxItems": 10,
            },
            "clear": {"type": "boolean"},
        },
        ["files"],
    ),
    # 切帧：进入 iframe 或回到主文档
    "FRAME": {
        "oneOf": [
            obj({"action": {"const": "main"}}, ["action"]),
            obj(
                {"action": {"const": "enter"}, "by": {"enum": ["url", "name"]}, "value": NONEMPTY},
                ["action", "by", "value"],
            ),
        ]
    },
    # 等网络：等"安静"或等某个响应真的回来
    "WAIT_NETWORK": {
        "oneOf": [
            obj(
                {
                    "kind": {"const": "idle"},
                    "timeout_ms": {"type": "integer", "minimum": 0, "maximum": 60000},
                },
                ["kind"],
            ),
            obj(
                {
                    "kind": {"const": "response"},
                    "url_contains": NONEMPTY,
                    "status": {"type": "integer", "minimum": 100, "maximum": 599},
                },
                ["kind", "url_contains"],
            ),
        ]
    },
    # ---- 能力补齐 B1 ----
    # 主动请求：以当前登录态在页面上下文里 fetch 同源接口。
    # 只收相对路径——平台是验收工具，不该变成打外部的跳板。
    "REQUEST": obj(
        {
            "method": {"enum": ["GET", "POST", "PUT", "PATCH", "DELETE"]},
            "url": {"type": "string", "minLength": 1, "maxLength": 2048},
            # JSON 文本而不是对象：表单只认五种形状，对象会静默渲染成空框
            "body": {"type": "string", "maxLength": 8000},
            "var": {"type": "string", "pattern": "^[A-Z][A-Z0-9_]{1,31}$"},
            # ["X-Requested-With=XMLHttpRequest"]；Authorization 默认从 cookie 的 token 自动挂
            "headers": {"type": "array", "items": {"type": "string", "maxLength": 400}, "maxItems": 10},
            "timeout_ms": {"type": "integer", "minimum": 100, "maximum": 60000},
        },
        ["method", "url", "var"],
    ),
    # 接口断言：RuoYi 的失败是 HTTP 200 + body.code=403，只看 status 等于什么都没看
    "ASSERT_RESPONSE": obj(
        {
            "url_contains": NONEMPTY,
            "method": {"enum": ["GET", "POST", "PUT", "PATCH", "DELETE"]},
            "status": {"type": "integer", "minimum": 100, "maximum": 599},
            # 点号取值：code / data.total / rows.0.loanCode
            "body_path": {"type": "string", "maxLength": 160},
            "equals": {"type": "string", "maxLength": 512},
            "within_ms": {"type": "integer", "minimum": 0, "maximum": 60000},
        },
        ["url_contains"],
    ),
    # 库断言：只读 SELECT，期望若干"字段=值"，或期望行数
    "ASSERT_DB": obj(
        {
            "sql": {"type": "string", "maxLength": 4000},
            # ["CODE=LOAN_CODE"]：左是 SQL 里的 :CODE，右是运行变量名
            "params": {"type": "array", "items": {"type": "string", "maxLength": 200}, "maxItems": 20},
            # ["loan_status=RETURNED", "inspection_status=PASSED"]：首行逐字段比对
            "expect": {"type": "array", "items": {"type": "string", "maxLength": 400}, "maxItems": 20},
            "expect_rows": {"type": "integer", "minimum": 0, "maximum": 100},
            # 轮询：业务最终一致需要时间，一次性查会假红
            "within_ms": {"type": "integer", "minimum": 0, "maximum": 60000},
            # true 时忽略 sql，跑项目 Profile 里的全部不变量
            "invariants": {"type": "boolean"},
        },
        [],
    ),
    # 数据准备：按业务条件挑一行，把列写进变量。挑不到记 SKIP 而不是 FAIL。
    "PICK_DATA": obj(
        {
            "sql": {"type": "string", "minLength": 1, "maxLength": 4000},
            "params": {"type": "array", "items": {"type": "string", "maxLength": 200}, "maxItems": 20},
            # ["DEVICE_CODE=asset_code", "MANAGER=manager_user"]
            "into": {
                "type": "array",
                "items": {"type": "string", "maxLength": 200},
                "minItems": 1,
                "maxItems": 10,
            },
            "timeout_ms": {"type": "integer", "minimum": 100, "maximum": 60000},
        },
        ["sql", "into"],
    ),
    # 重复提交：同一请求连发 N 次，断言"只有 k 次生效"。
    # 32 个写接口没有 @RepeatSubmit，点两次会怎样只有连发两次才知道。
    "REPEAT_REQUEST": obj(
        {
            "method": {"enum": ["GET", "POST", "PUT", "PATCH", "DELETE"]},
            "url": {"type": "string", "minLength": 1, "maxLength": 2048},
            "body": {"type": "string", "maxLength": 8000},
            "headers": {"type": "array", "items": {"type": "string", "maxLength": 400}, "maxItems": 10},
            "var": {"type": "string", "pattern": "^[A-Z][A-Z0-9_]{1,31}$"},
            "times": {"type": "integer", "minimum": 2, "maximum": 5},
            "interval_ms": {"type": "integer", "minimum": 0, "maximum": 5000},
            # 怎么算"成功"：默认看 HTTP 2xx；给了 success_path 就看响应体字段
            "success_path": {"type": "string", "maxLength": 80},
            "success_value": {"type": "string", "maxLength": 120},
            "expect_success": {"type": "integer", "minimum": 0, "maximum": 5},
        },
        ["method", "url", "var", "times"],
    ),
    # 作用域：限定后续步骤在哪个子树里找元素。
    # 弹窗与表格行是同一个问题的两面——"页面上有多个同名东西，我要明确的那一个"。
    "SCOPE": {
        "oneOf": [
            obj({"mode": {"const": "main"}}, ["mode"]),
            obj(
                {
                    "mode": {"enum": ["dialog", "drawer"]},
                    # 标题是唯一稳定的区分方式：同页可能同时挂两个 dialog
                    "title_contains": {"type": "string", "minLength": 1, "maxLength": 120},
                    "index": {"type": "integer", "minimum": 0, "maximum": 20},
                },
                ["mode"],
            ),
            obj(
                {
                    "mode": {"const": "css"},
                    # 只收一段 CSS（Playwright 扩展可用：:has-text() / :visible）
                    "value": {"type": "string", "minLength": 1, "maxLength": 500},
                    "index": {"type": "integer", "minimum": 0, "maximum": 20},
                },
                ["mode", "value"],
            ),
        ]
    },
}

# 页面状态可按全部满足或任一满足组合条件，前置与后置检查复用同一规则结构。
RULE_SCHEMA = obj(
    {
        "match": {"enum": ["all", "any"]},
        "conditions": {
            "type": "array",
            "minItems": 1,
            "maxItems": 30,
            "items": {
                "oneOf": [
                    obj(
                        {"type": {"enum": ["url_contains", "url_equals", "url_regex"]}, "value": NONEMPTY},
                        ["type", "value"],
                    ),
                    obj(
                        {
                            "type": {"enum": ["element_visible", "element_hidden"]},
                            "element_id": {"type": "integer", "minimum": 1},
                        },
                        ["type", "element_id"],
                    ),
                    obj(
                        {
                            "type": {"enum": ["text_present", "text_absent"]},
                            "element_id": {"type": "integer", "minimum": 1},
                            "expected_text": STR,
                        },
                        ["type", "element_id", "expected_text"],
                    ),
                ]
            },
        },
    },
    ["match", "conditions"],
)

# 关键字管理 · 内置操作说明
# 说明文字供目录展示。动作参数查 KEYWORD_SCHEMAS，执行方法由 Engine.EXECUTORS 按相同编码查找。
DESCRIPTIONS = {
    "OPEN": "打开项目允许来源内路径；导航成功不等于登录成功。",
    "OPEN_PAGE": "按逻辑页面键导航；路由由页面库解析，步骤不含字面路径。",
    "LOGIN": "使用已绑定的角色登录，按项目设置验证登录结果。",
    "CLICK": "等待唯一可见可操作元素并点击；不自动选择多匹配项。",
    "INPUT": "清空后输入；敏感元素必须使用项目凭据 secret_ref。",
    "WAIT": "在本步骤总预算内固定或条件等待；固定等待不超过 10 秒。",
    "SELECT": "原生下拉 label/value；Element Plus 仅 label，限定当前控件面板。",
    "ASSERT": "重试检查可见、隐藏、文本、正则、数值、匹配条数或 URL；保存实际与期望。",
    "EXTRACT": "从页面元素或当前地址提取文本并按正则取值，写入本次运行的变量供后续步骤使用。",
    "REQUEST": "以当前登录态在页面上下文发一次同源请求（只收相对路径）；状态码与响应体写入变量。",
    "ASSERT_RESPONSE": "断言某个已发生的接口响应的状态码或响应体字段；RuoYi 的 403 藏在 body.code 里。",
    "ASSERT_DB": "只读 SQL 断言：期望若干字段值或行数，支持轮询与项目级不变量。",
    "PICK_DATA": "按业务条件从被测库挑一行数据写入变量；挑不到记 SKIP，不是失败。",
    "REPEAT_REQUEST": "同一请求连发 N 次，按成功次数判定幂等；结果逐次记入变量与证据。",
}
