"""P12 平台 Worker 正式验收用例（三条业务链，全部经平台 API 建、经 Worker 执行）。

为什么是三条
-----------
P12 的门槛是「新规则在真实运行和恢复后的 A 环境一致」，落成 Worker 证据就是三条链：

* **P12-01 主链**：购置申请 → 四节点批准 → 采购/合同/独立复核 → 分批到货 → 独立验收 →
  建账 → 财务入账 → 初始保管交接 → 借出申请 → 经办交出（领用）→ 借用人确认 → 申请归还 →
  负责人核验归还。终局断言：asset_device 恰 +1、source_unit_id 命中、lifecycle/custody/
  device_status 三段状态、财务金额=资产原值、保管历史恰 +1、借用 RETURNED 且占用
  RELEASED(release_seq>0)、经费 committed 只增合同额、审批四节点四个不同决定人。
* **P12-02 维修返工 + 盘点差异 + 处置核销**：报修 → 初诊 → 费用审批 → 指派 → 开工 →
  提交完成 → 验收退回（REWORK，round 1）→ 返工开工 → 再提交 → 验收通过（round 2）；
  盘点：建任务 → 下达基准 → 单行盘亏 → 复核提差异（MISSING/LOCATION 二选一按实际）
  → 提交处置 → 审批 → 衔接 → 办结；处置：SCRAP 全链到 WRITTEN_OFF + 一条 WRITEOFF。
* **P12-03 安全 + 越权 + 旧入口**：安全检查 → 记录 → 登记 HIGH 隐患（登记即暂停）→
  指派 → 整改 → 提交 → 复查退回（REWORK）→ 再整改 → 独立复查通过（CLOSED，复查人≠整改人）；
  越权（另一学院审批人复查 → 403 无 SAFETY_RECHECK 能力；另一实验室负责人整改 → 403 非被指派人），两次都断言状态不变；
  旧文件通道 `/common/download/resource` 命中受控命名空间与 `..` 一律 404；
  工作台深链：点快捷入口离开工作台 + 四条旧深链各自落到真实列表页根节点。

标识与清理（AGENTS.md 规则 5）
---------------------------
所有文本 / 序列号 / 幂等键都带 `AI_AUTO_TEST_AREDESIGN_P12_<6 位>`（MARK 常量），
设备 asset_code 以 MARK 为前缀，可用一条确定性谓词清干净：
`scripts/verify/sut_a_redesign/clean_worker_p12.py` 先存证据再按该谓词删（默认 dry-run）。

不伪造任何东西
-------------
本脚本只**建页面/元素/角色绑定/用例/步骤**，不写 task/result 行，也不直接往业务表插数据：
运行期 id 一律 `PICK_DATA` 按 MARK/谓词回查，写操作全部走真实接口（AGENTS.md 规则 8）。

用法
----
    # 只建/更新用例与草稿任务（默认，不提交；--no-submit 显式同义）
    .venv\\Scripts\\python.exe scripts/seed/create_worker_cases_p12.py
    # 提交并轮询（必须先确认环境池 FREE，且没有别的 Worker/探针在写同一个库）
    .venv\\Scripts\\python.exe scripts/seed/create_worker_cases_p12.py --submit
    # 复用已冻结的任务：只提交 + 汇总证据
    .venv\\Scripts\\python.exe scripts/seed/create_worker_cases_p12.py --submit-task <taskId>
    # 已有任务：只轮询 + 重写证据
    .venv\\Scripts\\python.exe scripts/seed/create_worker_cases_p12.py --task-id <taskId>
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import secrets
import time
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path

# ---------------------------------------------------------------- 复用 P8 的 Builder / 平台工具
ROOT = Path(__file__).resolve().parents[2]
_SPEC = importlib.util.spec_from_file_location("p8_worker_cases", ROOT / "scripts" / "seed"
                                               / "create_worker_cases_p8.py")
p8 = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(p8)

PROJECT_ID = p8.PROJECT_ID
EVIDENCE = p8.EVIDENCE                 # .local/aredesign/evidence
MARK_PREFIX = "AI_AUTO_TEST_AREDESIGN_P12_"
DB_SESSION = "clerk101"                # 本用例第一个登录 + DB 步骤宿主
BUILTIN_VARS = p8.BUILTIN_VARS         # TASK_ID / RUN_ID / CASE_RUN_ID 不能撞名
# 只能声明项目真的有的 capability（未声明会让整条用例 SKIP，见 HANDOVER §4「requires 不是自由标签」）
REQUIRES = ["module.archive", "module.inventory", "module.reports", "module.safety"]

PURCHASE_AMOUNT = "12000.00"           # 主链一台设备的批准额度（低于论证/校级阈值 → 4 节点）
MAINTENANCE_BUDGET = "5000.00"

ALIASES = [
    "clerk101", "schclerk", "teacher01", "lab_manager01", "procure", "schappr",
    "finance", "appr101", "appr102", "technician01", "technician02", "student01",
    "asset_mgr", "inspector", "lab_manager02",
]

# ---------------------------------------------------------------- 页面与元素（只登记 UI 断言要用的）
WB_PAGE = "p12.workbench"
LOAN_PAGE = "p12.loan"
TECH_PAGE = "p12.technical"
SCRAP_PAGE = "p12.scrap"
SAFETY_PAGE = "p12.safety"

PAGES = [
    (WB_PAGE, "资产工作台", "/workbench", "P12：工作台待办/快捷入口/深链落点"),
    (LOAN_PAGE, "设备借用", "/asset/loan", "P12：借用列表（旧深链落点）"),
    (TECH_PAGE, "技术档案", "/asset/technical", "P12：技术档案（旧深链落点）"),
    (SCRAP_PAGE, "设备处置", "/asset/scrap", "P12：处置列表（旧深链落点）"),
    (SAFETY_PAGE, "设备安全", "/asset/safety", "P12：安全检查/隐患/独立复查"),
]


def _element(key, name, locator, actions, *, page=WB_PAGE, control="text", fallbacks=(),
             constraints=None):
    return {
        "page": page, "key": key, "name": name, "control": control,
        "locator_type": "css", "locator_value": locator, "fallbacks": list(fallbacks),
        "actions": list(actions), "constraints": dict(constraints or {}),
    }


ELEMENTS = [
    _element("p12.wb.page", "工作台根节点", '[data-testid="workbench-page"]',
             ["WAIT", "ASSERT"]),
    _element("p12.wb.role", "工作台角色视图标签", '[data-testid="workbench-role"]',
             ["WAIT", "ASSERT"]),
    _element("p12.wb.quick0", "工作台快捷入口（第一个）", '[data-testid="workbench-quick-0"]',
             ["WAIT", "CLICK"], control="button"),
    _element("p12.loan.page", "借用列表根节点", '[data-testid="loan-page"]',
             ["WAIT", "ASSERT"], page=LOAN_PAGE),
    _element("p12.loan.table", "借用列表表格", '[data-testid="loan-list-table"]',
             ["WAIT", "ASSERT"], page=LOAN_PAGE),
    _element("p12.tech.page", "技术档案页根节点", '[data-testid="device-technical-page"]',
             ["WAIT", "ASSERT"], page=TECH_PAGE),
    _element("p12.scrap.page", "处置列表根节点", '[data-testid="scrap-page"]',
             ["WAIT", "ASSERT"], page=SCRAP_PAGE),
    _element("p12.safety.page", "安全检查页根节点", '[data-testid="safety-page"]',
             ["WAIT", "ASSERT"], page=SAFETY_PAGE),
]


# ---------------------------------------------------------------- SQL 片段（禁止裸 % / ${}）
def sql_like(mark: str) -> str:
    """`'<mark>%'` 的安全写法：SQL 文本里不出现字面 %（pymysql 会当参数占位符）。"""
    return f"concat('{mark}', char(37))"


def sql_contains(mark: str) -> str:
    return f"concat(char(37), '{mark}', char(37))"


SQL_PURCHASE = ("select purchase_id, version from asset_purchase "
                "where title like {like} order by purchase_id desc limit 1")
SQL_APPROVED_VERSION = ("select v.version_id from asset_purchase_version v "
                        "join asset_purchase p on p.purchase_id = v.purchase_id "
                        "where p.purchase_id = :PUR and v.version_no = p.approved_version limit 1")
SQL_PURCHASE_LINE = ("select l.line_id, l.item_name, l.spec_requirement, l.quantity, "
                     "cast(l.unit_price as char) as unit_price from asset_purchase_line l "
                     "join asset_purchase_version v on v.version_id = l.version_id "
                     "where v.purchase_id = :PUR and v.version_no = "
                     "(select approved_version from asset_purchase where purchase_id = :PUR) "
                     "order by l.line_no limit 1")
SQL_PROCUREMENT = ("select procurement_id, version from asset_procurement "
                   "where purchase_id = :PUR order by procurement_id desc limit 1")
SQL_CONTRACT = ("select contract_id, version from asset_contract "
                "where procurement_id = :PROC order by contract_id desc limit 1")
SQL_RECEIPT = ("select receipt_id from asset_receipt where procurement_id = :PROC "
               "order by receipt_id desc limit 1")
SQL_UNIT = ("select unit_id from asset_receipt_unit where receipt_id = :RECV "
            "order by seq_no limit 1")
SQL_ACCEPTANCE = ("select acceptance_id, version from asset_device_acceptance "
                  "where source_unit_id = :UNIT order by round_no desc limit 1")
SQL_CANDIDATE = ("select candidate_id from asset_registration_candidate "
                 "where unit_id = :UNIT and status = 'PENDING' order by candidate_id desc limit 1")
SQL_REGISTRATION = ("select registration_id, version from asset_registration "
                    "where candidate_id = :CAND order by registration_id desc limit 1")
SQL_DEVICE_OF_REG = "select device_id from asset_registration where registration_id = :REG"
SQL_CUSTODY = ("select change_id, version from asset_custody_change where device_id = :DEV "
               "order by change_id desc limit 1")
SQL_LOAN = ("select loan_id, version from asset_loan where device_id = :DEV "
            "and purpose like {like} order by loan_id desc limit 1")
SQL_MAINT = ("select order_id, version from asset_maintenance_order "
             "where fault_description like {like} order by order_id desc limit 1")
SQL_INV = ("select task_id from asset_inventory_task where task_name like {like} "
           "order by task_id desc limit 1")
SQL_DISPOSAL = ("select disposal_id, version from asset_disposal where device_id = :DEV "
                "and reason like {like} order by disposal_id desc limit 1")
SQL_CHECK = ("select check_id from asset_safety_check where device_id = :DEV "
             "and plan_note like {like} order by check_id desc limit 1")
SQL_ISSUE = ("select issue_id, version from asset_safety_issue where check_id = :CHK "
             "order by issue_id desc limit 1")
SQL_TASK_BY_NODE = ("select t.task_id, t.version from asset_approval_task t "
                    "join asset_approval_instance i on i.instance_id = t.instance_id "
                    "where i.business_id = :PUR and t.node_code = '{node}' "
                    "and t.status = 'PENDING' order by t.task_id limit 1")
SQL_USER_ID = "select user_id from sys_user where user_name = '{name}'"


# ---------------------------------------------------------------- 构建期环境解析
def resolve_env() -> dict:
    """解析实验室 / 使用部门 / 经费项目（只读主数据）。

    P12 的演示数据会换掉全部业务行，但 asset_lab / asset_college / sys_dept /
    asset_fund_project 是主数据：这里按「当前库里的真实值」取，绝不写死 lab=1 / project=1。
    经费项目取「可用额度 ≥ 12000.00」里最大的一个：演示数据里 project 1 可能已经
    背着 40 万量级承诺，写死第一个项目会在预占时撞额度。
    """
    conn = p8.sut_db()
    try:
        with conn.cursor() as cur:
            cur.execute("select l.lab_id, l.lab_name, l.college_id, c.dept_id as college_dept "
                        "from asset_lab l join sys_user u on u.user_id = l.manager_user_id "
                        "left join asset_college c on c.college_id = l.college_id "
                        "and c.del_flag = '0' "
                        "where u.user_name = %s and l.status = '0' and l.del_flag = '0' "
                        "order by l.lab_id limit 1",
                        (p8.runtime_users(["lab_manager01"])["lab_manager01"],))
            lab = cur.fetchone()
            if not lab or lab.get("college_dept") is None:
                raise SystemExit("lab_manager01 名下没有启用实验室（或学院没配 dept_id）")
            cur.execute("select project_id, cast(approved_amount - reserved_amount - committed_amount "
                        "as char) as available from asset_fund_project where status = 'ACTIVE' "
                        "order by (approved_amount - reserved_amount - committed_amount) desc, "
                        "project_id limit 1")
            fund = cur.fetchone()
            if not fund:
                raise SystemExit("asset_fund_project 没有 ACTIVE 项目：P12 主链无法预占经费")
            if Decimal(str(fund["available"])) < Decimal(PURCHASE_AMOUNT):
                raise SystemExit(
                    f"经费项目 {fund['project_id']} 可用额度 {fund['available']} < {PURCHASE_AMOUNT}："
                    "P12-01 的购置会 409（额度不足），请调大 approved_amount 或补一个经费项目")
            # 处置夹具必须放在**另一个实验室**：P12-02 的盘点任务会给 task 所属实验室的全部可盘点
            # 设备打 INVENTORY_FROZEN，`submit` 的 `assertPreconditions` 会以
            # 「设备处于盘点冻结」409（task 132 case 59 step 118 的实测）。同一位负责人名下
            # 的另一间实验室即可：appraise / confirm-exit 仍由 lab_manager01 本人执行（范围合法），
            # 学院审批链不变（同学院）。
            cur.execute("select l.lab_id, l.lab_name, c.dept_id as college_dept "
                        "from asset_lab l join sys_user u on u.user_id = l.manager_user_id "
                        "left join asset_college c on c.college_id = l.college_id "
                        "and c.del_flag = '0' "
                        "where u.user_name = %s and l.status = '0' and l.del_flag = '0' "
                        "and l.lab_id <> %s order by l.lab_id limit 1",
                        (p8.runtime_users(["lab_manager01"])["lab_manager01"],
                         int(lab["lab_id"])))
            other = cur.fetchone()
            if not other or other.get("college_dept") is None:
                raise SystemExit(
                    "lab_manager01 名下只有一间实验室（或该实验室没有学院 dept）："
                    "P12-02 的处置夹具无处安放（放同室会被盘点冻结挡住 submit）")
    finally:
        conn.close()
    return {"labId": int(lab["lab_id"]), "labName": str(lab["lab_name"]),
            "collegeId": int(lab["college_id"]), "deptId": int(lab["college_dept"]),
            "disposalLabId": int(other["lab_id"]), "disposalLabName": str(other["lab_name"]),
            "disposalDeptId": int(other["college_dept"]),
            "fundProjectId": int(fund["project_id"]), "fundAvailable": str(fund["available"])}


def mark_of_p12_task(task_id: int) -> str | None:
    conn = p8.platform_db()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT snapshot FROM task_case WHERE task_id=%s ORDER BY case_no", (task_id,))
            row = cur.fetchone()
    finally:
        conn.close()
    if not row:
        return None
    raw = row["snapshot"]
    text = raw if isinstance(raw, str) else json.dumps(raw, ensure_ascii=False)
    start = text.find(MARK_PREFIX)
    if start < 0:
        return None
    digits = ""
    for char in text[start + len(MARK_PREFIX):]:
        if char.isdigit():
            digits += char
        else:
            break
    return MARK_PREFIX + digits if digits else None


# ---------------------------------------------------------------- 用例 A：主链
def build_case_a(mark: str, elements: dict[str, int], env: dict) -> p8.Builder:
    """购置 → 采购 → 验收 → 建账 → 保管 → 领用 → 借还 → 归还（全部真实接口 + 终局 DB 断言）。"""
    b = p8.Builder(mark, elements, DB_SESSION)
    like = sql_like(mark)
    key = lambda name: f'{mark}-{name}-${{CASE_RUN_ID}}'  # noqa: E731 - 幂等键模板

    # ================================================================ 板块 0 基线
    sec = "P12-A00 基线（运行期取值）"
    b.login(sec, "clerk101")
    b.open(sec, "clerk101", "/asset/loan")          # DB 步骤的宿主会话必须先导航到站内
    b.wait(sec, "clerk101", "p12.loan.page", timeout=30000)
    b.pick(sec, "select count(*) as c from asset_device", ["DEV_BASE=c"], name="baseline_device")
    b.pick(sec, "select count(*) as c from asset_registration", ["REG_BASE=c"],
           name="baseline_registration")
    b.pick(sec, "select count(*) as c from asset_finance_record", ["FIN_BASE=c"],
           name="baseline_finance")
    b.pick(sec, "select count(*) as c from asset_custody_change", ["CHG_BASE=c"],
           name="baseline_custody")
    b.pick(sec, "select cast(reserved_amount as char) as r, cast(committed_amount as char) as m "
                "from asset_fund_project where project_id = " + str(env["fundProjectId"]),
           ["FUND_RES_BASE=r", "FUND_COM_BASE=m"], name="baseline_fund")
    b.db(sec, "select count(*) as c from asset_device where asset_code like " + like, ["c=0"],
         name="baseline_no_mark_device")
    for alias, var in (("lab_manager01", "LM_UID"), ("teacher01", "TEACH_UID"),
                       ("technician01", "TECH_UID"), ("technician02", "TECH2_UID"),
                       ("procure", "EXEC_UID"), ("schappr", "REV_UID"),
                       ("finance", "FIN_UID"), ("appr101", "APPR_UID"),
                       ("clerk101", "CLERK_UID"), ("student01", "SU_UID"),
                       ("schclerk", "SCHCLERK_UID")):
        b.pick(sec, SQL_USER_ID.format(name=p8.runtime_users([alias])[alias]), [f"{var}=user_id"],
               name=f"uid_{alias}")
    b.db(sec, "select case when manager_user_id = :LM and status = '0' then 1 else 0 end as c "
              "from asset_lab where lab_id = " + str(env["labId"]), ["c=1"], ["LM=LM_UID"],
         name="fixture_lab_manager")
    b.db(sec, "select case when count(*) = 1 then 1 else 0 end as c from sys_dept "
              "where dept_id = " + str(env["deptId"]) + " and status = '0' and del_flag = '0'",
         ["c=1"], name="fixture_dept_enabled")

    # ================================================================ 板块 1 购置
    sec = "P12-A01 购置申请与提交"
    b.login(sec, "teacher01")
    b.req("teacher01", sec, "POST", "/dev-api/asset/purchases",
          '{"title": "' + mark + ' P12 主链示波器",'
          ' "labId": ' + str(env["labId"]) + ','
          ' "purpose": "' + mark + ' P12 主链：购置→采购→验收→建账→保管→借还→归还",'
          ' "planDate": "2027-03-01",'
          ' "fundProjectId": ' + str(env["fundProjectId"]) + ','
          ' "version": 0,'
          ' "idempotencyKey": "' + key("purchase-create") + '",'
          ' "lines": [{"itemName": "' + mark + ' 数字示波器", "quantity": 1, "unitPrice": '
          + PURCHASE_AMOUNT + ','
          ' "imported": false, "controlled": false, "largeEquipment": false,'
          ' "hasAlternative": false, "specRequirement": "' + mark + ' 带宽 200MHz 双通道"}]}',
          "PUR_CREATE")
    b.ok("teacher01", sec, "/asset/purchases", "POST")
    b.pick(sec, SQL_PURCHASE.format(like=like), ["PUR_ID=purchase_id", "PUR_VER=version"],
           name="pick_purchase")
    b.req("teacher01", sec, "POST", "/dev-api/asset/purchases/${PUR_ID}/submit",
          '{"version": ${PUR_VER}, "idempotencyKey": "' + key("purchase-submit") + '"}',
          "PUR_SUBMIT")
    b.ok("teacher01", sec, "/submit", "POST")

    # ================================================================ 板块 2 四节点批准
    sec = "P12-A02 四节点批准"
    for node, actor, suffix in (("NECESSITY", "lab_manager01", "necessity"),
                                ("FUND_OWNER", "teacher01", "fund-owner"),
                                ("FINANCE", "finance", "finance"),
                                ("COLLEGE", "appr101", "college")):
        b.login(sec, actor)
        b.pick(sec, SQL_TASK_BY_NODE.format(node=node), ["APR_TASK=task_id", "APR_VER=version"],
               ["PUR=PUR_ID"], name=f"pick_task_{suffix}")
        b.req(actor, sec, "POST", "/dev-api/asset/approval/tasks/${APR_TASK}/decision",
              '{"decision": "APPROVE", "comment": "' + mark + f' {node} 节点通过",'
              ' "version": ${APR_VER}, "idempotencyKey": "' + key("appr-" + suffix) + '"}',
              f"DEC_{node}")
        b.ok(actor, sec, "/decision", "POST")
    b.db(sec, "select status from asset_purchase where purchase_id = :PUR", ["status=APPROVED"],
         ["PUR=PUR_ID"], name="purchase_approved")
    b.db(sec, "select count(distinct decided_by) as c from asset_approval_task t "
              "join asset_approval_instance i on i.instance_id = t.instance_id "
              "where i.business_type = 'PURCHASE' and i.business_id = :PUR "
              "and t.status = 'APPROVED'", ["c=4"], ["PUR=PUR_ID"],
         name="four_distinct_deciders")
    b.pick(sec, SQL_APPROVED_VERSION, ["PUR_VID=version_id"], ["PUR=PUR_ID"])
    b.pick(sec, SQL_PURCHASE_LINE, ["LINE_ID=line_id", "ITEM=item_name", "SPEC=spec_requirement",
                                    "QTY=quantity", "PRICE=unit_price"], ["PUR=PUR_ID"])

    # ================================================================ 板块 3 采购与合同
    sec = "P12-A03 采购建单与经办指派"
    b.login(sec, "schclerk")
    b.req("schclerk", sec, "POST", "/dev-api/asset/procurements",
          '{"purchaseId": ${PUR_ID}, "purchaseVersionId": ${PUR_VID},'
          ' "idempotencyKey": "' + key("proc-create") + '"}', "PROC_CREATE")
    b.ok("schclerk", sec, "/asset/procurements", "POST")
    b.pick(sec, SQL_PROCUREMENT, ["PROC_ID=procurement_id", "PROC_VER=version"], ["PUR=PUR_ID"])
    b.req("schclerk", sec, "POST", "/dev-api/asset/procurements/${PROC_ID}/assign",
          '{"executorUserId": ${EXEC_UID}, "reason": "' + mark + ' 指派采购经办",'
          ' "version": ${PROC_VER}, "idempotencyKey": "' + key("proc-assign") + '"}',
          "PROC_ASSIGN")
    b.ok("schclerk", sec, "/assign", "POST")

    sec = "P12-A04 合同草稿与送审"
    b.login(sec, "procure")
    b.pick(sec, "select version from asset_procurement where procurement_id = :PROC",
           ["PROC_VER=version"], ["PROC=PROC_ID"])
    b.pick(sec, "select supplier_id from asset_supplier where status = 'ACTIVE' "
                "order by supplier_id limit 1", ["SUP_ID=supplier_id"])
    b.req("procure", sec, "PUT", "/dev-api/asset/procurements/${PROC_ID}/contract",
          '{"supplierId": ${SUP_ID}, "contractNo": "' + mark + '-C",'
          ' "signDate": "2026-12-08", "startDate": "2026-12-08", "endDate": "2027-06-30",'
          ' "terms": "' + mark + ' P12 主链合同：一台设备一次到货",'
          ' "lines": [{"purchaseLineId": ${LINE_ID}, "itemName": "${ITEM}",'
          ' "specRequirement": "${SPEC}", "model": "AI-P12-MODEL", "unit": "台",'
          ' "quantity": ${QTY}, "unitPrice": ${PRICE}, "note": "' + mark + ' 合同明细"}],'
          ' "version": ${PROC_VER}, "idempotencyKey": "' + key("contract-save") + '"}',
          "CONTRACT_SAVE")
    b.ok("procure", sec, "/contract", "PUT")
    b.pick(sec, SQL_CONTRACT, ["CONTRACT_ID=contract_id", "CONTRACT_VER=version"],
           ["PROC=PROC_ID"])
    b.pick(sec, "select version from asset_procurement where procurement_id = :PROC",
           ["PROC_VER=version"], ["PROC=PROC_ID"])
    b.req("procure", sec, "POST", "/dev-api/asset/procurements/${PROC_ID}/submit-contract",
          '{"reviewerUserId": ${REV_UID}, "version": ${PROC_VER},'
          ' "idempotencyKey": "' + key("contract-submit") + '"}', "CONTRACT_SUBMIT")
    b.ok("procure", sec, "/submit-contract", "POST")
    b.pick(sec, SQL_CONTRACT, ["CONTRACT_VER=version"], ["PROC=PROC_ID"])

    sec = "P12-A05 校级独立复核与经费承诺"
    b.login(sec, "schappr")
    b.req("schappr", sec, "POST", "/dev-api/asset/contracts/${CONTRACT_ID}/review",
          '{"decision": "APPROVE", "comment": "' + mark + ' 校级独立复核通过",'
          ' "version": ${CONTRACT_VER}, "idempotencyKey": "' + key("contract-review") + '"}',
          "CONTRACT_REVIEW")
    b.ok("schappr", sec, "/review", "POST")
    b.db(sec, "select status from asset_procurement where procurement_id = :PROC",
         ["status=ACTIVE"], ["PROC=PROC_ID"], name="procurement_active")
    b.db(sec, "select status from asset_contract where contract_id = :CONTRACT",
         ["status=ACTIVE"], ["CONTRACT=CONTRACT_ID"], name="contract_active")
    b.db(sec, "select count(*) as c from asset_fund_project p "
              "join asset_contract c2 on c2.contract_id = :CONTRACT "
              "where p.project_id = " + str(env["fundProjectId"]) + " "
              "and cast(p.committed_amount - c2.amount_total as char) = :COM_BASE "
              "and cast(p.reserved_amount as char) = :RES_BASE",
         ["c=1"], ["CONTRACT=CONTRACT_ID",
                   "COM_BASE=FUND_COM_BASE", "RES_BASE=FUND_RES_BASE"], name="fund_delta_only")

    # ================================================================ 板块 4 到货
    sec = "P12-A06 登记到货与单元推进"
    b.login(sec, "procure")
    b.pick(sec, "select line_id from asset_contract_line where contract_id = :CONTRACT "
                "order by line_no limit 1", ["CLINE=line_id"], ["CONTRACT=CONTRACT_ID"])
    b.req("procure", sec, "POST", "/dev-api/asset/receipts",
          '{"procurementId": ${PROC_ID}, "contractId": ${CONTRACT_ID},'
          ' "contractLineId": ${CLINE}, "receivedAt": "2026-12-08",'
          ' "deliveryNo": "' + mark + '-DN", "remark": "' + mark + ' 一台到货",'
          ' "units": [{"serialNo": "' + mark + '-U1", "model": "AI-P12-MODEL",'
          ' "remark": "' + mark + ' 第 1 台"}],'
          ' "idempotencyKey": "' + key("receipt-register") + '"}', "RECEIPT_CREATE")
    b.ok("procure", sec, "/asset/receipts", "POST")
    b.pick(sec, SQL_RECEIPT, ["RECEIPT_ID=receipt_id"], ["PROC=PROC_ID"])
    b.pick(sec, SQL_UNIT, ["UNIT_ID=unit_id"], ["RECV=RECEIPT_ID"])
    for status, suffix in (("INSTALLING", "installing"), ("READY_FOR_ACCEPTANCE", "ready")):
        b.req("procure", sec, "POST", "/dev-api/asset/receipts/${RECEIPT_ID}/unit-status",
              '{"unitId": ${UNIT_ID}, "status": "' + status + '",'
              ' "remark": "' + mark + ' 单元推进 ' + status + '",'
              ' "idempotencyKey": "' + key("unit-" + suffix) + '"}', f"UNIT_{status}")
        b.ok("procure", sec, "/unit-status", "POST")
    b.db(sec, "select status from asset_receipt_unit where unit_id = :UNIT",
         ["status=READY_FOR_ACCEPTANCE"], ["UNIT=UNIT_ID"], name="unit_ready")

    # ================================================================ 板块 5 独立验收
    sec = "P12-A07 独立验收（负责人 + 成员分工）"
    b.login(sec, "schclerk")
    b.req("schclerk", sec, "POST", "/dev-api/asset/device-acceptances/from-units",
          '{"unitIds": [${UNIT_ID}], "reviewerUserId": ${LM_UID},'
          ' "memberUserIds": [${TECH2_UID}],'
          ' "idempotencyKey": "' + key("from-units") + '"}', "FROM_UNITS")
    b.ok("schclerk", sec, "/from-units", "POST")
    b.pick(sec, SQL_ACCEPTANCE, ["ACC_ID=acceptance_id", "ACC_VER=version"],
           ["UNIT=UNIT_ID"])
    b.db(sec, "select acceptance_status from asset_device_acceptance where acceptance_id = :ACC",
         ["acceptance_status=PENDING"], ["ACC=ACC_ID"], name="acceptance_pending")

    b.login(sec, "technician02")
    for item in ("INSTALLATION", "TECH_DOC"):
        b.req("technician02", sec, "POST", "/dev-api/asset/device-acceptances/${ACC_ID}/check",
              '{"itemCode": "' + item + '", "result": "PASS",'
              ' "remark": "' + mark + ' 成员检查 ' + item + '",'
              ' "idempotencyKey": "' + key("check-tech-" + item) + '"}', "CHK_TECH_" + item)
        b.ok("technician02", sec, "/check", "POST")

    b.login(sec, "lab_manager01")
    for item in ("ACCESSORY", "FUNCTION", "SAFETY"):
        b.req("lab_manager01", sec, "POST", "/dev-api/asset/device-acceptances/${ACC_ID}/check",
              '{"itemCode": "' + item + '", "result": "PASS",'
              ' "remark": "' + mark + ' 负责人检查 ' + item + '",'
              ' "idempotencyKey": "' + key("check-lm-" + item) + '"}', "CHK_LM_" + item)
        b.ok("lab_manager01", sec, "/check", "POST")
    b.db(sec, "select count(distinct item_code) as c from asset_acceptance_opinion "
              "where acceptance_id = :ACC", ["c=5"], ["ACC=ACC_ID"], name="five_checks")
    b.pick(sec, "select version from asset_device_acceptance where acceptance_id = :ACC",
           ["ACC_VER=version"], ["ACC=ACC_ID"])
    b.req("lab_manager01", sec, "POST", "/dev-api/asset/device-acceptances/${ACC_ID}/conclude",
          '{"conclusion": "PASS", "remark": "' + mark + ' 本轮验收合格",'
          ' "version": ${ACC_VER}, "idempotencyKey": "' + key("conclude-pass") + '"}',
          "CONCLUDE")
    b.ok("lab_manager01", sec, "/conclude", "POST")
    b.db(sec, "select acceptance_status from asset_device_acceptance where acceptance_id = :ACC",
         ["acceptance_status=PASSED"], ["ACC=ACC_ID"], name="acceptance_passed")
    b.db(sec, "select case when count(*) = :BASE then 1 else 0 end as c from asset_device",
         ["c=1"], ["BASE=DEV_BASE"], name="acceptance_creates_no_device")

    # ================================================================ 板块 6 建账
    sec = "P12-A08 建账（学院草拟 → 校级确认）"
    b.pick(sec, SQL_CANDIDATE, ["CAND_ID=candidate_id"], ["UNIT=UNIT_ID"])
    b.login(sec, "clerk101")
    b.req("clerk101", sec, "POST", "/dev-api/asset/registrations",
          '{"candidateId": ${CAND_ID}, "deviceName": "' + mark + ' 数字示波器（建账）",'
          ' "categoryId": 1, "model": "AI-P12-MODEL", "serialNo": "' + mark + '-SN1",'
          ' "departmentId": ' + str(env["deptId"]) + ', "labId": ' + str(env["labId"]) + ','
          ' "location": "AI-P12-LAB-' + str(env["labId"]) + '",'
          ' "keeperUserId": ${TEACH_UID},'
          ' "accessoryNote": "' + mark + ' 配件：电源线 2 根、探头 2 支、说明书 1 份",'
          ' "purchaseDate": "2026-12-08", "warrantyUntil": "2028-12-08",'
          ' "idempotencyKey": "' + key("reg-draft") + '"}', "REG_CREATE")
    b.ok("clerk101", sec, "/asset/registrations", "POST")
    b.pick(sec, SQL_REGISTRATION, ["REG_ID=registration_id", "REG_VER=version"],
           ["CAND=CAND_ID"])
    b.db(sec, "select case when status = 'DRAFT' and cast(amount as char) = '"
              + PURCHASE_AMOUNT + "' then 1 else 0 end as c from asset_registration "
              "where registration_id = :REG", ["c=1"], ["REG=REG_ID"],
         name="registration_draft_amount")
    b.req("clerk101", sec, "POST", "/dev-api/asset/registrations/${REG_ID}/submit",
          '{"version": ${REG_VER}, "idempotencyKey": "' + key("reg-submit") + '"}',
          "REG_SUBMIT")
    b.ok("clerk101", sec, "/submit", "POST")
    b.login(sec, "schclerk")
    b.req("schclerk", sec, "POST", "/dev-api/asset/registrations/${REG_ID}/confirm",
          '{"decision": "CONFIRM", "comment": "' + mark + ' 资料齐全，同意建账",'
          ' "version": 1, "idempotencyKey": "' + key("reg-confirm") + '"}', "REG_CONFIRM")
    b.ok("schclerk", sec, "/confirm", "POST")
    b.pick(sec, SQL_DEVICE_OF_REG, ["DEVICE_ID=device_id"], ["REG=REG_ID"])
    b.db(sec, "select case when count(*) = :BASE + 1 then 1 else 0 end as c from asset_device",
         ["c=1"], ["BASE=DEV_BASE"], name="device_total_plus1")
    b.db(sec, "select case when source_type = 'PURCHASE' and source_unit_id = :UNIT "
              "and lifecycle_status = 'REGISTERED' and custody_status = 'PENDING' "
              "and device_status = 'IN_STOCK' then 1 else 0 end as c from asset_device "
              "where device_id = :DEV", ["c=1"], ["DEV=DEVICE_ID", "UNIT=UNIT_ID"],
         name="device_source_and_state")
    b.db(sec, "select cast(purchase_price as char) as price from asset_device "
              "where device_id = :DEV", ["price=" + PURCHASE_AMOUNT], ["DEV=DEVICE_ID"],
         name="device_price")
    b.db(sec, "select case when count(*) = :BASE + 1 then 1 else 0 end as c "
              "from asset_registration", ["c=1"], ["BASE=REG_BASE"], name="registration_plus1")

    # ================================================================ 板块 7 财务
    sec = "P12-A09 财务入账"
    b.login(sec, "finance")
    b.req("finance", sec, "POST", "/dev-api/asset/finance-records",
          '{"recordKind": "ASSET_POSTING", "registrationId": ${REG_ID},'
          ' "amount": ' + PURCHASE_AMOUNT + ', "occurredAt": "2026-12-08",'
          ' "externalRef": "' + mark + '-POSTING",'
          ' "evidenceNote": "' + mark + ' 财务入账凭证：发票与建账单一致",'
          ' "idempotencyKey": "' + key("finance-create") + '"}', "FIN_CREATE")
    b.ok("finance", sec, "/asset/finance-records", "POST")
    b.pick(sec, "select record_id, version from asset_finance_record "
                "where registration_id = :REG and record_kind = 'ASSET_POSTING' "
                "order by record_id desc limit 1", ["REC_ID=record_id", "REC_VER=version"],
           ["REG=REG_ID"])
    b.req("finance", sec, "POST", "/dev-api/asset/finance-records/${REC_ID}/confirm",
          '{"decision": "CONFIRM", "comment": "' + mark + ' 凭证与金额核对一致",'
          ' "version": ${REC_VER}, "idempotencyKey": "' + key("finance-confirm") + '"}', "FIN_CONFIRM")
    b.ok("finance", sec, "/confirm", "POST")
    b.db(sec, "select case when status = 'CONFIRMED' and confirmed_by = :FIN "
              "and cast(amount as char) = '" + PURCHASE_AMOUNT + "' then 1 else 0 end as c "
              "from asset_finance_record where record_id = :REC", ["c=1"],
         ["REC=REC_ID", "FIN=FIN_UID"], name="finance_confirmed_amount")
    b.db(sec, "select case when count(*) = :BASE + 1 then 1 else 0 end as c "
              "from asset_finance_record", ["c=1"], ["BASE=FIN_BASE"], name="finance_plus1")

    # ================================================================ 板块 8 初始保管
    sec = "P12-A10 初始保管交接"
    b.login(sec, "clerk101")
    b.req("clerk101", sec, "POST", "/dev-api/asset/custody-changes",
          '{"deviceId": ${DEVICE_ID}, "registrationId": ${REG_ID},'
          ' "toKeeperUserId": ${TEACH_UID}, "toLocation": "AI-P12-SHELF-1",'
          ' "reason": "' + mark + ' 初始保管交接",'
          ' "idempotencyKey": "' + key("custody-create") + '"}', "CUSTODY_CREATE")
    b.ok("clerk101", sec, "/asset/custody-changes", "POST")
    b.pick(sec, SQL_CUSTODY, ["CHG_ID=change_id", "CHG_VER=version"], ["DEV=DEVICE_ID"])
    b.req("clerk101", sec, "POST", "/dev-api/asset/custody-changes/${CHG_ID}/submit",
          '{"version": 0, "idempotencyKey": "' + key("custody-submit") + '"}', "CUSTODY_SUBMIT")
    b.ok("clerk101", sec, "/submit", "POST")
    b.pick(sec, "select version from asset_custody_change where change_id = :CHG",
           ["CHG_VER=version"], ["CHG=CHG_ID"])
    b.login(sec, "lab_manager01")
    b.req("lab_manager01", sec, "POST", "/dev-api/asset/custody-changes/${CHG_ID}/handover",
          '{"version": 1, "handoverNote": "' + mark + ' 实物已点交",'
          ' "idempotencyKey": "' + key("custody-handover") + '"}', "CUSTODY_HANDOVER")
    b.ok("lab_manager01", sec, "/handover", "POST")
    b.pick(sec, "select version from asset_custody_change where change_id = :CHG",
           ["CHG_VER=version"], ["CHG=CHG_ID"])
    b.login(sec, "teacher01")
    b.req("teacher01", sec, "POST", "/dev-api/asset/custody-changes/${CHG_ID}/receive",
          '{"decision": "RECEIVE", "comment": "' + mark + ' 实物与配件核对无误",'
          ' "version": 2, "idempotencyKey": "' + key("custody-receive") + '"}',
          "CUSTODY_RECEIVE")
    b.ok("teacher01", sec, "/receive", "POST")
    b.db(sec, "select status from asset_custody_change where change_id = :CHG",
         ["status=COMPLETED"], ["CHG=CHG_ID"], name="custody_completed")
    b.db(sec, "select case when custody_status = 'RECEIVED' and device_status = 'IN_USE' "
              "and keeper_user_id = :TEACH then 1 else 0 end as c from asset_device "
              "where device_id = :DEV", ["c=1"], ["DEV=DEVICE_ID", "TEACH=TEACH_UID"],
         name="device_ready_for_use")
    b.db(sec, "select count(*) as c from asset_device_custody where device_id = :DEV",
         ["c=1"], ["DEV=DEVICE_ID"], name="custody_history_one")
    b.db(sec, "select case when count(*) = :BASE + 1 then 1 else 0 end as c "
              "from asset_custody_change", ["c=1"], ["BASE=CHG_BASE"], name="custody_plus1")

    # ================================================================ 板块 9 开放范围 + 借出
    sec = "P12-A11 开放范围与借出申请"
    b.login(sec, "lab_manager01")
    b.req("lab_manager01", sec, "POST", "/dev-api/asset/availability/${DEVICE_ID}/open-scope",
          '{"openScope": "UNIVERSITY", "note": "' + mark + ' P12 主链：全校可申请",'
          ' "idempotencyKey": "' + key("open-scope") + '"}', "OPEN_SCOPE")
    b.ok("lab_manager01", sec, "/open-scope", "POST")
    base = datetime.now().replace(microsecond=0)
    borrow_at = (base + timedelta(days=1)).replace(hour=9, minute=0, second=0)
    due_at = (base + timedelta(days=3)).replace(hour=18, minute=0, second=0)
    ts = lambda value: value.strftime("%Y-%m-%d %H:%M:%S")  # noqa: E731
    b.login(sec, "student01")
    # 借用人入口页先渲染一次（真实角色 + 真实页面），再看它能不能申请到设备
    b.open(sec, "student01", "/asset/loan")
    b.wait(sec, "student01", "p12.loan.page", timeout=30000)
    b.wait(sec, "student01", "p12.loan.table", timeout=25000)
    b.req("student01", sec, "POST", "/dev-api/asset/loans",
          '{"deviceId": ${DEVICE_ID}, "purpose": "' + mark + ' P12 主链借用：课程实验",'
          ' "borrowTime": "' + ts(borrow_at) + '", "expectedReturnTime": "' + ts(due_at) + '",'
          ' "remark": "' + mark + ' 借出后归还全链",'
          ' "idempotencyKey": "' + key("loan-create") + '"}', "LOAN_CREATE")
    b.ok("student01", sec, "/asset/loans", "POST")
    b.pick(sec, SQL_LOAN.format(like=like), ["LOAN_ID=loan_id", "LOAN_VER=version"],
           ["DEV=DEVICE_ID"], name="pick_loan")
    b.db(sec, "select case when loan_status = 'SUBMITTED' and borrower_user_id = :SU then 1 "
              "else 0 end as c from asset_loan where loan_id = :LOAN", ["c=1"],
         ["LOAN=LOAN_ID", "SU=SU_UID"], name="loan_submitted")

    sec = "P12-A12 负责人审批与经办交出"
    b.login(sec, "lab_manager01")
    b.req("lab_manager01", sec, "POST", "/dev-api/asset/loans/${LOAN_ID}/approve",
          '{"decision": "APPROVE", "comment": "' + mark + ' 负责人批准：时段无冲突",'
          ' "version": ${LOAN_VER}, "idempotencyKey": "' + key("loan-approve") + '"}',
          "LOAN_APPROVE")
    b.ok("lab_manager01", sec, "/approve", "POST")
    b.pick(sec, "select version from asset_loan where loan_id = :LOAN", ["LOAN_VER=version"],
           ["LOAN=LOAN_ID"])
    b.db(sec, "select case when count(*) = 1 then 1 else 0 end as c from asset_device_occupancy "
              "where device_id = :DEV and source_type = 'LOAN' and source_id = :LOAN "
              "and occupancy_status = 'ACTIVE' and release_seq = 0 and physical = 1",
         ["c=1"], ["DEV=DEVICE_ID", "LOAN=LOAN_ID"], name="loan_occupancy_active")
    b.login(sec, "clerk101")
    b.req("clerk101", sec, "POST", "/dev-api/asset/loans/${LOAN_ID}/handover",
          '{"recipientUserId": ${SU_UID},'
          ' "accessoryCheck": "' + mark + ' 配件齐全：电源线 2 根、探头 2 支",'
          ' "conditionNote": "' + mark + ' 外观完好",'
          ' "version": ${LOAN_VER}, "idempotencyKey": "' + key("loan-handover") + '"}',
          "LOAN_HANDOVER")
    b.ok("clerk101", sec, "/handover", "POST")
    b.db(sec, "select case when loan_status = 'HANDOVER_PENDING' and handover_by_user_id = :CLERK "
              "and recipient_user_id = :SU then 1 else 0 end as c from asset_loan "
              "where loan_id = :LOAN", ["c=1"],
         ["LOAN=LOAN_ID", "CLERK=CLERK_UID", "SU=SU_UID"], name="loan_handover_pending")

    sec = "P12-A13 借用人确认收到（领用完成）"
    b.login(sec, "student01")
    b.pick(sec, "select version from asset_loan where loan_id = :LOAN", ["LOAN_VER=version"],
           ["LOAN=LOAN_ID"])
    b.req("student01", sec, "POST", "/dev-api/asset/loans/${LOAN_ID}/receive",
          '{"decision": "RECEIVE", "comment": "' + mark + ' 本人已收到实物",'
          ' "version": ${LOAN_VER}, "idempotencyKey": "' + key("loan-receive") + '"}',
          "LOAN_RECEIVE")
    b.ok("student01", sec, "/receive", "POST")
    b.db(sec, "select case when loan_status = 'BORROWED' and receive_time is not null "
              "then 1 else 0 end as c from asset_loan where loan_id = :LOAN", ["c=1"],
         ["LOAN=LOAN_ID"], name="loan_borrowed")
    b.db(sec, "select device_status from asset_device where device_id = :DEV",
         ["device_status=ON_LOAN"], ["DEV=DEVICE_ID"], name="device_on_loan")

    # ================================================================ 板块 10 归还
    sec = "P12-A14 申请归还与负责人核验"
    b.pick(sec, "select version from asset_loan where loan_id = :LOAN", ["LOAN_VER=version"],
           ["LOAN=LOAN_ID"])
    b.req("student01", sec, "POST", "/dev-api/asset/loans/${LOAN_ID}/return-request",
          '{"returnNote": "' + mark + ' 设备用完，配件齐全，申请归还",'
          ' "receiverUserId": ${LM_UID},'
          ' "version": ${LOAN_VER}, "idempotencyKey": "' + key("loan-return-request") + '"}',
          "LOAN_RETURN_REQ")
    b.ok("student01", sec, "/return-request", "POST")
    b.db(sec, "select case when loan_status = 'RETURN_PENDING' and actual_return_time is null "
              "then 1 else 0 end as c from asset_loan where loan_id = :LOAN", ["c=1"],
         ["LOAN=LOAN_ID"], name="loan_return_pending")
    b.pick(sec, "select version from asset_loan where loan_id = :LOAN", ["LOAN_VER=version"],
           ["LOAN=LOAN_ID"])
    b.login(sec, "lab_manager01")
    b.req("lab_manager01", sec, "POST", "/dev-api/asset/loans/${LOAN_ID}/return-receive",
          '{"decision": "PASS", "physicalReceived": true,'
          ' "accessoryStatus": "' + mark + ' 配件齐全",'
          ' "conditionNote": "' + mark + ' 外观无损伤，功能正常",'
          ' "version": ${LOAN_VER}, "idempotencyKey": "' + key("loan-return-receive") + '"}',
          "LOAN_RETURN_RECV")
    b.ok("lab_manager01", sec, "/return-receive", "POST")

    # ================================================================ 板块 11 终局
    sec = "P12-A15 终局断言"
    b.login(sec, "lab_manager01")
    b.scope_main(sec, "lab_manager01")
    b.open(sec, "lab_manager01", "/workbench")
    b.wait(sec, "lab_manager01", "p12.wb.page", timeout=30000)
    b.assert_text(sec, "lab_manager01", "p12.wb.role", "实验室负责人")
    b.db(sec, "select case when loan_status = 'RETURNED' and actual_return_time is not null "
              "and return_received_at is not null and return_receiver_user_id = :LM "
              "and handover_by_user_id = :CLERK and recipient_user_id = :SU then 1 else 0 end as c "
              "from asset_loan where loan_id = :LOAN", ["c=1"],
         ["LOAN=LOAN_ID", "LM=LM_UID", "CLERK=CLERK_UID", "SU=SU_UID"], name="loan_returned")
    b.db(sec, "select case when count(*) = 1 then 1 else 0 end as c from asset_device_occupancy "
              "where device_id = :DEV and source_type = 'LOAN' and source_id = :LOAN "
              "and occupancy_status = 'RELEASED' and release_seq > 0",
         ["c=1"], ["DEV=DEVICE_ID", "LOAN=LOAN_ID"], name="loan_occupancy_released")
    b.db(sec, "select case when service_status = 'READY' and device_status = 'IN_USE' "
              "then 1 else 0 end as c from asset_device where device_id = :DEV", ["c=1"],
         ["DEV=DEVICE_ID"], name="device_ready_after_return")
    # 同院借用也走审批实例：节点事件是 `APPROVE_FROM_LAB`（A19 之后的统一口径），
    # 不是旧的 `APPROVE`。`left(action, 7)` 避开 ASSERT_DB 里裸 `%` 的绑定陷阱。
    b.db(sec, "select count(distinct action) as c from asset_use_event where biz_type = 'LOAN' "
              "and biz_id = :LOAN and (left(action, 7) = 'APPROVE' or action in "
              "('CREATE','HANDOVER','RECEIVE','RETURN_REQUEST','RETURN_RECEIVED'))",
         ["c=6"], ["LOAN=LOAN_ID"], name="loan_events_six")
    b.db(sec, "select case when count(*) = 1 then 1 else 0 end as c from asset_registration_candidate "
              "where candidate_id = :CAND and status = 'REGISTERED' and device_id = :DEV",
         ["c=1"], ["CAND=CAND_ID", "DEV=DEVICE_ID"], name="candidate_registered")
    b.db(sec, "select case when count(*) = 1 then 1 else 0 end as c from asset_device "
              "where source_unit_id = :UNIT and source_type = 'PURCHASE'", ["c=1"],
         ["UNIT=UNIT_ID"], name="device_of_source_unit_one")
    b.db(sec, "select case when count(*) = :BASE + 1 then 1 else 0 end as c from asset_device",
         ["c=1"], ["BASE=DEV_BASE"], name="final_device_plus1")
    return b


# ---------------------------------------------------------------- 用例 B：维修返工 + 盘点差异 + 处置核销
def build_case_b(mark: str, elements: dict[str, int], env: dict) -> p8.Builder:
    b = p8.Builder(mark, elements, DB_SESSION)
    like = sql_like(mark)
    key = lambda name: f'{mark}-{name}-${{CASE_RUN_ID}}'  # noqa: E731
    dev_code = f"{mark}-B"
    fix_code = f"{mark}-B2"

    # ================================================================ 板块 0 基线 + 夹具设备
    sec = "P12-B00 基线（运行期取值）"
    b.login(sec, "clerk101")
    b.open(sec, "clerk101", "/asset/loan")
    b.wait(sec, "clerk101", "p12.loan.page", timeout=30000)
    b.pick(sec, "select count(*) as c from asset_device", ["DEV_BASE=c"], name="baseline_device")
    b.pick(sec, "select count(*) as c from asset_maintenance_order", ["MNT_BASE=c"],
           name="baseline_maintenance")
    b.pick(sec, "select count(*) as c from asset_disposal", ["DSP_BASE=c"], name="baseline_disposal")
    b.pick(sec, "select count(*) as c from asset_finance_record", ["FIN_BASE=c"],
           name="baseline_finance")
    for alias, var in (("lab_manager01", "LM_UID"), ("student01", "SU_UID"),
                       ("technician02", "TECH_UID"), ("appr101", "APPR_UID"),
                       ("schappr", "SCHAPPR_UID"), ("schclerk", "SCHCLERK_UID"),
                       ("finance", "FIN_UID"), ("clerk101", "CLERK_UID"),
                       ("asset_mgr", "MGR_UID")):
        b.pick(sec, SQL_USER_ID.format(name=p8.runtime_users([alias])[alias]), [f"{var}=user_id"],
               name=f"uid_{alias}")
    b.db(sec, "select count(*) as c from asset_device where asset_code like " + like, ["c=0"],
         name="baseline_no_mark_device")

    sec = "P12-B01 夹具设备（历史补录：盘点用一台 + 处置用一台）"
    b.login(sec, "schclerk")
    # 两台设备分属两个实验室：盘点用设备进 task 所在实验室（会被 INVENTORY_FROZEN 冻结），
    # 处置用设备放同一位负责人名下的**另一间**实验室（不会被本任务的冻结挡住 submit）。
    for index, (code, name, price, lab_id, dept_id) in enumerate((
            (dev_code, mark + " P12 维修盘点夹具", "3000.00",
             env["labId"], env["deptId"]),
            (fix_code, mark + " P12 处置夹具", "2000.00",
             env["disposalLabId"], env["disposalDeptId"])), start=1):
        b.req("schclerk", sec, "POST", "/dev-api/asset/device/legacy-intake",
              '{"assetCode": "' + code + '", "deviceName": "' + name + '",'
              ' "categoryId": 1, "labId": ' + str(lab_id) + ','
              ' "departmentId": ' + str(dept_id) + ','
              ' "location": "AI-P12-B-SHELF", "purchasePrice": ' + price + ','
              ' "statusReason": "IN_STOCK", "sourceNote": "' + code + ' 历史补录依据",'
              ' "remark": "' + code + ' P12 夹具，可整批清理"}', f"INTAKE{index}")
        b.ok("schclerk", sec, "/asset/device/legacy-intake", "POST")
    b.pick(sec, "select device_id from asset_device where asset_code = '" + dev_code + "'",
           ["DEV=device_id"], name="pick_dev")
    b.pick(sec, "select device_id from asset_device where asset_code = '" + fix_code + "'",
           ["FIX_DEV=device_id"], name="pick_fix_dev")
    b.db(sec, "select count(*) as c from asset_device where asset_code like " + like, ["c=2"],
         name="two_fixture_devices")
    b.db(sec, "select case when count(*) = :BASE + 2 then 1 else 0 end as c from asset_device",
         ["c=1"], ["BASE=DEV_BASE"], name="device_total_plus2")
    # 处置夹具必须落在**盘点任务之外**的实验室，否则 submit 会被 INVENTORY_FROZEN 挡住（409）
    b.db(sec, "select case when lab_id = " + str(env["disposalLabId"])
              + " and department_id = " + str(env["disposalDeptId"]) + " then 1 else 0 end as c "
              "from asset_device where device_id = :DEV", ["c=1"], ["DEV=FIX_DEV"],
         name="disposal_fixture_lab")
    # 开放范围拉到全校：借用人要能报修/盘点都看得见这台设备
    b.login(sec, "lab_manager01")
    b.req("lab_manager01", sec, "POST", "/dev-api/asset/availability/${DEV}/open-scope",
          '{"openScope": "UNIVERSITY", "note": "' + mark + ' P12 维修夹具开放",'
          ' "idempotencyKey": "' + key("open-scope-b") + '"}', "OPEN_SCOPE_B")
    b.ok("lab_manager01", sec, "/open-scope", "POST")

    # ================================================================ 板块 1 维修（含返工）
    sec = "P12-B02 报修与初诊"
    b.login(sec, "student01")
    b.req("student01", sec, "POST", "/dev-api/asset/maintenance/orders",
          '{"deviceId": ${DEV}, "faultLevel": "MEDIUM",'
          ' "faultDescription": "' + mark + ' P12 维修返工：开机无显示",'
          ' "contactNote": "' + mark + ' 实验室 A301 现场",'
          ' "idempotencyKey": "' + key("mnt-report") + '"}', "MNT_REPORT")
    b.ok("student01", sec, "/asset/maintenance/orders", "POST")
    b.pick(sec, SQL_MAINT.format(like=like), ["ORD=order_id", "ORD_VER=version"],
           name="pick_order")
    b.db(sec, "select case when maintenance_status = 'PENDING' and reporter_user_id = :SU "
              "then 1 else 0 end as c from asset_maintenance_order where order_id = :O",
         ["c=1"], ["O=ORD", "SU=SU_UID"], name="order_pending")
    b.pick(sec, "select version from asset_maintenance_order where order_id = :O",
           ["ORD_VER=version"], ["O=ORD"])
    b.login(sec, "lab_manager01")
    b.req("lab_manager01", sec, "POST", "/dev-api/asset/maintenance/orders/${ORD}/triage",
          '{"repairMode": "INTERNAL", "diagnosis": "' + mark + ' 初诊：电源模块击穿",'
          ' "estimatedCost": ' + MAINTENANCE_BUDGET + ', "physicalHandover": true,'
          ' "planNote": "' + mark + ' 计划更换模块并复测",'
          ' "version": ${ORD_VER}, "idempotencyKey": "' + key("mnt-triage") + '"}',
          "MNT_TRIAGE")
    b.ok("lab_manager01", sec, "/triage", "POST")
    b.db(sec, "select case when maintenance_status = 'WAIT_BUDGET' "
              "and budget_status = 'WAIT_APPROVAL' then 1 else 0 end as c "
              "from asset_maintenance_order where order_id = :O", ["c=1"], ["O=ORD"],
         name="order_wait_budget")

    sec = "P12-B03 费用审批与指派开工"
    b.login(sec, "appr101")
    b.pick(sec, "select version from asset_maintenance_order where order_id = :O",
           ["ORD_VER=version"], ["O=ORD"])
    b.req("appr101", sec, "POST", "/dev-api/asset/maintenance/orders/${ORD}/budget/decide",
          '{"decision": "APPROVE", "comment": "' + mark + ' 学院审批：额度内同意维修",'
          ' "version": ${ORD_VER}, "idempotencyKey": "' + key("mnt-budget") + '"}',
          "MNT_BUDGET")
    b.ok("appr101", sec, "/budget/decide", "POST")
    b.db(sec, "select case when budget_status = 'APPROVED' "
              "and maintenance_status = 'WAIT_ASSIGN' then 1 else 0 end as c "
              "from asset_maintenance_order where order_id = :O", ["c=1"], ["O=ORD"],
         name="order_wait_assign")
    b.login(sec, "asset_mgr")
    b.pick(sec, "select version from asset_maintenance_order where order_id = :O",
           ["ORD_VER=version"], ["O=ORD"])
    b.req("asset_mgr", sec, "POST", "/dev-api/asset/maintenance/orders/${ORD}/assign",
          '{"assigneeUserId": ${TECH_UID}, "physicalHandover": true,'
          ' "note": "' + mark + ' 指派维修技术员",'
          ' "version": ${ORD_VER}, "idempotencyKey": "' + key("mnt-assign") + '"}',
          "MNT_ASSIGN")
    b.ok("asset_mgr", sec, "/assign", "POST")
    b.db(sec, "select case when maintenance_status = 'ASSIGNED' "
              "and assigned_user_id = :T then 1 else 0 end as c "
              "from asset_maintenance_order where order_id = :O", ["c=1"],
         ["O=ORD", "T=TECH_UID"], name="order_assigned")
    b.login(sec, "technician02")
    b.pick(sec, "select version from asset_maintenance_order where order_id = :O",
           ["ORD_VER=version"], ["O=ORD"])
    b.req("technician02", sec, "POST", "/dev-api/asset/maintenance/orders/${ORD}/start",
          '{"physicalHandover": true, "startNote": "' + mark + ' 已接实物，开始维修",'
          ' "version": ${ORD_VER}, "idempotencyKey": "' + key("mnt-start-1") + '"}',
          "MNT_START1")
    b.ok("technician02", sec, "/start", "POST")
    b.db(sec, "select case when maintenance_status = 'IN_PROGRESS' "
              "and started_time is not null then 1 else 0 end as c "
              "from asset_maintenance_order where order_id = :O", ["c=1"], ["O=ORD"],
         name="order_in_progress")

    sec = "P12-B04 首轮提交完成与验收退回（REWORK）"
    b.pick(sec, "select version from asset_maintenance_order where order_id = :O",
           ["ORD_VER=version"], ["O=ORD"])
    b.req("technician02", sec, "POST",
          "/dev-api/asset/maintenance/orders/${ORD}/submit-completion",
          '{"repairMeasures": "' + mark + ' 首轮：更换电源模块并复测",'
          ' "partsUsed": "' + mark + ' 电源模块 x1", "laborHours": 2.5,'
          ' "actualCost": ' + MAINTENANCE_BUDGET + ', "resolution": "REPAIRED",'
          ' "evidenceNote": "' + mark + ' 维修照片 IMG-P12-0001",'
          ' "version": ${ORD_VER}, "idempotencyKey": "' + key("mnt-done-1") + '"}',
          "MNT_DONE1")
    b.ok("technician02", sec, "/submit-completion", "POST")
    b.db(sec, "select case when maintenance_status = 'WAIT_ACCEPTANCE' "
              "and resolution = 'REPAIRED' then 1 else 0 end as c "
              "from asset_maintenance_order where order_id = :O", ["c=1"], ["O=ORD"],
         name="order_wait_acceptance_1")
    b.login(sec, "lab_manager01")
    b.pick(sec, "select version from asset_maintenance_order where order_id = :O",
           ["ORD_VER=version"], ["O=ORD"])
    b.req("lab_manager01", sec, "POST", "/dev-api/asset/maintenance/orders/${ORD}/accept",
          '{"decision": "REWORK",'
          ' "comment": "' + mark + ' 退回返工：更换件型号与台账不符",'
          ' "version": ${ORD_VER}, "idempotencyKey": "' + key("mnt-accept-1") + '"}',
          "MNT_ACCEPT1")
    b.ok("lab_manager01", sec, "/accept", "POST")
    b.db(sec, "select case when maintenance_status = 'REWORK' and rework_count = 1 "
              "and acceptance_round = 1 and acceptance_by_user_id = :LM then 1 else 0 end as c "
              "from asset_maintenance_order where order_id = :O", ["c=1"],
         ["O=ORD", "LM=LM_UID"], name="order_rework_round1")

    sec = "P12-B05 返工后二次提交与独立验收通过（round 2）"
    b.login(sec, "technician02")
    b.pick(sec, "select version from asset_maintenance_order where order_id = :O",
           ["ORD_VER=version"], ["O=ORD"])
    b.req("technician02", sec, "POST", "/dev-api/asset/maintenance/orders/${ORD}/start",
          '{"physicalHandover": true, "startNote": "' + mark + ' 返工开始：重新核对型号",'
          ' "version": ${ORD_VER}, "idempotencyKey": "' + key("mnt-start-2") + '"}',
          "MNT_START2")
    b.ok("technician02", sec, "/start", "POST")
    b.pick(sec, "select version from asset_maintenance_order where order_id = :O",
           ["ORD_VER=version"], ["O=ORD"])
    b.req("technician02", sec, "POST",
          "/dev-api/asset/maintenance/orders/${ORD}/submit-completion",
          '{"repairMeasures": "' + mark + ' 返工：按台账型号更换并整机复测",'
          ' "partsUsed": "' + mark + ' 电源模块（同型号）x1", "laborHours": 1.0,'
          ' "actualCost": ' + MAINTENANCE_BUDGET + ', "resolution": "REPAIRED",'
          ' "evidenceNote": "' + mark + ' 复测记录 IMG-P12-0002",'
          ' "version": ${ORD_VER}, "idempotencyKey": "' + key("mnt-done-2") + '"}',
          "MNT_DONE2")
    b.ok("technician02", sec, "/submit-completion", "POST")
    b.login(sec, "lab_manager01")
    b.pick(sec, "select version from asset_maintenance_order where order_id = :O",
           ["ORD_VER=version"], ["O=ORD"])
    b.req("lab_manager01", sec, "POST", "/dev-api/asset/maintenance/orders/${ORD}/accept",
          '{"decision": "PASS", "comment": "' + mark + ' 复测通过，验收合格",'
          ' "version": ${ORD_VER}, "idempotencyKey": "' + key("mnt-accept-2") + '"}',
          "MNT_ACCEPT2")
    b.ok("lab_manager01", sec, "/accept", "POST")
    b.db(sec, "select case when maintenance_status = 'COMPLETED' and acceptance_round = 2 "
              "and rework_count = 1 and acceptance_by_user_id = :LM then 1 else 0 end as c "
              "from asset_maintenance_order where order_id = :O", ["c=1"],
         ["O=ORD", "LM=LM_UID"], name="order_completed_round2")
    b.db(sec, "select case when service_status = 'READY' and device_status = 'IN_USE' "
              "then 1 else 0 end as c from asset_device where device_id = :DEV", ["c=1"],
         ["DEV=DEV"], name="device_ready_after_repair")
    b.db(sec,
         "select count(*) as c from asset_device_restriction where device_id = :DEV "
         "and source_type = 'MAINTENANCE' and source_id = :O and active_marker = 0",
         ["c=0"], ["DEV=DEV", "O=ORD"], name="maintenance_restriction_released")
    b.db(sec, "select case when count(*) = :BASE + 1 then 1 else 0 end as c "
              "from asset_maintenance_order", ["c=1"], ["BASE=MNT_BASE"],
         name="maintenance_plus1")

    # ================================================================ 板块 2 盘点差异
    sec = "P12-B06 盘点：建任务、下达基准、单行盘亏"
    b.login(sec, "clerk101")
    b.req("clerk101", sec, "POST", "/dev-api/asset/inventory/tasks",
          '{"labId": ' + str(env["labId"]) + ', "taskName": "' + mark + ' P12 盘点差异",'
          ' "plannedDate": "2026-12-08", "remark": "' + mark + ' P12 差异闭环",'
          ' "checkerUserId": ${LM_UID}, "verifierUserId": ${CLERK_UID},'
          ' "idempotencyKey": "' + key("inv-create") + '"}', "INV_CREATE")
    b.ok("clerk101", sec, "/asset/inventory/tasks", "POST")
    b.pick(sec, SQL_INV.format(like=like), ["INV_TASK=task_id"], name="pick_inv_task")
    b.req("clerk101", sec, "POST", "/dev-api/asset/inventory/tasks/${INV_TASK}/create-baseline",
          '{"version": 0, "note": "' + mark + ' 下达基准",'
          ' "idempotencyKey": "' + key("inv-baseline") + '"}', "INV_BASELINE")
    b.ok("clerk101", sec, "/create-baseline", "POST")
    b.db(sec, "select case when task_status = 'IN_PROGRESS' then 1 else 0 end as c "
              "from asset_inventory_task where task_id = :T", ["c=1"], ["T=INV_TASK"],
         name="inventory_in_progress")
    b.pick(sec, "select item_id from asset_inventory_item where task_id = :T "
                "and device_id = :DEV", ["ITEM=item_id"], ["T=INV_TASK", "DEV=DEV"],
           name="pick_inv_item")
    b.login(sec, "lab_manager01")
    b.req("lab_manager01", sec, "POST",
          "/dev-api/asset/inventory/tasks/${INV_TASK}/items/${ITEM}/self-check",
          '{"actualStatus": "MISSING",'
          ' "note": "' + mark + ' 柜内未见到实物，问过值班记录未借出",'
          ' "idempotencyKey": "' + key("inv-selfcheck") + '"}', "INV_SELFCHECK")
    b.ok("lab_manager01", sec, "/self-check", "POST")
    b.db(sec, "select actual_status from asset_inventory_item where item_id = :I",
         ["actual_status=MISSING"], ["I=ITEM"], name="inventory_row_missing")

    sec = "P12-B07 复核提差异 → 提交处置 → 审批 → 衔接 → 办结"
    b.login(sec, "clerk101")
    b.req("clerk101", sec, "POST",
          "/dev-api/asset/inventory/tasks/${INV_TASK}/items/${ITEM}/verify-line",
          '{"decision": "DISCREPANCY",'
          ' "note": "' + mark + ' 复核盘亏属实：无实物、无借出记录",'
          ' "idempotencyKey": "' + key("inv-verify") + '"}', "INV_VERIFY")
    b.ok("clerk101", sec, "/verify-line", "POST")
    b.pick(sec, "select discrepancy_id, version from asset_inventory_discrepancy "
                "where task_id = :T and device_id = :DEV order by discrepancy_id desc limit 1",
           ["DISC=discrepancy_id", "DISC_VER=version"], ["T=INV_TASK", "DEV=DEV"],
           name="pick_discrepancy")
    b.db(sec, "select case when discrepancy_type = 'MISSING' and status = 'OPEN' "
              "then 1 else 0 end as c from asset_inventory_discrepancy "
              "where discrepancy_id = :D", ["c=1"], ["D=DISC"], name="discrepancy_open")
    b.req("clerk101", sec, "POST", "/dev-api/asset/inventory/discrepancies/${DISC}/submit",
          '{"resolution": "LOSS_DISPOSAL",'
          ' "basis": "' + mark + ' 盘亏属实，按损失认定处置",'
          ' "note": "' + mark + ' 已与实验室当面确认",'
          ' "version": ${DISC_VER}, "idempotencyKey": "' + key("disc-submit") + '"}',
          "DISC_SUBMIT")
    b.ok("clerk101", sec, "/submit", "POST")
    b.pick(sec, "select version from asset_inventory_discrepancy where discrepancy_id = :D",
           ["DISC_VER=version"], ["D=DISC"])
    # LOSS_DISPOSAL 的「通过」要求 **校级** INVENTORY_APPROVE 范围（服务端 hasSchoolScope 判），
    # 学院审批人在这里必然 403 —— 所以先用 appr101 证 403，再由 schappr 通过。
    b.login(sec, "appr101")
    b.req("appr101", sec, "POST", "/dev-api/asset/inventory/discrepancies/${DISC}/decide",
          '{"decision": "APPROVE", "comment": "' + mark + ' 学院负向：不得认定损失",'
          ' "version": ${DISC_VER}, "idempotencyKey": "' + key("disc-decide-403") + '"}',
          "DISC_DECIDE_403")
    b.expect_path("appr101", sec, "/decide", "code", "403", "POST", status=403)
    b.db(sec, "select status from asset_inventory_discrepancy where discrepancy_id = :D",
         ["status=IN_REVIEW"], ["D=DISC"], name="college_403_state_unchanged")
    b.login(sec, "schappr")
    b.req("schappr", sec, "POST", "/dev-api/asset/inventory/discrepancies/${DISC}/decide",
          '{"decision": "APPROVE", "comment": "' + mark + ' 校级认定盘亏",'
          ' "version": ${DISC_VER}, "idempotencyKey": "' + key("disc-decide") + '"}',
          "DISC_DECIDE")
    b.ok("schappr", sec, "/decide", "POST")
    b.db(sec, "select status from asset_inventory_discrepancy where discrepancy_id = :D",
         ["status=APPROVED"], ["D=DISC"], name="discrepancy_approved_by_school")
    b.pick(sec, "select version from asset_inventory_discrepancy where discrepancy_id = :D",
           ["DISC_VER=version"], ["D=DISC"])
    b.login(sec, "clerk101")
    b.req("clerk101", sec, "POST",
          "/dev-api/asset/inventory/discrepancies/${DISC}/apply-handling",
          '{"note": "' + mark + ' 衔接处置流程",'
          ' "version": ${DISC_VER}, "idempotencyKey": "' + key("disc-apply") + '"}',
          "DISC_APPLY")
    b.ok("clerk101", sec, "/apply-handling", "POST")
    b.db(sec, "select count(*) as c from asset_inventory_pending_loss where task_id = :T "
              "and status = 'PENDING_LOSS'", ["c=1"], ["T=INV_TASK"],
         name="pending_loss_created")
    b.db(sec, "select case when status = 'RESOLVING' "
              "and handling_ref_type = 'PENDING_LOSS' then 1 else 0 end as c "
              "from asset_inventory_discrepancy where discrepancy_id = :D", ["c=1"], ["D=DISC"],
         name="discrepancy_resolving_pending_loss")
    # P8 不能自己把盘亏标成已解决：待损失认定必须由 P9 核销才闭环（服务端 409）
    b.pick(sec, "select version from asset_inventory_discrepancy where discrepancy_id = :D",
           ["DISC_VER=version"], ["D=DISC"])
    b.req("clerk101", sec, "POST", "/dev-api/asset/inventory/discrepancies/${DISC}/resolve",
          '{"note": "' + mark + ' 试图自行办结（应被拒）",'
          ' "version": ${DISC_VER}, "idempotencyKey": "' + key("disc-resolve-409") + '"}',
          "DISC_RESOLVE_409")
    b.expect_path("clerk101", sec, "/resolve", "data.errorCode",
                  "ASSET_INVENTORY_STATE", "POST", status=409)
    b.db(sec, "select status from asset_inventory_discrepancy where discrepancy_id = :D",
         ["status=RESOLVING"], ["D=DISC"], name="discrepancy_still_resolving")

    # ================================================================ 板块 3 处置核销
    sec = "P12-B08 处置申请（SCRAP）与鉴定"
    # appraiser 用 lab_manager01：这批处置夹具放在他名下的**另一间**实验室（见 P12-B01），
    # 所以 appraise / confirm-exit 的范围判定依然合法。
    b.login(sec, "clerk101")
    b.req("clerk101", sec, "POST", "/dev-api/asset/disposals",
          '{"deviceId": ${FIX_DEV}, "mode": "SCRAP",'
          ' "reason": "' + mark + ' P12 处置核销：超年限无维修价值",'
          ' "sourceType": "MANUAL", "appraiserUserId": ${LM_UID},'
          ' "applicantNote": "' + mark + ' 申请报废",'
          ' "idempotencyKey": "' + key("dsp-create") + '"}', "DSP_CREATE")
    b.ok("clerk101", sec, "/asset/disposals", "POST")
    b.pick(sec, SQL_DISPOSAL.format(like=like), ["DSP=disposal_id", "DSP_VER=version"],
           ["DEV=FIX_DEV"], name="pick_disposal")
    b.db(sec, "select case when status = 'DRAFT' and disposal_mode = 'SCRAP' "
              "and applicant_user_id = :CLERK then 1 else 0 end as c from asset_disposal "
              "where disposal_id = :D", ["c=1"], ["D=DSP", "CLERK=CLERK_UID"],
         name="disposal_draft")
    b.pick(sec, "select version from asset_disposal where disposal_id = :D",
           ["DSP_VER=version"], ["D=DSP"])
    b.login(sec, "lab_manager01")
    b.req("lab_manager01", sec, "POST", "/dev-api/asset/disposals/${DSP}/appraise",
          '{"appraisalBasis": "' + mark + ' 使用年限/故障记录/维修成本",'
          ' "appraisalConclusion": "' + mark + ' 无维修价值，建议报废",'
          ' "version": ${DSP_VER}, "idempotencyKey": "' + key("dsp-appraise") + '"}',
          "DSP_APPRAISE")
    b.ok("lab_manager01", sec, "/appraise", "POST")
    b.db(sec, "select case when appraisal_at is not null and appraiser_user_id is not null "
              "then 1 else 0 end as c from asset_disposal where disposal_id = :D",
         ["c=1"], ["D=DSP"], name="disposal_appraised")

    sec = "P12-B09 处置审批（学院 → 校级）与实物交出"
    b.login(sec, "clerk101")
    b.pick(sec, "select version from asset_disposal where disposal_id = :D",
           ["DSP_VER=version"], ["D=DSP"])
    b.req("clerk101", sec, "POST", "/dev-api/asset/disposals/${DSP}/submit",
          '{"version": ${DSP_VER}, "idempotencyKey": "' + key("dsp-submit") + '"}',
          "DSP_SUBMIT")
    b.ok("clerk101", sec, "/submit", "POST")
    b.pick(sec, "select version from asset_disposal where disposal_id = :D",
           ["DSP_VER=version"], ["D=DSP"])
    b.login(sec, "appr101")
    b.req("appr101", sec, "POST", "/dev-api/asset/disposals/${DSP}/decide",
          '{"decision": "APPROVE", "comment": "' + mark + ' 学院同意报废",'
          ' "version": ${DSP_VER}, "idempotencyKey": "' + key("dsp-decide-college") + '"}',
          "DSP_DECIDE_COLLEGE")
    b.ok("appr101", sec, "/decide", "POST")
    b.db(sec, "select status from asset_disposal where disposal_id = :D",
         ["status=IN_REVIEW"], ["D=DSP"], name="disposal_in_review_after_college")
    b.pick(sec, "select version from asset_disposal where disposal_id = :D",
           ["DSP_VER=version"], ["D=DSP"])
    b.login(sec, "schappr")
    b.req("schappr", sec, "POST", "/dev-api/asset/disposals/${DSP}/decide",
          '{"decision": "APPROVE", "comment": "' + mark + ' 校级同意报废",'
          ' "version": ${DSP_VER}, "idempotencyKey": "' + key("dsp-decide-school") + '"}',
          "DSP_DECIDE_SCHOOL")
    b.ok("schappr", sec, "/decide", "POST")
    b.db(sec, "select status from asset_disposal where disposal_id = :D",
         ["status=APPROVED"], ["D=DSP"], name="disposal_approved")
    b.db(sec, "select lifecycle_status from asset_device where device_id = :DEV",
         ["lifecycle_status=DISPOSAL_PENDING"], ["DEV=FIX_DEV"], name="device_disposal_pending")
    b.pick(sec, "select version from asset_disposal where disposal_id = :D",
           ["DSP_VER=version"], ["D=DSP"])
    b.login(sec, "schclerk")
    b.req("schclerk", sec, "POST", "/dev-api/asset/disposals/${DSP}/handover",
          '{"handoverMethod": "RECYCLE", "receiverType": "RECYCLER",'
          ' "receiverName": "' + mark + ' 回收单位", "quantity": 1,'
          ' "voucherNo": "' + mark + '-HV",'
          ' "evidenceNote": "' + mark + ' 实物清点后交回收单位",'
          ' "version": ${DSP_VER}, "idempotencyKey": "' + key("dsp-handover") + '"}',
          "DSP_HANDOVER")
    b.ok("schclerk", sec, "/handover", "POST")
    b.db(sec, "select count(*) as c from asset_disposal_handover where disposal_id = :D "
              "and handover_status = 'PENDING'", ["c=1"], ["D=DSP"], name="handover_pending")
    b.pick(sec, "select version from asset_disposal where disposal_id = :D",
           ["DSP_VER=version"], ["D=DSP"])
    b.login(sec, "lab_manager01")
    b.req("lab_manager01", sec, "POST", "/dev-api/asset/disposals/${DSP}/confirm-exit",
          '{"note": "' + mark + ' 实验室现场核对，实物确已离校",'
          ' "version": ${DSP_VER}, "idempotencyKey": "' + key("dsp-exit") + '"}',
          "DSP_EXIT")
    b.ok("lab_manager01", sec, "/confirm-exit", "POST")

    sec = "P12-B10 财务核销（WRITEOFF）与终局"
    b.login(sec, "finance")
    b.pick(sec, "select version from asset_disposal where disposal_id = :D",
           ["DSP_VER=version"], ["D=DSP"])
    b.pick(sec, "select count(*) as c from asset_finance_record where record_kind = 'WRITEOFF'",
           ["WO_BASE=c"], name="writeoff_baseline")
    b.req("finance", sec, "POST", "/dev-api/asset/disposals/${DSP}/confirm-writeoff",
          '{"voucherNo": "' + mark + '-WO", "occurredAt": "2026-12-08",'
          ' "amount": 2000.00, "note": "' + mark + ' 残值 0，凭证齐全",'
          ' "version": ${DSP_VER}, "idempotencyKey": "' + key("dsp-writeoff") + '"}',
          "DSP_WRITEOFF")
    b.ok("finance", sec, "/confirm-writeoff", "POST")
    b.db(sec, "select status from asset_disposal where disposal_id = :D",
         ["status=WRITTEN_OFF"], ["D=DSP"], name="disposal_written_off")
    b.db(sec, "select lifecycle_status from asset_device where device_id = :DEV",
         ["lifecycle_status=RETIRED"], ["DEV=FIX_DEV"], name="device_retired")
    b.db(sec, "select count(*) as c from asset_finance_record r join asset_disposal d "
              "on d.writeoff_record_id = r.record_id where d.disposal_id = :D "
              "and r.record_kind = 'WRITEOFF' and r.status = 'CONFIRMED'", ["c=1"], ["D=DSP"],
         name="writeoff_record_confirmed")
    b.db(sec, "select case when count(*) = :BASE + 1 then 1 else 0 end as c "
              "from asset_finance_record where record_kind = 'WRITEOFF'", ["c=1"],
         ["BASE=WO_BASE"], name="writeoff_plus1")
    b.db(sec, "select case when count(*) = :BASE + 1 then 1 else 0 end as c "
              "from asset_disposal", ["c=1"], ["BASE=DSP_BASE"], name="disposal_plus1")
    b.db(sec, "select count(*) as c from asset_device where asset_code like " + like, ["c=2"],
         name="mark_devices_two")
    return b


# ---------------------------------------------------------------- 用例 C：安全 + 越权 + 旧入口 + 深链
def build_case_c(mark: str, elements: dict[str, int], env: dict) -> p8.Builder:
    b = p8.Builder(mark, elements, DB_SESSION)
    like = sql_like(mark)
    key = lambda name: f'{mark}-{name}-${{CASE_RUN_ID}}'  # noqa: E731
    dev_code = f"{mark}-C"

    # ================================================================ 板块 0 基线 + 夹具
    sec = "P12-C00 基线（运行期取值）"
    b.login(sec, "clerk101")
    b.open(sec, "clerk101", "/asset/loan")
    b.wait(sec, "clerk101", "p12.loan.page", timeout=30000)
    b.pick(sec, "select count(*) as c from asset_device", ["DEV_BASE=c"], name="baseline_device")
    b.pick(sec, "select count(*) as c from asset_safety_issue", ["ISS_BASE=c"],
           name="baseline_safety_issue")
    for alias, var in (("lab_manager01", "LM_UID"), ("lab_manager02", "LM2_UID"),
                       ("technician02", "TECH_UID"), ("inspector", "INSP_UID"),
                       ("appr101", "APPR_UID"), ("appr102", "APPR2_UID"),
                       ("schclerk", "SCHCLERK_UID")):
        b.pick(sec, SQL_USER_ID.format(name=p8.runtime_users([alias])[alias]), [f"{var}=user_id"],
               name=f"uid_{alias}")
    b.pick(sec, "select item_id, item_name from asset_safety_item "
                "where item_code = 'SAFE_ELEC' and enabled = '0'",
           ["ITEM_HIGH=item_id", "ITEM_HIGH_NAME=item_name"], name="pick_high_item")
    b.db(sec, "select count(*) as c from asset_device where asset_code like " + like, ["c=0"],
         name="baseline_no_mark_device")

    sec = "P12-C01 夹具设备"
    b.login(sec, "schclerk")
    b.req("schclerk", sec, "POST", "/dev-api/asset/device/legacy-intake",
          '{"assetCode": "' + dev_code + '", "deviceName": "' + mark + ' P12 安全夹具",'
          ' "categoryId": 1, "labId": ' + str(env["labId"]) + ','
          ' "departmentId": ' + str(env["deptId"]) + ','
          ' "location": "AI-P12-C-SHELF", "purchasePrice": 1500.00,'
          ' "statusReason": "IN_STOCK", "sourceNote": "' + dev_code + ' 历史补录依据",'
          ' "remark": "' + dev_code + ' P12 夹具，可整批清理"}', "INTAKE")
    b.ok("schclerk", sec, "/asset/device/legacy-intake", "POST")
    b.pick(sec, "select device_id from asset_device where asset_code = '" + dev_code + "'",
           ["DEV=device_id"], name="pick_dev")
    b.db(sec, "select case when count(*) = :BASE + 1 then 1 else 0 end as c from asset_device",
         ["c=1"], ["BASE=DEV_BASE"], name="device_plus1")

    # ================================================================ 板块 1 安全检查与隐患
    sec = "P12-C02 安全检查与 HIGH 隐患（登记即暂停）"
    b.login(sec, "inspector")
    b.req("inspector", sec, "POST", "/dev-api/asset/safety/checks",
          '{"deviceId": ${DEV}, "checkDate": "2026-12-08",'
          ' "planNote": "' + mark + ' P12 安全检查：电气与接地",'
          ' "idempotencyKey": "' + key("chk-create") + '"}', "CHK_CREATE")
    b.ok("inspector", sec, "/asset/safety/checks", "POST")
    b.pick(sec, SQL_CHECK.format(like=like), ["CHK=check_id"], ["DEV=DEV"], name="pick_check")
    b.db(sec, "select status from asset_safety_check where check_id = :C", ["status=PLANNED"],
         ["C=CHK"], name="check_planned")
    b.req("inspector", sec, "POST", "/dev-api/asset/safety/checks/${CHK}/record",
          '{"items": [{"itemId": ${ITEM_HIGH}, "passed": false,'
          ' "remark": "' + mark + ' 漏电保护动作异常"}],'
          ' "remark": "' + mark + ' 逐项检查完成，漏电保护动作异常",'
          ' "version": 0, "idempotencyKey": "' + key("chk-record") + '"}', "CHK_RECORD")
    b.ok("inspector", sec, "/record", "POST")
    b.db(sec, "select status from asset_safety_check where check_id = :C",
         ["status=SUBMITTED"], ["C=CHK"], name="check_submitted")
    # 检查记录提交时，服务端会为每个不合格项**自动生成**一条隐患（recordCheck → createIssue）。
    # 这里不再调 /findings 重复登记同一问题：那会造出两条隐患，终局 count 也就不是 +1。
    b.db(sec, "select count(*) as c from asset_safety_issue where check_id = :C",
         ["c=1"], ["C=CHK"], name="record_auto_issue_one")
    b.pick(sec, SQL_ISSUE, ["ISS=issue_id", "ISS_VER=version"], ["CHK=CHK"], name="pick_issue")
    b.db(sec, "select case when status = 'OPEN' and severity = 'HIGH' "
              "and owner_user_id is null then 1 else 0 end as c from asset_safety_issue "
              "where issue_id = :I", ["c=1"], ["I=ISS"], name="issue_open_high")
    b.db(sec, "select count(*) as c from asset_device_restriction where device_id = :DEV "
              "and source_type = 'SAFETY_ISSUE' and source_id = :I and active_marker = 0",
         ["c=1"], ["DEV=DEV", "I=ISS"], name="safety_pause_restriction")

    # ================================================================ 板块 2 指派与整改（含退回返工）
    sec = "P12-C03 指派整改人与开始整改"
    b.login(sec, "lab_manager01")
    b.req("lab_manager01", sec, "POST", "/dev-api/asset/safety/issues/${ISS}/assign",
          '{"ownerUserId": ${TECH_UID}, "dueDate": "2027-01-15",'
          ' "note": "' + mark + ' 指派维修技术员整改",'
          ' "version": ${ISS_VER}, "idempotencyKey": "' + key("iss-assign") + '"}',
          "ISS_ASSIGN")
    b.ok("lab_manager01", sec, "/assign", "POST")
    b.db(sec, "select case when status = 'ASSIGNED' and owner_user_id = :T "
              "then 1 else 0 end as c from asset_safety_issue where issue_id = :I",
         ["c=1"], ["I=ISS", "T=TECH_UID"], name="issue_assigned")
    b.login(sec, "technician02")
    b.pick(sec, "select version from asset_safety_issue where issue_id = :I",
           ["ISS_VER=version"], ["I=ISS"])
    b.req("technician02", sec, "POST", "/dev-api/asset/safety/issues/${ISS}/start",
          '{"note": "' + mark + ' 开始整改：更换漏电保护器",'
          ' "version": ${ISS_VER}, "idempotencyKey": "' + key("iss-start-1") + '"}',
          "ISS_START1")
    b.ok("technician02", sec, "/start", "POST")
    b.db(sec, "select status from asset_safety_issue where issue_id = :I",
         ["status=RECTIFYING"], ["I=ISS"], name="issue_rectifying")
    b.pick(sec, "select version from asset_safety_issue where issue_id = :I",
           ["ISS_VER=version"], ["I=ISS"])
    b.req("technician02", sec, "POST", "/dev-api/asset/safety/issues/${ISS}/submit",
          '{"rectificationNote": "' + mark + ' 已更换漏电保护器并做动作试验",'
          ' "evidenceNote": "' + mark + ' 整改照片 IMG-P12-S1",'
          ' "version": ${ISS_VER}, "idempotencyKey": "' + key("iss-submit-1") + '"}',
          "ISS_SUBMIT1")
    b.ok("technician02", sec, "/submit", "POST")
    b.db(sec, "select status from asset_safety_issue where issue_id = :I",
         ["status=WAIT_RECHECK"], ["I=ISS"], name="issue_wait_recheck")

    sec = "P12-C04 复查退回（REWORK）后再次整改并独立复查通过"
    # 复查权在 asset_safety_inspector（lab_manager 只有 SAFETY_READ/ASSIGN/RECTIFY，
    # 没有 SAFETY_RECHECK），所以复查人固定为 inspector；「独立」由「复查人 ≠ 整改人/提交人」保证。
    b.login(sec, "inspector")
    b.pick(sec, "select version from asset_safety_issue where issue_id = :I",
           ["ISS_VER=version"], ["I=ISS"])
    b.req("inspector", sec, "POST", "/dev-api/asset/safety/issues/${ISS}/recheck",
          '{"decision": "REJECT",'
          ' "basis": "' + mark + ' 退回：动作试验记录缺失，需补测",'
          ' "version": ${ISS_VER}, "idempotencyKey": "' + key("iss-recheck-1") + '"}',
          "ISS_RECHECK1")
    b.ok("inspector", sec, "/recheck", "POST")
    b.db(sec, "select case when status = 'REWORK' and rework_count = 1 then 1 else 0 end as c "
              "from asset_safety_issue where issue_id = :I", ["c=1"], ["I=ISS"],
         name="issue_rework")
    b.login(sec, "technician02")
    b.pick(sec, "select version from asset_safety_issue where issue_id = :I",
           ["ISS_VER=version"], ["I=ISS"])
    b.req("technician02", sec, "POST", "/dev-api/asset/safety/issues/${ISS}/start",
          '{"note": "' + mark + ' 返工：补做动作试验并留档",'
          ' "version": ${ISS_VER}, "idempotencyKey": "' + key("iss-start-2") + '"}',
          "ISS_START2")
    b.ok("technician02", sec, "/start", "POST")
    b.pick(sec, "select version from asset_safety_issue where issue_id = :I",
           ["ISS_VER=version"], ["I=ISS"])
    b.req("technician02", sec, "POST", "/dev-api/asset/safety/issues/${ISS}/submit",
          '{"rectificationNote": "' + mark + ' 返工完成：动作试验 3 次全部正常",'
          ' "evidenceNote": "' + mark + ' 试验记录 IMG-P12-S2",'
          ' "version": ${ISS_VER}, "idempotencyKey": "' + key("iss-submit-2") + '"}',
          "ISS_SUBMIT2")
    b.ok("technician02", sec, "/submit", "POST")

    # ================================================================ 板块 3 越权（拒绝口径按服务端真实语义）
    sec = "P12-C05 跨院/非责任人越权（状态不变）"
    # 口径来自 AssetAuthorization.requireFor 的**判定顺序**（先能力、后范围，task 132 实测印证）：
    #   1) 未登录 / 账号停用            → 403 ASSET_FORBIDDEN
    #   2) `!hasCapability(actor, action)` → 403 ASSET_FORBIDDEN（能力判定在对象范围之前）
    #   3) 是被指派人 / OWN 对象          → 放行
    #   4) `!covered(actor, action, ref)` → 404 ASSET_NOT_FOUND（"对象不存在或不在当前授权范围内"）
    # 所以「另一学院的审批人」没有 SAFETY_RECHECK 能力 → 走第 2 条 → **403**；
    # 404 只在「有该能力、但对象不在其数据范围」时出现，本用例没有这种角色（只有一个 inspector）。
    b.login(sec, "appr102")
    b.pick(sec, "select version from asset_safety_issue where issue_id = :I",
           ["ISS_VER=version"], ["I=ISS"])
    b.req("appr102", sec, "POST", "/dev-api/asset/safety/issues/${ISS}/recheck",
          '{"decision": "PASS",'
          ' "basis": "' + mark + ' 跨院负向：另一学院审批人没有复查能力",'
          ' "version": ${ISS_VER}, "idempotencyKey": "' + key("iss-recheck-403") + '"}',
          "ISS_RECHECK_403")
    b.expect_path("appr102", sec, "/recheck", "data.errorCode", "ASSET_FORBIDDEN", "POST",
                  status=403)
    b.db(sec, "select status from asset_safety_issue where issue_id = :I",
         ["status=WAIT_RECHECK"], ["I=ISS"], name="cross_college_recheck_state_unchanged")
    b.login(sec, "lab_manager02")
    b.req("lab_manager02", sec, "POST", "/dev-api/asset/safety/issues/${ISS}/start",
          '{"note": "' + mark + ' 非指名负向：别的实验室负责人不得整改本室隐患",'
          ' "version": ${ISS_VER}, "idempotencyKey": "' + key("iss-start-403") + '"}',
          "ISS_START_403")
    b.expect_path("lab_manager02", sec, "/start", "code", "403", "POST", status=403)
    b.db(sec, "select status from asset_safety_issue where issue_id = :I",
         ["status=WAIT_RECHECK"], ["I=ISS"], name="non_assignee_start_state_unchanged")

    # ================================================================ 板块 4 独立复查通过
    sec = "P12-C06 独立复查通过（复查人 ≠ 整改人）"
    b.login(sec, "inspector")
    b.pick(sec, "select version from asset_safety_issue where issue_id = :I",
           ["ISS_VER=version"], ["I=ISS"])
    b.req("inspector", sec, "POST", "/dev-api/asset/safety/issues/${ISS}/recheck",
          '{"decision": "PASS",'
          ' "basis": "' + mark + ' 复查：动作试验记录齐全，隐患消除",'
          ' "version": ${ISS_VER}, "idempotencyKey": "' + key("iss-recheck-2") + '"}',
          "ISS_RECHECK2")
    b.ok("inspector", sec, "/recheck", "POST")
    b.db(sec, "select case when status = 'CLOSED' and closed_at is not null "
              "and recheck_by = :INSP and rectification_by = :T "
              "and recheck_by <> rectification_by then 1 else 0 end as c "
              "from asset_safety_issue where issue_id = :I", ["c=1"],
         ["I=ISS", "INSP=INSP_UID", "T=TECH_UID"], name="issue_closed_independent")
    b.db(sec, "select count(*) as c from asset_device_restriction where device_id = :DEV "
              "and source_type = 'SAFETY_ISSUE' and source_id = :I and active_marker = 0",
         ["c=0"], ["DEV=DEV", "I=ISS"], name="safety_restriction_released")

    # ================================================================ 板块 5 旧文件通道 404
    sec = "P12-C07 旧文件通道关闭（受控命名空间 + 目录穿越）"
    b.req("clerk101", sec, "GET",
          "/dev-api/common/download/resource?resource=/profile/asset/1/legacy-p12.png",
          None, "OLD_ASSET_FILE")
    b.add(b.step("clerk101", sec, "ASSERT_RESPONSE",
                 {"url_contains": "/common/download/resource", "method": "GET",
                  "status": 404, "within_ms": 8000}))
    b.req("clerk101", sec, "GET",
          "/dev-api/common/download/resource?resource=/profile/asset/../application.yml",
          None, "OLD_TRAVERSAL")
    b.add(b.step("clerk101", sec, "ASSERT_RESPONSE",
                 {"url_contains": "/common/download/resource", "method": "GET",
                  "status": 404, "within_ms": 8000}))

    # ================================================================ 板块 6 工作台与深链落点
    sec = "P12-C08 工作台与旧深链落点（页面）"
    b.scope_main(sec, "clerk101")
    b.open(sec, "clerk101", "/workbench")
    b.wait(sec, "clerk101", "p12.wb.page", timeout=30000)
    b.assert_text(sec, "clerk101", "p12.wb.role", "学院资产管理员")
    b.wait(sec, "clerk101", "p12.wb.quick0", timeout=25000)
    b.click(sec, "clerk101", "p12.wb.quick0")
    # 点快捷入口必须真的离开工作台（落点是真实业务页，不是空白或 404）
    b.wait(sec, "clerk101", "p12.wb.page", kind="hidden", timeout=25000)
    b.open(sec, "clerk101", "/asset/loan")
    b.wait(sec, "clerk101", "p12.loan.page", timeout=30000)
    b.wait(sec, "clerk101", "p12.loan.table", timeout=25000)
    b.open(sec, "clerk101", "/asset/technical")
    b.wait(sec, "clerk101", "p12.tech.page", timeout=30000)
    b.open(sec, "clerk101", "/asset/scrap")
    b.wait(sec, "clerk101", "p12.scrap.page", timeout=30000)
    b.open(sec, "clerk101", "/asset/safety")
    b.wait(sec, "clerk101", "p12.safety.page", timeout=30000)

    # ================================================================ 板块 7 终局
    sec = "P12-C09 终局断言"
    b.db(sec, "select count(*) as c from asset_device where asset_code like " + like, ["c=1"],
         name="mark_device_one")
    b.db(sec, "select case when count(*) = :BASE + 1 then 1 else 0 end as c "
              "from asset_safety_issue", ["c=1"], ["BASE=ISS_BASE"], name="safety_issue_plus1")
    b.db(sec, "select case when count(*) = :BASE + 1 then 1 else 0 end as c from asset_device",
         ["c=1"], ["BASE=DEV_BASE"], name="final_device_plus1")
    return b


CASES = [
    {"key": "A", "name": "P12-01 主链：购置→采购→验收→建账→保管→领用→借还→归还（Worker 写入）",
     "desc": ("含真实写操作：teacher01 建购置并四节点批准（lab_manager01/teacher01/finance/appr101，"
              "四个不同决定人）→ schclerk 建采购并指派 procure → 合同草稿/送审 → schappr 独立复核"
              "（经费 RESERVED→COMMITTED，只增合同额）→ 登记到货一台并推进到待验收 → schclerk 凭单元"
              "发起验收（负责人 lab_manager01、成员 technician02，五项检查）→ PASS 出候选 → clerk101 建账草稿"
              "→ schclerk 校级确认（asset_device 恰 +1、source_unit_id 命中、REGISTERED/PENDING/IN_STOCK）"
              "→ finance 入账并确认（金额=资产原值 12000.00）→ clerk101 发起初始保管、lab_manager01 交出、"
              "teacher01 接收（custody 历史恰 +1）→ lab_manager01 开放到 UNIVERSITY → student01 申请借用 → "
              "lab_manager01 批准（physical 占用 ACTIVE）→ clerk101 经办交出（领用）→ student01 确认收到 → "
              "student01 申请归还 → lab_manager01 核验 PASS（RETURNED、占用 RELEASED、设备 READY/IN_USE）。"
              "带 AI_AUTO_TEST_AREDESIGN_P12_<6 位> 标识。")},
    {"key": "B", "name": "P12-02 维修返工 + 盘点差异 + 处置核销（Worker 写入）",
     "desc": ("含真实写操作：两台带标识夹具设备（历史补录）→ 报修→初诊（预算 5000.00）→ 学院费用审批 → "
              "asset_mgr 指派 technician02 → 开工 → 提交完成 → 负责人验收退回（REWORK，round 1）→ 返工开工 → "
              "再提交 → 验收通过（round 2，rework_count=1）→ 设备 READY、维修限制释放；盘点：建任务/下达基准 → "
              "对夹具设备自盘 MISSING → clerk101 复核提差异 → 提交 LOSS_DISPOSAL → 学院审批 403（不得认定损失）"
              "→ 校级通过 → 衔接生成 pending_loss(PENDING_LOSS)、差异 RESOLVING → 自行 resolve 409（P8 不能闭环盘亏）；"
              "处置：另一台 SCRAP 申请→鉴定→提交→学院+校级批准→实物交出→独立确认退出→finance 核销"
              "（WRITTEN_OFF、设备 RETIRED、WRITEOFF 恰 +1）。"
              "带 AI_AUTO_TEST_AREDESIGN_P12_<6 位> 标识。")},
    {"key": "C", "name": "P12-03 安全检查/整改/独立复查 + 跨院越权 + 旧文件 404 + 工作台深链（Worker 写入）",
     "desc": ("含真实写操作：inspector 建安全检查→提交记录（含一项不合格）→登记 HIGH 隐患（登记即 SAFETY 暂停限制）→ "
              "lab_manager01 指派 technician02 → 整改开始/提交 → inspector 复查退回（REWORK，rework_count=1）→ "
              "返工整改再提交 → 另一学院审批人（appr102）复查 403 ASSET_FORBIDDEN（无复查能力）、另一实验室负责人（lab_manager02）整改 403（非被指派人），"
              "两次越权后状态仍 WAIT_RECHECK → inspector 独立复查 PASS（CLOSED，recheck_by≠rectification_by、"
              "限制释放）；旧文件通道 /common/download/resource 命中受控命名空间与 '..' 均 404；"
              "工作台（角色视图）点快捷入口离开工作台，四条旧深链各自落到真实列表页根节点。"
              "带 AI_AUTO_TEST_AREDESIGN_P12_<6 位> 标识。")},
]


# ---------------------------------------------------------------- 平台登记（幂等）
def ensure_pages() -> dict[str, int]:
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
    out: dict[str, int] = {}
    cache: dict[int, list[dict]] = {}
    for spec in ELEMENTS:
        page_id = pages[spec["page"]]
        if page_id not in cache:
            cache[page_id] = p8.call("GET", f"/pages/{page_id}/elements?page_size=100").get("items") or []
        found = next((e for e in cache[page_id] if e.get("element_key") == spec["key"]), None)
        locators = [{"priority": index, "kind": "css", "value": value}
                    for index, value in enumerate(spec["fallbacks"], start=2)]
        payload = {
            "element_key": spec["key"], "name": spec["name"],
            "purpose": "P12 Worker 验收：工作台深链 / 旧文件通道 / 页面根节点",
            "control_type": spec["control"], "locator_type": spec["locator_type"],
            "locator_value": spec["locator_value"], "allowed_actions": spec["actions"],
            "input_constraints": spec["constraints"], "locators": locators,
            "required": False, "sensitive": False, "enabled": True,
        }
        if found:
            current = (found.get("locator_value"), found.get("locator_type"),
                       found.get("allowed_actions") or [], found.get("input_constraints") or {},
                       found.get("control_type"))
            wanted = (payload["locator_value"], payload["locator_type"],
                      payload["allowed_actions"], payload["input_constraints"],
                      payload["control_type"])
            if current != wanted:
                p8.call("PATCH", f"/elements/{found['id']}", json=payload)
            out[spec["key"]] = int(found["id"])
            continue
        created = p8.call("POST", f"/pages/{page_id}/elements", json=payload)
        out[spec["key"]] = int(created["id"])
        cache[page_id].append(created)
    return out


def ensure_cases() -> dict[str, int]:
    items = p8.call("GET", f"/test-cases?project_id={PROJECT_ID}&page_size=100").get("items") or []
    by_name = {item["name"]: item for item in items}
    out: dict[str, int] = {}
    for spec in CASES:
        body = {"project_id": PROJECT_ID, "name": spec["name"], "description": spec["desc"],
                "requires": REQUIRES, "mutates": True, "enabled": True}
        existing = by_name.get(spec["name"])
        if existing:
            wanted = (existing.get("description"), sorted(existing.get("requires") or []),
                      bool(existing.get("mutates")), bool(existing.get("enabled")))
            if wanted != (spec["desc"], sorted(REQUIRES), True, True):
                p8.call("PATCH", f"/test-cases/{existing['id']}", json=body)
            out[spec["key"]] = int(existing["id"])
            continue
        out[spec["key"]] = int(p8.call("POST", "/test-cases", json=body)["id"])
    return out


def create_task(case_ids: list[int]) -> int:
    idem = "p12-worker-" + str(int(time.time()))
    task = p8.call("POST", "/tasks",
                   json={"project_id": PROJECT_ID, "case_ids": case_ids, "repeat": 1},
                   headers={"Idempotency-Key": idem})
    return int(task["id"])


def build_all(mark: str, elements: dict[str, int], env: dict) -> dict[str, p8.Builder]:
    return {"A": build_case_a(mark, elements, env),
            "B": build_case_b(mark, elements, env),
            "C": build_case_c(mark, elements, env)}


def preflight_all(case_ids: dict[str, int], builders: dict[str, p8.Builder]) -> dict[str, dict]:
    """写步骤 + 平台 validate_steps + 内置变量撞名检查（p8.preflight 自己会拦，这里汇总）。"""
    out: dict[str, dict] = {}
    for key, builder in builders.items():
        p8.put_steps(case_ids[key], builder.steps)
        out[key] = p8.preflight(case_ids[key])
    return out


def write_evidence(task_id: int, payload: dict) -> Path:
    path = p8.write_evidence(task_id, payload)
    target = path.with_name(f"worker-p12-task{task_id}.json")
    if path != target:
        if target.exists():
            target.unlink()
        path.replace(target)
    return target


def assemble(task_id: int, mark: str | None, frozen: dict | None,
             builders: dict[str, p8.Builder], case_ids: dict[str, int]) -> dict:
    out = {"task": p8.call("GET", f"/tasks/{task_id}"),
           "results": p8.task_results_payload(task_id)}
    ordered = [spec["key"] for spec in CASES if spec["key"] in builders]
    named_by_case = {str(index): builders[key].named for index, key in enumerate(ordered, start=1)}
    summary = p8.summarize(out["results"], named_by_case, builders)
    return {
        "kind": "worker-p12-run",
        "generatedAt": datetime.now().isoformat(timespec="seconds"),
        "mark": mark,
        "caseIds": case_ids,
        "frozen": frozen,
        "task": p8.slim_task(out["task"]),
        "screenshots": p8.screenshot_sample(task_id),
        "summary": summary,
        "results": p8.slim_results(out["results"]),
    }


# ---------------------------------------------------------------- main
def main() -> None:
    parser = argparse.ArgumentParser(description="P12 平台 Worker 正式验收（三条业务链）")
    parser.add_argument("--mark", default=None, help="复用上一轮 MARK（默认 AI_AUTO_TEST_AREDESIGN_P12_+6 位）")
    parser.add_argument("--timeout", type=int, default=5400)
    parser.add_argument("--no-submit", action="store_true", help="只建/更新用例与草稿任务（默认行为）")
    parser.add_argument("--create-task", action="store_true", help="建一个草稿任务（仍不提交）")
    parser.add_argument("--submit", action="store_true", help="提交并轮询（先确认环境池 FREE）")
    parser.add_argument("--submit-task", type=int, default=None, help="提交一个已建好的任务")
    parser.add_argument("--task-id", type=int, default=None, help="已有任务：只轮询 + 汇总证据")
    args = parser.parse_args()

    env = resolve_env()
    print("env", json.dumps(env, ensure_ascii=False))

    if args.task_id:
        task_id = args.task_id
        mark = args.mark or mark_of_p12_task(task_id)
        frozen = p8.verify_frozen(task_id)
        p8.poll_task(task_id, args.timeout)
        elements = ensure_elements(ensure_pages())
        builders = build_all(mark, elements, env)
        case_ids = {str(b.get("caseNo")): b.get("caseId") for b in frozen["cases"]}
        payload = assemble(task_id, mark, frozen, builders, case_ids)
        path = write_evidence(task_id, payload)
        p8.print_report(payload, path)
        return

    if args.submit_task:
        p8.ensure_env_free()
        p8.do_submit(args.submit_task)
        frozen = p8.verify_frozen(args.submit_task)
        if frozen["problems"]:
            raise SystemExit("冻结快照自检失败：" + "；".join(frozen["problems"]))
        p8.poll_task(args.submit_task, args.timeout)
        mark = args.mark or mark_of_p12_task(args.submit_task)
        elements = ensure_elements(ensure_pages())
        builders = build_all(mark, elements, env)
        case_ids = {str(b.get("caseNo")): b.get("caseId") for b in frozen["cases"]}
        payload = assemble(args.submit_task, mark, frozen, builders, case_ids)
        path = write_evidence(args.submit_task, payload)
        p8.print_report(payload, path)
        return

    mark = args.mark or (MARK_PREFIX + f"{secrets.randbelow(10 ** 6):06d}")
    creds = p8.resolve_credentials(ALIASES)
    p8.ensure_identities(creds)
    pages = ensure_pages()
    elements = ensure_elements(pages)
    print("pages", len(pages), "elements", len(elements), "identities", len(creds))

    case_ids = ensure_cases()
    builders = build_all(mark, elements, env)
    preflight = preflight_all(case_ids, builders)
    for key, builder in builders.items():
        print(f"case {key} id={case_ids[key]} steps={len(builder.steps)} "
              f"keywords={json.dumps(preflight[key]['keywordCounts'], ensure_ascii=False)}")
    print("mark", mark)

    task_id = create_task([case_ids[spec["key"]] for spec in CASES])
    EVIDENCE.mkdir(parents=True, exist_ok=True)
    summary_path = EVIDENCE / f"worker-p12-task{task_id}-preflight.json"
    summary_path.write_text(json.dumps({"mark": mark, "env": env, "caseIds": case_ids,
                                        "preflight": preflight}, ensure_ascii=False,
                                       indent=2, default=str), encoding="utf-8")
    print("task", task_id, "case_ids", list(case_ids.values()), "(已建，未提交；冻结发生在 submit)")
    print("preflight-evidence", str(summary_path))
    if not (args.submit or args.create_task):
        print("已建/更新用例与草稿任务（未提交）：要跑请加 --submit")
        return
    if not args.submit:
        return

    p8.ensure_env_free()
    p8.do_submit(task_id)
    frozen = p8.verify_frozen(task_id)
    print("frozen", json.dumps({k: frozen[k] for k in ("taskId", "problems")}, ensure_ascii=False))
    if frozen["problems"]:
        raise SystemExit("冻结快照自检失败：" + "；".join(frozen["problems"]))
    p8.poll_task(task_id, args.timeout)
    payload = assemble(task_id, mark, frozen, builders, case_ids)
    path = write_evidence(task_id, payload)
    p8.print_report(payload, path)


if __name__ == "__main__":
    main()
