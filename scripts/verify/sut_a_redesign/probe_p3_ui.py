"""P3 页面验收（headless 浏览器，直接取证；默认只读，`--prepare` 才写）。

覆盖 task-3 交付的 6 个页面/文件对应的真实页面动作：

  1. 采购列表 /asset/procurement
     - 页面能开；状态、经办、合同编号/合同状态、到货-验收计数按接口数据渲染；
     - 行内动作按钮与后端 allowedActions 一致；schclerk 有「由已批准申请建采购」，procure 没有；
       procure 的 allowedActions 里没有 ASSIGN 类令牌时行内不得出现「指派」。
  2. 采购详情 /asset/procurement/detail/{id}
     - 合同卡片、合同明细、到货记录、实物单元、建账候选、时间线 六个区块都在，行数与接口一致；
     - 详情动作按钮与 allowedActions 一致；
     - 以 schappr 打开 `?action=review` 能直接弹出独立复核对话框（前提：合同 IN_REVIEW 且
       reviewer=schappr；不满足时记 SKIP 并写清缺口，不冒充通过）。
  3. 到货登记 /asset/receipt?procurementId={id}（用 procure 身份，它才有 asset:receipt:add）
     - 采购被 query 自动选中、合同行与「可到货」剩余量可见、逐台序列号行可加/可删；**不点登记**。
  4. 供应商 /asset/supplier
     - 列表含 052 两条基准供应商 SUP-2026-001/002；新增对话框 7 个字段齐全；**取消不提交**。
  5. 验收 /asset/acceptance
     - 「从实物单元发起验收」按钮在、建账候选面板在、发起验收对话框字段齐全（打开即关，不提交）；
     - 新命令按钮（指派/检查/结论）按当前账号权限出现；
     - 旧「通过/不通过」点击只弹「已停用，请走验收结论」，并用 page.on("request") 断言
       没有任何 POST 打到 /asset/device-acceptances/{id}/pass 或 /fail。

**只读约束**：默认全部步骤只做 GET 与页面渲染，不提交任何表单、不写库、不造数据。前置数据从既有环境
只读发现（可用 --procurement-id 指定）。发现不到就记 SKIP 并列出缺口，不把跳过说成通过：
退出码 0=全 PASS，2=有 SKIP，1=有 FAIL。

**--prepare（本轮补三条历史 SKIP 用）**：先由 `seed_p3_ui_fixtures.py` 用接口建「批准申请 →
采购 → 合同生效（可到货 = N）」这一小段（页面做不到、且已被 P2/P3 单独覆盖），随后**在页面上**
做本轮真正要取证的动作：

* 到货登记页：序列号行「加一台 / 删一台」→ 真登记 N 台 → 实物单元出现；
* 单元推进：`开始安装` → `提交待验收`（走弹窗，服务端状态机校验）；
* 勾选 1 台 `READY_FOR_ACCEPTANCE` → 「勾选单元发起验收」按钮可用（文案带台数）→ 真发起；
* 验收页：新建出来的 `PENDING` 验收单点旧「通过 / 不通过」→ 只提示「已停用」且不发 /pass /fail。

三条历史 SKIP 因此分别变成：`receipt.units_edit`、`receipt.select_unit_enables_acceptance`、
`acceptance.legacy_blocked` 的 PASS（写模式）。结束先落证据 JSON，再按 runKey 谓词清理并打印前后计数。

注意：这是**直接浏览器取证**，不是平台 Worker 任务证据。

用法：
    .venv\\Scripts\\python.exe scripts/verify/sut_a_redesign/probe_p3_ui.py
    .venv\\Scripts\\python.exe scripts/verify/sut_a_redesign/probe_p3_ui.py --procurement-id 12
    .venv\\Scripts\\python.exe scripts/verify/sut_a_redesign/probe_p3_ui.py --headed --strict
    .venv\\Scripts\\python.exe scripts/verify/sut_a_redesign/probe_p3_ui.py --env env_b --prepare
    ... --env env_b --fixtures .local/aredesign/evidence/p3-ui-fixtures-P3UI20261209_183000.json --keep
"""

from __future__ import annotations

import argparse
import json
import secrets
import sys
import time
import traceback
from pathlib import Path
from typing import Any, Callable

from playwright.sync_api import Browser, Page, sync_playwright

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from scripts.verify.sut_a_redesign.client import SutClient  # noqa: E402
from scripts.verify.sut_a_redesign.config import front_url_of, load_runtime_env  # noqa: E402
from scripts.verify.sut_a_redesign.probe_p1_ui import shot  # noqa: E402
from scripts.verify.sut_a_redesign import seed_p3_ui_fixtures as p3seed  # noqa: E402

EVIDENCE = Path(r"D:\GP-WebAutoTest\.local\aredesign\evidence")
RUN_KEY = "P3UI" + secrets.token_hex(3).upper()


def login(page: Page, front: str, username: str, password: str) -> None:
    """登录用「本次实际取证的前端地址」，不要复用 probe_p1_ui 里写死的 18090。

    env_b / variant 的前端端口不同（18093/18095），写死会把会话种到另一个环境上。
    """
    page.goto(f"{front}/index", wait_until="networkidle")
    if page.locator("input[placeholder='账号']").count():
        page.fill("input[placeholder='账号']", username)
        page.fill("input[placeholder='密码']", password)
        page.click("button:has-text('登 录')")
    page.wait_for_url("**/index", timeout=25_000)
    page.wait_for_timeout(1200)
    # 夹具账号若仍是初始密码，RuoYi 登录后会用「安全提示」modal 压住整页（store/modules/user.js
    # 的 isDefaultModifyPwd 分支），overlay 会拦掉后续所有点击。这里只把它关掉：点「取消」，
    # 不点「确定」（那会 router.push 到改密页，改变取证场景），也不改应用本身。
    try:
        overlay = page.locator(".el-overlay-message-box")
        if wait_until(lambda: overlay.count() > 0 and overlay.first.is_visible(), 3.0):
            page.locator(".el-message-box__btns button:has-text('取消')").first.click()
            page.wait_for_timeout(400)
    except Exception:  # noqa: BLE001 - 没有弹窗是常态
        pass

# allowedActions 令牌 → 按钮 testid（与 D:\RuoYi-Vue3\src\api\asset\procurement.js 的 ACTION_ALIASES 同源）
ACTION_ALIASES: dict[str, tuple[str, ...]] = {
    "ASSIGN": ("ASSIGN", "ASSIGN_EXECUTOR", "PROCUREMENT_ASSIGN"),
    "CONTRACT": ("CONTRACT", "SAVE_CONTRACT", "CONTRACT_EDIT", "CONTRACT_SAVE"),
    "SUBMIT_CONTRACT": ("SUBMIT_CONTRACT", "CONTRACT_SUBMIT"),
    "REVIEW": ("REVIEW", "REVIEW_CONTRACT", "CONTRACT_REVIEW"),
    "AMEND": ("AMEND", "AMEND_CONTRACT", "CONTRACT_AMEND"),
    "TERMINATE": ("TERMINATE", "TERMINATE_PROCUREMENT", "PROCUREMENT_TERMINATE"),
    # 到货按钮只认 RECEIPT_REGISTER：VIEW_RECEIPTS 只决定「到货记录」区块能不能看，
    # 不是登记权限；用 VIEW_RECEIPTS 点亮按钮会变成「能点但进去 403」。
    "RECEIPT": ("RECEIPT_REGISTER",),
}

# 按钮 testid → 让它出现的 allowedActions 令牌组（任一命中即应出现一次）
# 注意「合同」与「送审」共用同一个入口按钮，必须按 OR 语义比对，否则会误报。
LIST_BUTTONS: dict[str, tuple[str, ...]] = {
    "procurement-assign": ("ASSIGN",),
    "procurement-contract-entry": ("CONTRACT", "SUBMIT_CONTRACT"),
    "procurement-review": ("REVIEW",),
    "procurement-amend": ("AMEND",),
    "procurement-terminate": ("TERMINATE",),
    "procurement-receipt": ("RECEIPT",),
}

DETAIL_BUTTONS: dict[str, tuple[str, ...]] = {
    "procurement-action-assign": ("ASSIGN",),
    "procurement-action-save-contract": ("CONTRACT",),
    "procurement-action-submit": ("SUBMIT_CONTRACT",),
    "procurement-action-review": ("REVIEW",),
    "procurement-action-amend": ("AMEND",),
    "procurement-action-terminate": ("TERMINATE",),
    "procurement-action-receipt": ("RECEIPT",),
}

DETAIL_BLOCKS = (
    ("procurement-contract-card", "合同卡片"),
    ("procurement-lines-card", "合同明细"),
    ("procurement-receipts-card", "到货记录"),
    ("procurement-units-card", "实物单元"),
    ("procurement-candidates-card", "建账候选"),
    ("procurement-timeline-card", "时间线"),
)

