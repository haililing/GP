"""P2-02 平台 Worker 正式验收：购置门槛 / 论证触发 / 校级边界 / 进口受控（写入型）。

## 这条用例在验什么

策略**不写死**：构建时从现行 `asset_approval_policy`（`business_type='PURCHASE' and status='0'`）
读出门槛与开关，据此算五笔单据的期望；**运行期第一步就把策略指纹钉住**（`ASSERT_DB` 精确比对），
策略一改用例立刻红在「策略已漂移，请重建用例」，不会拿旧数字去测新规则。

| 笔 | 金额 | 进口/受控 | 期望 |
|---|---|---|---|
| B1 | argument_threshold - 0.02 | 否 | 无论证、无校级 |
| B2 | argument_threshold | 否 | `>=` 含边界 → 按策略触发论证/校级 |
| B3 | argument_threshold + 0.02 | 否 | 与 B2 同 |
| B4 | 5000 | imported | 由 `argument_for_imported` / `require_school_for_imported` 决定 |
| B5 | 5000 | controlled | 由 `argument_for_controlled` / `require_school_for_controlled` 决定 |

页面动作（教师/审批人/经办/组员各自真实登录）：

1. teacher01 在 `/asset/purchase` 逐笔「新建 → 填标题/实验室/经费/用途/明细/进口受控复选框 →
   页面合计 → 保存草稿」；
2. 进详情页「提交审批」→ 断言「是否需论证 / 是否需校级 / 后续节点 / 当前节点 / 进口受控标签」；
3. B1 逐节点通过（实验室必要性 → 经费负责人 → 财务 → 学院）到「已批准」，并断言校级审批人
   待办里**没有**这张单（`schoolRequired=false` 时校级节点不出现）；
4. B2 同上，但在「专家论证」节点：组未组建时组长待办里没有该任务；组建后组长提前点通过
   **不会推进**（任务仍 PENDING、论证行仍 READY）；组员与组长各自提交意见后组长结论通过，
   随后「校级批准」节点才出现，schappr 通过后单据批准；
5. B3/B4/B5 只做提交后的边界断言（与 B2 同一结论，不重复跑整条路由）。

**D1 已修复（2026-12-09）**：`FUND_OWNER` 责任人是普通教师，旧版前端 `/asset/approval` 是纯菜单
路由（teacher 没有 `asset:approval:list` 3111）→ 页面无入口。Lead 已在前端补 hidden 兜底路由
（持 PURCHASE_READ/FUND_VERIFY/审批能力即可进入），审批按钮也不再只按菜单权限收口；
本用例六个节点因此全部走**真实页面**（页面探针 93 PASS/0 FAIL 已复测）。

## 标识与清理

`MARK = AI_AUTO_TEST_AREDESIGN_P2THR_W<6 位>`，贯穿标题/审批意见/论证意见/幂等键。
清理：`--cleanup --mark <MARK> --env env_b [--apply]`（默认 dry-run），复用 P2 夹具的
`PurchaseFixture.cleanup()`（先写证据，再按标题谓词删审批实例/任务/论证/版本/明细/预占，
并把经费额度按预占行回退）。

## 用法

    # 只建/更新用例与任务，不提交（本轮要的就是这条）
    .venv\\Scripts\\python.exe scripts/seed/create_worker_cases_p2_threshold.py --no-submit
    # 真正提交（等 Lead 排到 Worker 串行再用）
    .venv\\Scripts\\python.exe scripts/seed/create_worker_cases_p2_threshold.py --submit
    # 按标识清理
    ... --cleanup --mark AI_AUTO_TEST_AREDESIGN_P2THR_W123456 --env env_b [--apply]
"""

from __future__ import annotations

import argparse
import json
import secrets
import sys
from decimal import Decimal
from pathlib import Path
from typing import Any

import pymysql

PF_ROOT = Path(__file__).resolve().parents[2]
LOCAL = PF_ROOT / ".local"
EVIDENCE = LOCAL / "aredesign" / "evidence"
PROJECT_ID = 17
sys.path.insert(0, str(PF_ROOT))
sys.path.insert(0, str(PF_ROOT / "scripts" / "seed"))

# 复用 P8 的 Builder（不改 p8）：步骤构造、元素登记、preflight、建任务都在那一份实现里，
# 这里只补「购置」的页面元素与步骤；重复实现两套会让 SCORE/SCOPE/超时口径漂移。
import create_worker_cases_p8 as p8  # noqa: E402
from create_worker_cases_p8 import Builder  # noqa: E402

from scripts.verify.sut_a_redesign.client import SutClient  # noqa: E402
from scripts.verify.sut_a_redesign.config import load_runtime_env  # noqa: E402
from scripts.verify.sut_a_redesign.test_purchase import PurchaseFixture  # noqa: E402

MARK_PREFIX = "AI_AUTO_TEST_AREDESIGN_P2THR_W"
CASE_NAME = "P2-02 购置门槛/论证/校级边界（Worker 写入）"
DB_SESSION = "teacher01"
BUILTIN_VARS = p8.BUILTIN_VARS

NODE_LABELS = {
    "NECESSITY": "实验室必要性",
    "FUND_OWNER": "经费负责人确认",
    "FINANCE": "财务额度核验",
    "COLLEGE": "学院批准",
    "ARGUMENT": "专家论证",
    "SCHOOL": "校级批准",
}
NODE_ALIASES = {
    "NECESSITY": "lab_manager01",
    # 经费负责人确认：责任人是项目 owner（teacher01）。D1 修复后前端对持 PURCHASE_READ 的
    # 账号补了 /asset/approval 兜底路由，该节点已回到真实页面操作（2026-12-09 复测通过）。
    "FUND_OWNER": "teacher01",
    "FINANCE": "finance",
    "COLLEGE": "appr101",
    "ARGUMENT": "dual",
    "SCHOOL": "schappr",
}
# 组员=lab_manager01（2026-12-09 已授 PURCHASE_READ，可打开购置详情页表态；独立于申请人/经办）
ARGUMENT_MEMBER = "lab_manager01"
ORGANIZER = "clerk101"
APPLICANT = "teacher01"

