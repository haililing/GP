"""A19 验收：跨院 / 校外借用（范围判定、审批顺序、担保、校外交接与归还、续借路由、幂等）。

对应契约：`.local/aredesign/a19-contract.md` §2（状态机）、§4（校外规则）、§5（接口）、
§9（验收）。业务依据：`docs/sut-a-redesign/business-spec.md` §6.3 与 A19 行。

规则（与 P5 一致，不因后端未完成而放宽）：
- 业务结论只来自真实接口；直接写库只用于「制造反例状态」（停用担保人、把到期日推到过去）
  和确定性地清理夹具；
- 每条断言都同时看 HTTP 状态、业务错误码、库状态，不接受「200 就算过」；
- 夹具全部带 ``AI_AUTO_TEST_AREDESIGN_<runKey>`` 标识，可用一条谓词清干净；
- 校外开关是全局状态：本轮动过就一定要关回（``finally`` 里恢复原值）。

后端未落地时的红是**预期**：迁 073 未应用时 ``asset_loan.borrow_scope`` 不存在、审批顺序
接口不存在，这些用例会以「契约未实现」的明确信息失败，而不是被改宽成能通过。
"""

from __future__ import annotations

import json
import secrets
from contextlib import contextmanager
from datetime import datetime, timedelta
from typing import Any

import pytest

from scripts.verify.sut_a_redesign.client import SutClient
from scripts.verify.sut_a_redesign.fixtures import EVIDENCE

pytestmark = pytest.mark.p5

# ---------------------------------------------------------------- 错误码（契约 §5）
EXTERNAL_DISABLED = "ASSET_EXTERNAL_LOAN_DISABLED"
EXTERNAL_INFO_MISSING = "ASSET_EXTERNAL_INFO_MISSING"
SPONSOR_INVALID = "ASSET_SPONSOR_INVALID"
SPONSOR_NOT_CONFIRMED = "ASSET_SPONSOR_NOT_CONFIRMED"
NODE_MISMATCH = "ASSET_APPROVAL_NODE_MISMATCH"
ORDER_VIOLATION = "ASSET_APPROVAL_ORDER_VIOLATION"
SELF_REVIEW = "ASSET_SELF_REVIEW"
FORBIDDEN = "ASSET_FORBIDDEN"
KEY_REUSED = "ASSET_COMMAND_KEY_REUSED"
VERSION_CONFLICT = "ASSET_VERSION_CONFLICT"
STATE_CONFLICT = "ASSET_STATE_CONFLICT"
VALIDATION_ERROR = "VALIDATION_ERROR"

# ---------------------------------------------------------------- 账号 / 组织事实
# 现场（2026-12-09）：lab1–5 = college 1；lab6–9 = college 2。
# teacher102 / clerk102 / appr102 属 dept105（机械学院 = college 2），lab_manager02 属 lab2（college 1）。
STUDENT = "student01"          # dept101 → college 1（同院借用人）
TEACHER = "teacher01"          # dept101 → college 1（校外申请人）
TEACHER_CROSS = "teacher102"   # dept105 → college 2（跨院借用人）
LAB_MANAGER = "lab_manager01"  # lab1 负责人（设备所属实验室）
LAB_MANAGER2 = "lab_manager02" # lab2 负责人（校外担保人候选）
CLERK1 = "clerk101"            # 学院资产员·信息（college 1，经办交出）
CLERK2 = "clerk102"            # 学院资产员·机械（college 2，跨院应 404）
APPR1 = "appr101"              # 学院审批·信息（college 1 = 设备所属学院）
APPR2 = "appr102"              # 学院审批·机械（college 2 = 借用人学院）
SCHCLERK = "schclerk"          # 学校资产经办（校外开关 / 校外交接）
SCHAPPR = "schappr"            # 校级审批（校外最后一节点）
ADMIN = "admin"
DISABLED_SPONSOR = "revokee"   # 夹具账号：临时停用后必须回滚

LAB_ID = 1
LAB_COLLEGE = 1
BORROWER_COLLEGE = 2

EXTERNAL_ORG = "AI_AUTO_TEST_EXTERNAL_UNIT"
EXTERNAL_CONTACT = "AI_AUTO_TEST_EXTERNAL_CONTACT"
EXTERNAL_PHONE = "13900001111"
EXTERNAL_ID_TYPE = "ID_CARD"
EXTERNAL_ID_NO = "110101199001011234"


def _brief(body: Any, limit: int = 600) -> str:
    text = json.dumps(body, ensure_ascii=False, default=str) if not isinstance(body, str) else body
    return text if len(text) <= limit else text[:limit] + "…"


def _ok(status: int, body: Any, where: str) -> Any:
    assert status == 200 and isinstance(body, dict) and body.get("code") == 200, \
        f"{where} 应成功，实际 HTTP {status} {_brief(body)}"
    return body.get("data")


def _err(body: Any) -> str | None:
    if isinstance(body, dict):
        data = body.get("data")
        if isinstance(data, dict):
            return data.get("errorCode")
    return None


def _reject(status: int, body: Any, where: str, codes: tuple[str, ...],
            http: tuple[int, ...] = (409,)) -> str:
    """业务拒绝：HTTP 必须落在预期集合内，且给出**契约里写明**的错误码。"""
    assert status in http, f"{where} 应被拒绝（HTTP {http}），实际 {status} {_brief(body)}"
    code = _err(body)
    assert code in codes, f"{where} 的错误码应为 {codes}，实际 {code} / {_brief(body)}"
    return code


def _forbidden(status: int, body: Any, where: str,
               codes: tuple[str | None, ...] = (None, FORBIDDEN)) -> str | None:
    """权限拒绝：菜单层 @PreAuthorize 先挡时没有业务错误码，那同样是「被挡住」。

    节点审批的“不是本节点候选人”同样是 403，但带 `ASSET_APPROVAL_NODE_MISMATCH`
    （契约 §5 的错误码），这类调用点显式传 codes。
    """
    assert status == 403, f"{where} 应 403，实际 {status} {_brief(body)}"
    code = _err(body)
    assert code in codes, f"{where} 的 403 业务码应为 {codes} 之一，实际 {code}"
    return code


def _ts(value: datetime | None) -> str | None:
    return None if value is None else value.strftime("%Y-%m-%d %H:%M:%S")


def _now() -> datetime:
    return datetime.now().replace(microsecond=0)


def _actions_of(detail: dict) -> list[str]:
    raw = detail.get("allowedActions")
    if raw is None:
        return []
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError:
            return [raw]
    return [str(item) for item in raw]


