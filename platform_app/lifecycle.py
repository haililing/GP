"""资源清理。预检与删除共用引用检查；永久删除从不调用原来的停用接口。"""

import hashlib
import json

from sqlalchemy.exc import IntegrityError

from . import models as m
from .audit import record
from .errors import AppError
from .models import db

RESOURCES = {
    "project": m.Project,
    "environment": m.EnvironmentConfig,
    "case": m.TestCase,
    "page": m.Page,
    "element": m.Element,
    "state": m.PageState,
    "template": m.StepTemplate,
    "dataset": m.Dataset,
}
# 仅下列明细随父记录删除，其他外键（包括停用对象）一律阻止删除。
OWNED = {
    "element": (m.ElementLocator, "element_id", "备用定位"),
    "dataset": (m.DatasetRow, "dataset_id", "数据行"),
    "case": (m.TestCaseStep, "case_id", "用例步骤"),
}
LABELS = {
    "page": "页面",
    "element": "元素",
    "page_state": "页面状态",
    "test_case": "用例",
    "test_case_step": "用例步骤",
    "step_template": "步骤模板",
    "case_version": "用例版本",
    "case_requirement": "需求关联",
    "suite_case": "套件关联",
    "case_dependency": "用例依赖",
    "task_case": "任务用例",
    "task": "任务",
    "environment_config": "默认访问环境",
    "environment": "执行环境",
    "project_member": "项目成员",
    "project_profile": "项目配置",
    "dataset": "数据集",
    "secret_config": "凭据",
    "role_binding": "角色绑定",
    "suite": "套件",
    "regression_schedule": "定时任务",
    "defect": "缺陷",
    "finding": "问题记录",
    "requirement": "需求",
    "artifact": "执行证据",
    "term": "术语",
    "visual_diff": "视觉差异",
    "visual_baseline": "视觉基线",
    "perf_sample": "性能记录",
    "authz_endpoint": "权限接口",
}


def check_archive(project_id, kind, target_id):
    schedules = db.session.scalars(
        db.select(m.RegressionSchedule).where(
            m.RegressionSchedule.project_id == project_id, m.RegressionSchedule.enabled
        )
    )
    for schedule in schedules:
        if kind == "project" or target_id in schedule.case_ids:
            raise AppError("RESOURCE_REFERENCED", f"请先停用或调整定时任务「{schedule.name}」再归档", 409)


def get_target(project_id, kind, target_id, lock):
    model = RESOURCES.get(kind)
    if model:
        query = db.select(model).where(model.id == target_id)
        if model is not m.Project:
            query = query.where(model.project_id == project_id)
        elif project_id != target_id:
            raise AppError("NOT_FOUND", "资源不存在", 404)
        if lock:
            query = query.with_for_update().execution_options(populate_existing=True)
        row = db.session.scalar(query)
        if row:
            return row
    raise AppError("NOT_FOUND", "资源不存在", 404)


def embedded_reference(value, kind, row):
    """步骤、历史版本与冻结快照中既有编号，也有页面键和展开后的完整对象。"""
    if isinstance(value, list):
        return any(embedded_reference(child, kind, row) for child in value)
    if not isinstance(value, dict):
        return False
    if kind == "page":
        if value.get("page_id") == row.id or (
            row.page_key and (value.get("page_key") == row.page_key or value.get("page") == row.page_key)
        ):
            return True
        if value.get("id") == row.id and "path" in value and "page_key" in value:
            return True
    if kind == "element" and (
        value.get("element_id") == row.id or (value.get("id") == row.id and "locator_type" in value)
    ):
        return True
    if kind == "state" and (
        row.id in (value.get("precondition_state_id"), value.get("expected_state_id"))
        or (value.get("id") == row.id and "rule" in value)
    ):
        return True
    if kind == "dataset" and value.get("dataset_id") == row.id:
        return True
    return any(
        embedded_reference(child, kind, row) for child in value.values() if isinstance(child, (list, dict))
    )


