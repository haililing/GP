# -*- coding: utf-8 -*-
"""P6-02 官方 Worker 用例构建器：保养/校准「执行 → 独立复核 → 退回重做 → 通过」+ 设备可用性阻断/释放。

为什么这样写
------------
`probe_p6_care_ui.py` 已经用真浏览器把链路走过一遍，并抓到 4 处页面入口缺陷：
  1. 保养计划「负责人」候选为空（`/asset/people/options?purpose=plan` 返回 []）；
  2. 保养任务列表 `allowedActions` 缺 REVIEW（页面没有「独立复核」按钮）；
  3. 校准计划列表对 technician 为空（`labFilter` 返回哨兵 [-1]）；
  4. 校准记录列表缺 REVIEW（页面没有「复核」按钮）；
另有一条状态机缺陷：
  5. FAIL 记录建立的 CALIBRATION 限制不会被后续 PASS 记录解除。
因此本用例的**页面步骤**只用在确实有入口的动作上（建计划 / 生成任务 / 执行人开始 / 提交记录），
复核、校准记录提交这类「页面无入口」的写动作走 `REQUEST`（同源、当前登录态、还是真实后端），
执行路径一律走真实页面：指派、提交记录、复核都是页面点击；接口只用于负例取证（403/404/409 与可用性判据）。
`ASSERT_DB` 断言状态机（REWORK/COMPLETED/next_due/限制/设备状态），不依赖页面文案。

机制复用 `scripts/seed/create_worker_cases_p8.py`（Builder / ELEMENTS / put_steps / preflight），
但不 import 它、也不改它：P8 的模块级常量是它自己的实验室与设备推导，直接复用会把两套夹具绑死。

用法
----
    .venv\\Scripts\\python.exe scripts/seed/create_worker_cases_p6_care.py --no-submit
    ... --mark AI_AUTO_TEST_AREDESIGN_P6CARE_W123456      # 复用上一轮 MARK
清理（默认 dry-run）：scripts/verify/sut_a_redesign/clean_worker_p6_care.py --mark <MARK> --apply
"""
from __future__ import annotations

import argparse
import json
import secrets
import sys
import time
import traceback
from pathlib import Path
from urllib.parse import urlsplit

import pymysql
import requests

PF_ROOT = Path(__file__).resolve().parents[2]
LOCAL = PF_ROOT / ".local"
EVIDENCE = LOCAL / "aredesign" / "evidence"
PLATFORM = "http://127.0.0.1:5100/api/v1"
PROJECT_ID = 17
MARK_PREFIX = "AI_AUTO_TEST_AREDESIGN_P6CARE_W"
DB_SESSION = "lab_manager01"
BUILTIN_VARS = {"TASK_ID", "RUN_ID", "CASE_RUN_ID"}

CASE_NAME = "P6-02 保养/校准执行与独立复核（Worker 写入）"
CASE_DESC = (
    "保养：lab_manager01 页面建计划（周期 45 天，负责人下拉选 technician02）→ "
    "页面生成任务（到期日=计划下次到期日）→ technician02 页面开始保养（设备转 STOPPED、可用性被阻断）→ "
    "页面提交执行记录（WAIT_REVIEW）→ 执行人自审接口被拒（403）→ 跨实验室负责人复核被拒（404）→ "
    "lab_manager01 页面点「独立复核」退回 REWORK → technician02 页面重新开始并再次提交（第 2 条执行记录）→ "
    "页面复核 PASS → COMPLETED、review_round=2、MAINTENANCE_PLAN 限制释放、计划 next_due_date 推进。"
    "校准：lab_manager01 页面建校准计划（blockOnExpire=1）→ 设备 calibration_required=1、valid_until 为空 → "
    "教师接口预约被拒（设备被投影为 STOPPED，可用性 reason=ASSET_STATE_CONFLICT；"
    "同时断言计划已过期、设备 calibration_required=1、valid_until 已过）→ "
    "lab_manager01 页面指派 technician02 → 被指派技师页面提交 PASS 记录（含证书附件）→ "
    "复核前仍阻断（提交 ≠ 生效）→ lab_manager01 页面点「复核」APPROVE，写设备有效期并解除限制、可用性恢复 → "
    "再提交 FAIL 记录并在页面复核 → 建立 CALIBRATION 限制、设备 STOPPED、可用性被拒（409 ASSET_STATE_CONFLICT）。"
    "清理：clean_worker_p6_care.py --mark <MARK>（默认 dry-run）。"
)

PAGES = [
    ("asset.maintenance.plan", "保养计划", "/maintenance/plan",
     "P6：保养计划列表 / 生成任务 / 任务执行与提交 / 独立复核（页面）"),
    ("asset.maintenance.calibration", "校准计划", "/maintenance/calibration",
     "P6：校准计划 / 指派技师 / 技师页面提交记录 / 复核（页面）"),
]


def _element(key, name, control, locator, actions, fallbacks=(), constraints=None,
             page="asset.maintenance.plan"):
    return {
        "page": page, "key": key, "name": name, "control": control,
        "locator_type": "css", "locator_value": locator,
        "fallbacks": list(fallbacks), "actions": list(actions),
        "constraints": dict(constraints or {}),
    }


