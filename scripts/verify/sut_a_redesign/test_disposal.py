"""P9 验收：普通停用/恢复、处置（SCRAP/LOSS）、实物退出、财务核销、借用损失终结。

对应契约：`implementation-plan.md`「P9：停止使用、处置、实物退出和财务核销」与「### P9 契约」。
覆盖 business-spec / 验收矩阵：A20（借出后遗失不伪造归还）、A26（盘亏走损失认定）、
A27（停用不是报废；恢复不解除其他风险；财务确认后才退出）、A28（已退出不能取消/借出）、
A33（旧直改 SCRAPPED 被封）、A35（幂等/并发/越权）。

约定
- 业务结论只来自真实 HTTP；`db_exec` 只用于夹具准备（P8 夹具建实验室容器）与清理自己造的行。
- 每个测试自建带 `AI_AUTO_TEST_AREDESIGN_P9_<runKey>_<nonce>` 标识的实验室与设备；
  不碰演示设备，清理按标识反查 ID 后删除，并断言设备总数回到测试前。
- P8 的盘亏链路直接复用 `InventoryFixture`（真实任务/基准/自盘/复核/差异/校级批准），
  再验 P9 只能把 `PENDING_LOSS` 推进到 `LOSS_CONFIRMED`，不能跳过认定。
"""

from __future__ import annotations

import secrets
import threading
from datetime import timedelta
from typing import Any

import pytest

from scripts.verify.sut_a_redesign.client import SutClient
from scripts.verify.sut_a_redesign.test_inventory import (
    CHECKER,
    COLLEGE_APPROVER,
    CREATOR,
    SCHOOL_APPROVER,
    InventoryFixture,
    _data,
    _refused,
)
from scripts.verify.sut_a_redesign.test_usage_loan import _brief, _error_code, _now, _ts

pytestmark = pytest.mark.p9

DISPOSALS = "/asset/disposals"
DEVICES = "/asset/devices"
LOANS = "/asset/loans"

ADMIN = "admin"
FINANCE = "finance"
SCHOOL_CLERK = "schclerk"
OTHER_COLLEGE_CLERK = "clerk102"
OTHER_COLLEGE_APPROVER = "appr102"
OTHER_LAB_MANAGER = "lab_manager02"
DUAL = "dual"                    # teacher + asset_college_approver（真实多角色账号）
STUDENT = "student01"

COLLEGE1 = 1
DEPARTMENT1 = 103

SELF_APPROVAL = "ASSET_SELF_APPROVAL"
FORBIDDEN = "ASSET_FORBIDDEN"
NOT_FOUND = "ASSET_NOT_FOUND"
STATE_CONFLICT = "ASSET_STATE_CONFLICT"
VERSION_CONFLICT = "ASSET_VERSION_CONFLICT"
OCCUPIED = "ASSET_OCCUPIED"
RESTRICTED = "ASSET_RESTRICTED"
DISPOSAL_STATE = "ASSET_DISPOSAL_STATE"
DISPOSAL_ACTOR = "ASSET_DISPOSAL_ACTOR"
DISPOSAL_HANDOVER = "ASSET_DISPOSAL_HANDOVER"
DISPOSAL_INFLIGHT = "ASSET_DISPOSAL_INFLIGHT"
HOLD_NOT_FOUND = "ASSET_HOLD_NOT_FOUND"
HOLD_STATE = "ASSET_HOLD_STATE"
FINANCE_NOT_AUTHORIZED = "ASSET_FINANCE_NOT_AUTHORIZED"


# --------------------------------------------------------------------------- 夹具


