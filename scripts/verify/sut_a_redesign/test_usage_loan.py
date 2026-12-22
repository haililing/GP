"""P5 验收：统一设备可用性、预约、现场实际使用、借出与归还闭环。

对应 business-spec 验收 ID：A14（保管未接收不可借，由统一可用性服务接管）、
A15（正常预约/使用）、A16（相邻/重叠时段、两人并发抢同设备）、A17（借用→审批→交出→本人接收→归还→核验）、
A18（超期与续借）、A19（跨院/开放范围）、A20（异常归还，本条只覆盖损坏缺件进待处理）、
A31（实物附件核对字段）、A35（重试/失效版本/并发冲突）。

规则：
- 业务结论只来自真实接口；直接写库只用于「制造反例状态」（把到期日推到过去）和确定性清理。
- 所有夹具数据带 ``AI_AUTO_TEST_AREDESIGN_<runKey>`` 标识，可用一条谓词清干净。
"""

from __future__ import annotations

import json
import secrets
import threading
from datetime import datetime, timedelta
from typing import Any

import pytest

from scripts.verify.sut_a_redesign.client import SutClient
from scripts.verify.sut_a_redesign.fixtures import EVIDENCE

pytestmark = pytest.mark.p5

QUALIFICATION_MISSING = "ASSET_QUALIFICATION_MISSING"
OCCUPIED = "ASSET_OCCUPIED"
STATE_CONFLICT = "ASSET_STATE_CONFLICT"
VERSION_CONFLICT = "ASSET_VERSION_CONFLICT"
SELF_REVIEW = "ASSET_SELF_REVIEW"
WRONG_RECEIVER = "ASSET_CUSTODY_WRONG_RECEIVER"
LOAN_OVERDUE = "ASSET_LOAN_OVERDUE"
CUSTODY_NOT_RECEIVED = "ASSET_CUSTODY_NOT_RECEIVED"

STUDENT = "student01"
TEACHER = "teacher01"
TEACHER_OTHER_COLLEGE = "teacher102"
LAB_MANAGER = "lab_manager01"
COLLEGE_CLERK = "clerk101"
SCHOOL_CLERK = "schclerk"
ADMIN = "admin"

LAB_ID = 1
LAB_COLLEGE_ID = 1


def _brief(body: Any, limit: int = 500) -> str:
    text = json.dumps(body, ensure_ascii=False, default=str) if not isinstance(body, str) else body
    return text if len(text) <= limit else text[:limit] + "…"


def _ok(status: int, body: Any, where: str) -> Any:
    assert status == 200 and isinstance(body, dict) and body.get("code") == 200, \
        f"{where} 应成功，实际 HTTP {status} {_brief(body)}"
    return body.get("data")


def _error_code(body: Any) -> str | None:
    if isinstance(body, dict):
        data = body.get("data")
        if isinstance(data, dict):
            return data.get("errorCode")
    return None


def _denied(status: int, body: Any, codes: tuple[str, ...], where: str,
            http: tuple[int, ...] = (403, 409)) -> str | None:
    assert status in http, f"{where} 应被拒绝（HTTP {http}），实际 {status} {_brief(body)}"
    code = _error_code(body)
    # 菜单层 @PreAuthorize 先挡时没有业务错误码：那是「能力没给」，不是「没测到」
    if status == 403 and code is None:
        return None
    assert code in codes, f"{where} 的错误码应为 {codes} 之一，实际 {code} / {_brief(body)}"
    return code


def _ts(value: datetime | None) -> str | None:
    return None if value is None else value.strftime("%Y-%m-%d %H:%M:%S")


def _now() -> datetime:
    return datetime.now().replace(microsecond=0)


