"""测试任务创建、快照冻结、队列调度与生命周期管理服务（task_service.py）。

职责概述：
1. 任务创建与幂等控制（create_task）：基于 Idempotency-Key 与规范化请求哈希拦截重复提交，校验所选用例并按有向无环图（DAG）完成前置依赖拓扑排序（dependency_graph）。
2. 步骤快照冻结与入队（submit_task）：展开执行轮次、数据集行与浏览器视口矩阵，将每步的元素主备定位器链、页面路径、登录角色策略及数据恢复策略固化为不可变 JSON 快照（TaskCase / StepResult.snapshot），并将任务推进至 QUEUED 队列。
3. 环境感知抢单与失联回收（claim / cancel_task / recover_stale）：按并发上限与目标隔离环境互斥条件加行锁领取待执行任务，处理排队/运行态取消及失联 Worker 任务回收。
"""

import copy
import secrets

from flask import current_app, g, has_request_context
from sqlalchemy import func, text

from . import env_service
from .contracts import ExecutionInput, StepInput
from .errors import AppError
from .models import (
    CaseDependency,
    CaseResult,
    Dataset,
    DatasetRow,
    Environment,
    EnvironmentConfig,
    Element,
    Page,
    PlatformExecutionConfig,
    Project,
    RunLog,
    SecretConfig,
    StepResult,
    Suite,
    SuiteCase,
    Task,
    TaskCase,
    TestCase,
    TestCaseStep,
    User,
    WorkerStatus,
    db,
    public,
)
from .security import decrypt_secret
from .validation import (
    canonical_hash,
    fail,
    missing_capabilities,
    origin,
    reference,
    validate_steps,
)

TERMINAL = {"COMPLETED", "FAILED", "INTERRUPTED", "CANCELLED"}


# region 幂等请求、数据库时钟与日志
def idempotent_body(body):
    """返回参与幂等指纹的请求体。

    `POST /tasks` 用 pydantic 的 `model_dump()` 组装请求体：新增的布尔字段即使客户端没传，
    也会以 False 出现在 body 里。历史任务的 request_hash 里没有这个键，默认值一旦参与哈希，
    同一个幂等键的合法重放就会被判成 IDEMPOTENCY_CONFLICT。默认值等于"没发生"时删掉键，
    只有 true 才改变指纹。
    """
    if body.get("restore_after_task"):
        return body
    return {key: value for key, value in body.items() if key != "restore_after_task"}


def db_now():
    return db.session.scalar(db.select(func.utc_timestamp(6)))


# 自动化测试任务监控与系统日志管理通过 task_id 关联运行事件。记录用例和步骤编号，便于从异常追溯到具体操作。
# 由调用方统一提交，使日志和对应的状态同时可见。
def log(task_id, event, message, case_result_id=None, step_result_id=None, level="INFO", details=None):
    db.session.add(
        RunLog(
            source="API" if has_request_context() else "WORKER",
            actor_id=getattr(getattr(g, "user", None), "id", None) if has_request_context() else None,
            request_id=getattr(g, "request_id", None) if has_request_context() else None,
            task_id=task_id,
            case_result_id=case_result_id,
            step_result_id=step_result_id,
            level=level,
            event=event,
            message=message,
            details=details or {},
        )
    )
# endregion


# region 执行任务 · 用例范围、依赖检查与浏览器组合
# 再次检查所选用例属于当前项目且具备可执行步骤，不能只依赖页面按钮是否可点。
def validate_cases(project_id, case_ids):
    if (
        not case_ids
        or any(type(item) is not int or item <= 0 for item in case_ids)
        or len(case_ids) != len(set(case_ids))
    ):
        fail("用例列表不能为空、重复或包含非正整数")
    result = []
    for case_id in case_ids:
        case = reference(TestCase, case_id, project_id)
        if case.dataset_id is not None:
            dataset = db.session.get(Dataset, case.dataset_id)
            if dataset is None or dataset.project_id != project_id or not dataset.enabled:
                fail("用例绑定的数据集不存在、跨项目或已停用")
            enabled_rows = db.session.scalar(
                db.select(func.count())
                .select_from(DatasetRow)
                .where(DatasetRow.dataset_id == dataset.id, DatasetRow.enabled)
            )
            if not enabled_rows:
                fail("用例绑定的数据集没有启用行")
        steps = db.session.scalars(
            db.select(TestCaseStep).where(TestCaseStep.case_id == case_id).order_by(TestCaseStep.step_no)
        ).all()
        if not any(s.enabled for s in steps):
            fail("用例没有启用步骤")
        raw = [
            {
                k: public(s)[k]
                for k in [
                    "step_no",
                    "keyword_code",
                    "session",
                    # 板块跟着冻结进快照：漏了它，历史报告就只剩"第 23 步失败"
                    "section",
                    "element_id",
                    "params",
                    "precondition_state_id",
                    "expected_state_id",
                    "timeout_ms",
                    "enabled",
                ]
            }
            for s in steps
        ]
        result.append((case, raw))
    return result


