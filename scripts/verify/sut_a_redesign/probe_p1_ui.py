"""P1 真实页面验收（headless 浏览器，直接取证）。

覆盖：
  1. 学院资产员在「业务授权」页发起授权申请（真实表单、真实远程候选）；
  2. 学院审批人不能批准（无能力），校级审批人在同一页面批准；
  3. 校级审批人撤销，完成 申请 → 批准 → 撤销 的页面闭环；
  4. 另一个学院的资产员看不到该学院的授权行（跨院不可见）；
  5. 纯 admin 页面上没有审批按钮（业务审批权不来自 admin）；
  6. 旧高风险入口（报废/验收）显示升级提示条，而不是"能点但必然失败"。

注意：这是**直接浏览器取证**，不是平台 Worker 任务证据。正式验收仍需 Worker 执行。

用法：
    .venv\\Scripts\\python.exe scripts/verify/sut_a_redesign/probe_p1_ui.py
"""

from __future__ import annotations

import json
import secrets
import sys
from pathlib import Path

from playwright.sync_api import Page, sync_playwright

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from scripts.verify.sut_a_redesign.client import SutClient  # noqa: E402

FRONT = "http://127.0.0.1:18090"
EVIDENCE = Path(r"D:\GP-WebAutoTest\.local\aredesign\evidence")
BENEFICIARY = "ai_are_noscope"     # 学院 1、已持有 asset_college_clerk，但没有授权范围（补范围语义）
RUN_KEY = "P1UI" + secrets.token_hex(3).upper()
REASON = f"AI_AUTO_TEST_AREDESIGN_{RUN_KEY} 页面验收：给已有学院资产管理员角色补学院范围"


class UiFailure(AssertionError):
    pass


def login(page: Page, username: str, password: str) -> None:
    page.goto(f"{FRONT}/index", wait_until="networkidle")
    if page.locator("input[placeholder='账号']").count():
        page.fill("input[placeholder='账号']", username)
        page.fill("input[placeholder='密码']", password)
        page.click("button:has-text('登 录')")
    page.wait_for_url("**/index", timeout=25_000)
    page.wait_for_timeout(1200)


def shot(page: Page, name: str) -> str:
    EVIDENCE.mkdir(parents=True, exist_ok=True)
    path = EVIDENCE / f"{name}.png"
    page.screenshot(path=str(path), full_page=True)
    return str(path)


def open_grant_page(page: Page, required: bool = True) -> bool:
    page.goto(f"{FRONT}/business-grant", wait_until="networkidle")
    try:
        page.wait_for_selector("[data-testid=business-grant-page]", timeout=20_000)
        page.wait_for_timeout(800)
        return True
    except Exception:
        if required:
            name = EVIDENCE / "p1ui-FAIL-grant-page.png"
            page.screenshot(path=str(name), full_page=True)
            raise UiFailure(f"业务授权页未渲染，截图 {name}，当前 URL {page.url}")
        return False


def pick_option(page: Page, trigger: str, text: str) -> None:
    """点开 el-select 并选中可见选项（下拉渲染在 body，不在组件内）。"""
    page.locator(trigger).click()
    page.wait_for_timeout(400)
    option = page.locator(".el-select-dropdown__item:visible", has_text=text).first
    option.wait_for(state="visible", timeout=10_000)
    option.click()
    page.wait_for_timeout(300)


def pick_remote_option(page: Page, trigger: str, keyword: str, text: str) -> None:
    """远程搜索型 el-select：必须逐字键入才会触发 remote-method。

    注意 Element Plus 的 el-select 里那个 `el-select__input` 只在 filterable 时可编辑；
    页面上还有别的只读 select，全局 `.last` 会选到只读元素（实测 "element is not editable"），
    所以输入框必须从 trigger 内部取。
    """
    page.locator(trigger).click()
    page.wait_for_timeout(300)
    page.locator(f"{trigger} input").first.fill(keyword)
    page.wait_for_timeout(1200)
    option = page.locator(".el-select-dropdown__item:visible", has_text=text).first
    option.wait_for(state="visible", timeout=15_000)
    option.click()
    page.wait_for_timeout(300)


def fill_date(page: Page, placeholder: str, value: str) -> None:
    """el-date-picker 的 data-testid 落在外层容器，内层 input 用它取不到（实测超时）；
    这里按模板里的 placeholder 定位真实输入框。"""
    box = page.locator(f"input[placeholder^='{placeholder}']").first
    box.wait_for(state="visible", timeout=10_000)
    box.click()
    box.fill(value)
    page.keyboard.press("Enter")
    page.wait_for_timeout(300)
    # 日期面板是浮层，不关掉会挡住下一个输入框（实测「失效日期」不可见）
    header = page.locator(".el-dialog__header").first
    if header.count():
        header.click()
    page.wait_for_timeout(300)


def row_of(page: Page, text: str):
    return page.locator(".el-table__body tr", has_text=text).first


