"""P2 遗留收口验收：长取消原因的幂等回执 + 审批代理撤销/到期。

对应 implementation-plan.md §13 P2 遗留 ②④：

- 取消原因最长 500 字，回执 JSON 超过原 ``result_ref varchar(200)`` 时曾退化成
  「同键重试 409」；现在要求同键同参重试**返回原结果**（含原取消原因），
  且不重复释放额度、不重复写事件。
- 代理原本只有「过期自动失效」，没有撤销入口；现在要求委托人/确认人能撤销，
  代理人的**旧 token** 在撤销或到期后立即不能继续审批。

所有写入数据带 ``AI_AUTO_TEST_AREDESIGN_<runKey>`` 标识，teardown 按谓词清理。
"""

from __future__ import annotations

import secrets

import pytest

from scripts.verify.sut_a_redesign.fixtures import new_run_key
from scripts.verify.sut_a_redesign.test_purchase import (
    COLLEGE,
    PurchaseFixture,
)

pytestmark = pytest.mark.p2

LONG_REASON = (
    "AI_AUTO_TEST_AREDESIGN 长取消原因验收：本申请因实验室改造工期推迟、进口设备报关周期"
    "不可控、经费年度结转尚未批复，经学院设备工作会议讨论后决定撤回本次申请；"
    "相关论证材料与三家比价单已归档，待下一年度预算下达后重新提交；"
    "本段文字刻意写到 400 字以上，用来证明幂等回执能原样带回原因而不是被截断或丢失。"
) * 2


@pytest.fixture(scope="module")
def pf(client):
    fixture = PurchaseFixture(client, new_run_key())
    yield fixture
    result = fixture.cleanup()
    print("cleanup:", result)
    assert result["remaining_purchase"] == 0, f"遗留夹具未清理干净: {result}"


def _cancel(client, pf, purchase_id: int, reason: str, key: str, version: int):
    return client.api_as("teacher01", "POST", f"/asset/purchases/{purchase_id}/cancel", {
        "reason": reason, "version": version, "idempotencyKey": key,
    })


def _approved_purchase(pf, total: float = 11000.0) -> int:
    created = pf.create(total=total)
    pf.submit(created["purchaseId"])
    pf.approve_full_route(created["purchaseId"], need_school=False)
    return created["purchaseId"]


def test_long_cancel_reason_replays_original_result(client, pf):
    """同键同参重试 → 原结果（含完整原因），不重复释放、不重复写事件。"""
    pid = _approved_purchase(pf)
    reserved_before = client.db_scalar(
        "SELECT reserved_amount FROM asset_fund_project WHERE project_id=%s",
        (pf.fund_project(),))
    key = f"{pf.run_key}-long-cancel-{pid}"
    version = pf.detail(pid)["version"]

    status, body = _cancel(client, pf, pid, LONG_REASON, key, version)
    assert status == 200 and body.get("code") == 200, body
    first = body["data"]
    assert first["status"] == "CANCELLED"
    assert first["cancelReason"] == LONG_REASON, (
        f"取消原因被截断：写入 {len(LONG_REASON)} 字，回执 {len(first.get('cancelReason') or '')} 字")

    reserved_after_first = client.db_scalar(
        "SELECT reserved_amount FROM asset_fund_project WHERE project_id=%s",
        (pf.fund_project(),))
    assert float(reserved_after_first) == float(reserved_before) - 11000.0, (
        f"取消应释放预占：{reserved_before} → {reserved_after_first}")

    # 同键同参重试：必须重放，不是 409
    status2, body2 = _cancel(client, pf, pid, LONG_REASON, key, version)
    assert status2 == 200 and body2.get("code") == 200, (
        f"同键同参重试应返回原结果，实际 HTTP {status2} {body2}")
    assert body2["data"] == first, f"重放结果与原结果不一致：{body2['data']} vs {first}"

    # 不能重复释放额度
    reserved_after_replay = client.db_scalar(
        "SELECT reserved_amount FROM asset_fund_project WHERE project_id=%s",
        (pf.fund_project(),))
    assert float(reserved_after_replay) == float(reserved_after_first), (
        f"重试不应再次释放：{reserved_after_first} → {reserved_after_replay}")

    # 也不能重复写取消事件：审批中的单据取消会写 CANCEL 事件，长原因单据（已批准）不写。
    # 这里单独造一张审批中的单，用同键重试证明「只写一条事件」。
    review = pf.create(total=7000.0, title_suffix="-长取消事件")
    review_id = review["purchaseId"]
    pf.submit(review_id)
    review_key = f"{pf.run_key}-long-cancel-event-{review_id}"
    review_version = pf.detail(review_id)["version"]
    status, body = _cancel(client, pf, review_id, LONG_REASON, review_key, review_version)
    assert status == 200 and body.get("code") == 200, body
    status2, body2 = _cancel(client, pf, review_id, LONG_REASON, review_key, review_version)
    assert status2 == 200 and body2["data"] == body["data"], "审批中取消的同键重试也要重放"
    events = client.db_scalar(
        "SELECT COUNT(*) FROM asset_approval_event e JOIN asset_approval_instance i "
        "ON i.instance_id = e.instance_id WHERE i.business_id=%s AND e.action='CANCEL'", (review_id,))
    assert int(events) == 1, f"取消事件应只有 1 条，实际 {events}"

    # 同键不同参：409，且不改库
    status3, body3 = _cancel(client, pf, pid, LONG_REASON + "（补充）", key, version)
    assert status3 == 409, f"同键不同参应 409，实际 {status3} {body3}"
    detail = pf.detail(pid)
    assert detail["status"] == "CANCELLED"


