"""只在 conftest 限定的独立测试库中创建清理样本。"""

import pytest


@pytest.fixture
def resources(client, auth):
    headers = auth()

    def call(method, path, data=None, status=200, as_user=None):
        result = client.open("/api/v1" + path, method=method, json=data, headers=as_user or headers)
        assert result.status_code == status, result.json
        return result.json["data"]

    pid = call("POST", "/projects", {"name": "AI_AUTO_TEST_LIFECYCLE"}, 201)["id"]
    return call, pid, f"/projects/{pid}/lifecycle/"


def purge(call, path):
    preview = call("GET", path)
    assert not preview["blockers"], preview
    assert call("DELETE", path, {"confirmation": preview["confirmation"]})["deleted"]


def test_login_before_catalog(resources):
    import secrets
    call, pid, _ = resources
    url = f"/projects/{pid}"
    login = dict(role_key="student", username="AI_AUTO_TEST_student", password=secrets.token_urlsafe())
    for bad in ("//external", "/../admin", "/login?x", "/login", "/login/"):
        call("POST", url + "/login-accounts", {**login, "paths": {"success_path": bad}}, 400)
    assert not call("GET", url + "/roles")["items"]
    call("POST", url + "/login-accounts", {**login, "paths": {}}, 201)
    assert not call("GET", url + "/pages")["items"]
    assert call("GET", url + "/profile")["login_strategy"] == {"login_path": "/login", "success_path": "/index"}
    paths = {"login_path": "/entry", "success_path": "/home"}
    call("PUT", url + "/login-paths", paths)
    call("POST", url + "/asset-catalog", {}, 201)
    assert call("GET", url + "/profile")["login_strategy"] == paths


def test_catalog_install_once(resources):
    call, pid, _ = resources
    path = f"/projects/{pid}/asset-catalog"
    assert call("POST", path, {}, 201)["pages"] > 1
    call("POST", path, {}, 400)
    assert call("GET", f"/projects/{pid}/profile")["login_strategy"]["login_path"] == "/login"


def test_audit_survives_unlink(resources, app):
    from platform_app.models import Project, RunLog, Task, db
    from platform_app.workspace_admin import detach_audit_links

    _, pid, _ = resources
    with app.app_context():
        task = Task(project_id=pid, created_by=db.session.get(Project, pid).owner_id,
                    case_ids=[], idempotency_key="AI_AUTO_TEST_reset", request_hash="0"*64)
        db.session.add(task)
        db.session.flush()
        event = RunLog(source="AUDIT", event="AI_AUTO_TEST_reset", level="INFO",
                       message="AI_AUTO_TEST_reset", task_id=task.id, details={"keep": True})
        db.session.add(event)
        db.session.flush()
        detach_audit_links()
        assert event.task_id is None
        assert event.details == {"keep": True, "archived_refs": {"task_id": task.id}}
        db.session.rollback()


def test_empty_project_restore_and_delete(resources, auth):
    call, pid, root = resources
    path = root + f"project/{pid}"
    call("GET", path, status=404, as_user=auth("other"))
    call("DELETE", path, {}, 403, as_user=auth("admin"))
    preview = call("GET", path)
    archived = call("PATCH", path, {"action": "archive"})
    assert archived["archived_at"] and not archived["enabled"]
    assert not any(p["id"] == pid for p in call("GET", "/projects")["items"])
    call("DELETE", path, {"confirmation": preview["confirmation"]}, 409)
    assert not call("PATCH", path, {"action": "restore"})["enabled"]
    assert call("PATCH", path, {"action": "enable"})["enabled"]
    purge(call, path)
    call("GET", path, status=404)


def test_recheck_and_no_cascade(resources):
    call, pid, root = resources
    project = root + f"project/{pid}"
    check = call("GET", project)
    page = call("POST", f"/projects/{pid}/pages", {"name": "AI_AUTO_TEST_PAGE", "path": "/"}, 201)
    call("DELETE", project, {"confirmation": check["confirmation"]}, 409)
    page_id = page["id"]
    element = call(
        "POST",
        f"/pages/{page_id}/elements",
        {
            "name": "AI_AUTO_TEST_ELEMENT",
            "control_type": "text",
            "locator_type": "css",
            "locator_value": "body",
            "allowed_actions": ["ASSERT"],
            "locators": [{"priority": 1, "kind": "id", "value": "content"}],
        },
        201,
    )
    eid = element["id"]
    ep = root + f"element/{eid}"
    assert call("GET", ep)["included"]
    call("DELETE", f"/elements/{eid}")
    assert call("GET", root + f"page/{page_id}")["blockers"]
    purge(call, ep)
    purge(call, root + f"page/{page_id}")
    purge(call, project)


