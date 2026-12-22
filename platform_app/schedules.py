"""定时回归测试计划调度与防重叠槽位管理模块（schedules.py）。

职责概述：
由 Worker 在空闲轮询间隙触发（tick），结合 `regression_run.open_slot` 数据库唯一约束保证同一计划绝不并发重叠；若到期时上一轮尚未结束则跳过本轮并顺延下次触发时间。
"""

from datetime import timedelta

from sqlalchemy import func
from sqlalchemy.exc import IntegrityError

from . import task_service
from .errors import AppError
from .models import Project, RegressionRun, RegressionSchedule, Task, User, db
from .security import role_of

MIN_INTERVAL = 10
MAX_INTERVAL = 30 * 24 * 3600
TRIGGERS = ("SCHEDULED", "MANUAL")
OPEN_STATUSES = ("QUEUED", "RUNNING")


def db_now():
    return db.session.scalar(db.select(func.utc_timestamp(6)))


def normalize_interval(value):
    try:
        seconds = int(value)
    except (TypeError, ValueError):
        raise AppError("VALIDATION_ERROR", "间隔必须是整数秒", 400)
    if not MIN_INTERVAL <= seconds <= MAX_INTERVAL:
        raise AppError(
            "VALIDATION_ERROR",
            f"间隔必须在 {MIN_INTERVAL} 秒到 {MAX_INTERVAL // 86400} 天之间",
            400,
        )
    return seconds


def open_run(schedule_id):
    return db.session.scalar(
        db.select(RegressionRun).where(RegressionRun.open_slot == schedule_id)
    )


def create(user_id, project_id, body, now=None):
    now = now or db_now()
    interval = normalize_interval(body["interval_seconds"])
    schedule = RegressionSchedule(
        project_id=project_id,
        name=str(body["name"])[:120],
        case_ids=list(body.get("case_ids") or []),
        viewports=list(body.get("viewports") or ["1440x900"]),
        repeat_count=int(body.get("repeat") or 1),
        interval_seconds=interval,
        enabled=bool(body.get("enabled", True)),
        next_run_at=now + timedelta(seconds=interval),
        created_by=user_id,
    )
    db.session.add(schedule)
    db.session.flush()
    return schedule


def _can_run(project_id, user_id):
    user = db.session.get(User, user_id)
    project = db.session.get(Project, project_id)
    return bool(user and user.enabled and user.role == "tester" and role_of(project, user) >= 2)


def update(schedule_id, body, now=None, *, actor_id=None):
    schedule = db.session.get(RegressionSchedule, schedule_id)
    if schedule is None:
        raise AppError("NOT_FOUND", "计划不存在", 404)
    if actor_id is not None and not _can_run(schedule.project_id, schedule.created_by):
        schedule.created_by = actor_id
    now = now or db_now()
    if body.get("interval_seconds") is not None:
        schedule.interval_seconds = normalize_interval(body["interval_seconds"])
        # 改间隔以"现在"为基准重算，否则改成 5 分钟要等旧间隔走完才生效
        schedule.next_run_at = now + timedelta(seconds=schedule.interval_seconds)
    if body.get("name") is not None:
        schedule.name = str(body["name"])[:120]
    if body.get("case_ids") is not None:
        schedule.case_ids = list(body["case_ids"])
    if body.get("viewports") is not None:
        schedule.viewports = list(body["viewports"])
    if body.get("repeat") is not None:
        schedule.repeat_count = int(body["repeat"])
    if body.get("enabled") is not None:
        schedule.enabled = bool(body["enabled"])
        if schedule.enabled and schedule.next_run_at < now:
            schedule.next_run_at = now + timedelta(seconds=schedule.interval_seconds)
    db.session.flush()
    return schedule


# 一次触发要记录计划与具体任务的对应关系，便于从历史中追溯来源。
def fire(schedule_id, trigger="SCHEDULED", now=None, *, actor_id=None):
    """排一次任务。已被占用时返回 None（不抛错：调度本该宽容）。"""
    schedule = db.session.get(RegressionSchedule, schedule_id)
    if schedule is None:
        return None
    user_id = schedule.created_by if actor_id is None else actor_id
    if not _can_run(schedule.project_id, user_id):
        if trigger == "SCHEDULED":
            schedule.enabled = False
            db.session.flush()
            return None
        raise AppError("REGRESSION_OWNER_UNAVAILABLE", "当前操作者没有项目执行权限", 403)
    now = now or db_now()
    if open_run(schedule.id) is not None:
        schedule.skipped_count += 1
        schedule.next_run_at = now + timedelta(seconds=schedule.interval_seconds)
        db.session.flush()
        return None
    if not schedule.case_ids:
        schedule.next_run_at = now + timedelta(seconds=schedule.interval_seconds)
        db.session.flush()
        return None

    body = {
        "project_id": schedule.project_id,
        "case_ids": list(schedule.case_ids),
        "viewports": list(schedule.viewports) or ["1440x900"],
        "repeat": schedule.repeat_count or 1,
    }
    key = f"sched-{schedule.id}-{int(now.timestamp())}"
    task = task_service.create_task(user_id, body, key, commit=False)
    run = RegressionRun(
        schedule_id=schedule.id,
        task_id=task.id,
        status="QUEUED",
        fired_at=now,
        open_slot=schedule.id,
        trigger=trigger,
    )
    db.session.add(run)
    schedule.last_task_id = task.id
    schedule.last_fired_at = now
    schedule.next_run_at = now + timedelta(seconds=schedule.interval_seconds)
    try:
        db.session.flush()
    except IntegrityError:
        # 另一个调度器抢到了槽位：本次放弃，什么都不留
        db.session.rollback()
        return None
    task_service.submit_task(task.id)
    return run


