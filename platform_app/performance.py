"""前端页面性能指标采样与相对预算退化判定模块（performance.py）。

职责概述：
采集页面渲染与资源传输指标（LCP、TBT、传输字节），与同项目、同页面、同视口、同浏览器的上一次历史采样进行相对退化比对，超出双条件阈值时产出 PERF 维度质量发现。
"""

from sqlalchemy import func

from .models import PerfSample, db

INIT_SCRIPT = r"""
(() => {
  if (window.__GP_PERF__) return;
  const state = { lcp: 0, cls: 0, tbt: 0, longtasks: 0 };
  window.__GP_PERF__ = state;
  try {
    new PerformanceObserver((list) => {
      for (const entry of list.getEntries()) {
        if (entry.startTime > state.lcp) state.lcp = entry.startTime;
      }
    }).observe({ type: "largest-contentful-paint", buffered: true });
  } catch (e) {}
  try {
    new PerformanceObserver((list) => {
      for (const entry of list.getEntries()) {
        if (!entry.hadRecentInput) state.cls += entry.value;
      }
    }).observe({ type: "layout-shift", buffered: true });
  } catch (e) {}
  try {
    new PerformanceObserver((list) => {
      for (const entry of list.getEntries()) {
        state.longtasks += 1;
        state.tbt += Math.max(0, entry.duration - 50);
      }
    }).observe({ type: "longtask", buffered: true });
  } catch (e) {}
})();
"""

MEASURE = r"""
() => {
  const nav = (performance.getEntriesByType("navigation") || [])[0] || {};
  const paint = {};
  for (const entry of performance.getEntriesByType("paint") || []) paint[entry.name] = entry.startTime;
  const resources = performance.getEntriesByType("resource") || [];
  let transfer = 0;
  for (const item of resources) transfer += item.transferSize || 0;
  const state = window.__GP_PERF__ || {};
  const num = (value) => (typeof value === "number" && isFinite(value) ? value : null);
  return {
    ttfb_ms: num(nav.responseStart),
    dom_ms: num(nav.domContentLoadedEventEnd),
    load_ms: num(nav.loadEventEnd),
    fp_ms: num(paint["first-paint"]),
    fcp_ms: num(paint["first-content-paint"] || paint["first-contentful-paint"]),
    lcp_ms: num(state.lcp),
    cls: typeof state.cls === "number" ? state.cls : null,
    tbt_ms: num(state.tbt),
    long_tasks: state.longtasks || 0,
    request_count: resources.length,
    transfer_bytes: Math.round(transfer),
  };
}
"""

DEFAULTS = {
    "enabled": True,
    "lcp_ratio": 1.5,
    "lcp_delta_ms": 300,
    "tbt_delta_ms": 150,
    "transfer_ratio": 1.5,
    "transfer_delta_bytes": 500_000,
    "settle_ms": 600,
}


def config(inspector_cfg):
    merged = dict(DEFAULTS)
    merged.update({k: v for k, v in ((inspector_cfg or {}).get("perf") or {}).items() if k in DEFAULTS})
    return merged


def install(page):
    """在 context 上装 init script：必须早于文档开始执行，否则拿不到 LCP/CLS。"""
    try:
        page.context.add_init_script(INIT_SCRIPT)
    except Exception:
        pass


# 从已加载的页面读取实测值。页面性能指标和整个任务执行耗时各有自己的统计范围。
def measure(page, settle_ms=600):
    try:
        page.wait_for_load_state("load", timeout=settle_ms)
    except Exception:
        pass
    try:
        return page.evaluate(MEASURE)
    except Exception:
        return None


def previous(project_id, page_key, viewport, browser):
    return db.session.scalar(
        db.select(PerfSample)
        .where(
            PerfSample.project_id == project_id,
            PerfSample.page_key == page_key,
            PerfSample.viewport == viewport,
            PerfSample.browser == browser,
        )
        .order_by(PerfSample.id.desc())
    )


