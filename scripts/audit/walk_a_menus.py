# -*- coding: utf-8 -*-
"""SUT-A 菜单逐页浏览器走查。

对每个 C 类型菜单：直接打开路由 → 等渲染 → 记录
  · console error / pageerror
  · 4xx/5xx 接口响应
  · 页面主体文本长度（识别空白页）
  · 前端报错提示（系统接口请求异常 / 没有权限 / 404 等）
失败的页面存截图。

用法： .venv\\Scripts\\python.exe -B scripts/audit/walk_a_menus.py [--port 18090] [--role admin]
"""
import argparse
import json
import sys
from pathlib import Path

import pymysql
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[2]
ENV = json.loads((ROOT / ".local" / "env.json").read_text(encoding="utf-8"))
PWD = (ROOT / ".local" / "_admin_newpwd.txt").read_text(encoding="utf-8").strip()
OUT_DIR = ROOT / ".local" / "audit" / "menu-walk"
ERROR_PATTERNS = ("系统接口请求异常", "请求失败", "没有权限", "404错误", "找不到网页", "系统错误")


def routes():
    m = ENV["mysql"]
    conn = pymysql.connect(host=m["host"], port=m["port"], user=m["root_user"],
                           password=m["root_password"], database="ry_asset_verify_20261122",
                           charset="utf8mb4")
    cur = conn.cursor()
    cur.execute("SELECT menu_id, menu_name, path, component, visible, parent_id, menu_type FROM sys_menu WHERE status='0'")
    rows = cur.fetchall()
    by_id = {r[0]: r for r in rows}

    def full_route(row):
        """一级一级往上拼：RuoYi 的目录可以嵌套（日志管理在 系统管理 下面），只拼直接父级会拼错。"""
        parts, cur_row = [], row
        while cur_row is not None:
            seg = (cur_row[2] or "").strip("/")
            if seg and seg != "#":
                parts.append(seg)
            parent = by_id.get(cur_row[5])
            if parent is None or parent[6] not in ("M", "C"):
                break
            cur_row = parent
        return "/" + "/".join(reversed(parts))

    out = []
    for mid, name, path, comp, visible, pid, mtype in rows:
        if mtype != "C":
            continue
        out.append({"id": mid, "name": name, "route": full_route(by_id[mid]),
                    "component": comp or "", "hidden": visible == "1"})
    out.sort(key=lambda x: (x["id"] != 2000, x["id"]))
    conn.close()
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=18090)
    args = ap.parse_args()
    base = f"http://127.0.0.1:{args.port}"
    OUT_DIR.mkdir(parents=True, exist_ok=True)

    items = routes()
    results = []
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page(viewport={"width": 1440, "height": 900})
        errors, bad_api = [], []

        def on_console(msg):
            if msg.type == "error":
                errors.append(msg.text[:240])

        def on_pageerror(exc):
            errors.append(f"pageerror: {str(exc)[:240]}")

        def on_response(resp):
            try:
                if resp.status >= 400 and ("/prod-api/" in resp.url or "/dev-api/" in resp.url or ":1809" in resp.url):
                    bad_api.append(f"{resp.status} {resp.request.method} {resp.url.split('://')[-1][:110]}")
            except Exception:
                pass

        page.on("console", on_console)
        page.on("pageerror", on_pageerror)
        page.on("response", on_response)

        page.goto(base + "/", wait_until="domcontentloaded", timeout=60000)
        page.wait_for_timeout(1500)
        if page.locator("input[placeholder='账号']").count():
            page.fill("input[placeholder='账号']", "admin")
            page.fill("input[placeholder='密码']", PWD)
            page.click("button:has-text('登 录')")
        page.wait_for_timeout(4000)
        if "login" in page.url:
            print("登录失败，停在", page.url)
            return 1

        for item in items:
            errors.clear()
            bad_api.clear()
            try:
                page.goto(base + item["route"], wait_until="domcontentloaded", timeout=45000)
                page.wait_for_timeout(1800)
                text = page.evaluate("() => document.body.innerText || ''")
                length = len(text.strip())
                rows = page.locator(".el-table__body .el-table__row").count()
                empty = page.locator(".el-table__empty-text").count()
                buttons = page.locator("button").count()
                hits = [pat for pat in ERROR_PATTERNS if pat in text]
                redirected = item["route"] not in page.url
                ok = length > 60 and not bad_api and not hits and not errors and not redirected
                shot = ""
                if not ok:
                    shot = str(OUT_DIR / f'{item["id"]}-{item["name"]}.png')
                    page.screenshot(path=shot, full_page=False)
                results.append({
                    "id": item["id"], "name": item["name"], "route": item["route"],
                    "hidden": item["hidden"], "ok": ok, "text_len": length,
                    "rows": rows, "empty": empty, "buttons": buttons,
                    "bad_api": bad_api[:5], "toast": hits, "console": errors[:4],
                    "redirected": redirected, "final_url": page.url, "screenshot": shot,
                })
                flag = "OK " if ok else "BAD"
                extra = ""
                if not ok:
                    extra = f'len={length} redirect={redirected} api={bad_api[:2]} toast={hits} console={errors[:1]}'
                print(f"  {flag} {item['id']:<5}{item['name']:<12}{item['route']:<30} rows={rows:<3} empty={empty} btn={buttons:<3}{extra}")
            except Exception as exc:
                results.append({"id": item["id"], "name": item["name"], "route": item["route"],
                                "hidden": item["hidden"], "ok": False, "text_len": 0,
                                "bad_api": [], "toast": [], "console": [f"exception: {exc}"[:200]],
                                "redirected": False, "final_url": page.url, "screenshot": ""})
                print(f"  BAD {item['id']:<5}{item['name']:<12}{item['route']:<32}exception {str(exc)[:80]}")
        browser.close()

    (ROOT / ".local" / "audit" / "menu-walk.json").write_text(
        json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
    bad = [r for r in results if not r["ok"]]
    print(f"\n走查 {len(results)} 页，失败 {len(bad)}")
    for r in bad:
        print(f"  - {r['id']} {r['name']} {r['route']} :: {r['console'] or r['bad_api'] or r['toast']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
