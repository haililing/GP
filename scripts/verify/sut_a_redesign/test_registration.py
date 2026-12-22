"""P4 验收：资产建账、财务记录、初始保管交接、历史补录与旧入口封堵。

对应 business-spec 验收 ID：A01（购置→批准→合同→到货→验收→建账→保管确认全链）、
A11（重复验收/重复建账并发只有一个资产）、A12（资产员不能代财务确认）、
A13（历史补录不编造采购/验收/财务凭证）、A14（保管未确认不可借；学生不能当永久保管）、
A27/A33（旧直接新增/直接改归属入口受控）。

规则：只用真实接口建数据；写库只用于「制造反例状态」（例如把单元状态改回整改中）
与确定性清理，绝不用直接改库来"完成"业务动作。
"""

from __future__ import annotations

import json
import secrets
from decimal import Decimal
from typing import Any

import pytest

from scripts.verify.sut_a_redesign.client import SutClient
from scripts.verify.sut_a_redesign.fixtures import EVIDENCE
from scripts.verify.sut_a_redesign.test_procurement import ProcFixture
from scripts.verify.sut_a_redesign.test_purchase import PurchaseFixture

pytestmark = pytest.mark.p4

SOURCE_INVALID = "ASSET_REGISTRATION_SOURCE_INVALID"
VALUE_MISMATCH = "ASSET_REGISTRATION_VALUE_MISMATCH"
SOURCE_DUPLICATE = "ASSET_SOURCE_DUPLICATE"
FINANCE_DENIED = "ASSET_FINANCE_NOT_AUTHORIZED"
CUSTODY_NOT_RECEIVED = "ASSET_CUSTODY_NOT_RECEIVED"
CUSTODY_WRONG_RECEIVER = "ASSET_CUSTODY_WRONG_RECEIVER"

KEEPER = "teacher01"
LAB_MANAGER = "lab_manager01"
COLLEGE_CLERK = "clerk101"
OTHER_CLERK = "clerk102"
SCHOOL_CLERK = "schclerk"
FINANCE = "finance"


def _brief(body: Any, limit: int = 400) -> str:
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


def _rows(status: int, body: Any, where: str) -> list[dict]:
    """分页接口返回 TableDataInfo（rows/total 在顶层），与 AjaxResult 的 data 不同。"""
    assert status == 200 and isinstance(body, dict) and body.get("code") == 200, \
        f"{where} 应成功，实际 HTTP {status} {_brief(body)}"
    rows = body.get("rows")
    assert isinstance(rows, list), f"{where} 缺少 rows[]，实际键 {sorted(body)}"
    return rows


def _denied(status: int, body: Any, codes: tuple[str, ...], where: str,
            http: tuple[int, ...] = (403, 409)) -> str | None:
    assert status in http, f"{where} 应被拒绝（HTTP {http}），实际 {status} {_brief(body)}"
    code = _error_code(body)
    # 菜单层 @PreAuthorize 先挡（403）时没有业务错误码；这是「能力没给」而不是「没测到」
    if status == 403 and code is None:
        return None
    assert code in codes, f"{where} 的错误码应为 {codes} 之一，实际 {code} / {_brief(body)}"
    return code