class A19Fixture:
    """A19 夹具：专用设备 + 校内/校外借用单，全部带 runKey 标识。"""

    def __init__(self, client: SutClient, run_key: str):
        self.client = client
        self.run_key = run_key
        self.nonce = secrets.token_hex(4).upper()
        self.mark = f"AI_AUTO_TEST_AREDESIGN_{run_key}"
        self._seq = 0
        self.device_ids: list[int] = []
        self.loan_ids: list[int] = []
        self.keys: list[str] = []
        self.doc_ids: list[int] = []
        self.policy_initial: bool | None = None
        self.policy_touched = False

    # ---------------- 基础 ----------------
    def key(self, name: str) -> str:
        self._seq += 1
        value = f"{self.run_key}-{self.nonce}-{name}-{self._seq}"
        self.keys.append(value)
        return value

    def uid(self, alias: str) -> int:
        return int(self.client.user_id(self.client.runtime.creds(alias)[0]))

    def device(self, seq: int, lab_id: int = LAB_ID, open_scope: str = "UNIVERSITY",
               department_id: int = 103) -> dict:
        code = f"{self.mark}_A19D{self.nonce}_{seq:02d}"
        status, body = self.client.api_as(SCHCLERK, "POST", "/asset/device/legacy-intake", {
            "assetCode": code,
            "deviceName": f"{code} A19 范围设备",
            "categoryId": 1,
            "labId": lab_id,
            "departmentId": department_id,
            "location": "AI-A19-FIXTURE",
            "purchasePrice": 1000.00,
            "statusReason": "IN_STOCK",
            "sourceNote": f"{code} A19 夹具历史卡片",
            "remark": f"{self.mark} A19 夹具，可整批清理",
        })
        _ok(status, body, f"历史补录夹具设备 {code}")
        rows = self.client.db_read(
            "SELECT device_id, lab_id, department_id, device_status, service_status, open_scope "
            "FROM asset_device WHERE asset_code=%s", (code,))
        assert rows, f"夹具设备 {code} 未落库"
        device_id = int(rows[0]["device_id"])
        self.device_ids.append(device_id)
        if open_scope != (rows[0].get("open_scope") or ""):
            status, body = self.client.api_as(
                LAB_MANAGER, "POST", f"/asset/availability/{device_id}/open-scope",
                {"openScope": open_scope, "note": f"{self.mark} A19 测试口径"})
            _ok(status, body, f"设置夹具设备 {device_id} 开放范围 {open_scope}")
        return dict(rows[0], device_id=device_id, asset_code=code, open_scope=open_scope)

    # ---------------- 读 ----------------
    def detail(self, loan_id: int, alias: str) -> dict:
        status, body = self.client.api_as(alias, "GET", f"/asset/loans/{loan_id}")
        return _ok(status, body, f"{alias} 读借用详情 {loan_id}")

    def detail_status(self, loan_id: int, alias: str) -> tuple[int, Any]:
        return self.client.api_as(alias, "GET", f"/asset/loans/{loan_id}")

    def loan_row(self, loan_id: int) -> dict:
        rows = self.client.db_read("SELECT * FROM asset_loan WHERE loan_id=%s", (loan_id,))
        assert rows, f"借用单 {loan_id} 不存在"
        return rows[0]

    def device_row(self, device_id: int) -> dict:
        rows = self.client.db_read(
            "SELECT device_id, lab_id, department_id, device_status, lifecycle_status, "
            "service_status, custody_status, open_scope FROM asset_device WHERE device_id=%s",
            (device_id,))
        assert rows, f"设备 {device_id} 不存在"
        return rows[0]

    def occupancies(self, loan_id: int) -> list[dict]:
        return self.client.db_read(
            "SELECT occupancy_id, device_id, occupancy_status, release_seq, plan_end "
            "FROM asset_device_occupancy WHERE source_type='LOAN' AND source_id=%s "
            "ORDER BY occupancy_id", (loan_id,))

    def active_occupancies(self, device_id: int) -> list[dict]:
        return self.client.db_read(
            "SELECT occupancy_id, source_type, source_id, physical, occupancy_status "
            "FROM asset_device_occupancy WHERE device_id=%s AND occupancy_status='ACTIVE' "
            "AND release_seq=0 ORDER BY occupancy_id", (device_id,))

    def events(self, loan_id: int) -> list[str]:
        rows = self.client.db_read(
            "SELECT action FROM asset_use_event WHERE biz_type='LOAN' AND biz_id=%s "
            "ORDER BY event_id", (loan_id,))
        return [str(row["action"]) for row in rows]

    def approval_rows(self, loan_id: int) -> list[dict]:
        """A19 审批实例：优先按 asset_loan.approval_instance_id 定位（Lead 2026-12-09 裁决）。"""
        instance_id = self.client.db_scalar(
            "SELECT approval_instance_id FROM asset_loan WHERE loan_id=%s", (loan_id,))
        if not instance_id:
            instance_id = self.client.db_scalar(
                "SELECT instance_id FROM asset_approval_instance WHERE business_type='LOAN' "
                "AND business_id=%s ORDER BY instance_id DESC LIMIT 1", (loan_id,))
        if not instance_id:
            return []
        return self.client.db_read(
            "SELECT task_id, node_code, status, assignee_user_id, scope_type, scope_id "
            "FROM asset_approval_task WHERE instance_id=%s ORDER BY node_index",
            (int(instance_id),))

    # ---------------- 写：校内 ----------------
    def create_loan(self, device_id: int, alias: str, start: datetime, end: datetime,
                    key: str | None = None, purpose: str | None = None) -> tuple[int, Any]:
        return self.client.api_as(alias, "POST", "/asset/loans", {
            "deviceId": device_id,
            "purpose": purpose or f"{self.mark} A19 校内借用 {self.nonce}",
            "borrowTime": _ts(start),
            "expectedReturnTime": _ts(end),
            "idempotencyKey": key or self.key("loan"),
        })

    def new_loan(self, device_id: int, alias: str, start: datetime, end: datetime,
                 **kwargs: Any) -> int:
        status, body = self.create_loan(device_id, alias, start, end, **kwargs)
        data = _ok(status, body, "创建借用申请")
        loan_id = int(data["loanId"])
        self.loan_ids.append(loan_id)
        return loan_id

    def approve(self, loan_id: int, alias: str, decision: str = "APPROVE",
                comment: str = "同意", version: int | None = None,
                key: str | None = None) -> tuple[int, Any]:
        if version is None:
            version = int(self.detail(loan_id, alias)["version"])
        return self.client.api_as(alias, "POST", f"/asset/loans/{loan_id}/approve", {
            "decision": decision, "comment": comment, "version": version,
            "idempotencyKey": key or self.key("loandec"),
        })

    def handover(self, loan_id: int, alias: str, recipient: str | None = None,
                 external: dict | None = None, key: str | None = None) -> tuple[int, Any]:
        reader = LAB_MANAGER if alias == ADMIN else alias
        version = int(self.detail(loan_id, reader)["version"])
        payload: dict[str, Any] = {
            "accessoryCheck": "配件齐全",
            "conditionNote": "外观正常",
            "version": version,
            "idempotencyKey": key or self.key("handover"),
        }
        if recipient is not None:
            payload["recipientUserId"] = self.uid(recipient)
        if external:
            payload.update(external)
        return self.client.api_as(alias, "POST", f"/asset/loans/{loan_id}/handover", payload)

    def receive(self, loan_id: int, alias: str, decision: str = "RECEIVE") -> tuple[int, Any]:
        version = int(self.detail(loan_id, alias)["version"])
        return self.client.api_as(alias, "POST", f"/asset/loans/{loan_id}/receive", {
            "decision": decision, "comment": "已收到实物", "version": version,
            "idempotencyKey": self.key("receive"),
        })

    def return_request(self, loan_id: int, alias: str, key: str | None = None) -> tuple[int, Any]:
        reader = LAB_MANAGER if alias == ADMIN else alias
        version = int(self.detail(loan_id, reader)["version"])
        return self.client.api_as(alias, "POST", f"/asset/loans/{loan_id}/return-request", {
            "returnNote": "用完归还", "version": version,
            "idempotencyKey": key or self.key("return-request"),
        })

    def return_receive(self, loan_id: int, alias: str, decision: str = "PASS",
                       key: str | None = None) -> tuple[int, Any]:
        version = int(self.detail(loan_id, alias)["version"])
        payload: dict[str, Any] = {
            "decision": decision, "physicalReceived": decision != "NOT_RECEIVED",
            "accessoryStatus": "齐全", "conditionNote": "外观完好", "version": version,
            "idempotencyKey": key or self.key("return-receive"),
        }
        return self.client.api_as(alias, "POST", f"/asset/loans/{loan_id}/return-receive", payload)

    # ---------------- 写：校外 ----------------
    def policy(self, alias: str = SCHCLERK) -> tuple[int, Any]:
        return self.client.api_as(alias, "GET", "/asset/loans/policy/external")

    def set_policy(self, enabled: bool, alias: str = SCHCLERK) -> tuple[int, Any]:
        status, body = self.client.api_as(
            alias, "POST", "/asset/loans/policy/external", {"enabled": enabled})
        if status == 200 and isinstance(body, dict) and body.get("code") == 200:
            self.policy_touched = True
        return status, body

    def external_payload(self, device_id: int, sponsor: str | None = LAB_MANAGER2,
                         start: datetime | None = None, end: datetime | None = None,
                         key: str | None = None) -> dict:
        start = start or (_now() + timedelta(days=3))
        end = end or (start + timedelta(days=2))
        payload: dict[str, Any] = {
            "deviceId": device_id,
            "purpose": f"{self.mark} A19 校外借用 {self.nonce}",
            "borrowTime": _ts(start),
            "expectedReturnTime": _ts(end),
            "borrowerKind": "EXTERNAL",
            "borrowerOrgName": f"{EXTERNAL_ORG}_{self.nonce}",
            "borrowerContactName": f"{EXTERNAL_CONTACT}_{self.nonce}",
            "borrowerContactPhone": EXTERNAL_PHONE,
            "borrowerIdType": EXTERNAL_ID_TYPE,
            "borrowerIdNo": EXTERNAL_ID_NO,
            "idempotencyKey": key or self.key("extloan"),
        }
        if sponsor is not None:
            payload["sponsorUserId"] = self.uid(sponsor)
        return payload

    def create_external(self, alias: str = TEACHER, **kwargs: Any) -> tuple[int, Any]:
        return self.client.api_as(alias, "POST", "/asset/loans", kwargs)

    def new_external_loan(self, device_id: int, alias: str = TEACHER,
                          **kwargs: Any) -> int:
        payload = self.external_payload(device_id, **kwargs)
        status, body = self.create_external(alias, **payload)
        data = _ok(status, body, "创建校外借用申请")
        loan_id = int(data["loanId"])
        self.loan_ids.append(loan_id)
        return loan_id

    def sponsor_confirm(self, loan_id: int, alias: str, decision: str = "APPROVE",
                        version: int | None = None, key: str | None = None) -> tuple[int, Any]:
        reader = LAB_MANAGER if alias == ADMIN else alias
        if version is None:
            version = int(self.detail(loan_id, reader)["version"])
        return self.client.api_as(alias, "POST", f"/asset/loans/{loan_id}/sponsor-confirm", {
            "decision": decision, "remark": "知悉并担保", "version": version,
            "idempotencyKey": key or self.key("sponsor"),
        })

    def external_handover_fields(self) -> dict:
        return {
            "externalReceiverName": f"{EXTERNAL_CONTACT}_{self.nonce}",
            "receiptType": "PAPER",
            "receiptNo": f"A19-{self.nonce}-R1",
            "handoverReceiptNote": "校外单位盖章签收",
        }

    # ---------------- 组合：走完整条校外链 ----------------
    def external_approved(self, device_id: int, sponsor: str = LAB_MANAGER2) -> int:
        loan_id = self.new_external_loan(device_id, TEACHER, sponsor=sponsor)
        _ok(*self.sponsor_confirm(loan_id, sponsor), f"担保人确认 {loan_id}")
        data = _ok(*self.approve(loan_id, LAB_MANAGER), f"实验室批准 {loan_id}")
        assert data["status"] == "PENDING_COLLEGE", f"实验室批准后应 PENDING_COLLEGE，实际 {data}"
        data = _ok(*self.approve(loan_id, APPR1), f"学院批准 {loan_id}")
        assert data["status"] == "PENDING_SCHOOL", f"学院批准后应 PENDING_SCHOOL，实际 {data}"
        data = _ok(*self.approve(loan_id, SCHAPPR), f"学校批准 {loan_id}")
        assert data["status"] == "APPROVED", f"校级批准后应 APPROVED，实际 {data}"
        return loan_id

    def external_borrowed(self, device_id: int, sponsor: str = LAB_MANAGER2) -> int:
        # 交出能力在学院资产员（LOAN_HANDOVER）；学校经办没有该能力/菜单，不能当交出人
        loan_id = self.external_approved(device_id, sponsor)
        data = _ok(*self.handover(loan_id, CLERK1, recipient=None,
                                  external=self.external_handover_fields()), f"校外交出 {loan_id}")
        assert data["status"] == "BORROWED", f"校外交出后应 BORROWED，实际 {data}"
        return loan_id

    # ---------------- 反例状态 ----------------
    @contextmanager
    def disabled_user(self, alias: str):
        """临时停用一个**夹具账号**（不是真实账号），退出时无条件恢复。"""
        self.client.runtime.creds(alias)[0]
        uid = self.uid(alias)
        self.client.db_exec("UPDATE sys_user SET status='1' WHERE user_id=%s", (uid,))
        try:
            yield uid
        finally:
            self.client.db_exec("UPDATE sys_user SET status='0' WHERE user_id=%s", (uid,))
            self.client.forget(alias)

    # ---------------- 证据与清理 ----------------
    def evidence(self, extra: dict | None = None) -> Any:
        EVIDENCE.mkdir(parents=True, exist_ok=True)
        path = EVIDENCE / f"a19-fixtures-{self.run_key}.json"
        payload = {
            "runKey": self.run_key,
            "devices": self.device_ids,
            "loans": self.loan_ids,
            "documents": self.doc_ids,
            "policyInitial": self.policy_initial,
        }
        if extra:
            payload.update(extra)
        path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, default=str),
                        encoding="utf-8")
        return path

    def cleanup(self) -> dict:
        """确定性清理：按本轮设备/借用主键删子记录，再删设备；每步失败都记下来。"""
        counts: dict[str, int] = {}
        errors: list[str] = []
        dev_ids = list(dict.fromkeys(self.device_ids))
        loan_ids = list(dict.fromkeys(self.loan_ids))

        def run(label: str, sql: str, params: tuple | list) -> None:
            try:
                counts[label] = int(self.client.db_exec(sql, params) or 0)
            except Exception as error:  # noqa: BLE001 - 清理失败要记录，不能中断其余步骤
                counts[label] = -1
                errors.append(f"{label}: {error}")

        if loan_ids:
            holders = ",".join(["%s"] * len(loan_ids))
            run("approval_event",
                f"DELETE FROM asset_approval_event WHERE instance_id IN (SELECT instance_id "
                f"FROM asset_approval_instance WHERE business_type='LOAN' "
                f"AND business_id IN ({holders}))", loan_ids)
            run("approval_task",
                f"DELETE FROM asset_approval_task WHERE instance_id IN (SELECT instance_id "
                f"FROM asset_approval_instance WHERE business_type='LOAN' "
                f"AND business_id IN ({holders}))", loan_ids)
            run("approval_instance",
                f"DELETE FROM asset_approval_instance WHERE business_type='LOAN' "
                f"AND business_id IN ({holders})", loan_ids)
            run("use_event", f"DELETE FROM asset_use_event WHERE biz_type='LOAN' "
                             f"AND biz_id IN ({holders})", loan_ids)
            run("extension", f"DELETE FROM asset_loan_extension WHERE loan_id IN ({holders})",
                loan_ids)
            run("loan_document", f"DELETE FROM asset_loan_document WHERE loan_id IN ({holders})",
                loan_ids)
            run("inspection",
                f"DELETE FROM asset_loan_return_inspection WHERE loan_id IN ({holders})", loan_ids)
            run("handover", f"DELETE FROM asset_loan_handover WHERE loan_id IN ({holders})",
                loan_ids)
            run("loan", f"DELETE FROM asset_loan WHERE loan_id IN ({holders})", loan_ids)
        if dev_ids:
            holders = ",".join(["%s"] * len(dev_ids))
            run("occupancy", f"DELETE FROM asset_device_occupancy WHERE device_id IN ({holders})",
                dev_ids)
            run("device_document",
                f"DELETE FROM asset_device_document WHERE device_id IN ({holders})", dev_ids)
            run("device", f"DELETE FROM asset_device WHERE device_id IN ({holders})", dev_ids)
        if self.keys:
            holders = ",".join(["%s"] * len(self.keys))
            run("receipt", f"DELETE FROM asset_command_receipt WHERE idempotency_key IN "
                           f"({holders})", self.keys)
        remaining = int(self.client.db_scalar(
            "SELECT COUNT(*) FROM asset_device WHERE device_id IN ("
            + ",".join(["%s"] * len(dev_ids)) + ")", dev_ids) or 0) if dev_ids else 0
        counts["remaining_devices"] = remaining
        counts["errors"] = errors  # type: ignore[assignment]
        if self.policy_touched and self.policy_initial is not None:
            try:
                self.set_policy(bool(self.policy_initial), SCHCLERK)
                counts["policy_restored"] = 1
            except Exception as error:  # noqa: BLE001
                counts["policy_restored"] = -1
                errors.append(f"policy_restore: {error}")
        return counts


