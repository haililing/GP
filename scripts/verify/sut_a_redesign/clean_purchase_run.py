"""按 runKey 精确清理购置申请夹具（含审批实例/任务/事件、版本、明细、预占与回执）。

用法：python clean_purchase_run.py <runKey>
注意：只认 `AI_AUTO_TEST_AREDESIGN_<runKey>%`，不要用整前缀，避免误删别的批次。
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from scripts.verify.sut_a_redesign.client import SutClient  # noqa: E402


def main() -> None:
    if len(sys.argv) < 2:
        raise SystemExit("用法: clean_purchase_run.py <runKey>")
    run_key = sys.argv[1]
    client = SutClient()
    ids = [int(r["purchase_id"]) for r in client.db_read(
        "SELECT purchase_id FROM asset_purchase WHERE title LIKE %s",
        (f"AI_AUTO_TEST_AREDESIGN_{run_key}%",))]
    print("purchases", ids)
    if ids:
        holders = ",".join(["%s"] * len(ids))
        client.db_exec(f"DELETE e FROM asset_approval_event e JOIN asset_approval_instance i "
                       f"ON i.instance_id=e.instance_id WHERE i.business_id IN ({holders})", ids)
        client.db_exec(f"DELETE t FROM asset_approval_task t JOIN asset_approval_instance i "
                       f"ON i.instance_id=t.instance_id WHERE i.business_id IN ({holders})", ids)
        client.db_exec(f"DELETE FROM asset_approval_instance WHERE business_id IN ({holders})", ids)
        reserved = client.db_read(
            f"SELECT project_id, amount, status FROM asset_fund_reservation "
            f"WHERE purchase_id IN ({holders})", ids)
        for row in reserved:
            if row["status"] in ("RESERVED", "COMMITTED"):
                client.db_exec(
                    "UPDATE asset_fund_project SET reserved_amount = reserved_amount - %s "
                    "WHERE project_id=%s", (row["amount"], row["project_id"]))
        client.db_exec(f"DELETE FROM asset_fund_reservation WHERE purchase_id IN ({holders})", ids)
        # 论证表也要按 purchase 清（先子后父），否则只删单据会留下孤儿论证行
        client.db_exec(f"DELETE m FROM asset_argument_member m JOIN asset_purchase_argument a "
                       f"ON a.argument_id=m.argument_id WHERE a.purchase_id IN ({holders})", ids)
        client.db_exec(f"DELETE FROM asset_purchase_argument WHERE purchase_id IN ({holders})", ids)
        client.db_exec(f"DELETE l FROM asset_purchase_line l JOIN asset_purchase_version v "
                       f"ON v.version_id=l.version_id WHERE v.purchase_id IN ({holders})", ids)
        client.db_exec(f"DELETE FROM asset_purchase_version WHERE purchase_id IN ({holders})", ids)
        client.db_exec(f"DELETE FROM asset_purchase WHERE purchase_id IN ({holders})", ids)
    client.db_exec("DELETE FROM asset_command_receipt WHERE idempotency_key LIKE %s",
                   (f"{run_key}%",))
    left = client.db_scalar("SELECT COUNT(*) FROM asset_purchase WHERE title LIKE %s",
                            (f"AI_AUTO_TEST_AREDESIGN_{run_key}%",))
    print("remaining", left)


if __name__ == "__main__":
    main()

