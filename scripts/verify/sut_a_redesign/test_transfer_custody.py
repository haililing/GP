"""P7 验收：同室保管变更 / 跨实验室与跨学院调拨 / 拒收退回 / 范围与历史。

对应 business-spec 条目：A23（同室换人与跨院调拨确认后才更新责任）、A24（调拨后历史可见性与旧负责人权限）、
A33（旧 API 无绕过）、A35（重试/失效版本/并发冲突）。

约定
- 业务结论只来自真实接口；直接写库只用于「夹具前置」与「失败后库不变」断言。
- 所有夹具数据带 ``AI_AUTO_TEST_AREDESIGN_<runKey>`` 标识，按确定性谓词清理。
- 审批人集合由服务端按岗位 + 范围 + 独立性计算，测试不读 sys_role_menu 反推期望。
"""

from __future__ import annotations

import secrets
import threading
from datetime import timedelta
from typing import Any

import pytest

from scripts.verify.sut_a_redesign.client import SutClient
from scripts.verify.sut_a_redesign.test_usage_loan import (
    ADMIN,
    COLLEGE_CLERK,
    LAB_MANAGER,
    SCHOOL_CLERK,
    STUDENT,
    TEACHER,
    _brief,
    _denied,
    _error_code,
    _now,
    _ok,
    _ts,
)

pytestmark = pytest.mark.p7

# 账号别名（运行时配置里的 alias）
APPROVER_C1 = "appr101"          # 学院 1 审批人
APPROVER_C2 = "appr102"          # 学院 2 审批人
SCHOOL_APPROVER = "schappr"      # 校级审批人
LAB2_MANAGER = "lab_manager02"   # lab2 负责人（学院 1）
LAB6_MANAGER = "lab_manager06"   # lab6 负责人（学院 2）

LAB1 = 1                # 学院 1
LAB2 = 2                # 学院 1（同院跨室）
LAB6 = 6                # 学院 2（跨院）
COLLEGE1 = 1
COLLEGE2 = 2

# 错误码（契约固定）
STATE_CONFLICT = "ASSET_STATE_CONFLICT"
VERSION_CONFLICT = "ASSET_VERSION_CONFLICT"
OCCUPIED = "ASSET_OCCUPIED"
RESTRICTED = "ASSET_RESTRICTED"
CUSTODY_NOT_RECEIVED = "ASSET_CUSTODY_NOT_RECEIVED"
TRANSFER_ACTOR = "ASSET_TRANSFER_ACTOR"
TRANSFER_STATE = "ASSET_TRANSFER_STATE"
TRANSFER_SNAPSHOT = "ASSET_TRANSFER_SNAPSHOT"
TRANSFER_INFLIGHT = "ASSET_TRANSFER_INFLIGHT"
REVIEWER_MISSING = "ASSET_REVIEWER_MISSING"
UPGRADE_REQUIRED = "ASSET_WORKFLOW_UPGRADE_REQUIRED"
NOT_FOUND = "ASSET_NOT_FOUND"
FORBIDDEN = "ASSET_FORBIDDEN"

PUBLIC = (403, 404)
CONFLICT = (403, 409)


def _rows(body: Any) -> list[dict[str, Any]]:
    """列表接口兼容 RuoYi 的 {rows,total} 与 AjaxResult.data.{rows,total}。"""
    if isinstance(body, dict):
        if isinstance(body.get("rows"), list):
            return list(body["rows"])
        data = body.get("data")
        if isinstance(data, dict) and isinstance(data.get("rows"), list):
            return list(data["rows"])
    return []


def _data(status: int, body: Any, where: str) -> dict[str, Any]:
    value = _ok(status, body, where)
    assert isinstance(value, dict), f"{where} 的 data 应为对象，实际 {_brief(value)}"
    return value


