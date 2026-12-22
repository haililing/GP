"""视觉回归：真实浏览器上的三种情形——建基线、无变化、内容变了。

验收口径（设计文档 Phase 1）：**不做任何改动连跑两次，视觉发现必须是 0**。
"""

import threading

import pytest
from flask import Flask
from test_mvp2 import run_worker, setup_case
from werkzeug.serving import make_server

from platform_app import visual

STATE = {"color": "#2f6fed"}

PAGE = """<!doctype html><html lang="zh"><head><meta charset="utf-8"><title>visual</title><style>
  html,body{margin:0;padding:0;background:#ffffff;font-family:Arial,sans-serif}
  .box{width:420px;height:200px;margin:40px;background:%s}
  h1{font-size:28px;color:#111;margin:40px}
</style></head><body>
  <div class="box"></div>
  <h1>Visual fixture</h1>
</body></html>"""


@pytest.fixture(scope="module", autouse=True)
def visual_site():
    app = Flask("visual-fixture")
    app.add_url_rule("/", "root", view_func=lambda: PAGE % STATE["color"])
    server = make_server("127.0.0.1", 5196, app, threaded=True)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield
    server.shutdown()
    thread.join(timeout=3)


def prepare(assets):
    project_id = assets["project"]["id"]
    assets["call"](
        "PUT",
        f"/projects/{project_id}/environment",
        {"base_url": "http://127.0.0.1:5196", "allowed_origins": ["http://127.0.0.1:5196"]},
    )
    assets["call"](
        "PATCH",
        f"/pages/{assets['page']['id']}",
        {"name": "Fixture", "page_key": "fixture.page", "purpose": "", "path": "/", "enabled": True},
    )
    setup_case(assets, [{"keyword_code": "OPEN_PAGE", "params": {"page": "fixture.page"}}])
    return project_id


def run_once(assets, project_id):
    import secrets

    task = assets["call"](
        "POST",
        "/tasks",
        {"project_id": project_id, "case_ids": [assets["case"]["id"]]},
        201,
        {"Idempotency-Key": secrets.token_hex(16)},
    )
    assets["call"]("POST", f"/tasks/{task['id']}/submit", {}, 202)
    run_worker(assets["run_app"])
    return task["id"]


def test_baseline_created_then_stable_then_changed(app, assets):
    assets["run_app"] = app
    project_id = prepare(assets)

    # 第一次：建立基线，不算问题
    first = run_once(assets, project_id)
    report = assets["call"]("GET", f"/tasks/{first}/results")
    assert report["quality"]["counts"]["total"] == 0
    baselines = assets["call"]("GET", f"/projects/{project_id}/visual/baselines")["items"]
    assert len(baselines) == 1 and baselines[0]["version"] == 1
    assert baselines[0]["page_key"] == "fixture.page"

    # 第二次：内容没变，必须是 0 发现（这条是硬指标）
    second = run_once(assets, project_id)
    report = assets["call"]("GET", f"/tasks/{second}/results")
    assert report["quality"]["counts"]["total"] == 0
    assert assets["call"]("GET", f"/tasks/{second}/visual")["items"] == []

    # 第三次：只改一块颜色，必须报出来，并且能定位到区域
    STATE["color"] = "#d94a3d"
    try:
        third = run_once(assets, project_id)
        report = assets["call"]("GET", f"/tasks/{third}/results")
        assert report["summary"]["conclusion"] == "PASS"  # 功能仍然全绿
        assert report["quality"]["status"] == "FAIL"
        findings = assets["call"]("GET", f"/tasks/{third}/findings")["items"]
        assert [row["rule_id"] for row in findings] == ["visual.pixel_diff"]
        assert findings[0]["severity"] == "MAJOR"
        region = findings[0]["detail"]["regions"][0]
        assert region["w"] >= 300 and region["h"] >= 150

        diffs = assets["call"]("GET", f"/tasks/{third}/visual")["items"]
        assert len(diffs) == 1
        assert diffs[0]["reason"] == "OVER_THRESHOLD" and diffs[0]["pixel_diff"] > 10000

        # 接收为基线：版本 +1，下一轮就拿新图当参照
        accepted = assets["call"]("POST", f"/visual-diffs/{diffs[0]['id']}/accept", {})
        assert accepted["version"] == 2
        fourth = run_once(assets, project_id)
        report = assets["call"]("GET", f"/tasks/{fourth}/results")
        # 不是 0 条行：上一轮的问题被记成 FIXED（三态模型的"已修复"），新增仍然是 0
        assert report["quality"]["counts"]["new"] == 0
        assert report["quality"]["counts"]["fixed"] == 1
        assert report["quality"]["status"] == "PASS"
    finally:
        STATE["color"] = "#2f6fed"


def test_baseline_key_separates_viewport_and_browser():
    assert visual.baseline_key("a.b", "page", "1440x900", "chromium") != visual.baseline_key(
        "a.b", "page", "1024x768", "chromium"
    )
    assert visual.baseline_key("a.b", "page", "1440x900", "chromium") != visual.baseline_key(
        "a.b", "page", "1440x900", "firefox"
    )


def test_config_merges_project_overrides():
    cfg = visual.config({"visual": {"ratio_threshold": 0.01, "enabled": False}})
    assert cfg["ratio_threshold"] == 0.01
    assert cfg["enabled"] is False
    # 未覆盖的键仍取默认值
    assert cfg["max_region_px"] == 400