# 到货单元状态 → 可推进的目标状态个数（与 src/api/asset/receipt.js 的 UNIT_STATUS_ACTIONS 同源）
# unit-status 接口只接受 INSTALLING / READY_FOR_ACCEPTANCE / RECTIFYING / RETURN_PENDING
UNIT_NEXT_ACTIONS: dict[str, tuple[str, ...]] = {
    "RECEIVED": ("INSTALLING", "RETURN_PENDING"),
    "INSTALLING": ("READY_FOR_ACCEPTANCE", "RECTIFYING", "RETURN_PENDING"),
    "READY_FOR_ACCEPTANCE": ("RECTIFYING", "RETURN_PENDING"),
    "RECTIFYING": ("READY_FOR_ACCEPTANCE", "RETURN_PENDING"),
    "RETURN_PENDING": (),
    "RETURNED": (),
    "ACCEPTED": (),
}

SUPPLIER_FORM_FIELDS = (
    ("supplier-form-code", "供应商编码"),
    ("supplier-form-name", "供应商名称"),
    ("supplier-form-credit-code", "统一社会信用代码"),
    ("supplier-form-contact", "联系人"),
    ("supplier-form-phone", "联系电话"),
    ("supplier-form-address", "地址"),
    ("supplier-form-qualification", "资质说明"),
)


# --------------------------------------------------------------------------- #
# 结果记录：FAIL 不抛断（跑完全部步骤再汇总），SKIP/WARN 必须显式写原因
#   PASS/FAIL/SKIP 影响退出码；WARN 只取证、不改变退出码（给「需要人判断的契约边界」用）
# --------------------------------------------------------------------------- #
class Report:
    def __init__(self) -> None:
        self.steps: dict[str, dict[str, Any]] = {}
        self.shots: list[str] = []
        self.gaps: list[str] = []
        self.warns: list[str] = []

    def record(self, step: str, status: str, detail: str) -> None:
        self.steps[step] = {"status": status, "ok": status == "PASS", "detail": detail}
        print(f"[{status}] {step}: {detail}")
        if status == "SKIP":
            self.gaps.append(f"{step}: {detail}")
        if status == "WARN":
            self.warns.append(f"{step}: {detail}")

    def check(self, step: str, ok: bool, detail: str) -> bool:
        self.record(step, "PASS" if ok else "FAIL", detail)
        return ok

    def skip(self, step: str, detail: str) -> None:
        self.record(step, "SKIP", detail)

    def fail(self, step: str, detail: str) -> None:
        self.record(step, "FAIL", detail)

    def warn(self, step: str, detail: str) -> None:
        self.record(step, "WARN", detail)

    def counts(self) -> dict[str, int]:
        out = {"PASS": 0, "FAIL": 0, "SKIP": 0, "WARN": 0}
        for item in self.steps.values():
            out[item["status"]] = out.get(item["status"], 0) + 1
        return out


# --------------------------------------------------------------------------- #
# 小工具
# --------------------------------------------------------------------------- #
def front_url(client: SutClient) -> str:
    """按运行时库名反查该环境前端端口（.local/env.json 的 environments 段），失败回落 env_a 默认。"""
    try:
        from scripts.env.env_common import CONFIG
        if CONFIG.exists():
            cfg = json.loads(CONFIG.read_text(encoding="utf-8"))
            for env in (cfg.get("environments") or {}).values():
                if env.get("db") == client.runtime.db.database and env.get("frontend_port"):
                    return f"http://127.0.0.1:{int(env['frontend_port'])}"
    except BaseException:  # noqa: BLE001 - 端口推断失败不该挡住取证
        pass
    return "http://127.0.0.1:18090"


def goto(page: Page, front: str, path: str, testid: str, timeout: int = 30_000) -> bool:
    page.goto(f"{front}{path}", wait_until="domcontentloaded")
    try:
        page.wait_for_selector(f"[data-testid={testid}]", timeout=timeout)
        page.wait_for_timeout(600)
        # 安全提示弹窗出现时机在登录后异步，页面就绪后再清一次，避免 overlay 拦掉后续点击
        dismiss_security_prompt(page)
        return True
    except Exception:
        return False


def wait_until(probe: Callable[[], bool], timeout: float = 12.0, interval: float = 0.25) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            if probe():
                return True
        except Exception:
            pass
        time.sleep(interval)
    return False


def count(page: Page, selector: str) -> int:
    try:
        return page.locator(selector).count()
    except Exception:
        return 0


def texts(page: Page, selector: str) -> list[str]:
    try:
        return [item.strip() for item in page.locator(selector).all_inner_texts()]
    except Exception:
        return []


def dismiss_security_prompt(page: Page) -> bool:
    """RuoYi 的「安全提示」modal（初始密码/密码过期）以 overlay 压住整页，会拦掉所有点击。

    它由 getInfo 的 isDefaultModifyPwd 分支弹出（src/store/modules/user.js），每次会话一次，
    但出现时机在登录后异步，可能晚于页面就绪——所以不能只在 login() 里关一次。
    这里点「取消」：点「确定」会 router.push 到改密页，改变取证场景。
    """
    try:
        overlay = page.locator(".el-overlay-message-box")
        if overlay.count() and overlay.first.is_visible():
            cancel = page.locator(".el-message-box__btns button:has-text('取消')")
            if cancel.count():
                cancel.first.click(timeout=3000)
                page.wait_for_timeout(300)
                return True
    except Exception:  # noqa: BLE001 - 没有弹窗/已被关掉都是常态
        pass
    return False


def click(page: Page, selector: str, timeout: int = 15_000) -> None:
    """先清掉可能挡住点击的安全提示，再点。"""
    dismiss_security_prompt(page)
    page.locator(selector).first.click(timeout=timeout)


def click_locator(locator, timeout: int = 15_000) -> None:
    locator.click(timeout=timeout)


def snap(page: Page, name: str) -> str:
    """截图前再清一次安全提示：夹具账号的「初始密码」提示可能在页面就绪之后才弹出来，
    留着会让证据图里叠一层无关 modal（它挡不住断言，但会让人误判页面状态）。"""
    dismiss_security_prompt(page)
    return shot(page, name)


def action_of(actions: list[str], key: str) -> bool:
    aliases = ACTION_ALIASES[key]
    return any(name in actions for name in aliases)


def row_locator(page: Page, table_testid: str, text: str):
    return page.locator(f"[data-testid={table_testid}] .el-table__body tr", has_text=text).first


def api_body(client: SutClient, alias: str, path: str,
             params: dict[str, Any] | None = None) -> dict[str, Any] | None:
    """只读 GET。后端刚重启/正在恢复快照时会短暂 500，这里重试一次（并丢弃缓存 token 重新登录），
    避免把「后端抖动」误报成页面缺陷。"""
    last: Any = None
    for attempt in range(2):
        try:
            status, body = client.api_as(alias, "GET", path, params=params)
            if status == 200 and isinstance(body, dict) and int(body.get("code") or 0) == 200:
                return body
            last = f"HTTP {status} code={body.get('code') if isinstance(body, dict) else '?'}"
        except Exception as exc:  # noqa: BLE001 - 登录失败也要重试一次
            last = f"{type(exc).__name__}: {exc}"
        if attempt == 0:
            client.forget(alias)
            time.sleep(1.5)
    print(f"[warn] GET {path} 失败（已重试）：{last}")
    return None


def api_data(client: SutClient, alias: str, path: str, params: dict[str, Any] | None = None) -> Any:
    body = api_body(client, alias, path, params)
    return None if body is None else body.get("data")


def api_rows(client: SutClient, alias: str, path: str, params: dict[str, Any] | None = None) -> list[dict]:
    body = api_body(client, alias, path, params)
    return (body or {}).get("rows") or []


def permissions_of(client: SutClient, alias: str) -> set[str]:
    """菜单权限集合（RuoYi /getInfo 的 permissions），用来算按钮该不该出现。"""
    body = api_body(client, alias, "/getInfo")
    if body is None:
        return set()
    perms = body.get("permissions") or (body.get("data") or {}).get("permissions") or []
    return set(perms)


def open_page(browser: Browser, client: SutClient, alias: str, front: str) -> tuple[Any, Page]:
    ctx = browser.new_context(viewport={"width": 1440, "height": 1000})
    page = ctx.new_page()
    page.set_default_timeout(20_000)
    username, password = client.runtime.creds(alias)
    login(page, front, username, password)
    return ctx, page


# --------------------------------------------------------------------------- #
# 前置数据：只读发现
# --------------------------------------------------------------------------- #
def discover(client: SutClient, explicit_id: int | None) -> dict[str, Any]:
    rows = api_rows(client, "schclerk", "/asset/procurements", {"pageNum": 1, "pageSize": 50})
    out: dict[str, Any] = {"listRows": rows, "procurementId": None, "detail": None, "pickReason": ""}
    if explicit_id:
        out["procurementId"] = explicit_id
        out["detail"] = api_data(client, "schclerk", f"/asset/procurements/{explicit_id}")
        out["pickReason"] = "命令行 --procurement-id 指定"
        return out
    if not rows:
        return out
    with_contract = [row for row in rows if row.get("contractId")]
    chosen = (with_contract or rows)[0]
    pid = int(chosen["procurementId"])
    out["procurementId"] = pid
    out["detail"] = api_data(client, "schclerk", f"/asset/procurements/{pid}")
    out["pickReason"] = "优先选有合同的采购" if with_contract else "列表第一条（没有任何采购带合同）"
    return out


