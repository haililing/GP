"""P5.5：恢复策略选择。"""

import secrets

import pytest


def submit(assets, case_ids):
    call = assets["call"]
    task = call(
        "POST", "/tasks",
        {"project_id": assets["project"]["id"], "case_ids": case_ids},
        201, {"Idempotency-Key": secrets.token_hex(16)},
    )
    return call("POST", f"/tasks/{task['id']}/submit", {}, 202)


def test_mutating_case_switches_to_case_level_restore(assets, app):
    from platform_app.models import Task, db

    call, case = assets["call"], assets["case"]
    call("PATCH", f"/test-cases/{case['id']}", {
        "project_id": assets["project"]["id"], "name": case["name"], "description": "",
        "requires": [], "mutates": True, "enabled": True})
    call("PUT", f"/test-cases/{case['id']}/steps",
         {"steps": [{"step_no": 1, "keyword_code": "OPEN", "params": {"path": "/"}}]})
    task = submit(assets, [case["id"]])
    with app.app_context():
        snapshot = db.session.get(Task, task["id"]).snapshot
    policy = snapshot["restore_policy"]
    assert policy["mode"] == "case"
    assert case["id"] in policy["mutating_case_ids"]


def test_dependency_chain_forces_task_level(assets, app):
    from platform_app.models import Task, db

    call, project, case = assets["call"], assets["project"], assets["case"]
    call("PATCH", f"/test-cases/{case['id']}", {
        "project_id": project["id"], "name": case["name"], "description": "",
        "requires": [], "mutates": True, "enabled": True})
    call("PUT", f"/test-cases/{case['id']}/steps",
         {"steps": [{"step_no": 1, "keyword_code": "OPEN", "params": {"path": "/"}}]})
    follower = call("POST", "/test-cases", {"project_id": project["id"], "name": "跟随者"}, 201)
    call("PUT", f"/test-cases/{follower['id']}/steps",
         {"steps": [{"step_no": 1, "keyword_code": "OPEN", "params": {"path": "/"}}]})
    call("PUT", f"/test-cases/{follower['id']}/dependencies", {"depends_on": [case["id"]]})
    task = submit(assets, [case["id"], follower["id"]])
    with app.app_context():
        policy = db.session.get(Task, task["id"]).snapshot["restore_policy"]
    assert policy["mode"] == "task"
    assert policy["blocked_by_dependencies"] is True


def test_readonly_batch_stays_task_level(assets, app):
    from platform_app.models import Task, db

    call, case = assets["call"], assets["case"]
    call("PATCH", f"/test-cases/{case['id']}", {
        "project_id": assets["project"]["id"], "name": case["name"], "description": "",
        "requires": [], "mutates": False, "enabled": True})
    call("PUT", f"/test-cases/{case['id']}/steps",
         {"steps": [{"step_no": 1, "keyword_code": "OPEN", "params": {"path": "/"}}]})
    task = submit(assets, [case["id"]])
    with app.app_context():
        policy = db.session.get(Task, task["id"]).snapshot["restore_policy"]
    assert policy["mode"] == "task"
    assert policy["mutating_case_ids"] == []


def test_restore_after_task_freezes_task_mode_without_scenario(assets, app):
    """新策略：用例写了 mutates/snapshot_code 也不换起点、不逐条恢复。"""
    from platform_app.models import Task, db

    call, project, case = assets["call"], assets["project"], assets["case"]
    call("PATCH", f"/test-cases/{case['id']}", {
        "project_id": project["id"], "name": case["name"], "description": "",
        "requires": [], "mutates": True, "snapshot_code": "snapshot_after_login", "enabled": True})
    call("PUT", f"/test-cases/{case['id']}/steps",
         {"steps": [{"step_no": 1, "keyword_code": "OPEN", "params": {"path": "/"}}]})
    task = call(
        "POST", "/tasks",
        {"project_id": project["id"], "case_ids": [case["id"]], "restore_after_task": True},
        201, {"Idempotency-Key": secrets.token_hex(16)},
    )
    call("POST", f"/tasks/{task['id']}/submit", {}, 202)
    with app.app_context():
        row = db.session.get(Task, task["id"])
        assert row.matrix["restore_after_task"] is True
        policy = row.snapshot["restore_policy"]
    assert policy["mode"] == "task"
    assert policy["scenario"] is None
    assert policy["baseline"] is None
    assert policy["restore_after_task"] is True
    # 仍记录哪些用例会写数据，但 mode=task 已经决定不在用例之间恢复。
    assert policy["mutating_case_ids"] == [case["id"]]


