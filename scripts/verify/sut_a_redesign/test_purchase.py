"""P2 验收：购置申请、审批任务、经费核验。

对应 business-spec 验收 ID：A01—A08、A34（纯 admin 无业务通权）、A35（失败后库不变）。

规则（来自规格，不读当前 sys_role_menu 反推）：
- 申请人是真实提交者，前端传 applicantUserId 冒用他人必须失败；
- 审批节点由服务端按策略算，前端不能指定路径、不能免审批；
- ≥100000.00 元或进口/受控 → 需论证 + 校级批准；
- 所有正式审批节点禁止自审；无合格审批人时阻断（ASSET_REVIEWER_MISSING），不落管理员兜底；
- 最终批准与额度预占同事务，两笔并发不能超占同一剩余额度。

全部写操作使用 AI_AUTO_TEST_AREDESIGN_<runKey> 标识，结束后按谓词清理。
"""

from __future__ import annotations

import secrets

import pytest

from scripts.verify.sut_a_redesign.fixtures import new_run_key

pytestmark = pytest.mark.p2

NECESSITY = "NECESSITY"
FUND_OWNER = "FUND_OWNER"
FINANCE = "FINANCE"
COLLEGE = "COLLEGE"
SCHOOL = "SCHOOL"


class PurchaseFixture:
    """购置申请夹具：只用真实接口建数据，清理按 runKey 谓词删。"""

    def __init__(self, client, run_key: str):
        self.client = client
        self.run_key = run_key
        self.ids: list[int] = []
        # 额度基线：并发用例会临时改 approved_amount，清理时必须按基线复原，
        # 否则每跑一次套件演示预算就漂一次（实测 500000 → 100000）。
        self.fund_baseline: dict[int, dict] = {}

    def fund_project(self, college_id: int = 1) -> int:
        rows = self.client.db_read(
            "SELECT project_id FROM asset_fund_project WHERE college_id=%s AND status='ACTIVE' "
            "ORDER BY project_id LIMIT 1", (college_id,))
        assert rows, f"学院 {college_id} 没有可用经费项目（应有 049 种子或由财务新建）"
        project_id = int(rows[0]["project_id"])
        if project_id not in self.fund_baseline:
            snapshot = self.client.db_read(
                "SELECT approved_amount, reserved_amount, committed_amount FROM asset_fund_project "
                "WHERE project_id=%s", (project_id,))[0]
            self.fund_baseline[project_id] = dict(snapshot)
        return project_id

    def create(self, alias: str = "teacher01", total: float = 20000.0, quantity: int = 2,
               imported: bool = False, controlled: bool = False, lab_id: int = 1,
               college_id: int = 1, fund_project_id: int | None = None,
               title_suffix: str = "") -> dict:
        unit = round(total / quantity, 2)
        status, body = self.client.api_as(alias, "POST", "/asset/purchases", {
            "title": f"AI_AUTO_TEST_AREDESIGN_{self.run_key} 购置申请{title_suffix}",
            "labId": lab_id,
            "purpose": f"AI_AUTO_TEST_AREDESIGN_{self.run_key} P2 验收：实验室设备更新",
            "planDate": "2027-03-01",
            "fundProjectId": fund_project_id or self.fund_project(college_id),
            "version": 0,
            "idempotencyKey": f"{self.run_key}-create-{secrets.token_hex(3)}",
            "lines": [{
                "itemName": f"AI_AUTO_TEST_AREDESIGN_{self.run_key} 设备",
                "quantity": quantity,
                "unitPrice": unit,
                "imported": imported,
                "controlled": controlled,
                "largeEquipment": False,
                "hasAlternative": False,
                "specRequirement": "验收夹具",
            }],
        })
        assert status == 200 and body.get("code") == 200, body
        data = body["data"]
        self.ids.append(int(data["purchaseId"]))
        return data

    def submit(self, purchase_id: int, alias: str = "teacher01") -> dict:
        detail = self.detail(purchase_id, alias)
        status, body = self.client.api_as(alias, "POST", f"/asset/purchases/{purchase_id}/submit", {
            "version": detail["version"],
            "idempotencyKey": f"{self.run_key}-submit-{purchase_id}",
        })
        assert status == 200 and body.get("code") == 200, body
        return body["data"]

    def detail(self, purchase_id: int, alias: str = "teacher01") -> dict:
        status, body = self.client.api_as(alias, "GET", f"/asset/purchases/{purchase_id}")
        assert status == 200 and body.get("code") == 200, body
        return body["data"]

    def pending_tasks(self, alias: str) -> list[dict]:
        status, body = self.client.api_as(alias, "GET", "/asset/approval/tasks",
                                          params={"status": "PENDING", "pageSize": 200})
        assert status == 200 and body.get("code") == 200, body
        return body["rows"]

    def task_for(self, alias: str, purchase_id: int, node_code: str) -> dict:
        for task in self.pending_tasks(alias):
            if task.get("businessId") == purchase_id and task.get("nodeCode") == node_code:
                return task
        raise AssertionError(
            f"{alias} 没有 {node_code} 节点待办（purchase={purchase_id}）；"
            f"当前待办：{[(t.get('businessId'), t.get('nodeCode')) for t in self.pending_tasks(alias)]}")

    def decide(self, alias: str, task: dict, decision: str = "APPROVE", comment: str = "P2 验收") -> dict:
        status, body = self.client.api_as(alias, "POST", f"/asset/approval/tasks/{task['taskId']}/decision", {
            "decision": decision,
            "comment": comment,
            "version": task.get("version", 0),
            "idempotencyKey": f"{self.run_key}-{decision}-{task['taskId']}",
        })
        assert status == 200 and body.get("code") == 200, body
        return body["data"]

    def approve_full_route(self, purchase_id: int, need_school: bool) -> dict:
        self.decide("lab_manager01", self.task_for("lab_manager01", purchase_id, NECESSITY))
        self.decide("teacher01", self.task_for("teacher01", purchase_id, FUND_OWNER))
        self.decide("finance", self.task_for("finance", purchase_id, FINANCE))
        self.decide("appr101", self.task_for("appr101", purchase_id, COLLEGE))
        if need_school:
            self.decide("schappr", self.task_for("schappr", purchase_id, SCHOOL))
        return self.detail(purchase_id, "teacher01")

    def cleanup(self) -> dict:
        counts: dict[str, int] = {}
        prefix = f"AI_AUTO_TEST_AREDESIGN_{self.run_key}%"
        ids = self.ids or [
            int(r["purchase_id"]) for r in self.client.db_read(
                "SELECT purchase_id FROM asset_purchase WHERE title LIKE %s", (prefix,))]
        if ids:
            holders = ",".join(["%s"] * len(ids))
            counts["event"] = self.client.db_exec(
                f"DELETE e FROM asset_approval_event e JOIN asset_approval_instance i "
                f"ON i.instance_id=e.instance_id WHERE i.business_id IN ({holders})", ids)
            counts["task"] = self.client.db_exec(
                f"DELETE t FROM asset_approval_task t JOIN asset_approval_instance i "
                f"ON i.instance_id=t.instance_id WHERE i.business_id IN ({holders})", ids)
            counts["instance"] = self.client.db_exec(
                f"DELETE FROM asset_approval_instance WHERE business_id IN ({holders})", ids)
            # 预占：先把额度补回去再删预占行（顺序反了额度就丢了）
            reserved = self.client.db_read(
                f"SELECT reservation_id, project_id, amount, status FROM asset_fund_reservation "
                f"WHERE purchase_id IN ({holders})", ids)
            for row in reserved:
                if row["status"] in ("RESERVED", "COMMITTED"):
                    self.client.db_exec(
                        "UPDATE asset_fund_project SET reserved_amount = reserved_amount - %s "
                        "WHERE project_id=%s", (row["amount"], row["project_id"]))
            counts["reservation"] = self.client.db_exec(
                f"DELETE FROM asset_fund_reservation WHERE purchase_id IN ({holders})", ids)
            # 论证：成员 → 论证单（先子后父，否则留孤儿）
            counts["argument_member"] = self.client.db_exec(
                f"DELETE m FROM asset_argument_member m JOIN asset_purchase_argument a "
                f"ON a.argument_id = m.argument_id WHERE a.purchase_id IN ({holders})", ids)
            counts["argument"] = self.client.db_exec(
                f"DELETE FROM asset_purchase_argument WHERE purchase_id IN ({holders})", ids)
            counts["line"] = self.client.db_exec(
                f"DELETE l FROM asset_purchase_line l JOIN asset_purchase_version v "
                f"ON v.version_id=l.version_id WHERE v.purchase_id IN ({holders})", ids)
            counts["version"] = self.client.db_exec(
                f"DELETE FROM asset_purchase_version WHERE purchase_id IN ({holders})", ids)
            counts["purchase"] = self.client.db_exec(
                f"DELETE FROM asset_purchase WHERE purchase_id IN ({holders})", ids)
        # 代理：没有 purchase_id，标识写在 reason 里（AGENTS.md 规则 5：必须能被确定性谓词清干净）。
        # 不清会留下「有效期内仍然生效」的 APPROVED 代理，下一次运行的前置断言必然失败。
        counts["delegate"] = self.client.db_exec(
            "DELETE FROM asset_approval_delegate WHERE reason LIKE %s",
            (f"AI_AUTO_TEST_AREDESIGN_{self.run_key}%",))
        # 幂等回执按 runKey 清（键都以 runKey 开头），否则回执表只增不减
        counts["receipt"] = self.client.db_exec(
            "DELETE FROM asset_command_receipt WHERE idempotency_key LIKE %s",
            (f"{self.run_key}%",))
        # 额度按本次运行开始时的基线复原（并发用例改过 approved_amount）
        counts["fund_restored"] = 0
        for project_id, base in self.fund_baseline.items():
            self.client.db_exec(
                "UPDATE asset_fund_project SET approved_amount=%s, reserved_amount=%s, "
                "committed_amount=%s WHERE project_id=%s",
                (base["approved_amount"], base["reserved_amount"],
                 base["committed_amount"], project_id))
            counts["fund_restored"] += 1
        counts["remaining_purchase"] = int(self.client.db_scalar(
            "SELECT COUNT(*) FROM asset_purchase WHERE title LIKE %s", (prefix,)) or 0)
        return counts


