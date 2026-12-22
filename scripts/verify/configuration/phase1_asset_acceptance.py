"""Configure Phase 1 RuoYi asset acceptance UI assets for platform project 17.

The default mode is a local, side-effect-free catalog preview. ``--apply`` writes
only GP-WebAutoTest project/page/element/state/case configuration through its API;
it never calls RuoYi, creates a task, starts a service, or writes a RuoYi database.
The new API/page actions are deliberately catalogued as not verified until the
Phase 1 backend and frontend endpoints are available.
"""

from __future__ import annotations

import argparse
import json
from dataclasses import dataclass
from typing import Any

from scripts.mvp2_client import Client
from scripts.verify_ruoyi_demo import Plan

PROJECT_ID = 17
PROJECT_NAME = "高校实验室资产与维修平台 · 全业务UI测试"
NOT_VERIFIED = "未验证：第一阶段新后端接口/页面尚未落地；本资产仅建立配置目录，不提交任务。"


@dataclass(frozen=True)
class PageSpec:
    name: str
    path: str
    state_code: str
    root_hook: str


@dataclass(frozen=True)
class ElementSpec:
    page: str
    name: str
    selector: str
    control: str = "text"
    sensitive: bool = False


PAGE_SPECS = (
    PageSpec("设备验收", "/asset/acceptance", "PHASE1_DEVICE_ACCEPTANCE_READY", "device-acceptance-page"),
    PageSpec("领取交接", "/asset/handover", "PHASE1_HANDOVER_READY", "loan-handover-page"),
    PageSpec("归还验收", "/asset/return-inspection", "PHASE1_RETURN_INSPECTION_READY", "loan-return-inspection-page"),
    PageSpec("异常归还", "/asset/loan/return-exception", "PHASE1_RETURN_EXCEPTION_READY", "phase1-return-exception-page"),
    PageSpec("维修工单", "/maintenance/order", "PHASE1_MAINTENANCE_READY", "maintenance-page"),
)


def _hook(name: str) -> str:
    return f'[data-testid="{name}"]'


def _row(table: str) -> str:
    return f'{_hook(table)} tbody tr:only-child '


