"""A19「跨院 / 校外借用」页面全流程验收探针（**真浏览器真点击**，env_variant）。

目标环境
--------
* 前端 ``http://127.0.0.1:18095``（vite，``VITE_PROXY_TARGET`` 指向 18096）
* 后端 ``http://127.0.0.1:18096``，库 ``ry_asset_variant``（快照 ``variant_v1``）
* 凭据只在进程内从 ``.local/a-redesign-runtime.json`` 读取；本文件不打印口令。

覆盖
----
A. 跨院借用 INTERNAL_CROSS_COLLEGE
   申请（页面表单：设备远程下拉/用途/时间）→ 实验室审批 → 学院审批 → 经办交出
   → 借用人本人确认收到 → 续借（LAB→COLLEGE 两级，原到期日冻结）→ 预约冲突被拒
   → 申请归还 → 归还核验 PASS → RETURNED + 占用释放。
B. 校外借用 EXTERNAL
   页面开启/关闭校外策略（记录前后 UI 差异）→ 校外申请（单位/联系人/证件/担保人）
   → 担保人本人页面确认 → 实验室/学院/学校三级审批 → 外校交付（签收依据 + 实物签收人）
   → 担保人发起归还 → 实验室负责人核验 → RETURNED；校外对象不建 sys_user。
C. 异常与越权
   超期展示（状态不变、可催还语义）→ 异常归还 ISSUE（RETURN_EXCEPTION + 设备 FAULT）
   → 驳回 / 撤销各一条 → 跨学院审批人 appr102 对学院 1 单据 403/404。

标识与清理
----------
所有夹具文本/设备编码带 ``AI_AUTO_TEST_AREDESIGN_A19UI<日期><hex>``；清理按该标识
用确定性谓词删除（先存证据，再删），并打印前后计数。**不碰演示设备/演示借用单。**

这不是 Worker 证据（AGENTS.md 规则 8）：脚本用 headless Chromium 直接开页面取证，
产出写 ``.local/aredesign/evidence/a19-flow-ui-<stamp>.json`` 与同名截图目录。

用法
----
    .venv\\Scripts\\python.exe scripts/verify/sut_a_redesign/probe_a19_flow_ui.py
    ... --stage fixtures      # 只建夹具并验证候选可见
    ... --stage cross         # 跨院全链
    ... --stage external      # 校外全链
    ... --stage exception     # 超期/异常/驳回/撤销
    ... --stage all --keep    # 全跑，保留夹具（排错）
"""

from __future__ import annotations

import argparse
import json
import secrets
import sys
import time
import traceback
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))

from scripts.verify.sut_a_redesign.client import SutClient          # noqa: E402
from scripts.verify.sut_a_redesign.config import DbConfig, RuntimeConfig  # noqa: E402

FRONTEND = "http://127.0.0.1:18095"
BACKEND = "http://127.0.0.1:18096"
DATABASE = "ry_asset_variant"
RUNTIME = ROOT / ".local" / "a-redesign-runtime.json"
EVIDENCE_ROOT = ROOT / ".local" / "aredesign" / "evidence"

TODAY = datetime.now().strftime("%Y%m%d")
MARK = f"AI_AUTO_TEST_AREDESIGN_A19UI{TODAY}{secrets.token_hex(2).upper()}"

REQUIRED_ALIASES = ["teacher01", "teacher102", "clerk101", "clerk102", "appr101", "appr102",
                    "lab_manager01", "lab_manager02", "schclerk", "schappr", "student01"]


# ====================================================================== 基础设施
def load_runtime() -> RuntimeConfig:
    raw = json.loads(RUNTIME.read_text(encoding="utf-8"))
    return RuntimeConfig(
        base_url=BACKEND,
        db=DbConfig(host=raw["db"]["host"], port=int(raw["db"]["port"]),
                    user=raw["db"]["user"], password=raw["db"]["password"],
                    database=DATABASE),
        users=raw.get("users") or {},
        run_key=str(raw.get("run_key") or "default"),
    )


def fmt_dt(value: datetime) -> str:
    return value.strftime("%Y-%m-%d %H:%M:%S")