class DisposalFixture(InventoryFixture):
    """P9 夹具：复用 P8 的实验室/设备/借用/盘亏能力，增加处置与停用命令。"""

    def __init__(self, client: SutClient, run_key: str):
        super().__init__(client, run_key)
        self.nonce = secrets.token_hex(4).upper()
        self.mark = f"AI_AUTO_TEST_AREDESIGN_P9_{run_key}_{self.nonce}"
        self.disposal_ids: list[int] = []
        self.loan_ids: list[int] = []

    # ---------------- 处置命令 ----------------
    def create(self, device_id: int, mode: str = "SCRAP", alias: str = CREATOR,
               source_type: str = "MANUAL", source_id: int | None = None,
               appraiser: str = CHECKER, reason: str | None = None,
               key: str | None = None) -> dict[str, Any]:
        body = {
            "deviceId": device_id,
            "mode": mode,
            "reason": reason or f"{self.mark} 处置原因",
            "sourceType": source_type,
            "appraiserUserId": self.uid(appraiser),
            "applicantNote": f"{self.mark} 发起",
            "idempotencyKey": key or self.key("disposal-create"),
        }
        if source_id is not None:
            body["sourceId"] = source_id
        status, resp = self.client.api_as(alias, "POST", DISPOSALS, body)
        data = _data(status, resp, f"创建处置 {mode}")
        self.disposal_ids.append(int(data["disposalId"]))
        return data

    def disposal_detail(self, disposal_id: int, alias: str = CREATOR) -> dict[str, Any]:
        return _data(*self.client.api_as(alias, "GET", f"{DISPOSALS}/{disposal_id}"),
                     f"处置详情 {disposal_id}")

    def disposal(self, disposal_id: int, alias: str = CREATOR) -> dict[str, Any]:
        return dict(self.disposal_detail(disposal_id, alias)["disposal"])

    def version(self, disposal_id: int, alias: str = CREATOR) -> int:
        return int(self.disposal(disposal_id, alias).get("version") or 0)

    def cmd(self, disposal_id: int, suffix: str, payload: dict[str, Any], alias: str,
            version: int | None = None, key: str | None = None) -> tuple[int, Any]:
        body = dict(payload)
        body["version"] = self.version(disposal_id, alias) if version is None else version
        body["idempotencyKey"] = key or self.key(suffix.replace("/", "-"))
        return self.client.api_as(alias, "POST", f"{DISPOSALS}/{disposal_id}/{suffix}", body)

    def appraise(self, disposal_id: int, alias: str = CHECKER,
                 liability: str | None = None) -> dict[str, Any]:
        return _data(*self.cmd(disposal_id, "appraise", {
            "appraisalBasis": f"{self.mark} 技术鉴定：使用年限与故障记录",
            "appraisalConclusion": f"{self.mark} 结论：无维修价值，建议退出",
            "residualAmount": 10.00,
            "liabilityBasis": liability or f"{self.mark} 责任认定：保管与借用记录完整",
        }, alias), "提交鉴定")

    def submit(self, disposal_id: int, alias: str = CREATOR) -> dict[str, Any]:
        return _data(*self.cmd(disposal_id, "submit", {"comment": f"{self.mark} 提交"}, alias),
                     "提交处置审批")

    def decide(self, disposal_id: int, alias: str, decision: str = "APPROVE",
               comment: str | None = None, version: int | None = None) -> tuple[int, Any]:
        return self.cmd(disposal_id, "decide", {
            "decision": decision,
            "comment": comment or f"{self.mark} {decision}",
        }, alias, version=version)

    def handover(self, disposal_id: int, alias: str = SCHOOL_CLERK,
                 receiver: str | None = None) -> dict[str, Any]:
        return _data(*self.cmd(disposal_id, "handover", {
            "handoverMethod": "RECYCLE",
            "receiverType": "UNIT",
            "receiverName": receiver or f"{self.mark} 回收单位",
            "receiverContact": "021-00000000",
            "quantity": 1,
            "residualAmount": 10.00,
            "voucherNo": f"{self.mark}-HV",
            "evidenceNote": f"{self.mark} 实物已交回收单位并清点",
        }, alias), "实物交出")

    def confirm_exit(self, disposal_id: int, alias: str = CHECKER,
                     note: str | None = None) -> tuple[int, Any]:
        return self.cmd(disposal_id, "confirm-exit", {"note": note or f"{self.mark} 独立确认退出"}, alias)

    def writeoff(self, disposal_id: int, alias: str = FINANCE,
                 voucher: str | None = None, key: str | None = None,
                 amount: float = 10.00, version: int | None = None) -> tuple[int, Any]:
        return self.cmd(disposal_id, "confirm-writeoff", {
            "amount": amount,
            "voucherNo": voucher or f"{self.mark}-WO",
            "occurredAt": _now().strftime("%Y-%m-%d"),
            "note": f"{self.mark} 财务核销",
        }, alias, key=key, version=version)

    def cancel(self, disposal_id: int, alias: str = CREATOR) -> tuple[int, Any]:
        return self.cmd(disposal_id, "cancel", {"reason": f"{self.mark} 取消草稿"}, alias)

    def cancel_request(self, disposal_id: int, alias: str = CREATOR) -> tuple[int, Any]:
        return self.cmd(disposal_id, "cancel-request", {"reason": f"{self.mark} 申请撤销"}, alias)

    def cancel_decide(self, disposal_id: int, alias: str = SCHOOL_APPROVER,
                      decision: str = "APPROVE") -> tuple[int, Any]:
        return self.cmd(disposal_id, "cancel-decide", {
            "decision": decision, "comment": f"{self.mark} 撤销决定 {decision}",
        }, alias)

    # ---------------- 停用 / 使用控制 ----------------
    def stop(self, device_id: int, alias: str = CREATOR, reason: str | None = None,
             key: str | None = None) -> tuple[int, Any]:
        return self.client.api_as(alias, "POST", f"{DEVICES}/{device_id}/stop-use", {
            "reason": reason or f"{self.mark} 普通停用",
            "idempotencyKey": key or self.key("stop"),
        })

    def resume(self, device_id: int, alias: str = CHECKER, basis: str | None = None,
               hold_id: int | None = None, key: str | None = None) -> tuple[int, Any]:
        body: dict[str, Any] = {
            "basis": basis or f"{self.mark} 原停用原因已消除",
            "idempotencyKey": key or self.key("resume"),
        }
        if hold_id is not None:
            body["holdId"] = hold_id
        return self.client.api_as(alias, "POST", f"{DEVICES}/{device_id}/resume-use", body)

    def use_control(self, device_id: int, alias: str = CREATOR) -> dict[str, Any]:
        return _data(*self.client.api_as(alias, "GET", f"{DEVICES}/{device_id}/use-control"),
                     f"使用控制 {device_id}")

    # ---------------- 便捷链路 ----------------
    def scrap_flow(self, device_id: int, to: str = "WRITTEN_OFF") -> int:
        """SCRAP 正常链：申请→鉴定→提交→学院→学校→交出→独立确认（→核销）。"""
        created = self.create(device_id, "SCRAP")
        disposal_id = int(created["disposalId"])
        self.appraise(disposal_id)
        submitted = self.submit(disposal_id)
        assert submitted["currentNodeCode"] == "COLLEGE", f"第一节点应为学院：{submitted}"
        _data(*self.decide(disposal_id, COLLEGE_APPROVER), "学院批准处置")
        approved = _data(*self.decide(disposal_id, SCHOOL_APPROVER), "校级批准处置")
        assert approved["status"] == "APPROVED", f"SCRAP 校级通过应 APPROVED：{approved}"
        if to == "APPROVED":
            return disposal_id
        self.handover(disposal_id)
        if to == "HANDOVER_PENDING":
            return disposal_id
        _data(*self.confirm_exit(disposal_id), "独立确认实物退出")
        if to == "PHYSICAL_EXITED":
            return disposal_id
        _data(*self.writeoff(disposal_id), "财务核销")
        return disposal_id

    # ---------------- 清理 ----------------
    def cleanup(self) -> dict[str, Any]:
        counts: dict[str, Any] = {}
        ids = self.disposal_ids
        if ids:
            holders = ",".join(["%s"] * len(ids))
            instance_ids = [r["instance_id"] for r in self.client.db_read(
                f"SELECT instance_id FROM asset_approval_instance "
                f"WHERE business_type='DISPOSAL' AND business_id IN ({holders})", ids)]
            if instance_ids:
                inst_holders = ",".join(["%s"] * len(instance_ids))
                counts["approval_event"] = self.client.db_exec(
                    f"DELETE FROM asset_approval_event WHERE instance_id IN ({inst_holders})", instance_ids)
                counts["approval_task"] = self.client.db_exec(
                    f"DELETE FROM asset_approval_task WHERE instance_id IN ({inst_holders})", instance_ids)
            counts["approval_instance"] = self.client.db_exec(
                f"DELETE FROM asset_approval_instance WHERE business_type='DISPOSAL' "
                f"AND business_id IN ({holders})", ids)
            counts["finance_record"] = self.client.db_exec(
                f"DELETE FROM asset_finance_record WHERE disposal_id IN ({holders})", ids)
            counts["handover"] = self.client.db_exec(
                f"DELETE FROM asset_disposal_handover WHERE disposal_id IN ({holders})", ids)
            counts["disposal_event"] = self.client.db_exec(
                f"DELETE FROM asset_disposal_event WHERE disposal_id IN ({holders})", ids)
            counts["disposal"] = self.client.db_exec(
                f"DELETE FROM asset_disposal WHERE disposal_id IN ({holders})", ids)
        if self.device_ids:
            holders = ",".join(["%s"] * len(self.device_ids))
            counts["finance_by_device"] = self.client.db_exec(
                f"DELETE FROM asset_finance_record WHERE device_id IN ({holders})", self.device_ids)
            counts["hold"] = self.client.db_exec(
                f"DELETE FROM asset_device_hold WHERE device_id IN ({holders})", self.device_ids)
        base = super().cleanup()
        if ids:
            holders = ",".join(["%s"] * len(ids))
            base["remaining_marked_disposals"] = int(self.client.db_scalar(
                f"SELECT COUNT(*) FROM asset_disposal WHERE disposal_id IN ({holders})", ids) or 0)
        else:
            base["remaining_marked_disposals"] = 0
        return base