def find_reviewable(client: SutClient, rows: list[dict],
                    explicit_id: int | None = None) -> tuple[int, dict] | None:
    """找一张「合同 IN_REVIEW 且 schappr 就是复核人」的采购，用于复核对话框取证。

    不能只看列表行的 contractStatus：`AssetProcurementMapper.procurementJoins` 的合同 join 带
    `ct.active_marker = 1`，而 IN_REVIEW 的合同 active_marker 还是 NULL，于是列表行里
    contractStatus 是空的（详情用 selectLatestContract 才看得到）。所以这里逐个读详情、
    以详情里的 allowedActions 是否含 REVIEW 为准。--procurement-id 指定的那张排在最前面。
    """
    ordered: list[int] = []
    if explicit_id:
        ordered.append(int(explicit_id))
    for row in rows:
        pid = int(row["procurementId"])
        if pid not in ordered:
            ordered.append(pid)
    for pid in ordered[:20]:
        detail = api_data(client, "schappr", f"/asset/procurements/{pid}")
        if detail and action_of(detail.get("allowedActions") or [], "REVIEW"):
            return pid, detail
    return None


# --------------------------------------------------------------------------- #
# 场景 1：采购列表
# --------------------------------------------------------------------------- #
def scenario_list(browser: Browser, client: SutClient, front: str, report: Report) -> None:
    rows = api_rows(client, "schclerk", "/asset/procurements", {"pageNum": 1, "pageSize": 10})
    ctx = page = None
    try:
        ctx, page = open_page(browser, client, "schclerk", front)
        ok = goto(page, front, "/asset/procurement", "procurement-page")
        report.check("list.page_renders", ok,
                     "采购列表页渲染" if ok else f"采购列表页未渲染或路由缺失，当前 URL {page.url}")
        report.shots.append(snap(page, f"p3ui-01-list-schclerk-{RUN_KEY}"))
        if not ok:
            return
        ui_rows = count(page, "[data-testid=procurement-table] .el-table__body tr")
        report.check("list.row_count", ui_rows == len(rows),
                     f"接口 {len(rows)} 行 / 页面 {ui_rows} 行（默认 pageSize=10）")
        report.check("list.create_button_for_schclerk", count(page, "[data-testid=procurement-create]") == 1,
                     "schclerk（052 有 asset:procurement:add）应看到「由已批准申请建采购」")
        if not rows:
            report.skip("list.row_render",
                        "环境里没有任何采购数据（只读约束下不造数据），行内渲染与 allowedActions 断言无从验证")
            report.skip("list.allowedActions_present", "同上：没有采购行")
            return

        has_allowed_actions = any("allowedActions" in row for row in rows)
        report.check("list.allowedActions_present", has_allowed_actions,
                     "列表行带 allowedActions（P3 契约要求）" if has_allowed_actions else
                     "列表行没有 allowedActions 字段（契约要求「行含 allowedActions」）："
                     "AssetProcurementServiceImpl.selectList 直接返回 mapper 行、未给每行注入动作集合，"
                     "导致列表页行内动作按钮永远不显示；需要后端补，或把列表行内动作改为只留「详情」")

        mismatch: list[str] = []
        for row in rows:
            code = str(row.get("procurementCode") or "")
            loc = row_locator(page, "procurement-table", code)
            if loc.count() == 0:
                mismatch.append(f"{code}: 页面找不到该行")
                continue
            status_tag = loc.locator("[data-testid=procurement-status]")
            got_status = status_tag.first.get_attribute("data-status") if status_tag.count() else None
            if got_status != str(row.get("status")):
                mismatch.append(f"{code}: 状态标签 {got_status} != {row.get('status')}")
            executor = loc.locator("[data-testid=procurement-executor]")
            expect_executor = str(row.get("executorName") or "未指派")
            if executor.count() != 1 or expect_executor not in executor.first.inner_text():
                mismatch.append(
                    f"{code}: 经办 {executor.first.inner_text().strip() if executor.count() else '—'} != {expect_executor}")
            contract_tag = loc.locator("[data-testid=procurement-contract-status]")
            if row.get("contractStatus"):
                got = contract_tag.first.get_attribute("data-status") if contract_tag.count() else None
                if got != str(row.get("contractStatus")):
                    mismatch.append(f"{code}: 合同状态 {got} != {row.get('contractStatus')}")
            elif contract_tag.count():
                mismatch.append(f"{code}: 接口无 contractStatus，页面却渲染了合同状态标签")
            counts = loc.locator("[data-testid=procurement-counts]")
            expect_counts = f"{int(row.get('receivedQuantity') or 0)} / {int(row.get('acceptedQuantity') or 0)}"
            if counts.count() != 1 or expect_counts not in counts.first.inner_text():
                mismatch.append(
                    f"{code}: 到货/验收计数 {counts.first.inner_text().strip() if counts.count() else '—'} != {expect_counts}")
            if has_allowed_actions:
                actions = row.get("allowedActions") or []
                for testid, keys in LIST_BUTTONS.items():
                    expected = 1 if any(action_of(actions, key) for key in keys) else 0
                    actual = loc.locator(f"[data-testid={testid}]").count()
                    if expected != actual:
                        mismatch.append(f"{code}: {testid} 期望 {expected} 实得 {actual}（令牌 {actions}）")
        report.check("list.rows_match_api", not mismatch,
                     "状态/经办/合同状态/到货-验收计数与接口逐行一致"
                     + ("，行内按钮与 allowedActions 一致" if has_allowed_actions else "")
                     if not mismatch else "；".join(mismatch[:6]))

        tokens: dict[str, int] = {}
        for row in rows:
            for name in row.get("allowedActions") or []:
                tokens[name] = tokens.get(name, 0) + 1
        report.record("list.tokens_info", "PASS",
                      f"列表返回的 allowedActions 令牌统计 {tokens or '（列表未返回该字段）'}")

        # 契约要求列表行含 contractId/contractNo/contractStatus。后端列表的合同 join 带
        # active_marker = 1，而送审中的合同 active_marker 还是 NULL → 行里合同字段为空、
        # 页面「合同」列显示「—」，但详情页有 IN_REVIEW 合同。这是需要人判断的展示口径问题，
        # 记 WARN（不影响退出码），不冒充 PASS 也不当页面 bug 判 FAIL。
        missing_contract = [row for row in rows if not row.get("contractId")]
        hidden: list[str] = []
        for row in missing_contract:
            contract = ((api_data(client, "schclerk", f"/asset/procurements/{int(row['procurementId'])}") or {})
                        .get("contract") or {})
            if contract.get("contractId"):
                hidden.append(f"{row.get('procurementCode')}（合同 {contract.get('contractNo')} / {contract.get('status')}）")
        if hidden:
            report.warn("list.contract_columns",
                        f"{len(hidden)} 条列表行合同字段为空但详情有合同：{hidden}；"
                        "原因：AssetProcurementMapper.procurementJoins 的合同 join 只取 active_marker=1，"
                        "IN_REVIEW 合同 active_marker 为 NULL。契约写的是「行含 contractId/contractNo/contractStatus」，"
                        "要不要改成取最新合同（列表页才能显示复核中的合同）请后端定；页面本身按接口数据渲染，未自行推断")
        else:
            report.record("list.contract_columns", "PASS", "列表行的合同字段与详情一致")
    except Exception as exc:  # noqa: BLE001
        report.fail("list.exception", f"{type(exc).__name__}: {exc}")
        if page is not None:
            try:
                report.shots.append(snap(page, f"p3ui-01-list-FAIL-{RUN_KEY}"))
            except Exception:
                pass
    finally:
        if ctx is not None:
            ctx.close()

    # procure：没有 asset:procurement:add，行内按钮要与它自己的 allowedActions 一致
    ctx2 = page2 = None
    try:
        ctx2, page2 = open_page(browser, client, "procure", front)
        ok = goto(page2, front, "/asset/procurement", "procurement-page")
        report.check("list.procure_page_renders", ok,
                     "采购经办能打开采购列表" if ok else f"procure 打不开采购列表 {page2.url}")
        if not ok:
            return
        report.check("list.create_button_hidden_for_procure",
                     count(page2, "[data-testid=procurement-create]") == 0,
                     "procure（052 无 procurement:add）不应出现「由已批准申请建采购」")
        proc_rows = api_rows(client, "procure", "/asset/procurements", {"pageNum": 1, "pageSize": 10})
        if not proc_rows:
            report.skip("list.procure_allowedActions", "procure 看不到任何采购行，无法比对行内按钮")
            return
        row = proc_rows[0]
        code = str(row.get("procurementCode") or "")
        loc = row_locator(page2, "procurement-table", code)
        actions = row.get("allowedActions")
        if actions is None:
            report.skip("list.procure_allowedActions",
                        "procure 列表行同样没有 allowedActions 字段（与 schclerk 同一后端缺口），行内按钮无法按契约比对")
        else:
            bad = []
            if loc.count() == 0:
                bad.append(f"{code}: procure 页面找不到该行")
            else:
                for testid, keys in LIST_BUTTONS.items():
                    expected = 1 if any(action_of(actions, key) for key in keys) else 0
                    actual = loc.locator(f"[data-testid={testid}]").count()
                    if expected != actual:
                        bad.append(f"{testid} 期望 {expected} 实得 {actual}")
            report.check("list.procure_allowedActions", not bad,
                         f"procure 行内按钮与 allowedActions 一致（令牌 {actions}）" if not bad else "；".join(bad))
        assign_visible = loc.locator("[data-testid=procurement-assign]").count() if loc.count() else 0
        if actions is not None and action_of(actions, "ASSIGN"):
            report.record("list.procure_assign", "PASS",
                          f"procure 的 allowedActions 含 ASSIGN 类令牌，页面显示指派 {assign_visible} 个（数据状态使然）")
        else:
            report.check("list.procure_assign", assign_visible == 0,
                         f"procure 不该有「指派」按钮，实际 {assign_visible} 个")
        report.shots.append(snap(page2, f"p3ui-02-list-procure-{RUN_KEY}"))
    except Exception as exc:  # noqa: BLE001
        report.fail("list.procure_exception", f"{type(exc).__name__}: {exc}")
    finally:
        if ctx2 is not None:
            ctx2.close()


