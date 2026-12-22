# -*- coding: utf-8 -*-
"""P5 借用域：真实页面补齐验收（担保人拒绝 / 催还 / 归还 NOT_RECEIVED / 借用人报失仅上报 / 受限设备借用被拒）。

背景（本轮要证明的五件事）：
1. 校外借用的担保人必须**本人**在详情页拒绝，拒绝后单据进 REJECTED 终态，
   `sponsor_remark` 落库、`approval_instance_id` 保持空、`school_approved_by` 不被写脏。
2. 催还只发提醒：`remind_count + 1`，不改归还时间、不释放占用；借用人自己看不到催还入口。
3. 归还「未收到实物」只能由实际接收人（≠借用人）在核验页判定：状态回到 BORROWED、
   占用继续 ACTIVE、验收行 REJECTED —— 没收到设备就不能提前结束借用。
4. 借用人报失只是异常上报：置 `loss_reported_by`、`nextOwner=DISPOSAL`，
   状态/占用/赔偿责任都不变；处置入口（学校资产经办在 LOSS 处置单里选「关联在借借用」）
   能看到这笔上报，说明有人接手。
5. 受限设备借用被拒：`available-devices` 直接过滤掉带未结限制的设备（页面看不到选项）；
   已经选中的设备在提交前被报修限制，提交必须被服务端 409 拒绝，库里不留借用单。

夹具：`sql/domain/079_ai_auto_test_limited_device_loan.sql`（设备 8099，AI-AUTO- 前缀）。

用法：
    .venv\\Scripts\\python.exe scripts/verify/sut_a_redesign/probe_loan_matrix_ui.py
    ... --enable-external   # 校外策略由脚本自己开关（默认开→跑完关回）
"""
from __future__ import annotations

import json
import pathlib
import secrets
import sys
from datetime import datetime

PF = pathlib.Path(r"D:\GP-WebAutoTest")
sys.path.insert(0, str(PF))

from playwright.sync_api import sync_playwright  # noqa: E402

from scripts.verify.sut_a_redesign.client import SutClient  # noqa: E402

FRONT = "http://127.0.0.1:18090"
MARK = "AI_AUTO_TEST_LOANMATRIX_" + secrets.token_hex(3).upper()
EVIDENCE = PF / ".local" / "aredesign" / "evidence"
EVIDENCE.mkdir(parents=True, exist_ok=True)

LOAN_OVERDUE = 0               # 夹具借用单 id（main 里按 loan_code 查出来）
LOAN_LOSS = 0                  # 同一张夹具单：报失用例在归还核验「未收到」之后跑
FIX_LOAN_CODE = "AI_AUTO_TEST-LOAN-1"
FIX_DEVICE = 8097              # 夹具逾期设备（lab 2，负责人 100）
DEVICE_BLOCKED = 8099          # 夹具设备：先可选，报修后不可用
DEVICE_RESTRICTED = 8035       # 已带 CALIBRATION_FAILED 的受限设备（候选里必须看不到）
FIXTURE_SQL = PF / "sql" / "domain" / "080_ai_auto_test_loan_matrix_fixture.sql"

client = SutClient()
runtime = client.runtime
results: list[dict] = []
errors: list[str] = []
AUTO_EXTERNAL = "--enable-external" in sys.argv
state: dict[str, object] = {}


def _safe(text) -> str:
    return str(text).encode("gbk", "replace").decode("gbk", "replace")


def record(name: str, ok: bool, detail: str = "") -> None:
    results.append({"step": name, "ok": bool(ok), "detail": detail})
    print(("PASS " if ok else "FAIL ") + _safe(name) + ((" :: " + _safe(detail)) if detail else ""))


def api(alias: str, method: str, path: str, payload=None, params=None):
    return client.api_as(alias, method, path, payload, params=params)


def ok_data(alias: str, method: str, path: str, payload=None, params=None):
    status, body = api(alias, method, path, payload, params=params)
    if status == 200 and isinstance(body, dict) and body.get("code") == 200:
        return body.get("data")
    raise AssertionError(f"{alias} {method} {path} 失败：HTTP {status} {json.dumps(body, ensure_ascii=False)[:300]}")


def db(sql: str, params=None):
    return client.db_read(sql, params)


