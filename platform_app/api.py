"""测试平台 RESTful HTTP 接口路由层（api.py，统一挂载于 /api/v1）。

职责概述：
1. 认证与系统管理：双令牌登录/续期/登出、用户与角色管理、全局执行参数与关键字限制配置、隔离环境池维护与系统审计日志查询。
2. 项目与测试资源治理：项目协作成员与三级权限校验（require_project / resource）、环境来源配置、加密凭据绑定、页面/元素/状态/模板/数据集维护、元素扫描拾取及 Domain Pack 导入导出。
3. 用例编排、自动生成与任务执行：步骤校验保存与版本回滚、单步试运行（probe）、7 场景规则式用例自动生成预览与落库、任务幂等创建/快照冻结提交/取消、结果报告与 Word 报告下载。
"""

import json
import uuid
from datetime import timedelta
from pathlib import Path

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
from sqlalchemy import case as sql_case
from sqlalchemy import func, or_, text
from sqlalchemy.exc import IntegrityError

from . import authz
from . import capabilities
from . import case_generator
from . import keyword_policy
from . import cleanup
from . import contracts as c
from . import datasource
from . import element_capture
from . import env_service
from . import packs
from . import preflight
from . import requirements
from . import state_probe
from . import versioning
from . import workspace_admin
from .errors import AppError, response
from .models import (
    Artifact,
    AuthSession,
    AuthzEndpoint,
    Dataset,
    DatasetRow,
    Defect,
    Element,
    ElementLocator,
    Environment,
    EnvironmentConfig,
    Finding,
    Keyword,
    Page,
    PageState,
    CaseRequirement,
    Project,
    ProjectMember,
    ProjectProfile,
    RegressionSchedule,
    Requirement,
    RoleBinding,
    SecretConfig,
    RunLog,
    Snapshot,
    Suite,
    SuiteCase,
    CaseDependency,
    StepTemplate,
    Task,
    Term,
    TestCase,
    TestCaseStep,
    User,
    VisualBaseline,
    VisualDiff,
    WorkerStatus,
    db,
    now,
    public,
)
from .security import (
    decrypt_secret,
    digest,
    encrypt_secret,
    project_access,
    project_role,
    protected,
    safe_file,
)
from .validation import secret_by_name
from .task_service import (
    create_task,
    create_locator_check,
    db_now,
    idempotent_body,
    recover_stale,
    submit_task,
    validate_cases,
)
from .reporting import task_report
from .reporting import task_view
from .audit import record
from .keyword_help import keyword_view
from .management import apply_template, copy_case, edit_user, lock_case, replace_steps
from .queries import enum_arg, positive_arg, task_filters, time_range
from .validation import (
    canonical_hash,
    fail,
    validate_element,
    validate_environment,
    validate_rule,
    validate_steps,
)

api = Blueprint("api", __name__)


# region 请求校验、分页与资源鉴权
# 接口将输入模型传给 body。model_validate 校验请求，model_dump 再把模型字段转换为业务函数使用的字典。
def body(schema):
    return schema.model_validate(request.get_json()).model_dump()


def paginate(query, transform=public):
    try:
        # 页码从 1 开始，数据库偏移量从 0 开始。先把查询字符串转成整数，再限制每页大小。
        page = int(request.args.get("page", 1))
        size = int(request.args.get("page_size", 20))
    except ValueError:
        fail("分页必须为整数")
    if page < 1 or not 1 <= size <= 100:
        fail("分页超出允许范围")

    # total 统计所有符合条件的记录数，items 只取当前页。
    # 前端分页器需要两者才能显示正确的页数。
    total = db.session.scalar(db.select(func.count()).select_from(query.order_by(None).subquery()))
    items = db.session.scalars(query.limit(size).offset((page - 1) * size)).all()
    return {"items": [transform(item) for item in items], "total": total, "page": page, "page_size": size}


# 任务快照可能很大，先对主键分页再按编号加载详情，避免在数据库中排序整条记录。
def paginate_ids(query, model, transform=public):
    """先分页 id、再按 id 读整行。

    为什么不能直接用 `paginate()`：`task.snapshot` / `task_case.snapshot` 是 LONGTEXT（一条 480 步的
    任务快照 300KB+），`SELECT task.* ... ORDER BY task.id` 会让 MySQL 把这些宽行排进 sort buffer，
    256KB 装不下就报 `1038 Out of sort memory`——GET /tasks 因此在 P6 之后直接 500，执行页拉不出任务。
    只取 id 排序的临时行只有几字节，再按 id 回读整行，顺序在 Python 里恢复。
    """
    try:
        page = int(request.args.get("page", 1))
        size = int(request.args.get("page_size", 20))
    except ValueError:
        fail("分页必须为整数")
    if page < 1 or not 1 <= size <= 100:
        fail("分页超出允许范围")
    total = db.session.scalar(db.select(func.count()).select_from(query.order_by(None).subquery()))
    ids = db.session.scalars(query.with_only_columns(model.id).limit(size).offset((page - 1) * size)).all()
    rows = db.session.scalars(db.select(model).where(model.id.in_(ids))).all() if ids else []

    # 按一组编号查回记录时，数据库不保证沿用第一轮的排序。先用编号建索引，
    # 再按原顺序组装返回值。
    by_id = {row.id: row for row in rows}
    return {
        "items": [transform(by_id[row_id]) for row_id in ids if row_id in by_id],
        "total": total,
        "page": page,
        "page_size": size,
    }


# 项目编号只能指明访问对象，能否操作它还要根据当前用户身份判断。
def require_project(project_id):
    """把能力表变成行为：按当前请求的 URL 规则查需要什么级别。

    这是唯一的查表点。`resource()` 与所有显式项目判定都走它，所以改表就等于改行为，
    也所以"新加一个端点忘记标级"会被 tests/test_capabilities.py 直接抓住。
    """

    # url_rule 是带参数占位符的路由规则。
    # 结合请求方法可以区分同一路径上的查看和修改权限。
    rule = request.url_rule.rule if request.url_rule else ""
    need = capabilities.need_for(request.method, rule)
    # 写入 JSON 引用（模板、状态、登录策略等）期间持有共享锁，和清理操作互斥。
    if request.method not in capabilities.READ_METHODS and "/lifecycle/" not in rule and (
        rule.startswith(("/api/v1/pages/", "/api/v1/elements/", "/api/v1/states/",
                         "/api/v1/step-templates", "/api/v1/test-cases", "/api/v1/schedules/"))
        or rule.endswith(("/profile", "/schedules", "/environment", "/cases/bulk-replace-element"))
    ):
        db.session.get(Project, project_id, with_for_update={"read": True}, populate_existing=True)
    return project_access(project_id, need)


def resource(model, row_id, need=None):
    row = db.session.get(model, row_id)
    if not row:
        raise AppError("NOT_FOUND", "资源不存在", 404)

    # 先根据记录本身确定所属项目，避免调用者随意指定另一个自己有权访问的项目。
    project_id = row.id if model is Project else row.project_id
    if need is None:
        require_project(project_id)
    else:
        project_access(project_id, need)
    if model is TestCase and request.method not in capabilities.READ_METHODS:
        row = db.session.get(model, row_id, populate_existing=True)
        if not row:
            raise AppError("NOT_FOUND", "资源不存在", 404)
        if row.archived_at:
            raise AppError("CASE_ARCHIVED", "用例已归档，请先恢复", 409)
    return row
# endregion


# 登录测试平台使用这里的账号。被测网站的业务角色在项目配置中单独维护。


# region 登录、会话续期与退出
# 登录成功后创建服务端会话。用户与权限管理中的账号停用和角色变更会撤销旧会话，后续请求由 protected 拦截。
@api.post("/auth/login")
def login():
    data = body(c.Login)
    user = db.session.scalar(db.select(User).where(User.username == data["username"]).with_for_update())
    try:
        # 先识别账号并检查是否停用，只有身份有效且密码校验通过才能建立会话。
        if not user or not user.enabled:
            # Comparable hash work avoids a fast username-existence oracle.
            PasswordHasher().hash(data["password"])
            raise VerificationError()
        PasswordHasher().verify(user.password_hash, data["password"])
    except VerificationError:
        raise AppError("LOGIN_FAILED", "账号或密码不正确", 401) from None

    # sid 标识这一次登录。一个平台用户可以有不同的会话，服务端可按会话执行续期或撤销。
    sid = str(uuid.uuid4())
    refresh = create_refresh_token(identity=str(user.id), additional_claims={"sid": sid})
    # AuthSession 是这次登录在服务端的记录。刷新或退出时按 sid 找它，不靠浏览器自己声明身份。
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
    # 短期访问令牌在上面的响应体里；长期刷新令牌通过 Set-Cookie 交给浏览器保管。
    set_refresh_cookies(res, refresh)
    return res, status


# 已有会话的续期入口，和初次提交用户名、密码的登录流程分开。
def refresh_session():
    verify_jwt_in_request(refresh=True, locations=["cookies"])
    claims = get_jwt()
    row = db.session.scalar(
        db.select(AuthSession)
        .where(AuthSession.id == claims.get("sid"))
        .with_for_update()
        .execution_options(populate_existing=True)
    )

    # 即使客户端仍有登录凭据，也要查看数据库里的最新账号状态，防止停用后还可以续期。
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

    # 延续原来的 sid，但更新本次续期凭据及到期时间，供后续请求检查。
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
# endregion


# region 用户与权限管理
# users 按请求方法区分用户查询和新增。角色、启停与密码变更共用 edit_user，访问限制由 protected 检查。
@api.route("/users", methods=["GET", "POST"])
@protected(admin=True)
def users():
    if request.method in capabilities.READ_METHODS:
        query = db.select(User).order_by(User.id.desc())
        if "username" in request.args:
            name = request.args["username"]
            if len(name) > 80:
                fail("username 过长")
            query = query.where(User.username.contains(name, autoescape=True))
        return response(paginate(query))

    # 同一个入口按请求方法区分查列表和建账号。执行到这里才进入新增用户分支。
    data = body(c.UserCreate)
    row = User(password_hash=PasswordHasher().hash(data.pop("password")), **data)
    db.session.add(row)
    db.session.flush()
    record(
        "USER_CREATED",
        "管理员新增平台用户",
        details={"user_id": row.id, "role": row.role, "enabled": row.enabled},
    )
    db.session.commit()
    return response(public(row), 201)


# 编辑账号只接受 UserEdit 声明的字段。降级或停用管理员前，edit_user 会检查是否还保留其他可用管理员。
@api.patch("/users/<int:row_id>")
@protected(admin=True)
def user_edit(row_id):
    return response(public(edit_user(row_id, body(c.UserEdit))))


# 重置密码会同时撤销旧会话，避免已登录的客户端继续使用旧身份。
@api.post("/users/<int:row_id>/reset-password")
@protected(admin=True)
def reset_password(row_id):
    return response(public(edit_user(row_id, body(c.PasswordReset), reset=True)))
# endregion


# region 平台健康检查、工作区维护与环境修复
# 区分服务能响应、数据库可用和 Worker 在线，便于判断为什么网页能打开却不执行任务。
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


@api.get("/environments/maintenance")
@protected(admin=True)
def maintenance():
    from scripts.env.env_common import load_config

    hosts = load_config()["environments"]
    return response(
        {
            "counts": workspace_admin.inventory(),
            "hosts": [{"code": code, "port": info["frontend_port"]} for code, info in hosts.items()],
        }
    )


# 工作区维护会影响历史数据。沿这里的权限与确认检查进入 workspace_admin 查看清理范围。
@api.post("/environments/reset-workspace")
@protected(admin=True)
def reset_workspace():
    data = body(c.WorkspaceResetInput)
    if data.get("confirmation") != "清空测试资产":
        fail("请输入完整确认文字")
    try:
        PasswordHasher().verify(g.user.password_hash, data.get("password") or "")
    except VerificationError:
        raise AppError("LOGIN_FAILED", "管理员密码不正确", 403) from None
    return response(workspace_admin.reset(data.get("counts")))


@api.post("/environments/register-copy")
@protected(admin=True)
def register_copy():
    return response(workspace_admin.register_copy(**body(c.RegisterCopyInput)))


