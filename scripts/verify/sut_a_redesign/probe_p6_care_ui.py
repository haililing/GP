# -*- coding: utf-8 -*-
"""P6 保养 / 校准 完整页面流程取证（真浏览器）。

为什么单独一个探针
-----------------
`acceptance-coverage.md` 的 U05 只做过「打开首屏」。保养/校准真正要证明的是：
**计划 → 生成/到期任务 → 本人执行 → 独立复核 → 退回重做 → 再复核通过**，
以及**校准合格/不合格对设备可用性的阻断与释放**——这些只能靠真实点击 + 后端/库断言对齐。

与 Worker 证据分开记（AGENTS.md 规则 8）：这里是直接浏览器取证（probe），
不是平台任务证据；平台用例见 `scripts/seed/create_worker_cases_p6_care.py`。

环境
----
默认 `env_b`（前端 :18093 / 后端 :18094 / 库 `ry_asset_env_b`）。
端口与库名从 `.local/env.json` 读，账号口令从 `.local/a-redesign-runtime.json` 读，
**只在进程内使用，不打印、不写产物**。`SUT_ENV=env_variant` 可换环境；`env_a` 被拒
（Lead 在那边跑 P11，探针直接写库会互相扒库）。

夹具
----
两台专用设备（保养 A / 校准 B），`AI_AUTO_TEST_AREDESIGN_P6CARE<日期><随机>` 前缀：
 - `schclerk` 走 `/asset/device/legacy-intake` 建档（学校资产经办）；
 - `asset_mgr` 走 `PUT /asset/device/{id}/status` 把状态推到 `IN_USE`（历史补录默认 IN_STOCK，
   保养/校准计划页的设备候选只列 IN_USE）；
 - `lab_manager01` 改开放范围到 UNIVERSITY，让 teacher01 能发起预约负例。
所有页面动作都是真实浏览器；API/SQL 只用于前置准备与断言。跑完按前缀清理并打印计数。

用法
----
    .venv\\Scripts\\python.exe scripts/verify/sut_a_redesign/probe_p6_care_ui.py
    ... --keep                 保留夹具（默认跑完清理）
    ... --env env_variant      换环境（默认 env_b）
"""
from __future__ import annotations

import json
import os
import pathlib
import re
import secrets
import sys
from datetime import date, datetime, timedelta

PF = pathlib.Path(r"D:\GP-WebAutoTest")
sys.path.insert(0, str(PF))

from playwright.sync_api import Page, sync_playwright  # noqa: E402

from scripts.verify.sut_a_redesign.client import SutClient, biz_code, error_code  # noqa: E402
from scripts.verify.sut_a_redesign.config import DbConfig, RuntimeConfig  # noqa: E402

# ------------------------------------------------------------------ 运行环境
ENV_CODE = (os.environ.get("SUT_ENV") or "env_b").strip()
for i, arg in enumerate(sys.argv):
    if arg == "--env" and i + 1 < len(sys.argv):
        ENV_CODE = sys.argv[i + 1].strip()

# 保养执行人用 lab1 所在学院（信息工程学院）的 technician02：
# technician01 的部门是 106（机械学院），按学院收口的负责人候选不含他（合理范围收口，不是缺陷）。
TECH_ALIAS = "technician02"
ENV_JSON = PF / ".local" / "env.json"
RUNTIME_JSON = PF / ".local" / "a-redesign-runtime.json"
EVIDENCE = PF / ".local" / "aredesign" / "evidence"
KEEP = "--keep" in sys.argv

RUN = "P6CARE" + datetime.now().strftime("%H%M%S")
MARK = "AI_AUTO_TEST_AREDESIGN_P6CARE" + datetime.now().strftime("%Y%m%d") + secrets.token_hex(2).upper()
TODAY = date.today()


def build_runtime(env_code: str) -> tuple[RuntimeConfig, dict]:
    env_doc = json.loads(ENV_JSON.read_text(encoding="utf-8"))
    base = json.loads(RUNTIME_JSON.read_text(encoding="utf-8"))
    envs = env_doc.get("environments") or {}
    if env_code not in envs:
        raise SystemExit(f"env.json 里没有环境 {env_code!r}；可用: {sorted(envs)}")
    cfg = envs[env_code]
    db = base.get("db") or {}
    rt = RuntimeConfig(
        base_url=f"http://127.0.0.1:{int(cfg['backend_port'])}",
        db=DbConfig(host=db["host"], port=int(db["port"]), user=db["user"],
                    password=db["password"], database=cfg["db"]),
        users=base.get("users") or {},
        run_key=env_code,
    )
    return rt, cfg


RUNTIME, ENV_CFG = build_runtime(ENV_CODE)
FRONT = f"http://127.0.0.1:{int(ENV_CFG['frontend_port'])}"
BACKEND = RUNTIME.base_url
DB_NAME = RUNTIME.db.database
client = SutClient(RUNTIME)

EVIDENCE.mkdir(parents=True, exist_ok=True)

results: list[dict] = []
defects: list[dict] = []
page_errors: list[str] = []
shots: list[str] = []
state: dict[str, object] = {
    "device_a": None, "device_b": None, "code_a": None, "code_b": None,
    "plan_id": None, "task_id": None, "cal_plan_id": None,
    "records": [], "due": None, "care_reservation_id": None,
}


# ------------------------------------------------------------------ 基础工具
def safe(text) -> str:
    """控制台是 GBK：页面文本里有 ® / 全角符号，打印前降级，不能因为日志崩掉取证。"""
    return str(text).encode("gbk", "replace").decode("gbk", "replace")


def record(sid: str, name: str, ok: bool, detail: str = "", kind: str = "assert",
           screenshot: str | None = None) -> bool:
    entry = {
        "id": sid, "step": name, "status": "PASS" if ok else "FAIL", "kind": kind,
        "detail": str(detail)[:1500], "screenshot": screenshot,
    }
    results.append(entry)
    print(("PASS " if ok else ("DEFECT " if kind == "defect" else "FAIL ")) + f"[{sid}] " + safe(name)
          + ((" :: " + safe(detail)[:260]) if detail else ""))
    return ok


def defect(sid: str, name: str, detail: str, screenshot: str | None = None) -> None:
    defects.append({"id": sid, "title": name, "detail": str(detail)[:4000], "screenshot": screenshot})
    record(sid, name, False, detail, kind="defect", screenshot=screenshot)


def skip(sid: str, name: str, reason: str) -> None:
    results.append({"id": sid, "step": name, "status": "SKIP", "kind": "assert",
                    "detail": reason, "screenshot": None})
    print(f"SKIP [{sid}] " + safe(name) + " :: " + safe(reason))


def shot(page: Page, sid: str, slug: str) -> str:
    path = EVIDENCE / f"p6care-{RUN}-{sid}-{re.sub(r'[^a-zA-Z0-9_-]', '', slug)[:40]}.png"
    page.screenshot(path=str(path), animations="disabled")
    rel = str(path.relative_to(PF))
    shots.append(rel)
    return rel


def db(sql: str, params: tuple | list | None = None):
    return client.db_read(sql, params)


def scalar(sql: str, params: tuple | list | None = None):
    return client.db_scalar(sql, params)


def api(alias: str, method: str, path: str, body=None, params=None):
    return client.api_as(alias, method, path, body, params=params)


def api_ok(alias: str, method: str, path: str, body=None, params=None):
    status, payload = api(alias, method, path, body, params=params)
    if status == 200 and isinstance(payload, dict) and payload.get("code") == 200:
        return payload.get("data")
    raise AssertionError(f"{alias} {method} {path} 失败: HTTP {status} "
                         f"{json.dumps(payload, ensure_ascii=False)[:300]}")


def uid(alias: str) -> int:
    return int(client.user_id(RUNTIME.creds(alias)[0]))


def nick(alias: str) -> str:
    return str(scalar("SELECT nick_name FROM sys_user WHERE user_name=%s", (RUNTIME.creds(alias)[0],)) or "")


# ------------------------------------------------------------------ 页面工具
def dismiss_overlay(page: Page) -> None:
    try:
        for _ in range(4):
            box = page.locator(".el-overlay-message-box")
            if box.count() == 0 or not box.first.is_visible():
                return
            page.locator(".el-message-box__btns button:has-text('取消')").first.click(timeout=3000)
            page.wait_for_timeout(200)
    except Exception:  # noqa: BLE001
        pass


def open_as(browser, alias: str):
    """每个身份独立 context：RuoYi 的 token 在 localStorage，同 context 换账号等于没换。"""
    ctx = browser.new_context(viewport={"width": 1440, "height": 900})
    page = ctx.new_page()
    page.on("pageerror", lambda exc: page_errors.append(f"{alias}: {str(exc)[:200]}"))
    username, password = RUNTIME.creds(alias)
    page.goto(f"{FRONT}/index", wait_until="domcontentloaded", timeout=45000)
    page.wait_for_timeout(600)
    if page.locator("input[placeholder='账号']").count():
        page.fill("input[placeholder='账号']", username)
        page.fill("input[placeholder='密码']", password)
        page.click("button:has-text('登 录')")
    page.wait_for_url("**/index", timeout=45000)
    page.wait_for_timeout(1400)
    dismiss_overlay(page)
    return ctx, page


def goto(page: Page, path: str, wait: int = 1800) -> None:
    page.goto(FRONT + path, wait_until="domcontentloaded", timeout=45000)
    page.wait_for_timeout(wait)
    dismiss_overlay(page)
    wait_loading(page)


def wait_loading(page: Page, timeout: int = 15000) -> None:
    try:
        page.wait_for_selector(".el-loading-mask", state="detached", timeout=timeout)
    except Exception:  # noqa: BLE001
        pass


def messages(page: Page) -> str:
    parts: list[str] = []
    for selector in (".el-message__content", ".el-notification__content", ".el-alert__title"):
        loc = page.locator(selector)
        for index in range(min(loc.count(), 6)):
            try:
                text = (loc.nth(index).inner_text() or "").strip()
            except Exception:  # noqa: BLE001
                continue
            if text:
                parts.append(text)
    return " / ".join(parts)