class RegFixture:
    """P4 夹具：复用 P2/P3 真实链路拿到「验收合格候选」，再走建账/财务/保管。"""

    def __init__(self, client, run_key: str, proc: ProcFixture):
        self.client = client
        self.run_key = run_key
        self.proc = proc
        self.pf = proc.pf
        self.mark = f"AI_AUTO_TEST_AREDESIGN_{run_key}"
        self._seq = 0
        self.registration_ids: list[int] = []
        self.device_ids: list[int] = []
        self.change_ids: list[int] = []
        self.record_ids: list[int] = []
        self.unit_ids: list[int] = []
        self.device_baseline = int(client.db_scalar("SELECT COUNT(*) FROM asset_device") or 0)

    # ---------------- 基础 ----------------
    def key(self, name: str) -> str:
        self._seq += 1
        return f"{self.run_key}-{name}-{self._seq}"

    def uid(self, alias: str) -> int:
        return int(self.client.user_id(self.client.runtime.creds(alias)[0]))

    def reg_row(self, registration_id: int) -> dict:
        rows = self.client.db_read(
            "SELECT registration_id, registration_code, candidate_id, unit_id, status, version, "
            "amount, base_amount, extra_amount, asset_code, device_id, keeper_user_id, lab_id, "
            "department_id, college_id, purchase_id, purchase_version_id, contract_id, acceptance_id "
            "FROM asset_registration WHERE registration_id=%s", (registration_id,))
        assert rows, f"建账单 {registration_id} 不存在"
        return rows[0]

    def registration_version(self, registration_id: int, alias: str = COLLEGE_CLERK) -> int:
        status, body = self.client.api_as(alias, "GET", f"/asset/registrations/{registration_id}")
        data = _ok(status, body, f"读建账详情 {registration_id}")
        return int(data["version"])

    # ---------------- 造一条「合格候选」 ----------------
    def candidate(self, suffix: str = "", total: float = 9000.0) -> dict:
        ap = self.proc.approved_purchase(total=total, quantity=1, suffix=f"-p4{suffix}")
        created = self.proc.create_procurement(ap)
        procurement_id = int(created["procurementId"])
        self.proc.assign(procurement_id)
        lines = self.proc.lines_for(ap, 1)
        contract_id = self.proc.activate_contract(procurement_id, lines)
        contract_lines = self.proc.contract_lines(procurement_id)
        line_id = int(contract_lines[0]["lineId"])
        receipt = self.proc.register_receipt(procurement_id, line_id, 1, prefix=f"P4{suffix or 'A'}")
        receipt_id = int(receipt["receiptId"])
        unit_id = int(receipt["unitIds"][0])
        self.proc.accept_unit(receipt_id, unit_id)
        rows = [c for c in self.proc.candidates(procurement_id) if int(c["unitId"]) == unit_id]
        assert rows, "验收合格后没有生成建账候选（P3 规则 7）"
        cand = rows[0]
        assert cand["status"] == "PENDING", f"新建候选应为 PENDING，实际 {cand['status']}"
        if unit_id not in self.unit_ids:
            self.unit_ids.append(unit_id)
        return {
            "candidateId": int(cand["candidateId"]),
            "unitId": unit_id,
            "acceptanceId": int(cand["acceptanceId"]),
            "procurementId": procurement_id,
            "contractId": contract_id,
            "contractLineId": line_id,
            "receiptId": receipt_id,
            "collegeId": int(cand["collegeId"]),
            "labId": int(cand["labId"] or 1),
            "amount": Decimal(str(cand["amount"])),
            "unitPrice": Decimal(str(cand["unitPrice"])),
            "serialNo": cand.get("serialNo"),
            "itemName": cand.get("itemName"),
        }

    # ---------------- 建账 ----------------
    def draft_body(self, cand: dict, **overrides: Any) -> dict:
        body = {
            "candidateId": cand["candidateId"],
            "deviceName": f"{self.mark} 建账设备 {cand['unitId']}",
            "categoryId": 1,
            "departmentId": 103,
            "labId": cand["labId"],
            "location": f"AI-P4-LAB-{cand['labId']}",
            "keeperUserId": self.uid(KEEPER),
            "accessoryNote": f"{self.mark} 配件：电源线 2 根、说明书 1 份",
            "accessories": [
                {"name": "电源线", "spec": "国标 1.5m", "quantity": 2, "unit": "根"},
                {"name": "说明书", "quantity": 1, "unit": "份"},
            ],
            "purchaseDate": "2026-12-05",
            "warrantyUntil": "2028-12-05",
            "idempotencyKey": self.key("reg-draft"),
        }
        body.update(overrides)
        return body

    def draft(self, cand: dict, alias: str = COLLEGE_CLERK, expect_ok: bool = True,
              **overrides: Any) -> Any:
        status, body = self.client.api_as(alias, "POST", "/asset/registrations",
                                          self.draft_body(cand, **overrides))
        if not expect_ok:
            return status, body
        data = _ok(status, body, "建账草拟")
        registration_id = int(data["registrationId"])
        if registration_id not in self.registration_ids:
            self.registration_ids.append(registration_id)
        return data

    def submit(self, registration_id: int, alias: str = COLLEGE_CLERK,
               version: int | None = None) -> dict:
        body_version = self.registration_version(registration_id, alias) if version is None else version
        status, body = self.client.api_as(
            alias, "POST", f"/asset/registrations/{registration_id}/submit",
            {"version": body_version, "idempotencyKey": self.key("reg-submit")})
        return _ok(status, body, "建账提交复核")

    def confirm(self, registration_id: int, alias: str = SCHOOL_CLERK,
                decision: str = "CONFIRM", comment: str = "资料齐全，同意建账",
                version: int | None = None, expect_ok: bool = True) -> Any:
        body_version = self.registration_version(registration_id) if version is None else version
        status, body = self.client.api_as(
            alias, "POST", f"/asset/registrations/{registration_id}/confirm",
            {"decision": decision, "comment": comment, "version": body_version,
             "idempotencyKey": self.key(f"reg-confirm-{decision}")})
        if not expect_ok:
            return status, body
        data = _ok(status, body, f"建账复核 {decision}")
        if data.get("deviceId") and int(data["deviceId"]) not in self.device_ids:
            self.device_ids.append(int(data["deviceId"]))
        return data

    def register_ok(self, cand: dict, confirm_alias: str = SCHOOL_CLERK) -> dict:
        """草拟 → 提交 → 复核生效，返回 {registrationId, deviceId, assetCode, ...}。"""
        draft = self.draft(cand)
        registration_id = int(draft["registrationId"])
        self.submit(registration_id)
        confirmed = self.confirm(registration_id, alias=confirm_alias)
        return {"registrationId": registration_id, **confirmed}

    def device_row(self, device_id: int) -> dict:
        rows = self.client.db_read(
            "SELECT device_id, asset_code, device_name, lab_id, department_id, keeper_user_id, location, "
            "purchase_price, device_status, source_type, source_unit_id, source_acceptance_id, "
            "source_procurement_id, source_contract_id, source_purchase_id, purchase_version_id, "
            "registration_id, lifecycle_status, service_status, custody_status "
            "FROM asset_device WHERE device_id=%s", (device_id,))
        assert rows, f"设备 {device_id} 不存在"
        return rows[0]

    # ---------------- 财务 ----------------
    def finance_create(self, registration_id: int, amount: Decimal | str,
                       kind: str = "ASSET_POSTING", external_ref: str | None = None,
                       alias: str = FINANCE, expect_ok: bool = True) -> Any:
        status, body = self.client.api_as(alias, "POST", "/asset/finance-records", {
            "recordKind": kind,
            "registrationId": registration_id,
            "amount": str(amount),
            "occurredAt": "2026-12-07",
            "externalRef": external_ref or f"{self.mark}-POSTING-{registration_id}",
            "evidenceNote": f"{self.mark} 财务入账凭证",
            "idempotencyKey": self.key(f"fin-{kind}"),
        })
        if not expect_ok:
            return status, body
        data = _ok(status, body, "登记财务记录")
        if data.get("recordId") and int(data["recordId"]) not in self.record_ids:
            self.record_ids.append(int(data["recordId"]))
        return data

    def finance_confirm(self, record_id: int, alias: str = FINANCE, decision: str = "CONFIRM",
                        comment: str = "凭证与金额核对一致", version: int | None = None,
                        expect_ok: bool = True) -> Any:
        if version is None:
            version = int(self.client.db_scalar(
                "SELECT version FROM asset_finance_record WHERE record_id=%s", (record_id,)))
        status, body = self.client.api_as(
            alias, "POST", f"/asset/finance-records/{record_id}/confirm",
            {"decision": decision, "comment": comment, "version": version,
             "idempotencyKey": self.key(f"fin-confirm-{decision}")})
        if not expect_ok:
            return status, body
        return _ok(status, body, f"财务确认 {decision}")

    # ---------------- 保管 ----------------
    def custody_create(self, device_id: int, registration_id: int | None = None,
                       to_keeper: str = KEEPER, alias: str = COLLEGE_CLERK,
                       corrected_from: int | None = None, expect_ok: bool = True,
                       reason: str | None = None) -> Any:
        status, body = self.client.api_as(alias, "POST", "/asset/custody-changes", {
            "deviceId": device_id,
            "registrationId": registration_id,
            "toLabId": None,
            "toKeeperUserId": self.uid(to_keeper),
            "toLocation": f"AI-P4-SHELF-{device_id}",
            "reason": reason or f"{self.mark} 初始保管交接",
            "correctedFromId": corrected_from,
            "idempotencyKey": self.key("custody-create"),
        })
        if not expect_ok:
            return status, body
        data = _ok(status, body, "发起保管交接")
        if data.get("changeId") and int(data["changeId"]) not in self.change_ids:
            self.change_ids.append(int(data["changeId"]))
        return data

    def custody_version(self, change_id: int, alias: str = COLLEGE_CLERK) -> int:
        status, body = self.client.api_as(alias, "GET", f"/asset/custody-changes/{change_id}")
        data = _ok(status, body, f"读交接详情 {change_id}")
        return int(data["version"])

    def custody_submit(self, change_id: int, alias: str = COLLEGE_CLERK,
                       expect_ok: bool = True) -> Any:
        status, body = self.client.api_as(
            alias, "POST", f"/asset/custody-changes/{change_id}/submit",
            {"version": self.custody_version(change_id, alias), "idempotencyKey": self.key("custody-submit")})
        if not expect_ok:
            return status, body
        return _ok(status, body, "提交保管交接")

    def custody_handover(self, change_id: int, alias: str = LAB_MANAGER,
                         expect_ok: bool = True) -> Any:
        status, body = self.client.api_as(
            alias, "POST", f"/asset/custody-changes/{change_id}/handover",
            {"version": self.custody_version(change_id, alias), "handoverNote": f"{self.mark} 实物已点交",
             "idempotencyKey": self.key("custody-handover")})
        if not expect_ok:
            return status, body
        return _ok(status, body, "确认安排并交出")

    def custody_receive(self, change_id: int, alias: str = KEEPER, decision: str = "RECEIVE",
                        comment: str = "实物与配件核对无误", expect_ok: bool = True,
                        version_alias: str | None = None) -> Any:
        # 版本用「能读到这条单」的身份取：被拒的调用方（例如同实验室另一人）读详情本来就该 404
        read_alias = version_alias or (alias if expect_ok else COLLEGE_CLERK)
        status, body = self.client.api_as(
            alias, "POST", f"/asset/custody-changes/{change_id}/receive",
            {"decision": decision, "comment": comment,
             "version": self.custody_version(change_id, read_alias),
             "idempotencyKey": self.key(f"custody-{decision}")})
        if not expect_ok:
            return status, body
        return _ok(status, body, f"保管{decision}")

    # ---------------- 证据与清理 ----------------
    def write_evidence(self, extra: dict | None = None) -> str:
        EVIDENCE.mkdir(parents=True, exist_ok=True)
        path = EVIDENCE / f"p4-fixtures-{self.run_key}.json"
        payload = {
            "runKey": self.run_key,
            "registrations": self.registration_ids,
            "devices": self.device_ids,
            "custodyChanges": self.change_ids,
            "financeRecords": self.record_ids,
            "units": self.unit_ids,
            "deviceBaseline": self.device_baseline,
        }
        if extra:
            payload.update(extra)
        path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        return str(path)

    def cleanup(self) -> dict:
        counts: dict[str, Any] = {"evidence": self.write_evidence()}
        client = self.client
        reg_ids = list(self.registration_ids)
        dev_ids = list(self.device_ids)
        unit_ids = list(self.unit_ids)

        def ph(items: list[int]) -> str:
            return ",".join(["%s"] * len(items))

        # 1) 先删 P4 自己的子表（外键靠关系维护，顺序仍然按依赖来）
        if dev_ids:
            counts["accessory"] = client.db_exec(
                f"DELETE FROM asset_device_accessory WHERE device_id IN ({ph(dev_ids)})", dev_ids)
            counts["custody_change"] = client.db_exec(
                f"DELETE FROM asset_custody_change WHERE device_id IN ({ph(dev_ids)})", dev_ids)
            counts["device_loan"] = client.db_exec(
                f"DELETE FROM asset_loan WHERE device_id IN ({ph(dev_ids)})", dev_ids)
        if reg_ids:
            counts["finance_by_reg"] = client.db_exec(
                f"DELETE FROM asset_finance_record WHERE registration_id IN ({ph(reg_ids)})", reg_ids)
            counts["registration_event"] = client.db_exec(
                f"DELETE FROM asset_registration_event WHERE registration_id IN ({ph(reg_ids)})", reg_ids)
            counts["registration"] = client.db_exec(
                f"DELETE FROM asset_registration WHERE registration_id IN ({ph(reg_ids)})", reg_ids)
        if dev_ids:
            # 候选的 device_id 指向即将删除的资产，先回退成 PENDING 再交给 P3 夹具删候选
            client.db_exec(
                f"UPDATE asset_registration_candidate SET status='PENDING', device_id=NULL "
                f"WHERE device_id IN ({ph(dev_ids)})", dev_ids)
            counts["device"] = client.db_exec(
                f"DELETE FROM asset_device WHERE device_id IN ({ph(dev_ids)})", dev_ids)
        # 遗留：按标识兜底（失败用例可能提前创建了草稿但没有 device）
        counts["device_by_mark"] = client.db_exec(
            "DELETE FROM asset_device WHERE asset_code LIKE %s OR device_name LIKE %s",
            (self.mark + "%", self.mark + "%"))
        if unit_ids:
            counts["registration_by_unit"] = client.db_exec(
                f"DELETE FROM asset_registration WHERE unit_id IN ({ph(unit_ids)})", unit_ids)
            counts["custody_by_unit"] = client.db_exec(
                f"DELETE FROM asset_custody_change WHERE device_id IN "
                f"(SELECT device_id FROM asset_device WHERE source_unit_id IN ({ph(unit_ids)}))", unit_ids)

        # 2) 其余（候选/验收/到货/合同/采购/申请/额度）交给 P3/P2 夹具
        proc_counts = self.proc.cleanup()
        counts.update({f"p3_{k}": v for k, v in proc_counts.items()})

        counts["remaining_registration"] = int(client.db_scalar(
            f"SELECT COUNT(*) FROM asset_registration WHERE unit_id IN ({ph(unit_ids)})", unit_ids) or 0) \
            if unit_ids else 0
        counts["remaining_device"] = int(client.db_scalar(
            "SELECT COUNT(*) FROM asset_device WHERE device_name LIKE %s",
            (self.mark + "%",)) or 0)
        counts["remaining_marked_device"] = int(client.db_scalar(
            "SELECT COUNT(*) FROM asset_device WHERE asset_code LIKE %s OR device_name LIKE %s",
            (self.mark + "%", self.mark + "%")) or 0)
        counts["device_count"] = int(client.db_scalar("SELECT COUNT(*) FROM asset_device") or 0)
        counts["device_baseline"] = self.device_baseline
        counts["new_devices"] = counts["device_count"] - self.device_baseline
        counts["remaining_custody"] = int(client.db_scalar(
            "SELECT COUNT(*) FROM asset_custody_change WHERE change_code LIKE %s", ("CUS-%",)) or 0) \
            if self.change_ids else 0
        return counts


