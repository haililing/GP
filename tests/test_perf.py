"""前端性能：判定规则用合成数据钉死，采样链路用真浏览器跑通。"""

import secrets
import threading

import pytest
from flask import Flask
from test_mvp2 import run_worker, setup_case
from werkzeug.serving import make_server

from platform_app import performance
from platform_app.models import PerfSample, Project, Task, User, db

PAGE = """<!doctype html><html lang="zh"><head><meta charset="utf-8"><title>perf</title></head>
<body><main><h1>性能夹具</h1><p style="color:#111">正文</p></main></body></html>"""


@pytest.fixture(scope="module", autouse=True)
def perf_site():
    app = Flask("perf-fixture")
    app.add_url_rule("/", "root", view_func=lambda: PAGE)
    server = make_server("127.0.0.1", 5192, app, threaded=True)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield
    server.shutdown()
    thread.join(timeout=3)


@pytest.fixture
def project_id(app):
    with app.app_context():
        owner = db.session.scalar(db.select(User).limit(1))
        row = Project(owner_id=owner.id, name="perf verification")
        db.session.add(row)
        db.session.commit()
        return row.id


def seed(app, project_id, metrics):
    with app.app_context():
        owner = db.session.scalar(db.select(User).limit(1))
        task = Task(
            project_id=project_id,
            created_by=owner.id,
            operation="CREATE_TEST_RUN",
            idempotency_key=secrets.token_hex(8),
            request_hash="0" * 64,
            case_ids=[],
            status="COMPLETED",
        )
        db.session.add(task)
        db.session.flush()
        performance.store(
            project_id=project_id,
            task_id=task.id,
            case_result_id=None,
            step_result_id=None,
            page_key="perf.page",
            viewport="1440x900",
            browser="chromium",
            url_path="/",
            metrics=metrics,
        )
        db.session.commit()


def check(app, project_id, metrics, cfg=None):
    with app.app_context():
        return performance.evaluate(
            project_id, "perf.page", "1440x900", "chromium", metrics, cfg or performance.config({})
        )


BASE = {"lcp_ms": 1000.0, "tbt_ms": 100.0, "transfer_bytes": 1_000_000}


def test_first_sample_only_records(app, project_id):
    with app.app_context():
        found = performance.evaluate(
            project_id, "perf.page", "1440x900", "chromium", BASE, performance.config({})
        )
        assert found == []
        assert performance.count(project_id) == 0  # evaluate 不落库，落库是 inspector 的事


def test_lcp_needs_both_ratio_and_absolute_delta(app, project_id):
    seed(app, project_id, BASE)
    # 1.4 倍：比例没到 1.5
    assert check(app, project_id, {**BASE, "lcp_ms": 1400.0}) == []
    # 1.6 倍但只多了 200ms：绝对增量没到 300ms
    small = {"lcp_ms": 1000.0}
    seed(app, project_id, small)
    assert check(app, project_id, {**small, "lcp_ms": 1200.0}) == []
    # 两个条件同时满足才报
    found = check(app, project_id, {**small, "lcp_ms": 1600.0})
    assert [item["rule_id"] for item in found] == ["perf.lcp_regressed"]
    assert found[0]["severity"] == "MAJOR"
    assert found[0]["detail"]["before"] == 1000.0


def test_tbt_and_transfer_are_minor(app, project_id):
    seed(app, project_id, BASE)
    found = check(
        app,
        project_id,
        {"lcp_ms": 1000.0, "tbt_ms": 400.0, "transfer_bytes": 3_000_000},
    )
    rules = {item["rule_id"]: item["severity"] for item in found}
    assert rules == {"perf.tbt_regressed": "MINOR", "perf.transfer_regressed": "MINOR"}


def test_thresholds_are_configurable(app, project_id):
    seed(app, project_id, BASE)
    strict = performance.config({"perf": {"lcp_ratio": 1.1, "lcp_delta_ms": 50}})
    found = check(app, project_id, {**BASE, "lcp_ms": 1200.0}, strict)
    assert [item["rule_id"] for item in found] == ["perf.lcp_regressed"]


def test_real_run_stores_a_sample(app, assets):
    assets["run_app"] = app
    project_id = assets["project"]["id"]
    assets["call"](
        "PUT",
        f"/projects/{project_id}/environment",
        {"base_url": "http://127.0.0.1:5192", "allowed_origins": ["http://127.0.0.1:5192"]},
    )
    assets["call"](
        "PATCH",
        f"/pages/{assets['page']['id']}",
        {"name": "Fixture", "page_key": "perf.page", "purpose": "", "path": "/", "enabled": True},
    )
    setup_case(assets, [{"keyword_code": "OPEN_PAGE", "params": {"page": "perf.page"}}])
    task = assets["call"](
        "POST",
        "/tasks",
        {"project_id": project_id, "case_ids": [assets["case"]["id"]], "viewports": ["768x1024"]},
        201,
        {"Idempotency-Key": secrets.token_hex(16)},
    )
    assets["call"]("POST", f"/tasks/{task['id']}/submit", {}, 202)
    run_worker(app)

    with app.app_context():
        row = db.session.scalar(
            db.select(PerfSample).where(PerfSample.task_id == task["id"]).order_by(PerfSample.id.desc())
        )
        assert row is not None
        assert (row.page_key, row.viewport, row.browser) == ("perf.page", "768x1024", "chromium")
        # FCP 是浏览器一定会上报的那个，用它证明采样不是空的
        assert row.fcp_ms is not None and row.fcp_ms > 0
