from datetime import datetime, timezone

from flask_sqlalchemy import SQLAlchemy
from sqlalchemy import Index, UniqueConstraint
from sqlalchemy.dialects.mysql import DATETIME

db = SQLAlchemy(session_options={"expire_on_commit": False})


def now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


class Base(db.Model):
    __abstract__ = True
    id = db.Column(db.Integer, primary_key=True)
    created_at = db.Column(DATETIME(fsp=6), nullable=False, default=now, index=True)


class Role(db.Model):
    code = db.Column(db.String(20), primary_key=True)
    name = db.Column(db.String(60), nullable=False)


class User(Base):
    username = db.Column(db.String(80), nullable=False, unique=True)
    password_hash = db.Column(db.String(255), nullable=False)
    role = db.Column(db.String(20), db.ForeignKey("role.code"), nullable=False)
    enabled = db.Column(db.Boolean, nullable=False, default=True)


class AuthSession(db.Model):
    id = db.Column(db.String(36), primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False, index=True)
    refresh_jti_hash = db.Column(db.String(64), nullable=False)
    revoked = db.Column(db.Boolean, nullable=False, default=False)
    created_at = db.Column(DATETIME(fsp=6), nullable=False, default=now)
    expires_at = db.Column(DATETIME(fsp=6), nullable=False)


class Project(Base):
    owner_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False, index=True)
    name = db.Column(db.String(120), nullable=False)
    description = db.Column(db.Text, nullable=False, default="")
    enabled = db.Column(db.Boolean, nullable=False, default=True)


class EnvironmentConfig(Base):
    project_id = db.Column(db.Integer, db.ForeignKey("project.id"), nullable=False, unique=True)
    base_url = db.Column(db.String(2048), nullable=False)
    allowed_origins = db.Column(db.JSON, nullable=False)
    description = db.Column(db.Text, nullable=False, default="")


