"""P9 平台 Worker 正式验收：SCRAP 完整退出核销 + LOSS（P8 盘亏 / 借出后遗失）→ 核销。

这条任务在验什么
--------------
P9 契约（implementation-plan.md「P9」+「### P9 契约」）要求：

* 普通停用不是报废；恢复只解除普通停用（本任务不重复 P9 pytest 已覆盖的停用分支，
  Worker 聚焦「处置两条路线 + 实物退出 + 财务核销」的页面证据）；
* SCRAP：申请 → 鉴定 → 学院批准 → 学校批准 → 实物交出 → **独立确认退出** → 财务核销；
  审批通过只进 DISPOSAL_PENDING，未核销不可用，核销后才 RETIRED；
* LOSS：P8 的 PENDING_LOSS 只是来源，创建处置**不得改名**；校级认定同一事务推进
  LOSS_CONFIRMED（盘亏来源回填 disposal_id）；关联借用原子转 CLOSED_LOSS、释放该笔占用、
  赔偿责任 OPEN；LOSS 不生成任何 handover 行；
* 财务核销只由 asset_finance 做；核销只记录金额与凭证，不对接银行/财政；
  盘亏核销后 pending_loss=WRITTEN_OFF、INVENTORY_LOSS 释放、差异 RESOLVED。

两条用例（同一任务、按 case_no 串行；mutates=True，每条开始前库会恢复）：

    用例 A（P9-01 SCRAP 完整退出核销）
        clerk101 页面建 SCRAP 草稿（专用夹具 D01）→ 由 lab_manager01 鉴定
        → clerk101 页面提交 → appr101 学院批准 → schappr 校级批准（DIOSPOSAL_PENDING）
        → schclerk 页面实物交出（handover PENDING）→ lab_manager01 独立确认退出（PHYSICAL_EXITED）
        → finance 页面核销（WRITTEN_OFF / device RETIRED / 一条 WRITEOFF 记录）。
        负向：交出人不能自己确认（DB 断言 confirmed_by != handed_by）；未核销 asset 不可用。

    用例 B（P9-02 盘亏→LOSS 与借出遗失→CLOSED_LOSS）
        B1：P8 API 在**专用 2 台夹具实验室**建任务/基准/自盘/复核/差异/校级批准/衔接/完成
            （专用夹具预期：基准 2 行），得到 PENDING_LOSS；断言创建 LOSS 前仍是 PENDING_LOSS；
            clerk101 页面建 LOSS（关联盘点盘亏）→ 鉴定 → 提交 → 学院 → 校级 → LOSS_CONFIRMED
            → finance 核销；断言 pending_loss WRITTEN_OFF、INVENTORY_LOSS 释放、差异 RESOLVED、
            device RETIRED、无 handover 行。
        B2：student01 经 API 借出 D02（BORROWED）；clerk101 页面建 LOSS（关联在借借用）
            → 鉴定/提交/学院/校级 → 借用在同事务 CLOSED_LOSS（actual_return_time 为空、
            liability_status=OPEN、该笔 LOAN 占用释放）；finance 核销后责任仍 OPEN；
            schclerk API 登记追偿 RESOLVED。

为什么复用 create_worker_cases_p8 的 Builder
----------------------------------------
平台的步骤/元素/幂等/冻结/证据/轮询逻辑在 P8 已验证；本脚本只替换 PAGES/ELEMENTS/
CASE_SPECS 与业务步骤，避免复制 2000 行平台胶水后两边漂移。**不改 P8 脚本**。

已知平台行为（沿用 P5—P8）
------------------------
1) ASSERT_RESPONSE 收不到页面 axios 的 POST → 页面写操作只用「弹窗关闭 + DB 断言」。
2) DB 类步骤必须挂在已登录并导航过站内页面的会话上 → DB_SESSION=clerk101（用例首登）。
3) SCOPE 链全局：每次 OPEN / 新会话 LOGIN 前先 SCOPE main（Builder 已封装）。
"""

from __future__ import annotations

import importlib.util
import json
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# 复用 P8 的平台胶水（按文件路径加载：scripts/seed 不是包，scripts/seed.py 会遮蔽同名包）
_P8_PATH = Path(__file__).with_name("create_worker_cases_p8.py")
_spec = importlib.util.spec_from_file_location("create_worker_cases_p8", _P8_PATH)
p8 = importlib.util.module_from_spec(_spec)
assert _spec.loader is not None
_spec.loader.exec_module(p8)

PROJECT_ID = p8.PROJECT_ID
MARK_PREFIX = "AI_AUTO_TEST_AREDESIGN_P9_W"
DB_SESSION = "clerk101"

CLERK = "clerk101"
MANAGER = "lab_manager01"
COLLEGE_APPROVER = "appr101"
SCHOOL_APPROVER = "schappr"
SCHOOL_CLERK = "schclerk"
FINANCE = "finance"
STUDENT = "student01"

FIXTURE_LAB_CODE = "AI_AUTO_TEST_AREDESIGN_P9_FIXTURE"
FIXTURE_DEVICE_1 = "AI_AUTO_TEST_AREDESIGN_P9_FIXTURE_D01"
FIXTURE_DEVICE_2 = "AI_AUTO_TEST_AREDESIGN_P9_FIXTURE_D02"

PAGES = [
    ("p9.disposal.list", "设备处置列表", "/asset/scrap",
     "P9：处置列表（两条路线/建单/状态）"),
    ("p9.disposal.detail", "设备处置详情", "/asset/disposal-detail/1",
     "P9：鉴定/审批进度/实物退出/核销/责任与证据"),
]


def _element(key, name, control, locator, actions, fallbacks=(), constraints=None,
             page="p9.disposal.list"):
    return {
        "page": page, "key": key, "name": name, "control": control,
        "locator_type": "css", "locator_value": locator,
        "fallbacks": list(fallbacks), "actions": list(actions),
        "constraints": dict(constraints or {}),
    }