CASE_DESC = (
    "含真实页面写操作（mutates=True，运行期自建自清）：策略指纹哨兵（asset_approval_policy）→ "
    "teacher01 在 /asset/purchase 逐笔新建 5 张购置申请（金额=论证阈值-0.02 / 阈值 / 阈值+0.02 / "
    "5000+进口 / 5000+受控），每笔断言页面合计、是否需论证、是否需校级、后续节点、当前节点、"
    "进口/受控标签，并用 DB 断言服务端路由与页面一致 → 详情页提交审批 → "
    "B1 逐节点页面通过（必要性→经费负责人→财务→学院）到已批准，断言校级审批人待办无此单；"
    "B2 在专家论证节点：组未组建组长无待办、组建后提前结论不推进（任务仍 PENDING/论证 READY）、"
    "组员与组长表态后组长结论通过、校级批准随后出现并由 schappr 通过；B3/B4/B5 只做边界断言。"
    "六个节点全部在页面点击（含经费负责人确认：D1 修复后 teacher01 可打开 /asset/approval）。"
    "标识 AI_AUTO_TEST_AREDESIGN_P2THR_W<6 位>。"
)

PAGES = [
    ("asset.purchase", "资产购置", "/asset/purchase",
     "P2：购置申请（新建弹窗/明细/进口受控/合计）+ 详情（是否需论证/校级/后续节点/论证组）"),
    ("asset.approval", "待办审批", "/asset/approval",
     "P2：当前节点待办（按单号锁行 + 审批弹窗里的当前节点）"),
]


def _element(key, name, control, locator, actions, fallbacks=(), constraints=None,
             page="asset.purchase", locator_type="css"):
    return {
        "page": page, "key": key, "name": name, "control": control,
        "locator_type": locator_type, "locator_value": locator,
        "fallbacks": list(fallbacks), "actions": list(actions),
        "constraints": dict(constraints or {}),
    }


def _desc_xpath(label: str) -> str:
    """el-descriptions 里「label 单元格的下一个兄弟」= 该字段的值单元格。"""
    return ("//td[contains(concat(' ', normalize-space(@class), ' '), ' el-descriptions__label ') "
            f"and normalize-space(.)='{label}']/following-sibling::td[1]")


ELEMENTS = [
    # ---- 列表页 ----
    _element("p2.page", "购置申请页根节点", "text", '[data-testid="purchase-page"]',
             ["WAIT", "ASSERT"]),
    _element("p2.table", "购置申请表格", "text", '[data-testid="purchase-table"]',
             ["WAIT", "ASSERT"]),
    _element("p2.create", "新建申请按钮", "button", '[data-testid="purchase-create"]',
             ["CLICK", "WAIT"]),
    # ---- 新建弹窗 ----
    _element("p2.form", "新建申请表单", "text", '[data-testid="purchase-form"]',
             ["WAIT", "ASSERT"]),
    # 标题/实验室/经费/日期/用途都没有 data-testid：按 placeholder 与表单项序号定位
    # （标题=第 1 项、实验室=第 2 项、经费项目=第 3 项；日期不填，规则与它无关）
    _element("p2.title", "申请标题", "input",
             'input[placeholder="如：2027 年春季实验室设备更新"]',
             ["INPUT", "WAIT"], constraints={"max_length": 200}),
    _element("p2.lab", "实验室下拉", "element_select",
             '[data-testid="purchase-form"] .el-form-item:nth-child(2) .el-select',
             ["SELECT", "WAIT"]),
    _element("p2.fund", "经费项目下拉", "element_select",
             '[data-testid="purchase-form"] .el-form-item:nth-child(3) .el-select',
             ["SELECT", "WAIT"]),
    _element("p2.purpose", "用途理由", "textarea",
             'textarea[placeholder*="说明为什么需要"]',
             ["INPUT", "WAIT"], constraints={"max_length": 1000}),
    _element("p2.line_name", "明细-设备名称", "input",
             '[data-testid="purchase-lines"] .el-table__body tr:nth-child(1) input[placeholder="设备名称"]',
             ["INPUT", "WAIT"], constraints={"max_length": 200}),
    _element("p2.line_qty", "明细-数量", "input",
             '[data-testid="purchase-lines"] .el-table__body tr:nth-child(1) td:nth-child(2) input',
             ["INPUT", "WAIT"]),
    _element("p2.line_price", "明细-单价", "input",
             '[data-testid="purchase-lines"] .el-table__body tr:nth-child(1) td:nth-child(3) input',
             ["INPUT", "WAIT"]),
    _element("p2.line_imported", "明细-进口复选框", "text",
             '[data-testid="purchase-lines"] .el-table__body tr:nth-child(1) '
             'td:nth-child(4) .el-checkbox__inner',
             ["CLICK", "WAIT"]),
    _element("p2.line_controlled", "明细-受控复选框", "text",
             '[data-testid="purchase-lines"] .el-table__body tr:nth-child(1) '
             'td:nth-child(5) .el-checkbox__inner',
             ["CLICK", "WAIT"]),
    # 合计同时当「失焦落点」用：el-input-number 的 v-model 在 change/blur 时才提交，
    # INPUT 只 fill 不 blur，不点一下这里金额不会进 computedTotal（实测过的 Element Plus 行为）
    _element("p2.total", "页面合计金额（兼失焦落点）", "text", '[data-testid="purchase-total"]',
             ["CLICK", "ASSERT"]),
    _element("p2.save", "保存草稿", "button", '[data-testid="purchase-save"]',
             ["CLICK", "WAIT"]),
    # ---- 详情页 ----
    _element("p2.detail", "购置详情页根节点", "text", '[data-testid="purchase-detail-page"]',
             ["WAIT", "ASSERT"]),
    _element("p2.detail_submit", "详情页提交审批", "button", '[data-testid="purchase-detail-submit"]',
             ["CLICK", "WAIT"]),
    _element("p2.confirm", "确认框主按钮", "button", '.el-message-box__btns .el-button--primary',
             ["CLICK", "WAIT"]),
    _element("p2.need_argument", "是否需论证（值单元格）", "text", _desc_xpath("是否需论证"),
             ["ASSERT"], locator_type="xpath"),
    _element("p2.need_school", "是否需校级（值单元格）", "text", _desc_xpath("是否需校级"),
             ["ASSERT"], locator_type="xpath"),
    _element("p2.current_node", "当前节点（值单元格）", "text", _desc_xpath("当前节点"),
             ["ASSERT"], locator_type="xpath"),
    _element("p2.status", "单据状态（值单元格）", "text", _desc_xpath("状态"),
             ["ASSERT"], locator_type="xpath"),
    _element("p2.waiting", "后续节点", "text", '[data-testid="purchase-waiting-nodes"]',
             ["ASSERT"]),
    _element("p2.detail_lines", "详情明细表", "text", '[data-testid="purchase-detail-lines"]',
             ["ASSERT"]),
    _element("p2.argument_panel", "专家论证面板", "text", '[data-testid="argument-panel"]',
             ["WAIT", "ASSERT"]),
    _element("p2.argument_members", "论证组成员表", "text", '[data-testid="argument-members"]',
             ["ASSERT"]),
    _element("p2.argument_opinion", "提交我的论证意见", "button", '[data-testid="argument-opinion"]',
             ["CLICK", "WAIT"]),
    _element("p2.argument_opinion_text", "论证意见输入", "textarea",
             '[data-testid="argument-opinion-text"]', ["INPUT", "WAIT"],
             constraints={"max_length": 2000}),
    _element("p2.argument_opinion_save", "提交论证意见", "button",
             '[data-testid="argument-opinion-save"]', ["CLICK", "WAIT"]),
    # ---- 待办审批页 ----
    _element("p2.appr.page", "待办审批页根节点", "text", '[data-testid="approval-page"]',
             ["WAIT", "ASSERT"], page="asset.approval"),
    _element("p2.appr.table", "待办表格", "text", '[data-testid="approval-table"]',
             ["WAIT", "ASSERT"], page="asset.approval"),
    _element("p2.appr.approve", "行内通过（行作用域内）", "button",
             '[data-testid="approval-approve"]', ["CLICK", "WAIT"], page="asset.approval"),
    _element("p2.appr.form", "审批决定弹窗表单", "text",
             '[data-testid="approval-decision-form"]', ["WAIT", "ASSERT"], page="asset.approval"),
    _element("p2.appr.comment", "审批意见", "textarea", '[data-testid="approval-comment"]',
             ["INPUT", "WAIT"], constraints={"max_length": 500}, page="asset.approval"),
    _element("p2.appr.submit", "提交审批决定", "button", '[data-testid="approval-submit"]',
             ["CLICK", "WAIT"], page="asset.approval"),
]