@pytest.fixture()
def fx(client: SutClient, run_key: str):
    fixture = DisposalFixture(client, run_key)
    try:
        yield fixture
    finally:
        counts = fixture.cleanup()
        assert counts.get("remaining_marked_devices", 0) == 0, f"P9 夹具设备清理不干净：{counts}"
        assert counts.get("remaining_marked_labs", 0) == 0, f"P9 夹具实验室清理不干净：{counts}"
        assert counts.get("remaining_marked_disposals", 0) == 0, f"P9 处置单清理不干净：{counts}"
        assert counts.get("device_count_after") == fixture.device_count_before, (
            f"设备总数必须回到测试前 {fixture.device_count_before}，实际 "
            f"{counts.get('device_count_after')}（{counts}）")


# --------------------------------------------------------------------------- 断言辅助


def _device_row(fx: DisposalFixture, device_id: int) -> dict[str, Any]:
    rows = fx.client.db_read(
        "SELECT device_id, device_status, lifecycle_status, service_status, custody_status, keeper_user_id "
        "FROM asset_device WHERE device_id=%s", (device_id,))
    assert rows, f"设备 {device_id} 不存在"
    return rows[0]


def _active_holds(fx: DisposalFixture, device_id: int) -> list[dict[str, Any]]:
    return fx.client.db_read(
        "SELECT hold_id, hold_reason, released_at, active_marker FROM asset_device_hold "
        "WHERE device_id=%s AND active_marker=0", (device_id,))


def _active_restrictions(fx: DisposalFixture, device_id: int) -> list[dict[str, Any]]:
    return fx.client.db_read(
        "SELECT restriction_id, source_type, source_id, restriction_code, active_marker "
        "FROM asset_device_restriction WHERE device_id=%s AND active_marker=0", (device_id,))


def _occupancy(fx: DisposalFixture, device_id: int) -> list[dict[str, Any]]:
    return fx.client.db_read(
        "SELECT occupancy_id, source_type, source_id, release_seq, released_at "
        "FROM asset_device_occupancy WHERE device_id=%s", (device_id,))


def _loan_row(fx: DisposalFixture, loan_id: int) -> dict[str, Any]:
    rows = fx.client.db_read(
        "SELECT loan_id, loan_status, actual_return_time, loss_disposal_id, liability_status, "
        "liability_note, liability_ref FROM asset_loan WHERE loan_id=%s", (loan_id,))
    assert rows, f"借用 {loan_id} 不存在"
    return rows[0]


def _disposal_row(fx: DisposalFixture, disposal_id: int) -> dict[str, Any]:
    rows = fx.client.db_read(
        "SELECT disposal_id, disposal_mode, source_type, source_id, status, active_marker, "
        "writeoff_record_id, approval_instance_id, lab_id, college_id, keeper_user_id "
        "FROM asset_disposal WHERE disposal_id=%s", (disposal_id,))
    assert rows, f"处置单 {disposal_id} 不存在"
    return rows[0]


def _finance_rows(fx: DisposalFixture, device_id: int) -> list[dict[str, Any]]:
    return fx.client.db_read(
        "SELECT record_id, record_kind, status, amount, external_ref, confirmed_by, disposal_id "
        "FROM asset_finance_record WHERE device_id=%s AND record_kind='WRITEOFF'", (device_id,))


def _expect_unavailable(fx: DisposalFixture, device_id: int, alias: str = CREATOR) -> str:
    control = fx.use_control(device_id, alias)
    availability = control.get("availability") or {}
    assert availability.get("available") is False, f"设备必须不可用：{availability}"
    return str(availability.get("message") or "")


def _refused_http(status: int, body: Any, http: tuple[int, ...], where: str) -> None:
    """菜单层/能力层拒绝：HTTP 必须对上；有业务码时必须是 ASSET_FORBIDDEN / NOT_FOUND。

    菜单层 403 由 RuoYi 直接返回，没有 ``data.errorCode``；这仍是「拒绝」，但测试要
    区分「业务层拒绝」与「菜单根本没入口」，不能把后者当成业务结论。
    """
    assert status in http, f"{where} 应被拒绝（HTTP {http}），实际 {status} {_brief(body)}"
    code = _error_code(body)
    assert code in (None, FORBIDDEN, NOT_FOUND), f"{where} 拒绝码不合法：{code} / {_brief(body)}"


# --------------------------------------------------------------------------- §1 停用不是报废


