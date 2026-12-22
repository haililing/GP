#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""B1 探针：纵向越权（学生调审批接口）。

这条探针同时验证三件事，任何一件不成立都会失败：
  1. 平台能在一条用例里以指定角色登录（C2 跨角色能力的最小用法）
  2. 平台能在当前会话里主动发同源请求并读回响应体（REQUEST + C17）
  3. RuoYi 的 403 藏在 body.code 里，平台能断言到（而不是只看 HTTP status）

安全：用不存在的 loanId=999999。即使权限判断被绕过，业务层也只会返回"单据不存在"，
不修改任何数据。探针本身不写业务库。

用法：
    .venv\\Scripts\\python.exe -B scripts\\dev\\probe_vertical_authz.py
    .venv\\Scripts\\python.exe -B scripts\\dev\\probe_vertical_authz.py --keep   # 保留探针用例
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parents[2]
BASE = "http://127.0.0.1:5100/api/v1"
PROJECT_ID = 17
CASE_NAME = "B1_PROBE_纵向越权·学生调借用审批"
# 前端 dev server 的代理前缀；生产部署换成实际前缀
API_PREFIX = "/dev-api"
TARGET = f"{API_PREFIX}/asset/loan/999999/approve"

STEPS = [
    {"step_no": 1, "keyword_code": "LOGIN", "params": {"role": "student"}},
    {
        "step_no": 2,
        "keyword_code": "REQUEST",
        "params": {"method": "POST", "url": TARGET, "body": "{}", "var": "APPROVE"},
    },
    {
        "step_no": 3,
        "keyword_code": "ASSERT_RESPONSE",
        "params": {
            "url_contains": "/asset/loan/999999/approve",
            "body_path": "code",
            "equals": "403",
        },
    },
]


def platform_credentials():
    path = ROOT / ".local" / "credentials.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    return data["admin"]["username"], data["admin"]["password"]


def api(session, method, path, **kwargs):
    response = session.request(method, BASE + path, timeout=30, **kwargs)
    if response.status_code >= 400:
        raise SystemExit(f"{method} {path} -> {response.status_code} {response.text[:300]}")
    payload = response.json() if response.content else {}
    # 平台统一包装成 {code, data, message, request_id}
    return payload.get("data", payload)


def login(session):
    username, password = platform_credentials()
    data = api(session, "POST", "/auth/login", json={"username": username, "password": password})
    session.headers["Authorization"] = f"Bearer {data['access_token']}"
    return data["user"]


def ensure_case(session):
    """同名用例复用，保证脚本可以重复跑而不堆垃圾。"""
    listing = api(session, "GET", f"/test-cases?project_id={PROJECT_ID}&page_size=100")
    items = listing.get("items") or listing.get("data") or []
    for item in items:
        if item.get("name") == CASE_NAME:
            return item["id"]
    created = api(
        session,
        "POST",
        "/test-cases",
        json={
            "project_id": PROJECT_ID,
            "name": CASE_NAME,
            "description": "B1 能力探针：验证跨角色登录 + 主动请求 + 响应体业务码断言",
            "enabled": True,
        },
    )
    return created["id"]


def save_steps(session, case_id):
    api(session, "PUT", f"/test-cases/{case_id}/steps", json={"steps": STEPS})


def run_task(session, case_id):
    task = api(
        session,
        "POST",
        "/tasks",
        json={"project_id": PROJECT_ID, "case_ids": [case_id], "repeat": 1},
        headers={"Idempotency-Key": f"b1-probe-{int(time.time())}"},
    )
    api(session, "POST", f"/tasks/{task['id']}/submit", json={})
    return task["id"]


def wait_task(session, task_id, timeout=240):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        detail = api(session, "GET", f"/tasks/{task_id}")
        status = detail.get("status")
        if status in {"COMPLETED", "FAILED", "CANCELLED", "ERROR", "INTERRUPTED"}:
            return detail
        time.sleep(3)
    raise SystemExit(f"任务 {task_id} 在 {timeout}s 内没有结束")


def show(session, task_id):
    payload = api(session, "GET", f"/tasks/{task_id}/results")
    cases = payload.get("cases") or []
    ok = bool(cases)
    for case in cases:
        print(f"\n用例：{case.get('case_name')} → {case.get('status')}")
        for step in case.get("steps") or []:
            mark = {"PASS": "✅", "FAIL": "❌", "SKIP": "⏭"}.get(step.get("status"), "·")
            print(f"  {mark} {step.get('step_no')}. {step.get('keyword_code'):16} {step.get('message') or ''}")
            if step.get("status") != "PASS":
                ok = False
                evidence = step.get("evidence") or {}
                if evidence:
                    print("     证据:", json.dumps(evidence, ensure_ascii=False)[:400])
        if case.get("status") != "PASS":
            ok = False
    return ok


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--keep", action="store_true", help="保留探针用例（默认保留，脚本幂等复用）")
    args = parser.parse_args()  # noqa: F841

    session = requests.Session()
    user = login(session)
    print(f"平台登录：{user['username']} ({user['role']})")

    case_id = ensure_case(session)
    print(f"探针用例 #{case_id}：{CASE_NAME}")
    save_steps(session, case_id)

    task_id = run_task(session, case_id)
    print(f"任务 #{task_id} 已提交，等待 Worker…")
    detail = wait_task(session, task_id)
    print(f"结论状态：{detail.get('status')}")

    ok = show(session, task_id)
    print("\n结果：" + ("通过——平台已具备跨角色 + 主动请求 + 业务码断言" if ok else "未通过，见上面的步骤明细"))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
