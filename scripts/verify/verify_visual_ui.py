"""视觉审阅界面的取证脚本：登录 → 选项目 → 打开「视觉基线」→ 断言并截图。

按项目规矩：凭据只在进程内读，不打印、不落盘。
产出：storage/evidence/visual-review.png（整页）与 visual-baseline-dialog.png。

用法：
    .venv\\Scripts\\python.exe -B scripts\\verify\\verify_visual_ui.py
"""

import json
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[2]
BASE = "http://127.0.0.1:5100"
OUT = ROOT / "storage" / "evidence"


def main():
    credentials = json.loads((ROOT / ".local/credentials.json").read_text(encoding="utf-8"))["admin"]
    OUT.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context(viewport={"width": 1600, "height": 1000})
        page = context.new_page()
        page.goto(f"{BASE}/login", wait_until="domcontentloaded")
        inputs = page.locator("input")
        inputs.nth(0).fill(credentials["username"])
        inputs.nth(1).fill(credentials["password"])
        page.get_by_role("button", name="登录").click()
        page.wait_for_url(f"{BASE}/", timeout=20000)
        page.wait_for_selector(".project-item", timeout=20000)

        # 选「高校实验室资产与维修平台 · 全业务UI测试」（项目 17）
        page.locator(".project-item", has_text="全业务UI测试").first.click()
        page.wait_for_selector(".el-tabs__item", timeout=20000)
        page.get_by_role("tab", name="视觉基线").click()
        page.wait_for_selector(".visual-review", timeout=20000)
        # 等的是"数据行出现"，不是标题出现——标题是静态的，等它等于没等。
        page.wait_for_selector(".visual-review .el-table__row", timeout=20000)

        rows = page.locator(".visual-review .el-table__row").count()
        pending = page.locator(".review-stats").inner_text()
        print("统计区:", " | ".join(pending.split("\n")))
        print("表格行数（基线）:", rows)
        for text in page.locator(".visual-review .el-table__row").all_inner_texts():
            print("  行:", " / ".join(part for part in text.split("\n") if part.strip()))

        page.screenshot(path=str(OUT / "visual-review.png"), full_page=True)

        # 有待审变更就打开三图对照
        pending_rows = page.locator(".visual-review .el-table").first.locator(
            ".el-table__row"
        )
        if pending_rows.count():
            page.get_by_role("button", name="三图对照").first.click()
            page.wait_for_selector(".compare-grid figure", timeout=15000)
            page.wait_for_timeout(800)  # 等弹窗淡入结束，否则截到半透明的中间帧
            figures = page.locator(".compare-grid figure").count()
            captions = page.locator(".compare-grid figcaption").all_inner_texts()
            print("三图对照：", figures, "张图 ->", " | ".join(c.strip() for c in captions))
            page.screenshot(path=str(OUT / "visual-compare.png"))
            page.keyboard.press("Escape")
            page.wait_for_timeout(400)

        # 点第一个基线缩略图，确认大图能开
        thumb = page.locator(".visual-review img.thumb").first
        if thumb.count():
            thumb.click()
            visible = page.locator(".el-dialog").filter(visible=True).locator("img")
            visible.first.wait_for(timeout=15000)
            page.screenshot(path=str(OUT / "visual-baseline-dialog.png"))
            page.keyboard.press("Escape")
            print("基线大图：可以打开")

        # 打开一个带质量结论的任务报告（默认取命令行给的 task id）
        task_id = sys.argv[1] if len(sys.argv) > 1 else "353"
        page.goto(f"{BASE}/?task={task_id}", wait_until="domcontentloaded")
        page.wait_for_selector(".quality-strip", timeout=30000)
        page.wait_for_timeout(1200)
        strip = page.locator(".quality-strip").inner_text()
        print("双结论条:", " | ".join(line for line in strip.split("\n") if line.strip()))
        page.screenshot(path=str(OUT / f"task-quality-{task_id}.png"), full_page=False)

        browser.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
