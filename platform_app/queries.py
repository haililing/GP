# queries.py　列表接口的查询参数处理。
# 把浏览器传来的字符串解析为筛选条件和时间范围。

"""Validated filters shared by project history and administrator monitoring."""

from datetime import datetime, timezone

from flask import request
from sqlalchemy import func, or_

from .models import CaseResult, Task, TaskCase, db
from .validation import fail


def positive_arg(name):
    raw = request.args.get(name)
    if raw is None:
        return None
    try:
        value = int(raw)
    except ValueError:
        fail(f"{name} 必须为正整数")
    if value <= 0:
        fail(f"{name} 必须为正整数")
    return value


def enum_arg(name, allowed):
    value = request.args.get(name)
    if value is not None and value not in allowed:
        fail(f"{name} 不在允许范围")
    return value


# 先统一解析起止时间，再交给数据库查询，避免各页面使用不同的边界规则。
def time_range(query, column):
    bounds = []
    for name in ["created_from", "created_to"]:
        raw = request.args.get(name)
        value = None
        if raw is not None:
            try:
                value = datetime.fromisoformat(raw.replace("Z", "+00:00"))
                if value.utcoffset() is None:
                    raise ValueError()
                value = value.astimezone(timezone.utc).replace(tzinfo=None)
            except (ValueError, OverflowError):
                fail(f"{name} 必须是含时区的 ISO8601 时间")
        bounds.append(value)
    start, end = bounds
    if start and end and start > end:
        fail("时间起点不得晚于终点")
    if start:
        query = query.where(column >= start)
    if end:
        query = query.where(column <= end)
    return query


# 任务列表和监控页共享筛选条件。用户有权查看哪些项目仍由接口层决定。
def task_filters(query):
    tid, cid = positive_arg("task_id"), positive_arg("case_id")
    status = enum_arg(
        "status", {"CREATED", "QUEUED", "RUNNING", "COMPLETED", "FAILED", "INTERRUPTED", "CANCELLED"}
    )
    result = enum_arg("result_status", {"PENDING", "RUNNING", "PASS", "FAIL", "SKIPPED", "INTERRUPTED"})
    exceptional = enum_arg("exceptional", {"true", "false"})
    active = enum_arg("active", {"true", "false"})
    if tid:
        query = query.where(Task.id == tid)
    if status:
        query = query.where(Task.status == status)
    if active is not None:
        active_states = Task.status.in_(["QUEUED", "RUNNING"])
        query = query.where(active_states if active == "true" else ~active_states)
    if cid:
        query = query.where(
            or_(
                db.select(TaskCase.id).where(TaskCase.task_id == Task.id, TaskCase.case_id == cid).exists(),
                (Task.status == "CREATED") & (func.json_contains(Task.case_ids, func.json_array(cid)) == 1),
            )
        )
    if result:
        query = query.where(
            db.select(CaseResult.id)
            .where(CaseResult.task_id == Task.id, CaseResult.status == result)
            .exists()
        )
    if exceptional is not None:
        condition = or_(
            Task.status.in_(["FAILED", "INTERRUPTED", "CANCELLED"]),
            (Task.kind == "LOCATOR_CHECK") & (Task.probe_result["success"].as_boolean() == False),  # noqa: E712
            db.select(CaseResult.id)
            .where(CaseResult.task_id == Task.id, CaseResult.status.in_(["FAIL", "INTERRUPTED"]))
            .exists(),
        )
        query = query.where(condition if exceptional == "true" else ~condition)
    return time_range(query, Task.created_at)
