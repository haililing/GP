"""用例级故障隔离：单条用例抛非 Fault 异常时，只让它自己 FAIL，不中断整批。"""

import uuid

from test_engine import fixture_site  # noqa: F401

from platform_app.models import CaseResult, StepResult, Task, db
from platform_app.worker.engine import Engine
from platform_app.worker.runtime import Worker


def test_case_level_exception_does_not_interrupt_batch(app, assets, monkeypatch):
    call = assets["call"]
    pid = assets["project"]["id"]
    element_id = assets["element"]["id"]

    def new_case(name, steps):
        case = call("POST", "/test-cases", {"project_id": pid, "name": name}, 201)
        for index, step in enumerate(steps, 1):
            step["step_no"] = index
        call("PUT", f"/test-cases/{case['id']}/steps", {"steps": steps})
        return case["id"]

    # 只做一次正常打开，不产生步骤级失败
    healthy = new_case(
        "healthy case",
        [
            {"keyword_code": "OPEN", "params": {"path": "/"}},
            {
                "keyword_code": "ASSERT",
                "element_id": element_id,
                "params": {"kind": "value_equals", "expected": ""},
            },
        ],
    )
    # 这条用例的断言参数带 BOOM 标记，monkeypatch 会在它执行时抛 RuntimeError
    exploding = new_case(
        "exploding case",
        [
            {"keyword_code": "OPEN", "params": {"path": "/"}},
            {
                "keyword_code": "ASSERT",
                "element_id": element_id,
                "params": {"kind": "value_equals", "expected": "BOOM"},
            },
            {"keyword_code": "CLICK", "element_id": element_id, "params": {}},
        ],
    )
    trailing = new_case(
        "trailing case",
        [
            {"keyword_code": "OPEN", "params": {"path": "/"}},
            {
                "keyword_code": "ASSERT",
                "element_id": element_id,
                "params": {"kind": "value_equals", "expected": ""},
            },
        ],
    )

    real_init = Engine.__init__
    built = {"count": 0}

    def patched_init(self, *args, **kwargs):
        # 步骤级已经有 except Exception 兜底，会先把异常转成步骤失败；
        # 只有发生在步骤循环之外的异常才会冒到用例级，这里让第 2 条用例构造执行器时炸掉。
        built["count"] += 1
        if built["count"] == 2:
            raise RuntimeError("模拟执行器构造失败")
        return real_init(self, *args, **kwargs)

    monkeypatch.setattr(Engine, "__init__", patched_init)

    task = call(
        "POST",
        "/tasks",
        {"project_id": pid, "case_ids": [healthy, exploding, trailing]},
        201,
        {"Idempotency-Key": str(uuid.uuid4())},
    )
    call("POST", f"/tasks/{task['id']}/submit", {}, 202)
    Worker(app).run(once=True)

    with app.app_context():
        row = db.session.get(Task, task["id"])
        # 关键断言：任务整体完成，不是 INTERRUPTED
        assert row.status == "COMPLETED", row.status
        cases = db.session.scalars(
            db.select(CaseResult).where(CaseResult.task_id == row.id).order_by(CaseResult.id)
        ).all()
        assert [c.status for c in cases] == ["PASS", "FAIL", "PASS"]

        broken = cases[1]
        assert broken.error_code == "CASE_EXECUTION_ERROR"
        assert "未预期异常" in (broken.message or "")
        steps = db.session.scalars(
            db.select(StepResult).where(StepResult.case_result_id == broken.id).order_by(StepResult.step_no)
        ).all()
        # 执行器没造出来，该用例所有步骤都收尾成 SKIPPED，不会永远停在 PENDING
        assert [step.status for step in steps] == ["SKIPPED", "SKIPPED", "SKIPPED"]
        assert all(step.error_code == "CASE_EXECUTION_ERROR" for step in steps)
        assert all(step.finished_at for step in steps)
        # 后面的用例照常跑完
        trailing_case = cases[2]
        trailing_steps = db.session.scalars(
            db.select(StepResult).where(StepResult.case_result_id == trailing_case.id).order_by(StepResult.step_no)
        ).all()
        assert [step.status for step in trailing_steps] == ["PASS", "PASS"]
