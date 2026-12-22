"""P13 平台 Worker 正式回归：角色菜单与能力一致性（**只读**）。

为什么要有这条用例
------------------
P13 在前端按 `/asset/context.capabilities` 收口 A 业务菜单（`src/utils/assetMenuAccess.js`）。
它解决了「admin 点开 24 个页面全 403」，但同一段代码也可能**把合法入口藏掉**：
`menus` 表给了角色权限、后端接口也放行，前端却因为能力表里少一个 action 不渲染。

浏览器探针（`probe_role_menu_matrix.py`）只能证明「我跑的这一轮是这样」。
这条用例把结论固化成平台资产：Worker 每次租环境跑一遍，任何人改能力表/菜单表/过滤表
导致「合法入口消失」都会在这一步变红。

它断言什么（每角色 3–5 个关键页）
--------------------------------
1. **侧边栏里有这个入口** —— `ASSERT text_contains` 打在 `.sidebar-container` 上。
   引擎的 ASSERT 读的是 `text_content`（`engine.py:972`），折叠子菜单的标题也在里面，
   所以不依赖菜单是否展开。
2. **页面真的打开并渲染** —— `WAIT` 该页根节点的 `data-testid`。
   如果 P13 把这条路由过滤掉了，前端不会注册它，`OPEN` 落到 404/首页，这个 testid 永远不出现。
3. **没有错误横幅** —— `WAIT kind=hidden` 打在该页的 `data-testid="*-error"` 上
   （P6/P8/P11 各页统一有这一根）。
4. **主列表接口 `code=200`** —— `REQUEST` + `ASSERT_RESPONSE`。URL 上加 `?_p13probe=<n>`
   唯一后缀，避免命中页面自己刚发过的那条同 URL 响应（`assert_response` 取最后一条匹配）。
5. **admin 深链仍被收口** —— `OPEN /asset/device` 后必须停在 `/index` 的工作台
   （`workbench-page` 出现），证明「隐藏入口」这件事还在，而不是被这轮改动放开。

不复用的东西
------------
`create_worker_cases_p8.py` 的 `Builder` / 平台客户端 / `put_steps` / `preflight` 直接 import 复用
（**不修改 p8**）；p8 的 `ensure_pages/ensure_elements/ensure_cases` 绑死了 P8 的页面与元素表，
这里按同样的形状自带一份。

环境无关性
----------
页面路径、`data-testid`、接口 URL、菜单标题在 env_a 与 env_variant 完全一致
（2026-12-09 用 sys_role_menu 对 7 个角色逐一比对：teacher 26 / student 19 / lab_manager 37 /
asset_college_clerk 37 / asset_finance 14 / auditor 31 个 C 菜单，两库相同），
所以这条用例在 Worker 租到的任一 A 环境都成立。

标识
----
`MARK = AI_AUTO_TEST_AREDESIGN_P13M + 6 位`，写进用例描述与证据文件名。
用例只读（`mutates=False`），不产生需要清理的业务行。

用法
----
    # 只建/更新用例并跑 preflight，不建任务（推荐先这样）
    .venv\\Scripts\\python.exe scripts\\seed\\create_worker_cases_p13_menu.py --no-submit
    # 建用例 + 建任务（仍不提交，等 Lead 排 Worker 串行）
    .venv\\Scripts\\python.exe scripts\\seed\\create_worker_cases_p13_menu.py
    # 提交一个已建好的任务并轮询到终态
    .venv\\Scripts\\python.exe scripts\\seed\\create_worker_cases_p13_menu.py --submit-task <ID>
"""

from __future__ import annotations

import argparse
import json
import secrets
import sys
import time
from pathlib import Path

PF_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PF_ROOT / "scripts" / "seed"))

import create_worker_cases_p8 as p8  # noqa: E402  复用 Builder 与平台客户端，不改 p8

EVIDENCE = p8.EVIDENCE
PROJECT_ID = p8.PROJECT_ID
call = p8.call
Builder = p8.Builder

MARK_PREFIX = "AI_AUTO_TEST_AREDESIGN_P13M"
CASE_KEY = "p13_menu"
CASE_NAME = "P13-01 角色菜单与能力一致性回归（Worker 只读）"

