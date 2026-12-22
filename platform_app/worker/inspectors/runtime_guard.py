# runtime_guard.py　运行时异常检查器。
# 汇总浏览器中的脚本、控制台和网络事件。

"""RUNTIME 维度：把录制到的 console/异常/失败请求/5xx 折算成发现。"""

from .base import Inspector


class RuntimeInspector(Inspector):
    code = "runtime"
    dimension = "RUNTIME"

    def __init__(self, recorder, config=None):
        super().__init__(page=None, config=config)
        self.recorder = recorder

    # 等本条用例收尾再整理记录，便于把分散事件归到同一次执行。
    def on_case_end(self, case_ctx):
        if not self.enabled or self.recorder is None:
            return []
        path = (case_ctx or {}).get("path") or "/"
        return self.recorder.findings(path, self.config.get("max_items"))

    def snapshot(self):
        return self.recorder.snapshot() if self.recorder else {}