class Probe:
    def __init__(self, keep: bool = False, headed: bool = False) -> None:
        self.runtime = load_runtime()
        self.sut = SutClient(self.runtime)
        self.keep = keep
        self.headed = headed
        self.steps: list[dict] = []
        self.current: dict | None = None
        self.defects: list[dict] = []
        self.observations: list[dict] = []
        self.notes: list[str] = []
        self.stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        self.out_dir = EVIDENCE_ROOT / f"a19-flow-ui-{self.stamp}"
        self.out_dir.mkdir(parents=True, exist_ok=True)
        self.shots: list[str] = []
        self.ids: dict = {}
        self.ctx: dict = {}
        self.browser = None
        self.pw = None
        self.uids: dict[str, int] = {}
        self.fatal: str | None = None

    # ---------------------------------------------------------------- 生命周期
    def start(self) -> None:
        from playwright.sync_api import sync_playwright
        self.pw = sync_playwright().start()
        self.browser = self.pw.chromium.launch(headless=not self.headed)

    def close(self) -> None:
        for alias, (ctx, _) in list(self.ctx.items()):
            try:
                ctx.close()
            except Exception:  # noqa: BLE001
                pass
        self.ctx.clear()
        if self.browser is not None:
            self.browser.close()
        if self.pw is not None:
            self.pw.stop()

    # ---------------------------------------------------------------- 步骤记录
    def begin(self, sid: str, title: str, evidence_kind: str = "page") -> dict:
        self.current = {"id": sid, "title": title, "kind": evidence_kind, "status": "PASS",
                        "startedAt": datetime.now().isoformat(timespec="seconds"),
                        "checks": [], "screenshots": [], "info": {}}
        return self.current

    def check(self, name: str, ok: bool, expected=None, actual=None, extra=None) -> bool:
        item = {"name": name, "ok": bool(ok)}
        if expected is not None:
            item["expected"] = expected
        if actual is not None:
            item["actual"] = actual
        if extra:
            item["extra"] = extra
        assert self.current is not None
        self.current["checks"].append(item)
        if not ok:
            self.current["status"] = "FAIL"
        return bool(ok)

    def note(self, key: str, value) -> None:
        if self.current is not None:
            self.current["info"][key] = value

    def observe(self, oid: str, title: str, detail: str, severity: str = "minor") -> None:
        """记录「不影响业务闭环、但页面确实不对劲」的观察项（不是 FAIL）。"""
        if any(item["id"] == oid for item in self.observations):
            return
        self.observations.append({"id": oid, "title": title, "detail": detail,
                                  "severity": severity,
                                  "step": self.current["id"] if self.current else None})

    def skip(self, reason: str) -> None:
        if self.current is None:
            return
        self.current["status"] = "SKIP"
        self.current["skipReason"] = reason
        self.end()

    def end(self) -> dict:
        assert self.current is not None
        step = self.current
        step["finishedAt"] = datetime.now().isoformat(timespec="seconds")
        self.steps.append(step)
        if step["status"] == "FAIL":
            self.defects.append({
                "step": step["id"], "title": step["title"],
                "failedChecks": [c for c in step["checks"] if not c["ok"]],
                "info": step.get("info"),
                "screenshots": step.get("screenshots"),
            })
        self.current = None
        return step

    def fail_current(self, error: Exception) -> None:
        if self.current is None:
            return
        self.check("未抛异常", False, "无异常",
                   f"{type(error).__name__}: {str(error)[:500]}")
        self.current["traceback"] = traceback.format_exc()[-3000:]
        self.end()

    # ---------------------------------------------------------------- HTTP / DB
    def api(self, alias: str, method: str, path: str, body=None, params=None,
            idem: str | None = None) -> tuple[int, dict]:
        status, payload = self.sut.api_as(alias, method, path, body, params, idem)
        return status, payload if isinstance(payload, dict) else {"_raw": payload}

    def db(self, sql: str, params=None) -> list[dict]:
        return self.sut.db_read(sql, params)

    def scalar(self, sql: str, params=None):
        return self.sut.db_scalar(sql, params)

    def db_exec(self, sql: str, params=None) -> int:
        return self.sut.db_exec(sql, params)

    def uid(self, alias: str) -> int:
        if alias not in self.uids:
            username, _ = self.runtime.creds(alias)
            self.uids[alias] = self.sut.user_id(username)
        return self.uids[alias]

    # ---------------------------------------------------------------- 浏览器
    def page(self, alias: str):
        if alias in self.ctx:
            return self.ctx[alias][1]
        ctx = self.browser.new_context(viewport={"width": 1500, "height": 950},
                                       locale="zh-CN", timezone_id="Asia/Shanghai")
        page = ctx.new_page()
        page.set_default_timeout(20000)
        self.login_ui(page, alias)
        self.ctx[alias] = (ctx, page)
        return page

    def login_ui(self, page, alias: str) -> None:
        username, password = self.runtime.creds(alias)
        page.goto(FRONTEND + "/login", wait_until="domcontentloaded")
        page.wait_for_selector('input[placeholder="账号"]', timeout=30000)
        page.fill('input[placeholder="账号"]', username)
        page.fill('input[placeholder="密码"]', password)
        page.click('button:has-text("登 录")')
        # RuoYi-Vue3 用 js-cookie 存 Admin-Token（不是 localStorage）
        page.wait_for_function(
            "() => (document.cookie || '').indexOf('Admin-Token=') >= 0", timeout=40000)
        page.wait_for_timeout(1200)

    def goto(self, alias: str, path: str, wait_testid: str | None = None):
        page = self.page(alias)
        for attempt in (1, 2):
            page.goto(FRONTEND + path, wait_until="domcontentloaded")
            if "/login" in page.url:
                # 会话被踢回登录页（后端重启/并发探针把会话挤掉）：重新登录后再进一次
                self.login_ui(page, alias)
                continue
            try:
                if wait_testid:
                    page.wait_for_selector(f'[data-testid="{wait_testid}"]', timeout=45000)
                self.settle(page)
                return page
            except Exception:
                if attempt == 2:
                    raise
                page.wait_for_timeout(1500)
        return page

    def settle(self, page, extra: int = 260) -> None:
        deadline = time.time() + 30
        while time.time() < deadline:
            masks = page.locator(".el-loading-mask")
            busy = 0
            for index in range(masks.count()):
                if masks.nth(index).is_visible():
                    busy += 1
            if not busy:
                break
            page.wait_for_timeout(150)
        page.wait_for_timeout(extra)

    def shot(self, page, sid: str, slug: str, full: bool = False) -> str:
        path = self.out_dir / f"{sid}-{slug}.png"
        if path.exists():
            index = 2
            while (self.out_dir / f"{sid}-{slug}-{index}.png").exists():
                index += 1
            path = self.out_dir / f"{sid}-{slug}-{index}.png"
        try:
            page.screenshot(path=str(path), full_page=full)
        except Exception as error:  # noqa: BLE001
            self.notes.append(f"{sid} 截图失败：{error}")
            return ""
        rel = str(path.relative_to(EVIDENCE_ROOT))
        self.shots.append(rel)
        if self.current is not None:
            self.current["screenshots"].append(rel)
        return rel

    def scroll_to(self, page, selector: str) -> None:
        loc = page.locator(selector).first
        if loc.count():
            loc.scroll_into_view_if_needed()
            page.wait_for_timeout(300)

    def text_of(self, page, selector: str, timeout: int = 15000) -> str:
        loc = page.locator(selector).first
        loc.wait_for(state="visible", timeout=timeout)
        return (loc.inner_text() or "").strip()

    def visible(self, page, selector: str) -> bool:
        try:
            return page.locator(selector).first.is_visible()
        except Exception:  # noqa: BLE001
            return False

    def count(self, page, selector: str) -> int:
        return page.locator(selector).count()

    def click(self, page, selector: str, timeout: int = 20000) -> None:
        loc = page.locator(selector).first
        loc.wait_for(state="visible", timeout=timeout)
        loc.scroll_into_view_if_needed()
        loc.click()

    def fill(self, page, selector: str, value: str, timeout: int = 20000) -> None:
        loc = page.locator(selector).first
        loc.wait_for(state="visible", timeout=timeout)
        loc.fill(value)

    def fill_field(self, page, testid: str, value: str) -> None:
        """el-input / el-textarea：属性可能落在内层 input 或 textarea 上。"""
        loc = page.locator(f'[data-testid="{testid}"]')
        target = loc.locator("textarea, input").first if loc.locator("textarea, input").count() else loc
        target.wait_for(state="visible", timeout=20000)
        target.fill(value)

    def fill_datetime(self, page, testid: str, value: str) -> str:
        """el-date-picker：testid 在外层容器，输入要打到内层 input。

        注意：**只有面板还开着** 才能按 Escape —— 面板已关时 Escape 会关掉整个弹窗，
        后续字段就变成 not visible（2026-12-09 实测）。
        """
        inp = page.locator(f'[data-testid="{testid}"] input').first
        inp.wait_for(state="visible", timeout=20000)
        inp.click()
        page.wait_for_timeout(350)
        page.keyboard.press("Control+A")
        page.keyboard.type(value, delay=15)
        page.wait_for_timeout(150)
        page.keyboard.press("Enter")
        page.wait_for_timeout(350)
        if page.locator(".el-picker-panel:visible").count():
            page.keyboard.press("Escape")
            page.wait_for_timeout(250)
        return inp.input_value()

    def select_remote(self, page, testid: str, text: str, match: str | None = None,
                      use_enter: bool = False) -> None:
        """远程下拉：必须逐字键入（fill 不触发 remote-method）。"""
        box = page.locator(f'[data-testid="{testid}"]').first
        box.wait_for(state="visible", timeout=20000)
        box.click()
        page.wait_for_timeout(300)
        inp = box.locator("input").first
        inp.fill("")
        inp.press_sequentially(text, delay=55)
        page.wait_for_timeout(900 if not use_enter else 500)
        if use_enter:
            inp.press("Enter")
            page.wait_for_timeout(300)
            return
        panel = page.locator(".el-select-dropdown:visible").first
        panel.wait_for(state="visible", timeout=15000)
        option = panel.locator(".el-select-dropdown__item", has_text=match or text).first
        option.wait_for(state="visible", timeout=15000)
        option.click()
        page.wait_for_timeout(350)

    def select_option(self, page, testid: str, label: str) -> None:
        box = page.locator(f'[data-testid="{testid}"]').first
        box.wait_for(state="visible", timeout=20000)
        box.click()
        page.wait_for_timeout(300)
        panel = page.locator(".el-select-dropdown:visible").first
        panel.wait_for(state="visible", timeout=15000)
        panel.locator(".el-select-dropdown__item", has_text=label).first.click()
        page.wait_for_timeout(300)

    def wait_dialog_closed(self, page, testid: str, timeout: int = 20000) -> None:
        page.locator(f'[data-testid="{testid}"]').first.wait_for(state="hidden", timeout=timeout)
        self.settle(page)

    def search_loan(self, page, code: str, path: str = "/asset/loan",
                    keyword_testid: str = "loan-filter-keyword",
                    search_testid: str = "loan-search") -> None:
        if path not in page.url:
            page.goto(FRONTEND + path, wait_until="domcontentloaded")
            page.wait_for_selector('[data-testid="loan-page"]', timeout=30000)
        self.settle(page)
        self.fill_field(page, keyword_testid, code)
        self.click(page, f'[data-testid="{search_testid}"]')
        self.settle(page)
        page.locator(f'tr:has-text("{code}")').first.wait_for(state="visible", timeout=45000)

    def row(self, page, code: str):
        return page.locator(f'tr:has-text("{code}")').first

    def row_button(self, page, code: str, testid: str):
        return self.row(page, code).locator(f'[data-testid="{testid}"]')

    # ---------------------------------------------------------------- DB 断言辅助
    def loan_row(self, loan_id: int) -> dict:
        rows = self.db(
            "select loan_id, loan_code, loan_status, borrow_scope, borrower_kind, borrower_user_id,"
            " borrower_department_id, sponsor_user_id, sponsor_confirmed_at, approval_instance_id,"
            " operator_user_id, external_receiver_name, receipt_type, receipt_no, recipient_user_id,"
            " receive_time, return_receiver_user_id, return_requested_at, return_received_at,"
            " college_approved_by, school_approved_by, version, device_id, purpose,"
            " expected_return_time, borrow_time, handover_by_user_id"
            " from asset_loan where loan_id=%s", (loan_id,))
        return rows[0] if rows else {}

    def active_occ(self, loan_id: int) -> int:
        return int(self.scalar(
            "select count(*) from asset_device_occupancy where source_type='LOAN'"
            " and source_id=%s and occupancy_status='ACTIVE' and release_seq=0", (loan_id,)) or 0)

    def released_occ(self, loan_id: int) -> int:
        return int(self.scalar(
            "select count(*) from asset_device_occupancy where source_type='LOAN'"
            " and source_id=%s and occupancy_status='RELEASED' and release_seq>0", (loan_id,)) or 0)

    def pending_node(self, loan_id: int) -> str | None:
        return self.scalar(
            "select t.node_code from asset_approval_task t"
            " join asset_loan l on l.approval_instance_id=t.instance_id"
            " where l.loan_id=%s and t.status='PENDING' order by t.node_index limit 1", (loan_id,))

    def node_count(self, loan_id: int) -> int:
        return int(self.scalar(
            "select count(*) from asset_approval_task t"
            " join asset_loan l on l.approval_instance_id=t.instance_id where l.loan_id=%s",
            (loan_id,)) or 0)

    def event_count(self, loan_id: int, action: str) -> int:
        return int(self.scalar(
            "select count(*) from asset_use_event where biz_type='LOAN' and biz_id=%s and action=%s",
            (loan_id, action)) or 0)

    def extension_rows(self, loan_id: int) -> list[dict]:
        return self.db(
            "select extension_id, extension_code, requested_days, status, route_stage,"
            " original_due_time, new_due_time, requested_by, decided_by, version"
            " from asset_loan_extension where loan_id=%s order by extension_id", (loan_id,))

    def device_row(self, device_id: int) -> dict:
        rows = self.db(
            "select device_id, asset_code, lab_id, department_id, device_status, lifecycle_status,"
            " service_status, custody_status, open_scope, keeper_user_id"
            " from asset_device where device_id=%s", (device_id,))
        return rows[0] if rows else {}

    def detail_api(self, alias: str, loan_id: int) -> tuple[int, dict]:
        status, body = self.api(alias, "GET", f"/asset/loans/{loan_id}")
        data = body.get("data") if isinstance(body.get("data"), dict) else {}
        return status, data

    # ---------------------------------------------------------------- 夹具（API 仅前置）
    def pick_lab(self) -> dict:
        rows = self.db(
            "select l.lab_id, l.lab_name, l.college_id, u.user_id as manager_user_id, u.user_name as manager"
            " from asset_lab l join sys_user u on u.user_id=l.manager_user_id"
            " where u.user_name=%s and l.status='0' and l.del_flag='0' order by l.lab_id limit 1",
            (self.runtime.users["lab_manager01"]["username"],))
        if not rows:
            raise RuntimeError("lab_manager01 名下没有启用实验室")
        return rows[0]

    def create_device(self, seq: str, lab_id: int, name: str) -> int:
        code = f"{MARK}_{seq}"
        status, body = self.api("schclerk", "POST", "/asset/device/legacy-intake", {
            "assetCode": code,
            "deviceName": name,
            "categoryId": 1,
            "labId": lab_id,
            "departmentId": 103,
            "location": f"{MARK}-LOC-{seq}",
            "purchasePrice": 1000.00,
            "statusReason": "IN_STOCK",
            "sourceNote": f"{MARK} A19UI 历史补录夹具",
            "remark": f"{MARK} A19UI 夹具设备，可整批清理",
        }, idem=f"{MARK}-dev-{seq}-{secrets.token_hex(3)}")
        if status != 200 or body.get("code") != 200:
            raise RuntimeError(f"创建夹具设备失败：HTTP {status} {body.get('msg')} {body.get('data')}")
        device_id = self.scalar("select device_id from asset_device where asset_code=%s", (code,))
        if not device_id:
            raise RuntimeError("夹具设备未落库")
        return int(device_id)

    def open_scope(self, device_id: int, scope: str = "UNIVERSITY") -> tuple[int, dict]:
        return self.api("lab_manager01", "POST", f"/asset/availability/{device_id}/open-scope",
                        {"openScope": scope,
                         "idempotencyKey": f"{MARK}-scope-{device_id}-{secrets.token_hex(3)}"})

    def create_loan_api(self, alias: str, device_id: int, purpose: str,
                        borrow: datetime, due: datetime) -> int:
        status, body = self.api(alias, "POST", "/asset/loans", {
            "deviceId": device_id,
            "purpose": purpose,
            "borrowTime": fmt_dt(borrow),
            "expectedReturnTime": fmt_dt(due),
            "borrowerKind": "INTERNAL",
            "idempotencyKey": f"{MARK}-loan-{secrets.token_hex(4)}",
        })
        if status != 200 or body.get("code") != 200:
            raise RuntimeError(f"API 创建借用单失败：HTTP {status} {body.get('msg')} {body.get('data')}")
        loan_id = self.scalar(
            "select loan_id from asset_loan where purpose=%s order by loan_id desc limit 1", (purpose,))
        if not loan_id:
            raise RuntimeError("API 创建的借用单未落库")
        return int(loan_id)

    def create_reservation(self, alias: str, device_id: int, purpose: str,
                           start: datetime, end: datetime) -> int:
        status, body = self.api(alias, "POST", "/asset/reservations", {
            "deviceId": device_id,
            "purpose": purpose,
            "startTime": fmt_dt(start),
            "endTime": fmt_dt(end),
            "idempotencyKey": f"{MARK}-res-{secrets.token_hex(4)}",
        })
        if status != 200 or body.get("code") != 200:
            raise RuntimeError(f"创建预约失败：HTTP {status} {body.get('msg')}")
        rid = self.scalar("select reservation_id from asset_device_reservation"
                          " where purpose=%s order by reservation_id desc limit 1", (purpose,))
        return int(rid)

    def approve_reservation(self, reservation_id: int) -> tuple[int, dict]:
        # version 默认 0：不能用 `or 1`（会把 0 变成 1，服务端按 version 匹配直接 409）
        version = int(self.scalar(
            "select version from asset_device_reservation where reservation_id=%s",
            (reservation_id,)) or 0)
        return self.api("lab_manager01", "POST", f"/asset/reservations/{reservation_id}/approve",
                        {"decision": "APPROVE", "comment": f"{MARK} 冲突预约（夹具前置）",
                         "version": version,
                         "idempotencyKey": f"{MARK}-resappr-{reservation_id}-{secrets.token_hex(2)}"})

    def policy(self) -> dict:
        status, body = self.api("schclerk", "GET", "/asset/loans/policy/external")
        return {"http": status, "code": body.get("code"),
                "enabled": (body.get("data") or {}).get("enabled")}

    def set_policy(self, enabled: bool) -> tuple[int, dict]:
        return self.api("schclerk", "POST", "/asset/loans/policy/external",
                        {"enabled": enabled,
                         "idempotencyKey": f"{MARK}-policy-{int(enabled)}-{secrets.token_hex(3)}"})

    # ---------------------------------------------------------------- 夹具计数与清理
    def mark_counts(self) -> dict:
        like = MARK + "%"
        return {
            "loans": int(self.scalar("select count(*) from asset_loan where purpose like %s", (like,)) or 0),
            "devices": int(self.scalar("select count(*) from asset_device where asset_code like %s", (like,)) or 0),
            "reservations": int(self.scalar("select count(*) from asset_device_reservation where purpose like %s",
                                            (like,)) or 0),
            "policyEnabled": int(self.scalar(
                "select enabled from asset_loan_scope_policy where policy_key='EXTERNAL'") or 0),
        }

    def cleanup(self) -> dict:
        like = MARK + "%"
        loan_ids = [int(r["loan_id"]) for r in self.db(
            "select loan_id from asset_loan where purpose like %s", (like,))]
        reservation_ids = [int(r["reservation_id"]) for r in self.db(
            "select reservation_id from asset_device_reservation where purpose like %s", (like,))]
        device_ids = [int(r["device_id"]) for r in self.db(
            "select device_id from asset_device where asset_code like %s", (like,))]
        counts: dict = {"loans": len(loan_ids), "reservations": len(reservation_ids),
                        "devices": len(device_ids)}

        def delete_in(table: str, column: str, ids: list[int]) -> int:
            if not ids:
                return 0
            holders = ",".join(["%s"] * len(ids))
            return self.db_exec(f"delete from {table} where {column} in ({holders})", ids)

        if loan_ids:
            inst_ids = [int(r["instance_id"]) for r in self.db(
                "select instance_id from asset_approval_instance where business_type='LOAN'"
                " and business_id in (" + ",".join(["%s"] * len(loan_ids)) + ")", loan_ids)]
            counts["approval_tasks"] = delete_in("asset_approval_task", "instance_id", inst_ids)
            counts["approval_events"] = delete_in("asset_approval_event", "instance_id", inst_ids)
            counts["approval_instances"] = delete_in("asset_approval_instance", "instance_id", inst_ids)
            holders = ",".join(["%s"] * len(loan_ids))
            counts["occupancy"] = self.db_exec(
                "delete from asset_device_occupancy where source_type='LOAN'"
                f" and source_id in ({holders})", loan_ids)
            counts["events"] = delete_in("asset_use_event", "biz_id", loan_ids)
            counts["extensions"] = delete_in("asset_loan_extension", "loan_id", loan_ids)
            counts["handovers"] = delete_in("asset_loan_handover", "loan_id", loan_ids)
            counts["inspections"] = delete_in("asset_loan_return_inspection", "loan_id", loan_ids)
            counts["documents"] = delete_in("asset_loan_document", "loan_id", loan_ids)
            counts["loans"] = delete_in("asset_loan", "loan_id", loan_ids)
        if reservation_ids:
            holders = ",".join(["%s"] * len(reservation_ids))
            counts["reservation_occupancy"] = self.db_exec(
                "delete from asset_device_occupancy where source_type='RESERVATION'"
                f" and source_id in ({holders})", reservation_ids)
            counts["reservation_events"] = self.db_exec(
                "delete from asset_use_event where biz_type='RESERVATION'"
                f" and biz_id in ({holders})", reservation_ids)
            counts["reservations"] = delete_in("asset_device_reservation", "reservation_id", reservation_ids)
        if device_ids:
            counts["restriction"] = delete_in("asset_device_restriction", "device_id", device_ids)
            counts["device_occupancy"] = delete_in("asset_device_occupancy", "device_id", device_ids)
            counts["custody"] = delete_in("asset_device_custody", "device_id", device_ids)
            counts["documents_device"] = delete_in("asset_device_document", "device_id", device_ids)
            counts["devices"] = delete_in("asset_device", "device_id", device_ids)
        # 命令回执（幂等键）：按 mark 前缀删，避免残留把下一轮同键判成重放
        try:
            counts["receipts"] = self.db_exec(
                "delete from asset_command_receipt where idempotency_key like %s", (like,))
        except Exception:  # noqa: BLE001
            counts["receipts"] = -1
        # 崩溃残留清扫：只扫「本前缀 + 30 分钟前创建」的行，避免误删同时运行的同类探针夹具
        counts["staleSweep"] = self.sweep_stale()
        counts["after"] = self.mark_counts()
        return counts

    def sweep_stale(self, minutes: int = 30) -> dict:
        prefix = "AI_AUTO_TEST_AREDESIGN_A19UI%"
        swept: dict = {}
        device_ids = [int(r["device_id"]) for r in self.db(
            "select device_id from asset_device where asset_code like %s"
            " and create_time < (now() - interval %s minute)", (prefix, minutes))]
        if device_ids:
            holders = ",".join(["%s"] * len(device_ids))
            for table in ("asset_device_restriction", "asset_device_occupancy",
                          "asset_device_custody", "asset_device_document"):
                swept[table] = self.db_exec(
                    f"delete from {table} where device_id in ({holders})", device_ids)
            swept["devices"] = self.db_exec(
                f"delete from asset_device where device_id in ({holders})", device_ids)
        loan_ids = [int(r["loan_id"]) for r in self.db(
            "select loan_id from asset_loan where purpose like %s"
            " and create_time < (now() - interval %s minute)", (prefix, minutes))]
        if loan_ids:
            holders = ",".join(["%s"] * len(loan_ids))
            inst_ids = [int(r["instance_id"]) for r in self.db(
                "select instance_id from asset_approval_instance where business_type='LOAN'"
                f" and business_id in ({holders})", loan_ids)]
            if inst_ids:
                inst_holders = ",".join(["%s"] * len(inst_ids))
                swept["approval_tasks"] = self.db_exec(
                    f"delete from asset_approval_task where instance_id in ({inst_holders})", inst_ids)
                swept["approval_events"] = self.db_exec(
                    f"delete from asset_approval_event where instance_id in ({inst_holders})", inst_ids)
                swept["approval_instances"] = self.db_exec(
                    f"delete from asset_approval_instance where instance_id in ({inst_holders})", inst_ids)
            swept["occupancy"] = self.db_exec(
                "delete from asset_device_occupancy where source_type='LOAN'"
                f" and source_id in ({holders})", loan_ids)
            swept["events"] = self.db_exec(
                f"delete from asset_use_event where biz_type='LOAN' and biz_id in ({holders})", loan_ids)
            for table in ("asset_loan_extension", "asset_loan_handover",
                          "asset_loan_return_inspection", "asset_loan_document"):
                swept[table] = self.db_exec(
                    f"delete from {table} where loan_id in ({holders})", loan_ids)
            swept["loans"] = self.db_exec(
                f"delete from asset_loan where loan_id in ({holders})", loan_ids)
        swept["remainingDevices"] = int(self.scalar(
            "select count(*) from asset_device where asset_code like %s", (prefix,)) or 0)
        return swept

    # ================================================================ 流程 A：跨院
    def stage_fixtures(self) -> None:
        self.begin("X0", "夹具：历史补录 3 台设备 + 开放范围 + 候选可见性（API 前置）")
        try:
            lab = self.pick_lab()
            self.ids["lab"] = lab
            self.note("lab", lab)
            self.check("lab_manager01 名下实验室存在", bool(lab), "lab 行", lab)

            devices = []
            for seq, label in (("D1", "A19UI 跨院夹具设备"), ("D2", "A19UI 超期夹具设备"),
                               ("D3", "A19UI 驳回撤销夹具设备")):
                device_id = self.create_device(seq, int(lab["lab_id"]), label)
                devices.append(device_id)
            self.ids["devices"] = devices
            self.note("deviceIds", devices)

            rows = self.db(
                "select device_id, asset_code, lab_id, open_scope, device_status, custody_status"
                " from asset_device where asset_code like %s order by device_id", (MARK + "%",))
            self.check("3 台夹具设备已建档", len(rows) == 3, 3, len(rows),
                       [r["asset_code"] for r in rows])
            for row in rows:
                scope_status, scope_body = self.open_scope(int(row["device_id"]))
                self.check(f"开放范围改为 UNIVERSITY（{row['asset_code']}）",
                           scope_status == 200 and scope_body.get("code") == 200,
                           "HTTP 200 / code 200",
                           f"HTTP {scope_status} {scope_body.get('msg')}")
            open_rows = self.db(
                "select device_id, open_scope from asset_device where asset_code like %s",
                (MARK + "%",))
            self.check("3 台设备 open_scope=UNIVERSITY",
                       all(r["open_scope"] == "UNIVERSITY" for r in open_rows),
                       "UNIVERSITY",
                       [r["open_scope"] for r in open_rows])

            # 候选接口：teacher102 应能看见 D1（跨院），teacher01 能看见 D3（同院）
            for alias, device_id in (("teacher102", devices[0]), ("teacher01", devices[2])):
                code = self.scalar("select asset_code from asset_device where device_id=%s", (device_id,))
                status, body = self.api(alias, "GET", "/asset/loans/available-devices",
                                        params={"keyword": code})
                data = body.get("data") or []
                hit = next((item for item in data if int(item.get("deviceId")) == device_id), None)
                self.check(f"{alias} 的借用候选中包含 {code}",
                           status == 200 and body.get("code") == 200 and hit is not None,
                           "候选命中", {"http": status, "hit": hit})
            self.shot(self.page("teacher102"), "X0", "fixtures-candidate")
        except Exception as error:  # noqa: BLE001
            self.fail_current(error)
        else:
            self.end()

    def _create_loan_ui(self, alias: str, device_id: int, purpose: str,
                        borrow: datetime, due: datetime) -> None:
        """页面上真点：申请借用 → 选设备（远程下拉逐字键入）→ 用途/时间 → 提交。"""
        code = self.scalar("select asset_code from asset_device where device_id=%s", (device_id,))
        page = self.goto(alias, "/asset/loan", wait_testid="loan-page")
        self.click(page, '[data-testid="loan-create"]')
        page.wait_for_selector('[data-testid="loan-create-form"]', timeout=20000)
        self.settle(page)

        # 先填时间：候选接口按时间窗筛占用
        got_borrow = self.fill_datetime(page, "loan-create-borrow-time", fmt_dt(borrow))
        got_due = self.fill_datetime(page, "loan-create-return-time", fmt_dt(due))
        self.check("计划借出时间已填入", got_borrow == fmt_dt(borrow), fmt_dt(borrow), got_borrow)
        self.check("预计归还时间已填入", got_due == fmt_dt(due), fmt_dt(due), got_due)

        self.select_remote(page, "loan-create-device", str(code), match=code)
        selected = (page.locator('[data-testid="loan-create-device"]').first.inner_text() or "")
        self.check("设备已选中（下拉显示资产编码）", code in selected, code, selected[:200])
        self.fill_field(page, "loan-create-purpose", purpose)
        self.shot(page, self.current["id"], "create-form-filled")
        self.click(page, '[data-testid="loan-create-submit"]')
        self.wait_dialog_closed(page, "loan-create-form", timeout=25000)

    def _loan_by_purpose(self, purpose: str) -> dict:
        rows = self.db(
            "select loan_id, loan_code, loan_status, version from asset_loan"
            " where purpose=%s order by loan_id desc limit 1", (purpose,))
        return rows[0] if rows else {}

    def node_on_detail(self, alias: str, loan_id: int) -> str:
        page = self.goto(alias, f"/asset/loan-detail/{loan_id}", wait_testid="loan-detail-page")
        loc = page.locator('[data-testid="loan-approval-node"]').first
        loc.wait_for(state="visible", timeout=20000)
        return (loc.get_attribute("data-node") or "").strip()

    def _approve_ui(self, alias: str, loan_code: str, comment: str,
                    approve: bool = True, expect_node: str | None = None) -> dict:
        page = self.goto(alias, "/asset/loan", wait_testid="loan-page")
        self.search_loan(page, loan_code)
        row = self.row(page, loan_code)
        status_text = row.locator('[data-testid="loan-status"]').inner_text().strip()
        button = row.locator('[data-testid="loan-row-approve"]')
        self.check("行内出现「审批」按钮", button.count() == 1, 1, button.count())
        button.first.click()
        page.wait_for_selector('[data-testid="loan-decision-form"]', timeout=20000)
        self.settle(page)
        node_text = page.locator('[data-testid="loan-decision-node"]').first.inner_text().strip()
        if node_text in ("", "—"):
            self.observe(
                "A19-UI-01",
                "列表行内「审批」弹窗的当前审批节点显示为空（—）",
                "index.vue 只给 loan-decision-dialog 传 row/version，没有传 approval；列表 SQL 也不返回"
                " approvalNodeCode，于是 nodeName 兜底为 —，弹窗标题变成「借用审批（—）」。"
                "详情页 [data-testid=loan-approval-node] 正常显示 FROM_LAB/FROM_COLLEGE，"
                "服务端节点判定也正确，只是列表入口看不到当前节点。")
        radio = ('[data-testid="loan-decision-decision"] .el-radio:nth-child(1)' if approve
                 else '[data-testid="loan-decision-decision"] .el-radio:nth-child(2)')
        page.locator(radio).first.click()
        self.fill_field(page, "loan-decision-comment", comment)
        self.shot(page, self.current["id"], f"decision-{'approve' if approve else 'reject'}")
        page.locator('[data-testid="loan-decision-submit"]').first.click()
        self.wait_dialog_closed(page, "loan-decision-form", timeout=25000)
        return {"rowStatusBefore": status_text, "dialogNodeText": node_text}

    def _decide_extension_ui(self, alias: str, loan_id: int, loan_code: str, stage_label: str,
                             comment: str, approve: bool = True) -> dict:
        page = self.goto(alias, "/asset/loan", wait_testid="loan-page")
        self.search_loan(page, loan_code)
        btn = self.row_button(page, loan_code, "loan-row-extend-decide")
        self.check("行内出现「续借决定」按钮", btn.count() == 1, 1, btn.count())
        btn.first.click()
        page.wait_for_selector('[data-testid="loan-extension-form"]', timeout=25000)
        self.settle(page)
        stage = self.text_of(page, '[data-testid="loan-extension-stage"]')
        self.check(f"续借对话框层级=「{stage_label}」", stage_label in stage, stage_label, stage)
        radio = ('[data-testid="loan-extension-decision"] .el-radio:nth-child(1)' if approve
                 else '[data-testid="loan-extension-decision"] .el-radio:nth-child(2)')
        page.locator(radio).first.click()
        self.fill_field(page, "loan-extension-comment", comment)
        self.shot(page, self.current["id"], f"extension-{'approve' if approve else 'reject'}")

        def snapshot():
            rows = self.extension_rows(loan_id)
            if not rows:
                return None
            return (rows[0].get("status"), rows[0].get("route_stage"))

        before = snapshot()
        page.locator('[data-testid="loan-extension-submit"]').first.click()
        deadline = time.time() + 25
        error_text = ""
        after = before
        while time.time() < deadline:
            if self.visible(page, '[data-testid="loan-extension-error"]'):
                error_text = self.text_of(page, '[data-testid="loan-extension-error"]')
                break
            after = snapshot()
            if after and after != before:
                break
            page.wait_for_timeout(250)
        # 详情页深链 action=extension-decide 在 load() 里会重新弹出（非最后一级仍 SUBMITTED）。
        # 这里记录并通过 Escape 关闭，避免挡住下一步；这是 UI 观察项，不是业务失败。
        page.wait_for_timeout(700)
        reopened = self.visible(page, '[data-testid="loan-extension-form"]')
        if reopened:
            self.observe(
                "A19-UI-02",
                "续借决定成功后详情页再次自动弹出续借对话框（非最后一级）",
                "detail.vue 的 load() 每次都按 route.query.action='extension-decide' 找 SUBMITTED 续借单并"
                " openExtensionDecide()；提交成功后 done→load()，续借单仍是 SUBMITTED（已推进到下一层级），"
                "于是弹窗重新出现。服务端会按节点候选人拒绝重复决定，不会产生脏数据，但页面会误导操作者。")
            page.keyboard.press("Escape")
            page.wait_for_timeout(400)
        if error_text:
            self.check("续借决定提交成功", False, "无错误提示", error_text)
        else:
            self.check("续借决定已落库（状态/层级变化）", after != before, {"before": before},
                       {"after": after})
        return {"stage": stage, "dialogReopened": reopened, "before": before, "after": after}

    def stage_cross(self) -> None:
        lab = self.ids.get("lab") or self.pick_lab()
        device_id = (self.ids.get("devices") or [None])[0]
        u_teacher = self.uid("teacher102")
        u_lab = self.uid("lab_manager01")
        u_appr = self.uid("appr101")
        now = datetime.now().replace(microsecond=0)
        borrow = (now + timedelta(days=3)).replace(hour=9, minute=0, second=0)
        due = (now + timedelta(days=6)).replace(hour=18, minute=0, second=0)
        purpose = f"{MARK} A19UI 跨院借用：信息学院设备·机械学院使用"

        # ---------------- X1 申请
        self.begin("X1", "跨院申请：teacher102 页面表单（选设备/用途/时间）")
        try:
            self._create_loan_ui("teacher102", device_id, purpose, borrow, due)
            loan = self._loan_by_purpose(purpose)
            self.ids["cross_loan"] = int(loan.get("loan_id") or 0)
            self.ids["cross_code"] = loan.get("loan_code")
            self.check("借用单已落库", bool(loan), "一行", loan)
            row = self.loan_row(int(loan["loan_id"]))
            self.check("初始状态 SUBMITTED", row.get("loan_status") == "SUBMITTED",
                       "SUBMITTED", row.get("loan_status"))
            self.check("范围由服务端判为跨院", row.get("borrow_scope") == "INTERNAL_CROSS_COLLEGE",
                       "INTERNAL_CROSS_COLLEGE", row.get("borrow_scope"))
            self.check("借用人=teacher102", int(row.get("borrower_user_id") or 0) == u_teacher,
                       u_teacher, row.get("borrower_user_id"))
            self.check("借用人类型=INTERNAL", row.get("borrower_kind") == "INTERNAL",
                       "INTERNAL", row.get("borrower_kind"))
            self.check("审批实例已建立", bool(row.get("approval_instance_id")), "instanceId",
                       row.get("approval_instance_id"))
            self.check("当前节点 FROM_LAB", self.pending_node(int(loan["loan_id"])) == "FROM_LAB",
                       "FROM_LAB", self.pending_node(int(loan["loan_id"])))
            self.check("审批前无实物占用", self.active_occ(int(loan["loan_id"])) == 0, 0,
                       self.active_occ(int(loan["loan_id"])))
            status, data = self.detail_api("teacher102", int(loan["loan_id"]))
            loan_data = data.get("loan") or {}
            self.check("详情接口可读且状态一致",
                       status == 200 and loan_data.get("status") == "SUBMITTED",
                       "HTTP200/SUBMITTED", {"http": status, "status": loan_data.get("status")})
            self.check("借用人 allowedActions 含 CANCEL、不含 APPROVE",
                       "CANCEL" in (data.get("allowedActions") or [])
                       and "APPROVE" not in (data.get("allowedActions") or []),
                       ["CANCEL"], data.get("allowedActions"))
            page = self.goto("teacher102", "/asset/loan", wait_testid="loan-page")
            self.search_loan(page, loan["loan_code"])
            self.check("列表行状态徽标=待审批",
                       self.row(page, loan["loan_code"]).locator('[data-testid="loan-status"]')
                       .inner_text().strip() == "待审批",
                       "待审批",
                       self.row(page, loan["loan_code"]).locator('[data-testid="loan-status"]')
                       .inner_text().strip())
            self.shot(page, "X1", "cross-submitted")
        except Exception as error:  # noqa: BLE001
            self.fail_current(error)
        else:
            self.end()

        loan_id = self.ids.get("cross_loan")
        loan_code = self.ids.get("cross_code")
        if not loan_id:
            for sid, title in (("X2", "实验室审批"), ("X3", "学院审批与越权"), ("X4", "经办交出"),
                               ("X5", "借用人确认收到"), ("X6", "续借申请"),
                               ("X7", "续借实验室审批"), ("X8", "续借学院审批"),
                               ("X9", "预约冲突被拒"), ("X10", "申请归还"),
                               ("X11", "归还核验"), ("X12", "详情页终态证据")):
                self.begin(sid, title)
                self.skip("前置步骤 X1 未产生借用单")
            return

        # ---------------- X2 实验室审批
        self.begin("X2", "实验室审批：lab_manager01 行内「审批」")
        try:
            node_code = self.node_on_detail("lab_manager01", loan_id)
            self.check("详情页显示当前节点 FROM_LAB（实验室负责人审批）",
                       node_code == "FROM_LAB", "FROM_LAB", node_code)
            info = self._approve_ui("lab_manager01", loan_code, f"{MARK} 实验室同意：跨院联合实验")
            self.note("dialogNodeText", info.get("dialogNodeText"))
            row = self.loan_row(loan_id)
            self.check("状态推进为 PENDING_COLLEGE", row.get("loan_status") == "PENDING_COLLEGE",
                       "PENDING_COLLEGE", row.get("loan_status"))
            self.check("下一节点 FROM_COLLEGE", self.pending_node(loan_id) == "FROM_COLLEGE",
                       "FROM_COLLEGE", self.pending_node(loan_id))
            decided = int(self.scalar(
                "select count(*) from asset_approval_task t join asset_loan l"
                " on l.approval_instance_id=t.instance_id where l.loan_id=%s"
                " and t.node_code='FROM_LAB' and t.status='APPROVED' and t.decided_by=%s",
                (loan_id, u_lab)) or 0)
            self.check("实验室节点由 lab_manager01 决定", decided == 1, 1, decided)
            self.check("学院通过前仍无占用", self.active_occ(loan_id) == 0, 0, self.active_occ(loan_id))
            page = self.goto("lab_manager01", "/asset/loan", wait_testid="loan-page")
            self.search_loan(page, loan_code)
            row_status = self.row(page, loan_code).locator('[data-testid="loan-status"]').inner_text().strip()
            self.check("列表行状态=待学院审批，且本人已无审批按钮",
                       row_status == "待学院审批"
                       and self.row_button(page, loan_code, "loan-row-approve").count() == 0,
                       "待学院审批/无按钮", row_status)
            self.shot(page, "X2", "cross-pending-college")
            self.note("dialogNodeText", info.get("dialogNodeText"))
        except Exception as error:  # noqa: BLE001
            self.fail_current(error)
        else:
            self.end()

        # ---------------- X3 越权（appr102）→ 学院审批（appr101）
        self.begin("X3", "学院审批：appr102 越权被拒（403/404）→ appr101 通过")
        try:
            bad_detail = self.api("appr102", "GET", f"/asset/loans/{loan_id}")
            self.check("appr102 读学院 1 单据被拒（403/404）",
                       bad_detail[0] in (403, 404), "403 或 404", bad_detail[0])
            version = int(self.loan_row(loan_id).get("version") or 1)
            bad_approve = self.api("appr102", "POST", f"/asset/loans/{loan_id}/approve",
                                   {"decision": "APPROVE", "comment": f"{MARK} 越权尝试",
                                    "version": version,
                                    "idempotencyKey": f"{MARK}-wrong-{secrets.token_hex(3)}"})
            self.check("appr102 审批被拒（403/404/409）",
                       bad_approve[0] in (403, 404, 409), "403/404/409",
                       {"http": bad_approve[0], "msg": bad_approve[1].get("msg")})
            self.note("appr102Detail", {"http": bad_detail[0], "msg": bad_detail[1].get("msg")})
            self.note("appr102Approve", {"http": bad_approve[0], "msg": bad_approve[1].get("msg")})

            page = self.goto("appr102", f"/asset/loan-detail/{loan_id}")
            page.wait_for_timeout(1500)
            approve_buttons = self.count(page, '[data-testid="loan-detail-approve"]')
            error_alert = self.visible(page, '[data-testid="loan-detail-error"]')
            self.check("appr102 详情页无审批按钮", approve_buttons == 0, "0 个", approve_buttons)
            self.check("appr102 详情页显示读取失败提示", error_alert, "错误提示可见", error_alert)
            self.shot(page, "X3", "appr102-denied")

            node_code = self.node_on_detail("appr101", loan_id)
            self.check("详情页显示当前节点 FROM_COLLEGE（学院审批）",
                       node_code == "FROM_COLLEGE", "FROM_COLLEGE", node_code)
            info = self._approve_ui("appr101", loan_code, f"{MARK} 学院同意（调入学院）")
            row = self.loan_row(loan_id)
            self.check("状态推进为 APPROVED", row.get("loan_status") == "APPROVED",
                       "APPROVED", row.get("loan_status"))
            self.check("学院审批人=appr101",
                       int(row.get("college_approved_by") or 0) == u_appr,
                       u_appr, row.get("college_approved_by"))
            self.check("批准后建立 1 条 ACTIVE 实物占用", self.active_occ(loan_id) == 1, 1,
                       self.active_occ(loan_id))
            self.check("实例节点数=2（实验室+学院）", self.node_count(loan_id) == 2, 2,
                       self.node_count(loan_id))
            page = self.goto("appr101", "/asset/loan", wait_testid="loan-page")
            self.search_loan(page, loan_code)
            row_status = self.row(page, loan_code).locator('[data-testid="loan-status"]').inner_text().strip()
            self.check("列表行状态=已批准（待经办交出）", row_status == "已批准（待经办交出）",
                       "已批准（待经办交出）", row_status)
            self.shot(page, "X3", "cross-approved")
            self.note("dialogNodeText", info.get("dialogNodeText"))
        except Exception as error:  # noqa: BLE001
            self.fail_current(error)
        else:
            self.end()

        # ---------------- X4 经办交出
        self.begin("X4", "经办交出：clerk101 交出页（配件/说明）")
        try:
            page = self.goto("clerk101", f"/asset/handover?loanId={loan_id}",
                             wait_testid="loan-handover-page")
            page.wait_for_selector('[data-testid="loan-handover-form"]', timeout=25000)
            self.settle(page)
            self.check("交出页范围显示=跨院",
                       self.text_of(page, '[data-testid="loan-handover-scope"]') == "跨院",
                       "跨院", self.text_of(page, '[data-testid="loan-handover-scope"]'))
            self.fill_field(page, "loan-handover-accessories", f"{MARK} 配件齐全（电源/线缆/探头）")
            self.fill_field(page, "loan-handover-note", f"{MARK} 外观完好，交接于实验室")
            self.shot(page, "X4", "handover-form")
            page.locator('[data-testid="loan-handover-submit"]').first.click()
            self.wait_dialog_closed(page, "loan-handover-form", timeout=25000)
            row = self.loan_row(loan_id)
            self.check("状态=HANDOVER_PENDING", row.get("loan_status") == "HANDOVER_PENDING",
                       "HANDOVER_PENDING", row.get("loan_status"))
            self.check("领取人=借用人本人", int(row.get("recipient_user_id") or 0) == u_teacher,
                       u_teacher, row.get("recipient_user_id"))
            self.check("交出人已记录",
                       int(row.get("handover_by_user_id") or 0) == self.uid("clerk101"),
                       self.uid("clerk101"), row.get("handover_by_user_id"))
            self.check("交出后占用仍 ACTIVE", self.active_occ(loan_id) == 1, 1, self.active_occ(loan_id))
            self.check("写出一条 HANDOVER 事件", self.event_count(loan_id, "HANDOVER") == 1, 1,
                       self.event_count(loan_id, "HANDOVER"))
        except Exception as error:  # noqa: BLE001
            self.fail_current(error)
        else:
            self.end()

        # ---------------- X5 借用人确认收到
        self.begin("X5", "借用人本人：teacher102 行内「确认收到」")
        try:
            page = self.goto("teacher102", "/asset/loan", wait_testid="loan-page")
            self.search_loan(page, loan_code)
            btn = self.row_button(page, loan_code, "loan-row-receive")
            self.check("行内出现「确认收到」按钮", btn.count() == 1, 1, btn.count())
            btn.first.click()
            page.wait_for_selector('[data-testid="loan-receive-form"]', timeout=20000)
            self.settle(page)
            page.locator('[data-testid="loan-receive-decision"] .el-radio:nth-child(1)').first.click()
            self.fill_field(page, "loan-receive-comment", f"{MARK} 本人已领取")
            self.shot(page, "X5", "receive-dialog")
            page.locator('[data-testid="loan-receive-submit"]').first.click()
            self.wait_dialog_closed(page, "loan-receive-form", timeout=25000)
            row = self.loan_row(loan_id)
            self.check("状态=BORROWED", row.get("loan_status") == "BORROWED",
                       "BORROWED", row.get("loan_status"))
            self.check("receive_time 已写入", bool(row.get("receive_time")), "非空",
                       row.get("receive_time"))
            self.check("RECEIVE 事件 1 条", self.event_count(loan_id, "RECEIVE") == 1, 1,
                       self.event_count(loan_id, "RECEIVE"))
            page = self.goto("teacher102", f"/asset/loan-detail/{loan_id}", wait_testid="loan-detail-page")
            self.check("详情状态标签=借用中",
                       "借用中" in self.text_of(page, '[data-testid="loan-detail-status"]'),
                       "借用中", self.text_of(page, '[data-testid="loan-detail-status"]'))
            self.shot(page, "X5", "detail-borrowed", full=True)
        except Exception as error:  # noqa: BLE001
            self.fail_current(error)
        else:
            self.end()

        # ---------------- X6 续借申请
        self.begin("X6", "续借申请：teacher102 行内「申请续借」7 天")
        try:
            due_before = self.loan_row(loan_id).get("expected_return_time")
            page = self.goto("teacher102", "/asset/loan", wait_testid="loan-page")
            self.search_loan(page, loan_code)
            btn = self.row_button(page, loan_code, "loan-row-extend")
            self.check("行内出现「申请续借」按钮", btn.count() == 1, 1, btn.count())
            btn.first.click()
            page.wait_for_selector('[data-testid="loan-extension-form"]', timeout=20000)
            self.settle(page)
            days_input = page.locator('[data-testid="loan-extension-days"] input').first
            days_input.fill("7")
            days_input.blur()
            self.fill_field(page, "loan-extension-reason", f"{MARK} 实验周期延长，申请续借 7 天")
            self.shot(page, "X6", "extension-request")
            page.locator('[data-testid="loan-extension-submit"]').first.click()
            self.wait_dialog_closed(page, "loan-extension-form", timeout=25000)
            rows = self.extension_rows(loan_id)
            self.check("生成 1 条续借申请", len(rows) == 1, 1, len(rows))
            ext = rows[0] if rows else {}
            self.check("续借状态=SUBMITTED", ext.get("status") == "SUBMITTED", "SUBMITTED",
                       ext.get("status"))
            self.check("首层=LAB", ext.get("route_stage") == "LAB", "LAB", ext.get("route_stage"))
            self.check("原到期日冻结在 extension.original_due_time",
                       ext.get("original_due_time") == due_before,
                       due_before, ext.get("original_due_time"))
            self.check("申请阶段不改借用单到期日",
                       self.loan_row(loan_id).get("expected_return_time") == due_before,
                       due_before, self.loan_row(loan_id).get("expected_return_time"))
            self.ids["extension_id"] = int(ext.get("extension_id") or 0)
            self.ids["due_before_ext"] = due_before
        except Exception as error:  # noqa: BLE001
            self.fail_current(error)
        else:
            self.end()

        # ---------------- X7 续借实验室审批
        self.begin("X7", "续借实验室审批：lab_manager01 续借决定（LAB→COLLEGE）")
        try:
            info = self._decide_extension_ui("lab_manager01", loan_id, loan_code, "实验室负责人",
                                             f"{MARK} 实验室同意续借")
            self.note("extensionDecision", info)
            ext = self.extension_rows(loan_id)[0]
            self.check("续借层级推进到 COLLEGE", ext.get("route_stage") == "COLLEGE", "COLLEGE",
                       ext.get("route_stage"))
            self.check("续借仍未终态", ext.get("status") == "SUBMITTED", "SUBMITTED",
                       ext.get("status"))
            self.check("到期日仍冻结",
                       self.loan_row(loan_id).get("expected_return_time") == self.ids["due_before_ext"],
                       self.ids["due_before_ext"],
                       self.loan_row(loan_id).get("expected_return_time"))
        except Exception as error:  # noqa: BLE001
            self.fail_current(error)
        else:
            self.end()

        # ---------------- X8 续借学院审批
        self.begin("X8", "续借学院审批：appr101 批准 → 到期日顺延")
        try:
            info = self._decide_extension_ui("appr101", loan_id, loan_code, "学院审批人",
                                             f"{MARK} 学院同意续借")
            self.note("extensionDecision", info)
            ext = self.extension_rows(loan_id)[0]
            self.check("续借终态=APPROVED", ext.get("status") == "APPROVED", "APPROVED",
                       ext.get("status"))
            due_after = self.loan_row(loan_id).get("expected_return_time")
            self.check("到期日顺延 7 天",
                       due_after == self.ids["due_before_ext"] + timedelta(days=7),
                       self.ids["due_before_ext"] + timedelta(days=7), due_after)
            occ = self.db("select plan_end, occupancy_status from asset_device_occupancy"
                          " where source_type='LOAN' and source_id=%s order by occupancy_id desc limit 1",
                          (loan_id,))
            self.check("占用窗口同步顺延", bool(occ) and occ[0]["plan_end"] == due_after,
                       due_after, occ[0] if occ else None)
            self.ids["due_after_ext"] = due_after
        except Exception as error:  # noqa: BLE001
            self.fail_current(error)
        else:
            self.end()

        # ---------------- X9 预约冲突
        self.begin("X9", "续借冲突：后续预约占用 → 再次续借被拒")
        try:
            due_after = self.ids["due_after_ext"]
            res_start = due_after + timedelta(hours=2)
            res_end = due_after + timedelta(days=1, hours=2)
            res_purpose = f"{MARK} A19UI 续借冲突预约（夹具前置）"
            rid = self.create_reservation("student01", device_id, res_purpose, res_start, res_end)
            self.ids["reservation"] = rid
            approve_status, approve_body = self.approve_reservation(rid)
            self.check("冲突预约已被实验室批准（建立预约占用）",
                       approve_status == 200 and approve_body.get("code") == 200,
                       "HTTP200", {"http": approve_status, "msg": approve_body.get("msg")})
            occ = self.db("select count(*) n from asset_device_occupancy where source_type='RESERVATION'"
                          " and source_id=%s and occupancy_status='ACTIVE'", (rid,))
            self.check("预约占用 ACTIVE", int(occ[0]["n"]) == 1, 1, occ[0]["n"])

            ext_before = len(self.extension_rows(loan_id))
            page = self.goto("teacher102", "/asset/loan", wait_testid="loan-page")
            self.search_loan(page, loan_code)
            self.row_button(page, loan_code, "loan-row-extend").first.click()
            page.wait_for_selector('[data-testid="loan-extension-form"]', timeout=20000)
            self.settle(page)
            days_input = page.locator('[data-testid="loan-extension-days"] input').first
            days_input.fill("7")
            days_input.blur()
            self.fill_field(page, "loan-extension-reason", f"{MARK} 冲突续借（应被拒）")
            page.locator('[data-testid="loan-extension-submit"]').first.click()
            page.wait_for_selector('[data-testid="loan-extension-error"]', timeout=20000)
            err = self.text_of(page, '[data-testid="loan-extension-error"]')
            self.check("页面显示占用冲突错误", "占用" in err or "OCCUPIED" in err.upper(), "含占用",
                       err)
            self.check("未生成第 2 条续借申请", len(self.extension_rows(loan_id)) == ext_before,
                       ext_before, len(self.extension_rows(loan_id)))
            self.check("到期日未变",
                       self.loan_row(loan_id).get("expected_return_time") == due_after,
                       due_after, self.loan_row(loan_id).get("expected_return_time"))
            self.shot(page, "X9", "extension-conflict")
            page.keyboard.press("Escape")
            page.wait_for_timeout(400)
        except Exception as error:  # noqa: BLE001
            self.fail_current(error)
        else:
            self.end()

        # ---------------- X10 申请归还
        self.begin("X10", "申请归还：teacher102 归还页（占用不释放）")
        try:
            page = self.goto("teacher102", "/asset/loan", wait_testid="loan-page")
            self.search_loan(page, loan_code)
            btn = self.row_button(page, loan_code, "loan-row-return-request")
            self.check("行内出现「申请归还」按钮", btn.count() == 1, 1, btn.count())
            btn.first.click()
            page.wait_for_selector('[data-testid="loan-return-request-form"]', timeout=25000)
            self.settle(page)
            self.fill_field(page, "loan-return-request-note", f"{MARK} 实验结束，设备与配件齐全，申请归还")
            self.shot(page, "X10", "return-request")
            page.locator('[data-testid="loan-return-request-submit"]').first.click()
            self.wait_dialog_closed(page, "loan-return-request-form", timeout=25000)
            row = self.loan_row(loan_id)
            self.check("状态=RETURN_PENDING", row.get("loan_status") == "RETURN_PENDING",
                       "RETURN_PENDING", row.get("loan_status"))
            self.check("实际接收人=实验室负责人 lab_manager01",
                       int(row.get("return_receiver_user_id") or 0) == u_lab,
                       u_lab, row.get("return_receiver_user_id"))
            self.check("归还申请后占用仍 ACTIVE", self.active_occ(loan_id) == 1, 1,
                       self.active_occ(loan_id))
            insp = self.db("select inspection_status, receiver_user_id, physical_received"
                           " from asset_loan_return_inspection where loan_id=%s", (loan_id,))
            self.check("核验行 PENDING", bool(insp) and insp[0]["inspection_status"] == "PENDING",
                       "PENDING", insp[0] if insp else None)
        except Exception as error:  # noqa: BLE001
            self.fail_current(error)
        else:
            self.end()

        # ---------------- X11 归还核验
        self.begin("X11", "归还核验：lab_manager01 PASS → RETURNED + 释放占用")
        try:
            page = self.goto("lab_manager01", "/asset/loan", wait_testid="loan-page")
            self.search_loan(page, loan_code)
            btn = self.row_button(page, loan_code, "loan-row-return-receive")
            self.check("行内出现「归还核验」按钮", btn.count() == 1, 1, btn.count())
            btn.first.click()
            page.wait_for_selector('[data-testid="loan-return-receive-form"]', timeout=25000)
            self.settle(page)
            physical = self.text_of(page, '[data-testid="loan-return-receive-physical"]')
            self.check("实物已收到标签=是", "是" in physical, "是（释放占用）", physical)
            page.locator('[data-testid="loan-return-receive-decision"] .el-radio:nth-child(1)').first.click()
            self.fill_field(page, "loan-return-receive-accessories", f"{MARK} 配件齐全")
            self.fill_field(page, "loan-return-receive-condition", f"{MARK} 外观完好")
            self.shot(page, "X11", "return-receive")
            page.locator('[data-testid="loan-return-receive-submit"]').first.click()
            self.wait_dialog_closed(page, "loan-return-receive-form", timeout=25000)
            row = self.loan_row(loan_id)
            self.check("状态=RETURNED", row.get("loan_status") == "RETURNED", "RETURNED",
                       row.get("loan_status"))
            self.check("归还时间已写入", bool(row.get("return_received_at")), "非空",
                       row.get("return_received_at"))
            self.check("占用已释放", self.released_occ(loan_id) == 1 and self.active_occ(loan_id) == 0,
                       {"released": 1, "active": 0},
                       {"released": self.released_occ(loan_id), "active": self.active_occ(loan_id)})
            device = self.device_row(device_id)
            self.check("设备技术状态回 READY", device.get("service_status") == "READY", "READY",
                       device.get("service_status"))
            self.check("RETURN_RECEIVED 事件 1 条", self.event_count(loan_id, "RETURN_RECEIVED") == 1,
                       1, self.event_count(loan_id, "RETURN_RECEIVED"))
            insp = self.db("select inspection_status, physical_received from asset_loan_return_inspection"
                           " where loan_id=%s", (loan_id,))
            self.check("核验行 PASSED/实物已收",
                       bool(insp) and insp[0]["inspection_status"] == "PASSED"
                       and int(insp[0]["physical_received"] or 0) == 1,
                       {"status": "PASSED", "physical": 1}, insp[0] if insp else None)
        except Exception as error:  # noqa: BLE001
            self.fail_current(error)
        else:
            self.end()

        # ---------------- X12 详情页终态
        self.begin("X12", "详情页终态证据：teacher102 查看已归还单")
        try:
            page = self.goto("teacher102", f"/asset/loan-detail/{loan_id}", wait_testid="loan-detail-page")
            self.check("详情状态=已归还",
                       self.text_of(page, '[data-testid="loan-detail-status"]') == "已归还",
                       "已归还", self.text_of(page, '[data-testid="loan-detail-status"]'))
            self.check("详情范围=跨院",
                       self.text_of(page, '[data-testid="loan-detail-scope"]') == "跨院",
                       "跨院", self.text_of(page, '[data-testid="loan-detail-scope"]'))
            timeline = self.text_of(page, '[data-testid="loan-timeline"]')
            self.check("时间线含 CREATE/HANDOVER/RETURN_RECEIVED",
                       all(key in timeline for key in ("CREATE", "HANDOVER", "RETURN_RECEIVED")),
                       "CREATE/HANDOVER/RETURN_RECEIVED", timeline[:600])
            self.check("审批进度显示两节点",
                       self.count(page, '[data-testid="loan-approval-nodes"] .el-table__row') >= 2,
                       ">=2", self.count(page, '[data-testid="loan-approval-nodes"] .el-table__row'))
            self.shot(page, "X12", "detail-returned", full=True)
            self.scroll_to(page, '[data-testid="loan-timeline"]')
            self.shot(page, "X12", "detail-timeline")
        except Exception as error:  # noqa: BLE001
            self.fail_current(error)
        else:
            self.end()
    # ================================================================ 流程 B：校外
    def _policy_ui(self, enabled: bool) -> dict:
        """页面开关校外策略：返回切换前后的可见状态。"""
        page = self.goto("schclerk", "/asset/loan", wait_testid="loan-page")
        state_before = self.text_of(page, '[data-testid="loan-external-policy-state"]')
        toggle = page.locator('[data-testid="loan-external-policy-toggle"]')
        toggle_text = toggle.first.inner_text().strip() if toggle.count() else ""
        toggle.click()
        self.settle(page)
        deadline = time.time() + 15
        state_after = state_before
        while time.time() < deadline:
            state_after = self.text_of(page, '[data-testid="loan-external-policy-state"]')
            if ("已开启" if enabled else "已关闭") in state_after:
                break
            page.wait_for_timeout(300)
        return {"stateBefore": state_before, "toggleText": toggle_text, "stateAfter": state_after}

    def _external_form_state(self, alias: str) -> dict:
        page = self.goto(alias, "/asset/loan", wait_testid="loan-page")
        self.click(page, '[data-testid="loan-create"]')
        page.wait_for_selector('[data-testid="loan-create-form"]', timeout=20000)
        self.settle(page)
        switch = page.locator('[data-testid="loan-new-external"]').first
        disabled = switch.is_disabled()
        policy_alert = self.text_of(page, '[data-testid="loan-external-policy"]')
        page.keyboard.press("Escape")
        page.wait_for_timeout(500)
        return {"disabled": disabled, "policyAlert": policy_alert}

    def stage_external(self) -> None:
        lab = self.ids.get("lab") or self.pick_lab()
        device_id = (self.ids.get("devices") or [None, None])[1]
        u_teacher = self.uid("teacher01")
        u_sponsor = self.uid("lab_manager02")
        u_lab = self.uid("lab_manager01")
        u_clerk = self.uid("clerk101")
        u_appr = self.uid("appr101")
        u_school = self.uid("schappr")
        now = datetime.now().replace(microsecond=0)
        borrow = (now + timedelta(days=8)).replace(hour=9, minute=0, second=0)
        due = (now + timedelta(days=11)).replace(hour=18, minute=0, second=0)
        purpose = f"{MARK} A19UI 校外借用：第三方检测联合实验"
        org = f"{MARK} 校外检测中心"
        contact = f"A19UI联系人{secrets.token_hex(2)}"
        phone = "13900001234"
        id_no = "110101199003071234"

        # ---------------- E1 策略开关（页面）
        self.begin("E1", "校外策略：schclerk 页面开关 + 前后 UI 差异")
        try:
            # 前置：上一轮若把开关留在开启状态，先页面关回，保证「关闭→开启」的差异可观察
            page0 = self.goto("schclerk", "/asset/loan", wait_testid="loan-page")
            if "已开启" in self.text_of(page0, '[data-testid="loan-external-policy-state"]'):
                self._policy_ui(False)
                self.notes.append("开跑前校外策略为开启：已先页面关闭再验证开启流程")
            # schclerk 没有 asset:loan:add，打不开「申请借用」对话框；表单差异用 teacher01 观察
            before = self._external_form_state("teacher01")
            self.check("初始策略关闭：校外入口 disabled", before["disabled"] is True, True,
                       before["disabled"])
            self.check("关闭时策略提示可见", "关闭" in before["policyAlert"], "含「关闭」",
                       before["policyAlert"][:200])
            flip = self._policy_ui(True)
            self.check("页面开关后状态=已开启", "已开启" in flip["stateAfter"], "已开启",
                       flip["stateAfter"])
            self.note("policyFlip", flip)
            after = self._external_form_state("teacher01")
            self.check("开启后校外入口可用", after["disabled"] is False, False, after["disabled"])
            self.check("开启后策略提示可见", "已开启" in after["policyAlert"], "含「已开启」",
                       after["policyAlert"][:200])
            api_policy = self.policy()
            self.check("策略接口 enabled=true", api_policy.get("enabled") is True, True, api_policy)
            db_enabled = int(self.scalar(
                "select enabled from asset_loan_scope_policy where policy_key='EXTERNAL'") or 0)
            self.check("策略表 enabled=1", db_enabled == 1, 1, db_enabled)
            page = self.page("schclerk")
            self.shot(page, "E1", "policy-enabled")
        except Exception as error:  # noqa: BLE001
            self.fail_current(error)
        else:
            self.end()

        # ---------------- E2 校外申请
        self.begin("E2", "校外申请：teacher01 页面表单（单位/联系人/证件/担保人）")
        try:
            code = self.scalar("select asset_code from asset_device where device_id=%s", (device_id,))
            page = self.goto("teacher01", "/asset/loan", wait_testid="loan-page")
            self.click(page, '[data-testid="loan-create"]')
            page.wait_for_selector('[data-testid="loan-create-form"]', timeout=20000)
            self.settle(page)
            self.click(page, '[data-testid="loan-new-external"]')
            page.wait_for_selector('[data-testid="loan-create-org"]', timeout=15000)
            self.settle(page)
            self.check("切到校外后出现单位字段", self.count(page, '[data-testid="loan-create-org"]') == 1,
                       1, self.count(page, '[data-testid="loan-create-org"]'))
            self.fill_field(page, "loan-create-org", org)
            self.fill_field(page, "loan-create-contact", contact)
            self.fill_field(page, "loan-create-phone", phone)
            self.select_option(page, "loan-create-idtype", "身份证")
            self.fill_field(page, "loan-create-idno", id_no)
            # 担保人：远程下拉需要逐字键入；teacher01 可能没有 system:user:list，
            # 页面注释允许直接填用户 ID（allow-create）。
            self.select_remote(page, "loan-create-sponsor", str(u_sponsor), use_enter=True)
            sponsor_value = page.locator('[data-testid="loan-create-sponsor"] input').first.input_value()
            # teacher01 没有 system:user:list（实测 403），远程下拉无候选 -> 只能 allow-create 填用户ID；
            # 输入框显示由组件决定，业务口径以下单后的 sponsor_user_id 为准（见下方断言）。
            self.note("sponsorInputDisplay", sponsor_value)

            got_borrow = self.fill_datetime(page, "loan-create-borrow-time", fmt_dt(borrow))
            got_due = self.fill_datetime(page, "loan-create-return-time", fmt_dt(due))
            self.check("借出时间已填入", got_borrow == fmt_dt(borrow), fmt_dt(borrow), got_borrow)
            self.check("归还时间已填入", got_due == fmt_dt(due), fmt_dt(due), got_due)
            self.select_remote(page, "loan-create-device", str(code), match=code)
            self.fill_field(page, "loan-create-purpose", purpose)
            self.shot(page, "E2", "external-form")
            self.click(page, '[data-testid="loan-create-submit"]')
            self.wait_dialog_closed(page, "loan-create-form", timeout=25000)

            loan = self._loan_by_purpose(purpose)
            self.ids["ext_loan"] = int(loan.get("loan_id") or 0)
            self.ids["ext_code"] = loan.get("loan_code")
            self.check("借用单已落库", bool(loan), "一行", loan)
            row = self.loan_row(int(loan["loan_id"]))
            self.check("初始状态 SPONSOR_PENDING", row.get("loan_status") == "SPONSOR_PENDING",
                       "SPONSOR_PENDING", row.get("loan_status"))
            self.check("范围=EXTERNAL", row.get("borrow_scope") == "EXTERNAL", "EXTERNAL",
                       row.get("borrow_scope"))
            self.check("借用人类型=EXTERNAL", row.get("borrower_kind") == "EXTERNAL", "EXTERNAL",
                       row.get("borrower_kind"))
            self.check("经办人=teacher01", int(row.get("borrower_user_id") or 0) == u_teacher,
                       u_teacher, row.get("borrower_user_id"))
            self.check("校外借用人部门为空（不冒充校内部门）",
                       row.get("borrower_department_id") is None, None,
                       row.get("borrower_department_id"))
            self.check("担保人=lab_manager02", int(row.get("sponsor_user_id") or 0) == u_sponsor,
                       u_sponsor, row.get("sponsor_user_id"))
            self.check("担保确认前不建审批实例", row.get("approval_instance_id") is None, None,
                       row.get("approval_instance_id"))
            self.check("担保确认前无占用", self.active_occ(int(loan["loan_id"])) == 0, 0,
                       self.active_occ(int(loan["loan_id"])))
            status, data = self.detail_api("teacher01", int(loan["loan_id"]))
            external = data.get("external") or {}
            sponsor = data.get("sponsor") or {}
            self.check("详情返回校外信息（单位一致）", external.get("orgName") == org, org,
                       external.get("orgName"))
            self.check("详情证件号已脱敏", "*" in str(external.get("idNo")), "含 *",
                       external.get("idNo"))
            self.check("详情担保状态=未确认", sponsor.get("confirmed") is False, False,
                       sponsor.get("confirmed"))
            self.check("参保人本人无确认按钮（allowedActions）",
                       "SPONSOR_CONFIRM" not in (data.get("allowedActions") or []),
                       "不含 SPONSOR_CONFIRM", data.get("allowedActions"))
            self.shot(page, "E2", "external-submitted")
        except Exception as error:  # noqa: BLE001
            self.fail_current(error)
        else:
            self.end()

        loan_id = self.ids.get("ext_loan")
        loan_code = self.ids.get("ext_code")
        for sid, title in (("E3", "担保人本人确认"), ("E4", "实验室审批"), ("E5", "学院审批"),
                           ("E6", "校级审批"), ("E7", "校外交付出库"), ("E8", "详情页签收证据"),
                           ("E9", "担保人发起归还"), ("E10", "校外归还核验"),
                           ("E11", "关闭校外策略")):
            if loan_id:
                break
            self.begin(sid, title)
            self.skip("前置步骤 E2 未产生校外借用单")
        if not loan_id:
            return

        # ---------------- E3 担保人确认
        self.begin("E3", "担保人本人确认：lab_manager02 详情页（他人 403）")
        try:
            other = self.api("teacher01", "POST", f"/asset/loans/{loan_id}/sponsor-confirm",
                             {"decision": "APPROVE", "remark": f"{MARK} 申请人代确认（应被拒）",
                              "version": int(self.loan_row(loan_id).get("version") or 1),
                              "idempotencyKey": f"{MARK}-sp-other-{secrets.token_hex(3)}"})
            self.check("申请人代确认担保被拒（403）", other[0] == 403, 403,
                       {"http": other[0], "msg": other[1].get("msg")})
            third = self.api("appr101", "POST", f"/asset/loans/{loan_id}/sponsor-confirm",
                             {"decision": "APPROVE", "remark": f"{MARK} 第三人代确认（应被拒）",
                              "version": int(self.loan_row(loan_id).get("version") or 1),
                              "idempotencyKey": f"{MARK}-sp-third-{secrets.token_hex(3)}"})
            self.check("第三人代确认担保被拒（403）", third[0] == 403, 403,
                       {"http": third[0], "msg": third[1].get("msg")})

            page = self.goto("teacher01", f"/asset/loan-detail/{loan_id}", wait_testid="loan-detail-page")
            self.check("申请人详情页无「担保确认」按钮",
                       self.count(page, '[data-testid="loan-sponsor-confirm"]') == 0, 0,
                       self.count(page, '[data-testid="loan-sponsor-confirm"]'))
            self.shot(page, "E3", "applicant-no-sponsor-button")

            page = self.goto("lab_manager02", "/asset/loan", wait_testid="loan-page")
            self.search_loan(page, loan_code)
            self.row_button(page, loan_code, "loan-detail").first.click()
            page.wait_for_selector('[data-testid="loan-sponsor-card"]', timeout=25000)
            self.settle(page)
            self.check("担保人详情页出现担保卡", self.visible(page, '[data-testid="loan-sponsor-card"]'),
                       True, True)
            self.check("担保卡状态=待确认",
                       "PENDING" in (page.locator('[data-testid="loan-sponsor-status"]')
                                     .first.get_attribute("data-status") or ""),
                       "PENDING",
                       page.locator('[data-testid="loan-sponsor-status"]').first.get_attribute("data-status"))
            self.click(page, '[data-testid="loan-sponsor-confirm"]')
            page.wait_for_selector('[data-testid="loan-sponsor-form"]', timeout=20000)
            self.settle(page)
            page.locator('[data-testid="loan-sponsor-decision"] .el-radio:nth-child(1)').first.click()
            self.fill_field(page, "loan-sponsor-remark-input", f"{MARK} 本人知悉并担保")
            self.shot(page, "E3", "sponsor-form")
            page.locator('[data-testid="loan-sponsor-submit"]').first.click()
            self.wait_dialog_closed(page, "loan-sponsor-form", timeout=25000)
            row = self.loan_row(loan_id)
            self.check("状态=SUBMITTED", row.get("loan_status") == "SUBMITTED", "SUBMITTED",
                       row.get("loan_status"))
            self.check("sponsor_confirmed_at 已写入", bool(row.get("sponsor_confirmed_at")), "非空",
                       row.get("sponsor_confirmed_at"))
            self.check("审批实例建立（3 节点）", self.node_count(loan_id) == 3, 3,
                       self.node_count(loan_id))
            self.check("当前节点 FROM_LAB", self.pending_node(loan_id) == "FROM_LAB", "FROM_LAB",
                       self.pending_node(loan_id))
            status, data = self.detail_api("lab_manager02", loan_id)
            self.check("担保人详情看到已确认",
                       (data.get("sponsor") or {}).get("confirmed") is True, True,
                       (data.get("sponsor") or {}).get("confirmed"))
        except Exception as error:  # noqa: BLE001
            self.fail_current(error)
        else:
            self.end()

        # ---------------- E4-E6 三级审批
        for sid, alias, stage, target, node, uid, current_node in (
                ("E4", "lab_manager01", "实验室", "PENDING_COLLEGE", "FROM_COLLEGE", u_lab, "FROM_LAB"),
                ("E5", "appr101", "学院", "PENDING_SCHOOL", "SCHOOL", u_appr, "FROM_COLLEGE"),
                ("E6", "schappr", "校级", "APPROVED", None, u_school, "SCHOOL")):
            self.begin(sid, f"{stage}审批：{alias} 行内「审批」")
            try:
                node_code = self.node_on_detail(alias, loan_id)
                self.check(f"详情页显示当前节点 {current_node}", node_code == current_node,
                           current_node, node_code)
                info = self._approve_ui(alias, loan_code, f"{MARK} {stage}节点同意", approve=True)
                row = self.loan_row(loan_id)
                self.check(f"状态={target}", row.get("loan_status") == target, target,
                           row.get("loan_status"))
                if node:
                    self.check(f"下一节点={node}", self.pending_node(loan_id) == node, node,
                               self.pending_node(loan_id))
                if target == "APPROVED":
                    self.check("学院审批人=appr101",
                               int(row.get("college_approved_by") or 0) == u_appr, u_appr,
                               row.get("college_approved_by"))
                    self.check("校级审批人=schappr",
                               int(row.get("school_approved_by") or 0) == u_school, u_school,
                               row.get("school_approved_by"))
                    self.check("批准后占用 ACTIVE", self.active_occ(loan_id) == 1, 1,
                               self.active_occ(loan_id))
                page = self.goto(alias, "/asset/loan", wait_testid="loan-page")
                self.search_loan(page, loan_code)
                status_text = self.row(page, loan_code).locator(
                    '[data-testid="loan-status"]').inner_text().strip()
                expected_text = {"PENDING_COLLEGE": "待学院审批", "PENDING_SCHOOL": "待校级审批",
                                 "APPROVED": "已批准（待经办交出）"}[target]
                self.check(f"列表行状态={expected_text}", status_text == expected_text,
                           expected_text, status_text)
                self.shot(page, sid, f"ext-{target.lower()}")
                self.note("dialogNodeText", info.get("dialogNodeText"))
            except Exception as error:  # noqa: BLE001
                self.fail_current(error)
            else:
                self.end()

        # ---------------- E7 校外交付
        self.begin("E7", "校外交付出库：clerk101 交出页登记签收依据与实物签收人")
        try:
            receipt_no = f"{MARK}-RECEIPT-{secrets.token_hex(2)}"
            page = self.goto("clerk101", f"/asset/handover?loanId={loan_id}",
                             wait_testid="loan-handover-page")
            page.wait_for_selector('[data-testid="loan-handover-form"]', timeout=25000)
            self.settle(page)
            self.check("校外提示可见（无账号、登记签收依据）",
                       self.visible(page, '[data-testid="loan-handover-external-hint"]'), True, True)
            self.check("交出页范围显示=校外",
                       self.text_of(page, '[data-testid="loan-handover-scope"]') == "校外",
                       "校外", self.text_of(page, '[data-testid="loan-handover-scope"]'))
            self.fill_field(page, "loan-external-receiver", contact)
            self.select_option(page, "loan-receipt-type", "纸质签收单")
            self.fill_field(page, "loan-receipt-no", receipt_no)
            self.fill_field(page, "loan-handover-receipt", f"{MARK} 校外单位盖章签收")
            self.fill_field(page, "loan-handover-accessories", f"{MARK} 配件齐全")
            self.fill_field(page, "loan-handover-note", f"{MARK} 外观完好，交付校外联系人")
            self.shot(page, "E7", "external-handover-form")
            page.locator('[data-testid="loan-handover-submit"]').first.click()
            self.wait_dialog_closed(page, "loan-handover-form", timeout=25000)
            row = self.loan_row(loan_id)
            self.check("状态=BORROWED（校外直接借出）", row.get("loan_status") == "BORROWED",
                       "BORROWED", row.get("loan_status"))
            self.check("经办人=clerk101", int(row.get("operator_user_id") or 0) == u_clerk,
                       u_clerk, row.get("operator_user_id"))
            self.check("校内领取人为空（校外无账号）", row.get("recipient_user_id") is None, None,
                       row.get("recipient_user_id"))
            self.check("签收依据类型=PAPER", row.get("receipt_type") == "PAPER", "PAPER",
                       row.get("receipt_type"))
            self.check("签收单号已落库", row.get("receipt_no") == receipt_no, receipt_no,
                       row.get("receipt_no"))
            self.check("实物签收人已落库", row.get("external_receiver_name") == contact, contact,
                       row.get("external_receiver_name"))
            self.check("无 RECEIVE 事件（校外不走本人确认）",
                       self.event_count(loan_id, "RECEIVE") == 0, 0,
                       self.event_count(loan_id, "RECEIVE"))
            self.check("EXTERNAL_HANDOVER 事件 1 条",
                       self.event_count(loan_id, "EXTERNAL_HANDOVER") == 1, 1,
                       self.event_count(loan_id, "EXTERNAL_HANDOVER"))
            sys_user_hits = int(self.scalar(
                "select count(*) from sys_user where user_name=%s or nick_name=%s", (contact, contact)) or 0)
            self.check("校外对象未创建 sys_user", sys_user_hits == 0, 0, sys_user_hits)
            self.ids["receipt_no"] = receipt_no
            self.ids["contact"] = contact
        except Exception as error:  # noqa: BLE001
            self.fail_current(error)
        else:
            self.end()

        # ---------------- E8 详情页签收证据
        self.begin("E8", "详情页证据：签收卡 / 校外信息脱敏 / 无账号提示")
        try:
            page = self.goto("teacher01", f"/asset/loan-detail/{loan_id}", wait_testid="loan-detail-page")
            self.check("签收卡可见", self.visible(page, '[data-testid="loan-receipt-card"]'), True, True)
            self.check("签收单号正确",
                       self.text_of(page, '[data-testid="loan-receipt-no"]') == self.ids["receipt_no"],
                       self.ids["receipt_no"], self.text_of(page, '[data-testid="loan-receipt-no"]'))
            self.check("签收方式=纸质签收单",
                       self.text_of(page, '[data-testid="loan-receipt-type"]') == "纸质签收单",
                       "纸质签收单", self.text_of(page, '[data-testid="loan-receipt-type"]'))
            self.check("实物签收人正确",
                       self.text_of(page, '[data-testid="loan-external-receiver"]') == self.ids["contact"],
                       self.ids["contact"],
                       self.text_of(page, '[data-testid="loan-external-receiver"]'))
            self.check("校外单位正确",
                       self.text_of(page, '[data-testid="loan-external-unit"]') == org, org,
                       self.text_of(page, '[data-testid="loan-external-unit"]'))
            self.check("证件号脱敏展示",
                       "*" in self.text_of(page, '[data-testid="loan-external-idno"]'), "含 *",
                       self.text_of(page, '[data-testid="loan-external-idno"]'))
            self.check("页面明示「无系统账号（不生成 sys_user）」",
                       "无系统账号" in self.text_of(page, '[data-testid="loan-external-no-account"]'),
                       "无系统账号",
                       self.text_of(page, '[data-testid="loan-external-no-account"]'))
            self.shot(page, "E8", "external-detail-receipt", full=True)
            self.scroll_to(page, '[data-testid="loan-receipt-card"]')
            self.shot(page, "E8", "external-receipt-card")
        except Exception as error:  # noqa: BLE001
            self.fail_current(error)
        else:
            self.end()

        # ---------------- E8B 校外续借（LAB→COLLEGE→SCHOOL 三级）
        self.begin("E8B", "校外续借：三级审批 LAB→COLLEGE→SCHOOL（原到期日冻结到最后一级）")
        try:
            due_before = self.loan_row(loan_id).get("expected_return_time")
            page = self.goto("teacher01", "/asset/loan", wait_testid="loan-page")
            self.search_loan(page, loan_code)
            btn = self.row_button(page, loan_code, "loan-row-extend")
            self.check("经办人行内出现「申请续借」按钮", btn.count() == 1, 1, btn.count())
            btn.first.click()
            page.wait_for_selector('[data-testid="loan-extension-form"]', timeout=20000)
            self.settle(page)
            days_input = page.locator('[data-testid="loan-extension-days"] input').first
            days_input.fill("3")
            days_input.blur()
            self.fill_field(page, "loan-extension-reason", f"{MARK} 校外实验延期，申请续借 3 天")
            page.locator('[data-testid="loan-extension-submit"]').first.click()
            self.wait_dialog_closed(page, "loan-extension-form", timeout=25000)
            ext = self.extension_rows(loan_id)[0]
            self.check("续借申请已建（SUBMITTED/LAB）",
                       ext.get("status") == "SUBMITTED" and ext.get("route_stage") == "LAB",
                       {"status": "SUBMITTED", "stage": "LAB"}, ext)
            self.check("原到期日冻结",
                       ext.get("original_due_time") == due_before, due_before,
                       ext.get("original_due_time"))
            self.check("申请阶段到期日不变",
                       self.loan_row(loan_id).get("expected_return_time") == due_before, due_before,
                       self.loan_row(loan_id).get("expected_return_time"))

            info = self._decide_extension_ui("lab_manager01", loan_id, loan_code, "实验室负责人",
                                             f"{MARK} 实验室同意校外续借")
            self.note("extensionDecision", info)
            self.check("续借推进到 COLLEGE",
                       self.extension_rows(loan_id)[0].get("route_stage") == "COLLEGE", "COLLEGE",
                       self.extension_rows(loan_id)[0].get("route_stage"))
            self.check("COLLEGE 阶段到期日仍冻结",
                       self.loan_row(loan_id).get("expected_return_time") == due_before, due_before,
                       self.loan_row(loan_id).get("expected_return_time"))
            info = self._decide_extension_ui("appr101", loan_id, loan_code, "学院审批人",
                                             f"{MARK} 学院同意校外续借")
            self.note("extensionDecision", info)
            self.check("续借推进到 SCHOOL",
                       self.extension_rows(loan_id)[0].get("route_stage") == "SCHOOL", "SCHOOL",
                       self.extension_rows(loan_id)[0].get("route_stage"))
            self.check("SCHOOL 阶段到期日仍冻结",
                       self.loan_row(loan_id).get("expected_return_time") == due_before, due_before,
                       self.loan_row(loan_id).get("expected_return_time"))
            info = self._decide_extension_ui("schappr", loan_id, loan_code, "校级审批人",
                                             f"{MARK} 校级同意校外续借")
            self.note("extensionDecision", info)
            ext = self.extension_rows(loan_id)[0]
            self.check("续借终态=APPROVED", ext.get("status") == "APPROVED", "APPROVED",
                       ext.get("status"))
            due_after = self.loan_row(loan_id).get("expected_return_time")
            self.check("到期日顺延 3 天", due_after == due_before + timedelta(days=3),
                       due_before + timedelta(days=3), due_after)
            occ = self.db("select plan_end from asset_device_occupancy where source_type='LOAN'"
                          " and source_id=%s order by occupancy_id desc limit 1", (loan_id,))
            self.check("占用窗口同步顺延", bool(occ) and occ[0]["plan_end"] == due_after, due_after,
                       occ[0] if occ else None)
        except Exception as error:  # noqa: BLE001
            self.fail_current(error)
        else:
            self.end()

        # ---------------- E9 担保人发起归还
        self.begin("E9", "校外归还：担保人 lab_manager02 行内「申请归还」")
        try:
            page = self.goto("lab_manager02", "/asset/loan", wait_testid="loan-page")
            self.search_loan(page, loan_code)
            btn = self.row_button(page, loan_code, "loan-row-return-request")
            self.check("担保人行内出现「申请归还」按钮", btn.count() == 1, 1, btn.count())
            btn.first.click()
            page.wait_for_selector('[data-testid="loan-return-request-form"]', timeout=25000)
            self.settle(page)
            self.fill_field(page, "loan-return-request-note", f"{MARK} 校外单位已送回，担保人代为申请归还")
            self.shot(page, "E9", "external-return-request")
            page.locator('[data-testid="loan-return-request-submit"]').first.click()
            self.wait_dialog_closed(page, "loan-return-request-form", timeout=25000)
            row = self.loan_row(loan_id)
            self.check("状态=RETURN_PENDING", row.get("loan_status") == "RETURN_PENDING",
                       "RETURN_PENDING", row.get("loan_status"))
            self.check("接收人=设备实验室负责人 lab_manager01",
                       int(row.get("return_receiver_user_id") or 0) == u_lab, u_lab,
                       row.get("return_receiver_user_id"))
            self.check("发起归还后占用仍 ACTIVE", self.active_occ(loan_id) == 1, 1,
                       self.active_occ(loan_id))
        except Exception as error:  # noqa: BLE001
            self.fail_current(error)
        else:
            self.end()

        # ---------------- E10 归还核验
        self.begin("E10", "校外归还核验：lab_manager01 PASS → RETURNED")
        try:
            page = self.goto("lab_manager01", "/asset/loan", wait_testid="loan-page")
            self.search_loan(page, loan_code)
            btn = self.row_button(page, loan_code, "loan-row-return-receive")
            self.check("行内出现「归还核验」按钮", btn.count() == 1, 1, btn.count())
            btn.first.click()
            page.wait_for_selector('[data-testid="loan-return-receive-form"]', timeout=25000)
            self.settle(page)
            page.locator('[data-testid="loan-return-receive-decision"] .el-radio:nth-child(1)').first.click()
            self.fill_field(page, "loan-return-receive-accessories", f"{MARK} 校外归还配件齐全")
            self.fill_field(page, "loan-return-receive-condition", f"{MARK} 外观完好")
            self.shot(page, "E10", "external-return-receive")
            page.locator('[data-testid="loan-return-receive-submit"]').first.click()
            self.wait_dialog_closed(page, "loan-return-receive-form", timeout=25000)
            row = self.loan_row(loan_id)
            self.check("状态=RETURNED", row.get("loan_status") == "RETURNED", "RETURNED",
                       row.get("loan_status"))
            self.check("占用已释放", self.released_occ(loan_id) == 1 and self.active_occ(loan_id) == 0,
                       {"released": 1, "active": 0},
                       {"released": self.released_occ(loan_id), "active": self.active_occ(loan_id)})
            device = self.device_row(device_id)
            self.check("设备回 READY", device.get("service_status") == "READY", "READY",
                       device.get("service_status"))
            self.check("RETURN_RECEIVED 事件 1 条", self.event_count(loan_id, "RETURN_RECEIVED") == 1,
                       1, self.event_count(loan_id, "RETURN_RECEIVED"))
        except Exception as error:  # noqa: BLE001
            self.fail_current(error)
        else:
            self.end()

        # ---------------- E11 关闭策略
        self.begin("E11", "关闭校外策略：schclerk 页面开关 → 入口重新禁用")
        try:
            flip = self._policy_ui(False)
            self.check("页面开关后状态=已关闭", "已关闭" in flip["stateAfter"], "已关闭",
                       flip["stateAfter"])
            after = self._external_form_state("teacher01")
            self.check("关闭后校外入口恢复 disabled", after["disabled"] is True, True,
                       after["disabled"])
            api_policy = self.policy()
            self.check("策略接口 enabled=false", api_policy.get("enabled") is False, False,
                       api_policy)
            db_enabled = int(self.scalar(
                "select enabled from asset_loan_scope_policy where policy_key='EXTERNAL'") or 0)
            self.check("策略表 enabled=0", db_enabled == 0, 0, db_enabled)
            page = self.page("schclerk")
            self.shot(page, "E11", "policy-disabled")
        except Exception as error:  # noqa: BLE001
            self.fail_current(error)
        else:
            self.end()
    # ================================================================ 流程 C：异常
    def stage_exception(self) -> None:
        devices = self.ids.get("devices") or []
        if len(devices) < 3:
            for sid, title in (("A1", "超期展示"), ("A2", "异常归还"), ("A3", "驳回路径"),
                               ("A4", "撤销路径")):
                self.begin(sid, title)
                self.skip("夹具设备不足")
            return
        d_overdue, d_cancel = devices[1], devices[2]
        u_teacher = self.uid("teacher01")
        u_lab = self.uid("lab_manager01")
        now = datetime.now().replace(microsecond=0)
        past_borrow = (now - timedelta(days=10)).replace(hour=9, minute=0, second=0)
        past_due = (now - timedelta(days=3)).replace(hour=18, minute=0, second=0)
        purpose = f"{MARK} A19UI 超期借用：逾期展示与异常归还"

        # ---------------- A1 超期
        self.begin("A1", "超期展示：借用中 + 到期日已过（状态不变、不计自动归还）")
        try:
            loan_id = self.create_loan_api("teacher01", d_overdue, purpose, past_borrow, past_due)
            self.ids["overdue_loan"] = loan_id
            code = self.scalar("select loan_code from asset_loan where loan_id=%s", (loan_id,))
            self.ids["overdue_code"] = code
            self.check("前置借用单已建（API，历史时段）", bool(loan_id), "loanId", loan_id)

            node_code = self.node_on_detail("lab_manager01", loan_id)
            self.check("超期单当前节点 FROM_LAB（同院单节点）", node_code == "FROM_LAB",
                       "FROM_LAB", node_code)
            info = self._approve_ui("lab_manager01", code, f"{MARK} 同意（超期演示）")
            self.check("同院单一次审批即 APPROVED",
                       self.loan_row(loan_id).get("loan_status") == "APPROVED", "APPROVED",
                       self.loan_row(loan_id).get("loan_status"))
            page = self.goto("clerk101", f"/asset/handover?loanId={loan_id}",
                             wait_testid="loan-handover-page")
            page.wait_for_selector('[data-testid="loan-handover-form"]', timeout=25000)
            self.settle(page)
            self.fill_field(page, "loan-handover-accessories", f"{MARK} 配件齐全")
            page.locator('[data-testid="loan-handover-submit"]').first.click()
            self.wait_dialog_closed(page, "loan-handover-form", timeout=25000)
            self.check("交出后 HANDOVER_PENDING",
                       self.loan_row(loan_id).get("loan_status") == "HANDOVER_PENDING",
                       "HANDOVER_PENDING", self.loan_row(loan_id).get("loan_status"))

            page = self.goto("teacher01", "/asset/loan", wait_testid="loan-page")
            self.search_loan(page, code)
            self.row_button(page, code, "loan-row-receive").first.click()
            page.wait_for_selector('[data-testid="loan-receive-form"]', timeout=20000)
            self.settle(page)
            page.locator('[data-testid="loan-receive-decision"] .el-radio:nth-child(1)').first.click()
            page.locator('[data-testid="loan-receive-submit"]').first.click()
            self.wait_dialog_closed(page, "loan-receive-form", timeout=25000)

            row = self.loan_row(loan_id)
            self.check("状态=BORROWED（超期不自动改状态）", row.get("loan_status") == "BORROWED",
                       "BORROWED", row.get("loan_status"))
            self.check("到期日仍是过去时间", row.get("expected_return_time") == past_due, past_due,
                       row.get("expected_return_time"))
            status, data = self.detail_api("teacher01", loan_id)
            self.check("接口 overdue=true", (data.get("loan") or {}).get("overdue") is True, True,
                       (data.get("loan") or {}).get("overdue"))

            page = self.goto("teacher01", "/asset/loan", wait_testid="loan-page")
            self.search_loan(page, code)
            self.check("列表行显示「逾期」标签",
                       self.row_button(page, code, "loan-overdue").count() == 1, 1,
                       self.row_button(page, code, "loan-overdue").count())
            note = self.text_of(page, '[data-testid="loan-overdue-note"]')
            self.check("列表提示逾期不自动归还", "逾期不自动归还" in note, "含「逾期不自动归还」", note[:160])
            self.shot(page, "A1", "overdue-list")

            page = self.goto("teacher01", f"/asset/loan-detail/{loan_id}", wait_testid="loan-detail-page")
            self.check("详情页逾期告警可见", self.visible(page, '[data-testid="loan-detail-overdue"]'),
                       True, True)
            self.check("详情状态仍为借用中",
                       "借用中" in self.text_of(page, '[data-testid="loan-detail-status"]'),
                       "借用中", self.text_of(page, '[data-testid="loan-detail-status"]'))
            self.shot(page, "A1", "overdue-detail", full=True)
            self.scroll_to(page, '[data-testid="loan-detail-timeline-card"]')
            self.shot(page, "A1", "overdue-related")
            self.note("dialogNodeText", info.get("dialogNodeText"))
        except Exception as error:  # noqa: BLE001
            self.fail_current(error)
        else:
            self.end()

        loan_id = self.ids.get("overdue_loan")
        code = self.ids.get("overdue_code")

        # ---------------- A2 异常归还
        self.begin("A2", "异常归还：ISSUE → RETURN_EXCEPTION + 设备 FAULT + 使用限制")
        try:
            if not loan_id:
                raise RuntimeError("A1 未产生超期借用单")
            page = self.goto("teacher01", "/asset/loan", wait_testid="loan-page")
            self.search_loan(page, code)
            self.row_button(page, code, "loan-row-return-request").first.click()
            page.wait_for_selector('[data-testid="loan-return-request-form"]', timeout=25000)
            self.settle(page)
            self.fill_field(page, "loan-return-request-note", f"{MARK} 归还时发现外壳破损，申请核验")
            page.locator('[data-testid="loan-return-request-submit"]').first.click()
            self.wait_dialog_closed(page, "loan-return-request-form", timeout=25000)
            self.check("申请归还后 RETURN_PENDING",
                       self.loan_row(loan_id).get("loan_status") == "RETURN_PENDING",
                       "RETURN_PENDING", self.loan_row(loan_id).get("loan_status"))

            page = self.goto("lab_manager01", "/asset/loan", wait_testid="loan-page")
            self.search_loan(page, code)
            self.row_button(page, code, "loan-row-return-receive").first.click()
            page.wait_for_selector('[data-testid="loan-return-receive-form"]', timeout=25000)
            self.settle(page)
            page.locator('[data-testid="loan-return-receive-decision"] .el-radio:nth-child(2)').first.click()
            page.wait_for_timeout(400)
            self.fill_field(page, "loan-return-receive-issue",
                            f"{MARK} 外壳破损、附件缺一支探头")
            self.fill_field(page, "loan-return-receive-accessories", f"{MARK} 缺探头一支")
            self.fill_field(page, "loan-return-receive-condition", f"{MARK} 外壳裂缝")
            # ISSUE 必须指定责任人（表单规则 + 服务端都要求）；该账号无 system:user:list，
            # 用 allow-create 直接填用户ID（借用单借用人 teacher01 本人）
            self.select_remote(page, "loan-return-receive-responsibility", str(u_teacher), use_enter=True)
            self.shot(page, "A2", "issue-form")
            page.locator('[data-testid="loan-return-receive-submit"]').first.click()
            self.wait_dialog_closed(page, "loan-return-receive-form", timeout=25000)

            row = self.loan_row(loan_id)
            self.check("状态=RETURN_EXCEPTION", row.get("loan_status") == "RETURN_EXCEPTION",
                       "RETURN_EXCEPTION", row.get("loan_status"))
            self.check("占用已释放（实物已收回）",
                       self.released_occ(loan_id) == 1 and self.active_occ(loan_id) == 0,
                       {"released": 1, "active": 0},
                       {"released": self.released_occ(loan_id), "active": self.active_occ(loan_id)})
            device = self.device_row(d_overdue)
            self.check("设备技术状态=FAULT", device.get("service_status") == "FAULT", "FAULT",
                       device.get("service_status"))
            restriction = self.db(
                "select source_type, restriction_code, reason from asset_device_restriction"
                " where device_id=%s and released_at is null order by restriction_id desc limit 1",
                (d_overdue,))
            self.check("产生借用来源的使用限制（LOAN_EXCEPTION/LOAN_RETURN_ISSUE）",
                       bool(restriction)
                       and restriction[0]["source_type"] == "LOAN_EXCEPTION"
                       and restriction[0]["restriction_code"] == "LOAN_RETURN_ISSUE",
                       {"source_type": "LOAN_EXCEPTION", "restriction_code": "LOAN_RETURN_ISSUE"},
                       restriction[0] if restriction else None)
            insp = self.db("select inspection_status, issue_description from asset_loan_return_inspection"
                           " where loan_id=%s", (loan_id,))
            self.check("核验行=ISSUE 且记录损坏说明",
                       bool(insp) and insp[0]["inspection_status"] == "ISSUE"
                       and "破损" in str(insp[0]["issue_description"]),
                       "ISSUE/含破损", insp[0] if insp else None)

            page = self.goto("teacher01", f"/asset/loan-detail/{loan_id}", wait_testid="loan-detail-page")
            self.check("详情页显示异常归还说明",
                       self.visible(page, '[data-testid="loan-detail-exception-note"]'), True, True)
            self.check("详情状态=异常归还",
                       "异常归还" in self.text_of(page, '[data-testid="loan-detail-status"]'),
                       "异常归还", self.text_of(page, '[data-testid="loan-detail-status"]'))
            self.shot(page, "A2", "exception-detail", full=True)
            self.scroll_to(page, '[data-testid="loan-detail-records-card"]')
            self.shot(page, "A2", "exception-records")
        except Exception as error:  # noqa: BLE001
            self.fail_current(error)
        else:
            self.end()

        # ---------------- A3 驳回
        self.begin("A3", "驳回路径：teacher01 申请 → lab_manager01 拒绝（理由必填）")
        try:
            borrow = (now + timedelta(days=20)).replace(hour=9, minute=0, second=0)
            due = (now + timedelta(days=22)).replace(hour=18, minute=0, second=0)
            purpose_reject = f"{MARK} A19UI 驳回路径（同院）"
            self._create_loan_ui("teacher01", d_cancel, purpose_reject, borrow, due)
            loan = self._loan_by_purpose(purpose_reject)
            reject_id = int(loan.get("loan_id") or 0)
            self.ids["reject_loan"] = reject_id
            self.check("驳回用例借用单已建", bool(reject_id), "loanId", reject_id)
            self.check("同院范围（服务端判定）",
                       self.loan_row(reject_id).get("borrow_scope") == "INTERNAL_SAME_COLLEGE",
                       "INTERNAL_SAME_COLLEGE", self.loan_row(reject_id).get("borrow_scope"))
            self._approve_ui("lab_manager01", loan["loan_code"], f"{MARK} 拒绝：用途与开放范围不符",
                             approve=False)
            row = self.loan_row(reject_id)
            self.check("状态=REJECTED", row.get("loan_status") == "REJECTED", "REJECTED",
                       row.get("loan_status"))
            self.check("实例状态=REJECTED",
                       self.scalar("select status from asset_approval_instance where instance_id=%s",
                                   (row.get("approval_instance_id"),)) == "REJECTED",
                       "REJECTED",
                       self.scalar("select status from asset_approval_instance where instance_id=%s",
                                   (row.get("approval_instance_id"),)))
            self.check("驳回不建立占用", self.active_occ(reject_id) == 0, 0, self.active_occ(reject_id))
            page = self.goto("teacher01", f"/asset/loan-detail/{reject_id}", wait_testid="loan-detail-page")
            self.check("详情页显示驳回理由",
                       self.visible(page, '[data-testid="loan-detail-reject-reason"]'), True, True)
            self.shot(page, "A3", "rejected-detail", full=True)
        except Exception as error:  # noqa: BLE001
            self.fail_current(error)
        else:
            self.end()

        # ---------------- A4 撤销
        self.begin("A4", "撤销路径：teacher01 申请后在页面撤销")
        try:
            borrow = (now + timedelta(days=24)).replace(hour=9, minute=0, second=0)
            due = (now + timedelta(days=26)).replace(hour=18, minute=0, second=0)
            purpose_cancel = f"{MARK} A19UI 撤销路径（同院）"
            self._create_loan_ui("teacher01", d_cancel, purpose_cancel, borrow, due)
            loan = self._loan_by_purpose(purpose_cancel)
            cancel_id = int(loan.get("loan_id") or 0)
            self.ids["cancel_loan"] = cancel_id
            page = self.goto("teacher01", "/asset/loan", wait_testid="loan-page")
            self.search_loan(page, loan["loan_code"])
            btn = self.row_button(page, loan["loan_code"], "loan-row-cancel")
            self.check("行内出现「撤销申请」按钮", btn.count() == 1, 1, btn.count())
            btn.first.click()
            page.wait_for_selector('[data-testid="loan-cancel-form"]', timeout=20000)
            self.settle(page)
            self.fill_field(page, "loan-cancel-reason", f"{MARK} 计划变更，撤销申请")
            self.shot(page, "A4", "cancel-form")
            page.locator('[data-testid="loan-cancel-submit"]').first.click()
            self.wait_dialog_closed(page, "loan-cancel-form", timeout=25000)
            row = self.loan_row(cancel_id)
            self.check("状态=CANCELLED", row.get("loan_status") == "CANCELLED", "CANCELLED",
                       row.get("loan_status"))
            self.check("实例状态=CANCELLED",
                       self.scalar("select status from asset_approval_instance where instance_id=%s",
                                   (row.get("approval_instance_id"),)) == "CANCELLED",
                       "CANCELLED",
                       self.scalar("select status from asset_approval_instance where instance_id=%s",
                                   (row.get("approval_instance_id"),)))
            self.check("撤销后无待办任务",
                       int(self.scalar("select count(*) from asset_approval_task where instance_id=%s"
                                       " and status='PENDING'", (row.get("approval_instance_id"),)) or 0) == 0,
                       0, "见 SQL")
            self.check("撤销不建立占用", self.active_occ(cancel_id) == 0, 0, self.active_occ(cancel_id))
            page = self.goto("teacher01", "/asset/loan", wait_testid="loan-page")
            self.search_loan(page, loan["loan_code"])
            status_text = self.row(page, loan["loan_code"]).locator(
                '[data-testid="loan-status"]').inner_text().strip()
            self.check("列表行状态=已取消", status_text == "已取消", "已取消", status_text)
            self.shot(page, "A4", "cancelled-list")
        except Exception as error:  # noqa: BLE001
            self.fail_current(error)
        else:
            self.end()

    # ================================================================ 证据与收尾
    def write_evidence(self, cleanup: dict | None, counts_before: dict, counts_after: dict,
                       elapsed: float) -> Path:
        payload = {
            "probe": True,
            "note": "浏览器取证链路；按 AGENTS.md 规则 8 不作为 Worker 任务证据",
            "generatedAt": datetime.now().isoformat(timespec="seconds"),
            "elapsedSeconds": round(elapsed, 1),
            "mark": MARK,
            "environment": {
                "frontend": FRONTEND,
                "backend": BACKEND,
                "database": DATABASE,
                "runKey": self.runtime.run_key,
                "aliases": sorted({alias for alias in self.ctx}),
            },
            "fixtures": {
                "lab": self.ids.get("lab"),
                "devices": self.ids.get("devices"),
                "crossLoan": self.ids.get("cross_loan"),
                "externalLoan": self.ids.get("ext_loan"),
                "overdueLoan": self.ids.get("overdue_loan"),
                "rejectedLoan": self.ids.get("reject_loan"),
                "cancelledLoan": self.ids.get("cancel_loan"),
                "reservation": self.ids.get("reservation"),
            },
            "countsBefore": counts_before,
            "countsAfter": counts_after,
            "cleanup": cleanup,
            "steps": self.steps,
            "defects": self.defects,
            "observations": self.observations,
            "notes": self.notes,
            "screenshots": self.shots,
            "screenshotDir": str(self.out_dir.relative_to(EVIDENCE_ROOT)),
        }
        path = self.out_dir / "a19-flow-ui.json"
        path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, default=str),
                        encoding="utf-8")
        return path

    def summary(self) -> dict:
        counts = {"PASS": 0, "FAIL": 0, "SKIP": 0}
        for step in self.steps:
            counts[step["status"]] = counts.get(step["status"], 0) + 1
        return counts

    def print_steps(self, title: str = "") -> None:
        counts = self.summary()
        if title:
            print(title)
        print(f"[A19UI] 步骤统计：PASS={counts['PASS']} FAIL={counts['FAIL']} SKIP={counts['SKIP']}")
        for step in self.steps:
            print(f"  [{step['status']}] {step['id']} {step['title']}")
            for failed in [c for c in step["checks"] if not c["ok"]]:
                print(f"       × {failed['name']} expected={failed.get('expected')!r}"
                      f" actual={failed.get('actual')!r}")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--stage", default="all",
                        choices=["all", "fixtures", "cross", "external", "exception"])
    parser.add_argument("--keep", action="store_true", help="保留夹具（排错）")
    parser.add_argument("--headed", action="store_true", help="显示浏览器窗口")
    args = parser.parse_args()

    probe = Probe(keep=args.keep, headed=args.headed)
    started = time.time()
    counts_before = {"all": None}
    counts_after: dict = {}
    cleanup: dict | None = None
    error: Exception | None = None
    try:
        counts_before = probe.mark_counts()
        print(f"[A19UI] mark={MARK} env={DATABASE} front={FRONTEND}")
        print(f"[A19UI] 清理前计数：{json.dumps(counts_before, ensure_ascii=False)}")
        probe.start()
        probe.stage_fixtures()
        if args.stage in ("all", "cross"):
            probe.stage_cross()
        if args.stage in ("all", "external"):
            probe.stage_external()
        if args.stage in ("all", "exception"):
            probe.stage_exception()
        probe.print_steps("--- 流程结束（清理前）---")
    except Exception as exc:  # noqa: BLE001
        error = exc
        probe.notes.append(f"未捕获异常：{type(exc).__name__}: {exc}")
        probe.notes.append(traceback.format_exc()[-2000:])
    finally:
        try:
            # 先落盘一次证据（含截图清单）再删数据 —— AGENTS.md 规则 5「先存证据再清理」
            try:
                probe.write_evidence(None, counts_before, {}, time.time() - started)
            except Exception as exc:  # noqa: BLE001
                probe.notes.append(f"清理前写证据失败：{type(exc).__name__}: {exc}")
            if not args.keep:
                try:
                    cleanup = probe.cleanup()
                except Exception as exc:  # noqa: BLE001
                    probe.notes.append(f"清理失败（需人工复核）：{type(exc).__name__}: {exc}")
                    cleanup = {"error": f"{type(exc).__name__}: {exc}"}
            counts_after = probe.mark_counts()
        finally:
            probe.close()

    elapsed = time.time() - started
    path = probe.write_evidence(cleanup, counts_before, counts_after, elapsed)
    counts = probe.summary()

    print(f"\n[A19UI] 证据：{path}")
    print(f"[A19UI] 清理后计数：{json.dumps(counts_after, ensure_ascii=False)}")
    if counts_after.get("loans") or counts_after.get("devices") or counts_after.get("reservations"):
        print("[A19UI] 警告：清理后仍有本标识数据残留，需要人工复核")
    if cleanup:
        print(f"[A19UI] 清理：{json.dumps(cleanup, ensure_ascii=False, default=str)[:800]}")
    print(f"[A19UI] 步骤统计：PASS={counts['PASS']} FAIL={counts['FAIL']} SKIP={counts['SKIP']}")
    for step in probe.steps:
        mark = {"PASS": "PASS", "FAIL": "FAIL", "SKIP": "SKIP"}[step["status"]]
        print(f"  [{mark}] {step['id']} {step['title']}")
        for failed in [c for c in step["checks"] if not c["ok"]]:
            print(f"       × {failed['name']} expected={failed.get('expected')!r}"
                  f" actual={failed.get('actual')!r}")
    if probe.observations:
        print(f"[A19UI] 页面观察项（非阻断）：{len(probe.observations)} 条")
        for item in probe.observations:
            print(f"  · {item['id']} [{item['severity']}] {item['title']}")
    if error is not None:
        print(f"[A19UI] 未捕获异常：{type(error).__name__}: {error}")

    if counts["FAIL"]:
        return 1
    if counts["SKIP"]:
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
