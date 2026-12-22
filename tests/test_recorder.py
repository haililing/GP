"""用真实 Chromium 验证 Recorder：事件名、负载结构、噪音过滤。

单测里的 FakePage 只能证明"我们自己的逻辑"，证明不了 Playwright 真的把事件派发过来了。
这个文件补上那半边——它跑的是真浏览器与真 HTTP 服务。
"""

import secrets
import threading

import pytest
from flask import Flask, Response
from test_mvp2 import run_worker, setup_case, validate_report
from werkzeug.serving import make_server

from platform_app.worker.recorder import Recorder
from platform_app.worker.verification import browser_page

NOISY = """<!doctype html><html><body>
<h1>noisy page</h1>
<script>
  console.error("Cannot read property 42 of undefined");
  setTimeout(() => { throw new Error("kaboom at runtime"); }, 0);
  fetch("/api/500");
</script>
<img src="/missing.png">
</body></html>"""

CLEAN = """<!doctype html><html><body><h1>clean page</h1>
<script>
  console.error("[vite] connected.");
  fetch("/@vite/client");
</script>
</body></html>"""


@pytest.fixture(scope="module", autouse=True)
def noisy_site():
    app = Flask("recorder-fixture")
    app.add_url_rule("/", "root", view_func=lambda: NOISY)
    app.add_url_rule("/noisy", "noisy", view_func=lambda: NOISY)
    app.add_url_rule("/clean", "clean", view_func=lambda: CLEAN)
    app.add_url_rule("/api/500", "api500", view_func=lambda: Response("boom", status=500))
    app.add_url_rule("/missing.png", "missing", view_func=lambda: Response("", status=404))
    server = make_server("127.0.0.1", 5197, app, threaded=True)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield
    server.shutdown()
    thread.join(timeout=3)


def test_real_page_errors_become_findings():
    with browser_page() as page:
        recorder = Recorder(page, {"enabled": True})
        page.goto("http://127.0.0.1:5197/noisy", wait_until="load")
        page.wait_for_timeout(600)
        items = recorder.findings("/noisy")

    by_rule = {entry["rule_id"]: entry for entry in items}
    assert "runtime.console_error" in by_rule, items
    assert "runtime.pageerror" in by_rule, items
    assert "runtime.http_5xx" in by_rule, items
    assert "kaboom" in by_rule["runtime.pageerror"]["detail"]["text"]
    assert by_rule["runtime.http_5xx"]["detail"]["status"] == 500
    assert all(entry["target_key"].startswith("/noisy#") for entry in items)
    # 404 只计数、不上报：RuoYi 的静态资源缺失不该淹没报告
    assert recorder.counts["http_4xx"] >= 1


def test_console_noise_is_filtered_out():
    with browser_page() as page:
        recorder = Recorder(page, {"enabled": True})
        page.goto("http://127.0.0.1:5197/clean", wait_until="load")
        page.wait_for_timeout(300)
        assert recorder.findings("/clean") == []


def test_same_error_twice_keeps_one_finding_with_count():
    with browser_page() as page:
        recorder = Recorder(page, {"enabled": True})
        page.goto("http://127.0.0.1:5197/clean", wait_until="load")
        page.evaluate("() => { console.error('boom 1'); console.error('boom 2'); }")
        page.wait_for_timeout(200)
        items = recorder.findings("/clean")
    assert len(items) == 1
    assert items[0]["occurrences"] == 2


@pytest.mark.usefixtures("noisy_site")
def test_worker_produces_quality_failure_while_function_stays_green(app, assets):
    """整条链的验收：功能 PASS + 质量 FAIL。

    这正是"执行结论与质量结论分离"在系统里成立的最小证据。
    """
    project_id = assets["project"]["id"]
    assets["call"](
        "PUT",
        f"/projects/{project_id}/environment",
        {"base_url": "http://127.0.0.1:5197", "allowed_origins": ["http://127.0.0.1:5197"]},
    )
    setup_case(
        assets,
        [
            {"keyword_code": "OPEN", "params": {"path": "/"}},
            {"keyword_code": "WAIT", "params": {"kind": "fixed", "duration_ms": 600}},
        ],
    )
    task = assets["call"](
        "POST",
        "/tasks",
        {"project_id": project_id, "case_ids": [assets["case"]["id"]]},
        201,
        {"Idempotency-Key": secrets.token_hex(16)},
    )
    assets["call"]("POST", f"/tasks/{task['id']}/submit", {}, 202)
    run_worker(app)

    report = assets["call"]("GET", f"/tasks/{task['id']}/results")
    validate_report(report)
    assert report["task"]["status"] == "COMPLETED"
    assert report["summary"]["conclusion"] == "PASS"  # 功能全绿
    assert report["quality"]["status"] == "FAIL"  # 质量不过
    rules = {row["rule_id"] for row in report_findings(assets, task["id"])}
    assert {"runtime.pageerror", "runtime.console_error", "runtime.http_5xx"} <= rules

    # 第二次跑同一任务：同一批问题必须变成存量，不再触发门禁。
    rerun = assets["call"](
        "POST",
        "/tasks",
        {"project_id": project_id, "case_ids": [assets["case"]["id"]]},
        201,
        {"Idempotency-Key": secrets.token_hex(16)},
    )
    assets["call"]("POST", f"/tasks/{rerun['id']}/submit", {}, 202)
    run_worker(app)
    again = assets["call"]("GET", f"/tasks/{rerun['id']}/results")
    assert again["summary"]["conclusion"] == "PASS"
    assert again["quality"]["status"] == "PASS"
    assert again["quality"]["counts"]["existing"] >= 3
    assert again["quality"]["counts"]["new"] == 0


def report_findings(assets, task_id):
    return assets["call"]("GET", f"/tasks/{task_id}/findings?page_size=50")["items"]
