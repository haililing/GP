"""P11 档案/文件/报表/工作台验收（HTTP + DB）。

要求（implementation-plan P11）：
- 借用者看不到合同/发票；旧路径、预览、ZIP 越权被拒；正向访问也要通过；
- 报表列表/图表/合计/导出同一范围与口径，CSV 公式转义；
- 多角色工作台与深链进入正确流程，admin 无隐式业务待办；
- 拒绝必须带稳定 errorCode 且库无副作用；500 不算拦截。

真实页面（403/409 提示、刷新后按钮一致）由 ``probe_p11_ui.py`` 另行取证。
"""

from __future__ import annotations

import csv
import io
import json
import os
import secrets
from pathlib import Path
from zipfile import ZipFile

import pytest
import requests

from .assertions import assert_denied
from .fixtures import EVIDENCE

pytestmark = pytest.mark.p11

SCHOOL_CLERK = "schclerk"
LAB_MANAGER = "lab_manager01"
LAB_MANAGER2 = "lab_manager06"
STUDENT = "student01"
TEACHER = "teacher01"
COLLEGE_CLERK = "clerk101"
COLLEGE_CLERK2 = "clerk102"
FINANCE = "finance"
AUDITOR = "auditor01"
ADMIN = "admin"

LAB_IN = 17
LAB_OUT = 6
DEPT_IN = 103

PROFILE = Path(os.environ.get("A_REDESIGN_PROFILE", r"D:\RuoYi-Vue\uploads_a"))
BASE_MARK = "AI_AUTO_TEST_AREDESIGN_P11"

DOC_MANUAL = b"%PDF-1.4\nP11 manual fixture\n"
DOC_CONTRACT = b"%PDF-1.4\nP11 contract fixture\n"
DOC_INVOICE = b"%PDF-1.4\nP11 invoice fixture\n"
DOC_FINANCE = b"%PDF-1.4\nP11 finance voucher fixture\n"
DOC_UNKNOWN = b"%PDF-1.4\nP11 unknown type fixture\n"


def _ok(status, body, action):
    assert status == 200, f"{action}: HTTP {status} {body}"
    assert body.get("code") == 200, f"{action}: {body}"
    return body.get("data")


def _find_doc(client, name):
    rows = client.db_read(
        "SELECT document_id, storage_path, document_type FROM asset_device_document WHERE document_name=%s",
        (name,),
    )
    assert rows, f"文档 {name} 未落库"
    return rows[0]


def _flatten(groups):
    out = []
    for group in groups or []:
        for key in ("items", "rows", "entries"):
            for item in group.get(key) or []:
                out.append({"group": group.get("key"), **item})
    return out


