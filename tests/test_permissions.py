"""项目协作与权限分级：跨项目 404、项目内 403、三级能力边界。

每条都对应 `docs/permissions-design.md` §6 验收清单里的一行。
"""

import secrets


def fresh_key():
    return {"Idempotency-Key": secrets.token_hex(16)}


def grant(client, headers, project_id, user_id, role, status=201):
    res = client.post(
        f"/api/v1/projects/{project_id}/members",
        json={"user_id": user_id, "role": role},
        headers=headers,
    )
    assert res.status_code == status, res.json
    return res.json["data"]


def make_task(client, headers, project_id, case_id):
    # 用例至少要有一个启用步骤，任务才建得出来
    steps = client.put(
        f"/api/v1/test-cases/{case_id}/steps",
        json={"steps": [{"step_no": 1, "keyword_code": "OPEN", "params": {"path": "/"}}]},
        headers=headers,
    )
    assert steps.status_code == 200, steps.json
    res = client.post(
        "/api/v1/tasks",
        json={"project_id": project_id, "case_ids": [case_id]},
        headers={**headers, **fresh_key()},
    )
    assert res.status_code == 201, res.json
    return res.json["data"]["id"]


def error_of(response):
    body = response.json
    return {"code": body["code"], "message": body["message"], "data": body["data"]}


def test_cross_project_is_404_and_indistinguishable_from_missing(assets, actors, auth, client):
    """不让人探到"这个项目存在"——两种 404 必须一模一样。"""
    other = auth("other")
    hidden = client.get(f"/api/v1/projects/{assets['project']['id']}", headers=other)
    missing = client.get("/api/v1/projects/999999", headers=other)
    assert hidden.status_code == missing.status_code == 404
    assert error_of(hidden) == error_of(missing)


def test_viewer_reads_but_cannot_write(assets, actors, auth, client):
    """viewer：能看报告与页面，不能提交任务、不能改用例。"""
    owner, pid = assets["headers"], assets["project"]["id"]
    other = auth("other")
    grant(client, owner, pid, actors["other"]["id"], "viewer", status=201)

    assert client.get(f"/api/v1/projects/{pid}/pages", headers=other).status_code == 200
    assert client.get(f"/api/v1/projects/{pid}", headers=other).json["data"]["role"] == "viewer"

    blocked = client.post(
        f"/api/v1/projects/{pid}/pages",
        json={"name": "viewer 不该建出来的页面", "path": "/x"},
        headers=other,
    )
    assert blocked.status_code == 403 and blocked.json["code"] == "FORBIDDEN"

    assert (
        client.post(
            "/api/v1/tasks",
            json={"project_id": pid, "case_ids": [assets["case"]["id"]]},
            headers={**other, **fresh_key()},
        ).status_code
        == 403
    )


def test_editor_edits_but_environment_members_schedules_are_owner_only(assets, actors, auth, client):
    """三条刻意不给 editor 的能力，逐条钉住。"""
    owner, pid = assets["headers"], assets["project"]["id"]
    other = auth("other")
    grant(client, owner, pid, actors["other"]["id"], "editor")

    patched = client.patch(
        f"/api/v1/pages/{assets['page']['id']}",
        json={"name": "editor 改过的页面", "path": "/", "enabled": True},
        headers=other,
    )
    assert patched.status_code == 200, patched.json

    # 环境：读得到（跑任务要用），改不了（网络边界）
    assert client.get(f"/api/v1/projects/{pid}/environment", headers=other).status_code == 200
    assert (
        client.put(
            f"/api/v1/projects/{pid}/environment",
            json={"base_url": "http://127.0.0.1:5199", "allowed_origins": ["http://evil.example.com"]},
            headers=other,
        ).status_code
        == 403
    )
    # 成员管理
    assert client.get(f"/api/v1/projects/{pid}/members", headers=other).status_code == 403
    # 定时回归
    assert client.get(f"/api/v1/projects/{pid}/schedules", headers=other).status_code == 403
    assert (
        client.post(
            f"/api/v1/projects/{pid}/schedules",
            json={"name": "editor 不该建出来的计划", "case_ids": [], "interval_seconds": 3600},
            headers=other,
        ).status_code
        == 403
    )


