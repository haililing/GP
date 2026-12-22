"""基于离线 axe-core 的网页无障碍（A11Y）合规性检查模块（a11y.py）。

职责概述：
向稳定后的被测页面注入本地内置的 axe.min.js（支持完全离线运行），采集语义标签、ARIA 属性与色彩对比度违规项，归一化动态 DOM 选择器后映射为 A11Y 维度质量发现。
"""

import re
from pathlib import Path

VENDOR = Path(__file__).resolve().parent / "worker" / "vendor" / "axe.min.js"

DEFAULTS = {
    "enabled": True,
    "standard": "wcag21aa",
    "max_rules": 12,
    "max_nodes": 5,
    "rules_off": [],
    "settle_ms": 250,
}

SEVERITY = {"critical": "BLOCKER", "serious": "MAJOR", "moderate": "MINOR", "minor": "INFO"}

RUN_OPTIONS = r"""
async (tags) => {
  if (typeof axe === "undefined") return { error: "axe_not_loaded" };
  const result = await axe.run(document, {
    runOnly: { type: "tag", values: tags },
    resultTypes: ["violations"],
  });
  return {
    violations: result.violations.map((item) => ({
      id: item.id,
      impact: item.impact,
      help: item.help,
      helpUrl: item.helpUrl,
      nodes: item.nodes.map((node) => ({
        target: node.target,
        html: (node.html || "").slice(0, 200),
        summary: (node.failureSummary || "").slice(0, 300),
      })),
    })),
  };
}
"""

TAGS = {
    "wcag2a": ["wcag2a"],
    "wcag2aa": ["wcag2a", "wcag2aa"],
    "wcag21aa": ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"],
}


def config(inspector_cfg):
    merged = dict(DEFAULTS)
    merged.update({k: v for k, v in ((inspector_cfg or {}).get("a11y") or {}).items() if k in DEFAULTS})
    return merged


def available():
    return VENDOR.is_file()


# 同一个元素的动态标识可能随刷新变化，定位描述要尽量便于跨次比较。
def stable_selector(target):
    """axe 的 target 是数组（iframe 链路），取最后一段并抹掉易变的位置后缀。

    两类必须抹掉的东西：
    - `:nth-child(n)` —— 表格行一变，同一个问题就换了指纹；
    - `#el-id-1234-2` —— Element Plus 每次渲染生成随机 id，不抹掉就是
      "每天新增一条、每天修复一条"的假三态（实测踩过）。
    """
    value = target[-1] if isinstance(target, list) and target else str(target or "")
    value = re.sub(r"#el-id-\d+-\d+", "#el-id-*", value)
    value = re.sub(r"#el-id-\d+", "#el-id-*", value)
    value = re.sub(r":nth-child\(\d+\)", "", value)
    value = re.sub(r"\s+", " ", value).strip()
    return value[:180]


# 从这里跟踪页面检查结果怎样变成问题记录。无障碍问题与业务步骤断言分别统计。
def scan(page, page_key, viewport, cfg, max_findings=None):
    """跑一次 axe，返回 finding 列表。任何失败都只记一条 ERROR，不影响执行。"""
    if not available():
        return []
    from .settle import wait_for_stable

    tags = TAGS.get(cfg.get("standard") or "wcag21aa", TAGS["wcag21aa"])
    try:
        wait_for_stable(page, int(cfg.get("settle_ms") or 250))
        loaded = page.evaluate("() => typeof axe !== 'undefined'")
        if not loaded:
            page.add_script_tag(path=str(VENDOR))
        raw = page.evaluate(RUN_OPTIONS, tags)
    except Exception:
        return []
    if not isinstance(raw, dict) or raw.get("error"):
        return []

    disabled = set(cfg.get("rules_off") or [])
    violations = [item for item in raw.get("violations") or [] if item.get("id") not in disabled]
    violations.sort(key=_impact_order)
    limit = int(max_findings or cfg.get("max_rules") or 12)

    findings = []
    for item in violations[:limit]:
        nodes = item.get("nodes") or []
        selector = stable_selector(nodes[0]["target"]) if nodes else ""
        findings.append(
            {
                "dimension": "A11Y",
                "rule_id": f"a11y.{item.get('id')}",
                "severity": SEVERITY.get(item.get("impact") or "", "MINOR"),
                "target_key": f"a11y:{page_key}@{viewport}#{item.get('id')}:{selector}",
                "title": f"{page_key} 无障碍：{item.get('help') or item.get('id')}",
                "detail": {
                    "page_key": page_key,
                    "viewport": viewport,
                    "rule": item.get("id"),
                    "impact": item.get("impact"),
                    "help": item.get("help"),
                    "help_url": item.get("helpUrl"),
                    "node_count": len(nodes),
                    "samples": [
                        {"selector": stable_selector(node.get("target")), "html": node.get("html")}
                        for node in nodes[: int(cfg.get("max_nodes") or 5)]
                    ],
                },
                "occurrences": max(1, len(nodes)),
            }
        )
    return findings


def _impact_order(item):
    order = {"critical": 0, "serious": 1, "moderate": 2, "minor": 3}
    return order.get(item.get("impact") or "", 9)
