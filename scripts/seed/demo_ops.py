"""P12 演示数据集 —— 日常运行、流转、退出与安全。

覆盖 task-3 场景 ⑨—⑯（预约/借用/维修保养校准/调拨/盘点/处置/安全），每个状态都能在
`implementation-plan.md` 的 P5—P10 状态机里找到出处，且**同一设备不会同时处于互斥状态**：

```text
预约 asset_device_reservation : SUBMITTED/APPROVED/COMPLETED/REJECTED/CANCELLED
借用 asset_loan               : SUBMITTED/APPROVED/HANDOVER_PENDING/BORROWED/RETURN_PENDING
                                /RETURNED/RETURN_EXCEPTION/CLOSED_LOSS/REJECTED/CANCELLED
占用 asset_device_occupancy   : ACTIVE/RELEASED；release_seq=0 才有效
维修 asset_maintenance_order   : PENDING/ASSIGNED/WAIT_ACCEPTANCE/COMPLETED
保养 asset_maintenance_task    : ASSIGNED/WAIT_REVIEW/COMPLETED
校准 asset_calibration_record  : SUBMITTED/APPROVED/REWORK
调拨 asset_device_transfer     : IN_REVIEW/APPROVED/RETURN_PENDING/COMPLETED
盘点 asset_inventory_task      : DRAFT/IN_PROGRESS/COMPLETED
差异 asset_inventory_discrepancy: RESOLVING/RESOLVED
处置 asset_disposal            : APPROVED/LOSS_CONFIRMED/WRITTEN_OFF
安全 asset_safety_check/issue   : PLANNED/SUBMITTED；OPEN/ASSIGNED/WAIT_RECHECK/CLOSED
```

占用是唯一真相：每条占用都带 `source_type/source_id`，状态与来源单据严格对应；
逾期借用的 `plan_end` 已过但仍 `ACTIVE`（不自动释放）；审批通过的调拨在**交出前**不建占用。
"""

from __future__ import annotations

from datetime import timedelta

from demo_core import Context, DD, D, money
from demo_files import inventory_evidence, safety_photo

OCC = 9001
RES = 10001
LOAN = 11001
HAND = 11101
INSP = 11201
EXT = 11301
MO = 12001
MREC = 12101
MBUD = 12201
MPLAN = 12301
MTASK = 12401
MREV = 12501
MEXE = 12601
CALP = 13001
CALR = 13101
TR = 14001
INV = 16001
ITEM = 16101
DRIFT = 16201
DISC = 16301
LOSS = 16401
IEV = 16501
IEVID = 16601
DSP = 17001
DEVT = 17101
DHO = 17201
CHK = 18001
ISSUE = 18101
ATT = 18201
SEV = 18301
IMP = 18401
TI = 23301
TT = 23401
TE = 23501
DTI = 23305
DTT = 23601
DTE = 23701
USE = 25001
UEV = 24001
HOLD = 26001


def scope_of(lab: int) -> str:
    return "UNIVERSITY" if lab in (3, 10, 11, 12) else ("LAB" if lab in (1, 4, 14, 15, 16) else "COLLEGE")


def build(ctx: Context) -> dict:
    occ = _Occupancy(ctx, OCC)
    counters = {"use_events": 0}
    _reservations_and_loans(ctx, occ, counters)
    _maintenance(ctx, occ)
    _transfers(ctx, occ)
    _inventory(ctx)
    _disposals(ctx)
    _safety(ctx)
    _holds(ctx)
    return {"occupancy": occ.count, "useEvents": counters["use_events"]}


class _Occupancy:
    def __init__(self, ctx: Context, start: int):
        self.ctx = ctx
        self.next = start
        self.count = 0

    def add(self, device_id, source_type, source_id, source_code, *, status="ACTIVE",
            physical=0, plan_start=None, plan_end=None, actual_start=None, actual_end=None,
            holder=None, released_at=None, release_reason=None):
        oid = self.next
        self.next += 1
        self.count += 1
        self.ctx.add("asset_device_occupancy",
                     occupancy_id=oid, device_id=device_id, source_type=source_type,
                     source_id=source_id, source_code=source_code,
                     plan_start=plan_start, plan_end=plan_end,
                     actual_start=actual_start, actual_end=actual_end, physical=physical,
                     occupancy_status=status, release_seq=oid if status == "RELEASED" else 0,
                     holder_user_id=holder, released_at=released_at,
                     release_reason=release_reason, version=1,
                     create_by="demo-ops", create_time=plan_start or actual_start or D(2026, 11, 1, 9, 0),
                     update_by="demo-ops",
                     update_time=released_at or plan_start or actual_start or D(2026, 11, 1, 9, 0))
        return oid


def _event(ctx, counters, biz_type, biz_id, action, frm, to, actor, when, comment=None):
    eid = UEV + counters["use_events"]
    counters["use_events"] += 1
    ctx.add("asset_use_event",
            event_id=eid, biz_type=biz_type, biz_id=biz_id, action=action,
            from_status=frm, to_status=to, actor_user_id=actor, actor_name=None,
            comment=comment, create_time=when)


# --------------------------------------------------------------------------- 预约 / 借用 / 使用


