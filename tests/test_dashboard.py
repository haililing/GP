"""看板聚合：缺陷趋势与回归稳定性。

这两块的数字都要能倒推出来，所以测试用构造数据把每个口径钉死：
中位闭环时长、连续通过轮次、重叠次数（正常必须恒为 0）。
"""

import uuid
from datetime import timedelta

import pytest

from platform_app import dashboard, defects, findings
from platform_app.models import (
    Finding,
    Project,
    RegressionRun,
    RegressionSchedule,
    Task,
    TestCase,
    User,
    db,
)
from test_findings import item, make_run


@pytest.fixture(autouse=True)
def clean(app):
    with app.app_context():
        db.session.execute(db.delete(RegressionRun))
        db.session.execute(db.delete(RegressionSchedule))
        db.session.commit()
    yield


@pytest.fixture
def setup(app):
    with app.app_context():
        owner = db.session.scalar(db.select(User).limit(1))
        project = Project(owner_id=owner.id, name="dashboard verification")
        db.session.add(project)
        db.session.flush()
        case = TestCase(project_id=project.id, name="dash case")
        db.session.add(case)
        db.session.commit()
        return {"user": owner.id, "project": project.id, "case": case.id}


def test_empty_project_has_null_scores(app, setup):
    with app.app_context():
        data = dashboard.project_dashboard(setup["project"], days=30)
    assert data["defects"]["total"] == 0
    assert data["defects"]["median_verify_hours"] is None
    assert data["stability"]["runs"] == 0
    assert data["stability"]["pass_rate"] is None
    assert data["stability"]["overlaps"] == 0
    assert all(value is None for value in data["scores"].values())


def test_defect_trend_counts_created_and_verified(app, setup):
    task_id, cr_id = make_run(app, setup["project"], setup["case"])
    with app.app_context():
        findings.record(task_id, setup["project"], setup["case"], cr_id, [item()])
        findings.finalize_quality(task_id)
        finding = db.session.scalar(db.select(Finding).where(Finding.task_id == task_id))
        defect = defects.create_from_finding(setup["user"], setup["project"], finding.id)
        db.session.commit()
        for status in ("CONFIRMED", "FIXING", "FIXED"):
            defects.transition(defect.id, status)
        db.session.flush()
        # 直接给它一个"已验证"，模拟回归跑过
        defect.status = "VERIFIED"
        defect.verified_at = defects.db_now() + timedelta(hours=3)
        defect.verified_task_id = task_id
        db.session.commit()

        data = dashboard.project_dashboard(setup["project"], days=30)
    block = data["defects"]
    assert block["total"] == 1
    assert block["verified"] == 1
    assert block["open"] == 0
    assert block["by_status"]["VERIFIED"] == 1
    # 中位闭环时长 = 3 小时
    assert block["median_verify_hours"] == pytest.approx(3.0, abs=0.1)
    assert block["trend"], "趋势不能为空"


def test_open_defects_are_counted_as_open(app, setup):
    task_id, cr_id = make_run(app, setup["project"], setup["case"])
    with app.app_context():
        findings.record(task_id, setup["project"], setup["case"], cr_id, [item()])
        findings.finalize_quality(task_id)
        finding = db.session.scalar(db.select(Finding).where(Finding.task_id == task_id))
        defects.create_from_finding(setup["user"], setup["project"], finding.id)
        db.session.commit()
        data = dashboard.project_dashboard(setup["project"], days=30)
    assert data["defects"]["open"] == 1
    assert data["defects"]["by_status"]["NEW"] == 1


def make_schedule(app, setup, interval=60):
    with app.app_context():
        row = RegressionSchedule(
            project_id=setup["project"],
            name="稳定性",
            case_ids=[setup["case"]],
            viewports=["1440x900"],
            interval_seconds=interval,
            enabled=True,
            next_run_at=dashboard.db.session.scalar(db.select(db.func.utc_timestamp(6))),
            created_by=setup["user"],
        )
        db.session.add(row)
        db.session.commit()
        return row.id


def add_run(app, schedule_id, fired_offset, duration_seconds, status, task_id=None):
    with app.app_context():
        fired = db.session.scalar(db.select(db.func.utc_timestamp(6))) + timedelta(seconds=fired_offset)
        db.session.add(
            RegressionRun(
                schedule_id=schedule_id,
                task_id=task_id,
                status=status,
                fired_at=fired,
                finished_at=None if duration_seconds is None else fired + timedelta(seconds=duration_seconds),
                open_slot=None,
            )
        )
        db.session.commit()


def test_overlap_detection_counts_nothing_when_serial(app, setup):
    schedule_id = make_schedule(app, setup)
    add_run(app, schedule_id, -300, 20, "DONE")
    add_run(app, schedule_id, -200, 20, "DONE")
    add_run(app, schedule_id, -100, 20, "DONE")
    with app.app_context():
        data = dashboard.project_dashboard(setup["project"], days=30)
    assert data["stability"]["runs"] == 3
    assert data["stability"]["overlaps"] == 0
    assert data["stability"]["by_status"]["DONE"] == 3
    assert data["stability"]["avg_duration_ms"] == pytest.approx(20_000, abs=100)


def test_overlap_detection_catches_a_regression(app, setup):
    """如果哪天真的重叠了，这个数字必须涨——它就是这套调度的验收指标。"""
    schedule_id = make_schedule(app, setup)
    add_run(app, schedule_id, -300, 60, "DONE")
    add_run(app, schedule_id, -280, 20, "DONE")  # 在上一轮还没结束时开始
    with app.app_context():
        data = dashboard.project_dashboard(setup["project"], days=30)
    assert data["stability"]["overlaps"] == 1


def test_streak_counts_consecutive_passes(app, setup):
    schedule_id = make_schedule(app, setup)
    statuses = ["FAIL", "PASS", "PASS", "PASS"]
    with app.app_context():
        now = db.session.scalar(db.select(db.func.utc_timestamp(6)))
        for index, quality in enumerate(statuses):
            task = Task(
                project_id=setup["project"],
                created_by=setup["user"],
                operation="CREATE_TEST_RUN",
                idempotency_key=uuid.uuid4().hex,
                request_hash="0" * 64,
                case_ids=[],
                status="COMPLETED",
                quality_status=quality,
            )
            db.session.add(task)
            db.session.flush()
            # 同一个事务里插 run，避免外键父行还没提交导致的锁等待
            fired = now - timedelta(seconds=400 - index * 60)
            db.session.add(
                RegressionRun(
                    schedule_id=schedule_id,
                    task_id=task.id,
                    status="DONE",
                    fired_at=fired,
                    finished_at=fired + timedelta(seconds=20),
                    open_slot=None,
                )
            )
            db.session.flush()
        db.session.commit()
        data = dashboard.project_dashboard(setup["project"], days=30)
    assert data["stability"]["current_streak"] == 3
    assert data["stability"]["best_streak"] == 3
    assert data["stability"]["pass_rate"] == pytest.approx(0.75)


def test_open_run_is_reported_not_counted_as_done(app, setup):
    schedule_id = make_schedule(app, setup)
    with app.app_context():
        now = db.session.scalar(db.select(db.func.utc_timestamp(6)))
        db.session.add(
            RegressionRun(
                schedule_id=schedule_id,
                status="QUEUED",
                fired_at=now,
                open_slot=schedule_id,
            )
        )
        db.session.commit()
        data = dashboard.project_dashboard(setup["project"], days=30)
    assert data["stability"]["by_status"]["OPEN"] >= 1
    assert data["stability"]["overlaps"] == 0