# ---------------------------------------------------------------- 页面与元素
PAGES = [
    ("asset.menu", "角色菜单与能力", "/index",
     "P13：按角色核对侧边栏入口 / 页面渲染 / 主列表接口 code=200；admin 深链收口"),
]


def _element(key, name, control, locator, actions, fallbacks=(), page="asset.menu"):
    return {
        "page": page, "key": key, "name": name, "control": control,
        "locator_type": "css", "locator_value": locator,
        "fallbacks": list(fallbacks), "actions": list(actions),
        "constraints": {},
    }


ELEMENTS = [
    # 侧边栏根节点：ASSERT 用 text_content 判「入口在不在」
    _element("p13.sidebar", "侧边栏容器", "text", ".sidebar-container", ["WAIT", "ASSERT"]),
    # 首页 / 工作台
    _element("p13.page.workbench", "工作台根节点", "text",
             '[data-testid="workbench-page"]', ["WAIT", "ASSERT"]),
    # 业务页根节点（每个都是该页最外层 testid，路由没注册就不可能出现）
    _element("p13.page.device", "设备台账根节点", "text",
             '[data-testid="device-page"]', ["WAIT", "ASSERT"]),
    _element("p13.page.loan", "设备借用根节点", "text",
             '[data-testid="loan-page"]', ["WAIT", "ASSERT"]),
    _element("p13.page.resv", "设备预约根节点", "text",
             '[data-testid="resv-page"]', ["WAIT", "ASSERT"]),
    _element("p13.page.usage", "使用记录根节点", "text",
             '[data-testid="usage-page"]', ["WAIT", "ASSERT"]),
    _element("p13.page.technical", "设备技术档案根节点", "text",
             '[data-testid="device-technical-page"]', ["WAIT", "ASSERT"]),
    _element("p13.page.scrap", "设备处置根节点", "text",
             '[data-testid="scrap-page"]', ["WAIT", "ASSERT"]),
    _element("p13.page.reg", "资产建账根节点", "text",
             '[data-testid="reg-page"]', ["WAIT", "ASSERT"]),
    _element("p13.page.inventory", "资产盘点根节点", "text",
             '[data-testid="inventory-page"]', ["WAIT", "ASSERT"]),
    _element("p13.page.accessories", "设备配件清单根节点", "text",
             '[data-testid="asset-accessory-page"]', ["WAIT", "ASSERT"]),
    _element("p13.page.finance", "财务记录根节点", "text",
             '[data-testid="finance-page"]', ["WAIT", "ASSERT"]),
    _element("p13.page.fund", "经费项目根节点", "text",
             '[data-testid="fund-page"]', ["WAIT", "ASSERT"]),
    _element("p13.page.reports", "统计报表根节点", "text",
             '[data-testid="reports-page"]', ["WAIT", "ASSERT"]),
    _element("p13.page.acceptance", "设备验收根节点", "text",
             '[data-testid="device-acceptance-page"]', ["WAIT", "ASSERT"]),
    _element("p13.page.maintenance", "维修工单根节点", "text",
             '[data-testid="maintenance-list"]', ["WAIT", "ASSERT"]),
    _element("p13.page.plan", "保养计划根节点", "text",
             '[data-testid="plan-list"]', ["WAIT", "ASSERT"]),
    _element("p13.page.grant", "业务授权根节点", "text",
             '[data-testid="business-grant-page"]', ["WAIT", "ASSERT"]),
    _element("p13.page.purchase", "购置申请根节点", "text",
             '[data-testid="purchase-page"]', ["WAIT", "ASSERT"]),
    _element("p13.page.approval", "待办审批根节点", "text",
             '[data-testid="approval-page"]', ["WAIT", "ASSERT"]),
    _element("p13.page.safety", "安全检查根节点", "text",
             '[data-testid="safety-page"]', ["WAIT", "ASSERT"]),
    _element("p13.page.calibration", "校准检定根节点", "text",
             '[data-testid="calibration-list"]', ["WAIT", "ASSERT"]),
    # admin 系统菜单：/system/user 没有 data-testid，用表格根节点证明页面确实渲染了
    _element("p13.page.sys_user", "用户管理表格", "text",
             '.app-main .el-table', ["WAIT", "ASSERT"]),
    # 错误横幅（P6/P8/P11 各页统一命名），WAIT kind=hidden 表示「没有报错」
    _element("p13.err.device", "设备台账错误横幅", "text",
             '[data-testid="device-error"]', ["WAIT"]),
    _element("p13.err.loan", "设备借用错误横幅", "text",
             '[data-testid="loan-error"]', ["WAIT"]),
    _element("p13.err.resv", "设备预约错误横幅", "text",
             '[data-testid="resv-error"]', ["WAIT"]),
    _element("p13.err.usage", "使用记录错误横幅", "text",
             '[data-testid="usage-error"]', ["WAIT"]),
    _element("p13.err.technical", "技术档案错误横幅", "text",
             '[data-testid="device-technical-error"]', ["WAIT"]),
    _element("p13.err.scrap", "设备处置错误横幅", "text",
             '[data-testid="scrap-error"]', ["WAIT"]),
    _element("p13.err.reg", "资产建账错误横幅", "text",
             '[data-testid="reg-error"]', ["WAIT"]),
    _element("p13.err.inventory", "资产盘点错误横幅", "text",
             '[data-testid="inventory-error"]', ["WAIT"]),
    _element("p13.err.accessories", "配件清单错误横幅", "text",
             '[data-testid="asset-accessory-error"]', ["WAIT"]),
    _element("p13.err.finance", "财务记录错误横幅", "text",
             '[data-testid="finance-error"]', ["WAIT"]),
    _element("p13.err.reports", "统计报表错误横幅", "text",
             '[data-testid="reports-error"]', ["WAIT"]),
    _element("p13.err.acceptance", "设备验收错误横幅", "text",
             '[data-testid="device-acceptance-error"]', ["WAIT"]),
    _element("p13.err.maintenance", "维修工单错误横幅", "text",
             '[data-testid="maintenance-list-error"]', ["WAIT"]),
    _element("p13.err.plan", "保养计划错误横幅", "text",
             '[data-testid="plan-error"]', ["WAIT"]),
    _element("p13.err.safety", "安全检查错误横幅", "text",
             '[data-testid="safety-page-error"]', ["WAIT"]),
    _element("p13.err.calibration", "校准检定错误横幅", "text",
             '[data-testid="calibration-error"]', ["WAIT"]),
]

