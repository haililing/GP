"""定时回归：任意间隔、绝不重叠、随时可手动触发。

核心约束只有一条：**第一次跑完之前，第二次绝对进不来**。
它同时被两层保证——Worker 只在空闲时看计划表（结构），
`regression_run.open_slot` 的唯一索引（数据库）。后者是死的那一层，所以重点测它。
"""

from datetime import timedelta

import pytest
from test_mvp2 import setup_case

from platform_app import schedules
from platform_app.errors import AppError
from platform_app.models import RegressionRun, RegressionSchedule, Task, User, db


@pytest.fixture(autouse=True)
def clean_schedules(app):
    """`tick()` 是全局扫描（Worker 就该全局），所以测试之间必须清干净，
    否则上一个用例留下的"已到期"计划会被下一个用例顺手捡走。"""
    with app.app_context():
        db.session.execute(db.delete(RegressionRun))
        db.session.execute(db.delete(RegressionSchedule))
        db.session.commit()
    yield


@pytest.fixture
def ready(app, assets):
    """一条真用例 + 一个能提交的任务环境。"""
    assets["call"](
        "PATCH",
        f"/pages/{assets['page']['id']}",
        {"name": "Fixture", "page_key": "sched.page", "purpose": "", "path": "/", "enabled": True},
    )
    setup_case(assets, [{"keyword_code": "OPEN_PAGE", "params": {"page": "sched.page"}}])
    return assets


def make_schedule(ready, interval=30, enabled=True):
    return ready["call"](
        "POST",
        f"/projects/{ready['project']['id']}/schedules",
        {
            "name": "每 30 秒",
            "case_ids": [ready["case"]["id"]],
            "viewports": ["1440x900"],
            "interval_seconds": interval,
            "enabled": enabled,
        },
        201,
    )


def due_now(app, schedule_id, offset=1):
    with app.app_context():
        row = db.session.get(RegressionSchedule, schedule_id)
        row.next_run_at = schedules.db_now() - timedelta(seconds=offset)
        db.session.commit()


def test_interval_bounds(app, ready):
    res = ready["call"](
        "POST",
        f"/projects/{ready['project']['id']}/schedules",
        {"name": "太快", "case_ids": [ready["case"]["id"]], "interval_seconds": 3},
        400,
    )
    assert "fields" in res
    with app.app_context():
        with pytest.raises(AppError):
            schedules.normalize_interval("abc")


def test_not_due_does_not_fire(app, ready):
    row = make_schedule(ready, interval=3600)
    with app.app_context():
        assert schedules.tick() == []
        assert db.session.get(RegressionSchedule, row["id"]).last_task_id is None


def test_schedule_stops_when_creator_becomes_administrator(app, ready):
    row = make_schedule(ready)
    due_now(app, row["id"])
    with app.app_context():
        schedule = db.session.get(RegressionSchedule, row["id"])
        db.session.get(User, schedule.created_by).role = "admin"
        db.session.commit()
        assert schedules.tick() == []
        assert schedule.enabled is False
        assert schedule.last_task_id is None


def test_manual_run_credits_tester_and_edit_adopts_legacy_schedule(app, ready, actors):
    row = make_schedule(ready)
    with app.app_context():
        schedule = db.session.get(RegressionSchedule, row["id"])
        schedule.created_by = actors["admin"]["id"]
        db.session.commit()

    result = ready["call"]("POST", f"/schedules/{row['id']}/run-now", {}, 202)
    task = ready["call"]("GET", f"/tasks/{result['task_id']}")
    assert task["created_by"] == actors["tester"]["id"]
    ready["call"]("PATCH", f"/schedules/{row['id']}", {"enabled": True})
    with app.app_context():
        assert db.session.get(RegressionSchedule, row["id"]).created_by == actors["tester"]["id"]


def test_due_fires_once_then_skips_while_running(app, ready):
    row = make_schedule(ready, interval=30)
    due_now(app, row["id"])
    with app.app_context():
        fired = schedules.tick()
        assert len(fired) == 1
        task_id = fired[0].task_id
        assert db.session.get(Task, task_id).status == "QUEUED"

        after = db.session.get(RegressionSchedule, row["id"])
        assert after.last_task_id == task_id
        assert after.next_run_at > schedules.db_now()

        # 槽位被占着：再到期也只跳过，不排队
        after.next_run_at = schedules.db_now() - timedelta(seconds=1)
        db.session.commit()
        assert schedules.tick() == []
        assert db.session.get(RegressionSchedule, row["id"]).skipped_count == 1