def element_specs() -> tuple[ElementSpec, ...]:
    """Return the page/element/assertion directory for Phase 1."""

    acceptance = _row("device-acceptance-table")
    handover = _row("loan-handover-table")
    inspection = _row("loan-return-inspection-table")
    exception = _row("phase1-return-exception-table")
    maintenance = _row("maintenance-table")
    return (
        # Device acceptance: list, form, result and explicit outcome controls.
        ElementSpec("设备验收", "设备验收页面", _hook("device-acceptance-page")),
        ElementSpec("设备验收", "验收单号筛选", f'{_hook("device-acceptance-filter-code")} input', "input"),
        ElementSpec("设备验收", "验收查询", _hook("device-acceptance-search"), "button"),
        ElementSpec("设备验收", "验收列表", _hook("device-acceptance-table")),
        ElementSpec("设备验收", "精确验收行", acceptance),
        ElementSpec("设备验收", "验收单号", f'{acceptance}{_hook("device-acceptance-code")}'),
        ElementSpec("设备验收", "验收状态", f'{acceptance}{_hook("device-acceptance-status")}'),
        ElementSpec("设备验收", "打开验收详情", f'{acceptance}{_hook("device-acceptance-open")} ', "button"),
        ElementSpec("设备验收", "验收详情", _hook("device-acceptance-detail")),
        ElementSpec("设备验收", "验收设备编号", _hook("device-acceptance-device-code")),
        ElementSpec("设备验收", "验收结论", _hook("device-acceptance-result")),
        ElementSpec("设备验收", "验收问题说明", _hook("device-acceptance-issue")),
        ElementSpec("设备验收", "通过验收", _hook("device-acceptance-pass"), "button"),
        ElementSpec("设备验收", "验收不通过", _hook("device-acceptance-fail"), "button"),
        # Handover: approval is distinct from physical delivery.
        ElementSpec("领取交接", "领取交接页面", _hook("loan-handover-page")),
        ElementSpec("领取交接", "借用单号筛选", f'{_hook("loan-handover-loan-filter")} input', "input"),
        ElementSpec("领取交接", "领取交接查询", _hook("loan-handover-search"), "button"),
        ElementSpec("领取交接", "待领取列表", _hook("loan-handover-table")),
        ElementSpec("领取交接", "精确领取行", handover),
        ElementSpec("领取交接", "领取借用单号", f'{handover}{_hook("loan-handover-loan-code")}'),
        ElementSpec("领取交接", "领取状态", f'{handover}{_hook("loan-handover-status")}'),
        ElementSpec("领取交接", "设备编号", f'{handover}{_hook("loan-handover-asset-code")}'),
        ElementSpec("领取交接", "打开领取表单", f'{handover}{_hook("loan-handover-open")} ', "button"),
        ElementSpec("领取交接", "领取人", _hook("loan-handover-recipient"), "element_select"),
        ElementSpec("领取交接", "附件交接说明", f'{_hook("loan-handover-accessory")} textarea', "input"),
        ElementSpec("领取交接", "交付时状态", f'{_hook("loan-handover-condition")} textarea', "input"),
        ElementSpec("领取交接", "提交领取交接", _hook("loan-handover-submit"), "button"),
        ElementSpec("领取交接", "领取交接结果", _hook("loan-handover-result")),
        # Return inspection: registration and inspection are two separate facts.
        ElementSpec("归还验收", "归还验收页面", _hook("loan-return-inspection-page")),
        ElementSpec("归还验收", "归还借用单筛选", f'{_hook("loan-return-inspection-loan-filter")} input', "input"),
        ElementSpec("归还验收", "归还验收查询", _hook("loan-return-inspection-search"), "button"),
        ElementSpec("归还验收", "归还待验收列表", _hook("loan-return-inspection-table")),
        ElementSpec("归还验收", "精确归还行", inspection),
        ElementSpec("归还验收", "归还单号", f'{inspection}{_hook("loan-return-inspection-loan-code")}'),
        ElementSpec("归还验收", "归还状态", f'{inspection}{_hook("loan-return-inspection-status")}'),
        ElementSpec("归还验收", "登记归还", f'{inspection}{_hook("phase1-return-register")} ', "button"),
        ElementSpec("归还验收", "实际收到时间", f'{_hook("phase1-returned-at")} input', "input"),
        ElementSpec("归还验收", "附件验收结果", _hook("phase1-accessory-status"), "element_select"),
        ElementSpec("归还验收", "归还外观功能检查", f'{_hook("phase1-return-condition")} textarea', "input"),
        ElementSpec("归还验收", "通过归还验收", _hook("loan-return-inspection-pass"), "button"),
        ElementSpec("归还验收", "标记归还异常", _hook("loan-return-inspection-issue"), "button"),
        ElementSpec("归还验收", "归还验收结果", _hook("loan-return-inspection-result")),
        # Exception return: issue must retain the repair follow-up relation.
        ElementSpec("异常归还", "异常归还页面", _hook("phase1-return-exception-page")),
        ElementSpec("异常归还", "异常归还查询", _hook("phase1-return-exception-search"), "button"),
        ElementSpec("异常归还", "异常归还列表", _hook("phase1-return-exception-table")),
        ElementSpec("异常归还", "精确异常归还行", exception),
        ElementSpec("异常归还", "异常归还状态", f'{exception}{_hook("phase1-return-exception-status")}'),
        ElementSpec("异常归还", "异常说明", f'{exception}{_hook("phase1-return-exception-description")}'),
        ElementSpec("异常归还", "关联维修工单", f'{exception}{_hook("phase1-return-exception-maintenance")} ', "button"),
        ElementSpec("异常归还", "维修工单号", _hook("phase1-return-exception-order-code")),
        ElementSpec("异常归还", "维修关联结果", _hook("phase1-return-exception-follow-up")),
        # Maintenance closure: PENDING -> PROCESSING -> ACCEPTANCE -> COMPLETED.
        ElementSpec("维修工单", "维修闭环页面", _hook("maintenance-page")),
        ElementSpec("维修工单", "维修资产编号筛选", f'{_hook("maintenance-filter-asset-code")} input', "input"),
        ElementSpec("维修工单", "维修闭环查询", _hook("maintenance-search"), "button"),
        ElementSpec("维修工单", "维修闭环列表", _hook("maintenance-table")),
        ElementSpec("维修工单", "精确维修工单行", maintenance),
        ElementSpec("维修工单", "维修工单号", f'{maintenance}{_hook("maintenance-order-code")}'),
        ElementSpec("维修工单", "维修状态", f'{maintenance}{_hook("maintenance-status")}'),
        ElementSpec("维修工单", "开始处理", f'{maintenance}{_hook("maintenance-start")} ', "button"),
        ElementSpec("维修工单", "提交维修验收", f'{maintenance}{_hook("maintenance-submit-acceptance")} ', "button"),
        ElementSpec("维修工单", "退回复修", f'{maintenance}{_hook("maintenance-return")} ', "button"),
        ElementSpec("维修工单", "完成维修", f'{maintenance}{_hook("maintenance-complete")} ', "button"),
        ElementSpec("维修工单", "处理结果", f'{_hook("maintenance-action-result")} textarea', "input"),
        ElementSpec("维修工单", "处理说明", f'{_hook("maintenance-action-remark")} textarea', "input"),
        ElementSpec("维修工单", "维修验收说明", f'{_hook("maintenance-action-acceptance-remark")} textarea', "input"),
        ElementSpec("维修工单", "维修费用", f'{_hook("maintenance-action-cost")} input', "input"),
        ElementSpec("维修工单", "维修动作提交", _hook("maintenance-action-submit"), "button"),
        ElementSpec("维修工单", "维修时间线", _hook("maintenance-timeline")),
        ElementSpec("维修工单", "维修闭环结果", _hook("maintenance-detail-status")),
        ElementSpec("维修工单", "设备恢复可用", _hook("phase1-maintenance-device-status")),
    )


