"""隔离测试环境池注册、租约锁定与快照自动恢复服务（env_service.py）。

职责概述：
1. 环境池租用（acquire）：为任务筛选或绑定指定隔离环境（env_code），状态经 FREE → RESTORING → LEASED 转换；租用期间还原基线快照、核验前后端健康状态并全程持有目标业务库跨进程写锁。
2. 归还与原地恢复（release / restore_for_case）：任务收尾时自动将目标环境 MySQL 数据库与上传附件目录恢复至基线快照，恢复成功后释放回 FREE，失败则隔离标记为 BROKEN。
3. 孤儿租约回收与故障自愈（sweep / repair / auto_repair）：回收异常终结任务遗留的未释放租约，并在被测进程在线且满足冷却窗口时对 BROKEN 环境执行自动或人工修复。
"""

import socket
import threading
import time
from datetime import datetime, timezone
from urllib.parse import urlsplit

import requests

from . import audit
from .errors import AppError
from .models import Environment, EnvironmentLease, RunLog, Snapshot, Task, db

FREE, RESTORING, LEASED, BROKEN = "FREE", "RESTORING", "LEASED", "BROKEN"
TERMINAL_TASKS = {"COMPLETED", "FAILED", "INTERRUPTED", "CANCELLED"}

# 环境探针的 marker 前缀。恢复时（scripts/env/restore.py）按环境写进 `asset_env_probe`，
# 用例断言读它来证明「这次连的是哪台环境的库」。
# **大写**是有意的：marker 与库名（`ry_asset_env_b`，小写）放在同一行证据里时能一眼分清，
# 而且 A19 验收（`scripts/verify/sut_a_redesign/test_p12_env_binding.py`）就按大写比对。
ENV_MARKER_PREFIX = "AREDESIGN-"


# region 环境注册与基线快照
def env_marker(env_code):
    """`env_b` → `AREDESIGN-ENV_B`。`restore.py` 必须写入同一个字符串。"""
    return ENV_MARKER_PREFIX + str(env_code or "").strip().upper()


# 自愈的冷却窗口：同一个环境 5 分钟内只自动尝试一次。
# 不设它，一个 restore 真坏了的环境会被每个空闲 tick 反复重试，把 Worker 的时间全吃掉。
REPAIR_COOLDOWN_S = 300

LOCK = threading.Lock()


def now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


def register_environment(
    code, db_name, redis_db, backend_url, frontend_url, upload_dir, snapshot_code, note="", project_id=None
):
    env = db.session.scalar(db.select(Environment).where(Environment.code == code))
    if env is None:
        env = Environment(code=code)
        db.session.add(env)
    env.project_id = project_id
    env.db_name = db_name
    env.redis_db = redis_db
    env.backend_url = backend_url.rstrip("/")
    env.frontend_url = frontend_url.rstrip("/")
    env.upload_dir = upload_dir
    env.snapshot_code = snapshot_code
    env.note = note
    if env.status not in {FREE, LEASED, RESTORING, BROKEN}:
        env.status = FREE
    db.session.commit()
    return env


def register_snapshot(
    code, dump_path, checksum, row_counts, auto_increment, schema_version="", seed_version=""
):
    row = db.session.scalar(db.select(Snapshot).where(Snapshot.code == code))
    if row is None:
        row = Snapshot(code=code)
        db.session.add(row)
    row.dump_path = str(dump_path)
    row.checksum = checksum
    row.row_counts = row_counts
    row.auto_increment = auto_increment
    row.schema_version = schema_version
    row.seed_version = seed_version
    row.enabled = True
    db.session.commit()
    return row


def default_restore(env, snapshot_code):
    import sys
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))
    from scripts.env.restore import restore

    return restore(env.code, snapshot_code)
# endregion


# region 互斥锁、健康检查与快照兼容性
def _dblock():
    """懒加载跨进程写锁（scripts/env/dblock.py）：只有真正用到环境时才 import。"""
    import sys
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))
    from scripts.env import dblock

    return dblock


