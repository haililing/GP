"""管理员可以查阅跨项目测试资产，测试人员负责项目配置与执行。"""

CASE_DENIED = "ADMIN_READONLY_CASES"
OPEN_STEP = {"step_no": 1, "keyword_code": "OPEN", "params": {"path": "/"}}


def denied(client, headers, method, path, data=None):
    res = client.open(
        "/api/v1" + path,
        method=method,
        json={} if data is None else data,
        headers=headers,
    )
    assert res.status_code == 403, f"{method} {path} -> {res.status_code} {res.json}"
    assert res.json["code"] == CASE_DENIED, (method, path, res.json)
    return res


def fixtures_for_ban(assets):
    """测试人员先准备套件与模板：管理员要改的东西必须先存在，否则 403 可能是 404 变的。"""
    pid = assets["project"]["id"]
    cid = assets["case"]["id"]
    suite = assets["call"](
        "POST", f"/projects/{pid}/suites", {"code": "smoke", "name": "冒烟"}, 201
    )
    template = assets["call"](
        "POST", "/step-templates", {"project_id": pid, "name": "登录准备", "steps": [OPEN_STEP]}, 201
    )
    return pid, cid, suite["id"], template["id"]


def test_admin_cannot_touch_case_content(client, assets, auth):
    pid, cid, _, template_id = fixtures_for_ban(assets)
    admin = auth("admin")
    element_id = assets["element"]["id"]

    denied(client, admin, "POST", "/test-cases", {"project_id": pid, "name": "管理员新建"})
    denied(client, admin, "PATCH", f"/test-cases/{cid}", {"project_id": pid, "name": "管理员改名"})
    denied(client, admin, "DELETE", f"/test-cases/{cid}")
    denied(client, admin, "PUT", f"/test-cases/{cid}/steps", {"steps": [OPEN_STEP]})
    denied(client, admin, "PUT", f"/test-cases/{cid}/dependencies", {"depends_on": []})
    denied(client, admin, "POST", f"/test-cases/{cid}/copy", {"name": "管理员复制"})
    # 版本号故意给一个不存在的值：禁令必须在查版本之前生效，否则状态码会泄露版本存不存在
    denied(client, admin, "POST", f"/test-cases/{cid}/versions/999999/restore", {})
    denied(
        client,
        admin,
        "POST",
        f"/projects/{pid}/cases/bulk-replace-element",
        {"source_element_id": element_id, "target_element_id": element_id},
    )
    denied(client, admin, "POST", f"/step-templates/{template_id}/apply", {"case_id": cid, "insert_after": None})

    # 拒绝要真的没发生：用例还在，名字也没变
    still = assets["call"]("GET", f"/test-cases?project_id={pid}")
    assert [row["id"] for row in still["items"]] == [cid]
    assert still["items"][0]["name"] == assets["case"]["name"]


def test_admin_cannot_edit_suites_or_generate_authz_cases(client, assets, auth):
    pid, cid, sid, _ = fixtures_for_ban(assets)
    admin = auth("admin")

    denied(client, admin, "POST", f"/projects/{pid}/suites", {"code": "admin", "name": "管理员建套件"})
    denied(client, admin, "PATCH", f"/suites/{sid}", {"code": "smoke", "name": "管理员改名"})
    denied(client, admin, "DELETE", f"/suites/{sid}")
    denied(client, admin, "PUT", f"/suites/{sid}/cases", {"case_ids": [cid]})
    denied(client, admin, "POST", f"/projects/{pid}/authz/generate", {"role": "student"})

    assert assets["call"]("GET", f"/projects/{pid}/suites")["total"] == 1
    assert assets["call"]("GET", f"/suites/{sid}")["enabled"] is True
    assert assets["call"]("GET", f"/suites/{sid}")["case_ids"] == []


def test_admin_reads_project_assets_and_manages_platform_settings(client, assets, auth):
    pid, cid, _, template_id = fixtures_for_ban(assets)
    admin = auth("admin")

    assert client.get(f"/api/v1/test-cases?project_id={pid}", headers=admin).status_code == 200
    assert client.get(f"/api/v1/test-cases/{cid}/steps", headers=admin).status_code == 200
    assert client.get(f"/api/v1/test-cases/{cid}/versions", headers=admin).status_code == 200
    assert client.get(f"/api/v1/projects/{pid}/suites", headers=admin).status_code == 200

    created = client.post(
        "/api/v1/step-templates",
        json={"project_id": pid, "name": "管理员建的模板", "steps": [OPEN_STEP]},
        headers=admin,
    )
    assert created.status_code == 403
    patched = client.patch(
        f"/api/v1/step-templates/{template_id}",
        json={"project_id": pid, "name": "管理员改的模板", "steps": [OPEN_STEP]},
        headers=admin,
    )
    assert patched.status_code == 403
    validated = client.post(
        f"/api/v1/steps/validate?project_id={pid}", json={"steps": [OPEN_STEP]}, headers=admin
    )
    assert validated.status_code == 403
    config = client.get("/api/v1/settings/execution", headers=admin)
    assert config.status_code == 200
    assert client.put("/api/v1/settings/execution", json=config.json["data"], headers=admin).status_code == 200


def test_tester_keeps_the_same_writes(client, assets):
    """同一批路径对测试人员必须仍然可用——禁令是按角色分的，不是按路径砍的。"""
    pid, cid, sid, template_id = fixtures_for_ban(assets)

    fresh = assets["call"]("POST", "/test-cases", {"project_id": pid, "name": "测试人员新建"}, 201)
    assets["call"]("PATCH", f"/test-cases/{fresh['id']}", {"project_id": pid, "name": "改名"}, 200)
    assets["call"]("PUT", f"/test-cases/{cid}/steps", {"steps": [OPEN_STEP]}, 200)
    assets["call"]("POST", f"/test-cases/{cid}/copy", {"name": "副本"}, 201)
    assets["call"]("PUT", f"/suites/{sid}/cases", {"case_ids": [cid]}, 200)
    assets["call"]("POST", f"/step-templates/{template_id}/apply", {"case_id": cid, "insert_after": None}, 200)
    assets["call"]("POST", f"/projects/{pid}/suites", {"code": "smoke2", "name": "第二套"}, 201)

def test_admin_reads_requirements_but_cannot_change_them(client, assets, auth):
    pid, cid = assets["project"]["id"], assets["case"]["id"]
    admin = auth("admin")
    created = assets["call"](
        "POST",
        f"/projects/{pid}/requirements",
        {"code": "A-REQ-ADMIN", "title": "项目测试需求", "domain": "借用"},
        201,
    )
    rid = created["id"]
    assert client.get(f"/api/v1/requirements/{rid}", headers=admin).status_code == 200
    denied(
        client,
        admin,
        "POST",
        f"/projects/{pid}/requirements",
        {"code": "A-REQ-NEW", "title": "尝试创建", "domain": "借用"},
    )
    denied(client, admin, "PUT", f"/requirements/{rid}/cases", {"case_ids": [cid]})
    patched = client.patch(
        "/api/v1" + f"/requirements/{rid}",
        json={"code": "A-REQ-ADMIN", "title": "管理员改标题", "domain": "借用"},
        headers=admin,
    )
    assert patched.status_code == 403
