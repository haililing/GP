import copy
import secrets
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

import pytest
from argon2 import PasswordHasher
from jsonschema import validate

from platform_app.contracts import KEYWORD_SCHEMAS
from platform_app.models import AuthSession, CaseResult, Task, TaskCase, User, db
from platform_app.task_service import claim, db_now, recover_stale
from platform_app.worker.runtime import Worker
from test_engine import fixture_site  # noqa: F401
from test_queue import queued


def test_user_management_revokes_access_and_refresh(client, auth, actors, app):
    admin, tester = auth("admin"), auth()
    payload = {
        "username": "p1_" + secrets.token_hex(7),
        "password": secrets.token_urlsafe(18),
        "role": "tester",
    }
    assert client.post("/api/v1/users", json=payload, headers=tester).status_code == 403
    assert client.post("/api/v1/users", json={**payload, "role": "root"}, headers=admin).status_code == 400
    res = client.post("/api/v1/users", json=payload, headers=admin)
    assert res.status_code == 201
    user = res.json["data"]
    uid = user["id"]
    assert "password" not in str(user) and "password_hash" not in user
    assert client.post("/api/v1/users", json=payload, headers=admin).status_code == 409
    login = client.post(
        "/api/v1/auth/login", json={"username": payload["username"], "password": payload["password"]}
    )
    access = {"Authorization": "Bearer " + login.json["data"]["access_token"]}
    csrf = client.get_cookie("csrf_refresh_token").value
    assert (
        client.patch(
            f"/api/v1/users/{uid}",
            json={"username": user["username"], "role": "tester", "enabled": False},
            headers=admin,
        ).status_code
        == 200
    )
    assert client.get("/api/v1/auth/me", headers=access).status_code == 401
    assert client.post("/api/v1/auth/refresh", json={}, headers={"X-CSRF-TOKEN": csrf}).status_code == 401
    assert (
        client.patch(
            f"/api/v1/users/{uid}",
            json={"username": user["username"], "role": "tester", "enabled": True},
            headers=admin,
        ).status_code
        == 200
    )
    login = client.post(
        "/api/v1/auth/login", json={"username": payload["username"], "password": payload["password"]}
    )
    access = {"Authorization": "Bearer " + login.json["data"]["access_token"]}
    newer = secrets.token_urlsafe(20)
    assert (
        client.post(
            f"/api/v1/users/{uid}/reset-password", json={"password": newer}, headers=admin
        ).status_code
        == 200
    )
    assert client.get("/api/v1/auth/me", headers=access).status_code == 401
    assert (
        client.post(
            "/api/v1/auth/login", json={"username": payload["username"], "password": payload["password"]}
        ).status_code
        == 401
    )
    assert (
        client.post(
            "/api/v1/auth/login", json={"username": payload["username"], "password": newer}
        ).status_code
        == 200
    )
    assert (
        client.patch(
            f"/api/v1/users/{actors['admin']['id']}",
            json={"username": actors["admin"]["username"], "role": "tester", "enabled": False},
            headers=admin,
        ).status_code
        == 409
    )
    logs = client.get(
        f"/api/v1/system-logs?source=AUDIT&actor_id={actors['admin']['id']}", headers=admin
    ).json["data"]
    assert {"USER_CREATED", "USER_UPDATED", "USER_PASSWORD_RESET"} <= {r["event"] for r in logs["items"]}
    serialized = str(logs)
    assert payload["password"] not in serialized and newer not in serialized
    assert (
        client.patch(
            f"/api/v1/users/{uid}",
            json={"username": user["username"], "role": "tester", "enabled": False},
            headers=admin,
        ).status_code
        == 200
    )
    with app.app_context():
        assert all(
            r.revoked for r in db.session.scalars(db.select(AuthSession).where(AuthSession.user_id == uid))
        )
        assert db.session.get(User, uid).password_hash.startswith("$argon2id$")


