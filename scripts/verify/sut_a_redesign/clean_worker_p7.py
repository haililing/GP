"""P7 平台 Worker 验收数据清理：先落证据，再按 MARK 谓词删干净。

为什么按 MARK 而不是按时间窗
-------------------------
用例里所有业务文本（asset_code / device_name / 调拨 reason / 交出备注 / 拒收原因 / 收回说明 /
幂等键 / 负向用例说明）都带 `AI_AUTO_TEST_AREDESIGN_P7W<6 位>`；这个 MARK 是构建期生成的常量，
可在平台库 `task_case.snapshot` 里原样查到。用它做谓词是确定性的：不会碰基线里的设备与历史调拨，
也不会碰别人的 run。

清理顺序按逻辑依赖（这套表没有外键，顺序是为了不留孤儿）：
    asset_approval_event → asset_approval_task → asset_approval_instance（只删 business_type=TRANSFER
    且 business_id ∈ 本轮调拨）
    → asset_device_occupancy（source_type=TRANSFER 且 source_id ∈ 本轮调拨）
    → asset_device_custody（本轮设备）
    → asset_custody_change（本轮设备，P7 同室换人前置）
    → asset_device_transfer（本轮调拨）
    → asset_device_restriction / asset_loan / asset_device_reservation / asset_use_event（本轮设备或 MARK 文本）
    → asset_device（本轮设备）→ asset_command_receipt（MARK 幂等键，或 result_ref 里正好是本轮 id 的回执）

两种收尾都覆盖
-----------
* 正常跑完：Worker 释放环境时 `env_service.release()` 已把 env_a 恢复成快照，这里查到 0 行——
  如实报告「已被环境快照恢复」，并仍断言 remaining 全 0；
* 中断/未释放（环境卡在 LEASED，或跑了探针没清）：行还在，删除后断言 remaining 全 0。

默认 dry-run，`--apply` 才删（A 库里有 800 台演示设备与 227 条历史调拨，误删代价比多跑一次高）。

用法：
    .venv\\Scripts\\python.exe scripts/verify/sut_a_redesign/clean_worker_p7.py --task-id 91
    .venv\\Scripts\\python.exe scripts/verify/sut_a_redesign/clean_worker_p7.py --task-id 91 --apply
    .venv\\Scripts\\python.exe scripts/verify/sut_a_redesign/clean_worker_p7.py --mark AI_AUTO_TEST_AREDESIGN_P7W123456 --apply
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
MARK_PREFIX = "AI_AUTO_TEST_AREDESIGN_P7W"
MARK_RE = re.compile(MARK_PREFIX + r"\d{6}")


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
    """从冻结快照里取本轮 MARK 与 CASE_RUN_ID（都是确定性标识）。

    三条用例共用一个 MARK；取第一个快照里的即可。
    """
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


def count(cur, sql: str, params) -> int:
    cur.execute(sql, params)
    return int(cur.fetchone()["n"])


def receipt_ids(cur, mark: str, transfer_ids: list[int], device_ids: list[int]) -> list[int]:
    """回执表：MARK 幂等键 + 「result_ref 里正好是本轮 id」两类。

    页面自己发的写请求用前端 `p7-transfer-*` 键、不带 MARK；但回执里存了响应体
    （`{"transferId":265,...}`），所以解析 JSON 精确比对，比 SQL 子串可靠。
    """
    rows = read(cur, "SELECT receipt_id, action, idempotency_key, result_ref "
                     "FROM asset_command_receipt WHERE idempotency_key LIKE %s "
                     "OR action LIKE 'TRANSFER%%'", (like(mark),))
    wanted = {"transferId": set(transfer_ids), "deviceId": set(device_ids)}
    picked = []
    for row in rows:
        if str(row.get("idempotency_key") or "").startswith(mark):
            picked.append(int(row["receipt_id"]))
            continue
        raw = row.get("result_ref")
        if not raw:
            continue
        try:
            payload = json.loads(raw) if isinstance(raw, (str, bytes, bytearray)) else raw
        except ValueError:
            continue
        if not isinstance(payload, dict):
            continue
        hit = False
        for field, values in wanted.items():
            value = payload.get(field)
            if isinstance(value, int) and value in values:
                hit = True
                break
        if hit:
            picked.append(int(row["receipt_id"]))
    return picked


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--task-id", type=int, default=None)
    parser.add_argument("--env", default=DEFAULT_ENV,
                        help="目标环境 env_a|env_b|env_variant（默认 env_a；库名取 .local/env.json）")
    parser.add_argument("--mark", default=None,
                        help=f"直接给 MARK（形如 {MARK_PREFIX}123456）")
    parser.add_argument("--apply", action="store_true",
                        help="真正执行删除；不给就是 dry-run（只取证与统计）")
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
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    evidence_path = EVIDENCE / f"worker-p7-clean-{stamp}.json"
    result_path = EVIDENCE / f"worker-p7-clean-{stamp}-result.json"

    counts: dict[str, object] = {
        "mark": mark,
        "taskId": args.task_id,
        "runKey": run_key,
        "dryRun": not args.apply,
        "capturedAt": datetime.now().isoformat(timespec="seconds"),
    }
    counts["env"] = args.env
    counts["database"] = env_database(args.env)

    print(f"[env={args.env}] 目标库 {env_database(args.env)}", flush=True)
    conn = sut_conn(args.env)
    try:
        with conn.cursor() as cur:
            mlike = like(mark)
            # ---------------- 1) 先取证：整条链按 MARK 谓词回查（删除前快照）
            devices = read(cur, "SELECT * FROM asset_device WHERE asset_code LIKE %s "
                                "OR device_name LIKE %s OR remark LIKE %s",
                           (mlike, mlike, mlike))
            device_ids = [int(r["device_id"]) for r in devices]

            transfers = read(cur, "SELECT * FROM asset_device_transfer WHERE reason LIKE %s"
                                  + (" OR device_id IN (" + ph(device_ids) + ")" if device_ids else ""),
                             tuple([mlike] + device_ids))
            transfer_ids = [int(r["transfer_id"]) for r in transfers]

            instances = occupancy = custody = custody_changes = []
            if transfer_ids:
                holders_t = ph(transfer_ids)
                instances = read(cur, f"SELECT * FROM asset_approval_instance "
                                      f"WHERE business_type = 'TRANSFER' "
                                      f"AND business_id IN ({holders_t})", transfer_ids)
                occupancy = read(cur, f"SELECT * FROM asset_device_occupancy "
                                      f"WHERE source_type = 'TRANSFER' AND source_id IN ({holders_t})",
                                 transfer_ids)
            if device_ids:
                holders_d = ph(device_ids)
                custody = read(cur, f"SELECT * FROM asset_device_custody "
                                    f"WHERE device_id IN ({holders_d})", device_ids)
                custody_changes = read(cur, f"SELECT * FROM asset_custody_change "
                                            f"WHERE device_id IN ({holders_d})", device_ids)
                if not occupancy:
                    occupancy = read(cur, f"SELECT * FROM asset_device_occupancy "
                                          f"WHERE device_id IN ({holders_d})", device_ids)
            instance_ids = [int(r["instance_id"]) for r in instances]
            tasks = events = []
            if instance_ids:
                holders_i = ph(instance_ids)
                tasks = read(cur, f"SELECT * FROM asset_approval_task "
                                  f"WHERE instance_id IN ({holders_i})", instance_ids)
                events = read(cur, f"SELECT * FROM asset_approval_event "
                                   f"WHERE instance_id IN ({holders_i})", instance_ids)

            restrictions = loans = reservations = use_events = []
            if device_ids:
                holders_d = ph(device_ids)
                restrictions = read(cur, f"SELECT * FROM asset_device_restriction "
                                         f"WHERE device_id IN ({holders_d})", device_ids)
                loans = read(cur, f"SELECT * FROM asset_loan WHERE purpose LIKE %s "
                                  f"OR device_id IN ({holders_d})",
                             tuple([mlike] + device_ids))
                reservations = read(cur, f"SELECT * FROM asset_device_reservation "
                                         f"WHERE purpose LIKE %s OR device_id IN ({holders_d})",
                                    tuple([mlike] + device_ids))
            if transfer_ids:
                # asset_use_event 没有 device_id，按 (biz_type, biz_id) 定位（P5/P6 同一口径）
                use_events = read(cur, f"SELECT * FROM asset_use_event WHERE biz_type = 'TRANSFER' "
                                       f"AND biz_id IN ({ph(transfer_ids)})", transfer_ids)

            receipt_ids_all = receipt_ids(cur, mark, transfer_ids, device_ids)
            receipts = []
            if receipt_ids_all:
                receipts = read(cur, f"SELECT * FROM asset_command_receipt "
                                     f"WHERE receipt_id IN ({ph(receipt_ids_all)})", receipt_ids_all)

            device_total = count(cur, "SELECT COUNT(*) AS n FROM asset_device", ())
            evidence = {
                "mark": mark,
                "runKey": run_key,
                "taskId": args.task_id,
                "capturedAt": counts["capturedAt"],
                "assetDeviceTotal": device_total,
                "device": devices,
                "transfer": transfers,
                "approvalInstance": instances,
                "approvalTask": tasks,
                "approvalEvent": events,
                "deviceOccupancy": occupancy,
                "deviceCustody": custody,
                "custodyChange": custody_changes,
                "deviceRestriction": restrictions,
                "loan": loans,
                "reservation": reservations,
                "useEvent": use_events,
                "commandReceipt": receipts,
            }
            evidence_path.write_text(
                json.dumps(evidence, ensure_ascii=False, indent=2, default=str),
                encoding="utf-8")
            counts["evidence"] = str(evidence_path)
            captured = {
                "device": len(devices), "transfer": len(transfers),
                "approvalInstance": len(instances), "approvalTask": len(tasks),
                "approvalEvent": len(events), "deviceOccupancy": len(occupancy),
                "deviceCustody": len(custody), "custodyChange": len(custody_changes),
                "deviceRestriction": len(restrictions), "loan": len(loans),
                "reservation": len(reservations), "useEvent": len(use_events),
                "commandReceipt": len(receipts), "assetDeviceTotal": int(device_total),
            }
            counts["captured"] = captured

            nothing = not (device_ids or transfer_ids or receipt_ids_all)
            if nothing:
                counts["note"] = ("库里没有该 MARK 的任何行：环境已被 release 的 snapshot 恢复"
                                  "（或本就没跑起来）")
                counts["deleted"] = {}
                counts["remaining"] = {}
                counts["remaining_total"] = 0
                counts["assetDeviceTotal"] = int(device_total)
                result_path.write_text(json.dumps(counts, ensure_ascii=False, indent=2,
                                                  default=str), encoding="utf-8")
                counts["result"] = str(result_path)
                print(json.dumps(counts, ensure_ascii=False, indent=2, default=str))
                return

            if not args.apply:
                counts["note"] = "dry-run：只取证与统计，未删除；确认后加 --apply"
                counts["deleted"] = {}
                counts["remaining"] = dict(captured)
                counts["remaining_total"] = sum(int(v) for k, v in captured.items()
                                                if k != "assetDeviceTotal")
                result_path.write_text(json.dumps(counts, ensure_ascii=False, indent=2,
                                                  default=str), encoding="utf-8")
                counts["result"] = str(result_path)
                print(json.dumps(counts, ensure_ascii=False, indent=2, default=str))
                return

            # ---------------- 2) 按逻辑依赖删（子 → 父）
            deleted: dict[str, int] = {}
            if instance_ids:
                holders_i = ph(instance_ids)
                deleted["approval_event"] = cur.execute(
                    f"DELETE FROM asset_approval_event WHERE instance_id IN ({holders_i})",
                    instance_ids)
                deleted["approval_task"] = cur.execute(
                    f"DELETE FROM asset_approval_task WHERE instance_id IN ({holders_i})",
                    instance_ids)
            if transfer_ids:
                deleted["approval_instance"] = cur.execute(
                    f"DELETE FROM asset_approval_instance WHERE business_type = 'TRANSFER' "
                    f"AND business_id IN ({ph(transfer_ids)})", transfer_ids)
                deleted["device_occupancy_by_source"] = cur.execute(
                    f"DELETE FROM asset_device_occupancy WHERE source_type = 'TRANSFER' "
                    f"AND source_id IN ({ph(transfer_ids)})", transfer_ids)
            if device_ids:
                holders_d = ph(device_ids)
                deleted["device_custody"] = cur.execute(
                    f"DELETE FROM asset_device_custody WHERE device_id IN ({holders_d})", device_ids)
                deleted["custody_change"] = cur.execute(
                    f"DELETE FROM asset_custody_change WHERE device_id IN ({holders_d})", device_ids)
            if transfer_ids:
                deleted["use_event"] = cur.execute(
                    f"DELETE FROM asset_use_event WHERE biz_type = 'TRANSFER' "
                    f"AND biz_id IN ({ph(transfer_ids)})", transfer_ids)
            if transfer_ids:
                deleted["transfer"] = cur.execute(
                    f"DELETE FROM asset_device_transfer WHERE transfer_id IN ({ph(transfer_ids)})",
                    transfer_ids)
            deleted["transfer_by_mark"] = cur.execute(
                "DELETE FROM asset_device_transfer WHERE reason LIKE %s", (mlike,))
            if device_ids:
                holders_d = ph(device_ids)
                deleted["device_restriction"] = cur.execute(
                    f"DELETE FROM asset_device_restriction WHERE device_id IN ({holders_d})",
                    device_ids)
                deleted["device_occupancy_by_device"] = cur.execute(
                    f"DELETE FROM asset_device_occupancy WHERE device_id IN ({holders_d})", device_ids)
                deleted["loan"] = cur.execute(
                    f"DELETE FROM asset_loan WHERE device_id IN ({holders_d})", device_ids)
                deleted["reservation"] = cur.execute(
                    f"DELETE FROM asset_device_reservation WHERE device_id IN ({holders_d})",
                    device_ids)
                deleted["device"] = cur.execute(
                    f"DELETE FROM asset_device WHERE device_id IN ({holders_d})", device_ids)
            deleted["loan_by_mark"] = cur.execute(
                "DELETE FROM asset_loan WHERE purpose LIKE %s", (mlike,))
            deleted["reservation_by_mark"] = cur.execute(
                "DELETE FROM asset_device_reservation WHERE purpose LIKE %s", (mlike,))
            deleted["device_by_mark"] = cur.execute(
                "DELETE FROM asset_device WHERE asset_code LIKE %s OR device_name LIKE %s "
                "OR remark LIKE %s", (mlike, mlike, mlike))
            if receipt_ids_all:
                deleted["command_receipt"] = cur.execute(
                    f"DELETE FROM asset_command_receipt WHERE receipt_id IN ({ph(receipt_ids_all)})",
                    receipt_ids_all)
            counts["deleted"] = deleted

            # ---------------- 3) 断言残留 0（每条都是确定性谓词）
            remaining: dict[str, int] = {}
            remaining["device_by_mark"] = count(
                cur, "SELECT COUNT(*) AS n FROM asset_device WHERE asset_code LIKE %s "
                     "OR device_name LIKE %s OR remark LIKE %s", (mlike, mlike, mlike))
            remaining["transfer_by_mark"] = count(
                cur, "SELECT COUNT(*) AS n FROM asset_device_transfer WHERE reason LIKE %s", (mlike,))
            if device_ids:
                holders_d = ph(device_ids)
                for key, table in (("device_occupancy", "asset_device_occupancy"),
                                   ("device_custody", "asset_device_custody"),
                                   ("custody_change", "asset_custody_change"),
                                   ("device_restriction", "asset_device_restriction"),
                                   ("loan", "asset_loan"),
                                   ("reservation", "asset_device_reservation")):
                    remaining[key] = count(
                        cur, f"SELECT COUNT(*) AS n FROM {table} WHERE device_id IN ({holders_d})",
                        device_ids)
                remaining["device"] = count(
                    cur, f"SELECT COUNT(*) AS n FROM asset_device WHERE device_id IN ({holders_d})",
                    device_ids)
            if transfer_ids:
                holders_t = ph(transfer_ids)
                remaining["transfer"] = count(
                    cur, f"SELECT COUNT(*) AS n FROM asset_device_transfer "
                         f"WHERE transfer_id IN ({holders_t})", transfer_ids)
                remaining["approval_instance"] = count(
                    cur, f"SELECT COUNT(*) AS n FROM asset_approval_instance "
                         f"WHERE business_type = 'TRANSFER' AND business_id IN ({holders_t})",
                    transfer_ids)
            if instance_ids:
                holders_i = ph(instance_ids)
                remaining["approval_task"] = count(
                    cur, f"SELECT COUNT(*) AS n FROM asset_approval_task "
                         f"WHERE instance_id IN ({holders_i})", instance_ids)
                remaining["approval_event"] = count(
                    cur, f"SELECT COUNT(*) AS n FROM asset_approval_event "
                         f"WHERE instance_id IN ({holders_i})", instance_ids)
            if transfer_ids:
                remaining["use_event"] = count(
                    cur, f"SELECT COUNT(*) AS n FROM asset_use_event WHERE biz_type = 'TRANSFER' "
                         f"AND biz_id IN ({ph(transfer_ids)})", transfer_ids)
            if receipt_ids_all:
                remaining["command_receipt"] = count(
                    cur, f"SELECT COUNT(*) AS n FROM asset_command_receipt "
                         f"WHERE receipt_id IN ({ph(receipt_ids_all)})", receipt_ids_all)
            counts["remaining"] = remaining
            counts["remaining_total"] = sum(int(v) for v in remaining.values())
            counts["assetDeviceTotal"] = count(cur, "SELECT COUNT(*) AS n FROM asset_device", ())
    finally:
        conn.close()

    result_path.write_text(json.dumps(counts, ensure_ascii=False, indent=2, default=str),
                           encoding="utf-8")
    counts["result"] = str(result_path)
    print(json.dumps(counts, ensure_ascii=False, indent=2, default=str))
    total = int(counts.get("remaining_total") or 0)
    if total:
        raise SystemExit(f"清理未干净：remaining_total={total}（证据 {result_path}）")


if __name__ == "__main__":
    main()
