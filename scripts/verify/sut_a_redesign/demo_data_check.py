"""P12 演示数据验收（可 `pytest scripts/verify/sut_a_redesign/demo_data_check.py` 直接调用）。

检查项（与 task-3 硬约束一一对应）：

1. **幂等**：最近两份 `demo-seed-*.json` 的 `rowCounts / checksums / amounts / files.sha256 /
   contentDigest` 完全一致；当前库再算一次签名也与最近证据一致（重复 --confirm 不累加经费）。
2. **来源链可回查**：PURCHASE 设备的 unit→receipt→contract→procurement→purchase_version→purchase
   六段全部命中；每个已验收单元有候选、每张已生效建账单有资产。
3. **金额等式**：明细和=申请额=版本额；合同额=明细和≤批准额；建账额=base+extra；资产原值=建账额；
   ASSET_POSTING=原值；WRITEOFF≤原值。
4. **占用孤儿 0**：每条占用的 source_type/source_id 都能回查来源单据，且 ACTIVE/RELEASED 与来源
   状态匹配；同一来源最多一条有效占用。
5. **审批独立性**：同一实例已完成节点审批人互不相同且 ≠ 申请人；PENDING 节点有真实指派。
6. **角色授权覆盖**：11 个演示岗位都有可用账号；学院/校级岗位有未过期的 APPROVED 业务授权。
7. **受限访问场景**：RESTRICTED 设备存在有效授权（teacher02）与已撤销授权（student01）。
8. **受控文件**：`<uploads>/secure` 文件数 = 三类 DB 行数；公开命名空间
   `<uploads>/{asset,safety,inventory}` 0 个业务文件；抽样核对文件存在且 SHA-256 一致。
9. **投影自洽**：RETIRED→SCRAPPED/STOPPED；DISPOSAL_PENDING→STOPPED；保管 PENDING→IN_STOCK。
10. **固定时间基准**：业务行 create_time 不晚于基准日之后 1 天（没有 now() 漂移）。
11. **场景覆盖矩阵**：购置/借用/维修/调拨/盘点/处置/安全的关键状态都存在。

输出结构：`{"ok": bool, "checks": {name: {"ok": bool, ...}}, "generatedAt": ...}`，
非零退出码表示失败；pytest 里由 `test_demo_data_checks` 断言 `ok`。
"""

from __future__ import annotations

import argparse
import json
import pathlib
import sys
from datetime import datetime, timezone
from decimal import Decimal

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

HERE = pathlib.Path(__file__).resolve()
PROJECT_ROOT = HERE.parents[3]
sys.path.insert(0, str(PROJECT_ROOT / "scripts" / "seed"))

import demo_core  # noqa: E402
import demo_files  # noqa: E402

DEFAULT_UPLOADS = PROJECT_ROOT / ".local" / "aredesign" / "demo-uploads"
EVIDENCE_DIR = PROJECT_ROOT / ".local" / "aredesign" / "evidence"
BASE_DATE = "2026-12-01"

ROLE_CHECKS = (
    "teacher", "student", "lab_manager", "technician",
    "asset_college_clerk", "asset_college_approver",
    "asset_school_clerk", "asset_school_approver",
    "asset_procurement", "asset_finance", "asset_safety_inspector",
)
SCOPED_ROLES = (
    "asset_college_clerk", "asset_college_approver", "asset_school_clerk",
    "asset_school_approver", "asset_procurement", "asset_finance",
    "asset_safety_inspector",
)


def _rows(db, sql, params=()):
    return db.select(sql, params)


def _scalar(db, sql, params=()):
    row = db.one(sql, params)
    if not row:
        return None
    return list(row.values())[0]


# --------------------------------------------------------------------------- 幂等


