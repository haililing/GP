# -*- coding: utf-8 -*-
"""全页面业务码扫描：某账号打开其被授权的每个页面，记录 body.code != 200 的请求。

比 walk_a_roles 更狠：后者只判 HTTP status 与页面文案，RuoYi 的鉴权失败是
「HTTP 200 + code:403」，必须读 body 才抓得到（D5/D6 就是这么漏掉的）。

用法： .venv\\Scripts\\python.exe -B .local\scan_a_bizcode_all.py --account lab_manager01
"""
import argparse
import json
from pathlib import Path

import pymysql
from playwright.sync_api import sync_playwright

ROOT = Path(r"D:\GP-WebAutoTest")
E = json.loads((ROOT / ".local" / "env.json").read_text(encoding="utf-8"))
CREDS = json.loads((ROOT / ".local" / "ruoyi-domain-runtime" / "credentials.json").read_text(encoding="utf-8"))
M = E["mysql"]
DB = "ry_asset_env_a"
FALLBACK = CREDS["lab_manager01"]["password"]


def pages_for(account):
    """账号实际角色并集能看到的 C 页面（admin 走全表）。"""
    c = pymysql.connect(host=M["host"], port=M["port"], user=M["root_user"],
                        password=M["root_password"], database=DB, charset="utf8mb4", autocommit=True)
    cur = c.cursor()
    cur.execute("SELECT menu_id,menu_name,parent_id,path,menu_type,visible FROM sys_menu WHERE status='0'")
    rows = cur.fetchall()
    by_id = {r[0]: r for r in rows}

    cur.execute("""SELECT r.role_key, r.role_id FROM sys_user u
                   JOIN sys_user_role ur ON ur.user_id=u.user_id
                   JOIN sys_role r ON r.role_id=ur.role_id WHERE u.user_name=%s""", (account,))
    roles = cur.fetchall()
    if any(rk == "admin" for rk, _ in roles):
        grants = set(by_id)
    else:
        ids = tuple(r[1] for r in roles) or (0,)
        cur.execute("SELECT DISTINCT menu_id FROM sys_role_menu WHERE role_id IN (%s)"
                    % ",".join(["%s"] * len(ids)), ids)
        grants = {r[0] for r in cur.fetchall()}
    cur.close()
    c.close()

    def route_of(row):
        parts, r = [], row
        while r is not None:
            seg = (r[3] or "").strip("/")
            if seg and seg != "#":
                parts.append(seg)
            p = by_id.get(r[2])
            if p is None or p[4] not in ("M", "C"):
                break
            r = p
        return "/" + "/".join(reversed(parts))

    out = []
    for mid, name, pid, path, mtype, visible in rows:
        if mtype != "C" or mid not in grants:
            continue
        out.append({"id": mid, "name": name, "route": route_of(by_id[mid])})
    return sorted(out, key=lambda x: x["id"]), [r[0] for r in roles]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--front", type=int, default=18090)
    ap.add_argument("--account", default="lab_manager01")
    a = ap.parse_args()
    base = f"http://127.0.0.1:{a.front}"
    pwd = CREDS[a.account]["password"] if a.account in CREDS else FALLBACK

    pages, roles = pages_for(a.account)
    print(f"##### {a.account}（真实角色 {roles}）可访问 C 页面 {len(pages)} 个\n")

    findings = []
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        ctx = browser.new_context(viewport={"width": 1500, "height": 950})
        page = ctx.new_page()
        hits = []

        def on_response(r):
            try:
                if "/dev-api/" not in r.url or "json" not in r.headers.get("content-type", ""):
                    return
                body = r.json()
                code = body.get("code") if isinstance(body, dict) else None
                if code is not None and code != 200:
                    hits.append({"code": code, "msg": body.get("msg"),
                                 "url": r.url.split("/dev-api")[-1][:110]})
            except Exception:
                pass

        page.on("response", on_response)

        page.goto(base + "/", wait_until="domcontentloaded", timeout=60000)
        page.wait_for_timeout(1200)
        page.fill("input[placeholder='账号']", a.account)
        page.fill("input[placeholder='密码']", pwd)
        page.click("button:has-text('登 录')")
        page.wait_for_timeout(4000)
        if page.locator(".el-message-box").count():
            try:
                page.get_by_role("button", name="取消").first.click(timeout=3000)
            except Exception:
                pass
            page.wait_for_timeout(600)
        if "login" in page.url:
            print("登录失败")
            return 2

        for item in pages:
            hits.clear()
            try:
                page.goto(base + item["route"], wait_until="domcontentloaded", timeout=40000)
                page.wait_for_timeout(1600)
                if page.locator(".el-message-box").count():
                    try:
                        page.get_by_role("button", name="取消").first.click(timeout=2000)
                    except Exception:
                        pass
                    page.wait_for_timeout(400)
                if hits:
                    findings.append({"page": item, "hits": list(hits)})
                    for h in hits:
                        print(f"  BAD {item['id']:<5}{item['name']:<14}{item['route']:<30}"
                              f"code={h['code']} {h['url']}")
                else:
                    print(f"  OK  {item['id']:<5}{item['name']:<14}{item['route']}")
            except Exception as exc:
                print(f"  ERR {item['id']:<5}{item['name']:<14}{item['route']:<30}{str(exc)[:70]}")
        ctx.close()
        browser.close()

    print(f"\n===== {a.account}：{len(pages)} 页，业务码非 200 的页面 {len(findings)} 个 =====")
    out = ROOT / ".local" / "audit" / f"bizcode-{a.account}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(findings, ensure_ascii=False, indent=2), encoding="utf-8")
    return 0 if not findings else 1


if __name__ == "__main__":
    raise SystemExit(main())
