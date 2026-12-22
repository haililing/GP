# -*- coding: utf-8 -*-
"""SUT-A 界面闭环：真实角色点着走完「借用申请 → 审批 → 领取交接 → 登记归还 → 归还验收」。

和 API 探针的区别：全部在浏览器里点真实控件，每一步既看界面反馈，也查库确认状态。
这正是 A 区原来缺的一环——借用链路只有接口，没有界面闭环验证。

角色链（审批人必须是"管着该设备所在实验室"的负责人，否则 AssetScope 会让他在列表里看不到该单）：
    student01 申请 → lab_managerNN 审批 → lab_managerNN 登记领取交接
    → student01 本人归还 → lab_managerNN 归还验收通过

2026-12-01 修掉两条缺陷后，链路改回业务应有的样子（修复前脚本只能绕开）：
  · D1 借用设备下拉原写死 pageSize=200 + id 倒序（556 台 IN_USE 里 356 台选不到）→
    改成远程搜索，本脚本不再限制 device_id>=523，并断言"按资产编号能搜到该设备"。
  · D2 student/teacher 原缺 asset:loan:return（还不了自己借的东西）→ 039 补上，
    第 ④ 步现在由 student01 本人点「归还」，不再由管理员代登记。

终态：loan_status=RETURNED、inspection_status=PASSED、device_status=IN_USE。

用法：
  .venv\\Scripts\\python.exe -B scripts/verify/verify_a_ui_loop.py --front 18090
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from scripts.env import env_common as ec                    # noqa: E402

DB_NAME = "ry_asset_env_a"
MARK = f"AUI_{time.strftime('%m%d%H%M%S')}"
CREDS = json.loads((ROOT / ".local" / "ruoyi-domain-runtime" / "credentials.json").read_text(encoding="utf-8"))
FALLBACK_PWD = CREDS["lab_manager01"]["password"]   # 种子统一口令：其余 lab_managerNN 同口令
STEPS: list[tuple[str, bool, str]] = []
DROPDOWN_FLOOR = 523        # 前端 pageSize=200 + id 倒序 → 只有 id>=523 的在用设备能被选中


# ---------------------------------------------------------------- 数据库
def q(sql, args=()):
    conn = ec.connect(DB_NAME, ec.load_config())
    cur = conn.cursor()
    cur.execute(sql, args)
    row = cur.fetchall()
    cur.close()
    conn.close()
    return row


def pick_device():
    """挑设备，并带出"管着它所在实验室的负责人账号"。

    两个约束：
      · 设备 IN_USE 且无在途借用/维修，否则借不了
      · 设备所属实验室必须有 manager_user_id，否则借用单没有负责人能看到（AssetScope）

    历史注意：D1 修复前借用下拉写死 pageSize=200 + id 倒序，只有 id>=523 的设备能被选中，
    这里曾硬编码 `device_id >= 523` 绕开缺陷。039 改成远程搜索后该约束已删除。
    """
    rows = q("""
        SELECT d.device_id, d.asset_code, d.device_name, d.lab_id, l.lab_name, u.user_name
        FROM asset_device d
        JOIN asset_lab l ON l.lab_id = d.lab_id AND l.del_flag='0'
        JOIN sys_user u ON u.user_id = l.manager_user_id
        WHERE d.device_status='IN_USE' AND d.del_flag='0'
          AND NOT EXISTS (SELECT 1 FROM asset_loan x WHERE x.device_id=d.device_id AND x.del_flag='0'
                          AND x.loan_status IN ('SUBMITTED','APPROVED','BORROWED','RETURN_PENDING'))
          AND NOT EXISTS (SELECT 1 FROM asset_maintenance_order m WHERE m.device_id=d.device_id AND m.del_flag='0'
                          AND m.maintenance_status IN ('PENDING','PROCESSING','ACCEPTANCE'))
        ORDER BY d.device_id DESC
        LIMIT 1
    """)
    if not rows:
        raise SystemExit("找不到同时满足「在用无在途 + 有实验室负责人」的设备")
    r = rows[0]
    return {"id": r[0], "code": r[1], "name": r[2], "lab_id": r[3], "lab": r[4], "manager": r[5]}


def loan_of_code(code):
    rows = q("""SELECT l.loan_id, l.loan_code, l.loan_status, l.device_id, l.purpose, l.approve_remark,
                       (SELECT COUNT(*) FROM asset_loan_handover h WHERE h.loan_id=l.loan_id),
                       (SELECT COUNT(*) FROM asset_loan_return_inspection i WHERE i.loan_id=l.loan_id)
                FROM asset_loan l WHERE l.loan_code=%s""", (code,))
    return rows[0] if rows else None


def inspection_of(loan_id):
    rows = q("""SELECT inspection_status, accessory_status, condition_note
                FROM asset_loan_return_inspection WHERE loan_id=%s
                ORDER BY inspection_id DESC LIMIT 1""", (loan_id,))
    return rows[0] if rows else None


def device_status(device_id):
    rows = q("SELECT device_status FROM asset_device WHERE device_id=%s", (device_id,))
    return rows[0][0] if rows else None


def latest_marked_loan():
    rows = q("SELECT loan_code FROM asset_loan WHERE purpose LIKE %s ORDER BY loan_id DESC LIMIT 1",
             (f"{MARK}%",))
    return rows[0][0] if rows else None


# ---------------------------------------------------------------- 界面
def account(name):
    if name in CREDS:
        return CREDS[name]["userName"], CREDS[name]["password"]
    return name, FALLBACK_PWD


def dismiss_security_prompt(page):
    """登录后 RuoYi 弹「您的密码还是初始密码，请修改密码！」的安全提示，挡住后续所有点击。

    实测该 ElMessageBox 的取消按钮文本是「取消」（role=button），点它才会走 .catch 正常关闭；
    Escape / 点遮罩都无效。
    """
    closed = 0
    for _ in range(2):
        if not page.locator(".el-message-box").count():
            break
        clicked = False
        try:
            btn = page.get_by_role("button", name="取消")
            if btn.count():
                btn.first.click(timeout=4000)
                clicked = True
        except Exception:
            pass
        if not clicked:
            try:
                page.locator(".el-message-box__headerbtn").first.click(timeout=3000, force=True)
            except Exception:
                pass
        page.wait_for_timeout(800)
        closed += 1
    return closed


def nav(page, url, settle=1800):
    """整页导航 + 等渲染 + 关掉可能重弹的「安全提示」。

    page.goto 是硬导航，SPA 会重新初始化并再调一次 getInfo，
    于是每次跳页都会重新弹「初始密码」提示——只在登录后关一次是不够的。
    """
    page.goto(url, wait_until="domcontentloaded", timeout=45000)
    page.wait_for_timeout(settle)
    dismiss_security_prompt(page)
    wait_idle(page)


def wait_idle(page, timeout=8000):
    """等 el-loading 遮罩消失。表格 loading 时遮罩会拦掉所有点击，
    只 wait_for_timeout 是不够的（首屏 / 换角色后首次查询尤其慢）。"""
    try:
        page.wait_for_function("() => !document.querySelector('.el-loading-mask')", timeout=timeout)
    except Exception:
        pass
    page.wait_for_timeout(250)


def login(page, base, name):
    user, pwd = account(name)
    page.goto(base + "/", wait_until="domcontentloaded", timeout=60000)
    page.wait_for_timeout(1200)
    if page.locator("input[placeholder='账号']").count():
        page.fill("input[placeholder='账号']", user)
        page.fill("input[placeholder='密码']", pwd)
        page.click("button:has-text('登 录')")
        page.wait_for_timeout(3800)
    if "login" in page.url:
        raise SystemExit(f"{name} 登录失败")
    shutdown = dismiss_security_prompt(page)
    if shutdown:
        print("     （关掉「安全提示」弹窗）")
    return user


def check(name, ok, detail=""):
    STEPS.append((name, bool(ok), detail))
    print(f"  {'OK ' if ok else 'BAD'} {name:<36}{detail}")
    return ok


def body_text(page):
    return page.evaluate("() => document.body.innerText || ''")


def pick_option(page, select_tid, needle):
    """Element Plus filterable+remote 下拉：输入关键字触发远程搜索后选第一条可见项。

    下拉项文本是「资产编号 / 设备名」，面板是所有 el-select 共用预渲染的一堆 div，
    必须按 :visible 过滤（见 docs/testing-conventions.md §1.2 / HANDOVER 坑 20）。

    注意：remote 模式必须用 type 逐字输入才会触发 remote-method，fill 设完值不生效。
    """
    page.click(f'[data-testid="{select_tid}"]')
    page.wait_for_timeout(500)
    box = page.locator(f'[data-testid="{select_tid}"] input')
    if box.count():
        box.first.click()
        box.first.type(needle, delay=40)
        page.wait_for_timeout(1600)
    opts = page.locator(".el-select-dropdown__item:visible")
    n = opts.count()
    if not n:
        return False, 0
    for i in range(min(n, 10)):
        if needle in (opts.nth(i).inner_text() or ""):
            opts.nth(i).click()
            page.wait_for_timeout(400)
            return True, n
    opts.first.click()
    page.wait_for_timeout(400)
    return True, n


def fill_datetime(page, locator, value):
    locator.click()
    page.wait_for_timeout(300)
    locator.fill(value)
    page.keyboard.press("Enter")
    page.wait_for_timeout(400)


def fill_dialog_datetime(page, dialog_tid, value, index=0):
    direct = page.locator(f'[data-testid="{dialog_tid}"] input[placeholder="选择时间"]')
    if direct.count() > index:
        fill_datetime(page, direct.nth(index), value)
        return True
    generic = page.locator('.el-dialog input[placeholder="选择时间"]')
    if generic.count() > index:
        fill_datetime(page, generic.nth(index), value)
        return True
    return False


def prompt_ok(page, value=""):
    """处理 ElMessageBox.prompt（return.vue 的「归还说明」用它，不是 el-dialog）。

    Element Plus 的 prompt 把输入框放在 .el-message-box 里，按钮是「取消/确定」。
    """
    if not page.locator(".el-message-box").count():
        check("归还说明弹窗出现", False, "没有 .el-message-box")
        return False
    box = page.locator(".el-message-box")
    if value:
        inp = box.locator("input, textarea")
        if inp.count():
            inp.first.fill(value)
    btn = page.get_by_role("button", name="确定")
    if btn.count():
        btn.first.click(timeout=5000)
        page.wait_for_timeout(2200)
        return True
    check("归还说明弹窗的确定按钮", False, "找不到「确定」")
    return False


def search_loan(page, prefix, code):
    wait_idle(page)
    page.fill(f'[data-testid="{prefix}-filter-code"]', code)
    page.click(f'[data-testid="{prefix}-search"]')
    page.wait_for_timeout(1800)
    wait_idle(page)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--front", type=int, default=18090)
    args = ap.parse_args()
    base = f"http://127.0.0.1:{args.front}"

    dev = pick_device()
    print(f"目标设备 {dev['code']} / {dev['name']}（id={dev['id']}，实验室 {dev['lab']}）")
    print(f"审批人 {dev['manager']}  标记 {MARK}")
    print(f"起始设备状态 {device_status(dev['id'])}\n")

    now = datetime.now()
    borrow_at = (now + timedelta(minutes=5)).strftime("%Y-%m-%d %H:%M:%S")
    return_at = (now + timedelta(days=3)).strftime("%Y-%m-%d %H:%M:%S")
    row_sel_tpl = 'tr:has-text("{}")'

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        ctx = browser.new_context(viewport={"width": 1500, "height": 950})
        page = ctx.new_page()

        # ---------- ① student01 提交借用申请
        login(page, base, "student01")
        nav(page, base + "/asset/loan")
        check("打开设备借用页", page.locator('[data-testid="loan-page"]').count() == 1)

        page.click('[data-testid="loan-create"]')
        page.wait_for_timeout(1000)
        check("借用申请弹窗打开", page.locator('[data-testid="loan-create-form"]').count() == 1)

        picked, n_opts = pick_option(page, "loan-create-device", dev["code"])
        chosen = page.locator('[data-testid="loan-create-device"]').first.inner_text().strip()
        check("下拉里能选到该设备", picked and dev["code"] in chosen,
              f"可见候选 {n_opts} 条，选中 {chosen[:34]!r}")

        page.fill('[data-testid="loan-create-purpose"]', f"{MARK} 界面闭环借用")
        dts = page.locator('[data-testid="loan-create-form"] input[placeholder="选择时间"]')
        if dts.count() >= 2:
            fill_datetime(page, dts.nth(0), borrow_at)
            fill_datetime(page, dts.nth(1), return_at)
        else:
            check("找到两个日期输入框", False, f"count={dts.count()}")
        page.click('[data-testid="loan-create-submit"]')
        page.wait_for_timeout(2600)

        code = latest_marked_loan()
        if not check("提交后库里有借用单", bool(code), str(code)):
            print(body_text(page)[:800])
            ctx.close()
            browser.close()
            return finish()
        row = loan_of_code(code)
        check("借用单状态=SUBMITTED", row and row[2] == "SUBMITTED", f"{row[2] if row else '无'}")
        check("申请阶段设备仍 IN_USE", device_status(dev["id"]) == "IN_USE", str(device_status(dev["id"])))

        # ---------- ② 负责人审批
        ctx.clear_cookies()
        login(page, base, dev["manager"])
        nav(page, base + "/asset/loan")
        search_loan(page, "loan", code)
        row_sel = row_sel_tpl.format(code)
        visible = page.locator(row_sel).count()
        check("负责人能在列表里看到该单（AssetScope 放行）", visible >= 1, f"匹配 {visible} 行")
        if visible:
            page.locator(row_sel).first.locator('[data-testid="loan-approve"]').click()
            page.wait_for_timeout(900)
            if page.locator('[data-testid="loan-review-remark"]').count():
                page.fill('[data-testid="loan-review-remark"]', f"{MARK} 同意借用")
            page.click('[data-testid="loan-review-submit"]')
            page.wait_for_timeout(2400)
        row = loan_of_code(code)
        check("借用单状态=APPROVED", row and row[2] == "APPROVED", f"{row[2] if row else '无'}")

        # ---------- ③ 负责人登记领取交接
        nav(page, base + "/asset/handover")
        check("打开领取交接页", page.locator('[data-testid="loan-handover-page"]').count() == 1)
        search_loan(page, "loan-handover", code)
        if page.locator(row_sel).count():
            page.locator(row_sel).first.locator('[data-testid="loan-handover-open"]').click()
            page.wait_for_timeout(1000)
            if page.locator('[data-testid="loan-handover-recipient"]').count():
                page.fill('[data-testid="loan-handover-recipient"]', "8")   # 领取人 student01
            fill_dialog_datetime(page, "loan-handover-at", datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
            for tid, val in (("loan-handover-accessories", f"{MARK} 附件齐全"),
                             ("loan-handover-condition", f"{MARK} 外观完好")):
                if page.locator(f'[data-testid="{tid}"]').count():
                    page.fill(f'[data-testid="{tid}"]', val)
            page.click('[data-testid="loan-handover-submit"]')
            page.wait_for_timeout(2600)
        row = loan_of_code(code)
        check("借用单状态=BORROWED", row and row[2] == "BORROWED", f"{row[2] if row else '无'}")
        check("生成领取交接记录", row and row[6] == 1, f"handover={row[6] if row else '?'}")
        check("设备状态=ON_LOAN", device_status(dev["id"]) == "ON_LOAN", str(device_status(dev["id"])))

        # ---------- ④ 借用人自己归还（039 之后 student 有 asset:loan:return，这是本步的意义）
        ctx.clear_cookies()
        login(page, base, "student01")
        nav(page, base + "/asset/return")
        check("打开设备归还页", page.locator('[data-testid="loan-return-page"]').count() == 1)
        search_loan(page, "loan", code)
        if page.locator(row_sel).count():
            page.locator(row_sel).first.locator('[data-testid="loan-return"]').click()
            page.wait_for_timeout(900)
            prompt_ok(page, f"{MARK} 本人归还")
        row = loan_of_code(code)
        check("借用单状态=RETURN_PENDING", row and row[2] == "RETURN_PENDING", f"{row[2] if row else '无'}")
        insp = inspection_of(row[0]) if row else None
        check("生成归还验收记录(PENDING)", bool(insp) and insp[0] == "PENDING", f"{insp}")

        # ---------- ⑤ 负责人归还验收通过（归还验收页只对管理员角色开放，要先切回负责人）
        ctx.clear_cookies()
        login(page, base, dev["manager"])
        nav(page, base + "/asset/return-inspection")
        check("负责人打开归还验收页", page.locator('[data-testid="loan-return-inspection-page"]').count() == 1)
        search_loan(page, "loan-return-inspection", code)
        if page.locator(row_sel).count():
            page.locator(row_sel).first.locator('[data-testid="loan-return-pass-open"]').click()
            page.wait_for_timeout(1000)
            for tid, val in (("loan-return-accessories", f"{MARK} 附件齐全"),
                             ("loan-return-condition", f"{MARK} 功能正常")):
                if page.locator(f'[data-testid="{tid}"]').count():
                    page.fill(f'[data-testid="{tid}"]', val)
            page.click('[data-testid="loan-return-inspection-submit"]')
            page.wait_for_timeout(2600)
        row = loan_of_code(code)
        insp = inspection_of(row[0]) if row else None
        check("借用单状态=RETURNED", row and row[2] == "RETURNED", f"{row[2] if row else '无'}")
        check("验收状态=PASSED", bool(insp) and insp[0] == "PASSED", f"{insp}")
        check("设备状态回到 IN_USE", device_status(dev["id"]) == "IN_USE", str(device_status(dev["id"])))

        ctx.close()
        browser.close()
    return finish()


def finish():
    bad = [s for s in STEPS if not s[1]]
    print(f"\n===== {len(STEPS) - len(bad)}/{len(STEPS)} 步通过 =====")
    for name, _, detail in bad:
        print(f"  FAIL {name} :: {detail}")
    return 0 if not bad else 1


if __name__ == "__main__":
    sys.exit(main())
