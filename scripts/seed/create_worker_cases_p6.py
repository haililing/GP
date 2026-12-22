"""P6 平台 Worker 正式写操作验收：借出中报修 → 初诊/费用 → 指派 → 开工 → 费用变更重批 → 提交完成
→ 验收退回返工 → 返工再开工 → 独立验收通过。

这条用例在验什么
--------------
P6 契约（`docs/sut-a-redesign/implementation-plan.md`「P6 契约」）要求：
「报修不丢失实物责任，预算可追溯，维修/保养/校准都能独立复核；旧维修完结直改报废或随意恢复可用已封」。

所以本用例不搭平台侧假数据，而是在 env_a 上用真实账号把整条链跑一遍：

    schclerk 历史补录一台夹具设备（legacy-intake，来源 LEGACY）
    → lab_manager01 把开放范围调成 UNIVERSITY（LAB 默认要成员关系，学生没有）
    → student01 申请借用 → lab_manager01 批准 → clerk101 经办交出 → student01 确认收到
      （「借出中」这个状态是 A20 的前提：报修必须在借用人手上发生）
    → lab_manager01 在【维修工单页】点「报修登记」→ 选夹具设备 → 填故障 → 提交（PENDING + FAULT_REPORTED；
      实物责任人仍是借用人 student01）
    → 同一设备再报修一次：弹窗就地显示「已有未结维修工单」（409 的页面文案），且没有第二张单
    → admin 初诊 403（工单仍 PENDING）
    → lab_manager01 在【详情抽屉】点「受理初诊」→ INTERNAL / 预计 5000 / 交回维修 → WAIT_BUDGET
    → admin 费用审批 403（费用版本仍 SUBMITTED）
    → appr101 在【详情抽屉】点「费用审批」→ APPROVE → 费用已批准，工单进「待指派」
    → asset_mgr 在【指派维修人】弹窗指派 technician01 并勾「交回维修」→ ASSIGNED
    → technician02 调 start：403（非当前指派人）
    → student01 申请归还 → lab_manager01 核验 PASS（设备回库；FAULT_REPORTED 限制必须仍在）
    → technician01 在【详情抽屉】点「开始维修」→ IN_PROGRESS（建 MAINTENANCE 实物占用）
    → lab_manager01 点「变更费用」6000 → v1 SUPERSEDED + v2 SUBMITTED → appr101 重批 → v2 APPROVED
    → technician01 点「提交维修完成」实际费用 5000 → WAIT_ACCEPTANCE
    → admin 独立验收 403（验收轮次仍 0）
    → lab_manager01 点「独立验收」选 REWORK 写意见 → REWORK（rework_count=1、round=1、限制保留）
    → technician01 再「开始维修」→ 再「提交维修完成」
    → lab_manager01 再「独立验收」选 PASS → COMPLETED（round=2、限制解除、占用释放、设备回 READY）
    → 终局 ASSERT_DB：状态/轮次/返工人数/费用两版本/限制/占用/设备/借用单逐项对账。

为什么每个 id 都在运行期取
-----------------------
Worker 租用 env_a 时 `env_service.acquire()` 会把库恢复成 `snapshot_v1`，脚本提交前写进库的东西会被
恢复掉。所以链条里每个 id 都在**运行期**产生：一律 `PICK_DATA`（按 MARK 谓词回查）拿变量，再以
`${VAR}` 注入后续请求，不写死任何运行期 id。

界面与接口的分工
--------------
* **页面点击**（P6 的 8 个真实决定）：报修登记、重复报修负向、初诊受理、费用审批、指派维修人、
  开始维修、变更费用、提交维修完成、独立验收（REWORK 与 PASS 各一次）。每一步都是
  OPEN → SCOPE 行 → CLICK 详情 → SCOPE 抽屉 → CLICK 动作 → SCOPE 弹窗 → 填表 → CLICK 提交，
  之后用 `ASSERT_DB` 证明真的落库、用抽屉里的状态标签证明页面自己也变了。
* **接口**：夹具建档、开放范围、借出四步与归还两步（前置数据，任务书允许走接口）、
  以及 4 条 admin/非指派人的负向（他们打开业务页根本到不了那一步：admin 没有 A 业务菜单，
  technician02 的工单列表按指派过滤、详情 404）。

三个现场事实（2026-12-07 核实，写进用例是为了下次别再猜）
---------------------------------------------------
1) 维修工单页的真实路由是 `/maintenance/order`（菜单 2200 path=`maintenance`），
   不是 `/asset/maintenance/order`；后者会落到 404 兜底路由。
2) `GET /asset/people/options?purpose=repair` 的 `@PreAuthorize` 额外要求
   `admin` 或 `asset_manager` 角色。lab_manager 有这个接口的 perms 却仍然 403，
   于是「初诊受理」弹窗里的「指派维修人」下拉对 lab_manager 是空的（页面还会显示加载失败）。
   本用例因此把「初诊」和「指派」拆成两个页面动作：lab_manager01 初诊（不指定人），
   asset_mgr 用「指派维修人」弹窗指派 technician01。这是产品侧待修的口径，
   用例不删断言、也不假装指派成功。
3) 前端页面没有 data-testid（P6 收尾时未加），所以元素定位一律用
   「稳定可见文本 + Element Plus 结构」：动作用 `locator_type=text`，
   输入框/下拉/开关/标签用 CSS 结构定位（`.el-form-item:has-text("标签")` 这类
   带 `:has-text` 的写法只能出现在 SCOPE 里——元素定位的 CSS 要过 cssselect2 校验，
   标准 CSS3 没有 `:has-text`）。

两个平台已知行为（照 P4/P5 的写法绕开）
------------------------------------
1) DB 类步骤（PICK_DATA / ASSERT_DB）必须挂在**已登录并导航过站内页面**的会话上：
   步骤收尾会校验 `origin(page.url) in allowed_origins`，`about:blank` 直接 ORIGIN_NOT_ALLOWED。
   所以 DB 步骤统一跑在最先登录的 student01 会话。
2) `PICK_DATA` 的列值原样写进步骤证据（JSON 列），`decimal` 会让证据序列化炸。
   本用例只取 id / version / count / 状态字符串 / 订单号，金额一律用
   `cast(... as char)` 或 `case when ... then 1 else 0 end`。

SQL 的两条硬约束（platform_app/datasource.py）
--------------------------------------------
* 只允许单条 SELECT，禁止 `; -- /* */ \\ #`；`${}` 拼接被 validation.py 拒绝，值一律 `:NAME` 绑定；
* SQL 文本里的字面 `%` 会被 pymysql 的 `%` 格式化吃掉（params 是 `{}` 而不是 None），
  所以 LIKE 的通配符写 `char(37)`。

标识与清理（AGENTS.md 规则 5）
---------------------------
`MARK = AI_AUTO_TEST_AREDESIGN_P6W + 6 位随机数`，写进 asset_code / deviceName / 故障描述 /
维修措施 / 审批与验收备注 / 指派说明 / 幂等键 / 负向用例说明。
`scripts/verify/sut_a_redesign/clean_worker_p6.py` 先落证据 JSON 再按该谓词删，最后断言
remaining_* 全 0。幂等键额外带 `${CASE_RUN_ID}`，同一 MARK 重复提交不会撞旧回执。

用法：
    # 建/复用用例、写步骤、冻结任务、提交并轮询到终态，结果落证据 JSON
    .venv\\Scripts\\python.exe scripts\\seed\\create_worker_cases_p6.py
    # 只建不提交（先看 preflight）
    .venv\\Scripts\\python.exe scripts\\seed\\create_worker_cases_p6.py --no-submit
    # 提交一个已冻结的任务
    .venv\\Scripts\\python.exe scripts\\seed\\create_worker_cases_p6.py --submit-task 88
    # 复用上一轮的 MARK
    .venv\\Scripts\\python.exe scripts\\seed\\create_worker_cases_p6.py --mark AI_AUTO_TEST_AREDESIGN_P6W123456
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

CASE_NAME = "P6-01 维修报修/费用/返工/独立验收闭环（Worker 写入）"
CASE_DESC = (
    "含真实写操作：schclerk 历史补录夹具设备 → lab_manager01 调开放范围 UNIVERSITY → "
    "student01 借用/负责人批准/经办交出/本人确认（借出中）→ student01 在维修工单页报修（PENDING + FAULT_REPORTED）"
    "→ 同设备重复报修页面显示「已有未结维修工单」→ admin 初诊 403 → lab_manager01 页面初诊（INTERNAL/5000/交回维修）"
    "→ admin 费用审批 403 → appr101 页面审批 APPROVE → asset_mgr 页面指派 technician01 → technician02 开工 403 → "
    "student01 申请归还 + lab_manager01 核验 PASS（限制仍在）→ technician01 页面开始维修 → "
    "lab_manager01 页面变更费用 6000 → appr101 重批 → technician01 页面提交完成 5000 → admin 验收 403 → "
    "lab_manager01 页面验收 REWORK → technician01 返工再开工再提交 → lab_manager01 页面验收 PASS → "
    "终局断言状态/轮次/返工人数/费用两版本/限制解除/占用释放/设备 READY/借用单 RETURNED。"
    "所有写库数据带 AI_AUTO_TEST_AREDESIGN_P6W<6 位> 标识，跑完按谓词清理。"
)

# ---------------------------------------------------------------- 身份与常量
DB_SESSION = "student01"
IDENTITIES = [
    "student01", "lab_manager01", "clerk101", "schclerk", "admin",
    "appr101", "technician01", "technician02", "asset_mgr",
]
BUILTIN_VARS = {"TASK_ID", "RUN_ID", "CASE_RUN_ID"}

# 实验室 / 使用部门不再写死（原 1 / 103）：板块 0 用 PICK_DATA 取 LAB_ID / DEPT_ID，
# 正文与断言共用同一组运行期变量；P12 重生演示数据不影响这套取值。
CATEGORY_ID = 1

# 页面真实路由（菜单 2200 path=maintenance → /maintenance/order）
ORDER_PAGE = "/maintenance/order"

# ---------------------------------------------------------------- 页面与元素
PAGES = [
    ("maintenance.order", "维修工单", ORDER_PAGE,
     "P6：报修登记 / 详情抽屉 / 初诊 / 费用 / 指派 / 开工 / 提交完成 / 独立验收"),
]

# (page_key, element_key, name, control_type, locator_type, locator_value,
#  allowed_actions, sensitive, constraints, required)
ELEMENTS = [
    # ---- 结构型通用元素：作用域已经把范围收到一个按钮/一个表单行，这里只写"最后一个下钻" ----
    ("maintenance.order", "p6.node.button", "作用域内的按钮", "button", "css", "button",
     ["CLICK", "WAIT", "ASSERT"], False, {}, False),
    ("maintenance.order", "p6.node.textarea", "作用域内的多行输入", "textarea", "css", "textarea",
     ["INPUT", "CLICK", "WAIT", "ASSERT"], False, {"max_length": 2000}, False),
    ("maintenance.order", "p6.node.input", "作用域内的单行输入", "input", "css", "input",
     ["INPUT", "CLICK", "WAIT", "ASSERT"], False, {"max_length": 500}, False),
    ("maintenance.order", "p6.node.select", "作用域内的下拉控件", "element_select", "css", ".el-select",
     ["SELECT", "CLICK", "WAIT", "ASSERT"], False, {}, False),
    # 报修设备下拉的选项是自定义两行插槽（资产编码/名称 + 型号 + 实验室·关系依据），
    # 行文本不等于 :label，`SELECT by label` 永远匹配不到（实测锚定整段行文本恒 0）；
    # 而且 reportable-devices 的 LIMIT 100 在关系过滤之前，不输入关键词时夹具设备
    # 根本不在候选里。所以：往 combobox 里 fill 资产编码（实测会触发 remote-method，
    # 面板只剩 1 条）→ 按编码锁定 `.el-select-dropdown__item` → 点行。
    ("maintenance.order", "p6.node.combobox", "下拉内部输入框（可键入触发远程检索）", "input",
     "css", "input[role=combobox]", ["INPUT", "CLICK", "WAIT", "ASSERT"], False,
     {"max_length": 200}, False),
    ("maintenance.order", "p6.node.option_line", "下拉选项首行（点中即选中整行）", "text", "css",
     ".opt-line", ["CLICK", "WAIT", "ASSERT"], False, {}, False),
    ("maintenance.order", "p6.node.switch", "作用域内的开关", "button", "css", ".el-switch",
     ["CLICK", "WAIT", "ASSERT"], False, {}, False),
    ("maintenance.order", "p6.node.tag", "作用域内的状态标签", "text", "css", ".el-tag",
     ["WAIT", "ASSERT", "CLICK"], False, {}, False),
    ("maintenance.order", "p6.node.dialog", "任意弹窗（判断已关闭）", "text", "css", ".el-dialog",
     ["WAIT", "ASSERT"], False, {}, False),
    # el-input-number 只在原生 change（失焦）时回写 v-model；fill() 只发 input，
    # 所以数字框填完点一下同一个表单项的标签把它 blurred 掉（标签不是输入目标，点到就失焦）。
    ("maintenance.order", "p6.node.label", "表单项标签（用于让数字框失焦）", "text", "css",
     ".el-form-item__label", ["CLICK", "WAIT", "ASSERT"], False, {}, False),
    ("maintenance.order", "p6.node.alert_title", "作用域内的提示标题", "text", "css", ".el-alert__title",
     ["WAIT", "ASSERT"], False, {}, False),
    # ---- 可见文本：按钮一律按文本点（页面没有 data-testid，文本是唯一稳定锚点）----
    ("maintenance.order", "p6.txt.report", "报修登记按钮", "button", "text", "报修登记",
     ["CLICK", "WAIT", "ASSERT"], False, {}, False),
    ("maintenance.order", "p6.node.list", "维修工单列表", "text", "css",
     '[data-testid="maintenance-list"]', ["WAIT"], False, {}, False),
    ("maintenance.order", "p6.txt.detail", "行内详情按钮", "button", "text", "详情",
     ["CLICK", "WAIT", "ASSERT"], False, {}, False),
    ("maintenance.order", "p6.txt.cancel", "弹窗取消按钮", "button", "text", "取消",
     ["CLICK", "WAIT", "ASSERT"], False, {}, False),
    ("maintenance.order", "p6.txt.triage", "抽屉内受理初诊按钮", "button", "text", "受理初诊",
     ["CLICK", "WAIT", "ASSERT"], False, {}, False),
    ("maintenance.order", "p6.txt.budget_decide", "抽屉内费用审批按钮", "button", "text", "费用审批",
     ["CLICK", "WAIT", "ASSERT"], False, {}, False),
    ("maintenance.order", "p6.txt.budget_change", "抽屉内变更费用按钮", "button", "text", "变更费用",
     ["CLICK", "WAIT", "ASSERT"], False, {}, False),
    ("maintenance.order", "p6.txt.assign", "抽屉内指派维修人按钮", "button", "text", "指派维修人",
     ["CLICK", "WAIT", "ASSERT"], False, {}, False),
    ("maintenance.order", "p6.txt.start", "开始维修（抽屉按钮/弹窗提交）", "button", "text", "开始维修",
     ["CLICK", "WAIT", "ASSERT"], False, {}, False),
    ("maintenance.order", "p6.txt.completion", "抽屉内提交维修完成按钮", "button", "text", "提交维修完成",
     ["CLICK", "WAIT", "ASSERT"], False, {}, False),
    ("maintenance.order", "p6.txt.accept", "抽屉内独立验收按钮", "button", "text", "独立验收",
     ["CLICK", "WAIT", "ASSERT"], False, {}, False),
    ("maintenance.order", "p6.txt.submit_report", "提交报修", "button", "text", "提交报修",
     ["CLICK", "WAIT", "ASSERT"], False, {}, False),
    ("maintenance.order", "p6.txt.submit_triage", "提交初诊", "button", "text", "提交初诊",
     ["CLICK", "WAIT", "ASSERT"], False, {}, False),
    ("maintenance.order", "p6.txt.submit_budget", "提交审批", "button", "text", "提交审批",
     ["CLICK", "WAIT", "ASSERT"], False, {}, False),
    ("maintenance.order", "p6.txt.submit_budget_change", "提交变更（重新审批）", "button", "text",
     "提交变更（重新审批）", ["CLICK", "WAIT", "ASSERT"], False, {}, False),
    ("maintenance.order", "p6.txt.submit_assign", "确认指派", "button", "text", "确认指派",
     ["CLICK", "WAIT", "ASSERT"], False, {}, False),
    ("maintenance.order", "p6.txt.submit_completion", "提交完成", "button", "text", "提交完成",
     ["CLICK", "WAIT", "ASSERT"], False, {}, False),
    ("maintenance.order", "p6.txt.submit_accept", "提交验收结论", "button", "text", "提交验收结论",
     ["CLICK", "WAIT", "ASSERT"], False, {}, False),
    ("maintenance.order", "p6.txt.mode_internal", "维修方式：内部维修", "button", "text", "内部维修",
     ["CLICK", "WAIT", "ASSERT"], False, {}, False),
    ("maintenance.order", "p6.txt.resolution_repaired", "处理结论：已修复", "button", "text",
     "已修复（提交独立验收）", ["CLICK", "WAIT", "ASSERT"], False, {}, False),
    ("maintenance.order", "p6.txt.decision_approve", "费用结论：APPROVE", "button", "text", "APPROVE 批准",
     ["CLICK", "WAIT", "ASSERT"], False, {}, False),
    ("maintenance.order", "p6.txt.decision_rework", "验收结论：REWORK", "button", "text",
     "REWORK 退回返工（必须写意见）", ["CLICK", "WAIT", "ASSERT"], False, {}, False),
    ("maintenance.order", "p6.txt.decision_pass", "验收结论：PASS", "button", "text",
     "PASS 验收合格（释放本次维修限制）", ["CLICK", "WAIT", "ASSERT"], False, {}, False),
]

# 页面状态标签文案（apps 侧 ORDER_STATUS，用于抽屉里的页面级断言）
ST_PENDING = "待受理（待初诊）"
ST_WAIT_BUDGET = "待费用审批"
ST_WAIT_ASSIGN = "待指派维修人"
ST_ASSIGNED = "已指派（待开始维修）"
ST_IN_PROGRESS = "维修中"
ST_WAIT_ACCEPTANCE = "待验收"
ST_REWORK = "返工中（验收退回）"
ST_COMPLETED = "已完成"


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
            "element_key": key, "name": name, "purpose": "P6 Worker 验收：真实点击链路",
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
                call("PUT", f"/test-cases/{item['id']}",
                     json={"project_id": PROJECT_ID, "name": CASE_NAME, "description": CASE_DESC,
                           "requires": [], "mutates": True, "enabled": True})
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
        # 引擎的 SCOPE 链是**全局**的（不按会话隔离）。它停在 drawer/footer 里时，
        # 下一个新会话的登录框会解析成 0 个（实测 task 74：admin 登录 ELEMENT_NOT_FOUND，
        # 根因是第 4 板块「取消」后没有再回整页）。这里记录「链是否脏」，
        # 新会话第一次 LOGIN 前自动补一步 SCOPE main。
        self.scope_dirty = False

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
        """新会话第一次登录。

        引擎的 SCOPE 链是**全局**的（不按会话隔离）：上一步若停在 drawer/footer 里，
        新会话的登录框会解析成 0 个（实测 task 74 的 admin 登录 ELEMENT_NOT_FOUND，
        根因就是第 4 板块「取消」后没有再回整页）。所以链脏时先补一步 SCOPE main，
        在新会话自己的空页上执行——它只清链、不碰页面。
        """
        if alias in self.logged:
            return
        if self.scope_dirty:
            # 清链必须在**已经导航过站内页面**的会话上执行：新会话此刻是 about:blank，
            # 步骤收尾的 origin() 校验会直接抛「仅允许明确的 http/https 地址」。
            self.add(self.step(DB_SESSION, section, "SCOPE", {"mode": "main"}))
            self.scope_dirty = False
        self.add(self.step(alias, section, "LOGIN", {"role": alias}, timeout=45000))
        self.logged.add(alias)

    # ---- 页面动作 ----
    def open(self, section: str, session_name: str, path: str, timeout: int = 30000) -> int:
        return self.add(self.step(session_name, section, "OPEN", {"path": path}, timeout))

    def wait(self, section: str, session_name: str, element: str, kind: str = "visible",
             timeout: int = 20000) -> int:
        return self.add(self.step(session_name, section, "WAIT", {"kind": kind},
                                  timeout, element))

    def wait_url(self, section: str, session_name: str, expected: str, timeout: int = 20000) -> int:
        return self.add(self.step(session_name, section, "WAIT",
                                  {"kind": "url_contains", "expected": expected}, timeout))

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

    def select(self, section: str, session_name: str, element: str, option: str,
               query: str | None = None, timeout: int = 30000) -> int:
        params: dict = {"by": "label", "option": option}
        if query:
            params["query"] = query
        return self.add(self.step(session_name, section, "SELECT", params, timeout, element))

    def scope_dialog(self, section: str, session_name: str, title: str) -> int:
        self.scope_dirty = True
        return self.add(self.step(session_name, section, "SCOPE",
                                  {"mode": "dialog", "title_contains": title}, 15000))

    def scope_css(self, section: str, session_name: str, selector: str, timeout: int = 15000) -> int:
        self.scope_dirty = True
        return self.add(self.step(session_name, section, "SCOPE",
                                  {"mode": "css", "value": selector}, timeout))

    def scope_main(self, section: str, session_name: str) -> int:
        self.scope_dirty = False
        return self.add(self.step(session_name, section, "SCOPE", {"mode": "main"}))

    def assert_text(self, section: str, session_name: str, element: str, expected: str,
                    timeout: int = 15000) -> int:
        return self.add(self.step(session_name, section, "ASSERT",
                                  {"kind": "text_contains", "expected": expected},
                                  timeout, element))

    def assert_count(self, section: str, session_name: str, element: str, expected: int,
                     timeout: int = 15000) -> int:
        return self.add(self.step(session_name, section, "ASSERT",
                                  {"kind": "count_equals", "expected": expected},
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


def sql_user_label(alias: str, users: dict[str, str]) -> str:
    """维修人下拉的选项文案：AssetPeopleMapper 只返回 display_name = nick_name(或 user_name)。"""
    name = users[alias]
    return ("select coalesce(nullif(trim(nick_name), ''), user_name) as label "
            f"from sys_user where user_name = '{name}'")


def sql_like(mark: str) -> str:
    """LIKE 通配符用 char(37)：SQL 文本里的字面 % 会被 pymysql 的 % 格式化吃掉。"""
    return f"concat('{mark}', char(37))"


def build(mark: str, elements: dict[str, int]) -> Builder:
    b = Builder(mark, elements)
    users = runtime_users()

    def key(name: str) -> str:
        """幂等键：MARK 前缀 + 动作 + CASE_RUN_ID（同一 MARK 重复提交也不会撞旧回执）。"""
        return f'{mark}-{name}-${{CASE_RUN_ID}}'


    device_code = f"{mark}-DEV"
    device_name = f"{mark} P6 维修夹具 数字示波器"
    fault_desc = f"{mark} 借用中无法开机：面板无显示，怀疑电源模块"
    fault_desc_dup = f"{mark} 重复报修（同一设备第二张单，必须被拒）"
    mark_like = sql_like(mark)
    mark_contains = f"concat(char(37), '{mark}', char(37))"

    def open_list(section: str, sess: str) -> None:
        """等所有岗位都能看到的工单列表，报修按钮在报修步骤单独验证。"""
        b.scope_main(section, sess)
        b.open(section, sess, ORDER_PAGE)
        b.wait(section, sess, "p6.node.list")

    def open_drawer(section: str, sess: str, status_label: str | None = None) -> None:
        """列表 → 按工单号锁定行 → 详情 → 抽屉；抽屉里的状态标签可选断言。"""
        open_list(section, sess)
        b.scope_css(section, sess, '.el-table__row:has-text("${ORDER_CODE}")', timeout=25000)
        b.click(section, sess, "p6.txt.detail")
        b.scope_main(section, sess)
        b.scope_css(section, sess,
                    '.el-drawer:has-text("${ORDER_CODE}") '
                    '.el-card:has-text("当前状态与下一步") .el-card__header', timeout=25000)
        if status_label:
            b.assert_text(section, sess, "p6.node.tag", status_label)

    def click_action(section: str, sess: str, element: str) -> None:
        """抽屉里的动作按钮：作用域收到「当前状态与下一步」卡片，再按文本点。

        不写 `.mt8`：抽屉里 `.mt8` 有两处（动作容器 + 流程进度的 el-table），
        实测这两个选择器在不同状态下会分别失手（task 76 报 2 个、task 78 报 0 个）；
        卡片本身恒为 1 个（appr101/lab_manager01 都测过），动作按钮的文案在卡片内唯一
        ——「允许的动作」那行是「查看、费用审批」这种拼接串，不是整串相等，不会撞。
        """
        b.scope_main(section, sess)
        b.scope_css(section, sess,
                    '.el-drawer:has-text("${ORDER_CODE}") '
                    '.el-card:has-text("当前状态与下一步")', timeout=25000)
        b.click(section, sess, element)

    def submit_dialog_plain(section: str, sess: str, title: str, submit_el: str) -> None:
        """弹窗提交 → 只断言「弹窗已关」（从行内按钮进入时没有抽屉可断言状态）。

        提交成功才会关窗；失败时弹窗停着并就地显示后端文案，所以这条断言仍然是真判据。
        """
        b.scope_main(section, sess)
        b.scope_css(section, sess, f'.el-dialog:has-text("{title}") .el-dialog__footer')
        b.click(section, sess, submit_el)
        b.scope_main(section, sess)
        b.wait(section, sess, "p6.node.dialog", "hidden", timeout=20000)

    def blur_field(section: str, sess: str) -> None:
        """点一下同一个表单项的标签：让 el-input-number 触发原生 change（否则 v-model 还是空）。"""
        b.click(section, sess, "p6.node.label")

    def submit_dialog(section: str, sess: str, title: str, submit_el: str,
                      status_label: str) -> None:
        """弹窗提交 → 断言弹窗已关（提交成功才关）→ 抽屉状态标签随之变化。"""
        b.scope_main(section, sess)
        b.scope_css(section, sess, f'.el-dialog:has-text("{title}") .el-dialog__footer')
        b.click(section, sess, submit_el)
        # 必须先回整页再断言「弹窗已关」：留在 footer 作用域里，.el-dialog 恒为 0 个，
        # 这条断言就永远成立——那是假证据。
        b.scope_main(section, sess)
        b.wait(section, sess, "p6.node.dialog", "hidden", timeout=20000)
        b.scope_css(section, sess,
                    '.el-drawer:has-text("${ORDER_CODE}") '
                    '.el-card:has-text("当前状态与下一步") .el-card__header', timeout=25000)
        b.assert_text(section, sess, "p6.node.tag", status_label)

    # ================================================================ 板块 0
    sec = "0 基线"
    b.login(sec, DB_SESSION)
    b.pick(sec, "select cast(date_add(now(), interval 1 hour) as char) as borrow_at, "
           "cast(date_add(now(), interval 3 day) as char) as due_at",
           ["BORROW_AT=borrow_at", "DUE_AT=due_at"])
    b.pick(sec, "select count(*) as total from asset_device", ["DEV_BASE=total"])
    b.db(sec, "select case when count(*) = :BASE then 1 else 0 end as c from asset_device",
         ["c=1"], ["BASE=DEV_BASE"], name="baseline_device_sentinel")
    b.db(sec, "select count(*) as c from asset_device where asset_code like " + mark_like,
         ["c=0"], name="baseline_no_mark_device")
    b.db(sec, "select count(*) as c from asset_maintenance_order where fault_description like "
              + mark_like, ["c=0"], name="baseline_no_mark_order")
    b.db(sec, "select count(*) as c from asset_loan where purpose like " + mark_like,
         ["c=0"], name="baseline_no_mark_loan")

    b.pick(sec, sql_user_id("student01", users), ["STUDENT_UID=user_id"])
    b.pick(sec, sql_user_id("lab_manager01", users), ["LM_UID=user_id"])
    b.pick(sec, sql_user_id("clerk101", users), ["CLERK_UID=user_id"])
    b.pick(sec, sql_user_id("schclerk", users), ["SCHCLERK_UID=user_id"])
    b.pick(sec, sql_user_id("admin", users), ["ADMIN_UID=user_id"])
    b.pick(sec, sql_user_id("appr101", users), ["APPR_UID=user_id"])
    b.pick(sec, sql_user_id("technician01", users), ["TECH1_UID=user_id"])
    b.pick(sec, sql_user_id("technician02", users), ["TECH2_UID=user_id"])
    b.pick(sec, sql_user_id("asset_mgr", users), ["MGR_UID=user_id"])
    b.pick(sec, sql_user_label("technician01", users), ["TECH1_LABEL=label"])
    b.pick(sec, "select lab_id from asset_lab where manager_user_id = :LM and status = '0' "
                "and del_flag = '0' order by lab_id limit 1",
           ["LAB_ID=lab_id"], ["LM=LM_UID"], name="pick_lab")
    b.pick(sec, "select c.dept_id from asset_lab l join asset_college c "
                "on c.college_id = l.college_id and c.del_flag = '0' "
                "where l.lab_id = :LAB", ["DEPT_ID=dept_id"], ["LAB=LAB_ID"], name="pick_dept")
    b.db(sec, "select case when manager_user_id = :LM and status = '0' "
              "then 1 else 0 end as c from asset_lab where lab_id = :LAB",
         ["c=1"], ["LM=LM_UID", "LAB=LAB_ID"], name="lab1_manager")


    # 借用报告关系：APPROVER 必须是学院审批人，技术员必须真的是 technician（指派候选口径）
    b.db(sec, "select case when count(*) = 1 then 1 else 0 end as c from sys_user_role ur "
              "join sys_role r on r.role_id = ur.role_id "
              "where ur.user_id = :MGR and r.role_key = 'asset_manager'",
         ["c=1"], ["MGR=MGR_UID"], name="asset_mgr_role")
    b.db(sec, "select case when count(*) = 1 then 1 else 0 end as c from sys_user_role ur "
              "join sys_role r on r.role_id = ur.role_id "
              "where ur.user_id = :T1 and r.role_key = 'technician'",
         ["c=1"], ["T1=TECH1_UID"], name="tech1_role")

    # ================================================================ 板块 1
    sec = "1 夹具设备与开放范围"
    b.login(sec, "schclerk")
    b.req("schclerk", sec, "POST", "/dev-api/asset/device/legacy-intake",
          '{"assetCode": "' + device_code + '",'
          ' "deviceName": "' + device_name + '",'
          ' "categoryId": ' + str(CATEGORY_ID) + ','
          ' "labId": ${LAB_ID},'
          ' "departmentId": ${DEPT_ID},'
          ' "location": "AI-P6-LAB-${LAB_ID}",'
          ' "purchasePrice": 1000.00,'
          ' "statusReason": "IN_STOCK",'
          ' "sourceNote": "' + mark + ' P6 Worker 历史补录依据",'
          ' "remark": "' + mark + ' P6 Worker 夹具，可整批清理"}',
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
              "and open_scope = 'LAB' then 1 else 0 end as c "
              "from asset_device where device_id = :DEV",
         ["c=1"], ["DEV=DEVICE_ID", "LAB=LAB_ID", "DEPT=DEPT_ID"],
         name="device_scope_lab_default")

    b.login(sec, "lab_manager01")
    b.req("lab_manager01", sec, "POST",
          "/dev-api/asset/availability/${DEVICE_ID}/open-scope",
          '{"openScope": "UNIVERSITY",'
          ' "note": "' + mark + ' P6 Worker 夹具开放范围：全校可申请",'
          ' "idempotencyKey": "' + key("open-scope") + '"}',
          "OPEN_SCOPE")
    b.ok("lab_manager01", sec, "/open-scope", "POST")
    b.db(sec, "select case when open_scope = 'UNIVERSITY' then 1 else 0 end as c "
              "from asset_device where device_id = :DEV",
         ["c=1"], ["DEV=DEVICE_ID"], name="device_scope_university")

    # ================================================================ 板块 2
    sec = "2 借出中：接口走完借出四步"
    b.login(sec, "student01")
    b.req("student01", sec, "POST", "/dev-api/asset/loans",
          '{"deviceId": ${DEVICE_ID},'
          ' "purpose": "' + mark + ' P6 借出中报修夹具借用",'
          ' "borrowTime": "${BORROW_AT}",'
          ' "expectedReturnTime": "${DUE_AT}",'
          ' "remark": "' + mark + ' P6 借用备注",'
          ' "idempotencyKey": "' + key("loan-create") + '"}',
          "LOAN_CREATE")
    b.ok("student01", sec, "/asset/loans", "POST")
    b.pick(sec, "select loan_id, version from asset_loan where device_id = :DEV "
                "and purpose like " + mark_like + " order by loan_id desc limit 1",
           ["LOAN_ID=loan_id", "LOAN_VER=version"], ["DEV=DEVICE_ID"], name="pick_loan")
    b.db(sec, "select loan_status from asset_loan where loan_id = :LOAN",
         ["loan_status=SUBMITTED"], ["LOAN=LOAN_ID"], name="loan_submitted")

    b.login(sec, "lab_manager01")
    b.req("lab_manager01", sec, "POST", "/dev-api/asset/loans/${LOAN_ID}/approve",
          '{"decision": "APPROVE", "comment": "' + mark + ' 负责人批准：借出中报修场景",'
          ' "version": ${LOAN_VER}, "idempotencyKey": "' + key("loan-approve") + '"}',
          "LOAN_APPROVE")
    b.ok("lab_manager01", sec, "/asset/loans/${LOAN_ID}/approve", "POST")
    b.db(sec, "select case when loan_status = 'APPROVED' then 1 else 0 end as c "
              "from asset_loan where loan_id = :LOAN", ["c=1"], ["LOAN=LOAN_ID"],
         name="loan_approved")
    b.db(sec, "select case when count(*) = 1 then 1 else 0 end as c from asset_device_occupancy "
              "where device_id = :DEV and source_type = 'LOAN' and source_id = :LOAN "
              "and occupancy_status = 'ACTIVE' and release_seq = 0 and physical = 1",
         ["c=1"], ["DEV=DEVICE_ID", "LOAN=LOAN_ID"], name="loan_occupancy_physical")
    b.pick(sec, "select version from asset_loan where loan_id = :LOAN",
           ["LOAN_VER=version"], ["LOAN=LOAN_ID"], name="pick_loan_version_approved")

    b.login(sec, "clerk101")
    b.req("clerk101", sec, "POST", "/dev-api/asset/loans/${LOAN_ID}/handover",
          '{"recipientUserId": ${STUDENT_UID},'
          ' "accessoryCheck": "' + mark + ' 配件齐全：电源线 2 根、探头 2 支",'
          ' "conditionNote": "外观完好无磕碰", "version": ${LOAN_VER},'
          ' "idempotencyKey": "' + key("loan-handover") + '"}',
          "LOAN_HANDOVER")
    b.ok("clerk101", sec, "/asset/loans/${LOAN_ID}/handover", "POST")
    b.db(sec, "select case when loan_status = 'HANDOVER_PENDING' "
              "and handover_by_user_id = :CLERK and recipient_user_id = :SU then 1 else 0 end as c "
              "from asset_loan where loan_id = :LOAN",
         ["c=1"], ["LOAN=LOAN_ID", "CLERK=CLERK_UID", "SU=STUDENT_UID"],
         name="loan_handover_pending")
    b.pick(sec, "select version from asset_loan where loan_id = :LOAN",
           ["LOAN_VER=version"], ["LOAN=LOAN_ID"], name="pick_loan_version_handover")

    b.login(sec, "student01")
    b.req("student01", sec, "POST", "/dev-api/asset/loans/${LOAN_ID}/receive",
          '{"decision": "RECEIVE", "comment": "' + mark + ' 本人已收到实物，配件外观核对无误",'
          ' "version": ${LOAN_VER}, "idempotencyKey": "' + key("loan-receive") + '"}',
          "LOAN_RECEIVE")
    b.ok("student01", sec, "/asset/loans/${LOAN_ID}/receive", "POST")
    b.db(sec, "select case when loan_status = 'BORROWED' and receive_time is not null "
              "and recipient_user_id = :SU then 1 else 0 end as c "
              "from asset_loan where loan_id = :LOAN",
         ["c=1"], ["LOAN=LOAN_ID", "SU=STUDENT_UID"], name="loan_borrowed")
    b.db(sec, "select device_status from asset_device where device_id = :DEV",
         ["device_status=ON_LOAN"], ["DEV=DEVICE_ID"], name="device_on_loan")

    # ================================================================ 板块 3
    # 借用人本人在页面报修（A20 的前提：借出中报修，借用不结束、占用不释放、责任不变）。
    # 学生能用这条页面的前提是 lead 补的两处后端修复：student 有了 MAINTENANCE_READ；
    # reportable-devices 先按 relationRank 排序再截断，所以不输入关键词也能看到手上的设备
    # （用例仍按真实用法键入编码，避免依赖候选顺序）。
    sec = "3 页面报修（借出中）"
    b.login(sec, "student01")
    open_list(sec, "student01")
    b.click(sec, "student01", "p6.txt.report")
    b.scope_dialog(sec, "student01", "报修登记")
    b.scope_main(sec, "student01")
    b.scope_css(sec, "student01", '.el-dialog:has-text("报修登记") .el-form-item:has-text("报修设备")')
    b.input(sec, "student01", "p6.node.combobox", device_code)
    b.scope_main(sec, "student01")
    b.scope_css(sec, "student01", '.el-select-dropdown__item:has-text("' + device_code + '")')
    b.click(sec, "student01", "p6.node.option_line")
    b.scope_main(sec, "student01")
    b.scope_css(sec, "student01", '.el-dialog:has-text("报修登记") .el-form-item:has-text("故障描述")')
    b.input(sec, "student01", "p6.node.textarea", fault_desc)
    b.scope_main(sec, "student01")
    b.scope_css(sec, "student01", '.el-dialog:has-text("报修登记") .el-dialog__footer')
    b.click(sec, "student01", "p6.txt.submit_report")
    b.scope_main(sec, "student01")
    b.wait(sec, "student01", "p6.node.dialog", "hidden", timeout=20000)
    # 页面把新单刷进列表：按工单号锁行、开抽屉，证明页面自己也切到了 PENDING
    b.pick(sec, "select order_id, order_code, version, restriction_id, custody_holder_user_id "
                "from asset_maintenance_order where device_id = :DEV "
                "and maintenance_status = 'PENDING' order by order_id desc limit 1",
           ["ORDER_ID=order_id", "ORDER_CODE=order_code", "ORDER_VER=version",
            "RESTRICTION_ID=restriction_id"],
           ["DEV=DEVICE_ID"], name="pick_order")
    b.db(sec, "select case when maintenance_status = 'PENDING' and reporter_user_id = :SU "
              "and device_id = :DEV and budget_status = 'NONE' then 1 else 0 end as c "
              "from asset_maintenance_order where order_id = :O",
         ["c=1"], ["O=ORDER_ID", "SU=STUDENT_UID", "DEV=DEVICE_ID"], name="order_pending")
    # 实物责任人 = 借用人（报修不改变责任，A20）
    b.db(sec, "select case when custody_holder_user_id = :SU then 1 else 0 end as c "
              "from asset_maintenance_order where order_id = :O",
         ["c=1"], ["O=ORDER_ID", "SU=STUDENT_UID"], name="order_custody_holder_borrower")
    b.db(sec, "select case when count(*) = 1 then 1 else 0 end as c "
              "from asset_device_restriction where device_id = :DEV and source_type = 'MAINTENANCE' "
              "and source_id = :O and restriction_code = 'FAULT_REPORTED' and active_marker = 0",
         ["c=1"], ["DEV=DEVICE_ID", "O=ORDER_ID"], name="restriction_raised")
    # 借用关系没被报修打断（A20）
    b.db(sec, "select case when loan_status = 'BORROWED' then 1 else 0 end as c "
              "from asset_loan where loan_id = :LOAN", ["c=1"], ["LOAN=LOAN_ID"],
         name="report_keeps_loan")
    b.db(sec, "select case when count(*) = 1 then 1 else 0 end as c from asset_device_occupancy "
              "where device_id = :DEV and source_type = 'LOAN' and source_id = :LOAN "
              "and occupancy_status = 'ACTIVE' and release_seq = 0",
         ["c=1"], ["DEV=DEVICE_ID", "LOAN=LOAN_ID"], name="report_keeps_occupancy")
    # 抽屉用负责人身份开：后续初诊/验收都在他手上；报修人（学生）已由上面的断言锁定。
    open_drawer(sec, "lab_manager01", ST_PENDING)

    # ================================================================ 板块 4
    sec = "4 重复报修负向（页面）"
    b.login(sec, "lab_manager01")
    open_list(sec, "lab_manager01")
    b.pick(sec, "select count(*) as c from asset_maintenance_order where device_id = :DEV",
           ["ORDER_COUNT_BEFORE=c"], ["DEV=DEVICE_ID"], name="order_count_before_dup")

    b.click(sec, "lab_manager01", "p6.txt.report")
    b.scope_dialog(sec, "lab_manager01", "报修登记")
    b.scope_main(sec, "lab_manager01")
    b.scope_css(sec, "lab_manager01",
                '.el-dialog:has-text("报修登记") .el-form-item:has-text("报修设备")')
    b.input(sec, "lab_manager01", "p6.node.combobox", device_code)
    b.scope_main(sec, "lab_manager01")
    b.scope_css(sec, "lab_manager01", '.el-select-dropdown__item:has-text("' + device_code + '")')
    b.click(sec, "lab_manager01", "p6.node.option_line")
    b.scope_main(sec, "lab_manager01")
    b.scope_css(sec, "lab_manager01",
                '.el-dialog:has-text("报修登记") .el-form-item:has-text("故障描述")')
    b.input(sec, "lab_manager01", "p6.node.textarea", fault_desc_dup)
    b.scope_main(sec, "lab_manager01")
    b.scope_css(sec, "lab_manager01",
                '.el-dialog:has-text("报修登记") .el-dialog__footer')
    b.click(sec, "lab_manager01", "p6.txt.submit_report")
    # 409 不关弹窗：页面就地显示后端文案（createError）
    b.scope_main(sec, "lab_manager01")
    b.scope_css(sec, "lab_manager01",
                '.el-dialog:has-text("报修登记") .el-alert--error', timeout=20000)
    b.assert_text(sec, "lab_manager01", "p6.node.alert_title", "已有未结维修工单",
                  timeout=20000)

    b.scope_main(sec, "lab_manager01")
    b.scope_css(sec, "lab_manager01",
                '.el-dialog:has-text("报修登记") .el-dialog__footer')
    b.click(sec, "lab_manager01", "p6.txt.cancel")
    b.db(sec, "select case when count(*) = :BEFORE then 1 else 0 end as c "
              "from asset_maintenance_order where device_id = :DEV",
         ["c=1"], ["DEV=DEVICE_ID", "BEFORE=ORDER_COUNT_BEFORE"],
         name="dup_report_no_new_order")
    b.db(sec, "select maintenance_status from asset_maintenance_order where order_id = :O",
         ["maintenance_status=PENDING"], ["O=ORDER_ID"], name="dup_report_state_unchanged")
    b.db(sec, "select case when count(*) = 1 then 1 else 0 end as c "
              "from asset_device_restriction where device_id = :DEV and source_type = 'MAINTENANCE' "
              "and active_marker = 0",
         ["c=1"], ["DEV=DEVICE_ID"], name="dup_report_single_restriction")

    # ================================================================ 板块 5
    sec = "5 admin 负向：初诊（接口）"
    b.login(sec, "admin")
    b.req("admin", sec, "POST", "/dev-api/asset/maintenance/orders/${ORDER_ID}/triage",
          '{"repairMode": "INTERNAL", "diagnosis": "' + mark + ' admin 负向：系统管理员不应有初诊能力",'
          ' "estimatedCost": 1000, "physicalHandover": true, "planNote": "负向用例",'
          ' "version": ${ORDER_VER}, "idempotencyKey": "' + key("admin-triage") + '"}',
          "ADMIN_TRIAGE")
    b.expect("admin", sec, "/asset/maintenance/orders/${ORDER_ID}/triage", "403", "POST")
    b.expect_path("admin", sec, "/asset/maintenance/orders/${ORDER_ID}/triage",
                  "data.errorCode", "ASSET_FORBIDDEN", "POST")
    b.db(sec, "select case when maintenance_status = 'PENDING' and repair_mode is null "
              "and diagnosis is null then 1 else 0 end as c "
              "from asset_maintenance_order where order_id = :O",
         ["c=1"], ["O=ORDER_ID"], name="admin_triage_403_state_unchanged")
    b.db(sec, "select count(*) as c from asset_maintenance_budget_version where order_id = :O",
         ["c=0"], ["O=ORDER_ID"], name="admin_triage_403_no_budget")

    # ================================================================ 板块 6
    sec = "6 页面初诊（lab_manager01）"
    b.login(sec, "lab_manager01")

    open_drawer(sec, "lab_manager01")
    click_action(sec, "lab_manager01", "p6.txt.triage")
    b.scope_dialog(sec, "lab_manager01", "受理初诊")

    b.scope_main(sec, "lab_manager01")
    b.scope_css(sec, "lab_manager01",
                '.el-dialog:has-text("受理初诊") .el-form-item:has-text("初诊结论")')
    b.input(sec, "lab_manager01", "p6.node.textarea",
            mark + " 初诊：电源模块击穿，需更换同型号模块")
    b.scope_main(sec, "lab_manager01")
    b.scope_css(sec, "lab_manager01",
                '.el-dialog:has-text("受理初诊") .el-form-item:has-text("预计费用")')
    b.input(sec, "lab_manager01", "p6.node.input", "5000")
    blur_field(sec, "lab_manager01")
    b.scope_main(sec, "lab_manager01")
    b.scope_css(sec, "lab_manager01",
                '.el-dialog:has-text("受理初诊") .el-form-item:has-text("实物交接")')
    b.click(sec, "lab_manager01", "p6.node.switch")

    submit_dialog(sec, "lab_manager01", "受理初诊", "p6.txt.submit_triage", ST_WAIT_BUDGET)
    b.db(sec, "select case when maintenance_status = 'WAIT_BUDGET' "
              "and budget_status = 'WAIT_APPROVAL' and repair_mode = 'INTERNAL' "
              "and physical_handover = 1 and triage_by_user_id = :LM "
              "and assigned_user_id is null then 1 else 0 end as c "
              "from asset_maintenance_order where order_id = :O",
         ["c=1"], ["O=ORDER_ID", "LM=LM_UID"], name="order_wait_budget")
    b.db(sec, "select cast(estimated_cost as char) as cost from asset_maintenance_order "
              "where order_id = :O", ["cost=5000.00"], ["O=ORDER_ID"], name="estimated_cost_5000")
    b.db(sec, "select case when count(*) = 1 then 1 else 0 end as c "
              "from asset_maintenance_budget_version where order_id = :O and version_no = 1 "
              "and status = 'SUBMITTED'", ["c=1"], ["O=ORDER_ID"], name="budget_v1_submitted")

    # ================================================================ 板块 7
    sec = "7 admin 负向：费用审批（接口）"
    b.login(sec, "admin")
    b.pick(sec, "select version from asset_maintenance_order where order_id = :O",
           ["ORDER_VER=version"], ["O=ORDER_ID"], name="pick_order_version_for_admin_budget")
    b.req("admin", sec, "POST", "/dev-api/asset/maintenance/orders/${ORDER_ID}/budget/decide",
          '{"decision": "APPROVE", "comment": "' + mark + ' admin 负向：不应有权批维修费用",'
          ' "version": ${ORDER_VER}, "idempotencyKey": "' + key("admin-budget") + '"}',
          "ADMIN_BUDGET")
    b.expect("admin", sec, "/asset/maintenance/orders/${ORDER_ID}/budget/decide", "403", "POST")
    b.expect_path("admin", sec, "/asset/maintenance/orders/${ORDER_ID}/budget/decide",
                  "data.errorCode", "ASSET_FORBIDDEN", "POST")
    b.db(sec, "select case when budget_status = 'WAIT_APPROVAL' and approved_cost is null "
              "then 1 else 0 end as c from asset_maintenance_order where order_id = :O",
         ["c=1"], ["O=ORDER_ID"], name="admin_budget_403_state_unchanged")
    b.db(sec, "select case when count(*) = 1 then 1 else 0 end as c "
              "from asset_maintenance_budget_version where order_id = :O "
              "and version_no = 1 and status = 'SUBMITTED'",
         ["c=1"], ["O=ORDER_ID"], name="admin_budget_403_version_unchanged")

    # ================================================================ 板块 8
    sec = "8 页面费用审批（appr101）"
    b.login(sec, "appr101")
    open_drawer(sec, "appr101")
    click_action(sec, "appr101", "p6.txt.budget_decide")
    b.scope_dialog(sec, "appr101", "费用审批")
    b.scope_main(sec, "appr101")
    b.scope_css(sec, "appr101",
                '.el-dialog:has-text("费用审批") .el-form-item:has-text("审批结论")')
    b.click(sec, "appr101", "p6.txt.decision_approve")
    b.scope_main(sec, "appr101")
    b.scope_css(sec, "appr101",
                '.el-dialog:has-text("费用审批") .el-form-item:has-text("审批意见")')
    b.input(sec, "appr101", "p6.node.textarea",
            mark + " 学院审批：5000 元在额度内，同意维修")
    submit_dialog(sec, "appr101", "费用审批", "p6.txt.submit_budget", ST_WAIT_ASSIGN)
    b.db(sec, "select case when budget_status = 'APPROVED' and maintenance_status = 'WAIT_ASSIGN' "
              "then 1 else 0 end as c from asset_maintenance_order where order_id = :O",
         ["c=1"], ["O=ORDER_ID"], name="order_budget_approved_wait_assign")
    b.db(sec, "select cast(approved_cost as char) as cost from asset_maintenance_order "
              "where order_id = :O", ["cost=5000.00"], ["O=ORDER_ID"], name="approved_cost_5000")
    b.db(sec, "select case when count(*) = 1 then 1 else 0 end as c "
              "from asset_maintenance_budget_version where order_id = :O and version_no = 1 "
              "and status = 'APPROVED' and college_approved_by = :APPR",
         ["c=1"], ["O=ORDER_ID", "APPR=APPR_UID"], name="budget_v1_approved_by_college")

    # ================================================================ 板块 9
    sec = "9 页面指派维修人（asset_mgr）"
    b.login(sec, "asset_mgr")

    open_drawer(sec, "asset_mgr")
    click_action(sec, "asset_mgr", "p6.txt.assign")
    b.scope_dialog(sec, "asset_mgr", "指派维修人")
    b.scope_main(sec, "asset_mgr")
    b.scope_css(sec, "asset_mgr",
                '.el-dialog:has-text("指派维修人") .el-form-item:has-text("维修人")')
    b.select(sec, "asset_mgr", "p6.node.select", "${TECH1_LABEL}")
    b.scope_main(sec, "asset_mgr")
    b.scope_css(sec, "asset_mgr",
                '.el-dialog:has-text("指派维修人") .el-form-item:has-text("实物交接")')
    b.click(sec, "asset_mgr", "p6.node.switch")

    submit_dialog(sec, "asset_mgr", "指派维修人", "p6.txt.submit_assign", ST_ASSIGNED)
    b.db(sec, "select case when maintenance_status = 'ASSIGNED' and assigned_user_id = :T1 "
              "and physical_handover = 1 then 1 else 0 end as c "
              "from asset_maintenance_order where order_id = :O",
         ["c=1"], ["O=ORDER_ID", "T1=TECH1_UID"], name="order_assigned_to_tech1")

    # ================================================================ 板块 10
    sec = "10 technician02 负向：非指派人开工（接口）"
    b.login(sec, "technician02")
    b.pick(sec, "select version from asset_maintenance_order where order_id = :O",
           ["ORDER_VER=version"], ["O=ORDER_ID"], name="pick_order_version_for_tech2")
    b.req("technician02", sec, "POST", "/dev-api/asset/maintenance/orders/${ORDER_ID}/start",
          '{"physicalHandover": true, "startNote": "' + mark + ' 非指派人负向：不应能开工",'
          ' "version": ${ORDER_VER}, "idempotencyKey": "' + key("tech2-start") + '"}',
          "TECH2_START")
    b.expect("technician02", sec, "/asset/maintenance/orders/${ORDER_ID}/start", "403", "POST")
    b.expect_path("technician02", sec, "/asset/maintenance/orders/${ORDER_ID}/start",
                  "data.errorCode", "ASSET_FORBIDDEN", "POST")
    b.db(sec, "select case when maintenance_status = 'ASSIGNED' and started_time is null "
              "then 1 else 0 end as c from asset_maintenance_order where order_id = :O",
         ["c=1"], ["O=ORDER_ID"], name="tech2_start_403_state_unchanged")
    b.db(sec, "select count(*) as c from asset_device_occupancy where device_id = :DEV "
              "and source_type = 'MAINTENANCE'", ["c=0"], ["DEV=DEVICE_ID"],
         name="tech2_start_403_no_occupancy")

    # ================================================================ 板块 11
    sec = "11 接口归还让设备回库"
    b.login(sec, "student01")
    b.pick(sec, "select version from asset_loan where loan_id = :LOAN",
           ["LOAN_VER=version"], ["LOAN=LOAN_ID"], name="pick_loan_version_before_return")
    b.req("student01", sec, "POST", "/dev-api/asset/loans/${LOAN_ID}/return-request",
          '{"returnNote": "' + mark + ' 设备故障待修，先申请归还回库",'
          ' "version": ${LOAN_VER}, "idempotencyKey": "' + key("loan-return-request") + '"}',
          "LOAN_RETURN_REQUEST")
    b.ok("student01", sec, "/asset/loans/${LOAN_ID}/return-request", "POST")
    b.db(sec, "select loan_status from asset_loan where loan_id = :LOAN",
         ["loan_status=RETURN_PENDING"], ["LOAN=LOAN_ID"], name="loan_return_pending")
    b.db(sec, "select case when count(*) = 1 then 1 else 0 end as c from asset_device_occupancy "
              "where device_id = :DEV and source_type = 'LOAN' and source_id = :LOAN "
              "and occupancy_status = 'ACTIVE' and release_seq = 0",
         ["c=1"], ["DEV=DEVICE_ID", "LOAN=LOAN_ID"], name="return_request_keeps_occupancy")
    b.pick(sec, "select version from asset_loan where loan_id = :LOAN",
           ["LOAN_VER=version"], ["LOAN=LOAN_ID"], name="pick_loan_version_for_receive")

    b.login(sec, "lab_manager01")
    b.req("lab_manager01", sec, "POST", "/dev-api/asset/loans/${LOAN_ID}/return-receive",
          '{"decision": "PASS", "physicalReceived": true,'
          ' "accessoryStatus": "' + mark + ' 配件齐全：电源线 2 根、探头 2 支",'
          ' "conditionNote": "外观完好，开机无显示（已报修）",'
          ' "comment": "' + mark + ' 实际接收人核验：实物已回库",'
          ' "version": ${LOAN_VER}, "idempotencyKey": "' + key("loan-return-receive") + '"}',
          "LOAN_RETURN_RECEIVE")
    b.ok("lab_manager01", sec, "/asset/loans/${LOAN_ID}/return-receive", "POST")
    b.db(sec, "select loan_status from asset_loan where loan_id = :LOAN",
         ["loan_status=RETURNED"], ["LOAN=LOAN_ID"], name="loan_returned")
    b.db(sec, "select case when count(*) = 1 then 1 else 0 end as c from asset_device_occupancy "
              "where device_id = :DEV and source_type = 'LOAN' and source_id = :LOAN "
              "and occupancy_status = 'RELEASED' and release_seq = occupancy_id",
         ["c=1"], ["DEV=DEVICE_ID", "LOAN=LOAN_ID"], name="loan_occupancy_released")
    # 归还后故障限制必须仍在（A20：报修不因为归还而消失）
    b.db(sec, "select case when count(*) = 1 then 1 else 0 end as c "
              "from asset_device_restriction where device_id = :DEV and source_type = 'MAINTENANCE' "
              "and source_id = :O and restriction_code = 'FAULT_REPORTED' and active_marker = 0",
         ["c=1"], ["DEV=DEVICE_ID", "O=ORDER_ID"], name="restriction_survives_return")
    b.db(sec, "select case when service_status = 'FAULT' and custody_status = 'RECEIVED' "
              "then 1 else 0 end as c from asset_device where device_id = :DEV",
         ["c=1"], ["DEV=DEVICE_ID"], name="device_fault_in_stock_after_return")

    # ================================================================ 板块 12
    sec = "12 页面开始维修（technician01）"
    b.login(sec, "technician01")

    open_drawer(sec, "technician01")
    click_action(sec, "technician01", "p6.txt.start")
    b.scope_dialog(sec, "technician01", "开始维修")
    b.scope_main(sec, "technician01")
    b.scope_css(sec, "technician01",
                '.el-dialog:has-text("开始维修") .el-form-item:has-text("实物交接")')
    b.click(sec, "technician01", "p6.node.switch")

    submit_dialog(sec, "technician01", "开始维修", "p6.txt.start", ST_IN_PROGRESS)
    b.db(sec, "select case when maintenance_status = 'IN_PROGRESS' and started_time is not null "
              "and physical_handover = 1 then 1 else 0 end as c "
              "from asset_maintenance_order where order_id = :O",
         ["c=1"], ["O=ORDER_ID"], name="order_in_progress")
    b.db(sec, "select case when count(*) = 1 then 1 else 0 end as c from asset_device_occupancy "
              "where device_id = :DEV and source_type = 'MAINTENANCE' and source_id = :O "
              "and occupancy_status = 'ACTIVE' and release_seq = 0 and physical = 1 "
              "and holder_user_id = :T1",
         ["c=1"], ["DEV=DEVICE_ID", "O=ORDER_ID", "T1=TECH1_UID"], name="maintenance_occupancy_active")
    b.db(sec, "select case when service_status = 'MAINTENANCE' and device_status = 'IN_MAINTENANCE' "
              "then 1 else 0 end as c from asset_device where device_id = :DEV",
         ["c=1"], ["DEV=DEVICE_ID"], name="device_in_maintenance")

    # ================================================================ 板块 13
    # 开工之后追加费用：服务层允许「已开工的工单追加费用后仍在维修中，只是完工前必须先把新费用批掉」。
    sec = "13 页面费用变更（开工后，lab_manager01）"
    b.login(sec, "lab_manager01")

    open_drawer(sec, "lab_manager01")
    click_action(sec, "lab_manager01", "p6.txt.budget_change")
    b.scope_dialog(sec, "lab_manager01", "变更费用")
    b.scope_main(sec, "lab_manager01")
    b.scope_css(sec, "lab_manager01",
                '.el-dialog:has-text("变更费用") .el-form-item:has-text("新预计费用")')
    b.input(sec, "lab_manager01", "p6.node.input", "6000")
    blur_field(sec, "lab_manager01")
    b.scope_main(sec, "lab_manager01")
    b.scope_css(sec, "lab_manager01",
                '.el-dialog:has-text("变更费用") .el-form-item:has-text("变更原因")')
    b.input(sec, "lab_manager01", "p6.node.textarea",
            mark + " 拆检发现主板也需更换，原批准 5000 不够")
    submit_dialog(sec, "lab_manager01", "变更费用", "p6.txt.submit_budget_change", ST_IN_PROGRESS)
    b.db(sec, "select case when maintenance_status = 'IN_PROGRESS' "
              "and budget_status = 'WAIT_APPROVAL' then 1 else 0 end as c "
              "from asset_maintenance_order where order_id = :O",
         ["c=1"], ["O=ORDER_ID"], name="order_budget_change_pending")
    b.db(sec, "select case when count(*) = 1 then 1 else 0 end as c "
              "from asset_maintenance_budget_version where order_id = :O and version_no = 1 "
              "and status = 'SUPERSEDED'", ["c=1"], ["O=ORDER_ID"], name="budget_v1_superseded")
    b.db(sec, "select cast(estimated_cost as char) as cost from asset_maintenance_budget_version "
              "where order_id = :O and version_no = 2 and status = 'SUBMITTED'",
         ["cost=6000.00"], ["O=ORDER_ID"], name="budget_v2_submitted_6000")

    # ================================================================ 板块 14
    # 把「开工后追加的费用仍然批得掉」锁进 Worker 证据（lead 2026-12-07 的后端修复）：
    #   ① 列表行里必须渲染出「费用审批」——行内按钮只由 canDecideBudget(row)＝allowedActions 决定；
    #   ② 详情抽屉里也必须点得到同一个按钮（渲染即来自 allowedActions）；
    #   ③ 批完工单状态仍然是维修中，只有费用版本转 APPROVED。
    sec = "14 页面重批费用 v2（开工后，appr101）"
    b.login(sec, "appr101")
    open_list(sec, "appr101")
    b.scope_css(sec, "appr101", '.el-table__row:has-text("${ORDER_CODE}")')
    b.assert_count(sec, "appr101", "p6.txt.budget_decide", 1)
    b.click(sec, "appr101", "p6.txt.detail")
    b.scope_main(sec, "appr101")
    b.scope_css(sec, "appr101",
                '.el-drawer:has-text("${ORDER_CODE}") '
                '.el-card:has-text("当前状态与下一步") .el-card__header', timeout=25000)
    click_action(sec, "appr101", "p6.txt.budget_decide")
    b.scope_dialog(sec, "appr101", "费用审批")
    b.scope_main(sec, "appr101")
    b.scope_css(sec, "appr101",
                '.el-dialog:has-text("费用审批") .el-form-item:has-text("审批结论")')
    b.click(sec, "appr101", "p6.txt.decision_approve")
    b.scope_main(sec, "appr101")
    b.scope_css(sec, "appr101",
                '.el-dialog:has-text("费用审批") .el-form-item:has-text("审批意见")')
    b.input(sec, "appr101", "p6.node.textarea",
            mark + " 开工后追加 6000 元复核同意（v2）")
    submit_dialog(sec, "appr101", "费用审批", "p6.txt.submit_budget", ST_IN_PROGRESS)
    b.db(sec, "select case when budget_status = 'APPROVED' and maintenance_status = 'IN_PROGRESS' "
              "then 1 else 0 end as c from asset_maintenance_order where order_id = :O",
         ["c=1"], ["O=ORDER_ID"], name="order_budget_v2_approved_in_progress")
    b.db(sec, "select case when count(*) = 1 then 1 else 0 end as c "
              "from asset_maintenance_budget_version where order_id = :O and version_no = 2 "
              "and status = 'APPROVED'", ["c=1"], ["O=ORDER_ID"], name="budget_v2_approved")
    b.db(sec, "select cast(approved_cost as char) as cost from asset_maintenance_order "
              "where order_id = :O", ["cost=6000.00"], ["O=ORDER_ID"], name="approved_cost_6000")

    # ================================================================ 板块 15
    sec = "15 页面提交维修完成（technician01）"
    b.login(sec, "technician01")

    open_drawer(sec, "technician01")
    click_action(sec, "technician01", "p6.txt.completion")
    b.scope_dialog(sec, "technician01", "提交维修完成")
    b.scope_main(sec, "technician01")
    b.scope_css(sec, "technician01",
                '.el-dialog:has-text("提交维修完成") .el-form-item:has-text("处理结论")')
    b.click(sec, "technician01", "p6.txt.resolution_repaired")
    b.scope_main(sec, "technician01")
    b.scope_css(sec, "technician01",
                '.el-dialog:has-text("提交维修完成") .el-form-item:has-text("维修措施")')
    b.input(sec, "technician01", "p6.node.textarea",
            mark + " 首轮维修：更换电源模块并更换主板，通电自检通过")
    b.scope_main(sec, "technician01")
    b.scope_css(sec, "technician01",
                '.el-dialog:has-text("提交维修完成") .el-form-item:has-text("更换配件")')
    b.input(sec, "technician01", "p6.node.input", "电源模块 x1、主板 x1")
    b.scope_main(sec, "technician01")
    b.scope_css(sec, "technician01",
                '.el-dialog:has-text("提交维修完成") .el-form-item:has-text("工时")')
    b.input(sec, "technician01", "p6.node.input", "2.5")
    b.scope_main(sec, "technician01")
    b.scope_css(sec, "technician01",
                '.el-dialog:has-text("提交维修完成") .el-form-item:has-text("实际费用")')
    b.input(sec, "technician01", "p6.node.input", "5000")
    blur_field(sec, "technician01")
    b.scope_main(sec, "technician01")
    b.scope_css(sec, "technician01",
                '.el-dialog:has-text("提交维修完成") .el-form-item:has-text("证据说明")')
    b.input(sec, "technician01", "p6.node.textarea",
            mark + " 维修照片 IMG-P6-0001、上电自检记录")
    submit_dialog(sec, "technician01", "提交维修完成", "p6.txt.submit_completion", ST_WAIT_ACCEPTANCE)
    b.db(sec, "select case when maintenance_status = 'WAIT_ACCEPTANCE' and resolution = 'REPAIRED' "
              "and completed_time is not null then 1 else 0 end as c "
              "from asset_maintenance_order where order_id = :O",
         ["c=1"], ["O=ORDER_ID"], name="order_wait_acceptance")
    b.db(sec, "select cast(actual_cost as char) as cost from asset_maintenance_order "
              "where order_id = :O", ["cost=5000.00"], ["O=ORDER_ID"], name="actual_cost_5000")
    # record_content 由服务端拼成「提交完成：<措施>；结论 REPAIRED…」，MARK 不在开头，
    # 所以这里要用「包含」而不是「前缀」（前缀谓词会把这条真记录判成 0 行）。
    b.db(sec, "select case when count(*) = 1 then 1 else 0 end as c "
              "from asset_maintenance_record where order_id = :O "
              "and record_type = 'SUBMIT_COMPLETION' and record_content like " + mark_contains,
         ["c=1"], ["O=ORDER_ID"], name="completion_record_written")

    # ================================================================ 板块 16
    sec = "16 admin 负向：独立验收（接口）"
    b.login(sec, "admin")
    b.pick(sec, "select version from asset_maintenance_order where order_id = :O",
           ["ORDER_VER=version"], ["O=ORDER_ID"], name="pick_order_version_for_admin_accept")
    b.req("admin", sec, "POST", "/dev-api/asset/maintenance/orders/${ORDER_ID}/accept",
          '{"decision": "PASS", "comment": "' + mark + ' admin 负向：不应有权做独立验收",'
          ' "version": ${ORDER_VER}, "idempotencyKey": "' + key("admin-accept") + '"}',
          "ADMIN_ACCEPT")
    b.expect("admin", sec, "/asset/maintenance/orders/${ORDER_ID}/accept", "403", "POST")
    b.expect_path("admin", sec, "/asset/maintenance/orders/${ORDER_ID}/accept",
                  "data.errorCode", "ASSET_FORBIDDEN", "POST")
    b.db(sec, "select case when maintenance_status = 'WAIT_ACCEPTANCE' and acceptance_round = 0 "
              "and acceptance_by_user_id is null and accepted_at is null then 1 else 0 end as c "
              "from asset_maintenance_order where order_id = :O",
         ["c=1"], ["O=ORDER_ID"], name="admin_accept_403_state_unchanged")
    b.db(sec, "select case when count(*) = 1 then 1 else 0 end as c "
              "from asset_device_restriction where device_id = :DEV and source_type = 'MAINTENANCE' "
              "and source_id = :O and active_marker = 0",
         ["c=1"], ["DEV=DEVICE_ID", "O=ORDER_ID"], name="admin_accept_403_restriction_intact")

    # ================================================================ 板块 17
    sec = "17 页面验收退回返工（lab_manager01）"
    b.login(sec, "lab_manager01")

    open_drawer(sec, "lab_manager01")
    click_action(sec, "lab_manager01", "p6.txt.accept")
    b.scope_dialog(sec, "lab_manager01", "独立验收")
    b.scope_main(sec, "lab_manager01")
    b.scope_css(sec, "lab_manager01",
                '.el-dialog:has-text("独立验收") .el-form-item:has-text("验收结论")')
    b.click(sec, "lab_manager01", "p6.txt.decision_rework")
    b.scope_main(sec, "lab_manager01")
    b.scope_css(sec, "lab_manager01",
                '.el-dialog:has-text("独立验收") .el-form-item:has-text("验收意见")')
    b.input(sec, "lab_manager01", "p6.node.textarea",
            mark + " 退回返工：更换件型号与台账不符，需重新核对并复测")
    submit_dialog(sec, "lab_manager01", "独立验收", "p6.txt.submit_accept", ST_REWORK)
    b.db(sec, "select case when maintenance_status = 'REWORK' and rework_count = 1 "
              "and acceptance_round = 1 and acceptance_by_user_id = :LM then 1 else 0 end as c "
              "from asset_maintenance_order where order_id = :O",
         ["c=1"], ["O=ORDER_ID", "LM=LM_UID"], name="order_rework_round1")
    b.db(sec, "select case when count(*) = 1 then 1 else 0 end as c "
              "from asset_device_restriction where device_id = :DEV and source_type = 'MAINTENANCE' "
              "and source_id = :O and active_marker = 0",
         ["c=1"], ["DEV=DEVICE_ID", "O=ORDER_ID"], name="rework_keeps_restriction")
    b.db(sec, "select case when count(*) = 1 then 1 else 0 end as c from asset_device_occupancy "
              "where device_id = :DEV and source_type = 'MAINTENANCE' and source_id = :O "
              "and occupancy_status = 'ACTIVE' and release_seq = 0",
         ["c=1"], ["DEV=DEVICE_ID", "O=ORDER_ID"], name="rework_keeps_occupancy")

    # ================================================================ 板块 18
    sec = "18 页面返工重新开工（technician01）"
    b.login(sec, "technician01")

    open_drawer(sec, "technician01")
    click_action(sec, "technician01", "p6.txt.start")
    b.scope_dialog(sec, "technician01", "开始维修")
    b.scope_main(sec, "technician01")
    b.scope_css(sec, "technician01",
                '.el-dialog:has-text("开始维修") .el-form-item:has-text("实物交接")')
    b.click(sec, "technician01", "p6.node.switch")

    submit_dialog(sec, "technician01", "开始维修", "p6.txt.start", ST_IN_PROGRESS)
    b.db(sec, "select case when maintenance_status = 'IN_PROGRESS' and rework_count = 1 "
              "and acceptance_round = 1 then 1 else 0 end as c "
              "from asset_maintenance_order where order_id = :O",
         ["c=1"], ["O=ORDER_ID"], name="order_restarted_after_rework")
    b.db(sec, "select count(*) as c from asset_device_occupancy where device_id = :DEV "
              "and source_type = 'MAINTENANCE' and source_id = :O "
              "and occupancy_status = 'ACTIVE' and release_seq = 0",
         ["c=1"], ["DEV=DEVICE_ID", "O=ORDER_ID"], name="restart_reuses_single_occupancy")

    # ================================================================ 板块 19
    sec = "19 页面返工后再次提交完成（technician01）"
    b.login(sec, "technician01")

    open_drawer(sec, "technician01")
    click_action(sec, "technician01", "p6.txt.completion")
    b.scope_dialog(sec, "technician01", "提交维修完成")
    b.scope_main(sec, "technician01")
    b.scope_css(sec, "technician01",
                '.el-dialog:has-text("提交维修完成") .el-form-item:has-text("维修措施")')
    b.input(sec, "technician01", "p6.node.textarea",
            mark + " 返工后维修：按台账型号更换电源模块，复测 4 小时无异常")
    b.scope_main(sec, "technician01")
    b.scope_css(sec, "technician01",
                '.el-dialog:has-text("提交维修完成") .el-form-item:has-text("更换配件")')
    b.input(sec, "technician01", "p6.node.input", "电源模块 x1（型号已核对）")
    b.scope_main(sec, "technician01")
    b.scope_css(sec, "technician01",
                '.el-dialog:has-text("提交维修完成") .el-form-item:has-text("工时")')
    b.input(sec, "technician01", "p6.node.input", "1.5")
    b.scope_main(sec, "technician01")
    b.scope_css(sec, "technician01",
                '.el-dialog:has-text("提交维修完成") .el-form-item:has-text("实际费用")')
    b.input(sec, "technician01", "p6.node.input", "5000")
    blur_field(sec, "technician01")
    b.scope_main(sec, "technician01")
    b.scope_css(sec, "technician01",
                '.el-dialog:has-text("提交维修完成") .el-form-item:has-text("证据说明")')
    b.input(sec, "technician01", "p6.node.textarea",
            mark + " 返工照片 IMG-P6-0002、复测记录")
    submit_dialog(sec, "technician01", "提交维修完成", "p6.txt.submit_completion", ST_WAIT_ACCEPTANCE)
    b.db(sec, "select case when maintenance_status = 'WAIT_ACCEPTANCE' and acceptance_round = 1 "
              "and rework_count = 1 then 1 else 0 end as c "
              "from asset_maintenance_order where order_id = :O",
         ["c=1"], ["O=ORDER_ID"], name="order_wait_acceptance_round1")

    # ================================================================ 板块 20
    sec = "20 页面独立验收通过（lab_manager01）"
    b.login(sec, "lab_manager01")

    open_drawer(sec, "lab_manager01")
    click_action(sec, "lab_manager01", "p6.txt.accept")
    b.scope_dialog(sec, "lab_manager01", "独立验收")
    b.scope_main(sec, "lab_manager01")
    b.scope_css(sec, "lab_manager01",
                '.el-dialog:has-text("独立验收") .el-form-item:has-text("验收结论")')
    b.click(sec, "lab_manager01", "p6.txt.decision_pass")
    b.scope_main(sec, "lab_manager01")
    b.scope_css(sec, "lab_manager01",
                '.el-dialog:has-text("独立验收") .el-form-item:has-text("验收意见")')
    b.input(sec, "lab_manager01", "p6.node.textarea",
            mark + " 复验通过：型号已核对、连续复测 4 小时无异常")
    submit_dialog(sec, "lab_manager01", "独立验收", "p6.txt.submit_accept", ST_COMPLETED)
    b.db(sec, "select case when maintenance_status = 'COMPLETED' and acceptance_round = 2 "
              "and rework_count = 1 and acceptance_by_user_id = :LM and assigned_user_id = :T1 "
              "then 1 else 0 end as c from asset_maintenance_order where order_id = :O",
         ["c=1"], ["O=ORDER_ID", "LM=LM_UID", "T1=TECH1_UID"], name="order_completed_round2")
    b.db(sec, "select case when count(*) = 1 then 1 else 0 end as c "
              "from asset_device_restriction where device_id = :DEV and source_type = 'MAINTENANCE' "
              "and source_id = :O and active_marker <> 0 and released_at is not null",
         ["c=1"], ["DEV=DEVICE_ID", "O=ORDER_ID"], name="restriction_released_row")
    b.db(sec, "select case when service_status = 'READY' and device_status = 'IN_USE' "
              "then 1 else 0 end as c from asset_device where device_id = :DEV",
         ["c=1"], ["DEV=DEVICE_ID"], name="device_ready_after_accept")
    b.db(sec, "select case when count(*) = 1 then 1 else 0 end as c from asset_device_occupancy "
              "where device_id = :DEV and source_type = 'MAINTENANCE' and source_id = :O "
              "and occupancy_status = 'RELEASED' and release_seq = occupancy_id",
         ["c=1"], ["DEV=DEVICE_ID", "O=ORDER_ID"], name="maintenance_occupancy_released")

    # ================================================================ 板块 21
    sec = "21 终局断言与清点"
    b.db(sec, "select maintenance_status from asset_maintenance_order where order_id = :O",
         ["maintenance_status=COMPLETED"], ["O=ORDER_ID"], name="final_order_status")
    b.db(sec, "select acceptance_round from asset_maintenance_order where order_id = :O",
         ["acceptance_round=2"], ["O=ORDER_ID"], name="final_acceptance_round")
    b.db(sec, "select rework_count from asset_maintenance_order where order_id = :O",
         ["rework_count=1"], ["O=ORDER_ID"], name="final_rework_count")
    b.db(sec, "select case when acceptance_by_user_id = :LM then 1 else 0 end as c "
              "from asset_maintenance_order where order_id = :O",
         ["c=1"], ["O=ORDER_ID", "LM=LM_UID"], name="final_acceptance_by_lab_manager")
    b.db(sec, "select case when assigned_user_id = :T1 then 1 else 0 end as c "
              "from asset_maintenance_order where order_id = :O",
         ["c=1"], ["O=ORDER_ID", "T1=TECH1_UID"], name="final_assigned_technician01")
    b.db(sec, "select "
              "(select status from asset_maintenance_budget_version "
              " where order_id = :O and version_no = 1) as v1_status, "
              "(select status from asset_maintenance_budget_version "
              " where order_id = :O and version_no = 2) as v2_status, "
              "(select count(*) from asset_maintenance_budget_version where order_id = :O) as v_total",
         ["v1_status=SUPERSEDED", "v2_status=APPROVED", "v_total=2"], ["O=ORDER_ID"],
         name="final_budget_versions")
    b.db(sec, "select count(*) as c from asset_device_restriction where device_id = :DEV "
              "and source_type = 'MAINTENANCE' and source_id = :O and active_marker = 0",
         ["c=0"], ["DEV=DEVICE_ID", "O=ORDER_ID"], name="final_no_active_restriction")
    b.db(sec, "select count(*) as c from asset_device_occupancy where device_id = :DEV "
              "and source_type = 'MAINTENANCE' and source_id = :O "
              "and occupancy_status = 'RELEASED' and release_seq = occupancy_id",
         ["c=1"], ["DEV=DEVICE_ID", "O=ORDER_ID"], name="final_occupancy_released")
    b.db(sec, "select service_status from asset_device where device_id = :DEV",
         ["service_status=READY"], ["DEV=DEVICE_ID"], name="final_device_ready")
    b.db(sec, "select loan_status from asset_loan where loan_id = :LOAN",
         ["loan_status=RETURNED"], ["LOAN=LOAN_ID"], name="final_loan_returned")
    b.db(sec, "select count(*) as c from asset_device where asset_code like " + mark_like,
         ["c=1"], name="final_mark_device_count")
    # 时间线：8 类动作都留痕（报修/初诊/费用变更/费用批准/指派/开工/提交完成/验收）
    b.db(sec, "select count(distinct record_type) as c from asset_maintenance_record "
              "where order_id = :O and record_type in "
              "('REPORT','TRIAGE','BUDGET_CHANGE','BUDGET_APPROVED','ASSIGN','START',"
              "'SUBMIT_COMPLETION','ACCEPT_REWORK','ACCEPT_PASS')",
         ["c=9"], ["O=ORDER_ID"], name="final_timeline_types")

    # 终局取证（PICK_DATA 的 into 上限 10 项，所以拆成两条：单据/设备一条，借用/计数一条）
    b.pick(sec, "select o.maintenance_status, o.acceptance_round, o.rework_count, "
                "o.acceptance_by_user_id, o.assigned_user_id, o.budget_status, "
                "cast(o.estimated_cost as char) as estimated_cost, "
                "cast(o.approved_cost as char) as approved_cost, "
                "cast(o.actual_cost as char) as actual_cost, d.service_status "
                "from asset_maintenance_order o "
                "join asset_device d on d.device_id = o.device_id "
                "where o.order_id = :O",
           ["F_STATUS=maintenance_status", "F_ROUND=acceptance_round",
            "F_REWORK=rework_count", "F_ACCEPT_BY=acceptance_by_user_id",
            "F_ASSIGNED=assigned_user_id", "F_BUDGET_STATUS=budget_status",
            "F_ESTIMATED=estimated_cost", "F_APPROVED=approved_cost",
            "F_ACTUAL=actual_cost", "F_SERVICE=service_status"],
           ["O=ORDER_ID"], name="final_state")
    b.pick(sec, "select d.device_status, l.loan_status, "
                "(select count(*) from asset_device_restriction r "
                " where r.device_id = :DEV and r.source_type = 'MAINTENANCE' "
                " and r.source_id = :O and r.active_marker = 0) as restriction_active, "
                "(select count(*) from asset_device_occupancy c "
                " where c.device_id = :DEV and c.source_type = 'MAINTENANCE' "
                " and c.source_id = :O and c.occupancy_status = 'RELEASED') as occ_released, "
                "(select count(*) from asset_maintenance_budget_version v "
                " where v.order_id = :O) as budget_versions, "
                "(select status from asset_maintenance_budget_version v2 "
                " where v2.order_id = :O and v2.version_no = 2) as v2_status, "
                "(select status from asset_maintenance_budget_version v1 "
                " where v1.order_id = :O and v1.version_no = 1) as v1_status "
                "from asset_device d "
                "join asset_loan l on l.loan_id = :LOAN "
                "where d.device_id = :DEV",
           ["F_DEVICE_STATUS=device_status", "F_LOAN=loan_status",
            "F_RESTRICTION_ACTIVE=restriction_active", "F_OCC_RELEASED=occ_released",
            "F_BUDGET_VERSIONS=budget_versions", "F_V2_STATUS=v2_status",
            "F_V1_STATUS=v1_status"],
           ["O=ORDER_ID", "DEV=DEVICE_ID", "LOAN=LOAN_ID"], name="final_state_extra")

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
    idem = "p6-worker-" + str(int(time.time()))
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
        if code in ("CLICK", "INPUT", "SELECT"):
            return True
        if code in ("WAIT", "ASSERT"):
            # fixed / url_contains / load_state 不需要元素
            return (item.get("params") or {}).get("kind") not in ("fixed", "url_contains", "load_state")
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


def poll_task(task_id: int, timeout_s: int = 3600) -> dict:
    deadline = time.time() + timeout_s
    last: dict = {}
    while time.time() < deadline:
        last = call("GET", f"/tasks/{task_id}")
        status = (last.get("status") or "").upper()
        if status in ("PASSED", "FAILED", "ERROR", "CANCELLED", "COMPLETED"):
            break
        time.sleep(5)
    results = task_results_payload(task_id)
    return {"task": last, "results": results}


def results_from_db(task_id: int) -> dict:
    """从平台库直接拼 `GET /tasks/{id}/results` 的等价结构。

    为什么需要：`reporting.task_report()` 用
    `case_result JOIN task_case ORDER BY task_case.case_no` 取结果，会把
    `task_case.snapshot`（本例 367 KB 的冻结用例）一起带进排序缓冲区，
    用例一长就撞 MySQL `1038 Out of sort memory`（2026-12-07 实测 task 67）。
    这里只读 `case_result` / `task_case`（**不取 snapshot**）/ `step_result`，
    每行都是 Worker 自己写进去的结果，不改平台代码也不伪造结论。
    """
    conn = platform_db()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT id, case_no, case_run_id, case_id FROM task_case "
                        "WHERE task_id=%s ORDER BY case_no", (task_id,))
            cases_meta = {int(r["id"]): r for r in cur.fetchall()}
            cur.execute("SELECT id, task_case_id, case_name, status, error_code, message, "
                        "duration_ms FROM case_result WHERE task_id=%s ORDER BY id", (task_id,))
            case_rows = cur.fetchall()
            cur.execute("SELECT case_result_id, step_no, keyword_code, session, section, status, "
                        "error_code, message, duration_ms, current_url, evidence "
                        "FROM step_result WHERE task_id=%s "
                        "ORDER BY case_result_id, step_no", (task_id,))
            step_rows = cur.fetchall()
    finally:
        conn.close()

    by_case: dict[int, list[dict]] = {}
    for row in step_rows:
        evidence = row.get("evidence")
        if isinstance(evidence, (str, bytes, bytearray)):
            try:
                evidence = json.loads(evidence)
            except ValueError:
                evidence = {"raw": str(evidence)}
        by_case.setdefault(int(row["case_result_id"]), []).append({
            "step_no": row["step_no"],
            "keyword_code": row["keyword_code"],
            "session": row["session"],
            "section": row["section"],
            "status": row["status"],
            "error_code": row["error_code"],
            "message": row["message"],
            "duration_ms": row["duration_ms"],
            "current_url": row["current_url"],
            "evidence": evidence or {},
        })
    cases = []
    for row in case_rows:
        meta = cases_meta.get(int(row["task_case_id"])) or {}
        cases.append({
            "case_no": meta.get("case_no"),
            "case_name": row["case_name"],
            "case_run_id": meta.get("case_run_id"),
            "status": row["status"],
            "error_code": row["error_code"],
            "message": row["message"],
            "duration_ms": row["duration_ms"],
            "steps": by_case.get(int(row["id"]), []),
        })
    return {"cases": cases, "summary": None, "quality": None, "source": "platform-db"}


def task_results_payload(task_id: int) -> dict:
    """优先走平台报表接口；撞 1038 时退回库内结果行（并在证据里留痕）。"""
    try:
        return call("GET", f"/tasks/{task_id}/results")
    except RuntimeError as error:
        payload = results_from_db(task_id)
        payload["fallback"] = f"{error}"[:300]
        return payload


def lease_timing(task_id: int) -> dict:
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
                               if s.get("keyword_code") in ("CLICK", "INPUT", "SELECT")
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
    path = EVIDENCE / f"worker-p6-task{task_id}.json"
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
           "results": task_results_payload(task_id)}
    # 步骤表是 MARK 的纯函数（时间是唯一变化量，不影响步骤数与命名映射）：
    # 用同一个 MARK 重建一份带名字的步骤表，就能把「第几步是哪条断言」还原出来。
    rebuilt = build(mark, ensure_elements(ensure_pages())) if mark else Builder("", {})
    named = rebuilt.named if frozen and len(rebuilt.steps) == frozen["stepCount"] else {}
    return {
        "kind": "worker-p6-run",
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
    start = text.find("AI_AUTO_TEST_AREDESIGN_P6W")
    return text[start:start + len("AI_AUTO_TEST_AREDESIGN_P6W") + 6] if start >= 0 else None


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--mark", default=None,
                        help="复用上一轮的 MARK（默认 AI_AUTO_TEST_AREDESIGN_P6W + 6 位随机）")
    parser.add_argument("--timeout", type=int, default=3600)
    parser.add_argument("--no-submit", action="store_true", help="只建不提交")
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

    mark = args.mark or ("AI_AUTO_TEST_AREDESIGN_P6W" + f"{secrets.randbelow(10 ** 6):06d}")
    pages = ensure_pages()
    elements = ensure_elements(pages)
    identities = ensure_identities()
    print("pages", len(pages), "elements", len(elements), "identities", len(identities))

    case_id = ensure_case()
    builder = build(mark, elements)
    put_steps(case_id, builder.steps)
    print("case", case_id, "steps", len(builder.steps), "mark", mark)
    print("preflight", json.dumps(preflight(case_id), ensure_ascii=False))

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
