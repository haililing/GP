"""P3 验收：采购、合同、分批到货、独立验收、建账候选。

对应 ``docs/sut-a-redesign/implementation-plan.md`` 的「P3 契约」（2026-12-06 固定）与规则 1—9：

- 状态机：采购 ``CREATED→ASSIGNED→CONTRACT_REVIEW→ACTIVE→COMPLETED``，``TERMINATED`` 只从
  ``ASSIGNED/CONTRACT_REVIEW/ACTIVE``；合同 ``DRAFT→IN_REVIEW→APPROVED(=生效)→CLOSED``；
  实物单元 ``RECEIVED→INSTALLING→READY_FOR_ACCEPTANCE→ACCEPTED``；验收 ``PENDING→PASSED/FAILED``；
  候选 ``PENDING``。
- 规则 1 只有 APPROVED 申请能采购；2 累计不超批；3 职责分离；4 经费 RESERVED→COMMITTED；
  5 终止只释放未履行；6 申请取消/改版联动；7 验收只产生候选（旧 /pass /fail 保持 409）；
  8 并发条件更新；9 统一错误码。

做法（AGENTS.md 规则 2/3/5）：
- 业务结论只从 HTTP 接口取；库只做**只读**交叉断言，不用改库造状态；
- 所有写操作数据带 ``AI_AUTO_TEST_AREDESIGN_<runKey>`` 标识，清理按确定性谓词，先存证据再删；
- 失败断言一律「状态/错误码正确 **且** 库没有副作用」，不接受 500 当作已拦截。

复用 ``test_purchase.PurchaseFixture`` 走真实「申请→提交→四节点批准」，拿到 APPROVED 申请版本，
本文件不重写 P2 的审批路径。
"""

from __future__ import annotations

import json
import secrets
import threading
from decimal import Decimal
from typing import Any, Callable

import pytest

from scripts.verify.sut_a_redesign.assertions import assert_denied
from scripts.verify.sut_a_redesign.client import SutClient
from scripts.verify.sut_a_redesign.fixtures import EVIDENCE
from scripts.verify.sut_a_redesign.test_purchase import PurchaseFixture

pytestmark = pytest.mark.p3

# ---- 契约里的错误码（§P3 规则 9） ----
SOURCE_INVALID = "ASSET_PROCUREMENT_SOURCE_INVALID"
LIMIT_EXCEEDED = "ASSET_CONTRACT_LIMIT_EXCEEDED"
CONTRACT_EXECUTED = "ASSET_CONTRACT_EXECUTED"
OVER_QUANTITY = "ASSET_RECEIPT_OVER_QUANTITY"
NOT_INDEPENDENT = "ASSET_ACCEPTANCE_NOT_INDEPENDENT"
ACCEPTANCE_PENDING = "ASSET_ACCEPTANCE_PENDING"
UPGRADE_REQUIRED = "ASSET_WORKFLOW_UPGRADE_REQUIRED"
STATE_CONFLICT = "ASSET_STATE_CONFLICT"
VERSION_CONFLICT = "ASSET_VERSION_CONFLICT"
FORBIDDEN = "ASSET_FORBIDDEN"
INVALID_ARGUMENT = "ASSET_INVALID_ARGUMENT"

# 验收检查项（契约 check 的 itemCode 取值）
ACCEPT_ITEMS = ("INSTALLATION", "TECH_DOC", "ACCESSORY", "FUNCTION", "SAFETY")

P3_TABLES = (
    "asset_supplier", "asset_procurement", "asset_contract", "asset_contract_line", "asset_receipt",
    "asset_receipt_unit", "asset_acceptance_member", "asset_acceptance_opinion",
    "asset_registration_candidate", "asset_procurement_event",
)


# --------------------------------------------------------------------------- #
# 断言小工具
# --------------------------------------------------------------------------- #
def _brief(body: Any, limit: int = 500) -> str:
    text = repr(body)
    return text if len(text) <= limit else text[:limit] + "…"


def _ok(status: int, body: Any, where: str = "") -> Any:
    """成功判定：HTTP 200 且业务 code=200，出错时打印接口原文。"""
    assert status == 200, f"{where} 期望 HTTP 200，实际 {status}: {_brief(body)}"
    assert isinstance(body, dict) and body.get("code") == 200, \
        f"{where} 期望业务 code=200，实际 {_brief(body)}"
    return body.get("data")


def _denied(status: int, body: Any, *, codes, where: str, http=(403, 409)) -> str:
    """拒绝判定：HTTP 落在允许集合、错误码在白名单里、且 code 与 HTTP 一致。"""
    try:
        return assert_denied(status, body, http_status=tuple(http), error_codes=tuple(codes))
    except AssertionError as exc:  # 补上「哪个动作」，否则报告里只有一句英文断言
        raise AssertionError(f"{where} → {exc}") from exc


def _dec(value: Any) -> Decimal:
    return Decimal(str(value if value is not None else 0))


def _uid(client, alias: str) -> int:
    """别名 → 真实 user_id（夹具账号登录名是 ai_are_*，别拿别名直接查 sys_user）。"""
    return client.user_id(client.runtime.creds(alias)[0])


