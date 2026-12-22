"""P5 平台 Worker 正式写操作验收：预约 → 借用 → 经办交出 → 本人确认 → 申请归还 → 独立核验。

这条用例在验什么
--------------
P5 契约（`docs/sut-a-redesign/implementation-plan.md`「P5 契约」）要求「普通使用和借用分清；
借出/归还均真实确认；各类时间和实物占用一致」。所以本用例不搭平台侧假数据，而是在 env_a 上
用真实账号把整条链跑一遍：

    schclerk 历史补录一台夹具设备（legacy-intake，来源 LEGACY）
    → lab_manager01 把开放范围调成 UNIVERSITY（LAB 默认要成员关系，学生没有）
    → student01 在页面新建预约（时段 A），空用途提交被拒 → 负向：admin 审批 403 且库不变
    → lab_manager01 从工作台待办进入预约详情并批准（建立 RESERVATION 占用，待办消失）
    → student01 在页面申请借用同一设备（时段 B），空用途提交被拒 → 负向：admin 审批 403
    → lab_manager01 从工作台待办进入借用详情并批准（建立 physical=1 的 LOAN 占用，待办消失）
    → 负向：admin 登记交出 403
    → clerk101 在【经办交出页】点「确认交出」（HANDOVER_PENDING）
    → 负向：admin 确认收到 403（必须放在 HANDOVER_PENDING，否则先撞 409 状态校验）
    → student01 在【借用详情页】点「确认收到」→ 弹窗提交（BORROWED，receive_time 落库）
    → student01 在【申请归还页】填说明 → 提交（RETURN_PENDING，占用不释放）
    → lab_manager01 在【归还核验页】填配件/外观 → 提交 PASS（RETURNED，占用 RELEASED，
      设备 service_status=READY / device_status=IN_USE）
    → 终局 ASSERT_DB：预约状态与占用、借用三方 uid、占用释放语义、设备状态、6 条 use_event。

为什么每个 id 都在运行期取
------------------------
Worker 租用 env_a 时 `env_service.acquire()` 会把库恢复成 `snapshot_v1`，脚本提交前写进库的
东西会被恢复掉。所以链条里每个 id 都在**运行期**产生：一律 `PICK_DATA`（按 MARK 谓词回查）
拿变量，再以 `${VAR}` 注入后续请求，不写死任何运行期 id。

界面与接口的分工
----------------
* **页面点击**：学生在表单提交预约与借用，负责人通过工作台待办办理审批，经办人交出实物，
  学生确认收到并申请归还，负责人核验归还。关键步骤同时检查页面反馈和数据库状态。
* **接口**：夹具建档、开放范围及管理员权限负向走 REQUEST。

两个平台已知行为（照 P4 的写法绕开）
----------------------------------
1) DB 类步骤（PICK_DATA / ASSERT_DB）必须挂在**已登录并导航过站内页面**的会话上：
   步骤收尾会校验 `origin(page.url) in allowed_origins`，`about:blank` 会直接
   ORIGIN_NOT_ALLOWED。所以 DB 步骤统一跑在最先登录的 student01 会话。
2) `PICK_DATA` 的列值原样写进步骤证据（JSON 列），`decimal` 会让证据序列化炸。
   本用例只取 id / version / count / 状态字符串，金额不取。

SQL 的两条硬约束（platform_app/datasource.py）
--------------------------------------------
* 只允许单条 SELECT，禁止 `; -- /* */ \\ #`；`${}` 拼接被 validation.py 拒绝，值一律 `:NAME` 绑定；
* SQL 文本里的字面 `%` 会被 pymysql 的 `%` 格式化吃掉（params 是 `{}` 而不是 None），
  所以 LIKE 的通配符写 `char(37)`。

P5 现场事实（2026-12-07 核实）
---------------------------
* 菜单 2402 `/asset/handover` 已由迁移 056 改成 `asset:loan:handover` 并补授 `asset_college_clerk`，
  clerk101 现在能打开交出页（此前 404，是「有按钮没路由」的缺陷）。
* 归还核验页的「实物已收到」是**只读标签**（结论 PASS 即 true），不是勾选框；必填的是
  配件情况与外观/功能两项，先填再提交。

标识与清理（AGENTS.md 规则 5）
----------------------------
`MARK = AI_AUTO_TEST_AREDESIGN_P5W + 6 位随机数`，写进 asset_code / deviceName / purpose /
remark / 审批与交接备注 / 幂等键 / 负向用例说明。一条确定性谓词即可清干净：
`scripts/verify/sut_a_redesign/clean_worker_p5.py` 先落证据 JSON 再按该谓词删，
最后断言 remaining_* 全 0。幂等键额外带 `${CASE_RUN_ID}`，同一 MARK 重复提交不会撞旧回执。

用法：
    # 建/复用用例、写步骤、冻结任务、提交并轮询到终态，结果落证据 JSON
    .venv\\Scripts\\python.exe scripts\\seed\\create_worker_cases_p5.py
    # 只建不提交（先看 preflight）
    .venv\\Scripts\\python.exe scripts\\seed\\create_worker_cases_p5.py --no-submit
    # 提交一个已冻结的任务
    .venv\\Scripts\\python.exe scripts\\seed\\create_worker_cases_p5.py --submit-task 78
    # 复用上一轮的 MARK
    .venv\\Scripts\\python.exe scripts\\seed\\create_worker_cases_p5.py --mark AI_AUTO_TEST_AREDESIGN_P5W123456
"""

from __future__ import annotations

import argparse
import json
import secrets
import time
from datetime import datetime
from pathlib import Path
from urllib.parse import unquote, urlsplit

import pymysql
import requests

PF_ROOT = Path(__file__).resolve().parents[2]
LOCAL = PF_ROOT / ".local"
EVIDENCE = LOCAL / "aredesign" / "evidence"
PLATFORM = "http://127.0.0.1:5100/api/v1"
PROJECT_ID = 17

CASE_NAME = "P5-01 设备预约/借用/交出/归还闭环（Worker 写入）"
CASE_DESC = (
    "含真实写操作：schclerk 历史补录夹具设备 → lab_manager01 调开放范围 UNIVERSITY → "
    "student01 在页面提交预约与借用，两次空用途提交均提示必填且零新增。每张单由 lab_manager01 从工作台"
    "待办进入详情批准，验证已批准状态、占用及待办移除；admin 审批 403 → admin 登记交出 403 → "
    "clerk101 在经办交出页点「确认交出」（HANDOVER_PENDING）→ admin 确认收到 403 → "
    "student01 在借用详情页点「确认收到」（BORROWED）→ student01 在申请归还页提交（RETURN_PENDING）→ "
    "lab_manager01 在归还核验页提交 PASS（RETURNED，占用释放）→ 终局断言预约/借用/占用/设备/事件。"
    "所有写库数据带 AI_AUTO_TEST_AREDESIGN_P5W<6 位> 标识，跑完按谓词清理。"
)

# ---------------------------------------------------------------- 身份与常量
DB_SESSION = "student01"
IDENTITIES = ["student01", "lab_manager01", "clerk101", "schclerk", "admin"]
BUILTIN_VARS = {"TASK_ID", "RUN_ID", "CASE_RUN_ID"}

# 实验室 / 使用部门不再写死：板块 0 用 PICK_DATA 取 `LAB_ID` / `DEPT_ID`，正文用 ${LAB_ID} / ${DEPT_ID}。
CATEGORY_ID = 1

# ---------------------------------------------------------------- 页面与元素
# 平台里已有 asset.loan / asset.reservations / asset.handover 三页；详情与两个归还页在
# P5 前没有对应 page 记录，这里补建（只是元素归属，OPEN 仍按真实深链）。
PAGES = [
    ("asset.loan", "设备借用", "/asset/loan", "P5：借用列表/审批/领取确认入口"),
    ("asset.reservations", "设备预约", "/asset/reservations", "P5：预约列表/审批入口"),
    ("asset.handover", "领取交接", "/asset/handover", "P5：经办交出页（深链 ?loanId= 自动开弹窗）"),
    ("asset.workbench_p5", "工作台", "/index", "P5：确认办理前后的待办并进入审批"),
    ("asset.loan_detail_p5", "借用详情（P5）", "/asset/loan-detail/:loanId",
     "P5 借用详情：状态/双人确认/占用/时间线/审批与领取按钮"),
    ("asset.reservation_detail_p5", "预约详情（P5）", "/asset/reservation-detail/:reservationId",
     "P5 预约详情：状态/占用/时间线/审批按钮"),
    ("asset.loan_return_request_p5", "申请归还（P5）", "/asset/loan-return-request/:loanId",
     "P5 借用人本人申请归还（深链自动开弹窗）"),
    ("asset.loan_return_receive_p5", "归还核验（P5）", "/asset/loan-return-receive/:loanId",
     "P5 实际接收人核验归还（深链自动开弹窗）"),
]

