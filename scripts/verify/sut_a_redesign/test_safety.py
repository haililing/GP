"""P10 验收：设备安全检查、隐患分级/整改/独立复查、紧急安全暂停。

对应契约：`implementation-plan.md`「P10：设备安全检查、整改与独立复查」与
`.local/aredesign/p10-api-contract.md`（接口与页面 testid 冻结）。
覆盖 business-spec 验收矩阵：A29（隐患闭环、整改人不能自复查、设备可用性正确）、
A30（照片按对象授权、不泄漏裸路径）、A35（幂等/并发/越权）。

约定
- 业务结论只来自真实 HTTP；`db_exec` 只用于**夹具前置**（清理上一轮残留）与本轮自己造的行。
- 用 SQL 068 的三台专用夹具设备（`AI_AUTO_TEST_AREDESIGN_P10_FIXTURE_D0x`），
  不碰演示设备；跨学院用例只登记 MEDIUM 隐患，不改演示设备的技术状态。
- 每个测试的检查/隐患都带 `AI_AUTO_TEST_AREDESIGN_P10T<runKey>` 标识，
  清理按 `check.plan_note / issue.description` 反查，先留证据再删。
"""

from __future__ import annotations

import secrets
import threading
from datetime import timedelta
from typing import Any

import pytest

from scripts.verify.sut_a_redesign.client import SutClient
from scripts.verify.sut_a_redesign.test_usage_loan import _brief, _error_code, _now, _ok, _ts

pytestmark = pytest.mark.p10

SAFETY = "/asset/safety"
DEVICES = "/asset/devices"
RESERVATIONS = "/asset/reservations"
LOANS = "/asset/loans"
MAINTENANCE = "/asset/maintenance"

INSPECTOR = "inspector"
DUAL = "safetydual"          # asset_safety_inspector + technician：多角色账号
TECH = "technician02"        # 同岗位第二人（不是被指派人）
TECH1 = "technician01"
LAB_MANAGER = "lab_manager01"
OTHER_LAB_MANAGER = "lab_manager02"
CLERK = "clerk101"
OTHER_COLLEGE_CLERK = "clerk102"
STUDENT = "student01"
TEACHER = "teacher01"

FIXTURE_PREFIX = "AI_AUTO_TEST_AREDESIGN_P10_FIXTURE_D0"

SELF_REVIEW = "ASSET_SELF_REVIEW"
FORBIDDEN = "ASSET_FORBIDDEN"
NOT_FOUND = "ASSET_NOT_FOUND"
VERSION_CONFLICT = "ASSET_VERSION_CONFLICT"
SAFETY_STATE = "ASSET_SAFETY_STATE"
SAFETY_RESTRICTED = "ASSET_SAFETY_RESTRICTED"
SAFETY_EVIDENCE = "ASSET_SAFETY_EVIDENCE_REQUIRED"
RESTRICTED = "ASSET_RESTRICTED"


def _denied(status: int, body: Any, codes: tuple[str, ...], where: str,
            http: tuple[int, ...] = (403, 404, 409)) -> str | None:
    assert status in http, f"{where} 应被拒绝（HTTP {http}），实际 {status} {_brief(body)}"
    code = _error_code(body)
    if status == 403 and code is None:
        # 菜单层 @PreAuthorize 先挡：说明该岗位确实没有这个权限点，不是「测到了业务拒绝」
        return None
    assert code in codes, f"{where} 的错误码应为 {codes} 之一，实际 {code} / {_brief(body)}"
    return code


