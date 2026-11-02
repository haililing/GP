"""Exercise real browser/process failures on isolated platform test data."""

import json
import os
import subprocess
import threading
import time

import pytest
from test_engine import fixture_site  # noqa: F401
from test_mvp2 import run_worker, setup_case, validate_report
from test_queue import queued

from platform_app.factory import ROOT
from platform_app.models import CaseResult, StepResult, Task, db
from platform_app.worker.engine import Engine
from platform_app.worker.runtime import Worker


@pytest.mark.usefixtures("fixture_site")
def test_screenshot_failure_preserves_original_business_failure(app, assets, monkeypatch):
    from playwright.sync_api import Page
    import secrets

    setup_case(
        assets,
        [
            {"keyword_code": "OPEN", "params": {"path": "/"}},
            {
                "keyword_code": "ASSERT",
                "element_id": assets["element"]["id"],
                "params": {"kind": "value_equals", "expected": "not present"},
                "timeout_ms": 200,
            },
            {"keyword_code": "INPUT", "element_id": assets["element"]["id"], "params": {"value": "never"}},
        ],
    )
    task = assets["call"](
        "POST",
        "/tasks",
        {"project_id": assets["project"]["id"], "case_ids": [assets["case"]["id"]]},
        201,
        {"Idempotency-Key": secrets.token_hex(16)},
    )
    assets["call"]("POST", f"/tasks/{task['id']}/submit", {}, 202)

    def cannot_capture(*args, **kwargs):
        raise OSError("verification screenshot failure")

    monkeypatch.setattr(Page, "screenshot", cannot_capture)
    run_worker(app)
    report = assets["call"]("GET", f"/tasks/{task['id']}/results")
    steps = report["cases"][0]["steps"]
    assert report["task"]["status"] == "COMPLETED" and report["summary"]["conclusion"] == "FAIL"
    assert steps[1]["error_code"] == "ASSERTION_FAILED"
    assert (
        steps[1]["screenshot_status"] == "FAILED"
        and steps[1]["screenshot_reason"]
        and not steps[1]["artifact_id"]
    )
    assert steps[2]["status"] == "SKIPPED"
    validate_report(report)


@pytest.mark.usefixtures("fixture_site")
def test_real_browser_start_failure_has_no_fabricated_step(app, assets, monkeypatch, tmp_path):
    task = queued(assets)
    # Playwright actually attempts to launch from an empty browser installation path.
    monkeypatch.setenv("PLAYWRIGHT_BROWSERS_PATH", str(tmp_path / "no-browser"))
    thread = threading.Thread(target=lambda: Worker(app).run(once=True))
    thread.start()
    thread.join(timeout=15)
    assert not thread.is_alive()
    report = assets["call"]("GET", f"/tasks/{task['id']}/results")
    assert report["task"]["status"] == "FAILED"
    assert report["task"]["error_code"] == "BROWSER_START_FAILED"
    assert all(
        s["started_at"] is None and s["status"] == "SKIPPED" for c in report["cases"] for s in c["steps"]
    )
    assert "无法截图" in report["task"]["message"]
    validate_report(report)


@pytest.mark.usefixtures("fixture_site")
def test_actual_browser_close_interrupts_current_and_skips_remaining(app, assets, monkeypatch):
    setup_case(
        assets,
        [
            {"keyword_code": "OPEN", "params": {"path": "/"}},
            {"keyword_code": "ASSERT", "element_id": assets["element"]["id"], "params": {"kind": "visible"}},
            {
                "keyword_code": "INPUT",
                "element_id": assets["element"]["id"],
                "params": {"value": "must-not-run"},
            },
        ],
    )
    # queued() would replace the fixture steps; create the task explicitly instead.
    import secrets

    task = assets["call"](
        "POST",
        "/tasks",
        {"project_id": assets["project"]["id"], "case_ids": [assets["case"]["id"]]},
        201,
        {"Idempotency-Key": secrets.token_hex(16)},
    )
    assets["call"]("POST", f"/tasks/{task['id']}/submit", {}, 202)
    execute = Engine.execute

    def close_browser(self, step, timeout):
        if step["step_no"] == 2:
            self.page.context.browser.close()
        return execute(self, step, timeout)

    monkeypatch.setattr(Engine, "execute", close_browser)
    thread = threading.Thread(target=lambda: Worker(app).run(once=True))
    thread.start()
    thread.join(timeout=15)
    assert not thread.is_alive()
    report = assets["call"]("GET", f"/tasks/{task['id']}/results")
    assert report["task"]["status"] == "INTERRUPTED"
    assert report["task"]["error_code"] == "BROWSER_DISCONNECTED"
    assert [s["status"] for s in report["cases"][0]["steps"]] == ["PASS", "INTERRUPTED", "SKIPPED"]
    assert report["cases"][0]["steps"][1]["screenshot_status"] == "UNAVAILABLE"
    validate_report(report)