def _reservations_and_loans(ctx: Context, occ: _Occupancy, counters: dict) -> None:
    m = ctx.master
    u = m.u

    res_plan = [
        # rid, device, applicant, start, end, status, reviewed_at, actual_end, remark
        (10001, 8023, "student01", D(2026, 12, 6, 9, 0), D(2026, 12, 6, 11, 0), "SUBMITTED", None, None,
         "待实验室负责人审批"),
        (10002, 8024, "student03", D(2026, 12, 5, 9, 0), D(2026, 12, 5, 11, 0), "APPROVED",
         D(2026, 11, 28, 10, 0), None, "学院共享设备，按时段预约"),
        (10003, 8024, "student04", D(2026, 12, 5, 11, 0), D(2026, 12, 5, 13, 0), "APPROVED",
         D(2026, 11, 28, 10, 5), None, "紧接上一时段，验证半开区间不冲突"),
        (10004, 8024, "student05", D(2026, 12, 5, 10, 0), D(2026, 12, 5, 12, 0), "REJECTED",
         D(2026, 11, 29, 9, 0), None, "与已批准预约时段重叠，驳回"),
        (10005, 8025, "student01", D(2026, 11, 20, 9, 0), D(2026, 11, 20, 11, 0), "COMPLETED",
         D(2026, 11, 18, 9, 0), D(2026, 11, 20, 10, 50), "已完成并登记实际使用"),
        (10006, 8026, "student06", D(2026, 12, 10, 14, 0), D(2026, 12, 10, 16, 0), "CANCELLED",
         None, None, "申请人取消（课程调整）"),
        (10007, 8028, "student07", D(2026, 12, 9, 9, 0), D(2026, 12, 9, 11, 0), "APPROVED",
         D(2026, 11, 26, 9, 0), None, "安全检查暂停前已批准；安全影响记录引用此预约"),
    ]
    res_occ = {}
    for rid, dev, who, start, end, status, reviewed_at, actual_end, remark in res_plan:
        lab = ctx.device(dev)["lab"]
        created = start - timedelta(days=4)
        ctx.add("asset_device_reservation",
                reservation_id=rid, reservation_code="YY2026-%04d" % (rid - 10000),
                device_id=dev, applicant_user_id=u(who),
                applicant_department_id=m.dept_of_lab(lab),
                purpose="科研/教学使用：%s" % ("共享设备时段预约" if lab == 3 else "实验室常规测试"),
                start_time=start, end_time=end, reservation_status=status, version=2,
                open_scope_snapshot=scope_of(lab),
                qualification_note="实验室成员/学院归属校验通过",
                reviewer_user_id=m.manager_of(lab) if reviewed_at else None,
                reviewed_at=reviewed_at,
                review_remark=("同意" if status in ("APPROVED", "COMPLETED")
                               else "时段冲突" if status == "REJECTED" else None),
                actual_start_time=start if status == "COMPLETED" else None,
                actual_end_time=actual_end, completed_at=actual_end,
                cancelled_at=D(2026, 11, 30, 9, 0) if status == "CANCELLED" else None,
                cancel_reason="课程调整" if status == "CANCELLED" else None,
                completed_by=u(who) if status == "COMPLETED" else None,
                create_by=who, create_time=created, update_by=who,
                update_time=actual_end or reviewed_at or created, remark=remark, del_flag="0")
        _event(ctx, counters, "RESERVATION", rid, "SUBMIT", None, "SUBMITTED", u(who), created)
        if status in ("APPROVED", "COMPLETED"):
            _event(ctx, counters, "RESERVATION", rid, "APPROVE", "SUBMITTED", "APPROVED",
                   m.manager_of(lab), reviewed_at)
        if status == "REJECTED":
            _event(ctx, counters, "RESERVATION", rid, "REJECT", "SUBMITTED", "REJECTED",
                   m.manager_of(lab), reviewed_at, "时段重叠")
        if status == "CANCELLED":
            _event(ctx, counters, "RESERVATION", rid, "CANCEL", "SUBMITTED", "CANCELLED",
                   u(who), D(2026, 11, 30, 9, 0))
        if status == "COMPLETED":
            _event(ctx, counters, "RESERVATION", rid, "COMPLETE", "APPROVED", "COMPLETED",
                   u(who), actual_end)
        if status in ("APPROVED", "COMPLETED"):
            res_occ[rid] = occ.add(
                dev, "RESERVATION", rid, "YY2026-%04d" % (rid - 10000),
                status="RELEASED" if status == "COMPLETED" else "ACTIVE", physical=0,
                plan_start=start, plan_end=end, holder=u(who) if status == "COMPLETED" else None,
                released_at=actual_end if status == "COMPLETED" else None,
                release_reason="使用完成" if status == "COMPLETED" else None)

    # 使用记录
    ctx.add("asset_usage_record",
            usage_id=25001, usage_code="SY2026-0001", device_id=8025, reservation_id=10005,
            operator_user_id=u("student01"), operator_department_id=m.dept_of_lab(3),
            purpose="信号发生器输出谐波测试",
            start_time=D(2026, 11, 20, 9, 5), end_time=D(2026, 11, 20, 10, 50),
            status="COMPLETED", open_scope_snapshot="UNIVERSITY", qualification_note="实验室成员",
            check_note="开机自检通过，接地良好", end_note="正常结束",
            occupancy_id=res_occ[10005], version=2, create_by="student01",
            create_time=D(2026, 11, 20, 9, 5), update_by="student01",
            update_time=D(2026, 11, 20, 10, 50))
    _event(ctx, counters, "USAGE", 25001, "START", None, "IN_PROGRESS", u("student01"),
           D(2026, 11, 20, 9, 5))
    _event(ctx, counters, "USAGE", 25001, "END", "IN_PROGRESS", "COMPLETED", u("student01"),
           D(2026, 11, 20, 10, 50))
    occ_usage2 = occ.add(8029, "USAGE", 25002, "SY2026-0002", status="ACTIVE", physical=1,
                         actual_start=D(2026, 12, 1, 8, 30), holder=u("student07"))
    ctx.add("asset_usage_record",
            usage_id=25002, usage_code="SY2026-0002", device_id=8029, reservation_id=None,
            operator_user_id=u("student07"), operator_department_id=m.dept_of_lab(4),
            purpose="GPU 训练任务（无预约日常使用）", start_time=D(2026, 12, 1, 8, 30),
            end_time=None, status="IN_PROGRESS", open_scope_snapshot="LAB",
            qualification_note="实验室成员", check_note="显存与温度自检正常", end_note=None,
            occupancy_id=occ_usage2, version=1, create_by="student07",
            create_time=D(2026, 12, 1, 8, 30), update_by="student07",
            update_time=D(2026, 12, 1, 8, 30))
    _event(ctx, counters, "USAGE", 25002, "START", None, "IN_PROGRESS", u("student07"),
           D(2026, 12, 1, 8, 30))

    # ------------------------------------------------------------ 借用 12 条
    loan_plan = [
        # lid, device, borrower, borrow, due, status, approved_at, handover_at, receive_at,
        # return_req, return_received, actual_return, remark
        (11001, 8017, "student01", D(2026, 11, 28, 9, 0), D(2026, 12, 7, 18, 0), "SUBMITTED",
         None, None, None, None, None, None, "待实验室负责人审批"),
        (11002, 8016, "student02", D(2026, 11, 30, 9, 0), D(2026, 12, 7, 18, 0), "APPROVED",
         D(2026, 11, 30, 10, 0), None, None, None, None, None, "已批准，待经办交出"),
        (11003, 8012, "student03", D(2026, 11, 28, 9, 0), D(2026, 12, 12, 18, 0), "HANDOVER_PENDING",
         D(2026, 11, 28, 10, 0), D(2026, 11, 29, 9, 0), None, None, None, None,
         "已由经办交给本人，等待借用人确认收到"),
        (11004, 8010, "student01", D(2026, 11, 10, 9, 0), D(2026, 12, 10, 18, 0), "BORROWED",
         D(2026, 11, 10, 9, 30), D(2026, 11, 10, 10, 0), D(2026, 11, 10, 10, 5), None, None, None,
         "借出中"),
        (11005, 8011, "student02", D(2026, 10, 15, 9, 0), D(2026, 11, 15, 18, 0), "BORROWED",
         D(2026, 10, 15, 9, 30), D(2026, 10, 15, 10, 0), D(2026, 10, 15, 10, 5), None, None, None,
         "逾期未还，占用仍有效"),
        (11006, 8013, "student04", D(2026, 11, 1, 9, 0), D(2026, 11, 30, 18, 0), "RETURN_PENDING",
         D(2026, 11, 1, 9, 30), D(2026, 11, 1, 10, 0), D(2026, 11, 1, 10, 5),
         D(2026, 11, 29, 16, 0), None, None, "借用人已申请归还，等待接收人核验"),
        (11007, 8018, "student01", D(2026, 9, 1, 9, 0), D(2026, 9, 10, 18, 0), "RETURNED",
         D(2026, 9, 1, 9, 30), D(2026, 9, 1, 10, 0), D(2026, 9, 1, 10, 5),
         D(2026, 9, 9, 9, 0), D(2026, 9, 10, 9, 30), D(2026, 9, 10, 9, 30), "正常归还"),
        (11008, 8019, "student02", D(2026, 9, 5, 9, 0), D(2026, 9, 20, 18, 0), "RETURN_EXCEPTION",
         D(2026, 9, 5, 9, 30), D(2026, 9, 5, 10, 0), D(2026, 9, 5, 10, 5),
         D(2026, 9, 19, 9, 0), D(2026, 9, 20, 9, 30), D(2026, 9, 20, 9, 30),
         "归还时发现密封圈损坏，已转维修"),
        (11009, 8020, "student04", D(2026, 8, 20, 9, 0), D(2026, 9, 20, 18, 0), "CLOSED_LOSS",
         D(2026, 8, 20, 9, 30), D(2026, 8, 20, 10, 0), D(2026, 8, 20, 10, 5), None, None, None,
         "借出后遗失，学校损失认定通过后终结实物责任"),
        (11010, 8022, "student05", D(2026, 10, 1, 9, 0), D(2026, 11, 3, 18, 0), "RETURNED",
         D(2026, 10, 1, 9, 30), D(2026, 10, 1, 10, 0), D(2026, 10, 1, 10, 5),
         D(2026, 11, 2, 9, 0), D(2026, 11, 2, 9, 30), D(2026, 11, 2, 9, 30), "续借一次后归还"),
        (11011, 8045, "student06", D(2026, 10, 10, 9, 0), D(2026, 10, 20, 18, 0), "REJECTED",
         D(2026, 10, 10, 11, 0), None, None, None, None, None, "该设备已安排教学占用，驳回"),
        (11012, 8046, "student08", D(2026, 10, 12, 9, 0), D(2026, 10, 19, 18, 0), "CANCELLED",
         None, None, None, None, None, None, "申请人取消"),
    ]
    for (lid, dev, who, borrow, due, status, approved_at, handover_at, receive_at,
         return_req, return_received, actual_return, remark) in loan_plan:
        lab = ctx.device(dev)["lab"]
        approver = m.manager_of(lab) if approved_at else None
        renew = 1 if lid == 11010 else 0
        ctx.add("asset_loan",
                loan_id=lid, loan_code="JJ2026-%04d" % (lid - 11000), device_id=dev,
                borrower_user_id=u(who), borrower_department_id=m.dept_of_lab(lab),
                purpose="教学/科研借用：%s" % ("设备外借测试" if lab == 1 else "课程实验"),
                borrow_time=borrow, expected_return_time=due,
                original_expected_return_time=D(2026, 10, 20, 18, 0) if renew else None,
                actual_return_time=actual_return, loan_status=status, version=3,
                open_scope_snapshot=scope_of(lab),
                handover_by_user_id=approver if handover_at else None,
                handover_at=handover_at, recipient_user_id=u(who) if handover_at else None,
                receive_time=receive_at, receive_note="外观完好，附件齐全" if receive_at else None,
                return_requested_at=return_req,
                return_receiver_user_id=approver if return_received else None,
                return_received_at=return_received,
                responsibility_user_id=u(who) if status == "RETURN_EXCEPTION" else None,
                follow_up_order_id=12005 if status == "RETURN_EXCEPTION" else None,
                loss_disposal_id=17004 if status == "CLOSED_LOSS" else None,
                liability_status="OPEN" if status == "CLOSED_LOSS" else "NOT_APPLICABLE",
                liability_note="借出后遗失，责任调查中（赔偿另行追偿）" if status == "CLOSED_LOSS" else None,
                liability_ref=None,
                liability_updated_by=approver if status == "CLOSED_LOSS" else None,
                liability_updated_at=D(2026, 10, 10, 10, 0) if status == "CLOSED_LOSS" else None,
                exception_note="归还时发现密封圈损坏、炉膛有裂纹" if status == "RETURN_EXCEPTION" else None,
                extension_count=renew, approver_user_id=approver, approve_time=approved_at,
                approve_remark="同意借出" if approver else ("设备占用冲突" if status == "REJECTED" else None),
                return_remark="正常归还" if status == "RETURNED" else None, remark=remark,
                create_by=who, create_time=borrow - timedelta(days=1), update_by=who,
                update_time=actual_return or return_received or borrow, del_flag="0",
                renew_count=renew, max_renew_times=2,
                last_renew_at=D(2026, 10, 18, 9, 0) if renew else None,
                renew_remark="续借 14 天" if renew else None,
                remind_count=2 if lid == 11005 else 0,
                last_remind_at=D(2026, 11, 20, 9, 0) if lid == 11005 else None)
        created = borrow - timedelta(days=1)
        _event(ctx, counters, "LOAN", lid, "SUBMIT", None, "SUBMITTED", u(who), created)
        if approver:
            _event(ctx, counters, "LOAN", lid, "APPROVE", "SUBMITTED", "APPROVED", approver, approved_at)
        if status == "REJECTED":
            _event(ctx, counters, "LOAN", lid, "REJECT", "SUBMITTED", "REJECTED", approver, approved_at)
        if status == "CANCELLED":
            _event(ctx, counters, "LOAN", lid, "CANCEL", None, "CANCELLED", u(who), borrow)
        if handover_at:
            _event(ctx, counters, "LOAN", lid, "HANDOVER", "APPROVED", "HANDOVER_PENDING",
                   approver, handover_at)
        if receive_at:
            _event(ctx, counters, "LOAN", lid, "RECEIVE", "HANDOVER_PENDING", "BORROWED",
                   u(who), receive_at)
        if return_req:
            _event(ctx, counters, "LOAN", lid, "RETURN_REQUEST", "BORROWED", "RETURN_PENDING",
                   u(who), return_req)
        if status == "RETURNED":
            _event(ctx, counters, "LOAN", lid, "RETURN_RECEIVE", "RETURN_PENDING", "RETURNED",
                   approver, return_received)
        if status == "RETURN_EXCEPTION":
            _event(ctx, counters, "LOAN", lid, "RETURN_ISSUE", "RETURN_PENDING",
                   "RETURN_EXCEPTION", approver, return_received)
        if status == "CLOSED_LOSS":
            _event(ctx, counters, "LOAN", lid, "CLOSE_LOSS", "BORROWED", "CLOSED_LOSS",
                   u("ai_are_schappr"), D(2026, 10, 10, 10, 0))

        if status in ("APPROVED", "HANDOVER_PENDING", "BORROWED", "RETURN_PENDING",
                      "RETURNED", "RETURN_EXCEPTION", "CLOSED_LOSS"):
            released = status in ("RETURNED", "RETURN_EXCEPTION", "CLOSED_LOSS")
            occ.add(dev, "LOAN", lid, "JJ2026-%04d" % (lid - 11000),
                    status="RELEASED" if released else "ACTIVE", physical=1,
                    plan_start=borrow, plan_end=due, actual_start=receive_at,
                    actual_end=actual_return if status in ("RETURNED", "RETURN_EXCEPTION") else None,
                    holder=u(who) if not released else None,
                    released_at=return_received if status != "CLOSED_LOSS" else D(2026, 10, 10, 10, 0),
                    release_reason="归还接收" if status in ("RETURNED", "RETURN_EXCEPTION")
                    else "损失认定通过" if status == "CLOSED_LOSS" else None)

    # ------------------------------------------------------------ A19 跨院 / 校外（历史已完成）
    # 跨院：借用人 student01（学院 1）借 lab6（学院 2）的设备；实验室节点与学院节点必须分开。
    # 校外：本校经办代校外单位申请、担保人 teacher01 本人确认、校外交接凭纸质签收单；
    #       校外人员不建 sys_user，`borrower_user_id` 记的是校内经办，实物签收人另存。
    cross_lab = ctx.device(8038)["lab"]
    cross_college = m.college_of_lab(cross_lab)
    ext_lab = ctx.device(8004)["lab"]
    ext_college = m.college_of_lab(ext_lab)
    a19_routes = [
        (23801, 11013, "student01", "ai_are_appr102", [
            ("FROM_LAB", "实验室负责人", "lab_manager", "LAB", cross_lab,
             u("lab_manager06"), D(2026, 11, 4, 9, 0)),
            ("FROM_COLLEGE", "学院审批", "asset_college_approver", "COLLEGE", cross_college,
             u("ai_are_appr102"), D(2026, 11, 4, 10, 0)),
        ]),
        (23802, 11014, "ai_are_clerk101", "ai_are_schappr", [
            ("FROM_LAB", "实验室负责人", "lab_manager", "LAB", ext_lab,
             u("lab_manager02"), D(2026, 11, 6, 9, 0)),
            ("FROM_COLLEGE", "学院审批", "asset_college_approver", "COLLEGE", ext_college,
             u("ai_are_appr101"), D(2026, 11, 6, 10, 0)),
            ("SCHOOL", "校级审批", "asset_school_approver", "SCHOOL", 0,
             u("ai_are_schappr"), D(2026, 11, 6, 15, 0)),
        ]),
    ]
    task_id, evt_id = 23811, 23901
    for inst, lid, applicant, last_actor, nodes in a19_routes:
        ctx.add("asset_approval_instance",
                instance_id=inst, business_type="LOAN", business_id=lid,
                business_version=3, version_id=0, policy_key="LOAN_DEFAULT_V1",
                status="APPROVED", current_node_index=len(nodes) - 1, node_count=len(nodes),
                create_by=applicant, create_time=D(2026, 11, 3, 9, 0),
                update_by=last_actor, update_time=nodes[-1][6])
        for idx, (node, label, role, scope_type, scope_id, who, when) in enumerate(nodes):
            ctx.add("asset_approval_task",
                    task_id=task_id, instance_id=inst, node_index=idx, node_code=node,
                    node_name=label, required_role=role, scope_type=scope_type,
                    scope_id=scope_id, assignee_user_id=who, status="APPROVED",
                    decision_comment="同意借用", decided_by=who, decided_at=when,
                    version=0, create_time=D(2026, 11, 3, 9, 0),
                    reassigned_from_user_id=None, reassign_reason=None, reassign_count=0)
            ctx.add("asset_approval_event",
                    event_id=evt_id, instance_id=inst, task_id=task_id, action="APPROVE",
                    from_status="PENDING", to_status="APPROVED", actor_user_id=who,
                    acting_user_id=who, principal_user_id=None, delegation_id=None,
                    comment="同意借用", create_time=when)
            task_id += 1
            evt_id += 1

    # 跨院借用（已归还）：borrower_department_id 仍是真实借用人学院
    ctx.add("asset_loan",
            loan_id=11013, loan_code="JJ2026-0013", device_id=8038,
            borrower_user_id=u("student01"), borrower_department_id=m.dept_of_lab(1),
            purpose="教学/科研借用：跨学院共享设备", borrow_time=D(2026, 11, 5, 9, 0),
            expected_return_time=D(2026, 11, 12, 18, 0), actual_return_time=D(2026, 11, 12, 9, 30),
            loan_status="RETURNED", version=3, open_scope_snapshot=scope_of(cross_lab),
            borrow_scope="INTERNAL_CROSS_COLLEGE", borrower_kind="INTERNAL",
            approval_instance_id=23801, approver_user_id=u("lab_manager06"),
            approve_time=D(2026, 11, 4, 10, 0), approve_remark="学院同意跨院借用",
            handover_by_user_id=u("lab_manager06"), handover_at=D(2026, 11, 5, 10, 0),
            recipient_user_id=u("student01"), receive_time=D(2026, 11, 5, 10, 5),
            receive_note="外观完好，附件齐全", return_requested_at=D(2026, 11, 11, 16, 0),
            return_receiver_user_id=u("lab_manager06"),
            return_received_at=D(2026, 11, 12, 9, 30), return_remark="正常归还",
            college_approved_by=u("ai_are_appr102"), college_approved_at=D(2026, 11, 4, 10, 0),
            extension_count=0, renew_count=0, max_renew_times=2, remind_count=0,
            remark="跨院借用：实验室批准后再学院批准，设备归属不变",
            create_by="student01", create_time=D(2026, 11, 3, 9, 0),
            update_by="lab_manager06", update_time=D(2026, 11, 12, 9, 30), del_flag="0")
    occ.add(8038, "LOAN", 11013, "JJ2026-0013", status="RELEASED", physical=1,
            plan_start=D(2026, 11, 5, 9, 0), plan_end=D(2026, 11, 12, 18, 0),
            actual_start=D(2026, 11, 5, 10, 5), actual_end=D(2026, 11, 12, 9, 30),
            released_at=D(2026, 11, 12, 9, 30), release_reason="归还接收")
    for action, frm, to, who, when in [
        ("SUBMIT", None, "SUBMITTED", u("student01"), D(2026, 11, 3, 9, 0)),
        ("APPROVE_FROM_LAB", "SUBMITTED", "PENDING_COLLEGE", u("lab_manager06"), D(2026, 11, 4, 9, 0)),
        ("APPROVE_FROM_COLLEGE", "PENDING_COLLEGE", "APPROVED", u("ai_are_appr102"), D(2026, 11, 4, 10, 0)),
        ("HANDOVER", "APPROVED", "HANDOVER_PENDING", u("lab_manager06"), D(2026, 11, 5, 10, 0)),
        ("RECEIVE", "HANDOVER_PENDING", "BORROWED", u("student01"), D(2026, 11, 5, 10, 5)),
        ("RETURN_REQUEST", "BORROWED", "RETURN_PENDING", u("student01"), D(2026, 11, 11, 16, 0)),
        ("RETURN_RECEIVED", "RETURN_PENDING", "RETURNED", u("lab_manager06"), D(2026, 11, 12, 9, 30)),
    ]:
        _event(ctx, counters, "LOAN", 11013, action, frm, to, who, when)

    # 校外借用（已归还）：经办 clerk101 提交，担保人 teacher01 本人确认，校级批准后才交出
    ctx.add("asset_loan",
            loan_id=11014, loan_code="JJ2026-0014", device_id=8004,
            borrower_user_id=u("ai_are_clerk101"), borrower_department_id=None,
            purpose="教学/科研借用：校外单位合作项目", borrow_time=D(2026, 11, 7, 9, 0),
            expected_return_time=D(2026, 11, 21, 18, 0), actual_return_time=D(2026, 11, 20, 16, 0),
            loan_status="RETURNED", version=3, open_scope_snapshot=scope_of(ext_lab),
            borrow_scope="EXTERNAL", borrower_kind="EXTERNAL",
            borrower_org_name="东湖精密仪器有限公司", borrower_contact_name="王建国",
            borrower_contact_phone="13800001234", borrower_id_type="ID_CARD",
            borrower_id_no="420106199001011234", borrower_department="计量测试部",
            sponsor_user_id=u("teacher01"), sponsor_confirmed_at=D(2026, 11, 5, 14, 0),
            sponsor_remark="本人确认担保该校外单位按期归还并承担移交责任",
            approval_instance_id=23802, approver_user_id=u("lab_manager02"),
            approve_time=D(2026, 11, 6, 9, 0), approve_remark="同意校外借用",
            college_approved_by=u("ai_are_appr101"), college_approved_at=D(2026, 11, 6, 10, 0),
            school_approved_by=u("ai_are_schappr"), school_approved_at=D(2026, 11, 6, 15, 0),
            handover_by_user_id=u("ai_are_clerk101"), operator_user_id=u("ai_are_clerk101"),
            handover_at=D(2026, 11, 7, 10, 0), recipient_user_id=None,
            receive_time=D(2026, 11, 7, 10, 0), receive_note="校外借用人无账号，签收依据为准",
            external_receiver_name="王建国", receipt_type="PAPER", receipt_no="QS-2026-0012",
            handover_receipt_note="纸质签收单 QS-2026-0012，经办与实物签收人双签",
            return_requested_at=D(2026, 11, 19, 9, 0),
            return_receiver_user_id=u("lab_manager02"),
            return_received_at=D(2026, 11, 20, 16, 0), return_remark="正常归还，附件齐全",
            extension_count=0, renew_count=0, max_renew_times=2, remind_count=0,
            remark="校外借用：默认关闭策略下的历史单据，校外人员不建账号、无台账权限",
            create_by="ai_are_clerk101", create_time=D(2026, 11, 3, 9, 0),
            update_by="lab_manager02", update_time=D(2026, 11, 20, 16, 0), del_flag="0")
    occ.add(8004, "LOAN", 11014, "JJ2026-0014", status="RELEASED", physical=1,
            plan_start=D(2026, 11, 7, 9, 0), plan_end=D(2026, 11, 21, 18, 0),
            actual_start=D(2026, 11, 7, 10, 0), actual_end=D(2026, 11, 20, 16, 0),
            released_at=D(2026, 11, 20, 16, 0), release_reason="归还接收")
    for action, frm, to, who, when in [
        ("SUBMIT", None, "SPONSOR_PENDING", u("ai_are_clerk101"), D(2026, 11, 3, 9, 0)),
        ("SPONSOR_APPROVE", "SPONSOR_PENDING", "SUBMITTED", u("teacher01"), D(2026, 11, 5, 14, 0)),
        ("APPROVE_FROM_LAB", "SUBMITTED", "PENDING_COLLEGE", u("lab_manager02"), D(2026, 11, 6, 9, 0)),
        ("APPROVE_FROM_COLLEGE", "PENDING_COLLEGE", "PENDING_SCHOOL", u("ai_are_appr101"),
         D(2026, 11, 6, 10, 0)),
        ("APPROVE_SCHOOL", "PENDING_SCHOOL", "APPROVED", u("ai_are_schappr"), D(2026, 11, 6, 15, 0)),
        ("EXTERNAL_HANDOVER", "APPROVED", "BORROWED", u("ai_are_clerk101"), D(2026, 11, 7, 10, 0)),
        ("RETURN_REQUEST", "BORROWED", "RETURN_PENDING", u("teacher01"), D(2026, 11, 19, 9, 0)),
        ("RETURN_RECEIVED", "RETURN_PENDING", "RETURNED", u("lab_manager02"), D(2026, 11, 20, 16, 0)),
    ]:
        _event(ctx, counters, "LOAN", 11014, action, frm, to, who, when)

    # 交接单（与借用人/领取人一致）
    handovers = [
        (11101, 11003, D(2026, 11, 29, 9, 0), "student03"),
        (11102, 11004, D(2026, 11, 10, 10, 0), "student01"),
        (11103, 11005, D(2026, 10, 15, 10, 0), "student02"),
        (11104, 11006, D(2026, 11, 1, 10, 0), "student04"),
        (11105, 11007, D(2026, 9, 1, 10, 0), "student01"),
        (11106, 11008, D(2026, 9, 5, 10, 0), "student02"),
        (11107, 11009, D(2026, 8, 20, 10, 0), "student04"),
        (11108, 11010, D(2026, 10, 1, 10, 0), "student05"),
    ]
    for hid, lid, when, who in handovers:
        loan = next(x for x in loan_plan if x[0] == lid)
        by = m.manager_of(ctx.device(loan[1])["lab"])
        ctx.add("asset_loan_handover",
                handover_id=hid, loan_id=lid, handover_status="HANDED_OVER", version=1,
                handover_at=when, handover_by=by, recipient_user_id=u(who),
                accessory_check="电源线、说明书齐全", condition_note="外观完好",
                remark="交付本人", create_by="demo-ops", create_time=when,
                update_by="demo-ops", update_time=when, del_flag="0")

    # A19：跨院交接仍是校内本人领取；校外没有账号，签收依据记在借用单 + 交接说明
    ctx.add("asset_loan_handover", handover_id=11109, loan_id=11013,
            handover_status="HANDED_OVER", version=1,
            handover_at=D(2026, 11, 5, 10, 0), handover_by=u("lab_manager06"),
            recipient_user_id=u("student01"), accessory_check="电源线、说明书齐全",
            condition_note="外观完好", remark="跨院交付本人",
            create_by="demo-ops", create_time=D(2026, 11, 5, 10, 0),
            update_by="demo-ops", update_time=D(2026, 11, 5, 10, 0), del_flag="0")
    ctx.add("asset_loan_handover", handover_id=11110, loan_id=11014,
            handover_status="HANDED_OVER", version=1,
            handover_at=D(2026, 11, 7, 10, 0), handover_by=u("ai_are_clerk101"),
            recipient_user_id=None, accessory_check="电源线、说明书齐全",
            condition_note="外观完好", remark="校外签收：QS-2026-0012 / 王建国",
            create_by="demo-ops", create_time=D(2026, 11, 7, 10, 0),
            update_by="demo-ops", update_time=D(2026, 11, 7, 10, 0), del_flag="0")


    inspections = [
        (11201, 11007, "PASSED", D(2026, 9, 10, 9, 30), 1, None, "齐全", "功能正常", None, None),        (11202, 11008, "ISSUE", D(2026, 9, 20, 9, 30), 1, "student02", "缺少密封圈",
         "炉膛裂纹、密封圈损坏", "归还时发现损坏，转维修", 12005),
        (11204, 11010, "PASSED", D(2026, 11, 2, 9, 30), 1, None, "齐全", "功能正常", None, None),
    ]
    for iid, lid, status, when, phys, responsibility, acc, cond, issue, follow in inspections:
        loan = next(x for x in loan_plan if x[0] == lid)
        receiver = m.manager_of(ctx.device(loan[1])["lab"])
        ctx.add("asset_loan_return_inspection",
                inspection_id=iid, loan_id=lid, inspection_status=status, version=1,
                receiver_user_id=receiver, physical_received=phys,
                responsibility_user_id=u(responsibility) if responsibility else None,
                returned_at=when, inspected_by=receiver, inspected_at=when,
                accessory_status=acc, condition_note=cond, issue_description=issue,
                follow_up_order_id=follow, remark=None, create_by="demo-ops",
                create_time=when, update_by="demo-ops", update_time=when, del_flag="0")

    # A19 两条历史单的归还验收（不在 loan_plan 里，单独写）
    for iid, lid, dev, when in ((11205, 11013, 8038, D(2026, 11, 12, 9, 30)),
                                (11206, 11014, 8004, D(2026, 11, 20, 16, 0))):
        receiver = m.manager_of(ctx.device(dev)["lab"])
        ctx.add("asset_loan_return_inspection",
                inspection_id=iid, loan_id=lid, inspection_status="PASSED", version=1,
                receiver_user_id=receiver, physical_received=1, responsibility_user_id=None,
                returned_at=when, inspected_by=receiver, inspected_at=when,
                accessory_status="齐全", condition_note="功能正常", issue_description=None,
                follow_up_order_id=None, remark=None, create_by="demo-ops",
                create_time=when, update_by="demo-ops", update_time=when, del_flag="0")

    ctx.add("asset_loan_extension",
            extension_id=11301, extension_code="XJ2026-0001", loan_id=11010, requested_days=14,
            reason="实验周期延长", original_due_time=D(2026, 10, 20, 18, 0),
            new_due_time=D(2026, 11, 3, 18, 0), status="APPROVED", requested_by=u("student05"),
            requested_at=D(2026, 10, 17, 9, 0), decided_by=m.manager_of(2),
            decided_at=D(2026, 10, 18, 9, 0), decision_comment="同意续借 14 天", version=1,
            create_by="student05", create_time=D(2026, 10, 17, 9, 0),
            update_by="lab_manager02", update_time=D(2026, 10, 18, 9, 0))
    ctx.add("asset_loan_extension",
            extension_id=11302, extension_code="XJ2026-0002", loan_id=11005, requested_days=7,
            reason="实验未完成", original_due_time=D(2026, 11, 15, 18, 0),
            new_due_time=D(2026, 11, 22, 18, 0), status="REJECTED", requested_by=u("student02"),
            requested_at=D(2026, 11, 16, 9, 0), decided_by=m.manager_of(2),
            decided_at=D(2026, 11, 16, 10, 0), decision_comment="已逾期，须先归还后再申请",
            version=1, create_by="student02", create_time=D(2026, 11, 16, 9, 0),
            update_by="lab_manager02", update_time=D(2026, 11, 16, 10, 0))

    ctx.scenario("A14", "预约：SUBMITTED / APPROVED 占位 / 相邻半开区间 / 重叠被拒",
                 reservation="YY2026-0001..0007", device="8023/8024/8025/8028")
    ctx.scenario("A15", "借用全状态：SUBMITTED/APPROVED/HANDOVER_PENDING/BORROWED/"
                        "RETURN_PENDING/RETURNED/RETURN_EXCEPTION/逾期/CLOSED_LOSS",
                 loan="JJ2026-0001..0012")
    ctx.ref("loan", "overdue", "JJ2026-0005")
    ctx.ref("loan", "closed_loss", "JJ2026-0009")