class ProcFixture:
    """P3 夹具：复用 P2 拿到 APPROVED 申请，再走 P3 采购链。"""

    def __init__(self, client, run_key: str, purchase_fixture: PurchaseFixture):
        self.client = client
        self.run_key = run_key
        self.pf = purchase_fixture
        self.mark = f"AI_AUTO_TEST_AREDESIGN_{run_key}"
        self._seq = 0
        self.procurement_ids: list[int] = []
        self.contract_ids: list[int] = []
        self.receipt_ids: list[int] = []
        self.unit_ids: list[int] = []
        self.acceptance_ids: list[int] = []
        self.supplier_ids: list[int] = []
        # 验收只产生候选，不允许顺带建台账：记录基线，最后必须一模一样
        self.device_baseline = int(client.db_scalar("SELECT COUNT(*) FROM asset_device") or 0)

    # ---------------- 基础 ----------------
    def key(self, name: str) -> str:
        """幂等键统一以 run_key 开头，PurchaseFixture.cleanup 才能按前缀清证据表。"""
        self._seq += 1
        return f"{self.run_key}-{name}-{self._seq}"

    def uid(self, alias: str) -> int:
        return _uid(self.client, alias)

    def _ret(self, status: int, body: Any, expect_ok: bool, where: str) -> Any:
        if expect_ok:
            return _ok(status, body, where)
        return status, body

    def p3_tables(self) -> set[str]:
        rows = self.client.db_read(
            "SELECT table_name AS t FROM information_schema.tables "
            "WHERE table_schema=DATABASE() AND table_name IN (%s)" % ",".join(["%s"] * len(P3_TABLES)),
            P3_TABLES,
        )
        return {r["t"] for r in rows}

    def latest_version_id(self, purchase_id: int) -> int:
        rows = self.client.db_read(
            "SELECT version_id FROM asset_purchase_version WHERE purchase_id=%s "
            "ORDER BY version_no DESC LIMIT 1", (purchase_id,))
        assert rows, f"申请 {purchase_id} 没有任何版本行，夹具无法继续"
        return int(rows[0]["version_id"])

    def purchase_row(self, purchase_id: int) -> dict:
        rows = self.client.db_read(
            "SELECT purchase_id, status, total_amount, approved_version, fund_project_id, college_id, "
            "lab_id, title FROM asset_purchase WHERE purchase_id=%s", (purchase_id,))
        assert rows, f"申请 {purchase_id} 不存在"
        return rows[0]

    def fund(self, project_id: int) -> dict:
        rows = self.client.db_read(
            "SELECT approved_amount, reserved_amount, committed_amount FROM asset_fund_project "
            "WHERE project_id=%s", (project_id,))
        assert rows, f"经费项目 {project_id} 不存在"
        return rows[0]

    # ---------------- 拿一张 APPROVED 申请 ----------------
    def approved_purchase(self, total: float, quantity: int, suffix: str = "") -> dict:
        created = self.pf.create(total=total, quantity=quantity, title_suffix=suffix)
        purchase_id = int(created["purchaseId"])
        self.pf.submit(purchase_id)
        detail = self.pf.approve_full_route(purchase_id, need_school=False)
        assert detail.get("status") == "APPROVED", \
            f"购置申请未走到 APPROVED（后续 P3 断言全无意义）: {_brief(detail)}"
        row = self.purchase_row(purchase_id)
        version_no = row["approved_version"]
        assert version_no is not None, f"批准版本号为空: {purchase_id}"
        vrows = self.client.db_read(
            "SELECT version_id FROM asset_purchase_version WHERE purchase_id=%s AND version_no=%s",
            (purchase_id, version_no))
        assert vrows, f"申请 {purchase_id} 的批准版本 v{version_no} 不存在"
        lines = []
        for line in detail.get("lines") or []:
            lines.append({
                "lineId": int(line["lineId"]),
                "itemName": line.get("itemName"),
                "quantity": int(line["quantity"]),
                "unitPrice": Decimal(str(line["unitPrice"])),
                "specRequirement": line.get("specRequirement"),
            })
        assert lines, "批准版本没有明细行，P3 无法建合同"
        return {
            "purchaseId": purchase_id,
            "versionId": int(vrows[0]["version_id"]),
            "versionNo": int(version_no),
            "fundProjectId": int(row["fund_project_id"]),
            "total": _dec(row["total_amount"]),
            "lines": lines,
        }

    # ---------------- 供应商 ----------------
    def supplier_id(self) -> int:
        status, body = self.client.api_as(
            "schclerk", "GET", "/asset/suppliers",
            params={"status": "ACTIVE", "pageNum": 1, "pageSize": 5})
        _ok(status, body, "供应商列表")
        rows = body.get("rows") or []
        if rows:
            return int(rows[0]["supplierId"])
        # 052 没种基准供应商时自建一条带标识的，清理按 supplier_code 前缀删
        code = f"{self.mark}-SUP"
        status, body = self.client.api_as("schclerk", "POST", "/asset/suppliers", {
            "code": code, "name": f"{self.mark} 验收供应商",
            "creditCode": f"{self.mark}-CC", "contactName": "验收联系人",
            "contactPhone": "021-00000000", "address": "验收地址",
            "qualification": f"{self.mark} P3 验收资质",
        })
        data = _ok(status, body, "建供应商")
        supplier_id = int(data["supplierId"])
        self.supplier_ids.append(supplier_id)
        return supplier_id

    # ---------------- 采购 ----------------
    def try_create_procurement(self, purchase_id: int, version_id: int, suffix: str = "") -> tuple[int, Any]:
        return self.client.api_as("schclerk", "POST", "/asset/procurements", {
            "purchaseId": purchase_id,
            "purchaseVersionId": version_id,
            "idempotencyKey": self.key(f"proc{suffix}"),
        })

    def create_procurement(self, ap: dict) -> dict:
        status, body = self.try_create_procurement(ap["purchaseId"], ap["versionId"])
        data = _ok(status, body, f"由批准申请 {ap['purchaseId']} 建采购")
        self.procurement_ids.append(int(data["procurementId"]))
        return data

    def detail(self, procurement_id: int, alias: str = "schclerk") -> dict:
        status, body = self.client.api_as(alias, "GET", f"/asset/procurements/{procurement_id}")
        return _ok(status, body, f"采购详情 {procurement_id}")

    def assign(self, procurement_id: int, executor: str = "procure", alias: str = "schclerk",
               expect_ok: bool = True) -> Any:
        detail = self.detail(procurement_id)
        status, body = self.client.api_as(alias, "POST", f"/asset/procurements/{procurement_id}/assign", {
            "executorUserId": self.uid(executor),
            "reason": f"{self.mark} 指派 {executor}",
            "version": int(detail["version"]),
            "idempotencyKey": self.key(f"assign{executor}"),
        })
        return self._ret(status, body, expect_ok, f"指派经办 {executor}")

    def lines_for(self, ap: dict, quantity: int | None = None,
                  unit_price: Decimal | None = None) -> list[dict]:
        line = ap["lines"][0]
        qty = int(quantity if quantity is not None else line["quantity"])
        price = unit_price if unit_price is not None else line["unitPrice"]
        return [{
            "purchaseLineId": line["lineId"],
            "itemName": line["itemName"],
            "specRequirement": line["specRequirement"],
            "model": "AI-MODEL-P3",
            "unit": "台",
            "quantity": qty,
            "unitPrice": str(price),
            "note": f"{self.mark} P3 合同明细",
        }]

    def save_contract(self, procurement_id: int, lines: list[dict], supplier_id: int | None = None,
                      expect_ok: bool = True) -> Any:
        detail = self.detail(procurement_id)
        # 合同草稿由**被指派的经办人**（asset_procurement 的 PROCUREMENT_EDIT）保存，
        # 学院经办只有指派权；这正是「经办草拟、校级独立复核」的责任划分。
        status, body = self.client.api_as("procure", "PUT",
                                          f"/asset/procurements/{procurement_id}/contract", {
            "supplierId": supplier_id or self.supplier_id(),
            "contractNo": f"{self.mark}-C{procurement_id}-{self._seq}",
            "signDate": "2026-12-01",
            "startDate": "2026-12-01",
            "endDate": "2027-06-30",
            "terms": f"{self.mark} P3 验收合同",
            "lines": lines,
            "version": int(detail["version"]),
            "idempotencyKey": self.key("contract"),
        })
        data = self._ret(status, body, expect_ok, "保存合同草稿")
        if expect_ok:
            contract_id = int(data["contractId"])
            if contract_id not in self.contract_ids:
                self.contract_ids.append(contract_id)
            return data
        return data

    def submit_contract(self, procurement_id: int, reviewer: str = "schappr",
                        expect_ok: bool = True) -> Any:
        detail = self.detail(procurement_id)
        status, body = self.client.api_as("procure", "POST",
                                          f"/asset/procurements/{procurement_id}/submit-contract", {
            "reviewerUserId": self.uid(reviewer),
            "version": int(detail["version"]),
            "idempotencyKey": self.key(f"submit-contract-{reviewer}"),
        })
        return self._ret(status, body, expect_ok, f"合同送审（复核人 {reviewer}）")

    def contract_row(self, contract_id: int) -> dict:
        rows = self.client.db_read(
            "SELECT contract_id, procurement_id, contract_no, version_no, amount_total, status, "
            "reviewer_user_id, released_amount, active_marker, version "
            "FROM asset_contract WHERE contract_id=%s", (contract_id,))
        assert rows, f"合同 {contract_id} 不存在"
        return rows[0]

    def review_contract(self, procurement_id: int, contract_id: int, decision: str = "APPROVE",
                        alias: str = "schappr", expect_ok: bool = True) -> Any:
        row = self.contract_row(contract_id)
        status, body = self.client.api_as(alias, "POST", f"/asset/contracts/{contract_id}/review", {
            "decision": decision,
            "comment": f"{self.mark} 合同复核 {decision}",
            "version": int(row["version"]),
            "idempotencyKey": self.key(f"review-{decision}"),
        })
        return self._ret(status, body, expect_ok, f"合同复核 {decision}（{alias}）")

    def activate_contract(self, procurement_id: int, lines: list[dict]) -> int:
        """保存 → 送审(schappr) → 复核通过，返回 contractId。"""
        data = self.save_contract(procurement_id, lines)
        contract_id = int(data["contractId"])
        self.submit_contract(procurement_id)
        self.review_contract(procurement_id, contract_id, "APPROVE")
        row = self.contract_row(contract_id)
        assert row["status"] in ("APPROVED", "ACTIVE"), f"合同复核通过后状态异常: {row['status']}"
        return contract_id

    def amend(self, procurement_id: int, lines: list[dict], expect_ok: bool = True) -> Any:
        """变更只传明细与版本；供应商/日期/条款由后端继承上一版本（不再依赖 supplierId）。"""
        detail = self.detail(procurement_id)
        status, body = self.client.api_as("procure", "POST",
                                          f"/asset/procurements/{procurement_id}/amend", {
            "reason": f"{self.mark} 合同变更",
            "lines": lines,
            "version": int(detail["version"]),
            "idempotencyKey": self.key("amend"),
        })
        data = self._ret(status, body, expect_ok, "合同变更（新版本）")
        if expect_ok:
            contract_id = int(data["contractId"])
            if contract_id not in self.contract_ids:
                self.contract_ids.append(contract_id)
        return data

    def terminate(self, procurement_id: int, expect_ok: bool = True) -> Any:
        detail = self.detail(procurement_id)
        status, body = self.client.api_as("schclerk", "POST",
                                          f"/asset/procurements/{procurement_id}/terminate", {
            "reason": f"{self.mark} 采购终止",
            "version": int(detail["version"]),
            "idempotencyKey": self.key("terminate"),
        })
        return self._ret(status, body, expect_ok, "采购终止")

    def contract_lines(self, procurement_id: int) -> list[dict]:
        detail = self.detail(procurement_id)
        lines = detail.get("lines") or []
        assert lines, (
            f"采购详情缺少 lines[]（P3 契约：procurement,contract,lines[],receipts[],units[],"
            f"candidates[],timeline[],allowedActions,version）；实际键 {sorted(detail)}")
        return lines

    def line_row(self, line_id: int) -> dict:
        rows = self.client.db_read(
            "SELECT line_id, contract_id, quantity, unit_price, line_amount, received_quantity, "
            "returned_quantity, accepted_quantity, terminated_quantity "
            "FROM asset_contract_line WHERE line_id=%s", (line_id,))
        assert rows, f"合同明细 {line_id} 不存在"
        return rows[0]

    def contract_id_of_line(self, line_id: int) -> int:
        return int(self.line_row(line_id)["contract_id"])

    # ---------------- 到货 ----------------
    def register_receipt(self, procurement_id: int, line_id: int, count: int, prefix: str = "RCV",
                         replacement_of: int | None = None, expect_ok: bool = True) -> Any:
        contract_id = self.contract_id_of_line(line_id)
        serials = []
        for i in range(count):
            self._seq += 1
            serials.append({
                "serialNo": f"{self.mark}-{prefix}-{self._seq:03d}",
                "model": "AI-MODEL-P3",
                "remark": f"{self.mark} 到货单元",
            })
        status, body = self.client.api_as("procure", "POST", "/asset/receipts", {
            "procurementId": procurement_id,
            "contractId": contract_id,
            "contractLineId": line_id,
            "receivedAt": "2026-12-06",
            "deliveryNo": f"{self.mark}-{prefix}-DN",
            "remark": f"{self.mark} P3 到货",
            "units": serials,
            "replacementOfUnitId": replacement_of,
            "idempotencyKey": self.key(f"receipt-{prefix}"),
        })
        data = self._ret(status, body, expect_ok, f"登记到货 {prefix}")
        if expect_ok:
            receipt_id = int(data["receiptId"])
            if receipt_id not in self.receipt_ids:
                self.receipt_ids.append(receipt_id)
            for unit_id in data.get("unitIds") or []:
                self.unit_ids.append(int(unit_id))
            return data
        return data

    def unit_status(self, receipt_id: int, unit_id: int, to_status: str,
                    expect_ok: bool = True) -> Any:
        status, body = self.client.api_as("procure", "POST",
                                          f"/asset/receipts/{receipt_id}/unit-status", {
            "unitId": unit_id,
            "status": to_status,
            "remark": f"{self.mark} 单元推进 {to_status}",
            "idempotencyKey": self.key(f"unit-{to_status}"),
        })
        return self._ret(status, body, expect_ok, f"单元 {unit_id} → {to_status}")

    def confirm_return(self, receipt_id: int, unit_id: int, expect_ok: bool = True) -> Any:
        status, body = self.client.api_as("procure", "POST",
                                          f"/asset/receipts/{receipt_id}/confirm-return", {
            "unitId": unit_id,
            "supplierReturnRef": f"{self.mark}-RETURN-{unit_id}",
            "idempotencyKey": self.key("confirm-return"),
        })
        return self._ret(status, body, expect_ok, f"确认退货单元 {unit_id}")

    def prepare_unit(self, receipt_id: int, unit_id: int) -> None:
        """RECEIVED → INSTALLING → READY_FOR_ACCEPTANCE（契约状态机）。"""
        self.unit_status(receipt_id, unit_id, "INSTALLING")
        self.unit_status(receipt_id, unit_id, "READY_FOR_ACCEPTANCE")

    def unit_row(self, unit_id: int) -> dict:
        rows = self.client.db_read(
            "SELECT unit_id, receipt_id, procurement_id, contract_id, contract_line_id, serial_no, "
            "status, replacement_of_unit_id, returned_at, supplier_return_ref, acceptance_id "
            "FROM asset_receipt_unit WHERE unit_id=%s", (unit_id,))
        assert rows, f"到货单元 {unit_id} 不存在"
        return rows[0]

    # ---------------- 验收 ----------------
    def from_units(self, unit_ids: list[int], reviewer: str = "lab_manager01",
                   members: tuple[str, ...] = ("technician01",), expect_ok: bool = True) -> Any:
        status, body = self.client.api_as("schclerk", "POST",
                                          "/asset/device-acceptances/from-units", {
            "unitIds": [int(u) for u in unit_ids],
            "reviewerUserId": self.uid(reviewer),
            "memberUserIds": [self.uid(m) for m in members],
            "idempotencyKey": self.key("from-units"),
        })
        data = self._ret(status, body, expect_ok, "凭实物单元发起验收")
        if expect_ok:
            for acceptance_id in data.get("acceptanceIds") or []:
                self.acceptance_ids.append(int(acceptance_id))
        return data

    def acceptance(self, acceptance_id: int, alias: str = "schclerk") -> dict:
        status, body = self.client.api_as(alias, "GET", f"/asset/device-acceptances/{acceptance_id}")
        return _ok(status, body, f"验收单 {acceptance_id}")

    def acceptance_version(self, acceptance_id: int) -> int:
        data = self.acceptance(acceptance_id)
        if data.get("version") is not None:
            return int(data["version"])
        row = self.client.db_read(
            "SELECT version FROM asset_device_acceptance WHERE acceptance_id=%s", (acceptance_id,))
        assert row, f"验收单 {acceptance_id} 不存在"
        return int(row[0]["version"])

    def check(self, acceptance_id: int, item_code: str, result: str = "PASS",
              alias: str = "lab_manager01", expect_ok: bool = True) -> Any:
        status, body = self.client.api_as(alias, "POST",
                                          f"/asset/device-acceptances/{acceptance_id}/check", {
            "itemCode": item_code,
            "result": result,
            "remark": f"{self.mark} {item_code} {result}",
            "idempotencyKey": self.key(f"check-{item_code}-{alias}"),
        })
        return self._ret(status, body, expect_ok, f"验收检查 {item_code}/{result}（{alias}）")

    def check_all(self, acceptance_id: int, fail_items: tuple[str, ...] = ()) -> Any:
        """按检查项逐项记录；REVIEWER 与 MEMBER 分工，证明成员参与不是摆设。"""
        last = None
        for item in ACCEPT_ITEMS:
            result = "FAIL" if item in fail_items else "PASS"
            alias = "technician01" if item in ("INSTALLATION", "TECH_DOC") else "lab_manager01"
            last = self.check(acceptance_id, item, result, alias=alias)
        return last

    def conclude(self, acceptance_id: int, conclusion: str = "PASS",
                 alias: str = "lab_manager01", version: int | None = None,
                 expect_ok: bool = True) -> Any:
        body_version = self.acceptance_version(acceptance_id) if version is None else int(version)
        status, body = self.client.api_as(alias, "POST",
                                          f"/asset/device-acceptances/{acceptance_id}/conclude", {
            "conclusion": conclusion,
            "remark": f"{self.mark} 验收结论 {conclusion}",
            "version": body_version,
            "idempotencyKey": self.key(f"conclude-{conclusion}"),
        })
        return self._ret(status, body, expect_ok, f"验收结论 {conclusion}")

    def accept_unit(self, receipt_id: int, unit_id: int) -> dict:
        """完整合格路径：推进单元 → 发起验收 → 五项检查 → 结论 PASS。"""
        self.prepare_unit(receipt_id, unit_id)
        created = self.from_units([unit_id])
        acceptance_id = int(created["acceptanceIds"][0])
        self.check_all(acceptance_id)
        return self.conclude(acceptance_id, "PASS")

    def candidates(self, procurement_id: int) -> list[dict]:
        status, body = self.client.api_as("schclerk", "GET", "/asset/registration-candidates",
                                          params={"procurementId": procurement_id,
                                                  "pageNum": 1, "pageSize": 200})
        _ok(status, body, "建账候选列表")
        return body.get("rows") or []

    # ---------------- 并发 ----------------
    def run_concurrently(self, alias: str, count: int,
                         action: Callable[[SutClient, int], Any]) -> list[Any]:
        """每个线程独立登录（独立连接）+ Barrier 同时放行，才是真并发。"""
        results: list[Any] = [None] * count
        barrier = threading.Barrier(count)

        def worker(index: int) -> None:
            thread_client = SutClient(self.client.runtime)
            try:
                thread_client.login_as(alias)
                barrier.wait(timeout=30)
                results[index] = action(thread_client, index)
            except Exception as exc:  # noqa: BLE001 - 线程里的异常要带回主线程才算证据
                results[index] = ("EXC", f"{type(exc).__name__}: {exc}")

        threads = [threading.Thread(target=worker, args=(i,), daemon=True) for i in range(count)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=120)
        assert all(item is not None for item in results), f"并发线程未全部完成: {results}"
        return results

    # ---------------- 证据与清理 ----------------
    @staticmethod
    def _in_clause(count: int) -> str:
        return ",".join(["%s"] * count)

    def _snapshot_rows(self, table: str, column: str, ids: list[int]) -> list[dict]:
        """只在表已存在时快照：052 未应用的首跑也要能正常收尾。"""
        if not ids or table not in self.p3_tables():
            return []
        holders = self._in_clause(len(ids))
        return self.client.db_read(
            f"SELECT * FROM {table} WHERE {column} IN ({holders})", ids)

    def chain_snapshot(self) -> dict:
        purchase_ids = [int(r["purchase_id"]) for r in self.client.db_read(
            "SELECT purchase_id FROM asset_purchase WHERE title LIKE %s", (self.mark + "%",))]
        return {
            "runKey": self.run_key,
            "mark": self.mark,
            "purchaseIds": purchase_ids,
            "procurementIds": self.procurement_ids,
            "contractIds": self.contract_ids,
            "receiptIds": self.receipt_ids,
            "unitIds": self.unit_ids,
            "acceptanceIds": self.acceptance_ids,
            "rows": {
                "procurement": self._snapshot_rows("asset_procurement", "purchase_id", purchase_ids),
                "contract": self._snapshot_rows("asset_contract", "procurement_id",
                                                self.procurement_ids),
                "contract_line": self._snapshot_rows("asset_contract_line", "contract_id",
                                                     self.contract_ids),
                "receipt": self._snapshot_rows("asset_receipt", "procurement_id",
                                               self.procurement_ids),
                "unit": self._snapshot_rows("asset_receipt_unit", "procurement_id",
                                            self.procurement_ids),
                "acceptance": self._snapshot_rows("asset_device_acceptance", "source_unit_id",
                                                  self.unit_ids),
                "candidate": self._snapshot_rows("asset_registration_candidate", "procurement_id",
                                                 self.procurement_ids),
                "event": self._snapshot_rows("asset_procurement_event", "procurement_id",
                                              self.procurement_ids),
                "fund": self.client.db_read(
                    "SELECT * FROM asset_fund_project WHERE project_id IN "
                    "(SELECT DISTINCT fund_project_id FROM asset_purchase WHERE purchase_id IN (%s))"
                    % self._in_clause(len(purchase_ids)), purchase_ids) if purchase_ids else [],
            },
        }

    def write_evidence(self) -> str:
        EVIDENCE.mkdir(parents=True, exist_ok=True)
        path = EVIDENCE / f"p3-fixtures-{self.run_key}.json"
        payload = self.chain_snapshot()
        payload["deviceBaseline"] = self.device_baseline
        path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, default=str),
                        encoding="utf-8")
        return str(path)

    def _delete(self, sql: str, params: list | tuple) -> int:
        if not params:
            return 0
        return int(self.client.db_exec(sql, list(params)) or 0)

    def _ids(self, table: str, key_column: str, filter_column: str, ids: list[int]) -> list[int]:
        """按父键取子表主键；表不存在（052 未应用）时返回空，保证收尾不炸。"""
        if not ids or table not in self.p3_tables():
            return []
        holders = self._in_clause(len(ids))
        rows = self.client.db_read(
            f"SELECT {key_column} FROM {table} WHERE {filter_column} IN ({holders})", ids)
        return [int(r[key_column]) for r in rows]

    def cleanup(self) -> dict:
        counts: dict[str, Any] = {}
        tables = self.p3_tables()
        counts["p3_tables"] = sorted(tables)
        evidence = self.write_evidence()
        counts["evidence"] = evidence

        purchase_ids = [int(r["purchase_id"]) for r in self.client.db_read(
            "SELECT purchase_id FROM asset_purchase WHERE title LIKE %s", (self.mark + "%",))]
        procurement_ids = self.procurement_ids or self._ids(
            "asset_procurement", "procurement_id", "purchase_id", purchase_ids)
        contract_ids = self.contract_ids or self._ids(
            "asset_contract", "contract_id", "procurement_id", procurement_ids)
        unit_ids = self.unit_ids or self._ids(
            "asset_receipt_unit", "unit_id", "procurement_id", procurement_ids)
        receipt_ids = self.receipt_ids or self._ids(
            "asset_receipt", "receipt_id", "procurement_id", procurement_ids)
        acceptance_ids = self.acceptance_ids or self._ids(
            "asset_device_acceptance", "acceptance_id", "source_unit_id", unit_ids)

        ph = lambda items: ",".join(["%s"] * len(items))  # noqa: E731 - 短局部别名

        if "asset_registration_candidate" in tables and unit_ids:
            counts["candidate"] = self._delete(
                f"DELETE FROM asset_registration_candidate WHERE unit_id IN ({ph(unit_ids)})", unit_ids)
        if "asset_acceptance_opinion" in tables and acceptance_ids:
            counts["opinion"] = self._delete(
                f"DELETE FROM asset_acceptance_opinion WHERE acceptance_id IN ({ph(acceptance_ids)})",
                acceptance_ids)
        if "asset_acceptance_member" in tables and acceptance_ids:
            counts["member"] = self._delete(
                f"DELETE FROM asset_acceptance_member WHERE acceptance_id IN ({ph(acceptance_ids)})",
                acceptance_ids)
        if acceptance_ids:
            counts["acceptance_extension"] = self._delete(
                f"DELETE FROM asset_device_acceptance WHERE acceptance_id IN ({ph(acceptance_ids)})",
                acceptance_ids)
        if "asset_receipt_unit" in tables and unit_ids:
            counts["unit"] = self._delete(
                f"DELETE FROM asset_receipt_unit WHERE unit_id IN ({ph(unit_ids)})", unit_ids)
        if "asset_receipt" in tables and receipt_ids:
            counts["receipt"] = self._delete(
                f"DELETE FROM asset_receipt WHERE receipt_id IN ({ph(receipt_ids)})", receipt_ids)
        if "asset_contract_line" in tables and contract_ids:
            counts["contract_line"] = self._delete(
                f"DELETE FROM asset_contract_line WHERE contract_id IN ({ph(contract_ids)})",
                contract_ids)
        if "asset_contract" in tables and contract_ids:
            counts["contract"] = self._delete(
                f"DELETE FROM asset_contract WHERE contract_id IN ({ph(contract_ids)})", contract_ids)
        if "asset_procurement_event" in tables and procurement_ids:
            counts["event"] = self._delete(
                f"DELETE FROM asset_procurement_event WHERE procurement_id IN ({ph(procurement_ids)})",
                procurement_ids)
        # 终止后的合同/采购行都会留在表里，所以按 procurement_id 再兜一次（保险）
        if "asset_contract" in tables and procurement_ids:
            counts["contract_by_proc"] = self._delete(
                f"DELETE FROM asset_contract WHERE procurement_id IN ({ph(procurement_ids)})",
                procurement_ids)
        if "asset_procurement" in tables and procurement_ids:
            counts["procurement"] = self._delete(
                f"DELETE FROM asset_procurement WHERE procurement_id IN ({ph(procurement_ids)})",
                procurement_ids)
        if "asset_supplier" in tables:
            counts["supplier"] = self._delete(
                "DELETE FROM asset_supplier WHERE supplier_code LIKE %s", (self.mark + "%",))

        # 购置侧（审批任务/实例/预占/版本/明细/申请）交给 P2 夹具，额度按基线复原
        pf_counts = self.pf.cleanup()
        counts.update({f"p2_{k}": v for k, v in pf_counts.items()})

        # 剩余计数必须为 0
        def remaining(table: str, column: str, ids: list[int]) -> int:
            if table not in tables or not ids:
                return 0
            return int(self.client.db_scalar(
                f"SELECT COUNT(*) FROM {table} WHERE {column} IN ({ph(ids)})", ids) or 0)

        counts["remaining_procurement"] = remaining("asset_procurement", "procurement_id",
                                                    procurement_ids)
        counts["remaining_contract"] = remaining("asset_contract", "contract_id", contract_ids)
        counts["remaining_contract_line"] = remaining("asset_contract_line", "contract_id",
                                                      contract_ids)
        counts["remaining_receipt"] = remaining("asset_receipt", "receipt_id", receipt_ids)
        counts["remaining_unit"] = remaining("asset_receipt_unit", "unit_id", unit_ids)
        counts["remaining_acceptance"] = remaining("asset_device_acceptance", "acceptance_id",
                                                   acceptance_ids)
        counts["remaining_candidate"] = remaining("asset_registration_candidate", "unit_id", unit_ids)
        counts["remaining_event"] = remaining("asset_procurement_event", "procurement_id",
                                              procurement_ids)
        counts["remaining_supplier"] = int(self.client.db_scalar(
            "SELECT COUNT(*) FROM asset_supplier WHERE supplier_code LIKE %s",
            (self.mark + "%",)) or 0) if "asset_supplier" in tables else 0
        counts["remaining_purchase"] = int(pf_counts.get("remaining_purchase") or 0)

        keys = [k for k in counts if k.startswith("remaining_")]
        counts["remaining_total"] = sum(int(counts[k]) for k in keys)

        device_count = int(self.client.db_scalar("SELECT COUNT(*) FROM asset_device") or 0)
        counts["device_count"] = device_count
        counts["device_baseline"] = self.device_baseline
        counts["new_devices"] = device_count - self.device_baseline
        counts["marked_devices"] = int(self.client.db_scalar(
            "SELECT COUNT(*) FROM asset_device WHERE serial_no LIKE %s OR asset_code LIKE %s",
            (self.mark + "%", self.mark + "%")) or 0)
        return counts


