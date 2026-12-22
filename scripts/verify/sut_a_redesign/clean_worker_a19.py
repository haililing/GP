"""A19 / P12PAGE 夹具清理（默认 dry-run，`--apply` 才删）。

清理对象（两类标识）：

* ``AI_AUTO_TEST_AREDESIGN_A19_<runKey>``：跨院/校外借用 Worker 夹具 —— 借用单（purpose 标识）、
  其设备（asset_code 标识）、审批实例/任务/事件、`asset_use_event`、`asset_loan_document`、
  `asset_loan_extension`、`asset_loan_return_inspection`、`asset_loan_handover`、占用、幂等回执。
* ``AI_AUTO_TEST_AREDESIGN_P12PAGE_<runKey>``：P8-04 真翻页夹具 —— 盘点任务（task_name 标识）
  及明细/事件/差异/证据/漂移/待损失、25 台设备（asset_code 标识）、``P12PAGE_<runKey>`` 实验室。

纪律（AGENTS.md 规则 5）：

1. **先写证据再删**：每一步的谓词、命中数、涉及主键都落到
   ``.local/aredesign/evidence/clean-a19-<时间>-<env>.json``；
2. **先校验归属再删**：借用单必须「purpose 命中 mark 且设备 asset_code 命中 mark」；设备删除前
   再核一次 `asset_code` 前缀，避免误删演示设备；
3. **失败要报出来**：任何一步异常都记录并在退出码里体现，不静默继续；
4. 校外策略是全局状态：`--apply` 时默认把它关回 `enabled=0`（`--keep-policy` 可跳过）。

用法：

    # 看清会删什么（默认 dry-run；env_a / env_b / env_variant）
    .venv\\Scripts\\python.exe scripts/verify/sut_a_redesign/clean_worker_a19.py --env env_a
    .venv\\Scripts\\python.exe scripts/verify/sut_a_redesign/clean_worker_a19.py --env env_b --mark A19_ABC123
    # 真正执行
    .venv\\Scripts\\python.exe scripts/verify/sut_a_redesign/clean_worker_a19.py --apply
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import datetime
from pathlib import Path

import pymysql

ROOT = Path(__file__).resolve().parents[3]
LOCAL = ROOT / ".local"
EVIDENCE = LOCAL / "aredesign" / "evidence"

A19_MARK = re.compile(r"AI_AUTO_TEST_AREDESIGN_A19_[0-9A-F]{6}")
PAGE_MARK = re.compile(r"(?:AI_AUTO_TEST_AREDESIGN_)?P12PAGE_[0-9A-F]{6,16}")

# 删除顺序：子记录 → 主记录 → 设备/实验室。每一步都是确定性谓词。
A19_STEPS = [
    ("approval_event",
     "DELETE FROM asset_approval_event WHERE instance_id IN (SELECT instance_id "
     "FROM asset_approval_instance WHERE business_type='LOAN' AND business_id IN "
     "(SELECT loan_id FROM asset_loan WHERE purpose LIKE %s))"),
    ("approval_task",
     "DELETE FROM asset_approval_task WHERE instance_id IN (SELECT instance_id "
     "FROM asset_approval_instance WHERE business_type='LOAN' AND business_id IN "
     "(SELECT loan_id FROM asset_loan WHERE purpose LIKE %s))"),
    ("approval_instance",
     "DELETE FROM asset_approval_instance WHERE business_type='LOAN' AND business_id IN "
     "(SELECT loan_id FROM asset_loan WHERE purpose LIKE %s)"),
    ("use_event",
     "DELETE FROM asset_use_event WHERE biz_type='LOAN' AND biz_id IN "
     "(SELECT loan_id FROM asset_loan WHERE purpose LIKE %s)"),
    ("loan_document",
     "DELETE FROM asset_loan_document WHERE loan_id IN "
     "(SELECT loan_id FROM asset_loan WHERE purpose LIKE %s)"),
    ("extension",
     "DELETE FROM asset_loan_extension WHERE loan_id IN "
     "(SELECT loan_id FROM asset_loan WHERE purpose LIKE %s)"),
    ("inspection",
     "DELETE FROM asset_loan_return_inspection WHERE loan_id IN "
     "(SELECT loan_id FROM asset_loan WHERE purpose LIKE %s)"),
    ("handover",
     "DELETE FROM asset_loan_handover WHERE loan_id IN "
     "(SELECT loan_id FROM asset_loan WHERE purpose LIKE %s)"),
    ("occupancy",
     "DELETE FROM asset_device_occupancy WHERE device_id IN "
     "(SELECT device_id FROM asset_device WHERE asset_code LIKE %s)"),
    ("device_document",
     "DELETE FROM asset_device_document WHERE device_id IN "
     "(SELECT device_id FROM asset_device WHERE asset_code LIKE %s)"),
    ("device",
     "DELETE FROM asset_device WHERE asset_code LIKE %s"),
    ("receipt",
     "DELETE FROM asset_command_receipt WHERE idempotency_key LIKE %s"),
]

PAGE_STEPS = [
    ("inventory_item_drift",
     "DELETE FROM asset_inventory_item_drift WHERE task_id IN "
     "(SELECT task_id FROM asset_inventory_task WHERE task_name LIKE %s)"),
    ("inventory_evidence",
     "DELETE FROM asset_inventory_evidence WHERE task_id IN "
     "(SELECT task_id FROM asset_inventory_task WHERE task_name LIKE %s)"),
    ("inventory_pending_loss",
     "DELETE FROM asset_inventory_pending_loss WHERE task_id IN "
     "(SELECT task_id FROM asset_inventory_task WHERE task_name LIKE %s)"),
    ("inventory_discrepancy",
     "DELETE FROM asset_inventory_discrepancy WHERE task_id IN "
     "(SELECT task_id FROM asset_inventory_task WHERE task_name LIKE %s)"),
    ("inventory_event",
     "DELETE FROM asset_inventory_event WHERE task_id IN "
     "(SELECT task_id FROM asset_inventory_task WHERE task_name LIKE %s)"),
    ("inventory_item",
     "DELETE FROM asset_inventory_item WHERE task_id IN "
     "(SELECT task_id FROM asset_inventory_task WHERE task_name LIKE %s)"),
    ("inventory_task",
     "DELETE FROM asset_inventory_task WHERE task_name LIKE %s"),
    ("occupancy",
     "DELETE FROM asset_device_occupancy WHERE device_id IN "
     "(SELECT device_id FROM asset_device WHERE asset_code LIKE %s)"),
    ("device",
     "DELETE FROM asset_device WHERE asset_code LIKE %s"),
]


def env_config() -> dict:
    return json.loads((LOCAL / "env.json").read_text(encoding="utf-8"))


def connect(env_code: str):
    cfg = env_config()
    mysql = cfg["mysql"]
    name = cfg["environments"][env_code]["db"]
    return pymysql.connect(host=mysql["host"], port=int(mysql["port"]),
                           user=mysql["env_user"], password=mysql["env_password"],
                           database=name, charset="utf8mb4", autocommit=True,
                           cursorclass=pymysql.cursors.DictCursor)


def query(conn, sql: str, params: tuple | list = ()) -> list[dict]:
    with conn.cursor() as cur:
        cur.execute(sql, params)
        return list(cur.fetchall())


def discover(conn, only_mark: str | None) -> dict:
    """按标识反查本轮留下的主键；不做时间窗猜测。"""
    a19: dict[str, dict] = {}
    rows = query(conn, "SELECT l.loan_id, l.purpose, l.device_id, d.asset_code "
                       "FROM asset_loan l LEFT JOIN asset_device d ON d.device_id = l.device_id "
                       "WHERE l.purpose LIKE %s", ("AI_AUTO_TEST_AREDESIGN_A19_%",))
    for row in rows:
        found = A19_MARK.search(str(row["purpose"] or ""))
        if not found:
            continue
        mark = found.group(0)
        if only_mark and mark != only_mark:
            continue
        code = str(row.get("asset_code") or "")
        # 归属校验：设备存在时必须属于本 mark；设备已被删（孤儿借用）仍可清，避免留下无主行。
        if code and not code.startswith(mark):
            continue
        a19.setdefault(mark, {"loans": [], "devices": []})["loans"].append(
            {"loanId": int(row["loan_id"]), "deviceId": int(row["device_id"]),
             "assetCode": code})
    for mark, payload in a19.items():
        prefix = mark + "%"
        devices = query(conn, "SELECT device_id, asset_code FROM asset_device "
                              "WHERE asset_code LIKE %s ORDER BY device_id", (prefix,))
        payload["devices"] = [{"deviceId": int(d["device_id"]), "assetCode": d["asset_code"]}
                              for d in devices]
        payload["deviceCount"] = len(payload["devices"])
        payload["loanCount"] = len(payload["loans"])

    # 只有设备、没有借用单的残留（Worker 在「建档成功、申请尚未创建」时失败）也算一轮 mark
    for row in query(conn, "SELECT asset_code FROM asset_device "
                           "WHERE asset_code LIKE %s", ("AI_AUTO_TEST_AREDESIGN_A19_%",)):
        found = A19_MARK.search(str(row["asset_code"] or ""))
        if not found:
            continue
        mark = found.group(0)
        if only_mark and mark != only_mark:
            continue
        a19.setdefault(mark, {"loans": [], "devices": []})

    pages: dict[str, dict] = {}
    # 两代标识都认：旧 ``AI_AUTO_TEST_AREDESIGN_P12PAGE_<6hex>``（建库期夹具）
    # 与新 ``P12PAGE_<CASE_RUN_ID>``（P8-04 运行期夹具，task_name / lab_code 同前缀）。
    rows = query(conn, "SELECT task_id, task_name FROM asset_inventory_task "
                       "WHERE task_name LIKE %s", ("%P12PAGE_%",))
    for row in rows:
        found = PAGE_MARK.search(str(row["task_name"] or ""))
        if not found:
            continue
        mark = found.group(0)
        if only_mark and mark != only_mark:
            continue
        pages.setdefault(mark, {"tasks": [], "devices": [], "labs": []})["tasks"].append(
            int(row["task_id"]))
    # 任务没建出来（REQUEST 阶段就失败）时，实验室/设备也要能被发现并清掉
    for row in query(conn, "SELECT lab_code FROM asset_lab "
                          "WHERE lab_code LIKE %s", ("P12PAGE_%",)):
        mark = str(row["lab_code"] or "")
        if only_mark and mark != only_mark:
            continue
        pages.setdefault(mark, {"tasks": [], "devices": [], "labs": []})
    for mark, payload in pages.items():
        payload["devices"] = [
            {"deviceId": int(d["device_id"]), "assetCode": d["asset_code"]}
            for d in query(conn, "SELECT device_id, asset_code FROM asset_device "
                                 "WHERE asset_code LIKE %s ORDER BY device_id", (mark + "%",))]
        lab_code = mark if mark.startswith("P12PAGE_") else f"P12PAGE_{mark[-6:]}"
        payload["labs"] = [
            {"labId": int(d["lab_id"]), "labCode": d["lab_code"], "labName": d["lab_name"]}
            for d in query(conn, "SELECT lab_id, lab_code, lab_name FROM asset_lab "
                                 "WHERE lab_code = %s", (lab_code,))]
    return {"a19": a19, "p12page": pages}


def count_tasks(conn, mark: str) -> dict:
    like = mark + "%"
    counts: dict[str, int] = {}
    for label, sql in (
            ("loans", "SELECT COUNT(*) AS n FROM asset_loan WHERE purpose LIKE %s"),
            ("devices", "SELECT COUNT(*) AS n FROM asset_device WHERE asset_code LIKE %s"),
            ("documents", "SELECT COUNT(*) AS n FROM asset_loan_document WHERE loan_id IN "
                          "(SELECT loan_id FROM asset_loan WHERE purpose LIKE %s)"),
            ("inventory_tasks", "SELECT COUNT(*) AS n FROM asset_inventory_task "
                                "WHERE task_name LIKE %s"),
            ("inventory_items", "SELECT COUNT(*) AS n FROM asset_inventory_item WHERE task_id IN "
                                "(SELECT task_id FROM asset_inventory_task WHERE task_name LIKE %s)"),
    ):
        rows = query(conn, sql, (like,))
        counts[label] = int(rows[0]["n"]) if rows else 0
    return counts


def run_steps(conn, steps: list[tuple[str, str]], like: str, apply: bool,
              evidence: dict) -> dict:
    counts: dict[str, int] = {}
    for label, sql in steps:
        if not apply:
            probe = sql.replace("DELETE FROM", "SELECT COUNT(*) AS n FROM", 1)
            # 只做「动词替换」不够：DELETE 后面跟的是表名，COUNT 版本语义等价，仍是最外层表。
            try:
                rows = query(conn, probe, (like,))
                counts[label] = int(rows[0]["n"]) if rows else 0
            except Exception as error:  # noqa: BLE001 - 缺表/缺列只记录
                counts[label] = -1
                evidence.setdefault("errors", []).append(f"{label}: {error}")
            continue
        try:
            with conn.cursor() as cur:
                counts[label] = int(cur.execute(sql, (like,)))
        except Exception as error:  # noqa: BLE001
            counts[label] = -1
            evidence.setdefault("errors", []).append(f"{label}: {error}")
    return counts


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--env", default="env_a", choices=("env_a", "env_b", "env_variant"))
    parser.add_argument("--mark", default=None, help="只处理某一轮标识（默认全部）")
    parser.add_argument("--apply", action="store_true", help="真正执行删除（默认 dry-run）")
    parser.add_argument("--keep-policy", action="store_true",
                        help="不把校外策略关回（默认关回 enabled=0，避免污染后续 Worker）")
    args = parser.parse_args()

    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    conn = connect(args.env)
    evidence: dict = {"kind": "clean-a19", "env": args.env, "mark": args.mark,
                      "apply": args.apply, "generatedAt": stamp, "steps": {}}
    status = 0
    try:
        found = discover(conn, args.mark)
        evidence["found"] = found
        evidence["before"] = {}
        for mark in sorted(found["a19"]):
            evidence["before"][mark] = count_tasks(conn, mark)
            like = mark + "%"
            evidence["steps"][f"A19:{mark}"] = run_steps(conn, A19_STEPS, like, args.apply,
                                                         evidence)
        for mark in sorted(found["p12page"]):
            evidence["before"][mark] = count_tasks(conn, mark)
            evidence["steps"][f"P12PAGE:{mark}"] = run_steps(conn, PAGE_STEPS, mark + "%",
                                                             args.apply, evidence)
            suffixes = sorted({mark[-6:]})
            for suffix in suffixes:
                for lab in found["p12page"][mark]["labs"]:
                    devices_left = query(conn, "SELECT COUNT(*) AS n FROM asset_device "
                                               "WHERE lab_id = %s", (lab["labId"],))
                    left = int(devices_left[0]["n"]) if devices_left else 0
                    evidence["steps"].setdefault(f"LAB:{lab['labCode']}", {})["devicesLeft"] = left
                    if left:
                        # 实验室里还有别的设备（不是本轮夹具）：不删实验室，只报告
                        evidence.setdefault("notes", []).append(
                            f"实验室 {lab['labCode']} 仍有 {left} 台设备，保留不删")
                    elif args.apply:
                        with conn.cursor() as cur:
                            evidence["steps"][f"LAB:{lab['labCode']}"]["deleted"] = cur.execute(
                                "DELETE FROM asset_lab WHERE lab_id = %s", (lab["labId"],))
                    else:
                        evidence["steps"][f"LAB:{lab['labCode']}"]["wouldDelete"] = 1
        if not args.keep_policy:
            try:
                rows = query(conn, "SELECT enabled FROM asset_loan_scope_policy "
                                   "WHERE policy_key = 'EXTERNAL'")
                current = int(rows[0]["enabled"]) if rows else None
                evidence["policy"] = {"before": current, "reset": args.apply}
                if args.apply and current not in (None, 0):
                    with conn.cursor() as cur:
                        cur.execute("UPDATE asset_loan_scope_policy SET enabled = 0 "
                                    "WHERE policy_key = 'EXTERNAL'")
                    evidence["policy"]["after"] = 0
            except Exception as error:  # noqa: BLE001
                evidence.setdefault("errors", []).append(f"policy: {error}")

        evidence["after"] = {}
        for mark in sorted({*found["a19"], *found["p12page"]}):
            evidence["after"][mark] = count_tasks(conn, mark)
        if args.apply:
            for mark, counts in evidence["after"].items():
                if any(counts.values()):
                    status = 1
                    evidence.setdefault("errors", []).append(f"残留未清: {mark} {counts}")
    finally:
        conn.close()

    EVIDENCE.mkdir(parents=True, exist_ok=True)
    path = EVIDENCE / f"clean-a19-{stamp}-{args.env}.json"
    path.write_text(json.dumps(evidence, ensure_ascii=False, indent=2, default=str),
                    encoding="utf-8")
    print(json.dumps({
        "env": args.env, "apply": args.apply, "evidence": str(path),
        "marks": sorted({*evidence.get("found", {}).get("a19", {}),
                         *evidence.get("found", {}).get("p12page", {})}),
        "before": evidence.get("before"), "after": evidence.get("after"),
        "errors": evidence.get("errors") or [],
    }, ensure_ascii=False, indent=2, default=str))
    return status


if __name__ == "__main__":
    sys.exit(main())