def resolve_case_ids(project_id, body):
    if body.get("suite_id"):
        suite = db.session.get(Suite, body["suite_id"])
        if suite is None or suite.project_id != project_id or not suite.enabled:
            fail("套件不存在、跨项目或已停用")
        rows = db.session.scalars(
            db.select(SuiteCase)
            .where(SuiteCase.suite_id == suite.id)
            .order_by(SuiteCase.sort_no, SuiteCase.id)
        ).all()
        ids = [row.case_id for row in rows]
        if not ids:
            fail("套件没有用例")
        return ids
    return body.get("case_ids") or []


# 测试用例 · 检查用例依赖关系
# 将用例之间的先后约束表示为图，后续遍历时才能识别循环和缺失的依赖。
def dependency_graph(project_id, case_ids):
    """返回 (排序后的用例, 每个用例在本批次内缺失的依赖)。"""
    selected = set(case_ids)
    rows = db.session.scalars(db.select(CaseDependency).where(CaseDependency.case_id.in_(selected))).all()
    inside = {}
    missing = {}

    # inside 存同批已选的依赖，missing 存本次没选的依赖。
    # 两者都以需要前置条件的用例编号为键。
    for row in rows:
        if row.depends_on in selected:
            inside.setdefault(row.case_id, []).append(row.depends_on)
        else:
            missing.setdefault(row.case_id, []).append(row.depends_on)

    # order 是可以执行的顺序。temp 记住当前递归路径，
    # done 记住已经排好位置的用例。
    order, temp, done = [], set(), set()

    def visit(node):
        if node in done:
            return

        # 沿审批找到申请，再沿申请回到审批，说明依赖成环。继续递归既排不出起点，也无法结束。
        if node in temp:
            fail("用例依赖存在环，无法确定执行顺序")
        temp.add(node)

        # 先递归访问所有前置用例，再把当前用例追加到 order。两个审批都依赖同一条申请时，
        # done 可以避免重复添加。
        for dep in inside.get(node, []):
            visit(dep)
        temp.discard(node)
        done.add(node)
        order.append(node)

    for case_id in case_ids:
        visit(case_id)
    return order, missing


# 浏览器和视口决定一套步骤需要在哪些执行条件下运行。
def check_matrix(matrix, browser="chromium"):
    """按提交时的平台浏览器和所选视口展开。"""
    from .contracts import parse_viewport

    viewports = list(matrix.get("viewports") or ["1440x900"])
    for value in viewports:
        parse_viewport(value)
    return [browser], viewports
# endregion


# region 执行任务 · 创建任务草稿与定位诊断
# 提交测试任务前，create_task 按用例或套件确定范围并创建草稿。重复请求用幂等键识别，草稿不会被 Worker 领取。
def create_task(user_id, body, key, commit=True):
    if not key or not 1 <= len(key) <= 100:
        fail("必须提供 1–100 字符的 Idempotency-Key")

    # 执行任务 · 幂等创建
    # hashed 表示本次创建请求的内容。重复点击可能带来两次相同请求，
    # 要结合创建者和防重复键检查。
    hashed = canonical_hash(idempotent_body(body))
    old = db.session.scalar(
        db.select(Task).where(
            Task.created_by == user_id, Task.operation == "CREATE_TEST_RUN", Task.idempotency_key == key
        )
    )
    if old:
        if old.request_hash != hashed:
            raise AppError("IDEMPOTENCY_CONFLICT", "同一幂等键的请求体不同", 409)
        return old

    # case_ids 保存选择的用例编号。套件也要先展开成具体用例，
    # 后面才能用同一条路径校验。
    # 任务清单在提交前以 JSON 保存，创建时与项目永久删除互斥。
    project = db.session.get(Project, body["project_id"], with_for_update={"read": True}, populate_existing=True)
    if not project or project.archived_at:
        raise AppError("PROJECT_UNAVAILABLE", "项目不存在或已归档", 409)
    case_ids = resolve_case_ids(body["project_id"], body)
    validate_cases(body["project_id"], case_ids)
    ordered, _missing = dependency_graph(body["project_id"], case_ids)

    # matrix 记录用户选的视口、恢复方式和可选的环境编号。
    # 浏览器窗口尺寸会影响按钮布局，真正执行的组合在提交时展开。
    matrix = {
        "viewports": list(body.get("viewports") or ["1440x900"]),
        # 建任务时只记意图；真正冻结成 restore_policy 是在提交（submit_task）时，
        # 那时才看得见用例的 mutates/snapshot_code。
        "restore_after_task": bool(body.get("restore_after_task")),
    }
    environment_code = body.get("environment_code")
    if environment_code:
        # 建任务时就校验：名字错、环境坏、跨项目都在这里拒绝，不等排队到 Worker 才报
        # ENV_UNAVAILABLE（那条错误分不清"名字写错"和"真的没空闲"）。
        env_service.pinned(environment_code, body["project_id"])
        matrix["environment_code"] = environment_code

    # 这里只创建任务外层记录。真正的执行目录、
    # 用例实例和步骤结果在 submit_task 中构造。
    task = Task(
        project_id=body["project_id"],
        created_by=user_id,
        repeat_count=body.get("repeat", 1),
        case_ids=ordered,
        matrix=matrix,
        idempotency_key=key,
        request_hash=hashed,
    )
    db.session.add(task)
    # 数据库唯一索引处理并发创建冲突。调用方回滚后按幂等键读取原任务。
    if commit:
        db.session.commit()
    else:
        # 调度器要把"建任务 + 占槽位"放进同一个事务里，提交交给它自己。
        db.session.flush()
    return task


