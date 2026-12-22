# -*- coding: utf-8 -*-
"""库步骤按**租用环境**绑定业务库（A19 §8 / PF-DB）。

要根治的现象：用例里的 `datasource` 是保存用例时冻结的，`database` 写死项目 profile 里的库
（`ry_asset_env_a`）。Worker 租到 env_b 之后整库恢复的是 env_b，断言却还连 env_a ——
「库断言通过」看的是别的库，写夹具也写错了地方。

这一层测的不是"能连上"（连真实被测库属于探针阶段的事），而是四条会让人误判的边界：

1. 有租约时 `database` 必须换成 `env.db_name`（env_b / env_variant 各自换对）；
2. 无租约 / 缺 `db_name` / 环境不属于本项目 → `DATASOURCE_ENV_UNMAPPED`，**不回退 env_a**；
3. 冻结的快照与平台自身数据源一个字节都不许被改（否则"改一处、污染整批"）；
4. `expect` 的 `$VAR` 插值严格：未知变量报 `VARIABLE_MISSING`，不静默留空。
"""

from __future__ import annotations

import secrets
import time

import pytest

from platform_app import datasource
from platform_app.worker.engine import Budget, Engine, Fault

ENV = {"base_url": "http://127.0.0.1:18093", "allowed_origins": ["http://127.0.0.1:18093"]}

# 保存用例时冻结进步骤快照的数据源：库名是 env_a，密码只有 secret_id 引用。
FROZEN_DATASOURCE = {
    "host": "127.0.0.1",
    "port": 3306,
    "database": "ry_asset_env_a",
    "user": "svc_readonly",
    "charset": "utf8mb4",
    "timeout_ms": 3000,
    "max_rows": 500,
    "secret_id": 7,
}
SECRET_VALUE = "s3cret-value-never-logged"


class _FakeCdp:
    def send(self, *args, **kwargs):
        return None

    def on(self, *args, **kwargs):
        return None


class _FakeContext:
    def route(self, *args, **kwargs):
        return None

    def new_cdp_session(self, *args, **kwargs):
        return _FakeCdp()


class _FakePage:
    def __init__(self):
        self.context = _FakeContext()

    def on(self, *args, **kwargs):
        return None

    def evaluate(self, script):
        return None

    def goto(self, *args, **kwargs):
        return None

    def wait_for_timeout(self, ms):
        return None


def binding(env_code="env_b", db_name="ry_asset_env_b", env_project_id=None, project_id=None):
    """与 `env_service.binding()` 同形状；只在这里造，避免测试依赖真实环境行。"""
    return {
        "env_code": env_code,
        "db_name": db_name,
        "backend_url": "http://127.0.0.1:18094",
        "frontend_url": "http://127.0.0.1:18093",
        "upload_dir": r"D:\RuoYi-Vue\uploads_b",
        "environment_id": 2,
        "lease_id": 11,
        "env_project_id": env_project_id,
        "project_id": project_id,
    }


def make_engine(env_binding=None, variables=None):
    return Engine(
        _FakePage(),
        ENV,
        lambda: None,
        time.monotonic() + 30,
        lambda _secret_id: SECRET_VALUE,
        variables=variables,
        env_binding=env_binding,
    )


def frozen_step(**params):
    """一条已冻结的库步骤：`datasource` 是保存用例那天的快照。"""
    return {
        "step_no": 1,
        "keyword_code": "ASSERT_DB",
        "keyword_version": 2,
        "params": params,
        "datasource": dict(FROZEN_DATASOURCE),
    }


def budget():
    return Budget(5000, time.monotonic() + 30, lambda: None)


# ---------------------------------------------------------------- database 替换


def test_leased_env_database_replaces_frozen_database():
    engine = make_engine(binding("env_b", "ry_asset_env_b"))
    config = engine._datasource(frozen_step(sql="select 1"))
    assert config["database"] == "ry_asset_env_b"
    assert config["env_code"] == "env_b" and config["db_name"] == "ry_asset_env_b"
    # host/port/user/secret/timeout 保持冻结值：只换库名，不动凭据引用
    for key in ("host", "port", "user", "secret_id", "timeout_ms", "charset", "max_rows"):
        assert config[key] == FROZEN_DATASOURCE[key], key


def test_never_falls_back_to_env_a():
    """env_b 环境上必须连 env_b 的库——冻结值里的 env_a 不许"兜底"出现。"""
    engine = make_engine(binding("env_b", "ry_asset_env_b"))
    assert engine._datasource(frozen_step(sql="select 1"))["database"] != "ry_asset_env_a"

    variant = make_engine(binding("env_variant", "ry_asset_variant"))
    assert variant._datasource(frozen_step(sql="select 1"))["database"] == "ry_asset_variant"


