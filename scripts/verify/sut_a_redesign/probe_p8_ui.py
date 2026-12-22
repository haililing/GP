# -*- coding: utf-8 -*-
"""P8 页面取证：盘点任务 → 下达基准 → 自盘（在借拦截）→ 独立复核提差异 → 差异提交/审批/衔接/办结
→ 导出，四个身份（学院资产员 / 实验室负责人 / 学院审批人 / 管理员）各自独立浏览器 context。

与 Worker 证据分开：这里证明「页面 + allowedActions 驱动的按钮 + 真实点击 + 完成后重拉详情」这条链路；
业务规则、并发与越权由 pytest（test_inventory.py）和平台 Worker 正式任务证明。

为什么每个身份一个 context：RuoYi 的 token 在 localStorage，同一 context 换账号会残留旧会话，
表现为「按钮还在、点下去 403」——这正是要排除的页面缺陷。

为什么不用 env_service.acquire()：探针直接打 18092（后端）与 18090（前端）；
运行窗口由人工与 QA 协调，平台环境池租约与 pytest 不共享同一把锁，靠租约互斥反而会漏。

两条容易踩空的口径（都按后端实现，不为变绿改实现）：
  * drift 的语义是「基准之后台账真的被改了」。把实测位置填成 P8-PROBE-LOC-1 只写 actual_location，
    不算台账变动，所以 S05b 先由 clerk101 走一次 P7 位置纠错把台账改成 P8-PROBE-LEDGER，
    S06 自盘后才谈得上 location 漂移；清理时连位置纠错单一起收掉。
  * 衔接后续要 INVENTORY_DISCREPANCY_SUBMIT 能力，审批人没有 → S10b 断言「审批人看不到衔接按钮」，
    真正的衔接在 S10c 由 clerk101 做（申请人自批仍然必被拒，见 S09）。

用法：
    .venv\\Scripts\\python.exe scripts/verify/sut_a_redesign/probe_p8_ui.py
    ... --keep      保留夹具（默认按标识清理，并把 device 69 的位置与位置纠错单还原）

前置（不满足会直接报错，不会静默通过）：
    * 后端 18092 / 前端 18090 在跑，061/062 迁移已应用；
    * lab 2 有在册设备，且 device 69 处于在借（LOAN 占用 ACTIVE）——第 5 步要证明「在借不能记盘亏」；
    * .local/a-redesign-runtime.json 里有 clerk101 / lab_manager02 / appr101 / admin 四个别名。
"""

from __future__ import annotations

import json
import pathlib
import sys
import traceback
from datetime import datetime

PF = pathlib.Path(r"D:\GP-WebAutoTest")
sys.path.insert(0, str(PF))

import pymysql  # noqa: E402
import requests  # noqa: E402
from playwright.sync_api import Page, sync_playwright  # noqa: E402

from scripts.verify.sut_a_redesign.client import SutClient  # noqa: E402

FRONT = "http://127.0.0.1:18090"
RUN = "P8UI" + datetime.now().strftime("%H%M%S")
MARK = "AI_AUTO_TEST_AREDESIGN_P8_PROBE" + RUN
EVIDENCE = PF / ".local" / "aredesign" / "evidence"
EVIDENCE.mkdir(parents=True, exist_ok=True)
KEEP = "--keep" in sys.argv

LAB_ID = 2
PROBE_DEVICE_ID = 0  # 运行时按「lab 内当前在借设备」动态选（P12 重生演示数据后 id 会变）
LOC_1 = "P8-PROBE-LOC-1"
LOC_2 = "P8-PROBE-LOC-2"
LEDGER_LOC = "P8-PROBE-LEDGER"
BIZ_ACTIVE_TEXT = "不能直接认定盘亏"

client = SutClient()
runtime = client.runtime
results: list[dict] = []
errors: list[str] = []
state: dict[str, object] = {}
shots: list[str] = []


# ---------------------------------------------------------------- 基础设施


def record(name: str, ok: bool, detail: str = "") -> None:
    results.append({"step": name, "ok": ok, "detail": detail})
    print(("PASS " if ok else "FAIL ") + name + (f" | {detail}" if detail else ""))
    if not ok:
        errors.append(name)


def step(label: str, fn) -> bool:
    """每一步单独 try/except：失败记「步骤号 + 断言 + 实际」，后面的步骤继续跑完。"""
    try:
        detail = fn() or ""
        record(label, True, str(detail))
        return True
    except AssertionError as exc:
        record(label, False, str(exc))
        return False
    except Exception as exc:  # noqa: BLE001
        record(label, False, f"{type(exc).__name__}: {exc}")
        print(traceback.format_exc(limit=3))
        return False


def db(sql: str, params: tuple | list | None = None):
    cfg = runtime.db
    conn = pymysql.connect(host=cfg.host, port=cfg.port, user=cfg.user, password=cfg.password,
                           database=cfg.database, charset="utf8mb4", autocommit=True,
                           cursorclass=pymysql.cursors.DictCursor)
    try:
        with conn.cursor() as cur:
            cur.execute(sql, params or ())
            if cur.description:
                return list(cur.fetchall())
            return cur.rowcount
    finally:
        conn.close()


def scalar(sql: str, params: tuple | list | None = None):
    rows = db(sql, params)
    if not rows:
        return None
    return next(iter(rows[0].values()))


def api(alias: str, method: str, path: str, body=None, params=None):
    status, payload = client.api_as(alias, method, path, body, params=params)
    if status != 200 or not isinstance(payload, dict) or payload.get("code") != 200:
        raise AssertionError(f"{method} {path} 失败：HTTP {status} {str(payload)[:300]}")
    return payload.get("data")


def api_raw(alias: str, method: str, path: str, body=None):
    return client.api_as(alias, method, path, body)


def denied(status: int, payload) -> bool:
    """RuoYi 的 @PreAuthorize 拒绝是 HTTP 200 + body.code=403；业务异常是 HTTP 4xx + body.code=4xx。"""
    if status != 200:
        return True
    if isinstance(payload, dict):
        code = payload.get("code")
        return code is not None and int(code) != 200
    return True


def biz_error_code(payload) -> str | None:
    if isinstance(payload, dict):
        data = payload.get("data")
        if isinstance(data, dict):
            return data.get("errorCode")
    return None


def biz_msg(payload) -> str:
    return str(payload.get("msg")) if isinstance(payload, dict) and payload.get("msg") else ""


def shot(page: Page, name: str) -> str:
    path = EVIDENCE / f"p8ui-{RUN}-{name}.png"
    page.screenshot(path=str(path), full_page=False, animations="disabled")
    rel = str(path.relative_to(PF))
    shots.append(rel)
    return rel


