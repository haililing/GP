# -*- coding: utf-8 -*-
"""验 044 批次的数据质量（应用到某个库之后跑）。

用法： .venv\\Scripts\\python.exe -B .local\verify_seed_044.py --db ry_asset_env_a
"""
import argparse
import json
from pathlib import Path

import pymysql

ROOT = Path(r"D:\GP-WebAutoTest")
E = json.loads((ROOT / ".local" / "env.json").read_text(encoding="utf-8"))
M = E["mysql"]
MARK = "AUTO_SEED_044"
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append((name, bool(ok), detail))
    print(f"  {'OK ' if ok else 'BAD'} {name:<40}{detail}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default="ry_asset_env_a")
    a = ap.parse_args()
    c = pymysql.connect(host=M["host"], port=M["port"], user=M["root_user"],
                        password=M["root_password"], database=a.db,
                        charset="utf8mb4", autocommit=True)
    cur = c.cursor()

    def one(sql, args=()):
        cur.execute(sql, args)
        r = cur.fetchone()
        return r[0] if r else None

    print(f"##### {a.db}")
    n_loan = one("SELECT COUNT(*) FROM asset_loan WHERE purpose LIKE %s", (MARK + "%",))
    check("借用单条数", n_loan and n_loan > 0, str(n_loan))
    check("全部 RETURNED",
          one("SELECT COUNT(*) FROM asset_loan WHERE purpose LIKE %s AND loan_status<>'RETURNED'",
              (MARK + "%",)) == 0)
    check("全部有归还时间",
          one("SELECT COUNT(*) FROM asset_loan WHERE purpose LIKE %s AND actual_return_time IS NULL",
              (MARK + "%",)) == 0)
    check("全部有审批人与审批时间",
          one("SELECT COUNT(*) FROM asset_loan WHERE purpose LIKE %s "
              "AND (approver_user_id IS NULL OR approve_time IS NULL)", (MARK + "%",)) == 0)
    check("预计归还晚于借出",
          one("SELECT COUNT(*) FROM asset_loan WHERE purpose LIKE %s AND expected_return_time <= borrow_time",
              (MARK + "%",)) == 0)
    check("没有借自己保管的设备",
          one("SELECT COUNT(*) FROM asset_loan l JOIN asset_device d ON d.device_id=l.device_id "
              "WHERE l.purpose LIKE %s AND l.borrower_user_id=d.keeper_user_id", (MARK + "%",)) == 0)
    check("没有自己批自己",
          one("SELECT COUNT(*) FROM asset_loan WHERE purpose LIKE %s AND approver_user_id=borrower_user_id",
              (MARK + "%",)) == 0)
    check("时间不倒流（update>=create）",
          one("SELECT COUNT(*) FROM asset_loan WHERE purpose LIKE %s AND update_time < create_time",
              (MARK + "%",)) == 0)
    check("借出时间都在过去",
          one("SELECT COUNT(*) FROM asset_loan WHERE purpose LIKE %s AND borrow_time > NOW()",
              (MARK + "%",)) == 0)

    n_hand = one("SELECT COUNT(*) FROM asset_loan_handover h JOIN asset_loan l ON l.loan_id=h.loan_id "
                 "WHERE l.purpose LIKE %s", (MARK + "%",))
    check("每单一条交接记录", n_hand == n_loan, f"{n_hand} / {n_loan}")

    n_insp = one("SELECT COUNT(*) FROM asset_loan_return_inspection i JOIN asset_loan l ON l.loan_id=i.loan_id "
                 "WHERE l.purpose LIKE %s", (MARK + "%",))
    check("每单一条验收记录", n_insp == n_loan, f"{n_insp} / {n_loan}")

    check("设备状态未被改动",
          one("SELECT COUNT(*) FROM asset_device d JOIN asset_loan l ON l.device_id=d.device_id "
              "WHERE l.purpose LIKE %s AND d.device_status<>'IN_USE'", (MARK + "%",)) == 0)

    left = one("SELECT COUNT(*) FROM asset_device d WHERE d.del_flag='0' AND d.device_status='IN_USE' "
               "AND NOT EXISTS (SELECT 1 FROM asset_loan l WHERE l.device_id=d.device_id) "
               "AND NOT EXISTS (SELECT 1 FROM asset_maintenance_order o WHERE o.device_id=d.device_id)")
    check("已无「从未被借过」的在用设备", left == 0, f"剩余 {left} 台")

    # 编号唯一性
    dup = one("SELECT COUNT(*) FROM (SELECT loan_code FROM asset_loan GROUP BY loan_code HAVING COUNT(*)>1) t")
    check("借用单号全局唯一", dup == 0, f"重复 {dup} 组")

    # 时间线抽样
    cur.execute("SELECT loan_code, borrow_time, approve_time, expected_return_time, actual_return_time "
                "FROM asset_loan WHERE purpose LIKE %s ORDER BY loan_id LIMIT 3", (MARK + "%",))
    print("  时间线抽样：")
    for r in cur.fetchall():
        print(f"    {r[0]}  审批 {r[2]:%m-%d} → 借出 {r[1]:%m-%d} → 预计还 {r[3]:%m-%d} → 实还 {r[4]:%m-%d}")

    # 借用最多的设备（验证"有层次"）
    cur.execute("SELECT d.asset_code, COUNT(*) n FROM asset_loan l JOIN asset_device d ON d.device_id=l.device_id "
                "WHERE l.purpose LIKE %s GROUP BY d.asset_code ORDER BY n DESC LIMIT 3", (MARK + "%",))
    print("  借用次数最多的设备：", cur.fetchall())

    bad = [r for r in RESULTS if not r[1]]
    print(f"\n===== {len(RESULTS) - len(bad)}/{len(RESULTS)} 通过 =====")
    for name, _, detail in bad:
        print(f"  FAIL {name} :: {detail}")
    cur.close()
    c.close()
    return 0 if not bad else 1


if __name__ == "__main__":
    raise SystemExit(main())
