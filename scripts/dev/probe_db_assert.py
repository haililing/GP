#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""B1 探针：库断言与数据准备（PICK_DATA / ASSERT_DB / 不变量）。

验证四件事，缺一件就失败：
  1. 平台能按业务条件从被测库挑一行数据写入变量（PICK_DATA）
  2. 变量能进 SQL 占位符（参数化，不是拼接）
  3. 平台能断言库里的终态（ASSERT_DB）
  4. 项目级不变量能一次跑完（ASSERT_DB invariants=true）

只读：全部是 SELECT，不写业务库。
需要在项目 Profile 里配好 datasource（见 .local/audit/configure_datasource.py）。

用法：
    .venv\\Scripts\\python.exe -B scripts\\dev\\probe_db_assert.py
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parents[2]
BASE = "http://127.0.0.1:5100/api/v1"
PROJECT_ID = 17
CASE_NAME = "B1_PROBE_库断言与数据准备"

PICK_SQL = (
    "select device_id, asset_code from asset_device "
    "where device_status='IN_USE' and del_flag='0' order by device_id desc limit 1"
)
CHECK_SQL = "select device_status from asset_device where device_id = :ID"

STEPS = [
    {"step_no": 1, "keyword_code": "LOGIN", "params": {"role": "student"}},
    {
        "step_no": 2,
        "keyword_code": "PICK_DATA",
        "params": {"sql": PICK_SQL, "into": ["DEVICE_ID=device_id", "DEVICE_CODE=asset_code"]},
    },
    {
        "step_no": 3,
        "keyword_code": "ASSERT_DB",
        "params": {
            "sql": CHECK_SQL,
            "params": ["ID=DEVICE_ID"],
            "expect": ["device_status=IN_USE"],
            "within_ms": 3000,
        },
    },
    {"step_no": 4, "keyword_code": "ASSERT_DB", "params": {"invariants": True}},
]


def platform_credentials():
    data = json.loads((ROOT / ".local" / "credentials.json").read_text(encoding="utf-8"))
    return data["admin"]["username"], data["admin"]["password"]


def api(session, method, path, **kwargs):
    response = session.request(method, BASE + path, timeout=30, **kwargs)
    if response.status_code >= 400:
        raise SystemExit(f"{method} {path} -> {response.status_code} {response.text[:300]}")
    payload = response.json() if response.content else {}
    return payload.get("data", payload)


def main():
    session = requests.Session()
    username, password = platform_credentials()
    data = api(session, "POST", "/auth/login", json={"username": username, "password": password})
    session.headers["Authorization"] = f"Bearer {data['access_token']}"
    print(f"平台登录：{data['user']['username']}")

    listing = api(session, "GET", f"/test-cases?project_id={PROJECT_ID}&page_size=100")
    case_id = next((item["id"] for item in listing.get("items", []) if item["name"] == CASE_NAME), None)
    if case_id is None:
        created = api(
            session,
            "POST",
            "/test-cases",
            json={
                "project_id": PROJECT_ID,
                "name": CASE_NAME,
                "description": "B1 能力探针：数据准备 + 库断言 + 项目不变量",
                "enabled": True,
            },
        )
        case_id = created["id"]
    print(f"探针用例 #{case_id}：{CASE_NAME}")
    api(session, "PUT", f"/test-cases/{case_id}/steps", json={"steps": STEPS})

    task = api(
        session,
        "POST",
        "/tasks",
        json={"project_id": PROJECT_ID, "case_ids": [case_id], "repeat": 1},
        headers={"Idempotency-Key": f"b1-db-probe-{int(time.time())}"},
    )
    api(session, "POST", f"/tasks/{task['id']}/submit", json={})
    print(f"任务 #{task['id']} 已提交，等待 Worker…")

    deadline = time.monotonic() + 240
    while time.monotonic() < deadline:
        detail = api(session, "GET", f"/tasks/{task['id']}")
        if detail.get("status") in {"COMPLETED", "FAILED", "CANCELLED", "ERROR", "INTERRUPTED"}:
            break
        time.sleep(3)
    print(f"结论状态：{detail.get('status')}  {detail.get('error_code') or ''}")

    payload = api(session, "GET", f"/tasks/{task['id']}/results")
    ok = bool(payload.get("cases"))
    for case in payload.get("cases", []):
        print(f"\n用例：{case.get('case_name')} → {case.get('status')}")
        for step in case.get("steps") or []:
            mark = {"PASS": "✅", "FAIL": "❌", "SKIP": "⏭"}.get(step.get("status"), "·")
            print(f"  {mark} {step.get('step_no')}. {step.get('keyword_code'):16} {step.get('message') or ''}")
            evidence = step.get("evidence") or {}
            if step.get("status") != "PASS":
                ok = False
                if evidence:
                    print("     证据:", json.dumps(evidence, ensure_ascii=False)[:500])
            elif step.get("keyword_code") in {"PICK_DATA", "ASSERT_DB"}:
                print("     证据:", json.dumps(evidence.get("pick") or evidence.get("db") or evidence.get("invariants"), ensure_ascii=False)[:300])
        if case.get("status") != "PASS":
            ok = False

    print("\n结果：" + ("通过——平台已具备数据准备与库断言" if ok else "未通过，见上面的步骤明细"))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
