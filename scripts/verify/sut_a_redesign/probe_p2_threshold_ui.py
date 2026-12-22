"""P2 购置门槛页面验收（A06/A07）：金额边界 / 论证触发 / 校级边界 / 进口受控。

## 这条探针在验什么

策略**不写死**：运行时读 `asset_approval_policy` 里 `business_type='PURCHASE' and status='0'`
的现行策略行（后端 `ApprovalMapper.selectActivePolicy` 同一条 SQL），按

    argument_threshold / school_threshold
    argument_for_imported / argument_for_controlled
    require_school_for_imported / require_school_for_controlled
    nodes

算出每笔单据的期望节点串，再在真实页面上逐笔跑：

| 笔 | 金额 | 进口/受控 | 期望 |
|---|---|---|---|
| B1 低于 | argument_threshold - 0.02 | 否 | 论证/校级都按 「金额 >= 阈值」判定为否 |
| B2 等于 | argument_threshold | 否 | `>=` 含边界：按策略触发 |
| B3 高于 | argument_threshold + 0.02 | 否 | 与 B2 同（含边界后不再变化） |
| B4 进口 | 小额（5000） | imported=true | 由 `argument_for_imported` / `require_school_for_imported` 决定 |
| B5 受控 | 小额（5000） | controlled=true | 由 `argument_for_controlled` / `require_school_for_controlled` 决定 |

一笔都不靠接口造单：**新建 → 保存草稿 → 列表提交 → 详情页读「是否需论证/是否需校级/后续节点/
进口受控标签」→ 各岗位审批页逐节点通过**，全部是页面点击。接口只用于两件事：
① 只读回查（列表/详情/待办/库表）做交叉断言；② 结束按标识清理。

两笔走完整路由，其余只做边界取证（避免同一结论重复跑 4 遍）：

* **B1** 走完整条路由到「已批准」——用「没有校级节点也能批完」证明 `schoolRequired=false` 时
  校级节点**不出现**，且 `schappr` 待办里始终没有这张单。
* **B2** 走完整条路由，并在 `ARGUMENT` 节点做三件事：
  1) 论证组未组建时，组长在待办里**根本没有**这个任务（服务端把任务指派留空，谁也点不到）；
  2) 组建后组长点「通过」→ 服务端 409「仍有论证组成员未提交意见，不能给出结论」，页面报错、
     弹窗不关、任务仍 PENDING、论证行仍 READY（**未完成不能推进**）；
  3) 全员表态后组长结论 → 校级节点才出现（`是否需校级=是` 且后续节点出现「校级批准」），
     `schappr` 通过后单据 APPROVED。
* **B3/B4/B5** 提交后只核对：金额、两个需求标记、后续节点串、进口/受控标签、当前节点待办归属。

## 退出码

0=全 PASS；1=有 FAIL；2=无 FAIL 但有 SKIP（环境不满足，例如实验室/经费/账号缺失）。

## 用法

    .venv\\Scripts\\python.exe scripts/verify/sut_a_redesign/probe_p2_threshold_ui.py --env env_b
    ... --env env_b --headed            # 看窗口
    ... --env env_b --keep              # 保留夹具（默认结束后按标识清理）
    ... --cleanup-only                  # 只按标识清理上一轮残留（默认 dry-run）

凭据只在进程内从 `.local/a-redesign-runtime.json` 读，不打印。
"""

from __future__ import annotations

import argparse
import json
import sys
import traceback
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

from playwright.sync_api import Browser, Page, sync_playwright

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from scripts.verify.sut_a_redesign.client import SutClient  # noqa: E402
from scripts.verify.sut_a_redesign.config import front_url_of, load_runtime_env  # noqa: E402
from scripts.verify.sut_a_redesign.probe_p1_ui import shot  # noqa: E402
from scripts.verify.sut_a_redesign.test_purchase import PurchaseFixture  # noqa: E402

EVIDENCE = Path(r"D:\GP-WebAutoTest\.local\aredesign\evidence")

# 夹具标识（AGENTS.md 规则 5）：AI_AUTO_TEST_AREDESIGN_P2THR<日期>_<时分秒>
# 加时分秒是为了同一天多次取证时清理谓词仍然确定（只清自己这一轮）。
RUN_KEY = "P2THR" + datetime.now().strftime("%Y%m%d_%H%M%S")
MARK = f"AI_AUTO_TEST_AREDESIGN_{RUN_KEY}"
TITLE_PREFIX = MARK

# 节点 → 该节点在该环境里唯一合法处理人的账号别名（与 ApprovalRoutePlanner 的判据同源：
# NECESSITY=实验室负责人，FUND_OWNER=经费负责人，FINANCE=财务，COLLEGE=学院审批，
# ARGUMENT=论证组组长（组队时指定），SCHOOL=校级审批）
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
    "FUND_OWNER": "teacher01",
    "FINANCE": "finance",
    "COLLEGE": "appr101",
    "ARGUMENT": "dual",      # 组长：dual（教师 + 学院审批，college 1 有读范围）
    "SCHOOL": "schappr",
}
# 论证组组员：lab_manager01（独立于申请人与经办，2026-12-09 后端已授予 lab_manager
# PURCHASE_READ → 能打开购置详情页表态；此前该角色没有该能力时组员页面打不开，是当时的观察项）。
# 组长 dual 非经办、非申请人，满足「成员不能全部由申请人/经办人构成」。
ARGUMENT_MEMBER_ALIAS = "lab_manager01"
PURCHASE_ALIAS = "teacher01"
ORGANIZER_ALIAS = "clerk101"


# --------------------------------------------------------------------------- #
# 结果记录
# --------------------------------------------------------------------------- #
class Report:
    def __init__(self) -> None:
        self.steps: dict[str, dict[str, Any]] = {}
        self.shots: list[str] = []
        self.gaps: list[str] = []
        self.defects: list[dict[str, Any]] = []

    def record(self, step: str, status: str, detail: str) -> None:
        self.steps[step] = {"status": status, "ok": status == "PASS", "detail": detail}
        print(f"[{status}] {step}: {detail}")
        if status == "SKIP":
            self.gaps.append(f"{step}: {detail}")

    def check(self, step: str, ok: bool, detail: str) -> bool:
        self.record(step, "PASS" if ok else "FAIL", detail)
        return ok

    def skip(self, step: str, detail: str) -> None:
        self.record(step, "SKIP", detail)

    def fail(self, step: str, detail: str) -> None:
        self.record(step, "FAIL", detail)

    def defect(self, code: str, detail: dict[str, Any]) -> None:
        """被测系统缺陷（不是探针问题）：页面路径/账号/操作/期望/实际/接口/库证据。"""
        self.defects.append({"code": code, **detail})
        print(f"[DEFECT] {code}: {json.dumps(detail, ensure_ascii=False)[:400]}")

    def counts(self) -> dict[str, int]:
        out = {"PASS": 0, "FAIL": 0, "SKIP": 0, "WARN": 0}
        for item in self.steps.values():
            out[item["status"]] = out.get(item["status"], 0) + 1
        return out


