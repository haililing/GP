"""P8 验收：盘点基准、行冻结、自盘/独立复核、差异分类与盘亏待办理。

对应契约：``.local/aredesign/evidence/p8-contract.md``（实施期唯一依据）§1—§8。
对应 business-spec / implementation-plan：A25（盘点基准不随台账漂移）、A26（盘亏不冒称已结）、
A35（幂等/并发/越权）。

约定
- 业务结论只来自真实 HTTP；``db_exec`` 只用于「夹具准备」与「清理自己造的行」，
  不用来造业务状态（例外：夹具实验室容器，P8 没有建实验室的接口，见 ``lab()``）。
- 每个测试自建一个带 ``AI_AUTO_TEST_AREDESIGN_P8_<runKey>_<nonce>`` 标识的实验室，
  盘点基准因此只覆盖本测试自己的设备，不会冻结任何演示设备。
- 清理用确定性谓词（任务 ID 集合 + 设备 ID 集合 + asset_code/lab_code 前缀），
  并在 teardown 断言「设备总数回到测试前」。
- 缺配置/连不上必须显式失败（`conftest` 的 runtime fixture 已保证），不 SKIP。

角色依据（``AssetRoleCapabilities`` + 迁移 062 的菜单授权）：
- 建任务 / 下达基准：``clerk101``（INVENTORY_CREATE + ``asset:inventory:add|baseline``）
- 自盘：``lab_manager01``（任务 checker，INVENTORY_CHECK + ``asset:inventory:check``）
- 独立复核：``schclerk``（任务 verifier，INVENTORY_VERIFY + ``asset:inventory:verify``）
- 差异提交：``clerk101``（INVENTORY_DISCREPANCY_SUBMIT + ``asset:inventory:discrepancy``）
- 差异审批：``appr101``（学院）/``schappr``（校级，LOSS 路线必须校级）
- 完成 / 取消：``schclerk``（唯一同时具备 INVENTORY_CREATE 与 ``asset:inventory:complete`` 的岗位）
"""

from __future__ import annotations

import base64
import secrets
import threading
from datetime import datetime, timedelta
from typing import Any

import pytest
import requests

from scripts.verify.sut_a_redesign.client import SutClient
from scripts.verify.sut_a_redesign.test_usage_loan import (
    _brief,
    _error_code,
    _now,
    _ok,
    _ts,
)

pytestmark = pytest.mark.p8

TASKS = "/asset/inventory/tasks"
DISCREPANCIES = "/asset/inventory/discrepancies"

ADMIN = "admin"
CREATOR = "clerk101"            # 学院资产员（college 1）
CHECKER = "lab_manager01"       # 夹具实验室负责人（LAB 范围）
VERIFIER = "schclerk"           # 学校资产经办（SCHOOL 范围）
COMPLETE_ACTOR = "schclerk"     # 完成/取消：INVENTORY_CREATE + asset:inventory:complete
COLLEGE_APPROVER = "appr101"    # 学院审批（college 1）
SCHOOL_APPROVER = "schappr"     # 校级审批
OTHER_CLERK = "clerk102"        # 学院资产员（college 2，跨学院只读应 404）
STUDENT = "student01"
TEACHER = "teacher01"

COLLEGE1 = 1
DEPARTMENT1 = 103               # 学院 1 的使用部门（与 P5/P6/P7 夹具一致）

# 错误码（契约 §7 + 实现自测确认）
UNVERIFIED = "ASSET_INVENTORY_UNVERIFIED"
SELF_VERIFY = "ASSET_INVENTORY_SELF_VERIFY"
BUSINESS_ACTIVE = "ASSET_INVENTORY_BUSINESS_ACTIVE"
SURPLUS_DUPLICATE = "ASSET_INVENTORY_SURPLUS_DUPLICATE"
INVENTORY_STATE = "ASSET_INVENTORY_STATE"
NOT_ASSIGNEE = "ASSET_NOT_ASSIGNEE"
SELF_APPROVAL = "ASSET_SELF_APPROVAL"
STATE_CONFLICT = "ASSET_STATE_CONFLICT"
VERSION_CONFLICT = "ASSET_VERSION_CONFLICT"
FORBIDDEN = "ASSET_FORBIDDEN"
NOT_FOUND = "ASSET_NOT_FOUND"
RESTRICTED = "ASSET_RESTRICTED"
INVALID_ARGUMENT = "ASSET_INVALID_ARGUMENT"

FREEZE_CODE = "INVENTORY_FROZEN"
LOSS_CODE = "INVENTORY_LOSS"

PNG_1PX = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
)


# --------------------------------------------------------------------------- 断言辅助


def _data(status: int, body: Any, where: str) -> dict[str, Any]:
    value = _ok(status, body, where)
    assert isinstance(value, dict), f"{where} 的 data 应为对象，实际 {_brief(value)}"
    return value


def _refused(status: int, body: Any, codes: tuple[str, ...], where: str,
             http: tuple[int, ...] = (403, 409)) -> str:
    """失败必须「HTTP 状态 + 业务错误码」两者都对上。

    契约 §7 要求越权/冲突/状态/版本各自可区分；裸 403（菜单层 @PreAuthorize 挡掉、没有
    ``data.errorCode``）不是业务结论，这里直接判失败。
    """
    assert status in http, f"{where} 应被拒绝（HTTP {http}），实际 {status} {_brief(body)}"
    code = _error_code(body)
    assert code, f"{where} 的拒绝必须带业务错误码 data.errorCode，实际 {_brief(body)}"
    assert code in codes, f"{where} 的错误码应为 {codes} 之一，实际 {code} / {_brief(body)}"
    return code


def _not_visible(status: int, body: Any, where: str) -> None:
    """跨范围读取：404 且码为 ASSET_NOT_FOUND（不泄露对象是否存在）。"""
    assert status == 404, f"{where} 跨范围读取应为 404，实际 {status} {_brief(body)}"
    code = _error_code(body)
    assert code in (NOT_FOUND, None), f"{where} 404 的错误码应为 ASSET_NOT_FOUND，实际 {code} / {_brief(body)}"


def _day(value: datetime | None = None) -> str:
    return (value or _now()).strftime("%Y-%m-%d")