@pytest.fixture(scope="module")
def flow(client):
    run_key = "P4" + secrets.token_hex(4).upper()
    purchase_fixture = PurchaseFixture(client, run_key)
    proc = ProcFixture(client, run_key, purchase_fixture)
    fixture = RegFixture(client, run_key, proc)
    yield fixture
    result = fixture.cleanup()
    print("cleanup:", json.dumps(result, ensure_ascii=False, default=str))
    assert result["remaining_marked_device"] == 0, f"P4 夹具设备未清理干净: {result}"
    # P3 夹具自己保证 remaining_total=0（候选/单元/合同/采购全清）


# --------------------------------------------------------------------------- #
# 1. 正常建账：一台合格单元 → 一台资产，来源链与价值可核对（A01）
# --------------------------------------------------------------------------- #
def test_normal_registration_creates_one_traceable_asset(client, flow):
    cand = flow.candidate("-ok")
    draft = flow.draft(cand)
    registration_id = int(draft["registrationId"])
    draft_row = flow.reg_row(registration_id)
    assert draft_row["status"] == "DRAFT", draft_row
    assert Decimal(str(draft_row["amount"])) == cand["amount"], \
        f"草稿金额应等于候选（合同分配）金额 {cand['amount']}，实际 {draft_row['amount']}"
    assert draft_row["unit_id"] == cand["unitId"]

    flow.submit(registration_id)
    assert flow.reg_row(registration_id)["status"] == "SUBMITTED"

    confirmed = flow.confirm(registration_id)
    device_id = int(confirmed["deviceId"])
    asset_code = confirmed["assetCode"]
    assert confirmed["status"] == "CONFIRMED"
    assert asset_code.startswith("ASSET-"), f"资产编号格式应为 ASSET-年份-序号，实际 {asset_code}"

    device = flow.device_row(device_id)
    assert device["source_type"] == "PURCHASE", device
    assert device["source_unit_id"] == cand["unitId"], "资产必须能追溯到到货实物单元"
    assert device["source_acceptance_id"] == cand["acceptanceId"], "资产必须能追溯到验收记录"
    assert device["source_procurement_id"] == cand["procurementId"]
    assert device["source_contract_id"] == cand["contractId"]
    assert device["registration_id"] == registration_id
    assert device["lifecycle_status"] == "REGISTERED"
    assert device["custody_status"] == "PENDING", "新资产在保管接收前必须是 PENDING"
    assert device["device_status"] == "IN_STOCK", "未接收的资产不能直接进入在用"
    assert Decimal(str(device["purchase_price"])) == cand["amount"], "入账价值应等于候选金额"
    assert device["keeper_user_id"] == flow.uid(KEEPER)
    assert device["lab_id"] == cand["labId"] and device["department_id"] == 103

    # 申请版本可回查：设备 → 采购 → 申请批准版本
    purchase = client.db_read(
        "SELECT p.purchase_id, pu.status, pu.approved_version, pv.version_id, pv.version_no "
        "FROM asset_procurement p JOIN asset_purchase pu ON pu.purchase_id=p.purchase_id "
        "JOIN asset_purchase_version pv ON pv.purchase_id=pu.purchase_id AND pv.version_no=pu.approved_version "
        "WHERE p.procurement_id=%s", (cand["procurementId"],))
    assert purchase, "来源采购/申请不存在"
    assert purchase[0]["status"] == "APPROVED"
    assert device["purchase_version_id"] == purchase[0]["version_id"], \
        "资产记录的批准版本必须等于申请实际批准版本"

    # 候选被消费；一台单元只能有一条资产
    cand_row = client.db_read(
        "SELECT status, device_id FROM asset_registration_candidate WHERE candidate_id=%s",
        (cand["candidateId"],))
    assert cand_row[0]["status"] == "REGISTERED" and int(cand_row[0]["device_id"]) == device_id
    assert int(client.db_scalar(
        "SELECT COUNT(*) FROM asset_device WHERE source_unit_id=%s", (cand["unitId"],))) == 1

    # 配件随建账落到资产上
    accessories = client.db_read(
        "SELECT accessory_name, quantity FROM asset_device_accessory WHERE device_id=%s", (device_id,))
    assert {r["accessory_name"] for r in accessories} == {"电源线", "说明书"}, accessories

    # 详情页能看到完整来源链与时间线
    status, body = client.api_as(COLLEGE_CLERK, "GET", f"/asset/registrations/{registration_id}")
    detail = _ok(status, body, "建账详情")
    assert detail["registration"]["status"] == "CONFIRMED"
    source = detail.get("source") or {}
    assert int(source["unitId"]) == cand["unitId"]
    assert source["purchaseStatus"] == "APPROVED"
    assert [e["action"] for e in detail["timeline"]] == ["DRAFT", "SUBMIT", "CONFIRM"], detail["timeline"]
    assert detail["device"]["custodyStatus"] == "PENDING"


