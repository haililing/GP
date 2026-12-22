"""`cleanup` 接进执行链：自动触发、默认关、失败不改结论。

这一层测的不是"能删对"（`DELETE ... WHERE` 本身就保证），而是三条会让人误判的边界：

1. **不写 `auto` 就什么都不发生**——自动删数据是平台唯一不可逆的自动化动作；
2. **没写规则也不发生**——开了开关但没声明谓词，等于没有清理对象；
3. **清理失败不许把任务改红**——清不掉是平台的问题，不是被测系统的问题。
   并进 `failed` 会出现"用例全绿但任务 FAILED"，排查时第一反应会怀疑被测系统。

`cleanup.run` 在这里被替换成假函数：真连库只证明 MySQL 会删行，证明不了"什么时候该调它"。
真链路由 `scripts/dev/probe_cleanup_auto.py` 在测试库的临时表上跑。

还有一条与本轮 PF-DB 相关的边界：**清理必须清任务自己写过的那个库**。库名按任务当前未释放
租约解析（和 Engine 的库步骤同一个绑定）；没有租约就明确失败，绝不拿项目 profile 里冻结的库名
去删——那等于去另一台环境删同名标识的东西。
"""

import secrets

import pytest

from platform_app import cleanup, env_service
from platform_app.models import Environment, EnvironmentLease, db
from platform_app.task_service import claim
from platform_app.worker.runtime import Worker
from test_queue import queued


def _profile(call, pid, **extra):
    payload = {"variant_code": "DEFAULT", "org_depth": 2, "capabilities": []}
    payload.update(extra)
    return call("PUT", f"/projects/{pid}/profile", payload)


def _datasource(call, pid, name):
    """建一个凭据 + 声明数据源。真连库不会发生（run 被打桩），但配置解析要走过。"""
    call("POST", f"/projects/{pid}/secrets", {"name": name, "value": secrets.token_urlsafe(16)}, 201)
    return {
        "enabled": True,
        "host": "127.0.0.1",
        "port": 3306,
        "database": "gp_webautotest_test",
        "user": "root",
        "secret_name": name,
    }


@pytest.fixture
def leased_env(app):
    """给任务挂一条未释放租约（真实环境池里 acquire 干的就是这件事）。

    `db_name` 故意不是 `ry_asset_env_a`：自动清理若还按项目 profile 的冻结库名走，
    这条用例就会把"删错库"暴露出来。用完连环境一起删掉，免得污染同一个测试库里的其它用例。
    """
    created = []

    def make(task_id, db_name="ry_asset_env_b"):
        with app.app_context():
            env = env_service.register_environment(
                "t_cleanup_" + secrets.token_hex(4), db_name, 9,
                "http://127.0.0.1:1", "http://127.0.0.1:2", r"D:\tmp\uploads_test", "snapshot_test",
            )
            lease = EnvironmentLease(
                environment_id=env.id, task_id=task_id, purpose="TASK",
                snapshot_code="snapshot_test", result="OK",
            )
            db.session.add(lease)
            db.session.commit()
            created.append((env.id, lease.id))
            return env.id, lease.id

    yield make
    with app.app_context():
        for env_id, lease_id in created:
            db.session.execute(db.delete(EnvironmentLease).where(EnvironmentLease.id == lease_id))
            db.session.execute(db.delete(Environment).where(Environment.id == env_id))
        db.session.commit()


def test_auto_is_off_unless_explicitly_declared():
    conf = cleanup.config_of(
        {
            "tables": ["asset_device"],
            "rules": [{"table": "asset_device", "where": "asset_code like 'PH2_%'"}],
        }
    )
    assert conf["auto"] is False
    assert conf["tables"] == ["asset_device"]
    assert conf["rules"] == [{"table": "asset_device", "where": "asset_code like 'PH2_%'"}]


def test_rules_without_where_are_dropped_early():
    """半条规则（只有表名）不许在收尾时才炸——不是清理对象，直接不收。"""
    conf = cleanup.config_of({"tables": ["asset_device"], "auto": True, "rules": [{"table": "asset_device"}]})
    assert conf["rules"] == []


def _finalize(app, task_id, monkeypatch, worker_id="cleaner"):
    with app.app_context():
        assert claim(worker_id) == task_id
        worker = Worker(app)
        worker.worker_id = worker_id
        worker.finalize(task_id, "COMPLETED")


