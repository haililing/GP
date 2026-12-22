# -*- coding: utf-8 -*-
"""P12：并发与幂等（A08/A11/A16/A23/A35）的显式覆盖与全局不变量。

并发场景**不能**用单 Worker 串行结果代替，也不该在 Worker 里跑。这里做两件事：

1. 显式登记每条验收 ID 对应的直接并发/幂等用例，并断言它们真的存在（防止被静默删除/
   改名后没人发现）。为什么不在本文件重写一遍：那些用例各自带完整业务前置（合同/到货/
   建账/预约/调拨），复制一份既慢又会让两处的断言漂移；这里做「存在性 + 归属」的硬门禁。
2. 在库级检查并发最容易留下的三类残骸：一物多主（同一设备多条有效实物占用）、
   经费重复预占（项目汇总与占用明细不等）、同一来源多条有效限制。
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.p12

HERE = Path(__file__).resolve().parent

# 验收 ID -> (文件, 用例名, 该用例证明什么)
CONCURRENCY_CASES = {
    "A08": ("test_purchase.py", "test_concurrent_final_approval_does_not_overreserve_fund",
            "两个申请并发最终批准，不超占同一经费余额"),
    "A11": ("test_registration.py", "test_concurrent_duplicate_registration_single_asset",
            "同一来源单元并发建账，只生成一台正式资产"),
    "A16": ("test_usage_loan.py", "test_parallel_loan_and_reservation_one_winner",
            "预约/借用四路并发抢同一时段，只有一条占用成立"),
    "A23": ("test_transfer_custody.py", "test_concurrent_receive_and_idempotent_replay",
            "调拨并发接收与同键重放只产生一次归属变更"),
    "A35": ("test_usage_loan.py", "test_idempotent_replay_and_version_guard",
            "同键重试返回同一结果，失效版本被拒绝"),
}


def _collect(explicit_path: str) -> set[str]:
    proc = subprocess.run(
        [sys.executable, "-m", "pytest", explicit_path, "--collect-only", "-q"],
        cwd=str(HERE.parents[2]), capture_output=True, text=True, timeout=120,
    )
    assert proc.returncode == 0, f"收集 {explicit_path} 失败：{proc.stdout[-500:]}"
    return {line.strip() for line in proc.stdout.splitlines() if "::" in line}


def test_required_concurrency_cases_present():
    """五个并发/幂等 ID 必须有真实用例，且仍在会跑的目录里。"""
    missing = []
    for code, (filename, test_name, _purpose) in CONCURRENCY_CASES.items():
        path = HERE / filename
        if not path.exists():
            missing.append(f"{code}: 文件 {filename} 不存在")
            continue
        source = path.read_text(encoding="utf-8")
        if f"def {test_name}(" not in source:
            missing.append(f"{code}: {filename} 里找不到 {test_name}")
            continue
        nodes = _collect(str(path))
        if not any(node.endswith(f"::{test_name}") for node in nodes):
            missing.append(f"{code}: {test_name} 未被 pytest 收集（被跳过/条件收集？）")
    assert not missing, "并发覆盖缺失：\n" + "\n".join(missing)


def test_no_device_has_two_active_physical_holders(client):
    """一物不能多主：同一设备最多一条 ACTIVE 且 physical 的占用。"""
    rows = client.db_read(
        "SELECT device_id, COUNT(*) AS c, GROUP_CONCAT(source_type) AS kinds "
        "FROM asset_device_occupancy WHERE occupancy_status='ACTIVE' AND physical=1 "
        "GROUP BY device_id HAVING c > 1")
    assert not rows, f"同一设备存在多条有效实物占用：{rows[:5]}"


def test_fund_project_totals_equal_active_reservations(client):
    """经费汇总必须与占用明细一一对应：重复预占/漏释放都会让两者不等。"""
    problems = []
    rows = client.db_read(
        "SELECT p.project_id, p.reserved_amount, p.committed_amount, "
        "       COALESCE(r.reserved, 0) AS detail_reserved, "
        "       COALESCE(r.committed, 0) AS detail_committed "
        "FROM asset_fund_project p LEFT JOIN ("
        "  SELECT project_id, "
        "         SUM(CASE WHEN status='RESERVED' THEN amount - released_amount ELSE 0 END) AS reserved, "
        "         SUM(CASE WHEN status='COMMITTED' THEN amount - released_amount ELSE 0 END) AS committed "
        "  FROM asset_fund_reservation GROUP BY project_id"
        ") r ON r.project_id = p.project_id")
    for row in rows:
        if abs(float(row["reserved_amount"]) - float(row["detail_reserved"])) > 0.005:
            problems.append(f"项目 {row['project_id']} 预占汇总 {row['reserved_amount']} "
                            f"!= 明细 {row['detail_reserved']}")
        if abs(float(row["committed_amount"]) - float(row["detail_committed"])) > 0.005:
            problems.append(f"项目 {row['project_id']} 承诺汇总 {row['committed_amount']} "
                            f"!= 明细 {row['detail_committed']}")
    assert not problems, "\n".join(problems)


def test_active_restrictions_unique_per_source(client):
    """同一来源（维修/安全/盘点/停用）最多一条有效限制；重复会让释放只成功一半。"""
    rows = client.db_read(
        "SELECT source_type, source_id, device_id, COUNT(*) AS c "
        "FROM asset_device_restriction WHERE active_marker=0 "
        "GROUP BY source_type, source_id, device_id HAVING c > 1")
    assert not rows, f"同一来源存在多条有效限制：{rows[:5]}"


def test_no_negative_fund_amounts(client):
    """并发扣减最常见的残骸是负额度：出现即说明扣减顺序/幂等有问题。"""
    rows = client.db_read(
        "SELECT project_id, reserved_amount, committed_amount, approved_amount "
        "FROM asset_fund_project WHERE reserved_amount < 0 OR committed_amount < 0 "
        "OR approved_amount < 0")
    assert not rows, f"经费出现负值：{rows[:5]}"