# --------------------------------------------------------------------------- 维修 / 保养 / 校准


def _maintenance(ctx: Context, occ: _Occupancy) -> None:
    m = ctx.master
    u = m.u
    # 两条维修占用先分配 ID，订单行直接引用
    occ_req = occ.add(8030, "MAINTENANCE", 12003, "WX2026-0003", status="ACTIVE", physical=1,
                      actual_start=D(2026, 11, 27, 9, 0), holder=ctx.device(8030)["keeper"])
    occ_done = occ.add(8031, "MAINTENANCE", 12004, "WX2026-0004", status="RELEASED", physical=1,
                       actual_start=D(2026, 11, 18, 9, 0), actual_end=D(2026, 11, 22, 10, 0),
                       released_at=D(2026, 11, 22, 10, 0), release_reason="维修验收通过")

    # 维修来源限制（按 P6：报修建 FAULT_REPORTED，验收通过只释放本次维修的限制）
    rid_map = {12001: 5110, 12002: 5111, 12003: 5112, 12004: 5113, 12005: 5114}
    ctx.add("asset_device_restriction",
            restriction_id=5110, device_id=8014, source_type="MAINTENANCE", source_id=12001,
            restriction_code="FAULT_REPORTED", reason="温控不稳定，报修后阻断新使用",
            started_at=D(2026, 11, 26, 9, 0), started_by="teacher04", active_marker=0,
            released_at=None, released_by=None, release_basis=None, create_by="teacher04",
            create_time=D(2026, 11, 26, 9, 0), update_by="teacher04",
            update_time=D(2026, 11, 26, 9, 0))
    ctx.add("asset_device_restriction",
            restriction_id=5111, device_id=8015, source_type="MAINTENANCE", source_id=12002,
            restriction_code="FAULT_REPORTED", reason="运行噪声异常，报修后阻断新使用",
            started_at=D(2026, 11, 24, 10, 0), started_by="teacher09", active_marker=0,
            released_at=None, released_by=None, release_basis=None, create_by="teacher09",
            create_time=D(2026, 11, 24, 10, 0), update_by="teacher09",
            update_time=D(2026, 11, 24, 10, 0))
    ctx.add("asset_device_restriction",
            restriction_id=5112, device_id=8030, source_type="MAINTENANCE", source_id=12003,
            restriction_code="FAULT_REPORTED", reason="横梁卡滞、力值漂移，维修中",
            started_at=D(2026, 11, 25, 9, 0), started_by="teacher18", active_marker=0,
            released_at=None, released_by=None, release_basis=None, create_by="teacher18",
            create_time=D(2026, 11, 25, 9, 0), update_by="technician01",
            update_time=D(2026, 11, 29, 16, 0))
    ctx.add("asset_device_restriction",
            restriction_id=5113, device_id=8031, source_type="MAINTENANCE", source_id=12004,
            restriction_code="FAULT_REPORTED", reason="喷嘴堵塞、温控偏差，维修已验收",
            started_at=D(2026, 11, 15, 9, 0), started_by="teacher18",
            active_marker=5113, released_at=D(2026, 11, 22, 10, 0),
            released_by="lab_manager04", release_basis="独立验收通过（返工后）",
            create_by="teacher18", create_time=D(2026, 11, 15, 9, 0),
            update_by="lab_manager04", update_time=D(2026, 11, 22, 10, 0))
    ctx.add("asset_device_restriction",
            restriction_id=5114, device_id=8019, source_type="MAINTENANCE", source_id=12005,
            restriction_code="FAULT_REPORTED", reason="归还异常损坏，转维修",
            started_at=D(2026, 9, 20, 9, 30), started_by="lab_manager02", active_marker=0,
            released_at=None, released_by=None, release_basis=None, create_by="lab_manager02",
            create_time=D(2026, 9, 20, 9, 30), update_by="lab_manager02",
            update_time=D(2026, 9, 20, 9, 30))

    orders = [
        # id, device, reporter, level, desc, status, assigned, reported, started, completed,
        # triage, estimated, bstatus, physical, holder, acceptance_by, accepted_at,
        # round, rework, handling, cost, occ, budget_no
        (12001, 8014, "teacher04", "MEDIUM", "温控不稳定，无法达到设定温度", "PENDING",
         None, D(2026, 11, 26, 9, 0), None, None, None, None, "NONE", 0, u("teacher04"),
         None, None, 0, 0, None, None, None, 0),
        (12002, 8015, "teacher09", "HIGH", "运行时有异常噪声，转速不稳", "ASSIGNED",
         6, D(2026, 11, 24, 10, 0), None, None, D(2026, 11, 24, 14, 0), money("0.00"), "NONE",
         0, u("teacher09"), None, None, 0, 0, None, None, None, 0),
        (12003, 8030, "teacher18", "HIGH", "横梁下行卡滞，力值传感器漂移", "WAIT_ACCEPTANCE",
         6, D(2026, 11, 25, 9, 0), D(2026, 11, 27, 9, 0), D(2026, 11, 29, 16, 0),
         D(2026, 11, 25, 14, 0), money("3500.00"), "APPROVED", 1, u("teacher18"), None, None,
         0, 0, "更换导轨滑块并重新标定力值传感器", money("3400.00"), occ_req, 1),
        (12004, 8031, "teacher18", "MEDIUM", "盐雾箱喷嘴堵塞、温控偏差", "COMPLETED",
         173, D(2026, 11, 15, 9, 0), D(2026, 11, 18, 9, 0), D(2026, 11, 20, 16, 0),
         D(2026, 11, 15, 14, 0), money("4500.00"), "APPROVED", 1, u("teacher18"),
         102, D(2026, 11, 22, 10, 0), 2, 1, "清洗喷嘴、更换温控模块并复验",
         money("4300.00"), occ_done, 2),
        (12005, 8019, "student02", "HIGH", "归还时发现炉膛裂纹、密封圈损坏", "PENDING",
         None, D(2026, 9, 20, 9, 30), None, None, None, None, "NONE", 0,
         u("lab_manager02"), None, None, 0, 0, None, None, None, 0),
    ]
    for (oid, dev, reporter, level, desc, status, assigned, reported, started, completed,
         triaged, estimated, bstatus, physical, holder, acceptance_by, accepted_at,
         around, rework, handling, cost, occ_id, budget_no) in orders:
        lab = ctx.device(dev)["lab"]
        ctx.add("asset_maintenance_order",
                order_id=oid, order_code="WX2026-%04d" % (oid - 12000), device_id=dev,
                reporter_user_id=u(reporter), fault_level=level, fault_description=desc,
                assigned_user_id=assigned, maintenance_status=status,
                repair_mode="INTERNAL" if oid in (12001, 12004) else "OUTSOURCED",
                reported_time=reported, started_time=started, completed_time=completed,
                handling_result=handling, maintenance_cost=cost,
                acceptance_remark="独立验收通过（返工一次后）" if oid == 12004 else None,
                remark=None, create_by=reporter, create_time=reported, update_by="demo-ops",
                update_time=completed or started or triaged or reported, del_flag="0", version=3,
                diagnosis="初诊：%s" % desc,
                triage_by_user_id=m.manager_of(lab) if triaged else None, triaged_at=triaged,
                estimated_cost=estimated,
                approved_cost=estimated if bstatus == "APPROVED" else None,
                budget_status=bstatus, budget_version_no=budget_no,
                assigned_by_user_id=m.manager_of(lab) if assigned else None,
                assigned_at=triaged, physical_handover=physical,
                custody_holder_user_id=holder,
                repair_measures="更换损坏部件并复测" if handling else None,
                parts_used="导轨滑块、密封圈" if handling else None,
                labor_hours=money("4.50") if handling else None, actual_cost=cost,
                acceptance_by_user_id=acceptance_by, accepted_at=accepted_at,
                acceptance_round=around, rework_count=rework,
                resolution="REPAIRED" if handling else None, occupancy_id=occ_id,
                restriction_id=rid_map.get(oid), disposal_note=None, closed_at=accepted_at)

    records = [
        (12001, "REPORT", "接受报修", u("teacher04"), D(2026, 11, 26, 9, 0)),
        (12002, "REPORT", "接受报修", u("teacher09"), D(2026, 11, 24, 10, 0)),
        (12002, "TRIAGE", "初诊：现场维修，无需费用", u("lab_manager01"), D(2026, 11, 24, 14, 0)),
        (12002, "ASSIGN", "指派维修人员", u("lab_manager01"), D(2026, 11, 24, 15, 0)),
        (12003, "REPORT", "接受报修", u("teacher18"), D(2026, 11, 25, 9, 0)),
        (12003, "TRIAGE", "初诊：外修，预计 3500 元", u("lab_manager04"), D(2026, 11, 25, 14, 0)),
        (12003, "BUDGET_APPROVE", "学院批准费用 3500.00", u("ai_are_appr101"), D(2026, 11, 26, 10, 0)),
        (12003, "START", "开始维修，设备已交回", 6, D(2026, 11, 27, 9, 0)),
        (12003, "SUBMIT_COMPLETION", "更换滑块并标定，提交验收", 6, D(2026, 11, 29, 16, 0)),
        (12004, "REPORT", "接受报修", u("teacher18"), D(2026, 11, 15, 9, 0)),
        (12004, "TRIAGE", "初诊：费用 4500 元", u("lab_manager04"), D(2026, 11, 15, 14, 0)),
        (12004, "BUDGET_CHANGE", "费用变更 v2", u("lab_manager04"), D(2026, 11, 16, 9, 0)),
        (12004, "START", "开始维修", 173, D(2026, 11, 18, 9, 0)),
        (12004, "SUBMIT_COMPLETION", "第一次完成提交", 173, D(2026, 11, 20, 16, 0)),
        (12004, "ACCEPT_REWORK", "验收退回返工：温控偏差仍超差", u("lab_manager04"), D(2026, 11, 21, 10, 0)),
        (12004, "SUBMIT_COMPLETION", "返工后再次提交", 173, D(2026, 11, 22, 9, 0)),
        (12004, "ACCEPT_PASS", "独立验收通过（acceptance_round=2）", u("lab_manager04"), D(2026, 11, 22, 10, 0)),
        (12005, "REPORT", "归还异常转维修", u("student02"), D(2026, 9, 20, 9, 30)),
    ]
    rec_id = MREC
    for oid, rtype, content, operator, when in records:
        ctx.add("asset_maintenance_record",
                record_id=rec_id, order_id=oid, record_type=rtype, from_status=None,
                to_status=None, operator_user_id=operator, record_content=content,
                record_time=when, attachment_name=None)
        rec_id += 1

    ctx.add("asset_maintenance_budget_version",
            budget_id=12201, order_id=12003, version_no=1, estimated_cost=money("3500.00"),
            approved_cost=money("3500.00"), status="APPROVED", change_reason=None,
            submitted_by_user_id=u("lab_manager04"), submitted_at=D(2026, 11, 25, 15, 0),
            college_approved_by=u("ai_are_appr101"), college_approved_at=D(2026, 11, 26, 10, 0),
            college_comment="费用合理", school_required=0, school_approved_by=None,
            school_approved_at=None, school_comment=None, create_by="lab_manager04",
            create_time=D(2026, 11, 25, 15, 0), update_by="ai_are_appr101",
            update_time=D(2026, 11, 26, 10, 0))
    ctx.add("asset_maintenance_budget_version",
            budget_id=12202, order_id=12004, version_no=1, estimated_cost=money("4000.00"),
            approved_cost=None, status="SUPERSEDED", change_reason="初版费用估算偏低",
            submitted_by_user_id=u("lab_manager04"), submitted_at=D(2026, 11, 15, 15, 0),
            college_approved_by=None, college_approved_at=None, college_comment=None,
            school_required=0, school_approved_by=None, school_approved_at=None,
            school_comment=None, create_by="lab_manager04",
            create_time=D(2026, 11, 15, 15, 0), update_by="lab_manager04",
            update_time=D(2026, 11, 16, 9, 0))
    ctx.add("asset_maintenance_budget_version",
            budget_id=12203, order_id=12004, version_no=2, estimated_cost=money("4500.00"),
            approved_cost=money("4500.00"), status="APPROVED", change_reason="增加温控模块更换",
            submitted_by_user_id=u("lab_manager04"), submitted_at=D(2026, 11, 16, 9, 0),
            college_approved_by=u("ai_are_appr101"), college_approved_at=D(2026, 11, 16, 15, 0),
            college_comment="同意变更", school_required=0, school_approved_by=None,
            school_approved_at=None, school_comment=None, create_by="lab_manager04",
            create_time=D(2026, 11, 16, 9, 0), update_by="ai_are_appr101",
            update_time=D(2026, 11, 16, 15, 0))

    plans = [
        (12301, 8032, "季度精度核查", 90, D(2026, 9, 1, 9, 0), DD(2026, 11, 30)),
        (12302, 8033, "半年清洁保养", 180, D(2026, 6, 22, 9, 0), DD(2026, 12, 20)),
        (12303, 8034, "年度光学系统保养", 365, D(2025, 10, 30, 9, 0), DD(2027, 1, 28)),
    ]
    for pid, dev, name, cycle, last, due in plans:
        ctx.add("asset_maintenance_plan",
                plan_id=pid, plan_code="BY2026-%04d" % (pid - 12300), device_id=dev,
                plan_name=name, cycle_days=cycle, last_executed_at=last, next_due_date=due,
                assignee_user_id=6, plan_status="ENABLED", remark="按周期执行",
                create_by="ai_are_clerk101", create_time=D(2025, 9, 1, 9, 0),
                update_by="demo-ops", update_time=last, del_flag="0")

    ctx.add("asset_maintenance_task",
            task_id=12401, task_code="BYRW2026-0001", plan_id=12301, device_id=8032,
            due_date=DD(2026, 11, 30), status="WAIT_REVIEW", assignee_user_id=6,
            occupancy_id=None, started_at=D(2026, 11, 30, 9, 0),
            submitted_at=D(2026, 11, 30, 15, 0), reviewed_at=None, reviewed_by_user_id=None,
            review_round=0, version=2, create_by="ai_are_clerk101",
            create_time=D(2026, 11, 25, 9, 0), update_by=6,
            update_time=D(2026, 11, 30, 15, 0))
    ctx.add("asset_maintenance_task",
            task_id=12402, task_code="BYRW2026-0002", plan_id=12303, device_id=8034,
            due_date=DD(2026, 10, 30), status="COMPLETED", assignee_user_id=6,
            occupancy_id=None, started_at=D(2026, 10, 30, 9, 0),
            submitted_at=D(2026, 10, 30, 15, 0), reviewed_at=D(2026, 11, 2, 10, 0),
            reviewed_by_user_id=u("lab_manager05"), review_round=1, version=3,
            create_by="ai_are_clerk101", create_time=D(2026, 10, 25, 9, 0),
            update_by="lab_manager05", update_time=D(2026, 11, 2, 10, 0))
    ctx.add("asset_maintenance_task_review",
            review_id=12501, task_id=12402, round_no=1, reviewer_user_id=u("lab_manager05"),
            decision="PASS", comment="保养记录与证据齐全，同意通过",
            reviewed_at=D(2026, 11, 2, 10, 0), create_by="lab_manager05")
    ctx.add("asset_maintenance_execution",
            execution_id=12601, plan_id=12301, device_id=8032,
            executed_at=D(2026, 11, 30, 14, 0), executor_user_id=6,
            result="清洁导轨并复测硬度值，结果在允差内", cost=money("120.00"),
            next_due_date=DD(2027, 2, 28), remark="待复核", create_by="technician01",
            create_time=D(2026, 11, 30, 14, 0), task_id=12401,
            evidence_note="现场照片与测量记录已归档")
    ctx.add("asset_maintenance_execution",
            execution_id=12602, plan_id=12303, device_id=8034,
            executed_at=D(2026, 10, 30, 14, 0), executor_user_id=6,
            result="光路清洁、灯泡亮度校准", cost=money("300.00"),
            next_due_date=DD(2027, 1, 28), remark="复核通过", create_by="technician01",
            create_time=D(2026, 10, 30, 14, 0), task_id=12402,
            evidence_note="复核记录 R-2026-1102")

    cal_plans = [
        (13001, 8035, "EXTERNAL", "省计量科学研究院", 365, D(2025, 11, 15, 10, 0), DD(2026, 11, 15)),
        (13002, 8036, "EXTERNAL", "省计量科学研究院", 365, D(2025, 12, 20, 10, 0), DD(2026, 12, 20)),
        (13003, 8037, "INTERNAL", "校内部计量室", 365, D(2025, 10, 1, 10, 0), DD(2026, 10, 1)),
    ]
    for pid, dev, ctype, org, cycle, last, due in cal_plans:
        ctx.add("asset_calibration_plan",
                plan_id=pid, plan_code="JD2026-%04d" % (pid - 13000), device_id=dev,
                calibration_type=ctype, organization=org, cycle_days=cycle,
                last_calibrated_at=last, next_due_date=due, plan_status="ENABLED",
                remark="法定计量器具年检", create_by="ai_are_clerk101",
                create_time=D(2025, 9, 1, 9, 0), update_by="demo-ops", update_time=last,
                del_flag="0", block_on_expire=1, version=1)

    cal_records = [
        (13101, 13001, 8035, D(2025, 11, 15, 10, 0), "PASS", "CERT-2025-1101", money("800.00"),
         6, "APPROVED", 102, D(2025, 11, 18, 10, 0), DD(2025, 11, 15), DD(2026, 11, 15), "PASS", None),
        (13102, 13001, 8035, D(2026, 11, 28, 10, 0), "PASS", "CERT-2026-1128", money("850.00"),
         6, "SUBMITTED", None, None, DD(2026, 11, 28), DD(2027, 11, 28), None, None),
        (13103, 13002, 8036, D(2025, 12, 20, 10, 0), "PASS", "CERT-2025-1201", money("900.00"),
         6, "APPROVED", 102, D(2025, 12, 22, 10, 0), DD(2025, 12, 20), DD(2026, 12, 20), "PASS", None),
        (13104, 13003, 8037, D(2026, 9, 28, 10, 0), "FAIL", "CERT-2026-0928", money("600.00"),
         6, "REWORK", 102, D(2026, 9, 30, 10, 0), DD(2026, 9, 28), DD(2026, 10, 1), "FAIL", 5103),
    ]
    for (rid, pid, dev, when, result, cert, cost, executor, review, reviewer, reviewed,
         valid_from, valid_until, conclusion, restriction) in cal_records:
        ctx.add("asset_calibration_record",
                record_id=rid, plan_id=pid, device_id=dev, calibrated_at=when, result=result,
                certificate_no=cert, certificate_document_id=None, cost=cost, remark=None,
                executor_user_id=executor, create_by="technician01", create_time=when,
                cycle_days=365, valid_from=valid_from, valid_until=valid_until,
                organization="省计量科学研究院" if pid != 13003 else "校内部计量室",
                conclusion=conclusion, review_status=review, reviewer_user_id=reviewer,
                reviewed_at=reviewed,
                review_comment="复核通过" if review == "APPROVED" else
                ("超差，要求整改后重检" if review == "REWORK" else None),
                version=1, restriction_id=restriction)

    # 校准不合格限制（8037）
    ctx.add("asset_device_restriction",
            restriction_id=5103, device_id=8037, source_type="CALIBRATION", source_id=13104,
            restriction_code="CALIBRATION_FAILED", reason="校准结果超差，停止新预约/借出",
            started_at=D(2026, 9, 30, 10, 0), started_by="ai_are_clerk101", active_marker=0,
            released_at=None, released_by=None, release_basis=None, create_by="ai_are_clerk101",
            create_time=D(2026, 9, 30, 10, 0), update_by="ai_are_clerk101",
            update_time=D(2026, 9, 30, 10, 0))

    ctx.scenario("A16", "维修：PENDING / ASSIGNED / WAIT_ACCEPTANCE / COMPLETED"
                        "(acceptance_round=2, rework_count=1)",
                 order="WX2026-0001..0005")
    ctx.scenario("A17", "保养：任务 WAIT_REVIEW 待复核 + 已完成；校准：将过期 / 已过期阻断 / 复核不通过",
                 plan="BY2026-0001..0003", calibration="JD2026-0001..0003")
    ctx.ref("order", "main", "WX2026-0003")