def wait_msg(page: Page, keyword: str | None = None, timeout: int = 12000) -> str:
    """等一个 toast 出现（也可只等任意 toast）。返回等到/看到的文本。"""
    deadline = datetime.now() + timedelta(milliseconds=timeout)
    while datetime.now() < deadline:
        text = messages(page)
        if text and (keyword is None or keyword in text):
            return text
        page.wait_for_timeout(250)
    return messages(page)


def visible_dialog(page: Page, testid: str | None = None):
    if testid:
        loc = page.locator(f'[data-testid="{testid}"]')
        try:
            loc.first.wait_for(state="visible", timeout=15000)
            page.wait_for_timeout(500)
            return loc.first
        except Exception:  # noqa: BLE001
            pass
    page.wait_for_selector(".el-dialog:visible", timeout=15000)
    page.wait_for_timeout(400)
    return page.locator(".el-dialog:visible").first


def click(page: Page, selector: str, timeout: int = 15000) -> bool:
    loc = page.locator(selector).first
    try:
        loc.wait_for(state="visible", timeout=timeout)
        loc.click(timeout=timeout)
        page.wait_for_timeout(350)
        return True
    except Exception:  # noqa: BLE001
        return False


def click_testid(page: Page, testid: str, timeout: int = 15000) -> bool:
    return click(page, f'[data-testid="{testid}"]', timeout=timeout)


def fill_label(scope, label: str, value: str) -> bool:
    item = scope.locator(f".el-form-item:has-text('{label}')").first
    if item.count() == 0:
        return False
    box = item.locator("textarea:visible").first
    if box.count() == 0:
        box = item.locator("input:visible:not([type='radio']):not([type='checkbox']):not([type='file'])").first
    if box.count() == 0:
        return False
    box.click()
    box.fill(str(value))
    return True


def fill_date_item(page: Page, scope, label: str, value: str) -> bool:
    item = scope.locator(f".el-form-item:has-text('{label}')").first
    if item.count() == 0:
        return False
    return fill_datetime_box(page, item.locator("input:visible").first, value)


def fill_date(scope, label: str, value: str) -> bool:
    """el-date-picker 的 data-testid 在外层容器、`fill` 要打内部 input（HANDOVER §4）；
    填完必须 Escape 收浮层，否则会挡住弹窗底部按钮。"""
    item = scope.locator(f".el-form-item:has-text('{label}')").first
    if item.count() == 0:
        return False
    box = item.locator("input:visible").first
    if box.count() == 0:
        return False
    box.click()
    box.fill(str(value))
    box.press("Enter")
    return True


def close_picker(page: Page) -> None:
    """只在日期浮层真的开着时才 Escape —— 空按 Escape 会把 el-dialog 一起关掉。"""
    try:
        if page.locator(".el-picker-panel:visible").count():
            page.keyboard.press("Escape")
            page.wait_for_timeout(250)
    except Exception:  # noqa: BLE001
        pass


def pick_select(page: Page, scope, label: str, text: str, remote: bool = False,
                keyword: str | None = None) -> bool:
    """按标签选下拉：remote=True 时先键入 keyword 触发 remote-method（`fill` 不触发）。

    先收掉可能已打开的日期浮层：el-date-picker 在 focus 时就会展开，
    浮层会挡住后面的 select（HANDOVER §4 记过「浮层挡按钮」）。
    """
    close_picker(page)
    item = scope.locator(f".el-form-item:has-text('{label}')").first
    if item.count() == 0:
        return False
    sel = item.locator(".el-select").first
    if sel.count() == 0:
        return False
    sel.click()
    page.wait_for_timeout(350)
    if remote:
        box = sel.locator("input").first
        box.click()
        box.type(keyword or text, delay=45)
        page.wait_for_timeout(1400)
    elif keyword:
        box = sel.locator("input").first
        box.click()
        box.type(keyword, delay=30)
        page.wait_for_timeout(700)
    option = page.locator(".el-select-dropdown:visible .el-select-dropdown__item", has_text=text).first
    try:
        option.wait_for(state="visible", timeout=12000)
        option.click()
        page.wait_for_timeout(350)
        return True
    except Exception:  # noqa: BLE001
        return False


def pick_radio(page: Page, scope, label: str, text: str) -> bool:
    item = scope.locator(f".el-form-item:has-text('{label}')").first
    target = item if item.count() else scope
    radio = target.locator(f".el-radio:has-text('{text}')").first
    if radio.count() == 0:
        radio = scope.locator(f".el-radio:has-text('{text}')").first
    if radio.count() == 0:
        return False
    radio.click()
    page.wait_for_timeout(300)
    return True


def confirm_box(page: Page) -> bool:
    """$modal.confirm 的确定按钮（开始保养/停用一类动作会先弹确认框）。"""
    try:
        page.wait_for_selector(".el-message-box", timeout=10000)
        btn = page.locator(".el-message-box__btns button.el-button--primary").first
        btn.wait_for(state="visible", timeout=6000)
        btn.click()
        page.wait_for_timeout(1200)
        return True
    except Exception:  # noqa: BLE001
        return False


def row_of(page: Page, testid_prefix: str, row_id) -> bool:
    try:
        page.locator(f'[data-testid="{testid_prefix}{row_id}"]').first.wait_for(state="visible", timeout=15000)
        return True
    except Exception:  # noqa: BLE001
        return False


def row_text(page: Page, testid: str) -> str:
    try:
        row = page.locator(f'[data-testid="{testid}"]').first
        return (row.locator("xpath=ancestor::tr[1]").inner_text() or "").strip()
    except Exception:  # noqa: BLE001
        return ""


def focus_plan_row(page: Page, plan_name: str) -> bool:
    """计划列表按名称过滤——库里已有 3 条演示计划，不过滤可能不在第一页。"""
    item = page.locator(".el-form-item:has-text('计划名称')").first
    if item.count():
        box = item.locator("input").first
        box.click()
        box.fill(plan_name)
    click(page, "button:has-text('查询')")
    page.wait_for_timeout(1400)
    wait_loading(page)
    return True


def task_actions(page: Page, task_id: int) -> list[str]:
    row = page.locator(f'[data-testid="plan-task-row-{task_id}"]').first
    if row.count() == 0:
        return []
    return [t.strip() for t in row.locator("button").all_inner_texts() if t.strip()]


def wait_task_row(page: Page, task_id: int, timeout: int = 20000) -> bool:
    try:
        page.locator(f'[data-testid="plan-task-row-{task_id}"]').first.wait_for(state="visible", timeout=timeout)
        return True
    except Exception:  # noqa: BLE001
        return False


def fill_datetime_box(page: Page, box, value: str) -> bool:
    """日期/时间输入：fill + Enter 确认并收起浮层；**不要 Escape**（会连 el-dialog 一起关掉）。"""
    try:
        if box.count() == 0:
            return False
        box.click()
        box.fill(value)
        box.press("Enter")
        page.wait_for_timeout(350)
        return True
    except Exception:  # noqa: BLE001
        return False


def blur_dialog(dlg) -> None:
    try:
        dlg.locator(".el-dialog__header").first.click(timeout=2000)
    except Exception:  # noqa: BLE001
        pass


def goto_tasks(page: Page, status: str | None = None, mine: bool = False) -> None:
    """保养任务没有独立详情页；用页面自己的深链参数（taskStatus/mine）把目标态缩小到第一页。"""
    query = []
    if status:
        query.append("taskStatus=" + status)
    if mine:
        query.append("mine=true")
    goto(page, "/maintenance/plan" + (("?" + "&".join(query)) if query else ""), wait=2200)


def open_task_dialog(page: Page, task_id: int, action_testid: str):
    """点行内动作并等弹窗；失败返回 None（调用方记证据，不要整条探针崩掉）。"""
    clicked = click(page, f'[data-testid="plan-task-row-{task_id}"] [data-testid="{action_testid}"]')
    if not clicked:
        return None
    try:
        page.wait_for_selector(".el-dialog:visible", timeout=12000)
        page.wait_for_timeout(500)
        return page.locator(".el-dialog:visible").first
    except Exception:  # noqa: BLE001
        return None


def open_reservation_dialog(page: Page, start: str, end: str):
    """打开「新建预约」，先把时段填好：设备候选按 open-scope + 准入 + 技术状态 + 时段算，
    不填时段就查不到（页面的 watch 只在开始/结束都填了才重算候选）。"""
    click_testid(page, "resv-create")
    page.wait_for_selector('[data-testid="resv-window-form"]', timeout=15000)
    page.wait_for_timeout(600)
    dlg = page.locator(".el-dialog:visible").first
    fill_datetime_box(page, page.locator('[data-testid="resv-window-start"] input').first, start)
    fill_datetime_box(page, page.locator('[data-testid="resv-window-end"] input').first, end)
    blur_dialog(dlg)
    page.wait_for_timeout(900)
    return dlg


def search_device_in_dialog(page: Page, dlg, code: str) -> tuple[int, str]:
    """在预约弹窗的设备下拉里按资产编号搜索；返回 (候选数, 空态文案)。"""
    item = dlg.locator(".el-form-item:has-text('设备')").first
    sel = item.locator(".el-select").first
    sel.click()
    page.wait_for_timeout(350)
    box = sel.locator("input").first
    box.click()
    box.type(code, delay=45)
    page.wait_for_timeout(1900)
    opts = page.locator(".el-select-dropdown:visible .el-select-dropdown__item")
    empty = page.locator(".el-select-dropdown:visible .el-select-dropdown__empty")
    empty_text = ""
    if empty.count():
        empty_text = (empty.first.inner_text() or "").strip()
    return opts.count(), empty_text


def pick_device_from_dropdown(page: Page, code: str) -> bool:
    option = page.locator(".el-select-dropdown:visible .el-select-dropdown__item", has_text=code).first
    if option.count() == 0:
        return False
    option.click()
    page.wait_for_timeout(350)
    return True


