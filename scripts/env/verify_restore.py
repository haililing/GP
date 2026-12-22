# -*- coding: utf-8 -*-
"""P5.1/P5.2 验收：恢复确定性、残留清除（数据/Redis/文件）。"""
import json
import sys
from pathlib import Path

import redis

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from scripts.env.env_common import connect, load_config  # noqa: E402
from scripts.env.restore import restore  # noqa: E402

config = load_config()
env = config["environments"]["env_a"]
db = env["db"]
meta = json.loads((Path(config["snapshot_dir"]) / "snapshot_v1" / "meta.json").read_text(encoding="utf-8"))

# 1) 制造脏数据
conn = connect(db, config)
cur = conn.cursor()
cur.execute("UPDATE asset_device SET device_name='被改坏的名字' WHERE device_id=1")
cur.execute("INSERT INTO asset_category (category_code, category_name, parent_id, status, del_flag) "
            "VALUES ('PH2_TMP','脏数据',0,'0','0')")
cur.execute("DELETE FROM asset_loan WHERE loan_id=1")
cur.close()
conn.close()
client = redis.Redis(host=config["redis"]["host"], port=config["redis"]["port"], db=env["redis_db"])
client.set("dirty:key", "1")
Path(env["upload_dir"], "dirty.txt").write_text("x", encoding="utf-8")
print("已制造脏数据：1 行改名 / 1 行新增 / 1 行删除 / 1 个 Redis key / 1 个文件")

# 2) 恢复两次
first = restore("env_a", "snapshot_v1")
second = restore("env_a", "snapshot_v1")
print("两次指纹一致：", first["fingerprint"] == second["fingerprint"] == meta["fingerprint"])
print("两次耗时(ms)：", first["total_ms"], second["total_ms"])

# 3) 残留检查
conn = connect(db, config)
cur = conn.cursor()
cur.execute("SELECT COUNT(*) FROM asset_category WHERE category_code='PH2_TMP'")
leftover_row = cur.fetchone()[0]
cur.execute("SELECT device_name FROM asset_device WHERE device_id=1")
restored_name = cur.fetchone()[0]
cur.execute("SELECT COUNT(*) FROM asset_loan WHERE loan_id=1")
restored_loan = cur.fetchone()[0]
cur.close()
conn.close()
print("残留脏行：", leftover_row, "| 设备名恢复：", restored_name, "| 被删借用恢复：", restored_loan)
print("Redis key 还在：", client.exists("dirty:key") == 1)
print("上传目录文件还在：", Path(env["upload_dir"], "dirty.txt").exists())