# --------------------------------------------------------------------------- #
# 场景 2：采购详情 + 独立复核对话框
# --------------------------------------------------------------------------- #
def scenario_detail(browser: Browser, client: SutClient, front: str, report: Report,
                    discovered: dict[str, Any]) -> None:
    pid = discovered["procurementId"]
    detail = discovered["detail"]
    if not pid or not detail:
        report.skip("detail.page", "没有可用的采购单（列表为空且未传 --procurement-id），详情页无法取证")
        report.skip("detail.review_dialog", "同上：没有采购单")
        return

    ctx = page = None
    try:
        ctx, page = open_page(browser, client, "schclerk", front)
        ok = goto(page, front, f"/asset/procurement/detail/{pid}", "procurement-detail-page")
        report.check("detail.page_renders", ok,
                     f"采购详情 #{pid} 渲染（{discovered['pickReason']}）" if ok else f"详情页未渲染 {page.url}")
        if not ok:
            report.shots.append(snap(page, f"p3ui-03-detail-FAIL-{RUN_KEY}"))
            return
        missing = [f"{label}({testid})" for testid, label in DETAIL_BLOCKS
                   if count(page, f"[data-testid={testid}]") != 1]
        report.check("detail.six_blocks", not missing,
                     "合同/明细/到货/实物单元/候选/时间线 六区块齐全" if not missing else f"缺区块：{missing}")

        procurement = detail.get("procurement") or {}
        status_tag = page.locator("[data-testid=procurement-detail-status]")
        got = status_tag.first.get_attribute("data-status") if status_tag.count() else None
        report.check("detail.status_tag", got == str(procurement.get("status")),
                     f"采购状态标签 {got} / 接口 {procurement.get('status')}；"
                     f"合同状态 {((detail.get('contract') or {}).get('status')) or '无合同'}")

        checks = (
            ("detail.lines_rows", "[data-testid=procurement-lines]", len(detail.get("lines") or []), "合同明细"),
            ("detail.receipts_rows", "[data-testid=procurement-receipts]", len(detail.get("receipts") or []), "到货记录"),
            ("detail.units_rows", "[data-testid=procurement-units]", len(detail.get("units") or []), "实物单元"),
            ("detail.candidates_rows", "[data-testid=procurement-candidates]", len(detail.get("candidates") or []), "建账候选"),
        )
        for step, selector, expected, label in checks:
            actual = count(page, f"{selector} .el-table__body tr")
            report.check(step, actual == expected, f"{label}行 接口 {expected} / 页面 {actual}")
        timeline_api = len(detail.get("timeline") or [])
        timeline_ui = count(page, "[data-testid=procurement-timeline] .el-timeline-item")
        report.check("detail.timeline_rows", timeline_ui == timeline_api,
                     f"时间线条目 接口 {timeline_api} / 页面 {timeline_ui}")

        actions = detail.get("allowedActions") or []
        bad = [f"{testid} 期望 {1 if any(action_of(actions, k) for k in keys) else 0} "
               f"实得 {count(page, f'[data-testid={testid}]')}"
               for testid, keys in DETAIL_BUTTONS.items()
               if (1 if any(action_of(actions, k) for k in keys) else 0) != count(page, f"[data-testid={testid}]")]
        report.check("detail.action_buttons", not bad,
                     f"详情动作按钮与 allowedActions 一致（令牌 {actions}）" if not bad else "；".join(bad))
        report.shots.append(snap(page, f"p3ui-03-detail-{RUN_KEY}"))
    except Exception as exc:  # noqa: BLE001
        report.fail("detail.exception", f"{type(exc).__name__}: {exc}")
        if page is not None:
            try:
                report.shots.append(snap(page, f"p3ui-03-detail-FAIL-{RUN_KEY}"))
            except Exception:
                pass
    finally:
        if ctx is not None:
            ctx.close()

    # 独立复核：需要一张 IN_REVIEW 且 reviewer=schappr 的合同
    reviewable = find_reviewable(client, discovered["listRows"], discovered["procurementId"])
    if reviewable is None:
        rows = discovered["listRows"]
        report.skip("detail.review_dialog",
                    f"没有「合同 IN_REVIEW 且 reviewer=schappr」的采购（候选 {len(rows)} 条）。"
                    "只读约束下无法自造：需要写入型脚本留一张送审到 schappr 的合同，或用 --procurement-id 指定")
        return

    rpid, rdetail = reviewable
    ctx2 = page2 = None
    try:
        ctx2, page2 = open_page(browser, client, "schappr", front)
        ok = goto(page2, front, f"/asset/procurement/detail/{rpid}?action=review", "procurement-detail-page")
        if not ok:
            report.fail("detail.review_dialog", f"schappr 打不开采购详情 #{rpid}，当前 URL {page2.url}")
            return
        visible = wait_until(lambda: page2.locator("[data-testid=procurement-review-form]").is_visible(), 15.0)
        report.check("detail.review_dialog", visible,
                     f"`?action=review` 直接打开独立复核对话框（采购 #{rpid}）"
                     if visible else "带 action=review 进入但没有弹出复核对话框")
        if visible:
            fields = ["procurement-review-decision", "procurement-review-comment", "procurement-review-submit"]
            report.check("detail.review_fields",
                         all(count(page2, f"[data-testid={tid}]") == 1 for tid in fields),
                         "复核对话框含「决定 / 意见 / 提交复核」三个元素（未提交）")
            report.shots.append(snap(page2, f"p3ui-04-review-dialog-{RUN_KEY}"))
        report.record("detail.review_tokens", "PASS",
                      f"schappr 在 #{rpid} 上的 allowedActions = {rdetail.get('allowedActions')}")
    except Exception as exc:  # noqa: BLE001
        report.fail("detail.review_exception", f"{type(exc).__name__}: {exc}")
    finally:
        if ctx2 is not None:
            ctx2.close()


# --------------------------------------------------------------------------- #
# 场景 3：到货登记（用 procure；默认不提交，--prepare 才真登记）
# --------------------------------------------------------------------------- #
def post_json(page: Page, url_part: str, action: Callable[[], None],
              timeout: int = 25_000) -> dict[str, Any]:
    """执行一个会发 POST 的页面动作，并把那次响应（status/body）留下。"""
    try:
        with page.expect_response(lambda r: url_part in r.url and r.request.method == "POST",
                                  timeout=timeout) as info:
            action()
        resp = info.value
        body: Any = None
        try:
            body = resp.json()
        except Exception:  # noqa: BLE001
            body = None
        return {"url": resp.url, "status": resp.status, "body": body}
    except Exception as exc:  # noqa: BLE001
        return {"error": f"{type(exc).__name__}: {exc}"}


def resp_ok(resp: dict[str, Any]) -> bool:
    body = (resp or {}).get("body")
    return (resp or {}).get("status") == 200 and isinstance(body, dict) and int(body.get("code") or 0) == 200


