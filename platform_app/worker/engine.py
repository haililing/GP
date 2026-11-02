import json
import re
import time
from urllib.parse import urljoin, urlsplit

import regex
from playwright.sync_api import Error as PlaywrightError, TimeoutError as PlaywrightTimeout

from platform_app.contracts import KEYWORD_SCHEMAS, RULE_SCHEMA
from platform_app.validation import allowed_url, check_schema, origin


class Fault(Exception):
    def __init__(self, code, message, evidence=None, task_level=False, interrupted=False):
        self.code, self.message = code, message
        self.evidence = evidence or {}
        self.task_level, self.interrupted = task_level, interrupted
        super().__init__(message)


def normalized(value):
    return " ".join(value.split())


class Budget:
    def __init__(self, timeout_ms, task_deadline, guard):
        self.deadline = min(time.monotonic() + timeout_ms / 1000, task_deadline)
        self.task_deadline = task_deadline
        self.guard = guard

    def remaining(self):
        self.guard()
        left = self.deadline - time.monotonic()
        if left <= 0:
            if time.monotonic() >= self.task_deadline:
                raise Fault("TASK_TIMEOUT", "任务已超过总执行预算", task_level=True)
            raise Fault("STEP_TIMEOUT", "步骤总时间预算已耗尽")
        return max(1, int(left * 1000))

    def pause(self, ms=80):
        time.sleep(min(ms, self.remaining()) / 1000)