@api.get("/environments")
@protected(admin=True)
def environments():
    """环境池现状。管理员专用：它是平台级资源，不属于任何项目。

    每条带 `open_lease` 与 `stuck`：`stuck=true` 表示 BROKEN 且没有未释放租约，
    也就是"没有任何进程会再碰它"——只能靠下面的 repair 复活。
    """
    rows = env_service.status_detail()
    return response(
        {
            "items": rows,
            "total": len(rows),
            "stuck": [row["code"] for row in rows if row["stuck"]],
            "free": [row["code"] for row in rows if row["status"] == "FREE"],
        }
    )


@api.post("/environments/<string:code>/repair")
@protected(admin=True)
def environment_repair(code):
    """把 BROKEN / RESTORING 残骸拉回 FREE。同步执行，restore 跑完才返回。

    同步是有意的：这是排障动作，进程内失败必须当场看到原因，而不是变成一个
    "已提交、稍后看日志"的异步任务。
    """
    result = env_service.repair(code)
    record(
        "ENVIRONMENT_REPAIRED",
        "管理员手动恢复测试环境",
        details={
            "environment": code,
            "previous": result["previous"],
            "restored": result["restored"],
            "restore_ms": result["restore_ms"],
        },
    )
    db.session.commit()
    return response(result)
# endregion


# region 测试项目管理
# 项目名称与所有者保存在 Project，访问地址由 environment 单独维护。创建时从当前会话取得所有者。
@api.route("/projects", methods=["GET", "POST"])
@protected()
def projects():
    if request.method in capabilities.READ_METHODS:
        query = db.select(Project).order_by(Project.id.desc())
        # 默认只返回启用项目：归档（enabled=False）的历史项目不该出现在下拉里（AQ-12）。
        # 管理/排查需要看全部时显式带 include_disabled=1。
        if request.args.get("include_disabled") not in ("1", "true"):
            query = query.where(Project.enabled.is_(True), Project.archived_at.is_(None))
        if g.user.role != "admin":
            # owner 或成员：成员项目要能在列表里看见，否则"被加进项目"等于没发生
            mine = db.select(ProjectMember.project_id).where(ProjectMember.user_id == g.user.id)
            query = query.where(db.or_(Project.owner_id == g.user.id, Project.id.in_(mine)))
        page = paginate(query)
        if g.user.role != "admin" and page["items"]:
            roles = {
                member.project_id: member.role
                for member in db.session.scalars(
                    db.select(ProjectMember).where(
                        ProjectMember.user_id == g.user.id,
                        ProjectMember.project_id.in_([item["id"] for item in page["items"]]),
                    )
                )
            }
            for item in page["items"]:
                item["role"] = "owner" if item["owner_id"] == g.user.id else roles.get(item["id"])
        else:
            for item in page["items"]:
                item["role"] = "viewer"
        return response(page)
    data = body(c.ProjectInput)
    # 创建时忽略 owner_id：新项目永远归创建者，转移是 PATCH 的动作
    data.pop("owner_id", None)
    # `archived` 是布尔意图，模型上是时间戳（"什么时候被归档的"比"是不是归档"信息量大）
    data.pop("archived", None)
    data["sut_key"] = data.get("sut_key") or "A"
    data["env_code"] = data.get("env_code") or ""
    row = Project(owner_id=g.user.id, **data)
    db.session.add(row)
    db.session.flush()
    record("PROJECT_CREATED", "创建平台项目", details={"project_id": row.id})
    db.session.commit()
    return response({**public(row), "role": "owner"}, 201)


@api.route("/projects/<int:row_id>/pack")
@protected()
def project_pack(row_id):
    """导出域包：只读，成员即可。

    不含环境地址、密钥引用、成员、任务与证据——那些是这台机器的状态，搬过去只会错。
    """
    resource(Project, row_id)
    return response(packs.export(row_id))


@api.post("/projects/import-pack")
@protected()
def import_pack():
    """导入域包：新建一个项目，包内所有引用重新映射成新 id。

    管理员在这里也被拦：导入的内容主要是用例与步骤，和"管理员不能改用例"是同一件事。
    """
    data = body(c.PackImportInput)
    project, counts = packs.import_pack(data["pack"], g.user.id, data.get("name"))
    record("PACK_IMPORTED", "导入域包", details={"project_id": project.id, "counts": counts})
    db.session.commit()
    return response({"project": {**public(project), "role": "owner"}, "counts": counts}, 201)


# 测试项目管理在这里修改项目名称、启用状态和归属。访问地址及允许来源由 environment 处理，避免更新资料时覆盖环境配置。
@api.route("/projects/<int:row_id>", methods=["GET", "PATCH"])
@protected()
def project_detail(row_id):
    """项目详情/更新。enabled=False 表示归档（历史项目不删，只是不进下拉框）。

    项目所有者可以交接项目。管理员只处理仍由管理员持有的旧项目。
    """
    row = (
        db.session.get(
            Project,
            row_id,
            with_for_update=True,
            populate_existing=True,
        )
        if request.method == "PATCH"
        else db.session.get(Project, row_id)
    )
    require_project(row_id)
    if request.method == "PATCH":
        if g.user.role == "admin":
            payload = request.get_json()
            owner = db.session.get(User, row.owner_id)
            if (
                owner is None
                or owner.role != "admin"
                or not isinstance(payload, dict)
                or set(payload) != {"owner_id"}
                or payload["owner_id"] is None
            ):
                raise AppError("ADMIN_READONLY_CASES", "管理员只能交接仍由管理员持有的旧项目", 403)
        data = body(c.ProjectOwnerInput if g.user.role == "admin" else c.ProjectInput)
        new_owner = data.pop("owner_id", None)
        archived = data.pop("archived", None)
        # None = "这次没提到这个字段"，不是"把它清空"。
        # 只改名字的 PATCH 不该把 sut_key 打回 A、把 env_code 清成空串。
        for key, value in data.items():
            if value is not None:
                setattr(row, key, value)
        # 归档只记时间，不删数据：历史任务的证据、报告、缺陷全都还在
        if archived is True and row.archived_at is None:
            from .lifecycle import check_archive
            check_archive(row_id, "project", row_id)
            row.archived_at = db_now()
        elif archived is False:
            row.archived_at = None
        if row.archived_at:
            row.enabled = False
        if new_owner is not None:
            target = db.session.get(User, new_owner)
            if target is None or not target.enabled or target.role != "tester":
                raise AppError("VALIDATION_ERROR", "项目所有者必须是已启用的测试人员", 400)
        if new_owner is not None and new_owner != row.owner_id:
            previous = row.owner_id
            row.owner_id = new_owner
            # 新 owner 若原本是成员，那条成员行必须消失——两处都表达同一件事就会漂移
            db.session.execute(
                db.delete(ProjectMember).where(
                    ProjectMember.project_id == row.id, ProjectMember.user_id == new_owner
                )
            )
            record(
                "PROJECT_OWNER_TRANSFERRED",
                "转移项目所有者",
                details={"project_id": row.id, "from": previous, "to": new_owner},
            )
        record(
            "PROJECT_UPDATED", "更新平台项目", details={"project_id": row.id, "enabled": data.get("enabled")}
        )
        db.session.commit()
    return response({**public(row), "role": project_role(row.id)})


# 项目成员关系只决定这个项目内的职责，不改变平台账号的全局角色。
@api.route("/projects/<int:row_id>/members", methods=["GET", "POST"])
@protected()
def project_members(row_id):
    """成员管理。能力表里是 manage——能加人就能把陌生人拉进来，属于 owner 职责。"""
    require_project(row_id)
    if request.method in capabilities.READ_METHODS:
        rows = db.session.execute(
            db.select(ProjectMember, User)
            .join(User, User.id == ProjectMember.user_id)
            .where(ProjectMember.project_id == row_id)
            .order_by(ProjectMember.id)
        ).all()
        items = [
            {
                "user_id": member.user_id,
                "username": user.username,
                "role": member.role,
                "enabled": user.enabled,
                "added_by": member.added_by,
                "created_at": member.created_at.isoformat() + "Z",
            }
            for member, user in rows
        ]
        owner = db.session.get(User, db.session.get(Project, row_id).owner_id)
        return response(
            {
                "owner": {"user_id": owner.id, "username": owner.username},
                "items": items,
                "total": len(items),
            }
        )
    data = body(c.MemberInput)
    if data.get("user_id") is None and not data.get("username"):
        raise AppError("VALIDATION_ERROR", "user_id 与 username 至少填一个", 400)
    if data.get("user_id") is not None:
        target = db.session.get(User, data["user_id"])
    else:
        target = db.session.scalar(db.select(User).where(User.username == data["username"]))
    if target is None or not target.enabled:
        raise AppError("VALIDATION_ERROR", "目标用户不存在或已停用", 400)
    project = db.session.get(Project, row_id)
    if target.id == project.owner_id:
        raise AppError("VALIDATION_ERROR", "所有者不需要成员行：owner 由 owner_id 表达", 400)
    member = db.session.scalar(
        db.select(ProjectMember).where(ProjectMember.project_id == row_id, ProjectMember.user_id == target.id)
    )
    if member is None:
        member = ProjectMember(project_id=row_id, user_id=target.id, added_by=g.user.id)
        db.session.add(member)
        event = "MEMBER_ADDED"
    else:
        event = "MEMBER_UPDATED"
    member.role = data["role"]
    db.session.flush()
    record(event, "项目成员变更", details={"project_id": row_id, "user_id": target.id, "role": member.role})
    db.session.commit()
    return response({"user_id": member.user_id, "role": member.role}, 201)


@api.delete("/projects/<int:row_id>/members/<int:user_id>")
@protected()
def project_member_detail(row_id, user_id):
    require_project(row_id)
    member = db.session.scalar(
        db.select(ProjectMember).where(ProjectMember.project_id == row_id, ProjectMember.user_id == user_id)
    )
    if member is None:
        raise AppError("NOT_FOUND", "资源不存在", 404)
    db.session.delete(member)
    record("MEMBER_REMOVED", "移除项目成员", details={"project_id": row_id, "user_id": user_id})
    db.session.commit()
    return response({"user_id": user_id})


# 永久删除先预检，确认后在同一事务内重新检查引用和资源指纹。
@api.route(
    "/projects/<int:row_id>/lifecycle/<string:kind>/<int:target_id>", methods=["GET", "PATCH", "DELETE"]
)
@protected()
def resource_lifecycle(row_id, kind, target_id):
    from . import lifecycle

    writing = request.method not in capabilities.READ_METHODS
    if writing:
        db.session.get(Project, row_id, with_for_update=True, populate_existing=True)
    require_project(row_id)
    row = lifecycle.get_target(row_id, kind, target_id, writing)
    if not writing:
        return response(lifecycle.review(row_id, kind, row))
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        fail("缺少确认参数")
    if request.method == "DELETE":
        return response(
            lifecycle.review(row_id, kind, row, delete=True, confirmation=data.get("confirmation"))
        )
    if not (kind == "dataset" and data.get("action") == "enable") and (
        kind not in {"project", "case"} or data.get("action") not in ("archive", "restore", "enable")
    ):
        fail("不支持的资源操作")
    action = data["action"]
    if action == "archive" and not row.archived_at:
        lifecycle.check_archive(row_id, kind, target_id)
        row.archived_at = db_now()
        row.enabled = False
    elif action == "restore" and row.archived_at:
        row.archived_at = None
        row.enabled = False
    elif action == "enable" and not getattr(row, "archived_at", None) and not row.enabled:
        row.enabled = True
    else:
        raise AppError("RESOURCE_CHANGED", "状态已变化，请刷新后重试", 409)
    record(
        "RESOURCE_" + action.upper(),
        "变更资源状态",
        details={"kind": kind, "project_id": row_id, "resource_id": row.id},
    )
    db.session.commit()
    return response(public(row))
# endregion


# region 项目访问地址与允许来源
# 测试项目管理中的默认环境提供 base_url 和 allowed_origins。实际分配的隔离环境可以覆盖访问入口。
@api.route("/projects/<int:row_id>/environment", methods=["GET", "PUT"])
@protected()
def environment(row_id):
    require_project(row_id)
    row = db.session.scalar(db.select(EnvironmentConfig).where(EnvironmentConfig.project_id == row_id))
    if request.method == "PUT":
        data = body(c.EnvironmentInput)
        validate_environment(data)
        if not row:
            row = EnvironmentConfig(project_id=row_id)
            db.session.add(row)
        for k, v in data.items():
            setattr(row, k, v)
        record("ENVIRONMENT_UPDATED", "更新项目默认访问环境", details={"project_id": row_id})
        db.session.commit()
    return response(public(row))
