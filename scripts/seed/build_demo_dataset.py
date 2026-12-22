"""P12 演示数据重建 —— 确定性生成器（唯一入口）。

# 设计总览

目标库 **只有** `ry_asset_verify_20261122`（source_db）。`ry_asset_env_a/env_b/env_variant`
由快照派生，本脚本拒绝连接（`--db` 必须等于 `.local/env.json:source_db`）。

## 一、表清单与清空顺序

`demo_core.WIPE_ORDER` 固定 66 张 A 业务表（子表→父表），包括：
`asset_command_receipt / use_event / usage_record / device_occupancy / loan* / reservation /
maintenance* / plan / calibration* / transfer / custody* / inventory* / disposal* / safety* /
document / accessory* / approval* (instance/task/event/delegate) / purchase* / procurement* /
contract* / receipt* / acceptance* / registration* / finance_record / fund_reservation /
device_scrap(旧) / device / lab_member`。

**保留不动**：`sys_*`、`asset_college`、`asset_lab`（含 17/18 夹具实验室）、`asset_category`、
`asset_supplier`、`asset_fund_project`（只把 reserved/committed 归零后按预占行绝对重算）、
`asset_approval_policy`、`asset_business_grant*`、`asset_role_migration`、`asset_safety_item`、
`ai_are_*` 账号。

## 二、ID 分配（固定主键，重复执行不漂移）

| 对象 | 区间 |
|---|---|
| 购置申请 / 版本 / 明细 | 1001—1007 / 1101—1107 / 1201+ |
| 论证 / 成员 | 1301—1302 / 1311+ |
| 采购项目 / 合同 / 合同明细 | 2001—2004 / 2101—2103 / 2201+ |
| 到货 / 实物单元 | 3001—3003 / 3101—3106 |
| 验收 / 成员 / 检查项 | 4001—4007 / 4101+ / 4201+ |
| 建账候选 / 建账 / 事件 | 5001—5006 / 5101—5105 / 5201+ |
| 财务记录 | 6001—6011 |
| 经费预占 | 7001—7005 |
| 资产（新购 4 + 历史 44） | 8001—8004 / 8010—8053 |
| 占用 | 9001+ |
| 预约 / 借用 / 交接 / 归还验收 / 续借 | 10001+ / 11001+ / 11101+ / 11201+ / 11301+ |
| 维修 / 记录 / 费用版本 / 保养计划 / 任务 / 复核 / 执行 | 12001+ / 12101+ / 12201+ / 12301+ / 12401+ / 12501+ / 12601+ |
| 校准计划 / 记录 | 13001+ / 13101+ |
| 调拨 | 14001—14004 |
| 保管交接 / 保管历史 | 15001+ / 15101+ |
| 盘点任务 / 明细 / 漂移 / 差异 / 待办理损失 / 事件 / 证据 | 16001+ / 16101+ / 16201+ / 16301+ / 16401+ / 16501+ / 16601+ |
| 处置 / 事件 / 交接 | 17001—17004 / 17101+ / 17201+ |
| 安全检查 / 隐患 / 照片 / 事件 / 影响 | 18001+ / 18101+ / 18201+ / 18301+ / 18401+ |
| 档案 / 配件 / 配件事件 / 准入 / 成员 | 19001+ / 20001+ / 20101+ / 21001+ / 22001+ |
| 购置审批实例 / 任务 / 事件 | 23001—23007 / 23101+ / 23201+ |
| 调拨/处置审批实例 | 23301—23308，任务 23401+/23601+，事件 23501+/23701+ |
| 使用事件 / 使用记录 / 停用 | 24001+（按序） / 25001+ / 26001+ |

## 三、金额链（脚本内断言，不靠肉眼）

```text
购置明细之和 = 版本 total_amount = 申请 total_amount
合同 amount_total = 合同明细之和 ≤ 批准版本 total_amount
合同行 accepted/received ≤ 合同数量；到货单元数 = 到货单 quantity
建账 amount = base_amount（合同单价分摊）+ extra_amount（本次为 0）
资产 purchase_price = 建账 amount；财务 ASSET_POSTING = purchase_price
处置核销 WRITEOFF ≤ 资产原值；SCRAP 全链 WRITTEN_OFF 才 RETIRED
经费：reserved = Σ(RESERVED 行 amount)；committed = Σ(COMMITTED 行 committed_amount)
     合计 404999.99 ≤ 项目核准 2000000.00（核准额度为常量，留出验收余量）
```

## 四、状态机来源（每个状态都能回指契约）

* 购置/采购/合同/验收/建账：implementation-plan P2/P3/P4；
* 预约/借用/占用：P5；维修/保养/校准：P6；调拨：P7；盘点：P8；处置：P9；安全：P10；
* 档案/配件：P11（`secure/` 受控根 + TECH/SENSITIVE 两级访问）。

## 五、幂等

* 所有时间来自固定基准 `2026-12-01 09:00`（`demo_core.D/DD`），没有 `now()/today()`；
* 主键与文件名都由常量/哈希决定；
* 经费按预占行**绝对重算**，不是累加；
* 证据文件记录 `rowCounts / checksums / amounts / files.sha256 / contentDigest`，
  两次 `--confirm` 的这四组值必须完全一致（`demo_data_check.py` 断言）。

用法：

```text
.venv\\Scripts\\python.exe scripts/seed/build_demo_dataset.py            # dry-run（只计划，不写库）
.venv\\Scripts\\python.exe scripts/seed/build_demo_dataset.py --confirm  # 真写 source_db
.venv\\Scripts\\python.exe scripts/seed/build_demo_dataset.py --confirm --uploads .local/aredesign/demo-uploads
```
"""

