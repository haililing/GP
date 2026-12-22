"""P3 平台 Worker 正式验收用例：一条含真实写操作的采购→合同→到货→独立验收闭环。

为什么这条用例自己建前置夹具
--------------------------
Worker 租用 env_a 时 `env_service.acquire()` 会先把库恢复成 `snapshot_v1`
（platform_app/env_service.py:91-160），脚本提交前写进库的数据会在任务开始时被恢复掉。
所以链条里每一个 id 都必须在**运行期**产生：一律 `PICK_DATA`（库内按 runKey 谓词回查）
取到变量，再以 `${VAR}` 注入后续请求，不写死任何运行期 id。

标识与清理（AGENTS.md 规则 5）
----------------------------
所有文本 / 序列号 / 幂等键都带 `AI_AUTO_TEST_AREDESIGN_${CASE_RUN_ID}`
（CASE_RUN_ID 由平台提交任务时生成，16 位 hex），可用一条确定性谓词清干净：
`scripts/verify/sut_a_redesign/clean_worker_p3.py` 先写证据再按该谓词删。

身份与职责分离（A 侧真实能力，不是页面展示）
------------------------------------------
teacher01 申请人 → lab_manager01 / teacher01 / finance / appr101 四节点批准 →
schclerk 建采购、指派经办、凭已到货单元发起验收（ACCEPTANCE_ASSIGN 只在校级/学院经办）→
procure 合同草稿、送审、登记到货、推进单元 →
schappr 独立复核（≠经办/申请人/到货人）→ lab_manager01 负责验收并出结论、technician02 作为成员记录检查。

用法：
    # 1) 建页面/元素/角色绑定/用例/步骤 + 冻结一条任务（不提交），打印快照自检
    .venv\\Scripts\\python.exe scripts/seed/create_worker_cases_p3.py
    # 2) 复核无问题后提交该任务，轮询到终态并落证据 JSON
    .venv\\Scripts\\python.exe scripts/seed/create_worker_cases_p3.py --submit-task <taskId>
    # 一步到位
    .venv\\Scripts\\python.exe scripts/seed/create_worker_cases_p3.py --submit
"""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path
from urllib.parse import unquote, urlsplit

import pymysql
import requests

PF_ROOT = Path(__file__).resolve().parents[2]
LOCAL = PF_ROOT / ".local"
EVIDENCE = LOCAL / "aredesign" / "evidence"
PLATFORM = "http://127.0.0.1:5100/api/v1"
PROJECT_ID = 17

CASE_NAME = "P3-01 采购合同到货独立验收闭环（Worker 写入验收）"
CASE_DESC = (
    "含真实写操作：teacher01 建购置申请并走完四节点批准 → schclerk 建采购并指派 procure → "
    "procure 合同草稿 + 送审 → schappr 独立复核生效（经费 RESERVED→COMMITTED）→ "
    "procure 一次登记 3 台到货并推进到待验收 → schclerk 凭单元发起 3 条验收"
    "（负责人 lab_manager01、成员 technician02）→ 两人分工记录 5 项检查 → 负责人逐条 PASS → "
    "断言建账候选=3、asset_device 不新增、采购 COMPLETED、合同 CLOSED、经费承诺未回退。"
    "所有写库数据带 AI_AUTO_TEST_AREDESIGN_<CASE_RUN_ID> 标识，跑完按谓词清理。"
)

# ---------------------------------------------------------------- 页面与元素
# 页面键与元素键必须与项目 Profile 的 login_strategy 一致（否则 LOGIN 冻结会失败）：
#   page=login.form / username=login.form.account / password=login.form.password
#   submit=login.form.submit / success=app.workspace
PAGES = [
    ("login.form", "登录页", "/login", "账号密码表单登录；LOGIN 关键字冻结时的元素来源"),
    ("app.workspace", "主框架（登录成功标志）", "/index", "登录成功后的布局根节点 section.app-main"),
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
     "section.app-main", ["ASSERT", "WAIT"], False, {}, False),
]

# 身份（= 平台逻辑角色 role_key = A 侧账号别名）
IDENTITIES = ["teacher01", "lab_manager01", "finance", "appr101",
              "schclerk", "procure", "schappr", "technician02"]

