"""页面元素自动扫描与交互式点选拾取服务（element_capture.py）。

职责概述：
1. 整页自动扫描（scan）：按指定业务角色（role）登录被测系统并打开目标页面，注入采集脚本抓取交互控件，
   生成主备定位器链（data-testid / 稳定 id / 文本 / 结构 CSS），并通过 LocatorAdapter 实测校验唯一性与可见性。
2. 交互式点选拾取（_PickSession / pick_*）：在独立后台线程中拉起有头浏览器窗口，支持测试人员手动打开弹窗/抽屉后悬浮高亮并点击拾取目标元素，或一键采集当前弹窗全部表单控件。
3. 幂等导入（apply）：将勾选确认的候选元素按页面内名称幂等写入 Element 与 ElementLocator 表。
"""

from __future__ import annotations

import queue
import threading
import time
import uuid

from .errors import AppError
from .models import Element, ElementLocator, Page, db, now
from .probe import _environment as environment_of
from .probe import _secret_resolver as secret_by_id
from .validation import allowed_url, freeze_login, validate_element
from .worker.adapters import LocatorAdapter
from .worker.engine import Engine, Fault
from .worker.verification import browser_page

MAX_CANDIDATES = 500
# 45 秒不是随手写的：被测前端跑在 Vite dev server 上，冷启动第一次访问要现场编译
# 几十个模块，实测登录成功用了 ~25 秒。按 20 秒给预算会把"机器刚重启"记成"登录坏了"。
DEFAULT_TIMEOUT_MS = 45000
SCAN_BUDGET_MS = 180000
# 点选会话的空闲上限：窗口开着没人点，半小时后自己收掉，别留一个占着浏览器的孤儿进程。
PICK_IDLE_SECONDS = 1800
# 注入脚本最多回传的原始条目：一页 300 个表格行就 300 条，再多也没有意义。
CAPTURE_LIMIT = 600


# 注入被测页面的整页批量采集脚本：优先收集所有带 data-testid 的节点（若是组件外层容器则记录内层 input/textarea），
# 再补充收集主页面可见且不位于表格重复行内的常规交互控件（按钮、链接、输入框、下拉框、日期控件）。
CAPTURE_JS = r"""
() => {
  const LIMIT = """ + str(CAPTURE_LIMIT) + r""";
  const out = [];
  const clean = (s, n) => String(s == null ? '' : s).replace(/\s+/g, ' ').trim().slice(0, n || 60);
  const style = (el) => { try { return window.getComputedStyle(el); } catch (e) { return null; } };
  const visible = (el) => {
    const st = style(el);
    if (!st || st.display === 'none' || st.visibility === 'hidden' || st.opacity === '0') return false;
    const r = el.getBoundingClientRect();
    return r.width > 2 && r.height > 2;
  };
  const labelOf = (el) => {
    const tag = el.tagName;
    const aria = clean(el.getAttribute('aria-label'));
    if (aria) return aria;
    const isField = tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT';
    const ph = clean(el.getAttribute('placeholder'));
    if (isField && ph) return ph;
    const txt = clean(el.innerText || el.textContent);
    if (txt) return txt;
    if (isField) return clean(el.value);
    return clean(el.getAttribute('title'));
  };
  const dialogOf = (el) => {
    const d = el.closest('.el-dialog, .el-drawer, .el-message-box, .el-overlay, [role="dialog"]');
    if (!d) return null;
    const t = d.querySelector('.el-dialog__title, .el-drawer__title, .el-message-box__title');
    return clean(t ? t.textContent : d.className);
  };
  const inRow = (el) => !!el.closest('.el-table__row, tbody tr');
  const innerField = (el) => {
    if (['INPUT', 'TEXTAREA', 'SELECT'].indexOf(el.tagName) >= 0) return null;
    const f = el.querySelector('input:not([type=hidden]), textarea');
    if (!f) return null;
    return {tag: f.tagName.toLowerCase(), type: clean(f.getAttribute('type'), 20).toLowerCase()};
  };
  const classes = (el) => {
    const raw = el.className;
    if (typeof raw !== 'string') return [];
    return raw.split(/\s+/).filter(Boolean).slice(0, 8);
  };
  const record = (el, testid) => {
    if (out.length >= LIMIT) return;
    out.push({
      testid: testid || null,
      tag: el.tagName.toLowerCase(),
      type: clean(el.getAttribute('type'), 24).toLowerCase(),
      role: el.getAttribute('role'),
      id_attr: el.getAttribute('id'),
      classes: classes(el),
      label: labelOf(el),
      visible: visible(el),
      in_dialog: dialogOf(el),
      in_row: inRow(el),
      inner_field: innerField(el),
      disabled: el.hasAttribute('disabled') || el.getAttribute('aria-disabled') === 'true'
    });
  };
  document.querySelectorAll('[data-testid]').forEach((el) => record(el, el.getAttribute('data-testid')));
  // 没有 testid 的可交互元素：排除表格行内（那类要靠 SCOPE 行作用域）和弹窗内的重复项，
  // 按「标签 + 文本 + class」去重——一页里同一个图标按钮出现 5 次只算 1 条。
  const QUERY = 'button, a[role="button"], a.el-button, input:not([type=hidden]), textarea, select, .el-select, .el-date-editor';
  const seen = Object.create(null);
  document.querySelectorAll(QUERY).forEach((el) => {
    if (el.hasAttribute('data-testid')) return;
    if (!visible(el)) return;
    if (inRow(el) || dialogOf(el)) return;
    const key = el.tagName + '|' + labelOf(el) + '|' + classes(el).join('.');
    if (seen[key]) return;
    seen[key] = 1;
    record(el, null);
  });
  return out;
}
"""