# 界面元素 · 创建定位诊断任务
# element_id 指定要验证的控件。可先运行准备用例进入目标页面，再由 Worker 检查定位结果。
def create_locator_check(user_id, element_id, body, key):
    if not key or not 1 <= len(key) <= 100:
        fail("必须提供 1–100 字符的 Idempotency-Key")
    request_hash = canonical_hash({"element_id": element_id, **body})
    old = db.session.scalar(
        db.select(Task).where(
            Task.created_by == user_id, Task.operation == "CREATE_LOCATOR_CHECK", Task.idempotency_key == key
        )
    )
    if old:
        if old.request_hash != request_hash:
            raise AppError("IDEMPOTENCY_CONFLICT", "同一幂等键的请求体不同", 409)
        return old
    target = db.session.get(Element, element_id)
    target = reference(Element, element_id, target.project_id)
    page = reference(Page, target.page_id, target.project_id)
    preparation_id = body["preparation_case_id"]
    if preparation_id is not None:
        validate_cases(target.project_id, [preparation_id])
    task = Task(
        project_id=target.project_id,
        created_by=user_id,
        kind="LOCATOR_CHECK",
        operation="CREATE_LOCATOR_CHECK",
        idempotency_key=key,
        request_hash=request_hash,
        case_ids=[preparation_id] if preparation_id is not None else [],
    )
    db.session.add(task)
    db.session.flush()
    return submit_task(task.id, diagnostic={"target": public(target), "page": public(page), **body})
# endregion


