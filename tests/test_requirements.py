"""需求覆盖矩阵：需求 → 用例 → 最近一次结果。

这一组只验三件事，都是"矩阵会不会说谎"的关键：
1) 没关联用例 = UNTESTED，不是 PASS，也不是 NOT_RUN；
2) 关联了但没跑 = NOT_RUN，跑了失败 = FAIL，全部 PASS 才算 PASS；
3) 覆盖口径三拆各自独立：有关联 / 跑过 / 通过，不能用一个数混着报。
"""

import uuid
from datetime import timedelta

from platform_app.models import CaseResult, Task, TaskCase, db, now


def create_requirement(assets, code="A-REQ-01", domain="借用归还"):
    return assets["call"](
        "POST",
        f"/projects/{assets['project']['id']}/requirements",
        {"code": code, "title": "学生能申请借用", "domain": domain, "priority": "P0"},
        201,
    )


def matrix(assets):
    return assets["call"]("GET", f"/projects/{assets['project']['id']}/requirements/matrix")


def add_result(client, actors, pid, case_id, status, minutes_ago=0):
    """直接写一条已完成结果：这里验的是聚合口径，不必真的跑一次浏览器。"""
    with client.application.app_context():
        task = Task(
            project_id=pid,
            created_by=actors["tester"]["id"],
            idempotency_key=str(uuid.uuid4()),
            request_hash="matrix",
            case_ids=[case_id],
            status="COMPLETED",
        )
        db.session.add(task)
        db.session.flush()
        task_case = TaskCase(
            task_id=task.id,
            case_id=case_id,
            case_no=1,
            case_run_id=str(uuid.uuid4())[:16],
            snapshot={},
        )
        db.session.add(task_case)
        db.session.flush()
        db.session.add(
            CaseResult(
                task_id=task.id,
                task_case_id=task_case.id,
                case_name="case",
                status=status,
                finished_at=now() - timedelta(minutes=minutes_ago),
            )
        )
        db.session.commit()
        return task.id


def test_requirement_crud_and_duplicate_code(client, assets):
    call = assets["call"]
    pid = assets["project"]["id"]
    req = create_requirement(assets)
    assert req["case_ids"] == []
    assert req["enabled"] is True

    listing = call("GET", f"/projects/{pid}/requirements")
    assert [row["code"] for row in listing["items"]] == ["A-REQ-01"]

    dup = client.post(
        "/api/v1" + f"/projects/{pid}/requirements",
        json={"code": "A-REQ-01", "title": "重复编码"},
        headers=assets["headers"],
    )
    assert dup.status_code == 409, dup.json
    assert dup.json["code"] == "REQUIREMENT_CODE_TAKEN"

    call("PATCH", f"/requirements/{req['id']}", {"code": "A-REQ-01", "title": "改名后的需求", "domain": "借用归还"})
    assert call("GET", f"/requirements/{req['id']}")["title"] == "改名后的需求"

    call("DELETE", f"/requirements/{req['id']}")
    assert call("GET", f"/requirements/{req['id']}")["enabled"] is False
    # 停用的需求不再进矩阵：它已经不是这一轮要验的东西
    assert matrix(assets)["summary"]["total"] == 0


def test_untested_when_no_case_linked(assets):
    create_requirement(assets)
    data = matrix(assets)
    assert data["items"][0]["status"] == "UNTESTED"
    assert data["summary"]["untested"] == 1
    assert data["summary"]["requirement_coverage"] == {"covered": 0, "total": 1}
    assert data["summary"]["execution_coverage"]["covered"] == 0


def test_linked_but_not_run_is_not_run(assets):
    req = create_requirement(assets)
    cid = assets["case"]["id"]
    assets["call"]("PUT", f"/requirements/{req['id']}/cases", {"case_ids": [cid]})
    data = matrix(assets)
    item = data["items"][0]
    assert item["status"] == "NOT_RUN"
    assert [case["id"] for case in item["cases"]] == [cid]
    assert data["summary"]["requirement_coverage"] == {"covered": 1, "total": 1}
    assert data["summary"]["execution_coverage"]["covered"] == 0


def test_pass_then_later_fail_wins(client, assets, actors):
    req = create_requirement(assets)
    cid = assets["case"]["id"]
    pid = assets["project"]["id"]
    assets["call"]("PUT", f"/requirements/{req['id']}/cases", {"case_ids": [cid]})

    add_result(client, actors, pid, cid, "PASS", minutes_ago=10)
    assert matrix(assets)["items"][0]["status"] == "PASS"

    # 更晚的一次失败必须覆盖更早的通过：矩阵显示"最近一次事实"，不是最好的一次
    add_result(client, actors, pid, cid, "FAIL", minutes_ago=1)
    data = matrix(assets)
    assert data["items"][0]["status"] == "FAIL"
    assert data["summary"]["pass_coverage"]["covered"] == 0


def test_disabled_case_does_not_cover_requirement(assets):
    req = create_requirement(assets)
    cid = assets["case"]["id"]
    assets["call"]("PUT", f"/requirements/{req['id']}/cases", {"case_ids": [cid]})
    assets["call"]("DELETE", f"/test-cases/{cid}")
    data = matrix(assets)
    assert data["items"][0]["status"] == "UNTESTED"
    assert data["summary"]["requirement_coverage"]["covered"] == 0


def test_cross_project_case_cannot_be_linked(client, assets):
    req = create_requirement(assets)
    other = assets["call"]("POST", "/projects", {"name": "另一个项目"}, 201)
    foreign = assets["call"]("POST", "/test-cases", {"project_id": other["id"], "name": "外部用例"}, 201)
    res = client.put(
        "/api/v1" + f"/requirements/{req['id']}/cases",
        json={"case_ids": [foreign["id"]]},
        headers=assets["headers"],
    )
    assert res.status_code == 404, res.json
