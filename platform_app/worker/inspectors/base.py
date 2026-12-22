# base.py　检查器生命周期。
# 运行器发出事件，注册表将它们分派给已启用的质量检查器。

"""检查器基类与注册表。

一条纪律：**检查器是旁路**。它只读页面、不点不改，任何异常都只能变成一条
`INSPECTOR_ERROR` 记录，绝不允许让用例变红——否则"检查器坏了"会被读成"产品坏了"。
"""


# 各维度只需要实现关心的阶段，例如步骤完成或用例结束。
class Inspector:
    code = "base"
    dimension = "RUNTIME"

    def __init__(self, page=None, config=None):
        self.page = page
        self.config = config or {}

    @property
    def enabled(self):
        return bool(self.config.get("enabled", True))

    def on_case_start(self, case_ctx):
        return []

    def on_page_ready(self, page_ctx):
        return []

    def on_step_done(self, step_ctx):
        return []

    def on_case_end(self, case_ctx):
        return []


class Registry:
    """按配置装配检查器，并保证单个检查器的异常不会外泄。"""

    def __init__(self, inspectors):
        self.inspectors = [item for item in inspectors if item.enabled]
        self.errors = []

    # 统一分发事件并处理检查器异常，便于识别是质量采集出错还是业务操作失败。
    def _run(self, hook, context):
        collected = []
        for inspector in self.inspectors:
            try:
                collected.extend(getattr(inspector, hook)(context) or [])
            except Exception as exc:  # 检查器失败不影响执行结论
                self.errors.append(
                    {"inspector": inspector.code, "hook": hook, "error": f"{type(exc).__name__}: {exc}"[:300]}
                )
        return collected

    def on_case_start(self, case_ctx):
        return self._run("on_case_start", case_ctx)

    def on_page_ready(self, page_ctx):
        return self._run("on_page_ready", page_ctx)

    def on_step_done(self, step_ctx):
        return self._run("on_step_done", step_ctx)

    def on_case_end(self, case_ctx):
        return self._run("on_case_end", case_ctx)

    def codes(self):
        return [item.code for item in self.inspectors]

    def snapshot(self):
        """各检查器的原始采集计数，写进运行日志用——没有这行数字，
        "采集器到底有没有在工作"就只能靠猜。"""
        data = {}
        for inspector in self.inspectors:
            try:
                if hasattr(inspector, "snapshot"):
                    data[inspector.code] = inspector.snapshot()
            except Exception:
                data[inspector.code] = {"error": True}
        return data
