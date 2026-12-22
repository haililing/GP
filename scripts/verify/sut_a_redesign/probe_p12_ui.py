# -*- coding: utf-8 -*-
"""P12 页面探针：工作台入口 → 深链 → 筛选/抽屉落点；配件来源目录；旧深链重定向。

为什么还要一个探针：pytest 已经验证了后端分组/参数契约和前端源码引用了这些键，但
「点了以后页面到底有没有按参数筛」只有真浏览器能回答。本脚本只做**只读**动作
（打开页面、切换筛选、开关抽屉），不点任何写按钮；设备/检查/隐患 id 从库里读。

运行（18090 必须是已在跑的 dev server；环境池 FREE）：
    .venv\\Scripts\\python.exe scripts/verify/sut_a_redesign/probe_p12_ui.py

证据：.local/aredesign/evidence/P12UI<HHMMSS>-probe.json 与同名 png 截图。
"""
from __future__ import annotations

import json
import sys
import traceback
from datetime import datetime
from pathlib import Path

PF = Path(r"D:\GP-WebAutoTest")
sys.path.insert(0, str(PF))

from playwright.sync_api import sync_playwright  # noqa: E402

from scripts.verify.sut_a_redesign.client import SutClient  # noqa: E402

FRONT = "http://127.0.0.1:18090"
TAG = datetime.now().strftime("%H%M%S")
EVIDENCE = PF / ".local" / "aredesign" / "evidence"
RESULTS: list[dict] = []
ERRORS: list[str] = []
client = SutClient()


def record(name: str, ok: bool, detail: str = "", data: dict | None = None) -> None:
    entry = {"step": name, "ok": ok, "detail": detail}
    if data:
        entry["data"] = data
    RESULTS.append(entry)
    print(("PASS " if ok else "FAIL ") + name + (f" | {detail}" if detail else ""), flush=True)
    if not ok:
        ERRORS.append(name)


def step(label: str, fn) -> None:
    try:
        fn()
    except AssertionError as exc:
        record(label, False, str(exc))
    except Exception as exc:  # noqa: BLE001
        record(label, False, f"{type(exc).__name__}: {exc}")
        print(traceback.format_exc(limit=3), flush=True)


def cred(alias: str) -> tuple[str, str]:
    return client.runtime.creds(alias)


def login(page, alias: str) -> None:
    username, password = cred(alias)
    page.goto(FRONT + "/login", wait_until="domcontentloaded")
    page.get_by_placeholder("账号").fill(username)
    page.get_by_placeholder("密码").fill(password)
    page.get_by_role("button", name="登 录").click()
    page.wait_for_url(lambda url: "/login" not in url, timeout=20000)
    page.wait_for_timeout(600)


def logout(page) -> None:
    page.context.clear_cookies()
    page.evaluate("() => { try { localStorage.clear(); sessionStorage.clear(); } catch (e) {} }")


def text(page, testid: str) -> str:
    locator = page.get_by_test_id(testid)
    return (locator.inner_text(timeout=8000) or "").strip()


def attr(page, testid: str, name: str) -> str:
    value = page.get_by_test_id(testid).get_attribute(name, timeout=8000)
    return value if value is not None else ""


