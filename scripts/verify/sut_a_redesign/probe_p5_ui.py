# -*- coding: utf-8 -*-
"""P5 真浏览器取证：预约 / 借还 / 使用 页面在 4 个真实身份下能不能点通一条链。

与 Worker 证据分开记：这里证明「页面 + allowedActions 驱动的按钮 + 真实点击」对得上，
业务规则与并发由 pytest（`test_usage_loan.py`）和平台 Worker 正式用例证明。

每个身份用**独立 browser context**（RuoYi 的 token 在 localStorage，同 context 换账号
等于没换，会把「负责人看不到审批按钮」误判成缺陷）。

用法：
    .venv\\Scripts\\python.exe scripts/verify/sut_a_redesign/probe_p5_ui.py
    ... --keep            保留夹具设备（默认跑完按标识清理）
"""
from __future__ import annotations

import json
import pathlib
import secrets
import sys
import traceback
from datetime import datetime, timedelta

PF = pathlib.Path(r"D:\GP-WebAutoTest")
sys.path.insert(0, str(PF))

from playwright.sync_api import sync_playwright  # noqa: E402

from scripts.verify.sut_a_redesign.client import SutClient  # noqa: E402

FRONT = "http://127.0.0.1:18090"
RUN = "P5UI" + datetime.now().strftime("%H%M%S")
MARK = "AI_AUTO_TEST_AREDESIGN_P5UI" + secrets.token_hex(3).upper()
EVIDENCE = PF / ".local" / "aredesign" / "evidence"
EVIDENCE.mkdir(parents=True, exist_ok=True)

client = SutClient()
runtime = client.runtime
results: list[dict] = []
errors: list[str] = []
KEEP = "--keep" in sys.argv
device_id: int | None = None
reservation_id: int | None = None
loan_id: int | None = None


def record(name: str, ok: bool, detail: str = "") -> None:
    results.append({"step": name, "ok": bool(ok), "detail": detail})
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + detail) if detail else ""))


def body_of(alias: str, method: str, path: str, payload=None, params=None):
    status, body = client.api_as(alias, method, path, payload, params=params)
    return status, body


def data_of(alias: str, path: str, params=None):
    status, body = body_of(alias, "GET", path, params=params)
    if status == 200 and isinstance(body, dict) and body.get("code") == 200:
        return body.get("data")
    return None


def uid(alias: str) -> int:
    return int(client.user_id(runtime.creds(alias)[0]))


def open_as(browser, alias: str):
    ctx = browser.new_context(viewport={"width": 1600, "height": 1000})
    page = ctx.new_page()
    page.on("pageerror", lambda exc: errors.append(f"{alias}: {str(exc)[:200]}"))
    username, password = runtime.creds(alias)
    page.goto(f"{FRONT}/index", wait_until="networkidle")
    if page.locator("input[placeholder='账号']").count():
        page.fill("input[placeholder='账号']", username)
        page.fill("input[placeholder='密码']", password)
        page.click("button:has-text('登 录')")
    page.wait_for_url("**/index", timeout=25_000)
    page.wait_for_timeout(1200)
    dismiss_overlay(page)
    return ctx, page


def dismiss_overlay(page) -> None:
    """RuoYi 的「安全提示 / 初始密码」modal 会异步弹出并压住整页，点掉它（不点确定）。"""
    try:
        overlay = page.locator(".el-overlay-message-box")
        for _ in range(6):
            if overlay.count() == 0 or not overlay.first.is_visible():
                return
            page.locator(".el-message-box__btns button:has-text('取消')").first.click(timeout=3000)
            page.wait_for_timeout(300)
    except Exception:  # noqa: BLE001 - 没有弹窗/点不到都继续
        pass


def goto(page, path: str, wait: int = 2400) -> None:
    page.goto(FRONT + path, wait_until="domcontentloaded")
    page.wait_for_timeout(wait)
    dismiss_overlay(page)


def wait_loading(page) -> None:
    try:
        page.wait_for_selector(".el-loading-mask", state="detached", timeout=12_000)
    except Exception:  # noqa: BLE001 - 没有遮罩就是已经加载完
        pass


def click(page, selector: str, timeout: int = 8000) -> bool:
    try:
        locator = page.locator(selector).first
        locator.wait_for(state="visible", timeout=timeout)
        locator.click()
        page.wait_for_timeout(900)
        return True
    except Exception:  # noqa: BLE001
        return False