def _hold_db_for_lease(lease_id, env):
    """任务期间一直持有目标库写锁：探针/pytest/初始化脚本会因此拿不到锁而明确失败。

    为什么不是「只在恢复窗口加锁」：用例之间的空档里探针一写，恢复时整库 DELETE 就会把它
    连同行号一起冲掉，断言随后看到的是别的数据——历史上多次 ENV_UNAVAILABLE 与「任务完成但
    数据对不上」都出在这里。持到 release 才放，才谈得上「Worker 执行期间不得并发写」。
    """
    try:
        _dblock().hold_for_lease(
            lease_id, env.db_name, timeout=600.0, owner=f"worker:lease:{lease_id}:{env.code}"
        )
    except Exception as error:  # noqa: BLE001 - 拿不到锁要落成可查事实
        raise RuntimeError(
            f"目标库 {env.db_name} 正在被其他进程写入，Worker 无法独占：{str(error)[:300]}"
        ) from None


def _release_db_for_lease(lease_id):
    try:
        _dblock().release_for_lease(lease_id)
    except Exception:  # noqa: BLE001 - 释放失败不能影响租约归还
        pass


def default_healthcheck(env):
    try:
        backend = requests.get(env.backend_url + "/captchaImage", timeout=3)
        frontend = requests.get(env.frontend_url + "/", timeout=3)
        return backend.status_code == 200 and frontend.status_code == 200
    except requests.RequestException:
        return False


# 恢复前核对快照与目标环境的兼容性，避免使用错误的数据起点。
def snapshot_compat(env, snapshot_code):
    """租用/恢复前的兼容性预检：结构指纹、审批策略指纹、快照本体是否齐全。

    为什么在平台层再做一次（restore 里也有）：`acquire` 会先把环境置 RESTORING 再调 restore，
    等 restore 抛错时环境已经被标成 BROKEN —— 明明只是「快照过期，重建一下就好」，
    却要人工 repair 才能恢复。这里提前拒绝，环境保持 FREE，错误信息直接给出重建入口。
    """
    import json
    import sys
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))
    from scripts.env.env_common import load_config  # noqa: PLC0415
    from scripts.env.restore import preflight  # noqa: PLC0415

    config = load_config()
    snapshot_dir = Path(config["snapshot_dir"]) / snapshot_code
    meta_path = snapshot_dir / "meta.json"
    if not meta_path.exists():
        return False, {"error": f"快照 {snapshot_code} 不存在或缺少 meta.json：{snapshot_dir}"}
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    try:
        detail = preflight(env.db_name, snapshot_dir, meta, config, force=False)
    except Exception as error:  # noqa: BLE001 - 兼容性失败必须变成可读拒绝，不是 500
        return False, {"error": str(error)[:400], "snapshot": snapshot_code}
    detail["snapshot"] = snapshot_code
    return True, detail


def pinned(code, project_id=None):
    """校验「任务指定的环境」：存在、属于该项目（共享池 allowed）、不是 BROKEN。

    为什么要在建任务时校验：等提交、等 Worker 租用时才发现环境名写错，代价是一整轮排队 +
    `ENV_UNAVAILABLE`，而错误信息还分不清"名字错"和"真的没空闲"。建任务时就拒绝，最快。
    """
    env = db.session.scalar(db.select(Environment).where(Environment.code == code))
    if env is None:
        raise AppError("ENVIRONMENT_UNKNOWN", f"环境不存在：{code}", 400)
    if env.project_id is not None and project_id is not None and env.project_id != project_id:
        raise AppError("ENVIRONMENT_NOT_IN_PROJECT", f"环境 {code} 不属于该项目", 400)
    if env.status == BROKEN:
        raise AppError("ENVIRONMENT_BROKEN", f"环境 {code} 处于 BROKEN，先在「环境与凭据」页修复再提交", 409)
    return env
# endregion