class Engine:
    def __init__(self, page, environment, guard, task_deadline, secret_resolver):
        self.page, self.env = page, environment
        self.guard, self.task_deadline, self.secret_resolver = guard, task_deadline, secret_resolver
        self.navigation_blocked = False
        self.evidence = {}
        page.context.route("**/*", self._route)
        # Request routing skips redirect hops. Inspect each Chromium navigation response.
        self.cdp = page.context.new_cdp_session(page)
        self.cdp.send(
            "Fetch.enable", {"patterns": [{"resourceType": "Document", "requestStage": "Response"}]}
        )
        self.cdp.on("Fetch.requestPaused", self._response)
        page.on("dialog", lambda dialog: dialog.dismiss())

    def _response(self, event):
        request_id = event["requestId"]
        try:
            for header in event.get("responseHeaders", []):
                if header["name"].lower() == "location":
                    target = urljoin(event["request"]["url"], header["value"])
                    if origin(target) not in self.env["allowed_origins"]:
                        self.navigation_blocked = True
                        self.cdp.send(
                            "Fetch.failRequest", {"requestId": request_id, "errorReason": "BlockedByClient"}
                        )
                        return
            self.cdp.send("Fetch.continueResponse", {"requestId": request_id})
        except Exception:
            self.navigation_blocked = True
            try:
                self.cdp.send(
                    "Fetch.failRequest", {"requestId": request_id, "errorReason": "BlockedByClient"}
                )
            except Exception:
                pass

    def _route(self, route):
        req = route.request
        try:
            if req.is_navigation_request() and origin(req.url) not in self.env["allowed_origins"]:
                self.navigation_blocked = True
                route.abort("blockedbyclient")
            else:
                route.continue_()
        except Exception:
            self.navigation_blocked = True
            route.abort("blockedbyclient")

    def locator(self, element):
        kind, value = element["locator_type"], element["locator_value"]
        if kind == "id":
            return self.page.locator("[id=" + json.dumps(value) + "]")
        if kind == "xpath":
            return self.page.locator("xpath=" + value)
        if kind == "text":
            return self.page.get_by_text(value, exact=True).filter(visible=True)
        if kind == "css":
            return self.page.locator("css=" + value)
        raise Fault("INVALID_SNAPSHOT", "不支持的定位类型")

    def unique(self, element, budget, visible=True):
        loc = self.locator(element)
        last_count = 0
        try:
            while True:
                budget.remaining()
                count = loc.count()
                last_count = count
                self.evidence["locator"] = {
                    "match_count": count,
                    "element_id": element["id"],
                    "name": element["name"],
                }
                if count > 1:
                    raise Fault("LOCATOR_NOT_UNIQUE", "定位匹配多个元素，拒绝任意选择", self.evidence)
                if count == 1 and (not visible or loc.is_visible()):
                    return loc
                budget.pause()
        except Fault as e:
            if e.code == "STEP_TIMEOUT":
                raise Fault(
                    "ELEMENT_NOT_FOUND" if last_count == 0 else "ELEMENT_NOT_VISIBLE",
                    "元素未在步骤预算内唯一出现并可见",
                    self.evidence,
                ) from None
            raise

    def probe(self, element, expected_path=None):
        """Observe only; the caller's deadline includes startup and preparation."""
        count, visible = 0, False
        try:
            loc = self.locator(element)
            while True:
                self.guard()
                if expected_path is not None and urlsplit(self.page.url).path != expected_path:
                    return {
                        "executed": False,
                        "success": False,
                        "match_count": None,
                        "visible": None,
                        "error_code": "PREPARATION_REQUIRED",
                        "message": "目标页面发生跳转，请配置登录或导航准备用例",
                    }
                if time.monotonic() >= self.task_deadline:
                    break
                count = loc.count()
                visible = loc.is_visible() if count == 1 else None if count > 1 else False
                # Playwright calls dispatch navigation events. Recheck after observing,
                # before accepting a match that may now belong to a redirected page.
                if expected_path is not None and urlsplit(self.page.url).path != expected_path:
                    continue
                if count > 1 or (count == 1 and visible):
                    break
                time.sleep(min(0.08, max(0, self.task_deadline - time.monotonic())))
            success = count == 1 and visible is True
            code = (
                None
                if success
                else "LOCATOR_NOT_UNIQUE"
                if count > 1
                else ("ELEMENT_NOT_FOUND" if count == 0 else "ELEMENT_NOT_VISIBLE")
            )
            return {
                "executed": True,
                "success": success,
                "match_count": count,
                "visible": visible,
                "error_code": code,
                "message": "目标唯一且可见；未执行操作"
                if success
                else "目标匹配多个节点"
                if count > 1
                else "目标在诊断预算内未出现"
                if count == 0
                else "目标唯一但在诊断预算内不可见",
            }
        except PlaywrightError:
            if self.page.is_closed() or not self.page.context.browser.is_connected():
                raise Fault(
                    "BROWSER_DISCONNECTED", "诊断浏览器异常关闭", task_level=True, interrupted=True
                ) from None
            raise Fault("BROWSER_ACTION_ERROR", "无法观察诊断目标", task_level=True) from None

    def state_sample(self, rule, budget):
        outcomes = []
        for cond in rule["conditions"]:
            budget.remaining()
            kind = cond["type"]
            actual, count = None, None
            if kind.startswith("url_"):
                actual = self.page.url[:4096]
                expected = cond["value"]
                if kind == "url_contains":
                    passed = expected in actual
                elif kind == "url_equals":
                    passed = actual == urljoin(self.env["base_url"], expected)
                else:
                    try:
                        passed = bool(regex.search(expected, actual, timeout=0.02))
                    except (regex.error, TimeoutError):
                        raise Fault("STATE_RULE_ERROR", "状态正则不合法或匹配超时") from None
                from platform_app.security import safe_url

                actual = safe_url(actual)
            else:
                el = cond["element"]
                loc = self.locator(el)
                count = loc.count()
                if count > 1:
                    raise Fault(
                        "LOCATOR_NOT_UNIQUE",
                        "状态规则定位匹配多个元素",
                        {"conditions": outcomes, "match_count": count, "element_id": el["id"]},
                    )
                if kind == "element_visible":
                    actual = count == 1 and loc.is_visible()
                    passed = actual
                elif kind == "element_hidden":
                    actual = count == 0 or not loc.is_visible()
                    passed = actual
                else:
                    actual = (
                        normalized(loc.text_content(timeout=min(300, budget.remaining())) or "")
                        if count == 1
                        else None
                    )
                    expected = normalized(cond["expected_text"])
                    passed = actual is not None and (
                        (expected in actual) if kind == "text_present" else (expected not in actual)
                    )
                    if el.get("sensitive"):
                        actual = "[REDACTED]"
            outcomes.append({"type": kind, "passed": passed, "actual": actual, "match_count": count})
        passed = (
            all(x["passed"] for x in outcomes)
            if rule["match"] == "all"
            else any(x["passed"] for x in outcomes)
        )
        return passed, {"match": rule["match"], "conditions": outcomes, "passed": passed}

    def check_state(self, state, budget, phase):
        if state is None:
            self.evidence[phase] = {"checked": False, "reason": "未引用状态"}
            return
        rule = state.get("rule")
        if (
            not isinstance(rule, dict)
            or set(rule) != {"match", "conditions"}
            or not isinstance(rule["conditions"], list)
        ):
            raise Fault("INVALID_SNAPSHOT", "快照状态规则非法")
        # Remove frozen element expansion only for schema validation, never for execution.
        check = {
            **rule,
            "conditions": [{k: v for k, v in cond.items() if k != "element"} for cond in rule["conditions"]],
        }
        try:
            check_schema(check, RULE_SCHEMA)
        except Exception:
            raise Fault("INVALID_SNAPSHOT", "快照状态规则非法") from None
        try:
            while True:
                passed, observation = self.state_sample(rule, budget)
                self.evidence[phase] = {
                    "checked": True,
                    "state_id": state["id"],
                    "rule": check,
                    **observation,
                }
                if passed:
                    return
                budget.pause()
        except Fault as e:
            if e.code == "STEP_TIMEOUT":
                raise Fault(
                    "PRECONDITION_FAILED" if phase == "precondition" else "POSTCONDITION_FAILED",
                    "页面状态未在步骤剩余预算内满足",
                    self.evidence,
                ) from None
            raise

    def open(self, step, budget):
        target = allowed_url(step["params"].get("path", "/"), self.env)
        self.page.goto(target, wait_until="domcontentloaded", timeout=budget.remaining())

    def click(self, step, budget):
        loc = self.unique(step["element"], budget)
        if not loc.is_enabled():
            raise Fault("ELEMENT_NOT_ACTIONABLE", "元素当前禁用，无法点击", self.evidence)
        loc.click(timeout=budget.remaining())

    def input(self, step, budget):
        loc = self.unique(step["element"], budget)
        value = step["params"]["value"]
        if isinstance(value, dict):
            value = self.secret_resolver(step["secret"]["id"])
        if not loc.is_enabled() or not loc.is_editable():
            raise Fault("ELEMENT_NOT_ACTIONABLE", "元素不可编辑", self.evidence)
        loc.fill(value, timeout=budget.remaining())

    def wait(self, step, budget):
        params = step["params"]
        kind = params["kind"]
        if kind == "fixed":
            duration = params["duration_ms"]
            if duration > budget.remaining():
                raise Fault("WAIT_TIMEOUT", "固定等待超过步骤剩余预算")
            deadline = time.monotonic() + duration / 1000
            while time.monotonic() < deadline:
                budget.pause(min(80, max(1, int((deadline - time.monotonic()) * 1000))))
        elif kind == "load_state":
            self.page.wait_for_load_state(params["state"], timeout=budget.remaining())
        else:
            self.assertion(
                {
                    **step,
                    "params": {
                        "kind": kind,
                        **({"expected": params["expected"]} if "expected" in params else {}),
                    },
                },
                budget,
                waiting=True,
            )

    def select(self, step, budget):
        loc = self.unique(step["element"], budget)
        params = step["params"]
        if not loc.is_enabled():
            raise Fault("ELEMENT_NOT_ACTIONABLE", "下拉控件已禁用")
        if step["element"]["control_type"] == "native_select":
            option = (
                loc.locator("option[value=" + json.dumps(params["option"]) + "]")
                if params["by"] == "value"
                else loc.get_by_role("option", name=params["option"], exact=True)
            )
            if option.count() != 1:
                raise Fault(
                    "OPTION_NOT_FOUND" if option.count() == 0 else "LOCATOR_NOT_UNIQUE",
                    "原生下拉选项不存在或不唯一",
                )
            selected = loc.select_option(**{params["by"]: params["option"]}, timeout=budget.remaining())
            if len(selected) != 1 or loc.input_value(timeout=budget.remaining()) != selected[0]:
                raise Fault("SELECT_FAILED", "下拉选中结果与期望不符")
            self.evidence["selection"] = {
                "by": params["by"],
                "expected": params["option"],
                "actual": selected[0],
            }
        elif step["element"]["control_type"] == "element_select" and params["by"] == "label":
            combo = (
                loc
                if loc.get_attribute("role", timeout=budget.remaining()) == "combobox"
                else loc.locator("input[role=combobox]")
            )
            if combo.count() != 1:
                raise Fault("UNSUPPORTED_CONTROL", "Element Plus 控件必须提供唯一 combobox")
            wrapper = combo.locator(
                "xpath=ancestor::*[contains(concat(' ', normalize-space(@class), ' '), ' el-select__wrapper ')][1]"
            )
            if wrapper.count() != 1:
                raise Fault("UNSUPPORTED_CONTROL", "Element Plus 控件没有唯一可操作外框")
            wrapper.click(timeout=budget.remaining())
            panel_id = combo.get_attribute("aria-controls", timeout=budget.remaining())
            if not panel_id:
                raise Fault("UNSUPPORTED_CONTROL", "控件没有可识别的当前面板关联")
            panel = self.page.locator("[id=" + json.dumps(panel_id) + "]")
            option = (
                panel.locator(".el-select-dropdown__item")
                .filter(has_text=re.compile(r"^\s*" + re.escape(params["option"]) + r"\s*$"))
                .filter(visible=True)
            )
            while option.count() == 0:
                budget.pause()
            if option.count() > 1:
                raise Fault("LOCATOR_NOT_UNIQUE", "当前下拉面板内选项不唯一")
            option.click(timeout=budget.remaining())
            root = combo.locator(
                "xpath=ancestor::*[contains(concat(' ', normalize-space(@class), ' '), ' el-select ')][1]"
            )
            selected = root.locator(".el-select__selected-item:not(.is-placeholder)")
            while True:
                budget.remaining()
                texts = [normalized(x) for x in selected.all_text_contents()]
                if normalized(params["option"]) in texts:
                    self.evidence["selection"] = {
                        "by": "label",
                        "expected": params["option"],
                        "actual": params["option"],
                        "panel_id": panel_id,
                    }
                    break
                budget.pause()
        else:
            raise Fault("UNSUPPORTED_CONTROL", "未适配的下拉控件或选择模式")

    def assertion(self, step, budget, waiting=False):
        params, element = step["params"], step.get("element")
        kind = params["kind"]
        try:
            while True:
                budget.remaining()
                actual, count = None, None
                if kind == "url_contains":
                    actual = self.page.url
                    passed = params["expected"] in actual
                    from platform_app.security import safe_url

                    actual = safe_url(actual)
                else:
                    loc = self.locator(element)
                    count = loc.count()
                    if count > 1:
                        raise Fault("LOCATOR_NOT_UNIQUE", "断言或等待目标匹配多个元素")
                    if kind in {"visible", "hidden"}:
                        visible = count == 1 and loc.is_visible()
                        passed = visible if kind == "visible" else count == 0 or not visible
                        actual = {"visible": visible, "match_count": count}
                    elif count == 1:
                        actual = (
                            loc.input_value(timeout=min(300, budget.remaining()))
                            if kind == "value_equals"
                            else normalized(loc.text_content(timeout=min(300, budget.remaining())) or "")
                        )
                        expected = (
                            params["expected"] if kind == "value_equals" else normalized(params["expected"])
                        )
                        passed = expected in actual if kind == "text_contains" else actual == expected
                    else:
                        passed = False
                    if element.get("sensitive"):
                        actual = "[REDACTED]"
                self.evidence["wait" if waiting else "assertion"] = {
                    "kind": kind,
                    "expected": params.get("expected"),
                    "actual": actual,
                    "passed": passed,
                    "match_count": count,
                }
                if passed:
                    return
                budget.pause()
        except Fault as e:
            if e.code == "STEP_TIMEOUT":
                raise Fault(
                    "WAIT_TIMEOUT" if waiting else "ASSERTION_FAILED",
                    "条件未在步骤剩余预算内满足",
                    self.evidence,
                ) from None
            raise

    EXECUTORS = {
        "OPEN": open,
        "CLICK": click,
        "INPUT": input,
        "WAIT": wait,
        "SELECT": select,
        "ASSERT": assertion,
    }

    def execute(self, step, default_timeout):
        self.evidence = {}
        if step.get("keyword_version") != 1:
            raise Fault("UNSUPPORTED_SNAPSHOT_VERSION", "不支持该关键字执行版本", task_level=True)
        try:
            check_schema(step["params"], KEYWORD_SCHEMAS[step["keyword_code"]])
        except Exception:
            raise Fault("INVALID_SNAPSHOT", "步骤快照参数不符合执行 Schema", task_level=True) from None
        budget = Budget(step.get("timeout_ms") or default_timeout, self.task_deadline, self.guard)
        try:
            self.check_state(step.get("precondition"), budget, "precondition")
            self.EXECUTORS[step["keyword_code"]](self, step, budget)
            if self.navigation_blocked or origin(self.page.url) not in self.env["allowed_origins"]:
                raise Fault("ORIGIN_NOT_ALLOWED", "导航超出允许来源，已阻止")
            self.check_state(step.get("expected_state"), budget, "postcondition")
            return self.evidence
        except PlaywrightTimeout:
            if self.navigation_blocked:
                raise Fault("ORIGIN_NOT_ALLOWED", "导航超出允许来源，已阻止", self.evidence) from None
            raise Fault("ACTION_TIMEOUT", "浏览器操作未在步骤剩余预算内完成", self.evidence) from None
        except PlaywrightError:
            if self.page.is_closed() or not self.page.context.browser.is_connected():
                raise Fault(
                    "BROWSER_DISCONNECTED",
                    "执行浏览器异常关闭",
                    self.evidence,
                    task_level=True,
                    interrupted=True,
                ) from None
            if self.navigation_blocked:
                raise Fault("ORIGIN_NOT_ALLOWED", "导航超出允许来源，已阻止", self.evidence) from None
            raise Fault("BROWSER_ACTION_ERROR", "浏览器无法完成当前操作", self.evidence) from None