@pytest.fixture(scope="module")
def flow(client):
    run_key = "P3" + secrets.token_hex(4).upper()
    purchase_fixture = PurchaseFixture(client, run_key)
    fixture = ProcFixture(client, run_key, purchase_fixture)
    yield fixture
    result = fixture.cleanup()
    print("cleanup:", json.dumps(result, ensure_ascii=False, default=str))
    assert result["remaining_total"] == 0, f"P3 夹具未清理干净: {result}"
    assert result["new_devices"] == 0 and result["marked_devices"] == 0, \
        f"P3 验收不应新增资产台账: {result}"


# --------------------------------------------------------------------------- #
# 1. 只有 APPROVED 申请能采购（规则 1）
# --------------------------------------------------------------------------- #
def test_unapproved_purchase_cannot_procure(client, flow):
    draft = flow.pf.create(total=6000.0, quantity=1, title_suffix="-p3draft")
    draft_id = int(draft["purchaseId"])
    draft_version = flow.latest_version_id(draft_id)
    status, body = flow.try_create_procurement(draft_id, draft_version, suffix="-draft")
    _denied(status, body, codes=(SOURCE_INVALID,), http=(409,),
            where="DRAFT 申请建采购（规则 1：只有 APPROVED 能采购）")

    review = flow.pf.create(total=7000.0, quantity=1, title_suffix="-p3review")
    review_id = int(review["purchaseId"])
    flow.pf.submit(review_id)
    assert flow.purchase_row(review_id)["status"] == "IN_REVIEW"
    status, body = flow.try_create_procurement(review_id, flow.latest_version_id(review_id),
                                              suffix="-review")
    _denied(status, body, codes=(SOURCE_INVALID,), http=(409,),
            where="IN_REVIEW 申请建采购（未批准不得采购）")

    counted = int(client.db_scalar(
        "SELECT COUNT(*) FROM asset_procurement WHERE purchase_id IN (%s,%s)", (draft_id, review_id))
        or 0) if "asset_procurement" in flow.p3_tables() else 0
    assert counted == 0, f"被拒绝的采购请求留下了采购行: {counted}"

    # 正向对照：批准后同一接口必须能建，否则上面的 409 只是「接口没实现」
    ap = flow.approved_purchase(total=8000.0, quantity=1, suffix="-p3ok")
    created = flow.create_procurement(ap)
    assert created["status"] == "CREATED", created
    assert created.get("procurementCode"), f"采购单号缺失: {created}"

    # 同一批准版本重复建采购：唯一键兜底 → 409（规则 1）
    status, body = flow.try_create_procurement(ap["purchaseId"], ap["versionId"], suffix="-dup")
    _denied(status, body, codes=(SOURCE_INVALID, "ASSET_SOURCE_DUPLICATE", STATE_CONFLICT),
            http=(409,), where="同一批准版本重复建采购")