def test_restore_flag_default_keeps_legacy_idempotency_fingerprint(assets):
    """新增字段默认 False 时，历史请求的幂等指纹必须一模一样。"""
    from platform_app.contracts import TaskInput
    from platform_app.task_service import idempotent_body
    from platform_app.validation import canonical_hash

    project_id, case_id = assets["project"]["id"], assets["case"]["id"]
    assets["call"]("PUT", f"/test-cases/{case_id}/steps",
                   {"steps": [{"step_no": 1, "keyword_code": "OPEN", "params": {"path": "/"}}]})
    legacy = {
        "project_id": project_id, "repeat": 1, "case_ids": [case_id], "suite_id": None,
        "environment_code": None, "viewports": ["1440x900"],
    }
    defaulted = TaskInput(project_id=project_id, case_ids=[case_id]).model_dump()
    assert defaulted["restore_after_task"] is False
    assert canonical_hash(idempotent_body(defaulted)) == canonical_hash(legacy)

    key = secrets.token_hex(16)
    first = assets["call"](
        "POST", "/tasks", {"project_id": project_id, "case_ids": [case_id]}, 201,
        {"Idempotency-Key": key},
    )
    replay = assets["call"](
        "POST", "/tasks",
        {"project_id": project_id, "case_ids": [case_id], "restore_after_task": False}, 201,
        {"Idempotency-Key": key},
    )
    assert replay["id"] == first["id"]
    assets["call"](
        "POST", "/tasks",
        {"project_id": project_id, "case_ids": [case_id], "restore_after_task": True}, 409,
        {"Idempotency-Key": key},
    )


def test_restore_after_task_without_managed_environment_stops_before_steps(assets, app):
    """池子里一台环境都没有时，不能退回快照地址继续跑。"""
    from platform_app.models import Environment, EnvironmentLease, db
    from test_mvp2 import run_worker

    call, project, case = assets["call"], assets["project"], assets["case"]
    call("PUT", f"/test-cases/{case['id']}/steps",
         {"steps": [{"step_no": 1, "keyword_code": "OPEN", "params": {"path": "/"}}]})
    with app.app_context():
        db.session.execute(db.delete(EnvironmentLease))
        db.session.execute(db.delete(Environment))
        db.session.commit()
    task = call(
        "POST", "/tasks",
        {"project_id": project["id"], "case_ids": [case["id"]], "restore_after_task": True},
        201, {"Idempotency-Key": secrets.token_hex(16)},
    )
    call("POST", f"/tasks/{task['id']}/submit", {}, 202)
    run_worker(app)
    detail = call("GET", f"/tasks/{task['id']}")
    assert detail["status"] == "FAILED"
    assert detail["error_code"] == "ENV_UNAVAILABLE"
    report = call("GET", f"/tasks/{task['id']}/results")
    assert all(
        step["started_at"] is None and step["status"] == "SKIPPED"
        for row in report["cases"] for step in row["steps"]
    )
    # 没有租约 = 从未进入归还恢复流程，不能报 PENDING。
    assert report["data_restore"] == {"status": "NOT_RUN"}


def fake_restore(env, snapshot):
    return {"total_ms": 7, "fingerprint": "fp-" + env.code}


def restore_task(assets, *, enabled=True):
    """建一个已提交的整任务恢复任务，策略在 submit 时冻结。"""
    call, project, case = assets["call"], assets["project"], assets["case"]
    call("PUT", f"/test-cases/{case['id']}/steps",
         {"steps": [{"step_no": 1, "keyword_code": "OPEN", "params": {"path": "/"}}]})
    payload = {"project_id": project["id"], "case_ids": [case["id"]]}
    if enabled:
        payload["restore_after_task"] = True
    task = call("POST", "/tasks", payload, 201,
                {"Idempotency-Key": secrets.token_hex(16)})
    call("POST", f"/tasks/{task['id']}/submit", {}, 202)
    return task


def end_task(app, task_id, status="COMPLETED"):
    from platform_app.models import Task, db
    from platform_app.task_service import db_now

    with app.app_context():
        row = db.session.get(Task, task_id)
        row.status = status
        row.finished_at = db_now()
        db.session.commit()


