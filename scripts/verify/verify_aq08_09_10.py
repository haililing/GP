# -*- coding: utf-8 -*-
"""逐页验证 AQ-08/09/10（headless，打 env_a 前端 18090）。

按页面真实结构驱动（几个坑都是驱动方式，不是数据）：
  · 维修处理记录在 el-drawer 里用 el-timeline 渲染，不是表格；
  · 技术档案 / 保管历史都要先选设备，且下拉是 filterable——直接点第一个选项会选到没有数据的设备；
  · check() 不能用 bool(值) 比字符串。

  AQ-10 lab_manager01 打开工作台 → 应为「管理工作台」/ roleView=manager
  AQ-08 维修工单首行「处理记录」→ 时间线有节点
  AQ-08 保养计划首行「记录」→ 执行记录有行
  AQ-09 技术档案（选 2020-DZ-0001）→ 有行
  AQ-09 保管历史（选 2020-DZ-0001）→ 有行
  AQ-09 验收上架 → 有行
"""
import sys

from playwright.sync_api import sync_playwright

sys.path.insert(0, r"D:\GP-WebAutoTest")
from platform_app.factory import create_app                      # noqa: E402
from platform_app.models import RoleBinding, SecretConfig, db    # noqa: E402
from platform_app.security import decrypt_secret                  # noqa: E402

BASE = "http://127.0.0.1:18090"
KNOWN_DEVICE = "2020-DZ-0001"   # 有 2 条档案 + 1 条保管记录


def cred(role, project=17):
    app = create_app()
    with app.app_context():
        binding = db.session.scalar(db.select(RoleBinding).where(
            RoleBinding.project_id == project, RoleBinding.role_key == role))
        secret_name = binding.secret_name if binding else role
        u = db.session.scalar(db.select(SecretConfig).where(
            SecretConfig.project_id == project, SecretConfig.name == f"{secret_name}.username"))
        p = db.session.scalar(db.select(SecretConfig).where(
            SecretConfig.project_id == project, SecretConfig.name == f"{secret_name}.password"))
        if not u or not p:
            raise SystemExit(f"角色 {role}（secret={secret_name}）没有可用凭据")
        return decrypt_secret(u), decrypt_secret(p)


def login(page, user, pwd):
    page.goto(BASE + "/", wait_until="domcontentloaded", timeout=60000)
    page.wait_for_timeout(1300)
    if page.locator("input[placeholder='账号']").count():
        page.fill("input[placeholder='账号']", user)
        page.fill("input[placeholder='密码']", pwd)
        page.click("button:has-text('登 录')")
    page.wait_for_timeout(3500)


def pick_device(page, select_selector, asset_code):
    """filterable 的 el-select：点开 → 输入资产编号 → 点唯一选项。"""
    page.locator(select_selector).first.click()
    page.wait_for_timeout(500)
    combo = page.locator('.el-select__popper:visible input, .el-select-dropdown input').first
    if combo.count():
        combo.fill(asset_code)
        page.wait_for_timeout(700)
    opt = page.locator('.el-select-dropdown__item', has_text=asset_code).first
    if opt.count():
        opt.click()
        page.wait_for_timeout(600)
        return True
    return False


def main():
    ok, bad = [], []

    def check(name, value, expected=True):
        if isinstance(expected, bool):
            good = bool(value) == expected
        else:
            good = str(value).strip() == str(expected)
        (ok if good else bad).append(f"{name} = {value!r}")

    with sync_playwright() as p:
        b = p.chromium.launch(headless=True)
        page = b.new_page(viewport={"width": 1440, "height": 900})

        # AQ-10
        login(page, *cred("lab_manager"))
        page.wait_for_timeout(1800)
        title_el = page.locator('[data-testid="dashboard-role-title"]')
        check("AQ-10 工作台标题", title_el.inner_text().strip() if title_el.count() else "(缺失)", "管理工作台")
        check("AQ-10 roleView", page.locator('[data-testid="asset-dashboard"]').get_attribute("data-role-view"), "manager")

        # AQ-08 维修处理记录（drawer + timeline）
        login(page, *cred("reviewer"))
        page.goto(BASE + "/maintenance/order", wait_until="domcontentloaded", timeout=60000)
        page.wait_for_timeout(2500)
        btn = page.locator('[data-testid="maintenance-open-records"]')
        if btn.count():
            btn.first.click()
            page.wait_for_timeout(1800)
            nodes = page.locator('[data-testid="maintenance-records"] .el-timeline-item')
            check("AQ-08 维修处理记录节点数", nodes.count())
        else:
            bad.append("AQ-08 找不到 maintenance-open-records")

        # AQ-08 保养执行记录
        page.goto(BASE + "/maintenance/plan", wait_until="domcontentloaded", timeout=60000)
        page.wait_for_timeout(2500)
        rec = page.locator('[data-testid="plan-records"]')
        if rec.count():
            rec.first.click()
            page.wait_for_timeout(1800)
            rows = page.locator('.el-dialog:visible .el-table__body tr, .el-drawer:visible .el-table__body tr')
            check("AQ-08 保养执行记录行数", rows.count())
        else:
            bad.append("AQ-08 找不到 plan-records")

        # AQ-09 技术档案
        page.goto(BASE + "/asset/technical", wait_until="domcontentloaded", timeout=60000)
        page.wait_for_timeout(2500)
        if pick_device(page, '[data-testid="device-technical-device"]', KNOWN_DEVICE):
            page.wait_for_timeout(1500)
            check("AQ-09 技术档案行数", page.locator(".el-table__body tr").count())
        else:
            bad.append("AQ-09 技术档案选不到已知设备")

        # AQ-09 保管历史
        page.goto(BASE + "/asset/custody", wait_until="domcontentloaded", timeout=60000)
        page.wait_for_timeout(2200)
        if pick_device(page, '[data-testid="device-custody-device"]', KNOWN_DEVICE):
            page.locator('[data-testid="device-custody-search"]').first.click()
            page.wait_for_timeout(1600)
            check("AQ-09 保管历史行数", page.locator('[data-testid="device-custody-table"] tbody tr').count())
        else:
            bad.append("AQ-09 保管历史选不到已知设备")

        # AQ-09 验收上架
        page.goto(BASE + "/asset/acceptance", wait_until="domcontentloaded", timeout=60000)
        page.wait_for_timeout(2200)
        check("AQ-09 验收上架行数", page.locator(".el-table__body tr").count())

        b.close()

    print("== 通过 ==")
    for line in ok:
        print("  ✅", line)
    print("== 未通过 ==")
    for line in bad:
        print("  ❌", line)
    print(f"\n{len(ok)}/{len(ok) + len(bad)} 项通过")
    return 0 if not bad else 1


if __name__ == "__main__":
    sys.exit(main())
