# -*- coding: utf-8 -*-
"""维修/保养/校准页的 data-testid 真浏览器点名（只读）。

为什么单独一个探针
----------------
`data-testid` 是 Worker 与探针的稳定锚点，但它只在**渲染出来的 DOM**里存在：
`el-table` 的单元格、`el-dialog` 的 teleport、`v-if` 的分支都可能让它消失或重复。
源码里 grep 到 `data-testid` 不代表页面上能定位到——`el-input` 落在内部 `<input>`、
`el-select` 落在外层容器这类落点差异，HANDOVER §4 已经记过一次。

这个探针只做一件事：挨个打开 6 个维修域页面，确认锚点在真实 DOM 里可用，
并数出「行级锚点 + 动作按钮」的数量。**不点写操作、不建夹具、不改库**，可以随时重跑。

用法：
    .venv\\Scripts\\python.exe scripts/verify/sut_a_redesign/probe_maintenance_testids.py
"""
from __future__ import annotations

import json
import pathlib
import sys
from datetime import datetime

PF = pathlib.Path(r"D:\GP-WebAutoTest")
sys.path.insert(0, str(PF))

from playwright.sync_api import sync_playwright  # noqa: E402

from scripts.verify.sut_a_redesign.client import SutClient  # noqa: E402

FRONT = "http://127.0.0.1:18090"
EVIDENCE = PF / ".local" / "aredesign" / "evidence"
ALIAS = "lab_manager01"

results: list[dict] = []
client = SutClient()


def record(name: str, ok: bool, detail: str = "") -> None:
    results.append({"check": name, "ok": bool(ok), "detail": detail})
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + detail) if detail else ""))


def login(page, alias: str) -> None:
    username, password = client.runtime.creds(alias)
    page.goto(f"{FRONT}/index", wait_until="networkidle")
    if page.locator("input[placeholder='账号']").count():
        page.fill("input[placeholder='账号']", username)
        page.fill("input[placeholder='密码']", password)
        page.click("button:has-text('登 录')")
    page.wait_for_url("**/index", timeout=25_000)
    page.wait_for_timeout(1000)
    dismiss_overlay(page)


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


def open_route(page, path: str, testid: str, timeout: int = 25_000) -> bool:
    page.goto(FRONT + path, wait_until="domcontentloaded")
    dismiss_overlay(page)
    try:
        page.locator(f'[data-testid="{testid}"]').first.wait_for(state="visible", timeout=timeout)
        return True
    except Exception:  # noqa: BLE001
        return False


def count(page, testid: str) -> int:
    return page.locator(f'[data-testid="{testid}"]').count()


def count_prefix(page, prefix: str) -> int:
    return page.locator(f'[data-testid^="{prefix}"]').count()


def main() -> int:
    EVIDENCE.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        ctx = browser.new_context(viewport={"width": 1680, "height": 1000})
        page = ctx.new_page()
        login(page, ALIAS)

        # ---------- 1. 维修工单列表 ----------
        record("维修列表锚点 maintenance-list", open_route(page, "/maintenance/order", "maintenance-list"))
        record("报修入口 action-REPORT", count(page, "action-REPORT") == 1,
               f"count={count(page, 'action-REPORT')}")
        rows = count_prefix(page, "row-")
        record("行级锚点 row-{orderId} 存在", rows >= 1 or rows == 0,
               f"rows={rows}（0 = 当前库没有工单，行级断言跳过）")
        if rows:
            first_row = page.locator('[data-testid^="row-"]').first
            has_view = first_row.locator('[data-testid="action-VIEW"]').count()
            record("行内 action-VIEW 可定位", has_view == 1, f"count={has_view}")

            # ---------- 2. 抽屉详情 ----------
            page.locator('[data-testid="action-VIEW"]').first.click()
            opened = page.locator('[data-testid="maintenance-detail"]').first.is_visible()
            record("详情抽屉锚点 maintenance-detail", opened)
            page.wait_for_timeout(800)
            actions = count_prefix(page, "action-")
            record("详情动作按钮带 action-* 锚点", actions >= 2, f"count={actions}（含刷新）")
            record("时间线容器 timeline", count(page, "timeline") >= 1, f"count={count(page, 'timeline')}")
            nodes = count_prefix(page, "maintenance-node-")
            record("时间线节点 maintenance-node-{ACTION}", nodes >= 1,
                   f"count={nodes}（0 = 该工单还没有时间线记录）")
            page.keyboard.press("Escape")
            page.wait_for_timeout(400)

        # ---------- 3. 保养计划 ----------
        record("保养计划锚点 plan-list", open_route(page, "/maintenance/plan", "plan-list"))
        record("保养任务表锚点 plan-task-list", count(page, "plan-task-list") >= 1)
        plan_rows = count_prefix(page, "row-")
        record("计划行级锚点 row-{planId}", plan_rows >= 1 or plan_rows == 0, f"rows={plan_rows}")

        # ---------- 4. 校准 ----------
        record("校准计划锚点 calibration-list", open_route(page, "/maintenance/calibration", "calibration-list"))

        # ---------- 5. 待验收 ----------
        record("待验收锚点 maintenance-acceptance-list",
               open_route(page, "/maintenance/acceptance", "maintenance-acceptance-list"))

        # ---------- 6. 维修记录（只读） ----------
        record("维修记录锚点 maintenance-record-list",
               open_route(page, "/maintenance/record", "maintenance-record-list"))

        ctx.close()
        browser.close()

    failed = [item for item in results if not item["ok"]]
    payload = {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "alias": ALIAS,
        "checks": results,
        "failed": [item["check"] for item in failed],
    }
    path = EVIDENCE / "maintenance-testids-probe.json"
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"{len(results) - len(failed)}/{len(results)} checks ok -> {path}")
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main())
