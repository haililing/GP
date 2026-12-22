"""P12 演示数据集 —— 购置 → 采购 → 到货 → 验收 → 建账 → 初始保管 → 财务。

状态机取自 `implementation-plan.md` P2/P3/P4 契约，字段名取自 049/052/054 迁移后的真实表结构：

```text
购置 asset_purchase.status     : DRAFT/SUBMITTED/IN_REVIEW/RETURNED/APPROVED/REJECTED/WITHDRAWN/CANCELLED
版本 asset_purchase_version    : FROZEN/APPROVED/SUPERSEDED/REJECTED
审批 asset_approval_instance   : IN_REVIEW/APPROVED/RETURNED/REJECTED/CANCELLED（node_index 从 0 开始）
采购 asset_procurement.status  : CREATED → ASSIGNED → CONTRACT_REVIEW → ACTIVE → COMPLETED
合同 asset_contract.status     : DRAFT → IN_REVIEW → APPROVED(生效) → ACTIVE → CLOSED
单元 asset_receipt_unit.status : RECEIVED → INSTALLING → READY_FOR_ACCEPTANCE → ACCEPTED
验收 asset_device_acceptance   : acceptance_status PENDING/PASSED/FAILED，round_no 逐轮 +1
候选 asset_registration_candidate: PENDING → REGISTERED
建账 asset_registration.status : DRAFT → SUBMITTED → RETURNED/CONFIRMED
保管 asset_custody_change      : SUBMITTED → HANDOVER_PENDING → COMPLETED
财务 asset_finance_record      : PENDING → CONFIRMED/REJECTED
```

金额链（脚本内逐条断言）：

```text
采购明细之和 = 申请批准版本总额 = 审批快照金额
合同金额 = 合同明细之和 ≤ 批准版本总额
建账金额 = 合同单价分摊（base_amount）+ 经复核附加费（extra_amount）
资产原值 = 建账金额；财务 ASSET_POSTING = 资产原值
经费：合同 APPROVED 时 RESERVED→COMMITTED；项目 reserved/committed 按行绝对重算
```

审批独立性：同一实例内**已决定的节点审批人互不相同且 ≠ 申请人**；P1001/P1006 的论证组
（CHAIR + MEMBER）不含申请人/采购经办，PENDING 节点指派真实岗位账号（ai_are_appr101）。
"""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

from demo_core import Context, DD, D, money

# --------------------------------------------------------------------------- ID 段

PV = 1101                   # 申请版本 1101—1107
PL = 1201                   # 申请明细（顺序递增）
ARG = 1301                  # 论证 1301—1302
ARGM = 1311                 # 论证成员
PROC = 2001                 # 采购项目
CT = 2101                   # 合同
CTL = 2201                  # 合同明细
CAND = 5001                 # 建账候选
REG = 5101                  # 建账单
REGE = 5201                 # 建账事件
FIN = 6001                  # 财务记录
FR = 7001                   # 经费预占
CUST = 15001                # 保管交接单
CUSTH = 15101               # 已生效保管历史
INST = 23001                # 审批实例 23001—23007
TASK = 23101                # 审批任务
EVT = 23201                 # 审批事件

NODE_LABEL = {
    "NECESSITY": ("实验室必要性", "lab_manager"),
    "FUND_OWNER": ("经费负责人确认", "fund_owner"),
    "FINANCE": ("财务额度核验", "asset_finance"),
    "COLLEGE": ("学院批准", "asset_college_approver"),
    "ARGUMENT": ("专家论证", "argument_chair"),
    "SCHOOL": ("校级批准", "asset_school_approver"),
}