# ---------------------------------------------------------------- 角色 → 页面
# 每项：(页面元素 key, 路由, 错误元素 key 或 None, 主列表接口, 侧边栏应出现的菜单标题)
#
# 选取依据（2026-12-09 19:12 后端重建后的 env_variant 实测，见
# `.local/aredesign/evidence/role-menu/20261209-post/role-menu-matrix.md`）：
#   * 该角色在 sys_role_menu 里**真实持有**该 C 菜单；
#   * 该角色 `/asset/context.capabilities` 覆盖该菜单所需 action；
#   * 侧边栏确实渲染了它、页面 testid 出现、主接口 200、逐页导航无 4xx/5xx。
#
# 19:1x 修复后补进来的（修复前「持有 + 接口 200 + 被收口藏掉」的 7 个菜单）：
#   3109 lab_manager / 3110 teacher+clerk+appr+lab_manager / 3111 teacher+finance /
#   2700+2800 asset_mgr / 2900 schappr。
# **仍未收录**：technician 的 3000「资产盘点」——19:12 复测该页打开时
#   `/dev-api/asset/lab/list` 返回 403（technician 无 LAB_READ / 未持 2301 菜单），
#   页面上弹「系统接口403异常」。属 D2 同类缺陷（页面调了受菜单权限保护的共用接口），
#   先不写进用例，避免把「已知红」固化成断言。修好后在 technician 段补一行即可。
ROLE_PLAN: dict[str, list[tuple[str, str, str | None, str, str]]] = {
    "admin": [
        # admin 没有 A 业务角色：业务菜单按设计收口，这里只钉「系统菜单还在、深链还挡」
        ("p13.page.grant", "/business-grant", None, "/asset/business-grant/list",
         "业务授权"),
        ("p13.page.sys_user", "/system/user", None, "/system/user/list", "系统管理"),
    ],
    "teacher01": [
        ("p13.page.workbench", "/index", None, "/asset/workbench", "首页"),
        ("p13.page.device", "/asset/device", "p13.err.device", "/asset/device/list", "设备台账"),
        ("p13.page.loan", "/asset/loan", "p13.err.loan", "/asset/loans", "设备借用"),
        ("p13.page.technical", "/asset/technical", "p13.err.technical",
         "/asset/device/options", "设备技术档案"),
        ("p13.page.scrap", "/asset/scrap", "p13.err.scrap", "/asset/scrap/list", "设备处置"),
        ("p13.page.usage", "/asset/usage", "p13.err.usage", "/asset/usages", "使用记录"),
        # 19:1x 修复后新增可见（修复前被能力表收口藏掉，接口一直 200）
        # 注意 teacher **不持有** 3111 待办审批（sys_role_menu 没有该行，teacher 是申请人不是审批人），
        # 所以这里只补 3110；3111 加在 finance / lab_manager 段。
        ("p13.page.fund", "/asset/fund", None, "/asset/fund/projects/list", "经费项目"),
    ],
    "student01": [
        ("p13.page.workbench", "/index", None, "/asset/workbench", "首页"),
        ("p13.page.loan", "/asset/loan", "p13.err.loan", "/asset/loans", "设备借用"),
        ("p13.page.resv", "/asset/reservations", "p13.err.resv", "/asset/reservations",
         "设备预约"),
        ("p13.page.usage", "/asset/usage", "p13.err.usage", "/asset/usages", "使用记录"),
    ],
    "clerk101": [
        ("p13.page.device", "/asset/device", "p13.err.device", "/asset/device/list", "设备台账"),
        ("p13.page.reg", "/asset/registration", "p13.err.reg", "/asset/registrations", "资产建账"),
        ("p13.page.inventory", "/asset/inventory", "p13.err.inventory",
         "/asset/inventory/tasks", "资产盘点"),
        ("p13.page.accessories", "/asset/accessories", "p13.err.accessories",
         "/asset/device/options", "设备配件清单"),
        ("p13.page.reports", "/asset/reports", "p13.err.reports", "/asset/reports/summary",
         "统计报表"),
        ("p13.page.fund", "/asset/fund", None, "/asset/fund/projects/list", "经费项目"),
    ],
    "finance": [
        ("p13.page.finance", "/asset/finance-record", "p13.err.finance",
         "/asset/finance-records", "财务记录"),
        ("p13.page.fund", "/asset/fund", None, "/asset/fund/projects/list", "经费项目"),
        ("p13.page.reports", "/asset/reports", "p13.err.reports", "/asset/reports/summary",
         "统计报表"),
        # 财务是「财务额度核验」节点的真实办理人：入口必须常在（FUND_VERIFY）
        ("p13.page.approval", "/asset/approval", None, "/asset/approval/tasks", "待办审批"),
    ],
    "appr101": [
        # 学院审批负责人：19:1x 起 经费项目 可见（修复前被 FUND_READ 缺口藏掉）
        ("p13.page.fund", "/asset/fund", None, "/asset/fund/projects/list", "经费项目"),
        ("p13.page.device", "/asset/device", "p13.err.device", "/asset/device/list", "设备台账"),
        ("p13.page.reports", "/asset/reports", "p13.err.reports", "/asset/reports/summary",
         "统计报表"),
    ],
    "schappr": [
        # 校级审批负责人：19:1x 起 安全检查 可见（SAFETY_READ）
        ("p13.page.safety", "/asset/safety", "p13.err.safety", "/asset/safety/items",
         "安全检查"),
        ("p13.page.device", "/asset/device", "p13.err.device", "/asset/device/list", "设备台账"),
        ("p13.page.reports", "/asset/reports", "p13.err.reports", "/asset/reports/summary",
         "统计报表"),
    ],
    "asset_mgr": [
        # 设备管理员（同时持校级经办/审批）：19:1x 起 保养计划 / 校准检定 可见
        ("p13.page.plan", "/maintenance/plan", "p13.err.plan",
         "/asset/maintenance-plans/list", "保养计划"),
        ("p13.page.calibration", "/maintenance/calibration", "p13.err.calibration",
         "/asset/calibrations/list", "校准检定"),
        ("p13.page.device", "/asset/device", "p13.err.device", "/asset/device/list", "设备台账"),
        ("p13.page.reports", "/asset/reports", "p13.err.reports", "/asset/reports/summary",
         "统计报表"),
    ],
    "auditor01": [
        ("p13.page.device", "/asset/device", "p13.err.device", "/asset/device/list", "设备台账"),
        ("p13.page.technical", "/asset/technical", "p13.err.technical",
         "/asset/device/options", "设备技术档案"),
        ("p13.page.reports", "/asset/reports", "p13.err.reports", "/asset/reports/summary",
         "统计报表"),
    ],
    "lab_manager01": [
        ("p13.page.loan", "/asset/loan", "p13.err.loan", "/asset/loans", "设备借用"),
        ("p13.page.acceptance", "/asset/acceptance", "p13.err.acceptance",
         "/asset/device-acceptances", "设备验收"),
        ("p13.page.maintenance", "/maintenance/order", "p13.err.maintenance",
         "/asset/maintenance/orders", "维修工单"),
        ("p13.page.plan", "/maintenance/plan", "p13.err.plan",
         "/asset/maintenance-plans/list", "保养计划"),
        ("p13.page.inventory", "/asset/inventory", "p13.err.inventory",
         "/asset/inventory/tasks", "资产盘点"),
        # 19:1x 起 购置申请 / 经费项目 可见（lab_manager 补 PURCHASE_* / FUND_READ）；
        # 3111 待办审批是「实验室必要性」节点的真实入口（lab_manager 一直持有且可见）
        ("p13.page.purchase", "/asset/purchase", None, "/asset/purchases/list", "购置申请"),
        ("p13.page.fund", "/asset/fund", None, "/asset/fund/projects/list", "经费项目"),
        ("p13.page.approval", "/asset/approval", None, "/asset/approval/tasks", "待办审批"),
    ],
}