def test_variant_env_binds_its_own_database():
    engine = make_engine(binding("env_variant", "ry_asset_variant"))
    config = engine._datasource(frozen_step(sql="select 1"))
    assert (config["env_code"], config["database"]) == ("env_variant", "ry_asset_variant")


def test_frozen_step_datasource_is_not_mutated():
    """步骤快照是冻结的：绑定时必须返回副本，不能改掉 `step["datasource"]`。"""
    step = frozen_step(sql="select 1")
    engine = make_engine(binding("env_b", "ry_asset_env_b"))
    bound = engine._datasource(step)
    assert step["datasource"]["database"] == "ry_asset_env_a"
    assert bound is not step["datasource"]


# ---------------------------------------------------------------- 失败路径


def test_missing_lease_fails_with_env_unmapped():
    engine = make_engine(None)
    with pytest.raises(Fault) as excinfo:
        engine._datasource(frozen_step(sql="select 1"))
    assert excinfo.value.code == "DATASOURCE_ENV_UNMAPPED"
    assert excinfo.value.task_level is True, "没有环境库映射是任务级错误，不该只算一步失败"


def test_empty_binding_fails_like_missing_lease():
    engine = make_engine({})
    with pytest.raises(Fault) as excinfo:
        engine._datasource(frozen_step(sql="select 1"))
    assert excinfo.value.code == "DATASOURCE_ENV_UNMAPPED"


def test_blank_db_name_fails_instead_of_falling_back():
    engine = make_engine(binding("env_b", ""))
    with pytest.raises(Fault) as excinfo:
        engine._datasource(frozen_step(sql="select 1"))
    assert excinfo.value.code == "DATASOURCE_ENV_UNMAPPED"
    assert "env_b" in excinfo.value.message


def test_missing_env_code_fails():
    engine = make_engine(binding("", "ry_asset_env_b"))
    with pytest.raises(Fault) as excinfo:
        engine._datasource(frozen_step(sql="select 1"))
    assert excinfo.value.code == "DATASOURCE_ENV_UNMAPPED"


def test_env_of_another_project_fails():
    engine = make_engine(binding("env_b", "ry_asset_env_b", env_project_id=5, project_id=9))
    with pytest.raises(Fault) as excinfo:
        engine._datasource(frozen_step(sql="select 1"))
    assert excinfo.value.code == "DATASOURCE_ENV_UNMAPPED"
    assert "不属于当前项目" in excinfo.value.message


def test_shared_pool_env_is_allowed():
    """环境行的 project_id 为 NULL = 共享环境（acquire 的 scope 也这么认），不该被拒。"""
    engine = make_engine(binding("env_b", "ry_asset_env_b", env_project_id=None, project_id=9))
    assert engine._datasource(frozen_step(sql="select 1"))["database"] == "ry_asset_env_b"


def test_error_message_carries_no_credentials():
    for env_binding in (None, binding("env_b", ""), binding("env_b", "x", 5, 9)):
        engine = make_engine(env_binding)
        with pytest.raises(Fault) as excinfo:
            engine._datasource(frozen_step(sql="select 1"))
        message = excinfo.value.message
        assert SECRET_VALUE not in message
        assert FROZEN_DATASOURCE["user"] not in message, "错误信息不该回显数据源账号"
        assert "password" not in message.lower()


def test_missing_datasource_still_reports_datasource_missing():
    engine = make_engine(binding())
    with pytest.raises(Fault) as excinfo:
        engine._datasource({"params": {}})
    assert excinfo.value.code == "DATASOURCE_MISSING"


# ---------------------------------------------------------------- 内置变量 / 插值


def test_env_builtin_variables_are_injected():
    engine = make_engine(binding("env_b", "ry_asset_env_b"))
    assert engine.variables["ENV_CODE"] == "env_b"
    assert engine.variables["ENV_DB"] == "ry_asset_env_b"
    assert engine.variables["ENV_MARKER"] == "AREDESIGN-ENV_B"


def test_env_variables_absent_without_lease():
    engine = make_engine(None, variables={"TASK_ID": 1})
    assert "ENV_MARKER" not in engine.variables, "没有租约就没有「这两个环境事实」，不能编一个"
    assert engine.variables["TASK_ID"] == 1