# region 环境租用、释放与数据恢复
# ── 借出环境　选中目标、恢复起点、确认可用 ──
# 为任务选择环境并建立租约。租约把“谁在用”和“占用哪套环境”记录在一起。
def acquire(
    task_id=None, snapshot=None, purpose="TASK", timeout_s=30, restore_fn=None, health_fn=None, env_code=None
):
    """租一个环境：FREE → RESTORING → LEASED。失败置 BROKEN 并抛出异常。

    `env_code` 是**指定环境**（任务里写了 `environment_code` 时）：只认这一台，不排到别的
    FREE 环境上——"用哪台环境跑"必须是调用方能决定的事实，否则 env_b/env_variant 的证据
    只能靠"恰好 env_a 被占着"凑出来。指定的环境不空闲就明确失败，不改租别台。
    """

    # 允许传入恢复和健康检查函数，便于把具体执行方式与租用流程分开。正常运行使用默认实现。
    restore_fn = restore_fn or default_restore
    health_fn = health_fn or default_healthcheck
    # 只有走真实 restore 时才做快照兼容性预检：单元测试注入的 fake_restore 自带语义，
    # 真实 restore 才需要「旧快照不许静默恢复」这道闸门。
    check_snapshot = restore_fn is default_restore

    # deadline 控制等待可用环境的时长。等待环境与用例里等待页面元素属于不同阶段。
    deadline = time.monotonic() + timeout_s
    with LOCK:
        # 有指定编号时先检查目标。没有指定才允许后面的查询从可用池中挑选，
        # 不能因指定环境忙就自动换环境。
        if env_code:
            db.session.expire_all()
            env = db.session.scalar(
                db.select(Environment).where(Environment.code == env_code).with_for_update()
            )
            if env is None:
                db.session.rollback()
                raise RuntimeError(f"ENV_UNAVAILABLE: 环境不存在：{env_code}")
            if env.status != FREE:
                db.session.rollback()
                raise RuntimeError(
                    f"ENV_UNAVAILABLE: 指定环境 {env_code} 当前为 {env.status}，不是 FREE；"
                    "不自动改租其它环境，请等它释放或先修复"
                )
        while True:
            db.session.expire_all()

            # 读取任务所属项目，判断哪些环境在当前任务的可选范围内，避免跨项目使用专属环境。
            task = db.session.get(Task, task_id) if task_id else None
            if task is None:
                scope = Environment.project_id.is_(None)
            else:
                scope = db.or_(Environment.project_id.is_(None), Environment.project_id == task.project_id)
            if env_code is None:
                env = db.session.scalar(
                    db.select(Environment)
                    .where(Environment.status == FREE, scope)
                    .order_by(Environment.id)
                    .limit(1)
                    .with_for_update(skip_locked=True)
                )
            if env is not None:
                break
            db.session.rollback()
            if time.monotonic() >= deadline:
                raise RuntimeError("ENV_UNAVAILABLE: 没有空闲测试环境")
            time.sleep(0.5)

        # 真正选定环境后才能确定默认快照。任务提交时不一定已经知道最后会租到哪台环境。
        snapshot_code = snapshot or env.snapshot_code
        if check_snapshot:
            compatible, compat_detail = snapshot_compat(env, snapshot_code)
            if not compatible:
                db.session.rollback()
                detail = compat_detail.get("error", "快照不兼容")
                raise RuntimeError(
                    "SNAPSHOT_INCOMPATIBLE: " + detail + "；请先对齐迁移并用 bootstrap_env.py 重建该快照"
                )

        # 先把环境标为恢复中并登记租约，再执行耗时的实际恢复。
        # 其他任务不能把准备中的环境当成空闲环境。
        env.status = RESTORING
        lease = EnvironmentLease(
            environment_id=env.id,
            task_id=task_id,
            purpose=purpose,
            snapshot_code=snapshot_code,
            started_at=now(),
            result="PENDING",
        )
        db.session.add(lease)
        db.session.commit()
        lease_id, env_id = lease.id, env.id

        try:
            result = restore_fn(env, snapshot_code)
        except Exception as error:  # noqa: BLE001 - 环境故障要落到租约与状态
            env = db.session.get(Environment, env_id)
            lease = db.session.get(EnvironmentLease, lease_id)

            # 恢复失败时环境起点不可信，需要记录错误并隔离该环境，防止将残留数据交给下一个任务。
            env.status = BROKEN
            lease.result = "RESTORE_FAILED"
            lease.released_at = now()
            lease.detail = {"error": str(error)[:400]}
            db.session.commit()
            raise

        lease = db.session.get(EnvironmentLease, lease_id)

        # ready_at 记录恢复完成的时间，后面仍需验证服务是否可用。
        # 租约处于 OK 也要结合释放时间判断是否结束。
        lease.ready_at = now()
        lease.restore_ms = result.get("total_ms")
        lease.fingerprint = result.get("fingerprint")
        if not health_fn(env):
            env.status = BROKEN
            lease.result = "HEALTH_FAILED"
            lease.released_at = now()
            db.session.commit()
            raise RuntimeError("ENV_UNHEALTHY: 环境健康检查失败")

        # 只有恢复和健康检查都通过后才转为已租用，
        # Worker 从这里拿到后续执行需要的租约编号。
        env.status = LEASED
        env.last_ready_at = now()
        lease.result = "OK"
        db.session.commit()
        _hold_db_for_lease(lease.id, env)
        return lease.id