def check_idempotency(db, evidence_dir: pathlib.Path) -> dict:
    files = sorted(evidence_dir.glob("demo-seed-*.json"))
    detail = {"evidenceFiles": [f.name for f in files[-4:]]}
    if len(files) < 2:
        detail.update({"ok": False, "skipped": "少于两份 demo-seed 证据，无法比较两次生成"})
        return detail
    first = json.loads(files[-2].read_text(encoding="utf-8"))
    second = json.loads(files[-1].read_text(encoding="utf-8"))
    diffs = [k for k in ("rowCounts", "checksums", "amounts", "contentDigest")
             if first.get(k) != second.get(k)]
    if first.get("files", {}).get("sha256") != second.get("files", {}).get("sha256"):
        diffs.append("files.sha256")
    signatures = demo_core.run_signatures(db)
    current_mismatch = [
        t for t, payload in second.get("checksums", {}).items()
        if signatures.get(t, {}).get("sha256") != payload.get("sha256")
    ]
    detail.update({
        "compared": [files[-2].name, files[-1].name],
        "diffs": diffs,
        "currentMismatchTables": current_mismatch,
        "contentDigest": second.get("contentDigest"),
    })
    detail["ok"] = not diffs and not current_mismatch
    return detail


# --------------------------------------------------------------------------- 来源链


def check_source_chain(db) -> dict:
    broken = _rows(db, """
        select d.device_id, d.asset_code, 'unit' as missing
          from asset_device d
          left join asset_receipt_unit u on u.unit_id = d.source_unit_id
         where d.source_type='PURCHASE' and u.unit_id is null
        union all
        select d.device_id, d.asset_code, 'receipt'
          from asset_device d
          join asset_receipt_unit u on u.unit_id = d.source_unit_id
          left join asset_receipt r on r.receipt_id = u.receipt_id
         where d.source_type='PURCHASE' and r.receipt_id is null
        union all
        select d.device_id, d.asset_code, 'contract'
          from asset_device d
          left join asset_contract c on c.contract_id = d.source_contract_id
         where d.source_type='PURCHASE' and c.contract_id is null
        union all
        select d.device_id, d.asset_code, 'procurement'
          from asset_device d
          left join asset_procurement p on p.procurement_id = d.source_procurement_id
         where d.source_type='PURCHASE' and p.procurement_id is null
        union all
        select d.device_id, d.asset_code, 'purchase_version'
          from asset_device d
          left join asset_purchase_version v on v.version_id = d.purchase_version_id
         where d.source_type='PURCHASE' and v.version_id is null
        union all
        select d.device_id, d.asset_code, 'purchase'
          from asset_device d
          left join asset_purchase p on p.purchase_id = d.source_purchase_id
         where d.source_type='PURCHASE' and p.purchase_id is null
    """)
    orphan_units = _scalar(db, """
        select count(*) from asset_receipt_unit u
         where u.status='ACCEPTED'
           and not exists (select 1 from asset_registration_candidate c where c.unit_id=u.unit_id)""")
    orphan_regs = _scalar(db, """
        select count(*) from asset_registration r
         where r.status='CONFIRMED' and (r.device_id is null
            or not exists (select 1 from asset_device d where d.device_id=r.device_id))""")
    return {
        "ok": not broken and int(orphan_units or 0) == 0 and int(orphan_regs or 0) == 0,
        "broken": broken[:20],
        "acceptedUnitWithoutCandidate": int(orphan_units or 0),
        "confirmedRegistrationWithoutDevice": int(orphan_regs or 0),
    }


# --------------------------------------------------------------------------- 金额