# admin 深链收口：这些路径必须被守卫挡回首页
ADMIN_DEEP_LINKS = ["/asset/device", "/asset/loans", "/asset/reports"]


# ---------------------------------------------------------------- 资产登记
def ensure_pages() -> dict[str, int]:
    pages = {p["page_key"]: p["id"] for p in
             (call("GET", f"/projects/{PROJECT_ID}/pages?page_size=100").get("items") or [])}
    for key, name, path, purpose in PAGES:
        if key in pages:
            continue
        created = call("POST", f"/projects/{PROJECT_ID}/pages",
                       json={"page_key": key, "name": name, "path": path,
                             "purpose": purpose, "enabled": True})
        pages[key] = int(created["id"])
    return pages


def ensure_elements(pages: dict[str, int]) -> dict[str, int]:
    """建元素；已存在但定位/允许操作与脚本不一致时就地 PATCH（自愈）。"""
    out: dict[str, int] = {}
    for spec in ELEMENTS:
        page_id = pages[spec["page"]]
        existing = call("GET", f"/pages/{page_id}/elements?page_size=100").get("items") or []
        found = next((e for e in existing if e.get("element_key") == spec["key"]), None)
        locators = [{"priority": index, "kind": "css", "value": value}
                    for index, value in enumerate(spec["fallbacks"], start=2)]
        payload = {
            "element_key": spec["key"], "name": spec["name"],
            "purpose": "P13 角色菜单与能力一致性：入口/页面/接口三重断言",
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
                "control_type": found.get("control_type"),
            }
            wanted = {
                "locator_value": payload["locator_value"],
                "locator_type": payload["locator_type"],
                "allowed_actions": payload["allowed_actions"],
                "control_type": payload["control_type"],
            }
            if current != wanted:
                call("PATCH", f"/elements/{found['id']}", json=payload)
            out[spec["key"]] = int(found["id"])
            continue
        created = call("POST", f"/pages/{page_id}/elements", json=payload)
        out[spec["key"]] = int(created["id"])
    return out


