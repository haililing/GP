"""页面几何排版与视口布局异常检测模块（layout.py）。

职责概述：
在浏览器端执行几何测量脚本，检测当前视口下的横向滚动溢出（overflow_x）、交互控件遮挡（overlap）、点击热区过小、文本截断、字号过小及大面积固定浮层问题，输出 LAYOUT 维度质量发现。
"""

import hashlib

SCRIPT = r"""
() => {
  const vw = window.innerWidth, vh = window.innerHeight;
  const out = { viewport: [vw, vh], scroll_width: document.documentElement.scrollWidth,
                overflow: [], overlap: [], touch: [], truncated: [], small: [], fixed: [] };

  const visible = (el) => {
    const rect = el.getBoundingClientRect();
    if (rect.width < 1 || rect.height < 1) return false;
    const style = getComputedStyle(el);
    return style.visibility !== "hidden" && style.display !== "none" && Number(style.opacity || 1) > 0.05;
  };

  const path = (el) => {
    const testid = el.getAttribute && el.getAttribute("data-testid");
    if (testid) return `[data-testid="${testid}"]`;
    if (el.id) return `#${el.id}`;
    const parts = [];
    let node = el;
    for (let depth = 0; depth < 4 && node && node.nodeType === 1; depth++) {
      let part = node.tagName.toLowerCase();
      const cls = (node.className && typeof node.className === "string")
        ? node.className.trim().split(/\s+/).filter(Boolean).slice(0, 2) : [];
      if (cls.length) part += "." + cls.join(".");
      const parent = node.parentElement;
      if (parent) {
        const same = Array.from(parent.children).filter((c) => c.tagName === node.tagName);
        if (same.length > 1) part += `:nth-of-type(${same.indexOf(node) + 1})`;
      }
      parts.unshift(part);
      if (node.id) break;
      node = parent;
    }
    return parts.join(" > ");
  };

  const rectOf = (el) => {
    const r = el.getBoundingClientRect();
    return [Math.round(r.left), Math.round(r.top), Math.round(r.width), Math.round(r.height)];
  };

  const all = Array.from(document.querySelectorAll("body *")).slice(0, 3000);
  for (const el of all) {
    if (!visible(el)) continue;
    const rect = el.getBoundingClientRect();
    if (rect.right > vw + 1 || rect.left < -1) {
      out.overflow.push({ selector: path(el), rect: rectOf(el), text: (el.textContent || "").trim().slice(0, 40) });
      if (out.overflow.length >= 8) break;
    }
  }

  const interactive = Array.from(document.querySelectorAll("button, a, input, select, textarea, [role=button]"))
    .filter(visible).slice(0, 200);

  for (const el of interactive) {
    const rect = el.getBoundingClientRect();
    if (rect.width < 44 || rect.height < 44) {
      out.touch.push({ selector: path(el), rect: rectOf(el) });
    }
    if (rect.left >= 0 && rect.top >= 0 && rect.right <= vw && rect.bottom <= vh) {
      const cx = rect.left + rect.width / 2, cy = rect.top + rect.height / 2;
      const top = document.elementFromPoint(cx, cy);
      if (top && top !== el && !el.contains(top) && !top.contains(el)) {
        out.overlap.push({ selector: path(el), rect: rectOf(el),
                           covered_by: path(top) });
      }
    }
  }

  for (const el of Array.from(document.querySelectorAll("td, span, div, p, h1, h2, h3, h4, label")).slice(0, 1500)) {
    if (!visible(el)) continue;
    const style = getComputedStyle(el);
    const size = parseFloat(style.fontSize || "0");
    if (size > 0 && size < 12 && (el.textContent || "").trim()) {
      out.small.push({ selector: path(el), font: size });
    }
    if (style.overflow === "hidden" || style.textOverflow === "ellipsis") {
      if (el.scrollWidth > el.clientWidth + 1 && el.clientWidth > 0) {
        out.truncated.push({ selector: path(el), width: el.clientWidth, need: el.scrollWidth });
      }
    }
  }

  for (const el of Array.from(document.querySelectorAll("body *")).slice(0, 800)) {
    if (!visible(el)) continue;
    const style = getComputedStyle(el);
    if (style.position !== "fixed" && style.position !== "sticky") continue;
    const r = el.getBoundingClientRect();
    if (r.width * r.height > vw * vh * 0.2) {
      out.fixed.push({ selector: path(el), rect: rectOf(el) });
    }
  }
  return out;
}
"""

DEFAULTS = {
    "enabled": True,
    "touch_target": 44,
    "min_font": 12,
    "max_items": 8,
    "overlap": True,
    "truncated": True,
    "font_size": True,
    "fixed_overlay": True,
    "settle_ms": 250,
}


def config(inspector_cfg):
    merged = dict(DEFAULTS)
    merged.update({k: v for k, v in ((inspector_cfg or {}).get("layout") or {}).items() if k in DEFAULTS})
    return merged


def sample(items, limit):
    """只留前 N 条：报告要能看，不是要收藏。"""
    return items[:limit]


# 将一次页面测量整理成质量发现，保留样例方便定位具体元素。
def audit(page, page_key, viewport, cfg, max_items=None):
    """跑一次页面内审计，返回 finding 列表（可能为空）。"""
    from .settle import wait_for_stable

    limit = int(max_items or cfg.get("max_items") or 8)
    try:
        wait_for_stable(page, int(cfg.get("settle_ms") or 250))
        raw = page.evaluate(SCRIPT)
    except Exception:
        return []
    if not isinstance(raw, dict):
        return []

    findings = []
    overflow = raw.get("overflow") or []
    if overflow:
        findings.append(
            _finding(
                page_key,
                viewport,
                "layout.overflow_x",
                "MAJOR",
                f"{page_key} 在 {viewport} 下有元素横向超出视口边界",
                {
                    "page_key": page_key,
                    "viewport": viewport,
                    "scroll_width": raw.get("scroll_width"),
                    "viewport_width": (raw.get("viewport") or [None])[0],
                    "count": len(overflow),
                    "samples": sample(overflow, limit),
                },
            )
        )

    checks = [
        ("touch", "layout.touch_target", "交互元素小于触控目标", cfg.get("touch_target", 44)),
        ("overlap", "layout.overlap", "交互元素被遮挡", None),
        ("truncated", "layout.text_truncated", "文本被截断", None),
        ("small", "layout.font_too_small", "字号过小", cfg.get("min_font", 12)),
        ("fixed", "layout.fixed_overlay", "固定层遮挡超过视口两成", None),
    ]
    for key, rule, title, threshold in checks:
        items = raw.get(key) or []
        if not items:
            continue
        detail = {
            "page_key": page_key,
            "viewport": viewport,
            "count": len(items),
            "samples": sample(items, limit),
        }
        if threshold is not None:
            detail["threshold"] = threshold
        findings.append(
            _finding(
                page_key,
                viewport,
                rule,
                "MINOR",
                f"{page_key} 在 {viewport} 下{title}（{len(items)} 处）",
                detail,
            )
        )
    return findings


# 页面、视口和规则共同描述问题发生的位置，同一页面在不同宽度下可能结果不同。
def _finding(page_key, viewport, rule, severity, title, detail):
    return {
        "dimension": "LAYOUT",
        "rule_id": rule,
        "severity": severity,
        "target_key": f"layout:{page_key}@{viewport}#{rule}",
        "title": title,
        "detail": detail,
    }


def digest(text):
    return hashlib.sha1(str(text).encode("utf-8")).hexdigest()[:8]
