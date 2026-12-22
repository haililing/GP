"""P4 平台 Worker 正式验收用例：建账 → 财务入账 → 保管交接一条真实写入闭环。

这条用例在验什么
---------------
P4 契约（`docs/sut-a-redesign/implementation-plan.md`「P4 契约」）要求「A01 主链能从购置实际
走到一台可用资产」。所以本用例不搭平台侧假数据，而是让 Worker 在 env_a 上把整条链真跑一遍：

    购置申请 → 四节点批准（必要性/经费负责人/财务/学院）
    → 校级经办建采购 + 指派经办 → 经办合同草稿 + 送审 → 校级审批人独立复核（合同生效）
    → 经办登记 1 台到货 → 单元 INSTALLING → READY_FOR_ACCEPTANCE
    → 学院经办凭实物单元发起验收（负责人 lab_manager01 / 成员 technician01）
    → 两人分工记录 5 项检查 → 负责人 conclude PASS → 产生 1 条 PENDING 建账候选
    → 学院资产员 clerk101 由候选草拟建账 → 提交 → 校级经办 schclerk 复核生效 → 生成 1 台资产
    → 财务 finance 登记 ASSET_POSTING 并确认 → 学院资产员发起保管交接 → 提交
    → 实验室负责人 lab_manager01 确认安排并交出 → teacher01 **本人**接收
    → 终局：custody_status=RECEIVED / device_status=IN_USE / 一条保管历史
    → 负向：旧 `POST /asset/device` 必须 409 且台账不增。

为什么这条用例每个 id 都在运行期取
---------------------------------
Worker 租用 env_a 时 `env_service.acquire()` 会把库恢复成 `snapshot_v1`
（platform_app/env_service.py:133-160），脚本提交前写进库的东西会被恢复掉。
所以链条里每个 id 都在**运行期**产生：一律 `PICK_DATA`（按 MARK 谓词回查）拿变量，
再以 `${VAR}` 注入后续请求，不写死任何运行期 id。

标识与清理（AGENTS.md 规则 5）
-----------------------------
`MARK = AI_AUTO_TEST_AREDESIGN_P4W + 6 位随机数`（本次构建期生成，写进 title/purpose/
deviceName/serialNo/合同号/到货单号/外部凭证号/幂等键/负向用例的 assetCode），
一条确定性谓词即可清干净：`scripts/verify/sut_a_redesign/clean_worker_p4.py`
先落证据 JSON 再按该谓词删，最后断言 remaining_* 全 0。
幂等键额外带 `${CASE_RUN_ID}`，保证同一 MARK 重复提交时不会撞上旧回执。

两个平台已知行为（照 P3 的写法绕开）
----------------------------------
1) DB 类步骤（PICK_DATA / ASSERT_DB）必须挂在**已登录并导航过站内页面**的会话上：
   步骤收尾会校验 `origin(page.url) in allowed_origins`，`about:blank` 会直接
   ORIGIN_NOT_ALLOWED。所以 DB 步骤统一跑在最先登录的 teacher01 会话。
2) `PICK_DATA` 的列值原样写进步骤证据（JSON 列），`decimal` 会让证据序列化炸。
   金额一律 `cast(... as char)` 后再取/比对。

SQL 的两条硬约束（platform_app/datasource.py）
--------------------------------------------
* 只允许单条 SELECT，禁止 `; -- /* */ \\ #`；`${}` 拼接被 validation.py 拒绝，值一律 `:NAME` 绑定；
* SQL 文本里的字面 `%` 会被 pymysql 的 `%` 格式化吃掉（params 是 `{}` 而不是 None），
  所以 LIKE 的通配符写 `char(37)`。

用法：
    # 建/复用用例、写步骤、冻结任务、提交并轮询到终态，结果落证据 JSON
    .venv\\Scripts\\python.exe scripts\\seed\\create_worker_cases_p4.py
    # 只建不提交（先看 preflight）
    .venv\\Scripts\\python.exe scripts\\seed\\create_worker_cases_p4.py --no-submit
    # 提交一个已冻结的任务
    .venv\\Scripts\\python.exe scripts\\seed\\create_worker_cases_p4.py --submit-task 71
    # 复用上一轮的 MARK（避免每次重跑都换标识）
    .venv\\Scripts\\python.exe scripts\\seed\\create_worker_cases_p4.py --mark AI_AUTO_TEST_AREDESIGN_P4W123456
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

CASE_NAME = "P4-01 建账财务保管闭环（采购验收→建账→财务确认→保管接收，Worker 写入）"
CASE_DESC = (
    "含真实写操作：teacher01 建购置申请并走完四节点批准 → schclerk 建采购并指派 procure → "
    "procure 合同草稿 + 送审 → schappr 独立复核生效 → procure 登记 1 台到货并推进到待验收 → "
    "schclerk 凭单元发起验收（负责人 lab_manager01、成员 technician01）→ 两人分工记录 5 项检查 → "
    "负责人 PASS → clerk101 由候选草拟建账 → 提交 → schclerk 复核生效生成 1 台资产 → "
    "finance 登记资产入账凭证并确认 → clerk101 发起保管交接 → lab_manager01 确认交出 → "
    "teacher01 本人接收 → 断言候选/资产/财务/保管四组终局取值，并验证旧 POST /asset/device 已 409 封堵。"
    "所有写库数据带 AI_AUTO_TEST_AREDESIGN_P4W<6 位> 标识，跑完按谓词清理。"
)

# ---------------------------------------------------------------- 页面与元素
# 必须与项目 17 Profile 的 login_strategy 一致：
#   page=login.form / username=login.form.account / password=login.form.password
#   submit=login.form.submit / success=app.workspace
# 这些元素在 P1/P3 已建好，本脚本只在缺失时补建（不覆盖既有的 .app-wrapper 定位）。
PAGES = [
    ("login.form", "登录页", "/login", "账号密码表单登录；LOGIN 关键字冻结时的元素来源"),
    ("app.workspace", "主框架（登录成功标志）", "/index", "登录成功后的布局根节点"),
]

# (page_key, element_key, name, control_type, locator_type, locator_value,
#  allowed_actions, sensitive, constraints, required)
ELEMENTS = [
    ("login.form", "login.form.account", "账号输入框", "input", "css",
     'input[placeholder="账号"]', ["INPUT"], False, {"max_length": 64}, True),
    ("login.form", "login.form.password", "密码输入框", "input", "css",
     'input[placeholder="密码"]', ["INPUT"], True, {"max_length": 64}, True),
    ("login.form", "login.form.submit", "登录按钮", "button", "css",
     "button.el-button--primary", ["CLICK"], False, {}, True),
    ("app.workspace", "app.workspace", "主框架根节点", "text", "css",
     ".app-wrapper", ["ASSERT", "WAIT"], False, {}, False),
]

# 身份（= 平台逻辑角色 role_key = A 侧账号别名）
IDENTITIES = ["teacher01", "lab_manager01", "finance", "appr101", "clerk101",
              "schclerk", "schappr", "procure", "technician01"]

# 平台内置变量（提交时会被替换成任务号），PICK_DATA 不能同名
BUILTIN_VARS = {"TASK_ID", "RUN_ID", "CASE_RUN_ID"}

# ---------------------------------------------------------------- 金额/状态常量
TOTAL = "9000.00"      # 单价 9000.00 × 数量 1
CATEGORY_ID = 1
DEPARTMENT_ID = 103
# P12 之前这里写 `BASELINE_DEVICES = 800` 当「环境漂移哨兵」。P12 重生演示数据后设备数
# 变成 40—60 台，写死的常量只会让用例在环境正确时变红；基线改为运行期 PICK（DEV_BASE），
# 终局断言 `= :BASE + 1`（本用例恰好建 1 台），漂移哨兵换成「库里没有上一轮同名夹具残留」。

# DB 类关键字（PICK_DATA / ASSERT_DB）跑在这个会话里：它最先登录并导航过站内页面，
# 步骤收尾的 origin 校验才不会是 about:blank。
DB_SESSION = "teacher01"

# 验收检查项：成员做前两项、负责人做后三项（P3 已验证的分工），五项齐备才能给结论。
CHECK_ITEMS_MEMBER = ["INSTALLATION", "TECH_DOC"]
CHECK_ITEMS_REVIEWER = ["ACCESSORY", "FUNCTION", "SAFETY"]

# 审批节点 → 经办身份
NODE_ACTOR = [
    ("NECESSITY", "lab_manager01", "必要性", "appr-necessity"),
    ("FUND_OWNER", "teacher01", "经费负责人", "appr-fund-owner"),
    ("FINANCE", "finance", "财务", "appr-finance"),
    ("COLLEGE", "appr101", "学院", "appr-college"),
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
    for page_key, key, name, control, loc_type, loc_value, actions, sensitive, cons, required in ELEMENTS:
        page_id = pages[page_key]
        existing = call("GET", f"/pages/{page_id}/elements?page_size=100").get("items") or []
        found = next((e for e in existing if e.get("element_key") == key), None)
        if found:
            # 已存在就原样复用：日志里的登录成功元素定位（.app-wrapper）是现场事实，别覆盖。
            out[key] = int(found["id"])
            continue
        created = call("POST", f"/pages/{page_id}/elements", json={
            "element_key": key, "name": name, "purpose": "P4 Worker 验收：登录链路",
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

    def __init__(self, mark: str) -> None:
        self.steps: list[dict] = []
        self.named: dict[str, int] = {}
        self.mark = mark
        self.logged: set[str] = set()

    # ---- 基础 ----
    def add(self, item: dict, name: str | None = None) -> int:
        self.steps.append(item)
        index = len(self.steps)
        if name:
            self.named[name] = index
        return index

    def step(self, session_name: str, section: str, keyword: str, params: dict,
             timeout: int | None = None) -> dict:
        item = {"session": session_name, "section": section, "keyword_code": keyword,
                "params": params}
        if timeout:
            item["timeout_ms"] = timeout
        return item

    def login(self, section: str, alias: str) -> None:
        if alias in self.logged:
            return
        self.add(self.step(alias, section, "LOGIN", {"role": alias}, timeout=45000))
        self.logged.add(alias)

    # ---- 关键字封装 ----
    def pick(self, section: str, sql: str, into: list[str],
             params: list[str] | None = None, name: str | None = None) -> int:
        body: dict = {"sql": sql, "into": into}
        if params:
            body["params"] = params
        return self.add(self.step(DB_SESSION, section, "PICK_DATA", body), name)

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


SQL_LAB = ("select lab_id from asset_lab where manager_user_id = :LM and status = '0' "
           "order by lab_id limit 1")
SQL_FUND = ("select project_id from asset_fund_project where college_id = 1 and status = 'ACTIVE' "
            "order by (approved_amount - reserved_amount - committed_amount) desc, "
            "project_id limit 1")
SQL_APPROVED_VERSION = ("select v.version_id from asset_purchase_version v "
                        "join asset_purchase p on p.purchase_id = v.purchase_id "
                        "where p.purchase_id = :PUR and v.version_no = p.approved_version limit 1")
SQL_PROC_VER = "select version from asset_procurement where procurement_id = :PROC"
SQL_CONTRACT_VER = "select version from asset_contract where contract_id = :CONTRACT"
SQL_SUPPLIER = ("select supplier_id from asset_supplier where status = 'ACTIVE' "
                "order by supplier_id limit 1")
SQL_CANDIDATE = ("select candidate_id from asset_registration_candidate "
                 "where unit_id = :UNIT and status = 'PENDING' order by candidate_id desc limit 1")
SQL_ACCEPTANCE = ("select acceptance_id, version from asset_device_acceptance "
                  "where source_unit_id = :UNIT order by round_no desc, acceptance_id desc limit 1")
SQL_REG_ROW = ("select registration_id, version, cast(amount as char) as amount, status "
               "from asset_registration where candidate_id = :CAND "
               "order by registration_id desc limit 1")
SQL_REG_VERSION = "select version from asset_registration where registration_id = :REG"
SQL_DEVICE_OF_REG = "select device_id from asset_registration where registration_id = :REG"
SQL_CUSTODY_VERSION = "select version from asset_custody_change where change_id = :CHG"
SQL_FINANCE_RECORD = ("select record_id, version from asset_finance_record "
                      "where registration_id = :REG order by record_id desc limit 1")


def build(mark: str) -> Builder:
    b = Builder(mark)
    users = runtime_users()

    def body(text: str) -> str:
        """REQUEST 的 body 是「JSON 文本」而不是对象（平台只认文本，对象会被静默渲染成空框）。

        这里仅作 marker 用：把拼接出来的 JSON 文本显式包一层，读代码的人不会误以为
        传的是 dict。运行期会先做 ${VAR} 替换，再 json.loads。
        """
        return text

    def key(name: str) -> str:
        """幂等键：MARK 前缀 + 动作 + CASE_RUN_ID（同一 MARK 重复提交也不会撞旧回执）。"""
        return f'{mark}-{name}-${{CASE_RUN_ID}}'

    # ================================================================ 板块 0
    sec = "0 基线"
    b.login(sec, DB_SESSION)
    b.pick(sec, "select count(*) as total from asset_device", ["DEV_BASE=total"])
    b.db(sec, "select case when count(*) = :BASE then 1 else 0 end as c from asset_device",
         ["c=1"], ["BASE=DEV_BASE"])
    # 原「=== 800」的漂移哨兵：演示数据重生后总数会变，改成「没有上一轮同 MARK 的设备残留」，
    # 这才是真正会因环境错（快照带旧夹具）而变红的判据。
    b.db(sec, "select count(*) as c from asset_device where asset_code like concat('" + mark
              + "', char(37))", ["c=0"], name="baseline_no_mark_device")
    # 原来这 3 张表断言「全库 0 行」——那只是旧演示数据恰好没有建账/财务/保管行。
    # P12 的演示数据合法地包含已闭环节点，这里改为取基线计数，终局断言「恰好 +1」。
    b.pick(sec, "select count(*) as c from asset_registration", ["REG_BASE=c"],
           name="baseline_registration")
    b.pick(sec, "select count(*) as c from asset_finance_record", ["FIN_BASE=c"],
           name="baseline_finance_record")
    b.pick(sec, "select count(*) as c from asset_custody_change", ["CHG_BASE=c"],
           name="baseline_custody_change")

    b.pick(sec, SQL_FUND, ["FUND_ID=project_id"])
    b.pick(sec, sql_user_id("lab_manager01", users), ["LM_UID=user_id"])
    b.pick(sec, sql_user_id("teacher01", users), ["TEACH_UID=user_id"])
    b.pick(sec, sql_user_id("technician01", users), ["TECH_UID=user_id"])
    b.pick(sec, sql_user_id("schappr", users), ["REV_UID=user_id"])
    b.pick(sec, sql_user_id("procure", users), ["PROC_UID=user_id"])
    b.pick(sec, sql_user_id("finance", users), ["FIN_UID=user_id"])
    b.pick(sec, SQL_LAB, ["LAB_ID=lab_id"], ["LM=LM_UID"])
    # 固定字典值：labId=1 且 lab 1 的负责人就是 lab_manager01（否则后面的交出动作会 403）
    b.db(sec, "select case when manager_user_id = :LM and status = '0' then 1 else 0 end as c "
              "from asset_lab where lab_id = :LAB", ["c=1"], ["LAB=LAB_ID", "LM=LM_UID"],
         name="lab1_manager")
    b.db(sec, "select case when count(*) = 1 then 1 else 0 end as c from asset_fund_project "
              "where project_id = :FUND and status = 'ACTIVE'", ["c=1"], ["FUND=FUND_ID"])

    # ================================================================ 板块 1
    sec = "1 购置申请与批准"
    b.login(sec, "teacher01")
    b.req("teacher01", sec, "POST", "/dev-api/asset/purchases", body(
        '{"title": "' + mark + ' 购置申请：建账财务保管闭环设备",'
        ' "labId": ${LAB_ID},'
        ' "purpose": "' + mark + ' P4 建账-财务-保管闭环夹具：采购验收→建账→财务确认→保管接收",'
        ' "planDate": "2027-03-01",'
        ' "fundProjectId": ${FUND_ID},'
        ' "version": 0,'
        ' "idempotencyKey": "' + key("purchase-create") + '",'
        ' "lines": [{"itemName": "' + mark + ' 数字示波器", "quantity": 1, "unitPrice": 9000.00,'
        ' "imported": false, "controlled": false, "largeEquipment": false,'
        ' "hasAlternative": false, "specRequirement": "' + mark + ' 带宽 200MHz 双通道"}]}'),
        "PUR_CREATE")
    b.ok("teacher01", sec, "/asset/purchases", "POST")
    # 申请行 id / 批准版本 id 都在运行期回查：标题带 MARK，谓词确定性。
    b.pick(sec, "select purchase_id, version from asset_purchase where title like "
                + sql_like(mark) + " order by purchase_id desc limit 1",
           ["PUR_ID=purchase_id", "PUR_VER=version"], name="pick_purchase")
    b.db(sec, "select cast(total_amount as char) as total from asset_purchase "
              "where purchase_id = :PUR", ["total=" + TOTAL], ["PUR=PUR_ID"],
         name="purchase_total_9000")
    b.req("teacher01", sec, "POST", "/dev-api/asset/purchases/${PUR_ID}/submit", body(
        '{"version": ${PUR_VER}, "idempotencyKey": "' + key("purchase-submit") + '"}'),
        "PUR_SUBMIT")
    b.ok("teacher01", sec, "/submit", "POST")
    b.db(sec, "select status from asset_purchase where purchase_id = :PUR", ["status=IN_REVIEW"],
         ["PUR=PUR_ID"])

    for node, actor, label, suffix in NODE_ACTOR:
        b.login(sec, actor)
        b.pick(sec, "select t.task_id, t.version from asset_approval_task t "
                    "join asset_approval_instance i on i.instance_id = t.instance_id "
                    "where i.business_id = :PUR and t.node_code = '" + node + "' "
                    "and t.status = 'PENDING' order by t.task_id limit 1",
               ["APR_TASK_ID=task_id", "APR_VER=version"], ["PUR=PUR_ID"])
        b.req(actor, sec, "POST", "/dev-api/asset/approval/tasks/${APR_TASK_ID}/decision", body(
            '{"decision": "APPROVE", "comment": "' + mark + " " + label + '节点通过",'
            ' "version": ${APR_VER}, "idempotencyKey": "' + key(suffix) + '"}'),
            "DEC_" + node)
        b.ok(actor, sec, "/decision", "POST")
    b.db(sec, "select status from asset_purchase where purchase_id = :PUR", ["status=APPROVED"],
         ["PUR=PUR_ID"], name="purchase_approved")
    b.pick(sec, SQL_APPROVED_VERSION, ["PUR_VID=version_id"], ["PUR=PUR_ID"],
           name="pick_approved_version")
    b.db(sec, "select status from asset_fund_reservation where purchase_id = :PUR",
         ["status=RESERVED"], ["PUR=PUR_ID"], name="fund_reserved")

    # ================================================================ 板块 2
    sec = "2 采购与合同"
    b.login(sec, "schclerk")
    b.req("schclerk", sec, "POST", "/dev-api/asset/procurements", body(
        '{"purchaseId": ${PUR_ID}, "purchaseVersionId": ${PUR_VID},'
        ' "idempotencyKey": "' + key("proc-create") + '"}'),
        "PROC_CREATE")
    b.ok("schclerk", sec, "/asset/procurements", "POST")
    b.pick(sec, "select procurement_id, version from asset_procurement where purchase_id = :PUR "
                "order by procurement_id desc limit 1",
           ["PROC_ID=procurement_id", "PROC_VER=version"], ["PUR=PUR_ID"],
           name="pick_procurement")
    b.req("schclerk", sec, "POST", "/dev-api/asset/procurements/${PROC_ID}/assign", body(
        '{"executorUserId": ${PROC_UID}, "reason": "' + mark + ' 指派采购经办",'
        ' "version": ${PROC_VER}, "idempotencyKey": "' + key("proc-assign") + '"}'),
        "PROC_ASSIGN")
    b.ok("schclerk", sec, "/assign", "POST")
    b.pick(sec, SQL_PROC_VER, ["PROC_VER=version"], ["PROC=PROC_ID"])

    b.login(sec, "procure")
    b.pick(sec, SQL_SUPPLIER, ["SUP_ID=supplier_id"])
    b.pick(sec, "select l.line_id, l.item_name, l.spec_requirement, l.quantity, "
                "cast(l.unit_price as char) as unit_price "
                "from asset_purchase_line l "
                "join asset_purchase_version v on v.version_id = l.version_id "
                "join asset_purchase p on p.purchase_id = v.purchase_id "
                "where p.purchase_id = :PUR and v.version_no = p.approved_version "
                "order by l.line_no limit 1",
           ["LINE_ID=line_id", "ITEM_NAME=item_name", "SPEC=spec_requirement",
            "QTY=quantity", "PRICE=unit_price"], ["PUR=PUR_ID"], name="pick_purchase_line")
    b.req("procure", sec, "PUT", "/dev-api/asset/procurements/${PROC_ID}/contract", body(
        '{"supplierId": ${SUP_ID},'
        ' "contractNo": "' + mark + '-C",'
        ' "signDate": "2026-12-07", "startDate": "2026-12-07", "endDate": "2027-06-30",'
        ' "terms": "' + mark + ' P4 采购合同：一台设备到货、验收、建账、入账与保管交接",'
        ' "lines": [{"purchaseLineId": ${LINE_ID}, "itemName": "${ITEM_NAME}",'
        ' "specRequirement": "${SPEC}", "model": "AI-MODEL-P4", "unit": "台",'
        ' "quantity": ${QTY}, "unitPrice": ${PRICE},'
        ' "note": "' + mark + ' 合同明细"}],'
        ' "version": ${PROC_VER}, "idempotencyKey": "' + key("contract-save") + '"}'),
        "CONTRACT_SAVE")
    b.ok("procure", sec, "/contract", "PUT")
    b.pick(sec, "select contract_id, version from asset_contract where procurement_id = :PROC "
                "order by contract_id desc limit 1",
           ["CONTRACT_ID=contract_id", "CONTRACT_VER=version"], ["PROC=PROC_ID"],
           name="pick_contract")
    b.db(sec, "select cast(amount_total as char) as amount from asset_contract "
              "where contract_id = :CONTRACT", ["amount=" + TOTAL], ["CONTRACT=CONTRACT_ID"])
    b.pick(sec, SQL_PROC_VER, ["PROC_VER=version"], ["PROC=PROC_ID"])
    b.req("procure", sec, "POST", "/dev-api/asset/procurements/${PROC_ID}/submit-contract", body(
        '{"reviewerUserId": ${REV_UID}, "version": ${PROC_VER},'
        ' "idempotencyKey": "' + key("contract-submit") + '"}'),
        "CONTRACT_SUBMIT")
    b.ok("procure", sec, "/submit-contract", "POST")
    b.pick(sec, SQL_CONTRACT_VER, ["CONTRACT_VER=version"], ["CONTRACT=CONTRACT_ID"])

    b.login(sec, "schappr")
    b.req("schappr", sec, "POST", "/dev-api/asset/contracts/${CONTRACT_ID}/review", body(
        '{"decision": "APPROVE", "comment": "' + mark + ' 校级独立复核通过",'
        ' "version": ${CONTRACT_VER}, "idempotencyKey": "' + key("contract-review") + '"}'),
        "CONTRACT_REVIEW")
    b.ok("schappr", sec, "/review", "POST")
    b.db(sec, "select status from asset_procurement where procurement_id = :PROC",
         ["status=ACTIVE"], ["PROC=PROC_ID"], name="procurement_active")
    b.db(sec, "select status from asset_contract where contract_id = :CONTRACT",
         ["status=ACTIVE"], ["CONTRACT=CONTRACT_ID"], name="contract_active")
    # 合同行 id 取自合同明细（任务书里写的 GET /asset/procurements/{id} lines[] 同一份数据；
    # 平台没有 JSON 取值关键字，所以按合同回查等价字段，不写死 id）。
    b.pick(sec, "select line_id from asset_contract_line where contract_id = :CONTRACT "
                "order by line_no limit 1", ["CLINE_ID=line_id"], ["CONTRACT=CONTRACT_ID"],
           name="pick_contract_line")

    # ================================================================ 板块 3
    sec = "3 到货与验收"
    b.login(sec, "procure")
    b.req("procure", sec, "POST", "/dev-api/asset/receipts", body(
        '{"procurementId": ${PROC_ID}, "contractId": ${CONTRACT_ID},'
        ' "contractLineId": ${CLINE_ID}, "receivedAt": "2026-12-07",'
        ' "deliveryNo": "' + mark + '-DN", "remark": "' + mark + ' 一台设备到货",'
        ' "units": [{"serialNo": "' + mark + '-SN1", "model": "AI-MODEL-P4",'
        ' "remark": "' + mark + ' 第 1 台"}],'
        ' "idempotencyKey": "' + key("receipt-register") + '"}'),
        "RECEIPT_CREATE")
    b.ok("procure", sec, "/asset/receipts", "POST")
    b.db(sec, "select received_quantity from asset_contract_line where line_id = :CLINE",
         ["received_quantity=1"], ["CLINE=CLINE_ID"], name="contract_line_received")
    b.pick(sec, "select receipt_id from asset_receipt where procurement_id = :PROC "
                "order by receipt_id desc limit 1", ["RECEIPT_ID=receipt_id"], ["PROC=PROC_ID"],
           name="pick_receipt")
    b.pick(sec, "select unit_id from asset_receipt_unit where receipt_id = :RECV "
                "order by seq_no limit 1", ["UNIT_ID=unit_id"], ["RECV=RECEIPT_ID"],
           name="pick_unit")

    b.req("procure", sec, "POST", "/dev-api/asset/receipts/${RECEIPT_ID}/unit-status", body(
        '{"unitId": ${UNIT_ID}, "status": "INSTALLING", "remark": "' + mark + ' 安装调试中",'
        ' "idempotencyKey": "' + key("unit-installing") + '"}'),
        "UNIT_INSTALLING")
    b.ok("procure", sec, "/unit-status", "POST")
    b.req("procure", sec, "POST", "/dev-api/asset/receipts/${RECEIPT_ID}/unit-status", body(
        '{"unitId": ${UNIT_ID}, "status": "READY_FOR_ACCEPTANCE", "remark": "' + mark + ' 待验收",'
        ' "idempotencyKey": "' + key("unit-ready") + '"}'),
        "UNIT_READY")
    b.ok("procure", sec, "/unit-status", "POST")
    b.db(sec, "select status from asset_receipt_unit where unit_id = :UNIT",
         ["status=READY_FOR_ACCEPTANCE"], ["UNIT=UNIT_ID"], name="unit_ready")

    b.login(sec, "schclerk")
    b.req("schclerk", sec, "POST", "/dev-api/asset/device-acceptances/from-units", body(
        '{"unitIds": [${UNIT_ID}], "reviewerUserId": ${LM_UID},'
        ' "memberUserIds": [${TECH_UID}],'
        ' "idempotencyKey": "' + key("from-units") + '"}'),
        "FROM_UNITS")
    b.ok("schclerk", sec, "/from-units", "POST")
    b.db(sec, "select count(*) as c from asset_device_acceptance where source_unit_id = :UNIT "
              "and acceptance_status = 'PENDING'", ["c=1"], ["UNIT=UNIT_ID"],
         name="acceptance_pending")
    b.pick(sec, SQL_ACCEPTANCE, ["ACC_ID=acceptance_id", "ACC_VER=version"], ["UNIT=UNIT_ID"],
           name="pick_acceptance")

    b.login(sec, "technician01")
    for item in CHECK_ITEMS_MEMBER:
        b.req("technician01", sec, "POST", "/dev-api/asset/device-acceptances/${ACC_ID}/check",
              body('{"itemCode": "' + item + '", "result": "PASS",'
                   ' "remark": "' + mark + " 成员检查 " + item + '",'
                   ' "idempotencyKey": "' + key("check-" + item.lower()) + '"}'),
              "CHECK_MEMBER_" + item)
        b.ok("technician01", sec, "/check", "POST")
    b.login(sec, "lab_manager01")
    for item in CHECK_ITEMS_REVIEWER:
        b.req("lab_manager01", sec, "POST", "/dev-api/asset/device-acceptances/${ACC_ID}/check",
              body('{"itemCode": "' + item + '", "result": "PASS",'
                   ' "remark": "' + mark + " 负责人检查 " + item + '",'
                   ' "idempotencyKey": "' + key("check-" + item.lower()) + '"}'),
              "CHECK_REVIEWER_" + item)
        b.ok("lab_manager01", sec, "/check", "POST")
    b.db(sec, "select count(distinct item_code) as c from asset_acceptance_opinion "
              "where acceptance_id = :ACC", ["c=5"], ["ACC=ACC_ID"], name="checks_five")
    b.pick(sec, SQL_ACCEPTANCE, ["ACC_VER=version"], ["UNIT=UNIT_ID"])

    b.req("lab_manager01", sec, "POST", "/dev-api/asset/device-acceptances/${ACC_ID}/conclude",
          body('{"conclusion": "PASS", "remark": "' + mark + ' 本轮验收合格",'
               ' "version": ${ACC_VER}, "idempotencyKey": "' + key("conclude-pass") + '"}'),
          "CONCLUDE")
    b.ok("lab_manager01", sec, "/conclude", "POST")
    b.db(sec, "select count(*) as c from asset_registration_candidate where unit_id = :UNIT "
              "and status = 'PENDING'", ["c=1"], ["UNIT=UNIT_ID"],
         name="candidate_pending_board3")
    b.db(sec, "select status from asset_receipt_unit where unit_id = :UNIT", ["status=ACCEPTED"],
         ["UNIT=UNIT_ID"])
    # 验收不建台账：仍然是基线数量
    b.db(sec, "select case when count(*) = :BASE then 1 else 0 end as c from asset_device",
         ["c=1"], ["BASE=DEV_BASE"], name="acceptance_creates_no_device")
    b.pick(sec, SQL_CANDIDATE, ["CAND_ID=candidate_id"], ["UNIT=UNIT_ID"],
           name="pick_candidate")

    # ================================================================ 板块 4
    sec = "4 建账"
    b.login(sec, "clerk101")
    b.req("clerk101", sec, "POST", "/dev-api/asset/registrations", body(
        '{"candidateId": ${CAND_ID},'
        ' "deviceName": "' + mark + ' 数字示波器（建账）",'
        ' "categoryId": ' + str(CATEGORY_ID) + ', "model": "AI-MODEL-P4",'
        ' "serialNo": "' + mark + '-SN1",'
        ' "departmentId": ' + str(DEPARTMENT_ID) + ', "labId": ${LAB_ID},'
        ' "location": "AI-P4-LAB-${LAB_ID}",'
        ' "keeperUserId": ${TEACH_UID},'
        ' "accessoryNote": "' + mark + ' 配件：电源线 2 根、说明书 1 份、探头 2 支",'
        ' "purchaseDate": "2026-12-07", "warrantyUntil": "2028-12-07",'
        ' "idempotencyKey": "' + key("reg-draft") + '"}'),
        "REG_CREATE")
    b.ok("clerk101", sec, "/asset/registrations", "POST")
    b.pick(sec, SQL_REG_ROW, ["REG_ID=registration_id", "REG_VER=version"], ["CAND=CAND_ID"],
           name="pick_registration")
    # 建账金额 = 候选金额 = 合同行单价分配（9000.00），草稿态版本 0
    b.db(sec, "select status from asset_registration where registration_id = :REG", ["status=DRAFT"],
         ["REG=REG_ID"], name="registration_draft")
    b.db(sec, "select cast(amount as char) as amount from asset_registration "
              "where registration_id = :REG", ["amount=" + TOTAL], ["REG=REG_ID"],
         name="registration_amount")
    b.db(sec, "select version from asset_registration where registration_id = :REG",
         ["version=0"], ["REG=REG_ID"], name="registration_version_0")
    b.db(sec, "select case when keeper_user_id = :TEACH then 1 else 0 end as c "
              "from asset_registration where registration_id = :REG", ["c=1"],
         ["REG=REG_ID", "TEACH=TEACH_UID"])

    b.req("clerk101", sec, "POST", "/dev-api/asset/registrations/${REG_ID}/submit", body(
        '{"version": 0, "idempotencyKey": "' + key("reg-submit") + '"}'),
        "REG_SUBMIT")
    b.ok("clerk101", sec, "/submit", "POST")
    b.db(sec, "select status from asset_registration where registration_id = :REG",
         ["status=SUBMITTED"], ["REG=REG_ID"], name="registration_submitted")
    b.pick(sec, SQL_REG_VERSION, ["REG_VER=version"], ["REG=REG_ID"])
    b.db(sec, "select version from asset_registration where registration_id = :REG",
         ["version=1"], ["REG=REG_ID"], name="registration_version_1")

    b.login(sec, "schclerk")
    b.req("schclerk", sec, "POST", "/dev-api/asset/registrations/${REG_ID}/confirm", body(
        '{"decision": "CONFIRM", "comment": "' + mark + ' 资料齐全，同意建账",'
        ' "version": 1, "idempotencyKey": "' + key("reg-confirm") + '"}'),
        "REG_CONFIRM")
    b.ok("schclerk", sec, "/confirm", "POST")
    b.db(sec, "select status from asset_registration where registration_id = :REG",
         ["status=CONFIRMED"], ["REG=REG_ID"], name="registration_confirmed")
    b.pick(sec, SQL_DEVICE_OF_REG, ["DEVICE_ID=device_id"], ["REG=REG_ID"],
           name="pick_device")

    # 资产：来源链、生命周期、保管/设备状态、入账价值
    b.db(sec, "select count(*) as total from asset_device", None,
         name="asset_total_actual")
    b.db(sec, "select case when count(*) = :BASE + 1 then 1 else 0 end as c from asset_device",
         ["c=1"], ["BASE=DEV_BASE"], name="asset_total_plus1")
    b.db(sec, "select case when source_unit_id = :UNIT then 1 else 0 end as c from asset_device "
              "where device_id = :DEV", ["c=1"], ["DEV=DEVICE_ID", "UNIT=UNIT_ID"],
         name="asset_source_unit")
    b.db(sec, "select lifecycle_status from asset_device where device_id = :DEV",
         ["lifecycle_status=REGISTERED"], ["DEV=DEVICE_ID"], name="asset_lifecycle")
    b.db(sec, "select custody_status from asset_device where device_id = :DEV",
         ["custody_status=PENDING"], ["DEV=DEVICE_ID"], name="asset_custody_pending")
    b.db(sec, "select device_status from asset_device where device_id = :DEV",
         ["device_status=IN_STOCK"], ["DEV=DEVICE_ID"], name="asset_in_stock")
    b.db(sec, "select cast(purchase_price as char) as price from asset_device "
              "where device_id = :DEV", ["price=" + TOTAL], ["DEV=DEVICE_ID"],
         name="asset_purchase_price")
    b.db(sec, "select case when keeper_user_id = :TEACH and lab_id = :LAB "
              "and department_id = " + str(DEPARTMENT_ID) + " then 1 else 0 end as c "
              "from asset_device where device_id = :DEV", ["c=1"],
         ["DEV=DEVICE_ID", "TEACH=TEACH_UID", "LAB=LAB_ID"], name="asset_keeper_lab")
    b.db(sec, "select case when asset_code like concat('ASSET', char(37)) then 1 else 0 end as c "
              "from asset_device where device_id = :DEV", ["c=1"], ["DEV=DEVICE_ID"],
         name="asset_code_format")
    b.db(sec, "select case when device_id = :DEV then 1 else 0 end as c "
              "from asset_registration_candidate where candidate_id = :CAND "
              "and status = 'REGISTERED'", ["c=1"], ["CAND=CAND_ID", "DEV=DEVICE_ID"],
         name="candidate_registered")
    b.db(sec, "select count(*) as c from asset_device where source_unit_id = :UNIT", ["c=1"],
         ["UNIT=UNIT_ID"], name="asset_one_per_unit")

    # ================================================================ 板块 5
    sec = "5 财务记录"
    b.login(sec, "finance")
    b.req("finance", sec, "POST", "/dev-api/asset/finance-records", body(
        '{"recordKind": "ASSET_POSTING", "registrationId": ${REG_ID},'
        ' "amount": ' + TOTAL + ', "occurredAt": "2026-12-07",'
        ' "externalRef": "' + mark + '-POSTING",'
        ' "evidenceNote": "' + mark + ' 财务入账凭证：采购发票与建账单核对一致",'
        ' "idempotencyKey": "' + key("finance-create") + '"}'),
        "FIN_CREATE")
    b.ok("finance", sec, "/asset/finance-records", "POST")
    b.pick(sec, SQL_FINANCE_RECORD, ["REC_ID=record_id", "REC_VER=version"],
           ["REG=REG_ID"], name="pick_finance_record")
    b.db(sec, "select status from asset_finance_record where record_id = :REC", ["status=PENDING"],
         ["REC=REC_ID"], name="finance_pending")
    b.db(sec, "select cast(amount as char) as amount from asset_finance_record "
              "where record_id = :REC", ["amount=" + TOTAL], ["REC=REC_ID"],
         name="finance_amount")

    b.req("finance", sec, "POST", "/dev-api/asset/finance-records/${REC_ID}/confirm", body(
        '{"decision": "CONFIRM", "comment": "' + mark + ' 凭证与金额核对一致",'
        ' "version": 0, "idempotencyKey": "' + key("finance-confirm") + '"}'),
        "FIN_CONFIRM")
    b.ok("finance", sec, "/confirm", "POST")
    b.db(sec, "select status from asset_finance_record where record_id = :REC",
         ["status=CONFIRMED"], ["REC=REC_ID"], name="finance_confirmed")
    b.db(sec, "select case when confirmed_by = :FIN then 1 else 0 end as c "
              "from asset_finance_record where record_id = :REC", ["c=1"],
         ["REC=REC_ID", "FIN=FIN_UID"], name="finance_confirmed_by")
    b.db(sec, "select case when amount = " + TOTAL + " and device_id = :DEV then 1 else 0 end as c "
              "from asset_finance_record where record_id = :REC and status = 'CONFIRMED'",
         ["c=1"], ["REC=REC_ID", "DEV=DEVICE_ID"], name="finance_amount_device")

    # ================================================================ 板块 6
    sec = "6 保管交接"
    b.login(sec, "clerk101")
    b.req("clerk101", sec, "POST", "/dev-api/asset/custody-changes", body(
        '{"deviceId": ${DEVICE_ID}, "registrationId": ${REG_ID},'
        ' "toKeeperUserId": ${TEACH_UID}, "toLocation": "AI-P4-SHELF-1",'
        ' "reason": "' + mark + ' 初始保管交接：建账资产交实验室保管",'
        ' "idempotencyKey": "' + key("custody-create") + '"}'),
        "CUSTODY_CREATE")
    b.ok("clerk101", sec, "/asset/custody-changes", "POST")
    b.pick(sec, "select change_id, version from asset_custody_change where device_id = :DEV "
                "order by change_id desc limit 1",
           ["CHG_ID=change_id", "CHG_VER=version"], ["DEV=DEVICE_ID"], name="pick_custody")
    b.db(sec, "select status from asset_custody_change where change_id = :CHG", ["status=DRAFT"],
         ["CHG=CHG_ID"], name="custody_draft")
    b.db(sec, "select version from asset_custody_change where change_id = :CHG", ["version=0"],
         ["CHG=CHG_ID"])

    b.req("clerk101", sec, "POST", "/dev-api/asset/custody-changes/${CHG_ID}/submit", body(
        '{"version": 0, "idempotencyKey": "' + key("custody-submit") + '"}'),
        "CUSTODY_SUBMIT")
    b.ok("clerk101", sec, "/submit", "POST")
    b.db(sec, "select status from asset_custody_change where change_id = :CHG",
         ["status=SUBMITTED"], ["CHG=CHG_ID"], name="custody_submitted")
    b.pick(sec, SQL_CUSTODY_VERSION, ["CHG_VER=version"], ["CHG=CHG_ID"])
    b.db(sec, "select version from asset_custody_change where change_id = :CHG", ["version=1"],
         ["CHG=CHG_ID"])
    # 交出前不得提前生效：设备仍是 PENDING / IN_STOCK
    b.db(sec, "select custody_status from asset_device where device_id = :DEV",
         ["custody_status=PENDING"], ["DEV=DEVICE_ID"], name="custody_not_yet_effective")

    b.login(sec, "lab_manager01")
    b.req("lab_manager01", sec, "POST", "/dev-api/asset/custody-changes/${CHG_ID}/handover", body(
        '{"version": 1, "handoverNote": "' + mark + ' 实物已点交",'
        ' "idempotencyKey": "' + key("custody-handover") + '"}'),
        "CUSTODY_HANDOVER")
    b.ok("lab_manager01", sec, "/handover", "POST")
    b.db(sec, "select status from asset_custody_change where change_id = :CHG",
         ["status=HANDOVER_PENDING"], ["CHG=CHG_ID"], name="custody_handover_pending")
    b.pick(sec, SQL_CUSTODY_VERSION, ["CHG_VER=version"], ["CHG=CHG_ID"])
    b.db(sec, "select version from asset_custody_change where change_id = :CHG", ["version=2"],
         ["CHG=CHG_ID"])

    b.login(sec, "teacher01")
    b.req("teacher01", sec, "POST", "/dev-api/asset/custody-changes/${CHG_ID}/receive", body(
        '{"decision": "RECEIVE", "comment": "' + mark + ' 实物与配件核对无误，接收",'
        ' "version": 2, "idempotencyKey": "' + key("custody-receive") + '"}'),
        "CUSTODY_RECEIVE")
    b.ok("teacher01", sec, "/receive", "POST")

    # 终局断言：设备责任生效 + 一条保管历史 + 交接单 COMPLETED
    b.db(sec, "select status from asset_custody_change where change_id = :CHG",
         ["status=COMPLETED"], ["CHG=CHG_ID"], name="custody_completed")
    b.db(sec, "select custody_status from asset_device where device_id = :DEV",
         ["custody_status=RECEIVED"], ["DEV=DEVICE_ID"], name="device_custody_received")
    b.db(sec, "select device_status from asset_device where device_id = :DEV",
         ["device_status=IN_USE"], ["DEV=DEVICE_ID"], name="device_in_use")
    b.db(sec, "select case when keeper_user_id = :TEACH then 1 else 0 end as c "
              "from asset_device where device_id = :DEV", ["c=1"],
         ["DEV=DEVICE_ID", "TEACH=TEACH_UID"], name="device_keeper")
    b.db(sec, "select count(*) as c from asset_device_custody where device_id = :DEV", ["c=1"],
         ["DEV=DEVICE_ID"], name="custody_history_one")
    b.db(sec, "select case when to_keeper_user_id = :TEACH and changed_by = :TEACH "
              "then 1 else 0 end as c from asset_device_custody where device_id = :DEV",
         ["c=1"], ["DEV=DEVICE_ID", "TEACH=TEACH_UID"], name="custody_history_actor")
    b.db(sec, "select cast(purchase_price as char) as price from asset_device "
              "where device_id = :DEV", ["price=" + TOTAL], ["DEV=DEVICE_ID"],
         name="asset_price_final")

    # ================================================================ 板块 7
    sec = "7 旧入口封堵"
    b.login(sec, "schclerk")
    b.req("schclerk", sec, "POST", "/dev-api/asset/device", body(
        '{"assetCode": "' + mark + '-LEGACY",'
        ' "deviceName": "' + mark + ' 旧入口直建（应被拒）",'
        ' "categoryId": ' + str(CATEGORY_ID) + ', "labId": ${LAB_ID},'
        ' "departmentId": ' + str(DEPARTMENT_ID) + ', "location": "AI-P4-LEGACY"}'),
        "LEGACY_DIRECT")
    b.expect("schclerk", sec, "/asset/device", "409", "POST")
    b.expect_path("schclerk", sec, "/asset/device", "data.errorCode",
                  "ASSET_WORKFLOW_UPGRADE_REQUIRED", "POST")
    b.db(sec, "select count(*) as c from asset_device where asset_code = concat('" + mark
              + "', '-LEGACY')", ["c=0"], name="legacy_not_created")
    b.db(sec, "select case when count(*) = :BASE + 1 then 1 else 0 end as c from asset_device",
         ["c=1"], ["BASE=DEV_BASE"], name="legacy_total_unchanged")
    # 原来的「全库 0 行」改为精确增量：本次恰好各新增 1 行，且没有多出来
    b.db(sec, "select case when count(*) = :BASE + 1 then 1 else 0 end as c from asset_registration",
         ["c=1"], ["BASE=REG_BASE"], name="registration_total_plus1")
    b.db(sec, "select case when count(*) = :BASE + 1 then 1 else 0 end as c from asset_finance_record",
         ["c=1"], ["BASE=FIN_BASE"], name="finance_total_plus1")
    b.db(sec, "select case when count(*) = :BASE + 1 then 1 else 0 end as c from asset_custody_change",
         ["c=1"], ["BASE=CHG_BASE"], name="custody_total_plus1")
    return b


# ---------------------------------------------------------------- 提交与轮询
def put_steps(case_id: int, steps: list[dict]) -> None:
    payload = [{
        "step_no": index,
        "keyword_code": item["keyword_code"],
        "session": item["session"],
        "section": item["section"],
        "element_id": None,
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
    idem = "p4-worker-" + str(int(time.time()))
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


def poll_task(task_id: int, timeout_s: int = 1800) -> dict:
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
    """租约耗时。语义（platform_app/env_service.py:133-184）：
    * `ready_at - started_at` = acquire 阶段的整库恢复耗时；
    * `restore_ms` 在 release 时被**覆盖**成释放阶段的恢复耗时，所以要分开记录；
    * `detail.case_restores / last_restore_ms` 是用例级恢复（每用例一次）。
    """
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
    return {"leases": out, "restoreMsNote": "acquireRestoreMs=ready_at-started_at；"
                                             "releaseRestoreMs=release 时覆盖写入的 restore_ms"}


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
        finals[label] = {
            "stepNo": no,
            "section": step.get("section"),
            "status": step.get("status"),
            "sql": db.get("sql") or (b.steps[no - 1]["params"].get("sql")),
            "rows": db.get("rows"),
            "expect": b.steps[no - 1]["params"].get("expect"),
            "expectRows": b.steps[no - 1]["params"].get("expect_rows"),
            "attempts": db.get("attempts"),
        }
    sections = []
    planned = [b.steps[i - 1]["section"] for i in range(1, len(b.steps) + 1)] or \
              [s.get("section") for s in steps]
    for name in dict.fromkeys(planned):
        items = [s for s in steps if s.get("section") == name]
        sections.append({
            "section": name,
            "steps": len(items),
            "passed": sum(1 for s in items if s.get("status") == "PASS"),
            "failed": sum(1 for s in items if s.get("status") in ("FAIL", "SKIPPED")),
            "assertDb": sum(1 for s in items if s.get("keyword_code") == "ASSERT_DB"),
        })
    return {"counts": counts, "failures": failures, "sections": sections,
            "finalAssertions": finals}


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
    path = EVIDENCE / f"worker-p4-task{task_id}.json"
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
    """把「任务终态 + 每步结果 + 四组终局断言实取值 + 租约耗时」拼成证据。"""
    out = {"task": call("GET", f"/tasks/{task_id}"),
           "results": call("GET", f"/tasks/{task_id}/results")}
    # 步骤表是 MARK 的纯函数：用同一个 MARK 重建一份带名字的步骤表，
    # 就能把「第几步是哪条断言」还原出来（不需要把命名表存到平台）。
    rebuilt = build(mark) if mark else Builder("")
    named = rebuilt.named if frozen and len(rebuilt.steps) == frozen["stepCount"] else {}
    return {
        "kind": "worker-p4-run",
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
        "steps": counts,
        "lease": payload.get("lease"),
        "evidence": str(path),
    }, ensure_ascii=False, indent=2, default=str))
    for item in summary["sections"]:
        print(f"  [{item['section']}] steps={item['steps']} pass={item['passed']} "
              f"fail={item['failed']} assertDb={item['assertDb']}")
    for item in summary["failures"][:32]:
        print(f"  FAIL step {item['stepNo']} {item['keyword']} {item['section']} "
              f"{item['errorCode']} {str(item['message'])[:220]}")
    for label, item in summary["finalAssertions"].items():
        print(f"  · {label} (step {item['stepNo']}) expect={item['expect']} "
              f"rows={json.dumps(item['rows'], ensure_ascii=False, default=str)[:220]}")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--mark", default=None,
                        help="复用上一轮的 MARK（默认 AI_AUTO_TEST_AREDESIGN_P4W + 6 位随机）")
    parser.add_argument("--timeout", type=int, default=1800)
    parser.add_argument("--no-submit", action="store_true", help="只建不提交")
    parser.add_argument("--submit-task", type=int, default=None, help="提交已冻结的任务")
    parser.add_argument("--rebuild-evidence", type=int, default=None, metavar="TASK_ID",
                        help="不重跑，只用平台记录（任务 + 步骤结果 + 租约）重写证据 JSON")
    args = parser.parse_args()

    if args.rebuild_evidence:
        frozen = verify_frozen(args.rebuild_evidence)
        mark = args.mark
        if not mark:
            conn = platform_db()
            try:
                with conn.cursor() as cur:
                    cur.execute("SELECT snapshot FROM task_case WHERE task_id=%s",
                                (args.rebuild_evidence,))
                    raw = cur.fetchone()["snapshot"]
            finally:
                conn.close()
            text = raw if isinstance(raw, str) else json.dumps(raw, ensure_ascii=False)
            start = text.find("AI_AUTO_TEST_AREDESIGN_P4W")
            mark = text[start:start + len("AI_AUTO_TEST_AREDESIGN_P4W") + 6] if start >= 0 else None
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
        mark = args.mark
        if not mark:
            # 任务已冻结：MARK 从快照文本里回读，避免与建库那轮不一致
            conn = platform_db()
            try:
                with conn.cursor() as cur:
                    cur.execute("SELECT snapshot FROM task_case WHERE task_id=%s", (args.submit_task,))
                    raw = cur.fetchone()["snapshot"]
            finally:
                conn.close()
            text = raw if isinstance(raw, str) else json.dumps(raw, ensure_ascii=False)
            start = text.find("AI_AUTO_TEST_AREDESIGN_P4W")
            mark = text[start:start + len("AI_AUTO_TEST_AREDESIGN_P4W") + 6] if start >= 0 else None
        payload = assemble(args.submit_task, frozen.get("caseId"), frozen, mark)
        path = write_evidence(args.submit_task, payload)
        print_report(payload, path)
        return

    mark = args.mark or ("AI_AUTO_TEST_AREDESIGN_P4W" + f"{secrets.randbelow(10 ** 6):06d}")
    pages = ensure_pages()
    elements = ensure_elements(pages)
    identities = ensure_identities()
    print("pages", len(pages), "elements", sorted(elements), "identities", len(identities))

    case_id = ensure_case()
    builder = build(mark)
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
