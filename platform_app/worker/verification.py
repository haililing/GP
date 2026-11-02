"""Local browser verification harness, confined to the Worker boundary."""

from contextlib import contextmanager

from playwright.sync_api import sync_playwright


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
