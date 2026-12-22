# -*- coding: utf-8 -*-
"""P7 页面取证：调拨列表/详情、审批进度、指定人交出与接收、拒收退回、管理员无动作。

与 Worker 证据分开：这里证明「页面 + allowedActions 驱动的按钮 + 真实点击 + 状态刷新」这条链路，
业务规则、并发与越权由 pytest（test_transfer_custody.py，12 条）和平台 Worker 正式任务证明。

为什么每个身份一个 context：RuoYi 的 token 在 localStorage，同一 context 换账号会残留旧会话，
表现为「按钮还在、点下去 403」——这正是要排除的页面缺陷。

用法：
    .venv\\Scripts\\python.exe scripts/verify/sut_a_redesign/probe_p7_ui.py
    ... --keep      保留夹具（默认按标识清理）
"""

from __future__ import annotations

import json
import pathlib
import secrets
import sys
from datetime import datetime

PF = pathlib.Path(r"D:\GP-WebAutoTest")
sys.path.insert(0, str(PF))

import pymysql  # noqa: E402
import requests  # noqa: E402
from playwright.sync_api import Page, sync_playwright  # noqa: E402

from scripts.verify.sut_a_redesign.client import SutClient  # noqa: E402

FRONT = "http://127.0.0.1:18090"
PLATFORM = "http://127.0.0.1:5100/api/v1"
RUN = "P7UI" + datetime.now().strftime("%H%M%S")
MARK = "AI_AUTO_TEST_AREDESIGN_P7UI" + secrets.token_hex(3).upper()
EVIDENCE = PF / ".local" / "aredesign" / "evidence"
EVIDENCE.mkdir(parents=True, exist_ok=True)
KEEP = "--keep" in sys.argv

client = SutClient()
runtime = client.runtime
results: list[dict] = []
errors: list[str] = []
state: dict[str, object] = {}


def record(name: str, ok: bool, detail: str = "") -> None:
    results.append({"step": name, "ok": ok, "detail": detail})
    print(("PASS " if ok else "FAIL ") + name + (f" | {detail}" if detail else ""))
    if not ok:
        errors.append(name)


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
    return not busy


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
        raise AssertionError(f"{method} {path} 失败：HTTP {status} {str(payload)[:300]}")
    return payload.get("data")


# ---------------------------------------------------------------- 夹具（真实接口）


def create_device(seq: int, lab_id: int = 1) -> dict:
    code = f"{MARK}_D{seq:02d}"
    api("schclerk", "POST", "/asset/device/legacy-intake", {
        "assetCode": code,
        "deviceName": f"{code} P7 页面取证设备",
        "categoryId": 1,
        "labId": lab_id,
        "departmentId": 103,
        "location": "AI-P7UI-FIXTURE",
        "purchasePrice": 3000.00,
        "statusReason": "IN_STOCK",
        "sourceNote": f"{code} 页面取证历史卡片",
        "remark": f"{MARK} P7 页面取证夹具",
    })
    row = db("SELECT device_id, lab_id FROM asset_device WHERE asset_code=%s", (code,))[0]
    device_id = int(row["device_id"])
    api("lab_manager01", "POST", f"/asset/availability/{device_id}/open-scope",
        {"openScope": "UNIVERSITY", "note": f"{MARK} 页面取证口径"})
    return {"device_id": device_id, "asset_code": code, "lab_id": lab_id}


def create_transfer(device: dict, to_lab: int, keeper_alias: str, applicant: str = "lab_manager01") -> int:
    keeper_id = client.user_id(client.runtime.creds(keeper_alias)[0])
    data = api(applicant, "POST", "/asset/transfers", {
        "deviceId": device["device_id"], "toLabId": to_lab, "toKeeperUserId": keeper_id,
        "toLocation": "AI-P7UI-TARGET", "reason": f"{MARK} 页面取证调拨",
        "idempotencyKey": f"{MARK}-create-{device['device_id']}-{to_lab}",
    })
    return int(data["transferId"])


def detail(transfer_id: int) -> dict:
    return api("lab_manager01", "GET", f"/asset/transfers/{transfer_id}")


def submit(transfer_id: int) -> dict:
    return api("lab_manager01", "POST", f"/asset/transfers/{transfer_id}/submit",
               {"version": int(detail(transfer_id)["version"]),
                "idempotencyKey": f"{MARK}-submit-{transfer_id}"})


