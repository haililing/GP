"""项目测试资产域包（Domain Pack）无凭据导出与事务级导入模块（packs.py）。

职责概述：
将项目的页面、状态、元素与定位器链、数据集、模板、用例与步骤依赖、套件、需求及术语按包内局部编号（local_id）序列化导出（自动剥离本机环境地址、加密密钥、成员与历史运行记录），
并在导入新项目时通过单数据库事务完成引用拓扑校验与主键重映射，任一引用非法即整包原子回滚。
"""

from datetime import datetime, timezone

from sqlalchemy.exc import IntegrityError

from .errors import AppError
from .models import (
    AuthzEndpoint,
    CaseDependency,
    CaseRequirement,
    Dataset,
    DatasetRow,
    Element,
    ElementLocator,
    Keyword,
    Page,
    PageState,
    Project,
    ProjectProfile,
    Requirement,
    Suite,
    SuiteCase,
    StepTemplate,
    Term,
    TestCase,
    TestCaseStep,
    db,
)

FORMAT = "gp-domain-pack"
VERSION = 1
MAX_ITEMS = 2000

PROFILE_FIELDS = (
    "variant_code",
    "org_depth",
    "login_strategy",
    "locator_strategy",
    "capabilities",
    "variables",
    "invariants",
    "cleanup",
)


def fail(code, message):
    raise AppError(code, message, 400)


def _iso(value):
    return value.isoformat() + "Z" if value else None


# 导出时转换内部引用，另一套项目中的数字编号不一定指向相同元素。
def _step_out(row_or_dict, element_map, state_map):
    """步骤出包：把 element_id / state_id 换成包内局部编号。"""
    if isinstance(row_or_dict, dict):
        get = row_or_dict.get
        step_no = get("step_no")
        keyword = get("keyword_code")
        session = get("session") or "default"
        section = get("section")
        element_id = get("element_id")
        params = get("params") or {}
        pre = get("precondition_state_id")
        expect = get("expected_state_id")
        timeout_ms = get("timeout_ms")
        enabled = get("enabled", True)
    else:
        row = row_or_dict
        step_no, keyword, session, section = row.step_no, row.keyword_code, row.session, row.section
        element_id, params = row.element_id, row.params or {}
        pre, expect, timeout_ms, enabled = (
            row.precondition_state_id,
            row.expected_state_id,
            row.timeout_ms,
            row.enabled,
        )
    return {
        "step_no": step_no,
        "keyword_code": keyword,
        "session": session,
        "section": section,
        "element": element_map.get(element_id),
        "params": params,
        "precondition_state": state_map.get(pre),
        "expected_state": state_map.get(expect),
        "timeout_ms": timeout_ms,
        "enabled": enabled,
    }


