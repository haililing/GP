"""统一发现的写入、三态与门禁。这些断言同时是模型定义的可执行版本。"""

import uuid

import pytest

from platform_app.findings import (
    digest_text,
    finalize_quality,
    fingerprint,
    gate_for,
    inspector_config,
    record,
    task_counts,
)
from platform_app.models import CaseResult, Finding, Project, Task, TaskCase, TestCase, User, db
from platform_app.worker.recorder import Recorder


def item(text="/asset/device", severity="MAJOR", rule="runtime.pageerror", dimension="RUNTIME"):
    return {
        "dimension": dimension,
        "rule_id": rule,
        "severity": severity,
        "target_key": f"{text}#{digest_text('boom 42')}",
        "title": "boom 42",
        "detail": {"text": "boom 42"},
    }


@pytest.fixture
def project(app):
    with app.app_context():
        owner = db.session.scalar(db.select(User).limit(1))
        row = Project(owner_id=owner.id, name="finding verification")
        db.session.add(row)
        db.session.commit()
        return row.id


@pytest.fixture
def case_id(app, project):
    with app.app_context():
        row = TestCase(project_id=project, name="finding case")
        db.session.add(row)
        db.session.commit()
        return row.id


def make_run(app, project_id, case_id, status="PASS"):
    """建一个已跑完的任务与一条用例结果，返回 (task_id, case_result_id)。"""
    with app.app_context():
        owner = db.session.scalar(db.select(User).limit(1))
        task = Task(
            project_id=project_id,
            created_by=owner.id,
            operation="CREATE_TEST_RUN",
            idempotency_key=uuid.uuid4().hex,
            request_hash="0" * 64,
            kind="TEST_RUN",
            status="COMPLETED",
            case_ids=[case_id],
            snapshot={"version": 1},
        )
        db.session.add(task)
        db.session.flush()
        task_case = TaskCase(
            task_id=task.id,
            case_id=case_id,
            case_no=1,
            case_run_id=uuid.uuid4().hex[:16],
            snapshot={},
        )
        db.session.add(task_case)
        db.session.flush()
        result = CaseResult(
            task_id=task.id,
            task_case_id=task_case.id,
            case_name="finding case",
            status=status,
        )
        db.session.add(result)
        db.session.commit()
        return task.id, result.id


def test_digest_ignores_volatile_parts():
    assert digest_text("Cannot read property 42 of undefined") == digest_text(
        "Cannot read property 77 of undefined"
    )
    assert digest_text("a 2026-12-03T10:00:00 b") == digest_text("a 2027-01-09T11:22:33 b")
    assert digest_text("first") != digest_text("second")


def test_fingerprint_depends_on_dimension_rule_and_target():
    base = fingerprint("RUNTIME", "runtime.pageerror", "/a#x")
    assert base != fingerprint("RUNTIME", "runtime.pageerror", "/b#x")
    assert base != fingerprint("VISUAL", "runtime.pageerror", "/a#x")
    assert base == fingerprint("RUNTIME", "runtime.pageerror", "/a#x")


def test_first_run_is_new_second_run_is_existing(app, project, case_id):
    first, cr1 = make_run(app, project, case_id)
    second, cr2 = make_run(app, project, case_id)
    with app.app_context():
        assert record(first, project, case_id, cr1, [item()]) == 1
        db.session.commit()
        row = db.session.scalar(db.select(Finding).where(Finding.task_id == first))
        assert row.status == "NEW"
        assert row.first_seen_at == row.last_seen_at

        assert record(second, project, case_id, cr2, [item()]) == 1
        db.session.commit()
        again = db.session.scalar(db.select(Finding).where(Finding.task_id == second))
        assert again.status == "EXISTING"
        # 首次出现时间必须继承，否则"存在了多久"这个问题就永远没有答案。
        assert again.first_seen_at == row.first_seen_at
        assert again.occurrences == 1


def test_same_fingerprint_twice_in_one_task_merges(app, project, case_id):
    task, cr = make_run(app, project, case_id)
    with app.app_context():
        record(task, project, case_id, cr, [item()])
        record(task, project, case_id, cr, [item(), item()])
        db.session.commit()
        rows = db.session.scalars(db.select(Finding).where(Finding.task_id == task)).all()
        assert len(rows) == 1
        assert rows[0].occurrences == 3


def test_fixed_only_when_the_case_actually_ran(app, project, case_id):
    first, cr1 = make_run(app, project, case_id)
    with app.app_context():
        record(first, project, case_id, cr1, [item()])
        db.session.commit()

    # 本次跑了该用例、且没有再出现 → 判 FIXED
    silent, _ = make_run(app, project, case_id)
    with app.app_context():
        summary = finalize_quality(silent)
        db.session.commit()
        fixed = db.session.scalars(
            db.select(Finding).where(Finding.task_id == silent, Finding.status == "FIXED")
        ).all()
        assert len(fixed) == 1
        assert fixed[0].occurrences == 0
        assert fixed[0].detail["fixed_from_task"] == first
        assert summary["counts"]["fixed"] == 1