# region 执行任务 · 任务提交、执行实例展开与快照冻结
# 提交测试任务时锁定草稿，展开执行实例并冻结步骤。快照、结果占位记录和 QUEUED 状态必须在同一事务提交。
def submit_task(task_id, diagnostic=None):
    # 对同一条任务加行锁，避免两次提交同时展开用例、重复写入执行记录。
    task = db.session.scalar(
        db.select(Task).where(Task.id == task_id).with_for_update().execution_options(populate_existing=True)
    )

    # 用户重复提交或任务已被其他请求处理时，返回当前状态，不能再创建第二批执行记录。
    if task.status != "CREATED":
        db.session.commit()
        return task

    # 创建和提交可能间隔很久。重新读取项目与创建人，防止期间账号或项目已经停用。
    project = db.session.get(Project, task.project_id)
    user = db.session.get(User, task.created_by)
    if project.archived_at or not project.enabled or not user.enabled:
        raise AppError("AUTHORIZATION_REVOKED", "项目或提交者已停用", 409)
    env = db.session.scalar(
        db.select(EnvironmentConfig).where(EnvironmentConfig.project_id == task.project_id)
    )
    if not env:
        fail("必须先配置默认环境")
    # 自动化执行环境管理提供默认执行参数。这里只复制 ExecutionInput 声明的字段，防止把同一配置行中的关键字策略带进来。
    stored = db.session.get(PlatformExecutionConfig, 1).config
    config = ExecutionInput.model_validate(
        {k: v for k, v in stored.items() if k in ExecutionInput.model_fields}
    ).model_dump()

    # run_id 是便于在页面和日志里认出本次执行的短标识。
    # task.id 是数据库用于关联其他表的主键。
    run_id = secrets.token_hex(6)
    while db.session.scalar(db.select(Task.id).where(Task.run_id == run_id)):
        run_id = secrets.token_hex(6)
    task.run_id = run_id
    cases = []
    # 执行任务 · 读取用例定义
    # 重新读取用例定义，防止用户打开执行页后，协作者又停用了某个用例。
    definitions = validate_cases(task.project_id, task.case_ids) if task.case_ids else []

    # 定位诊断允许不选准备流程。没有前置用例时，先构造打开目标页面的最小步骤。
    if diagnostic is not None and not definitions:
        definitions = [
            (
                None,
                [
                    StepInput(
                        step_no=1, keyword_code="OPEN", params={"path": diagnostic["page"]["path"]}
                    ).model_dump()
                ],
            )
        ]
    # 把依赖分为已选和未选两类。前者可以安排顺序，后者不能假定本次已经执行。
    selected = set(task.case_ids)
    inside_dependencies, outside_dependencies = {}, {}
    if selected:
        # 逐条检查依赖关系。例子是审批依赖创建借用申请，只有两条都在本批中，
        # 才可以检查前者是否执行成功。
        for dep in db.session.scalars(
            db.select(CaseDependency).where(CaseDependency.case_id.in_(selected))
        ).all():
            if dep.depends_on in selected:
                inside_dependencies.setdefault(dep.case_id, []).append(dep.depends_on)
            else:
                outside_dependencies.setdefault(dep.case_id, []).append(dep.depends_on)

    # 执行任务 · 确定数据恢复范围
    # mutating_ids 表示声明会改变业务数据的用例。工作台打开任务结束恢复时，
    # 仍需在批内保留前一条写入的数据。
    # 恢复策略：默认按任务恢复；只有纯写用例（不含依赖链）才逐条恢复。
    mutating_ids = [case.id for case, _ in definitions if case is not None and case.mutates]
    if (task.matrix or {}).get("restore_after_task"):
        # 工作台新入口：Worker 必须租到受管环境，起点是"实际租到那台"的默认快照。
        # 提交时还不知道会租到哪台，所以 baseline/scenario 都留空；用例的 mutates 与
        # snapshot_code 只作为记录，不换起点、不在用例之间再次恢复。任务结束仍走
        # env_service.release 的默认恢复。
        restore_policy = {
            "mode": "task",
            "baseline": None,
            "scenario": None,
            "scenario_conflict": [],
            "mutating_case_ids": mutating_ids,
            "blocked_by_dependencies": bool(mutating_ids and inside_dependencies),
            "restore_after_task": True,
        }
    else:
        # 兼容旧的提交方式。如果存在批内依赖，逐条恢复会清掉下一条所需的数据，因此改用整批恢复。
        policy_mode = "case" if mutating_ids else "task"
        if mutating_ids and inside_dependencies:
            policy_mode = "task"
        pool_env = db.session.scalar(db.select(Environment).order_by(Environment.id))
        scenarios = {case.snapshot_code for case, _ in definitions if case is not None and case.snapshot_code}
        restore_policy = {
            "mode": policy_mode,
            "baseline": pool_env.snapshot_code if pool_env else None,
            # 任务级恢复时整批只能有一个场景快照；多个场景就退回 baseline 并在策略里标冲突
            "scenario": scenarios.pop() if len(scenarios) == 1 else None,
            "scenario_conflict": sorted(scenarios) if len(scenarios) > 1 else [],
            "mutating_case_ids": mutating_ids,
            "blocked_by_dependencies": bool(mutating_ids and inside_dependencies),
        }
    # 执行任务 · 展开执行组合
    # 从这里开始展开轮次、数据行和执行条件。同一个用例编号可能对应多条运行实例。
    repeat = int(task.repeat_count or 1)
    browsers, viewports = check_matrix(task.matrix or {}, config["browser"])

    # 按用例、轮次、数据行、浏览器和视口展开执行实例。
    variants = []

    # raw 是这条用例原始步骤。rows 是驱动它的数据行。先取得数据，再按轮次、数据、
    # 浏览器、视口组合。
    for case, raw in definitions:
        rows = []
        if case is not None and case.dataset_id is not None:
            rows = db.session.scalars(
                db.select(DatasetRow)
                .where(DatasetRow.dataset_id == case.dataset_id, DatasetRow.enabled)
                .order_by(DatasetRow.row_no)
            ).all()

        # rows 为空时仍应按默认输入执行一次。若选了两行数据、
        # 两种视口且只有一轮和一种浏览器，就会产生四个实例。
        for round_no in range(1, repeat + 1):
            for row in rows or [None]:
                for browser in browsers:
                    for viewport in viewports:
                        variants.append((case, raw, row, round_no, browser, viewport))

    # 执行任务 · 生成实例编号并绑定变量
    # case_no 表示任务内顺序，case.id 指原始设计，
    # case_run_id 标识一次运行。诊断任务没有准备流程时，case 也可能为空。
    for case_no, (case, raw, row, round_no, browser, viewport) in enumerate(variants, 1):
        case_run_id = secrets.token_hex(8)
        while db.session.scalar(db.select(TaskCase.id).where(TaskCase.case_run_id == case_run_id)):
            case_run_id = secrets.token_hex(8)
        # 任务编号在同批内共享，运行实例编号用于区分同一用例的不同执行记录。
        # 同一行数据可在多个浏览器或轮次中复用。CASE_RUN_ID 只属于当前展开实例，可用于区分测试记录。
        mapping = {"TASK_ID": task.id, "RUN_ID": run_id, "CASE_RUN_ID": case_run_id}
        if row is not None:
            mapping.update({k: str(v) for k, v in (row.values_json or {}).items()})

        # 将变量、当前配置和原始步骤交给 validation.validate_steps，
        # 得到已经补齐元素及状态定义的执行步骤。
        steps = validate_steps(raw, task.project_id, mapping, config)
        base_name = case.name if case else "打开目标页面（无登录准备）"
        name = f"{base_name} · 第 {row.row_no} 行" if row is not None else base_name
        if repeat > 1:
            name = f"{name} · 第 {round_no} 轮"
        if len(viewports) > 1:
            name = f"{name} · {viewport}"
        if len(browsers) > 1:
            name = f"{name} · {browser}"
        inside = inside_dependencies.get(case.id, []) if case else []
        missing_deps = outside_dependencies.get(case.id, []) if case else []
        # 把当前版本的步骤与运行所需的资料放进快照，历史任务不必回查后来编辑过的用例。
        snapshot = {
            "id": case.id if case else None,
            "name": name,
            "description": case.description if case else "仅打开冻结页面路径；不复用登录态",
            "requires": list(case.requires or []) if case else [],
            "mutates": bool(case.mutates) if case else False,
            "snapshot_code": case.snapshot_code if case else None,
            "depends_on": inside,
            "case_no": case_no,
            "case_run_id": case_run_id,
            "repeat_no": round_no,
            "dataset_row_no": row.row_no if row is not None else None,
            "browser": browser,
            "viewport": viewport,
            "variables": mapping,
            "steps": steps,
        }
        cases.append(snapshot)

        # 执行任务 · 保存执行计划与结果关联
        # 先 flush 取得 tc.id，再写入 cr.task_case_id。后续各条 StepResult 通过 cr.id 归到同一次执行。
        # TaskCase 记录本次计划执行的内容，下面的 CaseResult 负责记录它实际跑成什么样。
        tc = TaskCase(
            task_id=task.id,
            case_id=case.id if case else None,
            case_no=case_no,
            repeat_no=round_no,
            case_run_id=case_run_id,
            dataset_row_no=row.row_no if row is not None else None,
            browser=browser,
            viewport=viewport,
            snapshot=copy.deepcopy(snapshot),
        )
        db.session.add(tc)
        # 先取得执行计划主键，再建立对应的 CaseResult。测试用例编号无法区分同一任务中的多次执行。
        db.session.flush()
        cr = CaseResult(
            task_id=task.id,
            task_case_id=tc.id,
            case_name=name,
            repeat_no=round_no,
            dataset_row_no=row.row_no if row is not None else None,
            browser=browser,
            viewport=viewport,
        )
        db.session.add(cr)
        db.session.flush()

        # missing 代表项目缺少的能力。依赖缺失也会阻止执行，但要另记原因，
        # 这样报告才知道为什么跳过。
        missing = missing_capabilities(task.project_id, snapshot["requires"]) if case else []
        # 依赖没有一起提交时记录缺失原因，不能直接把这条用例标为通过。
        if missing_deps:
            missing = [f"CASE_DEPENDENCY_MISSING:{item}" for item in missing_deps]
        if missing:
            cr.status = "SKIPPED"
            cr.skip_reason = (
                "CAPABILITY_MISSING:" + ",".join(missing) if not missing_deps else ",".join(missing)
            )
            cr.message = (
                "本项目未声明能力：" + "、".join(missing)
                if not missing_deps
                else "依赖的用例不在本次任务中：" + "、".join(str(x) for x in missing_deps)
            )
            cr.finished_at = db_now()
            log(
                task.id,
                "CASE_SKIPPED",
                cr.message,
                case_result_id=cr.id,
                details={"missing": missing, "requires": snapshot["requires"]},
            )

        # 结果查看 · 初始化步骤结果
        # 执行前就为步骤建立结果位置，便于监控页区分尚未开始、已跳过和正在运行。
        for step in steps:
            db.session.add(
                StepResult(
                    task_id=task.id,
                    case_result_id=cr.id,
                    step_no=step["step_no"],
                    keyword_code=step["keyword_code"],
                    session=step.get("session") or "default",
                    # 板块名冻结进结果行：报告按它聚合，历史任务不会因为后来改了板块名而变
                    section=step.get("section"),
                    snapshot=copy.deepcopy(step),
                    status="SKIPPED" if (not step["enabled"] or missing) else "PENDING",
                    error_code=(
                        "CAPABILITY_MISSING" if missing else None if step["enabled"] else "STEP_DISABLED"
                    ),
                    message=cr.message if missing else None,
                )
            )

    # 冻结任务允许访问的来源，覆盖可能分配到的隔离环境。
    # 计算本次允许打开的地址范围，既要考虑项目配置，也要考虑选定的隔离环境。
    frozen_env = public(env)

    # 允许来源由项目地址和可用隔离环境共同确定。限定项目范围后，
    # 仍要考虑用户是否指定了某个环境。
    # 环境池里的每个环境都可能被租到：把它们的来源一并写进快照白名单，
    # 运行期只替换 base_url，不再改快照其余部分。
    pool_origins = set(frozen_env["allowed_origins"])
    pool = db.select(Environment).where(
        Environment.status != "BROKEN",
        db.or_(Environment.project_id.is_(None), Environment.project_id == task.project_id),
    )
    if (task.matrix or {}).get("environment_code"):
        pool = pool.where(Environment.code == task.matrix["environment_code"])
    for row in db.session.scalars(pool):
        pool_origins.add(origin(row.frontend_url))
        pool_origins.add(origin(row.backend_url))
    frozen_env = {**frozen_env, "allowed_origins": sorted(pool_origins)}
    task.snapshot = {
        "version": 1,
        "environment": frozen_env,
        "restore_policy": restore_policy,
        "execution": config,
        "variables": {"TASK_ID": task.id, "RUN_ID": run_id},
        "cases": cases,
        "sensitive_elements": [
            public(el)
            for el in db.session.scalars(
                db.select(Element).where(Element.project_id == task.project_id, Element.sensitive)
            )
        ],
    }
    if diagnostic is not None:
        task.snapshot = {**task.snapshot, "diagnostic": copy.deepcopy(diagnostic)}

    # 执行任务 · 提交快照并入队
    # 最后再入队，让 Worker 第一次读到 QUEUED 时就能取到完整的用例和步骤快照。
    task.status = "QUEUED"
    task.submitted_at = db_now()
    log(task.id, "TASK_SUBMITTED", "任务快照已冻结并进入串行队列")
    db.session.commit()
    return task
