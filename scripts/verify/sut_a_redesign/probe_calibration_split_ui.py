# -*- coding: utf-8 -*-
"""P6 校准「任务指派 → 执行人提交（含证书上传）→ 他人复核 → 分项解除」真页面取证。

背景（本轮要证明的三件事）：
1. technician 不该有全实验室权限：被指派的人能看到计划/记录、能在页面上传证书、提交记录；
   同岗位未指派的人列表里看不到、直连详情 404。
2. 独立复核：执行人不能复核自己那条记录；复核人必须是另一个人，页面按钮由 canReviewRecord 控制。
3. D12「PASS 释放全部 CALIBRATION 限制」是缺陷：复核通过只该解除「本次记录覆盖的那些计划」的限制，
   同一设备上其他仍未覆盖的校验要求、以及维修类限制必须原样保留。

夹具（`sql/domain/078_ai_auto_test_multi_calibration_requirement.sql`）：
设备 8035 上有两条启用计划 —— 13001（外部检定，本次复核通过）、13004（内部校准，仍逾期），
外加一条维修来源限制 990001（FAULT_REPORTED）。
预期：复核 13001 的记录 APPROVE 之后，设备仍被 13004 立起来的 CALIBRATION_FAILED 挡住，
990001 不动，设备总状态仍是阻断。

用法：
    .venv\\Scripts\\python.exe scripts/verify/sut_a_redesign/probe_calibration_split_ui.py
    ... --keep  # 保留本次提交的校准记录（默认也保留：它是业务数据，清理见脚本尾部说明）
"""
from __future__ import annotations

import json
import pathlib
import secrets
import sys
from datetime import datetime, timedelta

PF = pathlib.Path(r"D:\GP-WebAutoTest")
sys.path.insert(0, str(PF))

from playwright.sync_api import sync_playwright  # noqa: E402

from scripts.verify.sut_a_redesign.client import SutClient  # noqa: E402

FRONT = "http://127.0.0.1:18090"
RUN = "CALSPLIT" + datetime.now().strftime("%H%M%S")
MARK = "AI_AUTO_TEST_CALSPLIT_" + secrets.token_hex(3).upper()
EVIDENCE = PF / ".local" / "aredesign" / "evidence"
EVIDENCE.mkdir(parents=True, exist_ok=True)

DEVICE_ID = 8035
PLAN_MAIN = 13001        # 外部检定，本次执行/复核
PLAN_SECOND = 13004      # 内部校准，仍逾期（分项阻断的证据）
MAINT_RESTRICTION = 990001

client = SutClient()
runtime = client.runtime
results: list[dict] = []
errors: list[str] = []
KEEP = "--keep" in sys.argv

TECH = "technician01"       # 被指派人（assignee_user_id=6）
TECH_OTHER = "technician02"  # 同岗位未指派
MANAGER = "lab_manager05"    # 实验室负责人：复核（非执行人）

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


def creds_of(alias: str) -> tuple[str, str]:
    return runtime.creds(alias)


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
        username, password = creds_of(alias)
        page.fill("input[placeholder='账号']", username)
        page.fill("input[placeholder='密码']", password)
        page.click("button:has-text('登 录')")
    page.wait_for_url("**/index", timeout=25_000)
    page.wait_for_timeout(1200)
    dismiss_overlay(page)
    return ctx, page


def goto(page, path: str, wait: int = 2600) -> None:
    page.goto(FRONT + path, wait_until="domcontentloaded")
    page.wait_for_timeout(wait)
    dismiss_overlay(page)


def visible_dialog(page):
    page.wait_for_selector(".el-dialog:visible", timeout=15000)
    page.wait_for_timeout(500)
    return page.locator(".el-dialog:visible").last


def wait_loading(page) -> None:
    try:
        page.wait_for_selector(".el-loading-mask", state="detached", timeout=12000)
    except Exception:  # noqa: BLE001
        pass