ELEMENTS = [
    # ---------------- 列表页 ----------------
    _element("p9.list.page", "处置列表根节点", "text",
             '[data-testid="scrap-page"]', ["WAIT", "ASSERT"]),
    _element("p9.list.table", "处置表格", "text",
             '[data-testid="scrap-table"]', ["WAIT", "ASSERT"]),
    _element("p9.list.create", "新建设备处置单", "button",
             '[data-testid="scrap-create"]', ["CLICK", "WAIT", "ASSERT"]),
    _element("p9.list.create_form", "新建处置弹窗表单", "text",
             '[data-testid="scrap-create-form"]', ["WAIT", "ASSERT"]),
    _element("p9.list.create_device", "处置设备（远程搜索）", "element_select",
             '[data-testid="scrap-create-device"]', ["SELECT", "WAIT"]),
    _element("p9.list.mode_scrap", "处置方式 SCRAP", "button",
             '[data-testid="scrap-create-mode"] .el-radio-button:nth-child(1)',
             ["CLICK", "WAIT"]),
    _element("p9.list.mode_loss", "处置方式 LOSS", "button",
             '[data-testid="scrap-create-mode"] .el-radio-button:nth-child(2)',
             ["CLICK", "WAIT"]),
    _element("p9.list.create_reason", "处置原因", "textarea",
             '[data-testid="scrap-create-reason"]', ["INPUT", "WAIT"],
             constraints={"max_length": 500}),
    _element("p9.list.create_appraiser", "鉴定人", "element_select",
             '[data-testid="scrap-create-appraiser"]', ["SELECT", "WAIT"]),
    _element("p9.list.source_inventory", "损失来源：盘点盘亏", "button",
             '[data-testid="scrap-create-source-type"] .el-radio:nth-child(2)',
             ["CLICK", "WAIT"]),
    _element("p9.list.source_loan", "损失来源：在借借用", "button",
             '[data-testid="scrap-create-source-type"] .el-radio:nth-child(3)',
             ["CLICK", "WAIT"]),
    _element("p9.list.source_id", "损失来源单据", "element_select",
             '[data-testid="scrap-create-source-id"]', ["SELECT", "WAIT"]),
    _element("p9.list.create_submit", "创建草稿", "button",
             '[data-testid="scrap-create-submit"]', ["CLICK", "WAIT"]),

    # ---------------- 详情页 ----------------
    _element("p9.detail.root", "处置详情根节点", "text",
             '[data-testid="disposal-detail"]', ["WAIT", "ASSERT"], page="p9.disposal.detail"),
    _element("p9.detail.status", "处置状态标签", "text",
             '[data-testid="disposal-status"]', ["WAIT", "ASSERT"], page="p9.disposal.detail"),
    _element("p9.detail.current_owner", "当前责任人", "text",
             '[data-testid="disposal-current-owner"]', ["WAIT", "ASSERT"], page="p9.disposal.detail"),
    _element("p9.detail.appraise", "鉴定按钮", "button",
             '[data-testid="disposal-appraise"]', ["CLICK", "WAIT"], page="p9.disposal.detail"),
    _element("p9.detail.appraise_form", "鉴定弹窗", "text",
             '[data-testid="disposal-appraise-form"]', ["WAIT", "ASSERT"], page="p9.disposal.detail"),
    _element("p9.detail.appraise_basis", "鉴定依据", "textarea",
             '[data-testid="disposal-appraise-basis"]', ["INPUT", "WAIT"], page="p9.disposal.detail"),
    _element("p9.detail.appraise_conclusion", "鉴定结论", "textarea",
             '[data-testid="disposal-appraise-conclusion"]', ["INPUT", "WAIT"], page="p9.disposal.detail"),
    _element("p9.detail.appraise_liability", "责任认定（LOSS）", "textarea",
             '[data-testid="disposal-appraise-liability"]', ["INPUT", "WAIT"], page="p9.disposal.detail"),
    _element("p9.detail.appraise_submit", "提交鉴定", "button",
             '[data-testid="disposal-appraise-submit"]', ["CLICK", "WAIT"], page="p9.disposal.detail"),
    _element("p9.detail.submit", "提交审批", "button",
             '[data-testid="disposal-submit"]', ["CLICK", "WAIT"], page="p9.disposal.detail"),
    _element("p9.detail.decide_comment", "审批意见", "input",
             '[data-testid="disposal-decide-comment"]', ["INPUT", "WAIT"], page="p9.disposal.detail"),
    _element("p9.detail.decide_approve", "审批通过", "button",
             '[data-testid="disposal-decide-approve"]', ["CLICK", "WAIT"], page="p9.disposal.detail"),
    _element("p9.detail.approval_progress", "审批进度", "text",
             '[data-testid="disposal-approval-progress"]', ["WAIT", "ASSERT"], page="p9.disposal.detail"),
    _element("p9.detail.handover", "实物交出按钮", "button",
             '[data-testid="disposal-handover"]', ["CLICK", "WAIT"], page="p9.disposal.detail"),
    _element("p9.detail.handover_form", "实物交出弹窗", "text",
             '[data-testid="disposal-handover-form"]', ["WAIT", "ASSERT"], page="p9.disposal.detail"),
    _element("p9.detail.handover_method", "交出方式", "element_select",
             '[data-testid="disposal-handover-method"]', ["SELECT", "WAIT"], page="p9.disposal.detail"),
    _element("p9.detail.handover_receiver", "接收单位", "input",
             '[data-testid="disposal-handover-receiver"]', ["INPUT", "WAIT"], page="p9.disposal.detail"),
    _element("p9.detail.handover_quantity", "交出数量", "input",
             '[data-testid="disposal-handover-quantity"]', ["INPUT", "WAIT"], page="p9.disposal.detail"),
    _element("p9.detail.handover_voucher", "交出处凭证号", "input",
             '[data-testid="disposal-handover-voucher"]', ["INPUT", "WAIT"], page="p9.disposal.detail"),
    _element("p9.detail.handover_evidence_note", "交接证据说明（输入）", "textarea",
             '[data-testid="disposal-handover-note"]', ["INPUT", "WAIT"], page="p9.disposal.detail"),
    _element("p9.detail.handover_submit", "提交实物交出", "button",
             '[data-testid="disposal-handover-submit"]', ["CLICK", "WAIT"], page="p9.disposal.detail"),
    _element("p9.detail.handover_evidence_view", "实物退出证据", "text",
             '[data-testid="disposal-handover-evidence"]', ["WAIT", "ASSERT"], page="p9.disposal.detail"),
    _element("p9.detail.confirm_exit_note", "独立确认说明", "input",
             '[data-testid="disposal-confirm-exit-note"]', ["INPUT", "WAIT"], page="p9.disposal.detail"),
    _element("p9.detail.confirm_exit", "独立确认退出", "button",
             '[data-testid="disposal-confirm-exit"]', ["CLICK", "WAIT"], page="p9.disposal.detail"),
    _element("p9.detail.writeoff", "财务核销按钮", "button",
             '[data-testid="disposal-writeoff"]', ["CLICK", "WAIT"], page="p9.disposal.detail"),
    _element("p9.detail.writeoff_form", "核销弹窗", "text",
             '[data-testid="disposal-writeoff-form"]', ["WAIT", "ASSERT"], page="p9.disposal.detail"),
    _element("p9.detail.writeoff_amount", "核销金额", "input",
             '[data-testid="disposal-writeoff-amount"]', ["INPUT", "WAIT"], page="p9.disposal.detail"),
    _element("p9.detail.writeoff_voucher", "核销凭证号", "input",
             '[data-testid="disposal-writeoff-voucher"]', ["INPUT", "WAIT"], page="p9.disposal.detail"),
    _element("p9.detail.writeoff_note", "核销说明", "textarea",
             '[data-testid="disposal-writeoff-note"]', ["INPUT", "WAIT"], page="p9.disposal.detail"),
    _element("p9.detail.writeoff_submit", "提交核销", "button",
             '[data-testid="disposal-writeoff-submit"]', ["CLICK", "WAIT"], page="p9.disposal.detail"),
    _element("p9.detail.finance_record", "财务核销记录", "text",
             '[data-testid="disposal-finance-record"]', ["WAIT", "ASSERT"], page="p9.disposal.detail"),
    _element("p9.detail.pending_loss", "关联盘亏", "text",
             '[data-testid="disposal-pending-loss"]', ["WAIT", "ASSERT"], page="p9.disposal.detail"),
    _element("p9.detail.loan_liability", "借用赔偿责任", "text",
             '[data-testid="disposal-loan-liability"]', ["WAIT", "ASSERT"], page="p9.disposal.detail"),
    _element("p9.detail.result", "详情操作结果", "text",
             '[data-testid="disposal-result"]', ["WAIT", "ASSERT"], page="p9.disposal.detail"),
]

CASE_SPECS = [
    {"key": "A", "name": "P9-01 SCRAP 完整退出核销",
     "desc": "申请→鉴定→学院/学校→实物交出→独立确认退出→财务核销；未核销不可用；核销后 RETIRED。"},
    {"key": "B", "name": "P9-02 盘亏/借出遗失 LOSS 与核销",
     "desc": "P8 盘亏→LOSS 认定→核销；借出遗失→CLOSED_LOSS（责任仍 OPEN）→核销。"},
]


