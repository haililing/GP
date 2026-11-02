"""Summaries of persisted execution facts; editable assets never enter a report."""

from .models import CaseResult, StepResult, TaskCase, Task, db, public
from .task_service import TERMINAL, db_now


def counts(rows):
    values = {
        s.lower(): sum(r.status == s for r in rows)
        for s in ["PASS", "FAIL", "SKIPPED", "INTERRUPTED", "PENDING", "RUNNING"]
    }
    total = len(rows)
    return {
        "total": total,
        **values,
        "completed": total - values["pending"] - values["running"],
        "pass_rate": values["pass"] / total if total else None,
        "fail_rate": values["fail"] / total if total else None,
    }


def conclusion(values):
    if values["pending"] or values["running"]:
        return "PENDING"
    if values["interrupted"]:
        return "INCOMPLETE"
    if values["fail"]:
        return "FAIL"
    if values["skipped"]:
        return "INCOMPLETE"
    return "PASS" if values["total"] else "NO_RESULT"


def milliseconds(start, end):
    return max(0, int((end - start).total_seconds() * 1000)) if start and end else None


def task_view(task):
    task = db.session.scalar(
        db.select(Task).where(Task.id == task.id).with_for_update().execution_options(populate_existing=True)
    )
    cases = db.session.scalars(
        db.select(CaseResult).where(CaseResult.task_id == task.id).order_by(CaseResult.id)
    ).all()
    steps = db.session.scalars(
        db.select(StepResult).where(StepResult.task_id == task.id).order_by(StepResult.id)
    ).all()
    current_case = next((r for r in cases if r.status == "RUNNING"), None)
    current_step = next((r for r in steps if r.status == "RUNNING"), None)
    return {
        **public(task),
        "progress": {
            "cases_completed": sum(r.status not in {"PENDING", "RUNNING"} for r in cases),
            "cases_total": len(cases) if task.snapshot else len(task.case_ids),
            "steps_completed": sum(r.status not in {"PENDING", "RUNNING"} for r in steps),
            "steps_total": len(steps),
            "current_case": {"id": current_case.id, "name": current_case.case_name} if current_case else None,
            "current_step": {
                "id": current_step.id,
                "step_no": current_step.step_no,
                "keyword_code": current_step.keyword_code,
            }
            if current_step
            else None,
            "cancel_pending": task.status == "RUNNING" and task.cancel_requested_at is not None,
        },
    }


def task_report(task):
    # Keep a single database read snapshot for task, result rows and summary.
    task = db.session.scalar(
        db.select(type(task))
        .where(type(task).id == task.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    pairs = db.session.execute(
        db.select(CaseResult, TaskCase)
        .join(TaskCase, TaskCase.id == CaseResult.task_case_id)
        .where(CaseResult.task_id == task.id)
        .order_by(TaskCase.case_no)
    ).all()
    steps = db.session.scalars(
        db.select(StepResult)
        .where(StepResult.task_id == task.id)
        .order_by(StepResult.case_result_id, StepResult.step_no)
    ).all()
    observed = db_now()
    case_counts, step_counts = counts([cr for cr, _ in pairs]), counts(steps)
    case_verdict = conclusion(case_counts)
    verdict = case_verdict
    if task.kind == "LOCATOR_CHECK":
        probe = task.probe_result
        if task.status not in TERMINAL:
            verdict = "PENDING"
        elif task.status in {"INTERRUPTED", "CANCELLED"}:
            verdict = "INCOMPLETE"
        elif probe and probe["executed"]:
            verdict = "PASS" if probe["success"] else "FAIL"
        else:
            verdict = "FAIL"
    summary = {
        "cases": case_counts,
        "steps": step_counts,
        "conclusion": verdict,
        "case_conclusion": case_verdict,
        "case_scope": "PREPARATION" if task.kind == "LOCATOR_CHECK" else "BUSINESS",
        "final": task.status in TERMINAL and not case_counts["pending"] and not case_counts["running"],
        "observed_at": observed.isoformat() + "Z",
        "queue_wait_ms": milliseconds(task.submitted_at, task.started_at or task.finished_at or observed),
        "queue_wait_final": bool(task.started_at or task.finished_at),
        "task_duration_ms": milliseconds(task.started_at, task.finished_at),
        "task_elapsed_ms": milliseconds(task.started_at, task.finished_at or observed),
        "total_elapsed_ms": milliseconds(task.submitted_at, task.finished_at or observed),
        "step_duration_ms": sum(step.duration_ms or 0 for step in steps),
        "finished_time_basis": "DETECTION"
        if task.status == "INTERRUPTED"
        else "CONFIRMATION"
        if task.finished_at
        else "NOT_FINISHED",
    }
    report = {
        "task": task_view(task),
        "summary": summary,
        "probe_result": task.probe_result,
        "cases": [
            {
                **public(cr),
                "case_no": tc.case_no,
                "case_run_id": tc.case_run_id,
                "snapshot": tc.snapshot,
                "steps": [public(s) for s in steps if s.case_result_id == cr.id],
            }
            for cr, tc in pairs
        ],
    }
    db.session.commit()
    return report