def reset_fixture() -> None:
    """重放 080 夹具脚本：每轮把 8097/8099 与 AI_AUTO_TEST-LOAN-1 复位。

    用例本身会真实改状态（申请归还→核验未收到、报失、报修），不复位就会第二轮漂。
    这里只做「准备数据」，业务结论仍全部来自页面/接口。
    """
    sql_text = FIXTURE_SQL.read_text(encoding="utf-8")
    lines = [ln for ln in sql_text.splitlines() if not ln.strip().startswith("--")]
    body = "\n".join(lines)
    count = 0
    for stmt in body.split(";"):
        stmt = stmt.strip()
        if not stmt:
            continue
        client.db_exec(stmt)
        count += 1
    print(f"[fixture] 080 重放 {count} 条语句")


def dismiss_overlay(page) -> None:
    try:
        overlay = page.locator(".el-overlay-message-box")
        for _ in range(6):
            if overlay.count() == 0 or not overlay.first.is_visible():
                return
            page.locator(".el-message-box__btns button:has-text('取消')").first.click(timeout=3000)
            page.wait_for_timeout(200)
    except Exception:  # noqa: BLE001
        pass


def open_as(browser, alias: str):
    ctx = browser.new_context(viewport={"width": 1680, "height": 1000})
    page = ctx.new_page()
    page.on("pageerror", lambda exc: errors.append(f"{alias}: {str(exc)[:200]}"))
    page.on("response", lambda r: errors.append(f"{alias} HTTP {r.status} {r.url[:160]}")
            if r.status >= 400 else None)
    page.goto(f"{FRONT}/index", wait_until="networkidle")
    if page.locator("input[placeholder='账号']").count():
        username, password = runtime.creds(alias)
        page.fill("input[placeholder='账号']", username)
        page.fill("input[placeholder='密码']", password)
        page.click("button:has-text('登 录')")
    page.wait_for_url("**/index", timeout=25_000)
    page.wait_for_timeout(1200)
    dismiss_overlay(page)
    return ctx, page


def goto(page, path: str, wait: int = 2400) -> None:
    page.goto(FRONT + path, wait_until="domcontentloaded")
    page.wait_for_timeout(wait)
    dismiss_overlay(page)


def visible_dialog(page):
    page.wait_for_selector(".el-dialog:visible", timeout=15000)
    page.wait_for_timeout(400)
    return page.locator(".el-dialog:visible").last


def pick_select_option(page, container, keyword: str, option_text: str, exact: bool = False):
    """el-select（remote/filterable）先点开再输入关键字，再点中目标选项。

    container 可以是 CSS 选择器，也可以是 Locator（同一弹窗里有多个 el-select 时用它定位）。
    """
    box = container.first if hasattr(container, "first") else page.locator(container).first
    box.click()
    page.wait_for_timeout(200)
    field = box.locator("input").first
    # 非 filterable 的 el-select 是 readonly（属性值为空串，不是 None），不能 fill/type
    if field.get_attribute("readonly") is None:
        field.fill("")
        if keyword:
            field.type(keyword, delay=20)
            page.wait_for_timeout(1200)
    dropdown = page.locator(".el-select-dropdown:visible").last
    opt = dropdown.locator(".el-select-dropdown__item").filter(has_text=option_text)
    if exact:
        opt = dropdown.locator(".el-select-dropdown__item", has_text=option_text)
    opt.first.click()
    page.wait_for_timeout(400)


def fill_datetime(page, testid: str, value: str) -> None:
    """给 el-date-picker 的 datetime 输入框填值。

    不能用 Esc 收面板：el-dialog 默认 close-on-press-escape，Esc 会把整个新建弹窗关掉
    （后续字段立刻不可见）。改成点弹窗标题栏——那是日期面板的外侧点击，能收面板又不关弹窗。
    """
    dlg = page.locator(".el-dialog:visible").last
    header = dlg.locator(".el-dialog__header").first
    header.click(force=True)
    page.wait_for_timeout(200)
    wrapper = page.locator(f"[data-testid='{testid}']").first
    field = wrapper.locator("input").first
    field.click(force=True)
    page.wait_for_timeout(150)
    field.fill(value)
    field.press("Enter")
    page.wait_for_timeout(250)
    header.click(force=True)
    page.wait_for_timeout(200)


def alert_text(page, testid: str) -> str:
    loc = page.locator(f"[data-testid='{testid}']")
    if loc.count() == 0:
        return ""
    return (loc.first.inner_text() or "").strip()


def toast_texts(page) -> str:
    return " ".join((page.locator(".el-message").all_inner_texts() or []))


def clear_toasts(page) -> None:
    page.evaluate("() => { document.querySelectorAll('.el-message').forEach(n => n.remove()) }")