# ── 归还环境　业务结束和恢复完成是两个时间点 ──
# 任务业务步骤结束后还要归还环境，恢复结果与业务结果分别记录。
def release(lease_id, restore_fn=None):
    """归还环境：恢复 baseline 后置 FREE；恢复失败置 BROKEN。"""
    restore_fn = restore_fn or default_restore
    with LOCK:
        lease = db.session.get(EnvironmentLease, lease_id)

        # 已经归还过的租约不能重复恢复，否则可能覆盖下一条任务正在使用的数据。
        if lease is None or lease.released_at is not None:
            return False
        env = db.session.get(Environment, lease.environment_id)

        # 正在恢复时保持不可分配。成功才能回到 FREE，
        # 恢复失败则转为 BROKEN 并保留错误详情。
        env.status = RESTORING
        db.session.commit()
        try:
            result = restore_fn(env, env.snapshot_code)
            env.status = FREE
            lease.result = "OK"
            lease.restore_ms = (result or {}).get("total_ms") or lease.restore_ms
        except Exception as error:  # noqa: BLE001
            env.status = BROKEN
            lease.result = "RELEASE_FAILED"
            lease.detail = {"code": "RELEASE_RESTORE_FAILED", "error": str(error)[:400]}

        # released_at 表示租用已经结束。是否恢复成功还要看 result，
        # 单凭结束时间不能得出结论。
        lease.released_at = now()
        db.session.commit()
        _release_db_for_lease(lease_id)
        return True


# 这条路径只为按用例恢复的策略服务。
# 工作台共享一批数据的任务由 release 在整批收尾时恢复。
# 只有指定的恢复策略才在用例边界调用。需要跨用例保留申请时，必须确认采用任务级恢复。
def restore_for_case(lease_id, snapshot=None, restore_fn=None):
    """用例级恢复：环境仍归本任务所有，只把数据恢复到指定场景快照。"""
    restore_fn = restore_fn or default_restore
    lease = db.session.get(EnvironmentLease, lease_id)
    if lease is None or lease.released_at is not None:
        raise RuntimeError("LEASE_NOT_ACTIVE: 租约已释放，无法恢复")
    env = db.session.get(Environment, lease.environment_id)
    snap = snapshot or env.snapshot_code
    compatible, compat_detail = snapshot_compat(env, snap)
    if not compatible:
        raise RuntimeError(
            "SNAPSHOT_INCOMPATIBLE: " + compat_detail.get("error", "快照不兼容") + "；请先重建场景快照"
        )
    env.status = RESTORING
    db.session.commit()
    result = restore_fn(env, snap)
    env.status = LEASED
    detail = dict(lease.detail or {})
    detail["case_restores"] = int(detail.get("case_restores", 0)) + 1
    detail["last_restore_ms"] = result.get("total_ms")
    detail["last_snapshot"] = snap
    lease.detail = detail
    db.session.commit()
    return result
# endregion


