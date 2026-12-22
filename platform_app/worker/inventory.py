# inventory.py　历史页面盘点工具。
# 单独启动浏览器收集页面信息，正式用例的执行入口在 runtime。

import json

from playwright.sync_api import sync_playwright

from platform_app.factory import ROOT


def inventory():
    creds = json.loads((ROOT / ".local/ruoyi.json").read_text(encoding="utf-8"))
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context(viewport={"width": 1440, "height": 900})
        page = context.new_page()
        network = []

        # 将网络事件的观察逻辑放在回调中，后面的页面操作发生时才会收到响应。
        def track(res):
            if "/dev-api/" in res.url:
                try:
                    data = res.json()
                    network.append(
                        {
                            "path": res.url.split("/dev-api/")[-1],
                            "http": res.status,
                            "code": data.get("code"),
                            "message": data.get("msg"),
                        }
                    )
                except Exception:
                    pass

        page.on("response", track)
        page.goto("http://127.0.0.1/", wait_until="networkidle")
        page.get_by_placeholder("账号", exact=True).fill(creds["username"])
        page.get_by_placeholder("密码", exact=True).fill(creds["password"])
        page.get_by_role("button", name="登 录").click()
        page.wait_for_url("**/index", timeout=20000)
        try:
            page.locator(".app-wrapper").wait_for(timeout=10000)
        except Exception:
            print(
                json.dumps(
                    {
                        "actual_url": page.url,
                        "network": network,
                        "cookies": [
                            {"name": x["name"], "path": x["path"], "secure": x["secure"]}
                            for x in context.cookies()
                        ],
                    },
                    ensure_ascii=False,
                )
            )
            browser.close()
            raise RuntimeError("Authenticated layout not ready") from None
        links = [{"text": x.inner_text(), "href": x.get_attribute("href")} for x in page.locator("a").all()]
        (ROOT / ".local/ruoyi-links.json").write_text(
            json.dumps(links, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        page.goto("http://127.0.0.1/system/notice", wait_until="networkidle")
        try:
            page.get_by_placeholder("请输入公告标题", exact=True).wait_for(timeout=5000)
        except Exception:
            print(
                json.dumps(
                    {
                        "actual_url": page.url,
                        "links": links,
                        "headings": page.locator("h1,h2,h3").all_text_contents(),
                        "placeholders": [x.get_attribute("placeholder") for x in page.locator("input").all()],
                    },
                    ensure_ascii=False,
                )
            )
            browser.close()
            raise RuntimeError(
                "Actual route differs from source expectation; inspect verified menu links"
            ) from None
        combo = page.locator(".el-form-item").filter(has_text="类型").get_by_role("combobox")
        if combo.count() != 1:
            raise RuntimeError("Expected exactly one query select")
        combo.locator(
            "xpath=ancestor::*[contains(concat(' ', normalize-space(@class), ' '), ' el-select__wrapper ')][1]"
        ).click()
        panel = combo.get_attribute("aria-controls")
        options = page.locator("[id=" + json.dumps(panel) + "] .el-select-dropdown__item").all_text_contents()
        result = {
            "frontend": "http://127.0.0.1",
            "login_url": "/login",
            "login_success": True,
            "page": "/system/notice",
            "query_placeholder": "请输入公告标题",
            "select_panel": "aria-controls",
            "select_options": options,
            "control": "Element Plus el-select",
            "data_changes": False,
        }
        (ROOT / ".local/ruoyi-inventory.json").write_text(
            json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        browser.close()
    print(
        "RuoYi Worker inventory verified login, notice query and real Element Plus select; no business writes"
    )