# 点选器注入：hover 高亮 + 点击捕获。用 capture 阶段拦，避免被测页自己的 handler 先跳走。
PICK_JS = r"""
() => {
  if (window.__lcsPickInstalled) return true;
  window.__lcsPickInstalled = true;
  window.__lcsPicked = null;
  const style = document.createElement('style');
  style.textContent = '.lcs-pick-hl{outline:2px solid #f59e0b !important;outline-offset:1px !important;cursor:crosshair !important;}';
  document.documentElement.appendChild(style);
  let last = null;
  const clean = (s) => String(s == null ? '' : s).replace(/\s+/g, ' ').trim().slice(0, 60);
  document.addEventListener('mouseover', (e) => {
    if (last && last !== e.target) last.classList.remove('lcs-pick-hl');
    last = e.target;
    if (last && last.classList) last.classList.add('lcs-pick-hl');
  }, true);
  document.addEventListener('click', (e) => {
    const el = e.target;
    if (!el || !el.tagName) return;
    const inner = (el.querySelector && el.querySelector('input:not([type=hidden]), textarea')) || null;
    const dlg = el.closest('.el-dialog, .el-drawer, .el-message-box, .el-overlay, [role="dialog"]');
    window.__lcsPicked = {
      testid: el.getAttribute ? el.getAttribute('data-testid') : null,
      tag: el.tagName.toLowerCase(),
      type: clean(el.getAttribute && el.getAttribute('type')).toLowerCase(),
      id_attr: el.getAttribute ? el.getAttribute('id') : null,
      classes: (el.className && typeof el.className === 'string') ? el.className.split(/\s+/).filter(Boolean).slice(0, 8) : [],
      label: clean(el.getAttribute && el.getAttribute('aria-label') || el.getAttribute && el.getAttribute('placeholder') || el.innerText || el.textContent || el.value),
      in_dialog: dlg ? clean((dlg.querySelector('.el-dialog__title') || {}).textContent || dlg.className) : null,
      in_row: !!el.closest('.el-table__row, tbody tr'),
      inner_field: inner ? {tag: inner.tagName.toLowerCase(), type: clean(inner.getAttribute('type')).toLowerCase()} : null,
      picked_at: Date.now()
    };
    if (last && last.classList) last.classList.remove('lcs-pick-hl');
  }, true);
  return true;
}
"""


# ---------------------------------------------------------------------------
# 控件类型推断与允许操作
# ---------------------------------------------------------------------------

# 这张表来自 design-v2 §1.4，落到 `ElementInput.control_type` 的合法取值上。
# 设计稿里的 `other` 在模型里不存在，最接近的是 `text`（只读容器：可等、可断言、可悬停）。
ACTIONS = {
    "input": ["INPUT", "CLICK", "WAIT", "ASSERT", "EXTRACT", "HOVER", "SCROLL"],
    "file": ["UPLOAD", "WAIT", "ASSERT"],
    "textarea": ["INPUT", "CLICK", "WAIT", "ASSERT", "EXTRACT", "HOVER", "SCROLL"],
    "select": ["SELECT", "CLICK", "WAIT", "ASSERT", "HOVER"],
    "button": ["CLICK", "WAIT", "ASSERT", "HOVER"],
    "link": ["CLICK", "WAIT", "ASSERT", "HOVER", "EXTRACT"],
    "text": ["WAIT", "ASSERT", "EXTRACT", "HOVER", "SCROLL", "CLICK"],
}