# ---------------------------------------------------------------- SQL 谓词
# SQL 里禁止 ${} 拼接（validation.py:346）：值一律 :NAME 绑定，
# 右值必须是**运行变量名**；用户名、节点码这类编译期常量直接写成字面量。
SQL_PURCHASE = (
    "select purchase_id, version from asset_purchase "
    "where title like concat('AI_AUTO_TEST_AREDESIGN_', :CR, char(37)) "
    "order by purchase_id desc limit 1"
)
SQL_APPROVED_VERSION = (
    "select v.version_id from asset_purchase_version v "
    "join asset_purchase p on p.purchase_id = v.purchase_id "
    "where p.purchase_id = :PUR and v.version_no = p.approved_version limit 1"
)
SQL_LINE = (
    "select l.line_id, l.item_name, l.spec_requirement, l.quantity, "
    "cast(l.unit_price as char) as unit_price "
    "from asset_purchase_line l "
    "join asset_purchase_version v on v.version_id = l.version_id "
    "join asset_purchase p on p.purchase_id = v.purchase_id "
    "where p.purchase_id = :PUR and v.version_no = p.approved_version "
    "order by l.line_no limit 1"
)
SQL_PROCUREMENT = (
    "select procurement_id, version from asset_procurement "
    "where purchase_id = :PUR order by procurement_id desc limit 1"
)
SQL_CONTRACT = (
    "select contract_id, version from asset_contract "
    "where procurement_id = :PROC order by contract_id desc limit 1"
)
SQL_PROC_VER = "select version from asset_procurement where procurement_id = :PROC"
SQL_RECEIPT = ("select receipt_id from asset_receipt where procurement_id = :PROC "
               "order by receipt_id desc limit 1")
SQL_UNIT = ("select unit_id from asset_receipt_unit where receipt_id = :RECV "
            "order by seq_no limit 1 offset {offset}")
SQL_ACCEPTANCE = ("select acceptance_id, version from asset_device_acceptance "
                  "where source_unit_id = :UNIT order by round_no desc limit 1")
SQL_ACCV = "select version from asset_device_acceptance where acceptance_id = :ACC"
SQL_TASK = ("select t.task_id, t.version from asset_approval_task t "
            "join asset_approval_instance i on i.instance_id = t.instance_id "
            "where i.business_id = :PUR and t.node_code = '{node}' and t.status = 'PENDING' "
            "order by t.task_id limit 1")
SQL_USER_ID = "select user_id from sys_user where user_name = '{name}'"
SQL_LAB = ("select lab_id from asset_lab where manager_user_id = :LM and status = '0' "
           "order by lab_id limit 1")
SQL_SUPPLIER = ("select supplier_id from asset_supplier where status = 'ACTIVE' "
                "order by supplier_id limit 1")

# 节点 → 审批身份（平台会话名）与幂等键后缀
NODE_ACTOR = [
    ("NECESSITY", "lab_manager01", "appr-necessity", "必要性"),
    ("FUND_OWNER", "teacher01", "appr-fund-owner", "经费负责人"),
    ("FINANCE", "finance", "appr-finance", "财务"),
    ("COLLEGE", "appr101", "appr-college", "学院"),
]
A_USERNAME = {
    "lab_manager01": "lab_manager01",
    "technician02": "ai_are_technician02",
    "procure": "ai_are_procure",
    "schappr": "ai_are_schappr",
    "schclerk": "ai_are_schclerk",
}
CHECK_ITEMS_TECH = ["INSTALLATION", "TECH_DOC"]
CHECK_ITEMS_MANAGER = ["ACCESSORY", "FUNCTION", "SAFETY"]

MARK = "AI_AUTO_TEST_AREDESIGN_${CASE_RUN_ID}"

# DB 类关键字（PICK_DATA / ASSERT_DB）跑在这个会话里：它最先登录，页面已在站内，
# 步骤收尾的 origin 校验不会碰到 about:blank（平台现有行为，见 build_steps 注释）。
DB_SESSION = "teacher01"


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
            out[key] = int(found["id"])
            continue
        created = call("POST", f"/pages/{page_id}/elements", json={
            "element_key": key, "name": name, "purpose": "P3 Worker 验收：登录链路",
            "control_type": control, "locator_type": loc_type, "locator_value": loc_value,
            "allowed_actions": actions, "input_constraints": cons,
            "required": required, "sensitive": sensitive, "enabled": True,
        })
        out[key] = int(created["id"])
    return out


def ensure_identities() -> dict[str, str]:
    """给 8 个 A 侧账号建平台凭据（<alias>.username/.password）+ 逻辑角色绑定。"""
    users = json.loads((LOCAL / "a-redesign-runtime.json").read_text(encoding="utf-8")).get("users") or {}
    secrets = {s["name"] for s in
               (call("GET", f"/projects/{PROJECT_ID}/secrets?page_size=100").get("items") or [])}
    bindings = {r["role_key"] for r in
                (call("GET", f"/projects/{PROJECT_ID}/roles?page_size=100").get("items") or [])}
    created = {}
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
        created[alias] = item["username"]
    return created


