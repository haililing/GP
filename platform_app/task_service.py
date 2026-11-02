import copy
import secrets

from flask import current_app, g, has_request_context
from sqlalchemy import func, text

from .contracts import ExecutionInput, StepInput
from .errors import AppError
from .models import (
    CaseResult,
    EnvironmentConfig,
    Element,
    Page,
    PlatformExecutionConfig,
    Project,
    RunLog,
    SecretConfig,
    StepResult,
    Task,
    TaskCase,
    TestCase,
    TestCaseStep,
    User,
    db,
    public,
)
from .security import decrypt_secret
from .validation import canonical_hash, fail, reference, validate_steps

TERMINAL = {"COMPLETED", "FAILED", "INTERRUPTED", "CANCELLED"}


def db_now():
    return db.session.scalar(db.select(func.utc_timestamp(6)))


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


def create_task(user_id, body, key):
    if not key or not 1 <= len(key) <= 100:
        fail("必须提供 1–100 字符的 Idempotency-Key")
    hashed = canonical_hash(body)
    old = db.session.scalar(
        db.select(Task).where(
            Task.created_by == user_id, Task.operation == "CREATE_TEST_RUN", Task.idempotency_key == key
        )
    )
    if old:
        if old.request_hash != hashed:
            raise AppError("IDEMPOTENCY_CONFLICT", "同一幂等键的请求体不同", 409)
        return old
    validate_cases(body["project_id"], body["case_ids"])
    task = Task(
        project_id=body["project_id"],
        created_by=user_id,
        case_ids=body["case_ids"],
        idempotency_key=key,
        request_hash=hashed,
    )
    db.session.add(task)
    # The unique index also resolves simultaneous requests; caller handles the race.
    db.session.commit()
    return task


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


