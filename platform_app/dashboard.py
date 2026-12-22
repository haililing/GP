"""项目高级质量看板多维统计聚合模块（dashboard.py）。

职责概述：
按指定时间窗口汇总项目已完成任务的执行通过率、质量门禁分布、六维质量发现的新增与修复日趋势、各维度无新增问题洁净率得分、页面与元素资产覆盖度及需求覆盖摘要。
"""

from datetime import timedelta

from sqlalchemy import func

from . import requirements
from .findings import DIMENSIONS
from .models import (
    CaseResult,
    Defect,
    Element,
    Finding,
    Page,
    RegressionRun,
    RegressionSchedule,
    Task,
    TestCase,
    TestCaseStep,
    db,
)

TERMINAL = ("COMPLETED", "FAILED", "INTERRUPTED", "CANCELLED")
DEFECT_STATUSES = ("NEW", "CONFIRMED", "FIXING", "FIXED", "VERIFIED", "CLOSED", "REJECTED")
OPEN_DEFECT_STATUSES = ("NEW", "CONFIRMED", "FIXING", "FIXED")


def _date(column):
    return func.date(column)


def project_dashboard(project_id, days=30):
    now = db.session.scalar(db.select(func.utc_timestamp(6)))
    since = now - timedelta(days=days)

    tasks = db.session.scalars(
        db.select(Task).where(
            Task.project_id == project_id,
            Task.created_at >= since,
            Task.status.in_(TERMINAL),
        )
    ).all()
    task_ids = [row.id for row in tasks]

    cases = (
        db.session.execute(
            db.select(CaseResult.status, func.count())
            .where(CaseResult.task_id.in_(task_ids))
            .group_by(CaseResult.status)
        ).all()
        if task_ids
        else []
    )
    case_counts = {status: count for status, count in cases}
    total_cases = sum(case_counts.values())
    pass_rate = round(case_counts.get("PASS", 0) / total_cases, 4) if total_cases else None

    gate = {"PASS": 0, "WARN": 0, "FAIL": 0, "NONE": 0}
    for row in tasks:
        gate[row.quality_status or "NONE"] = gate.get(row.quality_status or "NONE", 0) + 1

    by_dimension = {name: {"NEW": 0, "EXISTING": 0, "FIXED": 0} for name in DIMENSIONS}
    for dimension, status, count in db.session.execute(
        db.select(Finding.dimension, Finding.status, func.count())
        .where(Finding.project_id == project_id, Finding.created_at >= since)
        .group_by(Finding.dimension, Finding.status)
    ).all():
        bucket = by_dimension.setdefault(dimension, {"NEW": 0, "EXISTING": 0, "FIXED": 0})
        bucket[status] = bucket.get(status, 0) + count

    trend = {}
    for day, status, count in db.session.execute(
        db.select(_date(Finding.created_at), Finding.status, func.count())
        .where(Finding.project_id == project_id, Finding.created_at >= since)
        .group_by(_date(Finding.created_at), Finding.status)
    ).all():
        key = day.isoformat() if hasattr(day, "isoformat") else str(day)
        bucket = trend.setdefault(key, {"date": key, "new": 0, "existing": 0, "fixed": 0})
        bucket[status.lower()] = bucket.get(status.lower(), 0) + count

    runs_by_day = {}
    for row in tasks:
        key = row.created_at.date().isoformat()
        runs_by_day[key] = runs_by_day.get(key, 0) + 1
    for key, count in runs_by_day.items():
        trend.setdefault(key, {"date": key, "new": 0, "existing": 0, "fixed": 0})["runs"] = count
    for bucket in trend.values():
        bucket.setdefault("runs", 0)

    scores = _dimension_scores(project_id, since, len(tasks))
    # 功能维度不产出 finding（那是 CaseResult 的职责），所以它的得分就是通过率。
    scores["FUNCTIONAL"] = round(pass_rate * 100, 1) if pass_rate is not None else None

    return {
        "window_days": days,
        "generated_at": now.isoformat() + "Z",
        "runs": {
            "total": len(tasks),
            "gate": gate,
            "cases": {"total": total_cases, "by_status": case_counts, "pass_rate": pass_rate},
        },
        "findings": {
            "by_dimension": by_dimension,
            "new": sum(bucket.get("NEW", 0) for bucket in by_dimension.values()),
            "fixed": sum(bucket.get("FIXED", 0) for bucket in by_dimension.values()),
        },
        "scores": scores,
        "trend": [trend[key] for key in sorted(trend)],
        "coverage": _coverage(project_id),
        "defects": _defects(project_id, since),
        "stability": _stability(project_id, since, now),
    }