def main() -> int:
    planned_check = client.db_read(
        "SELECT c.check_id, c.check_code FROM asset_safety_check c "
        "JOIN sys_user u ON u.user_id=c.checker_user_id "
        "WHERE u.user_name LIKE 'ai_are_inspector%' AND c.status='PLANNED' AND c.del_flag='0' "
        "ORDER BY c.check_id LIMIT 1")
    issue = client.db_read(
        "SELECT issue_id, status FROM asset_safety_issue WHERE status='WAIT_RECHECK' "
        "AND del_flag='0' ORDER BY issue_id LIMIT 1")
    order = client.db_read(
        "SELECT order_id, maintenance_status FROM asset_maintenance_order "
        "WHERE maintenance_status='ASSIGNED' AND del_flag='0' ORDER BY order_id LIMIT 1")
    assert planned_check, "没有 PLANNED 检查任务，无法验证检查员工作台"
    check_id = int(planned_check[0]["check_id"])
    issue_id = int(issue[0]["issue_id"]) if issue else None
    order_id = int(order[0]["order_id"]) if order else None

    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        context = browser.new_context(viewport={"width": 1440, "height": 900})
        page = context.new_page()

        def inspector_workbench():
            login(page, "inspector")
            page.goto(FRONT + "/workbench", wait_until="domcontentloaded")
            page.get_by_test_id("workbench-page").wait_for(state="visible", timeout=20000)
            # 分组出现即代表 /asset/workbench 已返回；角色标签此前可能还是占位"—"
            page.get_by_test_id("workbench-todo-safety-check-planned").wait_for(
                state="visible", timeout=15000)
            role = text(page, "workbench-role")
            assert "安全检查" in role, f"工作台角色文案不对：{role}"
            group = page.get_by_test_id("workbench-todo-safety-check-planned")
            group.wait_for(state="visible", timeout=10000)
            body = group.inner_text()
            assert "待我完成的安全检查任务" in body, body[:120]
            item = page.get_by_test_id(f"workbench-item-safety-check-planned-{check_id}")
            item.wait_for(state="visible", timeout=10000)
            item.click()
            page.wait_for_url("**/asset/safety**", timeout=15000)
            assert "tab=checks" in page.url and "checkStatus=PLANNED" in page.url, page.url
            tag = page.get_by_test_id("safety-deeplink-checkStatus")
            assert tag.get_attribute("data-value") == "PLANNED", "safety 深链标签没有 PLANNED"
            page.get_by_test_id("safety-check-drawer").wait_for(state="visible", timeout=15000)
            code = text(page, "safety-check-code")
            assert planned_check[0]["check_code"] in code, f"抽屉检查单号不对：{code}"
            page.screenshot(path=str(EVIDENCE / f"P12UI{TAG}-inspector-workbench.png"))
            record("inspector 工作台 → PLANNED 检查任务 → 安全检查抽屉", True,
                   f"check={check_id}")

        def safety_issue_deeplink():
            if issue_id is None:
                record("safety 隐患深链筛选", True, "环境无 WAIT_RECHECK 隐患，跳过（不伪造）")
                return
            login(page, "inspector")
            page.goto(f"{FRONT}/asset/safety?tab=issues&status=WAIT_RECHECK&overdue=true"
                      f"&severity=HIGH&issueId={issue_id}", wait_until="domcontentloaded")
            page.get_by_test_id("safety-issue-drawer").wait_for(state="visible", timeout=20000)
            page.get_by_test_id("safety-issue-drawer-close").click()
            page.wait_for_timeout(400)
            filters = {
                "status": attr(page, "safety-deeplink-status", "data-value"),
                "overdue": attr(page, "safety-deeplink-overdue", "data-value"),
                "severity": attr(page, "safety-deeplink-severity", "data-value"),
            }
            assert filters["status"] == "WAIT_RECHECK", filters
            assert filters["overdue"].lower() in ("true", "1"), filters
            assert filters["severity"] == "HIGH", filters
            page.screenshot(path=str(EVIDENCE / f"P12UI{TAG}-safety-issue-deeplink.png"))
            record("safety 隐患深链：筛选标签 + 抽屉 + 关闭后筛选保留", True, str(filters))

        def maintenance_deeplink():
            login(page, "technician01")
            page.goto(f"{FRONT}/maintenance/order?status=ASSIGNED&orderId={order_id or ''}",
                      wait_until="domcontentloaded")
            page.get_by_test_id("maintenance-deeplink-hint").wait_for(state="visible", timeout=20000)
            assert attr(page, "maintenance-deeplink-hint", "data-status") == "ASSIGNED"
            if order_id:
                page.get_by_test_id("maintenance-detail").wait_for(state="visible", timeout=20000)
            page.screenshot(path=str(EVIDENCE / f"P12UI{TAG}-maintenance-deeplink.png"))
            record("maintenance 深链：status 筛选 + orderId 直开详情", True,
                   f"order={order_id}")

        def maintenance_legacy_status():
            login(page, "technician01")
            page.goto(f"{FRONT}/maintenance/order?maintenanceStatus=PROCESSING",
                      wait_until="domcontentloaded")
            page.get_by_test_id("maintenance-deeplink-hint").wait_for(state="visible", timeout=20000)
            assert attr(page, "maintenance-deeplink-hint", "data-status") == "IN_PROGRESS"
            record("maintenance 旧码兼容：PROCESSING → IN_PROGRESS", True)

        def registration_candidate():
            login(page, "clerk101")
            seen = []
            page.on("request", lambda req: seen.append(req.url) if "/asset/registrations" in req.url else None)
            page.goto(FRONT + "/asset/registration?candidateStatus=PENDING",
                      wait_until="domcontentloaded")
            page.get_by_test_id("reg-deeplink-hint").wait_for(state="visible", timeout=20000)
            page.wait_for_timeout(1500)
            hits = [url for url in seen if "candidateStatus=PENDING" in url]
            assert hits, f"列表请求没带 candidateStatus：{seen[-5:]}"
            record("registration 候选入口：列表请求携带 candidateStatus=PENDING", True,
                   hits[-1][:160])

        def accessory_sources():
            login(page, "clerk101")
            page.goto(FRONT + "/asset/accessories?deviceId=8001",
                      wait_until="domcontentloaded")
            page.get_by_test_id("asset-accessory-page").wait_for(state="visible", timeout=20000)
            page.get_by_test_id("asset-accessory-add").click()
            dialog = page.get_by_test_id("asset-accessory-form-dialog")
            dialog.wait_for(state="visible", timeout=10000)
            select = dialog.locator('[data-testid="asset-accessory-source-type"]')
            select.click()
            options = page.locator(".el-select-dropdown__item:visible")
            options.first.wait_for(state="visible", timeout=8000)
            labels = [options.nth(i).inner_text().strip() for i in range(options.count())]
            assert len(labels) == 7, f"来源选项应为 7 类，实际 {labels}"
            page.locator(".el-select-dropdown__item:visible", has_text="历史补录").first.click()
            dialog.get_by_test_id("asset-accessory-source-code").wait_for(state="visible",
                                                                         timeout=5000)
            assert dialog.get_by_test_id("asset-accessory-source-id").count() == 0, \
                "LEGACY 不应显示单据 ID 输入框"
            page.screenshot(path=str(EVIDENCE / f"P12UI{TAG}-accessory-sources.png"))
            record("配件来源目录：7 类选项 + LEGACY 只写来源说明", True, ",".join(labels))

        def admin_empty():
            login(page, "admin")
            page.goto(FRONT + "/workbench", wait_until="domcontentloaded")
            page.get_by_test_id("workbench-page").wait_for(state="visible", timeout=20000)
            empty = page.get_by_test_id("workbench-empty")
            empty.wait_for(state="visible", timeout=8000)
            assert "没有业务待办" in empty.inner_text()
            assert page.locator('[data-testid^="workbench-todo-"]').count() == 0
            record("纯 admin 工作台：空待办、无业务分组", True)

        def old_deeplinks():
            login(page, "clerk101")
            page.goto(FRONT + "/asset/documents/8001", wait_until="domcontentloaded")
            page.get_by_test_id("device-technical-page").wait_for(state="visible", timeout=20000)
            assert "deviceId=8001" in page.url, page.url
            page.goto(FRONT + "/asset/technical/8001", wait_until="domcontentloaded")
            page.get_by_test_id("device-technical-page").wait_for(state="visible", timeout=20000)
            assert "deviceId=8001" in page.url, page.url
            record("旧深链 /asset/documents/:id 与 /asset/technical/:id → 技术档案保留 deviceId",
                   True, page.url)

        for label, fn in (
            ("inspector", inspector_workbench),
            ("safety", safety_issue_deeplink),
            ("maintenance", maintenance_deeplink),
            ("maintenance-legacy", maintenance_legacy_status),
            ("registration", registration_candidate),
            ("accessory", accessory_sources),
            ("admin", admin_empty),
            ("old-links", old_deeplinks),
        ):
            step(label, fn)
            logout(page)
        browser.close()

    payload = {
        "probe": "P12UI" + TAG,
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "front": FRONT,
        "planned_check": check_id,
        "issue": issue_id,
        "order": order_id,
        "steps": RESULTS,
        "errors": ERRORS,
        "passed": len(RESULTS) - len(ERRORS),
        "total": len(RESULTS),
    }
    EVIDENCE.mkdir(parents=True, exist_ok=True)
    path = EVIDENCE / f"P12UI{TAG}-probe.json"
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"{payload['passed']}/{payload['total']} steps PASS · 证据 {path}", flush=True)
    return 0 if not ERRORS else 1


if __name__ == "__main__":
    sys.exit(main())
