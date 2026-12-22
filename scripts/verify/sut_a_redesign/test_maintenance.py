"""P6 验收：报修 / 费用审批 / 返工 / 保养任务 / 校准复核 + 按来源保留的使用限制。

对应 business-spec 验收 ID：A20（故障不丢失实物责任）、A21（维修执行与验收分离、费用可追溯）、
A22（保养/校准独立复核，过期不得使用）、A34（状态与约束真实）、A35（幂等/并发/越权）。

规则：
- 业务结论只来自真实接口；直接改库只用于「制造反例状态」（把有效期推到过去、制造并发）与确定性清理；
- 夹具全部带 ``AI_AUTO_TEST_AREDESIGN_<runKey>`` 标识，可用一条谓词清干净。
"""

from __future__ import annotations

import json
import secrets
import threading
from datetime import date, timedelta
from typing import Any

import pytest

from scripts.verify.sut_a_redesign.client import SutClient
from scripts.verify.sut_a_redesign.fixtures import EVIDENCE
from scripts.verify.sut_a_redesign.test_usage_loan import (  # noqa: F401  (helper 复用)
    COLLEGE_CLERK,
    LAB_MANAGER,
    STUDENT,
    TEACHER,
    _denied,
    _now,
    _ok,
    _ts,
)

pytestmark = pytest.mark.p6

ADMIN = "admin"
TECH1 = "technician01"
TECH2 = "technician02"
COLLEGE_APPROVER = "appr101"
SCHOOL_APPROVER = "schappr"
SCHOOL_CLERK = "schclerk"

RESTRICTED = "ASSET_RESTRICTED"
CAL_EXPIRED = "ASSET_CALIBRATION_EXPIRED"
OCCUPIED = "ASSET_OCCUPIED"
NOT_ASSIGNEE = "ASSET_NOT_ASSIGNEE"
SELF_REVIEW = "ASSET_SELF_REVIEW"
BUDGET_REQUIRED = "ASSET_BUDGET_REQUIRED"
STATE_CONFLICT = "ASSET_STATE_CONFLICT"
VERSION_CONFLICT = "ASSET_VERSION_CONFLICT"
SOURCE_DUPLICATE = "ASSET_SOURCE_DUPLICATE"


def _brief(body: Any, limit: int = 400) -> str:
    text = body if isinstance(body, str) else json.dumps(body, ensure_ascii=False, default=str)
    return text if len(text) <= limit else text[:limit] + "…"


def _day(value: date) -> str:
    return value.strftime("%Y-%m-%d")


