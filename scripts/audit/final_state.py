# -*- coding: utf-8 -*-
"""收尾核对：环境状态、未完成任务、数据库指纹、各库数据量。只读。

用法： .venv\\Scripts\\python.exe -B scripts\\audit\\final_state.py
"""
import json
import sys
from pathlib import Path

import pymysql

ROOT = Path(r"D:\GP-WebAutoTest")
sys.path.insert(0, str(ROOT))          # 让 `from scripts.env import ...` 找到包
E = json.loads((ROOT / ".local" / "env.json").read_text(encoding="utf-8"))
M = E["mysql"]

c = pymysql.connect(host=M["host"], port=M["port"], user=M["root_user"],
                    password=M["root_password"], database="gp_webautotest",
                    charset="utf8mb4", autocommit=True)
cur = c.cursor()
cur.execute("SELECT code, status, snapshot_code FROM environment ORDER BY id")
print("环境:", cur.fetchall())
cur.execute("SELECT COUNT(*) FROM task WHERE status IN ('RUNNING','PENDING')")
print("未完成任务:", cur.fetchone()[0])
cur.execute("SELECT worker_id, pid, last_heartbeat, "
            "TIMESTAMPDIFF(SECOND, last_heartbeat, UTC_TIMESTAMP()) AS age_s FROM worker_status")
print("worker 心跳（UTC 口径，age 秒）:", cur.fetchall())
cur.execute("SELECT id, project_id, status, finished_at FROM task ORDER BY id DESC LIMIT 3")
print("最近任务:", cur.fetchall())
cur.close()
c.close()

from scripts.env import env_common as ec      # noqa: E402
for db in ("ry_asset_env_a", "ry_asset_variant"):
    conn = ec.connect(db, ec.load_config())
    print(f"{db} 指纹:", ec.fingerprint(conn, db)[:16])
    conn.close()
print("snapshot_v1 期望:", "6dd41f2a8503577c")
print("variant_v1  期望:", "e6c854f30ede070e")
