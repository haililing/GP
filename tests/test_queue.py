import copy
import secrets
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

import pytest
from sqlalchemy import func

from platform_app.errors import AppError
from platform_app.models import Artifact, CaseResult, StepResult, Task, TaskCase, db
from platform_app.task_service import claim, db_now, owned, recover_stale
from platform_app.validation import variables


def queued(assets):
    call = assets["call"]
    case = assets["case"]["id"]
    call(
        "PUT",
        f"/test-cases/{case}/steps",
        {
            "steps": [
                {"step_no": 1, "keyword_code": "OPEN", "params": {"path": "/"}},
                {
                    "step_no": 2,
                    "keyword_code": "ASSERT",
                    "element_id": assets["element"]["id"],
                    "params": {"kind": "value_equals", "expected": ""},
                },
            ]
        },
    )
    task = call(
        "POST",
        "/tasks",
        {"project_id": assets["project"]["id"], "case_ids": [case]},
        201,
        {"Idempotency-Key": secrets.token_hex(16)},
    )
    return call("POST", f"/tasks/{task['id']}/submit", {}, 202)


def test_idempotency_atomic_snapshot_and_repeated_submit(client, assets, app):
    call = assets["call"]
    pid = assets["project"]["id"]
    cid = assets["case"]["id"]
    key = secrets.token_hex(16)
    call("POST", "/tasks", {"project_id": pid, "case_ids": [cid]}, 400, {"Idempotency-Key": key})
    call(
        "PUT",
        f"/test-cases/{cid}/steps",
        {
            "steps": [
                {
                    "step_no": 1,
                    "keyword_code": "INPUT",
                    "element_id": assets["element"]["id"],
                    "params": {"value": "AI_AUTO_TEST_${CASE_RUN_ID}"},
                }
            ]
        },
    )
    body = {"project_id": pid, "case_ids": [cid]}
    one = call("POST", "/tasks", body, 201, {"Idempotency-Key": key})
    two = call("POST", "/tasks", body, 201, {"Idempotency-Key": key})
    assert one["id"] == two["id"]
    call("POST", "/tasks", {**body, "case_ids": [cid, cid]}, 409, {"Idempotency-Key": key})
    one = call("POST", f"/tasks/{one['id']}/submit", {}, 202)
    frozen = copy.deepcopy(one["snapshot"])
    call(
        "PATCH",
        f"/elements/{assets['element']['id']}",
        {
            k: v
            for k, v in {**assets["element"], "locator_value": "changed"}.items()
            if k not in {"id", "created_at", "project_id", "page_id"}
        },
    )
    again = call("POST", f"/tasks/{one['id']}/submit", {}, 202)
    assert frozen == again["snapshot"]
    assert frozen["cases"][0]["steps"][0]["params"]["value"] != "AI_AUTO_TEST_${CASE_RUN_ID}"
    with app.app_context():
        assert (
            db.session.scalar(
                db.select(func.count()).select_from(TaskCase).where(TaskCase.task_id == one["id"])
            )
            == 1
        )
        task = db.session.get(Task, one["id"])
        task.status = "FAILED"
        db.session.commit()


def test_submit_rollback_and_concurrent_claim(app, assets):
    task = queued(assets)

    def pickup(worker):
        with app.app_context():
            return claim(worker)

    with ThreadPoolExecutor(max_workers=2) as pool:
        got = list(pool.map(pickup, ["owner-a", "owner-b"]))
    assert got.count(task["id"]) == 1
    with app.app_context():
        row = db.session.get(Task, task["id"])
        with pytest.raises(AppError):
            owned(row.id, "wrong-owner")
        row = db.session.get(Task, task["id"])
        row.status = "COMPLETED"
        db.session.commit()
        with pytest.raises(AppError):
            owned(row.id, row.worker_id)


def test_recovery_closes_results_and_old_worker_cannot_write(app, assets):
    task = queued(assets)
    with app.app_context():
        assert claim("old") == task["id"]
        row = owned(task["id"], "old")
        cr = db.session.scalar(db.select(CaseResult).where(CaseResult.task_id == row.id))
        cr.status = "RUNNING"
        cr.started_at = db_now()
        sr = db.session.scalar(
            db.select(StepResult).where(StepResult.task_id == row.id).order_by(StepResult.id)
        )
        sr.status = "RUNNING"
        sr.started_at = db_now()
        row.last_heartbeat = db_now() - timedelta(seconds=61)
        db.session.commit()
        assert recover_stale() == 1
        row = db.session.get(Task, task["id"])
        assert row.status == "INTERRUPTED"
        results = db.session.scalars(
            db.select(StepResult).where(StepResult.task_id == row.id).order_by(StepResult.id)
        ).all()
        assert [x.status for x in results] == ["INTERRUPTED", "SKIPPED"]
        assert results[0].screenshot_status == "UNAVAILABLE" and results[0].screenshot_reason
        with pytest.raises(AppError):
            owned(row.id, "old")
        assert recover_stale() == 0


def test_fresh_heartbeat_not_recovered_and_revocation(app, assets):
    task = queued(assets)
    with app.app_context():
        assert claim("live") == task["id"]
        assert recover_stale() == 0
        row = db.session.get(Task, task["id"])
        row.status = "FAILED"
        db.session.commit()
    task = queued(assets)
    assets["call"]("PATCH", f"/projects/{assets['project']['id']}", {"name": "revoked", "enabled": False})
    with app.app_context():
        assert claim("live") is None
        assert db.session.get(Task, task["id"]).error_code == "AUTHORIZATION_REVOKED"


def test_file_permissions_and_path(client, assets, auth, app):
    task = queued(assets)
    with app.app_context():
        row = db.session.get(Task, task["id"])
        row.status = "FAILED"
        artifact = Artifact(
            project_id=assets["project"]["id"],
            task_id=task["id"],
            relative_path="../config.json",
            size_bytes=10,
        )
        db.session.add(artifact)
        db.session.commit()
        aid = artifact.id
    assert client.get(f"/api/v1/artifacts/{aid}").status_code == 401
    assert client.get(f"/api/v1/artifacts/{aid}", headers=auth("other")).status_code == 404
    assert client.get(f"/api/v1/artifacts/{aid}", headers=assets["headers"]).status_code == 400


def test_variable_escaping():
    assert variables("AI_${RUN_ID}_$${LITERAL}", {"RUN_ID": "fixed"}) == "AI_fixed_${LITERAL}"
    with pytest.raises(AppError):
        variables("${os.system('x')}")