# (page_key, element_key, name, control_type, locator_type, locator_value,
#  allowed_actions, sensitive, constraints, required)
ELEMENTS = [
    # ---- 学生新建预约 ----
    ("asset.reservations", "p5.resv.create", "新建预约", "button", "css",
     '[data-testid="resv-create"]', ["CLICK"], False, {}, False),
    ("asset.reservations", "p5.resv.create.form", "预约申请表单", "text", "css",
     '[data-testid="resv-window-form"]', ["WAIT"], False, {}, False),
    ("asset.reservations", "p5.resv.create.device", "搜索预约设备", "input", "css",
     '[data-testid="resv-window-device"] input[role="combobox"]', ["CLICK", "INPUT"], False, {}, False),
    ("asset.reservations", "p5.resv.create.device_option", "预约设备搜索结果", "button", "css",
     '.el-select-dropdown__item', ["CLICK"], False, {}, False),
    ("asset.reservations", "p5.resv.create.start", "预约开始时间", "input", "css",
     '[data-testid="resv-window-start"] input', ["INPUT"], False, {}, False),
    ("asset.reservations", "p5.resv.create.end", "预约结束时间", "input", "css",
     '[data-testid="resv-window-end"] input', ["INPUT"], False, {}, False),
    ("asset.reservations", "p5.resv.create.purpose", "预约用途", "textarea", "css",
     '[data-testid="resv-window-purpose"]', ["INPUT"], False, {"max_length": 500}, False),
    ("asset.reservations", "p5.resv.create.required", "预约用途必填提示", "text", "css",
     '.el-form-item:has([data-testid="resv-window-purpose"]) .el-form-item__error', ["ASSERT"], False, {}, False),
    ("asset.reservations", "p5.resv.create.submit", "提交预约申请", "button", "css",
     '[data-testid="resv-window-submit"]', ["CLICK"], False, {}, False),
    ("asset.reservations", "p5.resv.list.status", "预约列表状态", "text", "css",
     '[data-testid="resv-status"]', ["ASSERT"], False, {}, False),
    # ---- 学生申请校内借用 ----
    ("asset.loan", "p5.loan.create", "申请借用", "button", "css",
     '[data-testid="loan-create"]', ["CLICK"], False, {}, False),
    ("asset.loan", "p5.loan.create.form", "借用申请表单", "text", "css",
     '[data-testid="loan-create-form"]', ["WAIT"], False, {}, False),
    ("asset.loan", "p5.loan.create.device", "搜索可借设备", "input", "css",
     '[data-testid="loan-create-device"] input[role="combobox"]', ["CLICK", "INPUT"], False, {}, False),
    ("asset.loan", "p5.loan.create.device_option", "可借设备搜索结果", "button", "css",
     '.el-select-dropdown__item', ["CLICK"], False, {}, False),
    ("asset.loan", "p5.loan.create.start", "计划借出时间", "input", "css",
     '[data-testid="loan-create-borrow-time"] input', ["INPUT"], False, {}, False),
    ("asset.loan", "p5.loan.create.end", "预计归还时间", "input", "css",
     '[data-testid="loan-create-return-time"] input', ["INPUT"], False, {}, False),
    ("asset.loan", "p5.loan.create.purpose", "借用用途", "textarea", "css",
     '[data-testid="loan-create-purpose"]', ["INPUT"], False, {"max_length": 500}, False),
    ("asset.loan", "p5.loan.create.required", "借用用途必填提示", "text", "css",
     '.el-form-item:has([data-testid="loan-create-purpose"]) .el-form-item__error', ["ASSERT"], False, {}, False),
    ("asset.loan", "p5.loan.create.submit", "提交借用申请", "button", "css",
     '[data-testid="loan-create-submit"]', ["CLICK"], False, {}, False),
    ("asset.loan", "p5.loan.list.status", "借用列表状态", "text", "css",
     '[data-testid="loan-status"]', ["ASSERT"], False, {}, False),
    # ---- 负责人工作台 ----
    ("asset.workbench_p5", "p5.workbench.loaded", "工作台更新时间", "text", "css",
     '[data-testid="workbench-page"] .generated-at', ["WAIT"], False, {}, False),
    ("asset.workbench_p5", "p5.workbench.todos", "工作台待办明细", "text", "css",
     '[data-testid="workbench-page"] section.section:first-of-type', ["ASSERT"], False, {}, False),
    ("asset.workbench_p5", "p5.workbench.handle", "当前待办的前往处理按钮", "button", "css",
     'button[data-testid^="workbench-item-"]', ["CLICK"], False, {}, False),
    ("asset.workbench_p5", "p5.workbench.item.status", "当前待办状态", "text", "css",
     "td:nth-child(3)", ["ASSERT"], False, {}, False),
    # ---- 预约详情 ----
    ("asset.reservation_detail_p5", "p5.resv.detail.page", "预约详情页根节点", "text", "css",
     '[data-testid="resv-detail-page"]', ["WAIT", "ASSERT"], False, {}, True),
    ("asset.reservation_detail_p5", "p5.resv.detail.status", "预约状态标签", "text", "css",
     '[data-testid="resv-detail-status"]', ["WAIT", "ASSERT"], False, {}, False),
    ("asset.reservation_detail_p5", "p5.resv.detail.approve", "预约审批按钮", "button", "css",
     '[data-testid="resv-detail-approve"]', ["CLICK", "WAIT", "ASSERT"], False, {}, False),
    ("asset.reservation_detail_p5", "p5.resv.cmd.form", "预约命令弹窗表单", "text", "css",
     '[data-testid="resv-cmd-form"]', ["WAIT", "ASSERT"], False, {}, False),
    ("asset.reservation_detail_p5", "p5.resv.cmd.comment", "预约审批意见", "textarea", "css",
     '[data-testid="resv-cmd-comment"]', ["INPUT"], False, {"max_length": 500}, False),
    ("asset.reservation_detail_p5", "p5.resv.cmd.submit", "预约审批提交", "button", "css",
     '[data-testid="resv-cmd-submit"]', ["CLICK", "WAIT"], False, {}, True),
    # ---- 借用详情 / 审批 / 领取 ----
    ("asset.loan_detail_p5", "p5.loan.detail.page", "借用详情页根节点", "text", "css",
     '[data-testid="loan-detail-page"]', ["WAIT", "ASSERT"], False, {}, True),
    ("asset.loan_detail_p5", "p5.loan.detail.status", "借用状态标签", "text", "css",
     '[data-testid="loan-detail-status"]', ["WAIT", "ASSERT"], False, {}, False),
    ("asset.loan_detail_p5", "p5.loan.detail.approve", "借用审批按钮", "button", "css",
     '[data-testid="loan-detail-approve"]', ["CLICK", "WAIT", "ASSERT"], False, {}, False),
    ("asset.loan_detail_p5", "p5.loan.detail.receive", "借用人确认收到按钮", "button", "css",
     '[data-testid="loan-detail-receive"]', ["CLICK", "WAIT", "ASSERT"], False, {}, False),
    ("asset.loan_detail_p5", "p5.loan.decision.form", "借用审批弹窗表单", "text", "css",
     '[data-testid="loan-decision-form"]', ["WAIT", "ASSERT"], False, {}, False),
    ("asset.loan_detail_p5", "p5.loan.decision.comment", "借用审批意见", "textarea", "css",
     '[data-testid="loan-decision-comment"]', ["INPUT"], False, {"max_length": 500}, False),
    ("asset.loan_detail_p5", "p5.loan.decision.submit", "借用审批提交", "button", "css",
     '[data-testid="loan-decision-submit"]', ["CLICK", "WAIT"], False, {}, True),
    ("asset.loan_detail_p5", "p5.loan.receive.form", "确认收到弹窗表单", "text", "css",
     '[data-testid="loan-receive-form"]', ["WAIT", "ASSERT"], False, {}, False),
    ("asset.loan_detail_p5", "p5.loan.receive.comment", "确认收到说明", "textarea", "css",
     '[data-testid="loan-receive-comment"]', ["INPUT"], False, {"max_length": 500}, False),
    ("asset.loan_detail_p5", "p5.loan.receive.submit", "确认收到提交", "button", "css",
     '[data-testid="loan-receive-submit"]', ["CLICK", "WAIT"], False, {}, True),
    # ---- 经办交出（深链自动开弹窗）----
    ("asset.handover", "p5.handover.page", "经办交出页根节点", "text", "css",
     '[data-testid="loan-handover-page"]', ["WAIT", "ASSERT"], False, {}, True),
    ("asset.handover", "p5.handover.filter", "经办交出关键词筛选", "input", "css",
     '[data-testid="loan-handover-filter-keyword"]', ["INPUT"], False, {"max_length": 120}, False),
    ("asset.handover", "p5.handover.search", "经办交出查询按钮", "button", "css",
     '[data-testid="loan-handover-search"]', ["CLICK", "WAIT"], False, {}, False),
    ("asset.handover", "p5.handover.form", "经办交出弹窗表单", "text", "css",
     '[data-testid="loan-handover-form"]', ["WAIT", "ASSERT"], False, {}, False),
    ("asset.handover", "p5.handover.open", "经办交出打开按钮（兜底）", "button", "css",
     '[data-testid="loan-handover-open"]', ["CLICK", "WAIT"], False, {}, False),
    ("asset.handover", "p5.handover.accessories", "配件核对", "textarea", "css",
     '[data-testid="loan-handover-accessories"]', ["INPUT"], False, {"max_length": 500}, True),
    ("asset.handover", "p5.handover.note", "交出说明", "textarea", "css",
     '[data-testid="loan-handover-note"]', ["INPUT"], False, {"max_length": 500}, False),
    ("asset.handover", "p5.handover.submit", "确认交出", "button", "css",
     '[data-testid="loan-handover-submit"]', ["CLICK", "WAIT"], False, {}, True),
    # ---- 申请归还（深链自动开弹窗）----
    ("asset.loan_return_request_p5", "p5.return.request.page", "申请归还页根节点", "text", "css",
     '[data-testid="loan-return-request-page"]', ["WAIT", "ASSERT"], False, {}, True),
    ("asset.loan_return_request_p5", "p5.return.request.form", "申请归还弹窗表单", "text", "css",
     '[data-testid="loan-return-request-form"]', ["WAIT", "ASSERT"], False, {}, False),
    ("asset.loan_return_request_p5", "p5.return.request.note", "归还说明", "textarea", "css",
     '[data-testid="loan-return-request-note"]', ["INPUT"], False, {"max_length": 500}, True),
    ("asset.loan_return_request_p5", "p5.return.request.submit", "提交归还申请", "button", "css",
     '[data-testid="loan-return-request-submit"]', ["CLICK", "WAIT"], False, {}, True),
    # ---- 归还核验（深链自动开弹窗）----
    ("asset.loan_return_receive_p5", "p5.return.receive.page", "归还核验页根节点", "text", "css",
     '[data-testid="loan-return-receive-page"]', ["WAIT", "ASSERT"], False, {}, True),
    ("asset.loan_return_receive_p5", "p5.return.receive.form", "归还核验弹窗表单", "text", "css",
     '[data-testid="loan-return-receive-form"]', ["WAIT", "ASSERT"], False, {}, False),
    ("asset.loan_return_receive_p5", "p5.return.receive.accessories", "归还配件情况", "textarea", "css",
     '[data-testid="loan-return-receive-accessories"]', ["INPUT"], False, {"max_length": 500}, True),
    ("asset.loan_return_receive_p5", "p5.return.receive.condition", "归还外观/功能", "textarea", "css",
     '[data-testid="loan-return-receive-condition"]', ["INPUT"], False, {"max_length": 500}, True),
    ("asset.loan_return_receive_p5", "p5.return.receive.submit", "提交归还核验", "button", "css",
     '[data-testid="loan-return-receive-submit"]', ["CLICK", "WAIT"], False, {}, True),
]


