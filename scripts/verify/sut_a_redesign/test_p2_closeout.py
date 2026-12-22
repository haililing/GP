"""P2 收尾验收：转派、代理审批、取消、代填确认、专家论证、经费释放、待办口径。

对应 business-spec §3.3 / §4 / §5.1；每条都打真实接口，不动测试夹具之外的数据。
"""

from __future__ import annotations

import secrets

import pytest

from scripts.verify.sut_a_redesign.test_purchase import PurchaseFixture, NECESSITY, FUND_OWNER, FINANCE, COLLEGE

pytestmark = pytest.mark.p2

ARGUMENT = "ARGUMENT"
SCHOOL = "SCHOOL"


def uid(client, alias: str) -> int:
    """别名 → 真实 user_id。

    ``client.user_id()`` 按 ``sys_user.user_name`` 精确查；夹具账号的真实登录名是
    ``ai_are_*``，别名只存在于 ``.local/a-redesign-runtime.json``。直接传别名会
    “用户不存在”，把接口缺陷和夹具写错混在一起。
    """
    return client.user_id(client.runtime.creds(alias)[0])


@pytest.fixture(scope="module")
def pf(client):
    fixture = PurchaseFixture(client, "P2C" + secrets.token_hex(4).upper())
    yield fixture
    result = fixture.cleanup()
    print("cleanup:", result)
    assert result["remaining_purchase"] == 0, f"收尾夹具未清理干净: {result}"


def _pending_codes(pf, alias, purchase_id):
    return [t["nodeCode"] for t in pf.pending_tasks(alias) if t["businessId"] == purchase_id]


def _task_by_code(client, purchase_id, node_code):
    rows = client.db_read(
        "SELECT t.task_id t_id, t.version t_ver, t.status t_status FROM asset_approval_task t "
        "JOIN asset_approval_instance i ON i.instance_id=t.instance_id "
        "WHERE i.business_id=%s AND t.node_code=%s ORDER BY t.node_index", (purchase_id, node_code))
    return rows


def test_pending_queue_only_current_node(client, pf):
    """待办只给当前可执行节点；后续节点在详情里是「等待」，不能出现在待办队列。"""
    created = pf.create(total=150000.0, title_suffix="-queue")
    pf.submit(created["purchaseId"])

    assert _pending_codes(pf, "lab_manager01", created["purchaseId"]) == [NECESSITY], "当前节点应只有必要性"
    # 校级审批人此时不该拿到任何待办（论证/校级都还没轮到）
    assert _pending_codes(pf, "schappr", created["purchaseId"]) == [], \
        f"未到达的节点出现在待办里: {_pending_codes(pf, 'schappr', created['purchaseId'])}"

    detail = pf.detail(created["purchaseId"])
    waiting = [n["nodeCode"] for n in detail.get("waitingNodes") or []]
    assert ARGUMENT in waiting and SCHOOL in waiting, f"详情应显示后续等待节点，实际 {waiting}"
    assert detail.get("argument", {}).get("required") is True, "15 万应需要专家论证"

    # 越序：直接决定未到达的论证节点必须 409
    rows = _task_by_code(client, created["purchaseId"], ARGUMENT)
    assert rows, "论证任务应已生成（只是未轮到）"
    status, body = client.api_as("schappr", "POST", f"/asset/approval/tasks/{rows[0]['t_id']}/decision", {
        "decision": "APPROVE", "comment": "越序尝试", "version": int(rows[0]["t_ver"]),
        "idempotencyKey": f"{pf.run_key}-ooo-{rows[0]['t_id']}",
    })
    assert status == 409, f"越序审批应 409，实际 {status} {body}"

    # 走完前四节点后，校级才进入待办
    pf.decide("lab_manager01", pf.task_for("lab_manager01", created["purchaseId"], NECESSITY))
    pf.decide("teacher01", pf.task_for("teacher01", created["purchaseId"], FUND_OWNER))
    pf.decide("finance", pf.task_for("finance", created["purchaseId"], FINANCE))
    pf.decide("appr101", pf.task_for("appr101", created["purchaseId"], COLLEGE))
    assert _pending_codes(pf, "schappr", created["purchaseId"]) == [], \
        "论证未完成前校级不应进入待办"
    pf.detail(created["purchaseId"])


