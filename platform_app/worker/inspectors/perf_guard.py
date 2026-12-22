# perf_guard.py　性能检查器。
# 连接浏览器测量与平台的性能记录。

"""PERF 维度：页面稳定后采一次前端性能，与上一次同类采样比较。"""

from platform_app import performance

from .base import Inspector


class PerfInspector(Inspector):
    code = "perf"
    dimension = "PERF"

    def __init__(self, page, config=None, viewport="1440x900", browser="chromium"):
        super().__init__(page=page, config=config)
        self.viewport = viewport
        self.browser = browser
        self.samples = 0
        self.last = []
        performance.install(page)

    # 步骤完成提供一次观察机会。性能数据描述页面加载情况，与业务断言分开统计。
    def on_step_done(self, ctx):
        if not self.enabled:
            return []
        step = (ctx or {}).get("step") or {}
        if step.get("keyword_code") not in {"OPEN_PAGE"}:
            return []
        page_key = (step.get("page") or {}).get("page_key")
        if not page_key:
            return []
        task = ctx["task"]
        metrics = performance.measure(ctx.get("page"), self.config.get("settle_ms", 600))
        if not metrics:
            return []
        performance.store(
            project_id=task.project_id,
            task_id=task.id,
            case_result_id=(ctx.get("case_result").id if ctx.get("case_result") else None),
            step_result_id=(ctx.get("step_result").id if ctx.get("step_result") else None),
            page_key=page_key,
            viewport=self.viewport,
            browser=self.browser,
            url_path=(step.get("page") or {}).get("path") or "/",
            metrics=metrics,
        )
        found = performance.evaluate(
            task.project_id, page_key, self.viewport, self.browser, metrics, self.config
        )
        self.samples += 1
        self.last.append({"page_key": page_key, "lcp": metrics.get("lcp_ms"), "findings": len(found)})
        return found

    def snapshot(self):
        return {"counts": {"samples": self.samples}, "last": self.last[-10:]}
