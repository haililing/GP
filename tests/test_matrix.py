"""执行矩阵：一个用例在多组 (浏览器 × 视口) 下各跑一次。

验收标准：矩阵不是"配置里多两个字段"，而是**真的换了视口**——
最直接的证据是新基线的尺寸不同（视觉基线按视口分开存）。
"""

import secrets
import threading

import pytest
from flask import Flask
from test_mvp2 import run_worker, setup_case
from werkzeug.serving import make_server

from platform_app.models import TaskCase, VisualBaseline, db
from platform_app import task_service

PAGE = """<!doctype html><html><head><style>
  html,body{margin:0;background:#fff;font-family:Arial}
  .box{width:300px;height:120px;margin:30px;background:#2f6fed}
</style></head><body><div class="box"></div><h1>matrix</h1></body></html>"""


@pytest.fixture(scope="module", autouse=True)
def matrix_site():
    app = Flask("matrix-fixture")
    app.add_url_rule("/", "root", view_func=lambda: PAGE)
    server = make_server("127.0.0.1", 5195, app, threaded=True)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield
    server.shutdown()
    thread.join(timeout=3)


def prepare(assets, viewports):
    project_id = assets["project"]["id"]
    assets["call"](
        "PUT",
        f"/projects/{project_id}/environment",
        {"base_url": "http://127.0.0.1:5195", "allowed_origins": ["http://127.0.0.1:5195"]},
    )
    assets["call"](
        "PATCH",
        f"/pages/{assets['page']['id']}",
        {"name": "Fixture", "page_key": "matrix.page", "purpose": "", "path": "/", "enabled": True},
    )
    setup_case(assets, [{"keyword_code": "OPEN_PAGE", "params": {"page": "matrix.page"}}])
    body = {
        "project_id": project_id,
        "case_ids": [assets["case"]["id"]],
        "viewports": viewports,
    }
    return assets["call"](
        "POST", "/tasks", body, 201, {"Idempotency-Key": secrets.token_hex(16)}
    )


def test_viewport_matrix_expands_and_really_switches(app, assets):
    task = prepare(assets, ["1440x900", "768x1024"])
    assert task["matrix"]["viewports"] == ["1440x900", "768x1024"]
    assets["call"]("POST", f"/tasks/{task['id']}/submit", {}, 202)

    with app.app_context():
        rows = db.session.scalars(
            db.select(TaskCase).where(TaskCase.task_id == task["id"]).order_by(TaskCase.case_no)
        ).all()
        assert [row.viewport for row in rows] == ["1440x900", "768x1024"]
        assert all(row.browser == "chromium" for row in rows)
        # 名字里带视口，报告里能一眼区分
        assert "1440x900" in rows[0].snapshot["name"]

    run_worker(app)

    report = assets["call"]("GET", f"/tasks/{task['id']}/results")
    assert report["summary"]["cases"]["total"] == 2
    assert report["summary"]["cases"]["pass"] == 2
    assert [row["viewport"] for row in report["cases"]] == ["1440x900", "768x1024"]

    with app.app_context():
        sizes = sorted(
            (row.width, row.height)
            for row in db.session.scalars(
                db.select(VisualBaseline).where(VisualBaseline.project_id == assets["project"]["id"])
            )
        )
    # 视口真的换了：两条基线分别是两个尺寸，而不是同一张图存了两遍
    assert sizes == [(768, 1024), (1440, 900)]


def test_single_viewport_keeps_name_clean(app, assets):
    task = prepare(assets, ["1440x900"])
    assets["call"]("POST", f"/tasks/{task['id']}/submit", {}, 202)
    with app.app_context():
        row = db.session.scalar(db.select(TaskCase).where(TaskCase.task_id == task["id"]))
        assert row.viewport == "1440x900"
        assert "1440x900" not in row.snapshot["name"]
    # 必须把队列跑空：否则残留的 QUEUED 任务会被后面的测试 claim 走。
    run_worker(app)


@pytest.mark.parametrize(
    "viewports",
    [["1440"], ["1440x900", "1440x900"], ["100x100"], ["1440x900x2"]],
)
def test_invalid_viewports_are_rejected(assets, viewports):
    assets["call"](
        "PUT",
        f"/projects/{assets['project']['id']}/environment",
        {"base_url": "http://127.0.0.1:5195", "allowed_origins": ["http://127.0.0.1:5195"]},
    )
    res = assets["call"](
        "POST",
        "/tasks",
        {"project_id": assets["project"]["id"], "case_ids": [assets["case"]["id"]], "viewports": viewports},
        400,
        {"Idempotency-Key": secrets.token_hex(16)},
    )
    assert "fields" in res


def test_browser_dimension_is_not_accepted(assets):
    """跨浏览器不在范围内：传 browsers 必须被拒，而不是静默忽略。"""
    res = assets["call"](
        "POST",
        "/tasks",
        {
            "project_id": assets["project"]["id"],
            "case_ids": [assets["case"]["id"]],
            "browsers": ["firefox"],
        },
        400,
        {"Idempotency-Key": secrets.token_hex(16)},
    )
    assert "fields" in res


def test_matrix_always_resolves_to_chromium(app):
    with app.app_context():
        browsers, viewports = task_service.check_matrix({"viewports": ["1440x900", "1024x768"]})
        assert browsers == ["chromium"]
        assert viewports == ["1440x900", "1024x768"]