def test_argument_flow_required_before_school(client, pf):
    """论证是真流程：组员 → 逐人表态 → 组长结论 → 校级才可批。"""
    created = pf.create(total=120000.0, title_suffix="-arg")
    pid = created["purchaseId"]
    pf.submit(pid)
    pf.decide("lab_manager01", pf.task_for("lab_manager01", pid, NECESSITY))
    pf.decide("teacher01", pf.task_for("teacher01", pid, FUND_OWNER))
    pf.decide("finance", pf.task_for("finance", pid, FINANCE))
    pf.decide("appr101", pf.task_for("appr101", pid, COLLEGE))

    detail = pf.detail(pid)
    arg = detail.get("argument") or {}
    assert arg.get("required") is True and arg.get("status") == "PENDING", arg

    # 组员必须合法：申请人/代填人不能进论证组
    status, body = client.api_as("clerk101", "POST", f"/asset/purchases/{pid}/argument/members", {
        "members": [{"userId": uid(client, "teacher01"), "memberRole": "CHAIR"},
                    {"userId": uid(client, "clerk102"), "memberRole": "MEMBER"}],
        "version": arg.get("version", 0),
        "idempotencyKey": f"{pf.run_key}-arg-bad-{pid}",
    })
    assert status in (400, 403), f"申请人不得进入论证组，实际 {status} {body}"

    status, body = client.api_as("clerk101", "POST", f"/asset/purchases/{pid}/argument/members", {
        "members": [{"userId": uid(client, "technician01"), "memberRole": "CHAIR"},
                    {"userId": uid(client, "appr102"), "memberRole": "MEMBER"}],
        "version": arg.get("version", 0),
        "idempotencyKey": f"{pf.run_key}-arg-set-{pid}",
    })
    assert status == 200 and body.get("code") == 200, body

    # 组员逐个表态
    for alias in ("technician01", "appr102"):
        status, body = client.api_as(alias, "POST", f"/asset/purchases/{pid}/argument/opinion", {
            "opinion": f"{alias} 意见：技术方案可行，建议分两批采购",
            "idempotencyKey": f"{pf.run_key}-arg-op-{alias}-{pid}",
        })
        assert status == 200 and body.get("code") == 200, body

    # 组长给结论（组员未表态完之前不能给，这里已全部表态）
    task = pf.task_for("technician01", pid, ARGUMENT)
    status, body = client.api_as("technician01", "POST", f"/asset/approval/tasks/{task['taskId']}/decision", {
        "decision": "APPROVE", "comment": "论证结论：通过，建议两批到货",
        "version": task["version"], "idempotencyKey": f"{pf.run_key}-arg-concl-{pid}",
    })
    assert status == 200 and body.get("code") == 200, body

    detail = pf.detail(pid)
    assert detail["argument"]["status"] == "CONCLUDED" and detail["argument"]["conclusion"] == "PASS", \
        detail["argument"]
    assert len(detail["argument"]["members"]) == 2, detail["argument"]
    assert all(m.get("opinion") for m in detail["argument"]["members"]), "成员意见应逐人落库"
    # 论证通过后校级才进入待办
    assert _pending_codes(pf, "schappr", pid) == [SCHOOL], _pending_codes(pf, "schappr", pid)