# endregion


# region 自动化执行环境管理
# ExecutionInput 校验运行参数。浏览器与超时随任务提交冻结，claim 领取任务时另读最新并发上限。
@api.route("/settings/execution", methods=["GET", "PUT"])
@protected(admin=True)
def settings():
    row = keyword_policy.settings_row(lock=request.method == "PUT")
    if request.method == "PUT":
        config = body(c.ExecutionInput)
        row.config = {**row.config, **config}
        record("EXECUTION_UPDATED", "管理员更新执行配置，新提交生效", details=config)
        db.session.commit()
    return response(
        c.ExecutionInput.model_validate(
            {k: v for k, v in row.config.items() if k in c.ExecutionInput.model_fields}
        ).model_dump()
    )


# 这里返回项目可选择的隔离环境及占用状态，浏览器运行参数由 settings 单独配置。
@api.get("/projects/<int:project_id>/execution-environments")
@protected()
def execution_environments(project_id):
    require_project(project_id)
    rows = db.session.scalars(
        db.select(Environment)
        .where(
            db.or_(Environment.project_id.is_(None), Environment.project_id == project_id),
            Environment.code != "env_a",
        )
        .order_by(Environment.id)
    )
    return response([{"code": row.code, "status": row.status} for row in rows])
# endregion


# region 关键字管理 · 测试关键字目录管理
# keywords 返回内置规则、分类和说明，keyword 保存启停状态和附加限制。执行方法按编码在 Engine.EXECUTORS 中注册。
@api.get("/keywords")
@protected()
def keywords():
    rules = keyword_policy.policies()
    return response(
        paginate(
            db.select(Keyword).order_by(Keyword.code),
            lambda row: {**keyword_view(row), **keyword_policy.describe(row.code, rules)},
        )
    )


# 关键字管理 · 保存关键字策略
# 更新目录说明、启停状态和附加策略时共享事务，防止表单只保存了一部分。
@api.patch("/keywords/<string:code>")
@protected(admin=True)
def keyword(code):
    row = db.session.get(Keyword, code)
    if not row:
        raise AppError("NOT_FOUND", "关键字不存在", 404)
    data = body(c.KeywordInput)
    policy = data.pop("policy")
    if policy:
        keyword_policy.update_policy(code, policy)
    for k, v in data.items():
        setattr(row, k, v)
    record(
        "KEYWORD_UPDATED",
        "管理员更新关键字目录",
        details={"keyword": row.code, "enabled": row.enabled, "policy": policy},
    )
    db.session.commit()
    return response({**keyword_view(row), **keyword_policy.describe(row.code, keyword_policy.policies())})
# endregion


# region 界面元素 · 预置页面与控件导入
# 空项目可从静态资源导入预置页面与控件，无需连接被测网站。
@api.post("/projects/<int:row_id>/asset-catalog")
@protected()
def install_asset_catalog(row_id):
    from .asset_catalog import install

    require_project(row_id)
    db.session.scalar(db.select(Project.id).where(Project.id == row_id).with_for_update())
    if db.session.scalar(db.select(Page.id).where(Page.project_id == row_id)):
        fail("仅支持导入到尚未添加页面的项目")
    count = install(row_id)
    record("CATALOG_INSTALLED", "导入设备资产系统页面和控件", details={"project_id": row_id})
    db.session.commit()
    return response({"pages": count}, 201)
# endregion


# region 界面元素 · 页面与元素管理
# 页面按项目保存，元素按页面保存。用例步骤引用元素编号，提交时由 frozen_element 复制主备定位信息。
@api.route("/projects/<int:row_id>/pages", methods=["GET", "POST"])
@protected()
def pages(row_id):
    # 页面只保存站内路径，执行时再结合所分配环境的地址。拒绝以双斜杠开头的外部地址。
    require_project(row_id)
    if request.method in capabilities.READ_METHODS:
        return response(paginate(db.select(Page).where(Page.project_id == row_id).order_by(Page.id)))
    data = body(c.PageInput)
    if not data["path"].startswith("/") or data["path"].startswith("//"):
        fail("页面路径必须是项目内相对根路径")
    row = Page(project_id=row_id, **data)
    db.session.add(row)
    db.session.commit()
    return response(public(row), 201)


# 界面元素 · 主备定位保存
# element.id 由主记录生成，备用定位通过 element_id 关联。新增和编辑共用这段逻辑。
def replace_locators(element, locators):
    # 主定位保存在 Element 上。备用定位按整组替换，与元素变更一起提交。
    db.session.execute(db.delete(ElementLocator).where(ElementLocator.element_id == element.id))
    for item in locators or []:
        db.session.add(
            ElementLocator(
                element_id=element.id,
                priority=item["priority"],
                kind=item["kind"],
                value=item["value"],
            )
        )


# 界面元素 · 按页面创建控件或状态
# parent_id 是页面编号。先从页面确定项目权限，再按 model 选择对应的输入校验和写入逻辑。
def child_assets(parent_id, model, schema):
    page = resource(Page, parent_id)
    if request.method in capabilities.READ_METHODS:
        return response(paginate(db.select(model).where(model.page_id == page.id).order_by(model.id)))
    data = body(schema)
    locators = []
    if model is Element:
        validate_element(data)
        locators = data.pop("locators", [])
    else:
        validate_rule(data["rule"], page.project_id)
    row = model(page_id=page.id, project_id=page.project_id, **data)
    db.session.add(row)
    # 先取得新元素的主键以关联备用定位。任一定位保存失败时，调用方仍可回滚整组变更。
    db.session.flush()
    if model is Element and locators:
        replace_locators(row, locators)
    db.session.commit()
    return response(public(row), 201)


# 界面元素 · 元素列表与新增入口
@api.route("/pages/<int:row_id>/elements", methods=["GET", "POST"])
@protected()
def elements(row_id):
    # 元素名称和主定位随 Element 保存，child_assets 从父页面确定项目，再由 replace_locators 写入备用定位。
    return child_assets(row_id, Element, c.ElementInput)


@api.route("/pages/<int:row_id>/states", methods=["GET", "POST"])
@protected()
def states(row_id):
    return child_assets(row_id, PageState, c.StateInput)


# 执行任务 · 提交前预检
# 提交前预检按选中的用例汇总依赖与环境条件，具体检查由 preflight.inspect 执行。
@api.get("/projects/<int:row_id>/preflight")
@protected()
def project_preflight(row_id):
    """提交前预检：把跑到一半才炸的前提，在点提交之前一次说清。

    `case_ids` 用逗号分隔（GET 便于前端在选用例时实时刷新，不用造 POST）。
    返回的每条都带 level / code / 人话 / 去哪儿改；`blocked` 为真时前端禁用提交。
    """
    require_project(row_id)
    raw = (request.args.get("case_ids") or "").strip()
    case_ids = [int(part) for part in raw.split(",") if part.strip().isdigit()]
    if not case_ids:
        return response({"items": [], "blocked": False, "block_count": 0, "warn_count": 0, "case_count": 0})
    return response(preflight.inspect(row_id, case_ids))


@api.get("/projects/<int:row_id>/snapshots")
@protected()
def project_snapshots(row_id):
    """可用快照清单。

    用例表单要选「场景快照」（`scenario_loan_pending` 这类写用例起点）。没有这条接口，
    名字只能靠人记——写错不会在保存时报错，而是提交任务、租环境、restore 时才发现快照不存在，
    那时已经排了队。
    """
    require_project(row_id)
    rows = db.session.scalars(db.select(Snapshot).where(Snapshot.enabled).order_by(Snapshot.code)).all()
    items = []
    for row in rows:
        item = {"code": row.code, "tables": len(row.row_counts or {}), "checksum": row.checksum[:12]}
        # meta.json 是快照本体的真相：结构/种子/适用 profile/上传清单都在里面。
        # 平台行只存摘要，重建过快照但没回写行时，以 meta 为准并显式标出「行未更新」。
        meta_path = Path(row.dump_path or "") / "meta.json"
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            meta = None
        if meta:
            item.update(
                {
                    "schemaVersion": meta.get("schema_version") or "",
                    "seedVersion": meta.get("seed_version") or "",
                    "profile": meta.get("profile") or "",
                    "uploads": (meta.get("uploads") or {}).get("files", 0),
                    "builtAt": meta.get("built_at"),
                }
            )
        else:
            item["metaMissing"] = True
        items.append(item)
    return response({"items": items})
# endregion


# region 界面元素 · 元素扫描、导入与交互式拾取
# 元素扫描按被测账号的角色收集可见控件。候选项经用户确认后才进入元素库。
@api.post("/projects/<int:row_id>/elements/scan")
@protected()
def element_scan(row_id):
    """带登录态扫一遍页面，返回候选（不落库）。

    必须给 role：不同角色看到的 DOM 不同，`v-hasPermi` 直接把按钮从 DOM 里删掉，
    所以"审计看不到新增设备入口"这件事，扫一次就能变成可检查的资产。
    """
    require_project(row_id)
    data = body(c.ElementScanInput)
    result = element_capture.scan(row_id, data["page_id"], data["role"], data["timeout_ms"])
    record(
        "ELEMENT_SCANNED",
        "按角色扫描页面元素",
        details={
            "project_id": row_id,
            "page_id": data["page_id"],
            "role": data["role"],
            **result["stats"],
        },
    )
    db.session.commit()
    return response(result)


# 界面元素 · 确认导入
@api.post("/projects/<int:row_id>/elements/import")
@protected()
def element_import(row_id):
    # 只导入用户选中的候选项。同一页面按名称匹配已有元素，返回新增、更新与拒绝数量。
    """把勾选的候选落库：同页同名更新，不重复建（扫描本身可重复）。"""
    require_project(row_id)
    data = body(c.ElementImportInput)
    result = element_capture.apply(row_id, data["page_id"], data["items"])
    record(
        "ELEMENT_IMPORTED",
        "导入扫描出的元素",
        details={
            "project_id": row_id,
            "page_id": data["page_id"],
            **{k: result[k] for k in ("created", "updated", "skipped")},
        },
    )
    db.session.commit()
    return response(result)


# 界面元素 · 启动交互式拾取
# 浏览器会话跨请求保留，后续读取、采集和停止都要带上同一项目和会话编号。
@api.post("/projects/<int:row_id>/elements/pick/start")
@protected()
def element_pick_start(row_id):
    """开一个窗口模式的拾取会话（真的会弹出一个 Chromium 窗口）。"""
    require_project(row_id)
    data = body(c.ElementPickStartInput)
    view = element_capture.pick_start(row_id, data["page_id"], data["role"])
    record(
        "ELEMENT_PICK_STARTED",
        "开启元素点选拾取会话",
        details={
            "project_id": row_id,
            "page_id": data["page_id"],
            "role": data["role"],
            "session_id": view["session_id"],
        },
    )
    db.session.commit()
    return response(view)


@api.get("/projects/<int:row_id>/elements/pick/<session_id>")
@protected()
def element_pick_get(row_id, session_id):
    """轮询：用户在那个窗口里点了什么、会话进行到哪一步。"""
    require_project(row_id)
    return response(element_capture.pick_get(row_id, session_id))


@api.get("/projects/<int:row_id>/elements/pick/<session_id>/collect")
@protected()
def element_pick_collect(row_id, session_id):
    """把会话里已采集到且验证唯一的候选收成一份可导入清单。"""
    require_project(row_id)
    return response(element_capture.pick_summary(row_id, session_id))


@api.post("/projects/<int:row_id>/elements/pick/<session_id>/command")
@protected()
def element_pick_command(row_id, session_id):
    """给窗口发命令：capture_all 一次收走当前窗口（含已打开的弹窗）里所有元素。"""
    require_project(row_id)
    data = body(c.ElementPickCommandInput)
    element_capture.pick_command(row_id, session_id, data["action"])
    record(
        "ELEMENT_PICK_COMMAND",
        "向拾取会话发送命令",
        details={"project_id": row_id, "session_id": session_id, "action": data["action"]},
    )
    db.session.commit()
    return response(element_capture.pick_get(row_id, session_id))