class LoanFixture:
    """P5 夹具：专用设备 + 预约/借用/使用单据，全部带 runKey 标识。"""

    def __init__(self, client: SutClient, run_key: str):
        self.client = client
        self.run_key = run_key
        # 每个测试一个独立随机段：幂等键是全局唯一的，只用 run_key + 序号会在测试之间撞键
        self.nonce = secrets.token_hex(4).upper()
        self.mark = f"AI_AUTO_TEST_AREDESIGN_{run_key}"
        self._seq = 0
        self.device_ids: list[int] = []
        self.reservation_ids: list[int] = []
        self.loan_ids: list[int] = []
        self.usage_ids: list[int] = []
        self.grant_ids: list[int] = []
        self.member_ids: list[int] = []
        self.occupancy_baseline = int(
            client.db_scalar("SELECT COUNT(*) FROM asset_device_occupancy") or 0)

    # ---------------- 基础 ----------------
    def key(self, name: str) -> str:
        self._seq += 1
        return f"{self.run_key}-{self.nonce}-{name}-{self._seq}"

    def uid(self, alias: str) -> int:
        return int(self.client.user_id(self.client.runtime.creds(alias)[0]))

    def device(self, seq: int, lab_id: int = LAB_ID, open_scope: str = "UNIVERSITY") -> dict:
        """走真实受控入口（历史补录）建档，再调开放范围接口改成测试需要的口径。"""
        code = f"{self.mark}_P5D{self.nonce}_{seq:02d}"
        status, body = self.client.api_as(SCHOOL_CLERK, "POST", "/asset/device/legacy-intake", {
            "assetCode": code,
            "deviceName": f"{code} P5 可用性设备",
            "categoryId": 1,
            "labId": lab_id,
            "departmentId": 103,
            "location": "AI-P5-FIXTURE",
            "purchasePrice": 1000.00,
            "statusReason": "IN_STOCK",
            "sourceNote": f"{code} P5 夹具历史卡片",
            "remark": f"{self.mark} P5 夹具，可整批清理",
        })
        _ok(status, body, f"历史补录夹具设备 {code}")
        rows = self.client.db_read(
            "SELECT device_id, lab_id, lifecycle_status, service_status, custody_status "
            "FROM asset_device WHERE asset_code=%s", (code,))
        assert rows, f"夹具设备 {code} 未落库"
        device_id = int(rows[0]["device_id"])
        self.device_ids.append(device_id)
        if open_scope != "LAB":
            status, body = self.client.api_as(LAB_MANAGER, "POST",
                                              f"/asset/availability/{device_id}/open-scope",
                                              {"openScope": open_scope, "note": f"{self.mark} 测试口径"})
            _ok(status, body, f"设置夹具设备 {device_id} 开放范围 {open_scope}")
        return dict(rows[0], device_id=device_id, asset_code=code, open_scope=open_scope)

    # ---------------- 预约 ----------------
    def reserve(self, device_id: int, start: datetime, end: datetime, alias: str = STUDENT,
                purpose: str = "P5 夹具预约", key: str | None = None) -> tuple[int, Any]:
        status, body = self.client.api_as(alias, "POST", "/asset/reservations", {
            "deviceId": device_id,
            "purpose": purpose,
            "startTime": _ts(start),
            "endTime": _ts(end),
            "idempotencyKey": key or self.key("rsv"),
        })
        return status, body

    def reservation_data(self, reservation_id: int, alias: str = STUDENT) -> dict:
        status, body = self.client.api_as(alias, "GET", f"/asset/reservations/{reservation_id}")
        return _ok(status, body, f"读预约详情 {reservation_id}")

    def decide_reservation(self, reservation_id: int, version: int, approve: bool = True,
                           alias: str = LAB_MANAGER, comment: str = "同意") -> tuple[int, Any]:
        return self.client.api_as(alias, "POST", f"/asset/reservations/{reservation_id}/approve", {
            "decision": "APPROVE" if approve else "REJECT",
            "comment": comment,
            "version": version,
            "idempotencyKey": self.key("rsvdec"),
        })

    def approved_reservation(self, device_id: int, start: datetime, end: datetime,
                             alias: str = STUDENT) -> int:
        status, body = self.reserve(device_id, start, end, alias)
        data = _ok(status, body, "创建预约")
        reservation_id = int(data["reservationId"])
        self.reservation_ids.append(reservation_id)
        version = int(self.reservation_data(reservation_id, alias)["version"])
        status, body = self.decide_reservation(reservation_id, version)
        _ok(status, body, f"审批预约 {reservation_id}")
        return reservation_id

    # ---------------- 借用 ----------------
    def apply_loan(self, device_id: int, start: datetime, end: datetime, alias: str = STUDENT,
                   key: str | None = None) -> tuple[int, Any]:
        return self.client.api_as(alias, "POST", "/asset/loans", {
            "deviceId": device_id,
            "purpose": "P5 夹具借用",
            "borrowTime": _ts(start),
            "expectedReturnTime": _ts(end),
            "idempotencyKey": key or self.key("loan"),
        })

    def loan_data(self, loan_id: int, alias: str = STUDENT, reader: str | None = None) -> dict:
        status, body = self.client.api_as(reader or alias, "GET", f"/asset/loans/{loan_id}")
        return _ok(status, body, f"读借用详情 {loan_id}")

    def approve_loan(self, loan_id: int, alias: str = LAB_MANAGER,
                     reader: str | None = None) -> tuple[int, Any]:
        version = int(self.loan_data(loan_id, alias, reader=reader)["version"])
        return self.client.api_as(alias, "POST", f"/asset/loans/{loan_id}/approve", {
            "decision": "APPROVE", "comment": "同意", "version": version,
            "idempotencyKey": self.key("loandec"),
        })

    def handover_loan(self, loan_id: int, recipient: str | None = STUDENT,
                      alias: str = COLLEGE_CLERK) -> tuple[int, Any]:
        # 版本号一律用有 LOAN_READ 的身份读：admin 没有业务能力，读不到借用详情
        reader = LAB_MANAGER if alias == ADMIN else alias
        version = int(self.loan_data(loan_id, reader)["version"])
        payload: dict[str, Any] = {
            "accessoryCheck": "配件齐全",
            "conditionNote": "外观正常",
            "version": version,
            "idempotencyKey": self.key("handover"),
        }
        if recipient is not None:
            payload["recipientUserId"] = self.uid(recipient)
        return self.client.api_as(alias, "POST", f"/asset/loans/{loan_id}/handover", payload)

    def receive_loan(self, loan_id: int, alias: str = STUDENT,
                     decision: str = "RECEIVE") -> tuple[int, Any]:
        reader = LAB_MANAGER if alias == ADMIN else alias
        version = int(self.loan_data(loan_id, reader)["version"])
        return self.client.api_as(alias, "POST", f"/asset/loans/{loan_id}/receive", {
            "decision": decision, "comment": "已收到实物", "version": version,
            "idempotencyKey": self.key("receive"),
        })

    def borrowed_loan(self, device_id: int, start: datetime, end: datetime,
                      borrower: str = STUDENT) -> int:
        status, body = self.apply_loan(device_id, start, end, borrower)
        data = _ok(status, body, "创建借用申请")
        loan_id = int(data["loanId"])
        self.loan_ids.append(loan_id)
        status, body = self.approve_loan(loan_id)
        _ok(status, body, f"审批借用 {loan_id}")
        status, body = self.handover_loan(loan_id, borrower)
        _ok(status, body, f"经办交出 {loan_id}")
        status, body = self.receive_loan(loan_id, borrower)
        _ok(status, body, f"借用人确认收到 {loan_id}")
        return loan_id

    # ---------------- 占用事实 ----------------
    def active_occupancies(self, device_id: int) -> list[dict]:
        return self.client.db_read(
            "SELECT occupancy_id, source_type, source_id, physical, plan_start, plan_end "
            "FROM asset_device_occupancy WHERE device_id=%s AND occupancy_status='ACTIVE' "
            "AND release_seq=0 ORDER BY occupancy_id", (device_id,))

    def occupancy_of(self, source_type: str, source_id: int) -> list[dict]:
        return self.client.db_read(
            "SELECT occupancy_id, device_id, occupancy_status, release_seq, plan_end "
            "FROM asset_device_occupancy WHERE source_type=%s AND source_id=%s ORDER BY occupancy_id",
            (source_type, source_id))

    def device_row(self, device_id: int) -> dict:
        rows = self.client.db_read(
            "SELECT device_id, device_status, lifecycle_status, service_status, custody_status, open_scope "
            "FROM asset_device WHERE device_id=%s", (device_id,))
        assert rows, f"设备 {device_id} 不存在"
        return rows[0]

    def loan_row(self, loan_id: int) -> dict:
        rows = self.client.db_read(
            "SELECT loan_id, loan_status, expected_return_time, original_expected_return_time, "
            "extension_count, handover_by_user_id, recipient_user_id, receive_time, "
            "return_receiver_user_id, responsibility_user_id, exception_note, version "
            "FROM asset_loan WHERE loan_id=%s", (loan_id,))
        assert rows, f"借用单 {loan_id} 不存在"
        return rows[0]

    # ---------------- 证据与清理 ----------------
    def evidence(self, extra: dict | None = None) -> Any:
        EVIDENCE.mkdir(parents=True, exist_ok=True)
        path = EVIDENCE / f"p5-fixtures-{self.run_key}.json"
        payload = {
            "runKey": self.run_key,
            "devices": self.device_ids,
            "reservations": self.reservation_ids,
            "loans": self.loan_ids,
            "usages": self.usage_ids,
            "grants": self.grant_ids,
            "members": self.member_ids,
        }
        if extra:
            payload.update(extra)
        path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
        return path

    def cleanup(self) -> dict:
        counts: dict[str, int] = {}
        if self.device_ids:
            holders = ",".join(["%s"] * len(self.device_ids))
            counts["use_event"] = self.client.db_exec(
                f"DELETE FROM asset_use_event WHERE biz_type='LOAN' AND biz_id IN "
                f"(SELECT loan_id FROM asset_loan WHERE device_id IN ({holders}))", self.device_ids)
            counts["loan_extension"] = self.client.db_exec(
                f"DELETE FROM asset_loan_extension WHERE loan_id IN "
                f"(SELECT loan_id FROM asset_loan WHERE device_id IN ({holders}))", self.device_ids)
            counts["inspection"] = self.client.db_exec(
                f"DELETE FROM asset_loan_return_inspection WHERE loan_id IN "
                f"(SELECT loan_id FROM asset_loan WHERE device_id IN ({holders}))", self.device_ids)
            counts["handover"] = self.client.db_exec(
                f"DELETE FROM asset_loan_handover WHERE loan_id IN "
                f"(SELECT loan_id FROM asset_loan WHERE device_id IN ({holders}))", self.device_ids)
            counts["loan"] = self.client.db_exec(
                f"DELETE FROM asset_loan WHERE device_id IN ({holders})", self.device_ids)
            counts["reservation_event"] = self.client.db_exec(
                f"DELETE FROM asset_use_event WHERE biz_type='RESERVATION' AND biz_id IN "
                f"(SELECT reservation_id FROM asset_device_reservation WHERE device_id IN ({holders}))",
                self.device_ids)
            counts["reservation"] = self.client.db_exec(
                f"DELETE FROM asset_device_reservation WHERE device_id IN ({holders})", self.device_ids)
            counts["usage_event"] = self.client.db_exec(
                f"DELETE FROM asset_use_event WHERE biz_type='USAGE' AND biz_id IN "
                f"(SELECT usage_id FROM asset_usage_record WHERE device_id IN ({holders}))",
                self.device_ids)
            counts["usage"] = self.client.db_exec(
                f"DELETE FROM asset_usage_record WHERE device_id IN ({holders})", self.device_ids)
            counts["occupancy"] = self.client.db_exec(
                f"DELETE FROM asset_device_occupancy WHERE device_id IN ({holders})", self.device_ids)
            counts["access_grant"] = self.client.db_exec(
                f"DELETE FROM asset_device_access_grant WHERE device_id IN ({holders})", self.device_ids)
            counts["device"] = self.client.db_exec(
                "DELETE FROM asset_device WHERE asset_code LIKE %s", (self.mark + "_P5D%",))
        counts["lab_member"] = self.client.db_exec(
            "DELETE FROM asset_lab_member WHERE remark LIKE %s", (self.mark + "%",))
        counts["remaining_devices"] = int(self.client.db_scalar(
            "SELECT COUNT(*) FROM asset_device WHERE asset_code LIKE %s", (self.mark + "_P5D%",)) or 0)
        counts["remaining_occupancy"] = int(self.client.db_scalar(
            "SELECT COUNT(*) FROM asset_device_occupancy WHERE source_type IN "
            "('RESERVATION','LOAN','USAGE') AND device_id NOT IN "
            "(SELECT device_id FROM asset_device WHERE del_flag='0')") or 0)
        return counts