def build(ctx: Context) -> dict:
    m = ctx.master
    bid = {"purchases": {}, "procurements": {}, "contracts": {}, "receipts": {}, "units": {},
           "acceptances": {}, "candidates": {}, "registrations": {}, "devices": {},
           "custody": {}, "finance": {}, "reservations": {}}
    u = m.u
    fund_id = int(m.fund["project_id"])
    college1 = 1
    fund_owner = int(m.fund["owner_user_id"])

    plan = {
        1001: dict(
            code="CG2026-1001", title="高性能数字示波器采购（3 台）", applicant="teacher04",
            lab=1, total=money("120000.00"), argument=True, school=True,
            lines=[dict(item="高性能数字示波器", category=1, model="DSOX3104T",
                        spec="4 通道 / 1GHz 带宽 / 12-bit ADC", qty=3, price=money("40000.00"), large=1)],
            purpose="本科信号与系统实验升级，替换 2014 年购置的 2 台老化示波器，满足 1GHz 频段教学与毕业设计需求。",
            plan_date=DD(2026, 10, 15),
            created=D(2026, 8, 3, 8, 30), submitted=D(2026, 8, 4, 9, 10),
            approved=D(2026, 8, 14, 10, 0),
            node_times=[D(2026, 8, 5, 10, 0), D(2026, 8, 6, 14, 20), D(2026, 8, 7, 9, 30),
                        D(2026, 8, 10, 11, 0), D(2026, 8, 12, 16, 0), D(2026, 8, 14, 10, 0)],
        ),
        1002: dict(
            code="CG2026-1002", title="恒温培养箱采购（3 台）", applicant="teacher10",
            lab=2, total=money("45000.00"), argument=False, school=False,
            lines=[dict(item="恒温培养箱", category=7, model="IN110",
                        spec="0—70℃ / ±0.1℃ / 150L", qty=3, price=money("15000.00"), large=0)],
            purpose="微生物培养课程新增 3 个平行班次，现有培养箱容量不足。",
            plan_date=DD(2026, 12, 20),
            created=D(2026, 11, 19, 9, 0), submitted=D(2026, 11, 20, 10, 0), approved=None,
            node_times=[D(2026, 11, 21, 9, 30), D(2026, 11, 21, 15, 0), D(2026, 11, 22, 10, 0), None],
        ),
        1003: dict(
            code="CG2026-1003", title="高速冷冻离心机采购（2 台）", applicant="teacher10",
            lab=3, total=money("30000.00"), argument=False, school=False,
            lines=[dict(item="高速冷冻离心机", category=7, model="5424R",
                        spec="最高 21130×g / -10—40℃", qty=2, price=money("15000.00"), large=0)],
            purpose="分子生物学实验样品前处理，现有离心机无冷冻功能。",
            plan_date=DD(2026, 12, 10),
            created=D(2026, 11, 9, 9, 0), submitted=D(2026, 11, 10, 9, 30), approved=None,
            node_times=[D(2026, 11, 11, 9, 30), D(2026, 11, 12, 10, 0), D(2026, 11, 13, 14, 0),
                        D(2026, 11, 18, 15, 0)],
        ),
        1004: dict(
            code="CG2026-1004", title="电子天平采购（5 台）", applicant="teacher18",
            lab=4, total=money("25000.00"), argument=False, school=False,
            lines=[dict(item="电子天平", category=7, model="ME204", spec="220g / 0.1mg",
                        qty=5, price=money("5000.00"), large=0)],
            purpose="分析化学基础实验一人一台，减少称量排队。",
            plan_date=DD(2026, 12, 25),
            created=D(2026, 11, 4, 9, 0), submitted=D(2026, 11, 5, 14, 0),
            approved=D(2026, 11, 12, 11, 0),
            node_times=[D(2026, 11, 6, 9, 30), D(2026, 11, 7, 10, 0), D(2026, 11, 9, 11, 0),
                        D(2026, 11, 12, 11, 0)],
        ),
        1005: dict(
            code="CG2026-1005", title="万能材料试验机采购（阈值下边界 99999.99）", applicant="teacher20",
            lab=5, total=money("99999.99"), argument=False, school=False,
            lines=[dict(item="万能材料试验机", category=4, model="5967",
                        spec="30kN / 双立柱 / 0.5 级", qty=1, price=money("99999.99"), large=1)],
            purpose="材料力学实验补充一台 30kN 机型；金额 99999.99 元，验证未达 100000.00 阈值时不触发论证与校级批准。",
            plan_date=DD(2027, 1, 10),
            created=D(2026, 11, 14, 9, 0), submitted=D(2026, 11, 15, 9, 0),
            approved=D(2026, 11, 24, 16, 0),
            node_times=[D(2026, 11, 16, 9, 30), D(2026, 11, 17, 10, 0), D(2026, 11, 18, 9, 30),
                        D(2026, 11, 24, 16, 0)],
        ),
        1006: dict(
            code="CG2026-1006", title="激光共聚焦显微镜采购（阈值上边界 100000.00）", applicant="teacher04",
            lab=1, total=money("100000.00"), argument=True, school=True,
            lines=[dict(item="激光共聚焦显微镜", category=3, model="LSM900",
                        spec="405/488/561/640 nm 四通道", qty=1, price=money("100000.00"), large=1)],
            purpose="学院公共平台建设；金额 100000.00 元，恰好达到论证与校级批准阈值。",
            plan_date=DD(2027, 2, 20),
            created=D(2026, 11, 11, 9, 0), submitted=D(2026, 11, 12, 10, 30),
            approved=D(2026, 11, 24, 10, 0),
            node_times=[D(2026, 11, 13, 9, 30), D(2026, 11, 14, 10, 0), D(2026, 11, 16, 9, 30),
                        D(2026, 11, 18, 15, 0), D(2026, 11, 20, 15, 0), D(2026, 11, 24, 10, 0)],
        ),
        1007: dict(
            code="CG2026-1007", title="便携式频谱分析仪采购（3 台）", applicant="teacher09",
            lab=2, total=money("60000.00"), argument=False, school=False,
            lines=[dict(item="便携式频谱分析仪", category=1, model="RSA306B",
                        spec="9kHz—6.2GHz / USB 供电", qty=3, price=money("20000.00"), large=0)],
            purpose="电磁兼容课程与校外现场测试，需要便携机型。",
            plan_date=DD(2026, 11, 30),
            created=D(2026, 9, 24, 9, 0), submitted=D(2026, 9, 25, 9, 0),
            approved=D(2026, 10, 5, 15, 0),
            node_times=[D(2026, 9, 26, 9, 30), D(2026, 9, 27, 10, 0), D(2026, 9, 29, 11, 0),
                        D(2026, 10, 5, 15, 0)],
        ),
    }

    inst, task, evt = INST, TASK, EVT
    arg, argm, line, version = ARG, ARGM, PL, PV
    proc_seq, contract_seq, contract_line_seq = PROC, CT, CTL

    for pid in sorted(plan):
        row = plan[pid]
        applicant_id = u(row["applicant"])
        lab = row["lab"]
        college = m.college_of_lab(lab)
        assert college == college1, "演示采购全部使用学院 1 的经费项目"
        manager = m.manager_of(lab)
        submitted, approved, total = row["submitted"], row["approved"], row["total"]
        assert sum((ln["qty"] * ln["price"] for ln in row["lines"]), Decimal("0.00")) == total
        if row["argument"]:
            assert total >= Decimal("100000.00")
        else:
            assert total < Decimal("100000.00")

        status = "APPROVED" if approved else ("RETURNED" if pid == 1003 else "IN_REVIEW")
        current_task = None
        ctx.add("asset_purchase",
                purchase_id=pid, purchase_code=row["code"], title=row["title"],
                applicant_user_id=applicant_id, submitter_user_id=None, applicant_confirmed=1,
                college_id=college, lab_id=lab, purpose=row["purpose"], plan_date=row["plan_date"],
                fund_project_id=fund_id, total_amount=total, status=status,
                current_version=1, approved_version=1 if approved else None,
                argument_required=1 if row["argument"] else 0,
                school_required=1 if row["school"] else 0,
                current_task_id=None, version=3,
                return_reason="请补充实验室安装场地、电力增容与生物安全条件说明后重新提交。"
                if pid == 1003 else None,
                cancel_reason=None, create_by=row["applicant"], create_time=row["created"],
                update_by=row["applicant"], update_time=approved or (
                    row["node_times"][3] if pid == 1003 else submitted), del_flag="0")

        ctx.add("asset_purchase_version",
                version_id=version, purchase_id=pid, version_no=1, college_id=college, lab_id=lab,
                fund_project_id=fund_id, purpose=row["purpose"], total_amount=total,
                line_count=len(row["lines"]), need_argument=1 if row["argument"] else 0,
                argument_reason="申请总额达到 100000.00 元，按本校策略需专家论证与校级批准"
                if row["argument"] else None,
                status="APPROVED" if approved else "FROZEN",
                create_by=row["applicant"], create_time=submitted)

        for idx, ln in enumerate(row["lines"], start=1):
            ctx.add("asset_purchase_line",
                    line_id=line, version_id=version, line_no=idx, item_name=ln["item"],
                    category_id=ln["category"], reference_model=ln["model"], spec_requirement=ln["spec"],
                    quantity=ln["qty"], unit_price=ln["price"], line_amount=ln["qty"] * ln["price"],
                    large_equipment=ln["large"], imported=0, controlled=0, has_alternative=0, note=None)
            ln["line_id"] = line
            line += 1

        nodes = ["NECESSITY", "FUND_OWNER", "FINANCE", "COLLEGE"]
        if row["argument"]:
            nodes.append("ARGUMENT")
        if row["school"]:
            nodes.append("SCHOOL")
        assert len(nodes) == len(row["node_times"]), f"{row['code']} 节点时间数量不匹配"

        if approved:
            current_index, inst_status = len(nodes) - 1, "APPROVED"
        elif pid == 1003:
            current_index, inst_status = 3, "RETURNED"
        else:
            current_index, inst_status = 3, "IN_REVIEW"

        assignee = {
            "NECESSITY": manager, "FUND_OWNER": fund_owner,
            "FINANCE": u("ai_are_finance"), "COLLEGE": u("ai_are_appr101"),
            "ARGUMENT": u("teacher09"), "SCHOOL": u("ai_are_schappr"),
        }
        scope_type = {"NECESSITY": "LAB", "FUND_OWNER": "PROJECT", "FINANCE": "COLLEGE",
                      "COLLEGE": "COLLEGE", "ARGUMENT": "COLLEGE", "SCHOOL": "SCHOOL"}
        scope_id = {"NECESSITY": lab, "FUND_OWNER": fund_id, "FINANCE": college,
                    "COLLEGE": college, "ARGUMENT": college, "SCHOOL": 0}
        actors = [assignee[n] for n in nodes]

        decided_nodes = []
        for idx, node in enumerate(nodes):
            when = row["node_times"][idx]
            if when is None:
                continue
            decided_nodes.append(idx)
        # 独立性：全部已决节点（含论证组长）互不相同，且非申请人
        decided_actors = [actors[i] for i in decided_nodes]
        assert len(decided_actors) == len(set(decided_actors)), f"{row['code']} 审批人不独立"
        assert applicant_id not in decided_actors, f"{row['code']} 出现申请人自审"

        ctx.add("asset_approval_instance",
                instance_id=inst, business_type="PURCHASE", business_id=pid, business_version=1,
                version_id=version, policy_key="PURCHASE_DEFAULT_V1", status=inst_status,
                current_node_index=current_index, node_count=len(nodes),
                create_by=row["applicant"], create_time=submitted,
                update_by=row["applicant"] if inst_status == "IN_REVIEW" else "ai_are_schappr",
                update_time=row["node_times"][current_index] or submitted)

        first_task_id = None
        for idx, node in enumerate(nodes):
            label, role = NODE_LABEL[node]
            when = row["node_times"][idx]
            if when is None:
                task_status = "PENDING"
            elif pid == 1003 and idx == 3:
                task_status = "RETURNED"
            else:
                task_status = "APPROVED"
            ctx.add("asset_approval_task",
                    task_id=task, instance_id=inst, node_index=idx, node_code=node, node_name=label,
                    required_role=role, scope_type=scope_type[node], scope_id=scope_id[node],
                    assignee_user_id=assignee[node], status=task_status,
                    decision_comment=("同意，按学校采购流程执行。" if task_status == "APPROVED"
                                      else ("请补充安装场地与电力条件说明。" if task_status == "RETURNED" else None)),
                    decided_by=actors[idx] if when is not None else None,
                    decided_at=when,
                    version=0, create_time=submitted,
                    reassigned_from_user_id=None, reassign_reason=None, reassign_count=0)
            if idx == 0:
                first_task_id = task
            if idx == current_index and inst_status == "IN_REVIEW":
                current_task = task
            task += 1

        ctx.add("asset_approval_event",
                event_id=evt, instance_id=inst, task_id=None, action="SUBMIT",
                from_status="DRAFT", to_status="IN_REVIEW", actor_user_id=applicant_id,
                acting_user_id=applicant_id, principal_user_id=None, delegation_id=None,
                comment="提交购置申请", create_time=submitted)
        evt += 1
        for idx in decided_nodes:
            action = "RETURN" if (pid == 1003 and idx == 3) else "APPROVE"
            ctx.add("asset_approval_event",
                    event_id=evt, instance_id=inst, task_id=first_task_id + idx, action=action,
                    from_status="PENDING", to_status="RETURNED" if action == "RETURN" else "APPROVED",
                    actor_user_id=actors[idx], acting_user_id=actors[idx], principal_user_id=None,
                    delegation_id=None,
                    comment="同意，按学校采购流程执行。" if action == "APPROVE" else "退回补充材料",
                    create_time=row["node_times"][idx])
            evt += 1

        if current_task:
            for tbl, r in reversed(ctx.ops):
                if tbl == "asset_purchase" and r.get("purchase_id") == pid:
                    r["current_task_id"] = current_task
                    break

        if row["argument"]:
            chair = u("teacher09")
            members = [u("teacher10"), u("teacher13")]
            assert applicant_id not in [chair] + members
            arg_time = row["node_times"][nodes.index("ARGUMENT")]
            ctx.add("asset_purchase_argument",
                    argument_id=arg, purchase_id=pid, version_id=version, status="CONCLUDED",
                    conclusion="PASS",
                    opinion="设备为教学与公共平台必需，技术参数与预算匹配，建议按批准版本组织采购。",
                    chair_user_id=chair, concluded_by=chair, concluded_at=arg_time,
                    version=1, create_by="ai_are_schclerk",
                    create_time=arg_time - timedelta(days=1), update_by="ai_are_schclerk",
                    update_time=arg_time)
            for pos, (uid, role) in enumerate([(chair, "CHAIR"), (members[0], "MEMBER"),
                                               (members[1], "MEMBER")]):
                ctx.add("asset_argument_member",
                        member_id=argm, argument_id=arg, user_id=uid, member_role=role,
                        opinion="参数与预算合理，同意通过。" if role == "CHAIR"
                        else "同意，建议明确售后响应时限。",
                        opinion_at=arg_time - timedelta(hours=6 - pos),
                        create_time=arg_time - timedelta(days=1))
                argm += 1
            arg += 1

        bid["purchases"][pid] = dict(
            purchase_id=pid, code=row["code"], status=status, total=str(total),
            applicant=row["applicant"], lab=lab, line_ids=[ln["line_id"] for ln in row["lines"]],
            instance_id=inst, nodes=nodes, version_id=version)
        inst += 1
        version += 1

    # ---------------------------------------------------------------- 采购项目与合同
    procurement_plan = {
        1001: dict(status="COMPLETED", created=D(2026, 8, 17, 9, 0), assigned=D(2026, 8, 18, 10, 0),
                   contract_status="CLOSED", supplier=1, sign=DD(2026, 8, 22),
                   start=DD(2026, 8, 22), end=DD(2026, 10, 30),
                   contract_submit=D(2026, 8, 20, 10, 0), review=D(2026, 8, 21, 15, 0),
                   contract_created=D(2026, 8, 19, 9, 0)),
        1005: dict(status="ASSIGNED", created=D(2026, 11, 25, 9, 0), assigned=D(2026, 11, 26, 10, 0),
                   contract_status=None),
        1006: dict(status="CONTRACT_REVIEW", created=D(2026, 11, 25, 9, 30),
                   assigned=D(2026, 11, 26, 9, 0), contract_status="IN_REVIEW", supplier=2,
                   sign=DD(2026, 11, 28), start=DD(2026, 11, 28), end=DD(2026, 12, 31),
                   contract_submit=D(2026, 11, 27, 10, 0), review=None,
                   contract_created=D(2026, 11, 26, 9, 30)),
        1007: dict(status="ACTIVE", created=D(2026, 10, 6, 9, 0), assigned=D(2026, 10, 7, 9, 30),
                   contract_status="ACTIVE", supplier=1, sign=DD(2026, 10, 12),
                   start=DD(2026, 10, 12), end=DD(2026, 11, 30),
                   contract_submit=D(2026, 10, 9, 10, 0), review=D(2026, 10, 11, 16, 0),
                   contract_created=D(2026, 10, 8, 9, 0)),
    }
    ct_no = 1001
    for pid in sorted(procurement_plan):
        meta = procurement_plan[pid]
        p = bid["purchases"][pid]
        ctx.add("asset_procurement",
                procurement_id=proc_seq, procurement_code="CGXM2026-%04d" % pid,
                purchase_id=pid, purchase_version_id=p["version_id"], purchase_version_no=1,
                college_id=college1, lab_id=p["lab"], fund_project_id=fund_id,
                title=p["code"] + " 采购执行", total_amount=Decimal(p["total"]),
                executor_user_id=u("ai_are_procure"), assigned_by=u("ai_are_schclerk"),
                assigned_at=meta["assigned"], assign_reason="按专业对口指派采购经办",
                status=meta["status"], version=2,
                terminate_reason=None, terminated_by=None, terminated_at=None,
                create_by="ai_are_schclerk", create_time=meta["created"],
                update_by="ai_are_procure", update_time=meta["assigned"], del_flag="0")
        base_event = 50000 + (proc_seq - 2001) * 10
        ctx.add("asset_procurement_event",
                event_id=base_event + 1, procurement_id=proc_seq, business_type="PROCUREMENT",
                business_id=proc_seq, action="CREATE", from_status=None, to_status="CREATED",
                actor_user_id=u("ai_are_schclerk"), comment="由已批准购置申请建立采购项目",
                create_time=meta["created"])
        ctx.add("asset_procurement_event",
                event_id=base_event + 2, procurement_id=proc_seq, business_type="PROCUREMENT",
                business_id=proc_seq, action="ASSIGN", from_status="CREATED", to_status="ASSIGNED",
                actor_user_id=u("ai_are_schclerk"), comment="指派采购经办",
                create_time=meta["assigned"])
        bid["procurements"][pid] = dict(procurement_id=proc_seq, code="CGXM2026-%04d" % pid,
                                        status=meta["status"])

        if meta["contract_status"]:
            contract_id = contract_seq
            ctx.add("asset_contract",
                    contract_id=contract_id, procurement_id=proc_seq,
                    contract_no="HT2026-%04d" % ct_no, version_no=1, predecessor_id=None,
                    supplier_id=meta["supplier"], amount_total=Decimal(p["total"]),
                    status=meta["contract_status"], submitted_by=u("ai_are_procure"),
                    submitted_at=meta["contract_submit"], reviewer_user_id=u("ai_are_schappr"),
                    reviewed_by=u("ai_are_schappr") if meta["review"] else None,
                    reviewed_at=meta["review"],
                    review_comment="合同条款与批准需求一致，同意生效。" if meta["review"] else None,
                    sign_date=meta["sign"], start_date=meta["start"], end_date=meta["end"],
                    terms="到货验收合格后 30 日内支付；质保 3 年；未履行部分可依约终止。",
                    released_amount=money("0.00"), terminate_reason=None, terminated_by=None,
                    terminated_at=None, active_marker=1 if meta["contract_status"] == "ACTIVE" else None,
                    version=3, create_by="ai_are_procure", create_time=meta["contract_created"],
                    update_by="ai_are_schappr", update_time=meta["review"] or meta["contract_submit"])
            bid["contracts"][pid] = dict(contract_id=contract_id, code="HT2026-%04d" % ct_no,
                                         status=meta["contract_status"], amount=str(p["total"]))
            ct_no += 1
            for idx, ln in enumerate(plan[pid]["lines"], start=1):
                ctx.add("asset_contract_line",
                        line_id=contract_line_seq, contract_id=contract_id, line_no=idx,
                        purchase_line_id=ln["line_id"], item_name=ln["item"],
                        spec_requirement=ln["spec"], model=ln["model"], unit="台",
                        quantity=ln["qty"], unit_price=ln["price"], line_amount=ln["qty"] * ln["price"],
                        received_quantity=0, returned_quantity=0, accepted_quantity=0,
                        terminated_quantity=0, note=None, create_time=meta["contract_created"])
                ln["contract_line_id"] = contract_line_seq
                contract_line_seq += 1
            ctx.add("asset_procurement_event",
                    event_id=base_event + 3, procurement_id=proc_seq, business_type="CONTRACT",
                    business_id=contract_id, action="SUBMIT", from_status="DRAFT",
                    to_status="IN_REVIEW", actor_user_id=u("ai_are_procure"),
                    comment="合同提交独立复核", create_time=meta["contract_submit"])
            if meta["review"]:
                ctx.add("asset_procurement_event",
                        event_id=base_event + 4, procurement_id=proc_seq, business_type="CONTRACT",
                        business_id=contract_id, action="APPROVE", from_status="IN_REVIEW",
                        to_status="APPROVED", actor_user_id=u("ai_are_schappr"),
                        comment="独立复核通过，合同生效", create_time=meta["review"])
        proc_seq += 1
        contract_seq += 1

    # ---------------------------------------------------------------- 到货与实物单元
    receipt_plan = [
        (1001, 3001, DD(2026, 9, 5), 2, [3101, 3102]),
        (1001, 3002, DD(2026, 9, 20), 1, [3103]),
        (1007, 3003, DD(2026, 10, 15), 3, [3104, 3105, 3106]),
    ]
    unit_meta: dict[int, dict] = {}
    serial_seq = 0
    for pid, rid, rdate, qty, units in receipt_plan:
        contract = bid["contracts"][pid]
        cid = contract["contract_id"]
        contract_line_id = plan[pid]["lines"][0]["contract_line_id"]
        ctx.add("asset_receipt",
                receipt_id=rid, receipt_code="DH2026-%04d" % (3000 + rid - 3000),
                procurement_id=bid["procurements"][pid]["procurement_id"], contract_id=cid,
                contract_line_id=contract_line_id, received_at=rdate,
                received_by=u("ai_are_procure"), delivery_no="SH-%04d" % (rid - 2900),
                quantity=qty, remark="供应商送货到实验室，开箱清点",
                status="CLOSED", version=1, create_by="ai_are_procure",
                create_time=D(rdate.year, rdate.month, rdate.day, 10, 0),
                update_time=D(rdate.year, rdate.month, rdate.day, 16, 0))
        bid["receipts"][rid] = dict(receipt_id=rid, code="DH2026-%04d" % (3000 + rid - 3000),
                                    units=units)
        for seq, uid in enumerate(units, start=1):
            serial_seq += 1
            serial = "SN%s%04d" % (rdate.strftime("%y%m%d"), serial_seq)
            unit_meta[uid] = dict(unit_id=uid, serial=serial, model=plan[pid]["lines"][0]["model"],
                                  price=plan[pid]["lines"][0]["price"], purchase=pid,
                                  contract_line_id=contract_line_id, receipt_id=rid)
            ctx.add("asset_receipt_unit",
                    unit_id=uid, receipt_id=rid,
                    procurement_id=bid["procurements"][pid]["procurement_id"], contract_id=cid,
                    contract_line_id=contract_line_id, seq_no=seq, serial_no=serial,
                    model=plan[pid]["lines"][0]["model"],
                    unit_price=plan[pid]["lines"][0]["price"], status="ACCEPTED",
                    replacement_of_unit_id=None, returned_at=None, supplier_return_ref=None,
                    acceptance_id=None, status_remark="验收合格，进入建账",
                    version=1, create_by="ai_are_procure",
                    create_time=D(rdate.year, rdate.month, rdate.day, 10, 30),
                    update_time=D(rdate.year, rdate.month, rdate.day, 16, 0))

    # 合同行累计：只对真正有到货的合同回填（P1006 还未到货）
    for tbl, row in ctx.ops:
        if tbl == "asset_contract_line" and row["contract_id"] in (
                bid["contracts"][1001]["contract_id"], bid["contracts"][1007]["contract_id"]):
            row["received_quantity"] = row["quantity"]
            row["accepted_quantity"] = row["quantity"]

    # ---------------------------------------------------------------- 验收（逐台、逐轮）
    acc_plan = [
        (3101, 4001, 1, "PASSED", DD(2026, 9, 8), None),
        (3102, 4002, 1, "FAILED", DD(2026, 9, 9),
         "功能检查不通过：开机自检报 CH2 垂直通道偏移超差，要求供应商整改后复验。"),
        (3102, 4003, 2, "PASSED", DD(2026, 9, 18), None),
        (3103, 4004, 1, "PASSED", DD(2026, 9, 23), None),
        (3104, 4005, 1, "PASSED", DD(2026, 10, 18), None),
        (3105, 4006, 1, "PASSED", DD(2026, 10, 18), None),
        (3106, 4007, 1, "PASSED", DD(2026, 10, 18), None),
    ]
    acc_map: dict[int, dict] = {}
    for unit, aid, rnd, result, adate, issue in acc_plan:
        um = unit_meta[unit]
        pid = um["purchase"]
        lab = plan[pid]["lab"]
        reviewer = m.manager_of(lab)
        ctx.add("asset_device_acceptance",
                acceptance_id=aid, device_id=None, source_unit_id=unit,
                contract_id=bid["contracts"][pid]["contract_id"],
                contract_line_id=um["contract_line_id"], round_no=rnd,
                reviewer_user_id=reviewer,
                assigned_by=u("ai_are_clerk101"),
                assigned_at=D(adate.year, adate.month, adate.day, 8, 30),
                conclusion="PASS" if result == "PASSED" else "FAIL", concluded_by=reviewer,
                concluded_at=D(adate.year, adate.month, adate.day, 16, 0), version=1,
                acceptance_code="YS2026-%04d" % aid, acceptance_status=result,
                arrival_date=DD(2026, 9, 5) if pid == 1001 else DD(2026, 10, 15),
                accepted_by=reviewer, accepted_at=D(adate.year, adate.month, adate.day, 16, 0),
                result="合格" if result == "PASSED" else "不通过",
                issue_description=issue, create_by="ai_are_clerk101",
                create_time=D(adate.year, adate.month, adate.day, 8, 30),
                update_by="ai_are_clerk101", update_time=D(adate.year, adate.month, adate.day, 16, 0),
                remark=None, del_flag="0", asset_code=None,
                device_name=plan[pid]["lines"][0]["item"],
                category_id=plan[pid]["lines"][0]["category"], lab_id=lab, location=None,
                purchase_price=um["price"], model=um["model"], serial_no=um["serial"],
                manufacturer="示范精密仪器有限公司")
        acc_map[aid] = dict(acceptance_id=aid, unit=unit, round=rnd, result=result)
        members = [reviewer, u("technician01"), u("technician02")]
        for pos, member in enumerate(members):
            # member_id/opinion_id 先占位 0，循环结束后由 _renumber_acceptance_children 统一编号
            ctx.add("asset_acceptance_member",
                    member_id=0, acceptance_id=aid, user_id=member,
                    member_role="REVIEWER" if pos == 0 else "MEMBER",
                    assigned_by=u("ai_are_clerk101"),
                    assigned_at=D(adate.year, adate.month, adate.day, 8, 30),
                    create_time=D(adate.year, adate.month, adate.day, 8, 30))
        for pos, item_code in enumerate(
                ("INSTALLATION", "TECH_DOC", "ACCESSORY", "FUNCTION", "SAFETY")):
            failed = result == "FAILED" and item_code == "FUNCTION"
            ctx.add("asset_acceptance_opinion",
                    opinion_id=0, acceptance_id=aid, user_id=members[pos % 3],
                    round_no=rnd, item_code=item_code, result="FAIL" if failed else "PASS",
                    remark="垂直通道偏移超差，待供应商整改" if failed else "符合合同要求",
                    create_time=D(adate.year, adate.month, adate.day, 10, 5 * pos))
        for tbl, row in ctx.ops:
            if tbl == "asset_receipt_unit" and row["unit_id"] == unit:
                row["acceptance_id"] = aid

    # 上面 member/opinion 的 ID 在循环外统一重编号，避免在嵌套里维护易错的计数器
    _renumber_acceptance_children(ctx)

    # ---------------------------------------------------------------- 候选、建账、资产、保管、财务
    reg_plan = {
        3101: dict(reg=5101, status="CONFIRMED", keeper="teacher09", device=8001, code="JY2026-1001"),
        3102: dict(reg=5102, status="CONFIRMED", keeper="teacher18", device=8002, code="JY2026-1002"),
        3103: dict(reg=5103, status="CONFIRMED", keeper="teacher20", device=8003, code="JY2026-1003"),
        3104: dict(reg=5104, status="SUBMITTED", keeper=None, device=None, code=None),
        3105: dict(reg=5105, status="CONFIRMED", keeper="teacher10", device=8004, code="JY2026-1004"),
        3106: dict(reg=None, status=None, keeper=None, device=None, code=None),
    }
    candidate_id, reg_id, rege = CAND, REG, REGE
    cust_id, custh, fin_id = CUST, CUSTH, FIN

    for unit in (3101, 3102, 3103, 3104, 3105, 3106):
        um = unit_meta[unit]
        pid = um["purchase"]
        lab = plan[pid]["lab"]
        passes = [a for a in acc_map.values() if a["unit"] == unit and a["result"] == "PASSED"]
        latest_acc = passes[-1]["acceptance_id"]
        rp = reg_plan[unit]
        ctx.add("asset_registration_candidate",
                candidate_id=candidate_id, unit_id=unit, acceptance_id=latest_acc,
                procurement_id=bid["procurements"][pid]["procurement_id"],
                contract_id=bid["contracts"][pid]["contract_id"],
                contract_line_id=um["contract_line_id"], college_id=college1, lab_id=lab,
                item_name=plan[pid]["lines"][0]["item"],
                spec_requirement=plan[pid]["lines"][0]["spec"],
                model=um["model"], serial_no=um["serial"], unit_price=um["price"],
                amount=um["price"],
                status="REGISTERED" if rp["status"] == "CONFIRMED" else "PENDING",
                device_id=rp["device"], create_by="ai_are_clerk101",
                create_time=D(2026, 9, 26, 9, 0) if pid == 1001 else D(2026, 10, 18, 17, 0),
                update_by="ai_are_clerk101",
                update_time=D(2026, 9, 26, 9, 0) if pid == 1001 else D(2026, 10, 23, 15, 0))
        bid["candidates"][unit] = candidate_id

        if rp["reg"]:
            keeper = u(rp["keeper"]) if rp["keeper"] else None
            if rp["status"] == "CONFIRMED":
                submit_time = (D(2026, 9, 11, 9, 0) if unit == 3101 else
                               D(2026, 9, 19, 9, 0) if unit == 3102 else
                               D(2026, 9, 24, 9, 0) if unit == 3103 else D(2026, 10, 21, 9, 0))
                confirm_time = (D(2026, 9, 12, 15, 0) if unit == 3101 else
                                D(2026, 9, 22, 15, 0) if unit == 3102 else
                                D(2026, 9, 25, 15, 0) if unit == 3103 else D(2026, 10, 23, 15, 0))
            else:
                submit_time, confirm_time = D(2026, 10, 21, 9, 0), None
            location = "A%d-0%d 台位" % (lab, unit - 3100)
            ctx.add("asset_registration",
                    registration_id=rp["reg"],
                    registration_code="JZ2026-%04d" % (1000 + rp["reg"] - 5100),
                    candidate_id=candidate_id, unit_id=unit, candidate_amount=um["price"],
                    acceptance_id=latest_acc,
                    procurement_id=bid["procurements"][pid]["procurement_id"],
                    contract_id=bid["contracts"][pid]["contract_id"],
                    contract_line_id=um["contract_line_id"], purchase_id=pid,
                    purchase_version_id=PV + (pid - 1001), purchase_version_no=1,
                    college_id=college1, department_id=m.dept_of_lab(lab), lab_id=lab,
                    fund_project_id=fund_id, item_name=plan[pid]["lines"][0]["item"],
                    category_id=plan[pid]["lines"][0]["category"], model=um["model"],
                    serial_no=um["serial"], manufacturer="示范精密仪器有限公司",
                    supplier_id=1, supplier_name="示范精密仪器有限公司",
                    location=location, keeper_user_id=keeper,
                    purchase_date=DD(2026, 9, 5) if pid == 1001 else DD(2026, 10, 15),
                    warranty_until=DD(2029, 9, 5) if pid == 1001 else DD(2029, 10, 15),
                    base_amount=um["price"], extra_amount=money("0.00"), extra_reason=None,
                    amount=um["price"],
                    accessory_note="电源线 1、说明书 1、原厂探头 2、USB 数据线 1",
                    accessory_json='[{"name":"电源线","quantity":1},{"name":"原厂探头","quantity":2}]',
                    status=rp["status"], version=2, asset_code=rp["code"], device_id=rp["device"],
                    submitted_by=u("ai_are_clerk101"), submitted_at=submit_time,
                    returned_by=None, returned_at=None, return_reason=None,
                    confirmed_by=u("ai_are_schclerk") if rp["status"] == "CONFIRMED" else None,
                    confirmed_at=confirm_time, create_by="ai_are_clerk101",
                    create_time=submit_time - timedelta(days=1),
                    update_by="ai_are_schclerk" if rp["status"] == "CONFIRMED" else "ai_are_clerk101",
                    update_time=confirm_time or submit_time, del_flag="0")
            bid["registrations"][unit] = dict(registration_id=rp["reg"], status=rp["status"],
                                              code="JZ2026-%04d" % (1000 + rp["reg"] - 5100))
            ctx.add("asset_registration_event",
                    event_id=rege, registration_id=rp["reg"], action="SUBMIT",
                    from_status="DRAFT", to_status="SUBMITTED", actor_user_id=u("ai_are_clerk101"),
                    actor_name="学院资产管理员（信息）", amount_before=um["price"],
                    amount_after=um["price"], keeper_before=None, keeper_after=keeper,
                    field_summary="提交建账复核", comment=None, create_time=submit_time)
            rege += 1

            if rp["status"] == "CONFIRMED":
                ctx.add("asset_registration_event",
                        event_id=rege, registration_id=rp["reg"], action="CONFIRM",
                        from_status="SUBMITTED", to_status="CONFIRMED",
                        actor_user_id=u("ai_are_schclerk"), actor_name="学校资产经办",
                        amount_before=um["price"], amount_after=um["price"],
                        keeper_before=keeper, keeper_after=keeper,
                        field_summary="复核生效并生成资产", comment=None, create_time=confirm_time)
                rege += 1

                custody_status = "PENDING" if unit == 3105 else "RECEIVED"
                ctx.add("asset_device",
                        device_id=rp["device"], asset_code=rp["code"],
                        device_name=plan[pid]["lines"][0]["item"],
                        category_id=plan[pid]["lines"][0]["category"], model=um["model"],
                        serial_no=um["serial"], lab_id=lab, department_id=m.dept_of_lab(lab),
                        keeper_user_id=keeper, location=location,
                        purchase_date=DD(2026, 9, 5) if pid == 1001 else DD(2026, 10, 15),
                        purchase_price=um["price"],
                        device_status="IN_STOCK" if custody_status == "PENDING" else "IN_USE",
                        source_type="PURCHASE", source_unit_id=unit, source_acceptance_id=latest_acc,
                        source_procurement_id=bid["procurements"][pid]["procurement_id"],
                        source_contract_id=bid["contracts"][pid]["contract_id"],
                        source_purchase_id=pid, purchase_version_id=PV + (pid - 1001),
                        registration_id=rp["reg"], lifecycle_status="REGISTERED",
                        service_status="READY", custody_status=custody_status, open_scope="LAB",
                        open_scope_note="实验室成员开放（默认策略）",
                        calibration_required=0, calibration_valid_until=None, version=2,
                        status_reason=("建账完成，初始保管已确认" if custody_status == "RECEIVED"
                                       else "建账完成，待保管人接收"),
                        manufacturer="示范精密仪器有限公司",
                        warranty_until=DD(2029, 9, 5) if pid == 1001 else DD(2029, 10, 15),
                        remark=None, create_by="ai_are_schclerk", create_time=confirm_time,
                        update_by="ai_are_schclerk", update_time=confirm_time, del_flag="0")
                ctx.add_device(dict(device_id=rp["device"], asset_code=rp["code"],
                                    name=plan[pid]["lines"][0]["item"], model=um["model"],
                                    category=plan[pid]["lines"][0]["category"], lab=lab, keeper=keeper,
                                    location=location, source="PURCHASE",
                                    purchase_date=str(DD(2026, 9, 5) if pid == 1001 else DD(2026, 10, 15)),
                                    price=str(um["price"]), manufacturer="示范精密仪器有限公司",
                                    lifecycle="REGISTERED", service="READY", custody=custody_status))
                bid["devices"][unit] = rp["device"]

                init_at = confirm_time + timedelta(days=1)
                hand_at = init_at + timedelta(days=1)
                recv_at = hand_at + timedelta(days=1) if custody_status == "RECEIVED" else None
                final_status = "COMPLETED" if custody_status == "RECEIVED" else "HANDOVER_PENDING"
                ctx.add("asset_custody_change",
                        change_id=cust_id,
                        change_code="BG2026-%04d" % (15000 + cust_id - CUST + 1),
                        device_id=rp["device"], registration_id=rp["reg"],
                        change_type="INITIAL", from_lab_id=None, to_lab_id=lab,
                        from_location=None, to_location=location, from_keeper_user_id=None,
                        to_keeper_user_id=keeper, reason="建账后初始保管交接",
                        status=final_status, version=4,
                        initiated_by=u("ai_are_clerk101"), initiated_at=init_at,
                        submitted_by=u("ai_are_clerk101"), submitted_at=init_at,
                        approved_by=None, approved_at=None, handover_by=m.manager_of(lab),
                        handover_at=hand_at, handover_note="设备外观完好，附件清点齐全",
                        received_by=keeper if final_status == "COMPLETED" else None,
                        received_at=recv_at, reject_reason=None, rejected_by=None,
                        rejected_at=None, corrected_from_id=None,
                        active_marker=1 if final_status != "COMPLETED" else None,
                        create_by="ai_are_clerk101", create_time=init_at,
                        update_by="ai_are_clerk101", update_time=recv_at or hand_at)
                bid["custody"][rp["device"]] = cust_id
                if final_status == "COMPLETED":
                    ctx.add("asset_device_custody",
                            custody_id=custh, device_id=rp["device"], from_lab_id=None,
                            to_lab_id=lab, from_location=None, to_location=location,
                            from_keeper_user_id=None, to_keeper_user_id=keeper,
                            source_type="CUSTODY_CHANGE", source_id=cust_id,
                            source_code="BG2026-%04d" % (15000 + cust_id - CUST + 1),
                            change_reason="建账后初始保管交接",
                            changed_by=m.manager_of(lab), changed_at=recv_at,
                            remark="本人确认接收")
                    custh += 1
                cust_id += 1

                occurred = confirm_time.date() + timedelta(days=1)
                ctx.add("asset_finance_record",
                        record_id=fin_id, record_code="CW2026-%04d" % (6000 + fin_id - 6000),
                        record_kind="ASSET_POSTING", registration_id=rp["reg"],
                        device_id=rp["device"], disposal_id=None,
                        procurement_id=bid["procurements"][pid]["procurement_id"],
                        contract_id=bid["contracts"][pid]["contract_id"],
                        fund_project_id=fund_id, amount=um["price"], occurred_at=occurred,
                        external_ref="PZ-%s-%03d" % (occurred.strftime("%Y%m%d"), fin_id - 6000),
                        evidence_note="资产入账凭证（演示）", status="CONFIRMED",
                        prepared_by=u("ai_are_finance"),
                        prepared_at=D(occurred.year, occurred.month, occurred.day, 10, 0),
                        confirmed_by=u("ai_are_finance"),
                        confirmed_at=D(occurred.year, occurred.month, occurred.day, 15, 0),
                        confirm_comment="凭证与资产价值一致", version=1,
                        create_by="ai_are_finance",
                        create_time=D(occurred.year, occurred.month, occurred.day, 10, 0),
                        update_by="ai_are_finance",
                        update_time=D(occurred.year, occurred.month, occurred.day, 15, 0))
                bid["finance"][rp["device"]] = fin_id
                fin_id += 1

        candidate_id += 1
        reg_id += 1

    # P1001 合同级预付款与待确认尾款
    ctx.add("asset_finance_record",
            record_id=fin_id, record_code="CW2026-6101", record_kind="PREPAYMENT",
            registration_id=None, device_id=None, disposal_id=None,
            procurement_id=bid["procurements"][1001]["procurement_id"],
            contract_id=bid["contracts"][1001]["contract_id"], fund_project_id=fund_id,
            amount=money("36000.00"), occurred_at=DD(2026, 8, 25),
            external_ref="PZ-20260825-101", evidence_note="合同预付款 30%（演示凭证）",
            status="CONFIRMED", prepared_by=u("ai_are_finance"),
            prepared_at=D(2026, 8, 25, 10, 0), confirmed_by=u("ai_are_finance"),
            confirmed_at=D(2026, 8, 25, 16, 0), confirm_comment="预付款比例与合同一致",
            version=1, create_by="ai_are_finance", create_time=D(2026, 8, 25, 10, 0),
            update_by="ai_are_finance", update_time=D(2026, 8, 25, 16, 0))
    fin_id += 1
    ctx.add("asset_finance_record",
            record_id=fin_id, record_code="CW2026-6102", record_kind="PAYMENT",
            registration_id=None, device_id=None, disposal_id=None,
            procurement_id=bid["procurements"][1001]["procurement_id"],
            contract_id=bid["contracts"][1001]["contract_id"], fund_project_id=fund_id,
            amount=money("84000.00"), occurred_at=DD(2026, 10, 20),
            external_ref="PZ-20261020-102", evidence_note="验收合格后尾款（待财务确认）",
            status="PENDING", prepared_by=u("ai_are_finance"),
            prepared_at=D(2026, 10, 20, 10, 0), confirmed_by=None, confirmed_at=None,
            confirm_comment=None, version=0, create_by="ai_are_finance",
            create_time=D(2026, 10, 20, 10, 0), update_by="ai_are_finance",
            update_time=D(2026, 10, 20, 10, 0))
    fin_id += 1

    # ---------------------------------------------------------------- 经费预占（绝对口径）
    reserved_plan = {
        1001: (7001, "COMMITTED", money("120000.00")),
        1004: (7002, "RESERVED", money("25000.00")),
        1005: (7003, "RESERVED", money("99999.99")),
        1006: (7004, "RESERVED", money("100000.00")),
        1007: (7005, "COMMITTED", money("60000.00")),
    }
    for pid, (rid, status, amount) in reserved_plan.items():
        created = (D(2026, 8, 14, 10, 0) if pid == 1001 else
                   D(2026, 11, 12, 11, 0) if pid == 1004 else
                   D(2026, 11, 24, 16, 0) if pid == 1005 else
                   D(2026, 11, 24, 10, 0) if pid == 1006 else D(2026, 10, 5, 15, 0))
        updated = (D(2026, 8, 21, 15, 0) if pid == 1001 else
                   D(2026, 10, 11, 16, 0) if pid == 1007 else created)
        ctx.add("asset_fund_reservation",
                reservation_id=rid, project_id=fund_id, purchase_id=pid,
                version_id=PV + (pid - 1001), amount=amount,
                committed_amount=amount if status == "COMMITTED" else money("0.00"),
                released_amount=money("0.00"), status=status, released_reason=None,
                create_by="ai_are_schclerk", create_time=created,
                update_by="ai_are_schclerk", update_time=updated)
        bid["reservations"][pid] = rid

    # ---------------------------------------------------------------- 场景登记
    ctx.scenario("A01", "购置→采购→分批到货→三台单元（2 合格 1 失败复验）→建账→保管→READY/IN_USE",
                 purchase="CG2026-1001", contract="HT2026-1001",
                 receipt="DH2026-3001/DH2026-3002", acceptance="YS2026-4001..4004",
                 registration="JZ2026-1001..1003", device="JY2026-1001/JY2026-1002/JY2026-1003")
    ctx.scenario("A02", "购置在学院审批中（PENDING 任务指派 ai_are_appr101）",
                 purchase="CG2026-1002", applicant="teacher10")
    ctx.scenario("A03", "购置被学院退回待申请人修订", purchase="CG2026-1003", applicant="teacher10")
    ctx.scenario("A04", "已批准待指派采购", purchase="CG2026-1004")
    ctx.scenario("A05", "金额边界：99999.99 不触发论证/校级；100000.00 触发",
                 purchase="CG2026-1005 / CG2026-1006")
    ctx.scenario("A06", "合同已提交待独立复核", purchase="CG2026-1006", contract="HT2026-1002",
                 procurement="CGXM2026-1006")
    ctx.scenario("A07", "建账单 SUBMITTED 待学校资产经办确认", registration="JZ2026-1004",
                 unit=3104)
    ctx.scenario("A08", "保管已交出待保管人本人接收", registration="JZ2026-1005",
                 device="JY2026-1004")
    ctx.ref("purchase", "main", "CG2026-1001")
    ctx.ref("contract", "main", "HT2026-1001")
    ctx.ref("receipt", "main", "DH2026-3001")
    ctx.ref("registration", "main", "JZ2026-1001")
    ctx.ref("device", "main", "JY2026-1001")
    bid["finance_ids"] = fin_id
    return bid


def _renumber_acceptance_children(ctx: Context) -> None:
    """验收成员/检查项的 ID 段：4101+ / 4201+，按槽位顺序重编号（确保唯一且确定）。"""
    member_id, opinion_id = 4101, 4201
    for table, row in ctx.ops:
        if table == "asset_acceptance_member":
            row["member_id"] = member_id
            member_id += 1
        elif table == "asset_acceptance_opinion":
            row["opinion_id"] = opinion_id
            opinion_id += 1

