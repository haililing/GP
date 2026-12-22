import threading
import time

import pytest
from flask import Flask, redirect
from werkzeug.serving import make_server

from platform_app.worker.engine import Budget, Engine, Fault
from platform_app.worker.verification import browser_page

HTML = """<!doctype html><html><body><h1 id="title">  Test   ready </h1><input id="name"><input id="password" type="password"><button id="click" onclick="document.querySelector('#title').textContent='Clicked'">Go</button><button id="disabled" disabled>No</button><input id="readonly" readonly><div class="duplicate">one</div><div class="duplicate">two</div><div id="hidden" style="display:none">hidden</div><select id="select"><option value="">Choose</option><option value="one">One</option></select><a id="outside" href="http://127.0.0.1:5198/">outside</a></body></html>"""


@pytest.fixture(scope="module", autouse=True)
def fixture_site():
    app = Flask("worker-fixture")
    app.add_url_rule("/", "fixture", view_func=lambda: HTML)
    app.add_url_rule("/redirect", "redirect", view_func=lambda: redirect("http://127.0.0.1:5198/"))
    app.add_url_rule("/login", "login", view_func=lambda: """
        <form class="login-form">
          <input placeholder="账号"><input placeholder="密码" type="password">
          <button type="button" onclick="history.pushState({},'', '/index?from=login')">登录</button>
        </form>""")
    app.add_url_rule("/login-redirect", "login_redirect", view_func=lambda: redirect("/"))
    app.add_url_rule(
        "/delayed-login-redirect",
        "delayed_login_redirect",
        view_func=lambda: (
            "<html><body><script>setTimeout(()=>location.replace('/'),200)</script></body></html>"
        ),
    )
    app.add_url_rule(
        "/delayed-route",
        "delayed_route",
        view_func=lambda: (
            "<html><body><button id='delayed-nav' "
            "onclick=\"setTimeout(()=>location.replace('/target'),200)\">go</button></body></html>"
        ),
    )
    app.add_url_rule("/target", "target", view_func=lambda: "<html><body><h1>target</h1></body></html>")
    server = make_server("127.0.0.1", 5199, app, threaded=True)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield
    server.shutdown()
    thread.join(timeout=3)


@pytest.fixture
def engine():
    with browser_page() as page:
        page.goto("http://127.0.0.1:5199/")
        yield Engine(
            page,
            {"base_url": "http://127.0.0.1:5199", "allowed_origins": ["http://127.0.0.1:5199"]},
            lambda: None,
            time.monotonic() + 30,
            lambda _: "local-secret-value",
        )


def el(value, kind="id", control="input"):
    return {
        "id": 1,
        "name": "Fixture",
        "locator_type": kind,
        "locator_value": value,
        "control_type": control,
        "sensitive": False,
    }


def step(code, params, element=None, **extra):
    return {
        "keyword_code": code,
        "keyword_version": 1,
        "params": params,
        "element": element,
        "precondition": None,
        "expected_state": None,
        "timeout_ms": 500,
        **extra,
    }


@pytest.mark.parametrize(
    "code,params,element",
    [
        ("OPEN", {"path": "/"}, None),
        ("CLICK", {}, el("click", control="button")),
        ("INPUT", {"value": "value"}, el("name")),
        ("WAIT", {"kind": "hidden"}, el("absent")),
        ("SELECT", {"by": "label", "option": "One"}, el("select", control="native_select")),
        ("ASSERT", {"kind": "text_equals", "expected": "Test ready"}, el("title", control="text")),
    ],
)
def test_keyword_success(engine, code, params, element):
    evidence = engine.execute(step(code, params, element), 1000)
    assert evidence["precondition"]["checked"] is False


def test_click_waits_for_async_validation_and_submits_once(engine):
    engine.page.set_content(
        '<button id="save" disabled onclick="this.textContent+=1">save</button>'
        '<script>setTimeout(() => document.querySelector("button").disabled=false, 350)</script>'
    )
    engine.execute(step("CLICK", {}, el("save", control="button"), timeout_ms=2500), 2500)
    assert engine.page.locator("#save").inner_text() == "save1"


@pytest.mark.parametrize(
    "code,params,element,expected",
    [
        ("OPEN", {"path": "http://127.0.0.1:5198/"}, None, "ORIGIN_NOT_ALLOWED"),
        ("CLICK", {}, el("disabled", control="button"), "ELEMENT_NOT_ACTIONABLE"),
        ("INPUT", {"value": "value"}, el("readonly"), "ELEMENT_NOT_ACTIONABLE"),
        ("WAIT", {"kind": "visible"}, el("absent"), "WAIT_TIMEOUT"),
        (
            "SELECT",
            {"by": "value", "option": "absent"},
            el("select", control="native_select"),
            "OPTION_NOT_FOUND",
        ),
        ("ASSERT", {"kind": "value_equals", "expected": "wrong"}, el("name"), "ASSERTION_FAILED"),
    ],
)
def test_keyword_failure(engine, code, params, element, expected):
    from platform_app.errors import AppError

    with pytest.raises((Fault, AppError)) as error:
        engine.execute(step(code, params, element), 1000)
    assert error.value.code == expected


