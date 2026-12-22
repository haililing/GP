import copy
import secrets
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from types import SimpleNamespace

import pytest
from jsonschema import Draft202012Validator
import yaml
from test_engine import fixture_site  # noqa: F401

from platform_app.factory import ROOT
from platform_app.models import CaseResult, StepResult, Task, TaskCase, db
from platform_app.reporting import conclusion, counts
from platform_app.task_service import claim, db_now
from platform_app.worker.runtime import Worker


def setup_case(assets, steps):
    for no, step in enumerate(steps, 1):
        step["step_no"] = no
    assets["call"]("PUT", f"/test-cases/{assets['case']['id']}/steps", {"steps": steps})
    return assets["case"]["id"]


def diagnostic(assets, body=None, element=None, key=None, status=202):
    return assets["call"](
        "POST",
        f"/elements/{element or assets['element']['id']}/validate",
        body or {},
        status,
        {"Idempotency-Key": key or secrets.token_hex(16)},
    )


def run_worker(app):
    errors = []

    def run():
        try:
            Worker(app).run(once=True)
        except Exception as e:
            errors.append(type(e).__name__)

    thread = threading.Thread(target=run)
    thread.start()
    thread.join(timeout=25)
    assert not thread.is_alive(), "Worker failed to finish within diagnostic budget"
    assert not errors, errors


def validate_report(report):
    spec = yaml.safe_load((ROOT / "docs/api/openapi.yaml").read_text(encoding="utf-8"))
    Draft202012Validator(
        {"$ref": "#/components/schemas/ResultsResponse", "components": spec["components"]}
    ).validate(report)


def test_report_uses_frozen_step_sessions_for_new_and_existing_tasks(app, assets):
    call = assets["call"]
    case_id = setup_case(assets, [
        {"keyword_code": "OPEN", "session": "student", "params": {"path": "/"}},
        {"keyword_code": "OPEN", "session": "reviewer", "params": {"path": "/"}},
    ])
    task = call("POST", "/tasks", {"project_id": assets["project"]["id"], "case_ids": [case_id]},
                201, {"Idempotency-Key": secrets.token_hex(16)})
    call("POST", f"/tasks/{task['id']}/submit", {}, 202)

    with app.app_context():
        rows = db.session.scalars(
            db.select(StepResult).where(StepResult.task_id == task["id"]).order_by(StepResult.step_no)
        ).all()
        assert [row.session for row in rows] == ["student", "reviewer"]
        rows[0].session = "default"
        db.session.commit()

    report = call("GET", f"/tasks/{task['id']}/results")
    assert [row["session"] for row in report["cases"][0]["steps"]] == ["student", "reviewer"]


def test_diagnostic_validation_permissions_and_atomicity(app, client, assets, auth):
    eid = assets["element"]["id"]
    url = f"/api/v1/elements/{eid}/validate"
    assert client.post(url, json={}).status_code == 401
    assert client.post(url, json={}, headers=auth("other")).status_code == 404
    assert client.post(url, json={}, headers=assets["headers"]).status_code == 400
    for body in [
        {"timeout_ms": 999},
        {"timeout_ms": 120001},
        {"timeout_ms": True},
        {"unexpected": 1},
        {"preparation_case_id": assets["case"]["id"]},
    ]:
        diagnostic(assets, body, status=400)
    with app.app_context():
        assert db.session.scalar(db.select(Task.id).where(Task.project_id == assets["project"]["id"])) is None
    # Failure late in freezing must roll back task, snapshot, cases and results together.
    setup_case(assets, [{"keyword_code": "OPEN", "params": {"path": "/"}}])
    call = assets["call"]
    from platform_app.models import EnvironmentConfig

    with app.app_context():
        env = db.session.scalar(
            db.select(EnvironmentConfig).where(EnvironmentConfig.project_id == assets["project"]["id"])
        )
        original = env.base_url
        env.base_url = "http://127.0.0.1:5198"
        db.session.commit()
    diagnostic(assets, {"preparation_case_id": assets["case"]["id"]}, status=400)
    with app.app_context():
        assert db.session.scalar(db.select(Task.id).where(Task.project_id == assets["project"]["id"])) is None
        env = db.session.get(EnvironmentConfig, env.id)
        env.base_url = original
        db.session.commit()
    other_project = call("POST", "/projects", {"name": "other project"}, 201)
    other_case = call("POST", "/test-cases", {"project_id": other_project["id"], "name": "cross"}, 201)
    diagnostic(assets, {"preparation_case_id": other_case["id"]}, status=400)