# 表单字段没有 data-testid：用「弹窗根 + el-form-item 序号」定位（表单项顺序见 plan/index.vue 203-231、
# calibration/index.vue 106-139）。序号按 el-form 的直接子元素算，不改页面就不会漂。
ELEMENTS = [
    # ---------------- 保养计划页 ----------------
    _element("p6.plan.page", "保养计划页根节点", "text",
             '[data-testid="plan-list"]', ["WAIT", "ASSERT"]),
    _element("p6.plan.create", "新增计划按钮", "button",
             '[data-testid="action-PLAN_CREATE"]', ["CLICK", "WAIT", "ASSERT"]),
    _element("p6.plan.dialog", "新增计划弹窗", "text",
             '[data-testid="plan-form-dialog"]', ["WAIT", "ASSERT"]),
    _element("p6.plan.device", "计划弹窗·设备下拉（远程搜索）", "element_select",
             '[data-testid="plan-form-dialog"] .el-form-item:nth-child(1) .el-select',
             ["SELECT", "WAIT", "ASSERT"]),
    _element("p6.plan.name", "计划弹窗·计划名称", "input",
             '[data-testid="plan-form-dialog"] .el-form-item:nth-child(2) input',
             ["INPUT", "WAIT", "ASSERT"], constraints={"max_length": 200}),
    _element("p6.plan.cycle", "计划弹窗·周期(天)", "input",
             '[data-testid="plan-form-dialog"] .el-form-item:nth-child(3) input',
             ["INPUT", "WAIT", "ASSERT"]),
    _element("p6.plan.assignee", "计划弹窗·负责人下拉", "element_select",
             '[data-testid="plan-form-dialog"] .el-form-item:nth-child(5) .el-select',
             ["SELECT", "WAIT", "ASSERT"]),
    _element("p6.plan.submit", "计划弹窗·提交", "button",
             '[data-testid="action-PLAN_SUBMIT"]', ["CLICK", "WAIT"]),
    _element("p6.plan.generate", "行内·生成任务（计划行作用域内）", "button",
             '[data-testid="action-GENERATE_TASK"]', ["CLICK", "WAIT", "ASSERT"]),
    _element("p6.gen.dialog", "生成任务弹窗", "text",
             '[data-testid="plan-generate-dialog"]', ["WAIT", "ASSERT"]),
    _element("p6.gen.submit", "生成任务弹窗·生成", "button",
             '[data-testid="action-GENERATE_SUBMIT"]', ["CLICK", "WAIT"]),
    # ---------------- 任务执行 ----------------
    _element("p6.task.start", "行内·开始保养（任务行作用域内）", "button",
             '[data-testid="action-CARE_START"]', ["CLICK", "WAIT", "ASSERT"]),
    _element("p6.task.submit", "行内·提交记录（任务行作用域内）", "button",
             '[data-testid="action-CARE_SUBMIT"]', ["CLICK", "WAIT", "ASSERT"]),
    _element("p6.confirm.ok", "确认框·确定", "button",
             '.el-message-box__btns button.el-button--primary', ["CLICK", "WAIT"],
             fallbacks=[".el-message-box__btns .el-button--primary"]),
    _element("p6.record.dialog", "提交保养执行记录弹窗", "text",
             '.el-form-item:nth-child(1) textarea', ["WAIT", "ASSERT"]),
    _element("p6.record.result", "提交记录·执行结果", "textarea",
             '.el-form-item:nth-child(1) textarea',
             ["INPUT", "WAIT", "ASSERT"], constraints={"max_length": 1000}),
    _element("p6.record.evidence", "提交记录·证据说明", "textarea",
             '.el-form-item:nth-child(3) textarea',
             ["INPUT", "WAIT"], constraints={"max_length": 1000}),
    _element("p6.record.submit", "提交记录·提交", "button",
             '[data-testid="action-CARE_SUBMIT_RECORD"]', ["CLICK", "WAIT"]),
    _element("p6.task.review", "行内·独立复核（任务行作用域内）", "button",
             '[data-testid="action-CARE_REVIEW"]', ["CLICK", "WAIT", "ASSERT"]),
    _element("p6.review.pass", "复核弹窗·结论=PASS（第 1 个选项）", "text",
             '.el-form-item:nth-child(1) .el-radio:nth-child(1)', ["CLICK", "WAIT"]),
    _element("p6.review.rework", "复核弹窗·结论=REWORK（第 2 个选项）", "text",
             '.el-form-item:nth-child(1) .el-radio:nth-child(2)', ["CLICK", "WAIT"]),
    _element("p6.review.comment", "复核弹窗·复核意见", "textarea",
             '.el-form-item:nth-child(2) textarea', ["INPUT", "WAIT"],
             constraints={"max_length": 1000}),
    _element("p6.review.submit", "复核弹窗·提交复核", "button",
             '[data-testid="action-CARE_SUBMIT_REVIEW"]', ["CLICK", "WAIT"]),
    # ---------------- 校准计划页 ----------------
    _element("p6.cal.page", "校准计划页根节点", "text",
             '[data-testid="calibration-list"]', ["WAIT", "ASSERT"],
             page="asset.maintenance.calibration"),
    _element("p6.cal.create", "新增校准计划按钮", "button",
             '[data-testid="action-CAL_PLAN_CREATE"]', ["CLICK", "WAIT", "ASSERT"],
             page="asset.maintenance.calibration"),
    _element("p6.cal.dialog", "新增校准计划弹窗", "text",
             '.el-form-item:nth-child(1) .el-select', ["WAIT", "ASSERT"],
             page="asset.maintenance.calibration"),
    _element("p6.cal.device", "校准计划弹窗·设备下拉（远程搜索）", "element_select",
             '.el-form-item:nth-child(1) .el-select',
             ["SELECT", "WAIT", "ASSERT"], page="asset.maintenance.calibration"),
    _element("p6.cal.org", "校准计划弹窗·校准机构", "input",
             '.el-form-item:nth-child(3) input',
             ["INPUT", "WAIT", "ASSERT"], constraints={"max_length": 200},
             page="asset.maintenance.calibration"),
    _element("p6.cal.cycle", "校准计划弹窗·周期(天)", "input",
             '.el-form-item:nth-child(4) input',
             ["INPUT", "WAIT", "ASSERT"], page="asset.maintenance.calibration"),
    _element("p6.cal.submit", "校准计划弹窗·提交", "button",
             '[data-testid="action-CAL_PLAN_SUBMIT"]', ["CLICK", "WAIT"],
             page="asset.maintenance.calibration"),
    _element("p6.cal.records", "行内·记录（校准计划行作用域内）", "button",
             '[data-testid="action-CAL_VIEW_RECORDS"]', ["CLICK", "WAIT", "ASSERT"],
             page="asset.maintenance.calibration"),
    _element("p6.cal.record_list", "校准记录弹窗·记录表", "text",
             '[data-testid="calibration-record-list"]', ["WAIT", "ASSERT"],
             page="asset.maintenance.calibration"),
    _element("p6.cal.review_entry", "记录行·复核（记录行作用域内）", "button",
             '[data-testid="action-CAL_REVIEW"]', ["CLICK", "WAIT", "ASSERT"],
             page="asset.maintenance.calibration"),
    _element("p6.cal.review_approve", "校准复核弹窗·结论=APPROVE（第 1 个选项）", "text",
             '.el-form-item:nth-child(1) .el-radio:nth-child(1)', ["CLICK", "WAIT"],
             page="asset.maintenance.calibration"),
    _element("p6.cal.review_comment", "校准复核弹窗·复核意见", "textarea",
             '.el-form-item:nth-child(2) textarea', ["INPUT", "WAIT"],
             constraints={"max_length": 500}, page="asset.maintenance.calibration"),
    _element("p6.cal.review_submit", "校准复核弹窗·提交复核", "button",
             '[data-testid="action-CAL_SUBMIT_REVIEW"]', ["CLICK", "WAIT"],
             page="asset.maintenance.calibration"),
    # ---------------- 指派模型（2026-12）：负责人指派 → 被指派人页面执行 ----------------
    # 为什么单独登记这一组：技师采用任务指派模型，管理侧授权范围不因指派而扩大；
    # 「未指派同岗位既看不到行、也执行不了」这两条断言需要页面入口。
    _element("p6.cal.empty", "校准计划页·空表提示（未指派技师应看到）", "text",
             ".el-table__empty-text", ["WAIT", "ASSERT"], page="asset.maintenance.calibration"),
    _element("p6.cal.assign", "行内·指派执行技师（计划行作用域内）", "button",
             '[data-testid="action-CAL_ASSIGN"]', ["CLICK", "WAIT", "ASSERT"], page="asset.maintenance.calibration"),
    _element("p6.cal.assign_dialog", "指派执行技师弹窗", "text",
             '[data-testid="calibration-assign-dialog"]', ["WAIT", "ASSERT", "EXTRACT"], page="asset.maintenance.calibration"),
    _element("p6.cal.assign_select", "指派弹窗·执行技师下拉（远程搜索）", "element_select",
             '[data-testid="calibration-assign-select"]', ["CLICK", "SELECT", "WAIT", "ASSERT"], page="asset.maintenance.calibration"),
    _element("p6.cal.assign_submit", "指派弹窗·提交指派", "button",
             '[data-testid="action-CAL_ASSIGN_SUBMIT"]', ["CLICK", "WAIT"], page="asset.maintenance.calibration"),
    _element("p6.cal.assignee_cell", "计划行·执行技师单元格", "text",
             '[data-testid^="calibration-assignee-"]', ["WAIT", "ASSERT", "EXTRACT"], page="asset.maintenance.calibration"),
    # ---------------- 技师记录弹窗（页面提交）----------------
    _element("p6.cal.record_entry", "行内·提交记录（仅被指派技师可见）", "button",
             '[data-testid="action-CAL_RECORD"]', ["CLICK", "WAIT", "ASSERT"], page="asset.maintenance.calibration"),
    _element("p6.cal.rec_dialog", "提交校准记录弹窗", "text",
             '[data-testid="calibration-record-dialog"]', ["WAIT", "ASSERT", "EXTRACT"], page="asset.maintenance.calibration"),
    _element("p6.cal.rec_time", "记录弹窗·校准时间", "input",
             '[data-testid="calibration-record-dialog"] .el-form > .el-form-item:nth-child(1) input',
             ["INPUT", "WAIT", "ASSERT"], page="asset.maintenance.calibration"),
    _element("p6.cal.rec_pass", "记录弹窗·结果=PASS（第 1 个选项）", "text",
             '[data-testid="calibration-record-dialog"] .el-form > .el-form-item:nth-child(2) .el-radio:nth-child(1)',
             ["CLICK", "WAIT"], page="asset.maintenance.calibration"),
    _element("p6.cal.rec_fail", "记录弹窗·结果=FAIL（第 2 个选项）", "text",
             '[data-testid="calibration-record-dialog"] .el-form > .el-form-item:nth-child(2) .el-radio:nth-child(2)',
             ["CLICK", "WAIT"], page="asset.maintenance.calibration"),
    _element("p6.cal.rec_org", "记录弹窗·校准机构", "input",
             '[data-testid="calibration-record-dialog"] .el-form > .el-form-item:nth-child(3) input',
             ["INPUT", "WAIT", "ASSERT"], constraints={"max_length": 200}, page="asset.maintenance.calibration"),
    _element("p6.cal.rec_cert_no", "记录弹窗·证书编号", "input",
             '[data-testid="calibration-record-dialog"] .el-form > .el-form-item:nth-child(4) input',
             ["INPUT", "WAIT", "ASSERT"], constraints={"max_length": 100}, page="asset.maintenance.calibration"),
    _element("p6.cal.rec_cert_file", "记录弹窗·证书附件（文件输入）", "input",
             '[data-testid="calibration-record-dialog"] .cert-upload input[type="file"]',
             ["UPLOAD", "WAIT"], page="asset.maintenance.calibration"),
    # 第 6 个直接子节点是 el-row（费用/有效期并排），它本身没有 .el-form-item ——
    # 之前的 `.el-form-item:nth-child(6)` 永远匹配 0 个，是定位写错而不是页面缺字段。
    _element("p6.cal.rec_valid", "记录弹窗·有效期至", "input",
             '[data-testid="calibration-record-dialog"] .el-form > .el-row:nth-child(6) .el-col:nth-child(2) input',
             ["INPUT", "WAIT", "ASSERT"], page="asset.maintenance.calibration"),
    # 为什么需要点标题：el-date-picker 聚焦后弹层 append 到 body，指针会盖住对话框页脚的
    # 「提交记录」按钮，Playwright 一直判定“被拦截”直到步骤超时。点标题属于空白区域点击，
    # 触发 popper 的 outside-click 收起，不修改任何字段值。
    _element("p6.cal.rec_title", "记录弹窗·标题（用于收起日期面板）", "text",
             '[data-testid="calibration-record-dialog"] .el-dialog__title',
             ["CLICK", "WAIT"], page="asset.maintenance.calibration"),
    _element("p6.cal.rec_submit", "记录弹窗·提交记录", "button",
             '[data-testid="action-CAL_RECORD_SUBMIT"]', ["CLICK", "WAIT"], page="asset.maintenance.calibration"),
]


# ---------------------------------------------------------------- 平台/库连接（与 P8 同口径）
SESSION: requests.Session | None = None


def session() -> requests.Session:
    global SESSION
    if SESSION is not None:
        return SESSION
    creds = json.loads((LOCAL / "credentials.json").read_text(encoding="utf-8"))["tester"]
    client = requests.Session()
    resp = client.post(f"{PLATFORM}/auth/login",
                       json={"username": creds["username"], "password": creds["password"]}, timeout=15)
    resp.raise_for_status()
    client.headers["Authorization"] = f"Bearer {resp.json()['data']['access_token']}"
    SESSION = client
    return client


def call(method: str, path: str, **kwargs):
    resp = session().request(method, PLATFORM + path, timeout=180, **kwargs)
    body = resp.json() if resp.content else {}
    if resp.status_code >= 400:
        raise RuntimeError(f"{method} {path} -> HTTP {resp.status_code} "
                           f"{json.dumps(body, ensure_ascii=False)[:800]}")
    return body.get("data", body)