def export(project_id):
    project = db.session.get(Project, project_id)
    if project is None:
        raise AppError("NOT_FOUND", "资源不存在", 404)

    pages = db.session.scalars(
        db.select(Page).where(Page.project_id == project_id).order_by(Page.id)
    ).all()
    page_map = {row.id: index for index, row in enumerate(pages, 1)}

    states = db.session.scalars(
        db.select(PageState).where(PageState.project_id == project_id).order_by(PageState.id)
    ).all()
    state_map = {row.id: index for index, row in enumerate(states, 1)}

    elements = db.session.scalars(
        db.select(Element).where(Element.project_id == project_id).order_by(Element.id)
    ).all()
    element_map = {row.id: index for index, row in enumerate(elements, 1)}
    locators = {}
    if elements:
        for locator in db.session.scalars(
            db.select(ElementLocator)
            .where(ElementLocator.element_id.in_([row.id for row in elements]))
            .order_by(ElementLocator.priority)
        ).all():
            locators.setdefault(locator.element_id, []).append(
                {"priority": locator.priority, "kind": locator.kind, "value": locator.value}
            )

    datasets = db.session.scalars(
        db.select(Dataset).where(Dataset.project_id == project_id).order_by(Dataset.id)
    ).all()
    dataset_map = {row.id: index for index, row in enumerate(datasets, 1)}
    rows_by_dataset = {}
    if datasets:
        for row in db.session.scalars(
            db.select(DatasetRow)
            .where(DatasetRow.dataset_id.in_([item.id for item in datasets]))
            .order_by(DatasetRow.dataset_id, DatasetRow.row_no)
        ).all():
            rows_by_dataset.setdefault(row.dataset_id, []).append(
                {"row_no": row.row_no, "values": row.values_json or {}, "enabled": row.enabled}
            )

    cases = db.session.scalars(
        db.select(TestCase).where(TestCase.project_id == project_id).order_by(TestCase.id)
    ).all()
    case_map = {row.id: index for index, row in enumerate(cases, 1)}
    steps_by_case = {}
    if cases:
        for row in db.session.scalars(
            db.select(TestCaseStep)
            .where(TestCaseStep.case_id.in_([item.id for item in cases]))
            .order_by(TestCaseStep.case_id, TestCaseStep.step_no)
        ).all():
            steps_by_case.setdefault(row.case_id, []).append(_step_out(row, element_map, state_map))
    deps_by_case = {}
    if cases:
        for dep in db.session.scalars(
            db.select(CaseDependency).where(CaseDependency.case_id.in_([item.id for item in cases]))
        ).all():
            deps_by_case.setdefault(dep.case_id, []).append(
                {"case": case_map.get(dep.depends_on), "var_name": dep.var_name}
            )

    templates = db.session.scalars(
        db.select(StepTemplate).where(StepTemplate.project_id == project_id).order_by(StepTemplate.id)
    ).all()

    suites = db.session.scalars(
        db.select(Suite).where(Suite.project_id == project_id).order_by(Suite.id)
    ).all()
    suite_cases = {}
    if suites:
        for row in db.session.scalars(
            db.select(SuiteCase)
            .where(SuiteCase.suite_id.in_([item.id for item in suites]))
            .order_by(SuiteCase.sort_no, SuiteCase.id)
        ).all():
            suite_cases.setdefault(row.suite_id, []).append(case_map.get(row.case_id))

    requirements = db.session.scalars(
        db.select(Requirement).where(Requirement.project_id == project_id).order_by(Requirement.id)
    ).all()
    requirement_cases = {}
    if requirements:
        for row in db.session.scalars(
            db.select(CaseRequirement).where(
                CaseRequirement.requirement_id.in_([item.id for item in requirements])
            )
        ).all():
            requirement_cases.setdefault(row.requirement_id, []).append(case_map.get(row.case_id))

    profile = db.session.scalar(
        db.select(ProjectProfile).where(ProjectProfile.project_id == project_id)
    )
    terms = db.session.scalars(
        db.select(Term).where(Term.project_id == project_id).order_by(Term.id)
    ).all()
    authz = db.session.scalars(
        db.select(AuthzEndpoint).where(AuthzEndpoint.project_id == project_id).order_by(AuthzEndpoint.id)
    ).all()

    return {
        "format": FORMAT,
        "version": VERSION,
        "exported_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        "source": {"project_id": project.id, "name": project.name},
        "project": {
            "name": project.name,
            "description": project.description,
            "sut_key": project.sut_key,
            "env_code": project.env_code,
        },
        "profile": ({field: getattr(profile, field) for field in PROFILE_FIELDS} if profile else None),
        "terms": [
            {"term_key": row.term_key, "term_value": row.term_value, "remark": row.remark}
            for row in terms
        ],
        "authz": [
            {"method": row.method, "path": row.path, "perm": row.perm, "mutating": row.mutating}
            for row in authz
        ],
        "pages": [
            {
                "local_id": page_map[row.id],
                "name": row.name,
                "page_key": row.page_key,
                "menu_labels": row.menu_labels,
                "purpose": row.purpose,
                "path": row.path,
                "enabled": row.enabled,
            }
            for row in pages
        ],
        "states": [
            {
                "local_id": state_map[row.id],
                "page": page_map.get(row.page_id),
                "code": row.code,
                "name": row.name,
                "purpose": row.purpose,
                "rule": row.rule,
                "enabled": row.enabled,
            }
            for row in states
        ],
        "elements": [
            {
                "local_id": element_map[row.id],
                "page": page_map.get(row.page_id),
                "name": row.name,
                "element_key": row.element_key,
                "business": row.business,
                "purpose": row.purpose,
                "control_type": row.control_type,
                "locator_type": row.locator_type,
                "locator_value": row.locator_value,
                "allowed_actions": row.allowed_actions,
                "locators": locators.get(row.id, []),
                "input_constraints": row.input_constraints or {},
                "sensitive": row.sensitive,
                "required": row.required,
                "enabled": row.enabled,
            }
            for row in elements
        ],
        "datasets": [
            {
                "local_id": dataset_map[row.id],
                "code": row.code,
                "name": row.name,
                "columns": row.columns,
                "enabled": row.enabled,
                "rows": rows_by_dataset.get(row.id, []),
            }
            for row in datasets
        ],
        "templates": [
            {
                "name": row.name,
                "description": row.description,
                "enabled": row.enabled,
                "steps": [_step_out(step, element_map, state_map) for step in (row.steps or [])],
            }
            for row in templates
        ],
        "cases": [
            {
                "local_id": case_map[row.id],
                "name": row.name,
                "description": row.description,
                "requires": row.requires or [],
                "mutates": row.mutates,
                "snapshot_code": row.snapshot_code,
                "fixture_code": row.fixture_code,
                "enabled": row.enabled,
                "dataset": dataset_map.get(row.dataset_id),
                "steps": steps_by_case.get(row.id, []),
                "depends_on": deps_by_case.get(row.id, []),
            }
            for row in cases
        ],
        "suites": [
            {
                "code": row.code,
                "name": row.name,
                "description": row.description,
                "enabled": row.enabled,
                "cases": suite_cases.get(row.id, []),
            }
            for row in suites
        ],
        "requirements": [
            {
                "code": row.code,
                "domain": row.domain,
                "title": row.title,
                "role": row.role,
                "precondition": row.precondition,
                "action": row.action,
                "expect_ui": row.expect_ui,
                "expect_code": row.expect_code,
                "expect_db": row.expect_db,
                "priority": row.priority,
                "enabled": row.enabled,
                "cases": requirement_cases.get(row.id, []),
            }
            for row in requirements
        ],
    }