class SafetyFixture:
    """P10 夹具：专用设备的检查任务/隐患/整改/复查命令 + 本轮标识与清理。"""

    def __init__(self, client: SutClient):
        self.client = client
        self.run_key = "P10T" + secrets.token_hex(3).upper()
        self.mark = f"AI_AUTO_TEST_AREDESIGN_{self.run_key}"
        self.issues: list[int] = []
        self.checks: list[int] = []
        self.loans: list[int] = []
        self.reservations: list[int] = []
        self.orders: list[int] = []
        self.devices = self._devices()

    # ---------------- 设备 ----------------
    def _devices(self) -> dict[str, dict[str, Any]]:
        rows = self.client.db_read(
            "SELECT device_id, asset_code, lab_id FROM asset_device "
            "WHERE asset_code LIKE %s AND del_flag='0' ORDER BY asset_code", (FIXTURE_PREFIX + "%",))
        assert len(rows) >= 3, (
            "缺少 P10 夹具设备（SQL 068）；先执行 "
            "apply_sql.py 068_aredesign_p10_fixtures.sql <db> 并重建快照")
        out: dict[str, dict[str, Any]] = {}
        for row in rows:
            out[row["asset_code"][-3:]] = dict(row)
        return out

    def device(self, key: str = "D01") -> dict[str, Any]:
        assert key in self.devices, f"没有夹具设备 {key}：{sorted(self.devices)}"
        return self.devices[key]

    # ---------------- 检查 ----------------
    def create_check(self, device_id: int, alias: str = INSPECTOR, note: str | None = None) -> int:
        status, body = self.client.api_as(alias, "POST", f"{SAFETY}/checks", {
            "deviceId": device_id,
            "planNote": note or f"{self.mark} 检查任务",
            "idempotencyKey": self.key("check"),
        })
        data = _ok(status, body, f"建立检查任务 device={device_id}")
        self.checks.append(int(data["checkId"]))
        return int(data["checkId"])

    def record(self, check_id: int, failed_item_index: int = 0, alias: str = INSPECTOR,
               failed: bool = True, version: int | None = None) -> dict[str, Any]:
        items = _ok(*self.client.api_as(alias, "GET", f"{SAFETY}/items"), "读取检查项模板")
        assert items, "检查项模板为空（SQL 036 未应用？）"
        payload = []
        for index, item in enumerate(items):
            is_failed = failed and index == failed_item_index
            payload.append({
                "itemId": item["itemId"],
                "passed": not is_failed,
                "remark": f"{self.mark} 不合格" if is_failed else None,
            })
        ver = self.check_version(check_id, alias) if version is None else version
        status, body = self.client.api_as(alias, "POST", f"{SAFETY}/checks/{check_id}/record",
                                          {"items": payload, "remark": f"{self.mark} 记录", "version": ver})
        return _ok(status, body, f"提交检查记录 {check_id}")

    def check_version(self, check_id: int, alias: str = INSPECTOR) -> int:
        data = _ok(*self.client.api_as(alias, "GET", f"{SAFETY}/checks/{check_id}"), "检查详情")
        return int(data["check"]["version"])

    def finding(self, check_id: int, severity: str = "HIGH", description: str | None = None,
                alias: str = INSPECTOR) -> dict[str, Any]:
        status, body = self.client.api_as(alias, "POST", f"{SAFETY}/checks/{check_id}/findings", {
            "description": description or f"{self.mark} 手工登记隐患",
            "severity": severity,
        })
        data = _ok(status, body, f"登记隐患 {severity}")
        self.issues.append(int(data["issueId"]))
        return data

    def issue_from_check(self, device_key: str = "D01", severity: str | None = None) -> int:
        """常用组合：建检查任务 → 记录（首项不合格）→ 返回隐患 ID。"""
        device = self.device(device_key)
        if severity is None:
            check_id = self.create_check(device["device_id"])
            self.record(check_id, failed_item_index=_HIGH_ITEM_INDEX)
            rows = self.client.db_read(
                "SELECT issue_id FROM asset_safety_issue WHERE check_id=%s AND del_flag='0' ORDER BY issue_id",
                (check_id,))
            assert rows, "记录不合格项后没有生成隐患"
            issue_id = int(rows[-1]["issue_id"])
            self.issues.append(issue_id)
            return issue_id
        check_id = self.create_check(device["device_id"])
        self.record(check_id, failed_item_index=0, failed=False)
        return int(self.finding(check_id, severity)["issueId"])

    # ---------------- 隐患命令 ----------------
    def detail(self, issue_id: int, alias: str = INSPECTOR) -> dict[str, Any]:
        return _ok(*self.client.api_as(alias, "GET", f"{SAFETY}/issues/{issue_id}"),
                   f"隐患详情 {issue_id}")

    def version(self, issue_id: int, alias: str = INSPECTOR) -> int:
        return int(self.detail(issue_id, alias)["version"])

    def assign(self, issue_id: int, owner: str = TECH, due: str | None = None,
               alias: str = INSPECTOR) -> tuple[int, Any]:
        # 版本号统一用校级检查人员读：学院负责人读不到外院隐患，用它读会先把「越权」测成 404
        return self.client.api_as(alias, "POST", f"{SAFETY}/issues/{issue_id}/assign", {
            "ownerUserId": self.uid(owner),
            "dueDate": due or (_now() + timedelta(days=7)).strftime("%Y-%m-%d"),
            "note": f"{self.mark} 指派整改",
            "version": self.version(issue_id, INSPECTOR),
        })

    def start(self, issue_id: int, alias: str = TECH) -> tuple[int, Any]:
        return self.client.api_as(alias, "POST", f"{SAFETY}/issues/{issue_id}/start",
                                  {"version": self.version(issue_id, alias)})

    def submit(self, issue_id: int, alias: str = TECH, note: str | None = None,
               evidence: str | None = None) -> tuple[int, Any]:
        return self.client.api_as(alias, "POST", f"{SAFETY}/issues/{issue_id}/submit", {
            "rectificationNote": note or f"{self.mark} 已更换损坏部件并复测合格",
            "evidenceNote": evidence if evidence is not None else f"{self.mark} 现场复测数据已归档",
            "version": self.version(issue_id, alias),
        })

    def recheck(self, issue_id: int, decision: str = "PASS", alias: str = INSPECTOR,
                basis: str | None = None) -> tuple[int, Any]:
        return self.client.api_as(alias, "POST", f"{SAFETY}/issues/{issue_id}/recheck", {
            "decision": decision,
            "basis": basis or f"{self.mark} 现场复查{'合格' if decision == 'PASS' else '不合格，退回整改'}",
            "version": self.version(issue_id, alias),
        })

    def close_out(self, issue_id: int, owner: str = TECH) -> dict[str, Any]:
        """指派 → 开工 → 提交 → 复查通过，返回复查结果（含剩余限制与设备技术状态）。"""
        _ok(*self.assign(issue_id, owner), "指派")
        _ok(*self.start(issue_id, owner), "开工")
        _ok(*self.submit(issue_id, owner), "提交整改")
        result = _ok(*self.recheck(issue_id, "PASS"), "复查通过")
        result["detail"] = self.detail(issue_id)
        return result

    def photo_upload(self, issue_id: int, phase: str = "RECTIFY", alias: str = TECH,
                     content: bytes | None = None) -> tuple[int, Any]:
        data = content or (b"\x89PNG\r\n\x1a\n" + self.mark.encode("utf-8"))
        files = {"file": (f"{self.run_key}.png", data, "image/png")}
        return self.client.upload_as(alias, f"{SAFETY}/issues/{issue_id}/photos",
                                     files=files, params={"phase": phase})

    # ---------------- P5/P6 前置 ----------------
    def borrowed(self, device_key: str = "D02") -> int:
        device = self.device(device_key)
        start = _now() + timedelta(hours=1)
        end = start + timedelta(days=2)
        status, body = self.client.api_as(STUDENT, "POST", LOANS, {
            "deviceId": device["device_id"],
            "purpose": f"{self.mark} 安全暂停前已借出",
            "borrowTime": _ts(start),
            "expectedReturnTime": _ts(end),
            "idempotencyKey": self.key("loan"),
        })
        loan_id = int(_ok(status, body, "创建借用")["loanId"])
        self.loans.append(loan_id)
        self._loan_cmd(loan_id, "approve", {"decision": "APPROVE", "comment": "同意"}, LAB_MANAGER)
        self._loan_cmd(loan_id, "handover", {
            "recipientUserId": self.uid(STUDENT), "accessoryCheck": "配件齐全",
            "conditionNote": "外观正常"}, CLERK)
        self._loan_cmd(loan_id, "receive", {"decision": "RECEIVE", "comment": "已收到实物"}, STUDENT)
        assert self.loan_status(loan_id) == "BORROWED", "借用没有进入 BORROWED，后续场景无效"
        return loan_id

    def _loan_cmd(self, loan_id: int, suffix: str, payload: dict[str, Any], alias: str) -> None:
        reader = LAB_MANAGER if alias == "admin" else alias
        version = int(_ok(*self.client.api_as(reader, "GET", f"{LOANS}/{loan_id}"), "借用详情")["version"])
        body = dict(payload)
        body["version"] = version
        body["idempotencyKey"] = self.key(f"loan-{suffix}")
        _ok(*self.client.api_as(alias, "POST", f"{LOANS}/{loan_id}/{suffix}", body), f"借用 {suffix}")

    def loan_status(self, loan_id: int) -> str:
        rows = self.client.db_read("SELECT loan_status FROM asset_loan WHERE loan_id=%s", (loan_id,))
        return rows[0]["loan_status"]

    def approved_reservation(self, device_key: str = "D02") -> int:
        """暂停前已批准的未来预约：用来验证「已有预约」也被登记为受影响业务。"""
        device = self.device(device_key)
        start = _now() + timedelta(days=5)
        status, body = self.client.api_as(STUDENT, "POST", RESERVATIONS, {
            "deviceId": device["device_id"],
            "purpose": f"{self.mark} 暂停前已批准预约",
            "startTime": _ts(start), "endTime": _ts(start + timedelta(hours=4)),
            "idempotencyKey": self.key("rsv-approved"),
        })
        reservation_id = int(_ok(status, body, "创建预约")["reservationId"])
        self.reservations.append(reservation_id)
        detail = _ok(*self.client.api_as(LAB_MANAGER, "GET", f"{RESERVATIONS}/{reservation_id}"),
                     "预约详情")
        _ok(*self.client.api_as(LAB_MANAGER, "POST", f"{RESERVATIONS}/{reservation_id}/approve",
                                {"decision": "APPROVE", "comment": "同意",
                                 "version": int(detail["version"]),
                                 "idempotencyKey": self.key("rsv-approve")}), "批准预约")
        return reservation_id

    def report_maintenance(self, device_key: str = "D03") -> int:
        device = self.device(device_key)
        status, body = self.client.api_as(TEACHER, "POST", MAINTENANCE, {
            "deviceId": device["device_id"],
            "faultLevel": "NORMAL",
            "faultDescription": f"{self.mark} 安全复查期间的在修故障",
        })
        data = _ok(status, body, "报修")
        order_id = int(data["orderId"])
        self.orders.append(order_id)
        return order_id

    # ---------------- 库内事实 ----------------
    def device_row(self, device_key: str = "D01") -> dict[str, Any]:
        rows = self.client.db_read(
            "SELECT device_id, service_status, lifecycle_status FROM asset_device WHERE device_id=%s",
            (self.device(device_key)["device_id"],))
        return rows[0]

    def restrictions(self, device_key: str = "D01", active_only: bool = True) -> list[dict[str, Any]]:
        sql = ("SELECT restriction_id, source_type, source_id, restriction_code, active_marker "
               "FROM asset_device_restriction WHERE device_id=%s")
        if active_only:
            sql += " AND active_marker=0"
        sql += " ORDER BY restriction_id"
        return list(self.client.db_read(sql, (self.device(device_key)["device_id"],)))

    def safety_restriction(self, issue_id: int, device_key: str = "D01") -> dict[str, Any] | None:
        rows = self.client.db_read(
            "SELECT restriction_id, restriction_code, active_marker, released_at, release_basis "
            "FROM asset_device_restriction WHERE device_id=%s AND source_type='SAFETY_ISSUE' AND source_id=%s "
            "ORDER BY restriction_id DESC LIMIT 1",
            (self.device(device_key)["device_id"], issue_id))
        return rows[0] if rows else None

    def issue_row(self, issue_id: int) -> dict[str, Any]:
        rows = self.client.db_read(
            "SELECT issue_id, status, severity, paused, rework_count, owner_user_id, "
            "rectification_by, recheck_by, close_remark, maintenance_order_id, version "
            "FROM asset_safety_issue WHERE issue_id=%s", (issue_id,))
        assert rows, f"隐患 {issue_id} 不存在"
        return rows[0]

    def events(self, issue_id: int) -> list[str]:
        return [row["action"] for row in self.client.db_read(
            "SELECT action FROM asset_safety_issue_event WHERE issue_id=%s ORDER BY event_id", (issue_id,))]

    def impacts(self, issue_id: int) -> list[dict[str, Any]]:
        return list(self.client.db_read(
            "SELECT impact_id, source_kind, source_id, source_code, status_snapshot, "
            "responsible_user_id, handled_by FROM asset_safety_impact "
            "WHERE issue_id=%s ORDER BY impact_id", (issue_id,)))

    # ---------------- 清理 ----------------
    def cleanup(self) -> dict[str, int]:
        counts: dict[str, int] = {}
        marks = self.mark + "%"
        issue_ids = [row["issue_id"] for row in self.client.db_read(
            "SELECT i.issue_id FROM asset_safety_issue i "
            "LEFT JOIN asset_safety_check c ON c.check_id=i.check_id "
            "WHERE i.description LIKE %s OR c.plan_note LIKE %s", (marks, marks))]
        check_ids = [row["check_id"] for row in self.client.db_read(
            "SELECT check_id FROM asset_safety_check WHERE plan_note LIKE %s", (marks,))]
        if issue_ids:
            holders = ",".join(["%s"] * len(issue_ids))
            self.client.db_exec(
                f"UPDATE asset_device_restriction SET active_marker=restriction_id, released_at=NOW(), "
                f"released_by='p10-cleanup', release_basis='P10 测试清理' "
                f"WHERE source_type='SAFETY_ISSUE' AND source_id IN ({holders}) AND active_marker=0", issue_ids)
            counts["events"] = self.client.db_exec(
                f"DELETE FROM asset_safety_issue_event WHERE issue_id IN ({holders})", issue_ids)
            counts["impacts"] = self.client.db_exec(
                f"DELETE FROM asset_safety_impact WHERE issue_id IN ({holders})", issue_ids)
            counts["attachments"] = self.client.db_exec(
                f"DELETE FROM asset_safety_issue_attachment WHERE issue_id IN ({holders})", issue_ids)
            counts["issues"] = self.client.db_exec(
                f"DELETE FROM asset_safety_issue WHERE issue_id IN ({holders})", issue_ids)
        else:
            counts.update({"events": 0, "impacts": 0, "attachments": 0, "issues": 0})
        if check_ids:
            holders = ",".join(["%s"] * len(check_ids))
            counts["checks"] = self.client.db_exec(
                f"DELETE FROM asset_safety_check WHERE check_id IN ({holders})", check_ids)
        else:
            counts["checks"] = 0
        if self.loans:
            holders = ",".join(["%s"] * len(self.loans))
            self.client.db_exec(
                f"UPDATE asset_device_occupancy SET occupancy_status='RELEASED', release_seq=occupancy_id, "
                f"released_at=NOW(), release_reason='P10 测试清理' "
                f"WHERE source_type='LOAN' AND source_id IN ({holders}) AND occupancy_status='ACTIVE'", self.loans)
            counts["loan_events"] = self.client.db_exec(
                f"DELETE FROM asset_loan_event WHERE loan_id IN ({holders})", self.loans) \
                if self._has_table("asset_loan_event") else 0
            counts["loans"] = self.client.db_exec(
                f"DELETE FROM asset_loan WHERE loan_id IN ({holders})", self.loans)
        if self.reservations:
            holders = ",".join(["%s"] * len(self.reservations))
            self.client.db_exec(
                f"UPDATE asset_device_occupancy SET occupancy_status='RELEASED', release_seq=occupancy_id, "
                f"released_at=NOW(), release_reason='P10 测试清理' "
                f"WHERE source_type='RESERVATION' AND source_id IN ({holders}) "
                f"AND occupancy_status='ACTIVE'", self.reservations)
            counts["reservations"] = self.client.db_exec(
                f"DELETE FROM asset_device_reservation WHERE reservation_id IN ({holders})", self.reservations)
        if self.orders:
            holders = ",".join(["%s"] * len(self.orders))
            self.client.db_exec(
                f"UPDATE asset_device_restriction SET active_marker=restriction_id, released_at=NOW(), "
                f"released_by='p10-cleanup', release_basis='P10 测试清理' "
                f"WHERE source_type='MAINTENANCE' AND source_id IN ({holders}) AND active_marker=0", self.orders)
            for table in ("asset_maintenance_record", "asset_maintenance_order"):
                if self._has_table(table):
                    counts[f"maint_{table}"] = self.client.db_exec(
                        f"DELETE FROM {table} WHERE order_id IN ({holders})", self.orders)
        # 夹具设备回到可验收的初始技术状态（只动本轮事件涉及的三台夹具）
        self._reset_devices()
        return counts

    def _has_table(self, name: str) -> bool:
        return bool(self.client.db_scalar(
            "SELECT COUNT(*) FROM information_schema.tables WHERE table_schema=DATABASE() AND table_name=%s",
            (name,)))

    def _reset_devices(self) -> None:
        ids = [dev["device_id"] for dev in self.devices.values()]
        if not ids:
            return
        holders = ",".join(["%s"] * len(ids))
        # 上一轮失败可能留下本套测试的维修工单与其限制：按**确定性谓词**（本文件的标识前缀）清掉，
        # 否则同一台夹具设备会被「已有未结维修工单」挡住，看起来像 P10 失败。
        self.client.db_exec(
            "UPDATE asset_device_restriction r JOIN asset_maintenance_order o ON o.order_id = r.source_id "
            "SET r.active_marker = r.restriction_id, r.released_at = NOW(), r.released_by = 'p10-cleanup', "
            "r.release_basis = 'P10 测试清理' "
            "WHERE r.source_type = 'MAINTENANCE' AND r.active_marker = 0 "
            "AND o.fault_description LIKE 'AI_AUTO_TEST_AREDESIGN_P10T%'")
        if self._has_table("asset_maintenance_record"):
            self.client.db_exec(
                "DELETE FROM asset_maintenance_record WHERE order_id IN ("
                "SELECT order_id FROM asset_maintenance_order "
                "WHERE fault_description LIKE 'AI_AUTO_TEST_AREDESIGN_P10T%')")
        self.client.db_exec(
            "DELETE FROM asset_maintenance_order WHERE fault_description LIKE 'AI_AUTO_TEST_AREDESIGN_P10T%'")
        # 本套测试的预约同样按标识清：先释放其占用，再删预约行（否则下一轮夹具会带着 ACTIVE 占用）
        self.client.db_exec(
            "UPDATE asset_device_occupancy o JOIN asset_device_reservation r "
            "ON r.reservation_id = o.source_id AND o.source_type = 'RESERVATION' "
            "SET o.occupancy_status = 'RELEASED', o.release_seq = o.occupancy_id, o.released_at = NOW(), "
            "o.release_reason = 'P10 测试清理' "
            "WHERE o.occupancy_status = 'ACTIVE' AND r.purpose LIKE 'AI_AUTO_TEST_AREDESIGN_P10T%'")
        self.client.db_exec(
            "DELETE FROM asset_device_reservation WHERE purpose LIKE 'AI_AUTO_TEST_AREDESIGN_P10T%'")
        self.client.db_exec(
            f"UPDATE asset_device_restriction SET active_marker=restriction_id, released_at=NOW(), "
            f"released_by='p10-cleanup', release_basis='P10 测试清理' "
            f"WHERE device_id IN ({holders}) AND source_type='SAFETY_ISSUE' AND active_marker=0", ids)
        self.client.db_exec(
            f"UPDATE asset_safety_issue SET status='CLOSED', paused='0', closed_at=NOW(), "
            f"close_remark='P10 测试清理' WHERE device_id IN ({holders}) "
            f"AND status NOT IN ('CLOSED','VOID')", ids)
        self.client.db_exec(
            f"UPDATE asset_device_hold SET active_marker=hold_id, released_at=NOW(), "
            f"release_basis='P10 测试清理' WHERE device_id IN ({holders}) AND active_marker=0", ids)
        self.client.db_exec(
            f"UPDATE asset_device SET service_status='READY', device_status='IN_USE' "
            f"WHERE device_id IN ({holders}) AND lifecycle_status='REGISTERED'", ids)

    # ---------------- 其它 ----------------
    def uid(self, alias: str) -> int:
        return int(self.client.user_id(self._username(alias)))

    def _username(self, alias: str) -> str:
        return self.client.runtime.creds(alias)[0]

    def key(self, suffix: str) -> str:
        return f"{self.run_key}-{suffix}-{secrets.token_hex(3)}"


