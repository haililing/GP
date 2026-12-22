"""页面质量审计前的渲染稳定等待工具（settle.py）。

职责概述：
在执行布局测量或无障碍扫描前等待页面字体就绪、连续两帧动画重绘（requestAnimationFrame）及短暂静默窗口，降低异步组件过渡态引发的误报。
"""


# 等待有时间上限。画面趋于稳定仍不代表业务正确，重要结果要用断言验证。
def wait_for_stable(page, ms=250):
    """字体就绪 + 两次重绘 + 一小段静默。任何失败都只跳过，不影响审计本身。"""
    try:
        page.evaluate(
            "async () => { await document.fonts.ready;"
            " await new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r))); }"
        )
    except Exception:
        pass
    try:
        page.wait_for_timeout(ms)
    except Exception:
        pass
