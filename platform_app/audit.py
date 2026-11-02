"""Structured audit facts: never accept request payloads, headers or arbitrary exceptions."""

from flask import g, has_request_context

from .models import RunLog, db


def record(event, message, *, source="AUDIT", level="INFO", task_id=None, details=None):
    db.session.add(
        RunLog(
            source=source,
            actor_id=getattr(getattr(g, "user", None), "id", None) if has_request_context() else None,
            request_id=getattr(g, "request_id", None) if has_request_context() else None,
            task_id=task_id,
            event=event,
            message=message,
            level=level,
            details=details or {},
        )
    )
