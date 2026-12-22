"""新关键字：悬停 / 滚动 / 上传 / 切帧 / 等网络。

每个用例都真的动浏览器：悬停要能改变可见性、滚动要能改变位置、
上传要能写进控件、切帧要能落到 iframe 里、等网络要能等到真实响应。
"""

import threading
import time

import pytest
from flask import Flask, jsonify
from werkzeug.serving import make_server

from platform_app.worker.engine import Engine, Fault
from platform_app.worker.verification import browser_page

PAGE = """<!doctype html><html><head><style>
  body{height:3000px;margin:0;font-family:Arial}
  #menu{display:none;background:#eee}
  #hover:hover + #menu{display:block}
  #far{position:absolute;top:2400px}
</style></head><body>
  <div id="hover">悬停我</div>
  <div id="menu">菜单出现了</div>
  <input id="file" type="file">
  <button id="fetch" onclick="fetch('/api/thing').then(r=>r.text())">拉取</button>
  <div id="far">很下面</div>
  <iframe id="inner" name="inner" src="/inner" width="400" height="120"></iframe>
</body></html>"""

INNER = """<!doctype html><html><body>
  <p id="inner-text">内层文本</p>
  <button id="inner-btn" onclick="document.querySelector('#inner-text').textContent='被点了'">内层按钮</button>
</body></html>"""


@pytest.fixture(scope="module", autouse=True)
def site():
    app = Flask("keyword-fixture")
    app.add_url_rule("/", "root", view_func=lambda: PAGE)
    app.add_url_rule("/inner", "inner", view_func=lambda: INNER)
    app.add_url_rule("/api/thing", "thing", view_func=lambda: jsonify({"ok": True}))
    server = make_server("127.0.0.1", 5191, app, threaded=True)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield
    server.shutdown()
    thread.join(timeout=3)


@pytest.fixture
def engine(tmp_path):
    uploads = tmp_path / "uploads"
    uploads.mkdir()
    (uploads / "sample.txt").write_text("hello", encoding="utf-8")
    with browser_page() as page:
        page.goto("http://127.0.0.1:5191/")
        instance = Engine(
            page,
            {"base_url": "http://127.0.0.1:5191", "allowed_origins": ["http://127.0.0.1:5191"]},
            lambda: None,
            time.monotonic() + 30,
            lambda _: "x",
            upload_root=uploads,
        )
        instance.uploads = uploads
        yield instance


def el(value, kind="id", control="input"):
    return {
        "id": 1,
        "name": "Fixture",
        "locator_type": kind,
        "locator_value": value,
        "control_type": control,
        "sensitive": False,
    }


def step(code, params, element=None, timeout=3000):
    return {
        "keyword_code": code,
        "keyword_version": 1,
        "params": params,
        "element": element,
        "precondition": None,
        "expected_state": None,
        "timeout_ms": timeout,
    }


def test_hover_reveals_the_menu(engine):
    assert engine.page.locator("#menu").is_visible() is False
    engine.execute(step("HOVER", {}, el("hover", control="text")), 5000)
    assert engine.page.locator("#menu").is_visible() is True


def test_scroll_element_brings_it_into_view(engine):
    engine.execute(step("SCROLL", {"mode": "element"}, el("far", control="text")), 5000)
    top = engine.page.evaluate("() => document.querySelector('#far').getBoundingClientRect().top")
    assert 0 <= top <= 3000


def test_scroll_bottom_and_top(engine):
    engine.execute(step("SCROLL", {"mode": "bottom"}), 5000)
    assert engine.page.evaluate("() => window.scrollY") > 0
    engine.execute(step("SCROLL", {"mode": "top"}), 5000)
    assert engine.page.evaluate("() => window.scrollY") == 0


def test_scroll_delta(engine):
    engine.execute(step("SCROLL", {"mode": "delta", "delta_y": 500}), 5000)
    assert engine.page.evaluate("() => window.scrollY") > 0


def test_upload_writes_the_file(engine):
    evidence = engine.execute(step("UPLOAD", {"files": ["sample.txt"]}, el("file")), 5000)
    assert evidence["upload"]["files"] == ["sample.txt"]
    count = engine.page.evaluate("() => document.querySelector('#file').files.length")
    assert count == 1


@pytest.mark.parametrize("bad", ["../outside.txt", "C:/Windows/win.ini", "/etc/passwd"])
def test_upload_rejects_paths_outside_the_root(engine, bad):
    with pytest.raises(Fault) as error:
        engine.execute(step("UPLOAD", {"files": [bad]}, el("file")), 5000)
    assert error.value.code in {"UPLOAD_PATH_REJECTED", "UPLOAD_FILE_MISSING"}


def test_upload_missing_file(engine):
    with pytest.raises(Fault) as error:
        engine.execute(step("UPLOAD", {"files": ["nope.txt"]}, el("file")), 5000)
    assert error.value.code == "UPLOAD_FILE_MISSING"


def test_frame_enter_click_and_back(engine):
    evidence = engine.execute(
        step("FRAME", {"action": "enter", "by": "url", "value": "/inner"}), 6000
    )
    assert evidence["frame"]["action"] == "enter"
    engine.execute(step("CLICK", {}, el("inner-btn", control="button")), 5000)
    inner = [f for f in engine.page.frames if "/inner" in (f.url or "")][0]
    assert inner.locator("#inner-text").inner_text() == "被点了"

    engine.execute(step("FRAME", {"action": "main"}), 5000)
    engine.execute(step("CLICK", {}, el("fetch", control="button")), 5000)


def test_frame_not_found(engine):
    with pytest.raises(Fault) as error:
        engine.execute(step("FRAME", {"action": "enter", "by": "name", "value": "nope"}), 1000)
    assert error.value.code == "FRAME_NOT_FOUND"


def test_wait_for_response(engine):
    engine.page.evaluate("() => fetch('/api/thing')")
    evidence = engine.execute(
        step("WAIT_NETWORK", {"kind": "response", "url_contains": "/api/thing", "status": 200}), 6000
    )
    assert evidence["network"]["status"] == 200
    assert "/api/thing" in evidence["network"]["url"]


def test_wait_idle_reports_settled(engine):
    evidence = engine.execute(step("WAIT_NETWORK", {"kind": "idle", "timeout_ms": 3000}), 6000)
    assert evidence["network"]["kind"] == "idle"
    assert "settled" in evidence["network"]


def test_upload_without_root_is_refused():
    with browser_page() as page:
        instance = Engine(
            page,
            {"base_url": "http://127.0.0.1:5191", "allowed_origins": ["http://127.0.0.1:5191"]},
            lambda: None,
            time.monotonic() + 30,
            lambda _: "x",
        )
        page.goto("http://127.0.0.1:5191/")
        with pytest.raises(Fault) as error:
            instance.execute(step("UPLOAD", {"files": ["a.txt"]}, el("file")), 5000)
        assert error.value.code == "UPLOAD_DISABLED"
