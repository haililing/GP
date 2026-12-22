# ui_check_mvp2.py　历史阶段的界面回归检查。
# 覆盖报告展示与定位诊断等交互。

"""Real platform UI report/locator verification, confined to Worker harness."""

import json
import os
import re
from datetime import datetime, timezone

from playwright.sync_api import expect

from platform_app.factory import ROOT
from scripts.mvp2_client import Client
from .verification import browser_page


# 由专门的验证入口启动，按预设场景检查界面。正式项目任务走运行器。
def ui_check_mvp2():
    base = os.environ.get("GP_UI_BASE", "http://127.0.0.1:5100")
    if base not in {"http://127.0.0.1:5100", "http://127.0.0.1:5180"}:
        raise RuntimeError("Only the verified local platform origins are authorized")
    evidence = json.loads((ROOT / "docs/evidence/ruoyi-mvp2.json").read_text(encoding="utf-8"))
    verified = [r for r in evidence["runs"] if r["passed"] and r.get("cleanup", {}).get("success")][-1]
    report = verified["report"]
    tid, case = report["task"]["id"], report["cases"][0]
    step = case["steps"][10]  # Required-field validation assertion, before any business write.
    link = f"/?task={tid}&case={case['id']}&step={step['id']}"
    credentials = json.loads((ROOT / ".local/credentials.json").read_text(encoding="utf-8"))["tester"]
    errors, checks = [], []
    suffix = "-dev" if base.endswith(":5180") else ""
    with browser_page() as page:
        page.on("pageerror", lambda error: errors.append(type(error).__name__))
        page.goto(base + link, wait_until="networkidle")
        expect(page).to_have_url(re.compile(r"/login\?redirect="))
        page.get_by_placeholder("请输入平台账号").fill(credentials["username"])
        page.get_by_placeholder("请输入平台密码").fill(credentials["password"])
        page.get_by_role("button", name="登录", exact=True).click()
        drawer = page.locator(".el-drawer")
        drawer.get_by_text(re.compile("生命周期：.*COMPLETED")).wait_for(timeout=15000)
        expect(drawer.locator(".result-distribution")).to_be_visible()
        focused = drawer.locator(".focused-step")
        expect(focused).to_contain_text("公告标题必填提示")
        expect(drawer.locator(".subheading")).to_contain_text("所选步骤")
        expect(drawer.locator(".log-row")).to_have_count(2)
        checks += ["未登录报告深链接在登录后恢复", "用例统计与分布图", "冻结步骤及关联日志定位"]
        focused.locator("summary").filter(has_text="断言与前后状态实测").click()
        expect(focused).to_contain_text("公告标题不能为空")
        page.screenshot(
            path=str(ROOT / f"docs/evidence/platform-mvp2-report{suffix}.png"), animations="disabled"
        )
        drawer.locator(".el-drawer__body").evaluate("element => { element.scrollTop = 0; }")
        page.screenshot(
            path=str(ROOT / f"docs/evidence/platform-mvp2-summary{suffix}.png"), animations="disabled"
        )
        focused.get_by_role("button", name="查看截图", exact=True).click()
        preview = page.get_by_role("dialog", name="执行证据", exact=True)
        expect(preview).to_be_visible()
        page.wait_for_function("document.querySelector('img[alt=执行截图]')?.naturalWidth > 0")
        page.screenshot(
            path=str(ROOT / f"docs/evidence/platform-mvp2-evidence{suffix}.png"), animations="disabled"
        )
        preview.locator("button.el-dialog__headerbtn").click()
        checks.append("已认证截图显示真实必填失败现场")
        page.reload(wait_until="networkidle")
        expect(drawer.locator(".focused-step")).to_contain_text("公告标题必填提示", timeout=15000)
        expect(page).to_have_url(base + link)
        checks.append("刷新恢复登录态及报告用例/步骤位置")
        drawer.get_by_role("button", name="全部任务日志", exact=True).click()
        expect(drawer.locator(".subheading")).to_contain_text("整个任务")
        expect(drawer.locator(".log-row")).to_have_count(len(verified["logs"]))
        drawer.locator("button.el-drawer__close-btn").click()
        expect(page).to_have_url(base + "/")
        page.get_by_role("tab", name="元素", exact=True).click()
        row = page.get_by_role("row").filter(has=page.get_by_text("公告标题查询", exact=True))
        row.get_by_role("button", name="定位诊断", exact=True).click()
        dialog = page.get_by_role("dialog", name="单元素定位诊断", exact=True)
        dialog.locator(".el-select__wrapper").click()
        page.get_by_role("option", name="诊断准备：独立登录并打开通知公告（只读）", exact=True).click()
        expect(dialog).to_contain_text("准备步骤可能修改业务数据")
        dialog.get_by_role("spinbutton").fill("15000")
        with page.expect_response(lambda r: "/validate" in r.url and r.request.method == "POST") as response:
            dialog.get_by_role("button", name="提交定位诊断", exact=True).click()
        result = response.value.json()
        assert response.value.status == 202
        diagnostic_id = result["data"]["id"]
        drawer.locator(".probe-result").get_by_text("唯一可见", exact=True).wait_for(timeout=45000)
        expect(drawer.locator(".probe-result")).to_contain_text("匹配数 1")
        page.screenshot(
            path=str(ROOT / f"docs/evidence/platform-mvp2-diagnostic{suffix}.png"), animations="disabled"
        )
        checks += ["报告可切换全部任务日志", "UI提交准备用例定位诊断", "串行Worker真实观察并显示匹配数量"]
        assert not errors, "Platform emitted browser errors"
    actual = Client().call("GET", f"/tasks/{diagnostic_id}/results")
    assert actual["probe_result"]["success"] and actual["summary"]["conclusion"] == "PASS"
    result = {
        "passed": True,
        "verified_at": datetime.now(timezone.utc).isoformat(),
        "origin": base,
        "report_task_id": tid,
        "diagnostic_task_id": diagnostic_id,
        "checks": checks,
        "browser_errors": errors,
    }
    (ROOT / f"docs/evidence/platform-mvp2-ui{suffix}.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(
        f"MVP-2 UI verified: {len(checks)} checks; report={tid}; diagnostic={diagnostic_id}; no browser errors"
    )