def _high_item_index(fixture: SafetyFixture) -> int:
    items = _ok(*fixture.client.api_as(INSPECTOR, "GET", f"{SAFETY}/items"), "检查项模板")
    for index, item in enumerate(items):
        if str(item.get("severity")).upper() in ("HIGH", "CRITICAL"):
            return index
    raise AssertionError("检查项模板里没有 HIGH 等级项，无法构造严重隐患")


_HIGH_ITEM_INDEX = 0


@pytest.fixture()
def fx(client: SutClient) -> SafetyFixture:
    fixture = SafetyFixture(client)
    global _HIGH_ITEM_INDEX
    _HIGH_ITEM_INDEX = _high_item_index(fixture)
    fixture._reset_devices()
    yield fixture
    counts = fixture.cleanup()
    assert not fixture.client.db_read(
        "SELECT issue_id FROM asset_safety_issue WHERE description LIKE %s",
        (fixture.mark + "%",)), f"清理后仍有本轮隐患残留：{counts}"
    assert not fixture.restrictions("D01") and not fixture.restrictions("D02") \
        and not fixture.restrictions("D03"), f"清理后夹具设备仍有未结限制：{counts}"


# --------------------------------------------------------------------------- 用例


def test_normal_loop_closes_and_releases_only_its_restriction(fx: SafetyFixture) -> None:
    """正常闭环：登记→指派→整改→提交证据→独立复查通过→关闭；只释放本条安全限制。"""
    issue_id = fx.issue_from_check("D01")
    row = fx.issue_row(issue_id)
    assert row["status"] == "OPEN" and row["severity"] == "HIGH" and row["paused"] == "1"
    assert fx.device_row("D01")["service_status"] == "STOPPED", "严重隐患登记后设备应 STOPPED"
    restriction = fx.safety_restriction(issue_id)
    assert restriction and restriction["active_marker"] == 0
    assert restriction["restriction_code"].startswith("SAFETY_ISSUE_")

    detail = fx.detail(issue_id)
    assert detail["issue"]["paused"] is True
    assert "SAFETY_PAUSE" not in detail["allowedActions"], "已暂停时不应再出现暂停按钮"
    assert "SAFETY_VOID" not in detail["allowedActions"], "已暂停时不允许作废绕过"
    assert detail["nextOwner"]["action"] == "指派整改人与期限"
    assert detail["steps"][1]["state"] == "CURRENT"

    _ok(*fx.assign(issue_id, TECH), "指派整改人")
    assert fx.issue_row(issue_id)["status"] == "ASSIGNED"
    _ok(*fx.start(issue_id, TECH), "整改开工")
    assert fx.issue_row(issue_id)["status"] == "RECTIFYING"
    _ok(*fx.submit(issue_id, TECH), "提交整改")
    assert fx.issue_row(issue_id)["status"] == "WAIT_RECHECK"
    # 待复查时 nextOwner 是检查人员，不是整改人
    assert fx.detail(issue_id)["nextOwner"]["roleLabel"].startswith("安全检查员")

    result = _ok(*fx.recheck(issue_id, "PASS"), "复查通过")
    assert result["status"] == "CLOSED" and result["releasedRestriction"] is True
    assert result["serviceStatus"] == "READY", f"只此一条限制，复查通过后应恢复 READY：{result}"
    assert result["remainingRestrictions"] == []

    row = fx.issue_row(issue_id)
    assert row["status"] == "CLOSED" and row["paused"] == "0" and row["recheck_by"] == fx.uid(INSPECTOR)
    assert fx.safety_restriction(issue_id)["active_marker"] != 0, "安全限制应已解除"
    assert fx.device_row("D01")["service_status"] == "READY"
    assert fx.events(issue_id) == ["REGISTER", "PAUSE", "ASSIGN", "START", "SUBMIT", "RECHECK_PASS"]
    steps = fx.detail(issue_id)["steps"]
    assert [step["state"] for step in steps] == ["DONE"] * 6