@pytest.mark.usefixtures("fixture_site")
def test_hard_worker_exit_recovers_without_rerun_or_old_owner_write(app, assets, monkeypatch):
    import secrets

    setup_case(
        assets,
        [
            {"keyword_code": "OPEN", "params": {"path": "/"}},
            {"keyword_code": "WAIT", "params": {"kind": "fixed", "duration_ms": 10000}, "timeout_ms": 12000},
            {
                "keyword_code": "INPUT",
                "element_id": assets["element"]["id"],
                "params": {"value": "must-not-run"},
            },
        ],
    )
    task = assets["call"](
        "POST",
        "/tasks",
        {"project_id": assets["project"]["id"], "case_ids": [assets["case"]["id"]]},
        201,
        {"Idempotency-Key": secrets.token_hex(16)},
    )
    assets["call"]("POST", f"/tasks/{task['id']}/submit", {}, 202)
    cfg = json.loads((ROOT / ".local/config.json").read_text(encoding="utf-8"))
    env = {
        **os.environ,
        "GP_DATABASE_URL": cfg["test_database_url"],
        "GP_STORAGE_ROOT": app.config["STORAGE_ROOT"],
    }
    script = "from platform_app.factory import create_app; from platform_app.worker.runtime import Worker; Worker(create_app({'HEARTBEAT_INTERVAL':0.2})).run(once=True)"
    process = subprocess.Popen(
        [str(ROOT / ".venv/Scripts/python.exe"), "-u", "-c", script],
        cwd=ROOT,
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    owner = None
    try:
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            with app.app_context():
                row = db.session.get(Task, task["id"])
                step = db.session.scalar(
                    db.select(StepResult).where(StepResult.task_id == row.id, StepResult.step_no == 2)
                )
                if step.status == "RUNNING" and row.last_heartbeat > row.started_at:
                    owner = row.worker_id
                    break
            time.sleep(0.1)
        assert owner and process.poll() is None
    finally:
        if process.poll() is None:
            subprocess.run(
                ["taskkill", "/PID", str(process.pid), "/T", "/F"], capture_output=True, check=True
            )
        process.wait(timeout=10)
    monkeypatch.setitem(app.config, "HEARTBEAT_LOST", 1)
    time.sleep(1.2)
    report = assets["call"]("GET", f"/tasks/{task['id']}/results")
    assert report["task"]["status"] == "INTERRUPTED"
    assert report["task"]["error_code"] == "WORKER_HEARTBEAT_LOST"
    assert [s["status"] for s in report["cases"][0]["steps"]] == ["PASS", "INTERRUPTED", "SKIPPED"]
    with app.app_context():
        from platform_app.errors import AppError
        from platform_app.task_service import owned

        with pytest.raises(AppError) as err:
            owned(task["id"], owner)
        assert err.value.code == "OWNERSHIP_LOST"
        assert (
            db.session.scalar(db.select(CaseResult).where(CaseResult.task_id == task["id"])).status
            == "INTERRUPTED"
        )
    snapshot = report["task"]["snapshot"]
    assert assets["call"]("POST", f"/tasks/{task['id']}/submit", {}, 202)["snapshot"] == snapshot
    validate_report(report)
