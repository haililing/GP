# management.py　用户和测试资产写入逻辑。
# 接口验证身份后调用这里完成修改，步骤复制和模板应用共享保存逻辑。

"""P1 transactions; authorization remains enforced by the HTTP boundary."""

import copy

from argon2 import PasswordHasher
from flask import g

from .audit import record
from .contracts import StepInput
from .errors import AppError
from .models import AuthSession, Dataset, Role, TestCase, TestCaseStep, User, db
from .validation import fail, validate_steps


# 用户与权限管理中的角色变更和账号停用必须保留至少一名可用管理员。先锁角色再锁账号，避免并发降级。
# 账号信息变化或密码重置后撤销已有会话，下次请求由 protected 拒绝。
def edit_user(row_id, data, reset=False):
    db.session.scalar(db.select(Role).where(Role.code == "admin").with_for_update())
    user = db.session.scalar(
        db.select(User).where(User.id == row_id).with_for_update().execution_options(populate_existing=True)
    )
    if not user:
        raise AppError("NOT_FOUND", "用户不存在", 404)
    revoke = reset

    # 重置密码时保存密码摘要，并要求旧会话失效。普通资料编辑要另行判断是否也需要撤销会话。
    if reset:
        user.password_hash = PasswordHasher().hash(data["password"])
    else:
        loses_admin = (
            user.role == "admin" and user.enabled and (data["role"] != "admin" or not data["enabled"])
        )
        if loses_admin:
            if user.id == g.user.id:
                raise AppError("ADMIN_PROTECTED", "不能停用自己或撤销自己的管理员角色", 409)

            # 修改管理员之前先统计其余可用管理员，防止系统中再也没有人可以维护账号。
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

    # revoke 表示旧登录状态不应继续有效。后续请求会在权限检查时发现会话已经撤销。
    if revoke:
        db.session.execute(db.update(AuthSession).where(AuthSession.user_id == user.id).values(revoked=True))
    record(
        "USER_PASSWORD_RESET" if reset else "USER_UPDATED",
        "管理员维护平台用户；敏感值不记录",
        details={"user_id": user.id, "role": user.role, "enabled": user.enabled, "sessions_revoked": revoke},
    )
    db.session.commit()
    return user


# 测试用例 · 读取与锁定用例
# 读取时按步骤顺序还原可编辑字段。涉及整体替换时先锁住用例主记录，避免并发写入交错。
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


# 测试用例 · 整组替换步骤
# 步骤按整个用例替换，调用方负责锁定用例、保留历史版本并提交事务。
# 自动生成测试步骤与用例时，预览后的调整也要经过这里。先校验整组步骤，再按用例编号替换，事务由调用方提交。
def replace_steps(case, items):
    extra = []

    # 绑定数据集的用例可以引用列名。校验器需要预先知道允许的变量名，
    # 才能区分数据列和拼错的变量。
    if case.dataset_id:
        dataset = db.session.get(Dataset, case.dataset_id)
        if dataset is not None:
            extra = list(dataset.columns or [])

    # 验证在删除旧记录之前完成。替换、版本和审计由调用方放在同一事务中提交。
    validate_steps(items, case.project_id, extra_vars=extra)
    db.session.execute(db.delete(TestCaseStep).where(TestCaseStep.case_id == case.id))
    for item in items:
        db.session.add(TestCaseStep(case_id=case.id, **copy.deepcopy(item)))


# 测试用例 · 复制用例
def copy_case(source, name):
    lock_case(source.id)
    items = raw_steps(source.id)
    validate_steps(items, source.project_id)
    row = TestCase(
        project_id=source.project_id,
        name=name,
        description=source.description,
        requires=list(source.requires or []),
        dataset_id=source.dataset_id,
        # 复制要连"这是写用例"和它的场景快照一起带上：漏了这两个，
        # 复制出来的用例不再走用例级恢复，跑第二遍前置条件就被上一次改坏。
        mutates=source.mutates,
        snapshot_code=source.snapshot_code,
        enabled=source.enabled,
    )
    db.session.add(row)

    # flush 让新用例先取得独立编号，再用该编号保存复制出的步骤，
    # 两条用例之后可以独立修改。
    db.session.flush()
    replace_steps(row, items)
    record("CASE_COPIED", "用例已复制为独立定义", details={"source_case_id": source.id, "case_id": row.id})
    db.session.commit()
    return row


# 测试用例 · 插入步骤模板
# 把模板内容应用到目标用例时，还要处理插入位置及后续编号。
def apply_template(template, case, insert_after):
    lock_case(case.id)
    if not template.enabled or not case.enabled:
        fail("模板与目标用例都必须启用")
    if template.project_id != case.project_id:
        fail("模板和用例必须属于同一项目")
    existing = raw_steps(case.id)

    # insert_after 表示保留原步骤的前几项。未指定时默认追加到末尾。
    at = len(existing) if insert_after is None else insert_after
    if at > len(existing):
        fail("插入位置超出当前步骤范围")

    # 切片把旧步骤拆成前后两部分，中间插入模板副本。深拷贝避免修改用例时连带改变模板对象。
    items = existing[:at] + copy.deepcopy(template.steps) + existing[at:]
    if len(items) > 500:
        fail("展开后步骤不能超过500条")

    # 插入后重新从 1 编号，确保板块中的每一步都有确定的执行顺序。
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
