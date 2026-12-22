"""Phase 2 batch 1 UI walkthrough: login, visit each route, capture hook/toasts/errors.

Run from the repository root with the RuoYi stack on 18080 and the credentials file
in `.local/ruoyi-domain-runtime/credentials.json`.
"""
import json
from pathlib import Path

from playwright.sync_api import sync_playwright

cred_path = Path(".local/ruoyi-domain-runtime/credentials.json")
creds = json.loads(cred_path.read_text(encoding="utf-8"))
out = Path(".local/phase2-ui")
out.mkdir(parents=True, exist_ok=True)
base = "http://127.0.0.1:18080"

routes = [
    ("available-assets", "/asset/available-assets", "phase2-available-assets-page"),
    ("reservations", "/asset/reservations", "phase2-reservations-page"),
    ("reservation-review", "/asset/reservations/review", "phase2-reservation-review-page"),
    ("reservation-mine", "/asset/reservations/mine", "phase2-reservations-page"),
    ("usage-records", "/asset/usage-records", "phase2-usage-records-page"),
    ("technical", "/asset/technical", "phase2-technical-file-page"),
    ("accessories", "/asset/accessories", "phase2-accessories-page"),
    ("transfer", "/asset/transfer", "phase2-transfers-page"),
    ("transfer-history", "/asset/transfer/history", "phase2-transfer-history-page"),
]

report = []
with sync_playwright() as p:
    browser = p.chromium.launch(headless=True)
    ctx = browser.new_context(viewport={"width": 1600, "height": 1000})
    page = ctx.new_page()
    errors = []
    page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
    page.on("pageerror", lambda e: errors.append("pageerror: " + str(e)))
    page.goto(base + "/login", wait_until="networkidle")
    page.fill('input[placeholder="账号"]', creds["asset_mgr"]["userName"])
    page.fill('input[placeholder="密码"]', creds["asset_mgr"]["password"])
    page.click('button:has-text("登")')
    page.wait_for_url(lambda u: "/login" not in u, timeout=30000)
    print("logged in:", page.url)
    for name, path, hook in routes:
        errors.clear()
        page.goto(base + path, wait_until="networkidle", timeout=30000)
        page.wait_for_timeout(1200)
        toasts = [t.strip() for t in page.locator(".el-message--error").all_inner_texts() if t.strip()]
        hook_count = page.locator(f'[data-testid="{hook}"]').count()
        rows = page.locator("tbody tr").count()
        page.screenshot(path=str(out / f"{name}.png"), full_page=False)
        report.append({"route": path, "hook": hook, "hook_count": hook_count, "table_rows": rows,
                       "toasts": toasts, "errors": list(errors)[:5], "url": page.url})
        state = "OK" if hook_count and not toasts and not errors else "CHECK"
        print(f"{state:5} {path:36} hook={hook_count} rows={rows} toasts={toasts[:2]} errors={len(errors)}")
        for e in list(errors)[:3]:
            print("      !", e[:160])
    browser.close()

json.dump(report, open(out / "walkthrough.json", "w", encoding="utf-8"), ensure_ascii=False, indent=2)
print("\nresult:", out / "walkthrough.json")