@api.post("/projects/<int:row_id>/elements/pick/<session_id>/stop")
@protected()
def element_pick_stop(row_id, session_id):
    require_project(row_id)
    result = element_capture.pick_stop(row_id, session_id)
    record(
        "ELEMENT_PICK_STOPPED",
        "结束元素点选拾取会话",
        details={"project_id": row_id, "session_id": session_id},
    )
    db.session.commit()
    return response(result)


@api.post("/projects/<int:row_id>/state-probe")
@protected()
def state_probe_run(row_id):
    """状态枚举探测：一次只读 GROUP BY，出"死状态 / 幽灵状态"清单。"""
    require_project(row_id)
    data = body(c.StateProbeInput)
    result = state_probe.run(row_id, data["table"], data["column"], data["expected"], data["limit"])
    record(
        "STATE_PROBED",
        "状态枚举探测",
        details={
            "project_id": row_id,
            "table": data["table"],
            "column": data["column"],
            "distinct": result["distinct"],
            "dead": len(result["dead"]),
            "ghost": len(result["ghost"]),
        },
    )
    db.session.commit()
    return response(result)
# endregion


# region 项目适配、权限用例与覆盖报告
# 项目配置兼容 RuoYi 路径登录及旧版资源定位。
@api.route("/projects/<int:row_id>/profile", methods=["GET", "PUT"])
@protected()
def project_profile(row_id):
    require_project(row_id)
    row = db.session.scalar(db.select(ProjectProfile).where(ProjectProfile.project_id == row_id))
    if request.method in capabilities.READ_METHODS:
        return response(public(row) if row else None)
    data = body(c.ProfileInput)
    strategy = data["login_strategy"]
    if "login_path" in strategy or "success_path" in strategy:
        data["login_strategy"] = c.LoginPaths.model_validate(strategy).model_dump()
    elif set(strategy) - {"page", "username", "password", "submit", "success"}:
        fail("登录策略含未知字段")
    for key in ("page", "username", "password", "submit", "success"):
        if key in strategy and (not isinstance(strategy[key], str) or not strategy[key].strip()):
            fail("登录策略字段必须为非空字符串")
    if any(not isinstance(item, str) or not item.strip() for item in data["capabilities"]):
        fail("能力标识不能为空白")
    if row is None:
        row = ProjectProfile(project_id=row_id)
        db.session.add(row)
    for key, value in data.items():
        setattr(row, key, value)
    record(
        "PROFILE_UPDATED",
        "更新项目变体配置",
        details={"project_id": row_id, "variant_code": data["variant_code"]},
    )
    db.session.commit()
    return response(public(row))


@api.route("/projects/<int:row_id>/authz/endpoints", methods=["GET", "POST"])
@protected()
def authz_endpoints(row_id):
    """接口清单：导入一次，跟着项目走。

    平台不去猜被测仓库里有哪些接口——清单由扫描脚本导入，之后的判定都以它为准。
    """
    require_project(row_id)
    if request.method in capabilities.READ_METHODS:
        rows = db.session.scalars(
            db.select(AuthzEndpoint).where(AuthzEndpoint.project_id == row_id).order_by(AuthzEndpoint.id)
        )
        return response({"items": [public(row) for row in rows]})
    data = body(c.AuthzEndpointsInput)
    result = authz.import_endpoints(row_id, data["items"])
    record("AUTHZ_ENDPOINTS_IMPORTED", "导入接口清单", details={"project_id": row_id, **result})
    db.session.commit()
    return response(result)


@api.post("/projects/<int:row_id>/authz/generate")
@protected()
def authz_generate(row_id):
    """按角色生成"逐接口"用例：一个接口一条，失败互相隔离。"""
    require_project(row_id)
    data = body(c.AuthzGenerateInput)
    try:
        result = authz.generate_cases(
            row_id,
            data["role"],
            api_prefix=data["api_prefix"],
            expect_code=data["expect_code"],
            only_mutating=data["only_mutating"],
        )
    except AppError:
        db.session.rollback()
        raise
    record(
        "AUTHZ_CASES_GENERATED",
        "生成越权用例",
        details={
            "project_id": row_id,
            "role": data["role"],
            "created": result["created"],
            "updated": result["updated"],
            "disabled": result["disabled"],
        },
    )
    db.session.commit()
    return response(result)


@api.get("/projects/<int:row_id>/authz/report")
@protected()
def authz_report(row_id):
    """把一次任务摊成差异表。判定在报告里，不写死在用例里——改期望不用重建用例。"""
    require_project(row_id)
    task_id = request.args.get("task_id", type=int)
    if not task_id:
        fail("必须指定 task_id")
    task = resource(Task, task_id)
    if task.project_id != row_id:
        raise AppError("NOT_FOUND", "任务不属于该项目", 404)
    return response(authz.report(task_id))
# endregion


# region 需求管理与用例覆盖矩阵
# 需求描述要验证的业务目标。用例关联关系由 requirement_cases 维护，覆盖率由矩阵计算。
@api.route("/projects/<int:row_id>/requirements", methods=["GET", "POST"])
@protected()
def project_requirements(row_id):
    """需求条目：验收矩阵的行。列表连 case_ids 一起返回——否则要知道关联了谁得逐行点开。"""
    if request.method in capabilities.READ_METHODS:
        require_project(row_id)
        rows = db.session.scalars(
            db.select(Requirement)
            .where(Requirement.project_id == row_id)
            .order_by(Requirement.domain, Requirement.code)
        ).all()
        links = requirements.cases_of_requirements(row_id)
        return response(
            {
                "items": [
                    {**public(row), "case_ids": [item["id"] for item in links.get(row.id, [])]}
                    for row in rows
                ],
                "total": len(rows),
            }
        )
    data = body(c.RequirementInput)
    require_project(row_id)
    row = Requirement(project_id=row_id, **data)
    db.session.add(row)
    commit_requirement()
    record(
        "REQUIREMENT_CREATED",
        "新增需求条目",
        details={"requirement_id": row.id, "code": row.code, "domain": row.domain},
    )
    db.session.commit()
    return response({**public(row), "case_ids": []}, 201)


def commit_requirement():
    """需求编码在项目内唯一。撞了要给"编码重复"，不能让 500 把原因吞掉。"""
    try:
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        raise AppError("REQUIREMENT_CODE_TAKEN", "该项目的需求编码已存在", 409) from None


@api.route("/requirements/<int:row_id>", methods=["GET", "PATCH", "DELETE"])
@protected()
def requirement_detail(row_id):
    row = resource(Requirement, row_id)
    if request.method in capabilities.READ_METHODS:
        links = requirements.cases_of_requirements(row.project_id).get(row.id, [])
        return response({**public(row), "case_ids": [item["id"] for item in links]})
    if request.method == "DELETE":
        row.enabled = False
        record("REQUIREMENT_DISABLED", "停用需求条目", details={"requirement_id": row.id})
        db.session.commit()
        return response(public(row))
    data = body(c.RequirementInput)
    for key, value in data.items():
        setattr(row, key, value)
    commit_requirement()
    record("REQUIREMENT_UPDATED", "维护需求条目", details={"requirement_id": row.id})
    db.session.commit()
    return response(public(row))


@api.put("/requirements/<int:row_id>/cases")
@protected()
def requirement_cases(row_id):
    """替换需求与用例的关联。关联是"验收主张"，所以只有测试人员能改（管理员只读）。"""
    row = resource(Requirement, row_id)
    unique = sorted(set(body(c.RequirementCasesInput)["case_ids"]))
    if unique:
        cases = db.session.scalars(db.select(TestCase).where(TestCase.id.in_(unique))).all()
        if len(cases) != len(unique) or any(case.project_id != row.project_id for case in cases):
            raise AppError("NOT_FOUND", "用例不存在或不属于该项目", 404)
    db.session.execute(db.delete(CaseRequirement).where(CaseRequirement.requirement_id == row.id))
    for case_id in unique:
        db.session.add(CaseRequirement(case_id=case_id, requirement_id=row.id))
    record(
        "REQUIREMENT_CASES_REPLACED",
        "调整需求与用例的关联",
        details={"requirement_id": row.id, "cases": len(unique)},
    )
    db.session.commit()
    return response({"id": row.id, "case_ids": unique})


@api.get("/projects/<int:row_id>/requirements/matrix")
@protected()
def requirement_matrix(row_id):
    """验收矩阵：行=需求，列=域，格=最近一次结论。三个覆盖口径同时在 summary 里。"""
    require_project(row_id)
    return response(requirements.matrix(row_id))
# endregion


# region 数据清理、业务术语与登录角色
@api.route("/projects/<int:row_id>/cleanup", methods=["POST"])
@protected()
def project_cleanup(row_id):
    """按谓词清理自动化数据。默认 `dry_run=true`，只报数不删。

    写用例必然改数据，而清理方式原来只有"恢复整库快照"——同一环境上别人的结果一起没了。
    有了这条，项目自己声明能删哪些表 + 每条谓词必须锚定可判定标识，
    "跑第二遍"才变成一个可以随手做的动作。
    """
    require_project(row_id)
    data = body(c.CleanupInput)
    current = db.session.scalar(db.select(ProjectProfile).where(ProjectProfile.project_id == row_id))
    declared = cleanup.config_of(current.cleanup if current else None)
    if not declared["tables"]:
        fail("项目尚未声明清理范围（profile.cleanup.tables），任何表都不允许清理")
    raw = (current.datasource if current else None) or {}
    try:
        config = datasource.config_of(raw)
    except datasource.DatasourceError as exc:
        fail(f"数据源配置不合法：{exc}")
    if not config:
        fail("项目尚未启用数据源，无法清理")
    secret_name = raw.get("secret_name")
    if not secret_name:
        fail("数据源缺少 secret_name：密码必须走项目凭据")
    password = decrypt_secret(secret_by_name(row_id, secret_name))
    try:
        result = cleanup.run(
            config,
            password,
            [dict(rule) for rule in data["rules"]],
            declared["tables"],
            dry_run=data["dry_run"],
            max_rows=data["max_rows"] or declared["max_rows"],
        )
    except cleanup.CleanupError as exc:
        raise AppError(exc.code, str(exc), 400) from None
    record(
        "CLEANUP_" + ("DRY_RUN" if result["dry_run"] else "APPLIED"),
        "按谓词清理自动化数据",
        details={"project_id": row_id, **result},
    )
    db.session.commit()
    return response({**result, "allowed_tables": declared["tables"]})


@api.route("/projects/<int:row_id>/terms", methods=["GET", "POST"])
@protected()
def terms(row_id):
    require_project(row_id)
    if request.method in capabilities.READ_METHODS:
        return response(paginate(db.select(Term).where(Term.project_id == row_id).order_by(Term.term_key)))
    data = body(c.TermInput)
    row = db.session.scalar(
        db.select(Term).where(Term.project_id == row_id, Term.term_key == data["term_key"])
    )
    created = row is None
    if created:
        row = Term(project_id=row_id, **data)
        db.session.add(row)
    else:
        row.term_value, row.remark = data["term_value"], data["remark"]
    record("TERM_UPSERTED", "维护术语字典", details={"project_id": row_id, "term": data["term_key"]})
    db.session.commit()
    return response(public(row), 201 if created else 200)


@api.route("/terms/<int:row_id>", methods=["PATCH", "DELETE"])
@protected()
def term_detail(row_id):
    row = resource(Term, row_id)
    if request.method == "DELETE":
        db.session.delete(row)
        record("TERM_DELETED", "删除术语", details={"project_id": row.project_id, "term": row.term_key})
        db.session.commit()
        return response({"deleted": row_id})
    data = body(c.TermInput)
    if data["term_key"] != row.term_key:
        fail("术语键不允许改名；请删除后重建")
    row.term_value, row.remark = data["term_value"], data["remark"]
    record("TERM_UPDATED", "更新术语", details={"project_id": row.project_id, "term": row.term_key})
    db.session.commit()
    return response(public(row))