# --------------------------------------------------------------------------- 调拨


def _transfers(ctx: Context, occ: _Occupancy) -> None:
    m = ctx.master
    u = m.u
    inst, task, evt = TI, TT, TE

    occ_reject = occ.add(8040, "TRANSFER", 14003, "DB2026-0003", status="ACTIVE", physical=1,
                         plan_start=D(2026, 11, 27, 9, 0), holder=u("teacher08"))
    occ_done = occ.add(8041, "TRANSFER", 14004, "DB2026-0004", status="RELEASED", physical=1,
                       plan_start=D(2026, 11, 22, 9, 0), actual_end=D(2026, 11, 22, 15, 0),
                       released_at=D(2026, 11, 22, 15, 0), release_reason="接收确认")

    transfers = [
        dict(id=14001, dev=8038, to_lab=7, to_keeper="teacher08", status="IN_REVIEW",
             applicant="teacher03", node_times=[D(2026, 11, 24, 10, 0), None, None], occ=None,
             reason="实验室间设备共享，调入方已确认放置位置"),
        dict(id=14002, dev=8039, to_lab=1, to_keeper="teacher04", status="APPROVED",
             applicant="teacher03",
             node_times=[D(2026, 11, 20, 10, 0), D(2026, 11, 21, 10, 0), D(2026, 11, 22, 10, 0),
                         D(2026, 11, 23, 10, 0), D(2026, 11, 26, 10, 0)], occ=None,
             reason="跨学院科研合作，双方实验室与学院已同意"),
        dict(id=14003, dev=8040, to_lab=7, to_keeper="teacher08", status="RETURN_PENDING",
             applicant="teacher03",
             node_times=[D(2026, 11, 20, 9, 0), D(2026, 11, 21, 9, 0), D(2026, 11, 22, 9, 0)],
             occ=occ_reject, reason="设备共享调拨"),
        dict(id=14004, dev=8041, to_lab=8, to_keeper="teacher17", status="COMPLETED",
             applicant="teacher08", from_lab=7, from_keeper="teacher08",
             node_times=[D(2026, 11, 10, 9, 0), D(2026, 11, 11, 9, 0), D(2026, 11, 12, 9, 0)],
             occ=occ_done, reason="实训中心内部调整"),
    ]
    for t in transfers:
        dev = t["dev"]
        from_lab = t.get("from_lab", ctx.device(dev)["lab"])
        from_keeper = u(t["from_keeper"]) if t.get("from_keeper") else ctx.device(dev)["keeper"]
        from_college = m.college_of_lab(from_lab)
        to_lab = t["to_lab"]
        to_college = m.college_of_lab(to_lab)
        cross = from_college != to_college
        nodes = (["FROM_LAB", "FROM_COLLEGE", "TO_LAB", "TO_COLLEGE", "SCHOOL"] if cross
                 else ["FROM_LAB", "TO_LAB", "COLLEGE"])
        actors = [m.manager_of(from_lab),
                  u("ai_are_clerk102") if from_college == 2 else u("ai_are_clerk101"),
                  m.manager_of(to_lab),
                  u("ai_are_clerk101") if to_college == 1 else u("ai_are_clerk102"),
                  u("ai_are_schappr")]
        actor_by_node = dict(zip(nodes, actors))
        if t["status"] == "IN_REVIEW":
            current_index, inst_status = 1, "IN_REVIEW"
        else:
            current_index, inst_status = len(nodes) - 1, "APPROVED"
        ctx.add("asset_approval_instance",
                instance_id=inst, business_type="TRANSFER", business_id=t["id"],
                business_version=0, version_id=0, policy_key="TRANSFER_DEFAULT_V1",
                status=inst_status, current_node_index=current_index, node_count=len(nodes),
                create_by=t["applicant"], create_time=D(2026, 11, 19, 9, 0),
                update_by=t["applicant"],
                update_time=t["node_times"][current_index] or D(2026, 11, 19, 9, 0))
        for idx, node in enumerate(nodes):
            label = {"FROM_LAB": "调出实验室负责人", "TO_LAB": "调入实验室负责人",
                     "FROM_COLLEGE": "调出学院审批", "TO_COLLEGE": "调入学院审批",
                     "COLLEGE": "学院审批", "SCHOOL": "校级审批"}[node]
            role = {"FROM_LAB": "lab_manager", "TO_LAB": "lab_manager",
                    "FROM_COLLEGE": "asset_college_approver", "TO_COLLEGE": "asset_college_approver",
                    "COLLEGE": "asset_college_approver", "SCHOOL": "asset_school_approver"}[node]
            scope_type = "SCHOOL" if node == "SCHOOL" else (
                "LAB" if node in ("FROM_LAB", "TO_LAB") else "COLLEGE")
            scope_id = 0 if node == "SCHOOL" else (from_lab if node in ("FROM_LAB", "FROM_COLLEGE")
                                                  else to_lab if node in ("TO_LAB", "TO_COLLEGE")
                                                  else from_college)
            when = t["node_times"][idx]
            ctx.add("asset_approval_task",
                    task_id=task, instance_id=inst, node_index=idx, node_code=node,
                    node_name=label, required_role=role, scope_type=scope_type, scope_id=scope_id,
                    assignee_user_id=actor_by_node[node],
                    status="PENDING" if when is None else "APPROVED",
                    decision_comment="同意调拨" if when else None,
                    decided_by=actor_by_node[node] if when else None, decided_at=when,
                    version=0, create_time=D(2026, 11, 19, 9, 0),
                    reassigned_from_user_id=None, reassign_reason=None, reassign_count=0)
            if when:
                ctx.add("asset_approval_event",
                        event_id=evt, instance_id=inst, task_id=task, action="APPROVE",
                        from_status="PENDING", to_status="APPROVED",
                        actor_user_id=actor_by_node[node], acting_user_id=actor_by_node[node],
                        principal_user_id=None, delegation_id=None, comment="同意调拨",
                        create_time=when)
                evt += 1
            task += 1

        from_loc = ctx.device(dev)["location"]
        to_loc = "B%d-03 台位" % to_lab
        handover_by = m.manager_of(from_lab) if t["status"] in ("RETURN_PENDING", "COMPLETED") else None
        handover_at = (D(2026, 11, 27, 9, 0) if t["id"] == 14003 else
                       D(2026, 11, 22, 9, 0) if t["id"] == 14004 else None)
        receive_at = D(2026, 11, 22, 15, 0) if t["id"] == 14004 else None
        rejected_by = m.manager_of(to_lab) if t["status"] == "RETURN_PENDING" else None
        rejected_at = D(2026, 11, 28, 10, 0) if t["status"] == "RETURN_PENDING" else None
        ctx.add("asset_device_transfer",
                transfer_id=t["id"], transfer_code="DB2026-%04d" % (t["id"] - 14000),
                device_id=dev, from_lab_id=from_lab, from_college_id=from_college,
                to_lab_id=to_lab, to_college_id=to_college, from_location=from_loc,
                to_location=to_loc, from_keeper_user_id=from_keeper,
                to_keeper_user_id=u(t["to_keeper"]), applicant_user_id=u(t["applicant"]),
                reviewer_user_id=None, reviewed_at=None, transfer_status=t["status"],
                reason=t["reason"], review_remark=None, completed_at=receive_at,
                create_by=t["applicant"], create_time=D(2026, 11, 19, 9, 0),
                update_by=t["applicant"],
                update_time=rejected_at or receive_at or handover_at or D(2026, 11, 19, 9, 0),
                remark=None, del_flag="0", version=4,
                from_department_id=m.dept_of_lab(from_lab),
                to_department_id=m.dept_of_lab(to_lab), approval_instance_id=inst,
                handover_by=handover_by, handover_at=handover_at,
                handover_note="外观完好，附件齐全" if handover_at else None,
                handover_checklist="设备/附件/外观/序列号" if handover_at else None,
                receive_by=m.manager_of(to_lab) if receive_at else None, receive_at=receive_at,
                receive_note="接收确认" if receive_at else None,
                receive_checklist="与交出清单一致" if receive_at else None,
                reject_reason="现场安装条件未就绪，暂不接收" if rejected_by else None,
                rejected_by=rejected_by, rejected_at=rejected_at,
                return_confirmed_by=None, return_confirmed_at=None, return_note=None,
                device_version_snapshot=1)
        inst += 1
        if t["status"] == "RETURN_PENDING":
            ctx.update("update asset_device set custody_status='PENDING', status_reason=%s "
                       "where device_id=%s", ("调拨在途，接收方已拒收", dev))

    ctx.add("asset_device_custody",
            custody_id=15250, device_id=8041, from_lab_id=7, to_lab_id=8,
            from_location="B7-01 机柜", to_location="B8-03 台位",
            from_keeper_user_id=u("teacher08"), to_keeper_user_id=u("teacher17"),
            source_type="TRANSFER", source_id=14004, source_code="DB2026-0004",
            change_reason="调拨接收生效", changed_by=m.manager_of(8),
            changed_at=D(2026, 11, 22, 15, 0), remark="接收人确认后生效")

    ctx.scenario("A18", "调拨：同院审批中 / 跨院已批准待交出 / 拒收 RETURN_PENDING / 已完成写历史",
                 transfer="DB2026-0001..0004", device="8038/8039/8040/8041")
    ctx.ref("transfer", "cross", "DB2026-0002")