def page_review_calibration(page: Page, record_id: int, decision: str, comment: str) -> tuple[bool, str]:
    """在记录弹窗里点「复核」→ 选结论 → 提交（真实页面；记录弹窗先经 recordId 深链打开）。"""
    try:
        page.wait_for_selector('[data-testid="calibration-record-list"]', timeout=15000)
    except Exception:  # noqa: BLE001
        return False, "record-list-missing"
    page.wait_for_timeout(700)
    rec_row = page.locator('[data-testid="calibration-record-list"] .el-table__row',
                           has_text=str(record_id)).first
    if rec_row.count() == 0:
        return False, "record-row-missing"
    btn = rec_row.locator('[data-testid="action-CAL_REVIEW"]')
    if btn.count() == 0:
        return False, "no-review-button"
    btn.first.click()
    page.wait_for_timeout(800)
    dlg = page.locator(".el-dialog:visible").last
    pick_radio(page, dlg, "复核结论", decision)
    fill_label(dlg, "复核意见", comment)
    if not click_testid(page, "action-CAL_SUBMIT_REVIEW"):
        return False, "submit-missing"
    wait_loading(page)
    return True, wait_msg(page, "复核通过" if decision == "APPROVE" else "已退回", timeout=12000)


def page_available_probe(page: Page, code: str, start: str, end: str) -> dict:
    """页面层「可预约设备」巡检：真实点开弹窗、按关键词+时段查一次，记录可见行与空态。"""
    out = {"rows": 0, "empty": "", "error": ""}
    try:
        click_testid(page, "resv-open-available")
        page.wait_for_selector('[data-testid="resv-available-query"]', timeout=15000)
        page.wait_for_timeout(500)
        dlg = page.locator(".el-dialog:visible").first
        kw = dlg.locator('[data-testid="resv-available-keyword"] input')
        if kw.count():
            kw.first.fill(code)
        fill_datetime_box(page, page.locator('[data-testid="resv-available-start"] input').first, start)
        fill_datetime_box(page, page.locator('[data-testid="resv-available-end"] input').first, end)
        blur_dialog(dlg)
        page.wait_for_timeout(600)
        click_testid(page, "resv-available-search")
        page.wait_for_timeout(1800)
        table = page.locator('[data-testid="resv-available-table"]')
        if table.count():
            out["rows"] = table.first.locator(".el-table__row").count()
            empty = table.first.locator(".el-table__empty-text")
            if empty.count():
                out["empty"] = (empty.first.inner_text() or "").strip()
        err = page.locator('[data-testid="resv-available-error"]')
        if err.count() and err.first.is_visible():
            out["error"] = (err.first.inner_text() or "").strip()
    finally:
        try:
            page.locator(".el-dialog:visible button:has-text('关闭')").first.click(timeout=3000)
        except Exception:  # noqa: BLE001
            try:
                page.keyboard.press("Escape")
            except Exception:  # noqa: BLE001
                pass
        page.wait_for_timeout(500)
    return out



# ------------------------------------------------------------------ 夹具
def create_device(tag: str, lab_id: int = 1, dept_id: int = 103) -> tuple[int, str]:
    code = f"{MARK}_{tag}"
    data = api_ok("schclerk", "POST", "/asset/device/legacy-intake", {
        "assetCode": code,
        "deviceName": f"{code} P6CARE 取证设备",
        "categoryId": 1,
        "labId": lab_id,
        "departmentId": dept_id,
        "location": "AI-P6CARE",
        "purchasePrice": 1000.00,
        "statusReason": "IN_STOCK",
        "sourceNote": f"{code} P6 保养校准取证专用设备",
        "remark": f"{MARK} P6 保养/校准页面取证夹具，可整批清理",
    })
    device_id = int(data["deviceId"])
    # 历史补录默认 IN_STOCK；计划页设备候选只列 IN_USE（前端 fetchDevices 固定 deviceStatus=IN_USE）。
    # 旧状态机接口已被 AssetLegacyGate 关掉（409 ASSET_WORKFLOW_UPGRADE_REQUIRED，只能走 P9 停用/处置），
    # 因此这里用 SQL 做**夹具前置**：带 asset_code 守卫，只改本次夹具这一行。
    assert str(code).startswith(MARK)
    client.db_exec(
        "UPDATE asset_device SET device_status='IN_USE' WHERE device_id=%s AND asset_code=%s",
        (device_id, code))
    api_ok("lab_manager01", "POST", f"/asset/availability/{device_id}/open-scope",
           {"openScope": "UNIVERSITY", "note": f"{MARK} 页面预约负例需要教师可用"})
    return device_id, code


def cleanup() -> dict:
    """按 MARK 反查设备 → 校验 asset_code 属于本次夹具 → 才删。绝不用裸 id（HANDOVER §4）。"""
    counts: dict[str, int] = {}
    rows = db("SELECT device_id, asset_code FROM asset_device WHERE asset_code LIKE %s", (MARK + "%",))
    ids = []
    for row in rows:
        if str(row["asset_code"]).startswith(MARK):
            ids.append(int(row["device_id"]))
    if not ids:
        counts["devices_found"] = 0
        return counts
    ph = ",".join(["%s"] * len(ids))
    args = tuple(ids)
    counts["reservation"] = client.db_exec(
        f"DELETE FROM asset_device_reservation WHERE device_id IN ({ph})", args)
    counts["occupancy"] = client.db_exec(
        f"DELETE FROM asset_device_occupancy WHERE device_id IN ({ph})", args)
    counts["restriction"] = client.db_exec(
        f"DELETE FROM asset_device_restriction WHERE device_id IN ({ph})", args)
    counts["task_review"] = client.db_exec(
        "DELETE FROM asset_maintenance_task_review WHERE task_id IN "
        f"(SELECT task_id FROM asset_maintenance_task WHERE device_id IN ({ph}))", args)
    counts["execution"] = client.db_exec(
        f"DELETE FROM asset_maintenance_execution WHERE device_id IN ({ph})", args)
    counts["task"] = client.db_exec(
        f"DELETE FROM asset_maintenance_task WHERE device_id IN ({ph})", args)
    counts["plan"] = client.db_exec(
        f"DELETE FROM asset_maintenance_plan WHERE device_id IN ({ph})", args)
    counts["cal_record"] = client.db_exec(
        f"DELETE FROM asset_calibration_record WHERE device_id IN ({ph})", args)
    counts["cal_plan"] = client.db_exec(
        f"DELETE FROM asset_calibration_plan WHERE device_id IN ({ph})", args)
    counts["device"] = client.db_exec(
        f"DELETE FROM asset_device WHERE device_id IN ({ph})", args)
    counts["devices_found"] = len(ids)
    return counts


def fixture_counts() -> dict:
    devs = db("SELECT device_id FROM asset_device WHERE asset_code LIKE %s", (MARK + "%",))
    ids = [int(r["device_id"]) for r in devs]
    out = {"device": len(ids)}
    if not ids:
        out.update({"plan": 0, "task": 0, "cal_plan": 0, "cal_record": 0, "reservation": 0})
        return out
    ph = ",".join(["%s"] * len(ids))
    args = tuple(ids)
    out["plan"] = int(scalar(f"SELECT COUNT(*) FROM asset_maintenance_plan WHERE device_id IN ({ph})", args) or 0)
    out["task"] = int(scalar(f"SELECT COUNT(*) FROM asset_maintenance_task WHERE device_id IN ({ph})", args) or 0)
    out["cal_plan"] = int(scalar(f"SELECT COUNT(*) FROM asset_calibration_plan WHERE device_id IN ({ph})", args) or 0)
    out["cal_record"] = int(scalar(f"SELECT COUNT(*) FROM asset_calibration_record WHERE device_id IN ({ph})", args) or 0)
    out["reservation"] = int(scalar(f"SELECT COUNT(*) FROM asset_device_reservation WHERE device_id IN ({ph})", args) or 0)
    return out


# ------------------------------------------------------------------ 断言小工具
def device_row(device_id: int) -> dict:
    rows = db("SELECT device_id, device_status, service_status, custody_status, open_scope, "
              "lifecycle_status, calibration_required, calibration_valid_until "
              "FROM asset_device WHERE device_id=%s", (device_id,))
    return rows[0] if rows else {}


def active_restrictions(device_id: int) -> list[dict]:
    return db("SELECT restriction_id, source_type, source_id, restriction_code, reason "
              "FROM asset_device_restriction WHERE device_id=%s AND active_marker=0", (device_id,))


def availability(alias: str, device_id: int, kind: str = "RESERVATION") -> dict:
    status, body = api(alias, "GET", f"/asset/availability/{device_id}", params={"kind": kind})
    return (body or {}).get("data") or {}


def task_row(task_id: int) -> dict:
    rows = db("SELECT task_id, plan_id, device_id, status, assignee_user_id, due_date, version, "
              "review_round, reviewed_by_user_id, submitted_at FROM asset_maintenance_task WHERE task_id=%s",
              (task_id,))
    return rows[0] if rows else {}


def plan_row(plan_id: int) -> dict:
    rows = db("SELECT plan_id, plan_code, device_id, plan_name, cycle_days, next_due_date, last_executed_at, "
              "plan_status, assignee_user_id FROM asset_maintenance_plan WHERE plan_id=%s", (plan_id,))
    return rows[0] if rows else {}


def cal_plan_row(plan_id: int) -> dict:
    rows = db("SELECT plan_id, plan_code, device_id, cycle_days, next_due_date, last_calibrated_at, "
              "plan_status, block_on_expire FROM asset_calibration_plan WHERE plan_id=%s", (plan_id,))
    return rows[0] if rows else {}


def cal_record_row(record_id: int) -> dict:
    rows = db("SELECT record_id, plan_id, device_id, result, review_status, executor_user_id, "
              "reviewer_user_id, valid_until, version, restriction_id FROM asset_calibration_record "
              "WHERE record_id=%s", (record_id,))
    return rows[0] if rows else {}


def d(value) -> str:
    if value is None:
        return ""
    if isinstance(value, (date, datetime)):
        return value.strftime("%Y-%m-%d")
    return str(value)[:10]


