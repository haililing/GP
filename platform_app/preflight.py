"""任务提交前项目配置与测试资产完整性预检模块（preflight.py）。

职责概述：
在正式提交执行前一次性扫描项目的默认环境配置、Profile 登录策略、角色凭据绑定、只读数据源、元素与页面启用状态及数据集有效行，
汇总返回全部阻塞项与风险提示及对应修复入口，避免执行中途因配置缺失报错。
"""

from __future__ import annotations

from platform_app.models import (
    Dataset,
    EnvironmentConfig,
    DatasetRow,
    Element,
    ProjectProfile,
    RoleBinding,
    SecretConfig,
    TestCase,
    TestCaseStep,
    db,
)
from platform_app.validation import DATASOURCE_KEYWORDS, config_of, profile

BLOCK = "block"
WARN = "warn"


def _item(level, code, message, fix, case=None):
    return {
        "level": level,
        "code": code,
        "message": message,
        "fix": fix,
        "case_id": case.id if case else None,
        "case_name": case.name if case else None,
    }


def _steps(case_id):
    return db.session.scalars(
        db.select(TestCaseStep).where(TestCaseStep.case_id == case_id).order_by(TestCaseStep.step_no)
    ).all()


# 执行任务 · 汇总提交前的配置问题
# 沿项目资源逐项收集问题，帮助测试人员一次修正多个配置错误。实际提交仍需执行正式校验。
def inspect(project_id: int, case_ids: list[int]) -> dict:
    items: list[dict] = []
    cases = []
    for case_id in case_ids:
        case = db.session.get(TestCase, case_id)
        if case is None or case.project_id != project_id:
            items.append(
                _item(BLOCK, "CASE_MISSING", f"用例 {case_id} 不存在或不属于本项目", "刷新列表后重新选择")
            )
            continue
        cases.append(case)

    login_roles: dict[str, TestCase] = {}
    needs_datasource = None
    for case in cases:
        steps = _steps(case.id)
        enabled = [row for row in steps if row.enabled]
        if not enabled:
            items.append(
                _item(BLOCK, "NO_STEPS", "用例没有启用步骤", "打开「编排步骤」，至少加一步并保存", case)
            )
            continue
        if not any((row.section or "").strip() for row in enabled):
            items.append(
                _item(
                    WARN,
                    "NO_SECTIONS",
                    "步骤还没分板块，报告只能说「第 N 步失败」",
                    "在步骤编辑器里「＋ 新建板块」，把步骤划进业务阶段",
                    case,
                )
            )

        # 元素：停用或删掉的元素会让步骤在运行时才报"找不到"
        element_ids = {row.element_id for row in enabled if row.element_id}
        if element_ids:
            rows = {
                row.id: row
                for row in db.session.scalars(
                    db.select(Element).where(Element.id.in_(element_ids))
                ).all()
            }
            broken = [
                f"第 {row.step_no} 步（元素 {row.element_id}）"
                for row in enabled
                if row.element_id and (row.element_id not in rows or not rows[row.element_id].enabled)
            ]
            if broken:
                items.append(
                    _item(
                        BLOCK,
                        "ELEMENT_DISABLED",
                        "引用的元素被停用或已删除：" + "、".join(broken[:5]),
                        "到「更多 → 元素」里恢复该元素，或改用其它元素并重新保存步骤",
                        case,
                    )
                )
        disabled_rows = [row.step_no for row in steps if not row.enabled]
        if disabled_rows:
            items.append(
                _item(
                    WARN,
                    "STEP_DISABLED",
                    f"有 {len(disabled_rows)} 步被停用（第 {'、'.join(map(str, disabled_rows[:6]))} 步）",
                    "确认这是有意的；停用的步骤不执行，也不会出现在报告里",
                    case,
                )
            )

        for row in enabled:
            if row.keyword_code == "LOGIN":
                role = (row.params or {}).get("role")
                if role:
                    login_roles.setdefault(role, case)
            if row.keyword_code in DATASOURCE_KEYWORDS:
                needs_datasource = needs_datasource or case

        if case.dataset_id is not None:
            dataset = db.session.get(Dataset, case.dataset_id)
            rows_enabled = (
                db.session.scalar(
                    db.select(db.func.count()).select_from(DatasetRow).where(
                        DatasetRow.dataset_id == case.dataset_id, DatasetRow.enabled
                    )
                )
                if dataset
                else 0
            )
            if dataset is None or not rows_enabled:
                items.append(
                    _item(
                        BLOCK,
                        "DATASET_EMPTY",
                        "绑定的数据集没有启用行",
                        "到「更多 → 准备模板」给数据集补行，或解绑数据集",
                        case,
                    )
                )

        # 写用例：没声明恢复方式的话，第二遍就会撞上第一遍改坏的前置
        if getattr(case, "mutates", False) and not (case.snapshot_code or "").strip():
            scope = (config_of((profile(project_id).datasource if profile(project_id) else None) or {}) or {})
            if not scope.get("auto") and not scope.get("rules"):
                items.append(
                    _item(
                        WARN,
                        "WRITE_NO_RECOVERY",
                        "这是写用例，但没有场景快照，也没开用例级自动清理",
                        "在用例上选一个场景快照，或在「环境与凭据 → 数据源与清理」里声明清理规则",
                        case,
                    )
                )

    # 身份：每个 LOGIN 角色都要有绑定 + 两条凭据
    for role, case in login_roles.items():
        binding = db.session.scalar(
            db.select(RoleBinding).where(
                RoleBinding.project_id == project_id, RoleBinding.role_key == role
            )
        )
        if binding is None:
            items.append(
                _item(
                    BLOCK,
                    "ROLE_NOT_BOUND",
                    f"角色「{role}」没有绑定凭据",
                    "到「环境与凭据 → 凭据」绑定该角色，或改用它已绑定的角色",
                    case,
                )
            )
            continue
        for field in ("username", "password"):
            name = f"{binding.secret_name}.{field}"
            secret = db.session.scalar(
                db.select(SecretConfig).where(
                    SecretConfig.project_id == project_id, SecretConfig.name == name
                )
            )
            if secret is None or not secret.enabled:
                items.append(
                    _item(
                        BLOCK,
                        "SECRET_MISSING",
                        f"角色「{role}」的凭据缺失或已撤销：{name}",
                        "到「环境与凭据 → 凭据」补一条同名凭据",
                        case,
                    )
                )

    # Profile 登录策略：改了元素 key 却没改策略，LOGIN 会找不到元素
    if login_roles:
        current = profile(project_id)
        strategy = (current.login_strategy if current else None) or {}
        required = ("login_path", "success_path") if "login_path" in strategy else ("username", "password", "submit", "success")
        missing = [f for f in required if not strategy.get(f)]
        if current is None:
            items.append(
                _item(BLOCK, "PROFILE_MISSING", "项目尚未设置登录路径", "到「环境与凭据 → 凭据」保存并绑定角色")
            )
        elif missing:
            items.append(
                _item(
                    BLOCK,
                    "PROFILE_INCOMPLETE",
                    "Profile 的登录策略缺少：" + "、".join(missing),
                    "到「环境与凭据 → 凭据」更新登录路径",
                )
            )

    # 数据源：只有 ASSERT_DB / PICK_DATA 需要
    if needs_datasource is not None:
        current = db.session.scalar(
            db.select(ProjectProfile).where(ProjectProfile.project_id == project_id)
        )
        raw = (current.datasource if current else None) or {}
        # config_of 在"未启用"时返回 None（不是空 dict）——按 dict 用会 AttributeError，
        # 而这行本来就在 try 外面，一次误判能让整个预检 500。
        try:
            config = config_of(raw) or {}
        except Exception:
            config = {}
        if not config.get("database"):
            items.append(
                _item(
                    BLOCK,
                    "DATASOURCE_MISSING",
                    "用例里有库断言 / 取数步骤，但项目数据源没配好",
                    "到「环境与凭据 → 数据源与清理」启用并填写库名",
                    needs_datasource,
                )
            )

    # 环境：没有访问地址，Worker 连门口都进不去。
    # 访问地址在 EnvironmentConfig 上，不在 Profile 里——查错表的写法会稳定误报。
    env = db.session.scalar(
        db.select(EnvironmentConfig).where(EnvironmentConfig.project_id == project_id)
    )
    base_url = (env.base_url if env else "") or ""
    if not base_url.strip():
        items.append(
            _item(BLOCK, "ENV_MISSING", "项目没有配置访问地址", "到「环境与凭据 → 环境」填写访问地址并保存")
        )

    blocks = [row for row in items if row["level"] == BLOCK]
    warns = [row for row in items if row["level"] == WARN]
    return {
        "items": items,
        "blocked": bool(blocks),
        "block_count": len(blocks),
        "warn_count": len(warns),
        "case_count": len(cases),
    }