class InventoryFixture:
    """P8 夹具：专用实验室 + 专用设备 + 盘点任务，全部带可判定标识。"""

    def __init__(self, client: SutClient, run_key: str):
        self.client = client
        self.run_key = run_key
        # 每个测试一个独立随机段：幂等键与标识在测试之间必须互不相撞
        self.nonce = secrets.token_hex(4).upper()
        self.mark = f"AI_AUTO_TEST_AREDESIGN_P8_{run_key}_{self.nonce}"
        self._seq = 0
        self.lab_ids: list[int] = []
        self.device_ids: list[int] = []
        self.task_ids: list[int] = []
        self.transfer_ids: list[int] = []
        self.order_ids: list[int] = []
        self.custody_change_ids: list[int] = []
        # 版本语义探针：记录 item 命令实际被接受的 version 来源（报告用，不影响断言）
        self.version_sources: dict[str, str] = {}
        self.findings: dict[str, Any] = {}
        self.device_count_before = int(client.db_scalar("SELECT COUNT(*) FROM asset_device") or 0)

    # ---------------- 基础 ----------------
    def key(self, name: str) -> str:
        self._seq += 1
        return f"{self.mark}-{name}-{self._seq}"

    def uid(self, alias: str) -> int:
        return int(self.client.user_id(self.client.runtime.creds(alias)[0]))

    def lab(self, college_id: int = COLLEGE1, manager_alias: str = CHECKER) -> int:
        """夹具实验室容器。

        P8 契约里没有「建实验室」接口，而 ``create-baseline`` 按「整个实验室」取设备 ——
        为了让盘点基准只覆盖本测试自己的设备（不冻结演示设备、不必逐行复核 50 台），
        这里直接插一行实验室容器。它不承载任何业务结论：设备仍走历史补录，任务/基准/差异
        全部走 HTTP。清理按 lab_code 前缀删。
        """
        code = f"{self.mark}_LAB"
        self.client.db_exec(
            "INSERT INTO asset_lab (lab_code, lab_name, college_id, building, floor_no, manager_user_id, "
            "contact_phone, status, remark, create_by, create_time, del_flag) "
            "VALUES (%s,%s,%s,%s,%s,%s,%s,'0',%s,'p8-fixture',NOW(),'0')",
            (code, f"{self.mark} 盘点夹具实验室", college_id, "AI-P8", "1",
             self.uid(manager_alias), "13800000000", self.mark),
        )
        lab_id = self.client.db_scalar("SELECT lab_id FROM asset_lab WHERE lab_code=%s", (code,))
        assert lab_id is not None, f"夹具实验室 {code} 未落库"
        self.lab_ids.append(int(lab_id))
        return int(lab_id)

    def device(self, seq: int, lab_id: int, open_scope: str = "UNIVERSITY",
               asset_code: str | None = None) -> dict[str, Any]:
        code = asset_code or f"{self.mark}_D{seq:02d}"
        status, body = self.client.api_as("schclerk", "POST", "/asset/device/legacy-intake", {
            "assetCode": code,
            "deviceName": f"{code} P8 盘点设备",
            "categoryId": 1,
            "labId": lab_id,
            "departmentId": DEPARTMENT1,
            "location": f"AI-P8-FIX{seq:02d}",
            "purchasePrice": 1000.00,
            "statusReason": "IN_STOCK",
            "sourceNote": f"{code} P8 夹具历史卡片",
            "remark": f"{self.mark} P8 夹具，可整批清理",
        })
        data = _data(status, body, f"历史补录夹具设备 {code}")
        device_id = int(data["deviceId"])
        self.device_ids.append(device_id)
        if open_scope != "LAB":
            _data(*self.client.api_as(CHECKER, "POST", f"/asset/availability/{device_id}/open-scope",
                                      {"openScope": open_scope, "note": f"{self.mark} 测试口径"}),
                  f"设置夹具设备 {device_id} 开放范围 {open_scope}")
        row = self.device_row(device_id)
        assert row["asset_code"] == code
        return row

    def make_keeper(self, device: dict[str, Any], keeper_alias: str = TEACHER) -> dict[str, Any]:
        """P4 保管交接四步，把夹具设备的实物保管人设成指定账号（真实接口）。"""
        keeper_id = self.uid(keeper_alias)
        status, body = self.client.api_as(CREATOR, "POST", "/asset/custody-changes", {
            "deviceId": device["device_id"],
            "toKeeperUserId": keeper_id,
            "toLocation": "AI-P8-KEEPER",
            "reason": f"{self.mark} 盘点夹具：确定实物保管人",
            "idempotencyKey": self.key("custody"),
        })
        data = _data(status, body, "发起同室保管交接")
        change_id = int(data["changeId"])
        self.custody_change_ids.append(change_id)
        version = int(data.get("version") or 0)
        status, body = self.client.api_as(CREATOR, "POST", f"/asset/custody-changes/{change_id}/submit",
                                          {"version": version, "idempotencyKey": self.key("custody-submit")})
        version = int(_data(status, body, "提交同室保管交接")["version"])
        status, body = self.client.api_as(CHECKER, "POST", f"/asset/custody-changes/{change_id}/handover",
                                          {"handoverNote": f"{self.mark} 交出", "version": version,
                                           "idempotencyKey": self.key("custody-handover")})
        version = int(_data(status, body, "同室交接确认交出")["version"])
        _data(*self.client.api_as(keeper_alias, "POST", f"/asset/custody-changes/{change_id}/receive",
                                  {"decision": "RECEIVE", "comment": f"{self.mark} 本人接收",
                                   "version": version, "idempotencyKey": self.key("custody-receive")}),
              "同室交接本人接收")
        row = self.device_row(device["device_id"])
        assert int(row["keeper_user_id"]) == keeper_id, f"夹具保管人未生效：{row}"
        return row

    # ---------------- 任务 / 明细 ----------------
    def create_task(self, lab_id: int, checker: str = CHECKER, verifier: str = VERIFIER,
                    task_name: str | None = None, alias: str = CREATOR) -> tuple[int, Any]:
        return self.client.api_as(alias, "POST", TASKS, {
            "labId": lab_id,
            "taskName": task_name or f"{self.mark} 盘点任务",
            "plannedDate": _day(),
            "remark": f"{self.mark} P8 夹具，可整批清理",
            "checkerUserId": self.uid(checker),
            "verifierUserId": self.uid(verifier),
            "idempotencyKey": self.key("task"),
        })

    def task(self, lab_id: int, checker: str = CHECKER, verifier: str = VERIFIER) -> dict[str, Any]:
        status, body = self.create_task(lab_id, checker=checker, verifier=verifier)
        data = _data(status, body, "创建盘点任务")
        self.task_ids.append(int(data["taskId"]))
        assert data["taskStatus"] == "DRAFT", f"新任务应为 DRAFT：{data}"
        return data

    def detail(self, task_id: int, alias: str = CREATOR) -> dict[str, Any]:
        return _data(*self.client.api_as(alias, "GET", f"{TASKS}/{task_id}"), f"盘点详情 {task_id}")

    def task_version(self, task_id: int, alias: str = CREATOR) -> int:
        detail = self.detail(task_id, alias)
        task = detail.get("task") or {}
        if isinstance(task, dict) and task.get("version") is not None:
            return int(task["version"])
        return int(detail.get("version") or 0)

    def items(self, task_id: int, alias: str = CREATOR) -> list[dict[str, Any]]:
        rows = self.detail(task_id, alias).get("items")
        assert isinstance(rows, list), f"详情缺少 items：{_brief(self.detail(task_id, alias))}"
        return list(rows)

    def item_of(self, task_id: int, device_id: int, alias: str = CREATOR) -> dict[str, Any]:
        for row in self.items(task_id, alias):
            if int(row.get("deviceId") or 0) == int(device_id):
                return row
        raise AssertionError(f"任务 {task_id} 里没有设备 {device_id} 的明细行")

    def baseline(self, task_id: int, alias: str = CREATOR) -> dict[str, Any]:
        status, body = self.client.api_as(alias, "POST", f"{TASKS}/{task_id}/create-baseline",
                                          {"version": self.task_version(task_id, alias),
                                           "idempotencyKey": self.key("baseline")})
        return _data(status, body, "下达盘点基准")

    def item_cmd(self, task_id: int, item_id: int, suffix: str, payload: dict[str, Any],
                 alias: str) -> tuple[int, Any]:
        """行级命令的 version 语义（契约未写明）。按实现取「行版本」为主，冲突时才换任务版本重试。"""
        detail = self.detail(task_id, alias)
        item_version = None
        for row in detail.get("items") or []:
            if int(row.get("itemId") or 0) == int(item_id):
                item_version = int(row.get("version") or 0)
        assert item_version is not None, f"任务 {task_id} 里没有明细 {item_id}"
        task_version = self.task_version(task_id, alias)
        tries = [("itemVersion", item_version)]
        if task_version != item_version:
            tries.append(("taskVersion", task_version))
        last: tuple[int, Any] | None = None
        for label, version in tries:
            body = dict(payload)
            body["version"] = version
            body["idempotencyKey"] = self.key("item-cmd")
            status, resp = self.client.api_as(alias, "POST", f"{TASKS}/{task_id}/{suffix}", body)
            last = (status, resp)
            retry = (status == 409 and _error_code(resp) == VERSION_CONFLICT and label == "itemVersion")
            if retry:
                continue
            if label != "itemVersion":
                self.version_sources[suffix] = label
            return status, resp
        assert last is not None
        return last

    def self_check(self, task_id: int, item_id: int, alias: str = CHECKER, actual: str = "FOUND",
                   location: str | None = None, keeper: str | None = None,
                   note: str | None = None) -> tuple[int, Any]:
        payload: dict[str, Any] = {"actualStatus": actual, "note": note or f"{self.mark} 自盘 {actual}"}
        if location is not None:
            payload["actualLocation"] = location
        if keeper is not None:
            payload["actualKeeperUserId"] = self.uid(keeper)
        return self.item_cmd(task_id, item_id, f"items/{item_id}/self-check", payload, alias)

    def verify_line(self, task_id: int, item_id: int, alias: str = VERIFIER,
                    decision: str = "CONFIRM", actual: str | None = None,
                    note: str | None = None) -> tuple[int, Any]:
        payload: dict[str, Any] = {"decision": decision, "note": note or f"{self.mark} 复核 {decision}"}
        if actual is not None:
            payload["actualStatus"] = actual
        return self.item_cmd(task_id, item_id, f"items/{item_id}/verify-line", payload, alias)

    def complete(self, task_id: int, alias: str = COMPLETE_ACTOR,
                 version: int | None = None, key: str | None = None) -> tuple[int, Any]:
        payload = {"note": f"{self.mark} 完成盘点",
                   "version": self.task_version(task_id) if version is None else version,
                   "idempotencyKey": key or self.key("complete")}
        return self.client.api_as(alias, "POST", f"{TASKS}/{task_id}/complete", payload)

    def complete_ok(self, task_id: int, alias: str = COMPLETE_ACTOR) -> dict[str, Any]:
        return _data(*self.complete(task_id, alias), "完成盘点")

    def cancel(self, task_id: int, alias: str = COMPLETE_ACTOR) -> tuple[int, Any]:
        return self.client.api_as(alias, "POST", f"{TASKS}/{task_id}/cancel",
                                  {"reason": f"{self.mark} 取消盘点", "version": self.task_version(task_id),
                                   "idempotencyKey": self.key("cancel")})

    def surplus(self, task_id: int, payload: dict[str, Any], alias: str = CHECKER) -> tuple[int, Any]:
        body = dict(payload)
        body.setdefault("version", self.task_version(task_id))
        body.setdefault("idempotencyKey", self.key("surplus"))
        return self.client.api_as(alias, "POST", f"{TASKS}/{task_id}/surplus", body)

    # ---------------- 差异 ----------------
    def disc_of(self, task_id: int, discrepancy_id: int, alias: str = CREATOR) -> dict[str, Any]:
        rows = self.detail(task_id, alias).get("discrepancies") or []
        for row in rows:
            if int(row.get("discrepancyId") or 0) == int(discrepancy_id):
                return row
        raise AssertionError(f"任务 {task_id} 的差异列表里没有 {discrepancy_id}：{_brief(rows)}")

    def submit_disc(self, task_id: int, discrepancy_id: int, resolution: str,
                    alias: str = CREATOR, basis: str | None = None) -> tuple[int, Any]:
        row = self.disc_of(task_id, discrepancy_id)
        return self.client.api_as(alias, "POST", f"{DISCREPANCIES}/{discrepancy_id}/submit", {
            "resolution": resolution,
            "basis": basis or f"{self.mark} 差异依据：现场实测与基准不一致",
            "note": f"{self.mark} 提交差异",
            "version": int(row.get("version") or 0),
            "idempotencyKey": self.key("disc-submit"),
        })

    def decide_disc(self, task_id: int, discrepancy_id: int, alias: str,
                    decision: str = "APPROVE") -> tuple[int, Any]:
        row = self.disc_of(task_id, discrepancy_id)
        return self.client.api_as(alias, "POST", f"{DISCREPANCIES}/{discrepancy_id}/decide", {
            "decision": decision,
            "comment": f"{self.mark} {decision}",
            "version": int(row.get("version") or 0),
            "idempotencyKey": self.key("disc-decide"),
        })

    def apply_handling(self, task_id: int, discrepancy_id: int, payload: dict[str, Any],
                       alias: str = CREATOR) -> tuple[int, Any]:
        row = self.disc_of(task_id, discrepancy_id)
        body = dict(payload)
        body["note"] = body.get("note") or f"{self.mark} 衔接后续"
        body["version"] = int(row.get("version") or 0)
        body["idempotencyKey"] = self.key("disc-handling")
        return self.client.api_as(alias, "POST",
                                  f"{DISCREPANCIES}/{discrepancy_id}/apply-handling", body)

    def resolve_disc(self, task_id: int, discrepancy_id: int, alias: str = CREATOR) -> tuple[int, Any]:
        row = self.disc_of(task_id, discrepancy_id)
        return self.client.api_as(alias, "POST", f"{DISCREPANCIES}/{discrepancy_id}/resolve", {
            "note": f"{self.mark} 办结", "version": int(row.get("version") or 0),
            "idempotencyKey": self.key("disc-resolve"),
        })

    def discrepancy_from(self, task_id: int, item_id: int, actual: str = "MISSING",
                         location: str | None = None) -> int:
        """自盘 + 复核提出差异，返回 discrepancyId（真实两步，不直接插库）。"""
        _data(*self.self_check(task_id, item_id, actual=actual, location=location), "自盘")
        status, body = self.verify_line(task_id, item_id, decision="DISCREPANCY")
        data = _data(status, body, "复核提出差异")
        discrepancy_id = data.get("discrepancyId")
        assert discrepancy_id, f"复核 DISCREPANCY 必须返回 discrepancyId：{data}"
        return int(discrepancy_id)

    # ---------------- 借用（P5 契约，用于在借设备判据） ----------------
    def borrowed(self, device_id: int) -> int:
        start = _now() + timedelta(hours=1)
        due = start + timedelta(days=2)
        status, body = self.client.api_as(STUDENT, "POST", "/asset/loans", {
            "deviceId": device_id, "purpose": f"{self.mark} 借用",
            "borrowTime": _ts(start), "expectedReturnTime": _ts(due),
            "idempotencyKey": self.key("loan"),
        })
        loan_id = int(_data(status, body, "创建借用申请")["loanId"])
        version = int(_data(*self.client.api_as(STUDENT, "GET", f"/asset/loans/{loan_id}"),
                            "读借用")["version"])
        _data(*self.client.api_as(CHECKER, "POST", f"/asset/loans/{loan_id}/approve",
                                  {"decision": "APPROVE", "comment": "同意", "version": version,
                                   "idempotencyKey": self.key("loan-approve")}), "批准借用")
        version = int(_data(*self.client.api_as(STUDENT, "GET", f"/asset/loans/{loan_id}"),
                            "读借用")["version"])
        _data(*self.client.api_as(CREATOR, "POST", f"/asset/loans/{loan_id}/handover",
                                  {"recipientUserId": self.uid(STUDENT), "accessoryCheck": "齐全",
                                   "conditionNote": "外观正常", "version": version,
                                   "idempotencyKey": self.key("loan-handover")}), "经办交出")
        version = int(_data(*self.client.api_as(STUDENT, "GET", f"/asset/loans/{loan_id}"),
                            "读借用")["version"])
        _data(*self.client.api_as(STUDENT, "POST", f"/asset/loans/{loan_id}/receive",
                                  {"decision": "RECEIVE", "comment": "已收到", "version": version,
                                   "idempotencyKey": self.key("loan-receive")}), "借用人确认收到")
        return loan_id

    def return_loan(self, loan_id: int) -> None:
        version = int(_data(*self.client.api_as(STUDENT, "GET", f"/asset/loans/{loan_id}"),
                            "读借用")["version"])
        _data(*self.client.api_as(STUDENT, "POST", f"/asset/loans/{loan_id}/return-request",
                                  {"returnNote": "用完归还", "version": version,
                                   "idempotencyKey": self.key("loan-return-request")}), "借用人申请归还")
        version = int(_data(*self.client.api_as(STUDENT, "GET", f"/asset/loans/{loan_id}"),
                            "读借用")["version"])
        _data(*self.client.api_as(CHECKER, "POST", f"/asset/loans/{loan_id}/return-receive",
                                  {"decision": "PASS", "physicalReceived": True, "accessoryStatus": "齐全",
                                   "conditionNote": "外观完好", "version": version,
                                   "idempotencyKey": self.key("loan-return-receive")}), "实际接收人核验")

    # ---------------- 维修（P6 契约，用于「另一来源的限制」与 DAMAGED 路线） ----------------
    def report_fault(self, device_id: int, alias: str = TEACHER) -> int:
        status, body = self.client.api_as(alias, "POST", "/asset/maintenance/orders", {
            "deviceId": device_id,
            "faultLevel": "MEDIUM",
            "faultDescription": f"{self.mark} 盘点发现损坏 {self.nonce}",
            "contactNote": "内线 1234",
            "idempotencyKey": self.key("fault"),
        })
        order_id = int(_data(status, body, "报修")["orderId"])
        self.order_ids.append(order_id)
        return order_id

    # ---------------- 证据状态（只读） ----------------
    def device_row(self, device_id: int) -> dict[str, Any]:
        rows = self.client.db_read(
            "SELECT device_id, asset_code, lab_id, department_id, keeper_user_id, location, custody_status, "
            "       lifecycle_status, service_status, device_status, open_scope, del_flag "
            "  FROM asset_device WHERE device_id=%s", (device_id,))
        assert rows, f"设备 {device_id} 不存在"
        return rows[0]

    def restrictions(self, device_id: int) -> list[dict[str, Any]]:
        return self.client.db_read(
            "SELECT restriction_id, device_id, source_type, source_id, restriction_code, active_marker, "
            "       released_at, reason FROM asset_device_restriction WHERE device_id=%s ORDER BY restriction_id",
            (device_id,))

    def restriction_counts(self, device_id: int) -> dict[str, tuple[int, int]]:
        """按来源分组：(活动, 已释放)。activity 判据与 P6 一致：active_marker=0 为活动。"""
        rows = self.client.db_read(
            "SELECT source_type, "
            "       SUM(CASE WHEN active_marker = 0 THEN 1 ELSE 0 END) AS active_count, "
            "       SUM(CASE WHEN active_marker <> 0 THEN 1 ELSE 0 END) AS released_count "
            "  FROM asset_device_restriction WHERE device_id=%s GROUP BY source_type", (device_id,))
        return {str(r["source_type"]): (int(r["active_count"] or 0), int(r["released_count"] or 0))
                for r in rows}

    def item_row(self, item_id: int) -> dict[str, Any]:
        rows = self.client.db_read(
            "SELECT item_id, task_id, device_id, baseline_asset_code, baseline_lab_id, baseline_department_id, "
            "       baseline_keeper_user_id, baseline_location, baseline_device_status, baseline_custody_status, "
            "       baseline_lifecycle_status, baseline_service_status, baseline_open_scope, baseline_captured_at, "
            "       actual_status, actual_location, actual_keeper_user_id, check_note, verify_status, "
            "       verifier_user_id, verified_at, verify_note, frozen, restriction_id, version, checker_user_id "
            "  FROM asset_inventory_item WHERE item_id=%s", (item_id,))
        assert rows, f"盘点明细 {item_id} 不存在"
        return rows[0]

    def drift_rows(self, item_id: int) -> list[dict[str, Any]]:
        return self.client.db_read(
            "SELECT drift_id, task_id, item_id, device_id, field_name, baseline_value, current_value, "
            "       detect_stage, detected_at FROM asset_inventory_item_drift WHERE item_id=%s "
            " ORDER BY drift_id", (item_id,))

    def task_row(self, task_id: int) -> dict[str, Any]:
        rows = self.client.db_read(
            "SELECT task_id, task_code, task_name, lab_id, college_id, task_status, checker_user_id, "
            "       verifier_user_id, baseline_version, baseline_locked_at, completed_at, version, del_flag "
            "  FROM asset_inventory_task WHERE task_id=%s", (task_id,))
        assert rows, f"盘点任务 {task_id} 不存在"
        return rows[0]

    def disc_row(self, discrepancy_id: int) -> dict[str, Any]:
        rows = self.client.db_read(
            "SELECT discrepancy_id, task_id, item_id, device_id, discrepancy_type, status, "
            "       COALESCE(resolution, proposed_resolution) AS resolution, "
            "       proposed_resolution, proposed_by, handled_by, handling_ref_type, handling_ref_id, "
            "       handling_ref_code, surplus_asset_code, version "
            "  FROM asset_inventory_discrepancy WHERE discrepancy_id=%s", (discrepancy_id,))
        assert rows, f"盘点差异 {discrepancy_id} 不存在"
        return rows[0]

    def pending_losses(self, task_id: int) -> list[dict[str, Any]]:
        return self.client.db_read(
            "SELECT loss_id, loss_code, task_id, item_id, discrepancy_id, device_id, asset_code, status, "
            "       approved_by, version FROM asset_inventory_pending_loss WHERE task_id=%s ORDER BY loss_id",
            (task_id,))

    def events(self, task_id: int, action: str | None = None) -> list[dict[str, Any]]:
        if action is None:
            return self.client.db_read(
                "SELECT event_id, task_id, action, label, note, operator_user_id "
                "  FROM asset_inventory_event WHERE task_id=%s ORDER BY event_id", (task_id,))
        return self.client.db_read(
            "SELECT event_id, task_id, action, label, note, operator_user_id "
            "  FROM asset_inventory_event WHERE task_id=%s AND action=%s ORDER BY event_id",
            (task_id, action))

    def occupancy(self, device_id: int) -> list[dict[str, Any]]:
        return self.client.db_read(
            "SELECT occupancy_id, source_type, source_id, occupancy_status, release_seq "
            "  FROM asset_device_occupancy WHERE device_id=%s AND occupancy_status='ACTIVE' AND release_seq=0",
            (device_id,))

    def loans_of(self, device_id: int) -> list[dict[str, Any]]:
        return self.client.db_read(
            "SELECT loan_id, loan_status, recipient_user_id, return_receiver_user_id FROM asset_loan "
            " WHERE device_id=%s", (device_id,))

    # ---------------- 导出 / 附件 ----------------
    def export(self, task_id: int, alias: str = CREATOR) -> tuple[int, str]:
        return self.client.raw_get_text(alias, f"{TASKS}/{task_id}/export")

    def upload_evidence(self, task_id: int, item_id: int | None = None,
                        discrepancy_id: int | None = None, alias: str = CREATOR) -> dict[str, Any]:
        params: dict[str, Any] = {}
        if item_id is not None:
            params["itemId"] = item_id
        if discrepancy_id is not None:
            params["discrepancyId"] = discrepancy_id
        resp = requests.post(
            f"{self.client.runtime.base_url}{TASKS}/{task_id}/evidence",
            headers=self.client.headers(alias),
            params=params,
            files={"file": (f"{self.mark}.png", PNG_1PX, "image/png")},
            timeout=30,
        )
        body = resp.json() if resp.headers.get("content-type", "").startswith("application/json") else {}
        return {"status": resp.status_code, "body": body, "fileName": f"{self.mark}.png"}

    def evidence_of(self, task_id: int, file_name: str) -> dict[str, Any]:
        rows = self.detail(task_id).get("evidence") or []
        for row in rows:
            if str(row.get("fileName")) == file_name:
                return row
        raise AssertionError(f"任务 {task_id} 的附件列表里没有 {file_name}：{_brief(rows)}")

    def download_evidence(self, evidence_id: int, alias: str) -> tuple[int, bytes]:
        resp = requests.get(f"{self.client.runtime.base_url}/asset/inventory/evidence/{evidence_id}/download",
                            headers=self.client.headers(alias), timeout=30)
        return resp.status_code, resp.content

    # ---------------- 清理 ----------------
    def cleanup(self) -> dict[str, Any]:
        counts: dict[str, Any] = {}
        task_ids = self.task_ids
        if task_ids:
            holders = ",".join(["%s"] * len(task_ids))
            counts["pending_loss"] = self.client.db_exec(
                f"DELETE FROM asset_inventory_pending_loss WHERE task_id IN ({holders})", task_ids)
            counts["drift"] = self.client.db_exec(
                f"DELETE FROM asset_inventory_item_drift WHERE task_id IN ({holders})", task_ids)
            counts["evidence"] = self.client.db_exec(
                f"DELETE FROM asset_inventory_evidence WHERE task_id IN ({holders})", task_ids)
            counts["event"] = self.client.db_exec(
                f"DELETE FROM asset_inventory_event WHERE task_id IN ({holders})", task_ids)
            counts["discrepancy"] = self.client.db_exec(
                f"DELETE FROM asset_inventory_discrepancy WHERE task_id IN ({holders})", task_ids)
            counts["item"] = self.client.db_exec(
                f"DELETE FROM asset_inventory_item WHERE task_id IN ({holders})", task_ids)
            counts["task"] = self.client.db_exec(
                f"DELETE FROM asset_inventory_task WHERE task_id IN ({holders})", task_ids)
        if self.transfer_ids:
            holders = ",".join(["%s"] * len(self.transfer_ids))
            counts["approval_task"] = self.client.db_exec(
                f"DELETE FROM asset_approval_task WHERE instance_id IN "
                f"(SELECT instance_id FROM asset_approval_instance "
                f" WHERE business_type='TRANSFER' AND business_id IN ({holders}))", self.transfer_ids)
            counts["approval_instance"] = self.client.db_exec(
                f"DELETE FROM asset_approval_instance WHERE business_type='TRANSFER' "
                f"AND business_id IN ({holders})", self.transfer_ids)
            counts["transfer"] = self.client.db_exec(
                f"DELETE FROM asset_device_transfer WHERE transfer_id IN ({holders})", self.transfer_ids)
        if self.device_ids:
            holders = ",".join(["%s"] * len(self.device_ids))
            counts["restriction"] = self.client.db_exec(
                f"DELETE FROM asset_device_restriction WHERE device_id IN ({holders})", self.device_ids)
            counts["maintenance_record"] = self.client.db_exec(
                f"DELETE FROM asset_maintenance_record WHERE order_id IN "
                f"(SELECT order_id FROM asset_maintenance_order WHERE device_id IN ({holders}))",
                self.device_ids)
            counts["maintenance_budget"] = self.client.db_exec(
                f"DELETE FROM asset_maintenance_budget_version WHERE order_id IN "
                f"(SELECT order_id FROM asset_maintenance_order WHERE device_id IN ({holders}))",
                self.device_ids)
            counts["maintenance_order"] = self.client.db_exec(
                f"DELETE FROM asset_maintenance_order WHERE device_id IN ({holders})", self.device_ids)
            counts["use_event"] = self.client.db_exec(
                f"DELETE FROM asset_use_event WHERE (biz_type='LOAN' AND biz_id IN "
                f"(SELECT loan_id FROM asset_loan WHERE device_id IN ({holders}))) OR "
                f"(biz_type='RESERVATION' AND biz_id IN "
                f"(SELECT reservation_id FROM asset_device_reservation WHERE device_id IN ({holders})))",
                self.device_ids + self.device_ids)
            counts["loan_inspection"] = self.client.db_exec(
                f"DELETE FROM asset_loan_return_inspection WHERE loan_id IN "
                f"(SELECT loan_id FROM asset_loan WHERE device_id IN ({holders}))", self.device_ids)
            counts["loan_handover"] = self.client.db_exec(
                f"DELETE FROM asset_loan_handover WHERE loan_id IN "
                f"(SELECT loan_id FROM asset_loan WHERE device_id IN ({holders}))", self.device_ids)
            counts["loan"] = self.client.db_exec(
                f"DELETE FROM asset_loan WHERE device_id IN ({holders})", self.device_ids)
            counts["reservation"] = self.client.db_exec(
                f"DELETE FROM asset_device_reservation WHERE device_id IN ({holders})", self.device_ids)
            counts["usage"] = self.client.db_exec(
                f"DELETE FROM asset_usage_record WHERE device_id IN ({holders})", self.device_ids)
            counts["occupancy"] = self.client.db_exec(
                f"DELETE FROM asset_device_occupancy WHERE device_id IN ({holders})", self.device_ids)
            counts["custody_change"] = self.client.db_exec(
                f"DELETE FROM asset_custody_change WHERE device_id IN ({holders})", self.device_ids)
            counts["custody"] = self.client.db_exec(
                f"DELETE FROM asset_device_custody WHERE device_id IN ({holders})", self.device_ids)
            counts["devices"] = self.client.db_exec(
                "DELETE FROM asset_device WHERE asset_code LIKE %s", (self.mark + "%",))
        if self.lab_ids:
            counts["labs"] = self.client.db_exec(
                "DELETE FROM asset_lab WHERE lab_code LIKE %s", (self.mark + "%",))
        counts["remaining_marked_devices"] = int(self.client.db_scalar(
            "SELECT COUNT(*) FROM asset_device WHERE asset_code LIKE %s", (self.mark + "%",)) or 0)
        counts["remaining_marked_tasks"] = int(self.client.db_scalar(
            "SELECT COUNT(*) FROM asset_inventory_task WHERE task_name LIKE %s", (self.mark + "%",)) or 0)
        counts["remaining_marked_labs"] = int(self.client.db_scalar(
            "SELECT COUNT(*) FROM asset_lab WHERE lab_code LIKE %s", (self.mark + "%",)) or 0)
        counts["device_count_after"] = int(self.client.db_scalar("SELECT COUNT(*) FROM asset_device") or 0)
        return counts