def test_short_cancel_still_idempotent(client, pf):
    """短原因路径不能被长原因的修法弄坏（回归）。"""
    created = pf.create(total=9000.0, title_suffix="-短取消")
    pid = created["purchaseId"]
    key = f"{pf.run_key}-short-cancel-{pid}"
    version = pf.detail(pid)["version"]
    status, body = _cancel(client, pf, pid, "AI_AUTO_TEST_AREDESIGN 草稿撤回", key, version)
    assert status == 200 and body.get("code") == 200, body
    status2, body2 = _cancel(client, pf, pid, "AI_AUTO_TEST_AREDESIGN 草稿撤回", key, version)
    assert status2 == 200 and body2["data"] == body["data"]


# ---------------------------------------------------------------- 代理撤销 / 到期


def _create_delegation(client, alias: str, delegate_alias: str, run_key: str, **overrides) -> int:
    payload = {
        "delegateUserId": client.user_id(client.runtime.creds(delegate_alias)[0]),
        "roleKey": "asset_college_approver",
        "scopeType": "COLLEGE",
        "scopeId": 1,
        "validFrom": "2026-12-01",
        "validTo": "2027-12-31",
        # 清理谓词=reason LIKE 'AI_AUTO_TEST_AREDESIGN_<runKey>%'，必须与本轮 runKey 同源，
        # 否则残留下来的 APPROVED 代理会让后面的代理类用例变红（P2 已有过这个坑）。
        "reason": f"AI_AUTO_TEST_AREDESIGN_{run_key} 请假代理验收",
        "idempotencyKey": f"dlg-{secrets.token_hex(6)}",
    }
    payload.update(overrides)
    status, body = client.api_as(alias, "POST", "/asset/approval/delegations", payload)
    assert status == 200 and body.get("code") == 200, body
    return int(body["data"]["delegateId"])


def _confirm_delegation(client, delegate_id: int) -> dict:
    status, body = client.api_as("schappr", "POST",
                                 f"/asset/approval/delegations/{delegate_id}/decide", {
                                     "decision": "APPROVE", "comment": "同意请假代理",
                                     "version": 0,
                                     "idempotencyKey": f"dlg-ok-{delegate_id}-{secrets.token_hex(3)}",
                                 })
    assert status == 200 and body.get("code") == 200, body
    return body["data"]


def _revoke(client, alias: str, delegate_id: int, version: int, key: str | None = None):
    return client.api_as(alias, "POST", f"/asset/approval/delegations/{delegate_id}/revoke", {
        "reason": "AI_AUTO_TEST_AREDESIGN 代理提前结束", "version": version,
        "idempotencyKey": key or f"dlg-rev-{delegate_id}-{secrets.token_hex(3)}",
    })