# ---------------------------------------------------------------- 构建期事实
def env_config() -> dict:
    return json.loads((LOCAL / "env.json").read_text(encoding="utf-8"))


def connect_env(env_code: str) -> pymysql.connections.Connection:
    env = env_config()
    cfg = env["environments"][env_code]
    base = json.loads((LOCAL / "a-redesign-runtime.json").read_text(encoding="utf-8"))["db"]
    return pymysql.connect(host=base["host"], port=int(base["port"]), user=base["user"],
                           password=base["password"], database=cfg["db"], charset="utf8mb4",
                           autocommit=True, cursorclass=pymysql.cursors.DictCursor)


def read_facts(conn) -> dict[str, Any]:
    with conn.cursor() as cur:
        cur.execute(
            "SELECT policy_key, policy_version, argument_threshold, school_threshold, "
            "argument_for_imported, argument_for_controlled, require_school_for_imported, "
            "require_school_for_controlled, nodes FROM asset_approval_policy "
            "WHERE business_type='PURCHASE' AND status='0' ORDER BY policy_version DESC LIMIT 1")
        policy = cur.fetchone()
        assert policy, "asset_approval_policy 没有生效的 PURCHASE 策略行"
        cur.execute(
            "SELECT l.lab_id, l.lab_name, l.college_id, f.project_id, "
            "concat(f.project_code, ' · ', f.project_name) AS fund_label "
            "FROM asset_lab l JOIN sys_user u ON u.user_id = l.manager_user_id "
            "JOIN asset_fund_project f ON f.college_id = l.college_id AND f.status='ACTIVE' "
            "WHERE u.user_name = %s AND l.status='0' AND l.del_flag='0' "
            "ORDER BY l.lab_id, f.project_id LIMIT 1",
            (p8.runtime_users([NODE_ALIASES["NECESSITY"]])[NODE_ALIASES["NECESSITY"]],))
        fixture = cur.fetchone()
        assert fixture, "lab_manager01 名下没有启用实验室或该学院没有可用经费项目"
        users = {}
        logins = {}
        for alias in ("teacher01", "dual", "lab_manager01", ORGANIZER):
            login = p8.runtime_users([alias])[alias]
            logins[alias] = login
            cur.execute("SELECT user_id FROM sys_user WHERE user_name=%s", (login,))
            row = cur.fetchone()
            assert row, f"账号 {alias}({login}) 不在 sys_user"
            users[alias] = int(row["user_id"])
    arg_threshold = Decimal(str(policy["argument_threshold"]))
    school_threshold = Decimal(str(policy["school_threshold"]))
    nodes = [token.strip().upper() for token in str(policy["nodes"] or "").split(",") if token.strip()]

    def flags(amount: Decimal, imported: bool, controlled: bool) -> tuple[bool, bool]:
        need_arg = (amount >= arg_threshold
                    or (int(policy["argument_for_imported"]) and imported)
                    or (int(policy["argument_for_controlled"]) and controlled))
        need_school = (amount >= school_threshold
                       or (int(policy["require_school_for_imported"]) and imported)
                       or (int(policy["require_school_for_controlled"]) and controlled))
        return need_arg, need_school

    def route(need_arg: bool, need_school: bool) -> list[str]:
        out = []
        for node in nodes:
            if node == "SCHOOL" and not need_school:
                continue
            if node == "ARGUMENT" and not need_arg:
                continue
            out.append(node)
        return out

    specs = [
        ("B1", "低于论证阈值", min(arg_threshold, school_threshold) - Decimal("0.02"), False, False, "full"),
        ("B2", "正好等于论证阈值", arg_threshold, False, False, "full"),
        ("B3", "高于论证阈值", max(arg_threshold, school_threshold) + Decimal("0.02"), False, False, "boundary"),
        ("B4", "进口设备（小额）", Decimal("5000.00"), True, False, "boundary"),
        ("B5", "受控设备（小额）", Decimal("5000.00"), False, True, "boundary"),
    ]
    cases = []
    for key, label, amount, imported, controlled, walk in specs:
        need_arg, need_school = flags(amount, imported, controlled)
        cases.append({
            "key": key, "label": label, "amount": amount, "imported": imported,
            "controlled": controlled, "walk": walk,
            "needArgument": need_arg, "needSchool": need_school,
            "route": route(need_arg, need_school),
        })
    fingerprint = "|".join([
        str(policy["policy_key"]), str(policy["policy_version"]),
        str(policy["argument_threshold"]), str(policy["school_threshold"]),
        str(policy["argument_for_imported"]), str(policy["argument_for_controlled"]),
        str(policy["require_school_for_imported"]), str(policy["require_school_for_controlled"]),
        ",".join(nodes),
    ])
    return {"policy": policy, "fingerprint": fingerprint, "cases": cases,
            "lab": fixture, "users": users, "logins": logins,
            "argThreshold": arg_threshold, "schoolThreshold": school_threshold, "nodes": nodes}


