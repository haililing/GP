# workspace_admin.py　平台工作区维护。
# 管理员在这里管理备份、清理范围和隔离环境基线，日常执行用例不走重置流程。

"""管理员维护测试资产与隔离运行环境。"""

from pathlib import Path
from uuid import uuid4

from flask import current_app
from sqlalchemy import func
from sqlalchemy.exc import OperationalError

from . import env_service
from .audit import record
from .errors import AppError
from .models import (
    Artifact, AuthSession, Environment, EnvironmentLease, Keyword, PlatformExecutionConfig,
    Project, Role, RunLog, Snapshot, StepResult, Task, TestCase, User, WorkerStatus, db, now,
)


# 先汇总受影响的数据，供维护界面在用户确认前展示操作范围。
def inventory():
    counts = {}
    for model in (Project, TestCase, Task, Artifact, Environment, Snapshot):
        counts[model.__tablename__] = db.session.scalar(db.select(func.count()).select_from(model))
    return counts


# 检查并限制与工作区重置冲突的并发操作。
def lock_workspace():
    # 锁住完整范围，包括新项目、提交和租约的插入位置。归档期间禁止并发改写。
    for model in (Project, Task, Environment, EnvironmentLease):
        db.session.execute(db.select(model.id).with_for_update()).all()
    active = db.session.scalar(db.select(Task.id).where(Task.status.in_(["RUNNING", "QUEUED", "CANCELING"])))
    lease = db.session.scalar(db.select(EnvironmentLease.id).where(EnvironmentLease.released_at.is_(None)))
    busy = db.session.scalar(db.select(Environment.id).where(Environment.status.in_(["LEASED", "RESTORING"])))
    if active or lease or busy:
        raise AppError("WORKSPACE_BUSY", "请等待排队任务、运行任务及环境归还完成", 409)


# 从这里追踪维护前的检查与备份，再看实际清理哪些表。不要与单次任务的数据恢复混用。
def reset(expected):
    from scripts.recovery import ROOT, mysql_command, private_directory

    lock_workspace()
    keep = {model.__table__ for model in (
        User, AuthSession, Role, Keyword, PlatformExecutionConfig, WorkerStatus,
    )}
    # 仅处理项目派生表、环境和快照，独立的系统表默认保留。
    owned = {Project.__table__, Environment.__table__, Snapshot.__table__}
    for table in db.metadata.sorted_tables:
        if table not in keep and any(fk.column.table in owned for fk in table.foreign_keys):
            owned.add(table)
    tables = [table for table in reversed(db.metadata.sorted_tables) if table in owned]
    batches = {}
    for table in tables:
        key = list(table.primary_key.columns)[0]
        keys = db.session.scalars(db.select(key).order_by(key).with_for_update()).all()
        batches[table] = keys[999::1000]
    counts = inventory()
    if counts != expected or not any(counts.values()):
        raise AppError("STALE_INVENTORY", "清单已变化或为空，请重新核对", 409)
    folder = ROOT / ".local" / "backups" / f"workspace-{now():%Y%m%d-%H%M%S}-{uuid4().hex[:6]}"
    private_directory(folder)
    dump = folder / "database.sql"
    try:
        mysql_command("mysqldump", current_app.config["SQLALCHEMY_DATABASE_URI"], [
            "--single-transaction", "--no-tablespaces", "--set-gtid-purged=OFF",
            "--hex-blob", f"--result-file={dump}",
        ])
        if not dump.stat().st_size:
            raise RuntimeError("备份为空")
    except Exception as exc:
        raise AppError("BACKUP_FAILED", "平台备份失败，已中止清空", 500) from exc
    # 保留审计轨迹和磁盘上的原始证据，备份还原后继续按原路径访问。
    try:
        clear_tables(batches)
    except OperationalError as exc:
        code = exc.orig.args[0]
        raise AppError("RESET_FAILED", f"清空已回滚，数据库错误 {code}", 409) from None
    record("WORKSPACE_RESET", "归档并清空测试资产", details={"backup": folder.name, "counts": counts})
    db.session.commit()
    return {"backup": folder.name, "counts": counts}


def execute_batches(table, statement, bounds):
    # 短语句共用一个事务，避免大批历史截图、日志触发连接读取超时。
    key = list(table.primary_key.columns)[0]
    current = statement
    for bound in bounds:
        db.session.execute(current.where(key <= bound))
        current = statement.where(key > bound)
    db.session.execute(current)