# ---------------------------------------------------------------- 注册（复用 P8 胶水）
def ensure_cases() -> dict[str, int]:
    items = p8.call("GET", f"/test-cases?project_id={PROJECT_ID}&page_size=100").get("items") or []
    by_name = {item["name"]: item for item in items}
    out: dict[str, int] = {}
    for spec in CASE_SPECS:
        body = {"project_id": PROJECT_ID, "name": spec["name"], "description": spec["desc"],
                "requires": ["module.inventory"], "mutates": True, "enabled": True}
        existing = by_name.get(spec["name"])
        if existing:
            p8.call("PATCH", f"/test-cases/{existing['id']}", json=body)
            out[spec["key"]] = int(existing["id"])
        else:
            out[spec["key"]] = int(p8.call("POST", "/test-cases", json=body)["id"])
    return out


# ---------------------------------------------------------------- 页面动作
def select_by_query(b: p8.Builder, sec: str, sess: str, element: str, option: str,
                    query: str, timeout: int = 30000) -> None:
    b.add(b.step(sess, sec, "SELECT",
                 {"by": "label", "option": option, "query": query}, timeout, element))


def ui_open_list(b: p8.Builder, sec: str, sess: str) -> None:
    b.scope_main(sec, sess)
    b.open(sec, sess, "/asset/scrap")
    b.wait(sec, sess, "p9.list.page")
    b.wait(sec, sess, "p9.list.table")


def ui_open_detail(b: p8.Builder, sec: str, sess: str, disposal_var: str = "DISP") -> None:
    b.scope_main(sec, sess)
    b.open(sec, sess, "/asset/disposal-detail/${" + disposal_var + "}")
    b.wait(sec, sess, "p9.detail.root", timeout=30000)
    b.wait(sec, sess, "p9.detail.status", timeout=25000)
    b.wait_fixed(sec, sess, 700)


def ui_create(b: p8.Builder, sec: str, sess: str, *, device_code: str, device_name: str,
              mode_var: str, reason: str, appraiser_name: str,
              source_label: str | None = None, source_type_el: str | None = None) -> None:
    b.click(sec, sess, "p9.list.create")
    b.scope_dialog(sec, sess, "新建设备处置单")
    b.wait(sec, sess, "p9.list.create_form")
    select_by_query(b, sec, sess, "p9.list.create_device", f"{device_code} / {device_name}",
                    device_code)
    if mode_var == "LOSS":
        b.click(sec, sess, "p9.list.mode_loss")
    else:
        b.click(sec, sess, "p9.list.mode_scrap")
    b.input(sec, sess, "p9.list.create_reason", reason)
    # 鉴定人候选随设备异步加载，SELECT 自带重试
    b.select(sec, sess, "p9.list.create_appraiser", appraiser_name, timeout=30000)
    if source_label and source_type_el:
        b.click(sec, sess, source_type_el)
        b.wait_fixed(sec, sess, 500)
        b.select(sec, sess, "p9.list.source_id", source_label, timeout=30000)
    b.click(sec, sess, "p9.list.create_submit")
    b.scope_main(sec, sess)
    b.wait(sec, sess, "p9.list.create_form", kind="hidden", timeout=25000)
    b.wait_fixed(sec, sess, 900)


def ui_appraise(b: p8.Builder, sec: str, sess: str, *, basis: str, conclusion: str,
                liability: str | None = None) -> None:
    b.click(sec, sess, "p9.detail.appraise")
    b.scope_dialog(sec, sess, "鉴定")
    b.wait(sec, sess, "p9.detail.appraise_form")
    b.input(sec, sess, "p9.detail.appraise_basis", basis)
    b.input(sec, sess, "p9.detail.appraise_conclusion", conclusion)
    if liability:
        b.input(sec, sess, "p9.detail.appraise_liability", liability)
    b.click(sec, sess, "p9.detail.appraise_submit")
    b.scope_main(sec, sess)
    b.wait(sec, sess, "p9.detail.appraise_form", kind="hidden", timeout=25000)
    b.wait_fixed(sec, sess, 900)


def ui_submit(b: p8.Builder, sec: str, sess: str) -> None:
    b.click(sec, sess, "p9.detail.submit")
    b.wait_fixed(sec, sess, 1200)


def ui_decide(b: p8.Builder, sec: str, sess: str, comment: str) -> None:
    b.wait(sec, sess, "p9.detail.decide_approve", timeout=25000)
    b.input(sec, sess, "p9.detail.decide_comment", comment)
    b.click(sec, sess, "p9.detail.decide_approve")
    b.wait_fixed(sec, sess, 1200)


def ui_handover(b: p8.Builder, sec: str, sess: str, *, receiver: str, voucher: str,
                evidence: str) -> None:
    b.wait(sec, sess, "p9.detail.handover", timeout=25000)
    b.click(sec, sess, "p9.detail.handover")
    b.scope_dialog(sec, sess, "实物交出")
    b.wait(sec, sess, "p9.detail.handover_form")
    b.select(sec, sess, "p9.detail.handover_method", "回收（回收公司/废品回收）", timeout=25000)
    b.input(sec, sess, "p9.detail.handover_receiver", receiver)
    b.input(sec, sess, "p9.detail.handover_quantity", "1")
    b.input(sec, sess, "p9.detail.handover_voucher", voucher)
    b.input(sec, sess, "p9.detail.handover_evidence_note", evidence)
    b.click(sec, sess, "p9.detail.handover_submit")
    b.scope_main(sec, sess)
    b.wait(sec, sess, "p9.detail.handover_form", kind="hidden", timeout=25000)
    b.wait_fixed(sec, sess, 1000)


def ui_confirm_exit(b: p8.Builder, sec: str, sess: str, note: str) -> None:
    b.wait(sec, sess, "p9.detail.confirm_exit", timeout=25000)
    b.input(sec, sess, "p9.detail.confirm_exit_note", note)
    b.click(sec, sess, "p9.detail.confirm_exit")
    b.wait_fixed(sec, sess, 1200)


def ui_writeoff(b: p8.Builder, sec: str, sess: str, *, amount: str, voucher: str,
                note: str) -> None:
    b.wait(sec, sess, "p9.detail.writeoff", timeout=25000)
    b.click(sec, sess, "p9.detail.writeoff")
    b.scope_dialog(sec, sess, "财务核销")
    b.wait(sec, sess, "p9.detail.writeoff_form")
    b.input(sec, sess, "p9.detail.writeoff_amount", amount)
    b.input(sec, sess, "p9.detail.writeoff_voucher", voucher)
    b.input(sec, sess, "p9.detail.writeoff_note", note)
    b.click(sec, sess, "p9.detail.writeoff_submit")
    b.scope_main(sec, sess)
    b.wait(sec, sess, "p9.detail.writeoff_form", kind="hidden", timeout=25000)
    b.wait_fixed(sec, sess, 1200)


# ---------------------------------------------------------------- 夹具与公共断言
def pick_fixtures(b: p8.Builder, sec: str) -> None:
    b.pick(sec, "select lab_id from asset_lab where lab_code = '" + FIXTURE_LAB_CODE + "'",
           ["FIX_LAB=lab_id"], name="pick_fixture_lab")
    b.pick(sec, "select device_id from asset_device where asset_code = '" + FIXTURE_DEVICE_1 + "' "
               "and del_flag = '0'", ["D1=device_id"], name="pick_fixture_d1")
    b.pick(sec, "select device_id from asset_device where asset_code = '" + FIXTURE_DEVICE_2 + "' "
               "and del_flag = '0'", ["D2=device_id"], name="pick_fixture_d2")
    b.pick(sec, "select u.user_name as mgr from asset_lab l "
               "join sys_user u on u.user_id = l.manager_user_id "
               "where l.lab_code = '" + FIXTURE_LAB_CODE + "'", ["MGR_NAME=mgr"],
           name="pick_manager_name")
    b.pick(sec, "select manager_user_id from asset_lab where lab_code = '" + FIXTURE_LAB_CODE + "'",
           ["MGR_UID=manager_user_id"], name="pick_manager_uid")
    b.pick(sec, "select user_id from sys_user where user_name = '" + USERS[CLERK] + "'",
           ["CLERK_UID=user_id"], name="pick_clerk_uid")
    b.pick(sec, "select user_id from sys_user where user_name = '" + USERS[STUDENT] + "'",
           ["STUDENT_UID=user_id"], name="pick_student_uid")
    b.db(sec, "select case when count(*) = 1 then 1 else 0 end as c from asset_lab "
              "where lab_code = '" + FIXTURE_LAB_CODE + "' and del_flag = '0'",
         ["c=1"], name="fixture_lab_exists")
    b.db(sec, "select case when count(*) = 2 then 1 else 0 end as c from asset_device "
              "where asset_code in ('" + FIXTURE_DEVICE_1 + "', '" + FIXTURE_DEVICE_2 + "') "
              "and del_flag = '0'", ["c=1"], name="fixture_devices_exist")


