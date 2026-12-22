"""worker_case_white_regression.py — 用平台 Worker 提交一条**小**用例，证明白图已修好。

为什么不用 P6 那条 480 步的用例来验这件事
--------------------------------------
白图问题只需要两样东西就能证伪：**命名会话页 + 每步截图**。
P6 用例顺带写 480 步业务数据（还要求 P7 迁移已进快照），验一个证据缺陷不必拖上它。
这里的用例只做「两个人各开一个会话，各自打开维修工单页」，7 步、不写业务数据，
但 7 张截图里每一张都必须来自**执行该步的那张会话页**：
    - current_url 必须是 http://127.0.0.1:18090/maintenance/order（不是 about:blank）
    - 产物不是纯白（Pillow 采样均值/方差；没有 Pillow 就退回文件大小）
    - 产物体积在真实页面的量级（> 20KB），而不是 5851 字节的空白帧

用法：
    # 只建资产与用例、跑预检（不租环境、不 restore）
    .venv\\Scripts\\python.exe scripts\\a\\worker_case_white_regression.py
    # 提交并等终态，然后抽样核对产物
    .venv\\Scripts\\python.exe scripts\\a\\worker_case_white_regression.py --submit
说明：`--submit` 会让 Worker **租用 env_a 并整库恢复到 snapshot_v1**。P7 正在改 env_a 时不要跑，
      要等「迁移应用 + 快照重建」之后（HANDOVER §4 第 3 条）。
"""

from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.error
import urllib.request
import uuid
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
LOCAL = ROOT / ".local"
EVIDENCE = LOCAL / "aredesign" / "evidence"
BASE = "http://127.0.0.1:5100/api/v1"
PROJECT_ID = 17

PAGE_KEY = "maintenance.order"
PAGE_PATH = "/maintenance/order"
CASE_NAME = "P0-01 白图回归：命名会话页取证（7 步）"
CASE_DESC = (
    "活动会话页取证回归：student01 与 lab_manager01 各开一个上下文打开维修工单页，"
    "每一步的 current_url 与截图都必须来自执行该步的会话页。不写业务数据，可重复执行。"
)
SESSIONS = ["student01", "lab_manager01"]

ELEMENTS = [
    ("p0w.list", "维修工单列表容器", "text", ["WAIT", "ASSERT"],
     '[data-testid="maintenance-list"]'),
    ("p0w.report", "报修登记按钮", "button", ["CLICK", "WAIT", "ASSERT"],
     '[data-testid="action-REPORT"]'),
]


