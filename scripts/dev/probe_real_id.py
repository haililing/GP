#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""N1 验收：把 `PICK_DATA` 挑出的真实单据 id 拼进 URL。

之前 `PICK_DATA` 的 `into` 变量没有进声明表，`${LOAN_ID}` 会在保存用例时被判
"运行变量未定义"——所以只能拿 999999 去撞接口，撞出来的是"单据不存在"，
分不清"权限拦住了"和"参数先失败"。

这条探针用**真实存在的借用单**验证：
  1. `PICK_DATA` 挑一张在借状态的单，变量能被后续步骤引用
  2. `${LOAN_ID}` 能拼进 URL 路径
  3. 学生调审批接口拿到的是 403（权限拦住）还是别的（进了业务层）

安全：学生没有 `asset:loan:approve` 权限；即使权限被绕过，对"已借出"的单执行审批
也会被状态机拒绝。只发一次请求，不改任何数据。

用法：
    .venv\\Scripts\\python.exe -B scripts\\dev\\probe_real_id.py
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
CASE_NAME = "N1_PROBE_真实单据_id_拼进_URL"
API_PREFIX = "/dev-api"

PICK_SQL = (
    "select loan_id, loan_code from asset_loan "
    "where loan_status='BORROWED' and del_flag='0' order by loan_id desc limit 1"
)

STEPS = [
    {"step_no": 1, "keyword_code": "LOGIN", "params": {"role": "student"}},
    {"step_no": 2, "keyword_code": "PICK_DATA", "params": {"sql": PICK_SQL, "into": ["LOAN_ID=loan_id", "LOAN_CODE=loan_code"]}},
    {
        "step_no": 3,
        "keyword_code": "REQUEST",
        "params": {
            "method": "POST",
            "url": f"{API_PREFIX}/asset/loan/${{LOAN_ID}}/approve",
            "body": "{}",
            "var": "APPROVE",
        },
    },
    {"step_no": 4, "keyword_code": "ASSERT_DB", "params": {"invariants": True}},
]


def platform_credentials():
    data = json.loads((ROOT / ".local" / "credentials.json").read_text(encoding="utf-8"))
    return data["admin"]["username"], data["admin"]["password"]


def api(session, method, path, **kwargs):
    response = session.request(method, BASE + path, timeout=60, **kwargs)
    if response.status_code == 401:
        username, password = platform_credentials()
        token = session.post(
            BASE + "/auth/login", json={"username": username, "password": password}, timeout=30
        ).json()["data"]["access_token"]
        session.headers["Authorization"] = f"Bearer {token}"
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
                "description": "N1 验收：PICK_DATA 变量进 URL",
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
        headers={"Idempotency-Key": f"n1-probe-{int(time.time())}"},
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
    print(f"结论状态：{detail.get('status')}")

    payload = api(session, "GET", f"/tasks/{task['id']}/results")
    for case in payload.get("cases", []):
        print(f"\n用例：{case.get('case_name')} → {case.get('status')}")
        for step in case.get("steps") or []:
            mark = {"PASS": "✅", "FAIL": "❌", "SKIP": "⏭"}.get(step.get("status"), "·")
            print(f"  {mark} {step.get('step_no')}. {step.get('keyword_code'):14} {step.get('message') or ''}")
            evidence = step.get("evidence") or {}
            if evidence.get("pick"):
                print("     挑到:", json.dumps(evidence["pick"], ensure_ascii=False)[:200])
            if evidence.get("request"):
                request_evidence = evidence["request"]
                print(
                    f"     请求: {request_evidence.get('method')} {request_evidence.get('url')} "
                    f"→ http {request_evidence.get('status')}"
                )
                print(f"     响应: {request_evidence.get('body')}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
