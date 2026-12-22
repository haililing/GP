"""P4 平台 Worker 验收数据清理：先落证据，再按 MARK 谓词删干净。

为什么按 MARK 而不是按时间窗
---------------------------
Worker 用例里所有业务文本（申请标题/用途/设备名/序列号/合同号/到货单号/外部凭证号/
负向用例的 assetCode/幂等键）都带 `AI_AUTO_TEST_AREDESIGN_P4W<6 位>`；
这个 MARK 是构建期生成的常量，可在平台库 `task_case.snapshot` 里原样查到。
用它做谓词是确定性的：不会碰到 800 台真实设备、304 条借用、1200 条预约，也不会碰到别的 run。

两种收尾都覆盖
-------------
* 正常跑完：Worker 释放环境时 `env_service.release()` 已把 env_a 恢复成 snapshot_v1
  （platform_app/env_service.py:163-184），这里会查到 0 行——那就如实报告
  「已被环境快照恢复」，并仍断言 remaining 全 0；
* 中断/未释放（环境卡在 LEASED）：行还在，按本脚本删除并复原经费额度。

删除顺序按逻辑依赖（这套表没有外键，顺序是为了不留孤儿）：
    验收意见/成员 → 候选 → 验收 → 到货单元 → 到货 → 采购事件 → 保管交接 →
    保管历史 → 配件 → 财务记录 → 建账事件 → 建账 → 资产 → 合同明细 → 合同 →
    采购 → 审批事件/任务/实例 → 经费预占 → 论证 → 申请明细 → 申请版本 → 申请 →
    幂等回执

用法：
    .venv\\Scripts\\python.exe scripts/verify/sut_a_redesign/clean_worker_p4.py --task-id 61
    .venv\\Scripts\\python.exe scripts/verify/sut_a_redesign/clean_worker_p4.py --mark AI_AUTO_TEST_AREDESIGN_P4W951216
    .venv\\Scripts\\python.exe scripts/verify/sut_a_redesign/clean_worker_p4.py --task-id 61 --dry-run
"""

from __future__ import annotations

import argparse
import json
import re
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit

import pymysql

PF_ROOT = Path(__file__).resolve().parents[3]
LOCAL = PF_ROOT / ".local"
DEFAULT_ENV = "env_a"
EVIDENCE = LOCAL / "aredesign" / "evidence"
MARK_PREFIX = "AI_AUTO_TEST_AREDESIGN_P4W"
MARK_RE = re.compile(MARK_PREFIX + r"\d{6}")
BASELINE_DEVICES = 800


def connect(url: str):
    parsed = urlsplit(url.replace("mysql+pymysql://", "http://"))
    user, pwd = parsed.netloc.split("@")[0].split(":", 1)
    host, port = parsed.netloc.split("@")[1].split(":")
    dbname = parsed.path.lstrip("/").split("?")[0]
    return pymysql.connect(host=host, port=int(port), user=user, password=pwd, database=dbname,
                           charset="utf8mb4", autocommit=True, cursorclass=pymysql.cursors.DictCursor)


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


def mark_and_run_key_of_task(task_id: int) -> tuple[str, str | None]:
    """从冻结快照里取本轮 MARK 与 CASE_RUN_ID（都是确定性标识）。"""
    conn = platform_conn()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT snapshot FROM task_case WHERE task_id=%s ORDER BY case_no",
                        (task_id,))
            rows = cur.fetchall()
    finally:
        conn.close()
    if not rows:
        raise SystemExit(f"任务 {task_id} 没有冻结用例快照，取不到 MARK")
    raw = rows[0]["snapshot"]
    text = raw if isinstance(raw, str) else json.dumps(raw, ensure_ascii=False)
    found = MARK_RE.search(text)
    if not found:
        raise SystemExit(f"任务 {task_id} 的快照里没有 {MARK_PREFIX}<6 位> 标识")
    case = json.loads(text) if isinstance(raw, (str, bytes, bytearray)) else raw
    return found.group(0), case.get("case_run_id")


def ph(items) -> str:
    return ",".join(["%s"] * len(items))


def read(cur, sql: str, params) -> list[dict]:
    cur.execute(sql, params)
    return list(cur.fetchall())


def like(mark: str) -> str:
    return mark + "%"