class PlatformExecutionConfig(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    config = db.Column(db.JSON, nullable=False)


class Page(Base):
    project_id = db.Column(db.Integer, db.ForeignKey("project.id"), nullable=False, index=True)
    name = db.Column(db.String(120), nullable=False)
    purpose = db.Column(db.Text, nullable=False, default="")
    path = db.Column(db.String(2048), nullable=False, default="/")
    enabled = db.Column(db.Boolean, nullable=False, default=True)


class PageState(Base):
    __table_args__ = (UniqueConstraint("project_id", "code", name="uq_state_project_code"),)
    project_id = db.Column(db.Integer, db.ForeignKey("project.id"), nullable=False, index=True)
    page_id = db.Column(db.Integer, db.ForeignKey("page.id"), nullable=False)
    code = db.Column(db.String(80), nullable=False)
    name = db.Column(db.String(120), nullable=False)
    purpose = db.Column(db.Text, nullable=False, default="")
    rule = db.Column(db.JSON, nullable=False)
    enabled = db.Column(db.Boolean, nullable=False, default=True)


class Element(Base):
    project_id = db.Column(db.Integer, db.ForeignKey("project.id"), nullable=False, index=True)
    page_id = db.Column(db.Integer, db.ForeignKey("page.id"), nullable=False)
    name = db.Column(db.String(120), nullable=False)
    purpose = db.Column(db.Text, nullable=False, default="")
    control_type = db.Column(db.String(30), nullable=False)
    locator_type = db.Column(db.String(10), nullable=False)
    locator_value = db.Column(db.String(2000), nullable=False)
    allowed_actions = db.Column(db.JSON, nullable=False)
    input_constraints = db.Column(db.JSON, nullable=False, default=dict)
    sensitive = db.Column(db.Boolean, nullable=False, default=False)
    required = db.Column(db.Boolean, nullable=False, default=False)
    enabled = db.Column(db.Boolean, nullable=False, default=True)


class Keyword(db.Model):
    code = db.Column(db.String(10), primary_key=True)
    description = db.Column(db.Text, nullable=False)
    version = db.Column(db.Integer, nullable=False, default=1)
    enabled = db.Column(db.Boolean, nullable=False, default=True)


class TestCase(Base):
    __test__ = False
    project_id = db.Column(db.Integer, db.ForeignKey("project.id"), nullable=False, index=True)
    name = db.Column(db.String(120), nullable=False)
    description = db.Column(db.Text, nullable=False, default="")
    enabled = db.Column(db.Boolean, nullable=False, default=True)


class TestCaseStep(Base):
    __test__ = False
    __table_args__ = (UniqueConstraint("case_id", "step_no", name="uq_case_step_no"),)
    case_id = db.Column(db.Integer, db.ForeignKey("test_case.id"), nullable=False, index=True)
    step_no = db.Column(db.Integer, nullable=False)
    keyword_code = db.Column(db.String(10), db.ForeignKey("keyword.code"), nullable=False)
    element_id = db.Column(db.Integer, db.ForeignKey("element.id"))
    params = db.Column(db.JSON, nullable=False)
    precondition_state_id = db.Column(db.Integer, db.ForeignKey("page_state.id"))
    expected_state_id = db.Column(db.Integer, db.ForeignKey("page_state.id"))
    timeout_ms = db.Column(db.Integer)
    enabled = db.Column(db.Boolean, nullable=False, default=True)


class StepTemplate(Base):
    project_id = db.Column(db.Integer, db.ForeignKey("project.id"), nullable=False, index=True)
    name = db.Column(db.String(120), nullable=False)
    description = db.Column(db.Text, nullable=False, default="")
    steps = db.Column(db.JSON, nullable=False)
    enabled = db.Column(db.Boolean, nullable=False, default=True)


class SecretConfig(Base):
    __table_args__ = (UniqueConstraint("project_id", "name", name="uq_secret_project_name"),)
    project_id = db.Column(db.Integer, db.ForeignKey("project.id"), nullable=False, index=True)
    name = db.Column(db.String(100), nullable=False)
    ciphertext = db.Column(db.Text, nullable=False)
    key_version = db.Column(db.String(30), nullable=False, default="local-v1")
    enabled = db.Column(db.Boolean, nullable=False, default=True)


class Task(Base):
    __table_args__ = (
        UniqueConstraint("created_by", "operation", "idempotency_key", name="uq_task_idempotency"),
        Index("ix_task_status_created", "status", "created_at"),
    )
    project_id = db.Column(db.Integer, db.ForeignKey("project.id"), nullable=False, index=True)
    created_by = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False)
    operation = db.Column(db.String(30), nullable=False, default="CREATE_TEST_RUN")
    idempotency_key = db.Column(db.String(100), nullable=False)
    request_hash = db.Column(db.String(64), nullable=False)
    kind = db.Column(db.String(20), nullable=False, default="TEST_RUN")
    status = db.Column(db.String(20), nullable=False, default="CREATED", index=True)
    case_ids = db.Column(db.JSON, nullable=False)
    run_id = db.Column(db.String(12), unique=True)
    snapshot = db.Column(db.JSON)
    probe_result = db.Column(db.JSON)
    worker_id = db.Column(db.String(36), index=True)
    last_heartbeat = db.Column(DATETIME(fsp=6))
    submitted_at = db.Column(DATETIME(fsp=6), index=True)
    started_at = db.Column(DATETIME(fsp=6))
    finished_at = db.Column(DATETIME(fsp=6))
    interrupted_at = db.Column(DATETIME(fsp=6))
    interrupted_reason = db.Column(db.Text)
    cancel_requested_at = db.Column(DATETIME(fsp=6))
    cancel_reason = db.Column(db.Text)
    error_code = db.Column(db.String(60))
    message = db.Column(db.Text)


class TaskCase(Base):
    __table_args__ = (
        UniqueConstraint("task_id", "case_no", name="uq_task_case_order"),
        Index("ix_task_case_case_id", "case_id"),
    )
    task_id = db.Column(db.Integer, db.ForeignKey("task.id"), nullable=False, index=True)
    case_id = db.Column(db.Integer, db.ForeignKey("test_case.id"))
    case_no = db.Column(db.Integer, nullable=False)
    case_run_id = db.Column(db.String(16), nullable=False, unique=True)
    snapshot = db.Column(db.JSON, nullable=False)


