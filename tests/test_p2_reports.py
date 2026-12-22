"""P2：重复执行、flaky 统计、失败归因、证据包。"""

import io
import secrets
import zipfile

from platform_app.models import CaseResult, Task, TaskCase, db


def make_task(assets, case_id, repeat=1):
    call = assets["call"]
    task = call(
        "POST", "/tasks",
        {"project_id": assets["project"]["id"], "case_ids": [case_id], "repeat": repeat},
        201, {"Idempotency-Key": secrets.token_hex(16)},
    )
    return call("POST", f"/tasks/{task['id']}/submit", {}, 202)


def test_repeat_expands_into_multiple_rounds(assets, app):
    call, case = assets["call"], assets["case"]
    call("PUT", f"/test-cases/{case['id']}/steps",
         {"steps": [{"step_no": 1, "keyword_code": "OPEN", "params": {"path": "/"}}]})
    task = make_task(assets, case["id"], repeat=3)
    with app.app_context():
        rounds = db.session.scalars(
            db.select(TaskCase.repeat_no).where(TaskCase.task_id == task["id"]).order_by(TaskCase.case_no)
        ).all()
        assert list(rounds) == [1, 2, 3]
        assert db.session.get(Task, task["id"]).repeat_count == 3


def test_flaky_report_flags_mixed_outcomes(assets, app):
    call, project, case = assets["call"], assets["project"], assets["case"]
    call("PUT", f"/test-cases/{case['id']}/steps",
         {"steps": [{"step_no": 1, "keyword_code": "OPEN", "params": {"path": "/"}}]})
    task = make_task(assets, case["id"], repeat=2)
    with app.app_context():
        rows = db.session.scalars(
            db.select(CaseResult).where(CaseResult.task_id == task["id"]).order_by(CaseResult.id)
        ).all()
        rows[0].status = "PASS"
        rows[1].status = "FAIL"
        rows[1].failure_category = "LOCATOR"
        db.session.commit()
    report = call("GET", f"/reports/flaky?project_id={project['id']}&days=30")
    assert report["summary"]["cases"] >= 1
    names = [item["case"] for item in report["flaky"]]
    assert case["name"] in names
    attr = call("GET", f"/reports/attribution?project_id={project['id']}&days=30")
    assert attr["total_results"] >= 2
    assert attr["by_failure_category"]


def test_evidence_bundle_is_a_zip_with_results(client, assets):
    call, case = assets["call"], assets["case"]
    call("PUT", f"/test-cases/{case['id']}/steps",
         {"steps": [{"step_no": 1, "keyword_code": "OPEN", "params": {"path": "/"}}]})
    task = make_task(assets, case["id"])
    res = client.get(
        f"/api/v1/tasks/{task['id']}/evidence", headers=assets["headers"]
    )
    assert res.status_code == 200
    assert res.headers["Content-Type"].startswith("application/zip")
    with zipfile.ZipFile(io.BytesIO(res.data)) as bundle:
        names = bundle.namelist()
        assert "results.json" in names and "manifest.json" in names

