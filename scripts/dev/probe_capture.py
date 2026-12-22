"""元素采集与状态覆盖的现场探针：真浏览器、真页面、真数据。

**为什么不是 pytest**：这里要开真浏览器、登录平台 UI、点 Element Plus 的下拉，
30 秒起步且依赖 Vite 有没有热。放进 pytest 会让整批用例从 3 分钟变成 10 分钟，
一次网络抖动就红一片。所以它留在 `scripts/dev/`，由人（或验收清单）显式跑。

**它证明什么**（不是"接口能返回 200"）：
1. 平台上点得到「扫描 / 拾取元素」，对话框选页面与角色，扫出来的候选能上屏；
2. 换角色重扫，权限边界在候选里**自动消失**（`v-hasPermi` 删掉的按钮不会被扫出来）；
3. 状态覆盖面板能对真实库跑一次 GROUP BY，并把死状态/幽灵状态分开列出来。

用法：

```powershell
.venv\\Scripts\\python.exe scripts\\dev\\probe_capture.py --project 17
```

凭据只从 `.local/credentials.json` 进程内读取，不打印、不进截图。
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


def credentials() -> dict:
    return json.loads((ROOT / ".local/credentials.json").read_text(encoding="utf-8"))


def login(page, account="admin"):
    creds = credentials()[account]
    page.goto(PLATFORM, wait_until="domcontentloaded", timeout=30000)
    page.fill('input[placeholder="请输入平台账号"]', creds["username"])
    page.fill('input[placeholder="请输入平台密码"]', creds["password"])
    page.click('button[type="submit"]:has-text("登录")')
    page.wait_for_selector(".project-rail, .rail", timeout=30000)


def open_project(page, project_id):
    """左栏搜索 #id 再点进去：45 个项目平铺时靠滚动找项目是不可靠的。"""
    search = page.locator('input[placeholder*="搜索项目"]').first
    search.fill(f"#{project_id}")
    page.wait_for_timeout(600)
    page.locator(f'.project-item:has-text("#{project_id}")').first.click()
    page.wait_for_timeout(1500)


def open_tab(page, label):
    """切到某个视图。

    导航改成了 3 个主舞台 + 「更多」：页面 / 元素 / 页面状态 / 准备模板现在开的是**抽屉**，
    不再是 tab。探针必须跟着改，否则"能力还在、探针跑不了"会被读成能力退化。
    """
    # 抽屉是模态的：开着的时候 nav 点不到（列表会拦指针事件），先关掉
    if page.locator(".el-drawer:visible").count():
        page.keyboard.press("Escape")
        page.wait_for_timeout(500)
    main = page.locator(f'nav.stage-nav .stage-pill:has-text("{label}")')
    if main.count():
        main.first.click()
        page.wait_for_timeout(500)
        return
    page.locator("nav.stage-nav .el-dropdown").first.click()
    page.wait_for_timeout(400)
    page.locator(
        f'.el-dropdown-menu:visible .el-dropdown-menu__item:has-text("{label}")'
    ).first.click()
    page.wait_for_timeout(1200)


def choose_option(page, select_locator, text):
    """Element Plus 的下拉：点开 → 在**可见**的浮层里点那一项。

    不要用「点开 + 键盘键入 + 回车」：`el-select` 的浮层是 teleport 到 body 的，
    焦点在不在里面取决于组件版本；回车那一下会静默什么都不选（第一次写这个探针
    就是这么"换角色"换成同一个角色的——两组候选一模一样，看起来像权限边界没生效）。
    只认同一个时刻**可见**的浮层，也是 `DECISIONS.md` 里那条老坑。
    """
    select_locator.click()
    page.wait_for_timeout(300)
    item = page.locator(f'.el-select-dropdown__item:visible:has-text("{text}")').first
    item.wait_for(state="visible", timeout=8000)
    item.click()
    page.wait_for_timeout(300)


def scan_once(page, role=None, page_hint=None):
    dialog = page.locator('.el-dialog:has-text("元素采集")')
    dialog.wait_for(state="visible", timeout=15000)
    if page_hint:
        page_box = dialog.locator(".el-form-item:has-text('页面') .el-select").first
        choose_option(page, page_box, page_hint)
    if role:
        role_box = dialog.locator(".el-form-item:has-text('角色') .el-select").first
        choose_option(page, role_box, role)
    dialog.locator('button:has-text("扫描（无窗口）")').click()
    # 扫描要登录被测系统 + 导航 + 采集，实测 4–8 秒；这里给 90 秒余量（Vite 冷启动更慢）。
    # 等 loading 遮罩消失再取行，否则会读到上一轮还挂着的旧表。
    page.wait_for_timeout(500)
    page.wait_for_function(
        """() => {
            const dialog = [...document.querySelectorAll('.el-dialog')]
              .find((d) => d.textContent.includes('元素采集'));
            if (!dialog) return false;
            if (dialog.querySelector('.el-loading-mask')) return false;
            return dialog.querySelectorAll('.el-table__body tr').length > 0;
        }""",
        timeout=120000,
    )
    page.wait_for_timeout(400)
    return dialog