# ---------------------------------------------------------------- B 催还
def case_remind(browser) -> None:
    loan = next(r for r in db("select remind_count, expected_return_time, version from asset_loan where loan_id=%s", [LOAN_OVERDUE]))
    before_count = int(loan["remind_count"] or 0)
    before_due = loan["expected_return_time"]

    ctx, page = open_as(browser, "lab_manager02")
    goto(page, f"/asset/loan-detail/{LOAN_OVERDUE}")
    record("B1 实验室负责人能在详情页看到「催还（已逾期）」入口",
           page.locator("[data-testid='loan-detail-remind']").count() == 1)
    page.locator("[data-testid='loan-detail-remind']").first.click()
    page.wait_for_timeout(1800)
    toast = toast_texts(page)
    record("B2 催还给出「只发提醒」的提示", "已催还" in toast, toast[:120])
    after = next(r for r in db("select remind_count, expected_return_time, last_remind_at, return_received_at from asset_loan where loan_id=%s", [LOAN_OVERDUE]))
    record("B3 remind_count +1", int(after["remind_count"] or 0) == before_count + 1,
           f"{before_count} → {after['remind_count']}")
    record("B4 还款时间与接收状态不变（催还不动业务状态）",
           str(after["expected_return_time"]) == str(before_due) and after["return_received_at"] is None,
           f"due={after['expected_return_time']}")
    occ = next(r for r in db("select occupancy_status from asset_device_occupancy where source_id=%s and source_type='LOAN'", [LOAN_OVERDUE]))
    record("B5 占用仍 ACTIVE（催还不释放占用）", occ["occupancy_status"] == "ACTIVE", occ["occupancy_status"])
    ev = db("select action from asset_use_event where biz_type='LOAN' and biz_id=%s and action='REMIND' order by event_id desc limit 1", [LOAN_OVERDUE])
    record("B6 落 REMIND 事件", bool(ev), json.dumps(ev[:1], ensure_ascii=False, default=str))
    ctx.close()

    # 反证：借用人自己不该有催还权
    ctx, page = open_as(browser, "student01")
    goto(page, f"/asset/loan-detail/{LOAN_OVERDUE}")
    text = page.locator("[data-testid='loan-detail-actions']").inner_text()
    record("B7 借用人看不到催还入口（allowedActions 无 LOAN_REMIND）",
           page.locator("[data-testid='loan-detail-remind']").count() == 0, text[:120])
    st, body = api("student01", "POST", f"/asset/loan/{LOAN_OVERDUE}/remind", {})
    record("B8 借用人直连催还接口被拒", st == 403, f"HTTP {st} {json.dumps(body, ensure_ascii=False)[:160]}")
    ctx.close()


