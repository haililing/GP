"""Worker 证据采集的两道硬规矩（不起浏览器，全部用假页）。

背景：P6 的 483 步全部产出 1440x900 纯白 PNG，`current_url` 一律 `about:blank`。
根因不是采集器坏了，是**采错了页**——步骤跑在 Engine 的命名会话页上
（`engine.open_session()` 新建 context+page），截图与 current_url 却取 runtime 在用例开始时
建的默认页，那张页从头到尾没导航过。

这里守两件事，两件都不需要真浏览器：

1. `runtime.active_page()` 取活动会话页，engine 为 None / 页面已关 / 取不到时才退回默认页；
2. `evidence.capture()` 对「没导航」「没画出来」「拍出来是纯白」三种情况一律不落产物，
   返回 UNAVAILABLE + 原因，并且不写 Artifact 行。
"""

import struct
import uuid
import zlib
from importlib.util import find_spec
from pathlib import Path

from platform_app.models import Artifact, Project, Task, db
from platform_app.worker import evidence as evidence_module
from platform_app.worker import runtime as runtime_module

BASE_URL = "http://127.0.0.1:18090"
HAS_PIL = find_spec("PIL") is not None


# ---------------------------------------------------------------- 造一张真 PNG
def make_png(width, height, rgb):
    """最小 PNG（RGB24，无隔行）：用来区分「纯白帧」和「真页面」。不依赖 Pillow。"""

    def chunk(tag, data):
        return (
            struct.pack(">I", len(data))
            + tag
            + data
            + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)
        )

    raw = b"".join(b"\x00" + bytes(rgb) * width for _ in range(height))
    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", header)
        + chunk(b"IDAT", zlib.compress(raw))
        + chunk(b"IEND", b"")
    )


# ---------------------------------------------------------------- 假页
class FakeLocator:
    def count(self):
        return 0


class FakeBrowser:
    def is_connected(self):
        return True


class FakeContext:
    def __init__(self):
        self.browser = FakeBrowser()


class FakePage:
    def __init__(self, url, content=None, image=None, closed=False, evaluate_error=False):
        self._url = url
        self._content = content if content is not None else {"text": 120, "visible": 40, "elements": 400}
        self._image = image
        self._closed = closed
        self._evaluate_error = evaluate_error
        self._context = FakeContext()
        self.settled = 0
        self.shots = 0

    @property
    def url(self):
        return self._url

    @property
    def context(self):
        return self._context

    def is_closed(self):
        return self._closed

    def wait_for_load_state(self, state, timeout=None):
        self.settled += 1

    def evaluate(self, script):
        if self._evaluate_error:
            raise RuntimeError("页面正在导航")
        return dict(self._content)

    def locator(self, selector):
        return FakeLocator()

    def screenshot(self, path=None, mask=None, timeout=None, full_page=None):
        self.shots += 1
        if self._image is None:
            raise RuntimeError("没有画面")
        Path(path).write_bytes(self._image)


class FakeTask:
    def __init__(self, task_id, project_id):
        self.id = task_id
        self.project_id = project_id
        self.snapshot = {
            "sensitive_elements": [],
            "execution": {"screenshot_timeout_ms": 5000},
        }


class FakeEngine:
    def __init__(self, page):
        self._page = page

    @property
    def page(self):
        return self._page


class BrokenEngine:
    @property
    def page(self):
        raise RuntimeError("还没有任何会话")


#: 冻结快照里 capture() 只用到这两段；测试任务在 CREATED 状态没有冻结快照，就地补上。
FROZEN = {
    "sensitive_elements": [],
    "execution": {"screenshot_timeout_ms": 5000},
    "steps": [],
}


def frozen_task(task_id):
    task = db.session.get(Task, task_id)
    task.snapshot = dict(FROZEN)
    return task


# ---------------------------------------------------------------- 活动页选择
def test_active_page_prefers_engine_session_page():
    """步骤在会话页上执行，证据就必须取会话页——不是 runtime 的默认页。"""
    default_page = FakePage("about:blank", content={"text": 0, "visible": 0, "elements": 2})
    session_page = FakePage(BASE_URL + "/maintenance/order")
    engine = FakeEngine(session_page)

    chosen = runtime_module.active_page(engine, default_page)
    assert chosen is session_page
    # runtime 用的就是 evidence.current_url：取会话页才会得到站内地址
    assert evidence_module.current_url(chosen) == BASE_URL + "/maintenance/order"


def test_active_page_falls_back_only_when_engine_is_missing_or_dead():
    default_page = FakePage("about:blank")
    assert runtime_module.active_page(None, default_page) is default_page
    assert runtime_module.active_page(BrokenEngine(), default_page) is default_page
    closed = FakePage(BASE_URL + "/closed", closed=True)
    assert runtime_module.active_page(FakeEngine(closed), default_page) is default_page