def set_login_paths(project_id, paths):
    db.session.scalar(db.select(Project.id).where(Project.id == project_id).with_for_update())
    profile = db.session.scalar(
        db.select(ProjectProfile).where(ProjectProfile.project_id == project_id).with_for_update()
    )
    if profile is None:
        profile = ProjectProfile(project_id=project_id)
        db.session.add(profile)
    profile.login_strategy = paths
    record("LOGIN_PATHS_UPDATED", "更新网页登录路径", details={"project_id": project_id})


@api.put("/projects/<int:row_id>/login-paths")
@protected()
def update_login_paths(row_id):
    require_project(row_id)
    paths = body(c.LoginPaths)
    set_login_paths(row_id, paths)
    db.session.commit()
    return response(paths)


@api.post("/projects/<int:row_id>/login-accounts")
@protected()
def add_login_account(row_id):
    require_project(row_id)
    data = body(c.LoginAccount)
    role = data["role_key"]
    prefix = f"login.{role}"
    if db.session.scalar(
        db.select(RoleBinding.id).where(RoleBinding.project_id == row_id, RoleBinding.role_key == role)
    ):
        fail("该登录角色已绑定")
    if data["paths"] is not None:
        set_login_paths(row_id, data["paths"])
    for field in ("username", "password"):
        db.session.add(
            SecretConfig(
                project_id=row_id,
                name=f"{prefix}.{field}",
                ciphertext=encrypt_secret(row_id, f"{prefix}.{field}", data[field]),
                enabled=True,
            )
        )
    db.session.add(RoleBinding(project_id=row_id, role_key=role, secret_name=prefix))
    record("ROLE_BOUND", "配置项目登录角色", details={"project_id": row_id, "role": role})
    db.session.commit()
    return response({"role_key": role}, 201)


@api.route("/projects/<int:row_id>/roles", methods=["GET", "POST"])
@protected()
def roles(row_id):
    require_project(row_id)
    if request.method in capabilities.READ_METHODS:
        return response(
            paginate(
                db.select(RoleBinding).where(RoleBinding.project_id == row_id).order_by(RoleBinding.role_key)
            )
        )
    data = body(c.RoleBindingInput)
    row = db.session.scalar(
        db.select(RoleBinding).where(
            RoleBinding.project_id == row_id, RoleBinding.role_key == data["role_key"]
        )
    )
    created = row is None
    if created:
        row = RoleBinding(project_id=row_id, **data)
        db.session.add(row)
    else:
        row.secret_name = data["secret_name"]
    record("ROLE_BOUND", "维护逻辑角色与凭据绑定", details={"project_id": row_id, "role": data["role_key"]})
    db.session.commit()
    return response(public(row), 201 if created else 200)


@api.route("/roles/<int:row_id>", methods=["DELETE"])
@protected()
def role_detail(row_id):
    row = resource(RoleBinding, row_id)
    db.session.delete(row)
    record("ROLE_UNBOUND", "解除逻辑角色绑定", details={"project_id": row.project_id, "role": row.role_key})
    db.session.commit()
    return response({"deleted": row_id})
# endregion


# region 测试用例 · 数据集、测试套件与用例依赖
def dataset_columns(data):
    columns = data["columns"]
    if len(set(columns)) != len(columns):
        fail("数据列名不能重复")
    for column in columns:
        if not column.isupper() or not column.replace("_", "").isalnum() or len(column) > 32:
            fail("数据列名必须是大写标识（A–Z、0–9、下划线，最长 32）")
    return columns


@api.route("/projects/<int:row_id>/datasets", methods=["GET", "POST"])
@protected()
def datasets(row_id):
    require_project(row_id)
    if request.method in capabilities.READ_METHODS:
        return response(paginate(db.select(Dataset).where(Dataset.project_id == row_id).order_by(Dataset.id)))
    data = body(c.DatasetInput)
    dataset_columns(data)
    row = Dataset(project_id=row_id, **data)
    db.session.add(row)
    record("DATASET_CREATED", "创建数据集", details={"project_id": row_id, "code": data["code"]})
    db.session.commit()
    return response(public(row), 201)


@api.route("/datasets/<int:row_id>", methods=["GET", "PATCH", "DELETE"])
@protected()
def dataset_detail(row_id):
    row = resource(Dataset, row_id)
    if request.method in capabilities.READ_METHODS:
        rows = db.session.scalars(
            db.select(DatasetRow).where(DatasetRow.dataset_id == row.id).order_by(DatasetRow.row_no)
        ).all()
        return response({**public(row), "rows": [public(item) for item in rows]})
    if request.method == "DELETE":
        if db.session.scalar(
            db.select(TestCase.id).where(TestCase.dataset_id == row.id, TestCase.enabled).limit(1)
        ):
            raise AppError("RESOURCE_REFERENCED", "数据集被启用用例引用", 409)
        row.enabled = False
        record("DATASET_DISABLED", "停用数据集", details={"dataset_id": row.id})
        db.session.commit()
        return response(public(row))
    data = body(c.DatasetInput)
    dataset_columns(data)
    used = db.session.scalar(
        db.select(func.count()).select_from(DatasetRow).where(DatasetRow.dataset_id == row.id)
    )
    if used and set(data["columns"]) != set(row.columns):
        fail("数据集已有行，不能修改列集合；请先清空行")
    for key, value in data.items():
        setattr(row, key, value)
    record("DATASET_UPDATED", "更新数据集", details={"dataset_id": row.id})
    db.session.commit()
    return response(public(row))


@api.route("/datasets/<int:row_id>/rows", methods=["GET", "PUT"])
@protected()
def dataset_rows(row_id):
    row = resource(Dataset, row_id)
    if request.method in capabilities.READ_METHODS:
        rows = db.session.scalars(
            db.select(DatasetRow).where(DatasetRow.dataset_id == row.id).order_by(DatasetRow.row_no)
        ).all()
        return response([public(item) for item in rows])
    data = body(c.DatasetRowsInput)
    numbers = [item["row_no"] for item in data["rows"]]
    if len(set(numbers)) != len(numbers):
        fail("数据行号不能重复")
    if sorted(numbers) != list(range(1, len(numbers) + 1)):
        fail("数据行号必须从 1 连续排列")
    allowed = set(row.columns)
    for item in data["rows"]:
        if set(item["values"]) - allowed:
            fail("数据行包含未声明的列")
        if any(not isinstance(value, str) for value in item["values"].values()):
            fail("数据行的值必须是字符串")
    db.session.execute(db.delete(DatasetRow).where(DatasetRow.dataset_id == row.id))
    for item in data["rows"]:
        db.session.add(
            DatasetRow(
                dataset_id=row.id,
                row_no=item["row_no"],
                values_json=item["values"],
                enabled=item["enabled"],
            )
        )
    record(
        "DATASET_ROWS_REPLACED", "整组替换数据行", details={"dataset_id": row.id, "rows": len(data["rows"])}
    )
    db.session.commit()
    return response({"rows": len(data["rows"])})


@api.route("/projects/<int:row_id>/suites", methods=["GET", "POST"])
@protected()
def suites(row_id):
    require_project(row_id)
    if request.method in capabilities.READ_METHODS:
        return response(paginate(db.select(Suite).where(Suite.project_id == row_id).order_by(Suite.id)))
    data = body(c.SuiteInput)
    row = Suite(project_id=row_id, **data)
    db.session.add(row)
    record("SUITE_CREATED", "创建套件", details={"project_id": row_id, "code": data["code"]})
    db.session.commit()
    return response(public(row), 201)


def suite_cases(row):
    rows = db.session.scalars(
        db.select(SuiteCase).where(SuiteCase.suite_id == row.id).order_by(SuiteCase.sort_no, SuiteCase.id)
    ).all()
    return [item.case_id for item in rows]


@api.route("/suites/<int:row_id>", methods=["GET", "PATCH", "DELETE"])
@protected()
def suite_detail(row_id):
    row = resource(Suite, row_id)
    if request.method in capabilities.READ_METHODS:
        return response({**public(row), "case_ids": suite_cases(row)})
    if request.method == "DELETE":
        row.enabled = False
        record("SUITE_DISABLED", "停用套件", details={"suite_id": row.id})
        db.session.commit()
        return response(public(row))
    data = body(c.SuiteInput)
    for key, value in data.items():
        setattr(row, key, value)
    record("SUITE_UPDATED", "更新套件", details={"suite_id": row.id})
    db.session.commit()
    return response(public(row))


@api.route("/suites/<int:row_id>/cases", methods=["GET", "PUT"])
@protected()
def suite_case_list(row_id):
    row = resource(Suite, row_id)
    if request.method in capabilities.READ_METHODS:
        return response({"case_ids": suite_cases(row)})
    data = body(c.SuiteCasesInput)
    ids = data["case_ids"]
    if len(set(ids)) != len(ids):
        fail("套件内用例不能重复")
    for case_id in ids:
        case = db.session.get(TestCase, case_id)
        if case is None or case.project_id != row.project_id:
            fail("套件只能包含同项目的用例")
    db.session.execute(db.delete(SuiteCase).where(SuiteCase.suite_id == row.id))
    for index, case_id in enumerate(ids):
        db.session.add(SuiteCase(suite_id=row.id, case_id=case_id, sort_no=index))
    record("SUITE_CASES_REPLACED", "整组替换套件用例", details={"suite_id": row.id, "cases": len(ids)})
    db.session.commit()
    return response({"case_ids": ids})


# 测试用例 · 前置用例关系
# 依赖决定执行顺序。需要检查循环依赖，否则可能出现两个用例互相等待的情况。
@api.route("/test-cases/<int:row_id>/dependencies", methods=["GET", "PUT"])
@protected()
def case_dependencies(row_id):
    case = resource(TestCase, row_id)
    if request.method in capabilities.READ_METHODS:
        rows = db.session.scalars(db.select(CaseDependency).where(CaseDependency.case_id == case.id)).all()
        return response({"depends_on": [item.depends_on for item in rows]})
    data = body(c.CaseDependenciesInput)
    ids = data["depends_on"]
    if case.id in ids:
        fail("用例不能依赖自身")
    if len(set(ids)) != len(ids):
        fail("依赖不能重复")
    for dep in ids:
        other = db.session.get(TestCase, dep)
        if other is None or other.project_id != case.project_id:
            fail("依赖用例必须属于同一项目")
    graph = {}
    for item in db.session.scalars(db.select(CaseDependency).where(CaseDependency.case_id != case.id)).all():
        if item.case_id in ids or item.depends_on in ids:
            graph.setdefault(item.case_id, set()).add(item.depends_on)
    graph[case.id] = set(ids)
    seen, stack = set(), set()

    def visit(node):
        if node in seen:
            return
        if node in stack:
            fail("依赖关系存在环")
        stack.add(node)
        for nxt in graph.get(node, ()):
            visit(nxt)
        stack.discard(node)
        seen.add(node)

    for node in list(graph):
        visit(node)
    db.session.execute(db.delete(CaseDependency).where(CaseDependency.case_id == case.id))
    for dep in ids:
        db.session.add(CaseDependency(case_id=case.id, depends_on=dep))
    record("CASE_DEPENDENCIES_REPLACED", "整组替换用例依赖", details={"case_id": case.id, "depends_on": ids})
    db.session.commit()
    return response({"depends_on": ids})
# endregion


# 用例基本资料和有序步骤分别维护。只有用例名称还不能执行浏览器操作。


