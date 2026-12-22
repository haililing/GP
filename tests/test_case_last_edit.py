"""用例的"最后改动"：管理员只读 + 用例项目内共享之后，这是唯一的追溯手段。

版本表存的是**改动前**的快照，所以最新一版记录的是"谁、什么时候、因为什么动作"改的这一次。
没有版本必须返回 None——把创建人当成改动人就是错的信息，而错的信息比没有更糟。
"""

from datetime import datetime, timedelta

from platform_app.models import CaseResult, Task, db
from test_findings import make_run


def listing(call, pid):
    return {row["id"]: row for row in call("GET", f"/test-cases?project_id={pid}")["items"]}


def test_new_case_has_no_last_edit(assets):
    call = assets["call"]
    cid = assets["case"]["id"]
    row = listing(call, assets["project"]["id"])[cid]
    assert row["last_edit"] is None
    assert row["enabled_step_count"] == 0
    # 详情与列表口径必须一致，否则抽屉里显示"改过"、列表显示"没改过"
    assert call("GET", f"/test-cases/{cid}")["last_edit"] is None


def test_patch_records_editor_and_reason(assets, actors):
    call, case = assets["call"], assets["case"]
    call("PATCH", f"/test-cases/{case['id']}", {"project_id": assets["project"]["id"], "name": "改名后"})
    row = listing(call, assets["project"]["id"])[case["id"]]
    edit = row["last_edit"]
    assert edit["by"] == actors["tester"]["username"]
    assert edit["by_id"] == actors["tester"]["id"]
    assert edit["reason"] == "CASE_EDITED"
    assert edit["at"].endswith("Z")


def test_steps_replace_updates_the_same_field(assets):
    call, case = assets["call"], assets["case"]
    call(
        "PUT",
        f"/test-cases/{case['id']}/steps",
        {"steps": [
            {"step_no": 1, "keyword_code": "OPEN", "params": {"path": "/"}},
            {"step_no": 2, "keyword_code": "OPEN", "params": {"path": "/"}, "enabled": False},
        ]},
    )
    row = listing(call, assets["project"]["id"])[case["id"]]
    assert row["step_count"] == 2
    assert row["enabled_step_count"] == 1
    assert row["last_edit"]["reason"] == "STEPS_REPLACED"


def test_last_editor_follows_the_person_not_the_creator(assets, client, auth, actors):
    """换一个人改，by 必须跟着换——这条是"不是创建人"的鉴别力所在。"""
    call, case = assets["call"], assets["case"]
    # 另一个测试人员必须是项目成员：非成员按设计是 404（不泄露项目存在）
    call(
        "POST",
        f"/projects/{assets['project']['id']}/members",
        {"user_id": actors["other"]["id"], "role": "editor"},
        201,
    )
    other = auth("other")
    res = client.open(
        "/api/v1" + f"/test-cases/{case['id']}",
        method="PATCH",
        json={"project_id": assets["project"]["id"], "name": "别人改的"},
        headers=other,
    )
    assert res.status_code == 200, res.json
    edit = listing(call, assets["project"]["id"])[case["id"]]["last_edit"]
    assert edit["by"] == actors["other"]["username"]
    assert edit["by_id"] == actors["other"]["id"]


def test_creation_left_no_version(assets, client, auth):
    """建用例不应该顺手写一版：版本表只放"曾经"，建的时候没有曾经。"""
    call = assets["call"]
    case = call("POST", "/test-cases", {"project_id": assets["project"]["id"], "name": "新用例"}, 201)
    assert call("GET", f"/test-cases/{case['id']}/versions")["total"] == 0
    assert listing(call, assets["project"]["id"])[case["id"]]["last_edit"] is None


def test_case_listing_shows_latest_formal_case_result(app, assets):
    pid, cid = assets["project"]["id"], assets["case"]["id"]
    call = assets["call"]
    assert listing(call, pid)[cid]["last_result"] is None
    official, official_result = make_run(app, pid, cid)
    diagnostic, diagnostic_result = make_run(app, pid, cid, status="FAIL")
    with app.app_context():
        finished = datetime(2026, 12, 11, 7)
        db.session.get(CaseResult, official_result).finished_at = finished
        db.session.get(CaseResult, diagnostic_result).finished_at = finished + timedelta(seconds=1)
        db.session.get(Task, diagnostic).kind = "LOCATOR_CHECK"
        db.session.commit()

    assert listing(call, pid)[cid]["last_result"] == {
        "last_task_id": official,
        "last_status": "PASS",
        "last_finished_at": "2026-12-11T07:00:00Z",
    }