def register_units_ui(page: Page, serial_prefix: str, count: int) -> dict[str, Any]:
    """到货登记页：逐台填序列号（含「加一台」）后真登记。"""
    serials = page.locator("[data-testid=receipt-unit-serial]")
    if serials.count() == 0:
        return {"error": "登记区未展开（没有可到货 > 0 的合同行）"}
    serials.nth(0).fill(f"{serial_prefix}-01")
    for index in range(1, count):
        page.locator("[data-testid=receipt-unit-add]").first.click()
        page.wait_for_timeout(400)
        page.locator("[data-testid=receipt-unit-serial]").nth(index).fill(f"{serial_prefix}-{index + 1:02d}")
    page.locator("[data-testid=receipt-delivery-no]").first.fill(f"{serial_prefix}-DN")
    resp = post_json(page, "/asset/receipts",
                     lambda: page.locator("[data-testid=receipt-submit]").first.click())
    page.wait_for_timeout(2000)
    return resp


def advance_unit_ui(page: Page, serial: str, label: str) -> dict[str, Any]:
    """实物单元推进：点行内动作 → 弹窗填说明 → 提交（服务端状态机校验）。"""
    row = page.locator("[data-testid=receipt-unit-table] .el-table__body tr", has_text=serial).first
    if row.count() == 0:
        return {"error": f"单元表里找不到 {serial}"}
    row.locator("[data-testid=receipt-unit-advance]", has_text=label).first.click()
    page.wait_for_selector("[data-testid=receipt-advance-form]", timeout=15_000)
    page.fill("[data-testid=receipt-advance-remark]", f"{RUN_KEY} 页面推进：{label}")
    resp = post_json(page, "/unit-status",
                     lambda: page.locator("[data-testid=receipt-advance-submit]").first.click())
    page.wait_for_timeout(2000)
    return resp


def write_receipt_flow(page: Page, client: SutClient, report: Report, prepared: dict[str, Any],
                       browser: Browser, front: str) -> dict[str, Any]:
    """写模式：procure 页面登记 2 台 → 推进 1 台到待验收 → 换 schclerk 勾选并发起验收。

    为什么换人：`POST /asset/receipts` 要 `asset:receipt:add`（procure 有），
    `POST /asset/device-acceptances/from-units` 要 `asset:device:acceptance:assign`（schclerk 有、
    procure 没有）。所以「勾选后按钮可用」这条必须在 schclerk 会话里取证；
    procure 会话要验证相反的一面——按钮 disabled 且给出「当前账号没有发起验收的权限」提示
    （见 scenario_receipt 的 receipt.accept_button_gated）。
    """
    out: dict[str, Any] = {}
    pid = int(prepared["procurementId"])
    prefix = f"{prepared.get('mark') or RUN_KEY}-UI"
    resp = register_units_ui(page, prefix, 2)
    out["register"] = resp
    body = (resp or {}).get("body") or {}
    report.check("receipt.register_units", resp_ok(resp),
                 f"页面登记到货 2 台：HTTP {(resp or {}).get('status')} "
                 f"body={json.dumps(body, ensure_ascii=False)[:300]}")

    serial1, serial2 = f"{prefix}-01", f"{prefix}-02"
    step1 = advance_unit_ui(page, serial1, "开始安装")
    step2 = advance_unit_ui(page, serial1, "提交待验收")
    out["advance"] = [step1, step2]
    report.check("receipt.unit_advance_ready", resp_ok(step1) and resp_ok(step2),
                 f"{serial1} 页面推进 RECEIVED→INSTALLING→READY_FOR_ACCEPTANCE："
                 f"HTTP {(step1 or {}).get('status')}/{(step2 or {}).get('status')}")
    units = client.db_read(
        "SELECT unit_id, serial_no, status, acceptance_id FROM asset_receipt_unit "
        "WHERE serial_no IN (%s, %s) ORDER BY serial_no", (serial1, serial2))
    out["units"] = units
    report.check("receipt.units_persisted",
                 {u["serial_no"]: u["status"] for u in units}
                 == {serial1: "READY_FOR_ACCEPTANCE", serial2: "RECEIVED"},
                 f"库内单元状态 {[(u['serial_no'], u['status']) for u in units]}")

    reviewer_uid = client.user_id(client.runtime.creds(prepared.get("reviewerAlias") or "lab_manager01")[0])
    ctx2 = browser.new_context(viewport={"width": 1440, "height": 1000})
    page2 = ctx2.new_page()
    page2.set_default_timeout(20_000)
    seen2: list[tuple[str, str]] = []
    page2.on("request", lambda req: seen2.append((req.method, req.url)))
    try:
        login(page2, front, *client.runtime.creds("schclerk"))
        if not goto(page2, front, f"/asset/receipt?procurementId={pid}", "receipt-page"):
            report.fail("receipt.accept_page", f"schclerk 打不开到货页 {page2.url}")
            return out
        row = page2.locator("[data-testid=receipt-unit-table] .el-table__body tr", has_text=serial1).first
        row.wait_for(state="visible", timeout=20_000)
        row.locator(".el-checkbox").first.click()
        page2.wait_for_timeout(500)
        button = page2.locator("[data-testid=receipt-start-acceptance]").first
        enabled = button.is_enabled()
        label = button.inner_text()
        report.check("receipt.select_unit_enables_acceptance", enabled and "1" in label,
                     f"勾选 1 台待验收单元后按钮可用={enabled}，文案 {label.strip()!r}")
        button.click()
        page2.wait_for_selector("[data-testid=receipt-acceptance-form]", timeout=15_000)
        # 按姓名点选，不用「输入 uid + 回车」：allow-create 下拉在有候选时 default-first-option
        # 会选中第一条（可能是别人），验收负责人选错会被服务端以「必须是目标实验室现任负责人」拒绝。
        nick = client.db_scalar(
            "SELECT coalesce(nullif(trim(nick_name), ''), user_name) FROM sys_user WHERE user_id=%s",
            (reviewer_uid,))
        page2.locator("[data-testid=receipt-acceptance-reviewer]").first.click()
        page2.wait_for_timeout(900)
        options = page2.locator(".el-select-dropdown__item:visible")
        if nick and options.count():
            hit = options.filter(has_text=str(nick)).first
            if hit.count():
                hit.click()
            else:
                page2.locator("[data-testid=receipt-acceptance-reviewer] input").first.fill(str(reviewer_uid))
                page2.keyboard.press("Enter")
        else:
            page2.locator("[data-testid=receipt-acceptance-reviewer] input").first.fill(str(reviewer_uid))
            page2.keyboard.press("Enter")
        page2.wait_for_timeout(500)
        accept_resp = post_json(page2, "/device-acceptances/from-units",
                                lambda: page2.locator("[data-testid=receipt-acceptance-submit]").first.click())
        page2.wait_for_timeout(2200)
        out["acceptance"] = accept_resp
        acc_ids = ((accept_resp or {}).get("body") or {}).get("data", {}).get("acceptanceIds") or []
        report.check("receipt.start_acceptance", resp_ok(accept_resp) and bool(acc_ids),
                     f"schclerk 页面发起验收成功：acceptanceIds={acc_ids}")
        out["acceptanceIds"] = acc_ids
        if acc_ids:
            out["acceptanceCode"] = client.db_scalar(
                "SELECT acceptance_code FROM asset_device_acceptance WHERE acceptance_id=%s",
                (int(acc_ids[0]),))
        out["shot"] = snap(page2, f"p3ui-05d-acceptance-started-{RUN_KEY}")
        report.shots.append(out["shot"])
        posts2 = [f"{m} {u}" for m, u in seen2 if m == "POST"]
        # /dev-api/login 是 session 建立，不是业务写；业务写只允许 from-units
        unexpected = [p for p in posts2
                      if "/device-acceptances/from-units" not in p and "/dev-api/login" not in p]
        report.check("receipt.accept_write_scope", not unexpected,
                     f"schclerk 页面只发了发起验收的 POST：{posts2}"
                     if not unexpected else f"意外写请求：{unexpected}")
    finally:
        ctx2.close()
    return out


