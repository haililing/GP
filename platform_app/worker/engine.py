"""关键字驱动浏览器执行引擎（worker/engine.py）。

职责概述：
1. 维护单条用例运行期的浏览器上下文：支持多角色独立浏览器会话（_sessions 隔离登录 Cookie）、iframe 文档作用域（frame）、弹窗/抽屉/表格行容器作用域链（scope_chain）、运行期变量表（variables）与当前租用环境数据库绑定（env_binding）。
2. 提供主备定位器链解析与步骤预算内唯一可见等待（candidates / find / unique），拒绝多匹配歧义点击。
3. 通过关键字分发表（EXECUTORS）统一调度 20 个内置关键字（页面导航、角色登录、表单交互、条件等待、UI 与表格同行断言、变量提取、同源接口请求及只读数据库核验），在 execute() 中串联前后置页面状态校验、来源白名单守卫与异常码翻译，逐步输出结构化执行证据（evidence）。
"""

import json
import re
import time
from collections import deque
from pathlib import Path
from urllib.parse import urljoin, urlsplit

import regex
from playwright.sync_api import Error as PlaywrightError, TimeoutError as PlaywrightTimeout

from platform_app import datasource
from platform_app.errors import AppError
from platform_app.env_service import env_marker
from platform_app.contracts import KEYWORD_SCHEMAS, RULE_SCHEMA
from platform_app.validation import PLACEHOLDER, allowed_url, check_schema, origin

from .adapters import LocatorAdapter


# region 执行异常、文本规范化与超时预算
class Fault(Exception):
    """步骤或任务级执行异常封装。

    携带结构化错误码（code）、中文诊断说明（message）、失败现场证据（evidence）及控制标志：
    - task_level=True：任务级致命异常（如浏览器断开、任务超时或取消），通知 runtime 终止后续用例；
    - interrupted=True：外部停止或所有权丢失导致的执行中断，与被测系统业务缺陷区分；
    - skip=True：环境前置样本缺失（如 PICK_DATA 未命中候选数据），本步与当前用例记为 SKIPPED 而非 FAIL。
    """

    def __init__(
        self,
        code,
        message,
        evidence=None,
        task_level=False,
        interrupted=False,
        skip=False,
    ):
        self.code, self.message = code, message
        self.evidence = evidence or {}
        self.task_level, self.interrupted, self.skip = task_level, interrupted, skip
        # 把 message 也交给基类 Exception：这样 print(e) / 日志里的 traceback 末行
        # 是能读懂的中文原因，而不是一句空的 "Fault"。str(e) 因此等于 message。
        super().__init__(message)


def normalized(value):
    """把页面文本压成「单个空格分隔」的形式，再拿去比较。

    为什么需要它：
      页面上的文本经常带换行、制表符、连续空格和前后空白。Element Plus 的表格单元格、
      带 <br> 的描述、被 CSS 折行的长标题，肉眼看起来一模一样，字符串却不相等。
      断言前两边都先过这一层，才是在比「内容」而不是在比「排版」。

    它只处理空白，不做大小写折叠，也不去掉标点：
      大小写是否忽略、数字怎么比，由具体断言类型（text_equals / number_equals …）决定，
      不能在这里一刀切——那样「ABC」和「abc」就永远分不开了。

    参数 value: str   一般是 locator.text_content() 的返回值，允许为空串
    返回       str    空白已折叠的文本；value 为空时返回 ""
    """
    return " ".join(value.split())


# ── 模块级正则（编译一次，全模块复用）─────────────────────────────────────────
#
# 从一段文本里抓「第一个数字」。允许的写法：
#     1234          纯整数
#     1,234.56      千分位 + 小数（金额的常见显示方式）
#     -3            负数（差额、扣减）
#     ¥80 / 18 元   前后带货币符号或单位（正则只抓数字部分）
# 抓不到就返回 None，绝不用 0 兜底：0 是一个合法数值，
# 「页面上没有数字」和「页面上写着 0」在断言里必须是两种结果。
NUMBER_PATTERN = regex.compile(r"-?\d[\d,]*(?:\.\d+)?")

# 运行变量有两种引用格式。substitute 递归处理参数中的 ${NAME}，_expand 处理专用表达式中的 $NAME。
# RUNTIME_REF 跳过双美元符号，_expand 在变量替换结束后再还原字面量。
RUNTIME_REF = re.compile(r"(?<!\$)\$([A-Za-z_][A-Za-z0-9_]*)")


def to_number(text):
    """从页面文本里取出第一个数字，兼容 1,234.56 / ¥80 / 18 元 / -3 这类写法。

    取不到数字返回 None —— 断言层据此判失败，而不是把 0 当成合法值。

    参数 text: str|None   页面文本（可能带货币符号、单位、千分位）
    返回       float|None 第一个数字；没有数字或格式异常时 None
    """
    if not text:
        return None
    matched = NUMBER_PATTERN.search(text)
    if not matched:
        return None
    try:
        # 千分位逗号在转 float 前必须去掉，否则 float("1,234.56") 会抛 ValueError
        return float(matched.group(0).replace(",", ""))
    except ValueError:
        return None


class Budget:
    """单步执行时间预算控制器。

    基于单调时钟（time.monotonic）同时约束「单步超时（timeout_ms）」与「整任务截止时刻（task_deadline）」，
    并在每次计算剩余时间（remaining）与轮询等待（pause）前回调 guard() 及时响应任务取消或进程停止信号。
    """

    def __init__(self, timeout_ms, task_deadline, guard):
        # 截止时刻用绝对时间存下来，而不是存一个「毫秒数倒计时」：
        # 倒计时需要在每次使用时做减法，一旦某处漏减或重复减，预算就悄悄跑偏。
        self.deadline = min(time.monotonic() + timeout_ms / 1000, task_deadline)
        self.task_deadline = task_deadline
        self.guard = guard

    def remaining(self):
        """返回本步骤还剩多少毫秒；已经超时就抛 Fault。返回值至少 1 毫秒。

        调用者约定：把返回值直接交给 Playwright 的 timeout=，或者用它决定轮询多久。

        三种情况：
          1) 已经超时，且当前时刻 >= 任务截止 → TASK_TIMEOUT（task_level=True）
             这是任务级错误：runtime 见到它就不再做后续用例，因为它意味着
             「整个任务的时间已经用完了」，继续跑只会把后面的用例全部拖成超时。
          2) 已经超时，但任务还没到点 → STEP_TIMEOUT
             只影响这一步。上层会跳过当前用例剩下的步骤，但其它用例照常跑。
          3) 没超时 → 剩余毫秒数。
        """
        # 先做外部检查：被取消/被停止时这里就会抛 Fault，不会让等待继续跑下去
        self.guard()
        left = self.deadline - time.monotonic()
        if left <= 0:
            if time.monotonic() >= self.task_deadline:
                raise Fault("TASK_TIMEOUT", "任务已超过总执行预算", task_level=True)
            raise Fault("STEP_TIMEOUT", "步骤总时间预算已耗尽")
        # 至少返回 1 毫秒，永不返回 0：
        # Playwright 的 timeout=0 表示「不限时」，传 0 等于让浏览器无限等，
        # 正好是我们最不想要的结果。宁可让它立刻试一次、失败、再由上层判定。
        return max(1, int(left * 1000))

    def pause(self, ms=80):
        """轮询间隔：睡一小会儿再看一次，但绝不睡过本步骤的截止时刻。

        为什么要 min(ms, remaining())：
          剩余预算只有 10ms 时，还睡 80ms 就越界了——醒来之后 remaining() 直接抛超时，
          相当于「多花了 70ms 才报超时」，任务级预算就是这样被一点点磨光的。
        为什么可以睡：轮询（查一次 → 没满足 → 睡 → 再查）比紧密循环更友好，
          既不给浏览器 CPU 压力，也不至于一天查上万次把日志刷爆。
        醒来之后不需要在这里判断超时——下一次 remaining() 会做这件事。
        """
        time.sleep(min(ms, self.remaining()) / 1000)
# endregion


