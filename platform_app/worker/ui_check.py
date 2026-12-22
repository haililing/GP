# ui_check.py　平台界面专项验收脚本。
# 通过浏览器走页面交互，供 Worker 验证模式调用。

"""Real browser verification of the platform UI, through the Worker test harness."""

import json
import os
import re
from datetime import datetime, timezone

from playwright.sync_api import expect

from platform_app.factory import ROOT

from .verification import browser_page


def ui_check():
    base = os.environ.get("GP_UI_BASE", "http://127.0.0.1:5100")
    if base not in {"http://127.0.0.1:5100", "http://127.0.0.1:5180"}:
        raise RuntimeError("UI verification is restricted to the two local platform origins")
    suffix = "-dev" if base.endswith(":5180") else ""
    creds = json.loads((ROOT / ".local/credentials.json").read_text(encoding="utf-8"))["tester"]
    case_name = "UI_" + datetime.now(timezone.utc).strftime("%H%M%S") + "_登录页状态检查"
    evidence = ROOT / "docs/evidence"
    evidence.mkdir(exist_ok=True)
    errors = []
    with browser_page() as page:

        # 验收过程中发生异常时保留诊断信息，方便回到具体界面排查。
        def capture_error(error):
            message = str(error).splitlines()[0][:300]
            for value in creds.values():
                message = message.replace(value, "[REDACTED]")
            message = re.sub(r"eyJ[\w-]+\.[\w-]+\.[\w-]+", "[TOKEN]", message)
            errors.append(message)

        page.on("pageerror", capture_error)
        page.goto(base + "/", wait_until="networkidle")
        expect(page).to_have_url(re.compile(r"/login(?:\?|$)"))
        page.get_by_placeholder("请输入平台账号").fill(creds["username"])
        page.get_by_placeholder("请输入平台密码").fill(creds["password"])
        page.get_by_role("button", name="登录", exact=True).click()
        page.get_by_role("heading", name=re.compile("测试工作台")).wait_for()
        # A new project has no environment row until explicitly saved.
        page.get_by_role("button", name=re.compile("新建项目")).click()
        project_dialog = page.get_by_role("dialog", name="新建项目", exact=True)
        project_dialog.get_by_label("业务名称", exact=True).fill(case_name + "_资产验证")
        project_dialog.get_by_role("button", name="保存项目", exact=True).click()
        page.get_by_role("tab", name="环境与凭据", exact=True).click()
        expect(page.get_by_label("访问地址", exact=True)).to_have_value("http://127.0.0.1")
        with page.expect_response(
            lambda r: "/environment" in r.url and r.request.method == "PUT"
        ) as env_saved:
            page.get_by_role("button", name="保存环境", exact=True).click()
        if env_saved.value.status != 200:
            raise RuntimeError("UI default environment save failed")
        for tab_name, kind_name, values in [
            ("页面", "页面", {"业务名称": "UI 登录页", "页面路径": "/login"}),
            ("元素", "元素", {"业务名称": "UI 账号输入", "主定位值": 'input[placeholder="账号"]'}),
            ("页面状态", "页面状态", {"业务名称": "UI 登录状态", "项目内唯一状态标识": "UILoginReady"}),
        ]:
            page.get_by_role("tab", name=tab_name, exact=True).click()
            page.get_by_role("button", name=re.compile("新建" + kind_name)).click()
            asset_dialog = page.get_by_role("dialog", name="新建" + kind_name, exact=True)
            for label, value in values.items():
                asset_dialog.get_by_label(label, exact=True).fill(value)
            if kind_name == "页面状态":
                asset_dialog.get_by_placeholder("URL 判断目标").fill("/login")
            asset_dialog.get_by_role("button", name="保存" + kind_name, exact=True).click()
            expect(asset_dialog).not_to_be_visible(timeout=5000)
        page.get_by_role("button", name=re.compile("RuoYi · 登录与公告查询")).click()
        page.get_by_role("tab", name="测试用例", exact=True).click()
        page.get_by_role("button", name=re.compile("新建用例")).click()
        dialog = page.get_by_role("dialog", name="新建用例", exact=True)
        dialog.get_by_label("业务名称", exact=True).fill(case_name)
        dialog.get_by_role("button", name="保存用例", exact=True).click()
        row = page.get_by_role("row").filter(has_text=case_name)
        row.get_by_role("button", name="编排步骤", exact=True).click()
        page.get_by_role("button", name=re.compile("添加步骤")).click()
        dialog = page.get_by_role("dialog", name="添加步骤", exact=True)
        dialog.get_by_label("项目内路径", exact=True).fill("/login")
        field = dialog.locator(".el-form-item").filter(
            has=page.locator("label").filter(has_text="后置状态（可选）")
        )
        field.locator(".el-select__wrapper").click()
        page.get_by_role("option", name="登录表单可用", exact=True).click()
        dialog.get_by_role("button", name="加入步骤列表", exact=True).click()
        with page.expect_response(lambda r: "/steps" in r.url and r.request.method == "PUT") as saved:
            page.get_by_role("button", name="校验并保存步骤", exact=True).click()
        if saved.value.status != 200:
            raise RuntimeError("UI step save failed")
        page.get_by_role("tab", name="执行任务", exact=True).click()
        page.locator(".run-box .el-select__wrapper").click()
        page.get_by_role("option", name=case_name, exact=True).click()
        page.keyboard.press("Escape")
        with page.expect_response(
            lambda r: r.url.endswith("/tasks") and r.request.method == "POST"
        ) as created:
            page.get_by_role("button", name=re.compile("提交执行")).click()
        task_id = created.value.json()["data"]["id"]
        drawer = page.locator(".el-drawer")
        drawer.get_by_text(re.compile("生命周期：.*COMPLETED")).wait_for(timeout=30000)
        drawer.get_by_text(case_name, exact=True).click()
        drawer.locator(".result-step").get_by_text("通过", exact=True).wait_for()
        page.wait_for_function(
            "document.querySelector('.el-collapse-item__wrap')?.getBoundingClientRect().height > 150"
        )
        page.screenshot(
            path=str(evidence / f"platform-result{suffix}.png"), full_page=False, animations="disabled"
        )
        drawer.locator("button.el-drawer__close-btn").click()
        demo = json.loads((ROOT / ".local/demo.json").read_text(encoding="utf-8"))
        real_task_id = demo["latest_verified_task_id"]
        real_row = page.get_by_role("row").filter(has=page.get_by_text(str(real_task_id), exact=True))
        real_row.get_by_role("button", name="查看结果", exact=True).click()
        drawer.get_by_text("02 前置状态故意失败（预期 FAIL）", exact=True).click()
        failed_step = drawer.locator(".result-step").filter(has_text="PRECONDITION_FAILED")
        expect(failed_step).to_be_visible()
        failed_step.get_by_role("button", name="查看截图", exact=True).click()
        preview = page.get_by_role("dialog", name="执行证据", exact=True)
        expect(preview).to_be_visible()
        expect(preview.locator("img")).to_be_visible()
        page.wait_for_function("document.querySelector('img[alt=执行截图]')?.naturalWidth > 0")
        page.screenshot(path=str(evidence / f"platform-ruoyi-failure{suffix}.png"), full_page=False)
        preview.locator("button.el-dialog__headerbtn").click()
        drawer.locator("button.el-drawer__close-btn").click()
        page.reload(wait_until="networkidle")
        page.get_by_role("heading", name=re.compile("测试工作台")).wait_for()
        expect(page).not_to_have_url(re.compile("/login"))
        page.goto(base + "/settings", wait_until="networkidle")
        expect(page).to_have_url(base + "/")
        page.screenshot(path=str(evidence / f"platform-workspace{suffix}.png"), full_page=False)
        if errors:
            (ROOT / f".local/ui-errors{suffix}.json").write_text(
                json.dumps(errors, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            raise RuntimeError("Platform UI emitted browser errors")
        result = {
            "passed": True,
            "task_id": task_id,
            "case_name": case_name,
            "checks": [
                "未登录路由拦截",
                "真实平台登录",
                "UI 创建项目和保存默认环境",
                "UI 创建页面、元素和页面状态",
                "UI 创建用例",
                "UI 添加并保存状态步骤",
                "UI 提交任务",
                "独立 Worker 执行",
                "结果/日志显示",
                "真实 RuoYi 状态失败展示",
                "授权截图预览",
                "刷新恢复登录",
                "非管理员设置路由拒绝",
            ],
            "browser_errors": len(errors),
        }
        result["origin"] = base
        result["reviewed_ruoyi_task_id"] = real_task_id
        (ROOT / f".local/ui-check{suffix}.json").write_text(
            json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        print(
            f"Platform UI verification passed; task={task_id}; {len(result['checks'])} checks; zero browser errors"
        )
