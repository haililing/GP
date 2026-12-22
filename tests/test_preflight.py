"""提交前预检：一次把所有"跑到一半才会炸"的前提说出来。

这些检查单看每一条都很小，合起来才是"不懂的人能不能自己走通"：
没有步骤、元素被停用、角色没绑凭据、写用例没声明恢复——原来它们分散在三次失败里，
每次只报一个，报的还是 `ELEMENT_NOT_ACTIONABLE` 这种码。

所以这里测的不是"能不能拦住"，而是**一次说全，并且每条都指出去哪儿改**。
"""

from __future__ import annotations

import pytest

from platform_app.models import (
    Element,
    Page,
    ProjectProfile,
    RoleBinding,
    SecretConfig,
    TestCase,
    TestCaseStep,
    db,
)
from platform_app.preflight import inspect


def _case(project_id, name="预检用例", **extra):
    case = TestCase(project_id=project_id, name=name, **extra)
    db.session.add(case)
    db.session.commit()
    return case


def _step(case, no, code="OPEN", params=None, element_id=None, section=None, enabled=True):
    row = TestCaseStep(
        case_id=case.id,
        step_no=no,
        keyword_code=code,
        params=params or {"path": "/"},
        element_id=element_id,
        section=section,
        enabled=enabled,
    )
    db.session.add(row)
    db.session.commit()
    return row


def _element(project_id, name="登录按钮", enabled=True):
    page = db.session.scalar(db.select(Page).where(Page.project_id == project_id))
    if page is None:
        page = Page(project_id=project_id, name="登录页", page_key="login", path="/login")
        db.session.add(page)
        db.session.commit()
    element = Element(
        project_id=project_id,
        page_id=page.id,
        name=name,
        element_key=name.lower().replace(" ", "_") + "_" + __import__("secrets").token_hex(3),
        control_type="button",
        locator_type="css",
        locator_value="button",
        allowed_actions=["CLICK"],
        enabled=enabled,
    )
    db.session.add(element)
    db.session.commit()
    return element


def _codes(result, level=None):
    return [row["code"] for row in result["items"] if level is None or row["level"] == level]


def test_case_without_steps_is_blocked(project):
    case = _case(project)
    result = inspect(project, [case.id])
    assert "NO_STEPS" in _codes(result, "block")
    assert result["blocked"] is True


def test_sections_missing_is_only_a_warning(project):
    case = _case(project)
    _step(case, 1)
    result = inspect(project, [case.id])
    assert "NO_SECTIONS" in _codes(result, "warn")
    assert result["blocked"] is False


def test_disabled_element_blocks(project):
    case = _case(project)
    element = _element(project, enabled=False)
    _step(case, 1, code="CLICK", params={}, element_id=element.id, section="① 准备")
    result = inspect(project, [case.id])
    assert "ELEMENT_DISABLED" in _codes(result, "block")
    assert result["blocked"] is True


def test_login_role_without_binding_blocks(project):
    case = _case(project)
    _step(case, 1, code="LOGIN", params={"role": "reviewer"}, section="① 准备")
    result = inspect(project, [case.id])
    assert "ROLE_NOT_BOUND" in _codes(result, "block")


def test_login_role_with_binding_but_missing_secret_blocks(project):
    case = _case(project)
    _step(case, 1, code="LOGIN", params={"role": "reviewer"}, section="① 准备")
    db.session.add(RoleBinding(project_id=project, role_key="reviewer", secret_name="reviewer"))
    db.session.add(SecretConfig(project_id=project, name="reviewer.username", ciphertext="x"))
    db.session.commit()
    result = inspect(project, [case.id])
    assert "SECRET_MISSING" in _codes(result, "block")
    # 两条凭据缺一条就够了：登录会同时用到用户名和密码
    assert any("reviewer.password" in row["message"] for row in result["items"])


def test_write_case_without_recovery_warns(project):
    case = _case(project, mutates=True)
    _step(case, 1, section="① 准备")
    result = inspect(project, [case.id])
    assert "WRITE_NO_RECOVERY" in _codes(result, "warn")


def test_write_case_with_snapshot_is_clean(project):
    case = _case(project, mutates=True, snapshot_code="scenario_loan_pending")
    _step(case, 1, section="① 准备")
    result = inspect(project, [case.id])
    assert "WRITE_NO_RECOVERY" not in _codes(result)


def test_datasource_keyword_requires_datasource(project):
    case = _case(project)
    _step(case, 1, code="ASSERT_DB", params={"table": "asset_device", "column": "status"}, section="① 准备")
    result = inspect(project, [case.id])
    assert "DATASOURCE_MISSING" in _codes(result, "block")


def test_dataset_without_enabled_rows_blocks(project):
    from platform_app.models import Dataset

    dataset = Dataset(
        project_id=project, code="empty_" + __import__("secrets").token_hex(3), name="空数据集"
    )
    db.session.add(dataset)
    db.session.commit()
    case = _case(project, dataset_id=dataset.id)
    _step(case, 1, section="① 准备")
    result = inspect(project, [case.id])
    assert "DATASET_EMPTY" in _codes(result, "block")


def test_case_from_other_project_is_reported_not_crashed(project, other_project):
    foreign = _case(other_project)
    result = inspect(project, [foreign.id])
    assert "CASE_MISSING" in _codes(result, "block")
    assert result["case_count"] == 0


def test_every_item_carries_a_fix(project):
    """最要紧的一条：**每条都要说去哪儿改**。

    只说"没有步骤"等于把人送回起点；说"打开「编排步骤」加一步"才是能执行的指示。
    """
    case = _case(project)
    result = inspect(project, [case.id])
    assert result["items"]
    for row in result["items"]:
        assert row["message"].strip()
        assert row["fix"].strip()
        assert row["level"] in {"block", "warn"}


@pytest.fixture()
def ctx(app):
    with app.app_context():
        yield


@pytest.fixture()
def other_project(app, ctx):
    from platform_app.models import Project

    project = Project(name="预检别的项目", owner_id=_user().id)
    db.session.add(project)
    db.session.commit()
    return project.id


def _user():
    from argon2 import PasswordHasher

    from platform_app.models import User

    user = User(
        username="preflight_" + __import__("secrets").token_hex(6),
        password_hash=PasswordHasher().hash("x" * 24),
        role="tester",
    )
    db.session.add(user)
    db.session.commit()
    return user


@pytest.fixture()
def project(app, ctx):
    from platform_app.models import EnvironmentConfig, Project

    project = Project(name="预检项目", owner_id=_user().id)
    db.session.add(project)
    db.session.commit()
    db.session.add(
        EnvironmentConfig(
            project_id=project.id, base_url="http://127.0.0.1:18090", allowed_origins=["http://127.0.0.1:18090"]
        )
    )
    db.session.add(
        ProjectProfile(
            project_id=project.id,
            login_strategy={"username": "u", "password": "p", "submit": "s", "success": "w"},
        )
    )
    db.session.commit()
    return project.id
