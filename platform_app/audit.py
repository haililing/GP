# audit.py　审计记录。
# 追踪谁在什么时候做了什么管理操作，供系统日志页查询。

"""Structured audit facts: never accept request payloads, headers or arbitrary exceptions."""

from flask import g, has_request_context

from .models import RunLog, db


# 只把需要追溯的事实写入日志，避免原始请求体、凭据和异常细节进入管理界面。
# 审计日志与触发它的业务操作共用事务，通过请求编号和操作人追溯变更来源。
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