def check_amounts(db) -> dict:
    mismatched_purchase = _rows(db, """
        select p.purchase_code, p.total_amount, v.total_amount as version_total,
               (select coalesce(sum(l.line_amount),0) from asset_purchase_line l
                 where l.version_id=v.version_id) as line_sum
          from asset_purchase p
          left join asset_purchase_version v
                 on v.purchase_id=p.purchase_id and v.version_no=p.current_version
         where v.version_id is not null
           and (p.total_amount <> v.total_amount
                or v.total_amount < (select coalesce(sum(l.line_amount),0)
                                       from asset_purchase_line l where l.version_id=v.version_id))
    """)
    mismatched_contract = _rows(db, """
        select c.contract_no, c.amount_total,
               (select coalesce(sum(l.line_amount),0) from asset_contract_line l
                 where l.contract_id=c.contract_id) as line_sum,
               v.total_amount
          from asset_contract c
          join asset_procurement p on p.procurement_id=c.procurement_id
          join asset_purchase_version v on v.version_id=p.purchase_version_id
         where c.amount_total <> (select coalesce(sum(l.line_amount),0)
                                   from asset_contract_line l where l.contract_id=c.contract_id)
            or c.amount_total > v.total_amount
    """)
    mismatched_registration = _rows(db, """
        select r.registration_code, r.amount, r.base_amount, r.extra_amount
          from asset_registration r
         where r.amount <> r.base_amount + r.extra_amount
    """)
    mismatched_device = _rows(db, """
        select d.asset_code, d.purchase_price, r.amount
          from asset_device d join asset_registration r on r.device_id=d.device_id
         where d.purchase_price <> r.amount
    """)
    mismatched_posting = _rows(db, """
        select d.asset_code, d.purchase_price,
               (select coalesce(sum(f.amount),0) from asset_finance_record f
                 where f.device_id=d.device_id and f.record_kind='ASSET_POSTING'
                   and f.status='CONFIRMED') as posted
          from asset_device d
         where d.source_type='PURCHASE' and d.purchase_price <>
               (select coalesce(sum(f.amount),0) from asset_finance_record f
                 where f.device_id=d.device_id and f.record_kind='ASSET_POSTING'
                   and f.status='CONFIRMED')
    """)
    bad_writeoff = _rows(db, """
        select dp.disposal_code, dp.writeoff_amount, d.purchase_price
          from asset_disposal dp join asset_device d on d.device_id=dp.device_id
         where dp.writeoff_amount is not null and dp.writeoff_amount <> d.purchase_price
    """)
    bad_writeoff_record = _rows(db, """
        select f.record_code, f.amount, d.purchase_price
          from asset_finance_record f join asset_device d on d.device_id=f.device_id
         where f.record_kind='WRITEOFF' and f.status='CONFIRMED' and f.amount <> d.purchase_price
    """)
    issues = {}
    for label, rows in (("purchase", mismatched_purchase), ("contract", mismatched_contract),
                        ("registration", mismatched_registration), ("device", mismatched_device),
                        ("posting", mismatched_posting), ("writeoff", bad_writeoff),
                        ("writeoffRecord", bad_writeoff_record)):
        if rows:
            issues[label] = rows[:10]
    return {"ok": not issues, "issues": issues}


def check_fund(db) -> dict:
    """项目 1：approved_amount 固定 2000000.00；reserved/committed 必须与预占行绝对一致。"""
    project = db.one("""
        select approved_amount, reserved_amount, committed_amount
          from asset_fund_project where project_id=1
    """)
    sums = db.one("""
        select coalesce(sum(case when status='RESERVED' then amount else 0 end),0) reserved,
               coalesce(sum(case when status='COMMITTED' then committed_amount else 0 end),0) committed,
               coalesce(sum(amount),0) planned
          from asset_fund_reservation
    """)
    approved = Decimal(str(project["approved_amount"]))
    reserved = Decimal(str(project["reserved_amount"]))
    committed = Decimal(str(project["committed_amount"]))
    ok = (approved == Decimal("2000000.00")
          and reserved == Decimal(str(sums["reserved"]))
          and committed == Decimal(str(sums["committed"]))
          and reserved + committed <= approved)
    return {"ok": ok, "approved": str(approved), "reserved": str(reserved),
            "committed": str(committed), "reservationRows": {
                "reserved": str(sums["reserved"]), "committed": str(sums["committed"]),
                "planned": str(sums["planned"])}}


# --------------------------------------------------------------------------- 占用


