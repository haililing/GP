# -*- coding: utf-8 -*-
"""P6 真浏览器取证：维修工单在 5 个真实身份下能不能按 allowedActions 点通一条链。

与 Worker 证据分开记：这里证明「页面 + allowedActions 驱动的按钮 + 真实点击 + 弹窗提交」对得上；
业务规则、并发、限制来源隔离由 pytest（`test_maintenance.py` 12 条）与平台 Worker 正式用例证明。

为什么每个身份独立 context：RuoYi 的 token 在 localStorage，同一 context 换账号等于没换，
会把「非指派人看不到执行按钮」误判成缺陷。

用法：
    .venv\\Scripts\\python.exe scripts/verify/sut_a_redesign/probe_p6_ui.py
    ... --keep      保留夹具（默认跑完按标识清理）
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
RUN = "P6UI" + datetime.now().strftime("%H%M%S")
MARK = "AI_AUTO_TEST_AREDESIGN_P6UI" + secrets.token_hex(3).upper()
EVIDENCE = PF / ".local" / "aredesign" / "evidence"
EVIDENCE.mkdir(parents=True, exist_ok=True)

client = SutClient()
runtime = client.runtime
results: list[dict] = []
errors: list[str] = []
KEEP = "--keep" in sys.argv


state: dict[str, object] = {"device_id": None, "order_id": None, "asset_code": None}
# 账号口令：已知岗位从 .local 运行时配置读；夹具技师在运行期创建（口令只在内存里）
CREDS: dict[str, tuple[str, str]] = {}
TECH_ALIAS = "technician02"
TECH_NICK = ""  # 运行期从库里取显示名（候选下拉按显示名匹配）


def _safe(text) -> str:
    """控制台是 GBK：详情里可能带页面文本（® / 全角符号），打印前降级，不能因为日志崩掉取证。"""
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


def uid(alias: str) -> int:
    return int(client.user_id(runtime.creds(alias)[0]))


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


def creds_of(alias: str) -> tuple[str, str]:
    if alias in CREDS:
        return CREDS[alias]
    return runtime.creds(alias)


def open_as(browser, alias: str):
    ctx = browser.new_context(viewport={"width": 1680, "height": 1000})
    page = ctx.new_page()
    page.on("pageerror", lambda exc: errors.append(f"{alias}: {str(exc)[:200]}"))
    page.goto(f"{FRONT}/index", wait_until="networkidle")
    if page.locator("input[placeholder='账号']").count():
        username, password = creds_of(alias)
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


def wait_loading(page) -> None:
    try:
        page.wait_for_selector(".el-loading-mask", state="detached", timeout=12_000)
    except Exception:  # noqa: BLE001
        pass


def dialog(page):
    """等待动作对话框出现再返回（行内动作是先 GET 详情再弹窗，不能点完立刻操作）。"""
    try:
        page.wait_for_selector(".el-dialog:visible", timeout=15000)
        page.wait_for_timeout(600)
    except Exception:  # noqa: BLE001
        pass
    return page.locator(".el-dialog:visible").first


def click_text(page, text: str, timeout: int = 8000) -> bool:
    loc = page.locator(f"button:has-text('{text}')").first
    try:
        loc.wait_for(state="visible", timeout=timeout)
        loc.click()
        return True
    except Exception:  # noqa: BLE001
        return False


LAST_MISS = {"rows": 0, "buttons": [], "hint": ""}


def click_row_action(page, asset_code: str, text: str) -> bool:
    """在包含夹具资产编码的行里点动作按钮；失败时把「看到几行 / 行内有哪些按钮」记进 LAST_MISS。"""
    global LAST_MISS
    try:
        page.wait_for_selector(f".el-table__row:has-text('{asset_code}')", timeout=15000)
    except Exception:  # noqa: BLE001
        LAST_MISS = {"rows": page.locator(".el-table__row").count(), "buttons": [],
                     "hint": page.locator("body").inner_text()[:200]}
        return False
    row = page.locator(".el-table__row", has_text=asset_code).first
    btn = row.locator(f"button:has-text('{text}')").first
    if btn.count() == 0:
        LAST_MISS = {"rows": page.locator(".el-table__row").count(),
                     "buttons": row.locator("button").all_inner_texts()[:12], "hint": ""}
        return False
    btn.click()
    page.wait_for_timeout(600)
    try:
        page.wait_for_selector(".el-dialog:visible", timeout=12000)
        page.wait_for_timeout(500)
    except Exception:  # noqa: BLE001
        pass
    return True


def open_detail(page, asset_code: str) -> bool:
    row = page.locator(".el-table__row", has_text=asset_code).first
    if row.count() == 0:
        return False
    row.locator("button:has-text('详情')").first.click()
    page.wait_for_timeout(1500)
    return True


def fill_field(scope, label: str, value: str) -> bool:
    """按标签填值：优先 textarea，其次普通 input；**绝不去点单选/复选**（点 inner span 会被拦）。"""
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


def fill_textarea(page, scope, value: str) -> bool:
    """兜底：直接把弹窗里第一个 textarea 填上（意见/说明这类标签可能叫「验收意见」或「意见」）。"""
    box = scope.locator("textarea:visible").first
    if box.count() == 0:
        return False
    box.click()
    box.fill(str(value))
    return True


def pick_option(page, scope, label: str, option_text: str) -> bool:
    """按标签选值：兼容单选组（维修方式/处理结论/验收结论）、下拉（指派维修人）与开关。

    标签对不上时退化到「整弹窗里找同文案的单选」——页面把结论写成「处理结论」「验收结论」都行。
    """
    item = scope.locator(f".el-form-item:has-text('{label}')").first
    if item.count() == 0:
        radio = scope.locator(f".el-radio:has-text('{option_text}')").first
        if radio.count():
            radio.click()
            page.wait_for_timeout(300)
            return True
        item = scope
    radio = item.locator(f".el-radio:has-text('{option_text}')").first
    if radio.count():
        radio.click()
        page.wait_for_timeout(300)
        return True
    toggle = item.locator(".el-switch").first
    if toggle.count() and option_text in ("是", "开", "交回"):
        if "is-checked" not in (toggle.get_attribute("class") or ""):
            toggle.click()
            page.wait_for_timeout(250)
        return True
    select = item.locator(".el-select__wrapper, .el-select").first
    if select.count() == 0:
        return False
    select.click()
    page.wait_for_timeout(500)
    option = page.locator(f".el-select-dropdown:visible .el-select-dropdown__item:has-text('{option_text}')").first
    if option.count() == 0:
        keyword_box = item.locator("input:visible").first
        keyword_box.click()
        keyword_box.type(option_text, delay=40)
        page.wait_for_timeout(1000)
        option = page.locator(".el-select-dropdown:visible .el-select-dropdown__item:visible").first
        if option.count() == 0:
            return False
    option.click()
    page.wait_for_timeout(400)
    return True


pick_select = pick_option


def submit_dialog(page) -> bool:
    """弹窗提交：优先点 footer 的主按钮（各动作按钮文案不同：提交报修/开始维修/提交维修完成/确定…）。"""
    dlg = dialog(page)
    primary = dlg.locator(".el-dialog__footer button.el-button--primary").first
    if primary.count() == 0:
        primary = dlg.locator("button.el-button--primary").first
    if primary.count():
        primary.click()
        page.wait_for_timeout(1800)
        return True
    for text in ("提交报修", "开始维修", "提交维修完成", "确定", "确 定", "提交", "保存"):
        btn = dlg.locator(f"button:has-text('{text}')").first
        if btn.count():
            btn.click()
            page.wait_for_timeout(1800)
            return True
    return False


def toast_text(page) -> str:
    try:
        return " | ".join(t.strip() for t in page.locator(".el-message").all_inner_texts() if t.strip())
    except Exception:  # noqa: BLE001
        return ""


# --------------------------------------------------------------------------- 夹具

def create_device() -> dict:
    code = f"{MARK}_D01"
    ok_data("schclerk", "POST", "/asset/device/legacy-intake", {
        "assetCode": code,
        "deviceName": f"{code} P6 页面取证设备",
        "categoryId": 1,
        "labId": 1,
        "departmentId": 103,
        "location": "AI-P6-PROBE",
        "purchasePrice": 1000.00,
        "statusReason": "IN_STOCK",
        "sourceNote": f"{code} P6 取证历史卡片",
        "remark": f"{MARK} P6 页面取证，可整批清理",
    })
    row = client.db_read("SELECT device_id FROM asset_device WHERE asset_code=%s", (code,))[0]
    device_id = int(row["device_id"])
    ok_data("lab_manager01", "POST", f"/asset/availability/{device_id}/open-scope",
            {"openScope": "UNIVERSITY", "note": f"{MARK} 取证口径"})
    state["device_id"] = device_id
    state["asset_code"] = code
    return {"device_id": device_id, "asset_code": code}


def cleanup() -> dict:
    counts: dict[str, int] = {}
    did = state.get("device_id")
    if not did:
        return counts
    # 只删本次 MARK 的行：同库并发时 Worker 恢复后 AUTO_INCREMENT 会回到同一位置，
    # 别的用例可能拿到同一个 device_id（真发生过：把平台用例的夹具一起删了）。
    owner = client.db_read("SELECT asset_code FROM asset_device WHERE device_id=%s", (did,))
    if not owner:
        counts["aborted"] = 1
        print(f"cleanup aborted: device {did} 已不存在（很可能整库被恢复过），不删任何行")
        return counts
    if not str(owner[0]["asset_code"]).startswith(MARK):
        counts["aborted"] = 1
        print(f"cleanup aborted: device {did} 属于 {owner[0]['asset_code']}，不是本次夹具")
        return counts
    oid = state.get("order_id")
    if oid:
        counts["task_review"] = client.db_exec(
            "DELETE FROM asset_maintenance_task_review WHERE task_id IN "
            "(SELECT task_id FROM asset_maintenance_task WHERE device_id=%s)", (did,))
        counts["task"] = client.db_exec("DELETE FROM asset_maintenance_task WHERE device_id=%s", (did,))
        counts["budget"] = client.db_exec(
            "DELETE FROM asset_maintenance_budget_version WHERE order_id=%s", (oid,))
        counts["record"] = client.db_exec("DELETE FROM asset_maintenance_record WHERE order_id=%s", (oid,))
    counts["execution"] = client.db_exec("DELETE FROM asset_maintenance_execution WHERE device_id=%s", (did,))
    counts["order"] = client.db_exec("DELETE FROM asset_maintenance_order WHERE device_id=%s", (did,))
    counts["plan"] = client.db_exec("DELETE FROM asset_maintenance_plan WHERE device_id=%s", (did,))
    counts["cal_record"] = client.db_exec("DELETE FROM asset_calibration_record WHERE device_id=%s", (did,))
    counts["cal_plan"] = client.db_exec("DELETE FROM asset_calibration_plan WHERE device_id=%s", (did,))
    counts["restriction"] = client.db_exec("DELETE FROM asset_device_restriction WHERE device_id=%s", (did,))
    counts["occupancy"] = client.db_exec("DELETE FROM asset_device_occupancy WHERE device_id=%s", (did,))
    counts["device"] = client.db_exec("DELETE FROM asset_device WHERE device_id=%s", (did,))
    tech_id = state.get("tech_user_id")
    if tech_id:
        counts["user_role"] = client.db_exec("DELETE FROM sys_user_role WHERE user_id=%s", (tech_id,))
        counts["user"] = client.db_exec("DELETE FROM sys_user WHERE user_id=%s", (tech_id,))
    counts["remaining"] = int(client.db_scalar(
        "SELECT COUNT(*) FROM asset_device WHERE asset_code LIKE %s", (MARK + "%",)) or 0)
    counts["remaining_tech"] = int(client.db_scalar(
        "SELECT COUNT(*) FROM sys_user WHERE user_name=%s",
        (state.get("tech_username") or "-",)) or 0)
    return counts


def env_a_free() -> bool:
    """探针直接写 env_a：只有它空闲时才跑。

    不走环境池的 acquire()：池子按 id 挑第一个 FREE，探针会拿到 env_b/env_variant，
    那两个环境的后端没起，健康检查必然失败并把它们置 BROKEN（踩过一次，已修）。
    """
    try:
        from platform_app.factory import create_app
        from platform_app.models import Environment

        app = create_app()
        with app.app_context():
            env = Environment.query.filter_by(code="env_a").first()
            return env is not None and str(env.status).upper() == "FREE"
    except Exception as exc:  # noqa: BLE001
        print(f"env check failed: {exc}")
        return False


def main() -> int:
    global TECH_NICK
    if not env_a_free():
        print("env_a 正被 Worker 租用：探针直接写库，两边会互相扒库，等空了再跑")
        return 2
    TECH_NICK = str(client.db_scalar(
        "SELECT nick_name FROM sys_user WHERE user_name=%s", (creds_of(TECH_ALIAS)[0],)) or "")
    device = create_device()
    code = device["asset_code"]
    print(f"fixture device {device['device_id']} / {code}")

    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)

        # ---------------- 1. 学生报修 ----------------
        ctx, page = open_as(browser, "student01")
        goto(page, "/maintenance/order")
        record("学生能打开维修工单页（有报修入口）", "报修登记" in page.locator("body").inner_text(), page.url)
        opened = click_text(page, "报修登记")
        record("点开报修对话框", opened)
        if opened:
            dlg = dialog(page)
            picked = pick_select(page, dlg, "报修设备", code)
            record("报修设备候选用可报修口径能搜到夹具设备", picked, f"keyword={code}")
            fill_field(dlg, "故障描述", f"{MARK} 页面取证：设备无法开机，屏幕无显示")
            fill_field(dlg, "联系方式", "内线 8899")
            submitted = submit_dialog(page)
            wait_loading(page)
            body_text = page.locator("body").inner_text()
            record("页面提交报修成功", submitted and ("报修" in body_text or "提交" in body_text),
                   toast_text(page))
        rows = client.db_read(
            "SELECT order_id, maintenance_status FROM asset_maintenance_order WHERE device_id=%s "
            "ORDER BY order_id DESC LIMIT 1", (device["device_id"],))
        order_ok = bool(rows) and rows[0]["maintenance_status"] == "PENDING"
        if rows:
            state["order_id"] = int(rows[0]["order_id"])
        record("报修落库且状态 PENDING", order_ok, str(rows))
        ctx.close()

        # ---------------- 2. 负责人初诊 ----------------
        ctx, page = open_as(browser, "lab_manager01")
        goto(page, "/maintenance/order")
        wait_loading(page)
        has_triage = click_row_action(page, code, "受理初诊")
        record("负责人行内出现「受理初诊」（allowedActions 驱动）", has_triage)
        if has_triage:
            dlg = dialog(page)
            pick_option(page, dlg, "维修方式", "内部")
            fill_field(dlg, "初诊结论", "初诊：电源模块损坏，需更换")
            fill_field(dlg, "预计费用", "5000")
            pick_option(page, dlg, "指派维修人", TECH_NICK)
            submit_dialog(page)
            page.wait_for_timeout(800)
        rows = client.db_read("SELECT maintenance_status, budget_status, assigned_user_id "
                              "FROM asset_maintenance_order WHERE device_id=%s ORDER BY order_id DESC LIMIT 1",
                             (device["device_id"],))
        record("初诊后进入费用审批（WAIT_BUDGET）",
               bool(rows) and rows[0]["maintenance_status"] == "WAIT_BUDGET"
               and rows[0]["budget_status"] == "WAIT_APPROVAL", str(rows))
        record("初诊时已指派维修人", bool(rows) and int(rows[0]["assigned_user_id"] or 0) == uid(TECH_ALIAS),
               str(rows))
        ctx.close()

        # ---------------- 3. 学院审批费用 ----------------
        ctx, page = open_as(browser, "appr101")
        goto(page, "/maintenance/order")
        wait_loading(page)
        has_budget = click_row_action(page, code, "费用审批")
        record("学院审批人行内出现「费用审批」", has_budget)
        if has_budget:
            dlg = dialog(page)
            pick_select(page, dlg, "结论", "APPROVE")
            fill_field(dlg, "意见", "费用合理，同意")
            submit_dialog(page)
            page.wait_for_timeout(800)
        rows = client.db_read("SELECT maintenance_status, budget_status FROM asset_maintenance_order "
                              "WHERE device_id=%s ORDER BY order_id DESC LIMIT 1", (device["device_id"],))
        record("费用批准后进入 ASSIGNED",
               bool(rows) and rows[0]["budget_status"] == "APPROVED"
               and rows[0]["maintenance_status"] == "ASSIGNED", str(rows))
        ctx.close()

        # ---------------- 4. 非指派人看不到执行按钮 ----------------
        ctx, page = open_as(browser, "technician02")
        goto(page, "/maintenance/order")
        wait_loading(page)
        _body2 = page.locator("body").inner_text()  # 只为人眼核对，断言用接口数据
        # 判据以服务端 allowedActions 为准；页面按钮只作为二次观察（列表分页会带出别的行，用它当硬失败会误报）
        _, body01 = api("technician01", "GET", "/asset/maintenance/orders",
                        params={"pageNum": 1, "pageSize": 20})
        rows01 = body01.get("rows") or []
        leaked = [r for r in rows01
                  if int(r.get('orderId') or 0) == int(state['order_id'])
                  and 'START' in (r.get('allowedActions') or [])]
        page_btn = page.locator('.el-table__row', has_text=code).first.locator(
            "button:has-text('开始维修')").count() > 0
        record("非指派人（technician01）拿不到 START（服务端 allowedActions）", not leaked,
               f"page_button={page_btn} rows={len(rows01)}")
        ctx.close()

        # ---------------- 5. 指派人执行 ----------------
        ctx, page = open_as(browser, TECH_ALIAS)
        goto(page, "/maintenance/order")
        wait_loading(page)
        started = click_row_action(page, code, "开始维修")
        record("指派人行内出现「开始维修」并点击", started, json.dumps(LAST_MISS, ensure_ascii=False))
        if started:
            dlg = dialog(page)
            # 现场维修：不勾「交回维修」，避免与借用冲突（P6 规则允许 FAULT 设备现场维修）
            submit_dialog(page)
            page.wait_for_timeout(900)
        rows = client.db_read("SELECT maintenance_status FROM asset_maintenance_order "
                              "WHERE device_id=%s ORDER BY order_id DESC LIMIT 1", (device["device_id"],))
        record("开始维修后状态 IN_PROGRESS",
               bool(rows) and rows[0]["maintenance_status"] == "IN_PROGRESS", str(rows))

        completed = click_row_action(page, code, "提交完成")
        record("指派人行内出现「提交完成」并点击", completed)
        if completed:
            dlg = dialog(page)
            pick_option(page, dlg, "处理结论", "已修复")
            fill_field(dlg, "维修措施", "更换电源模块并复位")
            fill_field(dlg, "更换配件", "电源模块 x1")
            fill_field(dlg, "工时", "2")
            fill_field(dlg, "实际费用", "5000")
            fill_field(dlg, "证据说明", f"{MARK} 现场更换电源模块并拍照留档")
            submit_dialog(page)
            page.wait_for_timeout(900)
        rows = client.db_read("SELECT maintenance_status, acceptance_round FROM asset_maintenance_order "
                              "WHERE device_id=%s ORDER BY order_id DESC LIMIT 1", (device["device_id"],))
        record("提交完成进入 WAIT_ACCEPTANCE",
               bool(rows) and rows[0]["maintenance_status"] == "WAIT_ACCEPTANCE", str(rows))
        ctx.close()

        # ---------------- 6. 独立验收：退回 → 返工 → 通过 ----------------
        ctx, page = open_as(browser, "lab_manager01")
        goto(page, "/maintenance/order")
        wait_loading(page)
        rework = click_row_action(page, code, "验收")
        record("验收人行内出现「验收」并点击", rework)
        if rework:
            dlg = dialog(page)
            pick_select(page, dlg, "结论", "REWORK")
            fill_textarea(page, dlg, "更换件型号不符，退回返工")
            submit_dialog(page)
            page.wait_for_timeout(900)
        rows = client.db_read("SELECT maintenance_status, rework_count FROM asset_maintenance_order "
                              "WHERE device_id=%s ORDER BY order_id DESC LIMIT 1", (device["device_id"],))
        record("验收退回后 REWORK 且返工计数=1",
               bool(rows) and rows[0]["maintenance_status"] == "REWORK" and int(rows[0]["rework_count"]) == 1,
               str(rows))
        ctx.close()

        ctx, page = open_as(browser, TECH_ALIAS)
        goto(page, "/maintenance/order")
        wait_loading(page)
        restart = click_row_action(page, code, "开始维修")
        record("返工后行内出现「开始维修」", restart, json.dumps(LAST_MISS, ensure_ascii=False))
        if restart:
            submit_dialog(page)
            page.wait_for_timeout(800)
        resubmit = click_row_action(page, code, "提交完成")
        record("返工后行内出现「提交完成」", resubmit, json.dumps(LAST_MISS, ensure_ascii=False))
        if resubmit:
            dlg = dialog(page)
            pick_option(page, dlg, "处理结论", "已修复")
            fill_field(dlg, "维修措施", "按型号重新更换电源模块")
            fill_field(dlg, "更换配件", "电源模块 x1（正确型号）")
            fill_field(dlg, "工时", "3")
            fill_field(dlg, "实际费用", "5000")
            fill_field(dlg, "证据说明", f"{MARK} 返工后复测正常")
            submit_dialog(page)
            page.wait_for_timeout(900)
        rows = client.db_read("SELECT maintenance_status FROM asset_maintenance_order "
                              "WHERE device_id=%s ORDER BY order_id DESC LIMIT 1", (device["device_id"],))
        record("返工后再次提交进入 WAIT_ACCEPTANCE",
               bool(rows) and rows[0]["maintenance_status"] == "WAIT_ACCEPTANCE", str(rows))
        ctx.close()

        ctx, page = open_as(browser, "lab_manager01")
        goto(page, "/maintenance/order")
        wait_loading(page)
        accept = click_row_action(page, code, "验收")
        if accept:
            dlg = dialog(page)
            pick_select(page, dlg, "结论", "PASS")
            fill_textarea(page, dlg, "复验通过")
            submit_dialog(page)
            page.wait_for_timeout(1000)
        rows = client.db_read("SELECT maintenance_status, acceptance_round, acceptance_by_user_id "
                              "FROM asset_maintenance_order WHERE device_id=%s ORDER BY order_id DESC LIMIT 1",
                             (device["device_id"],))
        restriction = client.db_read(
            "SELECT COUNT(*) AS n FROM asset_device_restriction WHERE device_id=%s AND active_marker=0",
            (device["device_id"],))
        device_row = client.db_read("SELECT service_status FROM asset_device WHERE device_id=%s",
                                    (device["device_id"],))
        record("独立验收通过：COMPLETED + 第 2 轮 + 验收人=负责人",
               bool(rows) and rows[0]["maintenance_status"] == "COMPLETED"
               and int(rows[0]["acceptance_round"]) == 2
               and int(rows[0]["acceptance_by_user_id"] or 0) == uid("lab_manager01"), str(rows))
        record("验收通过后本次维修限制解除且设备回到 READY",
               int(restriction[0]["n"]) == 0 and device_row[0]["service_status"] == "READY",
               f"restrictions={restriction} device={device_row}")
        record("页面无 JS 异常", not errors, "; ".join(errors[:3]))
        ctx.close()
        browser.close()

    ok = sum(1 for r in results if r["ok"])
    payload = {
        "runKey": RUN,
        "mark": MARK,
        "deviceId": state.get("device_id"),
        "orderId": state.get("order_id"),
        "assetCode": state.get("asset_code"),
        "passed": ok,
        "total": len(results),
        "results": results,
        "pageErrors": errors,
    }
    out = EVIDENCE / f"{RUN}-probe.json"
    out.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n{ok}/{len(results)} PASS -> {out}")
    return 0 if ok == len(results) else 1


if __name__ == "__main__":
    code = 1
    try:
        code = main()
    finally:
        if not KEEP and state.get("device_id"):
            counts = cleanup()
            print("cleanup:", counts)
        else:
            print("keep fixtures:", state)

    sys.exit(code)