CASE_SPECS: tuple[dict[str, Any], ...] = (
    {
        "name": "第一阶段·设备验收页面与结论",
        "description": f"设备到货、验收详情、通过/不通过结论及问题字段目录。{NOT_VERIFIED}",
        "page": "设备验收",
        "filter": "device-acceptance-filter-code",
        "search": "device-acceptance-search",
        "table": "device-acceptance-table",
        "status": "device-acceptance-status",
        "expected": "PENDING",
    },
    {
        "name": "第一阶段·借用领取交接",
        "description": f"批准后的实际领取人、附件和交付状态目录；批准不等于领取。{NOT_VERIFIED}",
        "page": "领取交接",
        "filter": "loan-handover-loan-filter",
        "search": "loan-handover-search",
        "table": "loan-handover-table",
        "status": "loan-handover-status",
        "expected": "APPROVED",
    },
    {
        "name": "第一阶段·归还登记与归还验收",
        "description": f"归还登记、附件/外观检查、通过或异常验收目录；不把登记直接当作归还完成。{NOT_VERIFIED}",
        "page": "归还验收",
        "filter": "loan-return-inspection-loan-filter",
        "search": "loan-return-inspection-search",
        "table": "loan-return-inspection-table",
        "status": "loan-return-inspection-status",
        "expected": "RETURN_PENDING",
    },
    {
        "name": "第一阶段·异常归还与维修关联",
        "description": f"缺件/损坏异常、异常说明和维修工单关联目录。{NOT_VERIFIED}",
        "page": "异常归还",
        "filter": None,
        "search": "phase1-return-exception-search",
        "table": "phase1-return-exception-table",
        "status": "phase1-return-exception-status",
        "expected": "RETURN_EXCEPTION",
    },
    {
        "name": "第一阶段·维修处理验收闭环",
        "description": f"维修处理、验收退回、再次验收、完成及设备恢复可用目录。{NOT_VERIFIED}",
        "page": "维修工单",
        "filter": "maintenance-filter-asset-code",
        "search": "maintenance-search",
        "table": "maintenance-table",
        "status": "maintenance-status",
        "expected": "PENDING",
    },
)


def _page_map() -> dict[str, PageSpec]:
    return {item.name: item for item in PAGE_SPECS}


