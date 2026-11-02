import uuid
from datetime import timedelta

from argon2 import PasswordHasher
from argon2.exceptions import VerificationError
from flask import Blueprint, g, request, send_file
from flask_jwt_extended import (
    create_access_token,
    create_refresh_token,
    decode_token,
    get_jwt,
    get_jwt_identity,
    set_refresh_cookies,
    unset_refresh_cookies,
    verify_jwt_in_request,
)
from sqlalchemy import func, or_, text
from sqlalchemy.exc import IntegrityError

from . import contracts as c
from .errors import AppError, response
from .models import (
    Artifact,
    AuthSession,
    Element,
    EnvironmentConfig,
    Keyword,
    Page,
    PageState,
    PlatformExecutionConfig,
    Project,
    SecretConfig,
    RunLog,
    Task,
    TestCase,
    TestCaseStep,
    User,
    WorkerStatus,
    db,
    now,
    public,
)
from .security import digest, encrypt_secret, project_access, protected, safe_file
from .task_service import create_task, create_locator_check, recover_stale, submit_task
from .reporting import task_report
from .validation import (
    canonical_hash,
    fail,
    validate_element,
    validate_environment,
    validate_rule,
    validate_steps,
)

api = Blueprint("api", __name__)


def body(schema):
    return schema.model_validate(request.get_json()).model_dump()


def paginate(query, transform=public):
    try:
        page = int(request.args.get("page", 1))
        size = int(request.args.get("page_size", 20))
    except ValueError:
        fail("分页必须为整数")
    if page < 1 or not 1 <= size <= 100:
        fail("分页超出允许范围")
    total = db.session.scalar(db.select(func.count()).select_from(query.order_by(None).subquery()))
    items = db.session.scalars(query.limit(size).offset((page - 1) * size)).all()
    return {"items": [transform(item) for item in items], "total": total, "page": page, "page_size": size}


def resource(model, row_id):
    row = db.session.get(model, row_id)
    if not row:
        raise AppError("NOT_FOUND", "资源不存在", 404)
    project_access(row.id if model is Project else row.project_id)
    return row


@api.post("/auth/login")
def login():
    data = body(c.Login)
    user = db.session.scalar(db.select(User).where(User.username == data["username"]))
    try:
        if not user or not user.enabled:
            # Comparable hash work avoids a fast username-existence oracle.
            PasswordHasher().hash(data["password"])
            raise VerificationError()
        PasswordHasher().verify(user.password_hash, data["password"])
    except VerificationError:
        raise AppError("LOGIN_FAILED", "账号或密码不正确", 401) from None
    sid = str(uuid.uuid4())
    refresh = create_refresh_token(identity=str(user.id), additional_claims={"sid": sid})
    db.session.add(
        AuthSession(
            id=sid,
            user_id=user.id,
            refresh_jti_hash=digest(decode_token(refresh)["jti"]),
            expires_at=now() + timedelta(days=7),
        )
    )
    db.session.commit()
    res, status = response(
        {
            "access_token": create_access_token(identity=str(user.id), additional_claims={"sid": sid}),
            "user": public(user),
        }
    )
    set_refresh_cookies(res, refresh)
    return res, status