# --------------------------------------------------------------------------- #
# 2. 失败/不合格单元不能建账；成功后失败不留半成品（A11/A35）
# --------------------------------------------------------------------------- #
def test_failed_unit_cannot_register_and_failure_rolls_back(client, flow):
    cand = flow.candidate("-failed")
    registration_id = int(flow.draft(cand)["registrationId"])

    # 制造反例状态：该单元重新进入整改（真实验收链路里由 FAIL 结论产生）
    client.db_exec("UPDATE asset_receipt_unit SET status='RECTIFYING' WHERE unit_id=%s", (cand["unitId"],))
    try:
        # 已存在的草稿提交复核时必须被拒：单元不是 ACCEPTED
        status, body = client.api_as(
            COLLEGE_CLERK, "POST", f"/asset/registrations/{registration_id}/submit",
            {"version": flow.reg_row(registration_id)["version"], "idempotencyKey": flow.key("bad-submit")})
        _denied(status, body, (SOURCE_INVALID,), "单元整改中提交建账复核")
        assert flow.reg_row(registration_id)["status"] == "DRAFT"

        # 新候选也不能建账（同一单元的另一条候选路径）
        status, body = flow.draft(cand, expect_ok=False)
        assert status in (409, 403), f"整改单元不应能建账，实际 {status} {_brief(body)}"
        assert flow.reg_row(registration_id)["status"] == "DRAFT"
        assert int(client.db_scalar(
            "SELECT COUNT(*) FROM asset_device WHERE source_unit_id=%s", (cand["unitId"],))) == 0
    finally:
        client.db_exec("UPDATE asset_receipt_unit SET status='ACCEPTED' WHERE unit_id=%s", (cand["unitId"],))

    # 恢复后提交成功，但**复核前**把单元再次改为整改：确认必须失败且不留半成品
    flow.submit(registration_id)
    client.db_exec("UPDATE asset_receipt_unit SET status='RECTIFYING' WHERE unit_id=%s", (cand["unitId"],))
    before_devices = int(client.db_scalar("SELECT COUNT(*) FROM asset_device") or 0)
    try:
        status, body = flow.confirm(registration_id, expect_ok=False)
        _denied(status, body, (SOURCE_INVALID,), "单元整改中复核生效")
        row = flow.reg_row(registration_id)
        assert row["status"] == "SUBMITTED", "失败后建账单必须保持待复核（不能半成品生效）"
        assert row["device_id"] is None
        assert int(client.db_scalar("SELECT COUNT(*) FROM asset_device") or 0) == before_devices
        assert int(client.db_scalar(
            "SELECT COUNT(*) FROM asset_registration_candidate WHERE candidate_id=%s AND status='PENDING'",
            (cand["candidateId"],))) == 1
        assert int(client.db_scalar(
            "SELECT COUNT(*) FROM asset_registration_event "
            "WHERE registration_id=%s AND action='CONFIRM'", (registration_id,))) == 0
    finally:
        client.db_exec("UPDATE asset_receipt_unit SET status='ACCEPTED' WHERE unit_id=%s", (cand["unitId"],))

    # 正向对照：同样是这条建账单，恢复后必须能生效
    confirmed = flow.confirm(registration_id)
    assert confirmed["status"] == "CONFIRMED" and confirmed["deviceId"]