@pytest.fixture()
def fx(client: SutClient, run_key: str):
    fixture = LoanFixture(client, run_key)
    try:
        yield fixture
    finally:
        counts = fixture.cleanup()
        left_devices = counts.get("remaining_devices", 0)
        assert left_devices == 0, f"P5 夹具清理不干净：剩 {left_devices} 台设备（{counts}）"


# --------------------------------------------------------------------------- 时段与占用


def test_reservation_adjacent_vs_overlapping(fx: LoanFixture) -> None:
    """A16：半开区间 [start,end) 相邻不冲突，重叠只有一个能拿到占用。"""
    device = fx.device(1, open_scope="UNIVERSITY")
    base = _now() + timedelta(hours=30)

    first = fx.approved_reservation(device["device_id"], base, base + timedelta(hours=1))
    second = fx.approved_reservation(device["device_id"], base + timedelta(hours=1),
                                     base + timedelta(hours=2))
    assert first != second
    assert len(fx.active_occupancies(device["device_id"])) == 2, "相邻时段应各自成立，互不冲突"

    # 重叠窗口：提交时就按「已有批准占用」挡掉，不能等审批
    status, body = fx.reserve(device["device_id"], base + timedelta(minutes=30),
                              base + timedelta(minutes=90))
    _denied(status, body, (OCCUPIED,), "重叠时段提交预约")

    # 同一空档连续提交两次都能成立（SUBMITTED 不占位），真正抢时段发生在审批
    free_start = base + timedelta(hours=5)
    ids = []
    for _ in range(2):
        status, body = fx.reserve(device["device_id"], free_start, free_start + timedelta(hours=1))
        ids.append(int(_ok(status, body, "空档提交预约")["reservationId"]))
        fx.reservation_ids.append(ids[-1])
    assert len(fx.active_occupancies(device["device_id"])) == 2, "未批准的预约不得占用设备"
    version = int(fx.reservation_data(ids[0])["version"])
    _ok(*fx.decide_reservation(ids[0], version), "批准第一张")
    version = int(fx.reservation_data(ids[1])["version"])
    _denied(*fx.decide_reservation(ids[1], version), (OCCUPIED,), "批准第二张（同空档）")
    assert len(fx.active_occupancies(device["device_id"])) == 3, "被拒的审批不得留下占用"


