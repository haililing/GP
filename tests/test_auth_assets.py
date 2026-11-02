from flask_jwt_extended import create_access_token, decode_token

from platform_app.models import AuthSession, User, db


def csrf(client):
    return {"X-CSRF-TOKEN": client.get_cookie("csrf_refresh_token").value}


def test_auth_rotation_replay_logout(client, auth, app):
    headers = auth()
    assert client.get("/api/v1/auth/me", headers=headers).status_code == 200
    old_cookie = client.get_cookie("refresh_token_cookie", path="/api/v1/auth").value
    old_csrf = client.get_cookie("csrf_refresh_token").value
    assert client.post("/api/v1/auth/refresh", json={}).status_code == 401
    res = client.post("/api/v1/auth/refresh", json={}, headers=csrf(client))
    assert res.status_code == 200
    new_cookie = client.get_cookie("refresh_token_cookie", path="/api/v1/auth").value
    assert old_cookie != new_cookie
    client.set_cookie("refresh_token_cookie", old_cookie, path="/api/v1/auth")
    assert client.post("/api/v1/auth/refresh", json={}, headers={"X-CSRF-TOKEN": old_csrf}).status_code == 401
    client.set_cookie("refresh_token_cookie", new_cookie, path="/api/v1/auth")
    with app.app_context():
        payload = decode_token(res.json["data"]["access_token"])
        from datetime import timedelta

        expired = create_access_token(
            identity=payload["sub"],
            additional_claims={"sid": payload["sid"]},
            expires_delta=timedelta(seconds=-5),
        )
    assert (
        client.post(
            "/api/v1/auth/logout", json={}, headers={**csrf(client), "Authorization": "Bearer " + expired}
        ).status_code
        == 200
    )
    assert client.get("/api/v1/auth/me", headers=headers).status_code == 401
    assert client.get_cookie("refresh_token_cookie", path="/api/v1/auth") is None


def test_login_origin_json_roles(client, actors, auth):
    assert client.get("/api/v1/projects").status_code == 401
    assert (
        client.post(
            "/api/v1/auth/login", json={"username": actors["tester"]["username"], "password": "wrong"}
        ).status_code
        == 401
    )
    assert (
        client.post(
            "/api/v1/auth/login",
            json={"username": "x", "password": "x"},
            headers={"Origin": "http://evil.invalid"},
        ).status_code
        == 403
    )
    assert client.post("/api/v1/auth/login", data="{}").status_code == 400
    assert client.get("/api/v1/settings/execution", headers=auth()).status_code == 403
    assert client.get("/api/v1/settings/execution", headers=auth("admin")).status_code == 200
    assert (
        client.patch(
            "/api/v1/keywords/OPEN", json={"description": "x", "enabled": True}, headers=auth()
        ).status_code
        == 403
    )


def test_disabled_or_revoked_session(client, auth, app):
    headers = auth()
    with app.app_context():
        payload = decode_token(headers["Authorization"][7:])
        row = db.session.get(User, int(payload["sub"]))
        row.enabled = False
        db.session.commit()
    assert client.get("/api/v1/auth/me", headers=headers).status_code == 401
    assert client.post("/api/v1/auth/refresh", json={}, headers=csrf(client)).status_code == 401
    with app.app_context():
        assert db.session.get(AuthSession, payload["sid"]) is not None


def test_crud_ownership_http(client, assets, auth):
    own = assets
    other = auth("other")
    for path in [
        f"/projects/{own['project']['id']}",
        f"/pages/{own['page']['id']}",
        f"/elements/{own['element']['id']}",
        f"/test-cases/{own['case']['id']}",
    ]:
        assert client.get("/api/v1" + path, headers=other).status_code == 404
        assert client.delete("/api/v1" + path, headers=other).status_code == 404
    assert client.get("/api/v1/projects", headers=other).json["data"]["total"] == 0
    assert client.get(f"/api/v1/projects/{own['project']['id']}", headers=auth("admin")).status_code == 200


def test_schema_rule_steps_atomic(client, assets):
    call = assets["call"]
    pid, page, element, case = [assets[k]["id"] for k in ["project", "page", "element", "case"]]
    call("POST", f"/pages/{page}/states", {"code": "Bad", "name": "invalid", "rule": {}}, 400)
    call(
        "POST",
        f"/pages/{page}/states",
        {"code": "Bad", "name": "invalid", "rule": {"match": "all", "conditions": []}},
        400,
    )
    state = call(
        "POST",
        f"/pages/{page}/states",
        {
            "code": "Ready",
            "name": "ready",
            "rule": {"match": "all", "conditions": [{"type": "element_visible", "element_id": element}]},
        },
        201,
    )
    good = [
        {
            "step_no": 1,
            "keyword_code": "INPUT",
            "element_id": element,
            "params": {"value": "AI_AUTO_TEST_${CASE_RUN_ID}"},
            "expected_state_id": state["id"],
        }
    ]
    call("PUT", f"/test-cases/{case}/steps", {"steps": good})
    call(
        "PUT",
        f"/test-cases/{case}/steps",
        {"steps": [{**good[0], "params": {"value": "${__import__('os')}"}}]},
        400,
    )
    saved = call("GET", f"/test-cases/{case}/steps")["steps"]
    assert saved[0]["params"] == good[0]["params"]
    call("DELETE", f"/elements/{element}", status=409)
    call("DELETE", f"/states/{state['id']}", status=409)
    generated = call("POST", f"/steps/generate?project_id={pid}", {"steps": good})
    assert generated["steps"][0]["keyword_code"] == "INPUT"
    call(
        "PUT",
        f"/projects/{pid}/environment",
        {"base_url": "http://example.com", "allowed_origins": ["http://example.com"]},
        400,
    )


def test_cross_project_references_and_secrets(client, assets, auth):
    call = assets["call"]
    second = call("POST", "/projects", {"name": "Other own project"}, 201)
    assert call("GET", f"/projects/{second['id']}/environment") is None
    case = call("POST", "/test-cases", {"project_id": second["id"], "name": "Cross reference"}, 201)
    call(
        "PUT",
        f"/test-cases/{case['id']}/steps",
        {
            "steps": [
                {"step_no": 1, "keyword_code": "CLICK", "element_id": assets["element"]["id"], "params": {}}
            ]
        },
        400,
    )
    secret = call(
        "POST",
        f"/projects/{assets['project']['id']}/secrets",
        {"name": "ruoyi.password", "value": "sensitive-test-value"},
        201,
    )
    assert "value" not in secret and "ciphertext" not in secret and secret["configured"]
    rows = call("GET", f"/projects/{assets['project']['id']}/secrets")
    assert "sensitive-test-value" not in str(rows)
    assert (
        client.get(f"/api/v1/projects/{assets['project']['id']}/secrets", headers=auth("other")).status_code
        == 404
    )