class TransferFixture:
    """P7 夹具：专用设备 + 同室换人 + 调拨单，全部走真实接口。"""

    def __init__(self, client: SutClient, run_key: str):
        self.client = client
        self.run_key = run_key
        self.nonce = secrets.token_hex(4).upper()
        self.mark = f"AI_AUTO_TEST_AREDESIGN_{run_key}"
        self._seq = 0
        self.device_ids: list[int] = []
        self.transfer_ids: list[int] = []
        self.custody_change_ids: list[int] = []

    # ---------------- 基础 ----------------
    def key(self, name: str) -> str:
        self._seq += 1
        return f"{self.run_key}-{self.nonce}-{name}-{self._seq}"

    def uid(self, alias: str) -> int:
        return int(self.client.user_id(self.client.runtime.creds(alias)[0]))

    def device(self, seq: int, lab_id: int = LAB1) -> dict[str, Any]:
        code = f"{self.mark}_P7D{self.nonce}_{seq:02d}"
        status, body = self.client.api_as(SCHOOL_CLERK, "POST", "/asset/device/legacy-intake", {
            "assetCode": code,
            "deviceName": f"{code} P7 调拨设备",
            "categoryId": 1,
            "labId": lab_id,
            "departmentId": 103,
            "location": "AI-P7-FIXTURE",
            "purchasePrice": 2000.00,
            "statusReason": "IN_STOCK",
            "sourceNote": f"{code} P7 夹具历史卡片",
            "remark": f"{self.mark} P7 夹具，可整批清理",
        })
        _data(status, body, f"历史补录 P7 夹具设备 {code}")
        rows = self.client.db_read(
            "SELECT device_id, lab_id, keeper_user_id, custody_status, location FROM asset_device "
            "WHERE asset_code=%s", (code,))
        assert rows, f"夹具设备 {code} 未落库"
        device_id = int(rows[0]["device_id"])
        self.device_ids.append(device_id)
        # 夹具设备默认开放范围是 LAB；学生预约/借用/使用要先放开到全校，
        # 否则被拒的原因会是「无准入资格」，验不到在途/占用这一类判据。
        status, body = self.client.api_as(LAB_MANAGER, "POST",
                                          f"/asset/availability/{device_id}/open-scope",
                                          {"openScope": "UNIVERSITY", "note": f"{self.mark} 夹具口径"})
        _data(status, body, f"调宽夹具设备 {device_id} 开放范围")
        return {
            "device_id": device_id,
            "asset_code": code,
            "lab_id": int(rows[0]["lab_id"]),
            "keeper_user_id": rows[0]["keeper_user_id"],
            "custody_status": rows[0]["custody_status"],
            "location": rows[0]["location"],
        }

    def make_keeper(self, device: dict[str, Any], keeper_alias: str = TEACHER) -> dict[str, Any]:
        """用 P4 保管交接把夹具设备的实物保管人设成指定账号（真实三段确认）。"""
        keeper_id = self.uid(keeper_alias)
        status, body = self.client.api_as(COLLEGE_CLERK, "POST", "/asset/custody-changes", {
            "deviceId": device["device_id"],
            "toKeeperUserId": keeper_id,
            "toLocation": "AI-P7-KEEPER",
            "reason": f"{self.mark} 同室换保管人前置",
            "idempotencyKey": self.key("custody"),
        })
        data = _data(status, body, "发起同室保管交接")
        change_id = int(data["changeId"])
        self.custody_change_ids.append(change_id)
        version = int(data.get("version") or 0)
        status, body = self.client.api_as(COLLEGE_CLERK, "POST",
                                          f"/asset/custody-changes/{change_id}/submit",
                                          {"version": version, "idempotencyKey": self.key("custody-submit")})
        version = int(_data(status, body, "提交同室保管交接")["version"])
        status, body = self.client.api_as(LAB_MANAGER, "POST",
                                          f"/asset/custody-changes/{change_id}/handover",
                                          {"handoverNote": f"{self.mark} 交出", "version": version,
                                           "idempotencyKey": self.key("custody-handover")})
        version = int(_data(status, body, "同室交接确认交出")["version"])
        status, body = self.client.api_as(keeper_alias, "POST",
                                          f"/asset/custody-changes/{change_id}/receive",
                                          {"decision": "RECEIVE", "comment": f"{self.mark} 本人接收",
                                           "version": version,
                                           "idempotencyKey": self.key("custody-receive")})
        _data(status, body, "同室交接本人接收")
        row = self.device_row(device["device_id"])
        assert int(row["keeper_user_id"]) == keeper_id, f"夹具保管人未生效：{row}"
        return row

    # ---------------- 调拨 ----------------
    def create(self, device_id: int, to_lab: int, to_keeper_alias: str,
               applicant: str = LAB_MANAGER, location: str = "AI-P7-TARGET") -> int:
        status, body = self.client.api_as(applicant, "POST", "/asset/transfers", {
            "deviceId": device_id,
            "toLabId": to_lab,
            "toKeeperUserId": self.uid(to_keeper_alias),
            "toLocation": location,
            "reason": f"{self.mark} P7 调拨",
            "idempotencyKey": self.key("transfer"),
        })
        data = _data(status, body, "创建调拨草稿")
        transfer_id = int(data["transferId"])
        self.transfer_ids.append(transfer_id)
        return transfer_id

    def detail(self, transfer_id: int, alias: str = LAB_MANAGER) -> dict[str, Any]:
        status, body = self.client.api_as(alias, "GET", f"/asset/transfers/{transfer_id}")
        return _data(status, body, f"调拨详情 {transfer_id}")

    def version(self, transfer_id: int, alias: str = LAB_MANAGER) -> int:
        detail = self.detail(transfer_id, alias)
        return int(detail["version"])

    def status_of(self, transfer_id: int) -> str:
        return str(self.detail(transfer_id)["transfer"]["status"])

    def submit(self, transfer_id: int, alias: str = LAB_MANAGER) -> dict[str, Any]:
        status, body = self.client.api_as(alias, "POST",
                                          f"/asset/transfers/{transfer_id}/submit",
                                          {"version": self.version(transfer_id, alias),
                                           "idempotencyKey": self.key("submit")})
        return _data(status, body, "提交调拨")

    def decide(self, transfer_id: int, alias: str, decision: str = "APPROVE",
               comment: str = "同意") -> tuple[int, Any]:
        return self.client.api_as(alias, "POST", f"/asset/transfers/{transfer_id}/decide", {
            "decision": decision,
            "comment": comment,
            "version": self.version(transfer_id),
            "idempotencyKey": self.key("decide"),
        })

    def approve_route(self, transfer_id: int, approvers: list[str]) -> dict[str, Any]:
        last = self.detail(transfer_id)
        for alias in approvers:
            status, body = self.decide(transfer_id, alias)
            last = _data(status, body, f"调拨审批（{alias}）")
        return last

    def handover(self, transfer_id: int, alias: str = LAB_MANAGER) -> tuple[int, Any]:
        return self.client.api_as(alias, "POST", f"/asset/transfers/{transfer_id}/handover", {
            "checklist": "设备、附件、外观、序列号已核对",
            "note": f"{self.mark} 实物交出",
            "version": self.version(transfer_id),
            "idempotencyKey": self.key("handover"),
        })

    def receive(self, transfer_id: int, alias: str = LAB2_MANAGER) -> tuple[int, Any]:
        return self.client.api_as(alias, "POST", f"/asset/transfers/{transfer_id}/receive", {
            "checklist": "设备、附件、外观、序列号已核对",
            "note": f"{self.mark} 本人接收",
            "version": self.version(transfer_id),
            "idempotencyKey": self.key("receive"),
        })

    # ---------------- 查询 ----------------
    def device_row(self, device_id: int) -> dict[str, Any]:
        rows = self.client.db_read(
            "SELECT device_id, asset_code, lab_id, department_id, keeper_user_id, location, "
            "       custody_status, lifecycle_status, service_status, device_status, "
            "       source_type, source_unit_id, registration_id "
            "  FROM asset_device WHERE device_id=%s", (device_id,))
        assert rows, f"设备 {device_id} 不存在"
        return rows[0]

    def custody_history(self, device_id: int) -> list[dict[str, Any]]:
        return self.client.db_read(
            "SELECT custody_id, from_lab_id, to_lab_id, from_keeper_user_id, to_keeper_user_id, "
            "       change_reason, changed_by, source_type, source_id, source_code "
            "  FROM asset_device_custody WHERE device_id=%s ORDER BY custody_id", (device_id,))

    def active_occupancies(self, device_id: int) -> list[dict[str, Any]]:
        return self.client.db_read(
            "SELECT occupancy_id, source_type, source_id, occupancy_status, release_seq, physical "
            "  FROM asset_device_occupancy "
            " WHERE device_id=%s AND occupancy_status='ACTIVE' AND release_seq=0", (device_id,))

    def in_flight_count(self, device_id: int) -> int:
        return int(self.client.db_scalar(
            "SELECT COUNT(*) FROM asset_device_transfer WHERE device_id=%s AND del_flag='0' "
            "  AND transfer_status IN ('DRAFT','IN_REVIEW','APPROVED','HANDOVER_PENDING','RETURN_PENDING')",
            (device_id,)) or 0)

    # ---------------- 清理 ----------------
    def cleanup(self) -> dict[str, int]:
        counts: dict[str, int] = {}
        ids = self.transfer_ids
        if ids:
            holders = ",".join(["%s"] * len(ids))
            counts["approval_event"] = self.client.db_exec(
                f"DELETE FROM asset_approval_event WHERE instance_id IN "
                f"(SELECT instance_id FROM asset_approval_instance "
                f" WHERE business_type='TRANSFER' AND business_id IN ({holders}))", ids)
            counts["approval_task"] = self.client.db_exec(
                f"DELETE FROM asset_approval_task WHERE instance_id IN "
                f"(SELECT instance_id FROM asset_approval_instance "
                f" WHERE business_type='TRANSFER' AND business_id IN ({holders}))", ids)
            counts["approval_instance"] = self.client.db_exec(
                f"DELETE FROM asset_approval_instance WHERE business_type='TRANSFER' "
                f"AND business_id IN ({holders})", ids)
            counts["occupancy"] = self.client.db_exec(
                f"DELETE FROM asset_device_occupancy WHERE source_type='TRANSFER' "
                f"AND source_id IN ({holders})", ids)
            counts["transfer"] = self.client.db_exec(
                f"DELETE FROM asset_device_transfer WHERE transfer_id IN ({holders})", ids)
        if self.device_ids:
            holders = ",".join(["%s"] * len(self.device_ids))
            counts["custody_change"] = self.client.db_exec(
                f"DELETE FROM asset_custody_change WHERE device_id IN ({holders})", self.device_ids)
            counts["custody"] = self.client.db_exec(
                f"DELETE FROM asset_device_custody WHERE device_id IN ({holders})", self.device_ids)
            counts["restriction"] = self.client.db_exec(
                f"DELETE FROM asset_device_restriction WHERE device_id IN ({holders})", self.device_ids)
            counts["devices"] = self.client.db_exec(
                "DELETE FROM asset_device WHERE asset_code LIKE %s", (self.mark + "%",))
        counts["remaining_devices"] = int(self.client.db_scalar(
            "SELECT COUNT(*) FROM asset_device WHERE asset_code LIKE %s", (self.mark + "%",)) or 0)
        counts["remaining_transfers"] = int(self.client.db_scalar(
            "SELECT COUNT(*) FROM asset_device_transfer WHERE transfer_id IN ("
            + (",".join(["%s"] * len(self.transfer_ids)) if self.transfer_ids else "NULL")
            + ")", tuple(self.transfer_ids)) or 0) if self.transfer_ids else 0
        return counts