def case_description(mark: str) -> str:
    roles = "、".join(ROLE_PLAN)
    return (
        "只读回归（mutates=False，不写业务数据）：" + str(len(ROLE_PLAN)) + " 个代表角色 " + roles +
        " 各自登录后，断言 ①侧边栏仍渲染其持有的 A 业务菜单（.sidebar-container 文本含菜单名）；"
        "②逐页打开关键页（工作台/设备台账/借用/技术档案/处置/使用记录/建账/盘点/配件/财务/经费/"
        "报表/验收/维修/保养/采购/审批/安全），页面根 data-testid 出现且错误横幅不存在；"
        "③各页主列表接口 code=200（系统管理页只断言 HTTP 200：/system/user/list 的响应体带 BOM/非净 JSON，"
        "与本用例目标无关）；④admin 深链 /asset/device、/asset/loans、/asset/reports "
        "仍被收口回首页工作台，同时 /business-grant 与系统管理可用。"
        "用途：任何人改动能力表/菜单表/前端过滤表导致合法入口消失或入口点开 403，这条用例变红。"
        "标识 " + mark + "。"
    )


# 这些接口只断言 HTTP 200、不解析响应体。原因（2026-12-09 实测，`engine._body_of` 把 body
# 截断在 4000 字符，超了就 `RESPONSE_NOT_JSON`）：
#   * /system/user/list        RuoYi 自带页面，与 A 业务目标无关（105 个用户时必超）；
#   * /asset/registrations     建账单行很胖，pageSize=1 仍有 6.4KB；
#   * /asset/finance-records   同上，4.3KB；
#   * /asset/device/options    不分页，按范围返回全量设备（实测 3995，随范围增长）；
#   * /asset/reports/summary   聚合体随范围增长（实测 2.8KB）。
# 其余列表接口一律带 pageSize=1（单行 ≤2.6KB），因此仍断言 body.code=200。
HTTP_ONLY_APIS = {
    "/system/user/list",
    "/asset/registrations",
    "/asset/finance-records",
    "/asset/device/options",
    "/asset/reports/summary",
}