def uid_sql(alias: str) -> str:
    """内联用户 ID 子查询：PICK 变量必须显式绑定，写死用户名反而少一层参数错配。"""
    return "(select user_id from sys_user where user_name = '" + USERS[alias] + "')"


def db_disposal_draft(b: p8.Builder, sec: str, var: str, mark: str, mode: str) -> None:
    b.db(sec, "select case when d.status = 'DRAFT' and d.disposal_mode = '" + mode + "' "
              "and d.applicant_user_id = :CLERK and d.active_marker = 0 "
              "and d.version = 0 then 1 else 0 end as c "
              "from asset_disposal d where d.disposal_id = :D",
         ["c=1"], ["D=" + var, "CLERK=CLERK_UID"], name=f"{mode.lower()}_draft_gate")


def db_appraised(b: p8.Builder, sec: str, var: str) -> None:
    b.db(sec, "select case when appraisal_at is not null and appraisal_basis is not null "
              "and appraiser_user_id is not null then 1 else 0 end as c "
              "from asset_disposal where disposal_id = :D",
         ["c=1"], ["D=" + var], name="appraisal_recorded")


def db_in_review(b: p8.Builder, sec: str, var: str) -> None:
    b.db(sec, "select case when status = 'IN_REVIEW' and approval_instance_id is not null then 1 else 0 end as c "
              "from asset_disposal where disposal_id = :D", ["c=1"], ["D=" + var],
         name="disposal_in_review")
    b.db(sec, "select count(*) as c from asset_approval_task t "
              "join asset_disposal d on d.approval_instance_id = t.instance_id "
              "where d.disposal_id = :D and t.node_code in ('COLLEGE','SCHOOL')",
         ["c=2"], ["D=" + var], name="two_approval_nodes")


def db_terminal(b: p8.Builder, sec: str, var: str, status: str) -> None:
    b.db(sec, "select case when status = '" + status + "' then 1 else 0 end as c "
              "from asset_disposal where disposal_id = :D", ["c=1"], ["D=" + var],
         name=f"disposal_{status.lower()}")
    if status == "WRITTEN_OFF":
        b.db(sec, "select case when active_marker = disposal_id then 1 else 0 end as c "
                  "from asset_disposal where disposal_id = :D", ["c=1"], ["D=" + var],
             name="disposal_terminal_marker")


def db_device_lifecycle(b: p8.Builder, sec: str, device_var: str, lifecycle: str) -> None:
    b.db(sec, "select case when lifecycle_status = '" + lifecycle + "' then 1 else 0 end as c "
              "from asset_device where device_id = :DEV", ["c=1"], ["DEV=" + device_var],
         name=f"device_{lifecycle.lower()}")


# ---------------------------------------------------------------- 用例 A：SCRAP
def build_case_a(mark: str, elements: dict[str, int]) -> p8.Builder:
    b = p8.Builder(mark, elements)
    sec = "P9-01 申请"
    sess = CLERK
    b.login(sec, CLERK)
    pick_fixtures(b, sec)
    ui_open_list(b, sec, sess)
    reason = f"{mark}-SCRAP-REASON"
    ui_create(b, sec, sess, device_code=FIXTURE_DEVICE_1,
              device_name=FIXTURE_DEVICE_1 + " P9 处置设备", mode_var="SCRAP",
              reason=reason, appraiser_name="${MGR_NAME}")
    b.pick(sec, "select disposal_id from asset_disposal where device_id = :D1 "
               "and disposal_mode = 'SCRAP' and reason = '" + reason + "' "
               "order by disposal_id desc limit 1", ["DA=disposal_id"], ["D1=D1"],
           name="pick_scrap")
    db_disposal_draft(b, sec, "DA", mark, "SCRAP")

    sec = "P9-01 鉴定"
    b.login(sec, MANAGER)
    ui_open_detail(b, sec, MANAGER, "DA")
    b.wait(sec, MANAGER, "p9.detail.current_owner")
    ui_appraise(b, sec, MANAGER, basis=f"{mark} 技术鉴定：使用年限/故障记录/维修成本",
                conclusion=f"{mark} 无维修价值，建议实物报废")
    db_appraised(b, sec, "DA")

    sec = "P9-01 提交"
    ui_open_detail(b, sec, sess, "DA")
    ui_submit(b, sec, sess)
    db_in_review(b, sec, "DA")

    sec = "P9-01 学院批准"
    sess = COLLEGE_APPROVER
    b.login(sec, COLLEGE_APPROVER)
    ui_open_detail(b, sec, sess, "DA")
    ui_decide(b, sec, sess, f"{mark} 学院同意报废")
    b.db(sec, "select case when d.status = 'IN_REVIEW' and d.college_approved_by = " + uid_sql(COLLEGE_APPROVER)
              + " and i.current_node_index = 1 then 1 else 0 end as c "
              "from asset_disposal d join asset_approval_instance i on i.instance_id = d.approval_instance_id "
              "where d.disposal_id = :D", ["c=1"], ["D=DA"], name="college_approved")

    sec = "P9-01 校级批准"
    sess = SCHOOL_APPROVER
    b.login(sec, SCHOOL_APPROVER)
    ui_open_detail(b, sec, sess, "DA")
    ui_decide(b, sec, sess, f"{mark} 校级同意报废")
    db_terminal(b, sec, "DA", "APPROVED")
    db_device_lifecycle(b, sec, "D1", "DISPOSAL_PENDING")
    b.db(sec, "select case when school_approved_by = " + uid_sql(SCHOOL_APPROVER)
              + " then 1 else 0 end as c from asset_disposal where disposal_id = :D",
         ["c=1"], ["D=DA"], name="school_approved")

    sec = "P9-01 实物交出"
    sess = SCHOOL_CLERK
    b.login(sec, SCHOOL_CLERK)
    ui_open_detail(b, sec, sess, "DA")
    b.wait(sec, sess, "p9.detail.handover_evidence_view")
    ui_handover(b, sec, sess, receiver=f"{mark} 回收单位",
                voucher=f"{mark}-HV", evidence=f"{mark} 实物清点后交回收单位")
    b.db(sec, "select case when h.handover_status = 'PENDING' and d.status = 'APPROVED' "
              "and h.handed_by_user_id = " + uid_sql(SCHOOL_CLERK)
              + " and h.confirmed_by_user_id is null then 1 else 0 end as c "
              "from asset_disposal_handover h join asset_disposal d on d.disposal_id = h.disposal_id "
              "where h.disposal_id = :D", ["c=1"], ["D=DA"], name="handover_pending")

    sec = "P9-01 独立确认退出"
    sess = MANAGER
    b.login(sec, MANAGER)
    ui_open_detail(b, sec, sess, "DA")
    b.wait(sec, sess, "p9.detail.handover_evidence_view")
    ui_confirm_exit(b, sec, sess, f"{mark} 实验室现场核对，实物确已离校")
    db_terminal(b, sec, "DA", "PHYSICAL_EXITED")
    b.db(sec, "select case when h.handover_status = 'CONFIRMED' and h.confirmed_by_user_id = "
              + uid_sql(MANAGER)
              + " and h.confirmed_by_user_id <> h.handed_by_user_id then 1 else 0 end as c "
              "from asset_disposal_handover h where h.disposal_id = :D", ["c=1"],
         ["D=DA"], name="exit_confirmed_independent")
    b.db(sec, "select case when lifecycle_status = 'DISPOSAL_PENDING' then 1 else 0 end as c "
              "from asset_device where device_id = :D1", ["c=1"], ["D1=D1"],
         name="not_usable_before_writeoff")

    sec = "P9-01 财务核销"
    sess = FINANCE
    b.login(sec, FINANCE)
    ui_open_detail(b, sec, sess, "DA")
    b.wait(sec, sess, "p9.detail.writeoff")
    ui_writeoff(b, sec, sess, amount="10.00", voucher=f"{mark}-WO",
                note=f"{mark} 财务核销：只记录金额与凭证")
    db_terminal(b, sec, "DA", "WRITTEN_OFF")
    b.db(sec, "select case when lifecycle_status = 'RETIRED' and device_status = 'SCRAPPED' "
              "and service_status = 'STOPPED' then 1 else 0 end as c "
              "from asset_device where device_id = :D1", ["c=1"], ["D1=D1"], name="device_retired")
    b.db(sec, "select count(*) as c from asset_finance_record r join asset_disposal d "
              "on d.writeoff_record_id = r.record_id where d.disposal_id = :D "
              "and r.record_kind = 'WRITEOFF' and r.status = 'CONFIRMED' "
              "and r.external_ref = '" + mark + "-WO' and r.confirmed_by = " + uid_sql(FINANCE),
         ["c=1"], ["D=DA"], name="writeoff_record_once")
    b.db(sec, "select count(*) as c from asset_disposal where device_id = :D1 "
              "and status = 'WRITTEN_OFF'", ["c=1"], ["D1=D1"], name="single_disposal_terminal")
    return b


