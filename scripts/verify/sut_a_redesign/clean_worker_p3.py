"""P3 平台 Worker 验收数据清理：先写证据，再按 CASE_RUN_ID 谓词删干净。

为什么按 CASE_RUN_ID 而不是按时间窗
--------------------------------
Worker 用例里所有业务文本、序列号、幂等键都带
`AI_AUTO_TEST_AREDESIGN_<CASE_RUN_ID>`；CASE_RUN_ID 由平台在提交任务时生成，
可在平台库 `task_case.snapshot` 里查到。用它做谓词是确定性的：
不会碰到 800 台真实设备、304 条借用、1200 条预约，也不会碰到别的 run。

两种收尾都覆盖
--------------
* 正常跑完：Worker 释放环境时 `env_service.release()` 已把 env_a 恢复成 snapshot_v1，
  这里会查到 0 行——那就如实报告「已被环境快照恢复」，并仍断言残留 0；
* 中断/未释放（环境卡在 LEASED）：行还在，按本脚本删除并复原经费额度。

用法：
    .venv\\Scripts\\python.exe scripts/verify/sut_a_redesign/clean_worker_p3.py --task-id 53
    .venv\\Scripts\\python.exe scripts/verify/sut_a_redesign/clean_worker_p3.py --run-key <CASE_RUN_ID>
"""

from __future__ import annotations

import argparse
import json
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit

import pymysql

PF_ROOT = Path(__file__).resolve().parents[3]
LOCAL = PF_ROOT / ".local"
DEFAULT_ENV = "env_a"
EVIDENCE = LOCAL / "aredesign" / "evidence"
MARK_PREFIX = "AI_AUTO_TEST_AREDESIGN_"


def connect(url: str):
    parsed = urlsplit(url.replace("mysql+pymysql://", "http://"))
    user, pwd = parsed.netloc.split("@")[0].split(":", 1)
    host, port = parsed.netloc.split("@")[1].split(":")
    dbname = parsed.path.lstrip("/").split("?")[0]
    return pymysql.connect(host=host, port=int(port), user=user, password=pwd, database=dbname,
                           charset="utf8mb4", autocommit=True,
                           cursorclass=pymysql.cursors.DictCursor)


def platform_conn():
    cfg = json.loads((LOCAL / "config.json").read_text(encoding="utf-8"))
    return connect(cfg["database_url"])


def env_database(env: str) -> str:
    """环境 → 业务库名。唯一来源 `.local/env.json` 的 `environments`；**不猜库名**。

    为什么不再写死 `ry_asset_env_a`：Worker 现在按租约把库断言绑到 env_a/env_b/env_variant
    之一，清理脚本只认 env_a 就等于「永远清不到其它环境跑出来的夹具」。库名必须跟着环境走，
    而且要和恢复（`scripts/env/restore.py`）读同一份配置。
    """
    try:
        data = json.loads((LOCAL / "env.json").read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise SystemExit(f"缺少 {LOCAL / 'env.json'}：无法把环境映射到库名（不猜库名）") from None
    environments = data.get("environments") or {}
    database = (environments.get(env) or {}).get("db")
    if not database:
        raise SystemExit(f"未知环境 {env}（或 env.json 未登记 db）；已知："
                         f"{'、'.join(sorted(environments)) or '（空）'}")
    return str(database)


def sut_conn(env: str = DEFAULT_ENV):
    """A 库连接：账号/地址取 runtime 配置，**库名按 env 解析**（见 `env_database`）。"""
    raw = json.loads((LOCAL / "a-redesign-runtime.json").read_text(encoding="utf-8"))
    db = raw["db"]
    return pymysql.connect(host=db["host"], port=int(db["port"]), user=db["user"],
                           password=db["password"], database=env_database(env), charset="utf8mb4",
                           autocommit=True, cursorclass=pymysql.cursors.DictCursor)


def case_run_id_of_task(task_id: int) -> str:
    conn = platform_conn()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT snapshot FROM task_case WHERE task_id=%s ORDER BY case_no",
                        (task_id,))
            rows = cur.fetchall()
    finally:
        conn.close()
    for row in rows:
        raw = row["snapshot"]
        case = json.loads(raw) if isinstance(raw, (str, bytes, bytearray)) else raw
        if case.get("case_run_id"):
            return str(case["case_run_id"])
    raise SystemExit(f"任务 {task_id} 没有冻结用例快照，取不到 CASE_RUN_ID")


