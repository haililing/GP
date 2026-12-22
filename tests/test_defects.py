"""缺陷闭环：立项、状态机、回归自动验证。

这里最重要的一条断言是 `test_auto_verify_after_rerun`：
"修好了没有"不由人点，而由**下一次跑完的任务**回答。
"""

import uuid

import pytest

from platform_app import defects, findings
from platform_app.errors import AppError
from platform_app.models import Defect, Finding, Project, Task, TestCase, User, db
from test_findings import item, make_run


@pytest.fixture
def project(app):
    with app.app_context():
        owner = db.session.scalar(db.select(User).limit(1))
        row = Project(owner_id=owner.id, name="defect verification")
        db.session.add(row)
        db.session.commit()
        return row.id


@pytest.fixture
def case_id(app, project):
    with app.app_context():
        row = TestCase(project_id=project, name="defect case")
        db.session.add(row)
        db.session.commit()
        return row.id


def finding_with_task(app, project_id, case_id, text="/asset/device"):
    task_id, cr_id = make_run(app, project_id, case_id)
    with app.app_context():
        findings.record(task_id, project_id, case_id, cr_id, [item(text=text)])
        findings.finalize_quality(task_id)
        db.session.commit()
        return db.session.scalar(db.select(Finding).where(Finding.task_id == task_id)).id


def test_create_copies_fingerprint_and_links_finding(app, project, case_id):
    finding_id = finding_with_task(app, project, case_id)
    with app.app_context():
        row = defects.create_from_finding(
            db.session.scalar(db.select(User).limit(1)).id, project, finding_id, description="看这里"
        )
        db.session.commit()
        finding = db.session.get(Finding, finding_id)
        assert row.code == "DEF-0001"
        assert row.fingerprint == finding.fingerprint
        assert row.dimension == "RUNTIME" and row.severity == "MAJOR"
        assert row.status == "NEW"
        assert finding.defect_id == row.id


def test_second_defect_for_same_fingerprint_is_refused(app, project, case_id):
    finding_id = finding_with_task(app, project, case_id)
    with app.app_context():
        owner = db.session.scalar(db.select(User).limit(1)).id
        defects.create_from_finding(owner, project, finding_id)
        db.session.commit()
        with pytest.raises(AppError) as error:
            defects.create_from_finding(owner, project, finding_id)
        assert error.value.code == "DEFECT_EXISTS"


def test_resolved_finding_cannot_be_a_source(app, project, case_id):
    first = finding_with_task(app, project, case_id)
    second, _ = make_run(app, project, case_id)
    with app.app_context():
        # 第二轮让问题消失，第一轮的指纹会被判成 FIXED
        findings.finalize_quality(second)
        db.session.commit()
        owner = db.session.scalar(db.select(User).limit(1)).id
        with pytest.raises(AppError) as error:
            defects.create_from_finding(owner, project, first)
        assert error.value.code == "FINDING_RESOLVED"


def test_transitions_follow_the_state_machine(app, project, case_id):
    finding_id = finding_with_task(app, project, case_id)
    with app.app_context():
        row = defects.create_from_finding(
            db.session.scalar(db.select(User).limit(1)).id, project, finding_id
        )
        db.session.commit()
        with pytest.raises(AppError) as error:
            defects.transition(row.id, "FIXED")  # NEW 不能直接到 FIXED
        assert error.value.code == "DEFECT_TRANSITION"

        defects.transition(row.id, "CONFIRMED")
        assert row.confirmed_at is not None
        defects.transition(row.id, "FIXING")
        defects.transition(row.id, "FIXED")
        assert row.fixed_at is not None
        db.session.commit()
        assert db.session.get(Defect, row.id).status == "FIXED"


def test_auto_verify_needs_the_case_to_have_run(app, project, case_id):
    """没跑到它就没有证据：别的用例跑绿了不算"这个缺陷修好了"。"""
    finding_id = finding_with_task(app, project, case_id)
    with app.app_context():
        owner = db.session.scalar(db.select(User).limit(1)).id
        row = defects.create_from_finding(owner, project, finding_id)
        db.session.commit()
        for status in ("CONFIRMED", "FIXING", "FIXED"):
            defects.transition(row.id, status)
        db.session.commit()

        other_case = TestCase(project_id=project, name="另一个用例")
        db.session.add(other_case)
        db.session.commit()
        other, _ = make_run(app, project, other_case.id)
        db.session.commit()
        assert defects.auto_verify(other) == []
        assert db.session.get(Defect, row.id).status == "FIXED"


def test_auto_verify_only_after_a_completed_run(app, project, case_id):
    finding_id = finding_with_task(app, project, case_id)
    with app.app_context():
        owner = db.session.scalar(db.select(User).limit(1)).id
        row = defects.create_from_finding(owner, project, finding_id)
        db.session.commit()
        for status in ("CONFIRMED", "FIXING", "FIXED"):
            defects.transition(row.id, status)
        db.session.commit()

        # 造一次"问题消失"的任务
        rerun, _ = make_run(app, project, case_id)
        findings.finalize_quality(rerun)
        db.session.commit()
        verified = defects.auto_verify(rerun)
        db.session.commit()
        assert [d.code for d in verified] == ["DEF-0001"]
        again = db.session.get(Defect, row.id)
        assert again.status == "VERIFIED"
        assert again.verified_task_id == rerun
        assert again.verified_at is not None


def test_auto_verify_skips_when_the_issue_is_still_there(app, project, case_id):
    finding_id = finding_with_task(app, project, case_id)
    with app.app_context():
        owner = db.session.scalar(db.select(User).limit(1)).id
        row = defects.create_from_finding(owner, project, finding_id)
        db.session.commit()
        for status in ("CONFIRMED", "FIXING", "FIXED"):
            defects.transition(row.id, status)
        db.session.commit()

        rerun, cr = make_run(app, project, case_id)
        findings.record(rerun, project, case_id, cr, [item()])  # 问题还在
        findings.finalize_quality(rerun)
        db.session.commit()
        assert defects.auto_verify(rerun) == []
        assert db.session.get(Defect, row.id).status == "FIXED"


def test_interrupted_run_cannot_verify(app, project, case_id):
    """中断的任务没跑完，不能拿它当"修好了"的证据。"""
    with app.app_context():
        owner = db.session.scalar(db.select(User).limit(1)).id
        task = Task(
            project_id=project,
            created_by=owner,
            operation="CREATE_TEST_RUN",
            idempotency_key=uuid.uuid4().hex,
            request_hash="0" * 64,
            case_ids=[],
            status="INTERRUPTED",
        )
        db.session.add(task)
        db.session.commit()
        assert defects.auto_verify(task.id) == []


def test_summary_counts_open_by_state(app, project, case_id):
    finding_id = finding_with_task(app, project, case_id)
    with app.app_context():
        owner = db.session.scalar(db.select(User).limit(1)).id
        row = defects.create_from_finding(owner, project, finding_id)
        db.session.commit()
        counts = defects.summary(project)
        assert counts["NEW"] == 1 and counts["open"] == 1
        defects.transition(row.id, "CONFIRMED")
        db.session.commit()
        assert defects.summary(project)["CONFIRMED"] == 1