def wait_for(page, selector: str, timeout: int = 15_000) -> bool:
    """SPA 路由切换要等元素出现；固定 sleep 会把「刚跳过去」误判成「页面没渲染」。"""
    try:
        page.wait_for_selector(selector, timeout=timeout)
        page.wait_for_timeout(700)
        return True
    except Exception:  # noqa: BLE001
        return page.locator(selector).count() > 0


def shot(page, name: str) -> str:
    path = EVIDENCE / f"{RUN}-{name}.png"
    try:
        page.screenshot(path=str(path), full_page=True)
    except Exception:  # noqa: BLE001
        return ""
    return str(path)


def ts(value: datetime) -> str:
    return value.strftime("%Y-%m-%d %H:%M:%S")


# --------------------------------------------------------------- 夹具（走真实受控入口）
def prepare_fixture() -> dict:
    code = f"{MARK}_D01"
    status, body = client.api_as("schclerk", "POST", "/asset/device/legacy-intake", {
        "assetCode": code,
        "deviceName": f"{code} P5 页面取证设备",
        "categoryId": 1,
        "labId": 1,
        "departmentId": 103,
        "location": "AI-P5-UI",
        "purchasePrice": 1000.00,
        "statusReason": "IN_STOCK",
        "sourceNote": f"{code} P5 浏览器取证夹具",
        "remark": f"{MARK} P5 浏览器取证夹具，可整批清理",
    })
    if status != 200 or body.get("code") != 200:
        raise SystemExit(f"夹具设备建档失败：HTTP {status} {body}")
    row = client.db_read("SELECT device_id FROM asset_device WHERE asset_code=%s", (code,))[0]
    dev = {"device_id": int(row["device_id"]), "asset_code": code}
    status, body = client.api_as("lab_manager01", "POST",
                                 f"/asset/availability/{dev['device_id']}/open-scope",
                                 {"openScope": "UNIVERSITY", "note": f"{MARK} 取证口径"})
    if status != 200 or body.get("code") != 200:
        raise SystemExit(f"设置开放范围失败：HTTP {status} {body}")
    return dev


def cleanup_fixture() -> dict:
    """按标识清理：先取 id 再逐表删（不在 DELETE 里套子查询 —— MySQL 1093 不允许）。"""
    if KEEP or device_id is None:
        return {}
    loan_ids = [r["loan_id"] for r in client.db_read(
        "SELECT loan_id FROM asset_loan WHERE device_id=%s", (device_id,))]
    resv_ids = [r["reservation_id"] for r in client.db_read(
        "SELECT reservation_id FROM asset_device_reservation WHERE device_id=%s", (device_id,))]
    usage_ids = [r["usage_id"] for r in client.db_read(
        "SELECT usage_id FROM asset_usage_record WHERE device_id=%s", (device_id,))]
    counts: dict[str, int] = {}

    def del_in(table: str, column: str, ids: list[int]) -> int:
        if not ids:
            return 0
        holders = ",".join(["%s"] * len(ids))
        return client.db_exec(f"DELETE FROM {table} WHERE {column} IN ({holders})", ids)

    def del_events(biz_type: str, ids: list[int]) -> int:
        if not ids:
            return 0
        holders = ",".join(["%s"] * len(ids))
        return client.db_exec(
            f"DELETE FROM asset_use_event WHERE biz_type=%s AND biz_id IN ({holders})",
            [biz_type, *ids])

    counts["event_loan"] = del_events("LOAN", loan_ids)
    counts["event_resv"] = del_events("RESERVATION", resv_ids)
    counts["event_usage"] = del_events("USAGE", usage_ids)
    counts["extension"] = del_in("asset_loan_extension", "loan_id", loan_ids)
    counts["inspection"] = del_in("asset_loan_return_inspection", "loan_id", loan_ids)
    counts["handover"] = del_in("asset_loan_handover", "loan_id", loan_ids)
    counts["loan"] = del_in("asset_loan", "loan_id", loan_ids)
    counts["reservation"] = del_in("asset_device_reservation", "reservation_id", resv_ids)
    counts["usage"] = del_in("asset_usage_record", "usage_id", usage_ids)
    counts["occupancy"] = del_in("asset_device_occupancy", "device_id", [device_id])
    counts["access_grant"] = del_in("asset_device_access_grant", "device_id", [device_id])
    counts["device"] = del_in("asset_device", "device_id", [device_id])
    counts["remaining_device"] = int(client.db_scalar(
        "SELECT COUNT(*) FROM asset_device WHERE device_id=%s", (device_id,)) or 0)
    counts["remaining_occupancy"] = int(client.db_scalar(
        "SELECT COUNT(*) FROM asset_device_occupancy WHERE device_id=%s", (device_id,)) or 0)
    return counts