@pytest.fixture()
def fx(client: SutClient, run_key: str):
    fixture = A19Fixture(client, run_key)
    try:
        yield fixture
    finally:
        counts = fixture.cleanup()
        assert counts.get("remaining_devices", 0) == 0, f"A19 夹具清理不干净：{counts}"
        assert not counts.get("errors"), f"A19 夹具清理有失败项：{counts.get('errors')}"


# ---------------------------------------------------------------- 1 同院回归


def test_same_college_loan_return_regression(fx: A19Fixture) -> None:
    """同院校内借用回归：申请→实验室批准→交出→本人接收→归还→核验→RETURNED（占用释放/READY）。"""
    device = fx.device(1)
    base = _now() + timedelta(days=2)
    loan_id = fx.new_loan(device["device_id"], STUDENT, base, base + timedelta(days=2))

    row = fx.loan_row(loan_id)
    assert row["loan_status"] == "SUBMITTED", f"新建应 SUBMITTED，实际 {row['loan_status']}"
    assert row.get("borrow_scope") == "INTERNAL_SAME_COLLEGE", \
        f"同院借用范围应为 INTERNAL_SAME_COLLEGE，实际 {row.get('borrow_scope')}"
    assert fx.active_occupancies(device["device_id"]) == [], "未批准不得占用设备"

    data = _ok(*fx.approve(loan_id, LAB_MANAGER), "实验室批准")
    assert data["status"] == "APPROVED", f"同院批准后应 APPROVED，实际 {data}"
    active = fx.active_occupancies(device["device_id"])
    assert len(active) == 1 and active[0]["source_type"] == "LOAN", f"批准后应有 LOAN 占用，实际 {active}"

    data = _ok(*fx.handover(loan_id, CLERK1, recipient=STUDENT), "经办交出")
    assert data["status"] == "HANDOVER_PENDING"
    data = _ok(*fx.receive(loan_id, STUDENT), "借用人确认收到")
    assert data["status"] == "BORROWED"

    data = _ok(*fx.return_request(loan_id, STUDENT), "申请归还")
    assert data["status"] == "RETURN_PENDING"
    assert int(data["returnReceiverUserId"]) == fx.uid(LAB_MANAGER)
    data = _ok(*fx.return_receive(loan_id, LAB_MANAGER, "PASS"), "核验归还")
    assert data["status"] == "RETURNED"
    assert data["occupancyReleased"] is True

    assert fx.active_occupancies(device["device_id"]) == []
    assert fx.device_row(device["device_id"])["service_status"] == "READY"
    assert fx.loan_row(loan_id)["loan_status"] == "RETURNED"
    for expected in ("CREATE", "APPROVE_FROM_LAB", "HANDOVER", "RECEIVE", "RETURN_REQUEST",
                     "RETURN_RECEIVED"):
        assert expected in fx.events(loan_id), f"时间线缺 {expected}：{fx.events(loan_id)}"


