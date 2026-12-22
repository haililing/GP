# -*- coding: utf-8 -*-
"""P12：退役指向旧结构的快照与旧 B 系列用例的过期引用。

背景：`ph3_b45` / `scenario_loan_pending` 是 2026-12 之前的场景快照，结构停在 A 改造前；
平台里仍有 25 条 B4/B5/B7/B8 旧用例把 `snapshot_code` 指向 `ph3_b45`。这些用例针对的是
已删除的旧接口（报废/调拨/预约直接完成等），在新规则下不可能通过。留着它们等于：
① 任何人提交这些用例都会租到「旧结构快照」（P12 已禁止恢复）；
② 快照清单里永远有两条「活动但不可用」的引用。

本脚本做的是**引用清理**，不是删除历史：
- 旧用例：`enabled=0`，`snapshot_code` 指回 `snapshot_v1`（基线），名字/步骤/历史结果一律不动；
- 旧快照行：`enabled=0`（平台快照清单不再展示），磁盘目录保留为冷归档；
- 先出报告（默认 dry-run），`--apply` 才写库；证据写 `.local/aredesign/evidence/`。

    .venv\\Scripts\\python.exe scripts/env/retire_legacy_snapshots.py
    .venv\\Scripts\\python.exe scripts/env/retire_legacy_snapshots.py --apply

不打印任何凭据。幂等：重复执行不会产生新的变更。
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PF_CONFIG = ROOT / ".local" / "config.json"
EVIDENCE = ROOT / ".local" / "aredesign" / "evidence"

KEEP = {"snapshot_v1", "variant_v1"}


def _dsn():
    cfg = json.loads(PF_CONFIG.read_text(encoding="utf-8"))
    m = re.match(r"mysql\+pymysql://([^:]+):([^@]+)@([^:]+):(\d+)/(\w+)", cfg["database_url"])
    if not m:
        raise SystemExit("平台 database_url 不可解析")
    user, password, host, port, db = m.groups()
    return {"host": host, "port": int(port), "user": user, "password": password, "database": db}


def collect():
    import pymysql

    conn = pymysql.connect(charset="utf8mb4", autocommit=True,
                           cursorclass=pymysql.cursors.DictCursor, **_dsn())
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT id, name, snapshot_code, enabled FROM test_case "
                "WHERE snapshot_code IS NOT NULL AND snapshot_code NOT IN (%s, %s) "
                "ORDER BY id", tuple(KEEP))
            cases = list(cur.fetchall())
            cur.execute("SELECT code, enabled FROM snapshot ORDER BY code")
            snapshots = list(cur.fetchall())
            cur.execute("SELECT code, snapshot_code FROM environment ORDER BY code")
            environments = list(cur.fetchall())
    finally:
        conn.close()
    stale = sorted({row["snapshot_code"] for row in cases
                    if row["snapshot_code"] not in KEEP})
    return {"cases": cases, "snapshots": snapshots,
            "environments": environments, "stale_codes": stale}


def apply(report):
    import pymysql

    changed = {"cases_disabled": [], "cases_repointed": [], "snapshots_disabled": []}
    conn = pymysql.connect(charset="utf8mb4", autocommit=True,
                           cursorclass=pymysql.cursors.DictCursor, **_dsn())
    try:
        with conn.cursor() as cur:
            for row in report["cases"]:
                cur.execute(
                    "UPDATE test_case SET enabled=0, snapshot_code='snapshot_v1' "
                    "WHERE id=%s AND (enabled=1 OR snapshot_code<>'snapshot_v1')", (row["id"],))
                if cur.rowcount:
                    changed["cases_disabled"].append(row["id"])
            for code in report["stale_codes"]:
                cur.execute(
                    "UPDATE snapshot SET enabled=0 WHERE code=%s AND enabled=1", (code,))
                if cur.rowcount:
                    changed["snapshots_disabled"].append(code)
            # 没有被用例引用、但结构同样过期的场景快照也要停用：快照清单里留着它，
            # 写用例的人就能选到一个「恢复前会被拒绝」的起点，这属于活动引用。
            for row in report["snapshots"]:
                if row["code"] in KEEP or not row["enabled"]:
                    continue
                cur.execute(
                    "UPDATE snapshot SET enabled=0 WHERE code=%s AND enabled=1", (row["code"],))
                if cur.rowcount:
                    changed["snapshots_disabled"].append(row["code"])
    finally:
        conn.close()
    return changed


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true", help="真正写库（默认只报告）")
    args = ap.parse_args()
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")

    report = collect()
    print("== 当前快照引用 ==")
    for env in report["environments"]:
        print(f"  env {env['code']}: {env['snapshot_code']}")
    print("  平台快照行：", [(s["code"], s["enabled"]) for s in report["snapshots"]])
    print(f"== 过期引用：{report['stale_codes']} ==")
    for row in report["cases"]:
        print(f"  case {row['id']:>3} enabled={row['enabled']} -> {row['snapshot_code']}  {row['name']}")

    payload = {
        "kind": "p12-retire-legacy-snapshots",
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "mode": "apply" if args.apply else "dry-run",
        "stale_codes": report["stale_codes"],
        "cases": report["cases"],
        "environments": report["environments"],
        "snapshots": report["snapshots"],
    }
    if args.apply:
        payload["changed"] = apply(report)
        print("== 已写库 ==", json.dumps(payload["changed"], ensure_ascii=False))
    EVIDENCE.mkdir(parents=True, exist_ok=True)
    target = EVIDENCE / f"p12-retire-snapshots-{datetime.now():%Y%m%d-%H%M%S}.json"
    target.write_text(json.dumps(payload, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    print(f"证据：{target}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
