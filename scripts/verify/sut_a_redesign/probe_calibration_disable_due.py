"""A 系统 · 校准「计划停用」与「到期筛选」真实页面验收。

覆盖：
1) 负责人页面停用一条到期计划 → 计划转 DISABLED，且只撤回这条计划（来源 planId）提出的
   CALIBRATION 限制；同设备其它启用计划的限制、维修限制保持不动，设备仍被阻断。
2) 「仅看已到期」筛选 → 只留下已过期计划，未来到期计划从列表消失；取消勾选后回来。

计划用接口创建（准备数据），停用与筛选都在页面上做（验收动作）。
用法：.venv\\Scripts\\python.exe scripts\\verify\\sut_a_redesign\\probe_calibration_disable_due.py
"""
from __future__ import annotations

import json
import sys

PF = r"D:\GP-WebAutoTest"
sys.path.insert(0, PF)

from playwright.sync_api import sync_playwright  # noqa: E402

from scripts.verify.sut_a_redesign.client import SutClient  # noqa: E402

FRONT = "http://127.0.0.1:18090"
DEVICE = 8035
FUTURE_PLAN = 13002          # JD2026-0002 下次到期 2026-12-20（未到期）
OVERDUE_PLAN = 13004         # AI_AUTO_TEST_CAL2 下次到期 2026-01-01（已过期且仍启用）
MARK = "AI_AUTO_TEST-CAL-DISABLE"
PLAN_CODE = "AI_AUTO_TEST_CAL_DIS"

client = SutClient()
results: list[tuple[str, bool, str]] = []


def record(name: str, passed: bool, detail: str = "") -> None:
    results.append((name, bool(passed), detail))
    print(("PASS " if passed else "FAIL ") + name + ((" :: " + detail) if detail else ""))


def db(sql: str, params=None):
    return client.db_read(sql, params)


def api(alias: str, method: str, path: str, payload=None):
    return client.api_as(alias, method, path, payload)


def open_as(browser, alias: str):
    ctx = browser.new_context(viewport={"width": 1680, "height": 1000})
    page = ctx.new_page()
    page.set_default_timeout(20000)
    page.goto(FRONT + "/index", wait_until="networkidle")
    if page.locator("input[placeholder='账号']").count():
        user, pwd = client.runtime.creds(alias)
        page.fill("input[placeholder='账号']", user)
        page.fill("input[placeholder='密码']", pwd)
        page.click("button:has-text('登 录')")
    page.wait_for_url("**/index", timeout=25000)
    page.wait_for_timeout(1200)
    return ctx, page


def dismiss_overlay(page) -> None:
    for _ in range(3):
        if page.locator(".el-overlay-dialog:visible").count() == 0:
            return
        page.keyboard.press("Escape")
        page.wait_for_timeout(200)


def goto(page, path: str, wait: int = 2600) -> None:
    page.goto(FRONT + path, wait_until="domcontentloaded")
    page.wait_for_timeout(wait)
    dismiss_overlay(page)


def reset_and_create() -> int:
    """清掉上一轮的测试计划与其限制，再通过接口建一条「已过期 + 过期即停用」的计划。"""
    old = db("select plan_id from asset_calibration_plan where device_id=%s and remark like %s", [DEVICE, MARK + "%"])
    for row in old:
        pid = int(row["plan_id"])
        client.db_exec("update asset_device_restriction set active_marker = restriction_id, released_at = now(), "
                       "release_basis = '夹具复位', released_by = 'fixture' "
                       "where device_id = %s and source_type = 'CALIBRATION' and source_id = %s and active_marker = 0",
                       [DEVICE, pid])
        client.db_exec("delete from asset_calibration_record where plan_id = %s", [pid])
        client.db_exec("delete from asset_calibration_plan where plan_id = %s", [pid])
    body = {
        "deviceId": DEVICE,
        "planCode": PLAN_CODE,
        "calibrationType": "INTERNAL",
        "organization": "AI_AUTO_TEST 内部计量室",
        "cycleDays": 365,
        "nextDueDate": "2026-02-01",
        "blockOnExpire": True,
        "remark": MARK
    }
    status, resp = api("lab_manager05", "POST", "/asset/calibrations", body)
    if status != 200:
        raise AssertionError(f"夹具计划创建失败 HTTP {status} {json.dumps(resp, ensure_ascii=False)[:300]}")
    # plan_code 由后端生成（CP…），这里用 remark 认回刚建的计划
    rows = db("select plan_id from asset_calibration_plan where device_id=%s and remark like %s order by plan_id desc limit 1",
              [DEVICE, MARK + "%"])
    return int(rows[0]["plan_id"])