def test_copy_templates_independence_and_target_variables(assets, client, auth, app):
    task = queued(assets)
    call, cid, pid = assets["call"], assets["case"]["id"], assets["project"]["id"]
    source = call("GET", f"/test-cases/{cid}/steps")["steps"]
    raw = [{k: v for k, v in x.items() if k not in {"id", "case_id", "created_at"}} for x in source]
    template = call(
        "POST", "/step-templates", {"project_id": pid, "name": "login preparation", "steps": raw[:1]}, 201
    )
    duplicate = call("POST", f"/test-cases/{cid}/copy", {"name": "independent copy"}, 201)
    dup_steps = call("GET", f"/test-cases/{duplicate['id']}/steps")["steps"]
    assert len(dup_steps) == 2 and dup_steps[0]["id"] != source[0]["id"]
    call("POST", f"/step-templates/{template['id']}/apply", {"case_id": duplicate["id"], "insert_after": 0})
    call(
        "PATCH",
        f"/step-templates/{template['id']}",
        {
            "project_id": pid,
            "name": "changed",
            "steps": [
                {
                    "step_no": 1,
                    "keyword_code": "INPUT",
                    "element_id": assets["element"]["id"],
                    "params": {"value": "${CASE_RUN_ID}"},
                }
            ],
        },
    )
    assert call("GET", f"/test-cases/{duplicate['id']}/steps")["steps"][0]["keyword_code"] == "OPEN"
    call("POST", f"/step-templates/{template['id']}/apply", {"case_id": duplicate["id"]})
    after = call("GET", f"/test-cases/{duplicate['id']}/steps")["steps"]
    assert len(after) == 4 and after[-1]["params"]["value"] == "${CASE_RUN_ID}"
    submitted = call(
        "POST",
        "/tasks",
        {"project_id": pid, "case_ids": [duplicate["id"]]},
        201,
        {"Idempotency-Key": secrets.token_hex(16)},
    )
    submitted = call("POST", f"/tasks/{submitted['id']}/submit", {}, 202)
    frozen = submitted["snapshot"]["cases"][0]
    assert frozen["steps"][-1]["params"]["value"] == frozen["case_run_id"]
    call("PUT", f"/test-cases/{duplicate['id']}/steps", {"steps": raw[:1]})
    assert len(call("GET", f"/test-cases/{cid}/steps")["steps"]) == 2
    assert call("GET", f"/tasks/{task['id']}")["snapshot"] == task["snapshot"]
    call("DELETE", f"/step-templates/{template['id']}")
    call("POST", f"/step-templates/{template['id']}/apply", {"case_id": cid}, 400)
    other = auth("other")
    for method, path, data in [
        ("post", f"/test-cases/{cid}/copy", {"name": "no"}),
        ("get", f"/step-templates/{template['id']}", None),
        ("post", f"/step-templates/{template['id']}/apply", {"case_id": cid}),
    ]:
        assert client.open("/api/v1" + path, method=method, json=data, headers=other).status_code == 404
    with app.app_context():
        assert (
            db.session.scalar(
                db.select(TaskCase.id).where(
                    TaskCase.case_id == duplicate["id"], TaskCase.task_id == task["id"]
                )
            )
            is None
        )


def test_template_cross_project_and_overflow_atomic(assets):
    call, cid, pid = assets["call"], assets["case"]["id"], assets["project"]["id"]
    base = {"step_no": 1, "keyword_code": "OPEN", "params": {"path": "/"}}
    template = call("POST", "/step-templates", {"project_id": pid, "name": "one", "steps": [base]}, 201)
    other = call("POST", "/projects", {"name": "other owned"}, 201)
    other_case = call("POST", "/test-cases", {"project_id": other["id"], "name": "other"}, 201)
    call("POST", f"/step-templates/{template['id']}/apply", {"case_id": other_case["id"]}, 400)
    many = [{**copy.deepcopy(base), "step_no": i} for i in range(1, 501)]
    call("PUT", f"/test-cases/{cid}/steps", {"steps": many})
    call("POST", f"/step-templates/{template['id']}/apply", {"case_id": cid}, 400)
    assert len(call("GET", f"/test-cases/{cid}/steps")["steps"]) == 500


def test_waiting_cancel_permissions_and_stale_request(client, auth, assets, app):
    """取消任务的权限已改为项目内判定：owner/admin 任意，editor 仅自己提交的。

    这里只保留取消的状态机部分；分级的断言在 tests/test_permissions.py。
    """
    task = queued(assets)
    path = f"/api/v1/tasks/{task['id']}/cancel"
    admin = auth("admin")
    assert client.post(path, json={"reason": "  "}, headers=admin).status_code == 400
    res = client.post(path, json={"reason": "cancel dedicated task"}, headers=admin)
    assert res.status_code == 200 and res.json["data"]["status"] == "CANCELLED"
    assert client.post(path, json={"reason": "cancel dedicated task"}, headers=admin).status_code == 409
    report = assets["call"]("GET", f"/tasks/{task['id']}/results")
    assert all(
        s["status"] == "SKIPPED" and s["error_code"] == "TASK_CANCELLED"
        for c in report["cases"]
        for s in c["steps"]
    )
    assert assets["call"]("POST", f"/tasks/{task['id']}/submit", {}, 202)["status"] == "CANCELLED"
    with app.app_context():
        assert claim("cannot_claim_cancelled") is None