from __future__ import annotations

import argparse
import hashlib
import json
import pathlib
import sys
from datetime import datetime, timezone

import demo_assets
import demo_files
import demo_ops
import demo_purchase
from demo_core import (
    BASE, DD, DEFAULT_UPLOADS, EVIDENCE_DIR, FUND_APPROVED, PK, SOURCE_DB,
    Context, Db, Master, apply_ops, fund_totals, load_env, run_signatures, wipe,
)

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

DESIGN_TABLES = "见 docs/sut-a-redesign/implementation-plan.md P2—P11 契约"

#: Worker 夹具设备（065/068 迁移的定义）。`WIPE_ORDER` 会删掉 asset_device，
#: 所以生成末尾按**同样定义 + 固定主键 + 固定时间**重建 —— 不直接跑 065/068 的 NOW()，
#: 否则两次 --confirm 的 create_time/自增 ID 会漂移，幂等校验必然失败。
#: 实验室 17/18 由迁移建立且不清空；这里只校验它们存在。
FIXTURE_LABS = {
    "P9": "AI_AUTO_TEST_AREDESIGN_P9_FIXTURE",
    "P10": "AI_AUTO_TEST_AREDESIGN_P10_FIXTURE",
}
FIXTURES = (
    dict(device_id=8061, lab_key="P9", asset_code="AI_AUTO_TEST_AREDESIGN_P9_FIXTURE_D01",
         device_name="AI_AUTO_TEST_AREDESIGN_P9_FIXTURE_D01 P9 处置设备",
         model="P9-FIX", location="AI-P9-FIX-01", status_reason="P9 Worker 夹具入库",
         create_by="migration-065"),
    dict(device_id=8062, lab_key="P9", asset_code="AI_AUTO_TEST_AREDESIGN_P9_FIXTURE_D02",
         device_name="AI_AUTO_TEST_AREDESIGN_P9_FIXTURE_D02 P9 借用损失设备",
         model="P9-FIX", location="AI-P9-FIX-02", status_reason="P9 Worker 夹具入库",
         create_by="migration-065"),
    dict(device_id=8063, lab_key="P10", asset_code="AI_AUTO_TEST_AREDESIGN_P10_FIXTURE_D01",
         device_name="AI_AUTO_TEST_AREDESIGN_P10_FIXTURE_D01 安全整改闭环设备",
         model="P10-FIX", location="AI-P10-FIX-01", status_reason="P10 Worker 夹具入库",
         create_by="migration-068"),
    dict(device_id=8064, lab_key="P10", asset_code="AI_AUTO_TEST_AREDESIGN_P10_FIXTURE_D02",
         device_name="AI_AUTO_TEST_AREDESIGN_P10_FIXTURE_D02 安全暂停借用设备",
         model="P10-FIX", location="AI-P10-FIX-02", status_reason="P10 Worker 夹具入库",
         create_by="migration-068"),
    dict(device_id=8065, lab_key="P10", asset_code="AI_AUTO_TEST_AREDESIGN_P10_FIXTURE_D03",
         device_name="AI_AUTO_TEST_AREDESIGN_P10_FIXTURE_D03 停用恢复边界设备",
         model="P10-FIX", location="AI-P10-FIX-03", status_reason="P10 Worker 夹具入库",
         create_by="migration-068"),
)
FIXTURE_TIME = datetime(2026, 11, 1, 9, 0, 0)


