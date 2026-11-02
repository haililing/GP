import secrets
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

import pytest
from sqlalchemy import update

from platform_app.models import Task, TaskCase, db
from platform_app.task_service import claim, db_now, recover_stale
from test_queue import queued


@pytest.mark.parametrize(
    "rule",
    [
        {"match": "all", "conditions": [{"type": "url_contains", "value": "/", "element_id": 1}]},
        {"match": "any", "conditions": [{"type": "text_absent", "element_id": 1}]},
        {"match": "all", "conditions": [{"type": "element_visible", "element_id": 1, "value": "extra"}]},
        {"match": "none", "conditions": [{"type": "url_equals", "value": "/"}]},
        {"match": "all", "conditions": [{"type": "url_regex", "value": "("}]},
        {"match": "all", "conditions": [{"type": "url_regex", "value": "x" * 257}]},
        {"match": "all", "conditions": [{"type": "url_regex", "value": "${RUN_ID}"}]},
    ],
)
def test_reject_invalid_state_branches(assets, rule):
    assets["call"](
        "POST",
        f"/pages/{assets['page']['id']}/states",
        {"code": "Invalid", "name": "invalid", "rule": rule},
        400,
    )


def test_submit_rollback_after_partial_snapshot_and_concurrent_submit(app, client, assets):
    call = assets["call"]
    pid = assets["project"]["id"]
    cid = assets["case"]["id"]
    call(
        "PUT",
        f"/test-cases/{cid}/steps",
        {"steps": [{"step_no": 1, "keyword_code": "OPEN", "params": {"path": "/"}}]},
    )
    state = call(
        "POST",
        f"/pages/{assets['page']['id']}/states",
        {
            "code": "ForRollback",
            "name": "state",
            "rule": {"match": "all", "conditions": [{"type": "url_contains", "value": "5199"}]},
        },
        201,
    )
    other = call("POST", "/test-cases", {"project_id": pid, "name": "late-invalid"}, 201)
    call(
        "PUT",
        f"/test-cases/{other['id']}/steps",
        {
            "steps": [
                {
                    "step_no": 1,
                    "keyword_code": "OPEN",
                    "params": {"path": "/"},
                    "expected_state_id": state["id"],
                }
            ]
        },
    )
    task = call(
        "POST",
        "/tasks",
        {"project_id": pid, "case_ids": [cid, other["id"]]},
        201,
        {"Idempotency-Key": secrets.token_hex(16)},
    )
    call(
        "PATCH",
        f"/states/{state['id']}",
        {"code": "ForRollback", "name": "state", "rule": state["rule"], "enabled": False},
    )
    call("POST", f"/tasks/{task['id']}/submit", {}, 400)
    with app.app_context():
        row = db.session.get(Task, task["id"])
        assert row.status == "CREATED" and row.snapshot is None and row.run_id is None
        assert db.session.scalar(db.select(TaskCase.id).where(TaskCase.task_id == row.id)) is None
    task = call(
        "POST",
        "/tasks",
        {"project_id": pid, "case_ids": [cid]},
        201,
        {"Idempotency-Key": secrets.token_hex(16)},
    )
    barrier = threading.Barrier(2)

    def submit(_):
        with app.test_client() as another:
            barrier.wait()
            return another.post(
                f"/api/v1/tasks/{task['id']}/submit", json={}, headers=assets["headers"]
            ).status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert list(pool.map(submit, range(2))) == [202, 202]
    with app.app_context():
        rows = db.session.scalars(db.select(TaskCase).where(TaskCase.task_id == task["id"])).all()
        assert len(rows) == 1


def test_heartbeat_recovery_competition(app, assets):
    for heartbeat_first in [True, False]:
        task = queued(assets)
        with app.app_context():
            assert claim("race-owner") == task["id"]
            row = db.session.get(Task, task["id"])
            row.last_heartbeat = db_now() - timedelta(seconds=61)
            db.session.commit()
        barrier = threading.Barrier(2)
        first_done = threading.Event()

        def heartbeat():
            barrier.wait()
            if not heartbeat_first:
                first_done.wait(5)
            with app.app_context():
                count = db.session.execute(
                    update(Task)
                    .where(Task.id == task["id"], Task.status == "RUNNING", Task.worker_id == "race-owner")
                    .values(last_heartbeat=db_now())
                ).rowcount
                db.session.commit()
            if heartbeat_first:
                first_done.set()
            return count

        def recovery():
            barrier.wait()
            if heartbeat_first:
                first_done.wait(5)
            with app.app_context():
                result = recover_stale()
            if not heartbeat_first:
                first_done.set()
            return result

        with ThreadPoolExecutor(max_workers=2) as pool:
            a = pool.submit(heartbeat)
            b = pool.submit(recovery)
            counts = (a.result(), b.result())
        assert counts == ((1, 0) if heartbeat_first else (0, 1))
        with app.app_context():
            row = db.session.get(Task, task["id"])
            assert row.status == ("RUNNING" if heartbeat_first else "INTERRUPTED")
            if heartbeat_first:
                row.status = "COMPLETED"
                db.session.commit()