# ---------------------------------------------------------------- 资产登记
def ensure_pages() -> dict[str, int]:
    existing = {p["page_key"]: p["id"] for p in
                (p8.call("GET", f"/projects/{PROJECT_ID}/pages?page_size=100").get("items") or [])}
    out: dict[str, int] = {}
    for key, name, path, purpose in PAGES:
        if key in existing:
            out[key] = int(existing[key])
            continue
        created = p8.call("POST", f"/projects/{PROJECT_ID}/pages",
                          json={"page_key": key, "name": name, "path": path,
                                "purpose": purpose, "enabled": True})
        out[key] = int(created["id"])
    return out


def ensure_elements(pages: dict[str, int]) -> dict[str, int]:
    out: dict[str, int] = {}
    for spec in ELEMENTS:
        page_id = pages[spec["page"]]
        rows = p8.call("GET", f"/pages/{page_id}/elements?page_size=100").get("items") or []
        found = next((e for e in rows if e.get("element_key") == spec["key"]), None)
        locators = [{"priority": index, "kind": "css", "value": value}
                    for index, value in enumerate(spec["fallbacks"], start=2)]
        payload = {
            "element_key": spec["key"], "name": spec["name"],
            "purpose": "P2 门槛 Worker 验收：页面建单/详情标记/逐节点审批/论证组",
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
                      payload["allowed_actions"], payload["input_constraints"], payload["control_type"])
            if current != wanted:
                p8.call("PATCH", f"/elements/{found['id']}", json=payload)
            out[spec["key"]] = int(found["id"])
            continue
        created = p8.call("POST", f"/pages/{page_id}/elements", json=payload)
        out[spec["key"]] = int(created["id"])
    return out


def ensure_case() -> int:
    items = p8.call("GET", f"/test-cases?project_id={PROJECT_ID}&page_size=100").get("items") or []
    found = next((item for item in items if item["name"] == CASE_NAME), None)
    body = {"project_id": PROJECT_ID, "name": CASE_NAME, "description": CASE_DESC,
            "requires": [], "mutates": True, "enabled": True}
    if found:
        if (found.get("description"), found.get("requires") or [], bool(found.get("mutates")),
                bool(found.get("enabled"))) != (CASE_DESC, [], True, True):
            p8.call("PATCH", f"/test-cases/{found['id']}", json=body)
        return int(found["id"])
    created = p8.call("POST", "/test-cases", json=body)
    return int(created["id"])


# ---------------------------------------------------------------- 步骤片段
def sql_has_mark(column: str, mark: str) -> str:
    return f"locate('{mark}', {column}) > 0"