@pytest.fixture()
def fx(client: SutClient, run_key: str):
    fixture = TransferFixture(client, run_key)
    try:
        yield fixture
    finally:
        counts = fixture.cleanup()
        assert counts.get("remaining_devices", 0) == 0, f"P7 夹具清理不干净：{counts}"
        assert counts.get("remaining_transfers", 0) == 0, f"P7 调拨清理不干净：{counts}"


def _approval_nodes(detail: dict[str, Any]) -> list[dict[str, Any]]:
    approval = detail.get("approval") or {}
    nodes = approval.get("nodes")
    assert isinstance(nodes, list) and nodes, f"详情缺少审批节点进度：{_brief(detail)}"
    return nodes


def _node(nodes: list[dict[str, Any]], code: str) -> dict[str, Any]:
    for node in nodes:
        if str(node.get("code")) == code:
            return node
    raise AssertionError(f"审批节点缺少 {code}：{[n.get('code') for n in nodes]}")


def _current_node(detail: dict[str, Any]) -> str | None:
    approval = detail.get("approval") or {}
    code = approval.get("currentNodeCode")
    if code:
        return str(code)
    for node in approval.get("nodes") or []:
        if node.get("current"):
            return str(node.get("code"))
    return None


def _allowed(detail: dict[str, Any]) -> list[str]:
    actions = detail.get("allowedActions")
    assert isinstance(actions, list), f"详情缺少 allowedActions：{_brief(detail)}"
    return [str(a) for a in actions]


def _approval_rows(transfer_id: int) -> list[dict[str, Any]]:
    fixture_client = _LAST_CLIENT
    return fixture_client.db_read(
        "SELECT node_code, status, decided_by, decision_comment, scope_type, scope_id "
        "  FROM asset_approval_task t JOIN asset_approval_instance i ON i.instance_id=t.instance_id "
        " WHERE i.business_type='TRANSFER' AND i.business_id=%s ORDER BY t.node_index", (transfer_id,))


_LAST_CLIENT: SutClient | None = None


@pytest.fixture(autouse=True)
def _remember_client(client: SutClient):
    global _LAST_CLIENT
    _LAST_CLIENT = client
    yield


# --------------------------------------------------------------------------- 同室换人