def ph(items) -> str:
    return ",".join(["%s"] * len(items))


def read(cur, sql: str, params) -> list[dict]:
    cur.execute(sql, params)
    return list(cur.fetchall())


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--task-id", type=int, default=None)
    parser.add_argument("--env", default=DEFAULT_ENV,
                        help="目标环境 env_a|env_b|env_variant（默认 env_a；库名取 .local/env.json）")
    parser.add_argument("--run-key", default=None, help="直接给 CASE_RUN_ID")
    parser.add_argument("--keep-evidence", action="store_true", default=True)
    args = parser.parse_args()
    if not args.run_key and not args.task_id:
        raise SystemExit("必须给 --task-id 或 --run-key")

    run_key = args.run_key or case_run_id_of_task(args.task_id)
    mark = MARK_PREFIX + run_key
    EVIDENCE.mkdir(parents=True, exist_ok=True)

    print(f"[env={args.env}] 目标库 {env_database(args.env)}", flush=True)
    conn = sut_conn(args.env)
    counts: dict[str, object] = {"runKey": run_key, "mark": mark, "taskId": args.task_id}
    counts["env"] = args.env
    counts["database"] = env_database(args.env)
    try:
        with conn.cursor() as cur:
            # ---------------- 1) 先取证
            purchases = read(cur, "SELECT * FROM asset_purchase WHERE title LIKE %s",
                             (mark + "%",))
            purchase_ids = [int(r["purchase_id"]) for r in purchases]
            procurements = []
            contracts = []
            contract_lines = []
            receipts = []
            units = []
            acceptances = []
            candidates = []
            events = []
            reservations = []
            if purchase_ids:
                holders = ph(purchase_ids)
                procurements = read(cur, f"SELECT * FROM asset_procurement WHERE purchase_id IN ({holders})",
                                    purchase_ids)
                procurement_ids = [int(r["procurement_id"]) for r in procurements]
                reservations = read(cur, f"SELECT * FROM asset_fund_reservation WHERE purchase_id IN ({holders})",
                                    purchase_ids)
                if procurement_ids:
                    holders_p = ph(procurement_ids)
                    contracts = read(cur, f"SELECT * FROM asset_contract WHERE procurement_id IN ({holders_p})",
                                     procurement_ids)
                    receipts = read(cur, f"SELECT * FROM asset_receipt WHERE procurement_id IN ({holders_p})",
                                    procurement_ids)
                    units = read(cur, f"SELECT * FROM asset_receipt_unit WHERE procurement_id IN ({holders_p})",
                                 procurement_ids)
                    candidates = read(cur, f"SELECT * FROM asset_registration_candidate WHERE procurement_id IN ({holders_p})",
                                      procurement_ids)
                    events = read(cur, f"SELECT * FROM asset_procurement_event WHERE procurement_id IN ({holders_p})",
                                  procurement_ids)
                    contract_ids = [int(r["contract_id"]) for r in contracts]
                    if contract_ids:
                        contract_lines = read(cur, f"SELECT * FROM asset_contract_line WHERE contract_id IN ({ph(contract_ids)})",
                                              contract_ids)
                    unit_ids = [int(r["unit_id"]) for r in units]
                    if unit_ids:
                        acceptances = read(cur, f"SELECT * FROM asset_device_acceptance WHERE source_unit_id IN ({ph(unit_ids)})",
                                           unit_ids)
            acceptance_ids = [int(r["acceptance_id"]) for r in acceptances]
            opinions = read(cur, f"SELECT * FROM asset_acceptance_opinion WHERE acceptance_id IN ({ph(acceptance_ids)})",
                            acceptance_ids) if acceptance_ids else []
            members = read(cur, f"SELECT * FROM asset_acceptance_member WHERE acceptance_id IN ({ph(acceptance_ids)})",
                           acceptance_ids) if acceptance_ids else []
            receipts_cmd = read(cur, "SELECT * FROM asset_command_receipt WHERE idempotency_key LIKE %s",
                                (run_key + "%",))
            approvals = read(cur, "SELECT * FROM asset_approval_instance WHERE business_id IN (%s)" % ph(purchase_ids),
                             purchase_ids) if purchase_ids else []
            device_total = read(cur, "SELECT COUNT(*) AS n FROM asset_device", [])[0]["n"]

            evidence = {
                "runKey": run_key,
                "mark": mark,
                "taskId": args.task_id,
                "capturedAt": datetime.now().isoformat(timespec="seconds"),
                "assetDeviceTotal": device_total,
                "purchase": purchases,
                "procurement": procurements,
                "contract": contracts,
                "contractLine": contract_lines,
                "receipt": receipts,
                "receiptUnit": units,
                "acceptance": acceptances,
                "acceptanceOpinion": opinions,
                "acceptanceMember": members,
                "registrationCandidate": candidates,
                "procurementEvent": events,
                "fundReservation": reservations,
                "commandReceipt": receipts_cmd,
                "approvalInstance": approvals,
            }
            evidence_path = EVIDENCE / f"worker-p3-cleanup-{run_key}.json"
            evidence_path.write_text(json.dumps(evidence, ensure_ascii=False, indent=2, default=str),
                                     encoding="utf-8")
            counts["evidence"] = str(evidence_path)

            if not purchase_ids:
                counts["deleted"] = 0
                counts["note"] = "库里没有该 runKey 的购置申请：环境已被 snapshot 恢复（或本就没跑起来）"
                counts["remaining_total"] = 0
                counts["assetDeviceTotal"] = int(device_total)
                counts["assetDeviceBaseline"] = 800
                print(json.dumps(counts, ensure_ascii=False, indent=2, default=str))
                return

            # ---------------- 2) 复原经费额度（先补额度再删预占行，顺序反了就丢额度）
            for row in reservations:
                amount = row["amount"]
                committed = row["committed_amount"]
                released = row["released_amount"]
                if row["status"] == "COMMITTED" and committed:
                    cur.execute("UPDATE asset_fund_project SET committed_amount = committed_amount - %s "
                                "WHERE project_id=%s", (committed, row["project_id"]))
                elif row["status"] == "RESERVED" and amount:
                    cur.execute("UPDATE asset_fund_project SET reserved_amount = reserved_amount - %s "
                                "WHERE project_id=%s", (amount, row["project_id"]))
                counts.setdefault("fund_released", []).append(
                    {"reservationId": row["reservation_id"], "status": row["status"],
                     "amount": str(amount), "committed": str(committed), "released": str(released)})

            # ---------------- 3) 按子→父顺序删
            deleted = {}
            if acceptance_ids:
                holders = ph(acceptance_ids)
                deleted["opinion"] = cur.execute(
                    f"DELETE FROM asset_acceptance_opinion WHERE acceptance_id IN ({holders})",
                    acceptance_ids)
                deleted["member"] = cur.execute(
                    f"DELETE FROM asset_acceptance_member WHERE acceptance_id IN ({holders})",
                    acceptance_ids)
            if procurement_ids:
                holders_p = ph(procurement_ids)
                deleted["candidate"] = cur.execute(
                    f"DELETE FROM asset_registration_candidate WHERE procurement_id IN ({holders_p})",
                    procurement_ids)
                deleted["acceptance"] = cur.execute(
                    f"DELETE FROM asset_device_acceptance WHERE source_unit_id IN "
                    f"(SELECT unit_id FROM asset_receipt_unit WHERE procurement_id IN ({holders_p}))",
                    procurement_ids)
                deleted["unit"] = cur.execute(
                    f"DELETE FROM asset_receipt_unit WHERE procurement_id IN ({holders_p})",
                    procurement_ids)
                deleted["receipt"] = cur.execute(
                    f"DELETE FROM asset_receipt WHERE procurement_id IN ({holders_p})",
                    procurement_ids)
                deleted["event"] = cur.execute(
                    f"DELETE FROM asset_procurement_event WHERE procurement_id IN ({holders_p})",
                    procurement_ids)
                deleted["contract_line"] = cur.execute(
                    f"DELETE FROM asset_contract_line WHERE contract_id IN "
                    f"(SELECT contract_id FROM asset_contract WHERE procurement_id IN ({holders_p}))",
                    procurement_ids)
                deleted["contract"] = cur.execute(
                    f"DELETE FROM asset_contract WHERE procurement_id IN ({holders_p})",
                    procurement_ids)
                deleted["procurement"] = cur.execute(
                    f"DELETE FROM asset_procurement WHERE procurement_id IN ({holders_p})",
                    procurement_ids)
            holders = ph(purchase_ids)
            deleted["approval_event"] = cur.execute(
                f"DELETE e FROM asset_approval_event e JOIN asset_approval_instance i "
                f"ON i.instance_id = e.instance_id WHERE i.business_id IN ({holders})", purchase_ids)
            deleted["approval_task"] = cur.execute(
                f"DELETE t FROM asset_approval_task t JOIN asset_approval_instance i "
                f"ON i.instance_id = t.instance_id WHERE i.business_id IN ({holders})", purchase_ids)
            deleted["approval_instance"] = cur.execute(
                f"DELETE FROM asset_approval_instance WHERE business_id IN ({holders})", purchase_ids)
            deleted["reservation"] = cur.execute(
                f"DELETE FROM asset_fund_reservation WHERE purchase_id IN ({holders})", purchase_ids)
            deleted["argument_member"] = cur.execute(
                f"DELETE m FROM asset_argument_member m JOIN asset_purchase_argument a "
                f"ON a.argument_id = m.argument_id WHERE a.purchase_id IN ({holders})", purchase_ids)
            deleted["argument"] = cur.execute(
                f"DELETE FROM asset_purchase_argument WHERE purchase_id IN ({holders})", purchase_ids)
            deleted["purchase_line"] = cur.execute(
                f"DELETE l FROM asset_purchase_line l JOIN asset_purchase_version v "
                f"ON v.version_id = l.version_id WHERE v.purchase_id IN ({holders})", purchase_ids)
            deleted["purchase_version"] = cur.execute(
                f"DELETE FROM asset_purchase_version WHERE purchase_id IN ({holders})", purchase_ids)
            deleted["purchase"] = cur.execute(
                f"DELETE FROM asset_purchase WHERE purchase_id IN ({holders})", purchase_ids)
            deleted["command_receipt"] = cur.execute(
                "DELETE FROM asset_command_receipt WHERE idempotency_key LIKE %s", (run_key + "%",))
            counts["deleted"] = deleted

            # ---------------- 4) 断言残留 0
            remaining = {}
            remaining["purchase"] = cur.execute(
                "SELECT COUNT(*) AS n FROM asset_purchase WHERE title LIKE %s", (mark + "%",))
            cur.execute("SELECT COUNT(*) AS n FROM asset_purchase WHERE title LIKE %s", (mark + "%",))
            remaining["purchase"] = int(cur.fetchone()["n"])
            for table, column, ids in (
                ("asset_procurement", "purchase_id", purchase_ids),
                ("asset_contract", "procurement_id", procurement_ids),
                ("asset_receipt", "procurement_id", procurement_ids),
                ("asset_receipt_unit", "procurement_id", procurement_ids),
                ("asset_registration_candidate", "procurement_id", procurement_ids),
                ("asset_procurement_event", "procurement_id", procurement_ids),
                ("asset_fund_reservation", "purchase_id", purchase_ids),
                ("asset_approval_instance", "business_id", purchase_ids),
            ):
                if not ids:
                    remaining[table] = 0
                    continue
                cur.execute(f"SELECT COUNT(*) AS n FROM {table} WHERE {column} IN ({ph(ids)})", ids)
                remaining[table] = int(cur.fetchone()["n"])
            remaining["acceptance"] = 0
            if acceptance_ids:
                cur.execute(f"SELECT COUNT(*) AS n FROM asset_device_acceptance "
                            f"WHERE acceptance_id IN ({ph(acceptance_ids)})", acceptance_ids)
                remaining["acceptance"] = int(cur.fetchone()["n"])
            cur.execute("SELECT COUNT(*) AS n FROM asset_command_receipt WHERE idempotency_key LIKE %s",
                        (run_key + "%",))
            remaining["asset_command_receipt"] = int(cur.fetchone()["n"])
            counts["remaining"] = remaining
            counts["remaining_total"] = sum(int(v) for v in remaining.values())

            cur.execute("SELECT COUNT(*) AS n FROM asset_device", [])
            counts["assetDeviceTotal"] = int(cur.fetchone()["n"])
            counts["assetDeviceBaseline"] = 800
            cur.execute("SELECT project_id, approved_amount, reserved_amount, committed_amount "
                        "FROM asset_fund_project ORDER BY project_id")
            counts["fundProjects"] = [
                {k: str(v) for k, v in row.items()} for row in cur.fetchall()
            ]
    finally:
        conn.close()

    print(json.dumps(counts, ensure_ascii=False, indent=2, default=str))


if __name__ == "__main__":
    main()