class CaseResult(Base):
    task_id = db.Column(db.Integer, db.ForeignKey("task.id"), nullable=False, index=True)
    task_case_id = db.Column(db.Integer, db.ForeignKey("task_case.id"), nullable=False, unique=True)
    case_name = db.Column(db.String(120), nullable=False)
    status = db.Column(db.String(20), nullable=False, default="PENDING", index=True)
    started_at = db.Column(DATETIME(fsp=6))
    finished_at = db.Column(DATETIME(fsp=6))
    duration_ms = db.Column(db.Integer)
    error_code = db.Column(db.String(60))
    message = db.Column(db.Text)


class StepResult(Base):
    __table_args__ = (UniqueConstraint("case_result_id", "step_no", name="uq_result_step_order"),)
    task_id = db.Column(db.Integer, db.ForeignKey("task.id"), nullable=False, index=True)
    case_result_id = db.Column(db.Integer, db.ForeignKey("case_result.id"), nullable=False, index=True)
    step_no = db.Column(db.Integer, nullable=False)
    keyword_code = db.Column(db.String(10), nullable=False)
    snapshot = db.Column(db.JSON, nullable=False)
    status = db.Column(db.String(20), nullable=False, default="PENDING", index=True)
    started_at = db.Column(DATETIME(fsp=6))
    finished_at = db.Column(DATETIME(fsp=6))
    duration_ms = db.Column(db.Integer)
    error_code = db.Column(db.String(60))
    message = db.Column(db.Text)
    current_url = db.Column(db.String(2048))
    evidence = db.Column(db.JSON, nullable=False, default=dict)
    screenshot_status = db.Column(db.String(20), nullable=False, default="NOT_REQUIRED")
    screenshot_reason = db.Column(db.Text)
    artifact_id = db.Column(db.Integer, db.ForeignKey("artifact.id", use_alter=True, name="fk_step_artifact"))


class Artifact(Base):
    project_id = db.Column(db.Integer, db.ForeignKey("project.id"), nullable=False, index=True)
    task_id = db.Column(db.Integer, db.ForeignKey("task.id"), nullable=False, index=True)
    step_result_id = db.Column(db.Integer, db.ForeignKey("step_result.id"))
    relative_path = db.Column(db.String(500), nullable=False)
    media_type = db.Column(db.String(80), nullable=False, default="image/png")
    size_bytes = db.Column(db.Integer, nullable=False)


class RunLog(Base):
    source = db.Column(db.String(20), nullable=False, default="WORKER", index=True)
    actor_id = db.Column(db.Integer, db.ForeignKey("user.id"), index=True)
    task_id = db.Column(db.Integer, db.ForeignKey("task.id"), index=True)
    case_result_id = db.Column(db.Integer, db.ForeignKey("case_result.id"))
    step_result_id = db.Column(db.Integer, db.ForeignKey("step_result.id"))
    request_id = db.Column(db.String(36))
    level = db.Column(db.String(10), nullable=False)
    event = db.Column(db.String(80), nullable=False)
    message = db.Column(db.Text, nullable=False)
    details = db.Column(db.JSON, nullable=False, default=dict)


class WorkerStatus(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    worker_id = db.Column(db.String(36), nullable=False)
    pid = db.Column(db.Integer, nullable=False)
    last_heartbeat = db.Column(DATETIME(fsp=6), nullable=False)


HIDDEN = {"password_hash", "ciphertext", "refresh_jti_hash", "request_hash", "idempotency_key"}


def public(row):
    if row is None:
        return None
    result = {}
    for col in row.__table__.columns:
        if col.name in HIDDEN:
            continue
        val = getattr(row, col.name)
        result[col.name] = (
            val.replace(tzinfo=timezone.utc).isoformat().replace("+00:00", "Z")
            if isinstance(val, datetime)
            else val
        )
    if isinstance(row, SecretConfig):
        result["configured"] = bool(row.ciphertext)
    return result