def test_same_lab_keeper_change_requires_receiver(fx: TransferFixture) -> None:
    """A23/A14：同室换人仍是三段确认；交出后未接收不能借，接收后才生效。"""
    device = fx.device(1)
    keeper_id = fx.uid(TEACHER)

    status, body = fx.client.api_as(COLLEGE_CLERK, "POST", "/asset/custody-changes", {
        "deviceId": device["device_id"],
        "toKeeperUserId": keeper_id,
        "toLocation": "AI-P7-SAME-LAB",
        "reason": f"{fx.mark} 同室换人",
        "idempotencyKey": fx.key("custody"),
    })
    data = _data(status, body, "发起同室换人")
    change_id = int(data["changeId"])
    fx.custody_change_ids.append(change_id)
    assert data["status"] == "DRAFT"

    # 未提交时不能交出
    status, body = fx.client.api_as(LAB_MANAGER, "POST",
                                    f"/asset/custody-changes/{change_id}/handover",
                                    {"version": 0, "idempotencyKey": fx.key("early")})
    _denied(status, body, (STATE_CONFLICT,), "DRAFT 直接交出", http=CONFLICT)

    version = int(data.get("version") or 0)
    status, body = fx.client.api_as(COLLEGE_CLERK, "POST",
                                    f"/asset/custody-changes/{change_id}/submit",
                                    {"version": version, "idempotencyKey": fx.key("submit")})
    version = int(_data(status, body, "提交同室换人")["version"])

    # 非指定接收人不能接收
    status, body = fx.client.api_as(STUDENT, "POST", f"/asset/custody-changes/{change_id}/receive",
                                    {"decision": "RECEIVE", "version": version,
                                     "idempotencyKey": fx.key("wrong-receive")})
    _denied(status, body, ("ASSET_CUSTODY_WRONG_RECEIVER", FORBIDDEN), "学生代收同室交接")

    status, body = fx.client.api_as(LAB_MANAGER, "POST",
                                    f"/asset/custody-changes/{change_id}/handover",
                                    {"version": version, "idempotencyKey": fx.key("handover")})
    version = int(_data(status, body, "同室交接交出")["version"])

    # 交出后、接收前：设备处于在途，不能借
    row = fx.device_row(device["device_id"])
    assert row["custody_status"] == "PENDING", f"交出后应进入待接收：{row}"
    status, body = fx.client.api_as(STUDENT, "POST", "/asset/loans", {
        "deviceId": device["device_id"], "purpose": "在途借用应被拒",
        "borrowTime": _ts(_now()), "expectedReturnTime": _ts(_now() + timedelta(days=1)),
        "idempotencyKey": fx.key("inflight-loan"),
    })
    _denied(status, body, (CUSTODY_NOT_RECEIVED, OCCUPIED, STATE_CONFLICT), "在途设备借用", http=CONFLICT)

    status, body = fx.client.api_as(TEACHER, "POST", f"/asset/custody-changes/{change_id}/receive",
                                    {"decision": "RECEIVE", "comment": "本人收到", "version": version,
                                     "idempotencyKey": fx.key("receive")})
    _data(status, body, "本人接收同室交接")
    row = fx.device_row(device["device_id"])
    assert int(row["keeper_user_id"]) == keeper_id, f"接收后保管人应为本人：{row}"
    assert row["custody_status"] == "RECEIVED"
    assert int(row["lab_id"]) == LAB1, "同室换人不能改变实验室"


# --------------------------------------------------------------------------- 同院跨室


def test_same_college_routes_source_target_and_college(fx: TransferFixture) -> None:
    """A23：同院跨室 = 调出负责人 + 调入负责人 + 学院审批；审批通过不改归属。"""
    device = fx.device(1)
    transfer_id = fx.create(device["device_id"], LAB2, LAB2_MANAGER)
    data = fx.submit(transfer_id)
    assert data["status"] == "IN_REVIEW"

    detail = fx.detail(transfer_id)
    nodes = _approval_nodes(detail)
    codes = [str(n.get("code")) for n in nodes]
    assert codes == ["FROM_LAB", "TO_LAB", "COLLEGE"], f"同院节点应为三段：{codes}"
    # 申请人就是调出实验室负责人 → 该节点以 SKIPPED 记录，不制造「自己批自己」
    assert str(_node(nodes, "FROM_LAB").get("status")) == "SKIPPED"
    assert _current_node(detail) == "TO_LAB"

    # 申请人不能审批当前节点
    status, body = fx.decide(transfer_id, LAB_MANAGER)
    _denied(status, body, (FORBIDDEN, "ASSET_SELF_APPROVAL", "ASSET_TRANSFER_ACTOR"),
            "申请人审批本人调拨")

    # 校级审批人不是本节点候选
    status, body = fx.decide(transfer_id, SCHOOL_APPROVER)
    _denied(status, body, (FORBIDDEN, "ASSET_TRANSFER_ACTOR"), "校级审批人越节点审批")

    # 调入负责人同意
    status, body = fx.decide(transfer_id, LAB2_MANAGER)
    _data(status, body, "调入负责人审批")
    detail = fx.detail(transfer_id)
    assert _current_node(detail) == "COLLEGE"

    # 管理员不能代替学院审批
    status, body = fx.decide(transfer_id, ADMIN)
    _denied(status, body, (FORBIDDEN, "ASSET_SELF_APPROVAL", "ASSET_TRANSFER_ACTOR"), "管理员代批学院节点")

    status, body = fx.decide(transfer_id, APPROVER_C1)
    data = _data(status, body, "学院审批")
    assert data["status"] == "APPROVED", f"末节点通过后应 APPROVED：{data}"

    # 审批通过，归属仍未变
    row = fx.device_row(device["device_id"])
    assert int(row["lab_id"]) == LAB1, f"审批通过不得移动设备：{row}"
    assert len(fx.custody_history(device["device_id"])) == 0, "审批通过不得写保管历史"
    assert fx.in_flight_count(device["device_id"]) == 1


