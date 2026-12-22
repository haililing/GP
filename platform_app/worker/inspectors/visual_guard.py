# visual_guard.py　视觉检查器。
# 按步骤上下文决定是否触发截图比较。

"""VISUAL 维度：在页面稳定的关键字结束后取一次镜头，与基线比对。"""

from platform_app import visual

from .base import Inspector

RESULTS = ("BASELINE_CREATED", "HASH_HIT", "PIXEL_PASS", "DIFF", "SIZE_CHANGED", "ERROR")


class VisualInspector(Inspector):
    code = "visual"
    dimension = "VISUAL"

    def __init__(self, page, config=None, viewport="1440x900", browser="chromium"):
        super().__init__(page=page, config=config)
        self.viewport = viewport
        self.browser = browser
        self.stats = {name: 0 for name in RESULTS}
        self.last = []

    # 从这里跟踪当前页面如何交给 visual 模块处理，像素差异算法另见 visual_diff。
    def on_step_done(self, ctx):
        if not self.enabled:
            return []
        step = (ctx or {}).get("step") or {}
        if step.get("keyword_code") not in visual.SHOT_KEYWORDS:
            return []
        page_key = (step.get("page") or {}).get("page_key")
        if not page_key:
            return []
        findings, stats = visual.evaluate(
            page=ctx.get("page"),
            task=ctx["task"],
            case_result=ctx.get("case_result"),
            step_result=ctx.get("step_result"),
            page_key=page_key,
            cfg=self.config,
            viewport=self.viewport,
            browser=self.browser,
            guard=ctx.get("guard"),
        )
        name = stats.get("result")
        if name in self.stats:
            self.stats[name] += 1
        self.last.append(stats)
        return findings

    def snapshot(self):
        return {"counts": dict(self.stats), "shots": list(self.last[-10:])}
