"""Live P1 acceptance. Target actions remain ordinary tasks in the independent Worker."""

import copy
import hashlib
import json
import secrets
import time
from datetime import datetime, timezone

from platform_app.contracts import StepInput
from platform_app.factory import ROOT
from .mvp2_client import BASE, Client
from . import verify_mvp2 as regression

PATH = ROOT / "docs/evidence/p1-live.json"


def save(data):
    serialized = json.dumps(data, ensure_ascii=False, indent=2)
    for path in [ROOT / ".local/credentials.json", ROOT / ".local/ruoyi.json"]:
        cfg = json.loads(path.read_text(encoding="utf-8"))
        passwords = [cfg["password"]] if "password" in cfg else [v["password"] for v in cfg.values()]
        assert all(password not in serialized for password in passwords)
    PATH.write_text(serialized, encoding="utf-8")


def seed(client):
    destination = ROOT / ".local/p1.json"
    if destination.exists():
        return json.loads(destination.read_text(encoding="utf-8"))
    source = json.loads((ROOT / ".local/mvp2.json").read_text(encoding="utf-8"))
    copy_case = client.call(
        "POST", f"/test-cases/{source['case_id']}/copy", {"name": "P1：复制与模板展开的完整公告业务链"}
    )
    rows = client.call("GET", f"/test-cases/{copy_case['id']}/steps")["steps"]
    steps = [{key: row[key] for key in StepInput.model_fields} for row in rows]
    template = client.call(
        "POST",
        "/step-templates",
        {
            "project_id": source["project_id"],
            "name": "P1：独立登录与公告导航",
            "description": "仅复制前六步，应用后步骤独立；不共享Cookie",
            "steps": steps[:6],
        },
    )
    remaining = copy.deepcopy(steps[6:])
    for no, row in enumerate(remaining, 1):
        row["step_no"] = no
    client.call("PUT", f"/test-cases/{copy_case['id']}/steps", {"steps": remaining})
    client.call(
        "POST", f"/step-templates/{template['id']}/apply", {"case_id": copy_case["id"], "insert_after": 0}
    )
    # Change source metadata; expanded independent steps keep their previous definition.
    client.call(
        "PATCH",
        f"/step-templates/{template['id']}",
        {
            "project_id": source["project_id"],
            "name": template["name"],
            "description": "源模板已独立维护；已展开用例不变",
            "enabled": True,
            "steps": steps[:6],
        },
    )
    observed = client.call("GET", f"/test-cases/{copy_case['id']}/steps")["steps"]
    assert [{key: row[key] for key in StepInput.model_fields} for row in observed] == steps
    slow_steps = copy.deepcopy(steps[:6]) + [
        StepInput(
            step_no=7, keyword_code="WAIT", params={"kind": "fixed", "duration_ms": 10000}, timeout_ms=12000
        ).model_dump(),
        StepInput(
            step_no=8,
            keyword_code="ASSERT",
            element_id=source["elements"]["query"],
            params={"kind": "visible"},
        ).model_dump(),
    ]
    slow = client.call(
        "POST", "/test-cases", {"project_id": source["project_id"], "name": "P1：只读登录导航与取消等待"}
    )
    client.call("PUT", f"/test-cases/{slow['id']}/steps", {"steps": slow_steps})
    result = {
        **source,
        "source_case_id": source["case_id"],
        "case_id": copy_case["id"],
        "template_id": template["id"],
        "cancellation_case_id": slow["id"],
    }
    destination.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    return result


def wait_step(client, task_id, number):
    deadline = time.monotonic() + 35
    while time.monotonic() < deadline:
        task = client.call("GET", f"/tasks/{task_id}")
        current = task["progress"]["current_step"]
        if current and current["step_no"] == number:
            return task
        if task["status"] in {"COMPLETED", "FAILED", "INTERRUPTED", "CANCELLED"}:
            raise RuntimeError("取消前任务已提前结束，请检查保留报告")
        time.sleep(0.1)
    raise RuntimeError("未在预算内到达取消观察步骤")