def test_cross_college_requires_both_colleges_and_school(fx: TransferFixture) -> None:
    """A23：跨院 = 双方学院 + 学校；错学院审批人被拒。"""
    device = fx.device(1)
    transfer_id = fx.create(device["device_id"], LAB6, LAB6_MANAGER)
    fx.submit(transfer_id)
    detail = fx.detail(transfer_id)
    codes = [str(n.get("code")) for n in _approval_nodes(detail)]
    assert codes == ["FROM_LAB", "FROM_COLLEGE", "TO_LAB", "TO_COLLEGE", "SCHOOL"], codes
    assert _current_node(detail) == "FROM_COLLEGE"

    status, body = fx.decide(transfer_id, APPROVER_C2)
    _denied(status, body, (FORBIDDEN, "ASSET_TRANSFER_ACTOR"), "外院审批人审批调出学院节点")

    _data(*fx.decide(transfer_id, APPROVER_C1), "调出学院审批")
    assert _current_node(fx.detail(transfer_id)) == "TO_LAB"
    _data(*fx.decide(transfer_id, LAB6_MANAGER), "调入负责人审批")
    assert _current_node(fx.detail(transfer_id)) == "TO_COLLEGE"
    _data(*fx.decide(transfer_id, APPROVER_C2), "调入学院审批")

    detail = fx.detail(transfer_id)
    assert detail["transfer"]["status"] == "IN_REVIEW", "缺校级批准不得进入 APPROVED"
    assert _current_node(detail) == "SCHOOL"

    data = _data(*fx.decide(transfer_id, SCHOOL_APPROVER), "校级审批")
    assert data["status"] == "APPROVED"

    row = fx.device_row(device["device_id"])
    assert int(row["lab_id"]) == LAB1, "校级批准也不得直接改归属"


# --------------------------------------------------------------------------- 指定人交出/接收


def test_handover_and_receive_only_by_designated_persons(fx: TransferFixture) -> None:
    """A23/A24：只有快照里的交出人/接收人能确认；管理员与旁人一律 403。"""
    device = fx.device(1)
    fx.make_keeper(device, TEACHER)          # from_keeper = teacher01
    transfer_id = fx.create(device["device_id"], LAB2, LAB2_MANAGER)
    fx.submit(transfer_id)
    _data(*fx.decide(transfer_id, LAB2_MANAGER), "调入负责人审批")
    _data(*fx.decide(transfer_id, APPROVER_C1), "学院审批")

    detail = fx.detail(transfer_id)
    assert detail["transfer"]["status"] == "APPROVED"
    assert "TRANSFER_HANDOVER" in _allowed_by(detail, TEACHER)

    for alias, label in ((LAB_MANAGER, "实验室负责人代交出"), (ADMIN, "管理员代交出")):
        status, body = fx.handover(transfer_id, alias)
        _denied(status, body, (FORBIDDEN, TRANSFER_ACTOR), label)

    status, body = fx.handover(transfer_id, TEACHER)
    data = _data(status, body, "指定保管人交出")
    assert data["status"] == "HANDOVER_PENDING"
    assert fx.in_flight_count(device["device_id"]) == 1
    assert fx.active_occupancies(device["device_id"]), "交出后必须有在途占用"

    for alias, label in ((LAB_MANAGER, "实验室负责人代接收"), (ADMIN, "管理员代接收"),
                         (STUDENT, "学生代接收")):
        status, body = fx.receive(transfer_id, alias)
        _denied(status, body, (FORBIDDEN, TRANSFER_ACTOR), label)

    data = _data(*fx.receive(transfer_id, LAB2_MANAGER), "指定保管人接收")
    assert data["status"] == "COMPLETED"
    row = fx.device_row(device["device_id"])
    assert int(row["keeper_user_id"]) == fx.uid(LAB2_MANAGER)
    assert int(row["lab_id"]) == LAB2


def _allowed_by(detail: dict[str, Any], alias: str) -> list[str]:
    """详情里的 allowedActions 是「当前登录人」视角；用该账号重新取一次。"""
    assert _LAST_CLIENT is not None
    status, body = _LAST_CLIENT.api_as(alias, "GET",
                                       f"/asset/transfers/{detail['transfer']['transferId']}")
    data = _data(status, body, f"{alias} 读取调拨详情")
    return _allowed(data)


# --------------------------------------------------------------------------- 审批不动归属 / 交接生效


def test_approval_does_not_move_asset_before_receipt(fx: TransferFixture) -> None:
    """A23：三个时点清楚；COMPLETED 事务内改实验室/部门/保管人/位置并追加历史，来源链保留。"""
    device = fx.device(1)
    before = fx.device_row(device["device_id"])
    history_before = len(fx.custody_history(device["device_id"]))

    transfer_id = fx.create(device["device_id"], LAB2, LAB2_MANAGER)
    fx.submit(transfer_id)
    _data(*fx.decide(transfer_id, LAB2_MANAGER), "调入负责人审批")
    _data(*fx.decide(transfer_id, APPROVER_C1), "学院审批")

    after_approval = fx.device_row(device["device_id"])
    assert after_approval["lab_id"] == before["lab_id"]
    assert after_approval["keeper_user_id"] == before["keeper_user_id"]
    assert after_approval["location"] == before["location"]
    assert len(fx.custody_history(device["device_id"])) == history_before

    _data(*fx.handover(transfer_id, LAB_MANAGER), "交出实物")
    after_handover = fx.device_row(device["device_id"])
    assert after_handover["lab_id"] == before["lab_id"], "交出但未接收不得改归属"
    assert len(fx.custody_history(device["device_id"])) == history_before

    _data(*fx.receive(transfer_id, LAB2_MANAGER), "接收实物")

    after = fx.device_row(device["device_id"])
    assert int(after["lab_id"]) == LAB2, f"接收后实验室应改为调入室：{after}"
    assert int(after["department_id"]) == 101, f"使用部门应改为调入学院 dept：{after}"
    assert int(after["keeper_user_id"]) == fx.uid(LAB2_MANAGER)
    assert after["location"] == "AI-P7-TARGET"
    assert after["custody_status"] == "RECEIVED"
    # 采购/验收/建账来源链不能被调拨覆盖
    assert after["source_type"] == before["source_type"]
    assert after["source_unit_id"] == before["source_unit_id"]
    assert after["registration_id"] == before["registration_id"]

    history = fx.custody_history(device["device_id"])
    assert len(history) == history_before + 1, f"交接完成应恰好多一条保管历史：{history}"
    latest = history[-1]
    assert latest["source_type"] == "TRANSFER", f"历史必须带来源单据类型：{latest}"
    assert int(latest["source_id"]) == transfer_id
    assert int(latest["from_lab_id"]) == LAB1 and int(latest["to_lab_id"]) == LAB2
    assert fx.active_occupancies(device["device_id"]) == [], "接收后必须释放在途占用"


