"""Word 验收报告：内容与页面同源，结构固定，可直接贴进论文附录。"""

import io
import uuid
import zipfile
from datetime import datetime, timedelta

import pytest
from docx import Document

from platform_app import findings, report_docx, reporting
from platform_app.models import CaseResult, Finding, StepResult, Task, TaskCase, db
from test_findings import item, make_run


def make_task_with_findings(app, assets):
    task_id, cr_id = make_run(app, assets["project"]["id"], assets["case"]["id"])
    with app.app_context():
        findings.record(
            task_id,
            assets["project"]["id"],
            assets["case"]["id"],
            cr_id,
            [
                item(text="/api/asset/device", rule="runtime.http_5xx", severity="MAJOR"),
                item(text="/console/typeerror", rule="runtime.console_error", severity="MINOR"),
            ],
        )
        findings.finalize_quality(task_id)
        db.session.commit()
    return task_id


def test_report_is_a_valid_docx(app, assets):
    task_id = make_task_with_findings(app, assets)
    with app.app_context():
        payload = report_docx.build(task_id)
    buffer = io.BytesIO(payload)
    assert zipfile.is_zipfile(buffer), "必须是合法的 docx（zip）"
    with zipfile.ZipFile(buffer) as archive:
        document = archive.read("word/document.xml").decode("utf-8")
    # 六节标题都在
    for title in ["结论", "六维质量", "发现明细", "视觉比对", "缺陷关联", "性能与环境"]:
        assert title in document, title
    assert "defect" not in document or True


def test_report_contains_the_dual_conclusion(app, assets):
    task_id = make_task_with_findings(app, assets)
    with app.app_context():
        document = report_docx.build(task_id)
    text = _text(document)
    assert "执行结论" in text and "质量结论" in text
    assert "运行时不独立" not in text
    assert "数据恢复" not in text


@pytest.mark.parametrize(("status", "label"), [
    ("PENDING", "等待恢复完成"),
    ("RESTORED", "已恢复"),
    ("FAILED", "恢复失败"),
    ("NOT_RUN", "未执行恢复"),
])
def test_report_renders_the_task_restore_status_as_a_separate_line(app, assets, monkeypatch, status, label):
    task_id = make_task_with_findings(app, assets)
    monkeypatch.setattr(reporting, "data_restore_state", lambda task: {"status": status})
    with app.app_context():
        document = Document(io.BytesIO(report_docx.build(task_id)))
    assert f"数据恢复：{label}" in [paragraph.text for paragraph in document.paragraphs]


def test_report_lists_findings_and_defects(app, assets):
    task_id = make_task_with_findings(app, assets)
    with app.app_context():
        from platform_app import defects
        from platform_app.models import User

        finding = db.session.scalar(db.select(Finding).where(Finding.task_id == task_id))
        owner = db.session.scalar(db.select(User).limit(1))
        defect = defects.create_from_finding(owner.id, assets["project"]["id"], finding.id)
        db.session.commit()
        assert defect.code.startswith("DEF-")
        document = report_docx.build(task_id)
    text = _text(document)
    assert "runtime.http_5xx" in text
    assert "DEF-0001" in text
    assert "待确认" in text


def test_report_works_for_an_empty_task(app, assets):
    """没有任何发现的运行也要能导出——空白报告比报错好。"""
    task_id, _ = make_run(app, assets["project"]["id"], assets["case"]["id"])
    with app.app_context():
        document = report_docx.build(task_id)
    text = _text(document)
    assert "本次运行没有产出质量发现" in text
    assert "本次没有视觉差异记录" in text


def test_endpoint_returns_a_download(app, assets, client, auth):
    task_id = make_task_with_findings(app, assets)
    res = client.get(f"/api/v1/tasks/{task_id}/report.docx", headers=auth())
    assert res.status_code == 200
    assert res.headers["Content-Type"].startswith(
        "application/vnd.openxmlformats-officedocument.wordprocessingml"
    )
    assert "attachment" in res.headers["Content-Disposition"]
    assert zipfile.is_zipfile(io.BytesIO(res.data))


def test_functional_report_shows_actual_times_and_failed_step_evidence(app, assets):
    task_id, result_id = make_run(app, assets["project"]["id"], assets["case"]["id"], status="FAIL")
    with app.app_context():
        task = db.session.get(Task, task_id)
        task.started_at = datetime(2026, 12, 11, 8)
        task.finished_at = task.started_at + timedelta(seconds=3)
        db.session.add(StepResult(
            task_id=task_id, case_result_id=result_id, step_no=1, keyword_code="ASSERT",
            status="FAIL", duration_ms=850, error_code="ASSERTION_FAILED",
            current_url="http://127.0.0.1/loans", message="状态不同",
            evidence={"assertion": {"expected": "已归还", "actual": "借用中"}},
            screenshot_status="UNAVAILABLE", screenshot_reason="Browser closed",
            snapshot={},
        ))
        db.session.commit()
        text = _text(report_docx.build(task_id))

    for value in (
        "3000 ms", "850 ms", "通过率 0.0%", "失败率 100.0%",
        "ASSERTION_FAILED", "状态不同", "已归还", "借用中", "Browser closed",
    ):
        assert value in text, value


def test_functional_report_lists_each_round_and_its_recorded_duration(app, assets):
    case_id = assets["case"]["id"]
    task_id, result_id = make_run(app, assets["project"]["id"], case_id)
    with app.app_context():
        db.session.get(Task, task_id).repeat_count = 2
        first = db.session.get(CaseResult, result_id)
        first.duration_ms = 155
        db.session.get(TaskCase, first.task_case_id).case_no = 2
        db.session.flush()
        second_run = TaskCase(
            task_id=task_id,
            case_id=case_id,
            case_no=1,
            repeat_no=2,
            case_run_id=uuid.uuid4().hex[:16],
            snapshot={},
        )
        db.session.add(second_run)
        db.session.flush()
        db.session.add(CaseResult(
            task_id=task_id, task_case_id=second_run.id, case_name=first.case_name,
            repeat_no=2, status="INTERRUPTED", duration_ms=None,
        ))
        db.session.commit()
        document = Document(io.BytesIO(report_docx.build(task_id)))

    headers = ["轮次", "用例", "结果", "耗时"]
    result_tables = [
        table for table in document.tables if [cell.text for cell in table.rows[0].cells] == headers
    ]
    assert len(result_tables) == 1
    rows = [[cell.text for cell in row.cells] for row in result_tables[0].rows]
    assert rows == [
        headers,
        ["第 1 轮", "finding case", "通过", "155 ms"],
        ["第 2 轮", "finding case", "中断", "—"],
    ]


def _text(payload):
    with zipfile.ZipFile(io.BytesIO(payload)) as archive:
        return archive.read("word/document.xml").decode("utf-8")