# ---------------------------------------------------------------- 2 跨院：实验室节点


def test_cross_college_lab_approval_no_occupancy(fx: A19Fixture) -> None:
    """跨院：实验室批准后 PENDING_COLLEGE、无 LOAN 占用；设备归属/部门不变。"""
    device = fx.device(2)
    before = fx.device_row(device["device_id"])
    base = _now() + timedelta(days=4)
    loan_id = fx.new_loan(device["device_id"], TEACHER_CROSS, base, base + timedelta(days=1))

    row = fx.loan_row(loan_id)
    assert row.get("borrow_scope") == "INTERNAL_CROSS_COLLEGE", \
        f"借用人学院 ≠ 设备学院应判跨院，实际 {row.get('borrow_scope')}"
    assert row["loan_status"] == "SUBMITTED"

    data = _ok(*fx.approve(loan_id, LAB_MANAGER), "实验室批准跨院借用")
    assert data["status"] == "PENDING_COLLEGE", f"实验室批准后应 PENDING_COLLEGE，实际 {data}"
    assert fx.loan_row(loan_id)["loan_status"] == "PENDING_COLLEGE"
    assert fx.active_occupancies(device["device_id"]) == [], "PENDING_* 阶段不得占用设备"

    detail = fx.detail(loan_id, TEACHER_CROSS)
    approval = detail.get("approval") or {}
    assert approval.get("nodeCode") == "FROM_COLLEGE", f"当前节点应为 FROM_COLLEGE，实际 {approval}"
    nodes = [row["node_code"] for row in fx.approval_rows(loan_id)]
    assert nodes == ["FROM_LAB", "FROM_COLLEGE"], f"跨院审批路由应为 LAB→COLLEGE，实际 {nodes}"
    scopes = {row["node_code"]: (row["scope_type"], int(row["scope_id"] or 0))
              for row in fx.approval_rows(loan_id)}
    assert scopes["FROM_LAB"] == ("LAB", LAB_ID), f"FROM_LAB 范围应为设备实验室：{scopes}"
    assert scopes["FROM_COLLEGE"] == ("COLLEGE", LAB_COLLEGE), \
        f"FROM_COLLEGE 范围应为设备所属学院：{scopes}"

    after = fx.device_row(device["device_id"])
    assert after["lab_id"] == before["lab_id"] and after["department_id"] == before["department_id"], \
        f"跨院借用不得改设备归属：before={before} after={after}"


# ---------------------------------------------------------------- 3 跨院：学院节点与顺序


def test_cross_college_order_and_college_approver(fx: A19Fixture) -> None:
    """学院节点：跳过实验室直接学院批准 409 越序；设备学院审批人可批，借用人学院审批人 403。"""
    device = fx.device(3)
    base = _now() + timedelta(days=5)
    loan_id = fx.new_loan(device["device_id"], TEACHER_CROSS, base, base + timedelta(days=1))

    status, body = fx.approve(loan_id, APPR1)
    _reject(status, body, "实验室未批时学院直接批准", (ORDER_VIOLATION,), http=(409,))
    assert fx.loan_row(loan_id)["loan_status"] == "SUBMITTED", "越序批准不得推进状态"
    assert fx.active_occupancies(device["device_id"]) == [], "越序批准不得建占用"

    _ok(*fx.approve(loan_id, LAB_MANAGER), "实验室批准")

    # 越权人读不到这张单（appr102 学院 2 / lab_manager02 lab2 对 lab1 设备均 404），
    # 所以显式传 version：服务端 requireVersion 只校验非空，越权判定发生在候选人比对。
    status, body = fx.approve(loan_id, APPR2, version=0)
    _forbidden(status, body, "借用人所属学院审批人批准设备学院节点",
               (NODE_MISMATCH, FORBIDDEN, None))
    assert fx.loan_row(loan_id)["loan_status"] == "PENDING_COLLEGE", "越权批准不得推进状态"

    status, body = fx.approve(loan_id, LAB_MANAGER2, version=0)
    _forbidden(status, body, "非设备所属实验室负责人批准学院节点",
               (NODE_MISMATCH, FORBIDDEN, None))

    data = _ok(*fx.approve(loan_id, APPR1), "设备所属学院审批人批准")
    assert data["status"] == "APPROVED", f"学院批准后应 APPROVED，实际 {data}"
    row = fx.loan_row(loan_id)
    assert int(row["college_approved_by"] or 0) == fx.uid(APPR1), \
        f"college_approved_by 应为 {APPR1}，实际 {row.get('college_approved_by')}"
    assert row.get("school_approved_by") is None, "跨院两节点审批不应落校级批准人"
    active = fx.active_occupancies(device["device_id"])
    assert len(active) == 1 and active[0]["source_type"] == "LOAN", f"APPROVED 应建占用，实际 {active}"


# ---------------------------------------------------------------- 4 自批 / admin


def test_self_approval_and_admin_have_no_business_action(fx: A19Fixture) -> None:
    """申请人不能审批自己；admin 没有业务动作（详情 forbidden 或 allowedActions 空 + 动作 403）。"""
    device = fx.device(4)
    base = _now() + timedelta(days=6)
    loan_id = fx.new_loan(device["device_id"], TEACHER_CROSS, base, base + timedelta(days=1))

    status, body = fx.approve(loan_id, TEACHER_CROSS)
    _reject(status, body, "借用人审批自己的借用", (SELF_REVIEW, FORBIDDEN), http=(403, 409))
    assert fx.loan_row(loan_id)["loan_status"] == "SUBMITTED"

    # 既有口径：admin 没有 A 系统业务读（test_authz::test_admin_has_no_business_read）
    status, body = fx.detail_status(loan_id, ADMIN)
    _forbidden(status, body, "admin 读借用详情（无 LOAN_READ）")
    data = body.get("data") if isinstance(body, dict) else None
    if isinstance(data, dict) and "allowedActions" in data:
        assert _actions_of(data) == [], f"admin 不应有任何业务动作，实际 {_actions_of(data)}"

    status, body = fx.approve(loan_id, ADMIN, version=0)
    _forbidden(status, body, "admin 批准借用")
    status, body = fx.handover(loan_id, ADMIN, recipient=TEACHER_CROSS)
    _forbidden(status, body, "admin 登记交出")
    assert fx.loan_row(loan_id)["loan_status"] == "SUBMITTED", "admin 动作不得改变状态"


# ---------------------------------------------------------------- 5 跨院可见性


def test_cross_college_detail_and_list_scope(fx: A19Fixture) -> None:
    """clerk102（借用人学院）跨院详情 404；列表不含该单；设备学院经办可见。"""
    device = fx.device(5)
    base = _now() + timedelta(days=7)
    loan_id = fx.new_loan(device["device_id"], TEACHER_CROSS, base, base + timedelta(days=1))

    status, body = fx.detail_status(loan_id, CLERK2)
    assert status in (403, 404), f"跨院详情应被挡住（403/404），实际 {status} {_brief(body)}"
    if status == 403:
        _forbidden(status, body, "clerk102 跨院详情")

    status, body = fx.client.api_as(CLERK2, "GET", "/asset/loans",
                                    params={"pageSize": 500, "keyword": fx.mark})
    assert status == 200 and isinstance(body, dict) and body.get("code") == 200, \
        f"clerk102 读借用列表应 200，实际 HTTP {status} {_brief(body)}"
    rows = body.get("rows") or []          # TableDataInfo：rows/total 在顶层，不在 data 里
    ids = {int(row["loanId"]) for row in rows}
    assert loan_id not in ids, f"跨院单不该出现在 clerk102 的列表里，实际包含 {loan_id}"

    status, body = fx.detail_status(loan_id, LAB_MANAGER)
    _ok(status, body, "设备实验室负责人应能读跨院借用详情")


