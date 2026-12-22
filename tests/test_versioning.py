"""用例版本回滚 + 批量改元素：让"重写"这件事便宜且可退。

用例是可重写资产，这个前提只有在"改坏了不心疼"时才成立——所以每条断言都在问
"退得回去吗、退回去之后是不是原样"。
"""

import secrets


def steps_of(client, headers, case_id):
    res = client.get(f"/api/v1/test-cases/{case_id}/steps", headers=headers)
    assert res.status_code == 200, res.json
    return res.json["data"]["steps"]


def put_steps(client, headers, case_id, items, status=200):
    res = client.put(f"/api/v1/test-cases/{case_id}/steps", json={"steps": items}, headers=headers)
    assert res.status_code == status, res.json
    return res.json


def click_step(element_id, step_no=1):
    return {
        "step_no": step_no,
        "keyword_code": "CLICK",
        "element_id": element_id,
        "params": {},
    }


def new_element(client, headers, project_id, page_id, name):
    res = client.post(
        f"/api/v1/pages/{page_id}/elements",
        json={
            "name": name,
            "control_type": "button",
            "locator_type": "css",
            "locator_value": f"#{name}",
            "allowed_actions": ["CLICK", "WAIT", "ASSERT"],
        },
        headers=headers,
    )
    assert res.status_code == 201, res.json
    return res.json["data"]["id"]


def versions_of(client, headers, case_id):
    res = client.get(f"/api/v1/test-cases/{case_id}/versions", headers=headers)
    assert res.status_code == 200, res.json
    return res.json["data"]["items"]


def test_editing_steps_keeps_the_previous_state(assets, client):
    case_id, headers = assets["case"]["id"], assets["headers"]
    element = assets["element"]["id"]

    put_steps(client, headers, case_id, [click_step(element, 1)])
    assert len(versions_of(client, headers, case_id)) == 1  # 空步骤时的样子

    put_steps(client, headers, case_id, [click_step(element, 1), click_step(element, 2)])
    history = versions_of(client, headers, case_id)
    assert len(history) == 2
    assert history[0]["reason"] == "STEPS_REPLACED"
    assert history[0]["steps"] == 1  # 最近一版记的是"改之前有 1 步"


def test_restore_brings_back_steps_and_keeps_a_backup(assets, client):
    case_id, headers = assets["case"]["id"], assets["headers"]
    element = assets["element"]["id"]

    first = [click_step(element, 1)]
    put_steps(client, headers, case_id, first)
    put_steps(client, headers, case_id, [click_step(element, 1), click_step(element, 2)])
    target = versions_of(client, headers, case_id)[0]  # 回到"只有 1 步"之前

    res = client.post(
        f"/api/v1/test-cases/{case_id}/versions/{target['id']}/restore",
        json={},
        headers=headers,
    )
    assert res.status_code == 200, res.json
    assert len(res.json["data"]["steps"]) == 1
    assert len(steps_of(client, headers, case_id)) == 1

    # 撤销本身也能撤销：回滚前先把"当前"（2 步）存了一版
    reasons = [item["reason"] for item in versions_of(client, headers, case_id)]
    assert "RESTORE_BACKUP" in reasons


def test_history_is_capped(assets, client):
    case_id, headers = assets["case"]["id"], assets["headers"]
    element = assets["element"]["id"]
    for index in range(24):
        # 交替 1 步 / 2 步：每次 PUT 都会在写之前存一版
        batch = [click_step(element, 1)] if index % 2 else [click_step(element, 1), click_step(element, 2)]
        put_steps(client, headers, case_id, batch)
    history = versions_of(client, headers, case_id)
    assert len(history) == 20


def test_bulk_replace_touches_every_case_and_makes_each_reversible(assets, client):
    headers, pid = assets["headers"], assets["project"]["id"]
    page_id, element = assets["page"]["id"], assets["element"]["id"]
    target = new_element(client, headers, pid, page_id, "btn_target")

    other_case = client.post(
        "/api/v1/test-cases", json={"project_id": pid, "name": "第二个用例"}, headers=headers
    ).json["data"]["id"]
    put_steps(client, headers, assets["case"]["id"], [click_step(element, 1)])
    put_steps(client, headers, other_case, [click_step(element, 1)])

    res = client.post(
        f"/api/v1/projects/{pid}/cases/bulk-replace-element",
        json={"source_element_id": element, "target_element_id": target},
        headers=headers,
    )
    assert res.status_code == 200, res.json
    assert res.json["data"]["cases"] == 2 and res.json["data"]["steps"] == 2
    assert steps_of(client, headers, assets["case"]["id"])[0]["element_id"] == target
    assert steps_of(client, headers, other_case)[0]["element_id"] == target

    # 每条被改的用例都留了自己的那一版
    for case_id in (assets["case"]["id"], other_case):
        reasons = [item["reason"] for item in versions_of(client, headers, case_id)]
        assert "BULK_ELEMENT_REPLACED" in reasons

    version = next(
        item
        for item in versions_of(client, headers, other_case)
        if item["reason"] == "BULK_ELEMENT_REPLACED"
    )
    client.post(
        f"/api/v1/test-cases/{other_case}/versions/{version['id']}/restore",
        json={},
        headers=headers,
    )
    assert steps_of(client, headers, other_case)[0]["element_id"] == element


def test_bulk_replace_rejects_a_foreign_element(assets, client):
    headers, pid = assets["headers"], assets["project"]["id"]
    other_project = client.post(
        "/api/v1/projects", json={"name": "另一个项目 " + secrets.token_hex(3)}, headers=headers
    ).json["data"]
    other_page = client.post(
        f"/api/v1/projects/{other_project['id']}/pages", json={"name": "p", "path": "/"}, headers=headers
    ).json["data"]
    foreign = new_element(client, headers, other_project["id"], other_page["id"], "outside")
    res = client.post(
        f"/api/v1/projects/{pid}/cases/bulk-replace-element",
        json={"source_element_id": assets["element"]["id"], "target_element_id": foreign},
        headers=headers,
    )
    assert res.status_code == 400


def test_viewer_can_read_versions_but_not_restore(assets, actors, auth, client):
    from tests.test_permissions import grant  # 同一套 fixture，复用授权动作

    owner, case_id, pid = assets["headers"], assets["case"]["id"], assets["project"]["id"]
    put_steps(client, owner, case_id, [click_step(assets["element"]["id"], 1)])
    target = versions_of(client, owner, case_id)[0]

    viewer = auth("other")
    grant(client, owner, pid, actors["other"]["id"], "viewer")
    assert len(versions_of(client, viewer, case_id)) == 1
    blocked = client.post(
        f"/api/v1/test-cases/{case_id}/versions/{target['id']}/restore",
        json={},
        headers=viewer,
    )
    assert blocked.status_code == 403
