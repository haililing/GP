"""P1 权限检查：真实角色 + 授权范围 + 职责分离 + 旧旁路封堵。

对应 business-spec 验收 ID：A04（无合格审批人/撤权）、A05（跨学院全通道）、
A33（旧 API 不能绕过）、A34（纯 admin 无隐式通权）、A35（失败后库不变）。
"""

from __future__ import annotations

import pytest

from scripts.verify.sut_a_redesign.assertions import assert_denied

pytestmark = pytest.mark.p1

COLLEGE_101 = 1
COLLEGE_102 = 2


def _device_in_college(client, college_id: int) -> dict:
    rows = client.db_read(
        """SELECT d.device_id, d.lab_id, d.asset_code, l.college_id
             FROM asset_device d JOIN asset_lab l ON l.lab_id = d.lab_id
            WHERE l.college_id = %s AND d.del_flag = '0' AND d.device_status <> 'SCRAPPED'
            ORDER BY d.device_id LIMIT 1""",
        (college_id,),
    )
    assert rows, f"学院 {college_id} 没有设备，无法验证越权"
    return rows[0]


# ---------------------------------------------------------------- A34 纯 admin
def test_pure_admin_cannot_approve_or_self_grant(client):
    grant_id = client.db_scalar("SELECT MIN(grant_id) FROM asset_business_grant")
    assert grant_id is not None

    # 1) admin 给自己申请业务授权：能力缺失，必须 403，且不产生新 grant
    before = client.db_scalar("SELECT COUNT(*) FROM asset_business_grant")
    status, body = client.api_as("admin", "POST", "/asset/business-grant/apply", {
        "userId": client.user_id("admin"),
        "reason": "admin 自授",
        "validFrom": "2026-01-01",
        "validTo": "2027-12-31",
        "roles": [{"roleKey": "asset_school_approver", "scopeType": "SCHOOL", "scopeId": 0}],
    })
    assert_denied(status, body, http_status=(403,), error_codes={"ASSET_FORBIDDEN"})
    assert client.db_scalar("SELECT COUNT(*) FROM asset_business_grant") == before

    # 2) admin 批准既有授权：没有 GRANT_APPROVE 能力
    status, body = client.api_as("admin", "POST", f"/asset/business-grant/{grant_id}/approve", {
        "decision": "APPROVE", "comment": "admin 兜底", "version": 0, "idempotencyKey": "admin-1",
    })
    assert_denied(status, body, http_status=(403,), error_codes={"ASSET_FORBIDDEN"})


# ------------------------------------------------- A05 学院范围与校级范围不混
def test_college_role_and_school_read_scope_do_not_mix(client):
    status, body = client.api_as("clerk101", "GET", "/asset/device/list", params={"pageSize": 500})
    assert status == 200 and body.get("code") == 200, body
    own_total = body["total"]
    assert own_total > 0, "学院资产员应当能看到本学院设备"

    labs = {row["lab_id"]: row["college_id"] for row in
            client.db_read("SELECT lab_id, college_id FROM asset_lab")}
    scope_rows = client.db_read(
        """SELECT d.device_id, d.lab_id FROM asset_device d
            WHERE d.del_flag='0' AND d.lab_id IN (
                SELECT lab_id FROM asset_lab WHERE college_id=%s)""", (COLLEGE_101,))
    expected = len(scope_rows)
    assert own_total == expected, f"学院范围应等于本学院设备数 {expected}，实际 {own_total}"
    for row in body["rows"]:
        assert labs[row["labId"]] == COLLEGE_101, f"出现跨学院设备 lab={row['labId']}"

    # 校级岗位能看全校，且明显多于单个学院 —— 说明「学院 ≠ 全校」
    # 校级审批负责人持有 SCHOOL 范围 + DEVICE_READ，用来对照「校级 ≠ 单学院」
    status, school_body = client.api_as("schappr", "GET", "/asset/device/list",
                                        params={"pageSize": 500})
    assert status == 200 and school_body.get("code") == 200, school_body
    assert school_body["total"] > own_total


# ------------------------------------------ A05 详情/导出/候选全通道都要收敛
def test_cross_college_all_read_channels_denied(client):
    target = _device_in_college(client, COLLEGE_102)

    # 详情：越范围用 404，不泄露存在性
    status, body = client.api_as("clerk101", "GET", f"/asset/device/{target['device_id']}")
    assert_denied(status, body, http_status=(404,), error_codes={"ASSET_NOT_FOUND"})

    # 导出：CSV 里不能出现别的学院资产编号
    status, text = client.raw_get_text("clerk101", "/asset/device/export")
    assert status == 200
    assert target["asset_code"] not in text, "导出泄露了跨学院设备"

    # 同学院设备必须可读（否则是「一刀切拒绝」而不是范围正确）
    own = _device_in_college(client, COLLEGE_101)
    status, body = client.api_as("clerk101", "GET", f"/asset/device/{own['device_id']}")
    assert status == 200 and body.get("code") == 200, body


def test_empty_scope_denies_not_whole_school(client):
    status, body = client.api_as("noscope", "GET", "/asset/device/list", params={"pageSize": 50})
    assert status == 200 and body.get("code") == 200, body
    assert body["total"] == 0, "没有任何授权范围时必须查不到数据，不能当全校"
    assert body["rows"] == []


