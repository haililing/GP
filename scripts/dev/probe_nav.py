"""信息架构 P0：主导航只有 3 个主舞台，其余按频率下移，高级视图默认隐藏。

**为什么要探针而不是看截图**：隐藏与"更多"最容易做成"看起来收起来了，其实还能点到"。
这里逐条验四件事：

1. 首屏主舞台 = 用例 / 执行 / 环境与凭据，且**质量看板 / 缺陷 / 视觉基线不在可见导航里**；
2. 「更多」里分资源与策略两组；
3. `?advanced=1` 之后高级三项才出现，并且点得进去；
4. `?legacy=1` 回到旧的 12 tab —— 演示翻车时的逃生口必须真的能用。

用法：`.venv\\Scripts\\python.exe scripts\\dev\\probe_nav.py`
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
HIDDEN = ["质量看板", "缺陷", "视觉基线"]


def login(page, creds):
    page.goto(PLATFORM, wait_until="domcontentloaded", timeout=30000)
    page.fill('input[placeholder="请输入平台账号"]', creds["username"])
    page.fill('input[placeholder="请输入平台密码"]', creds["password"])
    page.click('button[type="submit"]:has-text("登录")')
    page.wait_for_selector(".project-rail", timeout=30000)


def open_project(page, project_id):
    page.locator('input[placeholder*="搜索项目"]').first.fill(f"#{project_id}")
    page.wait_for_timeout(600)
    page.locator(f'.project-item:has-text("#{project_id}")').first.click()
    page.wait_for_timeout(1500)


def open_more(page):
    page.locator("nav.stage-nav .el-dropdown").first.click()
    page.wait_for_timeout(500)


def menu_text(page):
    return page.locator(".el-dropdown-menu:visible").first.inner_text()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--project", type=int, default=17)
    args = parser.parse_args()
    creds = json.loads((ROOT / ".local/credentials.json").read_text(encoding="utf-8"))["admin"]
    SHOTS.mkdir(parents=True, exist_ok=True)
    verdict = []

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page(viewport={"width": 1600, "height": 1000})
        try:
            login(page, creds)
            open_project(page, args.project)

            pills = page.locator("nav.stage-nav .stage-pill")
            labels = [pills.nth(i).inner_text().strip() for i in range(pills.count())]
            verdict.append(("主舞台数量与名称", labels, labels == ["用例", "执行", "环境与凭据"]))
            page.screenshot(path=str(SHOTS / "nav-01-main.png"))

            # 默认状态下页面上不该出现被隐藏的三个名字（导航层面）
            nav_text = page.locator("nav.stage-nav").inner_text()
            leaked = [name for name in HIDDEN if name in nav_text]
            verdict.append(("默认导航不含隐藏项", leaked or "无", not leaked))

            open_more(page)
            text = menu_text(page)
            verdict.append(
                ("更多里分资源与策略", [g in text for g in ("资源", "策略")], "资源" in text and "策略" in text)
            )
            # 用"菜单项文本精确等于"来判，不用子串：开关那一条写着
            # 「显示高级视图（质量 / 缺陷 / 视觉）」，子串匹配会把它当成泄漏。
            items = [
                item.strip()
                for item in page.locator(
                    ".el-dropdown-menu:visible .el-dropdown-menu__item"
                ).all_inner_texts()
            ]
            leaked_menu = [name for name in HIDDEN if name in items]
            verdict.append(
                ("高级组默认不出现", leaked_menu or "无", not leaked_menu and "高级（默认隐藏）" not in text)
            )
            page.screenshot(path=str(SHOTS / "nav-02-more.png"))
            page.keyboard.press("Escape")

            # 资源库：从「更多」开抽屉，不是切页
            page.keyboard.press("Escape")
            page.wait_for_timeout(300)
            open_more(page)
            page.locator(
                '.el-dropdown-menu:visible .el-dropdown-menu__item:has-text("元素")'
            ).first.click()
            page.wait_for_timeout(1500)
            drawer = page.locator(".el-drawer:has-text('资源库')")
            opened = drawer.count() > 0 and drawer.first.is_visible()
            verdict.append(("更多→元素 打开资源抽屉", opened, opened))

            rows = page.locator(".el-drawer .el-table__row").count()
            verdict.append(("抽屉里有资产行", rows, rows > 0))

            # 搜索必须真的窄化——520 个元素平铺比 tab 更难找
            search = page.locator('.el-drawer input[placeholder="搜索名称 / 路径 / 定位"]')
            search.fill("a")
            page.wait_for_timeout(900)
            narrowed = page.locator(".el-drawer .el-table__row").count()
            verdict.append(("搜索能窄化结果", f"{rows} -> {narrowed}", 0 < narrowed <= rows))
            search.fill("")
            page.wait_for_timeout(600)
            page.screenshot(path=str(SHOTS / "nav-05-drawer.png"))

            # 切到页面状态：列要跟着变，说明是同一个表格组件的另一个 kind
            page.locator('.el-drawer .el-radio-button:has-text("页面状态")').first.click()
            page.wait_for_timeout(1200)
            head = page.locator(".el-drawer .el-table__header").inner_text()
            verdict.append(("切到页面状态列变化", "状态标识" in head, "状态标识" in head))

            page.locator('.el-drawer button:has-text("关闭")').first.click()
            page.wait_for_timeout(900)
            active = page.locator("nav.stage-nav .stage-pill.active").inner_text().strip()
            verdict.append(("关抽屉回到用例舞台", active, active == "用例"))

            # ?advanced=1
            page.goto(f"{PLATFORM}/?advanced=1", wait_until="domcontentloaded")
            page.wait_for_selector(".project-rail", timeout=30000)
            open_project(page, args.project)
            open_more(page)
            text = menu_text(page)
            shown = [name for name in HIDDEN if name in text]
            verdict.append(("advanced 后高级三项出现", shown, len(shown) == 3))
            page.locator('.el-dropdown-menu:visible .el-dropdown-menu__item:has-text("质量看板")').first.click()
            page.wait_for_timeout(2500)
            dashboard = page.locator('.stage-hint:has-text("质量看板")').count()
            verdict.append(("能进入质量看板", dashboard, dashboard > 0))
            page.screenshot(path=str(SHOTS / "nav-03-advanced.png"))

            # ?legacy=1
            page.goto(f"{PLATFORM}/?legacy=1", wait_until="domcontentloaded")
            page.wait_for_selector(".project-rail", timeout=30000)
            open_project(page, args.project)
            legacy = page.locator(".el-tabs__item").count()
            verdict.append(("legacy 回到 12 tab", legacy, legacy == 12))
            page.screenshot(path=str(SHOTS / "nav-04-legacy.png"))
        finally:
            browser.close()

    print("\n=== 主导航（P0） ===")
    for name, value, ok in verdict:
        print(f"  [{'OK ' if ok else 'FAIL'}] {name}: {value}")
    return 0 if all(ok for _, _, ok in verdict) else 1


if __name__ == "__main__":
    raise SystemExit(main())