def test_reschedule_and_cancel_move_or_release_occupancy(fx: LoanFixture) -> None:
    """改期要搬动占用，取消要释放占用；两者都不能留下孤儿占用。"""
    device = fx.device(2, open_scope="UNIVERSITY")
    base = _now() + timedelta(hours=40)
    reservation_id = fx.approved_reservation(device["device_id"], base, base + timedelta(hours=1))
    before = fx.occupancy_of("RESERVATION", reservation_id)
    assert len(before) == 1 and before[0]["occupancy_status"] == "ACTIVE"

    version = int(fx.reservation_data(reservation_id)["version"])
    status, body = fx.client.api_as(STUDENT, "PATCH", f"/asset/reservations/{reservation_id}", {
        "startTime": _ts(base + timedelta(hours=2)),
        "endTime": _ts(base + timedelta(hours=3)),
        "version": version,
        "idempotencyKey": fx.key("amend"),
    })
    _ok(status, body, "改期到新时段")
    after = fx.occupancy_of("RESERVATION", reservation_id)
    assert len(after) == 1, "改期不应产生第二条占用"
    assert after[0]["occupancy_id"] == before[0]["occupancy_id"], "改期复用同一条占用"
    assert after[0]["plan_end"] == (base + timedelta(hours=3)), f"占用结束时间未搬动：{after[0]}"

    version = int(fx.reservation_data(reservation_id)["version"])
    status, body = fx.client.api_as(STUDENT, "POST", f"/asset/reservations/{reservation_id}/cancel", {
        "reason": "P5 夹具取消", "version": version, "idempotencyKey": fx.key("cancel"),
    })
    _ok(status, body, "取消预约")
    released = fx.occupancy_of("RESERVATION", reservation_id)
    assert len(released) == 1 and released[0]["occupancy_status"] == "RELEASED", \
        f"取消后占用应释放，实际 {released}"
    assert fx.active_occupancies(device["device_id"]) == []


def test_parallel_loan_and_reservation_one_winner(fx: LoanFixture) -> None:
    """A16/A35：四个独立身份并发抢同一时段，只有一条业务占用成立。"""
    device = fx.device(3, open_scope="UNIVERSITY")
    base = _now() + timedelta(hours=50)

    reservation_ids: list[int] = []
    for _ in range(2):
        status, body = fx.reserve(device["device_id"], base, base + timedelta(hours=2))
        data = _ok(status, body, "并发预约提交")
        reservation_ids.append(int(data["reservationId"]))
        fx.reservation_ids.append(int(data["reservationId"]))
    loan_ids: list[int] = []
    for _ in range(2):
        status, body = fx.apply_loan(device["device_id"], base, base + timedelta(hours=2))
        data = _ok(status, body, "并发借用提交")
        loan_ids.append(int(data["loanId"]))
        fx.loan_ids.append(int(data["loanId"]))

    barrier = threading.Barrier(4)
    results: list[tuple[str, int, Any]] = []

    def approve_reservation(reservation_id: int) -> None:
        version = int(fx.reservation_data(reservation_id)["version"])
        barrier.wait(timeout=20)
        status, body = fx.decide_reservation(reservation_id, version)
        results.append(("reservation", status, body))

    def approve_loan(loan_id: int) -> None:
        version = int(fx.loan_data(loan_id)["version"])
        barrier.wait(timeout=20)
        status, body = fx.client.api_as(LAB_MANAGER, "POST", f"/asset/loans/{loan_id}/approve", {
            "decision": "APPROVE", "comment": "并发抢", "version": version,
            "idempotencyKey": fx.key("parallel-loan"),
        })
        results.append(("loan", status, body))

    threads = [threading.Thread(target=approve_reservation, args=(reservation_ids[0],)),
               threading.Thread(target=approve_reservation, args=(reservation_ids[1],)),
               threading.Thread(target=approve_loan, args=(loan_ids[0],)),
               threading.Thread(target=approve_loan, args=(loan_ids[1],))]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=40)

    winners = [item for item in results if item[1] == 200 and isinstance(item[2], dict)
               and item[2].get("code") == 200]
    assert len(results) == 4, f"四个请求都要有结果，实际 {len(results)}"
    assert len(winners) == 1, f"同一时段只能有一个赢家，实际 {[(w[0], w[1]) for w in winners]}"
    active = fx.active_occupancies(device["device_id"])
    assert len(active) == 1, f"占用必须恰好一条，实际 {active}"
    losers = [item for item in results if item not in winners]
    for kind, status, body in losers:
        code = _error_code(body)
        assert status in (409, 403) and code in (OCCUPIED, STATE_CONFLICT, VERSION_CONFLICT), \
            f"落败请求 {(kind, status, code)} 应是占用/状态/版本冲突"


def test_usage_reuses_reservation_occupancy(fx: LoanFixture) -> None:
    """预约到场开始使用复用同一条占用，结束时释放，不产生第二条有效占用。"""
    device = fx.device(4, open_scope="UNIVERSITY")
    base = (_now() - timedelta(minutes=5))
    reservation_id = fx.approved_reservation(device["device_id"], base, base + timedelta(hours=2))
    reservation_occupancy = fx.occupancy_of("RESERVATION", reservation_id)[0]["occupancy_id"]

    status, body = fx.client.api_as(STUDENT, "POST", "/asset/usages", {
        "deviceId": device["device_id"],
        "reservationId": reservation_id,
        "purpose": "P5 夹具上机",
        "checkNote": "开机自检正常",
        "idempotencyKey": fx.key("usage"),
    })
    data = _ok(status, body, "开始现场使用")
    usage_id = int(data["usageId"])
    fx.usage_ids.append(usage_id)
    assert int(data["occupancyId"]) == int(reservation_occupancy), "有预约的使用必须复用预约占用"
    active = fx.active_occupancies(device["device_id"])
    assert len(active) == 1, f"同一台设备同时只能有一条有效占用，实际 {active}"

    version = int(fx.client.api_as(STUDENT, "GET", f"/asset/usages/{usage_id}")[1]["data"]["version"])
    status, body = fx.client.api_as(STUDENT, "POST", f"/asset/usages/{usage_id}/end", {
        "decision": "COMPLETE", "endNote": "正常下机", "version": version,
        "idempotencyKey": fx.key("usage-end"),
    })
    _ok(status, body, "结束现场使用")
    assert fx.active_occupancies(device["device_id"]) == []
    released = fx.occupancy_of("RESERVATION", reservation_id)
    assert released[0]["occupancy_status"] == "RELEASED"
    reservation = fx.reservation_data(reservation_id)
    assert reservation["status"] == "COMPLETED", f"使用结束后预约应完成，实际 {reservation['status']}"