# 只有"长得像表单字段"的容器才值得下钻到内层输入框。这一条是实测出来的：
# `data-testid` 落在 `el-date-editor` / `el-input` 外层时，动作必须打在内层 `<input>` 上，
# 否则 INPUT 会落在一个 div 上；但同一条规则套到 `.app-container` 上就会把整页判成输入框
# （第一次扫 /asset/device，`device-page` 就是这么被识别成 input 的）。
FIELD_WRAPPERS = {
    "el-input",
    "el-textarea",
    "el-date-editor",
    "el-autocomplete",
    "el-cascader",
    "el-input-number",
    "el-input__wrapper",
}


# region 界面元素 · 控件分类、可用动作与候选命名
def control_type(item):
    """从标签 / type / class 推断控件类型。推断错的允许导入前手工改。"""
    tag = item.get("tag") or ""
    itype = (item.get("type") or "").lower()
    classes = item.get("classes") or []
    inner = item.get("inner_field") or {}

    if "el-select" in classes:
        return "element_select"
    if tag == "select":
        return "native_select"
    if "el-date-editor" in classes:
        # 日期选择器是 div 包 input：动作要落在内层输入框上。
        return "input"
    if tag == "textarea":
        return "textarea"
    if itype == "file":
        return "input"
    if tag == "button" or item.get("role") == "button" or "el-button" in classes:
        return "button"
    if tag == "a":
        return "link"
    if tag == "input":
        return "textarea" if itype == "textarea" else "input"
    if FIELD_WRAPPERS & set(classes) and inner.get("tag") in {"input", "textarea"}:
        return "input" if inner["tag"] == "input" else "textarea"
    return "text"


def allowed_actions(item, kind):
    if kind == "input" and (item.get("type") or "").lower() == "file":
        return list(ACTIONS["file"])
    if kind in {"native_select", "element_select"}:
        return list(ACTIONS["select"])
    if kind == "textarea":
        return list(ACTIONS["textarea"])
    return list(ACTIONS[kind if kind in ACTIONS else "text"])


# ---------------------------------------------------------------------------
# 候选生成与校验
# ---------------------------------------------------------------------------

def _escape(value):
    return str(value).replace("\\", "\\\\").replace('"', '\\"')


def _locator_count(adapter, kind, value):
    """用执行器同一个适配器去数一遍——扫描器说"唯一"，执行时就必须是唯一的。"""
    try:
        loc = adapter.locate({"locator_type": kind, "locator_value": value})
        count = loc.count()
        visible = loc.is_visible() if count == 1 else False
        return count, bool(visible)
    except Exception:
        return 0, False


def _name_of(item, index):
    if item.get("testid"):
        return str(item["testid"])[:120]
    label = (item.get("label") or "").strip()
    tag = item.get("tag") or "el"
    base = f"{tag}-{label}" if label else f"{tag}-{index}"
    return base[:120]


def _key_of(page_key, name):
    """element_key 只允许 `a.b_c` 形状（`KEY_PATTERN`），testid 里的 `-` 要换成 `_`。

    只收 ASCII：`str.isalnum()` 对中文也返回 True，而库里 `element_key` 的约束是
    `^[a-z][a-z0-9_]*(\\.[a-z][a-z0-9_]*)*$`。不挡掉中文，会生成
    `basic.category.div_全部` 这种 key，扫描看起来成功、导入时整批
    `VALIDATION_ERROR: string_pattern_mismatch` 被拒——表现为"扫到了但一条也进不去"。
    """
    raw = (name or "").strip().lower().replace("-", "_").replace(" ", "_")
    if any(ord(ch) > 127 for ch in raw):
        # 名字里带中文（"搜索"/"全部类别"）：剥掉中文只剩 "button"/"div"，
        # 一页上会有好几个同名的 key，导入时撞唯一索引报 409。
        # 交给调用方用 `tag_index` 兜底，至少唯一、且能一眼看出是第几个采集项。
        return None
    raw = "".join(ch for ch in raw if ch.isascii() and (ch.isalnum() or ch == "_"))
    raw = raw.strip("_")
    if not raw or not raw[0].isalpha():
        return None
    key = f"{page_key}.{raw}" if page_key else raw
    return key[:128] if len(key) <= 128 else None
# endregion


