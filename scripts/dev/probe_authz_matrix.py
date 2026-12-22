#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""B3 探针：批量越权（接口清单 → 逐接口用例 → 差异表）。

流程：
  1. 从 `.local/audit/authz.csv` 读 A 的接口权限面（`scan_authz.py` 的产物）
  2. 导入平台作为项目资产
  3. 为指定角色生成"一个接口一条"的用例（不是一条用例塞 78 步）
  4. 提交任务，跑完
  5. 出差异表：OK / BYPASS / EXPIRED / OTHER

为什么一个接口一条用例：一条用例 78 步的话，挂在第 3 步后面 75 步全 SKIP，
得到的信息只有"第 N 个接口"。分开跑才有整份清单。

安全：路径占位符统一换成 999999，用不存在的 id——即使权限判断被绕过，
业务层也只返回"单据不存在"，不修改任何数据。

用法：
    .venv\\Scripts\\python.exe -B scripts\\dev\\probe_authz_matrix.py --limit 10
    .venv\\Scripts\\python\\python.exe -B scripts\\dev\\probe_authz_matrix.py --role student
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
import time
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parents[2]
BASE = "http://127.0.0.1:5100/api/v1"
AUTHZ_CSV = ROOT / ".local" / "audit" / "authz.csv"
PROJECT_ID = 17
WRITE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}


def platform_credentials():
    data = json.loads((ROOT / ".local" / "credentials.json").read_text(encoding="utf-8"))
    return data["admin"]["username"], data["admin"]["password"]


def api(session, method, path, **kwargs):
    response = session.request(method, BASE + path, timeout=60, **kwargs)
    if response.status_code == 401:
        # 跑 78 条用例超过 30 分钟是常事，平台 token 会过期；过期就重登一次再继续
        username, password = platform_credentials()
        data = session.post(
            BASE + "/auth/login", json={"username": username, "password": password}, timeout=30
        ).json()["data"]
        session.headers["Authorization"] = f"Bearer {data['access_token']}"
        response = session.request(method, BASE + path, timeout=60, **kwargs)
    if response.status_code >= 400:
        raise SystemExit(f"{method} {path} -> {response.status_code} {response.text[:300]}")
    payload = response.json() if response.content else {}
    return payload.get("data", payload)


def load_endpoints(limit: int | None):
    rows = []
    with AUTHZ_CSV.open(encoding="utf-8-sig") as handle:
        for item in csv.DictReader(handle):
            if item.get("module") != "A":
                continue
            verb = (item.get("verb") or "").upper()
            if not verb or verb not in WRITE_METHODS:
                continue
            rows.append(
                {
                    "method": verb,
                    "path": item.get("path") or "",
                    "perm": item.get("perm_code") or "",
                    "mutating": True,
                }
            )
    return rows[:limit] if limit else rows


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--role", default="student")
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument("--expect", type=int, default=403)
    parser.add_argument("--wait", type=int, default=600)
    args = parser.parse_args()

    if not AUTHZ_CSV.is_file():
        raise SystemExit(f"找不到接口清单：{AUTHZ_CSV}（先跑 scripts/audit/scan_authz.py）")
    endpoints = load_endpoints(args.limit)
    print(f"接口清单：{len(endpoints)} 个写接口（来源 {AUTHZ_CSV.name}）")

    session = requests.Session()
    username, password = platform_credentials()
    data = api(session, "POST", "/auth/login", json={"username": username, "password": password})
    session.headers["Authorization"] = f"Bearer {data['access_token']}"
    print(f"平台登录：{data['user']['username']}")

    imported = api(session, "POST", f"/projects/{PROJECT_ID}/authz/endpoints", json={"items": endpoints})
    print(f"导入：新建 {imported['created']}，更新 {imported['updated']}，停用 {imported['disabled']}")

    generated = api(
        session,
        "POST",
        f"/projects/{PROJECT_ID}/authz/generate",
        json={"role": args.role, "expect_code": args.expect, "only_mutating": True},
    )
    case_ids = generated["case_ids"]
    print(f"生成用例：新建 {generated['created']}，更新 {generated['updated']}，共 {len(case_ids)} 条")

    task = api(
        session,
        "POST",
        "/tasks",
        json={"project_id": PROJECT_ID, "case_ids": case_ids, "repeat": 1},
        headers={"Idempotency-Key": f"authz-{args.role}-{int(time.time())}"},
    )
    api(session, "POST", f"/tasks/{task['id']}/submit", json={})
    print(f"任务 #{task['id']} 已提交（{len(case_ids)} 条用例），等待 Worker…")

    deadline = time.monotonic() + args.wait
    detail = {}
    while time.monotonic() < deadline:
        detail = api(session, "GET", f"/tasks/{task['id']}")
        status = detail.get("status")
        if status in {"COMPLETED", "FAILED", "CANCELLED", "ERROR", "INTERRUPTED"}:
            break
        time.sleep(5)
    print(f"结论状态：{detail.get('status')}")

    report = api(session, "GET", f"/projects/{PROJECT_ID}/authz/report?task_id={task['id']}")
    summary = report["summary"]
    print(f"\n差异表（{report['total']} 条）：{json.dumps(summary, ensure_ascii=False)}")

    title = {
        "OK": "✅ 正确拒绝",
        "BYPASS": "❌ 越权：业务成功",
        "REACHED": "⚠️ 到达业务层（需人工判断）",
        "EXPIRED": "⚠️ 会话失效（结论不算，需重跑）",
        "UNKNOWN": "? 未取到结果",
    }
    for row in report["rows"]:
        if row["verdict"] in {"BYPASS", "REACHED", "UNKNOWN", "EXPIRED"}:
            print(
                f"  {title[row['verdict']]:28} {row['endpoint']:52} "
                f"期望 {row['expected']} 实际 http={row['http_status']} code={row['body_code']}"
            )
    if summary.get("OK"):
        print(f"\n  另有 {summary['OK']} 个接口按预期被拒绝（明细见报告接口）")
    return 0 if not summary.get("BYPASS") else 1


if __name__ == "__main__":
    sys.exit(main())