class P11Fixture:
    """带标识的设备/成员/档案；清理按标识谓词，先留证据。"""

    def __init__(self, client, run_key: str):
        self.client = client
        self.mark = f"{BASE_MARK}_{run_key}_{secrets.token_hex(3).upper()}"
        self.devices: list[dict] = []
        self.documents: list[int] = []
        self.members: list[int] = []
        self.evidence_path = EVIDENCE / f"p11-docs-{self.mark}.json"

    # ---------------- 设备 ----------------
    def device(self, lab_id: int = LAB_IN, department_id: int = DEPT_IN, name: str | None = None) -> dict:
        seq = len(self.devices) + 1
        code = f"{self.mark}_D{seq:02d}"
        payload = {
            "assetCode": code,
            "deviceName": name or f"{code} P11 档案验收设备",
            "categoryId": 1,
            "labId": lab_id,
            "departmentId": department_id,
            "location": "P11-FIXTURE",
            "purchasePrice": 1000.00,
            "statusReason": "IN_STOCK",
            "sourceNote": f"{code} 历史补录依据",
            "remark": f"{self.mark} P11 夹具，可整批清理",
        }
        status, body = self.client.api_as(SCHOOL_CLERK, "POST", "/asset/device/legacy-intake", payload)
        _ok(status, body, f"建档 {code}")
        row = self.client.db_read(
            "SELECT device_id, lab_id, department_id FROM asset_device WHERE asset_code=%s", (code,)
        )[0]
        dev = {"device_id": int(row["device_id"]), "lab_id": int(row["lab_id"]), "asset_code": code}
        self.devices.append(dev)
        return dev

    # ---------------- 成员 ----------------
    def add_member(self, device: dict, user_alias: str = STUDENT, member_type: str = "STUDENT") -> int:
        user_id = self.client.user_id(self.client.runtime.creds(user_alias)[0])
        status, body = self.client.api_as(
            LAB_MANAGER,
            "POST",
            f"/asset/lab/{device['lab_id']}/members",
            {
                "userId": user_id,
                "memberType": member_type,
                "remark": f"{self.mark} P11 成员夹具",
                "idempotencyKey": f"{self.mark}-member-{user_id}",
            },
        )
        data = _ok(status, body, "添加实验室成员")
        member_id = int(data.get("memberId") or 0)
        if not member_id:
            rows = self.client.db_read(
                "SELECT member_id FROM asset_lab_member WHERE remark LIKE %s ORDER BY member_id DESC LIMIT 1",
                (self.mark + "%",),
            )
            member_id = int(rows[0]["member_id"]) if rows else 0
        if member_id:
            self.members.append(member_id)
        return member_id

    def drop_member(self, member_id: int) -> None:
        self.client.db_exec("DELETE FROM asset_lab_member WHERE member_id=%s", (member_id,))

    # ---------------- 档案 ----------------
    def upload(self, device: dict, alias: str, doc_type: str, name: str, content: bytes) -> dict:
        status, body = self.client.upload_as(
            alias,
            f"/asset/devices/{device['device_id']}/documents/upload",
            files={"file": (f"{name}.pdf", content, "application/pdf")},
            params={"documentType": doc_type, "documentName": name},
        )
        data = _ok(status, body, f"上传 {doc_type}")
        document_id = int(data.get("documentId") or 0)
        if not document_id:
            document_id = int(_find_doc(self.client, name)["document_id"])
        self.documents.append(document_id)
        return {"documentId": document_id, "name": name, "type": doc_type}

    def storage_path(self, document_id: int) -> str:
        rows = self.client.db_read(
            "SELECT storage_path FROM asset_device_document WHERE document_id=%s", (document_id,)
        )
        assert rows and rows[0]["storage_path"], f"文档 {document_id} 没有存储键"
        return str(rows[0]["storage_path"])

    def evidence(self, extra: dict | None = None) -> Path:
        self.evidence_path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "mark": self.mark,
            "devices": self.devices,
            "documents": self.documents,
            "members": self.members,
        }
        if extra:
            payload.update(extra)
        self.evidence_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        return self.evidence_path

    def cleanup(self) -> dict:
        counts = {}
        storage = []
        if self.documents:
            holders = ",".join(["%s"] * len(self.documents))
            storage = [
                r["storage_path"]
                for r in self.client.db_read(
                    f"SELECT storage_path FROM asset_device_document WHERE document_id IN ({holders})",
                    self.documents,
                )
                if r.get("storage_path")
            ]
            counts["documents"] = self.client.db_exec(
                f"DELETE FROM asset_device_document WHERE document_id IN ({holders})", self.documents
            )
        else:
            counts["documents"] = 0
        if self.devices:
            ids = [d["device_id"] for d in self.devices]
            holders = ",".join(["%s"] * len(ids))
            counts["device_documents"] = self.client.db_exec(
                f"DELETE FROM asset_device_document WHERE device_id IN ({holders})", ids
            )
            counts["devices"] = self.client.db_exec(
                "DELETE FROM asset_device WHERE asset_code LIKE %s", (self.mark + "%",)
            )
        else:
            counts["devices"] = 0
        if self.members:
            holders = ",".join(["%s"] * len(self.members))
            counts["members"] = self.client.db_exec(
                f"DELETE FROM asset_lab_member WHERE member_id IN ({holders})", self.members
            )
        else:
            counts["members"] = 0
        for rel in storage:
            for root in (PROFILE / "secure", PROFILE):
                target = (root / rel).resolve()
                try:
                    if target.is_file() and root.resolve() in target.parents:
                        target.unlink()
                except OSError:
                    pass
        counts["remaining_devices"] = int(
            self.client.db_scalar("SELECT COUNT(*) FROM asset_device WHERE asset_code LIKE %s", (self.mark + "%",))
            or 0
        )
        return counts