# ---------------------------------------------------------------- 用例 B：LOSS
def api_p8_pending_loss(b: p8.Builder, sec: str, mark: str) -> None:
    """P8 API：专用 2 台夹具实验室 → 基准 2 行 → D1 MISSING → 校级批准 → 衔接 → 完成。"""
    sess = CLERK
    key = mark.replace(":", "-")
    b.req(sess, sec, "POST", "/dev-api/asset/inventory/tasks",
          '{"labId": ${FIX_LAB}, "taskName": "' + mark + '-INV", "plannedDate": "2026-12-08",'
          ' "checkerUserId": ${MGR_UID}, "verifierUserId": ${CLERK_UID},'
          ' "idempotencyKey": "' + key + '-task"}', "TASK_CREATE")
    b.expect_path(sess, sec, "/asset/inventory/tasks", "code", "200", "POST", status=200)
    b.pick(sec, "select task_id from asset_inventory_task where task_name = '" + mark
               + "-INV' order by task_id desc limit 1", ["T=task_id"], name="pick_inv_task")
    b.req(sess, sec, "POST", "/dev-api/asset/inventory/tasks/${T}/create-baseline",
          '{"version": 0, "idempotencyKey": "' + key + '-baseline"}', "BASELINE")
    b.expect_path(sess, sec, "/create-baseline", "code", "200", "POST", status=200)
    b.db(sec, "select count(*) as c from asset_inventory_item where task_id = :T",
         ["c=2"], ["T=T"], name="fixture_baseline_two_rows")
    b.pick(sec, "select item_id from asset_inventory_item where task_id = :T and device_id = :D1",
           ["I1=item_id"], ["T=T", "D1=D1"], name="pick_item_d1")
    b.pick(sec, "select item_id from asset_inventory_item where task_id = :T and device_id = :D2",
           ["I2=item_id"], ["T=T", "D2=D2"], name="pick_item_d2")
    # 自盘只认下达时指定的 checker（lab_manager01）；复核只认 verifier（clerk101）
    b.login(sec, MANAGER)
    b.req(MANAGER, sec, "POST", "/dev-api/asset/inventory/tasks/${T}/batch-self-check",
          '{"items": [{"itemId": ${I1}, "actualStatus": "MISSING"},'
          ' {"itemId": ${I2}, "actualStatus": "FOUND"}],'
          ' "idempotencyKey": "' + key + '-batch"}', "BATCH")
    b.expect_path(MANAGER, sec, "/batch-self-check", "code", "200", "POST", status=200)
    b.req(CLERK, sec, "POST", "/dev-api/asset/inventory/tasks/${T}/items/${I1}/verify-line",
          '{"decision": "DISCREPANCY", "actualStatus": "MISSING",'
          ' "note": "' + mark + '-盘亏", "idempotencyKey": "' + key + '-v1"}', "VERIFY1")
    b.expect_path(CLERK, sec, "/items/${I1}/verify-line", "code", "200", "POST", status=200)
    b.req(CLERK, sec, "POST", "/dev-api/asset/inventory/tasks/${T}/items/${I2}/verify-line",
          '{"decision": "CONFIRM", "note": "' + mark + '-确认",'
          ' "idempotencyKey": "' + key + '-v2"}', "VERIFY2")
    b.expect_path(CLERK, sec, "/items/${I2}/verify-line", "code", "200", "POST", status=200)
    b.pick(sec, "select discrepancy_id from asset_inventory_discrepancy where task_id = :T "
               "and device_id = :D1 order by discrepancy_id desc limit 1", ["DISC=discrepancy_id"],
           ["T=T", "D1=D1"], name="pick_disc")
    b.pick(sec, "select version from asset_inventory_discrepancy where discrepancy_id = :DISC",
           ["DVER=version"], ["DISC=DISC"], name="pick_disc_version")
    b.req(sess, sec, "POST", "/dev-api/asset/inventory/discrepancies/${DISC}/submit",
          '{"resolution": "LOSS_DISPOSAL", "basis": "' + mark + '-盘亏依据",'
          ' "note": "' + mark + '-提交盘亏", "version": ${DVER},'
          ' "idempotencyKey": "' + key + '-dsub"}', "DISC_SUBMIT")
    b.expect_path(sess, sec, "/submit", "code", "200", "POST", status=200)
    b.pick(sec, "select version from asset_inventory_discrepancy where discrepancy_id = :DISC",
           ["DVER2=version"], ["DISC=DISC"], name="pick_disc_version2")
    b.login(sec, SCHOOL_APPROVER)
    b.req(SCHOOL_APPROVER, sec, "POST",
          "/dev-api/asset/inventory/discrepancies/${DISC}/decide",
          '{"decision": "APPROVE", "comment": "' + mark + '-校级损失认定",'
          ' "version": ${DVER2}, "idempotencyKey": "' + key + '-ddec"}', "DISC_DECIDE")
    b.expect_path(SCHOOL_APPROVER, sec, "/decide", "code", "200", "POST", status=200)
    b.pick(sec, "select version from asset_inventory_discrepancy where discrepancy_id = :DISC",
           ["DVER3=version"], ["DISC=DISC"], name="pick_disc_version3")
    b.req(sess, sec, "POST", "/dev-api/asset/inventory/discrepancies/${DISC}/apply-handling",
          '{"note": "' + mark + '-形成待办理 LOSS", "version": ${DVER3},'
          ' "idempotencyKey": "' + key + '-dapply"}', "DISC_APPLY")
    b.expect_path(sess, sec, "/apply-handling", "code", "200", "POST", status=200)
    b.pick(sec, "select loss_id from asset_inventory_pending_loss where discrepancy_id = :DISC",
           ["LOSS=loss_id"], ["DISC=DISC"], name="pick_pending_loss")
    b.pick(sec, "select loss_code from asset_inventory_pending_loss where loss_id = :LOSS",
           ["LOSS_CODE=loss_code"], ["LOSS=LOSS"], name="pick_loss_code")
    b.db(sec, "select case when status = 'PENDING_LOSS' then 1 else 0 end as c "
              "from asset_inventory_pending_loss where loss_id = :LOSS", ["c=1"],
         ["LOSS=LOSS"], name="pending_loss_before_disposal")
    b.pick(sec, "select version from asset_inventory_task where task_id = :T", ["TVER=version"],
           ["T=T"], name="pick_task_version")
    b.req(sess, sec, "POST", "/dev-api/asset/inventory/tasks/${T}/complete",
          '{"note": "' + mark + '-盘点完成（释放冻结，LOSS 限制保留）", "version": ${TVER},'
          ' "idempotencyKey": "' + key + '-complete"}', "INV_COMPLETE")
    b.expect_path(sess, sec, "/complete", "code", "200", "POST", status=200)
    b.db(sec, "select count(*) as c from asset_device_restriction where device_id = :D1 "
              "and source_type = 'INVENTORY_LOSS' and active_marker = 0", ["c=1"], ["D1=D1"],
         name="inventory_loss_restriction_active")