# region 测试用例 · 测试用例查询与创建
@api.route("/test-cases", methods=["GET", "POST"])
@protected()
def cases():
    if request.method in capabilities.READ_METHODS:
        project_id = request.args.get("project_id", type=int)
        if not project_id:
            fail("必须指定 project_id")
        require_project(project_id)
        page = paginate(
            db.select(TestCase).where(TestCase.project_id == project_id).order_by(TestCase.id),
            transform=lambda row: row,
        )

        # 只统计当前页这批编号。一次查出相关记录，避免每显示一行用例就额外查一遍数据库。
        # 列表上直接看出"这条用例由几个板块、多少步组成"：一条完整链路几十步，
        # 名字又都长得差不多，不显示结构等于让人逐条点进去数。
        # 一条聚合查询覆盖整页（按 case_id + 板块分组），不按行各查一次。
        ids = [row.id for row in page["items"]]
        stats = {}
        if ids:
            rows = db.session.execute(
                db.select(
                    TestCaseStep.case_id,
                    TestCaseStep.section,
                    func.count().label("steps"),
                    func.count(sql_case((TestCaseStep.enabled, 1))).label("enabled_steps"),
                    func.min(TestCaseStep.step_no).label("first"),
                )
                .where(TestCaseStep.case_id.in_(ids))
                .group_by(TestCaseStep.case_id, TestCaseStep.section)
                .order_by(TestCaseStep.case_id, func.min(TestCaseStep.step_no))
            ).all()

            # 相同用例可能包含多个板块。按 case_id 累加总步数和启用步数，
            # 名称存在也可能没有可执行步骤。
            for case_id, section, steps, enabled_steps, _first in rows:
                entry = stats.setdefault(case_id, {"step_count": 0, "enabled_step_count": 0, "sections": []})
                entry["step_count"] += int(steps)
                entry["enabled_step_count"] += int(enabled_steps)
                if section:
                    entry["sections"].append({"name": section, "steps": int(steps)})

        # “最近编辑”来自用例版本，“最近执行”来自已运行的结果。
        # 修改了用例不会自动产生新的测试报告。
        # "谁最后改的"：管理员对用例只读之后，用例在项目内共享，没有归属人，
        # 版本表是唯一能回答这个问题的地方。整页两次查询，不按行各查一次。
        edits = versioning.last_edits(ids)
        latest = requirements.latest_results(project_id, case_ids=ids, task_kind="TEST_RUN") if ids else {}
        editor_ids = {entry["by_id"] for entry in edits.values() if entry.get("by_id")}
        editors = {}
        if editor_ids:
            editors = {
                user.id: user.username
                for user in db.session.scalars(db.select(User).where(User.id.in_(editor_ids)))
            }
        return response(
            {
                **page,
                "items": [
                    {
                        **public(row),
                        "step_count": stats.get(row.id, {}).get("step_count", 0),
                        "enabled_step_count": stats.get(row.id, {}).get("enabled_step_count", 0),
                        "sections": stats.get(row.id, {}).get("sections", []),
                        "last_result": latest.get(row.id),
                        "last_edit": (
                            {**edits[row.id], "by": editors.get(edits[row.id]["by_id"])}
                            if row.id in edits
                            else None
                        ),
                    }
                    for row in page["items"]
                ],
            }
        )
    # 测试用例 · 新建用例主记录
    # 这里处理名称、项目和数据集等属性。手工编排时，前端拿到用例编号后再通过 steps 写入步骤。
    data = body(c.CaseInput)
    require_project(data["project_id"])
    check_case_dataset(data["project_id"], data.get("dataset_id"))
    row = TestCase(**data)
    db.session.add(row)
    db.session.commit()
    return response(public(row), 201)


def check_case_dataset(project_id, dataset_id):
    if dataset_id is None:
        return
    dataset = db.session.get(Dataset, dataset_id)
    if dataset is None or dataset.project_id != project_id or not dataset.enabled:
        fail("数据集不存在、跨项目或已停用")
# endregion


# region 资源引用检查、编辑与用例探测
def check_delete(row):
    if isinstance(row, (Element, PageState)):
        for template in db.session.scalars(
            db.select(StepTemplate).where(StepTemplate.project_id == row.project_id, StepTemplate.enabled)
        ):
            fields = (
                ["element_id"] if isinstance(row, Element) else ["precondition_state_id", "expected_state_id"]
            )
            if any(step.get(key) == row.id for step in template.steps for key in fields):
                raise AppError("RESOURCE_REFERENCED", "资产被启用准备模板引用", 409)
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


# 界面元素 · 编辑已有页面和控件
# 页面与元素管理按资源编号修改现有定义。更新控件的定位方式时保留元素编号，引用该控件的用例无需逐条修改。
def edit_asset(model, schema, row_id):
    row = resource(model, row_id)
    # 常规删除操作只停用资源并保留历史关联。永久删除走单独的预检和确认流程。
    if request.method == "DELETE":
        check_delete(row)
        row.enabled = False
        record(
            "ASSET_DISABLED", "停用资产并保留历史", details={"resource": model.__tablename__, "id": row.id}
        )
        db.session.commit()
    # 页面、元素等共用更新路由。校验规则取决于资源类型，元素变更还需同步备用定位。
    if request.method == "PATCH":
        data = body(schema)
        locators = None
        if model is Element:
            validate_element(data)
            locators = data.pop("locators", None)
        if model is PageState:
            validate_rule(data["rule"], row.project_id)
        if model is Page and (not data["path"].startswith("/") or data["path"].startswith("//")):
            fail("页面路径必须是项目内相对根路径")
        if model is TestCase and data["project_id"] != row.project_id:
            fail("不允许移动用例到其他项目")
        if model is TestCase:
            check_case_dataset(row.project_id, data.get("dataset_id"))
            versioning.snapshot(row, "CASE_EDITED", g.user.id)
        for k, v in data.items():
            setattr(row, k, v)
        if model is Element and locators is not None:
            replace_locators(row, locators)
        record("ASSET_UPDATED", "维护测试资产", details={"resource": model.__tablename__, "id": row.id})
        db.session.commit()
    result = public(row)
    if model is TestCase:
        # 详情也要能回答"这条用例上一次被谁改过"，否则只能回列表看
        edit = versioning.last_edits([row.id]).get(row.id)
        if edit:
            editor = db.session.get(User, edit["by_id"]) if edit["by_id"] else None
            result["last_edit"] = {**edit, "by": editor.username if editor else None}
        else:
            result["last_edit"] = None
    return response(result)


for path, model, schema in [
    ("projects", Project, c.ProjectInput),
    ("pages", Page, c.PageInput),
    ("elements", Element, c.ElementInput),
    ("states", PageState, c.StateInput),
    ("test-cases", TestCase, c.CaseInput),
]:

    # 默认参数在注册路由时绑定当前模型与输入类型，避免所有处理函数都引用循环的最后一项。
    def view(row_id, model=model, schema=schema):
        return edit_asset(model, schema, row_id)

    api.add_url_rule(
        f"/{path}/<int:row_id>", path + "_detail", protected()(view), methods=["GET", "PATCH", "DELETE"]
    )


# 测试用例 · 单步探测入口
# 探测由编辑器发起，正式任务的领取和结果写入由 Worker 负责。
@api.post("/test-cases/<int:row_id>/probe")
@protected()
def probe_case(row_id):
    """单步试运行：跑到指定步骤，返回截图与证据。不占环境、不进任务记录。"""
    from . import probe

    resource(TestCase, row_id)
    data = body(c.ProbeInput)
    result = probe.run(row_id, data.get("step_no"), data.get("timeout_ms"))
    record(
        "CASE_PROBE",
        "单步试运行",
        details={
            "case_id": row_id,
            "ran_steps": result["ran_steps"],
            "failure": result["failure"],
        },
    )
    return response(result)
# endregion


# 编排器从这里读写步骤。保存逻辑沿 replace_steps 进入 management，再看 validation 的逐步校验。


# region 测试用例 · 步骤编排、用例版本与元素替换
# StepEditor 先调用 /steps/validate 做预校验，再调用本接口保存。读取和写入都按 step_no 返回步骤。
@api.route("/test-cases/<int:row_id>/steps", methods=["GET", "PUT"])
@protected()
def steps(row_id):
    case = resource(TestCase, row_id)
    # 测试用例 · 保存有序步骤
    # row_id 指向正在编辑的用例。steps 是完整列表，替换和版本记录在同一事务内提交。
    if request.method == "PUT":
        lock_case(case.id)
        data = body(c.StepsInput)

        # 替换前先保存原步骤版本。这里是便于撤回编辑的版本历史，
        # 与任务提交时冻结的执行副本用途不同。
        versioning.snapshot(case, "STEPS_REPLACED", g.user.id)
        replace_steps(case, data["steps"])
        db.session.commit()

    # 查询与保存都要按执行顺序返回步骤，便于编辑器使用服务器实际接收的内容刷新列表。
    items = db.session.scalars(
        db.select(TestCaseStep).where(TestCaseStep.case_id == case.id).order_by(TestCaseStep.step_no)
    ).all()
    return response({"steps": [public(item) for item in items]})


# 测试用例 · 复制与版本查询
# 复制产生独立的用例编号。查询历史版本仍以原用例编号为范围。
@api.post("/test-cases/<int:row_id>/copy")
@protected()
def case_copy(row_id):
    row = resource(TestCase, row_id)
    return response(public(copy_case(row, body(c.CopyInput)["name"])), 201)


@api.get("/test-cases/<int:row_id>/versions")
@protected()
def case_versions(row_id):
    """历史版本列表。只读——版本表是"曾经"，当前状态在用例本身。"""
    case = resource(TestCase, row_id)
    items = [versioning.summary(row) for row in versioning.list_for(case.id)]
    return response({"items": items, "total": len(items)})


# 测试用例 · 从历史版本恢复
# 版本编号和用例编号一起校验，避免把其他用例的步骤恢复到当前用例。
@api.post("/test-cases/<int:row_id>/versions/<int:version_id>/restore")
@protected()
def case_version_restore(row_id, version_id):
    """回滚到某一版。回滚前会先把"当前"存一版——撤销本身也要能撤销。"""
    case = resource(TestCase, row_id)
    version = versioning.get(case.id, version_id)
    if version is None:
        raise AppError("NOT_FOUND", "资源不存在", 404)
    lock_case(case.id)
    versioning.restore(case, version, g.user.id)
    record(
        "CASE_RESTORED",
        "用例回滚到历史版本",
        details={"case_id": case.id, "version_id": version.id},
    )
    db.session.commit()
    items = db.session.scalars(
        db.select(TestCaseStep).where(TestCaseStep.case_id == case.id).order_by(TestCaseStep.step_no)
    ).all()
    return response({"restored_to": version.id, "steps": [public(item) for item in items]})


# 界面元素 · 批量替换用例中的元素
# 批量修改的是用例中的元素引用。已提交任务有独立的定位快照，回看历史记录时仍使用原定位。
@api.post("/projects/<int:row_id>/cases/bulk-replace-element")
@protected()
def bulk_replace_element(row_id):
    """把一个元素的引用批量换成另一个（定位器彻底变了时用）。

    每条被改动的用例都会先存一版，所以批量操作也能一条条退回去。
    """
    require_project(row_id)
    data = body(c.BulkElementInput)
    if data["source_element_id"] == data["target_element_id"]:
        fail("源元素与目标元素相同")
    source = db.session.get(Element, data["source_element_id"])
    target = db.session.get(Element, data["target_element_id"])
    for element, label in ((source, "源"), (target, "目标")):
        if element is None or element.project_id != row_id:
            raise AppError("VALIDATION_ERROR", f"{label}元素不属于该项目", 400)
    query = (
        db.select(TestCaseStep)
        .join(TestCase, TestCase.id == TestCaseStep.case_id)
        .where(TestCase.project_id == row_id, TestCase.archived_at.is_(None),
               TestCaseStep.element_id == source.id)
    )
    if data.get("case_ids"):
        query = query.where(TestCase.id.in_(data["case_ids"]))
    steps = db.session.scalars(query).all()
    touched = {}
    for step in steps:
        if step.case_id not in touched:
            versioning.snapshot(db.session.get(TestCase, step.case_id), "BULK_ELEMENT_REPLACED", g.user.id)
            touched[step.case_id] = 0
        step.element_id = target.id
        touched[step.case_id] += 1
    record(
        "BULK_ELEMENT_REPLACED",
        "批量替换步骤引用的元素",
        details={
            "project_id": row_id,
            "from": source.id,
            "to": target.id,
            "cases": len(touched),
            "steps": len(steps),
        },
    )
    db.session.commit()
    return response({"cases": len(touched), "steps": len(steps), "case_ids": sorted(touched)})
# endregion


# region 测试用例 · 步骤模板
@api.route("/step-templates", methods=["GET", "POST"])
@protected()
def templates():
    if request.method in capabilities.READ_METHODS:
        pid = positive_arg("project_id")
        if not pid:
            fail("必须指定 project_id")
        require_project(pid)
        return response(
            paginate(
                db.select(StepTemplate).where(StepTemplate.project_id == pid).order_by(StepTemplate.id.desc())
            )
        )
    data = body(c.TemplateInput)
    require_project(data["project_id"])
    validate_steps(data["steps"], data["project_id"])
    if not any(s["enabled"] for s in data["steps"]):
        fail("准备模板至少有一个启用步骤")
    row = StepTemplate(**data)
    db.session.add(row)
    db.session.flush()
    record(
        "TEMPLATE_CREATED", "创建独立准备模板", details={"template_id": row.id, "project_id": row.project_id}
    )
    db.session.commit()
    return response(public(row), 201)