# --------------------------------------------------------------------------- 阻断与在途


def test_stale_origin_active_loan_and_inflight_block_transfer(fx: TransferFixture) -> None:
    """A23/A35：未还借用、原归属漂移、重复在途都不能产生第二次调拨。"""
    device = fx.device(1)
    transfer_id = fx.create(device["device_id"], LAB2, LAB2_MANAGER, applicant=COLLEGE_CLERK)
    first = fx.submit(transfer_id, COLLEGE_CLERK)
    assert first["status"] == "IN_REVIEW"

    # 同一设备再开一条：在途唯一
    status, body = fx.client.api_as(COLLEGE_CLERK, "POST", "/asset/transfers", {
        "deviceId": device["device_id"], "toLabId": LAB6,
        "toKeeperUserId": fx.uid(LAB6_MANAGER), "toLocation": "AI-P7-DUP",
        "reason": f"{fx.mark} 重复在途", "idempotencyKey": fx.key("dup"),
    })
    _denied(status, body, (TRANSFER_INFLIGHT, STATE_CONFLICT), "同设备第二条在途调拨", http=CONFLICT)

    # 原归属漂移：申请后直接把设备位置改掉（模拟旁路），完成时必须拒绝
    fx.client.db_exec("UPDATE asset_device SET location=%s WHERE device_id=%s",
                      ("AI-P7-DRIFT", device["device_id"]))
    status, body = fx.handover(transfer_id, LAB_MANAGER)
    _denied(status, body, (TRANSFER_SNAPSHOT, TRANSFER_STATE, STATE_CONFLICT), "快照漂移后交出", http=CONFLICT)
    fx.client.db_exec("UPDATE asset_device SET location=%s WHERE device_id=%s",
                      (device["location"], device["device_id"]))

    # 未还借用：真实存在有效借用的设备不能被批准调拨
    loan_device = fx.client.db_read(
        "SELECT d.device_id FROM asset_device d "
        " JOIN asset_device_occupancy o ON o.device_id=d.device_id "
        " WHERE o.source_type='LOAN' AND o.occupancy_status='ACTIVE' AND o.release_seq=0 "
        "   AND d.del_flag='0' AND d.lifecycle_status='REGISTERED' "
        " ORDER BY d.device_id LIMIT 1")
    assert loan_device, "库里没有借出中设备，无法验证未还借用阻断"
    busy_device = int(loan_device[0]["device_id"])
    status, body = fx.client.api_as(COLLEGE_CLERK, "POST", "/asset/transfers", {
        "deviceId": busy_device, "toLabId": LAB2,
        "toKeeperUserId": fx.uid(LAB2_MANAGER), "toLocation": "AI-P7-BUSY",
        "reason": f"{fx.mark} 未还借用阻断", "idempotencyKey": fx.key("busy"),
    })
    if status == 200 and body.get("code") == 200:
        busy_id = int(body["data"]["transferId"])
        fx.transfer_ids.append(busy_id)
        status, body = fx.client.api_as(COLLEGE_CLERK, "POST",
                                        f"/asset/transfers/{busy_id}/submit",
                                        {"version": int(body["data"].get("version") or 0),
                                         "idempotencyKey": fx.key("busy-submit")})
    _denied(status, body, (OCCUPIED, RESTRICTED, STATE_CONFLICT), "借出中设备提交调拨", http=CONFLICT)


def test_in_transit_device_cannot_be_used(fx: TransferFixture) -> None:
    """A23/A05：交出后在途设备不能预约/借出/现场使用。"""
    device = fx.device(1)
    transfer_id = fx.create(device["device_id"], LAB2, LAB2_MANAGER)
    fx.submit(transfer_id)
    _data(*fx.decide(transfer_id, LAB2_MANAGER), "调入负责人审批")
    _data(*fx.decide(transfer_id, APPROVER_C1), "学院审批")
    _data(*fx.handover(transfer_id, LAB_MANAGER), "交出实物")

    status, body = fx.client.api_as(STUDENT, "POST", "/asset/reservations", {
        "deviceId": device["device_id"],
        "startTime": _ts(_now() + timedelta(hours=1)),
        "endTime": _ts(_now() + timedelta(hours=2)),
        "purpose": "在途设备预约应被拒", "idempotencyKey": fx.key("inflight-reserve"),
    })
    _denied(status, body, (OCCUPIED, STATE_CONFLICT, CUSTODY_NOT_RECEIVED), "在途设备预约", http=CONFLICT)

    status, body = fx.client.api_as(STUDENT, "POST", "/asset/usages", {
        "deviceId": device["device_id"], "purpose": "在途设备使用应被拒",
        "idempotencyKey": fx.key("inflight-usage"),
    })
    _denied(status, body, (OCCUPIED, STATE_CONFLICT, CUSTODY_NOT_RECEIVED), "在途设备现场使用", http=CONFLICT)

    status, body = fx.client.api_as(STUDENT, "GET", f"/asset/availability/{device['device_id']}")
    data = _data(status, body, "在途设备可用性")
    assert data.get("available") is False, f"在途设备不能显示可用：{data}"


# --------------------------------------------------------------------------- 拒收退回