@pytest.fixture(scope="module")
def pf(client):
    fixture = PurchaseFixture(client, new_run_key())
    yield fixture
    result = fixture.cleanup()
    print("cleanup:", result)
    assert result["remaining_purchase"] == 0, f"购置夹具未清理干净: {result}"


def test_teacher_purchase_normal_route(client, pf):
    created = pf.create(total=20000.0)
    data = pf.submit(created["purchaseId"])
    assert data["status"] == "IN_REVIEW", data
    # 节点由服务端算：低于阈值且非进口/受控 → 不需要校级
    nodes = [t["nodeCode"] for t in pf.pending_tasks("lab_manager01")
             if t["businessId"] == created["purchaseId"]]
    assert nodes == [NECESSITY], f"当前节点应只有实验室必要性，实际 {nodes}"

    detail = pf.approve_full_route(created["purchaseId"], need_school=False)
    assert detail["status"] == "APPROVED", detail
    # 批准后额度被真实预占
    reservation = client.db_read(
        "SELECT amount, status FROM asset_fund_reservation WHERE purchase_id=%s",
        (created["purchaseId"],))
    assert len(reservation) == 1 and reservation[0]["status"] == "RESERVED", reservation


def test_student_or_impersonation_denied(client, pf):
    # 学生没有正式购置权
    status, body = client.api_as("student01", "POST", "/asset/purchases", {
        "title": f"AI_AUTO_TEST_AREDESIGN_{pf.run_key} 学生申请",
        "labId": 1, "purpose": "应被拒绝", "fundProjectId": pf.fund_project(),
        "version": 0, "idempotencyKey": f"{pf.run_key}-student",
        "lines": [{"itemName": "x", "quantity": 1, "unitPrice": 1}],
    })
    assert status in (403, 400), f"学生购置应由服务端拒绝，实际 HTTP {status} {body}"
    assert (body.get("data") or {}).get("errorCode"), body

    # 教师冒用他人 applicantUserId（前端不能指定申请人）
    # 注意 user_id() 查的是 sys_user.user_name，夹具账号真实登录名是 ai_are_teacher102
    other = client.user_id(client.runtime.creds("teacher102")[0])
    status, body = client.api_as("teacher01", "POST", "/asset/purchases", {
        "title": f"AI_AUTO_TEST_AREDESIGN_{pf.run_key} 冒用",
        "labId": 1, "purpose": "应被拒绝", "fundProjectId": pf.fund_project(),
        "applicantUserId": other, "version": 0,
        "idempotencyKey": f"{pf.run_key}-imp-{secrets.token_hex(2)}",
        "lines": [{"itemName": "x", "quantity": 1, "unitPrice": 1}],
    })
    if status == 200 and body.get("code") == 200:
        pid = body["data"]["purchaseId"]
        pf.ids.append(int(pid))
        detail = pf.detail(pid, "teacher01")
        assert detail["applicantUserId"] == client.user_id("teacher01"), \
            f"申请人被冒用成 {detail['applicantUserId']}"
    else:
        assert (body.get("data") or {}).get("errorCode"), body