def api_borrow_device(b: p8.Builder, sec: str, mark: str) -> None:
    """P5 API：student01 借出 D02（真实四步），得到 BORROWED + 有效占用。"""
    key = mark.replace(":", "-") + "-loan"
    b.login(sec, STUDENT)
    b.req(STUDENT, sec, "POST", "/dev-api/asset/loans",
          '{"deviceId": ${D2}, "purpose": "' + mark + '-借出后遗失",'
          ' "borrowTime": "2099-01-01 00:00:00", "expectedReturnTime": "2099-01-03 00:00:00",'
          ' "idempotencyKey": "' + key + '-create"}', "LOAN_CREATE")
    b.expect_path(STUDENT, sec, "/asset/loans", "code", "200", "POST", status=200)
    b.pick(sec, "select loan_id from asset_loan where device_id = :D2 and borrower_user_id = :S "
               "order by loan_id desc limit 1", ["L=loan_id"], ["D2=D2", "S=STUDENT_UID"],
           name="pick_loan")
    b.pick(sec, "select loan_code from asset_loan where loan_id = :L", ["LOAN_CODE=loan_code"],
           ["L=L"], name="pick_loan_code")
    b.pick(sec, "select coalesce(nullif(u.nick_name, ''), u.user_name) as name from asset_loan l "
               "join sys_user u on u.user_id = l.borrower_user_id where l.loan_id = :L",
           ["STUDENT_NAME=name"], ["L=L"], name="pick_loan_borrower")
    b.pick(sec, "select version from asset_loan where loan_id = :L", ["LV=version"], ["L=L"],
           name="pick_loan_v1")
    b.login(sec, MANAGER)
    b.req(MANAGER, sec, "POST", "/dev-api/asset/loans/${L}/approve",
          '{"decision": "APPROVE", "comment": "' + mark + '-同意借用", "version": ${LV},'
          ' "idempotencyKey": "' + key + '-approve"}', "LOAN_APPROVE")
    b.expect_path(MANAGER, sec, "/approve", "code", "200", "POST", status=200)
    b.pick(sec, "select version from asset_loan where loan_id = :L", ["LV2=version"], ["L=L"],
           name="pick_loan_v2")
    b.login(sec, CLERK)
    b.req(CLERK, sec, "POST", "/dev-api/asset/loans/${L}/handover",
          '{"recipientUserId": ${STUDENT_UID}, "accessoryCheck": "齐全",'
          ' "conditionNote": "外观正常", "version": ${LV2},'
          ' "idempotencyKey": "' + key + '-handover"}', "LOAN_HANDOVER")
    b.expect_path(CLERK, sec, "/handover", "code", "200", "POST", status=200)
    b.pick(sec, "select version from asset_loan where loan_id = :L", ["LV3=version"], ["L=L"],
           name="pick_loan_v3")
    b.login(sec, STUDENT)
    b.req(STUDENT, sec, "POST", "/dev-api/asset/loans/${L}/receive",
          '{"decision": "RECEIVE", "comment": "已收到", "version": ${LV3},'
          ' "idempotencyKey": "' + key + '-receive"}', "LOAN_RECEIVE")
    b.expect_path(STUDENT, sec, "/receive", "code", "200", "POST", status=200)
    b.db(sec, "select case when loan_status = 'BORROWED' and actual_return_time is null then 1 else 0 end as c "
              "from asset_loan where loan_id = :L", ["c=1"], ["L=L"], name="loan_borrowed")
    b.db(sec, "select count(*) as c from asset_device_occupancy where device_id = :D2 "
              "and source_type = 'LOAN' and source_id = :L and release_seq = 0",
         ["c=1"], ["D2=D2", "L=L"], name="loan_occupancy_active")