def test_receive_rejection_and_return_keep_device_blocked_until_confirmed(fx: TransferFixture) -> None:
    """A23/A33：拒收 → RETURN_PENDING（仍不可用）→ 调出方确认收回 → RETURNED 才恢复。"""
    device = fx.device(1)
    transfer_id = fx.create(device["device_id"], LAB2, LAB2_MANAGER)
    fx.submit(transfer_id)
    _data(*fx.decide(transfer_id, LAB2_MANAGER), "调入负责人审批")
    _data(*fx.decide(transfer_id, APPROVER_C1), "学院审批")
    _data(*fx.handover(transfer_id, LAB_MANAGER), "交出实物")

    status, body = fx.client.api_as(LAB2_MANAGER, "POST",
                                    f"/asset/transfers/{transfer_id}/reject-receive", {
                                        "reason": "外观破损，拒收退回",
                                        "version": fx.version(transfer_id),
                                        "idempotencyKey": fx.key("reject"),
                                    })
    data = _data(status, body, "接收方拒收")
    assert data["status"] == "RETURN_PENDING", f"拒收后应进入退回中：{data}"

    # 退回中仍不可用
    status, body = fx.client.api_as(STUDENT, "GET", f"/asset/availability/{device['device_id']}")
    assert _data(status, body, "退回中可用性").get("available") is False, "设备在途时不能恢复可用"
    assert fx.active_occupancies(device["device_id"]), "退回中必须保留在途占用"

    # 旁人不能确认收回；无保管人时「交出方指定人」就是调出实验室负责人（本人之后确认）
    status, body = fx.client.api_as(TEACHER, "POST",
                                    f"/asset/transfers/{transfer_id}/confirm-return",
                                    {"note": "旁人不当确认", "version": fx.version(transfer_id),
                                     "idempotencyKey": fx.key("bad-return2")})
    _denied(status, body, (FORBIDDEN, TRANSFER_ACTOR), "无关教师确认收回")

    # 指定交出方确认收回（夹具设备无保管人 → 调出实验室负责人是交出的指定人）
    status, body = fx.client.api_as(LAB_MANAGER, "POST",
                                    f"/asset/transfers/{transfer_id}/confirm-return", {
                                        "note": "设备已收回原实验室",
                                        "version": fx.version(transfer_id),
                                        "idempotencyKey": fx.key("return"),
                                    })
    data = _data(status, body, "调出方确认收回")
    assert data["status"] == "RETURNED"

    row = fx.device_row(device["device_id"])
    assert int(row["lab_id"]) == LAB1 and row["keeper_user_id"] == device["keeper_user_id"]
    assert fx.active_occupancies(device["device_id"]) == [], "收回后释放在途占用"
    status, body = fx.client.api_as(STUDENT, "GET", f"/asset/availability/{device['device_id']}")
    assert _data(status, body, "收回后可用性").get("available") is True


# --------------------------------------------------------------------------- 范围与历史


def test_scope_shrinks_and_history_stays_visible_to_participants(fx: TransferFixture) -> None:
    """A24：调拨完成后旧实验室失去设备管理权，但参与过的人仍能读本次历史。"""
    device = fx.device(1)
    transfer_id = fx.create(device["device_id"], LAB2, LAB2_MANAGER)
    fx.submit(transfer_id)
    _data(*fx.decide(transfer_id, LAB2_MANAGER), "调入负责人审批")
    _data(*fx.decide(transfer_id, APPROVER_C1), "学院审批")
    _data(*fx.handover(transfer_id, LAB_MANAGER), "交出")
    _data(*fx.receive(transfer_id, LAB2_MANAGER), "接收")

    # 旧负责人不能再编辑调入方设备
    status, body = fx.client.api_as(LAB_MANAGER, "PUT", "/asset/device", {
        "deviceId": device["device_id"], "deviceName": "旧负责人改名应被拒",
        "labId": LAB2, "departmentId": 101,
    })
    assert status != 200 or body.get("code") != 200, "旧负责人不得继续编辑已调出设备"
    row = fx.device_row(device["device_id"])
    assert int(row["lab_id"]) == LAB2

    # 参与方仍能看本次交接历史
    status, body = fx.client.api_as(LAB_MANAGER, "GET",
                                    f"/asset/transfers/device/{device['device_id']}/history")
    _ok(status, body, "调出方读取设备交接历史")
    history = body.get("data") if isinstance(body.get("data"), list) else _rows(body)
    assert history, "调出方不应因设备调走而丢失本次历史"
    assert any(int(item.get("transferId") or 0) == transfer_id for item in history), \
        f"历史里缺少本次调拨：{history}"

    # 无关学院的人既看不到设备也看不到历史
    status, body = fx.client.api_as(LAB6_MANAGER, "GET",
                                    f"/asset/transfers/device/{device['device_id']}/history")
    if status == 200 and body.get("code") == 200:
        unrelated = body.get("data") if isinstance(body.get("data"), list) else _rows(body)
        assert unrelated == [], f"无关学院不应读到他人交接历史：{unrelated}"
    else:
        _denied(status, body, (FORBIDDEN, NOT_FOUND), "无关学院读取交接历史", http=PUBLIC)

    status, body = fx.client.api_as(LAB6_MANAGER, "GET", f"/asset/device/{device['device_id']}")
    if status == 200 and body.get("code") == 200:
        pytest.fail(f"无关学院读到了调入方设备详情：{_brief(body)}")


# --------------------------------------------------------------------------- 并发幂等


