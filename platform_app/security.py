import base64
import hashlib
import os
from functools import wraps
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from flask import current_app, g
from flask_jwt_extended import get_jwt, get_jwt_identity, verify_jwt_in_request

from .errors import AppError
from .models import AuthSession, Project, User, db


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def protected(admin=False):
    def decorator(fn):
        @wraps(fn)
        def wrapped(*args, **kwargs):
            verify_jwt_in_request(locations=["headers"])
            user = db.session.get(User, int(get_jwt_identity()))
            session = db.session.get(AuthSession, get_jwt().get("sid"))
            if not user or not user.enabled or not session or session.revoked:
                raise AppError("UNAUTHENTICATED", "登录状态已失效", 401)
            g.user = user
            if admin and user.role != "admin":
                raise AppError("FORBIDDEN", "仅管理员可执行此操作", 403)
            return fn(*args, **kwargs)

        return wrapped

    return decorator


def project_access(project_id):
    project = db.session.get(Project, project_id)
    if not project or (g.user.role != "admin" and project.owner_id != g.user.id):
        raise AppError("NOT_FOUND", "资源不存在", 404)
    return project


def encrypt_secret(project_id, name, value):
    key = current_app.config.get("SECRET_KEY_BYTES")
    if not key or len(key) != 32:
        raise AppError("SECRET_KEY_UNAVAILABLE", "本机凭据密钥不可用", 409)
    nonce = os.urandom(12)
    ciphertext = AESGCM(key).encrypt(nonce, value.encode(), f"{project_id}:{name}".encode())
    return base64.b64encode(nonce + ciphertext).decode()


def decrypt_secret(secret):
    try:
        if not secret or not secret.enabled:
            raise ValueError()
        raw = base64.b64decode(secret.ciphertext)
        key = current_app.config.get("SECRET_KEY_BYTES")
        return AESGCM(key).decrypt(raw[:12], raw[12:], f"{secret.project_id}:{secret.name}".encode()).decode()
    except Exception:
        raise AppError("CREDENTIAL_UNAVAILABLE", "凭据已撤销或无法解密", 409) from None


def safe_url(url):
    try:
        p = urlsplit(url)
        return urlunsplit((p.scheme, p.netloc.rsplit("@", 1)[-1], p.path, "", ""))[:2048]
    except Exception:
        return "[URL_UNAVAILABLE]"


def safe_file(relative):
    root = Path(current_app.config["STORAGE_ROOT"]).resolve()
    path = (root / relative).resolve()
    if not path.is_relative_to(root) or path == root:
        raise AppError("INVALID_PATH", "文件路径不合法", 400)
    return path