def main():
    client, admin = Client(), Client("admin")
    manifest = seed(client)
    evidence = json.loads(PATH.read_text(encoding="utf-8")) if PATH.exists() else {"attempts": []}
    run = {
        "verified_at": datetime.now(timezone.utc).isoformat(),
        "checks": [],
        "passed": False,
        "source_case_id": manifest["source_case_id"],
        "expanded_case_id": manifest["case_id"],
        "template_id": manifest["template_id"],
    }
    evidence["attempts"].append(run)
    save(evidence)
    running = client.task(manifest["project_id"], [manifest["cancellation_case_id"]])
    wait_step(client, running["id"], 7)
    queued = client.task(manifest["project_id"], [manifest["cancellation_case_id"]])
    assert queued["status"] == "QUEUED"
    cancelled = admin.call("POST", f"/tasks/{queued['id']}/cancel", {"reason": "P1专用只读排队任务取消验证"})
    assert cancelled["status"] == "CANCELLED"
    before = client.call("GET", f"/tasks/{running['id']}")
    started = time.monotonic()
    requested = admin.call(
        "POST", f"/tasks/{running['id']}/cancel", {"reason": "P1专用只读运行任务停止后续步骤"}
    )
    assert requested["progress"]["cancel_pending"]
    report = client.wait(running["id"])
    run.update(
        {
            "cancel_requested": requested,
            "running_before_cancel": before,
            "cancel_report": report,
            "queued_cancel": cancelled,
            "response_seconds": round(time.monotonic() - started, 3),
        }
    )
    save(evidence)
    assert report["task"]["status"] == "CANCELLED"
    steps = report["cases"][0]["steps"]
    assert all(row["status"] == "PASS" for row in steps[:6])
    assert steps[6]["status"] == steps[7]["status"] == "SKIPPED" and steps[7]["started_at"] is None
    aid = steps[6]["artifact_id"]
    assert aid and steps[6]["screenshot_status"] == "CAPTURED"
    artifact = client.session.get(BASE + f"/artifacts/{aid}", timeout=10)
    assert artifact.status_code == 200 and artifact.content.startswith(b"\x89PNG")
    run["cancel_screenshot"] = {
        "artifact_id": aid,
        "sha256": hashlib.sha256(artifact.content).hexdigest(),
        "bytes": len(artifact.content),
    }
    run["checks"] += [
        "实际RuoYi只读准备后取消运行任务",
        "等待任务未执行即取消",
        "已完成六步保留PASS",
        "当前WAIT与后续断言SKIPPED",
        "授权接口读取取消现场截图",
    ]
    # An actual following task proves the queue remains usable after context/browser cleanup.
    follow = client.task(manifest["project_id"], [manifest["preparation_case_id"]])
    follow_report = client.wait(follow["id"])
    assert follow_report["summary"]["conclusion"] == "PASS"
    run["following_task"] = follow_report
    filtered = admin.call(
        "GET",
        f"/tasks?project_id={manifest['project_id']}&task_id={running['id']}&case_id={manifest['cancellation_case_id']}&status=CANCELLED&result_status=SKIPPED&exceptional=true",
    )
    assert filtered["total"] == 1
    run["filtered_task_ids"] = [row["id"] for row in filtered["items"]]
    run["system_logs"] = admin.call("GET", f"/system-logs?task_id={running['id']}")
    assert any(row["event"] == "TASK_CANCEL_REQUESTED" for row in run["system_logs"]["items"])
    run["checks"] += [
        "取消后同Worker继续下一独立任务",
        "组合历史筛选命中原任务",
        "全局日志关联管理请求和真实Worker收尾",
    ]
    # Only a fresh platform verification account is managed; existing accounts and RuoYi roles stay untouched.
    name, password, replacement = (
        "p1_live_" + secrets.token_hex(6),
        secrets.token_urlsafe(18),
        secrets.token_urlsafe(20),
    )
    user = admin.call("POST", "/users", {"username": name, "password": password, "role": "tester"})
    uid = user["id"]
    try:
        login = client.session.post(
            BASE + "/auth/login", json={"username": name, "password": password}, timeout=10
        )
        assert login.status_code == 200
        token = login.json()["data"]["access_token"]
        assert (
            client.session.get(
                BASE + "/users", headers={"Authorization": "Bearer " + token}, timeout=10
            ).status_code
            == 403
        )
        admin.call("POST", f"/users/{uid}/reset-password", {"password": replacement})
        assert (
            client.session.get(
                BASE + "/auth/me", headers={"Authorization": "Bearer " + token}, timeout=10
            ).status_code
            == 401
        )
        assert (
            client.session.post(
                BASE + "/auth/login", json={"username": name, "password": password}, timeout=10
            ).status_code
            == 401
        )
        assert (
            client.session.post(
                BASE + "/auth/login", json={"username": name, "password": replacement}, timeout=10
            ).status_code
            == 200
        )
        run["managed_user_id"] = uid
        run["checks"] += [
            "仅新建平台验证用户新增与重置",
            "旧访问会话即时撤销",
            "旧密码失效新密码成功",
            "测试人员不能调用管理API",
        ]
    finally:
        admin.call("PATCH", f"/users/{uid}", {"username": name, "role": "tester", "enabled": False})
    run["passed"] = True
    save(evidence)
    print(
        f"P1 live acceptance: {len(run['checks'])} checks; running={running['id']}, queued={queued['id']}, following={follow['id']}; PASS",
        flush=True,
    )
    regression.EVIDENCE = ROOT / "docs/evidence/ruoyi-p1-regression.json"
    regression.main(ROOT / ".local/p1.json")


if __name__ == "__main__":
    main()