# ------------------------------------------------- C 归还申请 + NOT_RECEIVED
def case_return_not_received(browser) -> None:
    ctx, page = open_as(browser, "student01")
    goto(page, f"/asset/loan-detail/{LOAN_OVERDUE}")
    record("C1 借用人详情页有「申请归还」入口",
           page.locator("[data-testid='loan-detail-return-request']").count() == 1)
    page.locator("[data-testid='loan-detail-return-request']").first.click()
    page.wait_for_timeout(2600)
    record("C2 跳到归还申请页（真实路由）", "/asset/loan-return-request" in page.url, page.url)
    page.wait_for_selector("[data-testid='loan-return-request-table']", timeout=20000)
    page.wait_for_timeout(900)
    # 深链 /asset/loan-return-request/{id} 会自动打开该单据的归还申请弹窗；
    # 若没自动打开（列表页进入），再按行点「申请归还」。
    if page.locator("[data-testid='loan-return-request-form']:visible").count() == 0:
        row = page.locator("[data-testid='loan-return-request-table'] tr").filter(has_text=FIX_LOAN_CODE)
        if row.count() == 0:
            row = page.locator("[data-testid='loan-return-request-table'] tr").filter(has_text=FIX_LOAN_CODE)
        record("C3 归还申请列表能定位这张借用单", row.count() > 0)
        row.first.locator("[data-testid='loan-return-request-open']").click()
    else:
        record("C3 深链自动打开这张单的归还申请弹窗", True)
    dlg = visible_dialog(page)
    dlg.locator("[data-testid='loan-return-request-note']").fill("归还：" + MARK)
    dlg.locator("[data-testid='loan-return-request-submit']").click()
    page.wait_for_timeout(2400)
    after = next(r for r in db("select loan_status, return_receiver_user_id, return_requested_at, version from asset_loan where loan_id=%s", [LOAN_OVERDUE]))
    record("C4 归还申请后进 RETURN_PENDING", after["loan_status"] == "RETURN_PENDING", after["loan_status"])
    receiver = after["return_receiver_user_id"]
    record("C5 接收人由服务端解成实验室负责人（非借用人本人）", int(receiver or 0) not in (0, 134),
           f"receiver={receiver}")
    ctx.close()

    # 借用人自己不能核验
    st, body = api("student01", "POST", f"/asset/loan/{LOAN_OVERDUE}/return-receive",
                   {"decision": "PASS", "physicalReceived": True, "accessoryStatus": "齐全",
                    "conditionNote": "正常", "version": after["version"]})
    record("C6 借用人直连核验接口被拒（不能自己核验自己的归还）", st == 403,
           f"HTTP {st} {json.dumps(body, ensure_ascii=False)[:160]}")

    # 接收人（lab_manager02）在核验页选 NOT_RECEIVED
    ctx, page = open_as(browser, "lab_manager02")
    goto(page, f"/asset/loan-detail/{LOAN_OVERDUE}")
    record("C7 接收人详情页有「归还核验」入口",
           page.locator("[data-testid='loan-detail-return-receive']").count() == 1)
    page.locator("[data-testid='loan-detail-return-receive']").first.click()
    page.wait_for_timeout(2600)
    record("C8 跳到核验页", "/asset/loan-return-receive" in page.url, page.url)
    page.wait_for_selector("[data-testid='loan-return-receive-table']", timeout=20000)
    page.wait_for_timeout(900)
    if page.locator("[data-testid='loan-return-receive-form']:visible").count() == 0:
        row = page.locator("[data-testid='loan-return-receive-table'] tr").filter(has_text=FIX_LOAN_CODE)
        if row.count() == 0:
            row = page.locator("[data-testid='loan-return-receive-table'] tr").filter(has_text=FIX_LOAN_CODE)
        record("C9 核验列表能看到待核验单据", row.count() > 0)
        row.first.locator("[data-testid='loan-return-receive-open']").click()
    else:
        record("C9 深链自动打开这张单的核验弹窗", True)
    dlg = visible_dialog(page)
    dlg.locator("[data-testid='loan-return-receive-decision'] label", has_text="未收到实物").first.click()
    page.wait_for_timeout(400)
    dlg.locator("[data-testid='loan-return-receive-not-received']").fill("未收到实物：" + MARK + "（借用人未按时交回）")
    physical = dlg.locator("[data-testid='loan-return-receive-physical']").inner_text()
    record("C10 未收到实物时页面明示「保持借出与占用」", "否" in physical, physical[:80])
    dlg.locator("[data-testid='loan-return-receive-submit']").click()
    page.wait_for_timeout(2600)
    after = next(r for r in db(
        "select loan_status, version, actual_return_time, return_received_at, exception_note from asset_loan where loan_id=%s",
        [LOAN_OVERDUE]))
    record("C11 NOT_RECEIVED 后状态回到 BORROWED（不结束借用）", after["loan_status"] == "BORROWED", after["loan_status"])
    record("C12 没有写 actual_return_time / return_received_at",
           after["actual_return_time"] is None and after["return_received_at"] is None,
           f"{after['actual_return_time']} / {after['return_received_at']}")
    occ = next(r for r in db(
        "select occupancy_status from asset_device_occupancy where source_id=%s and source_type='LOAN'", [LOAN_OVERDUE]))
    record("C13 占用仍 ACTIVE（没收到设备不能释放）", occ["occupancy_status"] == "ACTIVE", occ["occupancy_status"])
    insp = db("select inspection_status, physical_received, receiver_user_id from asset_loan_return_inspection where loan_id=%s order by inspection_id desc limit 1", [LOAN_OVERDUE])
    record("C14 验收行 REJECTED 且 physical_received=0",
           bool(insp) and insp[0]["inspection_status"] in ("REJECTED", "NOT_RECEIVED") and int(insp[0]["physical_received"] or 0) == 0,
           json.dumps(insp[:1], ensure_ascii=False, default=str))
    goto(page, f"/asset/loan-detail/{LOAN_OVERDUE}")
    status_text = page.locator("[data-testid='loan-detail-status']").first.inner_text()
    record("C15 详情页回到「借用中」且仍标逾期（借出没有结束）",
           "借用中" in status_text and page.locator("[data-testid='loan-detail-overdue-tag']").count() == 1,
           status_text[:40])
    ctx.close()