# --------------------------------------------------------------------------- 盘点


def _inventory(ctx: Context) -> None:
    m = ctx.master
    u = m.u
    item_map: dict[int, int] = {}
    next_item = ITEM
    iev = IEV

    lab1 = [d["device_id"] for d in ctx.devices
            if d["lab"] == 1 and d["lifecycle"] == "REGISTERED"]
    ctx.add("asset_inventory_task",
            task_id=16001, task_code="PD2026-0001",
            task_name="信息工程学院 2026 年秋季设备盘点（电路实验室）",
            lab_id=1, checker_user_id=u("ai_are_clerk101"), verifier_user_id=u("ai_are_schclerk"),
            baseline_version=1, baseline_locked_at=D(2026, 11, 25, 9, 0), version=3,
            college_id=1, task_status="IN_PROGRESS", planned_date=DD(2026, 11, 25),
            started_at=D(2026, 11, 25, 9, 0), completed_at=None, completed_by=None,
            remark="按实验室实物核对，基准后变动只进 drift",
            create_by="ai_are_clerk101", create_time=D(2026, 11, 24, 9, 0),
            update_by="ai_are_clerk101", update_time=D(2026, 11, 29, 16, 0), del_flag="0")

    base_status = {8010: "ON_LOAN", 8012: "ON_LOAN", 8013: "ON_LOAN", 8014: "FAULT",
                   8015: "IN_MAINTENANCE"}
    state_a = {
        8001: ("FOUND", "CONFIRMED", D(2026, 11, 26, 10, 0)),
        8002: ("FOUND", "DISCREPANCY", D(2026, 11, 26, 10, 30)),
        8003: ("MISSING", "DISCREPANCY", D(2026, 11, 26, 11, 0)),
        8010: ("FOUND", "CONFIRMED", D(2026, 11, 26, 11, 30)),
        8012: ("FOUND", "CONFIRMED", D(2026, 11, 26, 14, 0)),
        8013: (None, "PENDING", None),
        8014: ("FOUND", "CONFIRMED", D(2026, 11, 27, 9, 30)),
        8015: ("FOUND", "DISCREPANCY", D(2026, 11, 27, 10, 0)),
        8016: (None, "PENDING", None),
        8017: (None, "PENDING", None),
    }
    for dev in lab1:
        actual, verify, when = state_a[dev]
        info = ctx.device(dev)
        ctx.add("asset_inventory_item",
                item_id=next_item, task_id=16001, device_id=dev, expected_lab_id=1,
                baseline_asset_code=info["asset_code"], baseline_device_name=info["name"],
                baseline_lab_id=1, baseline_department_id=101,
                baseline_keeper_user_id=info["keeper"],
                baseline_location=("A1-02 台位" if dev == 8002 else info["location"]),
                baseline_device_status=base_status.get(dev, "IN_USE"),
                baseline_custody_status="RECEIVED", baseline_lifecycle_status="REGISTERED",
                baseline_service_status=("FAULT" if dev in (8014, 8015) else
                                         "MAINTENANCE" if dev in (8030,) else "READY"),
                baseline_open_scope="LAB", baseline_captured_at=D(2026, 11, 25, 9, 0),
                actual_status=actual,
                actual_location=("A1-09 台位" if dev == 8002 else
                                 (info["location"] if actual == "FOUND" else None)),
                actual_keeper_user_id=info["keeper"] if actual == "FOUND" else None,
                checked_at=when, checker_user_id=u("ai_are_clerk101") if when else None,
                check_note=("设备已移位至 A1-09" if dev == 8002 else
                            "现场未找到，疑似丢失" if dev == 8003 else
                            "外观有裂纹" if dev == 8015 else "账实相符"),
                verify_status=verify,
                verifier_user_id=u("ai_are_schclerk") if verify != "PENDING" else None,
                verified_at=(when + timedelta(days=1) if verify != "PENDING" else None),
                verify_note=("位置不符，转位置纠错" if dev == 8002 else
                             "确认盘亏，转损失认定" if dev == 8003 else
                             "确认损坏，转维修" if dev == 8015 else "复核一致"),
                frozen=1, restriction_id=None, version=1, remark=None)
        item_map[dev] = next_item
        next_item += 1
        ctx.add("asset_inventory_event",
                event_id=iev, task_id=16001, discrepancy_id=None, item_id=item_map[dev],
                action="SELF_CHECKED" if when else "BASELINE_LOCKED",
                label="自盘" if when else "基准锁定",
                note="现场核对" if when else "盘点基准快照写入",
                operator_user_id=u("ai_are_clerk101"), operator_name="学院资产管理员（信息）",
                created_at=when or D(2026, 11, 25, 9, 0))
        iev += 1

    # 冻结限制（不影响正常使用，不投影 STOPPED）
    for dev in lab1:
        rid = 5000 + lab1.index(dev) + 1
        ctx.add("asset_device_restriction",
                restriction_id=rid, device_id=dev, source_type="INVENTORY", source_id=16001,
                restriction_code="INVENTORY_FROZEN",
                reason="盘点期间禁止调拨/处置（不影响正常使用）",
                started_at=D(2026, 11, 25, 9, 0), started_by="ai_are_clerk101",
                active_marker=0, released_at=None, released_by=None, release_basis=None,
                create_by="ai_are_clerk101", create_time=D(2026, 11, 25, 9, 0),
                update_by="ai_are_clerk101", update_time=D(2026, 11, 25, 9, 0))
        for tbl, row in ctx.ops:
            if tbl == "asset_inventory_item" and row["item_id"] == item_map[dev]:
                row["restriction_id"] = rid

    ctx.add("asset_inventory_item_drift",
            drift_id=DRIFT, task_id=16001, item_id=item_map[8002], device_id=8002,
            field_name="location", field_label="存放位置", baseline_value="A1-02 台位",
            current_value="A1-09 台位", detect_stage="SELF_CHECK",
            detected_at=D(2026, 11, 26, 10, 30), detected_by=u("ai_are_clerk101"))

    ctx.add("asset_inventory_discrepancy",
            discrepancy_id=16301, task_id=16001, item_id=item_map[8002], device_id=8002,
            discrepancy_type="LOCATION", status="RESOLVED", proposed_resolution="LOCATION_FIX",
            basis="实盘位置为 A1-09，与基准 A1-02 不符",
            handling_ref_type="CUSTODY_CHANGE", handling_ref_id=15010,
            handling_ref_code="BG2026-0010", resolved_by=u("ai_are_schclerk"),
            resolved_at=D(2026, 11, 28, 16, 0), resolution_note="位置纠错已完成并写保管历史",
            surplus_asset_code=None, surplus_device_name=None, surplus_model=None,
            surplus_serial_no=None, surplus_location=None, owner_hint=None, version=4,
            proposed_by=u("ai_are_clerk101"), proposed_at=D(2026, 11, 27, 9, 0),
            resolution="LOCATION_FIX", handled_by=u("ai_are_clerk101"),
            handled_at=D(2026, 11, 27, 15, 0), remark=None, approve_remark="同意位置纠错",
            create_by="ai_are_clerk101", create_time=D(2026, 11, 27, 9, 0),
            update_by="ai_are_schclerk", update_time=D(2026, 11, 28, 16, 0))
    ctx.add("asset_inventory_discrepancy",
            discrepancy_id=16302, task_id=16001, item_id=item_map[8003], device_id=8003,
            discrepancy_type="MISSING", status="RESOLVING", proposed_resolution="LOSS_DISPOSAL",
            basis="现场与相邻实验室均未找到，保管人确认遗失",
            handling_ref_type="PENDING_LOSS", handling_ref_id=LOSS, handling_ref_code="LS2026-0001",
            resolved_by=None, resolved_at=None, resolution_note=None, surplus_asset_code=None,
            surplus_device_name=None, surplus_model=None, surplus_serial_no=None,
            surplus_location=None, owner_hint="保管人 teacher18", version=3,
            proposed_by=u("ai_are_clerk101"), proposed_at=D(2026, 11, 27, 10, 0),
            resolution="LOSS_DISPOSAL", handled_by=u("ai_are_clerk101"),
            handled_at=D(2026, 11, 29, 9, 0), remark=None,
            approve_remark="校级批准按盘亏处理，转入待办理损失认定",
            create_by="ai_are_clerk101", create_time=D(2026, 11, 27, 10, 0),
            update_by="ai_are_schclerk", update_time=D(2026, 11, 29, 9, 0))
    ctx.add("asset_inventory_discrepancy",
            discrepancy_id=16303, task_id=16001, item_id=item_map[8015], device_id=8015,
            discrepancy_type="DAMAGED", status="RESOLVING", proposed_resolution="REPAIR",
            basis="炉膛裂纹、防护罩缺失", handling_ref_type="MAINTENANCE",
            handling_ref_id=12002, handling_ref_code="WX2026-0002", resolved_by=None,
            resolved_at=None, resolution_note=None, surplus_asset_code=None,
            surplus_device_name=None, surplus_model=None, surplus_serial_no=None,
            surplus_location=None, owner_hint="保管人 teacher09", version=3,
            proposed_by=u("ai_are_clerk101"), proposed_at=D(2026, 11, 27, 11, 0),
            resolution="REPAIR", handled_by=u("ai_are_clerk101"),
            handled_at=D(2026, 11, 28, 9, 0), remark=None, approve_remark="同意转维修",
            create_by="ai_are_clerk101", create_time=D(2026, 11, 27, 11, 0),
            update_by="ai_are_clerk101", update_time=D(2026, 11, 28, 9, 0))

    # Task B：lab2 已完成（含盘亏）
    lab2 = [d["device_id"] for d in ctx.devices
            if d["lab"] == 2 and d["lifecycle"] != "RETIRED" and d["device_id"] != 8004]
    ctx.add("asset_inventory_task",
            task_id=16002, task_code="PD2026-0002",
            task_name="机械与材料工程学院 2026 年设备盘点（模拟电子实验室）",
            lab_id=2, checker_user_id=u("ai_are_clerk101"), verifier_user_id=u("ai_are_schclerk"),
            baseline_version=1, baseline_locked_at=D(2026, 10, 20, 9, 0), version=2,
            college_id=1, task_status="COMPLETED", planned_date=DD(2026, 10, 20),
            started_at=D(2026, 10, 20, 9, 0), completed_at=D(2026, 10, 30, 16, 0),
            completed_by=u("ai_are_schclerk"), remark="含一台盘亏，差异继续追踪",
            create_by="ai_are_clerk101", create_time=D(2026, 10, 19, 9, 0),
            update_by="ai_are_schclerk", update_time=D(2026, 10, 30, 16, 0), del_flag="0")
    base2 = {8011: "ON_LOAN", 8019: "FAULT", 8020: "STOPPED", 8021: "STOPPED"}
    for dev in lab2:
        info = ctx.device(dev)
        missing = dev == 8021
        ctx.add("asset_inventory_item",
                item_id=next_item, task_id=16002, device_id=dev, expected_lab_id=2,
                baseline_asset_code=info["asset_code"], baseline_device_name=info["name"],
                baseline_lab_id=2, baseline_department_id=101,
                baseline_keeper_user_id=info["keeper"], baseline_location=info["location"],
                baseline_device_status=base2.get(dev, "IN_USE"),
                baseline_custody_status="RECEIVED", baseline_lifecycle_status="REGISTERED",
                baseline_service_status="READY", baseline_open_scope="COLLEGE",
                baseline_captured_at=D(2026, 10, 20, 9, 0),
                actual_status="MISSING" if missing else "FOUND",
                actual_location=None if missing else info["location"],
                actual_keeper_user_id=None if missing else info["keeper"],
                checked_at=D(2026, 10, 22, 10, 0), checker_user_id=u("ai_are_clerk101"),
                check_note="现场未找到" if missing else "账实相符",
                verify_status="DISCREPANCY" if missing else "CONFIRMED",
                verifier_user_id=u("ai_are_schclerk"), verified_at=D(2026, 10, 23, 10, 0),
                verify_note="确认盘亏" if missing else "复核一致", frozen=0,
                restriction_id=None, version=2, remark=None)
        item_map[dev] = next_item
        next_item += 1

    ctx.add("asset_inventory_discrepancy",
            discrepancy_id=16304, task_id=16002, item_id=item_map[8021], device_id=8021,
            discrepancy_type="MISSING", status="RESOLVING", proposed_resolution="LOSS_DISPOSAL",
            basis="盘点未找到，保管人确认遗失", handling_ref_type="PENDING_LOSS",
            handling_ref_id=LOSS + 1, handling_ref_code="LS2026-0002", resolved_by=None,
            resolved_at=None, resolution_note=None, surplus_asset_code=None,
            surplus_device_name=None, surplus_model=None, surplus_serial_no=None,
            surplus_location=None, owner_hint="保管人 teacher10", version=5,
            proposed_by=u("ai_are_clerk101"), proposed_at=D(2026, 10, 25, 9, 0),
            resolution="LOSS_DISPOSAL", handled_by=u("ai_are_clerk101"),
            handled_at=D(2026, 11, 10, 9, 0), remark=None,
            approve_remark="校级批准损失认定，转入 LOSS 处置",
            create_by="ai_are_clerk101", create_time=D(2026, 10, 25, 9, 0),
            update_by="ai_are_schappr", update_time=D(2026, 11, 26, 10, 0))

    ctx.add("asset_inventory_task",
            task_id=16003, task_code="PD2026-0003",
            task_name="环境与化学工程学院 2026 年设备盘点（数字系统实验室，草稿）",
            lab_id=3, checker_user_id=u("ai_are_clerk101"), verifier_user_id=u("ai_are_schclerk"),
            baseline_version=0, baseline_locked_at=None, version=1, college_id=1,
            task_status="DRAFT", planned_date=DD(2026, 12, 15), started_at=None,
            completed_at=None, completed_by=None, remark="待下达基准",
            create_by="ai_are_clerk101", create_time=D(2026, 11, 29, 9, 0),
            update_by="ai_are_clerk101", update_time=D(2026, 11, 29, 9, 0), del_flag="0")

    ctx.add("asset_inventory_pending_loss",
            loss_id=LOSS, loss_code="LS2026-0001", task_id=16001, item_id=item_map[8003],
            discrepancy_id=16302, device_id=8003, asset_code=ctx.device(8003)["asset_code"],
            device_name=ctx.device(8003)["name"], lab_id=1, department_id=101,
            keeper_user_id=ctx.device(8003)["keeper"], location=ctx.device(8003)["location"],
            purchase_price=money(ctx.device(8003)["price"]), status="PENDING_LOSS",
            disposal_id=None, loss_confirmed_at=None, written_off_at=None,
            approved_by=u("ai_are_schappr"), approved_at=D(2026, 11, 29, 9, 0),
            cancelled_by=None, cancelled_at=None, cancel_reason=None, version=2,
            create_by="ai_are_clerk101", create_time=D(2026, 11, 29, 9, 0),
            update_by="ai_are_schappr", update_time=D(2026, 11, 29, 9, 0))
    ctx.add("asset_inventory_pending_loss",
            loss_id=LOSS + 1, loss_code="LS2026-0002", task_id=16002, item_id=item_map[8021],
            discrepancy_id=16304, device_id=8021, asset_code=ctx.device(8021)["asset_code"],
            device_name=ctx.device(8021)["name"], lab_id=2, department_id=101,
            keeper_user_id=ctx.device(8021)["keeper"], location=ctx.device(8021)["location"],
            purchase_price=money(ctx.device(8021)["price"]), status="LOSS_CONFIRMED",
            disposal_id=17002, loss_confirmed_at=D(2026, 11, 26, 10, 0), written_off_at=None,
            approved_by=u("ai_are_schappr"), approved_at=D(2026, 11, 26, 10, 0),
            cancelled_by=None, cancelled_at=None, cancel_reason=None, version=3,
            create_by="ai_are_clerk101", create_time=D(2026, 10, 30, 9, 0),
            update_by="ai_are_schappr", update_time=D(2026, 11, 26, 10, 0))

    spec = inventory_evidence(16001, "PD2026-0001", "png")
    ctx.files.append(spec)
    ctx.add("asset_inventory_evidence",
            evidence_id=16601, task_id=16001, item_id=item_map[8003], discrepancy_id=16302,
            file_name="盘亏现场照片.png", storage_path=spec.key, file_size=spec.size,
            file_hash=spec.sha256, content_type=spec.content_type,
            uploaded_by=u("ai_are_clerk101"), create_by="ai_are_clerk101",
            create_time=D(2026, 11, 27, 10, 30), del_flag="0")
    spec = inventory_evidence(16002, "PD2026-0002", "pdf")
    ctx.files.append(spec)
    ctx.add("asset_inventory_evidence",
            evidence_id=16602, task_id=16002, item_id=None, discrepancy_id=16304,
            file_name="盘点表签认页.pdf", storage_path=spec.key, file_size=spec.size,
            file_hash=spec.sha256, content_type=spec.content_type,
            uploaded_by=u("ai_are_schclerk"), create_by="ai_are_schclerk",
            create_time=D(2026, 10, 30, 16, 0), del_flag="0")

    # 位置纠错（P7 LOCATION_FIX）+ 设备最终位置
    ctx.add("asset_custody_change",
            change_id=15010, change_code="BG2026-0010", device_id=8002, registration_id=5102,
            change_type="LOCATION_FIX", from_lab_id=1, to_lab_id=1,
            from_location="A1-02 台位", to_location="A1-09 台位",
            from_keeper_user_id=u("teacher18"), to_keeper_user_id=u("teacher18"),
            reason="盘点发现位置不符，按 LOCATION_FIX 纠错", status="COMPLETED", version=2,
            initiated_by=u("ai_are_clerk101"), initiated_at=D(2026, 11, 27, 15, 0),
            submitted_by=u("ai_are_clerk101"), submitted_at=D(2026, 11, 27, 15, 0),
            approved_by=None, approved_at=None, handover_by=m.manager_of(1),
            handover_at=D(2026, 11, 28, 9, 0),
            handover_note="位置文字纠错，不改变实验室与保管人",
            received_by=u("teacher18"), received_at=D(2026, 11, 28, 10, 0),
            reject_reason=None, rejected_by=None, rejected_at=None, corrected_from_id=None,
            active_marker=None, create_by="ai_are_clerk101",
            create_time=D(2026, 11, 27, 15, 0), update_by="ai_are_clerk101",
            update_time=D(2026, 11, 28, 10, 0))
    ctx.add("asset_device_custody",
            custody_id=15251, device_id=8002, from_lab_id=1, to_lab_id=1,
            from_location="A1-02 台位", to_location="A1-09 台位",
            from_keeper_user_id=u("teacher18"), to_keeper_user_id=u("teacher18"),
            source_type="LOCATION_FIX", source_id=15010, source_code="BG2026-0010",
            change_reason="盘点位置纠错", changed_by=m.manager_of(1),
            changed_at=D(2026, 11, 28, 10, 0), remark="不改变实验室/学院/保管人")
    ctx.update("update asset_device set location=%s where device_id=%s", ("A1-09 台位", 8002))

    # 盘亏设备：INVENTORY_LOSS 限制 + STOPPED（保留占用，不释放借用）
    for dev, loss_id, when in ((8003, LOSS, D(2026, 11, 29, 9, 0)),
                               (8021, LOSS + 1, D(2026, 11, 26, 10, 0))):
        rid = 5100 if dev == 8003 else 5101
        ctx.add("asset_device_restriction",
                restriction_id=rid, device_id=dev, source_type="INVENTORY_LOSS",
                source_id=loss_id, restriction_code="INVENTORY_LOSS",
                reason="盘亏待损失认定/核销，暂停使用与调拨", started_at=when,
                started_by="ai_are_schclerk", active_marker=0, released_at=None,
                released_by=None, release_basis=None, create_by="ai_are_schappr",
                create_time=when, update_by="ai_are_schappr", update_time=when)
    ctx.update("update asset_device set service_status='STOPPED', status_reason=%s "
               "where device_id=%s", ("盘亏待核销", 8003))

    ctx.scenario("A19", "盘点：IN_PROGRESS（基准冻结/漂移/LOCATION/MISSING/DAMAGED + pending_loss）"
                        "、COMPLETED、DRAFT", task="PD2026-0001/0002/0003")
    ctx.ref("inventory", "main", "PD2026-0001")
    ctx.ref("pending_loss", "main", "LS2026-0001")


