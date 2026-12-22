"""Configure Phase 2 batch 1 RuoYi UI assets for platform project 17.

The default mode is a local, side-effect-free catalog preview. ``--apply`` writes
only GP-WebAutoTest project/page/element/state/case configuration through its API;
it never calls RuoYi, creates a task, starts a service, or writes a RuoYi database.

Page paths are the real RuoYi dynamic routes resolved from
``sql/domain/008_phase2_batch1.sql`` (parent menu ``asset`` + child ``path``) and the
``data-testid`` selectors are the hooks rendered by the phase 2 Vue components. The
catalog is therefore statically aligned with the implemented backend and frontend,
but no task has been executed against it: every asset stays
``STATIC_ALIGNED_RUNTIME_PENDING`` until a real Worker run proves the selectors,
status values and time window on the unified RuoYi instance.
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
VERIFICATION = "STATIC_ALIGNED_RUNTIME_PENDING"
NOT_VERIFIED = (
    "未真实运行验证：第二阶段第一批后端接口与页面已写入并完成静态对齐，"
    "本资产只登记路由、选择器和用例步骤，未提交任务、未启动服务、未写被测库。"
)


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
    PageSpec("可用设备查询", "/asset/available-assets", "PHASE2_AVAILABLE_ASSETS_READY", "phase2-available-assets-page"),
    PageSpec("设备预约", "/asset/reservations", "PHASE2_RESERVATIONS_READY", "phase2-reservations-page"),
    PageSpec("预约详情", "/asset/reservations/detail", "PHASE2_RESERVATION_DETAIL_READY", "phase2-reservation-detail-page"),
    PageSpec("预约审批", "/asset/reservations/review", "PHASE2_RESERVATION_REVIEW_READY", "phase2-reservation-review-page"),
    PageSpec("使用记录", "/asset/usage-records", "PHASE2_USAGE_RECORDS_READY", "phase2-usage-records-page"),
    PageSpec("设备技术档案", "/asset/technical", "PHASE2_TECHNICAL_FILE_READY", "phase2-technical-file-page"),
    PageSpec("设备附件档案", "/asset/accessories", "PHASE2_ACCESSORIES_READY", "phase2-accessories-page"),
    PageSpec("设备调拨", "/asset/transfer", "PHASE2_TRANSFERS_READY", "phase2-transfers-page"),
    PageSpec("设备调拨详情", "/asset/transfer/detail", "PHASE2_TRANSFER_DETAIL_READY", "phase2-transfer-detail-page"),
    PageSpec("调拨历史", "/asset/transfer/history", "PHASE2_TRANSFER_HISTORY_READY", "phase2-transfer-history-page"),
)


def _hook(name: str) -> str:
    return f'[data-testid="{name}"]'


def _row(table: str) -> str:
    return f'{_hook(table)} tbody tr:only-child'


def _in(scope: str, name: str, suffix: str = "") -> str:
    return f'{_hook(scope)} {_hook(name)}{suffix}'


def element_specs() -> tuple[ElementSpec, ...]:
    """Return stable data-testid selectors for the Phase 2 batch 1 directory."""

    available = _row("phase2-available-assets-table")
    reservations = _row("phase2-reservations-table")
    review = _row("phase2-reservation-review-table")
    records = _row("phase2-usage-records-table")
    transfers = _row("phase2-transfers-table")
    history = _row("phase2-transfer-history-table")
    return (
        # Availability and reservation submission.
        ElementSpec("可用设备查询", "可用设备页面", _hook("phase2-available-assets-page")),
        ElementSpec("可用设备查询", "设备筛选", f'{_hook("phase2-available-assets-filter")} input', "input"),
        ElementSpec("可用设备查询", "查询可用设备", _hook("phase2-available-assets-search"), "button"),
        ElementSpec("可用设备查询", "可用设备列表", _hook("phase2-available-assets-table")),
        ElementSpec("可用设备查询", "精确可用设备行", available),
        ElementSpec("可用设备查询", "可用设备编号", f'{available}{_hook("phase2-asset-code")}'),
        ElementSpec("可用设备查询", "设备可用状态", f'{available}{_hook("phase2-asset-status")}'),
        ElementSpec("可用设备查询", "打开预约表单", f'{available}{_hook("phase2-open-reservation")} ', "button"),
        ElementSpec("设备预约", "设备预约页面", _hook("phase2-reservations-page")),
        ElementSpec("设备预约", "预约单号筛选", f'{_hook("phase2-reservation-filter")} input', "input"),
        ElementSpec("设备预约", "查询预约", _hook("phase2-reservation-search"), "button"),
        ElementSpec("设备预约", "预约列表", _hook("phase2-reservations-table")),
        ElementSpec("设备预约", "精确预约行", reservations),
        ElementSpec("设备预约", "预约单号", f'{reservations}{_hook("phase2-reservation-code")}'),
        ElementSpec("设备预约", "预约状态", f'{reservations}{_hook("phase2-reservation-status")}'),
        ElementSpec("设备预约", "预约设备编号", f'{reservations}{_hook("phase2-reservation-asset-code")}'),
        ElementSpec("设备预约", "预约用途", _in("phase2-reservation-purpose", "phase2-reservation-purpose-value", " input"), "input"),
        ElementSpec("设备预约", "预约开始时间", _in("phase2-reservation-start", "phase2-reservation-start-value", " input"), "input"),
        ElementSpec("设备预约", "预约结束时间", _in("phase2-reservation-end", "phase2-reservation-end-value", " input"), "input"),
        ElementSpec("设备预约", "提交预约", _hook("phase2-reservation-submit"), "button"),
        ElementSpec("设备预约", "预约提交结果", _hook("phase2-reservation-result")),
        ElementSpec("预约详情", "预约详情页面", _hook("phase2-reservation-detail-page")),
        ElementSpec("预约详情", "预约详情状态", _hook("phase2-reservation-detail-status")),
        ElementSpec("预约详情", "预约详情时间段", _hook("phase2-reservation-detail-time")),
        ElementSpec("预约详情", "取消本人待处理预约", _hook("phase2-reservation-cancel"), "button"),
        # Approval and conflict behavior.
        ElementSpec("预约审批", "预约审批页面", _hook("phase2-reservation-review-page")),
        ElementSpec("预约审批", "待审批预约筛选", f'{_hook("phase2-review-filter")} input', "input"),
        ElementSpec("预约审批", "查询待审批预约", _hook("phase2-review-search"), "button"),
        ElementSpec("预约审批", "待审批预约列表", _hook("phase2-reservation-review-table")),
        ElementSpec("预约审批", "精确待审批行", review),
        ElementSpec("预约审批", "待审批单号", f'{review}{_hook("phase2-review-code")}'),
        ElementSpec("预约审批", "待审批状态", f'{review}{_hook("phase2-review-status")}'),
        ElementSpec("预约审批", "打开审批详情", f'{review}{_hook("phase2-review-open")} ', "button"),
        ElementSpec("预约审批", "审批意见", f'{_hook("phase2-review-remark")} textarea', "input"),
        ElementSpec("预约审批", "通过预约", _hook("phase2-review-approve"), "button"),
        ElementSpec("预约审批", "拒绝预约", _hook("phase2-review-reject"), "button"),
        ElementSpec("预约审批", "审批结果", _hook("phase2-review-result")),
        ElementSpec("设备预约", "冲突提示", _hook("phase2-reservation-conflict")),
        # Usage records.
        ElementSpec("使用记录", "使用记录页面", _hook("phase2-usage-records-page")),
        ElementSpec("使用记录", "使用记录筛选", f'{_hook("phase2-usage-record-filter")} input', "input"),
        ElementSpec("使用记录", "查询使用记录", _hook("phase2-usage-record-search"), "button"),
        ElementSpec("使用记录", "使用记录列表", _hook("phase2-usage-records-table")),
        ElementSpec("使用记录", "精确使用记录行", records),
        ElementSpec("使用记录", "使用记录预约单号", f'{records}{_hook("phase2-usage-reservation-code")}'),
        ElementSpec("使用记录", "计划使用开始", f'{records}{_hook("phase2-planned-start")}'),
        ElementSpec("使用记录", "计划使用结束", f'{records}{_hook("phase2-planned-end")}'),
        ElementSpec("使用记录", "实际使用开始", f'{records}{_hook("phase2-actual-start")}'),
        ElementSpec("使用记录", "实际使用结束", f'{records}{_hook("phase2-actual-end")}'),
        ElementSpec("使用记录", "完成时间", f'{records}{_hook("phase2-completed-at")}'),
        ElementSpec("使用记录", "使用记录状态", f'{records}{_hook("phase2-usage-status")}'),
        # Technical file and attachment metadata.
        ElementSpec("设备技术档案", "技术档案页面", _hook("phase2-technical-file-page")),
        ElementSpec("设备技术档案", "技术档案设备编号", _hook("phase2-technical-asset-code")),
        ElementSpec("设备技术档案", "技术资料列表", _hook("phase2-technical-documents-table")),
        ElementSpec("设备技术档案", "技术资料类型", _hook("phase2-document-type")),
        ElementSpec("设备技术档案", "技术资料名称", _hook("phase2-document-name")),
        ElementSpec("设备技术档案", "技术资料大小", _hook("phase2-document-size")),
        ElementSpec("设备技术档案", "技术资料哈希", _hook("phase2-document-hash")),
        ElementSpec("设备技术档案", "技术资料说明", _hook("phase2-document-description")),
        ElementSpec("设备技术档案", "新增技术资料", _hook("phase2-document-add"), "button"),
        ElementSpec("设备技术档案", "保存技术资料", _hook("phase2-document-save"), "button"),
        ElementSpec("设备技术档案", "技术资料结果", _hook("phase2-document-result")),
        ElementSpec("设备附件档案", "附件档案页面", _hook("phase2-accessories-page")),
        ElementSpec("设备附件档案", "附件列表", _hook("phase2-accessories-table")),
        ElementSpec("设备附件档案", "附件名称", _hook("phase2-accessory-name")),
        ElementSpec("设备附件档案", "附件数量", _hook("phase2-accessory-quantity"), "input"),
        ElementSpec("设备附件档案", "附件说明", _hook("phase2-accessory-description"), "input"),
        ElementSpec("设备附件档案", "新增附件清单", _hook("phase2-accessory-add"), "button"),
        ElementSpec("设备附件档案", "保存附件清单", _hook("phase2-accessory-save"), "button"),
        ElementSpec("设备附件档案", "附件结果", _hook("phase2-accessory-result")),
        # Transfer approval, execution and history.
        ElementSpec("设备调拨", "设备调拨页面", _hook("phase2-transfers-page")),
        ElementSpec("设备调拨", "调拨单号筛选", f'{_hook("phase2-transfer-filter")} input', "input"),
        ElementSpec("设备调拨", "查询调拨", _hook("phase2-transfer-search"), "button"),
        ElementSpec("设备调拨", "调拨列表", _hook("phase2-transfers-table")),
        ElementSpec("设备调拨", "精确调拨行", transfers),
        ElementSpec("设备调拨", "调拨单号", f'{transfers}{_hook("phase2-transfer-code")}'),
        ElementSpec("设备调拨", "调拨状态", f'{transfers}{_hook("phase2-transfer-status")}'),
        ElementSpec("设备调拨", "调拨设备编号", f'{transfers}{_hook("phase2-transfer-asset-code")}'),
        ElementSpec("设备调拨", "打开调拨表单", _hook("phase2-transfer-open"), "button"),
        ElementSpec("设备调拨", "目标实验室", _hook("phase2-transfer-to-lab"), "element_select"),
        ElementSpec("设备调拨", "目标位置", _hook("phase2-transfer-to-location"), "input"),
        ElementSpec("设备调拨", "目标保管人", _hook("phase2-transfer-to-keeper"), "element_select"),
        ElementSpec("设备调拨", "调拨原因", f'{_hook("phase2-transfer-reason")} textarea', "input"),
        ElementSpec("设备调拨", "提交调拨", _hook("phase2-transfer-submit"), "button"),
        ElementSpec("设备调拨", "调拨提交结果", _hook("phase2-transfer-result")),
        ElementSpec("设备调拨详情", "调拨详情页面", _hook("phase2-transfer-detail-page")),
        ElementSpec("设备调拨详情", "调拨审批意见", f'{_hook("phase2-transfer-review-remark")} textarea', "input"),
        ElementSpec("设备调拨详情", "批准调拨", _hook("phase2-transfer-approve"), "button"),
        ElementSpec("设备调拨详情", "拒绝调拨", _hook("phase2-transfer-reject"), "button"),
        ElementSpec("设备调拨详情", "执行调拨", _hook("phase2-transfer-complete"), "button"),
        ElementSpec("设备调拨详情", "调拨执行结果", _hook("phase2-transfer-complete-result")),
        ElementSpec("设备调拨详情", "当前实验室", _hook("phase2-current-lab")),
        ElementSpec("设备调拨详情", "当前位置", _hook("phase2-current-location")),
        ElementSpec("设备调拨详情", "当前保管人", _hook("phase2-current-keeper")),
        ElementSpec("调拨历史", "调拨历史页面", _hook("phase2-transfer-history-page")),
        ElementSpec("调拨历史", "调拨历史列表", _hook("phase2-transfer-history-table")),
        ElementSpec("调拨历史", "精确调拨历史行", history),
        ElementSpec("调拨历史", "历史原实验室", f'{history}{_hook("phase2-history-from-lab")}'),
        ElementSpec("调拨历史", "历史目标实验室", f'{history}{_hook("phase2-history-to-lab")}'),
        ElementSpec("调拨历史", "历史原位置", f'{history}{_hook("phase2-history-from-location")}'),
        ElementSpec("调拨历史", "历史目标位置", f'{history}{_hook("phase2-history-to-location")}'),
        ElementSpec("调拨历史", "历史完成时间", f'{history}{_hook("phase2-history-completed-at")}'),
    )


CASE_SPECS: tuple[dict[str, Any], ...] = (
    {
        "name": "第二阶段第一批·可用设备与预约提交",
        "description": f"查询可用设备、填写用途和预约时间段并提交预约。{NOT_VERIFIED}",
        "builder": "reservation_submit",
        "assertion_status": "SUBMITTED",
    },
    {
        "name": "第二阶段第一批·预约审批与冲突拒绝",
        "description": f"审批预约后提交同设备重叠时间段，核验冲突提示和拒绝结果。{NOT_VERIFIED}",
        "builder": "reservation_review_conflict",
        "assertion_status": "APPROVED",
    },
    {
        "name": "第二阶段第一批·我的预约与使用记录",
        "description": f"查看本人预约状态、实际使用起止时间和使用记录。{NOT_VERIFIED}",
        "builder": "usage_records",
        "assertion_status": "COMPLETED",
    },
    {
        "name": "第二阶段第一批·技术档案与附件清单",
        "description": f"查看技术资料元数据并维护附件名称、数量和说明清单。{NOT_VERIFIED}",
        "builder": "technical_documents",
        "assertion_status": "ENABLED",
    },
    {
        "name": "第二阶段第一批·调拨审批与执行",
        "description": f"提交调拨、审批并执行，核验设备当前实验室、位置和保管人。{NOT_VERIFIED}",
        "builder": "transfer_execute",
        "assertion_status": "COMPLETED",
    },
    {
        "name": "第二阶段第一批·调拨历史留痕",
        "description": f"查看调拨历史，核验原值、目标值和完成时间均保留。{NOT_VERIFIED}",
        "builder": "transfer_history",
        "assertion_status": "COMPLETED",
    },
)


def _page_map() -> dict[str, PageSpec]:
    return {item.name: item for item in PAGE_SPECS}


def _setup_page(plan: Plan, page: str) -> int:
    spec = _page_map()[page]
    plan.page(page, spec.path)
    return plan.state(page, spec.state_code, spec.path)


def _el(plan: Plan, page: str, name: str, selector: str, control: str = "text") -> int:
    return plan.element(page, name, selector, control)


def _open(plan: Plan, page: str) -> int:
    spec = _page_map()[page]
    state = _setup_page(plan, page)
    root = _el(plan, page, f"{page}页面", _hook(spec.root_hook))
    plan.step("OPEN", path=spec.path)
    plan.step("WAIT", root, kind="visible", expected_state=state)
    return state


def _build_reservation_submit(plan: Plan) -> None:
    state = _open(plan, "可用设备查询")
    filter_el = _el(plan, "可用设备查询", "设备筛选", f'{_hook("phase2-available-assets-filter")} input', "input")
    search = _el(plan, "可用设备查询", "查询可用设备", _hook("phase2-available-assets-search"), "button")
    table = _el(plan, "可用设备查询", "可用设备列表", _hook("phase2-available-assets-table"))
    row = _el(plan, "可用设备查询", "精确可用设备行", _row("phase2-available-assets-table"))
    asset_status = _el(
        plan,
        "可用设备查询",
        "设备可用状态",
        f'{_row("phase2-available-assets-table")}{_hook("phase2-asset-status")}',
    )
    open_form = _el(
        plan,
        "可用设备查询",
        "打开预约表单",
        f'{_row("phase2-available-assets-table")}{_hook("phase2-open-reservation")}',
        "button",
    )
    plan.step("INPUT", filter_el, value="${CASE_RUN_ID}", expected_state=state)
    plan.step("CLICK", search, expected_state=state)
    plan.step("ASSERT", table, kind="text_contains", expected="可用")
    plan.step("ASSERT", row, kind="text_contains", expected="${CASE_RUN_ID}")
    plan.step("ASSERT", asset_status, kind="text_equals", expected="AVAILABLE")
    plan.step("CLICK", open_form)

    reservation_state = _open(plan, "设备预约")
    purpose = _el(plan, "设备预约", "预约用途", f'{_hook("phase2-reservation-purpose")} input', "input")
    start = _el(plan, "设备预约", "预约开始时间", f'{_hook("phase2-reservation-start")} input', "input")
    end = _el(plan, "设备预约", "预约结束时间", f'{_hook("phase2-reservation-end")} input', "input")
    submit = _el(plan, "设备预约", "提交预约", _hook("phase2-reservation-submit"), "button")
    result = _el(plan, "设备预约", "预约提交结果", _hook("phase2-reservation-result"))
    plan.step("INPUT", purpose, value="PH2_${CASE_RUN_ID}", expected_state=reservation_state)
    plan.step("INPUT", start, value="2026-12-01 09:00:00", expected_state=reservation_state)
    plan.step("INPUT", end, value="2026-12-01 11:00:00", expected_state=reservation_state)
    plan.step("CLICK", submit, expected_state=reservation_state)
    plan.step("ASSERT", result, kind="text_contains", expected="SUBMITTED")


def _build_reservation_review_conflict(plan: Plan) -> None:
    state = _open(plan, "预约审批")
    filter_el = _el(plan, "预约审批", "待审批预约筛选", f'{_hook("phase2-review-filter")} input', "input")
    search = _el(plan, "预约审批", "查询待审批预约", _hook("phase2-review-search"), "button")
    table = _el(plan, "预约审批", "待审批预约列表", _hook("phase2-reservation-review-table"))
    row = _el(plan, "预约审批", "精确待审批行", _row("phase2-reservation-review-table"))
    status = _el(
        plan,
        "预约审批",
        "待审批状态",
        f'{_row("phase2-reservation-review-table")}{_hook("phase2-review-status")}',
    )
    open_detail = _el(
        plan,
        "预约审批",
        "打开审批详情",
        f'{_row("phase2-reservation-review-table")}{_hook("phase2-review-open")}',
        "button",
    )
    approve = _el(plan, "预约审批", "通过预约", _hook("phase2-review-approve"), "button")
    review_result = _el(plan, "预约审批", "审批结果", _hook("phase2-review-result"))
    plan.step("INPUT", filter_el, value="${CASE_RUN_ID}", expected_state=state)
    plan.step("CLICK", search, expected_state=state)
    plan.step("ASSERT", table, kind="text_contains", expected="SUBMITTED")
    plan.step("ASSERT", row, kind="text_contains", expected="${CASE_RUN_ID}")
    plan.step("ASSERT", status, kind="text_equals", expected="SUBMITTED")
    plan.step("CLICK", open_detail)
    plan.step("CLICK", approve)
    plan.step("ASSERT", review_result, kind="text_contains", expected="APPROVED")

    reservation_state = _open(plan, "设备预约")
    purpose = _el(plan, "设备预约", "预约用途", f'{_hook("phase2-reservation-purpose")} input', "input")
    start = _el(plan, "设备预约", "预约开始时间", f'{_hook("phase2-reservation-start")} input', "input")
    end = _el(plan, "设备预约", "预约结束时间", f'{_hook("phase2-reservation-end")} input', "input")
    submit = _el(plan, "设备预约", "提交预约", _hook("phase2-reservation-submit"), "button")
    conflict = _el(plan, "设备预约", "冲突提示", _hook("phase2-reservation-conflict"))
    plan.step("INPUT", purpose, value="PH2_CONFLICT_${CASE_RUN_ID}", expected_state=reservation_state)
    plan.step("INPUT", start, value="2026-12-01 10:00:00", expected_state=reservation_state)
    plan.step("INPUT", end, value="2026-12-01 12:00:00", expected_state=reservation_state)
    plan.step("CLICK", submit, expected_state=reservation_state)
    plan.step("ASSERT", conflict, kind="text_contains", expected="时间冲突")


def _build_usage_records(plan: Plan) -> None:
    state = _open(plan, "使用记录")
    filter_el = _el(plan, "使用记录", "使用记录筛选", f'{_hook("phase2-usage-record-filter")} input', "input")
    search = _el(plan, "使用记录", "查询使用记录", _hook("phase2-usage-record-search"), "button")
    table = _el(plan, "使用记录", "使用记录列表", _hook("phase2-usage-records-table"))
    row = _el(plan, "使用记录", "精确使用记录行", _row("phase2-usage-records-table"))
    status = _el(
        plan,
        "使用记录",
        "使用记录状态",
        f'{_row("phase2-usage-records-table")}{_hook("phase2-usage-status")}',
    )
    actual_start = _el(
        plan,
        "使用记录",
        "实际使用开始",
        f'{_row("phase2-usage-records-table")}{_hook("phase2-actual-start")}',
    )
    actual_end = _el(
        plan,
        "使用记录",
        "实际使用结束",
        f'{_row("phase2-usage-records-table")}{_hook("phase2-actual-end")}',
    )
    planned_start = _el(
        plan,
        "使用记录",
        "计划使用开始",
        f'{_row("phase2-usage-records-table")}{_hook("phase2-planned-start")}',
    )
    planned_end = _el(
        plan,
        "使用记录",
        "计划使用结束",
        f'{_row("phase2-usage-records-table")}{_hook("phase2-planned-end")}',
    )
    completed_at = _el(
        plan,
        "使用记录",
        "完成时间",
        f'{_row("phase2-usage-records-table")}{_hook("phase2-completed-at")}',
    )
    plan.step("INPUT", filter_el, value="${CASE_RUN_ID}", expected_state=state)
    plan.step("CLICK", search, expected_state=state)
    plan.step("ASSERT", table, kind="text_contains", expected="COMPLETED")
    plan.step("ASSERT", row, kind="text_contains", expected="${CASE_RUN_ID}")
    plan.step("ASSERT", status, kind="text_equals", expected="COMPLETED")
    # 计划时段与完成时刻有值；实际使用时间没有签到数据时必须为空占位，不允许用计划时间顶替。
    plan.step("ASSERT", planned_start, kind="text_contains", expected="2026-")
    plan.step("ASSERT", planned_end, kind="text_contains", expected="2026-")
    plan.step("ASSERT", completed_at, kind="text_contains", expected="2026-")
    plan.step("ASSERT", actual_start, kind="text_equals", expected="—")
    plan.step("ASSERT", actual_end, kind="text_equals", expected="—")


def _build_technical_documents(plan: Plan) -> None:
    state = _open(plan, "设备技术档案")
    asset_code = _el(plan, "设备技术档案", "技术档案设备编号", _hook("phase2-technical-asset-code"))
    documents = _el(plan, "设备技术档案", "技术资料列表", _hook("phase2-technical-documents-table"))
    document_name = _el(plan, "设备技术档案", "技术资料名称", _hook("phase2-document-name"), "input")
    document_type = _el(plan, "设备技术档案", "技术资料类型", _hook("phase2-document-type"), "element_select")
    description = _el(plan, "设备技术档案", "技术资料说明", _hook("phase2-document-description"), "input")
    add_document = _el(plan, "设备技术档案", "新增技术资料", _hook("phase2-document-add"), "button")
    save_document = _el(plan, "设备技术档案", "保存技术资料", _hook("phase2-document-save"), "button")
    document_result = _el(plan, "设备技术档案", "技术资料结果", _hook("phase2-document-result"))
    plan.step("ASSERT", asset_code, kind="text_contains", expected="PH2_")
    plan.step("ASSERT", documents, kind="visible")
    plan.step("CLICK", add_document, expected_state=state)
    plan.step("INPUT", document_name, value="PH2_manual_${CASE_RUN_ID}", expected_state=state)
    plan.step("SELECT", document_type, by="label", option="使用说明书", expected_state=state)
    plan.step("INPUT", description, value="PH2 technical metadata", expected_state=state)
    plan.step("CLICK", save_document, expected_state=state)
    plan.step("ASSERT", document_result, kind="text_contains", expected="已保存")

    accessory_state = _open(plan, "设备附件档案")
    accessories = _el(plan, "设备附件档案", "附件列表", _hook("phase2-accessories-table"))
    accessory_name = _el(plan, "设备附件档案", "附件名称", _hook("phase2-accessory-name"), "input")
    quantity = _el(plan, "设备附件档案", "附件数量", _hook("phase2-accessory-quantity"), "input")
    accessory_description = _el(plan, "设备附件档案", "附件说明", _hook("phase2-accessory-description"), "input")
    add_accessory = _el(plan, "设备附件档案", "新增附件清单", _hook("phase2-accessory-add"), "button")
    save_accessory = _el(plan, "设备附件档案", "保存附件清单", _hook("phase2-accessory-save"), "button")
    accessory_result = _el(plan, "设备附件档案", "附件结果", _hook("phase2-accessory-result"))
    plan.step("WAIT", accessories, kind="visible", expected_state=accessory_state)
    plan.step("CLICK", add_accessory, expected_state=accessory_state)
    plan.step("INPUT", accessory_name, value="PH2_probe_lead_${CASE_RUN_ID}", expected_state=accessory_state)
    plan.step("INPUT", quantity, value="2", expected_state=accessory_state)
    plan.step("INPUT", accessory_description, value="PH2 accessory", expected_state=accessory_state)
    plan.step("CLICK", save_accessory, expected_state=accessory_state)
    plan.step("ASSERT", accessory_result, kind="text_contains", expected="已保存")


def _build_transfer_execute(plan: Plan) -> None:
    state = _open(plan, "设备调拨")
    filter_el = _el(plan, "设备调拨", "调拨单号筛选", f'{_hook("phase2-transfer-filter")} input', "input")
    search = _el(plan, "设备调拨", "查询调拨", _hook("phase2-transfer-search"), "button")
    table = _el(plan, "设备调拨", "调拨列表", _hook("phase2-transfers-table"))
    row = _el(plan, "设备调拨", "精确调拨行", _row("phase2-transfers-table"))
    open_form = _el(plan, "设备调拨", "打开调拨表单", _hook("phase2-transfer-open"), "button")
    to_lab = _el(plan, "设备调拨", "目标实验室", _hook("phase2-transfer-to-lab"), "element_select")
    to_location = _el(plan, "设备调拨", "目标位置", _hook("phase2-transfer-to-location"), "input")
    to_keeper = _el(plan, "设备调拨", "目标保管人", _hook("phase2-transfer-to-keeper"), "element_select")
    reason = _el(plan, "设备调拨", "调拨原因", f'{_hook("phase2-transfer-reason")} textarea', "input")
    submit = _el(plan, "设备调拨", "提交调拨", _hook("phase2-transfer-submit"), "button")
    result = _el(plan, "设备调拨", "调拨提交结果", _hook("phase2-transfer-result"))
    plan.step("INPUT", filter_el, value="${CASE_RUN_ID}", expected_state=state)
    plan.step("CLICK", search, expected_state=state)
    plan.step("ASSERT", table, kind="visible")
    plan.step("ASSERT", row, kind="text_contains", expected="${CASE_RUN_ID}")
    plan.step("CLICK", open_form, expected_state=state)
    plan.step("SELECT", to_lab, by="label", option="PH2_LAB_TARGET", expected_state=state)
    plan.step("INPUT", to_location, value="PH2_LOCATION_${CASE_RUN_ID}", expected_state=state)
    plan.step("SELECT", to_keeper, by="label", option="PH2_KEEPER", expected_state=state)
    plan.step("INPUT", reason, value="PH2 transfer", expected_state=state)
    plan.step("CLICK", submit, expected_state=state)
    plan.step("ASSERT", result, kind="text_contains", expected="SUBMITTED")

    detail_state = _open(plan, "设备调拨详情")
    approve = _el(plan, "设备调拨详情", "批准调拨", _hook("phase2-transfer-approve"), "button")
    approve_result = _el(plan, "设备调拨详情", "调拨执行结果", _hook("phase2-transfer-complete-result"))
    complete = _el(plan, "设备调拨详情", "执行调拨", _hook("phase2-transfer-complete"), "button")
    current_lab = _el(plan, "设备调拨详情", "当前实验室", _hook("phase2-current-lab"))
    current_location = _el(plan, "设备调拨详情", "当前位置", _hook("phase2-current-location"))
    current_keeper = _el(plan, "设备调拨详情", "当前保管人", _hook("phase2-current-keeper"))
    plan.step("CLICK", approve, expected_state=detail_state)
    plan.step("ASSERT", approve_result, kind="text_contains", expected="APPROVED")
    plan.step("CLICK", complete, expected_state=detail_state)
    plan.step("ASSERT", approve_result, kind="text_contains", expected="COMPLETED")
    plan.step("ASSERT", current_lab, kind="text_equals", expected="PH2_LAB_TARGET")
    plan.step("ASSERT", current_location, kind="text_contains", expected="PH2_LOCATION_")
    plan.step("ASSERT", current_keeper, kind="text_contains", expected="PH2_KEEPER")


def _build_transfer_history(plan: Plan) -> None:
    state = _open(plan, "调拨历史")
    history = _el(plan, "调拨历史", "调拨历史列表", _hook("phase2-transfer-history-table"))
    row = _el(plan, "调拨历史", "精确调拨历史行", _row("phase2-transfer-history-table"))
    from_lab = _el(
        plan,
        "调拨历史",
        "历史原实验室",
        f'{_row("phase2-transfer-history-table")}{_hook("phase2-history-from-lab")}',
    )
    to_lab = _el(
        plan,
        "调拨历史",
        "历史目标实验室",
        f'{_row("phase2-transfer-history-table")}{_hook("phase2-history-to-lab")}',
    )
    from_location = _el(
        plan,
        "调拨历史",
        "历史原位置",
        f'{_row("phase2-transfer-history-table")}{_hook("phase2-history-from-location")}',
    )
    to_location = _el(
        plan,
        "调拨历史",
        "历史目标位置",
        f'{_row("phase2-transfer-history-table")}{_hook("phase2-history-to-location")}',
    )
    completed_at = _el(
        plan,
        "调拨历史",
        "历史完成时间",
        f'{_row("phase2-transfer-history-table")}{_hook("phase2-history-completed-at")}',
    )
    plan.step("WAIT", history, kind="visible", expected_state=state)
    plan.step("ASSERT", row, kind="text_contains", expected="${CASE_RUN_ID}")
    plan.step("ASSERT", from_lab, kind="text_contains", expected="PH2_LAB_")
    plan.step("ASSERT", to_lab, kind="text_equals", expected="PH2_LAB_TARGET")
    plan.step("ASSERT", from_location, kind="text_contains", expected="PH2_")
    plan.step("ASSERT", to_location, kind="text_contains", expected="PH2_LOCATION_")
    plan.step("ASSERT", completed_at, kind="text_contains", expected="2026-")


_BUILDERS = {
    "reservation_submit": _build_reservation_submit,
    "reservation_review_conflict": _build_reservation_review_conflict,
    "usage_records": _build_usage_records,
    "technical_documents": _build_technical_documents,
    "transfer_execute": _build_transfer_execute,
    "transfer_history": _build_transfer_history,
}


def catalog() -> dict[str, Any]:
    """Build a serializable catalog without reading a service or writing data."""

    pages = [
        {
            "name": item.name,
            "path": item.path,
            "state_code": item.state_code,
            "root_hook": item.root_hook,
            "verification": VERIFICATION,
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
            "verification": VERIFICATION,
        }
        for item in element_specs()
    ]
    cases = [
        {
            "name": item["name"],
            "description": item["description"],
            "assertion_status": item["assertion_status"],
            "verification": VERIFICATION,
        }
        for item in CASE_SPECS
    ]
    return {
        "project_id": PROJECT_ID,
        "project_name": PROJECT_NAME,
        "phase": "PHASE2_BATCH1_RESERVATION_USAGE_DOCUMENT_TRANSFER",
        "task_submission": "NOT_PERFORMED",
        "ruoyi_database_write": "NOT_PERFORMED",
        "service_start": "NOT_PERFORMED",
        "pages": pages,
        "elements": elements,
        "cases": cases,
    }


def _configure_case(api: Client, project: int, spec: dict[str, Any]) -> dict[str, Any]:
    plan = Plan(api, project)
    _BUILDERS[spec["builder"]](plan)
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

    configured = [_configure_case(api, project, spec) for spec in CASE_SPECS]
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
