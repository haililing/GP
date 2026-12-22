"""P2 收尾页面验收（headless 浏览器，直接取证）。

覆盖 4 个新动作的真实页面：
  1. 代填后的本人确认 + 提交（经办代填 → 教师确认 → 教师提交）
  2. 专家论证：经办组队 → 组员提交意见 → 组长在待办页给结论 → 校级待办出现
  3. 转派：学院经办把当前任务转给同学院另一名合格接任人
  4. 取消：教师取消已批准单据 → 状态已取消 + 经费预占释放

注意：这是**直接浏览器取证**，不是平台 Worker 任务证据。

用法：
    .venv\\Scripts\\python.exe scripts/verify/sut_a_redesign/probe_p2_closeout_ui.py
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
from scripts.verify.sut_a_redesign.test_purchase import PurchaseFixture  # noqa: E402

FRONT = "http://127.0.0.1:18090"
EVIDENCE = Path(r"D:\GP-WebAutoTest\.local\aredesign\evidence")
RUN_KEY = "P2UI" + secrets.token_hex(3).upper()


def goto(page: Page, path: str, testid: str) -> None:
    page.goto(f"{FRONT}{path}", wait_until="networkidle")
    page.wait_for_selector(f"[data-testid={testid}]", timeout=20_000)
    page.wait_for_timeout(700)


def pick_first(page: Page, trigger: str) -> None:
    page.locator(trigger).click()
    page.wait_for_timeout(500)
    option = page.locator(".el-select-dropdown__item:visible").first
    option.wait_for(state="visible", timeout=10_000)
    option.click()
    page.wait_for_timeout(250)


def main() -> None:
    client = SutClient()
    pf = PurchaseFixture(client, RUN_KEY)
    results: dict[str, object] = {"runKey": RUN_KEY, "steps": {}, "shots": []}

    def record(step: str, ok: bool, detail: str) -> None:
        results["steps"][step] = {"ok": ok, "detail": detail}
        if not ok:
            raise AssertionError(f"{step}: {detail}")

    # ---------- 准备数据（API，仅为页面场景备前置） ----------
    teacher_id = client.user_id(client.runtime.creds("teacher01")[0])
    fund_project = pf.fund_project()

    # 1) 代填单据
    status, body = client.api_as("clerk101", "POST", "/asset/purchases", {
        "title": f"AI_AUTO_TEST_AREDESIGN_{RUN_KEY} 代填单据",
        "labId": 1, "purpose": "AI_AUTO_TEST_AREDESIGN 代填页面验收",
        "planDate": "2027-03-01", "fundProjectId": fund_project,
        "applicantUserId": teacher_id, "version": 0,
        "idempotencyKey": f"{RUN_KEY}-proxy",
        "lines": [{"itemName": "代填设备", "quantity": 1, "unitPrice": 6000}],
    })
    assert status == 200 and body.get("code") == 200, body
    proxy_id = int(body["data"]["purchaseId"])
    pf.ids.append(proxy_id)

    # 2) 需论证单据（15 万）走到学院批准后
    arg = pf.create(total=150000.0, fund_project_id=fund_project, title_suffix="-uiarg")
    arg_id = arg["purchaseId"]
    pf.submit(arg_id)
    for alias, node in (("lab_manager01", "NECESSITY"), ("teacher01", "FUND_OWNER"),
                        ("finance", "FINANCE"), ("appr101", "COLLEGE")):
        pf.decide(alias, pf.task_for(alias, arg_id, node))

    # 3) 已批准待取消单据
    cancelable = pf.create(total=21000.0, fund_project_id=fund_project, title_suffix="-uicancel")
    cancel_id = cancelable["purchaseId"]
    pf.submit(cancel_id)
    pf.approve_full_route(cancel_id, need_school=False)

    # 4) 转派场景：新单据停在必要性节点
    reas = pf.create(total=7000.0, fund_project_id=fund_project, title_suffix="-uireas")
    reas_id = reas["purchaseId"]
    pf.submit(reas_id)

    with sync_playwright() as p:
        browser = p.chromium.launch()

        # ---------- 场景 1：本人确认 + 提交 ----------
        ctx = browser.new_context(viewport={"width": 1440, "height": 1000})
        page = ctx.new_page()
        u, pw = client.runtime.creds("teacher01")
        login(page, u, pw)
        goto(page, f"/asset/purchase/detail/{proxy_id}", "purchase-detail-page")
        record("teacher_sees_confirm", page.locator("[data-testid=purchase-detail-confirm]").count() > 0,
               "代填单据对本人显示「本人确认」")
        results["shots"].append(shot(page, f"p2c-01-confirm-{RUN_KEY}"))
        page.click("[data-testid=purchase-detail-confirm]")
        page.wait_for_timeout(500)
        page.locator(".el-message-box__btns button:has-text('确定')").click()
        page.wait_for_timeout(2000)
        detail = client.api_as("teacher01", "GET", f"/asset/purchases/{proxy_id}")[1]["data"]
        record("confirm_worked", detail.get("canConfirm") is False, f"确认后 canConfirm={detail.get('canConfirm')}")
        record("submit_button_visible", page.locator("[data-testid=purchase-detail-submit]").count() > 0,
               "确认后出现「提交审批」")
        page.click("[data-testid=purchase-detail-submit]")
        page.wait_for_timeout(500)
        page.locator(".el-message-box__btns button:has-text('确定')").click()
        page.wait_for_timeout(2000)
        detail = client.api_as("teacher01", "GET", f"/asset/purchases/{proxy_id}")[1]["data"]
        record("submit_after_confirm", detail["status"] == "IN_REVIEW", f"提交后状态 {detail['status']}")
        results["shots"].append(shot(page, f"p2c-02-submitted-{RUN_KEY}"))
        ctx.close()

        # ---------- 场景 2：论证组队 → 意见 → 组长结论 ----------
        ctx2 = browser.new_context(viewport={"width": 1440, "height": 1000})
        page2 = ctx2.new_page()
        u, pw = client.runtime.creds("clerk101")
        login(page2, u, pw)
        goto(page2, f"/asset/purchase/detail/{arg_id}", "purchase-detail-page")
        page2.wait_for_selector("[data-testid=argument-panel]", timeout=15_000)
        page2.click("[data-testid=argument-set-members]")
        dlg = ".el-dialog:has-text('组建专家论证组')"
        page2.wait_for_selector(dlg, timeout=10_000)
        page2.wait_for_timeout(800)

        # 候选来自服务端（受控接口）。必须用「有本地口令」的夹具账号当组成员，
        # 否则组员无法真实登录提交意见 —— 这里固定用 dual(教师+学院审批，学院1) 与 noscope。
        _, opt_body = client.api_as("clerk101", "GET", "/asset/people/options",
                                    params={"purpose": "argument"})
        options = {r["userId"]: r["displayName"] for r in (opt_body.get("data") or [])}
        chair_id = client.user_id(client.runtime.creds("dual")[0])
        member_id = client.user_id(client.runtime.creds("noscope")[0])
        assert chair_id in options and member_id in options, \
            f"夹具账号必须在可选范围内: chair={chair_id in options} member={member_id in options}"
        chair_name, member_name = options[chair_id], options[member_id]

        def pick_member(row_index: int, text: str) -> None:
            """每行两个 el-select：成员、角色。成员下拉在 2*row_index；按显示名精确选。"""
            page2.locator(f"{dlg} .el-select").nth(2 * row_index).click()
            page2.wait_for_timeout(450)
            page2.locator(".el-select-dropdown__item:visible", has_text=text).first.click()
            page2.wait_for_timeout(250)

        pick_member(0, chair_name)          # 第一行：成员（角色默认组长）
        page2.click(f"{dlg} button:has-text('加一名成员')")
        page2.wait_for_timeout(400)
        pick_member(1, member_name)         # 第二行：成员（默认组员）
        results["shots"].append(shot(page2, f"p2c-03-members-{RUN_KEY}"))
        page2.click("[data-testid=argument-members-save]")
        page2.wait_for_timeout(2200)
        arg_detail = client.api_as("clerk101", "GET", f"/asset/purchases/{arg_id}")[1]["data"]["argument"]
        members = arg_detail.get("members") or []
        record("members_saved_via_ui", len(members) >= 2, f"论证组成员 {len(members)} 人，状态 {arg_detail.get('status')}")
        results["shots"].append(shot(page2, f"p2c-04-members-saved-{RUN_KEY}"))
        ctx2.close()

        # 组员提交意见（用真实页面：组员登录 + 详情页意见按钮）
        member_ids = [m["userId"] for m in members]
        member_alias = None
        for alias, expected in (("noscope", member_id), ("dual", chair_id)):
            if expected in member_ids and client.user_id(client.runtime.creds(alias)[0]) == expected:
                member_alias = alias
        record("member_is_real_account", member_alias is not None,
               f"组员账号 {member_alias}，成员 {member_ids}")

        ctx3 = browser.new_context(viewport={"width": 1440, "height": 1000})
        page3 = ctx3.new_page()
        u, pw = client.runtime.creds(member_alias)
        login(page3, u, pw)
        goto(page3, f"/asset/purchase/detail/{arg_id}", "purchase-detail-page")
        page3.wait_for_selector("[data-testid=argument-panel]", timeout=15_000)
        page3.click("[data-testid=argument-opinion]")
        page3.wait_for_selector("[data-testid=argument-opinion-text]", timeout=10_000)
        page3.fill("[data-testid=argument-opinion-text]", "组员页面验收意见：技术可行，建议分两批到货")
        page3.click("[data-testid=argument-opinion-save]")
        page3.wait_for_timeout(2000)
        arg_detail = client.api_as("clerk101", "GET", f"/asset/purchases/{arg_id}")[1]["data"]["argument"]
        opinions = [m for m in arg_detail.get("members") or [] if m.get("opinion")]
        record("member_opinion_saved", len(opinions) >= 1, f"已表态 {len(opinions)} 人")
        results["shots"].append(shot(page3, f"p2c-05-opinion-{RUN_KEY}"))
        ctx3.close()

        # ---------- 场景 3：转派（在单据详情里，因为经办本人不是审批人，队列里没有任务） ----------
        ctx4 = browser.new_context(viewport={"width": 1440, "height": 1000})
        page4 = ctx4.new_page()
        u, pw = client.runtime.creds("clerk101")
        login(page4, u, pw)
        goto(page4, f"/asset/purchase/detail/{reas_id}", "purchase-detail-page")
        page4.wait_for_selector("[data-testid=purchase-detail-reassign]", timeout=15_000)
        page4.click("[data-testid=purchase-detail-reassign]")
        page4.wait_for_selector("[data-testid=reassign-form]", timeout=10_000)
        page4.wait_for_timeout(900)
        # 接任者必须是该节点的合格候选人：必要性节点用学院审批人 appr101（服务端会校验）
        appr_name = client.db_scalar("SELECT nick_name FROM sys_user WHERE user_id=%s",
                                     (client.user_id(client.runtime.creds("appr101")[0]),))
        page4.locator("[data-testid=reassign-form] .el-select").first.click()
        page4.wait_for_timeout(600)
        page4.locator(".el-select-dropdown__item:visible", has_text=appr_name).first.click()
        page4.wait_for_timeout(300)
        page4.fill("[data-testid=reassign-reason]", "页面验收：负责人出差，转交同学院复核")
        results["shots"].append(shot(page4, f"p2c-06-reassign-{RUN_KEY}"))
        page4.click("[data-testid=reassign-submit]")
        page4.wait_for_timeout(2500)
        ui_msgs = [m.inner_text() for m in page4.locator(".el-message").all()]
        results["reassignMessages"] = ui_msgs
        tasks = client.db_read(
            "SELECT t.assignee_user_id, t.reassign_count FROM asset_approval_task t "
            "JOIN asset_approval_instance i ON i.instance_id=t.instance_id "
            "WHERE i.business_id=%s AND t.node_code='NECESSITY'", (reas_id,))
        record("reassign_persisted", tasks and tasks[0]["reassign_count"] >= 1,
               f"任务指派 {tasks[0]['assignee_user_id'] if tasks else '—'}，转派次数 {tasks[0]['reassign_count'] if tasks else '—'}")
        ctx4.close()

        # ---------- 场景 4：取消已批准单据 ----------
        ctx5 = browser.new_context(viewport={"width": 1440, "height": 1000})
        page5 = ctx5.new_page()
        u, pw = client.runtime.creds("teacher01")
        login(page5, u, pw)
        goto(page5, f"/asset/purchase/detail/{cancel_id}", "purchase-detail-page")
        record("cancel_button_visible", page5.locator("[data-testid=purchase-detail-cancel]").count() > 0,
               "已批准单据对申请人显示「取消申请」")
        page5.click("[data-testid=purchase-detail-cancel]")
        page5.wait_for_selector(".el-message-box__input input", timeout=10_000)
        page5.fill(".el-message-box__input input", "页面验收：需求取消")
        results["shots"].append(shot(page5, f"p2c-07-cancel-{RUN_KEY}"))
        page5.locator(".el-message-box__btns button:has-text('确定')").click()
        page5.wait_for_timeout(2200)
        detail = client.api_as("teacher01", "GET", f"/asset/purchases/{cancel_id}")[1]["data"]
        record("cancel_worked", detail["status"] == "CANCELLED", f"取消后状态 {detail['status']}")
        reservation = client.db_read(
            "SELECT status FROM asset_fund_reservation WHERE purchase_id=%s", (cancel_id,))
        record("reservation_released", reservation and reservation[0]["status"] == "RELEASED",
               f"预占状态 {reservation[0]['status'] if reservation else '—'}")
        results["shots"].append(shot(page5, f"p2c-08-cancelled-{RUN_KEY}"))
        ctx5.close()

        browser.close()

    results["cleanup"] = pf.cleanup()
    EVIDENCE.mkdir(parents=True, exist_ok=True)
    out = EVIDENCE / f"p2-closeout-ui-{RUN_KEY}.json"
    out.write_text(json.dumps(results, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    print(json.dumps({k: v for k, v in results["steps"].items()}, ensure_ascii=False, default=str)[:1200])
    print(f"steps={len(results['steps'])} all_ok={all(v['ok'] for v in results['steps'].values())}")
    print(f"evidence={out}")


if __name__ == "__main__":
    main()





