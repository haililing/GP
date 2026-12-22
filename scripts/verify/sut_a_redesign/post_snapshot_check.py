"""快照重建后自检：夹具账号、授权、P2 表是否还在。"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from scripts.verify.sut_a_redesign.client import SutClient  # noqa: E402


def main() -> None:
    c = SutClient()
    print("fixture_users", c.db_scalar(
        "SELECT COUNT(*) FROM sys_user WHERE user_name LIKE 'ai_are_%'"))
    print("approved_grants", c.db_scalar(
        "SELECT COUNT(*) FROM asset_business_grant WHERE status='APPROVED'"))
    print("p2_tables", c.db_scalar(
        "SELECT COUNT(*) FROM information_schema.tables WHERE table_schema=DATABASE() "
        "AND table_name LIKE 'asset_purchase%'"))
    print("p2_closeout_tables", c.db_scalar(
        "SELECT COUNT(*) FROM information_schema.tables WHERE table_schema=DATABASE() "
        "AND table_name IN ('asset_purchase_argument','asset_argument_member','asset_approval_delegate')"))
    print("fund_projects", c.db_read(
        "SELECT project_code, approved_amount FROM asset_fund_project"))


if __name__ == "__main__":
    main()
