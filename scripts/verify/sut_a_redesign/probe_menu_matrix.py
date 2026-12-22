"""A 系统：按岗位账号巡检「首页 + 侧边栏全部菜单」首屏（真浏览器，只读）。

用途
----
本轮验收的第一层：**每个岗位用自己的账号、独立浏览器上下文**登录，检查
①首页是否加载成功；②侧边栏有哪些菜单；③逐个菜单打开时页面是否白屏、
是否出现 403/404/409/500 业务错误、是否弹出错误通知。

只做导航与读取，不填写、不提交、不改数据。产出是浏览器取证（``probe: true``），
**不是**平台 Worker 任务证据（AGENTS.md 规则 8）。

用法
----
    .venv\\Scripts\\python.exe scripts/verify/sut_a_redesign/probe_menu_matrix.py --alias admin
    .venv\\Scripts\\python.exe scripts/verify/sut_a_redesign/probe_menu_matrix.py \
        --alias teacher01,student01,lab_manager01 --wait 1200

默认写 ``.local/aredesign/evidence/menu-matrix/<时间>-<alias>.json`` 与同名
``-<序号>-<slug>.png`` 截图（首屏）。
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))

from scripts.verify.sut_a_redesign.client import SutClient          # noqa: E402
from scripts.verify.sut_a_redesign.config import load_runtime         # noqa: E402

EVIDENCE = ROOT / ".local" / "aredesign" / "evidence" / "menu-matrix"
SKIP_URL_PARTS = ("/login",)


def frontend_origin() -> str:
    env = json.loads((ROOT / ".local" / "env.json").read_text(encoding="utf-8"))
    port = (env.get("environments") or {}).get("env_a", {}).get("frontend_port") or 18090
    return f"http://127.0.0.1:{int(port)}"


def slug(text: str) -> str:
    cleaned = re.sub(r"[^\w\u4e00-\u9fff-]+", "-", text).strip("-")
    return cleaned[:40] or "page"


def collect_menu_tree(page) -> list[dict]:
    """按 DOM 顺序收集侧边栏菜单树（含层级与父级标题）。

    RuoYi 的侧边栏结构是 ``ul.el-menu > div > li``（叶子是 ``div > a > li``，
    目录是 ``div > li.el-sub-menu > ul.el-menu--inline``）；折叠状态下子菜单
    仍在 DOM 里（只是 ``display:none``），因此无需点击展开即可递归收集。
    """
    return page.evaluate(
        """() => {
          const out = [];
          const root = document.querySelector('.sidebar-container ul.el-menu--vertical');
          if (!root) return out;
          const walk = (ul, parent) => {
            for (const el of Array.from(ul.children)) {
              const li = el.matches('li') ? el : (el.querySelector(':scope > li') || el);
              const link = el.matches('a') ? el : el.querySelector(':scope > a[href]');
              const titleEl = li.querySelector('.menu-title')
                || (link ? link.querySelector('.menu-title') : null);
              const title = titleEl ? titleEl.textContent.trim() : '';
              const subUl = li.querySelector(':scope > ul.el-menu--inline');
              if (subUl) {
                out.push({title, href: null, parent, isFolder: true});
                walk(subUl, parent ? parent + ' / ' + title : title);
              } else if (link) {
                out.push({title, href: link.getAttribute('href'), parent, isFolder: false});
              }
            }
          };
          walk(root, '');
          return out;
        }"""
    )


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--alias", required=True, help="逗号分隔的账号别名")
    parser.add_argument("--wait", type=int, default=1400, help="每次导航后的等待毫秒")
    parser.add_argument("--screenshots", action="store_true", default=True)
    parser.add_argument("--no-screenshots", dest="screenshots", action="store_false")
    parser.add_argument("--home-only", action="store_true", help="只查首页与菜单树，不逐项导航")
    args = parser.parse_args()

    aliases = [a.strip() for a in args.alias.split(",") if a.strip()]
    sut = SutClient(load_runtime())
    origin = frontend_origin()
    EVIDENCE.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")

    from playwright.sync_api import sync_playwright

    summary: list[dict] = []
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        for alias in aliases:
            token = sut.login_as(alias)
            ctx, body = sut.api_as(alias, "GET", "/asset/context")
            ctx_data = (body or {}).get("data") or {}
            out: dict = {
                "probe": True,
                "note": "浏览器取证，不作为平台任务证据（AGENTS.md 规则 8）",
                "generatedAt": datetime.now().isoformat(timespec="seconds"),
                "alias": alias,
                "frontend": origin,
                "assetContext": {
                    "http": ctx,
                    "roles": ctx_data.get("roles"),
                    "capabilities": ctx_data.get("capabilities"),
                    "colleges": ctx_data.get("colleges"),
                    "labs": ctx_data.get("labs"),
                },
                "home": {},
                "menus": [],
                "notes": [],
            }
            context = browser.new_context(viewport={"width": 1500, "height": 950})
            context.add_cookies([{"name": "Admin-Token", "value": token, "url": origin}])
            page = context.new_page()
            console_errors: list[str] = []
            page.on("console", lambda m, e=console_errors: e.append(m.text)
                    if m.type == "error" else None)

            try:
                page.goto(origin + "/index", wait_until="domcontentloaded", timeout=60000)
                page.wait_for_timeout(3500)
                home_bad: list[dict] = []
                page.on("response", lambda r, b=home_bad: _note_bad(r, origin, b))
                page.wait_for_timeout(600)
                out["home"] = {
                    "url": page.url.replace(origin, ""),
                    "title": page.title(),
                    "appMainTextLen": len(page.locator(".app-main").inner_text())
                    if page.locator(".app-main").count() else 0,
                    "notifications": [t.replace("\n", " ") for t in
                                      page.locator(".el-notification").all_inner_texts()],
                    "bad": home_bad,
                }
                menu_tree = collect_menu_tree(page)
                out["menuTree"] = menu_tree
                out["notes"].append(f"侧边栏菜单 {len(menu_tree)} 项")
            except Exception as exc:  # noqa: BLE001
                out["home"] = {"error": f"{type(exc).__name__}: {exc}"}
                out["menuTree"] = []

            if not args.home_only:
                leaves = [m for m in out["menuTree"] if not m.get("isFolder") and m.get("href")]
                for index, item in enumerate(leaves):
                    bad: list[dict] = []
                    handler = lambda r, b=bad: _note_bad(r, origin, b)  # noqa: E731
                    page.on("response", handler)
                    console_errors.clear()
                    entry = {
                        "index": index,
                        "title": item["title"],
                        "parent": item.get("parent") or "",
                        "href": item["href"],
                    }
                    try:
                        page.goto(origin + item["href"], wait_until="domcontentloaded",
                                  timeout=45000)
                        page.wait_for_timeout(args.wait)
                        entry["url"] = page.url.replace(origin, "")
                        entry["appMainTextLen"] = len(page.locator(".app-main").inner_text()) \
                            if page.locator(".app-main").count() else 0
                        entry["notifications"] = [t.replace("\n", " ")
                                                   for t in page.locator(".el-notification")
                                                   .all_inner_texts()]
                        entry["messages"] = [t.replace("\n", " ")
                                             for t in page.locator(".el-message").all_inner_texts()]
                        entry["bad"] = bad
                        entry["consoleErrors"] = console_errors[:5]
                        if args.screenshots:
                            shot = EVIDENCE / (
                                f"{stamp}-{alias}-{index:02d}-{slug(item['title'])}.png")
                            try:
                                page.screenshot(path=str(shot), full_page=False)
                                entry["screenshot"] = str(shot.relative_to(ROOT))
                            except Exception:  # noqa: BLE001
                                pass
                    except Exception as exc:  # noqa: BLE001
                        entry["error"] = f"{type(exc).__name__}: {exc}"
                        entry["bad"] = bad
                    finally:
                        page.remove_listener("response", handler)
                    out["menus"].append(entry)
                    if entry.get("bad") or entry.get("notifications") or entry.get("error"):
                        print(f"[{alias}] !! {entry['title']} {item['href']}", flush=True)
                        for b in entry.get("bad", []):
                            print("      ", json.dumps(b, ensure_ascii=False), flush=True)
                        for n in entry.get("notifications", []):
                            print("       NOTIFY", n[:160], flush=True)
                    else:
                        print(f"[{alias}] ok {entry['title']} {item['href']} "
                              f"len={entry.get('appMainTextLen')}", flush=True)

            path = EVIDENCE / f"{stamp}-{alias}.json"
            path.write_text(json.dumps(out, ensure_ascii=False, indent=2, default=str),
                            encoding="utf-8")
            bad_menus = [m for m in out["menus"]
                         if m.get("bad") or m.get("notifications") or m.get("error")]
            summary.append({
                "alias": alias,
                "evidence": str(path.relative_to(ROOT)),
                "roles": out["assetContext"]["roles"],
                "capabilities": len(out["assetContext"]["capabilities"] or []),
                "menus": len(out["menuTree"]),
                "leavesChecked": len(out["menus"]),
                "badMenus": [{"title": m["title"], "href": m["href"],
                              "bad": m.get("bad"), "notifications": m.get("notifications")}
                             for m in bad_menus],
                "home": out["home"],
            })
            context.close()
        browser.close()

    index_path = EVIDENCE / f"{stamp}-summary.json"
    index_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2, default=str),
                          encoding="utf-8")
    print("\n=== SUMMARY ===")
    for row in summary:
        print(f"{row['alias']:<16} roles={row['roles']} caps={row['capabilities']} "
              f"menus={row['menus']} bad={len(row['badMenus'])}")
        for b in row["badMenus"]:
            codes = {(x.get("code"), x.get("status")) for x in (b.get("bad") or [])}
            print(f"    - {b['title']} {b['href']} {sorted(codes)}")
    print("summary:", index_path)


def _note_bad(resp, origin: str, bucket: list[dict]) -> None:
    url = resp.url
    if origin not in url:
        return
    if any(part in url for part in SKIP_URL_PARTS):
        return
    try:
        body = resp.json()
    except Exception:  # noqa: BLE001
        body = None
    code = body.get("code") if isinstance(body, dict) else None
    if resp.status >= 400 or (code not in (None, 200)):
        data = body.get("data") if isinstance(body, dict) else None
        bucket.append({
            "url": url.replace(origin, ""),
            "status": resp.status,
            "code": code,
            "msg": body.get("msg") if isinstance(body, dict) else None,
            "errorCode": data.get("errorCode") if isinstance(data, dict) else None,
        })


if __name__ == "__main__":
    main()