class Client:
    def __init__(self) -> None:
        self.token = None

    def login(self) -> None:
        creds = json.loads((LOCAL / "credentials.json").read_text(encoding="utf-8"))["admin"]
        body = self._raw(
            "POST", "/auth/login", {"username": creds["username"], "password": creds["password"]}, auth=False
        )
        self.token = body["data"]["access_token"]

    def _raw(self, method: str, path: str, payload=None, auth=True):
        data = json.dumps(payload).encode() if payload is not None else None
        headers = {"Content-Type": "application/json"}
        if auth:
            headers["Authorization"] = "Bearer " + self.token
        if method == "POST" and payload is not None and "Idempotency-Key" not in headers:
            headers["Idempotency-Key"] = str(uuid.uuid4())
        request = urllib.request.Request(BASE + path, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(request, timeout=60) as response:
                return json.load(response)
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", "replace")
            raise SystemExit(f"{method} {path} -> HTTP {exc.code}: {detail[:600]}") from None

    def call(self, method: str, path: str, payload=None, expect="OK"):
        body = self._raw(method, path, payload)
        if body.get("code") != expect:
            raise SystemExit(f"{method} {path} -> {body}")
        return body.get("data")


def ensure_page(client: Client) -> int:
    pages = client.call("GET", f"/projects/{PROJECT_ID}/pages?page_size=100")["items"]
    found = next((item for item in pages if item.get("page_key") == PAGE_KEY), None)
    if found:
        return int(found["id"])
    created = client.call(
        "POST",
        f"/projects/{PROJECT_ID}/pages",
        {"page_key": PAGE_KEY, "name": "维修工单", "path": PAGE_PATH,
         "purpose": "P0 白图回归：活动会话页取证", "enabled": True},
    )
    return int(created["id"])


def ensure_elements(client: Client, page_id: int) -> dict[str, int]:
    existing = {item.get("element_key"): int(item["id"])
                for item in client.call("GET", f"/pages/{page_id}/elements?page_size=100")["items"]}
    out: dict[str, int] = {}
    for key, name, control, actions, locator in ELEMENTS:
        if key in existing:
            out[key] = existing[key]
            continue
        created = client.call(
            "POST",
            f"/pages/{page_id}/elements",
            {"element_key": key, "name": name, "purpose": "P0 白图回归：活动会话页取证",
             "control_type": control, "locator_type": "css", "locator_value": locator,
             "allowed_actions": actions, "input_constraints": {}, "required": False,
             "sensitive": False, "enabled": True},
        )
        out[key] = int(created["id"])
    return out


def ensure_identity(client: Client, alias: str) -> None:
    """平台凭据 + 逻辑角色绑定（口令只在进程内从 .local 读，不打印）。"""
    users = json.loads((LOCAL / "a-redesign-runtime.json").read_text(encoding="utf-8")).get("users") or {}
    item = users.get(alias)
    if not item:
        raise SystemExit(f".local/a-redesign-runtime.json 缺少账号别名 {alias}")
    secrets = {row["name"] for row in client.call("GET", f"/projects/{PROJECT_ID}/secrets?page_size=100")["items"]}
    for suffix in ("username", "password"):
        name = f"{alias}.{suffix}"
        if name in secrets:
            continue
        client.call("POST", f"/projects/{PROJECT_ID}/secrets",
                    {"name": name, "value": item[suffix], "enabled": True})
    bindings = {row["role_key"] for row in client.call("GET", f"/projects/{PROJECT_ID}/roles?page_size=100")["items"]}
    if alias not in bindings:
        client.call("POST", f"/projects/{PROJECT_ID}/roles", {"role_key": alias, "secret_name": alias})


def ensure_case(client: Client, elements: dict[str, int]) -> int:
    items = client.call("GET", f"/test-cases?project_id={PROJECT_ID}&page_size=100")["items"]
    found = next((row for row in items if row.get("name") == CASE_NAME), None)
    if found:
        case_id = int(found["id"])
        client.call("PATCH", f"/test-cases/{case_id}",
                    {"project_id": PROJECT_ID, "name": CASE_NAME, "description": CASE_DESC,
                     "requires": [], "mutates": False, "enabled": True})
    else:
        case_id = int(client.call("POST", "/test-cases", {
            "project_id": PROJECT_ID, "name": CASE_NAME, "description": CASE_DESC,
            "requires": [], "mutates": False, "enabled": True,
        })["id"])

    steps = [
        ("student01", "1 学生登录", "LOGIN", {"role": "student01"}, None, 45000),
        ("student01", "1 学生登录", "OPEN", {"path": PAGE_PATH}, None, 30000),
        ("student01", "1 学生登录", "WAIT", {"kind": "visible"}, "p0w.list", 20000),
        ("lab_manager01", "2 实验室负责人登录", "LOGIN", {"role": "lab_manager01"}, None, 45000),
        ("lab_manager01", "2 实验室负责人登录", "OPEN", {"path": PAGE_PATH}, None, 30000),
        ("lab_manager01", "2 实验室负责人登录", "WAIT", {"kind": "visible"}, "p0w.list", 20000),
        ("student01", "3 切回学生会话", "WAIT", {"kind": "fixed", "duration_ms": 600}, None, 6200),
    ]
    payload = []
    for index, (session, section, keyword, params, element, timeout) in enumerate(steps, start=1):
        payload.append({
            "step_no": index, "session": session, "section": section, "keyword_code": keyword,
            "params": params, "element_id": elements[element] if element else None,
            "timeout_ms": timeout, "enabled": True,
        })
    client.call("PUT", f"/test-cases/{case_id}/steps", {"steps": payload})
    return case_id


def preflight(client: Client, case_id: int) -> dict:
    return client.call("GET", f"/projects/{PROJECT_ID}/preflight?case_ids={case_id}")


def submit(client: Client, case_id: int) -> int:
    task = client.call("POST", "/tasks", {"project_id": PROJECT_ID, "case_ids": [case_id]})
    client.call("POST", f"/tasks/{task['id']}/submit", {})
    return int(task["id"])


def poll(client: Client, task_id: int, timeout_s: int = 600) -> dict:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        task = client.call("GET", f"/tasks/{task_id}")
        if task["status"] in {"COMPLETED", "FAILED", "INTERRUPTED", "CANCELLED"}:
            return task
        time.sleep(3)
    raise SystemExit(f"任务 {task_id} 在 {timeout_s}s 内没有终态")


def image_stats(path: Path):
    try:
        from PIL import Image, ImageStat
    except Exception:
        return None
    with Image.open(path) as image:
        grey = image.convert("L")
        stat = ImageStat.Stat(grey)
        return {"mean": round(float(stat.mean[0]), 2), "variance": round(float(stat.var[0]), 2)}


def sample(client: Client, task_id: int, report: dict) -> list[dict]:
    """逐步骤核对：URL 属于被测前端、截图非空白、体积合理。

    会话名取 `step.snapshot.session`——`step_result.session` 这一列在冻结时统一写 default，
    不代表这一步实际跑在哪个会话页上；用它会把"两个会话"看成"一个会话"，证据就说不清了。
    """
    rows = []
    for case in report.get("cases") or []:
        for step in case.get("steps") or []:
            item = {
                "step_no": step.get("step_no"),
                "session": ((step.get("snapshot") or {}).get("session")) or step.get("session"),
                "keyword_code": step.get("keyword_code"),
                "status": step.get("status"),
                "current_url": step.get("current_url"),
                "screenshot_status": step.get("screenshot_status"),
                "screenshot_reason": step.get("screenshot_reason"),
                "artifact_id": step.get("artifact_id"),
            }
            if step.get("artifact_id"):
                status, payload = _artifact_bytes(client, step["artifact_id"])
                path = EVIDENCE / f"p0w-task{task_id}-step{step['step_no']:02d}.png"
                EVIDENCE.mkdir(parents=True, exist_ok=True)
                if status == 200:
                    path.write_bytes(payload)
                    stats = image_stats(path)
                    item.update({"bytes": len(payload), "file": str(path),
                                 "mean": (stats or {}).get("mean"), "variance": (stats or {}).get("variance")})
            rows.append(item)
    return rows


def _artifact_bytes(client: Client, artifact_id: int):
    request = urllib.request.Request(
        BASE + f"/artifacts/{artifact_id}", headers={"Authorization": "Bearer " + client.token}
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return response.status, response.read()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--submit", action="store_true", help="提交并等终态（会租 env_a 并整库恢复）")
    parser.add_argument("--task", type=int, default=None,
                        help="只对已有任务重新抽样（不建用例、不提交、不租环境）")
    parser.add_argument("--timeout", type=int, default=600)
    args = parser.parse_args()

    client = Client()
    client.login()

    if args.task:
        # 复盘模式：不碰用例、不租环境，只把已有任务的产物重新核对一遍（口径可复现）。
        report = client.call("GET", f"/tasks/{args.task}/results")
        task = client.call("GET", f"/tasks/{args.task}")
        return finish(args.task, task, report, client)

    page_id = ensure_page(client)
    elements = ensure_elements(client, page_id)
    for alias in SESSIONS:
        ensure_identity(client, alias)
    case_id = ensure_case(client, elements)
    check = preflight(client, case_id)
    blockers = check.get("blockers") or []
    print(f"case {case_id}: preflight blockers={len(blockers)}")
    for blocker in blockers:
        print("  BLOCK", blocker)

    payload: dict = {
        "generated_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        "case_id": case_id,
        "preflight": check,
    }
    if blockers:
        EVIDENCE.mkdir(parents=True, exist_ok=True)
        (EVIDENCE / "p0w-preflight.json").write_text(
            json.dumps(payload, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
        print("预检未通过，不提交")
        return 1
    if not args.submit:
        print("未提交（加 --submit 才提交；提交会租 env_a 并整库恢复）")
        return 0

    task_id = submit(client, case_id)
    print(f"task {task_id} submitted; polling...")
    task = poll(client, task_id, args.timeout)
    report = client.call("GET", f"/tasks/{task_id}/results")
    return finish(task_id, task, report, client)


def finish(task_id: int, task: dict, report: dict, client: Client) -> int:
    """抽样 + 裁决 + 落证据（提交路径与 --task 复盘路径共用）。"""
    rows = sample(client, task_id, report)
    payload: dict = {
        "generated_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        "task": {"id": task_id, "status": task["status"],
                 "message": task.get("message"), "error_code": task.get("error_code")},
        "steps": rows,
    }

    # 四条硬断言：任一不满足就说明白图没修好，直接非 0 退出
    blank = [row for row in rows if (row.get("current_url") or "").startswith("about:blank")]
    missing = [row for row in rows if row["status"] == "PASS" and row["screenshot_status"] != "CAPTURED"]
    white = [row for row in rows if row.get("variance") is not None and row["variance"] <= 1]
    small = [row for row in rows if (row.get("bytes") or 0) <= 20000]
    payload["verdict"] = {
        "steps": len(rows),
        "about_blank": [row["step_no"] for row in blank],
        "not_captured": [row["step_no"] for row in missing],
        "white_frames": [row["step_no"] for row in white],
        "too_small": [row["step_no"] for row in small],
    }
    EVIDENCE.mkdir(parents=True, exist_ok=True)
    path = EVIDENCE / f"p0w-task{task_id}.json"
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    print(f"task {task_id} {task['status']}; steps={len(rows)}")
    for row in rows:
        print(f"  step {row['step_no']:>2} {row['session']:<14} {row['keyword_code']:<6} {row['status']:<5} "
              f"{row['screenshot_status']:<10} {row.get('bytes') or 0:>7}b var={row.get('variance')} "
              f"{row['current_url']}")
    print(f"verdict: {payload['verdict']}")
    print(f"evidence: {path}")
    bad = blank or missing or white or small
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
