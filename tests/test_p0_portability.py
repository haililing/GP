"""P0 可移植化：页面键、术语字典、能力跳过、定位器链。"""

import secrets

from platform_app.models import CaseResult, StepResult, Task, db


def submit(assets, steps):
    call = assets["call"]
    case_id = assets["case"]["id"]
    call("PUT", f"/test-cases/{case_id}/steps", {"steps": steps})
    task = call(
        "POST",
        "/tasks",
        {"project_id": assets["project"]["id"], "case_ids": [case_id]},
        201,
        {"Idempotency-Key": secrets.token_hex(16)},
    )
    return call("POST", f"/tasks/{task['id']}/submit", {}, 202)


def element_body(element, **overrides):
    body = {
        key: element[key]
        for key in [
            "name",
            "purpose",
            "control_type",
            "locator_type",
            "locator_value",
            "allowed_actions",
            "input_constraints",
            "sensitive",
            "required",
            "enabled",
        ]
    }
    body["element_key"] = element.get("element_key")
    body["locators"] = element.get("locators") or []
    body.update(overrides)
    return body


def test_open_page_and_term_freeze_into_snapshot(assets, app):
    call, page, element = assets["call"], assets["page"], assets["element"]
    call(
        "PATCH",
        f"/pages/{page['id']}",
        {"name": "Fixture", "page_key": "fixture.page", "purpose": "", "path": "/", "enabled": True},
    )
    call(
        "POST",
        f"/projects/{assets['project']['id']}/terms",
        {"term_key": "status.fixture.ok", "term_value": "完成", "remark": ""},
        201,
    )
    task = submit(
        assets,
        [
            {"step_no": 1, "keyword_code": "OPEN_PAGE", "params": {"page": "fixture.page"}},
            {
                "step_no": 2,
                "keyword_code": "ASSERT",
                "element_id": element["id"],
                "params": {"kind": "text_contains", "expected": {"term": "status.fixture.ok"}},
            },
        ],
    )
    with app.app_context():
        snapshot = db.session.get(Task, task["id"]).snapshot
    steps = snapshot["cases"][0]["steps"]
    assert steps[0]["params"] == {"page": "fixture.page"}
    assert steps[0]["page"]["path"] == "/"
    assert steps[1]["params"]["expected"] == "完成"
    assert steps[1]["term"] == "status.fixture.ok"


def test_unknown_page_key_is_rejected(client, assets, auth):
    case_id = assets["case"]["id"]
    res = client.put(
        f"/api/v1/test-cases/{case_id}/steps",
        json={"steps": [{"step_no": 1, "keyword_code": "OPEN_PAGE", "params": {"page": "missing.page"}}]},
        headers=auth(),
    )
    assert res.status_code == 400
    assert res.json["code"] == "PAGE_KEY_UNKNOWN"


def test_missing_capability_skips_case_instead_of_failing(assets, app):
    call, project, case = assets["call"], assets["project"], assets["case"]
    call(
        "PUT",
        f"/projects/{project['id']}/profile",
        {
            "variant_code": "TEST_A",
            "org_depth": 2,
            "login_strategy": {},
            "locator_strategy": [],
            "capabilities": ["module.loan"],
            "variables": {},
        },
    )
    call(
        "PATCH",
        f"/test-cases/{case['id']}",
        {
            "project_id": project["id"],
            "name": case["name"],
            "description": case["description"],
            "requires": ["module.archive"],
            "enabled": True,
        },
    )
    task = submit(assets, [{"step_no": 1, "keyword_code": "OPEN", "params": {"path": "/"}}])
    with app.app_context():
        result = db.session.scalar(db.select(CaseResult).where(CaseResult.task_id == task["id"]))
        steps = db.session.scalars(
            db.select(StepResult).where(StepResult.case_result_id == result.id)
        ).all()
        assert result.status == "SKIPPED"
        assert result.skip_reason == "CAPABILITY_MISSING:module.archive"
        assert all(step.status == "SKIPPED" for step in steps)


def test_element_locator_chain_is_stored_and_returned(assets):
    call, element = assets["call"], assets["element"]
    updated = call(
        "PATCH",
        f"/elements/{element['id']}",
        element_body(
            element,
            locators=[{"priority": 2, "kind": "css", "value": "#fallback"}],
        ),
    )
    assert updated["locators"] == [{"priority": 2, "kind": "css", "value": "#fallback"}]
    fetched = call("GET", f"/elements/{element['id']}")
    assert fetched["locators"] == [{"priority": 2, "kind": "css", "value": "#fallback"}]