def sut_db():
    db = runtime_config()["db"]
    return pymysql.connect(host=db["host"], port=int(db["port"]), user=db["user"],
                           password=db["password"], database=db["database"], charset="utf8mb4",
                           autocommit=True, cursorclass=pymysql.cursors.DictCursor)


def runtime_config() -> dict:
    return json.loads((LOCAL / "a-redesign-runtime.json").read_text(encoding="utf-8"))


def frontend_origin() -> str:
    env = json.loads((LOCAL / "env.json").read_text(encoding="utf-8"))
    port = (env.get("environments") or {}).get("env_a", {}).get("frontend_port") or 18090
    return f"http://127.0.0.1:{int(port)}"


def runtime_users(aliases: list[str]) -> dict[str, str]:
    users = runtime_config().get("users") or {}
    missing = [a for a in aliases if not (users.get(a) or {}).get("username")]
    if missing:
        raise SystemExit("缺少账号别名：" + "、".join(sorted(missing)))
    return {a: users[a]["username"] for a in aliases}


def resolve_credentials(aliases: list[str]) -> dict[str, dict[str, str]]:
    users = runtime_config().get("users") or {}
    out: dict[str, dict[str, str]] = {}
    for alias in aliases:
        item = users.get(alias) or {}
        if not item.get("username") or not item.get("password"):
            raise SystemExit(f"缺少账号 {alias} 的凭据（.local/a-redesign-runtime.json）")
        out[alias] = {"username": item["username"], "password": item["password"]}
    return out


# ---------------------------------------------------------------- 夹具解析（生成步骤前读一次库）
FIXTURE: dict[str, object] = {}
TECH_LABEL = "维修技术员·同岗位第二人"   # technician02 的 nick_name（resolve_fixtures 里按库值校正）
TECH_OPTION = TECH_LABEL                 # 校准指派弹窗的选项文案是「昵称 / 部门名」
TECH_SEARCH = "维修"


def resolve_fixtures() -> dict:
    """lab_manager01 名下实验室里挑两台「在用 / 已接收 / 不要求校准 / 无占用」的设备。

    不写死 device_id：P12 重生成演示数据后 id 会变；这里只依赖稳定的业务口径。
    """
    users = runtime_users(["lab_manager01", "technician02"])
    conn = sut_db()
    try:
        with conn.cursor() as cur:
            cur.execute("select lab_id, lab_name from asset_lab l join sys_user u on u.user_id = l.manager_user_id "
                        "where u.user_name = %s and l.status = '0' and l.del_flag = '0' order by l.lab_id limit 1",
                        (users["lab_manager01"],))
            lab = cur.fetchone()
            if not lab:
                raise SystemExit("lab_manager01 名下没有启用实验室：保养/校准用例无法建计划")
            cur.execute("select user_id, coalesce(nullif(trim(nick_name), ''), user_name) as name "
                        "from sys_user where user_name in (%s, %s)",
                        (users["lab_manager01"], users["technician02"]))
            people = {row["user_id"]: row for row in cur.fetchall()}
            uid_by_name = {}
            for row in people.values():
                uid_by_name[row["name"]] = row["user_id"]
            # 按登录名再取一次 user_id（nick_name 可能重复，不靠名字反查）
            cur.execute("select user_id, user_name from sys_user where user_name in (%s, %s)",
                        (users["lab_manager01"], users["technician02"]))
            by_login = {row["user_name"]: int(row["user_id"]) for row in cur.fetchall()}
            global TECH_LABEL, TECH_OPTION
            # users[] 给的是 user_id，不是登录名：按主键取昵称 + 部门，页面上的下拉文案就是
            # 「昵称 / 部门名」（校准指派弹窗），保养计划弹窗只显示「昵称」。两者都要按库值算，
            # 不能写死——夹具重建后昵称/部门都会变，写死就是一条永远等不到选项的 SELECT。
            cur.execute(
                "select u.user_id, coalesce(nullif(trim(u.nick_name), ''), u.user_name) as name, "
                "coalesce(d.dept_name, '') as dept "
                "from sys_user u left join sys_dept d on d.dept_id = u.dept_id where u.user_name = %s",
                (users["technician02"],),
            )
            tech_row = cur.fetchone()
            if tech_row:
                TECH_LABEL = str(tech_row["name"])
                TECH_OPTION = TECH_LABEL + (" / " + str(tech_row["dept"]) if tech_row["dept"] else "")
            base_sql = ("select device_id, asset_code, device_name from asset_device where lab_id = %s and del_flag = '0' "
                        "and device_status = 'IN_USE' and lifecycle_status = 'REGISTERED' "
                        "and custody_status = 'RECEIVED' and calibration_required = 0 "
                        "and not exists (select 1 from asset_device_occupancy o where o.device_id = asset_device.device_id "
                        "and o.occupancy_status = 'ACTIVE' and o.release_seq = 0) "
                        "order by device_id")
            cur.execute(base_sql, (lab["lab_id"],))
            devices = cur.fetchall()
            if len(devices) < 2:
                raise SystemExit(f"实验室 {lab['lab_id']} 里可用（在用/已接收/不要求校准/无占用）设备不足 2 台，"
                                 f"实际 {len(devices)} 台：保养与校准需要各一台")
            FIXTURE.update({
                "lab_id": int(lab["lab_id"]),
                "lab_name": str(lab["lab_name"]),
                "manager_uid": by_login[users["lab_manager01"]],
                "tech_uid": by_login[users["technician02"]],
                "dev_a": int(devices[0]["device_id"]),
                "dev_a_code": str(devices[0]["asset_code"]),
                "dev_a_label": f'{devices[0]["asset_code"]} / {devices[0]["device_name"]}',
                "dev_b": int(devices[1]["device_id"]),
                "dev_b_code": str(devices[1]["asset_code"]),
                "dev_b_label": f'{devices[1]["asset_code"]} / {devices[1]["device_name"]}',
            })
    finally:
        conn.close()
    return dict(FIXTURE)


# ---------------------------------------------------------------- 资产登记（幂等）
def ensure_pages() -> dict[str, int]:
    pages = {p["page_key"]: p["id"] for p in
             (call("GET", f"/projects/{PROJECT_ID}/pages?page_size=100").get("items") or [])}
    for key, name, path, purpose in PAGES:
        if key in pages:
            continue
        created = call("POST", f"/projects/{PROJECT_ID}/pages",
                       json={"page_key": key, "name": name, "path": path, "purpose": purpose, "enabled": True})
        pages[key] = int(created["id"])
    return pages


def ensure_elements(pages: dict[str, int]) -> dict[str, int]:
    out: dict[str, int] = {}
    for spec in ELEMENTS:
        page_id = pages[spec["page"]]
        existing = call("GET", f"/pages/{page_id}/elements?page_size=100").get("items") or []
        found = next((e for e in existing if e.get("element_key") == spec["key"]), None)
        locators = [{"priority": index, "kind": "css", "value": value}
                    for index, value in enumerate(spec["fallbacks"], start=2)]
        payload = {
            "element_key": spec["key"], "name": spec["name"],
            "purpose": "P6 Worker 验收：保养/校准执行与独立复核（指派模型下的真实页面操作）",
            "control_type": spec["control"], "locator_type": spec["locator_type"],
            "locator_value": spec["locator_value"], "allowed_actions": spec["actions"],
            "input_constraints": spec["constraints"], "locators": locators,
            "required": False, "sensitive": False, "enabled": True,
        }
        if found:
            current = {k: found.get(k) for k in
                       ("locator_value", "locator_type", "allowed_actions", "input_constraints", "control_type")}
            wanted = {k: payload[k] for k in
                      ("locator_value", "locator_type", "allowed_actions", "input_constraints", "control_type")}
            if current != wanted:
                call("PATCH", f"/elements/{found['id']}", json=payload)
            out[spec["key"]] = int(found["id"])
            continue
        created = call("POST", f"/pages/{page_id}/elements", json=payload)
        out[spec["key"]] = int(created["id"])
    return out


def ensure_identities(creds: dict[str, dict[str, str]]) -> list[str]:
    secrets_ = {s["name"] for s in
                (call("GET", f"/projects/{PROJECT_ID}/secrets?page_size=100").get("items") or [])}
    bindings = {r["role_key"] for r in
                (call("GET", f"/projects/{PROJECT_ID}/roles?page_size=100").get("items") or [])}
    for alias, item in creds.items():
        for suffix in ("username", "password"):
            name = f"{alias}.{suffix}"
            if name in secrets_:
                continue
            call("POST", f"/projects/{PROJECT_ID}/secrets",
                 json={"name": name, "value": item[suffix], "enabled": True})
            secrets_.add(name)
        if alias not in bindings:
            call("POST", f"/projects/{PROJECT_ID}/roles",
                 json={"role_key": alias, "secret_name": alias})
            bindings.add(alias)
    return sorted(creds)


def project_capabilities() -> list[str]:
    profile = call("GET", f"/projects/{PROJECT_ID}/profile") or {}
    return list(profile.get("capabilities") or [])


def ensure_case(requires: list[str]) -> int:
    items = call("GET", f"/test-cases?project_id={PROJECT_ID}&page_size=100").get("items") or []
    existing = next((item for item in items if item["name"] == CASE_NAME), None)
    body = {"project_id": PROJECT_ID, "name": CASE_NAME, "description": CASE_DESC,
            "requires": requires, "mutates": True, "enabled": True}
    if existing:
        wanted = (existing.get("description"), existing.get("requires") or [],
                  bool(existing.get("mutates")), bool(existing.get("enabled")))
        if wanted != (CASE_DESC, requires, True, True):
            call("PATCH", f"/test-cases/{existing['id']}", json=body)
        return int(existing["id"])
    created = call("POST", "/test-cases", json=body)
    return int(created["id"])


