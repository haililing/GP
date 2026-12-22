#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""N6 探针：数据准备挑不到样本时，记 SKIP 而不是 FAIL。

为什么值得单独验：原来 `PICK_DATA` 挑不到数据抛 FAIL。于是"这台机器上没有待审单据"
在报告里长得和"审批链路坏了"一模一样，每一次换环境都会长出一条假缺陷。

期望的完整链路：

```text
1. PICK_DATA  → SKIPPED  PICK_DATA_EMPTY
2. REQUEST    → SKIPPED  PREVIOUS_STEP_SKIPPED
用例          → SKIPPED  CASE_STEP_SKIPPED
任务          → INCOMPLETE（不是 FAIL，也不是 PASS）
```

用法：
    .venv\\Scripts\\python.exe -B scripts\\dev\\probe_skip.py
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
CASE_NAME = "N6_PROBE_空数据记跳过"
# 一行都挑不到：where 1 = 0 是确定的空集，不依赖环境里恰好有没有这类数据
EMPTY_SQL = "select asset_code from asset_device where 1 = 0"


def platform_credentials():
    data = json.loads((ROOT / ".local" / "credentials.json").read_text(encoding="utf-8"))
    return data["admin"]["username"], data["admin"]["password"]


def api(session, method, path, **kwargs):
    response = session.request(method, BASE + path, timeout=60, **kwargs)
    if response.status_code >= 400:
        raise SystemExit(f"{method} {path} -> {response.status_code} {response.text[:400]}")
    payload = response.json() if response.content else {}
    return payload.get("data", payload)


def main():
    session = requests.Session()
    username, password = platform_credentials()
    data = api(session, "POST", "/auth/login", json={"username": username, "password": password})
    session.headers["Authorization"] = f"Bearer {data['access_token']}"

    listing = api(session, "GET", f"/test-cases?project_id={PROJECT_ID}&page_size=100")
    case_id = next(
        (item["id"] for item in listing.get("items") or [] if item["name"] == CASE_NAME), None
    )
    if case_id is None:
        case_id = api(
            session,
            "POST",
            "/test-cases",
            json={
                "project_id": PROJECT_ID,
                "name": CASE_NAME,
                "description": "N6：挑不到数据记 SKIP，让'环境没数据'和'真出问题'分开",
                "enabled": True,
            },
        )["id"]
    api(
        session,
        "PUT",
        f"/test-cases/{case_id}/steps",
        json={
            "steps": [
                {
                    "step_no": 1,
                    "keyword_code": "PICK_DATA",
                    "params": {"sql": EMPTY_SQL, "into": ["DEVICE_CODE=asset_code"]},
                },
                {
                    "step_no": 2,
                    "keyword_code": "REQUEST",
                    "params": {
                        "method": "GET",
                        "url": "/dev-api/asset/device/list?pageNum=1&pageSize=1&assetCode=${DEVICE_CODE}",
                        "var": "DEVICE_LIST",
                    },
                },
            ]
        },
    )
    print(f"探针用例 #{case_id}：{CASE_NAME}")

    task = api(
        session,
        "POST",
        "/tasks",
        json={"project_id": PROJECT_ID, "case_ids": [case_id], "repeat": 1},
        headers={"Idempotency-Key": f"n6-{int(time.time())}"},
    )
    api(session, "POST", f"/tasks/{task['id']}/submit", json={})
    print(f"任务 #{task['id']} 已提交，等待 Worker…")

    deadline = time.monotonic() + 180
    detail = {}
    while time.monotonic() < deadline:
        detail = api(session, "GET", f"/tasks/{task['id']}")
        if detail.get("status") in {"COMPLETED", "FAILED", "CANCELLED", "ERROR", "INTERRUPTED"}:
            break
        time.sleep(3)

    payload = api(session, "GET", f"/tasks/{task['id']}/results")
    summary = payload.get("summary") or {}
    print(f"任务状态 {detail.get('status')} · 结论 {summary.get('conclusion')}")

    steps = []
    for case in payload.get("cases") or []:
        print(f"用例：{case.get('case_name')} → {case.get('status')} {case.get('error_code') or ''}")
        if case.get("message"):
            print(f"  {case['message']}")
        for step in case.get("steps") or []:
            steps.append(step)
            print(
                f"  {'·'} {step.get('step_no')}. {step.get('keyword_code'):14} "
                f"{step.get('status'):8} {step.get('error_code') or ''}  {step.get('message') or ''}"
            )

    by_no = {step.get("step_no"): step for step in steps}
    checks = {
        "第 1 步 SKIPPED": by_no.get(1, {}).get("status") == "SKIPPED",
        "第 1 步 PICK_DATA_EMPTY": by_no.get(1, {}).get("error_code") == "PICK_DATA_EMPTY",
        "第 2 步 SKIPPED": by_no.get(2, {}).get("status") == "SKIPPED",
        "第 2 步 PREVIOUS_STEP_SKIPPED": by_no.get(2, {}).get("error_code") == "PREVIOUS_STEP_SKIPPED",
        "任务不是 FAIL": detail.get("status") != "FAILED",
        "结论 INCOMPLETE": summary.get("conclusion") == "INCOMPLETE",
    }
    for name, ok in checks.items():
        print(f"  {'✅' if ok else '❌'} {name}")
    return 0 if all(checks.values()) else 1


if __name__ == "__main__":
    sys.exit(main())