def step(name: str, fn) -> None:
    """单步失败不炸整轮：记录原始异常，继续走完剩下的步骤。"""
    try:
        fn()
    except Exception as exc:  # noqa: BLE001
        record(name, False, f"{type(exc).__name__}: {exc}"[:400])
        traceback.print_exc(limit=2)


# --------------------------------------------------------------- 主流程
fixture = prepare_fixture()
device_id = fixture["device_id"]
print(f"夹具设备 device_id={device_id} asset_code={fixture['asset_code']} mark={MARK}")

now = datetime.now().replace(microsecond=0)
resv_start = now + timedelta(hours=2)
resv_end = now + timedelta(hours=4)
borrow_at = now + timedelta(days=1)
due_at = now + timedelta(days=2)

# 用接口把单据造出来（页面负责「看得到 + 点得动」，不靠页面填复杂表单造假数据）
status, body = client.api_as("student01", "POST", "/asset/reservations", {
    "deviceId": device_id, "purpose": f"{MARK} 页面取证预约",
    "startTime": ts(resv_start), "endTime": ts(resv_end),
    "idempotencyKey": f"{MARK}-resv",
})
if status != 200 or body.get("code") != 200:
    raise SystemExit(f"夹具预约创建失败：HTTP {status} {body}")
reservation_id = int(body["data"]["reservationId"])

status, body = client.api_as("student01", "POST", "/asset/loans", {
    "deviceId": device_id, "purpose": f"{MARK} 页面取证借用",
    "borrowTime": ts(borrow_at), "expectedReturnTime": ts(due_at),
    "idempotencyKey": f"{MARK}-loan",
})
if status != 200 or body.get("code") != 200:
    raise SystemExit(f"夹具借用创建失败：HTTP {status} {body}")
loan_id = int(body["data"]["loanId"])
reservation_code = client.db_scalar(
    "SELECT reservation_code FROM asset_device_reservation WHERE reservation_id=%s", (reservation_id,))
loan_code = client.db_scalar("SELECT loan_code FROM asset_loan WHERE loan_id=%s", (loan_id,))
print(f"预约 {reservation_code} / 借用 {loan_code}")

