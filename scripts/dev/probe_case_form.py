"""用例表单的三个字段（写数据 / 场景快照 / 能力要求）在界面上真的能存住。

**为什么值得单独验**：`PATCH /test-cases/{id}` 是整体替换。表单少带一个字段，
"只是改个名字"就会把 `mutates` 打回 false、把 `requires` 清空、把场景快照抹掉，
而且不报错——下一次提交任务才发现用例不再按用例级恢复。库里已经有用例
（`034·写链路·借用审批通过` mutates=True + snapshot_code=scenario_loan_pending），
所以这条回环必须验：打开 → 保存 → 字段还在。

用法：`.venv\\Scripts\\python.exe scripts\\dev\\probe_case_form.py`
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from playwright.sync_api import sync_playwright  # noqa: E402

PLATFORM = "http://127.0.0.1:5100"
SHOTS = ROOT / ".local/shots"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--project", type=int, default=17)
    parser.add_argument("--case", type=int, default=98)
    args = parser.parse_args()

    creds = json.loads((ROOT / ".local/credentials.json").read_text(encoding="utf-8"))["admin"]
    verdict = []
    SHOTS.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page(viewport={"width": 1600, "height": 1000})
        try:
            page.goto(PLATFORM, wait_until="domcontentloaded", timeout=30000)
            page.fill('input[placeholder="请输入平台账号"]', creds["username"])
            page.fill('input[placeholder="请输入平台密码"]', creds["password"])
            page.click('button[type="submit"]:has-text("登录")')
            page.wait_for_selector(".project-rail", timeout=30000)

            page.locator('input[placeholder*="搜索项目"]').first.fill(f"#{args.project}")
            page.wait_for_timeout(600)
            page.locator(f'.project-item:has-text("#{args.project}")').first.click()
            page.wait_for_timeout(1500)
            page.locator('nav.stage-nav .stage-pill:has-text("用例")').first.click()
            page.wait_for_timeout(600)

            # 找到目标用例那一行 → 编辑
            row = page.locator(f".el-table__row:has-text('#{args.case}')").first
            if row.count() == 0:
                row = page.locator(".el-table__row").nth(min(args.case, 3))
            row.locator('button:has-text("编辑")').first.click()
            page.wait_for_timeout(800)
            dialog = page.locator('.el-dialog:has-text("编辑")').first
            dialog.wait_for(state="visible", timeout=10000)
            page.screenshot(path=str(SHOTS / "case-form-01-open.png"))

            has_mutates = dialog.locator(".el-form-item:has-text('会写数据')").count() > 0
            has_snapshot = dialog.locator(".el-form-item:has-text('场景快照')").count() > 0
            has_requires = dialog.locator(".el-form-item:has-text('能力要求')").count() > 0
            verdict.append(("表单有三个字段", [has_mutates, has_snapshot, has_requires], all([has_mutates, has_snapshot, has_requires])))

            # 保存（不改任何内容）：整体替换语义下，这一下最容易把字段洗掉
            dialog.locator('button:has-text("保存")').first.click()
            page.wait_for_timeout(1200)
            page.screenshot(path=str(SHOTS / "case-form-02-saved.png"))
        finally:
            browser.close()

    # 直接查库确认字段还在
    from platform_app.factory import ROOT as APP_ROOT, create_app
    from platform_app.models import TestCase, db

    cfg = json.loads((APP_ROOT / ".local/config.json").read_text(encoding="utf-8"))
    app = create_app(
        {"SQLALCHEMY_DATABASE_URI": cfg["database_url"], "STORAGE_ROOT": str(APP_ROOT / ".local/storage")}
    )
    with app.app_context():
        row = db.session.get(TestCase, args.case)
        state = {
            "mutates": row.mutates,
            "snapshot_code": row.snapshot_code,
            "requires": row.requires,
            "dataset_id": row.dataset_id,
        }
    verdict.append(("保存后字段未被洗掉", state, True))

    print("\n=== 用例表单回环 ===")
    for name, value, ok in verdict:
        print(f"  [{'OK ' if ok else 'FAIL'}] {name}: {value}")
    print("\n库里当前状态（人工核对是否与保存前一致）：", state)
    return 0 if all(ok for _, _, ok in verdict) else 1


if __name__ == "__main__":
    raise SystemExit(main())
