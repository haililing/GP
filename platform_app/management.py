"""P1 transactions; authorization remains enforced by the HTTP boundary."""

import copy

from argon2 import PasswordHasher
from flask import g

from .audit import record
from .contracts import StepInput
from .errors import AppError
from .models import AuthSession, Role, TestCase, TestCaseStep, User, db
from .validation import fail, validate_steps


def edit_user(row_id, data, reset=False):
    # Serializes concurrent attempts to remove the last active administrator.
    db.session.scalar(db.select(Role).where(Role.code == "admin").with_for_update())
    user = db.session.scalar(
        db.select(User).where(User.id == row_id).with_for_update().execution_options(populate_existing=True)
    )
    if not user:
        raise AppError("NOT_FOUND", "用户不存在", 404)
    revoke = reset
    if reset:
        user.password_hash = PasswordHasher().hash(data["password"])
    else:
        loses_admin = (
            user.role == "admin" and user.enabled and (data["role"] != "admin" or not data["enabled"])
        )
        if loses_admin:
            if user.id == g.user.id:
                raise AppError("ADMIN_PROTECTED", "不能停用自己或撤销自己的管理员角色", 409)
            others = db.session.scalar(
                db.select(User.id)
                .where(
                    User.id != user.id,
                    User.role == "admin",
                    User.enabled,
                )
                .limit(1)
            )
            if not others:
                raise AppError("LAST_ADMIN", "至少保留一个启用管理员", 409)
        revoke = any(getattr(user, key) != value for key, value in data.items())
        for key, value in data.items():
            setattr(user, key, value)
    if revoke:
        db.session.execute(db.update(AuthSession).where(AuthSession.user_id == user.id).values(revoked=True))
    record(
        "USER_PASSWORD_RESET" if reset else "USER_UPDATED",
        "管理员维护平台用户；敏感值不记录",
        details={"user_id": user.id, "role": user.role, "enabled": user.enabled, "sessions_revoked": revoke},
    )
    db.session.commit()
    return user


def raw_steps(case_id):
    rows = db.session.scalars(
        db.select(TestCaseStep).where(TestCaseStep.case_id == case_id).order_by(TestCaseStep.step_no)
    ).all()
    return [{key: copy.deepcopy(getattr(row, key)) for key in StepInput.model_fields} for row in rows]


def lock_case(case_id):
    return db.session.scalar(
        db.select(TestCase)
        .where(TestCase.id == case_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )


def replace_steps(case, items):
    validate_steps(items, case.project_id)
    db.session.execute(db.delete(TestCaseStep).where(TestCaseStep.case_id == case.id))
    for item in items:
        db.session.add(TestCaseStep(case_id=case.id, **copy.deepcopy(item)))


def copy_case(source, name):
    lock_case(source.id)
    items = raw_steps(source.id)
    validate_steps(items, source.project_id)
    row = TestCase(
        project_id=source.project_id, name=name, description=source.description, enabled=source.enabled
    )
    db.session.add(row)
    db.session.flush()
    replace_steps(row, items)
    record("CASE_COPIED", "用例已复制为独立定义", details={"source_case_id": source.id, "case_id": row.id})
    db.session.commit()
    return row


def apply_template(template, case, insert_after):
    lock_case(case.id)
    if not template.enabled or not case.enabled:
        fail("模板与目标用例都必须启用")
    if template.project_id != case.project_id:
        fail("模板和用例必须属于同一项目")
    existing = raw_steps(case.id)
    at = len(existing) if insert_after is None else insert_after
    if at > len(existing):
        fail("插入位置超出当前步骤范围")
    items = existing[:at] + copy.deepcopy(template.steps) + existing[at:]
    if len(items) > 500:
        fail("展开后步骤不能超过500条")
    for num, item in enumerate(items, 1):
        item["step_no"] = num
    replace_steps(case, items)
    record(
        "TEMPLATE_APPLIED",
        "准备组合已复制展开，源修改不影响当前用例",
        details={
            "template_id": template.id,
            "case_id": case.id,
            "insert_after": at,
            "step_count": len(items),
        },
    )
    db.session.commit()
    return items