with sync_playwright() as pw:
    browser = pw.chromium.launch(headless=True)

    # ---------------- 1) 学生：预约页 + 本单可见 + 下一步责任人 ---------------- #
    ctx, page = open_as(browser, "student01")
    goto(page, "/asset/reservations")
    wait_loading(page)
    record("学生能打开预约列表", page.locator("[data-testid='resv-list-table']").count() > 0, page.url)
    record("预约页有「新建预约」入口", page.locator("[data-testid='resv-create']").count() > 0)
    record("预约页有「可预约设备」入口", page.locator("[data-testid='resv-open-available']").count() > 0)
    row_text = page.inner_text("body")
    record("学生列表能看到自己的预约单号", str(reservation_code) in row_text)
    record("学生列表显示下一步责任人（待实验室负责人审批）",
           page.locator("[data-testid='resv-next-owner']").count() > 0,
           (page.locator("[data-testid='resv-next-owner']").first.inner_text()
            if page.locator("[data-testid='resv-next-owner']").count() else ""))
    record("学生看不到「审批」按钮（无审批能力）",
           page.locator("[data-testid='resv-row-approve']").count() == 0)
    shot(page, "01-student-reservation")
    goto(page, f"/asset/reservation-detail/{reservation_id}")
    wait_loading(page)
    record("预约详情页渲染", page.locator("[data-testid='resv-detail-page']").count() > 0, page.url)
    record("预约详情显示状态与步进",
           page.locator("[data-testid='resv-detail-status']").count() > 0
           and page.locator("[data-testid='resv-detail-step']").count() > 0)
    body = page.inner_text("body")
    record("预约详情有占用与操作历史", ("占用" in body) and ("时间线" in body or "操作历史" in body), page.url)
    shot(page, "02-student-reservation-detail")
    ctx.close()

    # ---------------- 2) 实验室负责人：列表点「审批」→ 真写成功 ---------------- #
    ctx, page = open_as(browser, "lab_manager01")
    goto(page, "/asset/reservations")
    wait_loading(page)
    got = click(page, f"[data-testid='resv-list-table'] tr:has-text('{reservation_code}') [data-testid='resv-row-approve']")
    record("负责人列表有「审批」按钮且可点", got)
    if got:
        ok_dialog = page.locator("[data-testid='resv-cmd-form']").count() > 0
        record("审批对话框打开", ok_dialog)
        if ok_dialog:
            try:
                page.locator("[data-testid='resv-cmd-comment'] textarea, textarea[data-testid='resv-cmd-comment']").first.fill("P5 页面取证：同意")
            except Exception:  # noqa: BLE001 - 有的实现是 el-input 直接带 testid
                pass
            submitted = click(page, "[data-testid='resv-cmd-submit']")
            record("审批对话框提交按钮可点", submitted)
            page.wait_for_timeout(1600)
    status = data_of("student01", f"/asset/reservations/{reservation_id}")
    record("审批真实生效（服务端状态 APPROVED）",
           bool(status) and status.get("status") == "APPROVED",
           f"status={status.get('status') if status else 'N/A'}")
    shot(page, "03-manager-reservation-approve")
    ctx.close()

    # ---------------- 3) 实验室负责人：借用审批 ---------------- #
    ctx, page = open_as(browser, "lab_manager01")
    goto(page, "/asset/loan")
    wait_loading(page)
    record("借用列表渲染", page.locator("[data-testid='loan-list-table']").count() > 0, page.url)
    record("负责人看得到「审批」按钮", page.locator("[data-testid='loan-row-approve']").count() > 0)
    got = click(page, f"[data-testid='loan-list-table'] tr:has-text('{loan_code}') [data-testid='loan-row-approve']")
    record("负责人点开借用审批对话框", got and page.locator("[data-testid='loan-decision-form']").count() > 0)
    if page.locator("[data-testid='loan-decision-submit']").count():
        click(page, "[data-testid='loan-decision-submit']")
        page.wait_for_timeout(1600)
    detail = data_of("student01", f"/asset/loans/{loan_id}")
    record("借用审批真实生效（APPROVED）",
           bool(detail) and detail.get("status") == "APPROVED",
           f"status={detail.get('status') if detail else 'N/A'}")
    shot(page, "04-manager-loan-approve")
    ctx.close()

    # ---------------- 4) 学院资产员：经办交出 ---------------- #
    ctx, page = open_as(browser, "clerk101")
    goto(page, "/asset/loan")
    wait_loading(page)
    record("资产员看得到「经办交出」按钮",
           page.locator("[data-testid='loan-row-handover']").count() > 0)
    got = click(page, f"[data-testid='loan-list-table'] tr:has-text('{loan_code}') [data-testid='loan-row-handover']")
    record("点「经办交出」跳转到交出页", got, page.url)
    on_handover = wait_for(page, "[data-testid='loan-handover-page']")
    dismiss_overlay(page)
    record("交出页渲染", on_handover, page.url)
    if on_handover:
        if page.locator("[data-testid='loan-handover-submit']").count() == 0:
            click(page, "[data-testid='loan-handover-open']")
            page.wait_for_timeout(900)
        try:
            page.locator("[data-testid='loan-handover-accessories'] textarea, textarea[data-testid='loan-handover-accessories']").first.fill("配件齐全（P5 取证）")
        except Exception:  # noqa: BLE001
            pass
        click(page, "[data-testid='loan-handover-submit']")
        page.wait_for_timeout(1800)
    detail = data_of("student01", f"/asset/loans/{loan_id}")
    record("交出真实生效（HANDOVER_PENDING）",
           bool(detail) and detail.get("status") == "HANDOVER_PENDING",
           f"status={detail.get('status') if detail else 'N/A'}")
    shot(page, "05-clerk-handover")
    ctx.close()

    # ---------------- 5) 学生：本人确认收到 ---------------- #
    ctx, page = open_as(browser, "student01")
    goto(page, "/asset/loan")
    wait_loading(page)
    record("学生看得到「确认收到」按钮（被指定领取人）",
           page.locator("[data-testid='loan-row-receive']").count() > 0)
    got = click(page, f"[data-testid='loan-list-table'] tr:has-text('{loan_code}') [data-testid='loan-row-receive']")
    record("学生点开确认收到对话框", got and page.locator("[data-testid='loan-receive-form']").count() > 0)
    if page.locator("[data-testid='loan-receive-submit']").count():
        click(page, "[data-testid='loan-receive-submit']")
        page.wait_for_timeout(1600)
    detail = data_of("student01", f"/asset/loans/{loan_id}")
    record("领取确认真实生效（BORROWED）",
           bool(detail) and detail.get("status") == "BORROWED",
           f"status={detail.get('status') if detail else 'N/A'}")
    shot(page, "06-student-receive")
    goto(page, f"/asset/loan-detail/{loan_id}")
    wait_loading(page)
    record("借用详情渲染", page.locator("[data-testid='loan-detail-page']").count() > 0, page.url)
    record("借用详情显示双人确认进度（4 步）",
           page.locator("[data-testid='loan-detail-steps']").count() > 0)
    record("借用详情显示占用与时间线",
           page.locator("[data-testid='loan-detail-occupancy-card']").count() > 0
           and page.locator("[data-testid='loan-detail-timeline-card']").count() > 0)
    shot(page, "07-student-loan-detail")
    ctx.close()

    # ---------------- 6) 学生：申请归还 ---------------- #
    ctx, page = open_as(browser, "student01")
    goto(page, "/asset/loan")
    wait_loading(page)
    got = click(page, f"[data-testid='loan-list-table'] tr:has-text('{loan_code}') [data-testid='loan-row-return-request']")
    record("学生点「申请归还」进入归还页", got, page.url)
    on_page = wait_for(page, "[data-testid='loan-return-request-page']")
    dismiss_overlay(page)
    record("归还申请页渲染", on_page, page.url)
    if on_page:
        if page.locator("[data-testid='loan-return-request-submit']").count() == 0:
            click(page, "[data-testid='loan-return-request-open']")
            page.wait_for_timeout(900)
        try:
            page.locator("[data-testid='loan-return-request-note'] textarea, textarea[data-testid='loan-return-request-note']").first.fill("用完归还（P5 取证）")
        except Exception:  # noqa: BLE001
            pass
        click(page, "[data-testid='loan-return-request-submit']")
        page.wait_for_timeout(1800)
    detail = data_of("student01", f"/asset/loans/{loan_id}")
    record("归还申请真实生效（RETURN_PENDING，占用不释放）",
           bool(detail) and detail.get("status") == "RETURN_PENDING",
           f"status={detail.get('status') if detail else 'N/A'}")
    active = int(client.db_scalar(
        "SELECT COUNT(*) FROM asset_device_occupancy WHERE device_id=%s "
        "AND source_type='LOAN' AND occupancy_status='ACTIVE' AND release_seq=0", (device_id,)) or 0)
    record("归还申请尚未释放实物占用", active == 1, f"ACTIVE 占用 {active}")
    shot(page, "08-student-return-request")
    ctx.close()

    # ---------------- 7) 实验室负责人：归还核验 PASS ---------------- #
    ctx, page = open_as(browser, "lab_manager01")
    goto(page, "/asset/loan")
    wait_loading(page)
    got = click(page, f"[data-testid='loan-list-table'] tr:has-text('{loan_code}') [data-testid='loan-row-return-receive']")
    record("负责人点「归还核验」进入核验页", got, page.url)
    on_page = wait_for(page, "[data-testid='loan-return-receive-page']")
    dismiss_overlay(page)
    record("归还核验页渲染", on_page, page.url)
    if on_page:
        if page.locator("[data-testid='loan-return-receive-submit']").count() == 0:
            click(page, "[data-testid='loan-return-receive-open']")
            page.wait_for_timeout(900)
        # 必填项要先填：只点提交会被前端校验拦住，状态会停在 RETURN_PENDING
        for testid, value in (("loan-return-receive-accessories", "配件齐全（P5 取证）"),
                              ("loan-return-receive-condition", "外观完好（P5 取证）")):
            try:
                page.locator(f"textarea[data-testid='{testid}'], [data-testid='{testid}'] textarea").first.fill(value)
            except Exception:  # noqa: BLE001
                try:
                    page.locator(f"[data-testid='{testid}'] input").first.fill(value)
                except Exception:  # noqa: BLE001
                    pass
        click(page, "[data-testid='loan-return-receive-physical']")
        page.wait_for_timeout(300)
        click(page, "[data-testid='loan-return-receive-submit']")
        page.wait_for_timeout(2000)
        err = page.locator("[data-testid='loan-return-receive-form-error'], [data-testid='loan-return-receive-error']")
        if err.count():
            record("归还核验表单报错", False, err.first.inner_text()[:200])
    detail = data_of("student01", f"/asset/loans/{loan_id}")
    record("归还核验真实生效（RETURNED）",
           bool(detail) and detail.get("status") == "RETURNED",
           f"status={detail.get('status') if detail else 'N/A'}")
    row = client.db_read(
        "SELECT loan_status, handover_by_user_id, recipient_user_id, return_receiver_user_id, "
        "receive_time, actual_return_time FROM asset_loan WHERE loan_id=%s", (loan_id,))[0]
    record("库内双人确认三方落对",
           int(row["handover_by_user_id"] or 0) == uid("clerk101")
           and int(row["recipient_user_id"] or 0) == uid("student01")
           and int(row["return_receiver_user_id"] or 0) == uid("lab_manager01"),
           json.dumps(row, ensure_ascii=False, default=str))
    released = client.db_read(
        "SELECT occupancy_status, release_seq FROM asset_device_occupancy "
        "WHERE device_id=%s AND source_type='LOAN' AND source_id=%s", (device_id, loan_id))
    record("归还后实物占用已释放",
           bool(released) and released[0]["occupancy_status"] == "RELEASED"
           and int(released[0]["release_seq"]) > 0, json.dumps(released, default=str))
    dev = client.db_read("SELECT service_status, device_status FROM asset_device WHERE device_id=%s",
                         (device_id,))[0]
    record("设备回到 READY", dev["service_status"] == "READY", json.dumps(dev, default=str))
    shot(page, "09-manager-return-receive")
    ctx.close()

    # ---------------- 8) 使用记录页 ---------------- #
    ctx, page = open_as(browser, "student01")
    goto(page, "/asset/usage")
    wait_loading(page)
    record("使用记录页渲染", page.locator("[data-testid='usage-list-table']").count() > 0, page.url)
    record("使用记录页有「开始使用」入口", page.locator("[data-testid='usage-start']").count() > 0)
    shot(page, "10-usage-list")
    ctx.close()

    # ---------------- 9) admin：没有业务按钮 ---------------- #
    ctx, page = open_as(browser, "admin")
    goto(page, "/asset/loan")
    wait_loading(page)
    business_buttons = 0
    for selector in ("loan-row-approve", "loan-row-handover", "loan-row-receive",
                     "loan-row-return-receive", "loan-row-return-request", "loan-row-extend"):
        business_buttons += page.locator(f"[data-testid='{selector}']").count()
    record("admin 在借用列表看不到任何业务动作按钮", business_buttons == 0,
           f"命中 {business_buttons} 个")
    shot(page, "11-admin-loan-list")
    ctx.close()

    browser.close()

relevant = [e for e in errors if any(k in e for k in
                                    ("reservation", "loan", "usage", "accessGrant", "AxiosError"))]
record("P5 页面无未捕获前端异常", not relevant, "；".join(relevant[:3]))

cleanup = cleanup_fixture()
out = EVIDENCE / f"{RUN}-probe.json"
out.write_text(json.dumps({
    "run": RUN,
    "mark": MARK,
    "deviceId": device_id,
    "deviceCode": fixture["asset_code"],
    "reservationId": reservation_id,
    "reservationCode": reservation_code,
    "loanId": loan_id,
    "loanCode": loan_code,
    "results": results,
    "pageErrors": errors[:20],
    "cleanup": cleanup,
}, ensure_ascii=False, indent=2, default=str), encoding="utf-8")

failed = [r for r in results if not r["ok"]]
print(f"\n{len(results) - len(failed)}/{len(results)} 步通过；证据 {out}")
for item in failed:
    print(f"  FAIL {item['step']} :: {item['detail']}")
sys.exit(1 if failed else 0)