@pytest.fixture()
def fx(client: SutClient, run_key: str):
    fixture = InventoryFixture(client, run_key)
    try:
        yield fixture
    finally:
        counts = fixture.cleanup()
        assert counts.get("remaining_marked_devices", 0) == 0, f"P8 夹具设备清理不干净：{counts}"
        assert counts.get("remaining_marked_tasks", 0) == 0, f"P8 盘点任务清理不干净：{counts}"
        assert counts.get("remaining_marked_labs", 0) == 0, f"P8 夹具实验室清理不干净：{counts}"
        assert counts.get("device_count_after") == fixture.device_count_before, (
            f"设备总数必须回到测试前 {fixture.device_count_before}，实际 {counts.get('device_count_after')}"
            f"（{counts}）")


# --------------------------------------------------------------------------- §1/§2 基准不可变


def test_inventory_baseline_immutable_and_unchecked_cannot_close(fx: InventoryFixture) -> None:
    """§2：基准列只在 create-baseline 写一次；之后的台账变动只进 drift；未复核行不能 complete。"""
    lab_id = fx.lab()
    device = fx.device(1, lab_id, open_scope="LAB")
    other = fx.device(2, lab_id, open_scope="LAB")
    device_id = int(device["device_id"])

    task = fx.task(lab_id)
    task_id = int(task["taskId"])
    baseline_location = device["location"]
    baseline_keeper = device["keeper_user_id"]

    data = fx.baseline(task_id)
    assert data["taskStatus"] == "IN_PROGRESS", f"下达基准后应为 IN_PROGRESS：{data}"
    assert int(data["baselineVersion"]) == 1
    assert int(data["totalCount"]) == 2, f"基准应覆盖夹具实验室的 2 台设备，实际 {data}"
    assert int(data["frozenCount"]) == 2
    assert int(data["version"]) == 1

    item = fx.item_of(task_id, device_id)
    item_id = int(item["itemId"])
    assert item["baseline"]["location"] == baseline_location
    assert int(item["baseline"]["labId"]) == lab_id
    assert item["baseline"]["keeperUserId"] == baseline_keeper

    # 每台设备一条 INVENTORY_FROZEN，source_id 指向本次任务；行上 frozen=1 且回指同一条限制
    freeze = [r for r in fx.restrictions(device_id) if r["source_type"] == "INVENTORY"]
    assert len(freeze) == 1, f"每台设备只应有一条本次盘点的冻结：{fx.restrictions(device_id)}"
    assert freeze[0]["restriction_code"] == FREEZE_CODE
    assert int(freeze[0]["source_id"]) == task_id
    assert int(freeze[0]["active_marker"]) == 0, "刚下达基准时冻结必须是活动状态"
    assert int(item["frozen"]) == 1
    assert int(item["restrictionId"]) == int(freeze[0]["restriction_id"])

    # P7 位置纠错把设备位置改掉（冻结只拦「挪走」，不拦改位置文字）
    _data(*fx.client.api_as(CREATOR, "POST", "/asset/custody-changes/location-fix", {
        "deviceId": device_id,
        "toLocation": "AI-P8-MOVED",
        "reason": f"{fx.mark} 基准后货架号更正",
    }), "位置纠错")
    moved = fx.device_row(device_id)
    assert moved["location"] == "AI-P8-MOVED"
    assert moved["location"] != baseline_location

    # 自盘：baseline 必须保持原值（drift 断言放到最后，避免一处红把其余结论一起挡掉）
    status, body = fx.self_check(task_id, item_id, actual="FOUND", location="AI-P8-MOVED")
    checked = _data(status, body, "自盘")
    assert checked["verifyStatus"] == "PENDING"

    row = fx.item_row(item_id)
    assert int(row["baseline_lab_id"]) == lab_id, f"baseline_lab_id 不得被改写：{row}"
    assert row["baseline_keeper_user_id"] == baseline_keeper, f"baseline_keeper 不得被改写：{row}"
    assert row["baseline_location"] == baseline_location, f"baseline_location 不得被改写：{row}"
    assert row["actual_location"] == "AI-P8-MOVED"

    # 未复核行（另一台设备仍 PENDING）→ complete 409 ASSET_INVENTORY_UNVERIFIED
    pending = fx.item_of(task_id, int(other["device_id"]))
    assert pending["verifyStatus"] == "PENDING"
    code = _refused(*fx.complete(task_id), (UNVERIFIED,), "存在未复核行时完成盘点", http=(409,))
    assert code == UNVERIFIED
    assert fx.task_row(task_id)["task_status"] == "IN_PROGRESS", "被拒的完成不得改任务状态"
    assert fx.item_row(int(pending["itemId"]))["verify_status"] == "PENDING", \
        "被拒的完成不得顺手把未复核行标成已复核"
    assert fx.restriction_counts(device_id).get("INVENTORY") == (1, 0), \
        "被拒的完成不得释放冻结"

    # drift：基准之后的位置变动必须留痕（§2），详情同时给 baseline 与 current
    drift_fields = {str(d.get("field")) for d in (checked.get("drifts") or [])}
    assert "location" in drift_fields, f"基准后位置变动必须记 drift，实际 {checked.get('drifts')}"
    drifts = fx.drift_rows(item_id)
    location_drifts = [d for d in drifts if d["field_name"] == "location"]
    assert location_drifts, f"asset_inventory_item_drift 必须有 location 行，实际 {drifts}"
    assert location_drifts[0]["baseline_value"] == baseline_location
    assert location_drifts[0]["current_value"] == "AI-P8-MOVED"
    assert location_drifts[0]["detect_stage"] == "SELF_CHECK"

    detail_item = fx.item_of(task_id, device_id)
    assert detail_item["baseline"]["location"] == baseline_location
    assert detail_item["current"]["location"] == "AI-P8-MOVED"
    assert detail_item["drifted"] is True
    detail_keys = sorted({k for d in detail_item["drifts"] for k in d})
    assert {str(d.get("field")) for d in detail_item["drifts"]} >= {"location"}, (
        f"详情 items[].drifts 的字段名必须是契约 §6 的 field/label，实际键 {detail_keys}")

    # 契约 §2「在自盘与复核时各比对一次」：复核阶段同一字段再留一行（每阶段一行）
    _data(*fx.verify_line(task_id, item_id, decision="CONFIRM"), "复核确认")
    verify_drifts = [d for d in fx.drift_rows(item_id)
                     if d["field_name"] == "location" and d["detect_stage"] == "VERIFY"]
    assert verify_drifts, f"复核阶段必须再比对一次并留痕，实际 {fx.drift_rows(item_id)}"
    assert verify_drifts[0]["baseline_value"] == baseline_location
    assert verify_drifts[0]["current_value"] == "AI-P8-MOVED"
    assert fx.item_row(item_id)["verify_status"] == "CONFIRMED"