# ---------------------------------------------------------------- 平台客户端
SESSION: requests.Session | None = None


def session() -> requests.Session:
    global SESSION
    if SESSION is not None:
        return SESSION
    creds = json.loads((LOCAL / "credentials.json").read_text(encoding="utf-8"))["tester"]
    client = requests.Session()
    resp = client.post(f"{PLATFORM}/auth/login",
                       json={"username": creds["username"], "password": creds["password"]},
                       timeout=15)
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


def platform_db():
    cfg = json.loads((LOCAL / "config.json").read_text(encoding="utf-8"))
    url = urlsplit(cfg["database_url"])
    user, pwd = unquote(url.username), unquote(url.password)
    host, port = url.hostname, url.port or 3306
    dbname = url.path.lstrip("/").split("?")[0]
    return pymysql.connect(host=host, port=int(port), user=user, password=pwd, database=dbname,
                           charset="utf8mb4", autocommit=True, cursorclass=pymysql.cursors.DictCursor)


def runtime_users() -> dict[str, str]:
    """别名 → 真实登录名（只读 .local，进程内用，不打印口令）。"""
    raw = json.loads((LOCAL / "a-redesign-runtime.json").read_text(encoding="utf-8"))
    users = raw.get("users") or {}
    out: dict[str, str] = {}
    for alias in IDENTITIES:
        item = users.get(alias)
        if not item or not item.get("username"):
            raise RuntimeError(f"运行时配置缺少账号别名 {alias}（.local/a-redesign-runtime.json）")
        out[alias] = item["username"]
    return out


# ---------------------------------------------------------------- 资产登记（幂等）
def ensure_pages() -> dict[str, int]:
    pages = {p["page_key"]: p["id"] for p in
             (call("GET", f"/projects/{PROJECT_ID}/pages?page_size=100").get("items") or [])}
    for key, name, path, purpose in PAGES:
        if key in pages:
            continue
        created = call("POST", f"/projects/{PROJECT_ID}/pages",
                       json={"page_key": key, "name": name, "path": path,
                             "purpose": purpose, "enabled": True})
        pages[key] = int(created["id"])
    return pages


def ensure_elements(pages: dict[str, int]) -> dict[str, int]:
    out: dict[str, int] = {}
    for (page_key, key, name, control, loc_type, loc_value,
         actions, sensitive, cons, required) in ELEMENTS:
        page_id = pages[page_key]
        existing = call("GET", f"/pages/{page_id}/elements?page_size=100").get("items") or []
        found = next((e for e in existing if e.get("element_key") == key), None)
        if found:
            out[key] = int(found["id"])
            continue
        created = call("POST", f"/pages/{page_id}/elements", json={
            "element_key": key, "name": name, "purpose": "P5 Worker 验收：真实点击链路",
            "control_type": control, "locator_type": loc_type, "locator_value": loc_value,
            "allowed_actions": actions, "input_constraints": cons,
            "required": required, "sensitive": sensitive, "enabled": True,
        })
        out[key] = int(created["id"])
    return out


def ensure_identities() -> list[str]:
    """给 A 侧账号建平台凭据（<alias>.username/.password）+ 逻辑角色绑定。

    口令只在进程内从 .local 读出来写进平台凭据，绝不出现在 stdout / 证据里。
    """
    users = json.loads((LOCAL / "a-redesign-runtime.json").read_text(encoding="utf-8")).get("users") or {}
    secrets = {s["name"] for s in
               (call("GET", f"/projects/{PROJECT_ID}/secrets?page_size=100").get("items") or [])}
    bindings = {r["role_key"] for r in
                (call("GET", f"/projects/{PROJECT_ID}/roles?page_size=100").get("items") or [])}
    for alias in IDENTITIES:
        item = users.get(alias)
        if not item:
            raise RuntimeError(f"运行时配置缺少账号别名 {alias}（.local/a-redesign-runtime.json）")
        for suffix in ("username", "password"):
            name = f"{alias}.{suffix}"
            if name in secrets:
                continue
            call("POST", f"/projects/{PROJECT_ID}/secrets",
                 json={"name": name, "value": item[suffix], "enabled": True})
            secrets.add(name)
        if alias not in bindings:
            call("POST", f"/projects/{PROJECT_ID}/roles",
                 json={"role_key": alias, "secret_name": alias})
            bindings.add(alias)
    return list(IDENTITIES)


def ensure_case() -> int:
    items = call("GET", f"/test-cases?project_id={PROJECT_ID}&page_size=100").get("items") or []
    for item in items:
        if item.get("name") == CASE_NAME:
            if not item.get("mutates") or item.get("description") != CASE_DESC:
                call("PATCH", f"/test-cases/{item['id']}",
                     json={"project_id": PROJECT_ID, "name": CASE_NAME, "description": CASE_DESC,
                           "requires": item["requires"], "dataset_id": item["dataset_id"],
                           "snapshot_code": item["snapshot_code"], "mutates": True, "enabled": item["enabled"]})
            return int(item["id"])
    created = call("POST", "/test-cases", json={
        "project_id": PROJECT_ID, "name": CASE_NAME, "description": CASE_DESC,
        "requires": [], "mutates": True, "enabled": True,
    })
    return int(created["id"])


# ---------------------------------------------------------------- 步骤构造
class Builder:
    """收步骤 + 给关键断言起名字（证据里按名字回查实取值）。"""

    def __init__(self, mark: str, elements: dict[str, int]) -> None:
        self.steps: list[dict] = []
        self.named: dict[str, int] = {}
        self.mark = mark
        self.elements = elements
        self.logged: set[str] = set()

    # ---- 基础 ----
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
            raise KeyError(f"元素 {key} 未在 ELEMENTS/ensure_elements 中登记")
        return self.elements[key]

    def login(self, section: str, alias: str) -> None:
        if alias in self.logged:
            return
        self.add(self.step(alias, section, "LOGIN", {"role": alias}, timeout=45000))
        self.logged.add(alias)

    # ---- 页面动作 ----
    def open(self, section: str, session_name: str, path: str, timeout: int = 30000) -> int:
        return self.add(self.step(session_name, section, "OPEN", {"path": path}, timeout))

    def wait(self, section: str, session_name: str, element: str, kind: str = "visible",
             timeout: int = 20000) -> int:
        return self.add(self.step(session_name, section, "WAIT", {"kind": kind},
                                  timeout, element))

    def wait_fixed(self, section: str, session_name: str, duration_ms: int) -> int:
        return self.add(self.step(session_name, section, "WAIT",
                                  {"kind": "fixed", "duration_ms": duration_ms},
                                  duration_ms + 5000))

    def click(self, section: str, session_name: str, element: str,
              timeout: int = 20000) -> int:
        return self.add(self.step(session_name, section, "CLICK", {}, timeout, element))

    def input(self, section: str, session_name: str, element: str, value: str,
              timeout: int = 15000) -> int:
        return self.add(self.step(session_name, section, "INPUT", {"value": value},
                                  timeout, element))

    def scope_dialog(self, section: str, session_name: str, title: str) -> int:
        return self.add(self.step(session_name, section, "SCOPE",
                                  {"mode": "dialog", "title_contains": title}, 15000))

    def scope_css(self, section: str, session_name: str, selector: str) -> int:
        return self.add(self.step(session_name, section, "SCOPE",
                                  {"mode": "css", "value": selector}, 15000))

    def scope_main(self, section: str, session_name: str) -> int:
        return self.add(self.step(session_name, section, "SCOPE", {"mode": "main"}))

    def assert_text(self, section: str, session_name: str, element: str, expected: str,
                    timeout: int = 15000) -> int:
        return self.add(self.step(session_name, section, "ASSERT",
                                  {"kind": "text_contains", "expected": expected},
                                  timeout, element))

    # ---- 接口 ----
    def req(self, session_name: str, section: str, method: str, url: str, body: str,
            var: str, name: str | None = None) -> int:
        return self.add(self.step(session_name, section, "REQUEST",
                                  {"method": method, "url": url, "body": body, "var": var}), name)

    def ok(self, session_name: str, section: str, needle: str,
           method: str | None = None) -> int:
        params = {"url_contains": needle, "body_path": "code", "equals": "200", "within_ms": 5000}
        if method:
            params["method"] = method
        return self.add(self.step(session_name, section, "ASSERT_RESPONSE", params))

    def expect(self, session_name: str, section: str, needle: str, code: str,
               method: str | None = None) -> int:
        """负向接口断言：HTTP 状态与业务 code 都必须是 code（RuoYi 把错误码同时写进两者）。"""
        params = {"url_contains": needle, "status": int(code), "body_path": "code",
                  "equals": code, "within_ms": 5000}
        if method:
            params["method"] = method
        return self.add(self.step(session_name, section, "ASSERT_RESPONSE", params))

    def expect_path(self, session_name: str, section: str, needle: str, body_path: str,
                    equals: str, method: str | None = None) -> int:
        params = {"url_contains": needle, "body_path": body_path, "equals": equals,
                  "within_ms": 5000}
        if method:
            params["method"] = method
        return self.add(self.step(session_name, section, "ASSERT_RESPONSE", params))

    # ---- 数据库 ----
    def pick(self, section: str, sql: str, into: list[str],
             params: list[str] | None = None, name: str | None = None) -> int:
        body: dict = {"sql": sql, "into": into}
        if params:
            body["params"] = params
        return self.add(self.step(DB_SESSION, section, "PICK_DATA", body), name)

    def db(self, section: str, sql: str, expect: list[str] | None = None,
           params: list[str] | None = None, rows: int | None = None,
           name: str | None = None) -> int:
        body: dict = {"sql": sql, "within_ms": 8000}
        if params:
            body["params"] = params
        if expect:
            body["expect"] = expect
        if rows is not None:
            body["expect_rows"] = rows
        return self.add(self.step(DB_SESSION, section, "ASSERT_DB", body), name)


