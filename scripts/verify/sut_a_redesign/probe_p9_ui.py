# -*- coding: utf-8 -*-
"""P9 处置页面验收：SCRAP 实物退出闭环 / LOSS 盘亏 / LOSS 借出遗失 / 阶段负例。

与 Worker 证据分开：这里证明「页面 + allowedActions 驱动的按钮 + 真实点击 + 状态刷新」这条链路；
业务规则、并发与越权由 test_disposal.py 等 pytest 证明。

为什么每个身份一个 context：RuoYi 的 token 在 localStorage，同一 context 换账号会残留旧会话，
表现为「按钮还在、点下去 403」——这正是要排除的页面缺陷。

用法：
    .venv\\Scripts\\python.exe scripts/verify/sut_a_redesign/probe_p9_ui.py
    ... --keep      保留夹具（默认按标识清理）
"""

from __future__ import annotations

import json
import pathlib
import secrets
import sys
from datetime import date, datetime, timedelta

PF = pathlib.Path(r"D:\GP-WebAutoTest")
sys.path.insert(0, str(PF))

import pymysql  # noqa: E402
import requests  # noqa: E402
from playwright.sync_api import Page, sync_playwright  # noqa: E402

from scripts.verify.sut_a_redesign.client import SutClient  # noqa: E402

FRONT = "http://127.0.0.1:18090"
PLATFORM = "http://127.0.0.1:5100/api/v1"
RUN = "P9UI" + datetime.now().strftime("%H%M%S")
DATE_TAG = datetime.now().strftime("%Y%m%d")
MARK = f"AI_AUTO_TEST_AREDESIGN_P9UI{DATE_TAG}_{secrets.token_hex(2).upper()}"
EVIDENCE = PF / ".local" / "aredesign" / "evidence"
EVIDENCE.mkdir(parents=True, exist_ok=True)
KEEP = "--keep" in sys.argv

client = SutClient()
runtime = client.runtime
results: list[dict] = []
observations: list[dict] = []
errors: list[str] = []
state: dict[str, object] = {
    "devices": {},
    "disposals": {},
    "loans": {},
    "inventory": {},
    "identities": {},
}
shots: list[str] = []


class ProbeError(RuntimeError):
    """流程无法继续；已记录失败步骤。"""


# ---------------------------------------------------------------- 证据 / 记录


def record(name: str, ok: bool, detail: str = "", *, page: dict | None = None,
           api: dict | None = None, db: dict | None = None, shot_path: str | None = None,
           skip: bool = False) -> bool:
    status = "SKIP" if skip else ("PASS" if ok else "FAIL")
    item = {"step": name, "status": status, "ok": bool(ok), "detail": detail}
    if page is not None:
        item["page"] = page
    if api is not None:
        item["api"] = api
    if db is not None:
        item["db"] = db
    if shot_path:
        item["shot"] = shot_path
    results.append(item)
    print(("SKIP " if skip else ("PASS " if ok else "FAIL ")) + name + (f" | {detail}" if detail else ""))
    if not ok and not skip:
        errors.append(name)
    return ok


def must(name: str, ok: bool, detail: str = "", **kwargs) -> None:
    if not record(name, ok, detail, **kwargs):
        raise ProbeError(name)


def observe(name: str, detail: str, *, page: dict | None = None, api: dict | None = None,
            db: dict | None = None, shot_path: str | None = None) -> None:
    """非阻断观察：记录页面/接口/DB 证据，不影响退出码，单独进 evidence.observations。"""
    item = {"observation": name, "detail": detail}
    if page is not None:
        item["page"] = page
    if api is not None:
        item["api"] = api
    if db is not None:
        item["db"] = db
    if shot_path:
        item["shot"] = shot_path
    observations.append(item)
    print("OBS  " + name + (f" | {detail}" if detail else ""))


def shot(page: Page, name: str) -> str:
    path = EVIDENCE / f"p9ui-{RUN}-{name}.png"
    page.screenshot(path=str(path), full_page=False, animations="disabled")
    rel = str(path.relative_to(PF))
    shots.append(rel)
    return rel


def page_snapshot(page: Page, *testids: str) -> dict:
    data: dict[str, object] = {"url": page.url}
    for testid in testids:
        locator = page.locator(f'[data-testid="{testid}"]')
        try:
            if locator.count():
                first = locator.first
                data[testid] = {
                    "text": (first.inner_text() or "").strip()[:400],
                    "status": first.get_attribute("data-status"),
                }
        except Exception:  # noqa: BLE001
            continue
    return data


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


# ---------------------------------------------------------------- DB / API


def db(sql: str, params: tuple | list | None = None):
    cfg = runtime.db
    conn = pymysql.connect(host=cfg.host, port=cfg.port, user=cfg.user, password=cfg.password,
                           database=cfg.database, charset="utf8mb4", autocommit=True,
                           cursorclass=pymysql.cursors.DictCursor)
    try:
        with conn.cursor() as cur:
            cur.execute(sql, params or ())
            if cur.description:
                return list(cur.fetchall())
            return cur.rowcount
    finally:
        conn.close()


def scalar(sql: str, params: tuple | list | None = None):
    rows = db(sql, params)
    if not rows:
        return None
    return next(iter(rows[0].values()))


def api(alias: str, method: str, path: str, body=None, params=None):
    status, payload = client.api_as(alias, method, path, body, params=params)
    if status != 200 or not isinstance(payload, dict) or payload.get("code") != 200:
        raise AssertionError(f"{method} {path} 失败：HTTP {status} {str(payload)[:500]}")
    return payload.get("data")


def api_try(alias: str, method: str, path: str, body=None) -> dict:
    status, payload = client.api_as(alias, method, path, body)
    data = payload.get("data") if isinstance(payload, dict) else None
    return {
        "http": status,
        "code": payload.get("code") if isinstance(payload, dict) else None,
        "msg": payload.get("msg") if isinstance(payload, dict) else str(payload)[:200],
        "errorCode": (data or {}).get("errorCode") if isinstance(data, dict) else None,
    }


def uid(alias: str) -> int:
    return int(client.user_id(runtime.creds(alias)[0]))


def unwrap_rows(data) -> list[dict]:
    """兼容 AjaxResult(data=[...]) 与 RuoYi TableDataInfo(rows=[...], total=...)。"""
    if isinstance(data, list):
        return data
    if isinstance(data, dict):
        if isinstance(data.get("data"), list):
            return data["data"]
        for key in ("rows", "list", "items"):
            if isinstance(data.get(key), list):
                return data[key]
    return []


def list_rows(alias: str, path: str, params: dict | None = None) -> list[dict]:
    status, payload = client.api_as(alias, "GET", path, params=params)
    if status != 200 or not isinstance(payload, dict) or payload.get("code") != 200:
        raise AssertionError(f"GET {path} 失败：HTTP {status} {str(payload)[:300]}")
    return unwrap_rows(payload)


def disposal_row(disposal_id: int) -> dict:
    rows = db("SELECT * FROM asset_disposal WHERE disposal_id=%s", (disposal_id,))
    return rows[0] if rows else {}


def device_row(device_id: int) -> dict:
    rows = db("SELECT device_id,asset_code,device_name,lifecycle_status,service_status,custody_status,"
              "device_status,lab_id,department_id,keeper_user_id,open_scope,purchase_price "
              "FROM asset_device WHERE device_id=%s", (device_id,))
    return rows[0] if rows else {}


def detail_api(alias: str, disposal_id: int) -> dict:
    try:
        return api(alias, "GET", f"/asset/disposals/{disposal_id}")
    except Exception:  # noqa: BLE001
        return {}


def condensed_detail(alias: str, disposal_id: int) -> dict:
    data = detail_api(alias, disposal_id)
    if not data:
        return {}
    disposal = data.get("disposal") or {}
    handover = data.get("handover") or {}
    finance = data.get("financeRecord") or {}
    loan = data.get("loan") or {}
    pending = data.get("pendingLoss") or {}
    return {
        "status": disposal.get("status"),
        "mode": disposal.get("disposalMode"),
        "version": disposal.get("version"),
        "applicantUserId": disposal.get("applicantUserId"),
        "appraiserUserId": disposal.get("appraiserUserId"),
        "submittedByUserId": disposal.get("submittedByUserId"),
        "allowedActions": data.get("allowedActions"),
        "currentNode": (data.get("approval") or {}).get("currentNodeIndex"),
        "approvalStatus": (data.get("approval") or {}).get("status"),
        "handoverStatus": handover.get("handoverStatus"),
        "financeStatus": finance.get("status"),
        "loanStatus": loan.get("loanStatus"),
        "liabilityStatus": loan.get("liabilityStatus"),
        "pendingLossStatus": pending.get("status"),
    }


def db_evidence(disposal_id: int | None = None, device_id: int | None = None,
                loan_id: int | None = None) -> dict:
    out: dict[str, object] = {}
    if disposal_id:
        row = disposal_row(disposal_id)
        out["disposal"] = {k: row.get(k) for k in ("status", "disposal_mode", "version", "applicant_user_id",
                                                   "submitted_by_user_id", "appraiser_user_id",
                                                   "college_approved_by", "college_approved_at",
                                                   "school_approved_by", "school_approved_at",
                                                   "writeoff_amount", "writeoff_voucher", "reject_reason",
                                                   "cancel_reason")}
        out["disposal"]["disposalMode"] = row.get("disposal_mode")
    if device_id:
        out["device"] = device_row(device_id)
        out["activeOccupancy"] = db(
            "SELECT source_type, source_id, occupancy_status, release_seq FROM asset_device_occupancy "
            "WHERE device_id=%s AND occupancy_status='ACTIVE' AND release_seq=0", (device_id,))
        out["activeRestrictions"] = db(
            "SELECT restriction_code, source_type, source_id, released_at FROM asset_device_restriction "
            "WHERE device_id=%s AND active_marker=0 AND released_at IS NULL", (device_id,))
        out["handoverCount"] = scalar("SELECT COUNT(*) FROM asset_disposal_handover h "
                                      "JOIN asset_disposal d ON d.disposal_id=h.disposal_id "
                                      "WHERE d.device_id=%s", (device_id,))
    if loan_id:
        rows = db("SELECT loan_status, actual_return_time, liability_status, loss_disposal_id, version "
                  "FROM asset_loan WHERE loan_id=%s", (loan_id,))
        out["loan"] = rows[0] if rows else {}
        out["loanOccupancy"] = db(
            "SELECT source_type, source_id, occupancy_status, release_seq FROM asset_device_occupancy "
            "WHERE source_type='LOAN' AND source_id=%s ORDER BY occupancy_id", (loan_id,))
    return out


def availability(alias: str, device_id: int) -> dict:
    try:
        data = api(alias, "GET", f"/asset/availability/{device_id}", params={"kind": "LOAN"})
        return {"available": data.get("available"), "reason": data.get("reason"),
                "message": data.get("message"), "lifecycleStatus": data.get("lifecycleStatus"),
                "serviceStatus": data.get("serviceStatus")}
    except Exception as exc:  # noqa: BLE001
        return {"error": str(exc)[:300]}


# ---------------------------------------------------------------- 环境 / 登录