class ReportFixture:
    """报表金额/计数用的带标识夹具行（只读经 HTTP 报表验证）。"""

    def __init__(self, client, run_key: str):
        self.client = client
        self.mark = f"{BASE_MARK}_RPT_{run_key}_{secrets.token_hex(3).upper()}"
        self.devices: list[dict] = []
        self.purchase_ids: list[int] = []
        self.procurement_ids: list[int] = []
        self.contract_ids: list[int] = []
        self.finance_ids: list[int] = []
        self.order_ids: list[int] = []

    def device(self, lab_id: int = LAB_IN, department_id: int = DEPT_IN, price: float = 1000.00) -> dict:
        seq = len(self.devices) + 1
        code = f"{self.mark}_D{seq:02d}"
        status, body = self.client.api_as(
            SCHOOL_CLERK,
            "POST",
            "/asset/device/legacy-intake",
            {
                "assetCode": code,
                "deviceName": f"{code} 报表验收设备",
                "categoryId": 1,
                "labId": lab_id,
                "departmentId": department_id,
                "location": "P11-RPT",
                "purchasePrice": price,
                "statusReason": "IN_STOCK",
                "sourceNote": f"{code} 报表夹具",
                "remark": f"{self.mark} P11 报表夹具",
            },
        )
        _ok(status, body, "报表夹具建档")
        row = self.client.db_read("SELECT device_id FROM asset_device WHERE asset_code=%s", (code,))[0]
        dev = {"device_id": int(row["device_id"]), "asset_code": code}
        self.devices.append(dev)
        return dev

    def approved_purchase(self, lab_id: int, amount: float) -> None:
        code = f"{self.mark}_P{len(self.purchase_ids)+1:02d}"
        self.client.db_exec(
            "INSERT INTO asset_purchase (purchase_code,title,applicant_user_id,applicant_confirmed,college_id,"
            "lab_id,purpose,fund_project_id,total_amount,status,current_version,argument_required,school_required,"
            "version,del_flag,create_by,create_time) VALUES (%s,%s,%s,'1',%s,%s,%s,1,%s,'APPROVED',1,'0','0',0,'0',%s,NOW())",
            (code, f"{code} 报表批准额度", 7, 1, lab_id, f"{code} 用途", amount, self.mark),
        )
        purchase_id = int(
            self.client.db_scalar("SELECT purchase_id FROM asset_purchase WHERE purchase_code=%s", (code,))
        )
        self.purchase_ids.append(purchase_id)
        self.client.db_exec(
            "INSERT INTO asset_purchase_version (purchase_id,version_no,college_id,lab_id,fund_project_id,purpose,"
            "total_amount,line_count,need_argument,status,create_by,create_time) "
            "VALUES (%s,1,1,%s,1,%s,%s,1,'0','APPROVED',%s,NOW())",
            (purchase_id, lab_id, f"{code} 用途", amount, self.mark),
        )

    def active_contract(self, purchase_id: int, lab_id: int, amount: float, released: float = 0.0) -> None:
        version_id = int(
            self.client.db_scalar(
                "SELECT version_id FROM asset_purchase_version WHERE purchase_id=%s ORDER BY version_id DESC LIMIT 1",
                (purchase_id,),
            )
        )
        pcode = f"{self.mark}_PR{len(self.procurement_ids)+1:02d}"
        self.client.db_exec(
            "INSERT INTO asset_procurement (procurement_code,purchase_id,purchase_version_id,purchase_version_no,"
            "college_id,lab_id,fund_project_id,title,total_amount,status,version,del_flag,create_by,create_time) "
            "VALUES (%s,%s,%s,1,1,%s,1,%s,%s,'COMPLETED',0,'0',%s,NOW())",
            (pcode, purchase_id, version_id, lab_id, f"{pcode} 采购", amount, self.mark),
        )
        procurement_id = int(
            self.client.db_scalar("SELECT procurement_id FROM asset_procurement WHERE procurement_code=%s", (pcode,))
        )
        self.procurement_ids.append(procurement_id)
        ccode = f"{self.mark}_C{len(self.contract_ids)+1:02d}"
        self.client.db_exec(
            "INSERT INTO asset_contract (procurement_id,contract_no,version_no,supplier_id,amount_total,"
            "released_amount,status,active_marker,version,create_by,create_time) "
            "VALUES (%s,%s,1,1,%s,%s,'ACTIVE',0,0,%s,NOW())",
            (procurement_id, ccode, amount, released, self.mark),
        )
        self.contract_ids.append(
            int(self.client.db_scalar("SELECT contract_id FROM asset_contract WHERE contract_no=%s", (ccode,)))
        )

    def writeoff(self, device_id: int, amount: float) -> None:
        code = f"{self.mark}_W{len(self.finance_ids)+1:02d}"
        self.client.db_exec(
            "INSERT INTO asset_finance_record (record_code,record_kind,device_id,amount,occurred_at,status,"
            "prepared_by,prepared_at,confirmed_by,confirmed_at,version,create_by,create_time) "
            "VALUES (%s,'WRITEOFF',%s,%s,NOW(),'CONFIRMED',7,NOW(),17,NOW(),0,%s,NOW())",
            (code, device_id, amount, self.mark),
        )
        self.finance_ids.append(
            int(self.client.db_scalar("SELECT record_id FROM asset_finance_record WHERE record_code=%s", (code,)))
        )

    def maintenance(self, device_id: int, cost: float, status: str = "COMPLETED") -> None:
        code = f"{self.mark}_M{len(self.order_ids)+1:02d}"
        self.client.db_exec(
            "INSERT INTO asset_maintenance_order (order_code,device_id,reporter_user_id,fault_level,"
            "fault_description,maintenance_status,reported_time,completed_time,maintenance_cost,budget_status,"
            "budget_version_no,acceptance_round,rework_count,version,del_flag,create_by,create_time) "
            "VALUES (%s,%s,7,'NORMAL',%s,%s,NOW(),NOW(),%s,'APPROVED',1,1,0,0,'0',%s,NOW())",
            (code, device_id, f"{self.mark} 报表维修", status, cost, self.mark),
        )
        self.order_ids.append(
            int(self.client.db_scalar("SELECT order_id FROM asset_maintenance_order WHERE order_code=%s", (code,)))
        )

    def cleanup(self) -> dict:
        counts = {}
        if self.order_ids:
            holders = ",".join(["%s"] * len(self.order_ids))
            counts["orders"] = self.client.db_exec(
                f"DELETE FROM asset_maintenance_order WHERE order_id IN ({holders})", self.order_ids
            )
        if self.finance_ids:
            holders = ",".join(["%s"] * len(self.finance_ids))
            counts["finance"] = self.client.db_exec(
                f"DELETE FROM asset_finance_record WHERE record_id IN ({holders})", self.finance_ids
            )
        if self.contract_ids:
            holders = ",".join(["%s"] * len(self.contract_ids))
            counts["contracts"] = self.client.db_exec(
                f"DELETE FROM asset_contract WHERE contract_id IN ({holders})", self.contract_ids
            )
        if self.procurement_ids:
            holders = ",".join(["%s"] * len(self.procurement_ids))
            counts["procurement"] = self.client.db_exec(
                f"DELETE FROM asset_procurement WHERE procurement_id IN ({holders})", self.procurement_ids
            )
        if self.purchase_ids:
            holders = ",".join(["%s"] * len(self.purchase_ids))
            counts["versions"] = self.client.db_exec(
                f"DELETE FROM asset_purchase_version WHERE purchase_id IN ({holders})", self.purchase_ids
            )
            counts["purchases"] = self.client.db_exec(
                f"DELETE FROM asset_purchase WHERE purchase_id IN ({holders})", self.purchase_ids
            )
        if self.devices:
            holders = ",".join(["%s"] * len(self.devices))
            counts["devices"] = self.client.db_exec(
                "DELETE FROM asset_device WHERE asset_code LIKE %s", (self.mark + "%",)
            )
        return counts