# ---------------------------------------------------------------- 6 校外策略开关


def test_external_policy_default_off_and_toggle(fx: A19Fixture) -> None:
    """校外默认关闭：关闭时创建 409；学校经办开启后可创建（SPONSOR_PENDING），结束关回。"""
    device = fx.device(6)
    status, body = fx.policy()
    data = _ok(status, body, "读校外借用策略")
    fx.policy_initial = bool(data.get("enabled"))
    assert fx.policy_initial is False, f"校外借用默认必须关闭，实际 enabled={fx.policy_initial}"

    try:
        payload = fx.external_payload(device["device_id"])
        status, body = fx.create_external(TEACHER, **payload)
        _reject(status, body, "关闭状态下创建校外申请", (EXTERNAL_DISABLED,), http=(409,))

        status, body = fx.set_policy(True)
        _ok(status, body, "学校经办开启校外借用")
        assert bool(_ok(*fx.policy(), "复读校外策略").get("enabled")) is True

        payload = fx.external_payload(device["device_id"])
        status, body = fx.create_external(TEACHER, **payload)
        data = _ok(status, body, "开启后创建校外申请")
        loan_id = int(data["loanId"])
        fx.loan_ids.append(loan_id)
        assert data["status"] == "SPONSOR_PENDING", f"校外新建应 SPONSOR_PENDING，实际 {data}"
        row = fx.loan_row(loan_id)
        assert row.get("borrow_scope") == "EXTERNAL", f"borrow_scope 应为 EXTERNAL，实际 {row.get('borrow_scope')}"
        assert row.get("borrower_kind") == "EXTERNAL"
        assert int(row.get("borrower_user_id") or 0) == fx.uid(TEACHER), \
            f"校外单 borrower_user_id 应是校内申请人（经办），实际 {row.get('borrower_user_id')}"
        assert row.get("borrower_department_id") is None, \
            "校外借用人不是本校组织成员，borrower_department_id 必须为 NULL"
        assert fx.active_occupancies(device["device_id"]) == [], "担保未确认不得占用设备"

        status, body = fx.set_policy(True, alias=TEACHER)
        _forbidden(status, body, "普通教师改校外策略")
    finally:
        status, body = fx.set_policy(False)
        if status != 200 or (isinstance(body, dict) and body.get("code") != 200):
            pytest.fail(f"校外策略未能关回：HTTP {status} {_brief(body)}")
        assert bool(_ok(*fx.policy(), "复核校外策略已关闭").get("enabled")) is False


# ---------------------------------------------------------------- 7 校外必填 / 担保人


def test_external_required_fields_and_sponsor_validation(fx: A19Fixture) -> None:
    """必填缺一不可；担保人=申请人 / 不存在 / 停用 都是 409，且不落单。"""
    device = fx.device(7)
    fx.policy_initial = bool(_ok(*fx.policy(), "读校外策略").get("enabled"))
    if not fx.policy_initial:
        _ok(*fx.set_policy(True), "开启校外借用")
    try:
        base_count = int(fx.client.db_scalar(
            "SELECT COUNT(*) FROM asset_loan WHERE device_id=%s", (device["device_id"],)) or 0)
        for field in ("borrowerOrgName", "borrowerContactName", "borrowerContactPhone",
                      "borrowerIdType", "borrowerIdNo"):
            payload = fx.external_payload(device["device_id"])
            payload.pop(field)
            status, body = fx.create_external(TEACHER, **payload)
            _reject(status, body, f"校外必填缺 {field}", (VALIDATION_ERROR, EXTERNAL_INFO_MISSING),
                    http=(400, 409, 422))

        payload = fx.external_payload(device["device_id"], sponsor=None)
        payload.pop("sponsorUserId", None)
        status, body = fx.create_external(TEACHER, **payload)
        _reject(status, body, "校外必填缺 sponsorUserId",
                (EXTERNAL_INFO_MISSING, VALIDATION_ERROR), http=(400, 409, 422))

        payload = fx.external_payload(device["device_id"], sponsor=TEACHER)
        payload["sponsorUserId"] = fx.uid(TEACHER)
        status, body = fx.create_external(TEACHER, **payload)
        _reject(status, body, "担保人=申请人", (SPONSOR_INVALID,), http=(409,))

        payload = fx.external_payload(device["device_id"])
        payload["sponsorUserId"] = 999999
        status, body = fx.create_external(TEACHER, **payload)
        _reject(status, body, "担保人不存在", (SPONSOR_INVALID,), http=(409,))

        with fx.disabled_user(DISABLED_SPONSOR) as disabled_uid:
            payload = fx.external_payload(device["device_id"])
            payload["sponsorUserId"] = disabled_uid
            status, body = fx.create_external(TEACHER, **payload)
            _reject(status, body, "担保人已停用", (SPONSOR_INVALID,), http=(409,))

        after_count = int(fx.client.db_scalar(
            "SELECT COUNT(*) FROM asset_loan WHERE device_id=%s", (device["device_id"],)) or 0)
        assert after_count == base_count, f"校验失败的请求不得落单：before={base_count} after={after_count}"
    finally:
        if not fx.policy_initial:
            _ok(*fx.set_policy(False), "关回校外借用")


# ---------------------------------------------------------------- 8 担保确认


def test_sponsor_confirmation_gate(fx: A19Fixture) -> None:
    """只有担保人本人能确认；未确认前不能审批；确认后进入实验室节点。"""
    device = fx.device(8)
    fx.policy_initial = bool(_ok(*fx.policy(), "读校外策略").get("enabled"))
    if not fx.policy_initial:
        _ok(*fx.set_policy(True), "开启校外借用")
    try:
        loan_id = fx.new_external_loan(device["device_id"], TEACHER, sponsor=LAB_MANAGER2)
        assert fx.loan_row(loan_id)["loan_status"] == "SPONSOR_PENDING"

        status, body = fx.approve(loan_id, LAB_MANAGER)
        _reject(status, body, "担保未确认就审批", (SPONSOR_NOT_CONFIRMED,), http=(409,))
        assert fx.loan_row(loan_id)["loan_status"] == "SPONSOR_PENDING"

        status, body = fx.sponsor_confirm(loan_id, TEACHER)
        _forbidden(status, body, "申请人代担保人确认")
        status, body = fx.sponsor_confirm(loan_id, LAB_MANAGER)
        _forbidden(status, body, "无关人员代担保人确认")
        assert fx.loan_row(loan_id)["loan_status"] == "SPONSOR_PENDING", "代确认不得推进状态"

        detail = fx.detail(loan_id, TEACHER)
        sponsor = detail.get("sponsor") or {}
        assert int(sponsor.get("userId") or 0) == fx.uid(LAB_MANAGER2), f"详情担保人应为 {LAB_MANAGER2}：{sponsor}"
        assert not sponsor.get("confirmedAt"), "未确认前 confirmedAt 必须为空"

        data = _ok(*fx.sponsor_confirm(loan_id, LAB_MANAGER2), "担保人本人确认")
        assert data["status"] == "SUBMITTED", f"确认后应 SUBMITTED，实际 {data}"
        row = fx.loan_row(loan_id)
        assert row.get("sponsor_confirmed_at") is not None, "担保确认时间必须落库"

        data = _ok(*fx.approve(loan_id, LAB_MANAGER), "确认后实验室批准")
        assert data["status"] == "PENDING_COLLEGE", f"校外实验室批准后应 PENDING_COLLEGE，实际 {data}"

        nodes = [row["node_code"] for row in fx.approval_rows(loan_id)]
        assert nodes == ["FROM_LAB", "FROM_COLLEGE", "SCHOOL"], \
            f"校外审批路由应为三级（实验室→学院→学校），实际 {nodes}"
        detail = fx.detail(loan_id, TEACHER)
        assert (detail.get("approval") or {}).get("nodeCode") == "FROM_COLLEGE", \
            f"实验室批准后详情当前节点应为 FROM_COLLEGE：{detail.get('approval')}"
    finally:
        if not fx.policy_initial:
            _ok(*fx.set_policy(False), "关回校外借用")


# ---------------------------------------------------------------- 9 校外审批链