def ensure_case() -> int:
    items = call("GET", f"/test-cases?project_id={PROJECT_ID}&page_size=100").get("items") or []
    for item in items:
        if item.get("name") == CASE_NAME:
            if not item.get("mutates"):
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
def step(session_name: str, section: str, keyword: str, params: dict,
         timeout: int | None = None) -> dict:
    item = {"session": session_name, "section": section, "keyword_code": keyword, "params": params}
    if timeout:
        item["timeout_ms"] = timeout
    return item


def pick(section: str, sql: str, into: list[str], params: list[str] | None = None) -> dict:
    body: dict = {"sql": sql, "into": into}
    if params:
        body["params"] = params
    return step(DB_SESSION, section, "PICK_DATA", body)


def req(session_name: str, section: str, method: str, url: str, body: str, var: str) -> dict:
    return step(session_name, section, "REQUEST",
                {"method": method, "url": url, "body": body, "var": var})


def ok(session_name: str, section: str, needle: str, method: str | None = None) -> dict:
    params = {"url_contains": needle, "body_path": "code", "equals": "200", "within_ms": 5000}
    if method:
        params["method"] = method
    return step(session_name, section, "ASSERT_RESPONSE", params)


def db(section: str, sql: str, expect: list[str] | None = None,
       params: list[str] | None = None, rows: int | None = None) -> dict:
    body: dict = {"sql": sql, "within_ms": 8000}
    if params:
        body["params"] = params
    if expect:
        body["expect"] = expect
    if rows is not None:
        body["expect_rows"] = rows
    return step(DB_SESSION, section, "ASSERT_DB", body)


def login(section: str, alias: str) -> dict:
    return step(alias, section, "LOGIN", {"role": alias}, timeout=45000)