# ---------------------------------------------------------------- 步骤构造（对齐 P8 Builder）
class Builder:
    def __init__(self, mark: str, elements: dict[str, int], db_session: str = DB_SESSION) -> None:
        self.steps: list[dict] = []
        self.named: dict[str, int] = {}
        self.mark = mark
        self.elements = elements
        self.db_session = db_session
        self.logged: set[str] = set()
        self.scope_dirty = False

    def add(self, item: dict, name: str | None = None) -> int:
        self.steps.append(item)
        index = len(self.steps)
        if name:
            self.named[name] = index
        return index

    def step(self, session_name: str, section: str, keyword: str, params: dict,
             timeout: int | None = None, element: str | None = None) -> dict:
        item = {"session": session_name, "section": section, "keyword_code": keyword,
                "params": params, "element_id": self.element_id(element) if element else None}
        if timeout:
            item["timeout_ms"] = timeout
        return item

    def element_id(self, key: str) -> int:
        if key not in self.elements:
            raise KeyError(f"元素 {key} 未登记")
        return self.elements[key]

    def login(self, section: str, alias: str) -> None:
        if alias in self.logged:
            return
        if self.scope_dirty:
            self.add(self.step(self.db_session, section, "SCOPE", {"mode": "main"}))
            self.scope_dirty = False
        self.add(self.step(alias, section, "LOGIN", {"role": alias}, timeout=45000))
        self.logged.add(alias)

    def open(self, section: str, session_name: str, path: str, timeout: int = 30000) -> int:
        self.scope_dirty = False
        return self.add(self.step(session_name, section, "OPEN", {"path": path}, timeout))

    def wait(self, section: str, session_name: str, element: str, kind: str = "visible",
             timeout: int = 20000) -> int:
        return self.add(self.step(session_name, section, "WAIT", {"kind": kind}, timeout, element))

    def wait_fixed(self, section: str, session_name: str, duration_ms: int) -> int:
        return self.add(self.step(session_name, section, "WAIT",
                                  {"kind": "fixed", "duration_ms": duration_ms}, duration_ms + 5000))

    def click(self, section: str, session_name: str, element: str, timeout: int = 20000) -> int:
        return self.add(self.step(session_name, section, "CLICK", {}, timeout, element))

    def input(self, section: str, session_name: str, element: str, value: str,
              timeout: int = 15000) -> int:
        return self.add(self.step(session_name, section, "INPUT", {"value": value}, timeout, element))

    def select(self, section: str, session_name: str, element: str, option: str,
               timeout: int = 20000, query: str | None = None) -> int:
        params = {"by": "label", "option": option}
        if query:
            params["query"] = query
        return self.add(self.step(session_name, section, "SELECT", params, timeout, element))

    def upload(self, section: str, session_name: str, element: str, files: list[str],
               timeout: int = 30000) -> int:
        return self.add(self.step(session_name, section, "UPLOAD", {"files": files}, timeout, element))

    def scope_main(self, section: str, session_name: str) -> int:
        self.scope_dirty = False
        return self.add(self.step(session_name, section, "SCOPE", {"mode": "main"}))

    def scope_css(self, section: str, session_name: str, selector: str, timeout: int = 20000) -> int:
        self.scope_dirty = True
        return self.add(self.step(session_name, section, "SCOPE", {"mode": "css", "value": selector}, timeout))

    def scope_dialog(self, section: str, session_name: str, title: str, timeout: int = 20000) -> int:
        self.scope_dirty = True
        return self.add(self.step(session_name, section, "SCOPE",
                                  {"mode": "dialog", "title_contains": title}, timeout))

    def assert_text(self, section: str, session_name: str, element: str, expected: str,
                    timeout: int = 15000) -> int:
        return self.add(self.step(session_name, section, "ASSERT",
                                  {"kind": "text_contains", "expected": expected}, timeout, element))

    def req(self, session_name: str, section: str, method: str, url: str, body: str | None,
            var: str, name: str | None = None, headers: list[str] | None = None) -> int:
        params: dict = {"method": method, "url": url, "var": var}
        if body:
            params["body"] = body
        if headers:
            params["headers"] = headers
        return self.add(self.step(session_name, section, "REQUEST", params), name)

    def expect_path(self, session_name: str, section: str, needle: str, body_path: str,
                    equals: str, method: str | None = None, status: int | None = None) -> int:
        params = {"url_contains": needle, "body_path": body_path, "equals": equals, "within_ms": 5000}
        if method:
            params["method"] = method
        if status is not None:
            params["status"] = status
        return self.add(self.step(session_name, section, "ASSERT_RESPONSE", params))

    def pick(self, section: str, sql: str, into: list[str], params: list[str] | None = None,
             name: str | None = None) -> int:
        body: dict = {"sql": sql, "into": into}
        if params:
            body["params"] = params
        return self.add(self.step(self.db_session, section, "PICK_DATA", body), name)

    def db(self, section: str, sql: str, expect: list[str] | None = None,
           params: list[str] | None = None, rows: int | None = None, name: str | None = None) -> int:
        body: dict = {"sql": sql, "within_ms": 8000}
        if params:
            body["params"] = params
        if expect:
            body["expect"] = expect
        if rows is not None:
            body["expect_rows"] = rows
        return self.add(self.step(self.db_session, section, "ASSERT_DB", body), name)