TERMINAL = ("COMPLETED", "FAILED", "INTERRUPTED", "CANCELLED")


def recover_stale(now=None):
    """回收残留槽位：任务已经终态、槽位却没释放（Worker 崩在收尾和释放之间）。

    不做这一步，一次异常退出就让计划永久卡死——而且看起来"很正常"：
    计划在、开关是开的，就是再也不跑。
    """
    now = now or db_now()
    rows = db.session.scalars(
        db.select(RegressionRun).where(RegressionRun.open_slot.isnot(None))
    ).all()
    closed = 0
    for run in rows:
        task = db.session.get(Task, run.task_id) if run.task_id else None
        if task is not None and task.status not in TERMINAL:
            continue
        run.open_slot = None
        run.status = (
            {"COMPLETED": "DONE", "CANCELLED": "CANCELLED"}.get(task.status, "FAILED")
            if task is not None
            else "FAILED"
        )
        run.finished_at = now
        closed += 1
    if closed:
        db.session.flush()
    return closed


# 由后台周期性调用，筛选到期计划，浏览器页面不需要一直打开。
def tick(now=None):
    """Worker 空闲时调用：把到期的计划各自排一次。返回本次排出的 run 列表。"""
    now = now or db_now()
    recover_stale(now)
    due = db.session.scalars(
        db.select(RegressionSchedule)
        .where(RegressionSchedule.enabled.is_(True), RegressionSchedule.next_run_at <= now)
        .order_by(RegressionSchedule.next_run_at)
        .limit(5)
    ).all()
    fired = []
    for schedule in due:
        run = fire(schedule.id, "SCHEDULED", now)
        if run is not None:
            fired.append(run)
    db.session.commit()
    return fired


# 任务结束时同步本次计划运行的最终状态，后续周期仍有独立记录。
def close_run(task_id, status):
    """任务收尾时关掉对应的槽位。状态映射保持直白：完成/失败/取消。"""
    run = db.session.scalar(
        db.select(RegressionRun).where(
            RegressionRun.task_id == task_id, RegressionRun.open_slot.isnot(None)
        )
    )
    if run is None:
        return None
    run.open_slot = None
    run.status = {"COMPLETED": "DONE", "FAILED": "FAILED", "CANCELLED": "CANCELLED"}.get(
        status, "FAILED"
    )
    run.finished_at = db_now()
    db.session.flush()
    return run


def run_now(schedule_id, now=None, *, actor_id=None):
    """立即以当前操作者身份执行一次。"""
    schedule = db.session.get(RegressionSchedule, schedule_id)
    if schedule is None:
        raise AppError("NOT_FOUND", "计划不存在", 404)
    now = now or db_now()
    if open_run(schedule.id) is not None:
        raise AppError("REGRESSION_BUSY", "上一轮回归还没跑完，等它结束再触发", 409)
    run = fire(schedule.id, "MANUAL", now, actor_id=actor_id)
    if run is None:
        raise AppError("REGRESSION_EMPTY", "计划里没有用例", 409)
    db.session.commit()
    return run


def _iso(value):
    return value.isoformat() + "Z" if value is not None else None


def describe(schedule):
    run = open_run(schedule.id)
    last = db.session.get(Task, schedule.last_task_id) if schedule.last_task_id else None
    return {
        "id": schedule.id,
        "created_at": _iso(schedule.created_at),
        "project_id": schedule.project_id,
        "name": schedule.name,
        "case_ids": schedule.case_ids or [],
        "viewports": schedule.viewports or [],
        "repeat": schedule.repeat_count,
        "interval_seconds": schedule.interval_seconds,
        "enabled": schedule.enabled,
        "next_run_at": _iso(schedule.next_run_at),
        "last_task_id": schedule.last_task_id,
        "last_fired_at": _iso(schedule.last_fired_at),
        "last_status": last.status if last else None,
        "skipped_count": schedule.skipped_count,
        "running": {
            "task_id": run.task_id,
            "fired_at": _iso(run.fired_at),
            "trigger": run.trigger,
        }
        if run
        else None,
    }
