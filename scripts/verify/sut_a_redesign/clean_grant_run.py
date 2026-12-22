"""按 runKey 精确清理页面验收产生的授权夹具。

注意：**不要**用 `reason like 'AI_AUTO_TEST_AREDESIGN_%'` 这种整前缀谓词 ——
它会连 prepare_accounts.py 建的 FIXTURE 引导授权一起删掉，导致所有夹具账号瞬间失去业务范围。
只允许 `AI_AUTO_TEST_AREDESIGN_<runKey>%`。
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from scripts.verify.sut_a_redesign.client import SutClient  # noqa: E402


def main() -> None:
    run_key = sys.argv[1] if len(sys.argv) > 1 else ""
    if not run_key:
        raise SystemExit("用法: clean_grant_run.py <runKey>")
    prefix = f"AI_AUTO_TEST_AREDESIGN_{run_key}%"
    client = SutClient()
    rows = client.db_read(
        "select grant_id, grant_code, status from asset_business_grant where reason like %s", (prefix,))
    print("found", len(rows), "for", run_key)
    for r in rows:
        print("delete", r["grant_code"], r["status"])
        client.db_exec("delete from asset_business_grant_role where grant_id=%s", (r["grant_id"],))
        client.db_exec("delete from asset_business_grant_event where grant_id=%s", (r["grant_id"],))
        client.db_exec("delete from asset_business_grant where grant_id=%s", (r["grant_id"],))
    left = client.db_scalar(
        "select count(*) from asset_business_grant where reason like %s", (prefix,))
    print("remaining", left)
    fixture = client.db_scalar(
        "select count(*) from asset_business_grant where reason like 'AI_AUTO_TEST_AREDESIGN_FIXTURE%' "
        "and status='APPROVED'")
    print("fixture_grants_approved_still", fixture)


if __name__ == "__main__":
    main()