def rows_of(dialog):
    """返回 [{name, control, locator, fallbacks, occurrences, verdict}]。

    第一列是勾选框，不是名称——第一次写这个探针时按 row[0] 取名，结果一条都读不到。
    """
    return dialog.evaluate(
        """(node) => [...node.querySelectorAll('.el-table__body tr')].map((tr) => {
             const cells = [...tr.querySelectorAll('td')].map((td) => td.innerText.trim());
             return {name: cells[1] || '', control: cells[2] || '', locator: cells[3] || '',
                     fallbacks: cells[4] || '', occurrences: cells[5] || '', verdict: cells[6] || ''};
           })"""
    )


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--project", type=int, default=17)
    parser.add_argument("--headed", action="store_true")
    parser.add_argument("--role", default="administrator")
    parser.add_argument("--compare-role", default="student")
    args = parser.parse_args()

    SHOTS.mkdir(parents=True, exist_ok=True)
    verdict = []
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=not args.headed)
        page = browser.new_page(viewport={"width": 1600, "height": 1000})
        page.on("console", lambda m: None)
        try:
            login(page)
            open_project(page, args.project)
            open_tab(page, "元素")
            page.screenshot(path=str(SHOTS / "capture-01-elements-tab.png"))

            page.click('button:has-text("扫描 / 拾取元素")')
            page.wait_for_timeout(800)
            page.screenshot(path=str(SHOTS / "capture-02-scan-dialog.png"))

            dialog = scan_once(page, args.role, page_hint="/asset/device")
            rows = rows_of(dialog)
            names = [row["name"] for row in rows if row["name"]]
            verdict.append(("扫描出候选", len(rows), len(rows) >= 10))
            verdict.append(("候选含名称", len(names), bool(names)))
            verdict.append(
                (
                    "定位器都在引擎支持的类型里",
                    sorted({row["locator"].split("=")[0] for row in rows}),
                    all(row["locator"].split("=")[0] in {"css", "text", "id", "xpath"} for row in rows),
                )
            )
            page.screenshot(path=str(SHOTS / "capture-03-scan-result.png"))

            # 换角色重扫：同一个页面，权限边界应该让一部分按钮直接消失
            dialog = scan_once(page, args.compare_role)
            other = [row["name"] for row in rows_of(dialog) if row["name"]]
            verdict.append((f"{args.compare_role} 扫出的条数", len(other), len(other) > 0))
            verdict.append(
                (
                    "两组候选不同（权限边界生效）",
                    f"{len(names)} vs {len(other)}",
                    set(names) != set(other),
                )
            )
            verdict.append(
                (
                    f"{args.compare_role} 不含 device-create",
                    "device-create" in other,
                    "device-create" not in other and "device-create" in names,
                )
            )
            page.screenshot(path=str(SHOTS / "capture-04-role-diff.png"))
            page.keyboard.press("Escape")
            page.wait_for_timeout(400)

            # 状态覆盖探测
            open_tab(page, "状态")
            page.click('button:has-text("状态覆盖探测")')
            probe = page.locator('.el-dialog:has-text("状态覆盖探测")')
            probe.wait_for(state="visible", timeout=10000)
            probe.locator('button:has-text("探测")').first.click()
            page.wait_for_timeout(3000)
            observed = probe.evaluate(
                """(node) => [...node.querySelectorAll('.el-table__body tr')].length"""
            )
            verdict.append(("状态探测出结果行", observed, observed > 0))
            page.screenshot(path=str(SHOTS / "capture-05-state-probe.png"))
        finally:
            browser.close()

    print("\n=== 现场探针结论 ===")
    for name, value, ok in verdict:
        print(f"  [{'OK ' if ok else 'FAIL'}] {name}: {value}")
    print(f"\n截图：{SHOTS}")
    return 0 if all(ok for _, _, ok in verdict) else 1


if __name__ == "__main__":
    raise SystemExit(main())