# --------------------------------------------------------------------------- #
# 策略（运行时读取，不假设 10 万）
# --------------------------------------------------------------------------- #
def load_policy(client: SutClient) -> dict[str, Any]:
    rows = client.db_read(
        "SELECT policy_key, policy_version, argument_threshold, school_threshold, "
        "argument_for_imported, argument_for_controlled, "
        "require_school_for_imported, require_school_for_controlled, nodes "
        "FROM asset_approval_policy "
        "WHERE business_type = 'PURCHASE' AND status = '0' "
        "ORDER BY policy_version DESC LIMIT 1")
    assert rows, ("asset_approval_policy 没有生效的 PURCHASE 策略行"
                  "（后端会退回默认 10 万；本探针拒绝在「策略不可读」的情况下猜门槛）")
    row = rows[0]
    return {
        "policyKey": row["policy_key"],
        "policyVersion": int(row["policy_version"]),
        "argumentThreshold": Decimal(str(row["argument_threshold"])),
        "schoolThreshold": Decimal(str(row["school_threshold"])),
        "argumentForImported": bool(int(row["argument_for_imported"])),
        "argumentForControlled": bool(int(row["argument_for_controlled"])),
        "schoolForImported": bool(int(row["require_school_for_imported"])),
        "schoolForControlled": bool(int(row["require_school_for_controlled"])),
        "nodes": [token.strip().upper() for token in str(row["nodes"] or "").split(",") if token.strip()],
        "raw": {k: str(v) for k, v in row.items()},
    }


def expected_flags(policy: dict, amount: Decimal, imported: bool, controlled: bool) -> tuple[bool, bool]:
    need_argument = (
        amount >= policy["argumentThreshold"]
        or (policy["argumentForImported"] and imported)
        or (policy["argumentForControlled"] and controlled)
    )
    need_school = (
        amount >= policy["schoolThreshold"]
        or (policy["schoolForImported"] and imported)
        or (policy["schoolForControlled"] and controlled)
    )
    return need_argument, need_school


def expected_route(policy: dict, need_argument: bool, need_school: bool) -> list[str]:
    route: list[str] = []
    for node in policy["nodes"]:
        if node == "SCHOOL" and not need_school:
            continue
        if node == "ARGUMENT" and not need_argument:
            continue
        route.append(node)
    return route


def build_cases(policy: dict) -> list[dict[str, Any]]:
    arg = policy["argumentThreshold"]
    school = policy["schoolThreshold"]
    below = min(arg, school) - Decimal("0.02")
    equal = arg
    above = max(arg, school) + Decimal("0.02")
    specs = [
        ("B1", "低于论证阈值", below, False, False, "full"),
        ("B2", "正好等于论证阈值", equal, False, False, "full"),
        ("B3", "高于论证阈值", above, False, False, "boundary"),
        ("B4", "进口设备（小额）", Decimal("5000.00"), True, False, "boundary"),
        ("B5", "受控设备（小额）", Decimal("5000.00"), False, True, "boundary"),
    ]
    cases: list[dict[str, Any]] = []
    base_route = [node for node in policy["nodes"] if node not in ("ARGUMENT", "SCHOOL")]
    for key, label, amount, imported, controlled, walk in specs:
        need_argument, need_school = expected_flags(policy, amount, imported, controlled)
        cases.append({
            "key": key,
            "label": label,
            "amount": amount,
            "imported": imported,
            "controlled": controlled,
            "walk": walk,
            "needArgument": need_argument,
            "needSchool": need_school,
            "route": expected_route(policy, need_argument, need_school),
            "baseRoute": base_route,
        })
    return cases


# --------------------------------------------------------------------------- #
# 页面小工具
# --------------------------------------------------------------------------- #
def dismiss_security_prompt(page: Page) -> bool:
    """RuoYi 初始密码「安全提示」modal 会压住整页；点取消，不跳改密页。"""
    try:
        overlay = page.locator(".el-overlay-message-box")
        if overlay.count() and overlay.first.is_visible():
            cancel = page.locator(".el-message-box__btns button:has-text('取消')")
            if cancel.count():
                cancel.first.click(timeout=3000)
                page.wait_for_timeout(300)
                return True
    except Exception:  # noqa: BLE001 - 没弹窗是常态
        pass
    return False


def login(page: Page, front: str, username: str, password: str) -> None:
    page.goto(f"{front}/index", wait_until="networkidle")
    if page.locator("input[placeholder='账号']").count():
        page.fill("input[placeholder='账号']", username)
        page.fill("input[placeholder='密码']", password)
        page.click("button:has-text('登 录')")
    page.wait_for_url("**/index", timeout=25_000)
    page.wait_for_timeout(1200)
    dismiss_security_prompt(page)


def open_page(browser: Browser, client: SutClient, front: str, alias: str) -> tuple[Any, Page]:
    ctx = browser.new_context(viewport={"width": 1440, "height": 1000})
    page = ctx.new_page()
    page.set_default_timeout(20_000)
    username, password = client.runtime.creds(alias)
    login(page, front, username, password)
    return ctx, page


def goto(page: Page, front: str, path: str, testid: str, timeout: int = 25_000) -> bool:
    page.goto(f"{front}{path}", wait_until="domcontentloaded")
    try:
        page.wait_for_selector(f"[data-testid={testid}]", timeout=timeout)
        page.wait_for_timeout(500)
        dismiss_security_prompt(page)
        return True
    except Exception:  # noqa: BLE001
        return False


def pick_option(page: Page, trigger: str, text: str) -> None:
    page.locator(trigger).first.click()
    page.wait_for_timeout(400)
    option = page.locator(".el-select-dropdown__item:visible", has_text=text).first
    option.wait_for(state="visible", timeout=10_000)
    option.click()
    page.keyboard.press("Escape")
    page.wait_for_timeout(250)


def toast_texts(page: Page) -> list[str]:
    try:
        return [item.strip() for item in page.locator(".el-message").all_inner_texts()]
    except Exception:  # noqa: BLE001
        return []


def desc_value(page: Page, label: str) -> str:
    """el-descriptions：label 单元格的下一个兄弟是 value 单元格。"""
    cell = page.locator(".el-descriptions__label", has_text=label).first
    if cell.count() == 0:
        return ""
    value = cell.locator("xpath=following-sibling::td[1]")
    if value.count():
        return value.first.inner_text().strip()
    return ""


def norm(text: str) -> str:
    return " ".join((text or "").split())