def test_concurrent_receive_and_idempotent_replay(fx: TransferFixture) -> None:
    """A35：同一版本并发接收只产生一次交接；同键重放返回同一结果。"""
    device = fx.device(1)
    transfer_id = fx.create(device["device_id"], LAB2, LAB2_MANAGER)
    fx.submit(transfer_id)
    _data(*fx.decide(transfer_id, LAB2_MANAGER), "调入负责人审批")
    _data(*fx.decide(transfer_id, APPROVER_C1), "学院审批")
    _data(*fx.handover(transfer_id, LAB_MANAGER), "交出")
    history_before = len(fx.custody_history(device["device_id"]))

    version = fx.version(transfer_id)
    barrier = threading.Barrier(4)
    results: list[tuple[int, Any]] = []

    def do_receive() -> None:
        barrier.wait(timeout=20)
        status, body = fx.client.api_as(LAB2_MANAGER, "POST",
                                        f"/asset/transfers/{transfer_id}/receive", {
                                            "checklist": "并发接收", "version": version,
                                            "idempotencyKey": fx.key("parallel-receive"),
                                        })
        results.append((status, body))

    threads = [threading.Thread(target=do_receive) for _ in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=40)

    winners = [item for item in results if item[0] == 200 and item[1].get("code") == 200]
    assert len(results) == 4, f"四个线程都要有结果，实际 {len(results)}"
    assert len(winners) == 1, f"同一版本只允许一次接收，实际 {len(winners)}：{[w[0] for w in winners]}"
    for status, body in results:
        if (status, body) in winners:
            continue
        assert status in (409, 403), f"失败方应为冲突：{status} {_brief(body)}"
        assert _error_code(body) in (VERSION_CONFLICT, STATE_CONFLICT, TRANSFER_STATE), \
            f"失败方错误码应可区分：{_brief(body)}"

    history = fx.custody_history(device["device_id"])
    assert len(history) == history_before + 1, f"并发接收只能写一条历史：{history}"
    assert fx.in_flight_count(device["device_id"]) == 0

    # 同键同参重放：返回同一结果，不产生第二次副作用
    status, body = fx.client.api_as(LAB2_MANAGER, "POST",
                                    f"/asset/transfers/{transfer_id}/receive", {
                                        "checklist": "并发接收", "version": version - 1,
                                        "idempotencyKey": winners[0][1]["data"].get("idempotencyKey")
                                        or fx.key("replay"),
                                    })
    assert status in (200, 409), f"重放不应 500：{status} {_brief(body)}"
    assert len(fx.custody_history(device["device_id"])) == history_before + 1


# --------------------------------------------------------------------------- 旧入口


def test_legacy_transfer_and_device_edit_cannot_bypass(fx: TransferFixture) -> None:
    """A33：旧单级审批/完成接口与设备编辑都不能直接改归属。"""
    device = fx.device(1)
    transfer_id = fx.create(device["device_id"], LAB2, LAB2_MANAGER)

    for path, label in ((f"/asset/transfers/{transfer_id}/approve", "旧审批"),
                        (f"/asset/transfers/{transfer_id}/reject", "旧驳回"),
                        (f"/asset/transfers/{transfer_id}/complete", "旧完成")):
        status, body = fx.client.api_as(LAB_MANAGER, "POST", path,
                                        {"remark": "旧入口应被拒绝", "version": 0})
        _denied(status, body, (UPGRADE_REQUIRED, TRANSFER_STATE, STATE_CONFLICT), label, http=CONFLICT)
    row = fx.device_row(device["device_id"])
    assert int(row["lab_id"]) == LAB1

    # 设备编辑不能改实验室/部门/保管人
    status, body = fx.client.api_as(COLLEGE_CLERK, "PUT", "/asset/device", {
        "deviceId": device["device_id"], "deviceName": f"{device['asset_code']} 改名",
        "labId": LAB6, "departmentId": 102, "keeperUserId": fx.uid(LAB6_MANAGER),
    })
    if status == 200 and body.get("code") == 200:
        row = fx.device_row(device["device_id"])
        assert int(row["lab_id"]) == LAB1, f"设备编辑不得改实验室：{row}"
        assert int(row["department_id"]) == 103, f"设备编辑不得改使用部门：{row}"
        assert row["keeper_user_id"] == device["keeper_user_id"], f"设备编辑不得改保管人：{row}"
    else:
        _denied(status, body, (FORBIDDEN, STATE_CONFLICT), "设备编辑直改责任字段", http=CONFLICT)

    # 保管交接接口不能跨室
    status, body = fx.client.api_as(COLLEGE_CLERK, "POST", "/asset/custody-changes", {
        "deviceId": device["device_id"], "toLabId": LAB2,
        "toKeeperUserId": fx.uid(LAB2_MANAGER), "reason": "跨室应走调拨",
        "idempotencyKey": fx.key("cross-custody"),
    })
    _denied(status, body, (UPGRADE_REQUIRED, STATE_CONFLICT), "保管交接跨室", http=CONFLICT)


def test_location_fix_only_changes_text(fx: TransferFixture) -> None:
    """A23：位置纠错只改位置文本并留痕，不改变院室与责任人。"""
    device = fx.device(1)
    before = fx.device_row(device["device_id"])

    status, body = fx.client.api_as(COLLEGE_CLERK, "POST",
                                    "/asset/custody-changes/location-fix", {
                                        "deviceId": device["device_id"],
                                        "toLocation": "AI-P7-LOCATION-FIX",
                                        "reason": f"{fx.mark} 货架号写错，纠正位置文字",
                                    })
    _data(status, body, "位置纠错")

    after = fx.device_row(device["device_id"])
    assert after["location"] == "AI-P7-LOCATION-FIX"
    assert after["lab_id"] == before["lab_id"]
    assert after["department_id"] == before["department_id"]
    assert after["keeper_user_id"] == before["keeper_user_id"]

    history = fx.custody_history(device["device_id"])
    assert history, "位置纠错必须留痕"
    latest = history[-1]
    assert latest["source_type"] == "LOCATION_FIX"
    assert int(latest["from_lab_id"]) == int(before["lab_id"])
    assert int(latest["to_lab_id"]) == int(before["lab_id"])

    # 学生不能做位置纠错
    status, body = fx.client.api_as(STUDENT, "POST", "/asset/custody-changes/location-fix", {
        "deviceId": device["device_id"], "toLocation": "AI-P7-HACK",
        "reason": "学生改位置应被拒",
    })
    _denied(status, body, (FORBIDDEN,), "学生位置纠错", http=(403, 404))
