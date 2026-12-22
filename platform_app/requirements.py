"""业务需求覆盖矩阵聚合计算模块（requirements.py）。

职责概述：
基于需求台账（Requirement）、需求-用例关联（CaseRequirement）及各启用用例最近一次已完成执行记录（latest_results 窗口查询），
实时分离计算三项覆盖指标：需求覆盖（是否关联启用用例）、执行覆盖（关联用例是否执行过）与通过覆盖（关联用例最近一次是否全部 PASS）。
"""

from sqlalchemy import func

from .models import CaseRequirement, CaseResult, Requirement, Task, TaskCase, TestCase, db

RESULT_STATUSES = ("PASS", "FAIL", "SKIPPED", "INTERRUPTED")


# 同一用例可能运行多次，矩阵只取符合条件的最近结果，历史记录仍然保留。
def latest_results(project_id, *, case_ids=None, task_kind=None):
    """每个用例最近一次完成结果：一条窗口函数查询，不按用例循环。"""
    ranked = (
        db.select(
            TaskCase.case_id.label("case_id"),
            CaseResult.status.label("status"),
            CaseResult.finished_at.label("finished_at"),
            Task.id.label("task_id"),
            func.row_number()
            .over(
                partition_by=TaskCase.case_id,
                order_by=(CaseResult.finished_at.desc(), CaseResult.id.desc()),
            )
            .label("rn"),
        )
        .join(CaseResult, CaseResult.task_case_id == TaskCase.id)
        .join(Task, Task.id == TaskCase.task_id)
        .where(
            Task.project_id == project_id,
            TaskCase.case_id.isnot(None),
            CaseResult.status.in_(RESULT_STATUSES),
            CaseResult.finished_at.isnot(None),
        )
    )
    if case_ids is not None:
        ranked = ranked.where(TaskCase.case_id.in_(case_ids))
    if task_kind is not None:
        ranked = ranked.where(Task.kind == task_kind)
    ranked = ranked.subquery()
    rows = db.session.execute(
        db.select(
            ranked.c.case_id, ranked.c.status, ranked.c.finished_at, ranked.c.task_id
        ).where(ranked.c.rn == 1)
    ).all()
    return {
        case_id: {
            "last_status": status,
            "last_finished_at": (
                finished.replace(tzinfo=None).isoformat() + "Z" if finished else None
            ),
            "last_task_id": task_id,
        }
        for case_id, status, finished, task_id in rows
    }


def cases_of_requirements(project_id):
    rows = db.session.execute(
        db.select(
            CaseRequirement.requirement_id, TestCase.id, TestCase.name, TestCase.enabled
        )
        .join(TestCase, TestCase.id == CaseRequirement.case_id)
        .where(TestCase.project_id == project_id)
        .order_by(TestCase.id)
    ).all()
    result = {}
    for requirement_id, case_id, name, enabled in rows:
        result.setdefault(requirement_id, []).append(
            {"id": case_id, "name": name, "enabled": enabled}
        )
    return result


# 区分没有关联、未执行和执行失败，避免将没有证据的需求算作通过。
def status_of(cases):
    active = [case for case in cases if case["enabled"]]
    if not active:
        return "UNTESTED"
    statuses = [case.get("last_status") for case in active]
    if any(status in {"FAIL", "INTERRUPTED"} for status in statuses):
        return "FAIL"
    if any(status in {None, "SKIPPED"} for status in statuses):
        return "NOT_RUN"
    return "PASS" if all(status == "PASS" for status in statuses) else "FAIL"


# 把每条需求的用例和执行结果拼到一起，最后汇总页面顶部的三个覆盖指标。
def matrix(project_id):
    requirements = db.session.scalars(
        db.select(Requirement)
        .where(Requirement.project_id == project_id, Requirement.enabled)
        .order_by(Requirement.domain, Requirement.code)
    ).all()
    links = cases_of_requirements(project_id)
    latest = latest_results(project_id)
    items = []
    for requirement in requirements:
        cases = [dict(case) for case in links.get(requirement.id, [])]
        for case in cases:
            case.update(latest.get(case["id"], {}))
        items.append(
            {
                "id": requirement.id,
                "code": requirement.code,
                "domain": requirement.domain,
                "title": requirement.title,
                "priority": requirement.priority,
                "role": requirement.role,
                "status": status_of(cases),
                "cases": cases,
            }
        )
    domains = {}
    for item in items:
        bucket = domains.setdefault(
            item["domain"] or "未分组",
            {
                "domain": item["domain"] or "未分组",
                "total": 0,
                "passed": 0,
                "failed": 0,
                "not_run": 0,
                "untested": 0,
            },
        )
        bucket["total"] += 1
        bucket[
            "passed"
            if item["status"] == "PASS"
            else "failed"
            if item["status"] == "FAIL"
            else "not_run"
            if item["status"] == "NOT_RUN"
            else "untested"
        ] += 1
    summary = {
        "total": len(items),
        "passed": sum(1 for item in items if item["status"] == "PASS"),
        "failed": sum(1 for item in items if item["status"] == "FAIL"),
        "not_run": sum(1 for item in items if item["status"] == "NOT_RUN"),
        "untested": sum(1 for item in items if item["status"] == "UNTESTED"),
    }
    summary["requirement_coverage"] = {
        "covered": sum(1 for item in items if any(case["enabled"] for case in item["cases"])),
        "total": len(items),
    }
    summary["execution_coverage"] = {
        "covered": sum(
            1
            for item in items
            if any(case["enabled"] and case.get("last_status") for case in item["cases"])
        ),
        "total": len(items),
    }
    summary["pass_coverage"] = {"covered": summary["passed"], "total": len(items)}
    return {"summary": summary, "domains": list(domains.values()), "items": items}