def scenario_receipt(browser: Browser, client: SutClient, front: str, report: Report,
                     discovered: dict[str, Any], write: bool = False,
                     prepared: dict[str, Any] | None = None) -> dict[str, Any]:
    pid = discovered["procurementId"]
    detail = discovered["detail"]
    out: dict[str, Any] = {}
    if not pid or not detail:
        report.skip("receipt.page", "没有可用的采购单，到货登记页无法取证")
        return out
    lines = detail.get("lines") or []
    posted: list[tuple[str, str]] = []
    ctx = page = None
    try:
        ctx, page = open_page(browser, client, "procure", front)
        page.on("request", lambda req: posted.append((req.method, req.url)))
        ok = goto(page, front, f"/asset/receipt?procurementId={pid}", "receipt-page")
        report.check("receipt.page_renders", ok,
                     f"到货登记页渲染（procurementId={pid}）" if ok else f"到货登记页未渲染 {page.url}")
        if not ok:
            report.shots.append(snap(page, f"p3ui-05-receipt-FAIL-{RUN_KEY}"))
            return out

        code = str((detail.get("procurement") or {}).get("procurementCode") or "")
        select_box = page.locator("[data-testid=receipt-procurement]").first
        selected = wait_until(lambda: code and code in select_box.inner_text(), 15.0)
        report.check("receipt.procurement_autoselected", selected,
                     f"query 的 procurementId 自动选中 {code}"
                     if selected else f"没有自动选中，当前下拉文本 {select_box.inner_text().strip()!r}")

        line_rows = count(page, "[data-testid=receipt-lines] .el-table__body tr")
        report.check("receipt.lines_rows", line_rows == len(lines),
                     f"合同行 接口 {len(lines)} / 页面 {line_rows}")
        remaining = texts(page, "[data-testid=receipt-line-remaining]")
        api_remaining = [int(line.get("quantity") or 0) - int(line.get("receivedQuantity") or 0) for line in lines]
        report.check("receipt.remaining_visible",
                     len(remaining) == len(lines) and [int(v) for v in remaining if v.lstrip('-').isdigit()] == api_remaining,
                     f"「可到货」页面 {remaining} / 接口 {api_remaining}")

        # 到货登记与发起验收是两套权限：procure 有 asset:receipt:add、没有
        # asset:device:acceptance:assign，所以「勾选单元发起验收」必须是 disabled + 给出原因，
        # 不能靠「点了再被服务端 403」来发现没权限（allowedActions 的 ACCEPTANCE_CREATE 就是这条闸）。
        has_assign = "asset:device:acceptance:assign" in permissions_of(client, "procure")
        start_btn = page.locator("[data-testid=receipt-start-acceptance]").first
        denied_el = page.locator("[data-testid=receipt-start-acceptance-denied]").first
        denied_visible = denied_el.count() > 0 and denied_el.is_visible()
        denied_text = denied_el.inner_text().strip() if denied_visible else ""
        # 注意：discover() 的 detail 是 **schclerk** 视角，不能拿来判断 procure 的令牌，
        # 否则「自己有权限」会被读成「页面漏了闸」。这里单独取 procure 自己的 allowedActions。
        procure_detail = api_data(client, "procure", f"/asset/procurements/{pid}") or {}
        details = procure_detail.get("allowedActions") or []
        if has_assign:
            report.check("receipt.accept_button_gated",
                         start_btn.count() == 1 and not denied_visible,
                         "procure 持验收指派权：按钮渲染且无「无权限」提示")
        else:
            report.check("receipt.accept_button_gated",
                         ("ACCEPTANCE_CREATE" not in details) and (not start_btn.is_enabled())
                         and denied_visible and "验收" in denied_text,
                         f"procure 无验收指派权：allowedActions 无 ACCEPTANCE_CREATE="
                         f"{'ACCEPTANCE_CREATE' not in details}，按钮可用={start_btn.is_enabled()}，"
                         f"提示={denied_text!r}")

        rows_sel = "[data-testid=receipt-units-form] .el-table__body tr"
        if count(page, "[data-testid=receipt-unit-add]") == 0:
            report.skip("receipt.units_edit",
                        "当前没有「可到货 > 0」的合同行，登记区未展开，序列号行加/删无从取证")
        else:
            before = count(page, rows_sel)
            click(page, "[data-testid=receipt-unit-add]")
            page.wait_for_timeout(500)
            added = count(page, rows_sel)
            serials = count(page, "[data-testid=receipt-unit-serial]")
            click(page, "[data-testid=receipt-unit-remove]")
            page.wait_for_timeout(500)
            removed = count(page, rows_sel)
            report.check("receipt.units_edit",
                         added == before + 1 and removed == added - 1 and serials >= 1,
                         f"序列号行 初始 {before} → 加 {added} → 删 {removed}；序列号输入框 {serials} 个")
            report.shots.append(snap(page, f"p3ui-05-receipt-{RUN_KEY}"))

        # ---- 4. 实物单元表：行数 / 状态标签 / 推进按钮（只读，不点推进） ----
        units_api = detail.get("units") or []
        unit_rows_sel = "[data-testid=receipt-unit-table] .el-table__body tr"
        unit_rows = count(page, unit_rows_sel)
        report.check("receipt.unit_rows", unit_rows == len(units_api),
                     f"实物单元行 接口 {len(units_api)} / 页面 {unit_rows}")
        if units_api:
            status_bad = []
            for unit in units_api:
                serial = str(unit.get("serialNo") or "")
                loc = page.locator(unit_rows_sel, has_text=serial).first if serial else None
                if loc is None or loc.count() == 0:
                    status_bad.append(f"单元 {unit.get('unitId')}（{serial}）在页面上找不到")
                    continue
                tag = loc.locator("[data-testid=receipt-unit-status]")
                got = tag.first.get_attribute("data-status") if tag.count() else None
                if got != str(unit.get("status")):
                    status_bad.append(f"单元 {unit.get('unitId')}: 状态标签 {got} != {unit.get('status')}")
                # 推进按钮数量要与页面状态机一致（RECEIVED 2 / INSTALLING 3 / READY 2 / RECTIFYING 2 / 其余 0）
                expected_next = len(UNIT_NEXT_ACTIONS.get(str(unit.get("status")), ()))
                actual_next = loc.locator("[data-testid=receipt-unit-advance]").count()
                if expected_next != actual_next:
                    status_bad.append(
                        f"单元 {unit.get('unitId')}（{unit.get('status')}）: 推进按钮 期望 {expected_next} 实得 {actual_next}")
                if str(unit.get("status")) == "RETURN_PENDING" and loc.locator("[data-testid=receipt-unit-return]").count() != 1:
                    status_bad.append(f"单元 {unit.get('unitId')}: RETURN_PENDING 行缺「确认退货」按钮")
            report.check("receipt.unit_status_and_actions", not status_bad,
                         f"{len(units_api)} 台单元的状态标签与推进按钮与页面状态机一致"
                         if not status_bad else "；".join(status_bad[:6]))

            # 勾选一台「待验收」单元 → 「发起验收」按钮应可用（只勾选，不提交）
            ready = [unit for unit in units_api if unit.get("status") == "READY_FOR_ACCEPTANCE"]
            if ready:
                serial = str(ready[0].get("serialNo") or "")
                loc = page.locator(unit_rows_sel, has_text=serial).first
                loc.locator(".el-checkbox").first.click()
                page.wait_for_timeout(500)
                enabled = page.locator("[data-testid=receipt-start-acceptance]").first.is_enabled()
                label = page.locator("[data-testid=receipt-start-acceptance]").first.inner_text()
                report.check("receipt.select_unit_enables_acceptance", enabled and "1" in label,
                             f"勾选 1 台待验收单元后按钮可用，文案 {label.strip()!r}")
                loc.locator(".el-checkbox").first.click()   # 取消勾选，回到初始状态
                page.wait_for_timeout(300)
            else:
                if not write:
                    report.skip("receipt.select_unit_enables_acceptance",
                                "该采购没有 READY_FOR_ACCEPTANCE 的单元，勾选后按钮可用性无从取证")
        report.shots.append(snap(page, f"p3ui-05b-receipt-units-{RUN_KEY}"))

        if write:
            out = write_receipt_flow(page, client, report, prepared or {}, browser, front)
            report.shots.append(snap(page, f"p3ui-05c-receipt-written-{RUN_KEY}"))
            posts = [f"{m} {u}" for m, u in posted if m == "POST"]
            allowed = ("/asset/receipts", "/unit-status", "/device-acceptances/from-units")
            bad = [p for p in posts if not any(marker in p for marker in allowed)]
            report.check("receipt.write_scope", not bad,
                         f"写模式的 POST 只落在到货/单元/发起验收：{posts}"
                         if not bad else f"越界写请求：{bad}")
        else:
            posts = [f"{m} {u}" for m, u in posted if m == "POST"]
            report.check("receipt.no_write", not posts,
                         "全程只读：没有发出任何 POST" if not posts else f"意外写请求：{posts}")
    except Exception as exc:  # noqa: BLE001
        report.fail("receipt.exception", f"{type(exc).__name__}: {exc}")
        if page is not None:
            try:
                report.shots.append(snap(page, f"p3ui-05-receipt-FAIL-{RUN_KEY}"))
            except Exception:
                pass
    finally:
        if ctx is not None:
            ctx.close()
    return out