@pytest.fixture
def restore_env(app):
    from platform_app import env_service
    from platform_app.models import Environment, EnvironmentLease, db

    with app.app_context():
        code = "rs_" + secrets.token_hex(4)
        env_service.register_environment(
            code, "db_" + code, 9, "http://127.0.0.1:1", "http://127.0.0.1:2",
            r"D:\tmp\uploads", "snapshot_test",
        )
    yield code
    with app.app_context():
        env = db.session.scalar(db.select(Environment).where(Environment.code == code))
        if env is not None:
            db.session.execute(
                db.delete(EnvironmentLease).where(EnvironmentLease.environment_id == env.id)
            )
            db.session.delete(env)
            db.session.commit()


def acquire_for(task_id, code):
    from platform_app import env_service

    return env_service.acquire(
        task_id=task_id, env_code=code, restore_fn=fake_restore,
        health_fn=lambda env: True,
    )


def test_data_restore_pending_after_task_ends_but_lease_not_released(assets, app, restore_env):
    # 任务行已结束，但租约还没归还（Worker 死在 finally 之前）：仍然是 PENDING。
    task = restore_task(assets)
    with app.app_context():
        acquire_for(task["id"], restore_env)
    end_task(app, task["id"])

    report = assets["call"]("GET", f"/tasks/{task['id']}/results")
    assert report["data_restore"] == {"status": "PENDING"}


def test_data_restore_restored_after_lease_release(assets, app, restore_env):
    from platform_app import env_service

    task = restore_task(assets)
    with app.app_context():
        lease_id = acquire_for(task["id"], restore_env)
        assert env_service.release(lease_id, restore_fn=fake_restore) is True
    end_task(app, task["id"])

    report = assets["call"]("GET", f"/tasks/{task['id']}/results")
    # 租用成功时 result 就已经是 OK；这里必须是"已归还 + 归还后恢复成功"。
    assert report["data_restore"] == {"status": "RESTORED"}
    from test_mvp2 import validate_report

    validate_report(report)


def test_data_restore_failed_when_release_restore_fails(assets, app, restore_env):
    from platform_app import env_service

    def broken(env, snapshot):
        raise RuntimeError("release restore failed")

    task = restore_task(assets)
    with app.app_context():
        lease_id = acquire_for(task["id"], restore_env)
        assert env_service.release(lease_id, restore_fn=broken) is True
    end_task(app, task["id"])

    report = assets["call"]("GET", f"/tasks/{task['id']}/results")
    assert report["data_restore"] == {
        "status": "FAILED", "error_code": "RELEASE_RESTORE_FAILED",
    }


def test_data_restore_not_run_when_acquire_failed_before_lease_ready(assets, app, restore_env):
    from platform_app import env_service

    def broken(env, snapshot):
        raise RuntimeError("acquire restore failed")

    task = restore_task(assets)
    with app.app_context():
        with pytest.raises(RuntimeError):
            env_service.acquire(
                task_id=task["id"], env_code=restore_env, restore_fn=broken,
                health_fn=lambda env: True,
            )
    end_task(app, task["id"], "FAILED")

    report = assets["call"]("GET", f"/tasks/{task['id']}/results")
    # 租约写过 released_at，但 ready_at 为空：属于"没租到"，不是归还失败。
    assert report["data_restore"] == {"status": "NOT_RUN"}


def test_data_restore_not_run_when_health_check_fails(assets, app, restore_env):
    from platform_app import env_service

    task = restore_task(assets)
    with app.app_context():
        with pytest.raises(RuntimeError):
            env_service.acquire(
                task_id=task["id"], env_code=restore_env, restore_fn=fake_restore,
                health_fn=lambda env: False,
            )
    end_task(app, task["id"], "FAILED")

    report = assets["call"]("GET", f"/tasks/{task['id']}/results")
    # 恢复成功但健康检查失败：环境没交到执行器手里，不属于"归还后恢复失败"。
    assert report["data_restore"] == {"status": "NOT_RUN"}


def test_data_restore_null_for_task_without_restore_policy(assets):
    task = restore_task(assets, enabled=False)
    report = assets["call"]("GET", f"/tasks/{task['id']}/results")
    assert report["data_restore"] is None