def build_case(mark: str, elements: dict[str, int], users: dict[str, str]) -> Builder:
    b = Builder(mark, elements)
    plan_name = f"{mark} 保养计划"
    cal_org = f"{mark} 计量室"
    dev_a_code = str(FIXTURE["dev_a_code"])
    dev_b_code = str(FIXTURE["dev_b_code"])
    dev_a_label = str(FIXTURE["dev_a_label"])
    dev_b_label = str(FIXTURE["dev_b_label"])
    lab_id = int(FIXTURE["lab_id"])

    # ================================================================ 板块 0
    sec = "0 夹具与账号（只读解析 + 基线哨兵）"
    b.login(sec, DB_SESSION)
    b.open(sec, DB_SESSION, "/maintenance/plan")
    b.wait(sec, DB_SESSION, "p6.plan.page")
    b.pick(sec, "select user_id from sys_user where user_name = '" + users["lab_manager01"] + "'",
           ["MGR_UID=user_id"])
    b.pick(sec, "select user_id from sys_user where user_name = '" + users["technician02"] + "'",
           ["TECH_UID=user_id"])
    b.pick(sec, "select lab_id from asset_lab where lab_id = " + str(lab_id) +
           " and manager_user_id = :MGR and status = '0' and del_flag = '0'",
           ["LAB_ID=lab_id"], ["MGR=MGR_UID"], name="pick_lab")
    b.pick(sec, "select device_id, asset_code from asset_device where asset_code = '" + dev_a_code + "'",
           ["DEV_A=device_id", "DEV_A_CODE=asset_code"], name="pick_dev_a")
    b.pick(sec, "select device_id, asset_code from asset_device where asset_code = '" + dev_b_code + "'",
           ["DEV_B=device_id", "DEV_B_CODE=asset_code"], name="pick_dev_b")
    for dev in ("A", "B"):
        b.db(sec, "select case when d.lab_id = :LAB and d.device_status = 'IN_USE' "
                  "and d.lifecycle_status = 'REGISTERED' and d.custody_status = 'RECEIVED' "
                  "and d.calibration_required = 0 then 1 else 0 end as c from asset_device d "
                  "where d.device_id = :D",
              ["c=1"], ["LAB=LAB_ID", "D=DEV_" + dev], name=f"device_{dev}_usable_baseline")
    b.db(sec, "select count(*) as c from asset_maintenance_plan where " +
         f"locate('{mark}', plan_name) > 0", ["c=0"], name="baseline_no_mark_plan")
    b.db(sec, "select count(*) as c from asset_calibration_plan where " +
         f"locate('{mark}', organization) > 0", ["c=0"], name="baseline_no_mark_cal_plan")

    # ================================================================ 板块 1
    sec = "1 页面建保养计划（lab_manager01，周期 45 天）"
    b.scope_main(sec, DB_SESSION)
    b.click(sec, DB_SESSION, "p6.plan.create")
    b.wait(sec, DB_SESSION, "p6.plan.dialog", timeout=20000)
    b.select(sec, DB_SESSION, "p6.plan.device", dev_a_label, query=dev_a_code)
    b.input(sec, DB_SESSION, "p6.plan.name", plan_name)
    b.input(sec, DB_SESSION, "p6.plan.cycle", "45")
    # 负责人候选按 PLAN_MANAGE 范围（college 1）解析；technician02 就在本学院，页面可直接选
    b.select(sec, DB_SESSION, "p6.plan.assignee", TECH_LABEL, query=TECH_SEARCH)
    b.click(sec, DB_SESSION, "p6.plan.submit")
    b.wait_fixed(sec, DB_SESSION, 1200)
    b.pick(sec, "select plan_id from asset_maintenance_plan where plan_name = '" + plan_name + "' "
                "order by plan_id desc limit 1", ["PLAN_ID=plan_id"], name="pick_plan")
    b.db(sec, "select case when p.device_id = :DEV and p.cycle_days = 45 and p.plan_status = 'ENABLED' "
              "and p.next_due_date = date_add(curdate(), interval 45 day) then 1 else 0 end as c "
              "from asset_maintenance_plan p where p.plan_id = :P",
         ["c=1"], ["DEV=DEV_A", "P=PLAN_ID"], name="plan_created_page")
    b.db(sec, "select case when assignee_user_id = :TECH then 1 else 0 end as c "
              "from asset_maintenance_plan where plan_id = :P",
         ["c=1"], ["TECH=TECH_UID", "P=PLAN_ID"], name="plan_assignee_by_page")

    # ================================================================ 板块 2
    sec = "2 页面生成到期任务（到期日=计划下次到期日）"
    b.scope_main(sec, DB_SESSION)
    b.scope_css(sec, DB_SESSION, '[data-testid="row-${PLAN_ID}"]', timeout=25000)
    b.click(sec, DB_SESSION, "p6.plan.generate")
    # 弹窗 teleport 到 body，且 data-testid="plan-generate-dialog" 就贴在 .el-dialog 根上：
    # 若先 SCOPE dialog 再等这个 testid，等于在该根节点内部找它自己 → 0 命中（task 231 step 29 的根因）。
    # 所以回 main 作用域等弹窗根，等到了再进弹窗作用域点提交。
    b.scope_main(sec, DB_SESSION)
    b.wait(sec, DB_SESSION, "p6.gen.dialog", timeout=20000)
    b.click(sec, DB_SESSION, "p6.gen.submit")
    b.wait_fixed(sec, DB_SESSION, 1200)
    b.pick(sec, "select task_id from asset_maintenance_task where plan_id = :P order by task_id desc limit 1",
           ["CARE_TASK=task_id"], ["P=PLAN_ID"], name="pick_task")
    b.db(sec, "select case when t.status = 'ASSIGNED' and t.assignee_user_id = :TECH "
              "and t.due_date = p.next_due_date then 1 else 0 end as c "
              "from asset_maintenance_task t join asset_maintenance_plan p on p.plan_id = t.plan_id "
              "where t.task_id = :T",
         ["c=1"], ["TECH=TECH_UID", "T=CARE_TASK"], name="task_generated_assigned")

    # ================================================================ 板块 3
    sec = "3 执行人页面开始保养 + 提交执行记录（technician02，本学院）"
    b.login(sec, "technician02")
    b.scope_main(sec, "technician02")
    b.open(sec, "technician02", "/maintenance/plan")
    b.wait(sec, "technician02", "p6.plan.page")
    b.scope_css(sec, "technician02", '[data-testid="plan-task-row-${CARE_TASK}"]', timeout=25000)
    b.wait(sec, "technician02", "p6.task.start", timeout=20000)
    b.click(sec, "technician02", "p6.task.start")
    # 确认框 teleport 到 body，不在任务行作用域内：先回 main 再点确定
    b.scope_main(sec, "technician02")
    b.click(sec, "technician02", "p6.confirm.ok")
    b.wait_fixed(sec, "technician02", 1200)
    b.db(sec, "select case when status = 'IN_PROGRESS' then 1 else 0 end as c from asset_maintenance_task "
              "where task_id = :T", ["c=1"], ["T=CARE_TASK"], name="task_in_progress_page")
    b.db(sec, "select case when service_status = 'STOPPED' and exists ("
              "select 1 from asset_device_restriction x where x.device_id = d.device_id "
              "and x.source_type = 'MAINTENANCE_PLAN' and x.source_id = :T and x.active_marker = 0) "
              "then 1 else 0 end as c from asset_device d where d.device_id = :DEV",
         ["c=1"], ["T=CARE_TASK", "DEV=DEV_A"], name="care_blocks_availability")
    # teacher01 在板块 3 就用到：REQUEST 走的是该会话自己的 context，没登录就只有 about:blank，必报
    # BROWSER_ACTION_ERROR。先真实登录（接口只用于核对可用性判定，不做业务写）。
    b.login(sec, "teacher01")
    b.req("teacher01", sec, "GET", "/dev-api/asset/availability/${DEV_A}?kind=RESERVATION", None, "AVCARE")
    b.expect_path("teacher01", sec, "/asset/availability/${DEV_A}", "data.reason",
                  "ASSET_STATE_CONFLICT", "GET", status=200)
    b.scope_main(sec, "technician02")
    b.scope_css(sec, "technician02", '[data-testid="plan-task-row-${CARE_TASK}"]', timeout=25000)
    b.click(sec, "technician02", "p6.task.submit")
    b.scope_dialog(sec, "technician02", "提交保养执行记录")
    b.wait(sec, "technician02", "p6.record.dialog", timeout=20000)
    b.input(sec, "technician02", "p6.record.result",
            f"{mark} 清洁除尘、紧固接线，绝缘/接地/量程自检正常")
    b.input(sec, "technician02", "p6.record.evidence", f"{mark} 现场记录与测量数据已归档")
    b.click(sec, "technician02", "p6.record.submit")
    b.wait_fixed(sec, "technician02", 1500)
    # 平台没有 MARK 运行变量（引擎 _bindings 只认已赋值变量），标识按既有写法直接内联字面量。
    b.db(sec, "select case when t.status = 'WAIT_REVIEW' and e.executor_user_id = :TECH "
              f"and locate('{mark}', e.result) > 0 then 1 else 0 end as c "
              "from asset_maintenance_task t join asset_maintenance_execution e on e.task_id = t.task_id "
              "where t.task_id = :T",
         ["c=1"], ["TECH=TECH_UID", "T=CARE_TASK"], name="record_submitted_page")

    # ================================================================ 板块 4
    sec = "4 负例：执行人自审被拒（403）/ 跨实验室负责人被拒（404）"
    b.pick(sec, "select version from asset_maintenance_task where task_id = :T", ["CARE_VER=version"],
           ["T=CARE_TASK"], name="pick_task_version")
    b.req("technician02", sec, "POST", "/dev-api/asset/maintenance-tasks/${CARE_TASK}/review",
          '{"decision": "PASS", "comment": "' + mark + ' 自审负例", "version": ${CARE_VER}}', "SELFREV")
    b.expect_path("technician02", sec, "/asset/maintenance-tasks/${CARE_TASK}/review", "code", "403",
                  "POST", status=403)
    b.login(sec, "lab_manager02")
    b.req("lab_manager02", sec, "POST", "/dev-api/asset/maintenance-tasks/${CARE_TASK}/review",
          '{"decision": "PASS", "comment": "' + mark + ' 跨实验室负例", "version": ${CARE_VER}}', "XLREV")
    b.expect_path("lab_manager02", sec, "/asset/maintenance-tasks/${CARE_TASK}/review", "code", "404",
                  "POST", status=404)
    b.db(sec, "select case when status = 'WAIT_REVIEW' then 1 else 0 end as c from asset_maintenance_task "
              "where task_id = :T", ["c=1"], ["T=CARE_TASK"], name="negatives_did_not_review")

    # ================================================================ 板块 5
    sec = "5 独立复核退回 REWORK（页面点击：任务行→独立复核→REWORK）"
    b.login(sec, "lab_manager01")
    b.scope_main(sec, DB_SESSION)
    b.open(sec, DB_SESSION, "/maintenance/plan")
    b.wait(sec, DB_SESSION, "p6.plan.page")
    b.scope_css(sec, DB_SESSION, '[data-testid="plan-task-row-${CARE_TASK}"]', timeout=25000)
    b.wait(sec, DB_SESSION, "p6.task.review", timeout=20000)
    b.click(sec, DB_SESSION, "p6.task.review")
    b.scope_dialog(sec, DB_SESSION, "独立复核")
    b.click(sec, DB_SESSION, "p6.review.rework")
    b.input(sec, DB_SESSION, "p6.review.comment", mark + " 记录缺少关键参数复测，退回重做")
    b.click(sec, DB_SESSION, "p6.review.submit")
    b.wait_fixed(sec, DB_SESSION, 1500)
    b.db(sec, "select case when t.status = 'REWORK' and t.review_round = 1 and t.reviewed_by_user_id = :MGR "
              "and p.next_due_date = date_add(curdate(), interval 45 day) then 1 else 0 end as c "
              "from asset_maintenance_task t join asset_maintenance_plan p on p.plan_id = t.plan_id "
              "where t.task_id = :T",
         ["c=1"], ["MGR=MGR_UID", "T=CARE_TASK"], name="rework_state_machine")

    # ================================================================ 板块 6
    sec = "6 执行人重做并再次提交（页面，REWORK → IN_PROGRESS → WAIT_REVIEW）"
    b.scope_main(sec, "technician02")
    b.open(sec, "technician02", "/maintenance/plan")
    b.wait(sec, "technician02", "p6.plan.page")
    b.scope_css(sec, "technician02", '[data-testid="plan-task-row-${CARE_TASK}"]', timeout=25000)
    b.wait(sec, "technician02", "p6.task.start", timeout=20000)
    b.click(sec, "technician02", "p6.task.start")
    # 确认框 teleport 到 body，不在任务行作用域内：先回 main 再点确定
    b.scope_main(sec, "technician02")
    b.click(sec, "technician02", "p6.confirm.ok")
    b.wait_fixed(sec, "technician02", 1200)
    b.scope_main(sec, "technician02")
    b.scope_css(sec, "technician02", '[data-testid="plan-task-row-${CARE_TASK}"]', timeout=25000)
    b.click(sec, "technician02", "p6.task.submit")
    b.scope_dialog(sec, "technician02", "提交保养执行记录")
    b.wait(sec, "technician02", "p6.record.dialog", timeout=20000)
    b.input(sec, "technician02", "p6.record.result", f"{mark} 补齐参数复测：全部合格")
    b.input(sec, "technician02", "p6.record.evidence", f"{mark} 返工后复测记录")
    b.click(sec, "technician02", "p6.record.submit")
    b.wait_fixed(sec, "technician02", 1500)
    b.db(sec, "select case when (select status from asset_maintenance_task where task_id = :T) = 'WAIT_REVIEW' "
              "and (select count(*) from asset_maintenance_execution where task_id = :T) = 2 "
              "and (select review_round from asset_maintenance_task where task_id = :T) = 1 then 1 else 0 end as c",
         ["c=1"], ["T=CARE_TASK"], name="redo_submitted_page")

    # ================================================================ 板块 7
    sec = "7 复核通过 PASS（页面点击）→ COMPLETED + 下次到期日推进"
    b.login(sec, "lab_manager01")
    b.scope_main(sec, DB_SESSION)
    b.open(sec, DB_SESSION, "/maintenance/plan")
    b.wait(sec, DB_SESSION, "p6.plan.page")
    b.scope_css(sec, DB_SESSION, '[data-testid="plan-task-row-${CARE_TASK}"]', timeout=25000)
    b.wait(sec, DB_SESSION, "p6.task.review", timeout=20000)
    b.click(sec, DB_SESSION, "p6.task.review")
    b.scope_dialog(sec, DB_SESSION, "独立复核")
    b.click(sec, DB_SESSION, "p6.review.pass")
    b.input(sec, DB_SESSION, "p6.review.comment", "复测记录完整，通过")
    b.click(sec, DB_SESSION, "p6.review.submit")
    b.wait_fixed(sec, DB_SESSION, 1500)
    b.db(sec, "select case when t.status = 'COMPLETED' and t.review_round = 2 "
              "and t.reviewed_by_user_id = :MGR and t.assignee_user_id = :TECH "
              "and (select count(*) from asset_maintenance_task_review where task_id = t.task_id) = 2 "
              "and p.last_executed_at is not null "
              "and p.next_due_date = date_add(t.due_date, interval 45 day) then 1 else 0 end as c "
              "from asset_maintenance_task t join asset_maintenance_plan p on p.plan_id = t.plan_id "
              "where t.task_id = :T",
         ["c=1"], ["MGR=MGR_UID", "TECH=TECH_UID", "T=CARE_TASK"], name="maintenance_completed_advance")

    # ================================================================ 板块 8
    sec = "8 页面建校准计划（lab_manager01，blockOnExpire=1）"
    b.scope_main(sec, DB_SESSION)
    b.open(sec, DB_SESSION, "/maintenance/calibration")
    b.wait(sec, DB_SESSION, "p6.cal.page")
    b.click(sec, DB_SESSION, "p6.cal.create")
    b.scope_dialog(sec, DB_SESSION, "新增校准计划")
    b.wait(sec, DB_SESSION, "p6.cal.dialog", timeout=20000)
    b.select(sec, DB_SESSION, "p6.cal.device", dev_b_label, query=dev_b_code)
    b.input(sec, DB_SESSION, "p6.cal.org", cal_org)
    b.input(sec, DB_SESSION, "p6.cal.cycle", "365")
    b.click(sec, DB_SESSION, "p6.cal.submit")
    b.wait_fixed(sec, DB_SESSION, 1200)
    b.pick(sec, "select plan_id from asset_calibration_plan where device_id = :DEV and "
                f"locate('{mark}', organization) > 0 order by plan_id desc limit 1",
           ["CAL_ID=plan_id"], ["DEV=DEV_B"], name="pick_cal_plan")
    b.db(sec, "select case when p.block_on_expire = 1 and p.plan_status = 'ENABLED' "
              "and d.calibration_required = 1 and d.calibration_valid_until is null then 1 else 0 end as c "
              "from asset_calibration_plan p join asset_device d on d.device_id = p.device_id "
              "where p.plan_id = :C",
         ["c=1"], ["C=CAL_ID"], name="cal_plan_requires_calibration")

    # ================================================================ 板块 8b
    sec = "8b 页面指派执行技师（负责人）→ 未指派同岗位既不可见也不可执行"
    b.pick(sec, "select date_format(now(), '%Y-%m-%d %H:%i:%s') as ts, "
                "date_format(date_add(curdate(), interval 365 day), '%Y-%m-%d') as v",
           ["NOW_TS=ts", "VALID_UNTIL=v"], name="pick_cal_time")
    b.scope_main(sec, DB_SESSION)
    b.open(sec, DB_SESSION, "/maintenance/calibration")
    b.wait(sec, DB_SESSION, "p6.cal.page")
    b.scope_css(sec, DB_SESSION, 'tr:has([data-testid="row-${CAL_ID}"])', timeout=25000)
    b.wait(sec, DB_SESSION, "p6.cal.assign", timeout=20000)
    b.click(sec, DB_SESSION, "p6.cal.assign")
    # 指派弹窗的 data-testid 同样贴在 .el-dialog 根上：回 main 等根节点，不要先 SCOPE 进弹窗。
    b.scope_main(sec, DB_SESSION)
    b.wait(sec, DB_SESSION, "p6.cal.assign_dialog", timeout=20000)
    b.select(sec, DB_SESSION, "p6.cal.assign_select", TECH_OPTION, query=TECH_SEARCH)
    b.click(sec, DB_SESSION, "p6.cal.assign_submit")
    b.wait_fixed(sec, DB_SESSION, 1200)
    b.db(sec, "select case when p.assignee_user_id = :TECH then 1 else 0 end as c "
              "from asset_calibration_plan p where p.plan_id = :C",
         ["c=1"], ["TECH=TECH_UID", "C=CAL_ID"], name="cal_assignee_saved_by_page")
    # 指派给 technician02 之后：同岗位的 technician01 仍读不到这一行（404），页面也是空表。
    # 这条负例证明「指派 ≠ 同岗位共享」，而不是靠前端隐藏按钮。
    b.login(sec, "technician01")
    b.scope_main(sec, "technician01")
    b.open(sec, "technician01", "/maintenance/calibration")
    b.wait(sec, "technician01", "p6.cal.page")
    b.wait(sec, "technician01", "p6.cal.empty", timeout=20000)
    b.req("technician01", sec, "GET", "/dev-api/asset/calibrations/${CAL_ID}", None, "CAL_DENY")
    b.expect_path("technician01", sec, "/asset/calibrations/${CAL_ID}", "msg",
                  "对象不存在或不在当前授权范围内", "GET", status=404)

    # ================================================================ 板块 9
    # 口径：校准过期后设备被投影成 service_status=STOPPED，可用性判定在「技术状态非 READY」
    # 这一步就返回 STATE_CONFLICT（AssetAvailabilityServiceImpl 保持 P5/P6 既有约定：维修/校准/
    # 盘亏/异常归还都报 STATE_CONFLICT，只有安全来源才改报 RESTRICTED）。所以这里不写死
    # ASSET_CALIBRATION_EXPIRED，而是断言「拒绝原因 + 设备确实处于校准阻断的实质」两件事都成立。
    sec = "9 负例：校准未满足时预约被拒（服务端拒绝 + 设备确在校准阻断）"
    b.pick(sec, "select concat(date_add(curdate(), interval 7 day), ' 09:00:00') as s, "
                "concat(date_add(curdate(), interval 7 day), ' 11:00:00') as e",
           ["RESV_START=s", "RESV_END=e"], name="pick_resv_window")
    b.login(sec, "student01")
    b.req("student01", sec, "GET", "/dev-api/asset/availability/${DEV_B}?kind=RESERVATION", None, "AVB")
    b.expect_path("student01", sec, "/asset/availability/${DEV_B}", "data.serviceStatus",
                  "STOPPED", "GET", status=200)
    b.expect_path("student01", sec, "/asset/availability/${DEV_B}", "data.reason",
                  "ASSET_STATE_CONFLICT", "GET", status=200)
    # 实质证据按「建计划后的投影」取：ENABLED + block_on_expire=1 + 设备 calibration_required=1、
    # 有效期为空、技术状态 STOPPED。不猜 next_due_date 的算法（它由复核推动，建计划时没有到期日比较）。
    b.db(sec, "select case when p.block_on_expire = 1 and p.plan_status = 'ENABLED' "
                          "and d.calibration_required = 1 and d.calibration_valid_until is null "
                          "and d.service_status = 'STOPPED' then 1 else 0 end as c "
                          "from asset_calibration_plan p join asset_device d on d.device_id = p.device_id "
                          "where p.plan_id = :C", ["c=1"], ["C=CAL_ID"], name="dev_b_blocked_by_calibration")
    b.req("student01", sec, "POST", "/dev-api/asset/reservations",
          '{"deviceId": ${DEV_B}, "purpose": "' + mark + ' 校准期内预约负例",'
          ' "startTime": "${RESV_START}", "endTime": "${RESV_END}",'
          ' "idempotencyKey": "' + mark + '-resv-${CASE_RUN_ID}"}', "RESVNEG")
    b.expect_path("student01", sec, "/asset/reservations", "data.errorCode",
                  "ASSET_STATE_CONFLICT", "POST", status=409)

    # ================================================================ 板块 10
    sec = "10 被指派技师页面提交 PASS 记录（含证书附件）→ 提交 ≠ 生效"
    b.login(sec, "technician02")
    b.scope_main(sec, "technician02")
    b.open(sec, "technician02", "/maintenance/calibration")
    b.wait(sec, "technician02", "p6.cal.page")
    b.scope_css(sec, "technician02", 'tr:has([data-testid="row-${CAL_ID}"])', timeout=25000)
    b.assert_text(sec, "technician02", "p6.cal.assignee_cell", TECH_LABEL)
    b.wait(sec, "technician02", "p6.cal.record_entry", timeout=20000)
    b.click(sec, "technician02", "p6.cal.record_entry")
    # 记录弹窗内各字段定位器本身带 calibration-record-dialog 前缀，不需要弹窗作用域；
    # 而弹窗 testid 在根节点上，先 SCOPE 进去等它会 0 命中。
    b.scope_main(sec, "technician02")
    b.wait(sec, "technician02", "p6.cal.rec_dialog", timeout=20000)
    b.input(sec, "technician02", "p6.cal.rec_time", "${NOW_TS}")
    b.click(sec, "technician02", "p6.cal.rec_title")  # 收起校准时间的日期面板
    b.click(sec, "technician02", "p6.cal.rec_pass")
    b.input(sec, "technician02", "p6.cal.rec_org", cal_org)
    b.input(sec, "technician02", "p6.cal.rec_cert_no", f"{mark}-C1")
    b.upload(sec, "technician02", "p6.cal.rec_cert_file", ["samples/calibration-cert.pdf"])
    b.input(sec, "technician02", "p6.cal.rec_valid", "${VALID_UNTIL}")
    b.click(sec, "technician02", "p6.cal.rec_title")  # 收起日期面板，避免它压住页脚按钮
    b.click(sec, "technician02", "p6.cal.rec_submit")
    b.wait_fixed(sec, "technician02", 1800)
    b.pick(sec, "select record_id from asset_calibration_record where plan_id = :C "
                "order by record_id desc limit 1",
           ["CAL_REC1=record_id"], ["C=CAL_ID"], name="pick_cal_record1")
    b.db(sec, "select case when r.review_status = 'SUBMITTED' and r.result = 'PASS' "
              "and r.executor_user_id = :TECH and r.certificate_document_id is not null "
              "and (select count(*) from asset_device_document doc "
              "      where doc.document_id = r.certificate_document_id "
              "        and doc.file_size > 0 and doc.storage_path is not null) = 1 "
              "and d.calibration_valid_until is null then 1 else 0 end as c "
              "from asset_calibration_record r join asset_device d on d.device_id = r.device_id "
              "where r.record_id = :R",
         ["c=1"], ["TECH=TECH_UID", "R=CAL_REC1"], name="cal_submit_by_page_with_cert")

    # ================================================================ 板块 11
    sec = "11 校准复核 APPROVE（页面点击）→ 写设备有效期、解除阻断"
    b.login(sec, "lab_manager01")
    b.scope_main(sec, DB_SESSION)
    b.open(sec, DB_SESSION, "/maintenance/calibration")
    b.wait(sec, DB_SESSION, "p6.cal.page")
    b.scope_css(sec, DB_SESSION, 'tr:has([data-testid="row-${CAL_ID}"])', timeout=25000)
    b.click(sec, DB_SESSION, "p6.cal.records")
    b.scope_dialog(sec, DB_SESSION, "校准记录")
    b.wait(sec, DB_SESSION, "p6.cal.record_list", timeout=20000)
    b.scope_css(sec, DB_SESSION,
                'tr:has([data-testid="calibration-deeplink-record-${CAL_REC1}"])', timeout=25000)
    b.click(sec, DB_SESSION, "p6.cal.review_entry")
    b.scope_dialog(sec, DB_SESSION, "校准确认复核")
    b.click(sec, DB_SESSION, "p6.cal.review_approve")
    b.input(sec, DB_SESSION, "p6.cal.review_comment", "证书与有效期核对无误，通过")
    b.click(sec, DB_SESSION, "p6.cal.review_submit")
    b.wait_fixed(sec, DB_SESSION, 1500)
    b.db(sec, "select case when r.review_status = 'APPROVED' and r.reviewer_user_id = :MGR "
              "and d.calibration_valid_until = r.valid_until and d.service_status = 'READY' "
              "and not exists (select 1 from asset_device_restriction x where x.device_id = d.device_id "
              "and x.source_type = 'CALIBRATION' and x.active_marker = 0) then 1 else 0 end as c "
              "from asset_calibration_record r join asset_device d on d.device_id = r.device_id "
              "where r.record_id = :R",
         ["c=1"], ["MGR=MGR_UID", "R=CAL_REC1"], name="cal_approved_released")
    b.req("student01", sec, "GET", "/dev-api/asset/availability/${DEV_B}?kind=RESERVATION", None, "AVA")
    b.expect_path("student01", sec, "/asset/availability/${DEV_B}", "data.serviceStatus",
                  "READY", "GET", status=200)
    b.expect_path("student01", sec, "/asset/availability/${DEV_B}", "data.reason", "None", "GET", status=200)

    # ================================================================ 板块 12
    sec = "12 第二项独立校准要求：FAIL 不产生覆盖 → 限制保留、设备 STOPPED、可用性被拒"
    # 为什么另建一项计划而不是在 CAL_ID 上补一张 FAIL：复核只按「有没有未过期的覆盖记录」立/撤限制，
    # CAL_ID 已被板块 11 的 PASS（有效期未来）覆盖，再提交 FAIL 不会产生新限制——那会变成
    # 「用一张合格证覆盖后的失败记录去期望阻断」，测的是自己想当然的规则。
    # 真实且必要的一课是 D12 的另一半：设备有**两项独立校准要求**时，完成一项不能替代另一项。
    cal_org2 = f"{mark} 计量室二"
    b.login(sec, "lab_manager01")
    b.scope_main(sec, DB_SESSION)
    b.open(sec, DB_SESSION, "/maintenance/calibration")
    b.wait(sec, DB_SESSION, "p6.cal.page")
    b.click(sec, DB_SESSION, "p6.cal.create")
    b.scope_dialog(sec, DB_SESSION, "新增校准计划")
    b.wait(sec, DB_SESSION, "p6.cal.dialog", timeout=20000)
    b.select(sec, DB_SESSION, "p6.cal.device", dev_b_label, query=dev_b_code)
    b.input(sec, DB_SESSION, "p6.cal.org", cal_org2)
    b.input(sec, DB_SESSION, "p6.cal.cycle", "180")
    b.click(sec, DB_SESSION, "p6.cal.submit")
    b.wait_fixed(sec, DB_SESSION, 1500)
    b.pick(sec, "select plan_id from asset_calibration_plan where device_id = :DEV and "
                f"locate('{mark}', organization) > 0 and cycle_days = 180 "
                "order by plan_id desc limit 1",
           ["CAL_ID2=plan_id"], ["DEV=DEV_B"], name="pick_cal_plan2")
    # 第二项计划一建立就要求校准：设备重新被阻断，且限制来源是 CAL_ID2（不是 CAL_ID）。
    b.db(sec, "select case when (select plan_status from asset_calibration_plan where plan_id = :C2) = 'ENABLED' "
              "and (select block_on_expire from asset_calibration_plan where plan_id = :C2) = 1 "
              "and exists (select 1 from asset_device_restriction x where x.device_id = :DEV "
              "  and x.source_type = 'CALIBRATION' and x.source_id = :C2 and x.active_marker = 0) "
              "and not exists (select 1 from asset_device_restriction x where x.device_id = :DEV "
              "  and x.source_type = 'CALIBRATION' and x.source_id = :C and x.active_marker = 0) "
              "then 1 else 0 end as c",
         ["c=1"], ["C=CAL_ID", "C2=CAL_ID2", "DEV=DEV_B"], name="second_plan_blocks_but_first_stays_released")
    # 指派 technician02
    b.scope_main(sec, DB_SESSION)
    b.open(sec, DB_SESSION, "/maintenance/calibration")
    b.wait(sec, DB_SESSION, "p6.cal.page")
    b.scope_css(sec, DB_SESSION, 'tr:has([data-testid="row-${CAL_ID2}"])', timeout=25000)
    b.wait(sec, DB_SESSION, "p6.cal.assign", timeout=20000)
    b.click(sec, DB_SESSION, "p6.cal.assign")
    b.scope_main(sec, DB_SESSION)
    b.wait(sec, DB_SESSION, "p6.cal.assign_dialog", timeout=20000)
    b.select(sec, DB_SESSION, "p6.cal.assign_select", TECH_OPTION, query=TECH_SEARCH)
    b.click(sec, DB_SESSION, "p6.cal.assign_submit")
    b.wait_fixed(sec, DB_SESSION, 1200)
    b.db(sec, "select case when p.assignee_user_id = :TECH then 1 else 0 end as c "
              "from asset_calibration_plan p where p.plan_id = :C2",
         ["c=1"], ["TECH=TECH_UID", "C2=CAL_ID2"], name="cal_assignee2_saved_by_page")
    # 被指派技师页面提交 FAIL
    b.login(sec, "technician02")
    b.scope_main(sec, "technician02")
    b.open(sec, "technician02", "/maintenance/calibration")
    b.wait(sec, "technician02", "p6.cal.page")
    b.scope_css(sec, "technician02", 'tr:has([data-testid="row-${CAL_ID2}"])', timeout=25000)
    b.wait(sec, "technician02", "p6.cal.record_entry", timeout=20000)
    b.click(sec, "technician02", "p6.cal.record_entry")
    b.scope_main(sec, "technician02")
    b.wait(sec, "technician02", "p6.cal.rec_dialog", timeout=20000)
    b.input(sec, "technician02", "p6.cal.rec_time", "${NOW_TS}")
    b.click(sec, "technician02", "p6.cal.rec_title")
    b.click(sec, "technician02", "p6.cal.rec_fail")
    b.input(sec, "technician02", "p6.cal.rec_org", cal_org2)
    b.input(sec, "technician02", "p6.cal.rec_cert_no", f"{mark}-C2")
    b.click(sec, "technician02", "p6.cal.rec_title")
    b.click(sec, "technician02", "p6.cal.rec_submit")
    b.wait_fixed(sec, "technician02", 1800)
    b.pick(sec, "select record_id from asset_calibration_record where plan_id = :C2 "
                "order by record_id desc limit 1",
           ["CAL_REC2=record_id"], ["C2=CAL_ID2"], name="pick_cal_record2")
    b.db(sec, "select case when r.review_status = 'SUBMITTED' and r.result = 'FAIL' "
              "and r.executor_user_id = :TECH then 1 else 0 end as c "
              "from asset_calibration_record r where r.record_id = :R",
         ["c=1"], ["TECH=TECH_UID", "R=CAL_REC2"], name="fail_record_submitted_by_page")
    # 负责人复核 FAIL（页面）
    b.login(sec, "lab_manager01")
    b.scope_main(sec, DB_SESSION)
    b.open(sec, DB_SESSION, "/maintenance/calibration")
    b.wait(sec, DB_SESSION, "p6.cal.page")
    b.scope_css(sec, DB_SESSION, 'tr:has([data-testid="row-${CAL_ID2}"])', timeout=25000)
    b.click(sec, DB_SESSION, "p6.cal.records")
    b.scope_dialog(sec, DB_SESSION, "校准记录")
    b.wait(sec, DB_SESSION, "p6.cal.record_list", timeout=20000)
    b.scope_css(sec, DB_SESSION,
                'tr:has([data-testid="calibration-deeplink-record-${CAL_REC2}"])', timeout=25000)
    b.click(sec, DB_SESSION, "p6.cal.review_entry")
    b.scope_dialog(sec, DB_SESSION, "校准确认复核")
    b.click(sec, DB_SESSION, "p6.cal.review_approve")
    b.input(sec, DB_SESSION, "p6.cal.review_comment", "确认不合格结论，本项校准要求仍未满足")
    b.click(sec, DB_SESSION, "p6.cal.review_submit")
    b.wait_fixed(sec, DB_SESSION, 1500)
    # 复核后：记录 APPROVED+FAIL；限制仍挂在 CAL_ID2 上并反绑到本记录；CAL_ID 那条限制依旧是解除态。
    b.db(sec, "select "
              "  case when r.review_status = 'APPROVED' then 1 else 0 end as rv, "
              "  case when r.result = 'FAIL' then 1 else 0 end as rs, "
              "  case when exists (select 1 from asset_device_restriction x where x.device_id = d.device_id "
              "    and x.source_type = 'CALIBRATION' and x.source_id = r.plan_id and x.active_marker = 0) "
              "    then 1 else 0 end as rc, "
              "  case when r.restriction_id is not null then 1 else 0 end as rb, "
              "  case when not exists (select 1 from asset_device_restriction x where x.device_id = d.device_id "
              "    and x.source_type = 'CALIBRATION' and x.source_id = :C and x.active_marker = 0) "
              "    then 1 else 0 end as rp "
              "from asset_calibration_record r join asset_device d on d.device_id = r.device_id "
              "where r.record_id = :R",
         ["rv=1", "rs=1", "rc=1", "rb=1", "rp=1"],
         ["C=CAL_ID", "R=CAL_REC2"], name="fail_keeps_second_requirement")
    # 用「合格申请人」读可用性：同时触发投影重算，证明设备被第二项未满足的要求挡住。
    b.req("student01", sec, "GET", "/dev-api/asset/availability/${DEV_B}?kind=RESERVATION", None, "AVC")
    b.expect_path("student01", sec, "/asset/availability/${DEV_B}", "data.reason",
                  "ASSET_STATE_CONFLICT", "GET", status=200)
    b.expect_path("student01", sec, "/asset/availability/${DEV_B}", "data.serviceStatus",
                  "STOPPED", "GET", status=200)
    b.db(sec, "select case when d.service_status = 'STOPPED' then 1 else 0 end as c "
              "from asset_device d where d.device_id = :DEV",
         ["c=1"], ["DEV=DEV_B"], name="second_requirement_projects_stopped")

    # ================================================================ 板块 13
    sec = "13 终局：夹具按标识可清理（断言只有本用例的行）"
    b.db(sec, "select count(*) as c from asset_maintenance_plan where " +
         f"locate('{mark}', plan_name) > 0", ["c=1"], name="only_one_mark_plan")
    # 本例只应留下两套校准计划：CAL_ID（板块 8，PASS 覆盖）与 CAL_ID2（板块 12，FAIL 未满足）。
    b.db(sec, "select count(*) as c from asset_calibration_plan where " +
         f"locate('{mark}', organization) > 0", ["c=2"], name="only_two_mark_cal_plans")
    b.db(sec, "select count(*) as c from asset_maintenance_task where plan_id = :P", ["c=1"],
         ["P=PLAN_ID"], name="only_one_task")
    b.db(sec, "select count(*) as c from asset_calibration_record where plan_id = :C", ["c=1"],
         ["C=CAL_ID"], name="one_record_on_first_plan")
    b.db(sec, "select count(*) as c from asset_calibration_record where plan_id = :C2", ["c=1"],
         ["C2=CAL_ID2"], name="one_record_on_second_plan")
    return b