def test_self_review_routes_to_independent_reviewer(client, pf):
    """申请人本人是实验室负责人时，必要性节点不能落在本人头上。"""
    status, body = client.api_as("lab_manager01", "POST", "/asset/purchases", {
        "title": f"AI_AUTO_TEST_AREDESIGN_{pf.run_key} 自审样例",
        "labId": 1, "purpose": "AI_AUTO_TEST_AREDESIGN 自审样例", "planDate": "2027-03-01",
        "fundProjectId": pf.fund_project(), "version": 0,
        "idempotencyKey": f"{pf.run_key}-self-{secrets.token_hex(2)}",
        "lines": [{"itemName": "y", "quantity": 1, "unitPrice": 1000}],
    })
    assert status == 200 and body.get("code") == 200, body
    pid = int(body["data"]["purchaseId"])
    pf.ids.append(pid)
    detail = pf.detail(pid, "lab_manager01")
    status, body = client.api_as("lab_manager01", "POST", f"/asset/purchases/{pid}/submit", {
        "version": detail["version"], "idempotencyKey": f"{pf.run_key}-selfsubmit-{pid}"})
    # 服务端必须把必要性节点改派给独立审批人（不能阻断为“无复核人”，
    # 也不能出现“申请人本人收到自己的必要性待办”）。
    assert status == 200 and body.get("code") == 200, body
    mine = [t for t in pf.pending_tasks("lab_manager01")
            if t["businessId"] == pid and t["nodeCode"] == NECESSITY]
    assert not mine, f"申请人拿到了自己的必要性待办: {mine}"
    substitute = pf.task_for("appr101", pid, NECESSITY)
    assert int(substitute["assigneeUserId"]) == client.user_id(
        client.runtime.creds("appr101")[0]), substitute
    allowed = pf.detail(pid, "appr101").get("allowedActions") or []
    assert "APPROVE" in allowed, f"独立替代人应能审批: {allowed}"
    # 申请人即使知道任务 id 也不能自批：独立性判定先于指派判定，明确返回 403
    status, body = client.api_as("lab_manager01", "POST", f"/asset/approval/tasks/{substitute['taskId']}/decision", {
        "decision": "APPROVE", "comment": "自批应失败", "version": substitute["version"],
        "idempotencyKey": f"{pf.run_key}-selfdecide-{substitute['taskId']}",
    })
    assert status == 403 and (body.get("data") or {}).get("errorCode") == "ASSET_SELF_APPROVAL", body
    # 真正审批落账
    pf.decide("appr101", substitute, comment="独立替代审批")