def test_editor_cancels_only_own_task(assets, actors, auth, client):
    owner, pid = assets["headers"], assets["project"]["id"]
    other = auth("other")
    grant(client, owner, pid, actors["other"]["id"], "editor")

    mine = make_task(client, other, pid, assets["case"]["id"])
    theirs = make_task(client, owner, pid, assets["case"]["id"])

    assert client.post(f"/api/v1/tasks/{mine}/cancel", json={"reason": "自己提交的"}, headers=other).status_code == 200
    blocked = client.post(f"/api/v1/tasks/{theirs}/cancel", json={"reason": "别人的"}, headers=other)
    assert blocked.status_code == 403 and blocked.json["message"] == "只能取消自己提交的任务"
    assert client.post(
        f"/api/v1/tasks/{mine}/cancel", json={"reason": "项目所有者也只取消本人任务"}, headers=owner
    ).status_code == 403
    assert (
        client.post(f"/api/v1/tasks/{theirs}/cancel", json={"reason": "owner 收尾"}, headers=owner).status_code
        == 200
    )


def test_admin_reaches_any_project(assets, actors, auth, client):
    admin, pid = auth("admin"), assets["project"]["id"]
    assert client.get(f"/api/v1/projects/{pid}", headers=admin).json["data"]["role"] == "viewer"
    assert client.get(f"/api/v1/projects/{pid}/members", headers=admin).status_code == 200
    assert (
        client.put(
            f"/api/v1/projects/{pid}/environment",
            json={"base_url": "http://127.0.0.1:5199", "allowed_origins": ["http://127.0.0.1:5199"]},
            headers=admin,
        ).status_code
        == 403
    )


def test_admin_observes_and_cancels_but_cannot_start_tests(assets, auth, client):
    admin, pid, cid = auth("admin"), assets["project"]["id"], assets["case"]["id"]
    tid = make_task(client, assets["headers"], pid, cid)
    for path, payload in (
        ("/projects", {"name": "只允许测试人员创建"}),
        ("/tasks", {"project_id": pid, "case_ids": [cid]}),
        (f"/tasks/{tid}/submit", {}),
        (f"/test-cases/{cid}/probe", {"step_no": 1}),
        (f"/elements/{assets['element']['id']}/validate", {}),
        ("/schedules/999999/run-now", {}),
    ):
        assert client.post(
            "/api/v1" + path, json=payload, headers={**admin, **fresh_key()}
        ).status_code == 403, path
    assert client.get(f"/api/v1/tasks/{tid}/results", headers=admin).status_code == 200
    assert client.get(f"/api/v1/tasks/{tid}/logs", headers=admin).status_code == 200
    stopped = client.post(f"/api/v1/tasks/{tid}/cancel", json={"reason": "监控处置"}, headers=admin)
    assert stopped.status_code == 200
    assert stopped.json["data"]["status"] == "CANCELLED"


def test_task_history_includes_membership_and_can_filter_my_submissions(assets, actors, auth, client):
    owner, editor, pid = assets["headers"], auth("other"), assets["project"]["id"]
    grant(client, owner, pid, actors["other"]["id"], "editor")
    mine = make_task(client, editor, pid, assets["case"]["id"])
    theirs = make_task(client, owner, pid, assets["case"]["id"])
    path = f"/api/v1/tasks?project_id={pid}"

    def ids(url):
        res = client.get(url, headers=editor)
        assert res.status_code == 200, res.json
        return {item["id"] for item in res.json["data"]["items"]}

    assert ids(path) == {mine, theirs}
    assert ids(path + "&mine=true") == {mine}
    assert mine in ids("/api/v1/tasks?mine=true")
    assert client.post(f"/api/v1/tasks/{theirs}/submit", json={}, headers=editor).status_code == 403
    client.delete(f"/api/v1/projects/{pid}/members/{actors['other']['id']}", headers=owner)
    assert client.get(path, headers=editor).status_code == 404
    assert mine not in ids("/api/v1/tasks?mine=true")