def detach_audit_links():
    # 任务将被删除，保留审计事件及其历史编号，避免外键悬空。
    links = ("task_id", "case_result_id", "step_result_id")
    events = db.select(RunLog).where(
        RunLog.source == "AUDIT",
        db.or_(*(getattr(RunLog, key).is_not(None) for key in links)),
    ).with_for_update()
    for row in db.session.scalars(events):
        refs = {key: getattr(row, key) for key in links if getattr(row, key) is not None}
        row.details = {**row.details, "archived_refs": refs}
        for key in refs:
            setattr(row, key, None)
    db.session.flush()


def clear_tables(batches):
    detach_audit_links()
    steps = StepResult.__table__
    execute_batches(steps, steps.update().values(artifact_id=None), batches[steps])
    for table, bounds in batches.items():
        statement = table.delete()
        if table is RunLog.__table__:
            statement = statement.where(
                db.or_(RunLog.task_id.is_not(None), RunLog.case_result_id.is_not(None),
                       RunLog.step_result_id.is_not(None))
            )
        try:
            execute_batches(table, statement, bounds)
        except OperationalError as exc:
            code = exc.orig.args[0]
            raise AppError("RESET_FAILED", f"清空 {table.name} 已回滚，数据库错误 {code}", 409) from None


# 登记隔离环境时区分来源和目标，基线用于以后恢复该环境的业务数据。
def register_copy(source, target, use_current=False):
    from scripts.env.build_snapshot import capture_snapshot
    from scripts.env.dblock import db_write_lock
    from scripts.env.env_common import load_config
    from scripts.env.restore import preflight

    config = load_config()
    hosts = config["environments"]
    if source not in hosts or target not in hosts or (source == target) != use_current or target == "env_a":
        raise AppError("INVALID_ENVIRONMENT", "请选择有效的隔离执行环境，env_a 仅作来源", 400)
    original, runner = hosts[source], hosts[target]
    for code, other in hosts.items():
        if code == target:
            continue
        if any(other[key] == runner[key] for key in ("db", "redis_db", "frontend_port", "backend_port")):
            raise AppError("ENVIRONMENT_OVERLAP", "各执行环境的数据库、Redis 和端口必须隔离", 400)
        paths = [Path(info["upload_dir"]).resolve() for info in (other, runner)]
        if paths[0].is_relative_to(paths[1]) or paths[1].is_relative_to(paths[0]):
            raise AppError("UPLOAD_OVERLAP", "上传目录必须隔离", 400)
    lock_workspace()
    if db.session.scalar(db.select(Environment.id).where(Environment.code.in_([source, target]))):
        raise AppError("ALREADY_MANAGED", "来源或执行环境已在环境池中", 409)
    code = f"baseline_{uuid4().hex[:12]}"
    env = Environment(
        code=target, db_name=runner["db"], redis_db=runner["redis_db"],
        backend_url=f"http://127.0.0.1:{runner['backend_port']}",
        frontend_url=f"http://127.0.0.1:{runner['frontend_port']}",
        upload_dir=runner["upload_dir"], snapshot_code=code, status="FREE",
    )
    if not env_service.default_healthcheck(env):
        raise AppError("ENV_UNAVAILABLE", "请先启动执行环境的前后端", 409)
    try:
        with db_write_lock(original["db"], config=config, owner="baseline"):
            out = Path(config["snapshot_dir"]) / code
            out.mkdir(parents=True, exist_ok=False)
            meta = capture_snapshot(original["db"], out, config, code, original["upload_dir"], code, target)
            preflight(runner["db"], out, meta, config)
    except (Exception, SystemExit) as exc:
        raise AppError("BASELINE_FAILED", f"基线保存或兼容检查失败（{type(exc).__name__}）", 409) from None
    db.session.add(Snapshot(
        code=code, dump_path=str(out / "data.sql"), checksum=meta["fingerprint"],
        row_counts=meta["row_counts"], auto_increment=meta["auto_increment"],
        schema_version=meta["schema_version"], seed_version=code,
    ))
    db.session.add(env)
    record("ENVIRONMENT_REGISTERED", "登记独立执行环境及基线", details={
        "source": source, "target": target, "snapshot": code,
    })
    db.session.commit()
    return {"snapshot": code}