def test_external_approval_chain_occupancy_and_order(fx: A19Fixture) -> None:
    """实验室→学院→学校逐级推进；学院节点不能越到学校；终局 APPROVED + 占用 ACTIVE。"""
    device = fx.device(9)
    fx.policy_initial = bool(_ok(*fx.policy(), "读校外策略").get("enabled"))
    if not fx.policy_initial:
        _ok(*fx.set_policy(True), "开启校外借用")
    try:
        loan_id = fx.new_external_loan(device["device_id"], TEACHER, sponsor=LAB_MANAGER2)
        _ok(*fx.sponsor_confirm(loan_id, LAB_MANAGER2), "担保确认")

        data = _ok(*fx.approve(loan_id, LAB_MANAGER), "实验室批准")
        assert data["status"] == "PENDING_COLLEGE"
        assert fx.active_occupancies(device["device_id"]) == [], "PENDING_COLLEGE 不得占用"

        status, body = fx.approve(loan_id, SCHAPPR)
        _reject(status, body, "学院节点越到学校", (NODE_MISMATCH, ORDER_VIOLATION), http=(409,))

        data = _ok(*fx.approve(loan_id, APPR1), "学院批准")
        assert data["status"] == "PENDING_SCHOOL"
        assert fx.active_occupancies(device["device_id"]) == [], "PENDING_SCHOOL 不得占用"

        status, body = fx.approve(loan_id, SCHCLERK)
        _forbidden(status, body, "学校经办审批校级节点")

        data = _ok(*fx.approve(loan_id, SCHAPPR), "校级批准")
        assert data["status"] == "APPROVED"
        row = fx.loan_row(loan_id)
        assert int(row["school_approved_by"] or 0) == fx.uid(SCHAPPR), \
            f"school_approved_by 应为 {SCHAPPR}，实际 {row.get('school_approved_by')}"
        active = fx.active_occupancies(device["device_id"])
        assert len(active) == 1, f"校外 APPROVED 后应建占用，实际 {active}"
        assert row["loan_status"] == "APPROVED" and row.get("operator_user_id") is None, \
            "未交出前 operator_user_id 必须为空"

        instance = fx.client.db_read(
            "SELECT status, current_node_index, node_count FROM asset_approval_instance "
            "WHERE business_type='LOAN' AND business_id=%s ORDER BY instance_id DESC LIMIT 1",
            (loan_id,))[0]
        assert instance["status"] == "APPROVED", f"审批实例应收尾 APPROVED，实际 {instance}"
        assert int(instance["current_node_index"]) == int(instance["node_count"]) - 1, \
            f"审批实例应停在最后一个节点，实际 {instance}"
    finally:
        if not fx.policy_initial:
            _ok(*fx.set_policy(False), "关回校外借用")


# ---------------------------------------------------------------- 10 校外账号与可见性


def test_external_no_account_and_invisible_to_unrelated(fx: A19Fixture) -> None:
    """校外借用人不建 sys_user；student01 列表看不到、详情 404；不入台账授权查询。"""
    device = fx.device(10)
    fx.policy_initial = bool(_ok(*fx.policy(), "读校外策略").get("enabled"))
    if not fx.policy_initial:
        _ok(*fx.set_policy(True), "开启校外借用")
    try:
        users_before = int(fx.client.db_scalar("SELECT COUNT(*) FROM sys_user") or 0)
        loan_id = fx.new_external_loan(device["device_id"], TEACHER, sponsor=LAB_MANAGER2)
        users_after = int(fx.client.db_scalar("SELECT COUNT(*) FROM sys_user") or 0)
        assert users_after == users_before, "校外申请不得创建任何 sys_user"

        row = fx.loan_row(loan_id)
        contact = str(row.get("borrower_contact_name") or "")
        assert contact.startswith(EXTERNAL_CONTACT), f"联系人姓名未落库：{row}"
        assert fx.client.db_scalar(
            "SELECT COUNT(*) FROM sys_user WHERE user_name=%s OR nick_name=%s",
            (contact, contact)) == 0, "校外联系人不能在 sys_user 里出现"

        detail = fx.detail(loan_id, TEACHER)
        loan = detail.get("loan") or {}
        borrower_name = str(loan.get("borrowerName") or "")
        assert "·" in borrower_name and contact in borrower_name, \
            f"borrowerName 应展示「单位 · 联系人」，实际「{borrower_name}」"
        assert str(loan.get("applicantName") or ""), "详情必须区分 applicantName（校内申请人）"

        status, body = fx.client.raw_post("/login", {"username": contact, "password": "Whatever123456"})
        assert not (isinstance(body, dict) and body.get("token")), \
            f"校外联系人竟然能登录：HTTP {status} {_brief(body)}"
        assert status in (200, 401, 403), f"登录探活返回异常 HTTP {status}"

        status, body = fx.detail_status(loan_id, STUDENT)
        assert status in (403, 404), f"无关学生读校外单应被挡住，实际 {status} {_brief(body)}"

        status, body = fx.client.api_as(STUDENT, "GET", "/asset/loans",
                                        params={"pageSize": 500, "keyword": fx.mark})
        assert status == 200 and isinstance(body, dict) and body.get("code") == 200, \
            f"student01 读借用列表应 200，实际 HTTP {status} {_brief(body)}"
        ids = {int(item["loanId"]) for item in (body.get("rows") or [])}
        assert loan_id not in ids, "校外单不得出现在无关学生列表里"

        status, body = fx.client.api_as(STUDENT, "GET", "/asset/device/list",
                                        params={"pageSize": 500, "keyword": device["asset_code"]})
        if status == 403:
            # 学生本来就没有台账读权限时，「校外单不出现在台账」由权限面直接保证
            _forbidden(status, body, "student01 读设备台账")
        else:
            assert isinstance(body, dict) and body.get("code") == 200, \
                f"student01 读设备台账应 200，实际 HTTP {status} {_brief(body)}"
            rows = body.get("rows") or []      # TableDataInfo：rows 在顶层
            for item in rows:
                assert "borrowerName" not in item or contact not in str(item.get("borrowerName") or ""), \
                    "校外借用人不得因申请获得台账可见性（台账行不应带该校外联系人）"
    finally:
        if not fx.policy_initial:
            _ok(*fx.set_policy(False), "关回校外借用")


# ---------------------------------------------------------------- 11 校外交接


def test_external_handover_receipt_fields(fx: A19Fixture) -> None:
    """校外交接必填签收依据；成功后 BORROWED、operator=经办、rec 为空、无 receive 事件。"""
    device = fx.device(11)
    fx.policy_initial = bool(_ok(*fx.policy(), "读校外策略").get("enabled"))
    if not fx.policy_initial:
        _ok(*fx.set_policy(True), "开启校外借用")
    try:
        loan_id = fx.external_approved(device["device_id"])

        for field in ("externalReceiverName", "receiptType", "receiptNo"):
            fields = fx.external_handover_fields()
            fields.pop(field)
            status, body = fx.handover(loan_id, CLERK1, recipient=None, external=fields)
            _reject(status, body, f"校外交出缺 {field}",
                    (EXTERNAL_INFO_MISSING, VALIDATION_ERROR, "ASSET_INVALID_ARGUMENT"),
                    http=(400, 409, 422))
            assert fx.loan_row(loan_id)["loan_status"] == "APPROVED", "缺字段不得推进状态"

        status, body = fx.handover(loan_id, TEACHER, recipient=None,
                                   external=fx.external_handover_fields())
        _forbidden(status, body, "申请人自己登记校外交出")
        status, body = fx.handover(loan_id, SCHCLERK, recipient=None,
                                   external=fx.external_handover_fields())
        _forbidden(status, body, "学校经办（无交出能力）登记校外交出")

        fields = fx.external_handover_fields()
        fields["operatorUserId"] = fx.uid(TEACHER)  # 服务端必须忽略前端传的操作者
        data = _ok(*fx.handover(loan_id, CLERK1, recipient=None, external=fields), "经办校外交出")
        assert data["status"] == "BORROWED", f"校外交出后应 BORROWED，实际 {data}"

        row = fx.loan_row(loan_id)
        assert int(row.get("operator_user_id") or 0) == fx.uid(CLERK1), \
            f"operator_user_id 应为交出经办 {CLERK1}，实际 {row.get('operator_user_id')}"
        assert row.get("external_receiver_name") == fields["externalReceiverName"]
        assert row.get("receipt_type") == "PAPER" and row.get("receipt_no") == fields["receiptNo"]
        assert row.get("recipient_user_id") is None, "校外借用不得填校内领取人"
        assert row.get("receive_time") is not None, "交出与接收同一时刻（不伪造独立 receive 人）"
        assert "RECEIVE" not in fx.events(loan_id), f"校外不得生成 receive 事件：{fx.events(loan_id)}"
        assert "EXTERNAL_HANDOVER" in fx.events(loan_id), f"缺少 EXTERNAL_HANDOVER：{fx.events(loan_id)}"
        assert len(fx.active_occupancies(device["device_id"])) == 1, "借出中必须占着设备"

        detail = fx.detail(loan_id, TEACHER)
        receipt = detail.get("receipt") or {}
        assert receipt.get("no") == fields["receiptNo"], f"详情签收卡单号不符：{receipt}"
        assert receipt.get("receiverName") == fields["externalReceiverName"], f"详情签收人不符：{receipt}"
        external = detail.get("external") or {}
        assert str(external.get("contactPhone") or "") == EXTERNAL_PHONE
        id_no = str(external.get("idNo") or "")
        assert id_no != EXTERNAL_ID_NO and "*" in id_no, f"借用证号必须脱敏，实际 {id_no}"
    finally:
        if not fx.policy_initial:
            _ok(*fx.set_policy(False), "关回校外借用")


