"""平台 Worker 正式执行证据：P2 购置/审批阶段用例。

与浏览器取证的区别（必须分开记）：
  * 这里创建的是平台 test_case，经 **Worker** 执行，产出 task/case_result/step_result/artifact；
  * 浏览器探针（probe_p2_ui / probe_p2_closeout_ui）只是直接取证，不作为任务结果。

用例内容（无写操作，避免给演示库留脏数据）：
  applicant 登录 → 打开购置申请页 → 断言页面含「购置申请」→
  GET /dev-api/asset/purchases/list 断言 code=200 →
  lab_manager 登录 → 打开待办审批页 → 断言含「待办审批」。
`requires` 留空：用例不依赖扫描元素，只用页面与接口断言。

用法：
    .venv\\Scripts\\python.exe scripts/verify/sut_a_redesign/worker_evidence.py
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import requests

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

BASE = "http://127.0.0.1:5100/api/v1"
PROJECT_ID = 17
EVIDENCE = Path(r"D:\GP-WebAutoTest\.local\aredesign\evidence")
CASE_NAME = "P2-01 购置申请与待办审批（Worker 阶段验收）"

PAGES = [
    ("asset.purchase", "购置申请", "/asset/purchase", "购置申请列表：新建、提交、取消、专家论证入口"),
    ("asset.approval", "待办审批", "/asset/approval", "当前节点待办、转派、代理审批"),
]

# 页面锚点元素：ASSERT 关键字要求引用元素，不能只凭文本裸断言
ANCHORS = [
    ("asset.purchase", "asset.purchase.page", "购置申请页根节点",
     "[data-testid=purchase-page]", "购置申请"),
    ("asset.approval", "asset.approval.page", "待办审批页根节点",
     "[data-testid=approval-page]", "待办审批"),
]


SESSION: requests.Session | None = None


def session() -> requests.Session:
    """平台账号只从 .local 读，登录后带 Bearer；口令不打印。"""
    global SESSION
    if SESSION is not None:
        return SESSION
    creds = json.loads((Path(__file__).resolve().parents[3] / ".local" / "credentials.json")
                       .read_text(encoding="utf-8"))["admin"]
    client = requests.Session()
    resp = client.post(f"{BASE}/auth/login",
                       json={"username": creds["username"], "password": creds["password"]}, timeout=10)
    resp.raise_for_status()
    client.headers["Authorization"] = f"Bearer {resp.json()['data']['access_token']}"
    SESSION = client
    return client


def call(method: str, path: str, **kwargs):
    resp = session().request(method, BASE + path, timeout=180, **kwargs)
    body = resp.json() if resp.content else {}
    if resp.status_code >= 400:
        raise RuntimeError(f"{method} {path} -> HTTP {resp.status_code} {body}")
    return body.get("data", body)


def ensure_pages() -> dict[str, int]:
    existing = call("GET", f"/projects/{PROJECT_ID}/pages?page_size=100")
    items = existing.get("items") or []
    by_key = {p["page_key"]: p["id"] for p in items}
    for key, name, path, purpose in PAGES:
        if key in by_key:
            continue
        created = call("POST", f"/projects/{PROJECT_ID}/pages", json={
            "page_key": key, "name": name, "path": path, "purpose": purpose, "enabled": True,
        })
        by_key[key] = created.get("id") or created.get("data", {}).get("id")
    return by_key


def ensure_case() -> int:
    cases = call("GET", f"/test-cases?project_id={PROJECT_ID}&page_size=100")
    items = cases.get("items") or []
    for item in items:
        if item.get("name") == CASE_NAME:
            return int(item["id"])
    created = call("POST", "/test-cases", json={
        "project_id": PROJECT_ID,
        "name": CASE_NAME,
        "description": "P2 阶段验收：购置申请页与待办审批页可打开，购置列表接口对教师返回 200；无写操作。",
        "requires": [],
        "mutates": False,
        "enabled": True,
    })
    return int(created.get("id") or created["data"]["id"])


def ensure_anchor_elements(pages: dict[str, int]) -> dict[str, int]:
    """给两个页面建锚点元素（幂等），ASSERT 步骤引用它。"""
    out: dict[str, int] = {}
    for page_key, element_key, name, locator, _text in ANCHORS:
        page_id = pages[page_key]
        existing = call("GET", f"/pages/{page_id}/elements?page_size=100")
        items = existing.get("items") or []
        found = next((e for e in items if e.get("element_key") == element_key), None)
        if found:
            out[element_key] = int(found["id"])
            continue
        created = call("POST", f"/pages/{page_id}/elements", json={
            "element_key": element_key, "name": name, "purpose": "页面打开后的锚点断言",
            "control_type": "text", "locator_type": "css", "locator_value": locator,
            "allowed_actions": ["ASSERT"], "required": False, "sensitive": False, "enabled": True,
        })
        out[element_key] = int(created.get("id") or created["data"]["id"])
    return out


STEP_PLAN = [
    ("default", "① 登录", "LOGIN", {"role": "applicant"}, None),
    ("default", "② 打开购置申请", "OPEN_PAGE", {"page": "asset.purchase"}, None),
    ("default", "② 打开购置申请", "ASSERT",
     {"kind": "text_contains", "expected": "购置申请"}, "asset.purchase.page"),
    ("default", "② 打开购置申请", "REQUEST",
     {"url": "/dev-api/asset/purchases/list", "method": "GET", "var": "P2LIST"}, None),
    ("default", "② 打开购置申请", "ASSERT_RESPONSE",
     {"body_path": "code", "equals": "200", "url_contains": "/asset/purchases/list"}, None),
    ("reviewer", "③ 审批人看待办", "LOGIN", {"role": "reviewer"}, None),
    ("reviewer", "③ 审批人看待办", "OPEN_PAGE", {"page": "asset.approval"}, None),
    ("reviewer", "③ 审批人看待办", "ASSERT",
     {"kind": "text_contains", "expected": "待办审批"}, "asset.approval.page"),
]


def put_steps(case_id: int, elements: dict[str, int]) -> None:
    steps = []
    for index, (session_name, section, keyword, params, element_key) in enumerate(STEP_PLAN, start=1):
        steps.append({
            "step_no": index,
            "keyword_code": keyword,
            "session": session_name,
            "section": section,
            "element_id": elements.get(element_key) if element_key else None,
            "params": params,
            "enabled": True,
        })
    call("PUT", f"/test-cases/{case_id}/steps", json={"steps": steps})


def run_task(case_id: int, timeout_s: int = 600) -> dict:
    idem = "p2-worker-" + str(int(time.time()))
    task = call("POST", "/tasks", json={"project_id": PROJECT_ID, "case_ids": [case_id], "repeat": 1},
                headers={"Idempotency-Key": idem})
    task_id = int(task.get("id") or task["data"]["id"])
    call("POST", f"/tasks/{task_id}/submit", json={})
    deadline = time.time() + timeout_s
    last = {}
    while time.time() < deadline:
        last = call("GET", f"/tasks/{task_id}")
        status = (last.get("status") or "").upper()
        if status in ("PASSED", "FAILED", "ERROR", "CANCELLED", "SUCCESS", "DONE"):
            break
        time.sleep(5)
    results = call("GET", f"/tasks/{task_id}/results")
    return {"task": last, "results": results}


def main() -> None:
    print("== ensure pages ==")
    pages = ensure_pages()
    print(pages)
    print("== ensure case ==")
    case_id = ensure_case()
    print("case", case_id)
    elements = ensure_anchor_elements(pages)
    print("elements", elements)
    put_steps(case_id, elements)
    print("== submit to worker ==")
    out = run_task(case_id)
    EVIDENCE.mkdir(parents=True, exist_ok=True)
    path = EVIDENCE / f"worker-p2-case{case_id}.json"
    path.write_text(json.dumps({"caseId": case_id, "pages": pages, **out}, ensure_ascii=False,
                               indent=2, default=str), encoding="utf-8")
    task = out["task"]
    print(json.dumps({"taskId": task.get("id"), "status": task.get("status"),
                      "startedAt": task.get("started_at"), "finishedAt": task.get("finished_at")},
                     ensure_ascii=False, default=str))
    results = out["results"]
    items = results.get("items") if isinstance(results, dict) else results
    for row in (items or []):
        print("case_result", row.get("case_id"), row.get("status"), row.get("failure_reason") or "")
    print("evidence", path)


if __name__ == "__main__":
    main()





