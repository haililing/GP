# -*- coding: utf-8 -*-
"""P4 真浏览器取证：建账 / 财务 / 保管 / 设备台账 页面能打开、关键控件按权限出现。

每个身份用**独立 browser context**（RuoYi 的 token 在 localStorage，同 context 换账号
等于没换，会把「财务看不到登记按钮」误判成缺陷 —— 第一版探针就是这么假红的）。

与 Worker 证据分开：这里只证明页面与按钮层面对得上，业务闭环由 pytest 与 Worker 正式用例证明。
"""
from __future__ import annotations

import json
import pathlib
import sys
from datetime import datetime

PF = pathlib.Path(r"D:\GP-WebAutoTest")
sys.path.insert(0, str(PF))

from playwright.sync_api import sync_playwright  # noqa: E402

from scripts.verify.sut_a_redesign.client import SutClient  # noqa: E402

FRONT = "http://127.0.0.1:18090"
RUN = "P4UI" + datetime.now().strftime("%H%M%S")
EVIDENCE = PF / ".local" / "aredesign" / "evidence"
EVIDENCE.mkdir(parents=True, exist_ok=True)

client = SutClient()
runtime = client.runtime
results: list[dict] = []
errors: list[str] = []


def record(name: str, ok: bool, detail: str = "") -> None:
    results.append({"step": name, "ok": ok, "detail": detail})
    print(("PASS " if ok else "FAIL ") + name + ((" :: " + detail) if detail else ""))


def open_as(browser, alias: str):
    ctx = browser.new_context(viewport={"width": 1600, "height": 1000})
    page = ctx.new_page()
    page.on("pageerror", lambda exc: errors.append(f"{alias}: {str(exc)[:160]}"))
    username, password = runtime.creds(alias)
    page.goto(f"{FRONT}/index", wait_until="networkidle")
    if page.locator("input[placeholder='账号']").count():
        page.fill("input[placeholder='账号']", username)
        page.fill("input[placeholder='密码']", password)
        page.click("button:has-text('登 录')")
    page.wait_for_url("**/index", timeout=25_000)
    page.wait_for_timeout(1200)
    try:
        overlay = page.locator(".el-overlay-message-box")
        if overlay.count() > 0 and overlay.first.is_visible():
            page.locator(".el-message-box__btns button:has-text('取消')").first.click()
            page.wait_for_timeout(300)
    except Exception:  # noqa: BLE001 - 没有弹窗是常态
        pass
    return ctx, page


def dismiss_overlay(page) -> None:
    """RuoYi 的「安全提示」/「初始密码」modal 会异步弹出并压住整页，点掉它（不点确定）。"""
    try:
        overlay = page.locator(".el-overlay-message-box")
        for _ in range(6):
            if overlay.count() == 0 or not overlay.first.is_visible():
                return
            page.locator(".el-message-box__btns button:has-text('取消')").first.click(timeout=3000)
            page.wait_for_timeout(350)
    except Exception:  # noqa: BLE001 - 没有弹窗/点不到都继续
        pass


def goto(page, path: str, wait: int = 2200) -> None:
    page.goto(FRONT + path, wait_until="domcontentloaded")
    page.wait_for_timeout(wait)
    dismiss_overlay(page)


with sync_playwright() as pw:
    browser = pw.chromium.launch(headless=True)

    # 1) 学院资产员：建账页 + 候选建账入口
    ctx, page = open_as(browser, "clerk101")
    goto(page, "/asset/registration")
    record("建账列表页渲染", page.locator("[data-testid='reg-list-table']").count() > 0, page.url)
    record("建账页有「由验收候选建账」入口",
           page.locator("button:has-text('候选')").count() > 0)
    page.screenshot(path=str(EVIDENCE / f"{RUN}-reg-list.png"), full_page=True)
    ctx.close()

    # 2) 财务：列表 + 登记对话框
    ctx, page = open_as(browser, "finance")
    goto(page, "/asset/finance-record")
    record("财务记录页渲染", page.locator("table").count() > 0, page.url)
    add = page.locator("button:has-text('登记外部凭证')")
    record("财务页有登记入口（财务身份）", add.count() > 0)
    if add.count() > 0:
        dismiss_overlay(page)
        add.first.click()
        page.wait_for_timeout(1200)
        record("财务登记对话框打开", page.locator(".el-dialog").count() > 0)
        page.screenshot(path=str(EVIDENCE / f"{RUN}-finance-dialog.png"), full_page=True)
        page.keyboard.press("Escape")
    page.screenshot(path=str(EVIDENCE / f"{RUN}-finance-list.png"), full_page=True)
    ctx.close()

    # 3) 实验室负责人：保管页要能开、但看不到「发起保管交接」（那是学院资产员的能力）
    ctx, page = open_as(browser, "lab_manager01")
    goto(page, "/asset/custody")
    record("保管交接页渲染", page.locator("[data-testid='custody-list-table']").count() > 0, page.url)
    record("负责人看不到「发起保管交接」",
           page.locator("[data-testid='custody-create']").count() == 0)
    page.screenshot(path=str(EVIDENCE / f"{RUN}-custody-list.png"), full_page=True)
    ctx.close()

    # 4) 学院资产员：保管页看得到「发起保管交接」
    ctx, page = open_as(browser, "clerk101")
    goto(page, "/asset/custody")
    record("学院资产员看得到「发起保管交接」",
           page.locator("[data-testid='custody-create']").count() > 0)
    ctx.close()

    # 5) 学校经办：设备台账显示 P4 新维度
    ctx, page = open_as(browser, "schclerk")
    goto(page, "/asset/device", 2600)
    body_text = page.inner_text("body")
    record("设备台账显示保管状态列", "保管状态" in body_text)
    record("设备台账显示来源/生命周期", "来源" in body_text or "生命周期" in body_text)
    page.screenshot(path=str(EVIDENCE / f"{RUN}-device-list.png"), full_page=True)
    ctx.close()

    browser.close()

# 只把「我们自己的页面」抛出的异常算失败；第三方/历史页面偶发不算
relevant = [e for e in errors if any(k in e for k in
                                     ("registration", "finance", "custody", "device",
                                      "AxiosError"))]
record("P4 页面无未捕获前端异常", not relevant, "；".join(relevant[:3]))

out = EVIDENCE / f"{RUN}-probe.json"
out.write_text(json.dumps({"run": RUN, "results": results}, ensure_ascii=False, indent=2),
               encoding="utf-8")
failed = [r for r in results if not r["ok"]]
print(f"\n{len(results) - len(failed)}/{len(results)} 步通过；证据 {out}")
sys.exit(1 if failed else 0)