def env_free() -> bool:
    creds = json.loads((PF / ".local" / "credentials.json").read_text(encoding="utf-8"))["admin"]
    session = requests.Session()
    resp = session.post(f"{PLATFORM}/auth/login",
                        json={"username": creds["username"], "password": creds["password"]},
                        timeout=15)
    resp.raise_for_status()
    session.headers["Authorization"] = f"Bearer {resp.json()['data']['access_token']}"
    body = session.get(f"{PLATFORM}/environments", timeout=15).json()
    data = body.get("data")
    rows = data.get("items") if isinstance(data, dict) else data
    if not isinstance(rows, list):
        raise SystemExit(f"环境池返回结构不认识：{str(body)[:300]}")
    busy = [row for row in rows if (row.get("status") or "").upper() != "FREE"]
    if busy:
        print("环境池不空闲：", [(r.get("code"), r.get("status")) for r in busy])
    env_a = next((row for row in rows if row.get("code") == "env_a"), None)
    print("env_a:", (env_a or {}).get("status"), "db:", (env_a or {}).get("db_name"))
    return not busy


def dismiss_overlay(page: Page) -> None:
    """初始账号的安全提示弹窗会挡住页面：能关就关，关不掉不算失败。"""
    try:
        if page.locator(".el-overlay-message-box").count():
            page.locator(".el-message-box__btns button:has-text('取消')").first.click(timeout=3000)
            page.wait_for_timeout(200)
    except Exception:  # noqa: BLE001
        pass


def login(page: Page, alias: str) -> None:
    username, password = runtime.creds(alias)
    page.goto(f"{FRONT}/login", wait_until="domcontentloaded", timeout=30000)
    if "/index" in page.url:
        page.wait_for_timeout(800)
        dismiss_overlay(page)
        return
    # 必须等登录表单挂载：只查 count() 会在 Vue 尚未渲染时跳过 fill/click，
    # 随后 wait_for_url 一直停在 /login（首轮探针实测）。
    page.wait_for_selector("input[placeholder='账号']", timeout=30000)
    page.fill("input[placeholder='账号']", username)
    page.fill("input[placeholder='密码']", password)
    page.click("button:has-text('登 录')")
    page.wait_for_url("**/index", timeout=30000)
    page.wait_for_timeout(1200)
    dismiss_overlay(page)


# ---------------------------------------------------------------- 页面动作


def wait_loading(page: Page) -> None:
    """表格/详情 loading 遮罩会拦点击；只 wait_for_timeout 不够（HANDOVER §4）。"""
    for _ in range(60):
        mask = page.locator(".el-loading-mask")
        if mask.count() == 0 or not mask.first.is_visible():
            return
        page.wait_for_timeout(250)


def open_list(page: Page) -> None:
    page.goto(f"{FRONT}/asset/scrap", wait_until="domcontentloaded", timeout=30000)
    page.wait_for_selector('[data-testid="scrap-page"]', timeout=30000)
    page.wait_for_timeout(600)
    wait_loading(page)


def open_detail(page: Page, disposal_id: int) -> None:
    page.goto(f"{FRONT}/asset/disposal-detail/{disposal_id}", wait_until="domcontentloaded", timeout=30000)
    page.wait_for_selector('[data-testid="disposal-detail"]', timeout=30000)
    page.wait_for_selector('[data-testid="disposal-status-card"]', timeout=30000)
    page.wait_for_timeout(600)
    wait_loading(page)


def status_data(page: Page) -> str:
    locator = page.locator('[data-testid="disposal-status"]')
    if locator.count() == 0:
        return ""
    return locator.first.get_attribute("data-status") or ""