# ---------------------------------------------------------------- 页面动作


def dismiss_overlay(page: Page) -> None:
    """初始账号的安全提示弹窗会挡住页面：能关就关，关不掉不算失败。"""
    try:
        if page.locator(".el-overlay-message-box").count():
            page.locator(".el-message-box__btns button:has-text('取消')").first.click(timeout=3000)
            page.wait_for_timeout(200)
    except Exception:  # noqa: BLE001
        pass


def login(page: Page, alias: str) -> None:
    username, password = runtime.creds(alias)
    page.goto(f"{FRONT}/login", wait_until="domcontentloaded", timeout=30000)
    if page.locator("input[placeholder='账号']").count():
        page.fill("input[placeholder='账号']", username)
        page.fill("input[placeholder='密码']", password)
        page.click("button:has-text('登 录')")
    page.wait_for_url("**/index", timeout=30000)
    page.wait_for_timeout(1200)
    dismiss_overlay(page)


def open_list(page: Page) -> None:
    page.goto(f"{FRONT}/asset/inventory?mine=true", wait_until="domcontentloaded", timeout=30000)
    page.wait_for_selector('[data-testid="inventory-list"]', timeout=30000)
    page.wait_for_timeout(1000)


def open_detail(page: Page, task_id: int) -> None:
    page.goto(f"{FRONT}/asset/inventory-detail/{task_id}", wait_until="domcontentloaded", timeout=30000)
    page.wait_for_selector('[data-testid="inventory-detail"]', timeout=30000)
    page.wait_for_timeout(1200)


def messages(page: Page) -> str:
    parts = []
    for selector in (".el-message__content", ".el-notification__content"):
        locator = page.locator(selector)
        for index in range(locator.count()):
            try:
                parts.append((locator.nth(index).inner_text() or "").strip())
            except Exception:  # noqa: BLE001
                continue
    return " / ".join([p for p in parts if p])


def pick_option(page: Page, testid: str, text: str) -> None:
    page.locator(f'[data-testid="{testid}"]').click()
    page.wait_for_timeout(300)
    item = page.locator(".el-select-dropdown__item:visible", has_text=text).first
    item.wait_for(state="visible", timeout=8000)
    item.click()
    page.wait_for_timeout(200)


def pick_user(page: Page, testid: str, user_id: int) -> str:
    """人员候选是 el-select(filterable + allow-create)：先按 userId 过滤真候选，
    过滤不到就直接键入数字回车（allow-create 建一个值为该数字的选项），两种情况都能落成 userId。"""
    box = page.locator(f'[data-testid="{testid}"]')
    box.click()
    page.wait_for_timeout(300)
    box.locator("input").first.fill(str(user_id))
    page.wait_for_timeout(500)
    page.keyboard.press("Enter")
    page.wait_for_timeout(300)
    return (box.inner_text() or "").strip()


def click_first(page: Page, selector: str, force: bool = False) -> None:
    locator = page.locator(selector).first
    locator.wait_for(state="visible", timeout=15000)
    try:
        locator.click(timeout=8000)
    except Exception:  # noqa: BLE001
        if not force:
            raise
        locator.click(force=True, timeout=8000)
    page.wait_for_timeout(300)


def detail_api(alias: str, task_id: int) -> dict:
    return api(alias, "GET", f"/asset/inventory/tasks/{task_id}")


def find_item(detail: dict, device_id: int | None = None) -> dict:
    device_id = device_id or PROBE_DEVICE_ID
    for item in detail.get("items") or []:
        if int(item.get("deviceId")) == int(device_id):
            return item
    raise AssertionError(f"盘点明细里找不到 device_id={device_id}")


def find_discrepancy_row(task_id: int, disc_type: str = "LOCATION") -> dict:
    rows = db("SELECT discrepancy_id FROM asset_inventory_discrepancy WHERE task_id=%s "
              "AND discrepancy_type=%s ORDER BY discrepancy_id DESC LIMIT 1", (task_id, disc_type))
    if not rows:
        raise AssertionError(f"任务 {task_id} 下没有 {disc_type} 差异")
    return db("SELECT * FROM asset_inventory_discrepancy WHERE discrepancy_id=%s",
              (int(rows[0]["discrepancy_id"]),))[0]


def task_status(task_id: int) -> str:
    return str(scalar("SELECT task_status FROM asset_inventory_task WHERE task_id=%s", (task_id,)) or "")


def disc_status(discrepancy_id: int) -> str:
    return str(scalar("SELECT status FROM asset_inventory_discrepancy WHERE discrepancy_id=%s",
                      (discrepancy_id,)) or "")


def task_id_by_name(name: str) -> int | None:
    rows = db("SELECT task_id FROM asset_inventory_task WHERE task_name=%s ORDER BY task_id DESC", (name,))
    return int(rows[0]["task_id"]) if rows else None


def focus_item_row(page: Page, item_id: int, asset_code: str) -> None:
    page.fill('[data-testid="inventory-item-keyword"]', asset_code)
    page.wait_for_timeout(700)
    page.locator(f'[data-testid="inventory-item-baseline-{item_id}"]').wait_for(state="visible", timeout=15000)


# ---------------------------------------------------------------- 主流程


