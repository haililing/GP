"""A19 平台 Worker 正式验收用例：跨院借用 + 校外借用（**页面闭环**，不是只调接口）。

为什么必须走页面
--------------
A19 的门槛是「页面能把跨院/校外借用从头走到尾」：

* **A19-01 跨院**：teacher102 在借用页新建跨院申请（真实表单）→ lab_manager01 在列表行点「审批」
  （弹出节点审批框）→ appr101（设备所属学院）再点「审批」→ clerk101 从行内「经办交出」交出
  （交出页表单）→ teacher102 行内「确认收到」→ 申请归还（归还页）→ lab_manager01「归还核验」
  → RETURNED。终局断言：状态机、占用 ACTIVE→RELEASED、设备 READY、设备归属/部门不变、
  审批实例三节点（FROM_LAB/FROM_COLLEGE）与决定人。
* **A19-02 校外**：schclerk 在新建借用对话框里点「开启校外借用」→ teacher01 打开表单切到「校外借用」
  填单位/联系人/电话/证件/担保人（真实远程下拉）→ lab_manager02 在详情页担保确认 → 实验室 → 学院 →
  学校三级审批 → schclerk 在交出页填「实物签收人/签收方式/签收单号」→ BORROWED（无 receive 事件、
  不建 sys_user）→ 担保人发起归还 → lab_manager01 核验 → RETURNED；收尾把校外开关关回。

标识与清理（AGENTS.md 规则 5）
----------------------------
所有文本/单号/幂等键都带 ``AI_AUTO_TEST_AREDESIGN_A19_<6 位>``（``MARK_PREFIX``），夹具设备
``asset_code`` 以该 mark 开头；``scripts/verify/sut_a_redesign/clean_worker_a19.py`` 先存证据再按该
谓词清理（默认 dry-run）。校外开关是**全局状态**：用例末尾自带一次关闭请求，清理脚本也会复核。

不伪造
------
本脚本只**登记页面/元素/角色绑定/用例/步骤**，不写 task/result 行，也不在构建期往业务库插数据：
两条用例都从 ``A19-C0`` / ``A19-E0`` 开始，用 ``REQUEST`` 走真实「历史补录 + 开放范围」接口
**在运行期**建一台可借夹具设备（asset_code 带 ``${CASE_RUN_ID}``，每轮唯一），因此同一条用例
可以被租到 env_a / env_b / env_variant 任何一个库执行。运行期 id 一律 ``PICK_DATA`` 回查，
业务写操作全部在页面上完成；清理走 ``clean_worker_a19.py``。

用法
----
    # 只建/更新用例与草稿任务（默认，不提交）
    .venv\\Scripts\\python.exe scripts/seed/create_worker_cases_a19.py
    .venv\\Scripts\\python.exe scripts/seed/create_worker_cases_a19.py --no-submit
    # 提交并轮询（先确认环境池 FREE，且没有别的 Worker/探针在写同一个库）
    .venv\\Scripts\\python.exe scripts/seed/create_worker_cases_a19.py --submit
    # 已有任务：只轮询 + 重写证据
    .venv\\Scripts\\python.exe scripts/seed/create_worker_cases_a19.py --task-id <taskId>
    # 复用已冻结任务：只提交 + 汇总证据
    .venv\\Scripts\\python.exe scripts/seed/create_worker_cases_a19.py --submit-task <taskId>
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import secrets
import sys
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
_SPEC = importlib.util.spec_from_file_location(
    "p8_worker_cases", ROOT / "scripts" / "seed" / "create_worker_cases_p8.py")
p8 = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(p8)

sys.path.insert(0, str(ROOT))
from scripts.verify.sut_a_redesign.client import SutClient          # noqa: E402
from scripts.verify.sut_a_redesign.config import load_runtime      # noqa: E402

PROJECT_ID = p8.PROJECT_ID
PLATFORM = p8.PLATFORM
EVIDENCE = p8.EVIDENCE
BUILTIN_VARS = p8.BUILTIN_VARS
DB_SESSION = "clerk101"

MARK_PREFIX = "AI_AUTO_TEST_AREDESIGN_A19_"
CASE_CROSS = "A19-01 跨院借用页面闭环（实验室→学院；交出→接收→归还→核验，Worker 写入）"
CASE_EXTERNAL = "A19-02 校外借用页面闭环（开关→担保→三级审批→校外交出→担保归还，Worker 写入）"

ALIASES = ["teacher102", "teacher01", "lab_manager01", "lab_manager02", "appr101",
           "schappr", "schclerk", "clerk101", "student01"]

# ---------------------------------------------------------------- 页面
LOAN_PAGE = "a19.loan"
HANDOVER_PAGE = "a19.handover"
RETURN_REQ_PAGE = "a19.return_request"
RETURN_RCV_PAGE = "a19.return_receive"

PAGES = [
    (LOAN_PAGE, "设备借用", "/asset/loan", "A19：借用列表/新建（校内·校外）/行内审批与交出"),
    (HANDOVER_PAGE, "经办交出", "/asset/handover", "A19：经办交出页（校内领取人 / 校外签收依据）"),
    (RETURN_REQ_PAGE, "申请归还", "/asset/loan-return-request", "A19：借用人/担保人发起归还"),
    (RETURN_RCV_PAGE, "归还核验", "/asset/loan-return-receive", "A19：实际接收人核验（PASS/ISSUE/NOT_RECEIVED）"),
]


def _el(key, name, locator, actions, *, page=LOAN_PAGE, control="text", fallbacks=(),
        constraints=None):
    return {
        "page": page, "key": key, "name": name, "control": control,
        "locator_type": "css", "locator_value": locator,
        "fallbacks": list(fallbacks), "actions": list(actions),
        "constraints": dict(constraints or {}),
    }


ELEMENTS = [
    # ---------------- 借用列表 ----------------
    _el("a19.loan.page", "借用列表根节点", '[data-testid="loan-page"]', ["WAIT", "ASSERT"]),
    _el("a19.loan.table", "借用列表表格", '[data-testid="loan-list-table"]',
        ["WAIT", "ASSERT"], fallbacks=[".el-table"]),
    _el("a19.loan.create", "新建借用按钮", '[data-testid="loan-create"]', ["CLICK", "WAIT"],
        control="button"),
    _el("a19.loan.create.form", "新建借用对话框表单", '[data-testid="loan-create-form"]',
        ["WAIT", "ASSERT"]),
    _el("a19.loan.create.kind_internal", "借用人类型=校内", '[data-testid="loan-new-internal"]',
        ["CLICK", "WAIT"], fallbacks=[".el-radio-button"]),
    _el("a19.loan.create.kind_external", "借用人类型=校外", '[data-testid="loan-new-external"]',
        ["CLICK", "WAIT"], fallbacks=[".el-radio-button"]),
    _el("a19.loan.create.policy_alert", "校外借用策略提示", '[data-testid="loan-external-policy"]',
        ["WAIT", "ASSERT"]),
    _el("a19.loan.create.policy_toggle", "开启校外借用按钮",
        '[data-testid="loan-create-policy-toggle"]', ["CLICK", "WAIT"], control="button"),
    _el("a19.loan.create.org", "借用人单位", '[data-testid="loan-create-org"]',
        ["INPUT", "WAIT"], control="input", constraints={"max_length": 128}),
    _el("a19.loan.create.contact", "校外联系人", '[data-testid="loan-create-contact"]',
        ["INPUT", "WAIT"], control="input", constraints={"max_length": 64}),
    _el("a19.loan.create.phone", "联系电话", '[data-testid="loan-create-phone"]',
        ["INPUT", "WAIT"], control="input", constraints={"max_length": 32}),
    _el("a19.loan.create.idtype", "证件类型", '[data-testid="loan-create-idtype"]',
        ["SELECT", "WAIT"], control="element_select"),
    _el("a19.loan.create.idno", "证件号码", '[data-testid="loan-create-idno"]',
        ["INPUT", "WAIT"], control="input", constraints={"max_length": 64}),
    _el("a19.loan.create.sponsor", "担保人（远程下拉）", '[data-testid="loan-create-sponsor"]',
        ["SELECT", "WAIT"], control="element_select"),
    _el("a19.loan.create.device", "借用设备（远程下拉）", '[data-testid="loan-create-device"]',
        ["SELECT", "WAIT"], control="element_select"),
    _el("a19.loan.create.device_combo", "借用设备下拉（点击展开）",
        '[data-testid="loan-create-device"]', ["CLICK", "WAIT"]),
    # 平台只接受标准 CSS：`:visible` 是 Playwright 伪类，注册元素时用裸类名；
    # 引擎的 visible 过滤会把「打开时恰好一个、关闭后 0 个」判出来。
    _el("a19.loan.create.device_panel", "借用设备下拉面板",
        ".el-select-dropdown", ["WAIT", "ASSERT"]),
    _el("a19.loan.create.device_item_first", "借用设备候选第 1 项（面板作用域内）",
        ".el-select-dropdown__item:nth-child(1)", ["CLICK", "ASSERT"]),
    _el("a19.loan.create.purpose", "借用用途", '[data-testid="loan-create-purpose"]',
        ["INPUT", "WAIT"], control="input", constraints={"max_length": 500}),
    _el("a19.loan.create.borrow", "计划借出时间", '[data-testid="loan-create-borrow-time"] input',
        ["INPUT", "WAIT"], control="input"),
    _el("a19.loan.create.due", "预计归还时间", '[data-testid="loan-create-return-time"] input',
        ["INPUT", "WAIT"], control="input"),
    _el("a19.loan.create.submit", "提交借用申请", '[data-testid="loan-create-submit"]',
        ["CLICK", "WAIT"], control="button"),
    _el("a19.loan.create.error", "新建借用错误提示", '[data-testid="loan-create-error"]',
        ["WAIT", "ASSERT"]),
    _el("a19.loan.row.detail", "行内详情入口（行作用域）", '[data-testid="loan-detail"]',
        ["CLICK", "WAIT"], control="button"),
    _el("a19.loan.row.approve", "行内审批（行作用域）", '[data-testid="loan-row-approve"]',
        ["CLICK", "WAIT"], control="button"),
    _el("a19.loan.row.handover", "行内经办交出（行作用域）", '[data-testid="loan-row-handover"]',
        ["CLICK", "WAIT"], control="button"),
    _el("a19.loan.row.receive", "行内确认收到（行作用域）", '[data-testid="loan-row-receive"]',
        ["CLICK", "WAIT"], control="button"),
    _el("a19.loan.row.return_request", "行内申请归还（行作用域）",
        '[data-testid="loan-row-return-request"]', ["CLICK", "WAIT"], control="button"),
    _el("a19.loan.row.return_receive", "行内归还核验（行作用域）",
        '[data-testid="loan-row-return-receive"]', ["CLICK", "WAIT"], control="button"),
    # ---------------- 审批 / 接收对话框 ----------------
    _el("a19.decision.form", "节点审批对话框表单", '[data-testid="loan-decision-form"]',
        ["WAIT", "ASSERT"]),
    _el("a19.decision.approve", "审批结论=批准（第 1 项）",
        '[data-testid="loan-decision-decision"] .el-radio:nth-child(1)', ["CLICK", "WAIT"]),
    _el("a19.decision.reject", "审批结论=拒绝（第 2 项）",
        '[data-testid="loan-decision-decision"] .el-radio:nth-child(2)', ["CLICK", "WAIT"]),
    _el("a19.decision.comment", "审批意见", '[data-testid="loan-decision-comment"]',
        ["INPUT", "WAIT"], control="input", constraints={"max_length": 500}),
    _el("a19.decision.submit", "提交审批决定", '[data-testid="loan-decision-submit"]',
        ["CLICK", "WAIT"], control="button"),
    _el("a19.decision.error", "审批错误提示", '[data-testid="loan-decision-error"]',
        ["WAIT", "ASSERT"]),
    _el("a19.receive.form", "确认收到对话框表单", '[data-testid="loan-receive-form"]',
        ["WAIT", "ASSERT"]),
    _el("a19.receive.accept", "确认收到=已收到（第 1 项）",
        '[data-testid="loan-receive-decision"] .el-radio:nth-child(1)', ["CLICK", "WAIT"]),
    _el("a19.receive.comment", "接收说明", '[data-testid="loan-receive-comment"]',
        ["INPUT", "WAIT"], control="input", constraints={"max_length": 500}),
    _el("a19.receive.submit", "提交确认收到", '[data-testid="loan-receive-submit"]',
        ["CLICK", "WAIT"], control="button"),
    # ---------------- 详情 ----------------
    _el("a19.detail.page", "借用详情根节点", '[data-testid="loan-detail-page"]',
        ["WAIT", "ASSERT"]),
    _el("a19.detail.status", "详情状态标签", '[data-testid="loan-detail-status"]',
        ["WAIT", "ASSERT"]),
    _el("a19.detail.scope", "详情范围徽标", '[data-testid="loan-detail-scope"]',
        ["WAIT", "ASSERT"]),
    _el("a19.detail.approval_node", "当前审批节点", '[data-testid="loan-approval-node"]',
        ["WAIT", "ASSERT"]),
    _el("a19.detail.approval_progress", "审批进度卡", '[data-testid="loan-approval-progress"]',
        ["WAIT", "ASSERT"]),
    _el("a19.detail.sponsor_card", "担保卡", '[data-testid="loan-sponsor-card"]',
        ["WAIT", "ASSERT"]),
    _el("a19.detail.sponsor_confirm", "担保确认按钮（仅本人）",
        '[data-testid="loan-sponsor-confirm"]', ["CLICK", "WAIT"], control="button"),
    _el("a19.detail.sponsor_form", "担保确认对话框表单", '[data-testid="loan-sponsor-form"]',
        ["WAIT", "ASSERT"]),
    _el("a19.detail.sponsor_approve", "担保结论=同意（第 1 项）",
        '[data-testid="loan-sponsor-decision"] .el-radio:nth-child(1)', ["CLICK", "WAIT"]),
    _el("a19.detail.sponsor_remark", "担保说明", '[data-testid="loan-sponsor-remark-input"]',
        ["INPUT", "WAIT"], control="input", constraints={"max_length": 500}),
    _el("a19.detail.sponsor_submit", "提交担保确认", '[data-testid="loan-sponsor-submit"]',
        ["CLICK", "WAIT"], control="button"),
    _el("a19.detail.external_unit", "校外单位（详情）", '[data-testid="loan-external-unit"]',
        ["WAIT", "ASSERT"]),
    _el("a19.detail.external_contact", "校外联系人（详情）",
        '[data-testid="loan-external-contact"]', ["WAIT", "ASSERT"]),
    _el("a19.detail.external_idno", "校外证件号（脱敏）", '[data-testid="loan-external-idno"]',
        ["WAIT", "ASSERT"]),
    _el("a19.detail.receipt_card", "签收依据卡", '[data-testid="loan-receipt-card"]',
        ["WAIT", "ASSERT"]),
    _el("a19.detail.receipt_type", "签收方式（详情）", '[data-testid="loan-receipt-type"]',
        ["WAIT", "ASSERT"]),
    _el("a19.detail.receipt_no", "签收单号（详情）", '[data-testid="loan-receipt-no"]',
        ["WAIT", "ASSERT"]),
    _el("a19.detail.external_receiver", "实物签收人（详情）",
        '[data-testid="loan-external-receiver"]', ["WAIT", "ASSERT"]),
    _el("a19.detail.next_owner", "下一步责任人", '[data-testid="loan-detail-next-owner"]',
        ["WAIT", "ASSERT"]),
    _el("a19.detail.timeline", "时间线", '[data-testid="loan-timeline"]', ["WAIT", "ASSERT"]),
    # ---------------- 经办交出 ----------------
    _el("a19.handover.page", "经办交出页根节点", '[data-testid="loan-handover-page"]',
        ["WAIT", "ASSERT"], page=HANDOVER_PAGE),
    _el("a19.handover.table", "经办交出列表", '[data-testid="loan-handover-table"]',
        ["WAIT", "ASSERT"], page=HANDOVER_PAGE),
    _el("a19.handover.open", "列表行内经办交出", '[data-testid="loan-handover-open"]',
        ["CLICK", "WAIT"], page=HANDOVER_PAGE, control="button"),
    _el("a19.handover.form", "经办交出表单", '[data-testid="loan-handover-form"]',
        ["WAIT", "ASSERT"], page=HANDOVER_PAGE),
    _el("a19.handover.receiver", "实物签收人", '[data-testid="loan-external-receiver"]',
        ["INPUT", "WAIT"], page=HANDOVER_PAGE, control="input", constraints={"max_length": 64}),
    _el("a19.handover.receipt_type", "签收方式", '[data-testid="loan-receipt-type"]',
        ["SELECT", "WAIT"], page=HANDOVER_PAGE, control="element_select"),
    _el("a19.handover.receipt_no", "签收单号", '[data-testid="loan-receipt-no"]',
        ["INPUT", "WAIT"], page=HANDOVER_PAGE, control="input", constraints={"max_length": 64}),
    _el("a19.handover.receipt_note", "签收依据说明", '[data-testid="loan-handover-receipt"]',
        ["INPUT", "WAIT"], page=HANDOVER_PAGE, control="input", constraints={"max_length": 500}),
    _el("a19.handover.accessories", "配件核对", '[data-testid="loan-handover-accessories"]',
        ["INPUT", "WAIT"], page=HANDOVER_PAGE, control="input", constraints={"max_length": 500}),
    _el("a19.handover.note", "外观/状态说明", '[data-testid="loan-handover-note"]',
        ["INPUT", "WAIT"], page=HANDOVER_PAGE, control="input", constraints={"max_length": 500}),
    _el("a19.handover.submit", "确认交出", '[data-testid="loan-handover-submit"]',
        ["CLICK", "WAIT"], page=HANDOVER_PAGE, control="button"),
    _el("a19.handover.error", "交出错误提示", '[data-testid="loan-handover-form-error"]',
        ["WAIT", "ASSERT"], page=HANDOVER_PAGE),
    # ---------------- 申请归还 ----------------
    _el("a19.rr.page", "申请归还页根节点", '[data-testid="loan-return-request-page"]',
        ["WAIT", "ASSERT"], page=RETURN_REQ_PAGE),
    _el("a19.rr.form", "申请归还表单", '[data-testid="loan-return-request-form"]',
        ["WAIT", "ASSERT"], page=RETURN_REQ_PAGE),
    _el("a19.rr.note", "归还说明", '[data-testid="loan-return-request-note"]',
        ["INPUT", "WAIT"], page=RETURN_REQ_PAGE, control="input",
        constraints={"max_length": 500}),
    _el("a19.rr.submit", "提交归还申请", '[data-testid="loan-return-request-submit"]',
        ["CLICK", "WAIT"], page=RETURN_REQ_PAGE, control="button"),
    # ---------------- 归还核验 ----------------
    _el("a19.rcv.page", "归还核验页根节点", '[data-testid="loan-return-receive-page"]',
        ["WAIT", "ASSERT"], page=RETURN_RCV_PAGE),
    _el("a19.rcv.form", "归还核验表单", '[data-testid="loan-return-receive-form"]',
        ["WAIT", "ASSERT"], page=RETURN_RCV_PAGE),
    _el("a19.rcv.pass", "核验结论=PASS（第 1 项）",
        '[data-testid="loan-return-receive-decision"] .el-radio:nth-child(1)',
        ["CLICK", "WAIT"], page=RETURN_RCV_PAGE),
    _el("a19.rcv.accessories", "配件情况", '[data-testid="loan-return-receive-accessories"]',
        ["INPUT", "WAIT"], page=RETURN_RCV_PAGE, control="input",
        constraints={"max_length": 500}),
    _el("a19.rcv.condition", "外观状况", '[data-testid="loan-return-receive-condition"]',
        ["INPUT", "WAIT"], page=RETURN_RCV_PAGE, control="input",
        constraints={"max_length": 500}),
    _el("a19.rcv.submit", "提交核验", '[data-testid="loan-return-receive-submit"]',
        ["CLICK", "WAIT"], page=RETURN_RCV_PAGE, control="button"),
]


# ---------------------------------------------------------------- SQL 片段
def sql_like(mark: str) -> str:
    """`'<mark>%'`：SQL 里不出现字面 %（pymysql 会当占位符）。"""
    return f"concat('{mark}', char(37))"


def sql_contains(mark: str) -> str:
    return f"concat(char(37), '{mark}', char(37))"


SQL_LOAN_BY_PURPOSE = ("select loan_id, loan_code, version, loan_status, borrow_scope "
                       "from asset_loan where purpose like {like} order by loan_id desc limit 1")
# datetime 列一律 cast 成字符串：引擎把 ASSERT_DB 的实取行写进 evidence，未序列化的
# datetime 会让证据 JSON 编码抛 TypeError，表现为 CASE_EXECUTION_ERROR（不是断言失败）。
SQL_LOAN_STATE = ("select loan_status, borrow_scope, borrower_kind, borrower_user_id, "
                  "borrower_department_id, sponsor_user_id, "
                  "cast(sponsor_confirmed_at as char) as sponsor_confirmed_at, "
                  "college_approved_by, school_approved_by, operator_user_id, "
                  "external_receiver_name, receipt_type, receipt_no, recipient_user_id, "
                  "cast(receive_time as char) as receive_time, "
                  "return_receiver_user_id, "
                  "cast(return_requested_at as char) as return_requested_at, "
                  "cast(return_received_at as char) as return_received_at, "
                  "cast(actual_return_time as char) as actual_return_time, "
                  "approval_instance_id, device_id, loan_code, version "
                  "from asset_loan where loan_id = :LOAN")
SQL_APPROVAL_NODE = ("select t.node_code, t.status, t.scope_type, t.scope_id "
                     "from asset_approval_task t "
                     "join asset_loan l on l.approval_instance_id = t.instance_id "
                     "where l.loan_id = :LOAN and t.status = 'PENDING' "
                     "order by t.node_index limit 1")
SQL_APPROVAL_NODES = ("select count(*) as n from asset_approval_task t "
                      "join asset_loan l on l.approval_instance_id = t.instance_id "
                      "where l.loan_id = :LOAN")
SQL_OCC_ACTIVE = ("select count(*) as n from asset_device_occupancy "
                  "where source_type = 'LOAN' and source_id = :LOAN "
                  "and occupancy_status = 'ACTIVE' and release_seq = 0")
SQL_OCC_RELEASED = ("select count(*) as n from asset_device_occupancy "
                    "where source_type = 'LOAN' and source_id = :LOAN "
                    "and occupancy_status = 'RELEASED' and release_seq > 0")


def sql_device_state(device_id: int) -> str:
    """设备归属/状态：device_id 由构建期夹具决定，这里写字面量，避免依赖运行期变量顺序。"""
    return ("select d.lab_id, d.department_id, d.service_status, "
            "  (select count(*) from asset_device_occupancy o where o.device_id = d.device_id "
            "   and o.occupancy_status = 'ACTIVE' and o.release_seq = 0) as active_occ "
            f"from asset_device d where d.device_id = {int(device_id)}")


SQL_EVENT = ("select count(*) as n from asset_use_event "
             "where biz_type = 'LOAN' and biz_id = :LOAN and action = '{action}'")
SQL_SYS_USER = "select count(*) as n from sys_user where user_name = '{name}' or nick_name = '{name}'"
SQL_POLICY = "select enabled from asset_loan_scope_policy where policy_key = 'EXTERNAL'"
SQL_ENV_PROBE = "select database() as db, marker from asset_env_probe where env_code = :ENV_CODE"


# ---------------------------------------------------------------- 平台登记（页面/元素/身份/用例）
def ensure_pages() -> dict[str, int]:
    """本文件自己的 PAGES 清单（不能复用 p8.ensure_pages：那是盘点页）。"""
    pages = {p["page_key"]: p["id"] for p in
             (p8.call("GET", f"/projects/{PROJECT_ID}/pages?page_size=100").get("items") or [])}
    for key, name, path, purpose in PAGES:
        if key in pages:
            continue
        created = p8.call("POST", f"/projects/{PROJECT_ID}/pages",
                          json={"page_key": key, "name": name, "path": path,
                                "purpose": purpose, "enabled": True})
        pages[key] = int(created["id"])
    return pages


def ensure_elements(pages: dict[str, int]) -> dict[str, int]:
    """按本文件的 ELEMENTS 建/自愈元素（p8 的函数写死了它自己的清单，这里复用其调用方式）。"""
    out: dict[str, int] = {}
    for spec in ELEMENTS:
        page_id = pages[spec["page"]]
        existing = p8.call("GET", f"/pages/{page_id}/elements?page_size=100").get("items") or []
        found = next((e for e in existing if e.get("element_key") == spec["key"]), None)
        payload = {
            "element_key": spec["key"], "name": spec["name"],
            "purpose": "A19 Worker 验收：跨院/校外借用页面闭环",
            "control_type": spec["control"], "locator_type": spec["locator_type"],
            "locator_value": spec["locator_value"], "allowed_actions": spec["actions"],
            "input_constraints": spec["constraints"], "required": False,
            "sensitive": False, "enabled": True,
            "locators": [{"priority": index, "kind": "css", "value": value}
                         for index, value in enumerate(spec["fallbacks"], start=2)],
        }
        if found:
            p8.call("PATCH", f"/elements/{found['id']}", json=payload)
            out[spec["key"]] = int(found["id"])
        else:
            created = p8.call("POST", f"/pages/{page_id}/elements", json=payload)
            out[spec["key"]] = int(created["id"])
    return out


def ensure_cases() -> dict[str, int]:
    items = p8.call("GET", f"/test-cases?project_id={PROJECT_ID}&page_size=100").get("items") or []
    by_name = {item["name"]: item for item in items}
    specs = [
        (CASE_CROSS, "CROSS",
         "含真实页面写操作：teacher102 在【设备借用】页新建跨院申请（表单选设备/填用途与时段）→ "
         "lab_manager01 行内「审批」→ appr101（设备所属学院）行内「审批」→ clerk101「经办交出」"
         "（交出页表单，领取人默认借用人）→ teacher102「确认收到」→ 行内「申请归还」→ "
         "lab_manager01「归还核验」PASS。终局断言：SUBMITTED→PENDING_COLLEGE→APPROVED→"
         "HANDOVER_PENDING→BORROWED→RETURN_PENDING→RETURNED；占用仅 APPROVED 后 ACTIVE、"
         "RETURNED 后 RELEASED；设备 READY；设备 lab/department 不变；审批实例 FROM_LAB/FROM_COLLEGE "
         "两节点与决定人；担保/校外字段为空。标识 AI_AUTO_TEST_AREDESIGN_A19_<6 位>。"),
        (CASE_EXTERNAL, "EXTERNAL",
         "含真实页面写操作：schclerk 在新建借用对话框点「开启校外借用」（策略 enabled=1）→ "
         "teacher01 切「校外借用」填单位/联系人/电话/证件/担保人（远程下拉，担保人=lab_manager02："
         "lab2 负责人，与 lab1 设备无关）→ 担保人本人在详情页「担保确认」→ 实验室→学院→学校三级审批（每次都是列表行内「审批」）→ schclerk 在交出页填"
         "实物签收人/签收方式/签收单号（clerk101 办理，学校经办无交出能力）→ teacher01 详情页看到签收卡与"
         "无账号提示 → 担保人「申请归还」→ "
         "lab_manager01「归还核验」PASS。终局断言：SPONSOR_PENDING→SUBMITTED→PENDING_COLLEGE→"
         "PENDING_SCHOOL→APPROVED→BORROWED→RETURN_PENDING→RETURNED；borrow_scope=EXTERNAL、"
         "borrower_kind=EXTERNAL、borrower_user_id=校内申请人、borrower_department_id 为 NULL、"
         "operator_user_id=schclerk、external_receiver_name/receipt_* 落库、recipient_user_id 为空、"
         "无 RECEIVE 事件、无 sys_user；占用 ACTIVE→RELEASED。末尾把校外开关关回。"),
    ]
    out: dict[str, int] = {}
    for name, key, desc in specs:
        existing = by_name.get(name)
        body = {"project_id": PROJECT_ID, "name": name, "description": desc,
                "requires": ["module.loan"], "mutates": True, "enabled": True}
        if existing:
            p8.call("PATCH", f"/test-cases/{existing['id']}", json=body)
            out[key] = int(existing["id"])
        else:
            created = p8.call("POST", "/test-cases", json=body)
            out[key] = int(created["id"])
    return out


# ---------------------------------------------------------------- 夹具设备（真实接口建档）
def sut_client() -> SutClient:
    return SutClient(load_runtime())


def uid_of(alias: str, users: dict[str, str]) -> int:
    """别名 → sys_user.user_id（int）。

    注意：``p8.sql_user_id()`` 返回的是一段 **SQL 文本**（`select user_id ...`），只能拼进 SQL；
    当 `ASSERT_DB.expect` 的右值或 Python int 用会得到错误结果（本轮 task 147 的 second bug）。
    """
    conn = p8.sut_db()
    try:
        with conn.cursor() as cur:
            cur.execute("select user_id from sys_user where user_name = %s", (users[alias],))
            row = cur.fetchone()
    finally:
        conn.close()
    if not row:
        raise SystemExit(f"账号 {alias} 不在 sys_user")
    return int(row["user_id"])


def resolve_lab_context() -> dict:
    """只读解析设备归属实验室（lab_manager01 名下第一间启用实验室）。

    为什么不再在构建期建设备：Worker 可能被租到 env_b / env_variant 跑，构建期写进 env_a 的
    夹具在别的库里根本不存在。A19 的两条用例因此改成**运行期建夹具**（REQUEST 走真实
    历史补录 + 开放范围接口，asset_code 带 ${CASE_RUN_ID}，每轮唯一），构建期只登记用例。
    """
    conn = p8.sut_db()
    try:
        with conn.cursor() as cur:
            cur.execute("select l.lab_id, l.lab_name, l.college_id "
                        "from asset_lab l join sys_user u on u.user_id = l.manager_user_id "
                        "where u.user_name = %s and l.status = '0' and l.del_flag = '0' "
                        "order by l.lab_id limit 1",
                        (p8.runtime_users(["lab_manager01"])["lab_manager01"],))
            row = cur.fetchone()
    finally:
        conn.close()
    if not row:
        raise SystemExit("lab_manager01 名下没有启用实验室，A19 用例无法确定设备归属")
    return {"lab_id": int(row["lab_id"]), "lab_name": str(row["lab_name"]),
            "college_id": int(row["college_id"])}


SQL_DEVICE_BY_LOCATION = ("select d.device_id as device_id, d.asset_code as asset_code, "
                          "concat(d.asset_code, ' / ', d.device_name, ' · ', l.lab_name) "
                          "as option_label "
                          "from asset_device d join asset_lab l on l.lab_id = d.lab_id "
                          "where d.location = '{location}' order by d.device_id desc limit 1")


def runtime_device_setup(b, sec: str, mark: str, lab: dict, location: str, device_name: str,
                         opener: str = "lab_manager01") -> None:
    """运行期建一台可借夹具设备：schclerk 历史补录 + 实验室负责人放开到 UNIVERSITY。

    设备 asset_code 带 ${CASE_RUN_ID}（16 位 hex），同一用例重复执行不会撞编号；
    清理脚本按 mark 前缀与 location 谓词可定位。
    """
    b.login(sec, "schclerk")
    body = ('{"assetCode": "' + mark + '_XD${CASE_RUN_ID}", '
            '"deviceName": "' + device_name + '", '
            '"categoryId": 1, '
            '"labId": ' + str(lab["lab_id"]) + ', '
            '"departmentId": 103, '
            '"location": "' + location + '", '
            '"purchasePrice": 1000.00, '
            '"statusReason": "IN_STOCK", '
            '"sourceNote": "' + mark + ' A19 运行期夹具历史卡片", '
            '"remark": "' + mark + ' A19 运行期夹具，可整批清理"}')
    b.req("schclerk", sec, "POST", "/dev-api/asset/device/legacy-intake", body,
          "DEV_CREATE")
    b.ok("schclerk", sec, "/asset/device/legacy-intake", "POST")
    b.pick(sec, SQL_DEVICE_BY_LOCATION.format(location=location),
           ["DEV_ID=device_id", "DEV_CODE=asset_code", "DEV_OPTION=option_label"],
           name="pick_device")
    b.login(sec, opener)
    b.req(opener, sec, "POST",
          "/dev-api/asset/availability/${DEV_ID}/open-scope",
          '{"openScope": "UNIVERSITY", "idempotencyKey": "' + mark +
          '-open-${CASE_RUN_ID}"}', "OPEN_SCOPE")
    b.ok(opener, sec, "/open-scope", "POST")


# ---------------------------------------------------------------- 步骤构造
def pick_device(b, sec: str, sess: str, code_var: str = "DEV_CODE") -> None:
    """在「申请借用」对话框里选中运行期夹具设备。

    不能直接用 SELECT：``el-option`` 有自定义 slot（第二行是「实验室 · 准入依据」），
    Playwright 的 item 文本是两行，SELECT 的 exact-label 匹配必然超时。改为：
    展开面板 → SCOPE 到包含本资产编码的面板 → 断言**第一项**就是它（候选按 asset_code
    升序，A19 前缀排在 P9/P10 之前）→ 点选 → 断言面板已关闭。
    """
    b.click(sec, sess, "a19.loan.create.device_combo")
    # 不能用 WAIT visible 看面板：页面上所有 el-select 的下拉都常驻 DOM（display:none），
    # 裸 `.el-select-dropdown` 会匹配多个 → LOCATOR_NOT_UNIQUE。SCOPE 的 `:visible:has-text`
    # 是 Playwright 定位语法，能唯一定位「已展开且含本资产编码」的那一个面板。
    b.wait_fixed(sec, sess, 900)
    b.scope_css(sec, sess, '.el-select-dropdown:visible:has-text("${' + code_var + '}")',
                timeout=20000)
    b.assert_text(sec, sess, "a19.loan.create.device_item_first", "${" + code_var + "}")
    b.click(sec, sess, "a19.loan.create.device_item_first")
    b.scope_main(sec, sess)
    b.wait_fixed(sec, sess, 700)


def select(b, sec: str, sess: str, element: str, option: str, query: str | None = None,
           timeout: int = 25000) -> int:
    params: dict = {"by": "label", "option": option}
    if query:
        params["query"] = query
    return b.add(b.step(sess, sec, "SELECT", params, timeout, element))


def open_loan_list(b, sec: str, sess: str) -> None:
    b.scope_main(sec, sess)
    b.open(sec, sess, "/asset/loan")
    b.wait(sec, sess, "a19.loan.page", timeout=30000)
    b.wait(sec, sess, "a19.loan.table", timeout=25000)


def row_scope(b, sec: str, sess: str, code_var: str = "LOAN_CODE") -> None:
    b.scope_css(sec, sess, 'tr:has-text("${%s}")' % code_var, timeout=25000)


def db_count(b, sec: str, sql: str, params: list[str], expect: str, name: str) -> None:
    b.db(sec, sql, [expect], params, name=name)


def build_case_cross(mark: str, elements: dict[str, int], users: dict[str, str],
                     lab: dict) -> p8.Builder:
    # DB/PICK 步骤用「本用例第一个完成 LOGIN 的会话」：引擎每步结束都会校验
    # page.url 的 origin，而 DB 步骤落到一个尚未登录的新会话（about:blank）会直接
    # VALIDATION_ERROR（"仅允许明确的 http/https 地址"）。所以这里固定用 schclerk
    # —— 两条用例的 C0/E0 第一件事就是 schclerk 登录。
    b = p8.Builder(mark, elements, db_session="schclerk")
    like = sql_like(f"{mark} A19 跨院借用")
    now = datetime.now().replace(microsecond=0)
    borrow_at = (now + timedelta(days=5)).replace(hour=9, minute=0, second=0)
    due_at = (now + timedelta(days=7)).replace(hour=18, minute=0, second=0)
    ts = lambda value: value.strftime("%Y-%m-%d %H:%M:%S")  # noqa: E731
    uid_teacher = uid_of("teacher102", users)
    uid_appr = uid_of("appr101", users)
    uid_clerk = uid_of("clerk101", users)

    sec = "A19-C0 运行期夹具：schclerk 建档 + 负责人放开开放范围"
    runtime_device_setup(b, sec, mark, lab, f"{mark}-XLOAN-LOC", "A19 跨院借用夹具")

    sec = "A19-C1 跨院申请：teacher102 页面表单"
    b.login(sec, "teacher102")
    b.db(sec, SQL_ENV_PROBE, ["db=$ENV_DB", "marker=$ENV_MARKER"], ["ENV_CODE=ENV_CODE"],
         name="env_probe")
    open_loan_list(b, sec, "teacher102")
    b.click(sec, "teacher102", "a19.loan.create")
    b.wait(sec, "teacher102", "a19.loan.create.form")
    pick_device(b, sec, "teacher102")
    b.input(sec, "teacher102", "a19.loan.create.purpose",
            f"{mark} A19 跨院借用：联合实验（信息学院设备·机械学院使用）")
    b.input(sec, "teacher102", "a19.loan.create.borrow", ts(borrow_at))
    b.input(sec, "teacher102", "a19.loan.create.due", ts(due_at))
    b.click(sec, "teacher102", "a19.loan.create.submit")
    b.wait_fixed(sec, "teacher102", 1500)
    b.pick(sec, SQL_LOAN_BY_PURPOSE.format(like=like),
           ["LOAN_ID=loan_id", "LOAN_CODE=loan_code", "LOAN_VER=version"], name="pick_loan")
    b.db(sec, SQL_LOAN_STATE, ["loan_status=SUBMITTED",
                               "borrow_scope=INTERNAL_CROSS_COLLEGE",
                               f"borrower_user_id={uid_teacher}",
                               "borrower_kind=INTERNAL"],
         ["LOAN=LOAN_ID"], name="loan_submitted_cross")
    db_count(b, sec, SQL_OCC_ACTIVE, ["LOAN=LOAN_ID"], "n=0", "no_occupancy_before_approve")
    b.db(sec, SQL_APPROVAL_NODE, ["node_code=FROM_LAB"], ["LOAN=LOAN_ID"],
         name="approval_node_lab")

    sec = "A19-C2 实验室节点：lab_manager01 页面审批"
    b.login(sec, "lab_manager01")
    open_loan_list(b, sec, "lab_manager01")
    row_scope(b, sec, "lab_manager01")
    b.click(sec, "lab_manager01", "a19.loan.row.approve")
    b.scope_main(sec, "lab_manager01")
    b.wait(sec, "lab_manager01", "a19.decision.form")
    b.click(sec, "lab_manager01", "a19.decision.approve")
    b.input(sec, "lab_manager01", "a19.decision.comment", f"{mark} 实验室同意：跨院联合实验")
    b.click(sec, "lab_manager01", "a19.decision.submit")
    b.wait_fixed(sec, "lab_manager01", 1500)
    b.db(sec, SQL_LOAN_STATE, ["loan_status=PENDING_COLLEGE"], ["LOAN=LOAN_ID"],
         name="loan_pending_college")
    db_count(b, sec, SQL_OCC_ACTIVE, ["LOAN=LOAN_ID"], "n=0", "no_occupancy_pending_college")
    b.db(sec, SQL_APPROVAL_NODE, ["node_code=FROM_COLLEGE"], ["LOAN=LOAN_ID"],
         name="approval_node_college")
    b.db(sec, "select count(*) as n from asset_approval_task t "
              "join asset_loan l on l.approval_instance_id = t.instance_id "
              "where l.loan_id = :LOAN and t.node_code = 'FROM_COLLEGE' "
              f"and t.scope_id = {lab['college_id']}",
         ["n=1"], ["LOAN=LOAN_ID"], name="college_scope_is_device_college")

    sec = "A19-C3 学院节点：appr101 页面审批（设备所属学院）"
    b.login(sec, "appr101")
    open_loan_list(b, sec, "appr101")
    row_scope(b, sec, "appr101")
    b.click(sec, "appr101", "a19.loan.row.approve")
    b.scope_main(sec, "appr101")
    b.wait(sec, "appr101", "a19.decision.form")
    b.click(sec, "appr101", "a19.decision.approve")
    b.input(sec, "appr101", "a19.decision.comment", f"{mark} 学院同意：设备所属学院审批通过")
    b.click(sec, "appr101", "a19.decision.submit")
    b.wait_fixed(sec, "appr101", 1500)
    b.db(sec, SQL_LOAN_STATE, ["loan_status=APPROVED", f"college_approved_by={uid_appr}"],
         ["LOAN=LOAN_ID"], name="loan_approved_by_college")
    db_count(b, sec, SQL_OCC_ACTIVE, ["LOAN=LOAN_ID"], "n=1", "occupancy_active_after_approve")
    b.db(sec, "select lab_id, department_id, service_status from asset_device "
              "where device_id = :DEV",
         [f"lab_id={lab['lab_id']}", "service_status=READY"], ["DEV=DEV_ID"],
         name="device_owner_unchanged")

    sec = "A19-C4 经办交出：clerk101 交出页表单"
    b.login(sec, "clerk101")
    open_loan_list(b, sec, "clerk101")
    row_scope(b, sec, "clerk101")
    b.click(sec, "clerk101", "a19.loan.row.handover")
    b.scope_main(sec, "clerk101")
    b.wait(sec, "clerk101", "a19.handover.page", timeout=30000)
    b.wait(sec, "clerk101", "a19.handover.form", timeout=25000)
    b.input(sec, "clerk101", "a19.handover.accessories", f"{mark} 配件齐全：电源线 1 根")
    b.input(sec, "clerk101", "a19.handover.note", f"{mark} 外观完好")
    b.click(sec, "clerk101", "a19.handover.submit")
    b.wait_fixed(sec, "clerk101", 1800)
    b.db(sec, SQL_LOAN_STATE, ["loan_status=HANDOVER_PENDING",
                               f"recipient_user_id={uid_teacher}"],
         ["LOAN=LOAN_ID"], name="loan_handover_pending")
    b.db(sec, "select count(*) as n from asset_loan_handover where loan_id = :LOAN "
              f"and handover_by = {uid_clerk}",
         ["n=1"], ["LOAN=LOAN_ID"], name="handover_by_clerk")

    sec = "A19-C5 借用人本人确认收到"
    b.login(sec, "teacher102")
    open_loan_list(b, sec, "teacher102")
    row_scope(b, sec, "teacher102")
    b.click(sec, "teacher102", "a19.loan.row.receive")
    b.scope_main(sec, "teacher102")
    b.wait(sec, "teacher102", "a19.receive.form")
    b.click(sec, "teacher102", "a19.receive.accept")
    b.input(sec, "teacher102", "a19.receive.comment", f"{mark} 本人已收到实物")
    b.click(sec, "teacher102", "a19.receive.submit")
    b.wait_fixed(sec, "teacher102", 1500)
    b.db(sec, SQL_LOAN_STATE, ["loan_status=BORROWED"], ["LOAN=LOAN_ID"],
         name="loan_borrowed")
    b.db(sec, "select count(*) as n from asset_device_occupancy where device_id = :DEV "
              "and occupancy_status = 'ACTIVE' and release_seq = 0", ["n=1"], ["DEV=DEV_ID"],
         name="device_occupied_while_borrowed")

    sec = "A19-C6 借用人申请归还（归还页）"
    b.login(sec, "teacher102")
    open_loan_list(b, sec, "teacher102")
    row_scope(b, sec, "teacher102")
    b.click(sec, "teacher102", "a19.loan.row.return_request")
    b.scope_main(sec, "teacher102")
    b.wait(sec, "teacher102", "a19.rr.page", timeout=30000)
    b.wait(sec, "teacher102", "a19.rr.form", timeout=25000)
    b.input(sec, "teacher102", "a19.rr.note", f"{mark} 实验结束，申请归还")
    b.click(sec, "teacher102", "a19.rr.submit")
    b.wait_fixed(sec, "teacher102", 1500)
    b.db(sec, SQL_LOAN_STATE, ["loan_status=RETURN_PENDING"], ["LOAN=LOAN_ID"],
         name="loan_return_pending")
    b.db(sec, SQL_LOAN_STATE, [f"recipient_user_id={uid_teacher}"], ["LOAN=LOAN_ID"],
         name="return_pending_keeps_recipient")

    sec = "A19-C7 实验室负责人归还核验 PASS → RETURNED"
    b.login(sec, "lab_manager01")
    open_loan_list(b, sec, "lab_manager01")
    row_scope(b, sec, "lab_manager01")
    b.click(sec, "lab_manager01", "a19.loan.row.return_receive")
    b.scope_main(sec, "lab_manager01")
    b.wait(sec, "lab_manager01", "a19.rcv.page", timeout=30000)
    b.wait(sec, "lab_manager01", "a19.rcv.form", timeout=25000)
    b.click(sec, "lab_manager01", "a19.rcv.pass")
    b.input(sec, "lab_manager01", "a19.rcv.accessories", f"{mark} 配件齐全")
    b.input(sec, "lab_manager01", "a19.rcv.condition", f"{mark} 外观完好")
    b.click(sec, "lab_manager01", "a19.rcv.submit")
    b.wait_fixed(sec, "lab_manager01", 1800)
    b.db(sec, SQL_LOAN_STATE, ["loan_status=RETURNED"], ["LOAN=LOAN_ID"],
         name="loan_returned")
    db_count(b, sec, SQL_OCC_RELEASED, ["LOAN=LOAN_ID"], "n=1", "occupancy_released")
    b.db(sec, "select service_status from asset_device where device_id = :DEV",
         ["service_status=READY"], ["DEV=DEV_ID"], name="device_ready_after_return")
    b.db(sec, "select count(*) as n from asset_device_occupancy where device_id = :DEV "
              "and occupancy_status = 'ACTIVE' and release_seq = 0", ["n=0"], ["DEV=DEV_ID"],
         name="device_no_active_occ_after_return")
    b.db(sec, SQL_EVENT.format(action="RETURN_RECEIVED"), ["n=1"], ["LOAN=LOAN_ID"],
         name="event_return_received")
    b.db(sec, "select count(*) as n from asset_loan where loan_id = :LOAN "
              "and borrow_scope = 'INTERNAL_CROSS_COLLEGE'",
         ["n=1"], ["LOAN=LOAN_ID"], name="scope_kept_cross_college")
    return b


def build_case_external(mark: str, elements: dict[str, int], users: dict[str, str],
                        lab: dict) -> p8.Builder:
    # DB/PICK 步骤用「本用例第一个完成 LOGIN 的会话」：引擎每步结束都会校验
    # page.url 的 origin，而 DB 步骤落到一个尚未登录的新会话（about:blank）会直接
    # VALIDATION_ERROR（"仅允许明确的 http/https 地址"）。所以这里固定用 schclerk
    # —— 两条用例的 C0/E0 第一件事就是 schclerk 登录。
    b = p8.Builder(mark, elements, db_session="schclerk")
    like = sql_like(f"{mark} A19 校外借用")
    now = datetime.now().replace(microsecond=0)
    borrow_at = (now + timedelta(days=9)).replace(hour=9, minute=0, second=0)
    due_at = (now + timedelta(days=11)).replace(hour=18, minute=0, second=0)
    ts = lambda value: value.strftime("%Y-%m-%d %H:%M:%S")  # noqa: E731
    org = f"{mark}-校外联合实验室"
    contact = f"{mark}-校外联系人"
    phone = "13900002222"
    id_no = "110101199203044321"
    receipt_no = f"{mark}-RCPT-01"
    uid_teacher = uid_of("teacher01", users)
    # 担保人 = lab_manager02（lab2 负责人，与 lab1 设备无关，具备 LOAN_SPONSOR）。
    # 前提：be-a19 修掉「参与人可见被 scopeLabIds AND 掉」的列表缺陷，否则 lab 范围的担保人
    # 在列表里看不到别院设备上的校外单（详情可见，但页面闭环需要从列表点进详情）。
    uid_sponsor = uid_of("lab_manager02", users)
    uid_clerk = uid_of("clerk101", users)
    uid_lab = uid_of("lab_manager01", users)
    uid_appr = uid_of("appr101", users)
    uid_schappr = uid_of("schappr", users)

    sec = "A19-E0 运行期夹具：schclerk 建档 + 负责人放开开放范围"
    runtime_device_setup(b, sec, mark, lab, f"{mark}-XEXT-LOC", "A19 校外借用夹具")

    sec = "A19-E1 校外开关：schclerk 打开（幂等 API）+ 页面确认已开启"
    b.login(sec, "schclerk")
    b.db(sec, SQL_ENV_PROBE, ["db=$ENV_DB", "marker=$ENV_MARKER"], ["ENV_CODE=ENV_CODE"],
         name="env_probe")
    # 开关是全局幂等状态：上一轮若异常残留为开启，页面上的「开启」按钮就不存在，
    # 用 step 分支做不到；因此开关本身用真实接口（同一个人、同一权限），页面只负责
    # 断言 UI 已反映该状态，并把「校外借用」入口点开 —— 借用申请仍然全程走页面表单。
    b.req("schclerk", sec, "POST", "/dev-api/asset/loans/policy/external",
          '{"enabled": true}', "POLICY_ON")
    b.ok("schclerk", sec, "/policy/external", "POST")
    b.db(sec, SQL_POLICY, ["enabled=1"], name="external_policy_enabled")
    # schclerk 没有 asset:loan:add：页面上不渲染「新建借用」按钮，打开对话框这一步做不到。
    # 开关的页面效果改在 E2（teacher01 有 add）确认：对话框里的策略提示必须显示「已开启」。

    sec = "A19-E2 校外申请：teacher01 页面表单（单位/联系人/证件/担保人）"
    b.login(sec, "teacher01")
    open_loan_list(b, sec, "teacher01")
    b.click(sec, "teacher01", "a19.loan.create")
    b.wait(sec, "teacher01", "a19.loan.create.form")
    b.wait(sec, "teacher01", "a19.loan.create.policy_alert")
    b.assert_text(sec, "teacher01", "a19.loan.create.policy_alert", "校外借用已开启")
    b.click(sec, "teacher01", "a19.loan.create.kind_external")
    b.wait_fixed(sec, "teacher01", 500)
    b.input(sec, "teacher01", "a19.loan.create.org", org)
    b.input(sec, "teacher01", "a19.loan.create.contact", contact)
    b.input(sec, "teacher01", "a19.loan.create.phone", phone)
    select(b, sec, "teacher01", "a19.loan.create.idtype", "身份证")
    b.input(sec, "teacher01", "a19.loan.create.idno", id_no)
    # 担保人远程下拉：普通教师没有 system:user:list，候选为空 → 按页面提示直接输入用户 ID
    select(b, sec, "teacher01", "a19.loan.create.sponsor", str(uid_sponsor),
           query=str(uid_sponsor))
    pick_device(b, sec, "teacher01")
    b.input(sec, "teacher01", "a19.loan.create.purpose",
            f"{mark} A19 校外借用：第三方检测联合实验")
    b.input(sec, "teacher01", "a19.loan.create.borrow", ts(borrow_at))
    b.input(sec, "teacher01", "a19.loan.create.due", ts(due_at))
    b.click(sec, "teacher01", "a19.loan.create.submit")
    b.wait_fixed(sec, "teacher01", 1800)
    b.pick(sec, SQL_LOAN_BY_PURPOSE.format(like=like),
           ["LOAN_ID=loan_id", "LOAN_CODE=loan_code", "LOAN_VER=version"], name="pick_ext_loan")
    b.db(sec, SQL_LOAN_STATE, ["loan_status=SPONSOR_PENDING", "borrow_scope=EXTERNAL",
                               "borrower_kind=EXTERNAL", f"borrower_user_id={uid_teacher}",
                               f"sponsor_user_id={uid_sponsor}"],
         ["LOAN=LOAN_ID"], name="ext_created_sponsor_pending")
    b.db(sec, "select case when borrower_department_id is null then 1 else 0 end as ok "
              "from asset_loan where loan_id = :LOAN", ["ok=1"], ["LOAN=LOAN_ID"],
         name="ext_borrower_department_null")
    db_count(b, sec, SQL_OCC_ACTIVE, ["LOAN=LOAN_ID"], "n=0", "ext_no_occupancy")

    sec = "A19-E3 担保人本人确认：lab_manager02 详情页"
    b.login(sec, "lab_manager02")
    open_loan_list(b, sec, "lab_manager02")
    row_scope(b, sec, "lab_manager02")
    b.click(sec, "lab_manager02", "a19.loan.row.detail")
    b.scope_main(sec, "lab_manager02")
    b.wait(sec, "lab_manager02", "a19.detail.page", timeout=30000)
    b.wait(sec, "lab_manager02", "a19.detail.sponsor_card")
    b.click(sec, "lab_manager02", "a19.detail.sponsor_confirm")
    b.wait(sec, "lab_manager02", "a19.detail.sponsor_form")
    b.click(sec, "lab_manager02", "a19.detail.sponsor_approve")
    b.input(sec, "lab_manager02", "a19.detail.sponsor_remark", f"{mark} 本人知悉并担保")
    b.click(sec, "lab_manager02", "a19.detail.sponsor_submit")
    b.wait_fixed(sec, "lab_manager02", 1500)
    b.db(sec, SQL_LOAN_STATE, ["loan_status=SUBMITTED"], ["LOAN=LOAN_ID"],
         name="ext_sponsor_confirmed")
    b.db(sec, "select case when sponsor_confirmed_at is null then 0 else 1 end as ok "
              "from asset_loan where loan_id = :LOAN", ["ok=1"], ["LOAN=LOAN_ID"],
         name="ext_sponsor_confirmed_at")
    # 详情页三条对外可见的证据：范围徽标 / 审批进度 / 校外信息（单元号）
    # FE 的 loanScopeLabel('EXTERNAL') 就是「校外」（短标签），不是「校外借用」
    b.assert_text(sec, "lab_manager02", "a19.detail.scope", "校外")
    b.assert_text(sec, "lab_manager02", "a19.detail.approval_progress", "实验室")
    b.assert_text(sec, "lab_manager02", "a19.detail.external_contact", contact)
    b.db(sec, SQL_APPROVAL_NODE, ["node_code=FROM_LAB"], ["LOAN=LOAN_ID"],
         name="ext_node_lab")
    db_count(b, sec, SQL_APPROVAL_NODES, ["LOAN=LOAN_ID"], "n=3", "ext_three_nodes")

    sec = "A19-E4 三级审批：实验室 → 学院 → 学校"
    for alias, expect_status, node, actor in (
            ("lab_manager01", "PENDING_COLLEGE", "FROM_COLLEGE", "lab"),
            ("appr101", "PENDING_SCHOOL", "SCHOOL", "college"),
            ("schappr", "APPROVED", None, "school")):
        b.login(sec, alias)
        open_loan_list(b, sec, alias)
        row_scope(b, sec, alias)
        b.click(sec, alias, "a19.loan.row.approve")
        b.scope_main(sec, alias)
        b.wait(sec, alias, "a19.decision.form")
        b.click(sec, alias, "a19.decision.approve")
        b.input(sec, alias, "a19.decision.comment", f"{mark} {actor} 节点同意")
        b.click(sec, alias, "a19.decision.submit")
        b.wait_fixed(sec, alias, 1500)
        b.db(sec, SQL_LOAN_STATE, [f"loan_status={expect_status}"], ["LOAN=LOAN_ID"],
             name=f"ext_status_{actor}")
        if node:
            b.db(sec, SQL_APPROVAL_NODE, [f"node_code={node}"], ["LOAN=LOAN_ID"],
                 name=f"ext_next_node_{actor}")
    b.db(sec, SQL_LOAN_STATE, [f"college_approved_by={uid_appr}",
                               f"school_approved_by={uid_schappr}"],
         ["LOAN=LOAN_ID"], name="ext_approvers_recorded")
    db_count(b, sec, SQL_OCC_ACTIVE, ["LOAN=LOAN_ID"], "n=1", "ext_occupancy_active")

    sec = "A19-E5 校外交接：学院资产员（设备学院）交出页填签收依据"
    # 交出能力 LOAN_HANDOVER 在学院资产员/实验室负责人；学校经办没有该能力（也没有该菜单），
    # 所以校外交出由设备所属学院的 clerk101 办理，"经办"就是这笔校外单的实际操作者。
    b.login(sec, "clerk101")
    open_loan_list(b, sec, "clerk101")
    row_scope(b, sec, "clerk101")
    b.click(sec, "clerk101", "a19.loan.row.handover")
    b.scope_main(sec, "clerk101")
    b.wait(sec, "clerk101", "a19.handover.page", timeout=30000)
    b.wait(sec, "clerk101", "a19.handover.form", timeout=25000)
    b.input(sec, "clerk101", "a19.handover.receiver", contact)
    select(b, sec, "clerk101", "a19.handover.receipt_type", "纸质签收单")
    b.input(sec, "clerk101", "a19.handover.receipt_no", receipt_no)
    b.input(sec, "clerk101", "a19.handover.receipt_note", f"{mark} 校外单位盖章签收")
    b.input(sec, "clerk101", "a19.handover.accessories", f"{mark} 配件齐全")
    b.input(sec, "clerk101", "a19.handover.note", f"{mark} 外观完好")
    b.click(sec, "clerk101", "a19.handover.submit")
    b.wait_fixed(sec, "clerk101", 1800)
    b.db(sec, SQL_LOAN_STATE, ["loan_status=BORROWED",
                               f"operator_user_id={uid_clerk}",
                               "receipt_type=PAPER",
                               f"receipt_no={receipt_no}"],
         ["LOAN=LOAN_ID"], name="ext_borrowed_receipt")
    b.db(sec, "select case when recipient_user_id is null then 1 else 0 end as ok "
              "from asset_loan where loan_id = :LOAN", ["ok=1"], ["LOAN=LOAN_ID"],
         name="ext_no_recipient")
    b.db(sec, "select count(*) as n from asset_loan where loan_id = :LOAN "
              f"and external_receiver_name = '{contact}'",
         ["n=1"], ["LOAN=LOAN_ID"], name="ext_receiver_name")
    db_count(b, sec, SQL_EVENT.format(action="RECEIVE"), ["LOAN=LOAN_ID"], "n=0",
             "ext_no_receive_event")
    db_count(b, sec, SQL_EVENT.format(action="EXTERNAL_HANDOVER"), ["LOAN=LOAN_ID"], "n=1",
             "ext_handover_event")
    b.db(sec, SQL_SYS_USER.format(name=contact), ["n=0"], name="ext_contact_no_sys_user")

    sec = "A19-E6 详情页证据：签收卡 / 校外信息（脱敏）/ 时间线"
    b.login(sec, "teacher01")
    open_loan_list(b, sec, "teacher01")
    row_scope(b, sec, "teacher01")
    b.click(sec, "teacher01", "a19.loan.row.detail")
    b.scope_main(sec, "teacher01")
    b.wait(sec, "teacher01", "a19.detail.page", timeout=30000)
    b.wait(sec, "teacher01", "a19.detail.receipt_card")
    b.assert_text(sec, "teacher01", "a19.detail.receipt_no", receipt_no)
    b.assert_text(sec, "teacher01", "a19.detail.external_receiver", contact)
    b.assert_text(sec, "teacher01", "a19.detail.external_unit", org)
    b.assert_text(sec, "teacher01", "a19.detail.receipt_type", "纸质签收单")
    b.assert_text(sec, "teacher01", "a19.detail.timeline", "EXTERNAL_HANDOVER")
    b.assert_text(sec, "teacher01", "a19.detail.external_idno", "*")
    b.db(sec, "select count(*) as n from asset_loan where loan_id = :LOAN "
              f"and borrower_id_no = '{id_no}' and borrower_contact_phone = '{phone}'",
         ["n=1"], ["LOAN=LOAN_ID"], name="ext_plain_fields_stored")

    sec = "A19-E7 担保人发起归还 → 实验室负责人核验 PASS"
    b.login(sec, "lab_manager02")
    open_loan_list(b, sec, "lab_manager02")
    row_scope(b, sec, "lab_manager02")
    b.click(sec, "lab_manager02", "a19.loan.row.return_request")
    b.scope_main(sec, "lab_manager02")
    b.wait(sec, "lab_manager02", "a19.rr.page", timeout=30000)
    b.wait(sec, "lab_manager02", "a19.rr.form", timeout=25000)
    b.input(sec, "lab_manager02", "a19.rr.note", f"{mark} 担保人代为申请归还")
    b.click(sec, "lab_manager02", "a19.rr.submit")
    b.wait_fixed(sec, "lab_manager02", 1500)
    b.db(sec, SQL_LOAN_STATE, ["loan_status=RETURN_PENDING"], ["LOAN=LOAN_ID"],
         name="ext_return_pending")
    b.db(sec, SQL_LOAN_STATE, [f"return_receiver_user_id={uid_lab}"], ["LOAN=LOAN_ID"],
         name="ext_return_receiver_is_lab_manager")

    b.login(sec, "lab_manager01")
    open_loan_list(b, sec, "lab_manager01")
    row_scope(b, sec, "lab_manager01")
    b.click(sec, "lab_manager01", "a19.loan.row.return_receive")
    b.scope_main(sec, "lab_manager01")
    b.wait(sec, "lab_manager01", "a19.rcv.page", timeout=30000)
    b.wait(sec, "lab_manager01", "a19.rcv.form", timeout=25000)
    b.click(sec, "lab_manager01", "a19.rcv.pass")
    b.input(sec, "lab_manager01", "a19.rcv.accessories", f"{mark} 校外归还配件齐全")
    b.input(sec, "lab_manager01", "a19.rcv.condition", f"{mark} 外观完好")
    b.click(sec, "lab_manager01", "a19.rcv.submit")
    b.wait_fixed(sec, "lab_manager01", 1800)
    b.db(sec, SQL_LOAN_STATE, ["loan_status=RETURNED", "borrow_scope=EXTERNAL"],
         ["LOAN=LOAN_ID"], name="ext_returned")
    db_count(b, sec, SQL_OCC_RELEASED, ["LOAN=LOAN_ID"], "n=1", "ext_occupancy_released")
    db_count(b, sec, SQL_EVENT.format(action="RETURN_RECEIVED"), ["LOAN=LOAN_ID"], "n=1",
             "ext_return_event")
    b.db(sec, "select count(*) as n from asset_loan_document where loan_id = :LOAN",
         ["n=0"], ["LOAN=LOAN_ID"], name="ext_no_orphan_documents")

    sec = "A19-E8 收尾：把校外开关关回（清理动作，不作为业务证据）"
    b.login(sec, "schclerk")
    b.req("schclerk", sec, "POST", "/dev-api/asset/loans/policy/external",
          '{"enabled": false}', "POLICY_OFF")
    b.ok("schclerk", sec, "/policy/external", "POST")
    b.db(sec, SQL_POLICY, ["enabled=0"], name="external_policy_disabled")
    return b


CASES = [
    {"key": "CROSS", "name": CASE_CROSS, "build": build_case_cross},
    {"key": "EXTERNAL", "name": CASE_EXTERNAL, "build": build_case_external},
]


# ---------------------------------------------------------------- 就绪度（探针，不当证据）
def contract_readiness() -> dict:
    problems: list[str] = []
    detail: dict = {}
    conn = p8.sut_db()
    try:
        with conn.cursor() as cur:
            cur.execute("select column_name as c from information_schema.columns "
                        "where table_schema = database() and table_name = 'asset_loan' "
                        "and column_name in ('borrow_scope','borrower_kind','sponsor_user_id',"
                        "'sponsor_confirmed_at','approval_instance_id','operator_user_id',"
                        "'external_receiver_name','receipt_type','receipt_no','college_approved_by',"
                        "'school_approved_by')")
            cols = sorted(row["c"] for row in cur.fetchall())
            detail["loanColumns"] = cols
            if len(cols) < 11:
                problems.append(f"迁移 073 未应用：asset_loan 缺列 {sorted(set([
                    'borrow_scope','borrower_kind','sponsor_user_id','sponsor_confirmed_at',
                    'approval_instance_id','operator_user_id','external_receiver_name',
                    'receipt_type','receipt_no','college_approved_by','school_approved_by']) - set(cols))}")
            cur.execute("select table_name as t from information_schema.tables "
                        "where table_schema = database() and table_name in "
                        "('asset_loan_scope_policy','asset_loan_document','asset_env_probe')")
            tables = sorted(row["t"] for row in cur.fetchall())
            detail["tables"] = tables
            if len(tables) < 3:
                problems.append(f"迁移 073 未应用：缺表 {tables}")
            cur.execute("select column_name as c from information_schema.columns "
                        "where table_schema = database() and table_name = 'asset_loan_extension' "
                        "and column_name in ('route_stage','stage_by')")
            ext_cols = sorted(row["c"] for row in cur.fetchall())
            detail["extensionColumns"] = ext_cols
            if len(ext_cols) < 2:
                problems.append(f"迁移 073 未应用：asset_loan_extension 缺列 {ext_cols}")
    except Exception as error:  # noqa: BLE001
        problems.append(f"A 库连接失败：{error}")
    finally:
        conn.close()

    try:
        sut = sut_client()
        status, body = sut.api_as("schclerk", "GET", "/asset/loans/policy/external")
        detail["policyProbe"] = {"http": status, "code": body.get("code") if isinstance(body, dict) else None}
        if status != 200 or (isinstance(body, dict) and body.get("code") != 200):
            problems.append("后端 A19 接口未就绪：GET /asset/loans/policy/external 不可用")
    except Exception as error:  # noqa: BLE001
        problems.append(f"后端探活异常：{error}")
    detail["problems"] = problems
    detail["ready"] = not problems
    return detail


# ---------------------------------------------------------------- 证据
def slim_task(task: dict) -> dict:
    keep = ("id", "status", "project_id", "run_id", "case_ids", "repeat_count", "created_at",
            "started_at", "finished_at", "error_code", "message", "quality_status", "progress")
    return {key: task.get(key) for key in keep}


def write_evidence(task_id: int, payload: dict) -> Path:
    EVIDENCE.mkdir(parents=True, exist_ok=True)
    path = EVIDENCE / f"worker-a19-task{task_id}.json"
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, default=str),
                    encoding="utf-8")
    return path


def build_all(mark: str, elements: dict[str, int], users: dict[str, str],
              lab: dict) -> dict[str, p8.Builder]:
    return {case["key"]: case["build"](mark, elements, users, lab) for case in CASES}


def assemble(task_id: int, mark: str, frozen: dict | None, builders: dict[str, p8.Builder],
             case_ids: dict[str, int], lab: dict) -> dict:
    out = {"task": p8.call("GET", f"/tasks/{task_id}"),
           "results": p8.task_results_payload(task_id)}
    ordered = [case["key"] for case in CASES if case["key"] in builders]
    named_by_case = {str(index): builders[key].named for index, key in enumerate(ordered, start=1)}
    summary = p8.summarize(out["results"], named_by_case, builders)
    return {
        "kind": "worker-a19-run",
        "generatedAt": datetime.now().isoformat(timespec="seconds"),
        "mark": mark,
        "caseIds": case_ids,
        "lab": lab,
        "frozen": frozen,
        "task": slim_task(out["task"]),
        "screenshots": p8.screenshot_sample(task_id),
        "summary": summary,
        "results": p8.slim_results(out["results"]),
    }


def print_report(payload: dict, path: Path) -> None:
    task = payload["task"]
    counts = payload["summary"]["counts"]
    print(json.dumps({"taskId": task.get("id"), "status": task.get("status"),
                      "caseIds": payload.get("caseIds"), "mark": payload.get("mark"),
                      "steps": counts,
                      "screenshots": {k: payload["screenshots"][k]
                                      for k in ("sampled", "nonBlankCount", "urlOkCount")},
                      "evidence": str(path)}, ensure_ascii=False, indent=2, default=str))
    for case in payload["summary"]["cases"]:
        print(f"  [case {case['caseNo']} {case['caseName']}] status={case['status']} "
              f"steps={case['steps']} pass={case['passed']} assertDb={case['assertDb']}")
        for item in case["sections"]:
            print(f"      · {item['section']}: steps={item['steps']} pass={item['passed']} "
                  f"fail={item['failed']} assertDb={item['assertDb']} "
                  f"pageActions={item['pageActions']}")
    for item in payload["summary"]["failures"][:40]:
        print(f"  FAIL case {item['caseNo']} step {item['stepNo']} {item['keyword']} "
              f"{item['section']} {item['errorCode']} {str(item['message'])[:220]}")
    for label, item in payload["summary"]["finalAssertions"].items():
        print(f"  · {label} expect={item['expect']} "
              f"rows={json.dumps(item['rows'], ensure_ascii=False, default=str)[:260]}")


def task_mark(task_id: int) -> str | None:
    conn = p8.platform_db()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT snapshot FROM task_case WHERE task_id=%s ORDER BY case_no LIMIT 1",
                        (task_id,))
            row = cur.fetchone()
    finally:
        conn.close()
    if not row:
        return None
    text = row["snapshot"] if isinstance(row["snapshot"], str) else json.dumps(
        row["snapshot"], ensure_ascii=False)
    index = text.find(MARK_PREFIX)
    return text[index:index + len(MARK_PREFIX) + 6] if index >= 0 else None


# ---------------------------------------------------------------- 离线自检
def self_check() -> dict:
    """不联网、不写库：用假元素 id 构建两条用例，检查步骤结构是否自洽。

    检查项：物料/会话齐全；UI 步骤都有元素；PICK_DATA 变量名不与平台内置变量冲突；
    每条用例都含真实页面动作与 ASSERT_DB；占位符引用的变量都在前面定义过。
    """
    elements = {spec["key"]: index + 1 for index, spec in enumerate(ELEMENTS)}
    users = {alias: f"user_{alias}" for alias in ALIASES}
    fixture = {"lab_id": 1, "lab_name": "自查实验室", "college_id": 1}
    problems: list[str] = []
    out: dict = {"cases": {}}
    # 离线自检不查库：把 uid_of 临时替换成常量，避免自检依赖 DB 连接。
    global uid_of
    saved_uid_of = uid_of
    uid_of = lambda alias, users: 1000  # noqa: E731
    try:
        builders = {case["key"]: case["build"](
            "AI_AUTO_TEST_SELF_000000", elements, users, fixture) for case in CASES}
    finally:
        uid_of = saved_uid_of
    for case in CASES:
        builder = builders[case["key"]]
        steps = builder.steps
        codes: dict[str, int] = {}
        picked: set[str] = set()
        for index, step in enumerate(steps, start=1):
            code = step["keyword_code"]
            codes[code] = codes.get(code, 0) + 1
            if not step.get("session"):
                problems.append(f"{case['key']} 第 {index} 步没有 session")
            if code in ("CLICK", "INPUT", "SELECT") and not step.get("element_id"):
                problems.append(f"{case['key']} 第 {index} 步 {code} 缺元素")
            if code == "PICK_DATA":
                for name in step["params"].get("into") or []:
                    key = name.partition("=")[0].strip()
                    if key in BUILTIN_VARS:
                        problems.append(f"{case['key']} PICK_DATA 变量 {key} 与内置变量冲突")
                    picked.add(key)
            for value in json.dumps(step.get("params") or {}, ensure_ascii=False).split("${")[1:]:
                name = value.split("}", 1)[0]
                if name not in BUILTIN_VARS and name not in picked:
                    problems.append(f"{case['key']} 第 {index} 步引用了未定义变量 {name}")
        ui = sum(codes.get(key, 0) for key in ("OPEN", "WAIT", "CLICK", "INPUT", "SELECT", "SCOPE"))
        if ui < 20:
            problems.append(f"{case['key']} 页面动作过少（{ui}）")
        # SELECT 不是每条用例都必须（跨院用例的设备下拉改成「展开+点选项」，没有 SELECT）
        for code in ("PICK_DATA", "ASSERT_DB", "CLICK", "INPUT"):
            if not codes.get(code):
                problems.append(f"{case['key']} 缺少 {code}")
        out["cases"][case["key"]] = {"steps": len(steps), "ui": ui, "keywords": codes}
    out["problems"] = problems
    out["ok"] = not problems
    return out


# ---------------------------------------------------------------- main
def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--mark", default=None,
                        help=f"复用上一轮 MARK（默认 {MARK_PREFIX} + 6 位随机）")
    parser.add_argument("--timeout", type=int, default=5400)
    parser.add_argument("--no-submit", action="store_true", help="只建/更新用例与草稿任务，不提交")
    parser.add_argument("--submit", action="store_true", help="提交并轮询")
    parser.add_argument("--submit-task", type=int, default=None, help="提交一个已建好的任务")
    parser.add_argument("--task-id", type=int, default=None, help="已有任务：只轮询并重写证据")
    parser.add_argument("--force", action="store_true", help="契约未就绪也提交（会得到一堆假失败）")
    parser.add_argument("--self-check", action="store_true",
                        help="只做离线结构自检（不联网、不写平台库）")
    args = parser.parse_args()

    if args.self_check:
        print(json.dumps(self_check(), ensure_ascii=False, indent=2))
        return

    readiness = contract_readiness()
    print("readiness", json.dumps(readiness, ensure_ascii=False))

    if args.task_id:
        frozen = p8.verify_frozen(args.task_id)
        mark = args.mark or task_mark(args.task_id)
        if not mark:
            raise SystemExit("无法从冻结快照里解析 A19 标识，请用 --mark 指定")
        lab = resolve_lab_context()
        pages = ensure_pages()
        elements = ensure_elements(pages)
        users = p8.runtime_users(sorted({a for case in CASES for a in ALIASES}))
        builders = build_all(mark, elements, users, lab)
        case_ids = {str(item.get("caseNo")): item.get("caseId") for item in frozen["cases"]}
        p8.poll_task(args.task_id, args.timeout)
        payload = assemble(args.task_id, mark, frozen, builders, case_ids, lab)
        path = write_evidence(args.task_id, payload)
        print_report(payload, path)
        return

    if args.submit_task:
        p8.ensure_env_free()
        mark_hint = args.mark
        # 先解析只读上下文：任务结束后环境会释放并**整库恢复**，那时读库会撞上空库窗口。
        lab = resolve_lab_context()
        elements = ensure_elements(ensure_pages())
        users = p8.runtime_users(sorted({a for case in CASES for a in ALIASES}))
        # 顺序不能反：submit 才把步骤冻结成 task_case.snapshot；冻结之前 verify_frozen 必然空。
        p8.do_submit(args.submit_task)
        frozen = p8.verify_frozen(args.submit_task)
        if frozen["problems"]:
            raise SystemExit("冻结快照自检失败：" + "；".join(frozen["problems"]))
        p8.poll_task(args.submit_task, args.timeout)
        mark = mark_hint or task_mark(args.submit_task)
        if not mark:
            raise SystemExit("无法解析 A19 标识，请用 --mark 指定")
        builders = build_all(mark, elements, users, lab)
        case_ids = {str(item.get("caseNo")): item.get("caseId") for item in frozen["cases"]}
        payload = assemble(args.submit_task, mark, frozen, builders, case_ids, lab)
        path = write_evidence(args.submit_task, payload)
        print_report(payload, path)
        return

    mark = args.mark or (MARK_PREFIX + f"{secrets.randbelow(10 ** 6):06d}")
    print("mark", mark)
    creds = p8.resolve_credentials(sorted({a for case in CASES for a in ALIASES}))
    p8.ensure_identities(creds)
    pages = ensure_pages()
    elements = ensure_elements(pages)
    users = p8.runtime_users(sorted(creds))
    lab = resolve_lab_context()
    print("lab", json.dumps(lab, ensure_ascii=False))
    case_ids = ensure_cases()

    builders = build_all(mark, elements, users, lab)
    preflights: dict[str, dict] = {}
    for case in CASES:
        p8.put_steps(case_ids[case["key"]], builders[case["key"]].steps)
        preflights[case["key"]] = p8.preflight(case_ids[case["key"]])
        print(f"case {case['key']} id={case_ids[case['key']]} "
              f"steps={len(builders[case['key']].steps)} "
              f"ui={preflights[case['key']]['uiSteps']} "
              f"keywords={json.dumps(preflights[case['key']]['keywordCounts'], ensure_ascii=False)}")

    task_id = p8.create_task([case_ids[case["key"]] for case in CASES])
    print("task", task_id, "case_ids", list(case_ids.values()),
          "(已建，未提交；冻结发生在 submit)")
    EVIDENCE.mkdir(parents=True, exist_ok=True)
    preflight_path = EVIDENCE / f"worker-a19-task{task_id}-preflight.json"
    preflight_path.write_text(json.dumps({
        "mark": mark, "taskId": task_id, "caseIds": case_ids, "lab": lab,
        "preflight": preflights, "readiness": readiness,
    }, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    print("preflight-evidence", str(preflight_path))

    if args.no_submit or not args.submit:
        return
    if not readiness["ready"] and not args.force:
        raise SystemExit("后端 A19 契约未就绪，拒绝提交（避免用一次租约换一堆假失败）："
                         + "；".join(readiness["problems"]))
    p8.ensure_env_free()
    p8.do_submit(task_id)
    frozen = p8.verify_frozen(task_id)
    print("frozen", json.dumps({"taskId": task_id, "problems": frozen["problems"]},
                               ensure_ascii=False))
    if frozen["problems"]:
        raise SystemExit("冻结快照自检失败：" + "；".join(frozen["problems"]))
    p8.poll_task(task_id, args.timeout)
    payload = assemble(task_id, mark, frozen, builders, case_ids, lab)
    path = write_evidence(task_id, payload)
    print_report(payload, path)


if __name__ == "__main__":
    main()
