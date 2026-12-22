"""环境池自检与自愈：stuck 判定、手动修复、失败留痕与冷却。

背景：环境一旦 BROKEN 就没有任何自动路径会回来——sweep 只扫未释放租约，acquire 只挑 FREE。
于是一次 restore 失败就让 4 个环境里的 1 个永久消失，界面一切正常、任务全部 ENV_UNAVAILABLE。
这组用例锁的是"能不能救回来、救不回来有没有痕迹"。
"""

import secrets

import pytest

from platform_app import env_service
from platform_app.models import Environment, EnvironmentLease, RunLog, db


def fake_restore(env, snapshot):
    return {"total_ms": 7, "fingerprint": "fp-" + env.code}


@pytest.fixture
def env_row(app):
    """一个可以随意改状态的孤儿环境（没有租约）。

    注意：不在 `with app.app_context()` 里 yield——否则 test client 会复用这个 app context
    与它的 session，`expire_on_commit=False` 会让请求读到测试自己缓存下来的旧 status。
    """
    code = "t_env_" + secrets.token_hex(4)
    with app.app_context():
        env_service.register_environment(
            code,
            "db_" + code,
            9,
            "http://127.0.0.1:1",
            "http://127.0.0.1:2",
            r"D:\tmp\uploads",
            "snapshot_test",
        )
    yield code
    with app.app_context():
        row = db.session.scalar(db.select(Environment).where(Environment.code == code))
        if row:
            db.session.execute(
                db.delete(EnvironmentLease).where(EnvironmentLease.environment_id == row.id)
            )
            db.session.execute(db.delete(Environment).where(Environment.code == code))
        db.session.execute(db.delete(RunLog).where(RunLog.source == "ENV"))
        db.session.commit()


def set_status(app, code, status):
    with app.app_context():
        env = db.session.scalar(db.select(Environment).where(Environment.code == code))
        env.status = status
        db.session.commit()


def lease_it(app, code):
    """造一条未释放租约，模拟"任务正在用这个环境"。"""
    with app.app_context():
        env = db.session.scalar(db.select(Environment).where(Environment.code == code))
        lease = EnvironmentLease(
            environment_id=env.id, snapshot_code=env.snapshot_code, purpose="TEST"
        )
        db.session.add(lease)
        db.session.commit()
        return lease.id


@pytest.fixture
def running_sut(monkeypatch):
    """假装被测系统的两个端口都在监听——恢复只动数据库，与 SUT 是否在跑是两件事。"""
    monkeypatch.setattr(env_service, "sut_reachable", lambda env, timeout=1.0: True)


def test_describe_marks_stuck_only_for_broken_without_lease(env_row, app):
    set_status(app, env_row, env_service.BROKEN)
    with app.app_context():
        row = next(r for r in env_service.status_detail() if r["code"] == env_row)
        assert row["stuck"] is True and row["open_lease"] is None

    lease_id = lease_it(app, env_row)
    with app.app_context():
        row = next(r for r in env_service.status_detail() if r["code"] == env_row)
        assert row["stuck"] is False
        assert row["open_lease"]["id"] == lease_id

    set_status(app, env_row, env_service.FREE)
    with app.app_context():
        assert env_service.stuck_codes() == [] or env_row not in env_service.stuck_codes()


def test_repair_free_environment_is_noop(env_row, app):
    set_status(app, env_row, env_service.FREE)
    with app.app_context():
        result = env_service.repair(env_row)
        assert result["status"] == env_service.FREE
        assert result["restored"] is False


def test_repair_refuses_open_lease(env_row, app):
    set_status(app, env_row, env_service.BROKEN)
    lease_it(app, env_row)
    with app.app_context():
        with pytest.raises(Exception) as caught:
            env_service.repair(env_row)
        assert getattr(caught.value, "code", None) == "ENV_BUSY"
        assert getattr(caught.value, "status", None) == 409