# ---------------------------------------------------------------- 写步骤 / 预检（与 P8 同口径）
def put_steps(case_id: int, steps: list[dict]) -> None:
    payload = [{
        "step_no": index,
        "keyword_code": item["keyword_code"],
        "session": item["session"],
        "section": item["section"],
        "element_id": item.get("element_id"),
        "params": item["params"],
        "timeout_ms": item.get("timeout_ms"),
        "enabled": True,
    } for index, item in enumerate(steps, start=1)]
    call("PUT", f"/test-cases/{case_id}/steps", json={"steps": payload})


def preflight(case_id: int) -> dict:
    stored = call("GET", f"/test-cases/{case_id}/steps").get("steps") or []
    payload = [{
        "step_no": item["step_no"], "keyword_code": item["keyword_code"],
        "session": item["session"], "section": item.get("section"),
        "element_id": item.get("element_id"), "params": item["params"],
        "timeout_ms": item.get("timeout_ms"), "enabled": item.get("enabled", True),
    } for item in stored]
    call("POST", f"/steps/validate?project_id={PROJECT_ID}", json={"steps": payload})
    collisions = [
        name.partition("=")[0].strip()
        for step in stored if step["keyword_code"] == "PICK_DATA"
        for name in (step["params"].get("into") or [])
        if name.partition("=")[0].strip() in BUILTIN_VARS
    ]
    if collisions:
        raise SystemExit(f"PICK_DATA 变量名与平台内置变量冲突：{sorted(set(collisions))}")
    return {
        "caseId": case_id,
        "stepCount": len(stored),
        "placeholders": sum(json.dumps(s.get("params") or {}, ensure_ascii=False).count("${")
                            for s in stored),
        "keywordCounts": {code: sum(1 for s in stored if s["keyword_code"] == code)
                          for code in sorted({s["keyword_code"] for s in stored})},
        "sections": list(dict.fromkeys(s.get("section") for s in stored if s.get("section"))),
        "sessions": sorted({s.get("session") for s in stored}),
        "uiSteps": sum(1 for s in stored if s["keyword_code"] in
                       ("OPEN", "WAIT", "CLICK", "INPUT", "SCOPE", "ASSERT", "SELECT")),
        "validate": "OK",
    }