# --------------------------------------------------------------------------- 处置


def _disposals(ctx: Context) -> None:
    m = ctx.master
    u = m.u
    inst, task, evt = DTI, DTT, DTE
    dev_evt, dho = DEVT, DHO
    disposal_plan = [
        dict(id=17001, dev=8042, mode="SCRAP", source_type="MANUAL", source_id=None,
             source_code=None, applicant="teacher08", appraiser="lab_manager07",
             submitter="teacher08", status="WRITTEN_OFF",
             node_times=[D(2026, 9, 24, 10, 0), D(2026, 9, 25, 10, 0)],
             reason="使用 13 年，故障频繁、维修成本超过残值",
             appraisal="外壳锈蚀、电源模块损坏，不具维修价值", residual=money("0.00"),
             handover=True, writeoff=D(2026, 9, 30, 10, 0)),
        dict(id=17002, dev=8021, mode="LOSS", source_type="INVENTORY", source_id=LOSS + 1,
             source_code="LS2026-0002", applicant="ai_are_clerk101", appraiser="lab_manager02",
             submitter="ai_are_clerk101", status="LOSS_CONFIRMED",
             node_times=[D(2026, 11, 20, 10, 0), D(2026, 11, 26, 10, 0)],
             reason="盘点确认盘亏，按损失认定处理", appraisal="现场与周边均未找到，责任调查完成",
             residual=None, handover=False, writeoff=None),
        dict(id=17003, dev=8043, mode="SCRAP", source_type="MANUAL", source_id=None,
             source_code=None, applicant="teacher17", appraiser="lab_manager08",
             submitter="teacher17", status="APPROVED",
             node_times=[D(2026, 11, 20, 9, 0), D(2026, 11, 24, 9, 0)],
             reason="技术淘汰，备件停产", appraisal="输出频率漂移，厂商已停止支持",
             residual=money("500.00"), handover=False, writeoff=None),
        dict(id=17004, dev=8020, mode="LOSS", source_type="LOAN", source_id=11009,
             source_code="JJ2026-0009", applicant="teacher10", appraiser="lab_manager02",
             submitter="teacher10", status="LOSS_CONFIRMED",
             node_times=[D(2026, 10, 8, 10, 0), D(2026, 10, 10, 10, 0)],
             reason="借出后遗失，学校损失认定", appraisal="借用人报告遗失，责任调查完成",
             residual=None, handover=False, writeoff=None),
    ]
    for d in disposal_plan:
        dev = d["dev"]
        college = m.college_of_lab(ctx.device(dev)["lab"])
        college_actor = u("ai_are_appr102") if college == 2 else u("ai_are_appr101")
        applicant = u(d["applicant"])
        appraiser = u(d["appraiser"])
        submitter = u(d["submitter"])
        ctx.add("asset_disposal",
                disposal_id=d["id"], disposal_code="CZ2026-%04d" % (d["id"] - 17000),
                device_id=dev, disposal_mode=d["mode"], source_type=d["source_type"],
                source_id=d["source_id"], source_code=d["source_code"],
                applicant_user_id=applicant, submitted_by_user_id=submitter,
                appraiser_user_id=appraiser, reason=d["reason"], applicant_note="按学校处置流程办理",
                asset_code=ctx.device(dev)["asset_code"], device_name=ctx.device(dev)["name"],
                lab_id=ctx.device(dev)["lab"], college_id=college,
                keeper_user_id=ctx.device(dev)["keeper"],
                purchase_price=money(ctx.device(dev)["price"]),
                appraisal_basis="技术状态与维修记录", appraisal_conclusion=d["appraisal"],
                appraisal_at=d["node_times"][0] - timedelta(days=6),
                appraisal_residual_amount=d["residual"],
                liability_basis="借用人书面说明与调查记录" if d["mode"] == "LOSS" else None,
                status=d["status"], approval_instance_id=inst,
                college_approved_by=college_actor, college_approved_at=d["node_times"][0],
                school_approved_by=u("ai_are_schappr"), school_approved_at=d["node_times"][1],
                loss_confirmed_at=(d["node_times"][1] if d["mode"] == "LOSS" else None),
                writeoff_record_id=(6011 if d["id"] == 17001 else None),
                writeoff_amount=(money(ctx.device(dev)["price"]) if d["id"] == 17001 else None),
                writeoff_voucher=("HX-2026-0928-01" if d["id"] == 17001 else None),
                writeoff_by=(u("ai_are_finance") if d["id"] == 17001 else None),
                writeoff_at=d["writeoff"],
                writeoff_note=("按资产原值全额核销（残值 0），凭证齐全" if d["id"] == 17001 else None),
                cancel_reason=None, cancel_requested_by=None, cancel_requested_at=None,
                cancel_decided_by=None, cancel_decided_at=None, cancel_decision=None,
                cancel_comment=None, reject_reason=None,
                active_marker=d["id"] if d["status"] in ("WRITTEN_OFF", "LOSS_CONFIRMED") else 0,
                version=5, create_by=d["applicant"],
                create_time=d["node_times"][0] - timedelta(days=12),
                update_by="ai_are_schappr",
                update_time=d["writeoff"] or d["node_times"][1], del_flag="0")

        ctx.add("asset_approval_instance",
                instance_id=inst, business_type="DISPOSAL", business_id=d["id"],
                business_version=0, version_id=0, policy_key="DISPOSAL_DEFAULT_V1",
                status="APPROVED", current_node_index=1, node_count=2,
                create_by=d["applicant"], create_time=d["node_times"][0] - timedelta(days=10),
                update_by="ai_are_schappr", update_time=d["node_times"][1])
        for idx, node in enumerate(("COLLEGE", "SCHOOL")):
            actor = college_actor if node == "COLLEGE" else u("ai_are_schappr")
            ctx.add("asset_approval_task",
                    task_id=task, instance_id=inst, node_index=idx, node_code=node,
                    node_name="学院批准" if node == "COLLEGE" else "校级批准",
                    required_role=("asset_college_approver" if node == "COLLEGE"
                                   else "asset_school_approver"),
                    scope_type="COLLEGE" if node == "COLLEGE" else "SCHOOL",
                    scope_id=college if node == "COLLEGE" else 0,
                    assignee_user_id=actor, status="APPROVED", decision_comment="同意处置",
                    decided_by=actor, decided_at=d["node_times"][idx], version=0,
                    create_time=d["node_times"][0] - timedelta(days=10),
                    reassigned_from_user_id=None, reassign_reason=None, reassign_count=0)
            ctx.add("asset_approval_event",
                    event_id=evt, instance_id=inst, task_id=task, action="APPROVE",
                    from_status="PENDING", to_status="APPROVED", actor_user_id=actor,
                    acting_user_id=actor, principal_user_id=None, delegation_id=None,
                    comment="同意处置", create_time=d["node_times"][idx])
            task += 1
            evt += 1
        inst += 1

        actions = [
            ("CREATE", None, "DRAFT", applicant, d["node_times"][0] - timedelta(days=12)),
            ("APPRAISE", "DRAFT", "DRAFT", appraiser, d["node_times"][0] - timedelta(days=6)),
            ("SUBMIT", "DRAFT", "IN_REVIEW", submitter, d["node_times"][0] - timedelta(days=4)),
            ("DECIDE", "IN_REVIEW", "IN_REVIEW", college_actor, d["node_times"][0]),
            ("DECIDE", "IN_REVIEW", "APPROVED" if d["mode"] == "SCRAP" else "LOSS_CONFIRMED",
             u("ai_are_schappr"), d["node_times"][1]),
        ]
        if d["handover"]:
            actions += [
                ("HANDOVER", "APPROVED", "APPROVED", u("ai_are_schclerk"), D(2026, 9, 28, 10, 0)),
                ("CONFIRM_EXIT", "APPROVED", "PHYSICAL_EXITED",
                 m.manager_of(ctx.device(dev)["lab"]), D(2026, 9, 28, 15, 0)),
                ("WRITEOFF", "PHYSICAL_EXITED", "WRITTEN_OFF", u("ai_are_finance"),
                 D(2026, 9, 30, 10, 0)),
            ]
        for action, frm, to, actor, when in actions:
            ctx.add("asset_disposal_event",
                    event_id=dev_evt, disposal_id=d["id"], action=action, from_status=frm,
                    to_status=to, actor_user_id=actor, actor_name=None, note=None,
                    create_by="demo-ops", create_time=when)
            dev_evt += 1

        if d["handover"]:
            ctx.add("asset_disposal_handover",
                    handover_id=dho, disposal_id=d["id"], handover_method="RECYCLE",
                    receiver_type="UNIT", receiver_name="市电子废弃物回收中心",
                    receiver_contact="021-00000000", receiver_user_id=None, quantity=1,
                    residual_amount=money("0.00"), voucher_no="HS-2026-0928-01",
                    evidence_note="实物交接单与回收凭证齐全",
                    handed_by_user_id=u("ai_are_schclerk"), handed_by="ai_are_schclerk",
                    handed_at=D(2026, 9, 28, 10, 0), handover_status="CONFIRMED",
                    confirmed_by_user_id=m.manager_of(ctx.device(dev)["lab"]),
                    confirmed_by="lab_manager07", confirmed_at=D(2026, 9, 28, 15, 0),
                    confirm_note="清点无误", version=1, create_by="ai_are_schclerk",
                    create_time=D(2026, 9, 28, 10, 0), update_by="lab_manager07",
                    update_time=D(2026, 9, 28, 15, 0))
            dho += 1
            ctx.add("asset_finance_record",
                    record_id=6011, record_code="CW2026-6201", record_kind="WRITEOFF",
                    registration_id=None, device_id=dev, disposal_id=d["id"],
                    procurement_id=None, contract_id=None, fund_project_id=None,
                    amount=money(ctx.device(dev)["price"]), occurred_at=DD(2026, 9, 30),
                    external_ref="HX-2026-0928-01", evidence_note="报废核销（按资产原值全额，残值 0）",
                    status="CONFIRMED", prepared_by=u("ai_are_finance"),
                    prepared_at=D(2026, 9, 30, 9, 0), confirmed_by=u("ai_are_finance"),
                    confirmed_at=D(2026, 9, 30, 10, 0), confirm_comment="核销凭证齐全",
                    version=1, create_by="ai_are_finance",
                    create_time=D(2026, 9, 30, 9, 0), update_by="ai_are_finance",
                    update_time=D(2026, 9, 30, 10, 0))

    ctx.update("update asset_device set lifecycle_status='RETIRED', device_status='SCRAPPED', "
               "service_status='STOPPED', status_reason=%s, update_time=%s where device_id=%s",
               ("已报废并完成财务核销", D(2026, 9, 30, 10, 0), 8042))
    for dev in (8020, 8021, 8043):
        ctx.update("update asset_device set lifecycle_status='DISPOSAL_PENDING', "
                   "service_status='STOPPED', status_reason=%s where device_id=%s",
                   ("处置/盘亏进行中，暂停使用", dev))
    # 借出后遗失：保留 LOAN_EXCEPTION 限制直到财务核销（不伪造归还）
    ctx.add("asset_device_restriction",
            restriction_id=5115, device_id=8020, source_type="LOAN_EXCEPTION",
            source_id=11009, restriction_code="LOAN_LOSS",
            reason="借出后遗失，损失认定中", started_at=D(2026, 9, 25, 9, 0),
            started_by="lab_manager02", active_marker=0, released_at=None, released_by=None,
            release_basis=None, create_by="lab_manager02",
            create_time=D(2026, 9, 25, 9, 0), update_by="lab_manager02",
            update_time=D(2026, 10, 10, 10, 0))
    ctx.update("update asset_loan set loan_status='CLOSED_LOSS', actual_return_time=NULL, "
               "liability_status='OPEN' where loan_id=11009")

    ctx.scenario("A20", "处置：SCRAP 全链 RETIRED+WRITEOFF；LOSS_CONFIRMED 待核销；APPROVED 待交出",
                 disposal="CZ2026-0001..0004")
    ctx.ref("disposal", "scrap", "CZ2026-0001")


