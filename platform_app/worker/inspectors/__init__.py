# inspectors/__init__.py　检查器装配入口。
# 把项目启用的质量维度组合成一次运行使用的检查器列表。

"""检查器注册：按项目配置装配，未实现的维度不装配。"""

from platform_app import a11y as a11y_service
from platform_app import layout as layout_service
from platform_app import performance as perf_service
from platform_app import visual as visual_service

from ..recorder import Recorder
from .a11y_guard import A11yInspector
from .base import Inspector, Registry
from .layout_guard import LayoutInspector
from .perf_guard import PerfInspector
from .runtime_guard import RuntimeInspector
from .visual_guard import VisualInspector

__all__ = [
    "Inspector",
    "Registry",
    "RuntimeInspector",
    "VisualInspector",
    "LayoutInspector",
    "A11yInspector",
    "PerfInspector",
    "Recorder",
    "build_registry",
]

DEFAULT_VIEWPORT = "1440x900"
DEFAULT_BROWSER = "chromium"


# 注册的检查器会接收后续步骤或用例事件，未启用的维度无需执行采样。
def build_registry(page, config, viewport=DEFAULT_VIEWPORT, browser=DEFAULT_BROWSER):
    """按 inspector_cfg 装配。config 来自项目 Profile，缺省开 runtime / visual / layout / a11y。

    未实现的维度（perf）即便配置为 enabled 也不会被装配——
    装配一个空检查器只会让人误以为"这个维度在跑"。
    """
    config = config or {}
    inspectors = []

    runtime_cfg = config.get("runtime") or {}
    if runtime_cfg.get("enabled", True):
        inspectors.append(RuntimeInspector(Recorder(page, runtime_cfg), runtime_cfg))

    visual_cfg = visual_service.config(config)
    if visual_cfg.get("enabled", True):
        inspectors.append(VisualInspector(page, visual_cfg, viewport=viewport, browser=browser))

    layout_cfg = layout_service.config(config)
    if layout_cfg.get("enabled", True):
        inspectors.append(LayoutInspector(page, layout_cfg, viewport=viewport))

    a11y_cfg = a11y_service.config(config)
    if a11y_cfg.get("enabled", True) and a11y_service.available():
        inspectors.append(A11yInspector(page, a11y_cfg, viewport=viewport))

    perf_cfg = perf_service.config(config)
    if perf_cfg.get("enabled", True):
        inspectors.append(
            PerfInspector(page, perf_cfg, viewport=viewport, browser=browser)
        )

    return Registry(inspectors)