class MaintFixture:
    """P6 夹具：专用设备 + 工单 + 计划 + 校准计划，全部走真实接口。"""

    def __init__(self, client: SutClient, run_key: str):
        self.client = client
        self.run_key = run_key
        self.nonce = secrets.token_hex(4).upper()
        self.mark = f"AI_AUTO_TEST_AREDESIGN_{run_key}"
        self._seq = 0
        self.device_ids: list[int] = []
        self.order_ids: list[int] = []
        self.plan_ids: list[int] = []
        self.cal_plan_ids: list[int] = []
        self.loan_ids: list[int] = []
        self.reservation_ids: list[int] = []

    # ---------------- 基础 ----------------
    def key(self, name: str) -> str:
        self._seq += 1
        return f"{self.run_key}-{self.nonce}-{name}-{self._seq}"

    def uid(self, alias: str) -> int:
        return int(self.client.user_id(self.client.runtime.creds(alias)[0]))

    def device(self, seq: int, open_scope: str = "UNIVERSITY", lab_id: int = 1) -> dict:
        code = f"{self.mark}_P6D{self.nonce}_{seq:02d}"
        status, body = self.client.api_as(SCHOOL_CLERK, "POST", "/asset/device/legacy-intake", {
            "assetCode": code,
            "deviceName": f"{code} P6 维修设备",
            "categoryId": 1,
            "labId": lab_id,
            "departmentId": 103,
            "location": "AI-P6-FIXTURE",
            "purchasePrice": 1000.00,
            "statusReason": "IN_STOCK",
            "sourceNote": f"{code} P6 夹具历史卡片",
            "remark": f"{self.mark} P6 夹具，可整批清理",
        })
        _ok(status, body, f"历史补录 P6 夹具设备 {code}")
        rows = self.client.db_read("SELECT device_id, lab_id FROM asset_device WHERE asset_code=%s", (code,))
        assert rows, f"夹具设备 {code} 未落库"
        device_id = int(rows[0]["device_id"])
        self.device_ids.append(device_id)
        if open_scope != "LAB":
            _ok(*self.client.api_as(LAB_MANAGER, "POST", f"/asset/availability/{device_id}/open-scope",
                                    {"openScope": open_scope, "note": f"{self.mark} 测试口径"}),
                f"设置夹具设备 {device_id} 开放范围 {open_scope}")
        return {"device_id": device_id, "asset_code": code, "open_scope": open_scope}

    # ---------------- 借用（P5 契约，用来验证「借出中报修」） ----------------
    def borrowed(self, device_id: int, days: int = 2) -> int:
        start = _now() + timedelta(hours=1)
        due = start + timedelta(days=days)
        status, body = self.client.api_as(STUDENT, "POST", "/asset/loans", {
            "deviceId": device_id, "purpose": "P6 借出报修",
            "borrowTime": _ts(start), "expectedReturnTime": _ts(due),
            "idempotencyKey": self.key("loan"),
        })
        loan_id = int(_ok(status, body, "创建借用")["loanId"])
        self.loan_ids.append(loan_id)
        version = int(_ok(*self.client.api_as(STUDENT, "GET", f"/asset/loans/{loan_id}"), "读借用")["version"])
        _ok(*self.client.api_as(LAB_MANAGER, "POST", f"/asset/loans/{loan_id}/approve",
                                {"decision": "APPROVE", "comment": "同意借用", "version": version,
                                 "idempotencyKey": self.key("loan-approve")}), "批准借用")
        version = int(_ok(*self.client.api_as(STUDENT, "GET", f"/asset/loans/{loan_id}"), "读借用")["version"])
        _ok(*self.client.api_as(COLLEGE_CLERK, "POST", f"/asset/loans/{loan_id}/handover",
                                {"recipientUserId": self.uid(STUDENT), "accessoryCheck": "齐全",
                                 "conditionNote": "外观正常", "version": version,
                                 "idempotencyKey": self.key("loan-handover")}), "经办交出")
        version = int(_ok(*self.client.api_as(STUDENT, "GET", f"/asset/loans/{loan_id}"), "读借用")["version"])
        _ok(*self.client.api_as(STUDENT, "POST", f"/asset/loans/{loan_id}/receive",
                                {"decision": "RECEIVE", "comment": "已收到", "version": version,
                                 "idempotencyKey": self.key("loan-receive")}), "借用人确认收到")
        return loan_id

    # ---------------- 报修 / 流程 ----------------
    def report(self, device_id: int, alias: str = TEACHER, desc: str | None = None) -> tuple[int, Any]:
        return self.client.api_as(alias, "POST", "/asset/maintenance/orders", {
            "deviceId": device_id,
            "faultLevel": "MEDIUM",
            "faultDescription": desc or f"{self.mark} 夹具故障 {self.nonce}",
            "contactNote": "内线 1234",
            "idempotencyKey": self.key("report"),
        })

    def order(self, device_id: int, alias: str = TEACHER) -> int:
        status, body = self.report(device_id, alias)
        data = _ok(status, body, "报修")
        order_id = int(data["orderId"])
        self.order_ids.append(order_id)
        return order_id

    def detail(self, order_id: int, alias: str = LAB_MANAGER) -> dict:
        return _ok(*self.client.api_as(alias, "GET", f"/asset/maintenance/orders/{order_id}"), "读工单详情")

    def version(self, order_id: int, alias: str = LAB_MANAGER) -> int:
        return int(self.detail(order_id, alias)["version"])

    def triage(self, order_id: int, estimated: float = 0, assignee: str | None = TECH1,
               physical: bool = True, mode: str = "INTERNAL") -> tuple[int, Any]:
        payload: dict[str, Any] = {
            "repairMode": mode, "diagnosis": "初诊：电源模块异常",
            "estimatedCost": estimated, "physicalHandover": physical,
            "planNote": "计划当日修复",
            "version": self.version(order_id), "idempotencyKey": self.key("triage"),
        }
        if assignee:
            payload["assigneeUserId"] = self.uid(assignee)
        return self.client.api_as(LAB_MANAGER, "POST",
                                  f"/asset/maintenance/orders/{order_id}/triage", payload)

    def decide_budget(self, order_id: int, alias: str, approve: bool = True,
                      comment: str = "费用合理") -> tuple[int, Any]:
        return self.client.api_as(alias, "POST", f"/asset/maintenance/orders/{order_id}/budget/decide", {
            "decision": "APPROVE" if approve else "REJECT",
            "comment": comment, "version": self.version(order_id),
            "idempotencyKey": self.key("budget"),
        })

    def start(self, order_id: int, alias: str = TECH1, physical: bool = True) -> tuple[int, Any]:
        return self.client.api_as(alias, "POST", f"/asset/maintenance/orders/{order_id}/start", {
            "physicalHandover": physical, "startNote": "开始维修",
            "version": self.version(order_id), "idempotencyKey": self.key("start"),
        })

    def complete(self, order_id: int, actual: float = 0, resolution: str = "REPAIRED") -> tuple[int, Any]:
        return self.client.api_as(TECH1, "POST",
                                  f"/asset/maintenance/orders/{order_id}/submit-completion", {
                                      "repairMeasures": "更换电源模块并复位",
                                      "partsUsed": "电源模块 x1", "laborHours": 2.5,
                                      "actualCost": actual, "resolution": resolution,
                                      "evidenceNote": "维修照片 IMG-0001",
                                      "version": self.version(order_id),
                                      "idempotencyKey": self.key("complete"),
                                  })

    def accept(self, order_id: int, decision: str = "PASS", alias: str = LAB_MANAGER,
               comment: str = "验收通过") -> tuple[int, Any]:
        return self.client.api_as(alias, "POST", f"/asset/maintenance/orders/{order_id}/accept", {
            "decision": decision, "comment": comment,
            "version": self.version(order_id), "idempotencyKey": self.key("accept"),
        })

    def run_to_acceptance(self, device_id: int, estimated: float = 0, actual: float = 0,
                          physical: bool = True, resolution: str = "REPAIRED") -> int:
        order_id = self.order(device_id)
        _ok(*self.triage(order_id, estimated=estimated), "初诊")
        if estimated > 0:
            _ok(*self.decide_budget(order_id, COLLEGE_APPROVER), "学院费用批准")
            if estimated >= 100000:
                _ok(*self.decide_budget(order_id, SCHOOL_APPROVER), "学校费用批准")
        _ok(*self.start(order_id, physical=physical), "开始维修")
        _ok(*self.complete(order_id, actual=actual, resolution=resolution), "提交完成")
        return order_id

    # ---------------- 保养 / 校准 ----------------
    def care_plan(self, device_id: int, assignee: str = TECH1, cycle: int = 30,
                  due: str | None = None) -> int:
        status, body = self.client.api_as(LAB_MANAGER, "POST", "/asset/maintenance-plans", {
            "deviceId": device_id,
            "planName": f"{self.mark} 夹具保养 {self.nonce}",
            "cycleDays": cycle,
            "nextDueDate": due or _day(date.today() + timedelta(days=1)),
            "assigneeUserId": self.uid(assignee),
        })
        _ok(status, body, "创建保养计划")
        plan_id = int(self.client.db_scalar(
            "SELECT MAX(plan_id) FROM asset_maintenance_plan WHERE device_id=%s", (device_id,)))
        self.plan_ids.append(plan_id)
        return plan_id

    def generate_task(self, plan_id: int) -> tuple[int, Any]:
        return self.client.api_as(LAB_MANAGER, "POST", f"/asset/maintenance-plans/{plan_id}/tasks", {
            "idempotencyKey": self.key("gen-task"),
        })

    def alias_user_id(self, alias: str) -> int:
        username, _ = self.client.runtime.creds(alias)
        return int(self.client.db_scalar("SELECT user_id FROM sys_user WHERE user_name=%s", (username,)))

    def assign_cal(self, plan_id: int, alias: str = TECH1) -> None:
        """指派校准执行技师——A21 的任务指派模型：没有被指派的人连计划都读不到。"""
        status, body = self.client.api_as(
            LAB_MANAGER, "POST", f"/asset/calibrations/{plan_id}/assignee",
            {"assigneeUserId": self.alias_user_id(alias)})
        _ok(status, body, "指派校准执行技师")

    def cal_plan(self, device_id: int, cycle: int = 365, block: bool = True,
                 assignee: str | None = TECH1) -> int:
        status, body = self.client.api_as(LAB_MANAGER, "POST", "/asset/calibrations", {
            "deviceId": device_id,
            "calibrationType": "EXTERNAL",
            "organization": f"{self.mark} 计量院",
            "cycleDays": cycle,
            "nextDueDate": _day(date.today() + timedelta(days=cycle)),
            "blockOnExpire": block,
        })
        _ok(status, body, "创建校准计划")
        plan_id = int(self.client.db_scalar(
            "SELECT MAX(plan_id) FROM asset_calibration_plan WHERE device_id=%s", (device_id,)))
        self.cal_plan_ids.append(plan_id)
        if assignee:
            # 建计划的人只管计划；执行必须是「当前被指派人」，夹具也照这条规则走
            self.assign_cal(plan_id, assignee)
        return plan_id

    def cal_record(self, plan_id: int, result: str = "PASS", valid_until: date | None = None,
                   cert: str | None = None) -> tuple[int, Any]:
        payload: dict[str, Any] = {
            "calibratedAt": _ts(_now()),
            "result": result,
            "certificateNo": cert or f"CERT-{self.nonce}-{self._seq}",
            "organization": f"{self.mark} 计量院",
            "cost": 800.00,
            "remark": "P6 夹具校准",
            "idempotencyKey": self.key("cal-record"),
        }
        if valid_until is not None:
            payload["validUntil"] = _day(valid_until)
        # 校准执行由具备 CALIBRATION_EXECUTE 的维修/校准人员做；复核另找实验室负责人（职责分离）
        return self.client.api_as(TECH1, "POST", f"/asset/calibrations/{plan_id}/records", payload)

    # ---------------- 证据状态 ----------------
    def device_row(self, device_id: int) -> dict:
        rows = self.client.db_read(
            "SELECT device_id, device_status, lifecycle_status, service_status, custody_status, "
            "calibration_required, calibration_valid_until FROM asset_device WHERE device_id=%s",
            (device_id,))
        assert rows, f"设备 {device_id} 不存在"
        return rows[0]

    def restrictions(self, device_id: int) -> list[dict]:
        return self.client.db_read(
            "SELECT restriction_id, source_type, source_id, restriction_code, reason "
            "FROM asset_device_restriction WHERE device_id=%s AND active_marker=0 ORDER BY restriction_id",
            (device_id,))

    def order_row(self, order_id: int) -> dict:
        rows = self.client.db_read(
            "SELECT order_id, device_id, maintenance_status, budget_status, estimated_cost, approved_cost, "
            "assigned_user_id, acceptance_by_user_id, acceptance_round, rework_count, resolution, "
            "restriction_id, version FROM asset_maintenance_order WHERE order_id=%s", (order_id,))
        assert rows, f"工单 {order_id} 不存在"
        return rows[0]

    def task_row(self, task_id: int) -> dict:
        rows = self.client.db_read(
            "SELECT task_id, plan_id, device_id, due_date, status, assignee_user_id, review_round, version "
            "FROM asset_maintenance_task WHERE task_id=%s", (task_id,))
        assert rows, f"任务 {task_id} 不存在"
        return rows[0]

    def cal_record_row(self, record_id: int) -> dict:
        rows = self.client.db_read(
            "SELECT record_id, plan_id, device_id, result, conclusion, review_status, valid_until, version "
            "FROM asset_calibration_record WHERE record_id=%s", (record_id,))
        assert rows, f"校准记录 {record_id} 不存在"
        return rows[0]

    # ---------------- 清理 ----------------
    def evidence(self, extra: dict | None = None) -> Any:
        EVIDENCE.mkdir(parents=True, exist_ok=True)
        path = EVIDENCE / f"p6-fixtures-{self.run_key}.json"
        payload = {
            "runKey": self.run_key,
            "devices": self.device_ids,
            "orders": self.order_ids,
            "plans": self.plan_ids,
            "calibrationPlans": self.cal_plan_ids,
            "loans": self.loan_ids,
        }
        if extra:
            payload.update(extra)
        path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
        return path

    def cleanup(self) -> dict:
        counts: dict[str, int] = {}
        ids = self.device_ids
        if not ids:
            return {"remaining_devices": 0}
        holders = ",".join(["%s"] * len(ids))
        counts["task_review"] = self.client.db_exec(
            f"DELETE FROM asset_maintenance_task_review WHERE task_id IN "
            f"(SELECT task_id FROM asset_maintenance_task WHERE device_id IN ({holders}))", ids)
        counts["task"] = self.client.db_exec(
            f"DELETE FROM asset_maintenance_task WHERE device_id IN ({holders})", ids)
        counts["budget"] = self.client.db_exec(
            f"DELETE FROM asset_maintenance_budget_version WHERE order_id IN "
            f"(SELECT order_id FROM asset_maintenance_order WHERE device_id IN ({holders}))", ids)
        counts["record"] = self.client.db_exec(
            f"DELETE FROM asset_maintenance_record WHERE order_id IN "
            f"(SELECT order_id FROM asset_maintenance_order WHERE device_id IN ({holders}))", ids)
        counts["execution"] = self.client.db_exec(
            f"DELETE FROM asset_maintenance_execution WHERE device_id IN ({holders})", ids)
        counts["order"] = self.client.db_exec(
            f"DELETE FROM asset_maintenance_order WHERE device_id IN ({holders})", ids)
        counts["plan"] = self.client.db_exec(
            f"DELETE FROM asset_maintenance_plan WHERE device_id IN ({holders})", ids)
        counts["cal_record"] = self.client.db_exec(
            f"DELETE FROM asset_calibration_record WHERE device_id IN ({holders})", ids)
        counts["cal_plan"] = self.client.db_exec(
            f"DELETE FROM asset_calibration_plan WHERE device_id IN ({holders})", ids)
        counts["restriction"] = self.client.db_exec(
            f"DELETE FROM asset_device_restriction WHERE device_id IN ({holders})", ids)
        counts["occupancy"] = self.client.db_exec(
            f"DELETE FROM asset_device_occupancy WHERE device_id IN ({holders})", ids)
        counts["loan_event"] = self.client.db_exec(
            f"DELETE FROM asset_use_event WHERE biz_type='LOAN' AND biz_id IN "
            f"(SELECT loan_id FROM asset_loan WHERE device_id IN ({holders}))", ids)
        counts["loan_inspection"] = self.client.db_exec(
            f"DELETE FROM asset_loan_return_inspection WHERE loan_id IN "
            f"(SELECT loan_id FROM asset_loan WHERE device_id IN ({holders}))", ids)
        counts["loan_handover"] = self.client.db_exec(
            f"DELETE FROM asset_loan_handover WHERE loan_id IN "
            f"(SELECT loan_id FROM asset_loan WHERE device_id IN ({holders}))", ids)
        counts["loan"] = self.client.db_exec(
            f"DELETE FROM asset_loan WHERE device_id IN ({holders})", ids)
        counts["device"] = self.client.db_exec(
            "DELETE FROM asset_device WHERE asset_code LIKE %s", (self.mark + "_P6D%",))
        counts["remaining_devices"] = int(self.client.db_scalar(
            "SELECT COUNT(*) FROM asset_device WHERE asset_code LIKE %s", (self.mark + "_P6D%",)) or 0)
        return counts