# region 界面元素 · 主备定位生成、去重与页面验证
def _build(adapter, item, index, page_key, taken_keys):
    """一条原始采集记录 → 一条候选（含验证过的定位器）。"""
    kind = control_type(item)
    actions = allowed_actions(item, kind)
    testid = item.get("testid")
    label = (item.get("label") or "").strip()

    inner = item.get("inner_field") or {}
    # primary 是首选定位，fallbacks 保存通过页面检查的其他候选。执行时优先使用首选定位。
    primary = None
    fallbacks = []

    # 主定位：有 testid 就用它；容器包着输入框时下钻到内层，否则 INPUT 会落在 div 上。
    if testid:
        selector = '[data-testid="' + _escape(testid) + '"]'
        primary = {"kind": "css", "value": selector}
        if kind in {"input", "textarea"} and inner.get("tag") in {"input", "textarea"}:
            nested = selector + " " + inner["tag"]
            count, visible = _locator_count(adapter, "css", nested)
            if count == 1 and visible:
                primary = {"kind": "css", "value": nested}

    # 备用 1：稳定的 id（框架生成的 el-id-* 每轮都变，绝不进定位器）
    id_attr = item.get("id_attr") or ""
    if id_attr and not id_attr.startswith("el-id-") and ":" not in id_attr:
        candidate = "#" + id_attr
        count, visible = _locator_count(adapter, "css", candidate)
        if count == 1 and visible:
            if primary is None:
                primary = {"kind": "css", "value": candidate}
            else:
                fallbacks.append({"priority": 2, "kind": "css", "value": candidate})

    # 备用 2：可见短文本（长文本命中率低，且容易随数据变化）
    if label and 1 <= len(label) <= 40 and (testid is None or kind in {"button", "link"}):
        count, visible = _locator_count(adapter, "text", label)
        if count == 1 and visible:
            if primary is None:
                primary = {"kind": "text", "value": label}
            else:
                fallbacks.append({"priority": 3, "kind": "text", "value": label})

    # 备用 3：结构性 css（标签 + 最多两个 class）
    classes = [c for c in (item.get("classes") or []) if c and not c.startswith("lcs-")][:2]
    if classes:
        selector = (item.get("tag") or "*") + "".join("." + c for c in classes)
        count, visible = _locator_count(adapter, "css", selector)
        if count == 1 and visible:
            if primary is None:
                primary = {"kind": "css", "value": selector}
            elif primary["value"] != selector and not any(f["value"] == selector for f in fallbacks):
                fallbacks.append({"priority": 4, "kind": "css", "value": selector})

    occurrences = int(item.get("occurrences") or 1)
    count, visible = (0, False)
    if primary:
        count, visible = _locator_count(adapter, primary["kind"], primary["value"])
    # 唯一 = 页面上只匹配一处。**可见性不参与"唯一"的判定**：弹窗里的表单元素
    # 在弹窗没打开时也是 `display:none`，但它们恰恰是写用例最需要的那批元素。
    unique = count == 1
    in_dialog = item.get("in_dialog")
    # 可导入 = 唯一，且（当前可见 或 在弹窗里）。执行时 Engine.unique 会等它变可见。
    selectable = bool(unique and (visible or in_dialog))

    name = _name_of(item, index)
    key = _key_of(page_key, name)
    if key is None:
        # 名字全是中文（"搜索"/"全部类别"）时，用 `tag_index` 兜底：
        # 空 key 会让这条候选在导入时被 schema 拒（或者落一个 NULL），
        # 而扫描器明明已经验证过它唯一可用。
        key = _key_of(page_key, f"{item.get('tag') or 'el'}_{index}")
    if key in taken_keys:
        key = None

    if primary is None:
        reason = "页面上找不到唯一的定位（可能藏在还没打开的弹窗里，用点选拾取）"
    elif not unique:
        reason = (
            f"定位在页面上匹配 {occurrences} 处（表格行内重复），执行时会 LOCATOR_NOT_UNIQUE；"
            "写用例时应配 SCOPE 行作用域"
        )
    elif not selectable:
        reason = "定位唯一但当前不可见（隐藏容器里的元素，打开它才能用）"
    elif item.get("in_row"):
        reason = "位于表格行内：定位唯一，但换一页数据就会失效；建议写用例时配 SCOPE"
    elif in_dialog:
        reason = f"在弹窗「{in_dialog}」里：写用例时要先 SCOPE dialog 再操作"
    else:
        reason = None

    return {
        "testid": testid,
        "name": name,
        "element_key": key,
        "label": label,
        "tag": item.get("tag"),
        "control_type": kind,
        "allowed_actions": actions,
        "locator_type": primary["kind"] if primary else None,
        "locator_value": primary["value"] if primary else None,
        "locators": fallbacks,
        "unique": unique,
        "visible": bool(visible),
        "selectable": selectable,
        "occurrences": occurrences,
        "in_dialog": in_dialog,
        "in_row": bool(item.get("in_row")),
        "disabled": bool(item.get("disabled")),
        "reason": reason,
    }


