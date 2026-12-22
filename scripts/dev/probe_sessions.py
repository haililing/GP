#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""B2 探针：多会话 + 重复提交。

验证三件事：
  1. 一条用例里能有两个不同身份的浏览器会话（各持一份 cookie，互不覆盖）
  2. `REPEAT_REQUEST` 能连发同一请求并按成功次数判定
  3. 两个会话各自查到的数据都能用 `ASSERT_RESPONSE` 读到业务码

安全：这里只打只读接口（借用列表）。真正的"审批连点两次"会改业务数据，
留到用例阶段配合快照恢复做——探针不拿 A 的演示数据做实验。

用法：
    .venv\\Scripts\\python.exe -B scripts\\dev\\probe_sessions.py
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
CASE_NAME = "B2_PROBE_多会话与重复提交"
API_PREFIX = "/dev-api"

STEPS = [
    # 会话 default：负责人视角
    {"step_no": 1, "keyword_code": "LOGIN", "session": "default", "params": {"role": "reviewer"}},
    {
        "step_no": 2,
        "keyword_code": "REPEAT_REQUEST",
        "session": "default",
        "params": {
            "method": "GET",
            "url": f"{API_PREFIX}/asset/loan/list?pageNum=1&pageSize=1",
            "var": "REVIEW_TWICE",
            "times": 2,
            "success_path": "code",
            "success_value": "200",
            "expect_success": 2,
        },
    },
    # 会话 student：另一个浏览器上下文，另一份 cookie
    {"step_no": 3, "keyword_code": "LOGIN", "session": "student", "params": {"role": "student"}},
    {
        "step_no": 4,
        "keyword_code": "REQUEST",
        "session": "student",
        "params": {
            "method": "GET",
            "url": f"{API_PREFIX}/asset/loan/list?pageNum=1&pageSize=1",
            "var": "STUDENT_LIST",
        },
    },
    {
        "step_no": 5,
        "keyword_code": "ASSERT_RESPONSE",
        "session": "student",
        "params": {"url_contains": "/asset/loan/list", "body_path": "code", "equals": "200"},
    },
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
                "description": "B2 能力探针：两个浏览器会话 + 连发请求计数",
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
        headers={"Idempotency-Key": f"b2-probe-{int(time.time())}"},
    )
    api(session, "POST", f"/tasks/{task['id']}/submit", json={})
    print(f"任务 #{task['id']} 已提交，等待 Worker…")

    deadline = time.monotonic() + 240
    detail = {}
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
            evidence = step.get("evidence") or {}
            print(
                f"  {mark} {step.get('step_no')}. {step.get('keyword_code'):15} "
                f"session={evidence.get('session', '-'):8} {step.get('message') or ''}"
            )
            if step.get("status") != "PASS":
                ok = False
                if evidence:
                    print("     证据:", json.dumps(evidence, ensure_ascii=False)[:400])
            elif evidence.get("repeat"):
                print("     连发:", json.dumps(evidence["repeat"], ensure_ascii=False)[:300])
        if case.get("status") != "PASS":
            ok = False

    print("\n结果：" + ("通过——平台已具备多会话与重复提交能力" if ok else "未通过，见上面的步骤明细"))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
