"""B0 地基：建 A 的页面库 + 登录四件套元素，并按角色扫描。

页面/元素的清单来自 2026-12-06 对 `sys_menu`（menu_type='C'）与登录页 DOM 的实测，
不是手抄文档。脚本只调平台 API，不直连平台库。

用法：
    .venv\\Scripts\\python.exe scripts\\dev\\bootstrap_a.py pages
    .venv\\Scripts\\python.exe scripts\\dev\\bootstrap_a.py scan --role administrator
    .venv\\Scripts\\python.exe scripts\\dev\\bootstrap_a.py scan --role administrator --keys app,asset.device
    .venv\\Scripts\\python.exe scripts\\dev\\bootstrap_a.py import --role administrator --keys app
"""

from __future__ import annotations

import argparse
import json
import pathlib
import sys

import requests

ROOT = pathlib.Path(__file__).resolve().parents[2]
BASE = "http://127.0.0.1:5100/api/v1"
PROJECT_ID = 17

# 页面库：两个基础设施页面 + 31 个业务页面（路径由 sys_menu 的父链拼出来）
PAGES = [
    # (page_key, name, path, purpose)
    ("login.form", "登录页", "/login", "LOGIN 关键字的入口页；Profile.login_strategy.page 指向它"),
    ("app", "工作台", "/index", "登录成功标志 app.workspace 所在页；8 个角色的首屏"),
    ("workbench", "工作台·资产看板", "/workbench", "设备台账总览、逾期提醒"),
    ("asset.device", "设备台账", "/asset/device", "全部设备的主列表；借用/维修/调拨的前置"),
    ("asset.loan", "设备借用", "/asset/loan", "借用单列表：申请、审批、领取、归还的入口"),
    ("asset.return", "设备归还", "/asset/return", "归还登记页"),
    ("asset.handover", "领取交接", "/asset/handover", "批准后领取，写交接记录"),
    ("asset.return_inspection", "归还验收", "/asset/return-inspection", "归还后的验收判定"),
    ("asset.acceptance", "设备验收", "/asset/acceptance", "到货验收：通过/不通过"),
    ("asset.custody", "设备保管历史", "/asset/custody", "保管人变更记录"),
    ("asset.available_assets", "可用设备查询", "/asset/available-assets", "可约设备列表"),
    ("asset.reservations", "设备预约", "/asset/reservations", "创建预约"),
    ("asset.reservations_review", "预约审批", "/asset/reservations/review", "审批预约"),
    ("asset.reservations_mine", "我的预约", "/asset/reservations/mine", "本人预约列表"),
    ("asset.reservations_detail", "预约详情", "/asset/reservations/detail", "单条预约详情（带 id 参数）"),
    ("asset.usage_records", "使用记录", "/asset/usage-records", "上机/使用流水"),
    ("asset.technical", "设备技术档案", "/asset/technical", "技术文档列表"),
    ("asset.accessories", "设备附件档案", "/asset/accessories", "附件列表与上传"),
    ("asset.transfer", "设备调拨", "/asset/transfer", "调拨单：申请、审批、完成"),
    ("asset.transfer_history", "调拨历史", "/asset/transfer/history", "已完成的调拨"),
    ("asset.transfer_detail", "调拨详情", "/asset/transfer/detail", "单条调拨详情"),
    ("asset.scrap", "设备报废", "/asset/scrap", "报废单：申请、审核、完成"),
    ("asset.inventory", "资产盘点", "/asset/inventory", "盘点任务与差异处理"),
    ("asset.safety", "安全检查", "/asset/safety", "隐患：录入、指派、关闭、照片"),
    ("asset.reports", "统计报表", "/asset/reports", "汇总与导出"),
    ("maintenance.order", "维修工单", "/maintenance/order", "报修、派单、开始、提交验收"),
    ("maintenance.record", "维修记录", "/maintenance/record", "维修过程记录与时间线"),
    ("maintenance.acceptance", "维修验收", "/maintenance/acceptance", "验收通过与退回重办"),
    ("maintenance.plan", "保养计划", "/maintenance/plan", "计划启停与执行"),
    ("maintenance.calibration", "校准检定", "/maintenance/calibration", "校准计划与执行"),
    ("basic.lab", "实验室管理", "/basic/lab", "实验室主数据"),
    ("basic.category", "设备类别", "/basic/category", "类别主数据"),
    ("basic.dept", "使用部门", "/basic/dept", "部门主数据"),
]

# 登录四件套：Profile.login_strategy 直接引用这四个 key，名字不能改
ELEMENTS = [
    ("login.form.account", "账号输入框", "input", "css", "input[placeholder='账号']",
     ["INPUT", "WAIT", "ASSERT"], "登录账号；值来自项目凭据，不在步骤里写"),
    ("login.form.password", "密码输入框", "input", "css", "input[placeholder='密码']",
     ["INPUT", "WAIT", "ASSERT"], "登录密码；敏感元素，只能用 secret_ref"),
    ("login.form.submit", "登录按钮", "button", "css", ".el-button--primary",
     ["CLICK", "WAIT", "ASSERT"], "提交登录表单"),
    ("app.workspace", "登录成功标志", "text", "css", ".app-wrapper",
     ["WAIT", "ASSERT"], "登录后的主框架；LOGIN 的成功标志"),
]