def main() -> int:
    # 0) 前置：地址可达 + 夹具事实（读库，不改库）
    for url in (FRONT, runtime.base_url + "/captchaImage"):
        try:
            requests.get(url, timeout=8)
        except Exception as exc:  # noqa: BLE001
            raise SystemExit(f"服务不可达 {url}：{type(exc).__name__} {exc}")

    # 动态夹具：P12 重生演示数据后 device id 会变，硬编码 69 必然过期。
    # 第 5 步要证明「在借不能记盘亏」，所以选 lab 内当前有 ACTIVE LOAN 占用的设备。
    global PROBE_DEVICE_ID
    picked = db("SELECT d.device_id FROM asset_device d "
                "JOIN asset_device_occupancy o ON o.device_id = d.device_id "
                "WHERE d.lab_id=%s AND o.occupancy_status='ACTIVE' AND o.source_type='LOAN' "
                "AND o.release_seq=0 ORDER BY d.device_id LIMIT 1", (LAB_ID,))
    if not picked:
        raise SystemExit(f"lab {LAB_ID} 内没有在借设备，P8 夹具不满足（第 5 步需要）")
    PROBE_DEVICE_ID = int(picked[0]["device_id"])
    print(f"P8 夹具设备：device_id={PROBE_DEVICE_ID}（lab {LAB_ID}，在借占用 ACTIVE）")

    rows = db("SELECT device_id, asset_code, lab_id, location FROM asset_device WHERE device_id=%s",
              (PROBE_DEVICE_ID,))
    if not rows:
        raise SystemExit(f"device {PROBE_DEVICE_ID} 不存在，夹具不满足")
    device = rows[0]
    asset_code = str(device["asset_code"])
    if int(device["lab_id"]) != LAB_ID:
        raise SystemExit(f"device {PROBE_DEVICE_ID} 不在 lab {LAB_ID}（实际 {device['lab_id']}）")
    state["device"] = {"deviceId": PROBE_DEVICE_ID, "assetCode": asset_code,
                       "labId": int(device["lab_id"]), "originalLocation": device["location"]}

    active = db("SELECT source_type, source_id FROM asset_device_occupancy WHERE device_id=%s "
                "AND occupancy_status='ACTIVE' AND release_seq=0", (PROBE_DEVICE_ID,))
    state["device"]["activeOccupancy"] = active
    if not active:
        print("警告：device 69 当前没有 ACTIVE 占用，第 5 步「在借不能记盘亏」将无法成立")

    lab_name = str(scalar("SELECT lab_name FROM asset_lab WHERE lab_id=%s", (LAB_ID,)))
    checker_id = client.user_id(runtime.creds("lab_manager02")[0])
    verifier_id = client.user_id(runtime.creds("clerk101")[0])
    task_name = f"{MARK} 实验室{LAB_ID}盘点"
    same_name = f"{MARK} 同人复核任务"
    state.update({"labId": LAB_ID, "labName": lab_name, "checkerUserId": checker_id,
                  "verifierUserId": verifier_id, "taskName": task_name, "sameName": same_name})

    out = {"run": RUN, "mark": MARK, "db": runtime.db.database, "front": FRONT, "backend": runtime.base_url,
           "state": state, "steps": results, "shots": shots}

    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)

        def fresh_context(alias: str):
            context = browser.new_context(viewport={"width": 1600, "height": 950}, accept_downloads=True)
            page = context.new_page()
            page.set_default_timeout(20000)
            login(page, alias)
            return context, page

        clerk_context, clerk = fresh_context("clerk101")
        checker_context, checker = fresh_context("lab_manager02")
        approver_context, approver = fresh_context("appr101")
        admin_context, admin = fresh_context("admin")

        # 1) 列表渲染
        def s01() -> str:
            open_list(clerk)
            list_box = clerk.locator('[data-testid="inventory-list"]')
            tabs = clerk.locator('[data-testid="inventory-tabs"]').count()
            err = clerk.locator('[data-testid="inventory-error"]').count()
            row_count = clerk.locator('[data-testid^="inventory-row-"]').count()
            shot(clerk, "01-list")
            assert list_box.count() == 1 and tabs == 1, f"断言列表与页签渲染；实际 list={list_box.count()} tabs={tabs}"
            assert err == 0, "断言列表页没有接口错误提示；实际出现 inventory-error"
            return f"列表渲染 ok，可见任务行 {row_count}"

        step("S01 clerk101 打开 /asset/inventory 列表渲染", s01)

        # 2) 新建任务（lab 2 / checker=lab_manager02 / verifier=clerk101）
        def s02() -> str:
            open_list(clerk)
            click_first(clerk, '[data-testid="inventory-create"]')
            clerk.locator('[data-testid="inventory-create-form"]').wait_for(state="visible", timeout=15000)
            pick_option(clerk, "inventory-create-lab", lab_name)
            clerk.fill('[data-testid="inventory-create-name"]', task_name)
            pick_user(clerk, "inventory-create-checker", checker_id)
            pick_user(clerk, "inventory-create-verifier", verifier_id)
            shot(clerk, "02a-create-form")
            clerk.locator('[data-testid="inventory-create-submit"]').click()
            clerk.wait_for_timeout(2000)
            err = clerk.locator('[data-testid="inventory-create-error"]')
            if err.count() and err.first.is_visible():
                raise AssertionError("创建失败：" + err.first.inner_text().strip())
            tid = task_id_by_name(task_name)
            assert tid, f"断言新任务落库（task_name={task_name}）；实际库里查不到"
            state["taskId"] = tid
            open_list(clerk)
            row = clerk.locator(f'[data-testid="inventory-row-{tid}"]')
            row.wait_for(state="visible", timeout=15000)
            status_text = clerk.locator(f'[data-testid="inventory-status-{tid}"]').inner_text().strip()
            baseline_btn = row.locator('[data-testid="inventory-baseline"]').count()
            shot(clerk, "02b-created-draft")
            assert "草稿" in status_text, f"断言新行状态 DRAFT（草稿）；实际「{status_text}」"
            assert baseline_btn > 0, "断言行上出现「下达基准」（allowedActions 含 INVENTORY_BASELINE）；实际没有"
            return f"taskId={tid}，状态「{status_text}」，行内「下达基准」{baseline_btn} 个"

        step("S02 clerk101 新建任务（DRAFT + 行内下达基准）", s02)

        # 3) 同一人做 checker 与 verifier：前端拦住，且不能落库
        def s03() -> str:
            open_list(clerk)
            click_first(clerk, '[data-testid="inventory-create"]')
            clerk.locator('[data-testid="inventory-create-form"]').wait_for(state="visible", timeout=15000)
            pick_option(clerk, "inventory-create-lab", lab_name)
            clerk.fill('[data-testid="inventory-create-name"]', same_name)
            pick_user(clerk, "inventory-create-checker", checker_id)
            pick_user(clerk, "inventory-create-verifier", checker_id)
            clerk.locator('[data-testid="inventory-create-submit"]').click()
            clerk.wait_for_timeout(1500)
            alert = clerk.locator('[data-testid="inventory-create-error"]')
            shot(clerk, "03-same-person-blocked")
            assert alert.count() > 0, "断言同人时出现错误提示（前端拦截或后端 400 文案）；实际没有任何提示"
            text = alert.first.inner_text().strip()
            clerk.keyboard.press("Escape")
            clerk.wait_for_timeout(500)
            created = task_id_by_name(same_name)
            assert ("不同" in text) or ("同一" in text) or ("400" in text), \
                f"断言提示说明「不能同一个人」；实际「{text}」"
            assert not created, f"断言被拦后没有落库；实际 task_id={created}"
            return f"提示「{text}」；未落库"

        step("S03 同人 checker/verifier 被拦（不静默成功）", s03)

        # 4) 下达基准
        def s04() -> str:
            tid = int(state["taskId"])
            open_list(clerk)
            row = clerk.locator(f'[data-testid="inventory-row-{tid}"]')
            row.wait_for(state="visible", timeout=15000)
            row.locator('[data-testid="inventory-baseline"]').first.click()
            clerk.locator('[data-testid="inventory-baseline-form"]').wait_for(state="visible", timeout=15000)
            clerk.locator('[data-testid="inventory-baseline-submit"]').click()
            clerk.wait_for_timeout(2500)
            status_text = clerk.locator(f'[data-testid="inventory-status-{tid}"]').inner_text().strip()
            open_detail(clerk, tid)
            version_text = clerk.locator('[data-testid="inventory-baseline-version"]').inner_text().strip()
            frozen_text = clerk.locator('[data-testid="inventory-frozen-count"]').inner_text().strip()
            total_text = clerk.locator('[data-testid="inventory-total-count"]').inner_text().strip()
            shot(clerk, "04-baseline-locked")
            data = detail_api("clerk101", tid)
            api_frozen = int(data["task"].get("frozenCount") or 0)
            api_total = int(data["task"].get("totalCount") or 0)
            db_items = int(scalar("SELECT COUNT(*) FROM asset_inventory_item WHERE task_id=%s", (tid,)) or 0)
            state["totalCount"] = api_total
            assert "盘点中" in status_text, f"断言列表状态变 IN_PROGRESS（盘点中）；实际「{status_text}」"
            assert version_text == "1", f"断言 inventory-baseline-version=1；实际「{version_text}」"
            assert api_total > 0 and db_items == api_total, \
                f"断言明细行数=基准总行数；实际 items={db_items} api.totalCount={api_total}"
            assert frozen_text == str(api_frozen) == str(api_total), (
                f"断言冻结数=行数；实际页面 frozen「{frozen_text}」api.frozenCount={api_frozen} "
                f"total「{total_text}」")
            return f"baselineVersion=1，frozen={frozen_text}，items={db_items}"

        step("S04 clerk101 下达基准（IN_PROGRESS + 版本/冻结数）", s04)

        # 5) 实验室负责人对在借设备记 MISSING → 409（在借不能直接认定盘亏）
        def s05() -> str:
            tid = int(state["taskId"])
            item = find_item(detail_api("lab_manager02", tid))
            state["itemId"] = int(item["itemId"])
            open_detail(checker, tid)
            focus_item_row(checker, int(item["itemId"]), asset_code)
            click_first(checker, '[data-testid="inventory-item-table"] [data-testid="inventory-selfcheck"]', force=True)
            checker.locator('[data-testid="inventory-selfcheck-form"]').wait_for(state="visible", timeout=15000)
            checker.locator('[data-testid="inventory-selfcheck-status"] .el-radio:has-text("盘亏")').first.click()
            checker.fill('[data-testid="inventory-selfcheck-location"]', LOC_1)
            checker.locator('[data-testid="inventory-selfcheck-submit"]').click()
            checker.wait_for_timeout(2500)
            alert = checker.locator('[data-testid="inventory-selfcheck-error"]')
            inline = alert.first.inner_text().strip() if alert.count() and alert.first.is_visible() else ""
            toast = messages(checker)
            shot(checker, "05-business-active-409")
            assert inline or toast, "断言 409 文案可见（弹窗内提示或 toast）；实际没有任何提示"
            combined = inline + " " + toast
            assert BIZ_ACTIVE_TEXT in combined, f"断言文案含「{BIZ_ACTIVE_TEXT}」；实际「{combined[:300]}」"
            disc_count = int(scalar("SELECT COUNT(*) FROM asset_inventory_discrepancy WHERE task_id=%s",
                                    (tid,)) or 0)
            assert disc_count == 0, f"断言被拒时不产生差异；实际 {disc_count} 条"
            status_after = find_item(detail_api("clerk101", tid)).get("actualStatus")
            assert status_after in (None, ""), f"断言被拒时该行仍无自盘结果；实际 actualStatus={status_after}"
            return f"提示「{(inline or toast)[:120]}」"

        step("S05 lab_manager02 在借设备记盘亏被 409 拦住", s05)

        # 5b) 基准之后真的改一次台账位置（P7 位置纠错）——drift 的语义是「基准后台账变了」，
        #     实测位置写进 actual_location 不算台账变动，所以这里必须动台账才谈得上漂移。
        def s05b() -> str:
            tid = int(state["taskId"])
            original = (state.get("device") or {}).get("originalLocation")
            data = api("clerk101", "POST", "/asset/custody-changes/location-fix", {
                "deviceId": PROBE_DEVICE_ID,
                "toLocation": LEDGER_LOC,
                "reason": f"P8 probe 台账漂移 {MARK}",
                "idempotencyKey": f"{MARK}-ledger-loc",
            })
            now = scalar("SELECT location FROM asset_device WHERE device_id=%s", (PROBE_DEVICE_ID,))
            state["ledgerFix"] = {"changeId": data.get("changeId"), "changeCode": data.get("changeCode"),
                                  "from": data.get("fromLocation"), "to": data.get("toLocation")}
            assert now == LEDGER_LOC, f"断言台账位置已改为 {LEDGER_LOC}；实际「{now}」"
            assert data.get("fromLocation") == original, \
                f"断言纠错起点是基准时的原位置「{original}」；实际「{data.get('fromLocation')}」"
            base = detail_api("clerk101", tid)["items"]
            hit = [x for x in base if int(x.get("deviceId")) == PROBE_DEVICE_ID]
            current = (hit[0].get("current") or {}).get("location") if hit else None
            assert current == LEDGER_LOC, f"断言详情 current.location 随台账变化；实际「{current}」"
            return f"位置纠错单 {data.get('changeCode')}：{original} → {LEDGER_LOC}"

        step("S05b clerk101 台账位置纠错（制造基准后的真实漂移）", s05b)

        # 6) 同一行改 FOUND + 实测位置 P8-PROBE-LOC-1（台账已被改 → 出现 location 漂移）
        def s06() -> str:
            tid = int(state["taskId"])
            item_id = int(state["itemId"])
            original = (state.get("device") or {}).get("originalLocation")
            checker.locator('[data-testid="inventory-selfcheck-status"] .el-radio:has-text("在库")').first.click()
            checker.fill('[data-testid="inventory-selfcheck-location"]', LOC_1)
            checker.locator('[data-testid="inventory-selfcheck-submit"]').click()
            checker.wait_for_timeout(2500)
            err = checker.locator('[data-testid="inventory-selfcheck-error"]')
            if err.count() and err.first.is_visible():
                raise AssertionError("FOUND 自盘失败：" + err.first.inner_text().strip())
            actual_tag = checker.locator(f'[data-testid="inventory-item-actual-{item_id}"]').inner_text().strip()
            cell_text = checker.locator(f'[data-testid="inventory-item-actual-{item_id}"]').locator("xpath=..").inner_text()
            drift_tag = checker.locator(f'[data-testid="inventory-item-drift-{item_id}"]').inner_text().strip()
            shot(checker, "06-selfcheck-found")
            assert "在库" in actual_tag, f"断言行上实测状态 FOUND（在库）；实际「{actual_tag}」"
            assert LOC_1 in cell_text, f"断言行上显示实测位置 {LOC_1}；实际「{cell_text[:200]}」"

            item = find_item(detail_api("lab_manager02", tid))
            assert item.get("actualStatus") == "FOUND", f"断言库/接口 actualStatus=FOUND；实际 {item.get('actualStatus')}"
            drifted = bool(item.get("drifted"))
            drifts = item.get("drifts") or []
            fields = [d.get("field") for d in drifts]
            loc_drift = next((d for d in drifts if d.get("field") == "location"), None)
            expected_tag = "有漂移" if drifted else "无变化"
            state["drift"] = {"drifted": drifted, "fields": fields, "pageTag": drift_tag,
                              "location": loc_drift}
            # 页面标记必须等于后端 drifted：不允许前端自己编漂移
            assert drift_tag == expected_tag, \
                f"断言页面漂移标记与后端 drifted={drifted} 一致（期望「{expected_tag}」）；实际「{drift_tag}」"
            assert drifted and "location" in fields, (
                f"断言出现位置漂移；实际 drifted={drifted} fields={fields}。"
                f"（台账已在 S05b 由位置纠错改为 {LEDGER_LOC}，baseline 是 {original}）")
            assert loc_drift, "断言 drifts 里有 location 这一条"
            assert str(loc_drift.get("baselineValue")) == str(original) \
                and str(loc_drift.get("currentValue")) == LEDGER_LOC, (
                f"断言漂移记录 baselineValue={original} / currentValue={LEDGER_LOC}；"
                f"实际 {loc_drift.get('baselineValue')} / {loc_drift.get('currentValue')}")
            return (f"FOUND ok；实测位置={LOC_1}（只写 actual_location）；"
                    f"台账漂移={drift_tag}，location：{original} → {LEDGER_LOC}")

        step("S06 lab_manager02 自盘 FOUND（实测状态/位置 + 台账漂移）", s06)

        # 7) clerk101 复核提出差异 → LOCATION 差异
        def s07() -> str:
            tid = int(state["taskId"])
            item_id = int(state["itemId"])
            open_detail(clerk, tid)
            focus_item_row(clerk, item_id, asset_code)
            click_first(clerk, '[data-testid="inventory-item-table"] [data-testid="inventory-verify"]', force=True)
            clerk.locator('[data-testid="inventory-verify-form"]').wait_for(state="visible", timeout=15000)
            clerk.locator('[data-testid="inventory-verify-decision"] .el-radio:has-text("提出差异")').first.click()
            clerk.fill('[data-testid="inventory-verify-note"]', f"{MARK} 复核：位置与基准不符")
            clerk.locator('[data-testid="inventory-verify-submit"]').click()
            clerk.wait_for_timeout(2500)
            err = clerk.locator('[data-testid="inventory-verify-error"]')
            if err.count() and err.first.is_visible():
                raise AssertionError("复核提交失败：" + err.first.inner_text().strip())
            group = clerk.locator('[data-testid="inventory-discrepancy-group-OPEN"]')
            group.wait_for(state="visible", timeout=15000)
            group_text = group.inner_text()
            shot(clerk, "07-verify-discrepancy")
            disc = find_discrepancy_row(tid, "LOCATION")
            state["discrepancyId"] = int(disc["discrepancy_id"])
            assert "位置不符" in group_text, f"断言差异区出现 LOCATION 差异（位置不符）；实际「{group_text[:300]}」"
            assert group.locator('[data-testid="inventory-discrepancy-submit"]').count() > 0, \
                "断言差异行上「提交处置」可用（allowedActions 含 INVENTORY_DISCREPANCY_SUBMIT）"
            verify_status = find_item(detail_api("clerk101", tid)).get("verifyStatus")
            assert verify_status == "DISCREPANCY", f"断言明细行 verify_status=DISCREPANCY；实际 {verify_status}"
            assert disc_status(int(disc["discrepancy_id"])) == "OPEN", \
                f"断言差异状态 OPEN；实际 {disc_status(int(disc['discrepancy_id']))}"
            return f"discrepancyId={state['discrepancyId']}，类型 LOCATION，状态 OPEN"

        step("S07 clerk101 独立复核提出差异（LOCATION/OPEN）", s07)

        # 8) 提交处置：LOCATION_FIX + 依据
        def s08() -> str:
            disc_id = int(state["discrepancyId"])
            group = clerk.locator('[data-testid="inventory-discrepancy-group-OPEN"]')
            group.locator('[data-testid="inventory-discrepancy-submit"]').first.click()
            clerk.locator('[data-testid="inventory-discrepancy-submit-form"]').wait_for(state="visible", timeout=15000)
            pick_option(clerk, "inventory-discrepancy-resolution", "位置纠错")
            clerk.fill('[data-testid="inventory-discrepancy-basis"]', f"{MARK} 现场核对：位置与基准不符")
            clerk.locator('[data-testid="inventory-discrepancy-submit-confirm"]').click()
            clerk.wait_for_timeout(2500)
            err = clerk.locator('[data-testid="inventory-discrepancy-submit-error"]')
            if err.count() and err.first.is_visible():
                raise AssertionError("提交处置失败：" + err.first.inner_text().strip())
            in_review = clerk.locator('[data-testid="inventory-discrepancy-group-IN_REVIEW"]')
            in_review.wait_for(state="visible", timeout=15000)
            shot(clerk, "08-in-review")
            status = disc_status(disc_id)
            applicant_decide = in_review.locator('[data-testid="inventory-discrepancy-decide"]').count()
            assert status == "IN_REVIEW", f"断言差异状态 IN_REVIEW；实际 {status}"
            assert applicant_decide == 0, (
                f"断言申请人在 IN_REVIEW 上看不到审批按钮（职责分离第一层）；实际 {applicant_decide} 个")
            return "state=IN_REVIEW；申请人视角审批按钮 0 个（审批按钮由 appr101 在第 10 步验证）"

        step("S08 clerk101 提交差异处置（IN_REVIEW，申请人无审批按钮）", s08)

        # 9) 申请人自己批 → 必须被拒
        def s09() -> str:
            disc_id = int(state["discrepancyId"])
            data = api("clerk101", "GET", f"/asset/inventory/discrepancies/{disc_id}")
            version = int(data["version"])
            status, payload = api_raw("clerk101", "POST", f"/asset/inventory/discrepancies/{disc_id}/decide", {
                "decision": "APPROVE", "comment": f"{MARK} 自批尝试",
                "version": version, "idempotencyKey": f"{MARK}-self-approve-{disc_id}",
            })
            code = biz_error_code(payload)
            msg = biz_msg(payload)
            after = disc_status(disc_id)
            state["selfApproval"] = {"http": status, "code": code, "msg": msg, "statusAfter": after}
            assert denied(status, payload), f"断言申请人自批被拒；实际 HTTP {status} {str(payload)[:200]}"
            assert after == "IN_REVIEW", f"断言自批被拒后状态仍 IN_REVIEW；实际 {after}"
            return (f"被拒：HTTP {status} errorCode={code} msg={msg[:80]}；状态仍 {after}。"
                    f"注：clerk101 无 asset:inventory:approve，菜单层先 403；"
                    f"ASSET_SELF_APPROVAL 是服务层兜底（有 approve 权限的人做申请人时才走到）")

        step("S09 clerk101 自批被拒（403 且状态不变）", s09)

        # 10) appr101 审批通过；审批人不该看到「衔接后续」（后端已按 DISCREPANCY_SUBMIT 能力收口）
        def s10a() -> str:
            tid = int(state["taskId"])
            disc_id = int(state["discrepancyId"])
            open_detail(approver, tid)
            in_review = approver.locator('[data-testid="inventory-discrepancy-group-IN_REVIEW"]')
            in_review.wait_for(state="visible", timeout=15000)
            decide_btn = in_review.locator('[data-testid="inventory-discrepancy-decide"]')
            assert decide_btn.count() > 0, "断言审批人看到审批按钮（allowedActions 含 INVENTORY_DISCREPANCY_DECIDE）"
            decide_btn.first.click()
            approver.locator('[data-testid="inventory-discrepancy-decide-form"]').wait_for(state="visible", timeout=15000)
            approver.fill('[data-testid="inventory-discrepancy-comment"]', f"{MARK} 同意位置纠错")
            approver.locator('[data-testid="inventory-discrepancy-decide-confirm"]').click()
            approver.wait_for_timeout(2500)
            err = approver.locator('[data-testid="inventory-discrepancy-decide-error"]')
            if err.count() and err.first.is_visible():
                raise AssertionError("审批失败：" + err.first.inner_text().strip())
            approved = approver.locator('[data-testid="inventory-discrepancy-group-APPROVED"]')
            approved.wait_for(state="visible", timeout=15000)
            handling = approved.locator('[data-testid="inventory-discrepancy-handling"]').count()
            shot(approver, "10a-approved")
            assert disc_status(disc_id) == "APPROVED", f"断言状态 APPROVED；实际 {disc_status(disc_id)}"
            state["approverHandlingButtons"] = handling
            return f"state=APPROVED；审批人视角衔接按钮 {handling} 个"

        step("S10a appr101 审批通过（APPROVED）", s10a)

        def s10b() -> str:
            approved = approver.locator('[data-testid="inventory-discrepancy-group-APPROVED"]')
            approved.wait_for(state="visible", timeout=15000)
            handling = approved.locator('[data-testid="inventory-discrepancy-handling"]').count()
            shot(approver, "10b-approver-no-handling")
            assert handling == 0, (
                "断言审批人看不到「衔接后续」（apply-handling 要 INVENTORY_DISCREPANCY_SUBMIT，"
                f"审批人没有该能力，按钮不该出现）；实际 {handling} 个")
            return "APPROVED 组内审批人衔接按钮 0 个（能力收口生效）"

        step("S10b appr101 看不到衔接按钮（能力收口生效）", s10b)

        def s10c() -> str:
            disc_id = int(state["discrepancyId"])
            open_detail(clerk, int(state["taskId"]))
            approved = clerk.locator('[data-testid="inventory-discrepancy-group-APPROVED"]')
            approved.wait_for(state="visible", timeout=15000)
            handling_btn = approved.locator('[data-testid="inventory-discrepancy-handling"]')
            assert handling_btn.count() > 0, "断言申请人（有 DISCREPANCY_SUBMIT 能力）看得到「衔接后续」"
            handling_btn.first.click()
            clerk.locator('[data-testid="inventory-discrepancy-handling-form"]').wait_for(state="visible", timeout=15000)
            clerk.fill('[data-testid="inventory-handling-to-location"]', LOC_2)
            clerk.locator('[data-testid="inventory-discrepancy-handling-confirm"]').click()
            clerk.wait_for_timeout(2500)
            err = clerk.locator('[data-testid="inventory-discrepancy-handling-error"]')
            if err.count() and err.first.is_visible():
                raise AssertionError("衔接后续失败：" + err.first.inner_text().strip())
            group = clerk.locator('[data-testid="inventory-discrepancy-group-RESOLVING"]')
            group.wait_for(state="visible", timeout=15000)
            shot(clerk, "10c-resolving")
            ref = db("SELECT handling_ref_type, handling_ref_code FROM asset_inventory_discrepancy "
                     "WHERE discrepancy_id=%s", (disc_id,))[0]
            now = scalar("SELECT location FROM asset_device WHERE device_id=%s", (PROBE_DEVICE_ID,))
            # 衔接会落下第二张位置纠错单；它的 reason 是后端拼的「盘点差异：」+（可能为空的）备注，
            # 不一定含 MARK，所以把单据号记下来交给 cleanup 精确删除。
            state["handlingChangeCode"] = ref.get("handling_ref_code")
            assert disc_status(disc_id) == "RESOLVING", f"断言状态 RESOLVING；实际 {disc_status(disc_id)}"
            assert now == LOC_2, f"断言衔接位置纠错已改台账为 {LOC_2}；实际「{now}」"
            assert ref["handling_ref_type"], f"断言差异记录了后续单据类型；实际 {ref}"
            return f"state=RESOLVING；台账={now}；handlingRef={ref['handling_ref_type']}/{ref['handling_ref_code']}"

        step("S10c clerk101 衔接后续（toLocation=P8-PROBE-LOC-2）", s10c)

        # 11) 办结 + 台账落库
        def s11() -> str:
            tid = int(state["taskId"])
            disc_id = int(state["discrepancyId"])
            open_detail(clerk, tid)
            group = clerk.locator('[data-testid="inventory-discrepancy-group-RESOLVING"]')
            group.wait_for(state="visible", timeout=15000)
            group_text = group.inner_text()
            group.locator('[data-testid="inventory-discrepancy-resolve"]').first.click()
            clerk.locator('[data-testid="inventory-discrepancy-resolve-form"]').wait_for(state="visible", timeout=15000)
            clerk.fill('[data-testid="inventory-discrepancy-resolve-note"]', f"{MARK} 位置已按意见纠正，台账与实物一致")
            clerk.locator('[data-testid="inventory-discrepancy-resolve-confirm"]').click()
            clerk.wait_for_timeout(2500)
            err = clerk.locator('[data-testid="inventory-discrepancy-resolve-error"]')
            if err.count() and err.first.is_visible():
                raise AssertionError("办结失败：" + err.first.inner_text().strip())
            clerk.locator('[data-testid="inventory-discrepancy-group-RESOLVED"]').wait_for(state="visible", timeout=15000)
            shot(clerk, "11-resolved")
            row = db("SELECT location FROM asset_device WHERE device_id=%s", (PROBE_DEVICE_ID,))[0]
            status = disc_status(disc_id)
            ref = db("SELECT handling_ref_type, handling_ref_id, handling_ref_code "
                     "FROM asset_inventory_discrepancy WHERE discrepancy_id=%s", (disc_id,))[0]
            assert status == "RESOLVED", f"断言差异状态 RESOLVED；实际 {status}"
            assert row["location"] == LOC_2, f"断言台账位置已改为 {LOC_2}；实际「{row['location']}」"
            assert ref["handling_ref_type"], f"断言差异记录了后续单据类型；实际 {ref}"
            assert "位置纠错" in group_text or "LOCATION" in str(ref["handling_ref_type"]).upper(), \
                f"断言处理中分组显示了后续单据；实际「{group_text[:200]}」"
            return (f"RESOLVED；asset_device.location={row['location']}；"
                    f"handlingRef={ref['handling_ref_type']}/{ref['handling_ref_code']}")

        step("S11 clerk101 办结差异（RESOLVED + 台账位置已改）", s11)

        # 12) admin 只读 + 导出 200
        def s12a() -> str:
            tid = int(state["taskId"])
            admin.goto(f"{FRONT}/asset/inventory-detail/{tid}", wait_until="domcontentloaded", timeout=30000)
            admin.wait_for_selector('[data-testid="inventory-detail"]', timeout=30000)
            admin.wait_for_timeout(2000)
            action_buttons = 0
            for testid in ("inventory-baseline", "inventory-selfcheck-batch", "inventory-complete",
                           "inventory-cancel", "inventory-surplus", "inventory-discrepancy-submit",
                           "inventory-discrepancy-decide", "inventory-discrepancy-handling",
                           "inventory-discrepancy-resolve"):
                action_buttons += admin.locator(f'[data-testid="{testid}"]').count()
            no_action = admin.locator('[data-testid="inventory-no-action"]').count()
            alert = admin.locator('[data-testid="inventory-detail-error"]')
            alert_text = alert.first.inner_text().strip() if alert.count() else ""
            shot(admin, "12a-admin-readonly")
            status, payload = api_raw("admin", "GET", f"/asset/inventory/tasks/{tid}")
            assert action_buttons == 0, f"断言管理员没有任何业务动作按钮；实际 {action_buttons} 个"
            assert no_action > 0 or alert_text, "断言管理员看到「无待办」或拒绝文案；两者都没有"
            assert denied(status, payload), f"断言 admin 直连盘点详情被拒；实际 HTTP {status} {str(payload)[:160]}"
            return (f"动作按钮 0 个；no-action={no_action}；页面提示「{alert_text[:120]}」；"
                    f"admin 直连详情被拒：HTTP {status} {biz_msg(payload)[:80]}")

        step("S12a admin 详情只读（无业务动作 + 被拒有文案）", s12a)

        def s12b() -> str:
            tid = int(state["taskId"])
            open_detail(clerk, tid)
            clerk.wait_for_timeout(800)
            with clerk.expect_response(
                    lambda resp: "/asset/inventory/tasks/" in resp.url and "/export" in resp.url,
                    timeout=30000) as info:
                clerk.locator('[data-testid="inventory-export"]').first.click()
            response = info.value
            body = response.body()
            content_type = (response.headers or {}).get("content-type", "")
            shot(clerk, "12b-export")
            assert response.status == 200, f"断言导出 HTTP 200；实际 {response.status}"
            assert "csv" in content_type.lower(), f"断言 Content-Type 含 csv；实际「{content_type}」"
            assert len(body) > 0, "断言导出内容非空；实际 0 字节"
            head = body.decode("utf-8-sig", errors="replace").splitlines()[:1]
            return f"HTTP 200，{content_type}，{len(body)} 字节，首行「{(head[0] if head else '')[:70]}」"

        step("S12b clerk101 导出 CSV（HTTP 200 + 内容非空）", s12b)

        # 13) 终局库断言（页面之外看库）
        def s13() -> str:
            tid = int(state["taskId"])
            actions = [r["action"] for r in db("SELECT action FROM asset_inventory_event WHERE task_id=%s "
                                               "ORDER BY event_id", (tid,))]
            frozen = int(scalar("SELECT COUNT(*) FROM asset_device_restriction WHERE source_type='INVENTORY' "
                                "AND source_id=%s AND active_marker=0", (tid,)) or 0)
            total = int(state.get("totalCount") or 0)
            assert "BASELINE_LOCKED" in actions, f"断言时间线有 BASELINE_LOCKED；实际 {actions}"
            assert "SELF_CHECKED" in actions, f"断言时间线有 SELF_CHECKED；实际 {actions}"
            assert "LINE_VERIFIED" in actions, f"断言时间线有 LINE_VERIFIED；实际 {actions}"
            assert "DISCREPANCY_SUBMITTED" in actions, f"断言时间线有 DISCREPANCY_SUBMITTED；实际 {actions}"
            assert "DISCREPANCY_APPROVED" in actions, f"断言时间线有 DISCREPANCY_APPROVED；实际 {actions}"
            assert "DISCREPANCY_RESOLVED" in actions, f"断言时间线有 DISCREPANCY_RESOLVED；实际 {actions}"
            assert frozen == total, f"断言冻结仍在生效且等于基准行数 {total}；实际 {frozen}"
            return f"事件 {len(actions)} 条；生效冻结 {frozen}/{total}（任务仍 {task_status(tid)}）"

        step("S13 终局：事件时间线 + 冻结仍生效", s13)

        for context in (clerk_context, checker_context, approver_context, admin_context):
            try:
                context.close()
            except Exception:  # noqa: BLE001
                pass
        browser.close()

    out["summary"] = {"total": len(results), "pass": sum(1 for r in results if r["ok"]),
                      "fail": len(errors), "errors": errors}
    out["finishedAt"] = datetime.now().isoformat(timespec="seconds")
    evidence = EVIDENCE / f"{RUN}-probe.json"
    evidence.write_text(json.dumps(out, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    print(f"证据：{evidence}")
    print(f"汇总：{out['summary']['pass']}/{out['summary']['total']} 步 PASS，失败 {len(errors)}")
    if errors:
        print("失败步骤：")
        for name in errors:
            hit = next((r for r in results if r["step"] == name), None)
            print(f"  - {name} :: {str((hit or {}).get('detail', ''))[:400]}")

    if not KEEP:
        cleanup(state.get("taskId"), state.get("discrepancyId"))
    return 0 if not errors else 1


# ---------------------------------------------------------------- 清理


def cleanup(task_id, discrepancy_id) -> None:
    """先走产品自己的取消（释放冻结），再按标识删自己造的数据，最后把 device 69 的位置还原。"""
    mark_rows = db("SELECT task_id, task_name FROM asset_inventory_task WHERE task_name LIKE %s",
                   ("AI_AUTO_TEST_AREDESIGN_P8_PROBE%",))
    own = [r for r in mark_rows if str(r["task_name"]).startswith("AI_AUTO_TEST_AREDESIGN_P8_PROBE")]
    ids = sorted({int(r["task_id"]) for r in own} | ({int(task_id)} if task_id else set()))
    print(f"清理：按标识命中任务 {ids}")

    for tid in ids:
        status = task_status(tid)
        if status in ("DRAFT", "IN_PROGRESS"):
            try:
                version = int(scalar("SELECT version FROM asset_inventory_task WHERE task_id=%s", (tid,)) or 0)
                api("clerk101", "POST", f"/asset/inventory/tasks/{tid}/cancel",
                    {"reason": f"{MARK} 探针清理", "version": version,
                     "idempotencyKey": f"{MARK}-cleanup-cancel-{tid}"})
                print(f"  任务 {tid} 已按产品路径取消（冻结释放）")
            except Exception as exc:  # noqa: BLE001
                print(f"  取消任务 {tid} 未成功（继续按库删）：{type(exc).__name__} {exc}")

    if ids:
        holders = ",".join(["%s"] * len(ids))
        db(f"DELETE FROM asset_inventory_evidence WHERE task_id IN ({holders})", ids)
        db(f"DELETE FROM asset_inventory_event WHERE task_id IN ({holders})", ids)
        db(f"DELETE FROM asset_inventory_item_drift WHERE task_id IN ({holders})", ids)
        db(f"DELETE FROM asset_inventory_pending_loss WHERE task_id IN ({holders})", ids)
        db(f"DELETE FROM asset_inventory_discrepancy WHERE task_id IN ({holders})", ids)
        db(f"DELETE FROM asset_inventory_item WHERE task_id IN ({holders})", ids)
        db(f"DELETE FROM asset_device_restriction WHERE source_type='INVENTORY' AND source_id IN ({holders})", ids)
        db(f"DELETE FROM asset_inventory_task WHERE task_id IN ({holders})", ids)

    # 探针造的 P7 位置纠错单也要收掉：S05b 的「台账漂移」和 S10c 的「衔接后续」都会落 LOC 单 +
    # 一条 asset_device_custody(source_type=LOCATION_FIX)，留着等于给 device 69 塞了无人认领的交接历史。
    # 口径不同：S05b 的 reason 带 MARK；S10c 那张是后端拼的「盘点差异：」+ 备注（备注为空时完全不含 MARK），
    # 所以除了 reason 反查，还要并上本次运行亲眼拿到的 changeCode（state.ledgerFix / state.handlingChangeCode）。
    codes = {r["change_code"] for r in db(
        "SELECT change_code FROM asset_custody_change WHERE device_id=%s AND change_type='LOCATION_FIX' "
        "AND (reason LIKE %s OR reason LIKE %s)",
        (PROBE_DEVICE_ID, f"%{MARK}%", "%P8 probe 台账漂移%"))}
    for key in ("ledgerFix", "handlingChangeCode"):
        value = state.get(key)
        code = value.get("changeCode") if isinstance(value, dict) else value
        if code:
            codes.add(str(code))
    codes = sorted(c for c in codes if c)
    if codes:
        holders = ",".join(["%s"] * len(codes))
        db(f"DELETE FROM asset_device_custody WHERE device_id=%s AND source_code IN ({holders})",
           [PROBE_DEVICE_ID, *codes])
        db(f"DELETE FROM asset_custody_change WHERE change_code IN ({holders}) AND device_id=%s "
           f"AND change_type='LOCATION_FIX'", [*codes, PROBE_DEVICE_ID])
        print(f"  位置纠错单已删除 {codes}")

    # 位置还原：只在当前值仍是我们写进去的那两个值时改回原值，避免覆盖他人在此期间的合法修改
    original = (state.get("device") or {}).get("originalLocation")
    if original is not None:
        changed = db("UPDATE asset_device SET location=%s WHERE device_id=%s AND location IN (%s,%s)",
                     (original, PROBE_DEVICE_ID, LEDGER_LOC, LOC_2))
        print(f"  位置还原：{'已写回原值' if changed else '当前值不是探针写入值，未改动'}")

    left_tasks = int(scalar("SELECT COUNT(*) FROM asset_inventory_task WHERE task_name LIKE %s",
                            ("AI_AUTO_TEST_AREDESIGN_P8_PROBE%",)) or 0)
    orphans = int(scalar("SELECT COUNT(*) FROM asset_inventory_item WHERE task_id NOT IN "
                         "(SELECT task_id FROM asset_inventory_task)") or 0)
    now_location = scalar("SELECT location FROM asset_device WHERE device_id=%s", (PROBE_DEVICE_ID,))
    print(f"清理完成：剩余探针任务 {left_tasks}，孤儿明细 {orphans}，device {PROBE_DEVICE_ID} 位置「{now_location}」")
    if left_tasks != 0:
        errors.append("cleanup:task")
    if original is not None and now_location != original:
        errors.append("cleanup:location")


if __name__ == "__main__":
    try:
        sys.exit(main())
    except SystemExit:
        raise
    except Exception:
        # 探针异常也要尽量收掉带标识的夹具，否则下一次会看到脏任务
        if not KEEP:
            try:
                cleanup(state.get("taskId"), state.get("discrepancyId"))
            except Exception:  # noqa: BLE001
                traceback.print_exc()
        raise
