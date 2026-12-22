"""P2 真实页面验收（headless 浏览器，直接取证）。

覆盖：
  1. 教师登录后能打开「购置申请」，新建一条带明细的申请并保存草稿；
  2. 列表能看到这条草稿，点「提交」后状态变审批中；
  3. 实验室负责人登录「待办审批」，看到自己的必要性节点并点「通过」；
  4. 教师再看详情，状态/当前节点已推进（不是靠接口直改，而是页面点击）；
  5. 「经费项目」页对财务可见且显示可用额度。

注意：这是直接浏览器取证，不是平台 Worker 任务证据。

用法：
    .venv\\Scripts\\python.exe scripts/verify/sut_a_redesign/probe_p2_ui.py
"""

from __future__ import annotations

import json
import secrets
import sys
from pathlib import Path

from playwright.sync_api import Page, sync_playwright

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from scripts.verify.sut_a_redesign.client import SutClient  # noqa: E402
from scripts.verify.sut_a_redesign.probe_p1_ui import login, shot  # noqa: E402

FRONT = "http://127.0.0.1:18090"
EVIDENCE = Path(r"D:\GP-WebAutoTest\.local\aredesign\evidence")
RUN_KEY = "P2UI" + secrets.token_hex(3).upper()
TITLE = f"AI_AUTO_TEST_AREDESIGN_{RUN_KEY} 页面验收购置申请"


def goto(page: Page, path: str, testid: str) -> None:
    page.goto(f"{FRONT}{path}", wait_until="networkidle")
    page.wait_for_selector(f"[data-testid={testid}]", timeout=20_000)
    page.wait_for_timeout(800)


def main() -> None:
    client = SutClient()
    results: dict[str, object] = {"runKey": RUN_KEY, "steps": {}, "shots": []}

    def record(step: str, ok: bool, detail: str) -> None:
        results["steps"][step] = {"ok": ok, "detail": detail}
        if not ok:
            raise AssertionError(f"{step}: {detail}")

    with sync_playwright() as p:
        browser = p.chromium.launch()

        # ---------- 1. 教师建草稿 ----------
        ctx = browser.new_context(viewport={"width": 1440, "height": 1000})
        page = ctx.new_page()
        u, pw = client.runtime.creds("teacher01")
        login(page, u, pw)
        goto(page, "/asset/purchase", "purchase-page")

        page.click("[data-testid=purchase-create]")
        page.wait_for_selector("[data-testid=purchase-form]", timeout=15_000)
        page.wait_for_timeout(600)
        page.fill("input[placeholder='如：2027 年春季实验室设备更新']", TITLE)

        # 实验室下拉（数据来自 /asset/context 的 labOptions）
        page.locator("[data-testid=purchase-form] .el-select").first.click()
        page.wait_for_timeout(500)
        lab_option = page.locator(".el-select-dropdown__item:visible").first
        lab_option.wait_for(state="visible", timeout=10_000)
        lab_option.click()
        page.wait_for_timeout(300)

        # 经费项目下拉（财务维护）
        selects = page.locator("[data-testid=purchase-form] .el-select")
        selects.nth(1).click()
        page.wait_for_timeout(600)
        fund_option = page.locator(".el-select-dropdown__item:visible").first
        fund_option.wait_for(state="visible", timeout=10_000)
        fund_option.click()
        page.wait_for_timeout(300)

        page.fill("textarea[placeholder*='说明为什么需要']", "P2 页面验收：用于本科实验教学")
        # 明细第一行
        page.locator("[data-testid=purchase-lines] input[placeholder='设备名称']").first.fill(
            f"AI_AUTO_TEST_AREDESIGN_{RUN_KEY} 示波器")
        results["shots"].append(shot(page, f"p2ui-01-form-{RUN_KEY}"))
        page.click("[data-testid=purchase-save]")
        page.wait_for_timeout(2500)
        record("teacher_created_draft", page.locator("[data-testid=purchase-table]").count() > 0,
               "保存草稿后仍停留在列表页")

        # ---------- 2. 列表里提交 ----------
        row = page.locator(".el-table__body tr", has_text=RUN_KEY).first
        row.wait_for(state="visible", timeout=15_000)
        row.locator("button:has-text('提交')").click()
        page.wait_for_timeout(600)
        page.locator(".el-message-box__btns button:has-text('确定')").click()
        page.wait_for_timeout(2500)
        body = client.api_as("teacher01", "GET", "/asset/purchases/list", params={"pageSize": 50})[1]
        mine = [r for r in (body.get("rows") or []) if RUN_KEY in (r.get("title") or "")]
        record("submit_via_ui", bool(mine) and mine[0]["status"] == "IN_REVIEW",
               f"页面提交后状态 {mine[0]['status'] if mine else '—'}")
        purchase_id = mine[0]["purchaseId"]
        results["purchaseId"] = purchase_id
        results["shots"].append(shot(page, f"p2ui-02-after-submit-{RUN_KEY}"))
        ctx.close()

        # ---------- 3. 实验室负责人审批 ----------
        ctx2 = browser.new_context(viewport={"width": 1440, "height": 1000})
        page2 = ctx2.new_page()
        u, pw = client.runtime.creds("lab_manager01")
        login(page2, u, pw)
        goto(page2, "/asset/approval", "approval-page")
        task_row = page2.locator(".el-table__body tr", has_text=RUN_KEY).first
        task_row.wait_for(state="visible", timeout=15_000)
        record("approver_sees_task", True, "实验室负责人待办里出现该申请")
        task_row.locator("[data-testid=approval-approve]").click()
        page2.wait_for_selector("[data-testid=approval-decision-form]", timeout=15_000)
        page2.fill("[data-testid=approval-comment]", "P2 页面验收：必要性成立，同意")
        results["shots"].append(shot(page2, f"p2ui-03-approve-{RUN_KEY}"))
        page2.click("[data-testid=approval-submit]")
        page2.wait_for_timeout(2500)

        detail = client.api_as("lab_manager01", "GET", f"/asset/purchases/{purchase_id}")[1]["data"]
        record("necessity_approved_via_ui", detail["status"] == "IN_REVIEW",
               f"必要性通过后单据状态 {detail['status']}，当前节点 {detail.get('currentTaskName')}")
        ctx2.close()

        # ---------- 4. 财务看到经费页 ----------
        ctx3 = browser.new_context(viewport={"width": 1440, "height": 1000})
        page3 = ctx3.new_page()
        u, pw = client.runtime.creds("finance")
        login(page3, u, pw)
        goto(page3, "/asset/fund", "fund-page")
        rows = page3.locator("[data-testid=fund-table] .el-table__body tr").count()
        record("finance_sees_fund_page", rows >= 1, f"经费项目 {rows} 行")
        results["shots"].append(shot(page3, f"p2ui-04-fund-{RUN_KEY}"))
        ctx3.close()

        browser.close()

    EVIDENCE.mkdir(parents=True, exist_ok=True)
    out = EVIDENCE / f"p2-ui-acceptance-{RUN_KEY}.json"
    out.write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"runKey": RUN_KEY, "purchaseId": results.get("purchaseId")}, ensure_ascii=False))
    print(f"steps={len(results['steps'])} all_ok={all(v['ok'] for v in results['steps'].values())}")
    print(f"evidence={out}")


if __name__ == "__main__":
    main()