def review(project_id, kind, row, *, delete=False, confirmation=None):
    blockers = []
    children = []
    owned = OWNED.get(kind)
    if owned:
        model, field, label = owned
        query = db.select(model).where(getattr(model, field) == row.id).order_by(model.id)
        children = list(db.session.scalars(query.with_for_update() if delete else query))

    def add(label, ids):
        ids = sorted(set(ids))
        if ids:
            blockers.append({"label": label, "count": len(ids), "ids": ids[:8]})

    # 只读取关联编号，不回传凭据、请求体、历史数据等内容。
    for table in db.metadata.tables.values():
        links = [fk.parent for fk in table.foreign_keys if fk.column is row.__table__.c.id]
        if links and not (owned and table is owned[0].__table__):
            ids = db.session.scalars(db.select(table.c.id).where(db.or_(*(c == row.id for c in links))))
            add(LABELS.get(table.name, table.name), ids)

    def scoped(model, column):
        return db.session.execute(db.select(model.id, column).where(model.project_id == project_id))

    if kind == "case":
        for model, title in [(m.Task, "任务清单"), (m.RegressionSchedule, "定时任务")]:
            add(title, [i for i, ids in scoped(model, model.case_ids) if row.id in (ids or [])])
    if kind == "environment":
        for model, title in [
            (m.TestCase, "项目用例"),
            (m.Task, "项目任务"),
            (m.RegressionSchedule, "定时任务"),
        ]:
            add(title, db.session.scalars(db.select(model.id).where(model.project_id == project_id)))
    if kind in {"page", "element", "state", "dataset"}:
        if kind == "element":
            add(
                "页面状态",
                [
                    i
                    for i, rule in scoped(m.PageState, m.PageState.rule)
                    if embedded_reference(rule, kind, row)
                ],
            )
        if kind == "page" and row.page_key:
            add(
                "打开页面的用例",
                db.session.scalars(
                    db.select(m.TestCaseStep.case_id)
                    .join(m.TestCase)
                    .where(
                        m.TestCase.project_id == project_id,
                        m.TestCaseStep.keyword_code == "OPEN_PAGE",
                        m.TestCaseStep.params["page"].as_string() == row.page_key,
                    )
                ),
            )
        if kind in {"page", "element"}:
            key = row.page_key if kind == "page" else row.element_key
            fields = ["page"] if kind == "page" else ["username", "password", "submit", "success"]
            if key:
                add(
                    "登录策略",
                    [
                        i
                        for i, s in scoped(m.ProjectProfile, m.ProjectProfile.login_strategy)
                        if any((s or {}).get(f) == key for f in fields)
                    ],
                )
        for model, column, title in [
            (m.StepTemplate, m.StepTemplate.steps, "步骤模板"),
            (m.CaseVersion, m.CaseVersion.payload, "用例版本"),
        ]:
            add(title, [i for i, v in scoped(model, column) if embedded_reference(v, kind, row)])
        # 按任务逐条检查，避免一次把所有运行的完整快照装入内存。
        snapshots = (
            db.select(m.Task.id, m.Task.snapshot)
            .where(m.Task.project_id == project_id, m.Task.snapshot.is_not(None))
            .execution_options(yield_per=4)
        )
        add("任务快照", [i for i, v in db.session.execute(snapshots) if embedded_reference(v, kind, row)])

    def fields(item):
        return {col.name: getattr(item, col.name) for col in item.__table__.columns}

    fingerprint = hashlib.sha256(
        json.dumps([kind, fields(row), *[fields(c) for c in children]], sort_keys=True, default=str).encode()
    ).hexdigest()
    if not delete:
        return {
            "blockers": blockers,
            "confirmation": fingerprint,
            "name": getattr(row, "name", "默认访问环境"),
            "included": f"{len(children)} 条{owned[2]}" if children else "",
        }
    if blockers:
        raise AppError(
            "RESOURCE_REFERENCED", "仍有关联，无法删除。请重新查看引用。", 409, {"blockers": blockers}
        )
    if confirmation != fingerprint:
        raise AppError("RESOURCE_CHANGED", "资源已变化，请重新检查并确认删除", 409)
    try:
        for child in children:
            db.session.delete(child)
        db.session.flush()
        record(
            "RESOURCE_PURGED",
            "永久删除无引用资源",
            details={
                "project_id": project_id,
                "kind": kind,
                "resource_id": row.id,
                "children": len(children),
            },
        )
        db.session.delete(row)
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        raise AppError("RESOURCE_REFERENCED", "资源出现新关联，未删除，请刷新后重试", 409) from None
    return {"deleted": True}