# --------------------------------------------------------------------------- #
# 3. 跨学院/越范围：别院资产员看不到、也建不了（A05/A12）
# --------------------------------------------------------------------------- #
def test_cross_college_registration_denied(client, flow):
    cand = flow.candidate("-scope")
    status, body = flow.draft(cand, alias=OTHER_CLERK, expect_ok=False)
    _denied(status, body, ("ASSET_NOT_FOUND", "ASSET_FORBIDDEN"), "别院资产员为外院候选建账",
            http=(403, 404))
    assert int(client.db_scalar(
        "SELECT COUNT(*) FROM asset_registration WHERE candidate_id=%s", (cand["candidateId"],))) == 0

    registration_id = int(flow.draft(cand)["registrationId"])
    # 列表按范围裁剪：101 的建账单不出现在 102 的列表里
    status, body = client.api_as(OTHER_CLERK, "GET", "/asset/registrations",
                                 params={"status": "DRAFT", "pageNum": 1, "pageSize": 200})
    rows = _rows(status, body, "别院建账列表")
    assert all(int(r["registrationId"]) != registration_id for r in rows), "越范围泄露了建账单"
    # 详情同样 404（不是 200 + 空字段）
    status, body = client.api_as(OTHER_CLERK, "GET", f"/asset/registrations/{registration_id}")
    assert status == 404, f"别院读详情应 404，实际 {status} {_brief(body)}"

    # 越权复核：学院资产员没有 REGISTRATION_CONFIRM 能力
    flow.submit(registration_id)
    status, body = flow.confirm(registration_id, alias=COLLEGE_CLERK, expect_ok=False)
    _denied(status, body, ("ASSET_FORBIDDEN",), "学院资产员自己复核生效")
    # 纯 admin 也不能替学校经办确认（无业务能力）
    status, body = flow.confirm(registration_id, alias="admin", expect_ok=False)
    assert status in (403, 404), f"纯 admin 不应能复核生效，实际 {status} {_brief(body)}"
    flow.confirm(registration_id)