# ---------------------------------------------------------------- SQL 片段
def sql_user_id(alias: str, users: dict[str, str]) -> str:
    """sys_user 查真实 user_id；登录名是编译期常量（ai_are_* 之类的夹具账号）。"""
    name = users[alias]
    return f"select user_id from sys_user where user_name = '{name}'"


def sql_like(mark: str) -> str:
    """LIKE 通配符用 char(37)：SQL 文本里的字面 % 会被 pymysql 的 % 格式化吃掉。"""
    return f"concat('{mark}', char(37))"


def submit_student_form(b: Builder, section: str, kind: str, path: str, device_code: str,
                        start: str, end: str, purpose: str, required_message: str,
                        table: str) -> None:
    student = "student01"
    form = f"p5.{kind}.create"
    b.open(section, student, path)
    b.click(section, student, form)
    b.wait(section, student, form + ".form")
    b.input(section, student, form + ".start", start)
    b.input(section, student, form + ".end", end)
    b.click(section, student, form + ".device")
    b.input(section, student, form + ".device", device_code)
    # 查到唯一匹配的资产后才点选。借用候选正文还有准入说明，不能用下拉标签做等值匹配。
    b.scope_css(section, student, '.el-select-dropdown:visible:has(.el-select-dropdown__item:only-child)'
                                  f':has-text("{device_code}")')
    b.click(section, student, form + ".device_option")
    b.scope_main(section, student)
    b.click(section, student, form + ".submit")
    b.assert_text(section, student, form + ".required", required_message)
    b.db(section, f"select count(*) as c from {table} where device_id = :DEV",
         ["c=0"], ["DEV=DEVICE_ID"], name=f"{kind}_blank_purpose_no_record")
    b.input(section, student, form + ".purpose", purpose)
    b.click(section, student, form + ".submit")
    b.wait(section, student, form + ".form", kind="hidden")


def assert_student_submission(b: Builder, section: str, kind: str, code: str) -> None:
    b.scope_css(section, "student01", f'.el-table__row:has-text("{code}")')
    b.assert_text(section, "student01", f"p5.{kind}.list.status", "待审批")
    b.scope_main(section, "student01")


def open_workbench(b: Builder, section: str) -> None:
    b.open(section, "lab_manager01", "/index")
    b.wait(section, "lab_manager01", "p5.workbench.loaded")


def workbench_row(group: str, code: str) -> str:
    return f'[data-testid="workbench-todo-{group}"] tr:has-text("{code}")'


def open_pending_item(b: Builder, section: str, group: str, code: str) -> None:
    open_workbench(b, section)
    b.assert_text(section, "lab_manager01", "p5.workbench.todos", code)
    b.scope_css(section, "lab_manager01", workbench_row(group, code))
    b.assert_text(section, "lab_manager01", "p5.workbench.item.status", "SUBMITTED")
    b.click(section, "lab_manager01", "p5.workbench.handle")
    b.scope_main(section, "lab_manager01")


def assert_workbench_handled(b: Builder, section: str, group: str, code: str) -> None:
    open_workbench(b, section)
    # 工作台加载成功后，按单号验证原待办行移除。借用随后进入待交出分组。
    b.scope_css(section, "lab_manager01",
                f'[data-testid="workbench-page"]:not(:has({workbench_row(group, code)}))')
    b.scope_main(section, "lab_manager01")