def test_env_variables_override_case_level_same_name():
    """同名变量以平台事实为准：用例侧写错 ENV_MARKER 不该盖掉真实环境。"""
    engine = make_engine(binding("env_b", "ry_asset_env_b"), variables={"ENV_MARKER": "WRONG"})
    assert engine.variables["ENV_MARKER"] == "AREDESIGN-ENV_B"


def test_expect_supports_runtime_variable():
    engine = make_engine(binding("env_b", "ry_asset_env_b"))
    ok, detail = engine._db_expect(
        [{"db": "ry_asset_env_b", "marker": "AREDESIGN-ENV_B"}],
        {"expect": ["db=$ENV_DB", "marker=$ENV_MARKER"]},
    )
    assert ok is True, detail


def test_expect_runtime_variable_mismatch_reports_actual():
    engine = make_engine(binding("env_b", "ry_asset_env_b"))
    ok, detail = engine._db_expect([{"marker": "AREDESIGN-ENV_A"}], {"expect": ["marker=$ENV_MARKER"]})
    assert ok is False
    assert "AREDESIGN-ENV_B" in detail and "AREDESIGN-ENV_A" in detail


def test_expect_unknown_variable_is_a_fault():
    engine = make_engine(binding("env_b", "ry_asset_env_b"))
    with pytest.raises(Fault) as excinfo:
        engine._db_expect([{"marker": "x"}], {"expect": ["marker=$NO_SUCH_VAR"]})
    assert excinfo.value.code == "VARIABLE_MISSING"


def test_expect_dollar_escape_is_literal():
    engine = make_engine(binding("env_b", "ry_asset_env_b"))
    ok, detail = engine._db_expect([{"note": "$5"}], {"expect": ["note=$$5"]})
    assert ok is True, detail


def test_expect_plain_value_still_works():
    engine = make_engine(binding("env_b", "ry_asset_env_b"))
    assert engine._db_expect([{"a": 1}], {"expect": ["a=1"]})[0] is True
    assert engine._db_expect([{"a": 1}], {"expect": ["a=2"]})[0] is False
    assert engine._db_expect([{"a": 1}], {"expect_rows": 2})[0] is False


# ---------------------------------------------------------------- 三条库路径都走绑定


def _capture_query(monkeypatch, rows):
    seen = []

    def fake_query(config, password, sql, params=None, timeout_ms=None, max_rows=None):
        seen.append({"database": config["database"], "sql": sql, "password": password})
        return rows

    monkeypatch.setattr(datasource, "query", fake_query)
    return seen


def test_assert_db_queries_leased_database(monkeypatch):
    seen = _capture_query(monkeypatch, [{"marker": "AREDESIGN-ENV_B"}])
    engine = make_engine(binding("env_b", "ry_asset_env_b"))
    engine.assert_db(frozen_step(sql="select marker from asset_env_probe", expect=["marker=$ENV_MARKER"]),
                     budget())
    assert seen[0]["database"] == "ry_asset_env_b"
    assert engine.evidence["db"]["database"] == "ry_asset_env_b"
    assert engine.evidence["db"]["env_code"] == "env_b"


def test_pick_data_queries_leased_database(monkeypatch):
    seen = _capture_query(monkeypatch, [{"device_id": 42, "asset_code": "AI_AUTO_TEST_X"}])
    engine = make_engine(binding("env_variant", "ry_asset_variant"))
    engine.pick_data(frozen_step(sql="select device_id, asset_code from asset_device limit 1",
                                 into=["DEVICE_ID=device_id"]), budget())
    assert seen[0]["database"] == "ry_asset_variant"
    assert engine.variables["DEVICE_ID"] == 42
    assert engine.evidence["pick"]["database"] == "ry_asset_variant"


def test_invariants_query_leased_database(monkeypatch):
    seen = _capture_query(monkeypatch, [])
    engine = make_engine(binding("env_b", "ry_asset_env_b"))
    step = frozen_step(invariants=True)
    step["invariants"] = [{"code": "NO_ORPHAN", "title": "无孤儿", "sql": "select 1", "expect_rows": 0}]
    engine.assert_db(step, budget())
    assert seen[0]["database"] == "ry_asset_env_b"
    assert engine.evidence["invariants"]["database"] == "ry_asset_env_b"