def wait_status(page: Page, expected: str, timeout_ms: int = 30000) -> str:
    for _ in range(max(1, timeout_ms // 400)):
        value = status_data(page)
        if value == expected:
            return value
        page.wait_for_timeout(400)
    return status_data(page)


def click_testid(page: Page, testid: str) -> None:
    locator = page.locator(f'[data-testid="{testid}"]').first
    locator.wait_for(state="visible", timeout=20000)
    locator.click()
    page.wait_for_timeout(300)


def pick_option(page: Page, testid: str, text: str) -> None:
    page.locator(f'[data-testid="{testid}"]').first.click()
    page.wait_for_timeout(350)
    item = page.locator(".el-select-dropdown__item:visible", has_text=text).first
    item.wait_for(state="visible", timeout=10000)
    item.click()
    page.wait_for_timeout(250)


def pick_remote(page: Page, testid: str, text: str) -> str:
    box = page.locator(f'[data-testid="{testid}"]').first
    box.click()
    page.wait_for_timeout(250)
    box.locator("input").first.fill(text)
    page.wait_for_timeout(1200)
    item = page.locator(".el-select-dropdown__item:visible", has_text=text).first
    item.wait_for(state="visible", timeout=15000)
    item.click()
    page.wait_for_timeout(400)
    return (box.inner_text() or "").strip()


def radio_testid(page: Page, group_testid: str, text: str) -> None:
    group = page.locator(f'[data-testid="{group_testid}"]').first
    group.wait_for(state="visible", timeout=15000)
    group.locator(f'.el-radio:has-text("{text}"), .el-radio-button:has-text("{text}")').first.click()
    page.wait_for_timeout(500)


def wait_dialog_closed(page: Page, form_testid: str, timeout_ms: int = 30000) -> bool:
    for _ in range(max(1, timeout_ms // 300)):
        if page.locator(f'[data-testid="{form_testid}"]').count() == 0:
            return True
        if not page.locator(f'[data-testid="{form_testid}"]').first.is_visible():
            return True
        page.wait_for_timeout(300)
    return False


def appraiser_label(device_id: int) -> str:
    rows = unwrap_rows(api("lab_manager01", "GET", "/asset/disposals/appraisers", params={"deviceId": device_id}))
    for row in rows:
        if int(row.get("userId") or 0) == uid("clerk101"):
            # 页面 normalizeUserOptions 的顺序是 name||nickName||userName||displayName；
            # 这里必须给页面真正渲染出来的那个标签，否则 SELECT 选项点不到。
            return str(row.get("userName") or row.get("nickName") or row.get("displayName")
                       or "ai_are_clerk101")
    return "ai_are_clerk101"


def find_disposal(device_id: int) -> dict:
    rows = list_rows("lab_manager01", "/asset/disposals",
                     {"deviceId": device_id, "pageNum": 1, "pageSize": 50})
    if not rows:
        return {}
    rows.sort(key=lambda r: int(r.get("disposalId") or 0), reverse=True)
    return rows[0]


def create_disposal_ui(page: Page, device: dict, mode: str, *, source_type: str | None = None,
                       source_code: str | None = None, reason: str | None = None) -> dict:
    """页面新建处置草稿；source_type=INVENTORY/LOAN 时选对应来源单。"""
    open_list(page)
    click_testid(page, "scrap-create")
    page.wait_for_selector('[data-testid="scrap-create-form"]', timeout=20000)
    if not state.get("attachmentChecked"):
        state["attachmentChecked"] = True
        uploads = page.locator('[data-testid="scrap-create-form"] input[type="file"]').count()
        record("处置附件入口位置：创建阶段不挂附件，附件按处置单在详情页归档", uploads == 0,
               f"新建对话框 file 控件={uploads}；处置附件在详情页「处置附件」卡片上传/下载，"
               "已由 probe_disposal_document_ui（11/11 PASS）页面验证",
               page=page_snapshot(page, "scrap-create-form"))
    pick_remote(page, "scrap-create-device", device["asset_code"])
    if mode == "LOSS":
        radio_testid(page, "scrap-create-mode", "LOSS")
    page.locator('[data-testid="scrap-create-reason"]').fill(
        reason or f"{MARK} 页面取证：{'实物报废' if mode == 'SCRAP' else '损失认定'} {device['asset_code']}")
    pick_option(page, "scrap-create-appraiser", appraiser_label(device["device_id"]))
    if mode == "LOSS" and source_type:
        radio_testid(page, "scrap-create-source-type",
                     "关联盘点盘亏" if source_type == "INVENTORY" else "关联在借借用")
        page.wait_for_timeout(900)
        page.wait_for_selector('[data-testid="scrap-create-source-id"]', timeout=15000)
        pick_option(page, "scrap-create-source-id", source_code)
    page.locator('[data-testid="scrap-create-note"]').fill(f"{MARK} 页面取证备注")
    click_testid(page, "scrap-create-submit")
    closed = wait_dialog_closed(page, "scrap-create-form")
    error = page.locator('[data-testid="scrap-create-error"]')
    if error.count() and error.first.is_visible():
        raise ProbeError("页面创建处置单失败：" + (error.first.inner_text() or ""))
    if not closed:
        raise ProbeError("创建处置单后弹窗未关闭")
    result_text = page.locator('[data-testid="scrap-result"]').first.inner_text() if \
        page.locator('[data-testid="scrap-result"]').count() else ""
    row = find_disposal(device["device_id"])
    if not row:
        raise ProbeError(f"页面创建后接口查不到设备 {device['device_id']} 的处置单：{result_text}")
    row["_resultText"] = result_text
    return row


def appraise_ui(page: Page, disposal_id: int, mode: str, basis: str, conclusion: str,
                liability: str | None = None) -> None:
    open_detail(page, disposal_id)
    must("详情出现「鉴定」按钮（allowedActions 含 DISPOSAL_APPRAISE）",
         page.locator('[data-testid="disposal-appraise"]').count() > 0,
         page_snapshot(page, "disposal-actions"),
         page=page_snapshot(page, "disposal-status", "disposal-actions"))
    click_testid(page, "disposal-appraise")
    page.wait_for_selector('[data-testid="disposal-appraise-form"]', timeout=15000)
    page.locator('[data-testid="disposal-appraise-basis"]').fill(basis)
    page.locator('[data-testid="disposal-appraise-conclusion"]').fill(conclusion)
    page.locator('[data-testid="disposal-appraise-residual"]').fill("0")
    if mode == "LOSS":
        page.wait_for_selector('[data-testid="disposal-appraise-liability"]', timeout=10000)
        page.locator('[data-testid="disposal-appraise-liability"]').fill(liability or basis)
    click_testid(page, "disposal-appraise-submit")
    wait_dialog_closed(page, "disposal-appraise-form")
    page.wait_for_timeout(900)
    # 鉴定保存后「鉴定」按钮仍可能保留（草稿阶段允许鉴定人修订），判据是依据已回显、
    # 「待鉴定」标记消失，而不是按钮消失。
    must("鉴定保存后页面显示鉴定依据、「待鉴定」标记消失",
         basis[:12] in (page.locator('[data-testid="disposal-appraisal-basis-text"]').inner_text() or "")
         and page.locator('[data-testid="disposal-appraisal-pending"]').count() == 0,
         page_snapshot(page, "disposal-appraisal-basis-text"),
         page=page_snapshot(page, "disposal-status", "disposal-appraisal-basis-text"))


def submit_ui(page: Page, disposal_id: int) -> None:
    open_detail(page, disposal_id)
    must("详情出现「提交审批」按钮", page.locator('[data-testid="disposal-submit"]').count() > 0,
         page_snapshot(page, "disposal-actions"))
    click_testid(page, "disposal-submit")
    value = wait_status(page, "IN_REVIEW")
    must("页面上提交后状态为审批中", value == "IN_REVIEW", value,
         page=page_snapshot(page, "disposal-status", "disposal-approval-summary"))


def decide_ui(page: Page, disposal_id: int, decision: str, expected_status: str, comment: str) -> None:
    open_detail(page, disposal_id)
    must("审批人详情出现审批操作栏", page.locator('[data-testid="disposal-decide-bar"]').count() > 0,
         page_snapshot(page, "disposal-actions"))
    page.locator('[data-testid="disposal-decide-comment"]').fill(comment)
    click_testid(page, "disposal-decide-approve" if decision == "APPROVE" else "disposal-decide-reject")
    value = wait_status(page, expected_status)
    must(f"页面审批 {'通过' if decision == 'APPROVE' else '驳回'}后状态为 {expected_status}",
         value == expected_status, value,
         page=page_snapshot(page, "disposal-status", "disposal-approval-summary"))


def handover_ui(page: Page, disposal_id: int) -> dict:
    open_detail(page, disposal_id)
    must("详情出现「实物交出」按钮", page.locator('[data-testid="disposal-handover"]').count() > 0,
         page_snapshot(page, "disposal-actions"))
    click_testid(page, "disposal-handover")
    page.wait_for_selector('[data-testid="disposal-handover-form"]', timeout=15000)
    page.locator('[data-testid="disposal-handover-receiver"]').fill(f"{MARK}-回收站")
    pick_option(page, "disposal-handover-method", "回收")
    page.locator('[data-testid="disposal-handover-contact"]').fill("010-00000000")
    page.locator('[data-testid="disposal-handover-quantity"]').fill("1")
    page.locator('[data-testid="disposal-handover-voucher"]').fill(f"{MARK}-HV-{disposal_id}")
    page.locator('[data-testid="disposal-handover-note"]').fill(f"{MARK} 页面上登记实物交出")
    click_testid(page, "disposal-handover-submit")
    closed = wait_dialog_closed(page, "disposal-handover-form")
    # 后端重启后首次请求可能更慢：弹窗关闭只代表写请求返回，详情还要重新拉取。
    # 必须等 loaded 的 status-card 回来再读接收人，否则会读到空字符串（本轮实测）。
    page.wait_for_selector('[data-testid="disposal-status-card"]', timeout=20000)
    wait_loading(page)
    receiver = ""
    for _ in range(30):
        if page.locator('[data-testid="disposal-handover-receiver-text"]').count():
            receiver = page.locator('[data-testid="disposal-handover-receiver-text"]').inner_text() or ""
        if receiver:
            break
        page.wait_for_timeout(300)
    dialog_error = ""
    if not closed:
        alert = page.locator(".el-dialog:visible .el-alert__title")
        if alert.count():
            dialog_error = (alert.first.inner_text() or "").strip()
    must("交出后页面出现接收人证据、状态仍为已批准",
         f"{MARK}-回收站" in receiver and status_data(page) == "APPROVED",
         f"receiver={receiver} closed={closed} dialogError={dialog_error}",
         page=page_snapshot(page, "disposal-status", "disposal-handover-receiver-text"))
    return {"receiver": receiver}


def confirm_exit_ui(page: Page, disposal_id: int) -> None:
    open_detail(page, disposal_id)
    must("独立确认人详情出现「独立确认退出」按钮",
         page.locator('[data-testid="disposal-confirm-exit"]').count() > 0,
         page_snapshot(page, "disposal-actions"))
    page.locator('[data-testid="disposal-confirm-exit-note"]').fill(f"{MARK} 独立确认：现场核对无误")
    click_testid(page, "disposal-confirm-exit")
    value = wait_status(page, "PHYSICAL_EXITED")
    must("页面独立确认后状态为实物已退出", value == "PHYSICAL_EXITED", value,
         page=page_snapshot(page, "disposal-status", "disposal-writeoff-required"))


def writeoff_ui(page: Page, disposal_id: int, amount: str, voucher: str) -> None:
    open_detail(page, disposal_id)
    must("财务详情出现「财务核销」按钮", page.locator('[data-testid="disposal-writeoff"]').count() > 0,
         page_snapshot(page, "disposal-actions"))
    click_testid(page, "disposal-writeoff")
    page.wait_for_selector('[data-testid="disposal-writeoff-form"]', timeout=15000)
    page.locator('[data-testid="disposal-writeoff-amount"]').fill(amount)
    page.locator('[data-testid="disposal-writeoff-voucher"]').fill(voucher)
    page.locator('[data-testid="disposal-writeoff-note"]').fill(f"{MARK} 财务核销说明")
    click_testid(page, "disposal-writeoff-submit")
    wait_dialog_closed(page, "disposal-writeoff-form")
    value = wait_status(page, "WRITTEN_OFF")
    must("页面核销后状态为已核销", value == "WRITTEN_OFF", value,
         page=page_snapshot(page, "disposal-status", "disposal-writeoff-amount-text"))


# ---------------------------------------------------------------- 夹具


def create_device(seq: int, note: str) -> dict:
    code = f"{MARK}_D{seq:02d}"
    data = api("schclerk", "POST", "/asset/device/legacy-intake", {
        "assetCode": code,
        "deviceName": f"{code} P9 页面取证设备",
        "categoryId": 1,
        "labId": 17,
        "departmentId": 103,
        "keeperUserId": uid("lab_manager01"),
        "location": f"AI-P9UI-{seq:02d}",
        "purchasePrice": 1000.00,
        "statusReason": "IN_STOCK",
        "sourceNote": f"{code} 页面取证历史卡片",
        "remark": f"{MARK} P9 页面取证夹具（{note}）",
    })
    device_id = int(data["deviceId"])
    row = device_row(device_id)
    if not row:
        raise ProbeError(f"夹具设备 {code} 未落库")
    return {"device_id": device_id, "asset_code": code, "seq": seq, "note": note}


def setup_pending_loss(device: dict) -> dict:
    """API 预置盘点差异 → PENDING_LOSS（页面路径过长，任务允许 API 预置）。"""
    device_id = device["device_id"]
    task_name = f"{MARK} P8 盘亏夹具 {device['asset_code']}"
    task = api("clerk101", "POST", "/asset/inventory/tasks", {
        "labId": 17, "taskName": task_name, "plannedDate": date.today().isoformat(),
        "remark": f"{MARK} P9 页面取证用盘点任务", "checkerUserId": uid("lab_manager01"),
        "verifierUserId": uid("schclerk"), "idempotencyKey": f"{MARK}-inv-{device_id}-task",
    })
    task_id = int(task["taskId"])
    version = int(scalar("SELECT version FROM asset_inventory_task WHERE task_id=%s", (task_id,)))
    api("clerk101", "POST", f"/asset/inventory/tasks/{task_id}/create-baseline",
        {"version": version, "idempotencyKey": f"{MARK}-inv-{device_id}-baseline"})
    item = db("SELECT item_id, version FROM asset_inventory_item WHERE task_id=%s AND device_id=%s",
              (task_id, device_id))[0]
    item_id = int(item["item_id"])
    api("lab_manager01", "POST", f"/asset/inventory/tasks/{task_id}/items/{item_id}/self-check",
        {"actualStatus": "MISSING", "note": f"{MARK} 自盘盘亏",
         "version": int(item["version"]), "idempotencyKey": f"{MARK}-inv-{device_id}-self"})
    item_version = int(scalar("SELECT version FROM asset_inventory_item WHERE item_id=%s", (item_id,)))
    verify = api("schclerk", "POST", f"/asset/inventory/tasks/{task_id}/items/{item_id}/verify-line",
                 {"decision": "DISCREPANCY", "note": f"{MARK} 独立复核提出盘亏",
                  "version": item_version, "idempotencyKey": f"{MARK}-inv-{device_id}-verify"})
    discrepancy_id = int(verify["discrepancyId"])
    disc = db("SELECT version FROM asset_inventory_discrepancy WHERE discrepancy_id=%s", (discrepancy_id,))[0]
    api("clerk101", "POST", f"/asset/inventory/discrepancies/{discrepancy_id}/submit",
        {"resolution": "LOSS_DISPOSAL", "basis": f"{MARK} 现场实测缺失",
         "note": f"{MARK} 提交盘亏差异", "version": int(disc["version"]),
         "idempotencyKey": f"{MARK}-inv-{device_id}-disc-submit"})
    disc = db("SELECT version FROM asset_inventory_discrepancy WHERE discrepancy_id=%s", (discrepancy_id,))[0]
    api("schappr", "POST", f"/asset/inventory/discrepancies/{discrepancy_id}/decide",
        {"decision": "APPROVE", "comment": f"{MARK} 校级同意盘亏认定",
         "version": int(disc["version"]), "idempotencyKey": f"{MARK}-inv-{device_id}-disc-decide"})
    disc = db("SELECT version FROM asset_inventory_discrepancy WHERE discrepancy_id=%s", (discrepancy_id,))[0]
    handling = api("clerk101", "POST", f"/asset/inventory/discrepancies/{discrepancy_id}/apply-handling",
                   {"resolution": "LOSS_DISPOSAL", "note": f"{MARK} 衔接损失认定",
                    "version": int(disc["version"]), "idempotencyKey": f"{MARK}-inv-{device_id}-handling"})
    loss = db("SELECT loss_id, loss_code, status, discrepancy_id FROM asset_inventory_pending_loss "
              "WHERE device_id=%s ORDER BY loss_id DESC LIMIT 1", (device_id,))[0]
    # 盘点任务取消：只解除盘点冻结，保留 INVENTORY_LOSS 待办（设备仍不可用）
    task_version = int(scalar("SELECT version FROM asset_inventory_task WHERE task_id=%s", (task_id,)))
    api("clerk101", "POST", f"/asset/inventory/tasks/{task_id}/cancel",
        {"reason": f"{MARK} 盘亏待办已形成，结束盘点任务", "version": task_version,
         "idempotencyKey": f"{MARK}-inv-{device_id}-cancel"})
    return {
        "task_id": task_id, "task_name": task_name, "discrepancy_id": discrepancy_id,
        "loss_id": int(loss["loss_id"]), "loss_code": loss["loss_code"],
        "handling_ref": handling.get("handlingRefType"),
    }


def setup_loan(device: dict) -> dict:
    device_id = device["device_id"]
    api("lab_manager01", "POST", f"/asset/availability/{device_id}/open-scope",
        {"openScope": "UNIVERSITY", "note": f"{MARK} 页面取证开放范围"})
    start = (datetime.now() + timedelta(hours=1)).strftime("%Y-%m-%d %H:%M:%S")
    end = (datetime.now() + timedelta(days=2)).strftime("%Y-%m-%d %H:%M:%S")
    loan = api("student01", "POST", "/asset/loans", {
        "deviceId": device_id, "purpose": f"{MARK} 借出后遗失页面取证",
        "borrowTime": start, "expectedReturnTime": end,
        "idempotencyKey": f"{MARK}-loan-{device_id}",
    })
    loan_id = int(loan["loanId"])
    version = int(scalar("SELECT version FROM asset_loan WHERE loan_id=%s", (loan_id,)))
    api("lab_manager01", "POST", f"/asset/loans/{loan_id}/approve",
        {"decision": "APPROVE", "comment": f"{MARK} 同意借用", "version": version,
         "idempotencyKey": f"{MARK}-loan-{device_id}-approve"})
    version = int(scalar("SELECT version FROM asset_loan WHERE loan_id=%s", (loan_id,)))
    api("lab_manager01", "POST", f"/asset/loans/{loan_id}/handover",
        {"recipientUserId": uid("student01"), "accessoryCheck": f"{MARK} 配件齐全",
         "conditionNote": f"{MARK} 外观正常", "version": version,
         "idempotencyKey": f"{MARK}-loan-{device_id}-handover"})
    version = int(scalar("SELECT version FROM asset_loan WHERE loan_id=%s", (loan_id,)))
    api("student01", "POST", f"/asset/loans/{loan_id}/receive",
        {"decision": "RECEIVE", "comment": f"{MARK} 借用人确认收到", "version": version,
         "idempotencyKey": f"{MARK}-loan-{device_id}-receive"})
    row = db("SELECT loan_code, loan_status FROM asset_loan WHERE loan_id=%s", (loan_id,))[0]
    return {"loan_id": loan_id, "loan_code": row["loan_code"], "loan_status": row["loan_status"]}


# ---------------------------------------------------------------- 主流程


def main() -> int:
    if not env_free():
        raise SystemExit("环境池有租约，停止页面取证（Worker 与探针不能同时写同一个库）")

    # 0) 身份能力（真实 /asset/context，不按角色猜）
    for alias in ("lab_manager01", "lab_manager02", "clerk101", "appr101", "schappr",
                  "schclerk", "finance", "student01", "admin"):
        data = api(alias, "GET", "/asset/context")
        state["identities"][alias] = {
            "userId": data.get("userId"),
            "roles": data.get("roles"),
            "labs": data.get("labs"),
            "colleges": data.get("colleges"),
            "disposalCapabilities": [c for c in (data.get("capabilities") or []) if str(c).startswith("DISPOSAL")],
        }
    must("读取 9 个身份的业务上下文与处置能力",
         all(state["identities"][a].get("userId") for a in state["identities"]),
         json.dumps(state["identities"], ensure_ascii=False, default=str)[:1200])

    # 1) 专用设备（唯一标识，绝不碰演示设备）
    devices = {
        "D01": create_device(1, "SCRAP 全链路"),
        "D02": create_device(2, "LOSS 盘亏"),
        "D03": create_device(3, "LOSS 借出遗失"),
        "D04": create_device(4, "草稿取消负例"),
        "D05": create_device(5, "学院驳回负例"),
    }
    state["devices"] = {k: {"device_id": v["device_id"], "asset_code": v["asset_code"]} for k, v in devices.items()}
    must("5 台专用设备建档（legacy-intake，LAB 17，保管人 lab_manager01）",
         all(device_row(v["device_id"]).get("keeper_user_id") == uid("lab_manager01") for v in devices.values()),
         json.dumps(state["devices"], ensure_ascii=False))

    # 2) LOSS 盘亏来源：盘点差异 -> PENDING_LOSS（API 预置；处置申请及其后全部页面）
    inv = setup_pending_loss(devices["D02"])
    state["inventory"] = inv
    loss_row = db("SELECT status FROM asset_inventory_pending_loss WHERE loss_id=%s", (inv["loss_id"],))[0]
    d02_row = device_row(devices["D02"]["device_id"])
    must("API 预置盘亏待办：PENDING_LOSS + 设备 STOPPED + INVENTORY_LOSS 保留（冻结已随任务取消释放）",
         loss_row["status"] == "PENDING_LOSS" and d02_row["service_status"] == "STOPPED"
         and not db("SELECT restriction_id FROM asset_device_restriction WHERE device_id=%s "
                    "AND restriction_code='INVENTORY_FROZEN' AND released_at IS NULL",
                    (devices["D02"]["device_id"],))
         and bool(db("SELECT restriction_id FROM asset_device_restriction WHERE device_id=%s "
                     "AND restriction_code='INVENTORY_LOSS' AND released_at IS NULL",
                     (devices["D02"]["device_id"],))),
         f"loss={inv['loss_code']} status={loss_row['status']} service={d02_row['service_status']}",
         db=db_evidence(device_id=devices["D02"]["device_id"]))

    # 3) LOSS 借出遗失来源：真实借用闭环（API 预置借用；报失与处置在页面）
    loan = setup_loan(devices["D03"])
    state["loans"]["D03"] = loan
    loan_row = db("SELECT loan_status, actual_return_time FROM asset_loan WHERE loan_id=%s",
                  (loan["loan_id"],))[0]
    must("API 预置在借借用：BORROWED + 实物占用 ACTIVE",
         loan_row["loan_status"] == "BORROWED"
         and bool(db("SELECT occupancy_id FROM asset_device_occupancy WHERE source_type='LOAN' "
                     "AND source_id=%s AND occupancy_status='ACTIVE' AND release_seq=0",
                     (loan["loan_id"],))),
         json.dumps({"loan": loan_row}, ensure_ascii=False, default=str),
         db=db_evidence(loan_id=loan["loan_id"]))

    # 4) 浏览器：逐身份独立 context
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)

        def fresh(alias: str) -> Page:
            context = browser.new_context(viewport={"width": 1440, "height": 900})
            page = context.new_page()
            page.set_default_timeout(20000)
            login(page, alias)
            return page

        # ---------------- A. SCRAP 全链路 ----------------
        d01 = devices["D01"]
        page = fresh("lab_manager01")
        try:
            open_list(page)
            must("处置列表页可打开（lab_manager01 / SCRAP 路线）",
                 page.locator('[data-testid="scrap-page"]').count() > 0,
                 page_snapshot(page, "scrap-result"))
            row = create_disposal_ui(page, d01, "SCRAP")
            state["disposals"]["D01"] = {"disposal_id": row["disposalId"], "disposal_code": row.get("disposalCode")}
            must("页面创建 SCRAP 草稿：DRAFT + 鉴定人 clerk101",
                 row.get("status") == "DRAFT" and int(row.get("appraiserUserId") or 0) == uid("clerk101"),
                 f"id={row['disposalId']} code={row.get('disposalCode')} status={row.get('status')}",
                 page=page_snapshot(page, "scrap-result"),
                 api=condensed_detail("lab_manager01", row["disposalId"]),
                 db=db_evidence(row["disposalId"], d01["device_id"]),
                 shot_path=shot(page, "01-scrap-create"))
            # 列表行定位（按单号过滤）
            page.locator('[data-testid="scrap-filter-code"]').fill(str(row.get("disposalCode") or ""))
            click_testid(page, "scrap-search")
            page.wait_for_timeout(900)
            row_locator = page.locator(f'[data-testid="scrap-row-{row["disposalId"]}"]')
            must("列表出现本单行，状态标签为草稿",
                 row_locator.count() > 0 and "DRAFT" == (row_locator.locator('[data-testid="scrap-status"]')
                                                         .first.get_attribute("data-status") or ""),
                 f"row={row_locator.count()}",
                 page=page_snapshot(page, "scrap-result"))
        finally:
            page.context.close()

        # 鉴定人（clerk101）：不是发起人，且有 DISPOSAL_APPRAISE + 学院范围
        page = fresh("clerk101")
        try:
            appraise_ui(page, row["disposalId"], "SCRAP",
                        f"{MARK} 技术鉴定依据：外观破损、无维修价值",
                        f"{MARK} 结论：建议实物报废")
            api_snapshot = condensed_detail("clerk101", row["disposalId"])
            db_row = disposal_row(row["disposalId"])
            must("鉴定落库：appraisal_at 非空 + 鉴定人是 clerk101 + 状态仍 DRAFT",
                 db_row.get("appraisal_at") is not None
                 and int(db_row.get("appraiser_user_id") or 0) == uid("clerk101")
                 and db_row.get("status") == "DRAFT",
                 json.dumps({k: db_row.get(k) for k in ("status", "appraisal_at", "appraiser_user_id")},
                            ensure_ascii=False, default=str),
                 page=page_snapshot(page, "disposal-status", "disposal-appraisal-basis-text"),
                 api=api_snapshot,
                 db=db_evidence(row["disposalId"], d01["device_id"]),
                 shot_path=shot(page, "02-scrap-appraised"))
        finally:
            page.context.close()

        # 非当前鉴定人：页面无鉴定按钮；直连接口 403
        page = fresh("lab_manager01")
        try:
            open_detail(page, row["disposalId"])
            no_button = page.locator('[data-testid="disposal-appraise"]').count() == 0
            must("非当前鉴定人（申请人）详情没有「鉴定」按钮", no_button,
                 page_snapshot(page, "disposal-actions"),
                 page=page_snapshot(page, "disposal-status", "disposal-actions"))
            version = int((detail_api("lab_manager01", row["disposalId"]).get("disposal") or {}).get("version"))
            denied = api_try("lab_manager01", "POST", f"/asset/disposals/{row['disposalId']}/appraise",
                             {"appraisalBasis": f"{MARK} 越权鉴定", "appraisalConclusion": "越权",
                              "version": version, "idempotencyKey": f"{MARK}-d01-wrong-appraise"})
            must("直连鉴定接口被拒（403 ASSET_DISPOSAL_ACTOR）",
                 denied["http"] == 403 and denied["errorCode"] == "ASSET_DISPOSAL_ACTOR",
                 json.dumps(denied, ensure_ascii=False), api=denied)
            shot(page, "03-scrap-wrong-appraiser")
        finally:
            page.context.close()

        # 提交（lab_manager01）→ 学院（appr101）→ 学校（schappr）
        page = fresh("lab_manager01")
        try:
            submit_ui(page, row["disposalId"])
            db_row = disposal_row(row["disposalId"])
            tasks = db("SELECT node_code,node_name,status FROM asset_approval_task WHERE instance_id=%s "
                       "ORDER BY node_index", (db_row.get("approval_instance_id"),))
            must("提交后生成学院→学校两级任务，submitted_by=lab_manager01",
                 [t["node_code"] for t in tasks] == ["COLLEGE", "SCHOOL"]
                 and int(db_row.get("submitted_by_user_id") or 0) == uid("lab_manager01"),
                 json.dumps({"status": db_row.get("status"), "tasks": tasks}, ensure_ascii=False, default=str),
                 page=page_snapshot(page, "disposal-status", "disposal-approval-summary"),
                 api=condensed_detail("lab_manager01", row["disposalId"]),
                 db=db_evidence(row["disposalId"], d01["device_id"]),
                 shot_path=shot(page, "04-scrap-submitted"))
        finally:
            page.context.close()

        page = fresh("appr101")
        try:
            decide_ui(page, row["disposalId"], "APPROVE", "IN_REVIEW", f"{MARK} 学院同意报废")
            db_row = disposal_row(row["disposalId"])
            summary = page.locator('[data-testid="disposal-approval-summary"]').inner_text()
            must("学院通过：college_approved_by=appr101，流程推进到学校节点",
                 int(db_row.get("college_approved_by") or 0) == uid("appr101")
                 and "节点 2/2" in summary,
                 f"college={db_row.get('college_approved_by')} summary={summary}",
                 page=page_snapshot(page, "disposal-status", "disposal-approval-summary"),
                 api=condensed_detail("appr101", row["disposalId"]),
                 db=db_evidence(row["disposalId"], d01["device_id"]),
                 shot_path=shot(page, "05-scrap-college-approved"))
        finally:
            page.context.close()

        page = fresh("schappr")
        try:
            decide_ui(page, row["disposalId"], "APPROVE", "APPROVED", f"{MARK} 学校同意报废")
            db_row = disposal_row(row["disposalId"])
            dev = device_row(d01["device_id"])
            avail = availability("lab_manager01", d01["device_id"])
            must("学校通过：APPROVED + 设备 DISPOSAL_PENDING + 可用性不可用（尚未 RETIRED）",
                 db_row.get("status") == "APPROVED"
                 and int(db_row.get("school_approved_by") or 0) == uid("schappr")
                 and dev.get("lifecycle_status") == "DISPOSAL_PENDING"
                 and dev.get("lifecycle_status") != "RETIRED"
                 and avail.get("available") is False,
                 json.dumps({"device": dev.get("lifecycle_status"), "available": avail.get("available")},
                            ensure_ascii=False, default=str),
                 page=page_snapshot(page, "disposal-status", "disposal-route-scrap"),
                 api={"detail": condensed_detail("schappr", row["disposalId"]), "availability": avail},
                 db=db_evidence(row["disposalId"], d01["device_id"]),
                 shot_path=shot(page, "06-scrap-school-approved"))
        finally:
            page.context.close()

        # 实物交出（lab_manager01）
        page = fresh("lab_manager01")
        try:
            handover_ui(page, row["disposalId"])
            detail = condensed_detail("lab_manager01", row["disposalId"])
            must("交出记录 PENDING + 单据仍 APPROVED",
                 detail.get("handoverStatus") == "PENDING" and detail.get("status") == "APPROVED",
                 json.dumps(detail, ensure_ascii=False),
                 api=detail,
                 db=db_evidence(row["disposalId"], d01["device_id"]),
                 shot_path=shot(page, "07-scrap-handover-pending"))
            # 已交出：不能普通撤销；交出人不能自己确认退出
            page.reload(wait_until="domcontentloaded")
            page.wait_for_selector('[data-testid="disposal-status-card"]', timeout=20000)
            page.wait_for_timeout(800)
            no_cancel = page.locator('[data-testid="disposal-cancel-request"]').count() == 0
            no_confirm = page.locator('[data-testid="disposal-confirm-exit"]').count() == 0
            must("已交出后页面不再提供「申请撤销」，交出人也不显示「独立确认退出」",
                 no_cancel and no_confirm,
                 f"cancel={no_cancel} confirm={no_confirm}",
                 page=page_snapshot(page, "disposal-actions"))
            version = int((detail_api("lab_manager01", row["disposalId"]).get("disposal") or {}).get("version"))
            cancel_denied = api_try("lab_manager01", "POST", f"/asset/disposals/{row['disposalId']}/cancel-request",
                                    {"reason": f"{MARK} 已交出仍申请撤销", "version": version,
                                     "idempotencyKey": f"{MARK}-d01-cancel-after-handover"})
            must("已交出直连撤销被拒（409 ASSET_DISPOSAL_HANDOVER）",
                 cancel_denied["http"] == 409 and cancel_denied["errorCode"] == "ASSET_DISPOSAL_HANDOVER",
                 json.dumps(cancel_denied, ensure_ascii=False), api=cancel_denied)
            confirm_denied = api_try("lab_manager01", "POST", f"/asset/disposals/{row['disposalId']}/confirm-exit",
                                     {"note": f"{MARK} 交出人自确认", "version": version,
                                      "idempotencyKey": f"{MARK}-d01-self-confirm"})
            must("交出人直连确认退出被拒（403 ASSET_DISPOSAL_ACTOR）",
                 confirm_denied["http"] == 403 and confirm_denied["errorCode"] == "ASSET_DISPOSAL_ACTOR",
                 json.dumps(confirm_denied, ensure_ascii=False), api=confirm_denied)
            shot(page, "08-scrap-handover-negatives")
        finally:
            page.context.close()

        # 独立确认退出（schclerk，交出人之外）
        page = fresh("schclerk")
        try:
            confirm_exit_ui(page, row["disposalId"])
            detail = condensed_detail("schclerk", row["disposalId"])
            dev = device_row(d01["device_id"])
            avail = availability("lab_manager01", d01["device_id"])
            must("独立确认：PHYSICAL_EXITED + handover CONFIRMED + 设备仍 DISPOSAL_PENDING（未核销不能 RETIRED）",
                 detail.get("status") == "PHYSICAL_EXITED" and detail.get("handoverStatus") == "CONFIRMED"
                 and dev.get("lifecycle_status") == "DISPOSAL_PENDING"
                 and avail.get("available") is False,
                 json.dumps({"device": dev.get("lifecycle_status"), "available": avail.get("available")},
                            ensure_ascii=False, default=str),
                 api={"detail": detail, "availability": avail},
                 db=db_evidence(row["disposalId"], d01["device_id"]),
                 shot_path=shot(page, "09-scrap-physical-exited"))
        finally:
            page.context.close()

        # 财务核销（finance）
        page = fresh("finance")
        try:
            writeoff_ui(page, row["disposalId"], "1000", f"{MARK}-FIN-D01")
            detail = condensed_detail("finance", row["disposalId"])
            dev = device_row(d01["device_id"])
            avail = availability("lab_manager01", d01["device_id"])
            finance = db("SELECT status, amount, external_ref FROM asset_finance_record WHERE disposal_id=%s",
                         (row["disposalId"],))
            must("核销终态：WRITTEN_OFF + 设备 RETIRED/SCRAPPED/STOPPED + 核销记录 CONFIRMED + 不可用",
                 detail.get("status") == "WRITTEN_OFF" and dev.get("lifecycle_status") == "RETIRED"
                 and dev.get("device_status") == "SCRAPPED" and dev.get("service_status") == "STOPPED"
                 and finance and finance[0]["status"] == "CONFIRMED"
                 and avail.get("available") is False,
                 json.dumps({"device": dev, "finance": finance}, ensure_ascii=False, default=str),
                 page=page_snapshot(page, "disposal-status", "disposal-writeoff-amount-text"),
                 api={"detail": detail, "availability": avail},
                 db=db_evidence(row["disposalId"], d01["device_id"]),
                 shot_path=shot(page, "10-scrap-written-off"))
        finally:
            page.context.close()

        # ---------------- B. LOSS（盘亏来源） ----------------
        d02 = devices["D02"]
        page = fresh("lab_manager01")
        try:
            loss_row = create_disposal_ui(page, d02, "LOSS", source_type="INVENTORY",
                                          source_code=inv["loss_code"], reason=f"{MARK} 盘点盘亏损失认定")
            state["disposals"]["D02"] = {"disposal_id": loss_row["disposalId"],
                                         "disposal_code": loss_row.get("disposalCode")}
            must("页面创建 LOSS（盘亏来源）：DRAFT + sourceType=INVENTORY + sourceId=盘亏待办",
                 loss_row.get("status") == "DRAFT" and loss_row.get("sourceType") == "INVENTORY"
                 and int(loss_row.get("sourceId") or 0) == inv["loss_id"],
                 f"id={loss_row['disposalId']} code={loss_row.get('disposalCode')}",
                 page=page_snapshot(page, "scrap-result"),
                 api=condensed_detail("lab_manager01", loss_row["disposalId"]),
                 db=db_evidence(loss_row["disposalId"], d02["device_id"]),
                 shot_path=shot(page, "11-loss-inventory-create"))
        finally:
            page.context.close()

        page = fresh("clerk101")
        try:
            appraise_ui(page, loss_row["disposalId"], "LOSS",
                        f"{MARK} 盘亏鉴定：现场无实物、账实不符",
                        f"{MARK} 结论：按盘亏损失认定",
                        liability=f"{MARK} 责任认定：保管人已尽盘点报告义务，待学校认定")
            must("LOSS 鉴定落库（含责任依据）",
                 (disposal_row(loss_row["disposalId"]).get("liability_basis") or "") != "",
                 str(disposal_row(loss_row["disposalId"]).get("liability_basis"))[:120],
                 page=page_snapshot(page, "disposal-liability-basis"),
                 api=condensed_detail("clerk101", loss_row["disposalId"]),
                 shot_path=shot(page, "12-loss-inventory-appraised"))
        finally:
            page.context.close()

        page = fresh("lab_manager01")
        try:
            submit_ui(page, loss_row["disposalId"])
            must("LOSS 提交后 IN_REVIEW（无实物交出节点，路线 5 步）",
                 page.locator('[data-testid="disposal-route-loss"]').count() > 0,
                 page_snapshot(page, "disposal-status", "disposal-route-loss"),
                 api=condensed_detail("lab_manager01", loss_row["disposalId"]))
        finally:
            page.context.close()

        page = fresh("appr101")
        try:
            decide_ui(page, loss_row["disposalId"], "APPROVE", "IN_REVIEW", f"{MARK} 学院同意盘亏损失认定")
        finally:
            page.context.close()

        page = fresh("schappr")
        try:
            decide_ui(page, loss_row["disposalId"], "APPROVE", "LOSS_CONFIRMED", f"{MARK} 学校损失认定通过")
            dev = device_row(d02["device_id"])
            loss_db = db("SELECT status, disposal_id FROM asset_inventory_pending_loss WHERE loss_id=%s",
                         (inv["loss_id"],))[0]
            avail = availability("lab_manager01", d02["device_id"])
            must("LOSS_CONFIRMED：盘亏待办同为 LOSS_CONFIRMED、无 handover、设备不可用且未 RETIRED",
                 dev.get("lifecycle_status") == "DISPOSAL_PENDING" and dev.get("service_status") == "STOPPED"
                 and loss_db["status"] == "LOSS_CONFIRMED"
                 and int(loss_db["disposal_id"] or 0) == loss_row["disposalId"]
                 and int(scalar("SELECT COUNT(*) FROM asset_disposal_handover WHERE disposal_id=%s",
                                (loss_row["disposalId"],)) or 0) == 0
                 and avail.get("available") is False,
                 json.dumps({"device": dev, "loss": loss_db}, ensure_ascii=False, default=str),
                 page=page_snapshot(page, "disposal-status", "disposal-loss-no-handover"),
                 api={"detail": condensed_detail("schappr", loss_row["disposalId"]), "availability": avail},
                 db=db_evidence(loss_row["disposalId"], d02["device_id"]),
                 shot_path=shot(page, "13-loss-inventory-confirmed"))
        finally:
            page.context.close()

        page = fresh("finance")
        try:
            writeoff_ui(page, loss_row["disposalId"], "1000", f"{MARK}-FIN-D02")
            dev = device_row(d02["device_id"])
            loss_db = db("SELECT status FROM asset_inventory_pending_loss WHERE loss_id=%s", (inv["loss_id"],))[0]
            disc = db("SELECT status FROM asset_inventory_discrepancy WHERE discrepancy_id=%s",
                      (inv["discrepancy_id"],))[0]
            loss_restriction = db("SELECT released_at FROM asset_device_restriction WHERE device_id=%s "
                                  "AND restriction_code='INVENTORY_LOSS' AND source_id=%s",
                                  (d02["device_id"], inv["loss_id"]))
            must("盘亏核销回填：待办 WRITTEN_OFF、差异 RESOLVED、INVENTORY_LOSS 释放、设备 RETIRED",
                 dev.get("lifecycle_status") == "RETIRED" and loss_db["status"] == "WRITTEN_OFF"
                 and disc["status"] == "RESOLVED"
                 and loss_restriction and loss_restriction[0]["released_at"] is not None,
                 json.dumps({"device": dev.get("lifecycle_status"), "loss": loss_db, "disc": disc,
                             "restriction": loss_restriction}, ensure_ascii=False, default=str),
                 page=page_snapshot(page, "disposal-status", "disposal-pending-loss"),
                 api=condensed_detail("finance", loss_row["disposalId"]),
                 db=db_evidence(loss_row["disposalId"], d02["device_id"]),
                 shot_path=shot(page, "14-loss-inventory-written-off"))
        finally:
            page.context.close()

        # ---------------- C. LOSS（借出遗失） ----------------
        d03 = devices["D03"]
        loan = state["loans"]["D03"]
        page = fresh("student01")
        try:
            page.goto(f"{FRONT}/asset/loan-detail/{loan['loan_id']}", wait_until="domcontentloaded", timeout=30000)
            page.wait_for_selector('[data-testid="loan-detail-page"]', timeout=30000)
            page.wait_for_timeout(1200)
            action_text = page.locator('[data-testid="loan-detail-actions"]').inner_text() \
                if page.locator('[data-testid="loan-detail-actions"]').count() else ""
            loss_entry = page.locator('[data-testid="loan-detail-loss-report"]:visible').count()
            loan_actions = (api("student01", "GET", f"/asset/loans/{loan['loan_id']}").get("allowedActions") or [])
            record("借用人页面有「设备报失」入口（只上报，不认定不核销）", loss_entry > 0
                   and "REPORT_LOSS" in loan_actions,
                   f"按钮={loss_entry} allowedActions={loan_actions}；按钮=进入异常上报表单，"
                   "LOSS 认定与核销仍由处置流程的有权人员完成",
                   page=page_snapshot(page, "loan-detail-status", "loan-detail-actions"),
                   shot_path=shot(page, "15-loan-borrower-loss-entry"))
        finally:
            page.context.close()

        page = fresh("lab_manager01")
        try:
            loss_loan = create_disposal_ui(page, d03, "LOSS", source_type="LOAN",
                                           source_code=loan["loan_code"],
                                           reason=f"{MARK} 借出后遗失损失认定")
            state["disposals"]["D03"] = {"disposal_id": loss_loan["disposalId"],
                                         "disposal_code": loss_loan.get("disposalCode")}
            must("页面创建 LOSS（借出遗失来源）：DRAFT + sourceType=LOAN + sourceId=借用单",
                 loss_loan.get("status") == "DRAFT" and loss_loan.get("sourceType") == "LOAN"
                 and int(loss_loan.get("sourceId") or 0) == loan["loan_id"],
                 f"id={loss_loan['disposalId']} code={loss_loan.get('disposalCode')}",
                 page=page_snapshot(page, "scrap-result"),
                 api=condensed_detail("lab_manager01", loss_loan["disposalId"]),
                 db=db_evidence(loss_loan["disposalId"], d03["device_id"], loan["loan_id"]),
                 shot_path=shot(page, "16-loss-loan-create"))
        finally:
            page.context.close()

        page = fresh("clerk101")
        try:
            appraise_ui(page, loss_loan["disposalId"], "LOSS",
                        f"{MARK} 借出遗失鉴定：借用人报告遗失、实物无法收回",
                        f"{MARK} 结论：按借出遗失损失认定",
                        liability=f"{MARK} 责任认定：借用人保管责任，追偿中")
        finally:
            page.context.close()

        page = fresh("lab_manager01")
        try:
            submit_ui(page, loss_loan["disposalId"])
        finally:
            page.context.close()

        page = fresh("appr101")
        try:
            decide_ui(page, loss_loan["disposalId"], "APPROVE", "IN_REVIEW", f"{MARK} 学院同意遗失损失认定")
        finally:
            page.context.close()

        page = fresh("schappr")
        try:
            decide_ui(page, loss_loan["disposalId"], "APPROVE", "LOSS_CONFIRMED", f"{MARK} 学校损失认定通过")
            loan_db = db("SELECT loan_status, actual_return_time, liability_status, loss_disposal_id "
                         "FROM asset_loan WHERE loan_id=%s", (loan["loan_id"],))[0]
            occ = db("SELECT occupancy_status, release_seq FROM asset_device_occupancy "
                     "WHERE source_type='LOAN' AND source_id=%s", (loan["loan_id"],))
            dev = device_row(d03["device_id"])
            must("校级批准同一事务 CLOSED_LOSS：actual_return_time 为空、占用释放、赔偿 OPEN、设备待核销",
                 loan_db["loan_status"] == "CLOSED_LOSS" and loan_db["actual_return_time"] is None
                 and loan_db["liability_status"] == "OPEN"
                 and int(loan_db["loss_disposal_id"] or 0) == loss_loan["disposalId"]
                 and all(o["occupancy_status"] != "ACTIVE" or int(o["release_seq"] or 0) > 0 for o in occ)
                 and dev.get("lifecycle_status") == "DISPOSAL_PENDING",
                 json.dumps({"loan": loan_db, "occupancy": occ, "device": dev.get("lifecycle_status")},
                            ensure_ascii=False, default=str),
                 page=page_snapshot(page, "disposal-status", "disposal-loan-liability"),
                 api=condensed_detail("schappr", loss_loan["disposalId"]),
                 db=db_evidence(loss_loan["disposalId"], d03["device_id"], loan["loan_id"]),
                 shot_path=shot(page, "17-loss-loan-confirmed"))
        finally:
            page.context.close()

        page = fresh("finance")
        try:
            writeoff_ui(page, loss_loan["disposalId"], "1000", f"{MARK}-FIN-D03")
            loan_db = db("SELECT loan_status, actual_return_time, liability_status, loss_disposal_id "
                         "FROM asset_loan WHERE loan_id=%s", (loan["loan_id"],))[0]
            must("核销后责任仍 OPEN、可继续追偿；借用保持 CLOSED_LOSS",
                 loan_db["loan_status"] == "CLOSED_LOSS" and loan_db["liability_status"] == "OPEN"
                 and loan_db["actual_return_time"] is None,
                 json.dumps(loan_db, ensure_ascii=False, default=str),
                 db=db_evidence(loss_loan["disposalId"], d03["device_id"], loan["loan_id"]),
                 shot_path=shot(page, "18-loss-loan-written-off"))
        finally:
            page.context.close()

        page = fresh("student01")
        try:
            page.goto(f"{FRONT}/asset/loan-detail/{loan['loan_id']}", wait_until="domcontentloaded", timeout=30000)
            page.wait_for_selector('[data-testid="loan-detail-page"]', timeout=30000)
            page.wait_for_timeout(1200)
            status_tag = page.locator('[data-testid="loan-detail-status"]').first
            liability_text = page.locator('[data-testid="loan-liability-status"]').inner_text() \
                if page.locator('[data-testid="loan-liability-status"]').count() else ""
            link = page.locator('[data-testid="loan-loss-disposal"]')
            must("借用人页面可见 CLOSED_LOSS + 赔偿责任 OPEN + 关联损失单",
                 (status_tag.get_attribute("data-status") == "CLOSED_LOSS")
                 and "追偿" in liability_text
                 and str(loss_loan.get("disposalCode") or "") in (link.inner_text() or ""),
                 f"status={status_tag.get_attribute('data-status')} liability={liability_text}",
                 page=page_snapshot(page, "loan-detail-status", "loan-liability-status", "loan-loss-disposal"),
                 shot_path=shot(page, "19-loan-borrower-closed-loss"))
            # 借用人点损失单链接：后端 canRead 允许借用人读处置单，但学生角色没有
            # asset:disposal:query 菜单/路由，前端深链会被路由守卫拦。
            before_url = page.url
            try:
                link.locator(".el-link").first.click(timeout=5000)
                page.wait_for_timeout(1800)
            except Exception as exc:  # noqa: BLE001
                observe("借用人点击损失单链接失败", f"click error: {exc}",
                        page=page_snapshot(page, "loan-loss-disposal"),
                        api=condensed_detail("student01", loss_loan["disposalId"]))
            else:
                if "/asset/disposal-detail/" in page.url:
                    record("借用人点击损失单链接进入处置详情", True, page.url,
                           page=page_snapshot(page, "disposal-code-text"),
                           api=condensed_detail("student01", loss_loan["disposalId"]))
                else:
                    observe("借用人可见损失单链接，但学生角色前端路由未注册处置详情",
                            f"点击后 URL: {before_url} -> {page.url}；后端对象级读取允许借用人，"
                            "页面链接对学生不可达。",
                            page=page_snapshot(page, "loan-loss-disposal"),
                            api=condensed_detail("student01", loss_loan["disposalId"]),
                            shot_path=shot(page, "19b-loan-borrower-loss-link-blocked"))
        finally:
            page.context.close()

        # ---------------- D. 负例：越范围 / 阶段取消 / 驳回 ----------------
        page = fresh("lab_manager02")
        try:
            page.goto(f"{FRONT}/asset/disposal-detail/{row['disposalId']}", wait_until="domcontentloaded",
                      timeout=30000)
            page.wait_for_timeout(2500)
            blocked_page = (page.locator('[data-testid="disposal-status-card"]').count() == 0
                            and (page.locator('[data-testid="disposal-detail-empty"]').count() > 0
                                 or page.locator('[data-testid="disposal-detail-error"]').count() > 0))
            denied = api_try("lab_manager02", "GET", f"/asset/disposals/{row['disposalId']}")
            must("越范围账号打开详情被拒（页面空态/错误 + 接口 404 ASSET_NOT_FOUND）",
                 blocked_page and denied["http"] == 404 and denied["errorCode"] == "ASSET_NOT_FOUND",
                 json.dumps(denied, ensure_ascii=False),
                 page=page_snapshot(page, "disposal-detail-empty", "disposal-detail-error"),
                 api=denied, shot_path=shot(page, "20-out-of-scope-detail"))
            open_list(page)
            page.locator('[data-testid="scrap-filter-code"]').fill(str(row.get("disposalCode") or ""))
            click_testid(page, "scrap-search")
            page.wait_for_timeout(1000)
            rows = page.locator('[data-testid="scrap-table"] tbody tr.el-table__row').count()
            listed = list_rows("lab_manager02", "/asset/disposals",
                               {"disposalCode": row.get("disposalCode"), "pageNum": 1, "pageSize": 20})
            must("越范围账号列表查不到本单（页面 0 行 + 接口 0 条）", rows == 0 and len(listed) == 0,
                 f"pageRows={rows} apiRows={len(listed)}",
                 page=page_snapshot(page, "scrap-result"))
        finally:
            page.context.close()

        # D04 草稿取消
        d04 = devices["D04"]
        page = fresh("lab_manager01")
        try:
            cancel_row = create_disposal_ui(page, d04, "SCRAP", reason=f"{MARK} 草稿取消负例")
            open_detail(page, cancel_row["disposalId"])
            # 阶段负例：DRAFT 只能「修改/取消草稿」。服务层要求：
            #   submit 需先完成鉴定（appraisalAt）；cancel-request 需 APPROVED。
            # allowedActions 若在 DRAFT 给出这两个令牌，页面就会渲染必然 409 的按钮。
            has_cancel_request = page.locator('[data-testid="disposal-cancel-request"]').count() > 0
            has_submit = page.locator('[data-testid="disposal-submit"]').count() > 0
            version = int((detail_api("lab_manager01", cancel_row["disposalId"]).get("disposal") or {}).get("version"))
            cancel_denied = api_try("lab_manager01", "POST",
                                    f"/asset/disposals/{cancel_row['disposalId']}/cancel-request",
                                    {"reason": f"{MARK} 草稿阶段申请撤销", "version": version,
                                     "idempotencyKey": f"{MARK}-d04-cancel-request-draft"})
            submit_denied = api_try("lab_manager01", "POST",
                                    f"/asset/disposals/{cancel_row['disposalId']}/submit",
                                    {"comment": f"{MARK} 未鉴定直接提交", "version": version,
                                     "idempotencyKey": f"{MARK}-d04-submit-unappraised"})
            if has_cancel_request:
                click_testid(page, "disposal-cancel-request")
                page.wait_for_timeout(1200)
                cancel_text = page.locator('[data-testid="disposal-result"]').inner_text() \
                    if page.locator('[data-testid="disposal-result"]').count() else ""
            else:
                cancel_text = ""
            if has_submit:
                click_testid(page, "disposal-submit")
                page.wait_for_timeout(1200)
                submit_text = page.locator('[data-testid="disposal-result"]').inner_text() \
                    if page.locator('[data-testid="disposal-result"]').count() else ""
            else:
                submit_text = ""
            if has_cancel_request or has_submit:
                detail = {
                    "account": "lab_manager01",
                    "path": f"/asset/disposal-detail/{cancel_row['disposalId']}",
                    "operation": "DRAFT 阶段点击「申请撤销」/「提交审批」",
                    "expected": "DRAFT 不出现「申请撤销」（需 APPROVED）、不出现「提交审批」（需先鉴定）",
                    "actual": (f"申请撤销可见={has_cancel_request}，接口 {cancel_denied['http']} "
                               f"{cancel_denied['errorCode']}，页面：{cancel_text}；"
                               f"提交审批可见={has_submit}，接口 {submit_denied['http']} "
                               f"{submit_denied['errorCode']}，页面：{submit_text}"),
                }
                record("DRAFT 阶段 allowedActions 给出不可执行动作（申请撤销/提交审批）", False,
                       json.dumps(detail, ensure_ascii=False),
                       page=page_snapshot(page, "disposal-status", "disposal-actions", "disposal-result"),
                       api={"cancelRequest": cancel_denied, "submit": submit_denied},
                       db=db_evidence(cancel_row["disposalId"], d04["device_id"]),
                       shot_path=shot(page, "20b-draft-dead-actions"))
                observe("DRAFT 阶段出现必然 409 的「申请撤销」和「提交审批」按钮",
                        "allowedActions 在 DRAFT 返回 DISPOSAL_CANCEL_REQUEST 和 DISPOSAL_SUBMIT；"
                        "服务层 cancelRequest 要求 APPROVED、submit 要求先鉴定，两个按钮点击都必然 409。",
                        page=page_snapshot(page, "disposal-status", "disposal-actions", "disposal-result"),
                        api={"cancelRequest": cancel_denied, "submit": submit_denied},
                        db=db_evidence(cancel_row["disposalId"], d04["device_id"]),
                        shot_path=f".local\\aredesign\\evidence\\p9ui-{RUN}-20b-draft-dead-actions.png")
            else:
                ok = (not has_cancel_request and not has_submit
                      and cancel_denied["http"] == 409 and submit_denied["http"] == 409)
                page_evidence = page_snapshot(page, "disposal-status", "disposal-actions",
                                              "disposal-cancel-bar")
                page_evidence["buttons"] = {"cancelRequest": has_cancel_request, "submit": has_submit}
                record("DRAFT 阶段不出现不可执行动作，且直连仍被 409 拒绝", ok,
                       json.dumps({"cancelRequest": cancel_denied, "submit": submit_denied},
                                  ensure_ascii=False),
                       page=page_evidence,
                       api={"cancelRequest": cancel_denied, "submit": submit_denied},
                       db=db_evidence(cancel_row["disposalId"], d04["device_id"]),
                       shot_path=shot(page, "20b-draft-no-dead-actions"))
            page.locator('[data-testid="disposal-cancel-reason"]').fill(f"{MARK} 页面取消草稿")
            click_testid(page, "disposal-cancel")
            value = wait_status(page, "CANCELLED")
            must("草稿取消：页面 CANCELLED + 取消提示 + 设备仍 REGISTERED",
                 value == "CANCELLED"
                 and page.locator('[data-testid="disposal-cancelled-hint"]').count() > 0
                 and device_row(d04["device_id"]).get("lifecycle_status") == "REGISTERED",
                 value,
                 page=page_snapshot(page, "disposal-status", "disposal-cancelled-hint"),
                 db=db_evidence(cancel_row["disposalId"], d04["device_id"]),
                 shot_path=shot(page, "21-draft-cancelled"))
            steps_text = page.locator('[data-testid="disposal-steps"]').inner_text() \
                if page.locator('[data-testid="disposal-steps"]').count() else ""
            if "进行中" in steps_text:
                observe("已取消单据的路线进度仍显示某一步「进行中」",
                        "状态卡=已取消、当前责任人=流程已结束、allowedActions=[]，但步骤条仍把「鉴定」标成"
                        "「进行中」；期望终止态不出现进行中文案。",
                        page=page_snapshot(page, "disposal-status", "disposal-steps", "disposal-actions"),
                        api=condensed_detail("lab_manager01", cancel_row["disposalId"]),
                        db=db_evidence(cancel_row["disposalId"], d04["device_id"]),
                        shot_path=f".local\\aredesign\\evidence\\p9ui-{RUN}-21-draft-cancelled.png")
            version = int((detail_api("lab_manager01", cancel_row["disposalId"]).get("disposal") or {}).get("version"))
            denied = api_try("lab_manager01", "POST", f"/asset/disposals/{cancel_row['disposalId']}/submit",
                             {"comment": f"{MARK} 已取消再提交", "version": version,
                              "idempotencyKey": f"{MARK}-d04-submit-after-cancel"})
            must("已取消单据不能再提交（409 ASSET_DISPOSAL_STATE）",
                 denied["http"] == 409 and denied["errorCode"] == "ASSET_DISPOSAL_STATE",
                 json.dumps(denied, ensure_ascii=False), api=denied)
        finally:
            page.context.close()

        # D05 学院驳回
        d05 = devices["D05"]
        page = fresh("lab_manager01")
        try:
            reject_row = create_disposal_ui(page, d05, "SCRAP", reason=f"{MARK} 学院驳回负例")
            state["disposals"]["D05"] = {"disposal_id": reject_row["disposalId"],
                                         "disposal_code": reject_row.get("disposalCode")}
        finally:
            page.context.close()
        page = fresh("clerk101")
        try:
            appraise_ui(page, reject_row["disposalId"], "SCRAP",
                        f"{MARK} 驳回负例鉴定依据", f"{MARK} 结论：建议报废")
        finally:
            page.context.close()
        page = fresh("lab_manager01")
        try:
            submit_ui(page, reject_row["disposalId"])
        finally:
            page.context.close()
        page = fresh("appr101")
        try:
            decide_ui(page, reject_row["disposalId"], "REJECT", "REJECTED", f"{MARK} 学院驳回：依据不足")
            must("学院驳回：页面 REJECTED + 驳回提示 + 设备仍 REGISTERED",
                 page.locator('[data-testid="disposal-rejected-hint"]').count() > 0
                 and device_row(d05["device_id"]).get("lifecycle_status") == "REGISTERED",
                 page_snapshot(page, "disposal-status", "disposal-rejected-hint"),
                 db=db_evidence(reject_row["disposalId"], d05["device_id"]),
                 shot_path=shot(page, "22-college-rejected"))
            reject_db = disposal_row(reject_row["disposalId"])
            instance_id = reject_db.get("approval_instance_id")
            reject_tasks = db("SELECT node_code,node_index,status,decided_by,decision_comment "
                              "FROM asset_approval_task WHERE instance_id=%s ORDER BY node_index", (instance_id,))
            reject_events = db("SELECT action,from_status,to_status,actor_user_id,acting_user_id "
                               "FROM asset_approval_event WHERE instance_id=%s ORDER BY event_id", (instance_id,))
            must("学院节点驳回：状态/节点/操作者写对，且未冒充校级批准",
                 reject_db.get("status") == "REJECTED"
                 and reject_db.get("reject_node") == "COLLEGE"
                 and int(reject_db.get("rejected_by") or 0) == uid("appr101")
                 and reject_db.get("rejected_at") is not None
                 and reject_db.get("college_approved_by") is None
                 and reject_db.get("college_approved_at") is None
                 and reject_db.get("school_approved_by") is None
                 and reject_db.get("school_approved_at") is None,
                 {"reject_node": reject_db.get("reject_node"), "rejected_by": reject_db.get("rejected_by"),
                  "college_approved_by": reject_db.get("college_approved_by"),
                  "school_approved_by": reject_db.get("school_approved_by"),
                  "school_approved_at": str(reject_db.get("school_approved_at"))},
                 page=page_snapshot(page, "disposal-status", "disposal-rejected-hint"),
                 api=condensed_detail("appr101", reject_row["disposalId"]),
                 db={"tasks": reject_tasks, "events": reject_events},
                 shot_path=shot(page, "22-college-rejected-fields"))
            rejected_node = [t for t in reject_tasks if t.get("status") == "REJECTED"]
            must("审批任务与事件记录的是真实节点（COLLEGE）和真实操作人（appr101）",
                 len(rejected_node) == 1
                 and rejected_node[0].get("node_code") == "COLLEGE"
                 and int(rejected_node[0].get("decided_by") or 0) == uid("appr101")
                 and any(e.get("action") == "REJECT" and int(e.get("actor_user_id") or 0) == uid("appr101")
                         for e in reject_events),
                 {"tasks": reject_tasks, "events": reject_events},
                 api=condensed_detail("appr101", reject_row["disposalId"]),
                 db=db_evidence(reject_row["disposalId"], d05["device_id"]),
                 shot_path=shot(page, "22-college-rejected-tasks"))
            steps_text = page.locator('[data-testid="disposal-steps"]').inner_text() \
                if page.locator('[data-testid="disposal-steps"]').count() else ""
            if "进行中" in steps_text:
                observe("已驳回单据的路线进度仍显示「学院审批 进行中」",
                        "状态卡=已驳回、当前责任人=流程已结束、allowedActions=[]，但步骤条仍把第 3 步"
                        "「学院审批」标成「进行中」；期望终止态不出现进行中文案。",
                        page=page_snapshot(page, "disposal-status", "disposal-steps", "disposal-actions"),
                        api=condensed_detail("appr101", reject_row["disposalId"]),
                        db=db_evidence(reject_row["disposalId"], d05["device_id"]),
                        shot_path=f".local\\aredesign\\evidence\\p9ui-{RUN}-22-college-rejected.png")
            version = int((detail_api("appr101", reject_row["disposalId"]).get("disposal") or {}).get("version"))
            denied = api_try("lab_manager01", "POST", f"/asset/disposals/{reject_row['disposalId']}/submit",
                             {"comment": f"{MARK} 驳回后重提交", "version": version,
                              "idempotencyKey": f"{MARK}-d05-submit-after-reject"})
            must("已驳回单据不能直接重新提交（409 ASSET_DISPOSAL_STATE）",
                 denied["http"] == 409 and denied["errorCode"] == "ASSET_DISPOSAL_STATE",
                 json.dumps(denied, ensure_ascii=False), api=denied)
        finally:
            page.context.close()

        browser.close()

    # 5) 终局断言（页面之外看库）
    d01_id = state["disposals"]["D01"]["disposal_id"]
    d02_id = state["disposals"]["D02"]["disposal_id"]
    d03_id = state["disposals"]["D03"]["disposal_id"]
    d05_id = state["disposals"]["D05"]["disposal_id"]
    final = {
        "D01": {"disposal": disposal_row(d01_id).get("status"), "device": device_row(devices["D01"]["device_id"])},
        "D02": {"disposal": disposal_row(d02_id).get("status"), "device": device_row(devices["D02"]["device_id"])},
        "D03": {"disposal": disposal_row(d03_id).get("status"), "device": device_row(devices["D03"]["device_id"])},
        "D05": {"disposal": disposal_row(d05_id).get("status"), "device": device_row(devices["D05"]["device_id"])},
    }
    must("终局：D01/D02/D03 RETIRED，D05 REJECTED 仍 REGISTERED",
         final["D01"]["device"].get("lifecycle_status") == "RETIRED"
         and final["D02"]["device"].get("lifecycle_status") == "RETIRED"
         and final["D03"]["device"].get("lifecycle_status") == "RETIRED"
         and final["D05"]["disposal"] == "REJECTED"
         and final["D05"]["device"].get("lifecycle_status") == "REGISTERED",
         json.dumps(final, ensure_ascii=False, default=str))

    out = {
        "run": RUN, "mark": MARK, "baseUrl": FRONT, "apiBase": runtime.base_url,
        "startedAt": state.get("startedAt"), "identities": state["identities"],
        "fixtures": {"devices": state["devices"], "inventory": state.get("inventory"),
                     "loans": state.get("loans"), "disposals": state["disposals"]},
        "steps": results, "shots": shots, "observations": observations,
        "summary": {"total": len(results), "pass": sum(1 for r in results if r["status"] == "PASS"),
                    "fail": sum(1 for r in results if r["status"] == "FAIL"),
                    "skip": sum(1 for r in results if r["status"] == "SKIP"),
                    "errors": errors},
        "finishedAt": datetime.now().isoformat(timespec="seconds"),
    }
    evidence_path = EVIDENCE / f"P9UI{RUN}-probe.json"
    evidence_path.write_text(json.dumps(out, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    print(f"证据：{evidence_path}")
    print(f"汇总：{out['summary']['pass']}/{out['summary']['total']} PASS，"
          f"FAIL {out['summary']['fail']}，SKIP {out['summary']['skip']}")

    if not KEEP:
        cleanup_counts = cleanup()
        out["cleanup"] = cleanup_counts
        evidence_path.write_text(json.dumps(out, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
        if cleanup_counts["leftovers"]:
            errors.append("cleanup")
    return 0 if not errors else 1


def cleanup() -> dict:
    """按标识反查，先宽后窄；先存证据再清理。"""
    def counts() -> dict:
        return {
            "devices": int(scalar("SELECT COUNT(*) FROM asset_device WHERE asset_code LIKE %s",
                                  (MARK + "%",)) or 0),
            "disposals": int(scalar("SELECT COUNT(*) FROM asset_disposal d JOIN asset_device v "
                                    "ON v.device_id=d.device_id WHERE v.asset_code LIKE %s",
                                    (MARK + "%",)) or 0),
            "loans": int(scalar("SELECT COUNT(*) FROM asset_loan l JOIN asset_device v "
                                "ON v.device_id=l.device_id WHERE v.asset_code LIKE %s",
                                (MARK + "%",)) or 0),
            "pendingLosses": int(scalar("SELECT COUNT(*) FROM asset_inventory_pending_loss p "
                                        "JOIN asset_device v ON v.device_id=p.device_id "
                                        "WHERE v.asset_code LIKE %s", (MARK + "%",)) or 0),
            "inventoryTasks": int(scalar("SELECT COUNT(*) FROM asset_inventory_task "
                                         "WHERE task_name LIKE %s", (MARK + "%",)) or 0),
        }

    before = counts()
    device_rows = db("SELECT device_id FROM asset_device WHERE asset_code LIKE %s", (MARK + "%",))
    device_ids = sorted({int(r["device_id"]) for r in device_rows})
    task_rows = db("SELECT task_id FROM asset_inventory_task WHERE task_name LIKE %s", (MARK + "%",))
    task_ids = sorted({int(r["task_id"]) for r in task_rows})

    if device_ids:
        holders = ",".join(["%s"] * len(device_ids))
        disposal_rows = db(f"SELECT disposal_id FROM asset_disposal WHERE device_id IN ({holders})", device_ids)
        disposal_ids = sorted({int(r["disposal_id"]) for r in disposal_rows})
        loan_rows = db(f"SELECT loan_id FROM asset_loan WHERE device_id IN ({holders})", device_ids)
        loan_ids = sorted({int(r["loan_id"]) for r in loan_rows})
        if disposal_ids:
            dholders = ",".join(["%s"] * len(disposal_ids))
            db(f"DELETE FROM asset_disposal_event WHERE disposal_id IN ({dholders})", disposal_ids)
            db(f"DELETE FROM asset_disposal_handover WHERE disposal_id IN ({dholders})", disposal_ids)
            db(f"DELETE FROM asset_finance_record WHERE disposal_id IN ({dholders})", disposal_ids)
            db(f"DELETE FROM asset_approval_event WHERE instance_id IN (SELECT instance_id "
               f"FROM asset_approval_instance WHERE business_type='DISPOSAL' AND business_id IN ({dholders}))",
               disposal_ids)
            db(f"DELETE FROM asset_approval_task WHERE instance_id IN (SELECT instance_id "
               f"FROM asset_approval_instance WHERE business_type='DISPOSAL' AND business_id IN ({dholders}))",
               disposal_ids)
            db(f"DELETE FROM asset_approval_instance WHERE business_type='DISPOSAL' "
               f"AND business_id IN ({dholders})", disposal_ids)
            db(f"UPDATE asset_inventory_pending_loss SET disposal_id=NULL WHERE disposal_id IN ({dholders})",
               disposal_ids)
            db(f"DELETE FROM asset_disposal WHERE disposal_id IN ({dholders})", disposal_ids)
        if loan_ids:
            lholders = ",".join(["%s"] * len(loan_ids))
            db(f"DELETE FROM asset_loan_document WHERE loan_id IN ({lholders})", loan_ids)
            db(f"DELETE FROM asset_loan_handover WHERE loan_id IN ({lholders})", loan_ids)
            db(f"DELETE FROM asset_loan_extension WHERE loan_id IN ({lholders})", loan_ids)
            db(f"DELETE FROM asset_loan_return_inspection WHERE loan_id IN ({lholders})", loan_ids)
            db(f"DELETE FROM asset_loan WHERE loan_id IN ({lholders})", loan_ids)
        if task_ids:
            tholders = ",".join(["%s"] * len(task_ids))
            # 盘点冻结/盘亏限制可能挂在任务覆盖的其它设备上（LAB 内不止本探针设备），
            # 按来源单据清理，不能只按 MARK 设备清理，否则会留下指向已删任务的释放行。
            db(f"DELETE FROM asset_device_restriction WHERE source_type='INVENTORY' "
               f"AND source_id IN ({tholders})", task_ids)
            loss_rows = db(f"SELECT loss_id FROM asset_inventory_pending_loss "
                           f"WHERE task_id IN ({tholders})", task_ids)
            loss_ids = sorted({int(r["loss_id"]) for r in loss_rows})
            if loss_ids:
                lholders = ",".join(["%s"] * len(loss_ids))
                db(f"DELETE FROM asset_device_restriction WHERE source_type='INVENTORY_LOSS' "
                   f"AND source_id IN ({lholders})", loss_ids)
            db(f"DELETE FROM asset_inventory_evidence WHERE task_id IN ({tholders})", task_ids)
            db(f"DELETE FROM asset_inventory_pending_loss WHERE task_id IN ({tholders})", task_ids)
            db(f"DELETE FROM asset_inventory_discrepancy WHERE task_id IN ({tholders})", task_ids)
            db(f"DELETE FROM asset_inventory_event WHERE task_id IN ({tholders})", task_ids)
            db(f"DELETE FROM asset_inventory_item_drift WHERE item_id IN "
               f"(SELECT item_id FROM asset_inventory_item WHERE task_id IN ({tholders}))", task_ids)
            db(f"DELETE FROM asset_inventory_item WHERE task_id IN ({tholders})", task_ids)
            db(f"DELETE FROM asset_inventory_task WHERE task_id IN ({tholders})", task_ids)
        db(f"DELETE FROM asset_device_restriction WHERE device_id IN ({holders})", device_ids)
        db(f"DELETE FROM asset_device_occupancy WHERE device_id IN ({holders})", device_ids)
        db(f"DELETE FROM asset_device_hold WHERE device_id IN ({holders})", device_ids)
        db(f"DELETE FROM asset_device_custody WHERE device_id IN ({holders})", device_ids)
        db(f"DELETE FROM asset_device_transfer WHERE device_id IN ({holders})", device_ids)
        db(f"DELETE FROM asset_device_access_grant WHERE device_id IN ({holders})", device_ids)
        db(f"DELETE FROM asset_device_document WHERE device_id IN ({holders})", device_ids)
        db(f"DELETE FROM asset_usage_record WHERE device_id IN ({holders})", device_ids)
        db("DELETE FROM asset_command_receipt WHERE idempotency_key LIKE %s", (MARK + "%",))
        db("DELETE FROM asset_device WHERE asset_code LIKE %s", (MARK + "%",))

    after = counts()
    leftovers = {k: v for k, v in after.items() if int(v or 0) != 0}
    print(f"清理前：{before}")
    print(f"清理后：{after}")
    return {"before": before, "after": after, "leftovers": leftovers}


if __name__ == "__main__":
    state["startedAt"] = datetime.now().isoformat(timespec="seconds")
    try:
        sys.exit(main())
    except SystemExit:
        raise
    except Exception as exc:  # noqa: BLE001
        print(f"探针异常：{exc}")
        results.append({"step": "EXCEPTION", "status": "FAIL", "ok": False, "detail": str(exc)[:800]})
        errors.append("EXCEPTION")
        out = {
            "run": RUN, "mark": MARK, "startedAt": state.get("startedAt"),
            "identities": state.get("identities"), "fixtures": {
                "devices": state.get("devices"), "inventory": state.get("inventory"),
                "loans": state.get("loans"), "disposals": state.get("disposals")},
            "steps": results, "shots": shots, "observations": observations,
            "summary": {"total": len(results), "pass": sum(1 for r in results if r["status"] == "PASS"),
                        "fail": sum(1 for r in results if r["status"] == "FAIL"),
                        "skip": sum(1 for r in results if r["status"] == "SKIP"), "errors": errors},
            "finishedAt": datetime.now().isoformat(timespec="seconds"),
        }
        evidence_path = EVIDENCE / f"P9UI{RUN}-exception.json"
        evidence_path.write_text(json.dumps(out, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
        print(f"异常证据：{evidence_path}")
        if not KEEP:
            state["cleanup"] = cleanup()
        raise