def test_necessity_assignment_excludes_college_approver_when_manager_present(client, pf):
    """负责人可用时，必要性节点只指派给该负责人；学院审批人不因持有学院审批岗就获得必要性资格。"""
    created = pf.create(total=18000.0)
    pf.submit(created["purchaseId"])
    task = pf.task_for("lab_manager01", created["purchaseId"], NECESSITY)
    assert int(task["assigneeUserId"]) == client.user_id("lab_manager01"), task
    assert not [t for t in pf.pending_tasks("appr101")
                if t["businessId"] == created["purchaseId"]], "无关候选人不应收到可执行待办"
    detail = pf.detail(created["purchaseId"], "appr101")
    assert "APPROVE" not in (detail.get("allowedActions") or []), detail.get("allowedActions")
    status, body = client.api_as("appr101", "POST", f"/asset/approval/tasks/{task['taskId']}/decision", {
        "decision": "APPROVE", "comment": "非指派人应失败", "version": task["version"],
        "idempotencyKey": f"{pf.run_key}-nonassignee-{task['taskId']}",
    })
    assert status == 404 and (body.get("data") or {}).get("errorCode") == "ASSET_NOT_FOUND", body
    # 负责人正常审批后，后续学院节点仍然可用
    pf.decide("lab_manager01", task)