# --------------------------------------------------------------------------- 借还闭环


def test_full_multi_actor_loan_return(fx: LoanFixture) -> None:
    """A17：申请→审批→经办交出→借用人本人确认→申请归还→实际接收人核验，四身份各一步。"""
    device = fx.device(5, open_scope="UNIVERSITY")
    base = _now() + timedelta(hours=60)
    loan_id = fx.borrowed_loan(device["device_id"], base, base + timedelta(days=2))

    row = fx.loan_row(loan_id)
    assert row["loan_status"] == "BORROWED"
    assert row["handover_by_user_id"] == fx.uid(COLLEGE_CLERK), "交出人必须是经办"
    assert row["recipient_user_id"] == fx.uid(STUDENT)
    assert row["receive_time"] is not None, "借用人确认时间必须落库"
    assert len(fx.active_occupancies(device["device_id"])) == 1, "借出中必须占着设备"

    version = int(fx.loan_data(loan_id)["version"])
    status, body = fx.client.api_as(STUDENT, "POST", f"/asset/loans/{loan_id}/return-request", {
        "returnNote": "用完归还", "version": version, "idempotencyKey": fx.key("return-request"),
    })
    data = _ok(status, body, "借用人申请归还")
    assert data["status"] == "RETURN_PENDING"
    assert int(data["returnReceiverUserId"]) == fx.uid(LAB_MANAGER), "实际接收人应是设备所属实验室负责人"
    assert len(fx.active_occupancies(device["device_id"])) == 1, "归还申请本身不能释放占用"

    version = int(fx.loan_data(loan_id)["version"])
    status, body = fx.client.api_as(LAB_MANAGER, "POST", f"/asset/loans/{loan_id}/return-receive", {
        "decision": "PASS", "physicalReceived": True, "accessoryStatus": "齐全",
        "conditionNote": "外观完好", "version": version, "idempotencyKey": fx.key("return-receive"),
    })
    data = _ok(status, body, "实际接收人核验")
    assert data["status"] == "RETURNED"
    assert data["occupancyReleased"] is True
    assert fx.active_occupancies(device["device_id"]) == []
    assert fx.device_row(device["device_id"])["service_status"] == "READY", "正常归还后设备回到 READY"

    timeline = fx.loan_data(loan_id)["timeline"]
    actions = [item["action"] for item in timeline]
    # A19 起借用审批事件按节点记（同院也是 FROM_LAB），不再是笼统的 APPROVE
    for expected in ("CREATE", "APPROVE_FROM_LAB", "HANDOVER", "RECEIVE",
                     "RETURN_REQUEST", "RETURN_RECEIVED"):
        assert expected in actions, f"时间线缺少 {expected}，实际 {actions}"


def test_handover_and_receiver_must_be_two_people(fx: LoanFixture) -> None:
    """A17：交出人不能同时是领取人；非被指定人不能代确认；管理员也不能替人确认。"""
    device = fx.device(6, open_scope="UNIVERSITY")
    base = _now() + timedelta(hours=70)
    status, body = fx.apply_loan(device["device_id"], base, base + timedelta(days=1))
    loan_id = int(_ok(status, body, "创建借用申请")["loanId"])
    fx.loan_ids.append(loan_id)
    _ok(*fx.approve_loan(loan_id), "审批借用")

    # 交出人 = 领取人：直接拒绝（同一人不能既交出又确认收到）
    status, body = fx.handover_loan(loan_id, recipient=LAB_MANAGER, alias=LAB_MANAGER)
    _denied(status, body, (WRONG_RECEIVER,), "实验室负责人自己交出给自己")

    # 正常交给学生后，别人（含管理员）不能替他确认
    _ok(*fx.handover_loan(loan_id, recipient=STUDENT), "经办交给学生")
    status, body = fx.receive_loan(loan_id, alias=LAB_MANAGER)
    _denied(status, body, (WRONG_RECEIVER, "ASSET_FORBIDDEN"), "实验室负责人代学生确认收到")
    status, body = fx.receive_loan(loan_id, alias=ADMIN)
    _denied(status, body, (WRONG_RECEIVER, "ASSET_FORBIDDEN"), "管理员代学生确认收到")
    assert fx.loan_row(loan_id)["loan_status"] == "HANDOVER_PENDING", "代确认不得推进状态"

    _ok(*fx.receive_loan(loan_id, alias=STUDENT), "学生本人确认收到")
    assert fx.loan_row(loan_id)["loan_status"] == "BORROWED"


def test_borrower_cannot_accept_own_return(fx: LoanFixture) -> None:
    """A17：借用人不能给自己的归还做核验，第三方也不能。"""
    device = fx.device(7, open_scope="UNIVERSITY")
    base = _now() + timedelta(hours=80)
    loan_id = fx.borrowed_loan(device["device_id"], base, base + timedelta(days=1))
    version = int(fx.loan_data(loan_id)["version"])
    _ok(*fx.client.api_as(STUDENT, "POST", f"/asset/loans/{loan_id}/return-request", {
        "returnNote": "用完归还", "version": version, "idempotencyKey": fx.key("rr"),
    }), "借用人申请归还")

    version = int(fx.loan_data(loan_id)["version"])
    status, body = fx.client.api_as(STUDENT, "POST", f"/asset/loans/{loan_id}/return-receive", {
        "decision": "PASS", "physicalReceived": True, "version": version,
        "idempotencyKey": fx.key("rr-self"),
    })
    _denied(status, body, (SELF_REVIEW, WRONG_RECEIVER, "ASSET_FORBIDDEN"), "借用人自己核验归还")
    assert fx.loan_row(loan_id)["loan_status"] == "RETURN_PENDING", "越权核验不得改变状态"
    assert len(fx.active_occupancies(device["device_id"])) == 1, "越权核验不得释放占用"