@api.route("/step-templates/<int:row_id>", methods=["GET", "PATCH", "DELETE"])
@protected()
def template_detail(row_id):
    row = resource(StepTemplate, row_id)
    if request.method == "PATCH":
        data = body(c.TemplateInput)
        if data["project_id"] != row.project_id:
            fail("不能将模板移动到其他项目")
        validate_steps(data["steps"], row.project_id)
        if not any(s["enabled"] for s in data["steps"]):
            fail("准备模板至少有一个启用步骤")
        for key, value in data.items():
            setattr(row, key, value)
    if request.method == "DELETE":
        row.enabled = False
    if request.method not in capabilities.READ_METHODS:
        record(
            "TEMPLATE_UPDATED",
            "维护准备模板；已展开用例不变",
            details={"template_id": row.id, "enabled": row.enabled},
        )
        db.session.commit()
    return response(public(row))


@api.post("/step-templates/<int:row_id>/apply")
@protected()
def template_apply(row_id):
    template = resource(StepTemplate, row_id)
    data = body(c.ApplyTemplate)
    case = resource(TestCase, data["case_id"])
    versioning.snapshot(case, "TEMPLATE_APPLIED", g.user.id)
    apply_template(template, case, data["insert_after"])
    items = db.session.scalars(
        db.select(TestCaseStep).where(TestCaseStep.case_id == case.id).order_by(TestCaseStep.step_no)
    ).all()
    return response({"steps": [public(item) for item in items]})
# endregion


# region 测试用例 · 编排步骤预校验
# 兼容旧客户端的步骤校验路径。按场景生成用例由 generate_case 处理。
@api.post("/steps/validate")
@api.post("/steps/generate")
@protected()
def generate():
    """校验一组步骤能否保存。

    路径里带 `generate` 是历史遗留的名字，它不生成任何东西——只是 `validate_steps()`
    跑一遍再原样回显。保留旧路径是为了不打断已经在用的调用方；
    新代码请用 `/steps/validate`，名字和做的事一致。
    """
    project_id = request.args.get("project_id", type=int)
    if not project_id:
        fail("必须指定 project_id")
    require_project(project_id)
    data = body(c.StepsInput)
    validate_steps(data["steps"], project_id)
    return response(data)
# endregion


# region 测试用例 · 保存生成预览
# 自动生成测试步骤与用例后，用户仍可调整步骤。save_generated_case 将最终版本交给 replace_steps 校验，随用例一起保存。
@api.post("/test-cases/from-generated")
@protected()
def save_generated_case():
    data = body(c.GeneratedCaseSaveInput)
    require_project(data["project_id"])

    # 分拆步骤列表与场景标识：用例主记录与步骤表（TestCaseStep）在同一事务中先后落库。
    steps = data.pop("steps")
    scenario = data.pop("scenario")
    data["name"] = data["name"].strip()
    if not data["name"] or not any(step["enabled"] for step in steps):
        fail("请填写用例名称并至少启用一个步骤")
    # 生成器只接受这里列出的浏览器操作，不能把任意高级关键字混入预览保存请求。
    supported = {*c.GENERATED_KEYWORDS, "LOGIN", "OPEN", "OPEN_PAGE", "SCOPE"}
    if any(step["keyword_code"] not in supported for step in steps):
        fail("自动生成的用例仅支持浏览器页面操作")

    # 创建用例主记录并重新走 replace_steps 完整校验，保证预览阶段微调后的步骤与手工编排满足同一套约束。
    row = TestCase(**data)
    db.session.add(row)
    # flush 先取得新用例编号，让步骤能引用它。下方 commit 才把用例、步骤和审计记录一并提交。
    db.session.flush()
    replace_steps(row, steps)
    record(
        "CASE_GENERATED",
        "保存自动生成用例",
        details={
            "project_id": row.project_id,
            "case_id": row.id,
            "scenario": scenario,
            "step_count": len(steps),
        },
    )
    db.session.commit()
    return response(public(row), 201)
# endregion


# region 测试用例 · 自动生成测试步骤与用例
# generate_case 从项目加载页面、元素与角色，再交给 case_generator.generate 按场景展开。确认预览后调用 save_generated_case。
@api.post("/steps/generate-case")
@protected()
def generate_case():
    """按项目配置规则生成一份用例草稿，只预览不落库。

    与 /steps/validate 的区别：那个只校验，这个真的生成。生成结果不建 TestCase、
    不写 TestCaseStep——保存是 /test-cases/from-generated 的事。也正因为不落库，
    这里的权限只能卡到"项目写权限"：能改用例的人才需要预览，只读成员看了也没用。
    """
    data = body(c.GenerateCaseInput)
    project_id = data["project_id"]
    require_project(project_id)

    # catalog 只包含这个项目可供生成时使用的资源，后续规则根据编号引用它们。
    catalog = case_generator.load_catalog(project_id)

    # 注入 validate_steps 作为生成末尾校验钩子，确保所有可预览草稿均能直接通过正式保存校验。
    result = case_generator.generate(
        data,
        catalog,
        validator=lambda steps: validate_steps(steps, project_id),
    )
    return response(result)
# endregion


# region 项目凭据管理
@api.route("/projects/<int:row_id>/secrets", methods=["GET", "POST"])
@protected()
def secrets(row_id):
    require_project(row_id)
    if request.method in capabilities.READ_METHODS:
        return response(
            paginate(
                db.select(SecretConfig).where(SecretConfig.project_id == row_id).order_by(SecretConfig.id)
            )
        )
    data = body(c.SecretInput)
    value = data.pop("value")
    row = SecretConfig(project_id=row_id, ciphertext=encrypt_secret(row_id, data["name"], value), **data)
    db.session.add(row)
    db.session.flush()
    record(
        "SECRET_CREATED", "添加加密凭据；值不进入日志", details={"project_id": row_id, "secret_id": row.id}
    )
    db.session.commit()
    return response(public(row), 201)


@api.delete("/secrets/<int:row_id>")
@protected()
def revoke_secret(row_id):
    row = resource(SecretConfig, row_id)
    row.enabled = False
    record("SECRET_REVOKED", "撤销凭据引用", details={"secret_id": row.id})
    db.session.commit()
    return response(public(row))
# endregion


# region 执行任务 · 自动化测试任务监控与系统日志管理
# 监控与历史记录共用 GET /tasks。管理员可跨项目查看，mine 仅查本人任务。POST 请求交给 create_task 建立草稿。
# task_cancel 处理终止请求，system_logs 按任务编号追溯异常。Worker.execute_task 记录运行状态与步骤日志。
@api.route("/tasks", methods=["GET", "POST"])
@protected()
def tasks():
    if request.method in capabilities.READ_METHODS:
        recover_stale()
        query = db.select(Task).join(Project, Task.project_id == Project.id).order_by(Task.id.desc())
        if g.user.role != "admin":
            member_projects = db.select(ProjectMember.project_id).where(ProjectMember.user_id == g.user.id)
            query = query.where(db.or_(Project.owner_id == g.user.id, Project.id.in_(member_projects)))
        if "project_id" in request.args:
            project_id = positive_arg("project_id")
            require_project(project_id)
            query = query.where(Task.project_id == project_id)
        # 项目内可见任务和“我提交的”是两个范围，勾选后还要按登录用户缩小结果。
        if enum_arg("mine", {"true", "false"}) == "true":
            query = query.where(Task.created_by == g.user.id)
        return response(paginate_ids(task_filters(query), Task, task_view))
    # 执行任务 · 创建任务草稿
    # 任务参数来自请求体，创建人来自当前会话。创建成功返回任务编号，提交接口再生成执行计划。
    data = body(c.TaskInput)
    require_project(data["project_id"])
    if not data.get("suite_id") and not data.get("case_ids"):
        fail("必须提供 case_ids 或 suite_id")
    key = request.headers.get("Idempotency-Key")
    try:
        task = create_task(g.user.id, data, key)
    # 重复创建可能撞到唯一约束。先回滚失败的写入，再用同一用户和幂等键查找已有任务。
    except IntegrityError:
        db.session.rollback()
        task = db.session.scalar(
            db.select(Task).where(
                Task.created_by == g.user.id, Task.operation == "CREATE_TEST_RUN", Task.idempotency_key == key
            )
        )
        # 只有请求内容也相同才能返回原任务。复用编号却换了用例组合应报冲突。
        if not task or task.request_hash != canonical_hash(idempotent_body(data)):
            raise AppError("IDEMPOTENCY_CONFLICT", "同一幂等键的请求体不同", 409) from None
    return response(task_view(task), 201)


# 执行任务 · 查询单个任务进度
# 先处理失联任务再刷新状态。按用例和步骤展开的报告由 task_results 单独返回。
@api.get("/tasks/<int:row_id>")
@protected()
def task_detail(row_id):
    task = resource(Task, row_id)
    recover_stale()
    db.session.refresh(task)
    return response(task_view(task))
# endregion


# region 执行任务 · 提交测试任务
# POST /tasks 先按所选用例创建草稿。只有创建者能调用 submit_task 冻结步骤，202 表示已入队。
@api.post("/tasks/<int:row_id>/submit")
@protected()
def task_submit(row_id):
    task = resource(Task, row_id)

    # 能查看同一项目的任务与能提交别人的草稿是两回事，这里还要检查创建者。
    if task.created_by != g.user.id:
        raise AppError("FORBIDDEN", "只能提交自己创建的任务", 403)
    return response(task_view(submit_task(row_id)), 202)
# endregion


# region 执行任务 · 终止任务
# 管理员可跨项目终止任务，测试人员只能取消自己的任务。cancel_task 依据当前状态决定立即结束或通知 Worker。
@api.post("/tasks/<int:row_id>/cancel")
@protected()
def task_cancel(row_id):
    """管理员可跨项目处置任务，测试人员只取消本人提交的任务。"""
    from .task_service import cancel_task

    task = resource(Task, row_id)

    if g.user.role != "admin" and task.created_by != g.user.id:
        raise AppError("FORBIDDEN", "只能取消自己提交的任务", 403)
    data = body(c.CancelInput)
    return response(task_view(cancel_task(row_id, data["reason"])))
# endregion


# region 结果查看 · 查看测试结果与报告
# task_report 按用例实例关联执行计划和实际结果。结果页与 Word 报告共用统计口径，运行日志由 task_logs 单独返回。
@api.get("/tasks/<int:row_id>/results")
@protected()
def task_results(row_id):
    task = resource(Task, row_id)

    # 读取报告前检查失联任务，避免进程已经退出而界面长时间显示仍在执行。
    recover_stale()
    return response(task_report(task))
# endregion


# region 质量发现、项目看板、定时任务与缺陷
def finding_query(base):
    """发现列表的公共筛选：维度、严重级、状态、规则。"""
    from .findings import DIMENSIONS, SEVERITIES

    for name, allowed in [
        ("dimension", set(DIMENSIONS)),
        ("severity", set(SEVERITIES)),
        ("status", {"NEW", "EXISTING", "FIXED", "ACCEPTED", "IGNORED"}),
    ]:
        value = enum_arg(name, allowed)
        if value:
            base = base.where(getattr(Finding, name) == value)
    rule_id = request.args.get("rule_id")
    if rule_id:
        if len(rule_id) > 96:
            fail("rule_id 过长")
        base = base.where(Finding.rule_id == rule_id)
    return base


@api.get("/tasks/<int:row_id>/findings")
@protected()
def task_findings(row_id):
    resource(Task, row_id)
    query = db.select(Finding).where(Finding.task_id == row_id).order_by(Finding.id)
    return response(paginate(finding_query(query)))


@api.get("/projects/<int:row_id>/findings")
@protected()
def project_findings(row_id):
    resource(Project, row_id)
    query = db.select(Finding).where(Finding.project_id == row_id).order_by(Finding.id.desc())
    task_id = positive_arg("task_id")
    if task_id:
        query = query.where(Finding.task_id == task_id)
    return response(paginate(time_range(finding_query(query), Finding.created_at)))