# --------------------------------------------------------------------------- §3 冻结只拦挪走


def test_frozen_item_blocks_transfer_but_not_normal_use(fx: InventoryFixture) -> None:
    """§3：INVENTORY_FROZEN 拦调拨，不拦预约/借出，也不改 service_status。"""
    lab_id = fx.lab()
    for_transfer = fx.device(1, lab_id, open_scope="LAB")
    for_use = fx.device(2, lab_id, open_scope="UNIVERSITY")

    task = fx.task(lab_id)
    task_id = int(task["taskId"])
    service_before = fx.device_row(int(for_transfer["device_id"]))["service_status"]
    assert service_before == "READY", f"夹具设备应处于 READY，实际 {service_before}"
    fx.baseline(task_id)

    # 冻结不改 service_status（契约 §3「不变（READY 仍是 READY）」）
    frozen = fx.device_row(int(for_transfer["device_id"]))
    assert frozen["service_status"] == service_before, f"冻结不得改 service_status：{frozen}"
    assert frozen["service_status"] != "STOPPED"

    # 调拨：发起或提交必须被盘点冻结拦住（后端在发起处就拦，早于 create 也接受）
    transfer_id: int | None = None
    blocked_at = "发起调拨"
    status, body = fx.client.api_as(CHECKER, "POST", "/asset/transfers", {
        "deviceId": int(for_transfer["device_id"]),
        "toLabId": 2,
        "toKeeperUserId": fx.uid("lab_manager02"),
        "toLocation": "AI-P8-TRANSFER",
        "reason": f"{fx.mark} 冻结期间的调拨",
        "idempotencyKey": fx.key("transfer"),
    })
    if status == 200 and body.get("code") == 200:
        transfer_id = int(body["data"]["transferId"])
        fx.transfer_ids.append(transfer_id)
        blocked_at = "提交调拨"
        detail = _data(*fx.client.api_as(CHECKER, "GET", f"/asset/transfers/{transfer_id}"),
                       "读调拨详情")
        status, body = fx.client.api_as(CHECKER, "POST", f"/asset/transfers/{transfer_id}/submit",
                                        {"version": int(detail["version"]),
                                         "idempotencyKey": fx.key("transfer-submit")})
    code = _refused(status, body, (RESTRICTED,), f"冻结设备{blocked_at}", http=(409,))
    assert code == RESTRICTED
    message = str(body.get("msg") or "")
    assert ("盘点" in message) or ("INVENTORY" in message.upper()), \
        f"{blocked_at}的拦截信息必须指向盘点冻结，实际：{message}"
    if transfer_id is not None:
        row = fx.client.db_read("SELECT transfer_status FROM asset_device_transfer WHERE transfer_id=%s",
                                (transfer_id,))
        assert row and row[0]["transfer_status"] == "DRAFT", f"被拒的提交不得推进调拨状态：{row}"

    # 预约与借出照常（统一可用性必须把 INVENTORY_FROZEN 排除）
    start = _now() + timedelta(days=3)
    _data(*fx.client.api_as(STUDENT, "POST", "/asset/reservations", {
        "deviceId": int(for_use["device_id"]),
        "purpose": f"{fx.mark} 冻结期间预约",
        "startTime": _ts(start),
        "endTime": _ts(start + timedelta(hours=2)),
        "idempotencyKey": fx.key("reservation"),
    }), "冻结期间预约")
    _data(*fx.client.api_as(STUDENT, "POST", "/asset/loans", {
        "deviceId": int(for_use["device_id"]),
        "purpose": f"{fx.mark} 冻结期间借出申请",
        "borrowTime": _ts(start + timedelta(days=1)),
        "expectedReturnTime": _ts(start + timedelta(days=2)),
        "idempotencyKey": fx.key("loan"),
    }), "冻结期间借出申请")

    after = fx.device_row(int(for_transfer["device_id"]))
    assert after["service_status"] == service_before, f"冻结期间 service_status 不得变化：{after}"
    counts = fx.restriction_counts(int(for_transfer["device_id"]))
    assert counts.get("INVENTORY") == (1, 0), f"冻结限制应仍为活动：{counts}"