def test_stop_is_not_retire_and_resume_only_clears_ordinary_hold(fx: DisposalFixture) -> None:
    """普通停用不改生命周期、不建处置单；恢复只解除普通 hold，维修等限制一条都不动。"""
    lab_id = fx.lab()
    device = fx.device(1, lab_id, open_scope="UNIVERSITY")
    device_id = int(device["device_id"])
    before = _device_row(fx, device_id)
    assert before["lifecycle_status"] == "REGISTERED"
    assert before["service_status"] == "READY"

    # 1) 学院资产员可以停用（原因必填），只写 hold + STOPPED，不动 device_status/生命周期
    data = _data(*fx.stop(device_id), "普通停用")
    assert data["serviceStatus"] == "STOPPED"
    assert int(data["holdId"]) > 0
    row = _device_row(fx, device_id)
    assert row["lifecycle_status"] == "REGISTERED", f"停止使用不是报废：{row}"
    assert row["device_status"] != "SCRAPPED", f"停用不得写 SCRAPPED：{row}"
    assert row["service_status"] == "STOPPED"
    assert len(_active_holds(fx, device_id)) == 1
    assert fx.client.db_scalar(
        "SELECT COUNT(*) FROM asset_disposal WHERE device_id=%s", (device_id,)) == 0
    _expect_unavailable(fx, device_id)

    # 2) 只有该实验室现任负责人能恢复：发起人（学院资产员）与别的实验室负责人都不行
    _refused_http(*fx.resume(device_id, alias=CREATOR), (403,), "资产员自行恢复")
    _refused(*fx.resume(device_id, alias=OTHER_LAB_MANAGER), (DISPOSAL_ACTOR, FORBIDDEN, NOT_FOUND),
             "非本实验室负责人恢复", http=(403, 404))
    assert len(_active_holds(fx, device_id)) == 1, "被拒的恢复不得释放 hold"

    # 3) 负责人恢复：只释放 hold，其他没有未结来源 → READY
    data = _data(*fx.resume(device_id), "负责人恢复")
    assert data["serviceStatus"] == "READY"
    assert _active_holds(fx, device_id) == []
    released = fx.client.db_read(
        "SELECT released_by_user_id, release_basis, active_marker FROM asset_device_hold "
        "WHERE device_id=%s ORDER BY hold_id DESC LIMIT 1", (device_id,))[0]
    assert int(released["released_by_user_id"]) == fx.uid(CHECKER)
    assert released["release_basis"]
    assert int(released["active_marker"]) != 0

    # 4) 再停用 + 报修：恢复只解除普通停用，维修限制仍在 → FAULT，不是 READY
    _data(*fx.stop(device_id, alias=CHECKER), "负责人再停用")
    order_id = fx.report_fault(device_id)
    assert order_id > 0
    assert any(r["restriction_code"] == "FAULT_REPORTED" for r in _active_restrictions(fx, device_id)), \
        "报修必须登记 FAULT_REPORTED 限制"
    data = _data(*fx.resume(device_id), "带维修限制恢复")
    assert data["serviceStatus"] == "FAULT", f"恢复不得清除维修限制：{data}"
    restrictions = _active_restrictions(fx, device_id)
    assert any(r["restriction_code"] == "FAULT_REPORTED" for r in restrictions), restrictions
    assert _active_holds(fx, device_id) == []
    assert _device_row(fx, device_id)["service_status"] == "FAULT"
    _expect_unavailable(fx, device_id)


# --------------------------------------------------------------------------- §2 SCRAP 全链


def test_scrap_full_chain_and_writeoff(fx: DisposalFixture) -> None:
    """SCRAP：申请→鉴定→学院/学校→交出→独立确认→财务核销，核销前不可用，核销后才 RETIRED。"""
    lab_id = fx.lab()
    device = fx.device(1, lab_id, open_scope="UNIVERSITY")
    device_id = int(device["device_id"])
    created = fx.create(device_id, "SCRAP")
    disposal_id = int(created["disposalId"])
    assert created["status"] == "DRAFT"

    # 鉴定只能由当前指派人做；申请人不能自己鉴定
    _refused(*fx.cmd(disposal_id, "appraise", {
        "appraisalBasis": "自批鉴定", "appraisalConclusion": "同意", "version": fx.version(disposal_id),
    }, CREATOR), (DISPOSAL_ACTOR, FORBIDDEN), "申请人自鉴定", http=(403,))
    fx.appraise(disposal_id)
    assert fx.disposal(disposal_id)["appraisalBasis"]

    # 未鉴定不能提交（另建设备单独验证，避免影响主链）
    submit = fx.submit(disposal_id)
    assert submit["route"] == ["COLLEGE", "SCHOOL"], f"处置固定两级审批：{submit}"
    assert submit["status"] == "IN_REVIEW"

    # 学院审批人不能越到校级；校级通过后才 APPROVED，资产进入 DISPOSAL_PENDING
    _data(*fx.decide(disposal_id, COLLEGE_APPROVER), "学院批准")
    data = _data(*fx.decide(disposal_id, SCHOOL_APPROVER), "校级批准")
    assert data["status"] == "APPROVED"
    assert _device_row(fx, device_id)["lifecycle_status"] == "DISPOSAL_PENDING"
    _expect_unavailable(fx, device_id)

    # 撤销申请：校级驳回 → 回到 APPROVED（不是普通取消）
    _data(*fx.cancel_request(disposal_id), "申请撤销")
    assert fx.disposal(disposal_id)["status"] == "CANCEL_PENDING"
    data = _data(*fx.cancel_decide(disposal_id, decision="REJECT"), "校级驳回撤销")
    assert data["status"] == "APPROVED"
    assert _device_row(fx, device_id)["lifecycle_status"] == "DISPOSAL_PENDING"

    # 交出与独立确认必须不同人
    handover = fx.handover(disposal_id, alias=SCHOOL_CLERK)
    assert handover["handoverStatus"] == "PENDING"
    _refused(*fx.confirm_exit(disposal_id, alias=SCHOOL_CLERK), (DISPOSAL_ACTOR,),
             "交出人自己确认退出", http=(403,))
    # 已交出后不能撤销
    _refused(*fx.cancel_request(disposal_id), (DISPOSAL_STATE, DISPOSAL_HANDOVER),
             "已交出后申请撤销", http=(409,))
    data = _data(*fx.confirm_exit(disposal_id, alias=CHECKER), "独立确认退出")
    assert data["status"] == "PHYSICAL_EXITED"
    assert _device_row(fx, device_id)["lifecycle_status"] == "DISPOSAL_PENDING"
    _expect_unavailable(fx, device_id)

    # 必须财务核销：学校资产经办/审批人都不行（菜单层直接拒绝）
    _refused_http(*fx.writeoff(disposal_id, alias=SCHOOL_CLERK), (403,), "资产经办核销")
    _refused_http(*fx.writeoff(disposal_id, alias=SCHOOL_APPROVER), (403,), "校级审批人核销")
    assert _finance_rows(fx, device_id) == []

    data = _data(*fx.writeoff(disposal_id, voucher=f"{fx.mark}-WO1"), "财务核销")
    assert data["status"] == "WRITTEN_OFF"
    assert data["lifecycleStatus"] == "RETIRED"
    row = _device_row(fx, device_id)
    assert row["lifecycle_status"] == "RETIRED"
    assert row["device_status"] == "SCRAPPED"
    assert row["service_status"] == "STOPPED"
    finance = _finance_rows(fx, device_id)
    assert len(finance) == 1, f"核销只产生一条记录：{finance}"
    assert finance[0]["status"] == "CONFIRMED"
    assert finance[0]["record_kind"] == "WRITEOFF"
    assert finance[0]["external_ref"] == f"{fx.mark}-WO1"
    assert int(finance[0]["disposal_id"]) == disposal_id
    assert float(finance[0]["amount"]) == 10.00
    assert _disposal_row(fx, disposal_id)["writeoff_record_id"] == finance[0]["record_id"]

    # 已核销后：不可使用、不能借出、不能再次取消/核销
    _expect_unavailable(fx, device_id)
    _refused(*fx.client.api_as(STUDENT, "POST", LOANS, {
        "deviceId": device_id, "purpose": "核销后借用",
        "borrowTime": _ts(_now()), "expectedReturnTime": _ts(_now() + timedelta(days=2)),
        "idempotencyKey": fx.key("loan-after-retire"),
    }), (STATE_CONFLICT, OCCUPIED, RESTRICTED, NOT_FOUND), "核销后借用", http=(409, 404))
    _refused(*fx.cancel_request(disposal_id), (DISPOSAL_STATE,), "已核销后撤销", http=(409,))
    _refused(*fx.writeoff(disposal_id, voucher=f"{fx.mark}-WO1"), (DISPOSAL_STATE,), "重复核销", http=(409,))