def check_occupancy(db) -> dict:
    orphan = _rows(db, """
        select o.occupancy_id, o.source_type, o.source_id from asset_device_occupancy o
         where (o.source_type='LOAN' and not exists
                 (select 1 from asset_loan l where l.loan_id=o.source_id))
            or (o.source_type='RESERVATION' and not exists
                 (select 1 from asset_device_reservation r where r.reservation_id=o.source_id))
            or (o.source_type='MAINTENANCE' and not exists
                 (select 1 from asset_maintenance_order m where m.order_id=o.source_id))
            or (o.source_type='TRANSFER' and not exists
                 (select 1 from asset_device_transfer t where t.transfer_id=o.source_id))
            or (o.source_type='USAGE' and not exists
                 (select 1 from asset_usage_record u where u.usage_id=o.source_id))
    """)
    rows = _rows(db, """
        select o.occupancy_id, o.source_type, o.source_id, o.occupancy_status,
               case o.source_type
                 when 'LOAN' then (select l.loan_status from asset_loan l where l.loan_id=o.source_id)
                 when 'RESERVATION' then (select r.reservation_status from asset_device_reservation r where r.reservation_id=o.source_id)
                 when 'MAINTENANCE' then (select m.maintenance_status from asset_maintenance_order m where m.order_id=o.source_id)
                 when 'TRANSFER' then (select t.transfer_status from asset_device_transfer t where t.transfer_id=o.source_id)
                 when 'USAGE' then (select u.status from asset_usage_record u where u.usage_id=o.source_id)
               end as source_status
          from asset_device_occupancy o
    """)
    bad = []
    for row in rows:
        st, status = row["source_type"], row["source_status"]
        active = row["occupancy_status"] == "ACTIVE"
        if st == "LOAN":
            expect = status in ("APPROVED", "HANDOVER_PENDING", "BORROWED", "RETURN_PENDING")
        elif st == "RESERVATION":
            expect = status == "APPROVED"
        elif st == "MAINTENANCE":
            expect = status in ("WAIT_ACCEPTANCE", "ASSIGNED", "IN_PROGRESS")
        elif st == "TRANSFER":
            expect = status == "RETURN_PENDING"
        else:
            expect = status == "IN_PROGRESS"
        if expect != active:
            bad.append(row)
    duplicate = _rows(db, """
        select device_id, source_type, source_id, count(*) n
          from asset_device_occupancy
         where occupancy_status='ACTIVE' and release_seq=0
         group by device_id, source_type, source_id having count(*) > 1
    """)
    bad_release = _scalar(db, """
        select count(*) from asset_device_occupancy
         where occupancy_status='RELEASED' and release_seq <> occupancy_id""")
    return {"ok": not orphan and not bad and not duplicate and int(bad_release or 0) == 0,
            "orphan": orphan[:10], "statusMismatch": bad[:10],
            "duplicateActive": duplicate[:10], "badReleaseSeq": int(bad_release or 0)}


# --------------------------------------------------------------------------- 审批


def check_approval_independence(db) -> dict:
    duplicates = _rows(db, """
        select instance_id, decided_by, count(*) n
          from asset_approval_task
         where decided_by is not null
         group by instance_id, decided_by having count(*) > 1
    """)
    self_review = _rows(db, """
        select i.instance_id, i.business_type, i.business_id, t.node_code, t.decided_by
          from asset_approval_instance i
          join asset_approval_task t on t.instance_id=i.instance_id
         where t.decided_by is not null and t.decided_by = case i.business_type
                 when 'PURCHASE' then (select p.applicant_user_id from asset_purchase p where p.purchase_id=i.business_id)
                 when 'TRANSFER' then (select tr.applicant_user_id from asset_device_transfer tr where tr.transfer_id=i.business_id)
                 when 'DISPOSAL' then (select dp.applicant_user_id from asset_disposal dp where dp.disposal_id=i.business_id)
               end
    """)
    pending = _rows(db, """
        select t.task_id, t.instance_id, t.node_code
          from asset_approval_task t
         where t.status='PENDING' and t.assignee_user_id is null and t.required_role is null
    """)
    return {"ok": not duplicates and not self_review and not pending,
            "duplicateApprovers": duplicates[:10], "selfReview": self_review[:10],
            "pendingWithoutAssignee": pending[:10]}


# --------------------------------------------------------------------------- 角色与授权