def build_case(mark: str, elements: dict[str, int]) -> Builder:
    b = Builder(mark, elements, db_session="teacher01")
    for alias, items in ROLE_PLAN.items():
        sec = f"P13 {alias}"
        b.login(sec, alias)
        b.scope_main(sec, alias)
        b.open(sec, alias, "/index")
        b.wait(sec, alias, "p13.page.workbench")
        for index, (page_key, path, err_key, api, menu_title) in enumerate(items, start=1):
            # 首页已经在 /index，不必再开一次；其余页每次先回 SCOPE main（链是全局的）
            if path != "/index":
                b.scope_main(sec, alias)
                b.open(sec, alias, path)
            b.wait(sec, alias, page_key)
            if err_key:
                b.wait(sec, alias, err_key, kind="hidden")
            # 侧边栏在所有页都在，且 text_content 含折叠子菜单标题（2026-12-09 实测 4 个页面一致），
            # 所以不需要为了断言再回首页。
            b.assert_text(sec, alias, "p13.sidebar", menu_title)
            # 平台的 var 名必须是 ^[A-Z][A-Z0-9_]{1,31}$（连字符/小写会被 schema 拒）
            var = f"P13_{alias.upper()}_{index}"
            # pageSize=1：把响应体压到 4000 字符以下（引擎 _body_of 截断 4000，超了报 RESPONSE_NOT_JSON）
            b.req(alias, sec, "GET",
                  "/dev-api" + api + f"?pageNum=1&pageSize=1&_p13probe={alias}-{index}", None,
                  var)
            if api in HTTP_ONLY_APIS:
                # 只断言 HTTP 200：不解析 body
                b.add(b.step(alias, sec, "ASSERT_RESPONSE",
                             {"url_contains": f"_p13probe={alias}-{index}",
                              "method": "GET", "status": 200, "within_ms": 8000}))
            else:
                b.expect_path(alias, sec, f"_p13probe={alias}-{index}", "code", "200", "GET",
                              status=200)

    # admin 深链收口：被隐藏的业务路径必须回到 /index 的工作台
    sec = "P13 admin 深链"
    b.login(sec, "admin")
    for index, path in enumerate(ADMIN_DEEP_LINKS, start=1):
        b.scope_main(sec, "admin")
        b.open(sec, "admin", path)
        b.wait(sec, "admin", "p13.page.workbench")
        b.assert_text(sec, "admin", "p13.sidebar", "业务授权")
    return b


# 本项目**已声明**的能力（`.local` 里 `/projects/17/profile` 的 capabilities）。平台的
# `missing_capabilities` 会把「requires 里有、项目没声明」的用例整条 SKIP，所以只能写已声明的键；
# 这里只列本用例真正依赖的 5 个模块（借用/维修/盘点/档案/报表），不写满 10 个。
CASE_REQUIRES = ["module.archive", "module.calibration", "module.inventory",
                 "module.loan", "module.maintenance", "module.reports", "module.safety"]