# --------------------------------------------------------------------------- §3 在借设备


def test_loan_device_missing_is_refused_until_business_resolved(fx: InventoryFixture) -> None:
    """§3：在借设备不能直接记盘亏；归还有真实业务闭环后才可记 MISSING。"""
    lab_id = fx.lab()
    device = fx.device(1, lab_id, open_scope="UNIVERSITY")
    device_id = int(device["device_id"])

    task = fx.task(lab_id)
    task_id = int(task["taskId"])
    fx.baseline(task_id)
    item = fx.item_of(task_id, device_id)
    item_id = int(item["itemId"])

    loan_id = fx.borrowed(device_id)
    assert fx.occupancy(device_id), "借出后必须有实物占用"
    assert [r["loan_status"] for r in fx.loans_of(device_id)] == ["BORROWED"]

    # 在借时自盘记盘亏 → 409 ASSET_INVENTORY_BUSINESS_ACTIVE，且不落任何自盘结果
    code = _refused(*fx.self_check(task_id, item_id, actual="MISSING"),
                    (BUSINESS_ACTIVE,), "在借设备自盘记盘亏", http=(409,))
    assert code == BUSINESS_ACTIVE
    untouched = fx.item_row(item_id)
    assert untouched["actual_status"] is None, f"被拒的自盘不得写入结果：{untouched}"
    assert untouched["verify_status"] == "PENDING"

    context = fx.item_of(task_id, device_id)["businessContext"]
    assert context.get("active") is True, f"在借时 businessContext.active 必须为真：{context}"
    assert str(context.get("sourceType")).upper() == "LOAN", f"来源应为 LOAN：{context}"

    # 归还（真实两段）→ 业务结束后再记 MISSING 可以通过
    fx.return_loan(loan_id)
    assert fx.occupancy(device_id) == [], "归还核验后必须释放占用"
    assert [r["loan_status"] for r in fx.loans_of(device_id)] == ["RETURNED"]

    data = _data(*fx.self_check(task_id, item_id, actual="MISSING"), "归还后自盘记盘亏")
    assert data["actualStatus"] == "MISSING"
    row = fx.item_row(item_id)
    assert row["actual_status"] == "MISSING"
    assert row["verify_status"] == "PENDING", "自盘结果写完后仍需独立复核"


# --------------------------------------------------------------------------- §4 指派与职责分离


def test_self_count_and_verify_are_separately_assigned(fx: InventoryFixture) -> None:
    """§4：自盘只认 checker、复核只认 verifier；两者必须不同（create 就拒同人）。"""
    lab_id = fx.lab()
    device = fx.device(1, lab_id, open_scope="LAB")
    device_id = int(device["device_id"])

    # 下达时 checker == verifier → 400 ASSET_INVALID_ARGUMENT（职责分离在创建处就成立）
    status, body = fx.create_task(lab_id, checker=CHECKER, verifier=CHECKER)
    code = _refused(status, body, (INVALID_ARGUMENT, SELF_VERIFY, STATE_CONFLICT),
                    "同一个人同时当自盘执行人与复核人", http=(400, 403, 409))
    assert code == INVALID_ARGUMENT, f"同人指派应为 ASSET_INVALID_ARGUMENT，实际 {code}"

    task = fx.task(lab_id)
    task_id = int(task["taskId"])
    fx.baseline(task_id)
    item = fx.item_of(task_id, device_id)
    item_id = int(item["itemId"])

    # 非 checker（有 INVENTORY_CHECK 能力但不是本次指派）自盘 → 403 ASSET_NOT_ASSIGNEE
    code = _refused(*fx.self_check(task_id, item_id, alias=CREATOR),
                    (NOT_ASSIGNEE,), "非 checker 代为自盘", http=(403,))
    assert code == NOT_ASSIGNEE
    assert fx.item_row(item_id)["actual_status"] is None, "被拒的自盘不得写入结果"

    # 非 verifier（有 INVENTORY_VERIFY 能力但不是本次指派）复核 → 403
    # 注：先自盘一行，否则「未自盘」会先被 INVENTORY_STATE 拦掉，验不到指派判据。
    _data(*fx.self_check(task_id, item_id), "checker 自盘")
    code = _refused(*fx.verify_line(task_id, item_id, alias=CREATOR),
                    (NOT_ASSIGNEE, SELF_VERIFY), "非 verifier 代为复核", http=(403,))
    assert code == NOT_ASSIGNEE

    # checker 复核自己自盘的行：实现先判 verifier 指派，再判行级自审；且 lab_manager 岗位没有
    # ``asset:inventory:verify`` 菜单，菜单层就会拒。三条语义都是「这一步不该他做」，
    # 因此允许三种业务码之一（行级 ASSET_INVENTORY_SELF_VERIFY 是可保留的防御性分支）。
    code = _refused(*fx.verify_line(task_id, item_id, alias=CHECKER),
                    (NOT_ASSIGNEE, SELF_VERIFY, FORBIDDEN), "checker 复核自己自盘的行", http=(403,))
    assert code in (NOT_ASSIGNEE, SELF_VERIFY, FORBIDDEN)
    fx.findings["self_verify_code"] = code
    assert fx.item_row(item_id)["verify_status"] == "PENDING", "被拒的复核不得改复核结论"

    # 正常指派走通：verifier 独立确认
    data = _data(*fx.verify_line(task_id, item_id, decision="CONFIRM"), "独立复核")
    assert data["verifyStatus"] == "CONFIRMED"
    assert data.get("discrepancyId") is None, "确认路线不得产生差异单"
    row = fx.item_row(item_id)
    assert row["verify_status"] == "CONFIRMED"
    assert int(row["verifier_user_id"]) == fx.uid(VERIFIER)
    assert int(row["checker_user_id"]) == fx.uid(CHECKER), "自盘人必须是任务指定的 checker"
    assert row["verified_at"] is not None
    view = fx.item_of(task_id, device_id)
    assert view["verifierUserId"] == fx.uid(VERIFIER)
    assert view["checkerUserId"] == fx.uid(CHECKER)


# --------------------------------------------------------------------------- §4 差异独立审批