# --------------------------------------------------------------------------- #
# 2. 职责分离：经办不能自己复核合同，也不能自己进验收组（规则 3）
# --------------------------------------------------------------------------- #
def test_executor_cannot_review_own_contract_or_accept_alone(client, flow):
    ap = flow.approved_purchase(total=15000.0, quantity=1, suffix="-p3sep")
    procurement = flow.create_procurement(ap)
    pid = int(procurement["procurementId"])

    # 经办必须是资产采购岗：指派给普通教师必须被拒，且不落库
    before = int(client.db_scalar(
        "SELECT COALESCE(executor_user_id, 0) FROM asset_procurement WHERE procurement_id=%s",
        (pid,)) or 0)
    status, body = flow.assign(pid, executor="teacher01", expect_ok=False)
    _denied(status, body, codes=(FORBIDDEN, INVALID_ARGUMENT), http=(400, 403),
            where="把采购指派给无 asset_procurement 岗的教师")
    after = int(client.db_scalar(
        "SELECT COALESCE(executor_user_id, 0) FROM asset_procurement WHERE procurement_id=%s",
        (pid,)) or 0)
    assert before == after == 0, f"被拒绝的指派仍写了经办人: before={before} after={after}"

    flow.assign(pid, executor="procure")
    assert int(client.db_scalar(
        "SELECT executor_user_id FROM asset_procurement WHERE procurement_id=%s", (pid,))) \
        == flow.uid("procure")

    lines = flow.lines_for(ap)
    contract = flow.save_contract(pid, lines)
    contract_id = int(contract["contractId"])

    # 复核人 ≠ 经办 / ≠ 申请人：三组都必须在送审阶段就被拒
    for alias, why in (("procure", "经办人"), ("teacher01", "申请人"), ("lab_manager01", "验收人员")):
        status, body = flow.submit_contract(pid, reviewer=alias, expect_ok=False)
        _denied(status, body,
                codes=(FORBIDDEN, INVALID_ARGUMENT, "ASSET_SELF_APPROVAL", NOT_INDEPENDENT),
                http=(400, 403, 409),
                where=f"合同复核人指定为{why}（{alias}），违反职责分离")
    assert flow.contract_row(contract_id)["status"] == "DRAFT", \
        "被拒绝的送审把合同推进了"

    flow.submit_contract(pid, reviewer="schappr")
    assert flow.contract_row(contract_id)["status"] == "IN_REVIEW"

    # 经办自己不能复核，即使他有 token 也不行
    status, body = flow.review_contract(pid, contract_id, "APPROVE", alias="procure", expect_ok=False)
    _denied(status, body, codes=(FORBIDDEN, NOT_INDEPENDENT), http=(403, 409),
            where="采购经办自己复核合同")
    assert flow.contract_row(contract_id)["status"] == "IN_REVIEW", "被拒绝的复核改动了合同状态"

    status, body = flow.review_contract(pid, contract_id, "APPROVE", alias="teacher01", expect_ok=False)
    _denied(status, body, codes=(FORBIDDEN, NOT_INDEPENDENT), http=(403, 409),
            where="申请人自己复核合同")

    flow.review_contract(pid, contract_id, "APPROVE", alias="schappr")
    assert flow.contract_row(contract_id)["status"] in ("APPROVED", "ACTIVE")
    assert client.db_scalar("SELECT status FROM asset_procurement WHERE procurement_id=%s", (pid,)) \
        in ("ACTIVE", "CONTRACT_REVIEW"), "合同生效后采购状态异常"

    # 到货由经办登记；验收负责人/成员不能是经办、登记人、申请人
    contract_line = flow.contract_lines(pid)[0]
    receipt = flow.register_receipt(pid, int(contract_line["lineId"]), 1, prefix="SEP")
    unit_id = int(receipt["unitIds"][0])
    flow.prepare_unit(int(receipt["receiptId"]), unit_id)

    for reviewer, why in (("procure", "采购经办/到货登记人"), ("teacher01", "申请人")):
        status, body = flow.from_units([unit_id], reviewer=reviewer, expect_ok=False)
        _denied(status, body, codes=(FORBIDDEN, NOT_INDEPENDENT), http=(403, 409),
                where=f"验收负责人指定为{why}（{reviewer}）")
    status, body = flow.from_units([unit_id], reviewer="lab_manager01",
                                   members=("procure",), expect_ok=False)
    _denied(status, body, codes=(FORBIDDEN, NOT_INDEPENDENT), http=(403, 409),
            where="验收组成员混入采购经办")

    created = flow.from_units([unit_id], reviewer="lab_manager01", members=("technician01",))
    acceptance_id = int(created["acceptanceIds"][0])

    # 非验收人员不得给结论
    status, body = flow.conclude(acceptance_id, "PASS", alias="clerk102", expect_ok=False)
    _denied(status, body, codes=(FORBIDDEN,), http=(403,), where="学院经办（非验收人员）给验收结论")

    # 检查项未齐时不能给结论（先成员检查，再给结论）
    for item in ACCEPT_ITEMS[:4]:
        flow.check(acceptance_id, item, "PASS", alias="lab_manager01")
    status, body = flow.conclude(acceptance_id, "PASS", alias="lab_manager01", expect_ok=False)
    _denied(status, body, codes=(STATE_CONFLICT, INVALID_ARGUMENT, "ASSET_ACCEPTANCE_PENDING"),
            http=(409,), where="5 项检查未完成就给验收结论")

    last = flow.check(acceptance_id, ACCEPT_ITEMS[4], "PASS", alias="technician01")
    assert last.get("allChecked") is True, f"五项检查齐备后 allChecked 应为 true: {last}"
    data = flow.conclude(acceptance_id, "PASS", alias="lab_manager01")
    assert data["conclusion"] == "PASS" and data.get("candidateId"), data