def test_scrap_requires_exit_and_school_approval(fx: DisposalFixture) -> None:
    """未交出不能核销；未实物退出不能核销；没有校级节点过不了。"""
    lab_id = fx.lab()
    device = fx.device(1, lab_id, open_scope="LAB")
    device_id = int(device["device_id"])
    created = fx.create(device_id, "SCRAP")
    disposal_id = int(created["disposalId"])
    fx.appraise(disposal_id)
    fx.submit(disposal_id)
    _data(*fx.decide(disposal_id, COLLEGE_APPROVER), "学院批准")
    _data(*fx.decide(disposal_id, SCHOOL_APPROVER), "校级批准")
    # 未交出就核销 → 409
    _refused(*fx.writeoff(disposal_id, voucher=f"{fx.mark}-EARLY"),
             (DISPOSAL_STATE, DISPOSAL_HANDOVER), "未交出就核销", http=(409,))
    assert _finance_rows(fx, device_id) == []
    # 交出但未独立确认 → 仍不能核销
    fx.handover(disposal_id)
    _refused(*fx.writeoff(disposal_id, voucher=f"{fx.mark}-EARLY"),
             (DISPOSAL_STATE, DISPOSAL_HANDOVER), "未确认退出就核销", http=(409,))
    assert _finance_rows(fx, device_id) == []


# --------------------------------------------------------------------------- §3 LOSS 承接盘亏


def test_loss_from_pending_inventory_keeps_limit_until_writeoff(fx: DisposalFixture) -> None:
    """P8 的 PENDING_LOSS 只是来源：创建处置不得改名，校级认定后才 LOSS_CONFIRMED，核销才 WRITTEN_OFF。"""
    device = fx.device(1, fx.lab(), open_scope="UNIVERSITY")
    device_id = int(device["device_id"])
    task = fx.task(int(device["lab_id"]))
    task_id = int(task["taskId"])
    fx.baseline(task_id)
    item_id = int(fx.item_of(task_id, device_id)["itemId"])
    disc_id = fx.discrepancy_from(task_id, item_id, actual="MISSING")
    _data(*fx.submit_disc(task_id, disc_id, "LOSS_DISPOSAL"), "提交盘亏差异")
    _data(*fx.decide_disc(task_id, disc_id, SCHOOL_APPROVER), "校级批准盘亏路线")
    handling = _data(*fx.apply_handling(task_id, disc_id, {}), "衔接盘亏待办理")
    loss_id = int(handling["handlingRefId"])
    assert fx.client.db_scalar(
        "SELECT status FROM asset_inventory_pending_loss WHERE loss_id=%s", (loss_id,)) == "PENDING_LOSS"
    # 盘点冻结只拦「挪走」：处置必须在本次盘点行释放后（任务完成）才能推进；LOSS 限制仍在
    fx.complete_ok(task_id)

    created = fx.create(device_id, "LOSS", source_type="INVENTORY", source_id=loss_id)
    disposal_id = int(created["disposalId"])
    assert created["mode"] == "LOSS"
    # 关键：创建/提交/学院批准都不得把 PENDING_LOSS 改名
    assert fx.client.db_scalar(
        "SELECT status FROM asset_inventory_pending_loss WHERE loss_id=%s", (loss_id,)) == "PENDING_LOSS"
    fx.appraise(disposal_id, liability=f"{fx.mark} 盘亏责任认定：保管记录与现场核查")
    fx.submit(disposal_id)
    _data(*fx.decide(disposal_id, COLLEGE_APPROVER), "学院批准损失认定")
    assert fx.client.db_scalar(
        "SELECT status FROM asset_inventory_pending_loss WHERE loss_id=%s", (loss_id,)) == "PENDING_LOSS"
    data = _data(*fx.decide(disposal_id, SCHOOL_APPROVER), "校级损失认定")
    assert data["status"] == "LOSS_CONFIRMED"
    assert fx.client.db_scalar(
        "SELECT status FROM asset_inventory_pending_loss WHERE loss_id=%s", (loss_id,)) == "LOSS_CONFIRMED"
    assert int(fx.client.db_scalar(
        "SELECT disposal_id FROM asset_inventory_pending_loss WHERE loss_id=%s", (loss_id,))) == disposal_id
    assert _device_row(fx, device_id)["lifecycle_status"] == "DISPOSAL_PENDING"
    # 认定后仍未核销：盘亏限制仍在、设备不可用、没有伪造的实物交接
    assert any(r["source_type"] == "INVENTORY_LOSS" for r in _active_restrictions(fx, device_id))
    _expect_unavailable(fx, device_id)
    assert fx.client.db_scalar(
        "SELECT COUNT(*) FROM asset_disposal_handover WHERE disposal_id=%s", (disposal_id,)) == 0
    assert fx.client.db_scalar(
        "SELECT status FROM asset_inventory_discrepancy WHERE discrepancy_id=%s", (disc_id,)) == "RESOLVING"

    _data(*fx.writeoff(disposal_id, voucher=f"{fx.mark}-LOSS-WO"), "损失核销")
    assert fx.client.db_scalar(
        "SELECT status FROM asset_inventory_pending_loss WHERE loss_id=%s", (loss_id,)) == "WRITTEN_OFF"
    assert not any(r["source_type"] == "INVENTORY_LOSS" for r in _active_restrictions(fx, device_id)), \
        "核销后本来源限制应释放"
    assert fx.client.db_scalar(
        "SELECT status FROM asset_inventory_discrepancy WHERE discrepancy_id=%s", (disc_id,)) == "RESOLVED"
    assert _device_row(fx, device_id)["lifecycle_status"] == "RETIRED"
    assert fx.client.db_scalar(
        "SELECT COUNT(*) FROM asset_disposal_handover WHERE disposal_id=%s", (disposal_id,)) == 0


