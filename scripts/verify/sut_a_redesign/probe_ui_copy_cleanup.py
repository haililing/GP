# -*- coding: utf-8 -*-
"""逐页巡检 A 系统业务菜单：顶部说明清理、开发术语残留与首屏空白。

只读浏览器检查，不改业务数据。凭据从 ``.local`` 进程内读取，不打印、不落盘。
"""

from __future__ import annotations

import json
import re
import sys
from datetime import datetime
from pathlib import Path
from urllib.parse import urlparse

from playwright.sync_api import Page, sync_playwright

PF = Path(r"D:\GP-WebAutoTest")
sys.path.insert(0, str(PF))

from scripts.verify.sut_a_redesign.client import SutClient  # noqa: E402

FRONT = "http://127.0.0.1:18090"
EVIDENCE = PF / ".local" / "aredesign" / "evidence" / "ui-copy-cleanup"
RUN_KEY = datetime.now().strftime("%Y%m%d-%H%M%S")
ALIAS = "asset_mgr"
ACCOUNT_ORDER = {
    "/asset/access-grant": ("lab_manager01", "lab_manager02", "asset_mgr"),
    "/asset/fund": ("finance", "asset_mgr"),
    "/asset/reservations": ("student01", "teacher01", "asset_mgr"),
}
ACCOUNT_POOL = ("asset_mgr", "lab_manager01", "lab_manager02", "finance", "student01", "teacher01")

BANNED_PHRASES = (
    "借还分四步",
    "只列你本人现在能批",
    "保养：计划（周期",
    "设备使用资格只对",
    "授权 = 真实角色",
    "保管交接解决",
    "验收通过不再直接建资产",
    "财务记录只由财务",
    "经费项目由财务维护",
    "P8 盘点：",
    "资产只能由「验收合格",
    "到货登记：选采购",
    "跨实验室/学院调拨：",
    "现场使用是真实使用记录",
    "预约只是「排队占时段」",
    "旧报废审批/执行已停用",
    "实物报废：审批通过后",
    "维修流程：报修",
    "维修记录（只读）",
)
DEV_TERMS = re.compile(
    r"(allowedActions|后端已部署|接口已上线|探针|开发说明|改造阶段|验收说明|"
    r"P[1-9][0-9]?\s*(起|落地|流程|后端|盘点|接口))"
)


def flatten_routers(routes: list[dict], parent: str = "") -> list[dict]:
    leaves: list[dict] = []
    for route in routes or []:
        path = str(route.get("path") or "")
        full = f"{parent.rstrip('/')}/{path.strip('/')}".rstrip("/") or "/"
        children = route.get("children") or []
        if children:
            leaves.extend(flatten_routers(children, full))
            continue
        meta = route.get("meta") or {}
        leaves.append({
            "path": full,
            "title": str(meta.get("title") or path or "未命名"),
            "hidden": bool(route.get("hidden")),
        })
    return leaves


def login(page: Page, username: str, password: str) -> None:
    page.goto(f"{FRONT}/login", wait_until="domcontentloaded", timeout=30000)
    page.locator("input[placeholder='账号']").first.wait_for(state="visible", timeout=20000)
    page.locator("input[placeholder='账号']").first.fill(username)
    page.fill("input[placeholder='密码']", password)
    page.locator("button:has-text('登 录')").first.click()
    page.wait_for_url("**/index", timeout=20000)
    page.wait_for_timeout(800)
    if page.locator(".el-overlay-message-box").count():
        cancel = page.locator(".el-message-box__btns button:has-text('取消')").first
        if cancel.count():
            cancel.click(timeout=3000)


def first_content_offset(page: Page) -> int | None:
    return page.evaluate(
        """() => {
          const container = document.querySelector('.app-container');
          if (!container) return null;
          const box = container.getBoundingClientRect();
          const child = Array.from(container.children).find((node) => {
            const style = getComputedStyle(node);
            const rect = node.getBoundingClientRect();
            return style.display !== 'none' && style.visibility !== 'hidden'
              && rect.width > 0 && rect.height > 0;
          });
          if (!child) return null;
          return Math.round(child.getBoundingClientRect().top - box.top);
        }"""
    )


