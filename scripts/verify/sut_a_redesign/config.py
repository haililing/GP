"""A 系统改造：验收测试运行时配置装载。

凭据只从 ``.local/a-redesign-runtime.json`` 读取，**不打印**。
本模块只负责读取与校验，不做任何网络请求。
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

PF_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_RUNTIME = PF_ROOT / ".local" / "a-redesign-runtime.json"
ENV_FILE = PF_ROOT / ".local" / "env.json"


class RuntimeConfigMissing(RuntimeError):
    """缺少运行时配置；必须显式失败，不能全部 SKIP 后宣称通过。"""


@dataclass(frozen=True)
class DbConfig:
    host: str
    port: int
    user: str
    # repr=False：pytest 失败时会把 fixture 打进报告，口令不能进入任何输出
    password: str = field(repr=False)
    database: str


@dataclass(frozen=True)
class RuntimeConfig:
    base_url: str
    db: DbConfig
    users: dict[str, dict[str, str]] = field(default_factory=dict, repr=False)
    run_key: str = "default"

    def creds(self, alias: str) -> tuple[str, str]:
        item = self.users.get(alias)
        if not item:
            raise RuntimeConfigMissing(
                f"运行时配置缺少账号别名 {alias!r}；请先执行 P1 账号准备脚本。"
            )
        return item["username"], item["password"]


def load_runtime(path: str | Path | None = None) -> RuntimeConfig:
    env_path = os.environ.get("A_REDESIGN_RUNTIME")
    target = Path(path or env_path or DEFAULT_RUNTIME)
    if not target.exists():
        raise RuntimeConfigMissing(
            f"缺少 {target}。先运行 python scripts/verify/sut_a_redesign/prepare_runtime.py 生成。"
        )
    raw: dict[str, Any] = json.loads(target.read_text(encoding="utf-8"))
    db = raw.get("db") or {}
    missing = [k for k in ("host", "port", "user", "password", "database") if not db.get(k)]
    if missing:
        raise RuntimeConfigMissing(f"运行时配置 db 段缺字段: {missing}")
    return RuntimeConfig(
        base_url=str(raw["base_url"]).rstrip("/"),
        db=DbConfig(
            host=db["host"],
            port=int(db["port"]),
            user=db["user"],
            password=db["password"],
            database=db["database"],
        ),
        users=raw.get("users") or {},
        run_key=str(raw.get("run_key") or "default"),
    )


def load_runtime_env(env_code: str = "env_a", path: str | Path | None = None) -> RuntimeConfig:
    """按环境代码装载运行时配置：账号/库口令仍来自 ``a-redesign-runtime.json``，
    只把 ``base_url`` 与 ``database`` 换成本环境。

    为什么需要它：``env_a``/``env_b``/``env_variant`` 三套 A 同时在线，默认配置写的是 env_a；
    探针被指定跑 env_b 时若沿用默认 base_url，会把会话种到另一个环境的库上（P3 首轮踩过）。
    """
    if not ENV_FILE.exists():
        raise RuntimeConfigMissing(f"缺少 {ENV_FILE}，无法按环境代码选库")
    envs = (json.loads(ENV_FILE.read_text(encoding="utf-8")).get("environments") or {})
    if env_code not in envs:
        raise RuntimeConfigMissing(f"未知环境 {env_code!r}；可选 {sorted(envs)}")
    env = envs[env_code]
    base = load_runtime(path)
    return RuntimeConfig(
        base_url=f"http://127.0.0.1:{int(env['backend_port'])}",
        db=DbConfig(host=base.db.host, port=base.db.port, user=base.db.user,
                    password=base.db.password, database=str(env["db"])),
        users=base.users,
        run_key=env_code,
    )


def front_url_of(env_code: str = "env_a") -> str:
    """环境代码 → 前端地址（``.local/env.json`` 的 ``frontend_port``）。"""
    if not ENV_FILE.exists():
        raise RuntimeConfigMissing(f"缺少 {ENV_FILE}，无法推断前端端口")
    envs = (json.loads(ENV_FILE.read_text(encoding="utf-8")).get("environments") or {})
    if env_code not in envs:
        raise RuntimeConfigMissing(f"未知环境 {env_code!r}；可选 {sorted(envs)}")
    return f"http://127.0.0.1:{int(envs[env_code]['frontend_port'])}"
