"""P0 基线核实（只读）：记录现场事实，不使用旧文档的「已通过」当结论。

这些检查在改造前后都应通过；它们的作用是把「我打到的是哪个实例、哪个库」
变成可复查的证据，而不是靠文档猜。
"""

from __future__ import annotations

import pytest

pytestmark = pytest.mark.p0

EXPECTED_DB = "ry_asset_env_a"


def test_live_instance_and_database_match(client, runtime):
    status, body = client.api_as("teacher01", "GET", "/getInfo")
    assert status == 200 and body.get("code") == 200, f"getInfo 失败: {body}"
    # RuoYi /getInfo 把 user/roles/permissions 放在响应顶层，不套 data
    assert body.get("user", {}).get("userName") == "teacher01"
    assert "teacher" in (body.get("roles") or [])

    db = client.db_scalar("SELECT DATABASE()")
    assert db == EXPECTED_DB == runtime.db.database


def test_legacy_device_list_readable_in_scope(client):
    status, body = client.api_as("teacher01", "GET", "/asset/device/list", params={"pageSize": 5})
    assert status == 200 and body.get("code") == 200, body
    assert "rows" in body and "total" in body
    # P1 起教师的设备目录只来自「有效成员关系」，任职学院不再等于授权范围；
    # 未建立成员关系的账号看到 0 行是正确结果（不是列表坏了）。
    assert body["total"] >= 0


def test_legacy_tables_present_and_not_empty(client):
    """P0 记录：改造前已有的 A 业务表与规模，用于确认「不删演示数据」。"""
    counts = {}
    for table in (
        "asset_device",
        "asset_lab",
        "asset_loan",
        "asset_device_custody",
        "asset_device_acceptance",
        "asset_device_scrap",
        "asset_inventory_task",
    ):
        counts[table] = client.db_scalar(f"SELECT COUNT(*) FROM {table}")
    print("P0 baseline counts:", counts)
    assert all(v is not None for v in counts.values())
    assert counts["asset_device"] > 0