def build_case_b(mark: str, elements: dict[str, int]) -> p8.Builder:
    b = p8.Builder(mark, elements)
    sec = "P9-02 夹具与 P8 盘亏"
    b.login(sec, CLERK)
    pick_fixtures(b, sec)
    api_p8_pending_loss(b, sec, mark)

    # ---- B1：盘亏 → LOSS 认定 → 核销 ----
    sec = "P9-02 盘亏建 LOSS"
    ui_open_list(b, sec, CLERK)
    reason1 = f"{mark}-LOSS-INV"
    ui_create(b, sec, CLERK, device_code=FIXTURE_DEVICE_1,
              device_name=FIXTURE_DEVICE_1 + " P9 处置设备", mode_var="LOSS",
              reason=reason1, appraiser_name="${MGR_NAME}",
              source_label="${LOSS_CODE}（PENDING_LOSS）", source_type_el="p9.list.source_inventory")
    b.pick(sec, "select disposal_id from asset_disposal where device_id = :D1 "
               "and disposal_mode = 'LOSS' and reason = '" + reason1 + "' "
               "order by disposal_id desc limit 1", ["DB1=disposal_id"], ["D1=D1"],
           name="pick_loss_inventory")
    b.db(sec, "select case when d.status = 'DRAFT' and d.source_type = 'INVENTORY' "
              "and d.source_id = :LOSS then 1 else 0 end as c from asset_disposal d "
              "where d.disposal_id = :D", ["c=1"], ["D=DB1", "LOSS=LOSS"],
         name="loss_inventory_source")
    b.db(sec, "select case when status = 'PENDING_LOSS' then 1 else 0 end as c "
              "from asset_inventory_pending_loss where loss_id = :LOSS", ["c=1"],
         ["LOSS=LOSS"], name="pending_loss_not_renamed_by_create")

    sec = "P9-02 盘亏鉴定提交"
    b.login(sec, MANAGER)
    ui_open_detail(b, sec, MANAGER, "DB1")
    ui_appraise(b, sec, MANAGER, basis=f"{mark} 盘亏核查：台账/现场/保管记录",
                conclusion=f"{mark} 实物缺失，建议损失认定",
                liability=f"{mark} 责任认定：保管与借用记录完整，按学校损失认定")
    db_appraised(b, sec, "DB1")
    ui_open_detail(b, sec, CLERK, "DB1")
    ui_submit(b, sec, CLERK)
    db_in_review(b, sec, "DB1")

    sec = "P9-02 盘亏学院批准"
    b.login(sec, COLLEGE_APPROVER)
    ui_open_detail(b, sec, COLLEGE_APPROVER, "DB1")
    ui_decide(b, sec, COLLEGE_APPROVER, f"{mark} 学院同意损失认定")
    b.db(sec, "select case when status = 'PENDING_LOSS' then 1 else 0 end as c "
              "from asset_inventory_pending_loss where loss_id = :LOSS", ["c=1"],
         ["LOSS=LOSS"], name="pending_loss_after_college")

    sec = "P9-02 盘亏校级认定"
    b.login(sec, SCHOOL_APPROVER)
    ui_open_detail(b, sec, SCHOOL_APPROVER, "DB1")
    ui_decide(b, sec, SCHOOL_APPROVER, f"{mark} 校级损失认定通过")
    db_terminal(b, sec, "DB1", "LOSS_CONFIRMED")
    b.db(sec, "select case when status = 'LOSS_CONFIRMED' and disposal_id = :D then 1 else 0 end as c "
              "from asset_inventory_pending_loss where loss_id = :LOSS", ["c=1"],
         ["D=DB1", "LOSS=LOSS"], name="pending_loss_confirmed")
    b.db(sec, "select count(*) as c from asset_device_restriction where device_id = :D1 "
              "and source_type = 'INVENTORY_LOSS' and source_id = :LOSS and active_marker = 0",
         ["c=1"], ["D1=D1", "LOSS=LOSS"], name="loss_limit_kept_before_writeoff")
    b.db(sec, "select count(*) as c from asset_disposal_handover where disposal_id = :D",
         ["c=0"], ["D=DB1"], name="loss_has_no_handover")
    db_device_lifecycle(b, sec, "D1", "DISPOSAL_PENDING")

    sec = "P9-02 盘亏核销"
    b.login(sec, FINANCE)
    ui_open_detail(b, sec, FINANCE, "DB1")
    ui_writeoff(b, sec, FINANCE, amount="10.00", voucher=f"{mark}-WO-INV",
                note=f"{mark} 盘亏损失核销")
    db_terminal(b, sec, "DB1", "WRITTEN_OFF")
    b.db(sec, "select case when status = 'WRITTEN_OFF' then 1 else 0 end as c "
              "from asset_inventory_pending_loss where loss_id = :LOSS", ["c=1"],
         ["LOSS=LOSS"], name="pending_loss_written_off")
    b.db(sec, "select count(*) as c from asset_device_restriction where device_id = :D1 "
              "and source_type = 'INVENTORY_LOSS' and source_id = :LOSS and active_marker = 0",
         ["c=0"], ["D1=D1", "LOSS=LOSS"], name="loss_limit_released_on_writeoff")
    b.db(sec, "select case when status = 'RESOLVED' then 1 else 0 end as c "
              "from asset_inventory_discrepancy where discrepancy_id = :DISC", ["c=1"],
         ["DISC=DISC"], name="discrepancy_resolved")
    db_device_lifecycle(b, sec, "D1", "RETIRED")

    # ---- B2：借出后遗失 → CLOSED_LOSS → 核销 ----
    sec = "P9-02 借出与遗失"
    api_borrow_device(b, sec, mark)
    ui_open_list(b, sec, CLERK)
    reason2 = f"{mark}-LOSS-LOAN"
    ui_create(b, sec, CLERK, device_code=FIXTURE_DEVICE_2,
              device_name=FIXTURE_DEVICE_2 + " P9 借用损失设备", mode_var="LOSS",
              reason=reason2, appraiser_name="${MGR_NAME}",
              source_label="${LOAN_CODE} · ${STUDENT_NAME}（BORROWED）",
              source_type_el="p9.list.source_loan")
    b.pick(sec, "select disposal_id from asset_disposal where device_id = :D2 "
               "and disposal_mode = 'LOSS' and reason = '" + reason2 + "' "
               "order by disposal_id desc limit 1", ["DB2=disposal_id"], ["D2=D2"],
           name="pick_loss_loan")
    b.db(sec, "select case when d.source_type = 'LOAN' and d.source_id = :L then 1 else 0 end as c "
              "from asset_disposal d where d.disposal_id = :D", ["c=1"], ["D=DB2", "L=L"],
         name="loss_loan_source")

    sec = "P9-02 借用损失鉴定提交"
    b.login(sec, MANAGER)
    ui_open_detail(b, sec, MANAGER, "DB2")
    ui_appraise(b, sec, MANAGER, basis=f"{mark} 借出后遗失：借用人报告与调查记录",
                conclusion=f"{mark} 实物未归还，按损失认定",
                liability=f"{mark} 借用人责任认定，保留追偿")
    ui_open_detail(b, sec, CLERK, "DB2")
    ui_submit(b, sec, CLERK)
    db_in_review(b, sec, "DB2")

    sec = "P9-02 借用损失审批"
    b.login(sec, COLLEGE_APPROVER)
    ui_open_detail(b, sec, COLLEGE_APPROVER, "DB2")
    ui_decide(b, sec, COLLEGE_APPROVER, f"{mark} 学院同意借用损失")
    b.login(sec, SCHOOL_APPROVER)
    ui_open_detail(b, sec, SCHOOL_APPROVER, "DB2")
    ui_decide(b, sec, SCHOOL_APPROVER, f"{mark} 校级认定借用损失")
    db_terminal(b, sec, "DB2", "LOSS_CONFIRMED")
    b.db(sec, "select case when loan_status = 'CLOSED_LOSS' and actual_return_time is null "
              "and loss_disposal_id = :D and liability_status = 'OPEN' then 1 else 0 end as c "
              "from asset_loan where loan_id = :L", ["c=1"], ["D=DB2", "L=L"],
         name="loan_closed_loss_no_fake_return")
    b.db(sec, "select count(*) as c from asset_device_occupancy where source_type = 'LOAN' "
              "and source_id = :L and release_seq = 0", ["c=0"], ["L=L"],
         name="loan_occupancy_released")
    b.db(sec, "select count(*) as c from asset_disposal_handover where disposal_id = :D",
         ["c=0"], ["D=DB2"], name="loan_loss_no_handover")

    sec = "P9-02 借用损失核销与追偿"
    b.login(sec, FINANCE)
    ui_open_detail(b, sec, FINANCE, "DB2")
    ui_writeoff(b, sec, FINANCE, amount="10.00", voucher=f"{mark}-WO-LOAN",
                note=f"{mark} 借用遗失核销")
    db_terminal(b, sec, "DB2", "WRITTEN_OFF")
    b.db(sec, "select case when liability_status = 'OPEN' then 1 else 0 end as c "
              "from asset_loan where loan_id = :L", ["c=1"], ["L=L"],
         name="liability_still_open_after_writeoff")
    b.pick(sec, "select version from asset_loan where loan_id = :L", ["LV9=version"], ["L=L"],
           name="pick_loan_v9")
    b.login(sec, SCHOOL_CLERK)
    b.req(SCHOOL_CLERK, sec, "POST", "/dev-api/asset/loans/${L}/liability",
          '{"status": "RESOLVED", "note": "' + mark + '-追偿完成",'
          ' "externalRef": "' + mark + '-REC", "version": ${LV9},'
          ' "idempotencyKey": "' + mark.replace(":", "-") + '-liability"}', "LIABILITY")
    b.expect_path(SCHOOL_CLERK, sec, "/liability", "code", "200", "POST", status=200)
    b.db(sec, "select case when liability_status = 'RESOLVED' and liability_ref = '" + mark
              + "-REC' then 1 else 0 end as c from asset_loan where loan_id = :L",
         ["c=1"], ["L=L"], name="liability_resolved_recorded")
    return b


def write_p9_evidence(task_id: int, payload: dict) -> Path:
    """P8 的 write_evidence 固定文件名 worker-p8-task*.json；P9 单独命名，避免证据混淆。"""
    path = p8.write_evidence(task_id, payload)
    target = path.with_name(f"worker-p9-task{task_id}.json")
    if path != target:
        if target.exists():
            target.unlink()
        path.replace(target)
    return target


