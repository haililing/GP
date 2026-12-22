"""A 系统改造验收：pytest 共享夹具。

缺配置时**直接失败**（不是 SKIP）：全部 SKIP 不能被读成通过。
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from scripts.verify.sut_a_redesign.client import SutClient  # noqa: E402
from scripts.verify.sut_a_redesign.config import RuntimeConfigMissing, load_runtime  # noqa: E402


def pytest_configure(config: pytest.Config) -> None:
    config.addinivalue_line("markers", "p0: P0 基线核实（只读）")
    config.addinivalue_line("markers", "p1: P1 组织/权限/旧旁路隔离")
    config.addinivalue_line("markers", "p2: P2 购置申请/审批/经费")
    config.addinivalue_line("markers", "p3: P3 采购/合同/到货/验收")
    config.addinivalue_line("markers", "p4: P4 建账/财务/保管")
    config.addinivalue_line("markers", "p5: P5 使用/预约/借还")
    config.addinivalue_line("markers", "p6: P6 维修/保养/校准")
    config.addinivalue_line("markers", "p7: P7 保管变更/调拨")
    config.addinivalue_line("markers", "p8: P8 盘点/差异")
    config.addinivalue_line("markers", "p9: P9 停用/处置/核销")
    config.addinivalue_line("markers", "p10: P10 安全检查/整改")
    config.addinivalue_line("markers", "p11: P11 工作台/档案/报表")
    config.addinivalue_line("markers", "p12: P12 迁移/环境/平台验收")


@pytest.fixture(scope="session")
def runtime():
    try:
        return load_runtime()
    except RuntimeConfigMissing as exc:  # 明确失败，不静默跳过
        pytest.fail(str(exc))


@pytest.fixture(scope="session")
def client(runtime):
    return SutClient(runtime)


@pytest.fixture(scope="session")
def run_key(runtime) -> str:
    return os.environ.get("A_REDESIGN_RUN_KEY") or runtime.run_key
