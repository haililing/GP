"""B1 验收：业务授权闭环（真实浏览器，逐岗位独立上下文）。

链路：学院资产管理员发起授权申请 → 校级审批人批准 → 校级审批人撤销 →
        被授权人上下文回到原状 → 无权限账号看不到发起/审批入口。

只允许修改测试数据（受益人用 teacher102，结束状态 REVOKED，权限即时失效）。
产出：``.local/aredesign/evidence/b1-grant-<时间>.json`` + 截图；``probe: true``，不是 Worker 证据。

用法：
    .venv\\Scripts\\python.exe scripts/verify/sut_a_redesign/probe_b1_grant_ui.py
    .venv\\Scripts\\python.exe scripts/verify/sut_a_redesign/probe_b1_grant_ui.py --beneficiary teacher102
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))

from scripts.verify.sut_a_redesign.client import SutClient          # noqa: E402
from scripts.verify.sut_a_redesign.config import load_runtime         # noqa: E402

OUT_DIR = ROOT / ".local" / "aredesign" / "evidence"
STAMP = date.today().strftime("%Y%m%d")


def frontend_origin() -> str:
    env = json.loads((ROOT / ".local" / "env.json").read_text(encoding="utf-8"))
    port = (env.get("environments") or {}).get("env_a", {}).get("frontend_port") or 18090
    return f"http://127.0.0.1:{int(port)}"


class Step:
    def __init__(self, name: str) -> None:
        self.name = name
        self.ok = False
        self.detail = ""
        self.data: dict = {}
        self.shots: list[str] = []

    def as_dict(self) -> dict:
        return {"step": self.name, "ok": self.ok, "detail": self.detail,
                "data": self.data, "screenshots": self.shots}


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--beneficiary", default="noscope")
    parser.add_argument("--applicant", default="clerk101")
    parser.add_argument("--approver", default="schappr")
    parser.add_argument("--role-label", default="学院资产管理员")
    parser.add_argument("--scope-label", default="学院")
    parser.add_argument("--role-key", default="asset_college_clerk")
    parser.add_argument("--scope-type", default="COLLEGE")
    # 恢复演示数据时只申请+批准、不撤销（撤销会把刚补的授权又收回去）
    parser.add_argument("--keep-approved", action="store_true")
    # 默认清掉本轮专用授权行；演示授权是快照基线的一部分，不在这里重建，
    # 也不能因为探针「补数据」而留下一条 valid_to 只有一天的假演示授权。
    parser.add_argument("--keep-row", action="store_true")
    args = parser.parse_args()

    sut = SutClient(load_runtime())
    origin = frontend_origin()
    # 带时分秒：本轮负例只撤销「这一轮」新建的授权；当天其它批次的单号不会互相命中。
    run_tag = f"B1GRANT{date.today().strftime('%m%d-%H%M%S')}"
    steps: list[Step] = []
    issues: list[str] = []

    tokens = {
        args.applicant: sut.login_as(args.applicant),
        args.approver: sut.login_as(args.approver),
        args.beneficiary: sut.login_as(args.beneficiary),
        "teacher01": sut.login_as("teacher01"),
        "admin": sut.login_as("admin"),
    }
    # 受益人真实姓名：页面下拉的 label 用 userName（页面注释：鉴定人下拉 label 用 userName）
    ben_username = sut.runtime.creds(args.beneficiary)[0]
    ben_user_id = sut.user_id(ben_username)
    ctx_before = sut.api_as(args.beneficiary, "GET", "/asset/context")[1]["data"]
    roles_before = sorted(ctx_before.get("roles") or [])
    columns_before = ctx_before.get("colleges") or []
    scopes_before = ctx_before.get("scopes") or []

    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)

        def open_as(alias: str, path: str):
            context = browser.new_context(viewport={"width": 1500, "height": 950})
            context.add_cookies([{"name": "Admin-Token", "value": tokens[alias], "url": origin}])
            page = context.new_page()
            bad: list[dict] = []

            def on_resp(resp):
                url = resp.url
                if origin not in url:
                    return
                try:
                    body = resp.json()
                except Exception:  # noqa: BLE001
                    body = None
                code = body.get("code") if isinstance(body, dict) else None
                if resp.status >= 400 or (code not in (None, 200)):
                    bad.append({"url": url.replace(origin, ""), "status": resp.status,
                                "code": code, "msg": body.get("msg") if isinstance(body, dict) else None})
            page.on("response", on_resp)
            page.goto(origin + path, wait_until="domcontentloaded", timeout=60000)
            page.wait_for_timeout(2200)
            return context, page, bad

        def shot(page, name: str) -> str:
            OUT_DIR.mkdir(parents=True, exist_ok=True)
            path = OUT_DIR / f"b1-{STAMP}-{name}.png"
            try:
                page.screenshot(path=str(path), full_page=False)
                return str(path.relative_to(ROOT))
            except Exception:  # noqa: BLE001
                return ""

        def notifications(page) -> list[str]:
            return [t.replace("\n", " ") for t in page.locator(".el-notification").all_inner_texts()]

        # ---------------- 1. 申请人发起 ----------------
        step = Step("clerk101 打开业务授权页并发起申请")
        steps.append(step)
        context, page, bad = open_as(args.applicant, "/business-grant")
        try:
            step.data["url"] = page.url.replace(origin, "")
            step.data["hasCreate"] = page.locator('[data-testid="business-grant-create"]').count()
            step.data["rowBefore"] = page.locator('[data-testid="business-grant-table"] .el-table__row').count()
            step.data["notifications"] = notifications(page)
            step.data["bad"] = bad
            if page.locator('[data-testid="business-grant-create"]').count() != 1:
                raise AssertionError("业务授权页没有『发起授权申请』按钮")
            page.locator('[data-testid="business-grant-create"]').click()
            page.wait_for_timeout(800)
            step.data["dialog"] = page.locator('[data-testid="business-grant-apply-form"]').count()
            # 受益人（远程搜索）：remote-method 只认键入事件，fill() 不会触发
            user = page.locator('[data-testid="business-grant-apply-user"]')
            user.click()
            page.wait_for_timeout(400)
            user.locator("input").click()
            user.locator("input").press_sequentially(ben_username, delay=90)
            page.wait_for_timeout(1800)
            options = page.locator(".el-select-dropdown:visible .el-select-dropdown__item")
            step.data["beneficiaryOptions"] = options.count()
            step.data["beneficiaryTexts"] = options.all_inner_texts()[:5]
            if options.count() == 0:
                raise AssertionError("受益人下拉没有候选（remote 搜索无结果）")
            options.first.click()
            page.wait_for_timeout(400)
            # 角色（多选）
            page.locator('[data-testid="business-grant-apply-roles"]').click()
            page.wait_for_timeout(500)
            role_item = page.locator(".el-select-dropdown:visible .el-select-dropdown__item",
                                     has_text=args.role_label)
            if role_item.count() == 0:
                raise AssertionError(f"角色下拉没有『{args.role_label}』（受益人未持有该角色）")
            role_item.first.click()
            page.wait_for_timeout(300)
            page.keyboard.press("Escape")
            # 范围：学院
            page.locator('[data-testid="business-grant-apply-scope-type"] .el-radio-button',
                         has_text=args.scope_label).first.click()
            page.wait_for_timeout(400)
            scope = page.locator('[data-testid="business-grant-apply-scope-id"]')
            if scope.count() and args.scope_type != "SCHOOL":
                scope.click()
                page.wait_for_timeout(500)
                scope_items = page.locator(".el-select-dropdown:visible .el-select-dropdown__item")
                step.data["scopeOptions"] = scope_items.count()
                if scope_items.count():
                    scope_items.first.click()
                    page.wait_for_timeout(300)
            # 日期
            today = date.today()
            # el-date-picker 不把 data-testid 透传到 DOM（实测 count=0），并且
            # fill+Enter 会把浮层与对话框一起关掉；改为点输入框 → 点面板里的日期单元格。
            from_input = page.locator('input[placeholder="生效日期"]')
            from_input.click()
            page.wait_for_timeout(500)
            panel = page.locator(".el-picker-panel:visible")
            step.data["datePanel"] = panel.count()
            today_cell = page.locator(".el-picker-panel:visible .el-date-table td.today")
            if today_cell.count() == 0:
                today_cell = page.locator(".el-picker-panel:visible .el-date-table td.available")
            today_cell.first.click()
            page.wait_for_timeout(400)
            to_input = page.locator('input[placeholder="失效日期（含当日）"]')
            to_input.click()
            page.wait_for_timeout(400)
            # 直接键入 + Tab 失焦确认（Enter 会触发对话框默认提交）
            to_input.fill((today + timedelta(days=1)).isoformat())
            page.keyboard.press("Tab")
            page.wait_for_timeout(500)
            step.data["fromValue"] = from_input.input_value()
            step.data["toValue"] = to_input.input_value()
            if not step.data["toValue"]:
                raise AssertionError("失效日期未写入（el-date-picker 未确认输入）")
            page.locator('[data-testid="business-grant-apply-reason"]').fill(
                f"{run_tag} 验收用授权：学院审批岗，验收后撤销")
            page.locator('[data-testid="business-grant-apply-basis"]').fill(f"{run_tag} 本地验收证据")
            page.locator('[data-testid="business-grant-apply-submit"]').click()
            page.wait_for_timeout(2500)
            step.shots.append(shot(page, "clerk101-applied"))
            step.data["applyNotifications"] = notifications(page)
            step.data["formErrors"] = [
                e for e in page.locator(".el-form-item__error").all_inner_texts() if e.strip()]
            step.data["dialogAfter"] = page.locator('[data-testid="business-grant-apply-form"]:visible').count()
            # 列表出现新单（默认按创建时间倒序，最新在前）
            page.locator('[data-testid="business-grant-search"]').click()
            page.wait_for_timeout(1500)
            rows = page.locator('[data-testid="business-grant-table"] .el-table__row')
            step.data["rows"] = rows.count()
            codes = page.locator('[data-testid="business-grant-code"]').all_inner_texts()
            step.data["codes"] = codes[:5]
            step.ok = bool(step.data["dialogAfter"] == 0 and codes)
        except Exception as exc:  # noqa: BLE001
            step.detail = f"{type(exc).__name__}: {exc}"
            step.shots.append(shot(page, "clerk101-error"))
            issues.append(f"发起授权申请失败：{step.detail}")
        finally:
            context.close()

        grant_code = None
        if steps[-1].ok:
            # 不从列表第一行取单号：列表顺序受排序/并发影响，取错就会撤销别人的授权
            # （2026-12-09 就是这么误撤了 5 条演示授权）。按本轮 run_tag 反查数据库。
            rows = sut.db_read(
                "SELECT grant_code FROM asset_business_grant WHERE reason LIKE %s "
                "ORDER BY grant_id DESC LIMIT 1", (f"{run_tag}%",))
            if not rows:
                raise AssertionError(f"本轮授权没有落库：reason 未命中 {run_tag}")
            grant_code = rows[0]["grant_code"]
            steps[-1].data["grantCodeFromDb"] = grant_code

        # ---------------- 2. 校级审批人批准 ----------------
        step = Step("schappr 打开待批单据并批准")
        steps.append(step)
        context, page, bad = open_as(args.approver, "/business-grant")
        try:
            page.locator('[data-testid="business-grant-filter-status"]').click()
            page.wait_for_timeout(300)
            page.locator(".el-select-dropdown__item:visible", has_text="待审批").first.click()
            page.wait_for_timeout(300)
            page.locator('[data-testid="business-grant-search"]').click()
            page.wait_for_timeout(1500)
            rows = page.locator('[data-testid="business-grant-table"] .el-table__row')
            step.data["pendingRows"] = rows.count()
            step.data["notifications"] = notifications(page)
            step.data["bad"] = bad
            if rows.count() == 0:
                raise AssertionError("校级审批人看不到待审批授权")
            target_row = page.locator(".el-table__body tr", has_text=grant_code or "")
            if grant_code and target_row.count() == 0:
                raise AssertionError(f"待批列表找不到本次单号 {grant_code}")
            approve_btn = (target_row if grant_code else page).locator(
                '[data-testid="business-grant-approve"]')
            step.data["approveButtons"] = approve_btn.count()
            if approve_btn.count() == 0:
                raise AssertionError("待批行没有『通过』按钮")
            approve_btn.first.click()
            page.wait_for_timeout(600)
            page.locator('[data-testid="business-grant-decision-comment"]').fill(f"{run_tag} 同意")
            page.locator('[data-testid="business-grant-decision-submit"]').click()
            page.wait_for_timeout(2500)
            step.shots.append(shot(page, "schappr-approved"))
            step.data["notificationsAfter"] = notifications(page)
            step.data["messagesAfter"] = [t.replace("\n", " ")
                                         for t in page.locator(".el-message").all_inner_texts()]
            step.ok = any("批准" in t or "通过" in t or "成功" in t
                          for t in step.data["messagesAfter"] + step.data["notificationsAfter"])
        except Exception as exc:  # noqa: BLE001
            step.detail = f"{type(exc).__name__}: {exc}"
            step.shots.append(shot(page, "schappr-error"))
            issues.append(f"批准授权失败：{step.detail}")
        finally:
            context.close()

        # ---------------- 3. 被授权人上下文变化 ----------------
        step = Step(f"{args.beneficiary} 授权生效后范围变化")
        steps.append(step)
        try:
            after = sut.api_as(args.beneficiary, "GET", "/asset/context")[1]["data"]
            step.data["rolesBefore"] = roles_before
            step.data["rolesAfter"] = sorted(after.get("roles") or [])
            # colleges 来自任职部门，不来自 grant；grant 生效体现在 scopes 列表
            after_scopes = after.get("scopes") or []
            step.data["scopesBefore"] = scopes_before
            step.data["scopesAfter"] = after_scopes
            step.ok = any(s.get("roleKey") == args.role_key
                          and s.get("scopeType") == args.scope_type
                          and (not scopes_before or s not in scopes_before)
                          for s in after_scopes)
        except Exception as exc:  # noqa: BLE001
            step.detail = f"{type(exc).__name__}: {exc}"
            issues.append(f"被授权人能力核对失败：{step.detail}")

        # ---------------- 4. 撤销 ----------------
        if args.keep_approved:
            steps.append(Step("按 --keep-approved 跳过撤销（授权保持 APPROVED）"))
            steps[-1].ok = True
            steps[-1].detail = f"保留 {grant_code} 为 APPROVED"
            browser.close()
            result = {
                "probe": True,
                "note": "浏览器取证，不作为平台任务证据（AGENTS.md 规则 8）",
                "generatedAt": date.today().isoformat(),
                "runTag": run_tag, "beneficiary": args.beneficiary,
                "grantCode": grant_code,
                "steps": [s.as_dict() for s in steps],
                "issues": issues,
            }
            OUT_DIR.mkdir(parents=True, exist_ok=True)
            path = OUT_DIR / f"b1-grant-{date.today().strftime('%Y%m%d-%H%M%S')}-keep.json"
            path.write_text(json.dumps(result, ensure_ascii=False, indent=2, default=str),
                            encoding="utf-8")
            print(f"steps {sum(1 for s in steps if s.ok)}/{len(steps)} passed")
            for s in steps:
                print(("PASS " if s.ok else "FAIL ") + s.name)
            print("evidence:", path)
            return
        step = Step("schappr 撤销已批准授权")
        steps.append(step)
        context, page, bad = open_as(args.approver, "/business-grant")
        try:
            page.locator('[data-testid="business-grant-filter-status"]').click()
            page.wait_for_timeout(300)
            page.locator(".el-select-dropdown__item:visible", has_text="已批准").first.click()
            page.wait_for_timeout(300)
            page.locator('[data-testid="business-grant-search"]').click()
            page.wait_for_timeout(1500)
            if not grant_code:
                raise AssertionError("没有本轮授权单号，拒绝在列表里按第一行撤销（会误撤演示授权）")
            target_row = page.locator(".el-table__body tr", has_text=grant_code)
            if target_row.count() == 0:
                raise AssertionError(f"已批准列表找不到本次单号 {grant_code}")
            revoke = target_row.locator('[data-testid="business-grant-revoke"]')
            step.data["revokeButtons"] = revoke.count()
            step.data["bad"] = bad
            if revoke.count() == 0:
                raise AssertionError("已批准行没有『撤销』按钮")
            revoke.first.click()
            page.wait_for_timeout(600)
            page.locator('[data-testid="business-grant-revoke-reason"]').fill(f"{run_tag} 验收结束收回")
            page.locator('[data-testid="business-grant-revoke-submit"]').click()
            page.wait_for_timeout(2500)
            step.shots.append(shot(page, "schappr-revoked"))
            step.data["notifications"] = notifications(page)
            step.data["messages"] = [t.replace("\n", " ")
                                     for t in page.locator(".el-message").all_inner_texts()]
            step.ok = any("撤销" in t or "成功" in t
                          for t in step.data["messages"] + step.data["notifications"])
        except Exception as exc:  # noqa: BLE001
            step.detail = f"{type(exc).__name__}: {exc}"
            step.shots.append(shot(page, "schappr-revoke-error"))
            issues.append(f"撤销授权失败：{step.detail}")
        finally:
            context.close()

        # ---------------- 5. 撤销后能力恢复 ----------------
        step = Step(f"撤销后 {args.beneficiary} 范围回到原状")
        steps.append(step)
        try:
            after = sut.api_as(args.beneficiary, "GET", "/asset/context")[1]["data"]
            step.data["rolesAfter"] = sorted(after.get("roles") or [])
            after_scopes = after.get("scopes") or []
            step.data["scopesAfter"] = after_scopes
            step.ok = len(after_scopes) <= len(scopes_before)
        except Exception as exc:  # noqa: BLE001
            step.detail = f"{type(exc).__name__}: {exc}"
            issues.append(f"撤销后能力核对失败：{step.detail}")

        # ---------------- 6. 无权限入口负例 ----------------
        step = Step("teacher01 / admin 业务授权页按钮与提示")
        steps.append(step)
        try:
            for alias in ("teacher01", "admin"):
                context, page, bad = open_as(alias, "/business-grant")
                try:
                    step.data[alias] = {
                        "pageReady": page.locator('[data-testid="business-grant-page"]').count(),
                        "queryReady": page.locator('[data-testid="business-grant-query"]').count(),
                        "create": page.locator('[data-testid="business-grant-create"]').count(),
                        "approve": page.locator('[data-testid="business-grant-approve"]').count(),
                        "revoke": page.locator('[data-testid="business-grant-revoke"]').count(),
                        "notifications": notifications(page),
                        "bad": bad,
                    }
                    step.shots.append(shot(page, f"{alias}-business-grant"))
                finally:
                    context.close()
            t = step.data["teacher01"]
            a = step.data["admin"]
            teacher_denied = (
                (t["pageReady"] == 0 and t["create"] == 0 and t["approve"] == 0)
                or (t["pageReady"] == 1 and t["queryReady"] == 1
                    and t["create"] == 0 and t["approve"] == 0)
            )
            admin_ready = (
                a["pageReady"] == 1 and a["queryReady"] == 1
                and a["create"] == 0 and a["approve"] == 0
            )
            step.ok = teacher_denied and admin_ready
            if t["create"] != 0 or a["create"] != 0:
                issues.append("无申请能力的账号仍看到『发起授权申请』按钮")
        except Exception as exc:  # noqa: BLE001
            step.detail = f"{type(exc).__name__}: {exc}"
            issues.append(f"无权限入口负例失败：{step.detail}")

        browser.close()

    result = {
        "probe": True,
        "note": "浏览器取证，不作为平台任务证据（AGENTS.md 规则 8）",
        "generatedAt": date.today().isoformat(),
        "runTag": run_tag,
        "beneficiary": args.beneficiary,
        "grantCode": grant_code,
        "steps": [s.as_dict() for s in steps],
        "issues": issues,
    }
    if not args.keep_row:
        # 只删 reason 命中本轮 run_tag 的授权行与明细；演示授权（reason 为 FIXTURE/其它前缀）不碰。
        leftover = sut.db_read(
            "SELECT grant_id, grant_code, status FROM asset_business_grant "
            "WHERE reason LIKE %s", (f"{run_tag}%",))
        for row in leftover:
            sut.db_exec("DELETE FROM asset_business_grant_role WHERE grant_id=%s", (row["grant_id"],))
            sut.db_exec("DELETE FROM asset_business_grant_event WHERE grant_id=%s", (row["grant_id"],))
            sut.db_exec("DELETE FROM asset_business_grant WHERE grant_id=%s", (row["grant_id"],))
        result["cleanedGrants"] = [dict(row) for row in leftover]

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    path = OUT_DIR / f"b1-grant-{date.today().strftime('%Y%m%d-%H%M%S')}.json"
    path.write_text(json.dumps(result, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    ok_count = sum(1 for s in steps if s.ok)
    print(f"steps {ok_count}/{len(steps)} passed")
    for s in steps:
        print(("PASS " if s.ok else "FAIL ") + s.name + (" :: " + s.detail if s.detail else ""))
    print("issues:", issues)
    print("evidence:", path)


if __name__ == "__main__":
    main()

