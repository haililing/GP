# a11y_guard.py　无障碍检查器。
# 连接步骤完成事件和 a11y 模块的页面检查。

"""A11Y 维度：页面稳定后跑一次离线 axe-core。"""

from platform_app import a11y

from .base import Inspector


class A11yInspector(Inspector):
    code = "a11y"
    dimension = "A11Y"

    def __init__(self, page, config=None, viewport="1440x900"):
        super().__init__(page=page, config=config)
        self.viewport = viewport
        self.scans = 0
        self.last = []

    # 先判断当前页面是否需要采样，避免每个动作都重复执行完整扫描。
    def on_step_done(self, ctx):
        if not self.enabled:
            return []
        step = (ctx or {}).get("step") or {}
        if step.get("keyword_code") not in {"OPEN_PAGE"}:
            return []
        page_key = (step.get("page") or {}).get("page_key")
        if not page_key:
            return []
        found = a11y.scan(ctx.get("page"), page_key, self.viewport, self.config)
        self.scans += 1
        self.last.append({"page_key": page_key, "findings": len(found)})
        return found

    def snapshot(self):
        return {
            "counts": {"scans": self.scans},
            "available": a11y.available(),
            "last": self.last[-10:],
        }