@pytest.mark.usefixtures("fixture_site")
def test_running_cancel_progress_and_browser_cleanup(app, assets, client, auth):
    call, cid, pid = assets["call"], assets["case"]["id"], assets["project"]["id"]
    call(
        "PUT",
        f"/test-cases/{cid}/steps",
        {
            "steps": [
                {"step_no": 1, "keyword_code": "OPEN", "params": {"path": "/"}},
                {
                    "step_no": 2,
                    "keyword_code": "WAIT",
                    "params": {"kind": "fixed", "duration_ms": 8000},
                    "timeout_ms": 10000,
                },
                {
                    "step_no": 3,
                    "keyword_code": "INPUT",
                    "element_id": assets["element"]["id"],
                    "params": {"value": "must_not_execute"},
                },
            ]
        },
    )
    task = call(
        "POST",
        "/tasks",
        {"project_id": pid, "case_ids": [cid]},
        201,
        {"Idempotency-Key": secrets.token_hex(16)},
    )
    call("POST", f"/tasks/{task['id']}/submit", {}, 202)
    admin = auth("admin")
    worker = Worker(app)
    thread = threading.Thread(target=lambda: worker.run(once=True))
    thread.start()
    try:
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            observed = call("GET", f"/tasks/{task['id']}")
            if observed["progress"]["current_step"] and observed["progress"]["current_step"]["step_no"] == 2:
                break
            time.sleep(0.05)
        else:
            pytest.fail("real worker did not reach bounded WAIT")
        assert observed["progress"]["steps_completed"] == 1
        res = client.post(
            f"/api/v1/tasks/{task['id']}/cancel", json={"reason": "real cancellation"}, headers=admin
        )
        assert res.status_code == 200 and res.json["data"]["progress"]["cancel_pending"]
        thread.join(timeout=15)
        assert not thread.is_alive()
        report = call("GET", f"/tasks/{task['id']}/results")
        assert report["task"]["status"] == "CANCELLED"
        steps = report["cases"][0]["steps"]
        assert [s["status"] for s in steps] == ["PASS", "SKIPPED", "SKIPPED"]
        assert steps[1]["screenshot_status"] == "CAPTURED"
        assert steps[2]["started_at"] is None
        assert report["summary"]["final"] and report["task"]["progress"]["steps_completed"] == 3
    finally:
        worker.stop.set()
        thread.join(timeout=15)


def test_cancel_completion_and_claim_races(app, assets, client, auth):
    task = queued(assets)
    admin = auth("admin")
    with app.app_context():
        assert claim("finisher") == task["id"]
    barrier = threading.Barrier(2)

    def complete():
        with app.app_context():
            barrier.wait()
            worker = Worker(app)
            worker.worker_id = "finisher"
            # All results unfinished here: finish as task failure, testing the ownership boundary.
            from platform_app.task_service import owned, close_unfinished

            try:
                row = owned(task["id"], "finisher")
                close_unfinished(row, "SKIPPED", "VERIFICATION_FINISHED")
                db.session.commit()
                worker.finalize(task["id"], "COMPLETED")
                return "finished"
            except Exception:
                db.session.rollback()
                raise

    def cancel():
        with app.test_client() as other:
            barrier.wait()
            return other.post(
                f"/api/v1/tasks/{task['id']}/cancel", json={"reason": "race"}, headers=admin
            ).status_code

    with ThreadPoolExecutor(2) as pool:
        one, two = pool.submit(complete), pool.submit(cancel)
        one.result(timeout=10)
        code = two.result(timeout=10)
    final = assets["call"]("GET", f"/tasks/{task['id']}")
    assert final["status"] == ("CANCELLED" if code == 200 else "COMPLETED")
    assert code in {200, 409}
    # An unresponsive owner with a pending cancellation must be interrupted, not reported cancelled.
    stale = queued(assets)
    with app.app_context():
        assert claim("unresponsive") == stale["id"]
    assert (
        client.post(
            f"/api/v1/tasks/{stale['id']}/cancel", json={"reason": "pending"}, headers=admin
        ).status_code
        == 200
    )
    with app.app_context():
        row = db.session.get(Task, stale["id"])
        row.last_heartbeat = db_now() - timedelta(seconds=61)
        db.session.commit()
        assert recover_stale() == 1
        db.session.refresh(row)
        assert row.status == "INTERRUPTED" and row.cancel_reason == "pending"