def store(project_id, task_id, case_result_id, step_result_id, page_key, viewport, browser, url_path, metrics):
    row = PerfSample(
        project_id=project_id,
        task_id=task_id,
        case_result_id=case_result_id,
        step_result_id=step_result_id,
        page_key=page_key,
        viewport=viewport,
        browser=browser,
        url_path=(url_path or "/")[:500],
        ttfb_ms=metrics.get("ttfb_ms"),
        dom_ms=metrics.get("dom_ms"),
        load_ms=metrics.get("load_ms"),
        fp_ms=metrics.get("fp_ms"),
        fcp_ms=metrics.get("fcp_ms"),
        lcp_ms=metrics.get("lcp_ms"),
        cls=metrics.get("cls"),
        tbt_ms=metrics.get("tbt_ms"),
        long_tasks=metrics.get("long_tasks"),
        request_count=metrics.get("request_count"),
        transfer_bytes=metrics.get("transfer_bytes"),
    )
    db.session.add(row)
    db.session.flush()
    return row


# 将异常指标解释成质量发现，原始采样仍可用于复查。
def evaluate(project_id, page_key, viewport, browser, metrics, cfg):
    """把本次采样与上一次同类采样比较，返回 finding 列表。"""
    if not metrics:
        return []
    base = previous(project_id, page_key, viewport, browser)
    if base is None:
        return []
    findings = []

    lcp, base_lcp = metrics.get("lcp_ms"), base.lcp_ms
    if lcp and base_lcp and lcp > base_lcp * cfg["lcp_ratio"] and (lcp - base_lcp) > cfg["lcp_delta_ms"]:
        findings.append(
            _finding(
                page_key,
                viewport,
                browser,
                "perf.lcp_regressed",
                "MAJOR",
                f"{page_key} 在 {viewport} 下首屏最大内容渲染变慢："
                f"{round(base_lcp)}ms → {round(lcp)}ms",
                {"metric": "lcp", "before": base_lcp, "after": lcp},
            )
        )

    tbt, base_tbt = metrics.get("tbt_ms"), base.tbt_ms
    if tbt is not None and base_tbt is not None and (tbt - base_tbt) > cfg["tbt_delta_ms"]:
        findings.append(
            _finding(
                page_key,
                viewport,
                browser,
                "perf.tbt_regressed",
                "MINOR",
                f"{page_key} 在 {viewport} 下主线程阻塞增加：{round(base_tbt)}ms → {round(tbt)}ms",
                {"metric": "tbt", "before": base_tbt, "after": tbt},
            )
        )

    transfer, base_transfer = metrics.get("transfer_bytes"), base.transfer_bytes
    if (
        transfer
        and base_transfer
        and transfer > base_transfer * cfg["transfer_ratio"]
        and (transfer - base_transfer) > cfg["transfer_delta_bytes"]
    ):
        findings.append(
            _finding(
                page_key,
                viewport,
                browser,
                "perf.transfer_regressed",
                "MINOR",
                f"{page_key} 在 {viewport} 下传输体积增加："
                f"{round(base_transfer / 1024)}KB → {round(transfer / 1024)}KB",
                {"metric": "transfer", "before": base_transfer, "after": transfer},
            )
        )
    return findings


def _finding(page_key, viewport, browser, rule, severity, title, detail):
    return {
        "dimension": "PERF",
        "rule_id": rule,
        "severity": severity,
        "target_key": f"perf:{page_key}@{viewport}|{browser}#{rule}",
        "title": title,
        "detail": {**detail, "page_key": page_key, "viewport": viewport, "browser": browser},
    }


def recent(project_id, page_key, limit=20):
    return db.session.scalars(
        db.select(PerfSample)
        .where(PerfSample.project_id == project_id, PerfSample.page_key == page_key)
        .order_by(PerfSample.id.desc())
        .limit(limit)
    ).all()


def count(project_id):
    return db.session.scalar(
        db.select(func.count()).select_from(PerfSample).where(PerfSample.project_id == project_id)
    )