@pytest.fixture()
def mx(client: SutClient, run_key: str):
    fixture = MaintFixture(client, run_key)
    try:
        yield fixture
    finally:
        counts = fixture.cleanup()
        assert counts.get("remaining_devices", 0) == 0, f"P6 夹具清理不干净：{counts}"


# --------------------------------------------------------------------------- 报修

def test_borrowed_device_can_report_fault_without_losing_custody(mx: MaintFixture) -> None:
    """A20：借出中设备可报修；报修不结束借用、不释放占用、不伪造归还。"""
    device = mx.device(41)
    loan_id = mx.borrowed(device["device_id"])
    loan_before = mx.client.db_read(
        "SELECT loan_status, expected_return_time FROM asset_loan WHERE loan_id=%s", (loan_id,))[0]
    assert loan_before["loan_status"] == "BORROWED"

    status, body = mx.report(device["device_id"], alias=STUDENT,
                             desc=f"{mx.mark} 借用中发现无法开机 {mx.nonce}")
    data = _ok(status, body, "借用人报修")
    order_id = int(data["orderId"])
    mx.order_ids.append(order_id)
    assert int(data["custodyHolderUserId"]) == mx.uid(STUDENT), "报修必须记录实物当前在借用人手上"

    loan_after = mx.client.db_read(
        "SELECT loan_status, expected_return_time FROM asset_loan WHERE loan_id=%s", (loan_id,))[0]
    assert loan_after["loan_status"] == "BORROWED", "报修不得结束借用"
    assert loan_after["expected_return_time"] == loan_before["expected_return_time"]
    active = mx.client.db_read(
        "SELECT source_type FROM asset_device_occupancy WHERE device_id=%s AND occupancy_status='ACTIVE' "
        "AND release_seq=0", (device["device_id"],))
    assert [r["source_type"] for r in active] == ["LOAN"], f"报修不得释放/新增占用，实际 {active}"

    restrictions = mx.restrictions(device["device_id"])
    assert len(restrictions) == 1 and restrictions[0]["restriction_code"] == "FAULT_REPORTED"
    assert mx.device_row(device["device_id"])["service_status"] in ("FAULT", "MAINTENANCE")

    # 报修后新预约/新借用被拦（设备坏了）
    status, body = mx.client.api_as(STUDENT, "POST", "/asset/reservations", {
        "deviceId": device["device_id"], "purpose": "坏设备也想约",
        "startTime": _ts(_now() + timedelta(days=30)), "endTime": _ts(_now() + timedelta(days=31)),
        "idempotencyKey": mx.key("rsv-after-fault"),
    })
    _denied(status, body, (RESTRICTED, STATE_CONFLICT), "故障设备新预约")

    # 同一设备重复报修：409 且给出现有单号
    status, body = mx.report(device["device_id"], alias=TEACHER,
                             desc=f"{mx.mark} 重复报修 {mx.nonce}")
    _denied(status, body, (SOURCE_DUPLICATE,), "同设备重复报修")