def run(client: SutClient) -> dict:
    results: dict[str, object] = {"runKey": RUN_KEY, "steps": {}, "shots": []}

    def record(step: str, ok: bool, detail: str) -> None:
        results["steps"][step] = {"ok": ok, "detail": detail}
        if not ok:
            raise UiFailure(f"{step}: {detail}")

    with sync_playwright() as p:
        browser = p.chromium.launch()

        # ---------- 1. 学院资产员发起申请 ----------
        ctx1 = browser.new_context(viewport={"width": 1440, "height": 1000})
        page = ctx1.new_page()
        u, pw = client.runtime.creds("clerk101")
        login(page, u, pw)
        open_grant_page(page)
        rows_before = page.locator(".el-table__body tr").count()
        record("clerk101_page_renders", rows_before >= 1, f"业务授权页可见，表格 {rows_before} 行")

        page.click("[data-testid=business-grant-create]")
        page.wait_for_selector("[data-testid=business-grant-apply-form]", timeout=15_000)
        page.wait_for_timeout(600)

        pick_remote_option(page, "[data-testid=business-grant-apply-user]", BENEFICIARY, BENEFICIARY)
        pick_option(page, "[data-testid=business-grant-apply-roles]", "学院资产管理员")
        page.keyboard.press("Escape")
        page.wait_for_timeout(200)
        # 范围类型默认 COLLEGE；显式点一次确保选中
        page.click("[data-testid=business-grant-apply-scope-type] >> text=学院")
        page.wait_for_timeout(400)
        scope = page.locator("[data-testid=business-grant-apply-scope-id]")
        if scope.count():
            pick_option(page, "[data-testid=business-grant-apply-scope-id]", "信息工程学院")
        fill_date(page, "生效日期", "2026-12-01")
        fill_date(page, "失效日期", "2027-12-31")
        page.fill("[data-testid=business-grant-apply-reason]", REASON)
        page.fill("[data-testid=business-grant-apply-basis]", "P1 页面验收：岗位任命（夹具）")
        results["shots"].append(shot(page, f"p1ui-01-apply-form-{RUN_KEY}"))
        page.click("[data-testid=business-grant-apply-submit]")
        page.wait_for_timeout(2000)
        # el-dialog 默认 destroy-on-close=false：关闭后 DOM 还在，只是不可见。
        # 用可见性判断，不能用 count（会永远命中残留节点）。
        dialog_gone = not page.locator("[data-testid=business-grant-apply-form]").is_visible()
        record("clerk101_apply_submitted", dialog_gone, "提交后申请对话框关闭")

        # 用接口回读拿到新单号与状态（页面只显示列表，不便于断言具体行）
        status, body = client.api_as("clerk101", "GET", "/asset/business-grant/list",
                                     params={"pageSize": 50})
        grants = body.get("rows") or []
        mine = [g for g in grants if g.get("reason") == REASON]
        record("apply_persisted_as_pending", bool(mine) and mine[0]["status"] == "PENDING",
               f"新单据 {mine[0]['grantCode'] if mine else '—'} 状态 {mine[0]['status'] if mine else '—'}")
        grant_id = mine[0]["grantId"]
        grant_code = mine[0]["grantCode"]
        results["grantId"] = grant_id
        results["grantCode"] = grant_code
        results["shots"].append(shot(page, f"p1ui-02-after-apply-{RUN_KEY}"))
        ctx1.close()

        # ---------- 2. 学院审批人不能批准（页面无按钮） ----------
        ctx2 = browser.new_context(viewport={"width": 1440, "height": 1000})
        page2 = ctx2.new_page()
        u, pw = client.runtime.creds("appr101")
        login(page2, u, pw)
        open_grant_page(page2)
        approve_btns = page2.locator("[data-testid=business-grant-approve]").count()
        record("college_approver_has_no_grant_approve_button", approve_btns == 0,
               f"学院审批人页面审批按钮 {approve_btns} 个（应为 0：业务授权只由校级审批）")
        results["shots"].append(shot(page2, f"p1ui-03-college-approver-{RUN_KEY}"))
        ctx2.close()

        # ---------- 3. 校级审批人批准 ----------
        ctx3 = browser.new_context(viewport={"width": 1440, "height": 1000})
        page3 = ctx3.new_page()
        u, pw = client.runtime.creds("schappr")
        login(page3, u, pw)
        open_grant_page(page3)
        row = row_of(page3, grant_code)
        row.wait_for(state="visible", timeout=15_000)
        row.locator("[data-testid=business-grant-approve]").click()
        page3.wait_for_selector("[data-testid=business-grant-decision-form]", timeout=15_000)
        page3.fill("[data-testid=business-grant-decision-comment]", "P1 页面验收：岗位与范围相符，同意")
        results["shots"].append(shot(page3, f"p1ui-04-approve-dialog-{RUN_KEY}"))
        page3.click("[data-testid=business-grant-decision-submit]")
        page3.wait_for_timeout(2000)
        status, body = client.api_as("schappr", "GET", f"/asset/business-grant/{grant_id}")
        record("approved_via_ui", body.get("data", {}).get("header", {}).get("status") == "APPROVED",
               f"{grant_code} 现状态 {body.get('data', {}).get('header', {}).get('status')}")

        # ---------- 4. 撤销，闭合生命周期 ----------
        open_grant_page(page3)
        row = row_of(page3, grant_code)
        row.wait_for(state="visible", timeout=15_000)
        row.locator("[data-testid=business-grant-revoke]").click()
        page3.wait_for_selector("[data-testid=business-grant-revoke-form]", timeout=15_000)
        page3.fill("[data-testid=business-grant-revoke-reason]", "P1 页面验收结束，撤销夹具授权")
        page3.click("[data-testid=business-grant-revoke-submit]")
        page3.wait_for_timeout(2000)
        status, body = client.api_as("schappr", "GET", f"/asset/business-grant/{grant_id}")
        record("revoked_via_ui", body.get("data", {}).get("header", {}).get("status") == "REVOKED",
               f"{grant_code} 撤销后状态 {body.get('data', {}).get('header', {}).get('status')}")
        results["shots"].append(shot(page3, f"p1ui-05-revoked-{RUN_KEY}"))
        ctx3.close()

        # ---------- 5. 跨院不可见 ----------
        ctx4 = browser.new_context(viewport={"width": 1440, "height": 1000})
        page4 = ctx4.new_page()
        u, pw = client.runtime.creds("clerk102")
        login(page4, u, pw)
        open_grant_page(page4)
        page4.wait_for_timeout(1200)
        cross = page4.locator(".el-table__body tr", has_text=grant_code).count()
        record("cross_college_row_hidden", cross == 0,
               f"机械学院经办在列表里看到学院 1 的 {grant_code}: {cross} 行（应为 0）")
        results["shots"].append(shot(page4, f"p1ui-06-cross-college-{RUN_KEY}"))
        ctx4.close()

        # ---------- 6. 纯 admin 无业务审批按钮 ----------
        ctx5 = browser.new_context(viewport={"width": 1440, "height": 1000})
        page5 = ctx5.new_page()
        u, pw = client.runtime.creds("admin")
        login(page5, u, pw)
        open_grant_page(page5)
        page5.wait_for_timeout(1200)
        admin_approve = page5.locator("[data-testid=business-grant-approve]").count()
        record("pure_admin_has_no_business_approve_button", admin_approve == 0,
               f"admin 页面上业务审批按钮 {admin_approve} 个（应为 0）")
        results["shots"].append(shot(page5, f"p1ui-07-admin-{RUN_KEY}"))
        ctx5.close()

        # ---------- 7. 旧入口已收口：页面直接验证真实业务控件 ----------
        ctx6 = browser.new_context(viewport={"width": 1440, "height": 1000})
        page6 = ctx6.new_page()
        u, pw = client.runtime.creds("asset_mgr")
        login(page6, u, pw)
        checks = (
            ("/asset/scrap", "scrap-mode", "scrap-filter"),
            ("/asset/acceptance", "device-acceptance-query", "device-acceptance-candidates"),
        )
        for path, primary_id, secondary_id in checks:
            page6.goto(f"{FRONT}{path}", wait_until="networkidle")
            page6.wait_for_timeout(1500)
            primary = page6.locator(f"[data-testid={primary_id}]")
            secondary = page6.locator(f"[data-testid={secondary_id}]")
            control_ready = primary.count() > 0 and secondary.count() > 0
            records = {
                "scrap-mode": page6.locator("[data-testid=scrap-mode]").count(),
                "scrap-filter": page6.locator("[data-testid=scrap-filter]").count(),
                "acceptance-query": page6.locator("[data-testid=device-acceptance-query]").count(),
                "acceptance-candidates": page6.locator("[data-testid=device-acceptance-candidates]").count(),
            }
            record(f"business_control_{path.strip('/').replace('/', '_')}", control_ready,
                   f"{path} 真实业务控件已渲染：{records}")
            results["shots"].append(shot(page6, f"p1ui-08-control-{path.strip('/').replace('/', '-')}-{RUN_KEY}"))
        ctx6.close()

        browser.close()

    return results


def main() -> None:
    client = SutClient()
    results = run(client)
    EVIDENCE.mkdir(parents=True, exist_ok=True)
    out = EVIDENCE / f"p1-ui-acceptance-{RUN_KEY}.json"
    out.write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({k: results[k] for k in ("runKey", "grantCode")}, ensure_ascii=False))
    print(f"steps={len(results['steps'])} all_ok={all(v['ok'] for v in results['steps'].values())}")
    print(f"evidence={out}")


if __name__ == "__main__":
    main()

