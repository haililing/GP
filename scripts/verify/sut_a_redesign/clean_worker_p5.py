"""P5 平台 Worker 验收数据清理：先落证据，再按 MARK 谓词删干净。

为什么按 MARK 而不是按时间窗
--------------------------
Worker 用例里所有业务文本（asset_code / deviceName / 预约与借用 purpose / remark /
审批、交接、归还备注 / 幂等键 / 负向用例说明）都带 `AI_AUTO_TEST_AREDESIGN_P5W<6 位>`；
这个 MARK 是构建期生成的常量，可在平台库 `task_case.snapshot` 里原样查到。
用它做谓词是确定性的：不会碰到基线里的设备、借用、预约，也不会碰到别的 run。

两种收尾都覆盖
------------
* 正常跑完：Worker 释放环境时 `env_service.release()` 已把 env_a 恢复成 snapshot_v1，
  这里会查到 0 行——那就如实报告「已被环境快照恢复」，并仍断言 remaining 全 0；
* 中断/未释放（环境卡在 LEASED）：行还在，按本脚本删除后断言 remaining 全 0。

默认 dry-run，`--apply` 才删（P5 的库里有演示数据，误删的代价比多重跑一次高）。

删除顺序按逻辑依赖（这套表没有外键，顺序是为了不留孤儿）：
    asset_use_event → asset_loan_extension → asset_loan_return_inspection →
    asset_loan_handover → asset_loan → asset_device_reservation →
    asset_usage_record → asset_device_occupancy → asset_device_access_grant →
    asset_lab_member → asset_device → asset_command_receipt
（最后一张是幂等回执，任务书的表清单没列，但 MARK 写进了 idempotencyKey，
 不删就会留下带标识的孤儿行；P4 清理脚本同样处理了这张表。）

用法：
    .venv\\Scripts\\python.exe scripts/verify/sut_a_redesign/clean_worker_p5.py --task-id 78
    .venv\\Scripts\\python.exe scripts/verify/sut_a_redesign/clean_worker_p5.py --task-id 78 --apply
    .venv\\Scripts\\python.exe scripts/verify/sut_a_redesign/clean_worker_p5.py --mark AI_AUTO_TEST_AREDESIGN_P5W951216 --apply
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
MARK_PREFIX = "AI_AUTO_TEST_AREDESIGN_P5W"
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


def count(cur, sql: str, params) -> int:
    cur.execute(sql, params)
    return int(cur.fetchone()["n"])


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--task-id", type=int, default=None)
    parser.add_argument("--env", default=DEFAULT_ENV,
                        help="目标环境 env_a|env_b|env_variant（默认 env_a；库名取 .local/env.json）")
    parser.add_argument("--mark", default=None,
                        help="直接给 MARK（形如 AI_AUTO_TEST_AREDESIGN_P5W123456）")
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
    evidence_path = EVIDENCE / f"worker-p5-clean-{stamp}.json"
    result_path = EVIDENCE / f"worker-p5-clean-{stamp}-result.json"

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
            # ---------------- 1) 先取证：整条链按 MARK 谓词回查（删除前快照）
            mlike = like(mark)
            devices = read(cur, "SELECT * FROM asset_device WHERE asset_code LIKE %s "
                                "OR device_name LIKE %s OR remark LIKE %s",
                           (mlike, mlike, mlike))
            device_ids = [int(r["device_id"]) for r in devices]

            loans = read(cur, "SELECT * FROM asset_loan WHERE purpose LIKE %s"
                              + (" OR device_id IN (" + ph(device_ids) + ")" if device_ids else ""),
                         tuple([mlike] + device_ids))
            loan_ids = [int(r["loan_id"]) for r in loans]

            reservations = read(cur, "SELECT * FROM asset_device_reservation WHERE purpose LIKE %s"
                                     + (" OR device_id IN (" + ph(device_ids) + ")"
                                        if device_ids else ""),
                                tuple([mlike] + device_ids))
            resv_ids = [int(r["reservation_id"]) for r in reservations]

            usages = read(cur, "SELECT * FROM asset_usage_record WHERE purpose LIKE %s"
                                + (" OR device_id IN (" + ph(device_ids) + ")"
                                   if device_ids else ""),
                          tuple([mlike] + device_ids))
            usage_ids = [int(r["usage_id"]) for r in usages]

            handovers = inspections = extensions = []
            if loan_ids:
                holders = ph(loan_ids)
                handovers = read(cur, f"SELECT * FROM asset_loan_handover WHERE loan_id IN ({holders})",
                                 loan_ids)
                inspections = read(cur, f"SELECT * FROM asset_loan_return_inspection "
                                        f"WHERE loan_id IN ({holders})", loan_ids)
                extensions = read(cur, f"SELECT * FROM asset_loan_extension WHERE loan_id IN ({holders})",
                                  loan_ids)

            events = []
            if loan_ids or resv_ids or usage_ids:
                clauses, params = [], []
                if loan_ids:
                    clauses.append("(biz_type = 'LOAN' AND biz_id IN (" + ph(loan_ids) + "))")
                    params.extend(loan_ids)
                if resv_ids:
                    clauses.append("(biz_type = 'RESERVATION' AND biz_id IN (" + ph(resv_ids) + "))")
                    params.extend(resv_ids)
                if usage_ids:
                    clauses.append("(biz_type = 'USAGE' AND biz_id IN (" + ph(usage_ids) + "))")
                    params.extend(usage_ids)
                events = read(cur, "SELECT * FROM asset_use_event WHERE " + " OR ".join(clauses),
                              tuple(params))

            occupancies = grants = []
            if device_ids:
                holders_d = ph(device_ids)
                occupancies = read(cur, f"SELECT * FROM asset_device_occupancy "
                                        f"WHERE device_id IN ({holders_d})", device_ids)
                grants = read(cur, f"SELECT * FROM asset_device_access_grant "
                                   f"WHERE device_id IN ({holders_d})", device_ids)

            members = read(cur, "SELECT * FROM asset_lab_member WHERE remark LIKE %s", (mlike,))
            receipts = read(cur, "SELECT * FROM asset_command_receipt "
                                 "WHERE idempotency_key LIKE %s", (mlike,))
            device_total = count(cur, "SELECT COUNT(*) AS n FROM asset_device", ())

            evidence = {
                "mark": mark,
                "runKey": run_key,
                "taskId": args.task_id,
                "capturedAt": counts["capturedAt"],
                "assetDeviceTotal": device_total,
                "device": devices,
                "loan": loans,
                "reservation": reservations,
                "usage": usages,
                "loanHandover": handovers,
                "loanReturnInspection": inspections,
                "loanExtension": extensions,
                "useEvent": events,
                "occupancy": occupancies,
                "accessGrant": grants,
                "labMember": members,
                "commandReceipt": receipts,
            }
            evidence_path.write_text(
                json.dumps(evidence, ensure_ascii=False, indent=2, default=str),
                encoding="utf-8")
            counts["evidence"] = str(evidence_path)
            counts["captured"] = {
                "device": len(devices), "loan": len(loans), "reservation": len(reservations),
                "usage": len(usages), "handover": len(handovers),
                "inspection": len(inspections), "extension": len(extensions),
                "useEvent": len(events), "occupancy": len(occupancies),
                "accessGrant": len(grants), "labMember": len(members),
                "commandReceipt": len(receipts), "assetDeviceTotal": int(device_total),
            }

            nothing = not (device_ids or loan_ids or resv_ids or usage_ids or members or receipts)
            if nothing:
                counts["note"] = ("库里没有该 MARK 的任何行：环境已被 release 的 snapshot 恢复"
                                  "（或本就没跑起来）")
                counts["deleted"] = {}
                counts["remaining"] = {}
                counts["remaining_total"] = 0
                counts["assetDeviceTotal"] = int(device_total)
                counts["result"] = str(result_path)
                result_path.write_text(json.dumps(counts, ensure_ascii=False, indent=2,
                                                  default=str), encoding="utf-8")
                print(json.dumps(counts, ensure_ascii=False, indent=2, default=str))
                return

            if not args.apply:
                counts["note"] = "dry-run：只取证与统计，未删除；确认后加 --apply"
                counts["deleted"] = {}
                counts["remaining"] = {
                    "device": len(devices), "loan": len(loans),
                    "reservation": len(reservations), "usage": len(usages),
                    "handover": len(handovers), "inspection": len(inspections),
                    "extension": len(extensions), "useEvent": len(events),
                    "occupancy": len(occupancies), "accessGrant": len(grants),
                    "labMember": len(members), "commandReceipt": len(receipts),
                }
                counts["remaining_total"] = sum(int(v) for v in counts["remaining"].values())
                counts["result"] = str(result_path)
                result_path.write_text(json.dumps(counts, ensure_ascii=False, indent=2,
                                                  default=str), encoding="utf-8")
                print(json.dumps(counts, ensure_ascii=False, indent=2, default=str))
                return

            # ---------------- 2) 按逻辑依赖删（子 → 父）
            deleted: dict[str, int] = {}
            if loan_ids or resv_ids or usage_ids:
                clauses, params = [], []
                if loan_ids:
                    clauses.append("(biz_type = 'LOAN' AND biz_id IN (" + ph(loan_ids) + "))")
                    params.extend(loan_ids)
                if resv_ids:
                    clauses.append("(biz_type = 'RESERVATION' AND biz_id IN (" + ph(resv_ids) + "))")
                    params.extend(resv_ids)
                if usage_ids:
                    clauses.append("(biz_type = 'USAGE' AND biz_id IN (" + ph(usage_ids) + "))")
                    params.extend(usage_ids)
                deleted["use_event"] = cur.execute(
                    "DELETE FROM asset_use_event WHERE " + " OR ".join(clauses), tuple(params))
            if loan_ids:
                holders = ph(loan_ids)
                deleted["loan_extension"] = cur.execute(
                    f"DELETE FROM asset_loan_extension WHERE loan_id IN ({holders})", loan_ids)
                deleted["loan_return_inspection"] = cur.execute(
                    f"DELETE FROM asset_loan_return_inspection WHERE loan_id IN ({holders})",
                    loan_ids)
                deleted["loan_handover"] = cur.execute(
                    f"DELETE FROM asset_loan_handover WHERE loan_id IN ({holders})", loan_ids)
                deleted["loan"] = cur.execute(
                    f"DELETE FROM asset_loan WHERE loan_id IN ({holders})", loan_ids)
            deleted["loan_by_mark"] = cur.execute(
                "DELETE FROM asset_loan WHERE purpose LIKE %s", (mlike,))
            if resv_ids:
                deleted["reservation"] = cur.execute(
                    f"DELETE FROM asset_device_reservation WHERE reservation_id IN ({ph(resv_ids)})",
                    resv_ids)
            deleted["reservation_by_mark"] = cur.execute(
                "DELETE FROM asset_device_reservation WHERE purpose LIKE %s", (mlike,))
            if usage_ids:
                deleted["usage"] = cur.execute(
                    f"DELETE FROM asset_usage_record WHERE usage_id IN ({ph(usage_ids)})", usage_ids)
            deleted["usage_by_mark"] = cur.execute(
                "DELETE FROM asset_usage_record WHERE purpose LIKE %s", (mlike,))
            if device_ids:
                holders_d = ph(device_ids)
                deleted["occupancy"] = cur.execute(
                    f"DELETE FROM asset_device_occupancy WHERE device_id IN ({holders_d})",
                    device_ids)
                deleted["access_grant"] = cur.execute(
                    f"DELETE FROM asset_device_access_grant WHERE device_id IN ({holders_d})",
                    device_ids)
                deleted["device"] = cur.execute(
                    f"DELETE FROM asset_device WHERE device_id IN ({holders_d})", device_ids)
            deleted["device_by_mark"] = cur.execute(
                "DELETE FROM asset_device WHERE asset_code LIKE %s OR device_name LIKE %s "
                "OR remark LIKE %s", (mlike, mlike, mlike))
            deleted["lab_member"] = cur.execute(
                "DELETE FROM asset_lab_member WHERE remark LIKE %s", (mlike,))
            deleted["command_receipt"] = cur.execute(
                "DELETE FROM asset_command_receipt WHERE idempotency_key LIKE %s", (mlike,))
            counts["deleted"] = deleted

            # ---------------- 3) 断言残留 0（每条都是确定性谓词）
            remaining: dict[str, int] = {}
            if loan_ids or resv_ids or usage_ids:
                clauses, params = [], []
                if loan_ids:
                    clauses.append("(biz_type = 'LOAN' AND biz_id IN (" + ph(loan_ids) + "))")
                    params.extend(loan_ids)
                if resv_ids:
                    clauses.append("(biz_type = 'RESERVATION' AND biz_id IN (" + ph(resv_ids) + "))")
                    params.extend(resv_ids)
                if usage_ids:
                    clauses.append("(biz_type = 'USAGE' AND biz_id IN (" + ph(usage_ids) + "))")
                    params.extend(usage_ids)
                remaining["use_event"] = count(
                    cur, "SELECT COUNT(*) AS n FROM asset_use_event WHERE " + " OR ".join(clauses),
                    tuple(params))
            if loan_ids:
                holders = ph(loan_ids)
                remaining["loan_extension"] = count(
                    cur, f"SELECT COUNT(*) AS n FROM asset_loan_extension WHERE loan_id IN ({holders})",
                    loan_ids)
                remaining["loan_return_inspection"] = count(
                    cur, f"SELECT COUNT(*) AS n FROM asset_loan_return_inspection "
                         f"WHERE loan_id IN ({holders})", loan_ids)
                remaining["loan_handover"] = count(
                    cur, f"SELECT COUNT(*) AS n FROM asset_loan_handover WHERE loan_id IN ({holders})",
                    loan_ids)
                remaining["loan"] = count(
                    cur, f"SELECT COUNT(*) AS n FROM asset_loan WHERE loan_id IN ({holders})",
                    loan_ids)
            remaining["loan_by_mark"] = count(
                cur, "SELECT COUNT(*) AS n FROM asset_loan WHERE purpose LIKE %s", (mlike,))
            if resv_ids:
                remaining["reservation"] = count(
                    cur, f"SELECT COUNT(*) AS n FROM asset_device_reservation "
                         f"WHERE reservation_id IN ({ph(resv_ids)})", resv_ids)
            remaining["reservation_by_mark"] = count(
                cur, "SELECT COUNT(*) AS n FROM asset_device_reservation WHERE purpose LIKE %s",
                (mlike,))
            if usage_ids:
                remaining["usage"] = count(
                    cur, f"SELECT COUNT(*) AS n FROM asset_usage_record "
                         f"WHERE usage_id IN ({ph(usage_ids)})", usage_ids)
            remaining["usage_by_mark"] = count(
                cur, "SELECT COUNT(*) AS n FROM asset_usage_record WHERE purpose LIKE %s", (mlike,))
            if device_ids:
                holders_d = ph(device_ids)
                remaining["occupancy"] = count(
                    cur, f"SELECT COUNT(*) AS n FROM asset_device_occupancy "
                         f"WHERE device_id IN ({holders_d})", device_ids)
                remaining["access_grant"] = count(
                    cur, f"SELECT COUNT(*) AS n FROM asset_device_access_grant "
                         f"WHERE device_id IN ({holders_d})", device_ids)
                remaining["device"] = count(
                    cur, f"SELECT COUNT(*) AS n FROM asset_device WHERE device_id IN ({holders_d})",
                    device_ids)
            remaining["device_by_mark"] = count(
                cur, "SELECT COUNT(*) AS n FROM asset_device WHERE asset_code LIKE %s "
                     "OR device_name LIKE %s OR remark LIKE %s", (mlike, mlike, mlike))
            remaining["lab_member"] = count(
                cur, "SELECT COUNT(*) AS n FROM asset_lab_member WHERE remark LIKE %s", (mlike,))
            remaining["command_receipt"] = count(
                cur, "SELECT COUNT(*) AS n FROM asset_command_receipt "
                     "WHERE idempotency_key LIKE %s", (mlike,))
            counts["remaining"] = remaining
            counts["remaining_total"] = sum(int(v) for v in remaining.values())
            counts["assetDeviceTotal"] = count(cur, "SELECT COUNT(*) AS n FROM asset_device", ())
    finally:
        conn.close()

    counts["result"] = str(result_path)
    result_path.write_text(json.dumps(counts, ensure_ascii=False, indent=2, default=str),
                           encoding="utf-8")
    print(json.dumps(counts, ensure_ascii=False, indent=2, default=str))
    total = int(counts.get("remaining_total") or 0)
    if total:
        raise SystemExit(f"清理未干净：remaining_total={total}（证据 {result_path}）")


if __name__ == "__main__":
    main()
