"""平台身份认证、项目权限裁决与敏感凭据 AES-GCM 加解密模块（security.py）。

职责概述：
1. 登录态与会话核验（protected）：校验 JWT 令牌、确认关联 AuthSession 未被注销且用户处于启用状态。
2. 项目三级权限裁决（project_role / project_access）：结合项目所有者（owner_id）、协作成员表（ProjectMember）与管理员用例禁写规则（admin_forbidden_write）统一判定 read / write / manage 权限。
3. 凭据加密与路径防护（encrypt_secret / decrypt_secret / safe_file / safe_url）：使用绑定项目与名称 AAD 的 AES-GCM 保护被测账号口令，并提供存储目录防穿越与 URL 脱敏能力。
"""

import base64
import hashlib
import os
from functools import wraps
from urllib.parse import urlsplit, urlunsplit

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from flask import current_app, g, request
from flask_jwt_extended import get_jwt, get_jwt_identity, verify_jwt_in_request

from .capabilities import LEVELS, admin_forbidden_write
from .errors import AppError
from .models import AuthSession, Project, ProjectMember, User, db


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


# 用户与权限管理在每次请求时重新核对账号与会话。失效身份返回 401，已登录但缺少管理员权限返回 403。
# 平台角色通过检查后，项目资源仍受成员权限和管理员写入范围约束。
def protected(admin=False):
    # 装饰器把原来的接口函数 fn 包起来。一次请求会先执行 wrapped，
    # 只有通过检查才调用真正的业务代码。
    def decorator(fn):
        @wraps(fn)
        def wrapped(*args, **kwargs):
            # 请求头证明浏览器带来了登录凭据，还要查询账号与会话，确认管理员没有停用账号或撤销登录。
            verify_jwt_in_request(locations=["headers"])
            user = db.session.get(User, int(get_jwt_identity()))
            session = db.session.get(AuthSession, get_jwt().get("sid"))
            if not user or not user.enabled or not session or session.revoked:
                raise AppError("UNAUTHENTICATED", "登录状态已失效", 401)

            # g 只在当前请求上下文中保存身份。
            # 同一次请求后面的接口函数可以通过 g.user 读取当前用户。
            g.user = user
            if admin and user.role != "admin":
                raise AppError("FORBIDDEN", "仅管理员可执行此操作", 403)
            if (
                user.role == "admin"
                and request.url_rule
                and admin_forbidden_write(request.method, request.url_rule.rule)
            ):
                raise AppError(
                    "ADMIN_READONLY_CASES", "管理员只能查阅项目测试内容，配置和执行由测试人员负责", 403
                )
            return fn(*args, **kwargs)

        return wrapped

    return decorator


def role_of(project, user):
    """查询测试人员在项目中的成员权限。"""
    if project is None or user is None:
        return 0
    if project.owner_id == user.id:
        return 3
    member = db.session.scalar(
        db.select(ProjectMember).where(
            ProjectMember.project_id == project.id, ProjectMember.user_id == user.id
        )
    )
    if member is None:
        return 0
    return {"editor": 2, "viewer": 1}.get(member.role, 0)


ROLE_NAMES = {3: "owner", 2: "editor", 1: "viewer"}


# 所有者与项目成员的角色来源不同，查项目权限时需要一起考虑。
def project_role(project_id, user=None):
    """当前用户在项目里的角色名（owner/editor/viewer），无权限返回 None。前端顶栏用它。"""
    user = user or g.user
    project = db.session.get(Project, project_id)
    if project is None:
        return None

    # 平台管理员查阅项目时按只读角色展示，不会因为负责维护平台就自动获得编排用例的权限。
    if user.role == "admin":
        return "viewer"
    return ROLE_NAMES.get(role_of(project, user))


# 区分“能看到项目”和“允许修改项目”，前端按钮的显示不能代替这一步。
# 项目权限按所有者、编辑者和只读成员分级。平台管理员默认拥有跨项目查阅权限。
def project_access(project_id, need="read"):
    """项目级访问的唯一判定点。

    两条语义必须分开：
    - 跨项目 → 404（不让人探到"这个项目存在"），且与"项目不存在"的响应完全一致
    - 项目内权限不足 → 403（明确告诉他还缺什么）
    """
    if need not in LEVELS:
        raise AppError("CONFIG_ERROR", f"未知的权限级别：{need}", 500)
    project = db.session.get(Project, project_id)
    if project is not None and g.user.role == "admin":
        return project
    level = role_of(project, g.user)
    if project is None or level == 0:
        raise AppError("NOT_FOUND", "资源不存在", 404)
    if level < LEVELS[need]:
        raise AppError("FORBIDDEN", f"需要 {need} 权限", 403)
    return project


# 需要在运行时使用的业务凭据必须能受控解密，与只需要校验的登录密码分开处理。
def encrypt_secret(project_id, name, value):
    key = current_app.config.get("SECRET_KEY_BYTES")
    if not key or len(key) != 32:
        raise AppError("SECRET_KEY_UNAVAILABLE", "本机凭据密钥不可用", 409)

    # 每次加密使用独立的随机值。凭据需要在执行时还原，平台用户登录密码则通过摘要比对，
    # 两者用途不同。
    nonce = os.urandom(12)
    ciphertext = AESGCM(key).encrypt(nonce, value.encode(), f"{project_id}:{name}".encode())
    return base64.b64encode(nonce + ciphertext).decode()


def decrypt_secret(secret):
    try:
        if not secret or not secret.enabled:
            raise ValueError()

        # 先把存储用的文本还原成字节，再配合密钥解密。只有真正需要使用凭据的流程才应取得原值。
        raw = base64.b64decode(secret.ciphertext)
        key = current_app.config.get("SECRET_KEY_BYTES")
        return AESGCM(key).decrypt(raw[:12], raw[12:], f"{secret.project_id}:{secret.name}".encode()).decode()
    except Exception:
        raise AppError("CREDENTIAL_UNAVAILABLE", "凭据已撤销或无法解密", 409) from None


# 保存地址作为证据前先清理敏感部分，避免把原始查询信息带到报告中。
def safe_url(url):
    try:
        p = urlsplit(url)
        return urlunsplit((p.scheme, p.netloc.rsplit("@", 1)[-1], p.path, "", ""))[:2048]
    except Exception:
        return "[URL_UNAVAILABLE]"


def safe_file(relative):
    from .worker.adapters import EvidenceStorage

    try:
        return EvidenceStorage(current_app.config["STORAGE_ROOT"]).resolve(relative)
    except ValueError:
        raise AppError("INVALID_PATH", "文件路径不合法", 400) from None