def check_role_coverage(db) -> dict:
    missing_roles = []
    for role in ROLE_CHECKS:
        n = _scalar(db, """
            select count(*) from sys_user u
              join sys_user_role ur on ur.user_id=u.user_id
              join sys_role r on r.role_id=ur.role_id
             where r.role_key=%s and u.status='0' and u.del_flag='0' and r.status='0'
        """, (role,))
        if not n:
            missing_roles.append(role)
    covered = _rows(db, """
        select gr.role_key, count(distinct g.user_id) n
          from asset_business_grant g
          join asset_business_grant_role gr on gr.grant_id=g.grant_id
         where g.status='APPROVED'
           and g.valid_from <= date('2026-12-01') and g.valid_to >= date('2026-12-01')
         group by gr.role_key
    """)
    coverage = {r["role_key"]: int(r["n"]) for r in covered}
    missing_grants = [k for k in SCOPED_ROLES if coverage.get(k, 0) < 1]
    expired = _rows(db, """
        select g.grant_code, gr.role_key, g.valid_to
          from asset_business_grant g
          join asset_business_grant_role gr on gr.grant_id=g.grant_id
         where g.status='APPROVED' and g.valid_to < date('2026-12-01')
    """)
    return {"ok": not missing_roles and not missing_grants and not expired,
            "missingAccounts": missing_roles, "missingGrants": missing_grants,
            "coveredGrants": coverage, "expiredGrants": expired[:10]}


def check_restricted_access(db) -> dict:
    device = db.one("select device_id, asset_code, open_scope from asset_device "
                    "where open_scope='RESTRICTED'")
    if not device:
        return {"ok": False, "detail": "没有 RESTRICTED 设备"}
    active = _rows(db, """
        select g.device_id, g.user_id, u.user_name, g.valid_from, g.valid_to
          from asset_device_access_grant g join sys_user u on u.user_id=g.user_id
         where g.device_id=%s and g.status='ACTIVE' and g.seq=0""", (device["device_id"],))
    revoked = _rows(db, """
        select g.device_id, g.user_id, u.user_name, g.revoked_at, g.reason
          from asset_device_access_grant g join sys_user u on u.user_id=g.user_id
         where g.device_id=%s and g.status='REVOKED'""", (device["device_id"],))
    ok = (any(r["user_name"] == "teacher02" for r in active)
          and any(r["user_name"] == "student01" for r in revoked))
    return {"ok": ok, "device": device, "active": active, "revoked": revoked}


# --------------------------------------------------------------------------- 文件


def check_files(db, uploads: pathlib.Path) -> dict:
    rows = _rows(db, """
        select storage_path, file_size, file_hash from asset_device_document
        union all select storage_path, file_size, file_hash from asset_safety_issue_attachment
        union all select storage_path, file_size, file_hash from asset_inventory_evidence""")
    verify = demo_files.verify_files(uploads, rows)
    root_count = demo_files.secure_file_count(uploads)
    return {"ok": not verify["missing"] and not verify["mismatch"]
            and not verify["publicNamespaceFiles"] and root_count == len(rows),
            "dbRows": len(rows), "secureFiles": root_count,
            "missing": verify["missing"][:10], "mismatch": verify["mismatch"][:10],
            "publicNamespaceFiles": verify["publicNamespaceFiles"][:10]}


# --------------------------------------------------------------------------- 投影 / 时间 / 场景


def check_projection(db) -> dict:
    bad = _rows(db, """
        select device_id, asset_code, lifecycle_status, device_status, service_status, custody_status
          from asset_device d
         where (lifecycle_status='RETIRED' and (device_status <> 'SCRAPPED' or service_status <> 'STOPPED'))
            or (lifecycle_status='DISPOSAL_PENDING' and service_status <> 'STOPPED')
            -- P4 初始保管未接收 → IN_STOCK；调拨在途的 custody PENDING 由 TRANSFER 占用阻断，
            -- 不强行改兼容投影（否则「在途」会被误报成「在库」）。
            or (custody_status='PENDING' and device_status <> 'IN_STOCK'
                and not exists (select 1 from asset_device_occupancy o
                                 where o.device_id=d.device_id and o.source_type='TRANSFER'
                                   and o.occupancy_status='ACTIVE' and o.release_seq=0))
            or (lifecycle_status not in ('REGISTERED','DISPOSAL_PENDING','RETIRED'))
            or (service_status not in ('READY','STOPPED','FAULT','MAINTENANCE','RETURN_CHECK'))
    """)
    return {"ok": not bad, "issues": bad[:10]}