def test_assigned_technician_only(mx: MaintFixture) -> None:
    """A21：维修执行只能由当前被指派人做，知道工单 ID 不行；管理岗也不能代为开工。"""
    device = mx.device(42)
    order_id = mx.order(device["device_id"])
    _ok(*mx.triage(order_id, estimated=0, assignee=TECH1), "初诊并指派")

    status, body = mx.start(order_id, alias=TECH2)
    _denied(status, body, (NOT_ASSIGNEE, "ASSET_FORBIDDEN"), "非指派人开始维修")
    status, body = mx.start(order_id, alias=LAB_MANAGER)
    _denied(status, body, (NOT_ASSIGNEE, "ASSET_FORBIDDEN"), "实验室负责人代替执行人开工")
    assert mx.order_row(order_id)["maintenance_status"] == "ASSIGNED", "被拒绝的开工不得改状态"

    status, body = mx.start(order_id, alias=TECH1)
    _ok(status, body, "指派人开始维修")
    assert mx.order_row(order_id)["maintenance_status"] == "IN_PROGRESS"


def test_executor_cannot_accept_own_repair(mx: MaintFixture) -> None:
    """A21：执行与验收分离 —— 执行人不能给自己做验收结论。"""
    device = mx.device(43)
    order_id = mx.run_to_acceptance(device["device_id"])
    status, body = mx.accept(order_id, decision="PASS", alias=TECH1)
    _denied(status, body, (SELF_REVIEW, "ASSET_FORBIDDEN"), "执行人自验收")
    assert mx.order_row(order_id)["maintenance_status"] == "WAIT_ACCEPTANCE"