def test_environment_dataset_case_and_archive(resources):
    call, pid, root = resources
    url = "http://127.0.0.1:5199"
    env = call("PUT", f"/projects/{pid}/environment", {"base_url": url, "allowed_origins": [url]})
    dataset = call(
        "POST",
        f"/projects/{pid}/datasets",
        {"name": "AI_AUTO_TEST_DATA", "code": "sample", "columns": ["CODE"]},
        201,
    )
    case = call(
        "POST",
        "/test-cases",
        {"name": "AI_AUTO_TEST_CASE", "project_id": pid, "dataset_id": dataset["id"]},
        201,
    )
    cp = root + "case/" + str(case["id"])
    dp = root + "dataset/" + str(dataset["id"])
    ep = root + "environment/" + str(env["id"])
    assert call("PATCH", cp, {"action": "archive"})["archived_at"]
    assert call("GET", dp)["blockers"] and call("GET", ep)["blockers"]
    call("PATCH", cp, {"action": "restore"})
    purge(call, cp)
    purge(call, dp)
    purge(call, ep)
    purge(call, root + f"project/{pid}")


def test_logical_page_reference_and_versions(resources):
    call, pid, root = resources
    url = "http://127.0.0.1:5199"
    call("PUT", f"/projects/{pid}/environment", {"base_url": url, "allowed_origins": [url]})
    page = call(
        "POST",
        f"/projects/{pid}/pages",
        {"name": "AI_AUTO_TEST_PAGE", "page_key": "device.list", "path": "/list"},
        201,
    )
    case = call("POST", "/test-cases", {"name": "AI_AUTO_TEST_CASE", "project_id": pid}, 201)
    step = {"step_no": 1, "keyword_code": "OPEN_PAGE", "params": {"page": "device.list"}}
    path = f"/test-cases/{case['id']}/steps"
    call("PUT", path, {"steps": [step]})
    pp = root + "page/" + str(page["id"])
    assert call("GET", pp)["blockers"][0]["label"] == "打开页面的用例"
    call("PUT", path, {"steps": [{"step_no": 1, "keyword_code": "OPEN", "params": {"path": "/"}}]})
    assert call("GET", pp)["blockers"][0]["label"] == "用例版本"
    assert call("GET", root + "case/" + str(case["id"]))["blockers"]
    schedule = call(
        "POST",
        f"/projects/{pid}/schedules",
        {"name": "AI_AUTO_TEST_SCHEDULE", "case_ids": [case["id"]], "interval_seconds": 3600},
        201,
    )
    call("PATCH", root + f"project/{pid}", {"action": "archive"}, 409)
    call("PATCH", root + f"case/{case['id']}", {"action": "archive"}, 409)
    call("DELETE", f"/schedules/{schedule['id']}")


def test_disabled_template_and_state_protect_elements(resources):
    call, pid, root = resources
    url = "http://127.0.0.1:5199"
    env = call("PUT", f"/projects/{pid}/environment", {"base_url": url, "allowed_origins": [url]})
    page = call("POST", f"/projects/{pid}/pages", {"name": "AI_AUTO_TEST_PAGE"}, 201)
    base = f"/pages/{page['id']}"
    element = call(
        "POST",
        base + "/elements",
        {
            "name": "AI_AUTO_TEST_BUTTON",
            "control_type": "button",
            "locator_type": "id",
            "locator_value": "submit",
            "allowed_actions": ["CLICK"],
        },
        201,
    )
    eid = element["id"]
    state = call(
        "POST",
        base + "/states",
        {
            "name": "AI_AUTO_TEST_READY",
            "code": "ready",
            "rule": {"match": "all", "conditions": [{"type": "element_visible", "element_id": eid}]},
        },
        201,
    )
    template = call(
        "POST",
        "/step-templates",
        {
            "project_id": pid,
            "name": "AI_AUTO_TEST_TEMPLATE",
            "steps": [
                {
                    "step_no": 1,
                    "element_id": eid,
                    "keyword_code": "CLICK",
                    "params": {},
                    "precondition_state_id": state["id"],
                }
            ],
        },
        201,
    )
    call("DELETE", f"/step-templates/{template['id']}")
    sp = root + f"state/{state['id']}"
    assert call("GET", sp)["blockers"]
    assert len(call("GET", root + f"element/{eid}")["blockers"]) == 2
    purge(call, root + f"template/{template['id']}")
    purge(call, sp)
    purge(call, root + f"element/{eid}")
    purge(call, root + f"page/{page['id']}")
    purge(call, root + f"environment/{env['id']}")
    purge(call, root + f"project/{pid}")