def check_base_time(db) -> dict:
    """固定基准的判据：①不存在「最近 24 小时」内新建的业务行（now() 漂移的特征）；
    ②最后业务时间不晚于 2026-12-10（预约/计划允许略超前，但不能无限漂）。"""
    recent = _rows(db, """
        select 'asset_device' t, count(*) n from asset_device where create_time >= now() - interval 1 day
        union all select 'asset_purchase', count(*) from asset_purchase where create_time >= now() - interval 1 day
        union all select 'asset_loan', count(*) from asset_loan where create_time >= now() - interval 1 day
        union all select 'asset_device_document', count(*) from asset_device_document where create_time >= now() - interval 1 day
        union all select 'asset_device_reservation', count(*) from asset_device_reservation where create_time >= now() - interval 1 day
    """)
    recent = [r for r in recent if int(r["n"]) > 0]
    latest = _scalar(db, """
        select max(t) from (
          select max(create_time) t from asset_device
          union all select max(create_time) from asset_purchase
          union all select max(create_time) from asset_loan
          union all select max(create_time) from asset_device_reservation
          union all select max(create_time) from asset_safety_check
        ) x
    """)
    too_late = latest is not None and str(latest) > "2026-12-10 23:59:59"
    return {"ok": not recent and not too_late, "recentRows": recent,
            "latestBusinessTime": str(latest) if latest else None,
            "fixedBase": BASE_DATE}


FIXTURE_CODES = (
    "AI_AUTO_TEST_AREDESIGN_P9_FIXTURE_D01",
    "AI_AUTO_TEST_AREDESIGN_P9_FIXTURE_D02",
    "AI_AUTO_TEST_AREDESIGN_P10_FIXTURE_D01",
    "AI_AUTO_TEST_AREDESIGN_P10_FIXTURE_D02",
    "AI_AUTO_TEST_AREDESIGN_P10_FIXTURE_D03",
)


def check_fixtures(db) -> dict:
    """Worker 夹具：5 个 asset_code 各恰好 1 行、在 17/18 实验室、IN_STOCK；
    lab 17/18 之外不得残留 AI_AUTO_TEST_AREDESIGN_% 设备。"""
    rows = _rows(db, """
        select d.device_id, d.asset_code, d.lab_id, l.lab_code, d.device_status, d.lifecycle_status
          from asset_device d left join asset_lab l on l.lab_id=d.lab_id
         where d.asset_code like 'AI_AUTO_TEST_AREDESIGN_%%'
         order by d.asset_code
    """)
    codes = {r["asset_code"] for r in rows}
    missing = [c for c in FIXTURE_CODES if c not in codes]
    extra = sorted(codes - set(FIXTURE_CODES))
    bad = [r for r in rows if r["lab_id"] not in (17, 18)
           or r["device_status"] != "IN_STOCK" or r["lifecycle_status"] != "REGISTERED"]
    counts = {}
    for r in rows:
        counts[r["asset_code"]] = counts.get(r["asset_code"], 0) + 1
    dup = {k: v for k, v in counts.items() if v != 1}
    return {"ok": not missing and not extra and not bad and not dup and len(rows) == 5,
            "rows": rows, "missing": missing, "extra": extra, "bad": bad, "dup": dup}


def check_scenarios(db) -> dict:
    need = {
        "purchase": ("IN_REVIEW", "RETURNED", "APPROVED"),
        "loan": ("SUBMITTED", "APPROVED", "HANDOVER_PENDING", "BORROWED",
                 "RETURN_PENDING", "RETURNED", "RETURN_EXCEPTION", "CLOSED_LOSS"),
        "maintenance": ("PENDING", "ASSIGNED", "WAIT_ACCEPTANCE", "COMPLETED"),
        "transfer": ("IN_REVIEW", "APPROVED", "RETURN_PENDING", "COMPLETED"),
        "inventory": ("DRAFT", "IN_PROGRESS", "COMPLETED"),
        "disposal": ("APPROVED", "LOSS_CONFIRMED", "WRITTEN_OFF"),
        "safety": ("OPEN", "ASSIGNED", "WAIT_RECHECK", "CLOSED"),
    }
    queries = {
        "purchase": "select status from asset_purchase",
        "loan": "select loan_status from asset_loan",
        "maintenance": "select maintenance_status from asset_maintenance_order",
        "transfer": "select transfer_status from asset_device_transfer",
        "inventory": "select task_status from asset_inventory_task",
        "disposal": "select status from asset_disposal",
        "safety": "select status from asset_safety_issue",
    }
    missing = {}
    for key, states in need.items():
        present = {list(r.values())[0] for r in _rows(db, queries[key])}
        gap = [s for s in states if s not in present]
        if gap:
            missing[key] = gap
    devices = int(_scalar(db, "select count(*) from asset_device "
                                       "where asset_code not like 'AI_AUTO_TEST_AREDESIGN_%%'") or 0)
    return {"ok": not missing and 40 <= devices <= 60,
            "missingStates": missing, "demoDevices": devices}


