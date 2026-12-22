# -*- coding: utf-8 -*-
"""跨进程「目标库写者」锁。

锁的对象是**库**，不是环境代码：同一个库既会被整库恢复（DELETE 全表 → 导入 data.sql）
碰，也会被探针夹具、pytest、初始化/清理脚本碰。这些写者分处不同进程，`threading.Lock`
管不到它们，所以用 MySQL 会话级命名锁（`GET_LOCK`，服务端全局唯一）：

- Worker 在**整个任务生命周期**里持有它（acquire 之后到 release 之前），
  任务内的用例级恢复是同进程重入，不额外加锁；
- 归还环境/回收孤儿租约时的整库恢复持锁执行；
- 探针、pytest、初始化/清理脚本在写目标库之前也要拿同一把锁，拿不到就**明确失败**，
  而不是「以为在写、其实正在被恢复清空」。

为什么不用文件锁：三台环境库在同一个 MySQL 实例上，进程可能在不同工作目录、甚至不同机器
（演练库）；命名锁跟着库走，才是同一个互斥域。Windows 上 msvcrt 的字节锁只能锁本机文件，
一旦有人从另一台机器跑 pytest 就形同虚设。

锁名 `aredesign:write:<db>`（MySQL 限制锁名 ≤ 64 字符，库名最长 64，这里截断到 48）。
"""

from __future__ import annotations

import json
import os
import threading
from contextlib import contextmanager
from pathlib import Path

import pymysql

ROOT = Path(__file__).resolve().parents[2]
LOCK_DIR = ROOT / ".local" / "locks"
LOCK_PREFIX = "aredesign:write:"

_GUARD = threading.Lock()
# 同进程重入：Worker 任务级持锁后，用例级 restore / 清理脚本会再次进来，
# 若每次都去 GET_LOCK，MySQL 会让"同一连接"成功、但这里是新连接 → 自己把自己锁死。
_HOLDERS: dict[str, "_Holder"] = {}


class DbLockTimeout(RuntimeError):
    """等锁超时：目标库当前被别的写者（通常是 Worker 任务）占用。"""


class _Holder:
    __slots__ = ("depth", "conn", "name", "owner", "path")

    def __init__(self, conn, name: str, owner: str, path: Path):
        self.conn, self.name, self.owner, self.path, self.depth = conn, name, owner, path, 1


def lock_name(db: str) -> str:
    return LOCK_PREFIX + str(db or "").strip()[:48]


def owner_path(db: str) -> Path:
    return LOCK_DIR / f"db-{str(db or '').strip()}.owner.json"


def _read_owner(db: str) -> dict:
    path = owner_path(db)
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _write_owner(db: str, owner: str, name: str) -> None:
    LOCK_DIR.mkdir(parents=True, exist_ok=True)
    path = owner_path(db)
    payload = {"db": db, "lock": name, "owner": owner, "pid": os.getpid()}
    try:
        path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    except OSError:
        pass  # 诊断信息写不进去不影响互斥本身


def _connect(config: dict | None, creds: dict | None = None):
    if creds:
        return pymysql.connect(
            host=creds["host"],
            port=int(creds.get("port") or 3306),
            user=creds["user"],
            password=creds["password"],
            charset="utf8mb4",
            autocommit=True,
        )
    if config is None:
        from scripts.env.env_common import load_config

        config = load_config()
    mysql = config["mysql"]
    return pymysql.connect(
        host=mysql["host"],
        port=mysql["port"],
        user=mysql["root_user"],
        password=mysql["root_password"],
        charset="utf8mb4",
        autocommit=True,
    )


def acquire_db_lock(db: str, *, config: dict | None = None, creds: dict | None = None,
                    timeout: float = 120.0, owner: str = "", wait: bool = True) -> _Holder:
    """拿锁；同进程重入只加计数，不改会话。"""
    name = lock_name(db)
    with _GUARD:
        holder = _HOLDERS.get(name)
        if holder is not None:
            holder.depth += 1
            return holder
    conn = _connect(config, creds)
    try:
        with conn.cursor() as cur:
            if wait:
                cur.execute("SELECT GET_LOCK(%s, %s)", (name, max(1, int(timeout))))
                got = cur.fetchone()[0]
            else:
                cur.execute("SELECT GET_LOCK(%s, 0)", (name,))
                got = cur.fetchone()[0]
        if got != 1:
            other = _read_owner(db)
            conn.close()
            who = f"，当前持有者 {other.get('owner')}（pid {other.get('pid')}）" if other else ""
            raise DbLockTimeout(
                f"目标库 {db} 正在被写入，等待 {int(timeout)}s 未拿到写锁{who}；"
                "请等 Worker 任务结束后再跑写库脚本")
    except DbLockTimeout:
        raise
    except Exception:
        conn.close()
        raise
    holder = _Holder(conn, name, owner or "unknown", owner_path(db))
    with _GUARD:
        _HOLDERS[name] = holder
    _write_owner(db, holder.owner, name)
    return holder


def release_db_lock(holder: _Holder | None) -> None:
    if holder is None:
        return
    with _GUARD:
        current = _HOLDERS.get(holder.name)
        if current is None:
            return
        if current.depth > 1:
            current.depth -= 1
            return
        _HOLDERS.pop(holder.name, None)
    try:
        with holder.conn.cursor() as cur:
            cur.execute("SELECT RELEASE_LOCK(%s)", (holder.name,))
            cur.fetchone()
    finally:
        try:
            holder.conn.close()
        finally:
            try:
                holder.path.unlink()
            except OSError:
                pass


@contextmanager
def db_write_lock(db: str, *, config: dict | None = None, creds: dict | None = None,
                  timeout: float = 120.0, owner: str = ""):
    """写目标库的临界区。用法：`with db_write_lock("ry_asset_env_a", owner="probe"):`

    `creds` 用于业务账号（探针/pytest）；不给则读 `.local/env.json` 的 root 账号（恢复/初始化）。
    同一把命名锁，与连的是哪个账号无关。
    """
    holder = acquire_db_lock(db, config=config, creds=creds, timeout=timeout, owner=owner)
    try:
        yield holder
    finally:
        release_db_lock(holder)


# 租约维度的长持有人：Worker 任务期间一直握着，release/sweep 时放掉。
_LEASE: dict[int, _Holder] = {}


def hold_for_lease(lease_id: int, db: str, *, config: dict | None = None,
                   timeout: float = 600.0, owner: str = "") -> None:
    if lease_id in _LEASE:
        return
    _LEASE[lease_id] = acquire_db_lock(
        db, config=config, timeout=timeout, owner=owner or f"worker:lease:{lease_id}")


def release_for_lease(lease_id: int) -> None:
    release_db_lock(_LEASE.pop(lease_id, None))


def lease_holder(lease_id: int) -> _Holder | None:
    return _LEASE.get(lease_id)