def test_discrepancy_requires_independent_approval(fx: InventoryFixture) -> None:
    """§4：申请人不能自批；LOSS 路线只有校级能批；校级批准后 APPROVED。"""
    lab_id = fx.lab()
    device = fx.device(1, lab_id, open_scope="LAB")
    secondary = fx.device(2, lab_id, open_scope="LAB")
    task = fx.task(lab_id)
    task_id = int(task["taskId"])
    fx.baseline(task_id)

    item = fx.item_of(task_id, int(device["device_id"]))
    disc_id = fx.discrepancy_from(task_id, int(item["itemId"]), actual="MISSING")
    row = fx.disc_row(disc_id)
    assert row["discrepancy_type"] == "MISSING", f"盘亏差异类型应为 MISSING：{row}"
    assert row["status"] == "OPEN"

    # 申请人 = clerk101（具备 INVENTORY_DISCREPANCY_SUBMIT + 学院范围）
    data = _data(*fx.submit_disc(task_id, disc_id, "LOSS_DISPOSAL"), "提交盘亏差异")
    assert data["status"] == "IN_REVIEW"
    row = fx.disc_row(disc_id)
    assert int(row["proposed_by"]) == fx.uid(CREATOR), f"申请人必须是提交人：{row}"
    assert fx.disc_of(task_id, disc_id)["applicantUserId"] == fx.uid(CREATOR)

    # 申请人自批：能力矩阵里申请岗没有 INVENTORY_APPROVE，能力层先拒；
    # 若带业务码，必须是 ASSET_SELF_APPROVAL（契约 §4）。
    status, body = fx.decide_disc(task_id, disc_id, CREATOR)
    code = _refused(status, body, (SELF_APPROVAL, FORBIDDEN), "申请人审批自己提交的差异", http=(403,))
    fx.findings["self_approval_code"] = code
    assert fx.disc_row(disc_id)["status"] == "IN_REVIEW", "被拒的自批不得改差异状态"

    # 学院审批人批 LOSS 路线 → 403（需校级）
    code = _refused(*fx.decide_disc(task_id, disc_id, COLLEGE_APPROVER),
                    (FORBIDDEN, INVENTORY_STATE), "学院审批人批准盘亏路线", http=(403,))
    assert code == FORBIDDEN
    assert fx.disc_row(disc_id)["status"] == "IN_REVIEW", "学院批准不得推进盘亏差异"

    # 校级审批通过
    data = _data(*fx.decide_disc(task_id, disc_id, SCHOOL_APPROVER), "校级批准盘亏路线")
    assert data["status"] == "APPROVED"
    assert data.get("nextAction"), f"批准后必须给出下一步：{data}"
    row = fx.disc_row(disc_id)
    assert row["status"] == "APPROVED"
    # 契约把该字段叫 resolution；表里沿用旧列 proposed_resolution（两者取并集断言，避免把实现列名当契约）
    assert row["resolution"] == "LOSS_DISPOSAL", f"处置方式必须落库：{row}"
    assert int(row["handled_by"]) == fx.uid(SCHOOL_APPROVER)
    assert fx.disc_of(task_id, disc_id)["approverUserId"] == fx.uid(SCHOOL_APPROVER)

    # 再确认一次「审批岗能不能当申请人」：能走到的话，自批必须被 ASSET_SELF_APPROVAL 拦住；
    # 走不到（菜单/能力不重叠）就如实记录为契约不可达分支，不偷偷放宽。
    second_item = fx.item_of(task_id, int(secondary["device_id"]))
    second_disc = fx.discrepancy_from(task_id, int(second_item["itemId"]), actual="MISSING")
    status, body = fx.submit_disc(task_id, second_disc, "LOSS_DISPOSAL", alias=COLLEGE_APPROVER)
    if status == 200 and body.get("code") == 200:
        code = _refused(*fx.decide_disc(task_id, second_disc, COLLEGE_APPROVER),
                        (SELF_APPROVAL,), "审批岗申请人自批", http=(403,))
        assert code == SELF_APPROVAL
        fx.findings["self_approval_branch"] = "reachable"
    else:
        fx.findings["self_approval_branch"] = f"unreachable(HTTP {status}, code={_error_code(body)})"
        assert status in (400, 403), f"审批岗提交差异只能被拒，实际 {status} {_brief(body)}"


# --------------------------------------------------------------------------- §1 差异分流


def test_difference_routes_are_distinct(fx: InventoryFixture) -> None:
    """§1：DAMAGED→P6 工单、SURPLUS→查重与真实设备、LOCATION→P7 单据，三条路线互不冒充。

    顺序：LOCATION 依赖 P7 的位置纠错单据，放在最后，避免它先失败把另外两条路线的
    结论一起挡掉（三条路线各自独立，互不借用对方的前置）。
    """
    lab_id = fx.lab()
    dmg_device = fx.device(1, lab_id, open_scope="LAB")
    surplus_device = fx.device(2, lab_id, open_scope="LAB")
    loc_device = fx.device(3, lab_id, open_scope="LAB")
    # 位置差异要落到 P7 交接单上：设备必须有保管人（无保管人时 P7 只改文本不建单）
    fx.make_keeper(loc_device)

    task = fx.task(lab_id)
    task_id = int(task["taskId"])
    baseline = fx.baseline(task_id)
    assert int(baseline["totalCount"]) == 3

    # ---------------- DAMAGED：损坏 → 差异 → 衔接 P6 维修工单（引用已存在的真实工单）
    dmg_id = int(dmg_device["device_id"])
    dmg_item = int(fx.item_of(task_id, dmg_id)["itemId"])
    dmg_disc = fx.discrepancy_from(task_id, dmg_item, actual="DAMAGED")
    assert fx.disc_row(dmg_disc)["discrepancy_type"] == "DAMAGED"
    _data(*fx.submit_disc(task_id, dmg_disc, "REPAIR"), "提交损坏差异")
    _data(*fx.decide_disc(task_id, dmg_disc, COLLEGE_APPROVER), "学院批准维修")
    order_id = fx.report_fault(dmg_id)
    data = _data(*fx.apply_handling(task_id, dmg_disc, {"maintenanceOrderId": order_id}),
                 "衔接维修工单")
    assert data["status"] == "RESOLVING"
    assert data["handlingRefType"] == "MAINTENANCE", f"损坏差异必须衔接 P6：{data}"
    orders = fx.client.db_read(
        "SELECT order_id, device_id, maintenance_status FROM asset_maintenance_order WHERE order_id=%s",
        (int(data["handlingRefId"]),))
    assert orders, f"维修工单必须真实存在：refId={data['handlingRefId']}"
    assert int(orders[0]["device_id"]) == dmg_id
    assert fx.disc_row(dmg_disc)["handling_ref_type"] == "MAINTENANCE"

    # 维修未验收时不能办结（P8 不能替 P6 收口）
    _refused(*fx.resolve_disc(task_id, dmg_disc), (INVENTORY_STATE,), "维修未验收就办结差异", http=(409,))

    # ---------------- SURPLUS：查重命中 409；未命中 → APPROVED；必须真实设备才能 RESOLVING
    code = _refused(*fx.surplus(task_id, {
        "assetCode": surplus_device["asset_code"],
        "deviceName": "重复盘盈应被拒",
        "note": f"{fx.mark} 盘盈查重",
    }), (SURPLUS_DUPLICATE,), "盘盈资产编号查重", http=(409,))
    assert code == SURPLUS_DUPLICATE

    surplus_code = f"{fx.mark}_SURP01"
    data = _data(*fx.surplus(task_id, {
        "assetCode": surplus_code,
        "deviceName": f"{surplus_code} 现场发现的设备",
        "model": "AI-P8-MODEL",
        "serialNo": f"{fx.mark}-SN01",
        "location": "AI-P8-FOUND",
        "note": f"{fx.mark} 盘盈登记",
    }), "盘盈登记")
    assert data["status"] == "OPEN"
    surplus_disc = int(data["discrepancyId"])
    assert fx.disc_row(surplus_disc)["discrepancy_type"] == "SURPLUS"
    assert fx.disc_row(surplus_disc)["device_id"] is None, "盘盈差异没有台账设备"

    _data(*fx.submit_disc(task_id, surplus_disc, "SURPLUS_REGISTER"), "提交盘盈差异")
    data = _data(*fx.decide_disc(task_id, surplus_disc, COLLEGE_APPROVER), "学院批准盘盈")
    assert data["status"] == "APPROVED"

    # 没有真实设备 ID：不能凭字符串自造资产
    device_count = int(fx.client.db_scalar("SELECT COUNT(*) FROM asset_device") or 0)
    _refused(*fx.apply_handling(task_id, surplus_disc, {}),
             (INVALID_ARGUMENT, INVENTORY_STATE, STATE_CONFLICT, NOT_FOUND), "盘盈缺真实设备", http=(400, 404, 409))
    _refused(*fx.apply_handling(task_id, surplus_disc, {"deviceId": 99999999}),
             (NOT_FOUND, INVALID_ARGUMENT, INVENTORY_STATE), "盘盈指向不存在的设备", http=(400, 404, 409))
    assert int(fx.client.db_scalar("SELECT COUNT(*) FROM asset_device") or 0) == device_count, \
        "失败的衔接不得创建任何资产"

    # 由学校经办按历史补录生成真实设备（编号必须与盘盈登记一致），才能 RESOLVING
    real = fx.device(4, lab_id, open_scope="LAB", asset_code=surplus_code)
    data = _data(*fx.apply_handling(task_id, surplus_disc, {"deviceId": int(real["device_id"])}),
                 "盘盈衔接真实补录设备")
    assert data["status"] == "RESOLVING"
    assert data["handlingRefType"] == "LEGACY_DEVICE"
    assert int(data["handlingRefId"]) == int(real["device_id"])
    assert fx.disc_row(surplus_disc)["handling_ref_type"] == "LEGACY_DEVICE"

    # ---------------- LOCATION：基准后位置变动 → 差异 → 衔接 P7 位置纠错单
    loc_id = int(loc_device["device_id"])
    _data(*fx.client.api_as(CREATOR, "POST", "/asset/custody-changes/location-fix", {
        "deviceId": loc_id, "toLocation": "AI-P8-DRIFT",
        "reason": f"{fx.mark} 基准后位置漂移",
    }), "基准后位置纠错")
    loc_item = int(fx.item_of(task_id, loc_id)["itemId"])
    loc_disc = fx.discrepancy_from(task_id, loc_item, actual="FOUND", location="AI-P8-DRIFT")
    assert fx.disc_row(loc_disc)["discrepancy_type"] == "LOCATION", \
        f"位置漂移的差异类型应为 LOCATION：{fx.disc_row(loc_disc)}"
    _data(*fx.submit_disc(task_id, loc_disc, "LOCATION_FIX"), "提交位置差异")
    _data(*fx.decide_disc(task_id, loc_disc, COLLEGE_APPROVER), "学院批准位置纠错")
    data = _data(*fx.apply_handling(task_id, loc_disc, {"toLocation": "AI-P8-FIXED"}), "衔接位置纠错")
    assert data["status"] == "RESOLVING"
    assert data["handlingRefType"] == "CUSTODY_CHANGE", (
        f"设备有保管人时必须落到 P7 交接单，实际 {data}")
    change = fx.client.db_read(
        "SELECT change_id, device_id, change_type, from_location, to_location, status "
        "  FROM asset_custody_change WHERE change_id=%s", (int(data["handlingRefId"]),))
    assert change, f"P7 单据必须真实存在：refId={data['handlingRefId']}"
    assert int(change[0]["device_id"]) == loc_id
    assert change[0]["change_type"] == "LOCATION_FIX"
    assert change[0]["to_location"] == "AI-P8-FIXED"
    assert fx.disc_row(loc_disc)["handling_ref_type"] == "CUSTODY_CHANGE"

    # 基准不因基准后新增的资产而重写
    detail = fx.detail(task_id)
    assert len(detail["items"]) == 3, f"基准后新增设备不得写进既有盘点：{len(detail['items'])} 行"
    assert int(detail["task"]["baselineVersion"]) == 1


