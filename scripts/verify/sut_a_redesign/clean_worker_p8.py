"""P8 平台 Worker 验收数据清理：先落证据，再按 MARK 谓词删干净。

为什么按 MARK 而不是按时间窗
-------------------------
用例里所有自造文本（任务名 / 说明 / 自盘实测位置 / 复核意见 / 差异依据与备注 / 幂等键）都带
`AI_AUTO_TEST_AREDESIGN_P8_W<6 位>`；这个 MARK 是构建期生成的常量，可在平台库
`task_case.snapshot` 里原样查到。用它做谓词是确定性的：不会碰基线里的 389 条历史盘点任务，
也不会碰别人的 run。

P8 的数据足迹（比 P6/P7 干净得多：不建设备、不建单）
------------------------------------------------
    建用例 → 下达基准：asset_inventory_task（1 行）+ asset_inventory_item（51 行）
             + asset_device_restriction(source_type='INVENTORY', source_id=task_id)（51 行）
    自盘/复核：asset_inventory_item 的 actual_*/verify_* + asset_inventory_event + asset_inventory_item_drift
    差异：asset_inventory_discrepancy；LOSS_DISPOSAL 再落 asset_inventory_pending_loss
          + asset_device_restriction(source_type='INVENTORY_LOSS', source_id=loss_id)
    LOCATION_FIX：asset_device.location 被改 + asset_device_custody(source_type='LOCATION_FIX')
          （设备有保管人时还有 asset_custody_change）
    接口写命令：asset_command_receipt（幂等键带 MARK）

清理顺序按逻辑依赖（这套表没有外键，顺序是为了不留孤儿）：
    item_drift → event → pending_loss → discrepancy → item → task
    → device_restriction（INVENTORY 按 task_id / INVENTORY_LOSS 按 loss_id）
    → device_custody（LOCATION_FIX，按本任务设备 + 解释含 MARK）
    → custody_change（原因含 MARK）
    → command_receipt（幂等键以 MARK 开头）
**删之前**先把被本任务改过的设备档案从 item 的 baseline_* 还原（location / service_status），
否则「删了单据、设备还停在 P8W 位置 / STOPPED」——那是最难查的一种残留。

两种收尾都覆盖
-----------
* 正常跑完：Worker 释放环境时 `env_service.release()` 已把 env_a 恢复成快照，这里查到 0 行——
  如实报告「已被环境快照恢复」，并仍断言 remaining 全 0；
* 中断/未释放（环境卡在 LEASED，或跑了探针没清）：行还在，删除后断言 remaining 全 0。

默认 dry-run，`--apply` 才删（A 库里有 800 台演示设备与 389 条历史盘点，误删代价比多跑一次高）。

用法：
    .venv\\Scripts\\python.exe scripts/verify/sut_a_redesign/clean_worker_p8.py --task-id 93
    .venv\\Scripts\\python.exe scripts/verify/sut_a_redesign/clean_worker_p8.py --task-id 93 --apply
    .venv\\Scripts\\python.exe scripts/verify/sut_a_redesign/clean_worker_p8.py --mark AI_AUTO_TEST_AREDESIGN_P8_W123456 --apply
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
MARK_PREFIX = "AI_AUTO_TEST_AREDESIGN_P8_W"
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
    """从冻结快照里取本轮 MARK 与 CASE_RUN_ID（都是确定性标识；三条用例共用一个 MARK）。"""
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


def contains(mark: str) -> str:
    return "%" + mark + "%"


def count(cur, sql: str, params) -> int:
    cur.execute(sql, params)
    return int(cur.fetchone()["n"])


def ids_of(rows: list[dict], column: str) -> list[int]:
    return [int(row[column]) for row in rows if row.get(column) is not None]


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--task-id", type=int, default=None, help="平台任务 id（从冻结快照读 MARK）")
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
    evidence_path = EVIDENCE / f"worker-p8-clean-{stamp}.json"
    result_path = EVIDENCE / f"worker-p8-clean-{stamp}-result.json"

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
            mlike, mcontains = like(mark), contains(mark)

            # ---------------- 1) 先取证：整条链按 MARK 谓词回查（删除前快照）
            tasks = read(cur, "SELECT * FROM asset_inventory_task WHERE task_name LIKE %s "
                              "OR remark LIKE %s", (mlike, mlike))
            task_ids = ids_of(tasks, "task_id")

            items = discrepancies = pending_losses = events = drifts = []
            if task_ids:
                holders_t = ph(task_ids)
                items = read(cur, f"SELECT * FROM asset_inventory_item "
                                  f"WHERE task_id IN ({holders_t})", task_ids)
                discrepancies = read(cur, f"SELECT * FROM asset_inventory_discrepancy "
                                          f"WHERE task_id IN ({holders_t})", task_ids)
                pending_losses = read(cur, f"SELECT * FROM asset_inventory_pending_loss "
                                           f"WHERE task_id IN ({holders_t})", task_ids)
                events = read(cur, f"SELECT * FROM asset_inventory_event "
                                   f"WHERE task_id IN ({holders_t})", task_ids)
                drifts = read(cur, f"SELECT * FROM asset_inventory_item_drift "
                                   f"WHERE task_id IN ({holders_t})", task_ids)

            item_ids = ids_of(items, "item_id")
            device_ids = ids_of(items, "device_id")
            discrepancy_ids = ids_of(discrepancies, "discrepancy_id")
            loss_ids = ids_of(pending_losses, "loss_id")

            freeze_restrictions = loss_restrictions = []
            if task_ids:
                freeze_restrictions = read(
                    cur, f"SELECT * FROM asset_device_restriction WHERE source_type = 'INVENTORY' "
                         f"AND source_id IN ({ph(task_ids)})", task_ids)
            if loss_ids:
                loss_restrictions = read(
                    cur, f"SELECT * FROM asset_device_restriction "
                         f"WHERE source_type = 'INVENTORY_LOSS' AND source_id IN ({ph(loss_ids)})",
                    loss_ids)

            custody = custody_changes = []
            if device_ids:
                # P7 位置纠错写的保管历史：解释文本里带 MARK（"位置文字纠错：盘点差异：<MARK> ..."）
                custody = read(cur, f"SELECT * FROM asset_device_custody WHERE device_id IN "
                                    f"({ph(device_ids)}) AND source_type = 'LOCATION_FIX' "
                                    f"AND change_reason LIKE %s", tuple(device_ids) + (mcontains,))
                custody_changes = read(cur, f"SELECT * FROM asset_custody_change WHERE device_id IN "
                                            f"({ph(device_ids)}) AND change_type = 'LOCATION_FIX' "
                                            f"AND reason LIKE %s", tuple(device_ids) + (mcontains,))

            receipts = read(cur, "SELECT * FROM asset_command_receipt WHERE idempotency_key LIKE %s",
                            (mlike,))

            # 设备档案里被本任务改过的行（location 以 MARK 开头 / 因 INVENTORY_LOSS 被置 STOPPED）
            device_restore = []
            if task_ids:
                device_restore = read(
                    cur, f"SELECT d.device_id, d.asset_code, d.location AS location_now, "
                         f"i.baseline_location, d.service_status AS service_now, "
                         f"i.baseline_service_status "
                         f"  FROM asset_device d JOIN asset_inventory_item i ON i.device_id = d.device_id "
                         f" WHERE i.task_id IN ({ph(task_ids)}) "
                         f"   AND (d.location LIKE %s OR (d.service_status = 'STOPPED' "
                         f"        AND i.baseline_service_status IS NOT NULL "
                         f"        AND i.baseline_service_status <> d.service_status))",
                    tuple(task_ids) + (mlike,))

            device_total = count(cur, "SELECT COUNT(*) AS n FROM asset_device", ())
            evidence = {
                "mark": mark,
                "runKey": run_key,
                "taskId": args.task_id,
                "capturedAt": counts["capturedAt"],
                "assetDeviceTotal": device_total,
                "task": tasks,
                "item": items,
                "discrepancy": discrepancies,
                "pendingLoss": pending_losses,
                "event": events,
                "drift": drifts,
                "freezeRestriction": freeze_restrictions,
                "lossRestriction": loss_restrictions,
                "deviceCustody": custody,
                "custodyChange": custody_changes,
                "commandReceipt": receipts,
                "deviceRestore": device_restore,
            }
            evidence_path.write_text(
                json.dumps(evidence, ensure_ascii=False, indent=2, default=str),
                encoding="utf-8")
            counts["evidence"] = str(evidence_path)

            captured = {
                "task": len(tasks), "item": len(items), "discrepancy": len(discrepancies),
                "pendingLoss": len(pending_losses), "event": len(events), "drift": len(drifts),
                "freezeRestriction": len(freeze_restrictions),
                "lossRestriction": len(loss_restrictions),
                "deviceCustody": len(custody), "custodyChange": len(custody_changes),
                "commandReceipt": len(receipts), "deviceRestore": len(device_restore),
                "assetDeviceTotal": int(device_total),
            }
            counts["captured"] = captured
            counts["ids"] = {
                "task": task_ids, "item": item_ids[:60], "device": device_ids[:60],
                "discrepancy": discrepancy_ids, "pendingLoss": loss_ids,
                "freezeRestriction": ids_of(freeze_restrictions, "restriction_id")[:60],
                "lossRestriction": ids_of(loss_restrictions, "restriction_id"),
                "deviceCustody": ids_of(custody, "custody_id"),
                "custodyChange": ids_of(custody_changes, "change_id"),
                "commandReceipt": ids_of(receipts, "receipt_id"),
                "deviceRestore": ids_of(device_restore, "device_id"),
            }

            nothing = not (task_ids or receipts or custody or custody_changes)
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

            # ---------------- 2) 先把设备档案从 item 的 baseline_* 还原（必须在删 item 之前）
            restored: dict[str, int] = {}
            if task_ids:
                holders_t = ph(task_ids)
                restored["device_location"] = cur.execute(
                    f"UPDATE asset_device d JOIN asset_inventory_item i "
                    f"   ON i.device_id = d.device_id AND i.task_id IN ({holders_t}) "
                    f"   SET d.location = i.baseline_location, "
                    f"       d.update_by = 'clean-worker-p8', d.update_time = now() "
                    f" WHERE d.location LIKE %s AND i.baseline_location IS NOT NULL",
                    tuple(task_ids) + (mlike,))
                if loss_ids:
                    holders_l = ph(loss_ids)
                    restored["device_service_status"] = cur.execute(
                        f"UPDATE asset_device d JOIN asset_inventory_item i "
                        f"   ON i.device_id = d.device_id AND i.task_id IN ({holders_t}) "
                        f"   SET d.service_status = i.baseline_service_status, "
                        f"       d.update_by = 'clean-worker-p8', d.update_time = now() "
                        f" WHERE d.service_status = 'STOPPED' "
                        f"   AND i.baseline_service_status IS NOT NULL "
                        f"   AND i.baseline_service_status <> d.service_status "
                        f"   AND EXISTS (SELECT 1 FROM asset_device_restriction r "
                        f"                WHERE r.device_id = d.device_id "
                        f"                  AND r.source_type = 'INVENTORY_LOSS' "
                        f"                  AND r.active_marker = 1 "
                        f"                  AND r.source_id IN ({holders_l}))",
                        tuple(task_ids) + tuple(loss_ids))
            counts["restored"] = restored

            # ---------------- 3) 按逻辑依赖删（子 → 父）
            deleted: dict[str, int] = {}
            if task_ids:
                holders_t = ph(task_ids)
                deleted["item_drift"] = cur.execute(
                    f"DELETE FROM asset_inventory_item_drift WHERE task_id IN ({holders_t})",
                    task_ids)
                deleted["event"] = cur.execute(
                    f"DELETE FROM asset_inventory_event WHERE task_id IN ({holders_t})", task_ids)
                deleted["pending_loss"] = cur.execute(
                    f"DELETE FROM asset_inventory_pending_loss WHERE task_id IN ({holders_t})",
                    task_ids)
                deleted["discrepancy"] = cur.execute(
                    f"DELETE FROM asset_inventory_discrepancy WHERE task_id IN ({holders_t})",
                    task_ids)
                deleted["item"] = cur.execute(
                    f"DELETE FROM asset_inventory_item WHERE task_id IN ({holders_t})", task_ids)
                deleted["task"] = cur.execute(
                    f"DELETE FROM asset_inventory_task WHERE task_id IN ({holders_t})", task_ids)
                deleted["freeze_restriction"] = cur.execute(
                    f"DELETE FROM asset_device_restriction WHERE source_type = 'INVENTORY' "
                    f"AND source_id IN ({holders_t})", task_ids)
            if loss_ids:
                deleted["loss_restriction"] = cur.execute(
                    f"DELETE FROM asset_device_restriction WHERE source_type = 'INVENTORY_LOSS' "
                    f"AND source_id IN ({ph(loss_ids)})", loss_ids)
            if custody_changes:
                deleted["custody_change"] = cur.execute(
                    f"DELETE FROM asset_custody_change WHERE change_id IN "
                    f"({ph(ids_of(custody_changes, 'change_id'))})",
                    ids_of(custody_changes, "change_id"))
            if custody:
                deleted["device_custody"] = cur.execute(
                    f"DELETE FROM asset_device_custody WHERE custody_id IN "
                    f"({ph(ids_of(custody, 'custody_id'))})", ids_of(custody, "custody_id"))
            if receipts:
                deleted["command_receipt"] = cur.execute(
                    f"DELETE FROM asset_command_receipt WHERE receipt_id IN "
                    f"({ph(ids_of(receipts, 'receipt_id'))})", ids_of(receipts, "receipt_id"))
            # 兜底：MARK 幂等键 / MARK 文本（万一上面按 id 定位漏了行）
            deleted["command_receipt_by_mark"] = cur.execute(
                "DELETE FROM asset_command_receipt WHERE idempotency_key LIKE %s", (mlike,))
            deleted["task_by_mark"] = cur.execute(
                "DELETE FROM asset_inventory_task WHERE task_name LIKE %s OR remark LIKE %s",
                (mlike, mlike))
            counts["deleted"] = deleted

            # ---------------- 4) 断言残留 0（每条都是确定性谓词）
            remaining: dict[str, int] = {}
            remaining["task_by_mark"] = count(
                cur, "SELECT COUNT(*) AS n FROM asset_inventory_task "
                     "WHERE task_name LIKE %s OR remark LIKE %s", (mlike, mlike))
            if task_ids:
                holders_t = ph(task_ids)
                for key, table in (("item", "asset_inventory_item"),
                                   ("discrepancy", "asset_inventory_discrepancy"),
                                   ("pending_loss", "asset_inventory_pending_loss"),
                                   ("event", "asset_inventory_event"),
                                   ("item_drift", "asset_inventory_item_drift")):
                    remaining[key] = count(
                        cur, f"SELECT COUNT(*) AS n FROM {table} WHERE task_id IN ({holders_t})",
                        task_ids)
                remaining["freeze_restriction"] = count(
                    cur, f"SELECT COUNT(*) AS n FROM asset_device_restriction "
                         f"WHERE source_type = 'INVENTORY' AND source_id IN ({holders_t})", task_ids)
            if loss_ids:
                remaining["loss_restriction"] = count(
                    cur, f"SELECT COUNT(*) AS n FROM asset_device_restriction "
                         f"WHERE source_type = 'INVENTORY_LOSS' AND source_id IN ({ph(loss_ids)})",
                    loss_ids)
            if custody:
                remaining["device_custody"] = count(
                    cur, f"SELECT COUNT(*) AS n FROM asset_device_custody WHERE custody_id IN "
                         f"({ph(ids_of(custody, 'custody_id'))})", ids_of(custody, "custody_id"))
            if custody_changes:
                remaining["custody_change"] = count(
                    cur, f"SELECT COUNT(*) AS n FROM asset_custody_change WHERE change_id IN "
                         f"({ph(ids_of(custody_changes, 'change_id'))})",
                    ids_of(custody_changes, "change_id"))
            remaining["command_receipt_by_mark"] = count(
                cur, "SELECT COUNT(*) AS n FROM asset_command_receipt WHERE idempotency_key LIKE %s",
                (mlike,))
            if device_ids:
                remaining["device_location_by_mark"] = count(
                    cur, f"SELECT COUNT(*) AS n FROM asset_device WHERE device_id IN "
                         f"({ph(device_ids)}) AND location LIKE %s",
                    tuple(device_ids) + (mlike,))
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
