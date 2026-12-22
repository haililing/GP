# -*- coding: utf-8 -*-
"""SUT-A 界面体检：针对本轮修过的两个界面缺陷做浏览器级验证。

1) 安全检查页：检查项模板补齐后，弹窗里应出现 8 个检查项（此前 0 个，提交必被拒）。
2) 保养计划页：负责人下拉的 /people/options?purpose=plan 应返回 200 且有数据（此前 500 + 空下拉）。

同时收集 console error / pageerror，页面有 JS 报错就记下来。
用法： .venv\\Scripts\\python.exe -B scripts\\audit\\probe_a_ui.py [--port 18090]
"""
import argparse
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[2]
PWD = (ROOT / ".local" / "_admin_newpwd.txt").read_text(encoding="utf-8").strip()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=18090)
    args = ap.parse_args()
    base = f"http://127.0.0.1:{args.port}"
    errors, options_ok = [], None

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page()
        page.on("console", lambda m: errors.append(f"console.{m.type}: {m.text[:200]}") if m.type == "error" else None)
        page.on("pageerror", lambda e: errors.append(f"pageerror: {str(e)[:200]}"))

        def people_handler(response):
            nonlocal options_ok
            if "/asset/people/options" in response.url:
                try:
                    body = response.json()
                    options_ok = (response.status, body.get("code"), len(body.get("data") or []))
                except Exception:
                    options_ok = (response.status, "unparsable", 0)

        page.on("response", people_handler)

        page.goto(base + "/", wait_until="domcontentloaded", timeout=60000)
        page.wait_for_timeout(1500)
        if page.locator("input[placeholder='账号']").count():
            page.fill("input[placeholder='账号']", "admin")
            page.fill("input[placeholder='密码']", PWD)
            page.click("button:has-text('登 录')")
        page.wait_for_timeout(4000)
        print("登录后 URL:", page.url)

        # 1) 安全检查
        page.goto(base + "/asset/safety", wait_until="domcontentloaded", timeout=60000)
        page.wait_for_timeout(2500)
        if page.locator("[data-testid='safety-create']").count():
            page.click("[data-testid='safety-create']")
            page.wait_for_timeout(2000)
        items = page.locator(".checklist .check-item").count()
        print(f"安全检查弹窗检查项: {items} 个")

        # 2) 保养计划
        page.goto(base + "/maintenance/plan", wait_until="domcontentloaded", timeout=60000)
        page.wait_for_timeout(2000)
        if page.locator("[data-testid='plan-create']").count():
            page.click("[data-testid='plan-create']")
            page.wait_for_timeout(2500)
        print("保养计划 people/options:", options_ok)

        browser.close()

    print("\nconsole/page errors:", len(errors))
    for e in errors[:12]:
        print("  -", e)
    ok = items > 0 and options_ok and options_ok[1] == 200 and options_ok[2] > 0 and not errors
    print("\n结论:", "OK" if ok else "有异常")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
