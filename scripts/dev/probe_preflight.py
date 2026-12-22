"""提交前预检在界面上真的挡得住：红项禁提交，黄项放行但说明。

后端规则由 `tests/test_preflight.py` 的 11 条覆盖；这里验的是**前端有没有把它当回事**——
最容易出现的退化是"预检算出来了，按钮照样能点"，那样这功能等于不存在。

做法：临时造一条没有步骤的用例（必然 FU NO_STEPS 阻断），验按钮禁用；
再换成只有提醒的用例（#98 未分板块），验按钮恢复可用。跑完删掉临时用例。

用法：`.venv\\Scripts\\python.exe scripts\\dev\\probe_preflight.py`
"""

from __future__ import annotations

import argparse
import json
import secrets
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from playwright.sync_api import sync_playwright  # noqa: E402

PLATFORM = "http://127.0.0.1:5100"
SHOTS = ROOT / ".local/shots"
MARK = "AUTO_PROBE_PREFLIGHT_"


def build_broken_case(client, headers, project_id):
    """一条没有步骤的用例：预检必然报 NO_STEPS。"""
    name = MARK + secrets.token_hex(3)
    case = client.post(
        "/api/v1/test-cases", json={"project_id": project_id, "name": name}, headers=headers
    ).json["data"]
    return case


def pick_case(page, name):
    page.locator(".run-box .el-select").first.click()
    page.wait_for_timeout(500)
    page.locator(f'.el-select-dropdown__item:has-text("{name}")').first.click()
    page.wait_for_timeout(1200)
    page.keyboard.press("Escape")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--project", type=int, default=17)
    parser.add_argument("--warn-case", default="034·写链路·借用审批通过")
    args = parser.parse_args()

    cfg = json.loads((ROOT / ".local/config.json").read_text(encoding="utf-8"))
    creds = json.loads((ROOT / ".local/credentials.json").read_text(encoding="utf-8"))["admin"]
    from platform_app.factory import ROOT as APP_ROOT, create_app
    from platform_app.models import CaseVersion, TestCase, TestCaseStep, db

    app = create_app(
        {"SQLALCHEMY_DATABASE_URI": cfg["database_url"], "STORAGE_ROOT": str(APP_ROOT / ".local/storage")}
    )
    client = app.test_client()
    token = client.post("/api/v1/auth/login", json=creds).json["data"]["access_token"]
    headers = {"Authorization": "Bearer " + token}
    SHOTS.mkdir(parents=True, exist_ok=True)
    verdict = []
    case = None
    try:
        case = build_broken_case(client, headers, args.project)
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            page = browser.new_page(viewport={"width": 1600, "height": 1100})
            try:
                page.goto(PLATFORM, wait_until="domcontentloaded", timeout=30000)
                page.fill('input[placeholder="请输入平台账号"]', creds["username"])
                page.fill('input[placeholder="请输入平台密码"]', creds["password"])
                page.click('button[type="submit"]:has-text("登录")')
                page.wait_for_selector(".project-rail", timeout=30000)
                page.locator('input[placeholder*="搜索项目"]').first.fill(f"#{args.project}")
                page.wait_for_timeout(600)
                page.locator(f'.project-item:has-text("#{args.project}")').first.click()
                page.wait_for_timeout(1200)
                page.locator('nav.stage-nav .stage-pill:has-text("执行")').first.click()
                page.wait_for_timeout(1000)

                # ① 坏用例：应出现阻断 + 提交按钮禁用
                pick_case(page, case["name"])
                blocked = page.locator(".preflight .el-tag:has-text('阻断')").count()
                submit_disabled = page.locator('.run-box button:has-text("提交执行")').first.is_disabled()
                verdict.append(("坏用例显示阻断", blocked, blocked > 0))
                verdict.append(("阻断时提交按钮禁用", submit_disabled, submit_disabled))
                message = page.locator(".preflight-list li.block .pf-message").first.inner_text()
                fix = page.locator(".preflight-list li.block .pf-fix").first.inner_text()
                verdict.append(("阻断项带修法", fix.strip().startswith("→"), bool(message.strip() and fix.strip())))
                page.screenshot(path=str(SHOTS / "preflight-01-blocked.png"))

                # ② 换一条只有提醒的用例：提示存在，但按钮可用
                page.locator(".run-box .el-select").first.click()
                page.wait_for_timeout(400)
                # 取消选中：点下拉里那条已选项（拼字符串要成对引号，否则 Playwright 报 CSS 解析错）
                page.locator(
                    '.el-select-dropdown__item:has-text("%s")' % case["name"]
                ).first.click()
                page.wait_for_timeout(400)
                page.keyboard.press("Escape")
                page.wait_for_timeout(600)
                pick_case(page, args.warn_case)
                warn_tag = page.locator(".preflight .el-tag:has-text('提醒')").count()
                can_submit = not page.locator('.run-box button:has-text("提交执行")').first.is_disabled()
                verdict.append(("只有提醒时不禁用", f"提醒{warn_tag} / 可提交{can_submit}", can_submit))
                page.screenshot(path=str(SHOTS / "preflight-02-warn.png"))
            finally:
                browser.close()
    finally:
        with app.app_context():
            for row in db.session.scalars(
                db.select(TestCase).where(TestCase.name.like(MARK + "%"))
            ).all():
                db.session.execute(db.delete(CaseVersion).where(CaseVersion.case_id == row.id))
                db.session.execute(db.delete(TestCaseStep).where(TestCaseStep.case_id == row.id))
                db.session.delete(row)
            db.session.commit()

    print("\n=== 提交前预检（P4） ===")
    for name, value, ok in verdict:
        print(f"  [{'OK ' if ok else 'FAIL'}] {name}: {value}")
    return 0 if all(ok for _, _, ok in verdict) else 1


if __name__ == "__main__":
    raise SystemExit(main())