@pytest.fixture()
def docs(client, run_key):
    fx = P11Fixture(client, run_key)
    yield fx
    evidence = fx.cleanup()
    fx.evidence({"cleanup": evidence})


@pytest.fixture()
def reports(client, run_key):
    fx = ReportFixture(client, run_key)
    yield fx
    fx.cleanup()


def _summary(client, alias):
    status, body = client.api_as(alias, "GET", "/asset/reports/summary")
    return _ok(status, body, f"{alias} 报表汇总")


def _amount(data, key):
    value = (data.get("amounts") or {}).get(key)
    assert value is not None, f"报表缺少 amounts.{key}: {list(data)}"
    if isinstance(value, dict):
        value = value.get("value")
    return float(value)


# --------------------------------------------------------------------------- #
# A30 / A05：借用者看不到合同发票；旧路径、预览、ZIP 越权被拒；正向访问通过
# --------------------------------------------------------------------------- #
def test_anonymous_legacy_asset_paths_closed(client, docs):
    device = docs.device()
    manual = docs.upload(device, LAB_MANAGER, "MANUAL", f"{docs.mark} 说明书", DOC_MANUAL)
    rel = docs.storage_path(manual["documentId"])
    assert rel.startswith("asset/"), rel

    # 旧路径旁路：即使物理文件存在也必须关闭
    legacy = PROFILE / "asset" / str(device["device_id"]) / "p11-legacy-probe.txt"
    legacy.parent.mkdir(parents=True, exist_ok=True)
    legacy.write_text("legacy probe", encoding="utf-8")
    try:
        for path in (
            f"/profile/asset/{device['device_id']}/p11-legacy-probe.txt",
            f"/profile/{rel}",
            "/profile/secure/asset/1/p11-secure-probe.txt",
            "/profile/inventory/p11-inventory-probe.txt",
            "/profile/safety/p11-safety-probe.txt",
        ):
            resp = requests.get(client.runtime.base_url + path, timeout=10)
            assert resp.status_code in (403, 404), f"{path} 匿名仍可访问: {resp.status_code}"
    finally:
        legacy.unlink(missing_ok=True)

    # 确有公开需求的其它资源保持公开（头像/通用上传目录）
    public = PROFILE / "upload" / "p11-public-probe.txt"
    public.parent.mkdir(parents=True, exist_ok=True)
    public.write_text("public probe", encoding="utf-8")
    try:
        resp = requests.get(client.runtime.base_url + "/profile/upload/p11-public-probe.txt", timeout=10)
        assert resp.status_code == 200, f"误伤公开资源: {resp.status_code}"
    finally:
        public.unlink(missing_ok=True)

    # 通用下载旁路
    resp = requests.get(
        client.runtime.base_url + "/common/download/resource",
        params={"resource": f"/profile/{rel}"},
        timeout=10,
    )
    if resp.status_code == 200:
        assert (resp.json() or {}).get("code") in (401, 403), f"匿名通用下载仍可访问: {resp.text[:200]}"
    else:
        assert resp.status_code in (401, 403), f"匿名通用下载仍可访问: {resp.status_code}"
    status, body = client.api_as(STUDENT, "GET", "/common/download/resource", params={"resource": f"/profile/asset/{device['device_id']}/p11-legacy-probe.txt"})
    if status == 200:
        assert (body or {}).get("code") in (403, 404), f"登录后通用下载未封堵: {body}"
    else:
        assert status in (403, 404), f"登录后通用下载未封堵: {status} {body}"