def test_history_filters_and_system_log_permissions(assets, client, auth, app):
    task = queued(assets)
    call, pid, cid = assets["call"], assets["project"]["id"], assets["case"]["id"]
    own = call(
        "GET",
        f"/tasks?project_id={pid}&task_id={task['id']}&case_id={cid}&status=QUEUED&result_status=PENDING&created_from=2020-01-01T00:00:00Z&created_to=2099-01-01T00:00:00Z",
    )
    assert own["total"] == 1
    assert call("GET", f"/tasks?task_id={task['id']}&active=true")["total"] == 1
    assert call("GET", f"/tasks?task_id={task['id']}&active=false")["total"] == 0
    for query in [
        "status=unknown",
        "task_id=abc",
        "exceptional=1",
        "active=1",
        "created_from=2026-11-02",
        "created_from=2099-01-01T00:00:00Z&created_to=2020-01-01T00:00:00Z",
    ]:
        call("GET", f"/tasks?{query}", status=400)
    assert call("GET", f"/tasks?task_id={task['id']}&exceptional=true")["total"] == 0
    other = auth("other")
    assert client.get(f"/api/v1/tasks?task_id={task['id']}", headers=other).json["data"]["total"] == 0
    assert client.get("/api/v1/system-logs", headers=assets["headers"]).status_code == 403
    admin = auth("admin")
    logs = client.get("/api/v1/system-logs?source=API&event=API_REQUEST&page_size=2", headers=admin).json[
        "data"
    ]
    assert len(logs["items"]) == 2 and all(r["request_id"] for r in logs["items"])
    assert all(set(r["details"]) == {"method", "route", "status"} for r in logs["items"])
    assert client.get("/api/v1/system-logs?source=unknown", headers=admin).status_code == 400
    # Preparation may pass while the final target observation fails. Monitoring must still surface it.
    with app.app_context():
        row = db.session.get(Task, task["id"])
        row.kind, row.status, row.probe_result = "LOCATOR_CHECK", "COMPLETED", {"success": False}
        db.session.execute(db.update(CaseResult).where(CaseResult.task_id == row.id).values(status="PASS"))
        db.session.commit()
    assert call("GET", f"/tasks?task_id={task['id']}&exceptional=true")["total"] == 1
    assert call("GET", f"/tasks?task_id={task['id']}&exceptional=false")["total"] == 0


def test_queued_cancellation_and_atomic_claim_compete(app, assets, client, auth):
    task = queued(assets)
    admin = auth("admin")
    barrier = threading.Barrier(2)

    def take():
        with app.app_context():
            barrier.wait()
            return claim("claim-cancel-race")

    def cancel():
        with app.test_client() as other:
            barrier.wait()
            return other.post(
                f"/api/v1/tasks/{task['id']}/cancel",
                json={"reason": "claim cancellation race"},
                headers=admin,
            ).status_code

    with ThreadPoolExecutor(2) as pool:
        claiming, cancelling = pool.submit(take), pool.submit(cancel)
        claimed, status = claiming.result(timeout=10), cancelling.result(timeout=10)
    assert status == 200
    with app.app_context():
        row = db.session.get(Task, task["id"])
        if claimed:
            assert row.status == "RUNNING" and row.cancel_requested_at
            worker = Worker(app)
            worker.worker_id = "claim-cancel-race"
            worker.finalize(task["id"], "COMPLETED")
            db.session.refresh(row)
        assert row.status == "CANCELLED"


def test_keyword_help_matches_schema(assets):
    rows = assets["call"]("GET", "/keywords")["items"]
    assert {row["code"] for row in rows} == set(KEYWORD_SCHEMAS)
    for row in rows:
        assert row["help"]["parameters"] and row["help"]["success"] and row["help"]["errors"]
        for example in row["help"]["examples"]:
            validate(example, KEYWORD_SCHEMAS[row["code"]])


def test_password_reset_cannot_resurrect_session_from_concurrent_old_password_login(
    app, client, auth, monkeypatch
):
    admin = auth("admin")
    username, password, replacement = (
        "reset_race_" + secrets.token_hex(5),
        secrets.token_urlsafe(18),
        secrets.token_urlsafe(18),
    )
    created = client.post("/api/v1/users", json={"username": username, "password": password}, headers=admin)
    assert created.status_code == 201
    user_id = created.json["data"]["id"]
    verified, release = threading.Event(), threading.Event()
    original = PasswordHasher.verify

    def paused(self, hashed, value, **kwargs):
        actual = original(self, hashed, value, **kwargs)
        if value == password:
            verified.set()
            assert release.wait(5)
        return actual

    monkeypatch.setattr(PasswordHasher, "verify", paused)

    def login():
        with app.test_client() as other:
            return other.post("/api/v1/auth/login", json={"username": username, "password": password})

    def reset():
        with app.test_client() as other:
            return other.post(
                f"/api/v1/users/{user_id}/reset-password", json={"password": replacement}, headers=admin
            ).status_code

    with ThreadPoolExecutor(2) as pool:
        logging_in = pool.submit(login)
        assert verified.wait(5)
        resetting = pool.submit(reset)
        time.sleep(0.1)
        release.set()
        signed_in, reset_status = logging_in.result(timeout=10), resetting.result(timeout=10)
    assert signed_in.status_code == reset_status == 200
    old_headers = {"Authorization": "Bearer " + signed_in.json["data"]["access_token"]}
    assert client.get("/api/v1/auth/me", headers=old_headers).status_code == 401


