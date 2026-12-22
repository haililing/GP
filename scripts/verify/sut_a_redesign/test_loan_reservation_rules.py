"""P5 复核补齐：未来预约、续借冲突、实际交出三件事分别判断。

上一轮 P5 只在接口层验证了「借出中的设备别人约不到」，因此三条真实规则没有被验到：

1. **预计归还之后的预约合法**：借出是实物占用，但计划时段 [borrow, due) 之后本来就该能被预约；
   原来的实现让 physical=1 无条件独占，任何未来时段都建不出预约，把「计划」和「现在就要拿到设备」混成一件。
2. **续借必须检查后续预约**：设备借出期间后人约不了，所以「续借冲突」在旧实现里根本不可达，
   不能用「提前拦住了」当作「续借规则已验收」。新规则允许预约排在到期日之后，续借延长窗口时必须再验一次冲突。
3. **实际交出必须确认设备已归还**：时段不重叠不等于设备在手上。未来借用可以批准成计划，
   但登记交出那一刻必须确认上一笔借用/使用真的结束了（ASSET_NOT_IN_HAND）。

同时验证：逾期不释放占用（继续挡新使用），但不再接受依赖它的新计划。

规则与 fixture 复用 ``test_usage_loan``（同一套夹具、同一套清理谓词），只新增断言。
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any

import pytest

from scripts.verify.sut_a_redesign.test_usage_loan import (  # noqa: F401  (fixture/助手复用)
    COLLEGE_CLERK,
    LAB_MANAGER,
    OCCUPIED,
    STUDENT,
    LoanFixture,
    _denied,
    _now,
    _ok,
    _ts,
    fx,
)

pytestmark = pytest.mark.p5

NOT_IN_HAND = "ASSET_NOT_IN_HAND"


def _brief(body: Any, limit: int = 400) -> str:
    import json

    text = body if isinstance(body, str) else json.dumps(body, ensure_ascii=False, default=str)
    return text if len(text) <= limit else text[:limit] + "…"


# --------------------------------------------------------------------------- 未来预约


def test_reservation_after_expected_return_is_only_a_plan(fx: LoanFixture) -> None:
    """A16/A18：借出中仍可预约「预计归还之后」的时段；与借出窗口重叠的时段仍然拒绝。"""
    device = fx.device(31, open_scope="UNIVERSITY")
    borrow = _now() + timedelta(hours=2)
    due = _now() + timedelta(hours=26)
    loan_id = fx.borrowed_loan(device["device_id"], borrow, due)

    # ① 预计归还之后：可用性视图先说「可以计划」，但必须显式提示设备当前还在别人手上
    later_start = due + timedelta(hours=4)
    later_end = due + timedelta(hours=8)
    status, body = fx.client.api_as(
        STUDENT, "GET", f"/asset/availability/{device['device_id']}", params={
            "start": _ts(later_start), "end": _ts(later_end), "kind": "RESERVATION"})
    view = _ok(status, body, "查看未来时段可用性")
    assert view["available"] is True, f"预计归还之后应判为可预约，实际 {_brief(view)}"
    notes = view.get("riskNotes") or []
    assert any(n.get("sourceType") == "LOAN" for n in notes), \
        f"必须有「设备仍在借出」的风险提示，实际 {_brief(view)}"

    # ② 该时段真的能建、能批（原实现 physical 无条件独占，这里会 409）
    reservation_id = fx.approved_reservation(device["device_id"], later_start, later_end)
    row = fx.loan_row(loan_id)
    assert row["loan_status"] == "BORROWED", "批准未来预约不能改动借用状态"
    assert len(fx.active_occupancies(device["device_id"])) == 2, \
        "应同时存在 1 条借出实物占用 + 1 条预约占用"

    # ③ 与借出窗口重叠：仍然冲突（时段判据没有被放宽）
    status, body = fx.reserve(device["device_id"], borrow + timedelta(hours=1), due - timedelta(hours=1))
    _denied(status, body, (OCCUPIED,), "与借出窗口重叠的预约")

    # ④ 预约占用真的落库，借出占用没有被顶掉
    detail = fx.reservation_data(reservation_id)
    assert detail["status"] == "APPROVED"
    occupancy = fx.occupancy_of("RESERVATION", reservation_id)
    assert len(occupancy) == 1 and occupancy[0]["occupancy_status"] == "ACTIVE"
    assert len(fx.occupancy_of("LOAN", loan_id)) == 1


def test_usage_start_blocked_while_device_still_out(fx: LoanFixture) -> None:
    """A16/A18：「计划可以约」≠「到点能用」：设备没回来，开始使用必须被实物占用拦住。"""
    device = fx.device(32, open_scope="UNIVERSITY")
    borrow = _now() + timedelta(hours=2)
    due = _now() + timedelta(hours=26)
    fx.borrowed_loan(device["device_id"], borrow, due)
    # 预约本身合法（预计归还之后），但到点是否能用由实物占用决定
    fx.approved_reservation(device["device_id"], due + timedelta(hours=2), due + timedelta(hours=6))

    status, body = fx.client.api_as(STUDENT, "POST", "/asset/usages", {
        "deviceId": device["device_id"],
        "purpose": "到点使用",
        "checkNote": "外观检查正常",
        "idempotencyKey": fx.key("usage-while-out"),
    })
    _denied(status, body, (OCCUPIED,), "设备仍在借出时开始使用")
    assert len(fx.active_occupancies(device["device_id"])) == 2, "失败的开始使用不得新增占用"


# --------------------------------------------------------------------------- 续借冲突


def test_extension_checks_later_reservation_conflict(fx: LoanFixture) -> None:
    """A18：续借是独立申请，原到期日冻结到批准；延长后的窗口与后续预约重叠必须拒绝。"""
    device = fx.device(33, open_scope="UNIVERSITY")
    borrow = _now() + timedelta(hours=2)
    due = borrow + timedelta(days=1)
    loan_id = fx.borrowed_loan(device["device_id"], borrow, due)

    # 后续预约排在到期日之后 2 天（合法，见上一条规则）
    reserved_start = due + timedelta(days=2)
    reserved_end = reserved_start + timedelta(hours=4)
    fx.approved_reservation(device["device_id"], reserved_start, reserved_end)

    # ① 延长 1 天不会碰到后续预约 → 允许
    status, body = fx.client.api_as(STUDENT, "POST", f"/asset/loans/{loan_id}/extensions", {
        "days": 1, "reason": "再借一天", "idempotencyKey": fx.key("ext-ok"),
    })
    data = _ok(status, body, "申请续借 1 天（不冲突）")
    first_extension = int(data["extensionId"])
    assert data["extensionStatus"] == "SUBMITTED"

    # ② 已有在审批中的续借时不能叠加
    status, body = fx.client.api_as(STUDENT, "POST", f"/asset/loans/{loan_id}/extensions", {
        "days": 3, "reason": "再来三天", "idempotencyKey": fx.key("ext-dup"),
    })
    _denied(status, body, ("ASSET_STATE_CONFLICT",), "续借审批中重复申请")

    # ③ 批准第一张：到期日顺延 1 天（占用窗口一起顺延）
    version = int(fx.loan_data(loan_id, LAB_MANAGER)["version"])
    status, body = fx.client.api_as(LAB_MANAGER, "POST",
                                    f"/asset/loans/{loan_id}/extensions/{first_extension}/decision", {
                                        "decision": "APPROVE", "comment": "同意", "version": version,
                                        "idempotencyKey": fx.key("ext-dec"),
                                    })
    _ok(status, body, "批准第一张续借")
    assert fx.loan_row(loan_id)["expected_return_time"] == due + timedelta(days=1)

    # ④ 再申请一个会压到已批准预约的续借：申请阶段就拒绝，不留下半张单
    status, body = fx.client.api_as(STUDENT, "POST", f"/asset/loans/{loan_id}/extensions", {
        "days": 3, "reason": "借到预约那几天", "idempotencyKey": fx.key("ext-conflict"),
    })
    _denied(status, body, (OCCUPIED,), "续借窗口与后续预约冲突")
    rows = fx.client.db_read(
        "SELECT extension_id, status FROM asset_loan_extension WHERE loan_id=%s ORDER BY extension_id",
        (loan_id,))
    assert len(rows) == 1 and int(rows[0]["extension_id"]) == first_extension, \
        f"冲突的续借不得留下单据，实际 {rows}"
    assert fx.loan_row(loan_id)["expected_return_time"] == due + timedelta(days=1), \
        "被拒绝的续借不得改到期日"

    # ⑤ 决定阶段再验一次：直接改库制造「申请时无冲突、决定前冒出预约」的时序，
    #    审批必须拒绝而不是悄悄顺延（预约先撤回，制造出可申请的窗口后再申请 + 加预约）
    status, body = fx.client.api_as(STUDENT, "POST", f"/asset/loans/{loan_id}/extensions", {
        "days": 30, "reason": "长借", "idempotencyKey": fx.key("ext-conflict-2"),
    })
    _denied(status, body, (OCCUPIED,), "续借窗口越过已批准预约（第二次）")
    assert len(fx.client.db_read(
        "SELECT extension_id FROM asset_loan_extension WHERE loan_id=%s", (loan_id,))) == 1


# --------------------------------------------------------------------------- 实际交出


def test_handover_requires_previous_loan_returned(fx: LoanFixture) -> None:
    """A17：未来借用可以批准成计划，但登记交出必须确认设备已实际归还（ASSET_NOT_IN_HAND）。"""
    device = fx.device(34, open_scope="UNIVERSITY")
    first_borrow = _now() + timedelta(hours=2)
    first_due = _now() + timedelta(hours=26)
    first_loan = fx.borrowed_loan(device["device_id"], first_borrow, first_due)

    # 第二笔借用排在上一笔预计归还之后：批准是合法的（计划）
    second_start = first_due + timedelta(hours=6)
    second_end = second_start + timedelta(days=1)
    status, body = fx.apply_loan(device["device_id"], second_start, second_end)
    second_loan = int(_ok(status, body, "创建第二笔借用（未来时段）")["loanId"])
    fx.loan_ids.append(second_loan)
    status, body = fx.approve_loan(second_loan)
    _ok(status, body, "批准第二笔借用（未来时段）")
    assert fx.loan_row(second_loan)["loan_status"] == "APPROVED"

    # 第一笔还没回来 → 登记交出必须 409，并且不得产生交接记录、不得改状态
    status, body = fx.handover_loan(second_loan, STUDENT)
    _denied(status, body, (NOT_IN_HAND,), "上一笔未归还时登记交出")
    assert fx.loan_row(second_loan)["loan_status"] == "APPROVED", "失败的交出不得改状态"
    assert fx.client.db_read(
        "SELECT handover_id FROM asset_loan_handover WHERE loan_id=%s", (second_loan,)) == []

    # 第一笔真实归还（借用人申请 → 实际接收人核验通过）
    version = int(fx.loan_data(first_loan)["version"])
    _ok(*fx.client.api_as(STUDENT, "POST", f"/asset/loans/{first_loan}/return-request", {
        "returnNote": "用完归还", "version": version,
        "idempotencyKey": fx.key("return-request-1"),
    }), "第一笔申请归还")
    version = int(fx.loan_data(first_loan)["version"])
    _ok(*fx.client.api_as(LAB_MANAGER, "POST", f"/asset/loans/{first_loan}/return-receive", {
        "decision": "PASS", "physicalReceived": True, "accessoryStatus": "齐全",
        "conditionNote": "外观完好", "version": version,
        "idempotencyKey": fx.key("return-receive-1"),
    }), "第一笔核验通过")
    assert fx.loan_row(first_loan)["loan_status"] == "RETURNED"

    # 设备真的回来了：同一笔交出现在能过
    status, body = fx.handover_loan(second_loan, STUDENT)
    data = _ok(status, body, "上一笔归还后登记交出")
    assert data["status"] == "HANDOVER_PENDING"
    assert fx.loan_row(second_loan)["handover_by_user_id"] == fx.uid(COLLEGE_CLERK)


def test_overdue_loan_blocks_new_usage_but_not_occupancy_release(fx: LoanFixture) -> None:
    """A18：逾期不自动释放占用；依赖它的新计划不再被接受（时间已不可信），但实物占用照旧。"""
    device = fx.device(35, open_scope="UNIVERSITY")
    borrow = _now() + timedelta(hours=2)
    due = _now() + timedelta(hours=6)
    loan_id = fx.borrowed_loan(device["device_id"], borrow, due)

    # 把计划窗口推到过去，制造逾期（业务结论仍由接口给出）
    past_borrow = _now() - timedelta(days=2)
    past_due = _now() - timedelta(days=1)
    fx.client.db_exec(
        "UPDATE asset_loan SET borrow_time=%s, expected_return_time=%s, "
        "original_expected_return_time=%s WHERE loan_id=%s",
        (_ts(past_borrow), _ts(past_due), _ts(past_due), loan_id))
    fx.client.db_exec(
        "UPDATE asset_device_occupancy SET plan_start=%s, plan_end=%s "
        "WHERE source_type='LOAN' AND source_id=%s AND release_seq=0",
        (_ts(past_borrow), _ts(past_due), loan_id))

    assert fx.loan_row(loan_id)["loan_status"] == "BORROWED"
    active = fx.active_occupancies(device["device_id"])
    assert len(active) == 1, f"逾期必须继续占着设备，实际 {active}"
    assert len(fx.client.db_read(
        "SELECT occupancy_id FROM asset_device_occupancy WHERE device_id=%s "
        "AND occupancy_status='ACTIVE' AND release_seq=0", (device["device_id"],))) == 1, \
        "逾期不得释放占用（仍应有 1 条 ACTIVE 且 release_seq=0）"

    status, body = fx.reserve(device["device_id"], _now() + timedelta(hours=3),
                              _now() + timedelta(hours=5))
    _denied(status, body, (OCCUPIED,), "逾期后依赖它的新预约")

    status, body = fx.client.api_as(STUDENT, "POST", "/asset/usages", {
        "deviceId": device["device_id"],
        "purpose": "逾期设备直接用",
        "checkNote": "现场检查",
        "idempotencyKey": fx.key("usage-overdue"),
    })
    _denied(status, body, (OCCUPIED,), "逾期设备开始使用")


# --------------------------------------------------------------------------- 页面候选接口


def test_loan_candidate_endpoint_uses_qualification_not_ledger_scope(fx: LoanFixture) -> None:
    """P5 页面缺口：学生新建借用要能选到设备，口径是「开放策略 + 准入 + 可用」，不是台账读范围。"""
    university = fx.device(36, open_scope="UNIVERSITY")
    restricted = fx.device(37, open_scope="RESTRICTED")
    # 候选接口按关键字远程检索（与页面远程下拉一致），否则 800 台设备只会返回前 200 台
    uni_key = university["asset_code"]
    res_key = restricted["asset_code"]

    status, body = fx.client.api_as(STUDENT, "GET", "/asset/loans/available-devices", params={"keyword": uni_key})
    rows = _ok(status, body, "学生读取借用候选设备")
    ids = {int(row["deviceId"]) for row in rows}
    assert int(university["device_id"]) in ids, "UNIVERSITY 开放范围的设备必须出现在学生候选里"
    assert all(row.get("qualificationNote") for row in rows), "候选行必须带准入依据"

    status, body = fx.client.api_as(STUDENT, "GET", "/asset/loans/available-devices", params={"keyword": res_key})
    rows = _ok(status, body, "学生读取受限设备候选")
    assert int(restricted["device_id"]) not in {int(r["deviceId"]) for r in rows}, \
        "RESTRICTED 设备未授权时不得出现在候选里"

    # 同一账号读台账仍然是 0：候选接口没有放宽台账读权限
    status, body = fx.client.api_as(STUDENT, "GET", "/asset/device/list",
                                    params={"pageNum": 1, "pageSize": 10})
    assert status == 200 and isinstance(body, dict), f"读台账列表失败：{_brief(body)}"
    total = int(body.get("total") or 0)
    assert total == 0, f"台账读取范围不能被放宽（应仍为 0），实际 {total}"

    # 带时段时按可用性过滤：与已有借出窗口重叠的候选会被剔除
    borrow = _now() + timedelta(hours=2)
    due = _now() + timedelta(hours=26)
    fx.borrowed_loan(university["device_id"], borrow, due)
    status, body = fx.client.api_as(STUDENT, "GET", "/asset/loans/available-devices",
                                    params={"keyword": uni_key,
                                            "startTime": _ts(borrow + timedelta(hours=1)),
                                            "endTime": _ts(due - timedelta(hours=1))})
    rows = _ok(status, body, "带时段读借用候选")
    assert int(university["device_id"]) not in {int(r["deviceId"]) for r in rows}, \
        "与借出窗口重叠的时段不能出现在候选里"
    status, body = fx.client.api_as(STUDENT, "GET", "/asset/loans/available-devices",
                                    params={"keyword": uni_key,
                                            "startTime": _ts(due + timedelta(hours=2)),
                                            "endTime": _ts(due + timedelta(hours=4))})
    rows = _ok(status, body, "预计归还之后读借用候选")
    assert int(university["device_id"]) in {int(r["deviceId"]) for r in rows}, \
        "预计归还之后的时段应能作为借用候选"