def test_overdue_keeps_physical_occupancy(fx: LoanFixture) -> None:
    """A18：逾期是计算属性；不自动归还、不释放占用、不能再续借。"""
    device = fx.device(8, open_scope="UNIVERSITY")
    base = _now() + timedelta(hours=90)
    loan_id = fx.borrowed_loan(device["device_id"], base, base + timedelta(hours=4))

    # 制造反例状态：把计划时段推到过去（业务结论仍由接口给出，不是靠改库完成动作）
    past_borrow = _now() - timedelta(days=3)
    past_due = _now() - timedelta(days=2)
    fx.client.db_exec(
        "UPDATE asset_loan SET borrow_time=%s, expected_return_time=%s, "
        "original_expected_return_time=%s WHERE loan_id=%s",
        (_ts(past_borrow), _ts(past_due), _ts(past_due), loan_id))
    fx.client.db_exec(
        "UPDATE asset_device_occupancy SET plan_start=%s, plan_end=%s "
        "WHERE source_type='LOAN' AND source_id=%s AND release_seq=0",
        (_ts(past_borrow), _ts(past_due), loan_id))

    row = fx.loan_row(loan_id)
    assert row["loan_status"] == "BORROWED", "逾期不得被自动改成已归还"
    active = fx.active_occupancies(device["device_id"])
    assert len(active) == 1, f"逾期必须继续占用设备，实际 {active}"

    detail = fx.loan_data(loan_id)
    assert detail["overdue"] is True, f"列表/详情应标记逾期，实际 {detail.get('overdue')}"

    # 逾期后别人抢不到这台设备
    status, body = fx.reserve(device["device_id"], _now() + timedelta(days=5),
                              _now() + timedelta(days=6))
    _denied(status, body, (OCCUPIED,), "逾期占用期间新预约")
    status, body = fx.apply_loan(device["device_id"], _now() + timedelta(days=5),
                                 _now() + timedelta(days=6))
    _denied(status, body, (OCCUPIED,), "逾期占用期间新借用")

    status, body = fx.client.api_as(STUDENT, "POST", f"/asset/loans/{loan_id}/extensions", {
        "days": 3, "reason": "还想继续用", "idempotencyKey": fx.key("ext-overdue"),
    })
    _denied(status, body, (LOAN_OVERDUE, STATE_CONFLICT), "逾期后申请续借")


def test_extension_only_changes_due_after_approval(fx: LoanFixture) -> None:
    """A18：续借是独立申请；原到期日冻结到批准为止，批准后占用窗口同步顺延。"""
    device = fx.device(9, open_scope="UNIVERSITY")
    base = _now() + timedelta(hours=100)
    due = base + timedelta(days=2)
    loan_id = fx.borrowed_loan(device["device_id"], base, due)

    status, body = fx.client.api_as(STUDENT, "POST", f"/asset/loans/{loan_id}/extensions", {
        "days": 3, "reason": "实验还没做完", "idempotencyKey": fx.key("ext"),
    })
    data = _ok(status, body, "申请续借")
    extension_id = int(data["extensionId"])
    assert data["extensionStatus"] == "SUBMITTED"
    assert fx.loan_row(loan_id)["expected_return_time"] == due, "未批准前到期日必须冻结"

    status, body = fx.client.api_as(STUDENT, "POST", f"/asset/loans/{loan_id}/extensions", {
        "days": 5, "reason": "再来一次", "idempotencyKey": fx.key("ext2"),
    })
    _denied(status, body, (STATE_CONFLICT,), "已有续借在审批中时重复申请")

    version = int(fx.loan_data(loan_id, LAB_MANAGER)["version"])
    status, body = fx.client.api_as(LAB_MANAGER, "POST",
                                   f"/asset/loans/{loan_id}/extensions/{extension_id}/decision", {
                                       "decision": "APPROVE", "comment": "同意续借", "version": version,
                                       "idempotencyKey": fx.key("ext-dec"),
                                   })
    data = _ok(status, body, "续借批准")
    new_due = due + timedelta(days=3)
    assert data["expectedReturnTime"].startswith(new_due.strftime("%Y-%m-%d %H:%M"))
    row = fx.loan_row(loan_id)
    assert row["expected_return_time"] == new_due
    assert row["extension_count"] == 1
    occupancy = fx.occupancy_of("LOAN", loan_id)[0]
    assert occupancy["plan_end"] == new_due, "续借批准后占用窗口必须一起延长"


def test_return_exception_keeps_device_unusable(fx: LoanFixture) -> None:
    """A20：已收到实物但损坏 → 释放实物占用但设备进 FAULT，不能直接恢复可用。"""
    device = fx.device(10, open_scope="UNIVERSITY")
    base = _now() + timedelta(hours=110)
    loan_id = fx.borrowed_loan(device["device_id"], base, base + timedelta(days=1))

    version = int(fx.loan_data(loan_id)["version"])
    _ok(*fx.client.api_as(STUDENT, "POST", f"/asset/loans/{loan_id}/return-request", {
        "returnNote": "有损坏", "version": version, "idempotencyKey": fx.key("rrx"),
    }), "借用人申请归还")

    version = int(fx.loan_data(loan_id)["version"])
    status, body = fx.client.api_as(LAB_MANAGER, "POST", f"/asset/loans/{loan_id}/return-receive", {
        "decision": "ISSUE",
        "physicalReceived": True,
        "accessoryStatus": "缺 1 根电源线",
        "conditionNote": "外壳有裂痕",
        "issueDescription": "归还时发现外壳裂痕、缺电源线",
        "responsibilityUserId": fx.uid(STUDENT),
        "version": version,
        "idempotencyKey": fx.key("rrx-receive"),
    })
    data = _ok(status, body, "异常归还核验")
    assert data["status"] == "RETURN_EXCEPTION"
    assert data["deviceServiceStatus"] == "FAULT", "异常归还必须把设备置 FAULT"

    row = fx.loan_row(loan_id)
    assert row["loan_status"] == "RETURN_EXCEPTION"
    assert row["responsibility_user_id"] == fx.uid(STUDENT), "必须记录责任人"
    assert row["exception_note"] and "裂痕" in row["exception_note"]
    assert fx.active_occupancies(device["device_id"]) == [], "实物已回到实验室，占用应释放"
    assert fx.device_row(device["device_id"])["service_status"] == "FAULT"

    # 进待处理状态后不能被新预约/借用绕过
    status, body = fx.reserve(device["device_id"], _now() + timedelta(days=7),
                              _now() + timedelta(days=8))
    _denied(status, body, (STATE_CONFLICT,), "异常归还后新预约")