def build(mark: str, elements: dict[str, int]) -> Builder:
    b = Builder(mark, elements)
    users = runtime_users()

    def body(text: str) -> str:
        """REQUEST 的 body 是「JSON 文本」而不是对象（平台只认文本，对象会被静默渲染成空框）。"""
        return text

    def key(name: str) -> str:
        """幂等键：MARK 前缀 + 动作 + CASE_RUN_ID（同一 MARK 重复提交也不会撞旧回执）。"""
        return f'{mark}-{name}-${{CASE_RUN_ID}}'

    device_code = f"{mark}-DEV"
    mark_like = sql_like(mark)

    # ================================================================ 板块 0
    sec = "0 基线"
    b.login(sec, DB_SESSION)
    # 预约与借用使用不重叠的运行期时段，保留用例后可跨天直接复跑。
    b.pick(sec, "select cast(timestamp(date_add(curdate(), interval 2 day), '09:00:00') as char) as resv_start, "
           "cast(timestamp(date_add(curdate(), interval 2 day), '11:00:00') as char) as resv_end, "
           "cast(timestamp(date_add(curdate(), interval 3 day), '09:00:00') as char) as borrow_at, "
           "cast(timestamp(date_add(curdate(), interval 5 day), '18:00:00') as char) as due_at",
           ["RESV_START=resv_start", "RESV_END=resv_end", "BORROW_AT=borrow_at", "DUE_AT=due_at"])
    b.pick(sec, "select count(*) as total from asset_device", ["DEV_BASE=total"])
    b.db(sec, "select case when count(*) = :BASE then 1 else 0 end as c from asset_device",
         ["c=1"], ["BASE=DEV_BASE"], name="baseline_device_sentinel")
    b.db(sec, "select count(*) as c from asset_device where asset_code like " + mark_like,
         ["c=0"], name="baseline_no_mark_device")
    b.db(sec, "select count(*) as c from asset_loan where purpose like " + mark_like,
         ["c=0"], name="baseline_no_mark_loan")
    b.db(sec, "select count(*) as c from asset_device_reservation where purpose like " + mark_like,
         ["c=0"], name="baseline_no_mark_reservation")

    b.pick(sec, sql_user_id("student01", users), ["STUDENT_UID=user_id"])
    b.pick(sec, sql_user_id("lab_manager01", users), ["LM_UID=user_id"])
    b.pick(sec, sql_user_id("clerk101", users), ["CLERK_UID=user_id"])
    b.pick(sec, sql_user_id("schclerk", users), ["SCHCLERK_UID=user_id"])
    b.pick(sec, sql_user_id("admin", users), ["ADMIN_UID=user_id"])
    # 实验室与使用部门改为运行期取值（原来写死 lab_id=1 / dept 103）：
    # 取 lab_manager01 名下启用实验室里最小的一个，部门按服务端口径
    # `selectCollegeDeptIdByLab` = asset_college.dept_id，夹具与断言共用同一组变量。
    b.pick(sec, "select lab_id from asset_lab where manager_user_id = :LM and status = '0' "
                "and del_flag = '0' order by lab_id limit 1",
           ["LAB_ID=lab_id"], ["LM=LM_UID"], name="pick_lab")
    b.pick(sec, "select c.dept_id from asset_lab l join asset_college c "
                "on c.college_id = l.college_id and c.del_flag = '0' "
                "where l.lab_id = :LAB", ["DEPT_ID=dept_id"], ["LAB=LAB_ID"], name="pick_dept")
    b.db(sec, "select case when manager_user_id = :LM and status = '0' "
              "then 1 else 0 end as c from asset_lab where lab_id = :LAB",
         ["c=1"], ["LM=LM_UID", "LAB=LAB_ID"], name="lab1_manager")
    b.db(sec, "select case when count(*) = 1 then 1 else 0 end as c from asset_category "
              "where category_id = " + str(CATEGORY_ID) + " and status = '0'",
         ["c=1"], name="category_enabled")
    b.db(sec, "select case when count(*) = 1 then 1 else 0 end as c from sys_dept "
              "where dept_id = :DEPT and status = '0' and del_flag = '0'",
         ["c=1"], ["DEPT=DEPT_ID"], name="department_enabled")

    # ================================================================ 板块 1
    sec = "1 夹具设备与开放范围"
    b.login(sec, "schclerk")
    b.req("schclerk", sec, "POST", "/dev-api/asset/device/legacy-intake", body(
        '{"assetCode": "' + device_code + '",'
        ' "deviceName": "' + mark + ' 数字示波器（P5 Worker 夹具）",'
        ' "categoryId": ' + str(CATEGORY_ID) + ','
        ' "labId": ${LAB_ID},'
        ' "departmentId": ${DEPT_ID},'
        ' "location": "AI-P5-LAB-${LAB_ID}",'
        ' "purchasePrice": 1000.00,'
        ' "statusReason": "IN_STOCK",'
        ' "sourceNote": "' + mark + ' P5 Worker 历史补录依据",'
        ' "remark": "' + mark + ' P5 Worker 夹具，可整批清理"}'),
        "LEGACY_CREATE")
    b.ok("schclerk", sec, "/asset/device/legacy-intake", "POST")
    b.pick(sec, "select device_id from asset_device where asset_code = '" + device_code + "'",
           ["DEVICE_ID=device_id"], name="pick_device")
    b.db(sec, "select case when source_type = 'LEGACY' and lifecycle_status = 'REGISTERED' "
              "and service_status = 'READY' and custody_status = 'RECEIVED' "
              "and device_status = 'IN_STOCK' then 1 else 0 end as c "
              "from asset_device where device_id = :DEV",
         ["c=1"], ["DEV=DEVICE_ID"], name="device_legacy_ready")
    b.db(sec, "select case when lab_id = :LAB and department_id = :DEPT "
              "and category_id = " + str(CATEGORY_ID)
              + " and open_scope = 'LAB' then 1 else 0 end as c "
              "from asset_device where device_id = :DEV",
         ["c=1"], ["DEV=DEVICE_ID", "LAB=LAB_ID", "DEPT=DEPT_ID"],
         name="device_scope_lab_default")

    b.login(sec, "lab_manager01")
    b.req("lab_manager01", sec, "POST",
          "/dev-api/asset/availability/${DEVICE_ID}/open-scope", body(
              '{"openScope": "UNIVERSITY",'
              ' "note": "' + mark + ' P5 Worker 夹具开放范围：全校可申请",'
              ' "idempotencyKey": "' + key("open-scope") + '"}'),
          "OPEN_SCOPE")
    b.ok("lab_manager01", sec, "/open-scope", "POST")
    b.db(sec, "select case when open_scope = 'UNIVERSITY' and open_scope_note like " + mark_like
              + " then 1 else 0 end as c from asset_device where device_id = :DEV",
         ["c=1"], ["DEV=DEVICE_ID"], name="device_scope_university")

    # ================================================================ 板块 2
    sec = "2 学生预约申请"
    b.login(sec, "student01")
    submit_student_form(b, sec, "resv", "/asset/reservations", device_code,
                        "${RESV_START}", "${RESV_END}", mark + " P5 Worker 预约：示波器测时序",
                        "用途不能为空", "asset_device_reservation")
    b.pick(sec, "select reservation_id, reservation_code, version "
                "from asset_device_reservation "
                "where device_id = :DEV and purpose like " + mark_like +
                " order by reservation_id desc limit 1",
           ["RESV_ID=reservation_id", "RESV_CODE=reservation_code", "RESV_VER=version"], ["DEV=DEVICE_ID"],
           name="pick_reservation")
    assert_student_submission(b, sec, "resv", "${RESV_CODE}")
    b.db(sec, "select case when reservation_status = 'SUBMITTED' "
              "and applicant_user_id = :SU and device_id = :DEV "
              "and start_time = :FROM_TIME and end_time = :TO_TIME "
              "and open_scope_snapshot = 'UNIVERSITY' then 1 else 0 end as c "
              "from asset_device_reservation where reservation_id = :RESV",
         ["c=1"], ["RESV=RESV_ID", "SU=STUDENT_UID", "DEV=DEVICE_ID", "FROM_TIME=RESV_START", "TO_TIME=RESV_END"],
         name="reservation_submitted")
    b.pick(sec, "select count(*) as c from asset_device_occupancy where device_id = :DEV",
           ["OCC_BEFORE_RESV=c"], ["DEV=DEVICE_ID"], name="occ_before_resv_decision")

    b.login(sec, "admin")
    b.req("admin", sec, "POST", "/dev-api/asset/reservations/${RESV_ID}/approve", body(
        '{"decision": "APPROVE", "comment": "' + mark + ' admin 负向：系统管理员不应有审批能力",'
        ' "version": ${RESV_VER}, "idempotencyKey": "' + key("admin-resv-approve") + '"}'),
        "ADMIN_RESV_APPROVE")
    b.expect("admin", sec, "/asset/reservations/${RESV_ID}/approve", "403", "POST")
    b.expect_path("admin", sec, "/asset/reservations/${RESV_ID}/approve",
                  "data.errorCode", "ASSET_FORBIDDEN", "POST")
    b.db(sec, "select reservation_status from asset_device_reservation "
              "where reservation_id = :RESV", ["reservation_status=SUBMITTED"],
         ["RESV=RESV_ID"], name="admin_resv_403_state_unchanged")
    b.db(sec, "select case when count(*) = :BEFORE then 1 else 0 end as c "
              "from asset_device_occupancy where device_id = :DEV",
         ["c=1"], ["DEV=DEVICE_ID", "BEFORE=OCC_BEFORE_RESV"],
         name="admin_resv_403_occupancy_unchanged")

    # ================================================================ 板块 3
    sec = "3 负责人从工作台审批预约"
    b.login(sec, "lab_manager01")
    open_pending_item(b, sec, "reservation-approve", "${RESV_CODE}")
    b.wait(sec, "lab_manager01", "p5.resv.detail.page")
    b.click(sec, "lab_manager01", "p5.resv.detail.approve")
    b.scope_dialog(sec, "lab_manager01", "预约审批")
    b.wait(sec, "lab_manager01", "p5.resv.cmd.form")
    b.input(sec, "lab_manager01", "p5.resv.cmd.comment",
            mark + " 负责人批准：时段与准入资格核对通过")
    b.click(sec, "lab_manager01", "p5.resv.cmd.submit")
    # 说明：P5 页面的 axios POST 在平台响应缓冲里收不到 response 事件（实测 505 的 approve
    # 已落库，但 ASSERT_RESPONSE 等不到 /approve 的响应），所以界面写操作只用
    # 「弹窗关闭 + 状态文案 + ASSERT_DB」三重证据，不再依赖响应缓冲。
    b.wait(sec, "lab_manager01", "p5.resv.cmd.form", kind="hidden")
    b.scope_main(sec, "lab_manager01")
    b.assert_text(sec, "lab_manager01", "p5.resv.detail.status", "已批准")
    b.db(sec, "select case when reservation_status = 'APPROVED' and reviewer_user_id = :LM "
              "then 1 else 0 end as c from asset_device_reservation "
              "where reservation_id = :RESV",
         ["c=1"], ["RESV=RESV_ID", "LM=LM_UID"], name="reservation_approved")
    b.db(sec, "select case when count(*) = 1 then 1 else 0 end as c "
              "from asset_device_occupancy where device_id = :DEV "
              "and source_type = 'RESERVATION' and source_id = :RESV "
              "and occupancy_status = 'ACTIVE' and release_seq = 0",
         ["c=1"], ["DEV=DEVICE_ID", "RESV=RESV_ID"], name="reservation_occupancy_active")
    b.pick(sec, "select count(*) as c from asset_device_occupancy where device_id = :DEV",
           ["OCC_AFTER_RESV=c"], ["DEV=DEVICE_ID"], name="occ_after_resv_approved")
    assert_workbench_handled(b, sec, "reservation-approve", "${RESV_CODE}")

    # ================================================================ 板块 4
    sec = "4 学生借用申请"
    b.login(sec, "student01")
    submit_student_form(b, sec, "loan", "/asset/loan", device_code,
                        "${BORROW_AT}", "${DUE_AT}", mark + " P5 Worker 借用：带回实验室做长时测试",
                        "借用用途不能为空", "asset_loan")
    b.pick(sec, "select loan_id, loan_code, version from asset_loan "
                "where device_id = :DEV and purpose like " + mark_like +
                " order by loan_id desc limit 1",
           ["LOAN_ID=loan_id", "LOAN_CODE=loan_code", "LOAN_VER=version"], ["DEV=DEVICE_ID"],
           name="pick_loan")
    assert_student_submission(b, sec, "loan", "${LOAN_CODE}")
    b.db(sec, "select case when loan_status = 'SUBMITTED' and borrower_user_id = :SU "
              "and device_id = :DEV and open_scope_snapshot = 'UNIVERSITY' "
              "and borrow_time = :FROM_TIME and expected_return_time = :TO_TIME "
              "then 1 else 0 end as c from asset_loan where loan_id = :LOAN",
         ["c=1"], ["LOAN=LOAN_ID", "SU=STUDENT_UID", "DEV=DEVICE_ID", "FROM_TIME=BORROW_AT", "TO_TIME=DUE_AT"],
         name="loan_submitted")
    b.pick(sec, "select count(*) as c from asset_device_occupancy where device_id = :DEV",
           ["OCC_BEFORE_LOAN=c"], ["DEV=DEVICE_ID"], name="occ_before_loan_decision")

    b.login(sec, "admin")
    b.req("admin", sec, "POST", "/dev-api/asset/loans/${LOAN_ID}/approve", body(
        '{"decision": "APPROVE", "comment": "' + mark + ' admin 负向：不应有权审批借用",'
        ' "version": ${LOAN_VER}, "idempotencyKey": "' + key("admin-loan-approve") + '"}'),
        "ADMIN_LOAN_APPROVE")
    b.expect("admin", sec, "/asset/loans/${LOAN_ID}/approve", "403", "POST")
    b.expect_path("admin", sec, "/asset/loans/${LOAN_ID}/approve",
                  "data.errorCode", "ASSET_FORBIDDEN", "POST")
    b.db(sec, "select loan_status from asset_loan where loan_id = :LOAN",
         ["loan_status=SUBMITTED"], ["LOAN=LOAN_ID"], name="admin_loan_403_state_unchanged")
    b.db(sec, "select case when count(*) = :BEFORE then 1 else 0 end as c "
              "from asset_device_occupancy where device_id = :DEV",
         ["c=1"], ["DEV=DEVICE_ID", "BEFORE=OCC_BEFORE_LOAN"],
         name="admin_loan_403_occupancy_unchanged")

    # ================================================================ 板块 5
    sec = "5 负责人从工作台审批借用"
    b.login(sec, "lab_manager01")
    open_pending_item(b, sec, "loan-submit", "${LOAN_CODE}")
    b.wait(sec, "lab_manager01", "p5.loan.detail.page")
    b.click(sec, "lab_manager01", "p5.loan.detail.approve")
    b.scope_dialog(sec, "lab_manager01", "借用审批")
    b.wait(sec, "lab_manager01", "p5.loan.decision.form")
    b.input(sec, "lab_manager01", "p5.loan.decision.comment",
            mark + " 负责人批准：用途明确、时段无冲突")
    b.click(sec, "lab_manager01", "p5.loan.decision.submit")
    b.wait(sec, "lab_manager01", "p5.loan.decision.form", kind="hidden")
    b.scope_main(sec, "lab_manager01")
    b.assert_text(sec, "lab_manager01", "p5.loan.detail.status", "已批准")
    b.db(sec, "select case when loan_status = 'APPROVED' and approver_user_id = :LM "
              "then 1 else 0 end as c from asset_loan where loan_id = :LOAN",
         ["c=1"], ["LOAN=LOAN_ID", "LM=LM_UID"], name="loan_approved")
    b.db(sec, "select case when count(*) = 1 then 1 else 0 end as c "
              "from asset_device_occupancy where device_id = :DEV "
              "and source_type = 'LOAN' and source_id = :LOAN "
              "and occupancy_status = 'ACTIVE' and release_seq = 0 and physical = 1",
         ["c=1"], ["DEV=DEVICE_ID", "LOAN=LOAN_ID"], name="loan_occupancy_physical_active")
    b.pick(sec, "select version from asset_loan where loan_id = :LOAN",
           ["LOAN_VER=version"], ["LOAN=LOAN_ID"], name="pick_loan_version_approved")
    b.pick(sec, "select count(*) as c from asset_device_occupancy where device_id = :DEV",
           ["OCC_AFTER_APPROVE=c"], ["DEV=DEVICE_ID"], name="occ_after_loan_approved")
    assert_workbench_handled(b, sec, "loan-submit", "${LOAN_CODE}")
    b.scope_css(sec, "lab_manager01", workbench_row("loan-handover", "${LOAN_CODE}"))
    b.assert_text(sec, "lab_manager01", "p5.workbench.item.status", "APPROVED")
    b.scope_main(sec, "lab_manager01")

    b.login(sec, "admin")
    b.req("admin", sec, "POST", "/dev-api/asset/loans/${LOAN_ID}/handover", body(
        '{"recipientUserId": ${STUDENT_UID},'
        ' "accessoryCheck": "' + mark + ' admin 负向：不应有权登记交出",'
        ' "version": ${LOAN_VER}, "idempotencyKey": "' + key("admin-handover") + '"}'),
        "ADMIN_HANDOVER")
    b.expect("admin", sec, "/asset/loans/${LOAN_ID}/handover", "403", "POST")
    b.expect_path("admin", sec, "/asset/loans/${LOAN_ID}/handover",
                  "data.errorCode", "ASSET_FORBIDDEN", "POST")
    b.db(sec, "select loan_status from asset_loan where loan_id = :LOAN",
         ["loan_status=APPROVED"], ["LOAN=LOAN_ID"], name="admin_handover_403_state_unchanged")
    b.db(sec, "select count(*) as c from asset_loan_handover where loan_id = :LOAN",
         ["c=0"], ["LOAN=LOAN_ID"], name="admin_handover_403_no_handover_row")
    b.db(sec, "select case when count(*) = :AFTER then 1 else 0 end as c "
              "from asset_device_occupancy where device_id = :DEV",
         ["c=1"], ["DEV=DEVICE_ID", "AFTER=OCC_AFTER_APPROVE"],
         name="admin_handover_403_occupancy_unchanged")

    # ================================================================ 板块 6
    sec = "6 学院资产员页面经办交出"
    b.login(sec, "clerk101")
    # OPEN 的 path 不允许带查询串（submit 校验会报 VALIDATION_ERROR），所以不直接开
    # /asset/handover?loanId=…，而是打开列表 → 按资产编码筛到本单 → 点行内「经办交出」。
    b.open(sec, "clerk101", "/asset/handover")
    b.wait(sec, "clerk101", "p5.handover.page")
    b.input(sec, "clerk101", "p5.handover.filter", device_code)
    b.click(sec, "clerk101", "p5.handover.search")
    b.wait_fixed(sec, "clerk101", 1200)
    b.scope_css(sec, "clerk101", f'.el-table__row:has-text("{device_code}")')
    b.wait(sec, "clerk101", "p5.handover.open")
    b.click(sec, "clerk101", "p5.handover.open")
    b.scope_dialog(sec, "clerk101", "经办交出")
    b.wait(sec, "clerk101", "p5.handover.form")
    b.wait(sec, "clerk101", "p5.handover.submit")
    b.input(sec, "clerk101", "p5.handover.accessories",
            mark + " 配件齐全：电源线 2 根、探头 2 支、说明书 1 份")
    b.input(sec, "clerk101", "p5.handover.note",
            mark + " 交接地点实验室 A301，外观完好无磕碰")
    b.click(sec, "clerk101", "p5.handover.submit")
    b.wait(sec, "clerk101", "p5.handover.form", kind="hidden")
    b.scope_main(sec, "clerk101")
    b.db(sec, "select case when loan_status = 'HANDOVER_PENDING' "
              "and handover_by_user_id = :CLERK and recipient_user_id = :SU "
              "and receive_time is null then 1 else 0 end as c "
              "from asset_loan where loan_id = :LOAN",
         ["c=1"], ["LOAN=LOAN_ID", "CLERK=CLERK_UID", "SU=STUDENT_UID"],
         name="loan_handover_pending")
    b.db(sec, "select case when count(*) = 1 then 1 else 0 end as c "
              "from asset_loan_handover where loan_id = :LOAN "
              "and handover_by = :CLERK and recipient_user_id = :SU",
         ["c=1"], ["LOAN=LOAN_ID", "CLERK=CLERK_UID", "SU=STUDENT_UID"],
         name="handover_row_two_people")
    b.pick(sec, "select version from asset_loan where loan_id = :LOAN",
           ["LOAN_VER=version"], ["LOAN=LOAN_ID"], name="pick_loan_version_handover")

    b.login(sec, "admin")
    b.req("admin", sec, "POST", "/dev-api/asset/loans/${LOAN_ID}/receive", body(
        '{"decision": "RECEIVE", "comment": "' + mark + ' admin 负向：不应有权确认收到",'
        ' "version": ${LOAN_VER}, "idempotencyKey": "' + key("admin-receive") + '"}'),
        "ADMIN_RECEIVE")
    b.expect("admin", sec, "/asset/loans/${LOAN_ID}/receive", "403", "POST")
    b.expect_path("admin", sec, "/asset/loans/${LOAN_ID}/receive",
                  "data.errorCode", "ASSET_FORBIDDEN", "POST")
    b.db(sec, "select case when loan_status = 'HANDOVER_PENDING' and receive_time is null "
              "then 1 else 0 end as c from asset_loan where loan_id = :LOAN",
         ["c=1"], ["LOAN=LOAN_ID"], name="admin_receive_403_state_unchanged")
    b.db(sec, "select count(*) as c from asset_loan_handover where loan_id = :LOAN",
         ["c=1"], ["LOAN=LOAN_ID"], name="admin_receive_403_handover_count_unchanged")

    # ================================================================ 板块 7
    sec = "7 学生本人页面确认收到"
    b.login(sec, "student01")
    b.open(sec, "student01", "/asset/loan-detail/${LOAN_ID}")
    b.wait(sec, "student01", "p5.loan.detail.page")
    b.click(sec, "student01", "p5.loan.detail.receive")
    b.scope_dialog(sec, "student01", "借用人确认收到")
    b.wait(sec, "student01", "p5.loan.receive.form")
    b.input(sec, "student01", "p5.loan.receive.comment",
            mark + " 本人已收到实物，配件与外观核对无误")
    b.click(sec, "student01", "p5.loan.receive.submit")
    b.wait(sec, "student01", "p5.loan.receive.form", kind="hidden")
    b.scope_main(sec, "student01")
    b.assert_text(sec, "student01", "p5.loan.detail.status", "借用中")
    b.db(sec, "select case when loan_status = 'BORROWED' and receive_time is not null "
              "and recipient_user_id = :SU then 1 else 0 end as c "
              "from asset_loan where loan_id = :LOAN",
         ["c=1"], ["LOAN=LOAN_ID", "SU=STUDENT_UID"], name="loan_borrowed")
    b.db(sec, "select device_status from asset_device where device_id = :DEV",
         ["device_status=ON_LOAN"], ["DEV=DEVICE_ID"], name="device_on_loan")
    b.pick(sec, "select version from asset_loan where loan_id = :LOAN",
           ["LOAN_VER=version"], ["LOAN=LOAN_ID"], name="pick_loan_version_borrowed")

    # ================================================================ 板块 8
    sec = "8 学生页面申请归还"
    b.login(sec, "student01")
    b.open(sec, "student01", "/asset/loan-return-request/${LOAN_ID}")
    b.wait(sec, "student01", "p5.return.request.page")
    b.wait(sec, "student01", "p5.return.request.form")
    b.input(sec, "student01", "p5.return.request.note",
            mark + " 设备用完，配件齐全，申请归还给实验室负责人")
    b.click(sec, "student01", "p5.return.request.submit")
    b.wait(sec, "student01", "p5.return.request.form", kind="hidden")
    b.db(sec, "select case when loan_status = 'RETURN_PENDING' "
              "and return_receiver_user_id = :LM and actual_return_time is null "
              "then 1 else 0 end as c from asset_loan where loan_id = :LOAN",
         ["c=1"], ["LOAN=LOAN_ID", "LM=LM_UID"], name="loan_return_pending")
    b.db(sec, "select case when count(*) = 1 then 1 else 0 end as c "
              "from asset_device_occupancy where device_id = :DEV "
              "and source_type = 'LOAN' and source_id = :LOAN "
              "and occupancy_status = 'ACTIVE' and release_seq = 0",
         ["c=1"], ["DEV=DEVICE_ID", "LOAN=LOAN_ID"], name="return_request_keeps_occupancy")
    b.db(sec, "select case when count(*) = 1 then 1 else 0 end as c "
              "from asset_loan_return_inspection where loan_id = :LOAN "
              "and inspection_status = 'PENDING' and receiver_user_id = :LM",
         ["c=1"], ["LOAN=LOAN_ID", "LM=LM_UID"], name="inspection_pending_receiver")

    # ================================================================ 板块 9
    sec = "9 负责人页面归还核验"
    b.login(sec, "lab_manager01")
    b.open(sec, "lab_manager01", "/asset/loan-return-receive/${LOAN_ID}")
    b.wait(sec, "lab_manager01", "p5.return.receive.page")
    b.wait(sec, "lab_manager01", "p5.return.receive.form")
    # 核验结论默认 PASS；「实物已收到」是只读标签（PASS 由服务端换算 physicalReceived=true），
    # 必填的是配件情况与外观/功能两项，先填再提交。
    b.input(sec, "lab_manager01", "p5.return.receive.accessories",
            mark + " 配件齐全：电源线 2 根、探头 2 支、说明书 1 份")
    b.input(sec, "lab_manager01", "p5.return.receive.condition",
            mark + " 外观无损伤，开机自检通过，功能正常")
    b.click(sec, "lab_manager01", "p5.return.receive.submit")
    b.wait(sec, "lab_manager01", "p5.return.receive.form", kind="hidden")
    b.db(sec, "select case when loan_status = 'RETURNED' and actual_return_time is not null "
              "and return_received_at is not null and return_receiver_user_id = :LM "
              "then 1 else 0 end as c from asset_loan where loan_id = :LOAN",
         ["c=1"], ["LOAN=LOAN_ID", "LM=LM_UID"], name="loan_returned")
    b.db(sec, "select case when count(*) = 1 then 1 else 0 end as c "
              "from asset_device_occupancy where device_id = :DEV "
              "and source_type = 'LOAN' and source_id = :LOAN "
              "and occupancy_status = 'RELEASED' and release_seq = occupancy_id",
         ["c=1"], ["DEV=DEVICE_ID", "LOAN=LOAN_ID"], name="loan_occupancy_released")
    b.db(sec, "select case when service_status = 'READY' and device_status = 'IN_USE' "
              "then 1 else 0 end as c from asset_device where device_id = :DEV",
         ["c=1"], ["DEV=DEVICE_ID"], name="device_ready_in_use")
    b.db(sec, "select case when count(*) = 1 then 1 else 0 end as c "
              "from asset_loan_return_inspection where loan_id = :LOAN "
              "and inspection_status = 'PASSED' and physical_received = 1 "
              "and receiver_user_id = :LM",
         ["c=1"], ["LOAN=LOAN_ID", "LM=LM_UID"], name="inspection_passed")

    # ================================================================ 板块 10
    sec = "10 终局与清点"
    b.db(sec, "select reservation_status from asset_device_reservation "
              "where reservation_id = :RESV", ["reservation_status=APPROVED"],
         ["RESV=RESV_ID"], name="reservation_final_approved")
    b.db(sec, "select case when count(*) = 1 then 1 else 0 end as c "
              "from asset_device_occupancy where device_id = :DEV "
              "and source_type = 'RESERVATION' and source_id = :RESV "
              "and occupancy_status = 'ACTIVE' and release_seq = 0",
         ["c=1"], ["DEV=DEVICE_ID", "RESV=RESV_ID"], name="reservation_occupancy_final")
    # A19 起同院借用也走审批实例，节点事件是 `APPROVE_FROM_LAB`（旧口径 `APPROVE` 不再写）；
    # 用 left(action, 7) 而不是 `like 'APPROVE%'`——ASSERT_DB 的 SQL 里裸 `%` 会被 pymysql
    # 当成参数占位符（坑表第 18 条），只能绕开。
    b.db(sec, "select count(distinct action) as c from asset_use_event "
              "where biz_type = 'LOAN' and biz_id = :LOAN "
              "and (left(action, 7) = 'APPROVE' or action in ('CREATE','HANDOVER','RECEIVE',"
              "'RETURN_REQUEST','RETURN_RECEIVED'))",
         ["c=6"], ["LOAN=LOAN_ID"], name="loan_use_events_six")
    b.db(sec, "select case when handover_by_user_id = :CLERK "
              "and recipient_user_id = :SU and return_receiver_user_id = :LM "
              "and receive_time is not null and actual_return_time is not null "
              "then 1 else 0 end as c from asset_loan where loan_id = :LOAN",
         ["c=1"], ["LOAN=LOAN_ID", "CLERK=CLERK_UID", "SU=STUDENT_UID", "LM=LM_UID"],
         name="loan_three_party_uids")
    b.db(sec, "select count(*) as c from asset_device where asset_code like " + mark_like,
         ["c=1"], name="mark_device_count_one")

    b.pick(sec, "select l.loan_status, l.handover_by_user_id, l.recipient_user_id, "
                "l.return_receiver_user_id, "
                "case when l.receive_time is null then 0 else 1 end as has_receive, "
                "case when l.actual_return_time is null then 0 else 1 end as has_return, "
                "d.service_status, d.device_status, r.reservation_status, "
                "(select count(*) from asset_use_event e "
                " where e.biz_type = 'LOAN' and e.biz_id = l.loan_id) as event_count "
                "from asset_loan l "
                "join asset_device d on d.device_id = l.device_id "
                "join asset_device_reservation r on r.reservation_id = :RESV "
                "where l.loan_id = :LOAN",
           ["F_LOAN_STATUS=loan_status", "F_HANDOVER_BY=handover_by_user_id",
            "F_RECIPIENT=recipient_user_id", "F_RETURN_RECEIVER=return_receiver_user_id",
            "F_HAS_RECEIVE=has_receive", "F_HAS_RETURN=has_return",
            "F_SERVICE_STATUS=service_status", "F_DEVICE_STATUS=device_status",
            "F_RESV_STATUS=reservation_status", "F_EVENT_COUNT=event_count"],
           ["LOAN=LOAN_ID", "RESV=RESV_ID"], name="final_state")
    b.pick(sec, "select "
                "(select count(*) from asset_device_occupancy o "
                " where o.device_id = :DEV and o.source_type = 'LOAN' "
                " and o.source_id = :LOAN and o.occupancy_status = 'RELEASED' "
                " and o.release_seq = o.occupancy_id) as loan_released, "
                "(select count(*) from asset_device_occupancy o2 "
                " where o2.device_id = :DEV and o2.source_type = 'RESERVATION' "
                " and o2.source_id = :RESV) as resv_occ",
           ["F_LOAN_RELEASED=loan_released", "F_RESV_OCC=resv_occ"],
           ["DEV=DEVICE_ID", "LOAN=LOAN_ID", "RESV=RESV_ID"], name="final_occupancy")
    return b


