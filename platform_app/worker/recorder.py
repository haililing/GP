"""浏览器运行时异常与网络错误旁路采集器（worker/recorder.py）。

职责概述：
在每条用例执行的页面上非阻塞挂载 console、pageerror、requestfailed 与 HTTP 5xx 响应监听器，
自动过滤开发服务器（Vite HMR）及页面正常跳转中断（ERR_ABORTED）噪音，并在用例结束时按文本摘要去重折算为 RUNTIME 维度质量发现（findings）。
"""

import re
from urllib.parse import urlsplit

from platform_app.findings import digest_text

# 默认忽略的请求/消息来源：开发服务器与浏览器自身产生的噪音。
DEFAULT_IGNORE = (
    r"^wss?://",
    r"@vite",
    r"__vite",
    r"hot-update",
    r"sockjs",
    r"node_modules",
    r"favicon\.ico$",
    r"^chrome-extension://",
    r"^devtools://",
)


class Recorder:
    def __init__(self, page, config=None):
        self.page = page
        self.config = config or {}
        self.ignore = [*DEFAULT_IGNORE, *(self.config.get("ignore") or [])]
        self.console = {}
        self.page_errors = {}
        self.failed_requests = {}
        self.http_5xx = {}
        self.counts = {
            "requests": 0,
            "console_error": 0,
            "pageerror": 0,
            "request_failed": 0,
            "http_4xx": 0,
            "http_5xx": 0,
        }
        page.on("console", self._on_console)
        page.on("pageerror", self._on_pageerror)
        page.on("requestfailed", self._on_requestfailed)
        page.on("response", self._on_response)

    # ---------------------------------------------------------------- 过滤

    def _ignored(self, url):
        return any(re.search(rule, url) for rule in self.ignore)

    # ---------------------------------------------------------------- 事件

    def _on_console(self, message):
        try:
            if message.type != "error":
                return
            location = message.location or {}
            url = location.get("url") or ""
            if url and self._ignored(url):
                return
            text = message.text or ""
            if self._ignored_text(text):
                return
            self.counts["console_error"] += 1
            key = digest_text(text, 10)
            bucket = self.console.setdefault(
                key,
                {"text": text[:500], "count": 0, "url": _path(url), "line": location.get("lineNumber")},
            )
            bucket["count"] += 1
        except Exception:
            pass

    def _on_pageerror(self, error):
        try:
            text = getattr(error, "message", None) or str(error)
            self.counts["pageerror"] += 1
            key = digest_text(text, 10)
            bucket = self.page_errors.setdefault(key, {"text": text[:500], "count": 0})
            bucket["count"] += 1
        except Exception:
            pass

    # 请求没有完成与服务器返回错误状态码是两种情况，后者由响应回调观察。
    def _on_requestfailed(self, request):
        try:
            url = request.url
            if self._ignored(url):
                return
            failure = request.failure or ""
            if isinstance(failure, dict):
                failure = failure.get("errorText") or ""
            # 页面跳转时未完成的请求会被正常取消，那不是缺陷。
            if "ERR_ABORTED" in str(failure):
                return
            self.counts["request_failed"] += 1
            key = digest_text(f"{_path(url)}|{failure}", 10)
            bucket = self.failed_requests.setdefault(
                key,
                {"url": _path(url), "error": str(failure)[:200], "count": 0, "resource": request.resource_type},
            )
            bucket["count"] += 1
        except Exception:
            pass

    def _on_response(self, response):
        try:
            status = response.status
            self.counts["requests"] += 1
            if status < 400:
                return
            url = response.url
            if self._ignored(url):
                return
            if status >= 500:
                self.counts["http_5xx"] += 1
                key = digest_text(f"{_path(url)}|{status}", 10)
                bucket = self.http_5xx.setdefault(
                    key, {"url": _path(url), "status": status, "count": 0}
                )
                bucket["count"] += 1
            else:
                self.counts["http_4xx"] += 1
        except Exception:
            pass

    def _ignored_text(self, text):
        lowered = (text or "").lower()
        return any(
            marker in lowered
            for marker in (
                "[vite]",
                "[hmr]",
                "download the vue devtools",
                "failed to load resource: net::err_aborted",
            )
        )

    # ---------------------------------------------------------------- 折算

    # 把采集到的原始事件转为质量发现，便于与其他检查维度一起展示。
    def findings(self, page_path, max_items=None):
        """把采集结果折算成 RUNTIME 维度的发现。文本先归一化再进指纹。"""
        path = page_path or "/"
        limit = int(max_items or self.config.get("max_items") or 20)
        severity = {
            "console_error": "MINOR",
            "pageerror": "MAJOR",
            "http_5xx": "MAJOR",
            "request_failed": "MINOR",
            **(self.config.get("severity") or {}),
        }
        items = []
        for bucket in self.page_errors.values():
            items.append(
                {
                    "dimension": "RUNTIME",
                    "rule_id": "runtime.pageerror",
                    "severity": severity["pageerror"],
                    "target_key": f"{path}#{digest_text(bucket['text'], 10)}",
                    "title": f"未捕获的脚本异常：{bucket['text'][:120]}",
                    "detail": {"kind": "pageerror", "text": bucket["text"], "count": bucket["count"]},
                    "occurrences": bucket["count"],
                }
            )
        for bucket in self.console.values():
            items.append(
                {
                    "dimension": "RUNTIME",
                    "rule_id": "runtime.console_error",
                    "severity": severity["console_error"],
                    "target_key": f"{path}#{digest_text(bucket['text'], 10)}",
                    "title": f"控制台错误：{bucket['text'][:120]}",
                    "detail": {
                        "kind": "console",
                        "text": bucket["text"],
                        "count": bucket["count"],
                        "url": bucket["url"],
                        "line": bucket["line"],
                    },
                    "occurrences": bucket["count"],
                }
            )
        for bucket in self.http_5xx.values():
            items.append(
                {
                    "dimension": "RUNTIME",
                    "rule_id": "runtime.http_5xx",
                    "severity": severity["http_5xx"],
                    "target_key": f"{path}#{bucket['status']}#{bucket['url']}",
                    "title": f"服务端错误 {bucket['status']}：{bucket['url']}",
                    "detail": {"kind": "http", **bucket},
                    "occurrences": bucket["count"],
                }
            )
        for bucket in self.failed_requests.values():
            items.append(
                {
                    "dimension": "RUNTIME",
                    "rule_id": "runtime.request_failed",
                    "severity": severity["request_failed"],
                    "target_key": f"{path}#{digest_text(bucket['url'] + '|' + bucket['error'], 10)}",
                    "title": f"请求失败：{bucket['url']}（{bucket['error'][:60]}）",
                    "detail": {"kind": "request", **bucket},
                    "occurrences": bucket["count"],
                }
            )
        items.sort(key=lambda item: item["occurrences"], reverse=True)
        return items[:limit]

    def snapshot(self):
        return {
            "counts": dict(self.counts),
            "console": list(self.console.values()),
            "page_errors": list(self.page_errors.values()),
            "failed_requests": list(self.failed_requests.values()),
            "http_5xx": list(self.http_5xx.values()),
        }


def _path(url):
    try:
        parts = urlsplit(url)
        return parts.path or "/"
    except Exception:
        return "/"
