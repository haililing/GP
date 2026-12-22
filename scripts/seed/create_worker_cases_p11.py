"""P11 平台 Worker 正式验收：统一工作入口、受控档案、配件与报表导出。

这条任务在验什么
--------------
`docs/sut-a-redesign/implementation-plan.md` 的 P11 段（及 `test_documents_reports_ui.py` 的
HTTP/DB 契约）要求四件事，缺一不可：

1. **工作台是唯一入口**：`GET /asset/workbench` 只给「本人合法待办 + 异常 + 下一步」，
   纯管理岗 / admin 不会凭空多出别人的待办；深链必须落到真实业务列表。
2. **档案按对象 + 分类授权**：技术资料（MANUAL/CERTIFICATE/…）对获准使用者可读；
   合同 / 发票 / 财务凭证（`access_level=SENSITIVE`）只对持 `DOCUMENT_READ_SENSITIVE` 的岗位开放。
   借用者读不到、下载/预览/缩略图/ZIP 都走同一套判据；旧 `/profile/**` 直出已关闭。
3. **实物配件不是「资料附件数量」**：配件清单在独立页面（`/asset/accessories`）维护，
   技术档案页只做带 deviceId 的跳转。
4. **报表范围/口径/导出一致**：四类金额各自独立（不相加），页面卡片、`/asset/reports/summary`
   与 `/asset/reports/export.csv` 必须是同一份数字；导出单独授权（审计能看不能导）。

三条用例（同一任务、按 case_no 串行；`mutates=True`，每条开始前环境快照恢复）：

    用例 A（P11-01 借用者边界，student01）
        clerk101 建夹具设备（lab 17）→ lab_manager01 把 student01 加入 lab 17
        → lab_manager01 在【设备技术档案】上传 MANUAL，clerk101 上传 CONTRACT/INVOICE/FINANCE
        → student01 工作台（本人待办 0 条 + 无管理待办）→ 借用列表（只看我的 → 搜索）
        → 技术档案下拉选设备：只有 MANUAL（`document-type-*` 计数 1、敏感徽标 0、合同行 0）
        → 接口：合同/发票 `/preview` 403 `ASSET_FORBIDDEN`、MANUAL `/preview` 200 且字节前缀 `%PDF`
        → 撤权（`POST /asset/lab/17/members/{id}/revoke`，**同一个 token**）后列表/预览 404 `ASSET_NOT_FOUND`
        → 终局：4 条档案（TECH 1 / SENSITIVE 3）、成员 status=1、设备仍 1 台。

    用例 B（P11-02 学院资产员档案 + 报表，clerk101）
        夹具设备 + 一条 1111.00 的购置申请（teacher01 提交 → lab_manager01/teacher01/finance/appr101
        四节点审批通过，形成 `approvedQuota=1111.00` 的真实报表夹具）
        → 上传 MANUAL（lab_manager01）+ CONTRACT/INVOICE/FINANCE（clerk101）
        → 工作台（学院资产员：借用归还待核验分组 + 下一步按钮）
        → 技术档案：4 条档案、3 个敏感徽标、行内下载 200、工具栏预览 200
        → 接口：MANUAL `/preview` 200 且 `%PDF`、CONTRACT `/download` 200 且 `%PDF`、响应不含 storagePath
        → 报表：`report-amount-approved=1111.00`、`report-amount-note` 含「非银行」、
          卡片 == `/asset/reports/summary`（json_extract 比对）、导出 CSV 200 且含
          「非银行」「1111.00」与卡片金额、设备明细 CSV 含夹具资产编号
        → 配件页：设备下拉选中后配件表与「新增/履历」入口可用（不是资料页）
        → 终局：档案 access_level 计数、采购版本 APPROVED、经费预占 1111.00。

    用例 C（P11-03 财务视角与核销一致性，finance）
        同一条 1111.00 购置夹具（四节点审批）
        → 财务工作台（roleView=asset_finance；待办可空）
        → 报表四卡 + 口径说明 + CSV 导出（1111.00 可见，卡片 == 接口）
        → `ASSERT_DB` 校验 WRITEOFF：财务确实「没有凭空记账」（0 行 / 0 元），
          以及审批链 4 个节点各 1 条 APPROVED、decided_by 4 个不同的人。

为什么复用 create_worker_cases_p8 的 Builder
-------------------------------------------
步骤/元素/冻结/证据/轮询/环境就绪那套平台胶水在 P5—P10 已经打穿过；这里只替换
PAGES/ELEMENTS/CASE_SPECS 与业务步骤，避免复制两千行后两边漂移。**不改 P8/P9/P10 脚本**。

平台已知行为（沿用 P5—P10，见 HANDOVER §4）
----------------------------------------
1) `OPEN` 的 path 不能带查询串（平台直接 400）→ 深链一律「打开列表页 → 页内下拉/行内按钮」。
2) `ASSERT_RESPONSE` 收不到页面 axios 的 **POST 响应**；GET 能收到。写操作走
   「弹窗关闭 / 提示文案 / 状态文案 + ASSERT_DB」，接口写操作用 `REQUEST`（页面 fetch）。
3) DB 类步骤（`PICK_DATA` / `ASSERT_DB`）必须挂在**已登录并导航过站内页面**的会话上 →
   `DB_SESSION=clerk101`（每条用例第一个登录）。
4) 引擎的 `SCOPE` 链是**全局**的：新会话 LOGIN 前、每次 OPEN 前都要 `SCOPE main`（Builder 已封装）。
5) 远程下拉必须**逐字键入**：`SELECT` 的 `by=label` 必须同时给 `query`，否则 Element Plus 的
   `remote-method` 不触发，面板永远「无匹配数据」。
6) `UPLOAD` 只认 `STORAGE_ROOT/uploads` 下的相对路径；`el-upload` 的 `input[type=file]` 天生隐藏。
   `el-upload` 是 `:http-request` 直传：`setInputFiles` 触发 change 就会上传，不用点按钮。
7) 技术档案页的「上传附件」用的是弹窗里的 `form.documentType`（默认 MANUAL）：
   要传合同/发票/财务凭证，先开「新增资料」把类型选好再关掉弹窗（页面就是这么实现的，
   不是脚本 hack），然后 setInputFiles。上传后的 `documentName` 是**文件名**。
8) 点「预览」会 `window.open(blob:...)` 开一个新窗口；实测不触发引擎的导航拦截
   （`navigation_blocked` 仍为 False），所以可以真点。下载走 `<a download>`，同理。

需要 Lead 侧先落地的东西（脚本先自检，没就绪就拒绝提交）
---------------------------------------------------
* 迁移 069（`asset_device_document.access_level` / `content_type`）、070（配件菜单口径）、
  071（菜单收口：2500/2540/2550/2560 隐藏、2570 改 `asset:accessory:list`、3220 导出权限）；
* 后端 18092 的 `/asset/workbench`、`/asset/reports/export.csv`、`/asset/devices/{id}/documents/**`；
* 前端 18090 的 `/workbench`、`/asset/technical`、`/asset/reports`、`/asset/accessories`；
* `snapshot_v1` 已含 069/070/071 与 lab 17（P9 夹具实验室，manager=lab_manager01）。

用法
----
    # 只建/更新用例 + 预检（默认：不建任务、不提交）
    .venv\\Scripts\\python.exe scripts/seed/create_worker_cases_p11.py

    # 建草稿任务（仍不提交）
    .venv\\Scripts\\python.exe scripts/seed/create_worker_cases_p11.py --create-task

    # 真跑（**必须等环境池 FREE 且 pytest/bootstrap 不在跑**；脚本自己会轮询等待）
    .venv\\Scripts\\python.exe scripts/seed/create_worker_cases_p11.py --submit

    # 已有任务：只轮询 + 汇总证据（不重建用例）
    .venv\\Scripts\\python.exe scripts/seed/create_worker_cases_p11.py --task-id 130

    # 探针：列出 5 个页面真实存在的 data-testid（不作为任务证据）
    .venv\\Scripts\\python.exe scripts/seed/create_worker_cases_p11.py --audit-ui
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import secrets
import sys
import time
from datetime import datetime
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
MARK_PREFIX = "AI_AUTO_TEST_AREDESIGN_P11W_"
DB_SESSION = "clerk101"
EVIDENCE = p8.EVIDENCE
BUILTIN_VARS = p8.BUILTIN_VARS          # TASK_ID / RUN_ID / CASE_RUN_ID（PICK_DATA 变量名不能撞）
REQUIRES = ["module.archive", "module.reports"]

# ---------------------------------------------------------------- 现场事实（构建期从 A 库解析）
# 原来这里写死 `LAB_ID = 17` / `DEPT_ID = 103` / `FUND_PROJECT_ID = 1`。P12 重生演示数据后
# 实验室/部门仍在（主数据保留），但经费项目会被绝对重算（project 1 的 committed_amount 不再为 0），
# 所以三者在 `resolve_env()` 里按主数据解析，断言文本不变。
LAB_ID = None               # P9 夹具实验室（college 1），manager = lab_manager01
LAB_NAME = None
DEPT_ID = None              # 该实验室学院下的一个启用部门（有子部门时取子部门，否则取学院 dept）
COLLEGE_ID = None
FUND_PROJECT_ID = None      # teacher01 名下、可用额度 ≥ 1111.00 的经费项目（否则取可用额度最大者）
PURCHASE_AMOUNT = "1111.00"  # 报表夹具金额：批准的购置版本合计 = 1111.00（口径可核对）

SCHOOL_CLERK = "schclerk"   # 设备历史补录（legacy-intake）唯一入口
MANAGER = "lab_manager01"   # lab 17 负责人：成员授予/撤销 + 技术资料上传 + 必要性审批
CLERK = "clerk101"          # 学院资产员（学院 1）：合同/发票/财务凭证 + 报表 + DB 宿主
STUDENT = "student01"       # 借用者：成员关系决定能不能读设备档案
FINANCE = "finance"         # 财务：报表导出 + 财务额度核验节点
TEACHER = "teacher01"       # 经费负责人：购置申请 + 经费负责人确认节点
APPROVER = "appr101"        # 学院审批（学院 1）：学院批准节点
ALIASES = [SCHOOL_CLERK, MANAGER, CLERK, STUDENT, FINANCE, TEACHER, APPROVER]

# 审批路线（ApprovalPolicy.PURCHASE_DEFAULT_V1，1111.00 低于论证/校级阈值 → 4 个节点）
APPROVAL_ROUTE = [
    ("NECESSITY", MANAGER),
    ("FUND_OWNER", TEACHER),
    ("FINANCE", FINANCE),
    ("COLLEGE", APPROVER),
]

# ---------------------------------------------------------------- 上传夹具（Worker UPLOAD 只认 storage/uploads）
UPLOAD_DIR_NAME = "p11"
UPLOAD_FILES = {
    "MANUAL": ("p11-manual.pdf", "设备使用说明书"),
    "CONTRACT": ("p11-contract.pdf", "采购合同"),
    "INVOICE": ("p11-invoice.pdf", "增值税发票"),
    "FINANCE": ("p11-finance.pdf", "经费财务凭证"),
}
DOC_TYPE_LABEL = {
    "MANUAL": "使用说明书",
    "CONTRACT": "采购合同",
    "INVOICE": "发票",
    "FINANCE": "经费/财务凭证",
}

# 页面文案（后端/前端冻结的展示串；改文案时同步这里）
ROLE_STUDENT = "学生"
ROLE_CLERK = "学院资产管理员"
ROLE_FINANCE = "财务"
EMPTY_STUDENT = "当前没有待办与异常"
AMOUNT_NOTE = "非银行"

WB_PAGE = "p11.workbench"
LOAN_PAGE = "p11.loan"
TECH_PAGE = "p11.technical"
RPT_PAGE = "p11.reports"
ACC_PAGE = "p11.accessories"

PAGES = [
    (WB_PAGE, "角色工作台（待办/异常/下一步）", "/workbench",
     "P11：本人合法待办与异常；admin/无业务角色为空，不泄露他人任务"),
    (LOAN_PAGE, "设备借用（下一步入口）", "/asset/loan",
     "P11：工作台 nextAction 落到真实列表；列表筛选与行内入口"),
    (TECH_PAGE, "设备技术档案（受控文件）", "/asset/technical",
     "P11：设备下拉 + 技术资料/实物配件两页签；上传/预览/下载按对象与分类授权"),
    (RPT_PAGE, "资产统计报表", "/asset/reports",
     "P11：四类金额卡片 + 口径说明 + Excel/CSV 导出（导出单独授权）"),
    (ACC_PAGE, "设备配件清单（实物配件）", "/asset/accessories",
     "P11：实物配件在与资料分离的页面维护（名称/规格/数量、交接与检查）"),
]


def _element(key, name, control, locator, actions, fallbacks=(), constraints=None, page=WB_PAGE):
    return {
        "page": page, "key": key, "name": name, "control": control,
        "locator_type": "css", "locator_value": locator,
        "fallbacks": list(fallbacks), "actions": list(actions),
        "constraints": dict(constraints or {}),
    }


# 说明：
# * 元素定位不能用运行期变量（引擎只替换 params 里的 ${}），所以「按 documentId 定位的行内元素」
#   一律靠 `SCOPE css` 的 `${}` 或「行上可见文本」两段式（与 P8/P10 同一写法）。
# * 同一 testid 在页面上出现多次的（行内下载按钮），元素表里只登记一次，使用时先用 SCOPE 收窄。
ELEMENTS = [
    # ---------------- 工作台（asset/dashboard/index.vue，路由 /workbench） ----------------
    _element("p11.wb.page", "工作台根节点", "text", '[data-testid="workbench-page"]', ["WAIT", "ASSERT"]),
    _element("p11.wb.role", "工作台角色视图标签", "text", '[data-testid="workbench-role"]', ["WAIT", "ASSERT"]),
    _element("p11.wb.empty", "工作台空状态（无待办/无异常）", "text",
             '[data-testid="workbench-empty"]', ["WAIT", "ASSERT"]),
    _element("p11.wb.todo_return", "待办分组：借用归还待核验", "text",
             '[data-testid="workbench-todo-loan-return-verify"]', ["WAIT", "ASSERT"]),
    _element("p11.wb.next_return", "待办分组：借用归还待核验的下一步", "button",
             '[data-testid="workbench-next-loan-return-verify"]', ["WAIT", "CLICK"]),
    _element("p11.wb.quick0", "工作台快捷入口（第一个）", "button",
             '[data-testid="workbench-quick-0"]', ["WAIT"]),

    # ---------------- 借用列表（asset/loan/index.vue） ----------------
    _element("p11.loan.page", "借用列表根节点", "text", '[data-testid="loan-page"]', ["WAIT", "ASSERT"],
             page=LOAN_PAGE),
    _element("p11.loan.query", "借用列表筛选区", "text", '[data-testid="loan-query"]', ["WAIT"],
             page=LOAN_PAGE),
    _element("p11.loan.table", "借用列表表格", "text", '[data-testid="loan-list-table"]', ["WAIT", "ASSERT"],
             page=LOAN_PAGE),
    _element("p11.loan.mine", "筛选：只看我的", "button", '[data-testid="loan-filter-mine"]', ["CLICK"],
             page=LOAN_PAGE),
    _element("p11.loan.search", "筛选：搜索", "button", '[data-testid="loan-search"]', ["CLICK"],
             page=LOAN_PAGE),
    _element("p11.loan.next_owner", "借用行：下一步责任人", "text", '[data-testid="loan-next-owner"]',
             ["ASSERT"], page=LOAN_PAGE),

    # ---------------- 技术档案 + 受控文件（asset/technical + asset/documents） ----------------
    _element("p11.tech.page", "技术档案页根节点", "text", '[data-testid="device-technical-page"]',
             ["WAIT", "ASSERT"], page=TECH_PAGE),
    _element("p11.tech.tabs", "技术档案页签容器", "text", '[data-testid="device-technical-tabs"]',
             ["WAIT"], page=TECH_PAGE),
    _element("p11.tech.device", "设备下拉（远程搜索：资产编号/设备名称）", "element_select",
             '[data-testid="device-technical-device"]', ["WAIT", "SELECT"], page=TECH_PAGE),
    _element("p11.doc.list", "档案列表容器", "text", '[data-testid="device-document-table"]',
             ["WAIT"], page=TECH_PAGE),
    _element("p11.doc.table", "档案表格（表头 + 行）", "text",
             '[data-testid="phase2-technical-documents-table"]', ["WAIT", "ASSERT"], page=TECH_PAGE),
    _element("p11.doc.add", "新增资料（打开元数据弹窗，同时决定后续上传的分类）", "button",
             '[data-testid="phase2-document-add"]', ["CLICK", "WAIT"], page=TECH_PAGE),
    _element("p11.doc.form", "资料元数据弹窗表单", "text", '[data-testid="device-document-form"]',
             ["WAIT"], page=TECH_PAGE),
    _element("p11.doc.type", "资料类型下拉", "element_select", '[data-testid="phase2-document-type"]',
             ["SELECT", "WAIT"], page=TECH_PAGE),
    # 弹窗右上角关闭：Element Plus 的 .el-dialog__headerbtn 稳定存在（footer 的「取消」没有 testid）
    _element("p11.doc.dialog_close", "关闭资料元数据弹窗", "button", ".el-dialog__headerbtn",
             ["CLICK", "WAIT"], page=TECH_PAGE),
    # 上传入口：el-upload 的 input[type=file]（display:none）。UPLOAD 用 visible=False 解析
    _element("p11.doc.file", "上传附件（el-upload 的隐藏 file input）", "input",
             '[data-testid="device-document-add"] input[type=file]', ["UPLOAD", "WAIT"],
             fallbacks=['input.el-upload__input'], page=TECH_PAGE),
    _element("p11.doc.result", "上传结果文案", "text", '[data-testid="phase2-document-result"]',
             ["WAIT", "ASSERT"], page=TECH_PAGE),
    _element("p11.doc.type_any", "档案类型标签（任一，用于计数）", "text",
             '[data-testid^="document-type-"]', ["ASSERT"], page=TECH_PAGE),
    _element("p11.doc.sensitive", "档案敏感徽标（任一，用于计数）", "text",
             '[data-testid^="document-sensitive-"]', ["ASSERT"], page=TECH_PAGE),
    # 敏感分类同时打 data-sensitive='true'（标准属性选择器，比 :has-text 稳，也不会被 CSS 校验拒）
    _element("p11.doc.sensitive_typed", "敏感类型的类型标签（用于计数）", "text",
             '[data-testid^="document-type-"][data-sensitive="true"]', ["ASSERT"], page=TECH_PAGE),
    _element("p11.doc.rows", "档案表格数据行（用于行数断言）", "text",
             ".el-table__row", ["ASSERT"], page=TECH_PAGE),
    _element("p11.doc.preview_hint", "预览口径提示（选中行/存储键不外泄说明）", "text",
             '[data-testid="document-preview-hint"]', ["WAIT", "ASSERT"], page=TECH_PAGE),
    _element("p11.doc.preview_btn", "预览选中资料", "button", '[data-testid="document-preview"]',
             ["WAIT", "CLICK"], page=TECH_PAGE),
    _element("p11.doc.download_btn", "行内下载（需先 SCOPE 到行）", "button",
             '[data-testid="phase2-document-download"]', ["CLICK"], page=TECH_PAGE),

    # ---------------- 报表（asset/reports/index.vue） ----------------
    _element("p11.rpt.page", "报表页根节点", "text", '[data-testid="reports-page"]', ["WAIT", "ASSERT"],
             page=RPT_PAGE),
    _element("p11.rpt.range", "统计区间文案", "text", '[data-testid="report-range-text"]', ["WAIT"],
             page=RPT_PAGE),
    _element("p11.rpt.approved", "金额卡：已批准购置额度", "text",
             '[data-testid="report-amount-approved"]', ["WAIT", "ASSERT"], page=RPT_PAGE),
    _element("p11.rpt.committed", "金额卡：有效合同未释放承诺", "text",
             '[data-testid="report-amount-committed"]', ["WAIT", "ASSERT"], page=RPT_PAGE),
    _element("p11.rpt.asset", "金额卡：未退出资产价值", "text",
             '[data-testid="report-amount-asset"]', ["WAIT", "ASSERT", "EXTRACT"], page=RPT_PAGE),
    _element("p11.rpt.writeoff", "金额卡：已确认核销金额", "text",
             '[data-testid="report-amount-writeoff"]', ["WAIT", "ASSERT"], page=RPT_PAGE),
    _element("p11.rpt.note", "金额口径说明（非银行 / 四类不相加）", "text",
             '[data-testid="report-amount-note"]', ["WAIT", "ASSERT"], page=RPT_PAGE),
    _element("p11.rpt.export_csv", "导出 CSV（GET /asset/reports/export.csv）", "button",
             '[data-testid="report-export-csv"]', ["CLICK", "WAIT"], page=RPT_PAGE),
    _element("p11.toast", "全局消息提示（Element Plus ElMessage）", "text", ".el-message",
             ["WAIT", "ASSERT"], page=RPT_PAGE),

    # ---------------- 配件清单（asset/documents/accessories.vue） ----------------
    _element("p11.acc.page", "配件清单根节点", "text", '[data-testid="asset-accessory-page"]',
             ["WAIT", "ASSERT"], page=ACC_PAGE),
    _element("p11.acc.device", "配件页设备下拉（远程搜索）", "element_select",
             '[data-testid="asset-accessory-device"]', ["WAIT", "SELECT"], page=ACC_PAGE),
    _element("p11.acc.table", "配件表格", "text", '[data-testid="asset-accessory-table"]',
             ["WAIT"], page=ACC_PAGE),
    _element("p11.acc.add", "新增配件（与「上传资料」是两个功能）", "button",
             '[data-testid="asset-accessory-add"]', ["WAIT", "ASSERT"], page=ACC_PAGE),
    _element("p11.acc.history", "配件履历入口", "button", '[data-testid="asset-accessory-history"]',
             ["WAIT", "ASSERT"], page=ACC_PAGE),
]


# ---------------------------------------------------------------- 上传夹具（真实最小 PDF）
def _minimal_pdf(label: str, body: str) -> bytes:
    """写一份能被子序列化/预览的真 PDF（不是把文本改成 .pdf 后缀）。

    内容用 xref 偏移精确计算；`label` 只进注释与正文，保证 4 个文件内容不同。
    """
    text = body.replace("(", r"\(").replace(")", r"\)")
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] "
        b"/Resources << /Font << /F1 5 0 R >> >> /Contents 4 0 R >>",
        None,  # content stream
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    stream = f"BT /F1 14 Tf 72 760 Td ({text}) Tj ET".encode("latin-1", "replace")
    objects[3] = b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream"
    out = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n% " + label.encode("latin-1", "replace") + b"\n")
    offsets = []
    for index, obj in enumerate(objects, start=1):
        offsets.append(len(out))
        out += f"{index} 0 obj\n".encode() + obj + b"\nendobj\n"
    xref_at = len(out)
    out += f"xref\n0 {len(objects) + 1}\n".encode()
    out += b"0000000000 65535 f \n"
    for offset in offsets:
        out += f"{offset:010d} 00000 n \n".encode()
    out += (f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref_at}\n%%EOF\n").encode()
    return bytes(out)


UPLOAD_BODIES = {
    "MANUAL": "P11 MANUAL fixture: use this manual for the device.",
    "CONTRACT": "P11 CONTRACT fixture: procurement contract page one.",
    "INVOICE": "P11 INVOICE fixture: value added tax invoice.",
    "FINANCE": "P11 FINANCE fixture: finance voucher for budget settlement.",
}


def ensure_upload_fixtures() -> dict[str, str]:
    """在 `storage/uploads/p11/` 下放 4 个内容不同的最小 PDF（UPLOAD 只认这个根）。"""
    root = ROOT / "storage" / "uploads" / UPLOAD_DIR_NAME
    root.mkdir(parents=True, exist_ok=True)
    wanted = {}
    for doc_type, (name, _label) in UPLOAD_FILES.items():
        target = root / name
        content = _minimal_pdf(f"P11 {doc_type} fixture", UPLOAD_BODIES[doc_type])
        if not target.exists() or target.read_bytes()[:8] != b"%PDF-1.4":
            target.write_bytes(content)
        wanted[doc_type] = f"{UPLOAD_DIR_NAME}/{name}"
    sizes = {key: (root / UPLOAD_FILES[key][0]).stat().st_size for key in UPLOAD_FILES}
    if len(set(sizes.values())) < 4:
        raise SystemExit(f"4 个上传夹具大小应各不相同（内容不同），实际 {sizes}")
    return wanted


def upload_rel(doc_type: str) -> str:
    """UPLOAD 用的相对路径（相对 STORAGE_ROOT/uploads）。**必须带 p11/ 前缀**。"""
    return f"{UPLOAD_DIR_NAME}/{UPLOAD_FILES[doc_type][0]}"


# ---------------------------------------------------------------- 用例定义
CASE_A = "P11-01 借用者边界：工作台→借用→技术档案只读技术资料（敏感档案 403、撤权 404）"
CASE_B = "P11-02 学院资产员：受控档案上传/下载 + 报表四卡与 CSV 导出（1111.00 夹具额度）"
CASE_C = "P11-03 财务视角：报表口径/导出一致 + WRITEOFF 与审批链一致性"

CASE_DESC_A = (
    "含真实写操作：clerk101 建 lab17 夹具设备（legacy-intake，assetCode/remark 带 "
    "AI_AUTO_TEST_AREDESIGN_P11W_<6 位>）→ lab_manager01 页面【设备技术档案】上传 MANUAL、"
    "clerk101 上传 CONTRACT/INVOICE/FINANCE（真实 PDF）→ student01 工作台（待办 0/异常 0/无管理待办）→ "
    "/asset/loan 只看我的+搜索（此时无实验室成员关系，借用列表只能看本人借用）→ lab_manager01 把 student01 "
    "加入 lab 17 → 技术档案下拉选设备（类型标签 1、敏感徽标 0、合同行 0）→ 接口预览合同 403 "
    "ASSET_FORBIDDEN、预览 MANUAL 200 且字节前缀 %PDF → 撤销成员后**旧 token** 读列表/预览 404 "
    "ASSET_NOT_FOUND。"
)

CASE_DESC_B = (
    "含真实写操作：lab17 夹具设备 + 1111.00 购置申请（teacher01 提交后 lab_manager01/teacher01/finance/"
    "appr101 四节点审批通过，报表 approvedQuota=1111.00）→ 上传四类档案（MANUAL 由 lab_manager01，其余由 "
    "clerk101）→ 学院资产员工作台（借用归还待核验分组 + 下一步）→ 技术档案 4 类型/3 敏感徽标、行内下载 200、"
    "工具栏预览 200 → 接口预览 MANUAL / 下载 CONTRACT 均 200 且字节前缀 %PDF、列表响应无 storagePath → "
    "报表四卡 + 口径说明 + 卡片==summary 接口 + 导出 CSV 含「非银行」「1111.00」与卡片金额、设备明细 CSV 含夹具 "
    "assetCode → 配件页独立维护（下拉选设备、新增/履历入口）。"
)

CASE_DESC_C = (
    "含真实写操作：同一 1111.00 购置夹具（四节点审批）→ 财务工作台（roleView=财务，待办可空）→ 报表四卡 + "
    "口径说明 + CSV 导出（1111.00 与卡片金额一致）→ ASSERT_DB：WRITEOFF 0 行/0 元（财务未凭空记账）、"
    "审批实例 4 节点各 1 条 APPROVED 且 decided_by 4 个不同账号、经费预占 1111.00、购置版本 APPROVED。"
)

CASE_SPECS = [
    {"key": "A", "no": 1, "name": CASE_A, "desc": CASE_DESC_A, "build": None, "aliases": ALIASES},
    {"key": "B", "no": 2, "name": CASE_B, "desc": CASE_DESC_B, "build": None, "aliases": ALIASES},
    {"key": "C", "no": 3, "name": CASE_C, "desc": CASE_DESC_C, "build": None, "aliases": ALIASES},
]


# ---------------------------------------------------------------- 公共步骤
def _codes(mark: str, key: str) -> tuple[str, str]:
    code = f"{mark}_{key}_D01"
    return code, f"{code} P11 档案设备"


def select_remote(b, sec, sess, element, option, query, timeout=30000):
    """远程下拉：by=label + query（逐字键入）。不给 query 面板永远空。"""
    b.add(b.step(sess, sec, "SELECT", {"by": "label", "option": option, "query": query}, timeout, element))


def open_workbench(b, sec, sess):
    b.scope_main(sec, sess)
    b.open(sec, sess, "/workbench")
    b.wait(sec, sess, "p11.wb.page", timeout=30000)


def open_technical(b, sec, sess, *, code, name, select=True):
    """技术档案页：OPEN 不能带查询串 → 打开页面后用设备下拉选中夹具设备。

    只保留「OPEN → SELECT → 等表格」三步：SELECT/WAIT 自己会等元素可操作，
    多插一个 WAIT 页面/WAIT 控件只是把步数烧在等待上（任务书要求单用例 30—90 步）。
    """
    b.scope_main(sec, sess)
    b.open(sec, sess, "/asset/technical")
    if select:
        select_remote(b, sec, sess, "p11.tech.device", f"{code} / {name}", code)
        b.wait(sec, sess, "p11.doc.table", timeout=30000)
        b.wait_fixed(sec, sess, 400)


def fixture_device(b, sec, sess, *, code, name, remark):
    """用真实 HTTP 建档（schclerk 的历史补录口），再由 DB 会话取 id。"""
    payload = {
        "assetCode": code, "deviceName": name, "categoryId": 1, "labId": LAB_ID,
        "departmentId": DEPT_ID, "location": "P11-AUTOTEST", "purchasePrice": 1111.00,
        "statusReason": "IN_STOCK", "sourceNote": code + " 历史补录依据", "remark": remark,
    }
    b.login(sec, sess)
    b.req(sess, sec, "POST", "/dev-api/asset/device/legacy-intake",
          json.dumps(payload, ensure_ascii=False), "INTAKE")
    b.expect_path(sess, sec, "/asset/device/legacy-intake", "code", "200", "POST", status=200)
    b.pick(sec, f"select device_id from asset_device where asset_code = '{code}'",
           ["DEV=device_id"], name="pick_device")
    b.db(sec, f"select case when lab_id = {LAB_ID} and department_id = {DEPT_ID} "
              f"and lifecycle_status = 'REGISTERED' and purchase_price = 1111.00 then 1 else 0 end as c "
              f"from asset_device where device_id = :D", ["c=1"], ["D=DEV"], name="device_fixture")


def fixture_member(b, sec, mark, username):
    """lab_manager01 授予 student01 lab 17 成员（借用者读设备档案的唯一依据）。"""
    b.pick(sec, f"select user_id from sys_user where user_name = '{username}'",
           ["STU_ID=user_id"], name="pick_student")
    body = ('{"userId": ${STU_ID}, "memberType": "STUDENT", "remark": "' + mark + ' P11 成员夹具",'
            ' "idempotencyKey": "' + mark + '-member"}')
    b.req(MANAGER, sec, "POST", f"/dev-api/asset/lab/{LAB_ID}/members", body, "MEMBER")
    b.expect_path(MANAGER, sec, "/members", "code", "200", "POST", status=200)
    b.pick(sec, f"select member_id from asset_lab_member where lab_id = {LAB_ID} and user_id = :U "
                f"and locate('{mark}', ifnull(remark, '')) > 0",
           ["MEMBER=member_id"], ["U=STU_ID"], name="pick_member")


def upload_doc(b, sec, sess, *, doc_type, file_rel, file_name, assert_result=False):
    """上传一条档案。

    页面的「上传附件」用弹窗里的 `form.documentType`（默认 MANUAL）：要别的分类，先开「新增资料」
    选类型再关掉弹窗 —— 这就是页面自己的路径，不是脚本绕过 UI 改字段。
    """
    if doc_type != "MANUAL":
        b.click(sec, sess, "p11.doc.add")
        b.wait(sec, sess, "p11.doc.form", timeout=20000)
        b.add(b.step(sess, sec, "SELECT", {"by": "label", "option": DOC_TYPE_LABEL[doc_type]},
                     25000, "p11.doc.type"))
        b.click(sec, sess, "p11.doc.dialog_close")
    b.add(b.step(sess, sec, "UPLOAD", {"files": [file_rel], "clear": True}, 30000, "p11.doc.file"))
    if assert_result:
        b.assert_text(sec, sess, "p11.doc.result", "附件已上传：" + file_name, timeout=25000)


def pick_documents(b, sec, doc_types=("MANUAL", "CONTRACT", "INVOICE", "FINANCE")):
    """按类型把本次上传的 documentId 取进变量（DEL 之后的行）。

    一次 PICK_DATA 取多列（into 上限 10），避免每类烧一步。
    """
    alias = {"MANUAL": "m", "CONTRACT": "c", "INVOICE": "i", "FINANCE": "f"}
    columns = ", ".join(
        f"max(case when document_type = '{doc_type}' then document_id end) as {alias[doc_type]}"
        for doc_type in doc_types)
    into = [f"DOC_{doc_type}={alias[doc_type]}" for doc_type in doc_types]
    b.pick(sec, f"select {columns} from asset_device_document "
                f"where device_id = :D and del_flag = '0'", into, ["D=DEV"], name="pick_documents")
    b.db(sec, "select count(*) as c from asset_device_document where device_id = :D and del_flag = '0'",
         [f"c={len(doc_types)}"], ["D=DEV"], name="document_count")


def document_db_asserts(b, sec, *, tech=1, sensitive=3, total=4):
    b.db(sec, "select count(*) as c from asset_device_document where device_id = :D "
              "and access_level = 'TECH' and document_type = 'MANUAL'", [f"c={tech}"], ["D=DEV"],
         name="access_level_tech_manual")
    b.db(sec, "select count(*) as c from asset_device_document where device_id = :D "
              "and access_level = 'SENSITIVE'", [f"c={sensitive}"], ["D=DEV"],
         name="access_level_sensitive")
    b.db(sec, "select count(*) as c from asset_device_document where device_id = :D "
              "and content_type = 'application/pdf' and file_size > 0 and storage_path is not null",
         [f"c={total}"], ["D=DEV"], name="real_files_with_content_type")


def fixture_purchase_1111(b, sec, mark, *, deep=False):
    """真实购置链：teacher01 建/提交 → 4 个节点各自审批 → 版本 APPROVED（报表 approvedQuota=1111.00）。

    四个节点的 taskId/version 用**一次** PICK_DATA 取齐（into 上限 10），
    否则四个节点就要四次 PICK —— 步数会顶穿 90 的上限。
    """
    title = mark + " P11 报表夹具购置"
    body = json.dumps({
        "title": title, "labId": LAB_ID, "purpose": mark + " P11 报表口径夹具",
        "planDate": "2027-03-01", "fundProjectId": FUND_PROJECT_ID, "version": 0,
        "idempotencyKey": mark + "-purchase-create",
        "lines": [{
            "itemName": mark + " 报表夹具设备", "quantity": 1, "unitPrice": 1111.00,
            "imported": False, "controlled": False, "largeEquipment": False,
            "hasAlternative": False, "specRequirement": "P11 报表夹具（不实际采购）",
        }],
    }, ensure_ascii=False)
    b.login(sec, TEACHER)
    b.req(TEACHER, sec, "POST", "/dev-api/asset/purchases", body, "PUR_CREATE")
    b.expect_path(TEACHER, sec, "/asset/purchases", "code", "200", "POST", status=200)
    b.pick(sec, f"select purchase_id, version from asset_purchase where locate('{title}', title) > 0 "
                f"order by purchase_id desc limit 1",
           ["PUR=purchase_id", "PUR_VER=version"], name="pick_purchase")
    b.req(TEACHER, sec, "POST", "/dev-api/asset/purchases/${PUR}/submit",
          '{"version": ${PUR_VER}, "idempotencyKey": "' + mark + '-purchase-submit"}', "PUR_SUBMIT")
    b.expect_path(TEACHER, sec, "/purchases/${PUR}/submit", "code", "200", "POST", status=200)
    # 四个节点在 submit 时就都建好了（PENDING），一次取齐 taskId + version
    b.pick(sec,
           "select max(case when t.node_code = 'NECESSITY' then t.task_id end) as n, "
           "max(case when t.node_code = 'FUND_OWNER' then t.task_id end) as fo, "
           "max(case when t.node_code = 'FINANCE' then t.task_id end) as fi, "
           "max(case when t.node_code = 'COLLEGE' then t.task_id end) as c, "
           "max(case when t.node_code = 'NECESSITY' then t.version end) as nv, "
           "max(case when t.node_code = 'FUND_OWNER' then t.version end) as fov, "
           "max(case when t.node_code = 'FINANCE' then t.version end) as fiv, "
           "max(case when t.node_code = 'COLLEGE' then t.version end) as cv "
           "from asset_approval_task t join asset_approval_instance i on i.instance_id = t.instance_id "
           "where i.business_type = 'PURCHASE' and i.business_id = :P",
           ["TASK_NECESSITY=n", "TASK_FUND_OWNER=fo", "TASK_FINANCE=fi", "TASK_COLLEGE=c",
            "VER_NECESSITY=nv", "VER_FUND_OWNER=fov", "VER_FINANCE=fiv", "VER_COLLEGE=cv"],
           ["P=PUR"], name="pick_approval_tasks")

    for node, alias in APPROVAL_ROUTE:
        b.login(sec, alias)
        b.req(alias, sec, "POST", "/dev-api/asset/approval/tasks/${TASK_" + node + "}/decision",
              '{"decision": "APPROVE", "comment": "' + mark + " P11 报表夹具（" + node + '）", '
              '"version": ${VER_' + node + '}, "idempotencyKey": "' + mark + "-" + node + '"}',
              "DEC_" + node)
    b.expect_path(APPROVER, sec, "/approval/tasks/${TASK_COLLEGE}/decision", "code", "200",
                  "POST", status=200)

    b.db(sec, "select status from asset_purchase where purchase_id = :P", ["status=APPROVED"],
         ["P=PUR"], name="purchase_approved")
    # 注意：SELECT 列表里**不能出现 DECIMAL 列**（total_amount / amount 等）——
    # 平台的步骤证据用 json.dumps 落库，Decimal 会抛 TypeError 把整条用例打成
    # CASE_EXECUTION_ERROR（P3 遗留里记过同一条：`PICK_DATA` 取 decimal 破证据序列化）。
    # 金额一律比较后转成 0/1 再返回。
    b.db(sec, "select status, case when total_amount = 1111.00 then 1 else 0 end as amount_ok "
              "from asset_purchase_version where purchase_id = :P order by version_no desc limit 1",
         ["status=APPROVED", "amount_ok=1"], ["P=PUR"], name="purchase_version_approved")
    b.db(sec, "select count(*) as c from asset_approval_task t "
              "join asset_approval_instance i on i.instance_id = t.instance_id "
              "where i.business_type = 'PURCHASE' and i.business_id = :P and t.status = 'APPROVED'",
         ["c=4"], ["P=PUR"], name="four_nodes_approved")
    if deep:
        b.db(sec, "select count(distinct t.decided_by) as c from asset_approval_task t "
                  "join asset_approval_instance i on i.instance_id = t.instance_id "
                  "where i.business_type = 'PURCHASE' and i.business_id = :P and t.status = 'APPROVED'",
             ["c=4"], ["P=PUR"], name="four_distinct_deciders")
        b.db(sec, "select case when coalesce(sum(v.total_amount), 0) = 1111.00 then 1 else 0 end as c "
                  "from asset_purchase_version v where v.status = 'APPROVED' and v.lab_id = "
                  + str(LAB_ID), ["c=1"], name="approved_quota_fixture")


def report_page_asserts(b, sec, sess, *, expected: dict, asset_var: str):
    """报表页：四卡 + 口径；抽卡片金额进变量，随后与 summary/CSV 三方对齐。

    四张卡是**全范围合计**（`AssetReportServiceImpl.amounts` 不看日期），P12 演示数据里
    已有 40 万量级的已批准额度 / 合同承诺 / 资产价值 / 一条已确认核销记录，
    所以期望值一律是「构建期基线 + 本用例增量」（见 `amounts_baseline()`），
    不再写 `approved=1111.00 / committed=0.00 / writeoff=0.00` 这种全局绝对值。
    """
    b.scope_main(sec, sess)
    b.open(sec, sess, "/asset/reports")
    b.assert_text(sec, sess, "p11.rpt.approved", expected["approved"], timeout=30000)
    b.assert_text(sec, sess, "p11.rpt.committed", expected["committed"])
    b.assert_text(sec, sess, "p11.rpt.writeoff", expected["writeoff"])
    b.assert_text(sec, sess, "p11.rpt.note", AMOUNT_NOTE)
    b.add(b.step(sess, sec, "EXTRACT", {"var": asset_var, "source": "text"}, 20000, "p11.rpt.asset"))


def report_api_cross_check(b, sec, sess, *, asset_var: str):
    """卡片 == /asset/reports/summary（json_extract）：页面与接口不可能是两套数字。

    注意 SQL 里的占位符是 `:A`（绑定到 `asset_var` 那个运行变量），不是 `:AMT_ASSET`——
    直接把变量名写进 SQL 会变成「SQL 有占位、params 没给」，pymysql 会抛 KeyError。
    """
    b.req(sess, sec, "GET", "/dev-api/asset/reports/summary", None, "RPT")
    b.expect_path(sess, sec, "/asset/reports/summary", "code", "200", "GET", status=200)
    b.db(sec, "select case when abs(coalesce(json_extract(:R, '$.data.amounts.assetValue.value'), -1) "
              "- (:A + 0)) < 0.005 then 1 else 0 end as c",
         ["c=1"], ["R=RPT", f"A={asset_var}"], name="asset_card_matches_summary_api")


def amounts_baseline() -> dict:
    """从运行中的 SUT 读一次报表四卡（= 当前库/snapshot 的基线），供用例断言「基线 + 增量」。

    为什么走接口而不是 SQL：`amounts()` 的范围口径（labIds/collegeIds 由 RBAC 解析）写在
    Mapper 里，脚本再抄一份 SQL 就会变成第二套口径。这里只要四个数字，接口给的就是页面要显示的。
    返回值统一格式化成两位小数字符串（页面文案即 `0.00` 形态）。
    """
    import requests

    creds = p8.resolve_credentials([FINANCE])[FINANCE]
    token = p8_http_login(creds)
    resp = requests.get(p8.sut_base() + "/asset/reports/summary",
                        headers={"Authorization": f"Bearer {token}"}, timeout=20)
    body = resp.json() if resp.content else {}
    if resp.status_code != 200 or body.get("code") != 200:
        raise SystemExit(f"报表 summary 不可用（HTTP {resp.status_code}）：{str(body)[:200]}")
    amounts = (body.get("data") or {}).get("amounts") or {}
    out = {}
    for key, name in (("approvedQuota", "approved"), ("committedAmount", "committed"),
                      ("assetValue", "asset"), ("writeoffAmount", "writeoff")):
        raw = (amounts.get(key) or {}).get("value")
        out[name] = _money(raw)
    if not out:
        raise SystemExit("报表 summary 没有 amounts：无法建立金额基线")
    return out


def _money(value) -> str:
    from decimal import Decimal
    if value is None:
        return "0.00"
    return str(Decimal(str(value)).quantize(Decimal("0.01")))


def amounts_expected(**delta) -> dict:
    """基线 + 本用例增量（金额都用 Decimal，避免浮点尾差）。"""
    from decimal import Decimal
    base = amounts_baseline()
    expected = {}
    for key in ("approved", "committed", "asset", "writeoff"):
        amount = Decimal(base[key]) + Decimal(str(delta.get(key, "0")))
        expected[key] = str(amount.quantize(Decimal("0.01")))
    return expected


def writeoff_baseline() -> dict:
    """WRITEOFF 全局基线与夹具域断言所需的数（row count + sum，均以字符串取出）。"""
    conn = p8.sut_db()
    try:
        with conn.cursor() as cur:
            cur.execute("select count(*) as n, cast(coalesce(sum(amount), 0) as char) as total "
                        "from asset_finance_record where record_kind = 'WRITEOFF'")
            row = cur.fetchone()
    finally:
        conn.close()
    return {"rows": int(row["n"]), "amount": _money(row["total"])}


def report_csv_asserts(b, sec, sess, *, approved: str, asset_var: str):
    """点按钮导出（真 GET）→ 提示文案 + 响应 200 + CSV 文本断言（在库侧对变量做 locate）。

    注意：CSV 响应不是 JSON，`ASSERT_RESPONSE` 只能断言 status（带 body_path 会 RESPONSE_NOT_JSON）；
    内容断言一律把 REQUEST 的响应文本当参数绑进 SQL 做 `locate()`。
    """
    b.click(sec, sess, "p11.rpt.export_csv")
    b.assert_text(sec, sess, "p11.toast", "CSV 导出已开始", timeout=25000)
    b.add(b.step(sess, sec, "ASSERT_RESPONSE",
                 {"url_contains": "/asset/reports/export.csv", "method": "GET",
                  "status": 200, "within_ms": 8000}))
    b.req(sess, sec, "GET", "/dev-api/asset/reports/export.csv", None, "RPT_CSV")
    b.add(b.step(sess, sec, "ASSERT_RESPONSE",
                 {"url_contains": "/asset/reports/export.csv", "method": "GET",
                  "status": 200, "within_ms": 8000}))
    b.db(sec, "select case when locate('" + AMOUNT_NOTE + "', :C) > 0 "
              "and locate('" + approved + "', :C) > 0 and locate(:A, :C) > 0 "
              "then 1 else 0 end as c", ["c=1"], ["C=RPT_CSV", f"A={asset_var}"],
         name="csv_amounts_and_note")


def workbench_role(b, sec, sess, *, role: str):
    open_workbench(b, sec, sess)
    b.assert_text(sec, sess, "p11.wb.role", role)


# ---------------------------------------------------------------- 用例 A
def build_case_a(mark: str, elements: dict[str, int]) -> p8.Builder:
    b = p8.Builder(mark, elements)
    code, name = _codes(mark, "A")

    sec = "P11-A01 夹具：设备"
    b.login(sec, CLERK)                                   # DB 宿主（本用例第一个登录）
    fixture_device(b, sec, SCHOOL_CLERK, code=code, name=name,
                   remark=mark + " P11 Worker 夹具，可整批清理")

    sec = "P11-A01 上传四类档案（真实页面 + 真实 PDF）"
    # 该会话的**第一步**必须是 LOGIN：新 context 是 about:blank，
    # SCOPE/OPEN 收尾会校验 origin(page.url)，在 about:blank 上直接 VALIDATION_ERROR。
    b.login(sec, MANAGER)
    open_technical(b, sec, MANAGER, code=code, name=name)
    upload_doc(b, sec, MANAGER, doc_type="MANUAL", file_rel=upload_rel("MANUAL"),
               file_name=UPLOAD_FILES["MANUAL"][0], assert_result=True)
    b.login(sec, CLERK)
    open_technical(b, sec, CLERK, code=code, name=name)
    for doc_type in ("CONTRACT", "INVOICE", "FINANCE"):
        upload_doc(b, sec, CLERK, doc_type=doc_type, file_rel=upload_rel(doc_type),
                   file_name=UPLOAD_FILES[doc_type][0], assert_result=(doc_type == "FINANCE"))
    pick_documents(b, sec)
    document_db_asserts(b, sec)

    sec = "P11-A01 工作台：本人待办（无管理待办）"
    b.login(sec, STUDENT)
    workbench_role(b, sec, STUDENT, role=ROLE_STUDENT)
    b.assert_text(sec, STUDENT, "p11.wb.empty", EMPTY_STUDENT, timeout=25000)

    sec = "P11-A01 借用列表（深链下一步）"
    b.scope_main(sec, STUDENT)
    b.open(sec, STUDENT, "/asset/loan")
    b.wait(sec, STUDENT, "p11.loan.page", timeout=30000)
    b.wait(sec, STUDENT, "p11.loan.table", timeout=25000)
    b.click(sec, STUDENT, "p11.loan.mine")
    b.click(sec, STUDENT, "p11.loan.search")
    b.wait_fixed(sec, STUDENT, 900)
    b.add(b.step(STUDENT, sec, "ASSERT", {"kind": "count_between", "min": 1, "max": 200},
                20000, "p11.loan.next_owner"))

    sec = "P11-A01 加入实验室（成员关系是读设备档案的唯一依据）"
    # 顺序是有意的：先看工作台与借用列表（此时学生没有任何实验室成员关系，
    # /asset/loan 的 scope 是 denyAll → 只能看「本人借用」），再加入 lab 17，
    # 才有资格读 lab 17 设备的技术档案；最后撤权验证「旧 token 立刻失效」。
    b.login(sec, MANAGER)
    fixture_member(b, sec, mark, p8.runtime_users([STUDENT])[STUDENT])

    sec = "P11-A01 技术档案：只读技术资料"
    open_technical(b, sec, STUDENT, code=code, name=name)
    b.assert_text(sec, STUDENT, "p11.doc.table", "使用说明书")
    b.add(b.step(STUDENT, sec, "ASSERT", {"kind": "count_equals", "expected": 1},
                15000, "p11.doc.rows"))
    b.add(b.step(STUDENT, sec, "ASSERT", {"kind": "count_equals", "expected": 0},
                15000, "p11.doc.sensitive"))
    b.add(b.step(STUDENT, sec, "ASSERT", {"kind": "count_equals", "expected": 0},
                15000, "p11.doc.sensitive_typed"))
    b.wait(sec, STUDENT, "p11.doc.preview_btn", timeout=20000)
    b.assert_text(sec, STUDENT, "p11.doc.preview_hint", "将预览")

    sec = "P11-A01 敏感档案接口拒绝 / 技术资料正向"
    b.req(STUDENT, sec, "GET",
          "/dev-api/asset/devices/${DEV}/documents/${DOC_CONTRACT}/preview", None, "PV_CONTRACT",
          name="preview_contract")
    b.expect_path(STUDENT, sec, "/documents/${DOC_CONTRACT}/preview",
                  "data.errorCode", "ASSET_FORBIDDEN", "GET", status=403)
    b.req(STUDENT, sec, "GET", "/dev-api/asset/devices/${DEV}/documents/${DOC_MANUAL}/preview",
          None, "PV_MANUAL", name="preview_manual")
    b.add(b.step(STUDENT, sec, "ASSERT_RESPONSE",
                 {"url_contains": "/documents/${DOC_MANUAL}/preview", "method": "GET",
                  "status": 200, "within_ms": 8000}))
    b.db(sec, "select substring(:P, 2, 4) = char(37, 80, 68, 70) as c", ["c=1"], ["P=PV_MANUAL"],
         name="manual_preview_pdf_prefix")
    # 列表响应的「最后一条」必须是真的列表（放在预览之后，避免被 /preview 抢占）
    b.req(STUDENT, sec, "GET", "/dev-api/asset/devices/${DEV}/documents", None, "DOC_LIST")
    b.expect_path(STUDENT, sec, "/asset/devices/${DEV}/documents", "code", "200", "GET", status=200)
    b.db(sec, "select locate('storagePath', :L) as c", ["c=0"], ["L=DOC_LIST"],
         name="list_response_has_no_storage_path")

    sec = "P11-A01 撤权后新请求被拒绝（同一 token）"
    b.login(sec, MANAGER)
    b.req(MANAGER, sec, "POST", f"/dev-api/asset/lab/{LAB_ID}/members/${{MEMBER}}/revoke", None,
          "REVOKE", name="revoke_member")
    b.expect_path(MANAGER, sec, "/members/${MEMBER}/revoke", "code", "200", "POST", status=200)
    b.db(sec, "select status from asset_lab_member where member_id = :M", ["status=1"], ["M=MEMBER"],
         name="member_revoked")
    b.req(STUDENT, sec, "GET", "/dev-api/asset/devices/${DEV}/documents", None, "DOC_LIST_AFTER")
    b.expect_path(STUDENT, sec, "/asset/devices/${DEV}/documents", "data.errorCode",
                  "ASSET_NOT_FOUND", "GET", status=404)
    b.req(STUDENT, sec, "GET", "/dev-api/asset/devices/${DEV}/documents/${DOC_MANUAL}/preview",
          None, "PV_AFTER")
    b.expect_path(STUDENT, sec, "/documents/${DOC_MANUAL}/preview", "data.errorCode",
                  "ASSET_NOT_FOUND", "GET", status=404)

    sec = "P11-A01 终局断言"
    b.db(sec, "select count(*) as c from asset_device_document where device_id = :D and del_flag = '0'",
         ["c=4"], ["D=DEV"], name="final_documents_4")
    b.db(sec, "select count(*) as c from asset_device_document where device_id = :D "
              "and access_level = 'SENSITIVE'", ["c=3"], ["D=DEV"], name="final_sensitive_3")
    b.db(sec, "select count(*) as c from asset_lab_member where lab_id = " + str(LAB_ID)
              + " and user_id = :U and status = '1'", ["c=1"], ["U=STU_ID"], name="final_member_revoked")
    b.db(sec, "select count(*) as c from asset_device where locate('" + mark + "', asset_code) = 1 "
              "and del_flag = '0'", ["c=1"], name="final_single_device")
    return b


# ---------------------------------------------------------------- 用例 B
def build_case_b(mark: str, elements: dict[str, int]) -> p8.Builder:
    b = p8.Builder(mark, elements)
    code, name = _codes(mark, "B")

    sec = "P11-B01 夹具：设备 + 1111.00 购置额度"
    b.login(sec, CLERK)
    fixture_device(b, sec, SCHOOL_CLERK, code=code, name=name,
                   remark=mark + " P11 Worker 夹具，可整批清理")
    fixture_purchase_1111(b, sec, mark)

    sec = "P11-B01 上传档案（MANUAL + CONTRACT）"
    # 四类档案的完整分类矩阵由用例 A 覆盖（student 只看到 1/4）；
    # B 只传 MANUAL + CONTRACT：资产员的正向读写与报表才是本用例的重点，步数要留出来。
    b.login(sec, MANAGER)
    open_technical(b, sec, MANAGER, code=code, name=name)
    upload_doc(b, sec, MANAGER, doc_type="MANUAL", file_rel=upload_rel("MANUAL"),
               file_name=UPLOAD_FILES["MANUAL"][0])
    b.login(sec, CLERK)
    open_technical(b, sec, CLERK, code=code, name=name)
    upload_doc(b, sec, CLERK, doc_type="CONTRACT", file_rel=upload_rel("CONTRACT"),
               file_name=UPLOAD_FILES["CONTRACT"][0], assert_result=True)
    pick_documents(b, sec, ("MANUAL", "CONTRACT"))
    document_db_asserts(b, sec, tech=1, sensitive=1, total=2)

    sec = "P11-B01 工作台：学院资产员待办"
    workbench_role(b, sec, CLERK, role=ROLE_CLERK)
    b.wait(sec, CLERK, "p11.wb.todo_return", timeout=20000)

    sec = "P11-B01 技术档案：分类可见 + 行内下载 + 预览入口"
    open_technical(b, sec, CLERK, code=code, name=name)
    b.assert_text(sec, CLERK, "p11.doc.table", "采购合同")
    b.add(b.step(CLERK, sec, "ASSERT", {"kind": "count_equals", "expected": 2},
                15000, "p11.doc.rows"))
    b.add(b.step(CLERK, sec, "ASSERT", {"kind": "count_equals", "expected": 1},
                15000, "p11.doc.sensitive"))
    b.add(b.step(CLERK, sec, "ASSERT", {"kind": "count_equals", "expected": 1},
                15000, "p11.doc.sensitive_typed"))
    # 行内下载：按「类型标签的 documentId」把行收窄（SCOPE 的 css 支持 ${}，元素定位值不支持）
    b.scope_css(sec, CLERK, '.el-table__row:has([data-testid="document-type-${DOC_CONTRACT}"])',
                timeout=25000)
    b.click(sec, CLERK, "p11.doc.download_btn")
    b.scope_main(sec, CLERK)
    b.add(b.step(CLERK, sec, "ASSERT_RESPONSE",
                 {"url_contains": "/documents/${DOC_CONTRACT}/download", "method": "GET",
                  "status": 200, "within_ms": 8000}))
    b.wait(sec, CLERK, "p11.doc.preview_btn", timeout=20000)
    b.req(CLERK, sec, "GET", "/dev-api/asset/devices/${DEV}/documents/${DOC_MANUAL}/preview",
          None, "PV_MANUAL")
    b.add(b.step(CLERK, sec, "ASSERT_RESPONSE",
                 {"url_contains": "/documents/${DOC_MANUAL}/preview", "method": "GET",
                  "status": 200, "within_ms": 8000}))
    b.db(sec, "select substring(:P, 2, 4) = char(37, 80, 68, 70) as c", ["c=1"], ["P=PV_MANUAL"],
         name="manual_preview_pdf_prefix")
    b.req(CLERK, sec, "GET", "/dev-api/asset/devices/${DEV}/documents/${DOC_CONTRACT}/download",
          None, "DL_CONTRACT")
    b.add(b.step(CLERK, sec, "ASSERT_RESPONSE",
                 {"url_contains": "/documents/${DOC_CONTRACT}/download", "method": "GET",
                  "status": 200, "within_ms": 8000}))
    b.db(sec, "select substring(:P, 2, 4) = char(37, 80, 68, 70) as c", ["c=1"], ["P=DL_CONTRACT"],
         name="contract_download_pdf_prefix")

    sec = "P11-B01 报表：四卡 + 口径 + CSV"
    # 本用例增量：申购 1111.00（approved）+ 新建一台 1111.00 的资产（asset）；合同/核销不动
    expect_b = amounts_expected(approved=PURCHASE_AMOUNT, asset=PURCHASE_AMOUNT)
    report_page_asserts(b, sec, CLERK, expected=expect_b, asset_var="AMT_ASSET")
    report_api_cross_check(b, sec, CLERK, asset_var="AMT_ASSET")
    report_csv_asserts(b, sec, CLERK, approved=expect_b["approved"], asset_var="AMT_ASSET")

    sec = "P11-B01 终局断言"
    b.db(sec, "select status from asset_purchase where purchase_id = :P", ["status=APPROVED"],
         ["P=PUR"], name="final_purchase_approved")
    b.db(sec, "select count(*) as c from asset_fund_reservation r "
              "join asset_purchase_version v on v.version_id = r.version_id "
              "where v.purchase_id = :P and r.amount = 1111.00", ["c=1"], ["P=PUR"],
         name="final_fund_reserved")
    return b


# ---------------------------------------------------------------- 用例 C
def build_case_c(mark: str, elements: dict[str, int]) -> p8.Builder:
    b = p8.Builder(mark, elements)

    sec = "P11-C01 夹具：1111.00 购置额度（四节点审批）"
    b.login(sec, CLERK)
    fixture_purchase_1111(b, sec, mark, deep=True)

    sec = "P11-C01 财务工作台"
    b.login(sec, FINANCE)
    workbench_role(b, sec, FINANCE, role=ROLE_FINANCE)

    sec = "P11-C01 报表四卡 + 口径 + CSV 导出"
    # C 只走申购（不建账、不出合同）：approved +1111.00，其余三卡 = 基线
    expect_c = amounts_expected(approved=PURCHASE_AMOUNT)
    report_page_asserts(b, sec, FINANCE, expected=expect_c, asset_var="AMT_ASSET")
    report_api_cross_check(b, sec, FINANCE, asset_var="AMT_ASSET")
    report_csv_asserts(b, sec, FINANCE, approved=expect_c["approved"], asset_var="AMT_ASSET")

    sec = "P11-C01 配件清单：独立页面（不是资料附件）"
    b.scope_main(sec, FINANCE)
    b.open(sec, FINANCE, "/asset/accessories")
    b.wait(sec, FINANCE, "p11.acc.page", timeout=30000)
    b.wait(sec, FINANCE, "p11.acc.device", timeout=25000)
    # 表格要选中设备后才渲染；这里只验「独立页面 + 设备下拉 + 新增/履历入口」都在，
    # 不为了凑一步去点一个没有夹具的设备（口径：配件清单不是资料附件数量）。
    b.wait(sec, FINANCE, "p11.acc.add", timeout=20000)
    b.wait(sec, FINANCE, "p11.acc.history", timeout=20000)

    sec = "P11-C01 WRITEOFF 与审批链一致性"
    # 原来断言「全库 WRITEOFF 0 行 / 0 元」——那是旧演示数据恰好没有核销。
    # P12 的演示数据里有一条真实闭环的 WRITEOFF（处置 17001 → WRITTEN_OFF），全局 0 必然变红。
    # 改成三条更强的：①全局行数/金额 = 基线（本用例没有新增核销）；
    # ②夹具范围：这单申购/该设备没有任何 WRITEOFF 记录；③金额与卡片一致（页面已断言）。
    writeoff = writeoff_baseline()
    b.db(sec, "select count(*) as c from asset_finance_record f "
              "where f.record_kind = 'WRITEOFF'", ["c=" + str(writeoff["rows"])],
         name="writeoff_rows_at_baseline")
    b.db(sec, "select case when cast(coalesce(sum(f.amount), 0) as char) = :BASE then 1 else 0 end as c "
              "from asset_finance_record f where f.record_kind = 'WRITEOFF'",
         ["c=1"], ["BASE=" + writeoff["amount"]], name="writeoff_amount_at_baseline")
    b.db(sec, "select count(*) as c from asset_finance_record f "
              "where f.record_kind = 'WRITEOFF' and f.status = 'CONFIRMED' "
              "and (f.purchase_id = :P or f.registration_id in "
              "(select registration_id from asset_registration where purchase_id = :P))",
         ["c=0"], ["P=PUR"], name="no_writeoff_for_fixture")
    b.db(sec, "select count(*) as c from asset_approval_task t "
              "join asset_approval_instance i on i.instance_id = t.instance_id "
              "where i.business_type = 'PURCHASE' and i.business_id = :P and t.status = 'APPROVED'",
         ["c=4"], ["P=PUR"], name="four_nodes_approved")
    b.db(sec, "select count(distinct t.decided_by) as c from asset_approval_task t "
              "join asset_approval_instance i on i.instance_id = t.instance_id "
              "where i.business_type = 'PURCHASE' and i.business_id = :P and t.status = 'APPROVED'",
         ["c=4"], ["P=PUR"], name="four_distinct_deciders")

    sec = "P11-C01 终局断言"
    b.db(sec, "select status from asset_purchase where purchase_id = :P", ["status=APPROVED"],
         ["P=PUR"], name="final_purchase_approved")
    b.db(sec, "select case when total_amount = 1111.00 then 1 else 0 end as c "
              "from asset_purchase_version where purchase_id = :P "
              "order by version_no desc limit 1", ["c=1"], ["P=PUR"],
         name="final_version_amount")
    b.db(sec, "select count(*) as c from asset_approval_instance where business_type = 'PURCHASE' "
              "and business_id = :P and status = 'APPROVED'", ["c=1"], ["P=PUR"],
         name="final_instance_approved")
    return b


CASE_SPECS[0]["build"] = build_case_a
CASE_SPECS[1]["build"] = build_case_b
CASE_SPECS[2]["build"] = build_case_c


# ---------------------------------------------------------------- 平台资产登记（幂等）
def ensure_pages() -> dict[str, int]:
    pages = {p["page_key"]: p["id"] for p in
             (p8.call("GET", f"/projects/{PROJECT_ID}/pages?page_size=100").get("items") or [])}
    for key, name, path, purpose in PAGES:
        if key in pages:
            continue
        created = p8.call("POST", f"/projects/{PROJECT_ID}/pages",
                          json={"page_key": key, "name": name, "path": path,
                                "purpose": purpose, "enabled": True})
        pages[key] = int(created["id"])
    return pages


def ensure_elements(pages: dict[str, int], specs=None) -> dict[str, int]:
    """建元素；已存在但定位/允许操作/约束与脚本不一致时就地 PATCH（元素表自愈）。

    注意：平台的 ensure 逻辑**不 diff 兜底定位器**（HANDOVER §4），改兜底必须同时改主定位。
    """
    out: dict[str, int] = {}
    cache: dict[int, list[dict]] = {}
    for spec in ELEMENTS if specs is None else specs:
        page_id = pages[spec["page"]]
        if page_id not in cache:
            cache[page_id] = p8.call("GET", f"/pages/{page_id}/elements?page_size=100").get("items") or []
        found = next((e for e in cache[page_id] if e.get("element_key") == spec["key"]), None)
        locators = [{"priority": index, "kind": "css", "value": value}
                    for index, value in enumerate(spec["fallbacks"], start=2)]
        payload = {
            "element_key": spec["key"], "name": spec["name"],
            "purpose": "P11 Worker 验收：工作台/受控档案/配件/报表",
            "control_type": spec["control"], "locator_type": spec["locator_type"],
            "locator_value": spec["locator_value"], "allowed_actions": spec["actions"],
            "input_constraints": spec["constraints"], "locators": locators,
            "required": False, "sensitive": False, "enabled": True,
        }
        if found:
            current = {
                "locator_value": found.get("locator_value"),
                "locator_type": found.get("locator_type"),
                "allowed_actions": found.get("allowed_actions") or [],
                "input_constraints": found.get("input_constraints") or {},
                "control_type": found.get("control_type"),
            }
            wanted = {
                "locator_value": payload["locator_value"],
                "locator_type": payload["locator_type"],
                "allowed_actions": payload["allowed_actions"],
                "input_constraints": payload["input_constraints"],
                "control_type": payload["control_type"],
            }
            if current != wanted:
                p8.call("PATCH", f"/elements/{found['id']}", json=payload)
            out[spec["key"]] = int(found["id"])
            continue
        created = p8.call("POST", f"/pages/{page_id}/elements", json=payload)
        out[spec["key"]] = int(created["id"])
        cache[page_id].append(created)
    return out


def ensure_cases() -> dict[str, int]:
    items = p8.call("GET", f"/test-cases?project_id={PROJECT_ID}&page_size=100").get("items") or []
    by_name = {item["name"]: item for item in items}
    out: dict[str, int] = {}
    for spec in CASE_SPECS:
        body = {"project_id": PROJECT_ID, "name": spec["name"], "description": spec["desc"],
                "requires": REQUIRES, "mutates": True, "enabled": True}
        existing = by_name.get(spec["name"])
        if existing:
            wanted = (existing.get("description"), sorted(existing.get("requires") or []),
                      bool(existing.get("mutates")), bool(existing.get("enabled")))
            if wanted != (spec["desc"], sorted(REQUIRES), True, True):
                p8.call("PATCH", f"/test-cases/{existing['id']}", json=body)
            out[spec["key"]] = int(existing["id"])
            continue
        out[spec["key"]] = int(p8.call("POST", "/test-cases", json=body)["id"])
    return out


# ---------------------------------------------------------------- 就绪自检（探针，不当证据）
def resolve_env() -> dict:
    """解析 LAB_ID / DEPT_ID / COLLEGE_ID / FUND_PROJECT_ID（只读主数据，不改一行）。

    三条硬前置不满足就报错：实验室存在且负责人是 lab_manager01、能找到一个启用部门、
    经费项目可用额度 ≥ 1111.00。宁可生成时报错，也不要把错的环境事实冻进用例。
    """
    global LAB_ID, LAB_NAME, DEPT_ID, COLLEGE_ID, FUND_PROJECT_ID
    from decimal import Decimal
    conn = p8.sut_db()
    try:
        with conn.cursor() as cur:
            cur.execute("select l.lab_id, l.lab_name, l.college_id, c.dept_id as college_dept "
                        "from asset_lab l left join asset_college c "
                        "on c.college_id = l.college_id and c.del_flag = '0' "
                        "join sys_user u on u.user_id = l.manager_user_id "
                        "where l.del_flag = '0' and l.status = '0' and u.user_name = %s "
                        "order by (l.lab_code like %s) desc, l.lab_id limit 1",
                        (p8.runtime_users([MANAGER])[MANAGER], '%AREDESIGN%'))
            lab = cur.fetchone()
            if not lab or lab.get("college_dept") is None:
                raise SystemExit("找不到 lab_manager01 负责的实验室（或该学院没配 dept_id）")
            LAB_ID, LAB_NAME = int(lab["lab_id"]), str(lab["lab_name"])
            COLLEGE_ID = int(lab["college_id"])
            college_dept = int(lab["college_dept"])
            cur.execute("select dept_id from sys_dept where status = '0' and del_flag = '0' "
                        "and dept_id <> %s and ancestors like concat('%%,', %s) "
                        "order by dept_id limit 1", (college_dept, college_dept))
            sub = cur.fetchone()
            DEPT_ID = int(sub["dept_id"]) if sub else college_dept

            cur.execute("select project_id, cast(approved_amount - reserved_amount - committed_amount "
                        "as char) as available from asset_fund_project "
                        "where status = 'ACTIVE' and owner_user_id = "
                        "(select user_id from sys_user where user_name = %s) "
                        "order by (approved_amount - reserved_amount - committed_amount) desc, "
                        "project_id limit 1", (p8.runtime_users([TEACHER])[TEACHER],))
            fund = cur.fetchone()
            if not fund:
                cur.execute("select project_id, cast(approved_amount - reserved_amount - committed_amount "
                            "as char) as available from asset_fund_project where status = 'ACTIVE' "
                            "order by (approved_amount - reserved_amount - committed_amount) desc, "
                            "project_id limit 1")
                fund = cur.fetchone()
            if not fund:
                raise SystemExit("asset_fund_project 没有 ACTIVE 项目：P11 的 1111.00 申购无法预占")
            if Decimal(str(fund["available"])) < Decimal(PURCHASE_AMOUNT):
                raise SystemExit(
                    f"经费项目 {fund['project_id']} 可用额度 {fund['available']} < {PURCHASE_AMOUNT}："
                    "P11 的申购会 409（额度不足）。请调大 approved_amount 或换经费项目。")
            FUND_PROJECT_ID = int(fund["project_id"])
    finally:
        conn.close()
    return {"labId": LAB_ID, "labName": LAB_NAME, "deptId": DEPT_ID, "collegeId": COLLEGE_ID,
            "fundProjectId": FUND_PROJECT_ID}


def contract_readiness() -> dict:
    problems: list[str] = []
    detail: dict = {}
    try:
        conn = p8.sut_db()
        try:
            with conn.cursor() as cur:
                cur.execute("select column_name as c from information_schema.columns "
                            "where table_schema = database() and table_name = 'asset_device_document' "
                            "and column_name in ('access_level','content_type')")
                cols = sorted(r["c"] for r in cur.fetchall())
                detail["documentColumns"] = cols
                if len(cols) < 2:
                    problems.append("迁移 069 未应用：asset_device_document 缺 access_level/content_type " + str(cols))
                cur.execute("select menu_id, visible, ifnull(perms, '') as perms from sys_menu "
                            "where menu_id in (2510, 2570, 3100, 3220)")
                menus = {int(r["menu_id"]): dict(r) for r in cur.fetchall()}
                detail["menus"] = menus
                for menu_id in (2510, 2570, 3100, 3220):
                    if menu_id not in menus:
                        problems.append(f"迁移 070/071 未应用：缺菜单 {menu_id}")
                if 2570 in menus and menus[2570].get("perms") != "asset:accessory:list":
                    problems.append("迁移 071 未应用：2570 仍不是 asset:accessory:list")
                if 3220 in menus and menus[3220].get("perms") != "asset:report:export":
                    problems.append("迁移 071 未应用：3220 不是 asset:report:export")
                cur.execute("select l.lab_id, l.college_id, l.manager_user_id from asset_lab l "
                            "join sys_user u on u.user_id = l.manager_user_id "
                            "where l.lab_id = %s and u.user_name = %s", (LAB_ID,
                                                                          p8.runtime_users([MANAGER])[MANAGER]))
                lab = cur.fetchone()
                detail["lab"] = lab
                if not lab:
                    problems.append(f"lab {LAB_ID} 不存在或负责人不是 lab_manager01：{lab}")
                cur.execute("select user_id, pwd_update_date from sys_user where user_name in (%s, %s, %s, %s)",
                            (p8.runtime_users([CLERK])[CLERK], p8.runtime_users([FINANCE])[FINANCE],
                             p8.runtime_users([TEACHER])[TEACHER], p8.runtime_users([APPROVER])[APPROVER]))
                detail["accounts"] = len(cur.fetchall())
                if detail["accounts"] < 4:
                    problems.append("P11 需要的 clerk101/finance/teacher01/appr101 账号不齐")
        finally:
            conn.close()
    except Exception as error:  # noqa: BLE001 - 连不上库就是没就绪
        problems.append(f"A 库连接失败：{error}")

    prompts = {}
    try:
        # 只探「路由在不在、权限口径对不对」，不建任何业务数据。
        # RuoYi 的 403 是真实 HTTP 403 + body.code=403（AssetExceptionHandler），所以直接看状态码。
        cases = [
            (STUDENT, "GET", "/asset/workbench", (200,)),
            (CLERK, "GET", "/asset/workbench", (200,)),
            (FINANCE, "GET", "/asset/workbench", (200,)),
            (CLERK, "GET", "/asset/reports/export.csv", (200,)),
            (MANAGER, "GET", "/asset/reports/export.csv", (403,)),
            (STUDENT, "GET", "/asset/devices/1/documents", (200, 403, 404)),
            (STUDENT, "GET", "/asset/devices/1/documents/1/preview", (403, 404)),
        ]
        for alias, method, path, allowed in cases:
            probe = p8_probe(alias, method, path)
            prompts[f"{alias}:{path}"] = probe
            if probe["status"] not in allowed:
                problems.append(f"{alias} {method} {path} 期望 {allowed}，实际 {probe['status']} {probe['msg'][:80]}")
            if "No static resource" in probe["msg"]:
                problems.append(f"后端 P11 路由未落地：{method} {path} 仍是 404 静态资源")
    except Exception as error:  # noqa: BLE001
        problems.append(f"后端 P11 路由探活异常：{error}")
    detail["probes"] = prompts
    detail["problems"] = problems
    detail["ready"] = not problems
    return detail


def p8_probe(alias: str, method: str, path: str) -> dict:
    """以某个真实账号发一次探活请求，返回 {status, code, msg}（不打印 token）。"""
    import requests

    creds = p8.resolve_credentials([alias])[alias]
    token = requests.post(p8.sut_base() + "/login",
                          json={"username": creds["username"], "password": creds["password"]},
                          timeout=20).json().get("token")
    resp = requests.request(method, p8.sut_base() + path,
                            headers={"Authorization": f"Bearer {token}"}, timeout=30)
    try:
        body = resp.json()
    except ValueError:
        body = {}
    return {"status": resp.status_code, "code": body.get("code"),
            "errorCode": (body.get("data") or {}).get("errorCode") if isinstance(body.get("data"), dict) else None,
            "msg": str(body.get("msg") or "")[:160]}


def p8_probe_status(alias: str, method: str, path: str) -> int:
    return int(p8_probe(alias, method, path)["status"])


# ---------------------------------------------------------------- 环境就绪 / 提交 / 轮询
def environment_snapshot() -> dict:
    items = p8.call("GET", "/environments").get("items") or []
    row = next((r for r in items if r.get("code") == "env_a"), {})
    return {"code": row.get("code"), "status": row.get("status"),
            "openLease": row.get("open_lease"), "db": row.get("db_name")}


def wait_env_ready(timeout_s: int = 900, interval_s: int = 20) -> dict:
    """提交前等三件事都就绪：平台健康、env_a FREE（无租约）、后端 /asset/workbench 对登录用户 200。

    Lead 的 bootstrap/pytest 正在跑时环境池会被租用/恢复；此时提交只会拿到一堆假失败
    （HANDOVER §4：Worker 租环境期间不要跑 pytest，两拨 pytest 也不能同时跑）。
    """
    deadline = time.time() + timeout_s
    last: dict = {}
    while time.time() < deadline:
        # p8.call 已经把 AjaxResult 的 data 解包出来：health 就是 {api, database, worker}
        health = p8.call("GET", "/health") or {}
        snap = environment_snapshot()
        status = p8_probe_status(STUDENT, "GET", "/asset/workbench")
        last = {"health": health, "env": snap, "workbenchHttp": status}
        if bool(health.get("database")) and snap.get("status") == "FREE" \
                and not snap.get("openLease") and status == 200:
            return {"ready": True, **last}
        time.sleep(interval_s)
    return {"ready": False, **last}


def write_evidence(task_id: int, payload: dict) -> Path:
    EVIDENCE.mkdir(parents=True, exist_ok=True)
    path = EVIDENCE / f"worker-p11-task{task_id}.json"
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, default=str),
                    encoding="utf-8")
    return path


def mark_of_p11_task(task_id: int) -> str | None:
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


def collect_sensitive_denials(results: dict) -> list[dict]:
    """从步骤证据里把「敏感档案被拒」的 HTTP 状态与 errorCode 抓出来（证据要能一眼核对）。"""
    denials = []
    for case in results.get("cases") or []:
        for step in case.get("steps") or []:
            evidence = step.get("evidence") or {}
            response = evidence.get("response") or {}
            actual = str(response.get("actual") or "")
            if actual in ("ASSET_FORBIDDEN", "ASSET_NOT_FOUND"):
                denials.append({
                    "caseNo": case.get("case_no"), "stepNo": step.get("step_no"),
                    "keyword": step.get("keyword_code"), "section": step.get("section"),
                    "url": response.get("url"), "method": response.get("method"),
                    "httpStatus": response.get("status"), "errorCode": actual,
                    "stepStatus": step.get("status"),
                })
    return denials


def collect_csv_evidence(results: dict) -> list[dict]:
    out = []
    for case in results.get("cases") or []:
        for step in case.get("steps") or []:
            request = (step.get("evidence") or {}).get("request") or {}
            url = str(request.get("url") or "")
            if "export.csv" not in url:
                continue
            out.append({
                "caseNo": case.get("case_no"), "stepNo": step.get("step_no"),
                "url": url, "status": request.get("status"),
                "head": str(request.get("body") or "")[:220],
            })
    return out


def cleanup_snapshot(mark: str | None) -> dict:
    """调用 clean_worker_p11 的 dry-run，把 remaining_total 记进证据（不在这里真删）。"""
    if not mark:
        return {"skipped": "no mark"}
    try:
        import importlib.util as _ilu

        path = ROOT / "scripts" / "verify" / "sut_a_redesign" / "clean_worker_p11.py"
        spec = _ilu.spec_from_file_location("clean_worker_p11", path)
        module = _ilu.module_from_spec(spec)
        assert spec.loader is not None
        spec.loader.exec_module(module)
        return module.run(mark, apply=False)
    except SystemExit as error:
        return {"error": str(error)[:300]}
    except Exception as error:  # noqa: BLE001
        return {"error": f"{type(error).__name__}: {error}"[:300]}


def assemble(task_id: int, mark: str | None, frozen: dict | None, builders: dict[str, p8.Builder],
             case_ids: dict[str, int]) -> dict:
    task = p8.call("GET", f"/tasks/{task_id}")
    results = p8.task_results_payload(task_id)
    ordered = [spec["key"] for spec in CASE_SPECS if spec["key"] in builders]
    named_by_case = {str(index): builders[key].named for index, key in enumerate(ordered, start=1)}
    summary = p8.summarize(results, named_by_case, builders)
    return {
        "kind": "worker-p11-run",
        "generatedAt": datetime.now().isoformat(timespec="seconds"),
        "mark": mark,
        "caseIds": case_ids,
        "frozen": frozen,
        "task": p8.slim_task(task),
        "screenshots": p8.screenshot_sample(task_id),
        "summary": summary,
        "sensitiveDenials": collect_sensitive_denials(results),
        "csv": collect_csv_evidence(results),
        "cleanup": cleanup_snapshot(mark),
        "results": p8.slim_results(results),
    }


def print_report(payload: dict, path: Path) -> None:
    task = payload["task"]
    summary = payload["summary"]
    counts = summary["counts"]
    print(json.dumps({
        "taskId": task.get("id"), "status": task.get("status"),
        "startedAt": task.get("started_at"), "finishedAt": task.get("finished_at"),
        "caseIds": payload.get("caseIds"), "mark": payload.get("mark"),
        "steps": counts,
        "screenshots": {k: payload["screenshots"][k]
                        for k in ("sampled", "nonBlankCount", "urlOkCount")},
        "sensitiveDenials": len(payload["sensitiveDenials"]),
        "csvSteps": len(payload["csv"]),
        "cleanupRemaining": (payload.get("cleanup") or {}).get("remaining_total"),
        "evidence": str(path),
    }, ensure_ascii=False, indent=2, default=str))
    for case in summary["cases"]:
        print(f"  [case {case['caseNo']} {case['caseName']}] status={case['status']} "
              f"steps={case['steps']} pass={case['passed']} assertDb={case['assertDb']}")
        for item in case["sections"]:
            print(f"      · {item['section']}: steps={item['steps']} pass={item['passed']} "
                  f"fail={item['failed']} assertDb={item['assertDb']} "
                  f"pageActions={item['pageActions']}")
    for item in summary["failures"][:40]:
        print(f"  FAIL case {item['caseNo']} step {item['stepNo']} {item['keyword']} "
              f"{item['section']} {item['errorCode']} {str(item['message'])[:260]}")
    if summary["finalAssertions"]:
        print("  -- 终局断言实取值 --")
    for label, item in summary["finalAssertions"].items():
        print(f"  · {label} expect={item['expect']} "
              f"rows={json.dumps(item['rows'], ensure_ascii=False, default=str)[:260]}")
    if payload["sensitiveDenials"]:
        print("  -- 敏感档案拒绝证据 --")
        for item in payload["sensitiveDenials"]:
            print(f"  · case {item['caseNo']} step {item['stepNo']} {item['method']} {item['url']} "
                  f"-> {item['httpStatus']} {item['errorCode']}")
    if payload["csv"]:
        print("  -- CSV 导出 --")
        for item in payload["csv"]:
            print(f"  · case {item['caseNo']} step {item['stepNo']} {item['url']} "
                  f"{item['status']} {item['head'][:120]}")
    cleanup = payload.get("cleanup") or {}
    print(f"  -- 清理 -- remaining_total={cleanup.get('remaining_total')} "
          f"counts={cleanup.get('counts')}")


# ---------------------------------------------------------------- 探针：页面上真实存在的 testid
def audit_ui() -> dict:
    """探针（**不是任务证据**）：把 5 个页面上真实存在的 data-testid 打出来。

    FE 再改 testid 时先跑这个，再看元素表里哪几个对不上：`--no-submit` 之前改元素，
    比提交后烧一次租约要快得多。
    """
    from playwright.sync_api import sync_playwright

    creds = p8.resolve_credentials([CLERK])[CLERK]
    token = p8_http_login(creds)
    origin = p8.frontend_origin()
    found: dict[str, dict] = {}
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        try:
            context = browser.new_context(viewport={"width": 1440, "height": 900})
            context.add_cookies([{"name": "Admin-Token", "value": token, "url": origin}])
            for _key, name, path, _purpose in PAGES:
                page = context.new_page()
                page.goto(origin + path, wait_until="domcontentloaded", timeout=45000)
                page.wait_for_timeout(2500)
                ids = sorted(set(page.evaluate(
                    "() => Array.from(document.querySelectorAll('[data-testid]'))"
                    ".map(e => e.getAttribute('data-testid'))")))
                found[path] = {"url": page.url, "testIds": ids}
                page.close()
            context.close()
        finally:
            browser.close()
    expected: dict[str, list[str]] = {}
    for spec in ELEMENTS:
        values = [spec["locator_value"]] + [item for item in spec["fallbacks"] if item.startswith("[")]
        expected[spec["key"]] = [value.split('"')[1] if '"' in value else value for value in values]
    return {"probe": True, "note": "探针链路，不作为任务证据（AGENTS.md 规则 8）",
            "pages": found, "expectedTestIds": expected}


def p8_http_login(creds: dict) -> str:
    import requests

    body = requests.post(p8.sut_base() + "/login",
                         json={"username": creds["username"], "password": creds["password"]},
                         timeout=20).json()
    token = body.get("token")
    if not token:
        raise SystemExit("SUT 登录失败，无法跑 UI 探针")
    return token


# ---------------------------------------------------------------- main
def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--mark", default=None, help="复用上一轮 MARK（默认前缀 + 6 位随机）")
    parser.add_argument("--timeout", type=int, default=3600, help="轮询任务终态的最长秒数")
    parser.add_argument("--wait-timeout", type=int, default=900, help="提交前等环境就绪的最长秒数")
    parser.add_argument("--submit", action="store_true",
                        help="跑任务：建任务 → 等环境就绪 → 提交 → 轮询 → 写证据")
    parser.add_argument("--no-submit", action="store_true", help="只建/更新用例与预检（默认行为，显式同义）")
    parser.add_argument("--create-task", action="store_true", help="只建草稿任务（仍不提交）")
    parser.add_argument("--submit-task", type=int, default=None, help="提交一个已建好的任务")
    parser.add_argument("--task-id", type=int, default=None, help="已有任务：只轮询 + 汇总证据")
    parser.add_argument("--audit-ui", action="store_true", help="探针：列出页面真实 testid（非证据）")
    parser.add_argument("--check", action="store_true", help="只打印就绪自检")
    parser.add_argument("--force", action="store_true", help="契约没就绪也提交（会得到一堆假失败）")
    args = parser.parse_args()

    if args.audit_ui:
        print(json.dumps(audit_ui(), ensure_ascii=False, indent=2))
        return

    files = ensure_upload_fixtures()
    print("uploadFixtures", json.dumps(files, ensure_ascii=False))

    print("env", json.dumps(resolve_env(), ensure_ascii=False))

    readiness = contract_readiness()
    print("readiness", json.dumps(readiness, ensure_ascii=False, default=str))
    if args.check:
        return
    # 金额基线要走运行中的 SUT（报表 summary）：放在 --check 之后，SUT 没起时至少还能看就绪自检。
    amounts_base = amounts_baseline()
    writeoff_base = writeoff_baseline()
    print("amountsBaseline", json.dumps(amounts_base, ensure_ascii=False),
          "writeoffBaseline", json.dumps(writeoff_base, ensure_ascii=False))

    if args.task_id:
        frozen = p8.verify_frozen(args.task_id)
        mark = args.mark or mark_of_p11_task(args.task_id)
        elements = ensure_elements(ensure_pages())
        builders = {spec["key"]: spec["build"](mark, elements) for spec in CASE_SPECS}
        case_ids = {str(b.get("caseNo")): b.get("caseId") for b in frozen["cases"]}
        payload = assemble(args.task_id, mark, frozen, builders, case_ids)
        path = write_evidence(args.task_id, payload)
        print_report(payload, path)
        return

    if args.submit_task:
        ready = wait_env_ready(args.wait_timeout)
        print("env", json.dumps(ready, ensure_ascii=False, default=str))
        if not ready["ready"] and not args.force:
            raise SystemExit("环境还没就绪（池未 FREE / 后端 /asset/workbench 非 200），拒绝提交。")
        p8.do_submit(args.submit_task)
        frozen = p8.verify_frozen(args.submit_task)
        if frozen["problems"]:
            raise SystemExit("冻结快照自检失败：" + "；".join(frozen["problems"]))
        p8.poll_task(args.submit_task, args.timeout)
        mark = args.mark or mark_of_p11_task(args.submit_task)
        elements = ensure_elements(ensure_pages())
        builders = {spec["key"]: spec["build"](mark, elements) for spec in CASE_SPECS}
        case_ids = {str(b.get("caseNo")): b.get("caseId") for b in frozen["cases"]}
        payload = assemble(args.submit_task, mark, frozen, builders, case_ids)
        path = write_evidence(args.submit_task, payload)
        print_report(payload, path)
        return

    mark = args.mark or (MARK_PREFIX + f"{secrets.randbelow(10 ** 6):06d}")
    creds = p8.resolve_credentials(ALIASES)
    ensured = p8.ensure_identities(creds)
    pages = ensure_pages()
    elements = ensure_elements(pages)
    print("pages", len(pages), "elements", len(elements), "identities", len(ensured))

    case_ids = ensure_cases()
    builders: dict[str, p8.Builder] = {}
    preflights: dict[str, dict] = {}
    for spec in CASE_SPECS:
        builder = spec["build"](mark, elements)
        p8.put_steps(case_ids[spec["key"]], builder.steps)
        builders[spec["key"]] = builder
        preflights[spec["key"]] = p8.preflight(case_ids[spec["key"]])
        counts = preflights[spec["key"]]
        print(f"case {spec['key']} id={case_ids[spec['key']]} steps={counts['stepCount']} "
              f"ui={counts['uiSteps']} "
              f"keywords={json.dumps(counts['keywordCounts'], ensure_ascii=False)}")
        if not 30 <= int(counts["stepCount"]) <= 90:
            raise SystemExit(f"用例 {spec['key']} 步数 {counts['stepCount']} 不在 30—90（任务书要求）")
    print("mark", mark)
    print("preflight", json.dumps(preflights, ensure_ascii=False))

    summary_path = EVIDENCE / f"worker-p11-{mark}-preflight.json"
    EVIDENCE.mkdir(parents=True, exist_ok=True)
    if not args.submit and not args.create_task:
        summary_path.write_text(json.dumps({"mark": mark, "caseIds": case_ids,
                                            "preflight": preflights, "readiness": readiness,
                                            "uploadFixtures": files},
                                           ensure_ascii=False, indent=2, default=str),
                                encoding="utf-8")
        print("preflight-evidence", str(summary_path))
        return

    task_id = p8.create_task([case_ids[spec["key"]] for spec in CASE_SPECS])
    print("task", task_id, "case_ids", [case_ids[s["key"]] for s in CASE_SPECS],
          "(已建，未提交；冻结发生在 submit)")
    summary_path.write_text(json.dumps({"mark": mark, "taskId": task_id, "caseIds": case_ids,
                                        "preflight": preflights, "readiness": readiness,
                                        "uploadFixtures": files},
                                       ensure_ascii=False, indent=2, default=str),
                            encoding="utf-8")
    print("preflight-evidence", str(summary_path))
    if not args.submit:
        return

    if not readiness["ready"] and not args.force:
        raise SystemExit(
            "后端/库的 P11 契约未就绪，拒绝提交（避免用一次租约换一堆假失败）："
            + "；".join(readiness["problems"])
            + "。就绪后重跑本脚本，或先 --no-submit 生成用例。")

    # 提交前必须确认：平台健康、env_a FREE（无租约）、后端 /asset/workbench 对登录用户 200。
    # 404 说明快照/后端还没就绪（HANDOVER §4：新增表/列/菜单不进快照，Worker 一恢复就回到升级前）。
    ready = wait_env_ready(args.wait_timeout)
    print("env", json.dumps(ready, ensure_ascii=False, default=str))
    if not ready["ready"] and not args.force:
        raise SystemExit("环境还没就绪（池未 FREE / 后端 /asset/workbench 非 200），拒绝提交。")

    p8.do_submit(task_id)
    frozen = p8.verify_frozen(task_id)
    print("frozen", json.dumps({k: frozen[k] for k in ("taskId", "problems")}, ensure_ascii=False))
    if frozen["problems"]:
        raise SystemExit("冻结快照自检失败：" + "；".join(frozen["problems"]))

    p8.poll_task(task_id, args.timeout)
    payload = assemble(task_id, mark, frozen, builders, case_ids)
    path = write_evidence(task_id, payload)
    print_report(payload, path)


if __name__ == "__main__":
    main()
