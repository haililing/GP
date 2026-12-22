"""清掉「已无对应单据」的孤儿论证行（历史失败运行留下）。

谓词：asset_purchase_argument.purchase_id 在 asset_purchase 里不存在。
只删这类孤儿，不碰任何仍在使用的论证记录。
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from scripts.verify.sut_a_redesign.client import SutClient  # noqa: E402


def main() -> None:
    client = SutClient()
    orphan_args = [int(r["argument_id"]) for r in client.db_read(
        "SELECT a.argument_id FROM asset_purchase_argument a "
        "LEFT JOIN asset_purchase p ON p.purchase_id = a.purchase_id "
        "WHERE p.purchase_id IS NULL")]
    print("orphan arguments", len(orphan_args))
    if orphan_args:
        holders = ",".join(["%s"] * len(orphan_args))
        client.db_exec(f"DELETE FROM asset_argument_member WHERE argument_id IN ({holders})", orphan_args)
        client.db_exec(f"DELETE FROM asset_purchase_argument WHERE argument_id IN ({holders})", orphan_args)
    left = client.db_scalar("SELECT COUNT(*) FROM asset_purchase_argument")
    print("arguments left", left)


if __name__ == "__main__":
    main()