def decide(transfer_id: int, alias: str) -> dict:
    return api(alias, "POST", f"/asset/transfers/{transfer_id}/decide", {
        "decision": "APPROVE", "comment": f"{MARK} 审批同意",
        "version": int(detail(transfer_id)["version"]),
        "idempotencyKey": f"{MARK}-decide-{transfer_id}-{alias}",
    })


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
    username, password = runtime.creds(alias)
    page.goto(f"{FRONT}/login", wait_until="domcontentloaded", timeout=30000)
    if page.locator("input[placeholder='账号']").count():
        page.fill("input[placeholder='账号']", username)
        page.fill("input[placeholder='密码']", password)
        page.click("button:has-text('登 录')")
    page.wait_for_url("**/index", timeout=30000)
    page.wait_for_timeout(1200)
    dismiss_overlay(page)


def open_detail(page: Page, transfer_id: int) -> None:
    page.goto(f"{FRONT}/asset/transfer/detail?transferId={transfer_id}",
              wait_until="domcontentloaded", timeout=30000)
    page.wait_for_selector('[data-testid="transfer-detail"]', timeout=30000)
    page.wait_for_timeout(800)


def status_text(page: Page, transfer_id: int) -> str:
    locator = page.locator(f'[data-testid="transfer-status-{transfer_id}"]').first
    locator.wait_for(state="visible", timeout=20000)
    return (locator.inner_text() or "").strip()


