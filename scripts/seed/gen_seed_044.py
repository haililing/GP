# -*- coding: utf-8 -*-
"""生成 044：给「从未有过任何业务单据」的实验室自用设备补历史借用闭环。

产出 D:\\RuoYi-Vue\\sql\\domain\\044_backfill_lab_selfuse_loans.sql

设计约束（都是从 invariants.py 的 42 条反推出来的红线）：
  L02 RETURNED 必须有 actual_return_time
  L03 RETURNED 必须有验收记录          → 一并插 asset_loan_return_inspection
  L04 BORROWED/RETURN_PENDING 必须有交接 → 本批全造 RETURNED，但为了真实仍插交接记录
  L05 expected_return_time > borrow_time
  L07 RETURNED 必须有 approver_user_id + approve_time
  L08 借用人/设备必须存在
  G01 del_flag 只能是 '0' 或 '2'
  G02 update_time 不能早于 create_time

业务合理性：
  · 借用人 ≠ 该设备的 keeper_user_id（现有 304 条里没有一条是借自己保管的设备）
  · 审批人 = 该设备所在实验室的 manager_user_id，且 ≠ 借用人（不能自己批自己）
  · 时间落在 2024-02 ~ 2026-11（与现有已归还单的时间区间一致），全部早于今天
  · 频率有层次：device_id % 4 == 0 的设备造 2 条，其余 1 条

用法： .venv\\Scripts\\python.exe -B .local\\gen_seed_044.py [--db ry_asset_verify_20261122]
"""
import argparse
import json
import random
from datetime import datetime, timedelta
from pathlib import Path

import pymysql

ROOT = Path(r"D:\GP-WebAutoTest")
E = json.loads((ROOT / ".local" / "env.json").read_text(encoding="utf-8"))
M = E["mysql"]
OUT = Path(r"D:\RuoYi-Vue\sql\domain\044_backfill_lab_selfuse_loans.sql")
REPORT = ROOT / ".local" / "audit" / "seed-044-preview.txt"

SEED = 20261201          # 固定种子：同样的输入永远生成同一份 SQL
START = datetime(2024, 2, 1)
END = datetime(2026, 11, 20)