def session():
    creds = json.loads((ROOT / ".local" / "credentials.json").read_text(encoding="utf-8"))["admin"]
    client = requests.Session()
    response = client.post(f"{BASE}/auth/login",
                           json={"username": creds["username"], "password": creds["password"]}, timeout=10)
    response.raise_for_status()
    client.headers["Authorization"] = f"Bearer {response.json()['data']['access_token']}"
    return client


def call(client, method, path, payload=None):
    response = client.request(method, f"{BASE}{path}", json=payload, timeout=180)
    data = response.json()
    if response.status_code >= 400 or data.get("code") not in (None, "OK"):
        raise RuntimeError(f"{method} {path} -> {response.status_code} {data.get('code')} {data.get('message')}")
    return data.get("data")


def ensure_pages(client):
    existing = {p["page_key"]: p for p in call(client, "GET", f"/projects/{PROJECT_ID}/pages?page_size=100")["items"]}
    made, kept = 0, 0
    for key, name, path, purpose in PAGES:
        if key in existing:
            kept += 1
            continue
        call(client, "POST", f"/projects/{PROJECT_ID}/pages",
             {"name": name, "page_key": key, "path": path, "purpose": purpose, "enabled": True})
        made += 1
    print(f"页面：新建 {made}，已存在 {kept}")
    return {p["page_key"]: p for p in call(client, "GET", f"/projects/{PROJECT_ID}/pages?page_size=100")["items"]}


def ensure_login_elements(client, pages):
    total = 0
    for key, name, control_type, locator_type, locator_value, actions, purpose in ELEMENTS:
        # login.form.account -> 页面 login.form；app.workspace -> 页面 app
        candidates = [pages[k] for k in pages if key.startswith(k + ".")]
        if not candidates:
            raise RuntimeError(f"找不到 {key} 对应的页面")
        page_row = max(candidates, key=lambda p: len(p["page_key"]))
        rows = call(client, "GET", f"/pages/{page_row['id']}/elements?page_size=100")["items"]
        if any(r.get("element_key") == key for r in rows):
            total += 1
            continue
        call(client, "POST", f"/pages/{page_row['id']}/elements", {
            "name": name, "element_key": key, "purpose": purpose,
            "control_type": control_type, "locator_type": locator_type,
            "locator_value": locator_value, "allowed_actions": actions,
        })
        total += 1
    print(f"登录元素：{total} 个（已存在的不重建）")


def scan(client, role, keys):
    pages = {p["page_key"]: p for p in call(client, "GET", f"/projects/{PROJECT_ID}/pages?page_size=100")["items"]}
    targets = [keys.split(",")] if isinstance(keys, str) and "," in keys else ([keys] if keys else list(pages))
    for key in targets:
        row = pages.get(key)
        if row is None:
            print(f"  {key:<28} 页面不存在")
            continue
        try:
            data = call(client, "POST", f"/projects/{PROJECT_ID}/elements/scan",
                        {"page_id": row["id"], "role": role})
        except RuntimeError as exc:
            print(f"  {key:<28} ✘ {exc}")
            continue
        stats = data["stats"]
        print(f"  {key:<28} candidates={stats['candidates']:<3} selectable={stats['selectable']:<3} "
              f"blocked={stats['blocked']:<3} {data['duration_ms']}ms")
        (ROOT / ".local" / "tmp" / f"scan-{role}-{key}.json").write_text(
            json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")


def import_elements(client, role, keys):
    pages = {p["page_key"]: p for p in call(client, "GET", f"/projects/{PROJECT_ID}/pages?page_size=100")["items"]}
    targets = [keys.split(",")] if isinstance(keys, str) and "," in keys else ([keys] if keys else [])
    for key in targets:
        row = pages.get(key)
        if row is None:
            continue
        path = ROOT / ".local" / "tmp" / f"scan-{role}-{key}.json"
        if not path.exists():
            print(f"  {key:<28} 没有扫描结果，先跑 scan")
            continue
        data = json.loads(path.read_text(encoding="utf-8"))
        items = [c for c in data["candidates"] if c["selectable"]]
        result = call(client, "POST", f"/projects/{PROJECT_ID}/elements/import",
                      {"page_id": row["id"], "items": items})
        print(f"  {key:<28} 导入 {len(items)} 条 -> {result}")


def main():
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("pages")
    p_scan = sub.add_parser("scan")
    p_scan.add_argument("--role", required=True)
    p_scan.add_argument("--keys", default="")
    p_import = sub.add_parser("import")
    p_import.add_argument("--role", required=True)
    p_import.add_argument("--keys", required=True)
    args = parser.parse_args()

    client = session()
    if args.cmd == "pages":
        pages = ensure_pages(client)
        ensure_login_elements(client, pages)
    elif args.cmd == "scan":
        scan(client, args.role, args.keys)
    elif args.cmd == "import":
        import_elements(client, args.role, args.keys)
    return 0


if __name__ == "__main__":
    sys.exit(main())
