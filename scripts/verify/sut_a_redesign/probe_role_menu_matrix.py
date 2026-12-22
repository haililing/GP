"""A 系统 P13 复核：按角色逐个菜单核对「持有权限 / 真实能力 / 侧边栏可见 / 接口可读」。

目的
----
P13 为了消除「菜单点开就 403」，在前端按 `/asset/context.capabilities` 收口 A 业务菜单
（``src/utils/assetMenuAccess.js``）。收口本身可能过头：**把本来能用的功能入口一起藏掉**。

本脚本因此不只统计「有几个菜单 403」，而是对每个角色建立一条三元组：

    角色 ｜ 菜单（path / perms） ｜ 期望可见？

``期望可见`` 同时给出两种口径，互为交叉验证：

1. ``expect_cap``：持有菜单权限 ∧ 路由未被菜单配置隐藏 ∧ 该菜单所需动作在
   ``/asset/context.capabilities`` 里 —— 这是 P13 自己用的判据（镜子，用来发现
   「能力表与后端鉴权不一致」）。
2. ``expect_api``：持有菜单权限 ∧ 路由未被菜单配置隐藏 ∧ **该角色直连该菜单的主列表接口
   返回 200** —— 这是后端真实鉴权的判据（尺子，功能合法就该有入口）。

两者不一致的条目就是缺陷：

* ``HIDDEN_LEGIT``：``expect_api`` 为真但侧边栏没有 → 藏掉了合法入口。
* ``HIDE_MASKED_403``：``expect_api`` 为真但侧边栏没有、且 ``expect_cap`` 为假
  → 前端用「隐藏入口」代替了后端本该有的能力，能力表与真实鉴权不一致。
* ``VISIBLE_403``：侧边栏有、点开却 4xx/5xx → 入口与能力不一致（P13 想解决的那类）。

只读：除登录写 ``login_date`` 外不写任何业务数据；全部请求为 GET。
产出是浏览器/接口取证（``probe: true``），不是平台 Worker 任务证据（AGENTS.md 规则 8）。

用法
----
    # 全量 25 个账号（默认 env_variant）
    .venv\\Scripts\\python.exe scripts/verify/sut_a_redesign/probe_role_menu_matrix.py

    # 指定角色、跳过逐页导航（只取侧边栏 + 接口）
    .venv\\Scripts\\python.exe scripts/verify/sut_a_redesign/probe_role_menu_matrix.py \\
        --aliases admin,teacher01,student01 --no-navigate

环境
----
``--env`` 取 ``.local/env.json`` 里的环境名（默认 ``env_variant``），据此得到前端端口、后端端口
与库名；凭据仍从 ``.local/a-redesign-runtime.json`` 进程内读取，不打印。
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
import traceback
from datetime import datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))

from scripts.verify.sut_a_redesign.client import SutClient  # noqa: E402
from scripts.verify.sut_a_redesign.config import (  # noqa: E402
    DbConfig,
    RuntimeConfig,
    load_runtime,
)

EVIDENCE_ROOT = ROOT / ".local" / "aredesign" / "evidence" / "role-menu"

# 25 个演示账号（与 .local/a-redesign-runtime.json 一致）；--aliases all 时全跑。
DEFAULT_ALIASES = [
    "admin", "asset_mgr", "lab_manager01", "lab_manager02", "lab_manager06",
    "teacher01", "student01", "technician01", "technician02", "auditor01",
    "clerk101", "clerk102", "appr101", "appr102", "schclerk", "schappr",
    "procure", "finance", "inspector", "noscope", "dual", "teacher102",
    "revokee", "safetydual", "lab_user01",
]

# 关键角色：额外拍整页截图（侧边栏之外还要看首屏）。
KEY_ROLES = {"admin", "teacher01", "student01", "lab_manager01", "clerk101",
             "finance", "auditor01", "appr101", "schappr", "inspector"}

# 真实 A 业务角色键（AssetRoleCapabilities 登记过的）。``admin``/``common`` 不算：
# 系统管理员按设计没有 A 业务权，其业务菜单应当被收口（HANDOVER §1.1 D1）。
ASSET_ROLE_KEYS = {
    "teacher", "student", "lab_manager", "asset_college_clerk", "asset_college_approver",
    "asset_school_clerk", "asset_school_approver", "asset_procurement", "asset_finance",
    "technician", "asset_safety_inspector", "auditor", "lab_user",
}

# 前端 permission store 里刻意从导航隐藏、但仍保留路由的页面（P11：只从列表行进入）
NAV_HIDDEN_COMPONENTS = {"asset/transfer/history"}

# 用户点名的重点入口：即使不是缺陷也要在结论里点名给出状态。
FOCUS_MENU_IDS = [2000, 2510, 3172, 2570, 2600, 2700, 2800, 3100, 2101, 2201, 3102]

# ---------------------------------------------------------------------------
# 菜单 → 主列表接口（页面打开后第一个必须成功的读接口）
#
# 来源：D:\RuoYi-Vue3\src\views 里各页面 setup 的首个 list/options 调用；
# 技术档案与配件页先选设备，所以门口那张表就是 /asset/device/list。
# `api2` 是选中设备后的子资源（有 deviceId 才探）。
# ---------------------------------------------------------------------------
MENU_PROBES: dict[int, dict[str, Any]] = {
    2000: {"api": "/asset/workbench"},
    3102: {"api": "/asset/business-grant/list", "params": {"pageNum": 1, "pageSize": 10}},
    2101: {"api": "/asset/device/list", "params": {"pageNum": 1, "pageSize": 10}},
    2108: {"api": "/asset/loans", "params": {"pageNum": 1, "pageSize": 10}},
    2118: {"api": "/asset/loans", "params": {"pageNum": 1, "pageSize": 10}},
    2400: {"api": "/asset/device-acceptances", "params": {"pageNum": 1, "pageSize": 10}},
    2401: {"api": "/asset/custody-changes", "params": {"pageNum": 1, "pageSize": 10}},
    2402: {"api": "/asset/loans", "params": {"pageNum": 1, "pageSize": 10}},
    3109: {"api": "/asset/purchases/list", "params": {"pageNum": 1, "pageSize": 10}},
    2403: {"api": "/asset/loans", "params": {"pageNum": 1, "pageSize": 10}},
    3110: {"api": "/asset/fund/projects/list", "params": {"pageNum": 1, "pageSize": 10}},
    2500: {"api": "/asset/reservations/available-devices",
           "params": {"pageNum": 1, "pageSize": 10}},
    3111: {"api": "/asset/approval/tasks", "params": {"pageNum": 1, "pageSize": 10}},
    2530: {"api": "/asset/reservations", "params": {"pageNum": 1, "pageSize": 10}},
    3135: {"api": "/asset/procurements", "params": {"pageNum": 1, "pageSize": 10}},
    3137: {"api": "/asset/receipts", "params": {"pageNum": 1, "pageSize": 10}},
    2510: {"api": "/asset/device/list", "api2": "/asset/devices/{deviceId}/documents",
           "params": {"pageNum": 1, "pageSize": 1}},
    3138: {"api": "/asset/suppliers", "params": {"pageNum": 1, "pageSize": 10}},
    2570: {"api": "/asset/device/list", "api2": "/asset/devices/{deviceId}/accessories",
           "params": {"pageNum": 1, "pageSize": 1}},
    3154: {"api": "/asset/registrations", "params": {"pageNum": 1, "pageSize": 10}},
    2520: {"api": "/asset/transfers", "params": {"pageNum": 1, "pageSize": 10}},
    2580: {"api": "/asset/transfers", "params": {"pageNum": 1, "pageSize": 10}},
    3156: {"api": "/asset/finance-records", "params": {"pageNum": 1, "pageSize": 10}},
    3172: {"api": "/asset/usages", "params": {"pageNum": 1, "pageSize": 10}},
    3173: {"api": "/asset/access-grants", "params": {"pageNum": 1, "pageSize": 10}},
    2600: {"api": "/asset/scrap/list", "params": {"pageNum": 1, "pageSize": 10}},
    2900: {"api": "/asset/safety/items", "params": {"pageNum": 1, "pageSize": 10}},
    3000: {"api": "/asset/inventory/tasks", "params": {"pageNum": 1, "pageSize": 10}},
    3100: {"api": "/asset/reports/summary"},
    2201: {"api": "/asset/maintenance/orders", "params": {"pageNum": 1, "pageSize": 10}},
    2202: {"api": "/asset/maintenance/orders", "params": {"pageNum": 1, "pageSize": 10}},
    2404: {"api": "/asset/maintenance/orders", "params": {"pageNum": 1, "pageSize": 10}},
    2700: {"api": "/asset/maintenance-plans/list", "params": {"pageNum": 1, "pageSize": 10}},
    2800: {"api": "/asset/calibrations/list", "params": {"pageNum": 1, "pageSize": 10}},
    2301: {"api": "/asset/lab/list", "params": {"pageNum": 1, "pageSize": 10}},
    2302: {"api": "/asset/category/list", "params": {"pageNum": 1, "pageSize": 10}},
    2303: {"api": "/asset/department/options"},
    # 系统管理类：只为「可见但 403」检查保留，不参与 A 业务缺陷归类
    107: {"api": "/system/notice/list", "params": {"pageNum": 1, "pageSize": 10},
          "system": True},
}

# 前端过滤表镜像（src/utils/assetMenuAccess.js 的 MENU_ACTIONS）：用于「P13 自己的判据」。
MENU_ACTIONS: list[tuple[str, list[str]]] = [
    ("/asset/device", ["DEVICE_READ"]),
    ("/asset/loan", ["LOAN_READ"]),
    ("/asset/return", ["LOAN_READ"]),
    ("/asset/handover", ["LOAN_READ"]),
    ("/asset/return-inspection", ["LOAN_READ"]),
    ("/asset/acceptance", ["ACCEPTANCE_READ"]),
    ("/asset/custody", ["CUSTODY_READ"]),
    ("/asset/purchase", ["PURCHASE_READ"]),
    ("/asset/fund", ["FUND_READ"]),
    ("/asset/approval", ["PURCHASE_APPROVE", "LOAN_APPROVE", "TRANSFER_APPROVE",
                         "DISPOSAL_APPROVE", "INVENTORY_APPROVE", "MAINTENANCE_BUDGET",
                         "GRANT_APPROVE",
                         # 2026-12-09 19:1x 修复：财务在「财务额度核验」节点有真实待办，
                         # 但 finance 没有 *_APPROVE；前端动作表补 FUND_VERIFY
                         "FUND_VERIFY"]),
    ("/asset/available-assets", ["RESERVATION_READ"]),
    ("/asset/reservations", ["RESERVATION_READ"]),
    ("/asset/usage-records", ["RESERVATION_READ"]),
    ("/asset/procurement", ["PROCUREMENT_READ"]),
    ("/asset/receipt", ["RECEIPT_READ"]),
    ("/asset/technical", ["DEVICE_READ"]),
    ("/asset/supplier", ["PROCUREMENT_READ"]),
    ("/asset/accessories", ["DEVICE_READ"]),
    ("/asset/registration", ["REGISTRATION_READ"]),
    ("/asset/transfer", ["TRANSFER_READ"]),
    ("/asset/finance-record", ["FINANCE_READ"]),
    ("/asset/usage", ["USAGE_READ"]),
    ("/asset/access-grant", ["ACCESS_GRANT_READ"]),
    ("/asset/scrap", ["DISPOSAL_READ"]),
    ("/asset/safety", ["SAFETY_READ"]),
    ("/asset/inventory", ["INVENTORY_READ"]),
    ("/asset/reports", ["REPORT_READ"]),
    ("/maintenance/order", ["MAINTENANCE_READ"]),
    ("/maintenance/record", ["MAINTENANCE_READ"]),
    ("/maintenance/acceptance", ["MAINTENANCE_READ"]),
    ("/maintenance/plan", ["PLAN_READ"]),
    ("/maintenance/calibration", ["CALIBRATION_READ"]),
]

SIDEBAR_JS = """() => {
  const out = [];
  const root = document.querySelector('.sidebar-container ul.el-menu--vertical')
    || document.querySelector('.sidebar-container ul.el-menu');
  if (!root) return {ok: false, items: out, reason: 'no .sidebar-container ul.el-menu'};
  const walk = (ul, parent) => {
    for (const el of Array.from(ul.children)) {
      const li = el.matches('li') ? el : (el.querySelector(':scope > li') || el);
      if (!li) continue;
      const link = el.matches('a') ? el : el.querySelector(':scope > a[href]');
      const titleEl = li.querySelector('.menu-title')
        || (link ? link.querySelector('.menu-title') : null);
      const title = titleEl ? titleEl.textContent.trim()
        : (li.textContent || '').trim().slice(0, 30);
      const subUl = li.querySelector(':scope > ul.el-menu--inline');
      if (subUl) {
        out.push({title, href: null, parent, folder: true});
        walk(subUl, parent ? parent + ' / ' + title : title);
      } else {
        out.push({title, href: link ? link.getAttribute('href') : null,
                  parent, folder: false});
      }
    }
  };
  walk(root, '');
  return {ok: true, items: out};
}"""


# --------------------------------------------------------------------------- 工具
def norm_path(value: str | None) -> str:
    """统一成 ``/a/b``，去掉 hash 前缀、查询串和尾斜杠。"""
    if not value:
        return ""
    path = value.split("#", 1)[1] if "#" in value and value.index("#") < 2 else value
    path = path.split("?", 1)[0]
    if path.startswith("#"):
        path = path[1:]
    if not path.startswith("/"):
        path = "/" + path
    return path.rstrip("/") or "/"


def join_path(parent: str, child: str) -> str:
    if not child:
        return parent or ""
    if child.startswith("/"):
        return child.rstrip("/")
    base = (parent or "").rstrip("/")
    return (base + "/" + child).replace("//", "/").rstrip("/")


def required_actions(full_path: str) -> list[str] | None:
    for prefix, actions in MENU_ACTIONS:
        if full_path == prefix or full_path.startswith(prefix + "/"):
            return actions
    return None


def slug(text: str) -> str:
    cleaned = re.sub(r"[^\w\u4e00-\u9fff-]+", "-", text or "").strip("-")
    return cleaned[:40] or "x"


def load_env(name: str) -> dict[str, Any]:
    env = json.loads((ROOT / ".local" / "env.json").read_text(encoding="utf-8"))
    item = (env.get("environments") or {}).get(name)
    if not item:
        raise SystemExit(f".local/env.json 没有环境 {name!r}")
    return {
        "name": name,
        "frontend": f"http://127.0.0.1:{int(item['frontend_port'])}",
        "backend": f"http://127.0.0.1:{int(item['backend_port'])}",
        "db": item["db"],
    }


def runtime_for(env: dict[str, Any]) -> RuntimeConfig:
    base = load_runtime()
    return RuntimeConfig(
        base_url=env["backend"],
        db=DbConfig(host=base.db.host, port=base.db.port, user=base.db.user,
                    password=base.db.password, database=env["db"]),
        users=base.users,
        run_key=base.run_key,
    )


# --------------------------------------------------------------------------- 基准
def load_menu_baseline(sut: SutClient) -> dict[str, Any]:
    """sys_menu(type=C) + sys_role_menu + sys_user_role → 权威菜单基准。"""
    menus = sut.db_read(
        "SELECT menu_id, parent_id, menu_name, path, component, perms, menu_type, "
        "visible, status, order_num FROM sys_menu WHERE menu_type IN ('M','C') "
        "AND status='0' ORDER BY parent_id, order_num, menu_id")
    role_menu = sut.db_read("SELECT role_id, menu_id FROM sys_role_menu")
    users = sut.db_read(
        "SELECT u.user_id, u.user_name, r.role_id, r.role_key FROM sys_user u "
        "LEFT JOIN sys_user_role ur ON ur.user_id=u.user_id "
        "LEFT JOIN sys_role r ON r.role_id=ur.role_id WHERE u.del_flag='0'")

    by_id = {int(m["menu_id"]): m for m in menus}

    def full_path(menu_id: int, depth: int = 0) -> str:
        menu = by_id.get(menu_id)
        if menu is None:
            return ""
        own = str(menu["path"] or "")
        parent = int(menu["parent_id"] or 0)
        if parent and parent in by_id and depth < 5:
            return join_path(full_path(parent, depth + 1), own)
        return join_path("", own)

    menu_paths = {mid: full_path(mid) for mid in by_id}

    role_menus: dict[int, set[int]] = {}
    for row in role_menu:
        role_menus.setdefault(int(row["role_id"]), set()).add(int(row["menu_id"]))

    user_roles: dict[str, list[dict[str, Any]]] = {}
    for row in users:
        name = row["user_name"]
        user_roles.setdefault(name, [])
        if row.get("role_key"):
            user_roles[name].append({"roleId": int(row["role_id"]),
                                     "roleKey": row["role_key"]})
    return {
        "menus": {mid: {
            "menuId": mid,
            "name": m["menu_name"],
            "parentId": int(m["parent_id"] or 0),
            "path": str(m["path"] or ""),
            "fullPath": menu_paths.get(mid, ""),
            "component": m["component"],
            "perms": m["perms"],
            "type": m["menu_type"],
            "visible": m["visible"],
            "configVisible": str(m["visible"]) == "0",
        } for mid, m in by_id.items()},
        "roleMenus": {rid: sorted(ids) for rid, ids in role_menus.items()},
        "userRoles": user_roles,
    }


def held_menus(alias: str, baseline: dict[str, Any], context: dict[str, Any]) -> tuple[set[int], list[str]]:
    """该账号真实持有的 C 菜单 id 集合。

    用户别名 → user_name：``.local/a-redesign-runtime.json`` 的 users.<alias>.username。
    超管（userId=1）在 RuoYi 里绕过 sys_role_menu（selectMenuTreeAll），按「全部菜单」处理；
    是否真的能用仍由后端逐接口鉴权决定 —— 这正是要核对的地方。
    """
    menus = baseline["menus"]
    c_menu_ids = {mid for mid, m in menus.items() if m["type"] == "C"}
    if int(context.get("userId") or 0) == 1:
        return c_menu_ids, ["__super_admin__"]
    roles = context.get("_roleIds") or []
    ids: set[int] = set()
    for rid in roles:
        ids |= set(baseline["roleMenus"].get(int(rid), []))
    return ids & c_menu_ids, []


def flatten_routers(routes: list[dict[str, Any]]) -> list[dict[str, Any]]:
    leaves: list[dict[str, Any]] = []

    def walk(items: list[dict[str, Any]], parent: str) -> None:
        for route in items or []:
            full = join_path(parent, str(route.get("path") or ""))
            kids = route.get("children") or []
            meta = route.get("meta") or {}
            if kids:
                walk(kids, full)
            else:
                leaves.append({
                    "path": full,
                    "title": meta.get("title"),
                    "component": route.get("component") if isinstance(route.get("component"), str) else None,
                    "hidden": bool(route.get("hidden")),
                })

    walk(routes, "")
    return leaves


# --------------------------------------------------------------------------- 探针
def _rows_of(body: Any) -> list[dict[str, Any]]:
    data = body.get("data") if isinstance(body, dict) else None
    if isinstance(data, dict):
        rows = data.get("rows")
        if isinstance(rows, list):
            return [r for r in rows if isinstance(r, dict)]
    if isinstance(data, list):
        return [r for r in data if isinstance(r, dict)]
    return []


def probe_api(sut: SutClient, alias: str, spec: dict[str, Any]) -> dict[str, Any]:
    """主列表接口 +（可选）子资源接口。

    技术档案 / 配件清单都先选设备，所以「这个入口能不能用」= 设备列表能不能读；
    再拿第一台可见设备去读它的文档 / 配件子资源，避免把「页面能开但内容 403」当成通过。
    """
    api = spec["api"]
    status, body = sut.api_as(alias, "GET", api, params=dict(spec.get("params") or {}))
    out: dict[str, Any] = {
        "api": api,
        "status": status,
        "code": body.get("code") if isinstance(body, dict) else None,
        "msg": (body.get("msg") if isinstance(body, dict) else None),
    }
    if status == 200 and isinstance(body, dict) and isinstance(body.get("data"), dict):
        out["total"] = body["data"].get("total")
    if spec.get("api2") and status == 200:
        device_id = None
        for row in _rows_of(body):
            if row.get("deviceId"):
                device_id = int(row["deviceId"])
                break
        if device_id is None:
            st_dev, dev_body = sut.api_as(alias, "GET", "/asset/device/list",
                                          params={"pageNum": 1, "pageSize": 1})
            if st_dev == 200:
                for row in _rows_of(dev_body):
                    if row.get("deviceId"):
                        device_id = int(row["deviceId"])
                        break
        if device_id:
            api2 = spec["api2"].format(deviceId=device_id)
            status2, body2 = sut.api_as(alias, "GET", api2,
                                        params={"pageNum": 1, "pageSize": 5})
            out["api2"] = api2
            out["status2"] = status2
            out["code2"] = body2.get("code") if isinstance(body2, dict) else None
            out["msg2"] = (body2.get("msg") if isinstance(body2, dict) else None)
        else:
            out["api2Note"] = "没有可见设备，子资源无法探测"
    return out


def api_ok(result: dict[str, Any]) -> bool:
    """功能是否真的可用：主接口 200；有子资源时子资源也要 200。"""
    if result.get("status") != 200:
        return False
    if "status2" in result and result["status2"] not in (200, None):
        return False
    return True


def note_bad(resp, origin: str, bucket: list[dict[str, Any]]) -> None:
    url = resp.url
    if origin not in url or "/login" in url:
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
            "errorCode": data.get("errorCode") if isinstance(data, dict) else None,
            "msg": body.get("msg") if isinstance(body, dict) else None,
        })


def probe_alias(browser, sut: SutClient, alias: str, origin: str, baseline: dict[str, Any],
                args, out_dir: Path) -> dict[str, Any]:
    entry: dict[str, Any] = {
        "probe": True,
        "note": "浏览器取证，不作为平台任务证据（AGENTS.md 规则 8）",
        "alias": alias,
        "generatedAt": datetime.now().isoformat(timespec="seconds"),
        "env": args.env,
        "frontend": origin,
        "backend": sut.runtime.base_url,
        "db": sut.runtime.db.database,
        "defects": [],
        "menus": [],
    }
    token = sut.login_as(alias)
    st_ctx, ctx_body = sut.api_as(alias, "GET", "/asset/context")
    ctx = (ctx_body or {}).get("data") or {}
    roles = ctx.get("roles") or []
    caps = set(ctx.get("capabilities") or [])
    username, _ = sut.runtime.creds(alias)
    role_rows = baseline["userRoles"].get(username) or []
    ctx["_roleIds"] = [r["roleId"] for r in role_rows]
    held, notes = held_menus(alias, baseline, ctx)
    entry.update({
        "username": username,
        "contextHttp": st_ctx,
        "roles": roles,
        "roleKeysFromDb": [r["roleKey"] for r in role_rows],
        "hasAssetRole": any(rk in ASSET_ROLE_KEYS for rk in roles),
        "capabilities": sorted(caps),
        "scopes": ctx.get("scopes") or [],
        "colleges": ctx.get("colleges") or [],
        "labs": ctx.get("labs") or [],
        "heldMenuItemCount": len(held),
        "baseNotes": notes,
    })

    # 路由真值（前端收到的原始路由树，包含 visible=1 的隐藏项）
    st_r, routers_body = sut.api_as(alias, "GET", "/getRouters")
    route_leaves = flatten_routers((routers_body or {}).get("data") or [])
    entry["getRoutersHttp"] = st_r
    entry["routeLeafCount"] = len(route_leaves)
    routed = {norm_path(r["path"]): r for r in route_leaves}

    # 侧边栏实渲染
    context = browser.new_context(viewport={"width": 1500, "height": 950})
    context.add_cookies([{"name": "Admin-Token", "value": token, "url": origin}])
    page = context.new_page()
    page_errors: list[str] = []
    page.on("console", lambda m: page_errors.append(m.text) if m.type == "error" else None)
    sidebar_ok = False
    try:
        page.goto(origin + "/index", wait_until="domcontentloaded", timeout=60000)
        page.wait_for_timeout(args.wait)
        sidebar = page.evaluate(SIDEBAR_JS)
        sidebar_ok = bool(sidebar.get("ok"))
        rendered = sidebar.get("items") or []
        entry["sidebar"] = {
            "ok": sidebar_ok,
            "reason": sidebar.get("reason"),
            "items": rendered,
            "leaves": [i["title"] for i in rendered if not i.get("folder")],
        }
        entry["home"] = {
            "url": norm_path(page.url.replace(origin, "")),
            "title": page.title(),
            "appMainTextLen": len(page.locator(".app-main").inner_text())
            if page.locator(".app-main").count() else 0,
        }
        shot = out_dir / f"sidebar-{alias}.png"
        try:
            box = page.locator(".sidebar-container")
            if box.count():
                box.first.screenshot(path=str(shot))
                entry["sidebarScreenshot"] = str(shot.relative_to(ROOT))
            if alias in KEY_ROLES:
                full = out_dir / f"home-{alias}.png"
                page.screenshot(path=str(full), full_page=False)
                entry["homeScreenshot"] = str(full.relative_to(ROOT))
        except Exception:  # noqa: BLE001
            pass
    except Exception as exc:  # noqa: BLE001
        entry["sidebar"] = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
        entry["home"] = {"error": "sidebar probe failed"}
        page.close()
        context.close()
        return entry

    rendered_paths = {norm_path(i["href"]) for i in (entry["sidebar"].get("items") or [])
                      if i.get("href")}

    # 设备 id 供 2510/2570 子资源探针使用（probe_api 内部自行取第一台可见设备）

    for mid in sorted(held):
        menu = baseline["menus"].get(mid)
        if not menu:
            continue
        full = menu["fullPath"]
        spec = MENU_PROBES.get(mid) or {}
        actions = required_actions(full)
        cap_ok = None if actions is None else any(a in caps for a in actions)
        api_result: dict[str, Any] | None = None
        if spec.get("api"):
            try:
                api_result = probe_api(sut, alias, spec)
            except Exception as exc:  # noqa: BLE001
                api_result = {"api": spec["api"], "status": None,
                              "error": f"{type(exc).__name__}: {exc}"}
        is_rendered = norm_path(full) in rendered_paths
        route = routed.get(norm_path(full))
        config_visible = menu["configVisible"]
        # RuoYi 顶层 C 菜单会被包一层隐藏的 "/" 框架（如 /workbench），子项自己可见
        router_visible = True if route is None else (not route["hidden"])
        usable = api_ok(api_result) if api_result else None
        expect_cap = bool(config_visible and (cap_ok is not False))
        expect_api = bool(config_visible and usable and route is not None)
        record = {
            "menuId": mid,
            "title": menu["name"],
            "path": full,
            "perms": menu["perms"],
            "component": menu["component"],
            "configVisible": config_visible,
            "routeHidden": None if route is None else route["hidden"],
            "routerVisible": router_visible,
            "inRouters": route is not None,
            "rendered": is_rendered,
            "requiredCapabilities": actions,
            "capabilityPresent": cap_ok,
            "api": api_result,
            "apiUsable": usable,
            "expectCap": expect_cap,
            "expectApi": expect_api,
            "systemMenu": bool(spec.get("system")),
            "focus": mid in FOCUS_MENU_IDS,
        }
        record["defects"] = _classify(record, entry["hasAssetRole"])
        entry["menus"].append(record)

    # 超管台账：admin 的业务菜单已按设计隐藏，但接口对超管仍 200 —— 属「隐藏≠权限」的观察项
    if not entry["hasAssetRole"]:
        entry["adminApiStillOpen"] = [
            {"menuId": m["menuId"], "title": m["title"], "path": m["path"],
             "api": (m.get("api") or {}).get("api"),
             "status": (m.get("api") or {}).get("status")}
            for m in entry["menus"]
            if not m["rendered"] and (m.get("api") or {}).get("status") == 200
        ]

    # 可见但点开 4xx/5xx：逐页真导航（只对 A 业务与系统菜单的可见叶子）
    if not args.no_navigate:
        entry["navigations"] = []
        for item in entry["sidebar"].get("items") or []:
            if item.get("folder") or not item.get("href"):
                continue
            path = norm_path(item["href"])
            if path in ("/index", "/"):
                continue
            bad: list[dict[str, Any]] = []
            handler = lambda r, b=bad: note_bad(r, origin, b)  # noqa: E731
            page.on("response", handler)
            nav = {"title": item["title"], "path": path}
            nav["menuIdHint"] = _menu_id_by_path(baseline, path)
            try:
                page.goto(origin + path, wait_until="domcontentloaded", timeout=45000)
                page.wait_for_timeout(args.nav_wait)
                nav["url"] = norm_path(page.url.replace(origin, ""))
                nav["appMainTextLen"] = len(page.locator(".app-main").inner_text()) \
                    if page.locator(".app-main").count() else 0
                nav["bad"] = bad
                nav["notifications"] = [t.replace("\n", " ")
                                        for t in page.locator(".el-notification")
                                        .all_inner_texts()]
                nav["messages"] = [t.replace("\n", " ")
                                   for t in page.locator(".el-message").all_inner_texts()]
            except Exception as exc:  # noqa: BLE001
                nav["error"] = f"{type(exc).__name__}: {exc}"
                nav["bad"] = bad
            finally:
                page.remove_listener("response", handler)
            entry["navigations"].append(nav)
            if nav.get("bad") or nav.get("error"):
                # 403 的可见入口 = 缺陷；同时回填到 menu 记录
                codes = sorted({(b.get("status"), b.get("code")) for b in nav.get("bad") or []})
                entry["defects"].append({
                    "kind": "VISIBLE_403",
                    "menuId": nav.get("menuIdHint"),
                    "title": item["title"],
                    "path": path,
                    "detail": [f"HTTP{c[0]}/code{c[1]}" for c in codes][:6],
                })
                for rec in entry["menus"]:
                    if rec["menuId"] == nav.get("menuIdHint"):
                        rec["pageBad"] = nav["bad"]
                        rec["pageBadCodes"] = [f"HTTP{c[0]}/code{c[1]}" for c in codes]
                        if "VISIBLE_403" not in rec["defects"]:
                            rec["defects"].append("VISIBLE_403")

    for rec in entry["menus"]:
        for kind in rec["defects"]:
            if kind in ("VISIBLE_403", "NOT_IN_ROUTERS"):
                continue
            entry["defects"].append({
                "kind": kind,
                "menuId": rec["menuId"],
                "title": rec["title"],
                "path": rec["path"],
                "perms": rec["perms"],
                "capabilityPresent": rec["capabilityPresent"],
                "requiredCapabilities": rec["requiredCapabilities"],
                "api": (rec.get("api") or {}).get("api"),
                "apiStatus": (rec.get("api") or {}).get("status"),
                "apiStatus2": (rec.get("api") or {}).get("status2"),
            })

    entry["renderedCount"] = len(rendered_paths)
    entry["sidebarOk"] = sidebar_ok
    entry["consoleErrors"] = page_errors[:8]
    page.close()
    context.close()
    return entry


def _menu_id_by_path(baseline: dict[str, Any], path: str) -> int | None:
    for mid, menu in baseline["menus"].items():
        if norm_path(menu["fullPath"]) == path:
            return mid
    return None


def _classify(record: dict[str, Any], has_asset_role: bool) -> list[str]:
    """单条 (角色, 菜单) 的缺陷归类。

    只对「菜单配置可见 + 路由真的下发给该角色 + 有登记主接口」的条目判缺陷：
    * 没被授予父目录的孤儿菜单行 → NOT_IN_ROUTERS（权限数据问题，不算到 P13 头上）；
    * 菜单表自己标了隐藏 → CONFIG_HIDDEN；
    * 前端刻意从导航隐藏但保留路由 → DESIGN_NAV_HIDDEN；
    * 没有登记主接口（系统管理类）→ 不判 A 业务缺陷。
    """
    if not record["inRouters"]:
        return ["NOT_IN_ROUTERS"]
    if not record["configVisible"] or record["routeHidden"]:
        return ["CONFIG_HIDDEN"]
    if record["component"] in NAV_HIDDEN_COMPONENTS:
        return ["DESIGN_NAV_HIDDEN"]
    if not record.get("api"):
        return []
    if not has_asset_role:
        # 系统管理员（或只有 common）：按 P13 设计业务菜单应隐藏，只核对「可见是否可用」
        if record["rendered"] and not record["expectApi"]:
            out = ["VISIBLE_BUT_USELESS"]
            if record.get("pageBad"):
                out.append("VISIBLE_403")
            return out
        return []
    out = []
    if record["expectApi"] and not record["rendered"]:
        out.append("HIDDEN_LEGIT")
        if record["capabilityPresent"] is False:
            out.append("HIDE_MASKED_403")
    elif not record["expectApi"] and record["rendered"]:
        # 侧边栏里有、后端接口不放行：入口与能力不一致
        out.append("VISIBLE_BUT_USELESS")
    if record.get("pageBad"):
        out.append("VISIBLE_403")
    return out


def reclassify(payload: dict[str, Any]) -> dict[str, Any]:
    """不重跑浏览器，只用已落盘的记录重算缺陷（分类规则改了以后用）。"""
    for entry in payload.get("roles") or []:
        if entry.get("error"):
            continue
        has_asset_role = bool(entry.get("hasAssetRole"))
        for record in entry.get("menus") or []:
            record["defects"] = _classify(record, has_asset_role)
        entry["defects"] = []
        for record in entry["menus"]:
            for kind in record["defects"]:
                if kind in ("NOT_IN_ROUTERS",):
                    continue
                item = {
                    "kind": kind, "menuId": record["menuId"], "title": record["title"],
                    "path": record["path"], "perms": record["perms"],
                    "capabilityPresent": record["capabilityPresent"],
                    "requiredCapabilities": record["requiredCapabilities"],
                    "api": (record.get("api") or {}).get("api"),
                    "apiStatus": (record.get("api") or {}).get("status"),
                    "apiStatus2": (record.get("api") or {}).get("status2"),
                }
                if getattr(record, "get", None) and record.get("pageBadCodes"):
                    item["detail"] = record["pageBadCodes"]
                entry["defects"].append(item)
    payload["matrix"] = build_matrix(payload.get("roles") or [])
    return payload



# --------------------------------------------------------------------------- 主流程
def main() -> None:
    parser = argparse.ArgumentParser(description="P13 角色-菜单-能力矩阵（只读）")
    parser.add_argument("--aliases", default="all", help="逗号分隔别名，或 all")
    parser.add_argument("--env", default="env_variant")
    parser.add_argument("--wait", type=int, default=3200, help="首页等待毫秒")
    parser.add_argument("--nav-wait", type=int, default=900, help="逐页导航等待毫秒")
    parser.add_argument("--no-navigate", action="store_true", help="不逐页导航（只取侧栏+接口）")
    parser.add_argument("--no-screenshots", action="store_true")
    parser.add_argument("--report-only", default=None,
                        help="只用已有 role-menu-*.json 重写 Markdown 报告，不重跑探针")
    parser.add_argument("--reclassify", default=None,
                        help="只用已有 role-menu-*.json 按当前规则重算缺陷并覆盖该 JSON + Markdown")
    parser.add_argument("--out", default=None, help="输出目录（默认 .local/aredesign/evidence/role-menu/<stamp>）")
    args = parser.parse_args()

    if args.report_only:
        source = Path(args.report_only)
        payload = json.loads(source.read_text(encoding="utf-8"))
        target = source.with_name("role-menu-matrix.md")
        write_markdown(payload, target)
        print_matrix(payload["matrix"])
        print("markdown:", target)
        return

    if args.reclassify:
        source = Path(args.reclassify)
        payload = json.loads(source.read_text(encoding="utf-8"))
        payload = reclassify(payload)
        source.write_text(json.dumps(payload, ensure_ascii=False, indent=2, default=str),
                          encoding="utf-8")
        write_markdown(payload, source.with_name("role-menu-matrix.md"))
        print_matrix(payload["matrix"])
        print("rewritten:", source)
        return

    env = load_env(args.env)
    rt = runtime_for(env)
    sut = SutClient(rt)
    aliases = DEFAULT_ALIASES if args.aliases == "all" else \
        [a.strip() for a in args.aliases.split(",") if a.strip()]

    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    out_dir = Path(args.out) if args.out else (EVIDENCE_ROOT / stamp)
    out_dir.mkdir(parents=True, exist_ok=True)

    print(f"环境 {env['name']} 前端 {env['frontend']} 后端 {env['backend']} 库 {env['db']}")
    print(f"账号 {len(aliases)} 个；输出 {out_dir}")

    baseline = load_menu_baseline(sut)
    (out_dir / "baseline-role-menu.json").write_text(
        json.dumps(baseline, ensure_ascii=False, indent=2), encoding="utf-8")

    from playwright.sync_api import sync_playwright

    results: list[dict[str, Any]] = []
    started = time.time()
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        for index, alias in enumerate(aliases, 1):
            print(f"[{index}/{len(aliases)}] {alias} ...", flush=True)
            t0 = time.time()
            try:
                entry = probe_alias(browser, sut, alias, env["frontend"], baseline, args, out_dir)
            except Exception as exc:  # noqa: BLE001
                entry = {"alias": alias, "probe": True,
                         "error": f"{type(exc).__name__}: {exc}",
                         "traceback": traceback.format_exc(limit=4)}
            entry["seconds"] = round(time.time() - t0, 1)
            (out_dir / f"{alias}.json").write_text(
                json.dumps(entry, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
            results.append(entry)
            print(f"    roles={entry.get('roles')} held={entry.get('heldMenuItemCount')} "
                  f"rendered={entry.get('renderedCount')} defects={len(entry.get('defects') or [])} "
                  f"({entry['seconds']}s)", flush=True)
        browser.close()

    matrix = build_matrix(results)
    payload = {
        "probe": True,
        "note": "浏览器 + 接口取证，不作为平台任务证据（AGENTS.md 规则 8）",
        "generatedAt": datetime.now().isoformat(timespec="seconds"),
        "env": env,
        "aliases": aliases,
        "durationSeconds": round(time.time() - started, 1),
        "matrix": matrix,
        "roles": results,
    }
    path = out_dir / f"role-menu-{stamp}.json"
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, default=str),
                    encoding="utf-8")
    (out_dir / "role-menu-latest.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    write_markdown(payload, out_dir / "role-menu-matrix.md")

    print_matrix(matrix)
    print(f"\nJSON: {path}")
    print(f"目录: {out_dir}")


def build_matrix(results: list[dict[str, Any]]) -> dict[str, Any]:
    rows: list[dict[str, Any]] = []
    all_defects: list[dict[str, Any]] = []
    for entry in results:
        if entry.get("error"):
            rows.append({"alias": entry["alias"], "error": entry["error"]})
            continue
        menus = entry.get("menus") or []
        hidden_legit = [m for m in menus if "HIDDEN_LEGIT" in (m.get("defects") or [])]
        masked = [m for m in menus if "HIDE_MASKED_403" in (m.get("defects") or [])]
        visible_403 = [m for m in menus if "VISIBLE_403" in (m.get("defects") or [])]
        useless = [m for m in menus if "VISIBLE_BUT_USELESS" in (m.get("defects") or [])]
        design_hidden = [m for m in menus if "DESIGN_NAV_HIDDEN" in (m.get("defects") or [])]
        config_hidden = [m for m in menus if "CONFIG_HIDDEN" in (m.get("defects") or [])]
        not_in_routers = [m for m in menus if "NOT_IN_ROUTERS" in (m.get("defects") or [])]
        row = {
            "alias": entry["alias"],
            "roles": entry.get("roles"),
            "roleKeysFromDb": entry.get("roleKeysFromDb"),
            "hasAssetRole": entry.get("hasAssetRole"),
            "capabilities": len(entry.get("capabilities") or []),
            "heldMenus": entry.get("heldMenuItemCount"),
            "renderedA": sum(1 for m in menus if m.get("rendered")),
            "renderedAll": entry.get("renderedCount"),
            "hiddenLegit": [_brief(m) for m in hidden_legit],
            "visible403": [_brief(m) for m in visible_403],
            "hiddenButApi200": [_brief(m) for m in hidden_legit],
            "hideMasked403": [_brief(m) for m in masked],
            "visibleButUseless": [_brief(m) for m in useless],
            "designNavHidden": [_brief(m) for m in design_hidden],
            "configHidden": [_brief(m) for m in config_hidden],
            "notInRouters": [_brief(m) for m in not_in_routers],
            "adminApiStillOpen": entry.get("adminApiStillOpen"),
            "defects": entry.get("defects") or [],
            "evidence": f"{entry['alias']}.json",
            "sidebarScreenshot": entry.get("sidebarScreenshot"),
            "seconds": entry.get("seconds"),
        }
        rows.append(row)
        for d in entry.get("defects") or []:
            if d.get("kind") in ("HIDDEN_LEGIT", "HIDE_MASKED_403", "VISIBLE_403"):
                item = dict(d)
                item["alias"] = entry["alias"]
                all_defects.append(item)
    summary = {
        "aliases": len(results),
        "withHiddenLegit": [r["alias"] for r in rows if r.get("hiddenLegit")],
        "withVisible403": [r["alias"] for r in rows if r.get("visible403")],
        "withHideMasked403": [r["alias"] for r in rows if r.get("hideMasked403")],
        "defectCount": len(all_defects),
        "defects": all_defects,
    }
    return {"summary": summary, "rows": rows}


def _brief(menu: dict[str, Any]) -> dict[str, Any]:
    api = menu.get("api") or {}
    return {
        "menuId": menu["menuId"],
        "title": menu["title"],
        "path": menu["path"],
        "perms": menu.get("perms"),
        "requiredCapabilities": menu.get("requiredCapabilities"),
        "capabilityPresent": menu.get("capabilityPresent"),
        "api": api.get("api"),
        "apiStatus": api.get("status"),
        "api2": api.get("api2"),
        "api2Status": api.get("status2"),
        "routeHidden": menu.get("routeHidden"),
        "configVisible": menu.get("configVisible"),
    }


A_PATH_PREFIXES = ("/asset", "/maintenance", "/basic", "/workbench",
                   "/business-grant", "/index")


def _is_a_business(path: str) -> bool:
    return any(path == prefix or path.startswith(prefix + "/") for prefix in A_PATH_PREFIXES)


def write_markdown(payload: dict[str, Any], path: Path) -> None:
    """把矩阵落成一份人可读的 Markdown（结论表 + 重点入口 + 缺陷明细）。"""
    roles = [r for r in payload.get("roles") or [] if not r.get("error")]
    lines: list[str] = []
    add = lines.append
    add(f"# 角色-菜单-能力矩阵（{payload.get('env', {}).get('name')}）")
    add("")
    add(f"- 生成时间：{payload.get('generatedAt')}")
    add(f"- 前端 {payload.get('env', {}).get('frontend')} / 后端 "
        f"{payload.get('env', {}).get('backend')} / 库 {payload.get('env', {}).get('db')}")
    add("- 取证性质：浏览器 + 接口（probe），**不是**平台 Worker 任务证据（AGENTS.md 规则 8）")
    add("")
    add("## 1. 逐角色矩阵")
    add("")
    add("| 角色 | 真实角色键 | 持有 C 菜单 | 实际可见 A 菜单 | 期望可见但隐藏 | 可见但 403 | 隐藏但接口 200 |")
    add("|---|---|---|---|---|---|---|")
    for entry in roles:
        menus = [m for m in entry["menus"] if _is_a_business(m["path"])]
        hidden = [m for m in menus if "HIDDEN_LEGIT" in m["defects"]]
        vis403 = [m for m in menus if "VISIBLE_403" in m["defects"]]
        hid_txt = "、".join(f"{m['title']}({m['menuId']})" for m in hidden) or "—"
        v403_txt = "、".join(f"{m['title']}({m['menuId']})" for m in vis403) or "—"
        add(f"| {entry['alias']} | {','.join(entry.get('roles') or [])} | "
            f"{entry.get('heldMenuItemCount')} | {sum(1 for m in menus if m['rendered'])} | "
            f"{len(hidden)} {hid_txt} | {len(vis403)} {v403_txt} | {len(hidden)} |")
    add("")
    add("## 2. 重点入口（本任务点名核对）")
    add("")
    focus = [mid for mid in FOCUS_MENU_IDS]
    names = {}
    for entry in roles:
        for menu in entry["menus"]:
            names.setdefault(menu["menuId"], menu["title"])
    add("| 角色 | " + " | ".join(f"{mid} {names.get(mid, '')}" for mid in focus) + " |")
    add("|" + "---|" * (len(focus) + 1))
    for entry in roles:
        by_id = {m["menuId"]: m for m in entry["menus"]}
        cells = []
        for mid in focus:
            menu = by_id.get(mid)
            if menu is None:
                cells.append("未授权")
                continue
            status = (menu.get("api") or {}).get("status")
            if menu["rendered"]:
                cells.append(f"可见/api{status}")
            elif "CONFIG_HIDDEN" in menu["defects"]:
                cells.append(f"配置隐藏/api{status}")
            else:
                cells.append(f"隐藏/api{status}")
        add(f"| {entry['alias']} | " + " | ".join(cells) + " |")
    add("")
    add("## 3. 隐藏但接口 200（重点：功能合法却无入口）")
    add("")
    agg: dict[tuple, list[str]] = {}
    for entry in roles:
        for menu in entry["menus"]:
            if "HIDDEN_LEGIT" in menu["defects"]:
                key = (menu["menuId"], menu["title"], menu["path"], menu["perms"],
                       tuple(menu.get("requiredCapabilities") or []),
                       (menu.get("api") or {}).get("api"),
                       (menu.get("api") or {}).get("status"))
                agg.setdefault(key, []).append(entry["alias"])
    if not agg:
        add("无。")
    for (mid, title, mpath, perms, need, api, status), aliases in sorted(agg.items()):
        add(f"- **{mid} {title}** `{mpath}` perms=`{perms}` 需要能力 {list(need)} "
            f"接口 `{api}` → **{status}**")
        add(f"  - 受影响账号：{', '.join(aliases)}")
    add("")
    add("## 4. 可见但点开 4xx/5xx")
    add("")
    any_vis = False
    for entry in roles:
        bad = [m for m in entry["menus"] if "VISIBLE_403" in m["defects"]]
        bad_navs = [n for n in (entry.get("navigations") or []) if n.get("bad")]
        if not bad and not bad_navs:
            continue
        any_vis = True
        add(f"- {entry['alias']}：菜单 {[m['menuId'] for m in bad]}，"
            f"导航 {[n['path'] for n in bad_navs]}")
    if not any_vis:
        add("无。25 个账号逐菜单导航全部无 4xx/5xx。")
    add("")
    add("## 5. 超管（admin）：菜单已隐藏但接口仍可读")
    add("")
    for entry in roles:
        if entry.get("adminApiStillOpen"):
            add(f"- admin 隐藏但仍 200 的 A 接口 {len(entry['adminApiStillOpen'])} 个："
                + "、".join(i["title"] for i in entry["adminApiStillOpen"]))
    add("")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")



def print_matrix(matrix: dict[str, Any]) -> None:
    print("\n=== 角色-菜单矩阵 ===")
    header = (f"{'角色':<14}{'角色键':<26}{'持有':>4}{'可见A':>6}"
              f"{'藏合法':>7}{'可见403':>8}{'藏掉且200':>10}")
    print(header)
    for row in matrix["rows"]:
        if row.get("error"):
            print(f"{row['alias']:<14} ERROR {row['error'][:60]}")
            continue
        keys = ",".join(row.get("roleKeysFromDb") or row.get("roles") or [])[:24]
        print(f"{row['alias']:<14}{keys:<26}{row.get('heldMenus', 0):>4}"
              f"{row.get('renderedA', 0):>6}{len(row.get('hiddenLegit') or []):>7}"
              f"{len(row.get('visible403') or []):>8}{len(row.get('hideMasked403') or []):>10}")
    print("\n=== 缺陷明细（判缺陷的四类） ===")
    shown = 0
    for d in matrix["summary"]["defects"]:
        if d["kind"] not in ("HIDDEN_LEGIT", "HIDE_MASKED_403", "VISIBLE_403",
                             "VISIBLE_BUT_USELESS"):
            continue
        shown += 1
        caps = d.get("requiredCapabilities")
        print(f"- {d['kind']:<18} {d['alias']:<12} {d.get('menuId')} {d.get('title')} "
              f"{d.get('path')} perms={d.get('perms')} cap={d.get('capabilityPresent')} "
              f"need={caps} api={d.get('api')} status={d.get('apiStatus')}"
              + (f" detail={d.get('detail')}" if d.get("detail") else ""))
    print(f"（共 {shown} 条；CONFIG_HIDDEN / DESIGN_NAV_HIDDEN / NOT_IN_ROUTERS "
          "属菜单配置或权限数据问题，不计入 P13 缺陷）")


if __name__ == "__main__":
    main()