def test_manual_visible_but_contract_invoice_hidden_for_borrower(client, docs):
    device = docs.device()
    docs.add_member(device, STUDENT, "STUDENT")
    manual = docs.upload(device, LAB_MANAGER, "MANUAL", f"{docs.mark} 说明书", DOC_MANUAL)
    contract = docs.upload(device, COLLEGE_CLERK, "CONTRACT", f"{docs.mark} 采购合同", DOC_CONTRACT)
    invoice = docs.upload(device, COLLEGE_CLERK, "INVOICE", f"{docs.mark} 发票", DOC_INVOICE)
    finance = docs.upload(device, COLLEGE_CLERK, "FINANCE", f"{docs.mark} 财务凭证", DOC_FINANCE)
    unknown = docs.upload(device, COLLEGE_CLERK, "ZZZ_UNKNOWN", f"{docs.mark} 未知类型", DOC_UNKNOWN)

    status, body = client.api_as(STUDENT, "GET", f"/asset/devices/{device['device_id']}/documents")
    rows = _ok(status, body, "借用者读档案列表")
    ids = {int(row["documentId"]) for row in rows}
    assert manual["documentId"] in ids, "借用者应能看到技术说明书"
    assert not ({contract["documentId"], invoice["documentId"], finance["documentId"], unknown["documentId"]} & ids), (
        "借用者看到了敏感档案"
    )
    assert "storagePath" not in json.dumps(body, ensure_ascii=False)

    for doc in (contract, invoice, finance, unknown):
        for suffix in ("", "/preview", "/thumbnail"):
            status, body = client.api_as(
                STUDENT, "GET", f"/asset/devices/{device['device_id']}/documents/{doc['documentId']}{suffix}"
            )
            assert status in (403, 404), f"借用者访问 {doc['type']}{suffix} 未被拒: {status} {body}"
            assert body.get("code") != 500
        status, body = client.api_as(
            STUDENT, "GET", f"/asset/devices/{device['device_id']}/documents/{doc['documentId']}/download"
        )
        assert status in (403, 404), f"借用者下载 {doc['type']} 未被拒: {status}"

    # 批量混入越权项：整批拒绝，且不返回 zip 字节
    status, body = client.api_as(
        STUDENT,
        "POST",
        f"/asset/devices/{device['device_id']}/documents/zip",
        {"documentIds": [manual["documentId"], contract["documentId"]]},
    )
    assert status in (403, 404), f"ZIP 混入越权项未被拒: {status} {body}"
    assert "PK" not in json.dumps(body)[:200]

    # 正向：整批合法 → 真 zip
    resp = requests.post(
        client.runtime.base_url + f"/asset/devices/{device['device_id']}/documents/zip",
        headers={"Authorization": f"Bearer {client.login_as(STUDENT)}"},
        json={"documentIds": [manual["documentId"]]},
        timeout=30,
    )
    assert resp.status_code == 200, f"合法 ZIP 失败: {resp.status_code} {resp.text[:200]}"
    with ZipFile(io.BytesIO(resp.content)) as zf:
        names = zf.namelist()
    assert names, "ZIP 为空"

    # 正向：技术资料可下载；敏感资料必须由有能力的岗位读取
    status, content, ctype = client.download_as(
        STUDENT, f"/asset/devices/{device['device_id']}/documents/{manual['documentId']}/download"
    )
    assert status == 200 and content == DOC_MANUAL, (status, len(content), ctype)
    status, body = client.api_as(
        COLLEGE_CLERK, "GET", f"/asset/devices/{device['device_id']}/documents/{contract['documentId']}"
    )
    meta = _ok(status, body, "学院资产员读合同元数据")
    assert "storagePath" not in json.dumps(body, ensure_ascii=False)
    assert meta.get("hasFile") is True
    status, content, _ = client.download_as(
        COLLEGE_CLERK, f"/asset/devices/{device['device_id']}/documents/{contract['documentId']}/download"
    )
    assert status == 200 and content == DOC_CONTRACT

    # 实验室负责人有范围但没有敏感档案能力：仍然只能看技术资料
    status, body = client.api_as(LAB_MANAGER, "GET", f"/asset/devices/{device['device_id']}/documents")
    rows = _ok(status, body, "实验室负责人读档案列表")
    assert manual["documentId"] in {int(r["documentId"]) for r in rows}
    assert contract["documentId"] not in {int(r["documentId"]) for r in rows}


