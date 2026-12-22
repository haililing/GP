"""P3 页面探针的夹具前置：只做「页面做不到」的那几步，其余留给页面。

## 为什么需要它

`probe_p3_ui.py` 历史上是**只读**探针，于是三条断言因为没有数据只能 SKIP：

1. `receipt.units_edit` —— 需要一张「合同行可到货数量 > 0」的采购；
2. `receipt.select_unit_enables_acceptance` —— 需要至少一台 `READY_FOR_ACCEPTANCE` 实物单元；
3. `acceptance.legacy_blocked` —— 需要一张页面第一页可见的 `PENDING` 验收单。

这三样都不能靠直接插业务表伪造（那样取证的是假状态）。本模块只做页面确实做不到、或做一遍
成本远大于收益的前置：**购置申请走到批准 → 建采购 → 指派 → 合同生效**（已在 P2/P3 pytest
与 Worker 里被单独覆盖）。之后：

* 到货登记、序列号行加/删、单元推进到「待验收」、勾选发起验收 —— 全部由 `probe_p3_ui.py`
  在真实页面上点（这才是本轮要补的页面证据）；
* 验收页的旧 pass/fail 停用提示 —— 由探针点新建出来的 PENDING 验收单取证。

## 标识与清理（AGENTS.md 规则 5）

`run_key` 形如 `P3UI20261209_183000`，申请标题前缀 `AI_AUTO_TEST_AREDESIGN_<run_key>`。
清理复用 `ProcFixture.cleanup()`（先写证据 JSON，再按申请标题谓词反查 procurement / contract /
receipt / unit / acceptance / 审批实例，最后把经费额度按预占行回退），并打印清理前后计数。

## 用法

    # 只建前置（不跑页面），打印夹具 JSON
    .venv\\Scripts\\python.exe scripts/verify/sut_a_redesign/seed_p3_ui_fixtures.py --prepare --env env_b
    # 按标识清理（默认 dry-run，先看要删什么）
    ... --cleanup --run-key P3UI20261209_183000 --env env_b
    ... --cleanup --run-key P3UI20261209_183000 --env env_b --apply
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from scripts.verify.sut_a_redesign.client import SutClient  # noqa: E402
from scripts.verify.sut_a_redesign.config import load_runtime_env  # noqa: E402
from scripts.verify.sut_a_redesign.test_procurement import ProcFixture  # noqa: E402
from scripts.verify.sut_a_redesign.test_purchase import PurchaseFixture  # noqa: E402

EVIDENCE = Path(r"D:\GP-WebAutoTest\.local\aredesign\evidence")


def new_run_key() -> str:
    return "P3UI" + datetime.now().strftime("%Y%m%d_%H%M%S")


def mark_of(run_key: str) -> str:
    return f"AI_AUTO_TEST_AREDESIGN_{run_key}"


def fixtures(client: SutClient, run_key: str) -> tuple[PurchaseFixture, ProcFixture]:
    pf = PurchaseFixture(client, run_key)
    return pf, ProcFixture(client, run_key, pf)


def prepare(client: SutClient, run_key: str, quantity: int = 3,
            total: float = 30000.0, lab_id: int = 1, college_id: int = 1) -> dict[str, Any]:
    """建一张「合同已生效、可到货 = quantity、尚无到货」的采购，供页面到货/验收取证。"""
    pf, flow = fixtures(client, run_key)
    ap = flow.approved_purchase(total=total, quantity=quantity, suffix="-p3ui")
    procurement = flow.create_procurement(ap)
    pid = int(procurement["procurementId"])
    flow.assign(pid)
    contract_id = flow.activate_contract(pid, flow.lines_for(ap))
    detail = flow.detail(pid)
    lines = detail.get("lines") or []
    assert lines, f"采购 #{pid} 详情没有合同明细，到货页无法取证：{sorted(detail)}"
    line = lines[0]
    remaining = int(line.get("quantity") or 0) - int(line.get("receivedQuantity") or 0)
    assert remaining > 0, f"合同行剩余可到货 {remaining}，到货登记区不会展开"
    return {
        "runKey": run_key,
        "mark": mark_of(run_key),
        "envDatabase": client.runtime.db.database,
        "backend": client.runtime.base_url,
        "purchaseIds": pf.ids,
        "purchaseId": ap["purchaseId"],
        "procurementId": pid,
        "procurementCode": (detail.get("procurement") or {}).get("procurementCode"),
        "contractId": contract_id,
        "lineId": int(line["lineId"]),
        "lineQuantity": int(line.get("quantity") or 0),
        "remaining": remaining,
        "labId": lab_id,
        "collegeId": college_id,
        "reviewerAlias": "lab_manager01",
        "memberAlias": "technician01",
    }


def predicate_counts(client: SutClient, run_key: str) -> dict[str, int]:
    prefix = mark_of(run_key) + "%"
    return {
        "purchase": int(client.db_scalar(
            "SELECT COUNT(*) FROM asset_purchase WHERE title LIKE %s", (prefix,)) or 0),
        "procurement": int(client.db_scalar(
            "SELECT COUNT(*) FROM asset_procurement p JOIN asset_purchase u ON u.purchase_id = p.purchase_id "
            "WHERE u.title LIKE %s", (prefix,)) or 0),
        "contract": int(client.db_scalar(
            "SELECT COUNT(*) FROM asset_contract c JOIN asset_procurement p ON p.procurement_id = c.procurement_id "
            "JOIN asset_purchase u ON u.purchase_id = p.purchase_id WHERE u.title LIKE %s", (prefix,)) or 0),
        "receipt": int(client.db_scalar(
            "SELECT COUNT(*) FROM asset_receipt r JOIN asset_procurement p ON p.procurement_id = r.procurement_id "
            "JOIN asset_purchase u ON u.purchase_id = p.purchase_id WHERE u.title LIKE %s", (prefix,)) or 0),
        "unit": int(client.db_scalar(
            "SELECT COUNT(*) FROM asset_receipt_unit ru "
            "JOIN asset_procurement p ON p.procurement_id = ru.procurement_id "
            "JOIN asset_purchase u ON u.purchase_id = p.purchase_id WHERE u.title LIKE %s", (prefix,)) or 0),
        "acceptance": int(client.db_scalar(
            "SELECT COUNT(*) FROM asset_device_acceptance a "
            "JOIN asset_receipt_unit ru ON ru.unit_id = a.source_unit_id "
            "JOIN asset_procurement p ON p.procurement_id = ru.procurement_id "
            "JOIN asset_purchase u ON u.purchase_id = p.purchase_id WHERE u.title LIKE %s", (prefix,)) or 0),
        "approval_instance": int(client.db_scalar(
            "SELECT COUNT(*) FROM asset_approval_instance i JOIN asset_purchase u "
            "ON u.purchase_id = i.business_id WHERE u.title LIKE %s", (prefix,)) or 0),
    }


def cleanup(client: SutClient, run_key: str, apply: bool = False) -> dict[str, Any]:
    before = predicate_counts(client, run_key)
    if not apply:
        return {"runKey": run_key, "dryRun": True, "before": before,
                "note": "加 --apply 才真删（先存证据后清理）"}
    pf, flow = fixtures(client, run_key)
    result = flow.cleanup()
    result["runKey"] = run_key
    result["before"] = before
    result["after"] = predicate_counts(client, run_key)
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description="P3 页面探针夹具（前置/清理）")
    parser.add_argument("--env", default="env_b", help="目标环境代码，默认 env_b")
    parser.add_argument("--prepare", action="store_true", help="建前置（批准申请→采购→合同生效）")
    parser.add_argument("--cleanup", action="store_true", help="按 runKey 清理")
    parser.add_argument("--run-key", default=None, help="清理时指定 runKey（默认新建一个）")
    parser.add_argument("--apply", action="store_true", help="清理时真删")
    parser.add_argument("--quantity", type=int, default=3)
    parser.add_argument("--total", type=float, default=30000.0)
    parser.add_argument("--lab", type=int, default=1)
    parser.add_argument("--college", type=int, default=1)
    args = parser.parse_args()

    client = SutClient(load_runtime_env(args.env))
    print(f"[meta] env={args.env} backend={client.runtime.base_url} db={client.runtime.db.database}")

    if args.cleanup:
        run_key = args.run_key
        if not run_key:
            raise SystemExit("--cleanup 需要 --run-key（避免误删别人的 runKey）")
        result = cleanup(client, run_key, apply=args.apply)
        print(json.dumps(result, ensure_ascii=False, indent=2, default=str))
        return 0

    if not args.prepare:
        parser.print_help()
        return 0

    run_key = args.run_key or new_run_key()
    payload = prepare(client, run_key, quantity=args.quantity, total=args.total,
                      lab_id=args.lab, college_id=args.college)
    EVIDENCE.mkdir(parents=True, exist_ok=True)
    path = EVIDENCE / f"p3-ui-fixtures-{run_key}.json"
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    print(json.dumps(payload, ensure_ascii=False, indent=2, default=str))
    print(f"evidence={path}")
    print(f"清理：--cleanup --run-key {run_key} --env {args.env} [--apply]")
    return 0


if __name__ == "__main__":
    sys.exit(main())
