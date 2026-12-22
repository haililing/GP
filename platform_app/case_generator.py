"""规则式测试用例自动生成引擎（case_generator.py）。

职责概述：
1. 资源目录加载（load_catalog）：从数据库读取当前项目的页面（含角色可见菜单配置）、元素（含表格字段/复选框等业务控件元数据）、角色绑定与关键字状态，组装为纯内存快照 Catalog。
2. 七种业务场景规则展开（_Builder.build）：支持 LOGIN / QUERY / CREATE / UPDATE / DELETE / FORM / CUSTOM 七类场景，
   根据用户配置的业务意图自动补齐前置登录（LOGIN）、页面导航（OPEN_PAGE）、弹窗或抽屉作用域切换（SCOPE）、首步元素可见等待（WAIT）以及结果断言（ASSERT，含表格按唯一编号锁定同一行校验）。
3. 零副作用预览与保存同标校验（generate）：生成阶段不读取明文口令、不写库，并在返回草稿前复用 validate_steps 完成完整合法性核验。
"""

from __future__ import annotations

import regex
from dataclasses import dataclass

from .contracts import (
    KEYWORD_SCHEMAS,
    GenerateCaseInput,
    GeneratedCaseResult,
    StepInput,
)
from .errors import AppError
from .validation import TABLE_KINDS, check_schema, keyword_needs_element, validate_business_step

MAX_STEPS = 500
MAX_OPERATIONS = 80

# 场景默认是否改数据。FORM 的异常校验也算改数据：它有可能意外提交成功，
# 因此默认值不能因为"预期失败"就变成 false——那等于关掉数据恢复保护。
MUTATING_SCENARIOS = frozenset({"CREATE", "UPDATE", "DELETE", "FORM"})

SCOPE_LABEL = {"dialog": "弹窗", "drawer": "抽屉"}

# 业务用途 → 中文标签。这些用途决定"哪一步是入口、哪一步是提交、哪一步是删除"，
# 而不是靠操作行顺序里最后一条 CLICK 去猜。
PURPOSE_LABEL = {
    "entry": "新增/编辑入口",
    "edit": "编辑入口",
    "trigger": "查询触发",
    "submit": "提交/保存",
    "confirm": "确认",
    "delete": "删除入口",
}

# 会被算作"填写/修改"的关键字：判断 CREATE/UPDATE 有没有真实数据改动。
FILL_KEYWORDS = frozenset({"INPUT", "SELECT", "UPLOAD"})


def fail(message):
    """与 validation.fail 同一个错误码，前端按同一套提示渲染。"""
    raise AppError("VALIDATION_ERROR", message)


# region 测试用例 · 用例生成所需的项目资源

@dataclass(frozen=True)
class PageInfo:
    id: int
    name: str
    page_key: str | None
    path: str
    enabled: bool
    menu_labels: dict | None = None


@dataclass(frozen=True)
class ElementInfo:
    id: int
    page_id: int
    name: str
    control_type: str
    allowed_actions: tuple[str, ...]
    input_constraints: dict
    sensitive: bool
    enabled: bool
    business: dict | None = None


@dataclass(frozen=True)
class RoleInfo:
    role_key: str
    secret_name: str

    @property
    def username_secret(self):
        return f"{self.secret_name}.username"

    @property
    def password_secret(self):
        return f"{self.secret_name}.password"


# 本次生成可使用的资源目录。通过标识查找对象，避免用页面上可能重复的显示名猜测。
@dataclass(frozen=True)
class Catalog:
    """一次生成需要的全部项目配置，纯数据。"""

    project_id: int
    pages: dict
    elements: dict
    roles: dict
    # 目录只需要判断凭据是否已配置，规则层不需要读取明文。
    secrets: frozenset
    keywords: dict
    terms: dict
    login_strategy: dict | None

    def page(self, page_id, label):
        row = self.pages.get(page_id)
        if row is None:
            fail(f"{label}：页面不存在或不属于当前项目（#{page_id}）")
        return row

    def element(self, element_id, label):
        row = self.elements.get(element_id)
        if row is None:
            fail(f"{label}：元素不存在或不属于当前项目（#{element_id}）")
        return row

    def keyword_enabled(self, code):
        return bool(self.keywords.get(code))


# 生成前一次性读取项目资源。规则层只使用这份目录，角色凭据保留引用名。
def load_catalog(project_id):
    """读项目配置。只有这里碰数据库；规则计算全在 generate() 里。"""
    from .models import Element, Keyword, Page, ProjectProfile, RoleBinding, SecretConfig, Term, db

    profile = db.session.scalar(db.select(ProjectProfile).where(ProjectProfile.project_id == project_id))
    pages = {
        row.id: PageInfo(row.id, row.name, row.page_key, row.path or "/", bool(row.enabled),row.menu_labels)
        for row in db.session.scalars(db.select(Page).where(Page.project_id == project_id))
    }
    elements = {
        row.id: ElementInfo(
            row.id,
            row.page_id,
            row.name,
            row.control_type,
            tuple(row.allowed_actions or ()),
            dict(row.input_constraints or {}),
            bool(row.sensitive),
            bool(row.enabled),
            row.business,
        )
        for row in db.session.scalars(db.select(Element).where(Element.project_id == project_id))
    }
    roles = {
        row.role_key: RoleInfo(row.role_key, row.secret_name)
        for row in db.session.scalars(db.select(RoleBinding).where(RoleBinding.project_id == project_id))
    }
    secrets = frozenset(
        row.name
        for row in db.session.scalars(
            db.select(SecretConfig).where(
                SecretConfig.project_id == project_id, SecretConfig.enabled.is_(True)
            )
        )
    )
    keywords = {row.code: bool(row.enabled) for row in db.session.scalars(db.select(Keyword))}
    terms = {
        row.term_key: row.term_value
        for row in db.session.scalars(db.select(Term).where(Term.project_id == project_id))
    }
    return Catalog(
        project_id=project_id,
        pages=pages,
        elements=elements,
        roles=roles,
        secrets=secrets,
        keywords=keywords,
        terms=terms,
        login_strategy=dict(profile.login_strategy or {}) if profile else None,
    )
# endregion


# region 测试用例 · 生成过程中的步骤与告警

