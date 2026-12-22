# -*- coding: utf-8 -*-
"""B1 能力：接口断言 / 主动请求 / 库断言 / 数据准备。

分三层测：
1. Schema 层：参数形状（不需要浏览器）
2. 数据源层：SQL 白名单与连接参数（不需要浏览器）
3. 执行层：用真实 Chromium 打本地 fixture，验证 REQUEST 与 ASSERT_RESPONSE 的往返

库断言只测纯逻辑（_db_expect）与 SQL 生成——连真实被测库属于探针阶段的事，
单测里连库会让整批测试依赖某台机器上恰好有一个能连的实例。
"""

from __future__ import annotations

import threading
import time

import pytest
from flask import Flask, jsonify, request
from jsonschema import Draft202012Validator
from werkzeug.serving import make_server

from platform_app import datasource
from platform_app.contracts import KEYWORD_SCHEMAS, StepInput
from platform_app.worker.engine import Budget, Engine, Fault
from platform_app.worker.verification import browser_page

# ---------------------------------------------------------------- schema 层


def valid(code, params):
    Draft202012Validator(KEYWORD_SCHEMAS[code]).validate(params)


def invalid(code, params):
    with pytest.raises(Exception):
        valid(code, params)


def test_request_schema_requires_method_url_var():
    valid("REQUEST", {"method": "POST", "url": "/asset/loan/approve", "var": "APPROVE"})
    invalid("REQUEST", {"method": "POST", "url": "/x"})  # 缺 var
    invalid("REQUEST", {"method": "FETCH", "url": "/x", "var": "R"})  # 方法不在枚举里
    invalid("REQUEST", {"method": "GET", "url": "/x", "var": "r"})  # 变量必须大写开头


def test_assert_response_schema():
    valid("ASSERT_RESPONSE", {"url_contains": "/asset/loan/approve"})
    valid(
        "ASSERT_RESPONSE",
        {"url_contains": "/x", "method": "POST", "body_path": "code", "equals": "403"},
    )
    invalid("ASSERT_RESPONSE", {})  # 必须给 url_contains
    invalid("ASSERT_RESPONSE", {"url_contains": "/x", "status": 42})  # 状态码范围


def test_assert_db_schema_allows_invariants_only():
    # sql 与 invariants 二选一：schema 层两者都可空，运行时才判
    valid("ASSERT_DB", {"invariants": True})
    valid(
        "ASSERT_DB",
        {
            "sql": "select 1 as ok",
            "params": ["CODE=LOAN_CODE"],
            "expect": ["ok=1"],
            "within_ms": 3000,
        },
    )
    invalid("ASSERT_DB", {"sql": "select 1", "params": "CODE=LOAN_CODE"})  # params 必须是数组


def test_pick_data_schema():
    valid("PICK_DATA", {"sql": "select 1 as a", "into": ["A=a"]})
    invalid("PICK_DATA", {"sql": "select 1 as a"})  # 缺 into
    invalid("PICK_DATA", {"sql": "select 1 as a", "into": []})  # into 不能为空


def test_step_input_accepts_new_keywords():
    for code, params in [
        ("REQUEST", {"method": "GET", "url": "/x", "var": "R"}),
        ("ASSERT_RESPONSE", {"url_contains": "/x"}),
        ("ASSERT_DB", {"invariants": True}),
        ("PICK_DATA", {"sql": "select 1", "into": ["A=a"]}),
    ]:
        model = StepInput.model_validate({"step_no": 1, "keyword_code": code, "params": params})
        assert model.keyword_code == code


def test_every_keyword_has_schema_executor_and_help():
    from platform_app.keyword_help import HELP

    assert sorted(KEYWORD_SCHEMAS) == sorted(Engine.EXECUTORS) == sorted(HELP)


# ---------------------------------------------------------------- 数据源层


def test_sql_guard_rejects_writes_and_tricks():
    assert datasource.validate_sql("  select 1  ") == "select 1"
    for bad in [
        "delete from asset_loan",
        "select 1; delete from asset_loan",
        "select 1 -- comment",
        "select 1 /* x */",
        "update asset_device set device_status='X'",
    ]:
        with pytest.raises(datasource.DatasourceError):
            datasource.validate_sql(bad)


def test_datasource_config_requires_core_fields():
    assert datasource.config_of(None) is None
    assert datasource.config_of({"enabled": False, "host": "h"}) is None
    with pytest.raises(datasource.DatasourceError):
        datasource.config_of({"enabled": True, "host": "h"})  # 缺 database/user
    cfg = datasource.config_of(
        {"enabled": True, "host": "h", "database": "d", "user": "u", "port": 3307}
    )
    assert cfg["port"] == 3307 and cfg["timeout_ms"] == datasource.DEFAULT_TIMEOUT_MS


def test_named_params_are_rewritten_not_concatenated():
    assert datasource._bind("select * from t where code = :CODE") == (
        "select * from t where code = %(CODE)s"
    )


