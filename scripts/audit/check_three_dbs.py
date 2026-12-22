# -*- coding: utf-8 -*-
"""三个 A 库的最终对照：数据量 + 指纹。"""
import json
from pathlib import Path

import pymysql

ROOT = Path(r"D:\GP-WebAutoTest")
E = json.loads((ROOT / ".local" / "env.json").read_text(encoding="utf-8"))
M = E["mysql"]

DBS = ("ry_asset_verify_20261122", "ry_asset_env_a", "ry_asset_variant")
QUERIES = [
    ("设备", "SELECT COUNT(*) FROM asset_device WHERE del_flag='0'"),
    ("在用", "SELECT COUNT(*) FROM asset_device WHERE del_flag='0' AND device_status='IN_USE'"),
    ("借用单", "SELECT COUNT(*) FROM asset_loan"),
    ("其中补录", "SELECT COUNT(*) FROM asset_loan WHERE purpose LIKE 'AUTO_SEED_044%'"),
    ("交接", "SELECT COUNT(*) FROM asset_loan_handover"),
    ("验收", "SELECT COUNT(*) FROM asset_loan_return_inspection"),
]

rows = {}
for db in DBS:
    c = pymysql.connect(host=M["host"], port=M["port"], user=M["root_user"],
                        password=M["root_password"], database=db, charset="utf8mb4", autocommit=True)
    cur = c.cursor()
    vals = []
    for _, sql in QUERIES:
        cur.execute(sql)
        vals.append(cur.fetchone()[0])
    rows[db] = vals
    cur.close()
    c.close()

head = "  " + "库".ljust(26) + "".join(name.ljust(11) for name, _ in QUERIES)
print(head)
for db, vals in rows.items():
    print("  " + db.ljust(26) + "".join(str(v).ljust(11) for v in vals))