# ---------------------------------------------------------------- main
def main() -> None:
    import argparse
    parser = argparse.ArgumentParser(description="P9 平台 Worker 正式验收")
    parser.add_argument("--no-submit", action="store_true", help="只生成/更新用例，不提交任务")
    parser.add_argument("--task-id", type=int, help="复用已提交任务，只轮询与汇总")
    parser.add_argument("--timeout", type=int, default=5400)
    parser.add_argument("--mark", default=None)
    args = parser.parse_args()

    if args.task_id:
        task_id = args.task_id
        mark = args.mark or p8.mark_of_task(task_id)
        frozen = p8.verify_frozen(task_id)
        p8.poll_task(task_id, args.timeout)
        payload = p8_task_payload(task_id, mark, frozen)
        path = write_p9_evidence(task_id, payload)
        p8.print_report(payload, path)
        return

    p8.PAGES = PAGES
    p8.ELEMENTS = ELEMENTS
    p8.CASE_SPECS = CASE_SPECS

    pages = p8.ensure_pages()
    elements = p8.ensure_elements(pages)
    creds = p8.resolve_credentials([CLERK, MANAGER, COLLEGE_APPROVER, SCHOOL_APPROVER,
                                   SCHOOL_CLERK, FINANCE, STUDENT])
    p8.ensure_identities(creds)
    case_ids = ensure_cases()

    mark = args.mark or (MARK_PREFIX + datetime.now().strftime("%m%d%H%M%S"))
    print("mark", mark, "caseIds", case_ids)
    readiness = fixture_readiness()
    print("fixtures", json.dumps(readiness, ensure_ascii=False))
    if readiness["problems"]:
        print("[warn] P9 夹具行缺失：" + "；".join(readiness["problems"]) + " → " + readiness["remedy"])

    builders = {"A": build_case_a(mark, elements), "B": build_case_b(mark, elements)}
    preflight: dict[str, dict] = {}
    for key, builder in builders.items():
        p8.put_steps(case_ids[key], builder.steps)
        preflight[key] = p8.preflight(case_ids[key])
        print(f"preflight {key}: steps={preflight[key]['stepCount']} "
              f"ui={preflight[key]['uiSteps']} sessions={preflight[key]['sessions']}")

    evidence_dir = ROOT / ".local" / "aredesign" / "evidence"
    evidence_dir.mkdir(parents=True, exist_ok=True)
    (evidence_dir / f"p9-preflight-{mark}.json").write_text(
        json.dumps({"mark": mark, "caseIds": case_ids, "preflight": preflight,
                    "fixtures": readiness},
                   ensure_ascii=False, indent=2), encoding="utf-8")
    print("preflight-evidence", str(evidence_dir / f"p9-preflight-{mark}.json"))
    if args.no_submit:
        return
    if readiness["problems"]:
        raise SystemExit("P9 夹具行缺失，拒绝提交（会在第一步 PICK_DATA 就红）："
                         + "；".join(readiness["problems"]) + " → " + readiness["remedy"])

    p8.ensure_env_free()
    idem = "p9-worker-" + str(int(time.time()))
    task = p8.call("POST", "/tasks",
                   json={"project_id": PROJECT_ID, "case_ids": [case_ids["A"], case_ids["B"]],
                         "repeat": 1},
                   headers={"Idempotency-Key": idem})
    task_id = int(task["id"])
    print("task", task_id)
    p8.do_submit(task_id)
    frozen = p8.verify_frozen(task_id)
    print("frozen", json.dumps({k: frozen[k] for k in ("taskId", "problems")}, ensure_ascii=False))
    if frozen["problems"]:
        raise SystemExit("冻结快照自检失败：" + "；".join(frozen["problems"]))
    p8.poll_task(task_id, args.timeout)
    payload = p8_task_payload(task_id, mark, frozen, builders, case_ids)
    path = write_p9_evidence(task_id, payload)
    p8.print_report(payload, path)


def fixture_readiness() -> dict:
    """P9 夹具存活检查（只读，探针，不当证据）。

    `065_aredesign_p9_fixtures.sql` 往 asset_device 插了 D01/D02 两台夹具设备。P12 重生演示
    数据会 `delete from asset_device`，夹具行因此消失——**实验室 17 在 asset_lab 里保留，
    设备不在**。这属于「环境前置」，不是断言问题：缺行时用例会在第二个 PICK_DATA 就红。
    这里在生成步骤前后各查一次，缺行时打印可复制的补救命令。
    """
    conn = p8.sut_db()
    try:
        with conn.cursor() as cur:
            cur.execute("select count(*) as n from asset_lab where lab_code = %s and del_flag = '0'",
                        (FIXTURE_LAB_CODE,))
            lab_rows = int(cur.fetchone()["n"])
            cur.execute("select asset_code from asset_device where asset_code in (%s, %s) "
                        "and del_flag = '0'", (FIXTURE_DEVICE_1, FIXTURE_DEVICE_2))
            devices = sorted(str(row["asset_code"]) for row in cur.fetchall())
    finally:
        conn.close()
    problems: list[str] = []
    if not lab_rows:
        problems.append(f"实验室 {FIXTURE_LAB_CODE} 不存在")
    if len(devices) < 2:
        problems.append(f"夹具设备缺行：{devices}")
    return {
        "kind": "p9-fixture-readiness",
        "labCode": FIXTURE_LAB_CODE, "labRows": lab_rows,
        "devices": devices, "problems": problems, "ready": not problems,
        "remedy": ("若 problems 非空：先应用 P9 夹具迁移（幂等，NOT EXISTS 守卫）——"
                   "pwsh -File scripts/a/apply_sql.ps1 065_aredesign_p9_fixtures.sql（或按 HANDOVER 的 "
                   "scripts\\a\\apply_sql.py 用法对 4 个 A 库各执行一次），再重新构建快照。"
                   "P12 重生演示数据只清 asset_device，不会重建 065 夹具行。"),
    }


def p8_task_payload(task_id: int, mark: str | None, frozen: dict | None,
                    builders: dict[str, p8.Builder] | None = None,
                    case_ids: dict[str, int] | None = None) -> dict:
    """沿用 P8 的汇总结构，只把 kind 改成 p9；无 builders 时只做任务摘要。"""
    if builders is None:
        results = p8.task_results_payload(task_id)
        return {
            "kind": "worker-p9-run",
            "generatedAt": datetime.now().isoformat(timespec="seconds"),
            "mark": mark,
            "frozen": frozen,
            "task": p8.slim_task(p8.call("GET", f"/tasks/{task_id}")),
            "screenshots": p8.screenshot_sample(task_id),
            "results": p8.slim_results(results),
        }
    out = {"task": p8.call("GET", f"/tasks/{task_id}"), "results": p8.task_results_payload(task_id)}
    ordered = [spec["key"] for spec in CASE_SPECS if spec["key"] in builders]
    named_by_case = {str(index): builders[key].named for index, key in enumerate(ordered, start=1)}
    summary = p8.summarize(out["results"], named_by_case, builders)
    return {
        "kind": "worker-p9-run",
        "generatedAt": datetime.now().isoformat(timespec="seconds"),
        "mark": mark,
        "caseIds": case_ids,
        "frozen": frozen,
        "task": p8.slim_task(out["task"]),
        "screenshots": p8.screenshot_sample(task_id),
        "summary": summary,
        "results": p8.slim_results(out["results"]),
    }


USERS = p8.runtime_users([CLERK, MANAGER, COLLEGE_APPROVER, SCHOOL_APPROVER,
                          SCHOOL_CLERK, FINANCE, STUDENT])

if __name__ == "__main__":
    main()