def catalog() -> dict[str, Any]:
    """Build a serializable catalog without reading a service or writing data."""

    pages = [
        {
            "name": item.name,
            "path": item.path,
            "state_code": item.state_code,
            "root_hook": item.root_hook,
            "verification": "NOT_VERIFIED_BACKEND_PENDING",
        }
        for item in PAGE_SPECS
    ]
    elements = [
        {
            "page": item.page,
            "name": item.name,
            "locator_type": "css",
            "locator_value": item.selector,
            "control_type": item.control,
            "sensitive": item.sensitive,
            "verification": "NOT_VERIFIED_BACKEND_PENDING",
        }
        for item in element_specs()
    ]
    cases = [
        {
            "name": item["name"],
            "description": item["description"],
            "page": item["page"],
            "assertion_status": item["expected"],
            "verification": "NOT_VERIFIED_BACKEND_PENDING",
        }
        for item in CASE_SPECS
    ]
    return {
        "project_id": PROJECT_ID,
        "project_name": PROJECT_NAME,
        "phase": "PHASE1_CORE_DESIGN",
        "task_submission": "NOT_PERFORMED",
        "ruoyi_database_write": "NOT_PERFORMED",
        "service_start": "NOT_PERFORMED",
        "pages": pages,
        "elements": elements,
        "cases": cases,
    }


def _build_case(plan: Plan, spec: dict[str, Any]) -> None:
    page = spec["page"]
    page_spec = _page_map()[page]
    plan.page(page, page_spec.path)
    state = plan.state(page, page_spec.state_code, page_spec.path)
    root = plan.element(page, page_spec.root_hook, _hook(page_spec.root_hook))
    plan.step("OPEN", path=page_spec.path)
    plan.step("WAIT", root, kind="visible", expected_state=state)
    if spec["filter"]:
        filter_el = plan.element(page, spec["filter"], f'{_hook(spec["filter"])} input', "input")
        plan.step("INPUT", filter_el, value="${CASE_RUN_ID}", expected_state=state)
    plan.step("CLICK", plan.element(page, spec["search"], _hook(spec["search"]), "button"))
    table = plan.element(page, spec["table"], _hook(spec["table"]))
    plan.step("ASSERT", table, kind="text_contains", expected=spec["expected"])
    row = plan.element(page, f'{spec["table"]} 精确行', _row(spec["table"]))
    plan.step("ASSERT", row, kind="text_contains", expected=spec["expected"])
    status = plan.element(page, spec["status"], f'{_row(spec["table"])}{_hook(spec["status"])}')
    plan.step("ASSERT", status, kind="text_equals", expected=spec["expected"])


def _configure_case(api: Client, project: int, spec: dict[str, Any]) -> dict[str, Any]:
    plan = Plan(api, project)
    _build_case(plan, spec)
    rows = api.call("GET", f"/test-cases?project_id={project}&page=1&page_size=100")["items"]
    hit = next((row for row in rows if row["name"] == spec["name"]), None)
    if hit:
        case_id = hit["id"]
    else:
        case_id = api.call(
            "POST",
            "/test-cases",
            {
                "project_id": project,
                "name": spec["name"],
                "description": spec["description"],
                "enabled": True,
            },
        )["id"]
    api.call("PUT", f"/test-cases/{case_id}/steps", {"steps": plan.steps})
    return {"name": spec["name"], "case_id": case_id, "steps": len(plan.steps)}


def apply_configuration(project: int = PROJECT_ID) -> dict[str, Any]:
    """Write only platform assets; never submit a task or call RuoYi."""

    api = Client("admin")
    projects = api.all("/projects")
    match = next((row for row in projects if row["id"] == project), None)
    if match is None:
        raise RuntimeError(f"GP-WebAutoTest project {project} was not found")
    if match["name"] != PROJECT_NAME:
        raise RuntimeError(f"Project {project} is {match['name']!r}, expected {PROJECT_NAME!r}")

    configured: list[dict[str, Any]] = []
    for spec in CASE_SPECS:
        configured.append(_configure_case(api, project, spec))
    result = catalog()
    result["cases"] = configured
    result["applied"] = True
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", help="write assets to GP-WebAutoTest project 17")
    parser.add_argument("--project-id", type=int, default=PROJECT_ID)
    parser.add_argument("--output", type=str, help="write the catalog JSON to this path")
    args = parser.parse_args()
    result = apply_configuration(args.project_id) if args.apply else catalog()
    rendered = json.dumps(result, ensure_ascii=False, indent=2) + "\n"
    if args.output:
        with open(args.output, "w", encoding="utf-8") as stream:
            stream.write(rendered)
    print(rendered, end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