def refresh_session():
    verify_jwt_in_request(refresh=True, locations=["cookies"])
    claims = get_jwt()
    row = db.session.scalar(
        db.select(AuthSession)
        .where(AuthSession.id == claims.get("sid"))
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    user = db.session.get(User, int(get_jwt_identity()), populate_existing=True)
    if (
        not row
        or row.revoked
        or row.expires_at <= now()
        or not user
        or not user.enabled
        or row.refresh_jti_hash != digest(claims["jti"])
    ):
        raise AppError("SESSION_REVOKED", "登录会话已失效", 401)
    return row, user


@api.post("/auth/refresh")
def refresh():
    row, user = refresh_session()
    refresh_token = create_refresh_token(identity=str(user.id), additional_claims={"sid": row.id})
    row.refresh_jti_hash = digest(decode_token(refresh_token)["jti"])
    row.expires_at = now() + timedelta(days=7)
    db.session.commit()
    res, status = response(
        {
            "access_token": create_access_token(identity=str(user.id), additional_claims={"sid": row.id}),
            "user": public(user),
        }
    )
    set_refresh_cookies(res, refresh_token)
    return res, status


@api.post("/auth/logout")
def logout():
    row, user = refresh_session()
    row.revoked = True
    db.session.commit()
    res, status = response()
    unset_refresh_cookies(res)
    return res, status


@api.get("/auth/me")
@protected()
def me():
    return response(public(g.user))


@api.get("/health")
def health():
    db_ok, worker_ok = False, False
    try:
        db.session.execute(text("SELECT 1"))
        db_ok = True
        worker_ok = bool(
            db.session.scalar(
                db.select(WorkerStatus.id).where(
                    func.timestampdiff(text("SECOND"), WorkerStatus.last_heartbeat, func.utc_timestamp())
                    <= 30
                )
            )
        )
    except Exception:
        db.session.rollback()
    return response({"api": True, "database": db_ok, "worker": worker_ok})


@api.route("/projects", methods=["GET", "POST"])
@protected()
def projects():
    if request.method == "GET":
        query = db.select(Project).order_by(Project.id.desc())
        if g.user.role != "admin":
            query = query.where(Project.owner_id == g.user.id)
        return response(paginate(query))
    row = Project(owner_id=g.user.id, **body(c.ProjectInput))
    db.session.add(row)
    db.session.commit()
    return response(public(row), 201)


@api.route("/projects/<int:row_id>/environment", methods=["GET", "PUT"])
@protected()
def environment(row_id):
    project_access(row_id)
    row = db.session.scalar(db.select(EnvironmentConfig).where(EnvironmentConfig.project_id == row_id))
    if request.method == "PUT":
        data = body(c.EnvironmentInput)
        validate_environment(data)
        if not row:
            row = EnvironmentConfig(project_id=row_id)
            db.session.add(row)
        for k, v in data.items():
            setattr(row, k, v)
        db.session.commit()
    return response(public(row))


@api.route("/settings/execution", methods=["GET", "PUT"])
@protected(admin=True)
def settings():
    row = db.session.get(PlatformExecutionConfig, 1)
    if request.method == "PUT":
        row.config = body(c.ExecutionInput)
        db.session.commit()
    return response(row.config)


@api.get("/keywords")
@protected()
def keywords():
    return response(
        paginate(
            db.select(Keyword).order_by(Keyword.code),
            lambda row: {**public(row), "schema": c.KEYWORD_SCHEMAS[row.code]},
        )
    )


@api.patch("/keywords/<string:code>")
@protected(admin=True)
def keyword(code):
    row = db.session.get(Keyword, code)
    if not row:
        raise AppError("NOT_FOUND", "关键字不存在", 404)
    for k, v in body(c.KeywordInput).items():
        setattr(row, k, v)
    db.session.commit()
    return response({**public(row), "schema": c.KEYWORD_SCHEMAS[row.code]})


@api.route("/projects/<int:row_id>/pages", methods=["GET", "POST"])
@protected()
def pages(row_id):
    project_access(row_id)
    if request.method == "GET":
        return response(paginate(db.select(Page).where(Page.project_id == row_id).order_by(Page.id)))
    data = body(c.PageInput)
    if not data["path"].startswith("/") or data["path"].startswith("//"):
        fail("页面路径必须是项目内相对根路径")
    row = Page(project_id=row_id, **data)
    db.session.add(row)
    db.session.commit()
    return response(public(row), 201)


def child_assets(parent_id, model, schema):
    page = resource(Page, parent_id)
    if request.method == "GET":
        return response(paginate(db.select(model).where(model.page_id == page.id).order_by(model.id)))
    data = body(schema)
    if model is Element:
        validate_element(data)
    else:
        validate_rule(data["rule"], page.project_id)
    row = model(page_id=page.id, project_id=page.project_id, **data)
    db.session.add(row)
    db.session.commit()
    return response(public(row), 201)


@api.route("/pages/<int:row_id>/elements", methods=["GET", "POST"])
@protected()
def elements(row_id):
    return child_assets(row_id, Element, c.ElementInput)


@api.route("/pages/<int:row_id>/states", methods=["GET", "POST"])
@protected()
def states(row_id):
    return child_assets(row_id, PageState, c.StateInput)


@api.route("/test-cases", methods=["GET", "POST"])
@protected()
def cases():
    if request.method == "GET":
        project_id = request.args.get("project_id", type=int)
        if not project_id:
            fail("必须指定 project_id")
        project_access(project_id)
        return response(
            paginate(db.select(TestCase).where(TestCase.project_id == project_id).order_by(TestCase.id))
        )
    data = body(c.CaseInput)
    project_access(data["project_id"])
    row = TestCase(**data)
    db.session.add(row)
    db.session.commit()
    return response(public(row), 201)


def check_delete(row):
    if isinstance(row, Element):
        if db.session.scalar(db.select(TestCaseStep.id).where(TestCaseStep.element_id == row.id).limit(1)):
            raise AppError("RESOURCE_REFERENCED", "元素被当前步骤引用，请先维护引用", 409)
        rules = db.session.scalars(db.select(PageState).where(PageState.project_id == row.project_id)).all()
        if any(any(x.get("element_id") == row.id for x in state.rule["conditions"]) for state in rules):
            raise AppError("RESOURCE_REFERENCED", "元素被页面状态引用", 409)
    if isinstance(row, PageState) and db.session.scalar(
        db.select(TestCaseStep.id)
        .where(or_(TestCaseStep.precondition_state_id == row.id, TestCaseStep.expected_state_id == row.id))
        .limit(1)
    ):
        raise AppError("RESOURCE_REFERENCED", "状态被当前步骤引用", 409)
    if isinstance(row, Page):
        if db.session.scalar(
            db.select(Element.id).where(Element.page_id == row.id, Element.enabled).limit(1)
        ) or db.session.scalar(
            db.select(PageState.id).where(PageState.page_id == row.id, PageState.enabled).limit(1)
        ):
            raise AppError("RESOURCE_REFERENCED", "页面包含启用的元素或状态，请先维护它们", 409)


def edit_asset(model, schema, row_id):
    row = resource(model, row_id)
    if request.method == "DELETE":
        check_delete(row)
        row.enabled = False
        db.session.commit()
    if request.method == "PATCH":
        data = body(schema)
        if model is Element:
            validate_element(data)
        if model is PageState:
            validate_rule(data["rule"], row.project_id)
        if model is Page and (not data["path"].startswith("/") or data["path"].startswith("//")):
            fail("页面路径必须是项目内相对根路径")
        if model is TestCase and data["project_id"] != row.project_id:
            fail("不允许移动用例到其他项目")
        for k, v in data.items():
            setattr(row, k, v)
        db.session.commit()
    return response(public(row))


for path, model, schema in [
    ("projects", Project, c.ProjectInput),
    ("pages", Page, c.PageInput),
    ("elements", Element, c.ElementInput),
    ("states", PageState, c.StateInput),
    ("test-cases", TestCase, c.CaseInput),
]:

    def view(row_id, model=model, schema=schema):
        return edit_asset(model, schema, row_id)

    api.add_url_rule(
        f"/{path}/<int:row_id>", path + "_detail", protected()(view), methods=["GET", "PATCH", "DELETE"]
    )


@api.route("/test-cases/<int:row_id>/steps", methods=["GET", "PUT"])
@protected()
def steps(row_id):
    case = resource(TestCase, row_id)
    if request.method == "PUT":
        data = body(c.StepsInput)
        validate_steps(data["steps"], case.project_id)
        db.session.execute(db.delete(TestCaseStep).where(TestCaseStep.case_id == case.id))
        for item in data["steps"]:
            db.session.add(TestCaseStep(case_id=case.id, **item))
        db.session.commit()
    items = db.session.scalars(
        db.select(TestCaseStep).where(TestCaseStep.case_id == case.id).order_by(TestCaseStep.step_no)
    ).all()
    return response({"steps": [public(item) for item in items]})


@api.post("/steps/generate")
@protected()
def generate():
    project_id = request.args.get("project_id", type=int)
    if not project_id:
        fail("必须指定 project_id")
    project_access(project_id)
    data = body(c.StepsInput)
    validate_steps(data["steps"], project_id)
    return response(data)


@api.route("/projects/<int:row_id>/secrets", methods=["GET", "POST"])
@protected()
def secrets(row_id):
    project_access(row_id)
    if request.method == "GET":
        return response(
            paginate(
                db.select(SecretConfig).where(SecretConfig.project_id == row_id).order_by(SecretConfig.id)
            )
        )
    data = body(c.SecretInput)
    value = data.pop("value")
    row = SecretConfig(project_id=row_id, ciphertext=encrypt_secret(row_id, data["name"], value), **data)
    db.session.add(row)
    db.session.commit()
    return response(public(row), 201)


@api.delete("/secrets/<int:row_id>")
@protected()
def revoke_secret(row_id):
    row = resource(SecretConfig, row_id)
    row.enabled = False
    db.session.commit()
    return response(public(row))


@api.route("/tasks", methods=["GET", "POST"])
@protected()
def tasks():
    if request.method == "GET":
        recover_stale()
        query = db.select(Task).join(Project, Task.project_id == Project.id).order_by(Task.id.desc())
        if g.user.role != "admin":
            query = query.where(Project.owner_id == g.user.id)
        if request.args.get("project_id"):
            project_id = request.args.get("project_id", type=int)
            project_access(project_id)
            query = query.where(Task.project_id == project_id)
        return response(paginate(query))
    data = body(c.TaskInput)
    project_access(data["project_id"])
    key = request.headers.get("Idempotency-Key")
    try:
        task = create_task(g.user.id, data, key)
    except IntegrityError:
        db.session.rollback()
        task = db.session.scalar(
            db.select(Task).where(
                Task.created_by == g.user.id, Task.operation == "CREATE_TEST_RUN", Task.idempotency_key == key
            )
        )
        if not task or task.request_hash != canonical_hash(data):
            raise AppError("IDEMPOTENCY_CONFLICT", "同一幂等键的请求体不同", 409) from None
    return response(public(task), 201)


@api.get("/tasks/<int:row_id>")
@protected()
def task_detail(row_id):
    task = resource(Task, row_id)
    recover_stale()
    db.session.refresh(task)
    return response(public(task))


@api.post("/tasks/<int:row_id>/submit")
@protected()
def task_submit(row_id):
    resource(Task, row_id)
    return response(public(submit_task(row_id)), 202)


@api.get("/tasks/<int:row_id>/results")
@protected()
def task_results(row_id):
    task = resource(Task, row_id)
    recover_stale()
    return response(task_report(task))


@api.post("/elements/<int:row_id>/validate")
@protected()
def validate_locator(row_id):
    resource(Element, row_id)
    data = body(c.LocatorCheckInput)
    key = request.headers.get("Idempotency-Key")
    try:
        task = create_locator_check(g.user.id, row_id, data, key)
    except IntegrityError:
        db.session.rollback()
        task = db.session.scalar(
            db.select(Task).where(
                Task.created_by == g.user.id,
                Task.operation == "CREATE_LOCATOR_CHECK",
                Task.idempotency_key == key,
            )
        )
        if not task or task.request_hash != canonical_hash({"element_id": row_id, **data}):
            raise AppError("IDEMPOTENCY_CONFLICT", "同一幂等键的请求体不同", 409) from None
    return response(public(task), 202)


@api.get("/tasks/<int:row_id>/logs")
@protected()
def task_logs(row_id):
    resource(Task, row_id)
    return response(paginate(db.select(RunLog).where(RunLog.task_id == row_id).order_by(RunLog.id)))


@api.get("/artifacts/<int:row_id>")
@protected()
def artifact(row_id):
    row = resource(Artifact, row_id)
    resource(Task, row.task_id)
    path = safe_file(row.relative_path)
    if not path.is_file():
        raise AppError("ARTIFACT_MISSING", "证据文件已缺失", 404)
    return send_file(
        path, mimetype=row.media_type, as_attachment=False, download_name=f"evidence-{row.id}.png"
    )