def test_failed_acceptance_returns_to_rework(mx: MaintFixture) -> None:
    """A21：验收不合格退回返工，限制不解除；返工后再验收通过才恢复可用。"""
    device = mx.device(44)
    order_id = mx.run_to_acceptance(device["device_id"])

    status, body = mx.accept(order_id, decision="REWORK", comment="更换件型号不符")
    data = _ok(status, body, "验收退回返工")
    assert data["restrictionReleased"] is False
    row = mx.order_row(order_id)
    assert row["maintenance_status"] == "REWORK" and row["rework_count"] == 1
    assert mx.restrictions(device["device_id"]), "返工期间故障限制必须保留"
    assert mx.device_row(device["device_id"])["service_status"] in ("FAULT", "MAINTENANCE")

    _ok(*mx.start(order_id, alias=TECH1), "返工重新开工")
    _ok(*mx.complete(order_id, resolution="REPAIRED"), "返工后再次提交")
    data = _ok(*mx.accept(order_id, decision="PASS", comment="复验通过"), "复验通过")
    assert data["restrictionReleased"] is True
    row = mx.order_row(order_id)
    assert row["maintenance_status"] == "COMPLETED" and row["acceptance_round"] == 2
    assert mx.restrictions(device["device_id"]) == [], "验收通过后本次维修限制应解除"
    assert mx.device_row(device["device_id"])["service_status"] == "READY"


def test_paid_repair_requires_budget_approval_and_delta_change(mx: MaintFixture) -> None:
    """A21：有费用必须先批准；实际超批准额必须先走费用变更重批，不能完工后随手写数。"""
    device = mx.device(45)
    order_id = mx.order(device["device_id"])
    _ok(*mx.triage(order_id, estimated=5000), "初诊并提交费用")
    row = mx.order_row(order_id)
    assert row["maintenance_status"] == "WAIT_BUDGET" and row["budget_status"] == "WAIT_APPROVAL"

    status, body = mx.start(order_id, alias=TECH1)
    _denied(status, body, (BUDGET_REQUIRED, STATE_CONFLICT), "费用未批准就开工")

    _ok(*mx.decide_budget(order_id, COLLEGE_APPROVER), "学院费用批准")
    assert mx.order_row(order_id)["budget_status"] == "APPROVED"
    _ok(*mx.start(order_id, alias=TECH1), "批准后开工")

    status, body = mx.complete(order_id, actual=8000)
    _denied(status, body, (BUDGET_REQUIRED,), "实际费用超批准额却直接提交")

    status, body = mx.client.api_as(LAB_MANAGER, "POST",
                                    f"/asset/maintenance/orders/{order_id}/budget/change", {
                                        "estimatedCost": 8000, "reason": "拆检发现需更换主板",
                                        "version": mx.version(order_id),
                                        "idempotencyKey": mx.key("budget-change"),
                                    })
    _ok(status, body, "费用变更重新报批")
    row = mx.order_row(order_id)
    assert row["budget_status"] == "WAIT_APPROVAL"
    _ok(*mx.decide_budget(order_id, COLLEGE_APPROVER, comment="变更后同意"), "变更后批准")
    _ok(*mx.complete(order_id, actual=8000), "批准额内再次提交")
    versions = mx.client.db_read(
        "SELECT version_no, status, approved_cost FROM asset_maintenance_budget_version "
        "WHERE order_id=%s ORDER BY version_no", (order_id,))
    assert [int(v["version_no"]) for v in versions] == [1, 2], f"费用版本必须逐次留档，实际 {versions}"
    assert versions[0]["status"] == "SUPERSEDED", "旧费用版本应被置为 SUPERSEDED"


def test_in_progress_budget_change_stays_actionable(mx: MaintFixture) -> None:
    """A21b：已开工追加费用后，审批人在页面上必须还有入口（BUDGET_DECIDE），否则只能绕到接口。

    回归点：`decorate()` 曾只在 WAIT_BUDGET 状态下发 BUDGET_DECIDE，而 changeBudget() 允许
    「已开工的工单停在 IN_PROGRESS、budget_status 回到 WAIT_APPROVAL」——两者不一致时，
    这张单子合法但没有页面入口（列表和详情都没有「费用审批」按钮）。
    """
    device = mx.device(46)
    order_id = mx.order(device["device_id"])
    _ok(*mx.triage(order_id, estimated=5000), "初诊并提交费用")
    _ok(*mx.decide_budget(order_id, COLLEGE_APPROVER), "学院费用批准")
    _ok(*mx.start(order_id, alias=TECH1), "批准后开工")
    assert mx.order_row(order_id)["maintenance_status"] == "IN_PROGRESS"

    status, body = mx.client.api_as(LAB_MANAGER, "POST",
                                    f"/asset/maintenance/orders/{order_id}/budget/change", {
                                        "estimatedCost": 9000, "reason": "拆检发现主板也要换",
                                        "version": mx.version(order_id),
                                        "idempotencyKey": mx.key("budget-change-in-progress"),
                                    })
    _ok(status, body, "开工后追加费用")
    row = mx.order_row(order_id)
    assert row["maintenance_status"] == "IN_PROGRESS", "开工后的费用变更不应把工单踢回等费用"
    assert row["budget_status"] == "WAIT_APPROVAL"

    detail = mx.detail(order_id, COLLEGE_APPROVER)
    assert "BUDGET_DECIDE" in (detail.get("allowedActions") or []), (
        f"已开工且有待批费用时审批人必须能审批，实际 {detail.get('allowedActions')}")
    list_rows = mx.client.api_as(COLLEGE_APPROVER, "GET", "/asset/maintenance/orders",
                                 params={"pageNum": 1, "pageSize": 20})[1].get("rows") or []
    target = [r for r in list_rows if int(r["orderId"]) == order_id]
    assert target and "BUDGET_DECIDE" in (target[0].get("allowedActions") or []), (
        "列表行也必须给出费用审批入口")

    _ok(*mx.decide_budget(order_id, COLLEGE_APPROVER, comment="追加费用同意"), "开工后审批通过")
    row = mx.order_row(order_id)
    assert row["budget_status"] == "APPROVED" and row["maintenance_status"] == "IN_PROGRESS"
    _ok(*mx.complete(order_id, actual=9000), "按新批准额提交完成")