def test_failed_recheck_returns_to_rectification(fx: SafetyFixture) -> None:
    """复查退回：REWORK + 返工次数 +1，安全限制继续有效；再次整改后可以正常关闭。"""
    issue_id = fx.issue_from_check("D01")
    _ok(*fx.assign(issue_id, TECH), "指派")
    _ok(*fx.start(issue_id, TECH), "开工")
    _ok(*fx.submit(issue_id, TECH), "提交整改")

    rejected = _ok(*fx.recheck(issue_id, "REJECT"), "复查退回")
    assert rejected["status"] == "REWORK" and rejected["releasedRestriction"] is False
    assert rejected["reworkCount"] == 1
    row = fx.issue_row(issue_id)
    assert row["status"] == "REWORK" and row["rework_count"] == 1
    assert row["paused"] == "1", "退回整改时安全暂停不能解除"
    assert fx.device_row("D01")["service_status"] == "STOPPED"
    assert fx.safety_restriction(issue_id)["active_marker"] == 0

    detail = fx.detail(issue_id)
    assert detail["nextOwner"]["userId"] == fx.uid(TECH)
    # 返工后下一步是整改人自己开工：动作按「当前被指派人」给，检查员看不到这个按钮
    assert "SAFETY_START" in fx.detail(issue_id, TECH)["allowedActions"]
    assert "SAFETY_START" not in detail["allowedActions"]

    _ok(*fx.start(issue_id, TECH), "返工开工")
    _ok(*fx.submit(issue_id, TECH, note=f"{fx.mark} 返工后复测达标",
                   evidence=f"{fx.mark} 返工复测数据已归档并复核"), "返工提交")
    final = _ok(*fx.recheck(issue_id, "PASS"), "返工后复查通过")
    assert final["status"] == "CLOSED" and final["releasedRestriction"] is True
    assert fx.issue_row(issue_id)["rework_count"] == 1
    actions = fx.events(issue_id)
    assert actions == ["REGISTER", "PAUSE", "ASSIGN", "START", "SUBMIT",
                       "RECHECK_REJECT", "START", "SUBMIT", "RECHECK_PASS"]


