"""Playwright 元素定位转换器与证据文件存储边界适配器（worker/adapters.py）。

职责概述：
1. LocatorAdapter：在当前文档根（Page 或 iframe Frame）与累积容器作用域链（scope_chain）下，将平台统一定义的四种定位方式（id / css / xpath / text）转换为 Playwright Locator。
2. EvidenceStorage：统一校验截图等执行产物的相对落盘路径，防止路径穿越逃逸出 storage 根目录。
"""

import json
from pathlib import Path


class LocatorAdapter:
    """把元素模型翻译成 Playwright 定位器。

    `scope_chain` 是元素查找的额外根（SCOPE 关键字累积出来的），逐级 `.locator()` 下钻：
    `["css=.el-dialog"]` 之下找的每个元素都只在那个对话框里解析。
    根是 Frame 还是 Page 都能用——两者都有 `.locator()` / `.get_by_text()`，
    所以"进了 iframe"与"进了弹窗"能叠在一起，不需要两套实现。
    """

    def __init__(self, page, scope_chain=None):
        self.page = page
        self.root = page
        for selector in scope_chain or ():
            self.root = self.root.locator(selector)

    # 界面元素 · 将定位配置转换为 Playwright Locator
    # 页面与元素管理提供 ID、CSS Selector、XPath 和文本四种定位方式。这里只构造 Playwright Locator，
    # DOM 元素是否唯一、是否可见由 Engine.find 在当前页面或操作范围内检查。
    def locate(self, element):
        kind, value = element["locator_type"], element["locator_value"]
        if kind == "id":
            # 通过属性选择器匹配完整 ID，避免将 ID 内的点号等字符误解释为 CSS 语法。
            return self.root.locator("[id=" + json.dumps(value) + "]")
        if kind == "xpath":
            return self.root.locator("xpath=" + value)
        if kind == "text":
            return self.root.get_by_text(value, exact=True).filter(visible=True)
        if kind == "css":
            return self.root.locator("css=" + value)
        raise ValueError("Unsupported locator type")


# 结果查看 · 证据文件路径检查
# 证据文件的读取与写入共用路径检查。写入可创建父目录，读取不改变目录结构。
class EvidenceStorage:
    def __init__(self, root):
        self.root = Path(root).resolve()

    # 将记录中的路径解析为实际文件位置时，还要检查存储目录边界。
    def resolve(self, relative):
        path = (self.root / relative).resolve()
        if path == self.root or not path.is_relative_to(self.root):
            raise ValueError("Evidence path outside storage root")
        return path

    def target(self, relative):
        path = self.resolve(relative)
        path.parent.mkdir(parents=True, exist_ok=True)
        return path