# ---------------------------------------------------------------- 12 校外归还


def test_external_return_initiators_and_receive(fx: A19Fixture) -> None:
    """经办/担保人都能发起归还；核验人=设备负责人且 ≠ 发起人；NOT_RECEIVED 保持 BORROWED。"""
    device = fx.device(12)
    fx.policy_initial = bool(_ok(*fx.policy(), "读校外策略").get("enabled"))
    if not fx.policy_initial:
        _ok(*fx.set_policy(True), "开启校外借用")
    try:
        loan_id = fx.external_borrowed(device["device_id"])

        # 校外单的 borrower_user_id 就是校内经办（本用例里是提交申请的 teacher01）
        status, body = fx.return_request(loan_id, SCHCLERK)
        _forbidden(status, body, "学校经办（非本单参与人）发起校外归还")

        data = _ok(*fx.return_request(loan_id, TEACHER), "经办（申请人）发起校外归还")
        assert data["status"] == "RETURN_PENDING"
        assert int(data["returnReceiverUserId"]) == fx.uid(LAB_MANAGER), \
            "校外归还核验人应为设备实验室负责人"

        status, body = fx.return_receive(loan_id, TEACHER, "PASS")
        assert status in (403, 409), f"发起人不能给自己核验，实际 {status} {_brief(body)}"
        assert fx.loan_row(loan_id)["loan_status"] == "RETURN_PENDING"

        status, body = fx.return_receive(loan_id, LAB_MANAGER, "NOT_RECEIVED")
        data = _ok(status, body, "核验未收到实物")
        assert data["status"] == "BORROWED", f"未收到实物应回到 BORROWED，实际 {data}"
        assert len(fx.active_occupancies(device["device_id"])) == 1, "未收到实物必须继续占用"

        # 未收到实物后状态已回到 BORROWED：再次核验必须是 409（状态冲突），不能 500
        status, body = fx.return_receive(loan_id, LAB_MANAGER, "PASS")
        assert status != 500, f"重复核验不得 500：{_brief(body)}"
        assert status in (403, 409), f"重复核验应 403/409，实际 {status} {_brief(body)}"
        assert fx.loan_row(loan_id)["loan_status"] == "BORROWED", "重复核验不得改变状态"

        data = _ok(*fx.return_request(loan_id, LAB_MANAGER2), "担保人发起归还")
        assert data["status"] == "RETURN_PENDING"
        data = _ok(*fx.return_receive(loan_id, LAB_MANAGER, "PASS"), "设备负责人核验归还")
        assert data["status"] == "RETURNED"
        assert data["occupancyReleased"] is True
        assert fx.active_occupancies(device["device_id"]) == []
        row = fx.loan_row(loan_id)
        assert row["loan_status"] == "RETURNED"
        assert row.get("receipt_no"), "归还后签收依据不能被清空"

        status, body = fx.return_request(loan_id, TEACHER)
        assert status in (403, 409), f"已归还的单不能再申请归还，实际 {status} {_brief(body)}"
    finally:
        if not fx.policy_initial:
            _ok(*fx.set_policy(False), "关回校外借用")


# ---------------------------------------------------------------- 13 校外续借路由


def test_cross_college_extension_route_stages(fx: A19Fixture) -> None:
    """续借按 route_stage 逐级推进；末级批准前到期日冻结；REJECT 不改；重复决定 409。"""
    device = fx.device(13)
    base = _now() + timedelta(days=9)
    due = base + timedelta(days=2)
    loan_id = fx.new_loan(device["device_id"], TEACHER_CROSS, base, due)
    _ok(*fx.approve(loan_id, LAB_MANAGER), "实验室批准")
    _ok(*fx.approve(loan_id, APPR1), "学院批准")
    _ok(*fx.handover(loan_id, CLERK1, recipient=TEACHER_CROSS), "经办交出")
    _ok(*fx.receive(loan_id, TEACHER_CROSS), "借用人接收")

    status, body = fx.client.api_as(TEACHER_CROSS, "POST", f"/asset/loans/{loan_id}/extensions", {
        "days": 3, "reason": "跨院实验未完成", "idempotencyKey": fx.key("ext"),
    })
    data = _ok(status, body, "跨院申请续借")
    extension_id = int(data["extensionId"])
    assert data["extensionStatus"] == "SUBMITTED", f"续借新建应 SUBMITTED，实际 {data}"
    ext_row = fx.client.db_read("SELECT route_stage, status FROM asset_loan_extension "
                                "WHERE extension_id=%s", (extension_id,))[0]
    assert ext_row["route_stage"] == "LAB", f"跨院续借初始层级应为 LAB，实际 {ext_row}"
    assert fx.loan_row(loan_id)["expected_return_time"] == due, "未批准前到期日必须冻结"

    _ok(*fx.client.api_as(LAB_MANAGER, "POST",
                          f"/asset/loans/{loan_id}/extensions/{extension_id}/decision", {
                              "decision": "APPROVE", "comment": "实验室同意续借",
                              "version": int(fx.detail(loan_id, LAB_MANAGER)["version"]),
                              "idempotencyKey": fx.key("ext-lab"),
                          }), "实验室批准续借")
    assert fx.loan_row(loan_id)["expected_return_time"] == due, "非末级批准不得改到期日"
    row = fx.client.db_read("SELECT route_stage, status FROM asset_loan_extension "
                            "WHERE extension_id=%s", (extension_id,))[0]
    assert row["route_stage"] == "COLLEGE", \
        f"extension.route_stage 应推进到 COLLEGE，实际 {row}"
    assert row["status"] != "APPROVED", "非末级批准不能让续借单进入 APPROVED"

    _ok(*fx.client.api_as(APPR1, "POST",
                          f"/asset/loans/{loan_id}/extensions/{extension_id}/decision", {
                              "decision": "APPROVE", "comment": "学院同意续借",
                              "version": int(fx.detail(loan_id, APPR1)["version"]),
                              "idempotencyKey": fx.key("ext-college"),
                          }), "学院批准续借")
    new_due = due + timedelta(days=3)
    final_ext = fx.client.db_read("SELECT route_stage, status FROM asset_loan_extension "
                                  "WHERE extension_id=%s", (extension_id,))[0]
    assert final_ext["status"] == "APPROVED", f"末级批准后续借单应 APPROVED，实际 {final_ext}"
    assert fx.loan_row(loan_id)["expected_return_time"] == new_due, "末级批准后到期日应顺延"
    occupancy = fx.occupancies(loan_id)[0]
    assert occupancy["plan_end"] == new_due, "续借批准后 LOAN 占用窗口必须一起延长"

    status, body = fx.client.api_as(APPR1, "POST",
                                    f"/asset/loans/{loan_id}/extensions/{extension_id}/decision", {
                                        "decision": "APPROVE", "comment": "重复决定",
                                        "version": int(fx.detail(loan_id, APPR1)["version"]),
                                        "idempotencyKey": fx.key("ext-dup"),
                                    })
    assert status == 409, f"重复决定应 409，实际 {status} {_brief(body)}"

    # 拒绝分支：到期日不变，扩展单 REJECTED
    status, body = fx.client.api_as(TEACHER_CROSS, "POST", f"/asset/loans/{loan_id}/extensions", {
        "days": 5, "reason": "再试一次", "idempotencyKey": fx.key("ext2"),
    })
    data = _ok(status, body, "再申请一次续借")
    extension_id2 = int(data["extensionId"])
    _ok(*fx.client.api_as(LAB_MANAGER, "POST",
                          f"/asset/loans/{loan_id}/extensions/{extension_id2}/decision", {
                              "decision": "REJECT", "comment": "排期冲突",
                              "version": int(fx.detail(loan_id, LAB_MANAGER)["version"]),
                              "idempotencyKey": fx.key("ext2-reject"),
                          }), "实验室拒绝续借")
    assert fx.loan_row(loan_id)["expected_return_time"] == new_due, "任一级 REJECT 不得改到期日"
    row2 = fx.client.db_read("SELECT status FROM asset_loan_extension WHERE extension_id=%s",
                             (extension_id2,))[0]
    assert row2["status"] == "REJECTED", f"拒绝后续借单应 REJECTED，实际 {row2['status']}"