def test_budget_threshold_requires_school_approval(mx: MaintFixture) -> None:
    """A21：预计费用达到 100000 元必须加校级批准，学院批准不足以开工。"""
    device = mx.device(46)
    order_id = mx.order(device["device_id"])
    _ok(*mx.triage(order_id, estimated=120000), "初诊并提交大额费用")
    _ok(*mx.decide_budget(order_id, COLLEGE_APPROVER), "学院批准")
    row = mx.order_row(order_id)
    assert row["budget_status"] == "WAIT_APPROVAL", "校级未批不能算批准"

    status, body = mx.start(order_id, alias=TECH1)
    _denied(status, body, (BUDGET_REQUIRED, STATE_CONFLICT), "只有学院批准时开工")

    _ok(*mx.decide_budget(order_id, SCHOOL_APPROVER), "校级批准")
    assert mx.order_row(order_id)["budget_status"] == "APPROVED"
    _ok(*mx.start(order_id, alias=TECH1), "两级批准后开工")


def test_unrepairable_only_proposes_disposal(mx: MaintFixture) -> None:
    """A21：无法修复只能形成处置建议，不得直接改资产生命周期。"""
    device = mx.device(47)
    order_id = mx.run_to_acceptance(device["device_id"], resolution="UNREPAIRABLE")
    data = _ok(*mx.accept(order_id, decision="PASS", comment="确认无法修复"), "验收确认无法修复")
    assert data["restrictionReleased"] is False
    row = mx.order_row(order_id)
    assert row["maintenance_status"] == "UNREPAIRABLE"
    device_row = mx.device_row(device["device_id"])
    assert device_row["lifecycle_status"] == "REGISTERED", "不得直接改成报废/处置中"
    codes = [r["restriction_code"] for r in mx.restrictions(device["device_id"])]
    assert "REPAIR_FAILED" in codes, f"无法修复必须留下使用限制，实际 {codes}"

    status, body = mx.client.api_as(LAB_MANAGER, "POST",
                                    f"/asset/maintenance/orders/{order_id}/propose-disposal", {
                                        "reason": "主板烧毁，建议报废处置",
                                        "version": mx.version(order_id),
                                        "idempotencyKey": mx.key("disposal"),
                                    })
    _ok(status, body, "提出处置建议")
    row = mx.order_row(order_id)
    assert row["maintenance_status"] == "UNREPAIRABLE", "处置建议不改变工单终态"
    assert mx.device_row(device["device_id"])["lifecycle_status"] == "REGISTERED"


# --------------------------------------------------------------------------- 限制来源隔离

def test_completion_releases_only_its_own_restriction(mx: MaintFixture) -> None:
    """A22：维修验收只解除「本次维修」造成的限制，不能顺带清掉校准阻断。"""
    device = mx.device(48)
    plan_id = mx.cal_plan(device["device_id"], cycle=365)
    status, body = mx.cal_record(plan_id, result="FAIL")
    record_id = int(_ok(status, body, "提交不合格校准记录")["recordId"])
    _ok(*mx.client.api_as(LAB_MANAGER, "POST", f"/asset/calibrations/records/{record_id}/review", {
        "decision": "APPROVE", "comment": "确认不合格", "version": 0,
        "idempotencyKey": mx.key("cal-review"),
    }), "校准复核确认不合格")
    assert mx.device_row(device["device_id"])["service_status"] == "STOPPED"

    order_id = mx.run_to_acceptance(device["device_id"])
    data = _ok(*mx.accept(order_id, decision="PASS"), "维修验收通过")
    assert data["restrictionReleased"] is True
    assert data["serviceStatus"] == "STOPPED", "校准阻断仍在，设备不能回到 READY"
    codes = [r["restriction_code"] for r in mx.restrictions(device["device_id"])]
    assert "CALIBRATION_FAILED" in codes and "FAULT_REPORTED" not in codes, f"实际限制 {codes}"

    status, body = mx.client.api_as(STUDENT, "POST", "/asset/reservations", {
        "deviceId": device["device_id"], "purpose": "校准不合格还想约",
        "startTime": _ts(_now() + timedelta(days=10)), "endTime": _ts(_now() + timedelta(days=11)),
        "idempotencyKey": mx.key("rsv-cal"),
    })
    _denied(status, body, (RESTRICTED, CAL_EXPIRED, STATE_CONFLICT), "校准不合格设备新预约")


def test_expired_calibration_blocks_new_use(mx: MaintFixture) -> None:
    """A22：必须校准的设备，过期即停新预约/借出；复核通过的记录解除阻断。"""
    device = mx.device(49)
    plan_id = mx.cal_plan(device["device_id"], cycle=30)
    assert mx.device_row(device["device_id"])["calibration_required"] == 1

    # 初次还没有任何复核通过的记录 → 直接阻断
    status, body = mx.client.api_as(STUDENT, "POST", "/asset/reservations", {
        "deviceId": device["device_id"], "purpose": "从未校准",
        "startTime": _ts(_now() + timedelta(days=3)), "endTime": _ts(_now() + timedelta(days=4)),
        "idempotencyKey": mx.key("rsv-never"),
    })
    _denied(status, body, (CAL_EXPIRED, RESTRICTED, STATE_CONFLICT), "未校准时预约")

    # 合格记录 + 复核通过（有效期内）→ 放行
    status, body = mx.cal_record(plan_id, result="PASS",
                                 valid_until=date.today() + timedelta(days=200))
    record_id = int(_ok(status, body, "提交合格校准记录")["recordId"])
    _ok(*mx.client.api_as(LAB_MANAGER, "POST", f"/asset/calibrations/records/{record_id}/review", {
        "decision": "APPROVE", "comment": "复核通过", "version": 0,
        "idempotencyKey": mx.key("cal-review-pass"),
    }), "校准复核通过")
    row = mx.device_row(device["device_id"])
    assert row["service_status"] == "READY"
    assert row["calibration_valid_until"] is not None
    status, body = mx.client.api_as(STUDENT, "POST", "/asset/reservations", {
        "deviceId": device["device_id"], "purpose": "校准有效期内",
        "startTime": _ts(_now() + timedelta(days=3)), "endTime": _ts(_now() + timedelta(days=4)),
        "idempotencyKey": mx.key("rsv-ok"),
    })
    _ok(status, body, "校准有效期内预约")

    # 把有效期推到过去，制造过期（业务结论仍由接口给出）
    mx.client.db_exec("UPDATE asset_device SET calibration_valid_until=%s WHERE device_id=%s",
                      (_day(date.today() - timedelta(days=1)), device["device_id"]))
    status, body = mx.start_usage_attempt(device["device_id"])
    _denied(status, body, (CAL_EXPIRED, RESTRICTED, STATE_CONFLICT), "校准过期后开始使用")