def _require_list(pack, key):
    value = pack.get(key)
    if value is None:
        return []
    if not isinstance(value, list):
        fail("PACK_INVALID", f"域包字段 {key} 必须是数组")
    if len(value) > MAX_ITEMS:
        fail("PACK_INVALID", f"域包字段 {key} 超过 {MAX_ITEMS} 条上限")
    return value


def _index(items, key):
    """把带 local_id 的数组变成 {local_id: 原始项}，重复或缺失直接拒绝。"""
    result = {}
    for item in items:
        if not isinstance(item, dict):
            fail("PACK_INVALID", f"域包字段 {key} 的元素必须是对象")
        local_id = item.get("local_id")
        if not isinstance(local_id, int) or local_id < 1:
            fail("PACK_INVALID", f"域包字段 {key} 的 local_id 必须是正整数")
        if local_id in result:
            fail("PACK_INVALID", f"域包字段 {key} 的 local_id 重复：{local_id}")
        result[local_id] = item
    return result


def _ref(index, value, what):
    if value is None:
        return None
    if value not in index:
        fail("PACK_INVALID_REF", f"引用不存在的{what}：{value}")
    return value


def _ref_required(index, value, what):
    if value is None:
        fail("PACK_INVALID_REF", f"缺少必需的{what}引用")
    return _ref(index, value, what)


def _known_keywords():
    return {row.code for row in db.session.scalars(db.select(Keyword)).all()}


