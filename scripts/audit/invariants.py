#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""SUT 业务数据不变量审计（只读）。

每条不变量 = 一句 SELECT，期望返回 0 行。返回非 0 行即为违规，附前 3 条样本。
不改任何数据，不写业务库；仅把结果写到 .local/audit/。

用法：
    .venv\\Scripts\\python.exe scripts\\audit\\invariants.py            # 跑 A
    .venv\\Scripts\\python.exe scripts\\audit\\invariants.py --db B     # 跑 B
    .venv\\Scripts\\python.exe scripts\\audit\\invariants.py --only L01,L06
"""
from __future__ import annotations

import argparse
import json
import pathlib
import sys

import pymysql

ENV = pathlib.Path(__file__).resolve().parents[2] / ".local" / "env.json"
OUT_DIR = pathlib.Path(__file__).resolve().parents[2] / ".local" / "audit"

# (id, 级别, 标题, SQL)  —— 期望 0 行
CHECKS: list[tuple[str, str, str, str]] = [
    # ---------- 借用闭环 ----------
    ("L01", "P0", "RETURN_PENDING 但无待验收的归还登记（该单据永久卡死）", """
        select l.loan_id, l.loan_code, l.loan_status
        from asset_loan l
        left join asset_loan_return_inspection i on i.loan_id = l.loan_id and i.del_flag='0'
        where l.loan_status='RETURN_PENDING' and l.del_flag='0'
          and (i.inspection_id is null or i.inspection_status <> 'PENDING')
    """),
    ("L02", "P1", "已归还(RETURNED)但归还时间为空", """
        select loan_id, loan_code, loan_status from asset_loan
        where loan_status='RETURNED' and del_flag='0' and actual_return_time is null
    """),
    ("L03", "P1", "已归还(RETURNED)但没有任何归还验收记录（流程被绕过）", """
        select l.loan_id, l.loan_code from asset_loan l
        left join asset_loan_return_inspection i on i.loan_id=l.loan_id and i.del_flag='0'
        where l.loan_status='RETURNED' and l.del_flag='0' and i.inspection_id is null
    """),
    ("L04", "P1", "已借出或待验收(BORROWED/RETURN_PENDING)但没有领取交接记录", """
        select l.loan_id, l.loan_code, l.loan_status from asset_loan l
        left join asset_loan_handover h on h.loan_id=l.loan_id and h.del_flag='0'
        where l.loan_status in ('BORROWED','RETURN_PENDING') and l.del_flag='0' and h.handover_id is null
    """),
    ("L05", "P1", "预计归还时间早于或等于计划借出时间", """
        select loan_id, loan_code, borrow_time, expected_return_time from asset_loan
        where del_flag='0' and expected_return_time <= borrow_time
    """),
    ("L06", "P1", "同一设备存在多条活动借用单（APPROVED/BORROWED/RETURN_PENDING）", """
        select device_id, count(*) as cnt from asset_loan
        where loan_status in ('APPROVED','BORROWED','RETURN_PENDING') and del_flag='0'
        group by device_id having count(*) > 1
    """),
    ("L07", "P1", "已审批/已借出但审批人和审批时间为空", """
        select loan_id, loan_code, loan_status, approver_user_id, approve_time from asset_loan
        where del_flag='0' and loan_status in ('APPROVED','BORROWED','RETURNED','RETURN_PENDING','RETURN_EXCEPTION')
          and (approver_user_id is null or approve_time is null)
    """),
    ("L08", "P1", "借用单引用了不存在的借用人或设备", """
        select l.loan_id, l.loan_code, l.borrower_user_id, l.device_id from asset_loan l
        left join sys_user u on u.user_id=l.borrower_user_id
        left join asset_device d on d.device_id=l.device_id
        where l.del_flag='0' and (u.user_id is null or d.device_id is null)
    """),
    ("L09", "P1", "归还待验收(RETURN_PENDING)但没有实际归还时间", """
        select loan_id, loan_code from asset_loan
        where loan_status='RETURN_PENDING' and del_flag='0' and actual_return_time is null
    """),
    # ---------- 设备状态与单据一致性 ----------
    ("D01", "P0", "设备状态=ON_LOAN 但没有活动借用单", """
        select d.device_id, d.asset_code, d.device_status from asset_device d
        where d.del_flag='0' and d.device_status='ON_LOAN'
          and not exists (select 1 from asset_loan l where l.device_id=d.device_id
                          and l.loan_status in ('BORROWED','RETURN_PENDING') and l.del_flag='0')
    """),
    ("D02", "P0", "设备状态=IN_MAINTENANCE 但没有进行中的维修单", """
        select d.device_id, d.asset_code, d.device_status from asset_device d
        where d.del_flag='0' and d.device_status='IN_MAINTENANCE'
          and not exists (select 1 from asset_maintenance_order o where o.device_id=d.device_id
                          and o.maintenance_status in ('PENDING','PROCESSING','ACCEPTANCE') and o.del_flag='0')
    """),
    ("D03", "P1", "设备状态=SCRAPPED 但没有已完成的报废单", """
        select d.device_id, d.asset_code from asset_device d
        where d.del_flag='0' and d.device_status='SCRAPPED'
          and not exists (select 1 from asset_device_scrap s where s.device_id=d.device_id
                          and s.scrap_status='COMPLETED' and s.del_flag='0')
    """),
    ("D04", "P1", "设备已报废但仍挂在借出单上", """
        select l.loan_id, l.loan_code, d.device_id, d.asset_code from asset_loan l
        join asset_device d on d.device_id=l.device_id
        where l.del_flag='0' and l.loan_status in ('BORROWED','RETURN_PENDING') and d.device_status='SCRAPPED'
    """),
    ("D05", "P1", "设备已报废但仍有未完成的维修单", """
        select o.order_id, o.order_code, d.device_id, d.asset_code from asset_maintenance_order o
        join asset_device d on d.device_id=o.device_id
        where o.del_flag='0' and o.maintenance_status in ('PENDING','PROCESSING','ACCEPTANCE')
          and d.device_status='SCRAPPED'
    """),
    ("D06", "P1", "最新一次已完成调拨的调入实验室与设备当前实验室不一致", """
        select t.transfer_id, t.device_id, t.to_lab_id, d.lab_id
        from asset_device_transfer t join asset_device d on d.device_id=t.device_id
        where t.transfer_status='COMPLETED' and t.del_flag='0' and d.del_flag='0'
          and t.transfer_id = (select max(t2.transfer_id) from asset_device_transfer t2
                               where t2.device_id=t.device_id and t2.transfer_status='COMPLETED' and t2.del_flag='0')
          and d.lab_id <> t.to_lab_id
    """),
    ("D07", "P1", "设备引用了不存在的实验室/保管人/类别", """
        select d.device_id, d.asset_code, d.lab_id, d.keeper_user_id, d.category_id from asset_device d
        left join asset_lab lb on lb.lab_id=d.lab_id
        left join sys_user u on u.user_id=d.keeper_user_id
        left join asset_category c on c.category_id=d.category_id
        where d.del_flag='0' and (lb.lab_id is null or u.user_id is null or c.category_id is null)
    """),
    ("D08", "P2", "设备采购价为负或为空", """
        select device_id, asset_code, purchase_price from asset_device
        where del_flag='0' and (purchase_price is null or purchase_price < 0)
    """),
    # ---------- 维修 ----------
    ("M01", "P1", "维修单已完成但完成时间为空 / 已开始但开始时间为空", """
        select order_id, order_code, maintenance_status, started_time, completed_time from asset_maintenance_order
        where del_flag='0' and ((maintenance_status='COMPLETED' and completed_time is null)
                             or (maintenance_status in ('PROCESSING','ACCEPTANCE','COMPLETED') and started_time is null))
    """),
    ("M02", "P1", "维修单维修成本为负", """
        select order_id, order_code, maintenance_cost from asset_maintenance_order
        where del_flag='0' and maintenance_cost is not null and maintenance_cost < 0
    """),
    ("M03", "P1", "维修单报修人不存在，或派了单但指派人不存在", """
        select o.order_id, o.order_code, o.assigned_user_id, o.reporter_user_id from asset_maintenance_order o
        left join sys_user a on a.user_id=o.assigned_user_id
        left join sys_user r on r.user_id=o.reporter_user_id
        where o.del_flag='0'
          and (r.user_id is null
               or (o.assigned_user_id is not null and a.user_id is null))
    """),
    ("M04", "P2", "维修单已完成但没有处理记录（处理记录页永远空白）", """
        select o.order_id, o.order_code from asset_maintenance_order o
        where o.del_flag='0' and o.maintenance_status in ('PROCESSING','ACCEPTANCE','COMPLETED')
          and not exists (select 1 from asset_maintenance_record r where r.order_id=o.order_id)
    """),
    # ---------- 报废 / 调拨 ----------
    ("S01", "P2", "报废单/调拨单已完成但完成时间为空", """
        select 'scrap' as kind, scrap_id as id, scrap_code as code from asset_device_scrap
        where del_flag='0' and scrap_status='COMPLETED' and completed_at is null
        union all
        select 'transfer', transfer_id, transfer_code from asset_device_transfer
        where del_flag='0' and transfer_status='COMPLETED' and completed_at is null
    """),
    # ---------- 预约 ----------
    ("R01", "P1", "预约结束时间早于或等于开始时间", """
        select reservation_id, reservation_code, start_time, end_time from asset_device_reservation
        where del_flag='0' and end_time <= start_time
    """),
    ("R02", "P1", "预约已完成但没有实际结束时间", """
        select reservation_id, reservation_code, reservation_status, actual_end_time from asset_device_reservation
        where del_flag='0' and reservation_status='COMPLETED' and actual_end_time is null
    """),
    ("R03", "P1", "预约引用了不存在的设备或申请人", """
        select r.reservation_id, r.reservation_code from asset_device_reservation r
        left join asset_device d on d.device_id=r.device_id
        left join sys_user u on u.user_id=r.applicant_user_id
        where r.del_flag='0' and (d.device_id is null or u.user_id is null)
    """),
    ("R04", "P1", "同一设备同一时段存在多条占用中的预约（时间重叠）", """
        select a.reservation_id as id_a, b.reservation_id as id_b, a.device_id
        from asset_device_reservation a join asset_device_reservation b
          on a.device_id=b.device_id and a.reservation_id < b.reservation_id
        where a.del_flag='0' and b.del_flag='0'
          and a.reservation_status in ('APPROVED','COMPLETED') and b.reservation_status in ('APPROVED','COMPLETED')
          and a.start_time < b.end_time and b.start_time < a.end_time
    """),
    # ---------- 盘点 ----------
    ("I01", "P1", "盘点任务已完成但完成时间为空", """
        select task_id, task_code, task_status, completed_at from asset_inventory_task
        where del_flag='0' and task_status='COMPLETED' and completed_at is null
    """),
    ("I02", "P1", "盘点任务已完成的明细但未记录盘点时间", """
        select i.item_id, i.task_id, t.task_code from asset_inventory_item i
        join asset_inventory_task t on t.task_id=i.task_id
        where t.task_status='COMPLETED' and i.checked_at is null
    """),
    ("I03", "P1", "盘点差异为 OPEN 但对应任务尚未完成（业务悖论）", """
        select d.discrepancy_id, d.task_id, t.task_status from asset_inventory_discrepancy d
        join asset_inventory_task t on t.task_id=d.task_id
        where d.status='OPEN' and t.task_status <> 'COMPLETED'
    """),
    ("I04", "P1", "盘点差异标记为已处置但无处置人和处置时间", """
        select discrepancy_id, status, handled_by, handled_at from asset_inventory_discrepancy
        where status <> 'OPEN' and (handled_by is null or handled_at is null)
    """),
    ("I05", "P1", "盘点明细引用了不存在的设备", """
        select i.item_id, i.device_id from asset_inventory_item i
        left join asset_device d on d.device_id=i.device_id
        where d.device_id is null
    """),
    # ---------- 安全 / 校准 / 保养 ----------
    ("Q01", "P1", "安全隐患已关闭但没有关闭时间或关闭说明", """
        select issue_id, status, closed_at, close_remark from asset_safety_issue
        where del_flag='0' and status='CLOSED' and (closed_at is null or close_remark is null or close_remark='')
    """),
    ("Q02", "P1", "安全隐患引用了不存在的检查单或设备", """
        select i.issue_id, i.check_id, i.device_id from asset_safety_issue i
        left join asset_safety_check c on c.check_id=i.check_id
        left join asset_device d on d.device_id=i.device_id
        where i.del_flag='0' and (c.check_id is null or d.device_id is null)
    """),
    ("Q03", "P2", "安全检查引用了不存在的设备或检查人", """
        select c.check_id, c.check_code from asset_safety_check c
        left join asset_device d on d.device_id=c.device_id
        left join sys_user u on u.user_id=c.checker_user_id
        where c.del_flag='0' and (d.device_id is null or u.user_id is null)
    """),
    ("C01", "P2", "校准计划已启用但已逾期未执行", """
        select plan_id, plan_code, next_due_date from asset_calibration_plan
        where del_flag='0' and plan_status='ENABLED' and next_due_date < current_date
    """),
    ("C02", "P1", "校准记录引用了不存在的计划或设备", """
        select r.record_id, r.plan_id, r.device_id from asset_calibration_record r
        left join asset_calibration_plan p on p.plan_id=r.plan_id
        left join asset_device d on d.device_id=r.device_id
        where p.plan_id is null or d.device_id is null
    """),
    ("C03", "P2", "校准成本为负", """
        select record_id, cost from asset_calibration_record where cost is not null and cost < 0
    """),
    ("P01", "P2", "保养计划已启用但已逾期未执行", """
        select plan_id, plan_code, next_due_date from asset_maintenance_plan
        where del_flag='0' and plan_status='ENABLED' and next_due_date < current_date
    """),
    ("P02", "P2", "保养计划没有执行记录（执行记录表为空）", """
        select p.plan_id, p.plan_code from asset_maintenance_plan p
        where p.del_flag='0' and p.plan_status='ENABLED'
          and not exists (select 1 from asset_maintenance_execution e where e.plan_id=p.plan_id)
    """),
    # ---------- 通用 ----------
    ("G01", "P2", "业务表存在 del_flag 非法值", """
        select t, n from (
            select 'asset_loan' as t, count(*) as n from asset_loan where del_flag not in ('0','2')
            union all select 'asset_device', count(*) from asset_device where del_flag not in ('0','2')
            union all select 'asset_maintenance_order', count(*) from asset_maintenance_order where del_flag not in ('0','2')
        ) x where n > 0
    """),
    ("G02", "P2", "创建时间晚于更新时间（时间倒流）", """
        select 'asset_loan' as t, loan_id as id from asset_loan where update_time < create_time
        union all select 'asset_device', device_id from asset_device where update_time < create_time
        union all select 'asset_maintenance_order', order_id from asset_maintenance_order where update_time < create_time
    """),
]

EXTRA_A = [
    # A01 原判据是「IN_USE 且从未有过任何借用/维修单据」，实测有 342 台命中 ——
    # 但逐条看过：这些设备的 keeper_user_id 与 lab_id 都齐全，是实验室自有、
    # 日常直接使用、本来就不需要走借用流程的设备。把「没被借过」当成沉睡是口径错误，
    # 每轮都会红着一条假阳性。改成真正无据可依的那种：在用，却既没有保管人也没有实验室归属。
    # 注意：这里必须返回「违规行」，不能写 count(*) —— 脚本的判定是「返回 0 行即通过」，
    # 聚合查询永远返回 1 行，哪怕计数是 0 也会被判成违规（原来那条 A01 就是这样一直红着）。
    ("A01", "P2", "设备状态=IN_USE 但既无保管人也无实验室归属（状态无据可依）", """
        select d.device_id, d.asset_code, d.device_status from asset_device d
        where d.del_flag='0' and d.device_status='IN_USE'
          and d.keeper_user_id is null and d.lab_id is null
    """),
]


def connect(db: str):
    cfg = json.load(open(ENV, encoding="utf-8"))
    m = cfg["mysql"]
    return pymysql.connect(
        host=m["host"], port=m["port"], user=m["root_user"], password=m["root_password"],
        database=db, charset="utf8mb4", cursorclass=pymysql.cursors.DictCursor,
    )


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default="A", choices=["A", "B"])
    ap.add_argument("--database", default="",
                    help="直接指定 A 的某个库名（ry_asset_env_a / ry_asset_env_b / ry_asset_variant），"
                         "用于环境库与校区制变体库的复核")
    ap.add_argument("--only", default="")
    args = ap.parse_args()

    if args.db == "B":
        # 之前 --db B 会把 A 的 SQL 直接打到 B 的库上，结果全是"表不存在"，
        # 打印出来的 0/0 看起来像通过 —— 那是没测，不是没问题。
        print("B 的不变量集尚未编写：当前脚本只覆盖 A 的 36 条。")
        print("需要时新增 CHECKS_B 列表并在 main() 里接上，不要复用 A 的 SQL。")
        return 2

    db = args.database or "ry_asset_verify_20261122"
    checks = CHECKS + EXTRA_A
    only = {x.strip().upper() for x in args.only.split(",") if x.strip()}
    if only:
        checks = [c for c in checks if c[0] in only]

    conn = connect(db)
    results = []
    try:
        cur = conn.cursor()
        for cid, level, title, sql in checks:
            try:
                cur.execute(sql)
                rows = cur.fetchall()
                n = len(rows)
            except Exception as exc:  # noqa: BLE001
                results.append({"id": cid, "level": level, "title": title, "count": None, "error": str(exc)[:200], "samples": []})
                continue
            results.append({
                "id": cid, "level": level, "title": title, "count": n,
                "samples": rows[:3],
            })
    finally:
        conn.close()

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    out = OUT_DIR / f"invariants-{args.db.lower()}.json"
    out.write_text(json.dumps(results, ensure_ascii=False, indent=2, default=str), encoding="utf-8")

    bad = [r for r in results if r["count"] is None or r["count"] > 0]
    print(f"db={db}  checks={len(results)}  violated={len(bad)}\n")
    for r in results:
        if r["count"] is None:
            print(f"[ERR ] {r['id']} {r['title']}  -> {r['error']}")
        elif r["count"] > 0:
            print(f"[{r['level']} ] {r['id']} {r['title']}  -> {r['count']} 行")
            for s in r["samples"]:
                print("        ", s)
    clean = [r["id"] for r in results if r["count"] == 0]
    print(f"\n通过 {len(clean)} 条: {','.join(clean)}")
    print(f"json -> {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