# region 过期租约与任务环境绑定
# 异常退出可能遗留占用记录，回收逻辑需要结合任务和租约状态判断。
def sweep(restore_fn=None):
    """回收孤儿租约：环境被占用但任务已终结（或没有任务）。"""
    restore_fn = restore_fn or default_restore
    recovered = []
    with LOCK:
        rows = db.session.scalars(
            db.select(EnvironmentLease).where(EnvironmentLease.released_at.is_(None))
        ).all()
        for lease in rows:
            task = db.session.get(Task, lease.task_id) if lease.task_id else None
            orphan = task is None or task.status in TERMINAL_TASKS
            if not orphan:
                continue
            env = db.session.get(Environment, lease.environment_id)
            env.status = RESTORING
            db.session.commit()
            try:
                result = restore_fn(env, env.snapshot_code)
                env.status = FREE
                lease.result = "ORPHAN_RECOVERED"
                lease.restore_ms = result.get("total_ms")
            except Exception as error:  # noqa: BLE001
                env.status = BROKEN
                lease.result = "ORPHAN_FAILED"
                lease.detail = {"code": "ORPHAN_RESTORE_FAILED", "error": str(error)[:400]}
            lease.released_at = now()
            db.session.commit()
            _release_db_for_lease(lease.id)
            recovered.append(lease.id)
    return recovered


def status():
    """历史入口：只给摘要。新代码用 status_detail()——它还带租约与"卡死"判定。"""
    return [
        {
            "code": row["code"],
            "status": row["status"],
            "snapshot": row["snapshot"],
            "backend": row["backend_url"],
            "last_ready_at": row["last_ready_at"],
        }
        for row in status_detail()
    ]


def open_lease(environment_id):
    """该环境当前未释放的租约（正常至多一条）。"""
    return db.session.scalar(
        db.select(EnvironmentLease)
        .where(
            EnvironmentLease.environment_id == environment_id,
            EnvironmentLease.released_at.is_(None),
        )
        .order_by(EnvironmentLease.id.desc())
    )


def binding(env, lease=None, project_id=None):
    """环境 → 「业务库绑定」：任务执行期与任务级清理都靠它决定连哪个库。

    为什么要把这件事做成显式绑定：用例里的 `datasource` 是**保存用例时冻结**的，写的是项目
    profile 里的库（历史上就是 `ry_asset_env_a`）。Worker 每次 acquire 会整库恢复**某一个**
    环境，断言却还指着 env_a——env_b/env_variant 上「库断言通过」其实看的是别的库，写数据也
    写错了地方。所以运行期必须按租约重新绑一次，而不是信任冻结值。

    这里只陈述事实（env_code / db_name / 地址 / 上传目录），不做策略判断：缺 `db_name`、
    环境不属于本项目，一律由调用方（Engine / auto_cleanup）明确拒绝。**这里绝不补默认库名**
    ——"缺了就回退 env_a"正是要根治的那条路。
    """
    return {
        "env_code": (env.code or "").strip(),
        "db_name": (env.db_name or "").strip(),
        "backend_url": env.backend_url,
        "frontend_url": env.frontend_url,
        "upload_dir": env.upload_dir,
        "environment_id": env.id,
        "lease_id": lease.id if lease is not None else None,
        "env_project_id": env.project_id,
        "project_id": project_id,
    }


def binding_for_lease(lease_id, project_id=None):
    """按租约取绑定（租约/环境行缺失返回 None，由调用方明确失败）。"""
    lease = db.session.get(EnvironmentLease, lease_id)
    if lease is None:
        return None
    env = db.session.get(Environment, lease.environment_id)
    if env is None:
        return None
    return binding(env, lease, project_id)


# 用任务当前租约确定数据源绑定，避免界面和数据检查访问不同环境。
def binding_for_task(task_id):
    """任务**当前未释放**租约对应的环境绑定；没有租约返回 None。

    `auto_cleanup` 用它而不是项目 profile 的 datasource：任务级清理必须和任务写在同一个库，
    否则「在 env_b 上写了夹具、却去 env_a 按谓词删」——删不到是轻的，删到同名标识的别的东西
    才是事故。
    """
    lease = db.session.scalar(
        db.select(EnvironmentLease)
        .where(EnvironmentLease.task_id == task_id, EnvironmentLease.released_at.is_(None))
        .order_by(EnvironmentLease.id.desc())
    )
    if lease is None:
        return None
    env = db.session.get(Environment, lease.environment_id)
    if env is None:
        return None
    task = db.session.get(Task, task_id)
    return binding(env, lease, task.project_id if task is not None else None)