# --------------------------------------------------------------------------- #
# 3. 累计不超批：数量 / 单价 / 金额 / 跨版本（规则 2）
# --------------------------------------------------------------------------- #
def test_cumulative_contract_quantity_and_amount_limits(client, flow):
    ap = flow.approved_purchase(total=30000.0, quantity=3, suffix="-p3limit")
    approved_qty = ap["lines"][0]["quantity"]
    approved_price = ap["lines"][0]["unitPrice"]
    assert approved_qty == 3 and approved_price == Decimal("10000.00"), ap["lines"][0]

    procurement = flow.create_procurement(ap)
    pid = int(procurement["procurementId"])
    flow.assign(pid)

    # 该采购下合同行数（只读交叉断言：被拒绝的保存不能留下草稿）
    def contracts_of_procurement() -> int:
        return int(client.db_scalar(
            "SELECT COUNT(*) FROM asset_contract WHERE procurement_id=%s", (pid,)) or 0)

    assert contracts_of_procurement() == 0

    # 数量超批
    status, body = flow.save_contract(pid, flow.lines_for(ap, quantity=approved_qty + 1),
                                      expect_ok=False)
    _denied(status, body, codes=(LIMIT_EXCEEDED,), http=(409,),
            where="合同数量超过批准行数量（4 > 3）")

    # 单价超批
    status, body = flow.save_contract(pid, flow.lines_for(ap, unit_price=approved_price + Decimal("2000")),
                                      expect_ok=False)
    _denied(status, body, codes=(LIMIT_EXCEEDED,), http=(409,),
            where="合同单价超过批准行单价（12000 > 10000）")

    # 金额超批：数量不超但金额合计超批准总额（2 × 20000 = 40000 > 30000）
    status, body = flow.save_contract(pid, flow.lines_for(ap, quantity=2, unit_price=Decimal("20000")),
                                      expect_ok=False)
    _denied(status, body, codes=(LIMIT_EXCEEDED,), http=(409,),
            where="合同金额超过批准总额（40000 > 30000）")
    assert contracts_of_procurement() == 0, "被拒绝的合同草稿仍然落库了"

    # 边界刚好等于批准上限：必须通过（否则限额实现只会「拒绝」，不算对）
    contract_id = flow.activate_contract(pid, flow.lines_for(ap))
    row = flow.contract_row(contract_id)
    assert _dec(row["amount_total"]) == Decimal("30000.00"), row

    # 跨版本累计同样受批准行约束：变更成 4 台必须被拒
    status, body = flow.amend(pid, flow.lines_for(ap, quantity=approved_qty + 1), expect_ok=False)
    _denied(status, body, codes=(LIMIT_EXCEEDED, CONTRACT_EXECUTED), http=(409,),
            where="合同变更后数量累计超过批准数量")