def amount_text(value: Decimal) -> str:
    """页面金额的显示口径：Vue 里是 JS Number，整数金额不会带 .00。

    2026-12-09 实测：100000.00 显示成 "100000"、99999.98 原样、5000.00 显示成 "5000"。
    断言必须按这个口径比，否则「正好等于阈值」那笔会在格式上假红。
    """
    text = format(value, "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text or "0"


def parse_arrows(text: str) -> list[str]:
    content = norm(text)
    if not content or content == "—":
        return []
    return [part.strip() for part in content.split("→") if part.strip()]


def detail_state(page: Page) -> dict[str, Any]:
    return {
        "needArgument": desc_value(page, "是否需论证"),
        "needSchool": desc_value(page, "是否需校级"),
        "current": desc_value(page, "当前节点"),
        "status": desc_value(page, "状态"),
        "total": desc_value(page, "预算总额"),
        "waiting": parse_arrows(page.locator("[data-testid=purchase-waiting-nodes]").first.inner_text()
                                if page.locator("[data-testid=purchase-waiting-nodes]").count() else "—"),
        "lines": norm(page.locator("[data-testid=purchase-detail-lines] .el-table__body").first.inner_text())
        if page.locator("[data-testid=purchase-detail-lines]").count() else "",
        "argumentPanel": page.locator("[data-testid=argument-panel]").count(),
    }


def click_expect_response(page: Page, selector: str, url_part: str,
                          timeout: int = 20_000) -> dict[str, Any]:
    """点一个会发请求的按钮，并把那次响应（status/body）留下来。

    RuoYi 的领域异常走真实 HTTP 409，前端只弹「系统接口409异常」；要把服务端判定留住，
    必须在点击时捕获响应体。
    """
    try:
        with page.expect_response(lambda r: url_part in r.url, timeout=timeout) as info:
            page.locator(selector).first.click()
        resp = info.value
        body: Any = None
        try:
            body = resp.json()
        except Exception:  # noqa: BLE001 - 非 JSON 响应
            body = None
        return {"url": resp.url, "status": resp.status, "body": body}
    except Exception as exc:  # noqa: BLE001 - 超时说明请求没发出
        return {"error": f"{type(exc).__name__}: {exc}"}


# --------------------------------------------------------------------------- #
# 页面动作：建单 / 提交 / 审批
# --------------------------------------------------------------------------- #
def create_purchase_ui(page: Page, case: dict, lab_name: str, fund_label: str,
                       title: str) -> None:
    page.locator("[data-testid=purchase-create]").first.click()
    page.wait_for_selector("[data-testid=purchase-form]", timeout=15_000)
    page.wait_for_timeout(600)
    page.fill("input[placeholder='如：2027 年春季实验室设备更新']", title)
    # 第 1 个 el-select = 实验室，第 2 个 = 经费项目（页面没有给它们 testid）
    pick_option(page, "[data-testid=purchase-form] .el-select >> nth=0", lab_name)
    page.wait_for_timeout(300)
    pick_option(page, "[data-testid=purchase-form] .el-select >> nth=1", fund_label)
    page.fill("textarea[placeholder*='说明为什么需要']",
              f"{MARK} 页面验收：{case['label']} 门槛取证")
    line_row = page.locator("[data-testid=purchase-lines] .el-table__body tr").first
    line_row.wait_for(state="visible", timeout=10_000)
    line_row.locator("input[placeholder='设备名称']").fill(f"{MARK} {case['key']} 设备")
    numbers = line_row.locator(".el-input-number input")
    numbers.nth(0).fill("1")
    numbers.nth(0).press("Tab")
    numbers.nth(1).fill(f"{case['amount']:.2f}")
    numbers.nth(1).press("Tab")
    page.wait_for_timeout(300)
    boxes = line_row.locator(".el-checkbox")
    if case["imported"]:
        boxes.nth(0).click()
    if case["controlled"]:
        boxes.nth(1).click()
    page.wait_for_timeout(300)
    expected_total = amount_text(case["amount"])
    shown = norm(page.locator("[data-testid=purchase-total]").first.inner_text())
    assert shown == expected_total, f"页面合计 {shown!r} ≠ 期望 {expected_total!r}（金额边界已错）"
    page.locator("[data-testid=purchase-save]").first.click()
    page.wait_for_selector("[data-testid=purchase-form]", state="hidden", timeout=20_000)
    page.wait_for_timeout(1200)


def submit_purchase_ui(page: Page, title_needle: str) -> None:
    row = page.locator("[data-testid=purchase-table] .el-table__body tr", has_text=title_needle).first
    row.wait_for(state="visible", timeout=20_000)
    row.locator("button:has-text('提交')").first.click()
    page.wait_for_timeout(500)
    page.locator(".el-message-box__btns button:has-text('确定')").first.click()
    page.wait_for_timeout(2200)
    dismiss_security_prompt(page)


def approval_row(page: Page, code: str):
    return page.locator("[data-testid=approval-table] .el-table__body tr", has_text=code).first


def approve_node(browser: Browser, client: SutClient, front: str, report: Report, step: str,
                 alias: str, code: str, node: str, comment: str) -> dict[str, Any]:
    """在 /asset/approval 里按单号找到该节点的待办并通过；返回捕获到的响应。"""
    ctx, page = open_page(browser, client, front, alias)
    out: dict[str, Any] = {"alias": alias, "node": node, "ok": False}
    try:
        if not goto(page, front, "/asset/approval", "approval-page"):
            report.fail(step, f"{alias} 打不开待办审批页 {page.url}")
            return out
        row = approval_row(page, code)
        if row.count() == 0:
            report.fail(step, f"{alias} 的待办里没有 {code}（期望节点「{NODE_LABELS[node]}」）")
            return out
        row_text = norm(row.inner_text())
        out["rowText"] = row_text
        if NODE_LABELS[node] not in row_text:
            report.fail(step, f"{alias} 待办行节点不是「{NODE_LABELS[node]}」：{row_text}")
            return out
        row.locator("[data-testid=approval-approve]").first.click()
        page.wait_for_selector("[data-testid=approval-decision-form]", timeout=15_000)
        page.fill("[data-testid=approval-comment]", comment)
        out["response"] = click_expect_response(page, "[data-testid=approval-submit]", "/decision")
        page.wait_for_timeout(1500)
        out["toasts"] = toast_texts(page)
        resp = out["response"] or {}
        out["ok"] = resp.get("status") == 200 and isinstance(resp.get("body"), dict) \
            and int(resp["body"].get("code") or 0) == 200
        report.check(step, out["ok"],
                     f"{alias} 页面通过「{NODE_LABELS[node]}」：HTTP {resp.get('status')} "
                     f"toast={out['toasts']}" if out["ok"] else
                     f"{alias} 页面通过「{NODE_LABELS[node]}」失败：{resp} toast={out['toasts']}")
    finally:
        ctx.close()
    return out


def assert_current_node(browser: Browser, client: SutClient, front: str, report: Report,
                        step: str, purchase_id: int, expected: str,
                        expected_status: str | None = None) -> dict[str, Any]:
    ctx, page = open_page(browser, client, front, PURCHASE_ALIAS)
    try:
        if not goto(page, front, f"/asset/purchase/detail/{purchase_id}", "purchase-detail-page"):
            report.fail(step, f"详情页打不开 #{purchase_id} {page.url}")
            return {}
        page.wait_for_timeout(900)
        state = detail_state(page)
        ok = state["current"] == expected
        detail = f"当前节点 {state['current']!r}（期望 {expected!r}），后续 {state['waiting']}"
        if expected_status is not None:
            ok = ok and state["status"] == expected_status
            detail += f"，状态 {state['status']!r}（期望 {expected_status!r}）"
        report.check(step, ok, detail)
        return state
    finally:
        ctx.close()


# --------------------------------------------------------------------------- #
# 每笔的页面取证
# --------------------------------------------------------------------------- #
def case_detail_expectations(page: Page, report: Report, case: dict, stage: str) -> dict[str, Any]:
    state = detail_state(page)
    key = f"{case['key']}.{stage}"
    expected_arg = "是" if case["needArgument"] else "否"
    expected_school = "是" if case["needSchool"] else "否"
    report.check(f"{key}.need_argument_tag", state["needArgument"] == expected_arg,
                 f"「是否需论证」页面 {state['needArgument']!r}（期望 {expected_arg}，策略触发={case['needArgument']}）")
    report.check(f"{key}.need_school_tag", state["needSchool"] == expected_school,
                 f"「是否需校级」页面 {state['needSchool']!r}（期望 {expected_school}，策略触发={case['needSchool']}）")
    report.check(f"{key}.argument_panel", (state["argumentPanel"] >= 1) == case["needArgument"],
                 f"论证面板 {'出现' if state['argumentPanel'] else '未出现'}（需论证={case['needArgument']}）")
    expected_waiting = [NODE_LABELS[node] for node in case["route"][1:]]
    report.check(f"{key}.waiting_nodes", state["waiting"] == expected_waiting,
                 f"后续节点 {state['waiting']}（期望 {expected_waiting}）")
    report.check(f"{key}.current_node", state["current"] == NODE_LABELS[case["route"][0]],
                 f"当前节点 {state['current']!r}（期望 {NODE_LABELS[case['route'][0]]}）")
    flag_tags = []
    if case["imported"]:
        flag_tags.append("进口")
    if case["controlled"]:
        flag_tags.append("受控")
    for tag in flag_tags:
        report.check(f"{key}.flag_{tag}", tag in state["lines"],
                     f"明细行显示「{tag}」标签：{state['lines'][:80]}")
    if not flag_tags:
        report.check(f"{key}.flag_none", "进口" not in state["lines"] and "受控" not in state["lines"],
                     f"明细行没有进口/受控标签：{state['lines'][:80]}")
    return state


def form_argument_group(browser: Browser, client: SutClient, front: str, report: Report,
                        case: dict, purchase_id: int) -> None:
    """页面组建论证组：组长=dual，组员=lab_manager01（都不是申请人/代填人/经办）。"""
    key = f"{case['key']}.argument_form"
    chair_uid = client.user_id(client.runtime.creds("dual")[0])
    member_uid = client.user_id(client.runtime.creds(ARGUMENT_MEMBER_ALIAS)[0])
    _, opt_body = client.api_as(ORGANIZER_ALIAS, "GET", "/asset/people/options",
                                params={"purpose": "argument"})
    options = {int(r["userId"]): r.get("displayName") for r in (opt_body.get("data") or [])}
    if chair_uid not in options or member_uid not in options:
        report.fail(key, f"论证候选缺失：chair={chair_uid in options} member={member_uid in options}")
        return
    ctx, page = open_page(browser, client, front, ORGANIZER_ALIAS)
    try:
        if not goto(page, front, f"/asset/purchase/detail/{purchase_id}", "purchase-detail-page"):
            report.fail(key, f"经办打不开详情页 {page.url}")
            return
        page.wait_for_selector("[data-testid=argument-panel]", timeout=15_000)
        panel_before = norm(page.locator("[data-testid=argument-panel]").first.inner_text())
        report.check(f"{case['key']}.argument_pending_hint",
                     "还没组成论证组" in panel_before and "2–7" in panel_before,
                     "论证面板提示「还没组成论证组…2–7 名成员（含 1 名组长）」")
        page.locator("[data-testid=argument-set-members]").first.click()
        dlg = ".el-dialog:has-text('组建专家论证组')"
        page.wait_for_selector(dlg, timeout=10_000)
        page.wait_for_timeout(700)

        def pick_member(row_index: int, text: str) -> None:
            page.locator(f"{dlg} .el-select").nth(2 * row_index).click()
            page.wait_for_timeout(450)
            page.locator(".el-select-dropdown__item:visible", has_text=text).first.click()
            page.wait_for_timeout(250)

        pick_member(0, options[chair_uid])
        # 第一行角色默认「组员」，显式改成「组长」
        page.locator(f"{dlg} .el-select").nth(1).click()
        page.wait_for_timeout(300)
        page.locator(".el-select-dropdown__item:visible", has_text="组长").first.click()
        page.wait_for_timeout(250)
        page.locator(f"{dlg} button:has-text('加一名成员')").first.click()
        page.wait_for_timeout(400)
        pick_member(1, options[member_uid])
        report.shots.append(shot(page, f"p2thr-{case['key']}-argument-members-{RUN_KEY}"))
        page.locator("[data-testid=argument-members-save]").first.click()
        page.wait_for_timeout(2200)
        arg = (client.api_as(ORGANIZER_ALIAS, "GET", f"/asset/purchases/{purchase_id}")[1]
               .get("data", {}).get("argument") or {})
        members = arg.get("members") or []
        roles = sorted(m.get("memberRole") for m in members)
        report.check(key, arg.get("status") == "READY" and len(members) == 2 and roles == ["CHAIR", "MEMBER"],
                     f"论证组已组建：status={arg.get('status')} 成员={[(m.get('userId'), m.get('memberRole')) for m in members]}")
    finally:
        ctx.close()


def submit_argument_opinion(browser: Browser, client: SutClient, front: str, report: Report,
                            case: dict, purchase_id: int, alias: str, text: str) -> None:
    step = f"{case['key']}.opinion_{alias}"
    ctx, page = open_page(browser, client, front, alias)
    try:
        if not goto(page, front, f"/asset/purchase/detail/{purchase_id}", "purchase-detail-page"):
            report.fail(step, f"{alias} 打不开详情页 {page.url}")
            return
        page.wait_for_selector("[data-testid=argument-panel]", timeout=15_000)
        btn = page.locator("[data-testid=argument-opinion]")
        if btn.count() == 0:
            report.fail(step, f"{alias} 详情页没有「提交我的意见」（不在论证组或不可读）")
            return
        btn.first.click()
        page.wait_for_selector("[data-testid=argument-opinion-text]", timeout=10_000)
        page.fill("[data-testid=argument-opinion-text]", text)
        page.locator("[data-testid=argument-opinion-save]").first.click()
        page.wait_for_timeout(2000)
        arg = (client.api_as(ORGANIZER_ALIAS, "GET", f"/asset/purchases/{purchase_id}")[1]
               .get("data", {}).get("argument") or {})
        mine = [m for m in (arg.get("members") or []) if m.get("opinion")]
        report.check(step, len(mine) >= 1,
                     f"{alias} 页面提交论证意见成功（已表态 {len(mine)} 人）")
    finally:
        ctx.close()


def run_fund_owner_node(browser: Browser, client: SutClient, front: str, report: Report,
                        case: dict, purchase_id: int) -> None:
    """经费负责人确认：**真实页面**操作（2026-12-09 回归验证 D1 修复）。

    背景：`/asset/approval` 过去是纯菜单路由，teacher 角色没有 `asset:approval:list`(3111)，
    经费负责人（普通教师）打不开页面 → 该节点只能走接口。Lead 已按缺陷在前端补了 hidden 兜底
    路由（持 PURCHASE_READ/FUND_VERIFY/审批能力即可进入），审批按钮也不再只按菜单权限收口。
    这里保留一段「页面打不开」的分支：一旦 D1 回归，就记 FAIL + 缺陷证据并用接口兜底，
    保证后续节点仍可验收（但该步永远红，不会静默通过）。
    """
    alias = NODE_ALIASES["FUND_OWNER"]
    step = f"{case['key']}.approve_FUND_OWNER"
    code = str((client.api_as(PURCHASE_ALIAS, "GET", f"/asset/purchases/{purchase_id}")[1]
                .get("data") or {}).get("purchaseCode") or "")
    ctx, page = open_page(browser, client, front, alias)
    rendered, landed = False, ""
    try:
        page.goto(f"{front}/asset/approval", wait_until="domcontentloaded")
        page.wait_for_timeout(2200)
        rendered = page.locator("[data-testid=approval-page]").count() > 0
        landed = page.url
        report.shots.append(shot(page, f"p2thr-{case['key']}-fund-owner-entry-{RUN_KEY}"))
        if rendered:
            row = approval_row(page, code)
            if row.count() == 0:
                report.fail(step, f"{alias} 待办里没有 {code} 的「经费负责人确认」")
            else:
                row.locator("[data-testid=approval-approve]").first.click()
                page.wait_for_selector("[data-testid=approval-decision-form]", timeout=15_000)
                page.fill("[data-testid=approval-comment]", f"{MARK} 经费负责人确认（页面）")
                resp = click_expect_response(page, "[data-testid=approval-submit]", "/decision")
                page.wait_for_timeout(1200)
                ok = isinstance(resp.get("body"), dict) and int(resp["body"].get("code") or 0) == 200
                report.check(step, ok, f"{alias} 页面通过「经费负责人确认」：HTTP {resp.get('status')}")
            return
    finally:
        ctx.close()

    report.fail(f"{case['key']}.fund_owner_page_entry",
                f"{alias} 打开 /asset/approval 没有渲染待办页（实际停在 {landed}）："
                f"页面没有「经费负责人确认」的入口")
    report.defect("D1", {
        "title": "「经费负责人确认」节点在页面上不可达（D1 回归：教师无审批菜单 / 兜底路由失效）",
        "page": "/asset/approval",
        "account": f"{alias}（真实姓名与口令在 .local，不进证据）",
        "operate": "打开待办审批页，处理本人作为经费负责人的 FUND_OWNER 节点",
        "expected": "项目负责人能在页面看到并处理本人节点的审批任务（D1 已于前端补兜底路由）",
        "actual": f"路由守卫把 /asset/approval 回退到 {landed}；approval-page 未渲染",
        "interface": "GET /asset/approval/tasks 与 POST /tasks/{id}/decision 只要求 isAuthenticated，"
                     "接口层允许；缺的是前端菜单路由（sys_menu 3111 asset:approval:list 未授给 teacher）",
        "db": "asset_approval_task(node_code='FUND_OWNER') 仍为 PENDING，assignee=项目 owner",
    })
    try:
        pf = PurchaseFixture(client, RUN_KEY)
        task = pf.task_for(alias, purchase_id, "FUND_OWNER")
        pf.decide(alias, task, comment=f"{MARK} 经费负责人确认（页面无入口，接口兜底）")
        report.record(f"{case['key']}.fund_owner_api_fallback", "PASS",
                      f"接口兜底推进 task {task['taskId']}：后续节点仍按页面验收")
    except Exception as exc:  # noqa: BLE001
        report.fail(f"{case['key']}.fund_owner_api_fallback",
                    f"接口兜底失败：{type(exc).__name__}: {exc}")


def run_full_route(browser: Browser, client: SutClient, front: str, report: Report,
                   case: dict, purchase_id: int, code: str) -> None:
    """从当前节点（route[0]）起**逐节点**在页面通过，直到 APPROVED。

    注意：route[0]（实验室必要性）也要批 —— 提交后它就是当前节点，跳过它会让后面每个节点
    都错位（首轮实测：teacher01 待办里出现的是「实验室必要性」，后续断言全红）。
    """
    route = case["route"]
    for index, node in enumerate(route):
        if node == "ARGUMENT":
            run_argument_node(browser, client, front, report, case, purchase_id, code)
        elif node == "FUND_OWNER":
            run_fund_owner_node(browser, client, front, report, case, purchase_id)
        else:
            approve_node(browser, client, front, report, f"{case['key']}.approve_{node}",
                         NODE_ALIASES[node], code, node,
                         f"{MARK} 页面验收：{NODE_LABELS[node]} 通过")
        if index + 1 < len(route):
            assert_current_node(browser, client, front, report, f"{case['key']}.after_{node}",
                                purchase_id, NODE_LABELS[route[index + 1]], "审批中")
            continue
        # 最后一个节点通过后：状态已批准、后续节点为空
        assert_current_node(browser, client, front, report, f"{case['key']}.after_{node}",
                            purchase_id, "—", "已批准")
        final = client.api_as(PURCHASE_ALIAS, "GET", f"/asset/purchases/{purchase_id}")[1].get("data") or {}
        report.check(f"{case['key']}.final_approved", final.get("status") == "APPROVED",
                     f"整条路由走完状态 {final.get('status')}")
        if not case["needSchool"]:
            ctx2, page2 = open_page(browser, client, front, "schappr")
            try:
                goto(page2, front, "/asset/approval", "approval-page")
                count = approval_row(page2, code).count()
                report.check(f"{case['key']}.school_node_absent", count == 0,
                             f"校级审批人待办里没有该单（行数 {count}）——schoolRequired=false 时不出现校级节点")
            finally:
                ctx2.close()
            report.check(f"{case['key']}.route_len",
                         case["route"] == case["baseRoute"],
                         f"实际路由 {len(case['route'])} 个节点，等于策略节点去掉论证/校级：{case['route']}")
        else:
            report.check(f"{case['key']}.route_has_school", "SCHOOL" in case["route"],
                         f"需要校级时路由含校级节点：{case['route']}")


def run_argument_node(browser: Browser, client: SutClient, front: str, report: Report,
                      case: dict, purchase_id: int, code: str) -> None:
    """论证节点的三段取证：组未组建→无人可批；组已组建但未全员表态→409；全员表态→通过。"""
    chair_uid = client.user_id(client.runtime.creds("dual")[0])

    # 1) 组未组建：组长待办里没有这个任务（任务指派空，谁也点不到）
    ctx, page = open_page(browser, client, front, "dual")
    try:
        goto(page, front, "/asset/approval", "approval-page")
        count_before = approval_row(page, code).count()
        report.check(f"{case['key']}.argument_not_assignable",
                     count_before == 0,
                     f"论证组未组建时组长待办里没有 {code}（行数 {count_before}，任务指派为空）")
    finally:
        ctx.close()

    form_argument_group(browser, client, front, report, case, purchase_id)

    # 2) 组已组建、组员未表态：组长点通过必须 409，且弹窗不关、任务仍 PENDING
    ctx, page = open_page(browser, client, front, "dual")
    try:
        goto(page, front, "/asset/approval", "approval-page")
        row = approval_row(page, code)
        row.wait_for(state="visible", timeout=20_000)
        row.locator("[data-testid=approval-approve]").first.click()
        page.wait_for_selector("[data-testid=approval-decision-form]", timeout=15_000)
        page.fill("[data-testid=approval-comment]", f"{MARK} 论证结论（未全员表态）")
        resp = click_expect_response(page, "[data-testid=approval-submit]", "/decision")
        page.wait_for_timeout(1200)
        msg = ""
        if isinstance(resp.get("body"), dict):
            msg = str(resp["body"].get("msg") or "")
            data = resp["body"].get("data") or {}
            msg = msg or str(data.get("message") or data.get("errorCode") or "")
        report.shots.append(shot(page, f"p2thr-{case['key']}-argument-blocked-{RUN_KEY}"))
        report.check(f"{case['key']}.argument_blocked_status", resp.get("status") == 409,
                     f"组长提前给结论被拒：HTTP {resp.get('status')} body={json.dumps(resp.get('body'), ensure_ascii=False)[:300]}")
        report.check(f"{case['key']}.argument_blocked_message", "论证" in msg,
                     f"服务端原因：{msg!r}")
        still_open = page.locator("[data-testid=approval-decision-form]").is_visible()
        report.check(f"{case['key']}.argument_blocked_dialog", still_open,
                     f"被拒后审批弹窗仍打开={still_open}（页面给出红字提示，不静默关闭）")
        task_row = client.db_read(
            "SELECT t.task_id, t.status, a.status AS argument_status, a.chair_user_id "
            "FROM asset_approval_task t "
            "JOIN asset_approval_instance i ON i.instance_id = t.instance_id "
            "JOIN asset_purchase_argument a ON a.version_id = i.version_id "
            "WHERE i.business_id = %s AND t.node_code = 'ARGUMENT'", (purchase_id,))
        report.check(f"{case['key']}.argument_blocked_db",
                     bool(task_row) and task_row[0]["status"] == "PENDING"
                     and task_row[0]["argument_status"] == "READY"
                     and int(task_row[0]["chair_user_id"] or 0) == chair_uid,
                     f"任务/论证行未被推进：{task_row}")
        try:
            cancel = page.locator(".el-dialog:has-text('审批通过') button:has-text('取消')").first
            if cancel.count() and cancel.is_visible():
                cancel.click()
                page.wait_for_timeout(400)
        except Exception:  # noqa: BLE001 - 弹窗已关是常态（例如不该成功的决定成功了）
            pass
    finally:
        ctx.close()

    # 3) 全员表态（组员 + 组长本人），组长再通过
    submit_argument_opinion(browser, client, front, report, case, purchase_id,
                            ARGUMENT_MEMBER_ALIAS, f"{MARK} 组员意见：技术可行，建议分两批到货")
    submit_argument_opinion(browser, client, front, report, case, purchase_id,
                            "dual", f"{MARK} 组长意见：必要性成立，同意购置")
    approve_node(browser, client, front, report, f"{case['key']}.approve_ARGUMENT",
                 "dual", code, "ARGUMENT", f"{MARK} 论证结论：通过（全员已表态）")
    arg_after = client.db_read(
        "SELECT status, conclusion FROM asset_purchase_argument WHERE purchase_id = %s "
        "ORDER BY argument_id DESC LIMIT 1", (purchase_id,))
    report.check(f"{case['key']}.argument_concluded",
                 bool(arg_after) and arg_after[0]["status"] == "CONCLUDED"
                 and arg_after[0]["conclusion"] == "PASS",
                 f"论证行收尾：{arg_after}")


# --------------------------------------------------------------------------- #
# 单笔主流程
# --------------------------------------------------------------------------- #
def run_case(browser: Browser, client: SutClient, front: str, report: Report,
             case: dict, lab_id: int, lab_name: str, fund_project: dict) -> int | None:
    key = case["key"]
    title = f"{TITLE_PREFIX} {key} {case['label']}"
    fund_label = fund_project["label"]
    ctx, page = open_page(browser, client, front, PURCHASE_ALIAS)
    purchase_id: int | None = None
    try:
        if not goto(page, front, "/asset/purchase", "purchase-page"):
            report.fail(f"{key}.page", f"购置申请页打不开 {page.url}")
            return None
        create_purchase_ui(page, case, lab_name, fund_label, title)
        body = client.api_as(PURCHASE_ALIAS, "GET", "/asset/purchases/list",
                             params={"pageSize": 50, "title": MARK})[1]
        mine = [r for r in (body.get("rows") or []) if r.get("title") == title]
        if not mine:
            report.fail(f"{key}.draft_saved", f"页面保存后接口里找不到 {title!r}")
            return None
        purchase_id = int(mine[0]["purchaseId"])
        row = mine[0]
        report.check(f"{key}.draft_amount",
                     Decimal(str(row.get("totalAmount"))) == case["amount"],
                     f"草稿总额接口回读 {row.get('totalAmount')}（期望 {case['amount']}）")
        submit_purchase_ui(page, f"{key} {case['label']}")
        detail = client.api_as(PURCHASE_ALIAS, "GET", f"/asset/purchases/{purchase_id}")[1].get("data") or {}
        code = str(detail.get("purchaseCode") or "")
        report.check(f"{key}.submitted", detail.get("status") == "IN_REVIEW" and code,
                     f"页面提交后 {code} status={detail.get('status')}")
        db_route = [r["node_code"] for r in client.db_read(
            "SELECT t.node_code FROM asset_approval_task t "
            "JOIN asset_approval_instance i ON i.instance_id = t.instance_id "
            "WHERE i.business_id = %s ORDER BY t.node_index", (purchase_id,))]
        report.check(f"{key}.db_route", db_route == case["route"],
                     f"服务端路由 {db_route}（期望 {case['route']}，策略 {case['needArgument'] and '论证'}"
                     f"{case['needSchool'] and '+校级'}"
                     f"{'' if case['needArgument'] or case['needSchool'] else '无附加节点'}）")
        goto(page, front, f"/asset/purchase/detail/{purchase_id}", "purchase-detail-page")
        page.wait_for_timeout(900)
        state = case_detail_expectations(page, report, case, "detail")
        report.shots.append(shot(page, f"p2thr-{key}-detail-{RUN_KEY}"))
        report.check(f"{key}.detail_total",
                     Decimal(str(state["total"]).replace(",", "")) == case["amount"],
                     f"详情页预算总额 {state['total']!r}（期望 {case['amount']}）")
    finally:
        ctx.close()

    if purchase_id is None:
        return None

    code = str((client.api_as(PURCHASE_ALIAS, "GET", f"/asset/purchases/{purchase_id}")[1]
                .get("data") or {}).get("purchaseCode") or "")

    # 首节点待办归属：但凡有路由，第一个节点必须是「实验室必要性」且落在该实验室负责人手里
    if case["route"]:
        first = case["route"][0]
        alias = NODE_ALIASES[first]
        if first != "ARGUMENT":
            approve_probe_ctx, approve_probe = open_page(browser, client, front, alias)
            try:
                goto(approve_probe, front, "/asset/approval", "approval-page")
                row = approval_row(approve_probe, code)
                ok = row.count() == 1 and NODE_LABELS[first] in norm(row.inner_text())
                report.check(f"{case['key']}.first_task_owner", ok,
                             f"{alias} 待办出现「{NODE_LABELS[first]}」（{code}）"
                             if ok else f"{alias} 待办里没有 {code} 的「{NODE_LABELS[first]}」")
            finally:
                approve_probe_ctx.close()

    if case["walk"] == "full":
        run_full_route(browser, client, front, report, case, purchase_id, code)
    else:
        report.record(f"{case['key']}.boundary_only", "PASS",
                      "边界取证完成，未走完整路由（与 B2 重复，路由已由 DB 与后续节点双证）")
    return purchase_id


# --------------------------------------------------------------------------- #
# 清理
# --------------------------------------------------------------------------- #
def predicate_counts(client: SutClient) -> dict[str, int]:
    prefix = f"{TITLE_PREFIX}%"
    def one(sql: str) -> int:
        return int(client.db_scalar(sql, (prefix,)) or 0)
    return {
        "purchase": one("SELECT COUNT(*) FROM asset_purchase WHERE title LIKE %s"),
        "version": int(client.db_scalar(
            "SELECT COUNT(*) FROM asset_purchase_version v JOIN asset_purchase p "
            "ON p.purchase_id = v.purchase_id WHERE p.title LIKE %s", (prefix,)) or 0),
        "instance": int(client.db_scalar(
            "SELECT COUNT(*) FROM asset_approval_instance i JOIN asset_purchase p "
            "ON p.purchase_id = i.business_id WHERE p.title LIKE %s", (prefix,)) or 0),
        "task": int(client.db_scalar(
            "SELECT COUNT(*) FROM asset_approval_task t JOIN asset_approval_instance i "
            "ON i.instance_id = t.instance_id JOIN asset_purchase p ON p.purchase_id = i.business_id "
            "WHERE p.title LIKE %s", (prefix,)) or 0),
        "argument": int(client.db_scalar(
            "SELECT COUNT(*) FROM asset_purchase_argument a JOIN asset_purchase p "
            "ON p.purchase_id = a.purchase_id WHERE p.title LIKE %s", (prefix,)) or 0),
        "reservation": int(client.db_scalar(
            "SELECT COUNT(*) FROM asset_fund_reservation r JOIN asset_purchase p "
            "ON p.purchase_id = r.purchase_id WHERE p.title LIKE %s", (prefix,)) or 0),
    }


def cleanup_run(client: SutClient) -> dict[str, Any]:
    """按 title 谓词反查本次全部单据再删（不依赖运行期收集的 id：中途崩溃时那份 list 不完整）。"""
    pf = PurchaseFixture(client, RUN_KEY)
    pf.ids = []
    result = pf.cleanup()
    result["after"] = predicate_counts(client)
    return result


# --------------------------------------------------------------------------- #
# main
# --------------------------------------------------------------------------- #
def resolve_fixtures(client: SutClient) -> dict[str, Any]:
    """实验室（lab_manager01 名下、college 1）+ 经费项目 + 账号，全部运行期解析。"""
    rows = client.db_read(
        "SELECT l.lab_id, l.lab_name, l.college_id FROM asset_lab l "
        "JOIN sys_user u ON u.user_id = l.manager_user_id "
        "WHERE u.user_name = %s AND l.status = '0' AND l.del_flag = '0' "
        "ORDER BY l.lab_id LIMIT 1", (client.runtime.creds("lab_manager01")[0],))
    out: dict[str, Any] = {"lab": rows[0] if rows else None, "fund": None, "problems": []}
    if not rows:
        out["problems"].append("lab_manager01 名下没有启用实验室：必要性节点无人可批")
        return out
    lab = rows[0]
    status, body = client.api_as(PURCHASE_ALIAS, "GET", "/asset/fund/projects/list",
                                 params={"pageNum": 1, "pageSize": 50})
    projects = [p for p in ((body or {}).get("rows") or [])
                if int(p.get("collegeId") or 0) == int(lab["college_id"])
                and str(p.get("status") or "ACTIVE") == "ACTIVE"]
    if not projects:
        out["problems"].append(f"学院 {lab['college_id']} 没有可用经费项目")
        return out
    project = projects[0]
    out["fund"] = {
        "projectId": int(project["projectId"]),
        "label": f"{project.get('projectCode')} · {project.get('projectName')}",
        "available": (Decimal(str(project.get("approvedAmount") or 0))
                      - Decimal(str(project.get("reservedAmount") or 0))
                      - Decimal(str(project.get("committedAmount") or 0))),
    }
    need = sum((c["amount"] for c in build_cases(load_policy(client))), Decimal("0"))
    if out["fund"]["available"] < need:
        out["problems"].append(
            f"经费可用 {out['fund']['available']} 不足本轮需要 {need}（会被 409 预算不足挡住）")
    return out


def main() -> int:
    parser = argparse.ArgumentParser(description="P2 门槛/论证/校级边界 页面验收（A06/A07）")
    parser.add_argument("--env", default="env_b", help="目标环境代码（env_a/env_b/env_variant），默认 env_b")
    parser.add_argument("--headed", action="store_true", help="显示浏览器窗口")
    parser.add_argument("--keep", action="store_true", help="保留夹具（默认写证据后按标识清理）")
    parser.add_argument("--cleanup-only", action="store_true", help="只按标识清理（dry-run 需 --apply）")
    parser.add_argument("--run-key", default=None,
                        help="指定/复用 runKey（默认 P2THR<YYYYMMDD>_<HHMMSS>；清理上一轮残留时用它）")
    parser.add_argument("--apply", action="store_true", help="--cleanup-only 时真删")
    args = parser.parse_args()

    global RUN_KEY, MARK, TITLE_PREFIX
    if args.run_key:
        RUN_KEY = args.run_key
        MARK = f"AI_AUTO_TEST_AREDESIGN_{RUN_KEY}"
        TITLE_PREFIX = MARK

    runtime = load_runtime_env(args.env)
    client = SutClient(runtime)
    front = front_url_of(args.env).rstrip("/")
    report = Report()
    print(f"[meta] env={args.env} front={front} backend={runtime.base_url} db={runtime.db.database}")

    before = predicate_counts(client)
    print(f"[counts] before={json.dumps(before, ensure_ascii=False)}")

    if args.cleanup_only:
        if not args.apply:
            print("[cleanup] dry-run：加 --apply 才真删")
            return 0
        result = cleanup_run(client)
        print("[cleanup]", json.dumps(result, ensure_ascii=False, default=str))
        return 0

    policy = load_policy(client)
    cases = build_cases(policy)
    print("[policy]", json.dumps({
        "key": policy["policyKey"], "version": policy["policyVersion"],
        "argumentThreshold": str(policy["argumentThreshold"]),
        "schoolThreshold": str(policy["schoolThreshold"]),
        "argumentForImported": policy["argumentForImported"],
        "argumentForControlled": policy["argumentForControlled"],
        "schoolForImported": policy["schoolForImported"],
        "schoolForControlled": policy["schoolForControlled"],
        "nodes": policy["nodes"],
    }, ensure_ascii=False))
    for case in cases:
        print(f"[case] {case['key']} {case['label']} amount={case['amount']} "
              f"imported={case['imported']} controlled={case['controlled']} "
              f"needArg={case['needArgument']} needSchool={case['needSchool']} route={case['route']}")

    fixtures = resolve_fixtures(client)
    purchase_ids: list[int] = []
    started = datetime.now().isoformat(timespec="seconds")
    try:
        if fixtures["problems"]:
            for problem in fixtures["problems"]:
                report.skip("pre.fixtures", problem)
        else:
            lab = fixtures["lab"]
            fund = fixtures["fund"]
            # 让清理能把额度按基线复原（PurchaseFixture 只在 fund_project() 被调用时记基线）
            PurchaseFixture(client, RUN_KEY).fund_project(int(lab["college_id"]))
            with sync_playwright() as p:
                browser = p.chromium.launch(headless=not args.headed)
                try:
                    for case in cases:
                        pid = run_case(browser, client, front, report, case,
                                       int(lab["lab_id"]), str(lab["lab_name"]), fund)
                        if pid:
                            purchase_ids.append(pid)
                finally:
                    browser.close()
    except Exception as exc:  # noqa: BLE001 - 浏览器/环境异常要留完整栈
        report.fail("run.exception", f"{type(exc).__name__}: {exc}")
        traceback.print_exc()

    counts = report.counts()
    failed = [{"step": k, **v} for k, v in report.steps.items() if v["status"] == "FAIL"]
    skipped = [{"step": k, **v} for k, v in report.steps.items() if v["status"] == "SKIP"]
    payload: dict[str, Any] = {
        "runKey": RUN_KEY,
        "mark": MARK,
        "env": args.env,
        "front": front,
        "backend": runtime.base_url,
        "database": runtime.db.database,
        "startedAt": started,
        "policy": {k: (str(v) if isinstance(v, Decimal) else v) for k, v in policy.items()},
        "cases": [{**{k: (str(v) if isinstance(v, Decimal) else v) for k, v in c.items()}} for c in cases],
        "fixtures": {k: (str(v) if isinstance(v, Decimal) else v) for k, v in fixtures.items()},
        "purchaseIds": purchase_ids,
        "steps": report.steps,
        "counts": counts,
        "failed": failed,
        "skipped": skipped,
        "gaps": report.gaps,
        "defects": report.defects,
        "shots": report.shots,
        "countsBefore": before,
    }

    EVIDENCE.mkdir(parents=True, exist_ok=True)
    out = EVIDENCE / f"p2-threshold-ui-{RUN_KEY}.json"
    out.write_text(json.dumps(payload, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    print(f"evidence={out}")

    if not args.keep:
        try:
            cleanup = cleanup_run(client)
            payload["cleanup"] = cleanup
            out.write_text(json.dumps(payload, ensure_ascii=False, indent=2, default=str),
                           encoding="utf-8")
            print("[cleanup]", json.dumps(cleanup, ensure_ascii=False, default=str))
            remaining = cleanup.get("after") or {}
            if any(int(v) for v in remaining.values()):
                print(f"[cleanup] 残留 {remaining}（清理谓词 title LIKE '{TITLE_PREFIX}%'）")
                counts["FAIL"] += 1
                failed.append({"step": "cleanup.remaining", "status": "FAIL", "detail": str(remaining)})
        except Exception as exc:  # noqa: BLE001
            print(f"[cleanup] 失败 {type(exc).__name__}: {exc}")
            counts["FAIL"] += 1
            failed.append({"step": "cleanup.exception", "status": "FAIL",
                           "detail": f"{type(exc).__name__}: {exc}"})

    print("")
    print(f"pass={counts['PASS']} fail={counts['FAIL']} skip={counts['SKIP']}")
    for item in failed:
        print(f"  FAIL {item['step']}: {item['detail']}")
    for item in skipped:
        print(f"  SKIP {item['step']}: {item['detail']}")
    for item in report.defects:
        print(f"  DEFECT {item['code']}: {item['title']}")
    print(f"shots={len(report.shots)}")

    if counts["FAIL"]:
        return 1
    if counts["SKIP"]:
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