def test_repair_failure_keeps_broken_and_logs(env_row, app, running_sut):
    set_status(app, env_row, env_service.BROKEN)

    def boom(env, snapshot):
        raise RuntimeError("mysqldump 句柄坏了")

    with app.app_context():
        with pytest.raises(Exception) as caught:
            env_service.repair(env_row, restore_fn=boom, health_fn=lambda env: True)
        assert getattr(caught.value, "code", None) == "ENV_REPAIR_FAILED"

        env = db.session.scalar(db.select(Environment).where(Environment.code == env_row))
        assert env.status == env_service.BROKEN

        row = db.session.scalar(
            db.select(RunLog)
            .where(RunLog.source == "ENV", RunLog.event == "ENV_REPAIR_FAILED")
            .order_by(RunLog.id.desc())
        )
        assert row is not None
        assert row.details["environment"] == env_row
        assert "句柄" in row.details["reason"]


def test_auto_repair_cools_down_after_failure(env_row, app, running_sut):
    set_status(app, env_row, env_service.BROKEN)

    def boom(env, snapshot):
        raise RuntimeError("restore boom")

    with app.app_context():
        first = env_service.auto_repair(limit=5, cooldown_s=300, restore_fn=boom)
        assert env_row in first["attempted"]
        assert first["repaired"] == []

        # 冷却期内不再尝试：这一次连 attempted 里都不该有它
        second = env_service.auto_repair(limit=5, cooldown_s=300, restore_fn=boom)
        assert env_row in second["skipped"]
        assert env_row not in second["attempted"]

        # 冷却设为 0 时允许重试
        third = env_service.auto_repair(
            limit=5, cooldown_s=0, restore_fn=fake_restore, health_fn=lambda env: True
        )
        repaired = [item for item in third["repaired"] if item["code"] == env_row]
        assert repaired and repaired[0]["status"] == env_service.FREE


def test_repair_refuses_stopped_sut(env_row, app, monkeypatch):
    """SUT 没起时不做恢复：恢复只动数据库，救不了没起的进程，只会白跑一次 mysqldump。"""
    set_status(app, env_row, env_service.BROKEN)
    monkeypatch.setattr(env_service, "sut_reachable", lambda env, timeout=1.0: False)
    restored = []

    def must_not_run(env, snapshot):
        restored.append(env.code)
        return {"total_ms": 1}

    with app.app_context():
        with pytest.raises(Exception) as caught:
            env_service.repair(env_row, restore_fn=must_not_run)
        assert getattr(caught.value, "code", None) == "ENV_NOT_RUNNING"
        env = db.session.scalar(db.select(Environment).where(Environment.code == env_row))
        assert env.status == env_service.BROKEN
        assert restored == []


def test_auto_repair_skips_stopped_sut_without_spending_attempt(env_row, app, monkeypatch):
    set_status(app, env_row, env_service.BROKEN)
    monkeypatch.setattr(env_service, "sut_reachable", lambda env, timeout=1.0: False)
    with app.app_context():
        result = env_service.auto_repair(limit=1)
        assert env_row in result["not_running"]
        assert result["failed"] == []


def test_environment_pool_is_admin_only(client, auth, env_row):
    assert client.get("/api/v1/environments", headers=auth()).status_code == 403

    res = client.get("/api/v1/environments", headers=auth("admin"))
    assert res.status_code == 200
    data = res.json["data"]
    assert data["total"] == len(data["items"])
    assert any(item["code"] == env_row for item in data["items"])
    assert "stuck" in data and "free" in data


def test_repair_endpoint_restores_broken(client, auth, app, env_row, monkeypatch, running_sut):
    set_status(app, env_row, env_service.BROKEN)
    monkeypatch.setattr(env_service, "default_restore", fake_restore)
    monkeypatch.setattr(env_service, "default_healthcheck", lambda env: True)
    with app.app_context():
        db.session.execute(db.delete(RunLog).where(RunLog.source == "ENV"))
        db.session.commit()

    res = client.post(
        f"/api/v1/environments/{env_row}/repair", json={}, headers=auth("admin")
    )
    assert res.status_code == 200, res.json
    data = res.json["data"]
    assert data["status"] == env_service.FREE
    assert data["previous"] == env_service.BROKEN
    assert data["restored"] is True

    with app.app_context():
        env = db.session.scalar(db.select(Environment).where(Environment.code == env_row))
        assert env.status == env_service.FREE
        assert env.last_ready_at is not None


def test_repair_endpoint_unknown_code(client, auth):
    res = client.post(
        "/api/v1/environments/not_exists/repair", json={}, headers=auth("admin")
    )
    assert res.status_code == 404
    assert res.json["code"] == "NOT_FOUND"