def test_reassign_requires_scope_and_independence(client, pf):
    created = pf.create(total=9000.0, title_suffix="-reassign")
    pid = created["purchaseId"]
    pf.submit(pid)
    task = pf.task_for("lab_manager01", pid, NECESSITY)

    # 申请人自己不能转派
    status, body = client.api_as("teacher01", "POST", f"/asset/approval/tasks/{task['taskId']}/reassign", {
        "toUserId": uid(client, "appr101"), "reason": "越权转派",
        "version": task["version"], "idempotencyKey": f"{pf.run_key}-ra-bad-{pid}",
    })
    assert status == 403, f"申请人不能转派，实际 {status} {body}"

    # 推进到学院节点：必要性负责人可用时只能由该负责人处理，转派不出第二个合法接任者，
    # 所以转派的岗位/范围校验放在 COLLEGE 节点上验证。
    pf.decide("lab_manager01", task)
    pf.decide("teacher01", pf.task_for("teacher01", pid, FUND_OWNER))
    pf.decide("finance", pf.task_for("finance", pid, FINANCE))
    college_task = pf.task_for("appr101", pid, COLLEGE)

    # 转派给不满足原节点岗位/范围的人（跨院审批人）→ 拒绝
    status, body = client.api_as("clerk101", "POST", f"/asset/approval/tasks/{college_task['taskId']}/reassign", {
        "toUserId": uid(client, "appr102"), "reason": "跨院接任",
        "version": college_task["version"], "idempotencyKey": f"{pf.run_key}-ra-cross-{pid}",
    })
    assert status in (400, 403, 409), f"跨院/不满足节点岗位的接任应被拒，实际 {status} {body}"

    # 合法转派：学院经办转给同学院另一名合格审批人（dual 是合法兼岗）
    status, body = client.api_as("clerk101", "POST", f"/asset/approval/tasks/{college_task['taskId']}/reassign", {
        "toUserId": uid(client, "dual"), "reason": "原审批人出差，转交同学院兼岗审批人",
        "version": college_task["version"], "idempotencyKey": f"{pf.run_key}-ra-ok-{pid}",
    })
    assert status == 200 and body.get("code") == 200, body
    assert _pending_codes(pf, "appr101", pid) == [], "转派后原审批人不应再有该待办"
    assert _pending_codes(pf, "dual", pid) == [COLLEGE], "新接任者应看到该待办"
    pf.decide("dual", pf.task_for("dual", pid, COLLEGE))


def test_delegation_needs_approval_then_grants_eligibility(client, pf):
    created = pf.create(total=11000.0, title_suffix="-delegate")
    pid = created["purchaseId"]
    pf.submit(pid)
    pf.decide("lab_manager01", pf.task_for("lab_manager01", pid, NECESSITY))
    pf.decide("teacher01", pf.task_for("teacher01", pid, FUND_OWNER))
    pf.decide("finance", pf.task_for("finance", pid, FINANCE))

    # 未批准的代理不生效：appr102（机械学院）不能批信息学院的任务
    status, body = client.api_as("appr102", "POST",
                                 f"/asset/approval/tasks/{pf.task_for('appr101', pid, COLLEGE)['taskId']}/decision",
                                 {"decision": "APPROVE", "comment": "无代理尝试",
                                  "version": int(pf.task_for("appr101", pid, COLLEGE)["version"]),
                                  "idempotencyKey": f"{pf.run_key}-dlg-pre-{pid}"})
    assert status in (403, 404), f"无代理时不应能批，实际 {status} {body}"

    status, body = client.api_as("appr101", "POST", "/asset/approval/delegations", {
        "delegateUserId": uid(client, "appr102"),
        "roleKey": "asset_college_approver", "scopeType": "COLLEGE", "scopeId": 1,
        "validFrom": "2026-12-01", "validTo": "2027-12-31",
        "reason": f"AI_AUTO_TEST_AREDESIGN_{pf.run_key} 请假代理验收",
        "idempotencyKey": f"{pf.run_key}-dlg-{pid}",
    })
    assert status == 200 and body.get("code") == 200, body
    delegate_id = body["data"]["delegateId"]

    # 未经上级确认，仍不生效
    status, body = client.api_as("appr102", "POST",
                                 f"/asset/approval/tasks/{pf.task_for('appr101', pid, COLLEGE)['taskId']}/decision",
                                 {"decision": "APPROVE", "comment": "代理未生效",
                                  "version": int(pf.task_for("appr101", pid, COLLEGE)["version"]),
                                  "idempotencyKey": f"{pf.run_key}-dlg-mid-{pid}"})
    assert status in (403, 404), f"代理待批准时不应生效，实际 {status} {body}"

    status, body = client.api_as("schappr", "POST", f"/asset/approval/delegations/{delegate_id}/decide", {
        "decision": "APPROVE", "comment": "同意请假代理", "version": 0,
        "idempotencyKey": f"{pf.run_key}-dlg-ok-{pid}",
    })
    assert status == 200 and body.get("code") == 200, body

    # 生效后可以代批（同一节点只批一次）
    task = pf.task_for("appr101", pid, COLLEGE)
    status, body = client.api_as("appr102", "POST", f"/asset/approval/tasks/{task['taskId']}/decision", {
        "decision": "APPROVE", "comment": "代理批准：证据齐全",
        "version": task["version"], "idempotencyKey": f"{pf.run_key}-dlg-dec-{pid}",
    })
    assert status == 200 and body.get("code") == 200, body
    detail = pf.detail(pid)
    assert detail["status"] == "APPROVED", f"代理批准后应已批准，实际 {detail['status']}"