# --------------------------------------------------------------------------- 安全


def _safety(ctx: Context) -> None:
    m = ctx.master
    u = m.u
    items = ctx.db.select(
        "select item_id, item_name from asset_safety_item where enabled='0' order by sort_no, item_id")
    if not items:
        raise SystemExit("缺少 asset_safety_item 模板")

    import json as _json

    def items_json(fails: dict[int, str]) -> str:
        payload = [{"itemId": int(it["item_id"]), "itemName": it["item_name"],
                    "passed": int(it["item_id"]) not in fails,
                    "remark": fails.get(int(it["item_id"]), "")} for it in items]
        return _json.dumps(payload, ensure_ascii=False)

    checks = [
        (18001, 8027, DD(2026, 12, 3), "PLANNED", "PENDING", {}, 190,
         "季度安全检查：电气、防护罩与消防通道", None),
        (18002, 8051, DD(2026, 11, 18), "SUBMITTED", "PASS", {}, 190, None, D(2026, 11, 18, 10, 0)),
        (18003, 8047, DD(2026, 11, 12), "SUBMITTED", "ISSUE",
         {9: "防护罩固定螺栓缺失，急停按钮标识不清"}, 190, None, D(2026, 11, 12, 10, 0)),
        (18004, 8048, DD(2026, 11, 14), "SUBMITTED", "ISSUE",
         {7: "电源插座无漏电保护，接地电阻超标"}, 190, None, D(2026, 11, 14, 10, 0)),
        (18005, 8049, DD(2026, 11, 16), "SUBMITTED", "ISSUE",
         {10: "采样管路接头渗漏"}, 190, None, D(2026, 11, 16, 10, 0)),
        (18006, 8050, DD(2026, 10, 20), "SUBMITTED", "ISSUE",
         {8: "线路老化，插头有烧蚀痕迹"}, 190, None, D(2026, 10, 20, 10, 0)),
        (18007, 8028, DD(2026, 11, 25), "SUBMITTED", "ISSUE",
         {9: "激光防护罩联锁失效，存在灼伤风险"}, 190, None, D(2026, 11, 25, 10, 0)),
    ]
    for cid, dev, cdate, status, result, fails, checker, plan_note, submitted in checks:
        ctx.add("asset_safety_check",
                check_id=cid, check_code="AQ2026-%04d" % (cid - 18000), device_id=dev,
                check_date=cdate, checker_user_id=u("ai_are_inspector"), result=result, status=status,
                items_json="[]" if status == "PLANNED" else items_json(fails), remark=None,
                plan_note=plan_note,
                planned_at=D(2026, 11, 30, 9, 0) if status == "PLANNED" else None,
                version=1, create_by="ai_are_inspector",
                create_time=D(2026, 11, 30, 9, 0) if status == "PLANNED" else submitted,
                update_by="ai_are_inspector",
                update_time=submitted or D(2026, 11, 30, 9, 0), del_flag="0")

    issues = [
        dict(id=18101, check=18003, dev=8047, severity="HIGH", status="OPEN", owner=None,
             desc="防护罩固定螺栓缺失，急停按钮标识不清", due=DD(2026, 12, 5)),
        dict(id=18102, check=18004, dev=8048, severity="HIGH", status="ASSIGNED", owner="technician01",
             desc="电源插座无漏电保护，接地电阻超标", due=DD(2026, 12, 8)),
        dict(id=18103, check=18005, dev=8049, severity="NORMAL", status="WAIT_RECHECK",
             owner="technician01", desc="采样管路接头渗漏", due=DD(2026, 11, 28)),
        dict(id=18104, check=18006, dev=8050, severity="MEDIUM", status="CLOSED",
             owner="technician01", desc="线路老化，插头有烧蚀痕迹", due=DD(2026, 10, 31)),
        dict(id=18105, check=18007, dev=8028, severity="CRITICAL", status="ASSIGNED",
             owner="technician01", desc="激光防护罩联锁失效，存在灼伤风险", due=DD(2026, 12, 2)),
    ]
    for it in issues:
        closed = it["status"] == "CLOSED"
        warned = it["status"] == "WAIT_RECHECK"
        assigned = it["status"] in ("ASSIGNED", "WAIT_RECHECK", "CLOSED")
        paused = it["id"] == 18105
        ctx.add("asset_safety_issue",
                issue_id=it["id"], check_id=it["check"], device_id=it["dev"],
                description=it["desc"], severity=it["severity"], status=it["status"],
                owner_user_id=u(it["owner"]) if it["owner"] else None, due_date=it["due"],
                closed_at=D(2026, 11, 26, 15, 0) if closed else None,
                close_remark="复查通过，隐患消除" if closed else None, version=3,
                severity_reason="按安全检查分级标准判定", assigned_by="ai_are_inspector",
                assigned_at=(D(2026, 10, 21, 10, 0) if it["id"] == 18104 else
                             D(2026, 11, 15, 10, 0) if it["id"] == 18102 else
                             D(2026, 11, 16, 11, 0) if it["id"] == 18103 else
                             D(2026, 11, 25, 11, 0) if paused else None),
                assign_note="请按期完成整改并提交证据",
                rectify_started_at=(D(2026, 10, 22, 9, 0) if it["id"] == 18104 else
                                    D(2026, 11, 20, 9, 0) if it["id"] == 18103 else None),
                rectification_note=("更换线路与插座，测量接地电阻合格" if closed else
                                    "更换渗漏接头并做压力测试" if warned else None),
                rectification_at=(D(2026, 11, 24, 15, 0) if warned else
                                  D(2026, 11, 24, 10, 0) if closed else None),
                rectification_by=u(it["owner"]) if assigned else None,
                rectification_by_name="维修人员" if assigned else None,
                rework_count=1 if closed else 0,
                recheck_by=u("ai_are_inspector") if closed else None,
                recheck_by_name="安全检查员" if closed else None,
                recheck_at=D(2026, 11, 26, 15, 0) if closed else None,
                recheck_note=("首次复查发现接地标识仍缺失，退回整改；第二次复查通过"
                              if closed else None),
                paused="1" if paused else "0",
                pause_reason="联锁失效，紧急暂停使用" if paused else None,
                paused_at=D(2026, 11, 25, 11, 0) if paused else None,
                pause_restriction_id=(5102 if paused else None),
                maintenance_order_id=None, void_reason=None, voided_by=None, voided_at=None,
                create_by="ai_are_inspector",
                create_time=(D(2026, 10, 20, 10, 0) if it["id"] == 18104 else
                             D(2026, 11, 25, 10, 0) if it["id"] == 18105 else
                             D(2026, 11, 16, 10, 0)),
                update_by="ai_are_inspector",
                update_time=(D(2026, 11, 26, 15, 0) if closed else
                             D(2026, 11, 25, 11, 0) if paused else
                             D(2026, 11, 24, 15, 0) if warned else
                             D(2026, 11, 16, 11, 0)), del_flag="0")

    ctx.add("asset_device_restriction",
            restriction_id=5102, device_id=8028, source_type="SAFETY", source_id=18105,
            restriction_code="SAFETY_ISSUE_CRITICAL",
            reason="激光防护罩联锁失效，紧急暂停使用", started_at=D(2026, 11, 25, 11, 0),
            started_by="ai_are_inspector", active_marker=0, released_at=None, released_by=None,
            release_basis=None, create_by="ai_are_inspector",
            create_time=D(2026, 11, 25, 11, 0), update_by="ai_are_inspector",
            update_time=D(2026, 11, 25, 11, 0))

    sev = SEV
    event_plan = [
        (18101, "REGISTER", None, "OPEN", 190, D(2026, 11, 12, 10, 0)),
        (18102, "REGISTER", None, "OPEN", 190, D(2026, 11, 14, 10, 0)),
        (18102, "ASSIGN", "OPEN", "ASSIGNED", 190, D(2026, 11, 15, 10, 0)),
        (18103, "REGISTER", None, "OPEN", 190, D(2026, 11, 16, 10, 0)),
        (18103, "ASSIGN", "OPEN", "ASSIGNED", 190, D(2026, 11, 16, 11, 0)),
        (18103, "START", "ASSIGNED", "RECTIFYING", 6, D(2026, 11, 20, 9, 0)),
        (18103, "SUBMIT", "RECTIFYING", "WAIT_RECHECK", 6, D(2026, 11, 24, 15, 0)),
        (18104, "REGISTER", None, "OPEN", 190, D(2026, 10, 20, 10, 0)),
        (18104, "ASSIGN", "OPEN", "ASSIGNED", 190, D(2026, 10, 21, 10, 0)),
        (18104, "START", "ASSIGNED", "RECTIFYING", 6, D(2026, 10, 22, 9, 0)),
        (18104, "SUBMIT", "RECTIFYING", "WAIT_RECHECK", 6, D(2026, 10, 24, 15, 0)),
        (18104, "RECHECK_REJECT", "WAIT_RECHECK", "REWORK", 190, D(2026, 11, 20, 10, 0)),
        (18104, "SUBMIT", "REWORK", "WAIT_RECHECK", 6, D(2026, 11, 24, 10, 0)),
        (18104, "RECHECK_PASS", "WAIT_RECHECK", "CLOSED", 190, D(2026, 11, 26, 15, 0)),
        (18105, "REGISTER", None, "OPEN", 190, D(2026, 11, 25, 10, 0)),
        (18105, "PAUSE", "OPEN", "ASSIGNED", 190, D(2026, 11, 25, 11, 0)),
    ]
    for issue_id, action, frm, to, actor, when in event_plan:
        ctx.add("asset_safety_issue_event",
                event_id=sev, issue_id=issue_id, action=action, from_status=frm, to_status=to,
                actor_id=u("ai_are_inspector") if actor == 190 else u("technician01"), actor_name="安全检查员" if actor == 190 else "维修人员",
                note=None, payload=None, create_time=when)
        sev += 1

    ctx.add("asset_safety_impact",
            impact_id=IMP, issue_id=18105, device_id=8028, source_kind="RESERVATION",
            source_id=10007, source_code="YY2026-0007", status_snapshot="APPROVED",
            responsible_user_id=u("student07"), responsible_name=None,
            plan_end=D(2026, 12, 9, 11, 0), note="已通知申请人取消或改期",
            handled_by=None, handled_at=None, handling_note=None,
            create_time=D(2026, 11, 25, 11, 0))

    photo_plan = [
        (18101, "FINDING", "YH2026-0001"), (18102, "FINDING", "YH2026-0002"),
        (18103, "FINDING", "YH2026-0003"), (18103, "RECTIFY", "YH2026-0003"),
        (18104, "FINDING", "YH2026-0004"), (18104, "RECTIFY", "YH2026-0004"),
        (18104, "RECHECK", "YH2026-0004"), (18105, "FINDING", "YH2026-0005"),
    ]
    att = ATT
    for issue_id, phase, code in photo_plan:
        spec = safety_photo(issue_id, phase, code)
        ctx.files.append(spec)
        ctx.add("asset_safety_issue_attachment",
                attachment_id=att, issue_id=issue_id, phase=phase,
                file_name="%s_%s.png" % (code, phase.lower()), storage_path=spec.key,
                file_size=spec.size, file_hash=spec.sha256, content_type=spec.content_type,
                uploaded_by=u("ai_are_inspector") if phase != "RECTIFY" else u("technician01"),
                uploaded_at=D(2026, 11, 26, 10, 0), del_flag="0", create_by="demo-safety",
                create_time=D(2026, 11, 26, 10, 0), update_by="demo-safety",
                update_time=D(2026, 11, 26, 10, 0))
        att += 1

    ctx.update("update asset_device set service_status='STOPPED', status_reason=%s "
               "where device_id=%s", ("安全紧急暂停：激光防护联锁失效", 8028))

    ctx.scenario("A21", "安全：PLANNED 检查、SUBMITTED 检查、隐患 OPEN/ASSIGNED/WAIT_RECHECK/"
                        "CLOSED（退回复改 rework_count=1）、CRITICAL 紧急暂停限制生效",
                 check="AQ2026-0001..0007", issue="YH2026-0001..0005")
    ctx.ref("safety", "pause", "YH2026-0005")