def submit_task(task_id, diagnostic=None):
    task = db.session.scalar(
        db.select(Task).where(Task.id == task_id).with_for_update().execution_options(populate_existing=True)
    )
    if task.status != "CREATED":
        db.session.commit()
        return task
    project = db.session.get(Project, task.project_id)
    user = db.session.get(User, task.created_by)
    if not project.enabled or not user.enabled:
        raise AppError("AUTHORIZATION_REVOKED", "项目或提交者已停用", 409)
    env = db.session.scalar(
        db.select(EnvironmentConfig).where(EnvironmentConfig.project_id == task.project_id)
    )
    if not env:
        fail("必须先配置默认环境")
    config = ExecutionInput.model_validate(db.session.get(PlatformExecutionConfig, 1).config).model_dump()
    run_id = secrets.token_hex(6)
    while db.session.scalar(db.select(Task.id).where(Task.run_id == run_id)):
        run_id = secrets.token_hex(6)
    task.run_id = run_id
    cases = []
    definitions = validate_cases(task.project_id, task.case_ids) if task.case_ids else []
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
    for case_no, (case, raw) in enumerate(definitions, 1):
        case_run_id = secrets.token_hex(8)
        while db.session.scalar(db.select(TaskCase.id).where(TaskCase.case_run_id == case_run_id)):
            case_run_id = secrets.token_hex(8)
        mapping = {"TASK_ID": task.id, "RUN_ID": run_id, "CASE_RUN_ID": case_run_id}
        steps = validate_steps(raw, task.project_id, mapping, config)
        snapshot = {
            "id": case.id if case else None,
            "name": case.name if case else "打开目标页面（无登录准备）",
            "description": case.description if case else "仅打开冻结页面路径；不复用登录态",
            "case_no": case_no,
            "case_run_id": case_run_id,
            "variables": mapping,
            "steps": steps,
        }
        cases.append(snapshot)
        tc = TaskCase(
            task_id=task.id,
            case_id=case.id if case else None,
            case_no=case_no,
            case_run_id=case_run_id,
            snapshot=copy.deepcopy(snapshot),
        )
        db.session.add(tc)
        db.session.flush()
        cr = CaseResult(task_id=task.id, task_case_id=tc.id, case_name=snapshot["name"])
        db.session.add(cr)
        db.session.flush()
        for step in steps:
            db.session.add(
                StepResult(
                    task_id=task.id,
                    case_result_id=cr.id,
                    step_no=step["step_no"],
                    keyword_code=step["keyword_code"],
                    snapshot=copy.deepcopy(step),
                    status="PENDING" if step["enabled"] else "SKIPPED",
                    error_code=None if step["enabled"] else "STEP_DISABLED",
                )
            )
    task.snapshot = {
        "version": 1,
        "environment": public(env),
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
    task.status = "QUEUED"
    task.submitted_at = db_now()
    log(task.id, "TASK_SUBMITTED", "任务快照已冻结并进入串行队列")
    db.session.commit()
    return task


def owned(task_id, worker_id):
    task = db.session.scalar(
        db.select(Task).where(Task.id == task_id).with_for_update().execution_options(populate_existing=True)
    )
    if not task or task.status != "RUNNING" or task.worker_id != worker_id:
        db.session.rollback()
        raise AppError("OWNERSHIP_LOST", "任务所有权已失效", 409)
    return task


def close_unfinished(task, target, reason, when=None):
    when = when or db_now()
    for model in [StepResult, CaseResult]:
        for result in db.session.scalars(
            db.select(model).where(model.task_id == task.id, model.status.in_(["PENDING", "RUNNING"]))
        ).all():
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


def cancel_task(task_id, reason):
    from .audit import record

    if not reason.strip():
        fail("取消原因不能为空白")
    task = db.session.scalar(
        db.select(Task).where(Task.id == task_id).with_for_update().execution_options(populate_existing=True)
    )
    if task.status in TERMINAL:
        raise AppError("TASK_TERMINAL", "任务已终结，不能取消", 409)
    if task.cancel_requested_at:
        if task.cancel_reason != reason:
            raise AppError("CANCEL_CONFLICT", "取消请求已存在，请保留原原因", 409)
        db.session.commit()
        return task
    task.cancel_requested_at, task.cancel_reason = db_now(), reason
    if task.status in {"CREATED", "QUEUED"}:
        task.status, task.finished_at = "CANCELLED", db_now()
        task.error_code, task.message = "TASK_CANCELLED", "管理员取消等待任务，未执行浏览器操作"
        close_unfinished(task, "SKIPPED", "TASK_CANCELLED")
    record(
        "TASK_CANCEL_REQUESTED",
        "管理员请求取消任务，已保存原因",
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


def recover_stale():
    threshold = current_app.config["HEARTBEAT_LOST"]
    condition = (
        func.timestampdiff(text("MICROSECOND"), Task.last_heartbeat, func.utc_timestamp(6))
        > threshold * 1_000_000
    )
    rows = db.session.scalars(
        db.select(Task)
        .where(Task.status == "RUNNING", condition)
        .with_for_update()
        .execution_options(populate_existing=True)
    ).all()
    for task in rows:
        when = db_now()
        task.status, task.error_code = "INTERRUPTED", "WORKER_HEARTBEAT_LOST"
        task.finished_at = task.interrupted_at = when
        task.interrupted_reason = "数据库 UTC 时间检测到 Worker 心跳超过阈值；不自动重跑"
        close_unfinished(task, "INTERRUPTED", "TASK_INTERRUPTED", when)
        log(task.id, "WORKER_HEARTBEAT_LOST", task.interrupted_reason, level="ERROR")
    db.session.commit()
    return len(rows)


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


def claim(worker_id):
    recover_stale()
    if db.session.scalar(db.select(Task.id).where(Task.status == "RUNNING").limit(1)):
        db.session.rollback()
        return None
    task = db.session.scalar(
        db.select(Task)
        .where(Task.status == "QUEUED")
        .order_by(Task.submitted_at, Task.id)
        .limit(1)
        .with_for_update(skip_locked=True)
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
    task.started_at = task.last_heartbeat = db_now()
    log(task.id, "TASK_STARTED", "独立 Worker 已领取任务")
    task_id = task.id
    db.session.commit()
    return task_id