def test_admin_can_assign_project_ownership_without_editing_project_content(assets, actors, auth, client):
    from platform_app.models import Project, db

    admin, pid = auth("admin"), assets["project"]["id"]
    path = f"/api/v1/projects/{pid}"
    assert client.patch(path, json={"name": "不可改", "owner_id": actors["other"]["id"]}, headers=admin).status_code == 403
    assert client.patch(path, json={"owner_id": actors["other"]["id"]}, headers=admin).status_code == 403
    with client.application.app_context():
        db.session.get(Project, pid).owner_id = actors["admin"]["id"]
        db.session.commit()
    assert client.patch(path, json={"owner_id": actors["admin"]["id"]}, headers=admin).status_code == 400
    handed_over = client.patch(path, json={"owner_id": actors["other"]["id"]}, headers=admin)
    assert handed_over.status_code == 200, handed_over.json
    assert handed_over.json["data"]["role"] == "viewer"
    assert handed_over.json["data"]["name"] == assets["project"]["name"]
    assert client.get(path, headers=auth("other")).json["data"]["role"] == "owner"


def test_head_requests_do_not_enter_write_handlers(assets, auth, client):
    for headers in (assets["headers"], auth("admin")):
        result = client.open("/api/v1/projects", method="HEAD", json={"name": "HEAD must not create"}, headers=headers)
        assert result.status_code == 200
        assert result.data == b""
    projects = client.get("/api/v1/projects", headers=assets["headers"]).json["data"]["items"]
    assert all(item["name"] != "HEAD must not create" for item in projects)


def test_project_list_shows_member_projects_with_role(assets, actors, auth, client):
    owner, pid = assets["headers"], assets["project"]["id"]
    other = auth("other")
    before = client.get("/api/v1/projects", headers=other).json["data"]
    assert all(item["id"] != pid for item in before["items"])

    grant(client, owner, pid, actors["other"]["id"], "viewer")
    after = client.get("/api/v1/projects", headers=other).json["data"]
    row = next(item for item in after["items"] if item["id"] == pid)
    assert row["role"] == "viewer"


def test_member_removal_takes_effect_immediately(assets, actors, auth, client):
    owner, pid = assets["headers"], assets["project"]["id"]
    other = auth("other")
    grant(client, owner, pid, actors["other"]["id"], "editor")
    assert client.get(f"/api/v1/projects/{pid}", headers=other).status_code == 200

    removed = client.delete(f"/api/v1/projects/{pid}/members/{actors['other']['id']}", headers=owner)
    assert removed.status_code == 200
    # 不重登、不刷新 token：下一个请求就该 404
    assert client.get(f"/api/v1/projects/{pid}", headers=other).status_code == 404


def test_secret_values_are_never_readable_even_by_editor(assets, actors, auth, client):
    owner, pid = assets["headers"], assets["project"]["id"]
    other = auth("other")
    grant(client, owner, pid, actors["other"]["id"], "editor")

    created = client.post(
        f"/api/v1/projects/{pid}/secrets",
        json={"name": "sut_password", "value": "should-never-come-back"},
        headers=other,
    )
    assert created.status_code == 201, created.json
    assert "value" not in created.json["data"] and "ciphertext" not in created.json["data"]

    listed = client.get(f"/api/v1/projects/{pid}/secrets", headers=other)
    assert listed.status_code == 200
    for item in listed.json["data"]["items"]:
        assert "value" not in item and "ciphertext" not in item
    assert "should-never-come-back" not in listed.text


def test_owner_transfer_needs_manage_and_keeps_one_source_of_truth(assets, actors, auth, client):
    owner, pid = assets["headers"], assets["project"]["id"]
    other = auth("other")
    grant(client, owner, pid, actors["other"]["id"], "editor")

    denied = client.patch(f"/api/v1/projects/{pid}", json={"name": "改名", "owner_id": actors["other"]["id"]}, headers=other)
    assert denied.status_code == 403

    moved = client.patch(
        f"/api/v1/projects/{pid}",
        json={"name": "改名", "owner_id": actors["other"]["id"]},
        headers=owner,
    )
    assert moved.status_code == 200, moved.json
    # 转移之后调用者已经不是这个项目的人了：响应如实反映"你现在没有角色"
    assert moved.json["data"]["role"] is None

    # 旧 owner 不再有任何权限；新 owner 的成员行被清掉（两处表达同一件事就会漂移）
    assert client.get(f"/api/v1/projects/{pid}", headers=owner).status_code == 404
    members = client.get(f"/api/v1/projects/{pid}/members", headers=other).json["data"]
    assert members["owner"]["user_id"] == actors["other"]["id"]
    assert all(item["user_id"] != actors["other"]["id"] for item in members["items"])
