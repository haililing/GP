"""P11 Worker 夹具清理（默认 dry-run；`--apply` 才真删）。

清理什么
--------
`scripts/seed/create_worker_cases_p11.py` 建的每一条夹具都带同一个标识
`AI_AUTO_TEST_AREDESIGN_P11W_<6 位>`，落在这些位置：

| 位置 | 标识列 | 判定 |
|---|---|---|
| 设备（legacy-intake） | `asset_device.asset_code` | 前缀就是 MARK |
| 档案（UI 上传 / 接口上传） | `asset_device_document.document_name` / `description` | 归属本批设备，或名字里有 MARK |
| 实验室成员 | `asset_lab_member.remark` | `remark` 含 MARK |
| 报表夹具（购置申请 → 四节点审批） | `asset_purchase.title` | 标题含 MARK |
| 审批实例 / 任务 / 事件 | `asset_approval_instance.business_id` | 经 purchase_id 反查 |
| 经费预占 | `asset_fund_reservation.purchase_id` | 反查后**先回减经费额度**再删行 |
| 购置版本 / 明细 | `asset_purchase_version.purchase_id` | 先子后父 |
| 物理文件 | `asset_device_document.storage_path` | `${ruoyi.profile}/secure/<rel>`（也兼容 `<profile>/<rel>`） |

为什么默认 dry-run
------------------
AGENTS.md 规则 5：写库的自动化数据必须能「用一条确定性谓词清干净」，而且**先存证据再清理**。
先看一眼要删什么、会不会误伤（比如 `remaining` 计数、文件名清单），确认后再 `--apply`。

Worker 释放环境会整库恢复，所以真跑过的任务在 release 之后这里多半全是 0 —— 那是正常的，
不是「没建过数据」。要看「建过」，请读任务证据里的终局 DB 断言。

用法
----
    # 看一眼（默认）
    .venv\\Scripts\\python.exe scripts/verify/sut_a_redesign/clean_worker_p11.py --mark AI_AUTO_TEST_AREDESIGN_P11W_123456
    # 按任务 ID 反查 MARK（mark 从冻结快照里取，不用手抄）
    .venv\\Scripts\\python.exe scripts/verify/sut_a_redesign/clean_worker_p11.py --task-id 130
    # 真删
    .venv\\Scripts\\python.exe scripts/verify/sut_a_redesign/clean_worker_p11.py --task-id 130 --apply
    # 输出 JSON 到文件
    .venv\\Scripts\\python.exe scripts/verify/sut_a_redesign/clean_worker_p11.py --mark ... --json-out out.json
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from urllib.parse import urlsplit

import pymysql

ROOT = Path(__file__).resolve().parents[3]
LOCAL = ROOT / ".local"
MARK_PREFIX = "AI_AUTO_TEST_AREDESIGN_P11W_"
DEFAULT_ENV = "env_a"
PROJECT_ID = 17
LAB_ID = 17


# ---------------------------------------------------------------- 连接
def runtime() -> dict:
    return json.loads((LOCAL / "a-redesign-runtime.json").read_text(encoding="utf-8"))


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


def env_database(env: str = DEFAULT_ENV) -> str:
    database = (env_entry(env) or {}).get("db")
    if not database:
        raise SystemExit(f"环境 {env} 没有登记 db，拒绝猜库名")
    return str(database)


def sut_conn(env: str = DEFAULT_ENV) -> pymysql.connections.Connection:
    """A 库连接：账号/地址取 runtime 配置，**库名按 env 解析**（env_a/env_b/env_variant）。"""
    db = runtime()["db"]
    return pymysql.connect(host=db["host"], port=int(db["port"]), user=db["user"],
                           password=db["password"], database=env_database(env), charset="utf8mb4",
                           autocommit=True, cursorclass=pymysql.cursors.DictCursor)


def platform_conn() -> pymysql.connections.Connection:
    """平台库只用来「按 task_id 反查 MARK」，不改一行。"""
    cfg = json.loads((LOCAL / "config.json").read_text(encoding="utf-8"))
    url = urlsplit(cfg["database_url"].replace("mysql+pymysql://", "http://"))
    user, pwd = url.netloc.split("@")[0].split(":", 1)
    host, port = url.netloc.split("@")[1].split(":")
    return pymysql.connect(host=host, port=int(port), user=user, password=pwd,
                           database=url.path.lstrip("/").split("?")[0], charset="utf8mb4",
                           autocommit=True, cursorclass=pymysql.cursors.DictCursor)


def upload_dir(env: str = DEFAULT_ENV) -> Path:
    """A 的上传根目录：跟着环境走（三个环境各有自己的 uploads 目录）。

    写死 env_a 的目录等于「在 env_b 上删了库行、却没删文件」——库里没有孤儿行、
    磁盘上留一堆孤儿文件，P11 的文件与行一致性就再也对不上。
    """
    entry = env_entry(env) or {}
    return Path(entry.get("upload_dir") or rf"D:\RuoYi-Vue\uploads_{env}")


# ---------------------------------------------------------------- MARK
def mark_of_task(task_id: int) -> str | None:
    conn = platform_conn()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT snapshot FROM task_case WHERE task_id=%s ORDER BY case_no", (task_id,))
            row = cur.fetchone()
    finally:
        conn.close()
    if not row:
        return None
    raw = row["snapshot"]
    text = raw if isinstance(raw, str) else json.dumps(raw, ensure_ascii=False)
    start = text.find(MARK_PREFIX)
    if start < 0:
        return None
    tail = text[start + len(MARK_PREFIX):]
    digits = ""
    for char in tail:
        if char.isdigit():
            digits += char
        else:
            break
    return MARK_PREFIX + digits if digits else None


# ---------------------------------------------------------------- 采集
def _rows(conn, sql: str, args=()) -> list[dict]:
    with conn.cursor() as cur:
        cur.execute(sql, args)
        return list(cur.fetchall())


def collect(conn, mark: str) -> dict:
    """按 MARK 把要清理的行全部找出来（只读）。"""
    devices = _rows(conn, "select device_id, asset_code from asset_device "
                          "where locate(%s, asset_code) = 1 order by device_id", (mark,))
    device_ids = [int(row["device_id"]) for row in devices]
    purchases = _rows(conn, "select purchase_id, purchase_code, title, total_amount, status "
                            "from asset_purchase where locate(%s, title) > 0 order by purchase_id", (mark,))
    purchase_ids = [int(row["purchase_id"]) for row in purchases]

    documents = []
    if device_ids:
        holders = ",".join(["%s"] * len(device_ids))
        documents = _rows(conn, f"select document_id, device_id, document_type, document_name, "
                                f"storage_path, description from asset_device_document "
                                f"where device_id in ({holders})", device_ids)
    documents += _rows(conn, "select document_id, device_id, document_type, document_name, storage_path, description "
                             "from asset_device_document where locate(%s, document_name) > 0 "
                             "or locate(%s, ifnull(description, '')) > 0", (mark, mark))
    seen_docs, unique_docs = set(), []
    for row in documents:
        if int(row["document_id"]) in seen_docs:
            continue
        seen_docs.add(int(row["document_id"]))
        unique_docs.append(row)

    members = _rows(conn, "select member_id, lab_id, user_id, status, remark from asset_lab_member "
                          "where locate(%s, ifnull(remark, '')) > 0 order by member_id", (mark,))

    instances, tasks, events, versions, lines, reservations = [], [], [], [], [], []
    if purchase_ids:
        holders = ",".join(["%s"] * len(purchase_ids))
        instances = _rows(conn, f"select instance_id from asset_approval_instance "
                                f"where business_type = 'PURCHASE' and business_id in ({holders})", purchase_ids)
        instance_ids = [int(row["instance_id"]) for row in instances]
        if instance_ids:
            iholders = ",".join(["%s"] * len(instance_ids))
            tasks = _rows(conn, f"select task_id from asset_approval_task where instance_id in ({iholders})",
                          instance_ids)
            events = _rows(conn, f"select event_id from asset_approval_event where instance_id in ({iholders})",
                           instance_ids)
        versions = _rows(conn, f"select version_id from asset_purchase_version where purchase_id in ({holders})",
                         purchase_ids)
        version_ids = [int(row["version_id"]) for row in versions]
        if version_ids:
            vholders = ",".join(["%s"] * len(version_ids))
            lines = _rows(conn, f"select line_id from asset_purchase_line where version_id in ({vholders})",
                          version_ids)
        reservations = _rows(conn, f"select reservation_id, project_id, amount, committed_amount, status "
                                   f"from asset_fund_reservation where purchase_id in ({holders})", purchase_ids)
    # 兜底：按版本 id 反查预占（历史行的 purchase_id 可能为空）
    if versions and not reservations:
        version_ids = [int(row["version_id"]) for row in versions]
        vholders = ",".join(["%s"] * len(version_ids))
        reservations = _rows(conn, f"select reservation_id, project_id, amount, committed_amount, status "
                                   f"from asset_fund_reservation where version_id in ({vholders})", version_ids)

    files = []
    for row in unique_docs:
        rel = (row.get("storage_path") or "").strip()
        if rel:
            files.append(rel)
    receipts = _rows(conn, "select receipt_id, action, idempotency_key from asset_command_receipt "
                           "where locate(%s, ifnull(idempotency_key, '')) > 0 "
                           "or locate(%s, ifnull(result_ref, '')) > 0", (mark, mark))
    return {
        "devices": devices,
        "documents": unique_docs,
        "docFiles": sorted(set(files)),
        "members": members,
        "purchases": purchases,
        "instances": instances,
        "tasks": tasks,
        "events": events,
        "versions": versions,
        "lines": lines,
        "reservations": reservations,
        "receipts": receipts,
    }


def plan_counts(plan: dict) -> dict:
    return {
        "devices": len(plan["devices"]),
        "documents": len(plan["documents"]),
        "docFiles": len(plan["docFiles"]),
        "members": len(plan["members"]),
        "purchases": len(plan["purchases"]),
        "approvalInstances": len(plan["instances"]),
        "approvalTasks": len(plan["tasks"]),
        "approvalEvents": len(plan["events"]),
        "purchaseVersions": len(plan["versions"]),
        "purchaseLines": len(plan["lines"]),
        "fundReservations": len(plan["reservations"]),
        "commandReceipts": len(plan["receipts"]),
    }


def remaining(conn, mark: str) -> dict:
    plan = collect(conn, mark)
    return plan_counts(plan)


# ---------------------------------------------------------------- 执行
def delete_files(rels: list[str], apply: bool, env: str = DEFAULT_ENV) -> dict:
    root_dir = upload_dir(env)
    roots = [root_dir / "secure", root_dir]
    removed, missing = [], []
    for rel in rels:
        hit = None
        for root in roots:
            candidate = (root / rel)
            try:
                resolved = candidate.resolve()
            except OSError:
                continue
            if root.resolve() not in resolved.parents:
                continue
            if resolved.is_file():
                hit = resolved
                break
        if hit is None:
            missing.append(rel)
            continue
        if apply:
            try:
                hit.unlink()
                removed.append(rel)
            except OSError as error:
                missing.append(f"{rel}（删除失败：{error}）")
        else:
            removed.append(rel)
    return {"wouldDelete" if not apply else "deleted": removed, "notFound": missing}


def apply_plan(conn, plan: dict) -> dict:
    """按外键安全的顺序删；经费额度先回减再删预占行，避免「单据没了额度还占着」。"""
    counts: dict[str, int] = {}

    def run(key: str, sql: str, ids: list[int]) -> None:
        if not ids:
            counts[key] = 0
            return
        holders = ",".join(["%s"] * len(ids))
        with conn.cursor() as cur:
            cur.execute(sql.format(holders=holders), ids)
            counts[key] = cur.rowcount

    # 1) 经费额度回减（按预占行的状态区分 reserved / committed）
    for row in plan["reservations"]:
        status = str(row.get("status") or "").upper()
        project_id = row.get("project_id")
        if not project_id:
            continue
        if status == "RESERVED":
            amount = row.get("amount") or 0
            with conn.cursor() as cur:
                cur.execute("update asset_fund_project set reserved_amount = greatest(reserved_amount - %s, 0) "
                            "where project_id = %s", (amount, project_id))
        elif status == "COMMITTED":
            amount = row.get("committed_amount")
            if amount is None:
                amount = row.get("amount") or 0
            with conn.cursor() as cur:
                cur.execute("update asset_fund_project set committed_amount = greatest(committed_amount - %s, 0) "
                            "where project_id = %s", (amount, project_id))

    # 2) 审批链（事件 → 任务 → 实例）
    run("approvalEvents", "delete from asset_approval_event where event_id in ({holders})",
        [int(r["event_id"]) for r in plan["events"]])
    run("approvalTasks", "delete from asset_approval_task where task_id in ({holders})",
        [int(r["task_id"]) for r in plan["tasks"]])
    run("approvalInstances", "delete from asset_approval_instance where instance_id in ({holders})",
        [int(r["instance_id"]) for r in plan["instances"]])
    # 3) 经费预占
    run("fundReservations", "delete from asset_fund_reservation where reservation_id in ({holders})",
        [int(r["reservation_id"]) for r in plan["reservations"]])
    # 4) 购置明细 → 版本 → 申请
    run("purchaseLines", "delete from asset_purchase_line where line_id in ({holders})",
        [int(r["line_id"]) for r in plan["lines"]])
    run("purchaseVersions", "delete from asset_purchase_version where version_id in ({holders})",
        [int(r["version_id"]) for r in plan["versions"]])
    run("purchases", "delete from asset_purchase where purchase_id in ({holders})",
        [int(r["purchase_id"]) for r in plan["purchases"]])
    # 5) 命令回执（幂等缓存，不含业务数据；留着会让下次同键重放拿到过期结果）
    run("commandReceipts", "delete from asset_command_receipt where receipt_id in ({holders})",
        [int(r["receipt_id"]) for r in plan["receipts"]])
    # 6) 档案 → 成员 → 设备
    run("documents", "delete from asset_device_document where document_id in ({holders})",
        [int(r["document_id"]) for r in plan["documents"]])
    run("members", "delete from asset_lab_member where member_id in ({holders})",
        [int(r["member_id"]) for r in plan["members"]])
    run("devices", "delete from asset_device where device_id in ({holders})",
        [int(r["device_id"]) for r in plan["devices"]])
    return counts


# ---------------------------------------------------------------- 主流程
def run(mark: str, apply: bool, env: str = DEFAULT_ENV) -> dict:
    conn = sut_conn(env)
    try:
        plan = collect(conn, mark)
        before = plan_counts(plan)
        files = delete_files(plan["docFiles"], apply, env)
        counts = apply_plan(conn, plan) if apply else {}
        after = remaining(conn, mark) if apply else before
    finally:
        conn.close()

    remaining_total = sum(int(value) for value in after.values())
    return {
        "kind": "clean-worker-p11",
        "mark": mark,
        "dryRun": not apply,
        "env": env,
        "database": env_database(env),
        "uploadDir": str(upload_dir(env)),
        "counts": before,
        "deleted": counts if apply else None,
        "files": files,
        "remaining": after,
        "remaining_total": remaining_total,
        "note": ("Worker 释放环境会整库恢复：真跑过的任务在 release 之后这里多半全是 0，"
                 "不代表没建过数据；要看建过什么请读任务证据里的终局 DB 断言。"),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="P11 Worker 夹具清理（默认 dry-run）")
    parser.add_argument("--mark", default=None, help="AI_AUTO_TEST_AREDESIGN_P11W_<6 位>")
    parser.add_argument("--task-id", type=int, default=None, help="按平台任务 ID 反查 MARK")
    parser.add_argument("--env", default=DEFAULT_ENV,
                        help="目标环境 env_a|env_b|env_variant（默认 env_a；库名/上传目录取 .local/env.json）")
    parser.add_argument("--apply", action="store_true", help="真的删除（默认只打印计划）")
    parser.add_argument("--json-out", default=None, help="把结果 JSON 写到这里")
    args = parser.parse_args()

    mark = args.mark or (mark_of_task(args.task_id) if args.task_id else None)
    if not mark:
        raise SystemExit("需要 --mark 或能反查出 MARK 的 --task-id")
    if not mark.startswith(MARK_PREFIX):
        raise SystemExit(f"MARK 前缀不是 {MARK_PREFIX}：{mark}（拒绝按未知前缀删数据）")

    print(f"[env={args.env}] 目标库 {env_database(args.env)} 上传目录 {upload_dir(args.env)}", flush=True)
    payload = run(mark, args.apply, args.env)
    text = json.dumps(payload, ensure_ascii=False, indent=2, default=str)
    print(text)
    if args.json_out:
        target = Path(args.json_out)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
        print(f"[json] {target}")
    if payload["remaining_total"] and not args.apply:
        print(f"[dry-run] 计划删除 {payload['counts']}；真删请加 --apply")
    if payload["remaining_total"] and args.apply:
        raise SystemExit(f"清理后仍有残留：{payload['remaining']}")


if __name__ == "__main__":
    sys.exit(main())
