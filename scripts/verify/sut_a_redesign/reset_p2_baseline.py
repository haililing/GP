"""P2 数据卫生：复原 049 种子经费额度、清掉历史幂等回执。

并发用例会临时改 approved_amount；如果某次运行中途失败没走到 cleanup，
额度就会漂。这个脚本把 seed 值写回去，并清掉带 runKey 前缀的回执。
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from scripts.verify.sut_a_redesign.client import SutClient  # noqa: E402

SEED = {"project_code": "FP-2026-INFO-001", "approved_amount": 500000.00}


def main() -> None:
    client = SutClient()
    for pattern in ("P1C%", "P1UI%", "P2%", "default%"):
        client.db_exec("DELETE FROM asset_command_receipt WHERE idempotency_key LIKE %s", (pattern,))
    client.db_exec(
        "UPDATE asset_fund_project SET approved_amount=%s, reserved_amount=0.00, committed_amount=0.00 "
        "WHERE project_code=%s", (SEED["approved_amount"], SEED["project_code"]))
    rows = client.db_read(
        "SELECT project_id, project_code, approved_amount, reserved_amount, committed_amount "
        "FROM asset_fund_project")
    print(rows)
    print("receipts_left", client.db_scalar("SELECT COUNT(*) FROM asset_command_receipt"))


if __name__ == "__main__":
    main()
