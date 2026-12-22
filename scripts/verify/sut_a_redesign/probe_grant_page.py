"""P1 页面取证：直接开 headless 浏览器看业务授权页是否真的渲染。

注意：这是**直接取证**，不是平台 Worker 任务证据；正式验收仍需 Worker 执行。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from scripts.verify.sut_a_redesign.client import SutClient  # noqa: E402

FRONT = "http://127.0.0.1:18090"
SHOT = Path(r"D:\GP-WebAutoTest\.local\aredesign\evidence")


def main() -> None:
    client = SutClient()
    username, password = client.runtime.creds("schappr")
    SHOT.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={"width": 1440, "height": 900})
        page.goto(f"{FRONT}/index", wait_until="networkidle")
        page.fill("input[placeholder='账号']", username)
        page.fill("input[placeholder='密码']", password)
        page.click("button:has-text('登 录')")
        page.wait_for_url("**/index", timeout=20000)
        page.wait_for_timeout(1500)
        page.goto(f"{FRONT}/business-grant", wait_until="networkidle")
        page.wait_for_timeout(1500)
        page.screenshot(path=str(SHOT / "p1-business-grant.png"), full_page=True)
        rows = page.locator(".el-table__body tr").count()
        header = page.locator("h1, .el-card__header, .app-container").first.inner_text()[:200]
        print(json.dumps({"rows": rows, "header": header.strip()}, ensure_ascii=False))
        browser.close()


if __name__ == "__main__":
    main()
