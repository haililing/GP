"""A19 真浏览器页面探针（**不是 Worker 证据**）。

用途：FE-A19 的 data-testid / 文案 / 卡片是否真的在页面上。Worker 用例提交前先跑一次，
比提交后烧一次租约再发现「元素名对不上」便宜得多。

产出：``.local/aredesign/evidence/probe-a19-ui-<时间>.json``，内容标明 ``probe: true``，
不得当作任务证据（AGENTS.md 规则 8）。

用法：

    .venv\\Scripts\\python.exe scripts/verify/sut_a_redesign/probe_a19_ui.py
    .venv\\Scripts\\python.exe scripts/verify/sut_a_redesign/probe_a19_ui.py --alias teacher01
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))

from scripts.verify.sut_a_redesign.client import SutClient      # noqa: E402
from scripts.verify.sut_a_redesign.config import load_runtime    # noqa: E402
from scripts.verify.sut_a_redesign.fixtures import EVIDENCE       # noqa: E402

REQUIRED_LOAN_TESTIDS = ["loan-page", "loan-list-table", "loan-create", "loan-scope-filter"]
REQUIRED_INTERNAL_FORM_TESTIDS = [
    "loan-create-form", "loan-create-device", "loan-create-purpose",
    "loan-create-borrow-time", "loan-create-return-time", "loan-create-submit",
]
REQUIRED_EXTERNAL_TESTIDS = [
    "loan-new-external", "loan-create-org", "loan-create-contact", "loan-create-phone",
    "loan-create-idtype", "loan-create-idno", "loan-create-sponsor",
    "loan-create-policy-toggle", "loan-external-policy",
]
REQUIRED_DETAIL_TESTIDS = [
    "loan-detail-page", "loan-detail-status", "loan-detail-scope",
    "loan-approval-progress", "loan-approval-node", "loan-sponsor-card",
    "loan-sponsor-confirm", "loan-external-info", "loan-receipt-card", "loan-timeline",
]


def frontend_origin() -> str:
    env = json.loads((ROOT / ".local" / "env.json").read_text(encoding="utf-8"))
    port = (env.get("environments") or {}).get("env_a", {}).get("frontend_port") or 18090
    return f"http://127.0.0.1:{int(port)}"


def collect(page) -> list[str]:
    return sorted(set(page.evaluate(
        "() => Array.from(document.querySelectorAll('[data-testid]'))"
        ".map(e => e.getAttribute('data-testid'))")))


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--alias", default="teacher01")
    args = parser.parse_args()

    sut = SutClient(load_runtime())
    token = sut.login_as(args.alias)
    origin = frontend_origin()
    policy = sut.api_as("schclerk", "GET", "/asset/loans/policy/external")
    policy_enabled = bool(((policy[1] or {}).get("data") or {}).get("enabled")) \
        if policy[0] == 200 else None

    out: dict = {
        "probe": True,
        "note": "浏览器取证链路，不作为任务证据（AGENTS.md 规则 8）",
        "generatedAt": datetime.now().isoformat(timespec="seconds"),
        "alias": args.alias,
        "frontend": origin,
        "externalPolicy": {"http": policy[0], "enabled": policy_enabled},
        "pages": {},
        "notes": [],
    }

    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        try:
            context = browser.new_context(viewport={"width": 1440, "height": 900})
            context.add_cookies([{"name": "Admin-Token", "value": token, "url": origin}])
            page = context.new_page()
            loan: dict = {"url": None, "testids": [], "missing": [], "dialog": {}}
            page.goto(origin + "/asset/loan", wait_until="domcontentloaded", timeout=45000)
            page.wait_for_timeout(2500)
            loan["url"] = page.url
            loan["testids"] = collect(page)
            loan["missing"] = [key for key in REQUIRED_LOAN_TESTIDS if key not in loan["testids"]]
            if page.locator('[data-testid="loan-create"]').count() == 1:
                page.locator('[data-testid="loan-create"]').first.click()
                page.wait_for_timeout(1200)
                dialog_ids = collect(page)
                loan["dialog"] = {"testids": dialog_ids}
                loan["dialog"]["internalMissing"] = [
                    key for key in REQUIRED_INTERNAL_FORM_TESTIDS if key not in dialog_ids]
                # 校外字段只在「策略已开启 + 切到校外」后渲染；策略关闭或账号无 policy 权限时
                # 它们本来就不该出现 —— 探针记录状态，不把「没出现」当成缺 testid。
                switch = page.locator('[data-testid="loan-new-external"]')
                loan["dialog"]["externalSwitchCount"] = switch.count()
                loan["dialog"]["externalSwitchDisabled"] = (
                    switch.first.get_attribute("disabled") if switch.count() == 1 else None)
                if switch.count() == 1 and loan["dialog"]["externalSwitchDisabled"] is None:
                    switch.first.click()
                    page.wait_for_timeout(900)
                    ext_ids = collect(page)
                    loan["dialog"]["externalVisible"] = True
                    loan["dialog"]["externalMissing"] = [
                        key for key in REQUIRED_EXTERNAL_TESTIDS if key not in ext_ids]
                else:
                    loan["dialog"]["externalVisible"] = False
                page.keyboard.press("Escape")
                page.wait_for_timeout(600)
            else:
                out["notes"].append("当前账号看不到新建借用按钮（无 asset:loan:add）")
            out["pages"]["loan"] = loan

            # 详情：列表第一行「详情」按钮（没有任何借用单时记录为 note）
            detail: dict = {"url": None, "testids": [], "missing": []}
            page.goto(origin + "/asset/loan", wait_until="domcontentloaded", timeout=45000)
            page.wait_for_timeout(2000)
            rows = page.locator('[data-testid="loan-detail"]')
            detail["rowCount"] = rows.count()
            if rows.count():
                rows.first.click()
                page.wait_for_timeout(2000)
                detail["url"] = page.url
                detail["testids"] = collect(page)
                detail["missing"] = [key for key in REQUIRED_DETAIL_TESTIDS
                                     if key not in detail["testids"]]
            else:
                out["notes"].append("列表里没有借用单，详情页卡片未探（不伪造）")
            out["pages"]["detail"] = detail
            context.close()
        finally:
            browser.close()

    for name, item in out["pages"].items():
        if item.get("missing"):
            out["notes"].append(f"{name} 缺 testid：{item['missing']}")
        dialog = item.get("dialog") or {}
        if dialog.get("internalMissing"):
            out["notes"].append(f"{name} 新建对话框缺 testid：{dialog['internalMissing']}")
        if dialog.get("externalVisible") and dialog.get("externalMissing"):
            out["notes"].append(f"{name} 校外表单缺 testid：{dialog['externalMissing']}")

    EVIDENCE.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    path = EVIDENCE / f"probe-a19-ui-{stamp}.json"
    path.write_text(json.dumps(out, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    print(json.dumps({"evidence": str(path), "notes": out["notes"],
                      "pages": {k: {"url": v.get("url"), "missing": v.get("missing")}
                                for k, v in out["pages"].items()}},
                     ensure_ascii=False, indent=2, default=str))


if __name__ == "__main__":
    main()