# --------------------------------------------------------------------------- #
# 4. 一合同三台：先两台合格、一台失败后复验（规则 5/7）
# --------------------------------------------------------------------------- #
def test_three_units_partial_acceptance_and_reinspection(client, flow):
    ap = flow.approved_purchase(total=30000.0, quantity=3, suffix="-p3three")
    procurement = flow.create_procurement(ap)
    pid = int(procurement["procurementId"])
    flow.assign(pid)
    flow.activate_contract(pid, flow.lines_for(ap))
    line = flow.contract_lines(pid)[0]
    line_id = int(line["lineId"])

    receipt = flow.register_receipt(pid, line_id, 3, prefix="THREE")
    unit_ids = [int(u) for u in receipt["unitIds"]]
    assert len(unit_ids) == 3, f"一次到货应逐台建 3 个实物单元: {receipt}"
    assert int(receipt.get("lineReceivedQuantity") or 0) == 3, f"到货后行已到数量应 3: {receipt}"
    assert int(receipt.get("lineQuantity") or 0) == 3, receipt

    detail = flow.detail(pid)
    assert int(detail["lines"][0]["receivedQuantity"]) == 3, detail["lines"][0]
    assert len(detail.get("units") or []) == 3, f"采购详情 units[] 应有 3 台: {detail.get('units')}"

    # 先两台合格
    accepted_units = []
    for unit_id in unit_ids[:2]:
        flow.prepare_unit(int(receipt["receiptId"]), unit_id)
        created = flow.from_units([unit_id])
        acceptance_id = int(created["acceptanceIds"][0])
        assert int((created.get("roundNos") or [0])[0]) == 1, created
        flow.check_all(acceptance_id)
        data = flow.conclude(acceptance_id, "PASS")
        assert data.get("candidateId"), f"合格验收未产生建账候选: {data}"
        assert data.get("unitStatus") == "ACCEPTED", data
        accepted_units.append(unit_id)

    candidates = flow.candidates(pid)
    assert len(candidates) == 2, f"两台合格应恰好 2 个候选，实际 {candidates}"
    assert {int(c["unitId"]) for c in candidates} == set(accepted_units), candidates
    assert all(c["status"] == "PENDING" for c in candidates), candidates
    assert all(c.get("deviceId") in (None, 0) for c in candidates), \
        f"P3 候选不应带 device_id（建账在 P4）: {candidates}"
    assert int(flow.line_row(line_id)["accepted_quantity"]) == 2

    # 第三台失败
    third = unit_ids[2]
    flow.prepare_unit(int(receipt["receiptId"]), third)
    created = flow.from_units([third])
    failed_acceptance = int(created["acceptanceIds"][0])
    flow.check_all(failed_acceptance, fail_items=("FUNCTION",))
    data = flow.conclude(failed_acceptance, "FAIL")
    assert data["conclusion"] == "FAIL" and not data.get("candidateId"), data
    assert flow.unit_row(third)["status"] == "RECTIFYING", flow.unit_row(third)
    assert len(flow.candidates(pid)) == 2, "失败那台不得进入建账候选"
    assert int(flow.line_row(line_id)["accepted_quantity"]) == 2

    # P3 只产生候选，不建台账
    device_count = int(client.db_scalar("SELECT COUNT(*) FROM asset_device") or 0)
    assert device_count == flow.device_baseline, \
        f"P3 验收阶段不应新增 asset_device: baseline={flow.device_baseline} now={device_count}"
    assert int(client.db_scalar(
        "SELECT COUNT(*) FROM asset_device WHERE serial_no LIKE %s", (flow.mark + "%",)) or 0) == 0

    # 整改后复验：新 round_no
    flow.unit_status(int(receipt["receiptId"]), third, "READY_FOR_ACCEPTANCE")
    recheck = flow.from_units([third])
    second_acceptance = int(recheck["acceptanceIds"][0])
    assert int((recheck.get("roundNos") or [0])[0]) == 2, f"复验应是 round 2: {recheck}"
    flow.check_all(second_acceptance)
    data = flow.conclude(second_acceptance, "PASS")
    assert data.get("candidateId") and data.get("unitStatus") == "ACCEPTED", data

    candidates = flow.candidates(pid)
    assert len(candidates) == 3, f"复验合格后候选应为 3，实际 {candidates}"
    accepted_units.append(third)
    assert {int(c["unitId"]) for c in candidates} == set(accepted_units), candidates
    assert int(flow.line_row(line_id)["accepted_quantity"]) == 3

    # 候选数量 = 已验合格实物数（口径一致）
    holders = ",".join(["%s"] * len(unit_ids))
    acc_rows = client.db_read(
        f"SELECT unit_id, status FROM asset_receipt_unit WHERE unit_id IN ({holders})", unit_ids)
    accepted_in_db = [r for r in acc_rows if r["status"] == "ACCEPTED"]
    assert len(accepted_in_db) == len(candidates) == 3, (accepted_in_db, candidates)

    # 第一轮失败结论保留（多轮历史不覆盖）
    rounds = client.db_read(
        "SELECT round_no, acceptance_status, conclusion FROM asset_device_acceptance "
        "WHERE source_unit_id=%s ORDER BY round_no", (third,))
    assert [(int(r["round_no"]), r["conclusion"]) for r in rounds] == [(1, "FAIL"), (2, "PASS")], rounds
    assert rounds[0]["acceptance_status"] == "FAILED"
    assert device_count == int(client.db_scalar("SELECT COUNT(*) FROM asset_device") or 0)


