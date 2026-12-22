#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""B4 探针：作用域（`SCOPE`）。

证明的不是"能点中"，而是"**不限定就会点错/点不了**"——只有鉴别力才说得清作用域
真的生效了。A 的设备台账每行都有一个「档案」按钮，`[data-testid=device-open-archive]`
在整页上有 N 个：

  探针一（对照）：不加作用域直接点 → 必须报 `LOCATOR_NOT_UNIQUE`
  探针二（行内）：`SCOPE css=".el-table__body tr:first-child"` 之后点 → 必须成功
  探针三（抽屉）：点开后 `SCOPE drawer` 进抽屉，再 `SCOPE main` 回整页

如果探针一没红，说明定位器在偷懒地"挑第一个"，那探针二的绿也不算数。

用法：
    .venv\\Scripts\\python.exe -B scripts\\dev\\probe_scope.py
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
ROLE = "administrator"
PAGE_PATH = "/asset/device"
ARCHIVE_CSS = '[data-testid="device-open-archive"]'
ROW_CSS = ".el-table__body tr:first-child"

CONTROL_CASE = "B4_PROBE_scope_absent"
SCOPED_CASE = "B4_PROBE_scope_row"


def platform_credentials():
    data = json.loads((ROOT / ".local" / "credentials.json").read_text(encoding="utf-8"))
    return data["admin"]["username"], data["admin"]["password"]


def api(session, method, path, **kwargs):
    response = session.request(method, BASE + path, timeout=60, **kwargs)
    if response.status_code >= 400:
        raise SystemExit(f"{method} {path} -> {response.status_code} {response.text[:400]}")
    payload = response.json() if response.content else {}
    return payload.get("data", payload)


def ensure_page(session):
    pages = api(session, "GET", f"/projects/{PROJECT_ID}/pages?page_size=100")
    items = pages.get("items") or pages.get("data") or []
    for item in items:
        if item.get("path") == PAGE_PATH:
            return item
    return api(
        session,
        "POST",
        f"/projects/{PROJECT_ID}/pages",
        json={"name": "设备台账（B4 探针）", "path": PAGE_PATH},
    )


def ensure_element(session, page, name, css):
    elements = api(session, "GET", f"/pages/{page['id']}/elements?page_size=100")
    items = elements.get("items") or elements.get("data") or []
    for item in items:
        if item.get("name") == name:
            return item
    return api(
        session,
        "POST",
        f"/pages/{page['id']}/elements",
        json={
            "name": name,
            "control_type": "button",
            "locator_type": "css",
            "locator_value": css,
            "allowed_actions": ["CLICK", "WAIT", "ASSERT"],
        },
    )


def ensure_case(session, name, description):
    listing = api(session, "GET", f"/test-cases?project_id={PROJECT_ID}&page_size=100")
    for item in listing.get("items") or []:
        if item["name"] == name:
            return item["id"]
    return api(
        session,
        "POST",
        "/test-cases",
        json={"project_id": PROJECT_ID, "name": name, "description": description, "enabled": True},
    )["id"]


def run_case(session, case_id):
    task = api(
        session,
        "POST",
        "/tasks",
        json={"project_id": PROJECT_ID, "case_ids": [case_id], "repeat": 1},
        headers={"Idempotency-Key": f"b4-{case_id}-{int(time.time())}"},
    )
    api(session, "POST", f"/tasks/{task['id']}/submit", json={})
    deadline = time.monotonic() + 240
    detail = {}
    while time.monotonic() < deadline:
        detail = api(session, "GET", f"/tasks/{task['id']}")
        if detail.get("status") in {"COMPLETED", "FAILED", "CANCELLED", "ERROR", "INTERRUPTED"}:
            break
        time.sleep(3)
    payload = api(session, "GET", f"/tasks/{task['id']}/results")
    steps = []
    for case in payload.get("cases", []):
        steps.extend(case.get("steps") or [])
    return detail, steps


def show(steps):
    for step in steps:
        mark = {"PASS": "✅", "FAIL": "❌", "SKIP": "⏭"}.get(step.get("status"), "·")
        code = step.get("error_code") or ""
        print(f"  {mark} {step.get('step_no')}. {step.get('keyword_code'):14} {code:22} {step.get('message') or ''}")


def main():
    session = requests.Session()
    username, password = platform_credentials()
    data = api(session, "POST", "/auth/login", json={"username": username, "password": password})
    session.headers["Authorization"] = f"Bearer {data['access_token']}"

    page = ensure_page(session)
    element = ensure_element(session, page, "档案按钮（B4 探针）", ARCHIVE_CSS)
    print(f"页面 #{page['id']} {PAGE_PATH} / 元素 #{element['id']} {ARCHIVE_CSS}")

    control = ensure_case(session, CONTROL_CASE, "B4 对照：不限定作用域应当因为匹配多个而失败")
    api(
        session,
        "PUT",
        f"/test-cases/{control}/steps",
        json={
            "steps": [
                {"step_no": 1, "keyword_code": "LOGIN", "params": {"role": ROLE}},
                {"step_no": 2, "keyword_code": "OPEN", "params": {"path": PAGE_PATH}},
                {"step_no": 3, "keyword_code": "WAIT_NETWORK", "params": {"kind": "idle"}},
                {"step_no": 4, "keyword_code": "CLICK", "element_id": element["id"], "params": {}},
            ]
        },
    )

    scoped = ensure_case(session, SCOPED_CASE, "B4 正向：行内定位 + 抽屉作用域")
    api(
        session,
        "PUT",
        f"/test-cases/{scoped}/steps",
        json={
            "steps": [
                {"step_no": 1, "keyword_code": "LOGIN", "params": {"role": ROLE}},
                {"step_no": 2, "keyword_code": "OPEN", "params": {"path": PAGE_PATH}},
                {"step_no": 3, "keyword_code": "WAIT_NETWORK", "params": {"kind": "idle"}},
                {"step_no": 4, "keyword_code": "SCOPE", "params": {"mode": "css", "value": ROW_CSS}},
                {"step_no": 5, "keyword_code": "CLICK", "element_id": element["id"], "params": {}},
                {"step_no": 6, "keyword_code": "SCOPE", "params": {"mode": "drawer"}},
                {"step_no": 7, "keyword_code": "SCOPE", "params": {"mode": "main"}},
            ]
        },
    )

    print(f"\n=== 对照用例 #{control}：期望因为匹配多个而失败 ===")
    detail, steps = run_case(session, control)
    show(steps)
    codes = {step.get("error_code") for step in steps if step.get("status") == "FAIL"}
    control_ok = "LOCATOR_NOT_UNIQUE" in codes

    print(f"\n=== 正向用例 #{scoped}：期望全部通过 ===")
    detail2, steps2 = run_case(session, scoped)
    show(steps2)
    scope_ev = next((s for s in steps2 if s.get("keyword_code") == "SCOPE"), {})
    scoped_ok = bool(steps2) and all(step.get("status") == "PASS" for step in steps2)

    if scope_ev.get("evidence", {}).get("scope"):
        print("\n作用域证据:", json.dumps(scope_ev["evidence"]["scope"], ensure_ascii=False))

    ok = control_ok and scoped_ok
    print(
        "\n结果："
        + (
            "通过——不限定作用域确实会因匹配多个而失败，限定后行内与抽屉都能落点"
            if ok
            else f"未通过（对照鉴别力={control_ok}，正向={scoped_ok}），见上面的步骤明细"
        )
    )
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
