"""为 P3 浏览器取证（probe_p3_ui.py）准备只读页面需要的两张单据。

为什么要单独准备：探针是**只读**的，但页面上的「复核对话框」「待验收单元」这些状态
只能在真实业务链路里走到，不能靠直接改库造出来（那样取证的就是假状态）。

产出（都带 AI_AUTO_TEST_AREDESIGN_<runKey> 标识；探针跑完后整库 restore 即可清掉）：
  1. 一张停在 CONTRACT_REVIEW 的采购：合同已送审、复核人=schappr，用来取证复核对话框；
  2. 一张 ACTIVE 的采购：三台到货、单元推进到待验收、已发起验收（PENDING），
     用来取证验收页/候选面板/旧 pass-fail 封堵。

用法：
    .venv\\Scripts\\python.exe scripts/verify/sut_a_redesign/seed_p3_probe_fixtures.py
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from scripts.verify.sut_a_redesign.client import SutClient  # noqa: E402
from scripts.verify.sut_a_redesign.fixtures import new_run_key  # noqa: E402
from scripts.verify.sut_a_redesign.test_purchase import PurchaseFixture  # noqa: E402
from scripts.verify.sut_a_redesign.test_procurement import ProcFixture  # noqa: E402

EVIDENCE = Path(r"D:\GP-WebAutoTest\.local\aredesign\evidence")


def main() -> int:
    client = SutClient()
    run_key = new_run_key()
    pf = PurchaseFixture(client, run_key)
    flow = ProcFixture(client, run_key, pf)

    # 1) 停在复核中的采购（复核人 schappr）
    ap1 = flow.approved_purchase(total=20000.0, quantity=2, suffix="-probe-review")
    proc1 = flow.create_procurement(ap1)
    pid1 = int(proc1["procurementId"])
    flow.assign(pid1)
    flow.save_contract(pid1, flow.lines_for(ap1))
    flow.submit_contract(pid1, reviewer="schappr")
    detail1 = flow.detail(pid1)
    assert detail1["procurement"]["status"] == "CONTRACT_REVIEW", detail1["procurement"]

    # 2) 已生效 + 三台到货 + 待验收（验收页/候选面板取证）
    ap2 = flow.approved_purchase(total=30000.0, quantity=3, suffix="-probe-acceptance")
    proc2 = flow.create_procurement(ap2)
    pid2 = int(proc2["procurementId"])
    flow.assign(pid2)
    contract_id = flow.activate_contract(pid2, flow.lines_for(ap2))
    line_id = int(flow.detail(pid2)["lines"][0]["lineId"])
    receipt = flow.register_receipt(pid2, line_id, 3, prefix="PROBE")
    receipt_id = int(receipt["receiptId"])
    unit_ids = [int(u) for u in receipt["unitIds"]]
    for unit_id in unit_ids:
        flow.prepare_unit(receipt_id, unit_id)
    created = flow.from_units(unit_ids, reviewer="lab_manager01", members=("technician01",))
    acceptance_ids = [int(a) for a in created["acceptanceIds"]]

    payload = {
        "runKey": run_key,
        "reviewProcurementId": pid1,
        "reviewContractId": flow.detail(pid1)["contractId"],
        "activeProcurementId": pid2,
        "activeContractId": contract_id,
        "receiptId": receipt_id,
        "unitIds": unit_ids,
        "acceptanceIds": acceptance_ids,
        "purchaseIds": pf.ids,
    }
    EVIDENCE.mkdir(parents=True, exist_ok=True)
    path = EVIDENCE / f"p3-probe-fixtures-{run_key}.json"
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    print("evidence", path)
    return 0


if __name__ == "__main__":
    sys.exit(main())