def test_proxy_fill_requires_applicant_confirm(client, pf):
    """学院资产员代填后，必须本人确认才能提交；代填者不能替本人确认。"""
    teacher_id = uid(client, "teacher01")
    status, body = client.api_as("clerk101", "POST", "/asset/purchases", {
        "title": f"AI_AUTO_TEST_AREDESIGN_{pf.run_key} 代填申请",
        "labId": 1, "purpose": "AI_AUTO_TEST_AREDESIGN 代填：老师口头提出，经办录入",
        "planDate": "2027-03-01", "fundProjectId": pf.fund_project(),
        "applicantUserId": teacher_id, "version": 0,
        "idempotencyKey": f"{pf.run_key}-proxy-{secrets.token_hex(2)}",
        "lines": [{"itemName": "代填设备", "quantity": 1, "unitPrice": 5000}],
    })
    assert status == 200 and body.get("code") == 200, body
    pid = int(body["data"]["purchaseId"])
    pf.ids.append(pid)

    detail = pf.detail(pid, "clerk101")
    assert detail["applicantUserId"] == teacher_id, "代填必须保留真实申请人"
    assert detail.get("canConfirm") is False, "代填者不能自己确认"
    status, body = client.api_as("clerk101", "POST", f"/asset/purchases/{pid}/submit", {
        "version": detail["version"], "idempotencyKey": f"{pf.run_key}-proxy-sub-{pid}"})
    assert status == 409, f"未确认不得提交，实际 {status} {body}"

    status, body = client.api_as("clerk101", "POST", f"/asset/purchases/{pid}/confirm", {
        "version": detail["version"], "idempotencyKey": f"{pf.run_key}-proxy-cf-bad-{pid}"})
    assert status in (403, 404), f"代填者不能替本人确认，实际 {status} {body}"

    me = pf.detail(pid, "teacher01")
    assert me.get("canConfirm") is True, "本人应能确认"
    status, body = client.api_as("teacher01", "POST", f"/asset/purchases/{pid}/confirm", {
        "version": me["version"], "idempotencyKey": f"{pf.run_key}-proxy-cf-{pid}"})
    assert status == 200 and body.get("code") == 200, body
    resubmitted = pf.detail(pid, "teacher01")
    status, body = client.api_as("teacher01", "POST", f"/asset/purchases/{pid}/submit", {
        "version": resubmitted["version"], "idempotencyKey": f"{pf.run_key}-proxy-sub2-{pid}"})
    assert status == 200 and body.get("code") == 200, body


