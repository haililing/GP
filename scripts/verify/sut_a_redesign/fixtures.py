"""P1 测试夹具：专用设备/工单/计划，全部带 AI_AUTO_TEST_AREDESIGN_<runKey> 标识。

规则：
- 只写「标了标识」的数据；不碰演示设备；
- 清理用确定性谓词（asset_code / loan_code / order_code 前缀 + device_id 关系），
  先存证据再删，清理失败要抛出来；
- 夹具创建走真实接口（不是直接插库），业务结论才可信。
"""

from __future__ import annotations

import json
import secrets
from pathlib import Path

EVIDENCE = Path(r"D:\GP-WebAutoTest\.local\aredesign\evidence")


def new_run_key() -> str:
    return "P1C" + secrets.token_hex(4).upper()


class Fixtures:
    def __init__(self, client, run_key: str):
        self.client = client
        self.run_key = run_key
        self.devices: list[dict] = []
        self.orders: list[int] = []
        self.plans: list[int] = []

    # ---------------- 创建 ----------------
    def device(self, seq: int, lab_id: int = 1, status: str = "IN_STOCK") -> dict:
        """夹具设备走「历史设备补录」入口。

        P4 起 `POST /asset/device` 已停用（新购必须走 P3 验收 → P4 建账），能直接建档的只剩
        历史补录：需要学校资产经办（REGISTRATION_CONFIRM + 校级范围）与来源依据，
        建档后 source_type=LEGACY。夹具照这条真实受控路径建数据，不保留旧后门。
        """
        code = f"AI_AUTO_TEST_AREDESIGN_{self.run_key}_D{seq:02d}"
        status_code, body = self.client.api_as("schclerk", "POST", "/asset/device/legacy-intake", {
            "assetCode": code,
            "deviceName": f"{code} 权限验证设备",
            "categoryId": 1,
            "labId": lab_id,
            "departmentId": 103,
            "location": "AI-FIXTURE",
            "purchasePrice": 1000.00,
            "statusReason": status,
            "sourceNote": f"{code} 夹具历史卡片",
            "remark": f"AI_AUTO_TEST_AREDESIGN_{self.run_key} P1 夹具，可整批清理",
        })
        if status_code != 200 or body.get("code") != 200:
            raise AssertionError(f"创建夹具设备失败: HTTP {status_code} {body.get('msg')}")
        row = self.client.db_read(
            "SELECT device_id, lab_id FROM asset_device WHERE asset_code=%s", (code,))
        assert row, "夹具设备未落库"
        dev = {"device_id": row[0]["device_id"], "lab_id": row[0]["lab_id"], "asset_code": code}
        self.devices.append(dev)
        return dev

    def pick_maintainable_device(self, lab_id: int = 1) -> dict:
        """挑一台「真实可报修」的现有设备。

        新建设备走 insertAssetDevice 一律落 IN_STOCK，而服务层规则要求报修前设备处于
        IN_USE 且没有有效借用/未结工单 —— 用夹具新建设备永远报不了修。
        所以这里复用库里已有的 IN_USE 设备：测试只新增一条带标识的工单，
        清理时按工单标识删记录，不改设备本身（insertOrder 不动设备状态，已核实）。
        """
        rows = self.client.db_read(
            """
            SELECT d.device_id, d.lab_id, d.asset_code
              FROM asset_device d
             WHERE d.lab_id = %s AND d.device_status = 'IN_USE' AND d.del_flag = '0'
               AND NOT EXISTS (SELECT 1 FROM asset_loan l
                                WHERE l.device_id = d.device_id AND l.del_flag = '0'
                                  AND l.loan_status IN ('APPROVED','BORROWED'))
               AND NOT EXISTS (SELECT 1 FROM asset_maintenance_order o
                                WHERE o.device_id = d.device_id AND o.del_flag = '0'
                                  AND o.maintenance_status IN ('PENDING','PROCESSING','ACCEPTANCE'))
             ORDER BY d.device_id
             LIMIT 1
            """, (lab_id,))
        if not rows:
            raise AssertionError(f"实验室 {lab_id} 没有可报修的 IN_USE 设备，夹具无法建立")
        return rows[0]

    def maintenance_order(self, device_id: int, reporter: str = "teacher01") -> int:
        # 真实报修入口是 POST /asset/maintenance（AssetMaintenanceController），
        # 不是 /asset/maintenance/orders —— 后者不存在，Spring 回 "POST not supported"。
        status, body = self.client.api_as(reporter, "POST", "/asset/maintenance", {
            "deviceId": device_id,
            "faultLevel": "NORMAL",
            "faultDescription": f"AI_AUTO_TEST_AREDESIGN_{self.run_key} 夹具工单",
        })
        if status != 200 or body.get("code") != 200:
            raise AssertionError(f"创建夹具工单失败: HTTP {status} {body.get('msg')}")
        oid = self.client.db_scalar(
            "SELECT MAX(order_id) FROM asset_maintenance_order WHERE device_id=%s", (device_id,))
        self.orders.append(int(oid))
        return int(oid)

    def maintenance_plan(self, device_id: int, assignee: str = "technician01",
                         creator: str = "lab_manager01") -> int:
        assignee_id = self.client.user_id(assignee)
        # 保养计划入口是 /asset/maintenance-plans（AssetMaintenancePlanController）。
        # 能力 PLAN_MANAGE 只给实验室负责人/资产员，设备管理员（asset_manager）没有 —— 实测 403。
        status, body = self.client.api_as(creator, "POST", "/asset/maintenance-plans", {
            "deviceId": device_id,
            "planName": f"AI_AUTO_TEST_AREDESIGN_{self.run_key} 夹具保养",
            "cycleDays": 30,
            "nextDueDate": "2027-01-31",
            "assigneeUserId": assignee_id,
        })
        if status != 200 or body.get("code") != 200:
            raise AssertionError(f"创建夹具保养计划失败: HTTP {status} {body.get('msg')}")
        pid = self.client.db_scalar(
            "SELECT MAX(plan_id) FROM asset_maintenance_plan WHERE device_id=%s", (device_id,))
        self.plans.append(int(pid))
        return int(pid)

    # ---------------- 证据与清理 ----------------
    def evidence(self, extra: dict | None = None) -> Path:
        EVIDENCE.mkdir(parents=True, exist_ok=True)
        path = EVIDENCE / f"p1c-fixtures-{self.run_key}.json"
        payload = {
            "runKey": self.run_key,
            "devices": self.devices,
            "orders": self.orders,
            "plans": self.plans,
        }
        if extra:
            payload.update(extra)
        path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        return path

    def cleanup(self) -> dict:
        prefix = f"AI_AUTO_TEST_AREDESIGN_{self.run_key}_"
        counts = {}
        # 关系型清理：先删子记录，再删设备（谓词限定在本轮设备 ID 与工单标识上）
        dev_ids = [d["device_id"] for d in self.devices]
        # 工单可能挂在现有演示设备上，所以按 runKey 的故障描述标识删，不能只按设备 ID 删
        if self.orders:
            order_holders = ",".join(["%s"] * len(self.orders))
            counts["maintenance_record"] = self.client.db_exec(
                f"DELETE FROM asset_maintenance_record WHERE order_id IN ({order_holders})", self.orders)
        else:
            counts["maintenance_record"] = 0
        counts["maintenance_order_by_mark"] = self.client.db_exec(
            "DELETE FROM asset_maintenance_order WHERE fault_description LIKE %s",
            (f"AI_AUTO_TEST_AREDESIGN_{self.run_key}%",))
        if dev_ids:
            placeholders = ",".join(["%s"] * len(dev_ids))
            # asset_maintenance_execution 只有 plan_id，没有 order_id（2026-12-06 实测列名），
            # 所以执行记录按本轮计划的 plan_id 删，不能按工单删。
            plan_ids = [p for p in self.plans]
            if plan_ids:
                plan_holders = ",".join(["%s"] * len(plan_ids))
                counts["maintenance_execution"] = self.client.db_exec(
                    f"DELETE FROM asset_maintenance_execution WHERE plan_id IN ({plan_holders})", plan_ids)
            else:
                counts["maintenance_execution"] = 0
            counts["maintenance_order"] = self.client.db_exec(
                f"DELETE FROM asset_maintenance_order WHERE device_id IN ({placeholders})", dev_ids)
            counts["maintenance_plan"] = self.client.db_exec(
                f"DELETE FROM asset_maintenance_plan WHERE device_id IN ({placeholders})", dev_ids)
            counts["custody"] = self.client.db_exec(
                f"DELETE FROM asset_device_custody WHERE device_id IN ({placeholders})", dev_ids)
            counts["documents"] = self.client.db_exec(
                f"DELETE FROM asset_device_document WHERE device_id IN ({placeholders})", dev_ids)
            counts["devices"] = self.client.db_exec(
                "DELETE FROM asset_device WHERE asset_code LIKE %s", (prefix + "%",))
        left_devices = self.client.db_scalar(
            "SELECT COUNT(*) FROM asset_device WHERE asset_code LIKE %s", (prefix + "%",))
        left_orders = self.client.db_scalar(
            "SELECT COUNT(*) FROM asset_maintenance_order WHERE fault_description LIKE %s",
            (f"AI_AUTO_TEST_AREDESIGN_{self.run_key}%",))
        counts["remaining_devices"] = int(left_devices or 0)
        counts["remaining_orders"] = int(left_orders or 0)
        return counts
