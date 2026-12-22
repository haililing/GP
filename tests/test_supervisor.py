"""Worker 看护：判定、冷却、留痕与"不杀卡住的 Worker"。

看护的价值不在"会重启"，而在**把死变成一条记录**：什么时候死的、死了几次、恢复了多久。
所以这里的断言全部落在 `RunLog` 与返回值上，而不是"spawn 有没有被调用"这一件事。
"""

import os
from datetime import datetime, timedelta

import pytest

from platform_app import supervisor as sup
from platform_app.models import RunLog, WorkerStatus, db
from platform_app.proclock import ProcessLock

BASE = datetime(2026, 12, 4, 8, 0, 0)


class Clock:
    def __init__(self):
        self.t = BASE

    def __call__(self):
        return self.t

    def advance(self, seconds):
        self.t = self.t + timedelta(seconds=seconds)


@pytest.fixture
def clock(monkeypatch):
    c = Clock()
    monkeypatch.setattr(sup, "now", c)
    return c


@pytest.fixture
def clean(app):
    with app.app_context():
        db.session.execute(db.delete(WorkerStatus))
        db.session.execute(db.delete(RunLog).where(RunLog.source == "SUPERVISOR"))
        db.session.commit()
    yield
    with app.app_context():
        db.session.execute(db.delete(WorkerStatus))
        db.session.execute(db.delete(RunLog).where(RunLog.source == "SUPERVISOR"))
        db.session.commit()


def heartbeat(app, age_s, clock, pid=4242, worker_id="w-1"):
    """写一条心跳：`age_s` 秒之前。相对**假时钟**，否则时钟一推进就变成陈旧心跳。"""
    with app.app_context():
        db.session.execute(db.delete(WorkerStatus))
        db.session.add(
            WorkerStatus(
                id=1,
                worker_id=worker_id,
                pid=pid,
                last_heartbeat=clock.t - timedelta(seconds=age_s),
            )
        )
        db.session.commit()


class Spawner:
    def __init__(self):
        self.calls = 0
        self.pid = 9001

    def __call__(self):
        self.calls += 1
        return type("P", (), {"pid": self.pid})()


def build(app, pid_alive=lambda pid: False, spawn=None, strikes=2, cooldown_s=60):
    return sup.Supervisor(app, strikes=strikes, cooldown_s=cooldown_s, spawn=spawn or Spawner(), pid_alive=pid_alive)


def events(app):
    with app.app_context():
        return [
            row.event
            for row in db.session.scalars(
                db.select(RunLog).where(RunLog.source == "SUPERVISOR").order_by(RunLog.id)
            )
        ]


def test_alive_heartbeat_does_nothing(app, clock, clean):
    heartbeat(app, age_s=5, clock=clock)
    spawner = Spawner()
    s = build(app, spawn=spawner)
    with app.app_context():
        assert s.tick()["action"] == "ALIVE"
    assert spawner.calls == 0
    assert events(app) == []


def test_dead_worker_restarts_after_strikes_and_leaves_trace(app, clock, clean):
    heartbeat(app, age_s=120, clock=clock)
    spawner = Spawner()
    s = build(app, spawn=spawner, strikes=2)

    with app.app_context():
        assert s.tick()["action"] == "MISS"  # 第一次不下判断
        assert spawner.calls == 0
        result = s.tick()
    assert result["action"] == "RESTART"
    assert result["pid"] == spawner.pid
    assert spawner.calls == 1
    assert events(app) == ["WORKER_LOST", "WORKER_RESTARTED"]


def test_cooldown_blocks_restart_storm(app, clock, clean):
    heartbeat(app, age_s=120, clock=clock)
    spawner = Spawner()
    s = build(app, spawn=spawner, strikes=1, cooldown_s=60)
    with app.app_context():
        assert s.tick()["action"] == "RESTART"
        clock.advance(10)
        second = s.tick()
    assert second["action"] == "COOLDOWN"
    assert spawner.calls == 1
    with app.app_context():
        clock.advance(60)
        third = s.tick()
    assert third["action"] == "RESTART"
    assert spawner.calls == 2


def test_hung_worker_is_reported_but_never_killed(app, clock, clean):
    """进程还在、心跳停了 = 可能在跑任务。看护只记一次，不动手。"""
    heartbeat(app, age_s=300, clock=clock, pid=777)
    spawner = Spawner()
    s = build(app, spawn=spawner, pid_alive=lambda pid: True, strikes=1)
    with app.app_context():
        first = s.tick()
        second = s.tick()
    assert first["action"] == "HUNG" and first["pid"] == 777
    assert second["action"] == "HUNG"
    assert spawner.calls == 0
    assert events(app) == ["WORKER_HUNG"]  # 同一次故障只记一条


def test_recovery_records_downtime_and_resets(app, clock, clean):
    heartbeat(app, age_s=120, clock=clock)
    spawner = Spawner()
    s = build(app, spawn=spawner, strikes=1)
    with app.app_context():
        s.tick()  # RESTART
        clock.advance(45)
        heartbeat(app, age_s=1, clock=clock)  # 新 Worker 的心跳
        result = s.tick()
    assert result["action"] == "ALIVE"
    assert result["downtime_s"] == pytest.approx(45, abs=1)
    assert events(app)[-1] == "WORKER_RECOVERED"
    assert s.misses == 0 and s.outage_since is None


def test_missing_status_row_counts_as_dead(app, clock, clean):
    """Worker 崩在"写心跳"之前，或者 finally 里删掉了行：没有行就得当成死了。"""
    spawner = Spawner()
    s = build(app, spawn=spawner, strikes=1)
    with app.app_context():
        assert s.tick()["action"] == "RESTART"
    assert spawner.calls == 1


def test_pid_alive_never_uses_os_kill_on_windows():
    """Windows 的 os.kill(pid, 0) 是 TerminateProcess——用它探活会直接把人杀了。"""
    assert sup._pid_alive(os.getpid()) is True
    assert sup._pid_alive(0) is False
    assert sup._pid_alive(None) is False


def test_single_supervisor_instance(tmp_path):
    path = tmp_path / "supervisor.lock"
    with ProcessLock(path):
        with pytest.raises(RuntimeError):
            with ProcessLock(path):
                pass