def test_delegation_revoke_blocks_existing_token(client, pf):
    """撤销后，代理人**已登录的旧 token** 立即不能再批。"""
    delegate_id = _create_delegation(client, "appr101", "appr102", pf.run_key)
    _confirm_delegation(client, delegate_id)
    appr102_token_before = client.login_as("appr102")  # 缓存的旧 token

    first = _approved_purchase(pf)  # 已批准，仅用于确认代理确实能用：下面另建一单
    assert pf.detail(first)["status"] == "APPROVED"

    # 新建一单停在 COLLEGE 节点
    pending = pf.create(total=12000.0, title_suffix="-撤权前")
    pending_id = pending["purchaseId"]
    pf.submit(pending_id)
    pf.decide("lab_manager01", pf.task_for("lab_manager01", pending_id, "NECESSITY"))
    pf.decide("teacher01", pf.task_for("teacher01", pending_id, "FUND_OWNER"))
    pf.decide("finance", pf.task_for("finance", pending_id, "FINANCE"))

    # 用旧 token 直接发请求，证明「撤销前旧 token 能批」
    task = pf.task_for("appr101", pending_id, COLLEGE)
    status, body = client.api_as("appr102", "POST",
                                 f"/asset/approval/tasks/{task['taskId']}/decision", {
                                     "decision": "APPROVE", "comment": "代理批准（撤销前）",
                                     "version": task["version"],
                                     "idempotencyKey": f"{pf.run_key}-dlg-before-{pending_id}",
                                 })
    assert status == 200 and body.get("code") == 200, f"已确认的代理应能代批，实际 {status} {body}"

    # 撤销（委托人 appr101）
    delegation = client.db_read(
        "SELECT version, status FROM asset_approval_delegate WHERE delegate_id=%s", (delegate_id,))[0]
    status, body = _revoke(client, "appr101", delegate_id, int(delegation["version"]))
    assert status == 200 and body.get("code") == 200, body
    assert body["data"]["status"] == "REVOKED"

    # 再建一单停在 COLLEGE，旧 token 不能再批
    after = pf.create(total=13000.0, title_suffix="-撤权后")
    after_id = after["purchaseId"]
    pf.submit(after_id)
    pf.decide("lab_manager01", pf.task_for("lab_manager01", after_id, "NECESSITY"))
    pf.decide("teacher01", pf.task_for("teacher01", after_id, "FUND_OWNER"))
    pf.decide("finance", pf.task_for("finance", after_id, "FINANCE"))

    task_after = pf.task_for("appr101", after_id, COLLEGE)
    # 同一枚旧 token（不重新登录）
    status, body = client.raw_post(
        f"/asset/approval/tasks/{task_after['taskId']}/decision",
        {"decision": "APPROVE", "comment": "撤销后旧 token 尝试",
         "version": task_after["version"],
         "idempotencyKey": f"{pf.run_key}-dlg-after-{after_id}"},
        token=appr102_token_before)
    assert status in (403, 404), f"撤销后旧 token 不应能批，实际 {status} {body}"
    assert pf.detail(after_id)["status"] == "IN_REVIEW", "被拒绝的审批不能改动单据状态"

    # 待办列表也不再给这个人
    status, body = client.api_as("appr102", "GET", "/asset/approval/tasks",
                                 params={"status": "PENDING", "pageSize": 200})
    assert status == 200
    visible = [t for t in body["rows"] if t.get("businessId") == after_id]
    assert visible == [], f"撤销后代理人不该再有该单待办：{visible}"

    # 重复撤销：同键重放
    key = f"{pf.run_key}-revoke-replay-{delegate_id}"
    first_revoke = _revoke(client, "appr101", delegate_id, int(delegation["version"]) + 1, key)
    assert first_revoke[0] in (200, 409), first_revoke
    # 状态已 REVOKED，再撤只会命中状态冲突；关键是失败方式不能是 500
    assert first_revoke[0] != 500, first_revoke


def test_delegated_decision_records_operator_principal_and_delegation(client, pf):
    """代批事件必须能回答：谁点的、替谁点的、凭哪条代理（P4 补齐的可追溯性）。"""
    delegate_id = _create_delegation(client, "appr101", "appr102", pf.run_key)
    _confirm_delegation(client, delegate_id)

    pending = pf.create(total=11000.0, title_suffix="-代理留痕")
    pending_id = pending["purchaseId"]
    pf.submit(pending_id)
    necessity_task = pf.task_for("lab_manager01", pending_id, "NECESSITY")
    pf.decide("lab_manager01", necessity_task)
    pf.decide("teacher01", pf.task_for("teacher01", pending_id, "FUND_OWNER"))
    pf.decide("finance", pf.task_for("finance", pending_id, "FINANCE"))

    college_task = pf.task_for("appr101", pending_id, COLLEGE)
    status, body = client.api_as("appr102", "POST",
                                 f"/asset/approval/tasks/{college_task['taskId']}/decision", {
                                     "decision": "APPROVE", "comment": "代理批准（留痕验收）",
                                     "version": college_task["version"],
                                     "idempotencyKey": f"{pf.run_key}-dlg-trace-{pending_id}",
                                 })
    assert status == 200 and body.get("code") == 200, f"代理应能代批：{status} {body}"

    appr102_id = client.user_id(client.runtime.creds("appr102")[0])
    appr101_id = client.user_id(client.runtime.creds("appr101")[0])
    row = client.db_read(
        "SELECT actor_user_id, acting_user_id, principal_user_id, delegation_id, action "
        "FROM asset_approval_event WHERE task_id=%s", (college_task["taskId"],))
    assert len(row) == 1, f"代批应留下恰好一条事件，实际 {row}"
    event = row[0]
    assert event["action"] == "APPROVE"
    assert int(event["actor_user_id"]) == appr102_id, "实际操作者必须是代理人"
    assert int(event["acting_user_id"]) == appr102_id, "acting_user_id 记录实际操作者"
    assert int(event["principal_user_id"]) == appr101_id, "principal_user_id 必须是被代理人"
    assert int(event["delegation_id"]) == delegate_id, "delegation_id 必须是所依据的代理关系"

    # 对照：非代批的决定不写被代理人/代理关系（语义不被污染）。
    # 同一 task_id 上还有一条 SUBMIT 事件（申请人提交时绑定到首个任务），所以按 action 过滤。
    control = client.db_read(
        "SELECT actor_user_id, acting_user_id, principal_user_id, delegation_id "
        "FROM asset_approval_event WHERE task_id=%s AND action='APPROVE'", (necessity_task["taskId"],))
    assert len(control) == 1
    assert control[0]["principal_user_id"] is None and control[0]["delegation_id"] is None, control[0]
    assert int(control[0]["acting_user_id"]) == int(control[0]["actor_user_id"])

    # 收尾：撤掉这条代理，避免后续「过期代理」用例被一条仍然有效的代理污染
    row = client.db_read("SELECT version FROM asset_approval_delegate WHERE delegate_id=%s", (delegate_id,))[0]
    status, body = _revoke(client, "appr101", delegate_id, int(row["version"]))
    assert status == 200 and body.get("code") == 200, body


