"""数据卫生快照：跑完验收后确认没有残留夹具（P2 收尾用）。

用法：python scripts/verify/sut_a_redesign/hygiene_snapshot.py
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from scripts.verify.sut_a_redesign.client import SutClient  # noqa: E402


def main() -> None:
    client = SutClient()
    checks = {
        "purchase": "SELECT COUNT(*) FROM asset_purchase WHERE title LIKE 'AI_AUTO_TEST%'",
        "argument": "SELECT COUNT(*) FROM asset_purchase_argument",
        "argument_member": "SELECT COUNT(*) FROM asset_argument_member",
        "delegate": "SELECT COUNT(*) FROM asset_approval_delegate",
        "reservation": "SELECT COUNT(*) FROM asset_fund_reservation",
        "device": "SELECT COUNT(*) FROM asset_device WHERE asset_code LIKE 'AI_AUTO_TEST%'",
    }
    out = {name: int(client.db_scalar(sql) or 0) for name, sql in checks.items()}
    out["fund"] = client.db_read(
        "SELECT project_code, approved_amount, reserved_amount, committed_amount "
        "FROM asset_fund_project ORDER BY project_id")
    print(json.dumps(out, ensure_ascii=False, default=str, indent=2))
    bad = {k: v for k, v in out.items() if isinstance(v, int) and v != 0}
    print("LEFT_OVER", bad if bad else "none")


if __name__ == "__main__":
    main()