def test_cancel_after_approval_releases_reservation_once(client, pf):
    project_id = pf.fund_project()
    before = client.db_read(
        "SELECT reserved_amount FROM asset_fund_project WHERE project_id=%s", (project_id,))[0]
    created = pf.create(total=24000.0, fund_project_id=project_id, title_suffix="-cancel")
    pid = created["purchaseId"]
    pf.submit(pid)
    detail = pf.approve_full_route(pid, need_school=False)
    assert detail["status"] == "APPROVED"

    after_approve = client.db_read(
        "SELECT reserved_amount FROM asset_fund_project WHERE project_id=%s", (project_id,))[0]
    assert after_approve["reserved_amount"] == before["reserved_amount"] + type(before["reserved_amount"])(24000)

    status, body = client.api_as("teacher01", "POST", f"/asset/purchases/{pid}/cancel", {
        "reason": "AI_AUTO_TEST_AREDESIGN 需求取消", "version": detail["version"],
        "idempotencyKey": f"{pf.run_key}-cancel-{pid}"})
    assert status == 200 and body.get("code") == 200, body

    after_cancel = client.db_read(
        "SELECT reserved_amount FROM asset_fund_project WHERE project_id=%s", (project_id,))[0]
    assert after_cancel["reserved_amount"] == before["reserved_amount"], \
        f"取消后额度应回到原值，实际 {after_cancel['reserved_amount']} 应为 {before['reserved_amount']}"
    reservation = client.db_read(
        "SELECT status FROM asset_fund_reservation WHERE purchase_id=%s", (pid,))
    assert len(reservation) == 1 and reservation[0]["status"] == "RELEASED", reservation
    assert pf.detail(pid)["status"] == "CANCELLED"

    # 重复取消不能重复释放（额度不能再减一次）
    status, body = client.api_as("teacher01", "POST", f"/asset/purchases/{pid}/cancel", {
        "reason": "重复取消", "version": int(created.get("version", 0)) + 99,
        "idempotencyKey": f"{pf.run_key}-cancel2-{pid}"})
    assert status in (409, 200), f"重复取消应幂等或 409，实际 {status} {body}"
    again = client.db_read(
        "SELECT reserved_amount FROM asset_fund_project WHERE project_id=%s", (project_id,))[0]
    assert again["reserved_amount"] == before["reserved_amount"], "额度被重复释放了"


def test_change_after_approval_releases_old_reservation(client, pf):
    project_id = pf.fund_project()
    created = pf.create(total=26000.0, fund_project_id=project_id, title_suffix="-change")
    pid = created["purchaseId"]
    pf.submit(pid)
    detail = pf.approve_full_route(pid, need_school=False)
    assert detail["status"] == "APPROVED"

    old_version = client.db_scalar(
        "SELECT approved_version FROM asset_purchase WHERE purchase_id=%s", (pid,))
    old_amount = client.db_scalar(
        "SELECT total_amount FROM asset_purchase_version WHERE purchase_id=%s AND version_no=%s",
        (pid, old_version))

    status, body = client.api_as("teacher01", "PUT", f"/asset/purchases/{pid}", {
        "title": detail["title"], "labId": detail["labId"], "purpose": detail["purpose"],
        "fundProjectId": detail["fundProjectId"], "planDate": "2027-03-01",
        "version": detail["version"],
        "idempotencyKey": f"{pf.run_key}-chg2-{pid}",
        "lines": [{"itemName": "变更后设备", "quantity": 1, "unitPrice": 31000}],
    })
    assert status == 200 and body.get("code") == 200, body

    released = client.db_read(
        "SELECT status, amount FROM asset_fund_reservation WHERE purchase_id=%s ORDER BY reservation_id",
        (pid,))
    assert released and released[0]["status"] == "RELEASED", \
        f"改版应释放旧版本预占（未采购前），实际 {released}"
    same = client.db_scalar(
        "SELECT total_amount FROM asset_purchase_version WHERE purchase_id=%s AND version_no=%s",
        (pid, old_version))
    assert str(same) == str(old_amount), "已批准版本内容被改写"

    after = pf.detail(pid)
    assert after["status"] in ("DRAFT", "RETURNED"), after["status"]
    assert client.db_scalar(
        "SELECT COUNT(*) FROM asset_fund_reservation WHERE purchase_id=%s AND status='RESERVED'",
        (pid,)) == 0, "改版后不应还有生效预占"


