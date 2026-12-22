# factory.py　Flask 应用工厂。
# 集中装配配置、数据库、路由和错误处理，供网站进程和 Worker 复用。

import base64
import json
import logging
import os
import uuid
from datetime import timedelta
from logging.handlers import RotatingFileHandler
from pathlib import Path

from flask import Flask, g, request, send_from_directory
from flask_jwt_extended import JWTManager
from flask_migrate import Migrate
from pydantic import ValidationError
from sqlalchemy.exc import IntegrityError
from werkzeug.exceptions import HTTPException

from .errors import AppError, response
from .models import db

ROOT = Path(__file__).resolve().parents[1]


# 应用工厂供 HTTP 服务和 Worker 复用。测试可通过 overrides 替换配置，避免依赖开发环境的默认值。
def create_app(overrides=None):
    app = Flask(__name__, static_folder=None)
    local_path = Path(os.environ.get("GP_CONFIG", ROOT / ".local/config.json"))
    cfg = json.loads(local_path.read_text(encoding="utf-8")) if local_path.exists() else {}
    app.config.update(
        SQLALCHEMY_DATABASE_URI=os.environ.get(
            "GP_DATABASE_URL", cfg.get("database_url", "mysql+pymysql://invalid@127.0.0.1/gp_webautotest")
        ),
        SQLALCHEMY_TRACK_MODIFICATIONS=False,
        SQLALCHEMY_ENGINE_OPTIONS={
            "pool_pre_ping": True,
            "pool_recycle": 1800,
            "pool_timeout": 5,
            "connect_args": {"connect_timeout": 5, "read_timeout": 5, "write_timeout": 5},
            "isolation_level": "READ COMMITTED",
        },
        JWT_SECRET_KEY=os.environ.get("GP_JWT_SECRET", cfg.get("jwt_secret")),
        JWT_ACCESS_TOKEN_EXPIRES=timedelta(minutes=15),
        JWT_REFRESH_TOKEN_EXPIRES=timedelta(days=7),
        JWT_TOKEN_LOCATION=["headers", "cookies"],
        JWT_COOKIE_SECURE=False,
        JWT_COOKIE_SAMESITE="Strict",
        JWT_REFRESH_COOKIE_PATH="/api/v1/auth",
        JWT_REFRESH_CSRF_COOKIE_PATH="/",
        JWT_COOKIE_CSRF_PROTECT=True,
        JWT_REFRESH_CSRF_HEADER_NAME="X-CSRF-TOKEN",
        STORAGE_ROOT=os.environ.get("GP_STORAGE_ROOT", cfg.get("storage_root", str(ROOT / "storage"))),
        ALLOWED_ORIGINS=cfg.get("allowed_origins", ["http://127.0.0.1:5100", "http://127.0.0.1:5180"]),
        MAX_CONTENT_LENGTH=2 * 1024 * 1024,
        SECRET_KEY_BYTES=base64.b64decode(os.environ.get("GP_ENCRYPTION_KEY", cfg.get("encryption_key", ""))),
        HEARTBEAT_INTERVAL=10,
        HEARTBEAT_LOST=60,
    )

    # 先加载通用配置，再应用调用方提供的覆盖值。测试可以在自己的进程中传入独立配置。
    if overrides:
        app.config.update(overrides)
    if not app.config["JWT_SECRET_KEY"]:
        raise RuntimeError("先运行 scripts/bootstrap.py 生成本机私密配置")
    db.init_app(app)
    Migrate(app, db, compare_type=True)
    jwt = JWTManager(app)
    for name in ["unauthorized_loader", "invalid_token_loader"]:
        getattr(jwt, name)(
            lambda reason: response(status=401, code="UNAUTHENTICATED", message="登录状态无效")
        )
    jwt.expired_token_loader(
        lambda h, p: response(status=401, code="TOKEN_EXPIRED", message="登录令牌已过期")
    )
    jwt.revoked_token_loader(
        lambda h, p: response(status=401, code="SESSION_REVOKED", message="登录会话已撤销")
    )

    # 为每次请求分配独立的追踪编号，同一次请求产生的接口日志和审计事件都能按此编号关联。
    # 每次请求进入业务路由前先处理通用请求上下文。
    @app.before_request
    def before():
        # 给请求分配可追踪的编号。在页面看到一次错误后，可以用它将日志与这次请求对应起来。
        g.request_id = str(uuid.uuid4())
        origin = request.headers.get("Origin")
        if origin and origin not in app.config["ALLOWED_ORIGINS"]:
            raise AppError("ORIGIN_FORBIDDEN", "请求来源不允许", 403)
        if request.path.startswith("/api/") and request.method in ["POST", "PUT", "PATCH"]:
            if not request.is_json:
                raise AppError("CONTENT_TYPE_ERROR", "请使用 application/json 请求", 400)

    @app.after_request
    def after(res):
        res.headers["X-Request-ID"] = g.request_id
        res.headers["Cache-Control"] = "no-store" if request.path.startswith("/api/") else "no-cache"
        res.headers["X-Content-Type-Options"] = "nosniff"
        res.headers["Referrer-Policy"] = "no-referrer"
        res.headers["X-Frame-Options"] = "DENY"

        # 浏览器请求可能来自独立的开发服务器。只有允许的来源才能得到相应的跨域响应头。
        origin = request.headers.get("Origin")
        if origin in app.config["ALLOWED_ORIGINS"]:
            res.headers["Access-Control-Allow-Origin"] = origin
            res.headers["Access-Control-Allow-Credentials"] = "true"
            res.headers["Access-Control-Allow-Headers"] = (
                "Authorization, Content-Type, X-CSRF-TOKEN, Idempotency-Key"
            )
            res.headers["Access-Control-Allow-Methods"] = "GET,POST,PUT,PATCH,DELETE,OPTIONS"
            res.headers["Vary"] = "Origin"
        if (
            request.path.startswith("/api/")
            and request.path not in {"/api/v1/health", "/api/v1/system-logs"}
            and request.method != "OPTIONS"
        ):
            from .audit import record

            try:
                record(
                    "API_REQUEST",
                    "API请求完成；详情不含请求内容",
                    source="API",
                    level="ERROR"
                    if res.status_code >= 500
                    else "WARNING"
                    if res.status_code >= 400
                    else "INFO",
                    details={
                        "method": request.method,
                        "route": request.url_rule.rule if request.url_rule else "unmatched",
                        "status": res.status_code,
                    },
                )
                db.session.commit()
            except Exception:
                db.session.rollback()
                app.logger.error("request=%s system_log_persistence_unavailable", g.request_id)
        return res

    # 发生业务异常时先放弃本次会话中的待写入内容，再把错误码与可展示的原因返回给客户端。
    @app.errorhandler(AppError)
    def app_error(e):
        # 业务函数可能在写入一半时发现输入问题。回滚尚未提交的事务，再返回用户能理解的错误说明。
        db.session.rollback()
        return response(e.data, e.status, e.code, e.message)

    # 输入模型校验失败时统一组织响应，页面才能展示可读的字段错误。
    @app.errorhandler(ValidationError)
    def validation_error(e):
        db.session.rollback()

        # 将校验器返回的错误按字段整理，前端可以指出具体哪项输入不符合要求。
        fields = {
            ".".join(map(str, item["loc"])): item["type"]
            for item in e.errors(include_input=False, include_url=False)
        }
        return response({"fields": fields}, 400, "VALIDATION_ERROR", "请求参数不合法")

    @app.errorhandler(IntegrityError)
    def conflict(e):
        db.session.rollback()
        return response({}, 409, "CONFLICT", "记录冲突或引用仍被使用")

    @app.errorhandler(Exception)
    def unknown(e):
        db.session.rollback()
        if isinstance(e, HTTPException):
            return response({}, e.code, "HTTP_ERROR", "请求无法处理")
        # Avoid exception repr/traceback: driver errors may contain SQL and secret values.
        app.logger.error("request=%s exception_type=%s", g.request_id, type(e).__name__)
        try:
            from .audit import record

            record(
                "API_EXCEPTION",
                "平台API异常，异常内容已隐藏",
                source="PLATFORM",
                level="ERROR",
                details={"exception_type": type(e).__name__},
            )
            db.session.commit()
        except Exception:
            db.session.rollback()
        return response({}, 500, "INTERNAL_ERROR", "平台内部异常，请根据请求编号检查本机日志")

    log_dir = Path(app.config["STORAGE_ROOT"]) / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    handler = RotatingFileHandler(
        log_dir / "platform.log", maxBytes=2_000_000, backupCount=3, encoding="utf-8"
    )
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    app.logger.addHandler(handler)

    from .api import api

    app.register_blueprint(api, url_prefix="/api/v1")

    # 前端页面路由与后端接口共用服务入口，浏览器刷新深层页面时也需要返回前端资源。
    @app.get("/")
    @app.get("/<path:path>")
    def frontend(path="index.html"):
        # 后端接口路径写错时应报告接口不存在，不能回退到网页首页掩盖错误。
        if path.startswith("api/"):
            raise AppError("NOT_FOUND", "接口不存在", 404)
        root = ROOT / "frontend/dist"
        if not (root / "index.html").exists():
            return "前端尚未构建，请运行 npm run build", 503

        # 浏览器请求可能指向静态资源，也可能是 Vue 的页面路由。先查真实构建文件，
        # 再处理页面入口。
        file = (root / path).resolve()
        if file.is_relative_to(root.resolve()) and file.is_file():
            return send_from_directory(root, path)
        return send_from_directory(root, "index.html")

    return app