# endregion


# region 运行状态、修复记录与冷却时间
def _iso(value):
    """与 models.public() 同一口径：库里存的是 naive UTC，出去必须带 Z，否则前端会按本地时间解。"""
    return value.isoformat() + "Z" if value else None


def describe(env):
    lease = open_lease(env.id)
    return {
        "code": env.code,
        "status": env.status,
        "project_id": env.project_id,
        "snapshot": env.snapshot_code,
        "backend_url": env.backend_url,
        "frontend_url": env.frontend_url,
        "upload_dir": env.upload_dir,
        "db_name": env.db_name,
        "redis_db": env.redis_db,
        "note": env.note,
        "last_ready_at": _iso(env.last_ready_at),
        "open_lease": None
        if lease is None
        else {
            "id": lease.id,
            "task_id": lease.task_id,
            "purpose": lease.purpose,
            "started_at": _iso(lease.started_at),
        },
        # BROKEN 且没有未释放租约 = 没有任何进程会再碰它：sweep 只看未释放租约，
        # acquire 只挑 FREE。这种环境只能由人（或下面这个 repair）来复活。
        "stuck": env.status == BROKEN and lease is None,
    }


def status_detail():
    """环境池现状：每条环境 + 未释放租约 + 是否卡死。"""
    return [describe(env) for env in db.session.scalars(db.select(Environment).order_by(Environment.id))]


def stuck_codes():
    return [row["code"] for row in status_detail() if row["stuck"]]


def _record_repair(env, origin, ok, reason, restore_ms):
    audit.record(
        "ENV_REPAIRED" if ok else "ENV_REPAIR_FAILED",
        f"{env.code} 环境恢复{'成功' if ok else '失败'}",
        source="ENV",
        level="INFO" if ok else "ERROR",
        details={
            "environment": env.code,
            "origin": origin,
            "restore_ms": restore_ms,
            "reason": (reason or "")[:400],
        },
    )
    db.session.commit()


def _last_repair_at(code):
    """该环境最近一次修复尝试的时间。用于冷却，不建新表——RunLog 本来就是这件事的账本。"""
    rows = db.session.scalars(
        db.select(RunLog)
        .where(RunLog.source == "ENV", RunLog.event.in_(["ENV_REPAIRED", "ENV_REPAIR_FAILED"]))
        .order_by(RunLog.id.desc())
        .limit(50)
    ).all()
    for row in rows:
        if (row.details or {}).get("environment") == code:
            return row.created_at
    return None


def _cooling(code, cooldown_s):
    if cooldown_s <= 0:
        return False
    last = _last_repair_at(code)
    return last is not None and (now() - last).total_seconds() < cooldown_s


def sut_reachable(env, timeout=1.0):
    """被测系统的进程在不在（两个端口都要求能连上）。

    为什么先问这一句：恢复只动数据库。SUT 没起时恢复照样成功，但健康检查必然失败，
    结果就是 BROKEN → 恢复 → 健康失败 → BROKEN 的循环，每五分钟白跑一次 mysqldump。
    实测踩过：env_b 的 18093/18094 本来就没起，自动修复每轮都"修"一次。
    """
    for url in (env.backend_url, env.frontend_url):
        parts = urlsplit(url)
        host, port = parts.hostname, parts.port or (443 if parts.scheme == "https" else 80)
        if not host:
            return False
        try:
            with socket.create_connection((host, port), timeout):
                pass
        except OSError:
            return False
    return True
# endregion