# --------------------------------------------------------------------------- #
# 场景 4：供应商列表 + 新增对话框（不提交）
# --------------------------------------------------------------------------- #
def scenario_supplier(browser: Browser, client: SutClient, front: str, report: Report) -> None:
    api_suppliers = api_rows(client, "schclerk", "/asset/suppliers", {"pageNum": 1, "pageSize": 10})
    posted: list[tuple[str, str]] = []
    ctx = page = None
    try:
        ctx, page = open_page(browser, client, "schclerk", front)
        page.on("request", lambda req: posted.append((req.method, req.url)))
        ok = goto(page, front, "/asset/supplier", "supplier-page")
        report.check("supplier.page_renders", ok, "供应商页渲染" if ok else f"供应商页未渲染 {page.url}")
        if not ok:
            report.shots.append(snap(page, f"p3ui-06-supplier-FAIL-{RUN_KEY}"))
            return
        rows = count(page, "[data-testid=supplier-table] .el-table__body tr")
        codes = [value.strip() for value in texts(page, "[data-testid=supplier-code]")]
        report.check("supplier.rows", rows == len(api_suppliers) and rows >= 2,
                     f"接口 {len(api_suppliers)} 行 / 页面 {rows} 行，编码 {codes[:4]}")
        report.check("supplier.baseline_present", {"SUP-2026-001", "SUP-2026-002"}.issubset(set(codes)),
                     f"052 基准供应商 SUP-2026-001/002 在列表中：{codes[:6]}")
        report.shots.append(snap(page, f"p3ui-06-supplier-{RUN_KEY}"))

        click(page, "[data-testid=supplier-create]")
        if not wait_until(lambda: page.locator("[data-testid=supplier-form]").is_visible(), 10.0):
            report.fail("supplier.create_dialog", "点「新增供应商」没有出现表单")
            return
        missing = [f"{label}({tid})" for tid, label in SUPPLIER_FORM_FIELDS
                   if count(page, f"[data-testid={tid}]") != 1]
        report.check("supplier.create_dialog", not missing,
                     "新增对话框 7 个字段齐全（编码/名称/信用代码/联系人/电话/地址/资质）"
                     if not missing else f"新增对话框缺字段：{missing}")
        report.shots.append(snap(page, f"p3ui-07-supplier-dialog-{RUN_KEY}"))
        click(page, ".el-dialog:has-text('新增供应商') button:has-text('取消')")
        page.wait_for_timeout(600)
        closed = not page.locator("[data-testid=supplier-form]").is_visible()
        supplier_posts = [u for m, u in posted if m == "POST" and "/asset/suppliers" in u]
        report.check("supplier.dialog_closed_without_submit", closed and not supplier_posts,
                     "取消关闭、没有 POST /asset/suppliers（不留脏数据）"
                     if closed and not supplier_posts else f"关闭={closed}，POST={supplier_posts}")
    except Exception as exc:  # noqa: BLE001
        report.fail("supplier.exception", f"{type(exc).__name__}: {exc}")
        if page is not None:
            try:
                report.shots.append(snap(page, f"p3ui-06-supplier-FAIL-{RUN_KEY}"))
            except Exception:
                pass
    finally:
        if ctx is not None:
            ctx.close()


# --------------------------------------------------------------------------- #
# 场景 5：验收页（新命令 + 旧 pass/fail 停用）
# --------------------------------------------------------------------------- #
def scenario_acceptance(browser: Browser, client: SutClient, front: str, report: Report,
                        target_code: str | None = None) -> None:
    perms = permissions_of(client, "schclerk")
    # 页面默认不筛状态，取同一页（pageSize=10）再在前端筛 PENDING，才能和页面上真实可见的行对齐
    page_rows = api_rows(client, "schclerk", "/asset/device-acceptances", {"pageNum": 1, "pageSize": 10})
    pending = [row for row in page_rows if (row.get("acceptanceStatus") or "") == "PENDING"]
    if target_code:
        # 写模式新建的验收单必须自己进第一页（列表按 acceptance_id desc），否则 skip 的定性不可信
        targeted = [row for row in pending if row.get("acceptanceCode") == target_code]
        if targeted:
            pending = targeted + [row for row in pending if row is not targeted[0]]
    seen: list[tuple[str, str]] = []
    ctx = page = None
    try:
        ctx, page = open_page(browser, client, "schclerk", front)
        page.on("request", lambda req: seen.append((req.method, req.url)))
        ok = goto(page, front, "/asset/acceptance", "device-acceptance-page")
        report.check("acceptance.page_renders", ok, "验收页渲染" if ok else f"验收页未渲染 {page.url}")
        if not ok:
            report.shots.append(snap(page, f"p3ui-08-acceptance-FAIL-{RUN_KEY}"))
            return
        report.check("acceptance.from_units_button",
                     count(page, "[data-testid=device-acceptance-from-units]") == 1,
                     "「从实物单元发起验收」按钮在")
        report.check("acceptance.legacy_create_button",
                     count(page, "[data-testid=device-acceptance-create]") == 1,
                     "旧「登记验收」按钮保留")
        report.check("acceptance.candidates_panel",
                     count(page, "[data-testid=device-acceptance-candidates-card]") == 1,
                     "建账候选面板在")

        # 发起验收对话框：打开即关，不提交
        click(page, "[data-testid=device-acceptance-from-units]")
        if wait_until(lambda: page.locator("[data-testid=device-acceptance-from-units-form]").is_visible(), 10.0):
            fields = ["device-acceptance-from-units-procurement", "device-acceptance-from-units-reviewer",
                      "device-acceptance-from-units-members", "device-acceptance-from-units-submit"]
            missing = [tid for tid in fields if count(page, f"[data-testid={tid}]") != 1]
            report.check("acceptance.from_units_dialog", not missing,
                         "发起验收对话框含采购选择/负责人/成员/提交" if not missing else f"缺字段 {missing}")
            report.shots.append(snap(page, f"p3ui-08a-from-units-{RUN_KEY}"))
            click(page, ".el-dialog:has-text('从实物单元发起验收') button:has-text('取消')")
            page.wait_for_timeout(500)
        else:
            report.fail("acceptance.from_units_dialog", "点「从实物单元发起验收」没有出现对话框")

        # 新命令按钮按权限出现（指派属于 schclerk，检查/结论属于验收负责人/成员）
        expect_check = "asset:device:acceptance:check" in perms
        expect_conclude = "asset:device:acceptance:conclude" in perms
        expect_assign = "asset:device:acceptance:assign" in perms
        ui_assign = 0
        ui_check = 0
        ui_conclude = 0
        for row in pending:
            code = str(row.get("acceptanceCode") or "")
            loc = row_locator(page, "device-acceptance-table", code)
            if loc.count() == 0:
                continue
            ui_assign += loc.locator("[data-testid=device-acceptance-assign]").count()
            ui_check += loc.locator("[data-testid=device-acceptance-check]").count()
            ui_conclude += loc.locator("[data-testid=device-acceptance-conclude]").count()
        expected_rows = len(pending)
        report.check("acceptance.buttons_follow_perms",
                     ui_assign == (expected_rows if expect_assign else 0)
                     and ui_check == (expected_rows if expect_check else 0)
                     and ui_conclude == (expected_rows if expect_conclude else 0),
                     f"PENDING {expected_rows} 行；指派 {ui_assign}(perm={expect_assign}) "
                     f"检查 {ui_check}(perm={expect_check}) 结论 {ui_conclude}(perm={expect_conclude})")
        report.record("acceptance.tokens_info", "PASS",
                      f"schclerk 的验收相关权限：assign={expect_assign} check={expect_check} conclude={expect_conclude}")
        report.shots.append(snap(page, f"p3ui-09-acceptance-{RUN_KEY}"))

        if not pending:
            report.skip("acceptance.legacy_blocked", "环境里没有 PENDING 验收单，旧 pass/fail 按钮不渲染，停用提示无从点击验证")
            return
        code = str(pending[0].get("acceptanceCode") or "")
        loc = row_locator(page, "device-acceptance-table", code)
        if loc.count() == 0:
            report.skip("acceptance.legacy_blocked", f"PENDING 验收单 {code} 不在页面第一页")
            return

        def legacy_clicks(button: str, keyword: str) -> tuple[bool, list[str]]:
            seen.clear()
            click_locator(loc.locator(f"[data-testid={button}]").first)
            page.wait_for_timeout(1200)
            toast = " ".join(texts(page, ".el-message"))
            bad = [f"{m} {u}" for m, u in seen
                   if m == "POST" and "/asset/device-acceptances/" in u and u.rstrip("/").endswith(("/pass", "/fail"))]
            return (keyword in toast and "已停用" in toast), bad

        ok_pass, bad_pass = legacy_clicks("device-acceptance-pass", "验收结论")
        report.check("acceptance.legacy_pass_blocked", ok_pass,
                     f"点旧「通过」只提示「已停用，请走验收结论」；实际提示 {texts(page, '.el-message')}")
        report.check("acceptance.legacy_pass_no_request", not bad_pass,
                     "没有发出 POST /pass" if not bad_pass else f"仍打了旧接口：{bad_pass}")
        ok_fail, bad_fail = legacy_clicks("device-acceptance-fail", "验收结论")
        report.check("acceptance.legacy_fail_blocked", ok_fail,
                     f"点旧「不通过」同样只提示「已停用」；实际提示 {texts(page, '.el-message')}")
        report.check("acceptance.legacy_fail_no_request", not bad_fail,
                     "没有发出 POST /fail" if not bad_fail else f"仍打了旧接口：{bad_fail}")
        report.shots.append(snap(page, f"p3ui-10-acceptance-legacy-{RUN_KEY}"))

        # 详情 + 多轮：列表 sourceUnitId 过滤已可用，详情弹窗里应能看到该单元的历史轮次。
        # 注意多轮表是详情打开后异步拉的，必须等行出现再断言（否则会误判 0 行）。
        expect_rounds = pending[0].get("sourceUnitId") is not None
        click_locator(loc.locator("[data-testid=device-acceptance-detail]").first)
        opened = wait_until(lambda: page.locator("[data-testid=device-acceptance-detail-panel]").is_visible(), 12.0)
        if not opened:
            report.fail("acceptance.detail_and_rounds", f"点详情后没有打开验收详情弹窗（{code}）")
        elif not expect_rounds:
            report.skip("acceptance.detail_and_rounds",
                        f"验收 {code} 是旧验收单（sourceUnitId 为空），多轮表本就为空，无法取证多轮渲染")
        else:
            got = wait_until(
                lambda: count(page, "[data-testid=device-acceptance-rounds] .el-table__body tr") >= 1, 12.0)
            rounds = count(page, "[data-testid=device-acceptance-rounds] .el-table__body tr")
            report.check("acceptance.detail_and_rounds", got and rounds >= 1,
                         f"验收 {code}（单元 {pending[0].get('sourceUnitId')}）详情多轮表 {rounds} 行")
            report.shots.append(snap(page, f"p3ui-11-acceptance-rounds-{RUN_KEY}"))
        if opened:
            click(page, "[data-testid=device-acceptance-detail-close]")
            page.wait_for_timeout(400)
    except Exception as exc:  # noqa: BLE001
        report.fail("acceptance.exception", f"{type(exc).__name__}: {exc}")
        if page is not None:
            try:
                report.shots.append(snap(page, f"p3ui-08-acceptance-FAIL-{RUN_KEY}"))
            except Exception:
                pass
    finally:
        if ctx is not None:
            ctx.close()


