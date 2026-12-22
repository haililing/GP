"""P10 平台 Worker 正式验收：设备安全检查 → 隐患整改 → 独立复查 → 紧急安全暂停。

这条任务在验什么
-------------
`.local/aredesign/p10-api-contract.md`（唯一契约，testid 冻结）要求：

* 检查任务与检查记录是同一行 `asset_safety_check`：`PLANNED` → `SUBMITTED`（带 `result`）；
* 一条隐患 = 一条整改/复查闭环（`OPEN→ASSIGNED→RECTIFYING→WAIT_RECHECK→CLOSED`，
  退回则 `REWORK→RECTIFYING`），**每条隐患独立解禁**；
* `HIGH`/`CRITICAL` 隐患登记即自动形成安全暂停（`asset_device_restriction`
  `source_type=SAFETY_ISSUE`、`source_id=issue_id`），投成 `service_status=STOPPED`，
  并拦住新预约/借出；已有借用关系、占用、单据**原样保留**（`asset_safety_impact` 只记快照）；
* 只有本条隐患 `recheck PASS`（→`CLOSED`）释放本条 restriction；
  P9 的普通 `resume-use` 只释放普通停用（hold），碰不到安全 restriction；
* 复查人不得等于整改提交人/当前整改人（403 `ASSET_SELF_REVIEW`）。

三条用例（同一任务、按 case_no 串行；`mutates=True`，每条开始前环境快照恢复）：

    用例 A（P10-01 正常整改复查闭环，夹具 D01）
        检查任务 → 录入记录（HIGH 项不合格 → 自动暂停 + LOW 项不合格 → 两条隐患）
        → 补登第三条 MEDIUM 隐患（不暂停）→ 批量指派 → 整改人开工/上传整改照片/提交
        → 检查员复查通过 ×3 → 终局 restriction 释放、service_status=READY、事件齐全。

    用例 B（P10-02 紧急暂停 → 退回 → 再整改 → 通过，夹具 D02）
        先经 P5 四步借出 D02（前置业务关系，接口做 —— 与 P9 用例 B 同口径）
        → HIGH 隐患自动暂停 → 设备 STOPPED、新借出 409、原借用仍 BORROWED
        → 指派 → 整改提交 → 复查 REJECT → REWORK（rework_count=1，限制不动）
        → 再次开工/提交 → 复查 PASS → CLOSED；原借用/占用/单据一条不少。

    用例 C（P10-03 P9 普通停用/恢复 + 与安全暂停的边界，夹具 D01）
        设备档案抽屉里停用 → 恢复（P9 链路在页面上走通）
        → 造一条 HIGH 安全暂停 → 再停用 → 恢复：**只释放 hold**，
          service_status 仍 STOPPED、安全 restriction 仍有效
        → 复查 PASS 后才真正回到 READY。

为什么复用 create_worker_cases_p8 的 Builder
----------------------------------------
平台的步骤/元素/幂等/冻结/证据/轮询逻辑在 P5—P9 已验证；本脚本只替换 PAGES/ELEMENTS/
CASE_SPECS 与业务步骤，避免复制两千行平台胶水后两边漂移。**不改 P8/P9 脚本**。

已知平台行为（沿用 P5—P9）
------------------------
1) `ASSERT_RESPONSE` 收不到页面 axios 的 **POST 写操作**响应 → 页面写操作只用
   「弹窗关闭 / 状态文案 + ASSERT_DB」；接口写操作用 `REQUEST`（页面 fetch，进响应缓冲）。
2) DB 类步骤必须挂在**已登录并导航过站内页面**的会话上 → `DB_SESSION=clerk101`（每条首登）。
3) `SCOPE` 链是**全局**的：每次 OPEN / 新会话 LOGIN 前先 `scope_main`（Builder 已封装）。
4) `OPEN` 的 path 不能带查询串 → 列表页 + 行内按钮，不深链。
5) 远程下拉必须逐字键入 → `SELECT` 带 `query`（元素表里已配）。
6) `el-upload` 的 `input[type=file]` 天生隐藏 → `UPLOAD` 用 `visible=False` 解析。

需要 Lead 侧先落地的东西（脚本会先自检再拒绝提交）
----------------------------------------------
* 迁移 066（safety 表新列 + `asset_safety_issue_event` / `asset_safety_impact`）；
* 迁移 068 夹具：`AI_AUTO_TEST_AREDESIGN_P10_FIXTURE` 实验室（manager 必须是 `lab_manager01`）
  与 `..._FIXTURE_D01/D02` 两台设备；
* `src/views/asset/safety/index.vue` 与契约 §4 的 testid；
* 后端 P10 接口（含 `allowedActions` 驱动按钮）；
* `AssetRoleCapabilities`：`technician` 需要 `SAFETY_READ + SAFETY_RECTIFY`
  （当前只有 inspector 有 RECHECK/CREATE，technician/lab_manager 都还没有 RECTIFY，
  `lab_manager` 缺 RECTIFY、`inspector` 缺 ASSIGN —— 详见交接报告）。

用法
----
    # 只建/更新用例 + 预检（默认，不建任务、不提交、不跑 Worker）
    .venv\\Scripts\\python.exe scripts/seed/create_worker_cases_p10.py

    # 建草稿任务（仍不提交）
    .venv\\Scripts\\python.exe scripts/seed/create_worker_cases_p10.py --create-task

    # 真跑（**必须等环境池 FREE 且 pytest 不在跑**）
    .venv\\Scripts\\python.exe scripts/seed/create_worker_cases_p10.py --submit
    .venv\\Scripts\\python.exe scripts/seed/create_worker_cases_p10.py --submit --mark AI_AUTO_TEST_AREDESIGN_P10_W123456

    # 已有任务：只轮询 + 汇总证据
    .venv\\Scripts\\python.exe scripts/seed/create_worker_cases_p10.py --task-id 128
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import sys
import time
from datetime import date, datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# 复用 P8 的平台胶水（按文件路径加载：scripts/seed 不是包，scripts/seed.py 会遮蔽同名包）
_P8_PATH = Path(__file__).with_name("create_worker_cases_p8.py")
_spec = importlib.util.spec_from_file_location("create_worker_cases_p8", _P8_PATH)
p8 = importlib.util.module_from_spec(_spec)
assert _spec.loader is not None
_spec.loader.exec_module(p8)

PROJECT_ID = p8.PROJECT_ID
MARK_PREFIX = "AI_AUTO_TEST_AREDESIGN_P10_W"
DB_SESSION = "clerk101"

# ---------------------------------------------------------------- 账号别名
INSPECTOR = "inspector"       # ai_are_inspector / asset_safety_inspector / 安全检查
MANAGER = "lab_manager01"     # lab 负责人：P9 停用/恢复 + 指派（SAFETY_ASSIGN）
# 整改人：默认 technician02（ai_are_technician02，部门 103 → 学院 1，与夹具 lab 同院，
# lab_manager 视角的候选里有他；technician 角色持 SAFETY_RECTIFY）。
# 可换：technician01（部门 106 → 学院 2，跨院，候选里通常没有）、lab_manager01（同角色持 SAFETY_RECTIFY）。
TECH = "technician02"
CLERK = "clerk101"            # 学院资产员：DB_SESSION 宿主 + 借用交出
STUDENT = "student01"         # 借用人
ALIASES = [INSPECTOR, MANAGER, "technician01", "technician02", CLERK, STUDENT]

# ---------------------------------------------------------------- 夹具（SQL 068）
FIXTURE_LAB_CODE = "AI_AUTO_TEST_AREDESIGN_P10_FIXTURE"
FIXTURE_DEVICE_1 = "AI_AUTO_TEST_AREDESIGN_P10_FIXTURE_D01"
FIXTURE_DEVICE_2 = "AI_AUTO_TEST_AREDESIGN_P10_FIXTURE_D02"

# 检查项模板 item_code（066 之前就存在的 6 条模板，enabled='0' 才是启用）
ITEM_HIGH = "SAFE_ELEC"       # 漏电保护与接地 → severity HIGH（登记即自动暂停）
ITEM_LOW = "SAFE_TIDY"        # 现场整洁与标识 → LOW
ITEM_NORMAL = "SAFE_LEAK"     # 水气路渗漏 → NORMAL（按契约归 MEDIUM）

# 隐患行的文本锚点：隐患描述 = `<检查项名>（<remark>）`，下面这些片段是构建期常量，
# 按 MARK 过滤后在本轮列表里唯一。用它进行作用域，不依赖运行期 issueId
# （`:has([data-testid="safety-issue-row-<id>"])` 在 113/114 两轮里都出现「某一行永远 0 命中」）。
ISSUE_ANCHOR = {
    "I_HIGH": "漏电保护器动作电流超标",   # A：检查记录里 HIGH 项不合格
    "I_LOW": "现场标识缺失",              # A：检查记录里 LOW 项不合格
    "I_MED": "水气路渗漏",                # A：补登的 MEDIUM 隐患
    "I_B": "漏电保护器失效",              # B：HIGH 自动暂停那条
    "I_C": "防护罩缺失",                  # C：造安全暂停那条
}

# 整改期限：
# * 单条「指派」**不填日期** —— 控件由 `issue.dueDate` 预填，直接点「确认指派」才是真实路径
#   （回归点：DATE 列曾被序列化成 `yyyy-MM-dd HH:mm:ss`，后端 LocalDate.parse 直接 400）。
#   那里用 `PRE_DUE`（指派前 DB 里的 due_date）做 value_equals + 写回校对。
# * 只有批量指派的弹窗需要手填（新建表单没有预填值），用这个构建期字面量。
DUE_DATE = (date.today() + timedelta(days=11)).isoformat()

# 上传夹具：Worker 的 UPLOAD 只认 STORAGE_ROOT/uploads 下的相对路径
UPLOAD_FILE = "p10/p10-rectify-evidence.png"
UPLOAD_FILE_NAME = "p10-rectify-evidence.png"

# 页面文案（Lead 在 api/asset/safety.js 里冻结的字典；改字典时同步这两个常量）
LABEL_CHECK_PLANNED = "待检查"
LABEL_CHECK_SUBMITTED = "已提交记录"
LABEL_RESULT_ISSUE = "发现隐患"
LABEL_ISSUE_OPEN = "待指派"
LABEL_ISSUE_ASSIGNED = "已指派（待整改）"
LABEL_ISSUE_RECTIFYING = "整改中"
LABEL_ISSUE_WAIT = "待复查"
LABEL_ISSUE_REWORK = "复查未通过（返工）"
LABEL_ISSUE_CLOSED = "已闭环"
LABEL_SEVERITY_MEDIUM = "中"
# 设备档案「技术状态」标签（src/api/asset/registration.js DEVICE_SERVICE_STATUS）
LABEL_SERVICE_READY = "可服务"
LABEL_SERVICE_STOPPED = "已停止使用"

SAFETY_PAGE = "p10.safety"
DEVICE_PAGE = "p10.device"

PAGES = [
    (SAFETY_PAGE, "安全检查与隐患整改", "/asset/safety",
     "P10：检查记录 / 隐患整改 / 我的整改 + 检查抽屉 + 隐患详情抽屉"),
    (DEVICE_PAGE, "设备台账（使用控制）", "/asset/device",
     "P10：设备档案抽屉的普通停用/恢复，以及安全暂停存在时的边界"),
]


def _element(key, name, control, locator, actions, fallbacks=(), constraints=None,
             page=SAFETY_PAGE):
    return {
        "page": page, "key": key, "name": name, "control": control,
        "locator_type": "css", "locator_value": locator,
        "fallbacks": list(fallbacks), "actions": list(actions),
        "constraints": dict(constraints or {}),
    }


# 说明：
# * 元素定位不能用运行时变量（引擎只对 params 做占位符替换），所以行内元素一律
#   「SCOPE css 到行 → 用 data-testid 前缀静态定位」两段式（与 P8 同一写法）。
# * 契约 §4 里 `safety-issue-status` / `safety-issue-severity` 在**筛选区与抽屉里同名**，
#   因此拆成两套 key：筛选那套只在抽屉关闭、SCOPE main 时用；抽屉那套必须进抽屉作用域。
ELEMENTS = [
    # ---------------- 安全检查页：框架与页签 ----------------
    _element("p10.page", "安全检查页根节点", "text", '[data-testid="safety-page"]',
             ["WAIT", "ASSERT"]),
    _element("p10.tabs", "安全检查页签容器", "text", '[data-testid="safety-tabs"]',
             ["WAIT", "ASSERT"]),
    # 页签：Element Plus 的 `.el-tabs__nav` 第一个子节点是 `.el-tabs__active-bar`，
    # 所以 `.el-tabs__item:nth-child(1)` **匹配不到任何东西**（task 110 step 25 就死在
    # 这里）。它的 item 带 `id="tab-<name>"`（实测 #tab-checks / #tab-issues / #tab-mine 各 1 个），
    # 用 id 做主定位；nth-child(2..4) 只作兜底。
    # 注意：平台的 ensure_elements **不 diff fallbacks**，改兜底对已存在的元素不生效，
    # 所以修定位必须改主定位（这条踩过一次）。
    _element("p10.tab.check", "页签：检查记录", "button", "#tab-checks",
             ["CLICK", "WAIT"],
             fallbacks=['[data-testid="safety-tabs"] .el-tabs__item:nth-child(2)']),
    _element("p10.tab.issue", "页签：隐患整改", "button", "#tab-issues",
             ["CLICK", "WAIT"],
             fallbacks=['[data-testid="safety-tabs"] .el-tabs__item:nth-child(3)']),
    _element("p10.tab.mine", "页签：我的整改", "button", "#tab-mine",
             ["CLICK", "WAIT"],
             fallbacks=['[data-testid="safety-tabs"] .el-tabs__item:nth-child(4)']),

    # ---------------- 检查记录页签 ----------------
    _element("p10.check.table", "检查记录表格", "text",
             '[data-testid="safety-check-table"]', ["WAIT", "ASSERT"]),
    _element("p10.check.create", "新建检查任务", "button", '[data-testid="safety-create"]',
             ["CLICK", "WAIT"]),
    _element("p10.check.device", "检查设备（远程搜索）", "element_select",
             '[data-testid="safety-create-device"]', ["SELECT", "WAIT"]),
    _element("p10.check.note", "检查任务说明", "textarea",
             '[data-testid="safety-create-note"]', ["INPUT", "WAIT"],
             constraints={"max_length": 500}),
    _element("p10.check.create_submit", "创建检查任务", "button",
             '[data-testid="safety-create-submit"]', ["CLICK", "WAIT"]),
    _element("p10.check.row_open", "行内打开检查抽屉", "button",
             '[data-testid^="safety-check-open-"]', ["CLICK", "WAIT"]),
    _element("p10.check.drawer", "检查抽屉", "text", '[data-testid="safety-check-drawer"]',
             ["WAIT", "ASSERT"]),
    _element("p10.check.code", "检查编号", "text", '[data-testid="safety-check-code"]',
             ["WAIT", "ASSERT"]),
    _element("p10.check.status", "检查状态", "text", '[data-testid="safety-check-status"]',
             ["WAIT", "ASSERT"]),
    _element("p10.check.result", "检查结论", "text", '[data-testid="safety-check-result"]',
             ["WAIT", "ASSERT"]),
    _element("p10.check.issue_link", "检查生成的隐患入口", "text",
             '[data-testid^="safety-check-issue-"]', ["WAIT", "ASSERT"]),
    _element("p10.check.row_status", "行内检查状态", "text",
             '[data-testid^="safety-check-status-cell-"]', ["WAIT", "ASSERT"]),
    # 判定控件是 el-radio-group（合格 / 不合格），点容器不改值 → 点第二颗 label
    _element("p10.record.fail", "检查项判定：不合格", "button",
             '[data-testid^="safety-record-input-"] label:nth-of-type(2)', ["CLICK", "WAIT"]),
    _element("p10.record.remark", "检查项说明", "input",
             '[data-testid^="safety-record-remark-"]', ["INPUT", "WAIT"],
             constraints={"max_length": 500}),
    _element("p10.record.submit", "提交检查记录", "button",
             '[data-testid="safety-record-submit"]', ["CLICK", "WAIT"]),
    _element("p10.finding.desc", "隐患描述", "textarea",
             '[data-testid="safety-finding-description"]', ["INPUT", "WAIT"],
             constraints={"max_length": 500}),
    _element("p10.finding.severity", "隐患等级", "element_select",
             '[data-testid="safety-finding-severity"]', ["SELECT", "WAIT"]),
    _element("p10.finding.submit", "登记隐患", "button",
             '[data-testid="safety-finding-submit"]', ["CLICK", "WAIT"]),

    # ---------------- 隐患整改页签 ----------------
    _element("p10.issue.table", "隐患表格", "text", '[data-testid="safety-issue-table"]',
             ["WAIT", "ASSERT"]),
    _element("p10.issue.keyword", "隐患关键字筛选", "input",
             '[data-testid="safety-issue-keyword"]', ["INPUT", "WAIT"]),
    _element("p10.issue.search", "隐患查询按钮", "button",
             '[data-testid="safety-issue-search"]', ["CLICK", "WAIT"]),
    _element("p10.issue.f_status", "隐患状态筛选（抽屉关闭时用）", "element_select",
             '[data-testid="safety-issue-status"]', ["SELECT", "WAIT"]),
    _element("p10.issue.mine", "只看我的整改", "button",
             '[data-testid="safety-issue-mine"]', ["CLICK", "WAIT"]),
    _element("p10.issue.row_open", "行内打开隐患抽屉", "button",
             '[data-testid^="safety-issue-open-"]', ["CLICK", "WAIT"]),
    _element("p10.issue.select", "行内勾选隐患", "button",
             '[data-testid^="safety-issue-select-"]', ["CLICK", "WAIT"]),
    _element("p10.batch.assign", "批量指派整改人", "button",
             '[data-testid="safety-batch-assign"]', ["CLICK", "WAIT"]),
    _element("p10.batch.rectifier", "批量指派：整改人", "element_select",
             '[data-testid="safety-batch-rectifier"]', ["SELECT", "WAIT"]),
    # el-date-picker 的 testid 落在外层容器上（HANDOVER §4），fill 必须打到内部 <input>
    _element("p10.batch.due", "批量指派：整改期限", "input",
             '[data-testid="safety-batch-due"] input', ["CLICK", "INPUT", "WAIT"]),
    # 日期面板会向下盖住说明框与底部按钮：**不要 fill**，点开面板后直接点「今天」这一格，
    # 面板随选择关闭、模型写入 today（≥ 今天的约束天然满足），避免 20s ACTION_TIMEOUT。
    _element("p10.batch.today", "批量指派：日期面板的「今天」", "button",
             ".el-date-table td.today", ["CLICK", "WAIT"]),
    _element("p10.batch.note", "批量指派：说明", "textarea",
             '[data-testid="safety-batch-note"]', ["CLICK", "INPUT", "WAIT"],
             constraints={"max_length": 500}),
    _element("p10.batch.submit", "提交批量指派", "button",
             '[data-testid="safety-batch-submit"]', ["CLICK", "WAIT"]),

    # ---------------- 隐患详情抽屉 ----------------
    _element("p10.drawer", "隐患详情抽屉", "text", '[data-testid="safety-issue-drawer"]',
             ["WAIT", "ASSERT"]),
    _element("p10.d.status", "隐患状态（抽屉）", "text",
             '[data-testid="safety-issue-status"]', ["WAIT", "ASSERT"]),
    _element("p10.d.severity", "隐患等级（抽屉）", "text",
             '[data-testid="safety-issue-severity"]', ["WAIT", "ASSERT"]),
    _element("p10.d.due", "整改期限（抽屉）", "text", '[data-testid="safety-issue-due"]',
             ["WAIT", "ASSERT"]),
    _element("p10.d.overdue", "逾期标记（抽屉）", "text",
             '[data-testid="safety-issue-overdue"]', ["WAIT", "ASSERT"]),
    _element("p10.d.owner", "当前整改人（抽屉）", "text", '[data-testid="safety-issue-owner"]',
             ["WAIT", "ASSERT"]),
    _element("p10.d.next", "下一步责任人（抽屉）", "text",
             '[data-testid="safety-issue-next-owner"]', ["WAIT", "ASSERT"]),
    _element("p10.d.paused", "安全暂停标记（抽屉）", "text",
             '[data-testid="safety-issue-paused"]', ["WAIT", "ASSERT"]),
    _element("p10.d.rework", "返工次数（抽屉）", "text",
             '[data-testid="safety-issue-rework-count"]', ["WAIT", "ASSERT"]),
    _element("p10.d.events", "处理时间线", "text", '[data-testid="safety-events"]',
             ["WAIT", "ASSERT"]),
    _element("p10.d.event_row", "时间线行", "text", '[data-testid^="safety-event-"]',
             ["WAIT", "ASSERT"]),
    _element("p10.d.impacts", "受影响业务区", "text", '[data-testid="safety-impacts"]',
             ["WAIT", "ASSERT"]),
    _element("p10.d.restriction", "安全限制提示条", "text",
             '[data-testid="safety-issue-restriction"]', ["WAIT", "ASSERT"]),
    _element("p10.assign", "打开指派", "button", '[data-testid="safety-assign"]',
             ["CLICK", "WAIT"]),
    _element("p10.assign.owner", "指派：整改人", "element_select",
             '[data-testid="safety-assign-owner"]', ["SELECT", "WAIT"]),
    _element("p10.assign.due", "指派：整改期限（预填值，只读断言）", "input",
             '[data-testid="safety-assign-due"] input', ["ASSERT", "INPUT", "WAIT"]),
    # CLICK 是给「日期控件 blur」用的：点一下备注框，把 el-date-picker 的 change 逼出来
    _element("p10.assign.note", "指派：整改要求", "textarea",
             '[data-testid="safety-assign-note"]', ["CLICK", "INPUT", "WAIT"],
             constraints={"max_length": 500}),
    _element("p10.assign.submit", "提交指派", "button", '[data-testid="safety-assign-submit"]',
             ["CLICK", "WAIT"]),
    _element("p10.start", "开始整改", "button", '[data-testid="safety-start"]',
             ["CLICK", "WAIT"]),
    _element("p10.start.note", "开工说明", "textarea", '[data-testid="safety-start-note"]',
             ["INPUT", "WAIT"], constraints={"max_length": 500}),
    _element("p10.start.submit", "确认开始整改", "button",
             '[data-testid="safety-start-submit"]', ["CLICK", "WAIT"]),
    _element("p10.submit_rectify", "打开整改提交", "button",
             '[data-testid="safety-submit-rectify"]', ["CLICK", "WAIT"]),
    _element("p10.rectify.note", "整改说明", "textarea",
             '[data-testid="safety-rectify-note"]', ["INPUT", "WAIT"],
             constraints={"max_length": 1000}),
    _element("p10.rectify.evidence", "整改证据说明", "textarea",
             '[data-testid="safety-rectify-evidence"]', ["INPUT", "WAIT"],
             constraints={"max_length": 500}),
    _element("p10.rectify.submit", "提交整改", "button",
             '[data-testid="safety-rectify-submit"]', ["CLICK", "WAIT"]),
    _element("p10.recheck", "打开复查", "button", '[data-testid="safety-recheck"]',
             ["CLICK", "WAIT"]),
    _element("p10.recheck.basis", "复查依据", "textarea",
             '[data-testid="safety-recheck-basis"]', ["INPUT", "WAIT"],
             constraints={"max_length": 500}),
    _element("p10.recheck.pass", "复查通过", "button",
             '[data-testid="safety-recheck-pass"]', ["CLICK", "WAIT"]),
    _element("p10.recheck.reject", "复查退回", "button",
             '[data-testid="safety-recheck-reject"]', ["CLICK", "WAIT"]),
    _element("p10.photos", "照片区", "text", '[data-testid="safety-photos"]',
             ["WAIT", "ASSERT"]),
    _element("p10.photo.phase", "照片阶段", "element_select",
             '[data-testid="safety-photo-phase"]', ["SELECT", "WAIT"]),
    # 页面把 data-testid 直接打到 el-upload 内部的 <input type=file> 上（天生 display:none）
    _element("p10.photo.file", "照片文件输入（天生隐藏）", "input",
             '[data-testid="safety-photo-file"]', ["UPLOAD", "WAIT"],
             fallbacks=['input.el-upload__input']),
    _element("p10.photo.upload_rectify", "上传整改照片（会拉原生选文件框，流程不用它）", "button",
             '[data-testid="safety-photo-upload-RECTIFY"]', ["CLICK", "WAIT"]),
    _element("p10.pause", "紧急暂停设备", "button", '[data-testid="safety-pause"]',
             ["CLICK", "WAIT"]),
    _element("p10.pause.reason", "暂停原因", "textarea",
             '[data-testid="safety-pause-reason"]', ["INPUT", "WAIT"],
             constraints={"max_length": 500}),
    _element("p10.pause.submit", "确认紧急暂停", "button",
             '[data-testid="safety-pause-submit"]', ["CLICK", "WAIT"]),

    # ---------------- 设备台账（P9 停用/恢复 + 边界） ----------------
    _element("p10.dev.page", "设备台账根节点", "text", '[data-testid="device-page"]',
             ["WAIT", "ASSERT"], page=DEVICE_PAGE),
    _element("p10.dev.filter_code", "资产编号筛选", "input",
             '[data-testid="device-filter-asset-code"]', ["INPUT", "WAIT"], page=DEVICE_PAGE),
    _element("p10.dev.search", "查询设备", "button", '[data-testid="device-search"]',
             ["CLICK", "WAIT"], page=DEVICE_PAGE),
    _element("p10.dev.table", "设备表格", "text", '[data-testid="device-table"]',
             ["WAIT", "ASSERT"], page=DEVICE_PAGE),
    _element("p10.dev.open", "打开设备档案抽屉", "button",
             '[data-testid="device-open-archive"]', ["CLICK", "WAIT"], page=DEVICE_PAGE),
    _element("p10.dev.archive", "设备档案抽屉", "text", '[data-testid="device-archive"]',
             ["WAIT", "ASSERT"], page=DEVICE_PAGE),
    _element("p10.dev.archive_code", "档案里的资产编号", "text",
             '[data-testid="device-archive-asset-code"]', ["WAIT", "ASSERT"], page=DEVICE_PAGE),
    _element("p10.dev.service", "档案技术状态", "text",
             '[data-testid="device-use-control-status"]', ["WAIT", "ASSERT"], page=DEVICE_PAGE),
    _element("p10.dev.availability", "档案可用性", "text",
             '[data-testid="device-use-control-availability"]', ["WAIT", "ASSERT"],
             page=DEVICE_PAGE),
    _element("p10.dev.holds", "普通停用记录表", "text",
             '[data-testid="device-use-control-holds"]', ["WAIT", "ASSERT"], page=DEVICE_PAGE),
    _element("p10.dev.restrictions", "其他未结限制表", "text",
             '[data-testid="device-use-control-restrictions"]', ["WAIT", "ASSERT"],
             page=DEVICE_PAGE),
    _element("p10.dev.stop", "停用设备", "button", '[data-testid="device-stop-use"]',
             ["CLICK", "WAIT"], page=DEVICE_PAGE),
    _element("p10.dev.stop_reason", "停用原因", "textarea",
             '[data-testid="device-stop-reason"]', ["INPUT", "WAIT"],
             constraints={"max_length": 300}, page=DEVICE_PAGE),
    _element("p10.dev.stop_submit", "确认停用", "button",
             '[data-testid="device-stop-submit"]', ["CLICK", "WAIT"], page=DEVICE_PAGE),
    _element("p10.dev.resume", "恢复使用", "button", '[data-testid="device-resume-use"]',
             ["CLICK", "WAIT"], page=DEVICE_PAGE),
    _element("p10.dev.resume_hold", "恢复：解除哪条停用记录", "element_select",
             '[data-testid="device-resume-hold"]', ["SELECT", "WAIT"], page=DEVICE_PAGE),
    _element("p10.dev.resume_basis", "恢复依据", "textarea",
             '[data-testid="device-resume-basis"]', ["INPUT", "WAIT"],
             constraints={"max_length": 300}, page=DEVICE_PAGE),
    _element("p10.dev.resume_submit", "确认恢复", "button",
             '[data-testid="device-resume-submit"]', ["CLICK", "WAIT"], page=DEVICE_PAGE),
]

CASE_SPECS = [
    {"key": "A", "name": "P10-01 安全隐患整改独立复查闭环（Worker 写入）",
     "desc": "建检查任务→录入记录(2 项不合格→2 条隐患，HIGH 自动暂停)→补登 MEDIUM 隐患"
             "→批量指派→整改开工+整改照片+提交→检查员复查通过×3；终局 restriction 全释放、"
             "service_status=READY、时间线完整、无遗留业务影响。"},
    {"key": "B", "name": "P10-02 紧急安全暂停→复查退回→再整改→通过（Worker 写入）",
     "desc": "带在借借用的设备登记 HIGH 隐患自动暂停→设备 STOPPED、新借出 409、原借用/占用原样；"
             "整改提交→复查 REJECT→REWORK(rework_count=1)→再开工再提交→复查 PASS→CLOSED；"
             "终局本条 restriction 释放、借用仍 BORROWED、占用仍 ACTIVE、单据未被删除。"},
    {"key": "C", "name": "P10-03 普通停用恢复与安全暂停边界（Worker 写入）",
     "desc": "设备档案抽屉内停用→恢复走通；再造成 HIGH 安全暂停后停用→恢复只释放 hold，"
             "service_status 仍 STOPPED、安全 restriction 仍有效；复查通过后才回到 READY。"},
]


# ---------------------------------------------------------------- 页面动作
def open_safety(b: p8.Builder, sec: str, sess: str, tab: str = "check",
                keyword: str | None = None) -> None:
    """安全检查页：永远从 SCOPE main 开始（SCOPE 链全局，残留在行里下一个会话登录框解析成 0）。

    隐患/我的整改页签默认**按 MARK 过滤**：A 库基线里有 20+ 条未结隐患，默认排序下
    本轮造的那几条不一定落在第一页，按行 testid 直接 SCOPE 会 `SCOPE_NOT_FOUND`
    （task 113 case1 step93 就是这么红的）。
    """
    b.scope_main(sec, sess)
    b.open(sec, sess, "/asset/safety")
    b.wait(sec, sess, "p10.page")
    b.wait(sec, sess, "p10.tabs")
    switch_tab(b, sec, sess, tab)
    if keyword and tab != "check":
        b.input(sec, sess, "p10.issue.keyword", keyword)
        b.click(sec, sess, "p10.issue.search")
        b.wait_fixed(sec, sess, 900)
        b.wait(sec, sess, "p10.issue.table")


def switch_tab(b: p8.Builder, sec: str, sess: str, tab: str) -> None:
    key = {"check": "p10.tab.check", "issue": "p10.tab.issue", "mine": "p10.tab.mine"}[tab]
    b.scope_main(sec, sess)
    b.click(sec, sess, key)
    b.wait_fixed(sec, sess, 600)
    b.wait(sec, sess, "p10.check.table" if tab == "check" else "p10.issue.table")


def scope_row(b: p8.Builder, sec: str, sess: str, prefix: str, var: str) -> None:
    """按运行期 id 进「表格行」作用域：元素定位不吃变量，只有 SCOPE css 吃。

    必须用 `.el-table__row:has(...)` 而不是 `[data-testid="xxx-row-{id}"]`：
    契约里的 `*-row-{id}` 落在**首列的 span** 上（只有描述文本），行内其它列（状态标签、
    行内按钮、勾选框、判定单选）都不在那个 span 里；按 span 进作用域会一个都找不到。

    **进新作用域前必须先 scope_main**：`mode=css` 是**叠加**在当前链上的（引擎里
    `for previous in scope_chain: root = root.locator(previous)`）。连着写两个行作用域时，
    第二个会变成「在第一行内部找第二行」→ 永远 0 命中（task 113/114/115 的
    `SCOPE_NOT_FOUND` 全是这个：同一个选择器对第一行有效、对第二行 25 秒都匹配不到）。
    """
    b.scope_main(sec, sess)
    b.scope_css(sec, sess, '.el-table__row:has([data-testid="' + prefix + '-${' + var + '}"])',
                timeout=25000)


def scope_issue_row(b: p8.Builder, sec: str, sess: str, var: str) -> None:
    """按**我自己写进隐患描述里的片段**进「隐患行」作用域（理由见 scope_row 的 scope_main）。"""
    anchor = ISSUE_ANCHOR[var]
    b.scope_main(sec, sess)
    b.scope_css(sec, sess, '.el-table__row:has-text("' + anchor + '")', timeout=25000)


def open_check_drawer(b: p8.Builder, sec: str, sess: str, var: str) -> None:
    """从列表行点「打开」进检查抽屉。

    **建完检查后不要用它**：`submitCreate()` 里是 `if (data.checkId) openCheck(data.checkId)`——
    页面会自动打开新检查的抽屉，此时行内按钮已被抽屉盖住，再点就是 20s ACTION_TIMEOUT
    （task 111 三条用例都死在这一步）。建完检查一律用 `wait_check_drawer`。
    """
    scope_row(b, sec, sess, "safety-check-row", var)
    b.click(sec, sess, "p10.check.row_open")
    b.scope_main(sec, sess)
    b.wait(sec, sess, "p10.check.drawer", timeout=25000)
    b.wait(sec, sess, "p10.check.code", timeout=20000)
    b.wait_fixed(sec, sess, 500)


def wait_check_drawer(b: p8.Builder, sec: str, sess: str) -> None:
    """建完检查后等页面自动打开的抽屉（不再点行内按钮），并进入抽屉作用域。"""
    b.scope_main(sec, sess)
    b.wait(sec, sess, "p10.check.drawer", timeout=25000)
    b.scope_css(sec, sess, '[data-testid="safety-check-drawer"]', timeout=20000)
    b.wait(sec, sess, "p10.check.code", timeout=20000)
    b.wait_fixed(sec, sess, 500)


def open_issue_drawer(b: p8.Builder, sec: str, sess: str, var: str) -> None:
    scope_issue_row(b, sec, sess, var)
    b.click(sec, sess, "p10.issue.row_open")
    b.scope_main(sec, sess)
    b.wait(sec, sess, "p10.drawer", timeout=25000)
    b.scope_css(sec, sess, '[data-testid="safety-issue-drawer"]', timeout=20000)
    b.wait(sec, sess, "p10.d.status", timeout=20000)
    b.wait_fixed(sec, sess, 600)


def drawer_main(b: p8.Builder, sec: str, sess: str) -> None:
    b.scope_main(sec, sess)


def pick_device_for_check(b: p8.Builder, sec: str, sess: str, *, code_var: str,
                          name_var: str, query_var: str) -> None:
    """远程下拉必须**逐字键入**（fill 不触发 remote-method），标签按 P9 的 `编号 / 名称` 口径。"""
    b.click(sec, sess, "p10.check.create")
    b.wait(sec, sess, "p10.check.device", timeout=25000)
    b.add(b.step(sess, sec, "SELECT",
                 {"by": "label", "option": "${" + code_var + "} / ${" + name_var + "}",
                  "query": "${" + query_var + "}"}, 30000, "p10.check.device"))


def record_failed_item(b: p8.Builder, sec: str, sess: str, item_var: str, remark: str) -> None:
    """把某个检查项判成不合格：进该行 → 点第二颗单选（不合格）→ 填说明。

    页面实现（check-drawer.vue）：`safety-record-input-{itemId}` 是 el-radio-group
    （合格 = true / 不合格 = false 两颗 el-radio），点 group 容器不会改值，必须点第二颗
    label；`safety-record-remark-{itemId}` 是 el-input，testid 落在内部 <input> 上。
    """
    b.scope_main(sec, sess)          # css 作用域是叠加的，进新行前先清链
    b.scope_css(sec, sess, '.el-table__row:has([data-testid="safety-record-input-${'
                + item_var + '}"])', timeout=25000)
    b.click(sec, sess, "p10.record.fail")
    b.wait_fixed(sec, sess, 300)
    b.input(sec, sess, "p10.record.remark", remark)
    b.scope_main(sec, sess)


def select_by_query(b: p8.Builder, sec: str, sess: str, element: str, option: str,
                    query: str | None = None, timeout: int = 30000) -> None:
    params: dict = {"by": "label", "option": option}
    if query:
        params["query"] = query
    b.add(b.step(sess, sec, "SELECT", params, timeout, element))


def assign_issue(b: p8.Builder, sec: str, sess: str, *, owner_label: str, note: str) -> None:
    """指派：**刻意不碰日期控件** —— 它由 `issue.dueDate` 预填，直接点「确认指派」走的就是
    「用户什么都不改」的真实路径（P10 的回归点：DATE 列曾被序列化成 `yyyy-MM-dd HH:mm:ss`，
    后端 LocalDate.parse 直接 400）。这里先用 value_equals 断言预填值已经是规范的
    `yyyy-MM-dd`（= 指派前 DB 里的 due_date），再提交并把同一个值写回库里校对。
    """
    b.click(sec, sess, "p10.assign")
    b.wait(sec, sess, "p10.assign.owner", timeout=25000)
    select_by_query(b, sec, sess, "p10.assign.owner", owner_label)
    b.wait(sec, sess, "p10.assign.due", timeout=20000)
    b.add(b.step(sess, sec, "ASSERT",
                 {"kind": "value_equals", "expected": "${PRE_DUE}"}, 15000, "p10.assign.due"))
    b.input(sec, sess, "p10.assign.note", note)
    b.click(sec, sess, "p10.assign.submit")
    b.wait_fixed(sec, sess, 1200)


def start_rectify(b: p8.Builder, sec: str, sess: str, note: str) -> None:
    b.click(sec, sess, "p10.start")
    b.wait(sec, sess, "p10.start.submit", timeout=20000)
    b.input(sec, sess, "p10.start.note", note)
    b.click(sec, sess, "p10.start.submit")
    b.wait_fixed(sec, sess, 1100)


def submit_rectify(b: p8.Builder, sec: str, sess: str, *, note: str, evidence: str,
                   with_photo: bool) -> None:
    b.click(sec, sess, "p10.submit_rectify")
    b.wait(sec, sess, "p10.rectify.note", timeout=25000)
    b.input(sec, sess, "p10.rectify.note", note)
    b.input(sec, sess, "p10.rectify.evidence", evidence)
    if with_photo:
        select_by_query(b, sec, sess, "p10.photo.phase", "整改过程")
        b.add(b.step(sess, sec, "UPLOAD", {"files": [UPLOAD_FILE], "clear": True},
                     30000, "p10.photo.file"))
        # el-upload 是 :http-request 直传：setInputFiles 触发 change → beforeUpload → doUpload，
        # 不需要再点「上传整改过程」（那会拉起原生选文件框）
        b.wait_fixed(sec, sess, 2000)
        b.wait(sec, sess, "p10.photos")
        b.assert_text(sec, sess, "p10.photos", UPLOAD_FILE_NAME)
    b.click(sec, sess, "p10.rectify.submit")
    b.wait_fixed(sec, sess, 1400)


def recheck(b: p8.Builder, sec: str, sess: str, *, basis: str, decision: str) -> None:
    b.click(sec, sess, "p10.recheck")
    b.wait(sec, sess, "p10.recheck.basis", timeout=25000)
    b.input(sec, sess, "p10.recheck.basis", basis)
    b.click(sec, sess, "p10.recheck.pass" if decision == "PASS" else "p10.recheck.reject")
    b.wait_fixed(sec, sess, 1400)


def open_device_archive(b: p8.Builder, sec: str, sess: str, code_var: str) -> None:
    b.scope_main(sec, sess)
    b.open(sec, sess, "/asset/device")
    b.wait(sec, sess, "p10.dev.page")
    b.wait(sec, sess, "p10.dev.table")
    b.input(sec, sess, "p10.dev.filter_code", "${" + code_var + "}")
    b.click(sec, sess, "p10.dev.search")
    b.wait_fixed(sec, sess, 900)
    b.scope_css(sec, sess, '.el-table__row:has-text("${' + code_var + '}")', timeout=25000)
    b.click(sec, sess, "p10.dev.open")
    b.scope_main(sec, sess)
    b.wait(sec, sess, "p10.dev.archive", timeout=25000)
    b.wait(sec, sess, "p10.dev.service", timeout=25000)
    b.wait_fixed(sec, sess, 700)


def stop_use(b: p8.Builder, sec: str, sess: str, reason: str) -> None:
    b.wait(sec, sess, "p10.dev.stop", timeout=25000)
    b.click(sec, sess, "p10.dev.stop")
    b.wait(sec, sess, "p10.dev.stop_reason", timeout=20000)
    b.input(sec, sess, "p10.dev.stop_reason", reason)
    b.click(sec, sess, "p10.dev.stop_submit")
    b.wait_fixed(sec, sess, 1500)


def resume_use(b: p8.Builder, sec: str, sess: str, *, basis: str) -> None:
    """恢复：页面的 openResumeUse() 会**自动选中**第一条有效普通停用记录，
    所以这里不碰 hold 下拉（它的标签是「原因 · 发起人姓名」，属于易漂的展示串）。"""
    b.wait(sec, sess, "p10.dev.resume", timeout=25000)
    b.click(sec, sess, "p10.dev.resume")
    b.wait(sec, sess, "p10.dev.resume_basis", timeout=20000)
    b.input(sec, sess, "p10.dev.resume_basis", basis)
    b.click(sec, sess, "p10.dev.resume_submit")
    b.wait_fixed(sec, sess, 1500)


# ---------------------------------------------------------------- 夹具与 SQL
def user_sql(alias: str) -> str:
    return "(select user_id from sys_user where user_name = '" + USERS[alias] + "')"


def pick_fixtures(b: p8.Builder, sec: str) -> None:
    """按 asset_code / lab_code 取 id：**绝不写死 device_id**（环境恢复后自增值会回到快照位置）。"""
    b.pick(sec, "select lab_id from asset_lab where lab_code = '" + FIXTURE_LAB_CODE
               + "' and del_flag = '0'", ["FIX_LAB=lab_id"], name="pick_fixture_lab")
    b.pick(sec, "select device_id, asset_code, device_name from asset_device "
               "where asset_code = '" + FIXTURE_DEVICE_1 + "' and del_flag = '0'",
           ["D1=device_id", "D1_CODE=asset_code", "D1_NAME=device_name"],
           name="pick_fixture_d1")
    b.pick(sec, "select device_id, asset_code, device_name from asset_device "
               "where asset_code = '" + FIXTURE_DEVICE_2 + "' and del_flag = '0'",
           ["D2=device_id", "D2_CODE=asset_code", "D2_NAME=device_name"],
           name="pick_fixture_d2")
    b.pick(sec, "select manager_user_id from asset_lab where lab_code = '" + FIXTURE_LAB_CODE
               + "' and del_flag = '0'", ["MGR_UID=manager_user_id"], name="pick_lab_manager_uid")
    b.pick(sec, "select u.user_id, u.nick_name from sys_user u where u.user_name = '"
           + USERS[MANAGER] + "'", ["MGR_UID_CHECK=user_id", "MGR_NAME=nick_name"],
           name="pick_manager")
    b.pick(sec, "select user_id, nick_name from sys_user where user_name = '" + USERS[INSPECTOR]
           + "'", ["INSP_UID=user_id", "INSP_NAME=nick_name"], name="pick_inspector")
    b.pick(sec, "select user_id, nick_name from sys_user where user_name = '" + USERS[TECH]
           + "'", ["TECH_UID=user_id", "TECH_NAME=nick_name"], name="pick_technician")
    b.pick(sec, "select user_id from sys_user where user_name = '" + USERS[CLERK]
           + "'", ["CLERK_UID=user_id"], name="pick_clerk")
    b.pick(sec, "select user_id, nick_name from sys_user where user_name = '" + USERS[STUDENT]
           + "'", ["STUDENT_UID=user_id", "STUDENT_NAME=nick_name"], name="pick_student")
    b.pick(sec, "select item_id from asset_safety_item where item_code = '" + ITEM_HIGH
               + "' and enabled = '0'", ["ITEM_HIGH_ID=item_id"], name="pick_item_high")
    b.pick(sec, "select item_id from asset_safety_item where item_code = '" + ITEM_LOW
               + "' and enabled = '0'", ["ITEM_LOW_ID=item_id"], name="pick_item_low")
    b.pick(sec, "select item_name from asset_safety_item where item_code = '" + ITEM_HIGH
               + "'", ["ITEM_HIGH_NAME=item_name"], name="pick_item_high_name")
    b.pick(sec, "select item_name from asset_safety_item where item_code = '" + ITEM_LOW
               + "'", ["ITEM_LOW_NAME=item_name"], name="pick_item_low_name")
    # 指派下拉的候选来自 /asset/people/options → normalizeUserOptions：
    # 后端只给 {userId, displayName}，没有 roleLabel，所以标签就是 displayName
    # （`coalesce(nullif(trim(nick_name),''), user_name)`，见 AssetPeopleMapper.xml）。
    b.pick(sec, "select coalesce(nullif(trim(u.nick_name), ''), u.user_name) as label "
               "from sys_user u where u.user_name = '" + USERS[TECH] + "'",
           ["TECH_LABEL=label"], name="pick_technician_label")
    b.db(sec, "select case when count(*) = 1 then 1 else 0 end as c from asset_lab "
              "where lab_code = '" + FIXTURE_LAB_CODE + "' and del_flag = '0'",
         ["c=1"], name="fixture_lab_exists")
    b.db(sec, "select case when count(*) = 2 then 1 else 0 end as c from asset_device "
              "where asset_code in ('" + FIXTURE_DEVICE_1 + "', '" + FIXTURE_DEVICE_2 + "') "
              "and del_flag = '0'", ["c=1"], name="fixture_devices_exist")
    # 停用/恢复只限本实验室现任负责人；lab 的 manager 必须就是 lab_manager01
    b.db(sec, "select case when manager_user_id = " + user_sql(MANAGER) + " then 1 else 0 end as c "
              "from asset_lab where lab_code = '" + FIXTURE_LAB_CODE + "'",
         ["c=1"], name="fixture_lab_manager_is_lab_manager01")


def db_device_clean(b: p8.Builder, sec: str, device_var: str, tag: str) -> None:
    """本机开始前必须是干净的：没有未结限制、没有有效普通停用。

    用例各自只看自己那台（A/C 用 D01、B 用 D02）；别把另一台的残留算到自己头上。
    """
    b.db(sec, "select count(*) as c from asset_device_restriction where device_id = :D "
              "and active_marker = 0", ["c=0"], ["D=" + device_var],
         name=tag + "_no_active_restriction")
    b.db(sec, "select count(*) as c from asset_device_hold where device_id = :D "
              "and active_marker = 0", ["c=0"], ["D=" + device_var],
         name=tag + "_no_active_hold")


def db_check_gate(b: p8.Builder, sec: str, var: str, *, status: str, result: str | None,
                  name: str) -> None:
    """检查行门禁。PLANNED 阶段 `result` 还没有意义（列 NOT NULL，后端可能先写 'PASS'/空串），
    所以只有给了 result 才断言结论；状态与检查人是硬断言。"""
    expect = ["status=" + status, "by_inspector=1"]
    if result is not None:
        expect.append("result=" + result)
    b.db(sec, "select status, result, case when checker_user_id = " + user_sql(INSPECTOR)
              + " then 1 else 0 end as by_inspector from asset_safety_check where check_id = :C",
         expect, ["C=" + var], name=name)


def db_issue_status(b: p8.Builder, sec: str, var: str, status: str, name: str) -> None:
    b.db(sec, "select case when status = '" + status + "' then 1 else 0 end as c "
              "from asset_safety_issue where issue_id = :I", ["c=1"], ["I=" + var], name=name)


def db_issue_assigned(b: p8.Builder, sec: str, var: str, name: str,
                      due_literal: str | None = None, due_var: str | None = None) -> None:
    """`due_literal` 给构建期字面量（弹窗手填的批量指派），`due_var` 给运行期变量（页面预填）。

    注意：ASSERT_DB 的 SQL 里**不许**出现 `${}`（平台会 400「请改用 :NAME 占位符」），
    所以运行期那一路必须走 `:DUE` 绑定。
    """
    if due_var:
        cond, params = ":DUE", ["I=" + var, "DUE=" + due_var]
    else:
        cond, params = "'" + str(due_literal) + "'", ["I=" + var]
    b.db(sec, "select case when status = 'ASSIGNED' and owner_user_id = " + user_sql(TECH)
              + " and date(due_date) = " + cond + " then 1 else 0 end as c "
              "from asset_safety_issue where issue_id = :I", ["c=1"], params, name=name)


def pick_pre_due(b: p8.Builder, sec: str, var: str, name: str) -> None:
    """指派前先取该隐患现有的整改期限（页面就是拿它预填控件）。

    **不能**用 `date_format(..., '%Y-%m-%d')`：PICK_DATA/ASSERT_DB 的 SQL 走 pymysql 的 `%s`
    插值，裸 `%Y` 直接 `ValueError: unsupported format character 'Y'`（task 114 两条用例死在这）。
    改成 concat + lpad，一个 `%` 都不出现。
    """
    b.pick(sec, "select concat(year(due_date), '-', lpad(month(due_date), 2, '0'), '-', "
               "lpad(day(due_date), 2, '0')) as due from asset_safety_issue where issue_id = :I",
           ["PRE_DUE=due"], ["I=" + var], name=name)


def pick_cur_date(b: p8.Builder, sec: str, name: str) -> None:
    """批量指派用「今天」这一格（同 pick_pre_due 的理由：SQL 里不出现任何 `%`）。"""
    b.pick(sec, "select concat(year(curdate()), '-', lpad(month(curdate()), 2, '0'), '-', "
               "lpad(day(curdate()), 2, '0')) as today", ["CUR_DATE=today"], name=name)


def db_restriction_active(b: p8.Builder, sec: str, var: str, device_var: str, code: str,
                          name: str) -> None:
    b.db(sec, "select count(*) as c from asset_device_restriction where device_id = :D "
              "and source_type = 'SAFETY_ISSUE' and source_id = :I "
              "and restriction_code = '" + code + "' and active_marker = 0",
         ["c=1"], ["D=" + device_var, "I=" + var], name=name)


def db_restriction_released(b: p8.Builder, sec: str, var: str, name: str,
                            device_var: str | None = None) -> None:
    sql = ("select count(*) as c from asset_device_restriction where source_type = 'SAFETY_ISSUE' "
           "and source_id = :I and active_marker = 0")
    params = ["I=" + var]
    if device_var:
        sql = sql.replace("source_id = :I", "source_id = :I and device_id = :D")
        params.append("D=" + device_var)
    b.db(sec, sql, ["c=0"], params, name=name)


def db_device_service(b: p8.Builder, sec: str, device_var: str, status: str, name: str) -> None:
    b.db(sec, "select case when service_status = '" + status + "' then 1 else 0 end as c "
              "from asset_device where device_id = :D", ["c=1"], ["D=" + device_var], name=name)


def db_device_not_stopped(b: p8.Builder, sec: str, device_var: str, name: str) -> None:
    b.db(sec, "select case when service_status <> 'STOPPED' then 1 else 0 end as c "
              "from asset_device where device_id = :D", ["c=1"], ["D=" + device_var], name=name)


def db_no_active_safety(b: p8.Builder, sec: str, device_var: str, name: str) -> None:
    b.db(sec, "select count(*) as c from asset_device_restriction where device_id = :D "
              "and substring(source_type, 1, 6) = 'SAFETY' and active_marker = 0", ["c=0"],
         ["D=" + device_var], name=name)


# ---------------------------------------------------------------- 用例 A
def build_case_a(mark: str, elements: dict[str, int]) -> p8.Builder:
    b = p8.Builder(mark, elements)

    sec = "P10-01 夹具与登录"
    b.login(sec, CLERK)                       # DB_SESSION 宿主：DB 类步骤都挂在它上面
    pick_fixtures(b, sec)
    db_device_clean(b, sec, "D1", "fixture_a_d1")
    b.login(sec, INSPECTOR)
    open_safety(b, sec, INSPECTOR, "check")
    b.wait(sec, INSPECTOR, "p10.check.table")

    # ---- 1) 建检查任务（PLANNED）----
    sec = "P10-01 建立检查任务"
    pick_device_for_check(b, sec, INSPECTOR, code_var="D1_CODE", name_var="D1_NAME",
                          query_var="D1_CODE")
    b.input(sec, INSPECTOR, "p10.check.note", mark + "-A 电气与现场安全检查任务")
    b.click(sec, INSPECTOR, "p10.check.create_submit")
    b.wait_fixed(sec, INSPECTOR, 1200)
    b.pick(sec, "select check_id, check_code from asset_safety_check "
               "where device_id = :D1 and locate('" + mark + "-A', plan_note) > 0 "
               "order by check_id desc limit 1", ["CHK_A=check_id", "CHK_A_CODE=check_code"],
           ["D1=D1"], name="pick_check_a")
    db_check_gate(b, sec, "CHK_A", status="PLANNED", result=None, name="check_a_planned")
    scope_row(b, sec, INSPECTOR, "safety-check-open", "CHK_A")
    b.assert_text(sec, INSPECTOR, "p10.check.row_status", LABEL_CHECK_PLANNED)
    b.scope_main(sec, INSPECTOR)
    wait_check_drawer(b, sec, INSPECTOR)          # 建完检查页面会自动开抽屉
    b.assert_text(sec, INSPECTOR, "p10.check.code", "${CHK_A_CODE}")
    b.assert_text(sec, INSPECTOR, "p10.check.status", LABEL_CHECK_PLANNED)

    # ---- 2) 录入检查记录：HIGH 项 + LOW 项不合格 → 2 条隐患（HIGH 自动暂停）----
    sec = "P10-01 录入检查记录"
    record_failed_item(b, sec, INSPECTOR, "ITEM_HIGH_ID", mark + "-A 漏电保护器动作电流超标")
    record_failed_item(b, sec, INSPECTOR, "ITEM_LOW_ID", mark + "-A 现场标识缺失")
    b.click(sec, INSPECTOR, "p10.record.submit")
    b.wait_fixed(sec, INSPECTOR, 1600)
    b.wait(sec, INSPECTOR, "p10.check.result")
    b.assert_text(sec, INSPECTOR, "p10.check.result", LABEL_RESULT_ISSUE)
    db_check_gate(b, sec, "CHK_A", status="SUBMITTED", result="ISSUE", name="check_a_submitted")
    b.pick(sec, "select issue_id from asset_safety_issue where check_id = :C and severity = 'HIGH' "
               "order by issue_id asc limit 1", ["I_HIGH=issue_id"], ["C=CHK_A"],
           name="pick_issue_high")
    b.pick(sec, "select issue_id from asset_safety_issue where check_id = :C and severity = 'LOW' "
               "order by issue_id asc limit 1", ["I_LOW=issue_id"], ["C=CHK_A"],
           name="pick_issue_low")
    b.db(sec, "select count(*) as c from asset_safety_issue where check_id = :C "
              "and status = 'OPEN'", ["c=2"], ["C=CHK_A"], name="two_open_issues")
    # 没有 item_id 列（066 没加）：用「描述以检查项名开头」把隐患绑回检查项
    b.db(sec, "select severity, status, "
              "case when locate(:NAME, description) = 1 then 1 else 0 end as by_item "
              "from asset_safety_issue where issue_id = :I",
         ["severity=HIGH", "status=OPEN", "by_item=1"],
         ["I=I_HIGH", "NAME=ITEM_HIGH_NAME"], name="high_issue_from_record")
    b.db(sec, "select severity, "
              "case when locate(:NAME, description) = 1 then 1 else 0 end as by_item "
              "from asset_safety_issue where issue_id = :I",
         ["severity=LOW", "by_item=1"], ["I=I_LOW", "NAME=ITEM_LOW_NAME"],
         name="low_issue_from_record")
    # HIGH 登记即自动暂停：限制 + 投影
    db_restriction_active(b, sec, "I_HIGH", "D1", "SAFETY_ISSUE_HIGH", name="auto_pause_restriction")
    db_device_service(b, sec, "D1", "STOPPED", name="device_stopped_after_high")
    b.db(sec, "select case when paused = '1' and pause_restriction_id is not null then 1 else 0 end "
              "as c from asset_safety_issue where issue_id = :I", ["c=1"], ["I=I_HIGH"],
         name="issue_marked_paused")

    # ---- 3) 补登第三条隐患（MEDIUM，不暂停）----
    sec = "P10-01 补登第三条隐患"
    b.input(sec, INSPECTOR, "p10.finding.desc", mark + "-A 水气路渗漏（补登，不暂停）")
    select_by_query(b, sec, INSPECTOR, "p10.finding.severity", LABEL_SEVERITY_MEDIUM)
    b.click(sec, INSPECTOR, "p10.finding.submit")
    b.wait_fixed(sec, INSPECTOR, 1400)
    b.pick(sec, "select issue_id from asset_safety_issue where check_id = :C and severity = 'MEDIUM' "
               "order by issue_id desc limit 1", ["I_MED=issue_id"], ["C=CHK_A"],
           name="pick_issue_medium")
    b.db(sec, "select count(*) as c from asset_safety_issue where check_id = :C", ["c=3"],
         ["C=CHK_A"], name="three_issues_total")
    b.db(sec, "select count(*) as c from asset_device_restriction where device_id = :D "
              "and source_type = 'SAFETY_ISSUE' and active_marker = 0", ["c=1"],
         ["D=D1"], name="medium_finding_no_new_pause")
    b.db(sec, "select case when status = 'OPEN' and owner_user_id is null then 1 else 0 end as c "
              "from asset_safety_issue where issue_id = :I", ["c=1"], ["I=I_MED"],
         name="medium_issue_open_unassigned")

    # ---- 4) 批量指派（lab_manager01 持 SAFETY_ASSIGN；inspector 当前没有该能力）----
    sec = "P10-01 批量指派整改人"
    pick_cur_date(b, sec, "pick_cur_date_a")      # 下面在日期面板里点「今天」
    drawer_main(b, sec, INSPECTOR)
    b.login(sec, MANAGER)
    open_safety(b, sec, MANAGER, "issue", keyword=mark)
    for var in ("I_HIGH", "I_LOW", "I_MED"):
        scope_issue_row(b, sec, MANAGER, var)
        b.click(sec, MANAGER, "p10.issue.select")
        b.wait_fixed(sec, MANAGER, 200)
    b.scope_main(sec, MANAGER)
    b.click(sec, MANAGER, "p10.batch.assign")
    b.wait(sec, MANAGER, "p10.batch.rectifier", timeout=25000)
    select_by_query(b, sec, MANAGER, "p10.batch.rectifier", "${TECH_LABEL}")
    b.input(sec, MANAGER, "p10.batch.note", mark + "-A 批量指派：电气隐患 + 现场标识")
    # 日期面板是向下展开的：点开 → 点「今天」这一格（面板随即关闭、模型写入 today），
    # 不用 fill（fill 会留下挡住底部按钮的浮层，task 116/117 都因此 20s ACTION_TIMEOUT）
    b.click(sec, MANAGER, "p10.batch.due")
    b.wait(sec, MANAGER, "p10.batch.today", timeout=20000)
    b.click(sec, MANAGER, "p10.batch.today")
    b.wait_fixed(sec, MANAGER, 400)
    b.click(sec, MANAGER, "p10.batch.submit")
    b.wait_fixed(sec, MANAGER, 1500)
    db_issue_assigned(b, sec, "I_HIGH", "high_assigned", due_var="CUR_DATE")
    db_issue_assigned(b, sec, "I_LOW", "low_assigned", due_var="CUR_DATE")
    db_issue_assigned(b, sec, "I_MED", "medium_assigned", due_var="CUR_DATE")
    b.db(sec, "select count(*) as c from asset_safety_issue where check_id = :C "
              "and status = 'ASSIGNED' and owner_user_id = " + user_sql(TECH),
         ["c=3"], ["C=CHK_A"], name="three_assigned_to_technician")

    # ---- 5) 整改：开工 + 整改照片 + 提交（我的整改页签）----
    sec = "P10-01 整改开工与提交"
    b.login(sec, TECH)
    open_safety(b, sec, TECH, "mine", keyword=mark)
    open_issue_drawer(b, sec, TECH, "I_HIGH")
    b.assert_text(sec, TECH, "p10.d.status", LABEL_ISSUE_ASSIGNED)
    b.assert_text(sec, TECH, "p10.d.next", "下一步")
    b.assert_text(sec, TECH, "p10.d.owner", "${TECH_NAME}")
    b.assert_text(sec, TECH, "p10.d.overdue", "未逾期")
    b.assert_text(sec, TECH, "p10.d.paused", "已暂停")
    b.assert_text(sec, TECH, "p10.d.restriction", "SAFETY_ISSUE_HIGH")
    start_rectify(b, sec, TECH, mark + "-A 已断电挂牌，开始更换漏电保护器")
    db_issue_status(b, sec, "I_HIGH", "RECTIFYING", "high_rectifying")
    submit_rectify(b, sec, TECH,
                   note=mark + "-A 已更换漏电保护器并做通电与动作电流测试，绝缘合格",
                   evidence=mark + "-A 整改证据：更换记录 + 通电测试记录", with_photo=True)
    b.db(sec, "select case when status = 'WAIT_RECHECK' and rectification_by = " + user_sql(TECH)
              + " and rectification_at is not null and rework_count = 0 then 1 else 0 end as c "
              "from asset_safety_issue where issue_id = :I", ["c=1"], ["I=I_HIGH"],
         name="high_wait_recheck")
    b.db(sec, "select count(*) as c from asset_safety_issue_attachment where issue_id = :I "
              "and phase = 'RECTIFY' and del_flag = '0'", ["c=1"], ["I=I_HIGH"],
         name="rectify_photo_stored")

    # 第二条：只填证据说明（≥10 字）不传照片，证明「照片 或 说明」二选一
    drawer_main(b, sec, TECH)
    open_safety(b, sec, TECH, "mine", keyword=mark)
    open_issue_drawer(b, sec, TECH, "I_LOW")
    start_rectify(b, sec, TECH, mark + "-A 开始补齐现场标识")
    submit_rectify(b, sec, TECH, note=mark + "-A 已按标准补齐标识牌与警示线",
                   evidence=mark + "-A 证据说明：标识牌照片另行归档，现场已复核", with_photo=False)
    db_issue_status(b, sec, "I_LOW", "WAIT_RECHECK", "low_wait_recheck")
    b.db(sec, "select count(*) as c from asset_safety_issue_attachment where issue_id = :I "
              "and phase = 'RECTIFY'", ["c=0"], ["I=I_LOW"], name="low_no_photo_ok")

    # 第三条（补登的 MEDIUM）也要走完整改才能复查 —— 否则它停在 ASSIGNED，
    # 复查按钮不存在（task 118 case1 step290 就是漏了这一步）
    drawer_main(b, sec, TECH)
    open_safety(b, sec, TECH, "mine", keyword=mark)
    open_issue_drawer(b, sec, TECH, "I_MED")
    start_rectify(b, sec, TECH, mark + "-A 开始处理水气路渗漏")
    submit_rectify(b, sec, TECH, note=mark + "-A 已更换密封圈并做 0.6MPa 保压测试",
                   evidence=mark + "-A 证据说明：保压 30 分钟无压降，维修记录已归档", with_photo=False)
    db_issue_status(b, sec, "I_MED", "WAIT_RECHECK", "medium_wait_recheck")

    # ---- 6) 负向：整改人不能自己复查（能力/职责分离都要拦住）----
    sec = "P10-01 负向：整改人复查被拒"
    b.req(TECH, sec, "POST", "/dev-api/asset/safety/issues/${I_HIGH}/recheck",
          '{"decision": "PASS", "basis": "' + mark + '-A 整改人自批尝试", "version": 0,'
          ' "idempotencyKey": "' + mark.replace(":", "-") + '-A-selfrecheck"}', "RECHECK_SELF")
    b.expect_path(TECH, sec, "/safety/issues/${I_HIGH}/recheck", "code", "403", "POST", status=403)
    db_issue_status(b, sec, "I_HIGH", "WAIT_RECHECK", "high_still_wait_after_denied")

    # ---- 7) 独立复查：三条全 PASS ----
    sec = "P10-01 独立复查通过"
    b.login(sec, INSPECTOR)
    open_safety(b, sec, INSPECTOR, "issue", keyword=mark)
    open_issue_drawer(b, sec, INSPECTOR, "I_HIGH")
    b.assert_text(sec, INSPECTOR, "p10.d.status", LABEL_ISSUE_WAIT)
    b.assert_text(sec, INSPECTOR, "p10.d.rework", "0")
    recheck(b, sec, INSPECTOR, basis=mark + "-A 现场复核：漏电保护动作电流 28mA，标识齐全，通过",
            decision="PASS")
    b.assert_text(sec, INSPECTOR, "p10.d.status", LABEL_ISSUE_CLOSED)
    # 闭环即释放本条限制：页面上的「安全限制」提示条必须消失（不是只靠库）
    b.wait(sec, INSPECTOR, "p10.d.restriction", kind="hidden", timeout=20000)
    b.assert_text(sec, INSPECTOR, "p10.d.events", "RECHECK_PASS")
    db_issue_status(b, sec, "I_HIGH", "CLOSED", "high_closed")
    b.db(sec, "select case when closed_at is not null and recheck_by = " + user_sql(INSPECTOR)
              + " and recheck_by <> rectification_by and recheck_note is not null then 1 else 0 end "
              "as c from asset_safety_issue where issue_id = :I", ["c=1"], ["I=I_HIGH"],
         name="high_independent_recheck")
    db_restriction_released(b, sec, "I_HIGH", "high_restriction_released", device_var="D1")
    db_device_service(b, sec, "D1", "READY", name="device_ready_after_high_closed")

    for var, tag in (("I_LOW", "low"), ("I_MED", "medium")):
        drawer_main(b, sec, INSPECTOR)
        open_safety(b, sec, INSPECTOR, "issue", keyword=mark)
        open_issue_drawer(b, sec, INSPECTOR, var)
        recheck(b, sec, INSPECTOR, basis=mark + "-A 现场复核通过（" + tag + "）", decision="PASS")
        db_issue_status(b, sec, var, "CLOSED", tag + "_closed")

    # ---- 8) 终局断言（≥8 条）----
    sec = "P10-01 终局断言"
    b.db(sec, "select count(*) as c from asset_safety_issue where check_id = :C and status = 'CLOSED'",
         ["c=3"], ["C=CHK_A"], name="final_three_closed")
    b.db(sec, "select count(*) as c from asset_safety_issue where check_id = :C "
              "and recheck_by = " + user_sql(INSPECTOR) + " and closed_at is not null",
         ["c=3"], ["C=CHK_A"], name="final_recheck_by_inspector")
    b.db(sec, "select count(*) as c from asset_safety_issue where check_id = :C "
              "and recheck_by = rectification_by", ["c=0"], ["C=CHK_A"],
         name="final_no_self_review")
    b.db(sec, "select count(*) as c from asset_device_restriction where device_id = :D "
              "and substring(source_type, 1, 6) = 'SAFETY' and active_marker = 0", ["c=0"], ["D=D1"],
         name="final_no_active_safety_restriction")
    b.db(sec, "select case when service_status = 'READY' then 1 else 0 end as c "
              "from asset_device where device_id = :D", ["c=1"], ["D=D1"],
         name="final_device_ready")
    b.db(sec, "select case when lifecycle_status = 'REGISTERED' then 1 else 0 end as c "
              "from asset_device where device_id = :D", ["c=1"], ["D=D1"],
         name="final_lifecycle_untouched")
    b.db(sec, "select case when count(*) >= 12 then 1 else 0 end as c "
              "from asset_safety_issue_event where issue_id in (:H, :L, :M)", ["c=1"],
         ["H=I_HIGH", "L=I_LOW", "M=I_MED"], name="final_event_rows")
    b.db(sec, "select "
              "(select count(*) from asset_safety_issue_event where issue_id = :H and action = 'ASSIGN') as asg, "
              "(select count(*) from asset_safety_issue_event where issue_id = :H and action = 'START') as st, "
              "(select count(*) from asset_safety_issue_event where issue_id = :H and action = 'SUBMIT') as sub, "
              "(select count(*) from asset_safety_issue_event where issue_id = :H and action = 'RECHECK_PASS') as ps, "
              "(select count(*) from asset_safety_issue_event where issue_id = :H and action = 'PAUSE') as pz",
         ["asg=1", "st=1", "sub=1", "ps=1"], ["H=I_HIGH"], name="final_high_event_actions")
    b.db(sec, "select count(*) as c from asset_safety_impact where issue_id in (:H, :L, :M)",
         ["c=0"], ["H=I_HIGH", "L=I_LOW", "M=I_MED"], name="final_no_impact_expected")
    b.db(sec, "select count(*) as c from asset_device_occupancy where device_id = :D "
              "and release_seq = 0", ["c=0"], ["D=D1"], name="final_no_occupancy")
    b.db(sec, "select count(*) as c from asset_safety_check where device_id = :D "
              "and status = 'SUBMITTED'", ["c=1"], ["D=D1"], name="final_single_check")
    return b


# ---------------------------------------------------------------- 用例 B
def api_borrow_device(b: p8.Builder, sec: str, mark: str) -> None:
    """前置业务关系：student01 借出 D02（四步，P5 接口）。P10 不改这些单据，只登记影响快照。"""
    key = mark.replace(":", "-") + "-loan"
    b.login(sec, STUDENT)
    b.req(STUDENT, sec, "POST", "/dev-api/asset/loans",
          '{"deviceId": ${D2}, "purpose": "' + mark + '-B 借出后设备被安全暂停",'
          ' "borrowTime": "2099-01-01 00:00:00", "expectedReturnTime": "2099-01-03 00:00:00",'
          ' "idempotencyKey": "' + key + '-create"}', "LOAN_CREATE")
    b.expect_path(STUDENT, sec, "/asset/loans", "code", "200", "POST", status=200)
    b.pick(sec, "select loan_id, loan_code from asset_loan where device_id = :D2 "
               "and borrower_user_id = " + user_sql(STUDENT) + " order by loan_id desc limit 1",
           ["L=loan_id", "L_CODE=loan_code"], ["D2=D2"], name="pick_loan")
    b.pick(sec, "select version from asset_loan where loan_id = :L", ["LV=version"], ["L=L"],
           name="pick_loan_v1")
    b.login(sec, MANAGER)
    b.req(MANAGER, sec, "POST", "/dev-api/asset/loans/${L}/approve",
          '{"decision": "APPROVE", "comment": "' + mark + '-B 同意借用", "version": ${LV},'
          ' "idempotencyKey": "' + key + '-approve"}', "LOAN_APPROVE")
    b.expect_path(MANAGER, sec, "/approve", "code", "200", "POST", status=200)
    b.pick(sec, "select version from asset_loan where loan_id = :L", ["LV2=version"], ["L=L"],
           name="pick_loan_v2")
    b.login(sec, CLERK)
    b.req(CLERK, sec, "POST", "/dev-api/asset/loans/${L}/handover",
          '{"recipientUserId": ${STUDENT_UID}, "accessoryCheck": "齐全",'
          ' "conditionNote": "外观正常", "version": ${LV2}, "idempotencyKey": "' + key + '-handover"}',
          "LOAN_HANDOVER")
    b.expect_path(CLERK, sec, "/handover", "code", "200", "POST", status=200)
    b.pick(sec, "select version from asset_loan where loan_id = :L", ["LV3=version"], ["L=L"],
           name="pick_loan_v3")
    b.login(sec, STUDENT)
    b.req(STUDENT, sec, "POST", "/dev-api/asset/loans/${L}/receive",
          '{"decision": "RECEIVE", "comment": "已收到", "version": ${LV3},'
          ' "idempotencyKey": "' + key + '-receive"}', "LOAN_RECEIVE")
    b.expect_path(STUDENT, sec, "/receive", "code", "200", "POST", status=200)
    b.db(sec, "select case when loan_status = 'BORROWED' and actual_return_time is null "
              "then 1 else 0 end as c from asset_loan where loan_id = :L", ["c=1"], ["L=L"],
         name="loan_borrowed_before_pause")
    b.db(sec, "select count(*) as c from asset_device_occupancy where device_id = :D "
              "and source_type = 'LOAN' and source_id = :L and release_seq = 0",
         ["c=1"], ["D=D2", "L=L"], name="loan_occupancy_before_pause")


def build_case_b(mark: str, elements: dict[str, int]) -> p8.Builder:
    b = p8.Builder(mark, elements)

    sec = "P10-02 夹具与在借关系"
    b.login(sec, CLERK)
    pick_fixtures(b, sec)
    db_device_clean(b, sec, "D2", "fixture_b_d2")
    api_borrow_device(b, sec, mark)

    # ---- 1) HIGH 隐患自动暂停 ----
    sec = "P10-02 检查与 HIGH 隐患"
    b.login(sec, INSPECTOR)
    open_safety(b, sec, INSPECTOR, "check")
    pick_device_for_check(b, sec, INSPECTOR, code_var="D2_CODE", name_var="D2_NAME",
                          query_var="D2_CODE")
    b.input(sec, INSPECTOR, "p10.check.note", mark + "-B 在借设备安全检查（漏电隐患）")
    b.click(sec, INSPECTOR, "p10.check.create_submit")
    b.wait_fixed(sec, INSPECTOR, 1200)
    b.pick(sec, "select check_id, check_code from asset_safety_check where device_id = :D2 "
               "and locate('" + mark + "-B', plan_note) > 0 order by check_id desc limit 1",
           ["CHK_B=check_id", "CHK_B_CODE=check_code"], ["D2=D2"], name="pick_check_b")
    db_check_gate(b, sec, "CHK_B", status="PLANNED", result=None, name="check_b_planned")
    wait_check_drawer(b, sec, INSPECTOR)          # 建完检查页面会自动开抽屉
    b.assert_text(sec, INSPECTOR, "p10.check.code", "${CHK_B_CODE}")
    record_failed_item(b, sec, INSPECTOR, "ITEM_HIGH_ID", mark + "-B 漏电保护器失效，立即停用")
    b.click(sec, INSPECTOR, "p10.record.submit")
    b.wait_fixed(sec, INSPECTOR, 1600)
    b.wait(sec, INSPECTOR, "p10.check.result")
    b.assert_text(sec, INSPECTOR, "p10.check.result", LABEL_RESULT_ISSUE)
    db_check_gate(b, sec, "CHK_B", status="SUBMITTED", result="ISSUE", name="check_b_submitted")
    b.pick(sec, "select issue_id from asset_safety_issue where check_id = :C order by issue_id asc "
               "limit 1", ["I_B=issue_id"], ["C=CHK_B"], name="pick_issue_b")
    b.db(sec, "select severity, status from asset_safety_issue where issue_id = :I",
         ["severity=HIGH", "status=OPEN"], ["I=I_B"], name="issue_b_high_open")
    db_restriction_active(b, sec, "I_B", "D2", "SAFETY_ISSUE_HIGH", name="issue_b_auto_pause")
    db_device_service(b, sec, "D2", "STOPPED", name="device_b_stopped")
    b.db(sec, "select count(*) as c from asset_safety_impact where issue_id = :I "
              "and source_kind = 'LOAN' and source_id = :L and status_snapshot = 'BORROWED'",
         ["c=1"], ["I=I_B", "L=L"], name="impact_loan_snapshot")
    # 原借用原样：状态、占用、单据一条不少
    b.db(sec, "select case when loan_status = 'BORROWED' and actual_return_time is null then 1 else 0 end "
              "as c from asset_loan where loan_id = :L", ["c=1"], ["L=L"],
         name="loan_kept_after_pause")
    b.db(sec, "select count(*) as c from asset_device_occupancy where device_id = :D2 "
              "and source_type = 'LOAN' and source_id = :L and release_seq = 0",
         ["c=1"], ["D2=D2", "L=L"], name="occupancy_kept_after_pause")

    # ---- 2) 暂停后新借出必须 409（统一可用性）----
    sec = "P10-02 暂停后新借出被拦"
    b.login(sec, STUDENT)
    b.req(STUDENT, sec, "POST", "/dev-api/asset/loans",
          '{"deviceId": ${D2}, "purpose": "' + mark + '-B 暂停后新借用尝试",'
          ' "borrowTime": "2099-02-01 00:00:00", "expectedReturnTime": "2099-02-02 00:00:00",'
          ' "idempotencyKey": "' + mark.replace(":", "-") + '-B-blocked"}', "LOAN_BLOCKED")
    b.expect_path(STUDENT, sec, "/asset/loans", "data.errorCode", "ASSET_RESTRICTED", "POST",
                  status=409)
    b.db(sec, "select count(*) as c from asset_loan where device_id = :D2",
         ["c=1"], ["D2=D2"], name="no_new_loan_row")

    # ---- 3) 指派 + 整改提交 ----
    sec = "P10-02 指派与整改提交"
    pick_pre_due(b, sec, "I_B", "pick_pre_due_b")      # 页面预填的就是这个值
    b.login(sec, MANAGER)
    open_safety(b, sec, MANAGER, "issue", keyword=mark)
    open_issue_drawer(b, sec, MANAGER, "I_B")
    b.assert_text(sec, MANAGER, "p10.d.status", LABEL_ISSUE_OPEN)
    b.assert_text(sec, MANAGER, "p10.d.paused", "已暂停")
    b.assert_text(sec, MANAGER, "p10.d.restriction", "SAFETY_ISSUE_HIGH")
    b.assert_text(sec, MANAGER, "p10.d.impacts", "${L_CODE}")
    assign_issue(b, sec, MANAGER, owner_label="${TECH_LABEL}",
                 note=mark + "-B 立即停用并更换漏电保护器，整改后提交证据")
    db_issue_assigned(b, sec, "I_B", "issue_b_assigned", due_var="PRE_DUE")
    b.assert_text(sec, MANAGER, "p10.d.due", "${PRE_DUE}")
    drawer_main(b, sec, MANAGER)

    b.login(sec, TECH)
    open_safety(b, sec, TECH, "mine", keyword=mark)
    open_issue_drawer(b, sec, TECH, "I_B")
    start_rectify(b, sec, TECH, mark + "-B 已挂牌停用，开始更换漏电保护器")
    submit_rectify(b, sec, TECH, note=mark + "-B 已更换漏电保护器，动作电流 26mA 合格",
                   evidence=mark + "-B 整改证据：更换记录 + 动作电流测试", with_photo=True)
    db_issue_status(b, sec, "I_B", "WAIT_RECHECK", "issue_b_wait_recheck")

    # ---- 4) 复查退回 → REWORK（限制不动）----
    sec = "P10-02 复查退回"
    b.login(sec, INSPECTOR)
    open_safety(b, sec, INSPECTOR, "issue", keyword=mark)
    open_issue_drawer(b, sec, INSPECTOR, "I_B")
    recheck(b, sec, INSPECTOR, basis=mark + "-B 退回：未提供绝缘电阻测试记录", decision="REJECT")
    b.assert_text(sec, INSPECTOR, "p10.d.status", LABEL_ISSUE_REWORK)
    b.assert_text(sec, INSPECTOR, "p10.d.rework", "1")
    b.db(sec, "select case when status = 'REWORK' and rework_count = 1 then 1 else 0 end as c "
              "from asset_safety_issue where issue_id = :I", ["c=1"], ["I=I_B"],
         name="issue_b_rework")
    db_restriction_active(b, sec, "I_B", "D2", "SAFETY_ISSUE_HIGH", name="restriction_kept_on_reject")
    db_device_service(b, sec, "D2", "STOPPED", name="device_still_stopped_on_reject")
    b.db(sec, "select case when loan_status = 'BORROWED' then 1 else 0 end as c "
              "from asset_loan where loan_id = :L", ["c=1"], ["L=L"],
         name="loan_untouched_on_reject")

    # ---- 5) 再次整改 → 再提交 ----
    sec = "P10-02 再次整改"
    drawer_main(b, sec, INSPECTOR)
    b.login(sec, TECH)
    open_safety(b, sec, TECH, "mine", keyword=mark)
    open_issue_drawer(b, sec, TECH, "I_B")
    start_rectify(b, sec, TECH, mark + "-B 按退回意见补做绝缘电阻测试")
    submit_rectify(b, sec, TECH, note=mark + "-B 已补绝缘电阻测试 520MΩ，连同更换记录一并提交",
                   evidence=mark + "-B 整改证据：绝缘电阻测试报告 + 更换记录", with_photo=False)
    b.db(sec, "select case when status = 'WAIT_RECHECK' and rework_count = 1 then 1 else 0 end as c "
              "from asset_safety_issue where issue_id = :I", ["c=1"], ["I=I_B"],
         name="issue_b_resubmitted")
    b.db(sec, "select case when rectification_at is not null then 1 else 0 end as c "
              "from asset_safety_issue where issue_id = :I", ["c=1"], ["I=I_B"],
         name="issue_b_second_submit_time")

    # ---- 6) 复查通过 → CLOSED，本条 restriction 释放 ----
    sec = "P10-02 复查通过"
    drawer_main(b, sec, TECH)
    b.login(sec, INSPECTOR)
    open_safety(b, sec, INSPECTOR, "issue", keyword=mark)
    open_issue_drawer(b, sec, INSPECTOR, "I_B")
    recheck(b, sec, INSPECTOR, basis=mark + "-B 复核：绝缘电阻 520MΩ，漏电保护动作正常，通过",
            decision="PASS")
    b.assert_text(sec, INSPECTOR, "p10.d.status", LABEL_ISSUE_CLOSED)
    b.wait(sec, INSPECTOR, "p10.d.restriction", kind="hidden", timeout=20000)
    b.assert_text(sec, INSPECTOR, "p10.d.events", "RECHECK_PASS")
    b.assert_text(sec, INSPECTOR, "p10.d.events", "RECHECK_REJECT")
    db_issue_status(b, sec, "I_B", "CLOSED", "issue_b_closed")
    db_restriction_released(b, sec, "I_B", "restriction_released_on_pass", device_var="D2")
    db_no_active_safety(b, sec, "D2", "no_active_safety_left")
    db_device_not_stopped(b, sec, "D2", "device_resumed_after_pass")

    # ---- 7) 终局断言（≥8 条）----
    sec = "P10-02 终局断言"
    b.db(sec, "select case when status = 'CLOSED' and closed_at is not null and rework_count = 1 "
              "then 1 else 0 end as c from asset_safety_issue where issue_id = :I", ["c=1"],
         ["I=I_B"], name="final_issue_closed_with_rework")
    b.db(sec, "select case when recheck_by = " + user_sql(INSPECTOR)
              + " and recheck_by <> rectification_by then 1 else 0 end as c "
              "from asset_safety_issue where issue_id = :I", ["c=1"], ["I=I_B"],
         name="final_independent_recheck")
    b.db(sec, "select count(*) as c from asset_device_restriction where source_type = 'SAFETY_ISSUE' "
              "and source_id = :I and active_marker = 0", ["c=0"], ["I=I_B"],
         name="final_own_restriction_released")
    b.db(sec, "select case when loan_status = 'BORROWED' and actual_return_time is null "
              "and loss_disposal_id is null then 1 else 0 end as c "
              "from asset_loan where loan_id = :L", ["c=1"], ["L=L"],
         name="final_loan_untouched")
    b.db(sec, "select count(*) as c from asset_device_occupancy where device_id = :D2 "
              "and source_type = 'LOAN' and source_id = :L and release_seq = 0 and occupancy_status = 'ACTIVE'",
         ["c=1"], ["D2=D2", "L=L"], name="final_occupancy_active")
    b.db(sec, "select count(*) as c from asset_loan where device_id = :D2", ["c=1"],
         ["D2=D2"], name="final_loan_not_deleted")
    b.db(sec, "select case when count(*) >= 9 then 1 else 0 end as c "
              "from asset_safety_issue_event where issue_id = :I", ["c=1"], ["I=I_B"],
         name="final_event_rows")
    b.db(sec, "select "
              "(select count(*) from asset_safety_issue_event where issue_id = :I and action = 'PAUSE') as pz, "
              "(select count(*) from asset_safety_issue_event where issue_id = :I and action = 'RECHECK_REJECT') as rj, "
              "(select count(*) from asset_safety_issue_event where issue_id = :I and action = 'RECHECK_PASS') as ps, "
              "(select count(*) from asset_safety_issue_event where issue_id = :I and action = 'SUBMIT') as sub",
         ["rj=1", "ps=1", "sub=2"], ["I=I_B"], name="final_event_actions")
    b.db(sec, "select count(*) as c from asset_safety_impact where issue_id = :I "
              "and source_kind = 'LOAN'", ["c=1"], ["I=I_B"], name="final_impact_recorded")
    b.db(sec, "select count(*) as c from asset_safety_issue where check_id = :C and status = 'CLOSED'",
         ["c=1"], ["C=CHK_B"], name="final_single_issue_closed")
    return b


# ---------------------------------------------------------------- 用例 C
def build_case_c(mark: str, elements: dict[str, int]) -> p8.Builder:
    b = p8.Builder(mark, elements)

    sec = "P10-03 夹具与普通停用"
    b.login(sec, CLERK)
    pick_fixtures(b, sec)
    db_device_clean(b, sec, "D1", "fixture_c_d1")
    b.login(sec, MANAGER)
    open_device_archive(b, sec, MANAGER, "D1_CODE")
    b.assert_text(sec, MANAGER, "p10.dev.archive_code", "${D1_CODE}")

    # ---- 1) P9 链路：停用 → 恢复 ----
    stop_use(b, sec, MANAGER, mark + "-C 普通停用：计划内检修")
    b.assert_text(sec, MANAGER, "p10.dev.service", LABEL_SERVICE_STOPPED)
    b.db(sec, "select case when count(*) = 1 then 1 else 0 end as c from asset_device_hold "
              "where device_id = :D and active_marker = 0 and locate('" + mark + "-C', hold_reason) > 0",
         ["c=1"], ["D=D1"], name="hold_active_after_stop")
    db_device_service(b, sec, "D1", "STOPPED", name="device_stopped_by_hold")
    b.db(sec, "select count(*) as c from asset_device_restriction where device_id = :D "
              "and active_marker = 0", ["c=0"], ["D=D1"], name="stop_use_no_restriction")
    b.pick(sec, "select hold_id from asset_device_hold where device_id = :D and active_marker = 0 "
               "order by hold_id desc limit 1", ["HOLD_1=hold_id"], ["D=D1"],
           name="pick_hold_id_c1")
    resume_use(b, sec, MANAGER, basis=mark + "-C 检修完成，恢复使用")
    b.db(sec, "select case when count(*) = 1 then 1 else 0 end as c from asset_device_hold "
              "where device_id = :D and active_marker = 0", ["c=0"], ["D=D1"],
         name="hold_released_after_resume")
    b.db(sec, "select case when released_at is not null and locate('" + mark + "-C 检修完成', release_basis) > 0 "
              "then 1 else 0 end as c from asset_device_hold where hold_id = :H",
         ["c=1"], ["H=HOLD_1"], name="hold_release_basis_recorded")
    db_device_service(b, sec, "D1", "READY", name="device_ready_after_resume")
    b.assert_text(sec, MANAGER, "p10.dev.service", LABEL_SERVICE_READY)

    # ---- 2) 造成一条 HIGH 安全暂停（safe：inspector 建检查 + 记录）----
    sec = "P10-03 造安全暂停"
    b.login(sec, INSPECTOR)
    open_safety(b, sec, INSPECTOR, "check")
    pick_device_for_check(b, sec, INSPECTOR, code_var="D1_CODE", name_var="D1_NAME",
                          query_var="D1_CODE")
    b.input(sec, INSPECTOR, "p10.check.note", mark + "-C 安全暂停与普通停用边界")
    b.click(sec, INSPECTOR, "p10.check.create_submit")
    b.wait_fixed(sec, INSPECTOR, 1200)
    b.pick(sec, "select check_id from asset_safety_check where device_id = :D1 "
               "and locate('" + mark + "-C', plan_note) > 0 order by check_id desc limit 1",
           ["CHK_C=check_id"], ["D1=D1"], name="pick_check_c")
    wait_check_drawer(b, sec, INSPECTOR)          # 建完检查页面会自动开抽屉
    record_failed_item(b, sec, INSPECTOR, "ITEM_HIGH_ID", mark + "-C 防护罩缺失，构成安全暂停")
    b.click(sec, INSPECTOR, "p10.record.submit")
    b.wait_fixed(sec, INSPECTOR, 1600)
    b.pick(sec, "select issue_id from asset_safety_issue where check_id = :C order by issue_id asc "
               "limit 1", ["I_C=issue_id"], ["C=CHK_C"], name="pick_issue_c")
    db_restriction_active(b, sec, "I_C", "D1", "SAFETY_ISSUE_HIGH", name="safety_pause_active")
    db_device_service(b, sec, "D1", "STOPPED", name="device_stopped_by_safety")

    # ---- 3) 边界：安全暂停期间再停用 → 恢复只释放 hold ----
    sec = "P10-03 边界：恢复只释放 hold"
    drawer_main(b, sec, INSPECTOR)
    b.login(sec, MANAGER)
    open_device_archive(b, sec, MANAGER, "D1_CODE")
    stop_use(b, sec, MANAGER, mark + "-C 安全暂停期间的普通停用")
    b.db(sec, "select count(*) as c from asset_device_hold where device_id = :D "
              "and active_marker = 0", ["c=1"], ["D=D1"], name="hold_active_during_safety")
    b.pick(sec, "select hold_id from asset_device_hold where device_id = :D and active_marker = 0 "
               "order by hold_id desc limit 1", ["HOLD_2=hold_id"], ["D=D1"],
           name="pick_hold_id_c2")
    resume_use(b, sec, MANAGER, basis=mark + "-C 普通停用已解除")
    b.db(sec, "select count(*) as c from asset_device_hold where device_id = :D "
              "and active_marker = 0", ["c=0"], ["D=D1"], name="boundary_hold_released")
    b.db(sec, "select case when released_at is not null then 1 else 0 end as c "
              "from asset_device_hold where hold_id = :H", ["c=1"], ["H=HOLD_2"],
         name="boundary_hold_release_time")
    # 关键边界：hold 没了，但安全限制还在 → 技术状态仍是 STOPPED
    db_restriction_active(b, sec, "I_C", "D1", "SAFETY_ISSUE_HIGH", name="boundary_safety_kept")
    db_device_service(b, sec, "D1", "STOPPED", name="boundary_status_still_stopped")
    b.wait(sec, MANAGER, "p10.dev.holds", timeout=20000)
    b.wait(sec, MANAGER, "p10.dev.restrictions", timeout=20000)
    # 页面上：普通停用记录已恢复，而「其他未结限制」里安全限制还在
    b.assert_text(sec, MANAGER, "p10.dev.holds", "已恢复")
    b.assert_text(sec, MANAGER, "p10.dev.restrictions", "SAFETY_ISSUE_HIGH")
    b.assert_text(sec, MANAGER, "p10.dev.service", LABEL_SERVICE_STOPPED)

    # ---- 4) 复查前先走完整改闭环（复查只认 WAIT_RECHECK；OPEN 上根本没有复查按钮）----
    sec = "P10-03 指派与整改"
    pick_pre_due(b, sec, "I_C", "pick_pre_due_c")      # 页面预填的就是这个值
    drawer_main(b, sec, MANAGER)
    b.login(sec, MANAGER)
    open_safety(b, sec, MANAGER, "issue", keyword=mark)
    open_issue_drawer(b, sec, MANAGER, "I_C")
    assign_issue(b, sec, MANAGER, owner_label="${TECH_LABEL}",
                 note=mark + "-C 补装防护罩并交回检测记录")
    db_issue_assigned(b, sec, "I_C", "boundary_assigned", due_var="PRE_DUE")
    drawer_main(b, sec, MANAGER)

    b.login(sec, TECH)
    open_safety(b, sec, TECH, "mine", keyword=mark)
    open_issue_drawer(b, sec, TECH, "I_C")
    start_rectify(b, sec, TECH, mark + "-C 已停电挂牌，补装防护罩")
    submit_rectify(b, sec, TECH, note=mark + "-C 已补装防护罩，急停按钮动作正常",
                   evidence=mark + "-C 整改证据：防护罩安装记录 + 急停测试", with_photo=False)
    db_issue_status(b, sec, "I_C", "WAIT_RECHECK", "boundary_wait_recheck")
    # 整改期间安全限制不动：设备仍是 STOPPED
    db_restriction_active(b, sec, "I_C", "D1", "SAFETY_ISSUE_HIGH", name="boundary_restriction_during_fix")
    db_device_service(b, sec, "D1", "STOPPED", name="boundary_stopped_during_fix")

    # ---- 5) 复查通过后才真正回到 READY ----
    sec = "P10-03 复查通过后恢复可服务"
    drawer_main(b, sec, TECH)
    b.login(sec, INSPECTOR)
    open_safety(b, sec, INSPECTOR, "issue", keyword=mark)
    open_issue_drawer(b, sec, INSPECTOR, "I_C")
    b.assert_text(sec, INSPECTOR, "p10.d.status", LABEL_ISSUE_WAIT)
    recheck(b, sec, INSPECTOR, basis=mark + "-C 已补装防护罩并现场验证急停有效", decision="PASS")
    b.wait(sec, INSPECTOR, "p10.d.restriction", kind="hidden", timeout=20000)
    db_restriction_released(b, sec, "I_C", "boundary_restriction_released", device_var="D1")
    db_device_service(b, sec, "D1", "READY", name="device_ready_after_recheck")

    # ---- 6) 终局断言（≥8 条）----
    sec = "P10-03 终局断言"
    b.db(sec, "select case when status = 'CLOSED' and closed_at is not null then 1 else 0 end as c "
              "from asset_safety_issue where issue_id = :I", ["c=1"], ["I=I_C"],
         name="final_issue_closed")
    b.db(sec, "select case when service_status = 'READY' then 1 else 0 end as c "
              "from asset_device where device_id = :D", ["c=1"], ["D=D1"], name="final_device_ready")
    b.db(sec, "select count(*) as c from asset_device_hold where device_id = :D "
              "and active_marker = 0", ["c=0"], ["D=D1"], name="final_no_active_hold")
    b.db(sec, "select count(*) as c from asset_device_restriction where device_id = :D "
              "and substring(source_type, 1, 6) = 'SAFETY' and active_marker = 0", ["c=0"], ["D=D1"],
         name="final_no_active_safety")
    b.db(sec, "select count(*) as c from asset_device_hold where device_id = :D "
              "and released_at is not null and locate('" + mark + "-C', hold_reason) > 0",
         ["c=2"], ["D=D1"], name="final_two_holds_released")
    b.db(sec, "select count(*) as c from asset_device_restriction where device_id = :D "
              "and source_type = 'SAFETY_ISSUE'", ["c=1"], ["D=D1"], name="final_single_restriction_row")
    b.db(sec, "select case when count(*) >= 5 then 1 else 0 end as c "
              "from asset_safety_issue_event where issue_id = :I", ["c=1"], ["I=I_C"],
         name="final_event_rows")
    b.db(sec, "select case when lifecycle_status = 'REGISTERED' and device_status <> 'SCRAPPED' "
              "then 1 else 0 end as c from asset_device where device_id = :D", ["c=1"], ["D= D1"],
         name="final_lifecycle_untouched")
    b.db(sec, "select count(*) as c from asset_safety_check where device_id = :D "
              "and status = 'SUBMITTED'", ["c=1"], ["D=D1"], name="final_check_recorded")
    b.db(sec, "select case when recheck_by = " + user_sql(INSPECTOR)
              + " and recheck_by <> rectification_by then 1 else 0 end as c "
              "from asset_safety_issue where issue_id = :I", ["c=1"], ["I=I_C"],
         name="final_independent_recheck")
    return b


# ---------------------------------------------------------------- 上传夹具
def ensure_upload_fixture() -> Path:
    """Worker 的 UPLOAD 只认 STORAGE_ROOT/uploads 下的相对路径 → 先在磁盘上放一张真图。"""
    target = ROOT / "storage" / "uploads" / UPLOAD_FILE
    if target.exists() and target.stat().st_size > 1024:
        return target
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        from PIL import Image, ImageDraw

        image = Image.new("RGB", (480, 240), (250, 250, 250))
        draw = ImageDraw.Draw(image)
        draw.rectangle([8, 8, 471, 231], outline=(60, 120, 200), width=3)
        draw.text((24, 40), "P10 RECTIFY EVIDENCE", fill=(30, 30, 30))
        draw.text((24, 80), "AI_AUTO_TEST_AREDESIGN_P10_W", fill=(30, 30, 30))
        draw.text((24, 120), "issued by Worker UPLOAD keyword", fill=(90, 90, 90))
        draw.line([(24, 170), (440, 170)], fill=(60, 120, 200), width=2)
        image.save(target, "PNG")
    except Exception:  # noqa: BLE001 - 没有 PIL 也要能跑：写一张纯色最小 PNG
        import struct
        import zlib

        width, height = 64, 32
        raw = b"".join(b"\x00" + b"\x40\x69\x8c" * width for _ in range(height))

        def chunk(tag: bytes, data: bytes) -> bytes:
            return (struct.pack(">I", len(data)) + tag + data
                    + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF))

        png = (b"\x89PNG\r\n\x1a\n"
               + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
               + chunk(b"IDAT", zlib.compress(raw))
               + chunk(b"IEND", b""))
        target.write_bytes(png)
    return target


# ---------------------------------------------------------------- 注册与汇总
def ensure_cases() -> dict[str, int]:
    items = p8.call("GET", f"/test-cases?project_id={PROJECT_ID}&page_size=100").get("items") or []
    by_name = {item["name"]: item for item in items}
    out: dict[str, int] = {}
    for spec in CASE_SPECS:
        # requires 必须是 project_profile.capabilities 里真的声明过的能力（module.safety 在），
        # 没声明会整条 SKIP —— 不是自由标签，见 HANDOVER §4。
        body = {"project_id": PROJECT_ID, "name": spec["name"], "description": spec["desc"],
                "requires": ["module.safety"], "mutates": True, "enabled": True}
        existing = by_name.get(spec["name"])
        if existing:
            p8.call("PATCH", f"/test-cases/{existing['id']}", json=body)
            out[spec["key"]] = int(existing["id"])
        else:
            out[spec["key"]] = int(p8.call("POST", "/test-cases", json=body)["id"])
    return out


def write_p10_evidence(task_id: int, payload: dict) -> Path:
    """P8 的 write_evidence 固定文件名 worker-p8-task*.json；P10 单独命名，避免证据混淆。"""
    path = p8.write_evidence(task_id, payload)
    target = path.with_name(f"worker-p10-task{task_id}.json")
    if path != target:
        if target.exists():
            target.unlink()
        path.replace(target)
    return target


def mark_of_p10_task(task_id: int) -> str | None:
    """从冻结快照里取本轮 MARK（前缀 + 10 位时间戳）。

    不能借用 p8.mark_of_task：它按 `AI_AUTO_TEST_AREDESIGN_P8_W` 搜，P10 任务永远返回 None，
    后面 d10_task_payload 里 mark 就是空的。
    """
    conn = p8.platform_db()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT snapshot FROM task_case WHERE task_id=%s ORDER BY case_no", (task_id,))
            row = cur.fetchone()
    finally:
        conn.close()
    if not row:
        return None
    raw = row["snapshot"]
    text = raw if isinstance(raw, str) else json.dumps(raw, ensure_ascii=False)
    start = text.find(MARK_PREFIX)
    if start < 0:
        return None
    tail = text[start + len(MARK_PREFIX):]
    digits = ""
    for char in tail:
        if char.isdigit():
            digits += char
        else:
            break
    return MARK_PREFIX + digits if digits else None


def contract_readiness() -> dict:
    """P10 契约是否落地：库侧 066 列/表、夹具设备、后端路由、页面文件。**探针，不当证据**。"""
    problems: list[str] = []
    detail: dict = {}
    try:
        conn = p8.sut_db()
        try:
            with conn.cursor() as cur:
                cur.execute("select column_name as c from information_schema.columns "
                            "where table_schema = database() and table_name = 'asset_safety_check' "
                            "and column_name in ('status','plan_note','planned_at','version')")
                cols = sorted(r["c"] for r in cur.fetchall())
                detail["checkColumns"] = cols
                if len(cols) < 4:
                    problems.append("迁移 066 未应用：asset_safety_check 缺列 " + str(cols))
                cur.execute("select column_name as c from information_schema.columns "
                            "where table_schema = database() and table_name = 'asset_safety_issue' "
                            "and column_name in ('version','rework_count','paused','pause_restriction_id',"
                            "'rectification_by','recheck_by','severity_reason')")
                icols = sorted(r["c"] for r in cur.fetchall())
                detail["issueColumns"] = icols
                if len(icols) < 7:
                    problems.append("迁移 066 未应用：asset_safety_issue 缺列 " + str(icols))
                cur.execute("select table_name as t from information_schema.tables "
                            "where table_schema = database() and table_name in "
                            "('asset_safety_issue_event','asset_safety_impact')")
                tables = sorted(r["t"] for r in cur.fetchall())
                detail["tables"] = tables
                if len(tables) < 2:
                    problems.append("迁移 066 未应用：缺表 " + str(tables))
                cur.execute("select count(*) as n from asset_device where asset_code in (%s, %s) "
                            "and del_flag = '0'", (FIXTURE_DEVICE_1, FIXTURE_DEVICE_2))
                fixtures = int(cur.fetchone()["n"])
                detail["fixtureDevices"] = fixtures
                if fixtures < 2:
                    problems.append(
                        "迁移 068 未应用或夹具被清：" + FIXTURE_DEVICE_1 + " / " + FIXTURE_DEVICE_2
                        + " —— P12 重生演示数据会 delete asset_device（实验室18 保留、设备不留），"
                        "需重放 068_aredesign_p10_fixtures.sql（NOT EXISTS 守卫，可重复执行）后再重建快照")
                cur.execute("select count(*) as n from asset_lab where lab_code = %s "
                            "and manager_user_id = (select user_id from sys_user where user_name = %s)",
                            (FIXTURE_LAB_CODE, USERS[MANAGER]))
                detail["fixtureLabManager"] = int(cur.fetchone()["n"])
                if not detail["fixtureLabManager"]:
                    problems.append("P10 夹具实验室的负责人不是 lab_manager01（停用/恢复/指派会 403）")
                # 指派下拉要按 displayName 精确选中：把设备 id 与整改人标签取出来给探针用
                cur.execute("select device_id from asset_device where asset_code = %s "
                            "and del_flag = '0'", (FIXTURE_DEVICE_1,))
                row = cur.fetchone()
                detail["fixtureDeviceId"] = int(row["device_id"]) if row else None
                cur.execute("select coalesce(nullif(trim(u.nick_name), ''), u.user_name) as label "
                            "from sys_user u where u.user_name = %s", (USERS[TECH],))
                row = cur.fetchone()
                detail["rectifierAlias"] = TECH
                detail["rectifierLabel"] = row["label"] if row else None
                if not row:
                    problems.append(f"整改人账号不存在：{USERS[TECH]}")
                # 三台夹具都必须是干净的（没有未结限制 / 没有有效普通停用）
                cur.execute("select count(*) as n from asset_device_restriction where device_id in "
                            "(select device_id from asset_device where asset_code like "
                            "'AI_AUTO_TEST_AREDESIGN_P10_FIXTURE%') and active_marker = 0")
                detail["fixtureActiveRestrictions"] = int(cur.fetchone()["n"])
                if detail["fixtureActiveRestrictions"]:
                    problems.append("夹具设备上有未结限制（先清上一轮残留再重建快照，"
                                    "否则用例第一步的夹具门禁必红）")
                cur.execute("select count(*) as n from asset_device_hold where device_id in "
                            "(select device_id from asset_device where asset_code like "
                            "'AI_AUTO_TEST_AREDESIGN_P10_FIXTURE%') and active_marker = 0")
                detail["fixtureActiveHolds"] = int(cur.fetchone()["n"])
                if detail["fixtureActiveHolds"]:
                    problems.append("夹具设备上有有效普通停用（同上：先清再重建快照）")
        finally:
            conn.close()
    except Exception as error:  # noqa: BLE001
        problems.append(f"A 库连接失败：{error}")

    try:
        creds = p8.resolve_credentials([INSPECTOR])[INSPECTOR]
        resp = p8.requests.post(f"{p8.sut_base()}/login",
                                json={"username": creds["username"], "password": creds["password"]},
                                timeout=20)
        token = resp.json().get("token")
        if not token:
            problems.append("后端登录探活失败，无法判断 P10 接口")
        else:
            probe = p8.requests.get(f"{p8.sut_base()}/asset/safety/issues/0",
                                    headers={"Authorization": f"Bearer {token}"}, timeout=20)
            body = probe.json() if probe.content else {}
            detail["issueProbe"] = {"http": probe.status_code, "code": body.get("code"),
                                    "msg": str(body.get("msg"))[:160]}
            if "No static resource" in str(body.get("msg")):
                problems.append("后端 P10 接口未落地：GET /asset/safety/issues/{id} 仍是 404 静态资源")
    except Exception as error:  # noqa: BLE001
        problems.append(f"后端探活异常：{error}")

    # 指派下拉的候选：页面固定用 purpose=assignee（带 deviceId）。空候选 = 指派根本点不下去；
    # 候选里没有 --rectifier 那个人的 displayName = 下拉 SELECT 必然 OPTION_NOT_FOUND。
    try:
        def candidates(alias: str) -> dict:
            creds = p8.resolve_credentials([alias])[alias]
            login = p8.requests.post(f"{p8.sut_base()}/login",
                                     json={"username": creds["username"],
                                           "password": creds["password"]}, timeout=20)
            token = login.json().get("token")
            params = {"purpose": "assignee"}
            if detail.get("fixtureDeviceId"):
                params["deviceId"] = detail["fixtureDeviceId"]
            probe = p8.requests.get(f"{p8.sut_base()}/asset/people/options", params=params,
                                    headers={"Authorization": f"Bearer {token}"}, timeout=20)
            body = probe.json() if probe.content else {}
            rows = body.get("data") if isinstance(body.get("data"), list) else []
            return {"http": probe.status_code, "code": body.get("code"),
                    "names": [r.get("displayName") for r in rows]}

        manager_view = candidates(MANAGER)
        inspector_view = candidates(INSPECTOR)
        detail["assignCandidates"] = {"lab_manager": {**manager_view, "count": len(manager_view["names"])},
                                      "inspector": {**inspector_view,
                                                    "count": len(inspector_view["names"])}}
        rectifier_label = detail.get("rectifierLabel")
        if manager_view["http"] != 200 or not manager_view["names"]:
            problems.append(f"lab_manager 视角的指派候选不可用：HTTP {manager_view['http']} "
                            f"count={len(manager_view['names'])}")
        elif rectifier_label and rectifier_label not in manager_view["names"]:
            problems.append(f"整改人「{rectifier_label}」不在 lab_manager 的指派候选中"
                            f"（候选：{manager_view['names'][:10]}）——换 --rectifier 或调整学院归属")
        if inspector_view["http"] != 200:
            problems.append(f"inspector 视角的指派候选被判权：HTTP {inspector_view['http']} "
                            f"code={inspector_view['code']}（契约 §1：inspector 也能指派）")
    except Exception as error:  # noqa: BLE001
        problems.append(f"指派候选探活异常：{error}")

    page = Path(r"D:\RuoYi-Vue3\src\views\asset\safety\index.vue")
    detail["pageFile"] = str(page)
    detail["pageExists"] = page.exists()
    if not page.exists():
        problems.append("P10 页面未落地：src/views/asset/safety/index.vue 不存在")

    detail["problems"] = problems
    detail["ready"] = not problems
    return detail


# ---------------------------------------------------------------- main
def main() -> None:
    parser = argparse.ArgumentParser(description="P10 平台 Worker 正式验收")
    parser.add_argument("--mark", default=None, help="复用上一轮 MARK")
    parser.add_argument("--no-submit", action="store_true",
                        help="兼容旧习惯：等价于默认行为（只建用例，不建任务、不提交）")
    parser.add_argument("--create-task", action="store_true", help="建一个草稿任务（不提交）")
    parser.add_argument("--submit", action="store_true",
                        help="提交并轮询（必须先确认环境池 FREE 且 pytest 没在跑）")
    parser.add_argument("--task-id", type=int, default=None,
                        help="复用已提交任务：只轮询 + 汇总证据")
    parser.add_argument("--timeout", type=int, default=5400)
    parser.add_argument("--rectifier", choices=["technician02", "technician01", "lab_manager01"],
                        default="technician02",
                        help="整改人账号：指派候选按学院裁剪，technician02 与夹具 lab 同院（默认）")
    parser.add_argument("--force", action="store_true",
                        help="契约自检没过也提交（会得到一堆假失败）")
    args = parser.parse_args()

    global TECH
    TECH = args.rectifier
    print("rectifier", TECH)

    upload = ensure_upload_fixture()
    print("uploadFixture", str(upload), upload.stat().st_size)

    readiness = contract_readiness()
    print("readiness", json.dumps(readiness, ensure_ascii=False))

    if args.task_id:
        task_id = args.task_id
        # p8.mark_of_task 只认 P8 的前缀（找不到就返回 None）→ P10 自己要有一份
        mark = args.mark or mark_of_p10_task(task_id)
        frozen = p8.verify_frozen(task_id)
        p8.poll_task(task_id, args.timeout)
        payload = p10_task_payload(task_id, mark, frozen)
        path = write_p10_evidence(task_id, payload)
        p8.print_report(payload, path)
        return

    p8.PAGES = PAGES
    p8.ELEMENTS = ELEMENTS
    p8.CASE_SPECS = CASE_SPECS

    pages = p8.ensure_pages()
    elements = p8.ensure_elements(pages)
    creds = p8.resolve_credentials(ALIASES)
    p8.ensure_identities(creds)
    case_ids = ensure_cases()

    mark = args.mark or (MARK_PREFIX + datetime.now().strftime("%m%d%H%M%S"))
    builders = {
        "A": build_case_a(mark, elements),
        "B": build_case_b(mark, elements),
        "C": build_case_c(mark, elements),
    }
    preflight: dict[str, dict] = {}
    for key, builder in builders.items():
        p8.put_steps(case_ids[key], builder.steps)
        preflight[key] = p8.preflight(case_ids[key])
        print(f"preflight {key}: steps={preflight[key]['stepCount']} "
              f"ui={preflight[key]['uiSteps']} sessions={preflight[key]['sessions']}")

    evidence_dir = ROOT / ".local" / "aredesign" / "evidence"
    evidence_dir.mkdir(parents=True, exist_ok=True)
    preflight_path = evidence_dir / f"p10-preflight-{mark}.json"
    preflight_path.write_text(
        json.dumps({"mark": mark, "caseIds": case_ids, "preflight": preflight,
                    "readiness": readiness,
                    "dueDate": DUE_DATE, "upload": str(upload)}, ensure_ascii=False, indent=2),
        encoding="utf-8")
    print("preflight-evidence", str(preflight_path))
    print("mark", mark, "caseIds", case_ids)

    if not args.create_task and not args.submit:
        print("已建/更新用例（未建任务、未提交）：要跑请加 --create-task 或 --submit")
        return

    p8.ensure_env_free()
    idem = "p10-worker-" + str(int(time.time()))
    task = p8.call("POST", "/tasks",
                   json={"project_id": PROJECT_ID,
                         "case_ids": [case_ids["A"], case_ids["B"], case_ids["C"]], "repeat": 1},
                   headers={"Idempotency-Key": idem})
    task_id = int(task["id"])
    print("task", task_id, "（草稿；冻结发生在 submit）")
    if not args.submit:
        return

    if not readiness["ready"] and not args.force:
        raise SystemExit("P10 契约未就绪，拒绝提交（避免用一次租约换一堆假失败）："
                         + "；".join(readiness["problems"])
                         + "。就绪后重跑，或先默认模式生成用例。")

    p8.do_submit(task_id)
    frozen = p8.verify_frozen(task_id)
    print("frozen", json.dumps({k: frozen[k] for k in ("taskId", "problems")}, ensure_ascii=False))
    if frozen["problems"]:
        raise SystemExit("冻结快照自检失败：" + "；".join(frozen["problems"]))

    p8.poll_task(task_id, args.timeout)
    payload = p10_task_payload(task_id, mark, frozen, builders, case_ids)
    path = write_p10_evidence(task_id, payload)
    p8.print_report(payload, path)


def p10_task_payload(task_id: int, mark: str | None, frozen: dict | None,
                     builders: dict[str, p8.Builder] | None = None,
                     case_ids: dict[str, int] | None = None) -> dict:
    """沿用 P8/P9 的汇总结构，只把 kind 改成 p10；无 builders 时只做任务摘要。"""
    if builders is None:
        return {
            "kind": "worker-p10-run",
            "generatedAt": datetime.now().isoformat(timespec="seconds"),
            "mark": mark,
            "frozen": frozen,
            "task": p8.slim_task(p8.call("GET", f"/tasks/{task_id}")),
            "screenshots": p8.screenshot_sample(task_id),
            "results": p8.slim_results(p8.task_results_payload(task_id)),
        }
    out = {"task": p8.call("GET", f"/tasks/{task_id}"), "results": p8.task_results_payload(task_id)}
    ordered = [spec["key"] for spec in CASE_SPECS if spec["key"] in builders]
    named_by_case = {str(index): builders[key].named for index, key in enumerate(ordered, start=1)}
    summary = p8.summarize(out["results"], named_by_case, builders)
    return {
        "kind": "worker-p10-run",
        "generatedAt": datetime.now().isoformat(timespec="seconds"),
        "mark": mark,
        "caseIds": case_ids,
        "dueDate": DUE_DATE,
        "uploadFixture": UPLOAD_FILE,
        "frozen": frozen,
        "task": p8.slim_task(out["task"]),
        "screenshots": p8.screenshot_sample(task_id),
        "summary": summary,
        "results": p8.slim_results(out["results"]),
    }


USERS = p8.runtime_users(ALIASES)

if __name__ == "__main__":
    main()

