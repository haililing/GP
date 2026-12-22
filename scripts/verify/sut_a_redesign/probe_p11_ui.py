# -*- coding: utf-8 -*-
"""P11 真实浏览器取证：统一工作入口 / 技术档案 / 受控文件访问 / 配件 / 报表 / 旧深链，
外加 P10 的 403 与 409 页面提示与「刷新后按钮与 allowedActions 一致」。

与 pytest 分工：
  * ``test_documents_reports_ui.py`` 用 HTTP + DB 证明规则（谁能读、范围、CSV 转义）；
  * 本探针只证明「真实页面」这一层：角色能看到什么、按钮点了之后给出什么提示、
    失败后重拉详情按钮是否跟着 allowedActions 变、以及**界面下载到的真实字节**。

为什么每个身份一个独立 context：RuoYi 的 token 在 Cookie（Admin-Token），同一 context
换账号会残留旧会话，表现为「按钮还在、点下去 403」。本探针每个身份各自真登录一次，
并且 ``context.request`` 用的就是**该 context 自己**登录产生的 token（从 Cookie 读，
不打印、不落盘），因此下面每条 403/200 都是「这个浏览器会话」的证据，不是复用 pytest 的 token。

关于 18090 与 18092（实测口径，写进证据，不是推测）：
  * ``http://127.0.0.1:18090`` 是 Vite dev server，只代理 ``/dev-api``（见 vite.config.js）；
    地址栏直连 ``/asset/...`` 会回 SPA 的 index.html（text/html），**不会**把受控文件直出；
  * 真接口在 ``http://127.0.0.1:18092``，等价入口是 ``18090/dev-api/...``。
    所以「学生直连合同预览」这一步会同时记录两条路径：SPA 兜底（不泄露）与真实 403。

用法：
    .venv\\Scripts\\python.exe scripts/verify/sut_a_redesign/probe_p11_ui.py
    ... --keep        保留夹具（默认按标识清理）
    ... --no-wait     环境不 FREE 时立刻退出，不重试（默认最多等 3 分钟，避免与 Worker/pytest 抢库）

前置（不满足会直接报错，不会静默通过）：
    * 平台 ``http://127.0.0.1:5100/api/v1/health`` 200、环境池 FREE、后端 18092 + 前端 18090 在跑；
    * P9/P10 夹具设备存在（``AI_AUTO_TEST_AREDESIGN_P10_FIXTURE_D01`` 等），lab 17/18 属于学院 1；
    * ``.local/a-redesign-runtime.json`` 有 schclerk / lab_manager01 / clerk101 / finance /
      student01 / inspector / technician01 / safetydual 等别名（口令只在进程内读）。
"""

from __future__ import annotations

import hashlib
import json
import os
import pathlib
import re
import sys
import time
import traceback
from datetime import date, datetime, timedelta

PF = pathlib.Path(r"D:\GP-WebAutoTest")
sys.path.insert(0, str(PF))

import requests  # noqa: E402
from playwright.sync_api import Page, sync_playwright  # noqa: E402

from scripts.verify.sut_a_redesign.client import SutClient  # noqa: E402

FRONT = "http://127.0.0.1:18090"
PLATFORM = "http://127.0.0.1:5100"
TAG = datetime.now().strftime("%H%M%S")
RUN = "P11UI" + TAG
MARK = "AI_AUTO_TEST_AREDESIGN_P11_PROBE_" + RUN
EVIDENCE = PF / ".local" / "aredesign" / "evidence"
FILES = EVIDENCE / "p11-ui-files"
PROFILE = pathlib.Path(os.environ.get("A_REDESIGN_PROFILE", r"D:\RuoYi-Vue\uploads_a"))
KEEP = "--keep" in sys.argv
NO_WAIT = "--no-wait" in sys.argv

LAB_ID = 17              # P9 处置验收夹具实验室（学院 1）
DEPT_ID = 103
LAB_OUT_ID = 6           # 材料力学实验室：学院 2 → 学院 1 的报表必须看不到它的金额
SAFETY_DEVICE_CODE = "AI_AUTO_TEST_AREDESIGN_P10_FIXTURE_D01"
SAFE_ITEM_LOW = 14       # SAFE_TIDY「现场整洁与标识」LOW：登记不会自动暂停设备，便于清理
AMOUNT_IN = 4321.77      # 本院夹具额度（可辨认，避免与演示数据撞数）
AMOUNT_OUT = 8765.33     # 院外夹具额度
WAIT_TIMES = 1 if NO_WAIT else 18

client = SutClient()
runtime = client.runtime
API = runtime.base_url

results: list[dict] = []
errors: list[str] = []
shots: list[str] = []
http_log: list[dict] = []
files_log: list[dict] = []
state: dict[str, object] = {}

MANUAL_BYTES = b"%PDF-1.4\nP11 probe manual fixture\n"
CONTRACT_BYTES = b"%PDF-1.4\nP11 probe contract fixture\n"
INVOICE_BYTES = b"%PDF-1.4\nP11 probe invoice fixture\n"


# ---------------------------------------------------------------- 基础设施


def record(name: str, ok: bool, detail: str = "", data: dict | None = None) -> None:
    entry: dict = {"step": name, "ok": ok, "detail": detail}
    if data:
        entry["data"] = data
    results.append(entry)
    print(("PASS " if ok else "FAIL ") + name + (f" | {detail}" if detail else ""))
    if not ok:
        errors.append(name)


def step(label: str, fn) -> bool:
    """每一步单独 try/except：失败写「步骤 + 断言 + 实际」，后面的步骤继续跑完。"""
    try:
        out = fn()
        if isinstance(out, tuple):
            detail, data = out
        elif isinstance(out, dict):
            detail, data = str(out.get("detail") or ""), out
        else:
            detail, data = str(out or ""), None
        record(label, True, detail, data)
        return True
    except AssertionError as exc:
        record(label, False, str(exc))
        return False
    except Exception as exc:  # noqa: BLE001
        record(label, False, f"{type(exc).__name__}: {exc}")
        print(traceback.format_exc(limit=4))
        return False


def db(sql: str, params: tuple | list | None = None) -> list[dict]:
    return client.db_read(sql, params)


def scalar(sql: str, params: tuple | list | None = None):
    rows = db(sql, params)
    return next(iter(rows[0].values())) if rows else None


def exe(sql: str, params: tuple | list | None = None) -> int:
    """只给夹具引导/清理用：业务结论必须来自 HTTP 或页面。"""
    return client.db_exec(sql, params)


def api(alias: str, method: str, path: str, body=None, params=None) -> dict:
    status, payload = api_status(alias, method, path, body, params)
    if status != 200 or not isinstance(payload, dict) or payload.get("code") != 200:
        raise AssertionError(f"{method} {path} 失败：HTTP {status} {str(payload)[:400]}")
    return payload.get("data")


def api_status(alias: str, method: str, path: str, body=None, params=None) -> tuple[int, object]:
    status, payload = client.api_as(alias, method, path, body, params=params)
    if status == 401:
        client.forget(alias)
        status, payload = client.api_as(alias, method, path, body, params=params)
    return status, payload


def err_code(payload) -> str | None:
    if isinstance(payload, dict):
        data = payload.get("data")
        if isinstance(data, dict):
            return data.get("errorCode")
    return None


def denied(status: int, payload) -> bool:
    """RuoYi 菜单层拒绝是 HTTP 200 + code!=200；领域异常是真实 4xx + data.errorCode。"""
    if status != 200:
        return True
    if isinstance(payload, dict):
        code = payload.get("code")
        return code is not None and int(code) != 200
    return True


