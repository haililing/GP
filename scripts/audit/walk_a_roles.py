# -*- coding: utf-8 -*-
"""A 区分角色界面走查（只读）：7 个角色 × 各自被授权的 41 个页面。

一次走查同时回答两个问题：
  ① 授权页能不能用（无 console/pageerror、无 4xx/5xx、非白屏、非"系统接口请求异常"）
  ② 未授权页拦不拦得住（RuoYi 动态路由：未授权 → /404；若照样打开且出数据就是越权）

用法： .venv\\Scripts\\python.exe -B .local\walk_a_roles.py [--port 18090] [--role student]
"""
import argparse
import json
import sys
from pathlib import Path

import pymysql
from playwright.sync_api import sync_playwright

ROOT = Path(r"D:\GP-WebAutoTest")
ENV = json.loads((ROOT / ".local" / "env.json").read_text(encoding="utf-8"))
CRED = json.loads((ROOT / ".local" / "ruoyi-domain-runtime" / "credentials.json").read_text(encoding="utf-8"))
OUT = ROOT / ".local" / "audit" / "role-walk"
DB = "ry_asset_env_a"

ROLE_ACCOUNT = {
    "asset_manager": "asset_mgr",
    "lab_manager": "lab_manager01",
    "technician": "technician01",
    "teacher": "teacher01",
    "student": "student01",
    "auditor": "auditor01",
    "lab_user": "lab_user01",
    "admin": "admin",
}
ERROR_PATTERNS = ("系统接口请求异常", "请求失败", "没有权限", "404错误", "找不到网页", "系统错误",
                  "缺少令牌", "登录状态已过期")


def connect():
    m = ENV["mysql"]
    return pymysql.connect(host=m["host"], port=m["port"], user=m["root_user"],
                           password=m["root_password"], database=DB,
                           charset="utf8mb4", autocommit=True)


def menus_and_grants():
    """返回 (页面清单, {role_key: set(menu_id)})。"""
    c = connect()
    cur = c.cursor()
    cur.execute("SELECT menu_id,menu_name,parent_id,order_num,path,component,menu_type,visible "
                "FROM sys_menu WHERE status='0' ORDER BY menu_id")
    rows = cur.fetchall()
    by_id = {r[0]: r for r in rows}

    def route_of(row):
        parts, r = [], row
        while r is not None:
            seg = (r[4] or "").strip("/")
            if seg and seg != "#":
                parts.append(seg)
            p = by_id.get(r[2])
            if p is None or p[6] not in ("M", "C"):
                break
            r = p
        return "/" + "/".join(reversed(parts))

    pages = [{"id": r[0], "name": r[1], "route": route_of(r), "hidden": r[7] == "1"}
             for r in rows if r[6] == "C"]

    cur.execute("SELECT r.role_key, rm.menu_id FROM sys_role_menu rm "
                "JOIN sys_role r ON r.role_id=rm.role_id WHERE r.del_flag='0'")
    grants = {}
    for rk, mid in cur.fetchall():
        grants.setdefault(rk, set()).add(mid)
    cur.close()
    c.close()
    return pages, grants