# region 手动修复与自动恢复
# 修复入口需要考虑仍在使用的环境，不能把暂时繁忙当作故障。
def repair(code, restore_fn=None, health_fn=None, origin="MANUAL"):
    """把一个环境拉回 FREE——BROKEN 之后唯一的复活点。

    为什么不靠 acquire：acquire 只挑 FREE，BROKEN 永远不会被它选中。
    为什么不靠 sweep：sweep 只扫 `released_at IS NULL` 的租约，而失败路径
    （acquire 的 RESTORE_FAILED / HEALTH_FAILED、release 的恢复失败）都会先把租约关掉，
    所以那些环境在库里就是"状态 BROKEN、没有租约、没人管"——看起来完全正常，任务却全部
    ENV_UNAVAILABLE。HANDOVER §6 记的"白干一天"就是这条。
    """
    restore_fn = restore_fn or default_restore
    health_fn = health_fn or default_healthcheck
    with LOCK:
        env = db.session.scalar(db.select(Environment).where(Environment.code == code))
        if env is None:
            raise AppError("NOT_FOUND", "环境不存在", 404)
        lease = open_lease(env.id)
        if lease is not None:
            raise AppError(
                "ENV_BUSY",
                "环境有未释放的租约，先让任务收尾或等 sweep 回收",
                409,
                {"lease_id": lease.id, "task_id": lease.task_id},
            )
        previous = env.status
        if previous == FREE:
            return {
                "code": env.code,
                "status": FREE,
                "previous": previous,
                "restored": False,
                "restore_ms": None,
            }
        if not sut_reachable(env):
            raise AppError(
                "ENV_NOT_RUNNING",
                "被测系统未启动：端口没有监听。恢复只动数据库，救不了没起的进程——"
                "先用 scripts/env/start_sut.py 起这个环境，再回来修复",
                409,
                {
                    "environment": code,
                    "backend_url": env.backend_url,
                    "frontend_url": env.frontend_url,
                },
            )
        env.status = RESTORING
        db.session.commit()
        started = time.monotonic()
        try:
            result = restore_fn(env, env.snapshot_code)
        except Exception as error:  # noqa: BLE001 - 恢复失败必须落成可查事实，不能只抛
            db.session.rollback()
            env = db.session.scalar(db.select(Environment).where(Environment.code == code))
            env.status = BROKEN
            db.session.commit()
            elapsed = int((time.monotonic() - started) * 1000)
            _record_repair(env, origin, False, str(error), elapsed)
            raise AppError(
                "ENV_REPAIR_FAILED",
                f"恢复失败，环境仍为 BROKEN：{str(error)[:300]}",
                409,
                {"environment": code},
            ) from error
        restore_ms = (
            int(result.get("total_ms") or (time.monotonic() - started) * 1000)
            if isinstance(result, dict)
            else int((time.monotonic() - started) * 1000)
        )
        if not health_fn(env):
            env.status = BROKEN
            db.session.commit()
            _record_repair(env, origin, False, "健康检查失败", restore_ms)
            raise AppError(
                "ENV_UNHEALTHY",
                "恢复完成但健康检查失败，环境仍为 BROKEN",
                409,
                {"environment": code},
            )
        env.status = FREE
        env.last_ready_at = now()
        db.session.commit()
        _record_repair(env, origin, True, "", restore_ms)
        return {
            "code": env.code,
            "status": FREE,
            "previous": previous,
            "restored": True,
            "restore_ms": restore_ms,
        }


def auto_repair(limit=1, cooldown_s=REPAIR_COOLDOWN_S, restore_fn=None, health_fn=None):
    """Worker 空闲时自愈：只碰 BROKEN 且无租约的环境，同一个环境冷却期内不重复试。

    失败不抛——空闲路径上的异常会把 Worker 循环打断，这比环境坏掉更糟。
    """
    result = {"attempted": [], "repaired": [], "failed": [], "skipped": [], "not_running": []}
    attempts = 0
    for code in stuck_codes():
        if attempts >= limit:
            break
        if _cooling(code, cooldown_s):
            result["skipped"].append(code)
            continue
        result["attempted"].append(code)
        try:
            result["repaired"].append(repair(code, restore_fn=restore_fn, health_fn=health_fn, origin="AUTO"))
            attempts += 1
        except AppError as error:
            # 没起的 SUT 不算"修复失败"：恢复根本没有发生，不写 RunLog、不进冷却、不占名额，
            # 这样进程一起来，下一个空闲 tick 就能修。
            if error.code == "ENV_NOT_RUNNING":
                result["not_running"].append(code)
                continue
            attempts += 1
            result["failed"].append({"environment": code, "code": error.code, "message": error.message})
    return result
# endregion
