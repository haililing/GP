# reports.py　跨任务分析。
# 把多次执行放在一起，帮助定位偶发失败和反复出现的错误类型。

# -*- coding: utf-8 -*-
"""P2 报表：flaky 统计与失败归因。只读查询，不做任何结果改写。"""
from datetime import datetime, timedelta, timezone

from sqlalchemy import func

from .models import CaseResult, StepResult, Task, TaskCase, db

FLAKY_STATUSES = ("PASS", "FAIL", "INTERRUPTED", "SKIPPED")


def _since(days):
    return datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(days=days)


# 同一用例在不同运行中既通过又失败时，单看最后一次结果会遗漏波动。
def flaky_report(project_id, days=30):
    rows = db.session.execute(
        db.select(CaseResult, TaskCase)
        .join(TaskCase, TaskCase.id == CaseResult.task_case_id)
        .join(Task, Task.id == TaskCase.task_id)
        .where(Task.project_id == project_id, Task.submitted_at >= _since(days))
        .order_by(TaskCase.case_id, TaskCase.dataset_row_no, CaseResult.repeat_no, CaseResult.id)
    ).all()

    grouped = {}
    for cr, tc in rows:
        key = (tc.case_id, tc.dataset_row_no)
        item = grouped.setdefault(key, {
            "case_id": tc.case_id,
            "case": cr.case_name.split(" · 第 ")[0],
            "dataset_row_no": tc.dataset_row_no,
            "rounds": [],
            "statuses": {},
        })
        item["rounds"].append({"task_id": cr.task_id, "repeat_no": cr.repeat_no, "status": cr.status})
        item["statuses"][cr.status] = item["statuses"].get(cr.status, 0) + 1

    cases = list(grouped.values())
    for item in cases:
        item["runs"] = len(item["rounds"])
        item["flaky"] = item["statuses"].get("PASS", 0) > 0 and (
            item["statuses"].get("FAIL", 0) + item["statuses"].get("INTERRUPTED", 0)
        ) > 0
    flaky = [item for item in cases if item["flaky"]]
    return {
        "project_id": project_id,
        "window_days": days,
        "cases": cases,
        "flaky": flaky,
        "summary": {
            "cases": len(cases),
            "flaky": len(flaky),
            "runs": sum(item["runs"] for item in cases),
        },
    }


# 将多条失败记录按原因归类，便于优先处理影响面较大的问题。
def attribution_report(project_id, days=30):
    base = (
        db.select(CaseResult)
        .join(TaskCase, TaskCase.id == CaseResult.task_case_id)
        .join(Task, Task.id == TaskCase.task_id)
        .where(Task.project_id == project_id, Task.submitted_at >= _since(days))
    )
    by_category = db.session.execute(
        db.select(CaseResult.failure_category, func.count())
        .join(TaskCase, TaskCase.id == CaseResult.task_case_id)
        .join(Task, Task.id == TaskCase.task_id)
        .where(
            Task.project_id == project_id,
            Task.submitted_at >= _since(days),
            CaseResult.status == "FAIL",
        )
        .group_by(CaseResult.failure_category)
        .order_by(func.count().desc())
    ).all()

    by_keyword = db.session.execute(
        db.select(StepResult.keyword_code, StepResult.error_code, func.count())
        .join(CaseResult, CaseResult.id == StepResult.case_result_id)
        .join(TaskCase, TaskCase.id == CaseResult.task_case_id)
        .join(Task, Task.id == TaskCase.task_id)
        .where(
            Task.project_id == project_id,
            Task.submitted_at >= _since(days),
            StepResult.status != "PASS",
            StepResult.status != "SKIPPED",
        )
        .group_by(StepResult.keyword_code, StepResult.error_code)
        .order_by(func.count().desc())
    ).all()

    by_case = db.session.execute(
        db.select(CaseResult.case_name, func.count())
        .join(TaskCase, TaskCase.id == CaseResult.task_case_id)
        .join(Task, Task.id == TaskCase.task_id)
        .where(
            Task.project_id == project_id,
            Task.submitted_at >= _since(days),
            CaseResult.status == "FAIL",
        )
        .group_by(CaseResult.case_name)
        .order_by(func.count().desc())
        .limit(20)
    ).all()

    total = db.session.scalar(
        base.with_only_columns(func.count()).order_by(None)
    )
    failed = db.session.scalar(
        base.with_only_columns(func.count(CaseResult.id))
        .where(CaseResult.status == "FAIL")
        .order_by(None)
    )
    return {
        "project_id": project_id,
        "window_days": days,
        "total_results": int(total or 0),
        "failed_results": int(failed or 0),
        "by_failure_category": [{"category": c, "count": n} for c, n in by_category],
        "by_keyword": [{"keyword": k, "error_code": e, "count": n} for k, e, n in by_keyword],
        "by_case": [{"case": name, "count": n} for name, n in by_case],
    }