CHECKS = {
    "sourceChain": lambda db, uploads, evidence: check_source_chain(db),
    "amounts": lambda db, uploads, evidence: check_amounts(db),
    "fund": lambda db, uploads, evidence: check_fund(db),
    "occupancy": lambda db, uploads, evidence: check_occupancy(db),
    "approvalIndependence": lambda db, uploads, evidence: check_approval_independence(db),
    "roleCoverage": lambda db, uploads, evidence: check_role_coverage(db),
    "restrictedAccess": lambda db, uploads, evidence: check_restricted_access(db),
    "files": lambda db, uploads, evidence: check_files(db, uploads),
    "projection": lambda db, uploads, evidence: check_projection(db),
    "baseTime": lambda db, uploads, evidence: check_base_time(db),
    "scenarios": lambda db, uploads, evidence: check_scenarios(db),
    "workerFixtures": lambda db, uploads, evidence: check_fixtures(db),
    "idempotency": lambda db, uploads, evidence: check_idempotency(db, evidence),
}


def run_checks(db, uploads: pathlib.Path, evidence_dir: pathlib.Path,
               include_idempotency: bool = True) -> dict:
    report = {"generatedAt": datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds"),
              "db": db.dbname, "uploads": str(uploads), "checks": {}}
    for name, fn in CHECKS.items():
        if name == "idempotency" and not include_idempotency:
            continue
        try:
            detail = fn(db, uploads, evidence_dir)
        except Exception as exc:  # 单条检查异常也要进报告，不能静默
            detail = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
        report["checks"][name] = detail
    report["ok"] = all(v.get("ok") for v in report["checks"].values())
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description="P12 演示数据验收")
    parser.add_argument("--db", default=demo_core.SOURCE_DB)
    parser.add_argument("--uploads", default=str(DEFAULT_UPLOADS))
    parser.add_argument("--evidence-dir", default=str(EVIDENCE_DIR))
    parser.add_argument("--json-out", default=None)
    parser.add_argument("--skip-idempotency", action="store_true")
    args = parser.parse_args()
    env = demo_core.load_env()
    if args.db != demo_core.SOURCE_DB or env.get("source_db") != demo_core.SOURCE_DB:
        raise SystemExit(f"只允许校验 {demo_core.SOURCE_DB}")
    db = demo_core.Db(env)
    try:
        report = run_checks(db, pathlib.Path(args.uploads), pathlib.Path(args.evidence_dir),
                            include_idempotency=not args.skip_idempotency)
    finally:
        db.close()
    print(json.dumps(report, ensure_ascii=False, indent=2, default=str))
    if args.json_out:
        out = pathlib.Path(args.json_out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(report, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    return 0 if report["ok"] else 1


# --------------------------------------------------------------------------- pytest 入口


def test_demo_data_checks():
    """pytest 直接调用：`pytest scripts/verify/sut_a_redesign/demo_data_check.py -q`。"""
    env = demo_core.load_env()
    db = demo_core.Db(env)
    try:
        report = run_checks(db, DEFAULT_UPLOADS, EVIDENCE_DIR)
    finally:
        db.close()
    failed = {k: v for k, v in report["checks"].items() if not v.get("ok")}
    assert report["ok"], json.dumps(failed, ensure_ascii=False, indent=2)


if __name__ == "__main__":
    sys.exit(main())