def amount_text(value: Decimal) -> str:
    """页面金额显示口径：Vue 里是 JS Number，整数金额不会带 .00（100000.00 → "100000"）。"""
    text = format(value, "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text or "0"


def assert_exact(b: Builder, sec: str, sess: str, element: str, expected: str,
                 timeout: int = 15000) -> int:
    return b.add(b.step(sess, sec, "ASSERT", {"kind": "text_equals", "expected": expected},
                        timeout, element))


def ui_open_purchase(b: Builder, sec: str, sess: str) -> None:
    b.scope_main(sec, sess)
    b.open(sec, sess, "/asset/purchase")
    b.wait(sec, sess, "p2.page")
    b.wait(sec, sess, "p2.table")


def ui_open_detail(b: Builder, sec: str, sess: str, pid_var: str = "PID") -> None:
    b.scope_main(sec, sess)
    b.open(sec, sess, "/asset/purchase/detail/${" + pid_var + "}")
    b.wait(sec, sess, "p2.detail", timeout=25000)
    b.wait_fixed(sec, sess, 700)


def ui_create_purchase(b: Builder, sec: str, case: dict, title: str,
                       lab_name: str, fund_label: str) -> None:
    b.click(sec, APPLICANT, "p2.create")
    b.wait(sec, APPLICANT, "p2.form")
    b.wait_fixed(sec, APPLICANT, 500)
    b.input(sec, APPLICANT, "p2.title", title)
    b.select(sec, APPLICANT, "p2.lab", lab_name)
    b.select(sec, APPLICANT, "p2.fund", fund_label)
    b.input(sec, APPLICANT, "p2.purpose", f"{title} 用途：本科实验教学设备更新")
    b.input(sec, APPLICANT, "p2.line_name", f"{title} 设备")
    b.input(sec, APPLICANT, "p2.line_qty", "1")
    b.input(sec, APPLICANT, "p2.line_price", f"{case['amount']:.2f}")
    b.click(sec, APPLICANT, "p2.total")     # 失焦提交 el-input-number 的 change
    b.wait_fixed(sec, APPLICANT, 400)
    if case["imported"]:
        b.click(sec, APPLICANT, "p2.line_imported")
    if case["controlled"]:
        b.click(sec, APPLICANT, "p2.line_controlled")
    b.wait_fixed(sec, APPLICANT, 400)
    assert_exact(b, sec, APPLICANT, "p2.total", amount_text(case["amount"]))
    b.click(sec, APPLICANT, "p2.save")
    b.wait(sec, APPLICANT, "p2.form", kind="hidden", timeout=25000)
    b.wait_fixed(sec, APPLICANT, 1200)


def ui_approve(b: Builder, sec: str, sess: str, code_var: str, node: str, comment: str) -> None:
    b.scope_main(sec, sess)
    b.open(sec, sess, "/asset/approval")
    b.wait(sec, sess, "p2.appr.page")
    b.scope_css(sec, sess, 'tr:has-text("${' + code_var + '}")', timeout=25000)
    b.wait(sec, sess, "p2.appr.approve")
    b.click(sec, sess, "p2.appr.approve")
    b.scope_dialog(sec, sess, "审批通过")
    b.wait(sec, sess, "p2.appr.form")
    # 弹窗里的「当前节点」是服务端给的 nodeCode → 这一断言证明点开的就是期望节点
    b.assert_text(sec, sess, "p2.appr.form", NODE_LABELS[node])
    b.input(sec, sess, "p2.appr.comment", comment)
    b.click(sec, sess, "p2.appr.submit")
    b.scope_main(sec, sess)
    b.wait(sec, sess, "p2.appr.form", kind="hidden", timeout=25000)
    b.wait_fixed(sec, sess, 800)


def db_route(b: Builder, sec: str, case: dict) -> None:
    expected = ",".join(case["route"])
    b.db(sec,
         "select group_concat(t.node_code order by t.node_index) as c "
         "from asset_approval_task t join asset_approval_instance i on i.instance_id = t.instance_id "
         "where i.business_id = :P", [f"c={expected}"], ["P=PID"],
         name=f"route_{case['key']}")


def db_current_node(b: Builder, sec: str, case: dict, node: str | None) -> None:
    if node is None:
        b.db(sec, "select case when p.status = 'APPROVED' and p.current_task_id is null "
                  "then 1 else 0 end as c from asset_purchase p where p.purchase_id = :P",
             ["c=1"], ["P=PID"], name=f"final_state_{case['key']}")
        return
    # 占位符右侧只能是**已存在的运行变量名**；`N=FUND_OWNER` 会被当成变量去解析并报
    # VARIABLE_MISSING（task 253 step 73 实测）。节点码来自用例常量，直接内联进 SQL。
    b.db(sec,
         "select case when t.node_code = '" + node + "' and i.status = 'IN_REVIEW' "
         "and t.node_index = i.current_node_index then 1 else 0 end as c "
         "from asset_purchase p join asset_approval_instance i on i.business_id = p.purchase_id "
         "join asset_approval_task t on t.instance_id = i.instance_id "
         "where p.purchase_id = :P and t.node_code = '" + node + "'",
         ["c=1"], ["P=PID"], name=f"current_{case['key']}_{node}")


# ---------------------------------------------------------------- 用例
def build_case(mark: str, elements: dict[str, int], facts: dict[str, Any]) -> Builder:
    b = Builder(mark, elements, db_session=DB_SESSION)
    lab = facts["lab"]
    cases = facts["cases"]
    lab_name = str(lab["lab_name"])
    fund_label = str(lab["fund_label"])

    # ============================================================ 板块 0：策略哨兵
    sec = "0 策略与夹具（库值哨兵）"
    b.login(sec, APPLICANT)
    # 每一步动作之前会话必须先 LOGIN（平台按 LOGIN 建 context，OPEN/CLICK 不会自动登录）
    for alias in ("lab_manager01", "dual", "finance", "appr101", "schappr", "clerk101"):
        b.login(sec, alias)
    ui_open_purchase(b, sec, APPLICANT)
    fingerprint_sql = (
        "select concat(policy_key, '|', policy_version, '|', argument_threshold, '|', "
        "school_threshold, '|', argument_for_imported, '|', argument_for_controlled, '|', "
        "require_school_for_imported, '|', require_school_for_controlled, '|', nodes) as fp "
        "from asset_approval_policy where business_type = 'PURCHASE' and status = '0' "
        "order by policy_version desc limit 1")
    b.pick(sec, fingerprint_sql, ["POLICY_FP=fp"], name="pick_policy_fp")
    # 策略漂移就红在第一步：阈值/开关/节点顺序任一变化都必须重建用例，不能拿旧数字测新规则
    b.db(sec, fingerprint_sql, [f"fp={facts['fingerprint']}"], name="policy_unchanged")
    # 实验室/经费：实验室负责人名下（必要性节点责任人才落得到 lab_manager01），经费同学院
    b.pick(sec,
           "select l.lab_id as labId, l.lab_name as labName, l.college_id as collegeId, "
           "f.project_id as projectId "
           "from asset_lab l join sys_user u on u.user_id = l.manager_user_id "
           "join asset_fund_project f on f.college_id = l.college_id and f.status = 'ACTIVE' "
           f"where u.user_name = '{facts['logins']['lab_manager01']}' "
           "and l.status = '0' and l.del_flag = '0' "
           "order by l.lab_id, f.project_id limit 1",
           ["LAB_ID=labId", "LAB_NAME=labName", "COLLEGE=collegeId", "FUND_ID=projectId"],
           name="pick_fixture")
    # 论证组：组长 dual（学院审批、college 1 有读范围）、组员 lab_manager01（可读详情、非申请人/经办）
    # 账号登录名直接写进 SQL：它们是文档里公开的演示账号名，口令不在 SQL、证据、日志里。
    logins = facts["logins"]
    b.pick(sec,
           "select (select user_id from sys_user where user_name = "
           f"'{logins['teacher01']}') as t, "
           "(select user_id from sys_user where user_name = "
           f"'{logins['dual']}') as c, "
           "(select user_id from sys_user where user_name = "
           f"'{logins['lab_manager01']}') as m, "
           "(select user_id from sys_user where user_name = "
           f"'{logins['clerk101']}') as o",
           ["T_UID=t", "C_UID=c", "M_UID=m", "ORG_UID=o"], name="pick_uids")
    b.db(sec, "select case when (select count(*) from sys_user where user_name = "
              f"'{logins['teacher01']}') = 1 then 1 else 0 end as c",
         ["c=1"], name="applicant_exists")

    for case in cases:
        key = case["key"]
        title = f"{mark} {key} {case['label']}"
        sec = f"{key} {case['label']}"
        b.scope_main(sec, APPLICANT)
        ui_open_purchase(b, sec, APPLICANT)
        ui_create_purchase(b, sec, case, title, lab_name, fund_label)
        # PICK_DATA 只能取 JSON 可序列化的列：`total_amount` 是 DECIMAL，取进变量会写进
        # step_result.evidence，`json.dumps` 抛 `Object of type Decimal is not JSON serializable`
        # → 整条用例 CASE_EXECUTION_ERROR（2026-12-09 task 203 step 39 实测）。金额一律用
        # `cast(... as char)` 在 SQL 里比，或让断言只回 int。
        b.pick(sec, "select purchase_id as pid, purchase_code as code "
                    "from asset_purchase where " + sql_has_mark("title", title) +
               " order by purchase_id desc limit 1",
               ["PID=pid", "PID_CODE=code"], name=f"pick_{key}")
        b.db(sec, "select count(*) as c from asset_purchase where " + sql_has_mark("title", title),
             ["c=1"], name=f"single_{key}")
        # :NAME 的右侧必须是**已存在的运行变量名**，不能塞字面量（首跑 step 41 因此
        # VARIABLE_MISSING）；金额字面量直接拼进 SQL（值来自构建期策略计算，非用户输入）。
        b.db(sec, "select case when cast(total_amount as char) = '"
                  + f"{case['amount']:.2f}" + "' then 1 else 0 end as c "
                  "from asset_purchase where purchase_id = :P",
             ["c=1"], ["P=PID"], name=f"db_total_{key}")
        ui_open_detail(b, sec, APPLICANT)
        b.assert_text(sec, APPLICANT, "p2.status", "草稿")
        b.click(sec, APPLICANT, "p2.detail_submit")
        b.wait_fixed(sec, APPLICANT, 600)
        b.click(sec, APPLICANT, "p2.confirm")
        b.wait_fixed(sec, APPLICANT, 2000)
        b.assert_text(sec, APPLICANT, "p2.status", "审批中")
        # 页面标记（是否需论证 / 是否需校级 / 后续节点 / 当前节点）
        b.assert_text(sec, APPLICANT, "p2.need_argument", "是" if case["needArgument"] else "否")
        b.assert_text(sec, APPLICANT, "p2.need_school", "是" if case["needSchool"] else "否")
        first_label = NODE_LABELS[case["route"][0]]
        b.assert_text(sec, APPLICANT, "p2.current_node", first_label)
        waiting = " → ".join(NODE_LABELS[node] for node in case["route"][1:]) or "—"
        b.assert_text(sec, APPLICANT, "p2.waiting", waiting)
        if case["imported"]:
            b.assert_text(sec, APPLICANT, "p2.detail_lines", "进口")
        if case["controlled"]:
            b.assert_text(sec, APPLICANT, "p2.detail_lines", "受控")
        if not case["imported"] and not case["controlled"]:
            # 页面「进口/受控」列没有标签时显示「—」：positive 断言「该列是 —」，负向由库断言兜住
            b.assert_text(sec, APPLICANT, "p2.detail_lines", "—")
            b.db(sec, "select case when l.imported = 0 and l.controlled = 0 then 1 else 0 end as c "
                      "from asset_purchase_line l join asset_purchase_version v "
                      "on v.version_id = l.version_id where v.purchase_id = :P",
                 ["c=1"], ["P=PID"], name=f"flags_db_{key}")
        if case["needArgument"]:
            b.wait(sec, APPLICANT, "p2.argument_panel")
        db_route(b, sec, case)

        if case["walk"] != "full":
            # 边界笔：只钉「服务端路由 + 页面标记」，不重复 B2 的整条路由
            # 1/0 同样会被当成变量名解析（VARIABLE_MISSING），布尔位直接内联。
            # 列名以 DDL 为准：asset_purchase 上是 argument_required / school_required
            # （task 254 step 352 报 Unknown column 'p.need_argument'）。
            b.db(sec, "select case when p.argument_required = "
                      + ("1" if case["needArgument"] else "0")
                      + " and p.school_required = " + ("1" if case["needSchool"] else "0")
                      + " then 1 else 0 end as c from asset_purchase p where p.purchase_id = :P",
                 ["c=1"], ["P=PID"], name=f"flags_{key}")
            continue

        # ---- 逐节点（含第一个节点）：必要性 → 经费负责人 → 财务 → 学院（→ 论证 → 校级）----
        # 提交后当前节点就是 route[0]，它同样要在页面点通过；跳过它会让后面每个节点都错位
        # （task 211 step 62 SCOPE_NOT_FOUND 的根因：teacher01 待办里当然没有「实验室必要性」）。
        for index, node in enumerate(case["route"]):
            if node == "ARGUMENT":
                ui_argument_node(b, sec, case, mark)
            else:
                ui_approve(b, sec, NODE_ALIASES[node], "PID_CODE", node,
                           f"{mark} 页面验收：{NODE_LABELS[node]} 通过")
            if index + 1 < len(case["route"]):
                db_current_node(b, sec, case, case["route"][index + 1])
            else:
                db_current_node(b, sec, case, None)
                b.scope_main(sec, APPLICANT)
                ui_open_detail(b, sec, APPLICANT)
                b.assert_text(sec, APPLICANT, "p2.status", "已批准")
                if not case["needSchool"]:
                    # 校级边界负向：页面后续节点已是「—」，库里也没有 SCHOOL 任务（双证）
                    b.assert_text(sec, APPLICANT, "p2.waiting", "—")
                    b.db(sec, "select count(*) as c from asset_approval_task t "
                              "join asset_approval_instance i on i.instance_id = t.instance_id "
                              "where i.business_id = :P and t.node_code = 'SCHOOL'",
                         ["c=0"], ["P=PID"], name=f"no_school_node_{key}")
                else:
                    b.db(sec, "select count(*) as c from asset_approval_task t "
                              "join asset_approval_instance i on i.instance_id = t.instance_id "
                              "where i.business_id = :P and t.node_code = 'SCHOOL'",
                         ["c=1"], ["P=PID"], name=f"school_node_{key}")
    return b


def ui_argument_node(b: Builder, sec: str, case: dict, mark: str) -> None:
    """论证节点：组未组建不可批 → 组建后未全员表态不可批 → 全员表态后组长结论。"""
    key = case["key"]
    # 1) 组未组建：ARGUMENT 任务没有任何指派人（服务端留空），组长在待办里根本拿不到它
    b.db(sec, "select case when t.status = 'PENDING' and t.assignee_user_id is null "
              "then 1 else 0 end as c from asset_approval_task t "
              "join asset_approval_instance i on i.instance_id = t.instance_id "
              "where i.business_id = :P and t.node_code = 'ARGUMENT'",
         ["c=1"], ["P=PID"], name=f"argument_unassigned_{key}")
    # 2) 经办组建论证组（组长 dual + 组员 lab_manager01）——组队弹窗已在 P2 收尾/页面探针覆盖，
    #    这里用同一受控接口，避免在 Worker 里维护一组脆弱的弹窗行内选择器
    b.req(ORGANIZER, sec, "POST", "/dev-api/asset/purchases/${PID}/argument/members",
          '{"members": [{"userId": ${C_UID}, "memberRole": "CHAIR"},'
          ' {"userId": ${M_UID}, "memberRole": "MEMBER"}], "version": 0,'
          ' "idempotencyKey": "' + mark + '-arg-' + key + '"}',
          "ARG_FORM_RESP")
    b.expect_path(ORGANIZER, sec, "/argument/members", "code", "200", "POST", status=200)
    b.db(sec, "select case when a.status = 'READY' and a.chair_user_id = :C "
              "and (select count(*) from asset_argument_member m where m.argument_id = a.argument_id) = 2 "
              "then 1 else 0 end as c from asset_purchase_argument a "
              "where a.purchase_id = :P", ["c=1"],
         ["P=PID", "C=C_UID"], name=f"argument_ready_{key}")
    # 3) 未全员表态：组长点通过不推进（页面点，DB 断言；页面 axios 的 409 只有通用提示）
    b.scope_main(sec, "dual")
    ui_approve_expect_blocked(b, sec, "dual", "PID_CODE", "ARGUMENT",
                             f"{mark} 论证结论（未全员表态）")
    b.db(sec, "select case when t.status = 'PENDING' and a.status = 'READY' then 1 else 0 end as c "
              "from asset_approval_task t "
              "join asset_approval_instance i on i.instance_id = t.instance_id "
              "join asset_purchase_argument a on a.version_id = i.version_id "
              "where i.business_id = :P and t.node_code = 'ARGUMENT'",
         ["c=1"], ["P=PID"], name=f"argument_not_concluded_{key}")
    # 4) 组员 + 组长各自提交意见（页面）
    b.scope_main(sec, ARGUMENT_MEMBER)
    ui_open_detail(b, sec, ARGUMENT_MEMBER)
    b.wait(sec, ARGUMENT_MEMBER, "p2.argument_panel")
    b.click(sec, ARGUMENT_MEMBER, "p2.argument_opinion")
    b.wait(sec, ARGUMENT_MEMBER, "p2.argument_opinion_text")
    b.input(sec, ARGUMENT_MEMBER, "p2.argument_opinion_text",
            f"{mark} 组员意见：技术可行，建议分两批到货")
    b.click(sec, ARGUMENT_MEMBER, "p2.argument_opinion_save")
    b.wait_fixed(sec, ARGUMENT_MEMBER, 1500)
    b.scope_main(sec, "dual")
    ui_open_detail(b, sec, "dual")
    b.wait(sec, "dual", "p2.argument_panel")
    b.click(sec, "dual", "p2.argument_opinion")
    b.wait(sec, "dual", "p2.argument_opinion_text")
    b.input(sec, "dual", "p2.argument_opinion_text", f"{mark} 组长意见：必要性成立，同意购置")
    b.click(sec, "dual", "p2.argument_opinion_save")
    b.wait_fixed(sec, "dual", 1500)
    b.db(sec, "select case when (select count(*) from asset_argument_member m "
              "where m.argument_id = a.argument_id and m.opinion is not null) = 2 then 1 else 0 end as c "
              "from asset_purchase_argument a where a.purchase_id = :P",
         ["c=1"], ["P=PID"], name=f"argument_opinions_{key}")
    # 5) 组长结论通过（页面）
    ui_approve(b, sec, "dual", "PID_CODE", "ARGUMENT",
               f"{mark} 论证结论：通过（全员已表态）")
    b.db(sec, "select case when a.status = 'CONCLUDED' and a.conclusion = 'PASS' then 1 else 0 end as c "
              "from asset_purchase_argument a where a.purchase_id = :P",
         ["c=1"], ["P=PID"], name=f"argument_concluded_{key}")


def ui_approve_expect_blocked(b: Builder, sec: str, sess: str, code_var: str, node: str,
                              comment: str) -> None:
    b.scope_main(sec, sess)
    b.open(sec, sess, "/asset/approval")
    b.wait(sec, sess, "p2.appr.page")
    b.scope_css(sec, sess, 'tr:has-text("${' + code_var + '}")', timeout=25000)
    b.wait(sec, sess, "p2.appr.approve")
    b.click(sec, sess, "p2.appr.approve")
    b.scope_dialog(sec, sess, "审批通过")
    b.wait(sec, sess, "p2.appr.form")
    b.assert_text(sec, sess, "p2.appr.form", NODE_LABELS[node])
    b.input(sec, sess, "p2.appr.comment", comment)
    b.click(sec, sess, "p2.appr.submit")
    b.wait_fixed(sec, sess, 1800)


# ---------------------------------------------------------------- 清理
def cleanup(mark: str, env_code: str, apply: bool) -> dict[str, Any]:
    client = SutClient(load_runtime_env(env_code))
    prefix = mark + "%"
    counts = {
        "purchase": int(client.db_scalar(
            "SELECT COUNT(*) FROM asset_purchase WHERE title LIKE %s", (prefix,)) or 0),
        "task": int(client.db_scalar(
            "SELECT COUNT(*) FROM asset_approval_task t JOIN asset_approval_instance i "
            "ON i.instance_id=t.instance_id JOIN asset_purchase p ON p.purchase_id=i.business_id "
            "WHERE p.title LIKE %s", (prefix,)) or 0),
        "argument": int(client.db_scalar(
            "SELECT COUNT(*) FROM asset_purchase_argument a JOIN asset_purchase p "
            "ON p.purchase_id=a.purchase_id WHERE p.title LIKE %s", (prefix,)) or 0),
    }
    if not apply:
        return {"mark": mark, "env": env_code, "dryRun": True, "before": counts,
                "note": "加 --apply 才真删（先存证据后清理）"}
    run_key = mark.replace("AI_AUTO_TEST_AREDESIGN_", "")
    pf = PurchaseFixture(client, run_key)
    result = pf.cleanup()
    result.update({"mark": mark, "env": env_code, "before": counts,
                   "after": {
                       "purchase": int(client.db_scalar(
                           "SELECT COUNT(*) FROM asset_purchase WHERE title LIKE %s", (prefix,)) or 0),
                   }})
    return result


# ---------------------------------------------------------------- main
def main() -> None:
    parser = argparse.ArgumentParser(description="P2-02 购置门槛 Worker 用例（写入型）")
    parser.add_argument("--env", default="env_a", help="构建期读取策略/账号的环境（默认 env_a）")
    parser.add_argument("--mark", default=None, help="复用/指定 MARK（默认新生成）")
    parser.add_argument("--no-submit", action="store_true", help="只建/更新用例与任务，不提交")
    parser.add_argument("--submit", action="store_true", help="建完后提交任务（需要 Worker 空转）")
    parser.add_argument("--submit-task", type=int, default=None, help="提交一个已建好的任务")
    parser.add_argument("--cleanup", action="store_true", help="按 MARK 清理（默认 dry-run）")
    parser.add_argument("--apply", action="store_true", help="清理时真删")
    args = parser.parse_args()

    if args.cleanup:
        if not args.mark:
            raise SystemExit("--cleanup 需要 --mark（避免误删）")
        print(json.dumps(cleanup(args.mark, args.env, args.apply),
                         ensure_ascii=False, indent=2, default=str))
        return

    mark = args.mark or (MARK_PREFIX + f"{secrets.randbelow(10 ** 6):06d}")
    conn = connect_env(args.env)
    try:
        facts = read_facts(conn)
    finally:
        conn.close()
    print("[facts]", json.dumps({
        "mark": mark,
        "env": args.env,
        "policyFingerprint": facts["fingerprint"],
        "lab": facts["lab"],
        "users": facts["users"],
        "cases": [{k: (str(v) if isinstance(v, Decimal) else v) for k, v in case.items()}
                  for case in facts["cases"]],
    }, ensure_ascii=False, default=str))

    aliases = sorted({APPLICANT, ORGANIZER, ARGUMENT_MEMBER, "dual", "lab_manager01",
                      "finance", "appr101", "schappr"})
    creds = p8.resolve_credentials(aliases)
    ensured = p8.ensure_identities(creds)
    pages = ensure_pages()
    elements = ensure_elements(pages)
    case_id = ensure_case()
    print("pages", len(pages), "elements", len(elements), "identities", len(ensured))

    builder = build_case(mark, elements, facts)
    p8.put_steps(case_id, builder.steps)
    info = p8.preflight(case_id)
    print(f"case id={case_id} steps={len(builder.steps)} ui={info['uiSteps']} "
          f"keywords={json.dumps(info['keywordCounts'], ensure_ascii=False)}")
    print("preflight", json.dumps(info, ensure_ascii=False))
    print("mark", mark)

    task_id = p8.create_task([case_id])
    print("task", task_id, "(已建，未提交；冻结发生在 submit)")

    EVIDENCE.mkdir(parents=True, exist_ok=True)
    path = EVIDENCE / f"worker-p2-threshold-case{case_id}-task{task_id}-preflight.json"
    path.write_text(json.dumps({"mark": mark, "env": args.env, "caseId": case_id,
                                "taskId": task_id, "preflight": info,
                                "facts": {k: (str(v) if isinstance(v, Decimal) else v)
                                          for k, v in facts.items()}},
                               ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    print("preflight-evidence", str(path))

    if args.submit_task:
        p8.ensure_env_free()
        p8.do_submit(args.submit_task)
        print("submitted", args.submit_task)
        return
    if not args.submit or args.no_submit:
        print("未提交（--no-submit）。提交前确认环境池 FREE 且没有其它探针在同一库上跑。")
        return
    p8.ensure_env_free()
    p8.do_submit(task_id)
    print("submitted", task_id)


if __name__ == "__main__":
    main()