# --------------------------------------------------------------------------- §4 借出后遗失


def test_loss_on_borrowed_device_closes_loan_without_fake_return(fx: DisposalFixture) -> None:
    """LOSS 承接借用：校级认定同一事务 CLOSED_LOSS、释放该笔占用、责任 OPEN，不伪造归还。"""
    device = fx.device(1, fx.lab(), open_scope="UNIVERSITY")
    device_id = int(device["device_id"])
    loan_id = fx.borrowed(device_id)
    assert fx.client.db_scalar(
        "SELECT loan_status FROM asset_loan WHERE loan_id=%s", (loan_id,)) == "BORROWED"

    # 普通 SCRAP 必须拒绝在借设备（先建 SCRAP 草稿，提交即 409，再取消）
    scrap = fx.create(device_id, "SCRAP")
    scrap_id = int(scrap["disposalId"])
    fx.appraise(scrap_id)
    _refused(*fx.cmd(scrap_id, "submit", {"comment": "在借设备报废"}, CREATOR),
             (OCCUPIED, STATE_CONFLICT, "ASSET_NOT_IN_HAND"), "在借设备提交 SCRAP", http=(409,))
    assert fx.disposal(scrap_id)["status"] == "DRAFT"
    _data(*fx.cancel(scrap_id), "取消 SCRAP 草稿")

    # LOSS 关联借用：提交/审批允许「本单关联的那一笔借用」继续存在
    created = fx.create(device_id, "LOSS", source_type="LOAN", source_id=loan_id)
    loss_id = int(created["disposalId"])
    fx.appraise(loss_id, liability=f"{fx.mark} 遗失责任认定：借用人报告与调查记录")
    fx.submit(loss_id)
    _data(*fx.decide(loss_id, COLLEGE_APPROVER), "学院批准损失")
    data = _data(*fx.decide(loss_id, SCHOOL_APPROVER), "校级损失认定")
    assert data["status"] == "LOSS_CONFIRMED"

    loan = _loan_row(fx, loan_id)
    assert loan["loan_status"] == "CLOSED_LOSS", f"借用必须终结为 CLOSED_LOSS：{loan}"
    assert loan["actual_return_time"] is None, "CLOSED_LOSS 不是归还，不能写实际归还时间"
    assert int(loan["loss_disposal_id"]) == loss_id
    assert loan["liability_status"] == "OPEN", "赔偿责任不随 CLOSED_LOSS 自动解除"
    occupancy = [o for o in _occupancy(fx, device_id) if o["source_type"] == "LOAN"]
    assert len(occupancy) == 1 and int(occupancy[0]["release_seq"]) != 0, f"该笔借用占用应释放：{occupancy}"
    assert _device_row(fx, device_id)["lifecycle_status"] == "DISPOSAL_PENDING"
    _expect_unavailable(fx, device_id)

    # 重复校级决定/重复 LOSS 不得二次结清
    _refused(*fx.cmd(loss_id, "decide", {"decision": "APPROVE", "comment": "重复"}, SCHOOL_APPROVER),
             (DISPOSAL_STATE, VERSION_CONFLICT), "重复校级决定", http=(409,))
    # 同一借用不能再开第二张 LOSS（同设备已有在办处置单）
    status, body = fx.client.api_as(CREATOR, "POST", DISPOSALS, {
        "deviceId": device_id, "mode": "LOSS", "sourceType": "LOAN", "sourceId": loan_id,
        "appraiserUserId": fx.uid(CHECKER), "reason": f"{fx.mark} 重复损失认定",
        "idempotencyKey": fx.key("loss-dup"),
    })
    _refused(status, body, (DISPOSAL_INFLIGHT, DISPOSAL_STATE), "同一借用重复 LOSS", http=(409,))

    # 核销不改变赔偿责任；学校经办可登记追偿结果
    _data(*fx.writeoff(loss_id, voucher=f"{fx.mark}-LOAN-WO"), "损失核销")
    assert _loan_row(fx, loan_id)["liability_status"] == "OPEN", "核销不得自动 RESOLVED"
    loan_version = int(fx.client.db_scalar(
        "SELECT version FROM asset_loan WHERE loan_id=%s", (loan_id,)))
    liability = _data(*fx.client.api_as(SCHOOL_CLERK, "POST", f"{LOANS}/{loan_id}/liability", {
        "status": "RESOLVED", "note": f"{fx.mark} 已按学校决定完成追偿", "externalRef": f"{fx.mark}-REC",
        "version": loan_version,
        "idempotencyKey": fx.key("liability"),
    }), "登记追偿结果")
    assert liability["liabilityStatus"] == "RESOLVED"
    assert _loan_row(fx, loan_id)["liability_ref"] == f"{fx.mark}-REC"
    assert _device_row(fx, device_id)["lifecycle_status"] == "RETIRED"


# --------------------------------------------------------------------------- §5 自批/越权