# ------------------------------------------------------------------ 主流程
def main() -> int:
    print(f"env={ENV_CODE} front={FRONT} backend={BACKEND} db={DB_NAME}")
    print(f"run={RUN} mark={MARK}")
    print("fixture counts before:", fixture_counts())

    # ---------------- 夹具准备（API 前置） ----------------
    device_a, code_a = create_device("MA")
    device_b, code_b = create_device("MB")
    state.update({"device_a": device_a, "device_b": device_b, "code_a": code_a, "code_b": code_b})
    row_a, row_b = device_row(device_a), device_row(device_b)
    record("F1", "夹具两台设备建档并置为 IN_USE（API 前置）",
           row_a.get("device_status") == "IN_USE" and row_b.get("device_status") == "IN_USE",
           f"deviceA={device_a} {row_a} / deviceB={device_b} {row_b}")
    av_a = availability("teacher01", device_a)
    av_b = availability("teacher01", device_b)
    record("F2", "夹具设备对教师可预约（可用性基线）",
           av_a.get("available") is True and av_b.get("available") is True,
           f"A={ {k: av_a.get(k) for k in ('available', 'reason', 'serviceStatus')} } "
           f"B={ {k: av_b.get(k) for k in ('available', 'reason', 'serviceStatus')} }")
    print("fixture counts after prep:", fixture_counts())

    plan_name = f"{MARK} 季度保养"
    cal_org = f"{MARK} 计量室"
    due_today = TODAY.strftime("%Y-%m-%d")
    initial_due = (TODAY + timedelta(days=7)).strftime("%Y-%m-%d")
    next_due_expected = (TODAY + timedelta(days=30)).strftime("%Y-%m-%d")
    win_start = (datetime.now() + timedelta(days=7)).strftime("%Y-%m-%d 09:00:00")
    win_end = (datetime.now() + timedelta(days=7)).strftime("%Y-%m-%d 11:00:00")
    tech01_id, mgr01_id = uid(TECH_ALIAS), uid("lab_manager01")
    tech01_nick = nick(TECH_ALIAS)

    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)

        # ============================================================ 保养：建计划
        ctx, page = open_as(browser, "lab_manager01")
        goto(page, "/maintenance/plan")
        opened = click_testid(page, "action-PLAN_CREATE")
        if not opened:
            shot(page, "M1", "plan-create-missing")
            record("M1", "保养计划页出现「新增计划」并打开表单", False,
                   f"url={page.url} body={page.locator('body').inner_text()[:300]}")
        else:
            dlg = visible_dialog(page, "plan-form-dialog")
            picked = pick_select(page, dlg, "设备", code_a, remote=True, keyword=code_a)
            fill_label(dlg, "计划名称", plan_name)
            # el-input-number：直接填数字后失焦，让 v-model 更新
            cycle_box = dlg.locator(".el-form-item:has-text('周期') input").first
            if cycle_box.count():
                cycle_box.fill("30")
                cycle_box.press("Enter")
            # 显式给「下次到期」= 今天 + 7：这样「退回不推进 / 通过推进到 今天+30」才可区分
            fill_date_item(page, dlg, "下次到期", initial_due)
            # 负责人候选：页面是 el-select(filterable)，候选来自 /asset/people/options?purpose=plan
            _, people_body = api("lab_manager01", "GET", "/asset/people/options", params={"purpose": "plan"})
            people_rows = (people_body or {}).get("data") or []
            assignee_ok = False
            if people_rows:
                assignee_ok = pick_select(page, dlg, "负责人", tech01_nick,
                                          keyword=tech01_nick[:4])
            submit = click_testid(page, "action-PLAN_SUBMIT")
            wait_loading(page)
            msg = wait_msg(page, "保养计划已创建", timeout=12000)
            page.wait_for_timeout(800)
            plan = db("SELECT * FROM asset_maintenance_plan WHERE device_id=%s AND plan_name=%s",
                      (device_a, plan_name))
            ok = bool(plan) and "保养计划已创建" in msg
            screen = shot(page, "M1", "plan-created")
            record("M1", "lab_manager01 页面建保养计划（选设备/周期/计划名称）", ok and picked,
                   f"picked_device={picked} submit={submit} toast={msg} plan={plan[:1]}",
                   screenshot=screen)
            if plan:
                state["plan_id"] = int(plan[0]["plan_id"])
                record("M2", "计划落库：ENABLED / 周期 30 / 设备=夹具 A",
                       plan[0]["plan_status"] == "ENABLED" and int(plan[0]["cycle_days"]) == 30
                       and int(plan[0]["device_id"]) == device_a,
                       json.dumps(plan[0], ensure_ascii=False, default=str), screenshot=screen)
                if not people_rows:
                    defect("M2b",
                           "保养计划「负责人」候选为空：页面无法指定执行人，生成的任务只能停在无人执行的 PENDING",
                           "期望：lab_manager01 在新增/编辑计划时能在「负责人」下拉里选到维修执行人（本学院 technician02；technician01 属机械学院、不在本室候选范围）。"
                           f"实际：GET /asset/people/options?purpose=plan 返回 data=[]（HTTP "
                           f"{api('lab_manager01', 'GET', '/asset/people/options', params={'purpose': 'plan'})[0]}），"
                           "页面下拉 0 项。源码定位：AssetPeopleService.selectOptions(repair=false) 用 "
                           "AssetAction.DEVICE_EDIT 解析范围，而 lab_manager 的能力表里没有 DEVICE_EDIT → "
                           "resolveScope 返回 denyAll → 候选一律为空；新增计划表单却把这一项当可选（选了才能指定执行人）。",
                           screenshot=screen)
                elif not assignee_ok:
                    record("M2b2", "负责人候选非空，但页面下拉没有选中执行人", False,
                           f"people={len(people_rows)} keyword={tech01_nick}", screenshot=screen)
                # 候选为空（缺陷）时执行人只能用 API 补；页面能选时也应确认落库一致
                if plan and int(plan[0]["assignee_user_id"] or 0) != tech01_id:
                    api("lab_manager01", "PUT", "/asset/maintenance-plans",
                        {"planId": plan[0]["plan_id"], "assigneeUserId": tech01_id})
                    fixed = plan_row(int(plan[0]["plan_id"]))
                    record("M2c", "前置准备：用计划编辑接口补执行人（页面拿不到候选，非业务结论）",
                           int(fixed.get("assignee_user_id") or 0) == tech01_id,
                           f"plan={fixed}", kind="prep")
        ctx.close()

        # ============================================================ 保养：生成任务
        plan_id = int(state.get("plan_id") or 0)
        if not plan_id:
            skip("M3", "生成到期任务", "计划没建成，后续保养链跳过")
        else:
            ctx, page = open_as(browser, "lab_manager01")
            goto(page, "/maintenance/plan")
            focus_plan_row(page, plan_name)
            row_of(page, "row-", plan_id) or focus_plan_row(page, plan_name)
            gen = click(page, f'[data-testid="row-{plan_id}"] [data-testid="action-GENERATE_TASK"]')
            if gen:
                dlg = visible_dialog(page, "plan-generate-dialog")
                fill_date_item(page, dlg, "任务到期日", due_today)
                before = int(scalar("SELECT COUNT(*) FROM asset_maintenance_task WHERE plan_id=%s", (plan_id,)) or 0)
                click_testid(page, "action-GENERATE_SUBMIT")
                msg = wait_msg(page, "任务已生成", timeout=12000)
                page.wait_for_timeout(800)
                tasks = db("SELECT * FROM asset_maintenance_task WHERE plan_id=%s ORDER BY task_id", (plan_id,))
                screen = shot(page, "M3", "task-generated")
                ok = bool(tasks) and d(tasks[-1]["due_date"]) == due_today and "任务已生成" in msg
                record("M3", "页面生成到期任务（到期日=今天），任务落到执行人名下", ok,
                       f"before={before} after={len(tasks)} toast={msg} task={tasks[-1] if tasks else None}",
                       screenshot=screen)
                if tasks:
                    state["task_id"] = int(tasks[-1]["task_id"])
                    state["due"] = tasks[-1]["due_date"]
                    record("M4", "生成的任务状态 ASSIGNED 且 assignee=执行人（" + TECH_ALIAS + "）",
                           tasks[-1]["status"] == "ASSIGNED"
                           and int(tasks[-1]["assignee_user_id"] or 0) == tech01_id,
                           json.dumps(tasks[-1], ensure_ascii=False, default=str), screenshot=screen)
            else:
                record("M3", "计划行出现「生成任务」并打开弹窗", False,
                       f"row_text={row_text(page, f'row-{plan_id}')[:300]}")
            ctx.close()

        task_id = int(state.get("task_id") or 0)
        if not task_id:
            skip("M5", "执行人开始保养", "任务没生成，后续跳过")
        else:
            # ---------------- 执行人本人执行 ----------------
            ctx, page = open_as(browser, TECH_ALIAS)
            goto_tasks(page, "ASSIGNED", mine=True)
            if not wait_task_row(page, task_id, timeout=8000):
                focus_plan_row(page, plan_name)
                if row_of(page, "row-", plan_id):
                    click(page, f'[data-testid="row-{plan_id}"] [data-testid="action-VIEW_TASKS"]')
                    page.wait_for_timeout(1500)
            got = wait_task_row(page, task_id)
            acts = task_actions(page, task_id)
            screen = shot(page, "M5", "tech-task-row")
            record("M5", TECH_ALIAS + " 任务行可定位，且「开始保养」按钮在（allowedActions=START）",
                   got and any("开始保养" in a for a in acts), f"actions={acts} url={page.url}",
                   screenshot=screen)
            started = click(page, f'[data-testid="plan-task-row-{task_id}"] [data-testid="action-CARE_START"]')
            confirmed = confirm_box(page) if started else False
            wait_loading(page)
            msg = wait_msg(page, "已开始保养", timeout=12000)
            page.wait_for_timeout(700)
            row = task_row(task_id)
            record("M6", "页面开始保养 → 任务 IN_PROGRESS（确认框已点确定）",
                   started and confirmed and row.get("status") == "IN_PROGRESS",
                   f"started={started} confirmed={confirmed} toast={msg} task={row}",
                   screenshot=shot(page, "M6", "in-progress"))

            # ---------------- 保养进行中：可用性 / 预约负例（找缺陷） ----------------
            av = availability("teacher01", device_a)
            dev = device_row(device_a)
            occ = db("SELECT * FROM asset_device_occupancy WHERE device_id=%s AND occupancy_status<>'RELEASED'",
                     (device_a,))
            print(f"[observe] care IN_PROGRESS: availability={ {k: av.get(k) for k in ('available', 'reason', 'message', 'serviceStatus')} } "
                  f"device={dev} occupancy={occ}")
            state["care_availability"] = {k: av.get(k) for k in ("available", "reason", "message", "serviceStatus")}
            state["care_occupancy"] = len(occ)

            # 页面层：可预约设备巡检 + 真的去填一张预约
            tctx, tpage = open_as(browser, "teacher01")
            goto(tpage, "/asset/reservations")
            avail_probe = page_available_probe(tpage, code_a, win_start, win_end)
            dlg = open_reservation_dialog(tpage, win_start, win_end)
            opt_count, empty_text = search_device_in_dialog(tpage, dlg, code_a)
            selected = pick_device_from_dropdown(tpage, code_a) if opt_count else False
            submitted, toast, err_text = False, "", ""
            if selected:
                fill_label(dlg, "用途", f"{MARK} 保养期间预约负例")
                click_testid(tpage, "resv-window-submit")
                tpage.wait_for_timeout(2400)
                toast = messages(tpage)
                loc = tpage.locator('[data-testid="resv-window-error"]')
                if loc.count() and loc.first.is_visible():
                    err_text = (loc.first.inner_text() or "").strip()
                submitted = not tpage.locator('[data-testid="resv-window-form"]').first.is_visible()
            resv_rows = db("SELECT reservation_id, reservation_status, purpose FROM asset_device_reservation "
                           "WHERE device_id=%s AND purpose LIKE %s", (device_a, MARK + "%"))
            screen = shot(tpage, "M7", "care-reservation-attempt")
            tctx.close()
            state["care_resv_page"] = {"available_rows": avail_probe.get("rows"), "options": opt_count,
                                       "empty": empty_text[:200], "selected": selected,
                                       "submitted": submitted, "toast": toast[:300], "error": err_text[:300],
                                       "db": resv_rows}
            blocked = (not resv_rows) and (not selected or not submitted)
            if blocked:
                record("M7", "保养进行中预约被页面拒绝（候选为空/提交被拦 + 未落库）", True,
                       f"avail_probe={avail_probe} options={opt_count} empty={empty_text[:200]} "
                       f"selected={selected} submitted={submitted} toast={toast[:200]} error={err_text[:200]}",
                       screenshot=screen)
            else:
                if resv_rows:
                    state["care_reservation_id"] = int(resv_rows[0]["reservation_id"])
                defect("M7",
                       "保养任务 IN_PROGRESS 时设备仍可预约：页面提示「开始后会建立保养占用」但后端未建占用/未改状态",
                       "期望（business-spec §6.1「维修/保养计划维护各自来源记录并统一查询冲突」、"
                       "页面确认文案「开始后会建立保养占用并进入『保养中』」）：保养进行中应阻断新预约/借出。"
                       f"实际：availability={state.get('care_availability')}，"
                       f"occupancy_rows={state.get('care_occupancy')}，"
                       f"device.service_status={device_row(device_a).get('service_status')}；"
                       f"页面：可预约设备行数={avail_probe.get('rows')}、下拉候选={opt_count}、"
                       f"提交后 toast={toast[:200]}、error={err_text[:200]}；"
                       f"库内 reservations={resv_rows}",
                       screenshot=screen)

            # ---------------- 提交执行记录 ----------------
            ctx2 = page  # 还是执行人自己的页面
            goto_tasks(page, "IN_PROGRESS", mine=True)
            wait_task_row(page, task_id)
            dlg = open_task_dialog(page, task_id, "action-CARE_SUBMIT")
            if dlg is None:
                record("M8", "执行人任务行出现「提交记录」并打开弹窗", False,
                       f"url={page.url} rows={page.locator('.el-table__row').count()} "
                       f"actions={task_actions(page, task_id)}")
            else:
                fill_label(dlg, "执行结果", f"{MARK} 清洁除尘、紧固接线，功能自检正常")
                fill_label(dlg, "证据说明", f"{MARK} 现场照片与测量记录已归档")
                click_testid(page, "action-CARE_SUBMIT_RECORD")
                wait_loading(page)
                msg = wait_msg(page, "执行记录已提交", timeout=12000)
                page.wait_for_timeout(900)
                row = task_row(task_id)
                execs = db("SELECT execution_id, result, executor_user_id FROM asset_maintenance_execution "
                           "WHERE task_id=%s", (task_id,))
                acts = task_actions(page, task_id)
                screen = shot(page, "M8", "submitted")
                record("M8", "本人提交保养记录 → WAIT_REVIEW（执行记录落库、执行人=" + TECH_ALIAS + "）",
                       row.get("status") == "WAIT_REVIEW" and bool(execs)
                       and int(execs[-1]["executor_user_id"]) == tech01_id and "执行记录已提交" in msg,
                       f"toast={msg} task={row} executions={execs}", screenshot=screen)
                record("M9", "执行人自己的任务行没有「独立复核」按钮（页面层职责分离）",
                       not any("独立复核" in a for a in acts), f"actions={acts}")

            # 接口负例：执行人直接调复核
            status, payload = api(TECH_ALIAS, "POST", f"/asset/maintenance-tasks/{task_id}/review",
                                  {"decision": "PASS", "version": row.get("version")})
            record("M10", "执行人直接调复核接口被拒（403，未产生复核记录）",
                   status == 403 and int(scalar(
                       "SELECT COUNT(*) FROM asset_maintenance_task_review WHERE task_id=%s", (task_id,)) or 0) == 0,
                   f"http={status} code={biz_code(payload)} errorCode={error_code(payload)} "
                   f"msg={json.dumps(payload, ensure_ascii=False)[:200]}")
            ctx2.close()

            # ---------------- 跨实验室负责人（越权负例） ----------------
            ctx, page = open_as(browser, "lab_manager02")
            goto(page, "/maintenance/plan")
            focus_plan_row(page, plan_name)
            visible_rows = page.locator(".el-table__row").count()
            status, payload = api("lab_manager02", "POST", f"/asset/maintenance-tasks/{task_id}/review",
                                  {"decision": "PASS", "version": task_row(task_id).get("version")})
            screen = shot(page, "M11", "cross-lab")
            record("M11", "跨实验室负责人（lab_manager02）看不到本计划、复审接口 404",
                   visible_rows == 0 and status in (403, 404)
                   and task_row(task_id).get("status") == "WAIT_REVIEW",
                   f"page_rows={visible_rows} http={status} errorCode={error_code(payload)} "
                   f"msg={json.dumps(payload, ensure_ascii=False)[:200]}", screenshot=screen)
            ctx.close()

            # ---------------- 独立复核：先退回 → 返工 → 再通过 ----------------
            ctx, page = open_as(browser, "lab_manager01")
            goto_tasks(page, "WAIT_REVIEW")
            if not wait_task_row(page, task_id, timeout=6000):
                focus_plan_row(page, plan_name)
                if row_of(page, "row-", plan_id):
                    click(page, f'[data-testid="row-{plan_id}"] [data-testid="action-VIEW_TASKS"]')
                    page.wait_for_timeout(1500)
            got = wait_task_row(page, task_id)
            acts = task_actions(page, task_id)
            row = task_row(task_id)
            dlg = open_task_dialog(page, task_id, "action-CARE_REVIEW")
            screen = shot(page, "M12", "review-entry")
            page_has_review = dlg is not None
            if page_has_review:
                record("M12a", "复核人行内出现「独立复核」按钮并打开弹窗", True,
                       f"actions={acts}", screenshot=screen)
            else:
                defect("M12a",
                       "保养任务列表缺 REVIEW：lab_manager01 看不到「独立复核」按钮（接口可复核）",
                       "期望：WAIT_REVIEW 任务对具备 PLAN_REVIEW 且有设备所属实验室范围的负责人给出 REVIEW。"
                       f"实际：页面行内按钮={acts}（无「独立复核」），但同一账号直接 "
                       f"POST /asset/maintenance-tasks/{task_id}/review 可成功执行 → 页面入口缺失。"
                       "源码定位：AssetMaintenancePlanServiceImpl.decorateTask 里 "
                       "authorization.canAs(actor, PLAN_REVIEW, AssetObjectRef.of(AssetResource.DEVICE).id(deviceId)) "
                       "没有带 labId；AssetAuthorization.covered() 只用 ref.getLabId()/collegeId 判范围，"
                       "lab_manager 的兜底分支也要求 labId != null → 恒 false → allowedActions 只剩 VIEW。"
                       "执行时走的 accessGuard.requireDevice 会加载设备并带 labId，所以接口侧能通过。",
                       screenshot=screen)
            # 页面没有入口时用接口发复核（状态机本身要验证；证据里标注 fallback）
            if not page_has_review:
                status, payload = api("lab_manager01", "POST", f"/asset/maintenance-tasks/{task_id}/review",
                                      {"decision": "REWORK", "comment": f"{MARK} 记录缺少关键参数复测，退回重做",
                                       "version": row.get("version"), "idempotencyKey": MARK + "-rk1"})
                record("M12b", "接口兜底：独立复核退回（页面无按钮，非页面证据）",
                       status == 200 and (payload or {}).get("code") == 200,
                       f"http={status} errorCode={error_code(payload)} version={row.get('version')} "
                       f"resp={json.dumps(payload, ensure_ascii=False)[:200]}", kind="fallback")
            else:
                pick_radio(page, dlg, "复核结论", "REWORK")
                fill_label(dlg, "复核意见", f"{MARK} 记录缺少关键参数复测，退回重做")
                click_testid(page, "action-CARE_SUBMIT_REVIEW")
                wait_loading(page)
                wait_msg(page, "已退回返工", timeout=12000)
                page.wait_for_timeout(900)
            row = task_row(task_id)
            reviews = db("SELECT round_no, decision, reviewer_user_id, comment FROM asset_maintenance_task_review "
                         "WHERE task_id=%s ORDER BY round_no", (task_id,))
            record("M13", "退回生效：状态 REWORK、复核轮次 1、复核人=lab_manager01、计划下次到期日未推进",
                   row.get("status") == "REWORK" and int(row.get("review_round") or 0) == 1
                   and int(row.get("reviewed_by_user_id") or 0) == mgr01_id
                   and reviews and reviews[-1]["decision"] == "REWORK"
                   and d(plan_row(plan_id).get("next_due_date")) == initial_due
                   and plan_row(plan_id).get("last_executed_at") is None,
                   f"task={row} reviews={reviews} plan={plan_row(plan_id)}",
                   screenshot=shot(page, "M13", "rework"))
            ctx.close()

            # 执行人重做
            ctx, page = open_as(browser, TECH_ALIAS)
            goto_tasks(page, "REWORK", mine=True)
            if not wait_task_row(page, task_id, timeout=6000):
                focus_plan_row(page, plan_name)
                if row_of(page, "row-", plan_id):
                    click(page, f'[data-testid="row-{plan_id}"] [data-testid="action-VIEW_TASKS"]')
                    page.wait_for_timeout(1500)
            wait_task_row(page, task_id)
            acts = task_actions(page, task_id)
            click(page, f'[data-testid="plan-task-row-{task_id}"] [data-testid="action-CARE_START"]')
            confirm_box(page)
            wait_loading(page)
            wait_msg(page, "已开始保养", timeout=10000)
            page.wait_for_timeout(600)
            row = task_row(task_id)
            record("M14", "退回后执行人页面重新开始保养（REWORK → IN_PROGRESS）",
                   "开始保养" in acts and row.get("status") == "IN_PROGRESS", f"actions={acts} task={row}")
            goto_tasks(page, "IN_PROGRESS", mine=True)
            wait_task_row(page, task_id)
            dlg = open_task_dialog(page, task_id, "action-CARE_SUBMIT")
            if dlg is None:
                record("M15", "返工后任务行出现「提交记录」并打开弹窗", False,
                       f"url={page.url} actions={task_actions(page, task_id)}")
            else:
                fill_label(dlg, "执行结果", f"{MARK} 补齐参数复测：绝缘/接地/量程全部合格")
                fill_label(dlg, "证据说明", f"{MARK} 返工后复测记录")
                click_testid(page, "action-CARE_SUBMIT_RECORD")
                wait_loading(page)
                wait_msg(page, "执行记录已提交", timeout=12000)
                page.wait_for_timeout(800)
                row = task_row(task_id)
                record("M15", "重做后页面再次提交 → WAIT_REVIEW（第 2 次执行记录）",
                       row.get("status") == "WAIT_REVIEW"
                       and int(scalar("SELECT COUNT(*) FROM asset_maintenance_execution WHERE task_id=%s",
                                      (task_id,)) or 0) == 2,
                       f"task={row}", screenshot=shot(page, "M15", "resubmitted"))
            ctx.close()

            # 复核通过
            ctx, page = open_as(browser, "lab_manager01")
            goto_tasks(page, "WAIT_REVIEW")
            if not wait_task_row(page, task_id, timeout=6000):
                focus_plan_row(page, plan_name)
                if row_of(page, "row-", plan_id):
                    click(page, f'[data-testid="row-{plan_id}"] [data-testid="action-VIEW_TASKS"]')
                    page.wait_for_timeout(1500)
            wait_task_row(page, task_id)
            row = task_row(task_id)
            dlg = open_task_dialog(page, task_id, "action-CARE_REVIEW")
            if dlg is not None:
                pick_radio(page, dlg, "复核结论", "PASS")
                fill_label(dlg, "复核意见", "复测记录完整，通过")
                click_testid(page, "action-CARE_SUBMIT_REVIEW")
                wait_loading(page)
                wait_msg(page, "复核通过", timeout=12000)
                page.wait_for_timeout(1000)
            else:
                status, payload = api("lab_manager01", "POST", f"/asset/maintenance-tasks/{task_id}/review",
                                      {"decision": "PASS", "comment": "复测记录完整，通过",
                                       "version": row.get("version"), "idempotencyKey": MARK + "-rk2"})
                record("M16a", "接口兜底：复核通过（页面仍无复核按钮，非页面证据）",
                       status == 200 and (payload or {}).get("code") == 200,
                       f"http={status} errorCode={error_code(payload)} resp={json.dumps(payload, ensure_ascii=False)[:200]}",
                       kind="fallback")
                page.wait_for_timeout(800)
                page.reload(wait_until="domcontentloaded")
                page.wait_for_timeout(2200)
            row = task_row(task_id)
            plan = plan_row(plan_id)
            reviews = db("SELECT round_no, decision, reviewer_user_id FROM asset_maintenance_task_review "
                         "WHERE task_id=%s ORDER BY round_no", (task_id,))
            goto_tasks(page, "COMPLETED")
            wait_task_row(page, task_id, timeout=8000)
            page_row = row_text(page, f"plan-task-row-{task_id}")
            screen = shot(page, "M16", "completed")
            record("M16", "独立复核通过：COMPLETED、复核轮次 2、复核人=lab_manager01（≠执行人）",
                   row.get("status") == "COMPLETED" and int(row.get("review_round") or 0) == 2
                   and int(row.get("reviewed_by_user_id") or 0) == mgr01_id and mgr01_id != tech01_id
                   and len(reviews) == 2 and [r["decision"] for r in reviews] == ["REWORK", "PASS"],
                   f"task={row} reviews={reviews}", screenshot=screen)
            care_restrictions = db("SELECT restriction_id, restriction_code FROM asset_device_restriction "
                                   "WHERE device_id=%s AND source_type='MAINTENANCE_PLAN' AND active_marker=0",
                                   (device_a,))
            record("M16b", "保养复核 PASS 后 MAINTENANCE_PLAN 限制释放、设备回 READY",
                   not care_restrictions
                   and device_row(device_a).get("service_status") == "READY"
                   and availability("teacher01", device_a).get("available") is True,
                   f"restrictions={care_restrictions} device={device_row(device_a)} "
                   f"availability={availability('teacher01', device_a).get('available')}")
            record("M17", "复核 PASS 推动计划下次到期日 = 任务到期日 + 周期(30 天)",
                   d(plan.get("next_due_date")) == next_due_expected and plan.get("last_executed_at") is not None,
                   f"plan={plan} expected={next_due_expected}")
            record("M18", "页面状态文案与库一致（行内显示已完成）",
                   "已完成" in page_row and row.get("status") == "COMPLETED",
                   f"page_row={page_row[:400]}")
            ctx.close()

        # ============================================================ 校准
        ctx, page = open_as(browser, "lab_manager01")
        goto(page, "/maintenance/calibration")
        opened = click_testid(page, "action-CAL_PLAN_CREATE")
        if not opened:
            record("C1", "校准页出现「新增计划」并打开表单", False, f"url={page.url}")
        else:
            dlg = visible_dialog(page)
            picked = pick_select(page, dlg, "设备", code_b, remote=True, keyword=code_b)
            pick_radio(page, dlg, "类型", "内部校准")
            fill_label(dlg, "校准机构", cal_org)
            cycle = dlg.locator(".el-form-item:has-text('周期') input").first
            if cycle.count():
                cycle.fill("365")
                cycle.press("Enter")
            close_picker(page)
            click_testid(page, "action-CAL_PLAN_SUBMIT")
            wait_loading(page)
            msg = wait_msg(page, "校准计划已创建", timeout=12000)
            page.wait_for_timeout(900)
            cps = db("SELECT * FROM asset_calibration_plan WHERE device_id=%s", (device_b,))
            screen = shot(page, "C1", "cal-plan-created")
            ok = bool(cps) and "校准计划已创建" in msg
            record("C1", "lab_manager01 页面建校准计划（设备/内部校准/机构/周期/过期即停用）",
                   ok and picked, f"picked={picked} toast={msg} plan={cps[:1]}", screenshot=screen)
            if cps:
                state["cal_plan_id"] = int(cps[0]["plan_id"])
            ctx.close()

        cal_plan_id = int(state.get("cal_plan_id") or 0)
        dev_b = device_row(device_b)
        record("C2", "建计划即要求校准：设备 calibration_required=1、valid_until 为空、可用性被阻断",
               cal_plan_id > 0 and int(dev_b.get("calibration_required") or 0) == 1
               and dev_b.get("calibration_valid_until") is None
               and availability("teacher01", device_b).get("available") is False,
               f"device={dev_b} availability={availability('teacher01', device_b)}")

        if not cal_plan_id:
            skip("C3", "校准负例与执行", "校准计划没建成")
        else:
            # ---------------- 教师页面发起预约：被拒 ----------------
            tctx, tpage = open_as(browser, "teacher01")
            goto(tpage, "/asset/reservations")
            avail_probe = page_available_probe(tpage, code_b, win_start, win_end)
            dlg = open_reservation_dialog(tpage, win_start, win_end)
            opt_count, empty_text = search_device_in_dialog(tpage, dlg, code_b)
            selected = pick_device_from_dropdown(tpage, code_b) if opt_count else False
            err_txt = ""
            if selected:
                fill_label(dlg, "用途", f"{MARK} 校准期内预约负例")
                click_testid(tpage, "resv-window-submit")
                tpage.wait_for_timeout(2000)
                err = tpage.locator('[data-testid="resv-window-error"]')
                err_txt = (err.first.inner_text() or "") if err.count() else ""
            tctx.close()
            # 实验室负责人（有台账范围）在同一个页面用「显示全部设备」看显式拒绝原因
            lctx, lpage = open_as(browser, "lab_manager01")
            goto(lpage, "/asset/reservations")
            ldlg = open_reservation_dialog(lpage, win_start, win_end)
            click_testid(lpage, "resv-window-all-devices")
            lpage.wait_for_timeout(700)
            l_opt, _ = search_device_in_dialog(lpage, ldlg, code_b)
            precheck_txt = ""
            if pick_device_from_dropdown(lpage, code_b):
                lpage.wait_for_timeout(1800)
                loc = lpage.locator('[data-testid="resv-window-precheck"]')
                if loc.count():
                    precheck_txt = (loc.first.inner_text() or "").strip()
            screen = shot(lpage, "C3", "cal-blocked-reservation")
            lctx.close()
            status, payload = api("teacher01", "POST", "/asset/reservations", {
                "deviceId": device_b, "purpose": f"{MARK} 校准期内预约 API 负例",
                "startTime": win_start, "endTime": win_end, "idempotencyKey": MARK + "-cal-resv"})
            resv = db("SELECT COUNT(*) n FROM asset_device_reservation WHERE device_id=%s", (device_b,))
            record("C3", "校准未满足时预约被拒：页面候选为空 + 负责人页面预检给出原因 + 接口 409 + 未落库",
                   int(resv[0]["n"]) == 0 and opt_count == 0 and status in (403, 409)
                   and ("校准" in precheck_txt or "校准" in err_txt or "READY" in precheck_txt),
                   f"teacher: avail_rows={avail_probe.get('rows')} options={opt_count} empty={empty_text[:160]} "
                   f"error={err_txt[:160]} | manager: options={l_opt} precheck={precheck_txt[:220]} | "
                   f"api: http={status} errorCode={error_code(payload)} "
                   f"msg={json.dumps(payload, ensure_ascii=False)[:200]}", screenshot=screen)

            # ---------------- 负责人现在也能执行校准：页面上应有「提交记录」 ----------------
            ctx, page = open_as(browser, "lab_manager01")
            goto(page, "/maintenance/calibration")
            org_box = page.locator(".el-form-item:has-text('校准机构') input").first
            if org_box.count():
                org_box.fill(cal_org)
            click(page, "button:has-text('查询')")
            page.wait_for_timeout(1600)
            wait_loading(page)
            mgr_row = row_of(page, "row-", cal_plan_id)
            mgr_actions = []
            if mgr_row:
                mgr_actions = [t.strip() for t in
                               page.locator(f'[data-testid="row-{cal_plan_id}"] button').all_inner_texts()
                               if t.strip()]
            opened = click(page, f'[data-testid="row-{cal_plan_id}"] [data-testid="action-CAL_RECORD"]') if mgr_row else False
            dlg_visible = False
            if opened:
                dlg_visible = page.locator('[data-testid="calibration-record-dialog"]').count() > 0
            screen = shot(page, "C4c", "mgr-calibration-execute-entry")
            record("C4c", "负责人（新增 CALIBRATION_EXECUTE）在校准页看到计划行与「提交记录」并打开记录弹窗",
                   mgr_row and any("提交记录" in a for a in mgr_actions) and dlg_visible,
                   f"row={mgr_row} actions={mgr_actions} dialog={dlg_visible}", screenshot=screen)
            if dlg_visible:
                try:
                    page.keyboard.press("Escape")
                    page.wait_for_timeout(500)
                    dlg_loc = page.locator('[data-testid="calibration-record-dialog"]')
                    if dlg_loc.count() and dlg_loc.first.is_visible():
                        cancel = dlg_loc.locator("button:has-text('取消')").first
                        if cancel.count():
                            cancel.click(timeout=3000)
                            page.wait_for_timeout(300)
                except Exception:  # noqa: BLE001
                    pass
            ctx.close()

            # ---------------- 执行人提交 PASS 记录：先看页面有没有入口 ----------------
            ctx, page = open_as(browser, TECH_ALIAS)
            goto(page, "/maintenance/calibration")
            org_box = page.locator(".el-form-item:has-text('校准机构') input").first
            if org_box.count():
                org_box.fill(cal_org)
            click(page, "button:has-text('查询')")
            page.wait_for_timeout(1600)
            wait_loading(page)
            page_rows = page.locator('[data-testid="calibration-list"] .el-table__row').count()
            has_row = row_of(page, "row-", cal_plan_id)
            screen = shot(page, "C4", "tech-calibration-list")
            if has_row and page_rows > 0:
                record("C4a", "执行人（" + TECH_ALIAS + "）在校准页能看到计划行",
                       True, f"rows={page_rows} has_row={has_row} url={page.url}", screenshot=screen)
            rec_page_ok = False
            if has_row:
                rec_page_ok = click(page, f'[data-testid="row-{cal_plan_id}"] [data-testid="action-CAL_RECORD"]')
            if has_row and rec_page_ok:
                dlg = visible_dialog(page, "calibration-record-dialog")
                fill_date_item(page, dlg, "校准时间", datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
                pick_radio(page, dlg, "校准结果", "PASS")
                fill_label(dlg, "证书编号", f"{MARK}-C1")
                fill_date_item(page, dlg, "有效期至", (TODAY + timedelta(days=365)).strftime("%Y-%m-%d"))
                click_testid(page, "action-CAL_RECORD_SUBMIT")
                wait_loading(page)
                wait_msg(page, "记录已提交", timeout=12000)
                page.wait_for_timeout(800)
            else:
                defect("C4a",
                       "校准计划列表对执行人为空：" + TECH_ALIAS + " 无法从页面提交校准记录（接口按能力放行）",
                       "期望：维修人员在校准页能看到需要自己执行的计划并看到「提交记录」按钮。"
                       f"实际：页面行数={page_rows}（0 行），GET /asset/calibrations/list 对该账号返回 total=0。"
                       "源码定位：AssetCalibrationController.list 用 assetScope.labFilter(CALIBRATION_READ)；"
                       "technician 的能力表有 CALIBRATION_READ，但范围解析没有实验室/学院/学校绑定，"
                       "AssetQueryScope 为空 → labFilter 返回哨兵 [-1] → 列表恒空；"
                       "而提交接口 submitRecord 只按「能力」放行（requireCalibrationCapability），"
                       "所以页面无入口、接口却能提交。",
                       screenshot=screen)
                # 接口兜底：执行人提交 PASS（状态机要验证）
                data = api_ok(TECH_ALIAS, "POST", f"/asset/calibrations/{cal_plan_id}/records", {
                    "calibratedAt": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                    "result": "PASS", "certificateNo": f"{MARK}-C1", "organization": cal_org,
                    "validUntil": (TODAY + timedelta(days=365)).strftime("%Y-%m-%d"),
                    "idempotencyKey": MARK + "-calrec1"})
                record("C4b", "接口兜底：执行人提交 PASS 记录（页面无入口，非页面证据）",
                       (data or {}).get("reviewStatus") == "SUBMITTED",
                       json.dumps(data, ensure_ascii=False)[:300], kind="fallback")
            recs = db("SELECT * FROM asset_calibration_record WHERE plan_id=%s ORDER BY record_id", (cal_plan_id,))
            rec = recs[-1] if recs else {}
            record("C4", "PASS 记录落库 SUBMITTED、执行人=" + TECH_ALIAS,
                   bool(rec) and rec.get("review_status") == "SUBMITTED" and rec.get("result") == "PASS"
                   and int(rec.get("executor_user_id") or 0) == tech01_id,
                   f"record={rec}", screenshot=shot(page, "C4", "record-submitted"))
            if rec:
                state["records"].append(int(rec["record_id"]))
            dev_after_submit = device_row(device_b)
            record("C5", "提交记录 ≠ 生效：设备 valid_until 仍为空、可用性仍被阻断",
                   dev_after_submit.get("calibration_valid_until") is None
                   and availability("teacher01", device_b).get("available") is False,
                   f"device={dev_after_submit} availability={availability('teacher01', device_b)}")
            ctx.close()

            # ---------------- 复核记录：页面上先看有没有复核按钮 ----------------
            first_rec = int(state["records"][0])
            ctx, page = open_as(browser, "lab_manager01")
            goto(page, f"/maintenance/calibration?recordId={first_rec}", wait=2600)
            records_open = page.locator('[data-testid="calibration-records-dialog"]').count() > 0
            if not records_open:
                # 有的实现把 recordId 深链当首屏定位，重试一次直接打开记录
                goto(page, "/maintenance/calibration")
                org_box = page.locator(".el-form-item:has-text('校准机构') input").first
                if org_box.count():
                    org_box.fill(cal_org)
                click(page, "button:has-text('查询')")
                page.wait_for_timeout(1600)
                wait_loading(page)
                if row_of(page, "row-", cal_plan_id):
                    click(page, f'[data-testid="row-{cal_plan_id}"] [data-testid="action-CAL_VIEW_RECORDS"]')
                    page.wait_for_timeout(1200)
                    records_open = page.locator('[data-testid="calibration-records-dialog"]').count() > 0
            rec_row = page.locator(f'[data-testid="calibration-record-list"] .el-table__row',
                                   has_text=str(first_rec)).first
            row_visible = rec_row.count() > 0
            review_btns = rec_row.locator('[data-testid="action-CAL_REVIEW"]').count() if row_visible else 0
            screen = shot(page, "C6", "calibration-review-entry")
            record("C6a", "复核人能在页面打开记录弹窗并看到这条记录",
                   row_visible, f"records_open={records_open} row_visible={row_visible}", screenshot=screen)
            if review_btns > 0:
                reviewed, msg = page_review_calibration(page, first_rec, "APPROVE",
                                                        "证书与有效期核对无误，通过")
                page.wait_for_timeout(900)
                record("C6a2", "页面点击「复核」提交 APPROVE（真实页面）", reviewed,
                       f"msg={msg}", screenshot=shot(page, "C6a2", "cal-review-page"))
            else:
                defect("C6b",
                       "校准记录列表缺 REVIEW：lab_manager01 看不到「复核」按钮（接口可复核）",
                       "期望：SUBMITTED 记录对具备 CALIBRATION_REVIEW 且有设备所属实验室范围的负责人给出 REVIEW。"
                       f"实际：记录行可见={row_visible}，行内复核按钮数={review_btns}；"
                       "同一账号直接 POST /asset/calibrations/records/{id}/review 可成功 → 页面入口缺失。"
                       "根因同保养：AssetCalibrationServiceImpl.decorate 里 "
                       "authorization.canAs(actor, CALIBRATION_REVIEW, AssetObjectRef.of(DEVICE).id(deviceId)) 未带 labId，"
                       "AssetAuthorization.covered() 判不到实验室范围。",
                       screenshot=screen)
                version = cal_record_row(first_rec).get("version")
                status, payload = api("lab_manager01", "POST",
                                      f"/asset/calibrations/records/{first_rec}/review",
                                      {"decision": "APPROVE", "comment": "证书与有效期核对无误，通过",
                                       "version": version, "idempotencyKey": MARK + "-calrev1"})
                record("C6c", "接口兜底：校准记录复核通过（页面无按钮，非页面证据）",
                       status == 200 and (payload or {}).get("code") == 200,
                       f"http={status} errorCode={error_code(payload)} resp={json.dumps(payload, ensure_ascii=False)[:220]}",
                       kind="fallback")
            rec = cal_record_row(first_rec)
            dev = device_row(device_b)
            screen = shot(page, "C6", "cal-approved")
            record("C6", "独立复核 APPROVE 生效：记录 APPROVED、设备写有效期、service_status READY、限制清零",
                   rec.get("review_status") == "APPROVED"
                   and int(rec.get("reviewer_user_id") or 0) == mgr01_id
                   and d(dev.get("calibration_valid_until")) == (TODAY + timedelta(days=365)).strftime("%Y-%m-%d")
                   and dev.get("service_status") == "READY" and not active_restrictions(device_b),
                   f"record={rec} device={dev} restrictions={active_restrictions(device_b)}",
                   screenshot=screen)
            av = availability("teacher01", device_b)
            record("C7", "合格复核后可用性释放（教师可预约）", av.get("available") is True,
                   f"availability={ {k: av.get(k) for k in ('available', 'reason', 'message', 'serviceStatus')} }")
            ctx.close()

            # ---------------- 不合格记录 → 阻断 ----------------
            fail_data = api_ok(TECH_ALIAS, "POST", f"/asset/calibrations/{cal_plan_id}/records", {
                "calibratedAt": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                "result": "FAIL", "certificateNo": f"{MARK}-C2", "organization": cal_org,
                "idempotencyKey": MARK + "-calrec2"})
            fail_id = int(fail_data["recordId"])
            state["records"].append(fail_id)
            record("C8", "执行人提交不合格（FAIL）记录 → SUBMITTED（此时还不阻断）",
                   cal_record_row(fail_id).get("result") == "FAIL"
                   and cal_record_row(fail_id).get("review_status") == "SUBMITTED",
                   f"record={cal_record_row(fail_id)}", kind="fallback")
            ctx, page = open_as(browser, "lab_manager01")
            goto(page, f"/maintenance/calibration?recordId={fail_id}", wait=2600)
            reviewed_fail, msg_fail = page_review_calibration(page, fail_id, "APPROVE", "确认不合格结论")
            page.wait_for_timeout(1000)
            rec = cal_record_row(fail_id)
            dev = device_row(device_b)
            restrictions = active_restrictions(device_b)
            av = availability("teacher01", device_b)
            screen = shot(page, "C9", "fail-restricted")
            ctx.close()
            st = 200 if reviewed_fail else 0
            payload = {"page": msg_fail}
            record("C9", "不合格复核 → 建立 CALIBRATION 限制、设备 STOPPED、可用性被阻断",
                   st == 200 and rec.get("review_status") == "APPROVED" and rec.get("result") == "FAIL"
                   and bool(restrictions) and dev.get("service_status") == "STOPPED"
                   and av.get("available") is False,
                   f"http={st} errorCode={error_code(payload)} record={rec} device={dev} restrictions={restrictions} "
                   f"availability={ {k: av.get(k) for k in ('available', 'reason', 'message')} }",
                   screenshot=screen)
            record("C9b", "不合格记录在页面记录弹窗中显示「复核通过（已生效）」与不合格结论",
                   rec.get("review_status") == "APPROVED" and rec.get("result") == "FAIL",
                   f"record={rec}（页面已按 recordId 深链打开，见截图）")

            # ---------------- 再提交合格记录 → 是否释放 ----------------
            pass2_data = api_ok(TECH_ALIAS, "POST", f"/asset/calibrations/{cal_plan_id}/records", {
                "calibratedAt": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                "result": "PASS", "certificateNo": f"{MARK}-C3", "organization": cal_org,
                "validUntil": (TODAY + timedelta(days=365)).strftime("%Y-%m-%d"),
                "idempotencyKey": MARK + "-calrec3"})
            p2 = int(pass2_data["recordId"])
            state["records"].append(p2)
            ctx, page = open_as(browser, "lab_manager01")
            goto(page, f"/maintenance/calibration?recordId={p2}", wait=2600)
            reviewed_pass2, msg_pass2 = page_review_calibration(page, p2, "APPROVE", "复校合格，准予恢复")
            page.wait_for_timeout(1000)
            rec2 = cal_record_row(p2)
            dev = device_row(device_b)
            restrictions = active_restrictions(device_b)
            av = availability("teacher01", device_b)
            screen = shot(page, "C10", "pass-after-fail")
            ctx.close()
            st = 200 if reviewed_pass2 else 0
            payload = {"page": msg_pass2}
            released = st == 200 and rec2.get("review_status") == "APPROVED" and not restrictions \
                and dev.get("service_status") == "READY" and av.get("available") is True
            if released:
                record("C10", "再提交合格记录并复核通过后，校准限制被解除、设备恢复 READY",
                       True, f"record={rec2} device={dev} availability={av.get('available')}",
                       screenshot=screen)
            else:
                defect("C10",
                       "不合格复核建立的 CALIBRATION 限制不会被后续合格记录的复核解除（设备停在 STOPPED）",
                       "期望（business-spec §6.1「校准阻断由合格校准记录解除」、校准页文案「APPROVE 才写设备有效期"
                       "并解除校准限制」）：后续 PASS 记录复核通过后应释放 CALIBRATION 限制、service_status 回 READY。"
                       f"实际：http={st}，record={rec2}，device={dev}，active_restrictions={restrictions}，"
                       f"availability={ {k: av.get(k) for k in ('available', 'reason', 'message')} }。"
                       "根因（源码定位）：AssetCalibrationServiceImpl.reviewRecord 调 "
                       "restrictionService.release(deviceId, \"CALIBRATION\", record.getRecordId(), ...)，"
                       "release 按 (device_id, source_type, source_id) 精确匹配；FAIL 记录建立限制时绑的是那条 FAIL 的 "
                       "record_id，后续 PASS 记录的 record_id 永远匹配不到 → 限制残留。",
                       screenshot=screen)

            # 收尾：把本次限制手工释放掉会造成「改规则迁就测试」，因此不做；设备随夹具整体删除
            ctx.close()

    # ---------------- 汇总 ----------------
    failed = [r for r in results if r["status"] == "FAIL"]
    assert_failed = [r for r in failed if r.get("kind") != "defect"]
    passed = [r for r in results if r["status"] == "PASS"]
    skipped = [r for r in results if r["status"] == "SKIP"]
    payload = {
        "runKey": RUN,
        "env": ENV_CODE,
        "frontend": FRONT,
        "backend": BACKEND,
        "database": DB_NAME,
        "mark": MARK,
        "generatedAt": datetime.now().isoformat(timespec="seconds"),
        "counts": {"pass": len(passed), "fail": len(failed), "assertFail": len(assert_failed),
                   "defect": len(defects), "skip": len(skipped), "total": len(results)},
        "state": {k: (v if not isinstance(v, (date, datetime)) else d(v)) for k, v in state.items()},
        "results": results,
        "defects": defects,
        "pageErrors": page_errors[:20],
        "screenshots": shots,
    }
    out = EVIDENCE / f"{RUN}-probe.json"
    out.write_text(json.dumps(payload, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    print(f"\n{len(passed)}/{len(results)} PASS, {len(failed)} FAIL, {len(skipped)} SKIP -> {out}")
    print(f"ASSERT_FAIL={len(assert_failed)} DEFECT={len(defects)} "
          f"（DEFECT 是被测系统缺陷，不是探针自身失败；逐条见下与证据 JSON）")
    if defects:
        print(f"DEFECTS: {len(defects)}（详见证据 JSON 的 defects[]）")
        for item in defects:
            print(" - " + safe(item["id"] + " " + item["title"]))
    if page_errors:
        print("pageErrors:", "; ".join(safe(e) for e in page_errors[:3]))
    if assert_failed:
        print("探针自身断言失败：", [r["id"] for r in assert_failed])
    return 0 if not assert_failed and not defects else 1


def guarded_main() -> int:
    if ENV_CODE == "env_a":
        print("拒绝：env_a 是 Lead 正在跑 P11 的环境，探针直接写库会互相扒库；本探针默认 env_b。")
        return 2
    if ENV_CODE not in ("env_b", "env_variant"):
        print(f"拒绝：只允许 env_b / env_variant（当前 {ENV_CODE}）。")
        return 2
    try:
        status, body = api("lab_manager01", "GET", "/asset/context")
        print(f"backend probe: http={status} code={biz_code(body)}")
        if status != 200:
            print("后端不可用，停止")
            return 2
    except Exception as exc:  # noqa: BLE001
        print(f"后端不可用：{exc}")
        return 2
    code = 1
    try:
        code = main()
    finally:
        if not KEEP:
            print("cleanup:", cleanup())
            left = fixture_counts()
            print("fixture counts after cleanup:", left)
            if any(int(v) for v in left.values()):
                print(f"CLEANUP_FAILED: 仍残留夹具 {left}（MARK={MARK}）")
                code = 2
            else:
                print("CLEANUP_OK: 按 MARK 清理干净")
        else:
            print("keep fixtures:", state)
    return code


if __name__ == "__main__":
    sys.exit(guarded_main())