def test_delegation_expiry_blocks_old_token(client, pf):
    """有效期外（含已过期）的代理不生效，旧 token 也不能批。"""
    # 建一条「昨天就到期」的代理：不需要等时间，也不需要改库
    delegate_id = _create_delegation(client, "appr101", "appr102", pf.run_key,
                                     validFrom="2026-12-01", validTo="2026-12-05")
    _confirm_delegation(client, delegate_id)
    client.login_as("appr102")

    pending = pf.create(total=14000.0, title_suffix="-过期代理")
    pending_id = pending["purchaseId"]
    pf.submit(pending_id)
    pf.decide("lab_manager01", pf.task_for("lab_manager01", pending_id, "NECESSITY"))
    pf.decide("teacher01", pf.task_for("teacher01", pending_id, "FUND_OWNER"))
    pf.decide("finance", pf.task_for("finance", pending_id, "FINANCE"))

    task = pf.task_for("appr101", pending_id, COLLEGE)
    status, body = client.api_as("appr102", "POST",
                                 f"/asset/approval/tasks/{task['taskId']}/decision", {
                                     "decision": "APPROVE", "comment": "过期代理尝试",
                                     "version": task["version"],
                                     "idempotencyKey": f"{pf.run_key}-expired-{pending_id}",
                                 })
    assert status in (403, 404), f"过期代理不应生效，实际 {status} {body}"
    assert pf.detail(pending_id)["status"] == "IN_REVIEW"


def test_delegate_cannot_revoke_own_delegation(client, pf):
    """代理人不能自己撤销代理（否则被代理的人可以取消监督环节）。"""
    delegate_id = _create_delegation(client, "appr101", "appr102", pf.run_key)
    _confirm_delegation(client, delegate_id)
    row = client.db_read(
        "SELECT version FROM asset_approval_delegate WHERE delegate_id=%s", (delegate_id,))[0]
    status, body = _revoke(client, "appr102", delegate_id, int(row["version"]))
    assert status == 403, f"代理人撤销自己的代理应 403，实际 {status} {body}"
    still = client.db_read(
        "SELECT status FROM asset_approval_delegate WHERE delegate_id=%s", (delegate_id,))[0]
    assert still["status"] == "APPROVED"


def test_only_approval_roles_delegable(client):
    """代理只补「审批事项」：经办/采购/实验室负责人不是审批岗位，不能借出去。"""
    for role_key in ("asset_procurement", "asset_college_clerk", "lab_manager"):
        status, body = client.api_as("appr101", "POST", "/asset/approval/delegations", {
            "delegateUserId": client.user_id(client.runtime.creds("appr102")[0]),
            "roleKey": role_key, "scopeType": "COLLEGE", "scopeId": 1,
            "validFrom": "2026-12-01", "validTo": "2026-12-31",
            "reason": "AI_AUTO_TEST_AREDESIGN 非审批岗位代理（应被拒）",
            "idempotencyKey": f"dlg-bad-{role_key}-{secrets.token_hex(3)}",
        })
        assert status == 400, f"{role_key} 不应可代理，实际 {status} {body}"
        assert (body.get("data") or {}).get("errorCode") == "ASSET_INVALID_ARGUMENT", body

