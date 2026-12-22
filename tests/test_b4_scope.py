"""B4 作用域（`SCOPE`）：一个机制解决"弹窗里的确定"与"表格行内的按钮"。

这两件事原来都只能靠把定位器写成 `xpath=//div[@class='el-dialog']//button` 硬编码，
换一个弹窗就要重配一次。SCOPE 把它们变成"换根"——和 FRAME 同一个思路，
所以只要 `LocatorAdapter` 真的从作用域根往下解析，20 个关键字自动全部受益。

测试分三层，缺一层就会漏掉一类失败：
1. 契约：三种分支的形状，以及"不引用元素"这条（引用元素会和元素模型打架）
2. 转换：参数 → 选择器（写错了就永远找不到目标，而且错误信息指向别处）
3. 根替换：`LocatorAdapter` 必须真的把根换掉——这一条最容易静默失效，
   丢了作用域一切照常工作，只是点到了页面主体那个同名按钮。
"""

import pytest

from platform_app.worker.adapters import LocatorAdapter
from platform_app.worker.engine import Engine


def make_page_element(client, headers, project_id, **body):
    page = client.post(
        f"/api/v1/projects/{project_id}/pages", json={"name": "p", "path": "/p"}, headers=headers
    ).json["data"]
    return client.post(f"/api/v1/pages/{page['id']}/elements", json=body, headers=headers)


def save_steps(client, headers, case_id, steps):
    return client.put(f"/api/v1/test-cases/{case_id}/steps", json={"steps": steps}, headers=headers)


def test_scope_does_not_need_an_element(assets, client):
    """作用域是"在哪找"，不是"找什么"——引用元素会把它和元素操作混成一件事。"""
    ok = save_steps(
        client,
        assets["headers"],
        assets["case"]["id"],
        [
            {"step_no": 1, "keyword_code": "SCOPE", "params": {"mode": "main"}},
            {
                "step_no": 2,
                "keyword_code": "SCOPE",
                "params": {"mode": "dialog", "title_contains": "新增设备"},
            },
            {
                "step_no": 3,
                "keyword_code": "SCOPE",
                "params": {"mode": "css", "value": ".el-table__row:has-text('DEV-1')"},
            },
        ],
    )
    assert ok.status_code == 200, ok.json


def test_scope_rejects_an_element_reference(assets, client):
    element = make_page_element(
        client,
        assets["headers"],
        assets["project"]["id"],
        name="确定",
        control_type="button",
        locator_type="css",
        locator_value="button",
        allowed_actions=["CLICK"],
    ).json["data"]
    res = save_steps(
        client,
        assets["headers"],
        assets["case"]["id"],
        [
            {
                "step_no": 1,
                "keyword_code": "SCOPE",
                "element_id": element["id"],
                "params": {"mode": "main"},
            }
        ],
    )
    assert res.status_code == 400


@pytest.mark.parametrize(
    "params",
    [
        {"mode": "css"},  # 没有 value：等于"限定到随便哪儿"
        {"mode": "dialog", "index": 0, "title_contains": ""},  # 空标题会把 filter 变成 no-op
        {"mode": "unknown"},
        {"mode": "main", "value": "extra"},  # main 不收别的参数
    ],
)
def test_scope_rejects_illegal_shapes(assets, client, params):
    res = save_steps(
        client,
        assets["headers"],
        assets["case"]["id"],
        [{"step_no": 1, "keyword_code": "SCOPE", "params": params}],
    )
    assert res.status_code == 400


def test_scope_selector_mapping():
    assert Engine._scope_selector(None, "dialog", {}) == ".el-dialog"
    assert Engine._scope_selector(None, "drawer", {}) == ".el-drawer"
    assert Engine._scope_selector(None, "css", {"value": ".row"}) == "css=.row"


class FakeLocator:
    """只记路径，不碰浏览器：这条测试要证明的是"根换了"，不是"能点中"。"""

    def __init__(self, path=""):
        self.path = path

    def locator(self, selector):
        return type(self)(f"{self.path} >> {selector}")

    def get_by_text(self, value, exact=False):
        return type(self)(f"{self.path} >> text={value}")

    def filter(self, **_kwargs):
        return self


def test_adapter_really_moves_the_root():
    adapter = LocatorAdapter(FakeLocator(), ["css=.el-dialog", "css=.el-table__row"])
    css = adapter.locate({"locator_type": "css", "locator_value": "button"})
    assert css.path == " >> css=.el-dialog >> css=.el-table__row >> css=button"
    text = adapter.locate({"locator_type": "text", "locator_value": "确定"})
    assert text.path == " >> css=.el-dialog >> css=.el-table__row >> text=确定"
    # 没有作用域时根就是 page，别把空列表当成"匹配一切"的前缀
    assert LocatorAdapter(FakeLocator()).locate(
        {"locator_type": "css", "locator_value": "a"}
    ).path == " >> css=a"


class StubLocator(FakeLocator):
    def __init__(self, path="", count=1):
        super().__init__(path)
        self._count = count

    def filter(self, **_kwargs):
        return self

    def count(self):
        return self._count


class StubBudget:
    def remaining(self):
        return 0

    def pause(self, _ms=80):
        return None


def bare_engine(chain=None):
    """只装作用域需要的那几样，避免把整台浏览器拖进单测。"""
    engine = Engine.__new__(Engine)
    engine.frame = None
    engine._sessions = {"default": StubLocator()}
    engine.active_session = "default"
    engine.scope_chain = list(chain or [])
    engine.evidence = {}
    return engine


def test_dialog_drops_the_previous_scope():
    """弹窗/抽屉渲染在 body 下（append-to-body），相对"当前那一行"永远找不到。

    这条锁的是实测踩到的坑：先 SCOPE 到表格行，再 SCOPE drawer，
    抽屉明明开着却报 SCOPE_NOT_FOUND——因为它不在那一行里。
    """
    engine = bare_engine(["css=.el-table__body tr:first-child"])
    Engine.enter_scope(engine, {"params": {"mode": "drawer"}}, StubBudget())
    assert engine.scope_chain == [".el-drawer"]


def test_css_scope_stacks_on_the_current_root():
    """弹窗里的那张子表格的某一行——这是 css 模式要表达的叠加，不能把链清空。"""
    engine = bare_engine(["css=.el-dialog"])
    Engine.enter_scope(engine, {"params": {"mode": "css", "value": ".el-table__row"}}, StubBudget())
    assert engine.scope_chain == ["css=.el-dialog", "css=.el-table__row"]


def test_scope_main_clears_everything():
    engine = bare_engine(["css=.el-dialog", "css=.el-table__row"])
    Engine.enter_scope(engine, {"params": {"mode": "main"}}, StubBudget())
    assert engine.scope_chain == []
