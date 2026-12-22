# verification.py　本地浏览器测试夹具。
# 为隔离测试提供页面，避免测试代码各自管理浏览器生命周期。

"""Local browser verification harness, confined to the Worker boundary."""

from contextlib import contextmanager

from playwright.sync_api import sync_playwright


# 进入上下文时准备页面，退出时清理测试浏览器占用的资源。
@contextmanager
def browser_page():
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context(viewport={"width": 1440, "height": 900})
        page = context.new_page()
        try:
            yield page
        finally:
            context.close()
            browser.close()