# ------------------------------------------------------- D 借用人报失仅上报
def case_loss_report(browser) -> None:
    before = next(r for r in db(
        "select loan_status, liability_status, loss_reported_by, loss_disposal_id, loss_report_reason from asset_loan where loan_id=%s",
        [LOAN_LOSS]))
    ctx, page = open_as(browser, "student01")
    goto(page, f"/asset/loan-detail/{LOAN_LOSS}")
    record("D1 借用人详情页有「上报设备丢失」入口",
           page.locator("[data-testid='loan-detail-loss-report']").count() == 1)
    page.locator("[data-testid='loan-detail-loss-report']").first.click()
    dlg = visible_dialog(page)
    dlg.locator("[data-testid='loan-detail-loss-reason']").fill("丢失上报：" + MARK + "（设备 8097 去向不明）")
    dlg.locator("[data-testid='loan-detail-loss-submit']").click()
    page.wait_for_timeout(2400)
    after = next(r for r in db(
        "select loan_status, liability_status, loss_reported_by, loss_reported_at, loss_disposal_id, loss_report_reason, version from asset_loan where loan_id=%s",
        [LOAN_LOSS]))
    record("D2 上报人落库为借用人本人(8)", int(after["loss_reported_by"] or 0) == 8, str(after["loss_reported_by"]))
    record("D3 借用状态不变（仍 BORROWED）", after["loan_status"] == before["loan_status"] == "BORROWED", after["loan_status"])
    record("D4 赔偿责任没有被这步认定", str(after["liability_status"]) == str(before["liability_status"]),
           f"{before['liability_status']} → {after['liability_status']}")
    record("D5 没有生成/绑定处置单（处置权不在借用人手里）", after["loss_disposal_id"] is None,
           str(after["loss_disposal_id"]))
    occ = next(r for r in db(
        "select occupancy_status from asset_device_occupancy where source_id=%s and source_type='LOAN'", [LOAN_LOSS]))
    record("D6 占用仍 ACTIVE", occ["occupancy_status"] == "ACTIVE", occ["occupancy_status"])
    record("D7 详情页出现已上报横幅",
           page.locator("[data-testid='loan-loss-reported']").count() == 1)
    ev = db("select action from asset_use_event where biz_type='LOAN' and biz_id=%s and action='LOSS_REPORT'", [LOAN_LOSS])
    record("D8 落 LOSS_REPORT 事件", bool(ev), str(len(ev)))
    ctx.close()

    # 接手人视角：有处置权的学院经办在 LOSS 处置单里能选到这笔在借借用。
    # 实测 asset_mgr/schclerk/admin 都没有 asset:disposal:add（403），
    # 真正能建处置单的是学院经办与实验室负责人，所以「有人接手」的证明用 clerk101。
    ctx, page = open_as(browser, "clerk101")
    goto(page, "/asset/scrap")
    page.locator("[data-testid='scrap-create']").first.click()
    dlg = visible_dialog(page)
    pick_select_option(page, "[data-testid='scrap-create-device']", "AI-AUTO-8097", "AI-AUTO-8097")
    dlg.locator("[data-testid='scrap-create-mode'] label", has_text="损失认定").first.click()
    page.wait_for_timeout(300)
    dlg.locator("[data-testid='scrap-create-source-type'] label", has_text="关联在借借用").first.click()
    page.wait_for_timeout(2000)
    options = dlg.locator("[data-testid='scrap-create-source-id']").inner_text()
    dlg.locator("[data-testid='scrap-create-source-id']").click()
    page.wait_for_timeout(600)
    dropdown_text = " ".join(page.locator(".el-select-dropdown:visible .el-select-dropdown__item").all_inner_texts())
    record("D9 处置入口能选到这笔上报的借用（有人接手的证据）",
           (FIX_LOAN_CODE in options) or (FIX_LOAN_CODE in dropdown_text), (options + " | " + dropdown_text)[:200])
    page.keyboard.press("Escape")
    ctx.close()

    # 借用人没有处置权
    st, body = api("student01", "POST", "/asset/disposals", {"deviceId": FIX_DEVICE, "mode": "LOSS", "reason": MARK})
    record("D10 借用人直连创建处置单被拒（未下放 LOSS 认定权）", st == 403,
           f"HTTP {st} {json.dumps(body, ensure_ascii=False)[:160]}")


# ------------------------------------------------------ A 校外担保人拒绝
def set_external_policy(browser, enabled: bool) -> bool:
    ctx, page = open_as(browser, "asset_mgr")
    goto(page, "/asset/loan")
    toggle = page.locator("[data-testid='loan-external-policy-toggle']")
    if toggle.count() == 0:
        ctx.close()
        return False
    current = toggle.first.get_attribute("data-enabled") == "1"
    if current != enabled:
        toggle.first.click()
        page.wait_for_timeout(2000)
        state_txt = page.locator("[data-testid='loan-external-policy-state']").first.get_attribute("data-enabled")
        ok = (state_txt == "1") == enabled
    else:
        ok = True
    ctx.close()
    return ok