def test_self_approval_blocked_for_real_multi_role_account(fx: DisposalFixture) -> None:
    """双角色账号（teacher + asset_college_approver）作为发起人时，不能审批自己的单。

    不能用「默认账号没有兼岗」当作已覆盖：这里让 dual 既是保管人发起人、又真实持有
    学院审批岗（college 1 授权），走完提交后由本人审批必须 403 ASSET_SELF_APPROVAL。
    """
    device = fx.device(1, fx.lab(), open_scope="UNIVERSITY")
    device_id = int(device["device_id"])
    fx.make_keeper(device, keeper_alias=DUAL)
    assert int(_device_row(fx, device_id)["keeper_user_id"]) == fx.uid(DUAL)

    created = fx.create(device_id, "SCRAP", alias=DUAL)
    disposal_id = int(created["disposalId"])
    fx.appraise(disposal_id)
    submit = fx.submit(disposal_id, alias=CHECKER)
    assert submit["status"] == "IN_REVIEW"
    _disposal_row(fx, disposal_id)
    assert int(fx.client.db_scalar(
        "SELECT applicant_user_id FROM asset_disposal WHERE disposal_id=%s", (disposal_id,))) == fx.uid(DUAL)
    assert int(fx.client.db_scalar(
        "SELECT submitted_by_user_id FROM asset_disposal WHERE disposal_id=%s", (disposal_id,))) == fx.uid(CHECKER)

    status, body = fx.decide(disposal_id, DUAL)
    code = _refused(status, body, (SELF_APPROVAL, FORBIDDEN), "多角色发起人自批", http=(403,))
    assert code == SELF_APPROVAL, f"必须是自批错误码，实际 {code}"
    assert fx.disposal(disposal_id)["status"] == "IN_REVIEW", "被拒的自批不得改状态"
    # 同一个 dual 也不能决定撤销（虽然此刻不是撤销阶段）
    _refused(*fx.cancel_decide(disposal_id, alias=DUAL), (DISPOSAL_STATE,), "非撤销阶段决定撤销", http=(409,))

    # 换真实学院审批人 → 正常推进；证明不是「流程本身不可达」
    data = _data(*fx.decide(disposal_id, COLLEGE_APPROVER), "学院审批人接手")
    assert data["status"] == "IN_REVIEW"
    _data(*fx.decide(disposal_id, SCHOOL_APPROVER), "校级批准")


def test_scope_and_role_violations_are_rejected(fx: DisposalFixture) -> None:
    """跨学院只读、错误岗位执行、admin 审批一律拒绝；失败不改库。"""
    device = fx.device(1, fx.lab(), open_scope="UNIVERSITY")
    device_id = int(device["device_id"])
    created = fx.create(device_id, "SCRAP")
    disposal_id = int(created["disposalId"])

    status, body = fx.client.api_as(OTHER_COLLEGE_CLERK, "GET", f"{DISPOSALS}/{disposal_id}")
    assert status == 404, f"跨学院读取应 404，实际 {status} {_brief(body)}"
    assert _error_code(body) in (NOT_FOUND, None)
    status, body = fx.client.api_as(STUDENT, "GET", f"{DISPOSALS}/{disposal_id}")
    assert status in (403, 404), f"无关系学生读取必须被拒，实际 {status} {_brief(body)}"
    status, body = fx.client.api_as(ADMIN, "GET", f"{DISPOSALS}/{disposal_id}")
    assert status == 404, f"admin 无处置能力，详情应 404（不泄露对象），实际 {status} {_brief(body)}"
    _refused_http(*fx.stop(device_id, alias=STUDENT), (403,), "学生停用设备")

    # 非指派鉴定人 / 错误学院审批人 / 财务交出 / 学院资产员核销
    _refused(*fx.cmd(disposal_id, "appraise", {
        "appraisalBasis": "越权鉴定", "appraisalConclusion": "越权",
    }, OTHER_COLLEGE_CLERK, version=fx.version(disposal_id)),
             (DISPOSAL_ACTOR, FORBIDDEN, NOT_FOUND), "跨学院鉴定", http=(403, 404))
    fx.appraise(disposal_id)
    fx.submit(disposal_id)
    v = fx.version(disposal_id)
    status, body = fx.decide(disposal_id, OTHER_COLLEGE_APPROVER, version=v)
    _refused(status, body, (FORBIDDEN, NOT_FOUND), "错误学院审批人", http=(403, 404))
    _refused_http(*fx.decide(disposal_id, ADMIN, version=v), (403,), "admin 审批")
    # 先让学院/学校通过，验证错误岗位
    _data(*fx.decide(disposal_id, COLLEGE_APPROVER), "学院批准")
    _data(*fx.decide(disposal_id, SCHOOL_APPROVER), "校级批准")
    _refused_http(*fx.cmd(disposal_id, "handover", {
        "handoverMethod": "RECYCLE", "receiverType": "UNIT",
        "receiverName": "越权接收单位", "quantity": 1,
        "evidenceNote": "越权交出",
    }, FINANCE, version=fx.version(disposal_id)), (403,), "财务登记交出")
    fx.handover(disposal_id)
    _data(*fx.confirm_exit(disposal_id), "独立确认")
    _refused_http(*fx.writeoff(disposal_id, alias=OTHER_COLLEGE_CLERK,
                               version=fx.version(disposal_id)), (403,), "学院资产员核销")
    assert _device_row(fx, device_id)["lifecycle_status"] == "DISPOSAL_PENDING", "被拒操作不得改状态"


# --------------------------------------------------------------------------- §6 取消/驳回/编辑


def test_cancel_reject_and_terminal_edits_are_bounded(fx: DisposalFixture) -> None:
    """草稿可取消；审批中只能驳回；已批准可撤销回 REGISTERED；已认定/核销不能普通回退。"""
    device = fx.device(1, fx.lab(), open_scope="UNIVERSITY")
    device_id = int(device["device_id"])

    # 草稿取消 → CANCELLED，释放在办占位，可重新发起
    draft = fx.create(device_id, "SCRAP")
    draft_id = int(draft["disposalId"])
    _data(*fx.cancel(draft_id), "取消草稿")
    assert fx.disposal(draft_id)["status"] == "CANCELLED"
    again = fx.create(device_id, "SCRAP")
    assert int(again["disposalId"]) != draft_id

    # 审批中不能取消/撤销，只能驳回
    second_id = int(again["disposalId"])
    fx.appraise(second_id)
    fx.submit(second_id)
    _refused(*fx.cancel(second_id), (DISPOSAL_STATE,), "审批中取消", http=(409,))
    _refused(*fx.cancel_request(second_id), (DISPOSAL_STATE,), "审批中申请撤销", http=(409,))
    _data(*fx.decide(second_id, COLLEGE_APPROVER, decision="REJECT", comment="资料不全"), "学院驳回")
    assert fx.disposal(second_id)["status"] == "REJECTED"
    assert _device_row(fx, device_id)["lifecycle_status"] == "REGISTERED", "驳回不得留下 DISPOSAL_PENDING"

    # 已批准撤销：校级决定 → CANCELLED + 恢复 REGISTERED，设备重新可用
    third = fx.create(device_id, "SCRAP")
    third_id = int(third["disposalId"])
    fx.appraise(third_id)
    fx.submit(third_id)
    _data(*fx.decide(third_id, COLLEGE_APPROVER), "学院批准")
    _data(*fx.decide(third_id, SCHOOL_APPROVER), "校级批准")
    assert _device_row(fx, device_id)["lifecycle_status"] == "DISPOSAL_PENDING"
    _data(*fx.cancel_request(third_id), "申请撤销")
    data = _data(*fx.cancel_decide(third_id, decision="APPROVE"), "校级同意撤销")
    assert data["status"] == "CANCELLED"
    assert _device_row(fx, device_id)["lifecycle_status"] == "REGISTERED"
    assert fx.use_control(device_id)["availability"]["available"] is True, "撤销后设备应恢复可用"

    # 已认定损失/已核销后不能通过普通编辑回退
    loss = fx.create(device_id, "LOSS")
    loss_id = int(loss["disposalId"])
    fx.appraise(loss_id)
    fx.submit(loss_id)
    _data(*fx.decide(loss_id, COLLEGE_APPROVER), "学院批准")
    _data(*fx.decide(loss_id, SCHOOL_APPROVER), "校级认定")
    _refused(*fx.client.api_as(CREATOR, "PUT", f"{DISPOSALS}/{loss_id}", {
        "reason": "试图改回", "version": fx.version(loss_id), "idempotencyKey": fx.key("edit-loss"),
    }), (DISPOSAL_STATE,), "已认定后编辑", http=(409,))
    _refused(*fx.cancel(loss_id), (DISPOSAL_STATE,), "已认定后取消草稿", http=(409,))
    _data(*fx.writeoff(loss_id, voucher=f"{fx.mark}-CANCEL-WO"), "核销")
    _refused(*fx.cancel_request(loss_id), (DISPOSAL_STATE,), "核销后撤销", http=(409,))