def _group(raw):
    """按 testid 分组：同一个 testid 出现 N 次是一条候选的 `occurrences=N`，不是 N 条候选。"""
    groups, order = {}, []
    for item in raw:
        testid = item.get("testid")
        if testid:
            if testid not in groups:
                groups[testid] = []
                order.append(testid)
            groups[testid].append(item)
    merged = []
    for testid in order:
        items = groups[testid]
        # 同一标记可能同时出现在隐藏副本和可见控件上。优先展示可见样本，保留实际出现次数。
        head = next((x for x in items if x.get("visible")), items[0])
        merged.append({**head, "occurrences": len(items)})
    for item in raw:
        if not item.get("testid"):
            merged.append({**item, "occurrences": 1})
    return merged


# 候选定位需要在页面上检查匹配情况，不能仅凭生成了选择器就认为可用。
def _verify(adapter, raw, page_row):
    # 元素键在项目范围内分配，跨页面扫描时也需避开已登记的键。
    taken = {
        row.element_key
        for row in db.session.scalars(
            db.select(Element).where(Element.project_id == page_row.project_id)
        ).all()
        if row.element_key
    }
    candidates, dropped = [], 0
    for index, item in enumerate(_group(raw)):
        built = _build(adapter, item, index, page_row.page_key, taken)
        if built["locator_type"] is None:
            # 连一条唯一且可见的定位都拼不出来：这种候选导入不了，列出来只是噪音。
            # 数量单独计数，让人知道"页面上还有很多没地址的东西"。
            dropped += 1
            continue
        candidates.append(built)
    return candidates, dropped
# endregion


# ---------------------------------------------------------------------------
# 会话：扫描（headless）与拾取（窗口）共用
# ---------------------------------------------------------------------------

# region 界面元素 · 按项目角色登录并扫描页面
def _page_row(project_id, page_id):
    row = db.session.get(Page, page_id)
    if row is None or row.project_id != project_id:
        raise AppError("NOT_FOUND", "页面不存在或不属于当前项目", 404)
    if not row.enabled:
        raise AppError("PAGE_DISABLED", "页面已停用，无法采集", 409)
    return row


def _login_step(project_id, role):
    """直接复用正式执行的登录快照——扫描器不能有自己的一套登录。

    `freeze_login` 会把 Profile 里的选择器解成完整元素、把凭据解成 secret_id，
    于是扫描器与正式运行看到的是同一份登录配置（`DECISIONS.md`：probe 的环境解析
    必须与正式运行一致，这条同样适用于采集）。
    """
    return {
        "step_no": 0,
        "keyword_code": "LOGIN",
        "keyword_version": 2,
        "params": {"role": role},
        "session": "default",
        "login": freeze_login(project_id, role),
    }


def _settle(page, timeout_ms=3000):
    try:
        page.wait_for_load_state("networkidle", timeout=timeout_ms)
    except Exception:
        # 带长轮询的页面永远不会"安静"，这不是错误；后面还等一次固定时间兜底。
        pass
    try:
        page.wait_for_timeout(300)
    except Exception:
        pass


# 整页自动扫描入口：复用正式执行引擎的 LOGIN 步骤以指定角色登录，导航至目标页面稳定后注入 CAPTURE_JS，
# 逐条在真实 DOM 上核验主备定位器唯一性，并对比当前页面已有元素标记新增或更新状态（只读预览，不直接落库）。
def scan(project_id, page_id, role, timeout_ms=None):
    """按指定业务角色登录并扫描目标页面，返回经唯一性校验的候选元素清单与统计摘要。"""
    page_row = _page_row(project_id, page_id)
    env = environment_of(project_id)
    step = _login_step(project_id, role)
    budget_ms = int(timeout_ms or DEFAULT_TIMEOUT_MS)
    deadline = time.monotonic() + SCAN_BUDGET_MS
    started = time.monotonic()
    target = allowed_url(page_row.path, env)

    try:
        with browser_page() as page:
            engine = Engine(
                page, env, lambda: None, deadline, secret_by_id, upload_root=None
            )
            engine.execute(step, budget_ms)
            page.goto(target, wait_until="domcontentloaded", timeout=budget_ms)
            _settle(page)
            raw = page.evaluate(CAPTURE_JS)
            adapter = LocatorAdapter(page)
            candidates, dropped = _verify(adapter, raw, page_row)
            final_url = page.url
    except Fault as fault:
        raise AppError(fault.code, fault.message, 409) from None
    except AppError:
        raise
    except Exception as exc:  # Playwright 的超时/导航失败都到这里
        raise AppError("SCAN_FAILED", f"扫描失败：{type(exc).__name__}", 409) from None

    existing = _existing_by_name(page_row.id)
    for item in candidates:
        hit = existing.get(item["name"])
        item["existing_element_id"] = hit[0] if hit else None
        item["existing_control_type"] = hit[1] if hit else None

    selectable = [x for x in candidates if x["selectable"]]
    return {
        "page": {"id": page_row.id, "name": page_row.name, "page_key": page_row.page_key, "path": page_row.path},
        "role": role,
        "target_url": target,
        "final_url": final_url,
        "environment": {"source": env.get("source"), "busy": env.get("busy", False)},
        "duration_ms": int((time.monotonic() - started) * 1000),
        "stats": {
            "raw": len(raw),
            "candidates": len(candidates),
            "selectable": len(selectable),
            "blocked": len(candidates) - len(selectable),
            "unaddressable": dropped,
            "existing": len([x for x in candidates if x["existing_element_id"]]),
            "captured_at": now().isoformat() + "Z",
        },
        "candidates": candidates,
    }