def connect(db):
    return pymysql.connect(host=M["host"], port=M["port"], user=M["root_user"],
                           password=M["root_password"], database=db,
                           charset="utf8mb4", autocommit=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default="ry_asset_verify_20261122")
    ap.add_argument("--out", default=str(OUT),
                    help="输出 SQL 路径；变体库要单独一份（device_id 与单号不同，不能复用主库那份）")
    a = ap.parse_args()
    out_path = Path(a.out)

    c = connect(a.db)
    cur = c.cursor()

    # 目标设备：IN_USE、从未有任何借用/维修
    cur.execute("""
        SELECT d.device_id, d.asset_code, d.lab_id, d.keeper_user_id, l.manager_user_id
        FROM asset_device d
        JOIN asset_lab l ON l.lab_id = d.lab_id AND l.del_flag='0'
        WHERE d.del_flag='0' AND d.device_status='IN_USE'
          AND d.keeper_user_id IS NOT NULL
          AND l.manager_user_id IS NOT NULL
          AND NOT EXISTS (SELECT 1 FROM asset_loan x WHERE x.device_id = d.device_id)
          AND NOT EXISTS (SELECT 1 FROM asset_maintenance_order o WHERE o.device_id = d.device_id)
        ORDER BY d.device_id
    """)
    devices = cur.fetchall()
    print(f"目标设备 {len(devices)} 台")

    # 可作借用人的人员（teacher / student / lab_user，排除运维性质的角色）
    cur.execute("""
        SELECT DISTINCT u.user_id
        FROM sys_user u
        JOIN sys_user_role ur ON ur.user_id = u.user_id
        JOIN sys_role r ON r.role_id = ur.role_id
        WHERE r.role_key IN ('teacher', 'student', 'lab_user') AND u.del_flag = '0' AND u.status = '0'
        ORDER BY u.user_id
    """)
    borrowers = [r[0] for r in cur.fetchall()]
    print(f"可选借用人 {len(borrowers)} 个")
    if not borrowers:
        raise SystemExit("没有可用的借用人")

    # 借用人的部门：直接算好写进 SQL，避免 432 次相关子查询
    cur.execute("SELECT user_id, dept_id FROM sys_user WHERE dept_id IS NOT NULL")
    dept_of = dict(cur.fetchall())

    # 现有编号，避免撞号
    cur.execute("SELECT loan_code FROM asset_loan")
    used_codes = {r[0] for r in cur.fetchall()}
    print(f"现有借用单 {len(used_codes)} 个编号")

    rnd = random.Random(SEED)
    rows = []          # (device_id, code, borrower, approver, purpose, borrow, expected, actual, approve, create)
    skipped = []

    for device_id, asset_code, lab_id, keeper_id, manager_id in devices:
        times = 2 if device_id % 4 == 0 else 1
        for k in range(times):
            # 借用人：不是保管人、不是审批人
            pool = [b for b in borrowers if b != keeper_id and b != manager_id]
            if not pool:
                skipped.append((device_id, "无可用借用人"))
                break
            borrower = rnd.choice(pool)

            # 时间：越靠后的记录越近，避免同一设备两条完全重叠
            span = (END - START).days
            offset = rnd.randint(0, span - 40) + (k * 20)
            borrow = START + timedelta(days=offset,
                                       hours=rnd.randint(8, 17),
                                       minutes=rnd.randint(0, 59),
                                       seconds=rnd.randint(0, 59))
            keep_days = rnd.choice([3, 5, 7, 10, 14, 21])
            expected = borrow + timedelta(days=keep_days)
            # 实际归还：多数按期，少数提前/延后
            drift = rnd.choice([-2, -1, 0, 0, 0, 1, 2])
            actual = expected + timedelta(days=drift)
            if actual <= borrow + timedelta(days=1):
                actual = borrow + timedelta(days=1, hours=2)
            approve = borrow - timedelta(days=rnd.randint(1, 3), hours=rnd.randint(0, 5))
            created = approve - timedelta(days=1, hours=rnd.randint(1, 6))

            date_part = borrow.strftime("%Y%m%d")
            seq = 1
            while f"JY{date_part}{seq:03d}" in used_codes:
                seq += 1
            code = f"JY{date_part}{seq:03d}"
            used_codes.add(code)

            purpose = f"AUTO_SEED_044 实验室自用设备历史借用 · {asset_code}"
            rows.append((device_id, code, borrower, manager_id, purpose,
                         borrow, expected, actual, approve, created))

    print(f"库 {a.db}：生成借用单 {len(rows)} 条" + (f"（跳过 {len(skipped)} 台：{skipped[:3]}）" if skipped else ""))

    # ---- 组装 SQL
    head = """-- 044_backfill_lab_selfuse_loans.sql
--
-- 给「一直放在实验室里自用、从来没走过借用流程」的设备补历史借用闭环。
--
-- 背景：800 台设备里有 342 台 IN_USE 却没有任何借用/维修单据。它们的 keeper_user_id 与 lab_id 都齐全，
-- 状态本身没错，但在「设备档案 → 借用历史」「报表 → 借出趋势」里永远是空白，
-- 看上去像系统丢了记录。这一批按真实业务流程补：申请 → 审批 → 领取交接 → 归还 → 归还验收，
-- 全部是已完结的历史单（loan_status=RETURNED），不动设备当前状态（仍 IN_USE）。
--
-- 红线（invariants.py）：L02 归还时间非空、L03 必须有验收记录、L05 预计归还晚于借出、
-- L07 有审批人与审批时间、L08 借用人/设备存在、G01 del_flag 合法、G02 时间不倒流。
-- 业务口径：借用人 ≠ 设备保管人（现有 304 条里没有一条借自己保管的设备）；
-- 审批人 = 该设备所在实验室的负责人，且 ≠ 借用人。
--
-- 标识：purpose 统一带 'AUTO_SEED_044'，一条谓词即可清干净：
--   DELETE FROM asset_loan WHERE purpose LIKE 'AUTO_SEED_044%';   -- 级联前先删子表
-- 回滚见 044_backfill_lab_selfuse_loans_rollback.sql

"""

    body = []
    body.append(f"-- ① 借用单本体（{len(rows)} 条，全部 RETURNED）")
    CHUNK = 40
    for i in range(0, len(rows), CHUNK):
        part = rows[i:i + CHUNK]
        body.append("INSERT INTO asset_loan")
        body.append("    (loan_code, device_id, borrower_user_id, borrower_department_id, purpose,"
                    " borrow_time, expected_return_time, actual_return_time, loan_status,"
                    " approver_user_id, approve_time, approve_remark, return_remark,"
                    " create_by, create_time, update_by, update_time, del_flag, renew_count, remind_count)")
        body.append("VALUES")
        values = []
        for (device_id, code, borrower, approver, purpose,
             borrow, expected, actual, approve, created) in part:
            values.append(
                "    ('{code}', {dev}, {borrower}, {dept}, "
                "'{purpose}', '{b}', '{e}', '{act}', 'RETURNED', {appr}, '{appr_t}', "
                "'历史借用：同意借出', '历史借用：按期归还', 'migration044', '{c}', 'migration044', '{u}', '0', 0, 0)"
                .format(code=code, dev=device_id, borrower=borrower,
                        dept=dept_of.get(borrower) or 101, purpose=purpose,
                        b=borrow.strftime("%Y-%m-%d %H:%M:%S"),
                        e=expected.strftime("%Y-%m-%d %H:%M:%S"),
                        act=actual.strftime("%Y-%m-%d %H:%M:%S"),
                        appr=approver, appr_t=approve.strftime("%Y-%m-%d %H:%M:%S"),
                        c=created.strftime("%Y-%m-%d %H:%M:%S"),
                        u=max(actual, created).strftime("%Y-%m-%d %H:%M:%S")))
        body.append(",\n".join(values) + ";")
        body.append("")

    body.append("-- ② 领取交接（每单一条，交接人=审批人，领取人=借用人，时间=计划借出）")
    body.append("""INSERT INTO asset_loan_handover
    (loan_id, handover_status, handover_at, handover_by, recipient_user_id,
     accessory_check, condition_note, remark, create_by, create_time, del_flag)
SELECT l.loan_id, 'HANDED_OVER', l.borrow_time, l.approver_user_id, l.borrower_user_id,
       '附件齐全', '历史补录：交付时外观完好、功能正常', 'AUTO_SEED_044 批量补录',
       'migration044', NOW(), '0'
FROM asset_loan l
WHERE l.purpose LIKE 'AUTO_SEED_044%'
  AND NOT EXISTS (SELECT 1 FROM asset_loan_handover h WHERE h.loan_id = l.loan_id);""")
    body.append("")

    body.append("-- ③ 归还验收（每单一条，PASSED；验收人=审批人，时间=实际归还）")
    body.append("""INSERT INTO asset_loan_return_inspection
    (loan_id, inspection_status, returned_at, inspected_by, inspected_at,
     accessory_status, condition_note, create_by, create_time, del_flag)
SELECT l.loan_id, 'PASSED', l.actual_return_time, l.approver_user_id, l.actual_return_time,
       '附件齐全', '历史补录：归还验收通过', 'migration044', NOW(), '0'
FROM asset_loan l
WHERE l.purpose LIKE 'AUTO_SEED_044%'
  AND NOT EXISTS (SELECT 1 FROM asset_loan_return_inspection i WHERE i.loan_id = l.loan_id);""")
    body.append("")

    out_path.write_text(head + "\n".join(body), encoding="utf-8")
    print(f"SQL 已写出：{out_path}（{out_path.stat().st_size / 1024:.0f} KB）")

    # ---- 预览报告
    lines = [f"目标设备 {len(devices)} 台，生成借用单 {len(rows)} 条"]
    by_year = {}
    for r in rows:
        by_year.setdefault(r[5].year, 0)
        by_year[r[5].year] += 1
    lines.append(f"按借出年份：{dict(sorted(by_year.items()))}")
    lender = {}
    for r in rows:
        lender[r[2]] = lender.get(r[2], 0) + 1
    lines.append(f"借用人分布：{len(lender)} 人，最多 {max(lender.values())} 条，最少 {min(lender.values())} 条")
    lines.append("前 5 条样例：")
    for r in rows[:5]:
        lines.append(f"  {r[1]} dev={r[0]} borrower={r[2]} approver={r[3]} "
                     f"{r[5]:%Y-%m-%d} → {r[8]:%Y-%m-%d}")
    REPORT.write_text("\n".join(lines), encoding="utf-8")
    print("\n".join(lines))

    cur.close()
    c.close()


if __name__ == "__main__":
    main()