def test_pick_data_empty_still_names_the_database(monkeypatch):
    _capture_query(monkeypatch, [])
    engine = make_engine(binding("env_b", "ry_asset_env_b"))
    with pytest.raises(Fault) as excinfo:
        engine.pick_data(frozen_step(sql="select 1", into=["A=a"]), budget())
    assert excinfo.value.code == "PICK_DATA_EMPTY"
    assert excinfo.value.skip is True
    assert excinfo.value.evidence["db"]["database"] == "ry_asset_env_b"


# ---------------------------------------------------------------- 平台自身数据源不动


def test_platform_datasource_and_database_uri_untouched(app, assets):
    """绑定只能在返回副本上改库名：平台库连接与项目 profile 的数据源一个字节都不许动。"""
    import secrets

    from platform_app import validation
    from platform_app.models import ProjectProfile, db

    pid = assets["project"]["id"]
    name = "binding-regression"
    assets["call"]("POST", f"/projects/{pid}/secrets", {"name": name, "value": secrets.token_urlsafe(16)}, 201)
    datasource_cfg = {
        "enabled": True,
        "host": "127.0.0.1",
        "port": 3306,
        "database": "gp_webautotest_test",
        "user": "root",
        "secret_name": name,
    }
    assets["call"](
        "PUT",
        f"/projects/{pid}/profile",
        {"variant_code": "DEFAULT", "org_depth": 2, "capabilities": [], "datasource": datasource_cfg},
    )

    with app.app_context():
        uri_before = str(db.engine.url)
        frozen_before = validation.freeze_datasource(pid)
        assert frozen_before["database"] == "gp_webautotest_test"

        engine = make_engine(binding("env_b", "ry_asset_env_b", project_id=pid))
        assert engine._datasource({"datasource": frozen_before})["database"] == "ry_asset_env_b"

        frozen_after = validation.freeze_datasource(pid)
        assert frozen_after == frozen_before, "冻结结果被就地改过：库名会顺着快照污染每一条用例"
        assert str(db.engine.url) == uri_before
        assert db.engine.url.database.endswith("_test"), "平台自身库连接不许被绑定改掉"
        row = db.session.scalar(
            db.select(ProjectProfile).where(ProjectProfile.project_id == pid)
        )
        assert row.datasource["database"] == "gp_webautotest_test"


# ---------------------------------------------------------------- 指定环境（environment_code）


def test_env_marker_is_upper_case():
    """marker 与 restore.py 写入 `asset_env_probe` 的值必须逐字一致（含大小写）。"""
    from platform_app.env_service import ENV_MARKER_PREFIX, env_marker

    assert ENV_MARKER_PREFIX == "AREDESIGN-"
    assert env_marker("env_a") == "AREDESIGN-ENV_A"
    assert env_marker(" env_variant ") == "AREDESIGN-ENV_VARIANT"


@pytest.fixture
def registered_env(app):
    """注册一台可用环境；用完删掉（环境池是共享资源，测试不许留垃圾）。"""
    from platform_app import env_service
    from platform_app.models import Environment, EnvironmentLease, db

    created = []

    def make(code=None, db_name=None, project_id=None, status="FREE"):
        with app.app_context():
            code = code or "t_" + secrets.token_hex(4)
            env = env_service.register_environment(
                code, db_name or "db_" + code, 9, "http://127.0.0.1:1", "http://127.0.0.1:2",
                r"D:\tmp\uploads_test", "snapshot_test", project_id=project_id,
            )
            if status != "FREE":
                env.status = status
                db.session.commit()
            created.append(env.id)
            return code

    yield make
    with app.app_context():
        for env_id in created:
            db.session.execute(db.delete(EnvironmentLease).where(EnvironmentLease.environment_id == env_id))
            db.session.execute(db.delete(Environment).where(Environment.id == env_id))
        db.session.commit()


def _ensure_steps(assets):
    """建任务要求用例至少有一个启用步骤（与本模块无关的前置条件）。"""
    assets["call"](
        "PUT",
        f"/test-cases/{assets['case']['id']}/steps",
        {"steps": [{"step_no": 1, "keyword_code": "OPEN", "params": {"path": "/"}}]},
    )


def test_task_records_and_echoes_environment_code(app, assets, registered_env):
    pid = assets["project"]["id"]
    _ensure_steps(assets)
    code = registered_env(project_id=pid)
    created = assets["call"](
        "POST",
        "/tasks",
        {"project_id": pid, "case_ids": [assets["case"]["id"]], "environment_code": code},
        201,
        {"Idempotency-Key": secrets.token_hex(12)},
    )
    assert created["environment_code"] == code, "建任务必须回显指定环境，否则证据引用不到"
    detail = assets["call"]("GET", f"/tasks/{created['id']}")
    assert detail["environment_code"] == code, "回显不能只在建任务的响应里"