def case_sponsor_reject(browser) -> None:
    enabled = set_external_policy(browser, True)
    record("A1 学校经办可在页面开启校外借用策略", enabled)
    if not enabled:
        return

    ctx, page = open_as(browser, "teacher01")
    goto(page, "/asset/loan")
    record("A2 普通教师看不到校外策略开关（越权入口不存在）",
           page.locator("[data-testid='loan-external-policy-toggle']").count() == 0)
    page.locator("[data-testid='loan-create']").first.click()
    dlg = visible_dialog(page)
    dlg.locator("[data-testid='loan-new-external']").first.click()
    page.wait_for_timeout(300)
    dlg.locator("[data-testid='loan-create-org']").fill(MARK + " 外部单位")
    dlg.locator("[data-testid='loan-create-contact']").fill("张外部")
    dlg.locator("[data-testid='loan-create-phone']").fill("13800001234")
    pick_select_option(page, "[data-testid='loan-create-idtype']", "", "身份证")
    dlg.locator("[data-testid='loan-create-idno']").fill("110101199001011234")
    # 担保人：teacher01 没有 system:user:list，候选列表为空，页面提示“直接填用户ID”。
    # el-select 是 filterable+allow-create，必须让下拉把输入的文字变成一个可点的选项再点中，
    # 只 type+Enter 不会写进 v-model。
    sponsor_box = dlg.locator("[data-testid='loan-create-sponsor']").first
    sponsor_box.click()
    page.wait_for_timeout(300)
    sponsor_input = sponsor_box.locator("input").first
    sponsor_input.fill("")
    sponsor_input.type("115", delay=60)
    page.wait_for_timeout(1200)
    sponsor_opts = page.locator(".el-select-dropdown:visible .el-select-dropdown__item")
    if sponsor_opts.count() > 0:
        sponsor_opts.filter(has_text="115").first.click()
    else:
        sponsor_input.press("Enter")
    page.wait_for_timeout(400)
    # 选中后 el-select 把标签渲染在选中项容器里、input 清空，页面层是否真的写进 v-model
    # 由后面的 A3 表单校验与 A4 落库值共同证明，这里不重复断言。
    fill_datetime(page, "loan-create-borrow-time", "2026-12-15 09:00:00")
    fill_datetime(page, "loan-create-return-time", "2026-12-18 09:00:00")
    pick_select_option(page, "[data-testid='loan-create-device']", "JY2025-0036", "JY2025-0036")
    dlg.locator("[data-testid='loan-create-purpose']").fill(MARK + " 校外借用测试")
    dlg.locator("[data-testid='loan-create-submit']").click()
    page.wait_for_timeout(2600)
    err = alert_text(page, "loan-create-error")
    row = db("select loan_id, loan_status, sponsor_user_id, approval_instance_id from asset_loan where purpose like %s order by loan_id desc limit 1", [MARK + "%"])
    record("A3 校外借用提交成功并进 SPONSOR_PENDING",
           bool(row) and row[0]["loan_status"] == "SPONSOR_PENDING", err[:160] or (str(row[0]["loan_status"]) if row else "无记录"))
    if not row:
        ctx.close()
        return
    loan_id = int(row[0]["loan_id"])
    record("A4 担保人落库为 teacher02(115)", int(row[0]["sponsor_user_id"] or 0) == 115, str(row[0]["sponsor_user_id"]))
    record("A5 担保未确认前不建审批实例", row[0]["approval_instance_id"] is None, str(row[0]["approval_instance_id"]))
    ctx.close()

    # 申请人自己不能代担保
    st, body = api("teacher01", "POST", f"/asset/loan/{loan_id}/sponsor-confirm",
                   {"decision": "APPROVE", "version": 0})
    record("A6 申请人代担保被拒", st in (403, 409),
           f"HTTP {st} {json.dumps(body, ensure_ascii=False)[:160]}")

    # 担保人本人拒绝
    ctx, page = open_as(browser, "teacher02")
    goto(page, f"/asset/loan-detail/{loan_id}")
    record("A7 担保人详情页出现担保卡与「拒绝担保」入口",
           page.locator("[data-testid='loan-sponsor-card']").count() == 1
           and page.locator("[data-testid='loan-sponsor-reject']").count() == 1,
           f"card={page.locator('[data-testid=loan-sponsor-card]').count()} "
           f"reject={page.locator('[data-testid=loan-sponsor-reject]').count()}")
    page.locator("[data-testid='loan-sponsor-reject']").first.click()
    dlg = visible_dialog(page)
    fixed = dlg.locator("[data-testid='loan-sponsor-decision-fixed']")
    radio = dlg.locator("[data-testid='loan-sponsor-decision']")
    if fixed.count() == 1:
        # 只拿到 SPONSOR_REJECT 的用户：结论锁死，不能借入口改成同意
        locked = fixed.first.get_attribute("data-decision") == "REJECT"
        detail = "fixed=" + str(fixed.first.get_attribute("data-decision"))
    else:
        # 同时持有 SPONSOR_CONFIRM 与 SPONSOR_REJECT 的本人：允许在弹窗内改选，
        # 但拒绝入口进来必须预选 REJECT
        checked_loc = radio.locator(".el-radio.is-checked").first
        checked = checked_loc.inner_text().strip() if checked_loc.count() else ""
        locked = "拒绝" in checked
        detail = "radio checked=" + checked
    record("A8 拒绝入口进来结论预置为 REJECT", locked, detail)
    dlg.locator("[data-testid='loan-sponsor-remark-input']").fill("担保拒绝：" + MARK + "（设备不适宜外借）")
    dlg.locator("[data-testid='loan-sponsor-submit']").click()
    page.wait_for_timeout(2400)
    after = next(r for r in db(
        "select loan_status, sponsor_remark, sponsor_confirmed_at, approval_instance_id, school_approved_by, version from asset_loan where loan_id=%s",
        [loan_id]))
    record("A9 拒绝后单据进 REJECTED 终态", after["loan_status"] == "REJECTED", after["loan_status"])
    record("A10 拒绝理由写回 sponsor_remark", MARK in str(after["sponsor_remark"] or ""), str(after["sponsor_remark"])[:80])
    record("A11 拒绝不建审批实例", after["approval_instance_id"] is None, str(after["approval_instance_id"]))
    record("A12 拒绝不写 school_approved_by", after["school_approved_by"] is None, str(after["school_approved_by"]))
    status_text = page.locator("[data-testid='loan-detail-status']").first.inner_text()
    record("A13 详情页状态显示为已拒绝终态", "拒绝" in status_text, status_text[:40])
    ctx.close()

    # 收尾：恢复默认（校外借用默认关闭）
    restored = set_external_policy(browser, False)
    record("A14 跑完把校外策略恢复为默认关闭", restored)
    state["external_loan"] = loan_id