def test_rectifier_cannot_recheck_own_and_scope_is_object_level(fx: SafetyFixture) -> None:
    """整改人（含多角色账号）不能自复查；跨学院读/拍/指派一律按对象拒绝。"""
    # 多角色账号：既有 SAFETY_RECHECK 又有 SAFETY_RECTIFY，仍然不能复查自己的整改
    issue_id = fx.issue_from_check("D01")
    _ok(*fx.assign(issue_id, DUAL), "指派给多角色账号")
    _ok(*fx.start(issue_id, DUAL), "多角色账号开工")
    _ok(*fx.submit(issue_id, DUAL), "多角色账号提交整改")
    status, body = fx.recheck(issue_id, "PASS", alias=DUAL)
    assert status == 403 and _error_code(body) == SELF_REVIEW, \
        f"多角色账号复查自己的整改应 403 {SELF_REVIEW}，实际 {status} {_brief(body)}"
    assert fx.issue_row(issue_id)["status"] == "WAIT_RECHECK", "被拒绝的复查不能改状态"

    # 同岗位第二人不是被指派人：既不能读详情，也不能推进整改
    st, body = fx.client.api_as(TECH, "GET", f"{SAFETY}/issues/{issue_id}")
    _denied(st, body, (NOT_FOUND, FORBIDDEN), "非被指派的维修人员读隐患", http=(403, 404))

    # 跨学院：用一台机械学院（college=2）的在用设备登记 MEDIUM 隐患，不动它的技术状态
    foreign = fx.client.db_read(
        "SELECT d.device_id FROM asset_device d JOIN asset_lab l ON l.lab_id=d.lab_id "
        "WHERE l.college_id=2 AND d.del_flag='0' AND d.lifecycle_status='REGISTERED' "
        "ORDER BY d.device_id LIMIT 1")
    assert foreign, "没有可用于跨学院用例的设备"
    foreign_id = int(foreign[0]["device_id"])
    check_id = fx.create_check(foreign_id, note=f"{fx.mark} 跨学院检查")
    fx.record(check_id, failed_item_index=0, failed=False)
    finding = fx.finding(check_id, "MEDIUM", f"{fx.mark} 跨学院隐患")
    foreign_issue = int(finding["issueId"])

    st, body = fx.client.api_as(CLERK, "GET", f"{SAFETY}/issues/{foreign_issue}")
    _denied(st, body, (NOT_FOUND,), "本学院资产员读外院隐患", http=(404,))
    st, body = fx.client.api_as(CLERK, "GET", f"{SAFETY}/issues/{foreign_issue}/photos")
    _denied(st, body, (NOT_FOUND,), "本学院资产员读外院隐患照片", http=(404,))
    st, body = fx.assign(foreign_issue, TECH, alias=LAB_MANAGER)
    _denied(st, body, (NOT_FOUND,), "本学院负责人指派外院隐患", http=(404,))
    st, body = fx.client.api_as(CLERK, "POST", f"{SAFETY}/issues/{foreign_issue}/grading",
                                {"severity": "LOW", "reason": "越权降级", "version": 0})
    _denied(st, body, (NOT_FOUND, FORBIDDEN), "本学院资产员降级外院隐患", http=(403, 404))