# ---------------------------------------------------------------- 提交与轮询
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
    """提交前自检：服务端 validate_steps 能过、占位符与内置变量不冲突。"""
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
    sections = list(dict.fromkeys(s.get("section") for s in stored if s.get("section")))
    return {
        "caseId": case_id,
        "stepCount": len(stored),
        "placeholders": sum(json.dumps(s.get("params") or {}, ensure_ascii=False).count("${")
                            for s in stored),
        "keywordCounts": {code: sum(1 for s in stored if s["keyword_code"] == code)
                          for code in sorted({s["keyword_code"] for s in stored})},
        "sections": sections,
        "sessions": sorted({s.get("session") for s in stored}),
        "validate": "OK",
    }


def create_task(case_id: int) -> int:
    idem = "p5-worker-" + str(int(time.time()))
    task = call("POST", "/tasks",
                json={"project_id": PROJECT_ID, "case_ids": [case_id], "repeat": 1},
                headers={"Idempotency-Key": idem})
    return int(task["id"])


def do_submit(task_id: int) -> None:
    """提交任务：平台在这一步才把步骤冻结成 task_case.snapshot。"""
    call("POST", f"/tasks/{task_id}/submit", json={})


def verify_frozen(task_id: int) -> dict:
    conn = platform_db()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT snapshot FROM task_case WHERE task_id=%s ORDER BY case_no",
                        (task_id,))
            rows = cur.fetchall()
    finally:
        conn.close()
    if not rows:
        raise RuntimeError(f"任务 {task_id} 没有冻结用例快照")
    raw = rows[0]["snapshot"]
    case = json.loads(raw) if isinstance(raw, (str, bytes, bytearray)) else raw
    steps = case["steps"]
    problems: list[str] = []
    if [s["step_no"] for s in steps] != list(range(1, len(steps) + 1)):
        problems.append("步骤号不连续")
    logins = [s for s in steps if s["keyword_code"] == "LOGIN"]
    for item in logins:
        cfg = item.get("login") or {}
        for field in ("username", "password", "submit", "success"):
            if not cfg.get(field) or not cfg[field].get("locator_value"):
                problems.append(f"LOGIN 第 {item['step_no']} 步缺少 {field} 冻结元素")
    if any("${" in json.dumps(s.get("params") or {}, ensure_ascii=False) for s in logins):
        problems.append("LOGIN 步骤不该含占位符")
    def needs_element(item: dict) -> bool:
        code = item["keyword_code"]
        if code in ("CLICK", "INPUT", "ASSERT"):
            return True
        if code == "WAIT":
            # 只有 visible/hidden 需要元素；fixed / url_contains / load_state 不需要
            return (item.get("params") or {}).get("kind") in ("visible", "hidden")
        return False

    missing_element = [s["step_no"] for s in steps if needs_element(s) and not s.get("element")]
    if missing_element:
        problems.append(f"界面步骤缺少冻结元素：{missing_element[:8]}")
    return {
        "taskId": task_id,
        "caseId": case.get("id"),
        "caseRunId": case.get("case_run_id"),
        "stepCount": len(steps),
        "loginCount": len(logins),
        "loginRoles": [s["login"]["role"] for s in logins],
        "sessions": sorted({s.get("session") for s in steps}),
        "sections": list(dict.fromkeys(s["section"] for s in steps if s["section"])),
        "keywordCounts": {code: sum(1 for s in steps if s["keyword_code"] == code)
                          for code in sorted({s["keyword_code"] for s in steps})},
        "problems": problems,
    }