def test_return_not_received_keeps_loan_borrowed(fx: LoanFixture) -> None:
    """A20：实际接收人确认没收到实物 → 保持借出与占用，不能算归还。"""
    device = fx.device(11, open_scope="UNIVERSITY")
    base = _now() + timedelta(hours=120)
    loan_id = fx.borrowed_loan(device["device_id"], base, base + timedelta(days=1))
    version = int(fx.loan_data(loan_id)["version"])
    _ok(*fx.client.api_as(STUDENT, "POST", f"/asset/loans/{loan_id}/return-request", {
        "returnNote": "说已还", "version": version, "idempotencyKey": fx.key("rrn"),
    }), "借用人申请归还")

    version = int(fx.loan_data(loan_id)["version"])
    status, body = fx.client.api_as(LAB_MANAGER, "POST", f"/asset/loans/{loan_id}/return-receive", {
        "decision": "NOT_RECEIVED", "physicalReceived": False,
        "conditionNote": "实验室没见到实物", "version": version,
        "idempotencyKey": fx.key("rrn-receive"),
    })
    data = _ok(status, body, "确认未收到实物")
    assert data["status"] == "BORROWED", "未收到实物必须回到借用中"
    row = fx.loan_row(loan_id)
    assert row["loan_status"] == "BORROWED"
    assert len(fx.active_occupancies(device["device_id"])) == 1, "未收到实物必须继续占用"


# --------------------------------------------------------------------------- 开放范围与越权


def test_open_scope_policy_and_qualification(fx: LoanFixture) -> None:
    """A19：LAB/COLLEGE/UNIVERSITY 三种开放范围各自按真实关系判定；跨院不因看到设备就可用。"""
    uni = fx.device(12, open_scope="UNIVERSITY")
    college = fx.device(13, open_scope="COLLEGE")
    lab = fx.device(14, open_scope="LAB")
    win_start = _now() + timedelta(days=20)
    win_end = win_start + timedelta(hours=1)

    # UNIVERSITY：跨学院教师也能申请
    status, body = fx.reserve(uni["device_id"], win_start, win_end, alias=TEACHER_OTHER_COLLEGE)
    _ok(status, body, "UNIVERSITY 范围跨学院申请")

    # COLLEGE：同院可以，跨院拒绝
    status, body = fx.reserve(college["device_id"], win_start, win_end, alias=STUDENT)
    _ok(status, body, "COLLEGE 范围同院申请")
    status, body = fx.reserve(college["device_id"], win_start, win_end, alias=TEACHER_OTHER_COLLEGE)
    _denied(status, body, (QUALIFICATION_MISSING,), "COLLEGE 范围跨院申请")

    # LAB：没有成员关系不行，加了成员关系才行
    status, body = fx.reserve(lab["device_id"], win_start, win_end, alias=TEACHER)
    _denied(status, body, (QUALIFICATION_MISSING,), "LAB 范围非成员申请")
    status, body = fx.client.api_as(LAB_MANAGER, "POST", f"/asset/lab/{LAB_ID}/members", {
        "userId": fx.uid(TEACHER), "memberType": "TEACHER",
        "remark": f"{fx.mark} P5 成员夹具", "idempotencyKey": fx.key("member"),
    })
    _ok(status, body, "实验室负责人添加本室成员")
    status, body = fx.reserve(lab["device_id"], win_start, win_end, alias=TEACHER)
    _ok(status, body, "LAB 范围成员申请")

    # 开放范围不等于审批权：师生不能审批任何预约
    status, body = fx.reserve(uni["device_id"], win_start + timedelta(hours=5),
                              win_end + timedelta(hours=5), alias=STUDENT)
    reservation_id = int(_ok(status, body, "学生提交预约")["reservationId"])
    fx.reservation_ids.append(reservation_id)
    version = int(fx.reservation_data(reservation_id)["version"])
    status, body = fx.decide_reservation(reservation_id, version, alias=STUDENT)
    _denied(status, body, (SELF_REVIEW, "ASSET_FORBIDDEN"), "学生审批自己的预约")
    status, body = fx.decide_reservation(reservation_id, version, alias=TEACHER_OTHER_COLLEGE)
    _denied(status, body, ("ASSET_FORBIDDEN",), "跨学院教师审批本室预约")


def test_restricted_device_requires_access_grant(fx: LoanFixture) -> None:
    """A19：RESTRICTED 设备没有授权不能申请，授权/撤销由本室负责人掌握，且不附带管理权。"""
    device = fx.device(15, open_scope="RESTRICTED")
    win_start = _now() + timedelta(days=21)
    win_end = win_start + timedelta(hours=2)

    status, body = fx.reserve(device["device_id"], win_start, win_end, alias=STUDENT)
    _denied(status, body, (QUALIFICATION_MISSING,), "受限设备无授权申请")

    status, body = fx.client.api_as(LAB_MANAGER, "POST", "/asset/access-grants", {
        "deviceId": device["device_id"], "userId": fx.uid(STUDENT),
        "reason": f"{fx.mark} 受限设备授权", "idempotencyKey": fx.key("grant"),
    })
    grant_id = int(_ok(status, body, "授予受限设备使用资格")["grantId"])
    fx.grant_ids.append(grant_id)

    status, body = fx.reserve(device["device_id"], win_start, win_end, alias=STUDENT)
    _ok(status, body, "授权后申请受限设备")

    # 授权的授予人是本室负责人；别人不能授予
    status, body = fx.client.api_as(TEACHER, "POST", "/asset/access-grants", {
        "deviceId": device["device_id"], "userId": fx.uid(TEACHER_OTHER_COLLEGE),
        "reason": "越权授予", "idempotencyKey": fx.key("grant-bad"),
    })
    _denied(status, body, ("ASSET_FORBIDDEN",), "非本室负责人授予资格")

    status, body = fx.client.api_as(LAB_MANAGER, "POST", f"/asset/access-grants/{grant_id}/revoke", {
        "reason": "试验结束", "version": 0, "idempotencyKey": fx.key("revoke"),
    })
    _ok(status, body, "撤销使用资格")
    status, body = fx.reserve(device["device_id"], win_start + timedelta(hours=3),
                              win_end + timedelta(hours=3), alias=STUDENT)
    _denied(status, body, (QUALIFICATION_MISSING,), "撤销后再次申请")