def test_urgent_pause_blocks_new_use_without_fake_return(fx: SafetyFixture) -> None:
    """设备已借出时发现严重隐患：新预约/借出被拦，原借用与实物占用原样保留。"""
    loan_id = fx.borrowed("D02")
    reservation_id = fx.approved_reservation("D02")
    student_id = fx.uid(STUDENT)

    issue_id = fx.issue_from_check("D02")
    assert fx.device_row("D02")["service_status"] == "STOPPED"

    # 新预约 / 新借用被统一可用性拦住
    start = _now() + timedelta(days=3)
    st, body = fx.client.api_as(STUDENT, "POST", RESERVATIONS, {
        "deviceId": fx.device("D02")["device_id"],
        "purpose": f"{fx.mark} 暂停后预约",
        "startTime": _ts(start), "endTime": _ts(start + timedelta(hours=4)),
        "idempotencyKey": fx.key("rsv-blocked"),
    })
    _denied(st, body, (RESTRICTED,), "安全暂停后新预约", http=(409,))
    st, body = fx.client.api_as(STUDENT, "POST", LOANS, {
        "deviceId": fx.device("D02")["device_id"],
        "purpose": f"{fx.mark} 暂停后借用",
        "borrowTime": _ts(start), "expectedReturnTime": _ts(start + timedelta(days=1)),
        "idempotencyKey": fx.key("loan-blocked"),
    })
    _denied(st, body, (RESTRICTED,), "安全暂停后新借用", http=(409,))

    # 原借用关系一字未改：仍 BORROWED、没有归还时间、占用仍 ACTIVE
    loan = fx.client.db_read(
        "SELECT loan_status, actual_return_time FROM asset_loan WHERE loan_id=%s", (loan_id,))[0]
    assert loan["loan_status"] == "BORROWED" and loan["actual_return_time"] is None
    occupancy = fx.client.db_read(
        "SELECT occupancy_status, physical FROM asset_device_occupancy "
        "WHERE source_type='LOAN' AND source_id=%s", (loan_id,))
    assert occupancy and occupancy[0]["occupancy_status"] == "ACTIVE" and occupancy[0]["physical"] == 1

    # 受影响业务被登记，责任人指向借用人，状态快照就是当时的真实状态
    impacts = fx.impacts(issue_id)
    loans = [row for row in impacts if row["source_kind"] == "LOAN"]
    assert len(loans) == 1, f"应登记 1 条受影响借用，实际 {impacts}"
    assert loans[0]["source_id"] == loan_id and loans[0]["status_snapshot"] == "BORROWED"
    assert loans[0]["responsible_user_id"] == student_id
    assert loans[0]["handled_by"] is None, "处理责任需要人明确登记，不能自动结案"
    reservations = [row for row in impacts if row["source_kind"] == "RESERVATION"]
    assert len(reservations) == 1, f"暂停前已批准的预约也要登记为受影响业务：{impacts}"
    assert reservations[0]["source_id"] == reservation_id
    assert reservations[0]["status_snapshot"] == "APPROVED"
    assert reservations[0]["responsible_user_id"] == student_id

    # 处理责任登记：负责人确认「继续借用，归还时按安全检查单交接」
    _ok(*fx.client.api_as(LAB_MANAGER, "POST",
                          f"{SAFETY}/issues/{issue_id}/impacts/{loans[0]['impact_id']}/ack",
                          {"note": f"{fx.mark} 借用人继续使用至归还，归还时按安全单检查"}),
        "确认受影响借用的处理责任")
    acked = [row for row in fx.impacts(issue_id) if row["source_kind"] == "LOAN"][0]
    assert acked["handled_by"] == fx._username(LAB_MANAGER)

    # 关闭这条隐患也不能伪造归还：借用仍 BORROWED、占用仍 ACTIVE
    fx.close_out(issue_id)
    loan = fx.client.db_read(
        "SELECT loan_status, actual_return_time FROM asset_loan WHERE loan_id=%s", (loan_id,))[0]
    assert loan["loan_status"] == "BORROWED" and loan["actual_return_time"] is None, \
        "安全复查通过不能自动归还借用"
    occupancy = fx.client.db_read(
        "SELECT occupancy_status FROM asset_device_occupancy WHERE source_type='LOAN' AND source_id=%s",
        (loan_id,))
    assert occupancy[0]["occupancy_status"] == "ACTIVE", "安全复查通过不能释放实物占用"


def test_normal_resume_use_cannot_clear_safety_pause(fx: SafetyFixture) -> None:
    """P9 普通停用/恢复只释放自己的 hold；安全暂停仍在时设备不会回到可用。"""
    issue_id = fx.issue_from_check("D03")
    assert fx.device_row("D03")["service_status"] == "STOPPED"

    _ok(*fx.client.api_as(LAB_MANAGER, "POST", f"{DEVICES}/{fx.device('D03')['device_id']}/stop-use",
                          {"reason": f"{fx.mark} 普通停用", "idempotencyKey": fx.key("stop")}),
        "普通停用")
    holds = fx.client.db_read(
        "SELECT hold_id FROM asset_device_hold WHERE device_id=%s AND active_marker=0",
        (fx.device("D03")["device_id"],))
    assert holds, "普通停用没有落 hold 行"

    data = _ok(*fx.client.api_as(LAB_MANAGER, "POST", f"{DEVICES}/{fx.device('D03')['device_id']}/resume-use",
                                 {"holdId": holds[0]["hold_id"], "basis": f"{fx.mark} 普通恢复",
                                  "idempotencyKey": fx.key("resume")}),
               "普通恢复")
    assert data["serviceStatus"] == "STOPPED", "普通恢复不能解除安全暂停"
    remaining = [row for row in data["remainingRestrictions"] if row["sourceType"] == "SAFETY_ISSUE"]
    assert remaining, f"安全限制应仍在：{data['remainingRestrictions']}"
    assert fx.issue_row(issue_id)["paused"] == "1"
    assert fx.safety_restriction(issue_id, "D03")["active_marker"] == 0
    assert fx.device_row("D03")["service_status"] == "STOPPED"


def test_multiple_issues_release_independently(fx: SafetyFixture) -> None:
    """同设备两条严重隐患：关一条仍 STOPPED，两条都关才 READY。"""
    first = fx.issue_from_check("D01")
    second = fx.issue_from_check("D01")
    assert first != second
    active = fx.restrictions("D01")
    assert len(active) == 2, f"两台隐患各自一条限制，实际 {active}"

    fx.close_out(first)
    assert fx.device_row("D01")["service_status"] == "STOPPED", "另一条隐患的限制仍应生效"
    assert fx.issue_row(second)["paused"] == "1"
    still = fx.restrictions("D01")
    assert len(still) == 1 and still[0]["source_id"] == second

    fx.close_out(second)
    assert fx.device_row("D01")["service_status"] == "READY"
    assert fx.restrictions("D01") == []


