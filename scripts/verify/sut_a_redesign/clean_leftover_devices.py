"""清掉历史失败运行遗留的 A 夹具设备（asset_code 以 AI_AUTO_TEST_AREDESIGN_ 开头）。

为什么需要：修 P1 夹具之前有三次运行在建完设备后失败，cleanup 没跑到，
留下 12 台 IN_STOCK 假设备。它们都带标识，可以用一条确定性谓词清干净：
先按设备 ID 删关联子记录，再删设备。不碰任何演示设备。
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from scripts.verify.sut_a_redesign.client import SutClient  # noqa: E402

PREFIX = "AI_AUTO_TEST_AREDESIGN_%"


def main() -> None:
    client = SutClient()
    dev_ids = [int(r["device_id"]) for r in client.db_read(
        "SELECT device_id FROM asset_device WHERE asset_code LIKE %s", (PREFIX,))]
    print("devices", len(dev_ids))
    if dev_ids:
        holders = ",".join(["%s"] * len(dev_ids))
        counts = {}
        counts["maintenance_execution"] = client.db_exec(
            f"DELETE FROM asset_maintenance_execution WHERE device_id IN ({holders})", dev_ids)
        counts["maintenance_record"] = client.db_exec(
            f"DELETE r FROM asset_maintenance_record r JOIN asset_maintenance_order o ON o.order_id=r.order_id "
            f"WHERE o.device_id IN ({holders})", dev_ids)
        counts["maintenance_order"] = client.db_exec(
            f"DELETE FROM asset_maintenance_order WHERE device_id IN ({holders})", dev_ids)
        counts["maintenance_plan"] = client.db_exec(
            f"DELETE FROM asset_maintenance_plan WHERE device_id IN ({holders})", dev_ids)
        counts["custody"] = client.db_exec(
            f"DELETE FROM asset_device_custody WHERE device_id IN ({holders})", dev_ids)
        counts["documents"] = client.db_exec(
            f"DELETE FROM asset_device_document WHERE device_id IN ({holders})", dev_ids)
        counts["occupancy"] = client.db_exec(
            f"DELETE FROM asset_device_occupancy WHERE device_id IN ({holders})", dev_ids) \
            if client.db_scalar("SELECT COUNT(*) FROM information_schema.tables "
                                "WHERE table_schema=DATABASE() AND table_name='asset_device_occupancy'") else 0
        counts["devices"] = client.db_exec(
            f"DELETE FROM asset_device WHERE device_id IN ({holders})", dev_ids)
        print(counts)
    left = client.db_scalar("SELECT COUNT(*) FROM asset_device WHERE asset_code LIKE %s", (PREFIX,))
    print("remaining", left)


if __name__ == "__main__":
    main()