def test_original_upload_path_preview_zip_all_enforce_access(client, docs):
    device = docs.device()
    member_id = docs.add_member(device, STUDENT, "STUDENT")
    manual = docs.upload(device, LAB_MANAGER, "MANUAL", f"{docs.mark} 预览说明书", DOC_MANUAL)
    contract = docs.upload(device, COLLEGE_CLERK, "CONTRACT", f"{docs.mark} 预览合同", DOC_CONTRACT)
    rel = docs.storage_path(contract["documentId"])

    # 预览正向：inline + 真内容
    resp = requests.get(
        client.runtime.base_url + f"/asset/devices/{device['device_id']}/documents/{manual['documentId']}/preview",
        headers={"Authorization": f"Bearer {client.login_as(STUDENT)}"},
        timeout=20,
    )
    assert resp.status_code == 200 and resp.content == DOC_MANUAL, (resp.status_code, len(resp.content))
    assert "inline" in resp.headers.get("Content-Disposition", "")

    # 跨学院：clerk102 猜 ID 也拿不到
    for suffix in ("", "/preview", "/download", "/thumbnail"):
        status, body = client.api_as(
            COLLEGE_CLERK2, "GET", f"/asset/devices/{device['device_id']}/documents/{contract['documentId']}{suffix}"
        )
        assert_denied(status, body, error_codes=("ASSET_FORBIDDEN", "ASSET_NOT_FOUND"))

    # 设备 ID 与档案不匹配 → 404
    other = docs.device()
    status, body = client.api_as(
        COLLEGE_CLERK, "GET", f"/asset/devices/{other['device_id']}/documents/{contract['documentId']}/download"
    )
    assert status in (403, 404)

    # 撤权后的新请求必须被拒绝（同一 token，不重新登录）
    token = client.login_as(STUDENT)
    docs.drop_member(member_id)
    resp = requests.get(
        client.runtime.base_url + f"/asset/devices/{device['device_id']}/documents",
        headers={"Authorization": f"Bearer {token}"},
        timeout=20,
    )
    assert resp.status_code in (403, 404), f"撤权后旧 token 仍可读: {resp.status_code}"

    # 旧物理地址（关闭前是 200）
    status, _ = client.raw_get_with_token(token, f"/profile/{rel}")
    assert status in (403, 404), f"旧路径仍可读: {status}"


