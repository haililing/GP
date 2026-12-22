"""P5：环境注册、租约、归还与孤儿回收。"""

import secrets

import pytest

from platform_app import env_service
from platform_app.models import Environment, EnvironmentLease, db


def fake_restore(env, snapshot):
    return {"total_ms": 12, "fingerprint": "fp-" + env.code}


@pytest.fixture
def envs(app):
    codes = []
    with app.app_context():
        for status in ("FREE", "FREE"):
            code = "t_" + secrets.token_hex(4)
            env = env_service.register_environment(
                code, "db_" + code, 9, "http://127.0.0.1:1", "http://127.0.0.1:2",
                r"D:\tmp\uploads", "snapshot_test",
            )
            codes.append(env.code)
        yield codes
        for code in codes:
            row = db.session.scalar(db.select(Environment).where(Environment.code == code))
            if row:
                db.session.execute(
                    db.delete(EnvironmentLease).where(EnvironmentLease.environment_id == row.id)
                )
        db.session.commit()
        for code in codes:
            db.session.execute(db.delete(Environment).where(Environment.code == code))
        db.session.commit()


def test_acquire_marks_leased_and_release_frees(envs, app):
    with app.app_context():
        lease_id = env_service.acquire(
            snapshot="snapshot_test", purpose="TEST",
            restore_fn=fake_restore, health_fn=lambda env: True,
        )
        lease = db.session.get(EnvironmentLease, lease_id)
        env = db.session.get(Environment, lease.environment_id)
        assert env.status == env_service.LEASED
        assert lease.result == "OK"
        assert lease.restore_ms == 12

        assert env_service.release(lease_id, restore_fn=fake_restore) is True
        db.session.refresh(env)
        db.session.refresh(lease)
        assert env.status == env_service.FREE
        assert lease.released_at is not None


@pytest.mark.parametrize(("orphan", "result", "code"), [
    (False, "RELEASE_FAILED", "RELEASE_RESTORE_FAILED"),
    (True, "ORPHAN_FAILED", "ORPHAN_RESTORE_FAILED"),
])
def test_release_failure_records_closed_broken_lease(envs, app, orphan, result, code):
    def broken(env, snapshot):
        raise RuntimeError("release restore failed")

    with app.app_context():
        lease_id = env_service.acquire(
            snapshot="snapshot_test", purpose="TEST",
            restore_fn=fake_restore, health_fn=lambda env: True,
        )
        if orphan:
            assert lease_id in env_service.sweep(restore_fn=broken)
        else:
            assert env_service.release(lease_id, restore_fn=broken) is True
        lease = db.session.get(EnvironmentLease, lease_id)
        assert lease.released_at is not None
        assert lease.result == result
        assert lease.detail["code"] == code
        assert lease.detail["error"] == "release restore failed"
        assert db.session.get(Environment, lease.environment_id).status == env_service.BROKEN


def test_restore_failure_marks_broken(envs, app):
    def broken(env, snapshot):
        raise RuntimeError("restore boom")

    with app.app_context():
        with pytest.raises(RuntimeError):
            env_service.acquire(
                snapshot="snapshot_test", restore_fn=broken, health_fn=lambda env: True
            )
        broken_env = db.session.scalar(
            db.select(Environment).where(Environment.status == env_service.BROKEN)
        )
        assert broken_env is not None
        lease = db.session.scalar(
            db.select(EnvironmentLease)
            .where(EnvironmentLease.environment_id == broken_env.id)
            .order_by(EnvironmentLease.id.desc())
        )
        assert lease.result == "RESTORE_FAILED"


def test_health_failure_marks_broken(envs, app):
    with app.app_context():
        with pytest.raises(RuntimeError):
            env_service.acquire(
                snapshot="snapshot_test", restore_fn=fake_restore, health_fn=lambda env: False
            )
        lease = db.session.scalar(
            db.select(EnvironmentLease).order_by(EnvironmentLease.id.desc())
        )
        assert lease.result == "HEALTH_FAILED"


def test_sweep_recovers_orphan_lease(envs, app):
    with app.app_context():
        lease_id = env_service.acquire(
            snapshot="snapshot_test", restore_fn=fake_restore, health_fn=lambda env: True
        )
        recovered = env_service.sweep(restore_fn=fake_restore)
        assert lease_id in recovered
        lease = db.session.get(EnvironmentLease, lease_id)
        env = db.session.get(Environment, lease.environment_id)
        assert lease.result == "ORPHAN_RECOVERED"
        assert env.status == env_service.FREE