def wait_status_contains(page: Page, transfer_id: int, expected: str, timeout_ms: int = 30000) -> str:
    """等页面上的状态标签出现期望文案；返回最终文案（失败也返回，便于报告）。"""
    deadline = timeout_ms
    for _ in range(max(1, deadline // 500)):
        text = status_text(page, transfer_id)
        if expected in text:
            return text
        page.wait_for_timeout(500)
    return status_text(page, transfer_id)


def click_action(page: Page, action: str) -> None:
    locator = page.locator(f'[data-testid="transfer-action-{action}"]').first
    locator.wait_for(state="visible", timeout=20000)
    locator.click()
    page.wait_for_timeout(500)


def check_all(page: Page, testid: str) -> int:
    """把交接清单里的勾选项全部勾上（弹窗默认不预选，后端要求清单非空才能提交）。"""
    group = page.locator(f'[data-testid="{testid}"]')
    group.wait_for(state="visible", timeout=20000)
    boxes = group.locator(".el-checkbox")
    checked = 0
    for index in range(boxes.count()):
        box = boxes.nth(index)
        if "is-checked" not in (box.get_attribute("class") or ""):
            box.click()
        checked += 1
    return checked


def shot(page: Page, name: str) -> str:
    path = EVIDENCE / f"p7ui-{RUN}-{name}.png"
    page.screenshot(path=str(path), full_page=False, animations="disabled")
    return str(path.relative_to(PF))


# ---------------------------------------------------------------- 主流程


def main() -> int:
    if not env_free():
        raise SystemExit("环境池有租约，停止页面取证（Worker 与探针不能同时写同一个库）")

    same_device = create_device(1, lab_id=1)
    cross_device = create_device(2, lab_id=1)
    state["devices"] = [same_device, cross_device]

    # 同院跨室：先做完审批，页面上只剩「待交出」
    same_id = create_transfer(same_device, 2, "lab_manager02")
    submit(same_id)
    decide(same_id, "lab_manager02")
    decide(same_id, "appr101")
    assert detail(same_id)["transfer"]["status"] == "APPROVED"
    state["sameTransfer"] = same_id

    # 跨院：停在待交出，页面上走「拒收 → 确认收回」
    cross_id = create_transfer(cross_device, 6, "lab_manager06")
    submit(cross_id)
    for alias in ("appr101", "lab_manager06", "appr102", "schappr"):
        decide(cross_id, alias)
    assert detail(cross_id)["transfer"]["status"] == "APPROVED"
    state["crossTransfer"] = cross_id

    out = {"run": RUN, "mark": MARK, "state": state, "steps": results}
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)

        def fresh(alias: str) -> Page:
            context = browser.new_context(viewport={"width": 1440, "height": 900})
            page = context.new_page()
            page.set_default_timeout(20000)
            login(page, alias)
            return page

        # 1) 调出方：列表行、详情审批进度、交出
        page = fresh("lab_manager01")
        page.goto(f"{FRONT}/asset/transfer?status=APPROVED", wait_until="domcontentloaded")
        page.wait_for_selector('[data-testid="transfer-list"]', timeout=30000)
        page.wait_for_timeout(800)
        row = page.locator(f'[data-testid="transfer-row-{same_id}"]')
        record("调拨列表出现本次单据", row.count() > 0, f"transfer_id={same_id}")
        out["shots"] = [shot(page, "01-list")]

        open_detail(page, same_id)
        nodes = page.locator('[data-testid^="transfer-node-"]')
        record("详情展示审批节点进度", nodes.count() >= 3, f"节点数={nodes.count()}")
        record("详情展示当前责任人", page.locator('[data-testid="transfer-next-owner"]').count() > 0)
        record("详情展示交接清单", page.locator('[data-testid="transfer-checklist"]').count() > 0)
        out["shots"].append(shot(page, "02-detail-approved"))

        click_action(page, "handover")
        checked = check_all(page, "transfer-handover-checklist")
        page.locator('[data-testid="transfer-handover-note"]').fill(f"{MARK} 页面上确认交出")
        page.locator('[data-testid="transfer-handover-submit"]').click()
        record("交出弹窗清单可勾选", checked >= 2, f"勾选 {checked} 项")
        text = wait_status_contains(page, same_id, "在途")
        if "在途" not in text:
            text = wait_status_contains(page, same_id, "待接收")
        record("页面交出后状态变为在途待接收", "在途" in text or "待接收" in text, text)
        out["shots"].append(shot(page, "03-handover-pending"))
        page.context.close()

        # 2) 调入方：详情接收，归属刷新
        page = fresh("lab_manager02")
        open_detail(page, same_id)
        record("调入方看到接收按钮", page.locator('[data-testid="transfer-action-receive"]').count() > 0)
        click_action(page, "receive")
        check_all(page, "transfer-receive-checklist")
        page.locator('[data-testid="transfer-receive-note"]').fill(f"{MARK} 页面上确认接收")
        page.locator('[data-testid="transfer-receive-submit"]').click()
        text = wait_status_contains(page, same_id, "完成")
        record("页面接收后状态完成", "完成" in text, text)
        out["shots"].append(shot(page, "04-completed"))
        page.context.close()

        # 3) 跨院拒收与退回
        page = fresh("lab_manager01")
        open_detail(page, cross_id)
        click_action(page, "handover")
        check_all(page, "transfer-handover-checklist")
        page.locator('[data-testid="transfer-handover-note"]').fill(f"{MARK} 跨院交出")
        page.locator('[data-testid="transfer-handover-submit"]').click()
        page.wait_for_timeout(1500)
        out["shots"].append(shot(page, "05-cross-handover"))
        page.context.close()

        page = fresh("lab_manager06")
        open_detail(page, cross_id)
        record("接收方看到拒收按钮", page.locator('[data-testid="transfer-action-reject-receive"]').count() > 0)
        click_action(page, "reject-receive")
        page.locator('[data-testid="transfer-reject-reason-input"]').fill(f"{MARK} 外观破损拒收")
        page.locator('[data-testid="transfer-reject-submit"]').click()
        text = wait_status_contains(page, cross_id, "退回")
        record("拒收后状态进入退回中", "退回" in text, text)
        reason_visible = page.locator('[data-testid="transfer-reject-reason"]').count() > 0
        record("页面显示拒收原因", reason_visible)
        out["shots"].append(shot(page, "06-reject-pending"))
        page.context.close()

        page = fresh("lab_manager01")
        open_detail(page, cross_id)
        click_action(page, "confirm-return")
        page.locator('[data-testid="transfer-return-note"]').fill(f"{MARK} 设备已收回")
        page.locator('[data-testid="transfer-return-submit"]').click()
        text = wait_status_contains(page, cross_id, "已退回")
        record("页面上确认收回后退回闭环", "已退回" in text, text)
        out["shots"].append(shot(page, "07-returned"))
        page.context.close()

        # 4) 管理员：无业务动作（P13 起菜单按能力收口，admin 连深链都进不去）
        page = fresh("admin")
        page.goto(f"{FRONT}/asset/transfer/detail?transferId={same_id}",
                  wait_until="domcontentloaded", timeout=30000)
        page.wait_for_timeout(2500)
        body_text = (page.locator("body").inner_text() or "")
        landed_index = page.url.rstrip("/").endswith("/index")
        no_action = page.locator('[data-testid^="transfer-action-"]').count() == 0
        record("管理员无调拨业务入口/动作",
               no_action and (landed_index or "没有该业务入口" in body_text),
               f"URL={page.url} 动作按钮=0 拦截提示={'没有该业务入口' in body_text}")
        out["shots"].append(shot(page, "08-admin-no-action"))
        page.context.close()

        browser.close()

    # 5) 终局核对（页面之外看库，确认页面动作真的落库）
    same_row = db("SELECT lab_id, department_id, keeper_user_id, location, custody_status "
                  "FROM asset_device WHERE device_id=%s", (same_device["device_id"],))[0]
    record("接收后设备归属/保管人/位置已更新",
           int(same_row["lab_id"]) == 2 and int(same_row["department_id"]) == 101
           and int(same_row["keeper_user_id"]) == int(client.user_id(runtime.creds("lab_manager02")[0]))
           and same_row["location"] == "AI-P7UI-TARGET",
           json.dumps(same_row, ensure_ascii=False, default=str))
    same_history = db("SELECT source_type, source_id FROM asset_device_custody WHERE device_id=%s",
                      (same_device["device_id"],))
    record("保管历史带 TRANSFER 来源单据",
           len(same_history) == 1 and same_history[0]["source_type"] == "TRANSFER"
           and int(same_history[0]["source_id"]) == same_id, str(same_history))
    cross_row = db("SELECT lab_id, keeper_user_id FROM asset_device WHERE device_id=%s",
                   (cross_device["device_id"],))[0]
    record("拒收退回后归属未改变",
           int(cross_row["lab_id"]) == 1 and cross_row["keeper_user_id"] is None,
           json.dumps(cross_row, ensure_ascii=False, default=str))
    active = db("SELECT COUNT(*) AS n FROM asset_device_occupancy WHERE source_type='TRANSFER' "
                "AND source_id IN (%s,%s) AND occupancy_status='ACTIVE' AND release_seq=0", (same_id, cross_id))
    record("两条调拨在途占用均已释放", int(active[0]["n"]) == 0, str(active))

    out["summary"] = {"total": len(results), "pass": sum(1 for r in results if r["ok"]),
                      "fail": len(errors), "errors": errors}
    out["finishedAt"] = datetime.now().isoformat(timespec="seconds")
    evidence = EVIDENCE / f"P7UI{RUN}-probe.json"
    evidence.write_text(json.dumps(out, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    print(f"证据：{evidence}")
    print(f"汇总：{out['summary']['pass']}/{out['summary']['total']} 步 PASS，失败 {len(errors)}")

    if not KEEP:
        cleanup()
    return 0 if not errors else 1


def cleanup() -> None:
    # 按标识反查，不依赖内存状态：探针中途异常时 state 可能只填了一半，
    # 但设备一定带 MARK，transfer 一定挂在设备上。先宽后窄，清理才收得干净。
    prefix_rows = db("SELECT device_id FROM asset_device WHERE asset_code LIKE %s", (MARK + "%",))
    devices = sorted({d["device_id"] for d in state.get("devices") or []}
                     | {int(r["device_id"]) for r in prefix_rows})
    transfers = [t for t in (state.get("sameTransfer"), state.get("crossTransfer")) if t]
    if devices:
        holders = ",".join(["%s"] * len(devices))
        extra = db(f"SELECT transfer_id FROM asset_device_transfer WHERE device_id IN ({holders})",
                   devices)
        transfers = sorted(set(transfers) | {int(r["transfer_id"]) for r in extra})
    if transfers:
        holders = ",".join(["%s"] * len(transfers))
        db(f"DELETE FROM asset_device_occupancy WHERE source_type='TRANSFER' AND source_id IN ({holders})",
           transfers)
        db(f"DELETE FROM asset_approval_event WHERE instance_id IN (SELECT instance_id "
           f"FROM asset_approval_instance WHERE business_type='TRANSFER' AND business_id IN ({holders}))",
           transfers)
        db(f"DELETE FROM asset_approval_task WHERE instance_id IN (SELECT instance_id "
           f"FROM asset_approval_instance WHERE business_type='TRANSFER' AND business_id IN ({holders}))",
           transfers)
        db(f"DELETE FROM asset_approval_instance WHERE business_type='TRANSFER' AND business_id IN ({holders})",
           transfers)
        db(f"DELETE FROM asset_device_transfer WHERE transfer_id IN ({holders})", transfers)
    if devices:
        holders = ",".join(["%s"] * len(devices))
        db(f"DELETE FROM asset_custody_change WHERE device_id IN ({holders})", devices)
        db(f"DELETE FROM asset_device_custody WHERE device_id IN ({holders})", devices)
        db(f"DELETE FROM asset_device_restriction WHERE device_id IN ({holders})", devices)
        db("DELETE FROM asset_device WHERE asset_code LIKE %s", (MARK + "%",))
    left = scalar("SELECT COUNT(*) FROM asset_device WHERE asset_code LIKE %s", (MARK + "%",))
    print(f"清理完成：剩余夹具设备 {left}")
    if int(left or 0) != 0:
        errors.append("cleanup")


if __name__ == "__main__":
    try:
        sys.exit(main())
    except SystemExit:
        raise
    except Exception:
        # 探针异常也要把带标识的夹具收掉，否则下一次会看到脏设备。
        if not KEEP:
            cleanup()
        raise