# endregion


# region 界面元素 · 导入候选项与同步备用定位
def _existing_by_name(page_id):
    rows = db.session.scalars(db.select(Element).where(Element.page_id == page_id)).all()
    return {row.name: (row.id, row.control_type) for row in rows}


# ---------------------------------------------------------------------------
# 导入：按 name 幂等
# ---------------------------------------------------------------------------

# 这里开始把确认的候选映射到正式元素，注意和前面的只读扫描区分。
def apply(project_id, page_id, items):
    """把勾选的候选落库。同名（同一页面内）视为更新，不重复建。

    **为什么要幂等**：扫描是可重复动作——改了被测页面就再扫一次。
    如果每次都新建，元素库会长出一堆同名不同 id 的行，用例引用的是旧那一个，
    "重扫一下"反而让用例跑在过期定位器上。

    **为什么入口先"剪一刀"**：候选带着 `testid`/`occurrences`/`reason` 这些给人看的元数据，
    它们不属于元素模型。让前端把 20 个字段逐一挑出来再发，等于把"哪些字段是契约"
    这个知识复制到前端；这里统一剪成 `ElementInput` 的形状，前端直接把候选发过来就行。
    """
    from pydantic import ValidationError

    from .contracts import ElementInput

    page_row = _page_row(project_id, page_id)
    created, updated, skipped = [], [], []
    for raw in items:
        if not isinstance(raw, dict):
            skipped.append({"name": None, "code": "VALIDATION_ERROR", "message": "候选不是对象"})
            continue
        payload = to_element_input(raw) if raw.get("control_type") else dict(raw)
        try:
            clean = ElementInput.model_validate(payload).model_dump()
            validate_element(clean)
        except ValidationError as exc:
            first = exc.errors()[0] if exc.errors() else {}
            field = ".".join(str(part) for part in first.get("loc", ())) or "item"
            skipped.append(
                {"name": raw.get("name"), "code": "VALIDATION_ERROR", "message": f"{field}: {first.get('type')}"}
            )
            continue
        except AppError as exc:
            skipped.append({"name": raw.get("name"), "code": exc.code, "message": exc.message})
            continue
        # 在同一页面按名称更新已有记录，保留被用例引用的元素编号。其他页面的同名控件独立维护。
        name = clean["name"]
        row = db.session.scalar(
            db.select(Element).where(Element.page_id == page_row.id, Element.name == name)
        )
        locators = clean.pop("locators", [])
        if row is None:
            row = Element(project_id=project_id, page_id=page_row.id, **clean)
            db.session.add(row)
            db.session.flush()
            created.append(name)
        else:
            for key, value in clean.items():
                setattr(row, key, value)
            updated.append(name)
        _replace_locators(row, locators)
    # 无效候选项已逐条收集到 skipped，成功项及其备用定位在这里统一提交。
    db.session.commit()
    return {
        "created": len(created),
        "updated": len(updated),
        "skipped": len(skipped),
        "items": {"created": created, "updated": updated},
        "rejected": skipped,
    }


def _replace_locators(element, locators):
    db.session.execute(db.delete(ElementLocator).where(ElementLocator.element_id == element.id))
    for item in locators or []:
        db.session.add(
            ElementLocator(
                element_id=element.id,
                priority=item["priority"],
                kind=item["kind"],
                value=item["value"],
            )
        )
# endregion


# ---------------------------------------------------------------------------
# 点选拾取：窗口模式
# ---------------------------------------------------------------------------