class Engine:
    """单条用例运行期的关键字驱动浏览器执行器。

    一个 Engine 实例绑定一次用例运行，内部隔离管理多角色浏览器会话（_sessions）、iframe 与容器作用域链（frame / scope_chain）、
    运行期提取变量（variables）及租用环境业务库映射（env_binding），对每条步骤快照产出结构化现场证据（evidence）。
    """

    # region 浏览器会话与多角色登录状态
    def __init__(
        self,
        page,
        environment,
        guard,
        task_deadline,
        secret_resolver,
        locator_adapter=None,
        variables=None,
        upload_root=None,
        env_binding=None,
    ):
        """初始化执行器上下文并注册 default 浏览器会话与导航安全拦截器。"""
        # 任务环境、取消检查与凭据解析由运行器注入。
        self.env = environment
        self.guard, self.task_deadline, self.secret_resolver = guard, task_deadline, secret_resolver
        self.fixed_adapter = locator_adapter
        self.upload_root = Path(upload_root).resolve() if upload_root else None
        # 当前租用环境 → 业务库绑定（env_service.binding）。None 表示这条任务没有租到任何环境：
        # 那时任何一条库步骤都必须明确失败，而不是悄悄连回项目 profile 里冻结的库。
        self.env_binding = dict(env_binding) if env_binding else None

        # 主文档使用 Page，进入 iframe 后改用 Frame，后续动作从当前文档开始定位。
        self.frame = None
        # 弹窗、抽屉和表格行可逐层缩小搜索范围。SCOPE main 清空容器限制，仍保留当前文档。
        self.scope_chain = []

        # 变量表属于当前用例，包含执行实例的初值和后续步骤提取的值。
        self.variables = dict(variables or {})
        # 环境变量在取得租约后才有确定值。SQL 使用命名参数绑定，断言表达式通过 _expand 读取 $ENV_DB 等变量。
        if self.env_binding:
            env_code = self.env_binding.get("env_code")
            if env_code:
                self.variables["ENV_CODE"] = env_code
                # marker 与 restore.py 写入 asset_env_probe 的值必须逐字一致（大小写敏感）：
                # 恢复端写 AREDESIGN-ENV_B，断言端就必须拿同一个字符串去比。
                self.variables["ENV_MARKER"] = env_marker(env_code)
            if self.env_binding.get("db_name"):
                self.variables["ENV_DB"] = self.env_binding["db_name"]

        # 单步证据和网络观测数据的生命周期不同，进入下一步时只重置单步证据。
        # 导航是否被来源检查拦下过。被拦下时，浏览器会报一个笼统的「操作失败」，
        # 靠这个标志把它翻译成更准确的 ORIGIN_NOT_ALLOWED（见 execute 的 except）。
        self.navigation_blocked = False
        # 本次步骤的证据。execute() 每步开头清空，成功后作为返回值，失败时随 Fault 上抛。
        self.evidence = {}

        # 登录状态按会话隔离，同一用例内的不同角色可以交替操作。
        # 会话表。一条用例里可以有多个 browser context，各持一份登录态——
        # "学生提交、负责人审批"这种链路靠它在一个用例内完成，不必拆成两条。
        self._sessions = {}
        self._responses = {}      # 会话名 → 响应缓冲 deque（按会话隔离，见 responses 属性）
        self._roles = {}          # 会话名 → 当前登录角色
        self._cdp = []            # CDP 会话句柄列表，关闭时要一起释放
        self.active_session = "default"
        # 注册默认会话：挂上路由（检查来源）、响应监听、对话框自动取消。
        # 注意 _register 只做「监听」，不导航——页面现在是什么状态就是什么状态。
        self._register("default", page)


    @property
    def page(self):
        """返回当前活跃会话（active_session）绑定的 Playwright Page 实例。"""
        return self._sessions.get(self.active_session) or next(iter(self._sessions.values()))

    @property
    def responses(self):
        """响应缓冲按会话分开：A 的请求不该出现在 B 的断言里。

        等网络的典型用法是"点一下 → 等那个请求"，等 WAIT_NETWORK 执行时响应往往
        已经回来了。不留缓冲就只能靠时序碰运气。
        """
        return self._buffer(self.active_session)

    @property
    def current_role(self):
        """当前登录身份，按会话记。跨角色链路靠它判断"要不要换人"。"""
        return self._roles.get(self.active_session)

    @current_role.setter
    def current_role(self, value):
        """赋值 self.current_role 时进入这里，只更新当前会话的角色。"""
        self._roles[self.active_session] = value

    def _buffer(self, name):
        """按会话名取得最近响应的队列，第一次访问时才创建。"""
        # 双端队列只保留最近 200 条响应。按会话分开，避免把另一个用户的响应当成本人的。
        if name not in self._responses:
            self._responses[name] = deque(maxlen=200)
        return self._responses[name]

    def _register(self, name, page):
        """按浏览器检查导航，监听响应和对话框。"""
        browser = getattr(page.context, "browser", None)
        firefox = getattr(getattr(browser, "browser_type", None), "name", None) == "firefox"
        page.context.route("**/*", self._firefox_route if firefox else self._route)
        if not firefox:
            # Chromium 用开发者协议（CDP）检查文档响应，防止跳转链绕过首次地址检查。
            cdp = page.context.new_cdp_session(page)
            cdp.send(
                "Fetch.enable", {"patterns": [{"resourceType": "Document", "requestStage": "Response"}]}
            )
            cdp.on("Fetch.requestPaused", lambda event, session=cdp: self._response(event, session))
            self._cdp.append(cdp)
        # 浏览器原生确认框由 dialog 事件处理。网页里的弹窗仍是 DOM 元素，要用 SCOPE 查找。
        page.on("dialog", lambda dialog: dialog.dismiss())
        # session=name 在注册时保存会话名。即使响应晚到，也能写回发起请求的会话。
        page.on("response", lambda response, session=name: self._collect_response(session, response))
        self._sessions[name] = page

    def open_session(self, name, viewport=None):
        """为一条用例再开一个浏览器上下文。

        上下文之间 cookie 不共享 = 不同的人；它比"清 cookie 换身份"更接近真实并发场景，
        也是抢占类测试唯一站得住的做法。
        """
        if name in self._sessions:
            return
        browser = self.page.context.browser
        if browser is None or not browser.is_connected():
            raise Fault("BROWSER_DISCONNECTED", "浏览器已断开，无法开启新会话", task_level=True)
        # 新建 Context，相当于打开一个独立的浏览器用户空间，登录 Cookie 彼此隔离。
        context = browser.new_context(
            viewport=viewport or self.page.viewport_size or {"width": 1440, "height": 900},
            accept_downloads=False,
        )
        context.set_default_timeout(10000)
        self._register(name, context.new_page())

    def switch_session(self, name):
        """切换后，self.page、responses 和 current_role 都会指向相应会话。"""
        if name not in self._sessions:
            raise Fault(
                "SESSION_UNKNOWN",
                f"会话 {name} 尚未创建（步骤顺序里第一次出现时才会建）",
                task_level=True,
            )
        if name != self.active_session:
            self.active_session = name
            # 换了页面，上一页的 iframe 作用域作废
            self.frame = None

    def close_sessions(self):
        """关闭本条用例开过的全部上下文。default 也在内——由 engine 统一收尾。"""
        for page in list(self._sessions.values()):
            try:
                page.context.close()
            except Exception:
                pass
        self._sessions.clear()
        self._responses.clear()
        self._cdp.clear()
    # endregion

    # region 网络响应、访问范围与变量替换
    def _collect_response(self, session, response):
        """响应到达时登记摘要，供网络等待或响应断言查找，暂不读取正文。"""
        try:
            self._buffer(session).append(
                {
                    "url": response.url,
                    "status": response.status,
                    "method": response.request.method,
                    "at": time.monotonic(),
                    # 存对象而不是当场读 body：事件回调里做 I/O 会把执行拖慢甚至重入。
                    # body 在 ASSERT_RESPONSE 需要时才读，读不到就报明确的错误码。
                    "response": response,
                }
            )
        except Exception:
            pass

    @property
    def scope(self):
        """元素查找的根。主文档返回 page，进了 iframe 返回 frame。"""
        return self.frame or self.page

    def _adapter(self):
        """优先使用调用方传入的定位适配器，否则按当前文档和容器路径构建。"""
        if self.fixed_adapter is not None:
            return self.fixed_adapter
        return LocatorAdapter(self.scope, list(self.scope_chain))

    def _response(self, event, session=None):
        """Chromium 暂停文档响应时检查跳转地址。相对路径要先按原请求地址补全。"""
        request_id = event["requestId"]
        # CDP 会话按页面分开：多会话时不能用"最后一个"去回别人的请求
        channel = session or (self._cdp[-1] if self._cdp else None)
        if channel is None:
            return
        try:
            for header in event.get("responseHeaders", []):
                if header["name"].lower() == "location":
                    target = urljoin(event["request"]["url"], header["value"])
                    if origin(target) not in self.env["allowed_origins"]:
                        self.navigation_blocked = True
                        channel.send(
                            "Fetch.failRequest", {"requestId": request_id, "errorReason": "BlockedByClient"}
                        )
                        return
            channel.send("Fetch.continueResponse", {"requestId": request_id})
        except Exception:
            self.navigation_blocked = True
            try:
                channel.send(
                    "Fetch.failRequest", {"requestId": request_id, "errorReason": "BlockedByClient"}
                )
            except Exception:
                pass

    def _firefox_route(self, route):
        """Firefox 没有 CDP。文档只转发当前一跳，避免重定向链绕过来源检查。"""
        req = route.request
        if not req.is_navigation_request():
            return self._route(route)
        try:
            if origin(req.url) in self.env["allowed_origins"]:
                response = route.fetch(max_redirects=0, timeout=10000)
                try:
                    if not response.headers.get("location") and not 300 <= response.status < 400:
                        route.fulfill(response=response)
                        return
                finally:
                    response.dispose()
        except PlaywrightError:
            route.abort("failed")
            return
        except (ValueError, AppError):
            pass
        self.navigation_blocked = True
        route.abort("blockedbyclient")

    def _route(self, route):
        """普通请求走这里。只对导航请求核对允许来源，不能据此推断所有资源均来自同一站点。"""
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

    def substitute(self, value):
        """将步骤参数里的 ${NAME} 换成本次执行的值，提交时保存的原始快照不变。"""
        if isinstance(value, str):
            for name in PLACEHOLDER.findall(value):
                if name not in self.variables:
                    raise Fault("VARIABLE_MISSING", f"运行变量未定义：{name}")
            return PLACEHOLDER.sub(lambda m: str(self.variables[m[1]]), value).replace("$${", "${")
        # 参数可能是多层字典和列表。递归创建新容器，只替换值，保留字段名和数字等类型。
        if isinstance(value, dict):
            return {k: self.substitute(v) for k, v in value.items()}
        if isinstance(value, list):
            return [self.substitute(v) for v in value]
        return value
    # endregion

    # region 界面元素 · 元素定位、备用定位与唯一性等待
    # 页面与元素管理保存的主定位优先，未命中再尝试备用定位。find 只采样一次，unique 在剩余时间内重试。
    # 任一候选匹配多个节点时立即报错，避免换用另一个定位器后误操作。

    def locator(self, element):
        """把一条元素记录转换成 Playwright 的 Locator（尚未查询，也还没碰页面）。

        参数
            element : dict  元素库冻结下来的记录，至少包含
                            locator_type（id / css / xpath / text）
                            locator_value（对应的值，如 "#device-table" 或 "//button[1]"）
        返回
            Locator  惰性对象：构造时不去页面里查，真正 count()/click() 时才查。
                     这一点很重要——「定位器能造出来」不等于「元素存在」。
        异常
            Fault（INVALID_SNAPSHOT）  定位类型不在支持范围内。
                     适配器抛的是 ValueError（那是通用层，不认识平台错误码），
                     这里翻译成平台错误码；from None 让 traceback 停在这里，
                     因为对使用者来说「不支持的定位类型」已经说清了，不需要看适配器内部。

        调用者
            find()（经由 candidates）做「找元素」；probe() / assertion() 直接用它观察。
        """
        try:
            return self._adapter().locate(element)
        except ValueError:
            raise Fault("INVALID_SNAPSHOT", "不支持的定位类型") from None

    # 界面元素 · 按优先级建立定位候选
    def candidates(self, element):
        """把元素的所有定位方式排成候选链：主定位第 1 级，冻结的备用定位第 2 级起。

        为什么会有多个候选：
            元素库里同一个元素可以配多条定位（例如既存 css 又存 xpath）。任务提交时
            它们被一起冻结进快照——主定位因为前端改样式失效了，还能靠备用定位跑下去。
            这是「测试要能抵抗无关重构」的具体手段。

        返回
            list[tuple[int, str, Locator]]，按优先级从高到低：
                (1, 'css=#device-table', <Locator>)        主定位（永远排第一）
                (2, 'xpath=//button', <Locator>)           备用定位，priority 越小越靠前
            level 会写进 evidence，失败时能看出「是在第几级匹配到的」或者「全都没匹配上」。

        细节
            · 描述串截断到 120 字符：一条 xpath 可能几百字符，证据里塞满会看不清重点。
            · 每个候选都是独立 Locator，作用域根相同（都从 self.scope 出发），
              所以「进 iframe / 进弹窗」对候选链整体生效，不需要每个候选各算一遍。
        """
        adapter = self._adapter()
        items = [
            (
                1,
                f'{element["locator_type"]}={element["locator_value"][:120]}',
                adapter.locate(element),
            )
        ]
        for level, item in enumerate(
            sorted(element.get("locators") or [], key=lambda x: x["priority"]), start=2
        ):
            items.append(
                (
                    level,
                    f'{item["kind"]}={item["value"][:120]}',
                    adapter.locate(
                        {"locator_type": item["kind"], "locator_value": item["value"]}
                    ),
                )
            )
        return items

    # 界面元素 · 单次匹配与歧义检查
    def find(self, element, visible=True):
        """按候选链查一遍，返回「现在这一刻」的命中情况。**这个方法不等待。**

        参数
            element : dict   元素记录
            visible : bool   True（默认）= 还要求元素可见；False = 只要求存在。
                             前置状态里的 element_hidden 规则要判「存在但不可见」，
                             所以它必须以 visible=False 调用，否则永远判不出来。

        返回
            (loc, level, meta, count)
                命中：(Locator, 命中的级别, 'css=...' 描述, 1)
                未命中：(None, None, None, 最后一次查到的匹配数量)
            最后那个 count 是「诊断信息」：0 表示页面上根本没有，>0 表示有但不可见。
            unique() 靠它决定报 ELEMENT_NOT_FOUND 还是 ELEMENT_NOT_VISIBLE。

        为什么匹配到多个就直接失败（而不是点第一个）：
            匹配到 2 个以上说明定位写得不够窄——最典型的是表格里每行都有一个「删除」按钮，
            用 class 定位就会一次匹配到 10 个。这时挑第一个意味着「可能删掉别人的数据」，
            比失败严重得多；而且渲染顺序不保证稳定，挑第一个连复现都做不到。
            所以这里的选择是：宁可让页面层失败，也不猜。修法是去元素库里把定位收紧。

        为什么先 count() 再 is_visible()：
            count() 是唯一能回答「到底有几个」的接口；只有在 count == 1 之后，
            is_visible() 才没有歧义（多匹配时它对谁判定都不明确）。

        副作用
            每次采样都会覆盖 self.evidence["locator"]，所以失败时留下的是「最后一次看到的样子」，
            正好是排查需要的那一帧。
        """
        last = 0
        for level, meta, loc in self.candidates(element):
            count = loc.count()
            last = count
            if count > 1:
                # 多匹配：证据里记下级别与数量，报告里能直接看出「是定位太宽」
                self.evidence["locator"] = {
                    "match_count": count,
                    "level": level,
                    "locator": meta,
                    "element_id": element["id"],
                    "name": element["name"],
                }
                raise Fault("LOCATOR_NOT_UNIQUE", "定位匹配多个元素，拒绝任意选择", self.evidence)
            if count == 1 and (not visible or loc.is_visible()):
                # 命中：level 说明用的是主定位还是第几级备用定位，便于发现「样式改了」
                self.evidence["locator"] = {
                    "match_count": 1,
                    "level": level,
                    "locator": meta,
                    "element_id": element["id"],
                    "name": element["name"],
                }
                return loc, level, meta, count
        # 全部候选都没命中：count 保留最后一次的观测值（0 或「有但不可见」的数量）
        self.evidence["locator"] = {
            "match_count": last,
            "level": None,
            "locator": None,
            "element_id": element["id"],
            "name": element["name"],
        }
        return None, None, None, last

    # 界面元素 · 在超时范围内等待唯一目标
    def unique(self, element, budget, visible=True):
        """在步骤预算内反复 find()，直到元素「唯一且可见」；到点抛 Fault。

        这是所有浏览器动作（CLICK / INPUT / HOVER / SELECT / UPLOAD / 状态规则 …）的公共前置：
        先拿到一个确定的 Locator，再谈操作。

        参数
            element : dict   元素记录
            budget  : Budget 本步骤的时间预算。它同时提供两件事：
                             remaining() 给循环设上界，pause() 给轮询设间隔
            visible : bool   是否要求可见（默认 True）

        返回
            Locator  唯一且（按需）可见的元素

        异常
            ELEMENT_NOT_FOUND    预算耗尽时一次都没匹配到  → 定位写错、页面没加载、权限不足看不到
            ELEMENT_NOT_VISIBLE  匹配到但一直不可见        → 被遮挡、折叠面板没展开、display:none
            LOCATOR_NOT_UNIQUE   匹配到多个（find 抛出，原样上抛）
            STEP_TIMEOUT / TASK_TIMEOUT 由 budget 抛出，除 STEP_TIMEOUT 外一律原样上抛

        为什么只翻译 STEP_TIMEOUT：
            STEP_TIMEOUT 的语义是「这一步的时间用完了」，对本方法来说就等于「元素没等到」，
            所以改写成上面两个更具体的错误码，报告里才说得清是「不存在」还是「不可见」。
            TASK_TIMEOUT 是任务级的（整个任务预算用尽），不能被降级成「元素没找到」——
            那会让人以为是元素库的问题，实际是任务跑太久。
            LOCATOR_NOT_UNIQUE 也一样：它是定位缺陷，不是等待问题。

        为什么用 last_count 区分两个错误码：
            「元素不存在」和「元素存在但不可见」的排查方向完全不同。
            前者查定位/权限/路由，后者查遮挡与渲染时机。合并成一个码等于把线索丢了。
        """
        last_count = 0
        try:
            while True:
                # 每一轮都先问预算：没时间了就在这里抛，而不是再查一次。
                # remaining() 内部还会调 guard()，所以取消/停止也能在这一行被发现。
                budget.remaining()
                loc, _level, _meta, last_count = self.find(element, visible)
                if loc is not None:
                    return loc
                # 还没出现：睡一小会儿（pause 内部保证不会睡过截止时间）再查
                budget.pause()
        except Fault as e:
            if e.code == "STEP_TIMEOUT":
                raise Fault(
                    "ELEMENT_NOT_FOUND" if last_count == 0 else "ELEMENT_NOT_VISIBLE",
                    "元素未在步骤预算内唯一出现并可见",
                    self.evidence,
                ) from None
            # 其它错误（多匹配、任务超时、guard 抛的取消/停止）保持原样，不要在这里改语义
            raise
    # endregion

    # region 界面元素 · 定位诊断与页面状态检查
    def probe(self, element, expected_path=None):
        """仅观察定位结果，不触发点击。启动和准备步骤已用掉的时间也计入总预算。"""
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
                # 没有匹配时记为不可见；多个匹配时无法给出唯一元素的可见性，用 None 表示。
                visible = loc.is_visible() if count == 1 else None if count > 1 else False
                # 查询元素时浏览器可能处理了跳转事件。接受结果前再次检查路径，
                # 以免把新页面上碰巧同名的元素当作原页面的目标。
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
        """对一个页面状态采样一次，返回 (是否通过, 每项实测证据)。
        rule 是配置的条件组，budget 由本步骤共享。等待和重试由 check_state 负责。"""
        outcomes = []
        for cond in rule["conditions"]:
            budget.remaining()
            kind = cond["type"]
            actual, count = None, None
            # 网址条件直接读浏览器地址。元素条件才需要查 DOM，页面还在加载时可能暂时找不到。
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

                # 先用原地址完成判断，再处理写入证据的地址，避免报告暴露查询参数。
                actual = safe_url(actual)
            else:
                el = cond["element"]
                loc, _level, _meta, count = self.find(el, visible=False)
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
        # all 要求本次采样全部满足，any 只需一项。保留每项结果方便解释哪一项没满足。
        passed = (
            all(x["passed"] for x in outcomes)
            if rule["match"] == "all"
            else any(x["passed"] for x in outcomes)
        )
        return passed, {"match": rule["match"], "conditions": outcomes, "passed": passed}

    def check_state(self, state, budget, phase):
        """执行前检查起始状态，执行后检查目标状态。两次共用同一个步骤的剩余时间。
        phase 决定证据保存位置，也决定超时时报告前置失败还是后置失败。"""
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
        # 校验时临时去掉快照中展开的元素信息。执行时仍用原始 rule，避免丢掉定位信息。
        check = {
            **rule,
            "conditions": [{k: v for k, v in cond.items() if k != "element"} for cond in rule["conditions"]],
        }
        try:
            check_schema(check, RULE_SCHEMA)
        except Exception:
            raise Fault("INVALID_SNAPSHOT", "快照状态规则非法") from None
        try:
            # 刷新实测记录，直到满足规则或耗尽预算。这里重复观察，不会再次执行那次业务动作。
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
    # endregion

    # region 关键字管理 · 打开页面、点击、输入与等待
    # 各动作接收冻结步骤 step 和本步共享的超时预算 budget。定位、等待和操作按剩余时间执行。

    # 关键字管理 · 打开指定路径 OPEN
    def open(self, step, budget):
        """OPEN：导航到项目允许来源内的路径。

        参数
            step["params"]["path"]  相对路径（如 "/asset/device"）或绝对 URL；缺省为 "/"。
                                    来自步骤配置，冻结进快照时就是字符串。
            self.env                环境描述，提供 base_url 与 allowed_origins。

        异常
            AppError(ORIGIN_NOT_ALLOWED)  allowed_url 抛：目标不在项目允许来源内，
                                          或者 URL 带了查询串/片段（登录票据、token 不允许出现在路径里）
            PlaywrightTimeout             execute() 捕获后翻译成 ACTION_TIMEOUT
            Fault(ORIGIN_NOT_ALLOWED)     导航过程中发生越界跳转时，由 execute() 的来源检查兜住

        为什么先 allowed_url 再 goto：
            这是「先判后做」。等浏览器真的跳出去了再检查，请求已经发出去了，
            对被测系统和外部站点都是既成事实；而在本地先算出最终 URL、比对白名单，
            越界连一次请求都不会发。

        为什么 wait_until="domcontentloaded" 而不是 networkidle：
            被测系统是 SPA，页面打开后会一直有轮询请求（任务进度、消息角标），
            networkidle（500ms 无网络活动）在这种页面上可能永远等不到，
            结果是导航本身耗光整步预算。domcontentloaded 只保证「文档解析完、脚本开始跑」，
            之后的事情交给断言或 WAIT 步骤去等——那才是「等业务就绪」的正确位置。

        为什么 timeout 用 budget.remaining()：
            导航也吃步骤预算。页面打不开时不该无限等，否则任务级预算会被一条导航吃光。
            注意：导航成功不等于登录成功——登录态是 LOGIN 步骤与项目 Profile 的事。
        """
        target = allowed_url(step["params"].get("path", "/"), self.env)
        self.page.goto(target, wait_until="domcontentloaded", timeout=budget.remaining())

    # 关键字管理 · 点击控件 CLICK
    def click(self, step, budget):
        """CLICK：找到唯一可见元素、等它可用，然后点击**一次**。

        参数
            step["element"]  元素记录（要点的按钮/链接/单元格）

        流程
            1) unique() 在预算内等到元素唯一且可见——没等到就抛 ELEMENT_NOT_FOUND / NOT_VISIBLE
            2) 在预算内等它「可操作」（is_enabled 为真）
            3) 点击一次

        背景（真实缺陷 #324，改成现在这样是有原因的）
            被测系统的表单在提交前会做异步预检（比如校验设备是否已被占用、库存是否够），
            预检期间提交按钮被 disabled。原来代码拿到元素就直接 click()，
            Playwright 在元素 disabled 时会一直等到超时，然后报一个笼统的操作超时——
            于是一个「页面慢了一点」的正常场景被记成了失败。
            现在的做法是：先等按钮从 disabled 变回 enabled，再点。

        为什么只等「可用」而不重试点击：
            可用性恢复是页面自己的行为，等它是**观察**，不产生任何业务副作用；
            而点击是**有副作用的动作**——提交表单、发起审批、生成单据。
            重试点击意味着可能提交两次：一条借用单变两条、一次审批变两次。
            所以「等待」可以循环（幂等），「点击」绝不循环（不幂等）。这里是前者。

        为什么仍然需要超时：
            预检也可能失败（「该设备已被占用」），此时按钮永远不会恢复可用。
            没有超时就会一直等到任务截止，把整个任务拖成 TASK_TIMEOUT，
            真正的原因（预检不通过）反而被埋掉。现在超时后报
            ELEMENT_NOT_ACTIONABLE「步骤超时前元素始终禁用，无法点击」——
            这句话直接指向「按钮一直是灰的」，排查方向明确。

        异常
            ELEMENT_NOT_FOUND / ELEMENT_NOT_VISIBLE / LOCATOR_NOT_UNIQUE  来自 unique()
            ELEMENT_NOT_ACTIONABLE   等不到可用状态
            ACTION_TIMEOUT           浏览器点击本身超时（execute 翻译）
        """
        loc = self.unique(step["element"], budget)
        # 表单异步预检会短暂禁用按钮。只等可用状态，不重试可能已提交的点击。
        try:
            # is_enabled(timeout=…) 在超时时间内返回 True/False（不抛异常），
            # 所以这里是「轮询 + 每次只等一小段」，好处是循环还能被 pause() 里的 guard 打断。
            while not loc.is_enabled(timeout=budget.remaining()):
                budget.pause()
        except Fault as exc:
            # 只有「步骤预算耗尽」在这里才有别的解释（元素一直禁用）；
            # 任务级超时、取消、停止必须原样上抛，不能被说成「按钮禁用」。
            if exc.code != "STEP_TIMEOUT":
                raise
            raise Fault("ELEMENT_NOT_ACTIONABLE", "步骤超时前元素始终禁用，无法点击", self.evidence) from None
        # 只点一次：到这里元素已经唯一、可见、可用，再失败就是浏览器/页面问题了
        state = (step.get("params") or {}).get("check_state")
        if state:
            # Element Plus 用 label 包装隐藏的原生 checkbox。
            desired = state == "checked"
            box = loc.locator("input[type=checkbox]") if loc.evaluate("e=>e.tagName!=='INPUT'") else loc
            if box.is_checked(timeout=budget.remaining()) != desired:
                loc.click(timeout=budget.remaining())
            if box.is_checked(timeout=budget.remaining()) != desired:
                raise Fault("ELEMENT_NOT_ACTIONABLE", "复选框没有切换到指定状态")
            return
        # 普通按钮只点击一次。异步等待应在发出动作之前完成，避免重复提交表单。
        loc.click(timeout=budget.remaining())

    # 关键字管理 · 输入内容 INPUT
    def input(self, step, budget):
        """INPUT：找到唯一可见的输入框，清空后填入值。

        参数
            step["element"]          输入框元素记录
            step["params"]["value"]  两种形态：
                                     · 字符串 —— 普通字面量，如 "PH2_设备名"
                                     · dict   —— 凭据引用（敏感元素专用），形如 {"secret_ref": "..."}，
                                       由 secret_resolver 在执行期换成明文

        为什么凭据要用 dict 形态而不是直接写字符串：
            步骤快照会被导出、进报告、进日志、被截图。密码一旦是字面量，就等于写进了这些产物。
            用 secret_ref 之后，快照里只有一个 id，明文只在执行期由 secret_resolver 取到，
            用完即弃（只在局部变量里），不进 evidence、不进日志。

        为什么用 fill() 而不是逐字 type()：
            fill 会先清空再一次性写入，速度快、不受输入法/键盘布局影响。
            本平台测的是「填进去之后业务对不对」，不是「打字速度」；
            逐字输入只会在需要触发 keyup 校验的特殊页面才有意义，那种场景应由
            专门的步骤表达，而不是让所有 INPUT 都变慢。

        异常
            ELEMENT_NOT_FOUND / ELEMENT_NOT_VISIBLE / LOCATOR_NOT_UNIQUE  来自 unique()
            ELEMENT_NOT_ACTIONABLE   元素存在但禁用或只读（readonly 权限字段很常见）
        """
        loc = self.unique(step["element"], budget)
        value = step["params"]["value"]
        if isinstance(value, dict):
            # 敏感元素：用凭据引用换明文。注意这里只取值，不做任何拼接或记录。
            value = self.secret_resolver(step["secret"]["id"])
        # 禁用/只读的输入框在 Playwright 里也能 fill（会静默不生效或抛错），
        # 与其等一个含义不明的浏览器错误，不如先判一次，给出明确的错误码。
        if not loc.is_enabled() or not loc.is_editable():
            raise Fault("ELEMENT_NOT_ACTIONABLE", "元素不可编辑", self.evidence)
        # fill 会替换已有值，同一用例连续修改筛选条件时不能在旧文本后追加。
        loc.fill(value, timeout=budget.remaining())

    # 关键字管理 · 等待条件 WAIT
    def wait(self, step, budget):
        """WAIT：在**本步骤预算内**等待。分三种形态，行为完全不同。

        参数
            step["params"]["kind"]  等待类型：
                "fixed"       固定等待 duration_ms 毫秒
                "load_state"  等页面加载状态到达 state（load / domcontentloaded / networkidle）
                其它          （visible / hidden / text_present / url_contains …）
                              复用断言的状态判断，语义变成「等到满足为止」

        三种形态的实现差别，正好对应三种「等」：
            fixed       纯时间流逝，不观察任何东西。所以必须自己盯着预算，并且要能被打断。
            load_state  交给 Playwright 等，只把剩余预算作为超时上限——浏览器比我们更清楚
                        「网络空闲」是什么意思，不要自己轮询。
            条件等待    交给 assertion(waiting=True)：同一套状态判断代码，两种语义
                        （等待=一直重试到成功；断言=重试一段时间后判失败）。

        异常
            WAIT_TIMEOUT     固定等待时长超过了本步骤剩余预算（不是因为「等太久失败」，
                             而是这条用例配置得不合理，当场拒绝，免得把任务预算吃光）
            ACTION_TIMEOUT   load_state 在剩余预算内没到达
            *_FAILED         条件等待在预算内没满足（由 assertion 抛出，如 ASSERTION_FAILED）

        为什么 fixed 要分片睡而不是一次 sleep 完：
            一次 sleep 完的 5 秒里，用户点了「取消」、本机落了 worker.stop，
            线程都发现不了；分片（每片最多 80ms）后每一片结束都会重新算一次预算，
            guard 就能在 80 毫秒内响应。这也是 pause() 里那句 min(ms, remaining()) 的作用。
        """
        params = step["params"]
        kind = params["kind"]
        if kind == "fixed":
            duration = params["duration_ms"]
            # 先判后睡：配置的固定等待比剩余预算还长，说明用例本身有问题，
            # 当场报 WAIT_TIMEOUT 比「睡到一半再超时」更能说清原因。
            if duration > budget.remaining():
                raise Fault("WAIT_TIMEOUT", "固定等待超过步骤剩余预算")
            deadline = time.monotonic() + duration / 1000
            while time.monotonic() < deadline:
                # 每片最长 80ms、最短 1ms：最后一片不必睡满，把剩下的零头睡完即可
                budget.pause(min(80, max(1, int((deadline - time.monotonic()) * 1000))))
        elif kind == "load_state":
            # 浏览器原生等待，超时上限就是本步骤的剩余预算
            self.page.wait_for_load_state(params["state"], timeout=budget.remaining())
        else:
            # 条件等待：把本步骤改造成一条 ASSERT（只换 params，其它字段照抄），
            # waiting=True 告诉断言「满足就返回，不满足就继续等，直到预算耗尽」。
            # 用 {**step, "params": {...}} 造浅拷贝，而不是改 step 本身：
            # step 是上层传进来的快照，改它会影响日志与后续步骤的取值。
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
    # endregion

    # region 关键字管理 · 悬停 HOVER、滚动、上传、文档范围与网络等待
    def hover(self, step, budget):
        """悬停到唯一可见目标上，例如展开鼠标移入才出现的子菜单。"""
        loc = self.unique(step["element"], budget)
        loc.hover(timeout=budget.remaining())

    # 关键字管理 · 滚动 SCROLL
    def scroll(self, step, budget):
        """四种模式：滚到元素、回顶、到底、按像素增量。"""
        params = step["params"]
        mode = params["mode"]
        # element 将目标滚入视野；delta 相对当前位置滚动；其余已校验模式定位到页首或页尾。
        if mode == "element":
            loc = self.unique(step["element"], budget)
            loc.scroll_into_view_if_needed(timeout=budget.remaining())
            return
        if mode == "delta":
            self.scope.evaluate("(dy) => window.scrollBy(0, dy)", params["delta_y"])
            return
        self.scope.evaluate(
            "(to) => window.scrollTo(0, to === 'bottom' ? document.body.scrollHeight : 0)",
            mode,
        )

    # 关键字管理 · 文件上传 UPLOAD
    def upload(self, step, budget):
        """上传：路径只能是上传根目录下的相对路径。

        放开绝对路径就等于给了一个"任意读本机文件"的入口——一个测试平台不该有这种能力。
        """
        if self.upload_root is None:
            raise Fault("UPLOAD_DISABLED", "本次执行没有配置上传根目录", task_level=True)
        files = []
        for item in step["params"]["files"]:
            candidate = Path(str(item))
            if candidate.is_absolute():
                raise Fault("UPLOAD_PATH_REJECTED", "上传路径必须是相对路径")
            # 先解析 .. 和符号链接，再检查实际路径是否仍在上传目录内。
            target = (self.upload_root / candidate).resolve()
            if not target.is_relative_to(self.upload_root):
                raise Fault("UPLOAD_PATH_REJECTED", "上传路径越界")
            if not target.is_file():
                raise Fault("UPLOAD_FILE_MISSING", f"上传文件不存在：{item}")
            files.append(str(target))
        # 文件输入天生是隐藏的（el-upload 把 input 设成 display:none），
        # 用"必须可见"的解析器会永远找不到它——这正是上传此前不可用的原因之一。
        loc = self.unique(step["element"], budget, visible=False)
        loc.set_input_files(files, timeout=budget.remaining())
        self.evidence["upload"] = {"files": [Path(f).name for f in files]}

    def _resolve_frame(self, by, value):
        """先按精确/通配匹配，再按"地址里包含"匹配。

        Playwright 的 `page.frame(url=...)` 只认完整地址或通配符，而人写用例时
        更习惯写一段路径（`/report/preview`）。多个命中视为歧义——和定位器一样，
        绝不替用户随便挑一个。
        """
        if by == "name":
            return self.page.frame(name=value)
        try:
            exact = self.page.frame(url=value)
        except PlaywrightError:
            exact = None
        if exact is not None:
            return exact
        matched = [frame for frame in self.page.frames if value in (frame.url or "")]
        if len(matched) > 1:
            raise Fault("FRAME_AMBIGUOUS", f"多个 iframe 的地址都包含 {value}，请在用例里写得更具体")
        return matched[0] if matched else None

    # 关键字管理 · 切换文档 FRAME
    def frame(self, step, budget):
        """切帧：进 iframe 或回主文档。只认 url / name —— 两者都能拿到真实的 Frame。"""
        params = step["params"]
        # main 使后续定位回到主文档。进入子文档只改变定位起点，不会打开新浏览器。
        if params["action"] == "main":
            self.frame = None
            self.evidence["frame"] = {"action": "main"}
            return
        by, value = params["by"], params["value"]
        try:
            target = self._resolve_frame(by, value)
        except Fault:
            raise
        except PlaywrightError:
            target = None
        if target is None:
            # iframe 可能还在加载：给预算内的重试机会
            deadline = budget.remaining()
            waited = 0
            while waited < min(deadline, 3000) and target is None:
                budget.pause(100)
                waited += 100
                try:
                    target = self._resolve_frame(by, value)
                except PlaywrightError:
                    target = None
        if target is None:
            raise Fault("FRAME_NOT_FOUND", f"找不到 iframe（{by}={value}）", self.evidence)
        self.frame = target
        self.evidence["frame"] = {"action": "enter", "by": by, "value": value, "url": target.url}

    def _scope_selector(self, mode, params):
        """把参数翻成一个 Playwright 选择器。三种模式覆盖了平台全部真实场景。

        `dialog` / `drawer` 认 Element Plus 的结构：两者都渲染在 `body` 下的独立
        容器里，页面上往往还有同名的「确定」「取消」，不限定范围就会点到错的按钮。
        """
        if mode == "dialog":
            return ".el-dialog"
        if mode == "drawer":
            return ".el-drawer"
        if mode == "css":
            return "css=" + params["value"]
        raise Fault("INVALID_SNAPSHOT", "未知的作用域模式", task_level=True)

    # 关键字管理 · 限定查找范围 SCOPE
    def enter_scope(self, step, budget):
        """限定后续步骤的元素查找范围：进入弹窗 / 抽屉 / 任意子树，或回到整页。

        **方法名不能叫 `scope`**：`Engine.scope` 是元素查找根的 property，
        同名方法会把它静默覆盖成一个 bound method，于是 `LocatorAdapter` 拿到函数，
        每一步定位都抛 `'function' object has no attribute 'locator'`。

        两个用途其实是同一件事：
          1. 弹窗里的「确定」——不限定就点到页面主体那个同名的；
          2. 表格行内操作——`css=.el-table__row:has-text('DEV-2017-0004')` 之后，
             找的每个元素都只在这一行里解析，于是"先找行再找按钮"不必改元素模型。

        进入时就验证目标存在：进了一个没打开的弹窗，后面每一步都会报"元素找不到"，
        根因会藏得很深。宁可在这里失败，并说清是"等不到作用域"。
        """
        params = step["params"]
        mode = params["mode"]
        if mode == "main":
            self.scope_chain.clear()
            self.evidence["scope"] = {"chain": []}
            return

        selector = self._scope_selector(mode, params)
        title = params.get("title_contains")
        index = params.get("index") or 0

        # 弹窗/抽屉从整页重新取根，并作废之前的作用域：
        # Element Plus 的 dialog/drawer 都渲染在 body 下（`append-to-body`），
        # 相对"当前那一行"去解析永远找不到。业务上也是同一个道理——进了弹窗，
        # 就不再在原来那一行里操作了。`css` 模式相反：它就是要相对当前根叠加，
        # 用来表达"弹窗里的那张子表格的某一行"。
        root = self.scope

        # CSS 子区域可以层层嵌套。弹窗和抽屉可能挂到页面根部，需要重新从文档查找。
        if mode == "css":
            for previous in self.scope_chain:
                root = root.locator(previous)

        def matched():
            """每轮都从当前文档重新找可见容器，兼容弹窗打开时的异步渲染。"""
            locator = root.locator(selector if selector.startswith("css=") else "css=" + selector)
            if title:
                # 同一个页面可能同时挂着几个 dialog，标题是唯一稳定的区分方式
                locator = locator.filter(has_text=title)
            return locator.filter(visible=True)

        deadline = min(budget.remaining(), 5000)
        waited = 0
        count = 0
        while True:
            try:
                count = matched().count()
            except PlaywrightError:
                count = 0
            if count > index:
                break
            if waited >= deadline:
                break
            budget.pause(100)
            waited += 100
        if count <= index:
            label = title or selector
            raise Fault(
                "SCOPE_NOT_FOUND",
                f"等不到作用域 {label}（可见匹配 {count} 个，需要第 {index + 1} 个）",
                self.evidence,
            )
        if count > 1 and not params.get("index"):
            # 和定位器一样：绝不替用户随便挑一个
            raise Fault(
                "SCOPE_AMBIGUOUS",
                f"作用域 {title or selector} 匹配 {count} 个可见目标，请加标题或指定序号",
                self.evidence,
            )

        # 保存可重新执行的选择器链。后续步骤会重新定位，避免依赖已被组件重绘替换的节点。
        chain = list(self.scope_chain) if mode == "css" else []
        if title:
            escaped = title.replace("\\", "\\\\").replace('"', '\\"')
            chain.append(f'{selector}:has-text("{escaped}")')
        else:
            chain.append(selector)
        self.scope_chain = chain
        self.evidence["scope"] = {"chain": list(chain), "mode": mode, "matches": count}

    # 关键字管理 · 等待网络响应 WAIT_NETWORK
    def wait_network(self, step, budget):
        """等待网络空闲，或等到包含指定 URL 片段的响应。两种模式的超时处理不同。"""
        params = step["params"]
        if params["kind"] == "idle":
            limit = min(budget.remaining(), params.get("timeout_ms") or 5000)
            try:
                self.page.wait_for_load_state("networkidle", timeout=limit)
            except PlaywrightTimeout:
                # 有长轮询的页面永远不会"安静"：超时不算失败，只记一条证据。
                self.evidence["network"] = {"kind": "idle", "settled": False, "timeout_ms": limit}
                return
            self.evidence["network"] = {"kind": "idle", "settled": True}
            return
        want = params["url_contains"]
        status = params.get("status")

        # 点击之后才执行 WAIT_NETWORK 时，响应可能已经到达。先从最近 30 秒倒序找，再等新事件。
        fresh = time.monotonic() - 30
        for item in reversed(self.responses):
            if item["at"] < fresh:
                break
            if want in item["url"] and (status is None or item["status"] == status):
                self.evidence["network"] = {
                    "kind": "response",
                    "url": item["url"][:300],
                    "status": item["status"],
                    "reused": True,
                }
                return
        event = self.page.wait_for_event(
            "response",
            predicate=lambda res: want in res.url and (status is None or res.status == status),
            timeout=budget.remaining(),
        )
        self.evidence["network"] = {
            "kind": "response",
            "url": event.url[:300],
            "status": event.status,
            "reused": False,
        }
    # endregion

    # region 关键字管理 · 下拉选择 SELECT 与选中值核对
    def select(self, step, budget):
        """选择下拉项并记录证据。step 提供元素、选择方式 by 和目标 option。
        原生 select 操作选项值；Element Plus 组件按界面文字点击，再读回显示值。"""
        loc = self.unique(step["element"], budget)
        params = step["params"]
        if not loc.is_enabled():
            raise Fault("ELEMENT_NOT_ACTIONABLE", "下拉控件已禁用")

        # 原生下拉框：先检查目标 option 是否唯一。label 是显示的文字，value 是提交的值。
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
            # 按 label 或 value 选择目标项，并读回控件 input_value 二次确认实际选中状态。
            selected = loc.select_option(**{params["by"]: params["option"]}, timeout=budget.remaining())
            if len(selected) != 1 or loc.input_value(timeout=budget.remaining()) != selected[0]:
                raise Fault("SELECT_FAILED", "下拉选中结果与期望不符")
            self.evidence["selection"] = {
                "by": params["by"],
                "expected": params["option"],
                "actual": selected[0],
            }

        # 组件下拉框：外框负责接收点击，combobox 提供当前面板的编号，两者可能不是同一节点。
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
            # 远程下拉的选项要等输入之后才回来。这里必须**逐字键入**：
            # fill() 只设值 + 派发一次 input，Element Plus 的 remote-method 不会触发，
            # 面板里永远是"无匹配数据"（testing-conventions §7 同一条坑）。
            if params.get("query"):
                combo.click(timeout=budget.remaining())
                try:
                    combo.press_sequentially(str(params["query"]), delay=60)
                except AttributeError:  # 老版本 Playwright
                    combo.type(str(params["query"]), delay=60, timeout=budget.remaining())

            # 页面可能同时存在几个下拉框。aria-controls 指向当前控件的面板，不能在整页找同名选项。
            panel_id = combo.get_attribute("aria-controls", timeout=budget.remaining())
            if not panel_id:
                raise Fault("UNSUPPORTED_CONTROL", "控件没有可识别的当前面板关联")
            # 面板 id 在 Element Plus 里会随重新渲染变化，只认打开那一刻的 id 会一直等一个死面板。
            # 每一轮都重读 aria-controls，并退化到"当前可见的下拉"，两者都没有才算真的没有选项。
            option = None

            # 远程查询结果异步返回。每次重查选项，找不到时继续等待，重复匹配时拒绝猜测。
            while option is None:
                budget.remaining()
                panels = [self.page.locator("[id=" + json.dumps(panel_id) + "]")]
                panels.append(self.page.locator(".el-select-dropdown:visible"))
                for panel in panels:
                    if panel.count() == 0:
                        continue
                    candidate = (
                        panel.locator(".el-select-dropdown__item")
                        .filter(has_text=re.compile(r"^\s*" + re.escape(params["option"]) + r"\s*$"))
                        .filter(visible=True)
                    )
                    if candidate.count() > 1:
                        raise Fault("LOCATOR_NOT_UNIQUE", "当前下拉面板内选项不唯一")
                    if candidate.count() == 1:
                        option = candidate
                        break
                if option is None:
                    panel_id = combo.get_attribute("aria-controls") or panel_id
                    budget.pause()
            option.click(timeout=budget.remaining())

            # 面板关闭并不能证明选对。回到原控件读取已选文本，排除空白时的占位提示。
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
    # endregion

    # region 关键字管理 · 页面断言与表格同行检查
    def count_matches(self, element):
        """数量断言允许匹配多个元素。按定位优先级返回第一个非零数量，不能把不同定位结果相加。"""
        for _level, _meta, loc in self.candidates(element):
            try:
                count = loc.count()
            except PlaywrightError:
                count = 0
            if count:
                return count
        return 0

    # 关键字管理 · 页面断言 ASSERT
    # 结果断言按 kind 选择检查方式。表格同行断言交给 check_table，等待和断言共用读取逻辑。
    def assertion(self, step, budget, waiting=False):
        """根据 params.kind 决定读取什么、如何比较、如何保存证据。
        waiting 为真代表由 WAIT 调入。相同条件超时时，分别报告等待超时或断言失败。
        返回前只重复读取页面，不重复执行上一条点击或提交操作。"""
        params, element = step["params"], step.get("element")
        kind = params["kind"]
        empty_since = None
        try:
            while True:
                budget.remaining()
                actual, count = None, None

                # 第一类：地址断言不需要目标元素。登录后的页面可能稍后才跳转。
                if kind == "url_contains":
                    expected = params["expected"]
                    from platform_app.security import safe_url

                    # page.url is a snapshot and can still contain the pre-click URL while
                    # a client-side or delayed navigation is being dispatched. Accept an
                    # already-matching URL first, then let Playwright observe a pending
                    # navigation while retaining the shared step budget.
                    actual = self.page.url
                    passed = expected in actual
                    if not passed:
                        try:
                            self.page.wait_for_url(
                                re.compile(re.escape(expected)),
                                wait_until="commit",
                                timeout=budget.remaining(),
                            )
                        except PlaywrightTimeout:
                            actual = safe_url(self.page.url)
                            self.evidence["wait" if waiting else "assertion"] = {
                                "kind": kind,
                                "expected": expected,
                                "actual": actual,
                                "passed": expected in self.page.url,
                                "match_count": None,
                            }
                            raise Fault(
                                "WAIT_TIMEOUT" if waiting else "ASSERTION_FAILED",
                                "条件未在步骤剩余预算内满足",
                                self.evidence,
                            ) from None
                        actual = self.page.url
                        passed = expected in actual
                    actual = safe_url(actual)
                else:
                    # 表格断言先确定目标表，再按业务键提取同一行的单元格。保留匹配数，便于区分缺行和重号。
                    if kind in {"cell_equals","cell_contains","row_exists","row_missing","row_count"}:
                        from .table_check import check_table

                        loc = self.unique(element,budget)
                        passed, actual = check_table(loc,params,budget.remaining())
                        count = actual.get("count")
                        # 列表首屏可能先渲染空表体，再返回数据。空结果需要连续稳定。
                        if passed and count == 0:
                            empty_since = empty_since or time.monotonic()
                            passed = time.monotonic() - empty_since >= 0.5
                        else:
                            empty_since = None
                    elif kind in {"count_equals", "count_between"}:
                        # 数量断言允许多个节点，区间比较包含两个端点。
                        count = self.count_matches(element)
                        passed = (
                            count == params["expected"]
                            if kind == "count_equals"
                            else params["min"] <= count <= params["max"]
                        )
                        actual = {"match_count": count}
                    else:
                        # 第三类：检查单个目标。关闭“必须可见”的前置过滤，才能区分隐藏和不存在。
                        loc, _level, _meta, count = self.find(element, visible=False)
                        if kind in {"visible", "hidden"}:
                            visible = count == 1 and loc.is_visible()
                            passed = visible if kind == "visible" else count == 0 or not visible
                            actual = {"visible": visible, "match_count": count}

                        # 数字可能嵌在带单位的文字中。先解析再比较，解析失败不能把它当成零。
                        elif kind in {"number_equals", "number_between"}:
                            text = (
                                normalized(loc.text_content(timeout=min(300, budget.remaining())) or "")
                                if count == 1
                                else ""
                            )
                            value = to_number(text)
                            actual = {"text": text, "number": value}
                            if value is None:
                                passed = False
                            elif kind == "number_equals":
                                # 浮点运算可能有微小误差，用绝对差与允许误差比较。
                                tolerance = float(params.get("tolerance", 0.000001))
                                passed = abs(value - float(params["expected"])) <= tolerance
                            else:
                                passed = float(params["min"]) <= value <= float(params["max"])

                        # 文本模式匹配有单独的正则运算时限，避免复杂表达式长期占用执行线程。
                        elif kind == "text_matches":
                            text = (
                                normalized(loc.text_content(timeout=min(300, budget.remaining())) or "")
                                if count == 1
                                else ""
                            )
                            actual = text
                            try:
                                matched = count == 1 and bool(
                                    regex.search(params["pattern"], text, timeout=0.02)
                                )
                            except (regex.error, TimeoutError):
                                raise Fault(
                                    "ASSERTION_PATTERN_ERROR", "断言正则不合法或匹配超时"
                                ) from None
                            passed = matched
                        elif count == 1:
                            # 输入框的内容来自 value。普通标签读取文字，例如表格里显示的设备编号。
                            actual = (
                                loc.input_value(timeout=min(300, budget.remaining()))
                                if kind == "value_equals"
                                else normalized(
                                    loc.text_content(timeout=min(300, budget.remaining())) or ""
                                )
                            )
                            expected = (
                                params["expected"]
                                if kind == "value_equals"
                                else normalized(params["expected"])
                            )
                            passed = (
                                expected in actual if kind == "text_contains" else actual == expected
                            )
                        else:
                            passed = False

                        # 比较时需要真实值，记录证据时才遮盖敏感内容。
                        if element.get("sensitive"):
                            actual = "[REDACTED]"
                self.evidence["wait" if waiting else "assertion"] = {
                    "kind": kind,
                    "expected": params.get("expected"),
                    "actual": actual,
                    "passed": passed,
                    "match_count": count,
                }
                # 一次不满足可能只是表格尚未刷新。保存最后一次实测，下一轮继续读，超时才报错。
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
    # endregion

    # region 关键字管理 · 提取页面数据与保存变量
    def read_source(self, source, element, params, budget):
        """按 source 读取地址、文字、输入值或属性。读地址时不需要提供元素。"""
        if source == "url":
            return self.page.url
        loc = self.unique(element, budget, visible=False)
        if source == "text":
            return normalized(loc.text_content(timeout=min(300, budget.remaining())) or "")
        if source == "value":
            return loc.input_value(timeout=min(300, budget.remaining()))
        return loc.get_attribute(params["attr"], timeout=min(300, budget.remaining())) or ""

    # 关键字管理 · 提取变量 EXTRACT
    def extract(self, step, budget):
        """将整段内容或正则捕获组写入变量。例如从提示中提取单号，下一步按单号查询。"""
        params = step["params"]
        source, element = params["source"], step.get("element")
        actual, value = None, None
        try:
            while True:
                budget.remaining()
                actual = self.read_source(source, element, params, budget)
                if not params.get("pattern"):
                    value = actual
                    break
                try:
                    matched = regex.search(params["pattern"], actual, timeout=0.02)
                except (regex.error, TimeoutError):
                    raise Fault("EXTRACT_PATTERN_ERROR", "提取正则不合法或匹配超时") from None
                # group=0 取完整匹配，正整数取相应括号捕获的部分。没有匹配时继续等待。
                if matched:
                    value = matched.group(params.get("group", 0))
                    break
                # 列表渲染与接口回填存在时间差：在步骤预算内重试，而不是读到空文本就判失败。
                budget.pause()
        except Fault as error:
            if error.code == "STEP_TIMEOUT":
                raise Fault(
                    "EXTRACT_NO_MATCH", "提取正则未命中页面上的实际值", {"actual": actual}
                ) from None
            raise

        # 变量供当前引擎后续步骤使用。跨用例共享业务单据依赖环境中的数据，不能假设变量也会传过去。
        self.variables[params["var"]] = value
        self.evidence["extract"] = {
            "var": params["var"],
            "source": source,
            "value": "[REDACTED]" if element and element.get("sensitive") else value,
        }
    # endregion

    # region 关键字管理 · 环境数据源与请求参数解析
    def _datasource(self, step):
        """库步骤的连接参数：冻结配置 + **当前租用环境**的库名。

        为什么要覆盖 `database`：`step["datasource"]` 是保存用例时冻进快照的，写的是项目
        profile 里的库（历史上就是 `ry_asset_env_a`）。Worker 租到哪个环境会整库恢复那个环境，
        断言却还指着 env_a —— env_b/env_variant 上「库断言通过」其实看的是别的库，写夹具也写错
        了地方（HANDOVER「平台 DB 断言数据源冻结」就是这条）。host/port/user/secret/timeout
        保持冻结值不变，只换库名；密码仍走 `secret_resolver`，这里不碰。
        """

        # 提交时冻结的是配置。执行时还必须核对当前任务租到的环境，避免两个环境读到同一份数据。
        config = step.get("datasource")
        if not config:
            raise Fault("DATASOURCE_MISSING", "该步骤没有冻结数据源配置，请重新保存用例", task_level=True)
        return self._bind_env_database(config)

    def _bind_env_database(self, config):
        """把冻结的 `database` 换成租用环境的库名；映射缺失一律明确失败。

        失败面（全部 `DATASOURCE_ENV_UNMAPPED`，task-level）：
        1. 没有租约/没有绑定——不知道这次写的是哪个库；
        2. 绑定缺 `env_code`——无法说清数据来源；
        3. `db_name` 为空——没有库名可连；
        4. 环境属于另一个项目——跨项目连库不是"能跑就行"。

        **绝不回退固定库名**（比如 `ry_asset_env_a`）：回退会让"断言看错库"重新变成静默行为，
        而它比直接失败危险得多。错误信息只带 env_code / project_id，不含 host/user/口令。
        """
        binding = self.env_binding or {}
        env_code = str(binding.get("env_code") or "").strip()
        db_name = str(binding.get("db_name") or "").strip()
        if not binding:
            raise Fault(
                "DATASOURCE_ENV_UNMAPPED",
                "该步骤要连被测库，但本任务没有租用任何环境（缺少环境库映射）；"
                "拒绝回退到固定库名，请先注册并租用环境",
                task_level=True,
            )
        if not env_code:
            raise Fault(
                "DATASOURCE_ENV_UNMAPPED",
                "当前租用环境缺少 env_code，无法确认业务库归属",
                task_level=True,
            )
        if not db_name:
            raise Fault(
                "DATASOURCE_ENV_UNMAPPED",
                f"环境 {env_code} 未登记 db_name，拒绝用固定库名兜底",
                task_level=True,
            )
        env_project = binding.get("env_project_id")
        project = binding.get("project_id")
        if env_project is not None and project is not None and int(env_project) != int(project):
            # 环境池里 project_id 为 NULL 的是共享环境（acquire 的 scope 也这么认），放行。
            raise Fault(
                "DATASOURCE_ENV_UNMAPPED",
                f"环境 {env_code} 不属于当前项目（project_id={project}），拒绝跨项目连库",
                task_level=True,
            )
        bound = {**config, "database": db_name, "env_code": env_code, "db_name": db_name}
        self.evidence["db_env"] = {"env_code": env_code, "database": db_name}
        return bound

    def _expand(self, text):
        """把 `$NAME` 换成运行变量的值（严格：未知变量直接失败）。

        只服务「断言右值」这一类场景（`expect: ["marker=$ENV_MARKER"]`）。为什么要单开一条语法：
        步骤参数中的 `${NAME}` 由 substitute 处理。这里还要展开 SQL 等文本中的 $NAME，
        例如本次运行租用的环境名。`$$` 表示字面量美元符号。
        """
        def one(match):
            """正则替换的回调。每匹配一个变量名，就取出本次运行对应的值。"""
            name = match.group(1)
            if name not in self.variables:
                raise Fault("VARIABLE_MISSING", f"运行变量未定义：{name}")
            return str(self.variables[name])

        return RUNTIME_REF.sub(one, text).replace("$$", "$")

    def _bindings(self, params):
        """把 ["CODE=LOAN_CODE"] 变成 {"CODE": 变量值}。

        变量不存在就报 VARIABLE_MISSING——传个 None 进 SQL 只会把错误推到更难查的地方。
        """
        result = {}
        # 每个配置项写成“参数名=变量名”。partition 只切第一个等号，保留两侧各自的含义。
        for item in params.get("params") or []:
            left, _, right = item.partition("=")
            name, source = left.strip(), right.strip()
            if source not in self.variables:
                raise Fault("VARIABLE_MISSING", f"运行变量未定义：{source}")
            result[name] = self.variables[source]
        return result

    def _dig(self, payload, path):
        """按点号取值：code / data.total / rows.0.loanCode。取不到返回 None。"""
        current = payload
        for part in str(path).split("."):
            if isinstance(current, dict):
                if part not in current:
                    return None
                current = current[part]
            elif isinstance(current, list):
                try:
                    current = current[int(part)]
                except (ValueError, IndexError):
                    return None
            else:
                return None
        return current

    def _body_of(self, entry):
        """读响应体。读不到返回 None，由调用方报明确错误码。"""
        if "body" in entry:
            return entry["body"]
        response = entry.get("response")
        if response is None:
            return None
        try:
            text = response.text()
        except Exception:
            return None
        entry["body"] = text[:4000]
        return entry["body"]
    # endregion

    # region 关键字管理 · 接口请求、重复提交与响应断言
    def _send_request(self, method, url, body, headers):
        """在页面上下文里发一次同源请求，返回 {status, text, json} 或 {error}。

        走页面而不是独立 HTTP 客户端：cookie 天然带上，origin 白名单天然生效，
        不需要在平台里再维护一套 token。
        """
        payload = None
        if body:
            try:
                payload = json.loads(body)
            except ValueError:
                raise Fault("REQUEST_BODY_INVALID", "请求体必须是一段合法 JSON") from None
        return self.page.evaluate(
            """async ({method, url, body, headers}) => {
                const init = {method, headers: {"Accept": "application/json"}, credentials: "same-origin"};
                // fetch 不走 axios 的请求拦截器，token 得自己挂。
                // RuoYi 把 JWT 放在 cookie 里，header 要的是 "Bearer <jwt>"；
                // 找不到就交给调用方显式给（headers 参数）。
                const matched = document.cookie.match(
                    /(?:^|;\\s*)(?:Admin-Token|token|access_token)=([^;]+)/i
                );
                if (matched) {
                    init.headers["Authorization"] = "Bearer " + decodeURIComponent(matched[1]);
                }
                for (const item of headers || []) {
                    const at = item.indexOf("=");
                    if (at > 0) init.headers[item.slice(0, at).trim()] = item.slice(at + 1).trim();
                }
                if (body !== null) {
                    init.headers["Content-Type"] = "application/json";
                    init.body = JSON.stringify(body);
                }
                try {
                    const response = await fetch(url, init);
                    const text = await response.text();
                    let parsed = null;
                    try { parsed = JSON.parse(text); } catch (error) {}
                    return {status: response.status, text: text.slice(0, 4000), json: parsed};
                } catch (error) {
                    return {error: String(error)};
                }
            }""",
            {"method": method, "url": url, "body": payload, "headers": headers or []},
        )

    # 关键字管理 · 发送请求 REQUEST
    def request(self, step, budget):
        """以当前登录态发一次同源请求，结果进变量。"""
        params = step["params"]
        result = self._send_request(
            params["method"], params["url"], params.get("body"), params.get("headers")
        )
        if result.get("error"):
            raise Fault("REQUEST_FAILED", f"请求未能发出：{result['error']}", self.evidence)
        name = params["var"]
        # 将响应内容和状态码分开保存。收到响应只表示请求返回了，还要根据业务期望判断是否成功。
        value = result.get("json")
        # 统一存成 JSON 文本：${VAR} 替换时只会变成字符串，存对象会被 str() 成 Python 字面量
        self.variables[name] = json.dumps(
            value if value is not None else result.get("text", ""), ensure_ascii=False
        )
        self.variables[name + "_STATUS"] = result["status"]
        self.evidence["request"] = {
            "method": params["method"],
            "url": params["url"],
            "status": result["status"],
            "var": name,
            "body": (result.get("text") or "")[:500],
        }

    # 关键字管理 · 重复请求 REPEAT_REQUEST
    def repeat_request(self, step, budget):
        """同一请求连发 N 次，按"成功了几次"判定幂等。

        为什么要它：A 有 32 个写接口没有 `@RepeatSubmit`，而它们几乎全是状态迁移动作
        （审批、完成、取消、关闭）。点两次会怎样，只有真发两次才知道——第二次如果也返回成功，
        库里就可能多出一条审批记录或一次多余的状态迁移。
        """
        params = step["params"]
        times = int(params["times"])
        interval = int(params.get("interval_ms") or 0)
        success_path = params.get("success_path")
        success_value = params.get("success_value")
        expected = params.get("expect_success")

        rounds = []
        # 按配置的次数逐次执行。轮次之间的间隔也要计入当前步骤预算。
        for index in range(times):
            if index and interval:
                budget.pause(interval)
            result = self._send_request(
                params["method"], params["url"], params.get("body"), params.get("headers")
            )
            rounds.append(result)

        def successful(item):
            """判断一轮请求是否达到配置的成功条件，供下方统计成功次数。"""
            if item.get("error"):
                return False
            # 指定业务字段时优先按字段判断；没有配置字段时才按 HTTP 2xx 统计成功次数。
            if success_path:
                return str(self._dig(item.get("json") or {}, success_path)) == str(success_value)
            return 200 <= int(item.get("status") or 0) < 300

        successes = sum(1 for item in rounds if successful(item))
        name = params["var"]
        self.variables[name] = json.dumps(
            [
                {
                    "status": item.get("status"),
                    "body": (item.get("text") or item.get("error") or "")[:300],
                }
                for item in rounds
            ],
            ensure_ascii=False,
        )
        self.variables[name + "_SUCCESS"] = successes
        self.evidence["repeat"] = {
            "method": params["method"],
            "url": params["url"],
            "times": times,
            "successes": successes,
            "expected": expected,
            "rounds": [
                {"status": item.get("status"), "success": successful(item)} for item in rounds
            ],
        }
        if expected is not None and successes != int(expected):
            raise Fault(
                "REPEAT_NOT_IDEMPOTENT",
                f"连发 {times} 次，期望成功 {expected} 次，实际 {successes} 次",
                self.evidence,
            )

    # 关键字管理 · 响应断言 ASSERT_RESPONSE
    def assert_response(self, step, budget):
        """检查当前会话已收到的响应。按地址片段和可选请求方法筛选，使用最后一条匹配记录。"""
        params = step["params"]
        needle = params["url_contains"]
        method = params.get("method")
        wait_ms = min(int(params.get("within_ms") or 0), budget.remaining())
        deadline = time.monotonic() + wait_ms / 1000
        entry = None
        while True:
            matched = [
                item
                for item in self.responses
                if needle in item["url"] and (method is None or item["method"] == method)
            ]
            # 如果还没有匹配项，在允许的时间内继续观察。此处不重新发送业务请求。
            if matched:
                entry = matched[-1]
                break
            if time.monotonic() >= deadline:
                raise Fault(
                    "RESPONSE_NOT_FOUND",
                    f"没有等到包含 {needle} 的响应",
                    {**self.evidence, "responses": [item["url"] for item in list(self.responses)[-10:]]},
                )
            budget.pause(100)

        evidence = {
            "url": entry["url"],
            "method": entry["method"],
            "status": entry["status"],
        }
        if "status" in params and entry["status"] != params["status"]:
            raise Fault(
                "RESPONSE_STATUS_MISMATCH",
                f"HTTP 状态期望 {params['status']}，实际 {entry['status']}",
                {**self.evidence, "response": evidence},
            )
        # 只有配置正文路径时才读取并解析 JSON，例如用 data.total 检查某个数字。
        if "body_path" in params:
            text = self._body_of(entry)
            if text is None:
                raise Fault("RESPONSE_BODY_UNAVAILABLE", "响应体已不可读（页面已导航或浏览器丢弃了 body）")
            try:
                payload = json.loads(text)
            except ValueError:
                raise Fault("RESPONSE_NOT_JSON", f"响应体不是 JSON：{text[:200]}") from None
            actual = self._dig(payload, params["body_path"])
            expected = params.get("equals", "")
            evidence["body_path"] = params["body_path"]
            evidence["actual"] = actual
            evidence["expected"] = expected
            if str(actual) != str(expected):
                raise Fault(
                    "RESPONSE_VALUE_MISMATCH",
                    f"{params['body_path']} 期望 {expected}，实际 {actual}",
                    {**self.evidence, "response": evidence},
                )
        self.evidence["response"] = evidence
    # endregion

    # region 关键字管理 · 数据库断言与测试数据选取
    def _db_expect(self, rows, params):
        """可同时核对总行数和首行字段。返回布尔值以及不满足预期的具体原因。"""
        expected_rows = params.get("expect_rows")
        if expected_rows is not None and len(rows) != int(expected_rows):
            return False, f"期望 {expected_rows} 行，实际 {len(rows)} 行"
        for item in params.get("expect") or []:
            left, _, right = item.partition("=")
            field, want = left.strip(), self._expand(right.strip())
            if not rows:
                return False, f"没有结果行，无法比对 {field}"
            actual = rows[0].get(field)
            if str(actual) != want:
                return False, f"{field} 期望 {want}，实际 {actual}"
        return True, ""

    # 关键字管理 · 数据库断言 ASSERT_DB
    def assert_db(self, step, budget):
        """读取冻结的数据源配置并按当前环境核对结果。普通查询可等待数据落地，规则组单独处理。"""
        params = step["params"]
        config = self._datasource(step)
        password = self.secret_resolver(config["secret_id"])
        if params.get("invariants"):
            return self._assert_invariants(step, budget, config, password)
        if not params.get("sql"):
            raise Fault("ASSERT_DB_EMPTY", "ASSERT_DB 需要 sql，或把 invariants 设为 true")
        bindings = self._bindings(params)

        # within_ms 是本次允许等待数据变化的窗口，不能超过步骤剩余预算。
        wait_ms = min(int(params.get("within_ms") or 0), budget.remaining())
        deadline = time.monotonic() + wait_ms / 1000
        attempts = 0
        while True:
            attempts += 1
            try:
                rows = datasource.query(
                    config, password, params["sql"], bindings, timeout_ms=config["timeout_ms"]
                )
            except datasource.DatasourceError as exc:
                raise Fault(exc.code, str(exc), self.evidence) from None
            ok, detail = self._db_expect(rows, params)
            if ok:
                break
            if time.monotonic() >= deadline:
                raise Fault(
                    "DB_ASSERT_MISMATCH",
                    detail,
                    {
                        **self.evidence,
                        "db": {
                            "sql": params["sql"],
                            "rows": rows[:5],
                            "attempts": attempts,
                            "database": config["database"],
                            "env_code": config.get("env_code"),
                        },
                    },
                )
            budget.pause(200)
        self.evidence["db"] = {
            "sql": params["sql"],
            "rows": rows[:5],
            "attempts": attempts,
            # 证据里留下"这次连的是哪个库"：报告与终局核对都靠它，不靠人回忆。
            "database": config["database"],
            "env_code": config.get("env_code"),
        }

    def _assert_invariants(self, step, budget, config, password):
        """逐条检查业务不变量，即每次执行后都应成立的规则。汇总不符合预期的行数。"""
        items = step.get("invariants") or []
        if not items:
            raise Fault("INVARIANTS_EMPTY", "项目 Profile 没有配置不变量")
        failures = []
        for item in items:
            try:
                rows = datasource.query(
                    config, password, item.get("sql") or "", {}, timeout_ms=config["timeout_ms"]
                )
            except datasource.DatasourceError as exc:
                failures.append({"code": item.get("code"), "error": str(exc)})
                continue
            expected = int(item.get("expect_rows") or 0)
            if len(rows) != expected:
                failures.append(
                    {
                        "code": item.get("code"),
                        "title": item.get("title"),
                        "expected": expected,
                        "actual": len(rows),
                        "sample": rows[:2],
                    }
                )
        if failures:
            raise Fault(
                "INVARIANT_FAILED",
                f"{len(failures)}/{len(items)} 条不变量不成立",
                {**self.evidence, "invariants": failures},
            )
        self.evidence["invariants"] = {
            "checked": len(items),
            "failed": 0,
            "database": config["database"],
            "env_code": config.get("env_code"),
        }

    # 关键字管理 · 按条件选取数据 PICK_DATA
    def pick_data(self, step, budget):
        """按已有配置选取测试数据，把首行指定列保存为变量。没有候选数据时按跳过处理。"""
        params = step["params"]
        config = self._datasource(step)
        password = self.secret_resolver(config["secret_id"])
        bindings = self._bindings(params)
        try:
            rows = datasource.query(
                config, password, params["sql"], bindings, timeout_ms=config["timeout_ms"]
            )
        except datasource.DatasourceError as exc:
            raise Fault(exc.code, str(exc), self.evidence) from None
        if not rows:
            raise Fault(
                "PICK_DATA_EMPTY",
                "没有满足条件的数据，请检查数据准备或环境快照",
                {
                    **self.evidence,
                    "db": {
                        "sql": params["sql"],
                        "database": config["database"],
                        "env_code": config.get("env_code"),
                    },
                },
                # 挑不到样本是环境的责任，不是平台坏了：记 SKIPPED，让报告能把
                # "这条链路在当前快照上没法跑"和"这条链路跑坏了"分开。
                skip=True,
            )
        # 结果里可能有多行。下面按映射关系从第一行取列，每个变量名对应一个字段值。
        row = rows[0]
        picked = {}
        for item in params["into"]:
            left, _, right = item.partition("=")
            var, column = left.strip(), right.strip()
            if column not in row:
                raise Fault(
                    "PICK_DATA_COLUMN_UNKNOWN",
                    f"结果里没有列 {column}，实际列：{'、'.join(row)}",
                )
            self.variables[var] = row[column]
            picked[var] = row[column]
        self.evidence["pick"] = {
            "sql": params["sql"],
            "picked": picked,
            "rows": len(rows),
            "database": config["database"],
            "env_code": config.get("env_code"),
        }
    # endregion

    # region 关键字管理 · 页面导航 OPEN_PAGE 与角色登录
    def open_page(self, step, budget):
        """OPEN_PAGE 使用已冻结的页面路径，OPEN 使用步骤参数中的路径。两者都校验允许来源。"""
        page = step.get("page") or {}
        target = allowed_url(page.get("path", "/"), self.env)
        self.page.goto(target, wait_until="domcontentloaded", timeout=budget.remaining())

    def _reset_session(self):
        """切身份前把当前会话拆干净。

        RuoYi 的 token 存在 cookie 里，前端还有一层路由守卫：已登录访问 /login
        会被弹回首页，于是"填表登录"永远失败。所以换人时不能只点退出，
        必须清 cookie + storage 再导航——退出接口失败也不会串号。
        """
        try:
            self.page.context.clear_cookies()
        except Exception:
            pass
        try:
            self.page.evaluate(
                "() => { try { localStorage.clear(); sessionStorage.clear(); } catch (e) {} }"
            )
        except Exception:
            pass

    # 关键字管理 · 按角色登录 LOGIN
    def login(self, step, budget):
        """按项目配置验证登录成功路径或旧版成功元素后才记录身份。
        这里的角色属于被测应用，和操作测试平台的管理员、测试人员分开。"""
        cfg = step.get("login") or {}
        role = cfg.get("role")
        switched = False
        # 同一会话已经登录过其他角色时，先清理原身份，再访问登录页，避免复用旧身份。
        if self.current_role is not None and self.current_role != role:
            if not cfg.get("page_path"):
                raise Fault(
                    "LOGIN_SWITCH_UNSUPPORTED",
                    "项目 Profile 未配置登录页路径，无法在同一用例内切换身份",
                )
            self._reset_session()
            switched = True
        if cfg.get("page_path"):
            target = allowed_url(cfg["page_path"], self.env)
            # 切过身份必须重新导航；同一角色则只在路径不同时导航，免得白刷一次 SPA
            if switched or urlsplit(self.page.url)[:3] != urlsplit(target)[:3]:
                self.page.goto(target, wait_until="domcontentloaded", timeout=budget.remaining())

        paths_login = "success_path" in cfg
        controls = cfg
        if paths_login:
            # 固定 RuoYi 表单，不接受来自快照的自定义选择器。
            controls = {
                key: {"id": None, "name": name, "locator_type": "css",
                      "locator_value": ".login-form " + selector}
                for key, name, selector in (
                    ("username", "账号", 'input[placeholder="账号"]'),
                    ("password", "密码", 'input[placeholder="密码"]'),
                    ("submit", "登录", "button"),
                )
            }
        # 填写前才解析凭据引用，执行证据和日志中只保留引用信息。
        username = self.secret_resolver(cfg["username_secret"]["id"])
        password = self.secret_resolver(cfg["password_secret"]["id"])
        for element, value in ((controls["username"], username), (controls["password"], password)):
            loc = self.unique(element, budget)
            if not loc.is_enabled() or not loc.is_editable():
                raise Fault("ELEMENT_NOT_ACTIONABLE", "登录输入框不可编辑", self.evidence)
            loc.fill(value, timeout=budget.remaining())
        submit = self.unique(controls["submit"], budget)
        if not submit.is_enabled():
            raise Fault("ELEMENT_NOT_ACTIONABLE", "登录提交按钮不可用", self.evidence)
        submit.click(timeout=budget.remaining())

        if paths_login:
            target = allowed_url(cfg["success_path"], self.env)
            expected = urlsplit(target)
            try:
                self.page.wait_for_url(
                    lambda url: urlsplit(url).scheme in {"http", "https"}
                    and origin(url) == origin(target)
                    and urlsplit(url).path.rstrip("/") == expected.path.rstrip("/"),
                    wait_until="domcontentloaded",
                    timeout=budget.remaining(),
                )
            except PlaywrightTimeout:
                if self.navigation_blocked:
                    raise
                raise Fault(
                    "LOGIN_PATH_MISMATCH", f"登录后未到达 {expected.path}，请核对账号和成功路径", self.evidence
                ) from None
            self.evidence["success_path"] = expected.path
        else:
            self.unique(cfg["success"], budget, visible=True)
        self.current_role = role
        self.evidence["login"] = {"role": role, "switched": switched, "submitted": True}
    # endregion

    # region 关键字管理 · 关键字分发与单步执行
    # 例如 CLICK 对应 Engine.click。操作参数来自 step["params"]，目标控件来自 step["element"]，定位过程由 unique 和 find 负责。
    # 测试关键字目录管理只配置已注册的动作。OPEN、CLICK、INPUT、WAIT、SELECT、ASSERT 等操作分别映射到对应方法。
    # execute 按步骤中的 keyword_code 查找方法，所有动作共用 step 和 budget，参数结构见 KEYWORD_SCHEMAS。
    EXECUTORS = {
        "OPEN": open,                  # 导航到项目允许来源内的路径
        "OPEN_PAGE": open_page,        # 读页面快照路径，等 DOMContentLoaded，业务就绪另行校验
        "LOGIN": login,                # 按项目配置的角色登录，必要时切换身份
        "CLICK": click,                # 唯一可见 + 等可用 + 只点一次
        "INPUT": input,                # 唯一可见 + 可编辑 + 清空后填入（支持凭据引用）
        "WAIT": wait,                  # 固定/加载状态/条件三种等待，全部受步骤预算约束
        "SELECT": select,              # 下拉框选值（原生 select 与组件库弹层两种实现）
        "ASSERT": assertion,           # 断言可见性、文本、输入值、数值、数量或地址等
        "EXTRACT": extract,            # 从页面取数据存进变量，供后续步骤使用
        "HOVER": hover,                # 悬停，用于触发 hover 才出现的菜单/提示
        "SCROLL": scroll,              # 滚动到元素或滚动一段距离（虚拟列表必需）
        "UPLOAD": upload,              # 给 file input 设置文件（路径限定在上传根目录内）
        "FRAME": frame,                # 切进 iframe 继续操作，或切回主文档
        # 作用域：进入弹窗 / 抽屉 / 表格行，或回到整页
        "SCOPE": enter_scope,
        "WAIT_NETWORK": wait_network,  # 等网络空闲或匹配的响应
        # B1：接口断言、主动请求、库断言、数据准备
        "REQUEST": request,
        "ASSERT_RESPONSE": assert_response,
        "ASSERT_DB": assert_db,
        "PICK_DATA": pick_data,
        # B2：幂等
        "REPEAT_REQUEST": repeat_request,
    }

    # 关键字管理 · 执行单个步骤
    def execute(self, step, default_timeout):
        """单步关键字执行主入口：变量替换 → 版本核验 → 多角色会话切换 → 参数 Schema 校验 → 前置状态 → 关键字分派 → 来源白名单检查 → 后置状态。"""
        # 各步骤独立记录证据，避免当前动作失败时显示上一步的定位结果。
        self.evidence = {}

        # 仅替换本次调用的参数。保留原始快照中的变量名，供历史报告复核。
        step = {**step, "params": self.substitute(step.get("params") or {})}

        # 不支持的快照版本无法可靠重放，按任务级错误处理。
        if step.get("keyword_version") not in (1, 2):
            raise Fault("UNSUPPORTED_SNAPSHOT_VERSION", "不支持该关键字执行版本", task_level=True)

        # 会话名区分登录态。执行多角色用例时，切回已有会话就能继续使用对应角色的页面和响应记录。
        session = step.get("session") or "default"
        if session not in self._sessions:
            self.open_session(session)
        self.switch_session(session)

        # 变量替换后再次按关键字校验，防止实际运行值超出参数约束。
        try:
            check_schema(step["params"], KEYWORD_SCHEMAS[step["keyword_code"]])
        except Exception:
            raise Fault("INVALID_SNAPSHOT", "步骤快照参数不符合执行 Schema", task_level=True) from None

        # 步骤超时可单独覆盖默认值，整条任务的截止时刻始终有效。
        budget = Budget(step.get("timeout_ms") or default_timeout, self.task_deadline, self.guard)

        try:
            # 前置状态未满足时不能发出点击或提交等业务操作。
            self.check_state(step.get("precondition"), budget, "precondition")

            # 关键字管理 · 按操作编码分派
            # EXECUTORS 存放类中定义的函数。取出函数后显式传入当前引擎 self、步骤 step 和剩余时间预算 budget。
            self.EXECUTORS[step["keyword_code"]](self, step, budget)
            self.evidence["session"] = session

            # 操作可能触发重定向，检查实际落地地址以及导航期间记录的拦截标志。
            if self.navigation_blocked or origin(self.page.url) not in self.env["allowed_origins"]:
                raise Fault("ORIGIN_NOT_ALLOWED", "导航超出允许来源，已阻止")

            # 动作成功后继续检查预期页面状态，避免把一次成功点击直接当成业务完成。
            self.check_state(step.get("expected_state"), budget, "postcondition")
            return self.evidence

        # 将底层 Playwright 超时或连接断开异常统一映射为平台标准错误码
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
    # endregion