def insert_fixtures(db: Db) -> list[dict]:
    """重建 065/068 的 5 台 Worker 夹具（固定 ID/时间，幂等且不重复）。"""
    labs = {
        row["lab_code"]: row
        for row in db.select(
            "select lab_id, lab_code, manager_user_id from asset_lab "
            "where lab_code in (%s,%s) and del_flag='0'",
            (FIXTURE_LABS["P9"], FIXTURE_LABS["P10"]))
    }
    missing = [code for code in FIXTURE_LABS.values() if code not in labs]
    if missing:
        raise SystemExit(f"缺少夹具实验室 {missing}；先应用 065/068 的 asset_lab 部分")
    out = []
    for spec in FIXTURES:
        lab = labs[FIXTURE_LABS[spec["lab_key"]]]
        db.insert("asset_device", dict(
            device_id=spec["device_id"], asset_code=spec["asset_code"],
            device_name=spec["device_name"], category_id=1, model=spec["model"],
            serial_no=spec["asset_code"], lab_id=int(lab["lab_id"]), department_id=103,
            keeper_user_id=int(lab["manager_user_id"]), location=spec["location"],
            purchase_date=DD(2024, 1, 1), purchase_price="1000.00",
            device_status="IN_STOCK", source_type="LEGACY", source_unit_id=None,
            lifecycle_status="REGISTERED", service_status="READY", custody_status="RECEIVED",
            open_scope="UNIVERSITY", calibration_required=0, calibration_valid_until=None,
            version=0, status_reason=spec["status_reason"],
            remark=f"{FIXTURE_LABS[spec['lab_key']]} 专用夹具，可整批清理",
            create_by=spec["create_by"], create_time=FIXTURE_TIME,
            update_by=None, update_time=None, del_flag="0",
        ))
        out.append({"deviceId": spec["device_id"], "assetCode": spec["asset_code"],
                    "labId": int(lab["lab_id"]), "deviceStatus": "IN_STOCK"})
    return out


def build_context(db: Db) -> Context:
    ctx = Context(db, Master(db))
    purchase = demo_purchase.build(ctx)
    assets = demo_assets.build(ctx)
    ops = demo_ops.build(ctx)
    ctx.counters["purchase"] = purchase["finance_ids"]
    ctx.ref("files", "designTables", DESIGN_TABLES)
    ctx.ref("rows", "assets", assets)
    ctx.ref("rows", "ops", ops)
    return ctx


# --------------------------------------------------------------------------- 一致性校验