# endregion


# region 执行任务 · 任务所有权、取消与失联回收
def owned(task_id, worker_id):
    task = db.session.scalar(
        db.select(Task).where(Task.id == task_id).with_for_update().execution_options(populate_existing=True)
    )
    if not task or task.status != "RUNNING" or task.worker_id != worker_id:
        db.session.rollback()
        raise AppError("OWNERSHIP_LOST", "任务所有权已失效", 409)
    return task


def close_unfinished(task, target, reason, when=None):
    # 中断时保留已完成结果。执行中的步骤记为中断，尚未开始的步骤记为跳过并写入原因。
    when = when or db_now()
    for model in [StepResult, CaseResult]:
        for result in db.session.scalars(
            db.select(model).where(model.task_id == task.id, model.status.in_(["PENDING", "RUNNING"]))
        ).all():
            # 中断发生时，已经开始的动作和根本没轮到的动作需要分开处理，耗时和截图说明也不同。
            running = result.status == "RUNNING"
            result.status = target if running else "SKIPPED"
            result.error_code = reason
            result.message = (
                "管理员请求取消，后续操作已停止；已发生的业务动作不会撤销"
                if reason == "TASK_CANCELLED"
                else "任务无法继续，已按实际执行进度收尾"
            )
            result.finished_at = when
            if result.started_at:
                result.duration_ms = max(0, int((when - result.started_at).total_seconds() * 1000))
            if isinstance(result, StepResult) and running and result.screenshot_status == "NOT_REQUIRED":
                result.screenshot_status = "UNAVAILABLE"
                result.screenshot_reason = (
                    "结束时没有可用页面，无法还原现场"
                    if reason == "TASK_CANCELLED"
                    else "执行进程或浏览器不可用，无法恢复中断现场截图"
                )
    if task.kind == "LOCATOR_CHECK" and task.probe_result is None:
        task.probe_result = unexecuted_probe(reason, "诊断未完成，任务已按故障规则收尾")