def test_college_node_uses_scope_and_current_assignment(client, pf):
    """COLLEGE 节点按学院岗位+范围判定，并与「当前指派」一致：
    跨院审批人没有待办/拿不到按钮/接口 404；合法兼岗账号在未指派时可按学院审批身份处理；
    一旦明确指派给某人，其他合格候选人也必须同时失去待办、按钮和接口能力。"""
    def advance_to_college(suffix: str) -> tuple[int, dict]:
        created = pf.create(total=18000.0, title_suffix=suffix)
        pid = created["purchaseId"]
        pf.submit(pid)
        pf.decide("lab_manager01", pf.task_for("lab_manager01", pid, NECESSITY))
        pf.decide("teacher01", pf.task_for("teacher01", pid, FUND_OWNER))
        pf.decide("finance", pf.task_for("finance", pid, FINANCE))
        task = pf.task_for("appr101", pid, COLLEGE)
        assert task.get("assigneeUserId") is None, f"COLLEGE 应先进候选人池: {task}"
        return pid, task

    # 1) 跨院审批人 appr102：不在学院 1 范围，三个入口一致拒绝
    pid, task = advance_to_college("-college-scope")
    assert not [t for t in pf.pending_tasks("appr102") if t["businessId"] == pid], \
        "跨院审批人不应收到该学院 COLLEGE 待办"
    status, body = client.api_as("appr102", "POST",
                                 f"/asset/approval/tasks/{task['taskId']}/decision", {
                                     "decision": "APPROVE", "comment": "越权",
                                     "version": task["version"],
                                     "idempotencyKey": f"{pf.run_key}-scope-{task['taskId']}",
                                 })
    assert status == 404 and (body.get("data") or {}).get("errorCode") == "ASSET_NOT_FOUND", body

    # 2) 合法兼岗 dual（教师 + 学院 1 审批）：未指派、非申请人，可按学院审批身份处理
    assert [t["taskId"] for t in pf.pending_tasks("dual")
            if t["businessId"] == pid and t["nodeCode"] == COLLEGE], "兼岗账号应看到候选人池任务"
    assert "APPROVE" in (pf.detail(pid, "dual").get("allowedActions") or [])
    pf.decide("dual", task, comment="兼岗学院审批通过")

    # 3) 明确指派后，同为合格候选人的兼岗账号不得再拿到可执行待办
    pid2, task2 = advance_to_college("-college-assigned")
    status, body = client.api_as("clerk101", "POST",
                                 f"/asset/approval/tasks/{task2['taskId']}/reassign", {
                                     "toUserId": client.user_id(client.runtime.creds("dual")[0]),
                                     "reason": "AI_AUTO_TEST_AREDESIGN 显式指派给兼岗审批人",
                                     "version": task2["version"],
                                     "idempotencyKey": f"{pf.run_key}-assign-{pid2}",
                                 })
    assert status == 200 and body.get("code") == 200, body
    assigned = pf.task_for("dual", pid2, COLLEGE)
    assert int(assigned["assigneeUserId"]) == client.user_id(client.runtime.creds("dual")[0]), assigned
    # 原候选人 appr101（同学院、同岗位）现在不是指派人：待办/按钮/接口同时收敛
    assert not [t for t in pf.pending_tasks("appr101") if t["businessId"] == pid2], \
        "明确指派后原候选人不应继续收到可执行待办"
    assert "APPROVE" not in (pf.detail(pid2, "appr101").get("allowedActions") or []), \
        "明确指派后 allowedActions 不应再给按钮"
    status, body = client.api_as("appr101", "POST",
                                 f"/asset/approval/tasks/{assigned['taskId']}/decision", {
                                     "decision": "APPROVE", "comment": "非指派人",
                                     "version": assigned["version"],
                                     "idempotencyKey": f"{pf.run_key}-assigned-{pid2}",
                                 })
    assert status == 404, f"非指派人接口必须 404，实际 {status} {body}"
    pf.decide("dual", assigned, comment="指派人处理")


