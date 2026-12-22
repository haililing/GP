"""P2 补验：撤回（列表页按钮对应的命令）真的把单据退回草稿并作废待办。

不写进 test_purchase.py 是为了保持 9 条验收稳定；这里单独跑一次并留证据。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from scripts.verify.sut_a_redesign.client import SutClient  # noqa: E402
from scripts.verify.sut_a_redesign.fixtures import new_run_key  # noqa: E402
from scripts.verify.sut_a_redesign.test_purchase import PurchaseFixture  # noqa: E402


def main() -> None:
    client = SutClient()
    run_key = new_run_key()
    pf = PurchaseFixture(client, run_key)
    out: dict[str, object] = {"runKey": run_key}
    try:
        created = pf.create(total=15000.0, title_suffix="-withdraw")
        pf.submit(created["purchaseId"])
        detail = pf.detail(created["purchaseId"])
        out["status_after_submit"] = detail["status"]
        out["tasks_after_submit"] = len([t for t in pf.pending_tasks("lab_manager01")
                                         if t["businessId"] == created["purchaseId"]])
        status, body = client.api_as("teacher01", "POST",
                                     f"/asset/purchases/{created['purchaseId']}/withdraw",
                                     {"version": detail["version"],
                                      "idempotencyKey": f"{run_key}-wd-{created['purchaseId']}"})
        out["withdraw_http"] = status
        out["withdraw_code"] = body.get("code")
        after = pf.detail(created["purchaseId"])
        out["status_after_withdraw"] = after["status"]
        out["tasks_after_withdraw"] = len([t for t in pf.pending_tasks("lab_manager01")
                                           if t["businessId"] == created["purchaseId"]])
        assert after["status"] in ("DRAFT", "WITHDRAWN"), after["status"]
        assert out["tasks_after_withdraw"] == 0, "撤回后不应再有待办"
    finally:
        out["cleanup"] = pf.cleanup()
    path = Path(r"D:\GP-WebAutoTest\.local\aredesign\evidence") / f"p2-withdraw-{run_key}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(out, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    print(json.dumps(out, ensure_ascii=False, default=str))


if __name__ == "__main__":
    main()