# 执行任务 · 处理取消请求
# 任务监控发起终止时，草稿和等待中的任务可直接结束。运行中的任务记录取消时间与原因，由 Worker 在检查点停止。
def cancel_task(task_id, reason):
    from .audit import record

    if not reason.strip():
        fail("取消原因不能为空白")
    task = db.session.scalar(
        db.select(Task).where(Task.id == task_id).with_for_update().execution_options(populate_existing=True)
    )
    if task.status in TERMINAL:
        raise AppError("TASK_TERMINAL", "任务已终结，不能取消", 409)

    # 再次提交相同原因时不重复记录。若同一取消请求的原因变了，则报告冲突。
    if task.cancel_requested_at:
        if task.cancel_reason != reason:
            raise AppError("CANCEL_CONFLICT", "取消请求已存在，请保留原原因", 409)
        db.session.commit()
        return task
    task.cancel_requested_at, task.cancel_reason = db_now(), reason

    # CREATED 和 QUEUED 还没有浏览器动作，可直接结束。运行中先写入取消时间，
    # 等待 Worker.guard 接手。
    if task.status in {"CREATED", "QUEUED"}:
        task.status, task.finished_at = "CANCELLED", db_now()
        task.error_code, task.message = "TASK_CANCELLED", "待执行任务已取消，未执行浏览器操作"
        close_unfinished(task, "SKIPPED", "TASK_CANCELLED")
    record(
        "TASK_CANCEL_REQUESTED",
        "收到任务取消请求，已保存原因",
        task_id=task.id,
        details={"task_id": task.id, "status": task.status},
    )
    db.session.commit()
    return task