def test_task_without_environment_code_is_unpinned(assets):
    _ensure_steps(assets)
    created = assets["call"](
        "POST",
        "/tasks",
        {"project_id": assets["project"]["id"], "case_ids": [assets["case"]["id"]]},
        201,
        {"Idempotency-Key": secrets.token_hex(12)},
    )
    assert created["environment_code"] is None


def test_task_rejects_unknown_environment(client, assets):
    _ensure_steps(assets)
    res = client.post(
        "/api/v1/tasks",
        json={
            "project_id": assets["project"]["id"],
            "case_ids": [assets["case"]["id"]],
            "environment_code": "env_does_not_exist",
        },
        headers={**assets["headers"], "Idempotency-Key": secrets.token_hex(12)},
    )
    assert res.status_code == 400, res.json
    assert res.json["code"] == "ENVIRONMENT_UNKNOWN", "写错环境名要在建任务时就拒绝"


def test_task_rejects_environment_of_another_project(client, assets, registered_env):
    pid = assets["project"]["id"]
    _ensure_steps(assets)
    other = assets["call"]("POST", "/projects", {"name": "other project"}, 201)
    code = registered_env(project_id=other["id"])
    res = client.post(
        "/api/v1/tasks",
        json={"project_id": pid, "case_ids": [assets["case"]["id"]], "environment_code": code},
        headers={**assets["headers"], "Idempotency-Key": secrets.token_hex(12)},
    )
    assert res.status_code == 400, res.json
    assert res.json["code"] == "ENVIRONMENT_NOT_IN_PROJECT"


def test_task_rejects_broken_environment(client, assets, registered_env):
    pid = assets["project"]["id"]
    _ensure_steps(assets)
    code = registered_env(project_id=pid, status="BROKEN")
    res = client.post(
        "/api/v1/tasks",
        json={"project_id": pid, "case_ids": [assets["case"]["id"]], "environment_code": code},
        headers={**assets["headers"], "Idempotency-Key": secrets.token_hex(12)},
    )
    assert res.status_code == 409, res.json
    assert res.json["code"] == "ENVIRONMENT_BROKEN"


def test_acquire_without_env_code_keeps_legacy_selection(app, registered_env):
    """不指定 environment_code 时行为必须与改动前一致：按 id 顺序取第一台 FREE。

    这条是硬要求——`environment_code` 只是**可选**的钉住开关，旧调用（调度器、脚本、
    所有历史用例）不许因此变成"必须指定环境"，也不许改变"取哪一台"的规则。
    """
    from platform_app import env_service

    first = registered_env()
    registered_env()
    with app.app_context():
        lease_id = env_service.acquire(
            snapshot="snapshot_test", purpose="TEST",
            restore_fn=lambda env, snap: {"total_ms": 1}, health_fn=lambda env: True,
        )
        assert db_env_code(db_lease(lease_id).environment_id) == first


def test_acquire_pinned_env_only_takes_that_one(app, registered_env):
    """指定环境时只认那一台：比它 id 更小的 FREE 环境不会被抢走。"""
    from platform_app import env_service

    first = registered_env()
    target = registered_env()
    with app.app_context():
        lease_id = env_service.acquire(
            snapshot="snapshot_test", purpose="TEST", env_code=target,
            restore_fn=lambda env, snap: {"total_ms": 1}, health_fn=lambda env: True,
        )
        lease = db_lease(lease_id)
        assert db_env_code(lease.environment_id) == target, f"先注册的 {first} 不该被绕过"


def test_acquire_pinned_env_busy_fails_instead_of_switching(app, registered_env):
    from platform_app import env_service

    registered_env()  # 一台 FREE 的邻居：不许被"顶替"
    busy = registered_env(status="LEASED")
    with app.app_context():
        with pytest.raises(RuntimeError) as excinfo:
            env_service.acquire(
                snapshot="snapshot_test", purpose="TEST", env_code=busy,
                restore_fn=lambda env, snap: {"total_ms": 1}, health_fn=lambda env: True,
            )
    assert "ENV_UNAVAILABLE" in str(excinfo.value)
    assert busy in str(excinfo.value)


def db_lease(lease_id):
    from platform_app.models import EnvironmentLease, db

    return db.session.get(EnvironmentLease, lease_id)


def db_env_code(environment_id):
    from platform_app.models import Environment, db

    return db.session.get(Environment, environment_id).code