def validate_plan(ctx: Context) -> dict:
    """在内存阶段校验金额链/来源链/独立性；任何失败直接终止，不写库。"""
    tables: dict[str, list[dict]] = {}
    for table, row in ctx.ops:
        tables.setdefault(table, []).append(row)

    def by(table: str, key: str) -> dict:
        return {r[key]: r for r in tables.get(table, [])}

    purchases = by("asset_purchase", "purchase_id")
    versions = by("asset_purchase_version", "version_id")
    lines = tables.get("asset_purchase_line", [])
    contracts = by("asset_contract", "contract_id")
    contract_lines = tables.get("asset_contract_line", [])
    receipts = by("asset_receipt", "receipt_id")
    units = by("asset_receipt_unit", "unit_id")
    acceptances = by("asset_device_acceptance", "acceptance_id")
    candidates = by("asset_registration_candidate", "candidate_id")
    registrations = by("asset_registration", "registration_id")
    devices = by("asset_device", "device_id")
    funds = by("asset_fund_reservation", "reservation_id")
    occupancy = tables.get("asset_device_occupancy", [])
    approvals = by("asset_approval_instance", "instance_id")
    tasks = tables.get("asset_approval_task", [])
    documents = tables.get("asset_device_document", [])

    errors: list[str] = []

    def need(cond: bool, message: str) -> None:
        if not cond:
            errors.append(message)

    # 0) 列存在性 / NOT NULL 无默认值 —— 在 dry-run 就暴露，而不是 --confirm 才炸
    for table, row in ctx.ops:
        cols = ctx.db.columns(table)
        for name, meta in cols.items():
            if (meta["nullable"] == "NO" and meta["dflt"] is None
                    and "auto_increment" not in (meta["extra"] or "")
                    and name not in row):
                errors.append(f"{table} 缺少 NOT NULL 列 {name}")

    # 主键唯一
    seen: set[tuple[str, object]] = set()
    for table, row in ctx.ops:
        pk = PK.get(table)
        if not pk:
            continue
        key = (table, row[pk])
        if key in seen:
            errors.append(f"主键重复：{table}.{pk}={row[pk]}")
        seen.add(key)

    # 购置金额链
    for pid, p in purchases.items():
        version = versions[PV_OFFSET(pid)]
        own = [ln for ln in lines if ln["version_id"] == version["version_id"]]
        need(sum((ln["line_amount"] for ln in own), 0) == p["total_amount"],
             f"{p['purchase_code']} 明细和 != 申请总额")
        need(version["total_amount"] == p["total_amount"], f"{p['purchase_code']} 版本金额不一致")
        if p["status"] == "APPROVED":
            need(version["status"] == "APPROVED", f"{p['purchase_code']} 已批准但版本未批准")
            need(p["approved_version"] == 1, f"{p['purchase_code']} 缺少 approved_version")
        need((p["total_amount"] >= 100000) == bool(p["argument_required"]),
             f"{p['purchase_code']} 论证阈值标记错误")

    # 合同金额链
    for cid, c in contracts.items():
        own = [ln for ln in contract_lines if ln["contract_id"] == cid]
        need(sum((ln["line_amount"] for ln in own), 0) == c["amount_total"],
             f"合同 {c['contract_no']} 明细和 != 合同额")
        procurement = next((r for r in tables["asset_procurement"]
                            if r["procurement_id"] == c["procurement_id"]), None)
        need(procurement is not None, f"合同 {c['contract_no']} 找不到采购项目")
        version = versions[procurement["purchase_version_id"]]
        need(c["amount_total"] <= version["total_amount"],
             f"合同 {c['contract_no']} 超过批准金额")

    # 到货 / 单元
    for rid, receipt in receipts.items():
        own = [u for u in units.values() if u["receipt_id"] == rid]
        need(len(own) == receipt["quantity"], f"到货单 {receipt['receipt_code']} 单元数 != 数量")
        line = next(ln for ln in contract_lines if ln["line_id"] == receipt["contract_line_id"])
        need(len(own) <= line["quantity"], f"到货单 {receipt['receipt_code']} 超合同数量")
    for uid, unit in units.items():
        need(unit["contract_id"] in contracts, f"单元 {uid} 合同不存在")
        if unit["status"] == "ACCEPTED":
            need(any(a["source_unit_id"] == uid and a["acceptance_status"] == "PASSED"
                     for a in acceptances.values()), f"单元 {uid} ACCEPTED 但没有通过验收")

    # 候选 / 建账 / 资产 / 财务
    postings = [r for r in tables.get("asset_finance_record", []) if r["record_kind"] == "ASSET_POSTING"]
    for cid, cand in candidates.items():
        if cand["status"] == "REGISTERED":
            reg = next((r for r in registrations.values() if r["candidate_id"] == cid), None)
            need(reg is not None, f"候选 {cid} 已建账但没有建账单")
            need(cand["device_id"] in devices, f"候选 {cid} 回填设备不存在")
    for rid, reg in registrations.items():
        need(reg["amount"] == reg["base_amount"] + reg["extra_amount"], f"建账单 {reg['registration_code']} 金额分解不符")
        if reg["status"] == "CONFIRMED":
            need(reg["device_id"] in devices, f"建账单 {reg['registration_code']} 无资产")
            device = devices[reg["device_id"]]
            need(device["purchase_price"] == reg["amount"], f"资产 {device['asset_code']} 原值 != 建账金额")
            need(any(p["device_id"] == reg["device_id"] and p["amount"] == device["purchase_price"]
                     and p["status"] == "CONFIRMED" for p in postings),
                 f"资产 {device['asset_code']} 缺少已确认 ASSET_POSTING")
        else:
            need(reg["device_id"] is None, f"未生效建账单 {reg['registration_code']} 不应有资产")

    # 经费
    reserved = sum((r["amount"] for r in funds.values() if r["status"] == "RESERVED"), 0)
    committed = sum((r["committed_amount"] for r in funds.values() if r["status"] == "COMMITTED"), 0)
    need(reserved + committed <= FUND_APPROVED,
         "经费预占+承诺超过核准额度")

    # 占用 ↔ 来源
    loan_status = {r["loan_id"]: r["loan_status"] for r in tables.get("asset_loan", [])}
    res_status = {r["reservation_id"]: r["reservation_status"]
                  for r in tables.get("asset_device_reservation", [])}
    order_status = {r["order_id"]: r["maintenance_status"]
                    for r in tables.get("asset_maintenance_order", [])}
    transfer_status = {r["transfer_id"]: r["transfer_status"]
                       for r in tables.get("asset_device_transfer", [])}
    usage_status = {r["usage_id"]: r["status"] for r in tables.get("asset_usage_record", [])}
    for o in occupancy:
        st, sid, status = o["source_type"], o["source_id"], o["occupancy_status"]
        if st == "LOAN":
            need(sid in loan_status, f"占用 {o['occupancy_id']} 借用来源不存在")
            expect_active = loan_status.get(sid) in (
                "APPROVED", "HANDOVER_PENDING", "BORROWED", "RETURN_PENDING")
        elif st == "RESERVATION":
            need(sid in res_status, f"占用 {o['occupancy_id']} 预约来源不存在")
            expect_active = res_status.get(sid) == "APPROVED"
        elif st == "MAINTENANCE":
            need(sid in order_status, f"占用 {o['occupancy_id']} 维修来源不存在")
            expect_active = order_status.get(sid) in ("WAIT_ACCEPTANCE", "ASSIGNED", "IN_PROGRESS")
        elif st == "TRANSFER":
            need(sid in transfer_status, f"占用 {o['occupancy_id']} 调拨来源不存在")
            expect_active = transfer_status.get(sid) == "RETURN_PENDING"
        elif st == "USAGE":
            need(sid in usage_status, f"占用 {o['occupancy_id']} 使用来源不存在")
            expect_active = usage_status.get(sid) == "IN_PROGRESS"
        else:
            errors.append(f"未知占用来源 {st}")
            continue
        need((status == "ACTIVE") == expect_active,
             f"占用 {o['occupancy_id']} 状态 {status} 与来源 {st}#{sid} 不匹配")
        need(status == "ACTIVE" or o["release_seq"] == o["occupancy_id"],
             f"占用 {o['occupancy_id']} 释放后 release_seq 未写入自身 ID")

    # 审批独立性 + 待办指派
    for iid, inst in approvals.items():
        own = [t for t in tasks if t["instance_id"] == iid]
        need(len(own) == inst["node_count"], f"实例 {iid} 任务数与 node_count 不符")
        decided = [t for t in own if t["decided_by"]]
        actors = [t["decided_by"] for t in decided]
        need(len(actors) == len(set(actors)), f"实例 {iid} 已完成节点审批人有重复")
        business = inst["business_type"]
        if business == "PURCHASE":
            applicant = purchases[inst["business_id"]]["applicant_user_id"]
        elif business == "TRANSFER":
            applicant = next(r["applicant_user_id"] for r in tables["asset_device_transfer"]
                             if r["transfer_id"] == inst["business_id"])
        elif business == "LOAN":
            # A19：校外单 borrower_user_id 记的是校内经办（校外借用人没有账号）
            applicant = next(r["borrower_user_id"] for r in tables["asset_loan"]
                             if r["loan_id"] == inst["business_id"])
        else:
            applicant = next(r["applicant_user_id"] for r in tables["asset_disposal"]
                             if r["disposal_id"] == inst["business_id"])
        need(applicant not in actors, f"实例 {iid} 出现申请人自审")
        for t in own:
            if t["status"] == "PENDING":
                need(t["assignee_user_id"] is not None or t["required_role"],
                     f"实例 {iid} 待办节点无责任人")
        need(inst["current_node_index"] < inst["node_count"], f"实例 {iid} 当前节点越界")

    # 设备与档案
    need(40 <= len(devices) <= 60, f"设备数量 {len(devices)} 不在 40—60")
    manual = {}
    for d in documents:
        if d["document_type"] == "MANUAL":
            manual.setdefault(d["device_id"], 0)
            manual[d["device_id"]] += 1
    for dev in devices:
        need(manual.get(dev, 0) >= 1, f"设备 {dev} 缺少 MANUAL 档案")
    need(len({d["storage_path"] for d in documents}) == len(documents), "档案 storage_path 有重复")
    need(len(ctx.files) == len(documents) + len(tables.get("asset_safety_issue_attachment", []))
         + len(tables.get("asset_inventory_evidence", [])), "文件数与 DB 行数不一致")

    if errors:
        raise SystemExit("一致性校验失败：\n- " + "\n- ".join(errors))

    return {
        "devices": len(devices),
        "purchases": len(purchases),
        "contracts": len(contracts),
        "registrations": len(registrations),
        "occupancy": len(occupancy),
        "approvalTasks": len(tasks),
        "documents": len(documents),
        "files": len(ctx.files),
        "fundReserved": str(reserved),
        "fundCommitted": str(committed),
    }