def unexecuted_probe(code, message):
    return {
        "executed": False,
        "success": False,
        "match_count": None,
        "visible": None,
        "error_code": code,
        "message": message,
        "screenshot_status": "UNAVAILABLE",
        "screenshot_reason": "未完成目标观察，无法还原诊断现场",
        "artifact_id": None,
        "current_url": None,
        "started_at": None,
        "finished_at": None,
        "duration_ms": None,
    }


# 任务与所属 Worker 的心跳同时过期才判定失联。保留现场并终止未完成结果，避免自动重跑重复写入业务数据。
def recover_stale():
    # threshold 是心跳有效期的分界线。当前时间要与心跳使用同一个时钟，
    # 避免把健康进程误判为失联。
    threshold = current_app.config["HEARTBEAT_LOST"]
    condition = (
        func.timestampdiff(text("MICROSECOND"), Task.last_heartbeat, func.utc_timestamp(6))
        > threshold * 1_000_000
    )
    # 只有"任务行太久没心跳"还不够：Worker 可能正卡在一次耗时操作里（环境恢复、Chromium 启动），
    # 主线程没走到 guard()，但它的心跳线程还活着。必须同时确认 Worker 也失联，才能判任务死亡。
    # 否则任何一次任务详情轮询都会把活着的任务判成 WORKER_HEARTBEAT_LOST（task 276 就是这样）。
    alive_workers = db.select(WorkerStatus.worker_id).where(
        WorkerStatus.last_heartbeat.isnot(None),
        func.timestampdiff(text("SECOND"), WorkerStatus.last_heartbeat, func.utc_timestamp()) < threshold,
    )
    rows = db.session.scalars(
        db.select(Task)
        .where(Task.status == "RUNNING", condition, Task.worker_id.notin_(alive_workers))
        .with_for_update()
        .execution_options(populate_existing=True)
    ).all()
    for task in rows:
        when = db_now()
        task.status, task.error_code = "INTERRUPTED", "WORKER_HEARTBEAT_LOST"
        task.finished_at = task.interrupted_at = when
        task.interrupted_reason = "任务行与 Worker 心跳同时超过阈值才判定失联；不自动重跑"
        close_unfinished(task, "INTERRUPTED", "TASK_INTERRUPTED", when)
        log(task.id, "WORKER_HEARTBEAT_LOST", task.interrupted_reason, level="ERROR")
    db.session.commit()
    return len(rows)
# endregion