def main() -> int:
    client = SutClient()
    status, body = client.api_as(ALIAS, "GET", "/getRouters")
    if status != 200 or not isinstance(body, dict) or body.get("code") != 200:
        raise SystemExit(f"/getRouters 不可用：HTTP {status}")

    routes = [
        item for item in flatten_routers(body.get("data") or [])
        if not item["hidden"] and (
            item["path"].startswith("/asset")
            or item["path"].startswith("/maintenance")
        )
    ]
    routes.sort(key=lambda item: item["path"])
    if not routes:
        raise SystemExit("没有发现 A 系统业务菜单路由")

    EVIDENCE.mkdir(parents=True, exist_ok=True)
    results: list[dict] = []
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        sessions: dict[str, dict] = {}
        for alias in ACCOUNT_POOL:
            account, secret = client.runtime.creds(alias)
            context = browser.new_context(viewport={"width": 1600, "height": 950})
            page = context.new_page()
            js_errors: list[str] = []
            page.on("pageerror", lambda exc, errors=js_errors: errors.append(str(exc)[:200]))
            login(page, account, secret)
            sessions[alias] = {"context": context, "page": page, "jsErrors": js_errors}

        for index, route in enumerate(routes, start=1):
            landed_alias = ""
            resp = None
            page = None
            final_path = ""
            expected_path = route["path"].rstrip("/") or "/"
            attempts = ACCOUNT_ORDER.get(route["path"], (ALIAS,))
            for alias in attempts:
                page = sessions[alias]["page"]
                sessions[alias]["jsErrors"].clear()
                resp = page.goto(FRONT + route["path"], wait_until="domcontentloaded", timeout=30000)
                try:
                    page.wait_for_selector(".app-container", state="visible", timeout=15000)
                except Exception:  # noqa: BLE001
                    pass
                page.wait_for_timeout(900)
                final_path = urlparse(page.url).path.rstrip("/") or "/"
                if final_path == expected_path:
                    landed_alias = alias
                    break
            assert page is not None
            js_errors = sessions[landed_alias]["jsErrors"] if landed_alias else sessions[attempts[-1]]["jsErrors"]
            body_text = page.locator("body").inner_text()
            landed = bool(landed_alias)
            top_alerts = page.locator(".app-container .el-alert").evaluate_all(
                """nodes => nodes
                  .map(node => ({
                    text: (node.innerText || '').replace(/\\s+/g, ' ').trim(),
                    top: Math.round(node.getBoundingClientRect().top),
                    width: Math.round(node.getBoundingClientRect().width),
                    height: Math.round(node.getBoundingClientRect().height)
                  }))
                  .filter(item => item.top >= 0 && item.top < 260 && item.width > 0
                    && item.height > 0 && item.text)"""
            )
            hits = [phrase for phrase in BANNED_PHRASES if phrase in body_text]
            dev_hits = sorted(set(DEV_TERMS.findall(body_text)))
            upgrade_count = page.locator('[data-testid="asset-upgrade-notice"]').count()
            offset = first_content_offset(page)
            slug = re.sub(r"[^a-z0-9]+", "-", route["path"].lower()).strip("-") or "root"
            shot = EVIDENCE / f"{RUN_KEY}-{index:02d}-{slug}.png"
            page.screenshot(path=str(shot), full_page=True)
            ok = (
                resp is not None and resp.status < 500
                and landed
                and not hits and not dev_hits and upgrade_count == 0
                and (offset is None or offset <= 100)
            )
            results.append({
                "path": route["path"],
                "title": route["title"],
                "http": resp.status if resp else None,
                "finalPath": final_path,
                "landed": landed,
                "alias": landed_alias or attempts[-1],
                "ok": ok,
                "bannedPhrases": hits,
                "devTerms": [item if isinstance(item, str) else item[0] for item in dev_hits],
                "upgradeNotice": upgrade_count,
                "topAlerts": top_alerts,
                "firstContentOffset": offset,
                "jsErrors": list(js_errors),
                "screenshot": str(shot.relative_to(PF)),
            })

        for session in sessions.values():
            session["context"].close()
        browser.close()

    out = EVIDENCE / f"{RUN_KEY}-report.json"
    out.write_text(json.dumps({"runKey": RUN_KEY, "routes": results}, ensure_ascii=False, indent=2), encoding="utf-8")
    failures = [item for item in results if not item["ok"]]
    print(f"routes={len(results)} passed={len(results) - len(failures)} failed={len(failures)}")
    print(f"evidence={out}")
    for item in failures:
        print(f"FAIL {item['path']} alias={item['alias']} final={item['finalPath']} "
              f"banned={item['bannedPhrases']} dev={item['devTerms']} "
              f"upgrade={item['upgradeNotice']} offset={item['firstContentOffset']}")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