def walk_role(browser, role_key, account, pages, granted_ids, base):
    """一个角色走一遍 41 个页面。每个角色独立 context，避免 cookie/localStorage 串。"""
    user = CRED[account]

    ctx = browser.new_context(viewport={"width": 1440, "height": 900})
    page = ctx.new_page()
    state = {"console": [], "bad_api": [], "pageerror": []}

    def on_console(msg):
        if msg.type == "error":
            state["console"].append(msg.text[:200])

    def on_pageerror(exc):
        state["pageerror"].append(str(exc)[:200])

    def on_response(resp):
        try:
            url = resp.url
            if resp.status >= 400 and any(k in url for k in ("/prod-api/", "/dev-api/", ":1809")):
                state["bad_api"].append(f"{resp.status} {resp.request.method} {url.split('://')[-1][:100]}")
        except Exception:
            pass

    page.on("console", on_console)
    page.on("pageerror", on_pageerror)
    page.on("response", on_response)

    page.goto(base + "/", wait_until="domcontentloaded", timeout=60000)
    page.wait_for_timeout(1200)
    if page.locator("input[placeholder='账号']").count():
        page.fill("input[placeholder='账号']", user["userName"])
        page.fill("input[placeholder='密码']", user["password"])
        page.click("button:has-text('登 录')")
        page.wait_for_timeout(3500)
    if "login" in page.url:
        print(f"  !! {role_key} 登录失败，停在 {page.url}")
        ctx.close()
        return None

    results = []
    for item in pages:
        granted = item["id"] in granted_ids
        state["console"].clear()
        state["bad_api"].clear()
        state["pageerror"].clear()
        rec = {"id": item["id"], "name": item["name"], "route": item["route"],
               "granted": granted, "hidden": item["hidden"]}
        try:
            page.goto(base + item["route"], wait_until="domcontentloaded", timeout=45000)
            page.wait_for_timeout(1500)
            text = page.evaluate("() => document.body.innerText || ''")
            rec.update({
                "text_len": len(text.strip()),
                "rows": page.locator(".el-table__body .el-table__row").count(),
                "empty": page.locator(".el-table__empty-text").count(),
                "buttons": page.locator("button").count(),
                "toast": [p for p in ERROR_PATTERNS if p in text],
                "console": state["console"][:3],
                "pageerror": state["pageerror"][:2],
                "bad_api": state["bad_api"][:3],
                "final_url": page.url,
                "is404": "/404" in page.url or "404" in text[:200],
            })
            if granted:
                ok = (rec["text_len"] > 60 and not rec["bad_api"] and not rec["toast"]
                      and not rec["console"] and not rec["pageerror"] and not rec["is404"])
            else:
                ok = rec["is404"] or rec["text_len"] < 200   # 未授权：被拦才算对
            rec["ok"] = ok
        except Exception as exc:
            rec.update({"ok": False, "error": str(exc)[:160], "final_url": page.url})
        results.append(rec)

        if not rec["ok"]:
            OUT.mkdir(parents=True, exist_ok=True)
            shot = OUT / f"{role_key}-{item['id']}.png"
            try:
                page.screenshot(path=str(shot))
                rec["screenshot"] = str(shot)
            except Exception:
                pass
        tag = "OK " if rec["ok"] else "BAD"
        print(f"  {tag} {item['id']:<5}{item['name']:<14}{rec['route']:<32}"
              f"granted={int(granted)} rows={rec.get('rows', 0):<4} "
              f"{(rec.get('toast') or rec.get('bad_api') or rec.get('console') or [''])[0]}")

    ctx.close()
    return results


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=18090)
    ap.add_argument("--role", default="all")
    args = ap.parse_args()
    base = f"http://127.0.0.1:{args.port}"

    pages, grants = menus_and_grants()
    roles = [args.role] if args.role != "all" else list(ROLE_ACCOUNT)
    all_out = {}

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        for role_key in roles:
            account = ROLE_ACCOUNT[role_key]
            granted = grants.get(role_key, set())
            print(f"\n########## {role_key}（{account}）授权 C 菜单 "
                  f"{len([x for x in pages if x['id'] in granted])} 个")
            res = walk_role(browser, role_key, account, pages, granted, base)
            if res is None:
                continue
            bad = [r for r in res if not r["ok"]]
            print(f"  → 走查 {len(res)} 页，问题 {len(bad)} 个")
            for r in bad:
                why = (r.get("toast") or r.get("bad_api") or r.get("console")
                       or r.get("pageerror") or [r.get("error", "")])[0]
                print(f"     - {r['id']} {r['name']} {r['route']} granted={int(r['granted'])} :: {why}")
            all_out[role_key] = res
        browser.close()

    OUT.mkdir(parents=True, exist_ok=True)
    (ROOT / ".local" / "audit" / "role-walk.json").write_text(
        json.dumps(all_out, ensure_ascii=False, indent=2), encoding="utf-8")
    total_bad = sum(1 for role in all_out.values() for r in role if not r["ok"])
    print(f"\n===== 合计：{len(all_out)} 角色，问题页 {total_bad} 个 =====")
    return 0 if total_bad == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