# --------------------------------------------------------------------------- 保养

def test_care_plan_generates_single_task_per_cycle(mx: MaintFixture) -> None:
    """A22：计划 → 任务（同周期唯一）→ 执行 → 独立复核；只有复核 PASS 才推动下次到期日。"""
    device = mx.device(50)
    due = _day(date.today() + timedelta(days=1))
    plan_id = mx.care_plan(device["device_id"], cycle=30, due=due)

    first = _ok(*mx.generate_task(plan_id), "首次生成任务")
    assert first["existing"] is False
    second = _ok(*mx.generate_task(plan_id), "重复生成任务")
    assert second["existing"] is True and int(second["taskId"]) == int(first["taskId"]), \
        "同一周期重复生成必须复用原任务"
    count = int(mx.client.db_scalar(
        "SELECT COUNT(*) FROM asset_maintenance_task WHERE plan_id=%s AND due_date=%s", (plan_id, due)))
    assert count == 1, f"同一周期只能有一条任务，实际 {count}"

    task_id = int(first["taskId"])
    status, body = mx.client.api_as(TECH2, "POST", f"/asset/maintenance-tasks/{task_id}/start",
                                    {"version": mx.task_row(task_id)["version"],
                                     "idempotencyKey": mx.key("care-start-other")})
    _denied(status, body, (NOT_ASSIGNEE, "ASSET_FORBIDDEN"), "非指派人开始保养")

    _ok(*mx.client.api_as(TECH1, "POST", f"/asset/maintenance-tasks/{task_id}/start",
                          {"version": mx.task_row(task_id)["version"],
                           "idempotencyKey": mx.key("care-start")}), "指派人开始保养")
    _ok(*mx.client.api_as(TECH1, "POST", f"/asset/maintenance-tasks/{task_id}/submit", {
        "result": "清洁润滑、更换滤芯", "cost": 120.00, "evidenceNote": "保养记录单 BR-01",
        "version": mx.task_row(task_id)["version"], "idempotencyKey": mx.key("care-submit"),
    }), "提交保养记录")
    execution = mx.client.db_read(
        "SELECT execution_id, result, evidence_note FROM asset_maintenance_execution WHERE task_id=%s",
        (task_id,))
    assert execution and execution[0]["evidence_note"] == "保养记录单 BR-01", "执行记录必须落库"

    status, body = mx.client.api_as(TECH1, "POST", f"/asset/maintenance-tasks/{task_id}/review", {
        "decision": "PASS", "comment": "自查通过", "version": mx.task_row(task_id)["version"],
        "idempotencyKey": mx.key("care-review-self"),
    })
    _denied(status, body, (SELF_REVIEW, "ASSET_FORBIDDEN"), "执行人自查复核")

    plan_before = mx.client.db_read(
        "SELECT next_due_date FROM asset_maintenance_plan WHERE plan_id=%s", (plan_id,))[0]["next_due_date"]
    data = _ok(*mx.client.api_as(LAB_MANAGER, "POST", f"/asset/maintenance-tasks/{task_id}/review", {
        "decision": "PASS", "comment": "复核通过", "version": mx.task_row(task_id)["version"],
        "idempotencyKey": mx.key("care-review"),
    }), "独立复核通过")
    assert data["status"] == "COMPLETED"
    plan_after = mx.client.db_read(
        "SELECT next_due_date FROM asset_maintenance_plan WHERE plan_id=%s", (plan_id,))[0]["next_due_date"]
    assert plan_after > plan_before, "复核通过后下次到期日必须顺延"
    reviews = mx.client.db_read(
        "SELECT decision, reviewer_user_id FROM asset_maintenance_task_review WHERE task_id=%s", (task_id,))
    assert len(reviews) == 1 and int(reviews[0]["reviewer_user_id"]) == mx.uid(LAB_MANAGER)


# --------------------------------------------------------------------------- 并发