def test_argument_members_must_be_independent(client, pf):
    """论证组不能全由申请人/经办人构成；成员必须是真实账号。"""
    created = pf.create(total=200000.0, title_suffix="-argmem")
    pid = created["purchaseId"]
    pf.submit(pid)
    for alias, node in (("lab_manager01", NECESSITY), ("teacher01", FUND_OWNER),
                        ("finance", FINANCE), ("appr101", COLLEGE)):
        pf.decide(alias, pf.task_for(alias, pid, node))
    arg = pf.detail(pid)["argument"]
    status, body = client.api_as("clerk101", "POST", f"/asset/purchases/{pid}/argument/members", {
        "members": [{"userId": uid(client, "clerk101"), "memberRole": "CHAIR"},
                    {"userId": uid(client, "teacher01"), "memberRole": "MEMBER"}],
        "version": arg.get("version", 0),
        "idempotencyKey": f"{pf.run_key}-arg-bad2-{pid}",
    })
    assert status in (400, 403), f"经办人/申请人混入论证组应被拒，实际 {status} {body}"
    # 只有 CHAIR + MEMBER 且人数不足 2 也不行
    status, body = client.api_as("clerk101", "POST", f"/asset/purchases/{pid}/argument/members", {
        "members": [{"userId": uid(client, "technician01"), "memberRole": "CHAIR"}],
        "version": arg.get("version", 0),
        "idempotencyKey": f"{pf.run_key}-arg-bad3-{pid}",
    })
    assert status in (400, 409), f"论证组至少 2 人，实际 {status} {body}"


def test_argument_and_school_triggers_are_independent(client, pf):
    """论证阈值与校级阈值分开：把校级阈值调高后，12 万只需论证、不需校级。"""
    client.db_exec("UPDATE asset_approval_policy SET school_threshold=500000.00 "
                   "WHERE policy_key='PURCHASE_DEFAULT_V1'")
    try:
        created = pf.create(total=120000.0, title_suffix="-split")
        pid = created["purchaseId"]
        pf.submit(pid)
        detail = pf.detail(pid)
        assert detail["needArgument"] is True, detail
        assert detail["needSchoolApproval"] is False, f"校级阈值为 50 万时 12 万不应需要校级: {detail}"
        for alias, node in (("lab_manager01", NECESSITY), ("teacher01", FUND_OWNER),
                            ("finance", FINANCE), ("appr101", COLLEGE)):
            pf.decide(alias, pf.task_for(alias, pid, node))
        # 论证仍要过，过完直接批准（没有校级节点）
        arg = pf.detail(pid)["argument"]
        client.api_as("clerk101", "POST", f"/asset/purchases/{pid}/argument/members", {
            "members": [{"userId": uid(client, "technician01"), "memberRole": "CHAIR"},
                        {"userId": uid(client, "appr102"), "memberRole": "MEMBER"}],
            "version": arg.get("version", 0),
            "idempotencyKey": f"{pf.run_key}-split-mem-{pid}",
        })
        for alias in ("technician01", "appr102"):
            client.api_as(alias, "POST", f"/asset/purchases/{pid}/argument/opinion", {
                "opinion": "同意", "idempotencyKey": f"{pf.run_key}-split-op-{alias}-{pid}"})
        task = pf.task_for("technician01", pid, ARGUMENT)
        status, body = client.api_as("technician01", "POST",
                                     f"/asset/approval/tasks/{task['taskId']}/decision", {
            "decision": "APPROVE", "comment": "论证通过", "version": task["version"],
            "idempotencyKey": f"{pf.run_key}-split-concl-{pid}"})
        assert status == 200 and body.get("code") == 200, body
        assert pf.detail(pid)["status"] == "APPROVED", \
            f"校级阈值调高后论证通过即应批准，实际 {pf.detail(pid)['status']}"
    finally:
        client.db_exec("UPDATE asset_approval_policy SET school_threshold=100000.00 "
                       "WHERE policy_key='PURCHASE_DEFAULT_V1'")