# --------------------------------------------------------------------------- #
# 4. 并发重复建账：只有一条资产、一条候选消费、一条时间线（A11）
# --------------------------------------------------------------------------- #
def test_concurrent_duplicate_registration_single_asset(client, flow):
    cand = flow.candidate("-race")
    registration_id = int(flow.draft(cand)["registrationId"])
    flow.submit(registration_id)
    version = flow.reg_row(registration_id)["version"]

    def action(thread_client: SutClient, index: int):
        return thread_client.api_as(
            SCHOOL_CLERK, "POST", f"/asset/registrations/{registration_id}/confirm",
            {"decision": "CONFIRM", "comment": f"并发复核 {index}", "version": version,
             "idempotencyKey": f"{flow.mark}-race-{index}"})

    results = flow.proc.run_concurrently(SCHOOL_CLERK, 4, action)
    successes = [r for r in results if isinstance(r, tuple) and r[0] == 200 and (r[1] or {}).get("code") == 200]
    failures = [r for r in results if r not in successes]
    assert len(successes) == 1, f"并发重复建账应只有一条成功: {results}"
    codes = {_error_code(r[1]) for r in failures if isinstance(r, tuple)}
    assert codes <= {"ASSET_VERSION_CONFLICT", "ASSET_STATE_CONFLICT", "ASSET_SOURCE_DUPLICATE"}, \
        f"失败原因必须是可解释的冲突，实际 {codes}"

    assert int(client.db_scalar(
        "SELECT COUNT(*) FROM asset_device WHERE source_unit_id=%s", (cand["unitId"],))) == 1
    row = flow.reg_row(registration_id)
    assert row["status"] == "CONFIRMED"
    assert int(client.db_scalar(
        "SELECT COUNT(*) FROM asset_registration_event WHERE registration_id=%s AND action='CONFIRM'",
        (registration_id,))) == 1, "重复请求不应留下第二条生效事件"
    assert int(client.db_scalar(
        "SELECT COUNT(*) FROM asset_registration_candidate WHERE candidate_id=%s AND status='REGISTERED'",
        (cand["candidateId"],))) == 1
    # 同键同参重放：另起一条建账，用同一个键连发两次，第二次必须拿回原结果而不是 409
    replay_cand = flow.candidate("-race-idem")
    replay_reg = int(flow.draft(replay_cand)["registrationId"])
    flow.submit(replay_reg)
    replay_version = flow.reg_row(replay_reg)["version"]
    replay_key = f"{flow.mark}-race-idem"
    payload = {"decision": "CONFIRM", "comment": "幂等重放验证", "version": replay_version,
               "idempotencyKey": replay_key}
    status, first_body = client.api_as(SCHOOL_CLERK, "POST",
                                       f"/asset/registrations/{replay_reg}/confirm", payload)
    _ok(status, first_body, "第一次复核")
    first_device = int(first_body["data"]["deviceId"])
    status, second_body = client.api_as(SCHOOL_CLERK, "POST",
                                        f"/asset/registrations/{replay_reg}/confirm", payload)
    assert status == 200 and second_body.get("code") == 200, \
        f"同键同参重放应返回原结果，实际 {status} {_brief(second_body)}"
    assert int(second_body["data"]["deviceId"]) == first_device, "重放必须返回同一台资产"
    assert int(client.db_scalar(
        "SELECT COUNT(*) FROM asset_device WHERE source_unit_id=%s", (replay_cand["unitId"],))) == 1
    assert int(client.db_scalar(
        "SELECT COUNT(*) FROM asset_registration_event WHERE registration_id=%s AND action='CONFIRM'",
        (replay_reg,))) == 1, "重放不应重复写生效事件"


# --------------------------------------------------------------------------- #
# 5. 财务：只有财务能登记/确认；入账金额必须等于资产入账价值（A12）
# --------------------------------------------------------------------------- #
def test_finance_only_finance_can_confirm(client, flow):
    cand = flow.candidate("-finance")
    registered = flow.register_ok(cand)
    registration_id = int(registered["registrationId"])
    device_id = int(registered["deviceId"])
    amount = flow.reg_row(registration_id)["amount"]

    # 非财务：登记与确认都 403（资产员、学校经办、学院审批人、纯 admin）
    for alias in (COLLEGE_CLERK, SCHOOL_CLERK, "appr101", "admin"):
        status, body = flow.finance_create(registration_id, amount, alias=alias, expect_ok=False)
        _denied(status, body, ("ASSET_FORBIDDEN", FINANCE_DENIED), f"{alias} 登记财务记录", http=(403,))
    status, body = client.api_as(SCHOOL_CLERK, "GET", "/asset/finance-records",
                                 params={"pageNum": 1, "pageSize": 5})
    # 学校经办可以读（只读），但不能登记/确认
    assert status == 200 and body.get("code") == 200, body

    record = flow.finance_create(registration_id, amount)
    record_id = int(record["recordId"])
    for alias in (COLLEGE_CLERK, SCHOOL_CLERK, "appr101", "admin"):
        status, body = flow.finance_confirm(record_id, alias=alias, expect_ok=False)
        _denied(status, body, ("ASSET_FORBIDDEN", FINANCE_DENIED), f"{alias} 确认财务记录", http=(403,))
    assert client.db_scalar("SELECT status FROM asset_finance_record WHERE record_id=%s",
                            (record_id,)) == "PENDING"

    confirmed = flow.finance_confirm(record_id)
    assert confirmed["status"] == "CONFIRMED"
    row = client.db_read("SELECT amount, confirmed_by, record_kind, device_id FROM asset_finance_record "
                         "WHERE record_id=%s", (record_id,))[0]
    assert Decimal(str(row["amount"])) == Decimal(str(amount))
    assert int(row["confirmed_by"]) == flow.uid(FINANCE)
    assert int(row["device_id"]) == device_id

    # 入账金额不能与资产价值脱钩
    status, body = flow.finance_create(registration_id, Decimal(str(amount)) + Decimal("100"),
                                       external_ref=f"{flow.mark}-BAD-POSTING", expect_ok=False)
    _denied(status, body, (VALUE_MISMATCH,), "入账金额与资产价值不一致", http=(409,))

    # 同一外部凭证号不能重复入账（外部凭证重复引用按业务校验）
    used_ref = f"{flow.mark}-POSTING-{registration_id}"
    status, body = client.api_as(FINANCE, "POST", "/asset/finance-records", {
        "recordKind": "ASSET_POSTING", "registrationId": registration_id,
        "amount": str(amount), "occurredAt": "2026-12-07", "externalRef": used_ref,
        "evidenceNote": f"{flow.mark} 重复凭证", "idempotencyKey": flow.key("fin-dup")})
    assert status == 409, f"重复外部凭证应 409，实际 {status} {_brief(body)}"


