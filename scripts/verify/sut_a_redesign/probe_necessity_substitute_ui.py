# -*- coding: utf-8 -*-
"""页面探针：NECESSITY 的独立替代（实验室负责人不在场时学院审批人接手）。

场景：lab_manager01 给自己负责的实验室（lab 1）申请购置 → 申请人 == 实验室负责人，
负责人不可用 → 学院审批人（appr101/dual）作为独立替代进入 NECESSITY 待办；
跨院 appr102 不得出现；页面通过后任务推进到 FUND_OWNER。

清理：按 runKey 删除单据/审批实例/预占（clean_purchase_run.py 同谓词）。
"""
from __future__ import annotations

import json
import secrets
import sys
from decimal import Decimal

PF = r"D:\GP-WebAutoTest"
sys.path.insert(0, PF)
sys.path.insert(0, PF + r"\scripts\verify\sut_a_redesign")
from playwright.sync_api import sync_playwright  # noqa: E402

from scripts.verify.sut_a_redesign.client import SutClient  # noqa: E402
from scripts.verify.sut_a_redesign.clean_purchase_run import main as clean_run  # noqa: E402

FRONT = "http://127.0.0.1:18090"
RUN = "NECSUB20261210_1536"
MARK = f"AI_AUTO_TEST_AREDESIGN_{RUN}"


def login(page, client, alias):
    page.goto(FRONT + "/index", wait_until="networkidle")
    if page.locator("input[placeholder='账号']").count():
        user, pwd = client.runtime.creds(alias)
        page.fill("input[placeholder='账号']", user)
        page.fill("input[placeholder='密码']", pwd)
        page.click("button:has-text('登 录')")
    page.wait_for_url("**/index", timeout=25000)
    page.wait_for_timeout(800)


def approval_rows(page, code):
    return page.locator("[data-testid=approval-table] .el-table__body tr", has_text=code)


def main() -> int:
    client = SutClient()
    title = f"{MARK} 独立替代必要性"
    body = {
        "title": title, "labId": 1, "purpose": f"{MARK} 页面取证：负责人自申请",
        "planDate": "2027-03-01", "fundProjectId": 1, "version": 0,
        "idempotencyKey": f"{RUN}-create-{secrets.token_hex(3)}",
        "lines": [{"itemName": f"{MARK} 设备", "quantity": 1, "unitPrice": 4500,
                   "imported": False, "controlled": False}],
    }
    status, resp = client.api_as("lab_manager01", "POST", "/asset/purchases", body)
    print("create", status, json.dumps(resp, ensure_ascii=False)[:300])
    assert status == 200 and resp.get("code") == 200, resp
    pid = int(resp["data"]["purchaseId"])
    detail = client.api_as("lab_manager01", "GET", f"/asset/purchases/{pid}")[1]["data"]
    code = detail.get("purchaseCode") or detail.get("purchaseNo")
    status, resp = client.api_as("lab_manager01", "POST", f"/asset/purchases/{pid}/submit",
                                 {"version": detail["version"],
                                  "idempotencyKey": f"{RUN}-submit-{pid}"})
    print("submit", status, json.dumps(resp, ensure_ascii=False)[:300])
    assert status == 200 and resp.get("code") == 200, resp

    tasks = {r["node_code"]: r for r in client.db_read(
        "select t.node_code,t.assignee_user_id,t.status,t.task_id from asset_approval_task t "
        "join asset_approval_instance i on i.instance_id=t.instance_id where i.business_id=%s", [pid])}
    print("tasks", tasks)
    # 负责人==申请人 → 路由期就把 NECESSITY 指派给学院审批人（独立替代），
    # 这是显式指派：其它同资格学院审批人不应再收到可执行待办。
    assert int(tasks["NECESSITY"]["assignee_user_id"] or 0) == 184, tasks["NECESSITY"]

    out = {"runKey": RUN, "purchaseId": pid, "purchaseNo": code, "checks": {}}

    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)

        def sees(alias):
            ctx = browser.new_context(viewport={"width": 1500, "height": 950})
            page = ctx.new_page()
            page.set_default_timeout(20000)
            login(page, client, alias)
            page.goto(FRONT + "/asset/approval", wait_until="domcontentloaded")
            page.wait_for_timeout(1800)
            n = approval_rows(page, code).count()
            text = approval_rows(page, code).first.inner_text() if n else ""
            ctx.close()
            return n, text

        n_appr101, text101 = sees("appr101")
        n_appr102, _ = sees("appr102")
        n_dual, text_dual = sees("dual")
        out["checks"]["appr101_sees_neccessity"] = {"rows": n_appr101, "text": text101}
        out["checks"]["appr102_cross_college"] = {"rows": n_appr102}
        out["checks"]["dual_same_college_not_assigned"] = {"rows": n_dual, "text": text_dual}
        assert n_appr101 == 1 and "实验室必要性" in text101, out["checks"]
        assert n_appr102 == 0, out["checks"]
        assert n_dual == 0, out["checks"]

        # appr101 页面通过
        ctx = browser.new_context(viewport={"width": 1500, "height": 950})
        page = ctx.new_page()
        page.set_default_timeout(20000)
        login(page, client, "appr101")
        page.goto(FRONT + "/asset/approval", wait_until="domcontentloaded")
        page.wait_for_timeout(1800)
        row = approval_rows(page, code).first
        row.locator("[data-testid=approval-approve]").first.click()
        page.wait_for_selector("[data-testid=approval-decision-form]", timeout=15000)
        page.fill("[data-testid=approval-comment]", f"{MARK} 独立替代通过")
        with page.expect_response(lambda r: "/decision" in r.url, timeout=20000) as info:
            page.locator("[data-testid=approval-submit]").first.click()
        resp = info.value
        out["checks"]["decision"] = {"status": resp.status,
                                     "body": resp.json() if resp.headers.get("content-type", "").startswith("application/json") else None}
        page.wait_for_timeout(1200)
        ctx.close()
        browser.close()

    after = client.db_read(
        "select t.node_code,t.status,t.decided_by,t.assignee_user_id from asset_approval_task t "
        "join asset_approval_instance i on i.instance_id=t.instance_id where i.business_id=%s "
        "order by t.task_id", [pid])
    out["checks"]["tasks_after"] = after
    status, resp = client.api_as("lab_manager01", "GET", f"/asset/purchases/{pid}")
    out["checks"]["final"] = {"status": resp["data"]["status"], "current": resp["data"].get("currentNode")}
    print(json.dumps(out, ensure_ascii=False, default=str, indent=2))
    ev = PF + rf"\.local\aredesign\evidence\NECSUB-{RUN}.json"
    with open(ev, "w", encoding="utf-8") as fh:
        json.dump(out, fh, ensure_ascii=False, default=str, indent=2)
    print("evidence", ev)

    ok = (out["checks"]["decision"]["status"] == 200
          and any(r["node_code"] == "NECESSITY" and r["status"] == "APPROVED"
                  and int(r["decided_by"] or 0) == 184 for r in after)
          and out["checks"]["final"]["status"] == "IN_REVIEW")
    # 清理
    sys.argv = ["clean_purchase_run.py", RUN]
    clean_run()
    left = int(client.db_scalar("select count(*) from asset_purchase where title like %s", [MARK + "%"]) or 0)
    print("leftover", left)
    return 0 if ok and left == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