def test_delegated_proxy_cannot_bypass_necessity_assignment(client, pf):
    """合法兼岗的学院审批人即使代理了同范围学院审批，也不能越过明确指派去批必要性。"""
    created = pf.create(alias="lab_manager01", total=16000.0, title_suffix="-proxy")
    pid = created["purchaseId"]
    pf.submit(pid, alias="lab_manager01")
    substitute = pf.task_for("appr101", pid, NECESSITY)
    appr_uid = client.user_id(client.runtime.creds("appr101")[0])
    dual_uid = client.user_id(client.runtime.creds("dual")[0])
    assert int(substitute["assigneeUserId"]) == appr_uid

    # appr101 把学院范围代理给 dual；由校级审批人确认（上级业务审批人）
    status, body = client.api_as("appr101", "POST", "/asset/approval/delegations", {
        "delegateUserId": dual_uid, "roleKey": "asset_college_approver",
        "scopeType": "COLLEGE", "scopeId": 1,
        "validFrom": "2026-12-10", "validTo": "2026-12-31",
        "reason": f"AI_AUTO_TEST_AREDESIGN_{pf.run_key} 代理兼岗验收",
        "idempotencyKey": f"{pf.run_key}-deleg-{pid}",
    })
    assert status == 200 and body.get("code") == 200, body
    delegate_id = int(body["data"]["delegateId"])
    status, body = client.api_as("schappr", "POST",
                                 f"/asset/approval/delegations/{delegate_id}/decide",
                                 {"decision": "APPROVED", "comment": "上级确认",
                                  "version": body["data"].get("version", 0),
                                  "idempotencyKey": f"{pf.run_key}-delegdec-{pid}"})
    assert status == 200 and body.get("code") == 200, body

    assert not [t for t in pf.pending_tasks("dual")
                if t["businessId"] == pid], "代理人不应收到他人明确指派的必要性待办"
    allowed = pf.detail(pid, "dual").get("allowedActions") or []
    assert "APPROVE" not in allowed, f"代理不得扩大授权: {allowed}"
    status, body = client.api_as("dual", "POST", f"/asset/approval/tasks/{substitute['taskId']}/decision", {
        "decision": "APPROVE", "comment": "代理绕过应失败", "version": substitute["version"],
        "idempotencyKey": f"{pf.run_key}-proxydec-{pid}",
    })
    assert status == 404 and (body.get("data") or {}).get("errorCode") == "ASSET_NOT_FOUND", body
    pf.decide("appr101", substitute, comment="本人审批")


def test_missing_reviewer_fails_closed(client, pf):
    """没有合格经费负责人（项目负责人被停用）时，提交必须阻断，不能落到管理员兜底。"""
    project_id = pf.fund_project()
    owner = client.db_scalar(
        "SELECT owner_user_id FROM asset_fund_project WHERE project_id=%s", (project_id,))
    created = pf.create(total=8000.0, fund_project_id=project_id)
    detail = pf.detail(created["purchaseId"])
    client.db_exec("UPDATE sys_user SET status='1' WHERE user_id=%s", (owner,))
    try:
        status, body = client.api_as("teacher01", "POST",
                                     f"/asset/purchases/{created['purchaseId']}/submit",
                                     {"version": detail["version"],
                                      "idempotencyKey": f"{pf.run_key}-miss-{created['purchaseId']}"})
        assert status == 409, f"缺审批人应阻断为 409，实际 {status} {body}"
        assert (body.get("data") or {}).get("errorCode") == "ASSET_REVIEWER_MISSING", body
        st = client.db_scalar("SELECT status FROM asset_purchase WHERE purchase_id=%s",
                              (created["purchaseId"],))
        assert st == "DRAFT", f"提交失败后单据不应前进，实际 {st}"
    finally:
        client.db_exec("UPDATE sys_user SET status='0' WHERE user_id=%s", (owner,))


