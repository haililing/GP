"""单步试运行：写用例时的秒级反馈通道。

关键约束只有一条：**probe 不是任务**。它不占环境、不进任务记录、产出不进任务证据，
返回体里也明确写了这句——否则很容易被当成"跑过了"。
"""

import base64
import threading

import pytest
from flask import Flask
from werkzeug.serving import make_server

from platform_app import probe
from platform_app.errors import AppError
from platform_app.models import EnvironmentConfig, db

PAGE = """<!doctype html><html><head><style>body{margin:0;font-family:Arial}</style></head><body>
  <h1 id="title">工作台</h1>
  <input id="name">
  <button id="go" onclick="document.querySelector('#title').textContent='已点击'">去</button>
</body></html>"""


@pytest.fixture(scope="module", autouse=True)
def site():
    app = Flask("probe-fixture")
    app.add_url_rule("/", "root", view_func=lambda: PAGE)
    server = make_server("127.0.0.1", 5190, app, threaded=True)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield
    server.shutdown()
    thread.join(timeout=3)


@pytest.fixture
def case(app, assets):
    project_id = assets["project"]["id"]
    with app.app_context():
        row = db.session.scalar(
            db.select(EnvironmentConfig).where(EnvironmentConfig.project_id == project_id)
        )
        row.base_url = "http://127.0.0.1:5190"
        row.allowed_origins = ["http://127.0.0.1:5190"]
        db.session.commit()
    assets["call"](
        "PATCH",
        f"/pages/{assets['page']['id']}",
        {"name": "Fixture", "page_key": "probe.page", "purpose": "", "path": "/", "enabled": True},
    )
    assets["call"](
        "PUT",
        f"/test-cases/{assets['case']['id']}/steps",
        {
            "steps": [
                {"step_no": 1, "keyword_code": "OPEN_PAGE", "params": {"page": "probe.page"}, "enabled": True},
                {"step_no": 2, "keyword_code": "CLICK", "params": {}, "element_id": assets["element"]["id"], "enabled": True},
                {
                    "step_no": 3,
                    "keyword_code": "ASSERT",
                    "params": {"kind": "text_equals", "expected": "已点击"},
                    "element_id": assets["element"]["id"],
                    "enabled": True,
                },
            ]
        },
    )
    return assets["case"]["id"]


def test_probe_runs_to_the_requested_step(app, case):
    with app.app_context():
        result = probe.run(case, step_no=1)
    assert result["ran_steps"] == 1
    assert result["total_steps"] == 3
    assert result["steps"][0]["status"] == "PASS"
    assert result["failure"] is None
    assert result["screenshot"], "必须带回一张截图，否则用户看不出页面长什么样"
    assert base64.b64decode(result["screenshot"])[:8] == b"\x89PNG\r\n\x1a\n"


def test_probe_reports_failure_with_code_and_step(app, case):
    """第 2 步点完之后文本已经变了，第 3 步再断言原文就会失败——正好用来验证失败定位。"""
    with app.app_context():
        result = probe.run(case)
    assert result["ran_steps"] == 3
    assert result["steps"][2]["status"] == "FAIL"
    assert result["failure"]["step_no"] == 3
    assert result["failure"]["code"] in {"ASSERTION_FAILED", "ASSERTION_MISMATCH"}
    assert result["screenshot"]


def test_probe_stops_at_first_failure(app, case):
    with app.app_context():
        result = probe.run(case, step_no=3)
    statuses = [item["status"] for item in result["steps"]]
    assert statuses[-1] == "FAIL"
    assert all(item in {"PASS", "FAIL"} for item in statuses)


def test_probe_rejects_out_of_range_step(app, case):
    with app.app_context():
        with pytest.raises(AppError):
            probe.run(case, step_no=99)


def test_probe_needs_an_environment(app, assets, case):
    with app.app_context():
        project_id = assets["project"]["id"]
        row = db.session.scalar(
            db.select(EnvironmentConfig).where(EnvironmentConfig.project_id == project_id)
        )
        db.session.delete(row)
        db.session.commit()
        with pytest.raises(AppError) as error:
            probe.run(case)
        assert "环境" in error.value.message


def test_probe_says_it_is_not_a_task_run(app, case):
    with app.app_context():
        result = probe.run(case, step_no=1)
    assert result["environment"]["in_snapshot"] is False
    assert "不进任务记录" in result["note"]


def test_endpoint_returns_steps_and_screenshot(app, case, client, auth):
    res = client.post(f"/api/v1/test-cases/{case}/probe", json={"step_no": 1}, headers=auth())
    assert res.status_code == 200
    data = res.json["data"]
    assert data["steps"][0]["keyword_code"] == "OPEN_PAGE"
    assert data["screenshot"].startswith("iVBOR")
