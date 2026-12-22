"""P10 平台 Worker 验收数据清理：先落证据，再**校验标记**后按 MARK 删干净。

为什么不是「按 task_id 或时间窗删」
-------------------------------
* 平台任务 id 与 A 库主键没有对应关系；
* 环境池每次 acquire 都整库恢复快照，`AUTO_INCREMENT` 回到快照位置 ——
  上一轮删掉的 id 会被下一轮重新发出去（HANDOVER §4 第一条，task 70 就死在这）。
所以只认构建期写进数据的**确定性标识**，并且删之前逐行校验「这台设备/这条隐患确实属于 P10 夹具」。

P10 的数据足迹
------------
    asset_safety_check          检查任务/记录（plan_note 带 MARK）
    asset_safety_issue          隐患（description / severity_reason 带 MARK；或挂在上面那条 check 上）
    asset_safety_issue_attachment  照片（按 issue_id 定位；磁盘文件另见 attachmentFiles）
    asset_safety_issue_event    时间线（按 issue_id）
    asset_safety_impact         受影响业务快照（按 issue_id）
    asset_device_restriction    SAFETY_ISSUE / SAFETY_URGENT（source_id = issue_id）
    asset_device_hold           普通停用（hold_reason 带 MARK，仅 P10 夹具设备）
    asset_loan / asset_device_occupancy   用例 B 的前置借用（purpose 带 MARK）
    asset_command_receipt       写命令幂等键（含 MARK）

删完还要把设备的技术状态还原：**只**在「该设备已无任何有效限制/停用」且「当前仍是 STOPPED」
且「属于 P10 夹具」时才写回 READY —— 否则删了限制、设备还停在 STOPPED，是最难查的一种残留。

默认 dry-run，`--apply` 才删（A 库里有 800 台演示设备，误删代价远高于多跑一次）。

用法
----
    .venv\\Scripts\\python.exe scripts/verify/sut_a_redesign/clean_worker_p10.py --task-id 128
    .venv\\Scripts\\python.exe scripts/verify/sut_a_redesign/clean_worker_p10.py --task-id 128 --apply
    .venv\\Scripts\\python.exe scripts/verify/sut_a_redesign/clean_worker_p10.py --mark AI_AUTO_TEST_AREDESIGN_P10_W123456 --apply
    # 照片文件默认只登记不删；确认 A 的上传根目录后：
    ... --apply --files-root "D:\\ruoyi\\uploadPath\\upload"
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
MARK_PREFIX = "AI_AUTO_TEST_AREDESIGN_P10_W"
# MARK = 前缀 + 10 位时间戳（%m%d%H%M%S）。早先写成 `\d{6}|\d{8}` 时，正则只吃到前 6 位，
# 取出来的 MARK 是 ..._W120814（截断），按它查库 0 行 —— 清理会「干净地什么都没删」。
MARK_RE = re.compile(MARK_PREFIX + r"\d{6,14}")
FIXTURE_ASSET_LIKE = "AI_AUTO_TEST_AREDESIGN_P10_FIXTURE%"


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


def env_entry(env: str) -> dict:
    """环境在 `.local/env.json` 里的登记项（库名/上传目录的唯一来源）。缺了就明确失败。"""
    try:
        data = json.loads((LOCAL / "env.json").read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise SystemExit(f"缺少 {LOCAL / 'env.json'}：无法把环境映射到库名（不猜库名）") from None
    environments = data.get("environments") or {}
    entry = environments.get(env)
    if not entry:
        raise SystemExit(f"未知环境 {env}；已知：{'、'.join(sorted(environments)) or '（空）'}")
    return entry


def env_database(env: str) -> str:
    """环境 → 业务库名。**不猜库名**。

    为什么不再写死 `ry_asset_env_a`：Worker 现在按租约把库断言绑到 env_a/env_b/env_variant
    之一，清理脚本只认 env_a 就等于「永远清不到其它环境跑出来的夹具」。库名必须跟着环境走，
    而且要和恢复（`scripts/env/restore.py`）读同一份配置。
    """
    database = (env_entry(env) or {}).get("db")
    if not database:
        raise SystemExit(f"环境 {env} 没有登记 db，拒绝猜库名")
    return str(database)


def upload_dir(env: str) -> Path:
    """A 的上传根目录：也跟环境走（三个环境各有自己的 uploads 目录）。

    只清库行、不清文件等于留下孤儿文件；ORA 反过来说，拿 env_a 的目录去删 env_b 的库，
    行没了文件还在。默认值取 `.local/env.json`，与 `restore.py` 清/回填的是同一个目录。
    """
    entry = env_entry(env) or {}
    return Path(entry.get("upload_dir") or rf"D:\RuoYi-Vue\uploads_{env}")


def sut_conn(env: str = DEFAULT_ENV):
    """A 库连接：账号/地址取 runtime 配置，**库名按 env 解析**（见 `env_database`）。"""
    raw = json.loads((LOCAL / "a-redesign-runtime.json").read_text(encoding="utf-8"))
    db = raw["db"]
    return pymysql.connect(host=db["host"], port=int(db["port"]), user=db["user"],
                           password=db["password"], database=env_database(env), charset="utf8mb4",
                           autocommit=True, cursorclass=pymysql.cursors.DictCursor)


def mark_and_run_key_of_task(task_id: int) -> tuple[str, str | None]:
    """从冻结快照里取本轮 MARK 与 CASE_RUN_ID（三条用例共用一个 MARK）。"""
    conn = platform_conn()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT snapshot FROM task_case WHERE task_id=%s ORDER BY case_no", (task_id,))
            rows = cur.fetchall()
    finally:
        conn.close()
    if not rows:
        raise SystemExit(f"任务 {task_id} 没有冻结用例快照，取不到 MARK")
    raw = rows[0]["snapshot"]
    text = raw if isinstance(raw, str) else json.dumps(raw, ensure_ascii=False)
    case = json.loads(text) if isinstance(raw, (str, bytes, bytearray)) else raw
    found = None
    for hit in MARK_RE.finditer(text):
        found = hit.group(0)
        break
    if not found:
        raise SystemExit(f"任务 {task_id} 的快照里没有 {MARK_PREFIX} 标识")
    return found, case.get("case_run_id")


def ph(items) -> str:
    return ",".join(["%s"] * len(items))


def read(cur, sql: str, params) -> list[dict]:
    cur.execute(sql, params)
    return list(cur.fetchall())


def count(cur, sql: str, params) -> int:
    cur.execute(sql, params)
    return int(cur.fetchone()["n"])


def ids_of(rows: list[dict], column: str) -> list[int]:
    return [int(row[column]) for row in rows if row.get(column) is not None]


def contains(mark: str) -> str:
    return "%" + mark + "%"


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--task-id", type=int, default=None, help="平台任务 id（从冻结快照读 MARK）")
    parser.add_argument("--env", default=DEFAULT_ENV,
                        help="目标环境 env_a|env_b|env_variant（默认 env_a；库名取 .local/env.json）")
    parser.add_argument("--mark", default=None, help=f"直接给 MARK（形如 {MARK_PREFIX}123456）")
    parser.add_argument("--apply", action="store_true", help="真正执行删除；不给就是 dry-run")
    parser.add_argument("--files-root", default=None,
                        help="A 系统上传根目录（默认取 .local/env.json 里该环境的 upload_dir；"
                             "路径必须在其下）")
    args = parser.parse_args()
    if not args.mark and not args.task_id:
        raise SystemExit("必须给 --task-id 或 --mark")

    run_key = None
    if args.mark:
        mark = args.mark
        if not mark.startswith(MARK_PREFIX):
            raise SystemExit(f"MARK 必须以 {MARK_PREFIX} 开头，实际 {mark}")
    else:
        mark, run_key = mark_and_run_key_of_task(args.task_id)

    EVIDENCE.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    evidence_path = EVIDENCE / f"worker-p10-clean-{stamp}.json"
    result_path = EVIDENCE / f"worker-p10-clean-{stamp}-result.json"

    counts: dict[str, object] = {
        "mark": mark, "taskId": args.task_id, "runKey": run_key,
        "dryRun": not args.apply, "capturedAt": datetime.now().isoformat(timespec="seconds"),
    }
    counts["env"] = args.env
    counts["database"] = env_database(args.env)
    counts["uploadDir"] = str(upload_dir(args.env))
    skipped: list[dict] = []

    print(f"[env={args.env}] 目标库 {env_database(args.env)} 上传目录 {upload_dir(args.env)}",
          flush=True)
    conn = sut_conn(args.env)
    try:
        with conn.cursor() as cur:
            mc = contains(mark)

            # ---------------- 1) 取证（删除前快照）----------------
            checks = read(cur, "SELECT * FROM asset_safety_check "
                               "WHERE plan_note LIKE %s OR remark LIKE %s", (mc, mc))
            check_ids = ids_of(checks, "check_id")

            issues = []
            if check_ids:
                issues = read(cur, f"SELECT * FROM asset_safety_issue WHERE check_id IN ({ph(check_ids)}) "
                                   f"   OR description LIKE %s", tuple(check_ids) + (mc,))
            else:
                issues = read(cur, "SELECT * FROM asset_safety_issue WHERE description LIKE %s", (mc,))
            issue_ids = ids_of(issues, "issue_id")

            # ---- 校验：设备必须是 P10 夹具，隐患必须带 MARK 或挂在我们的 check 上
            device_ids = sorted({int(r["device_id"]) for r in checks + issues if r.get("device_id")})
            devices = []
            if device_ids:
                devices = read(cur, f"SELECT device_id, asset_code, service_status, lifecycle_status "
                                    f"  FROM asset_device WHERE device_id IN ({ph(device_ids)})",
                               device_ids)
            code_by_device = {int(r["device_id"]): str(r["asset_code"]) for r in devices}
            fixture_device_ids = {dev for dev, code in code_by_device.items()
                                  if code.startswith("AI_AUTO_TEST_AREDESIGN_P10_FIXTURE")}

            keep_checks, keep_issues = [], []
            for row in checks:
                dev = int(row["device_id"])
                if dev in fixture_device_ids:
                    keep_checks.append(row)
                else:
                    skipped.append({"table": "asset_safety_check", "id": row["check_id"],
                                    "reason": f"设备 {dev} 不是 P10 夹具（{code_by_device.get(dev)}）"})
            keep_check_ids = set(ids_of(keep_checks, "check_id"))
            for row in issues:
                dev = int(row["device_id"])
                own_check = int(row["check_id"]) in keep_check_ids if row.get("check_id") else False
                if dev not in fixture_device_ids:
                    skipped.append({"table": "asset_safety_issue", "id": row["issue_id"],
                                    "reason": f"设备 {dev} 不是 P10 夹具（{code_by_device.get(dev)}）"})
                elif not own_check and mark not in str(row.get("description") or "") \
                        and mark not in str(row.get("severity_reason") or ""):
                    skipped.append({"table": "asset_safety_issue", "id": row["issue_id"],
                                    "reason": "既不在本 MARK 的检查下，描述里也没有 MARK"})
                else:
                    keep_issues.append(row)
            check_ids = sorted(keep_check_ids)
            issue_ids = ids_of(keep_issues, "issue_id")
            device_ids = sorted({int(r["device_id"]) for r in keep_checks + keep_issues})

            events = impacts = attachments = []
            if issue_ids:
                events = read(cur, f"SELECT * FROM asset_safety_issue_event "
                                   f"WHERE issue_id IN ({ph(issue_ids)})", issue_ids)
                impacts = read(cur, f"SELECT * FROM asset_safety_impact "
                                    f"WHERE issue_id IN ({ph(issue_ids)})", issue_ids)
                attachments = read(cur, f"SELECT * FROM asset_safety_issue_attachment "
                                        f"WHERE issue_id IN ({ph(issue_ids)})", issue_ids)

            restrictions = []
            if issue_ids:
                restrictions = read(cur, f"SELECT * FROM asset_device_restriction "
                                         f"WHERE source_id IN ({ph(issue_ids)}) "
                                         f"  AND source_type IN ('SAFETY_ISSUE','SAFETY_URGENT')",
                                    issue_ids)
            # 校验：限制的来源必须是 SAFETY_*，且设备必须一致
            keep_restrictions = []
            for row in restrictions:
                if not str(row["source_type"]).startswith("SAFETY"):
                    skipped.append({"table": "asset_device_restriction", "id": row["restriction_id"],
                                    "reason": f"source_type={row['source_type']} 不是安全限制"})
                    continue
                if int(row["device_id"]) not in fixture_device_ids:
                    skipped.append({"table": "asset_device_restriction", "id": row["restriction_id"],
                                    "reason": "设备不是 P10 夹具"})
                    continue
                keep_restrictions.append(row)
            restrictions = keep_restrictions

            holds = read(cur, "SELECT * FROM asset_device_hold WHERE hold_reason LIKE %s", (mc,))
            holds = [row for row in holds if int(row["device_id"]) in fixture_device_ids]

            loans = read(cur, "SELECT * FROM asset_loan WHERE purpose LIKE %s", (mc,))
            loans = [row for row in loans if int(row["device_id"]) in fixture_device_ids]
            loan_ids = ids_of(loans, "loan_id")
            occupancies = []
            if loan_ids:
                occupancies = read(cur, f"SELECT * FROM asset_device_occupancy "
                                        f"WHERE source_type = 'LOAN' AND source_id IN ({ph(loan_ids)})",
                                   loan_ids)

            receipts = read(cur, "SELECT * FROM asset_command_receipt WHERE idempotency_key LIKE %s",
                            (mc,))

            evidence = {
                "mark": mark, "runKey": run_key, "taskId": args.task_id,
                "capturedAt": counts["capturedAt"],
                "check": keep_checks, "issue": keep_issues, "event": events, "impact": impacts,
                "attachment": attachments, "restriction": restrictions, "hold": holds,
                "loan": loans, "occupancy": occupancies, "commandReceipt": receipts,
                "skipped": skipped,
                "devices": devices,
            }
            evidence_path.write_text(json.dumps(evidence, ensure_ascii=False, indent=2, default=str),
                                     encoding="utf-8")
            counts["evidence"] = str(evidence_path)
            counts["captured"] = {
                "check": len(keep_checks), "issue": len(keep_issues), "event": len(events),
                "impact": len(impacts), "attachment": len(attachments),
                "restriction": len(restrictions), "hold": len(holds), "loan": len(loans),
                "occupancy": len(occupancies), "commandReceipt": len(receipts),
            }
            counts["skipped"] = skipped
            counts["ids"] = {
                "check": check_ids, "issue": issue_ids, "device": device_ids,
                "restriction": ids_of(restrictions, "restriction_id"),
                "hold": ids_of(holds, "hold_id"), "loan": loan_ids,
                "attachment": ids_of(attachments, "attachment_id"),
            }
            counts["attachmentFiles"] = sorted({str(r["storage_path"]) for r in attachments
                                                if r.get("storage_path")})

            nothing = not (check_ids or issue_ids or holds or loans or receipts)
            if nothing:
                counts["note"] = ("库里没有该 MARK 的 P10 痕迹：环境已被 release 的 snapshot 恢复"
                                  "（或本轮根本没跑起来）")
                counts["deleted"] = {}
                counts["remaining"] = {}
                counts["remaining_total"] = 0
                result_path.write_text(json.dumps(counts, ensure_ascii=False, indent=2, default=str),
                                       encoding="utf-8")
                counts["result"] = str(result_path)
                print(json.dumps(counts, ensure_ascii=False, indent=2, default=str))
                return

            if not args.apply:
                counts["note"] = "dry-run：只取证与统计，未删除；确认后加 --apply"
                counts["deleted"] = {}
                counts["remaining"] = dict(counts["captured"])
                counts["remaining_total"] = sum(int(v) for v in counts["captured"].values())
                result_path.write_text(json.dumps(counts, ensure_ascii=False, indent=2, default=str),
                                       encoding="utf-8")
                counts["result"] = str(result_path)
                print(json.dumps(counts, ensure_ascii=False, indent=2, default=str))
                return

            # ---------------- 2) 按逻辑依赖删（子 → 父）----------------
            deleted: dict[str, int] = {}
            if attachments:
                aids = ids_of(attachments, "attachment_id")
                deleted["attachment"] = cur.execute(
                    f"DELETE FROM asset_safety_issue_attachment WHERE attachment_id IN ({ph(aids)})",
                    aids)
            if issue_ids:
                deleted["impact"] = cur.execute(
                    f"DELETE FROM asset_safety_impact WHERE issue_id IN ({ph(issue_ids)})", issue_ids)
                deleted["event"] = cur.execute(
                    f"DELETE FROM asset_safety_issue_event WHERE issue_id IN ({ph(issue_ids)})",
                    issue_ids)
            if restrictions:
                rids = ids_of(restrictions, "restriction_id")
                deleted["restriction"] = cur.execute(
                    f"DELETE FROM asset_device_restriction WHERE restriction_id IN ({ph(rids)})", rids)
            if issue_ids:
                deleted["issue"] = cur.execute(
                    f"DELETE FROM asset_safety_issue WHERE issue_id IN ({ph(issue_ids)})", issue_ids)
            if check_ids:
                deleted["check"] = cur.execute(
                    f"DELETE FROM asset_safety_check WHERE check_id IN ({ph(check_ids)})", check_ids)
            if holds:
                hids = ids_of(holds, "hold_id")
                deleted["hold"] = cur.execute(
                    f"DELETE FROM asset_device_hold WHERE hold_id IN ({ph(hids)})", hids)
            if occupancies:
                oids = ids_of(occupancies, "occupancy_id")
                deleted["occupancy"] = cur.execute(
                    f"DELETE FROM asset_device_occupancy WHERE occupancy_id IN ({ph(oids)})", oids)
            if loan_ids:
                deleted["loan"] = cur.execute(
                    f"DELETE FROM asset_loan WHERE loan_id IN ({ph(loan_ids)})", loan_ids)
            if receipts:
                rids = ids_of(receipts, "receipt_id")
                deleted["commandReceipt"] = cur.execute(
                    f"DELETE FROM asset_command_receipt WHERE receipt_id IN ({ph(rids)})", rids)
            # 兜底：MARK 文本 / 幂等键（万一上面按 id 定位漏了行）
            deleted["check_by_mark"] = cur.execute(
                "DELETE FROM asset_safety_check WHERE plan_note LIKE %s OR remark LIKE %s", (mc, mc))
            deleted["hold_by_mark"] = cur.execute(
                "DELETE FROM asset_device_hold WHERE hold_reason LIKE %s AND device_id IN ("
                "SELECT device_id FROM asset_device WHERE asset_code LIKE %s)", (mc, FIXTURE_ASSET_LIKE))
            deleted["commandReceipt_by_mark"] = cur.execute(
                "DELETE FROM asset_command_receipt WHERE idempotency_key LIKE %s", (mc,))
            counts["deleted"] = deleted

            # ---------------- 3) 设备技术状态还原（只碰 P10 夹具、且确实已无来源）----
            restored = 0
            if device_ids:
                holders = ph(device_ids)
                restored = cur.execute(
                    f"UPDATE asset_device SET service_status = 'READY', "
                    f"       update_by = 'clean-worker-p10', update_time = now() "
                    f" WHERE device_id IN ({holders}) AND asset_code LIKE %s "
                    f"   AND service_status = 'STOPPED' AND lifecycle_status = 'REGISTERED' "
                    f"   AND NOT EXISTS (SELECT 1 FROM asset_device_restriction r "
                    f"                    WHERE r.device_id = asset_device.device_id "
                    f"                      AND r.active_marker = 0) "
                    f"   AND NOT EXISTS (SELECT 1 FROM asset_device_hold h "
                    f"                    WHERE h.device_id = asset_device.device_id "
                    f"                      AND h.active_marker = 0)",
                    tuple(device_ids) + (FIXTURE_ASSET_LIKE,))
            counts["restoredDeviceStatus"] = restored

            # ---------------- 4) 照片文件（可选，路径必须在 --files-root 下）----
            removed_files, kept_files = [], []
            root = (Path(args.files_root).resolve() if args.files_root
                    else upload_dir(args.env).resolve())
            for row in attachments:
                raw = row.get("storage_path")
                if not raw:
                    continue
                candidate = Path(str(raw))
                if root is None:
                    kept_files.append(str(candidate))
                    continue
                target = candidate if candidate.is_absolute() else (root / candidate)
                try:
                    target = target.resolve()
                except OSError:
                    kept_files.append(str(candidate))
                    continue
                if root not in target.parents and target != root:
                    kept_files.append(str(candidate))
                    continue
                if target.is_file():
                    try:
                        target.unlink()
                        removed_files.append(str(target))
                    except OSError as error:  # noqa: BLE001
                        kept_files.append(f"{target}（删除失败：{error}）")
            counts["removedFiles"] = removed_files
            counts["keptFiles"] = kept_files

            # ---------------- 5) 断言残留 0 ----------------
            remaining = {
                "check_by_mark": count(
                    cur, "SELECT COUNT(*) AS n FROM asset_safety_check "
                         "WHERE plan_note LIKE %s OR remark LIKE %s", (mc, mc)),
                "hold_by_mark": count(
                    cur, "SELECT COUNT(*) AS n FROM asset_device_hold WHERE hold_reason LIKE %s", (mc,)),
                "loan_by_mark": count(
                    cur, "SELECT COUNT(*) AS n FROM asset_loan WHERE purpose LIKE %s", (mc,)),
                "commandReceipt_by_mark": count(
                    cur, "SELECT COUNT(*) AS n FROM asset_command_receipt "
                         "WHERE idempotency_key LIKE %s", (mc,)),
            }
            if issue_ids:
                remaining["issue"] = count(
                    cur, f"SELECT COUNT(*) AS n FROM asset_safety_issue "
                         f"WHERE issue_id IN ({ph(issue_ids)})", issue_ids)
                remaining["event"] = count(
                    cur, f"SELECT COUNT(*) AS n FROM asset_safety_issue_event "
                         f"WHERE issue_id IN ({ph(issue_ids)})", issue_ids)
                remaining["impact"] = count(
                    cur, f"SELECT COUNT(*) AS n FROM asset_safety_impact "
                         f"WHERE issue_id IN ({ph(issue_ids)})", issue_ids)
                remaining["restriction"] = count(
                    cur, f"SELECT COUNT(*) AS n FROM asset_device_restriction "
                         f"WHERE source_id IN ({ph(issue_ids)}) "
                         f"  AND source_type IN ('SAFETY_ISSUE','SAFETY_URGENT')", issue_ids)
            if check_ids:
                remaining["check"] = count(
                    cur, f"SELECT COUNT(*) AS n FROM asset_safety_check "
                         f"WHERE check_id IN ({ph(check_ids)})", check_ids)
            if device_ids:
                remaining["device_left_stopped"] = count(
                    cur, f"SELECT COUNT(*) AS n FROM asset_device WHERE device_id IN ({ph(device_ids)}) "
                         f"  AND service_status = 'STOPPED' AND lifecycle_status = 'REGISTERED' "
                         f"  AND asset_code LIKE %s", tuple(device_ids) + (FIXTURE_ASSET_LIKE,))
            counts["remaining"] = remaining
            counts["remaining_total"] = sum(int(v) for v in remaining.values())
            counts["skippedTotal"] = len(skipped)
    finally:
        conn.close()

    result_path.write_text(json.dumps(counts, ensure_ascii=False, indent=2, default=str),
                           encoding="utf-8")
    counts["result"] = str(result_path)
    print(json.dumps(counts, ensure_ascii=False, indent=2, default=str))
    total = int(counts.get("remaining_total") or 0)
    if total:
        raise SystemExit(f"清理未干净：remaining_total={total}（证据 {result_path}）")
    if counts.get("skipped"):
        raise SystemExit(f"有 {len(counts['skipped'])} 行未通过标记校验、未删除（见证据 {result_path}）")


if __name__ == "__main__":
    main()
