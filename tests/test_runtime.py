import subprocess
import threading
import time
import uuid
from pathlib import Path

import pytest
from test_engine import fixture_site  # noqa: F401

from platform_app.factory import ROOT
from platform_app.models import Artifact, CaseResult, StepResult, Task, db
from platform_app.worker.evidence import image_stats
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


@pytest.mark.usefixtures("fixture_site")
def test_step_evidence_comes_from_the_session_page(app, assets):
    """命名会话页上的步骤，current_url 与截图必须来自那张页。

    旧实现拿 runtime 的默认页取证：步骤 `session != default` 时 engine 会新建 context+page，
    默认页从头到尾停在 `about:blank`，于是 current_url 全是 about:blank、产物是一张纯白 PNG
    （P6 的 483 步全中）。这条用例用真浏览器把两件事一起钉住：地址是夹具站，产物有像素。
    """
    call = assets["call"]
    pid = assets["project"]["id"]
    case = call("POST", "/test-cases", {"project_id": pid, "name": "named session evidence"}, 201)
    steps = [
        {"keyword_code": "OPEN", "params": {"path": "/"}, "session": "alt"},
        {
            "keyword_code": "ASSERT",
            "element_id": assets["element"]["id"],
            "params": {"kind": "value_equals", "expected": "not present"},
            "session": "alt",
            "timeout_ms": 300,
        },
    ]
    for index, step in enumerate(steps, 1):
        step["step_no"] = index
    call("PUT", f"/test-cases/{case['id']}/steps", {"steps": steps})
    task = call(
        "POST",
        "/tasks",
        {"project_id": pid, "case_ids": [case["id"]]},
        201,
        {"Idempotency-Key": str(uuid.uuid4())},
    )
    call("POST", f"/tasks/{task['id']}/submit", {}, 202)
    Worker(app).run(once=True)

    with app.app_context():
        result = db.session.scalar(
            db.select(CaseResult).where(CaseResult.task_id == task["id"])
        )
        rows = db.session.scalars(
            db.select(StepResult)
            .where(StepResult.case_result_id == result.id)
            .order_by(StepResult.step_no)
        ).all()
        opened, failed = rows
        assert opened.current_url == "http://127.0.0.1:5199/", "证据必须取活动会话页的地址"
        assert failed.status == "FAIL"
        assert failed.current_url == "http://127.0.0.1:5199/"
        assert failed.screenshot_status == "CAPTURED", failed.screenshot_reason
        artifact = db.session.get(Artifact, failed.artifact_id)
        assert artifact is not None and artifact.size_bytes > 0
        path = Path(app.config["STORAGE_ROOT"], artifact.relative_path)
        assert path.is_file()
        stats = image_stats(path)
        if stats is not None:  # Pillow 在就算这一道：纯白帧的方差是 0
            assert stats["variance"] > 1, f"产物不该是纯白帧：{stats}"


@pytest.mark.usefixtures("fixture_site")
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