# --------------------------------------------------------------------------- #
# 5. 换货：原单元保留历史，新单元指向原单元，合同数量不变（规则 5）
# --------------------------------------------------------------------------- #
def test_exchange_preserves_history_and_quantity(client, flow):
    ap = flow.approved_purchase(total=10000.0, quantity=2, suffix="-p3exchange")
    procurement = flow.create_procurement(ap)
    pid = int(procurement["procurementId"])
    flow.assign(pid)
    flow.activate_contract(pid, flow.lines_for(ap))
    line = flow.contract_lines(pid)[0]
    line_id = int(line["lineId"])
    quantity_before = int(line["quantity"])

    receipt = flow.register_receipt(pid, line_id, 2, prefix="EXC")
    receipt_id = int(receipt["receiptId"])
    first, second = [int(u) for u in receipt["unitIds"]]

    # 第一台不合格 → 退换
    flow.prepare_unit(receipt_id, first)
    created = flow.from_units([first])
    acceptance_id = int(created["acceptanceIds"][0])
    flow.check_all(acceptance_id, fail_items=("FUNCTION",))
    flow.conclude(acceptance_id, "FAIL")
    flow.unit_status(receipt_id, first, "RETURN_PENDING")
    flow.confirm_return(receipt_id, first)

    original = flow.unit_row(first)
    assert original["status"] == "RETURNED", original
    assert original["returned_at"] is not None and original["supplier_return_ref"], original
    assert original["supplier_return_ref"].startswith(flow.mark), original
    line_row = flow.line_row(line_id)
    assert int(line_row["quantity"]) == quantity_before == 2, "退货不应改合同数量"
    assert int(line_row["received_quantity"]) == 1, f"退货后已到货应回退到 1: {line_row}"
    assert int(line_row["returned_quantity"]) == 1, line_row

    # 换新：新单元挂在原单元的 replacement_of_unit_id 上
    replacement = flow.register_receipt(pid, line_id, 1, prefix="EXC-REP", replacement_of=first)
    replacement_receipt_id = int(replacement["receiptId"])
    new_unit = int(replacement["unitIds"][0])
    new_row = flow.unit_row(new_unit)
    assert int(new_row["replacement_of_unit_id"] or 0) == first, \
        f"换货单元未指向原单元: {new_row}"
    assert new_row["status"] == "RECEIVED", new_row
    assert int(replacement.get("lineReceivedQuantity") or 0) == 2, replacement

    after = flow.line_row(line_id)
    assert int(after["quantity"]) == 2, "换货不得改合同行数量"
    assert int(after["received_quantity"]) == 2 and int(after["returned_quantity"]) == 1, after
    assert int(flow.unit_row(first)["unit_id"]) == first, "原单元被删了（必须保留历史）"
    assert int(client.db_scalar(
        "SELECT COUNT(*) FROM asset_receipt_unit WHERE unit_id=%s", (first,)) or 0) == 1

    # 换来的新单元可以正常验收合格（推进要用**换货那张到货单**，单元属于新到货单）
    second_result = flow.accept_unit(receipt_id, second)
    assert second_result.get("candidateId"), second_result
    data = flow.accept_unit(replacement_receipt_id, new_unit)
    assert data.get("candidateId"), data
    candidates = flow.candidates(pid)
    assert {int(c["unitId"]) for c in candidates} == {second, new_unit}, candidates
    failed = client.db_read(
        "SELECT acceptance_status, conclusion FROM asset_device_acceptance WHERE acceptance_id=%s",
        (acceptance_id,))
    assert failed and failed[0]["acceptance_status"] == "FAILED", f"原验收结论文档被改: {failed}"


# --------------------------------------------------------------------------- #
# 6. 终止只释放「合同数量 - 已到货」；在途验收不得终止（规则 4/5）
# --------------------------------------------------------------------------- #
def test_termination_releases_only_verified_unperformed_part(client, flow):
    ap = flow.approved_purchase(total=30000.0, quantity=3, suffix="-p3terminate")
    project_id = ap["fundProjectId"]
    procurement = flow.create_procurement(ap)
    pid = int(procurement["procurementId"])
    flow.assign(pid)

    before_contract = flow.fund(project_id)
    contract_id = flow.activate_contract(pid, flow.lines_for(ap))
    after_contract = flow.fund(project_id)
    amount = Decimal("30000.00")
    assert _dec(after_contract["reserved_amount"]) == _dec(before_contract["reserved_amount"]) - amount, \
        f"合同生效应把预占从 reserved_amount 扣掉: {before_contract} → {after_contract}"
    assert _dec(after_contract["committed_amount"]) == _dec(before_contract["committed_amount"]) + amount, \
        f"合同生效应把金额转入 committed_amount: {before_contract} → {after_contract}"
    reservation = client.db_read(
        "SELECT status, amount, committed_amount FROM asset_fund_reservation WHERE purchase_id=%s",
        (ap["purchaseId"],))
    assert reservation and reservation[0]["status"] == "COMMITTED", reservation
    assert _dec(reservation[0]["committed_amount"]) == amount, reservation

    line = flow.contract_lines(pid)[0]
    line_id = int(line["lineId"])
    receipt = flow.register_receipt(pid, line_id, 1, prefix="TERM")
    unit_id = int(receipt["unitIds"][0])
    flow.prepare_unit(int(receipt["receiptId"]), unit_id)
    created = flow.from_units([unit_id])
    acceptance_id = int(created["acceptanceIds"][0])

    # 有在途验收（PENDING）时不得终止
    status, body = flow.terminate(pid, expect_ok=False)
    _denied(status, body, codes=(ACCEPTANCE_PENDING,), http=(409,),
            where="存在 PENDING 验收时终止采购")
    assert client.db_scalar("SELECT status FROM asset_procurement WHERE procurement_id=%s", (pid,)) \
        in ("ACTIVE", "CONTRACT_REVIEW"), "被拒绝的终止改了采购状态"

    # 给出结论后才能终止
    flow.check_all(acceptance_id)
    flow.conclude(acceptance_id, "PASS")

    before_terminate = flow.fund(project_id)
    data = flow.terminate(pid)
    assert data["status"] == "TERMINATED", data
    assert int(data.get("releasedQuantity") or 0) == 2, f"只应释放未到货的 2 台: {data}"
    assert _dec(data.get("releasedAmount")) == Decimal("20000.00"), data

    after_terminate = flow.fund(project_id)
    assert _dec(after_terminate["committed_amount"]) == \
        _dec(before_terminate["committed_amount"]) - Decimal("20000.00"), \
        f"终止应回退未履行部分的承诺金额: {before_terminate} → {after_terminate}"
    assert _dec(after_terminate["reserved_amount"]) == _dec(before_terminate["reserved_amount"])

    contract_row = flow.contract_row(contract_id)
    assert contract_row["status"] == "TERMINATED", contract_row
    assert contract_row["active_marker"] is None, "终止后合同不应还挂着生效标记"
    assert _dec(contract_row["released_amount"]) == Decimal("20000.00"), contract_row
    line_row = flow.line_row(line_id)
    assert int(line_row["terminated_quantity"]) == 2, line_row
    assert int(line_row["received_quantity"]) == 1, "已到货数量不得被终止改动"
    assert int(line_row["quantity"]) == 3, "合同数量本身不得被终止改动"

    # 已到货的单元与候选不受影响
    assert flow.unit_row(unit_id)["status"] == "ACCEPTED"
    candidates = flow.candidates(pid)
    assert len(candidates) == 1 and int(candidates[0]["unitId"]) == unit_id, candidates

    # 重复终止不得再释放一次
    status, body = flow.terminate(pid, expect_ok=False)
    if status == 200 and isinstance(body, dict) and body.get("code") == 200:
        assert _dec((body.get("data") or {}).get("releasedAmount")) == Decimal("20000.00"), body
    else:
        _denied(status, body, codes=(STATE_CONFLICT, CONTRACT_EXECUTED, ACCEPTANCE_PENDING),
                http=(409,), where="重复终止")
    again = flow.fund(project_id)
    assert _dec(again["committed_amount"]) == _dec(after_terminate["committed_amount"]), \
        f"重复终止把承诺金额又退了一次: {after_terminate} → {again}"


# --------------------------------------------------------------------------- #
# 7. 并发：同一批准版本只建出一条采购（规则 1/8）
# --------------------------------------------------------------------------- #
def test_concurrent_procurement_create_single_winner(client, flow):
    ap = flow.approved_purchase(total=12000.0, quantity=1, suffix="-p3racecreate")

    def action(thread_client: SutClient, index: int):
        return thread_client.api_as("schclerk", "POST", "/asset/procurements", {
            "purchaseId": ap["purchaseId"],
            "purchaseVersionId": ap["versionId"],
            "idempotencyKey": f"{flow.run_key}-race-proc-{index}",
        })

    results = flow.run_concurrently("schclerk", 4, action)
    win_idx = [i for i, r in enumerate(results)
               if isinstance(r, tuple) and len(r) == 2 and r[0] == 200
               and isinstance(r[1], dict) and r[1].get("code") == 200]
    assert len(win_idx) == 1, f"同一批准版本并发建采购应只有一条成功，实际 {results}"
    for index, item in enumerate(results):
        if index in win_idx:
            continue
        status, body = item
        assert status == 409, f"非胜出请求应 409，实际 {status}: {_brief(body)}"
        assert (body.get("data") or {}).get("errorCode"), f"缺 errorCode: {_brief(body)}"

    created = results[win_idx[0]][1]["data"]
    flow.procurement_ids.append(int(created["procurementId"]))
    rows = int(client.db_scalar(
        "SELECT COUNT(*) FROM asset_procurement WHERE purchase_id=%s", (ap["purchaseId"],)) or 0)
    assert rows == 1, f"申请版本唯一键没兜住: 库里 {rows} 条采购"