@api.get("/projects/<int:row_id>/dashboard")
@protected()
def project_dashboard(row_id):
    """项目质量看板：运行、发现、覆盖、维度得分的聚合视图。"""
    from .dashboard import project_dashboard as build

    resource(Project, row_id)
    days = min(max(request.args.get("days", default=30, type=int), 1), 365)
    return response(build(row_id, days))


@api.route("/projects/<int:row_id>/schedules", methods=["GET", "POST"])
@protected()
def project_schedules(row_id):
    from . import schedules

    resource(Project, row_id)
    if request.method in capabilities.READ_METHODS:
        rows = db.session.scalars(
            db.select(RegressionSchedule)
            .where(RegressionSchedule.project_id == row_id)
            .order_by(RegressionSchedule.id.desc())
        ).all()
        return response(
            {
                "items": [schedules.describe(row) for row in rows],
                "total": len(rows),
                "page": 1,
                "page_size": max(1, len(rows)),
            }
        )
    data = body(c.ScheduleInput)
    validate_cases(row_id, data["case_ids"])
    row = schedules.create(g.user.id, row_id, data)
    record("SCHEDULE_CREATED", "创建定时回归", details={"schedule_id": row.id, "project": row_id})
    db.session.commit()
    return response(schedules.describe(row), 201)


@api.route("/schedules/<int:row_id>", methods=["PATCH", "DELETE"])
@protected()
def schedule_detail(row_id):
    from . import schedules

    row = resource(RegressionSchedule, row_id)
    if request.method == "DELETE":
        record("SCHEDULE_DELETED", "删除定时回归", details={"schedule_id": row_id})
        db.session.delete(row)
        db.session.commit()
        return response({"id": row_id, "deleted": True})
    data = body(c.ScheduleEdit)
    if data.get("case_ids") or data.get("enabled") is True:
        validate_cases(row.project_id, data.get("case_ids") or row.case_ids)
    previous_actor = row.created_by
    schedules.update(row_id, data, actor_id=g.user.id)
    details = {"schedule_id": row_id}
    if row.created_by != previous_actor:
        details.update(previous_actor=previous_actor, actor=row.created_by)
    record("SCHEDULE_UPDATED", "调整定时回归", details=details)
    db.session.commit()
    return response(schedules.describe(row))


@api.post("/schedules/<int:row_id>/run-now")
@protected()
def schedule_run_now(row_id):
    """立即触发一次；上一轮没跑完时明确 409，而不是排队等它。"""
    from . import schedules

    resource(RegressionSchedule, row_id)
    run = schedules.run_now(row_id, actor_id=g.user.id)
    record("SCHEDULE_RUN_NOW", "手动触发定时回归", details={"schedule_id": row_id, "task": run.task_id})
    return response({"schedule_id": row_id, "task_id": run.task_id, "status": run.status}, 202)


@api.route("/projects/<int:row_id>/defects", methods=["GET", "POST"])
@protected()
def project_defects(row_id):
    from . import defects

    resource(Project, row_id)
    if request.method in capabilities.READ_METHODS:
        query = db.select(Defect).where(Defect.project_id == row_id).order_by(Defect.id.desc())
        status = enum_arg("status", set(defects.STATUSES))
        if status:
            query = query.where(Defect.status == status)
        dimension = request.args.get("dimension")
        if dimension:
            if dimension not in {"FUNCTIONAL", "VISUAL", "LAYOUT", "A11Y", "PERF", "RUNTIME"}:
                fail("dimension 不在允许范围")
            query = query.where(Defect.dimension == dimension)
        return response(paginate(time_range(query, Defect.created_at)))
    data = body(c.DefectCreate)
    defect = defects.create_from_finding(
        g.user.id,
        row_id,
        data["finding_id"],
        title=data.get("title"),
        description=data.get("description") or "",
        assignee_id=data.get("assignee_id"),
    )
    record(
        "DEFECT_CREATED",
        "从发现立项",
        details={"defect": defect.code, "finding_id": data["finding_id"]},
    )
    db.session.commit()
    return response(public(defect), 201)


@api.route("/defects/<int:row_id>", methods=["GET", "PATCH"])
@protected()
def defect_detail(row_id):
    from . import defects

    defect = resource(Defect, row_id)
    if request.method in capabilities.READ_METHODS:
        source = db.session.get(Finding, defect.source_finding_id) if defect.source_finding_id else None
        return response(
            {
                **public(defect),
                "source_finding": public(source) if source else None,
                "allowed": sorted(defects.TRANSITIONS.get(defect.status, set())),
            }
        )
    data = body(c.DefectEdit)
    defects.transition(
        row_id,
        data["status"],
        description=data.get("description"),
        assignee_id=data.get("assignee_id"),
    )
    record(
        "DEFECT_UPDATED",
        "缺陷状态流转",
        details={"defect": defect.code, "status": data["status"]},
    )
    db.session.commit()
    return response(public(defect))
# endregion


# region 结果查看 · Word 报告、视觉基线与定位检查
# 导出报告使用提交时的快照和已保存证据，后续编辑用例不应改变历史步骤。
@api.get("/tasks/<int:row_id>/report.docx")
@protected()
def task_report_docx(row_id):
    """导出一份可归档的 Word 验收报告。数字与页面同源，不重算。"""
    from flask import Response

    from .report_docx import build as build_report_docx

    task = resource(Task, row_id)
    payload = build_report_docx(task.id)
    return Response(
        payload,
        mimetype="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        headers={
            "Content-Disposition": f'attachment; filename="gp-report-task-{task.id}.docx"',
            "Cache-Control": "no-store",
        },
    )


@api.get("/tasks/<int:row_id>/visual")
@protected()
def task_visual(row_id):
    resource(Task, row_id)
    query = db.select(VisualDiff).where(VisualDiff.task_id == row_id).order_by(VisualDiff.id)
    return response(paginate(query))


@api.get("/projects/<int:row_id>/visual/diffs")
@protected()
def project_visual_diffs(row_id):
    """项目级视觉比对记录：审阅页的"待审"来自这里（reason=OVER_THRESHOLD 即待处理）。"""
    resource(Project, row_id)
    query = db.select(VisualDiff).where(VisualDiff.project_id == row_id).order_by(VisualDiff.id.desc())
    reason = request.args.get("reason")
    if reason:
        if reason not in {"OVER_THRESHOLD", "ACCEPTED", "SIZE_CHANGED", "BASELINE_MISSING", "DECODE_FAILED"}:
            fail("reason 不在允许范围")
        query = query.where(VisualDiff.reason == reason)
    return response(paginate(time_range(query, VisualDiff.created_at)))


@api.get("/projects/<int:row_id>/visual/baselines")
@protected()
def project_baselines(row_id):
    resource(Project, row_id)
    query = (
        db.select(VisualBaseline)
        .where(VisualBaseline.project_id == row_id)
        .order_by(VisualBaseline.id.desc())
    )
    page_key = request.args.get("page_key")
    if page_key:
        if len(page_key) > 96:
            fail("page_key 过长")
        query = query.where(VisualBaseline.page_key == page_key)
    return response(paginate(query))


@api.post("/visual-diffs/<int:row_id>/accept")
@protected()
def accept_visual_diff(row_id):
    """把某次运行的实拍接收为新基线：视觉回归里唯一需要人判断的动作。

    接收之后，同一页面在下一轮运行里就以这张图为参照；历史版本保留，可回看。
    """
    from . import visual

    diff = resource(VisualDiff, row_id)
    if diff.baseline_id is None:
        raise AppError("BASELINE_MISSING", "该差异没有关联基线，无法接收", 409)
    baseline = db.session.get(VisualBaseline, diff.baseline_id)
    data = visual.artifact_bytes(diff.actual_artifact_id)
    if data is None:
        raise AppError("ARTIFACT_MISSING", "实拍文件已缺失，无法接收为基线", 404)
    row = visual.create_baseline(
        project_id=diff.project_id,
        task_id=diff.task_id,
        key=baseline.baseline_key,
        data=data,
        page_key=baseline.page_key,
        viewport=baseline.viewport,
        browser=baseline.browser,
        shot_name=baseline.shot_name,
        approved_by=g.user.id,
    )
    diff.reason = "ACCEPTED"
    record(
        "VISUAL_BASELINE_ACCEPTED",
        "实拍被接收为新基线",
        details={"diff_id": diff.id, "baseline_id": row.id, "version": row.version},
    )
    db.session.commit()
    return response(public(row))


# 界面元素 · 校验控件的实际定位
# 将目标元素交给 create_locator_check 创建诊断任务，浏览器中的匹配结果通过任务详情返回。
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
    return response(task_view(task), 202)
# endregion


# region 结果查看 · 系统日志、任务日志、截图与专项报告
# 自动化测试任务监控与系统日志管理共用任务编号。系统日志先显示最新事件，task_logs 按发生顺序展示单次执行。
@api.get("/system-logs")
@protected(admin=True)
def system_logs():
    query = db.select(RunLog).order_by(RunLog.id.desc())
    for name, allowed in [
        ("source", {"API", "PLATFORM", "WORKER", "AUDIT"}),
        ("level", {"INFO", "WARNING", "ERROR"}),
    ]:
        value = enum_arg(name, allowed)
        if value:
            query = query.where(getattr(RunLog, name) == value)
    for name in ["task_id", "actor_id"]:
        value = positive_arg(name)
        if value:
            query = query.where(getattr(RunLog, name) == value)
    for name, limit in [("event", 80), ("request_id", 36)]:
        value = request.args.get(name)
        if value is not None:
            if not value or len(value) > limit:
                fail(f"{name} 不合法")
            query = query.where(getattr(RunLog, name) == value)
    return response(paginate(time_range(query, RunLog.created_at)))


# 结果查看 · 按执行顺序读取日志
# 单个任务的日志按编号正序重放，便于还原步骤开始、断言和异常的先后关系。
@api.get("/tasks/<int:row_id>/logs")
@protected()
def task_logs(row_id):
    resource(Task, row_id)
    return response(paginate(db.select(RunLog).where(RunLog.task_id == row_id).order_by(RunLog.id)))


# 结果查看 · 下载任务证据
# 截图等文件按产物记录访问，界面只需要知道产物编号。
# 历史截图继承所属任务的访问权限。完成鉴权后，才在受管目录内解析文件路径。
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


@api.get("/reports/flaky")
@protected()
def reports_flaky():
    from .reports import flaky_report

    project_id = request.args.get("project_id", type=int)
    if not project_id:
        raise AppError("VALIDATION_ERROR", "project_id 必填", 400)
    resource(Project, project_id)
    days = min(max(request.args.get("days", default=30, type=int), 1), 365)
    return response(flaky_report(project_id, days))


@api.get("/reports/attribution")
@protected()
def reports_attribution():
    from .reports import attribution_report

    project_id = request.args.get("project_id", type=int)
    if not project_id:
        raise AppError("VALIDATION_ERROR", "project_id 必填", 400)
    resource(Project, project_id)
    days = min(max(request.args.get("days", default=30, type=int), 1), 365)
    return response(attribution_report(project_id, days))


@api.get("/tasks/<int:row_id>/evidence")
@protected()
def task_evidence(row_id):
    import io
    import json
    import zipfile

    from .reporting import task_report

    task = resource(Task, row_id)
    report = task_report(task)
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as bundle:
        bundle.writestr("results.json", json.dumps(report, ensure_ascii=False, indent=2, default=str))
        rows = db.session.scalars(
            db.select(Artifact).where(Artifact.task_id == task.id).order_by(Artifact.id)
        ).all()
        missing = 0
        for row in rows:
            path = safe_file(row.relative_path)
            if not path.is_file():
                missing += 1
                continue
            bundle.write(path, arcname=f"evidence/{row.id}-{path.name}")
        bundle.writestr(
            "manifest.json",
            json.dumps(
                {
                    "task_id": task.id,
                    "artifacts": len(rows),
                    "missing": missing,
                    "included": len(rows) - missing,
                },
                ensure_ascii=False,
                indent=2,
            ),
        )
    buffer.seek(0)
    return send_file(
        buffer,
        mimetype="application/zip",
        as_attachment=True,
        download_name=f"task-{task.id}-evidence.zip",
    )
# endregion
