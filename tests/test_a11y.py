"""可访问性：离线 axe-core 扫出真实的 WCAG 违规，并进三态。"""

import secrets
import threading

import pytest
from flask import Flask
from test_mvp2 import run_worker, setup_case
from werkzeug.serving import make_server

from platform_app import a11y

BAD = """<!doctype html><html><head><meta charset="utf-8"><title>a11y</title></head><body>
  <img src="data:image/gif;base64,R0lGODlhAQABAAAAACw=" width="40" height="40">
  <button id="empty"></button>
  <a href="/x" style="color:#dddddd;background:#ffffff">低对比度链接</a>
  <style>body{font-family:Arial}</style>
</body></html>"""

GOOD = """<!doctype html><html lang="zh"><head><meta charset="utf-8"><title>ok</title></head><body>
  <main>
    <h1>标题</h1>
    <img src="data:image/gif;base64,R0lGODlhAQABAAAAACw=" width="40" height="40" alt="占位图">
    <button id="named">确定</button>
    <p style="color:#111111;background:#ffffff">正文</p>
  </main>
</body></html>"""


@pytest.fixture(scope="module", autouse=True)
def a11y_site():
    app = Flask("a11y-fixture")
    app.add_url_rule("/bad", "bad", view_func=lambda: BAD)
    app.add_url_rule("/good", "good", view_func=lambda: GOOD)
    server = make_server("127.0.0.1", 5193, app, threaded=True)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield
    server.shutdown()
    thread.join(timeout=3)


def prepare(assets, path):
    project_id = assets["project"]["id"]
    assets["call"](
        "PUT",
        f"/projects/{project_id}/environment",
        {"base_url": "http://127.0.0.1:5193", "allowed_origins": ["http://127.0.0.1:5193"]},
    )
    assets["call"](
        "PATCH",
        f"/pages/{assets['page']['id']}",
        {"name": "Fixture", "page_key": "a11y.page", "purpose": "", "path": path, "enabled": True},
    )
    setup_case(assets, [{"keyword_code": "OPEN_PAGE", "params": {"page": "a11y.page"}}])
    task = assets["call"](
        "POST",
        "/tasks",
        {"project_id": project_id, "case_ids": [assets["case"]["id"]], "viewports": ["1440x900"]},
        201,
        {"Idempotency-Key": secrets.token_hex(16)},
    )
    assets["call"]("POST", f"/tasks/{task['id']}/submit", {}, 202)
    run_worker(assets["run_app"])
    return task["id"]


def test_axe_is_vendored_offline():
    assert a11y.available(), "vendor/axe.min.js 必须随仓库交付"
    assert a11y.VENDOR.stat().st_size > 400_000


def test_bad_page_reports_real_violations(app, assets):
    assets["run_app"] = app
    task_id = prepare(assets, "/bad")
    findings = assets["call"]("GET", f"/tasks/{task_id}/findings?page_size=100")["items"]
    rules = {row["rule_id"] for row in findings if row["dimension"] == "A11Y"}
    # 这三条是 axe 的经典规则：图片缺 alt、按钮无名字、文字对比度不足
    assert "a11y.image-alt" in rules, rules
    assert "a11y.button-name" in rules or "a11y.link-name" in rules, rules
    assert any(row["severity"] in {"MAJOR", "BLOCKER"} for row in findings if row["dimension"] == "A11Y")

    report = assets["call"]("GET", f"/tasks/{task_id}/results")
    assert report["summary"]["conclusion"] == "PASS"
    assert report["quality"]["status"] in {"FAIL", "WARN"}


def test_clean_page_has_no_a11y_findings(app, assets):
    assets["run_app"] = app
    task_id = prepare(assets, "/good")
    findings = assets["call"]("GET", f"/tasks/{task_id}/findings?page_size=100")["items"]
    assert [row for row in findings if row["dimension"] == "A11Y"] == []


def test_selector_is_stabilized_for_fingerprints():
    assert a11y.stable_selector(["div.el-table:nth-child(3) > td:nth-child(2)"]) == "div.el-table > td"
    assert a11y.stable_selector("#app > main") == "#app > main"
    # Element Plus 的随机 id：不抹掉就是"每天新增一条、每天修复一条"的假三态
    assert a11y.stable_selector("#el-id-7486-2") == "#el-id-*"
    assert a11y.stable_selector("#el-id-8656-2") == "#el-id-*"
    assert a11y.stable_selector("button#el-id-1234") == "button#el-id-*"


def test_config_merges_project_overrides():
    cfg = a11y.config({"a11y": {"standard": "wcag2a", "enabled": False, "unknown": 1}})
    assert cfg["standard"] == "wcag2a" and cfg["enabled"] is False
    assert "unknown" not in cfg