def poll_task(task_id: int, timeout_s: int = 2400) -> dict:
    deadline = time.time() + timeout_s
    last: dict = {}
    while time.time() < deadline:
        last = call("GET", f"/tasks/{task_id}")
        status = (last.get("status") or "").upper()
        if status in ("PASSED", "FAILED", "ERROR", "CANCELLED", "COMPLETED"):
            break
        time.sleep(5)
    results = call("GET", f"/tasks/{task_id}/results")
    return {"task": last, "results": results}


def lease_timing(task_id: int) -> dict:
    """租约耗时（只读平台库；字段语义见 P4 脚本同名函数）。"""
    conn = platform_db()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT id, environment_id, snapshot_code, started_at, ready_at, "
                        "released_at, restore_ms, result, detail FROM environment_lease "
                        "WHERE task_id=%s ORDER BY id", (task_id,))
            rows = cur.fetchall()
    finally:
        conn.close()
    out = []
    for row in rows:
        detail = row.get("detail")
        if isinstance(detail, (str, bytes, bytearray)):
            try:
                detail = json.loads(detail)
            except ValueError:
                detail = {"raw": str(detail)}
        started, ready, released = row["started_at"], row["ready_at"], row["released_at"]
        out.append({
            "leaseId": row["id"],
            "environmentId": row["environment_id"],
            "snapshot": row["snapshot_code"],
            "result": row["result"],
            "startedAt": str(started),
            "readyAt": str(ready),
            "releasedAt": str(released),
            "acquireRestoreMs": int((ready - started).total_seconds() * 1000) if ready else None,
            "releaseRestoreMs": row["restore_ms"],
            "leaseHoldMs": int((released - started).total_seconds() * 1000) if released else None,
            "caseRestores": (detail or {}).get("case_restores"),
            "lastCaseRestoreMs": (detail or {}).get("last_restore_ms"),
        })
    return {"leases": out}


