import subprocess
import threading
import time

from test_engine import fixture_site  # noqa: F401

from platform_app.factory import ROOT
from platform_app.models import CaseResult, StepResult, Task, db
from platform_app.worker.runtime import ProcessLock, Worker


def test_single_process_lock_rejects_second_process(tmp_path):
    target = tmp_path / "worker.lock"
    with ProcessLock(target):
        script = "from platform_app.worker.runtime import ProcessLock; import sys;\ntry:\n with ProcessLock(sys.argv[1]): pass\nexcept RuntimeError: sys.exit(7)"
        result = subprocess.run(
            [str(ROOT / ".venv/Scripts/python.exe"), "-c", script, str(target)],
            cwd=ROOT,
            capture_output=True,
            timeout=10,
        )
        assert result.returncode == 7
    with ProcessLock(target):
        pass


@__import__("pytest").mark.usefixtures("fixture_site")
def test_worker_heartbeat_serial_results_and_evidence(app, assets):
    call = assets["call"]
    pid = assets["project"]["id"]

    def new_case(name, steps):
        case = call("POST", "/test-cases", {"project_id": pid, "name": name}, 201)
        for index, step in enumerate(steps, 1):
            step["step_no"] = index
        call("PUT", f"/test-cases/{case['id']}/steps", {"steps": steps})
        return case["id"]

    long_case = new_case(
        "long heartbeat",
        [
            {"keyword_code": "OPEN", "params": {"path": "/"}},
            {"keyword_code": "WAIT", "params": {"kind": "fixed", "duration_ms": 2400}, "timeout_ms": 3500},
            {"keyword_code": "INPUT", "element_id": assets["element"]["id"], "params": {"value": "actual"}},
            {
                "keyword_code": "ASSERT",
                "element_id": assets["element"]["id"],
                "params": {"kind": "value_equals", "expected": "actual"},
            },
        ],
    )
    failure_case = new_case(
        "ordinary failure",
        [
            {"keyword_code": "OPEN", "params": {"path": "/"}},
            {
                "keyword_code": "ASSERT",
                "element_id": assets["element"]["id"],
                "params": {"kind": "value_equals", "expected": "not present"},
                "timeout_ms": 200,
            },
            {"keyword_code": "CLICK", "element_id": assets["element"]["id"], "params": {}},
        ],
    )
    independent_case = new_case(
        "independent context",
        [
            {"keyword_code": "OPEN", "params": {"path": "/"}},
            {
                "keyword_code": "ASSERT",
                "element_id": assets["element"]["id"],
                "params": {"kind": "value_equals", "expected": ""},
            },
            {"keyword_code": "WAIT", "params": {"kind": "fixed", "duration_ms": 0}, "enabled": False},
        ],
    )
    import uuid

    tasks = []
    for ids in [[long_case, failure_case, independent_case], [independent_case]]:
        task = call(
            "POST",
            "/tasks",
            {"project_id": pid, "case_ids": ids},
            201,
            {"Idempotency-Key": str(uuid.uuid4())},
        )
        call("POST", f"/tasks/{task['id']}/submit", {}, 202)
        tasks.append(task["id"])
    # Execute frozen locators even after the editable asset changes.
    element = assets["element"]
    call(
        "PATCH",
        f"/elements/{element['id']}",
        {
            k: v
            for k, v in {**element, "locator_value": "changed_after_submit"}.items()
            if k not in {"id", "created_at", "page_id", "project_id"}
        },
    )
    prior = app.config["HEARTBEAT_INTERVAL"]
    app.config["HEARTBEAT_INTERVAL"] = 0.2
    worker = Worker(app)
    thread = threading.Thread(target=lambda: worker.run(once=True))
    thread.start()
    saw_heartbeat = False
    deadline = time.monotonic() + 25
    while thread.is_alive() and time.monotonic() < deadline:
        with app.app_context():
            task = db.session.get(Task, tasks[0])
            if task.started_at and task.last_heartbeat and task.last_heartbeat > task.started_at:
                saw_heartbeat = True
        time.sleep(0.15)
    thread.join(timeout=1)
    app.config["HEARTBEAT_INTERVAL"] = prior
    assert not thread.is_alive()
    assert saw_heartbeat
    with app.app_context():
        one, two = [db.session.get(Task, tid) for tid in tasks]
        assert one.status == two.status == "COMPLETED"
        assert one.finished_at <= two.started_at
        cases = db.session.scalars(
            db.select(CaseResult).where(CaseResult.task_id == one.id).order_by(CaseResult.id)
        ).all()
        assert [row.status for row in cases] == ["PASS", "FAIL", "PASS"]
        failed = db.session.scalar(
            db.select(StepResult).where(StepResult.case_result_id == cases[1].id, StepResult.step_no == 2)
        )
        assert (
            failed.error_code == "ASSERTION_FAILED"
            and failed.screenshot_status == "CAPTURED"
            and failed.artifact_id
        )
        tail = db.session.scalar(
            db.select(StepResult).where(StepResult.case_result_id == cases[1].id, StepResult.step_no == 3)
        )
        assert tail.status == "SKIPPED"
        disabled = db.session.scalar(
            db.select(StepResult).where(StepResult.case_result_id == cases[2].id, StepResult.step_no == 3)
        )
        assert disabled.status == "SKIPPED" and disabled.error_code == "STEP_DISABLED"
        assert all(row.finished_at for row in cases)