def PV_OFFSET(pid: int) -> int:
    return 1101 + (pid - 1001)


def content_digest(ctx: Context) -> str:
    """内存内容的确定性摘要（与数据库/字符集无关，两次生成必须相等）。"""
    rows = []
    for table, row in ctx.ops:
        payload = json.dumps(row, ensure_ascii=False, sort_keys=True,
                             default=lambda v: format(v, "f") if hasattr(v, "quantize")
                             else v.isoformat() if hasattr(v, "isoformat") else str(v))
        rows.append(f"{table}\t{payload}")
    return hashlib.sha256("\n".join(rows).encode("utf-8")).hexdigest()


# --------------------------------------------------------------------------- 落库


def apply_dataset(db: Db, ctx: Context, uploads: pathlib.Path) -> dict:
    removed = wipe(db)
    apply_ops(ctx)

    fund = fund_totals(db)
    # 项目 1 只改三列：approved_amount 固定常量，reserved/committed 按预占行绝对重算。
    db.exec(
        "update asset_fund_project set approved_amount=%s, reserved_amount=%s, "
        "committed_amount=%s where project_id=1",
        (FUND_APPROVED, fund["reservation_reserved"], fund["reservation_committed"]))
    fixtures = insert_fixtures(db)
    db.commit()

    write = demo_files.write_files(uploads, ctx.files, clean=True)
    return {"removed": removed, "write": write, "fixtures": fixtures}