# --------------------------------------------------------------------------- #
# 8. 并发：同一合同行登记到货不超量（规则 8）
# --------------------------------------------------------------------------- #
def test_concurrent_receipt_does_not_exceed_line_quantity(client, flow):
    ap = flow.approved_purchase(total=20000.0, quantity=2, suffix="-p3racereceipt")
    procurement = flow.create_procurement(ap)
    pid = int(procurement["procurementId"])
    flow.assign(pid)
    flow.activate_contract(pid, flow.lines_for(ap))
    line = flow.contract_lines(pid)[0]
    line_id = int(line["lineId"])
    contract_id = flow.contract_id_of_line(line_id)

    def action(thread_client: SutClient, index: int):
        return thread_client.api_as("procure", "POST", "/asset/receipts", {
            "procurementId": pid,
            "contractId": contract_id,
            "contractLineId": line_id,
            "receivedAt": "2026-12-06",
            "deliveryNo": f"{flow.mark}-RACE-DN{index}",
            "remark": f"{flow.mark} 并发到货 {index}",
            "units": [{"serialNo": f"{flow.mark}-RACE-{index}", "model": "AI-MODEL-P3"}],
            "idempotencyKey": f"{flow.run_key}-race-receipt-{index}",
        })

    results = flow.run_concurrently("procure", 4, action)
    win_idx = [i for i, r in enumerate(results)
               if isinstance(r, tuple) and len(r) == 2 and r[0] == 200
               and isinstance(r[1], dict) and r[1].get("code") == 200]
    assert len(win_idx) == 2, f"合同行只有 2 台额度，并发应恰好 2 条成功: {results}"
    for index, item in enumerate(results):
        if index in win_idx:
            continue
        status, body = item
        _denied(status, body, codes=(OVER_QUANTITY, STATE_CONFLICT, VERSION_CONFLICT),
                http=(409,), where="并发到货超过合同行数量")

    for index in win_idx:
        data = results[index][1]["data"]
        flow.receipt_ids.append(int(data["receiptId"]))
        flow.unit_ids.extend(int(u) for u in data.get("unitIds") or [])
    line_row = flow.line_row(line_id)
    assert int(line_row["received_quantity"]) == 2, f"并发到货超量: {line_row}"
    units = int(client.db_scalar(
        "SELECT COUNT(*) FROM asset_receipt_unit WHERE contract_line_id=%s", (line_id,)) or 0)
    assert units == 2, f"实物单元数量与合同行到货数量不一致: {units}"


# --------------------------------------------------------------------------- #
# 9. 重复结论只产生一个候选（规则 7/8）
# --------------------------------------------------------------------------- #
def test_repeated_conclude_single_candidate(client, flow):
    ap = flow.approved_purchase(total=9000.0, quantity=1, suffix="-p3raceconclude")
    procurement = flow.create_procurement(ap)
    pid = int(procurement["procurementId"])
    flow.assign(pid)
    flow.activate_contract(pid, flow.lines_for(ap))
    line = flow.contract_lines(pid)[0]
    receipt = flow.register_receipt(pid, int(line["lineId"]), 1, prefix="RACECONC")
    unit_id = int(receipt["unitIds"][0])
    flow.prepare_unit(int(receipt["receiptId"]), unit_id)
    created = flow.from_units([unit_id])
    acceptance_id = int(created["acceptanceIds"][0])
    flow.check_all(acceptance_id)
    version = flow.acceptance_version(acceptance_id)

    def action(thread_client: SutClient, index: int):
        return thread_client.api_as("lab_manager01", "POST",
                                    f"/asset/device-acceptances/{acceptance_id}/conclude", {
            "conclusion": "PASS",
            "remark": f"{flow.mark} 并发结论 {index}",
            "version": version,
            "idempotencyKey": f"{flow.run_key}-race-conclude-{index}",
        })

    results = flow.run_concurrently("lab_manager01", 4, action)
    win_idx = [i for i, r in enumerate(results)
               if isinstance(r, tuple) and len(r) == 2 and r[0] == 200
               and isinstance(r[1], dict) and r[1].get("code") == 200]
    assert len(win_idx) == 1, f"同一验收单并发给结论应只成功一次: {results}"
    for index, item in enumerate(results):
        if index in win_idx:
            continue
        status, body = item
        _denied(status, body, codes=(STATE_CONFLICT, VERSION_CONFLICT), http=(409,),
                where="重复给验收结论")

    candidates = flow.candidates(pid)
    assert len(candidates) == 1 and int(candidates[0]["unitId"]) == unit_id, \
        f"重复结论产生了多个候选: {candidates}"
    assert int(flow.line_row(int(line["lineId"]))["accepted_quantity"]) == 1, "合格数量被重复累加"


# --------------------------------------------------------------------------- #
# 10. 旁路：旧验收 pass/fail 与申请取消/改版（规则 6/7）
# --------------------------------------------------------------------------- #
def test_legacy_acceptance_endpoints_are_sealed(client, flow):
    ap = flow.approved_purchase(total=6000.0, quantity=1, suffix="-p3legacy")
    procurement = flow.create_procurement(ap)
    pid = int(procurement["procurementId"])
    flow.assign(pid)
    flow.activate_contract(pid, flow.lines_for(ap))
    line = flow.contract_lines(pid)[0]
    receipt = flow.register_receipt(pid, int(line["lineId"]), 1, prefix="LEGACY")
    unit_id = int(receipt["unitIds"][0])
    flow.prepare_unit(int(receipt["receiptId"]), unit_id)
    created = flow.from_units([unit_id])
    acceptance_id = int(created["acceptanceIds"][0])

    devices_before = int(client.db_scalar("SELECT COUNT(*) FROM asset_device") or 0)
    for action, payload in (("pass", {"result": "旧接口验收通过"}),
                            ("fail", {"issueDescription": "旧接口验收不通过"})):
        status, body = client.api_as("lab_manager01", "POST",
                                     f"/asset/device-acceptances/{acceptance_id}/{action}", payload)
        _denied(status, body, codes=(UPGRADE_REQUIRED,), http=(409, 403),
                where=f"旧验收 /{action} 必须被封（P1 临时禁用清单 → P3 验收结论）")
        assert client.db_scalar(
            "SELECT acceptance_status FROM asset_device_acceptance WHERE acceptance_id=%s",
            (acceptance_id,)) == "PENDING", f"旧 /{action} 改动了验收单"

    devices_after = int(client.db_scalar("SELECT COUNT(*) FROM asset_device") or 0)
    assert devices_before == devices_after, "旧验收接口仍会直接建资产台账"


def test_purchase_cancel_and_amend_blocked_after_receipt(client, flow):
    ap = flow.approved_purchase(total=12000.0, quantity=1, suffix="-p3linked")
    procurement = flow.create_procurement(ap)
    pid = int(procurement["procurementId"])
    flow.assign(pid)
    flow.activate_contract(pid, flow.lines_for(ap))
    line = flow.contract_lines(pid)[0]
    flow.register_receipt(pid, int(line["lineId"]), 1, prefix="LINKED")

    detail = flow.pf.detail(ap["purchaseId"])
    assert detail["status"] == "APPROVED"
    project = flow.fund(ap["fundProjectId"])

    status, body = client.api_as("teacher01", "POST",
                                 f"/asset/purchases/{ap['purchaseId']}/cancel", {
        "reason": f"{flow.mark} 已有到货仍尝试取消",
        "version": int(detail["version"]),
        "idempotencyKey": flow.key("cancel-blocked"),
    })
    _denied(status, body, codes=(CONTRACT_EXECUTED, STATE_CONFLICT, SOURCE_INVALID), http=(409,),
            where="申请已生成采购且有到货后再取消")
    assert flow.purchase_row(ap["purchaseId"])["status"] == "APPROVED", "被拒绝的取消改了申请状态"
    reservation = client.db_read(
        "SELECT status, amount FROM asset_fund_reservation WHERE purchase_id=%s",
        (ap["purchaseId"],))
    assert reservation and reservation[0]["status"] == "COMMITTED", \
        f"被拒绝的取消释放了预占: {reservation}"
    assert _dec(flow.fund(ap["fundProjectId"])["committed_amount"]) == \
        _dec(project["committed_amount"]), "被拒绝的取消改了经费"

    status, body = client.api_as("teacher01", "PUT", f"/asset/purchases/{ap['purchaseId']}", {
        "title": detail["title"] + "（试图改版）",
        "labId": detail["labId"],
        "purpose": detail["purpose"],
        "fundProjectId": detail["fundProjectId"],
        "planDate": "2027-03-01",
        "version": int(detail["version"]),
        "idempotencyKey": flow.key("amend-blocked"),
        "lines": detail["lines"],
    })
    _denied(status, body, codes=(CONTRACT_EXECUTED, STATE_CONFLICT, SOURCE_INVALID), http=(409,),
            where="申请已生成采购且有到货后再改版")
    assert flow.purchase_row(ap["purchaseId"])["status"] == "APPROVED", "被拒绝的改版改了申请状态"
    versions = int(client.db_scalar(
        "SELECT COUNT(*) FROM asset_purchase_version WHERE purchase_id=%s", (ap["purchaseId"],)) or 0)
    assert versions == 1, f"被拒绝的改版仍写了新版本（{versions} 个版本）"
