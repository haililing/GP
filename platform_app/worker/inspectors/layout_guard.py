# layout_guard.py　布局检查器。
# 决定在什么页面时机调用 layout 模块采集元素位置。

"""LAYOUT 维度：在页面稳定后跑一次几何审计。"""

from platform_app import layout

from .base import Inspector


class LayoutInspector(Inspector):
    code = "layout"
    dimension = "LAYOUT"

    def __init__(self, page, config=None, viewport="1440x900"):
        super().__init__(page=page, config=config)
        self.viewport = viewport
        self.audits = 0
        self.last = []

    # 把页面标识和视口一起传给布局检查，避免丢失复现问题需要的窗口尺寸。
    def on_step_done(self, ctx):
        if not self.enabled:
            return []
        step = (ctx or {}).get("step") or {}
        if step.get("keyword_code") not in {"OPEN_PAGE"}:
            return []
        page_key = (step.get("page") or {}).get("page_key")
        if not page_key:
            return []
        found = layout.audit(ctx.get("page"), page_key, self.viewport, self.config)
        self.audits += 1
        self.last.append({"page_key": page_key, "findings": len(found)})
        return found

    def snapshot(self):
        return {"counts": {"audits": self.audits}, "last": self.last[-10:]}