def test_percent_literals_survive_pymysql_formatting():
    """SQL 里的字面 % 不能被 pymysql 的 `sql % args` 当成格式符。

    真实案例：保养任务列表的取时间 SQL 用了 `date_format(now(), '%Y-%m-%d %H:%i:%s')`，
    同时又带 `:DEV` 命名参数，pymysql 收到 args 后直接抛
    `ValueError: unsupported format character 'Y'`，整步 PICK_DATA 失败。
    """
    sql, args = datasource._prepare(
        "select date_format(now(), '%Y-%m-%d') as ts from t where dev = :DEV", {"DEV": 1}
    )
    assert sql == "select date_format(now(), '%%Y-%%m-%%d') as ts from t where dev = %(DEV)s"
    assert args == {"DEV": 1}
    # 没有参数就完全不进格式化分支，字面 % 原样保留
    plain, no_args = datasource._prepare("select date_format(now(), '%Y') as y", None)
    assert plain == "select date_format(now(), '%Y') as y"
    assert no_args is None


# ---------------------------------------------------------------- 执行层

FIXTURE_PAGE = """<!doctype html><html><body><h1 id="title">ready</h1></body></html>"""


@pytest.fixture(scope="module")
def fixture_site():
    app = Flask("b1-fixture")
    app.add_url_rule("/", "home", view_func=lambda: FIXTURE_PAGE)

    @app.post("/api/echo")
    def echo():
        # 模拟 RuoYi：越权不是 HTTP 403，而是 200 + body.code=403
        return jsonify({"code": 403, "msg": "没有权限", "received": request.get_json(silent=True)})

    @app.get("/api/ok")
    def ok():
        return jsonify({"code": 200, "data": {"total": 7}})

    server = make_server("127.0.0.1", 5197, app, threaded=True)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield
    server.shutdown()
    thread.join(timeout=3)


@pytest.fixture
def engine(fixture_site):
    with browser_page() as page:
        page.goto("http://127.0.0.1:5197/")
        yield Engine(
            page,
            {"base_url": "http://127.0.0.1:5197", "allowed_origins": ["http://127.0.0.1:5197"]},
            lambda: None,
            time.monotonic() + 30,
            lambda _: "local-secret-value",
        )


def step(code, params, **extra):
    return {"step_no": 1, "keyword_code": code, "keyword_version": 2, "params": params, **extra}


def test_request_writes_body_and_status(engine):
    engine.execute(step("REQUEST", {"method": "POST", "url": "/api/echo", "body": '{"loanId":1}', "var": "RESP"}), 8000)
    assert engine.variables["RESP_STATUS"] == 200
    assert '"code": 403' in engine.variables["RESP"]
    assert engine.evidence["request"]["status"] == 200


def test_assert_response_reads_business_code(engine):
    engine.execute(step("REQUEST", {"method": "POST", "url": "/api/echo", "var": "RESP"}), 8000)
    engine.execute(
        step("ASSERT_RESPONSE", {"url_contains": "/api/echo", "body_path": "code", "equals": "403"}),
        8000,
    )
    assert engine.evidence["response"]["actual"] == 403


def test_assert_response_reports_value_mismatch(engine):
    engine.execute(step("REQUEST", {"method": "GET", "url": "/api/ok", "var": "OK"}), 8000)
    with pytest.raises(Fault) as excinfo:
        engine.execute(
            step("ASSERT_RESPONSE", {"url_contains": "/api/ok", "body_path": "code", "equals": "500"}),
            8000,
        )
    assert excinfo.value.code == "RESPONSE_VALUE_MISMATCH"


def test_assert_response_nested_total(engine):
    engine.execute(step("REQUEST", {"method": "GET", "url": "/api/ok", "var": "OK"}), 8000)
    engine.execute(
        step("ASSERT_RESPONSE", {"url_contains": "/api/ok", "body_path": "data.total", "equals": "7"}),
        8000,
    )


def test_assert_response_times_out_with_clear_code(engine):
    with pytest.raises(Fault) as excinfo:
        engine.execute(
            step("ASSERT_RESPONSE", {"url_contains": "/never/happens", "within_ms": 100}), 8000
        )
    assert excinfo.value.code == "RESPONSE_NOT_FOUND"


def test_request_rejects_broken_json_body(engine):
    with pytest.raises(Fault) as excinfo:
        engine.execute(step("REQUEST", {"method": "POST", "url": "/api/echo", "body": "{oops", "var": "RESP"}), 8000)
    assert excinfo.value.code == "REQUEST_BODY_INVALID"


# ---------------------------------------------------------------- 身份切换


class _FakeCdp:
    def send(self, *args, **kwargs):
        return None

    def on(self, *args, **kwargs):
        return None


class _FakeContext:
    def __init__(self):
        self.cleared = 0

    def clear_cookies(self):
        self.cleared += 1

    def route(self, *args, **kwargs):
        return None

    def new_cdp_session(self, *args, **kwargs):
        return _FakeCdp()