def test_second_run_is_structurally_blocked(app, ready):
    """第一次没跑完，第二次连绕过 tick 直接 fire 都进不来。"""
    row = make_schedule(ready, interval=10)
    with app.app_context():
        first = schedules.fire(row["id"])
        assert first is not None
        db.session.commit()

        assert schedules.fire(row["id"]) is None
        assert schedules.fire(row["id"]) is None
        assert db.session.scalar(db.select(db.func.count()).select_from(RegressionRun)) == 1

        with pytest.raises(AppError) as error:
            schedules.run_now(row["id"])
        assert error.value.code == "REGRESSION_BUSY"


def test_close_run_releases_the_slot(app, ready):
    row = make_schedule(ready, interval=10)
    with app.app_context():
        first = schedules.fire(row["id"])
        db.session.commit()
        assert schedules.close_run(first.task_id, "COMPLETED") is not None
        db.session.commit()

        second = schedules.fire(row["id"])
        assert second is not None and second.id != first.id
        db.session.commit()
        assert db.session.scalar(db.select(db.func.count()).select_from(RegressionRun)) == 2


def test_slot_is_unique_at_the_database_level(app, ready):
    """不靠应用层判断：两行 open 同时插入，第二个必须被数据库拒绝。"""
    from sqlalchemy.exc import IntegrityError

    row = make_schedule(ready, interval=10)
    with app.app_context():
        db.session.add(
            RegressionRun(
                schedule_id=row["id"], status="QUEUED", fired_at=schedules.db_now(), open_slot=row["id"]
            )
        )
        db.session.commit()
        db.session.add(
            RegressionRun(
                schedule_id=row["id"], status="QUEUED", fired_at=schedules.db_now(), open_slot=row["id"]
            )
        )
        with pytest.raises(IntegrityError):
            db.session.commit()
        db.session.rollback()


def test_disabled_schedule_never_fires(app, ready):
    row = make_schedule(ready, interval=10, enabled=False)
    due_now(app, row["id"], offset=5)
    with app.app_context():
        assert schedules.tick() == []


def test_enable_after_long_pause_reschedules_from_now(app, ready):
    row = make_schedule(ready, interval=60, enabled=False)
    due_now(app, row["id"], offset=3 * 3600)
    with app.app_context():
        schedules.update(row["id"], {"enabled": True})
        db.session.commit()
        fresh = db.session.get(RegressionSchedule, row["id"])
        assert fresh.next_run_at > schedules.db_now()
        assert fresh.skipped_count == 0


def test_describe_reports_running_state(app, ready):
    row = make_schedule(ready, interval=10)
    with app.app_context():
        first = schedules.fire(row["id"])
        db.session.commit()
        payload = schedules.describe(db.session.get(RegressionSchedule, row["id"]))
        assert payload["running"]["task_id"] == first.task_id
        assert payload["running"]["trigger"] == "SCHEDULED"
        assert payload["last_status"] == "QUEUED"


def test_stale_slot_is_recovered(app, ready):
    """Worker 崩在"任务收尾"和"释放槽位"之间：槽位残留，计划会永久卡死。
    tick 必须先把这种残留收回来，否则计划看起来一切正常却再也不跑。"""
    row = make_schedule(ready, interval=10)
    with app.app_context():
        run = schedules.fire(row["id"])
        db.session.commit()
        task_id = run.task_id
        # 模拟：任务已经完成，但槽位没被释放
        task = db.session.get(Task, task_id)
        task.status = "COMPLETED"
        db.session.commit()
        assert schedules.open_run(row["id"]) is not None

        assert schedules.recover_stale() == 1
        db.session.commit()
        assert schedules.open_run(row["id"]) is None
        # 回收之后立刻可以再排
        assert schedules.fire(row["id"]) is not None
        db.session.commit()


def test_empty_schedule_is_skipped_not_queued(app, ready):
    with app.app_context():
        owner = db.session.scalar(db.select(User).limit(1))
        row = RegressionSchedule(
            project_id=ready["project"]["id"],
            name="空计划",
            case_ids=[],
            viewports=["1440x900"],
            interval_seconds=10,
            enabled=True,
            next_run_at=schedules.db_now(),
            created_by=owner.id,
        )
        db.session.add(row)
        db.session.commit()
        assert schedules.tick() == []
        assert db.session.get(RegressionSchedule, row.id).last_task_id is None


def test_api_lists_and_deletes(app, ready):
    row = make_schedule(ready, interval=120)
    listing = ready["call"]("GET", f"/projects/{ready['project']['id']}/schedules")
    assert [item["id"] for item in listing["items"]] == [row["id"]]
    assert listing["items"][0]["interval_seconds"] == 120

    ready["call"]("PATCH", f"/schedules/{row['id']}", {"interval_seconds": 300, "enabled": False})
    assert ready["call"]("GET", f"/projects/{ready['project']['id']}/schedules")["items"][0][
        "interval_seconds"
    ] == 300

    ready["call"]("DELETE", f"/schedules/{row['id']}")
    assert ready["call"]("GET", f"/projects/{ready['project']['id']}/schedules")["items"] == []
