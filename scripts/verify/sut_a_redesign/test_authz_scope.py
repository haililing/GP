"""P1 收口回归：角色∩范围、维修指派、候选范围、写口收窄。

全部可写用例只使用 AI_AUTO_TEST_AREDESIGN_<runKey> 夹具，结束后按谓词清理。
"""

from __future__ import annotations

import pytest

from scripts.verify.sut_a_redesign.assertions import assert_denied
from scripts.verify.sut_a_redesign.fixtures import Fixtures, new_run_key

pytestmark = pytest.mark.p1


@pytest.fixture(scope="module")
def fx(client):
    fixtures = Fixtures(client, new_run_key())
    yield fixtures
    result = fixtures.cleanup()
    fixtures.evidence({"cleanup": result})
    print("cleanup:", result)
    assert result["remaining_devices"] == 0, f"夹具设备未清理干净: {result}"
    assert result["remaining_orders"] == 0, f"夹具工单未清理干净: {result}"


def test_fixture_device_edit_cannot_change_responsibility(client, fx):
    dev = fx.device(1)
    status, detail = client.api_as("asset_mgr", "GET", f"/asset/device/{dev['device_id']}")
    assert status == 200 and detail.get("code") == 200, detail
    before = client.db_read("SELECT lab_id,department_id,keeper_user_id FROM asset_device WHERE device_id=%s",
                            (dev["device_id"],))[0]
    payload = dict(detail["data"])
    payload.update({"labId": 2, "departmentId": 105, "keeperUserId": client.user_id("teacher01")})
    status, body = client.api_as("asset_mgr", "PUT", "/asset/device", payload)
    assert status == 200 and body.get("code") == 200, body
    after = client.db_read("SELECT lab_id,department_id,keeper_user_id FROM asset_device WHERE device_id=%s",
                           (dev["device_id"],))[0]
    assert after == before, "台账编辑改动了责任字段"


def test_grant_scope_requires_role_still_held(client, fx):
    """撤掉真实角色后，残留 grant 的校级范围必须立即失效。"""
    uid = client.user_id("ai_are_procure")
    role_id = client.db_scalar("SELECT role_id FROM sys_role WHERE role_key='asset_procurement'")
    status, body = client.api_as("procure", "GET", "/asset/device/list", params={"pageSize": 5})
    assert status == 200 and body.get("code") == 200, body
    assert body["total"] > 0, "角色在时应有校级读范围"

    client.db_exec("DELETE FROM sys_user_role WHERE user_id=%s AND role_id=%s", (uid, role_id))
    try:
        status, body = client.api_as("procure", "GET", "/asset/device/list", params={"pageSize": 5})
        # 角色没了 → 能力没了 → 403（不是 0 行）
        assert_denied(status, body, http_status=(403,), error_codes={"ASSET_FORBIDDEN"})
    finally:
        client.db_exec("INSERT INTO sys_user_role(user_id, role_id) VALUES (%s,%s)", (uid, role_id))
    status, body = client.api_as("procure", "GET", "/asset/device/list", params={"pageSize": 5})
    assert status == 200 and body.get("code") == 200 and body["total"] > 0, "恢复角色后应恢复"


def test_technician_reads_only_assigned_task_device(client, fx):
    # 报修前置：设备必须处于使用中（服务层规则 IN_USE 才允许报修，新建设备一律落 IN_STOCK），
    # 因此这里复用一台现有 IN_USE 设备，只新增带标识的工单。
    mine = fx.pick_maintainable_device()
    other = fx.device(3)
    order_id = fx.maintenance_order(mine["device_id"])
    # 指派给 technician01（真实接口：开始维修只设置执行人，不改终态）
    status, body = client.api_as("asset_mgr", "POST", f"/asset/maintenance/{order_id}/start", {
        "assignedUserId": client.user_id("technician01"), "remark": "P1 指派"})
    assert status == 200 and body.get("code") == 200, body

    status, body = client.api_as("technician01", "GET", f"/asset/device/{mine['device_id']}")
    assert status == 200 and body.get("code") == 200, body
    status, body = client.api_as("technician01", "GET", f"/asset/device/{other['device_id']}")
    assert_denied(status, body, http_status=(404,), error_codes={"ASSET_NOT_FOUND"})
    # 同组织范围的另一个人事不能冒充
    status, body = client.api_as("technician02", "GET", f"/asset/device/{mine['device_id']}")
    assert_denied(status, body, http_status=(404,), error_codes={"ASSET_NOT_FOUND"})


def test_assignee_action_not_impersonated_by_manager(client, fx):
    dev = fx.device(4)
    plan_id = fx.maintenance_plan(dev["device_id"], assignee="technician01")
    # 实验室负责人有 PLAN_MANAGE 组织范围，但不是被指派人 → 不能执行
    status, body = client.api_as("lab_manager01", "POST", f"/asset/maintenance-plans/{plan_id}/execute",
                                 {"result": "OK"})
    assert_denied(status, body, http_status=(403, 404),
                  error_codes={"ASSET_FORBIDDEN", "ASSET_NOT_FOUND"})
    # 被指派人执行成功（正向对照）
    status, body = client.api_as("technician01", "POST", f"/asset/maintenance-plans/{plan_id}/execute",
                                 {"result": "AI_AUTO_TEST_AREDESIGN 夹具执行"})
    assert status == 200 and body.get("code") == 200, body


def test_beneficiary_candidates_without_system_perm(client):
    status, body = client.api_as("clerk101", "GET", "/asset/business-grant/beneficiaries",
                                 params={"pageSize": 20})
    assert status == 200 and body.get("code") == 200, body
    assert body["total"] > 0, "学院经办应能看到本学院候选人"
    # 候选字段用 camelCase（与页面 el-option 的 user.userId 对齐；原先是裸列名，
    # 页面拿到 user_id 而读 userId，下拉全是 undefined —— P1 页面验收实测）
    allowed = {row["user_id"] for row in client.db_read(
        """select u.user_id from sys_user u join sys_dept d on d.dept_id=u.dept_id
            join asset_college c on (c.dept_id=d.dept_id or find_in_set(c.dept_id,d.ancestors)>0)
           where c.college_id=1 and u.del_flag='0' and u.status='0'""")}
    for row in body["rows"]:
        assert row["userId"] in allowed, f"跨学院候选泄露: {row}"
        assert row.get("userName"), f"候选缺少登录账号字段: {row}"

    # 纯 admin 没有 GRANT_APPLY 能力，候选接口同样拒绝
    status, body = client.api_as("admin", "GET", "/asset/business-grant/beneficiaries")
    assert_denied(status, body, http_status=(403,), error_codes={"ASSET_FORBIDDEN"})