# --------------------------------------------------------------------------- #
# A32：报表范围/合计/导出/公式转义
# --------------------------------------------------------------------------- #
def test_report_export_scope_and_totals(client, reports):
    baseline_in = _summary(client, LAB_MANAGER)
    baseline_out = _summary(client, LAB_MANAGER2)

    device = reports.device(LAB_IN, DEPT_IN)
    reports.approved_purchase(LAB_IN, 1111.00)
    reports.active_contract(reports.purchase_ids[-1], LAB_IN, 500.00, 56.00)
    reports.writeoff(device["device_id"], 333.00)
    reports.maintenance(device["device_id"], 100.00)
    reports.maintenance(device["device_id"], 200.00)

    # 院外夹具：lab 6（college 2）的批准额度/合同，不应进入 lab_manager01 范围
    reports.approved_purchase(LAB_OUT, 2222.00)
    reports.active_contract(reports.purchase_ids[-1], LAB_OUT, 800.00)

    after_in = _summary(client, LAB_MANAGER)
    after_out = _summary(client, LAB_MANAGER2)

    assert _amount(after_in, "approvedQuota") - _amount(baseline_in, "approvedQuota") == pytest.approx(1111.00)
    assert _amount(after_in, "committedAmount") - _amount(baseline_in, "committedAmount") == pytest.approx(444.00)
    assert _amount(after_in, "writeoffAmount") - _amount(baseline_in, "writeoffAmount") == pytest.approx(333.00)
    assert _amount(after_in, "assetValue") - _amount(baseline_in, "assetValue") == pytest.approx(1000.00)
    # 两台已完成维修 100 + 200，不能因 join 翻倍
    assert float(after_in["maintenance"]["cost"]) - float(baseline_in["maintenance"]["cost"]) == pytest.approx(300.00)

    assert _amount(after_out, "approvedQuota") - _amount(baseline_out, "approvedQuota") == pytest.approx(2222.00)
    assert _amount(after_out, "committedAmount") - _amount(baseline_out, "committedAmount") == pytest.approx(800.00)
    assert _amount(after_out, "writeoffAmount") == pytest.approx(_amount(baseline_out, "writeoffAmount"))
    assert _amount(after_out, "assetValue") == pytest.approx(_amount(baseline_out, "assetValue"))

    note = json.dumps(after_in.get("amounts"), ensure_ascii=False)
    assert "非银行" in note or "not bank" in note.lower(), f"金额口径说明缺失: {note}"

    # 导出：CSV 同范围、同样的设备行计数不重复
    resp = requests.get(
        client.runtime.base_url + "/asset/reports/export.csv",
        headers={"Authorization": f"Bearer {client.login_as(COLLEGE_CLERK)}"},
        timeout=30,
    )
    assert resp.status_code == 200, resp.status_code
    text = resp.content.decode("utf-8-sig")
    # 断言「同一口径、同一数值」而不是写死本用例新增的 1111.00：
    # ① 演示数据重建后基线不再为 0；② 导出是学院资产员口径，和实验室负责人 summary 本来就不是同一个范围
    # （此前两者恰好都等于 1111.00，属于巧合，不是契约）。
    clerk_summary = _summary(client, COLLEGE_CLERK)
    approved_total = _amount(clerk_summary, "approvedQuota")
    assert f"{approved_total:.2f}" in text, (
        f"汇总 CSV 的批准额度与学院口径 summary 不一致：summary={approved_total:.2f}")
    assert "非银行" in text, "汇总 CSV 缺少金额口径说明"
    resp = requests.get(
        client.runtime.base_url + "/asset/reports/devices/export.csv",
        headers={"Authorization": f"Bearer {client.login_as(COLLEGE_CLERK)}"},
        timeout=30,
    )
    assert resp.status_code == 200
    rows = list(csv.reader(io.StringIO(resp.content.decode("utf-8-sig"))))
    header = rows[0]
    hit = [row for row in rows[1:] if row and row[0] == device["asset_code"]]
    assert hit, "设备明细缺少夹具设备"
    record = dict(zip(header, hit[0]))
    assert int(record.get("借用次数") or record.get("borrowCount") or 0) == 0
    assert int(record.get("维修次数") or record.get("maintenanceCount") or 0) == 2, record

    # 导出单独授权：审计只读、admin 无业务权、财务可导出
    status, body = client.api_as(AUDITOR, "GET", "/asset/reports/export.csv")
    assert status in (403, 404), f"审计导出未被拒: {status}"
    status, body = client.api_as(ADMIN, "GET", "/asset/reports/export.csv")
    assert status in (403, 404), f"admin 导出未被拒: {status}"
    status, body = client.api_as(FINANCE, "GET", "/asset/reports/export.csv")
    assert status == 200, f"财务导出失败: {status} {body}"