# region 界面元素 · 浏览器拾取线程与命令队列
# 一次交互拾取需要保持同一张页面，直到用户结束或会话过期。
class _PickSession:
    """一个拾取会话 = 一个后台线程 + 一个有头浏览器 + 一个命令队列。

    **为什么必须独立线程**：Playwright 的同步 API 绑定在创建它的线程上。
    API 跑在 Waitress 的多线程里，同一个会话的两次请求大概率落在不同线程，
    直接在请求线程里持有 page 会在第二次调用时炸（而且报错指向的地方毫不相干）。
    所以"建浏览器"和"关浏览器"都在这一条线程里完成，请求线程只发命令、读状态。
    """

    def __init__(self, app, project_id, page_row, role, env, step):
        self.app = app
        self.id = uuid.uuid4().hex
        self.project_id = project_id
        self.page_row = page_row
        self.role = role
        self.env = env
        self.step = step
        self.queue = queue.Queue()
        self.lock = threading.Lock()
        self.state = {
            "status": "STARTING",
            "message": None,
            "url": None,
            "picked": None,
            "candidates": None,
            "captured_at": None,
            "touched_at": time.time(),
        }
        self.thread = threading.Thread(target=self._run, name=f"pick-{self.id[:8]}", daemon=True)

    # -- 请求线程用 --------------------------------------------------------
    def view(self):
        with self.lock:
            data = dict(self.state)
        data["session_id"] = self.id
        data["role"] = self.role
        data["page"] = {"id": self.page_row.id, "path": self.page_row.path, "page_key": self.page_row.page_key}
        return data

    def send(self, action, payload=None):
        with self.lock:
            self.state["touched_at"] = time.time()
        self.queue.put({"action": action, "payload": payload or {}})

    def alive(self):
        return self.thread.is_alive()

    def touch(self):
        with self.lock:
            self.state["touched_at"] = time.time()

    def idle_seconds(self):
        with self.lock:
            return time.time() - self.state["touched_at"]

    def _set(self, **kwargs):
        with self.lock:
            self.state.update(kwargs)

    # -- 拾取线程 ----------------------------------------------------------
    def _run(self):
        # 线程里也要一个 app context：`_secret_resolver` 要查 SecretConfig，
        # `_verify` 要查已占用的 element_key。缺了它，第一条 SQL 就报
        # "Working outside of application context"——而窗口已经弹出来了，看着像浏览器的问题。
        with self.app.app_context():
            try:
                self._loop()
            except Fault as fault:
                self._set(status="ERROR", message=f"{fault.code}：{fault.message}")
            except Exception as exc:
                # 把异常文本留在会话状态里：窗口模式下出错时，人看不到后台栈，
                # 只说"失败了"等于让人去猜。截断到 400 字，异常里不会有凭据。
                self._set(status="ERROR", message=f"拾取会话失败：{type(exc).__name__}: {str(exc)[:400]}")
            finally:
                with self.lock:
                    if self.state["status"] not in {"ERROR", "CLOSED"}:
                        self.state["status"] = "CLOSED"
                db.session.remove()

    def _loop(self):
        from playwright.sync_api import sync_playwright

        with sync_playwright() as p:
            # headless=False 是刻意的：要在真实窗口里滚动、翻页、进弹窗，
            # 截图点选做不到这三件事，而这套系统的写用例全在弹窗里。
            browser = p.chromium.launch(headless=False)
            context = browser.new_context(viewport={"width": 1440, "height": 900})
            page = context.new_page()
            self._set(status="LOGIN")
            deadline = time.monotonic() + SCAN_BUDGET_MS
            engine = Engine(page, self.env, lambda: None, deadline, secret_by_id, upload_root=None)
            engine.execute(self.step, DEFAULT_TIMEOUT_MS)
            page.goto(
                allowed_url(self.page_row.path, self.env),
                wait_until="domcontentloaded",
                timeout=DEFAULT_TIMEOUT_MS,
            )
            _settle(page)
            page.evaluate(PICK_JS)
            adapter = LocatorAdapter(page)
            self._set(status="READY", url=page.url, message="在打开的窗口里点击目标元素；点完回平台保存")
            while True:
                try:
                    command = self.queue.get(timeout=0.4)
                except queue.Empty:
                    command = None
                # 窗口被用户手动关掉：clean loop 自己退出，别留一个僵尸会话
                try:
                    if page.is_closed():
                        self._set(status="CLOSED", message="窗口已关闭")
                        break
                except Exception:
                    self._set(status="CLOSED", message="窗口已关闭")
                    break
                if command:
                    action = command["action"]
                    if action == "close":
                        self._set(status="CLOSING")
                        break
                    if action == "rescan":
                        try:
                            page.evaluate(PICK_JS)
                        except Exception:
                            pass
                        self._set(status="READY", message="已重新挂载采集脚本")
                    if action == "capture_all":
                        try:
                            raw = page.evaluate(CAPTURE_JS)
                            items, _dropped = _verify(adapter, raw, self.page_row)
                            self._set(candidates=items, captured_at=now().isoformat() + "Z", url=page.url)
                        except Exception as exc:
                            self._set(message=f"采集失败：{type(exc).__name__}: {str(exc)[:200]}")
                    if action == "clear":
                        self._set(picked=None, candidates=None)
                # 轮询命中：用户点了哪儿
                try:
                    picked = page.evaluate("() => { const v = window.__lcsPicked; return v; }")
                except Exception:
                    picked = None
                if picked:
                    try:
                        page.evaluate("() => { window.__lcsPicked = null; }")
                    except Exception:
                        pass
                    try:
                        item = _build(adapter, picked, 0, self.page_row.page_key, set())
                        self._set(picked=item, url=page.url)
                    except Exception as exc:
                        self._set(message=f"候选生成失败：{type(exc).__name__}: {str(exc)[:200]}")
                if self.idle_seconds() > PICK_IDLE_SECONDS:
                    self._set(status="CLOSED", message="空闲超时，已自动关闭窗口")
                    break
            try:
                context.close()
            except Exception:
                pass
            try:
                browser.close()
            except Exception:
                pass
