"""缺陷工单立项、状态流转与回归自动验证闭环模块（defects.py）。

职责概述：
支持从质量发现（Finding）按唯一指纹转化立项缺陷（同一指纹最多存在一条未关闭缺陷），维护缺陷处理状态机，并在后续已完成的回归任务中根据该指纹缺席（FIXED）自动将待验证缺陷推进为已验证（VERIFIED）。
"""

from sqlalchemy import func

from . import findings
from .errors import AppError
from .models import Defect, Finding, Task, db

STATUSES = ("NEW", "CONFIRMED", "FIXING", "FIXED", "VERIFIED", "CLOSED", "REJECTED")
OPEN_STATUSES = ("NEW", "CONFIRMED", "FIXING", "FIXED")

TRANSITIONS = {
    "NEW": {"CONFIRMED", "REJECTED"},
    "CONFIRMED": {"FIXING", "REJECTED"},
    "FIXING": {"FIXED", "REJECTED"},
    "FIXED": {"VERIFIED", "FIXING", "REJECTED"},
    "VERIFIED": {"CLOSED", "FIXING"},
    "CLOSED": set(),
    "REJECTED": set(),
}

TIMESTAMP_FIELD = {
    "CONFIRMED": "confirmed_at",
    "FIXED": "fixed_at",
    "VERIFIED": "verified_at",
    "CLOSED": "closed_at",
}


def db_now():
    return db.session.scalar(db.select(func.utc_timestamp(6)))


def next_code(project_id):
    """项目内递增的 DEF-0001。唯一约束兜底并发，冲突时调用方重试。"""
    codes = db.session.scalars(
        db.select(Defect.code).where(Defect.project_id == project_id)
    ).all()
    biggest = 0
    for code in codes:
        try:
            biggest = max(biggest, int(str(code).split("-")[-1]))
        except ValueError:
            continue
    return f"DEF-{biggest + 1:04d}"


# 同一问题可能反复出现。先按问题指纹查找未关闭记录，便于复用已有缺陷。
def open_for_fingerprint(project_id, fingerprint):
    return db.session.scalar(
        db.select(Defect).where(
            Defect.project_id == project_id,
            Defect.fingerprint == fingerprint,
            Defect.status.in_(OPEN_STATUSES),
        )
    )


def latest_status(finding):
    """同一指纹的最新一次结论。finding 是不可变的，所以"现在还成不成立"要看最新一行。"""
    latest = db.session.scalar(
        db.select(Finding)
        .where(Finding.project_id == finding.project_id, Finding.fingerprint == finding.fingerprint)
        .order_by(Finding.created_at.desc(), Finding.id.desc())
    )
    return latest.status if latest else finding.status


def create_from_finding(user_id, project_id, finding_id, title=None, description="", assignee_id=None):
    finding = db.session.get(Finding, finding_id)
    if finding is None or finding.project_id != project_id:
        raise AppError("NOT_FOUND", "发现不存在", 404)
    if latest_status(finding) == "FIXED":
        raise AppError("FINDING_RESOLVED", "该问题在后续运行里已不再出现，不能立项", 409)
    borrowed = open_for_fingerprint(project_id, finding.fingerprint)
    if borrowed:
        raise AppError(
            "DEFECT_EXISTS",
            f"同一问题已有未关闭的缺陷 {borrowed.code}",
            409,
        )
    defect = Defect(
        project_id=project_id,
        code=next_code(project_id),
        title=(title or finding.title)[:200],
        description=description or "",
        dimension=finding.dimension,
        severity=finding.severity,
        status="NEW",
        fingerprint=finding.fingerprint,
        source_finding_id=finding.id,
        case_id=finding.case_id,
        assignee_id=assignee_id,
        created_by=user_id,
    )
    db.session.add(defect)
    db.session.flush()
    finding.defect_id = defect.id
    db.session.flush()
    return defect


def transition(defect_id, status, description=None, assignee_id=None):
    defect = db.session.get(Defect, defect_id)
    if defect is None:
        raise AppError("NOT_FOUND", "缺陷不存在", 404)
    if status not in STATUSES:
        raise AppError("VALIDATION_ERROR", "状态不合法", 400)
    if status == defect.status:
        return defect
    allowed = TRANSITIONS.get(defect.status, set())
    if status not in allowed:
        raise AppError(
            "DEFECT_TRANSITION",
            f"缺陷不能从 {defect.status} 直接变成 {status}",
            409,
        )
    defect.status = status
    field = TIMESTAMP_FIELD.get(status)
    if field:
        setattr(defect, field, db_now())
    if description is not None:
        defect.description = description
    if assignee_id is not None:
        defect.assignee_id = assignee_id
    db.session.flush()
    return defect


def auto_verify(task_id):
    """把"已修复"的缺陷，用一次跑完的运行来验证。

    判据是**缺席**，不是"有 FIXED 行"：FIXED 只在问题消失的那一次产生一次
    （三态模型不会每轮重复汇报），所以拿它当判据永远等不到第二回。

    证据必须齐两条：
    1. 这次运行真的跑到过这个缺陷对应的用例（没跑到就没有证据）；
    2. 这次运行的发现里，没有同一指纹（还在，就说明没修好）。
    """
    task = db.session.get(Task, task_id)
    if task is None or task.status != "COMPLETED":
        return []
    ran = findings.ran_case_ids(task_id)
    # 注意：本次任务里同指纹的 FIXED 行表示"问题消失了"，不是"还在"。
    present = set(
        db.session.scalars(
            db.select(Finding.fingerprint).where(
                Finding.task_id == task_id, Finding.status != "FIXED"
            )
        ).all()
    )
    pending = db.session.scalars(
        db.select(Defect).where(Defect.project_id == task.project_id, Defect.status == "FIXED")
    ).all()
    verified = []
    for defect in pending:
        if not defect.case_id or defect.case_id not in ran:
            continue
        if defect.fingerprint in present:
            continue
        defect.status = "VERIFIED"
        defect.verified_at = db_now()
        defect.verified_task_id = task_id
        verified.append(defect)
    if verified:
        db.session.flush()
    return verified


def summary(project_id):
    rows = db.session.execute(
        db.select(Defect.status, func.count())
        .where(Defect.project_id == project_id)
        .group_by(Defect.status)
    ).all()
    counts = {status: 0 for status in STATUSES}
    for status, count in rows:
        counts[status] = count
    counts["open"] = sum(counts[status] for status in OPEN_STATUSES)
    return counts