def main() -> int:
    plan_id = reset_and_create()
    print(f"[fixture] plan_id={plan_id} device={DEVICE} code={PLAN_CODE}")

    before_plan = db("select plan_status, device_id, next_due_date, block_on_expire from asset_calibration_plan where plan_id=%s", [plan_id])[0]
    record("① 夹具计划已过期且过期即停用（停用前前提）",
           before_plan["plan_status"] == "ENABLED" and int(before_plan["block_on_expire"] or 0) == 1,
           f"status={before_plan['plan_status']} due={before_plan['next_due_date']}")
    raised = db("select restriction_id, restriction_code from asset_device_restriction "
                "where device_id=%s and source_type='CALIBRATION' and source_id=%s and active_marker=0", [DEVICE, plan_id])
    record("② 新计划立刻为该设备立了一条来源=本计划的校准限制", len(raised) == 1,
           str(raised[0]["restriction_code"]) if raised else "未立限制")

    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        try:
            ctx, page = open_as(browser, "lab_manager05")
            goto(page, "/maintenance/calibration")
            page.wait_for_selector("[data-testid='calibration-list']", timeout=15000)
            row = page.locator(f"[data-testid='row-{plan_id}']")
            record("③ 计划列表里能看到这条计划", row.count() > 0, f"rows={row.count()}")
            disable = row.first.locator("[data-testid='action-CAL_DISABLE']")
            record("④ 负责人能看到「停用」按钮（自己的实验室）", disable.count() == 1)
            disable.first.click()
            page.wait_for_timeout(2200)
            toast = " ".join(page.locator(".el-message").all_inner_texts())
            record("⑤ 页面提示已停用", "已停用" in toast, toast[:80])

            after_plan = db("select plan_status from asset_calibration_plan where plan_id=%s", [plan_id])[0]
            record("⑥ 计划状态落库为 DISABLED", after_plan["plan_status"] == "DISABLED", after_plan["plan_status"])

            released = db("select active_marker, released_at, release_basis from asset_device_restriction "
                          "where device_id=%s and source_type='CALIBRATION' and source_id=%s order by restriction_id desc limit 1",
                          [DEVICE, plan_id])[0]
            record("⑦ 停用撤回「本计划」提出的限制并记下依据",
                   released["released_at"] is not None and "停用" in str(released["release_basis"] or ""),
                   f"basis={released['release_basis']}")

            others = db("select source_type, source_id, restriction_code from asset_device_restriction "
                        "where device_id=%s and active_marker=0", [DEVICE])
            codes = [(r["source_type"], r["source_id"], r["restriction_code"]) for r in others]
            record("⑧ 同设备的其它校准要求（计划 13004）仍生效",
                   any(r[0] == "CALIBRATION" and int(r[1]) == OVERDUE_PLAN for r in codes), str(codes))
            record("⑨ 维修来源限制没有被顺带清除",
                   any(r[0] == "MAINTENANCE" for r in codes), str(codes))

            use_control = api("lab_manager05", "GET", f"/asset/devices/{DEVICE}/use-control")[1]["data"]
            live = [r for r in use_control.get("restrictions") or [] if r.get("releasedAt") is None]
            record("⑩ 设备仍不可用，且未满足的另一条校准要求仍在限制列表里",
                   use_control.get("availability", {}).get("available") is False
                   and any(r.get("sourceType") == "CALIBRATION" and r.get("sourceId") == OVERDUE_PLAN for r in live),
                   f"available={use_control.get('availability', {}).get('available')} live={[r.get('restrictionCode') for r in live]}")

            # 到期筛选
            goto(page, "/maintenance/calibration")
            page.wait_for_selector("[data-testid='calibration-list']", timeout=15000)
            future_row = page.locator(f"[data-testid='row-{FUTURE_PLAN}']")
            overdue_row = page.locator(f"[data-testid='row-{OVERDUE_PLAN}']")
            record("⑪ 未筛选时列表同时有未到期计划与已过期计划",
                   future_row.count() > 0 and overdue_row.count() > 0,
                   f"future={future_row.count()} overdue={overdue_row.count()}")
            due_box = page.locator("label.el-checkbox", has_text="仅看已到期").first
            due_box.click()
            page.wait_for_timeout(400)
            page.locator("button", has_text="查询").first.click()
            page.wait_for_timeout(1800)
            future_after = page.locator(f"[data-testid='row-{FUTURE_PLAN}']").count()
            overdue_after = page.locator(f"[data-testid='row-{OVERDUE_PLAN}']").count()
            record("⑫ 勾选「仅看已到期」查询后未来到期计划消失", future_after == 0, f"row={future_after}")
            record("⑬ 已过期计划仍在列表里", overdue_after > 0, f"row={overdue_after}")
            due_box.click()
            page.wait_for_timeout(400)
            page.locator("button", has_text="查询").first.click()
            page.wait_for_timeout(1800)
            record("⑭ 取消勾选后未到期计划回到列表",
                   page.locator(f"[data-testid='row-{FUTURE_PLAN}']").count() > 0)
            ctx.close()
        finally:
            browser.close()

    total = len(results)
    passed = sum(1 for _, ok, _ in results if ok)
    print(f"\n{passed}/{total} PASS")
    failed = [name for name, ok, _ in results if not ok]
    if failed:
        print("FAILED: " + "; ".join(failed))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