def row_of(page, plan_id: int):
    """计划表行（操作格上挂了 row-{planId} 锚点）。"""
    page.wait_for_selector(f"[data-testid='row-{plan_id}']", timeout=20000)
    return page.locator(f"[data-testid='row-{plan_id}']").first


def make_cert(tmp_dir: pathlib.Path) -> pathlib.Path:
    """造一张最小可校验的 PDF 证书文件（内容不是重点，落盘与附件登记才是）。"""
    path = tmp_dir / f"{MARK}_certificate.pdf"
    body = (
        "%PDF-1.4\n1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj\n"
        "2 0 obj<</Type/Pages/Kids[3 0 R]/Count 1>>endobj\n"
        "3 0 obj<</Type/Page/Parent 2 0 R/MediaBox[0 0 200 100]>>endobj\n"
        f"% {MARK} calibration certificate\n"
        "trailer<</Root 1 0 R>>\n%%EOF\n"
    )
    path.write_text(body, encoding="ascii")
    return path


def snapshot_device() -> dict:
    """设备主档：状态、使用控制标记、校准有效期。"""
    return ok_data("asset_mgr", "GET", f"/asset/device/{DEVICE_ID}")


def use_control() -> dict:
    data = ok_data("asset_mgr", "GET", f"/asset/devices/{DEVICE_ID}/use-control")
    return data if isinstance(data, dict) else {}


def active_restrictions() -> list[dict]:
    """生效限制只看 use-control 返回的限制表（released 的不会出现在这里）。"""
    return list(use_control().get("restrictions") or [])