def test_csv_formula_inputs_escaped(client, reports):
    # 设备名称是用户可控文本；用三个公式前缀验证转义
    for seq, name in enumerate(("=1+1", "-2+3", "@SUM(A1)"), start=1):
        code = f"{reports.mark}_X{seq:02d}"
        status, body = client.api_as(
            SCHOOL_CLERK,
            "POST",
            "/asset/device/legacy-intake",
            {
                "assetCode": code,
                "deviceName": name,
                "categoryId": 1,
                "labId": LAB_IN,
                "departmentId": DEPT_IN,
                "location": "P11-CSV",
                "purchasePrice": 1.00,
                "statusReason": "IN_STOCK",
                "sourceNote": f"{code} 公式转义夹具",
                "remark": f"{reports.mark} P11 CSV 夹具",
            },
        )
        _ok(status, body, "公式转义夹具建档")
        reports.devices.append(
            {"device_id": int(client.db_scalar("SELECT device_id FROM asset_device WHERE asset_code=%s", (code,))),
             "asset_code": code}
        )

    resp = requests.get(
        client.runtime.base_url + "/asset/reports/devices/export.csv",
        headers={"Authorization": f"Bearer {client.login_as(COLLEGE_CLERK)}"},
        timeout=30,
    )
    assert resp.status_code == 200
    rows = list(csv.reader(io.StringIO(resp.content.decode("utf-8-sig"))))
    header = rows[0]
    idx = header.index("设备名称") if "设备名称" in header else 1
    seen = {row[idx] for row in rows[1:] if len(row) > idx}
    for raw in ("=1+1", "-2+3", "@SUM(A1)"):
        assert raw not in seen, f"CSV 公式未转义: {raw} 仍以原样出现在单元格开头"
        assert any(cell == "'" + raw for cell in seen), f"缺少转义后的单元格: {raw}"


def test_role_workbench_and_deep_links_have_no_duplicate_workflows(client):
    # admin：没有业务能力 → 待办/异常为空，而不是全校视图
    status, body = client.api_as(ADMIN, "GET", "/asset/workbench")
    admin = _ok(status, body, "admin 工作台")
    assert _flatten(admin.get("todos")) == [], admin
    assert _flatten(admin.get("anomalies")) == [], admin
    assert admin.get("roleView") in ("none", "admin", None), admin

    teacher = _ok(*client.api_as(TEACHER, "GET", "/asset/workbench"), "教师工作台")
    student = _ok(*client.api_as(STUDENT, "GET", "/asset/workbench"), "学生工作台")
    manager = _ok(*client.api_as(LAB_MANAGER, "GET", "/asset/workbench"), "实验室负责人工作台")

    # 深链必须是真实业务入口：path 以 /asset 或 /maintenance 开头，query 能直接调列表接口
    list_api = {
        "/asset/loan": "/asset/loan",
        "/asset/approval": "/asset/approval/tasks",
        "/asset/safety": "/asset/safety/issues",
        "/maintenance/order": "/asset/maintenance",
        "/asset/inventory": "/asset/inventory/tasks",
        "/asset/reports": "/asset/reports/summary",
    }
    for view, name in ((teacher, "教师"), (student, "学生"), (manager, "负责人")):
        for group in (view.get("todos") or []) + (view.get("anomalies") or []):
            action = group.get("nextAction") or {}
            path = action.get("path")
            if path:
                assert path.startswith(("/asset", "/maintenance")), f"{name} 深链异常: {path}"
                if path in list_api:
                    status, body = client.api_as(TEACHER, "GET", list_api[path], params=action.get("query") or {})
                    assert status == 200, f"{name} 深链进入 {path} 失败: {status} {body}"
            for item in group.get("items") or []:
                item_path = item.get("path")
                if item_path:
                    assert item_path.startswith(("/asset", "/maintenance")), item_path

    # 菜单收口：同一组件路径不允许有两个可见入口（筛选页通过 query 复用同一个列表）
    dup = client.db_read(
        "SELECT component, COUNT(*) c FROM sys_menu WHERE visible='0' AND component LIKE 'asset/%' "
        "AND component IS NOT NULL AND component <> '' GROUP BY component HAVING COUNT(*) > 1"
    )
    assert not dup, f"仍有重复可见菜单: {dup}"

    # 旧菜单隐藏但仍可深链：至少一个被收口的预约菜单不可见
    hidden = client.db_read("SELECT menu_id, visible FROM sys_menu WHERE menu_id IN (2500,2540,2550,2560)")
    assert hidden and all(r["visible"] == "1" for r in hidden), hidden