def build_steps() -> list[dict]:
    steps: list[dict] = []
    logged: set[str] = set()

    def add(item: dict) -> None:
        steps.append(item)

    def ensure_login(section: str, alias: str) -> None:
        if alias not in logged:
            add(login(section, alias))
            logged.add(alias)

    # ---------------- 板块 0：基线（库内取值，运行期）
    # 先登录再查库：DB 类步骤跑在 default 会话时页面还是 about:blank，
    # 步骤结束后的 origin 校验会对 about:blank 抛 VALIDATION_ERROR（平台现有行为）。
    # 所以所有 PICK_DATA/ASSERT_DB 都挂在 teacher01 会话里（已导航到站内页面）。
    sec = "0 基线"
    ensure_login(sec, "teacher01")
    add(pick(sec, "select count(*) as total from asset_device", ["DEV_BASE=total"]))
    # 只取整数列：PICK_DATA 把原始列值写进步骤证据，Decimal 会在证据序列化时炸
    # （平台现有行为：pick 里放 cast(... as char) 才是安全写法）
    #
    # 经费项目按「可用额度最大」挑，而不是「第一个 ACTIVE」：P12 重生的演示数据里
    # project 1 已经背着若干合同承诺（committed_amount > 0），写死第一个项目会在
    # 预占 30000.00 时撞额度。金额基线也在这里取（字符串），终局只断言**增量**。
    add(pick(sec, "select project_id from asset_fund_project "
                  "where status = 'ACTIVE' "
                  "order by (approved_amount - reserved_amount - committed_amount) desc, "
                  "project_id limit 1",
             ["FUND_ID=project_id"]))
    add(pick(sec, "select cast(reserved_amount as char) as res_base, "
                  "cast(committed_amount as char) as com_base "
                  "from asset_fund_project where project_id = :FUND",
             ["FUND_RES_BASE=res_base", "FUND_COM_BASE=com_base"], ["FUND=FUND_ID"]))
    add(pick(sec, SQL_USER_ID.format(name=A_USERNAME["lab_manager01"]), ["LM_UID=user_id"]))
    add(pick(sec, SQL_USER_ID.format(name=A_USERNAME["technician02"]), ["TECH_UID=user_id"]))
    add(pick(sec, SQL_USER_ID.format(name=A_USERNAME["procure"]), ["EXEC_UID=user_id"]))
    add(pick(sec, SQL_USER_ID.format(name=A_USERNAME["schappr"]), ["REV_UID=user_id"]))
    add(pick(sec, SQL_LAB, ["LAB_ID=lab_id"], ["LM=LM_UID"]))

    # ---------------- 板块 1：购置申请 + 提交（teacher01）
    sec = "1 购置申请与提交"
    ensure_login(sec, "teacher01")
    add(req("teacher01", sec, "POST", "/dev-api/asset/purchases",
            '{"title": "' + MARK + ' P3 采购验收设备",'
            ' "labId": ${LAB_ID},'
            ' "purpose": "' + MARK + ' P3 采购-合同-到货-独立验收闭环夹具",'
            ' "planDate": "2027-03-01",'
            ' "fundProjectId": ${FUND_ID},'
            ' "version": 0,'
            ' "idempotencyKey": "${CASE_RUN_ID}-p3-purchase-create",'
            ' "lines": [{"itemName": "' + MARK + ' 示波器", "quantity": 3, "unitPrice": 10000.00,'
            ' "imported": false, "controlled": false, "largeEquipment": false,'
            ' "hasAlternative": false, "specRequirement": "' + MARK + ' 带宽 200MHz 三通道"}]}',
            "PUR_CREATE"))
    add(ok("teacher01", sec, "/asset/purchases", "POST"))
    add(pick(sec, SQL_PURCHASE, ["PUR_ID=purchase_id", "PUR_VER=version"], ["CR=CASE_RUN_ID"]))
    add(req("teacher01", sec, "POST", "/dev-api/asset/purchases/${PUR_ID}/submit",
            '{"version": ${PUR_VER}, "idempotencyKey": "${CASE_RUN_ID}-p3-purchase-submit"}',
            "PUR_SUBMIT"))
    add(ok("teacher01", sec, "/submit", "POST"))

    # ---------------- 板块 2：四节点批准
    sec = "2 四节点批准"
    for node, actor, key, label in NODE_ACTOR:
        ensure_login(sec, actor)
        add(pick(sec, SQL_TASK.format(node=node), ["APR_TASK_ID=task_id", "APR_VER=version"],
                 ["PUR=PUR_ID"]))
        add(req(actor, sec, "POST", "/dev-api/asset/approval/tasks/${APR_TASK_ID}/decision",
                '{"decision": "APPROVE", "comment": "' + MARK + f' {label}节点通过",'
                ' "version": ${APR_VER}, "idempotencyKey": "${CASE_RUN_ID}-p3-' + key + '"}',
                f"DEC_{node}"))
        add(ok(actor, sec, "/decision", "POST"))
    add(db(sec, "select status, approved_version from asset_purchase where purchase_id = :PUR",
           ["status=APPROVED"], ["PUR=PUR_ID"]))
    add(pick(sec, SQL_APPROVED_VERSION, ["PUR_VID=version_id"], ["PUR=PUR_ID"]))

    # ---------------- 板块 3：建采购 + 指派经办（schclerk）
    sec = "3 采购与指派"
    ensure_login(sec, "schclerk")
    add(req("schclerk", sec, "POST", "/dev-api/asset/procurements",
            '{"purchaseId": ${PUR_ID}, "purchaseVersionId": ${PUR_VID},'
            ' "idempotencyKey": "${CASE_RUN_ID}-p3-proc-create"}', "PROC_CREATE"))
    add(ok("schclerk", sec, "/asset/procurements", "POST"))
    add(pick(sec, SQL_PROCUREMENT, ["PROC_ID=procurement_id", "PROC_VER=version"],
             ["PUR=PUR_ID"]))
    add(req("schclerk", sec, "POST", "/dev-api/asset/procurements/${PROC_ID}/assign",
            '{"executorUserId": ${EXEC_UID}, "reason": "' + MARK + ' 指派采购经办",'
            ' "version": ${PROC_VER}, "idempotencyKey": "${CASE_RUN_ID}-p3-proc-assign"}',
            "PROC_ASSIGN"))
    add(ok("schclerk", sec, "/assign", "POST"))
    add(pick(sec, SQL_PROC_VER, ["PROC_VER=version"], ["PROC=PROC_ID"]))

    # ---------------- 板块 4：合同草稿 + 送审（procure）
    sec = "4 合同草稿与送审"
    ensure_login(sec, "procure")
    add(pick(sec, SQL_SUPPLIER, ["SUP_ID=supplier_id"]))
    add(pick(sec, SQL_LINE, ["LINE_ID=line_id", "ITEM_NAME=item_name", "SPEC=spec_requirement",
                             "QTY=quantity", "PRICE=unit_price"], ["PUR=PUR_ID"]))
    add(req("procure", sec, "PUT", "/dev-api/asset/procurements/${PROC_ID}/contract",
            '{"supplierId": ${SUP_ID},'
            ' "contractNo": "' + MARK + '-C",'
            ' "signDate": "2026-12-06", "startDate": "2026-12-06", "endDate": "2027-06-30",'
            ' "terms": "' + MARK + ' P3 采购合同：三台设备一次到货、独立验收",'
            ' "lines": [{"purchaseLineId": ${LINE_ID}, "itemName": "${ITEM_NAME}",'
            ' "specRequirement": "${SPEC}", "model": "AI-MODEL-P3", "unit": "台",'
            ' "quantity": ${QTY}, "unitPrice": ${PRICE},'
            ' "note": "' + MARK + ' 合同明细"}],'
            ' "version": ${PROC_VER}, "idempotencyKey": "${CASE_RUN_ID}-p3-contract-save"}',
            "CONTRACT_SAVE"))
    add(ok("procure", sec, "/contract", "PUT"))
    add(pick(sec, SQL_CONTRACT, ["CONTRACT_ID=contract_id", "CONTRACT_VER=version"],
             ["PROC=PROC_ID"]))
    add(pick(sec, SQL_PROC_VER, ["PROC_VER=version"], ["PROC=PROC_ID"]))
    add(req("procure", sec, "POST", "/dev-api/asset/procurements/${PROC_ID}/submit-contract",
            '{"reviewerUserId": ${REV_UID}, "version": ${PROC_VER},'
            ' "idempotencyKey": "${CASE_RUN_ID}-p3-contract-submit"}', "CONTRACT_SUBMIT"))
    add(ok("procure", sec, "/submit-contract", "POST"))
    add(pick(sec, SQL_CONTRACT, ["CONTRACT_VER=version"], ["PROC=PROC_ID"]))

    # ---------------- 板块 5：独立复核生效 + 经费联动（schappr）
    sec = "5 独立复核与经费联动"
    ensure_login(sec, "schappr")
    add(req("schappr", sec, "POST", "/dev-api/asset/contracts/${CONTRACT_ID}/review",
            '{"decision": "APPROVE", "comment": "' + MARK + ' 校级独立复核通过",'
            ' "version": ${CONTRACT_VER}, "idempotencyKey": "${CASE_RUN_ID}-p3-contract-review"}',
            "CONTRACT_REVIEW"))
    add(ok("schappr", sec, "/review", "POST"))
    add(db(sec, "select status from asset_procurement where procurement_id = :PROC",
           ["status=ACTIVE"], ["PROC=PROC_ID"]))
    add(db(sec, "select status from asset_contract where contract_id = :CONTRACT",
           ["status=ACTIVE"], ["CONTRACT=CONTRACT_ID"]))
    add(db(sec, "select count(*) as c from asset_fund_project p "
                "join asset_contract c2 on c2.contract_id = :CONTRACT "
                "where p.project_id = :FUND "
                "and cast(p.committed_amount - c2.amount_total as char) = :COM_BASE "
                "and cast(p.reserved_amount as char) = :RES_BASE",
           ["c=1"], ["CONTRACT=CONTRACT_ID", "FUND=FUND_ID",
                    "COM_BASE=FUND_COM_BASE", "RES_BASE=FUND_RES_BASE"]))
    add(db(sec, "select count(*) as c from asset_fund_reservation where purchase_id = :PUR "
                "and status = 'COMMITTED' and committed_amount = amount and released_amount = 0",
           ["c=1"], ["PUR=PUR_ID"]))

    # ---------------- 板块 6：到货三台（procure）
    sec = "6 登记到货三台"
    add(pick(sec, "select line_id from asset_contract_line where contract_id = :CONTRACT "
                  "order by line_no limit 1", ["CLINE_ID=line_id"], ["CONTRACT=CONTRACT_ID"]))
    add(req("procure", sec, "POST", "/dev-api/asset/receipts",
            '{"procurementId": ${PROC_ID}, "contractId": ${CONTRACT_ID},'
            ' "contractLineId": ${CLINE_ID}, "receivedAt": "2026-12-06",'
            ' "deliveryNo": "' + MARK + '-DN", "remark": "' + MARK + ' 一次登记三台到货",'
            ' "units": ['
            '{"serialNo": "' + MARK + '-U1", "model": "AI-MODEL-P3", "remark": "' + MARK + ' 第 1 台"},'
            '{"serialNo": "' + MARK + '-U2", "model": "AI-MODEL-P3", "remark": "' + MARK + ' 第 2 台"},'
            '{"serialNo": "' + MARK + '-U3", "model": "AI-MODEL-P3", "remark": "' + MARK + ' 第 3 台"}],'
            ' "idempotencyKey": "${CASE_RUN_ID}-p3-receipt-register"}', "RECEIPT_CREATE"))
    add(ok("procure", sec, "/asset/receipts", "POST"))
    add(db(sec, "select received_quantity from asset_contract_line where line_id = :CLINE",
           ["received_quantity=3"], ["CLINE=CLINE_ID"]))
    add(pick(sec, SQL_RECEIPT, ["RECEIPT_ID=receipt_id"], ["PROC=PROC_ID"]))
    for index in range(3):
        add(pick(sec, SQL_UNIT.format(offset=index), [f"UNIT_{index + 1}=unit_id"],
                 ["RECV=RECEIPT_ID"]))

    # ---------------- 板块 7：单元推进到待验收（procure）
    sec = "7 单元推进待验收"
    for index in range(3):
        number = index + 1
        add(req("procure", sec, "POST", "/dev-api/asset/receipts/${RECEIPT_ID}/unit-status",
                '{"unitId": ${UNIT_' + str(number) + '}, "status": "INSTALLING",'
                ' "remark": "' + MARK + ' 安装调试中",'
                ' "idempotencyKey": "${CASE_RUN_ID}-p3-unit' + str(number) + '-installing"}',
                f"UNIT{number}_INSTALLING"))
        add(ok("procure", sec, "/unit-status", "POST"))
        add(req("procure", sec, "POST", "/dev-api/asset/receipts/${RECEIPT_ID}/unit-status",
                '{"unitId": ${UNIT_' + str(number) + '}, "status": "READY_FOR_ACCEPTANCE",'
                ' "remark": "' + MARK + ' 待验收",'
                ' "idempotencyKey": "${CASE_RUN_ID}-p3-unit' + str(number) + '-ready"}',
                f"UNIT{number}_READY"))
        add(ok("procure", sec, "/unit-status", "POST"))
    add(db(sec, "select count(*) as c from asset_receipt_unit where receipt_id = :RECV "
                "and status = 'READY_FOR_ACCEPTANCE'", ["c=3"], ["RECV=RECEIPT_ID"]))

    # ---------------- 板块 8：凭实物单元发起验收（schclerk）
    sec = "8 发起验收"
    add(req("schclerk", sec, "POST", "/dev-api/asset/device-acceptances/from-units",
            '{"unitIds": [${UNIT_1}, ${UNIT_2}, ${UNIT_3}],'
            ' "reviewerUserId": ${LM_UID}, "memberUserIds": [${TECH_UID}],'
            ' "idempotencyKey": "${CASE_RUN_ID}-p3-from-units"}', "FROM_UNITS"))
    add(ok("schclerk", sec, "/from-units", "POST"))
    add(db(sec, "select count(*) as c from asset_device_acceptance "
                "where source_unit_id in (select unit_id from asset_receipt_unit "
                "where receipt_id = :RECV) and acceptance_status = 'PENDING'",
           ["c=3"], ["RECV=RECEIPT_ID"]))
    for index in range(3):
        add(pick(sec, SQL_ACCEPTANCE, [f"ACC_{index + 1}=acceptance_id",
                                       f"ACCV_{index + 1}=version"],
                 [f"UNIT=UNIT_{index + 1}"]))

    # ---------------- 板块 9：逐项检查（成员 2 项 / 负责人 3 项）
    sec = "9 逐项检查"
    ensure_login(sec, "technician02")
    for index in range(3):
        number = index + 1
        for item in CHECK_ITEMS_TECH:
            add(req("technician02", sec, "POST",
                    "/dev-api/asset/device-acceptances/${ACC_" + str(number) + "}/check",
                    '{"itemCode": "' + item + '", "result": "PASS",'
                    ' "remark": "' + MARK + ' 成员检查 ' + item + '",'
                    ' "idempotencyKey": "${CASE_RUN_ID}-p3-check-acc' + str(number)
                    + '-' + item + '"}', f"CHECK_TECH_{number}_{item}"))
            add(ok("technician02", sec, "/check", "POST"))
    add(db(sec, "select count(*) as c from asset_acceptance_opinion "
                "where acceptance_id = :ACC and user_id = :TECH",
           ["c=2"], ["ACC=ACC_1", "TECH=TECH_UID"]))

    ensure_login(sec, "lab_manager01")
    for index in range(3):
        number = index + 1
        for item in CHECK_ITEMS_MANAGER:
            add(req("lab_manager01", sec, "POST",
                    "/dev-api/asset/device-acceptances/${ACC_" + str(number) + "}/check",
                    '{"itemCode": "' + item + '", "result": "PASS",'
                    ' "remark": "' + MARK + ' 负责人检查 ' + item + '",'
                    ' "idempotencyKey": "${CASE_RUN_ID}-p3-check-acc' + str(number)
                    + '-' + item + '"}', f"CHECK_LM_{number}_{item}"))
            add(ok("lab_manager01", sec, "/check", "POST"))
    add(db(sec, "select count(distinct item_code) as c from asset_acceptance_opinion "
                "where acceptance_id = :ACC", ["c=5"], ["ACC=ACC_1"]))

    # ---------------- 板块 10：逐条结论 PASS（负责人）
    sec = "10 验收结论"
    for index in range(3):
        number = index + 1
        add(pick(sec, SQL_ACCV, [f"ACCV_{number}=version"], [f"ACC=ACC_{number}"]))
        add(req("lab_manager01", sec, "POST",
                "/dev-api/asset/device-acceptances/${ACC_" + str(number) + "}/conclude",
                '{"conclusion": "PASS", "remark": "' + MARK + ' 本轮验收合格",'
                ' "version": ${ACCV_' + str(number) + '},'
                ' "idempotencyKey": "${CASE_RUN_ID}-p3-conclude-' + str(number) + '"}',
                f"CONCLUDE_{number}"))
        add(ok("lab_manager01", sec, "/conclude", "POST"))

    # ---------------- 板块 11：终局断言
    sec = "11 终局断言"
    add(db(sec, "select count(*) as c from asset_registration_candidate "
                "where procurement_id = :PROC and status = 'PENDING'",
           ["c=3"], ["PROC=PROC_ID"]))
    add(db(sec, "select count(*) as c from asset_receipt_unit where procurement_id = :PROC "
                "and status = 'ACCEPTED'", ["c=3"], ["PROC=PROC_ID"]))
    add(db(sec, "select count(*) as total from asset_device having count(*) = :BASE",
           params=["BASE=DEV_BASE"], rows=1))
    # 原「全局 count(*) = 800」（写死的环境常量）拆成两条更强的：
    #   ① 全局仍然等于运行期基线（验收一律不建台账）；
    #   ② 夹具范围：本批到货单元没有任何 asset_device.source_unit_id 命中。
    add(db(sec, "select case when count(*) = :BASE then 1 else 0 end as c from asset_device",
           ["c=1"], ["BASE=DEV_BASE"]))
    add(db(sec, "select count(*) as c from asset_device where source_unit_id in "
                "(select unit_id from asset_receipt_unit where receipt_id = :RECV)",
           ["c=0"], ["RECV=RECEIPT_ID"]))
    add(db(sec, "select status from asset_procurement where procurement_id = :PROC",
           ["status=COMPLETED"], ["PROC=PROC_ID"]))
    add(db(sec, "select status from asset_contract where contract_id = :CONTRACT",
           ["status=CLOSED"], ["CONTRACT=CONTRACT_ID"]))
    add(db(sec, "select accepted_quantity from asset_contract_line where line_id = :CLINE",
           ["accepted_quantity=3"], ["CLINE=CLINE_ID"]))
    add(db(sec, "select count(*) as c from asset_fund_reservation where purchase_id = :PUR "
                "and committed_amount = amount and released_amount = 0", ["c=1"], ["PUR=PUR_ID"]))
    add(db(sec, "select count(*) as c from asset_fund_project p "
                "join asset_contract c2 on c2.contract_id = :CONTRACT "
                "where p.project_id = :FUND "
                "and cast(p.committed_amount - c2.amount_total as char) = :COM_BASE "
                "and cast(p.reserved_amount as char) = :RES_BASE",
           ["c=1"], ["CONTRACT=CONTRACT_ID", "FUND=FUND_ID",
                    "COM_BASE=FUND_COM_BASE", "RES_BASE=FUND_RES_BASE"]))
    return steps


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


