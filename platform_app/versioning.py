"""测试用例历史版本备份、最后修改人追溯与回滚模块（versioning.py）。

职责概述：
1. 写前备份（snapshot）：在修改用例属性或替换步骤落库前，将改动前的完整配置与步骤写入 CaseVersion 表（单用例最多保留 20 个历史版本，超出自动淘汰最旧记录）。
2. 最后改动追溯（last_edits）：批量聚合各用例最新一条版本记录的操作人与变更原因，供用例列表展示。
3. 安全回滚（restore）：回滚至指定历史版本前先将当前状态自动备份一版，保证回滚操作本身也可撤销。
"""

import copy
from datetime import timezone

from sqlalchemy import func

from .models import CaseVersion, TestCaseStep, db

MAX_VERSIONS = 20

CASE_FIELDS = (
    "name",
    "description",
    "requires",
    "mutates",
    "dataset_id",
    "fixture_code",
    "enabled",
    "snapshot_code",
)


def raw_steps(case_id):
    rows = db.session.scalars(
        db.select(TestCaseStep).where(TestCaseStep.case_id == case_id).order_by(TestCaseStep.step_no)
    ).all()
    # 字段与 contracts.StepInput 一一对应：回滚时直接把这份 payload 喂给 replace_steps
    return [
        {
            "step_no": row.step_no,
            "keyword_code": row.keyword_code,
            "params": copy.deepcopy(row.params or {}),
            "element_id": row.element_id,
            "precondition_state_id": row.precondition_state_id,
            "expected_state_id": row.expected_state_id,
            "timeout_ms": row.timeout_ms,
            "enabled": row.enabled,
        }
        for row in rows
    ]


# 测试用例 · 记录编辑前的版本
# 保存当时的步骤与版本信息，方便后来解释某次修改改变了什么。
def snapshot(case, reason="CASE_EDITED", actor_id=None):
    """把"改动之前"的样子存下来。调用点必须在真正写库之前。"""
    payload = {"case": {field: copy.deepcopy(getattr(case, field)) for field in CASE_FIELDS},
               "steps": raw_steps(case.id)}
    row = CaseVersion(
        project_id=case.project_id,
        case_id=case.id,
        reason=reason,
        created_by=actor_id,
        payload=payload,
    )
    db.session.add(row)
    db.session.flush()
    _trim(case.id)
    return row


def _trim(case_id, keep=MAX_VERSIONS):
    stale = db.session.scalars(
        db.select(CaseVersion.id)
        .where(CaseVersion.case_id == case_id)
        .order_by(CaseVersion.id.desc())
        .offset(keep)
    ).all()
    if stale:
        db.session.execute(db.delete(CaseVersion).where(CaseVersion.id.in_(stale)))


def last_edits(case_ids):
    """整页用例的"最后改动"一次查完。

    版本表存的是**改动前**的快照，所以最新一版记录下来的就是"谁、什么时候、因为什么动作"
    改的这一次。没有版本 = 建好后没被改过，返回空——不拿创建人冒充改动人，这个区别在
    "管理员只读、用例项目内共享"之后就是唯一的追溯手段，猜错等于没有。

    整页一次聚合 + 一次取行，不按行各查一次：67 条用例就是 67 次往返。
    """
    ids = sorted({int(x) for x in case_ids if x is not None})
    if not ids:
        return {}
    latest = db.session.execute(
        db.select(CaseVersion.case_id, func.max(CaseVersion.id))
        .where(CaseVersion.case_id.in_(ids))
        .group_by(CaseVersion.case_id)
    ).all()
    if not latest:
        return {}
    rows = db.session.scalars(
        db.select(CaseVersion).where(CaseVersion.id.in_([vid for _case_id, vid in latest]))
    ).all()
    result = {}
    for row in rows:
        at = row.created_at
        result[row.case_id] = {
            "by_id": row.created_by,
            "at": at.replace(tzinfo=timezone.utc).isoformat().replace("+00:00", "Z") if at else None,
            "reason": row.reason,
        }
    return result


def list_for(case_id):
    return db.session.scalars(
        db.select(CaseVersion).where(CaseVersion.case_id == case_id).order_by(CaseVersion.id.desc())
    ).all()


def summary(row):
    return {
        "id": row.id,
        "case_id": row.case_id,
        "reason": row.reason,
        "created_at": row.created_at.isoformat() + "Z",
        "created_by": row.created_by,
        "steps": len(row.payload.get("steps") or []),
        "name": (row.payload.get("case") or {}).get("name"),
    }


# 测试用例 · 恢复版本内容
# 恢复前备份当前版本。历史步骤也要按现有的元素与关键字约束重新校验，失败时由外层事务回滚。
# 恢复时需要重新检查当前资源是否仍然可用，历史版本中的元素可能已停用。
def restore(case, version, actor_id=None):
    """把快照写回去。

    写回之前先把"当前"再存一版：撤销本身也要能撤销，否则点错一次就没救了。
    """
    from .management import replace_steps

    snapshot(case, "RESTORE_BACKUP", actor_id)
    saved = version.payload.get("case") or {}
    for field in CASE_FIELDS:
        if field in saved:
            setattr(case, field, copy.deepcopy(saved[field]))
    db.session.flush()
    replace_steps(case, copy.deepcopy(version.payload.get("steps") or []))
    return case


def get(case_id, version_id):
    row = db.session.get(CaseVersion, version_id)
    if row is None or row.case_id != case_id:
        return None
    return row
