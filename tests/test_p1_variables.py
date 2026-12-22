"""P1：运行变量、数据集展开、套件与依赖跳过。"""

import secrets

from platform_app.models import CaseResult, db


def submit(assets, case_ids=None, suite_id=None):
    call = assets["call"]
    body = {"project_id": assets["project"]["id"], "case_ids": case_ids or []}
    if suite_id is not None:
        body["suite_id"] = suite_id
    task = call("POST", "/tasks", body, 201, {"Idempotency-Key": secrets.token_hex(16)})
    return call("POST", f"/tasks/{task['id']}/submit", {}, 202)


def test_undefined_runtime_variable_is_rejected(client, assets, auth):
    case_id, element = assets["case"]["id"], assets["element"]["id"]
    res = client.put(
        f"/api/v1/test-cases/{case_id}/steps",
        json={
            "steps": [
                {
                    "step_no": 1,
                    "keyword_code": "ASSERT",
                    "element_id": element,
                    "params": {"kind": "value_equals", "expected": "${NOT_DECLARED}"},
                }
            ]
        },
        headers=auth(),
    )
    assert res.status_code == 400
    assert res.json["code"] == "VALIDATION_ERROR"


def test_extract_declares_variable_for_later_steps(assets):
    call = assets["call"]
    case_id, element = assets["case"]["id"], assets["element"]["id"]
    call("PATCH", f"/elements/{element}", {
        "name": "Input", "purpose": "", "control_type": "input",
        "locator_type": "id", "locator_value": "name",
        "allowed_actions": ["INPUT", "WAIT", "ASSERT", "CLICK", "EXTRACT"],
        "locators": [], "input_constraints": {}, "sensitive": False, "required": False,
        "enabled": True})
    steps = call(
        "PUT",
        f"/test-cases/{case_id}/steps",
        {
            "steps": [
                {"step_no": 1, "keyword_code": "EXTRACT", "element_id": element,
                 "params": {"var": "DEVICE_CODE", "source": "text", "pattern": "\\d{4}"}},
                {"step_no": 2, "keyword_code": "INPUT", "element_id": element,
                 "params": {"value": "${DEVICE_CODE}"}},
            ]
        },
    )
    assert steps["steps"][0]["keyword_code"] == "EXTRACT"


def test_dataset_expands_case_into_one_result_per_row(assets, app):
    call, project, case = assets["call"], assets["project"], assets["case"]
    dataset = call(
        "POST",
        f"/projects/{project['id']}/datasets",
        {"code": "codes", "name": "编号样本", "columns": ["ASSET_CODE"], "enabled": True},
        201,
    )
    call(
        "PUT",
        f"/datasets/{dataset['id']}/rows",
        {"rows": [
            {"row_no": 1, "values": {"ASSET_CODE": "2017-FX-0004"}, "enabled": True},
            {"row_no": 2, "values": {"ASSET_CODE": "2020-DZ-0001"}, "enabled": True},
        ]},
    )
    call(
        "PATCH",
        f"/test-cases/{case['id']}",
        {"project_id": project["id"], "name": case["name"], "description": "",
         "requires": [], "dataset_id": dataset["id"], "enabled": True},
    )
    call(
        "PUT",
        f"/test-cases/{case['id']}/steps",
        {"steps": [
            {"step_no": 1, "keyword_code": "OPEN", "params": {"path": "/"}},
            {"step_no": 2, "keyword_code": "ASSERT", "element_id": assets["element"]["id"],
             "params": {"kind": "value_equals", "expected": "${ASSET_CODE}"}},
        ]},
    )
    task = submit(assets, [case["id"]])
    with app.app_context():
        rows = db.session.scalars(
            db.select(CaseResult).where(CaseResult.task_id == task["id"]).order_by(CaseResult.id)
        ).all()
        assert [row.dataset_row_no for row in rows] == [1, 2]
        assert all("第" in row.case_name for row in rows)


def test_suite_is_expanded_and_dependency_missing_skips(assets, app):
    call, project, case = assets["call"], assets["project"], assets["case"]
    other = call("POST", "/test-cases", {"project_id": project["id"], "name": "依赖方"}, 201)
    call("PUT", f"/test-cases/{other['id']}/steps",
         {"steps": [{"step_no": 1, "keyword_code": "OPEN", "params": {"path": "/"}}]})
    call("PUT", f"/test-cases/{other['id']}/dependencies", {"depends_on": [case["id"]]})
    suite = call(
        "POST",
        f"/projects/{project['id']}/suites",
        {"code": "smoke", "name": "冒烟", "description": "", "enabled": True},
        201,
    )
    call("PUT", f"/suites/{suite['id']}/cases", {"case_ids": [other["id"], case["id"]]})
    stored = call("GET", f"/suites/{suite['id']}/cases")
    assert stored["case_ids"] == [other["id"], case["id"]]
    # 只提交依赖方：缺失依赖应跳过而不是失败
    task = submit(assets, [other["id"]])
    with app.app_context():
        result = db.session.scalar(db.select(CaseResult).where(CaseResult.task_id == task["id"]))
        assert result.status == "SKIPPED"
        assert result.skip_reason == "CASE_DEPENDENCY_MISSING:%d" % case["id"]