def test_diagnostic_concurrent_idempotency_and_scope(app, client, assets):
    key = secrets.token_hex(16)
    barrier = threading.Barrier(2)

    def submit(_):
        with app.test_client() as other:
            barrier.wait()
            result = other.post(
                f"/api/v1/elements/{assets['element']['id']}/validate",
                json={},
                headers={**assets["headers"], "Idempotency-Key": key},
            )
            assert result.status_code == 202, result.json
            return result.json["data"]["id"]

    with ThreadPoolExecutor(max_workers=2) as pool:
        ids = list(pool.map(submit, range(2)))
    assert ids[0] == ids[1]
    assert diagnostic(assets, key=key)["id"] == ids[0]
    diagnostic(assets, {"timeout_ms": 11000}, key=key, status=409)
    with app.app_context():
        rows = db.session.scalars(db.select(TaskCase).where(TaskCase.task_id == ids[0])).all()
        assert len(rows) == 1 and rows[0].case_id is None
        assert rows[0].snapshot["steps"][0]["params"] == {"path": "/"}


@pytest.mark.usefixtures("fixture_site")
@pytest.mark.parametrize(
    "locator,count,visible,error",
    [
        ("#name", 1, True, None),
        (".duplicate", 2, None, "LOCATOR_NOT_UNIQUE"),
        ("#hidden", 1, False, "ELEMENT_NOT_VISIBLE"),
        ("#absent", 0, False, "ELEMENT_NOT_FOUND"),
    ],
)
def test_worker_probe_real_observations_and_report(app, assets, locator, count, visible, error):
    el = assets["element"]
    data = {k: v for k, v in el.items() if k not in {"id", "created_at", "page_id", "project_id"}}
    assets["call"](
        "PATCH", f"/elements/{el['id']}", {**data, "locator_type": "css", "locator_value": locator}
    )
    task = diagnostic(assets, {"timeout_ms": 2200})
    # Editing target and page after submission cannot change either the probe or the report.
    assets["call"](
        "PATCH", f"/elements/{el['id']}", {**data, "locator_value": "changed-after-submit", "enabled": False}
    )
    assets["call"](
        "PATCH", f"/pages/{assets['page']['id']}", {"name": "changed", "path": "/changed", "enabled": False}
    )
    run_worker(app)
    report = assets["call"]("GET", f"/tasks/{task['id']}/results")
    probe = report["probe_result"]
    assert report["task"]["status"] == "COMPLETED"
    assert (probe["match_count"], probe["visible"], probe["error_code"]) == (count, visible, error)
    assert probe["success"] is (error is None)
    assert report["summary"]["conclusion"] == ("PASS" if error is None else "FAIL")
    assert report["summary"]["case_conclusion"] == "PASS"
    assert report["summary"]["case_scope"] == "PREPARATION" and report["summary"]["final"]
    assert report["task"]["snapshot"]["diagnostic"]["target"]["locator_value"] == locator
    assert report["cases"][0]["snapshot"]["steps"][0]["params"] == {"path": "/"}
    assert probe["screenshot_status"] == ("CAPTURED" if error else "NOT_REQUIRED")
    if error:
        assert probe["artifact_id"]
    validate_report(report)


@pytest.mark.usefixtures("fixture_site")
def test_preparation_failed_never_probes_or_changes_target(app, assets):
    cid = setup_case(
        assets,
        [
            {"keyword_code": "OPEN", "params": {"path": "/"}},
            {
                "keyword_code": "ASSERT",
                "element_id": assets["element"]["id"],
                "params": {"kind": "value_equals", "expected": "impossible"},
                "timeout_ms": 200,
            },
            {"keyword_code": "INPUT", "element_id": assets["element"]["id"], "params": {"value": "never"}},
        ],
    )
    task = diagnostic(assets, {"preparation_case_id": cid, "timeout_ms": 5000})
    setup_case(assets, [{"keyword_code": "OPEN", "params": {"path": "/changed"}}])
    run_worker(app)
    report = assets["call"]("GET", f"/tasks/{task['id']}/results")
    assert report["task"]["status"] == "COMPLETED"
    assert report["probe_result"]["executed"] is False
    assert report["probe_result"]["match_count"] is report["probe_result"]["visible"] is None
    assert report["probe_result"]["error_code"] == "PREPARATION_FAILED"
    assert report["probe_result"]["screenshot_status"] == "CAPTURED"
    assert [s["status"] for s in report["cases"][0]["steps"]] == ["PASS", "FAIL", "SKIPPED"]
    assert report["summary"]["conclusion"] == "FAIL"
    validate_report(report)