def verify_files(db: Db, uploads: pathlib.Path) -> dict:
    rows = db.select(
        """select storage_path, file_size, file_hash from asset_device_document
           union all select storage_path, file_size, file_hash from asset_safety_issue_attachment
           union all select storage_path, file_size, file_hash from asset_inventory_evidence""")
    return demo_files.verify_files(uploads, rows)


# --------------------------------------------------------------------------- 主流程


def main() -> int:
    parser = argparse.ArgumentParser(description="A 系统 P12 演示数据重建（默认 dry-run）")
    parser.add_argument("--db", default=SOURCE_DB, help="目标库；只允许 source_db")
    parser.add_argument("--uploads", default=str(DEFAULT_UPLOADS),
                        help="业务文件根（默认 .local/aredesign/demo-uploads）")
    parser.add_argument("--confirm", action="store_true", help="真正清空并写入 source_db")
    parser.add_argument("--evidence-dir", default=str(EVIDENCE_DIR))
    args = parser.parse_args()

    env = load_env()
    if args.db != SOURCE_DB or env.get("source_db") != SOURCE_DB:
        raise SystemExit(f"拒绝执行：只允许 {SOURCE_DB}（收到 {args.db}）")

    uploads = pathlib.Path(args.uploads).expanduser().resolve()
    db = Db(env)
    try:
        ctx = build_context(db)
        summary = validate_plan(ctx)
        plan = ctx.plan_counts()
        file_manifest = demo_files.manifest(ctx.files)

        print(json.dumps({
            "mode": "apply" if args.confirm else "dry-run",
            "db": db.dbname,
            "uploads": str(uploads),
            "baseTime": BASE.isoformat(sep=" "),
            "rowPlan": plan,
            "rowTotal": sum(plan.values()),
            "files": file_manifest,
            "amounts": summary,
            "contentDigest": content_digest(ctx),
            "scenarios": len(ctx.scenarios),
        }, ensure_ascii=False, indent=2))

        if not args.confirm:
            print("\n这是 dry-run：没有写库、没有落盘。确认后加 --confirm。")
            return 0

        result = apply_dataset(db, ctx, uploads)
        verify = verify_files(db, uploads)
        if verify["missing"] or verify["mismatch"] or verify["publicNamespaceFiles"]:
            db.rollback()
            raise SystemExit(f"文件核对失败：{json.dumps(verify, ensure_ascii=False)}")

        row_counts = {t: db.count(t) for t in plan}
        signatures = run_signatures(db)
        amounts = fund_totals(db)
        evidence = {
            "generatedAt": datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds"),
            "baseTime": BASE.isoformat(sep=" "),
            "db": db.dbname,
            "uploads": str(uploads),
            "contentDigest": content_digest(ctx),
            "rowCounts": row_counts,
            "rowPlan": plan,
            "checksums": signatures,
            "amounts": amounts,
            "files": file_manifest,
            "fileVerify": {"rows": verify["rows"],
                           "publicNamespaceFiles": verify["publicNamespaceFiles"]},
            "removed": result["removed"],
            "write": result["write"],
            "refs": ctx.refs,
            "scenarios": ctx.scenarios,
            "summary": summary,
            "fixtures": result["fixtures"],
            "deviceCounts": {
                "demo": sum(1 for t, r in ctx.ops if t == "asset_device"),
                "fixtures": len(result["fixtures"]),
                "total": db.count("asset_device"),
            },
        }
        evidence_dir = pathlib.Path(args.evidence_dir)
        evidence_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        path = evidence_dir / f"demo-seed-{stamp}.json"
        path.write_text(json.dumps(evidence, ensure_ascii=False, indent=2), encoding="utf-8")

        print("\n写入完成：")
        print(json.dumps({"rowTotal": sum(row_counts.values()),
                          "files": file_manifest,
                          "amounts": amounts,
                          "deviceCounts": evidence["deviceCounts"],
                          "fixtures": evidence["fixtures"],
                          "contentDigest": evidence["contentDigest"],
                          "evidence": str(path)}, ensure_ascii=False, indent=2))
        return 0
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


if __name__ == "__main__":
    sys.exit(main())