# 先检查包结构和资源引用，再组装目标项目的数据，避免出现找不到目标的步骤。
def import_pack(pack, actor_id, name=None):
    """把域包落成新项目。调用方负责 commit；中途任何异常都该整包回滚。"""
    if not isinstance(pack, dict):
        fail("PACK_INVALID", "域包必须是对象")
    if pack.get("format") != FORMAT:
        fail("PACK_FORMAT", "不是平台的域包格式")
    if pack.get("version") != VERSION:
        fail("PACK_FORMAT", f"域包版本不支持：{pack.get('version')}")

    meta = pack.get("project") or {}
    default_name = (str(meta.get("name") or "导入项目") + "（导入）")[:120]
    project = Project(
        owner_id=actor_id,
        name=(name or default_name)[:120],
        description=str(meta.get("description") or "")[:2000],
        sut_key=meta.get("sut_key") or "A",
        env_code=str(meta.get("env_code") or "")[:32],
    )
    db.session.add(project)
    db.session.flush()

    profile = pack.get("profile")
    if isinstance(profile, dict):
        db.session.add(
            ProjectProfile(
                project_id=project.id,
                variant_code=profile.get("variant_code") or "DEFAULT",
                org_depth=int(profile.get("org_depth") or 2),
                login_strategy=profile.get("login_strategy") or {},
                locator_strategy=profile.get("locator_strategy") or [],
                capabilities=profile.get("capabilities") or [],
                variables=profile.get("variables") or {},
                invariants=profile.get("invariants") or [],
                cleanup=profile.get("cleanup") or None,
            )
        )

    counts = {"pages": 0, "states": 0, "elements": 0, "datasets": 0, "dataset_rows": 0,
              "cases": 0, "steps": 0, "templates": 0, "suites": 0, "requirements": 0,
              "terms": 0, "authz": 0}

    for term in _require_list(pack, "terms"):
        db.session.add(
            Term(
                project_id=project.id,
                term_key=str(term.get("term_key") or "")[:96],
                term_value=str(term.get("term_value") or "")[:190],
                remark=str(term.get("remark") or "")[:255],
            )
        )
        counts["terms"] += 1

    for endpoint in _require_list(pack, "authz"):
        db.session.add(
            AuthzEndpoint(
                project_id=project.id,
                method=str(endpoint.get("method") or "GET").upper(),
                path=str(endpoint.get("path") or "/")[:300],
                perm=str(endpoint.get("perm") or "")[:120],
                mutating=bool(endpoint.get("mutating")),
            )
        )
        counts["authz"] += 1

    pages = _index(_require_list(pack, "pages"), "pages")
    page_ids = {}
    for local_id, page in pages.items():
        row = Page(
            project_id=project.id,
            name=str(page.get("name") or "页面")[:120],
            page_key=page.get("page_key"),
            menu_labels=page.get("menu_labels"),
            purpose=str(page.get("purpose") or "")[:2000],
            path=str(page.get("path") or "/")[:2048],
            enabled=bool(page.get("enabled", True)),
        )
        db.session.add(row)
        db.session.flush()
        page_ids[local_id] = row.id
        counts["pages"] += 1

    states = _index(_require_list(pack, "states"), "states")
    state_ids = {}
    for local_id, state in states.items():
        page_local = _ref_required(pages, state.get("page"), "页面")
        row = PageState(
            project_id=project.id,
            page_id=page_ids[page_local],
            code=str(state.get("code") or "STATE")[:80],
            name=str(state.get("name") or "状态")[:120],
            purpose=str(state.get("purpose") or "")[:2000],
            rule=state.get("rule") or {},
            enabled=bool(state.get("enabled", True)),
        )
        db.session.add(row)
        db.session.flush()
        state_ids[local_id] = row.id
        counts["states"] += 1

    elements = _index(_require_list(pack, "elements"), "elements")
    element_ids = {}
    for local_id, element in elements.items():
        page_local = _ref_required(pages, element.get("page"), "页面")
        row = Element(
            project_id=project.id,
            page_id=page_ids[page_local],
            name=str(element.get("name") or "元素")[:120],
            element_key=element.get("element_key"),
            business=element.get("business"),
            purpose=str(element.get("purpose") or "")[:2000],
            control_type=element.get("control_type") or "input",
            locator_type=element.get("locator_type") or "css",
            locator_value=str(element.get("locator_value") or "")[:2000],
            allowed_actions=element.get("allowed_actions") or ["CLICK"],
            input_constraints=element.get("input_constraints") or {},
            sensitive=bool(element.get("sensitive")),
            required=bool(element.get("required")),
            enabled=bool(element.get("enabled", True)),
        )
        db.session.add(row)
        db.session.flush()
        element_ids[local_id] = row.id
        for locator in element.get("locators") or []:
            db.session.add(
                ElementLocator(
                    element_id=row.id,
                    priority=int(locator.get("priority") or 1),
                    kind=locator.get("kind") or "css",
                    value=str(locator.get("value") or "")[:1024],
                )
            )
        counts["elements"] += 1

    datasets = _index(_require_list(pack, "datasets"), "datasets")
    dataset_ids = {}
    for local_id, dataset in datasets.items():
        row = Dataset(
            project_id=project.id,
            code=str(dataset.get("code") or "")[:64],
            name=str(dataset.get("name") or "")[:120],
            columns=dataset.get("columns") or [],
            enabled=bool(dataset.get("enabled", True)),
        )
        db.session.add(row)
        db.session.flush()
        dataset_ids[local_id] = row.id
        counts["datasets"] += 1
        for item in dataset.get("rows") or []:
            db.session.add(
                DatasetRow(
                    dataset_id=row.id,
                    row_no=int(item.get("row_no") or 1),
                    values_json=item.get("values") or {},
                    enabled=bool(item.get("enabled", True)),
                )
            )
            counts["dataset_rows"] += 1

    known_keywords = _known_keywords()

    def step_payload(step):
        keyword = step.get("keyword_code")
        if keyword not in known_keywords:
            fail("PACK_UNKNOWN_KEYWORD", f"域包里有平台不认识的关键字：{keyword}")
        element_local = _ref(elements, step.get("element"), "元素")
        pre_local = _ref(states, step.get("precondition_state"), "页面状态")
        expect_local = _ref(states, step.get("expected_state"), "页面状态")
        return {
            "step_no": step.get("step_no"),
            "keyword_code": keyword,
            "session": step.get("session") or "default",
            "section": step.get("section"),
            "element_id": element_ids.get(element_local) if element_local else None,
            "params": step.get("params") or {},
            "precondition_state_id": state_ids.get(pre_local) if pre_local else None,
            "expected_state_id": state_ids.get(expect_local) if expect_local else None,
            "timeout_ms": step.get("timeout_ms"),
            "enabled": step.get("enabled", True),
        }

    for template in _require_list(pack, "templates"):
        db.session.add(
            StepTemplate(
                project_id=project.id,
                name=str(template.get("name") or "模板")[:120],
                description=str(template.get("description") or "")[:2000],
                steps=[step_payload(step) for step in (template.get("steps") or [])],
                enabled=bool(template.get("enabled", True)),
            )
        )
        counts["templates"] += 1

    cases = _index(_require_list(pack, "cases"), "cases")
    case_ids = {}
    for local_id, case in cases.items():
        dataset_local = _ref(datasets, case.get("dataset"), "数据集")
        row = TestCase(
            project_id=project.id,
            name=str(case.get("name") or "用例")[:120],
            description=str(case.get("description") or "")[:2000],
            requires=case.get("requires") or [],
            mutates=bool(case.get("mutates")),
            snapshot_code=case.get("snapshot_code"),
            fixture_code=case.get("fixture_code"),
            dataset_id=dataset_ids.get(dataset_local) if dataset_local else None,
            enabled=bool(case.get("enabled", True)),
        )
        db.session.add(row)
        db.session.flush()
        case_ids[local_id] = row.id
        counts["cases"] += 1
        seen_no = set()
        for step in case.get("steps") or []:
            payload = step_payload(step)
            if payload["step_no"] in seen_no:
                fail("PACK_INVALID", f"用例 {row.name} 的步骤号重复：{payload['step_no']}")
            seen_no.add(payload["step_no"])
            db.session.add(TestCaseStep(case_id=row.id, **payload))
            counts["steps"] += 1

    for local_id, case in cases.items():
        for dep in case.get("depends_on") or []:
            target_local = _ref_required(cases, dep.get("case"), "用例")
            if target_local == local_id:
                fail("PACK_INVALID", "用例不能依赖自己")
            db.session.add(
                CaseDependency(
                    case_id=case_ids[local_id],
                    depends_on=case_ids[target_local],
                    var_name=dep.get("var_name"),
                )
            )

    for suite in _require_list(pack, "suites"):
        row = Suite(
            project_id=project.id,
            code=str(suite.get("code") or "")[:64],
            name=str(suite.get("name") or "")[:120],
            description=str(suite.get("description") or "")[:2000],
            enabled=bool(suite.get("enabled", True)),
        )
        db.session.add(row)
        db.session.flush()
        for index, case_local in enumerate(suite.get("cases") or []):
            case_local = _ref_required(cases, case_local, "用例")
            db.session.add(SuiteCase(suite_id=row.id, case_id=case_ids[case_local], sort_no=index))
        counts["suites"] += 1

    for requirement in _require_list(pack, "requirements"):
        row = Requirement(
            project_id=project.id,
            code=str(requirement.get("code") or "")[:40],
            domain=str(requirement.get("domain") or "")[:60],
            title=str(requirement.get("title") or "")[:200],
            role=str(requirement.get("role") or "")[:60],
            precondition=str(requirement.get("precondition") or "")[:4000],
            action=str(requirement.get("action") or "")[:4000],
            expect_ui=str(requirement.get("expect_ui") or "")[:4000],
            expect_code=str(requirement.get("expect_code") or "")[:4000],
            expect_db=str(requirement.get("expect_db") or "")[:4000],
            priority=requirement.get("priority") if requirement.get("priority") in ("P0", "P1", "P2") else "P1",
            enabled=bool(requirement.get("enabled", True)),
        )
        db.session.add(row)
        db.session.flush()
        for case_local in requirement.get("cases") or []:
            case_local = _ref_required(cases, case_local, "用例")
            db.session.add(CaseRequirement(requirement_id=row.id, case_id=case_ids[case_local]))
        counts["requirements"] += 1

    try:
        db.session.flush()
    except IntegrityError:
        db.session.rollback()
        raise AppError("PACK_CONFLICT", "域包内存在重复编码（数据集/套件/需求）", 409) from None
    return project, counts
