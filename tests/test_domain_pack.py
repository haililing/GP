# -*- coding: utf-8 -*-
"""域包导出/导入：搬的是域知识，不搬这台机器的状态。

这组用例只证明三件事：
1. 导出的包能整包导回来，且元素/状态/用例/套件/需求的引用都指向新项目里的新行；
2. 引用不上、关键字不认识、格式不对，都整包拒绝，不留半个项目；
3. 管理员能导出、不能导入（导入的多半是用例内容）。
"""

import copy

from platform_app.models import Project, db


def make_pack(assets):
    """把夹具项目填成一个"有内容"的域：状态、元素定位器、数据集、模板、两条用例、套件、需求。"""
    call, pid = assets["call"], assets["project"]["id"]
    page = assets["page"]
    element = assets["element"]

    state = call(
        "POST",
        f"/pages/{page['id']}/states",
        {"code": "LIST_READY", "name": "列表已加载", "rule": {"match": "all", "conditions": [{"type": "url_contains", "value": "/"}]}},
        201,
    )
    call("PATCH", f"/elements/{element['id']}", {
        "name": "Input", "control_type": "input", "locator_type": "id", "locator_value": "name",
        "allowed_actions": ["INPUT", "WAIT", "ASSERT", "CLICK"],
        "locators": [{"priority": 1, "kind": "css", "value": "#name"}],
        "sensitive": False, "required": True, "enabled": True, "purpose": "",
        "input_constraints": {}, "element_key": None,
    })
    dataset = call("POST", f"/projects/{pid}/datasets", {"code": "people", "name": "人员", "columns": ["NAME"]}, 201)
    call("PUT", f"/datasets/{dataset['id']}/rows", {"rows": [{"row_no": 1, "values": {"NAME": "张三"}}]})
    template = call("POST", "/step-templates", {
        "project_id": pid, "name": "打开首页", "description": "",
        "steps": [{"step_no": 1, "keyword_code": "OPEN", "params": {"path": "/"}, "element_id": None}],
    }, 201)
    second = call("POST", "/test-cases", {"project_id": pid, "name": "Second case"}, 201)
    call("PUT", f"/test-cases/{assets['case']['id']}/steps", {"steps": [
        {"step_no": 1, "keyword_code": "OPEN", "params": {"path": "/"}},
        {"step_no": 2, "keyword_code": "CLICK", "params": {}, "element_id": element["id"],
         "expected_state_id": state["id"]},
    ]})
    call("PUT", f"/test-cases/{second['id']}/dependencies", {"depends_on": [assets["case"]["id"]]})
    suite = call("POST", f"/projects/{pid}/suites", {"code": "smoke", "name": "冒烟"}, 201)
    call("PUT", f"/suites/{suite['id']}/cases", {"case_ids": [assets["case"]["id"], second["id"]]})
    requirement = call("POST", f"/projects/{pid}/requirements", {
        "code": "REQ-1", "domain": "维修", "title": "学生能提交报修",
    }, 201)
    call("PUT", f"/requirements/{requirement['id']}/cases", {"case_ids": [assets["case"]["id"]]})
    return {"state": state, "dataset": dataset, "template": template, "second": second,
            "suite": suite, "requirement": requirement}


def import_pack(client, headers, pack, name="imported pack"):
    return client.post("/api/v1/projects/import-pack", json={"pack": pack, "name": name}, headers=headers)


def test_export_import_roundtrip(client, assets):
    made = make_pack(assets)
    pack = client.get(f"/api/v1/projects/{assets['project']['id']}/pack", headers=assets["headers"]).json["data"]
    assert pack["format"] == "gp-domain-pack" and pack["version"] == 1
    assert [item["local_id"] for item in pack["cases"]] == [1, 2]
    # 步骤引用的是包内局部编号，不是数据库 id
    step = pack["cases"][0]["steps"][1]
    assert step["element"] == pack["elements"][0]["local_id"]
    assert step["expected_state"] == pack["states"][0]["local_id"]

    res = import_pack(client, assets["headers"], pack)
    assert res.status_code == 201, res.json
    data = res.json["data"]
    new_pid = data["project"]["id"]
    assert new_pid != assets["project"]["id"]
    assert data["counts"]["pages"] == 1 and data["counts"]["cases"] == 2
    assert data["counts"]["dataset_rows"] == 1 and data["counts"]["suites"] == 1

    # 新项目自洽：导出的第二条包与第一条结构一致，引用全部落在新项目
    again = client.get(f"/api/v1/projects/{new_pid}/pack", headers=assets["headers"]).json["data"]
    assert again["project"]["name"] == "imported pack"
    assert [item["name"] for item in again["cases"]] == ["Verification case", "Second case"]
    assert again["cases"][0]["steps"][1]["element"] == again["elements"][0]["local_id"]
    assert again["cases"][1]["depends_on"] == [{"case": 1, "var_name": None}]
    assert again["suites"][0]["cases"] == [1, 2]
    assert again["requirements"][0]["cases"] == [1]
    assert again["datasets"][0]["rows"][0]["values"] == {"NAME": "张三"}
    assert again["templates"][0]["steps"][0]["keyword_code"] == "OPEN"
    assert again["elements"][0]["locators"] == [{"priority": 1, "kind": "css", "value": "#name"}]

    # 源项目没被动过
    source = client.get(f"/api/v1/projects/{assets['project']['id']}/pack", headers=assets["headers"]).json["data"]
    assert len(source["cases"]) == 2 and len(source["elements"]) == 1


def test_bad_reference_rejects_whole_pack(client, assets):
    make_pack(assets)
    headers = assets["headers"]
    pack = client.get(f"/api/v1/projects/{assets['project']['id']}/pack", headers=headers).json["data"]
    before = client.get("/api/v1/projects", headers=headers).json["data"]["total"]

    broken = copy.deepcopy(pack)
    broken["cases"][0]["steps"][1]["element"] = 999
    res = import_pack(client, headers, broken, name="must not exist")
    assert res.status_code == 400
    assert res.json["code"] == "PACK_INVALID_REF"
    # 整包回滚：项目没有半落地
    after = client.get("/api/v1/projects", headers=headers).json["data"]["total"]
    assert after == before
    with client.application.app_context():
        assert db.session.scalar(db.select(Project).where(Project.name == "must not exist")) is None


def test_unknown_keyword_and_bad_format(client, assets):
    headers = assets["headers"]
    make_pack(assets)
    pack = client.get(f"/api/v1/projects/{assets['project']['id']}/pack", headers=headers).json["data"]

    wrong = copy.deepcopy(pack)
    wrong["cases"][0]["steps"][0]["keyword_code"] = "NOT_A_KEYWORD"
    res = import_pack(client, headers, wrong, name="bad keyword")
    assert res.status_code == 400 and res.json["code"] == "PACK_UNKNOWN_KEYWORD"

    res = import_pack(client, headers, {"format": "something-else", "version": 1})
    assert res.status_code == 400 and res.json["code"] == "PACK_FORMAT"

    res = import_pack(client, headers, {**pack, "version": 99})
    assert res.status_code == 400 and res.json["code"] == "PACK_FORMAT"


def test_admin_exports_but_cannot_import(client, assets, auth):
    headers = assets["headers"]
    pack = client.get(f"/api/v1/projects/{assets['project']['id']}/pack", headers=headers).json["data"]

    admin = auth("admin")
    read = client.get(f"/api/v1/projects/{assets['project']['id']}/pack", headers=admin)
    assert read.status_code == 200
    res = import_pack(client, admin, pack, name="admin import")
    assert res.status_code == 403 and res.json["code"] == "ADMIN_READONLY_CASES"
