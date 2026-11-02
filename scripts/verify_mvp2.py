"""Real RuoYi acceptance, precise recovery cleanup, and persisted evidence.

All target browser actions are saved keyword tasks executed by the independent
Worker. No direct RuoYi API or database writes occur here.
"""

import argparse
import copy
import hashlib
import json
import re
import uuid
from datetime import datetime, timezone

from platform_app.factory import ROOT
from .mvp2_client import BASE, Client

EVIDENCE = ROOT / "docs/evidence/ruoyi-mvp2.json"


def save_evidence(data):
    serialized = json.dumps(data, ensure_ascii=False, indent=2)
    ruoyi = json.loads((ROOT / ".local/ruoyi.json").read_text(encoding="utf-8"))
    credentials = json.loads((ROOT / ".local/credentials.json").read_text(encoding="utf-8"))
    for secret in [ruoyi["password"], *(c["password"] for c in credentials.values())]:
        assert secret not in serialized, "Evidence unexpectedly contains a configured password"
    assert not re.search(r"eyJ[\w-]+\.[\w-]+\.[\w-]+", serialized), "JWT found in evidence"
    EVIDENCE.write_text(serialized, encoding="utf-8")


def save_case(client, manifest, name, steps):
    cid = client.call("POST", "/test-cases", {"project_id": manifest["project_id"], "name": name})["id"]
    for no, item in enumerate(steps, 1):
        item["step_no"] = no
    client.call("PUT", f"/test-cases/{cid}/steps", {"steps": steps})
    return cid


def cleanup(client, manifest, title):
    assert re.fullmatch(r"AI_AUTO_TEST_[0-9a-f]{16}", title)
    e = manifest["elements"]

    def step(code, params, element=None):
        return {"step_no": 1, "keyword_code": code, "params": params, "element_id": element}

    preparation = copy.deepcopy(manifest["login_steps"]) + [
        step("INPUT", {"value": title}, e["query"]),
        step("CLICK", {}, e["search"]),
        step("WAIT", {"kind": "hidden"}, e["loading"]),
    ]
    prepare_id = save_case(client, manifest, f"精确清理查询 {title}", preparation)
    probe = client.call(
        "POST",
        f"/elements/{e['row_title']}/validate",
        {"preparation_case_id": prepare_id, "timeout_ms": 15000},
        str(uuid.uuid4()),
    )
    report = client.wait(probe["id"])
    result = report["probe_result"]
    if result and result["executed"] and result["match_count"] == 0:
        return {"success": True, "already_absent": True, "query_task_id": probe["id"], "title": title}
    if not result or not result["success"]:
        return {
            "success": False,
            "title": title,
            "query_task_id": probe["id"],
            "reason": "未观察到唯一可见目标；未扩大删除范围",
        }
    steps = preparation + [
        step("ASSERT", {"kind": "text_contains", "expected": title}, e["row_title"]),
        step("CLICK", {}, e["delete"]),
        step("ASSERT", {"kind": "text_contains", "expected": "是否确认删除公告编号为"}, e["confirmation"]),
        step("CLICK", {}, e["confirm"]),
        step("ASSERT", {"kind": "text_equals", "expected": "暂无数据"}, e["empty"]),
    ]
    case_id = save_case(client, manifest, f"精确清理本次记录 {title}", steps)
    task = client.task(manifest["project_id"], [case_id])
    clean_report = client.wait(task["id"])
    return {
        "success": clean_report["summary"]["conclusion"] == "PASS",
        "title": title,
        "query_task_id": probe["id"],
        "cleanup_task_id": task["id"],
        "report": clean_report,
    }


def verify_artifacts(client, report):
    results = []
    for case in report["cases"]:
        for step in case["steps"]:
            aid = step["artifact_id"]
            if step["status"] in {"PASS", "FAIL"}:
                assert step["screenshot_status"] == "CAPTURED", f"Screenshot unavailable at {step['step_no']}"
            if aid:
                response = client.session.get(BASE + f"/artifacts/{aid}", timeout=15)
                assert response.status_code == 200 and response.content.startswith(b"\x89PNG\r\n\x1a\n")
                results.append(
                    {
                        "artifact_id": aid,
                        "step_result_id": step["id"],
                        "bytes": len(response.content),
                        "sha256": hashlib.sha256(response.content).hexdigest(),
                        "authenticated_http": 200,
                    }
                )
    return results