@pytest.mark.parametrize(
    "condition",
    [
        {"type": "url_contains", "value": ":5199/"},
        {"type": "url_equals", "value": "/"},
        {"type": "url_regex", "value": r"5199/$"},
        {"type": "element_visible", "element_id": 1, "element": el("name")},
        {"type": "element_hidden", "element_id": 1, "element": el("absent")},
        {"type": "text_present", "element_id": 1, "element": el("title"), "expected_text": "Test ready"},
        {"type": "text_absent", "element_id": 1, "element": el("title"), "expected_text": "wrong"},
    ],
)
def test_seven_state_rules(engine, condition):
    state = {"id": 1, "rule": {"match": "all", "conditions": [condition]}}
    evidence = engine.execute(
        step("WAIT", {"kind": "fixed", "duration_ms": 0}, precondition=state, expected_state=state), 1000
    )
    assert evidence["precondition"]["passed"] and evidence["postcondition"]["passed"]


def test_state_failures_any_uniqueness_and_budget(engine):
    state = {
        "id": 1,
        "rule": {
            "match": "any",
            "conditions": [
                {"type": "url_contains", "value": "5199"},
                {"type": "element_visible", "element_id": 1, "element": el(".duplicate", "css")},
            ],
        },
    }
    with pytest.raises(Fault, match="多个") as err:
        engine.execute(step("WAIT", {"kind": "fixed", "duration_ms": 0}, precondition=state), 1000)
    assert err.value.code == "LOCATOR_NOT_UNIQUE"
    for phase, code in [("precondition", "PRECONDITION_FAILED"), ("expected_state", "POSTCONDITION_FAILED")]:
        state = {
            "id": 1,
            "rule": {
                "match": "all",
                "conditions": [
                    {"type": "text_absent", "element_id": 1, "element": el("absent"), "expected_text": "x"}
                ],
            },
        }
        started = time.monotonic()
        with pytest.raises(Fault) as err:
            engine.execute(step("WAIT", {"kind": "fixed", "duration_ms": 0}, **{phase: state}), 1000)
        assert err.value.code == code and time.monotonic() - started < 1.3


@pytest.mark.parametrize("destination", ["/index", "/wrong"])
def test_ruoyi_login_without_resources(engine, destination):
    cfg = dict(role="student", page_path="/login", success_path=destination,
               username_secret={"id": 1}, password_secret={"id": 2})
    action = step("LOGIN", {"role": "student"}, login=cfg, timeout_ms=1200)
    if destination == "/index":
        assert engine.execute(action, 1200)["success_path"] == destination
    else:
        with pytest.raises(Fault) as fault:
            engine.execute(action, 1200)
        assert fault.value.code == "LOGIN_PATH_MISMATCH"
        assert engine.current_role is None


def test_wait_url_contains_observes_delayed_navigation(engine):
    engine.page.goto("http://127.0.0.1:5199/delayed-route")
    engine.execute(step("CLICK", {}, el("delayed-nav", control="button")), 1000)

    evidence = engine.execute(
        step("WAIT", {"kind": "url_contains", "expected": "/target"}),
        1000,
    )

    assert engine.page.url.endswith("/target")
    assert evidence["wait"] == {
        "kind": "url_contains",
        "expected": "/target",
        "actual": "http://127.0.0.1:5199/target",
        "passed": True,
        "match_count": None,
    }


def test_locator_wait_and_redirect(engine):
    with pytest.raises(Fault) as err:
        engine.execute(step("CLICK", {}, el("absent", control="button")), 1000)
    assert err.value.code == "ELEMENT_NOT_FOUND"
    with pytest.raises(Fault) as err:
        engine.execute(step("CLICK", {}, el(".duplicate", "css", control="button")), 1000)
    assert err.value.code == "LOCATOR_NOT_UNIQUE"
    with pytest.raises(Fault) as err:
        engine.execute(step("OPEN", {"path": "/redirect"}), 1000)
    assert err.value.code == "ORIGIN_NOT_ALLOWED"


def test_regex_timeout_and_invalid_snapshot(engine):
    with pytest.raises(Fault) as err:
        engine.execute(step("CLICK", {}, el("click"), keyword_version=99), 1000)
    assert err.value.task_level
    with pytest.raises(Fault) as err:
        engine.execute(
            step("WAIT", {"kind": "fixed", "duration_ms": 0}, precondition={"id": 1, "rule": {}}), 1000
        )
    assert err.value.code == "INVALID_SNAPSHOT"
    budget = Budget(100, time.monotonic() - 1, lambda: None)
    with pytest.raises(Fault) as err:
        budget.remaining()
    assert err.value.code == "TASK_TIMEOUT"