# ---------------------------------------------------------------- 不落空白产物
def test_capture_refuses_about_blank_page(app, assets):
    task_id = new_task(app, assets)
    with app.app_context():
        task = frozen_task(task_id)
        page = FakePage(
            "about:blank",
            content={"text": 0, "visible": 0, "elements": 2},
            image=make_png(8, 8, (255, 255, 255)),
        )
        status, reason, artifact_id = evidence_module.capture(page, task, None, {"steps": []})
        assert status == "UNAVAILABLE"
        assert "尚未导航" in reason
        assert artifact_id is None
        assert page.shots == 0, "没导航的页面根本不该触发截图"
        assert db.session.scalar(db.select(Artifact).where(Artifact.task_id == task_id)) is None


def test_capture_refuses_page_without_visible_content(app, assets):
    """地址是站内的，但文档一个字都没有（中栏白屏）——同样不落产物。"""
    task_id = new_task(app, assets)
    with app.app_context():
        task = frozen_task(task_id)
        page = FakePage(
            BASE_URL + "/maintenance/order",
            content={"text": 0, "visible": 1, "elements": 2},
            image=make_png(8, 8, (255, 255, 255)),
        )
        status, reason, artifact_id = evidence_module.capture(page, task, None, {"steps": []})
        assert status == "UNAVAILABLE" and "没有可见内容" in reason
        assert artifact_id is None and page.shots == 0


def test_capture_offers_nothing_when_page_is_navigating(app, assets):
    task_id = new_task(app, assets)
    with app.app_context():
        task = frozen_task(task_id)
        page = FakePage(BASE_URL + "/maintenance/order", evaluate_error=True)
        status, reason, artifact_id = evidence_module.capture(page, task, None, {"steps": []})
        assert status == "UNAVAILABLE" and "正在导航" in reason and artifact_id is None


def test_capture_drops_white_product_even_when_dom_looks_ready(app, assets):
    """DOM 说有内容、画出来却是纯白（首帧/遮罩）——由产物校验兜住并删文件。"""
    task_id = new_task(app, assets)
    with app.app_context():
        task = frozen_task(task_id)
        page = FakePage(BASE_URL + "/maintenance/order", image=make_png(16, 16, (255, 255, 255)))
        status, reason, artifact_id = evidence_module.capture(page, task, None, {"steps": []})
        if HAS_PIL:
            assert status == "UNAVAILABLE" and "空白帧" in reason
            assert artifact_id is None
            assert db.session.scalar(db.select(Artifact).where(Artifact.task_id == task_id)) is None
        else:
            # 没有 Pillow 时只有前两道守卫：DOM 判据说页面有内容就放行，这是设计上的降级。
            assert status == "CAPTURED"


def test_capture_saves_real_page(app, assets):
    """正常页面照旧落库：状态 CAPTURED、有 artifact、文件在盘上。"""
    task_id = new_task(app, assets)
    with app.app_context():
        task = frozen_task(task_id)
        page = FakePage(BASE_URL + "/maintenance/order", image=make_png(16, 16, (30, 90, 160)))
        status, reason, artifact_id = evidence_module.capture(page, task, None, {"steps": []})
        assert status == "CAPTURED" and reason is None and artifact_id
        row = db.session.get(Artifact, artifact_id)
        assert row is not None and row.task_id == task_id
        assert row.size_bytes > 0
        assert Path(app.config["STORAGE_ROOT"], row.relative_path).is_file()


def test_capture_reports_unavailable_when_page_is_closed(app, assets):
    task_id = new_task(app, assets)
    with app.app_context():
        task = frozen_task(task_id)
        page = FakePage(BASE_URL + "/x", closed=True, image=make_png(8, 8, (0, 0, 0)))
        status, reason, artifact_id = evidence_module.capture(page, task, None, {"steps": []})
        assert (status, artifact_id) == ("UNAVAILABLE", None)
        assert "关闭" in reason


def new_task(app, assets):
    """造一条真实的任务行（只为了 Artifact 的外键与 project_id，不提交、不进队列）。

    走 POST /tasks 会撞「用例没有配置步骤」的提交校验——这些用例验的是采集器，
    不是队列，所以直接落一行 CREATED 任务，测完由 conftest 的收尾逻辑兜住。
    """
    with app.app_context():
        project = db.session.get(Project, assets["project"]["id"])
        task = Task(
            project_id=project.id,
            created_by=project.owner_id,
            operation="CREATE_TEST_RUN",
            idempotency_key=f"evidence-{uuid.uuid4()}",
            request_hash="0" * 64,
            kind="TEST_RUN",
            status="CREATED",
            case_ids=[assets["case"]["id"]],
        )
        db.session.add(task)
        db.session.commit()
        return task.id