def create_task(case_id: int) -> int:
    idem = "p3-worker-" + str(int(time.time()))
    task = call("POST", "/tasks",
                json={"project_id": PROJECT_ID, "case_ids": [case_id], "repeat": 1},
                headers={"Idempotency-Key": idem})
    return int(task["id"])


def do_submit(task_id: int) -> None:
    """提交任务：平台在这一步才把步骤冻结成 task_case.snapshot。"""
    call("POST", f"/tasks/{task_id}/submit", json={})


def preflight(case_id: int) -> dict:
    """提交前自检：库内步骤是否保留 ${VAR}，服务端 validate_steps 是否通过。"""
    stored = call("GET", f"/test-cases/{case_id}/steps").get("steps") or []
    payload = [{
        "step_no": item["step_no"], "keyword_code": item["keyword_code"],
        "session": item["session"], "section": item.get("section"),
        "element_id": item.get("element_id"), "params": item["params"],
        "timeout_ms": item.get("timeout_ms"), "enabled": item.get("enabled", True),
    } for item in stored]
    call("POST", f"/steps/validate?project_id={PROJECT_ID}", json={"steps": payload})
    # 平台内置变量（TASK_ID / RUN_ID / CASE_RUN_ID）在提交时会被替换成任务号；
    # PICK_DATA 用同名变量会被平台值顶掉（实测：TASK_ID 被换成平台任务号 58），这里挡一道。
    builtin = {"TASK_ID", "RUN_ID", "CASE_RUN_ID"}
    collisions = [
        item.partition("=")[0].strip()
        for step in stored if step["keyword_code"] == "PICK_DATA"
        for item in (step["params"].get("into") or [])
        if item.partition("=")[0].strip() in builtin
    ]
    if collisions:
        raise SystemExit(f"PICK_DATA 变量名与平台内置变量冲突：{sorted(set(collisions))}")
    return {
        "caseId": case_id,
        "stepCount": len(stored),
        "placeholders": sum(json.dumps(s.get("params") or {}, ensure_ascii=False).count("${")
                            for s in stored),
        "loginParams": [s["params"] for s in stored if s["keyword_code"] == "LOGIN"],
        "keywordCounts": {code: sum(1 for s in stored if s["keyword_code"] == code)
                          for code in sorted({s["keyword_code"] for s in stored})},
        "sections": list(dict.fromkeys(s.get("section") for s in stored if s.get("section"))),
        "validate": "OK",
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


def verify_frozen(task_id: int) -> dict:
    """冻结快照自检：${VAR} 是否保留、LOGIN 元素是否齐全、步骤顺序/会话/板块。"""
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
    placeholders = sum(json.dumps(s.get("params") or {}, ensure_ascii=False).count("${")
                       for s in steps)
    unresolved = [s["step_no"] for s in steps
                  if s["keyword_code"] == "LOGIN"
                  and "${" in json.dumps(s.get("params") or {}, ensure_ascii=False)]
    if unresolved:
        problems.append(f"LOGIN 步骤不该含占位符：{unresolved}")
    return {
        "taskId": task_id,
        "caseId": case.get("id"),
        "caseRunId": case.get("case_run_id"),
        "stepCount": len(steps),
        "loginCount": len(logins),
        "loginRoles": [s["login"]["role"] for s in logins],
        "loginElements": sorted({cfg for s in logins for cfg in (s["login"] or {})
                                 if cfg in {"username", "password", "submit", "success"}}),
        "placeholders": placeholders,
        "sessions": sorted({s.get("session") for s in steps}),
        "sections": list(dict.fromkeys(s["section"] for s in steps if s["section"])),
        "keywordCounts": {code: sum(1 for s in steps if s["keyword_code"] == code)
                          for code in sorted({s["keyword_code"] for s in steps})},
        "problems": problems,
    }


def report(out: dict, path: Path) -> None:
    task = out["task"]
    print(json.dumps({"taskId": task["id"], "status": task.get("status"),
                      "startedAt": task.get("started_at"),
                      "finishedAt": task.get("finished_at")}, ensure_ascii=False, default=str))
    for case in (out["results"].get("cases") or []):
        print("case", case.get("case_name"), case.get("status"))
        for item in case.get("steps") or []:
            print(f"  {item.get('step_no'):>3} {item.get('keyword_code'):<16} "
                  f"{item.get('status'):<8} {item.get('error_code') or ''} "
                  f"{(item.get('message') or '')[:100]}")
    print("evidence", path)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--submit", action="store_true", help="建好后立即提交")
    parser.add_argument("--submit-task", type=int, default=None, help="提交已冻结的任务")
    parser.add_argument("--timeout", type=int, default=1800)
    args = parser.parse_args()
    EVIDENCE.mkdir(parents=True, exist_ok=True)

    if args.submit_task:
        do_submit(args.submit_task)
        frozen = verify_frozen(args.submit_task)
        print(json.dumps(frozen, ensure_ascii=False, indent=2))
        out = poll_task(args.submit_task, args.timeout)
        path = EVIDENCE / f"worker-p3-task{args.submit_task}.json"
        path.write_text(json.dumps({"frozen": frozen, **out}, ensure_ascii=False, indent=2,
                                   default=str), encoding="utf-8")
        report(out, path)
        return

    pages = ensure_pages()
    elements = ensure_elements(pages)
    identities = ensure_identities()
    print("pages", len(pages), "elements", elements)
    print("identities", json.dumps(identities, ensure_ascii=False))

    case_id = ensure_case()
    steps = build_steps()
    put_steps(case_id, steps)
    print("case", case_id, "steps", len(steps))
    print("preflight", json.dumps(preflight(case_id), ensure_ascii=False))

    task_id = create_task(case_id)
    print("task", task_id, "(已建，未提交；冻结发生在 submit)")

    if args.submit:
        do_submit(task_id)
        frozen = verify_frozen(task_id)
        print(json.dumps(frozen, ensure_ascii=False, indent=2))
        if frozen["problems"]:
            raise SystemExit("冻结快照自检失败：" + "；".join(frozen["problems"]))
        out = poll_task(task_id, args.timeout)
        path = EVIDENCE / f"worker-p3-task{task_id}.json"
        path.write_text(json.dumps({"frozen": frozen, **out}, ensure_ascii=False, indent=2,
                                   default=str), encoding="utf-8")
        report(out, path)


if __name__ == "__main__":
    main()
