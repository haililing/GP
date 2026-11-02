"""Verify the authorized read-only RuoYi cases through the platform HTTP API.

Browser execution remains exclusively in the independent Worker. No target
credentials, authentication tokens or restorable browser state are exported.
"""

import hashlib
import json
import time
import uuid
from datetime import datetime, timezone

import requests

from platform_app.factory import ROOT

BASE = "http://127.0.0.1:5100/api/v1"


def main():
    demo_path = ROOT / ".local/demo.json"
    demo = json.loads(demo_path.read_text(encoding="utf-8"))
    credentials = json.loads((ROOT / ".local/credentials.json").read_text(encoding="utf-8"))["tester"]
    session = requests.Session()
    result = session.post(BASE + "/auth/login", json=credentials, timeout=10)
    result.raise_for_status()
    session.headers["Authorization"] = "Bearer " + result.json()["data"]["access_token"]

    def call(method, path, body=None, key=None):
        response = session.request(
            method,
            BASE + path,
            json=body,
            headers={"Idempotency-Key": key} if key else {},
            timeout=15,
        )
        if response.status_code >= 400:
            raise RuntimeError(f"Verification HTTP {response.status_code}: {method} {path}")
        return response.json()["data"]

    task = call(
        "POST", "/tasks", {"project_id": demo["project_id"], "case_ids": demo["case_ids"]}, str(uuid.uuid4())
    )
    tid = task["id"]
    call("POST", f"/tasks/{tid}/submit", {})
    deadline = time.monotonic() + 120
    while time.monotonic() < deadline:
        task = call("GET", f"/tasks/{tid}")
        if task["status"] not in {"CREATED", "QUEUED", "RUNNING"}:
            break
        time.sleep(0.5)
    assert task["status"] == "COMPLETED", f"Task {tid} did not complete"
    cases = call("GET", f"/tasks/{tid}/results")["cases"]
    assert [case["status"] for case in cases] == ["PASS", "FAIL", "FAIL"]
    assert len(cases[0]["steps"]) == 10
    assert all(step["status"] == "PASS" for step in cases[0]["steps"])
    assert {step["keyword_code"] for step in cases[0]["steps"]} == {
        "OPEN",
        "INPUT",
        "CLICK",
        "WAIT",
        "SELECT",
        "ASSERT",
    }
    assert cases[1]["steps"][1]["error_code"] == "PRECONDITION_FAILED"
    assert cases[2]["steps"][0]["error_code"] == "POSTCONDITION_FAILED"
    assert cases[1]["steps"][2]["status"] == cases[2]["steps"][1]["status"] == "SKIPPED"

    artifacts = []
    exported_cases = []
    fields = [
        "id",
        "step_no",
        "keyword_code",
        "status",
        "started_at",
        "finished_at",
        "duration_ms",
        "error_code",
        "current_url",
        "screenshot_status",
        "screenshot_reason",
        "artifact_id",
        "evidence",
    ]
    for case in cases:
        for step in case["steps"]:
            if step["status"] == "FAIL":
                assert step["screenshot_status"] == "CAPTURED"
                aid = step["artifact_id"]
                image = session.get(BASE + f"/artifacts/{aid}", timeout=15)
                assert image.status_code == 200 and image.content.startswith(b"\x89PNG\r\n\x1a\n")
                anonymous = requests.get(BASE + f"/artifacts/{aid}", timeout=10)
                assert anonymous.status_code == 401
                artifacts.append(
                    {
                        "id": aid,
                        "bytes": len(image.content),
                        "sha256": hashlib.sha256(image.content).hexdigest(),
                        "authenticated_http": 200,
                        "anonymous_http": 401,
                    }
                )
        exported_cases.append(
            {
                "case_name": case["case_name"],
                "status": case["status"],
                "duration_ms": case["duration_ms"],
                "steps": [{k: step.get(k) for k in fields} for step in case["steps"]],
            }
        )
    logs = call("GET", f"/tasks/{tid}/logs?page_size=100")
    assert logs["total"] > 0
    evidence = {
        "verified_at": datetime.now(timezone.utc).isoformat(),
        "passed": True,
        "scope": "MVP-1 / read-only login and notice query",
        "task": {
            k: task.get(k) for k in ["id", "status", "run_id", "submitted_at", "started_at", "finished_at"]
        },
        "expected_case_statuses": ["PASS", "FAIL", "FAIL"],
        "cases": exported_cases,
        "artifacts": artifacts,
        "log_count": logs["total"],
        "business_writes": False,
    }
    text = json.dumps(evidence, ensure_ascii=False, indent=2)
    ruoyi = json.loads((ROOT / ".local/ruoyi.json").read_text(encoding="utf-8"))
    assert ruoyi["password"] not in text
    assert credentials["password"] not in text
    target = ROOT / "docs/evidence/ruoyi-mvp1.json"
    target.write_text(text, encoding="utf-8")
    demo["latest_verified_task_id"] = tid
    demo_path.write_text(json.dumps(demo, ensure_ascii=False, indent=2), encoding="utf-8")
    print(
        f"RuoYi verified: task={tid}; cases=PASS,FAIL,FAIL (expected); screenshots={len(artifacts)}; logs={logs['total']}; no business writes"
    )


if __name__ == "__main__":
    main()