# ------------------------------------------- E 受限设备借用被拒（先可选后受限）
def case_blocked_device(browser) -> None:
    # E1 受限设备在候选里根本看不到
    rows = db("select count(*) as n from asset_device_restriction where device_id=%s and released_at is null", [DEVICE_RESTRICTED])
    record("E1 8035 仍带未结限制（校核前提）", bool(rows) and int(rows[0]["n"] or 0) > 0,
           str(rows[0]["n"] if rows else 0))
    data = ok_data("teacher01", "GET", "/asset/loan/available-devices",
                   params={"startTime": "2026-12-15 09:00:00", "endTime": "2026-12-18 09:00:00"})
    ids = {int(r.get("deviceId") or 0) for r in (data or [])}
    record("E2 受限设备 8035 不出现在可借候选", DEVICE_RESTRICTED not in ids, f"candidates={len(ids)}")
    record("E3 夹具设备 8099 此时可选（对照）", DEVICE_BLOCKED in ids)

    ctx, page = open_as(browser, "teacher01")
    goto(page, "/asset/loan")
    page.locator("[data-testid='loan-create']").first.click()
    dlg = visible_dialog(page)
    fill_datetime(page, "loan-create-borrow-time", "2026-12-15 09:00:00")
    fill_datetime(page, "loan-create-return-time", "2026-12-18 09:00:00")
    # 直接搜受限设备的资产编码：必须没有选项，只有「没有可借设备」的解释
    dev_box = dlg.locator("[data-testid='loan-create-device']").first
    dev_box.click()
    page.wait_for_timeout(200)
    dev_input = dev_box.locator("input").first
    dev_input.fill("")
    dev_input.type("JY2025-0035", delay=25)
    page.wait_for_timeout(1600)
    options_text = " ".join(page.locator(".el-select-dropdown:visible .el-select-dropdown__item").all_inner_texts())
    record("E4 页面按资产编码搜不到受限设备", "JY2025-0035" not in options_text, options_text[:120])
    empty_text = " ".join(page.locator(".el-select-dropdown:visible .el-select-dropdown__empty").all_inner_texts())
    record("E5 下拉解释「候选只含可服务设备」", "没有可借设备" in empty_text, empty_text[:120])
    page.keyboard.press("Escape")

    # 选一台当前可用的设备（夹具样机），预检必须通过
    dev_input.fill("")
    dev_input.type("AI-AUTO-8099", delay=25)
    page.wait_for_timeout(1600)
    page.locator(".el-select-dropdown:visible .el-select-dropdown__item").first.click()
    page.wait_for_timeout(1800)
    pre = alert_text(page, "loan-create-precheck")
    record("E6 报修前预检显示可用", "可用" in pre and "不可用" not in pre, pre[:160])
    dlg.locator("[data-testid='loan-create-purpose']").fill(MARK + " 受限设备借用被拒")

    # 借用人保持弹窗打开；实验室负责人另开页面把设备报修（真实页面动作）
    ctx2, page2 = open_as(browser, "lab_manager05")
    goto(page2, "/maintenance/order")
    page2.locator("[data-testid='action-REPORT']").first.click()
    dlg2 = visible_dialog(page2)
    pick_select_option(page2, dlg2.locator(".el-select").nth(0), "AI-AUTO-8099", "AI-AUTO-8099")
    dlg2.locator(".el-select").nth(1).click()
    page2.wait_for_timeout(400)
    page2.locator(".el-select-dropdown:visible .el-select-dropdown__item").first.click()
    page2.wait_for_timeout(200)
    dlg2.locator("textarea").first.fill("报修：" + MARK + "（用于验证借用被拒）")
    dlg2.locator("[data-testid='action-SUBMIT_REPORT']").click()
    page2.wait_for_timeout(2600)
    restrict = db("select restriction_code, source_type from asset_device_restriction where device_id=%s and released_at is null", [DEVICE_BLOCKED])
    record("E7 报修后设备立刻带未结限制", bool(restrict),
           json.dumps(restrict, ensure_ascii=False, default=str)[:160])
    svc = next(r for r in db("select service_status from asset_device where device_id=%s", [DEVICE_BLOCKED]))
    record("E8 设备技术状态变为故障/维修", str(svc["service_status"]) not in ("READY", ""), str(svc["service_status"]))
    ctx2.close()

    # 回到借用人仍打开的弹窗，直接提交
    page.wait_for_timeout(300)
    dlg.locator("[data-testid='loan-create-submit']").click()
    page.wait_for_timeout(2800)
    err = alert_text(page, "loan-create-error")
    loans = db("select loan_id from asset_loan where device_id=%s and borrower_user_id=7", [DEVICE_BLOCKED])
    record("E9 提交被服务端拒绝并给出原因", bool(err) and ("不可用" in err or "占用" in err or "限制" in err), err[:200])
    record("E10 库里没有留下借用单", len(loans) == 0, str(len(loans)))
    ids2 = {int(r.get("deviceId") or 0) for r in (ok_data("teacher01", "GET", "/asset/loan/available-devices",
                                                          params={"startTime": "2026-12-15 09:00:00",
                                                                  "endTime": "2026-12-18 09:00:00"}) or [])}
    record("E11 报修后该设备从候选消失", DEVICE_BLOCKED not in ids2)
    ctx.close()


