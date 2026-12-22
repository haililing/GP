"""A 系统改造：HTTP + 数据库验收客户端。

- ``login_as(alias)`` 走真实 ``/login``，拿真实 token；
- ``api_as(alias, method, path, json=...)`` 返回 ``(http_status, body)``；
- ``db_read(sql, params)`` 只读查询，用于「失败后库不变」断言。

凭据只在进程内使用；本模块不打印口令与 token。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import pymysql
import requests

from .config import DbConfig, RuntimeConfig, load_runtime

_ROOT = str(Path(__file__).resolve().parents[3])
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)


class SutClient:
    def __init__(self, runtime: RuntimeConfig | None = None) -> None:
        self.runtime = runtime or load_runtime()
        self._tokens: dict[str, str] = {}
        self._http = requests.Session()

    # ---------------- 认证 ----------------
    def login_as(self, alias: str) -> str:
        if alias in self._tokens:
            return self._tokens[alias]
        username, password = self.runtime.creds(alias)
        resp = self._http.post(
            f"{self.runtime.base_url}/login",
            json={"username": username, "password": password},
            timeout=20,
        )
        body = _safe_json(resp)
        token = body.get("token") if isinstance(body, dict) else None
        if not token:
            raise AssertionError(
                f"别名 {alias} 登录失败：HTTP {resp.status_code} code={body.get('code') if isinstance(body, dict) else '?'}"
            )
        self._tokens[alias] = token
        return token

    def forget(self, alias: str) -> None:
        """模拟「撤权后旧 token 继续用」的场景：丢弃本地缓存，不主动登出。"""
        self._tokens.pop(alias, None)

    def headers(self, alias: str) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.login_as(alias)}"}

    # ---------------- HTTP ----------------
    def api_as(
        self,
        alias: str,
        method: str,
        path: str,
        json_body: Any = None,
        params: dict[str, Any] | None = None,
        idempotency_key: str | None = None,
    ) -> tuple[int, Any]:
        headers = self.headers(alias)
        if idempotency_key:
            headers["X-Idempotency-Key"] = idempotency_key
        resp = self._http.request(
            method.upper(),
            f"{self.runtime.base_url}{path}",
            headers=headers,
            json=json_body,
            params=params,
            timeout=30,
        )
        return resp.status_code, _safe_json(resp)

    def raw_post(self, path: str, payload: Any, token: str | None = None) -> tuple[int, Any]:
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        resp = self._http.post(
            f"{self.runtime.base_url}{path}", json=payload, headers=headers, timeout=20
        )
        return resp.status_code, _safe_json(resp)

    def raw_get_text(self, alias: str, path: str) -> tuple[int, str]:
        """导出类接口返回 CSV/文本，不能按 JSON 解析。"""
        resp = self._http.get(
            f"{self.runtime.base_url}{path}", headers=self.headers(alias), timeout=30
        )
        return resp.status_code, resp.text

    def raw_get_with_token(self, token: str, path: str) -> tuple[int, Any]:
        """用一枚**旧 token** 发请求，验证撤权/停用是否实时生效。"""
        resp = self._http.get(
            f"{self.runtime.base_url}{path}",
            headers={"Authorization": f"Bearer {token}"},
            timeout=20,
        )
        return resp.status_code, _safe_json(resp)

    def upload_as(
        self,
        alias: str,
        path: str,
        files: dict[str, Any],
        params: dict[str, Any] | None = None,
    ) -> tuple[int, Any]:
        """multipart 上传（照片/附件）：带真实 token，返回 ``(status, body)``。"""
        resp = self._http.post(
            f"{self.runtime.base_url}{path}",
            headers=self.headers(alias),
            files=files,
            params=params,
            timeout=60,
        )
        return resp.status_code, _safe_json(resp)

    def download_as(self, alias: str, path: str) -> tuple[int, bytes, str]:
        """二进制下载：返回 ``(status, content, content_type)``。"""
        resp = self._http.get(
            f"{self.runtime.base_url}{path}",
            headers=self.headers(alias),
            timeout=60,
        )
        return resp.status_code, resp.content, resp.headers.get("Content-Type", "")

    # ---------------- 数据库（只读） ----------------
    def db_read(self, sql: str, params: tuple | list | None = None) -> list[dict[str, Any]]:
        cfg: DbConfig = self.runtime.db
        conn = pymysql.connect(
            host=cfg.host,
            port=cfg.port,
            user=cfg.user,
            password=cfg.password,
            database=cfg.database,
            charset="utf8mb4",
            autocommit=True,
            cursorclass=pymysql.cursors.DictCursor,
        )
        try:
            with conn.cursor() as cur:
                cur.execute(sql, params)
                return list(cur.fetchall())
        finally:
            conn.close()

    def db_scalar(self, sql: str, params: tuple | list | None = None) -> Any:
        rows = self.db_read(sql, params)
        if not rows:
            return None
        return next(iter(rows[0].values()))

    def db_exec(self, sql: str, params: tuple | list | None = None) -> int:
        """**只给夹具引导用**：业务结论必须来自 HTTP 接口，不能靠直接改库造状态。

        写之前先拿 `aredesign:write:<db>` 命名锁（见 scripts/env/dblock.py）：Worker 任务期间
        那条锁被 Worker 独占，这里会**等不到就明确失败**，而不是「看着写成功了、随后被整库恢复冲掉」。
        """
        cfg: DbConfig = self.runtime.db
        from scripts.env.dblock import db_write_lock

        with db_write_lock(cfg.database, creds={"host": cfg.host, "port": cfg.port,
                                                "user": cfg.user, "password": cfg.password},
                           timeout=180.0, owner=f"probe:{cfg.database}"):
            return self._db_exec_locked(sql, params)

    def _db_exec_locked(self, sql: str, params: tuple | list | None = None) -> int:
        cfg: DbConfig = self.runtime.db
        conn = pymysql.connect(
            host=cfg.host,
            port=cfg.port,
            user=cfg.user,
            password=cfg.password,
            database=cfg.database,
            charset="utf8mb4",
            autocommit=True,
            cursorclass=pymysql.cursors.DictCursor,
        )
        try:
            with conn.cursor() as cur:
                return cur.execute(sql, params)
        finally:
            conn.close()

    # ---------------- 账号辅助 ----------------
    def user_id(self, username: str) -> int:
        uid = self.db_scalar("SELECT user_id FROM sys_user WHERE user_name=%s", (username,))
        assert uid is not None, f"用户 {username} 不存在"
        return int(uid)


def _safe_json(resp: requests.Response) -> Any:
    try:
        return resp.json()
    except json.JSONDecodeError:
        return {"_non_json": resp.text[:300]}


def biz_code(body: Any) -> int | None:
    if isinstance(body, dict) and "code" in body:
        try:
            return int(body["code"])
        except (TypeError, ValueError):
            return None
    return None


def error_code(body: Any) -> str | None:
    if isinstance(body, dict):
        data = body.get("data")
        if isinstance(data, dict):
            return data.get("errorCode")
    return None
