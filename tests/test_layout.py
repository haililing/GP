"""布局审计：同一个页面在两个视口下，只有一个该报问题。

这是"矩阵 + 布局"配合起来才有意义的最小证明：宽屏正常、窄屏溢出，
如果平台只跑 1440 就永远发现不了。
"""

import secrets
import threading

import pytest
from flask import Flask
from test_mvp2 import run_worker, setup_case
from werkzeug.serving import make_server

BAD = """<!doctype html><html><head><meta charset="utf-8"><style>
  body{margin:8px;font-family:Arial}
</style></head><body>
  <div id="wide" style="width:900px;height:40px;background:#eee">宽块</div>
  <button id="tiny" style="width:30px;height:20px">x</button>
  <div id="trunc" style="width:80px;overflow:hidden;white-space:nowrap">一段很长很长很长的文本</div>
  <span id="small" style="font-size:8px">很小的字</span>
</body></html>"""

GOOD = """<!doctype html><html><head><meta charset="utf-8"><style>
  body{margin:8px;font-family:Arial}
</style></head><body>
  <button id="ok" style="width:120px;height:44px">正常按钮</button>
  <p style="font-size:14px">正常文本</p>
</body></html>"""


@pytest.fixture(scope="module", autouse=True)
def layout_site():
    app = Flask("layout-fixture")
    app.add_url_rule("/bad", "bad", view_func=lambda: BAD)
    app.add_url_rule("/good", "good", view_func=lambda: GOOD)
    server = make_server("127.0.0.1", 5194, app, threaded=True)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield
    server.shutdown()
    thread.join(timeout=3)


def prepare(assets, path, viewports):
    project_id = assets["project"]["id"]
    assets["call"](
        "PUT",
        f"/projects/{project_id}/environment",
        {"base_url": "http://127.0.0.1:5194", "allowed_origins": ["http://127.0.0.1:5194"]},
    )
    assets["call"](
        "PATCH",
        f"/pages/{assets['page']['id']}",
        {"name": "Fixture", "page_key": "layout.page", "purpose": "", "path": path, "enabled": True},
    )
    setup_case(assets, [{"keyword_code": "OPEN_PAGE", "params": {"page": "layout.page"}}])
    task = assets["call"](
        "POST",
        "/tasks",
        {"project_id": project_id, "case_ids": [assets["case"]["id"]], "viewports": viewports},
        201,
        {"Idempotency-Key": secrets.token_hex(16)},
    )
    assets["call"]("POST", f"/tasks/{task['id']}/submit", {}, 202)
    run_worker(assets["run_app"])
    return task["id"]


def test_overflow_only_reported_at_the_narrow_viewport(app, assets):
    assets["run_app"] = app
    task_id = prepare(assets, "/bad", ["768x1024", "1440x900"])

    findings = assets["call"]("GET", f"/tasks/{task_id}/findings?page_size=100")["items"]
    overflow = [row for row in findings if row["rule_id"] == "layout.overflow_x"]
    assert len(overflow) == 1, [row["title"] for row in findings]
    assert "768x1024" in overflow[0]["target_key"]
    assert overflow[0]["severity"] == "MAJOR"
    assert overflow[0]["detail"]["viewport_width"] == 768
    assert overflow[0]["detail"]["samples"], "必须带上是哪个元素溢出的"

    # 同一页面的窄屏问题不该污染宽屏结论
    assert not any("1440x900" in row["target_key"] for row in overflow)

    report = assets["call"]("GET", f"/tasks/{task_id}/results")
    assert report["summary"]["conclusion"] == "PASS"  # 功能没问题
    assert report["quality"]["status"] == "FAIL"  # 但质量不过


def test_clean_page_has_no_layout_findings(app, assets):
    assets["run_app"] = app
    task_id = prepare(assets, "/good", ["768x1024"])
    findings = assets["call"]("GET", f"/tasks/{task_id}/findings?page_size=100")["items"]
    assert [row for row in findings if row["dimension"] == "LAYOUT"] == []


def test_layout_thresholds_are_configurable(app, assets):
    from platform_app import layout

    cfg = layout.config({"layout": {"touch_target": 60, "enabled": False}})
    assert cfg["touch_target"] == 60
    assert cfg["enabled"] is False
    assert cfg["min_font"] == 12