def main() -> int:
    global LOAN_OVERDUE, LOAN_LOSS
    reset_fixture()
    row = db("select loan_id, loan_status, expected_return_time, borrower_user_id, device_id "
             "from asset_loan where loan_code=%s and del_flag='0'", [FIX_LOAN_CODE])
    if not row:
        print("FAIL 夹具借用单没建出来（080 未生效）")
        return 2
    LOAN_OVERDUE = int(row[0]["loan_id"])
    LOAN_LOSS = LOAN_OVERDUE
    print(f"[fixture] loan_id={LOAN_OVERDUE} status={row[0]['loan_status']} device={row[0]['device_id']} "
          f"borrower={row[0]['borrower_user_id']} due={row[0]['expected_return_time']}")
    report = {"run": MARK, "loan_overdue": LOAN_OVERDUE, "loan_loss": LOAN_LOSS, "steps": results, "errors": errors}
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        try:
            case_remind(browser)
            case_return_not_received(browser)
            case_loss_report(browser)
            case_sponsor_reject(browser)
            case_blocked_device(browser)
        finally:
            browser.close()

    passed = sum(1 for r in results if r["ok"])
    print("=" * 78)
    print(f"{passed}/{len(results)} PASS")
    for r in results:
        if not r["ok"]:
            print("FAILED:", _safe(r["step"]), "::", _safe(r["detail"]))
    if errors:
        print("---- page errors (前 15 条) ----")
        for e in errors[:15]:
            print(_safe(e))
    out = EVIDENCE / f"loan_matrix_{MARK}.json"
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    print("evidence:", out)
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())