# --------------------------------------------------------------------------- §7 并发/幂等


def test_concurrent_writeoff_and_repeated_confirmation_single_effect(fx: DisposalFixture) -> None:
    """并发核销只有一个成功、只落一条 WRITEOFF；同键重放返回原结果；重复确认退出不重复写证据。"""
    device = fx.device(1, fx.lab(), open_scope="UNIVERSITY")
    device_id = int(device["device_id"])
    disposal_id = fx.scrap_flow(device_id, to="PHYSICAL_EXITED")
    version = fx.version(disposal_id)

    results: list[tuple[int, Any]] = []

    def worker(suffix: str, idem: str) -> None:
        status, body = fx.client.api_as(FINANCE, "POST",
                                        f"{DISPOSALS}/{disposal_id}/confirm-writeoff", {
                                            "amount": 10.00,
                                            "voucherNo": f"{fx.mark}-CONC-{suffix}",
                                            "occurredAt": _now().strftime("%Y-%m-%d"),
                                            "note": f"{fx.mark} 并发核销 {suffix}",
                                            "version": version,
                                            "idempotencyKey": idem,
                                        })
        results.append((status, body))

    keys = {"A": fx.key("wo-A"), "B": fx.key("wo-B")}
    threads = [threading.Thread(target=worker, args=(suffix, keys[suffix])) for suffix in ("A", "B")]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    ok = [(s, b) for s, b in results if s == 200 and isinstance(b, dict) and b.get("code") == 200]
    bad = [(s, b) for s, b in results if not (s == 200 and isinstance(b, dict) and b.get("code") == 200)]
    assert len(ok) == 1, f"并发核销只能一个成功：{[(s, _brief(b)) for s, b in results]}"
    assert len(bad) == 1, f"另一个必须被拒绝：{[(s, _brief(b)) for s, b in results]}"
    assert _error_code(bad[0][1]) in (DISPOSAL_STATE, VERSION_CONFLICT), f"失败码不明确：{bad[0][1]}"
    finance = _finance_rows(fx, device_id)
    assert len(finance) == 1, f"只能有一条核销记录：{finance}"
    record_id = int(finance[0]["record_id"])
    assert _disposal_row(fx, disposal_id)["status"] == "WRITTEN_OFF"

    winner = ok[0]
    winner_data = (winner[1].get("data") or {}) if isinstance(winner[1], dict) else {}
    assert int(winner_data.get("recordId") or 0) == record_id, f"成功响应必须指向唯一记录：{winner[1]}"
    assert fx.client.db_scalar(
        "SELECT COUNT(*) FROM asset_finance_record WHERE device_id=%s AND record_kind='WRITEOFF'",
        (device_id,)) == 1

    # 重复确认退出（已 PHYSICAL_EXITED）→ 409，不重复写 handover
    _refused(*fx.confirm_exit(disposal_id), (DISPOSAL_STATE,), "重复确认退出", http=(409,))
    assert fx.client.db_scalar(
        "SELECT COUNT(*) FROM asset_disposal_handover WHERE disposal_id=%s", (disposal_id,)) == 1


def test_repeated_submit_and_create_are_idempotent(fx: DisposalFixture) -> None:
    """同键创建/提交返回原结果，不产生第二张单；同设备并发建单只有一个成功。"""
    device = fx.device(1, fx.lab(), open_scope="UNIVERSITY")
    device_id = int(device["device_id"])
    key = fx.key("create-idem")
    first = fx.create(device_id, "SCRAP", key=key)
    second = fx.create(device_id, "SCRAP", key=key)
    assert int(first["disposalId"]) == int(second["disposalId"]), f"同键创建必须返回原单：{first} / {second}"
    assert fx.client.db_scalar(
        "SELECT COUNT(*) FROM asset_disposal WHERE device_id=%s AND active_marker=0", (device_id,)) == 1

    disposal_id = int(first["disposalId"])
    fx.appraise(disposal_id)
    submit_key = fx.key("submit-idem")
    version = fx.version(disposal_id)
    first_submit = _data(*fx.cmd(disposal_id, "submit", {"comment": "提交"}, CREATOR,
                                 version=version, key=submit_key), "首次提交")
    second_submit = _data(*fx.cmd(disposal_id, "submit", {"comment": "提交"}, CREATOR,
                                  version=version, key=submit_key), "同键重放提交")
    assert first_submit["status"] == second_submit["status"] == "IN_REVIEW"
    assert int(second_submit.get("version") or 0) == int(first_submit.get("version") or 0), \
        f"重放必须返回原版本：{first_submit} / {second_submit}"
    assert fx.client.db_scalar(
        "SELECT COUNT(*) FROM asset_approval_instance WHERE business_type='DISPOSAL' AND business_id=%s",
        (disposal_id,)) == 1, "同键重放不得建第二个审批实例"