# ------------------------------------------------ A04 撤权后旧 token 立即失效
def test_revocation_invalidates_existing_token(client):
    uid = client.user_id("ai_are_revokee")
    approved = client.db_scalar(
        "SELECT COUNT(*) FROM asset_business_grant WHERE user_id=%s AND status='APPROVED'", (uid,))
    if not approved:
        status, body = client.api_as("schclerk", "POST", "/asset/business-grant/apply", {
            "userId": uid, "reason": "A04 撤权验证", "validFrom": "2026-01-01",
            "validTo": "2027-12-31",
            "roles": [{"roleKey": "asset_college_clerk", "scopeType": "COLLEGE", "scopeId": COLLEGE_101}],
        })
        assert status == 200 and body.get("code") == 200, body
        gid = body["data"]["grantId"]
        status, body = client.api_as("schappr", "POST", f"/asset/business-grant/{gid}/approve", {
            "decision": "APPROVE", "comment": "A04", "version": 0, "idempotencyKey": f"a04-{gid}"})
        assert status == 200 and body.get("code") == 200, body

    token = client.login_as("revokee")  # 旧 token：撤权后继续用它
    device = _device_in_college(client, COLLEGE_101)

    status, body = client.raw_get_with_token(token, f"/asset/device/{device['device_id']}")
    assert status == 200 and body.get("code") == 200, "撤权前该 token 应当可读本学院设备"
    status, body = client.raw_get_with_token(token, "/asset/device/list?pageSize=5")
    assert status == 200 and body.get("code") == 200 and body.get("total", 0) > 0

    gid = client.db_scalar(
        "SELECT grant_id FROM asset_business_grant WHERE user_id=%s AND status='APPROVED'", (uid,))
    ver = client.db_scalar("SELECT version FROM asset_business_grant WHERE grant_id=%s", (gid,))
    status, body = client.api_as("schappr", "POST", f"/asset/business-grant/{gid}/revoke", {
        "decision": "REVOKE", "comment": "A04 撤权", "version": ver,
        "idempotencyKey": f"a04-rev-{gid}"})
    assert status == 200 and body.get("code") == 200, body

    # 旧 token 继续用：范围立即消失 —— 对象访问变 404，列表变空（空范围=拒绝，不是全校）
    status, body = client.raw_get_with_token(token, f"/asset/device/{device['device_id']}")
    assert_denied(status, body, http_status=(404,), error_codes={"ASSET_NOT_FOUND"})
    status, body = client.raw_get_with_token(token, "/asset/device/list?pageSize=5")
    assert status == 200 and body.get("code") == 200, body
    assert body.get("total") == 0, "撤权后仍能看到数据，说明权限沿用了 token 快照"


# --------------------------------------------- A33 旧高风险写口已被服务层封堵
def test_legacy_write_endpoints_are_blocked_without_side_effects(client):
    device = _device_in_college(client, COLLEGE_101)
    before = client.db_read("SELECT device_status, lab_id FROM asset_device WHERE device_id=%s",
                            (device["device_id"],))

    status, body = client.api_as("asset_mgr", "PUT",
                                 f"/asset/device/deactivate/{device['device_id']}")
    assert status == 409, f"旧报废入口必须拒绝，实际 {status}: {body}"
    assert body["data"]["errorCode"] == "ASSET_WORKFLOW_UPGRADE_REQUIRED"
    after = client.db_read("SELECT device_status, lab_id FROM asset_device WHERE device_id=%s",
                           (device["device_id"],))
    assert before == after

    loan_id = client.db_scalar("SELECT MIN(loan_id) FROM asset_loan")
    status, body = client.api_as("asset_mgr", "POST", f"/asset/loan/{loan_id}/borrow")
    assert status == 409 and body["data"]["errorCode"] == "ASSET_WORKFLOW_UPGRADE_REQUIRED"


def test_device_edit_cannot_change_responsibility(client):
    device = _device_in_college(client, COLLEGE_101)
    other_lab = client.db_scalar(
        "SELECT lab_id FROM asset_lab WHERE college_id=%s LIMIT 1", (COLLEGE_102,))
    # 走真实「先读详情再保存」的表单流程：请求体里故意带上想篡改的归属字段
    status, detail = client.api_as("asset_mgr", "GET", f"/asset/device/{device['device_id']}")
    assert status == 200 and detail.get("code") == 200, detail
    original = client.db_read(
        "SELECT lab_id, department_id, keeper_user_id FROM asset_device WHERE device_id=%s",
        (device["device_id"],))[0]
    # 换一个与原保管人不同的真实用户，避免「恰好相同」造成假通过
    other_keeper = client.db_scalar(
        "SELECT user_id FROM sys_user WHERE user_id <> %s AND status='0' ORDER BY user_id LIMIT 1",
        (original["keeper_user_id"] or 0,))
    payload = dict(detail["data"])
    payload.update({"labId": other_lab, "departmentId": 105, "keeperUserId": other_keeper,
                    "location": "X-101"})
    status, body = client.api_as("asset_mgr", "PUT", "/asset/device", payload)
    assert status == 200 and body.get("code") == 200, body
    row = client.db_read(
        "SELECT lab_id, department_id, keeper_user_id FROM asset_device WHERE device_id=%s",
        (device["device_id"],))[0]
    assert row["lab_id"] == original["lab_id"], "台账编辑不能改实验室（必须走调拨）"
    assert row["department_id"] == original["department_id"], "台账编辑不能改使用部门"
    assert row["keeper_user_id"] == original["keeper_user_id"], "台账编辑不能改保管人"


def test_admin_has_no_business_read(client):
    status, body = client.api_as("admin", "GET", "/asset/device/list")
    assert_denied(status, body, http_status=(403,), error_codes={"ASSET_FORBIDDEN"})
