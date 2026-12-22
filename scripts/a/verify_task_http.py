"""verify_task_http.py — 用**正常登录链路**的 HTTP 请求复验任务结果接口，并和库内逐项对账。

为什么单独有这个脚本
------------------
平台的结果页、报告、证据包都只走 HTTP。库里对、接口不对（500 / 少字段 / 产物取不到）
验收时一样是白干；而"接口返回 200"也不够——要证的是**接口返回的内容与库里同一份**。

它验的接口（路径以 `platform_app/api.py` 为准）：
    GET /api/v1/tasks                   列表（P6 之后这里曾因 MySQL 1038 直接 500）
    GET /api/v1/tasks/{id}              任务详情 + 进度
    GET /api/v1/tasks/{id}/results      结果报告（cases[].steps[]）
    GET /api/v1/artifacts/{id}          单张产物（二进制）
    GET /api/v1/tasks/{id}/evidence     证据包 zip（manifest 计数）
    GET /api/v1/tasks/{id}/logs         运行日志

对账口径（HTTP ↔ MySQL 直读）：
    status / 用例数 / 步骤数 / 每步 status+screenshot_status+current_url / artifact.size_bytes

用法：
    .venv\\Scripts\\python.exe scripts\\a\\verify_task_http.py                 # 取最近一条 COMPLETED
    .venv\\Scripts\\python.exe scripts\\a\\verify_task_http.py --task 84
    .venv\\Scripts\\python.exe scripts\\a\\verify_task_http.py --task 83 --samples 5
"""

from __future__ import annotations

import argparse
import json
import sys
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
LOCAL = ROOT / ".local"
EVIDENCE = LOCAL / "aredesign" / "evidence"
BASE = "http://127.0.0.1:5100/api/v1"


def load_credentials() -> dict:
    return json.loads((LOCAL / "credentials.json").read_text(encoding="utf-8"))["admin"]


def database_url() -> str:
    return json.loads((LOCAL / "config.json").read_text(encoding="utf-8"))["database_url"]