# endregion


_PICK = {}
_PICK_LOCK = threading.Lock()


# region 界面元素 · 拾取会话管理与导入数据转换
def _reap():
    """收掉死掉或空闲的会话。不主动收，进程里会攒住一批关了窗口的浏览器句柄。"""
    with _PICK_LOCK:
        dead = [sid for sid, s in _PICK.items() if not s.alive() or s.idle_seconds() > PICK_IDLE_SECONDS]
        for sid in dead:
            _PICK.pop(sid, None)


def pick_start(project_id, page_id, role):
    from flask import current_app

    _reap()
    page_row = _page_row(project_id, page_id)
    env = environment_of(project_id)
    step = _login_step(project_id, role)
    # 线程要自己的 app context（见 _run 的注释），所以把 app 对象带进去而不是带 current_app 代理。
    session = _PickSession(current_app._get_current_object(), project_id, page_row, role, env, step)
    with _PICK_LOCK:
        _PICK[session.id] = session
    session.thread.start()
    return session.view()


def pick_get(project_id, session_id):
    session = _PICK.get(session_id)
    if session is None or session.project_id != project_id:
        raise AppError("NOT_FOUND", "拾取会话不存在或已结束", 404)
    session.touch()
    return session.view()


def pick_command(project_id, session_id, action):
    session = _PICK.get(session_id)
    if session is None or session.project_id != project_id:
        raise AppError("NOT_FOUND", "拾取会话不存在或已结束", 404)
    session.send(action)
    return session.view()


def pick_stop(project_id, session_id):
    session = _PICK.get(session_id)
    if session is None or session.project_id != project_id:
        raise AppError("NOT_FOUND", "拾取会话不存在或已结束", 404)
    session.send("close")
    session.thread.join(timeout=10)
    with _PICK_LOCK:
        _PICK.pop(session_id, None)
    return {"session_id": session_id, "closed": True, "was_alive": not session.alive()}


def pick_summary(project_id, session_id):
    """把会话里已采集到的候选转成可直接导入的元素（不落库）。"""
    view = pick_get(project_id, session_id)
    items = []
    if view.get("picked"):
        items.append(view["picked"])
    items.extend(view.get("candidates") or [])
    seen, unique = set(), []
    for item in items:
        if not item.get("selectable"):
            continue
        if item["name"] in seen:
            continue
        seen.add(item["name"])
        unique.append(item)
    return {"session_id": session_id, "count": len(unique), "items": unique}


__all__ = [
    "apply",
    "capture_all_js",
    "control_type",
    "pick_command",
    "pick_get",
    "pick_start",
    "pick_stop",
    "pick_summary",
    "scan",
    "to_element_input",
]


def capture_all_js():
    """给外部脚本/测试用的同一份采集脚本（拒绝复制粘贴第二份）。"""
    return CAPTURE_JS


def to_element_input(item):
    """候选 → `ElementInput` 形状。多出来的给人看的元数据不进模型。"""
    return {
        "name": item.get("name") or item.get("testid") or "element",
        "element_key": item.get("element_key"),
        "purpose": (item.get("purpose") or item.get("label") or "")[:2000],
        "control_type": item.get("control_type"),
        "locator_type": item.get("locator_type"),
        "locator_value": item.get("locator_value"),
        "allowed_actions": item.get("allowed_actions") or [],
        "locators": item.get("locators") or [],
        "input_constraints": item.get("input_constraints") or {},
        "sensitive": bool(item.get("sensitive")),
        "required": bool(item.get("required")),
        "enabled": bool(item.get("enabled", True)),
    }
# endregion