def _defects(project_id, since):
    """缺陷现状 + 每天新建/验证的节奏 + 中位闭环时长。"""
    rows = db.session.scalars(
        db.select(Defect).where(Defect.project_id == project_id)
    ).all()

    by_status = {status: 0 for status in DEFECT_STATUSES}
    for row in rows:
        by_status[row.status] = by_status.get(row.status, 0) + 1
    open_count = sum(by_status.get(status, 0) for status in OPEN_DEFECT_STATUSES)

    trend = {}
    for row in rows:
        created_at = row.created_at
        if created_at and created_at >= since:
            key = created_at.date().isoformat()
            trend.setdefault(key, {"date": key, "created": 0, "verified": 0})["created"] += 1
        if row.verified_at and row.verified_at >= since:
            key = row.verified_at.date().isoformat()
            trend.setdefault(key, {"date": key, "created": 0, "verified": 0})["verified"] += 1

    # 闭环时长：从立项到"已验证"。只统计真的走完这一步的工单。
    spans = [
        (row.verified_at - row.created_at).total_seconds()
        for row in rows
        if row.verified_at and row.created_at
    ]
    spans.sort()
    median_hours = round(spans[len(spans) // 2] / 3600, 2) if spans else None

    return {
        "by_status": by_status,
        "open": open_count,
        "total": len(rows),
        "created": sum(bucket["created"] for bucket in trend.values()),
        "verified": sum(bucket["verified"] for bucket in trend.values()),
        "median_verify_hours": median_hours,
        "trend": [trend[key] for key in sorted(trend)],
    }


# 稳定性需要比较多次执行，不能只看最后一条通过记录。
def _stability(project_id, since, now):
    """定时回归的稳定性：轮次、通过率、连续通过、重叠次数、单轮耗时。

    `overlaps` 是这套调度方案的**验收指标**，正常应恒为 0：
    任一轮的开始时间早于上一轮的结束时间就算一次重叠。
    """
    runs = db.session.scalars(
        db.select(RegressionRun)
        .join(RegressionSchedule, RegressionSchedule.id == RegressionRun.schedule_id)
        .where(RegressionSchedule.project_id == project_id, RegressionRun.fired_at >= since)
        .order_by(RegressionRun.schedule_id, RegressionRun.fired_at, RegressionRun.id)
    ).all()

    task_ids = [run.task_id for run in runs if run.task_id]
    tasks = (
        {
            row.id: row
            for row in db.session.scalars(db.select(Task).where(Task.id.in_(task_ids))).all()
        }
        if task_ids
        else {}
    )

    status_counts = {"DONE": 0, "FAILED": 0, "CANCELLED": 0, "OPEN": 0}
    durations = []
    trend = {}
    overlaps = 0
    previous = {}
    for run in runs:
        if run.open_slot is not None:
            status_counts["OPEN"] += 1
        else:
            status_counts[run.status] = status_counts.get(run.status, 0) + 1
        if run.finished_at and run.fired_at:
            durations.append((run.finished_at - run.fired_at).total_seconds() * 1000)

        key = run.fired_at.date().isoformat()
        bucket = trend.setdefault(key, {"date": key, "done": 0, "failed": 0})
        bucket["done" if run.status == "DONE" else "failed"] += 1

        last = previous.get(run.schedule_id)
        if last is not None:
            last_end = last.finished_at
            if last_end is None or run.fired_at < last_end:
                overlaps += 1
        previous[run.schedule_id] = run

    ordered = sorted(
        (run for run in runs if run.task_id and run.task_id in tasks),
        key=lambda run: (run.fired_at, run.id),
    )
    streak = 0
    best = 0
    for run in ordered:
        if tasks[run.task_id].quality_status == "PASS":
            streak += 1
            best = max(best, streak)
        elif tasks[run.task_id].quality_status in {"FAIL", "WARN"}:
            streak = 0
    passes = sum(1 for run in ordered if tasks[run.task_id].quality_status == "PASS")
    judged = sum(
        1 for run in ordered if tasks[run.task_id].quality_status in {"PASS", "WARN", "FAIL"}
    )

    return {
        "runs": len(runs),
        "by_status": status_counts,
        "pass_rate": round(passes / judged, 4) if judged else None,
        "current_streak": streak,
        "best_streak": best,
        "avg_duration_ms": int(sum(durations) / len(durations)) if durations else None,
        "overlaps": overlaps,
        "last_fired_at": (ordered[-1].fired_at.isoformat() + "Z") if ordered else None,
        "trend": [trend[key] for key in sorted(trend)],
    }


def _dimension_scores(project_id, since, total_runs):
    """每个维度的"干净运行率"。没有运行的维度返回 None，而不是 100。"""
    if not total_runs:
        return {name: None for name in DIMENSIONS}
    dirty = {
        dimension: count
        for dimension, count in db.session.execute(
            db.select(Finding.dimension, func.count(func.distinct(Finding.task_id)))
            .where(
                Finding.project_id == project_id,
                Finding.created_at >= since,
                Finding.status == "NEW",
            )
            .group_by(Finding.dimension)
        ).all()
    }
    return {
        name: round(100 * (1 - dirty.get(name, 0) / total_runs), 1) for name in DIMENSIONS
    }


# 将覆盖统计独立汇总，避免把用例通过率误当成需求覆盖率。
def _coverage(project_id):
    total_pages = db.session.scalar(
        db.select(func.count()).select_from(Page).where(Page.project_id == project_id, Page.enabled)
    )
    covered_pages = db.session.scalar(
        db.select(
            func.count(
                func.distinct(func.json_unquote(func.json_extract(TestCaseStep.params, "$.page")))
            )
        )
        .select_from(TestCaseStep)
        .join(TestCase, TestCase.id == TestCaseStep.case_id)
        .where(
            TestCase.project_id == project_id,
            TestCase.enabled,
            TestCaseStep.keyword_code == "OPEN_PAGE",
            TestCaseStep.enabled,
        )
    )
    total_elements = db.session.scalar(
        db.select(func.count())
        .select_from(Element)
        .where(Element.project_id == project_id, Element.enabled)
    )
    covered_elements = db.session.scalar(
        db.select(func.count(func.distinct(TestCaseStep.element_id)))
        .select_from(TestCaseStep)
        .join(TestCase, TestCase.id == TestCaseStep.case_id)
        .where(
            TestCase.project_id == project_id,
            TestCase.enabled,
            TestCaseStep.enabled,
            TestCaseStep.element_id.isnot(None),
        )
    )
    # 需求覆盖跟"资产完整度"不是一个量级的问题：前者回答"业务验没验"，
    # 后者回答"页面元素配没配全"。放在同一个 coverage 里，但名字分开。
    matrix = requirements.matrix(project_id)
    coverage = matrix["summary"]["requirement_coverage"]
    return {
        "pages": {"covered": covered_pages or 0, "total": total_pages or 0},
        "elements": {"covered": covered_elements or 0, "total": total_elements or 0},
        "requirements": {"covered": coverage["covered"], "total": coverage["total"]},
        "requirement_summary": matrix["summary"],
    }