class Platform:
    """最小 HTTP 客户端：只带 Bearer，不打印口令。"""

    def __init__(self) -> None:
        self.token = None
        self.log: list[dict] = []

    def login(self) -> None:
        creds = load_credentials()
        payload = json.dumps({"username": creds["username"], "password": creds["password"]}).encode()
        request = urllib.request.Request(
            BASE + "/auth/login",
            data=payload,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(request, timeout=20) as response:
            body = json.load(response)
        assert response.status == 200 and body.get("code") in (200, "OK"), body
        self.token = body["data"]["access_token"]
        self.log.append({"call": "POST /auth/login", "status": response.status, "data": {"token": "<redacted>"}})

    def request(self, method: str, path: str, raw: bool = False):
        request = urllib.request.Request(
            BASE + path, headers={"Authorization": "Bearer " + self.token}, method=method
        )
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                status = response.status
                content_type = response.headers.get("Content-Type", "")
                payload = response.read()
        except urllib.error.HTTPError as exc:  # 4xx/5xx 也要记录，不吞
            status = exc.code
            content_type = exc.headers.get("Content-Type", "")
            payload = exc.read()
        entry = {"call": f"{method} {path}", "status": status, "content_type": content_type,
                 "bytes": len(payload)}
        if raw:
            self.log.append(entry)
            return status, content_type, payload
        try:
            body = json.loads(payload)
        except json.JSONDecodeError:
            body = None
        entry["code"] = (body or {}).get("code")
        self.log.append(entry)
        return status, body


def db_snapshot(task_id: int) -> dict:
    """直读 MySQL 对账（只读）。不需要 Flask app，避免在验收机上起第二套上下文。"""
    from sqlalchemy import create_engine, text

    engine = create_engine(database_url())
    with engine.connect() as conn:
        task = conn.execute(
            text("SELECT id, status, project_id, error_code FROM task WHERE id=:id"), {"id": task_id}
        ).mappings().first()
        cases = conn.execute(
            text("SELECT id, case_name, status FROM case_result WHERE task_id=:id ORDER BY id"), {"id": task_id}
        ).mappings().all()
        steps = conn.execute(
            text(
                "SELECT id, case_result_id, step_no, keyword_code, status, screenshot_status, "
                "screenshot_reason, current_url, artifact_id FROM step_result "
                "WHERE task_id=:id ORDER BY case_result_id, step_no"
            ),
            {"id": task_id},
        ).mappings().all()
        artifacts = conn.execute(
            text("SELECT id, step_result_id, relative_path, size_bytes FROM artifact "
                 "WHERE task_id=:id ORDER BY id"),
            {"id": task_id},
        ).mappings().all()
    return {
        "task": dict(task) if task else None,
        "cases": [dict(row) for row in cases],
        "steps": [dict(row) for row in steps],
        "artifacts": [dict(row) for row in artifacts],
    }


def ok(body) -> bool:
    """平台响应信封的 code 是 "OK"（errors.response 的默认值），不是 200。"""
    return isinstance(body, dict) and body.get("code") in ("OK", 200)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--task", type=int, default=None, help="任务 id；默认取最近一条 COMPLETED")
    parser.add_argument("--samples", type=int, default=3, help="抽几张产物做 HTTP 取回核对")
    args = parser.parse_args()

    platform = Platform()
    platform.login()

    status, body = platform.request("GET", "/tasks?page_size=20")
    assert status == 200 and ok(body), f"任务列表不可用：HTTP {status} {(body or {}).get('code')}"
    tasks = body["data"]["items"]
    task_id = args.task
    if task_id is None:
        completed = [row for row in tasks if row.get("status") == "COMPLETED"]
        assert completed, "没有 COMPLETED 任务可验"
        task_id = completed[0]["id"]
    listed = next((row for row in tasks if row["id"] == task_id), None)

    database = db_snapshot(task_id)
    assert database["task"], f"任务 {task_id} 不在库里"
    checks: list[dict] = []

    def check(name: str, ok: bool, detail=None) -> None:
        checks.append({"name": name, "ok": bool(ok), "detail": detail})

    # ---------- 详情 ----------
    status, body = platform.request("GET", f"/tasks/{task_id}")
    detail = (body or {}).get("data") or {}
    check("GET /tasks/{id} 200", status == 200 and ok(body), status)
    check("详情 status 与库一致", detail.get("status") == database["task"]["status"],
          {"http": detail.get("status"), "db": database["task"]["status"]})
    progress = detail.get("progress") or {}
    check("进度里的步骤数与库一致", progress.get("steps_total") == len(database["steps"]),
          {"http": progress.get("steps_total"), "db": len(database["steps"])})
    check("进度里的用例数与库一致", progress.get("cases_total") == len(database["cases"]),
          {"http": progress.get("cases_total"), "db": len(database["cases"])})
    if listed is not None:
        check("列表行的 status 与详情一致", listed.get("status") == detail.get("status"),
              {"list": listed.get("status"), "detail": detail.get("status")})

    # ---------- 结果报告 ----------
    status, body = platform.request("GET", f"/tasks/{task_id}/results")
    report = (body or {}).get("data") or {}
    cases = report.get("cases") or []
    http_steps = [step for case in cases for step in (case.get("steps") or [])]
    check("GET /tasks/{id}/results 200", status == 200 and ok(body), status)
    check("结果用例数与库一致", len(cases) == len(database["cases"]),
          {"http": len(cases), "db": len(database["cases"])})
    check("结果步骤数与库一致", len(http_steps) == len(database["steps"]),
          {"http": len(http_steps), "db": len(database["steps"])})
    http_case_status = {case["id"]: case.get("status") for case in cases}
    db_case_status = {row["id"]: row["status"] for row in database["cases"]}
    check("每个用例状态与库一致", http_case_status == db_case_status,
          {"http": http_case_status, "db": db_case_status})
    http_step = {step["id"]: step for step in http_steps}
    db_step = {row["id"]: row for row in database["steps"]}
    mismatch = [
        step_id
        for step_id, row in db_step.items()
        if step_id not in http_step
        or http_step[step_id].get("status") != row["status"]
        or http_step[step_id].get("screenshot_status") != row["screenshot_status"]
        or (http_step[step_id].get("current_url") or None) != (row["current_url"] or None)
        or (http_step[step_id].get("artifact_id") or None) != (row["artifact_id"] or None)
    ]
    check("每步 status/screenshot/current_url/artifact 与库一致", not mismatch, mismatch[:5])
    summary = report.get("summary") or {}
    check("报告结论字段存在", bool(summary.get("conclusion")) or summary.get("final") is False,
          summary.get("conclusion"))

    # ---------- 产物 ----------
    shots = database["artifacts"]
    sampled = shots[: max(0, args.samples)]
    for row in sampled:
        status, content_type, payload = platform.request("GET", f"/artifacts/{row['id']}", raw=True)
        check(f"GET /artifacts/{row['id']} 200/png", status == 200 and "image/png" in content_type,
              {"status": status, "content_type": content_type})
        check(f"产物 {row['id']} 字节数与库一致", len(payload) == int(row["size_bytes"]),
              {"http": len(payload), "db": int(row["size_bytes"])})
    check("产物条数与库一致", len(shots) == len(database["artifacts"]),
          {"db": len(database["artifacts"])})

    # ---------- 证据包 ----------
    status, content_type, payload = platform.request("GET", f"/tasks/{task_id}/evidence", raw=True)
    manifest = {}
    if status == 200 and payload[:2] == b"PK":
        import io
        import zipfile

        with zipfile.ZipFile(io.BytesIO(payload)) as bundle:
            if "manifest.json" in bundle.namelist():
                manifest = json.loads(bundle.read("manifest.json"))
    check("GET /tasks/{id}/evidence 200/zip", status == 200 and bool(manifest), status)
    check("证据包 manifest 与库内产物数一致", manifest.get("artifacts") == len(database["artifacts"]),
          {"manifest": manifest.get("artifacts"), "db": len(database["artifacts"])})

    # ---------- 日志 ----------
    status, body = platform.request("GET", f"/tasks/{task_id}/logs?page_size=20")
    check("GET /tasks/{id}/logs 200", status == 200 and ok(body), status)

    failed = [item for item in checks if not item["ok"]]
    payload = {
        "generated_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        "task_id": task_id,
        "checks": checks,
        "failed": [item["name"] for item in failed],
        "http_calls": platform.log,
        "db": {
            "task": database["task"],
            "case_count": len(database["cases"]),
            "step_count": len(database["steps"]),
            "artifact_count": len(database["artifacts"]),
        },
    }
    EVIDENCE.mkdir(parents=True, exist_ok=True)
    path = EVIDENCE / f"task-http-{task_id}.json"
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, default=str), encoding="utf-8")

    print(f"task {task_id}: {len(checks) - len(failed)}/{len(checks)} checks ok")
    for item in failed:
        print(f"  FAIL {item['name']}  {item['detail']}")
    print(f"evidence: {path}")
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main())