def test_threshold_and_control_flags(client, pf):
    # 99999.98 不触发校级；100000.00 触发。
    # 这里必须用 99999.98：夹具按 total/quantity 反算单价，99999.99/2 = 49999.995
    # 经 double 舍入成 50000.00，服务端汇总又变回 100000.00，会把「低于阈值」测成「刚好达标」。
    low = pf.create(total=99999.98, title_suffix="-low")
    pf.submit(low["purchaseId"])
    need = pf.detail(low["purchaseId"]).get("needSchoolApproval")
    assert need is False, f"低于阈值不应需要校级批准: {need}"

    high = pf.create(total=100000.00, title_suffix="-high")
    pf.submit(high["purchaseId"])
    detail = pf.detail(high["purchaseId"])
    assert detail.get("needSchoolApproval") is True, f"达到阈值应需要校级批准: {detail}"
    # 待办只给当前节点（P2 收尾口径）：校级此刻应在「等待」里，不能出现在待办队列。
    # 原来这里断言 schappr 立刻拿到 SCHOOL，与「当前节点才可执行」互斥，已按规格修正；
    # 校级确实会被要求这件事由 needSchoolApproval + waitingNodes 同时证明。
    waiting = [n["nodeCode"] for n in detail.get("waitingNodes") or []]
    assert SCHOOL in waiting, f"达到阈值后校级节点应出现在等待队列: {waiting}"
    assert [t["nodeCode"] for t in pf.pending_tasks("schappr")
            if t["businessId"] == high["purchaseId"]] == [], \
        "未到达的校级节点不应出现在待办里"

    # 进口标志同样触发
    imp = pf.create(total=5000.0, imported=True, title_suffix="-imp")
    pf.submit(imp["purchaseId"])
    assert pf.detail(imp["purchaseId"]).get("needSchoolApproval") is True


def test_return_resubmit_keeps_history(client, pf):
    created = pf.create(total=12000.0)
    pf.submit(created["purchaseId"])
    task = pf.task_for("lab_manager01", created["purchaseId"], NECESSITY)
    pf.decide("lab_manager01", task, decision="RETURN", comment="用途写得太笼统，请补充")
    detail = pf.detail(created["purchaseId"])
    assert detail["status"] == "RETURNED", detail
    assert detail.get("returnReason"), "退回原因必须落库并可读"

    # 修改后重新提交：版本号递增，旧版本仍可查
    status, body = client.api_as("teacher01", "PUT", f"/asset/purchases/{created['purchaseId']}", {
        "title": detail["title"] + "（修订）",
        "labId": detail["labId"], "purpose": "补充：用于本科教学实验，年使用 400 学时",
        "fundProjectId": detail["fundProjectId"], "planDate": "2027-03-01",
        "version": detail["version"],
        "idempotencyKey": f"{pf.run_key}-edit-{created['purchaseId']}",
        "lines": detail["lines"],
    })
    assert status == 200 and body.get("code") == 200, body
    resubmitted = pf.submit(created["purchaseId"])
    assert resubmitted["status"] == "IN_REVIEW", resubmitted
    versions = client.db_read(
        "SELECT version_no, status FROM asset_purchase_version WHERE purchase_id=%s ORDER BY version_no",
        (created["purchaseId"],))
    assert len(versions) >= 2, f"重新提交应保留版本历史，实际 {versions}"


def test_material_change_requires_new_version(client, pf):
    created = pf.create(total=30000.0)
    pf.submit(created["purchaseId"])
    detail = pf.approve_full_route(created["purchaseId"], need_school=False)
    assert detail["status"] == "APPROVED"
    approved_version = client.db_scalar(
        "SELECT approved_version FROM asset_purchase WHERE purchase_id=%s", (created["purchaseId"],))
    old_total = client.db_scalar(
        "SELECT total_amount FROM asset_purchase_version WHERE purchase_id=%s AND version_no=%s",
        (created["purchaseId"], approved_version))

    # 提高金额：必须新建版本重新审批，已批准版本内容不被覆盖
    status, body = client.api_as("teacher01", "PUT", f"/asset/purchases/{created['purchaseId']}", {
        "title": detail["title"], "labId": detail["labId"],
        "purpose": detail["purpose"], "fundProjectId": detail["fundProjectId"],
        "planDate": "2027-03-01", "version": detail["version"],
        "idempotencyKey": f"{pf.run_key}-chg-{created['purchaseId']}",
        "lines": [{"itemName": "变更后设备", "quantity": 1, "unitPrice": 45000}],
    })
    assert status == 200 and body.get("code") == 200, body
    after = pf.detail(created["purchaseId"])
    assert after["status"] in ("DRAFT", "RETURNED"), f"已批准单据被直接改写: {after['status']}"
    same = client.db_scalar(
        "SELECT total_amount FROM asset_purchase_version WHERE purchase_id=%s AND version_no=%s",
        (created["purchaseId"], approved_version))
    assert str(same) == str(old_total), "已批准版本金额被覆盖"


