"""证据保留：截图有寿命，结论没有。

断言落三件事：该删的删了、不该动的没动、留下一条可查的账。
"""

import uuid
from datetime import timedelta

import pytest

from platform_app import retention
from platform_app.models import Artifact, RunLog, Task, db, now

MB = 1024 * 1024


def planned(app, keep_days=30, keep_gb=10, project_id=None):
    with app.app_context():
        return retention.plan(keep_days=keep_days, keep_gb=keep_gb, project_id=project_id)


def applied(app, root, keep_days=30, keep_gb=10, dry_run=False, project_id=None):
    with app.app_context():
        return retention.apply(
            keep_days=keep_days, keep_gb=keep_gb, root=root, dry_run=dry_run, project_id=project_id
        )


def relative_of(app, artifact_id):
    with app.app_context():
        return db.session.get(Artifact, artifact_id).relative_path


@pytest.fixture
def workspace(app, assets, actors, tmp_path):
    """项目 + 可造任务 + 可控年龄的截图。"""
    project_id = assets["project"]["id"]
    user_id = actors["tester"]["id"]
    created = {"tasks": []}

    def task(status="COMPLETED"):
        with app.app_context():
            row = Task(
                project_id=project_id,
                created_by=user_id,
                operation="CREATE_TEST_RUN",
                idempotency_key="k" + uuid.uuid4().hex,
                request_hash="0" * 64,
                status=status,
                case_ids=[],
            )
            db.session.add(row)
            db.session.commit()
            created["tasks"].append(row.id)
            return row.id

    def shot(task_id, days_ago=0, size_bytes=MB, relative=None):
        relative = relative or f"screenshots/{task_id}/{uuid.uuid4().hex}.png"
        target = tmp_path / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(b"x" * size_bytes)
        with app.app_context():
            row = Artifact(
                project_id=project_id,
                task_id=task_id,
                relative_path=relative,
                size_bytes=size_bytes,
                created_at=now() - timedelta(days=days_ago),
            )
            db.session.add(row)
            db.session.commit()
            return row.id

    yield {"task": task, "shot": shot, "root": tmp_path, "project_id": project_id}

    with app.app_context():
        db.session.execute(db.delete(Artifact).where(Artifact.project_id == project_id))
        for task_id in created["tasks"]:
            db.session.execute(db.delete(Task).where(Task.id == task_id))
        db.session.execute(db.delete(RunLog).where(RunLog.source == "RETENTION"))
        db.session.commit()


def test_old_screenshots_are_dropped_and_files_removed(app, workspace):
    tid = workspace["task"]()
    old = workspace["shot"](tid, days_ago=45)

    rows = planned(app, project_id=workspace["project_id"])
    assert [row["id"] for row in rows] == [old]
    assert rows[0]["reason"] == "AGE"

    path = workspace["root"] / rows[0]["relative_path"]
    summary = applied(app, workspace["root"], project_id=workspace["project_id"])
    assert summary["deleted"] == 1 and summary["freed_bytes"] == MB
    assert not path.exists()
    with app.app_context():
        assert db.session.get(Artifact, old) is None
        log = db.session.scalar(
            db.select(RunLog).where(RunLog.source == "RETENTION").order_by(RunLog.id.desc())
        )
        assert log.event == "EVIDENCE_PRUNED" and log.details["deleted"] == 1


def test_recent_screenshots_survive(app, workspace):
    tid = workspace["task"]()
    fresh = workspace["shot"](tid, days_ago=1, size_bytes=1000)
    assert planned(app, project_id=workspace["project_id"]) == []
    assert applied(app, workspace["root"], project_id=workspace["project_id"])["deleted"] == 0
    with app.app_context():
        assert db.session.get(Artifact, fresh) is not None


def test_quota_drops_the_oldest_in_window(app, workspace):
    """总量超预算时从最旧删起——只按时间不按容量，一次矩阵跑满就能把盘填了。"""
    tid = workspace["task"]()
    oldest = workspace["shot"](tid, days_ago=3)
    middle = workspace["shot"](tid, days_ago=2)
    newest = workspace["shot"](tid, days_ago=1)

    budget_gb = 1.5 / 1024  # ≈1.5 MB
    rows = planned(app, keep_gb=budget_gb, project_id=workspace["project_id"])
    assert [row["id"] for row in rows] == [oldest, middle]
    assert {row["reason"] for row in rows} == {"QUOTA"}

    applied(app, workspace["root"], keep_gb=budget_gb, project_id=workspace["project_id"])
    with app.app_context():
        assert db.session.get(Artifact, newest) is not None
        assert db.session.get(Artifact, oldest) is None


def test_running_task_is_untouchable(app, workspace):
    tid = workspace["task"](status="RUNNING")
    workspace["shot"](tid, days_ago=90)
    assert planned(app, project_id=workspace["project_id"]) == []


def test_dry_run_changes_nothing(app, workspace):
    tid = workspace["task"]()
    old = workspace["shot"](tid, days_ago=45)
    summary = applied(app, workspace["root"], dry_run=True, project_id=workspace["project_id"])
    assert summary["dry_run"] is True and summary["candidates"] == 1
    with app.app_context():
        assert db.session.get(Artifact, old) is not None


def test_missing_file_still_cleans_the_index(app, workspace):
    tid = workspace["task"]()
    ghost = workspace["shot"](tid, days_ago=45)
    (workspace["root"] / relative_of(app, ghost)).unlink()
    summary = applied(app, workspace["root"], project_id=workspace["project_id"])
    assert summary["missing_files"] == 1 and summary["deleted"] == 0
    with app.app_context():
        assert db.session.get(Artifact, ghost) is None


def test_path_outside_storage_is_never_deleted(app, workspace):
    """越界路径不删、行也留：那是数据结构出了问题，得人看，不能顺手删。"""
    tid = workspace["task"]()
    outside = workspace["root"].parent / f"outside-{uuid.uuid4().hex}.png"
    outside.write_bytes(b"danger")
    with app.app_context():
        row = Artifact(
            project_id=workspace["project_id"],
            task_id=tid,
            relative_path="../" + outside.name,
            size_bytes=6,
            created_at=now() - timedelta(days=90),
        )
        db.session.add(row)
        db.session.commit()
        artifact_id = row.id

    summary = applied(app, workspace["root"], project_id=workspace["project_id"])
    assert summary["skipped_invalid_path"] == 1
    assert outside.exists()
    with app.app_context():
        assert db.session.get(Artifact, artifact_id) is not None
    outside.unlink(missing_ok=True)