@dataclass
class _Step:
    keyword_code: str
    params: dict
    element_id: int | None
    # origin 与 operation_index 用于把自动补齐的步骤和用户输入的操作区分开，便于预览时追溯来源。
    origin: str
    note: str = ""
    operation_index: int | None = None

    # 转成通用步骤结构。来源说明单独存入预览元数据，执行器只接收正式步骤字段。
    def dump(self, step_no, session, section):
        return {
            "step_no": step_no,
            "keyword_code": self.keyword_code,
            "session": session,
            "section": section,
            "element_id": self.element_id,
            "params": dict(self.params),
            "precondition_state_id": None,
            "expected_state_id": None,
            "timeout_ms": None,
            "enabled": True,
        }


@dataclass
class _Warning:
    code: str
    message: str
    # step_index 指向已展开的步骤，operation_index 指向用户表单行。补入等待后两者可能不同。
    step_index: int | None = None
    element_id: int | None = None
    operation_index: int | None = None
# endregion


# 一次预览对应一个构建器，跟踪当前页面、容器和已经生成的步骤。
class _Builder:
    """把一份配置展开成步骤序列。所有判断都在这里，全是纯内存操作。"""

    # region 用例构建与场景分发
    def __init__(self, request, catalog):
        # request 是用户本次填写的场景、操作和期望。
        # catalog 是这个项目已登记的页面、角色、元素和可用关键字。
        self.request = request
        self.catalog = catalog

        # steps 收集最终执行顺序，warnings 收集需要用户留意的情况。
        # 警告允许继续预览，无法执行的配置则会触发 fail。
        self.steps: list[_Step] = []
        self.warnings: list[_Warning] = []

        # 页面回答“当前访问哪个地址”，作用域回答“在这个页面的哪个容器中查找”。
        # 同一页面可以先操作列表，再进入弹窗。
        self.current_scope = "main"
        self.current_page: int | None = None

        # logged_in 标记是否已经生成登录步骤，waited 标记是否补过自动等待，
        # page_noted 避免重复提示初始页面。这里还没有真的打开浏览器。
        self.logged_in = False
        self.waited = False
        self.page_noted = False

        # 例如用户第 1 行配置 INPUT，前面补了 LOGIN 和 WAIT，
        # 操作下标 0 就要映射到生成步骤下标 2。
        # 操作行下标 → 步骤下标；业务用途 → 步骤下标。两者是场景规则判断顺序的依据。
        self.op_steps: dict[int, int] = {}
        self.purpose_steps: dict[str, int] = {}


    def warn(self, code, message, step_index=None, element_id=None, operation_index=None):
        self.warnings.append(_Warning(code, message, step_index, element_id, operation_index))

    # 所有来源的步骤集中加入序列，方便预览时区分用户配置、场景补齐和自动等待。
    def add(self, keyword, params, element_id, origin, note="", operation_index=None, label=None):
        # 自动补出的步骤也走参数校验，避免规则生成了引擎不认识的组合。
        # label 用于说明哪一项配置出错。
        try:
            check_schema(params, KEYWORD_SCHEMAS[keyword])
        except AppError as exc:
            fail(f"{label}：{exc.message}" if label else exc.message)
        self.steps.append(_Step(keyword, dict(params), element_id, origin, note, operation_index))
        return len(self.steps) - 1


    # 自动生成测试步骤与用例时，场景决定操作顺序。按配置补齐登录和导航，再把测试数据与期望结果分别转成操作和断言。
    def build(self):
        self._check_request()
        scenario = self.request.scenario

        # 登录场景本身就是要验证登录。如果又执行后面的自动登录逻辑，用户会被要求登录两次。
        if scenario == "LOGIN":
            self._emit_login("登录场景")
            self._emit_assertions("登录后")
        else:
            # 普通业务场景可先补登录。纯登录场景在上一个分支已经处理，避免生成两次登录。
            if self.request.auto_login:
                self._emit_login("自动登录")
            elif scenario != "CUSTOM":
                self.warn(
                    "LOGIN_SKIPPED",
                    "未生成登录步骤。每条用例使用独立浏览器上下文，请确认无需登录即可访问。",
                )
            if self.request.auto_navigate:
                self._emit_navigation(self.request.page_id, "自动导航")

            # 登录场景已单独处理。其余场景按业务规则展开，自定义场景沿用用户给定的操作顺序。
            if scenario == "QUERY":
                self._build_query()
            elif scenario == "CREATE":
                self._build_entry("新增")
            elif scenario == "UPDATE":
                self._build_entry("更新")
            elif scenario == "DELETE":
                self._build_delete()
            elif scenario == "FORM":
                self._build_form()
            else:
                self._emit_operations()
                self._restore_scope()
                self._emit_assertions("期望结果")
        # 退出临时的弹窗或抽屉范围，防止后续定位仍被限制在旧容器里。
        self._restore_scope()
        self._note_guardrails()
        return self._finish()

    # 在追加第一条步骤之前检查场景的必填项，避免对缺少页面或角色的配置产生半份预览。
    def _check_request(self):
        req = self.request
        if len(req.operations) > MAX_OPERATIONS:
            fail(f"操作行最多 {MAX_OPERATIONS} 条")
        if req.scenario == "LOGIN":
            if not req.role_key:
                fail("登录场景必须指定登录角色（role_key）")
            if req.operations:
                fail("登录场景只生成登录步骤，不接收操作行；登录后的业务操作请使用 CUSTOM 场景")
            return
        needs_page = req.scenario != "CUSTOM" or req.auto_navigate
        if needs_page and req.page_id is None:
            fail("当前场景必须指定目标页面（page_id）")
        if req.page_id is not None:
            target = self.catalog.page(req.page_id, "目标页面")
            if req.auto_login and req.role_key and target.menu_labels and req.role_key not in target.menu_labels:
                fail("所选角色未登记该页面，请核对页面的角色菜单配置")
        if req.auto_login and not req.role_key:
            fail("开启自动登录时必须指定登录角色（role_key）")
        if not req.operations and not req.assertions and req.scenario != "DELETE":
            fail("当前场景至少需要一条操作或一条期望结果")
        if req.scenario == "FORM" and req.mode == "validation" and not req.assertions:
            fail("表单异常校验必须配置至少一条错误提示断言，否则提交后没有可判定的结果")
        if req.scenario == "DELETE" and req.target_element_id is None:
            fail("删除场景必须指定 target_element_id（被删除的记录/行），用于删除前确认存在、删除后确认消失")
        if req.confirm_scope == "main" and (req.confirm_scope_title or req.confirm_scope_index is not None):
            fail("confirm_scope=main 时不需要 confirm_scope_title / confirm_scope_index")
    # endregion

    # region 场景触发动作与顺序约束
    # 点击动作本身看不出用途。通过显式用途识别入口、提交或确认，避免猜错按钮。
    def _purpose_row(self, purpose, element_id=None):
        """找业务用途对应的操作行。

        两种声明等价：把操作行的 purpose 标成该用途，或把该元素填进顶层
        entry/trigger/submit/delete/confirm 字段。用户在同一元素上点了按钮却没有
        声明用途也认——同一个元素上的一次点击就是那件事，但绝不从"最后一条
        CLICK"反推语义。
        """
        for index, op in enumerate(self.request.operations):
            if op.purpose == purpose:
                return index
            if (
                element_id is not None
                and op.keyword_code == "CLICK"
                and op.element_id == element_id
                and op.purpose in (None, purpose)
            ):
                return index
        return None

    def _scenario_click(self, element_id, label, note, scope="main", scope_title=None, scope_index=None):
        """生成一条规则补充的点击（入口 / 查询 / 提交 / 删除 / 确认）。"""
        element = self._resolve_element(element_id, True, label, "CLICK")
        self._ensure_page(element, label)
        entered = scope != "main" and self.current_scope != scope
        if entered:
            params = {"mode": scope}
            if scope_title:
                params["title_contains"] = scope_title
            if scope_index is not None:
                params["index"] = scope_index
            self.add("SCOPE", params, None, "SCENARIO", f"进入{SCOPE_LABEL[scope]}作用域")
            self.current_scope = scope
        if self.current_scope == "main" and self._should_wait(element, "CLICK"):
            self.add("WAIT", {"kind": "visible"}, element.id, "AUTO_WAIT", "首个操作前等待元素可见")
            self.waited = True
        index = self.add("CLICK", {}, element.id, "SCENARIO", note, label=label)
        if entered:
            self.add("SCOPE", {"mode": "main"}, None, "SCENARIO", "恢复主作用域")
            self.current_scope = "main"
        return index

    def _ensure_page(self, element, label):
        """规则补充的步骤不替用户导航：元素不在当前页面就说明配置有误。"""
        if self.current_page is None:
            self.current_page = element.page_id
            return
        if element.page_id != self.current_page:
            page = self.catalog.page(element.page_id, label)
            current = self.catalog.pages.get(self.current_page)
            current_name = current.name if current else f"#{self.current_page}"
            fail(
                f"{label}：元素「{element.name}」属于页面「{page.name}」，与当前页面「{current_name}」不同；"
                "规则补充的步骤不会自动插入导航，请换用当前页面的控件，或用操作行显式声明导航"
            )

    def _require_assertion_after(self, step_index, message):
        for index, step in enumerate(self.steps):
            if index > step_index and step.keyword_code == "ASSERT":
                return
        fail(message)

    def _last_fill_index(self):
        last = None
        for index, step in enumerate(self.steps):
            if step.keyword_code in FILL_KEYWORDS:
                last = index
        return last
    # endregion

    # region 查询与结果断言
    def _build_query(self):
        req = self.request

        # trigger_row 是用户操作行的位置。存在显式触发动作就复用它，
        # 不能再额外点击一次查询按钮。
        trigger_row = self._purpose_row("trigger", req.trigger_element_id)
        self._emit_operations()
        if trigger_row is not None:
            # 自动查询表示进入页面后网站会自行查询。用户又指定一行点击触发时，
            # 生成器必须指出配置冲突。
            if req.query_trigger == "auto":
                fail(
                    f"第 {trigger_row + 1} 行操作已标记为查询触发，但 query_trigger=auto（进入页面即自动查询）；"
                    "两种触发方式只能选一种"
                )
            trigger_step = self.op_steps[trigger_row]
        elif req.query_trigger == "auto":
            if req.trigger_element_id is not None:
                fail("自动查询与查询按钮不能同时配置")
            self.warn(
                "QUERY_AUTO_TRIGGER",
                "按进入页面即自动查询生成：不产出查询点击步骤，请确认该页面进入后确实会自行发起查询",
            )
            trigger_step = None
        elif req.trigger_element_id is not None:
            trigger_step = self._scenario_click(req.trigger_element_id, "查询触发", "查询触发：点击查询按钮")
        else:
            fail(
                '查询场景必须指定查询触发按钮（trigger_element_id），或把那条点击操作标记为 purpose="trigger"；'
                '页面进入即自动查询请设 query_trigger="auto"'
            )
        self._restore_scope()
        self._emit_assertions("查询结果")
        self._require_result_assertion(trigger_step)

    # 查询结果必须在触发动作之后检查。仅验证输入框中保留了筛选值，无法证明查询已经生效。
    def _require_result_assertion(self, trigger_step):
        req = self.request
        if not req.assertions:
            fail(
                "查询场景必须配置至少一条针对查询结果的期望结果（assertions），只登录或只导航不能证明查询生效"
            )

        # 将输入条件和触发控件从结果候选中排除。输入框里有目标编号，只能证明输入动作生效。
        used = {op.element_id for op in req.operations if op.element_id}
        used |= {req.trigger_element_id, req.entry_element_id, req.submit_element_id}
        used.discard(None)

        # 逐项检查期望的目标。若用户只配置了查询动作而没有检查查询结果，就不能证明查对了数据。
        for expectation in req.assertions:
            target = expectation.target_element_id or req.result_element_id or req.target_element_id
            if target is None or target in used:
                continue
            if trigger_step is None:
                return
            if any(
                index > trigger_step and step.keyword_code == "ASSERT" and step.element_id == target
                for index, step in enumerate(self.steps)
            ):
                return
        fail(
            "查询场景的期望结果必须落在查询结果上：请用 result_element_id 或 assertions[].target_element_id "
            "指向结果列表/统计文本，且断言位于查询触发之后；断言查询条件或按钮本身不算验证"
        )
    # endregion

    # region 新增、修改、表单提交与删除
    # 新增与修改共用表单流程，入口动作和提交后的期望结果由场景配置提供。
    def _build_entry(self, action):
        """CREATE / UPDATE：入口 → 填写 → 提交 → 验证。"""
        req = self.request

        # creating 用来区分两种业务含义。新增通常从空表单开始，
        # 修改则要说明正在改哪个对象。
        creating = action == "新增"
        entry_row = self._purpose_row("entry", req.entry_element_id)
        if entry_row is None and not creating:
            entry_row = self._purpose_row("edit", req.entry_element_id)
        if entry_row is None and req.entry_element_id is not None:
            self._scenario_click(
                req.entry_element_id,
                "新增入口" if creating else "编辑入口",
                ("新增入口：点击进入新增表单" if creating else "编辑入口：点击进入编辑表单"),
            )
        self._emit_operations()
        # 修改操作需要明确正在编辑哪条数据；新增场景则没有现成的目标记录。
        if (
            not creating
            and req.target_element_id is None
            and req.entry_element_id is None
            and entry_row is None
        ):
            fail(
                "更新场景必须指定被修改的记录（target_element_id）或编辑入口（entry_element_id），否则无法确定改哪一条"
            )
        entry_step = self.purpose_steps.get("entry", self.purpose_steps.get("edit"))

        # 最后一次填写的位置是判断顺序的分界线。前面的入口应先出现，提交则要在填写完成以后。
        last_fill = self._last_fill_index()
        if last_fill is None:
            fail(
                f"{action}场景至少要有一条填写/选择操作（INPUT / SELECT / UPLOAD）；"
                f"只有点击和断言不构成{action}，请补数据或改用 CUSTOM 场景"
            )
        if entry_step is not None and entry_step > last_fill:
            fail(f"入口点击排在填写之后；{action}顺序必须是进入表单、填写、提交、验证")
        submit_row = self._purpose_row("submit", req.submit_element_id)
        if submit_row is not None:
            # 从 op_steps 取生成后的真实位置，再与最后一次填写比较。
            # 不能把配置行号与已经插入等待的步骤号直接比较。
            submit_step = self.op_steps[submit_row]
            # 确认最后一次填写发生在保存之前，否则后面的修改不会进入本次提交。
            if submit_step < last_fill:
                fail(
                    f"第 {submit_row + 1} 行提交/保存排在填写字段之前；"
                    f"{action}顺序必须是进入表单、填写、提交、验证"
                )
        elif req.submit_element_id is not None:
            submit_step = self._scenario_click(
                req.submit_element_id,
                "提交" if creating else "保存",
                ("提交：点击提交按钮" if creating else "保存：点击保存按钮"),
            )
        else:
            fail(
                f'{action}场景必须指定提交/保存按钮（submit_element_id），或把那条点击操作标记为 purpose="submit"；'
                "没有提交动作不会产生数据变更"
            )
        self._restore_scope()
        self._emit_assertions("结果验证")
        self._require_assertion_after(
            submit_step,
            f"{action}场景必须在提交/保存之后验证结果（成功提示、列表新行或字段新值），"
            "提交前的断言不能证明操作成功",
        )

    # 表单支持正常提交和输入校验两种场景，后一种需要检查页面是否给出预期提示。
    def _build_form(self):
        req = self.request
        self._emit_operations()
        submit_row = self._purpose_row("submit", req.submit_element_id)
        if submit_row is not None:
            submit_step = self.op_steps[submit_row]
        elif req.submit_element_id is not None:
            submit_step = self._scenario_click(req.submit_element_id, "提交", "提交：点击提交按钮")
        else:
            fail(
                '表单场景必须指定提交按钮（submit_element_id），或把那条点击操作标记为 purpose="submit"；'
                "没有提交动作的表单验证没有意义"
            )

        # 正常提交需要验证成功结果。异常校验允许故意留空，
        # 用用户配置的提示内容判断表单有没有拦截。
        if req.mode == "submit":
            self._restore_scope()
        self._emit_assertions("提交结果")
        label = "异常校验" if req.mode == "validation" else "正常提交"
        self._require_assertion_after(
            submit_step,
            f"表单{label}必须在提交之后验证结果（成功提示或字段校验错误文案），提交前的断言不能证明提交结果",
        )

    # 删除前先确认目标存在，防止把原本就不存在的记录判为删除成功。
    def _build_delete(self):
        req = self.request

        # trigger_row 对应危险动作的入口，
        # confirm_row 对应后面的确认按钮，二者用途不同。
        trigger_row = self._purpose_row("delete", req.delete_element_id)
        if trigger_row is None and req.delete_element_id is None:
            fail(
                '删除场景必须指定删除入口（delete_element_id），或把那条点击操作标记为 purpose="delete"；'
                "生成器不再用最后一条点击推断删除入口"
            )
        if trigger_row is None:
            self._emit_operations()
            self._delete_visible()
            self.purpose_steps["delete"] = self._scenario_click(
                req.delete_element_id, "删除入口", "删除入口：点击删除按钮"
            )
        else:
            self._emit_operations(range(0, trigger_row))
            self._delete_visible()
            self._emit_operation(trigger_row, req.operations[trigger_row], self._op_label(trigger_row))
            self.purpose_steps["delete"] = self.op_steps[trigger_row]
            self._emit_operations(range(trigger_row + 1, len(req.operations)))

        # 有些页面删除后直接生效，有些还要在弹窗确认。先看用户是否已配置确认动作，
        # 再考虑是否需要补齐。
        confirm_row = self._purpose_row("confirm", req.confirm_element_id)
        # 删除入口和弹窗确认是两次点击，确认不能排在删除动作前面。
        if confirm_row is not None:
            if self.op_steps[confirm_row] <= self.purpose_steps["delete"]:
                fail(f"第 {confirm_row + 1} 行确认操作排在删除入口之前；确认必须在删除之后")
            self.purpose_steps["confirm"] = self.op_steps[confirm_row]
        elif req.confirm_element_id is not None:
            self.purpose_steps["confirm"] = self._scenario_click(
                req.confirm_element_id,
                "确认删除",
                "确认删除：点击确认按钮",
                scope=req.confirm_scope,
                scope_title=req.confirm_scope_title,
                scope_index=req.confirm_scope_index,
            )
        self._restore_scope()
        self._emit_assertions("删除结果")
        self._ensure_delete_result()
    # endregion

    # region 登录、页面导航与操作序列
    def _emit_login(self, reason):
        if self.logged_in:
            return
        strategy = self.catalog.login_strategy
        if not strategy:
            fail("项目尚未配置变体 Profile，无法生成登录步骤")
        required = ("login_path", "success_path") if "login_path" in strategy else ("username", "password", "submit", "success")
        missing = [key for key in required if not strategy.get(key)]
        if missing:
            fail("登录策略缺少字段：" + "、".join(missing))
        role = self.request.role_key
        binding = self.catalog.roles.get(role)
        if binding is None:
            fail(f"逻辑角色未绑定凭据：{role}")
        for name in (binding.username_secret, binding.password_secret):
            if name not in self.catalog.secrets:
                fail(f"凭据未配置：{name}")
        self.add("LOGIN", {"role": role}, None, "AUTO_LOGIN", f"{reason}：以角色 {role} 登录")
        self.logged_in = True


    def _emit_navigation(self, page_id, reason):
        if page_id is None:
            return
        if self.current_page == page_id:
            return
        page = self.catalog.page(page_id, "目标页面")
        if not page.enabled:
            fail(f"目标页面「{page.name}」已停用")
        if page.page_key:
            self.add(
                "OPEN_PAGE", {"page": page.page_key}, None, "AUTO_NAV", f"{reason}：打开页面「{page.name}」"
            )
        else:
            path = (page.path or "").strip() or "/"
            if (
                not path.startswith("/")
                or path.startswith("//")
                or "://" in path
                or "?" in path
                or "#" in path
            ):
                fail(
                    f"页面「{page.name}」的路径「{path}」不能用于 OPEN："
                    "需要站内相对路径，且不能带查询参数或片段"
                )
            self.add("OPEN", {"path": path}, None, "AUTO_NAV", f"{reason}：打开页面「{page.name}」")
            self.warn(
                "PAGE_KEY_MISSING",
                f"页面「{page.name}」没有 page_key，已退回 OPEN + 路径；路径一改这条步骤就失效",
            )
        self.current_page = page_id


    def _emit_operations(self, indices=None):
        order = range(len(self.request.operations)) if indices is None else indices
        for index in order:
            self._emit_operation(index, self.request.operations[index], self._op_label(index))
    # endregion

    def _op_label(self, index):
        op = self.request.operations[index]
        suffix = f"（{PURPOSE_LABEL[op.purpose]}）" if op.purpose else ""
        return f"第 {index + 1} 行操作{suffix}"

    # region 关键字参数转换与元素约束
    # 单条界面配置在这里转换为执行关键字。先确定元素与页面，再考虑作用域和等待。
    def _emit_operation(self, index, op, label):
        code = op.keyword_code
        if not self.catalog.keyword_enabled(code):
            fail(f"{label}：关键字 {code} 不存在或已停用")
        if op.purpose and code != "CLICK":
            fail(f"{label}：业务用途「{PURPOSE_LABEL[op.purpose]}」只能标在 CLICK 行上")

        # params 是操作参数，element_id 是目标的编号。有的操作仅依赖页面，
        # 有的操作缺少元素就无法执行。
        params = self._prepare_params(op, label)
        needs_element = keyword_needs_element(code, params)
        element_id = self._operation_target(op, label) if code == "ASSERT" else op.element_id
        element = self._resolve_element(element_id, needs_element, label, code)
        self._element_rules(code, params, element, label)

        # 用户可以指明页面，也可以通过元素归属找到页面。同一行同时给出两个来源时要确认它们一致。
        target_page = op.page_id if op.page_id is not None else (element.page_id if element else None)
        if op.page_id is not None and element is not None and op.page_id != element.page_id:
            fail(f"{label}：声明的页面与元素「{element.name}」所属页面不一致")
        self._switch_page(target_page, op.navigate, label, index, op.expects_navigation)
        self._apply_scope(op, label)

        # 自动等待插在动作之前。step_index 必须在动作真正加入序列后再记录，
        # 否则后续规则可能把等待当作提交。
        if self._should_wait(element, code):
            self.add("WAIT", {"kind": "visible"}, element.id, "AUTO_WAIT", "首个操作前等待元素可见")
            self.waited = True
        step_index = self.add(
            code,
            params,
            element.id if needs_element else None,
            "USER",
            PURPOSE_LABEL.get(op.purpose, ""),
            index,
            label,
        )
        # 记录真实动作所在的位置，后续校验触发与断言的先后次序时需跳过自动插入的步骤。
        self.op_steps[index] = step_index

        # purpose_steps 方便按业务用途回查动作位置，例如找出提交发生在第几步。
        if op.purpose:
            self.purpose_steps[op.purpose] = step_index

    def _prepare_params(self, op, label):
        code = op.keyword_code
        params = dict(op.params)
        if code == "ASSERT":
            if op.expectation is None:
                fail(f"{label}：ASSERT 行必须填写期望结果（expectation）")
            if params:
                fail(f"{label}：ASSERT 行的参数由期望结果生成，params 必须为空")
            return self._assert_params(op.expectation, label)
        if op.expectation is not None:
            fail(f"{label}：只有 ASSERT 行可以填写期望结果")
        if code=="CLICK" and set(params)=={"check_state"}:
            return params
        if code in {"CLICK", "HOVER"}:
            if params:
                fail(f"{label}：{code} 不接受参数")
            return {}
        if code == "INPUT":
            if "value" not in params:
                fail(f"{label}：INPUT 需要填写测试数据 value")
            value = params["value"]
            if isinstance(value, dict):
                keys = set(value)
                if keys == {"secret_ref"}:
                    if not isinstance(value["secret_ref"], str) or not value["secret_ref"]:
                        fail(f"{label}：secret_ref 必须是非空字符串")
                elif keys == {"term"}:
                    key = value["term"]
                    if key not in self.catalog.terms:
                        fail(f"{label}：术语未登记：{key}")
                else:
                    fail(f"{label}：INPUT 的 value 只能是文本、secret_ref 引用或 term 引用")
            elif not isinstance(value, str) or not value:
                fail(f"{label}：INPUT 的文本值不能为空")
            return params
        if code == "SELECT":
            params.setdefault("by", "label")
            if not params.get("option"):
                fail(f"{label}：SELECT 需要 option（下拉选项文本或值）")
            return params
        if code == "WAIT":
            kind = params.get("kind")
            if kind is None:
                fail(f"{label}：WAIT 需要 kind（visible / hidden / load_state / url_contains）")
            if kind == "fixed":
                fail(
                    f"{label}：生成器不产出固定 sleep（WAIT fixed）；请改用 visible / hidden / load_state 条件等待"
                )
            return params
        if code == "SCROLL":
            params.setdefault("mode", "element")
            return params
        if code == "EXTRACT":
            if not params.get("var") or not params.get("source"):
                fail(f"{label}：EXTRACT 需要 var 与 source")
            if params["source"] == "attr" and not params.get("attr"):
                fail(f"{label}：source=attr 时必须填写 attr")
            return params
        if code == "UPLOAD":
            files = params.get("files")
            if not isinstance(files, list) or not files:
                fail(f"{label}：UPLOAD 需要至少一个文件")
            return params
        return params

    def _operation_target(self, op, label):
        """ASSERT 行的目标元素：期望结果里的 target_element_id 优先于操作行的 element_id。"""
        target = op.expectation.target_element_id if op.expectation else None
        if target and op.element_id and target != op.element_id:
            fail(f"{label}：断言目标与操作元素不一致；target_element_id 应留空或与 element_id 相同")
        return target or op.element_id

    def _resolve_element(self, element_id, needs_element, label, code):
        if not needs_element:
            if element_id is not None:
                fail(f"{label}：该参数分支不需要元素引用，但配置了 element_id")
            return None
        if element_id is None:
            fail(f"{label}：该操作必须指定元素（element_id）")
        element = self.catalog.element(element_id, label)
        if not element.enabled:
            fail(f"{label}：元素「{element.name}」已停用")
        page = self.catalog.pages.get(element.page_id)
        if page is None:
            fail(f"{label}：元素「{element.name}」所在页面不属于当前项目")
        if not page.enabled:
            fail(f"{label}：元素「{element.name}」所在页面已停用")
        if code not in element.allowed_actions:
            allowed = "、".join(sorted(element.allowed_actions)) or "无"
            fail(f"{label}：元素「{element.name}」不允许 {code}（允许：{allowed}）")
        return element

    def _element_rules(self, code, params, element, label):
        if element is None:
            return
        if code == "INPUT":
            value = params["value"]
            if element.sensitive and not isinstance(value, dict):
                fail(f"{label}：元素「{element.name}」是敏感元素，INPUT 必须使用 secret_ref")
            if isinstance(value, dict) and "secret_ref" in value:
                if not element.sensitive:
                    fail(f"{label}：凭据引用只能指向敏感元素，否则截图不会遮罩")
                if value["secret_ref"] not in self.catalog.secrets:
                    fail(f"{label}：凭据未配置：{value['secret_ref']}")
            elif isinstance(value, dict):
                self._check_constraints(element, self.catalog.terms[value["term"]], label)
            else:
                self._check_constraints(element, value, label)
        validate_business_step(element,code,params)
        if code == "SELECT" and element.control_type == "element_select" and params["by"] != "label":
            fail(f"{label}：Element Plus 下拉只支持按 label 选择")
        if code == "ASSERT" and element.sensitive and "expected" in params:
            fail(f"{label}：敏感元素不允许普通值或文本断言")

    def _check_constraints(self, element, text, label):
        cons = element.input_constraints or {}
        low, high = cons.get("min_length", 0), cons.get("max_length", 4096)
        if not low <= len(text) <= high:
            fail(f"{label}：输入值长度不符合元素约束（{low}–{high}）")
        pattern = cons.get("pattern")
        if pattern:
            try:
                if not regex.fullmatch(pattern, text, timeout=0.02):
                    fail(f"{label}：输入值不符合元素格式")
            except TimeoutError:
                fail(f"{label}：元素的输入格式正则超时")
    # endregion

    # region 页面切换、操作范围与自动等待
    # 区分用户主动打开新页面和点击后网页自行跳转，后者不能重复导航。
    def _switch_page(self, target_page, explicit, label, index, jump=False):
        if target_page is None:
            return
        if self.current_page is None and self.request.page_id is not None:
            # 关掉自动导航但仍指定了页面：说明用例假定"执行时已经停在这一页"。
            # 这个假定本身要提示一次，否则以后改起点时没人知道用例依赖它。
            page = self.catalog.page(self.request.page_id, label)
            self.current_page = page.id
            if not self.page_noted:
                self.page_noted = True
                self.warn(
                    "NAV_OFF",
                    f"未开启自动导航：按执行起点已在页面「{page.name}」生成步骤，请确认起点",
                    operation_index=index,
                )
        if self.current_page is None:
            self.warn(
                "CURRENT_PAGE_UNKNOWN",
                f"{label}：未指定目标页面且未开启自动导航，跳过页面校验；执行起点由提交人确认",
                operation_index=index,
            )
            return

        # 页面没变也可能要求重新打开。显式导航由用户决定，
        # 不能仅因为目标和当前页面相同就直接忽略。
        if target_page == self.current_page:
            if explicit:
                page = self.catalog.page(target_page, label)
                self.warn(
                    "NAV_SKIPPED",
                    f"{label}：已经在页面「{page.name}」，跳过重复导航（避免刷新表单）",
                    operation_index=index,
                )
            return
        page = self.catalog.page(target_page, label)
        current = self.catalog.pages.get(self.current_page)
        current_name = current.name if current else f"#{self.current_page}"

        # jump 表示前面的动作已经让网站跳转。只更新生成器的页面记录，
        # 重复访问会丢掉刚形成的页面状态。
        if jump:
            # 点击业务按钮后被测系统自己跳转：只更新页面上下文，不插 OPEN_PAGE。
            # 声明是必须的——仅凭 element.page_id 与当前页面不同就自动导航，
            # 会掩盖"页面配错了"这种真实配置错误。
            self.current_page = target_page
            self.warn(
                "PAGE_JUMP_ACCEPTED",
                f"{label}：按 expects_navigation 接受「{current_name}」→「{page.name}」的自然跳转，"
                "不插入 OPEN_PAGE",
                operation_index=index,
            )
            return
        if not explicit:
            fail(
                f"{label}：元素属于页面「{page.name}」，与当前页面「{current_name}」不同；"
                "需要在该行显式设置 navigate=true 才会生成导航（避免刷新页面丢失已填内容），"
                "如果是点击后被测系统自行跳转，请设 expects_navigation=true"
            )
        self._emit_navigation(target_page, label)


    def _apply_scope(self, op, label):
        desired = op.scope
        if desired == self.current_scope:
            if desired != "main" and (op.scope_title or op.scope_index is not None):
                self.warn(
                    "SCOPE_STABLE",
                    f"{label}：已在{SCOPE_LABEL[desired]}作用域，重复的作用域参数已忽略",
                )
            return
        if desired == "main":
            self.add("SCOPE", {"mode": "main"}, None, "SCENARIO", "回到主作用域")
        else:
            params = {"mode": desired}
            if op.scope_title:
                params["title_contains"] = op.scope_title
            if op.scope_index is not None:
                params["index"] = op.scope_index
            self.add("SCOPE", params, None, "SCENARIO", f"进入{SCOPE_LABEL[desired]}作用域")
        self.current_scope = desired

    def _restore_scope(self):
        if self.current_scope != "main":
            self.add("SCOPE", {"mode": "main"}, None, "SCENARIO", "恢复主作用域")
            self.current_scope = "main"


    def _should_wait(self, element, code):
        """只给"第一个需要元素的业务操作"补一次可见等待。

        CLICK / INPUT 本身有隐式等待，ASSERT 自带轮询；再给每一步插 WAIT 只会
        把执行时间拉长、把视频和报告塞满无意义的等待步骤。hidden 断言前更不该
        插 visible —— 那会把"元素应当不存在"变成"先等它出现"。
        """
        if element is None or not self.request.auto_wait or self.waited:
            return False
        # WAIT 也走元素授权：元素没开 WAIT 时插进去会在保存校验里报"元素不允许该操作"，
        # 而 CLICK / INPUT 本身就有隐式等待，少这一条不影响稳定性。
        if "WAIT" not in element.allowed_actions or not self.catalog.keyword_enabled("WAIT"):
            return False
        if code in {"WAIT", "ASSERT"}:
            return False
        if self._wait_configured(element.id):
            return False
        return True

    # 检查同一目标是否已有等待步骤，避免自动补齐改变用户安排的操作节奏。
    def _wait_configured(self, element_id):
        """用户已经给同一元素配了相同的可见等待，就不再补 AUTO_WAIT。"""
        for step in self.steps:
            if (
                step.keyword_code == "WAIT"
                and step.element_id == element_id
                and step.params.get("kind") == "visible"
            ):
                return True
        for op in self.request.operations:
            if (
                op.keyword_code == "WAIT"
                and op.element_id == element_id
                and op.params.get("kind") == "visible"
            ):
                return True
        return False
    # endregion

    # region 期望结果、表格断言与删除后检查
    def _assert_params(self, expectation, label):
        kind = expectation.kind
        # 行数检查针对整张表。其余表格断言先用 key_field 与 key_value 确定记录，再按需读取 column。
        if kind in TABLE_KINDS:
            if kind=="row_count":
                if type(expectation.value) is not int or expectation.value<0:
                    fail(f"{label}：行数应为非负整数")
                return {"kind":kind,"expected":expectation.value}
            if not expectation.key_field or not (expectation.key_value or "").strip():
                fail(f"{label}：请选择定位列并填写目标记录的值")
            result={"kind":kind,"key_field":expectation.key_field,"key_value":expectation.key_value}
            if kind.startswith("cell_"):
                if not expectation.column or not isinstance(expectation.value,str) or not expectation.value.strip():
                    fail(f"{label}：请选择检查字段并填写期望值")
                result.update(column=expectation.column,expected=expectation.value)
            return result
        if kind in {"visible", "hidden"}:
            return {"kind": kind}
        if kind in {"text_equals", "text_contains", "value_equals"}:
            value = expectation.value
            if not isinstance(value, str) or not value:
                fail(f"{label}：{kind} 需要非空文本值")
            return {"kind": kind, "expected": value}
        if kind == "url_contains":
            value = expectation.value
            if not isinstance(value, str) or not value:
                fail(f"{label}：url_contains 需要非空 URL 片段")
            return {"kind": kind, "expected": value}
        if kind == "text_matches":
            pattern = expectation.pattern or (
                expectation.value if isinstance(expectation.value, str) else None
            )
            if not pattern:
                fail(f"{label}：text_matches 需要 pattern")
            return {"kind": kind, "pattern": pattern}
        if kind == "number_equals":
            value = expectation.value
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                fail(f"{label}：number_equals 需要数值")
            params = {"kind": kind, "expected": value}
            if expectation.tolerance is not None:
                params["tolerance"] = expectation.tolerance
            return params
        if kind in {"number_between", "count_between"}:
            if expectation.minimum is None or expectation.maximum is None:
                fail(f"{label}：{kind} 需要 minimum 与 maximum")
            if expectation.minimum > expectation.maximum:
                fail(f"{label}：{kind} 的 minimum 不能大于 maximum")
            return {"kind": kind, "min": expectation.minimum, "max": expectation.maximum}
        if kind == "count_equals":
            value = expectation.value
            if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                fail(f"{label}：count_equals 需要非负整数")
            return {"kind": kind, "expected": value}
        fail(f"{label}：断言类型 {kind} 不受支持")

    # 将期望结果转成 ASSERT 步骤。表格断言保留行标识和目标列，执行时由 check_table 核对同一条业务记录。
    def _emit_assertions(self, scope_label):
        for position, expectation in enumerate(self.request.assertions):
            label = f"第 {position + 1} 条期望结果"
            # 期望结果由测试人员逐条填写，属于用户配置；规则补出来的断言才标 AUTO_ASSERT。
            self._emit_expectation(expectation, label, "USER", scope_label)

    def _emit_expectation(self, expectation, label, origin, scope_label):
        params = self._assert_params(expectation, label)
        needs_element = keyword_needs_element("ASSERT", params)
        if not needs_element:
            self.add("ASSERT", params, None, origin, scope_label)
            return
        target_id = expectation.target_element_id
        if self.request.scenario == "QUERY":
            target_id = target_id or self.request.result_element_id
        target_id = target_id or self.request.target_element_id
        if target_id is None:
            target_id = self._last_element_id()
        if target_id is None:
            fail(f"{label}：断言缺少目标元素，请指定 target_element_id")
        element = self.catalog.element(target_id, label)
        if not element.enabled:
            fail(f"{label}：断言元素「{element.name}」已停用")
        page = self.catalog.pages.get(element.page_id)
        if page is None or not page.enabled:
            fail(f"{label}：断言元素「{element.name}」所在页面不可用")
        if "ASSERT" not in element.allowed_actions:
            fail(f"{label}：元素「{element.name}」不允许 ASSERT")
        if element.sensitive and "expected" in params:
            fail(f"{label}：敏感元素不允许普通值或文本断言")
        validate_business_step(element,"ASSERT",params)
        if params["kind"] in TABLE_KINDS:
            if self.current_page and element.page_id != self.current_page:
                fail(f"{label}：表格不在当前页面")
            if self.request.auto_wait and "WAIT" in element.allowed_actions and self.catalog.keyword_enabled("WAIT") and not any(
                s.keyword_code=="WAIT" and s.element_id==element.id for s in self.steps
            ):
                self.add("WAIT",{"kind":"visible"},element.id,"AUTO_WAIT","等待"+element.name+"出现")
        self.add("ASSERT", params, target_id, origin, scope_label)

    def _last_element_id(self):
        for step in reversed(self.steps):
            if step.element_id is not None and step.keyword_code not in {"WAIT", "ASSERT", "SCOPE"}:
                return step.element_id
        return None

    # 删除场景需要检查原目标，其他行仍然存在不影响结论。

    def _delete_visible(self):
        target = self.request.target_element_id
        element = self.catalog.element(target, "删除目标")
        if "ASSERT" not in element.allowed_actions:
            fail(f"删除目标「{element.name}」不允许 ASSERT，无法确认目标存在")
        if any(
            step.keyword_code == "ASSERT"
            and step.element_id == target
            and step.params.get("kind") == "visible"
            for step in self.steps
        ):
            return
        if self.current_scope != "main":
            self.add("SCOPE", {"mode": "main"}, None, "SCENARIO", "回到主作用域")
            self.current_scope = "main"
        self.add("ASSERT", {"kind": "visible"}, target, "SCENARIO", "删除前确认目标存在")

    # 只认可删除动作之后的验证，删除之前的隐藏断言不能证明操作成功。
    def _ensure_delete_result(self):
        target = self.request.target_element_id
        trigger = self.purpose_steps.get("confirm", self.purpose_steps["delete"])
        # 只有"删除动作之后"的 hidden 断言才算删除结果。删除前用来确认目标
        # 不存在的 hidden 断言（比如故意验证起始状态）不能顶替删除后验证。
        after = self.steps[(trigger + 1) :] if trigger is not None else []
        if any(
            step.keyword_code == "ASSERT"
            and step.element_id == target
            and step.params.get("kind") == "hidden"
            for step in after
        ):
            return
        element = self.catalog.element(target, "删除目标")
        if "ASSERT" not in element.allowed_actions:
            fail(f"删除目标「{element.name}」不允许 ASSERT，无法验证删除结果")
        self.add("ASSERT", {"kind": "hidden"}, target, "SCENARIO", "删除后确认目标消失")
        self.warn(
            "DELETE_ASSERT_ADDED",
            "未配置删除后的断言，已自动补充「目标消失」断言；如删除是软删除或只改状态，请改成对应文本断言",
            element_id=target,
        )
    # endregion

    # region 汇总草稿、步骤来源与告警
    def _note_guardrails(self):
        if self.request.scenario == "FORM" and self.request.mode == "validation" and self.mutates() is False:
            self.warn(
                "MUTATES_OFF",
                "异常校验仍可能意外提交成功；已按配置保留 mutates=false，任务级数据恢复请保持开启",
            )
        if self.request.role_key and self.request.role_key not in self.catalog.roles:
            fail(f"逻辑角色未绑定凭据：{self.request.role_key}")

    def mutates(self):
        # 用户显式声明过是否写数据就优先使用该值。没有声明时才按场景推断，
        # False 与没有填写含义不同。
        if self.request.mutates is not None:
            return self.request.mutates
        return self.request.scenario in MUTATING_SCENARIOS

    # 生成用于保存的步骤和用于解释来源的元数据，两者分开返回，方便用户继续编辑。
    def _finish(self):
        if not self.steps:
            fail("没有生成任何步骤")
        if len(self.steps) > MAX_STEPS:
            fail(f"生成结果 {len(self.steps)} 步，超过 {MAX_STEPS} 步上限；请拆分用例")
        section = (self.request.section or "").strip() or None
        steps, meta = [], []

        # 遍历最终顺序后才编号。每个编号同时对应一条可执行步骤和一条界面来源说明。
        for step_no, step in enumerate(self.steps, start=1):
            raw = step.dump(step_no, self.request.session, section)
            StepInput.model_validate(raw)
            steps.append(raw)
            meta.append(
                {
                    "step_no": step_no,
                    "origin": step.origin,
                    "element_id": step.element_id,
                    "note": step.note,
                }
            )
        # 对外步骤号从 1 开始。告警可能只关联某一行配置，未生成实际步骤时保留空编号。
        warnings = [
            {
                "code": item.code,
                "message": item.message,
                "step_no": (item.step_index + 1) if item.step_index is not None else None,
                "element_id": item.element_id,
                "operation_index": item.operation_index,
            }
            for item in self.warnings
        ]
        by_keyword: dict[str, int] = {}
        for step in self.steps:
            by_keyword[step.keyword_code] = by_keyword.get(step.keyword_code, 0) + 1

        # 根据来源统计自动补齐数量，不能按关键字猜测。两次 CLICK 可能一次来自用户，
        # 一次来自场景规则。
        auto_steps = sum(1 for step in self.steps if step.origin != "USER")
        return {
            "scenario": self.request.scenario,
            "name": self.request.name,
            "description": self.request.description,
            "mutates": self.mutates(),
            "steps": steps,
            "step_meta": meta,
            "warnings": warnings,
            "summary": {
                "total": len(steps),
                "auto_steps": auto_steps,
                "user_steps": len(steps) - auto_steps,
                "by_keyword": by_keyword,
            },
        }
    # endregion


# 测试用例 · 按场景生成草稿
# 生成可编辑的用例草稿。调用方可注入正式步骤校验器，使预览与保存使用相同的业务约束。
def generate(request, catalog, validator=None):
    """把一份生成请求展开成用例草稿。

    validator 是保存前的最后一道闸门（生产环境传 validate_steps）；它接收与响应里
    完全相同的 steps 列表，抛错即整份预览失败。纯算法测试不传它。
    """

    # 统一入口既接收已经解析好的请求对象，也可以先把普通字典校验为请求模型。
    data = request if isinstance(request, GenerateCaseInput) else GenerateCaseInput.model_validate(request)
    result = _Builder(data, catalog).build()

    # validator 是调用方传进来的额外检查。生成器专注于场景规则，
    # 接口层可再按真实项目资源校验。
    if validator is not None:
        validator(result["steps"])
    return GeneratedCaseResult.model_validate(result).model_dump()