def test_maintenance_restriction_survives_safety_recheck(fx: SafetyFixture) -> None:
    """维修限制与安全限制互不覆盖：安全复查通过不修好设备，维修验收也不会替代安全复查。"""
    order_id = fx.report_maintenance("D03")
    maintenance = [row for row in fx.restrictions("D03") if row["source_type"] == "MAINTENANCE"]
    assert maintenance, "报修后应有维修来源限制"
    before = fx.device_row("D03")["service_status"]
    assert before in ("FAULT", "STOPPED"), f"报修后技术状态应为故障类，实际 {before}"

    issue_id = fx.issue_from_check("D03")
    # 技术状态按优先级投影：有维修实物占用/故障时显示 FAULT，安全限制同时也在（两条来源并存）
    assert fx.device_row("D03")["service_status"] in ("FAULT", "STOPPED")
    safety_rows = [row for row in fx.restrictions("D03") if row["source_type"] == "SAFETY_ISSUE"]
    assert safety_rows, "安全暂停应留下自己的限制行"
    result = fx.close_out(issue_id)
    assert result["releasedRestriction"] is True
    still = [row for row in result["remainingRestrictions"] if row["sourceType"] == "MAINTENANCE"]
    assert still, f"安全复查不能清掉维修限制：{result['remainingRestrictions']}"
    assert not [row for row in fx.restrictions("D03") if row["source_type"] == "SAFETY_ISSUE"], \
        "安全复查只解除本条安全限制"
    after = fx.device_row("D03")["service_status"]
    assert after != "READY", "维修未验收，设备不应回到 READY"

    # 关联维修只做登记，不改维修状态
    detail = fx.detail(issue_id)
    assert detail["maintenance"] is None, "未关联前不应凭空出现维修单"

    # 收尾：撤回报修（PENDING 可撤销），让夹具设备回到可验收状态
    order_version = int(_ok(*fx.client.api_as(LAB_MANAGER, "GET", f"{MAINTENANCE}/orders/{order_id}"),
                                "维修工单详情")["version"])
    status, body = fx.client.api_as(LAB_MANAGER, "POST", f"{MAINTENANCE}/orders/{order_id}/cancel",
                                    {"reason": f"{fx.mark} 测试收尾撤回", "version": order_version})
    if status != 200:
        pytest.skip(f"报修撤回报 {status} {_brief(body)}：维修限制由清理脚本按标识释放")


def test_void_and_downgrade_cannot_bypass_pause(fx: SafetyFixture) -> None:
    """作废与降级都不能解禁：作废 409，降级保留限制，解禁只走复查通过。"""
    issue_id = fx.issue_from_check("D01")

    status, body = fx.client.api_as(INSPECTOR, "POST", f"{SAFETY}/issues/{issue_id}/grading",
                                    {"severity": "LOW", "reason": f"{fx.mark} 误判降级",
                                     "version": fx.version(issue_id)})
    graded = _ok(status, body, "降级")
    assert graded["severity"] == "LOW" and graded["paused"] is True
    assert graded["restrictionRetained"] is True, "降级必须保留已生效的安全暂停"
    assert fx.issue_row(issue_id)["paused"] == "1"
    assert fx.safety_restriction(issue_id)["active_marker"] == 0

    status, body = fx.client.api_as(INSPECTOR, "POST", f"{SAFETY}/issues/{issue_id}/void",
                                    {"reason": f"{fx.mark} 想直接作废", "version": fx.version(issue_id)})
    assert status == 409 and _error_code(body) == SAFETY_RESTRICTED, \
        f"有安全暂停时作废应 409 {SAFETY_RESTRICTED}，实际 {status} {_brief(body)}"
    assert fx.issue_row(issue_id)["status"] == "OPEN"

    # 设备台账编辑也不能改技术状态：服务端把 service_status 从 current 复制，请求值不生效
    device = fx.device("D01")
    status, body = fx.client.api_as(CLERK, "PUT", "/asset/device", {
        "deviceId": device["device_id"],
        "deviceName": f"{device['asset_code']} 安全整改闭环设备",
        "location": "AI-P10-FIX-01",
        "serviceStatus": "READY",
    })
    if status == 200 and isinstance(body, dict) and body.get("code") == 200:
        assert fx.device_row("D01")["service_status"] == "STOPPED", \
            "台账编辑不能把安全暂停改成 READY"
    assert fx.safety_restriction(issue_id)["active_marker"] == 0, "台账编辑不能释放安全限制"

    # 升级回 HIGH 不重复建限制
    status, body = fx.client.api_as(INSPECTOR, "POST", f"{SAFETY}/issues/{issue_id}/grading",
                                    {"severity": "HIGH", "reason": f"{fx.mark} 恢复严重等级",
                                     "version": fx.version(issue_id)})
    assert _ok(status, body, "升级")["paused"] is True
    assert len([row for row in fx.restrictions("D01") if row["source_id"] == issue_id]) == 1

    # 复查通过后限制解除，才能作废（这里直接关闭验证解禁规则）
    fx.close_out(issue_id)
    assert fx.device_row("D01")["service_status"] == "READY"


def test_photo_object_access_and_no_path_leak(fx: SafetyFixture) -> None:
    """照片按对象授权；响应里不出现磁盘路径；删除只给上传人或检查人员。"""
    issue_id = fx.issue_from_check("D01")
    _ok(*fx.assign(issue_id, TECH), "指派")
    _ok(*fx.start(issue_id, TECH), "开工")

    upload = _ok(*fx.photo_upload(issue_id, "RECTIFY", TECH), "整改人上传整改证据")
    assert "storagePath" not in upload and "storage_path" not in upload, \
        f"上传响应不能带磁盘路径：{upload}"
    attachment_id = int(upload["attachmentId"])
    assert upload["phase"] == "RECTIFY"

    photos = _ok(*fx.client.api_as(INSPECTOR, "GET", f"{SAFETY}/issues/{issue_id}/photos"), "检查人员列照片")
    assert photos and all("storagePath" not in row and "storage_path" not in row for row in photos)
    assert any(row["attachmentId"] == attachment_id for row in photos)

    # 同岗位第二人不是被指派人：读不到隐患，也就读不到照片
    st, body = fx.client.api_as(TECH1, "GET", f"{SAFETY}/issues/{issue_id}/photos")
    _denied(st, body, (NOT_FOUND, FORBIDDEN), "非被指派维修人员读照片", http=(403, 404))

    # 删除：非上传人且无复查权 → 403
    st, body = fx.client.api_as(TECH1, "DELETE", f"{SAFETY}/issues/{issue_id}/photos/{attachment_id}")
    _denied(st, body, (NOT_FOUND, FORBIDDEN), "他人删除照片", http=(403, 404))

    # 上传人本人可以删；检查人员也可以删
    _ok(*fx.client.api_as(TECH, "DELETE", f"{SAFETY}/issues/{issue_id}/photos/{attachment_id}"), "上传人删除照片")
    second = _ok(*fx.photo_upload(issue_id, "RECTIFY", TECH), "再传一张")
    _ok(*fx.client.api_as(INSPECTOR, "DELETE",
                          f"{SAFETY}/issues/{issue_id}/photos/{second['attachmentId']}"), "检查人员删除照片")