def test_case_skipped_does_not_prove_a_fix(app, project, case_id):
    first, cr1 = make_run(app, project, case_id)
    with app.app_context():
        record(first, project, case_id, cr1, [item()])
        db.session.commit()

    skipped, _ = make_run(app, project, case_id, status="SKIPPED")
    with app.app_context():
        finalize_quality(skipped)
        db.session.commit()
        fixed = db.session.scalars(db.select(Finding).where(Finding.task_id == skipped)).all()
        assert fixed == []


def test_fixed_row_does_not_become_the_baseline(app, project, case_id):
    """修好后又坏了，必须判 NEW —— 这才是"回归"，不是"存量"。"""
    first, cr1 = make_run(app, project, case_id)
    with app.app_context():
        record(first, project, case_id, cr1, [item()])
        db.session.commit()
    silent, _ = make_run(app, project, case_id)
    with app.app_context():
        finalize_quality(silent)
        db.session.commit()
    again, cr3 = make_run(app, project, case_id)
    with app.app_context():
        record(again, project, case_id, cr3, [item()])
        db.session.commit()
        row = db.session.scalar(db.select(Finding).where(Finding.task_id == again))
        assert row.status == "NEW"


def test_gate_reads_severity_of_new_findings_only(app, project, case_id):
    first, cr1 = make_run(app, project, case_id)
    with app.app_context():
        record(first, project, case_id, cr1, [item(severity="MAJOR")])
        summary = finalize_quality(first)
        db.session.commit()
        assert summary["status"] == "FAIL"
        assert "MAJOR" in summary["reasons"][0]

    # 同一问题第二次出现只是存量，不该继续阻断
    second, cr2 = make_run(app, project, case_id)
    with app.app_context():
        record(second, project, case_id, cr2, [item(severity="MAJOR")])
        summary = finalize_quality(second)
        db.session.commit()
        assert summary["status"] == "PASS"
        assert summary["counts"]["existing"] == 1


def test_minor_volume_goes_to_warn_not_fail(app, project, case_id):
    task, cr = make_run(app, project, case_id)
    with app.app_context():
        items = [item(text=f"/page/{index}", severity="MINOR", rule="runtime.console_error") for index in range(11)]
        record(task, project, case_id, cr, items)
        summary = finalize_quality(task)
        db.session.commit()
        assert summary["status"] == "WARN"
        assert task_counts(task)["new"] == 11


def test_defaults_are_used_when_profile_has_no_config(app, project):
    with app.app_context():
        assert gate_for(project) == {"blocker_fail": 0, "major_fail": 0, "minor_warn": 10}
        cfg = inspector_config(project)
        assert cfg["runtime"]["enabled"] is True
        assert cfg["runtime"]["severity"]["pageerror"] == "MAJOR"


class FakePage:
    def __init__(self):
        self.handlers = {}

    def on(self, name, fn):
        self.handlers.setdefault(name, []).append(fn)

    def fire(self, name, payload):
        for fn in self.handlers.get(name, []):
            fn(payload)


class Message:
    def __init__(self, text, type="error", url="http://127.0.0.1:18090/app.js"):
        self.type = type
        self.text = text
        self.location = {"url": url, "lineNumber": 1}


class Request:
    def __init__(self, url, failure=None, resource_type="xhr"):
        self.url = url
        self.failure = failure
        self.resource_type = resource_type


class Response:
    def __init__(self, url, status):
        self.url = url
        self.status = status


def test_recorder_ignores_dev_noise_and_aborted_requests():
    page = FakePage()
    recorder = Recorder(page, {"enabled": True})
    page.fire("console", Message("[vite] connecting..."))
    page.fire("requestfailed", Request("http://127.0.0.1:18090/api/x", {"errorText": "net::ERR_ABORTED"}))
    page.fire("requestfailed", Request("http://127.0.0.1:18090/@vite/client"))
    page.fire("response", Response("http://127.0.0.1:18090/api/y", 404))
    assert recorder.findings("/asset/device") == []
    assert recorder.counts["http_4xx"] == 1


def test_recorder_turns_errors_into_deduplicated_findings():
    page = FakePage()
    recorder = Recorder(page, {"enabled": True, "severity": {"console_error": "MINOR"}})
    page.fire("console", Message("Cannot read property 41 of undefined"))
    page.fire("console", Message("Cannot read property 92 of undefined"))
    page.fire("pageerror", Exception("boom"))
    page.fire("response", Response("http://127.0.0.1:18090/api/z", 503))

    items = recorder.findings("/asset/device")
    by_rule = {entry["rule_id"]: entry for entry in items}
    assert set(by_rule) == {"runtime.console_error", "runtime.pageerror", "runtime.http_5xx"}
    assert by_rule["runtime.console_error"]["occurrences"] == 2
    assert by_rule["runtime.pageerror"]["severity"] == "MAJOR"
    assert by_rule["runtime.http_5xx"]["severity"] == "MAJOR"
    assert all(entry["target_key"].startswith("/asset/device#") for entry in items)