# --------------------------------------------------------------------------- §1 盘亏待办理


def test_loss_creates_pending_loss_and_keeps_device_unavailable(fx: InventoryFixture) -> None:
    """§1/§3：LOSS 批准只形成待办理 LOSS + INVENTORY_LOSS；complete 释放冻结但不解可用。"""
    lab_id = fx.lab()
    device = fx.device(1, lab_id, open_scope="UNIVERSITY")
    device_id = int(device["device_id"])

    task = fx.task(lab_id)
    task_id = int(task["taskId"])
    fx.baseline(task_id)
    item_id = int(fx.item_of(task_id, device_id)["itemId"])

    # 本用例用「无借用」的设备：complete 没有借用占用可释放，才验得到「不伪造释放」
    assert fx.loans_of(device_id) == [], "本用例必须用无借用设备"
    assert fx.occupancy(device_id) == []

    disc_id = fx.discrepancy_from(task_id, item_id, actual="MISSING")
    _data(*fx.submit_disc(task_id, disc_id, "LOSS_DISPOSAL"), "提交盘亏差异")
    data = _data(*fx.decide_disc(task_id, disc_id, SCHOOL_APPROVER), "校级批准盘亏")
    assert data["status"] == "APPROVED"
    data = _data(*fx.apply_handling(task_id, disc_id, {}), "衔接盘亏待办理")
    assert data["status"] == "RESOLVING"
    assert data["handlingRefType"] == "PENDING_LOSS", f"盘亏必须形成待办理 LOSS：{data}"
    loss_id = int(data["handlingRefId"])

    losses = fx.pending_losses(task_id)
    assert len(losses) == 1, f"盘亏只能形成一行待办理：{losses}"
    assert int(losses[0]["loss_id"]) == loss_id
    assert int(losses[0]["device_id"]) == device_id
    assert losses[0]["status"] == "PENDING_LOSS"
    assert losses[0]["asset_code"] == device["asset_code"]

    counts = fx.restriction_counts(device_id)
    assert counts.get("INVENTORY") == (1, 0), f"冻结仍在：{counts}"
    assert counts.get("INVENTORY_LOSS") == (1, 0), f"盘亏限制必须登记：{counts}"
    loss_rows = [r for r in fx.restrictions(device_id) if r["restriction_code"] == LOSS_CODE]
    assert len(loss_rows) == 1 and int(loss_rows[0]["source_id"]) == loss_id
    assert fx.device_row(device_id)["service_status"] == "STOPPED", "盘亏待处理必须 STOPPED"

    # P8 不能把盘亏标成已解决
    _refused(*fx.resolve_disc(task_id, disc_id), (INVENTORY_STATE,),
             "盘亏待办理由 P8 办结", http=(409,))

    # complete：释放本次冻结，但保留 LOSS
    data = fx.complete_ok(task_id)
    assert data["taskStatus"] == "COMPLETED"
    assert int(data["releasedFreezeCount"]) == 1, f"本次任务 1 台冻结应释放：{data}"
    assert int(data["keptLossCount"]) == 1, f"盘亏限制必须保留：{data}"
    assert int(data["openDiscrepancyCount"]) >= 1, f"任务完成 ≠ 差异办结：{data}"

    # 契约 §1 门槛「任务 COMPLETED ≠ 差异办结」：完成之后从**详情**再读一次，
    # 任务终态与差异未结必须同时成立（只信完成响应等于只看自己刚提交的回执）。
    detail_after = fx.detail(task_id)
    task_after = detail_after["task"]
    assert task_after["taskStatus"] == "COMPLETED"
    assert int(task_after["openDiscrepancyCount"]) >= 1
    disc_after = next(d for d in detail_after["discrepancies"]
                      if int(d["discrepancyId"]) == disc_id)
    assert disc_after["status"] == "RESOLVING"
    assert disc_after["ownerHint"] == "PENDING_LOSS"
    assert disc_after["handlingRefType"] == "PENDING_LOSS"
    assert int(disc_after["handlingRefId"]) == loss_id
    assert disc_after["open"] is True, f"RESOLVING 必须算未结：{disc_after}"
    # 页面展示的「当前责任方」文案必须非空。契约 §6 叫 ownerLabel，实现给 ownerHint 枚举
    # （前端 inventory.js 的 discrepancyOwnerText 用 OWNER_HINT_LABEL 翻译），两处都要有值：
    pending_loss_view = next(row for row in detail_after["pendingLosses"]
                             if int(row["lossId"]) == loss_id)
    assert pending_loss_view.get("ownerLabel"), f"待办理 LOSS 必须带页面文案：{pending_loss_view}"
    owner_text = disc_after.get("ownerLabel") or disc_after.get("ownerHint")
    assert owner_text, f"差异行必须带可显示的责任方（ownerLabel 或 ownerHint）：{disc_after}"

    counts = fx.restriction_counts(device_id)
    assert counts.get("INVENTORY") == (0, 1), f"INVENTORY_FROZEN 必须被释放：{counts}"
    assert counts.get("INVENTORY_LOSS") == (1, 0), f"INVENTORY_LOSS 必须仍在：{counts}"
    assert fx.item_row(item_id)["frozen"] == 0, "释放后行冻结标记应清零"
    assert fx.device_row(device_id)["service_status"] == "STOPPED", "冻结释放后设备仍不可用"

    # 借用占用未被释放/伪造：本用例本来就没有借用，complete 之后也不该冒出来
    assert fx.occupancy(device_id) == [], "complete 不得创建或释放任何实物占用"
    assert fx.loans_of(device_id) == [], "complete 不得伪造借用记录"

    # 新预约 / 新借出被拒
    start = _now() + timedelta(days=5)
    _refused(*fx.client.api_as(STUDENT, "POST", "/asset/reservations", {
        "deviceId": device_id, "purpose": f"{fx.mark} 盘亏设备预约",
        "startTime": _ts(start), "endTime": _ts(start + timedelta(hours=1)),
        "idempotencyKey": fx.key("loss-reservation"),
    }), (STATE_CONFLICT, RESTRICTED), "盘亏设备新预约", http=(409,))
    _refused(*fx.client.api_as(STUDENT, "POST", "/asset/loans", {
        "deviceId": device_id, "purpose": f"{fx.mark} 盘亏设备借用",
        "borrowTime": _ts(start + timedelta(days=1)),
        "expectedReturnTime": _ts(start + timedelta(days=2)),
        "idempotencyKey": fx.key("loss-loan"),
    }), (STATE_CONFLICT, RESTRICTED), "盘亏设备新借出", http=(409,))
    assert fx.task_row(task_id)["task_status"] == "COMPLETED"


# --------------------------------------------------------------------------- §3 只释放本次来源


def test_release_only_this_task_freeze(fx: InventoryFixture) -> None:
    """§3：complete 只释放 source_type=INVENTORY & source_id=task_id 那一批，维修限制不动。"""
    lab_id = fx.lab()
    device = fx.device(1, lab_id, open_scope="UNIVERSITY")
    device_id = int(device["device_id"])

    # 另一来源的限制：P6 报修（真实入口），报修后设备带 FAULT_REPORTED
    order_id = fx.report_fault(device_id)
    counts = fx.restriction_counts(device_id)
    assert counts.get("MAINTENANCE") == (1, 0), f"报修必须留下维修来源限制：{counts}"
    fault_service = fx.device_row(device_id)["service_status"]
    assert fault_service in ("FAULT", "MAINTENANCE"), f"报修后技术状态应为故障类：{fault_service}"

    task = fx.task(lab_id)
    task_id = int(task["taskId"])
    fx.baseline(task_id)
    counts = fx.restriction_counts(device_id)
    assert counts.get("INVENTORY") == (1, 0), f"盘点冻结必须登记：{counts}"
    assert counts.get("MAINTENANCE") == (1, 0), f"维修限制不得被盘点覆盖：{counts}"

    item_id = int(fx.item_of(task_id, device_id)["itemId"])
    _data(*fx.self_check(task_id, item_id, actual="FOUND"), "自盘")
    _data(*fx.verify_line(task_id, item_id, decision="CONFIRM"), "独立复核")
    data = fx.complete_ok(task_id)
    assert int(data["releasedFreezeCount"]) == 1, f"只应释放本任务 1 条冻结：{data}"

    counts = fx.restriction_counts(device_id)
    assert counts.get("INVENTORY") == (0, 1), f"本次盘点冻结必须释放：{counts}"
    assert counts.get("MAINTENANCE") == (1, 0), f"维修来源限制必须仍在：{counts}"
    inventory_rows = [r for r in fx.restrictions(device_id) if r["source_type"] == "INVENTORY"]
    assert inventory_rows and int(inventory_rows[0]["active_marker"]) != 0
    assert inventory_rows[0]["released_at"] is not None
    assert int(inventory_rows[0]["source_id"]) == task_id
    assert fx.item_row(item_id)["frozen"] == 0

    # 设备仍不可用（故障限制还在），服务状态不回到 READY
    assert fx.device_row(device_id)["service_status"] != "READY", "维修限制未结，设备不应回到 READY"
    start = _now() + timedelta(days=7)
    _refused(*fx.client.api_as(STUDENT, "POST", "/asset/reservations", {
        "deviceId": device_id, "purpose": f"{fx.mark} 故障设备预约",
        "startTime": _ts(start), "endTime": _ts(start + timedelta(hours=1)),
        "idempotencyKey": fx.key("fault-reservation"),
    }), (STATE_CONFLICT, RESTRICTED), "故障设备新预约", http=(409,))
    assert fx.client.db_scalar(
        "SELECT COUNT(*) FROM asset_inventory_discrepancy WHERE task_id=%s", (task_id,)) == 0, \
        "本用例不应产生差异单"
    assert order_id in [int(r["order_id"]) for r in fx.client.db_read(
        "SELECT order_id FROM asset_maintenance_order WHERE device_id=%s", (device_id,))]