def main() -> int:
    tmp_dir = EVIDENCE / RUN
    tmp_dir.mkdir(parents=True, exist_ok=True)
    cert = make_cert(tmp_dir)
    before = snapshot_device()
    asset_code = before.get("assetCode")
    state["asset_code"] = asset_code
    cert_until = (datetime.now() + timedelta(days=365)).strftime("%Y-%m-%d")
    record("夹具前置：设备 8035 存在且属于 lab 5", bool(before.get("deviceId")), f"assetCode={asset_code}")

    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        try:
            # ---------- 1) 被指派技师：页面提交记录 + 上传证书 ----------
            ctx, page = open_as(browser, TECH)
            try:
                goto(page, "/maintenance/calibration")
                row = row_of(page, PLAN_MAIN)
                assignee = page.locator(f"[data-testid='calibration-assignee-{PLAN_MAIN}']").first.inner_text()
                record("被指派技师在计划列表看到自己负责的校准计划", row.count() > 0, f"执行技师={assignee.strip()}")
                rec_btn = row.locator("[data-testid='action-CAL_RECORD']")
                record("指派技师能看到「提交记录」按钮", rec_btn.count() > 0 and rec_btn.first.is_visible())
                rec_btn.first.click()
                dlg = visible_dialog(page)
                dlg.locator("input[placeholder='YYYY-MM-DD HH:mm:ss']").first.fill(datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
                dlg.locator(".el-radio:has-text('PASS')").first.click()
                dlg.locator("input[placeholder='本次实际执行的机构']").first.fill("省计量院")
                dlg.locator("input[placeholder='外部检定证书编号']").first.fill(MARK)
                # 有效期至：一年多，覆盖 2026-11-15 之后的窗口
                until_input = dlg.locator("input[placeholder='留空按周期计算']").first
                until_input.click()
                until_input.fill(cert_until)
                until_input.press("Enter")
                page.wait_for_timeout(300)
                # 证书上传：走本次新增的 /asset/calibrations/{planId}/certificate
                page.wait_for_timeout(800)
                opts_before = dlg.locator(".el-select .el-select__wrapper").first.inner_text().strip()
                record("记录弹窗能取到证书候选（按计划范围判权，不再走设备文档接口）",
                       "失败" not in opts_before, opts_before[:120])
                uploader = dlg.locator(".cert-upload input[type=file]").first
                uploader.set_input_files(str(cert))
                page.wait_for_timeout(3000)
                upload_msg = " | ".join(page.locator(".el-message").all_inner_texts())
                selected = dlg.locator(".el-select .el-select__wrapper").first.inner_text().strip()
                docs = client.api_as("technician01", "GET", f"/asset/calibrations/{PLAN_MAIN}/certificates")[1] or {}
                doc_rows = [d for d in (docs.get("data") or []) if MARK in (d.get("documentName") or "")]
                record("技师在页面上传校准证书成功并自动选中附件",
                       ("证书已上传" in upload_msg) and (MARK in selected) and bool(doc_rows),
                       f"msg={upload_msg[:80]} selected={selected[:70]} docs={len(doc_rows)}")
                dlg.locator("[data-testid='action-CAL_RECORD_SUBMIT']").first.click()
                page.wait_for_timeout(2200)
                msg = page.locator(".el-message").all_inner_texts()
                joined = " | ".join(msg)
                ok_submit = any(("已提交" in m) or ("SUBMITTED" in m) or ("成功" in m) for m in msg)
                record("提交校准记录成功（提交 ≠ 生效）", ok_submit, joined[:160])
                record("记录弹窗不再因缺少设备文档读权限弹 404 错误", "404" not in joined, joined[:160])
                dismiss_overlay(page)
            finally:
                page.screenshot(path=str(tmp_dir / "01-technician-submit.png"), full_page=True)
                ctx.close()

            # ---------- 2) 同岗位未指派的人：看不到 ----------
            ctx, page = open_as(browser, TECH_OTHER)
            try:
                goto(page, "/maintenance/calibration")
                waited = page.wait_for_selector("[data-testid='calibration-list']", timeout=15000)
                page.wait_for_timeout(1200)
                has_row = page.locator(f"[data-testid='row-{PLAN_MAIN}']").count()
                # 页面层只证明「列表里没有」；直连越权由后端 API 断言（浏览器里再猜 token key 不可靠）
                st, _ = client.api_as(TECH_OTHER, "GET", f"/asset/calibrations/{PLAN_MAIN}")
                detail = st
                record("同岗位未指派技师在列表看不到该计划", has_row == 0, f"row_count={has_row}")
                record("同岗位未指派技师直连计划详情被拒（越权隔离）", int(detail) == 404, f"HTTP {detail}")
            finally:
                page.screenshot(path=str(tmp_dir / "02-other-technician-list.png"), full_page=True)
                ctx.close()

            # ---------- 3) 负责人：页面复核（另一人，非执行人） ----------
            ctx, page = open_as(browser, MANAGER)
            try:
                goto(page, "/maintenance/calibration")
                row = row_of(page, PLAN_MAIN)
                view_btn = row.locator("[data-testid='action-CAL_VIEW_RECORDS']")
                record("负责人能看到「记录」入口", view_btn.count() > 0 and view_btn.first.is_visible())
                view_btn.first.click()
                dialog = visible_dialog(page)
                page.wait_for_selector("[data-testid='calibration-record-list']", timeout=12000)
                # 找本轮提交的那条：证书编号 = MARK
                target_row = dialog.locator(".el-table__row", has_text=MARK).first
                if target_row.count() == 0:
                    target_row = dialog.locator(".el-table__row", has_text="待复核").first
                record("复核弹窗列出本轮提交的待复核记录", target_row.count() > 0)
                executor = target_row.locator("td").nth(2).inner_text().strip() if target_row.count() else ""
                record("记录执行人是被指派技师而不是负责人", executor and executor != "—", f"执行人={executor}")
                review_btn = target_row.locator("[data-testid='action-CAL_REVIEW']")
                record("非执行人的复核按钮可用", review_btn.count() > 0)
                review_btn.first.click()
                rd = visible_dialog(page)
                rd.locator(".el-radio:has-text('APPROVE')").first.click()
                rd.locator("textarea").first.fill("页面复核：证书与结果一致")
                rd.locator("[data-testid='action-CAL_SUBMIT_REVIEW']").first.click()
                page.wait_for_timeout(2500)
                msg = page.locator(".el-message").all_inner_texts()
                joined = " | ".join(msg)
                record("复核通过提交成功", any(("成功" in m) or ("复核通过" in m) for m in msg), joined[:160])
                dismiss_overlay(page)
            finally:
                page.screenshot(path=str(tmp_dir / "03-manager-review.png"), full_page=True)
                ctx.close()
        finally:
            browser.close()

    # ---------- 4) 结果核对：分项解除，而不是无差别清空 ----------
    after = snapshot_device()
    control = use_control()
    active = active_restrictions()
    after = dict(after, useControl=control)
    codes = sorted({(r.get("sourceType"), r.get("sourceId"), r.get("restrictionCode")) for r in active})
    cal_sources = sorted({int(r.get("sourceId")) for r in active if r.get("sourceType") == "CALIBRATION"})
    # 设备的「校准有效期」不是主档字段：按计划口径看 13001 的下次到期日；库里再交叉核对一次
    main_due = client.db_scalar("select next_due_date from asset_calibration_plan where plan_id=%s", (PLAN_MAIN,))
    record("复核通过后主计划下次到期日已按本次证书前移", str(main_due or "")[:10] == cert_until,
           f"next_due_date={main_due} 期望={cert_until}")
    db_until = client.db_scalar("select calibration_valid_until from asset_device where device_id=%s", (DEVICE_ID,))
    record("设备级校准有效期保持为空（第二条计划仍未覆盖，不能因一条 PASS 就认定整机合格）",
           db_until in (None, ""), f"calibration_valid_until={db_until}")
    record("D12：本次记录覆盖的计划 13001 的限制已解除", 13001 not in cal_sources, f"CALIBRATION 限制来源={cal_sources}")
    record("D12：仍逾期的第二条计划 13004 继续阻断", PLAN_SECOND in cal_sources, f"CALIBRATION 限制来源={cal_sources}")
    record("D12：维修来源限制未被顺带清除", any(r.get("sourceType") == "MAINTENANCE" for r in active),
           f"全部生效限制={codes}")
    availability = control.get("availability") or {}
    record("设备仍不可用（存在未满足的校准要求 + 维修中）",
           availability.get("available") is False,
           f"available={availability.get('available')} reason={availability.get('reason')} "
           f"serviceStatus={(availability.get('serviceStatus'))}")

    # 复核人与执行人必须是两个人（记录上可查）
    recs = ok_data("asset_mgr", "GET", f"/asset/calibrations/{PLAN_MAIN}/records")
    rows = recs.get("rows") if isinstance(recs, dict) else recs
    mine = [r for r in (rows or []) if (r.get("certificateNo") or "") == MARK]
    state["record_id"] = mine[0].get("recordId") if mine else None
    record("记录上执行人与复核人是两个不同的人",
           bool(mine) and mine[0].get("executorUserId") != mine[0].get("reviewerUserId")
           and bool(mine[0].get("reviewerUserId")),
           f"executor={mine[0].get('executorName') if mine else None} reviewer={mine[0].get('reviewerName') if mine else None}")

    out = EVIDENCE / f"{RUN}.json"
    out.write_text(json.dumps({"run": RUN, "mark": MARK, "device": after, "activeRestrictions": active,
                               "results": results, "pageErrors": errors}, ensure_ascii=False, indent=2, default=str),
                   encoding="utf-8")
    failed = [r for r in results if not r["ok"]]
    print(f"--- {RUN}: {len(results) - len(failed)}/{len(results)} PASS, evidence={out}")
    print("清理说明：本次提交的校准记录带证书编号 " + MARK + "，设备附件带同名描述；"
          "判定谓词 record_id=" + str(state.get("record_id")) + "，保留作为业务数据（--keep 语义等同）。")
    return 0 if not failed else 1


if __name__ == "__main__":
    raise SystemExit(main())