def write_result(mark: str, counts: dict) -> Path:
    """把「删了什么 / 残留多少」单独落一份结果 JSON（前面那份是删除前的取证快照）。"""
    path = EVIDENCE / f"worker-p4-cleanup-{mark}-result.json"
    path.write_text(json.dumps(counts, ensure_ascii=False, indent=2, default=str),
                    encoding="utf-8")
    return path


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--task-id", type=int, default=None)
    parser.add_argument("--env", default=DEFAULT_ENV,
                        help="目标环境 env_a|env_b|env_variant（默认 env_a；库名取 .local/env.json）")
    parser.add_argument("--mark", default=None, help="直接给 MARK（形如 AI_AUTO_TEST_AREDESIGN_P4W123456）")
    parser.add_argument("--dry-run", action="store_true", help="只取证与统计，不删")
    args = parser.parse_args()
    if not args.mark and not args.task_id:
        raise SystemExit("必须给 --task-id 或 --mark")

    run_key = None
    if args.mark:
        mark = args.mark
        if not MARK_RE.fullmatch(mark):
            raise SystemExit(f"MARK 格式应为 {MARK_PREFIX}<6 位数字>，实际 {mark}")
    else:
        mark, run_key = mark_and_run_key_of_task(args.task_id)
    EVIDENCE.mkdir(parents=True, exist_ok=True)

    counts: dict[str, object] = {"mark": mark, "taskId": args.task_id,
                                 "runKey": run_key, "dryRun": bool(args.dry_run)}
    counts["env"] = args.env
    counts["database"] = env_database(args.env)
    print(f"[env={args.env}] 目标库 {env_database(args.env)}", flush=True)
    conn = sut_conn(args.env)
    try:
        with conn.cursor() as cur:
            # ---------------- 1) 先取证：整条链按 MARK 谓词回查
            purchases = read(cur, "SELECT * FROM asset_purchase WHERE title LIKE %s", (like(mark),))
            purchase_ids = [int(r["purchase_id"]) for r in purchases]
            procurement_ids: list[int] = []
            contract_ids: list[int] = []
            receipt_ids: list[int] = []
            unit_ids: list[int] = []
            acceptance_ids: list[int] = []
            candidate_ids: list[int] = []
            registration_ids: list[int] = []
            device_ids: list[int] = []
            custody_ids: list[int] = []
            finance_ids: list[int] = []
            reservations: list[dict] = []
            procurements = contracts = contract_lines = receipts = units = []
            acceptances = opinions = members = candidates = events = []
            registrations = registration_events = custody_changes = []
            custody_history = accessories = finance_records = devices = []
            receipts_cmd = approvals = []

            if purchase_ids:
                holders = ph(purchase_ids)
                procurements = read(cur, f"SELECT * FROM asset_procurement WHERE purchase_id IN ({holders})",
                                    purchase_ids)
                procurement_ids = [int(r["procurement_id"]) for r in procurements]
                reservations = read(cur, f"SELECT * FROM asset_fund_reservation WHERE purchase_id IN ({holders})",
                                    purchase_ids)
                approvals = read(cur, f"SELECT * FROM asset_approval_instance WHERE business_id IN ({holders})",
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
                receipt_ids = [int(r["receipt_id"]) for r in receipts]
                unit_ids = [int(r["unit_id"]) for r in units]
                candidate_ids = [int(r["candidate_id"]) for r in candidates]
                if contract_ids:
                    contract_lines = read(cur, f"SELECT * FROM asset_contract_line WHERE contract_id IN ({ph(contract_ids)})",
                                          contract_ids)
            if unit_ids:
                acceptances = read(cur, f"SELECT * FROM asset_device_acceptance WHERE source_unit_id IN ({ph(unit_ids)})",
                                   unit_ids)
                acceptance_ids = [int(r["acceptance_id"]) for r in acceptances]
            if acceptance_ids:
                opinions = read(cur, f"SELECT * FROM asset_acceptance_opinion WHERE acceptance_id IN ({ph(acceptance_ids)})",
                                acceptance_ids)
                members = read(cur, f"SELECT * FROM asset_acceptance_member WHERE acceptance_id IN ({ph(acceptance_ids)})",
                               acceptance_ids)
            if candidate_ids:
                registrations = read(cur, f"SELECT * FROM asset_registration WHERE candidate_id IN ({ph(candidate_ids)})",
                                     candidate_ids)
                registration_ids = [int(r["registration_id"]) for r in registrations]
                device_ids = [int(r["device_id"]) for r in registrations if r.get("device_id")]
            # 兜底：按 MARK 文本再扫一遍（即使候选链断了也能把建账/资产找回来）
            for table, ids in (
                ("asset_registration", registration_ids),
                (None, None),
            ):
                if table and ids:
                    pass
            extra_regs = read(cur, "SELECT registration_id, device_id FROM asset_registration "
                                   "WHERE registration_code LIKE %s OR asset_code LIKE %s",
                              (like(mark), like(mark)))
            for row in extra_regs:
                if int(row["registration_id"]) not in registration_ids:
                    registration_ids.append(int(row["registration_id"]))
                if row.get("device_id") and int(row["device_id"]) not in device_ids:
                    device_ids.append(int(row["device_id"]))
            devices = read(cur, "SELECT * FROM asset_device WHERE device_name LIKE %s "
                                "OR asset_code LIKE %s OR serial_no LIKE %s",
                           (like(mark), like(mark), like(mark)))
            for row in devices:
                if int(row["device_id"]) not in device_ids:
                    device_ids.append(int(row["device_id"]))
            if registration_ids:
                holders_r = ph(registration_ids)
                registration_events = read(cur, f"SELECT * FROM asset_registration_event WHERE registration_id IN ({holders_r})",
                                           registration_ids)
                finance_records = read(cur, f"SELECT * FROM asset_finance_record WHERE registration_id IN ({holders_r})",
                                       registration_ids)
                finance_ids = [int(r["record_id"]) for r in finance_records]
            if device_ids:
                holders_d = ph(device_ids)
                custody_changes = read(cur, f"SELECT * FROM asset_custody_change WHERE device_id IN ({holders_d})",
                                       device_ids)
                custody_ids = [int(r["change_id"]) for r in custody_changes]
                custody_history = read(cur, f"SELECT * FROM asset_device_custody WHERE device_id IN ({holders_d})",
                                       device_ids)
                accessories = read(cur, f"SELECT * FROM asset_device_accessory WHERE device_id IN ({holders_d})",
                                   device_ids)
            receipts_cmd = read(cur, "SELECT * FROM asset_command_receipt WHERE idempotency_key LIKE %s",
                                (like(mark),))
            device_total = read(cur, "SELECT COUNT(*) AS n FROM asset_device", [])[0]["n"]

            evidence = {
                "mark": mark,
                "runKey": run_key,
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
                "registration": registrations,
                "registrationEvent": registration_events,
                "financeRecord": finance_records,
                "custodyChange": custody_changes,
                "deviceCustodyHistory": custody_history,
                "deviceAccessory": accessories,
                "device": devices,
                "procurementEvent": events,
                "fundReservation": reservations,
                "commandReceipt": receipts_cmd,
                "approvalInstance": approvals,
            }
            evidence_path = EVIDENCE / f"worker-p4-cleanup-{mark}.json"
            evidence_path.write_text(json.dumps(evidence, ensure_ascii=False, indent=2, default=str),
                                     encoding="utf-8")
            counts["evidence"] = str(evidence_path)
            counts["captured"] = {
                "purchase": len(purchases), "procurement": len(procurements),
                "contract": len(contracts), "receipt": len(receipts), "unit": len(units),
                "acceptance": len(acceptances), "candidate": len(candidates),
                "registration": len(registrations), "device": len(devices),
                "financeRecord": len(finance_records), "custodyChange": len(custody_changes),
                "custodyHistory": len(custody_history), "assetDeviceTotal": int(device_total),
            }

            if not (purchase_ids or registration_ids or device_ids or finance_ids or custody_ids
                    or receipts_cmd):
                counts["deleted"] = 0
                counts["remaining"] = {}
                counts["remaining_total"] = 0
                counts["note"] = ("库里没有该 MARK 的任何行：环境已被 release 的 snapshot 恢复"
                                  "（或本就没跑起来）")
                counts["assetDeviceTotal"] = int(device_total)
                counts["assetDeviceBaseline"] = BASELINE_DEVICES
                counts["result"] = str(write_result(mark, counts))
                print(json.dumps(counts, ensure_ascii=False, indent=2, default=str))
                return

            if args.dry_run:
                counts["note"] = "dry-run：只取证与统计，未删除"
                counts["result"] = str(write_result(mark, counts))
                print(json.dumps(counts, ensure_ascii=False, indent=2, default=str))
                return

            # ---------------- 2) 复原经费额度（先补额度再删预占行，顺序反了就丢额度）
            for row in reservations:
                amount, committed = row["amount"], row["committed_amount"]
                if row["status"] == "COMMITTED" and committed:
                    cur.execute("UPDATE asset_fund_project SET committed_amount = committed_amount - %s "
                                "WHERE project_id=%s", (committed, row["project_id"]))
                elif row["status"] == "RESERVED" and amount:
                    cur.execute("UPDATE asset_fund_project SET reserved_amount = reserved_amount - %s "
                                "WHERE project_id=%s", (amount, row["project_id"]))
                counts.setdefault("fund_released", []).append(
                    {"reservationId": row["reservation_id"], "status": row["status"],
                     "amount": str(amount), "committed": str(committed)})

            # ---------------- 3) 按逻辑依赖删（子 → 父）
            deleted: dict[str, int] = {}
            if acceptance_ids:
                holders = ph(acceptance_ids)
                deleted["acceptance_opinion"] = cur.execute(
                    f"DELETE FROM asset_acceptance_opinion WHERE acceptance_id IN ({holders})",
                    acceptance_ids)
                deleted["acceptance_member"] = cur.execute(
                    f"DELETE FROM asset_acceptance_member WHERE acceptance_id IN ({holders})",
                    acceptance_ids)
            if candidate_ids:
                deleted["registration_by_candidate"] = cur.execute(
                    f"DELETE FROM asset_registration WHERE candidate_id IN ({ph(candidate_ids)})",
                    candidate_ids)
                deleted["candidate"] = cur.execute(
                    f"DELETE FROM asset_registration_candidate WHERE candidate_id IN ({ph(candidate_ids)})",
                    candidate_ids)
            if unit_ids:
                deleted["acceptance"] = cur.execute(
                    f"DELETE FROM asset_device_acceptance WHERE source_unit_id IN ({ph(unit_ids)})",
                    unit_ids)
            # ---- P4 主体（按 device/registration 删，MARK 兜底）
            if device_ids:
                holders_d = ph(device_ids)
                deleted["custody_change"] = cur.execute(
                    f"DELETE FROM asset_custody_change WHERE device_id IN ({holders_d})", device_ids)
                deleted["device_custody"] = cur.execute(
                    f"DELETE FROM asset_device_custody WHERE device_id IN ({holders_d})", device_ids)
                deleted["device_accessory"] = cur.execute(
                    f"DELETE FROM asset_device_accessory WHERE device_id IN ({holders_d})", device_ids)
            if registration_ids:
                holders_r = ph(registration_ids)
                deleted["finance_record"] = cur.execute(
                    f"DELETE FROM asset_finance_record WHERE registration_id IN ({holders_r})",
                    registration_ids)
                deleted["registration_event"] = cur.execute(
                    f"DELETE FROM asset_registration_event WHERE registration_id IN ({holders_r})",
                    registration_ids)
                deleted["registration"] = cur.execute(
                    f"DELETE FROM asset_registration WHERE registration_id IN ({holders_r})",
                    registration_ids)
            # 候选的 device_id 指向即将删除的资产：先回退成 PENDING 再删候选（上面已删，这里兜底）
            if device_ids:
                cur.execute(f"UPDATE asset_registration_candidate SET status='PENDING', device_id=NULL "
                            f"WHERE device_id IN ({ph(device_ids)})", device_ids)
                deleted["device"] = cur.execute(
                    f"DELETE FROM asset_device WHERE device_id IN ({ph(device_ids)})", device_ids)
            deleted["device_by_mark"] = cur.execute(
                "DELETE FROM asset_device WHERE device_name LIKE %s OR asset_code LIKE %s "
                "OR serial_no LIKE %s", (like(mark), like(mark), like(mark)))
            deleted["finance_by_mark"] = cur.execute(
                "DELETE FROM asset_finance_record WHERE external_ref LIKE %s", (like(mark),))
            deleted["custody_by_mark"] = cur.execute(
                "DELETE FROM asset_custody_change WHERE reason LIKE %s", (like(mark),))

            # ---- P3 链条
            if procurement_ids:
                holders_p = ph(procurement_ids)
                deleted["receipt_unit"] = cur.execute(
                    f"DELETE FROM asset_receipt_unit WHERE procurement_id IN ({holders_p})",
                    procurement_ids)
                deleted["receipt"] = cur.execute(
                    f"DELETE FROM asset_receipt WHERE procurement_id IN ({holders_p})",
                    procurement_ids)
                deleted["procurement_event"] = cur.execute(
                    f"DELETE FROM asset_procurement_event WHERE procurement_id IN ({holders_p})",
                    procurement_ids)
            if contract_ids:
                holders_c = ph(contract_ids)
                deleted["contract_line"] = cur.execute(
                    f"DELETE FROM asset_contract_line WHERE contract_id IN ({holders_c})", contract_ids)
                deleted["contract"] = cur.execute(
                    f"DELETE FROM asset_contract WHERE contract_id IN ({holders_c})", contract_ids)
            if procurement_ids:
                deleted["procurement"] = cur.execute(
                    f"DELETE FROM asset_procurement WHERE procurement_id IN ({ph(procurement_ids)})",
                    procurement_ids)

            # ---- P2 链条（审批实例挂在 business_id=purchase_id 上）
            if purchase_ids:
                holders = ph(purchase_ids)
                deleted["approval_event"] = cur.execute(
                    f"DELETE e FROM asset_approval_event e JOIN asset_approval_instance i "
                    f"ON i.instance_id = e.instance_id WHERE i.business_id IN ({holders})", purchase_ids)
                deleted["approval_task"] = cur.execute(
                    f"DELETE t FROM asset_approval_task t JOIN asset_approval_instance i "
                    f"ON i.instance_id = t.instance_id WHERE i.business_id IN ({holders})", purchase_ids)
                deleted["approval_instance"] = cur.execute(
                    f"DELETE FROM asset_approval_instance WHERE business_id IN ({holders})", purchase_ids)
                deleted["fund_reservation"] = cur.execute(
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
            deleted["purchase_by_mark"] = cur.execute(
                "DELETE FROM asset_purchase WHERE title LIKE %s", (like(mark),))
            deleted["command_receipt"] = cur.execute(
                "DELETE FROM asset_command_receipt WHERE idempotency_key LIKE %s", (like(mark),))
            counts["deleted"] = deleted

            # ---------------- 4) 断言残留 0（每条都是确定性谓词）
            remaining: dict[str, int] = {}

            def count(sql: str, params) -> int:
                cur.execute(sql, params)
                return int(cur.fetchone()["n"])

            remaining["purchase"] = count(
                "SELECT COUNT(*) AS n FROM asset_purchase WHERE title LIKE %s", (like(mark),))
            remaining["procurement"] = count(
                "SELECT COUNT(*) AS n FROM asset_procurement WHERE procurement_id IN "
                "(SELECT procurement_id FROM asset_procurement WHERE procurement_id IN (%s))"
                % ph(procurement_ids), procurement_ids) if procurement_ids else 0
            remaining["contract"] = count(
                "SELECT COUNT(*) AS n FROM asset_contract WHERE contract_id IN (%s)" % ph(contract_ids),
                contract_ids) if contract_ids else 0
            remaining["receipt"] = count(
                "SELECT COUNT(*) AS n FROM asset_receipt WHERE receipt_id IN (%s)" % ph(receipt_ids),
                receipt_ids) if receipt_ids else 0
            remaining["unit"] = count(
                "SELECT COUNT(*) AS n FROM asset_receipt_unit WHERE unit_id IN (%s)" % ph(unit_ids),
                unit_ids) if unit_ids else 0
            remaining["acceptance"] = count(
                "SELECT COUNT(*) AS n FROM asset_device_acceptance WHERE acceptance_id IN (%s)"
                % ph(acceptance_ids), acceptance_ids) if acceptance_ids else 0
            remaining["candidate"] = count(
                "SELECT COUNT(*) AS n FROM asset_registration_candidate WHERE candidate_id IN (%s)"
                % ph(candidate_ids), candidate_ids) if candidate_ids else 0
            remaining["candidate_by_unit"] = count(
                "SELECT COUNT(*) AS n FROM asset_registration_candidate WHERE unit_id IN (%s)"
                % ph(unit_ids), unit_ids) if unit_ids else 0
            remaining["registration"] = count(
                "SELECT COUNT(*) AS n FROM asset_registration WHERE registration_id IN (%s)"
                % ph(registration_ids), registration_ids) if registration_ids else 0
            remaining["finance_record"] = count(
                "SELECT COUNT(*) AS n FROM asset_finance_record WHERE record_id IN (%s)"
                % ph(finance_ids), finance_ids) if finance_ids else 0
            remaining["finance_by_mark"] = count(
                "SELECT COUNT(*) AS n FROM asset_finance_record WHERE external_ref LIKE %s",
                (like(mark),))
            remaining["custody_change"] = count(
                "SELECT COUNT(*) AS n FROM asset_custody_change WHERE change_id IN (%s)"
                % ph(custody_ids), custody_ids) if custody_ids else 0
            remaining["custody_by_device"] = count(
                "SELECT COUNT(*) AS n FROM asset_custody_change WHERE device_id IN (%s)"
                % ph(device_ids), device_ids) if device_ids else 0
            remaining["device_custody"] = count(
                "SELECT COUNT(*) AS n FROM asset_device_custody WHERE device_id IN (%s)"
                % ph(device_ids), device_ids) if device_ids else 0
            remaining["device_accessory"] = count(
                "SELECT COUNT(*) AS n FROM asset_device_accessory WHERE device_id IN (%s)"
                % ph(device_ids), device_ids) if device_ids else 0
            remaining["device"] = count(
                "SELECT COUNT(*) AS n FROM asset_device WHERE device_id IN (%s)" % ph(device_ids),
                device_ids) if device_ids else 0
            remaining["device_by_mark"] = count(
                "SELECT COUNT(*) AS n FROM asset_device WHERE device_name LIKE %s "
                "OR asset_code LIKE %s OR serial_no LIKE %s",
                (like(mark), like(mark), like(mark)))
            remaining["procurement_event"] = count(
                "SELECT COUNT(*) AS n FROM asset_procurement_event WHERE procurement_id IN (%s)"
                % ph(procurement_ids), procurement_ids) if procurement_ids else 0
            remaining["fund_reservation"] = count(
                "SELECT COUNT(*) AS n FROM asset_fund_reservation WHERE purchase_id IN (%s)"
                % ph(purchase_ids), purchase_ids) if purchase_ids else 0
            remaining["approval_instance"] = count(
                "SELECT COUNT(*) AS n FROM asset_approval_instance WHERE business_id IN (%s)"
                % ph(purchase_ids), purchase_ids) if purchase_ids else 0
            remaining["command_receipt"] = count(
                "SELECT COUNT(*) AS n FROM asset_command_receipt WHERE idempotency_key LIKE %s",
                (like(mark),))
            counts["remaining"] = remaining
            counts["remaining_total"] = sum(int(v) for v in remaining.values())

            cur.execute("SELECT COUNT(*) AS n FROM asset_device", [])
            counts["assetDeviceTotal"] = int(cur.fetchone()["n"])
            counts["assetDeviceBaseline"] = BASELINE_DEVICES
            counts["assetDeviceRestored"] = (int(counts["assetDeviceTotal"]) == BASELINE_DEVICES)
            cur.execute("SELECT project_id, cast(approved_amount as char) AS approved, "
                        "cast(reserved_amount as char) AS reserved, "
                        "cast(committed_amount as char) AS committed FROM asset_fund_project "
                        "ORDER BY project_id")
            counts["fundProjects"] = cur.fetchall()
    finally:
        conn.close()

    counts["result"] = str(write_result(mark, counts))
    print(json.dumps(counts, ensure_ascii=False, indent=2, default=str))
    total = int(counts.get("remaining_total") or 0)
    if total:
        raise SystemExit(f"清理未干净：remaining_total={total}")


if __name__ == "__main__":
    main()
