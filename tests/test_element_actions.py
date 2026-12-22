"""元素操作权限与 SELECT 参数：两处"关键字存在但没法用"的缺口。

- `UPLOAD` 一直不在元素允许操作里 → 上传步骤根本存不下来（元素永远配不出 UPLOAD）
- `SELECT` 没有 query → 远程下拉永远选不中（面板要输入后才回选项）

两条都来自平台自证脚本实测，不是推测。
"""

import pytest


def make_page_element(client, headers, project_id, **body):
    page = client.post(
        f"/api/v1/projects/{project_id}/pages", json={"name": "p", "path": "/p"}, headers=headers
    ).json["data"]
    return client.post(f"/api/v1/pages/{page['id']}/elements", json=body, headers=headers)


@pytest.fixture
def element_body():
    return {
        "name": "文件输入",
        "control_type": "input",
        "locator_type": "css",
        "locator_value": "input[type=file]",
        "allowed_actions": ["UPLOAD"],
    }


def test_upload_is_allowed_on_file_inputs(assets, client, element_body):
    res = make_page_element(client, assets["headers"], assets["project"]["id"], **element_body)
    assert res.status_code == 201, res.json
    assert "UPLOAD" in res.json["data"]["allowed_actions"]


def test_upload_is_rejected_on_selects(assets, client, element_body):
    body = {**element_body, "control_type": "element_select", "allowed_actions": ["UPLOAD"]}
    res = make_page_element(client, assets["headers"], assets["project"]["id"], **body)
    assert res.status_code == 400


def test_select_query_is_accepted_and_validated(assets, client):
    select = make_page_element(
        client,
        assets["headers"],
        assets["project"]["id"],
        name="下拉",
        control_type="element_select",
        locator_type="css",
        locator_value=".el-select",
        allowed_actions=["SELECT"],
    ).json["data"]
    case = assets["case"]["id"]
    base = {
        "step_no": 1,
        "keyword_code": "SELECT",
        "element_id": select["id"],
        "params": {"by": "label", "option": "某选项", "query": "某"},
    }
    ok = client.put(f"/api/v1/test-cases/{case}/steps", json={"steps": [base]}, headers=assets["headers"])
    assert ok.status_code == 200, ok.json

    bad = {**base, "params": {"by": "label", "option": "某选项", "query": ""}}
    rejected = client.put(
        f"/api/v1/test-cases/{case}/steps", json={"steps": [bad]}, headers=assets["headers"]
    )
    assert rejected.status_code == 400


def test_select_step_still_requires_a_select_element(assets, client):
    """query 是给 element_select 用的：把这个步骤挂到普通输入框上仍然要被拒。"""
    case = assets["case"]["id"]
    step = {
        "step_no": 1,
        "keyword_code": "SELECT",
        "element_id": assets["element"]["id"],  # fixture 里是 input
        "params": {"by": "label", "option": "某选项"},
    }
    res = client.put(f"/api/v1/test-cases/{case}/steps", json={"steps": [step]}, headers=assets["headers"])
    assert res.status_code == 400


def test_hover_and_scroll_are_configurable(assets, client):
    """HOVER / SCROLL 曾经配不出来：它们不在「允许操作」的许可集合里，
    而校验又要求这两个关键字必须引用元素——两处互相锁死，关键字有实现却永远用不上。
    """
    for action, control in (("HOVER", "button"), ("SCROLL", "text")):
        res = make_page_element(
            client,
            assets["headers"],
            assets["project"]["id"],
            name=f"{action} 目标",
            control_type=control,
            locator_type="css",
            locator_value=".target",
            allowed_actions=[action],
        )
        assert res.status_code == 201, res.json
        assert action in res.json["data"]["allowed_actions"]


def test_hover_step_can_be_saved(assets, client):
    """配得出来还不够，步骤也要存得下。"""
    element = make_page_element(
        client,
        assets["headers"],
        assets["project"]["id"],
        name="悬停目标",
        control_type="button",
        locator_type="css",
        locator_value=".menu-trigger",
        allowed_actions=["HOVER"],
    ).json["data"]
    step = {"step_no": 1, "keyword_code": "HOVER", "element_id": element["id"], "params": {}}
    res = client.put(
        f"/api/v1/test-cases/{assets['case']['id']}/steps",
        json={"steps": [step]},
        headers=assets["headers"],
    )
    assert res.status_code == 200, res.json


def test_steps_validate_route_matches_generate(assets, client):
    """新路径叫 validate，旧路径 generate 留着兼容，两者行为一致。"""
    steps = [
        {
            "step_no": 1,
            "keyword_code": "INPUT",
            "element_id": assets["element"]["id"],
            "params": {"value": "abc"},
        }
    ]
    for path in ("/steps/validate", "/steps/generate"):
        res = client.post(
            f"/api/v1{path}?project_id={assets['project']['id']}",
            json={"steps": steps},
            headers=assets["headers"],
        )
        assert res.status_code == 200, (path, res.json)