# ---------------------------------------------------------------- 14 幂等 / 版本


def test_idempotent_replay_and_version_guard(fx: A19Fixture) -> None:
    """同键同参回原结果、不重复建单；同键不同参 409 KEY_REUSED；旧 version 409。"""
    device = fx.device(14)
    base = _now() + timedelta(days=11)
    key = fx.key("idem")
    loan_id = fx.new_loan(device["device_id"], TEACHER_CROSS, base, base + timedelta(days=1), key=key)

    status, body = fx.create_loan(device["device_id"], TEACHER_CROSS, base,
                                  base + timedelta(days=1), key=key)
    replay = int(_ok(status, body, "同键同参重放")["loanId"])
    assert replay == loan_id, "同键同参必须返回同一张借用单"
    count = int(fx.client.db_scalar(
        "SELECT COUNT(*) FROM asset_loan WHERE device_id=%s", (device["device_id"],)) or 0)
    assert count == 1, f"重放不得产生第二条借用单，实际 {count}"
    assert len(fx.client.db_read(
        "SELECT * FROM asset_approval_instance WHERE business_type='LOAN' AND business_id=%s",
        (loan_id,))) == 1, "重放不得重复建审批实例"

    status, body = fx.create_loan(device["device_id"], TEACHER_CROSS, base + timedelta(days=3),
                                  base + timedelta(days=4), key=key,
                                  purpose=f"{fx.mark} 同键不同参 {fx.nonce}")
    _reject(status, body, "同键不同参", (KEY_REUSED,), http=(409,))

    detail = fx.detail(loan_id, LAB_MANAGER)
    old_version = int(detail["version"])
    _ok(*fx.approve(loan_id, LAB_MANAGER, version=old_version), "实验室批准")
    status, body = fx.approve(loan_id, APPR1, version=old_version)
    _reject(status, body, "用过期版本批准", (VERSION_CONFLICT, STATE_CONFLICT), http=(409,))
    assert fx.loan_row(loan_id)["loan_status"] == "PENDING_COLLEGE", "旧版本不得推进状态"


# ---------------------------------------------------------------- 15 校外附件权限


def test_external_attachment_permissions(fx: A19Fixture) -> None:
    """借用附件（asset_loan_document）：参与人可见/可下载，无关学生与跨院管理岗 404，响应不泄露 storagePath。"""
    device = fx.device(15)
    fx.policy_initial = bool(_ok(*fx.policy(), "读校外策略").get("enabled"))
    if not fx.policy_initial:
        _ok(*fx.set_policy(True), "开启校外借用")
    try:
        loan_id = fx.external_approved(device["device_id"])
        docs = [
            (TEACHER, "LOAN_EXTERNAL_PROOF", "校外单位证明"),
            (LAB_MANAGER2, "LOAN_SPONSORSHIP", "担保书"),
            (SCHCLERK, "LOAN_RECEIPT", "签收单"),
        ]
        uploaded: list[dict] = []
        for alias, doc_type, label in docs:
            payload = f"{fx.mark} {label} {fx.nonce}".encode("utf-8") * 8
            status, body = fx.client.upload_as(
                alias, f"/asset/loans/{loan_id}/documents/upload",
                files={"file": (f"a19-{doc_type.lower()}-{fx.nonce}.pdf", payload, "application/pdf")},
                params={"documentType": doc_type,
                        "documentName": f"{fx.mark} {label} {fx.nonce}"})
            data = _ok(status, body, f"{alias} 上传{label}")
            document_id = int(data["documentId"])
            fx.doc_ids.append(document_id)
            uploaded.append({"alias": alias, "id": document_id, "type": doc_type,
                             "bytes": payload, "label": label})
            assert "storagePath" not in json.dumps(data, ensure_ascii=False), \
                f"上传响应不得包含裸 storagePath：{_brief(data)}"

        rows = fx.client.db_read(
            "SELECT document_id, document_type, storage_path, file_hash, enabled "
            "FROM asset_loan_document WHERE loan_id=%s AND del_flag='0' ORDER BY document_id",
            (loan_id,))
        assert len(rows) == 3, f"应有 3 条借用附件，实际 {rows}"
        assert [row["document_type"] for row in rows] == [item["type"] for item in uploaded]
        for row in rows:
            assert row["storage_path"] and "/profile/" not in str(row["storage_path"]) \
                and not str(row["storage_path"]).startswith("http"), \
                f"借用附件只存受控相对键：{row['storage_path']}"
            assert row["file_hash"], "附件必须落 SHA-256"

        # 参与人：申请人 / 担保人 / 实验室负责人 / 各级审批人都能列与看
        for alias in (TEACHER, LAB_MANAGER2, LAB_MANAGER, CLERK1, APPR1, SCHAPPR, SCHCLERK):
            status, body = fx.client.api_as(alias, "GET", f"/asset/loans/{loan_id}/documents")
            items = _ok(status, body, f"{alias} 读借用附件列表")
            ids = {int(item["documentId"]) for item in (items or [])}
            assert ids == {item["id"] for item in uploaded}, \
                f"{alias} 应看到全部 3 条借用附件，实际 {sorted(ids)}"
            assert "storagePath" not in json.dumps(items, ensure_ascii=False), \
                f"附件列表不得包含裸 storagePath：{_brief(items)}"

        status, content, _ctype = fx.client.download_as(
            LAB_MANAGER, f"/asset/loans/{loan_id}/documents/{uploaded[0]['id']}/download")
        assert status == 200, f"参与人下载附件应 200，实际 {status}"
        assert content == uploaded[0]["bytes"], "下载字节必须与上传一致（不是占位文件）"

        # 无关学生：列表与下载都不泄露存在性
        status, body = fx.client.api_as(STUDENT, "GET", f"/asset/loans/{loan_id}/documents")
        assert status in (403, 404), f"无关学生读借用附件列表应被挡住，实际 {status} {_brief(body)}"
        status, content, _ctype = fx.client.download_as(
            STUDENT, f"/asset/loans/{loan_id}/documents/{uploaded[0]['id']}/download")
        assert status in (403, 404), f"无关学生下载附件应被挡住，实际 {status}"

        # 跨院管理岗（借用人学院经办）同样不可见
        status, body = fx.client.api_as(CLERK2, "GET", f"/asset/loans/{loan_id}/documents")
        assert status in (403, 404), f"跨院管理岗读借用附件应被挡住，实际 {status} {_brief(body)}"

        # 详情页的附件列表同样脱敏
        detail = fx.detail(loan_id, TEACHER)
        assert "storagePath" not in json.dumps(detail, ensure_ascii=False, default=str), \
            "借用详情不得包含裸 storagePath"
    finally:
        if not fx.policy_initial:
            _ok(*fx.set_policy(False), "关回校外借用")


# ---------------------------------------------------------------- 16 校外终局状态机（越序/取消）


def test_external_sponsor_reject_and_cancel(fx: A19Fixture) -> None:
    """担保拒绝 → REJECTED（不建占用、可另起一单再取消 → CANCELLED），都不留占用。"""
    device = fx.device(16)
    fx.policy_initial = bool(_ok(*fx.policy(), "读校外策略").get("enabled"))
    if not fx.policy_initial:
        _ok(*fx.set_policy(True), "开启校外借用")
    try:
        rejected = fx.new_external_loan(device["device_id"], TEACHER, sponsor=LAB_MANAGER2)
        data = _ok(*fx.sponsor_confirm(rejected, LAB_MANAGER2, decision="REJECT"), "担保人拒绝")
        assert data["status"] == "REJECTED", f"担保拒绝后应 REJECTED，实际 {data}"
        assert fx.loan_row(rejected)["loan_status"] == "REJECTED"
        assert fx.active_occupancies(device["device_id"]) == [], "拒绝不得占用设备"
        status, body = fx.approve(rejected, LAB_MANAGER)
        assert status in (403, 409), f"已拒绝的单不能再审批，实际 {status} {_brief(body)}"

        cancelled = fx.new_external_loan(device["device_id"], TEACHER, sponsor=LAB_MANAGER2)
        version = int(fx.detail(cancelled, TEACHER)["version"])
        data = _ok(*fx.client.api_as(TEACHER, "POST", f"/asset/loans/{cancelled}/cancel", {
            "reason": "计划取消", "version": version, "idempotencyKey": fx.key("cancel"),
        }), "申请人取消校外申请")
        assert data["status"] == "CANCELLED", f"取消后应 CANCELLED，实际 {data}"
        assert fx.active_occupancies(device["device_id"]) == [], "取消不得留下占用"
        assert fx.loan_row(cancelled)["loan_status"] == "CANCELLED"
    finally:
        if not fx.policy_initial:
            _ok(*fx.set_policy(False), "关回校外借用")