# --------------------------------------------------------------------------- #
def main() -> int:
    parser = argparse.ArgumentParser(description="P3 页面取证（默认只读；--prepare 走真实写页面）")
    parser.add_argument("--procurement-id", type=int, default=None, help="指定采购单（否则只读自动发现）")
    parser.add_argument("--front", default=None, help="覆盖前端地址（默认按运行时库名从 .local/env.json 反查）")
    parser.add_argument("--env", default=None, help="环境代码 env_a/env_b/env_variant（给了就按它选库与前端）")
    parser.add_argument("--prepare", action="store_true",
                        help="建夹具并在页面上做 到货登记/单元推进/发起验收（补三条历史 SKIP）")
    parser.add_argument("--fixtures", default=None,
                        help="复用 seed_p3_ui_fixtures 产出的 JSON（不重复建前置，只做页面动作）")
    parser.add_argument("--run-key", default=None, help="夹具 runKey（默认 P3UI<日期_时分秒>）")
    parser.add_argument("--keep", action="store_true", help="保留夹具（默认写证据后按 runKey 清理）")
    parser.add_argument("--headed", action="store_true", help="显示浏览器窗口")
    parser.add_argument("--strict", action="store_true", help="把 SKIP 也当失败（前置数据齐备后再用）")
    args = parser.parse_args()

    client = SutClient(load_runtime_env(args.env)) if args.env else SutClient()
    if args.front:
        front = args.front.rstrip("/")
    elif args.env:
        front = front_url_of(args.env).rstrip("/")
    else:
        front = front_url(client).rstrip("/")
    report = Report()
    print(f"[meta] front={front} backend={client.runtime.base_url} db={client.runtime.db.database}")

    prepared: dict[str, Any] | None = None
    write = False
    if args.fixtures:
        prepared = json.loads(Path(args.fixtures).read_text(encoding="utf-8"))
        write = True
    elif args.prepare:
        run_key = args.run_key or p3seed.new_run_key()
        prepared = p3seed.prepare(client, run_key)
        write = True
        print(f"[prepare] {json.dumps(prepared, ensure_ascii=False, default=str)}")

    discovered: dict[str, Any] = {"listRows": [], "procurementId": None, "detail": None, "pickReason": ""}
    try:
        forced_id = args.procurement_id or (int(prepared["procurementId"]) if prepared else None)
        discovered = discover(client, forced_id)
        picked = discovered["procurementId"]
        report.check("pre.api_procurements",
                     bool(discovered["listRows"]) or forced_id is not None,
                     f"只读发现采购 {len(discovered['listRows'])} 条；选中 {picked}（{discovered['pickReason'] or '无可选'}）")
    except Exception as exc:  # noqa: BLE001
        report.fail("pre.api_procurements", f"{type(exc).__name__}: {exc}")

    receipt_out: dict[str, Any] = {}
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=not args.headed)
            scenario_list(browser, client, front, report)
            scenario_detail(browser, client, front, report, discovered)
            receipt_out = scenario_receipt(browser, client, front, report, discovered,
                                           write=write, prepared=prepared)
            scenario_supplier(browser, client, front, report)
            scenario_acceptance(browser, client, front, report,
                                target_code=receipt_out.get("acceptanceCode"))
            browser.close()
    except Exception as exc:  # noqa: BLE001 - 浏览器起不来要留完整栈
        report.fail("browser.launch", f"{type(exc).__name__}: {exc}")
        traceback.print_exc()

    counts = report.counts()
    failed = [{"step": k, **v} for k, v in report.steps.items() if v["status"] == "FAIL"]
    skipped = [{"step": k, **v} for k, v in report.steps.items() if v["status"] == "SKIP"]
    warned = [{"step": k, **v} for k, v in report.steps.items() if v["status"] == "WARN"]
    detail = discovered["detail"] or {}
    results = {
        "runKey": RUN_KEY,
        "front": front,
        "backend": client.runtime.base_url,
        "database": client.runtime.db.database,
        "aliases": {"list": "schclerk", "list_procure": "procure", "review": "schappr",
                    "receipt": "procure", "supplier": "schclerk", "acceptance": "schclerk"},
        "readOnly": not write,
        "prepared": {k: v for k, v in (prepared or {}).items()},
        "receiptFlow": receipt_out,
        "procurementIdRequested": args.procurement_id,
        "discovered": {
            "procurementIds": [int(row["procurementId"]) for row in discovered["listRows"]],
            "pickedProcurementId": discovered["procurementId"],
            "pickReason": discovered["pickReason"],
            "contractId": (detail.get("contract") or {}).get("contractId"),
            "contractStatus": (detail.get("contract") or {}).get("status"),
            "allowedActions": detail.get("allowedActions"),
            "lines": len(detail.get("lines") or []),
            "receipts": len(detail.get("receipts") or []),
            "units": len(detail.get("units") or []),
            "candidates": len(detail.get("candidates") or []),
            "timeline": len(detail.get("timeline") or []),
        },
        "steps": report.steps,
        "counts": counts,
        "failed": failed,
        "skipped": skipped,
        "warned": warned,
        "gaps": report.gaps,
        "warns": report.warns,
        "shots": report.shots,
    }
    EVIDENCE.mkdir(parents=True, exist_ok=True)
    out = EVIDENCE / f"p3-ui-{RUN_KEY}.json"
    out.write_text(json.dumps(results, ensure_ascii=False, indent=2, default=str), encoding="utf-8")

    # 先存证据，再按 runKey 清理（AGENTS.md 规则 5）；清理结果与终版计数回写同一份 JSON
    if write and prepared and not args.keep:
        try:
            cleanup = p3seed.cleanup(client, prepared["runKey"], apply=True)
            results["cleanup"] = cleanup
            print("[cleanup]", json.dumps(cleanup, ensure_ascii=False, default=str)[:1200])
            after = cleanup.get("after") or {}
            if any(int(v) for v in after.values()):
                report.fail("cleanup.remaining", f"清理后仍有残留：{after}")
        except Exception as exc:  # noqa: BLE001
            report.fail("cleanup.exception", f"{type(exc).__name__}: {exc}")

    counts = report.counts()
    failed = [{"step": k, **v} for k, v in report.steps.items() if v["status"] == "FAIL"]
    skipped = [{"step": k, **v} for k, v in report.steps.items() if v["status"] == "SKIP"]
    results.update({"steps": report.steps, "counts": counts, "failed": failed,
                    "skipped": skipped, "gaps": report.gaps, "shots": report.shots})
    out.write_text(json.dumps(results, ensure_ascii=False, indent=2, default=str), encoding="utf-8")

    print("")
    print(f"pass={counts['PASS']} fail={counts['FAIL']} skip={counts['SKIP']} warn={counts['WARN']}")
    for item in failed:
        print(f"  FAIL {item['step']}: {item['detail']}")
    for item in skipped:
        print(f"  SKIP {item['step']}: {item['detail']}")
    print(f"evidence={out}")
    print(f"shots={len(report.shots)}")

    if counts["FAIL"] or (args.strict and counts["SKIP"]):
        return 1
    if counts["SKIP"]:
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