class _FakePage:
    def __init__(self):
        self.context = _FakeContext()
        self.scripts = []

    def on(self, *args, **kwargs):
        return None

    def evaluate(self, script):
        self.scripts.append(script)

    def goto(self, *args, **kwargs):
        return None


def test_reset_session_clears_cookies_and_storage():
    page = _FakePage()
    # 只测换人动作本身：清 cookie + 清 storage，缺一样都会串号
    engine = Engine(page, {"base_url": "http://x", "allowed_origins": ["http://x"]}, lambda: None, time.monotonic() + 5, lambda _: "s")
    engine._reset_session()
    assert page.context.cleared == 1
    assert page.scripts and "localStorage.clear" in page.scripts[0]


def test_login_without_page_path_cannot_switch_identity():
    """没有登录页路径就无法换人——必须报明确的错误码，不能静默复用旧身份。"""
    page = _FakePage()
    engine = Engine(page, {"base_url": "http://x", "allowed_origins": ["http://x"]}, lambda: None, time.monotonic() + 5, lambda _: "s")
    engine.current_role = "student01"
    with pytest.raises(Fault) as excinfo:
        engine.login(
            {"login": {"role": "manager01", "username_secret": {}, "password_secret": {}}},
            Budget(5000, time.monotonic() + 5, lambda: None),
        )
    assert excinfo.value.code == "LOGIN_SWITCH_UNSUPPORTED"


# ---------------------------------------------------------------- 库断言纯逻辑


def test_db_expect_matches_fields_and_counts():
    engine = Engine(
        _FakePage(),
        {"base_url": "http://x", "allowed_origins": ["http://x"]},
        lambda: None,
        time.monotonic() + 5,
        lambda _: "s",
    )
    rows = [{"loan_status": "RETURNED", "inspection_status": "PASSED"}]
    assert engine._db_expect(rows, {"expect": ["loan_status=RETURNED"]})[0] is True
    assert engine._db_expect(rows, {"expect": ["loan_status=SUBMITTED"]})[0] is False
    assert engine._db_expect(rows, {"expect_rows": 2})[0] is False
    assert engine._db_expect([], {"expect": ["loan_status=RETURNED"]})[0] is False


def test_bindings_refuse_undefined_variable():
    engine = Engine(
        _FakePage(),
        {"base_url": "http://x", "allowed_origins": ["http://x"]},
        lambda: None,
        time.monotonic() + 5,
        lambda _: "s",
    )
    with pytest.raises(Fault) as excinfo:
        engine._bindings({"params": ["CODE=LOAN_CODE"]})
    assert excinfo.value.code == "VARIABLE_MISSING"
    engine.variables["LOAN_CODE"] = "JY001"
    assert engine._bindings({"params": ["CODE=LOAN_CODE"]}) == {"CODE": "JY001"}


# ---------------------------------------------------------------- 变量声明


def test_pick_data_declares_into_variables(monkeypatch, app, assets):
    """PICK_DATA 挑出来的变量必须能被后续步骤引用。

    不声明的话，`${LOAN_ID}` 拼进 URL 会在保存用例时被判"运行变量未定义"——
    那正是"挑真实单据 → 打开它的审批接口"这条路的拦路石。
    """
    from platform_app import validation

    # 这一条只验声明逻辑，不连库：数据源冻结换成假配置
    monkeypatch.setattr(validation, "freeze_datasource", lambda project_id: {"sql": 1})
    steps = [
        {
            "step_no": 1,
            "keyword_code": "PICK_DATA",
            "params": {"sql": "select 1 as loan_id", "into": ["LOAN_ID=loan_id", "LOAN_CODE=code"]},
        },
        {
            "step_no": 2,
            "keyword_code": "REQUEST",
            "params": {
                "method": "POST",
                "url": "/dev-api/asset/loan/${LOAN_ID}/approve",
                "var": "APPROVE",
            },
        },
    ]
    with app.app_context():
        snaps = validation.validate_steps(steps, assets["project"]["id"])
    assert snaps[1]["params"]["url"].endswith("/asset/loan/${LOAN_ID}/approve")


def test_pick_data_without_declaration_would_fail(monkeypatch, app, assets):
    """反向确认：把 into 去掉，同名变量确实会被判未定义（证明上面的测试测到了东西）。"""
    from platform_app import validation
    from platform_app.errors import AppError

    monkeypatch.setattr(validation, "freeze_datasource", lambda project_id: {"sql": 1})
    steps = [
        {
            "step_no": 1,
            "keyword_code": "REQUEST",
            "params": {
                "method": "POST",
                "url": "/dev-api/asset/loan/${LOAN_ID}/approve",
                "var": "APPROVE",
            },
        },
    ]
    with app.app_context():
        with pytest.raises(AppError) as excinfo:
            validation.validate_steps(steps, assets["project"]["id"])
    assert "运行占位符" in excinfo.value.message