# --------------------------------------------------------------------------- §1/A35 并发与幂等


def test_concurrent_complete_is_idempotent(fx: InventoryFixture) -> None:
    """A35：同 version 并发 complete 只赢一次；同键重放返回原结果且不产生第二条副作用。"""
    lab_id = fx.lab()
    devices = [fx.device(1, lab_id, open_scope="LAB"), fx.device(2, lab_id, open_scope="LAB")]
    task = fx.task(lab_id)
    task_id = int(task["taskId"])
    fx.baseline(task_id)

    for device in devices:
        item_id = int(fx.item_of(task_id, int(device["device_id"]))["itemId"])
        _data(*fx.self_check(task_id, item_id, actual="FOUND"), "自盘")
        _data(*fx.verify_line(task_id, item_id, decision="CONFIRM"), "独立复核")

    version = fx.task_version(task_id)
    barrier = threading.Barrier(4)
    results: list[tuple[str, int, Any]] = []

    def act(key: str) -> None:
        barrier.wait(timeout=20)
        status, body = fx.client.api_as(COMPLETE_ACTOR, "POST", f"{TASKS}/{task_id}/complete", {
            "note": f"{fx.mark} 并发完成",
            "version": version,
            "idempotencyKey": key,
        })
        results.append((key, status, body))

    keys = [fx.key("race") for _ in range(4)]
    threads = [threading.Thread(target=act, args=(key,)) for key in keys]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=40)

    assert len(results) == 4, f"四个线程都要有结果，实际 {len(results)}"
    winners = [r for r in results if r[1] == 200 and isinstance(r[2], dict) and r[2].get("code") == 200]
    assert len(winners) == 1, f"同一 version 只允许一次完成，实际 {len(winners)}：{[(r[1], _brief(r[2])) for r in results]}"
    for key, status, body in results:
        if winners and key == winners[0][0]:
            continue
        code = _refused(status, body, (VERSION_CONFLICT, INVENTORY_STATE), "并发完成失败方", http=(409,))
        assert code in (VERSION_CONFLICT, INVENTORY_STATE)

    # 副作用唯一：每台设备各一条冻结被释放，releasedFreezeCount 不得翻倍
    for device in devices:
        counts = fx.restriction_counts(int(device["device_id"]))
        assert counts.get("INVENTORY") == (0, 1), f"释放记录只能一条：{counts}"
    assert fx.task_row(task_id)["task_status"] == "COMPLETED"

    # 换一把新键对已完成任务再发一次：状态冲突（不是 500，也不重复释放）
    _refused(*fx.complete(task_id), (INVENTORY_STATE, VERSION_CONFLICT),
             "已完成任务换键再完成", http=(409,))
    for device in devices:
        assert fx.restriction_counts(int(device["device_id"])).get("INVENTORY") == (0, 1), \
            "换键再完成不得产生第二条释放记录"

    # 同键重放：同一把键 + 同参数 → 返回原结果，不产生第二份副作用
    winner_key = winners[0][0]
    replay_status, replay_body = fx.client.api_as(COMPLETE_ACTOR, "POST", f"{TASKS}/{task_id}/complete", {
        "note": f"{fx.mark} 并发完成",
        "version": version,
        "idempotencyKey": winner_key,
    })
    assert replay_status == 200 and replay_body.get("code") == 200, \
        f"同键重放必须返回原结果，实际 {replay_status} {_brief(replay_body)}"
    first = winners[0][2]["data"]
    replay = replay_body["data"]
    for field in ("taskStatus", "releasedFreezeCount", "keptLossCount", "openDiscrepancyCount", "version"):
        assert replay.get(field) == first.get(field), f"重放结果必须一致（{field}）：{replay} vs {first}"

    # 时间线只一条「完成」事件
    timeline = fx.detail(task_id).get("timeline") or []
    complete_actions = [str(e.get("action")) for e in timeline
                        if "COMPLET" in str(e.get("action", "")).upper()]
    assert len(complete_actions) == 1, f"完成事件只能一条，实际 {timeline}"
    assert len(fx.events(task_id, complete_actions[0])) == 1, \
        f"asset_inventory_event 里完成事件只能一行：{fx.events(task_id, complete_actions[0])}"


# --------------------------------------------------------------------------- §4/§5 范围与 admin


def test_scope_denied_for_other_college_and_export(fx: InventoryFixture) -> None:
    """§4/§5：跨学院读/导出/附件一律 404；admin 没有任何 A 业务写能力（403）。"""
    lab_id = fx.lab()
    device = fx.device(1, lab_id, open_scope="LAB")
    device_id = int(device["device_id"])
    task = fx.task(lab_id)
    task_id = int(task["taskId"])
    fx.baseline(task_id)
    item_id = int(fx.item_of(task_id, device_id)["itemId"])
    disc_id = fx.discrepancy_from(task_id, item_id, actual="MISSING")

    # ---------------- 跨学院：读 / 导出 / 附件下载 都是 404
    status, body = fx.client.api_as(OTHER_CLERK, "GET", f"{TASKS}/{task_id}")
    _not_visible(status, body, "其它学院资产员读任务详情")

    status, body = fx.client.api_as(OTHER_CLERK, "GET", f"{TASKS}/{task_id}/export")
    _not_visible(status, body, "其它学院资产员导出")

    status, body = fx.client.api_as(OTHER_CLERK, "GET", f"{DISCREPANCIES}/{disc_id}")
    _not_visible(status, body, "其它学院资产员读差异详情")

    # 本学院导出正常（正向对照，避免「一律 404」把功能写坏也看不出来）
    status, text = fx.export(task_id, CREATOR)
    assert status == 200, f"本学院导出应成功，实际 {status} {text[:200]}"
    assert "任务编号" in text and device["asset_code"] in text, f"导出内容缺少基准列：{text[:300]}"

    # 附件：上传 → 本学院可下载，跨学院 404
    upload = fx.upload_evidence(task_id, item_id=item_id)
    assert upload["status"] == 200, f"附件上传应成功：{upload}"
    evidence = fx.evidence_of(task_id, upload["fileName"])
    evidence_id = int(evidence["evidenceId"])
    status, content = fx.download_evidence(evidence_id, CREATOR)
    assert status == 200 and content.startswith(b"\x89PNG"), f"本学院下载附件应成功：{status}"
    status, content = fx.download_evidence(evidence_id, OTHER_CLERK)
    assert status == 404, f"跨学院下载附件应 404，实际 {status} {content[:120]}"

    # ---------------- admin：所有写动作 403（无 A 业务能力），且不改任何状态
    before_task = fx.task_row(task_id)
    before_item = fx.item_row(item_id)
    writes: list[tuple[str, str, dict[str, Any]]] = [
        ("POST", TASKS, {"labId": lab_id, "taskName": f"{fx.mark} admin 建",
                         "checkerUserId": fx.uid(CHECKER), "verifierUserId": fx.uid(VERIFIER),
                         "idempotencyKey": fx.key("admin-create")}),
        ("POST", f"{TASKS}/{task_id}/create-baseline",
         {"version": before_task["version"], "idempotencyKey": fx.key("admin-baseline")}),
        ("POST", f"{TASKS}/{task_id}/items/{item_id}/self-check",
         {"actualStatus": "FOUND", "version": before_item["version"],
          "idempotencyKey": fx.key("admin-self-check")}),
        ("POST", f"{TASKS}/{task_id}/items/{item_id}/verify-line",
         {"decision": "CONFIRM", "version": before_item["version"],
          "idempotencyKey": fx.key("admin-verify")}),
        ("POST", f"{TASKS}/{task_id}/complete",
         {"version": before_task["version"], "idempotencyKey": fx.key("admin-complete")}),
        ("POST", f"{TASKS}/{task_id}/cancel",
         {"reason": "admin 取消应被拒", "version": before_task["version"],
          "idempotencyKey": fx.key("admin-cancel")}),
        ("POST", f"{TASKS}/{task_id}/surplus",
         {"assetCode": f"{fx.mark}_ADMIN", "deviceName": "admin 盘盈应被拒",
          "idempotencyKey": fx.key("admin-surplus")}),
        ("POST", f"{DISCREPANCIES}/{disc_id}/submit",
         {"resolution": "LOSS_DISPOSAL", "basis": "admin 提交应被拒",
          "version": fx.disc_row(disc_id)["version"], "idempotencyKey": fx.key("admin-submit")}),
        ("POST", f"{DISCREPANCIES}/{disc_id}/decide",
         {"decision": "APPROVE", "comment": "admin 审批应被拒",
          "version": fx.disc_row(disc_id)["version"], "idempotencyKey": fx.key("admin-decide")}),
        ("POST", f"{DISCREPANCIES}/{disc_id}/apply-handling",
         {"note": "admin 衔接应被拒", "version": fx.disc_row(disc_id)["version"],
          "idempotencyKey": fx.key("admin-handling")}),
        ("POST", f"{DISCREPANCIES}/{disc_id}/resolve",
         {"note": "admin 办结应被拒", "version": fx.disc_row(disc_id)["version"],
          "idempotencyKey": fx.key("admin-resolve")}),
    ]
    for method, path, payload in writes:
        status, body = fx.client.api_as(ADMIN, method, path, payload)
        assert status == 403, f"admin 写 {path} 必须 403，实际 {status} {_brief(body)}"
        assert _error_code(body) == FORBIDDEN, \
            f"admin 写 {path} 的错误码应为 ASSET_FORBIDDEN，实际 {_error_code(body)} / {_brief(body)}"

    # 管理员的读也被拒（无 A 业务能力）
    status, body = fx.client.api_as(ADMIN, "GET", f"{TASKS}/{task_id}")
    assert status == 403 and _error_code(body) == FORBIDDEN, \
        f"admin 读盘点详情应 403 ASSET_FORBIDDEN，实际 {status} {_brief(body)}"

    # 状态没被 admin 的尝试改动
    assert fx.task_row(task_id)["task_status"] == before_task["task_status"] == "IN_PROGRESS"
    assert fx.item_row(item_id)["actual_status"] == before_item["actual_status"]
    assert fx.item_row(item_id)["verify_status"] == before_item["verify_status"]
    assert fx.disc_row(disc_id)["status"] == "OPEN"
    assert fx.client.db_scalar(
        "SELECT COUNT(*) FROM asset_inventory_task WHERE task_name LIKE %s",
        (f"{fx.mark} admin%",)) == 0, "admin 不得建出任务"
