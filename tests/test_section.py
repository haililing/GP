"""板块（section）：一条用例按业务阶段分组。

**为什么值得一组用例**：板块是"给人看的分类"，但它是**落库**的——
进步骤表、进冻结快照、进步骤结果。三个地方有一处没带上，表现分别是：

- 步骤表没带：编辑器分组正常，下一次打开就散了；
- 快照没带：执行正常，历史报告看不出"卡在哪个阶段"；
- 结果没带：报告回归成"第 23 步失败"，人得自己去数第 23 步属于哪个阶段。

还有一条只能靠校验守住的规则：**同一板块必须连续**。允许拆成两段的话，
"第 3 个板块失败"这句话就没有唯一含义。
"""

import secrets

from platform_app.models import StepResult, TaskCase, TestCase, TestCaseStep, db
from platform_app.validation import validate_steps


def _steps(*, contiguous: bool = True):
    # 连续：申请 申请 审批 审批；不连续：申请 审批 申请 审批（同一个板块被拆成两段）
    sections = ["申请", "申请", "审批", "审批"] if contiguous else ["申请", "审批", "申请", "审批"]
    return [
        {"step_no": index + 1, "keyword_code": "OPEN", "params": {"path": "/"}, "section": name}
        for index, name in enumerate(sections)
    ]


def test_non_contiguous_section_is_rejected(app, assets):
    pid = assets["project"]["id"]
    with app.app_context():
        from platform_app.errors import AppError

        try:
            validate_steps(_steps(contiguous=False), pid)
        except AppError as exc:
            assert "板块" in exc.message and "连续" in exc.message
        else:  # pragma: no cover - 走到这里就是校验漏了
            raise AssertionError("同一板块拆成两段没有被拒绝")


def test_section_survives_save_snapshot_and_results(client, assets, app):
    pid, case_id = assets["project"]["id"], assets["case"]["id"]
    saved = client.put(
        f"/api/v1/test-cases/{case_id}/steps", json={"steps": _steps()}, headers=assets["headers"]
    )
    assert saved.status_code == 200, saved.json

    with app.app_context():
        rows = db.session.scalars(
            db.select(TestCaseStep).where(TestCaseStep.case_id == case_id).order_by(TestCaseStep.step_no)
        ).all()
        assert [row.section for row in rows] == ["申请", "申请", "审批", "审批"]

    task = assets["call"](
        "POST",
        "/tasks",
        {"project_id": pid, "case_ids": [case_id]},
        201,
        {"Idempotency-Key": secrets.token_hex(16)},
    )
    assets["call"]("POST", f"/tasks/{task['id']}/submit", {}, 202)
    with app.app_context():
        task_case = db.session.scalar(db.select(TaskCase).where(TaskCase.task_id == task["id"]))
        frozen = [step.get("section") for step in task_case.snapshot["steps"]]
        assert frozen == ["申请", "申请", "审批", "审批"], "快照没带上板块，历史报告就分不了组"
        results = db.session.scalars(
            db.select(StepResult)
            .where(StepResult.task_id == task["id"])
            .order_by(StepResult.step_no)
        ).all()
        assert [row.section for row in results] == ["申请", "申请", "审批", "审批"]


def test_case_list_reports_structure(client, assets):
    """列表要能一眼看出"几个板块、多少步"——不显示结构等于让人逐条点进去数。"""
    pid, case_id = assets["project"]["id"], assets["case"]["id"]
    client.put(
        f"/api/v1/test-cases/{case_id}/steps", json={"steps": _steps()}, headers=assets["headers"]
    )
    items = client.get(f"/api/v1/test-cases?project_id={pid}", headers=assets["headers"]).json["data"][
        "items"
    ]
    row = next(item for item in items if item["id"] == case_id)
    assert row["step_count"] == 4
    assert [section["name"] for section in row["sections"]] == ["申请", "审批"]
    assert [section["steps"] for section in row["sections"]] == [2, 2]


def test_copy_case_keeps_write_flags(client, assets, app):
    """复制用例要连 mutates / 场景快照一起带上：漏了就不再走用例级恢复。"""
    pid, case_id = assets["project"]["id"], assets["case"]["id"]
    assets["call"](
        "PATCH",
        f"/test-cases/{case_id}",
        {
            "project_id": pid,
            "name": assets["case"]["name"],
            "description": "",
            "enabled": True,
            "mutates": True,
            "snapshot_code": "snapshot_v1",
        },
    )
    copy = assets["call"](
        "POST", f"/test-cases/{case_id}/copy", {"name": "copy_" + secrets.token_hex(3)}, 201
    )
    with app.app_context():
        row = db.session.get(TestCase, copy["id"])
        assert row.mutates is True
        assert row.snapshot_code == "snapshot_v1"