@pytest.mark.usefixtures("fixture_site")
def test_diagnostic_total_budget_includes_preparation(app, assets):
    cid = setup_case(
        assets,
        [
            {"keyword_code": "OPEN", "params": {"path": "/"}},
            {
                "keyword_code": "ASSERT",
                "element_id": assets["element"]["id"],
                "params": {"kind": "value_equals", "expected": "never"},
            },
        ],
    )
    task = diagnostic(assets, {"preparation_case_id": cid, "timeout_ms": 1400})
    start = time.monotonic()
    run_worker(app)
    report = assets["call"]("GET", f"/tasks/{task['id']}/results")
    assert time.monotonic() - start < 5
    assert report["task"]["status"] == "FAILED" and report["task"]["error_code"] == "TASK_TIMEOUT"
    assert not report["probe_result"]["executed"] and not report["probe_result"]["success"]
    validate_report(report)


@pytest.mark.usefixtures("fixture_site")
@pytest.mark.parametrize("path", ["/login-redirect", "/delayed-login-redirect"])
def test_without_preparation_redirect_does_not_probe_wrong_page(app, assets, path):
    assets["call"]("PATCH", f"/pages/{assets['page']['id']}", {"name": "Requires login", "path": path})
    task = diagnostic(assets, {"timeout_ms": 3000})
    run_worker(app)
    report = assets["call"]("GET", f"/tasks/{task['id']}/results")
    probe = report["probe_result"]
    assert report["task"]["status"] == "COMPLETED" and report["summary"]["conclusion"] == "FAIL"
    assert probe["error_code"] == "PREPARATION_REQUIRED" and not probe["executed"]
    assert probe["match_count"] is None and probe["screenshot_status"] == "CAPTURED"
    validate_report(report)


@pytest.mark.parametrize(
    "statuses,verdict",
    [
        ([], "NO_RESULT"),
        (["PASS"], "PASS"),
        (["PASS", "SKIPPED"], "INCOMPLETE"),
        (["FAIL", "INTERRUPTED"], "INCOMPLETE"),
        (["PASS", "FAIL"], "FAIL"),
        (["FAIL", "PENDING"], "PENDING"),
        (["RUNNING"], "PENDING"),
    ],
)
def test_summary_conclusion_precedence(statuses, verdict):
    result = counts([SimpleNamespace(status=s) for s in statuses])
    assert conclusion(result) == verdict
    assert result["total"] == sum(
        result[k] for k in ["pass", "fail", "skipped", "interrupted", "pending", "running"]
    )
    assert result["pass_rate"] == (statuses.count("PASS") / len(statuses) if statuses else None)


def test_report_pending_interrupted_counts_and_frozen_trace(app, assets, auth, client):
    cid = setup_case(
        assets,
        [
            {"keyword_code": "OPEN", "params": {"path": "/"}},
            {"keyword_code": "WAIT", "params": {"kind": "fixed", "duration_ms": 0}, "enabled": False},
        ],
    )
    task = assets["call"](
        "POST",
        "/tasks",
        {"project_id": assets["project"]["id"], "case_ids": [cid]},
        201,
        {"Idempotency-Key": secrets.token_hex(16)},
    )
    report = assets["call"]("GET", f"/tasks/{task['id']}/results")
    assert report["summary"]["cases"]["pass_rate"] is None and not report["summary"]["final"]
    assets["call"]("POST", f"/tasks/{task['id']}/submit", {}, 202)
    report = assets["call"]("GET", f"/tasks/{task['id']}/results")
    original = copy.deepcopy(report["cases"][0]["snapshot"])
    assert report["summary"]["conclusion"] == "PENDING"
    assert report["summary"]["cases"]["total"] == 1 and report["summary"]["steps"]["skipped"] == 1
    with app.app_context():
        assert claim("dead-worker") == task["id"]
        row = db.session.get(Task, task["id"])
        row.last_heartbeat = db_now() - timedelta(seconds=61)
        case = db.session.scalar(db.select(CaseResult).where(CaseResult.task_id == task["id"]))
        step = db.session.scalar(
            db.select(StepResult).where(StepResult.task_id == task["id"], StepResult.step_no == 1)
        )
        case.status = step.status = "RUNNING"
        case.started_at = step.started_at = db_now() - timedelta(seconds=62)
        db.session.commit()
    setup_case(assets, [{"keyword_code": "OPEN", "params": {"path": "/new"}}])
    report = assets["call"]("GET", f"/tasks/{task['id']}/results")
    assert report["summary"]["final"] and report["summary"]["conclusion"] == "INCOMPLETE"
    assert report["summary"]["finished_time_basis"] == "DETECTION"
    assert report["summary"]["cases"]["interrupted"] == 1
    assert report["cases"][0]["snapshot"] == original
    assert report["cases"][0]["steps"][0]["screenshot_status"] == "UNAVAILABLE"
    for path in ["results", "logs"]:
        assert client.get(f"/api/v1/tasks/{task['id']}/{path}", headers=auth("other")).status_code == 404
    validate_report(report)