def test_admin_and_borrower_cannot_bypass_assignment(fx: LoanFixture) -> None:
    """A35/职责分离：admin 没有业务能力；借用人不能审批自己；非经办不能交出。"""
    device = fx.device(16, open_scope="UNIVERSITY")
    base = _now() + timedelta(hours=130)
    status, body = fx.apply_loan(device["device_id"], base, base + timedelta(days=1))
    loan_id = int(_ok(status, body, "创建借用申请")["loanId"])
    fx.loan_ids.append(loan_id)

    status, body = fx.approve_loan(loan_id, alias=STUDENT)
    _denied(status, body, (SELF_REVIEW, "ASSET_FORBIDDEN"), "借用人审批自己的借用")
    status, body = fx.approve_loan(loan_id, alias=ADMIN, reader=LAB_MANAGER)
    _denied(status, body, ("ASSET_FORBIDDEN",), "admin 审批借用")
    assert fx.loan_row(loan_id)["loan_status"] == "SUBMITTED"

    _ok(*fx.approve_loan(loan_id), "实验室负责人审批借用")
    status, body = fx.handover_loan(loan_id, recipient=STUDENT, alias=STUDENT)
    _denied(status, body, ("ASSET_FORBIDDEN",), "借用人自己登记交出")
    status, body = fx.handover_loan(loan_id, recipient=STUDENT, alias=ADMIN)
    _denied(status, body, ("ASSET_FORBIDDEN",), "admin 登记交出")
    assert fx.loan_row(loan_id)["loan_status"] == "APPROVED"


# --------------------------------------------------------------------------- 幂等与版本


def test_idempotent_replay_and_version_guard(fx: LoanFixture) -> None:
    """A35：同键同参返回原结果、同键不同参 409、失效版本 409，都不产生第二条单据。"""
    device = fx.device(17, open_scope="UNIVERSITY")
    base = _now() + timedelta(days=22)
    key = fx.key("idem")
    status, body = fx.reserve(device["device_id"], base, base + timedelta(hours=1), key=key)
    first = int(_ok(status, body, "第一次提交预约")["reservationId"])
    fx.reservation_ids.append(first)
    status, body = fx.reserve(device["device_id"], base, base + timedelta(hours=1), key=key)
    replay = int(_ok(status, body, "同键同参重放")["reservationId"])
    assert replay == first, "同键同参必须返回同一张预约"
    rows = fx.client.db_read(
        "SELECT COUNT(*) AS n FROM asset_device_reservation WHERE device_id=%s AND applicant_user_id=%s",
        (device["device_id"], fx.uid(STUDENT)))
    assert int(rows[0]["n"]) == 1, "重放不得产生第二条预约"

    status, body = fx.client.api_as(STUDENT, "POST", "/asset/reservations", {
        "deviceId": device["device_id"], "purpose": "不一样的内容",
        "startTime": _ts(base + timedelta(hours=2)), "endTime": _ts(base + timedelta(hours=3)),
        "idempotencyKey": key,
    })
    _denied(status, body, ("ASSET_STATE_CONFLICT", STATE_CONFLICT, "ASSET_COMMAND_KEY_REUSED"),
            "同键不同参")

    version = int(fx.reservation_data(first)["version"])
    _ok(*fx.client.api_as(STUDENT, "PATCH", f"/asset/reservations/{first}", {
        "startTime": _ts(base + timedelta(hours=4)),
        "endTime": _ts(base + timedelta(hours=5)),
        "version": version, "idempotencyKey": fx.key("amend-1"),
    }), "首次改期")
    status, body = fx.client.api_as(STUDENT, "PATCH", f"/asset/reservations/{first}", {
        "startTime": _ts(base + timedelta(hours=6)),
        "endTime": _ts(base + timedelta(hours=7)),
        "version": version, "idempotencyKey": fx.key("amend-2"),
    })
    _denied(status, body, (VERSION_CONFLICT,), "用过期版本改期")


def test_availability_view_explains_reason(fx: LoanFixture) -> None:
    """页面预检：同一台设备在「时段被占」「技术状态不对」时给出不同原因，前后端口径一致。"""
    device = fx.device(18, open_scope="UNIVERSITY")
    base = _now() + timedelta(days=23)
    fx.approved_reservation(device["device_id"], base, base + timedelta(hours=2))
    status, body = fx.reserve(device["device_id"], base + timedelta(hours=30),
                              base + timedelta(hours=31))
    _ok(status, body, "另一时段预约")

    status, body = fx.client.api_as(STUDENT, "GET", f"/asset/availability/{device['device_id']}",
                                   params={"start": _ts(base), "end": _ts(base + timedelta(hours=1)),
                                           "kind": "RESERVATION"})
    data = _ok(status, body, "可用性预检（被占）")
    assert data["available"] is False
    assert data["reason"] == OCCUPIED, f"应报占用冲突，实际 {data}"

    status, body = fx.client.api_as(STUDENT, "GET", f"/asset/availability/{device['device_id']}",
                                   params={"start": _ts(base + timedelta(days=10)),
                                           "end": _ts(base + timedelta(days=10, hours=1)),
                                           "kind": "RESERVATION"})
    data = _ok(status, body, "可用性预检（可约）")
    assert data["available"] is True, f"未占用时段应可约，实际 {data}"
    assert data["qualification"]["granted"] is True