def main(manifest_path=None):
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--runs", type=int, default=3, choices=range(0, 4), help="业务独立重复次数；0 仅验证诊断"
    )
    args = parser.parse_args()
    manifest = json.loads((manifest_path or ROOT / ".local/mvp2.json").read_text(encoding="utf-8"))
    data = (
        json.loads(EVIDENCE.read_text(encoding="utf-8"))
        if EVIDENCE.exists()
        else {"scope": "MVP-2 / authorized dedicated notices through UI", "runs": [], "diagnostics": []}
    )
    client = Client()
    for index in range(args.runs):
        task = client.task(manifest["project_id"], [manifest["case_id"]])
        original_snapshot = copy.deepcopy(task["snapshot"])
        duplicate = client.call("POST", f"/tasks/{task['id']}/submit", {})
        assert duplicate["id"] == task["id"] and duplicate["snapshot"] == original_snapshot
        report = client.wait(task["id"])
        case_run_id = original_snapshot["cases"][0]["case_run_id"]
        title = "AI_AUTO_TEST_" + case_run_id
        successful = report["task"]["status"] == "COMPLETED" and report["summary"]["conclusion"] == "PASS"
        result = {
            "verified_at": datetime.now(timezone.utc).isoformat(),
            "passed": successful,
            "title": title,
            "modified_title": title + "_EDIT",
            "report": report,
            "logs": client.all(f"/tasks/{task['id']}/logs"),
            "duplicate_submit_same_task": True,
        }
        data["runs"].append(result)
        save_evidence(data)
        if successful:
            result["artifacts"] = verify_artifacts(client, report)
            result["cleanup"] = {
                "success": True,
                "method": "same case exact UI deletion and repeated empty query assertions",
            }
        else:
            result["cleanup"] = cleanup(client, manifest, title)
        save_evidence(data)
        if not successful:
            failures = [
                f"step {s['step_no']}: {s['error_code']}"
                for c in report["cases"]
                for s in c["steps"]
                if s["status"] == "FAIL"
            ]
            raise RuntimeError(
                f"Task {task['id']} did not pass: {failures}; cleanup={result['cleanup']['success']}; evidence saved"
            )
        print(
            f"Real run {index + 1}/{args.runs}: task={task['id']}, {len(report['cases'][0]['steps'])} PASS, precise cleanup verified",
            flush=True,
        )
    for target, prep, expected in [
        ("query", manifest["preparation_case_id"], None),
        ("multiple", manifest["preparation_case_id"], "LOCATOR_NOT_UNIQUE"),
        ("missing", manifest["preparation_case_id"], "ELEMENT_NOT_FOUND"),
        ("query", manifest["preparation_failed_case_id"], "PREPARATION_FAILED"),
        ("query", None, "PREPARATION_REQUIRED"),
    ]:
        body = {"preparation_case_id": prep, "timeout_ms": 15000 if prep else 3000}
        key = str(uuid.uuid4())
        task = client.call("POST", f"/elements/{manifest['elements'][target]}/validate", body, key)
        duplicate = client.call("POST", f"/elements/{manifest['elements'][target]}/validate", body, key)
        assert duplicate["id"] == task["id"]
        report = client.wait(task["id"])
        probe = report["probe_result"]
        result = {
            "target": target,
            "expected_error_code": expected,
            "report": report,
            "idempotent_task_id": duplicate["id"],
            "passed": bool(probe and probe["error_code"] == expected),
        }
        data["diagnostics"].append(result)
        save_evidence(data)
        assert result["passed"], f"Diagnostic task {task['id']} unexpected outcome"
        if expected in {"PREPARATION_FAILED", "PREPARATION_REQUIRED"}:
            assert probe["executed"] is False and not probe["success"]
            assert probe["match_count"] is None and probe["visible"] is None
        if expected is None:
            assert probe["success"] and probe["match_count"] == 1 and probe["visible"] is True
        else:
            assert probe["screenshot_status"] == "CAPTURED"
        if probe["artifact_id"]:
            response = client.session.get(BASE + f"/artifacts/{probe['artifact_id']}", timeout=15)
            assert response.status_code == 200 and response.content.startswith(b"\x89PNG\r\n\x1a\n")
            result["probe_artifact"] = {
                "artifact_id": probe["artifact_id"],
                "bytes": len(response.content),
                "sha256": hashlib.sha256(response.content).hexdigest(),
                "authenticated_http": 200,
            }
        save_evidence(data)
        print(
            f"Real locator check: task={task['id']}, expected={expected or 'UNIQUE_VISIBLE'}, verified",
            flush=True,
        )
    data["latest_verified_at"] = datetime.now(timezone.utc).isoformat()
    save_evidence(data)


if __name__ == "__main__":
    main()
