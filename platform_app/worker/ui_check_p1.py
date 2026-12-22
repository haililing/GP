# ui_check_p1.py　早期功能界面验收流程。
# 集中检查多项界面操作并保存验收证据。

"""Real platform P1 UI acceptance, entered only through the Worker verification harness."""

import json
import os
import re
import secrets
from datetime import datetime, timezone

import requests
from playwright.sync_api import expect

from platform_app.factory import ROOT
from scripts.mvp2_client import BASE, Client
from .verification import browser_page


def ui_check_p1():
    base = os.environ.get("GP_UI_BASE", "http://127.0.0.1:5100")
    if base not in {"http://127.0.0.1:5100", "http://127.0.0.1:5180"}:
        raise RuntimeError("Only verified local platform origins are authorized")
    suffix = "-dev" if base.endswith(":5180") else ""
    admin, client = Client("admin"), Client()
    manifest = json.loads((ROOT / ".local/p1.json").read_text(encoding="utf-8"))
    credentials = json.loads((ROOT / ".local/credentials.json").read_text(encoding="utf-8"))
    marker = secrets.token_hex(4)
    username, password, replacement = "p1_ui_" + marker, secrets.token_urlsafe(18), secrets.token_urlsafe(20)
    user_id, checks, errors = None, [], []
    result = {"origin": base, "verified_at": datetime.now(timezone.utc).isoformat(), "passed": False}
    evidence_path = ROOT / f"docs/evidence/platform-p1-ui{suffix}.json"

    # 把当前页面的证据保存动作封装在同一处，便于各检查点复用。
    def save():
        result.update({"checks": checks, "browser_errors": errors, "managed_user_id": user_id})
        serialized = json.dumps(result, ensure_ascii=False, indent=2)
        assert password not in serialized and replacement not in serialized
        assert all(c["password"] not in serialized for c in credentials.values())
        evidence_path.write_text(serialized, encoding="utf-8")

    with browser_page() as page:
        page.on("pageerror", lambda error: errors.append(type(error).__name__))
        try:
            page.goto(base + "/users", wait_until="networkidle")
            result["login_destination"] = page.url
            page.get_by_placeholder("请输入平台账号").fill(credentials["admin"]["username"])
            page.get_by_placeholder("请输入平台密码").fill(credentials["admin"]["password"])
            page.get_by_role("button", name="登录", exact=True).click()
            page.get_by_role("heading", name=re.compile("^用户管理")).wait_for(timeout=15000)
            page.get_by_role("button", name="新增用户", exact=True).click()
            dialog = page.get_by_role("dialog", name="新增用户", exact=True)
            dialog.locator(".el-form-item").filter(has_text="用户名").locator("input").fill(username)
            dialog.locator('input[type="password"]').fill(password)
            with page.expect_response(
                lambda r: r.url.endswith("/users") and r.request.method == "POST"
            ) as created:
                dialog.get_by_role("button", name="保存用户", exact=True).click()
            assert created.value.status == 201
            user_id = created.value.json()["data"]["id"]
            page.get_by_placeholder("搜索用户名").fill(username)
            page.get_by_role("button", name="查询", exact=True).click()
            row = page.locator(".el-table__row").filter(has=page.get_by_text(username, exact=True))
            expect(row).to_be_visible()
            row.get_by_role("button", name="编辑", exact=True).click()
            edit = page.get_by_role("dialog", name="编辑用户", exact=True)
            edit.locator(".el-form-item").filter(has_text="用户名").locator("input").fill(username + "_edit")
            edit.get_by_role("button", name="保存用户", exact=True).click()
            username += "_edit"
            page.get_by_placeholder("搜索用户名").fill(username)
            page.get_by_role("button", name="查询", exact=True).click()
            row = page.locator(".el-table__row").filter(has=page.get_by_text(username, exact=True))
            row.get_by_role("button", name="停用", exact=True).click()
            page.get_by_role("dialog", name="用户状态", exact=True).get_by_role(
                "button", name="确定", exact=True
            ).click()
            expect(row.get_by_role("button", name="启用", exact=True)).to_be_visible()
            row.get_by_role("button", name="启用", exact=True).click()
            page.get_by_role("dialog", name="用户状态", exact=True).get_by_role(
                "button", name="确定", exact=True
            ).click()
            expect(row.get_by_role("button", name="停用", exact=True)).to_be_visible()
            row.get_by_role("button", name="重置密码", exact=True).click()
            reset = page.get_by_role("dialog", name="重置密码", exact=True)
            reset.locator('input[type="password"]').fill(replacement)
            reset.get_by_role("button", name="保存用户", exact=True).click()
            expect(reset).not_to_be_visible()
            with requests.Session() as isolated:
                assert (
                    isolated.post(
                        BASE + "/auth/login", json={"username": username, "password": password}, timeout=10
                    ).status_code
                    == 401
                )
                assert (
                    isolated.post(
                        BASE + "/auth/login", json={"username": username, "password": replacement}, timeout=10
                    ).status_code
                    == 200
                )
            checks += ["用户UI新增", "用户UI编辑名称", "用户UI停用与启用", "用户UI重置密码并验证新旧密码"]
            page.screenshot(
                path=str(ROOT / f"docs/evidence/platform-p1-users{suffix}.png"), animations="disabled"
            )
            page.get_by_role("link", name=re.compile("关键字帮助")).click()
            expect(page.locator(".keyword-card")).to_have_count(6)
            expect(
                page.locator(".keyword-card").filter(
                    has=page.get_by_role("heading", name=re.compile("SELECT"))
                )
            ).to_contain_text("aria-controls")
            checks.append("两角色可读的完整六关键字帮助")
            page.screenshot(
                path=str(ROOT / f"docs/evidence/platform-p1-help{suffix}.png"), animations="disabled"
            )
            page.get_by_role("link", name=re.compile("测试工作台")).click()
            project = client.call("GET", f"/projects/{manifest['project_id']}")
            page.locator(".project-item").filter(has=page.get_by_text(project["name"], exact=True)).click()
            page.get_by_role("tab", name="测试用例", exact=True).click()
            source_case = client.call("GET", f"/test-cases/{manifest['preparation_case_id']}")
            row = page.locator(".el-table__row").filter(has=page.get_by_text(source_case["name"], exact=True))
            row.get_by_role("button", name="复制用例", exact=True).click()
            prompt = page.get_by_role("dialog", name="复制用例", exact=True)
            prompt.locator("input").fill("P1_UI_独立准备副本_" + marker)
            with page.expect_response(
                lambda r: r.url.endswith("/copy") and r.request.method == "POST"
            ) as copied:
                prompt.get_by_role("button", name="确定", exact=True).click()
            assert copied.value.status == 201
            result["copied_case_id"] = copied.value.json()["data"]["id"]
            expect(page.locator(".step-row")).to_have_count(6)
            page.get_by_role("tab", name="准备模板", exact=True).click()
            page.get_by_role("button", name="从用例创建模板", exact=True).click()
            template_dialog = page.get_by_role("dialog", name="从用例创建准备模板", exact=True)
            template_dialog.locator(".el-form-item").filter(has_text="模板名称").locator("input").fill(
                "P1_UI_准备模板_" + marker
            )
            template_dialog.locator(".el-select__wrapper").click()
            page.get_by_role("option", name=source_case["name"], exact=True).click()
            with page.expect_response(
                lambda r: r.url.endswith("/step-templates") and r.request.method == "POST"
            ) as templated:
                template_dialog.get_by_role("button", name="创建独立模板", exact=True).click()
            assert templated.value.status == 201
            result["template_id"] = templated.value.json()["data"]["id"]
            expect(page.locator(".step-row")).to_have_count(6)
            page.get_by_role("button", name="校验并保存步骤", exact=True).click()
            page.get_by_role("button", name="返回模板", exact=True).click()
            page.get_by_role("tab", name="测试用例", exact=True).click()
            row = page.locator(".el-table__row").filter(
                has=page.get_by_text("P1_UI_独立准备副本_" + marker, exact=True)
            )
            row.get_by_role("button", name="编排步骤", exact=True).click()
            page.locator(".template-apply .el-select__wrapper").click()
            page.get_by_role("option", name="P1_UI_准备模板_" + marker, exact=True).click()
            page.get_by_role("button", name="保存并展开模板", exact=True).click()
            expect(page.locator(".step-row")).to_have_count(12)
            checks += ["UI复制为独立用例", "UI从准备用例创建并编辑模板", "UI展开为目标用例12条独立步骤"]
            page.screenshot(
                path=str(ROOT / f"docs/evidence/platform-p1-templates{suffix}.png"), animations="disabled"
            )
            task = client.task(manifest["project_id"], [manifest["cancellation_case_id"]])
            result["cancel_task_id"] = task["id"]
            page.get_by_role("link", name=re.compile("全局任务监控")).click()
            page.get_by_placeholder("任务ID", exact=True).fill(str(task["id"]))
            page.get_by_role("button", name="查询任务", exact=True).click()
            task_row = page.locator(".el-table__row").filter(
                has=page.get_by_text(str(task["id"]), exact=True)
            )
            expect(task_row).to_contain_text("第7步 WAIT", timeout=35000)
            page.screenshot(
                path=str(ROOT / f"docs/evidence/platform-p1-progress{suffix}.png"), animations="disabled"
            )
            task_row.get_by_role("button", name="取消任务", exact=True).click()
            cancel = page.get_by_role("dialog", name="取消任务", exact=True)
            cancel.locator("input").fill("P1实际界面只读任务取消")
            cancel.get_by_role("button", name="确定", exact=True).click()
            expect(task_row).to_contain_text("已取消", timeout=20000)
            task_row.get_by_role("button", name="查看结果", exact=True).click()
            expect(page.locator(".task-report")).to_contain_text("P1实际界面只读任务取消")
            page.screenshot(
                path=str(ROOT / f"docs/evidence/platform-p1-cancel{suffix}.png"), animations="disabled"
            )
            page.locator(".el-dialog").filter(has=page.locator(".task-report")).locator(
                "button.el-dialog__headerbtn"
            ).click()
            checks += [
                "全局UI按任务筛选与实际当前步骤",
                "管理员UI带原因取消实际Worker任务",
                "取消报告保留原因和真实进度",
            ]
            page.get_by_role("link", name=re.compile("系统日志")).click()
            page.get_by_placeholder("任务ID", exact=True).fill(str(task["id"]))
            page.get_by_role("button", name="查询日志", exact=True).click()
            expect(page.locator(".el-table")).to_contain_text("TASK_CANCEL_REQUESTED")
            expect(page.locator(".el-table")).to_contain_text("TASK_CANCELLED")
            page.screenshot(
                path=str(ROOT / f"docs/evidence/platform-p1-logs{suffix}.png"), animations="disabled"
            )
            checks.append("系统日志UI关联取消审计与Worker真实事件")
            # Switch to tester, prove administrator routes are rejected on actual navigation.
            page.get_by_role("button", name="退出", exact=True).click()
            page.get_by_placeholder("请输入平台账号").fill(credentials["tester"]["username"])
            page.get_by_placeholder("请输入平台密码").fill(credentials["tester"]["password"])
            page.get_by_role("button", name="登录", exact=True).click()
            page.get_by_role("heading", name=re.compile("^测试工作台")).wait_for()
            page.goto(base + "/users", wait_until="networkidle")
            expect(page).to_have_url(base + "/")
            page.get_by_role("link", name=re.compile("关键字帮助")).click()
            expect(page.locator(".keyword-card")).to_have_count(6)
            checks.append("测试人员管理路由拦截及帮助访问")
            assert not errors
            result["passed"] = True
            save()
        except Exception as error:
            result["failure_type"] = type(error).__name__
            page.screenshot(
                path=str(ROOT / f"docs/evidence/platform-p1-ui-failure{suffix}.png"),
                mask=[page.locator('input[type="password"]')],
            )
            save()
            raise
        finally:
            if user_id:
                admin.call(
                    "PATCH", f"/users/{user_id}", {"username": username, "role": "tester", "enabled": False}
                )
    print(f"P1 UI verified: {len(checks)} checks; no browser errors; origin={base}", flush=True)
