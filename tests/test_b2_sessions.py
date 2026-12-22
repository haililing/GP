# -*- coding: utf-8 -*-
"""B2 能力：多会话与重复提交。

两件事分开测：
- 会话隔离：两个 browser context 各持一份 cookie，互不覆盖。这是"学生提交、负责人审批"
  能在一条用例里跑完的前提，也是抢占类测试唯一站得住的做法。
- 幂等：同一请求连发 N 次，只有约定的次数成功。A 有 32 个写接口没有 @RepeatSubmit，
  而它们几乎全是状态迁移动作——点两次会怎样，只有真发两次才知道。
"""

from __future__ import annotations

import threading
import time

import pytest
from flask import Flask, jsonify, request
from pydantic import ValidationError
from werkzeug.serving import make_server

from platform_app.contracts import StepInput
from platform_app.worker.engine import Engine, Fault
from platform_app.worker.verification import browser_page

PAGE = """<!doctype html><html><body><h1 id="title">ready</h1></body></html>"""

STATE = {"counter": 0}


@pytest.fixture(scope="module")
def fixture_site():
    app = Flask("b2-fixture")
    app.add_url_rule("/", "home", view_func=lambda: PAGE)

    @app.get("/set")
    def set_cookie():
        # 模拟"登录"：把身份写进 cookie
        from flask import make_response

        value = request.args.get("u", "anon")
        response = make_response(PAGE)
        response.set_cookie("actor", value)
        return response

    @app.post("/api/counter")
    def counter():
        # 第一次成功，之后拒绝——这正是"幂等做对了"的样子
        STATE["counter"] += 1
        if STATE["counter"] == 1:
            return jsonify({"code": 200, "msg": "ok"})
        return jsonify({"code": 500, "msg": "重复提交被拒"})

    @app.post("/api/always")
    def always():
        return jsonify({"code": 200, "msg": "ok"})

    server = make_server("127.0.0.1", 5196, app, threaded=True)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield
    server.shutdown()
    thread.join(timeout=3)


@pytest.fixture
def engine(fixture_site):
    STATE["counter"] = 0
    with browser_page() as page:
        page.goto("http://127.0.0.1:5196/")
        yield Engine(
            page,
            {"base_url": "http://127.0.0.1:5196", "allowed_origins": ["http://127.0.0.1:5196"]},
            lambda: None,
            time.monotonic() + 60,
            lambda _: "local-secret-value",
        )


def step(code, params, session=None, **extra):
    payload = {
        "step_no": 1,
        "keyword_code": code,
        "keyword_version": 2,
        "params": params,
        **extra,
    }
    if session:
        payload["session"] = session
    return payload


# ---------------------------------------------------------------- schema


def test_session_defaults_to_default_and_validates_shape():
    model = StepInput.model_validate({"step_no": 1, "keyword_code": "CLICK", "params": {}})
    assert model.session == "default"
    ok = StepInput.model_validate(
        {"step_no": 1, "keyword_code": "CLICK", "params": {}, "session": "manager"}
    )
    assert ok.session == "manager"
    with pytest.raises(ValidationError):
        StepInput.model_validate(
            {"step_no": 1, "keyword_code": "CLICK", "params": {}, "session": "Manager-1"}
        )


# ---------------------------------------------------------------- 会话隔离


def test_two_sessions_keep_separate_cookies(engine):
    engine.open_session("beta")
    assert set(engine._sessions) == {"default", "beta"}

    engine.switch_session("default")
    engine.page.goto("http://127.0.0.1:5196/set?u=alpha")
    engine.switch_session("beta")
    engine.page.goto("http://127.0.0.1:5196/set?u=beta")

    engine.switch_session("beta")
    assert "beta" in engine.page.evaluate("() => document.cookie")
    assert "alpha" not in engine.page.evaluate("() => document.cookie")

    engine.switch_session("default")
    assert "alpha" in engine.page.evaluate("() => document.cookie")
    assert "beta" not in engine.page.evaluate("() => document.cookie")


def test_execute_creates_session_on_first_use(engine):
    """步骤里第一次出现某个 session，引擎自己把上下文建出来。"""
    engine.execute(step("OPEN", {"path": "/"}, session="reviewer"), 8000)
    assert "reviewer" in engine._sessions
    assert engine.active_session == "reviewer"
    assert engine.evidence["session"] == "reviewer"


def test_roles_are_tracked_per_session(engine):
    engine.open_session("beta")
    engine.switch_session("default")
    engine.current_role = "student"
    engine.switch_session("beta")
    engine.current_role = "manager"
    engine.switch_session("default")
    assert engine.current_role == "student"
    engine.switch_session("beta")
    assert engine.current_role == "manager"


def test_switch_to_unknown_session_is_a_fault(engine):
    with pytest.raises(Fault) as excinfo:
        engine.switch_session("ghost")
    assert excinfo.value.code == "SESSION_UNKNOWN"


# ---------------------------------------------------------------- 幂等


def test_repeat_request_passes_when_only_one_succeeds(engine):
    engine.execute(
        step(
            "REPEAT_REQUEST",
            {
                "method": "POST",
                "url": "/api/counter",
                "var": "DUP",
                "times": 3,
                "success_path": "code",
                "success_value": "200",
                "expect_success": 1,
            },
        ),
        15000,
    )
    evidence = engine.evidence["repeat"]
    assert evidence["successes"] == 1
    assert evidence["rounds"][0]["success"] is True
    assert engine.variables["DUP_SUCCESS"] == 1


def test_repeat_request_flags_double_submit(engine):
    """每次都成功 = 接口不幂等——这正是要抓的缺陷。"""
    with pytest.raises(Fault) as excinfo:
        engine.execute(
            step(
                "REPEAT_REQUEST",
                {
                    "method": "POST",
                    "url": "/api/always",
                    "var": "DUP2",
                    "times": 2,
                    "success_path": "code",
                    "success_value": "200",
                    "expect_success": 1,
                },
            ),
            15000,
        )
    assert excinfo.value.code == "REPEAT_NOT_IDEMPOTENT"
    assert excinfo.value.evidence["repeat"]["successes"] == 2


def test_repeat_request_without_expectation_only_records(engine):
    engine.execute(
        step("REPEAT_REQUEST", {"method": "POST", "url": "/api/always", "var": "DUP3", "times": 2}),
        15000,
    )
    assert engine.evidence["repeat"]["successes"] == 2
    assert engine.variables["DUP3_SUCCESS"] == 2