def test_batch_assign_is_all_or_nothing(fx: SafetyFixture) -> None:
    """批量指派逐条做对象级授权：混入外院隐患时整批拒绝，不产生半批写入。"""
    own = fx.issue_from_check("D01", severity="MEDIUM")
    own2 = fx.issue_from_check("D01", severity="MEDIUM")
    foreign = fx.client.db_read(
        "SELECT d.device_id FROM asset_device d JOIN asset_lab l ON l.lab_id=d.lab_id "
        "WHERE l.college_id=2 AND d.del_flag='0' AND d.lifecycle_status='REGISTERED' "
        "ORDER BY d.device_id LIMIT 1")[0]["device_id"]
    check_id = fx.create_check(int(foreign), note=f"{fx.mark} 批量越权检查")
    fx.record(check_id, failed_item_index=0, failed=False)
    foreign_issue = int(fx.finding(check_id, "MEDIUM", f"{fx.mark} 批量外院隐患")["issueId"])

    payload = {
        "issueIds": [own, own2, foreign_issue],
        "ownerUserId": fx.uid(TECH),
        "dueDate": (_now() + timedelta(days=5)).strftime("%Y-%m-%d"),
        "note": f"{fx.mark} 批量指派",
    }
    st, body = fx.client.api_as(LAB_MANAGER, "POST", f"{SAFETY}/issues/batch-assign", payload)
    _denied(st, body, (NOT_FOUND, FORBIDDEN), "批量指派混入外院隐患", http=(403, 404))
    assert fx.issue_row(own)["status"] == "OPEN", "整批失败时本批第一条都不能被改"
    assert fx.issue_row(own2)["status"] == "OPEN"
    assert fx.issue_row(foreign_issue)["status"] == "OPEN"

    _ok(*fx.client.api_as(LAB_MANAGER, "POST", f"{SAFETY}/issues/batch-assign",
                          {"issueIds": [own, own2], "ownerUserId": fx.uid(TECH),
                           "dueDate": (_now() + timedelta(days=5)).strftime("%Y-%m-%d"),
                           "note": f"{fx.mark} 批量指派"}),
        "同院批量指派")
    assert fx.issue_row(own)["status"] == "ASSIGNED" and fx.issue_row(own2)["status"] == "ASSIGNED"


def test_recheck_concurrency_and_idempotent_replay(fx: SafetyFixture) -> None:
    """并发复查只成功一次；同键重放返回原结果且不产生重复事件。"""
    issue_id = fx.issue_from_check("D01")
    _ok(*fx.assign(issue_id, TECH), "指派")
    _ok(*fx.start(issue_id, TECH), "开工")
    _ok(*fx.submit(issue_id, TECH), "提交整改")
    version = fx.version(issue_id)

    results: list[tuple[int, Any]] = []

    def run() -> None:
        results.append(fx.client.api_as(INSPECTOR, "POST", f"{SAFETY}/issues/{issue_id}/recheck",
                                       {"decision": "PASS", "basis": f"{fx.mark} 并发复查",
                                        "version": version}))

    threads = [threading.Thread(target=run) for _ in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    ok = [r for r in results if r[0] == 200 and isinstance(r[1], dict) and r[1].get("code") == 200]
    failed = [r for r in results if r not in ok]
    assert len(ok) == 1, f"并发复查只能成功一次，实际 {len(ok)} 次成功：{[(_b) for _s, _b in results][:2]}"
    assert failed and all(_error_code(body) == VERSION_CONFLICT for _status, body in failed), \
        f"其余应全部版本冲突：{[(_status, _error_code(body)) for _status, body in failed]}"
    assert fx.events(issue_id).count("RECHECK_PASS") == 1

    # 同键重放：返回原结果，不重复执行、不重复写事件
    issue2 = fx.issue_from_check("D01")
    _ok(*fx.assign(issue2, TECH), "指派 2")
    key = fx.key("pause-replay")
    first = _ok(*fx.client.api_as(INSPECTOR, "POST", f"{SAFETY}/issues/{issue2}/pause",
                                  {"reason": f"{fx.mark} 手工紧急暂停", "idempotencyKey": key}), "首次暂停")
    second = _ok(*fx.client.api_as(INSPECTOR, "POST", f"{SAFETY}/issues/{issue2}/pause",
                                   {"reason": f"{fx.mark} 手工紧急暂停", "idempotencyKey": key}), "同键重放")
    assert first["restrictionId"] == second["restrictionId"]
    assert fx.events(issue2).count("PAUSE") == 1, f"重放不能重复写暂停事件：{fx.events(issue2)}"


def test_rectifier_options_follow_assign_scope_and_capability(fx: SafetyFixture) -> None:
    """整改责任人候选：检查人员能选全校整改岗；实验室负责人只看到本学院整改岗，且必须有整改能力。"""
    inspector = _ok(*fx.client.api_as(INSPECTOR, "GET", "/asset/people/options",
                                      params={"purpose": "assignee"}), "检查人员整改候选人")
    ids = {int(row["userId"]) for row in inspector}
    assert fx.uid(TECH) in ids and fx.uid(LAB_MANAGER) in ids, f"校级检查人员应能看到整改岗：{inspector}"
    assert fx.uid(INSPECTOR) not in ids, "检查人员本身不做整改，不应出现在整改候选人里"

    scoped = _ok(*fx.client.api_as(LAB_MANAGER, "GET", "/asset/people/options",
                                   params={"purpose": "assignee"}), "负责人整改候选人")
    scoped_ids = {int(row["userId"]) for row in scoped}
    assert fx.uid(TECH) in scoped_ids, f"同院维修人员应在候选里：{scoped}"
    # technician01 属学院 2，夹具实验室属学院 1：跨院候选等于泄露人员，必须被裁掉
    assert fx.uid(TECH1) not in scoped_ids, f"跨院整改人不应出现在候选里：{scoped}"

    # 没有指派能力的岗位连候选都读不到（不是给空列表）
    st, body = fx.client.api_as(CLERK, "GET", "/asset/people/options", params={"purpose": "assignee"})
    _denied(st, body, (FORBIDDEN,), "学院资产员读整改候选人", http=(403,))
    st, body = fx.client.api_as(TECH, "GET", "/asset/people/options", params={"purpose": "assignee"})
    _denied(st, body, (FORBIDDEN,), "维修人员读整改候选人", http=(403,))