# region 执行任务 · 并发调度与任务领取
# 快照保存测试内容，不永久授予执行权限。账号、项目及引用的凭据可能在排队期间被停用。
def check_security(task):
    project = db.session.get(Project, task.project_id, populate_existing=True)
    user = db.session.get(User, task.created_by, populate_existing=True)
    if not project.enabled or not user.enabled:
        raise AppError("AUTHORIZATION_REVOKED", "项目或提交者已停用", 409)
    for case in task.snapshot["cases"]:
        for step in case["steps"]:
            if "secret" in step:
                secret = db.session.get(SecretConfig, step["secret"]["id"], populate_existing=True)
                decrypt_secret(secret)


# 处于收尾阶段的任务仍占用环境，只有明确指定不同环境时才允许与其并行。
# 并发槽位只是第一道条件。目标环境不能相同，未指定环境的旧任务也不能冒险并行。
def can_run_together(target, occupied, limit):
    """未指定环境的历史任务仍独占 Worker，不猜测它将租用哪个环境。"""
    if not occupied:
        return True
    return bool(target and len(occupied) < limit and all(occupied) and target not in occupied)


# 执行任务 · 领取排队任务
# 调度线程传入 worker_id 和仍在收尾的 reserved。先排除环境冲突，再锁定候选任务并复核状态。
def claim(worker_id, reserved=None):
    recover_stale()
    # 调度线程是唯一领取者。运行记录可能先于环境恢复结束，保留线程中的租用意图直到释放。
    settings = db.session.get(PlatformExecutionConfig, 1, populate_existing=True)

    # 自动化执行环境管理调整的并发上限从本次领取生效。即使允许两个任务并行，也要使用不同的隔离环境。
    limit = min(2, max(1, int(settings.config.get("max_concurrent_tasks", 1)))) if settings else 1

    # reserved 包含调度线程仍在收尾的任务。再按任务编号合并数据库中的运行记录，
    # 避免同一任务计数两次。
    running = dict(reserved or {})
    for tid, matrix in db.session.execute(db.select(Task.id, Task.matrix).where(Task.status == "RUNNING")):
        running[tid] = (matrix or {}).get("environment_code")
    if len(running) >= limit or (running and not all(running.values())):
        db.session.rollback()
        return None
    # 先只锁 id 再读整行。
    # 直接 `select(Task).order_by(...)` 会把整行（含几 MB 的 snapshot JSON）读进来排序，
    # MySQL 的 sort buffer 顶不住就报 1038 Out of sort memory——78 条用例的任务正好能触发。
    # 锁 id 一样能占住这一行（InnoDB 的 FOR UPDATE 锁行不锁列），排序只涉及两个索引列。
    candidates = db.session.execute(
        db.select(Task.id, Task.matrix).where(Task.status == "QUEUED").order_by(Task.submitted_at, Task.id)
    )

    # blocked 保存已租用或正在恢复的环境编号。任务已显示完成时，
    # 环境恢复仍有可能没有结束。
    blocked = set(
        db.session.scalars(db.select(Environment.code).where(Environment.status.in_(["LEASED", "RESTORING"])))
    )
    candidate_id = None

    # 逐个查看候选。目标环境暂不可用时继续查下一条，所以同一环境可以排队而其他环境继续运行。
    for tid, matrix in candidates:
        target = (matrix or {}).get("environment_code")
        if target not in blocked and can_run_together(target, list(running.values()), limit):
            candidate_id = tid
            break
    if candidate_id is None:
        db.session.rollback()
        return None

    # 执行任务 · 锁定候选并复核执行条件
    # 在选定候选后再加锁并复核状态。列表查询之后用户仍可能取消任务，不能按旧列表直接开跑。
    task = db.session.scalar(
        # 仅锁定已选中的候选行。若该行已被其他事务锁住则跳过，下一次调度会重新检查。
        db.select(Task)
        .where(Task.id == candidate_id, Task.status == "QUEUED")
        .with_for_update(skip_locked=True)
        .execution_options(populate_existing=True)
    )
    if not task:
        db.session.rollback()
        return None
    try:
        check_security(task)
    except AppError as e:
        task.status, task.error_code, task.message, task.finished_at = "FAILED", e.code, e.message, db_now()
        close_unfinished(task, "FAIL", "TASK_FAILED")
        log(task.id, e.code, e.message, level="ERROR")
        db.session.commit()
        return None
    task.status, task.worker_id = "RUNNING", worker_id

    # 开始时间用于计算排队时长，首次心跳让其他检查能识别任务刚刚被接手。
    task.started_at = task.last_heartbeat = db_now()
    log(task.id, "TASK_STARTED", "独立 Worker 已领取任务")
    task_id = task.id
    db.session.commit()
    return task_id
# endregion