def test_concurrent_acceptance_only_one_wins(mx: MaintFixture) -> None:
    """A35：同一版本并发验收只允许一个成功，其余 409；不产生双验收/双解除。"""
    device = mx.device(51)
    order_id = mx.run_to_acceptance(device["device_id"])
    version = mx.version(order_id)
    barrier = threading.Barrier(2)
    results: list[tuple[int, Any]] = []

    def act() -> None:
        barrier.wait()
        results.append(mx.client.api_as(LAB_MANAGER, "POST",
                                        f"/asset/maintenance/orders/{order_id}/accept", {
                                            "decision": "PASS", "comment": "并发验收",
                                            "version": version,
                                            "idempotencyKey": mx.key("accept-race"),
                                        }))

    threads = [threading.Thread(target=act) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    ok_count = sum(1 for status, body in results if status == 200 and body.get("code") == 200)
    assert ok_count == 1, f"并发验收只能有一个赢家，实际 {results}"
    row = mx.order_row(order_id)
    assert row["maintenance_status"] == "COMPLETED"
    releases = mx.client.db_read(
        "SELECT released_at FROM asset_device_restriction WHERE device_id=%s AND source_type='MAINTENANCE' "
        "AND source_id=%s AND active_marker>0", (device["device_id"], order_id))
    assert len(releases) == 1, "重复验收不得重复解除限制"


# --------------------------------------------------------------------------- 页面候选

def test_reportable_devices_available_for_student(mx: MaintFixture) -> None:
    """P6 页面缺口：借用人报修要能在页面上选到设备（候选口径 ≠ 台账读范围）。"""
    device = mx.device(52)
    mx.borrowed(device["device_id"])
    status, body = mx.client.api_as(STUDENT, "GET", "/asset/maintenance/reportable-devices",
                                    params={"keyword": device["asset_code"]})
    rows = _ok(status, body, "学生读取可报修设备")
    ids = {int(r["deviceId"]) for r in rows}
    assert int(device["device_id"]) in ids, "当前借着的设备必须出现在可报修候选里"
    assert any(r.get("relationNote") for r in rows), "候选行必须给出关系依据"
    # 台账读取范围没有被放宽
    status, body = mx.client.api_as(STUDENT, "GET", "/asset/device/list",
                                    params={"pageNum": 1, "pageSize": 10})
    assert status == 200 and int(body.get("total") or 0) == 0, "台账读取范围不能被放宽"


def _usage_attempt(self: MaintFixture, device_id: int) -> tuple[int, Any]:
    return self.client.api_as(STUDENT, "POST", "/asset/usages", {
        "deviceId": device_id, "purpose": "校准过期设备直接用", "checkNote": "现场检查",
        "idempotencyKey": self.key("usage"),
    })


MaintFixture.start_usage_attempt = _usage_attempt  # type: ignore[attr-defined]


# --------------------------------------------------------------------------- 页面按钮的反向验证

def test_non_assignee_has_no_start_action_in_list_or_detail(mx: MaintFixture) -> None:
    """A21 反向验证：非指派人在**列表行和详情里都拿不到** START / SUBMIT_COMPLETION。

    为什么这条必须断言到列表行：维修页的按钮只由 `allowedActions` 驱动
    （`canStart(row) = allow(row.allowedActions, 'START')`），列表与详情各自带一份。
    只要列表那一路多给一个 START，「非指派人出现开始维修按钮」就会在页面重演：
    按钮点得下去，服务端 403——比没有按钮更糟。

    同时保留正向对照：真正被指派的人**必须**有 START，否则"没有 START"可能只是
    列表压根没装饰 allowedActions，这条反向验证就变成永远为真的废话。
    """
    device = mx.device(54)
    order_id = mx.order(device["device_id"])
    _ok(*mx.triage(order_id, estimated=0, assignee=TECH1), "初诊并指派 technician01")
    assert mx.order_row(order_id)["maintenance_status"] == "ASSIGNED"

    def row_of(alias: str) -> dict | None:
        status, body = mx.client.api_as(alias, "GET", "/asset/maintenance/orders",
                                        params={"pageNum": 1, "pageSize": 50})
        assert status == 200 and isinstance(body, dict) and body.get("code") == 200, (
            f"{alias} 读维修工单列表应成功，实际 HTTP {status} {_brief(body)}")
        rows = body.get("rows") or []
        return next((r for r in rows if int(r["orderId"]) == order_id), None)

    # ---------- 正向对照：被指派人在列表行里就有 START ----------
    own_row = row_of(TECH1)
    assert own_row is not None, "被指派人看不到自己的待开工工单，列表装饰无法验证"
    assert "START" in (own_row.get("allowedActions") or []), (
        f"被指派人列表行必须有 START，实际 {own_row.get('allowedActions')}")
    own_detail = mx.detail(order_id, TECH1)
    assert "START" in (own_detail.get("allowedActions") or []), (
        f"被指派人详情必须有 START，实际 {own_detail.get('allowedActions')}")

    # ---------- 反向：实验室负责人看得到这行，但不能有 START ----------
    manager_row = row_of(LAB_MANAGER)
    assert manager_row is not None, "实验室负责人必须能看到本实验室的待开工工单"
    manager_actions = manager_row.get("allowedActions") or []
    assert "ASSIGN" in manager_actions, f"实验室负责人应能指派，实际 {manager_actions}"
    assert "START" not in manager_actions, (
        f"非指派人的列表行不得出现 START（页面会渲染出必然 403 的按钮），实际 {manager_actions}")
    assert "SUBMIT_COMPLETION" not in manager_actions, f"未开工不得出现提交完成，实际 {manager_actions}"

    manager_detail_actions = mx.detail(order_id, LAB_MANAGER).get("allowedActions") or []
    assert "START" not in manager_detail_actions, (
        f"非指派人的详情不得出现 START，实际 {manager_detail_actions}")
    assert "SUBMIT_COMPLETION" not in manager_detail_actions

    # ---------- 反向：另一个维修人（可能看不到行，看得到也不能有 START） ----------
    other_row = row_of(TECH2)
    if other_row is not None:
        assert "START" not in (other_row.get("allowedActions") or []), (
            f"非指派人 technician02 的列表行不得出现 START，实际 {other_row.get('allowedActions')}")
    status, body = mx.client.api_as(TECH2, "GET", f"/asset/maintenance/orders/{order_id}")
    if status == 200:
        assert "START" not in (body.get("data", {}).get("allowedActions") or []), (
            f"非指派人 technician02 的详情不得出现 START，实际 {body.get('data', {}).get('allowedActions')}")

    # ---------- 服务端仍然严格拒绝：知道工单 ID 也开不了工 ----------
    status, body = mx.start(order_id, alias=TECH2)
    _denied(status, body, (NOT_ASSIGNEE, "ASSET_FORBIDDEN"), "非指派人直接 POST start")
    status, body = mx.start(order_id, alias=LAB_MANAGER)
    _denied(status, body, (NOT_ASSIGNEE, "ASSET_FORBIDDEN"), "实验室负责人代替执行人开工")
    assert mx.order_row(order_id)["maintenance_status"] == "ASSIGNED", "被拒绝的开工不得改状态"

    # ---------- 开工之后：执行人拿到 SUBMIT_COMPLETION，非指派人一个都不多 ----------
    _ok(*mx.start(order_id, alias=TECH1), "指派人开工")
    executor_detail = mx.detail(order_id, TECH1).get("allowedActions") or []
    assert "SUBMIT_COMPLETION" in executor_detail, f"执行人开工后应有提交完成，实际 {executor_detail}"
    assert "SUBMIT_COMPLETION" not in (row_of(LAB_MANAGER).get("allowedActions") or []), (
        "非指派人列表行不得出现提交完成")
    assert "SUBMIT_COMPLETION" not in (mx.detail(order_id, LAB_MANAGER).get("allowedActions") or []), (
        "非指派人详情不得出现提交完成")