# --------------------------------------------------------------------------- 普通停用（hold）


def _holds(ctx: Context) -> None:
    m = ctx.master
    ctx.add("asset_device_hold",
            hold_id=HOLD, device_id=8044, hold_source="STOP_USE",
            hold_reason="实验室改造期间暂停使用", lab_id=8, college_id=2,
            started_by_user_id=m.manager_of(8), started_by="lab_manager08",
            started_at=D(2026, 11, 10, 9, 0), released_by_user_id=None, released_by=None,
            released_at=None, release_basis=None, active_marker=0, version=1,
            create_by="lab_manager08", create_time=D(2026, 11, 10, 9, 0),
            update_by="lab_manager08", update_time=D(2026, 11, 10, 9, 0))
    ctx.add("asset_device_hold",
            hold_id=HOLD + 1, device_id=8051, hold_source="STOP_USE",
            hold_reason="临时停用检查光路", lab_id=14, college_id=4,
            started_by_user_id=m.manager_of(14), started_by="lab_manager14",
            started_at=D(2026, 10, 8, 9, 0), released_by_user_id=m.manager_of(14),
            released_by="lab_manager14", released_at=D(2026, 10, 12, 15, 0),
            release_basis="检查完成，原因消除", active_marker=HOLD + 1, version=2,
            create_by="lab_manager14", create_time=D(2026, 10, 8, 9, 0),
            update_by="lab_manager14", update_time=D(2026, 10, 12, 15, 0))
    ctx.update("update asset_device set service_status='STOPPED', status_reason=%s "
               "where device_id=%s", ("普通停用：实验室改造", 8044))
    ctx.scenario("A22", "普通停用与恢复：hold 有效/已释放（与维修/安全/校准限制分开）",
                 device="JY2025-0044 / JY2026-0051")