def test_auto_cleanup_writes_result_and_keeps_task_green(app, assets, monkeypatch, leased_env):
    pid = assets["project"]["id"]
    datasource = _datasource(assets["call"], pid, "cleanup-auto")
    _profile(
        assets["call"],
        pid,
        cleanup={
            "tables": ["asset_device"],
            "max_rows": 50,
            "auto": True,
            "rules": [{"table": "asset_device", "where": "asset_code like 'PH2_%'"}],
        },
        datasource=datasource,
    )
    seen = {}

    def fake_run(config, password, rules, allowed, dry_run=True, max_rows=None):
        seen.update({"dry_run": dry_run, "rules": rules, "allowed": allowed,
                     "max_rows": max_rows, "config": dict(config)})
        return {
            "dry_run": dry_run,
            "results": [{"table": "asset_device", "where": rules[0]["where"], "matched": 3, "deleted": 3}],
            "database_before": config["database"],
            "database_after": config["database"],
        }

    monkeypatch.setattr("platform_app.cleanup.run", fake_run)
    task = queued(assets)
    leased_env(task["id"])
    _finalize(app, task["id"], monkeypatch)

    assert seen["dry_run"] is False, "自动清理必须是真删，不是 dry_run"
    assert seen["allowed"] == ["asset_device"]
    assert seen["max_rows"] == 50
    # 清理落在租用环境的库上，而不是项目 profile 里冻结的 gp_webautotest_test
    assert seen["config"]["database"] == "ry_asset_env_b"
    assert seen["config"]["host"] == "127.0.0.1", "只换库名，连接参数仍来自项目数据源"
    detail = assets["call"]("GET", f"/tasks/{task['id']}")
    assert detail["status"] == "COMPLETED"
    assert detail["cleanup"]["status"] == "APPLIED"
    assert detail["cleanup"]["deleted"] == 3
    assert detail["cleanup"]["db_name"] == "ry_asset_env_b"
    assert detail["cleanup"]["env_code"].startswith("t_cleanup_")
    assert detail["cleanup"]["database_before"] == "ry_asset_env_b"
    assert detail["cleanup"]["database_after"] == "ry_asset_env_b"


def test_auto_cleanup_without_lease_fails_explicitly(app, assets, monkeypatch):
    """没有租约 = 不知道该清哪个库：明确失败，不拿冻结库名兜底。"""
    pid = assets["project"]["id"]
    datasource = _datasource(assets["call"], pid, "cleanup-no-lease")
    _profile(
        assets["call"],
        pid,
        cleanup={
            "tables": ["asset_device"],
            "auto": True,
            "rules": [{"table": "asset_device", "where": "asset_code like 'PH2_%'"}],
        },
        datasource=datasource,
    )
    monkeypatch.setattr("platform_app.cleanup.run", lambda *a, **k: pytest.fail("没有租约不该连库"))
    task = queued(assets)
    _finalize(app, task["id"], monkeypatch)

    detail = assets["call"]("GET", f"/tasks/{task['id']}")
    assert detail["status"] == "COMPLETED", "清理失败不许把任务改红"
    assert detail["cleanup"]["status"] == "FAILED"
    assert detail["cleanup"]["code"] == "DATASOURCE_ENV_UNMAPPED"


def test_auto_cleanup_failure_never_flips_the_task(app, assets, monkeypatch, leased_env):
    pid = assets["project"]["id"]
    datasource = _datasource(assets["call"], pid, "cleanup-fail")
    _profile(
        assets["call"],
        pid,
        cleanup={
            "tables": ["asset_device"],
            "auto": True,
            "rules": [{"table": "asset_device", "where": "1=1"}],
        },
        datasource=datasource,
    )

    def boom(*args, **kwargs):
        raise cleanup.CleanupError("CLEANUP_NO_LITERAL", "清理条件必须锚定到一个字面量标识")

    monkeypatch.setattr("platform_app.cleanup.run", boom)
    task = queued(assets)
    leased_env(task["id"])
    _finalize(app, task["id"], monkeypatch)

    detail = assets["call"]("GET", f"/tasks/{task['id']}")
    assert detail["status"] == "COMPLETED", "清理失败把任务改红 = 让人去怀疑被测系统"
    assert detail["cleanup"]["status"] == "FAILED"
    assert detail["cleanup"]["code"] == "CLEANUP_NO_LITERAL"
    assert detail["cleanup"]["db_name"] == "ry_asset_env_b", "失败结果也要说清原本要清哪个库"


def test_auto_off_leaves_no_cleanup_field(app, assets, monkeypatch):
    pid = assets["project"]["id"]
    _profile(assets["call"], pid, cleanup={"tables": ["asset_device"]})
    monkeypatch.setattr("platform_app.cleanup.run", lambda *a, **k: pytest.fail("不该被调用"))
    task = queued(assets)
    _finalize(app, task["id"], monkeypatch)
    detail = assets["call"]("GET", f"/tasks/{task['id']}")
    assert detail["status"] == "COMPLETED"
    assert detail.get("cleanup") is None


def test_auto_on_without_declared_tables_is_reported_not_silent(app, assets, monkeypatch):
    """auto 开了但没声明表：报 CLEANUP_NO_TABLES，而不是"悄悄什么都没做"。"""
    pid = assets["project"]["id"]
    _profile(
        assets["call"],
        pid,
        cleanup={"auto": True, "rules": [{"table": "asset_device", "where": "asset_code like 'PH2_%'"}]},
    )
    task = queued(assets)
    _finalize(app, task["id"], monkeypatch)
    detail = assets["call"]("GET", f"/tasks/{task['id']}")
    assert detail["status"] == "COMPLETED"
    assert detail["cleanup"]["status"] == "FAILED"
    assert detail["cleanup"]["code"] == "CLEANUP_NO_TABLES"

