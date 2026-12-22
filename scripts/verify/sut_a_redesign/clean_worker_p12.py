"""P12 Worker 夹具清理（默认 dry-run；`--apply` 才真删；先存证据）。

清理什么
--------
`scripts/seed/create_worker_cases_p12.py` 建的三条用例，所有写库数据都带同一个标识
`AI_AUTO_TEST_AREDESIGN_P12_<6 位>`：
设备 `asset_code` 以 MARK 开头；购置 `asset_purchase.title`、采购/合同/到货/验收/建账/财务/
保管/借用/维修/盘点/处置/安全检查的文本锚点都含 MARK。因此一条谓词就能定位全部行：

| 业务链 | 判定列 |
|---|---|
| 设备（历史补录 + 主链建账） | `asset_device.asset_code` 前缀 / `source_unit_id` 反查 |
| 购置 → 审批 → 采购 → 合同 → 到货 → 单元 → 验收 → 候选 → 建账 → 财务 → 保管 | `asset_purchase.title` 含 MARK，再按 id 逐层反查 |
| 借用（申请/交出/收到/归还/占用/使用事件/限制） | `asset_loan.purpose` 含 MARK，或 `device_id` 命中本批设备 |
| 维修（工单/预算版本/记录/占用/限制） | `asset_maintenance_order.fault_description` 含 MARK |
| 盘点（任务/明细/差异/待损失/事件/冻结限制） | `asset_inventory_task.task_name` 含 MARK |
| 处置（处置单/事件/交出/核销财务行） | `asset_disposal.reason` 含 MARK，或 `device_id` 命中本批设备 |
| 安全检查（检查/隐患/事件/附件/暂停限制） | `asset_safety_check.plan_note` 含 MARK，或 `device_id` 命中本批设备 |
| 命令回执 | `asset_command_receipt.idempotency_key` 含 MARK |

为什么默认 dry-run
-----------------
AGENTS.md 规则 5：写库的自动化数据必须能「用一条确定性谓词清干净」，而且**先存证据再清理**。
跑一次默认模式会先把计划（每张表几行、样本 id）写成证据 JSON，确认后再 `--apply`。

关于「跑完看到全是 0」
--------------------
Worker 释放环境会整库恢复（`.local` 里的证据仍能证明跑过什么）：
release 之后源库/环境库里这些行通常已经被快照恢复掉，dry-run 全是 0 是正常的。

用法
----
    # 看一眼（默认），并把计划写到 .local/aredesign/evidence/clean-p12-<mark>.json
    .venv\\Scripts\\python.exe scripts/verify/sut_a_redesign/clean_worker_p12.py --mark AI_AUTO_TEST_AREDESIGN_P12_123456
    # 按任务 ID 反查 MARK（从冻结快照里取，不用手抄）
    .venv\\Scripts\\python.exe scripts/verify/sut_a_redesign/clean_worker_p12.py --task-id 130
    # 换环境（env_b / env_variant）：库名由 .local/env.json 的 environments[env].db 决定
    .venv\\Scripts\\python.exe scripts/verify/sut_a_redesign/clean_worker_p12.py --task-id 144 --env env_b
    # 真删
    .venv\\Scripts\\python.exe scripts/verify/sut_a_redesign/clean_worker_p12.py --task-id 130 --apply
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit

import pymysql

ROOT = Path(__file__).resolve().parents[3]
LOCAL = ROOT / ".local"
EVIDENCE = LOCAL / "aredesign" / "evidence"
MARK_PREFIX = "AI_AUTO_TEST_AREDESIGN_P12_"
PROJECT_ID = 17
DEFAULT_ENV = "env_a"


# ---------------------------------------------------------------- 连接
def runtime() -> dict:
    return json.loads((LOCAL / "a-redesign-runtime.json").read_text(encoding="utf-8"))


def env_database(env: str) -> str:
    """环境 → 业务库名（唯一来源：`.local/env.json` 的 environments）。

    为什么不再写死 `ry_asset_env_a`：P12 之后 Worker 会按租约把库断言绑到 env_a/env_b/
    env_variant 三台之一，清理脚本若只认 env_a，等价于"永远清理不到 env_b 上跑出来的夹具"。
    库名必须跟着环境走，且必须来自与环境恢复同一份配置（`restore` 也读它）。
    """
    config_path = LOCAL / "env.json"
    if not config_path.exists():
        raise SystemExit(f"缺少 {config_path}：无法把环境映射到库名（不猜库名）")
    config = json.loads(config_path.read_text(encoding="utf-8"))
    environments = config.get("environments") or {}
    if env not in environments:
        raise SystemExit(f"未知环境 {env}；已知：{'、'.join(sorted(environments)) or '（空）'}")
    database = (environments[env] or {}).get("db")
    if not database:
        raise SystemExit(f"环境 {env} 没有登记 db，拒绝猜库名")
    return str(database)


def sut_conn(env: str = DEFAULT_ENV) -> pymysql.connections.Connection:
    """连目标环境库。账号口令仍来自 runtime 配置（进程内读，不打印）。"""
    db = runtime()["db"]
    return pymysql.connect(host=db["host"], port=int(db["port"]), user=db["user"],
                           password=db["password"], database=env_database(env), charset="utf8mb4",
                           autocommit=True, cursorclass=pymysql.cursors.DictCursor)


def platform_conn() -> pymysql.connections.Connection:
    """平台库只用来「按 task_id 反查 MARK」，不改一行。"""
    cfg = json.loads((LOCAL / "config.json").read_text(encoding="utf-8"))
    url = urlsplit(cfg["database_url"].replace("mysql+pymysql://", "http://"))
    user, pwd = url.netloc.split("@")[0].split(":", 1)
    host, port = url.netloc.split("@")[1].split(":")
    return pymysql.connect(host=host, port=int(port), user=user, password=pwd,
                           database=url.path.lstrip("/").split("?")[0], charset="utf8mb4",
                           autocommit=True, cursorclass=pymysql.cursors.DictCursor)


# ---------------------------------------------------------------- MARK
def mark_of_task(task_id: int) -> str | None:
    conn = platform_conn()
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
    digits = ""
    for char in text[start + len(MARK_PREFIX):]:
        if char.isdigit():
            digits += char
        else:
            break
    return MARK_PREFIX + digits if digits else None


# ---------------------------------------------------------------- 采集（只读）
def _rows(conn, sql: str, args=()) -> list[dict]:
    with conn.cursor() as cur:
        cur.execute(sql, args)
        return list(cur.fetchall())


def _ids(rows: list[dict], key: str) -> list[int]:
    return [int(row[key]) for row in rows]


def _in(column: str, ids: list[int]) -> str:
    return f"{column} in ({','.join(['%s'] * len(ids))})"


def collect(conn, mark: str) -> dict:
    """按 MARK 把三条链要清理的行全部找出来（只读，一条谓词一个业务链）。"""
    plan: dict[str, list[dict]] = {}

    devices = _rows(conn, "select device_id, asset_code from asset_device "
                          "where locate(%s, asset_code) = 1 order by device_id", (mark,))
    device_ids = _ids(devices, "device_id")
    plan["devices"] = devices

    purchases = _rows(conn, "select purchase_id, purchase_code, title, status from asset_purchase "
                            "where locate(%s, title) > 0 order by purchase_id", (mark,))
    purchase_ids = _ids(purchases, "purchase_id")
    plan["purchases"] = purchases

    chains = {
        "approvalInstances": "select instance_id from asset_approval_instance "
                             "where business_type = 'PURCHASE' and " + _in("business_id", purchase_ids),
        "purchaseVersions": "select version_id from asset_purchase_version where "
                            + _in("purchase_id", purchase_ids),
    }
    for key, sql in chains.items():
        plan[key] = _rows(conn, sql, purchase_ids) if purchase_ids else []

    version_ids = _ids(plan["purchaseVersions"], "version_id")
    instance_ids = _ids(plan["approvalInstances"], "instance_id")
    plan["purchaseLines"] = (_rows(conn, "select line_id from asset_purchase_line where "
                                         + _in("version_id", version_ids), version_ids)
                             if version_ids else [])
    plan["approvalTasks"] = (_rows(conn, "select task_id from asset_approval_task where "
                                        + _in("instance_id", instance_ids), instance_ids)
                             if instance_ids else [])
    plan["approvalEvents"] = (_rows(conn, "select event_id from asset_approval_event where "
                                         + _in("instance_id", instance_ids), instance_ids)
                              if instance_ids else [])
    plan["fundReservations"] = (_rows(conn, "select reservation_id, project_id, amount, "
                                          "committed_amount, status from asset_fund_reservation "
                                          "where purchase_id in (" + ",".join(["%s"] * len(purchase_ids))
                                          + ") or version_id in ("
                                          + ",".join(["%s"] * len(version_ids)) + ")",
                                   purchase_ids + version_ids)
                                if purchase_ids or version_ids else [])

    procurements = (_rows(conn, "select procurement_id from asset_procurement where "
                                + _in("purchase_id", purchase_ids), purchase_ids)
                    if purchase_ids else [])
    plan["procurements"] = procurements
    procurement_ids = _ids(procurements, "procurement_id")
    for key, table, column in (("contracts", "asset_contract", "procurement_id"),
                               ("procurementEvents", "asset_procurement_event", "procurement_id"),
                               ("receipts", "asset_receipt", "procurement_id"),
                               ("receiptUnits", "asset_receipt_unit", "procurement_id"),
                               ("candidates", "asset_registration_candidate", "procurement_id")):
        plan[key] = (_rows(conn, f"select * from {table} where " + _in(column, procurement_ids),
                           procurement_ids) if procurement_ids else [])
    contract_ids = _ids(plan["contracts"], "contract_id")
    plan["contractLines"] = (_rows(conn, "select line_id from asset_contract_line where "
                                         + _in("contract_id", contract_ids), contract_ids)
                             if contract_ids else [])
    unit_ids = _ids(plan["receiptUnits"], "unit_id")
    acceptance_rows = []
    if unit_ids:
        acceptance_rows = _rows(conn, "select acceptance_id from asset_device_acceptance where "
                                      + _in("source_unit_id", unit_ids), unit_ids)
    if contract_ids:
        acceptance_rows += _rows(conn, "select acceptance_id from asset_device_acceptance where "
                                       + _in("contract_id", contract_ids), contract_ids)
    dedup = {int(row["acceptance_id"]): row for row in acceptance_rows}
    plan["acceptances"] = list(dedup.values())
    acceptance_ids = list(dedup)
    plan["acceptanceMembers"] = (_rows(conn, "select * from asset_acceptance_member where "
                                            + _in("acceptance_id", acceptance_ids), acceptance_ids)
                                 if acceptance_ids else [])
    plan["acceptanceOpinions"] = (_rows(conn, "select opinion_id from asset_acceptance_opinion where "
                                               + _in("acceptance_id", acceptance_ids), acceptance_ids)
                                  if acceptance_ids else [])
    if not plan["candidates"] and unit_ids:
        plan["candidates"] = _rows(conn, "select candidate_id from asset_registration_candidate "
                                         "where " + _in("unit_id", unit_ids), unit_ids)
    candidate_ids = _ids(plan["candidates"], "candidate_id")
    plan["registrations"] = (_rows(conn, "select registration_id from asset_registration where "
                                         + _in("candidate_id", candidate_ids), candidate_ids)
                             if candidate_ids else [])
    if plan["registrations"] and device_ids:
        plan["registrations"] += _rows(conn, "select registration_id from asset_registration where "
                                             + _in("device_id", device_ids), device_ids)
    plan["registrations"] = list({int(r["registration_id"]): r for r in plan["registrations"]}.values())
    registration_ids = _ids(plan["registrations"], "registration_id")
    for key, table, column in (("registrationEvents", "asset_registration_event", "registration_id"),
                               ("financeRecords", "asset_finance_record", "registration_id")):
        plan[key] = (_rows(conn, f"select * from {table} where " + _in(column, registration_ids),
                           registration_ids) if registration_ids else [])
    if device_ids:
        plan["financeRecords"] += _rows(conn, "select * from asset_finance_record where "
                                              + _in("device_id", device_ids), device_ids)
        plan["financeRecords"] = list({int(r["record_id"]): r for r in plan["financeRecords"]}.values())

    for key, table in (("custodyChanges", "asset_custody_change"),
                       ("custodyHistory", "asset_device_custody"),
                       ("loans", "asset_loan"),
                       ("reservations", "asset_device_reservation"),
                       ("occupancies", "asset_device_occupancy"),
                       ("restrictions", "asset_device_restriction"),
                       ("holds", "asset_device_hold"),
                       ("grants", "asset_device_access_grant"),
                       ("documents", "asset_device_document"),
                       ("accessories", "asset_device_accessory")):
        plan[key] = (_rows(conn, f"select * from {table} where " + _in("device_id", device_ids),
                           device_ids) if device_ids else [])

    maintenance = _rows(conn, "select order_id from asset_maintenance_order "
                              "where locate(%s, fault_description) > 0", (mark,))
    plan["maintenanceOrders"] = maintenance
    order_ids = _ids(maintenance, "order_id")
    for key, table in (("maintenanceBudgets", "asset_maintenance_budget_version"),
                       ("maintenanceRecords", "asset_maintenance_record")):
        plan[key] = (_rows(conn, f"select * from {table} where " + _in("order_id", order_ids),
                           order_ids) if order_ids else [])

    inv_tasks = _rows(conn, "select task_id from asset_inventory_task "
                            "where locate(%s, task_name) > 0", (mark,))
    plan["inventoryTasks"] = inv_tasks
    inv_ids = _ids(inv_tasks, "task_id")
    for key, table in (("inventoryItems", "asset_inventory_item"),
                       ("inventoryEvents", "asset_inventory_event"),
                       ("inventoryDrift", "asset_inventory_item_drift"),
                       ("inventoryEvidence", "asset_inventory_evidence"),
                       ("inventoryDiscrepancies", "asset_inventory_discrepancy"),
                       ("pendingLosses", "asset_inventory_pending_loss")):
        plan[key] = (_rows(conn, f"select * from {table} where " + _in("task_id", inv_ids),
                           inv_ids) if inv_ids else [])

    disposals = _rows(conn, "select disposal_id, device_id, status from asset_disposal "
                            "where locate(%s, reason) > 0" + (
                                " or " + _in("device_id", device_ids) if device_ids else ""),
                      (mark,) + tuple(device_ids))
    plan["disposals"] = disposals
    disposal_ids = _ids(disposals, "disposal_id")
    for key, table in (("disposalEvents", "asset_disposal_event"),
                       ("disposalHandovers", "asset_disposal_handover")):
        plan[key] = (_rows(conn, f"select * from {table} where " + _in("disposal_id", disposal_ids),
                           disposal_ids) if disposal_ids else [])
    # 处置单在 submit 时会开审批实例（business_type='DISPOSAL'）：只删 disposal 会留下孤儿实例/任务/事件。
    disposal_instances = (_rows(conn, "select instance_id from asset_approval_instance "
                                     "where business_type = 'DISPOSAL' and "
                                     + _in("business_id", disposal_ids), disposal_ids)
                          if disposal_ids else [])
    plan["disposalApprovalInstances"] = disposal_instances
    disposal_instance_ids = _ids(disposal_instances, "instance_id")
    for key, table in (("disposalApprovalTasks", "asset_approval_task"),
                       ("disposalApprovalEvents", "asset_approval_event")):
        plan[key] = (_rows(conn, f"select * from {table} where "
                                 + _in("instance_id", disposal_instance_ids), disposal_instance_ids)
                     if disposal_instance_ids else [])

    checks = _rows(conn, "select check_id from asset_safety_check "
                         "where locate(%s, plan_note) > 0" + (
                             " or " + _in("device_id", device_ids) if device_ids else ""),
                   (mark,) + tuple(device_ids))
    plan["safetyChecks"] = checks
    check_ids = _ids(checks, "check_id")
    issues = (_rows(conn, "select issue_id from asset_safety_issue where " + _in("check_id", check_ids),
                    check_ids) if check_ids else [])
    if device_ids:
        issues += _rows(conn, "select issue_id from asset_safety_issue where "
                              + _in("device_id", device_ids), device_ids)
    plan["safetyIssues"] = list({int(r["issue_id"]): r for r in issues}.values())
    issue_ids = _ids(plan["safetyIssues"], "issue_id")
    for key, table in (("safetyIssueEvents", "asset_safety_issue_event"),
                       ("safetyIssueAttachments", "asset_safety_issue_attachment"),
                       ("safetyImpacts", "asset_safety_impact")):
        plan[key] = (_rows(conn, f"select * from {table} where " + _in("issue_id", issue_ids),
                           issue_ids) if issue_ids else [])

    plan["commandReceipts"] = _rows(
        conn, "select receipt_id from asset_command_receipt "
              "where locate(%s, ifnull(idempotency_key, '')) > 0", (mark,))

    # 使用事件表没有 device_id：按 (biz_type, biz_id) 反查（借用/维修/处置/预约四类）
    events: list[dict] = []
    for biz_type, ids in (("LOAN", _ids(plan["loans"], "loan_id")),
                          ("MAINTENANCE", order_ids),
                          ("DISPOSAL", _ids(plan["disposals"], "disposal_id")),
                          ("RESERVATION", _ids(plan["reservations"], "reservation_id"))):
        if not ids:
            continue
        events += _rows(conn, "select event_id from asset_use_event where biz_type = %s and "
                              + _in("biz_id", ids), tuple([biz_type] + ids))
    plan["useEvents"] = list({int(row["event_id"]): row for row in events}.values())
    return plan


def plan_counts(plan: dict) -> dict:
    return {key: len(value) for key, value in plan.items()}


def remaining(conn, mark: str) -> dict:
    return plan_counts(collect(conn, mark))


# ---------------------------------------------------------------- 执行
def apply_plan(conn, plan: dict) -> dict:
    """按「先子后父」删；经费额度先按预占行回减，避免「单据没了额度还占着」。"""
    counts: dict[str, int] = {}

    def run(key: str, sql: str, ids: list[int]) -> None:
        if not ids:
            counts[key] = 0
            return
        holders = ",".join(["%s"] * len(ids))
        with conn.cursor() as cur:
            cur.execute(sql.format(holders=holders), ids)
            counts[key] = cur.rowcount

    # 1) 经费额度回减（RESERVED → reserved_amount，COMMITTED → committed_amount）
    for row in plan["fundReservations"]:
        status = str(row.get("status") or "").upper()
        project_id = row.get("project_id")
        if not project_id:
            continue
        if status == "RESERVED":
            with conn.cursor() as cur:
                cur.execute("update asset_fund_project set reserved_amount = greatest("
                            "reserved_amount - %s, 0) where project_id = %s",
                            (row.get("amount") or 0, project_id))
        elif status == "COMMITTED":
            amount = row.get("committed_amount")
            with conn.cursor() as cur:
                cur.execute("update asset_fund_project set committed_amount = greatest("
                            "committed_amount - %s, 0) where project_id = %s",
                            (row.get("amount") if amount is None else amount, project_id))

    # 2) 安全 → 盘点 → 处置 → 维修（都挂在设备/任务上）
    run("safetyIssueAttachments", "delete from asset_safety_issue_attachment where issue_id in ({holders})",
        _ids(plan["safetyIssueAttachments"], "issue_id"))
    run("safetyImpacts", "delete from asset_safety_impact where issue_id in ({holders})",
        _ids(plan["safetyImpacts"], "issue_id"))
    run("safetyIssueEvents", "delete from asset_safety_issue_event where event_id in ({holders})",
        _ids(plan["safetyIssueEvents"], "event_id"))
    run("safetyIssues", "delete from asset_safety_issue where issue_id in ({holders})",
        _ids(plan["safetyIssues"], "issue_id"))
    run("safetyChecks", "delete from asset_safety_check where check_id in ({holders})",
        _ids(plan["safetyChecks"], "check_id"))
    run("pendingLosses", "delete from asset_inventory_pending_loss where loss_id in ({holders})",
        _ids(plan["pendingLosses"], "loss_id"))
    run("inventoryDiscrepancies", "delete from asset_inventory_discrepancy where discrepancy_id in ({holders})",
        _ids(plan["inventoryDiscrepancies"], "discrepancy_id"))
    run("inventoryEvidence", "delete from asset_inventory_evidence where evidence_id in ({holders})",
        _ids(plan["inventoryEvidence"], "evidence_id"))
    run("inventoryDrift", "delete from asset_inventory_item_drift where drift_id in ({holders})",
        _ids(plan["inventoryDrift"], "drift_id"))
    run("inventoryItems", "delete from asset_inventory_item where item_id in ({holders})",
        _ids(plan["inventoryItems"], "item_id"))
    run("inventoryEvents", "delete from asset_inventory_event where event_id in ({holders})",
        _ids(plan["inventoryEvents"], "event_id"))
    run("inventoryTasks", "delete from asset_inventory_task where task_id in ({holders})",
        _ids(plan["inventoryTasks"], "task_id"))
    run("disposalHandovers", "delete from asset_disposal_handover where handover_id in ({holders})",
        _ids(plan["disposalHandovers"], "handover_id"))
    run("disposalEvents", "delete from asset_disposal_event where event_id in ({holders})",
        _ids(plan["disposalEvents"], "event_id"))
    run("disposalApprovalEvents", "delete from asset_approval_event where event_id in ({holders})",
        _ids(plan["disposalApprovalEvents"], "event_id"))
    run("disposalApprovalTasks", "delete from asset_approval_task where task_id in ({holders})",
        _ids(plan["disposalApprovalTasks"], "task_id"))
    run("disposalApprovalInstances",
        "delete from asset_approval_instance where instance_id in ({holders})",
        _ids(plan["disposalApprovalInstances"], "instance_id"))
    run("disposals", "delete from asset_disposal where disposal_id in ({holders})",
        _ids(plan["disposals"], "disposal_id"))
    run("maintenanceRecords", "delete from asset_maintenance_record where record_id in ({holders})",
        _ids(plan["maintenanceRecords"], "record_id"))
    run("maintenanceBudgets", "delete from asset_maintenance_budget_version where budget_id in ({holders})",
        _ids(plan["maintenanceBudgets"], "budget_id"))
    run("maintenanceOrders", "delete from asset_maintenance_order where order_id in ({holders})",
        _ids(plan["maintenanceOrders"], "order_id"))

    # 3) 使用类（占用/事件/借用/预约/限制/停用/授权/档案/配件）
    run("useEvents", "delete from asset_use_event where event_id in ({holders})",
        _ids(plan["useEvents"], "event_id"))
    run("occupancies", "delete from asset_device_occupancy where occupancy_id in ({holders})",
        _ids(plan["occupancies"], "occupancy_id"))
    run("loans", "delete from asset_loan where loan_id in ({holders})",
        _ids(plan["loans"], "loan_id"))
    run("reservations", "delete from asset_device_reservation where reservation_id in ({holders})",
        _ids(plan["reservations"], "reservation_id"))
    run("restrictions", "delete from asset_device_restriction where restriction_id in ({holders})",
        _ids(plan["restrictions"], "restriction_id"))
    run("holds", "delete from asset_device_hold where hold_id in ({holders})",
        _ids(plan["holds"], "hold_id"))
    run("grants", "delete from asset_device_access_grant where grant_id in ({holders})",
        _ids(plan["grants"], "grant_id"))
    run("documents", "delete from asset_device_document where document_id in ({holders})",
        _ids(plan["documents"], "document_id"))
    run("accessories", "delete from asset_device_accessory where accessory_id in ({holders})",
        _ids(plan["accessories"], "accessory_id"))
    run("custodyHistory", "delete from asset_device_custody where custody_id in ({holders})",
        _ids(plan["custodyHistory"], "custody_id"))

    # 4) 建账 / 财务 / 保管单
    run("registrationEvents", "delete from asset_registration_event where event_id in ({holders})",
        _ids(plan["registrationEvents"], "event_id"))
    run("financeRecords", "delete from asset_finance_record where record_id in ({holders})",
        _ids(plan["financeRecords"], "record_id"))
    run("custodyChanges", "delete from asset_custody_change where change_id in ({holders})",
        _ids(plan["custodyChanges"], "change_id"))
    run("registrations", "delete from asset_registration where registration_id in ({holders})",
        _ids(plan["registrations"], "registration_id"))
    run("candidates", "delete from asset_registration_candidate where candidate_id in ({holders})",
        _ids(plan["candidates"], "candidate_id"))

    # 5) 验收 / 单元 / 到货 / 合同 / 采购
    run("acceptanceOpinions", "delete from asset_acceptance_opinion where opinion_id in ({holders})",
        _ids(plan["acceptanceOpinions"], "opinion_id"))
    run("acceptanceMembers", "delete from asset_acceptance_member where acceptance_id in ({holders})",
        [int(row["acceptance_id"]) for row in plan["acceptanceMembers"]])
    run("acceptances", "delete from asset_device_acceptance where acceptance_id in ({holders})",
        _ids(plan["acceptances"], "acceptance_id"))
    run("receiptUnits", "delete from asset_receipt_unit where unit_id in ({holders})",
        _ids(plan["receiptUnits"], "unit_id"))
    run("receipts", "delete from asset_receipt where receipt_id in ({holders})",
        _ids(plan["receipts"], "receipt_id"))
    run("contractLines", "delete from asset_contract_line where line_id in ({holders})",
        _ids(plan["contractLines"], "line_id"))
    run("contracts", "delete from asset_contract where contract_id in ({holders})",
        _ids(plan["contracts"], "contract_id"))
    run("procurementEvents", "delete from asset_procurement_event where event_id in ({holders})",
        _ids(plan["procurementEvents"], "event_id"))
    run("procurements", "delete from asset_procurement where procurement_id in ({holders})",
        _ids(plan["procurements"], "procurement_id"))

    # 6) 审批链 / 购置
    run("approvalEvents", "delete from asset_approval_event where event_id in ({holders})",
        _ids(plan["approvalEvents"], "event_id"))
    run("approvalTasks", "delete from asset_approval_task where task_id in ({holders})",
        _ids(plan["approvalTasks"], "task_id"))
    run("approvalInstances", "delete from asset_approval_instance where instance_id in ({holders})",
        _ids(plan["approvalInstances"], "instance_id"))
    run("fundReservations", "delete from asset_fund_reservation where reservation_id in ({holders})",
        _ids(plan["fundReservations"], "reservation_id"))
    run("purchaseLines", "delete from asset_purchase_line where line_id in ({holders})",
        _ids(plan["purchaseLines"], "line_id"))
    run("purchaseVersions", "delete from asset_purchase_version where version_id in ({holders})",
        _ids(plan["purchaseVersions"], "version_id"))
    run("purchases", "delete from asset_purchase where purchase_id in ({holders})",
        _ids(plan["purchases"], "purchase_id"))

    # 7) 命令回执 → 设备（设备最后删：上面全按 device_id 反查过）
    run("commandReceipts", "delete from asset_command_receipt where receipt_id in ({holders})",
        _ids(plan["commandReceipts"], "receipt_id"))
    run("devices", "delete from asset_device where device_id in ({holders})",
        _ids(plan["devices"], "device_id"))
    return counts


# ---------------------------------------------------------------- 主流程
def run(mark: str, apply: bool, json_out: str | None, env: str = DEFAULT_ENV) -> dict:
    database = env_database(env)
    conn = sut_conn(env)
    try:
        plan = collect(conn, mark)
        before = plan_counts(plan)
        deleted = apply_plan(conn, plan) if apply else {}
        after = remaining(conn, mark) if apply else before
    finally:
        conn.close()

    payload = {
        "kind": "clean-worker-p12",
        "generatedAt": datetime.now().isoformat(timespec="seconds"),
        "mark": mark,
        # 清理落点：库名与环境都进证据，凭据只留在进程里
        "env": env,
        "database": database,
        "dryRun": not apply,
        "counts": before,
        "deleted": deleted if apply else None,
        "remaining": after,
        "remaining_total": sum(int(value) for value in after.values()),
        # 证据先落盘：只放 id/编号这类可复核的定位信息，不放凭证内容
        "sample": {key: value[:5] for key, value in plan.items() if value},
        "note": ("Worker 释放环境会整库恢复：真跑过的任务在 release 之后这里多半全是 0，"
                 "不代表没建过数据；要看建过什么请读任务证据里的终局 DB 断言。"),
    }
    target = Path(json_out) if json_out else (
        EVIDENCE / f"clean-p12-{env}-{mark}-{'apply' if apply else 'dryrun'}.json")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(payload, ensure_ascii=False, indent=2, default=str),
                      encoding="utf-8")
    payload["evidence"] = str(target)
    return payload


def main() -> None:
    parser = argparse.ArgumentParser(description="P12 Worker 夹具清理（默认 dry-run）")
    parser.add_argument("--mark", default=None, help="AI_AUTO_TEST_AREDESIGN_P12_<6 位>")
    parser.add_argument("--task-id", type=int, default=None, help="按平台任务 ID 反查 MARK")
    parser.add_argument("--env", default=DEFAULT_ENV,
                        help="目标环境 env_a|env_b|env_variant（默认 env_a；库名取 .local/env.json）")
    parser.add_argument("--apply", action="store_true", help="真的删除（默认只打印计划）")
    parser.add_argument("--json-out", default=None, help="把结果 JSON 写到指定路径")
    args = parser.parse_args()

    mark = args.mark or (mark_of_task(args.task_id) if args.task_id else None)
    if not mark:
        raise SystemExit("需要 --mark 或能反查出 MARK 的 --task-id")
    if not mark.startswith(MARK_PREFIX):
        raise SystemExit(f"MARK 前缀不是 {MARK_PREFIX}：{mark}（拒绝按未知前缀删数据）")

    # 只打印「在哪删」：库名与环境名不是凭据，但账号口令永远不打印。
    print(f"[env={args.env}] 目标库 {env_database(args.env)}", flush=True)
    payload = run(mark, args.apply, args.json_out, args.env)
    print(json.dumps(payload, ensure_ascii=False, indent=2, default=str))
    if payload["remaining_total"] and not args.apply:
        print(f"[dry-run] 计划删除 {payload['counts']}；真删请加 --apply")
    if payload["remaining_total"] and args.apply:
        raise SystemExit(f"清理后仍有残留：{payload['remaining']}")


if __name__ == "__main__":
    sys.exit(main())