# --------------------------------------------------------------------------- #
# 6. 未接收不能借；接收后才可以（A14）
# --------------------------------------------------------------------------- #
def test_unreceived_device_cannot_be_borrowed(client, flow):
    cand = flow.candidate("-borrow")
    registered = flow.register_ok(cand)
    device_id = int(registered["deviceId"])

    loan_body = {
        "deviceId": device_id,
        "purpose": f"{flow.mark} 借用（保管未接收）",
        "borrowTime": "2027-03-01 09:00:00",
        "expectedReturnTime": "2027-03-05 09:00:00",
    }
    status, body = client.api_as(KEEPER, "POST", "/asset/loan", loan_body)
    assert status == 409 and _error_code(body) == CUSTODY_NOT_RECEIVED, \
        f"保管未接收应拒绝借用（{CUSTODY_NOT_RECEIVED}），实际 {status} {_brief(body)}"
    assert int(client.db_scalar("SELECT COUNT(*) FROM asset_loan WHERE device_id=%s", (device_id,))) == 0, \
        "被拒绝的借用不应留下单据"

    change = flow.custody_create(device_id, registration_id=int(registered["registrationId"]))
    change_id = int(change["changeId"])
    flow.custody_submit(change_id)
    # 交出前后：仍然不能借（接收人是最后一道门）。每次改用途，避免撞上平台的防重复提交
    status, body = client.api_as(KEEPER, "POST", "/asset/loan", {**loan_body, "purpose": f"{flow.mark} 借用-提交后"})
    assert status == 409 and _error_code(body) == CUSTODY_NOT_RECEIVED, _brief(body)
    flow.custody_handover(change_id)
    status, body = client.api_as(KEEPER, "POST", "/asset/loan", {**loan_body, "purpose": f"{flow.mark} 借用-交出后"})
    assert status == 409 and _error_code(body) == CUSTODY_NOT_RECEIVED, _brief(body)

    received = flow.custody_receive(change_id)
    assert received["status"] == "COMPLETED"
    device = flow.device_row(device_id)
    assert device["custody_status"] == "RECEIVED" and device["device_status"] == "IN_USE"
    history = client.db_read(
        "SELECT from_keeper_user_id, to_keeper_user_id, changed_by, change_reason "
        "FROM asset_device_custody WHERE device_id=%s", (device_id,))
    assert len(history) == 1, f"接收应追加一条保管历史，实际 {history}"
    assert int(history[0]["to_keeper_user_id"]) == flow.uid(KEEPER)
    assert int(history[0]["changed_by"]) == flow.uid(KEEPER), "历史必须记录实际操作者（本人）"

    # 接收后可以创建借用申请（旧借出动作仍由 P5 接管，这里只验证门禁通过）
    status, body = client.api_as(KEEPER, "POST", "/asset/loan",
                                 {**loan_body, "purpose": f"{flow.mark} 借用-接收后"})
    assert status == 200 and body.get("code") == 200, f"保管接收后应可提交借用: {_brief(body)}"


# --------------------------------------------------------------------------- #
# 7. 拒收 → 纠正后重新交接（A14/A35）
# --------------------------------------------------------------------------- #
def test_custody_reject_then_corrected_reinitiate(client, flow):
    cand = flow.candidate("-reject")
    registered = flow.register_ok(cand)
    device_id = int(registered["deviceId"])

    first = flow.custody_create(device_id, registration_id=int(registered["registrationId"]))
    first_id = int(first["changeId"])
    flow.custody_submit(first_id)
    flow.custody_handover(first_id)

    # 非本人不能接收（同实验室另一个人不行）
    status, body = flow.custody_receive(first_id, alias="technician01", expect_ok=False)
    _denied(status, body, (CUSTODY_WRONG_RECEIVER, "ASSET_FORBIDDEN"), "非保管人代替接收")

    rejected = flow.custody_receive(first_id, decision="REJECT", comment="=配件少一根电源线，拒收")
    assert rejected["status"] == "CANCELLED"
    assert rejected["deviceCustodyStatus"] == "PENDING"
    row = client.db_read("SELECT status, reject_reason, rejected_by FROM asset_custody_change "
                         "WHERE change_id=%s", (first_id,))[0]
    assert row["status"] == "CANCELLED" and "配件" in (row["reject_reason"] or "")
    assert int(row["rejected_by"]) == flow.uid(KEEPER)
    assert flow.device_row(device_id)["custody_status"] == "PENDING"

    # 纠正后重新发起：指向被拒那条，历史保留
    second = flow.custody_create(device_id, registration_id=int(registered["registrationId"]),
                                 corrected_from=first_id)
    second_id = int(second["changeId"])
    assert client.db_scalar("SELECT corrected_from_id FROM asset_custody_change WHERE change_id=%s",
                            (second_id,)) == first_id
    flow.custody_submit(second_id)
    flow.custody_handover(second_id)
    done = flow.custody_receive(second_id, comment="配件补齐，接收")
    assert done["status"] == "COMPLETED"
    assert flow.device_row(device_id)["custody_status"] == "RECEIVED"
    # 两条交接都保留
    assert int(client.db_scalar("SELECT COUNT(*) FROM asset_custody_change WHERE device_id=%s",
                                (device_id,))) == 2