def test_concurrent_final_approval_does_not_overreserve_fund(client, pf):
    """两笔申请同时走到学院批准：剩余额度只够一笔时，至多一笔生效。"""
    import threading

    project_id = pf.fund_project()
    client.db_exec(
        "UPDATE asset_fund_project SET approved_amount=reserved_amount+committed_amount+50000, "
        "reserved_amount=reserved_amount, committed_amount=committed_amount WHERE project_id=%s",
        (project_id,))
    a = pf.create(total=40000.0, fund_project_id=project_id, title_suffix="-raceA")
    b = pf.create(total=40000.0, fund_project_id=project_id, title_suffix="-raceB")
    for pid in (a["purchaseId"], b["purchaseId"]):
        pf.submit(pid)
        pf.decide("lab_manager01", pf.task_for("lab_manager01", pid, NECESSITY))
        pf.decide("teacher01", pf.task_for("teacher01", pid, FUND_OWNER))
        pf.decide("finance", pf.task_for("finance", pid, FINANCE))

    task_a = pf.task_for("appr101", a["purchaseId"], COLLEGE)
    task_b = pf.task_for("appr101", b["purchaseId"], COLLEGE)

    results: dict[str, tuple[int, dict]] = {}

    def approve(name: str, task: dict, purchase_id: int) -> None:
        results[name] = client.api_as("appr101", "POST", f"/asset/approval/tasks/{task['taskId']}/decision", {
            "decision": "APPROVE", "comment": f"并发验收 {name}", "version": task["version"],
            "idempotencyKey": f"{pf.run_key}-race-{purchase_id}",
        })

    threads = [
        threading.Thread(target=approve, args=("a", task_a, a["purchaseId"])),
        threading.Thread(target=approve, args=("b", task_b, b["purchaseId"])),
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    approved = [name for name, (status, body) in results.items()
                if status == 200 and body.get("code") == 200]
    assert len(approved) == 1, f"并发最终批准应只成功一笔，实际 {approved} / {results}"
    reservations = client.db_read(
        "SELECT purchase_id, amount FROM asset_fund_reservation WHERE project_id=%s "
        "AND purchase_id IN (%s,%s) AND status IN ('RESERVED','COMMITTED')",
        (project_id, a["purchaseId"], b["purchaseId"]))
    assert len(reservations) == 1, f"额度被重复预占: {reservations}"
    project = client.db_read(
        "SELECT approved_amount, reserved_amount, committed_amount FROM asset_fund_project "
        "WHERE project_id=%s", (project_id,))[0]
    used = (project["reserved_amount"] or 0) + (project["committed_amount"] or 0)
    assert used <= project["approved_amount"], f"预占超过核准额度: {project}"


def test_pure_admin_can_read_but_not_approve(client, pf):
    created = pf.create(total=15000.0)
    pf.submit(created["purchaseId"])
    # admin 可以读（运维需要），但没有业务审批能力，也拿不到待办
    status, body = client.api_as("admin", "GET", "/asset/purchases/list", params={"pageSize": 5})
    assert status == 200 and body.get("code") == 200, body
    status, body = client.api_as("admin", "GET", "/asset/approval/tasks", params={"status": "PENDING"})
    assert status == 200 and body.get("code") == 200, body
    assert body["total"] == 0, f"纯 admin 不应有业务待办: {body['rows'][:2]}"
    task = pf.task_for("lab_manager01", created["purchaseId"], NECESSITY)
    status, body = client.api_as("admin", "POST", f"/asset/approval/tasks/{task['taskId']}/decision", {
        "decision": "APPROVE", "comment": "admin 不应能批", "version": task["version"],
        "idempotencyKey": f"{pf.run_key}-admin-{task['taskId']}",
    })
    assert status in (403, 404), f"admin 不得有业务审批权，实际 {status} {body}"
    # 非指派人统一 404：既不暴露任务存在，也不允许越过指派判定
    assert (body.get("data") or {}).get("errorCode") == "ASSET_NOT_FOUND", body
