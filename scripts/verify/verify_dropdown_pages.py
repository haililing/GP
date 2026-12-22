# -*- coding: utf-8 -*-
"""验证 8 个页面的设备下拉改成远程搜索后：页面能开、无运行错误、能按编号搜到设备。

用法： .venv\\Scripts\\python.exe -B scripts\\verify\\verify_dropdown_pages.py
"""
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(r"D:\GP-WebAutoTest")
BASE = "http://127.0.0.1:18090"
PWD = (ROOT / ".local" / "_admin_newpwd.txt").read_text(encoding="utf-8").strip().splitlines()[0].strip()

# (路由, 打开弹窗的 testid 或 None, 设备下拉 testid)
PAGES = [
    ("/asset/scrap", "scrap-create", "scrap-form-device"),
    ("/asset/safety", "safety-create", "safety-form-device"),
    ("/asset/technical", None, "device-technical-device"),
    ("/asset/acceptance", "device-acceptance-create", "device-acceptance-device"),
    ("/asset/custody", None, "device-custody-device"),
    ("/asset/transfer", "phase2-transfer-open", "transfer-form-device"),
    # 2026-12-05 补：这两页当时漏改，仍是 pageSize:500 一次拉全量（556 台在用设备里 356 台选不到）
    ("/maintenance/calibration", "calibration-create", "calibration-form-device"),
    ("/maintenance/plan", "plan-create", "plan-form-device"),
]
# 2020-DZ-0001 是 device_id=1，按 device_id desc 排在 556 台在用设备的最后一页 ——
# 只有远程搜索真发了请求才可能搜到（本地过滤的候选页里没有它）。
NEEDLE = "2020-DZ-0001"
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append((name, bool(ok), detail))
    print(f"  {'OK ' if ok else 'BAD'} {name:<48}{detail}")


def main():
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        ctx = browser.new_context(viewport={"width": 1500, "height": 950})
        page = ctx.new_page()
        errs = []

        page.on("console", lambda m: errs.append(m.text[:180]) if m.type == "error" else None)
        page.on("pageerror", lambda e: errs.append("pageerror: " + str(e)[:180]))

        page.goto(BASE + "/", wait_until="domcontentloaded", timeout=60000)
        page.wait_for_timeout(1500)
        page.fill("input[placeholder='账号']", "admin")
        page.fill("input[placeholder='密码']", PWD)
        page.click("button:has-text('登 录')")
        page.wait_for_timeout(4000)
        if page.locator(".el-message-box").count():
            try:
                page.get_by_role("button", name="取消").first.click(timeout=3000)
            except Exception:
                pass
            page.wait_for_timeout(500)

        for route, open_tid, select_tid in PAGES:
            errs.clear()
            page.goto(BASE + route, wait_until="domcontentloaded", timeout=45000)
            page.wait_for_timeout(2200)
            if page.locator(".el-message-box").count():
                try:
                    page.get_by_role("button", name="取消").first.click(timeout=2000)
                except Exception:
                    pass
                page.wait_for_timeout(400)

            if open_tid:
                btn = page.locator(f'[data-testid="{open_tid}"]')
                if btn.count():
                    btn.first.scroll_into_view_if_needed()
                    btn.first.click()
                    page.wait_for_timeout(1000)
                else:
                    check(f"{route} 打开按钮 {open_tid}", False, "按钮不存在")
                    continue

            sel = page.locator(f'[data-testid="{select_tid}"]')
            if not sel.count():
                check(f"{route} 设备下拉存在", False, f"select={sel.count()} errs={errs[:1]}")
                continue

            sel.first.scroll_into_view_if_needed()
            sel.first.click()
            page.wait_for_timeout(1000)
            initial = page.locator(".el-select-dropdown__item:visible").count()

            box = sel.first.locator("input")
            ok_type = False
            if box.count():
                box.first.click()
                box.first.type(NEEDLE, delay=40)   # 必须逐字输入才会触发 remote-method
                page.wait_for_timeout(1800)
                ok_type = True

            found = page.locator(".el-select-dropdown__item:visible")
            n = found.count()
            hit = any(NEEDLE in (found.nth(i).inner_text() or "") for i in range(min(n, 10)))

            page.keyboard.press("Escape")
            page.wait_for_timeout(300)

            noise = [e for e in errs if "ResizeObserver" not in e]
            check(f"{route} 页面无报错", not noise, f"{noise[:1]}")
            check(f"{route} 远程搜索命中 {NEEDLE}", hit and ok_type, f"初始 {initial} 条 → 搜索后 {n} 条")

        ctx.close()
        browser.close()

    bad = [r for r in RESULTS if not r[1]]
    print(f"\n===== {len(RESULTS) - len(bad)}/{len(RESULTS)} 通过 =====")
    for name, _, detail in bad:
        print(f"  FAIL {name} :: {detail}")
    return 0 if not bad else 1


if __name__ == "__main__":
    raise SystemExit(main())