def summarize(out: dict, named: dict[str, int], b: Builder) -> dict:
    results = out["results"]
    cases = results.get("cases") or []
    steps = [s for c in cases for s in (c.get("steps") or [])]
    counts = {"total": len(steps),
              "passed": sum(1 for s in steps if s.get("status") == "PASS"),
              "failed": sum(1 for s in steps if s.get("status") == "FAIL"),
              "skipped": sum(1 for s in steps if s.get("status") == "SKIPPED")}
    failures = [{"stepNo": s.get("step_no"), "keyword": s.get("keyword_code"),
                 "section": s.get("section"), "errorCode": s.get("error_code"),
                 "message": s.get("message")}
                for s in steps if s.get("status") in ("FAIL", "SKIPPED")]
    by_no = {s.get("step_no"): s for s in steps}
    finals: dict[str, dict] = {}
    for label, no in named.items():
        step = by_no.get(no)
        if not step:
            continue
        evidence = step.get("evidence") or {}
        db = evidence.get("db") or {}
        pick = evidence.get("pick") or {}
        planned = b.steps[no - 1]["params"]
        finals[label] = {
            "stepNo": no,
            "kind": step.get("keyword_code"),
            "section": step.get("section"),
            "status": step.get("status"),
            "sql": db.get("sql") or pick.get("sql") or planned.get("sql"),
            "rows": db.get("rows") if db else pick.get("picked"),
            "expect": planned.get("expect"),
            "expectRows": planned.get("expect_rows"),
            "attempts": db.get("attempts"),
        }
    sections = []
    planned_sections = [b.steps[i - 1]["section"] for i in range(1, len(b.steps) + 1)] or \
                       [s.get("section") for s in steps]
    for name in dict.fromkeys(planned_sections):
        items = [s for s in steps if s.get("section") == name]
        sections.append({
            "section": name,
            "steps": len(items),
            "passed": sum(1 for s in items if s.get("status") == "PASS"),
            "failed": sum(1 for s in items if s.get("status") in ("FAIL", "SKIPPED")),
            "assertDb": sum(1 for s in items if s.get("keyword_code") == "ASSERT_DB"),
            "pageActions": sum(1 for s in items
                               if s.get("keyword_code") in ("CLICK", "INPUT")
                               and s.get("section") not in ("0 基线",)),
        })
    case_results = [{
        "caseNo": c.get("case_no"),
        "caseName": c.get("case_name"),
        "status": c.get("status"),
        "errorCode": c.get("error_code"),
        "message": c.get("message"),
        "durationMs": c.get("duration_ms"),
    } for c in cases]
    return {"counts": counts, "failures": failures, "sections": sections,
            "caseResults": case_results, "finalAssertions": finals}


def slim_results(out: dict) -> dict:
    """证据瘦身：去掉每步重复的 snapshot 全量（几 MB），保留判定所需字段与 evidence。"""
    results = out["results"]
    cases = []
    for case in results.get("cases") or []:
        steps = []
        for step in case.get("steps") or []:
            steps.append({
                "step_no": step.get("step_no"),
                "keyword_code": step.get("keyword_code"),
                "section": step.get("section"),
                "session": (step.get("evidence") or {}).get("session"),
                "status": step.get("status"),
                "error_code": step.get("error_code"),
                "message": step.get("message"),
                "duration_ms": step.get("duration_ms"),
                "current_url": step.get("current_url"),
                "evidence": step.get("evidence"),
            })
        cases.append({
            "case_no": case.get("case_no"),
            "case_name": case.get("case_name"),
            "case_run_id": case.get("case_run_id"),
            "status": case.get("status"),
            "error_code": case.get("error_code"),
            "message": case.get("message"),
            "duration_ms": case.get("duration_ms"),
            "steps": steps,
        })
    return {"cases": cases, "summary": results.get("summary"),
            "quality": results.get("quality")}


def write_evidence(task_id: int, payload: dict) -> Path:
    EVIDENCE.mkdir(parents=True, exist_ok=True)
    path = EVIDENCE / f"worker-p5-task{task_id}.json"
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, default=str),
                    encoding="utf-8")
    return path


def slim_task(task: dict) -> dict:
    """只留任务结论字段：`GET /tasks/{id}` 里那份 snapshot 会把冻结元素（含登录框定义）
    整份抄进证据，既冗余又容易被误读成"存了口令"。凭据只应在平台 secrets 里。"""
    keep = ("id", "status", "project_id", "run_id", "case_ids", "repeat_count",
            "created_at", "started_at", "finished_at", "error_code", "message",
            "quality_status", "progress")
    return {k: task.get(k) for k in keep}


def assemble(task_id: int, case_id: int | None, frozen: dict | None, mark: str | None) -> dict:
    """把「任务终态 + 每步结果 + 终局断言实取值 + 租约耗时」拼成证据。"""
    out = {"task": call("GET", f"/tasks/{task_id}"),
           "results": call("GET", f"/tasks/{task_id}/results")}
    # 步骤表是 MARK 的纯函数（时间是唯一变化量，不影响步骤数与命名映射）：
    # 用同一个 MARK 重建一份带名字的步骤表，就能把「第几步是哪条断言」还原出来。
    rebuilt = build(mark, ensure_elements(ensure_pages())) if mark else Builder("", {})
    named = rebuilt.named if frozen and len(rebuilt.steps) == frozen["stepCount"] else {}
    return {
        "kind": "worker-p5-run",
        "generatedAt": datetime.now().isoformat(timespec="seconds"),
        "mark": mark,
        "caseId": case_id,
        "frozen": frozen,
        "task": slim_task(out["task"]),
        "lease": lease_timing(task_id),
        "summary": summarize(out, named, rebuilt),
        "results": slim_results(out),
    }


def print_report(payload: dict, path: Path) -> None:
    task = payload["task"]
    summary = payload["summary"]
    counts = summary["counts"]
    print(json.dumps({
        "taskId": task.get("id"),
        "status": task.get("status"),
        "startedAt": task.get("started_at"),
        "finishedAt": task.get("finished_at"),
        "caseId": payload.get("caseId"),
        "mark": payload.get("mark"),
        "caseResults": summary["caseResults"],
        "steps": counts,
        "lease": payload.get("lease"),
        "evidence": str(path),
    }, ensure_ascii=False, indent=2, default=str))
    for item in summary["sections"]:
        print(f"  [{item['section']}] steps={item['steps']} pass={item['passed']} "
              f"fail={item['failed']} assertDb={item['assertDb']} pageActions={item['pageActions']}")
    for item in summary["failures"][:40]:
        print(f"  FAIL step {item['stepNo']} {item['keyword']} {item['section']} "
              f"{item['errorCode']} {str(item['message'])[:220]}")
    for label, item in summary["finalAssertions"].items():
        print(f"  · {label} (step {item['stepNo']}) expect={item['expect']} "
              f"rows={json.dumps(item['rows'], ensure_ascii=False, default=str)[:220]}")


def mark_of_task(task_id: int) -> str | None:
    conn = platform_db()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT snapshot FROM task_case WHERE task_id=%s", (task_id,))
            row = cur.fetchone()
    finally:
        conn.close()
    if not row:
        return None
    raw = row["snapshot"]
    text = raw if isinstance(raw, str) else json.dumps(raw, ensure_ascii=False)
    start = text.find("AI_AUTO_TEST_AREDESIGN_P5W")
    return text[start:start + len("AI_AUTO_TEST_AREDESIGN_P5W") + 6] if start >= 0 else None


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--mark", default=None,
                        help="复用上一轮的 MARK（默认 AI_AUTO_TEST_AREDESIGN_P5W + 6 位随机）")
    parser.add_argument("--timeout", type=int, default=2400)
    parser.add_argument("--no-submit", action="store_true", help="只建不提交")
    parser.add_argument("--register-only", action="store_true", help="更新用例，不创建任务")
    parser.add_argument("--submit-task", type=int, default=None, help="提交已冻结的任务")
    parser.add_argument("--rebuild-evidence", type=int, default=None, metavar="TASK_ID",
                        help="不重跑，只用平台记录（任务 + 步骤结果 + 租约）重写证据 JSON")
    args = parser.parse_args()

    if args.rebuild_evidence:
        frozen = verify_frozen(args.rebuild_evidence)
        mark = args.mark or mark_of_task(args.rebuild_evidence)
        payload = assemble(args.rebuild_evidence, frozen.get("caseId"), frozen, mark)
        path = write_evidence(args.rebuild_evidence, payload)
        print_report(payload, path)
        return

    if args.submit_task:
        do_submit(args.submit_task)
        frozen = verify_frozen(args.submit_task)
        if frozen["problems"]:
            raise SystemExit("冻结快照自检失败：" + "；".join(frozen["problems"]))
        poll_task(args.submit_task, args.timeout)
        mark = args.mark or mark_of_task(args.submit_task)
        payload = assemble(args.submit_task, frozen.get("caseId"), frozen, mark)
        path = write_evidence(args.submit_task, payload)
        print_report(payload, path)
        return

    mark = args.mark or ("AI_AUTO_TEST_AREDESIGN_P5W" + f"{secrets.randbelow(10 ** 6):06d}")
    pages = ensure_pages()
    elements = ensure_elements(pages)
    identities = ensure_identities()
    print("pages", len(pages), "elements", len(elements), "identities", len(identities))

    case_id = ensure_case()
    builder = build(mark, elements)
    put_steps(case_id, builder.steps)
    print("case", case_id, "steps", len(builder.steps), "mark", mark)
    print("preflight", json.dumps(preflight(case_id), ensure_ascii=False))
    if args.register_only:
        return

    task_id = create_task(case_id)
    print("task", task_id, "(已建，未提交；冻结发生在 submit)")
    if args.no_submit:
        return

    do_submit(task_id)
    frozen = verify_frozen(task_id)
    print("frozen", json.dumps(frozen, ensure_ascii=False))
    if frozen["problems"]:
        raise SystemExit("冻结快照自检失败：" + "；".join(frozen["problems"]))

    poll_task(task_id, args.timeout)
    payload = assemble(task_id, case_id, frozen, mark)
    path = write_evidence(task_id, payload)
    print_report(payload, path)


if __name__ == "__main__":
    main()