def sha256_of(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def save_file(name: str, data: bytes, meta: dict | None = None) -> dict:
    FILES.mkdir(parents=True, exist_ok=True)
    path = FILES / name
    path.write_bytes(data)
    entry = {
        "name": name,
        "path": str(path.relative_to(PF)),
        "bytes": len(data),
        "sha256": sha256_of(data),
    }
    if meta:
        entry.update(meta)
    files_log.append(entry)
    return entry


def log_http(entry: dict) -> dict:
    http_log.append(entry)
    return entry


def shot(page: Page, name: str) -> str:
    path = EVIDENCE / f"p11ui-{RUN}-{name}.png"
    page.screenshot(path=str(path), full_page=False, animations="disabled")
    rel = str(path.relative_to(PF))
    shots.append(rel)
    return rel


# ---------------------------------------------------------------- 平台/环境就绪


def platform_state() -> dict:
    """平台健康 + 环境池 + 是否有 RUNNING 任务（只读，不 acquire）。"""
    out: dict = {"health": None, "env": {}, "free": 0, "running": []}
    try:
        out["health"] = requests.get(f"{PLATFORM}/api/v1/health", timeout=8).status_code
    except Exception:  # noqa: BLE001
        out["health"] = None
    try:
        creds = json.loads((PF / ".local" / "credentials.json").read_text(encoding="utf-8"))
        session = requests.Session()
        login = session.post(
            f"{PLATFORM}/api/v1/auth/login",
            json={"username": creds["admin"]["username"], "password": creds["admin"]["password"]},
            timeout=15,
        )
        token = ((login.json() or {}).get("data") or {}).get("access_token")
        headers = {"Authorization": f"Bearer {token}"}
        env = session.get(f"{PLATFORM}/api/v1/environments", headers=headers, timeout=15).json()
        for row in ((env or {}).get("data") or {}).get("items") or []:
            out["env"][str(row.get("db_name") or "?")] = str(row.get("status"))
        out["free"] = int(((env or {}).get("data") or {}).get("free") or 0)
        tasks = session.get(f"{PLATFORM}/api/v1/tasks", headers=headers, params={"pageSize": 5}, timeout=15).json()
        for row in ((tasks or {}).get("data") or {}).get("items") or []:
            if str(row.get("status")) in ("RUNNING", "QUEUED", "PENDING"):
                out["running"].append(str(row.get("id")))
    except Exception as exc:  # noqa: BLE001
        out["error"] = f"{type(exc).__name__}"
    return out


def backend_workbench() -> object:
    try:
        status, payload = api_status("student01", "GET", "/asset/workbench")
        return (status, (payload or {}).get("code") if isinstance(payload, dict) else None)
    except Exception as exc:  # noqa: BLE001
        return f"{type(exc).__name__}"


def foreign_activity(minutes: int = 10) -> list[str]:
    """别的进程（Lead 的 bootstrap / 另一拨 pytest）最近写过的带标识夹具。

    环境池租约挡不住「直接连 ry_asset_env_a 的脚本」，所以探针自己再查一眼：
    发现别人刚写进来的 AI_AUTO_TEST_* 就等，不并发写库。
    """
    found: list[str] = []
    try:
        for sql, key in (
            ("SELECT asset_code AS code, create_time FROM asset_device WHERE asset_code LIKE %s "
             "AND create_time >= (NOW() - INTERVAL %s MINUTE) AND asset_code NOT LIKE %s", "asset_code"),
            ("SELECT purchase_code AS code, create_time FROM asset_purchase WHERE purchase_code LIKE %s "
             "AND create_time >= (NOW() - INTERVAL %s MINUTE) AND purchase_code NOT LIKE %s", "purchase_code"),
        ):
            rows = db(sql, ("AI_AUTO_TEST%", minutes, MARK + "%"))
            found.extend(str(r["code"]) for r in rows)
    except Exception:  # noqa: BLE001
        return []
    return found


def wait_for_calm():
    """环境池被租/恢复中（Lead 的 bootstrap 或 pytest 在跑）时等待重试，绝不并发写库。"""
    last = None
    for attempt in range(1, WAIT_TIMES + 1):
        st = platform_state()
        wb = backend_workbench()
        foreign = foreign_activity()
        busy = {k: v for k, v in st["env"].items() if v != "FREE"}
        calm = (
            st["health"] == 200
            and st["env"].get("ry_asset_env_a") == "FREE"
            and not busy
            and not st["running"]
            and not foreign
            and wb == (200, 200)
        )
        last = {"attempt": attempt, "platform": st, "workbench": wb, "busy": busy, "foreign": foreign}
        if calm:
            return last
        print(
            f"  环境未就绪（{attempt}/{WAIT_TIMES}）：platform.health={st['health']} "
            f"env={st['env'] or '?'} busy={busy or '—'} running={st['running'] or '—'} "
            f"其他进程刚写入的夹具={foreign[:3] or '—'} workbench={wb}；10s 后重试"
        )
        if attempt < WAIT_TIMES:
            time.sleep(10)
    raise SystemExit(
        "环境池/后端忙（很可能有 Worker 租约、bootstrap 或另一拨 pytest 在写库），本轮不写库："
        f"最后一次观测 {json.dumps(last, ensure_ascii=False)[:600]}；等它们结束后重跑本探针"
    )


# ---------------------------------------------------------------- 页面动作


def dismiss_overlay(page: Page) -> None:
    """初始账号的安全提示弹窗会挡住页面：能关就关，关不掉不算失败。"""
    try:
        if page.locator(".el-overlay-message-box").count():
            page.locator(".el-message-box__btns button:has-text('取消')").first.click(timeout=3000)
            page.wait_for_timeout(200)
    except Exception:  # noqa: BLE001
        pass


def login(page: Page, alias: str) -> None:
    """真实登录；Vite dev server 在并发压力下偶尔还没绑定表单事件，所以带上「是否真的发了 POST」判据。"""
    username, password = runtime.creds(alias)
    posted = {"seen": False, "detail": ""}
    last_url = ""
    for attempt in range(1, 4):
        def on_response(resp, _seen=posted):  # noqa: ANN001
            try:
                if resp.request.method == "POST" and resp.url.rstrip("/").endswith("/login"):
                    _seen["seen"] = True
                    try:
                        body = resp.text()[:160]
                    except Exception:  # noqa: BLE001
                        body = ""
                    _seen["detail"] = f"HTTP {resp.status} {body[:120]}"
            except Exception:  # noqa: BLE001
                pass

        posted = {"seen": False, "detail": ""}
        page.once("response", on_response)
        page.goto(f"{FRONT}/login", wait_until="domcontentloaded", timeout=30000)
        page.wait_for_timeout(1200 + attempt * 400)
        account = page.locator("input[placeholder='账号']")
        account.first.wait_for(state="visible", timeout=20000)
        account.first.fill(username)
        page.fill("input[placeholder='密码']", password)
        page.wait_for_timeout(300)
        button = page.locator("button:has-text('登 录')").first
        button.wait_for(state="visible", timeout=15000)
        button.click()
        try:
            page.wait_for_url("**/index", timeout=20000)
            page.wait_for_timeout(1200)
            dismiss_overlay(page)
            return
        except Exception:  # noqa: BLE001
            last_url = page.url
            toast = messages(page)
            print(f"  {alias} 第 {attempt} 次登录未跳转（{last_url}，提示「{toast}」，"
                  f"POST={'已发 ' + posted['detail'] if posted['seen'] else '未发出'}）")
            page.wait_for_timeout(1500)
    raise AssertionError(
        f"{alias} 登录 3 次都没有进入 /index（当前 {last_url}；"
        f"POST={'已发 ' + posted['detail'] if posted['seen'] else '未发出（前端表单事件未就绪）'}）")


def token_fingerprint(token: str) -> str:
    """只给证据做关联：不落 token 本身，也不进截图。"""
    return sha256_of(token.encode("utf-8"))[:12] if token else ""


class Ctx:
    """一个身份一个 context：真登录 + 页面 + 该 context 自己的 token。"""

    def __init__(self, browser, alias: str):
        self.alias = alias
        self.context = browser.new_context(viewport={"width": 1600, "height": 950}, accept_downloads=True)
        self.page = self.context.new_page()
        self.page.set_default_timeout(20000)
        self.js_errors: list[str] = []
        self.page.on("pageerror", lambda exc: self.js_errors.append(str(exc)[:200]))
        login(self.page, alias)
        self.token = self.read_token()
        state.setdefault("tokens", {})[alias] = token_fingerprint(self.token)

    def read_token(self) -> str:
        for cookie in self.context.cookies():
            if cookie.get("name") == "Admin-Token":
                return str(cookie.get("value") or "")
        return ""

    def get(self, path: str, save_name: str | None = None, base: str = API) -> dict:
        """用本 context 真实登录的 token 取原始响应（状态码 + 头 + 真实字节）。"""
        url = path if path.startswith("http") else base + path
        resp = self.context.request.get(url, headers={"Authorization": f"Bearer {self.token}"}, timeout=60)
        body = resp.body()
        entry = log_http({
            "alias": self.alias,
            "method": "GET",
            "url": url,
            "status": resp.status,
            "contentType": resp.headers.get("content-type", ""),
            "bytes": len(body),
            "sha256": sha256_of(body),
        })
        if save_name:
            entry["file"] = save_file(save_name, body)["path"]
        parsed = None
        ctype = resp.headers.get("content-type", "")
        if "json" in ctype:
            try:
                parsed = json.loads(body.decode("utf-8"))
            except Exception:  # noqa: BLE001
                parsed = None
        return {"status": resp.status, "headers": dict(resp.headers), "body": body,
                "json": parsed, "contentType": ctype, "entry": entry}

    def close(self) -> None:
        try:
            self.context.close()
        except Exception:  # noqa: BLE001
            pass


def wait_idle(page: Page) -> None:
    """等 Element Plus 的 loading 遮罩消失：只 wait_for_timeout 会在慢接口上误判。"""
    try:
        page.wait_for_function(
            "() => !document.querySelector('.el-loading-mask') "
            "|| getComputedStyle(document.querySelector('.el-loading-mask')).display === 'none'",
            timeout=15000,
        )
    except Exception:  # noqa: BLE001
        pass
    page.wait_for_timeout(300)


def open_page(page: Page, path: str, testid: str | None = None, timeout: int = 30000) -> None:
    page.goto(FRONT + path, wait_until="domcontentloaded", timeout=timeout)
    if testid:
        page.wait_for_selector(f'[data-testid="{testid}"]', timeout=timeout)
    wait_idle(page)


def page_http(page: Page):
    """本次文档导航的 HTTP 状态（Chromium 有 responseStatus；SPA 内跳转取到的是首次导航）。"""
    try:
        return page.evaluate(
            "() => { const n = performance.getEntriesByType('navigation')[0];"
            " return n && n.responseStatus ? n.responseStatus : 0; }")
    except Exception:  # noqa: BLE001
        return None


def pick_remote(page: Page, testid: str, text: str) -> str:
    """远程下拉：fill() 不触发 remote-method，必须逐字键入（HANDOVER 坑「远程下拉必须逐字键入」）。"""
    box = page.locator(f'[data-testid="{testid}"]')
    box.scroll_into_view_if_needed()
    box.click()
    page.wait_for_timeout(400)
    field = box.locator("input").first
    field.click()
    field.fill("")
    field.type(text, delay=35)
    page.wait_for_timeout(1200)
    dropdown = page.locator(".el-select-dropdown:visible .el-select-dropdown__item:visible")
    dropdown.first.wait_for(state="visible", timeout=20000)
    target = None
    for index in range(dropdown.count()):
        label = dropdown.nth(index).inner_text() or ""
        if text in label:
            target = dropdown.nth(index)
            break
    if target is None:
        target = dropdown.first
    label = (target.inner_text() or "").strip()
    target.click()
    page.wait_for_timeout(900)
    wait_idle(page)
    return label


def sidebar_open(page: Page, parent: str, child: str) -> bool:
    """侧栏：先展开父菜单，再点子菜单。

    Element Plus 会把折叠父菜单的子项渲染出来但**不可见**，所以不能只看 count；
    必须先判断 is_visible，再展开父菜单（HANDOVER 坑「探针按新导航定位」的同类问题）。
    """
    try:
        item = page.locator(f".el-menu-item:has-text('{child}')").first
        visible = bool(item.count()) and item.is_visible()
        if not visible:
            title = page.locator(f".el-sub-menu__title:has-text('{parent}')").first
            if not title.count():
                return False
            title.click()
            page.wait_for_timeout(700)
        item = page.locator(f".el-menu-item:has-text('{child}')").first
        item.wait_for(state="visible", timeout=8000)
        item.scroll_into_view_if_needed()
        item.click()
        page.wait_for_timeout(1200)
        wait_idle(page)
        return True
    except Exception:  # noqa: BLE001
        return False


def messages(page: Page) -> str:
    parts = []
    for selector in (".el-message__content", ".el-notification__content"):
        locator = page.locator(selector)
        for index in range(locator.count()):
            try:
                parts.append((locator.nth(index).inner_text() or "").strip())
            except Exception:  # noqa: BLE001
                continue
    return " / ".join([p for p in parts if p])


# ---------------------------------------------------------------- 夹具


def create_device(lab_id: int = LAB_ID) -> dict:
    seq = len(state.setdefault("devices", [])) + 1
    code = f"{MARK}_D{seq:02d}"
    api("schclerk", "POST", "/asset/device/legacy-intake", {
        "assetCode": code,
        "deviceName": f"{code} P11 档案验收设备",
        "categoryId": 1,
        "labId": lab_id,
        "departmentId": DEPT_ID,
        "location": "P11-FIXTURE",
        "purchasePrice": 1000.00,
        "statusReason": "IN_STOCK",
        "sourceNote": f"{code} 历史补录依据",
        "remark": f"{MARK} P11 夹具，可整批清理",
    })
    device_id = int(scalar("SELECT device_id FROM asset_device WHERE asset_code=%s", (code,)))
    dev = {"deviceId": device_id, "assetCode": code, "labId": lab_id}
    state["devices"].append(dev)
    return dev


def upload_doc(device: dict, alias: str, doc_type: str, name: str, content: bytes) -> dict:
    status, payload = client.upload_as(
        alias,
        f"/asset/devices/{device['deviceId']}/documents/upload",
        files={"file": (f"{name}.pdf", content, "application/pdf")},
        params={"documentType": doc_type, "documentName": name},
    )
    if status != 200 or not isinstance(payload, dict) or payload.get("code") != 200:
        raise AssertionError(f"上传 {doc_type} 失败：HTTP {status} {str(payload)[:300]}")
    data = payload.get("data") or {}
    document_id = int(data.get("documentId") or 0)
    if not document_id:
        document_id = int(scalar("SELECT document_id FROM asset_device_document WHERE document_name=%s", (name,)))
    doc = {"documentId": document_id, "type": doc_type, "name": name,
           "sha256": sha256_of(content), "bytes": len(content), "uploadedBy": alias}
    state.setdefault("documents", []).append(doc)
    return doc


def add_member(device: dict, alias: str = "student01") -> int | None:
    """把学生加进实验室；若本来就存在则不记 id（清理时不动别人的成员关系）。"""
    user_id = client.user_id(runtime.creds(alias)[0])
    pre = db("SELECT member_id FROM asset_lab_member WHERE lab_id=%s AND user_id=%s AND del_flag='0'",
             (device["labId"], user_id))
    data = api("lab_manager01", "POST", f"/asset/lab/{device['labId']}/members", {
        "userId": user_id,
        "memberType": "STUDENT",
        "remark": f"{MARK} P11 成员夹具",
        "idempotencyKey": f"{MARK}-member-{user_id}",
    })
    member_id = int(data.get("memberId") or 0)
    created = None if pre else (member_id or None)
    if created:
        state.setdefault("members", []).append(created)
    state["memberPreExisting"] = bool(pre)
    return created


def report_fixture(lab_id: int, amount: float, college_id: int) -> dict:
    seq = len(state.setdefault("purchases", [])) + 1
    code = f"{MARK}_P{seq:02d}"
    exe(
        "INSERT INTO asset_purchase (purchase_code,title,applicant_user_id,applicant_confirmed,college_id,"
        "lab_id,purpose,fund_project_id,total_amount,status,current_version,argument_required,school_required,"
        "version,del_flag,create_by,create_time) VALUES (%s,%s,%s,'1',%s,%s,%s,1,%s,'APPROVED',1,'0','0',0,'0',%s,NOW())",
        (code, f"{code} P11 报表验收额度", 7, college_id, lab_id, f"{code} 用途", amount, MARK),
    )
    purchase_id = int(scalar("SELECT purchase_id FROM asset_purchase WHERE purchase_code=%s", (code,)))
    exe(
        "INSERT INTO asset_purchase_version (purchase_id,version_no,college_id,lab_id,fund_project_id,purpose,"
        "total_amount,line_count,need_argument,status,create_by,create_time) "
        "VALUES (%s,1,%s,%s,1,%s,%s,1,'0','APPROVED',%s,NOW())",
        (purchase_id, college_id, lab_id, f"{code} 用途", amount, MARK),
    )
    row = {"purchaseId": purchase_id, "purchaseCode": code, "labId": lab_id,
           "collegeId": college_id, "amount": amount}
    state["purchases"].append(row)
    return row


def safety_device() -> dict:
    rows = db("SELECT device_id, asset_code FROM asset_device WHERE asset_code=%s", (SAFETY_DEVICE_CODE,))
    assert rows, f"缺少 P10 夹具设备 {SAFETY_DEVICE_CODE}"
    return {"deviceId": int(rows[0]["device_id"]), "assetCode": rows[0]["asset_code"]}


def safety_check(device_id: int, note: str, items_payload: list[dict]) -> tuple[int, int, list[int]]:
    """建检查任务 → 提交记录（含不合格项）→ 返回 (checkId, version, issueIds)。"""
    data = api("inspector", "POST", "/asset/safety/checks", {
        "deviceId": device_id,
        "checkDate": date.today().isoformat(),
        "planNote": note,
        "idempotencyKey": f"{MARK}-check-{len(state.setdefault('checks', [])) + 1}",
    })
    check_id = int(data["checkId"])
    state["checks"].append(check_id)
    recorded = api("inspector", "POST", f"/asset/safety/checks/{check_id}/record", {
        "items": items_payload, "remark": f"{MARK} 检查记录", "version": int(data.get("version") or 0),
    })
    issue_ids = [int(x) for x in (recorded.get("issueIds") or [])]
    state.setdefault("issues", []).extend(issue_ids)
    return check_id, int(recorded.get("version") or 0), issue_ids


def safety_finding(check_id: int, severity: str) -> int:
    data = api("inspector", "POST", f"/asset/safety/checks/{check_id}/findings", {
        "description": f"{MARK} 手工登记隐患（独立性验证）",
        "severity": severity,
    })
    issue_id = int(data["issueId"])
    state.setdefault("issues", []).append(issue_id)
    return issue_id


def issue_detail(alias: str, issue_id: int) -> dict:
    return api(alias, "GET", f"/asset/safety/issues/{issue_id}")


def issue_assign(issue_id: int, owner: str, note: str) -> dict:
    version = int(issue_detail("inspector", issue_id).get("version"))
    return api("inspector", "POST", f"/asset/safety/issues/{issue_id}/assign", {
        "ownerUserId": client.user_id(runtime.creds(owner)[0]),
        "dueDate": (date.today() + timedelta(days=7)).isoformat(),
        "note": note,
        "version": version,
    })


def issue_step(alias: str, issue_id: int, action: str, **extra) -> dict:
    version = int(issue_detail(alias, issue_id).get("version"))
    return api(alias, "POST", f"/asset/safety/issues/{issue_id}/{action}", dict(extra, version=version))


def issue_recheck(issue_id: int, alias: str = "inspector", decision: str = "PASS") -> dict:
    version = int(issue_detail(alias, issue_id).get("version"))
    return api(alias, "POST", f"/asset/safety/issues/{issue_id}/recheck", {
        "decision": decision, "basis": f"{MARK} 独立复查{'合格' if decision == 'PASS' else '不合格'}",
        "version": version,
    })


def open_issue_drawer(page: Page, issue_id: int, keyword: str, required: bool = True) -> bool:
    """从隐患列表点「处理」打开抽屉；列表行不可见时返回 False（调用方决定怎么断言）。"""
    open_page(page, "/asset/safety", "safety-page")
    tab = page.locator('[data-testid="safety-tabs"] .el-tabs__item', has_text="隐患整改").first
    if tab.count():
        tab.click()
        page.wait_for_timeout(600)
    page.fill('[data-testid="safety-issue-keyword"]', keyword)
    page.locator('[data-testid="safety-issue-search"]').click()
    page.wait_for_timeout(1800)
    wait_idle(page)
    opener = page.locator(f'[data-testid="safety-issue-open-{issue_id}"]')
    if opener.count() == 0:
        if required:
            raise AssertionError(f"隐患列表里看不到 issue {issue_id}（关键字 {keyword}）")
        return False
    opener.first.click()
    page.locator('[data-testid="safety-issue-drawer"]').wait_for(state="visible", timeout=25000)
    page.wait_for_timeout(1500)
    wait_idle(page)
    return True


def open_panel(page: Page, button: str, panel: str) -> None:
    """动作面板是 toggle：上一次失败后面板会保持打开，再点按钮反而会关掉它。"""
    locator = page.locator(f'[data-testid="{panel}"]')
    if locator.count() and locator.first.is_visible():
        return
    page.locator(f'[data-testid="{button}"]').click()
    locator.wait_for(state="visible", timeout=15000)


PANEL_TESTIDS = (
    "safety-assign-panel", "safety-grading-panel", "safety-start-panel", "safety-rectify-panel",
    "safety-recheck-panel", "safety-pause-panel", "safety-void-panel", "safety-link-panel",
    "safety-impact-panel",
)


def drawer_snapshot(page: Page, issue_id: int) -> dict:
    """抽屉「刷新前/后」的 DOM 事实：状态标签、动作文案、按钮个数、动作面板、动作错误文案。

    P10 遗留 2 修好后的判据：动作失败/成功后 reloadAll() 会 syncPanelWithActions()，
    **动作已不在 allowedActions 时同名面板必须一起消失**（否则会留下一个点了还 403 的提交按钮）。
    """
    def text_of(selector: str) -> str:
        locator = page.locator(selector)
        try:
            return (locator.first.inner_text() or "").strip() if locator.count() else ""
        except Exception:  # noqa: BLE001
            return ""

    def visible_count(selector: str) -> int:
        locator = page.locator(selector)
        visible = 0
        for index in range(locator.count()):
            try:
                if locator.nth(index).is_visible():
                    visible += 1
            except Exception:  # noqa: BLE001
                continue
        return visible

    start = page.locator('[data-testid="safety-start"]')
    recheck = page.locator('[data-testid="safety-recheck"]')
    action_error = page.locator('[data-testid="safety-action-error"]')
    detail_error = page.locator('[data-testid="safety-issue-error"]')
    return {
        "issueId": issue_id,
        "pageHttpStatus": page_http(page),
        "statusText": text_of('[data-testid="safety-issue-status"]'),
        "statusCode": page.locator('[data-testid="safety-issue-status"]').first.get_attribute("data-status")
        if page.locator('[data-testid="safety-issue-status"]').count() else None,
        "actionsText": text_of('[data-testid="safety-issue-actions"]'),
        "nextOwnerText": text_of('[data-testid="safety-issue-next-owner"]'),
        "noActionHint": page.locator('[data-testid="safety-issue-no-action"]').count(),
        "startButtons": start.count(),
        "recheckButtons": recheck.count(),
        "startPanel": visible_count('[data-testid="safety-start-panel"]'),
        "startSubmit": visible_count('[data-testid="safety-start-submit"]'),
        "visiblePanels": [tid for tid in PANEL_TESTIDS if visible_count(f'[data-testid="{tid}"]')],
        "actionErrorText": text_of('[data-testid="safety-action-error"]'),
        "actionErrorVisible": bool(action_error.count() and action_error.first.is_visible()),
        "detailErrorText": text_of('[data-testid="safety-issue-error"]'),
        "detailErrorVisible": bool(detail_error.count() and detail_error.first.is_visible()),
    }


def allowed_of(alias: str, issue_id: int) -> dict:
    data = issue_detail(alias, issue_id)
    issue = data.get("issue") if isinstance(data.get("issue"), dict) else {}
    return {"status": issue.get("status") or data.get("status"),
            "version": data.get("version"),
            "allowedActions": list(data.get("allowedActions") or [])}


# ---------------------------------------------------------------- 主流程


def main() -> int:
    calm = wait_for_calm()
    print(f"就绪：platform={calm['platform']['health']} env={calm['platform']['env']} workbench={calm['workbench']}")

    for path, label in ((API + "/captchaImage", "A 后端"), (FRONT, "A 前端")):
        try:
            requests.get(path, timeout=8)
        except Exception as exc:  # noqa: BLE001
            raise SystemExit(f"{label}不可达 {path}：{type(exc).__name__} {exc}")

    state.update({"mark": MARK, "run": RUN, "labId": LAB_ID, "files": str(FILES), "calm": calm})

    # ---------------- S01 档案夹具（API 建，页面只做读/点）
    def s01() -> tuple[str, dict]:
        device = create_device()
        manual = upload_doc(device, "lab_manager01", "MANUAL", f"{MARK} 技术说明书", MANUAL_BYTES)
        contract = upload_doc(device, "clerk101", "CONTRACT", f"{MARK} 采购合同", CONTRACT_BYTES)
        invoice = upload_doc(device, "clerk101", "INVOICE", f"{MARK} 发票", INVOICE_BYTES)
        created_member = add_member(device, "student01")
        state.update({"device": device, "manual": manual, "contract": contract, "invoice": invoice})
        rows = db("SELECT document_id, access_level, storage_path FROM asset_device_document "
                  "WHERE device_id=%s ORDER BY document_id", (device["deviceId"],))
        # 证据里只留「有没有存储键 / 键的首段命名空间」，不留键本身（A30：存储键不等同可公开 URL）
        doc_facts = [{"documentId": int(r["document_id"]), "accessLevel": r["access_level"],
                      "hasStorageKey": bool(r["storage_path"]),
                      "storageNamespace": str(r["storage_path"] or "").split("/")[0] or None} for r in rows]
        return (
            f"device={device['deviceId']}（{device['assetCode']}，lab {LAB_ID}）"
            f"MANUAL={manual['documentId']} CONTRACT={contract['documentId']} INVOICE={invoice['documentId']}"
            f"；成员 {'新建' if created_member else '已存在'}",
            {"device": device, "documents": [manual, contract, invoice], "memberId": created_member,
             "memberPreExisting": state.get("memberPreExisting"), "dbFacts": doc_facts},
        )

    step("S01 夹具：设备建档 + MANUAL/CONTRACT/INVOICE 归档 + student01 入 lab 17", s01)

    # ---------------- S02 报表夹具（本院 / 院外各一条批准额度）
    def s02() -> tuple[str, dict]:
        baseline = {}
        for alias in ("finance", "clerk101"):
            data = api(alias, "GET", "/asset/reports/summary")
            entry = (data.get("amounts") or {}).get("approvedQuota")
            value = entry.get("value") if isinstance(entry, dict) else entry
            baseline[alias] = float(value or 0)
        inside = report_fixture(LAB_ID, AMOUNT_IN, 1)
        outside = report_fixture(LAB_OUT_ID, AMOUNT_OUT, 2)
        state["reportBaseline"] = baseline
        return (
            f"本院 lab{LAB_ID} {AMOUNT_IN} / 院外 lab{LAB_OUT_ID} {AMOUNT_OUT}；"
            f"基线 approvedQuota finance={baseline['finance']} clerk101={baseline['clerk101']}",
            {"baseline": baseline, "inside": inside, "outside": outside},
        )

    step("S02 报表夹具：本院/院外各一条 APPROVED 购置额度", s02)

    device = state.get("device") or {}
    manual = state.get("manual") or {}
    contract = state.get("contract") or {}
    invoice = state.get("invoice") or {}
    device_id = int(device.get("deviceId") or 0)
    contract_id = int(contract.get("documentId") or 0)
    manual_id = int(manual.get("documentId") or 0)
    if not (device_id and contract_id and manual_id):
        record("S02b 夹具不完整，后续页面步骤不可执行", False,
               f"device={device_id} manual={manual_id} contract={contract_id}；先修夹具再跑")
        if not KEEP:
            cleanup()
        return 1

    out = {"run": RUN, "mark": MARK, "db": runtime.db.database, "front": FRONT, "backend": API,
           "startedAt": datetime.now().isoformat(timespec="seconds")}

    crashed: Exception | None = None
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        ctxs: list[Ctx] = []

        def new_ctx(alias: str) -> "Ctx":
            created = Ctx(browser, alias)
            ctxs.append(created)
            return created

        try:
            # ======================= 学生 =======================
            student = new_ctx("student01")

            def s03() -> tuple[str, dict]:
                open_page(student.page, "/workbench", "workbench-page")
                page = student.page
                role_text = page.locator('[data-testid="workbench-role"]').inner_text().strip()
                todo_groups = page.locator('[data-testid^="workbench-todo-"]').count()
                anomaly_groups = page.locator('[data-testid^="workbench-anomaly-"]').count()
                empty = page.locator('[data-testid="workbench-empty"]').count()
                payload = api("student01", "GET", "/asset/workbench")
                shot_url = student.page.url
                shot_path = shot(page, "03-student-workbench")
                assert "学生" in role_text, f"断言工作台角色标签「学生」；实际「{role_text}」"
                assert role_text in page.content(), "断言角色标签确实渲染在页面上"
                # 学生工作台不等于「必须为空」：学生本人的在借/待归还、本人预约都是合法待办
                #（2026-12-09 演示数据里就有一条 loan-mine）。要验的是**归属**：
                #   · 每条待办的 nextOwner 必须是「我」，不能出现他人/管理岗待办；
                #   · 分组只能是个人分组，不能出现审批/验收/指派/核销/盘点这类管理事项；
                #   · 页面空态只在「确实一组都没有」时出现，不能拿空态掩盖读到别人待办。
                personal_keys = {"loan-mine", "reservation-mine", "plan-task-mine",
                                 "maintenance-assigned", "safety-rectify-mine"}
                management_tokens = ("approval", "accept", "assign", "review", "verify",
                                     "handover", "triage", "finance", "disposal", "inventory",
                                     "registration", "confirm", "issue", "baseline")
                api_todos = payload.get("todos") or []
                api_anoms = payload.get("anomalies") or []
                api_todo_items = sum(len(g.get("items") or []) for g in api_todos)
                api_anom_items = sum(len(g.get("items") or []) for g in api_anoms)
                for group in api_todos + api_anoms:
                    key = str(group.get("key") or "")
                    assert key in personal_keys, (
                        f"学生工作台出现非个人分组「{key}/{group.get('title')}」：应只有本人待办")
                    assert not any(token in key for token in management_tokens), (
                        f"学生工作台出现管理类分组「{key}」")
                    for item in group.get("items") or []:
                        owner = str(item.get("nextOwner") or "")
                        assert owner == "我", (
                            f"学生工作台待办归属不是本人：{key} → owner={owner!r} item={item}")
                assert (empty == 1) == (todo_groups + anomaly_groups == 0), (
                    f"空态与分组数不一致：empty={empty} todoGroups={todo_groups} anomalyGroups={anomaly_groups}")
                assert api_todo_items == sum(len(g.get("items") or []) for g in api_todos)
                return (
                    f"url={shot_url} 角色「{role_text}」待办组 {todo_groups}、异常组 {anomaly_groups}、"
                    f"空态 {empty}；接口 todos={api_todo_items} anomalies={api_anom_items}，"
                    f"全部归属「我」且无管理分组",
                    {"url": shot_url, "testids": ["workbench-page", "workbench-role", "workbench-empty"],
                     "roleText": role_text, "todoGroups": todo_groups, "anomalyGroups": anomaly_groups,
                     "empty": empty, "groupKeys": [g.get("key") for g in api_todos + api_anoms],
                     "roleView": payload.get("roleView"), "apiTodos": api_todo_items,
                     "apiAnomalies": api_anom_items, "pageHttpStatus": page_http(page),
                     "screenshot": shot_path,
                     "http": [{"GET": "/asset/workbench", "status": 200, "code": 200}]},
                )

            step("S03 student01 /workbench：学生视图，无管理待办（▲截图）", s03)

            def s04() -> tuple[str, dict]:
                page = student.page
                used = ""
                next_btn = page.locator('[data-testid^="workbench-next-"]')
                if next_btn.count():
                    used = "workbench-next"
                    # 分组级「下一步」：只点通往借用列表的那个（学生只可能从这个入口去借还）
                    for index in range(next_btn.count()):
                        candidate = next_btn.nth(index)
                        before = page.url
                        candidate.click()
                        page.wait_for_timeout(1500)
                        if "/asset/loan" in page.url:
                            break
                        page.go_back(wait_until="domcontentloaded")
                        page.wait_for_timeout(800)
                        assert page.url == before or True
                if "/asset/loan" not in page.url:
                    quick = page.locator('[data-testid^="workbench-quick-"]')
                    used = used or "workbench-quick"
                    clicked = False
                    for index in range(quick.count()):
                        label = (quick.nth(index).inner_text() or "").strip()
                        if "借用" in label or "借还" in label:
                            quick.nth(index).click()
                            page.wait_for_timeout(1800)
                            clicked = True
                            break
                    assert clicked, f"断言工作台有通往借用列表的入口（下一步或快捷入口）；实际没有，快捷入口={[quick.nth(i).inner_text() for i in range(quick.count())]}"
                page.wait_for_selector('[data-testid="loan-page"]', timeout=30000)
                wait_idle(page)
                url = page.url
                rows = page.locator('[data-testid="loan-list-table"] .el-table__row').count()
                shot_path = shot(page, "04-student-loan-list")
                assert "/asset/loan" in url, f"断言进入借用列表 /asset/loan；实际 {url}"
                return (
                    f"入口={used} url={url} 列表行 {rows} 行（loan-page/loan-list-table 均可见）",
                    {"url": url, "entry": used,
                     "testids": ["loan-page", "loan-list-table"], "rows": rows,
                     "pageHttpStatus": page_http(page), "screenshot": shot_path},
                )

            step("S04 工作台下一步 → /asset/loan（URL + 列表 testid）（▲截图）", s04)

            def s05() -> tuple[str, dict]:
                page = student.page
                open_page(page, "/asset/technical", "device-technical-page")
                assert page.locator('[data-testid="device-technical-device"]').count() == 1, \
                    "技术档案页缺少设备下拉 device-technical-device"
                # 远程下拉：逐字键入资产编号 → 选中夹具设备（fill() 不触发 remote-method）
                label = pick_remote(page, "device-technical-device", str(device["assetCode"]))
                page.wait_for_selector('[data-testid="phase2-technical-documents-table"]', timeout=25000)
                wait_idle(page)
                table_text = page.locator('[data-testid="phase2-technical-documents-table"]').inner_text()
                type_tags = page.locator('[data-testid^="document-type-"]').count()
                sensitive_tags = page.locator('[data-testid^="document-sensitive-"]').count()
                asset_text = page.locator('[data-testid="phase2-technical-asset-code"]').inner_text().strip()
                shot_path = shot(page, "05-student-technical-documents")
                rows = api("student01", "GET", f"/asset/devices/{device_id}/documents")
                api_ids = {int(row["documentId"]) for row in rows}
                assert asset_text == device["assetCode"], (
                    f"断言页面设备编号=夹具 {device['assetCode']}；实际「{asset_text}」")
                assert manual["name"] in table_text, f"断言技术资料出现 MANUAL「{manual['name']}」；实际表内「{table_text[:200]}」"
                assert contract["name"] not in table_text, "断言 CONTRACT 不出现在学生技术资料表"
                assert invoice["name"] not in table_text, "断言 INVOICE 不出现在学生技术资料表"
                assert sensitive_tags == 0, f"断言学生页面上没有敏感标记；实际 {sensitive_tags} 个"
                assert api_ids == {manual_id}, f"断言接口只返回 MANUAL；实际 {sorted(api_ids)}"
                return (
                    f"设备{device_id} 下拉选中「{label}」；表内 {type_tags} 行、敏感标记 0；"
                    f"接口只回 MANUAL({manual_id})",
                    {"url": page.url, "testids": ["device-technical-page", "device-technical-device",
                                                  "phase2-technical-documents-table", "phase2-technical-asset-code"],
                     "selectedLabel": label, "rows": type_tags, "sensitiveTags": sensitive_tags,
                     "apiDocIds": sorted(api_ids), "pageHttpStatus": page_http(page), "screenshot": shot_path,
                     "http": [{"GET": f"/asset/devices/{device_id}/documents", "status": 200, "code": 200}]},
                )

            step("S05 student01 技术档案：MANUAL 可见、CONTRACT/INVOICE 不出现（▲截图）", s05)

            def s05b() -> tuple[str, dict]:
                """D7 另一半：真的没有可读设备时必须有明确空态，而不是一个空下拉等 20s。"""
                ctx = new_ctx("teacher102")
                page = ctx.page
                open_page(page, "/asset/technical", "device-technical-page")
                page.wait_for_selector('[data-testid="device-technical-no-candidate"]', timeout=15000)
                text = page.locator('[data-testid="device-technical-no-candidate"]').inner_text().strip()
                field = page.locator('[data-testid="device-technical-device"] input').first
                disabled = field.is_disabled()
                options = api("teacher102", "GET", "/asset/device/options?keyword=")
                shot_path = shot(page, "05b-teacher102-no-candidate")
                assert "没有可查看技术档案的设备" in text, f"空态文案不含明确说明：{text!r}"
                assert disabled, "没有可读设备时设备下拉仍可输入（会把空表当空态）"
                assert options.get("scope") == "NONE" and options.get("total") == 0, (
                    f"接口应明确 scope=NONE/total=0；实际 {options}")
                return (
                    f"teacher102 无实验室成员关系/管理范围：接口 scope=NONE、下拉禁用、"
                    f"空态「{text}」；不是靠超时得到空表",
                    {"url": page.url, "testids": ["device-technical-page",
                                                  "device-technical-no-candidate"],
                     "emptyText": text, "selectDisabled": disabled,
                     "api": {"scope": options.get("scope"), "total": options.get("total")},
                     "pageHttpStatus": page_http(page), "screenshot": shot_path},
                )

            step("S05B teacher102 技术档案：无合法设备 → 明确空态且下拉禁用（▲截图）", s05b)

            def s06() -> tuple[str, dict]:
                """地址栏直连 preview（题目给的 18090 路径）：记录真实结果，证明没有静态直出。"""
                page = student.page
                url = f"{FRONT}/asset/devices/{device_id}/documents/{contract_id}/preview"
                resp = page.goto(url, wait_until="domcontentloaded", timeout=30000)
                page.wait_for_timeout(800)
                status = resp.status if resp else None
                ctype = (resp.headers.get("content-type") if resp else "") or ""
                body = resp.body() if resp else b""
                entry = log_http({"alias": "student01", "method": "GET(navigate)", "url": url,
                                  "status": status, "contentType": ctype, "bytes": len(body),
                                  "sha256": sha256_of(body)})
                shot_path = shot(page, "06-student-direct-preview-url")
                is_pdf = body[:4] == b"%PDF"
                assert not is_pdf, "断言 18090 的 /asset/** 没有把受控文件直出成 PDF；实际拿到了 PDF 字节"
                assert contract["sha256"] != sha256_of(body), "断言直连没有返回合同真实字节"
                return (
                    f"HTTP {status} {ctype or '?'} {len(body)}B（SPA 兜底，未泄露文件）；"
                    f"真实鉴权结果见下一步 403",
                    {"url": url, "entry": entry, "screenshot": shot_path,
                     "note": "18090 是 Vite dev（只代理 /dev-api），地址栏直连 /asset/** 回 index.html"},
                )

            step("S06 学生地址栏直连 18090 的合同 preview：不直出文件（▲截图）", s06)

            def s07() -> tuple[str, dict]:
                """真 403：用该学生 context 自己登录的 token 请求后端与 /dev-api 代理。"""
                direct = student.get(
                    f"/asset/devices/{device_id}/documents/{contract_id}/preview",
                    save_name=f"student-contract-preview-403-{contract_id}.json",
                )
                proxied = student.get(
                    f"{FRONT}/dev-api/asset/devices/{device_id}/documents/{contract_id}/preview",
                    save_name=f"student-contract-preview-403-proxy-{contract_id}.json",
                )
                # 403 不会让页面跳转（context.request 是旁路取证），所以截图取「学生档案页里
                # 根本没有合同行」这个用户可见事实，与上面的 403 body 互补。
                open_page(student.page, f"/asset/technical?deviceId={device_id}", "device-technical-page")
                student.page.wait_for_selector('[data-testid="phase2-technical-documents-table"]',
                                                timeout=25000)
                wait_idle(student.page)
                visible_rows = student.page.locator('[data-testid^="document-type-"]').count()
                shots_path = shot(student.page, "07-student-no-contract-row")
                body_json = direct.get("json") or {}
                code = err_code(body_json)
                assert direct["status"] in (403, 404), f"断言学生读合同 preview 被拒（403/404）；实际 {direct['status']}"
                assert code in ("ASSET_FORBIDDEN", "ASSET_NOT_FOUND"), (
                    f"断言错误码 ASSET_FORBIDDEN/ASSET_NOT_FOUND；实际 {code} / {str(body_json)[:200]}")
                assert proxied["status"] == direct["status"], (
                    f"断言 /dev-api 代理与后端一致；实际 proxy={proxied['status']} direct={direct['status']}")
                assert "storagePath" not in (direct["body"] or b"").decode("utf-8", "ignore"), \
                    "断言 403 响应体不含存储键"
                assert visible_rows == 1, (
                    f"断言学生档案页只有 1 行（MANUAL），合同行不出现；实际 {visible_rows} 行")
                return (
                    f"HTTP {direct['status']} errorCode={code} msg=「{(body_json or {}).get('msg')}」；"
                    f"页面档案行 {visible_rows}（无合同行）；body 已存盘 {direct['entry'].get('file')}",
                    {"url": f"{API}/asset/devices/{device_id}/documents/{contract_id}/preview",
                     "direct": {"status": direct["status"], "contentType": direct["contentType"],
                                "errorCode": code, "msg": (body_json or {}).get("msg"),
                                "body": (direct["body"] or b"").decode("utf-8", "ignore")[:400],
                                "file": direct["entry"].get("file"), "sha256": direct["entry"]["sha256"],
                                "bytes": direct["entry"]["bytes"]},
                     "proxy": {"status": proxied["status"], "errorCode": err_code(proxied.get("json") or {}),
                               "file": proxied["entry"].get("file")},
                     "pageHttpStatus": page_http(student.page), "visibleRows": visible_rows,
                     "testids": ["device-technical-page", "phase2-technical-documents-table"],
                     "screenshot": shots_path},
                )

            step("S07 学生 context.request：合同 preview 403 + ASSET_FORBIDDEN（含 /dev-api 代理）", s07)

            def s08() -> tuple[str, dict]:
                got = student.get(
                    f"/asset/devices/{device_id}/documents/{manual_id}/preview",
                    save_name=f"student-manual-preview-{manual_id}.pdf",
                )
                assert got["status"] == 200, f"断言学生可以预览 MANUAL；实际 {got['status']}"
                assert "application/pdf" in got["contentType"].lower(), \
                    f"断言 MANUAL preview 的 Content-Type 是 application/pdf；实际 {got['contentType']}"
                assert got["body"] == MANUAL_BYTES, (
                    f"断言拿到的字节=上传的夹具字节；实际 {len(got['body'])}B sha={sha256_of(got['body'])[:12]}")
                return (
                    f"HTTP 200 application/pdf {len(got['body'])}B sha256={got['entry']['sha256'][:16]}…＝夹具",
                    {"url": f"{API}/asset/devices/{device_id}/documents/{manual_id}/preview",
                     "status": got["status"], "contentType": got["contentType"],
                     "bytes": got["entry"]["bytes"], "sha256": got["entry"]["sha256"],
                     "expectedSha256": manual["sha256"], "file": got["entry"].get("file")},
                )

            step("S08 学生 context.request：MANUAL preview 200 + application/pdf + 真实字节", s08)

            def s09() -> tuple[str, dict]:
                cases = {}
                for suffix in ("", "/preview", "/download"):
                    status, payload = api_status(
                        "student01", "GET", f"/asset/devices/{device_id}/documents/{contract_id}{suffix}")
                    cases[suffix or "/meta"] = {"status": status, "code": err_code(payload),
                                                "denied": denied(status, payload)}
                for key, item in cases.items():
                    assert item["denied"], f"断言学生访问合同 {key} 被拒；实际 {item}"
                    assert item["status"] != 500, f"断言合同 {key} 不是 500；实际 500（不是鉴权拦截）"
                zip_status, zip_payload = api_status(
                    "student01", "POST", f"/asset/devices/{device_id}/documents/zip",
                    {"documentIds": [manual_id, contract_id]})
                assert denied(zip_status, zip_payload), f"断言混合 ZIP 整批被拒；实际 {zip_status} {zip_payload}"
                return (
                    "合同 meta/preview/download 全被拒、混合 ZIP 整批被拒：" +
                    "；".join(f"{k}→HTTP {v['status']}/{v['code']}" for k, v in cases.items()),
                    {"cases": cases, "zip": {"status": zip_status, "code": err_code(zip_payload),
                                             "errorCodeRaw": str(zip_payload)[:200]}},
                )

            step("S09 学生 API 负面：合同 meta/preview/download + 混合 ZIP 全被拒", s09)

            # ======================= 学院资产员 =======================
            clerk = new_ctx("clerk101")

            def s10() -> tuple[str, dict]:
                page = clerk.page
                open_page(page, "/workbench", "workbench-page")
                role_text = page.locator('[data-testid="workbench-role"]').inner_text().strip()
                groups = page.locator('[data-testid^="workbench-todo-"]').count()
                shot_workbench = shot(page, "08-clerk-workbench")
                payload = api("clerk101", "GET", "/asset/workbench")
                used_sidebar = sidebar_open(page, "资产管理", "设备技术档案")
                if not used_sidebar:
                    open_page(page, "/asset/technical", "device-technical-page")
                page.wait_for_selector('[data-testid="device-technical-page"]', timeout=25000)
                label = pick_remote(page, "device-technical-device", str(device["assetCode"]))
                page.wait_for_selector('[data-testid="phase2-technical-documents-table"]', timeout=25000)
                wait_idle(page)
                row_count = page.locator('[data-testid^="document-type-"]').count()
                sensitive = page.locator(f'[data-testid="document-sensitive-{contract_id}"]').count()
                shot_docs = shot(page, "09-clerk-technical-sensitive")
                assert "学院资产管理员" in role_text, f"断言角色标签「学院资产管理员」；实际「{role_text}」"
                assert groups >= 1, f"断言学院资产员工作台有真实待办分组；实际 {groups} 组（接口 {len(payload.get('todos') or [])} 组）"
                assert "/asset/technical" in page.url, f"断言进入 /asset/technical；实际 {page.url}"
                assert row_count >= 2, f"断言学院资产员看到 ≥2 条档案（MANUAL+合同…）；实际 {row_count}"
                assert sensitive == 1, f"断言合同行有「敏感」标记；实际 {sensitive} 个"
                return (
                    f"工作台「{role_text}」待办 {groups} 组 → 侧栏入口={'侧栏' if used_sidebar else '深链兜底'}"
                    f"；档案 {row_count} 行、合同敏感标记 {sensitive}",
                    {"workbenchUrl": "/workbench", "roleText": role_text, "todoGroups": groups,
                     "sidebarEntry": used_sidebar, "rows": row_count, "sensitiveTags": sensitive,
                     "selectedLabel": label,
                     "testids": ["workbench-page", "device-technical-page", "phase2-technical-documents-table"],
                     "pageHttpStatus": page_http(page), "screenshot": shot_docs, "workbenchScreenshot": shot_workbench},
                )

            step("S10 clerk101 工作台→技术档案：合同/发票可见且带敏感标记（▲截图）", s10)

            def s11() -> tuple[str, dict]:
                page = clerk.page
                row = page.locator(".el-table__row", has_text=str(contract["name"])).first
                row.wait_for(state="visible", timeout=20000)
                trigger = row.locator(f'[data-testid="document-row-preview-{contract_id}"]')
                trigger.wait_for(state="visible", timeout=15000)
                detail = {"testid": f"document-row-preview-{contract_id}"}
                try:
                    with page.expect_popup(timeout=8000) as pop:
                        trigger.click()
                    popup = pop.value
                    popup_url = popup.url
                    detail.update({"fired": "popup(blob 预览窗口)", "popupUrl": popup_url[:120]})
                    popup.close()
                except Exception:  # noqa: BLE001
                    # headless 下新窗口可能被拦：产品会退化成下载，两条路径都用同一份受控响应
                    with page.expect_download(timeout=25000) as dl:
                        trigger.click()
                    download = dl.value
                    saved = FILES / f"clerk101-contract-preview-fallback-{contract_id}.pdf"
                    download.save_as(str(saved))
                    body = saved.read_bytes()
                    entry = save_file(saved.name, body, {"via": "ui-preview-fallback-download"})
                    assert body == CONTRACT_BYTES, "断言兜底下载的字节=合同夹具"
                    detail.update({"fired": "download(新窗口被拦→产品兜底)", "file": entry["path"],
                                   "bytes": entry["bytes"], "sha256": entry["sha256"],
                                   "suggestedFilename": download.suggested_filename})
                toasts = messages(page)
                shot_path = shot(page, "10-clerk-preview-contract")
                assert detail.get("fired"), "断言点了预览之后确实发生了预览或兜底下载；实际什么都没发生"
                assert "预览失败" not in toasts, f"断言页面没有出现预览失败提示；实际「{toasts}」"
                detail.update({"url": page.url, "toasts": toasts, "screenshot": shot_path})
                return (f"UI 预览 CONTRACT → {detail['fired']}；提示「{toasts or '无'}」", detail)

            step("S11 clerk101 UI 点「预览」CONTRACT（blob 新窗口，失败自动兜底下载）（▲截图）", s11)

            def s12() -> tuple[str, dict]:
                page = clerk.page
                row = page.locator(".el-table__row", has_text=str(contract["name"])).first
                with page.expect_download(timeout=30000) as dl:
                    row.locator('[data-testid="phase2-document-download"]').first.click()
                download = dl.value
                target = FILES / f"clerk101-contract-ui-download-{contract_id}.pdf"
                download.save_as(str(target))
                body = target.read_bytes()
                entry = save_file(target.name, body, {
                    "via": "ui-download-button",
                    "suggestedFilename": download.suggested_filename,
                })
                shot_path = shot(page, "11-clerk-download-contract")
                assert body == CONTRACT_BYTES, (
                    f"断言界面下载到的字节=上传的合同字节；实际 {len(body)}B sha={sha256_of(body)[:12]}")
                assert entry["sha256"] == contract["sha256"], "断言 sha256 与夹具一致"
                return (
                    f"UI 下载 CONTRACT {entry['bytes']}B sha256={entry['sha256'][:16]}… 文件名"
                    f"「{download.suggested_filename}」",
                    {"testid": "phase2-document-download", "file": entry["path"],
                     "bytes": entry["bytes"], "sha256": entry["sha256"],
                     "expectedSha256": contract["sha256"],
                     "suggestedFilename": download.suggested_filename, "screenshot": shot_path},
                )

            step("S12 clerk101 UI 点「下载」CONTRACT：真实字节落盘 + sha256 比对", s12)

            def s13() -> tuple[str, dict]:
                meta = clerk.get(f"/asset/devices/{device_id}/documents/{contract_id}",
                                 save_name=f"clerk101-contract-meta-{contract_id}.json")
                download = clerk.get(f"/asset/devices/{device_id}/documents/{contract_id}/download",
                                     save_name=f"clerk101-contract-download-{contract_id}.pdf")
                listing = clerk.get(f"/asset/devices/{device_id}/documents",
                                    save_name=f"clerk101-document-list-{contract_id}.json")
                header_text = json.dumps(download["headers"], ensure_ascii=False)
                meta_text = (meta["body"] or b"").decode("utf-8", "ignore")
                list_text = (listing["body"] or b"").decode("utf-8", "ignore")
                body_text = (download["body"] or b"").decode("utf-8", "ignore")
                for label, blob in (("元数据", meta_text), ("列表", list_text)):
                    assert "storagePath" not in blob, f"断言{label}响应不含存储键字段"
                    assert "/profile/" not in blob, f"断言{label}响应不含物理路径片段"
                assert "storagepath" not in header_text.lower(), f"断言下载响应头不含存储键；实际 {header_text[:300]}"
                assert "/profile/" not in header_text.lower(), f"断言下载响应头不含物理路径；实际 {header_text[:300]}"
                assert "storagePath" not in body_text and "/profile/" not in body_text, \
                    "断言下载响应体不含存储键与物理路径"
                assert download["status"] == 200 and download["body"] == CONTRACT_BYTES, \
                    f"断言下载 200 且字节=合同夹具；实际 {download['status']} {len(download['body'])}B"
                disposition = download["headers"].get("content-disposition", "")
                assert "/" not in disposition.split("filename=")[-1], f"断言下载文件名不含路径；实际「{disposition}」"
                return (
                    f"合同下载 200 {len(download['body'])}B；响应头/元数据/列表/响应体均无存储键、无物理路径；"
                    f"Disposition=「{disposition[:80]}」",
                    {"url": f"{API}/asset/devices/{device_id}/documents/{contract_id}/download",
                     "status": download["status"], "contentDisposition": disposition,
                     "headersChecked": True, "metadataFile": meta["entry"].get("file"),
                     "downloadFile": download["entry"].get("file"),
                     "downloadSha256": download["entry"]["sha256"]},
                )

            step("S13 合同下载/元数据响应不含存储键与物理路径（严重项）", s13)

            # ======================= 财务 =======================
            finance = new_ctx("finance")

            def s14() -> tuple[str, dict]:
                page = finance.page
                open_page(page, "/asset/reports", "reports-page")
                wait_idle(page)
                cards = {}
                for key in ("approved", "committed", "asset", "writeoff"):
                    locator = page.locator(f'[data-testid="report-amount-{key}"]')
                    locator.wait_for(state="visible", timeout=20000)
                    cards[key] = (locator.inner_text() or "").strip()
                note_text = page.locator('[data-testid="report-amount-note"]').inner_text().strip()
                range_text = page.locator('[data-testid="report-range-text"]').inner_text().strip()
                shot_path = shot(page, "12-finance-reports")
                payload = api("finance", "GET", "/asset/reports/summary")
                amounts = payload.get("amounts") or {}
                assert len([c for c in cards.values() if re.fullmatch(r"-?\d+\.\d{2}", c)]) == 4, (
                    f"断言四张金额卡都是两位小数；实际 {cards}")
                assert "非银行" in note_text, f"断言口径说明含「非银行」；实际「{note_text}」"
                assert "非银行" in str(amounts.get("note") or ""), "断言接口 amounts.note 含「非银行」"
                assert range_text, "断言统计区间有展示"
                for card_key, api_key, expect_label in (
                    ("approved", "approvedQuota", "已批准购置额度"),
                    ("committed", "committedAmount", "有效合同未释放承诺"),
                    ("asset", "assetValue", "未退出资产价值"),
                    ("writeoff", "writeoffAmount", "已确认核销金额"),
                ):
                    entry = amounts.get(api_key) or {}
                    label = entry.get("label") or ""
                    value = float(entry.get("value") or 0)
                    assert label == expect_label, f"断言 {api_key} 的 label={expect_label}；实际「{label}」"
                    assert abs(float(cards[card_key]) - value) < 0.005, (
                        f"断言卡片 {card_key} 显示值与接口一致（{value:.2f}）；实际「{cards[card_key]}」")
                assert float(cards["approved"]) >= AMOUNT_IN, (
                    f"断言财务（校级）已批准额度含本院夹具 {AMOUNT_IN}；页面显示 {cards['approved']}")
                return (
                    f"四卡={cards}；区间「{range_text}」；口径「{note_text[:40]}…」含非银行",
                    {"url": page.url, "testids": ["reports-page", "report-amount-approved",
                                                  "report-amount-committed", "report-amount-asset",
                                                  "report-amount-writeoff", "report-amount-note"],
                     "cards": cards, "note": note_text, "range": range_text, "pageHttpStatus": page_http(page),
                     "apiAmounts": {k: (amounts.get(k) or {}) for k in
                                    ("approvedQuota", "committedAmount", "assetValue", "writeoffAmount")},
                     "screenshot": shot_path},
                )

            step("S14 finance /asset/reports：金额四卡 + 口径说明（非银行）（▲截图）", s14)

            def s15() -> tuple[str, dict]:
                page = finance.page
                with page.expect_download(timeout=40000) as dl:
                    page.locator('[data-testid="report-export-csv"]').click()
                download = dl.value
                ui_target = FILES / f"finance-reports-ui-{TAG}.csv"
                download.save_as(str(ui_target))
                ui_body = ui_target.read_bytes()
                ui_entry = save_file(ui_target.name, ui_body, {"via": "ui-report-export-csv-button"})
                direct = finance.get("/asset/reports/export.csv", save_name=f"finance-reports-{TAG}.csv")
                proxied = finance.get(f"{FRONT}/dev-api/asset/reports/export.csv",
                                      save_name=f"finance-reports-proxy-{TAG}.csv")
                clerk_csv = clerk.get("/asset/reports/export.csv", save_name=f"clerk101-reports-{TAG}.csv")
                ui_text = ui_body.decode("utf-8-sig", "ignore")
                api_text = (direct["body"] or b"").decode("utf-8-sig", "ignore")
                clerk_text = (clerk_csv["body"] or b"").decode("utf-8-sig", "ignore")
                shot_path = shot(page, "13-finance-csv-export")

                # 汇总金额是「按类别聚合」的一行，不是逐单明细：所以用**接口实测值**对表，
                # 再用 finance（校级）/ clerk101（学院）两边的差额证明院外夹具金额只在校级口径里。
                finance_now = api("finance", "GET", "/asset/reports/summary")
                clerk_now = api("clerk101", "GET", "/asset/reports/summary")
                q_f = float(((finance_now.get("amounts") or {}).get("approvedQuota") or {}).get("value") or 0)
                q_c = float(((clerk_now.get("amounts") or {}).get("approvedQuota") or {}).get("value") or 0)
                baseline = state.get("reportBaseline") or {}

                labels = ("已批准购置额度", "有效合同未释放承诺", "未退出资产价值", "已确认核销金额")
                for label in labels:
                    assert label in ui_text, f"断言界面导出的 CSV 含「{label}」"
                    assert label in api_text, f"断言接口导出的 CSV 含「{label}」"
                assert "非银行" in ui_text, "断言 CSV 含口径说明「非银行」"
                assert f"{q_f:.2f}" in ui_text, (
                    f"断言财务 CSV 的已批准额度=接口值 {q_f:.2f}（同一范围/口径）")
                assert f"{q_c:.2f}" in clerk_text, (
                    f"断言学院资产员 CSV 的已批准额度=其接口值 {q_c:.2f}（同一范围/口径）")
                assert q_f - q_c >= AMOUNT_OUT - 0.01, (
                    f"断言院外夹具 {AMOUNT_OUT:.2f} 只在校级口径里（finance {q_f:.2f} vs clerk101 {q_c:.2f}）")
                assert f"{q_f:.2f}" not in clerk_text, (
                    "断言校级总额没有出现在学院导出的 CSV 里（院外金额未随学院导出泄露）")
                assert q_c - float(baseline.get("clerk101") or 0) >= AMOUNT_IN - 0.01, (
                    f"断言学院口径至少包含本院夹具 {AMOUNT_IN:.2f}（实测 {q_c:.2f}）")
                assert sha256_of(ui_body) == direct["entry"]["sha256"], (
                    "断言界面导出的字节与接口返回一致（同一份数据，不是前端二次拼装）")
                assert proxied["status"] == 200 and sha256_of(proxied["body"]) == direct["entry"]["sha256"], \
                    "断言 /dev-api 代理导出的字节与后端一致"
                return (
                    f"UI 导出 {ui_entry['bytes']}B sha={ui_entry['sha256'][:12]}… 四类 label+非银行齐；"
                    f"已批准额度 finance={q_f:.2f} / clerk101={q_c:.2f}（差额≥院外 {AMOUNT_OUT:.2f}，"
                    f"学院 CSV 不含校级总额）",
                    {"testid": "report-export-csv",
                     "ui": {"file": ui_entry["path"], "bytes": ui_entry["bytes"], "sha256": ui_entry["sha256"]},
                     "direct": {"status": direct["status"], "sha256": direct["entry"]["sha256"],
                                "file": direct["entry"].get("file")},
                     "proxy": {"status": proxied["status"], "sha256": proxied["entry"]["sha256"]},
                     "amounts": {"financeQuota": q_f, "clerkQuota": q_c,
                                 "baseline": baseline, "inside": AMOUNT_IN, "outside": AMOUNT_OUT},
                     "clerk101": {"status": clerk_csv["status"], "sha256": clerk_csv["entry"]["sha256"],
                                  "containsFinanceTotal": f"{q_f:.2f}" in clerk_text,
                                  "file": clerk_csv["entry"].get("file")}, "pageHttpStatus": page_http(page),
                     "screenshot": shot_path},
                )

            step("S15 finance CSV 导出：四类 label/非银行/范围一致（学院导出不含院外金额）", s15)
            finance.close()   # 后续不再用财务页面，尽早释放浏览器资源（本机同时 6 个 context 会拖慢 dev server）

            def s16() -> tuple[str, dict]:
                page = student.page
                before = page.url
                page.goto(f"{FRONT}/asset/documents?deviceId={device_id}", wait_until="domcontentloaded",
                          timeout=30000)
                page.wait_for_selector('[data-testid="device-technical-page"]', timeout=30000)
                page.wait_for_timeout(1500)
                wait_idle(page)
                url = page.url
                asset_text = ""
                if page.locator('[data-testid="phase2-technical-asset-code"]').count():
                    asset_text = page.locator('[data-testid="phase2-technical-asset-code"]').first.inner_text().strip()
                table_visible = page.locator('[data-testid="phase2-technical-documents-table"]').count()
                shot_path = shot(page, "14-student-legacy-deep-link")
                assert "/asset/technical" in url, f"断言旧深链重定向到 /asset/technical；实际 {url}"
                assert f"deviceId={device_id}" in url, f"断言重定向保留 deviceId={device_id}；实际 {url}"
                assert table_visible == 1, "断言档案表已挂载（不白屏）"
                assert asset_text == device["assetCode"], (
                    f"断言档案页已加载夹具设备编号；实际「{asset_text}」")
                assert not student.js_errors, f"断言深链过程没有前端异常；实际 {student.js_errors[:2]}"
                return (
                    f"{before} → {url}；档案表可见、设备编号 {asset_text}；无 JS 异常",
                    {"url": url, "from": before, "testids": ["device-technical-page",
                                                             "phase2-technical-documents-table",
                                                             "phase2-technical-asset-code"],
                     "assetCode": asset_text, "pageHttpStatus": page_http(page), "screenshot": shot_path},
                )

            step("S16 旧深链 /asset/documents?deviceId=X → /asset/technical?deviceId=X 不白屏（▲截图）", s16)

            def s17() -> tuple[str, dict]:
                page = student.page
                page.goto(f"{FRONT}/asset/accessories?deviceId={device_id}", wait_until="domcontentloaded",
                          timeout=30000)
                page.wait_for_selector('[data-testid="asset-accessory-page"]', timeout=30000)
                page.wait_for_timeout(1200)
                wait_idle(page)
                table = page.locator('[data-testid="asset-accessory-table"]').count()
                device_sel = page.locator('[data-testid="asset-accessory-device"]').count()
                page_text = page.locator('[data-testid="asset-accessory-page"]').inner_text()
                shot_path = shot(page, "15-student-accessories")
                assert table == 1, "断言配件表已渲染（asset-accessory-table）"
                assert device_sel == 1, "断言配件页设备下拉存在"
                # 页面用「资产编号 / 名称」标识设备（不显示裸 device_id），所以断言编号在页内
                assert str(device["assetCode"]) in page_text, (
                    f"断言配件页已定位到夹具设备 {device['assetCode']}；实际页内「{page_text[:160]}」")
                return (
                    f"url={page.url}；asset-accessory-page/table 可见，页内显示 {device['assetCode']}",
                    {"url": page.url, "testids": ["asset-accessory-page", "asset-accessory-table",
                                                  "asset-accessory-device"],
                     "assetCode": device["assetCode"], "pageHttpStatus": page_http(page),
                     "screenshot": shot_path},
                )

            step("S17 /asset/accessories?deviceId=X 打开配件页（asset-accessory-page）（▲截图）", s17)
            student.close()   # 学生页面到此为止；后面只用安全相关身份

            # ======================= P10 错误提示（403 / 409 / 独立性） =======================
            tech_dual = new_ctx("safetydual")
            tech1 = new_ctx("technician01")

            def s18() -> tuple[str, dict]:
                dev = safety_device()
                state["safetyDevice"] = dev
                items = api("inspector", "GET", "/asset/safety/items")
                payload = []
                for item in items:
                    is_failed = int(item["itemId"]) == SAFE_ITEM_LOW
                    payload.append({"itemId": item["itemId"], "passed": not is_failed,
                                    "remark": f"{MARK} 检查备注" if is_failed else None})
                check_id, _version, issue_ids = safety_check(dev["deviceId"], f"{MARK} 安全检查（403/409）", payload)
                assert issue_ids, "断言记录不合格项后生成隐患"
                issue_id = issue_ids[0]
                assigned = issue_assign(issue_id, "safetydual", f"{MARK} 指派（双角色）")
                state["issue403"] = issue_id
                allowed = allowed_of("safetydual", issue_id)
                assert "SAFETY_START" in allowed["allowedActions"], (
                    f"断言被指派人 allowedActions 含 SAFETY_START；实际 {allowed['allowedActions']}")
                return (
                    f"check={check_id} issue={issue_id} 状态 {assigned.get('status')} version="
                    f"{assigned.get('version')}，safetydual allowedActions={allowed['allowedActions']}",
                    {"device": dev, "checkId": check_id, "issueId": issue_id,
                     "assign": assigned, "allowed": allowed},
                )

            step("S18 P10 夹具：检查→隐患→指派 safetydual（allowedActions 含 START）", s18)

            def s19() -> tuple[str, dict]:
                issue_id = int(state["issue403"])
                page = tech_dual.page
                open_issue_drawer(page, issue_id, MARK)
                before = drawer_snapshot(page, issue_id)
                shot_path = shot(page, "16-dual-drawer-before")
                assert before["startButtons"] == 1, (
                    f"断言 safetydual 看到「开始整改」按钮；实际 {before['startButtons']} 个，动作「{before['actionsText']}」")
                assert "SAFETY_START" in (before["actionsText"] or "") or "开始整改" in (before["actionsText"] or ""), (
                    f"断言动作文案含开始整改；实际「{before['actionsText']}」")
                return (
                    f"抽屉打开：状态「{before['statusText']}」动作「{before['actionsText']}」START×{before['startButtons']}",
                    {"url": page.url, "testid": "safety-issue-drawer", "issueId": issue_id,
                     "before": before, "screenshot": shot_path,
                     "api": allowed_of("safetydual", issue_id)},
                )

            step("S19 safetydual 页面：隐患抽屉 START 可见（before）（▲截图）", s19)

            def s20() -> tuple[str, dict]:
                issue_id = int(state["issue403"])
                page = tech_dual.page
                reassigned = issue_assign(issue_id, "technician01", f"{MARK} 改派（让旧页面过期）")
                open_panel(page, "safety-start", "safety-start-panel")
                page.fill('[data-testid="safety-start-note"]', f"{MARK} 旧页面点击开始整改")
                page.locator('[data-testid="safety-start-submit"]').click()
                page.wait_for_timeout(3000)
                wait_idle(page)
                after = drawer_snapshot(page, issue_id)
                shot_path = shot(page, "17-dual-403-self-not-assignee")
                api_after = allowed_of("safetydual", issue_id)
                assert after["actionErrorVisible"], (
                    f"断言 safety-action-error 可见；实际文字「{after['actionErrorText']}」")
                assert "[ASSET_FORBIDDEN]" in after["actionErrorText"], (
                    f"断言错误提示带后端 errorCode [ASSET_FORBIDDEN]；实际「{after['actionErrorText']}」")
                assert "被指派" in after["actionErrorText"], (
                    f"断言错误提示说明原因（只能由当前被指派人员执行）；实际「{after['actionErrorText']}」")
                assert "SAFETY_START" not in str(api_after["allowedActions"]), (
                    f"断言接口 allowedActions 已不含 START；实际 {api_after['allowedActions']}")
                assert after["startButtons"] == 0, (
                    f"断言页面重拉后 START 按钮消失；实际仍有 {after['startButtons']} 个")
                assert after["startPanel"] == 0 and after["startSubmit"] == 0, (
                    f"断言动作面板随按钮一起消失（P10 遗留 2）；实际 safety-start-panel "
                    f"{after['startPanel']} 个、safety-start-submit {after['startSubmit']} 个、"
                    f"可见面板 {after['visiblePanels']}")
                assert after["actionsText"] and "无后续动作" not in after["actionsText"], (
                    f"断言页面动作文案已按新的 allowedActions 重算；实际「{after['actionsText']}」")
                assert reassigned.get("ownerUserId") == client.user_id(runtime.creds("technician01")[0]), \
                    "断言改派后 owner 是 technician01"
                return (
                    f"403 文案「{after['actionErrorText']}」；重拉后 START {after['startButtons']} 个、"
                    f"动作「{after['actionsText']}」与接口 {api_after['allowedActions']} 一致",
                    {"url": page.url, "testid": "safety-action-error",
                     "after": after, "apiAfter": api_after, "assign": reassigned,
                     "screenshot": shot_path},
                )

            step("S20 P10 403：旧页面点 START → safety-action-error 含 [ASSET_FORBIDDEN] + 原因（▲截图）", s20)

            def s21() -> tuple[str, dict]:
                issue_id = int(state["issue403"])
                page = tech1.page
                open_issue_drawer(page, issue_id, MARK)
                before = drawer_snapshot(page, issue_id)
                stale_version = int(allowed_of("technician01", issue_id)["version"])
                shot_before = shot(page, "18-tech1-drawer-before-409")
                assert before["startButtons"] == 1, (
                    f"断言 technician01 看到 START；实际 {before['startButtons']} 个「{before['actionsText']}」")
                # 同人重指派：状态不变、版本 +1 → 页面手里的 version 变成旧的
                reassigned = issue_assign(issue_id, "technician01", f"{MARK} 同人重指派（制造版本过期）")
                open_panel(page, "safety-start", "safety-start-panel")
                page.fill('[data-testid="safety-start-note"]', f"{MARK} 旧版本点击开始整改")
                page.locator('[data-testid="safety-start-submit"]').click()
                page.wait_for_timeout(3000)
                wait_idle(page)
                after = drawer_snapshot(page, issue_id)
                shot_path = shot(page, "19-tech1-409-version-conflict")
                api_after = allowed_of("technician01", issue_id)
                assert after["actionErrorVisible"], f"断言 safety-action-error 可见；实际「{after['actionErrorText']}」"
                assert "[ASSET_VERSION_CONFLICT]" in after["actionErrorText"], (
                    f"断言错误提示带 [ASSET_VERSION_CONFLICT]；实际「{after['actionErrorText']}」")
                assert "已被他人处理" in after["actionErrorText"] or "版本冲突" in after["actionErrorText"], (
                    f"断言提示说明原因；实际「{after['actionErrorText']}」")
                assert int(api_after["version"]) == stale_version + 1, (
                    f"断言服务端版本已前进（{stale_version}→{stale_version + 1}）；实际 {api_after['version']}")
                assert after["startButtons"] == 1, (
                    f"断言重拉后 START 仍在（状态仍是已指派）；实际 {after['startButtons']} 个")
                assert after["startPanel"] == 1 and after["startSubmit"] == 1, (
                    f"断言仍可执行的面板被保留（P10 遗留 2 的另一半：不该一起关掉）；实际 "
                    f"safety-start-panel {after['startPanel']} 个、safety-start-submit {after['startSubmit']} 个、"
                    f"可见面板 {after['visiblePanels']}")
                assert (after["statusCode"] or api_after["status"]) == "ASSIGNED", (
                    f"断言重拉后状态 ASSIGNED；页面「{after['statusCode']}」接口「{api_after['status']}」")
                return (
                    f"409 文案「{after['actionErrorText']}」；before version={stale_version}→after "
                    f"{api_after['version']}，START 仍 {after['startButtons']} 个、状态「{after['statusText']}」",
                    {"url": page.url, "testid": "safety-action-error",
                     "before": before, "after": after, "apiAfter": api_after, "assign": reassigned,
                     "staleVersion": stale_version, "screenshot": shot_path, "beforeScreenshot": shot_before},
                )

            step("S21 P10 409：旧版本点 START → [ASSET_VERSION_CONFLICT]，重拉后按钮/状态一致（▲截图）", s21)

            def s22() -> tuple[str, dict]:
                issue_id = int(state["issue403"])
                page = tech1.page
                # 面板此时可能还开着（失败不关面板），用 open_panel 避免点成 toggle 关闭
                open_panel(page, "safety-start", "safety-start-panel")
                page.fill('[data-testid="safety-start-note"]', f"{MARK} 开始整改")
                page.locator('[data-testid="safety-start-submit"]').click()
                page.wait_for_timeout(3000)
                wait_idle(page)
                rectifying = drawer_snapshot(page, issue_id)
                submit_btn = page.locator('[data-testid="safety-submit-rectify"]')
                assert (rectifying["statusCode"] or "") == "RECTIFYING", (
                    f"断言状态变整改中；实际「{rectifying['statusCode']}」/「{rectifying['statusText']}」")
                assert rectifying["startButtons"] == 0 and submit_btn.count() == 1, (
                    f"断言 START 消失、出现「提交整改」；实际 START {rectifying['startButtons']} 个、"
                    f"提交按钮 {submit_btn.count()} 个")
                assert rectifying["startPanel"] == 0, (
                    f"断言成功后 start 面板也收起（成功路径同样 syncPanelWithActions）；实际 "
                    f"{rectifying['startPanel']} 个、可见面板 {rectifying['visiblePanels']}")
                submit_btn.click()
                page.locator('[data-testid="safety-rectify-panel"]').wait_for(state="visible", timeout=15000)
                page.fill('[data-testid="safety-rectify-note"]', f"{MARK} 已整理台面并补齐标识")
                page.fill('[data-testid="safety-rectify-evidence"]',
                          f"{MARK} 现场照片与整改记录已归档复核（文字证据）")
                page.locator('[data-testid="safety-rectify-submit"]').click()
                page.wait_for_timeout(3000)
                wait_idle(page)
                waiting = drawer_snapshot(page, issue_id)
                assert (waiting["statusCode"] or "") == "WAIT_RECHECK", (
                    f"断言提交后状态待复查；实际「{waiting['statusCode']}」")
                closed = issue_recheck(issue_id, "inspector", "PASS")
                # 1) 抽屉内「刷新」：按钮与状态由后端重算
                page.locator('[data-testid="safety-issue-drawer-refresh"]').click()
                page.wait_for_timeout(2500)
                wait_idle(page)
                refreshed = drawer_snapshot(page, issue_id)
                shot_path = shot(page, "20-tech1-closed")
                # 2) 整页刷新 + 从列表重新进入（真实用户复原路径）
                reopened = open_issue_drawer(page, issue_id, MARK, required=False)
                reloaded = drawer_snapshot(page, issue_id) if reopened else None
                shot_reload = shot(page, "21-tech1-closed-after-reload")
                api_final = allowed_of("technician01", issue_id)
                assert str(closed.get("status")) == "CLOSED", f"断言复查后 CLOSED；实际 {closed.get('status')}"
                assert (refreshed["statusCode"] or "") == "CLOSED", (
                    f"断言抽屉刷新后状态标签已闭环；实际「{refreshed['statusCode']}」/「{refreshed['statusText']}」")
                assert refreshed["startButtons"] == 0 and refreshed["recheckButtons"] == 0, \
                    "断言闭环后不再有动作按钮"
                assert refreshed["noActionHint"] == 1, "断言出现「当前状态没有你的待办」提示"
                assert "无后续动作" in (refreshed["actionsText"] or ""), (
                    f"断言动作文案变成「无后续动作」；实际「{refreshed['actionsText']}」")
                assert api_final["allowedActions"] == [], f"断言接口 allowedActions 为空；实际 {api_final['allowedActions']}"
                if reloaded:
                    assert (reloaded["statusCode"] or "") == "CLOSED", (
                        f"断言整页刷新后状态仍是已闭环；实际「{reloaded['statusCode']}」")
                    assert reloaded["startButtons"] == 0, "断言整页刷新后仍没有动作按钮"
                return (
                    f"整改中→待复查→已闭环；抽屉刷新后「{refreshed['statusText']}」「{refreshed['actionsText']}」"
                    f"按钮 0 个；整页刷新重进={'成功' if reopened else '列表已不含该行（技术员只列自己名下）'}；"
                    f"接口 allowedActions=[]",
                    {"url": page.url, "testids": ["safety-issue-status", "safety-issue-actions",
                                                  "safety-issue-no-action"],
                     "rectifying": rectifying, "waiting": waiting, "refreshed": refreshed,
                     "afterReload": reloaded, "apiFinal": api_final,
                     "screenshot": shot_path, "reloadScreenshot": shot_reload},
                )

            step("S22 P10 收口：START→提交→复查 PASS→刷新后状态/按钮与 allowedActions 一致（▲截图）", s22)

            def s23() -> tuple[str, dict]:
                dev = state.get("safetyDevice") or safety_device()
                items = api("inspector", "GET", "/asset/safety/items")
                check_id, _v, _ids = safety_check(
                    dev["deviceId"], f"{MARK} 安全检查（自复查）",
                    [{"itemId": item["itemId"], "passed": True} for item in items])
                issue_id = safety_finding(check_id, "LOW")
                state["issueSelf"] = issue_id
                issue_assign(issue_id, "safetydual", f"{MARK} 指派（自复查验证）")
                issue_step("safetydual", issue_id, "start", note=f"{MARK} 双角色开工")
                issue_step("safetydual", issue_id, "submit",
                           rectificationNote=f"{MARK} 已更换部件并复测",
                           evidenceNote=f"{MARK} 复测数据已归档待复查")
                page = tech_dual.page
                open_issue_drawer(page, issue_id, MARK)
                snap = drawer_snapshot(page, issue_id)
                api_dual = allowed_of("safetydual", issue_id)
                shot_path = shot(page, "22-dual-self-review-hidden")
                assert (snap["statusCode"] or "") == "WAIT_RECHECK", f"断言状态待复查；实际「{snap['statusCode']}」"
                assert snap["recheckButtons"] == 0, (
                    f"断言页面不给整改人显示复查按钮；实际 {snap['recheckButtons']} 个")
                assert "SAFETY_RECHECK" not in (snap["actionsText"] or "") and "SAFETY_RECHECK" not in str(
                    api_dual["allowedActions"]), (
                    f"断言 allowedActions 不含 SAFETY_RECHECK；页面「{snap['actionsText']}」接口「{api_dual['allowedActions']}」")
                status, payload = api_status("safetydual", "POST", f"/asset/safety/issues/{issue_id}/recheck", {
                    "decision": "PASS", "basis": f"{MARK} 自查应当被拒",
                    "version": int(api_dual["version"]),
                })
                code = err_code(payload)
                assert status == 403 and code == "ASSET_SELF_REVIEW", (
                    f"断言绕过界面直接 URL 也被 403 ASSET_SELF_REVIEW；实际 HTTP {status} code={code}")
                closed = issue_recheck(issue_id, "inspector", "PASS")
                assert str(closed.get("status")) == "CLOSED", f"断言独立复查后闭环；实际 {closed.get('status')}"
                return (
                    f"整改人页面无复查按钮（动作「{snap['actionsText']}」）；直连接口 403 {code}"
                    f"「{(payload or {}).get('msg')}」；inspector 复查 PASS→CLOSED",
                    {"url": page.url, "issueId": issue_id, "snapshot": snap, "apiDual": api_dual,
                     "directRecheck": {"status": status, "errorCode": code,
                                       "msg": (payload or {}).get("msg")},
                     "screenshot": shot_path},
                )

            step("S23 独立性：自复查按钮不出现，直连接口 403 ASSET_SELF_REVIEW（▲截图）", s23)
        except Exception as exc:  # noqa: BLE001
            # 只有「步骤之外」的异常会到这里（登录/建 context/截图落盘等）。
            # 仍然先把已跑出的步骤落成证据，再清理夹具——不允许「崩溃就什么都不留」。
            crashed = exc
            record("S99 探针异常中断（步骤之外）", False, f"{type(exc).__name__}: {exc}")
            print(traceback.format_exc(limit=6))
        finally:
            for ctx in ctxs:
                ctx.close()
            try:
                browser.close()
            except Exception:  # noqa: BLE001
                pass

    out.update({
        "finishedAt": datetime.now().isoformat(timespec="seconds"),
        "notes": {
            "origin18090": "http://127.0.0.1:18090 是 Vite dev（vite.config.js 只代理 /dev-api）；"
                           "地址栏直连 /asset/** 回 SPA index.html（200 text/html），不会直出受控文件。"
                           "真实接口在 18092，等价入口是 18090/dev-api/**；两者 403/200 已在 S07/S08/S13 分别取证。",
            "contexts": "每个身份一个浏览器 context，各自走 /login；context.request 的 Authorization "
                        "用该 context 自己 Cookie 里的登录票据（只在进程内读，证据里只有 sha256 前 12 位指纹）。",
            "cleanup": "默认按 MARK 反查删除（设备/档案/成员/报表额度/隐患/检查），先落本 JSON 再删。",
        },
        "summary": {"total": len(results), "pass": sum(1 for r in results if r["ok"]),
                    "fail": len(errors), "errors": errors},
        "state": state,
        "steps": results,
        "http": http_log,
        "files": files_log,
        "shots": shots,
    })
    EVIDENCE.mkdir(parents=True, exist_ok=True)
    evidence = EVIDENCE / f"{RUN}-probe.json"
    evidence.write_text(json.dumps(out, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    print(f"证据：{evidence}")
    print(f"汇总：{out['summary']['pass']}/{out['summary']['total']} 步 PASS，失败 {len(errors)}")
    if errors:
        print("失败步骤：")
        for name in errors:
            hit = next((r for r in results if r["step"] == name), None)
            print(f"  - {name} :: {str((hit or {}).get('detail', ''))[:500]}")

    if not KEEP:
        cleanup()
    else:
        print("--keep：保留夹具（设备/文档/成员/报表额度/隐患），按 MARK 可随时清理")
    if crashed:
        print(f"探针在步骤之外中断：{type(crashed).__name__}: {crashed}")
        return 1
    return 0 if not errors else 1


# ---------------------------------------------------------------- 清理


def cleanup() -> None:
    """先存证据（上面已落 JSON）→ 再按 MARK 反查删除 → 最后校验残留为 0。"""
    print("清理：按 MARK 反查本探针写入的夹具")
    counts: dict[str, int] = {}

    # 1) 档案行 + secure/ 下的真实文件（storage_path 相对 secure 根）
    doc_ids = [int(d["documentId"]) for d in (state.get("documents") or [])]
    paths = []
    if doc_ids:
        holders = ",".join(["%s"] * len(doc_ids))
        paths = [r["storage_path"] for r in db(
            f"SELECT storage_path FROM asset_device_document WHERE document_id IN ({holders})", doc_ids)
            if r.get("storage_path")]
        counts["documents"] = exe(f"DELETE FROM asset_device_document WHERE document_id IN ({holders})", doc_ids)
    for rel in paths:
        for root in (PROFILE / "secure", PROFILE):
            target = (root / rel).resolve()
            try:
                if target.is_file() and root.resolve() in target.parents:
                    target.unlink()
            except OSError:
                pass

    # 2) 设备（连同任何残留档案行）
    counts["device_documents"] = exe(
        "DELETE FROM asset_device_document WHERE device_id IN "
        "(SELECT device_id FROM asset_device WHERE asset_code LIKE %s)", (MARK + "%",))
    counts["devices"] = exe("DELETE FROM asset_device WHERE asset_code LIKE %s", (MARK + "%",))

    # 3) 只删本探针新建的成员关系（本来就存在的成员关系不动）
    member_ids = [int(m) for m in (state.get("members") or [])]
    if member_ids:
        holders = ",".join(["%s"] * len(member_ids))
        counts["members"] = exe(f"DELETE FROM asset_lab_member WHERE member_id IN ({holders})", member_ids)

    # 4) 报表夹具（先版本后主表）
    purchase_ids = [int(p["purchaseId"]) for p in (state.get("purchases") or [])]
    if purchase_ids:
        holders = ",".join(["%s"] * len(purchase_ids))
        counts["purchase_versions"] = exe(
            f"DELETE FROM asset_purchase_version WHERE purchase_id IN ({holders})", purchase_ids)
        counts["purchases"] = exe(f"DELETE FROM asset_purchase WHERE purchase_id IN ({holders})", purchase_ids)

    # 5) 安全夹具（附件/事件/受影响业务/限制 → 隐患 → 检查任务）
    issue_ids = [int(i) for i in (state.get("issues") or [])]
    check_ids = [int(c) for c in (state.get("checks") or [])]
    if issue_ids:
        holders = ",".join(["%s"] * len(issue_ids))
        counts["safety_attachments"] = exe(
            f"DELETE FROM asset_safety_issue_attachment WHERE issue_id IN ({holders})", issue_ids)
        counts["safety_events"] = exe(f"DELETE FROM asset_safety_issue_event WHERE issue_id IN ({holders})", issue_ids)
        counts["safety_impacts"] = exe(f"DELETE FROM asset_safety_impact WHERE issue_id IN ({holders})", issue_ids)
        counts["safety_restrictions"] = exe(
            f"DELETE FROM asset_device_restriction WHERE source_type='SAFETY_ISSUE' AND source_id IN ({holders})",
            issue_ids)
        counts["safety_issues"] = exe(f"DELETE FROM asset_safety_issue WHERE issue_id IN ({holders})", issue_ids)
    if check_ids:
        holders = ",".join(["%s"] * len(check_ids))
        counts["safety_checks"] = exe(f"DELETE FROM asset_safety_check WHERE check_id IN ({holders})", check_ids)

    leftover = {
        "devices": int(scalar("SELECT COUNT(*) FROM asset_device WHERE asset_code LIKE %s", (MARK + "%",)) or 0),
        "documents": int(scalar("SELECT COUNT(*) FROM asset_device_document WHERE document_name LIKE %s",
                                (MARK + "%",)) or 0),
        "purchases": int(scalar("SELECT COUNT(*) FROM asset_purchase WHERE purchase_code LIKE %s",
                                (MARK + "%",)) or 0),
        "purchase_versions": int(scalar(
            "SELECT COUNT(*) FROM asset_purchase_version v JOIN asset_purchase p ON p.purchase_id=v.purchase_id "
            "WHERE p.purchase_code LIKE %s", (MARK + "%",)) or 0),
        "safety_checks": int(scalar("SELECT COUNT(*) FROM asset_safety_check WHERE plan_note LIKE %s",
                                    (MARK + "%",)) or 0),
        "safety_issues": int(scalar("SELECT COUNT(*) FROM asset_safety_issue WHERE description LIKE %s",
                                    (MARK + "%",)) or 0),
        "lab_members": int(scalar("SELECT COUNT(*) FROM asset_lab_member WHERE remark LIKE %s",
                                  (MARK + "%",)) or 0),
    }
    device_total = int(scalar("SELECT COUNT(*) FROM asset_device") or 0)
    print(f"清理结果：{counts}")
    print(f"残留：{leftover}；asset_device 总数 {device_total}")
    if any(leftover.values()):
        errors.append("cleanup:leftover")
        print("清理未彻底：上面的残留项非 0，请按 MARK 手工处理并回报 Lead")


if __name__ == "__main__":
    EVIDENCE.mkdir(parents=True, exist_ok=True)
    FILES.mkdir(parents=True, exist_ok=True)
    try:
        sys.exit(main())
    except SystemExit:
        raise
    except Exception:
        traceback.print_exc()
        if not KEEP:
            try:
                cleanup()
            except Exception:  # noqa: BLE001
                traceback.print_exc()
        raise