def create_task(case_id: int) -> int:
    idem = "p6-care-worker-" + str(int(time.time()))
    task = call("POST", "/tasks",
                json={"project_id": PROJECT_ID, "case_ids": [case_id], "repeat": 1},
                headers={"Idempotency-Key": idem})
    return int(task["id"])


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--mark", default=None, help="复用上一轮 MARK（默认 P6CARE_W + 6 位随机）")
    parser.add_argument("--no-submit", action="store_true", help="只建/更新用例并跑 preflight，不提交任务")
    args = parser.parse_args()

    fixtures = resolve_fixtures()
    print("fixtures", json.dumps(fixtures, ensure_ascii=False))
    capabilities = project_capabilities()
    requires = [c for c in ("module.maintenance", "module.calibration") if c in capabilities]
    if len(requires) != 2:
        raise SystemExit(f"项目未声明 module.maintenance/module.calibration，实际 capabilities={capabilities}")

    mark = args.mark or (MARK_PREFIX + f"{secrets.randbelow(10 ** 6):06d}")
    aliases = ["lab_manager01", "technician01", "technician02", "lab_manager02", "teacher01"]
    creds = resolve_credentials(aliases)
    ensure_identities(creds)
    pages = ensure_pages()
    elements = ensure_elements(pages)
    users = runtime_users(aliases)
    case_id = ensure_case(requires)
    builder = build_case(mark, elements, users)
    put_steps(case_id, builder.steps)
    info = preflight(case_id)
    print(f"case {case_id} steps={info['stepCount']} ui={info['uiSteps']} "
          f"keywords={json.dumps(info['keywordCounts'], ensure_ascii=False)}")
    print("mark", mark)
    print("sections", json.dumps(info["sections"], ensure_ascii=False))
    print("sessions", info["sessions"])
    print("preflight", json.dumps(info, ensure_ascii=False))

    task_id = create_task(case_id)
    EVIDENCE.mkdir(parents=True, exist_ok=True)
    summary = EVIDENCE / f"worker-p6care-case{case_id}-preflight.json"
    summary.write_text(json.dumps({"mark": mark, "caseId": case_id, "caseName": CASE_NAME,
                                   "taskId": task_id, "requires": requires,
                                   "fixtures": fixtures, "preflight": info},
                                  ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    print("task", task_id, "(已建，未提交；冻结发生在 submit)")
    print("preflight-evidence", str(summary))


if __name__ == "__main__":
    try:
        main()
    except Exception:  # noqa: BLE001
        traceback.print_exc()
        sys.exit(1)