# --------------------------------------------------------------------------- #
# 8. 旧入口：直接新增停用、历史补录受控、台账编辑不能改责任/来源/原值（A13/A33）
# --------------------------------------------------------------------------- #
def test_legacy_entries_are_controlled(client, flow):
    code = f"{flow.mark}-LEGACY-01"
    payload = {
        "assetCode": code,
        "deviceName": f"{flow.mark} 历史设备",
        "categoryId": 1,
        "labId": 1,
        "departmentId": 103,
        "location": "AI-P4-LEGACY",
    }
    # 1) 旧直接新增一律 409 + 升级提示（不是 200 假装成功）
    status, body = client.api_as(SCHOOL_CLERK, "POST", "/asset/device", payload)
    assert status == 409 and _error_code(body) == "ASSET_WORKFLOW_UPGRADE_REQUIRED", \
        f"旧直接新增应停用，实际 {status} {_brief(body)}"
    assert int(client.db_scalar("SELECT COUNT(*) FROM asset_device WHERE asset_code=%s", (code,))) == 0

    # 2) 历史补录必须写来源依据
    status, body = client.api_as(SCHOOL_CLERK, "POST", "/asset/device/legacy-intake", payload)
    assert status == 400, f"缺来源依据应 400，实际 {status} {_brief(body)}"

    # 3) 学院资产员不能补录（没有 REGISTRATION_CONFIRM / 校级范围）
    status, body = client.api_as(COLLEGE_CLERK, "POST", "/asset/device/legacy-intake",
                                 {**payload, "sourceNote": f"{flow.mark} 历史卡片"})
    assert status in (403, 404), f"学院资产员不应能历史补录，实际 {status} {_brief(body)}"

    # 4) 学校经办补录成功：来源 LEGACY，不编造采购/验收/财务
    status, body = client.api_as(SCHOOL_CLERK, "POST", "/asset/device/legacy-intake",
                                 {**payload, "sourceNote": f"{flow.mark} 历史卡片 H-0001",
                                  "remark": f"{flow.mark} 历史补录"})
    _ok(status, body, "历史补录")
    rows = client.db_read(
        "SELECT device_id, source_type, source_unit_id, source_purchase_id, custody_status, remark "
        "FROM asset_device WHERE asset_code=%s", (code,))
    assert rows, "历史补录未落库"
    legacy = rows[0]
    legacy_id = int(legacy["device_id"])
    try:
        assert legacy["source_type"] == "LEGACY"
        assert legacy["source_unit_id"] is None and legacy["source_purchase_id"] is None, \
            "历史补录不能凭空关联采购/到货单元"
        assert legacy["custody_status"] == "RECEIVED", "历史设备视为已知保管关系（不伪造交接单）"
        assert "历史补录依据" in (legacy["remark"] or "")
        assert int(client.db_scalar(
            "SELECT COUNT(*) FROM asset_acceptance_opinion ao JOIN asset_device_acceptance a "
            "ON a.acceptance_id=ao.acceptance_id WHERE a.device_id=%s", (legacy_id,))) == 0

        # 5) 台账编辑不能改责任字段、原值与来源链
        status, body = client.api_as(SCHOOL_CLERK, "GET", f"/asset/device/{legacy_id}")
        detail = _ok(status, body, "读历史设备")
        before = {k: detail[k] for k in ("labId", "departmentId", "keeperUserId", "purchasePrice",
                                         "sourceType", "sourceUnitId")}
        # 5a) 普通字段（存放位置）编辑仍然可用
        legal = dict(detail)
        legal.update({"location": "AI-P4-EDITED"})
        _ok(*client.api_as(SCHOOL_CLERK, "PUT", "/asset/device", legal), "普通字段编辑")
        assert flow.device_row(legacy_id)["location"] == "AI-P4-EDITED"

        # 5b) 试图顺手改原值 → 409，原值/来源/责任字段一个都不动
        payload_edit = dict(detail)
        payload_edit.update({"labId": 2, "departmentId": 105, "keeperUserId": flow.uid(KEEPER),
                             "purchasePrice": 123.45, "sourceUnitId": 999,
                             "sourceType": "PURCHASE"})
        status, body = client.api_as(SCHOOL_CLERK, "PUT", "/asset/device", payload_edit)
        assert status == 409, f"改原值应 409，实际 {status} {_brief(body)}"
        after = flow.device_row(legacy_id)
        assert after["lab_id"] == before["labId"] and after["department_id"] == before["departmentId"]
        assert after["keeper_user_id"] in (None, before["keeperUserId"])
        assert after["source_type"] == "LEGACY" and after["source_unit_id"] is None
        assert Decimal(str(after["purchase_price"] or 0)) == Decimal(str(before["purchasePrice"] or 0))
    finally:
        client.db_exec("DELETE FROM asset_device WHERE device_id=%s", (legacy_id,))


# --------------------------------------------------------------------------- #
# 9. 建账价值不能被草稿虚增（调整必须留痕）
# --------------------------------------------------------------------------- #
def test_registration_value_must_match_source_and_adjust_is_traced(client, flow):
    cand = flow.candidate("-value")
    # 附加费用必须写理由
    status, body = flow.draft(cand, extraAmount=500, extraReason=None, expect_ok=False)
    assert status == 400, f"附加费用无理由应 400，实际 {status} {_brief(body)}"

    draft = flow.draft(cand, extraAmount=500, extraReason="运费与安装调试（经复核）")
    registration_id = int(draft["registrationId"])
    row = flow.reg_row(registration_id)
    assert Decimal(str(row["base_amount"])) == cand["amount"]
    assert Decimal(str(row["extra_amount"])) == Decimal("500.00")
    assert Decimal(str(row["amount"])) == cand["amount"] + Decimal("500.00")

    # 直接改库把金额抬高（模拟绕过）→ 复核必须拒绝，且不留资产
    client.db_exec("UPDATE asset_registration SET amount = amount + 1000 WHERE registration_id=%s",
                   (registration_id,))
    flow.submit(registration_id)
    status, body = flow.confirm(registration_id, expect_ok=False)
    _denied(status, body, (VALUE_MISMATCH,), "入账价值与来源不一致时复核", http=(409,))
    assert flow.reg_row(registration_id)["status"] == "SUBMITTED"

    # 退回改稿：金额调整留痕（事件里记录前后值）。先把金额修回来源值，退回本身才走得通。
    client.db_exec("UPDATE asset_registration SET amount = base_amount + extra_amount "
                   "WHERE registration_id=%s", (registration_id,))
    status, body = flow.confirm(registration_id, decision="RETURN", comment="请补充配件清单",
                                expect_ok=False)
    assert status == 200 and body.get("code") == 200, body
    assert flow.reg_row(registration_id)["status"] == "RETURNED"
    events = client.db_read(
        "SELECT action, amount_before, amount_after, comment FROM asset_registration_event "
        "WHERE registration_id=%s ORDER BY event_id", (registration_id,))
    assert [e["action"] for e in events] == ["DRAFT", "SUBMIT", "RETURN"], events
    assert Decimal(str(events[0]["amount_after"])) == cand["amount"] + Decimal("500.00")

    # 改稿（调整附加费用）→ 事件记录前后值
    status, body = client.api_as(COLLEGE_CLERK, "PUT", f"/asset/registrations/{registration_id}", {
        "deviceName": f"{flow.mark} 建账设备 {cand['unitId']}",
        "categoryId": 1,
        "departmentId": 103,
        "labId": cand["labId"],
        "location": "AI-P4-REWORK",
        "keeperUserId": flow.uid(KEEPER),
        "extraAmount": 800,
        "extraReason": "追加安装材料费（经复核）",
        "version": flow.reg_row(registration_id)["version"],
        "idempotencyKey": flow.key("reg-update"),
    })
    _ok(status, body, "退回后改稿")
    adjust = client.db_read(
        "SELECT amount_before, amount_after, field_summary FROM asset_registration_event "
        "WHERE registration_id=%s AND action='ADJUST'", (registration_id,))
    assert adjust, "改稿必须留下 ADJUST 事件"
    assert Decimal(str(adjust[0]["amount_before"])) == cand["amount"] + Decimal("500.00")
    assert Decimal(str(adjust[0]["amount_after"])) == cand["amount"] + Decimal("800.00")
    assert "金额" in (adjust[0]["field_summary"] or "")

    # 改稿后重新提交并生效：金额 = 合同分配 + 800
    flow.submit(registration_id)
    confirmed = flow.confirm(registration_id)
    device = flow.device_row(int(confirmed["deviceId"]))
    assert Decimal(str(device["purchase_price"])) == cand["amount"] + Decimal("800.00")