def ensure_case(mark: str) -> int:
    items = call("GET", f"/test-cases?project_id={PROJECT_ID}&page_size=100").get("items") or []
    found = next((item for item in items if item["name"] == CASE_NAME), None)
    body = {"project_id": PROJECT_ID, "name": CASE_NAME,
            "description": case_description(mark),
            "requires": CASE_REQUIRES, "mutates": False, "enabled": True}
    if found:
        call("PATCH", f"/test-cases/{found['id']}", json=body)
        return int(found["id"])
    created = call("POST", "/test-cases", json=body)
    return int(created["id"])


def create_task(case_id: int) -> int:
    idem = "p13-menu-" + str(int(time.time()))
    task = call("POST", "/tasks",
                json={"project_id": PROJECT_ID, "case_ids": [case_id], "repeat": 1},
                headers={"Idempotency-Key": idem})
    return int(task["id"])


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--mark", default=None,
                        help="复用上一轮 MARK（默认 AI_AUTO_TEST_AREDESIGN_P13M + 6 位随机）")
    parser.add_argument("--no-submit", action="store_true",
                        help="只建/更新用例并跑 preflight，不建任务")
    parser.add_argument("--submit-task", type=int, default=None, help="提交一个已建好的任务")
    parser.add_argument("--submit-now", action="store_true",
                        help="建完任务立刻提交（不抢环境，直接进 Worker 队列）")
    parser.add_argument("--wait", action="store_true", help="提交后前台轮询到终态")
    parser.add_argument("--timeout", type=int, default=1800)
    args = parser.parse_args()

    if args.submit_task:
        # 不调 ensure_env_free：队列里可能已有别的任务租着环境，直接排队由 Worker 串行
        p8.do_submit(args.submit_task)
        print("submitted", args.submit_task)
        p8.poll_task(args.submit_task, args.timeout)
        results = p8.results_from_db(args.submit_task)
        print(json.dumps(p8.slim_results(results), ensure_ascii=False, indent=2)[:4000])
        return

    mark = args.mark or (MARK_PREFIX + f"{secrets.randbelow(10 ** 6):06d}")
    aliases = sorted(ROLE_PLAN)
    creds = p8.resolve_credentials(aliases)
    ensured = p8.ensure_identities(creds)
    pages = ensure_pages()
    elements = ensure_elements(pages)
    print("pages", len(pages), "elements", len(elements), "identities", len(ensured))

    case_id = ensure_case(mark)
    builder = build_case(mark, elements)
    p8.put_steps(case_id, builder.steps)
    pre = p8.preflight(case_id)
    print(f"case {CASE_KEY} id={case_id} steps={len(builder.steps)} ui={pre['uiSteps']} "
          f"keywords={json.dumps(pre['keywordCounts'], ensure_ascii=False)}")
    print("sections", json.dumps(pre["sections"], ensure_ascii=False))
    print("sessions", len(pre["sessions"]), pre["sessions"])
    print("mark", mark)
    print("preflight", json.dumps({k: v for k, v in pre.items() if k != "sessions"},
                                  ensure_ascii=False))

    EVIDENCE.mkdir(parents=True, exist_ok=True)
    out = EVIDENCE / f"p13-menu-case{case_id}-preflight.json"
    out.write_text(json.dumps({"mark": mark, "caseId": case_id, "steps": len(builder.steps),
                               "preflight": pre, "roles": sorted(ROLE_PLAN),
                               "elements": len(elements)}, ensure_ascii=False, indent=2),
                   encoding="utf-8")
    print("preflight-evidence", str(out))
    if args.no_submit:
        return

    task_id = create_task(case_id)
    print("task", task_id, "case_ids", [case_id], "(已建)")
    if not args.submit_now:
        print("submit-with: --submit-task", task_id, "（当前未提交；冻结发生在 submit）")
        return
    p8.do_submit(task_id)
    print("submitted task", task_id, "-> 进 Worker 队列")
    if args.wait:
        p8.poll_task(task_id, args.timeout)


if __name__ == "__main__":
    main()
