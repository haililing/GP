"""后台 Worker 任务调度器与浏览器生命周期运行器（worker/runtime.py）。

职责概述：
1. 单实例守护与独立心跳（Worker.run / heartbeat / guard）：通过文件互斥锁保证单 Worker 进程运行，后台独立线程定期刷新 WorkerStatus 与活跃任务心跳，并在执行间隙实时响应取消或停止信号。
2. 环境感知并发调度（_dispatch）：最多在两套不同隔离环境上并发调度任务（默认串行 1），空闲期自动推进定时回归计划（tick_schedules）与 BROKEN 环境自愈（tick_environment）。
3. 任务全流程驱动（execute_task / finalize）：复核已冻结任务快照 → 从环境池租用并绑定隔离环境（acquire） → 启动 Playwright 浏览器按用例隔离 BrowserContext → 逐步调用 Engine.execute 执行关键字、采集截图证据与六维 UI 质量数据 → 结算终态并在 finally 中归还恢复隔离环境（release）。
"""

import os
import threading
import time
import traceback
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import urljoin, urlsplit

from playwright.sync_api import sync_playwright
from sqlalchemy import func, update
from sqlalchemy.orm import Session

from platform_app import cleanup as cleanup_service
from platform_app import datasource as datasource_service
from platform_app import env_service
from platform_app import findings as finding_service
from platform_app import defects
from platform_app import schedules
from platform_app.contracts import parse_viewport
from platform_app.errors import AppError
from platform_app.models import (
    CaseResult,
    Environment,
    EnvironmentLease,
    ProjectProfile,
    SecretConfig,
    StepResult,
    Task,
    TaskCase,
    WorkerStatus,
    db,
)
from platform_app.security import decrypt_secret
from platform_app.task_service import (
    check_security,
    claim,
    close_unfinished,
    db_now,
    log,
    owned,
    recover_stale,
    unexecuted_probe,
)

from .engine import Engine, Fault
from .evidence import capture, current_url
from .inspectors import build_registry

# 默认矩阵。真正的取值来自 TaskCase.browser / TaskCase.viewport（提交时展开）。
DEFAULT_VIEWPORT = "1440x900"
DEFAULT_BROWSER = "chromium"

FAILURE_CATEGORY = {
    "ELEMENT_NOT_FOUND": "LOCATOR",
    "ELEMENT_NOT_VISIBLE": "LOCATOR",
    "LOCATOR_NOT_UNIQUE": "LOCATOR",
    "ELEMENT_NOT_ACTIONABLE": "LOCATOR",
    "ASSERTION_FAILED": "ASSERTION",
    "PRECONDITION_FAILED": "ASSERTION",
    "POSTCONDITION_FAILED": "ASSERTION",
    "WAIT_TIMEOUT": "TIMEOUT",
    "STEP_TIMEOUT": "TIMEOUT",
    "ACTION_TIMEOUT": "TIMEOUT",
    "TASK_TIMEOUT": "TIMEOUT",
    "BROWSER_START_FAILED": "ENV",
    "BROWSER_DISCONNECTED": "ENV",
    "BROWSER_ACTION_ERROR": "ENV",
    "ORIGIN_NOT_ALLOWED": "ENV",
    "DATABASE_UNAVAILABLE": "ENV",
    "WORKER_STOP_REQUESTED": "ENV",
    "WORKER_HEARTBEAT_LOST": "ENV",
    "INVALID_SNAPSHOT": "SCRIPT",
    "UNSUPPORTED_SNAPSHOT_VERSION": "SCRIPT",
    "UNSUPPORTED_CONTROL": "SCRIPT",
    "EXECUTION_ERROR": "SCRIPT",
    "STATE_RULE_ERROR": "SCRIPT",
}


# region 页面状态、错误分类与进程锁
def settle(page, budget_ms=50):
    """把排队中的浏览器事件派发出来。

    Playwright 同步 API 只在调用它的时候处理事件队列；而 Budget.pause() 用的是 time.sleep，
    等待期间到达的 console / response 事件会一直挂在队列里。不在采集前泵一次，
    最后 600ms 内发生的错误就会凭空消失——这正是"采集器看起来没工作"最常见的原因。
    """
    try:
        if page is not None and not page.is_closed():
            page.wait_for_timeout(budget_ms)
    except Exception:
        pass


def failure_category(code):
    return FAILURE_CATEGORY.get(code, "SCRIPT" if code else None)


def active_page(engine, page):
    """这条用例当前真正在执行步骤的那张页。

    步骤跑在 Engine 的会话页上：`SET_SESSION` 第一次出现时 `engine.open_session()` 会新建
    context+page 并把活动会话切过去，之后所有动作都在那张页上。runtime 自己在用例开始时建的
    默认 `context/page` 从此一直停在 `about:blank`——截图与 current_url 若取默认页，就会得到
    "有产物、有大小、地址是 about:blank" 的白图（P6 的 483 步全中）。

    所以证据一律取 `engine.page`（活动会话页），只有 engine 不存在或没有会话时才退回默认页。
    """
    if engine is not None:
        try:
            candidate = engine.page
        except Exception:
            candidate = None
        if candidate is not None:
            try:
                if not candidate.is_closed():
                    return candidate
            except Exception:
                pass
    return page


class ProcessLock:
    """兼容历史的引用点：真正的实现搬到 platform_app.proclock，那里看护进程也能用。"""

    def __init__(self, path):
        from platform_app.proclock import ProcessLock as _Lock

        self._inner = _Lock(path, "已有 Worker 持有进程锁，第二实例退出")

    def __enter__(self):
        return self._inner.__enter__()

    def __exit__(self, *args):
        return self._inner.__exit__(*args)
# endregion


# 调度线程领取任务，执行线程各自持有应用上下文和浏览器实例，心跳线程负责更新存活时间。
class Worker:
    # region 执行任务 · Worker 状态、心跳与协作取消
    def __init__(self, app):
        self.app = app
        self.worker_id = str(uuid.uuid4())
        # active_tasks 由心跳线程和执行线程共享，增删和读取快照时统一使用 active_lock。
        self.active_tasks = set()
        # 仅在任务收尾时串行汇总质量结论，避免把整个浏览器执行过程都锁住。
        self.quality_lock = threading.Lock()
        self.stop = threading.Event()
        self.lost = threading.Event()
        self.thread = None
        self.active_lock = threading.Lock()
        self._last_tick = 0.0
        self._last_env_tick = 0.0

    # 独立更新在线状态，让平台能区分耗时操作与执行进程失联。
    def heartbeat(self):
        engine = self.engine
        interval = self.app.config["HEARTBEAT_INTERVAL"]
        while not self.stop.is_set():
            try:
                # 心跳在自己的数据库会话内提交。执行线程正在等页面加载时，心跳仍可向平台报平安。
                with Session(engine) as session:
                    alive = session.execute(
                        update(WorkerStatus)
                        .where(WorkerStatus.id == 1, WorkerStatus.worker_id == self.worker_id)
                        .values(last_heartbeat=func.utc_timestamp())
                    ).rowcount
                    if alive == 0:
                        # 自己已经不是注册中的 Worker：这时才该整体退出
                        self.lost.set()
                    else:
                        # 在锁内只复制正在执行的任务编号，后续数据库更新放在锁外，
                        # 避免阻塞新任务加入或旧任务退出。
                        with self.active_lock:
                            task_ids = tuple(self.active_tasks)
                        if task_ids:
                            # 任务行心跳打不上（例如已被别的路径收尾）不应连累 Worker 退出，
                            # 只让当前任务在下一次 guard() 处自行判断所有权。
                            session.execute(
                                update(Task)
                                .where(
                                    Task.id.in_(task_ids),
                                    Task.status == "RUNNING",
                                    Task.worker_id == self.worker_id,
                                )
                                .values(last_heartbeat=func.utc_timestamp(6))
                            )
                    session.commit()
            except Exception:
                self.lost.set()
                self.app.logger.error("worker=%s heartbeat_database_failure", self.worker_id)
            self.stop.wait(interval)

    # 任务监控发出终止请求后，guard 在等待和操作期间检查取消标记。已发出的请求仍可能生效，后续动作必须停止。
    def guard(self, task_id):
        if (Path(self.app.config["STORAGE_ROOT"]) / "worker.stop").exists():
            raise Fault(
                "WORKER_STOP_REQUESTED",
                "本机停止脚本请求关闭 Worker，任务按中断收尾",
                task_level=True,
                interrupted=True,
            )
        if self.lost.is_set():
            raise Fault(
                "OWNERSHIP_LOST", "Worker 无法确认所有权，停止后续操作", task_level=True, interrupted=True
            )
        try:
            # owned 要确认当前进程仍然负责这条任务。任务记录还在数据库里，
            # 不代表这个线程仍有权继续执行。
            task = owned(task_id, self.worker_id)
            cancelled = task.cancel_requested_at is not None
            check_security(task)
            db.session.commit()
            if cancelled:
                raise Fault("TASK_CANCELLED", "管理员请求取消，停止后续操作", task_level=True)
        except Fault:
            raise
        except AppError as e:
            raise Fault(e.code, e.message, task_level=True, interrupted=e.code == "OWNERSHIP_LOST") from None
        except Exception:
            db.session.rollback()
            self.lost.set()
            raise Fault(
                "DATABASE_UNAVAILABLE",
                "无法持久化或确认所有权，停止业务操作",
                task_level=True,
                interrupted=True,
            ) from None

    def resolve(self, secret_id):
        return decrypt_secret(db.session.get(SecretConfig, secret_id, populate_existing=True))
    # endregion

    # region 执行任务 · 任务收尾、数据清理与用例失败处理
    # 任务收尾时处理尚未执行的结果，并再次检查取消请求，避免完成状态覆盖并发取消。
    def finalize(self, task_id, status, code=None, message=None):
        # 质量结论先算、单独提交：它失败绝不能连累任务收尾。
        # FIXED 只在正常跑完的任务里判——中断的任务没跑过的用例不算"已修复"。
        try:
            # 两条任务可以同时操作不同浏览器。质量结算会比较历史发现，用锁避免两个结算过程互相干扰。
            with self.quality_lock:
                finding_service.finalize_quality(task_id, allow_fixed=status == "COMPLETED")
                db.session.commit()
        except Exception:
            db.session.rollback()
            self.app.logger.exception("worker=%s task=%s quality_finalize_failed", self.worker_id, task_id)
        # 收尾不加行锁：owned() 的 SELECT ... FOR UPDATE 会让本事务先占住 task 行，
        # 随后 db_now() 触发 autoflush 发出的 UPDATE task 与并发读/心跳事务互等，MySQL 1213 死锁。
        # task 270 九条用例跑完却被记成 INTERRUPTED/WORKER_ERROR 就是这条路径。
        # 改成"先读、再条件更新"，由 UPDATE ... WHERE status='RUNNING' 保证只收尾一次。
        task = db.session.get(Task, task_id, populate_existing=True)
        if task is None or task.worker_id != self.worker_id or task.status != "RUNNING":
            db.session.rollback()
            log(task_id, "FINALIZE_SKIPPED", "任务所有权已失效，跳过收尾", level="WARNING")
            db.session.commit()
            return
        if status == "COMPLETED" and task.cancel_requested_at:
            status, code, message = "CANCELLED", "TASK_CANCELLED", "取消请求先于完成提交，资源已关闭"
        now = db_now()

        # values 汇总准备写回的字段。下面用 condition 限制更新对象，
        # 防止把其他线程已经结束的状态改回去。
        values = {"status": status, "error_code": code, "message": message, "finished_at": now}
        if status == "INTERRUPTED":
            values["interrupted_at"] = now
            values["interrupted_reason"] = message
        # 完成提交必须与"取消请求"原子互斥：否则取消接口已经返回 200，任务却被写成 COMPLETED。
        condition = [Task.id == task_id, Task.worker_id == self.worker_id, Task.status == "RUNNING"]
        if status == "COMPLETED":
            condition.append(Task.cancel_requested_at.is_(None))
        changed = db.session.execute(update(Task).where(*condition).values(**values))
        if changed.rowcount == 0:
            db.session.rollback()

            # 如果预期的状态更新没有命中，再读最新记录，检查是不是在收尾期间收到了取消请求。
            latest = db.session.get(Task, task_id, populate_existing=True)
            if latest is not None and latest.status == "RUNNING" and latest.cancel_requested_at:
                # 取消请求在"读—写"之间到达：按取消收尾，保证"取消接口成功 ⇒ 任务不是 COMPLETED"。
                return self.finalize(
                    task_id, "CANCELLED", "TASK_CANCELLED", "取消请求先于完成提交，资源已关闭"
                )
            log(task_id, "FINALIZE_SKIPPED", "任务已被其他事务收尾，跳过重复收尾", level="WARNING")
            db.session.commit()
            return
        for key, value in values.items():
            setattr(task, key, value)
        if status != "COMPLETED":
            close_unfinished(
                task,
                "INTERRUPTED" if status == "INTERRUPTED" else "SKIPPED" if status == "CANCELLED" else "FAIL",
                "TASK_INTERRUPTED"
                if status == "INTERRUPTED"
                else "TASK_CANCELLED"
                if status == "CANCELLED"
                else "TASK_FAILED",
                now,
            )
        log(
            task_id,
            "TASK_" + status,
            message or "任务执行完成；业务通过与否见用例结果",
            level="INFO" if status in {"COMPLETED", "CANCELLED"} else "ERROR",
        )
        db.session.commit()
        # 自动清理放在状态落库之后：用例结论已经写完了，清理无论成败都改不动它。
        self.auto_cleanup(task_id)
        # 闭环放在状态落库之后：auto_verify 只认 COMPLETED 的任务，
        # 挂在更新之前就等于永远看不见自己刚写下的状态（实测踩过）。
        try:
            if defects.auto_verify(task_id):
                db.session.commit()
        except Exception:
            db.session.rollback()
            self.app.logger.exception("worker=%s task=%s defect_verify_failed", self.worker_id, task_id)
        # 释放定时回归的槽位：下一轮要等这一行被清空后才能排队。
        try:
            if schedules.close_run(task_id, status):
                db.session.commit()
        except Exception:
            db.session.rollback()
            self.app.logger.exception("worker=%s task=%s schedule_close_failed", self.worker_id, task_id)

    # 按任务配置处理测试数据清理，和归还隔离环境时的快照恢复区分开。
    def auto_cleanup(self, task_id):
        """任务收尾时按项目声明的谓词清掉自动化数据。

        写业务用例必然往被测库写数据。原来清理只有"恢复整库快照"一条路——同一环境上
        别人的结果一起没了，于是"跑第二遍"变成要慎重决定的事。`cleanup.py` 早就实现了，
        但从来没人调用：只补"自动触发"，校验逻辑一个字不改。

        三条硬约束（design-v2 §2.3）：

        1. **默认关**。`cleanup.auto` 不写就是 false——自动删数据是平台唯一不可逆的
           自动化动作，默认开等于"装完就有一把上膛的枪"。
        2. **失败绝不让任务变红**。清不掉是平台的问题，不是被测系统的问题。并进
           `failed` 会出现"用例全绿但任务 FAILED"，排查时第一反应会怀疑被测系统。
           所以结果单列进 `task.cleanup` + 记 `CLEANUP_FAILED`，任务结论不动。
        3. **只删声明过的表和谓词**。复用 `cleanup.run` 的校验，不在这里重新发明判断。

        还有一条与"清理对不对"同等重要：**必须清任务自己写过的那个库**。库名按当前未释放
        租约解析（`env_service.binding_for_task`），和 Engine 的库步骤同一个绑定；没有租约就
        明确失败——拿项目 profile 里冻结的库名去删，等于去另一台环境删同名标识的东西。
        """
        task = db.session.get(Task, task_id, populate_existing=True)
        if task is None:
            return
        profile = db.session.scalar(
            db.select(ProjectProfile).where(ProjectProfile.project_id == task.project_id)
        )
        config = cleanup_service.config_of(profile.cleanup if profile else None)
        if not config["auto"] or not config["rules"]:
            # 没开自动、或开了但没写规则：什么都不做，也不写列——空结果和"没发生"要分得开。
            return
        raw = (profile.datasource if profile else None) or {}
        binding = None
        try:
            if not config["tables"]:
                raise cleanup_service.CleanupError(
                    "CLEANUP_NO_TABLES", "项目未声明 cleanup.tables，自动清理不执行"
                )
            binding = env_service.binding_for_task(task_id)
            env_code = (binding or {}).get("env_code")
            db_name = (binding or {}).get("db_name")
            if not binding or not env_code or not db_name:
                raise cleanup_service.CleanupError(
                    "DATASOURCE_ENV_UNMAPPED",
                    "任务没有可用的环境租约，无法确认要清理哪个业务库；拒绝按项目 profile 里的固定库名删除",
                )
            connect = datasource_service.config_of(raw)
            if not connect:
                raise cleanup_service.CleanupError(
                    "DATASOURCE_MISSING", "项目未启用只读数据源，自动清理无法执行"
                )
            # 库名以租约为准：host/port/user/凭据仍是项目数据源的，只有 database 换成本次租到的。
            connect = {**connect, "database": db_name}
            secret_name = raw.get("secret_name")
            if not secret_name:
                raise cleanup_service.CleanupError(
                    "DATASOURCE_MISSING", "数据源缺少 secret_name，密码必须走项目凭据"
                )
            secret = db.session.scalar(
                db.select(SecretConfig).where(
                    SecretConfig.project_id == task.project_id, SecretConfig.name == secret_name
                )
            )
            if secret is None:
                raise cleanup_service.CleanupError("SECRET_MISSING", f"凭据未配置：{secret_name}")
            result = cleanup_service.run(
                connect,
                decrypt_secret(secret),
                [dict(rule) for rule in config["rules"]],
                config["tables"],
                dry_run=False,
                max_rows=config["max_rows"],
            )
            deleted = sum(int(item["deleted"]) for item in result["results"])
            payload = {
                "status": "APPLIED",
                "deleted": deleted,
                "results": result["results"],
                # 清理落点写进结果：验收时用它证明「删的是目标库」，而不是靠日志里的一句话。
                "env_code": env_code,
                "db_name": db_name,
                "database_before": result.get("database_before"),
                "database_after": result.get("database_after"),
            }
            log(
                task_id,
                "CLEANUP_APPLIED",
                f"自动清理完成：{env_code}/{db_name} 删除 {deleted} 行",
                details={
                    "deleted": deleted,
                    "env_code": env_code,
                    "database": db_name,
                    "results": result["results"],
                },
            )
        except Exception as exc:  # noqa: BLE001 —— 清理失败一律不许影响任务结论
            code = getattr(exc, "code", type(exc).__name__)
            payload = {"status": "FAILED", "code": code, "message": str(exc)[:500]}
            details = {"code": code}
            if binding:
                payload["env_code"] = binding.get("env_code")
                payload["db_name"] = binding.get("db_name")
                details["env_code"] = payload["env_code"]
                details["database"] = payload["db_name"]
            db.session.rollback()
            log(
                task_id,
                "CLEANUP_FAILED",
                f"自动清理失败（任务结论不受影响）：{str(exc)[:200]}",
                level="WARNING",
                details=details,
            )
        try:
            db.session.execute(update(Task).where(Task.id == task_id).values(cleanup=payload))
            db.session.commit()
        except Exception:
            db.session.rollback()
            self.app.logger.exception("worker=%s task=%s cleanup_persist_failed", self.worker_id, task_id)

    def fail_case(self, task_id, cr_id, step_ids, code, message):
        """把单条用例收尾成 FAIL，未执行的步骤标 SKIPPED，任务继续往下跑。"""
        cr = db.session.get(CaseResult, cr_id, populate_existing=True)
        if cr is not None and cr.status not in {"PASS", "FAIL", "SKIPPED"}:
            cr.status = "FAIL"
            cr.error_code = code
            cr.message = message
            cr.finished_at = db_now()
            if cr.started_at:
                cr.duration_ms = max(0, int((cr.finished_at - cr.started_at).total_seconds() * 1000))
        for step_id in step_ids:
            row = db.session.get(StepResult, step_id, populate_existing=True)
            if row is not None and row.status in {"PENDING", "RUNNING"}:
                row.status = "SKIPPED"
                row.error_code = code
                row.message = message
                row.finished_at = db_now()
        log(
            task_id,
            "CASE_EXCEPTION",
            message,
            cr_id,
            level="ERROR",
            details={"error_code": code},
        )
        db.session.commit()
    # endregion

    # region 执行任务 · 运行用例与记录步骤结果
    # _dispatch 通过 claim 取得任务编号，_execute_claimed 在工作线程里调用 execute_task。外层循环遍历用例实例，内层循环逐步调用引擎。
    # 自动化测试任务监控与系统日志管理依赖这里提交的状态和日志。操作前记录当前步骤，操作后写入实测值。
    # 任务按执行计划逐条运行用例，每条用例在独立上下文中调用 Engine.execute 解释步骤。
    def execute_task(self, task_id):
        # 把任务加入心跳线程正在跟踪的集合。锁只保护共享记录，不需要锁住整段浏览器执行。
        with self.active_lock:
            self.active_tasks.add(task_id)

        # browser 指向当前使用的浏览器，engines 按浏览器名称保存已启动的实例，
        # 供同一任务的其他用例复用。
        browser = None
        engines = {}

        # lease_id 是环境占用记录的编号，runtime_env 指向实际网站，
        # env_binding 供数据类步骤识别配套环境。
        lease_id = None
        runtime_env = None
        env_binding = None
        try:
            self.guard(task_id)
            task = db.session.get(Task, task_id)

            # 执行任务 · 读取本次任务的运行配置
            # snap 这一层是整次任务的快照。下文 case_snapshot 对应单次用例运行，
            # step 对应一个动作。
            snap = task.snapshot
            if snap.get("version") != 1:
                raise Fault("UNSUPPORTED_SNAPSHOT_VERSION", "不支持该任务快照版本", task_level=True)
            from platform_app.validation import validate_frozen_snapshot

            try:
                # 使用提交时保存的步骤和资源，避免执行途中重新读取协作者正在编辑的用例。
                validate_frozen_snapshot(snap, task.project_id)
            except Exception as exc:
                # 只显示静态校验信息或字段位置，禁止把包含凭据的输入值写进结果。
                from pydantic import ValidationError

                reason = type(exc).__name__
                if isinstance(exc, AppError) and exc.message.startswith(("快照", "参数分支", "MVP-1 导航")):
                    reason = exc.message
                elif isinstance(exc, ValidationError):
                    issue = exc.errors(include_input=False)[0]
                    reason = f"{exc.title} {issue['loc'][:1]} {issue['type']}"
                raise Fault(
                    "INVALID_SNAPSHOT", f"执行前快照 Schema 或归属校验失败（{reason}）", task_level=True
                ) from None
            config = snap["execution"]

            # 普通任务验证业务流程。定位诊断还会额外检查指定元素，所以它有专门的目标和超时处理。
            diagnostic = snap.get("diagnostic")
            if (task.kind == "LOCATOR_CHECK") != (diagnostic is not None):
                raise Fault("INVALID_SNAPSHOT", "任务类型与快照不一致", task_level=True)
            timeout_ms = (
                min(config["task_timeout_ms"], diagnostic["timeout_ms"])
                if diagnostic
                else config["task_timeout_ms"]
            )

            # deadline 表示最晚结束的时刻。后续每一步都与它比较，
            # 不会因为开始下一条用例就重新获得全部时间。
            deadline = time.monotonic() + timeout_ms / 1000
            inspector_cfg = finding_service.inspector_config(task.project_id)
            case_rows = db.session.scalars(
                db.select(TaskCase).where(TaskCase.task_id == task_id).order_by(TaskCase.case_no)
            ).all()

            # 先取出按执行顺序排列的运行实例编号。这里记录的是 TaskCase 的主键，
            # 与资源库里的用例编号不同。
            case_ids = [row.id for row in case_rows]
            db.session.commit()

            # 申请运行环境，确认快照与租约匹配后再启动浏览器。
            # 环境级隔离：租一个已恢复快照的环境，浏览器只访问它的前端地址。
            # 尚未注册任何环境时退回快照自带地址（便于单元测试与首次部署）。
            pool_size = db.session.scalar(
                db.select(func.count())
                .select_from(Environment)
                .where(db.or_(Environment.project_id.is_(None), Environment.project_id == task.project_id))
            )

            # pinned_env 是提交时选定的环境。指定之后必须使用对应环境，
            # 不能为了快速开始就随便换一套数据。
            pinned_env = (task.matrix or {}).get("environment_code")
            policy = snap.get("restore_policy") or {}
            # 需要恢复的任务必须先确认存在受管环境，无法提供隔离条件时应提前停止。
            if policy.get("restore_after_task") and not (pool_size or pinned_env):
                # 新策略不允许退回快照自带地址：没有受管环境，就没有"恢复过的起点"，
                # 继续跑出来的结果说不清跑在哪份数据上。任何步骤都不执行。
                raise Fault(
                    "ENV_UNAVAILABLE",
                    "任务要求使用受管测试环境，但环境池没有任何已注册环境",
                    task_level=True,
                )
            if pool_size or pinned_env:
                try:
                    # 执行任务 · 申请隔离环境
                    # acquire 会准备环境并返回租约编号。若准备失败，
                    # 需要在进入浏览器循环前停止，防止访问错误地址。
                    lease_id = env_service.acquire(
                        task_id,
                        purpose="TASK",
                        snapshot=policy.get("scenario") or None,
                        # 指定环境就只认那一台：不空闲时明确 ENV_UNAVAILABLE，不改租别台，
                        # 否则"这条证据来自 env_b"只是巧合。
                        env_code=pinned_env,
                    )
                except Exception as error:  # noqa: BLE001 - 要原样带出根因，不能只报 ENV_UNAVAILABLE
                    db.session.rollback()
                    # 原来 `from None` 把底层异常吞掉了：快照不兼容、快照目录缺失、写锁等待超时
                    # 全部统一成一句「租用或恢复失败」，只能靠猜。把根因文本带进任务消息，
                    # 排障从「读日志猜」变成「看任务消息」。
                    raise Fault(
                        "ENV_UNAVAILABLE",
                        "没有可用的测试环境（租用或恢复失败"
                        f"{('：指定 ' + pinned_env) if pinned_env else ''}）：{str(error)[:300]}",
                        task_level=True,
                    ) from None
                lease = db.session.get(EnvironmentLease, lease_id)
                env_row = db.session.get(Environment, lease.environment_id)

                # 保留任务配置的约束，但运行时入口取实际租到的环境。防止网页和数据库检查落到不同环境。
                # 租到哪个环境，就把「这次到底是哪台环境、哪个库、哪个上传目录」带到引擎里。
                # 只换 base_url 的历史做法让 DB 断言一直连着快照里冻结的 ry_asset_env_a：
                # env_b/env_variant 上跑出来的"库断言通过"其实看的是 env_a 的库。
                runtime_env = {
                    **snap["environment"],
                    "base_url": env_row.frontend_url,
                    "env_code": env_row.code,
                    "db_name": env_row.db_name,
                    "backend_url": env_row.backend_url,
                    "upload_dir": env_row.upload_dir,
                    "environment_id": env_row.id,
                    "lease_id": lease_id,
                }
                env_binding = env_service.binding(env_row, lease, task.project_id)
                db.session.commit()
            restore_mode = (snap.get("restore_policy") or {}).get("mode", "task")

            # 执行任务 · 启动浏览器并复用进程
            # Playwright 的生命周期限定在当前任务线程内，浏览器按需启动。
            with sync_playwright() as p:
                # 按浏览器名称复用本任务已启动的浏览器实例。不同任务的线程不能共享同一个浏览器页面。
                def engine_for(name):
                    """一个任务内每个浏览器引擎只启动一次，跨用例复用。"""
                    if name not in engines:
                        try:
                            # 自动化执行环境管理提供默认浏览器和窗口模式。Playwright 按计划选择 Chromium 或 Firefox，并传入 headless。
                            engines[name] = getattr(p, name).launch(
                                headless=config["headless"],
                                timeout=min(config["browser_start_timeout_ms"], timeout_ms),
                            )
                        except Exception:
                            raise Fault(
                                "BROWSER_START_FAILED",
                                f"{name} 启动失败；尚无页面，无法截图",
                                task_level=True,
                            ) from None
                    return engines[name]

                # 浏览器进程可复用。每条用例单独创建上下文和 Engine，登录态与运行变量不会沿用上一条用例。
                for tc_id in case_ids:
                    self.guard(task_id)

                    # 执行任务 · 匹配用例计划与结果
                    # tc 记录本次计划跑什么，cr 记录实际跑成什么样。
                    # 步骤的状态和日志通过 cr.id 归到本次用例。
                    tc = db.session.get(TaskCase, tc_id)
                    cr = db.session.scalar(db.select(CaseResult).where(CaseResult.task_case_id == tc_id))
                    cr_id = cr.id if cr else None
                    step_ids = []
                    case_snapshot = tc.snapshot
                    # 用例开始前核对任务归属，防止已失去执行权的线程继续操作浏览器。
                    owned(task_id, self.worker_id)

                    # 如果审批依赖申请，只有前一条真正通过后才能继续。跳过依赖失败的下游步骤，
                    # 避免产生误导性的连锁错误。
                    # 同一个前置用例可能展开为多个实例。只要有一条未通过，依赖它的用例就不能继续执行。
                    deps = case_snapshot.get("depends_on") or []
                    if deps and cr.status != "SKIPPED":
                        # 执行当前用例之前先核对依赖的结果。前置业务失败时，下游不能假设数据已经创建。
                        statuses = (
                            db.session.execute(
                                db.select(CaseResult.status)
                                .join(TaskCase, TaskCase.id == CaseResult.task_case_id)
                                .where(TaskCase.task_id == task_id, TaskCase.case_id.in_(deps))
                            )
                            .scalars()
                            .all()
                        )
                        if not statuses or any(status != "PASS" for status in statuses):
                            cr.status = "SKIPPED"
                            cr.skip_reason = "CASE_DEPENDENCY_FAILED"
                            cr.message = "依赖的用例未通过，本用例不执行"
                            cr.finished_at = db_now()
                            log(
                                task_id,
                                "CASE_DEPENDENCY_BLOCKED",
                                cr.message,
                                case_result_id=cr_id,
                                details={"depends_on": deps, "statuses": list(statuses)},
                            )
                    if cr.status == "SKIPPED":
                        log(
                            task_id,
                            "CASE_SKIPPED",
                            cr.message or "本项目未声明所需能力，跳过该用例",
                            case_result_id=cr_id,
                            details={"skip_reason": cr.skip_reason},
                        )
                        db.session.commit()
                        continue
                    if restore_mode == "case" and case_snapshot.get("mutates") and lease_id is not None:
                        # 只有进入这个策略分支才在用例边界恢复。跨用例共享数据的任务要等整批结束再恢复。
                        env_service.restore_for_case(lease_id, case_snapshot.get("snapshot_code"))
                    cr.status, cr.started_at = "RUNNING", db_now()

                    # 取出本次执行需要处理的步骤结果编号。
                    # 后面会通过这些编号逐个把状态推进到运行中和最终结果。
                    step_ids = [
                        x.id
                        for x in db.session.scalars(
                            db.select(StepResult)
                            .where(StepResult.case_result_id == cr_id)
                            .order_by(StepResult.step_no)
                        ).all()
                    ]
                    log(task_id, "CASE_STARTED", "开始独立用例浏览器上下文", case_result_id=cr_id)
                    db.session.commit()

                    # 执行任务 · 初始化用例上下文
                    # context 是独立的登录空间，page 是其中打开的网页，
                    # engine 负责解释当前用例的测试步骤。
                    # 上下文与执行器的创建也放在 try 里：它们失败同样只该让本条用例 FAIL，
                    # 而不是把整批任务判成 WORKER_ERROR 中断。
                    context = None
                    page = None
                    engine = None
                    failed = False
                    # "跳过"与"失败"必须分开累计：数据准备挑不到样本记 SKIPPED，
                    # 用例结论随之为 SKIPPED 而不是 FAIL，报告才能把"环境里没这类数据"
                    # 和"这条链路真的坏了"分开。
                    skipped = False
                    try:
                        browser_name = tc.browser or DEFAULT_BROWSER #确定用哪个浏览器
                        viewport_label = tc.viewport or DEFAULT_VIEWPORT
                        width, height = parse_viewport(viewport_label) #确定浏览器窗口大小
                        browser = engine_for(browser_name)

                        # 同一浏览器进程可复用，但每条用例都创建新上下文。这样登录信息彼此隔离，
                        # 服务器上的申请记录却仍然存在。
                        context = browser.new_context(
                            viewport={"width": width, "height": height},
                            accept_downloads=False,
                        )
                        context.set_default_timeout(config["step_timeout_ms"])
                        page = context.new_page()
                        registry = build_registry(page, inspector_cfg, viewport_label, browser_name)
                        # 把当前页面、环境、截止时间和必要的回调传入步骤引擎。引擎负责动作，运行器负责持久化。
                        engine = Engine(
                            page,
                            runtime_env or snap["environment"],
                            lambda: self.guard(task_id),
                            deadline,
                            self.resolve,
                            variables=dict(case_snapshot.get("variables") or {}),
                            upload_root=Path(self.app.config["STORAGE_ROOT"]) / "uploads",
                            # 租约 → 业务库绑定：库步骤的 database 由它覆盖，
                            # 同时 ENV_CODE / ENV_DB / ENV_MARKER 三个运行变量从它注入。
                            env_binding=env_binding,
                        )

                        # 执行任务 · 按顺序处理步骤
                        # 内层循环严格按顺序取步骤。这里的 step_id 对应本次运行的结果记录。
                        for step_id in step_ids:
                            self.guard(task_id)
                            result = db.session.get(StepResult, step_id, populate_existing=True)
                            if result.status == "SKIPPED":
                                continue
                            owned(task_id, self.worker_id)

                            # 前一步已经失败时，不再点击后续按钮。逐条写入跳过原因，
                            # 报告里就能区分未执行和真的操作失败。
                            if failed:
                                result.status, result.error_code = "SKIPPED", "PREVIOUS_STEP_FAILED"
                                result.message, result.finished_at = "当前用例前序步骤失败，未执行", db_now()
                                db.session.commit()
                                continue
                            if skipped:
                                # 前序只是跳过（例如挑不到数据），后几步同样没有执行意义，
                                # 但原因不是"坏了"——错误码说清是哪一种。
                                result.status, result.error_code = "SKIPPED", "PREVIOUS_STEP_SKIPPED"
                                result.message, result.finished_at = "当前用例前序步骤跳过，未执行", db_now()
                                db.session.commit()
                                continue
                            result.status, result.started_at = "RUNNING", db_now()

                            # 执行任务 · 读取单步执行快照
                            # 从 StepResult 加载提交时冻结的测试步骤。关键字、参数和定位信息一起交给引擎，执行途中不重读编辑器。
                            step = result.snapshot
                            log(
                                task_id,
                                "STEP_STARTED",
                                f"开始步骤 {result.step_no} {result.keyword_code}",
                                cr_id,
                                step_id,
                                details={"params": step["params"], "element": step.get("element")},
                            )
                            # 先提交步骤开始状态，监控页才能在浏览器操作尚未结束时看到当前进度。
                            db.session.commit()

                            # 统一收集可归属于单步的错误，随后记录耗时、证据和执行状态。
                            fault = None
                            try:
                                # 关键字管理 · 从运行器调用关键字引擎
                                # 引擎解析关键字并调用对应执行函数。动作或断言抛出的 Fault 由当前步骤统一记录。
                                engine.execute(step, config["step_timeout_ms"])
                            except Fault as e:
                                fault = e
                                # 任务级错误要交给外层统一收尾，普通步骤失败则继续保留本步的错误证据。
                                if e.task_level:
                                    raise
                            except AppError as e: #AppError 是平台其他模块已经在用的统一应用异常
                                fault = Fault(e.code, e.message, engine.evidence)
                            except Exception as error:
                                # 兜底异常原来只写"执行器无法完成该步骤"，结果页、报告、
                                # SystemLog 三处都没有原因——排查时只能复跑一遍再猜。
                                # 异常类型与消息进结果（人一眼能看到），完整栈进日志。
                                reason = f"{type(error).__name__}: {error}"
                                log(
                                    task_id,
                                    "STEP_EXECUTOR_CRASH",
                                    f"步骤 {result.step_no} {result.keyword_code} 执行器异常：{reason}",
                                    cr_id,
                                    step_id,
                                    level="ERROR",
                                    details={"traceback": traceback.format_exc()[-4000:]},
                                )
                                fault = Fault(
                                    "EXECUTION_ERROR",
                                    f"执行器无法完成该步骤：{reason}",
                                    engine.evidence,
                                )
                            self.guard(task_id)

                            # 浏览器操作期间任务可能被取消或接管。写回步骤结果前重新确认所有权并刷新数据库记录。
                            task = owned(task_id, self.worker_id)
                            result = db.session.get(StepResult, step_id, populate_existing=True)
                            result.status = "SKIPPED" if fault and fault.skip else "FAIL" if fault else "PASS"
                            result.error_code = fault.code if fault else None
                            # 结果查看 · 写回步骤状态与耗时
                            # 查看测试结果与报告时需要还原每一步的状态、执行时间和异常信息，不能只保留用例的最终结论。
                            result.message = fault.message if fault else "步骤执行成功"
                            result.finished_at = db_now()
                            result.duration_ms = max(
                                0, int((result.finished_at - result.started_at).total_seconds() * 1000)
                            )
                            result.current_url = current_url(active_page(engine, page))

                            # 结果查看 · 保存断言和定位证据
                            # 实测内容可能包括断言读到的值和定位方式。先保存结构化证据，
                            # 再把定位层级单列，便于结果页查询。
                            result.evidence = fault.evidence or engine.evidence if fault else engine.evidence
                            locator = (result.evidence or {}).get("locator") or {}
                            result.locator_level = locator.get("level")
                            result.resolved_locator = locator.get("locator")
                            # 结果查看 · 关联步骤截图
                            # 失败截图与断言结果分开保存。全程截图模式还会采集成功步骤，取证失败不覆盖原始异常。
                            if fault or config["screenshot_policy"] == "all":
                                result.screenshot_status, result.screenshot_reason, result.artifact_id = (
                                    capture(active_page(engine, page), task, result, case_snapshot)
                                )
                            log(
                                task_id,
                                "STEP_" + result.status,
                                result.message,
                                cr_id,
                                step_id,
                                level="ERROR" if fault else "INFO",
                                details={
                                    "error_code": result.error_code,
                                    "evidence": result.evidence,
                                    "screenshot_status": result.screenshot_status,
                                },
                            )
                            db.session.commit()

                            # 把本步失败或跳过的标记合并到用例状态。后面即使有跳过记录，
                            # 也不能覆盖此前真正的失败。
                            failed = failed or (fault is not None and not fault.skip)
                            skipped = skipped or (fault is not None and fault.skip)
                            # 页面级镜头：只在步骤通过后取，失败时页面状态不可信。
                            if fault is None:
                                try:
                                    # 业务动作结束后，检查器可以对当前页面取样。
                                    # 某个布局或视觉发现不等同于 CLICK 操作失败。
                                    step_found = registry.on_step_done(
                                        {
                                            "step": step,
                                            # 与截图同一个口径：检查器看的是**执行该步的会话页**。
                                            # 传默认页会让视觉基线/布局审计/无障碍扫描全落在 about:blank 上，
                                            # 采集计数照涨、结论全是"没问题"——比没有采集更危险。
                                            "page": active_page(engine, page),
                                            "task": task,
                                            "case_result": cr,
                                            "step_result": result,
                                            "guard": lambda: self.guard(task_id),
                                        }
                                    )
                                    if step_found:
                                        finding_service.record(
                                            task_id=task.id,
                                            project_id=task.project_id,
                                            case_id=tc.case_id,
                                            case_result_id=cr_id,
                                            step_result_id=step_id,
                                            items=step_found,
                                        )
                                        db.session.commit()
                                except Exception:
                                    db.session.rollback()
                                    self.app.logger.exception(
                                        "worker=%s task=%s step=%s inspector_failed",
                                        self.worker_id,
                                        task_id,
                                        step_id,
                                    )
                        # 旁路检查：只读页面、只写 finding；它失败不影响用例结论，
                        # 所以这里先落发现、再收尾，任何异常只回滚这一段未提交的写入。
                        try:
                            # 汇总当前用例的质量发现与执行状态，两类结论分别保存。
                            # 收尾镜头的页面同样是"这一步真正在用的那张"：命名会话页关掉后
                            # 默认页是 about:blank，用它算路径会把所有用例都记到 "/"。
                            closing = active_page(engine, page)
                            settle(closing)
                            found = registry.on_case_end(
                                {"path": urlsplit(closing.url).path or "/", "url": closing.url}
                            )

                            # stats 是多个检查器的本次采集摘要，
                            # 用于解释一个用例期间记录了多少请求、截图比较和布局检查。
                            stats = registry.snapshot()
                            if found:
                                finding_service.record(
                                    task_id=task.id,
                                    project_id=task.project_id,
                                    case_id=tc.case_id,
                                    case_result_id=cr_id,
                                    items=found,
                                )
                            counts = (stats.get("runtime") or {}).get("counts") or {}
                            visual_counts = (stats.get("visual") or {}).get("counts") or {}
                            layout_counts = (stats.get("layout") or {}).get("counts") or {}
                            a11y_counts = (stats.get("a11y") or {}).get("counts") or {}
                            log(
                                task_id,
                                "CASE_RUNTIME",
                                "用例期间采集：%s 个请求 / %s 条控制台错误 / %s 条脚本异常；"
                                "取镜 %s 次（哈希一致 %s / 像素比对 %s / 超阈值 %s / 建基线 %s）；"
                                "布局审计 %s 次；无障碍扫描 %s 次"
                                % (
                                    counts.get("requests", 0),
                                    counts.get("console_error", 0),
                                    counts.get("pageerror", 0),
                                    sum(visual_counts.values()),
                                    visual_counts.get("HASH_HIT", 0),
                                    visual_counts.get("PIXEL_PASS", 0) + visual_counts.get("DIFF", 0),
                                    visual_counts.get("DIFF", 0),
                                    visual_counts.get("BASELINE_CREATED", 0),
                                    layout_counts.get("audits", 0),
                                    a11y_counts.get("scans", 0),
                                ),
                                cr_id,
                                details={"inspectors": stats, "findings": len(found)},
                            )
                        except Exception:
                            db.session.rollback()
                            self.app.logger.exception(
                                "worker=%s task=%s case_result=%s finding_failed",
                                self.worker_id,
                                task_id,
                                cr_id,
                            )
                        # 结果查看 · 汇总用例结论
                        # 查看测试结果与报告时，任务完成仅表示执行结束。每条用例的结论取决于本次运行中所有步骤的状态。
                        owned(task_id, self.worker_id)
                        cr = db.session.get(CaseResult, cr_id, populate_existing=True)
                        # 失败优先于跳过，防止失败后未执行的步骤把整条用例变成跳过。
                        cr.status = "FAIL" if failed else "SKIPPED" if skipped else "PASS"
                        cr.finished_at = db_now()
                        cr.duration_ms = max(0, int((cr.finished_at - cr.started_at).total_seconds() * 1000))
                        cr.error_code = (
                            "CASE_STEP_FAILED" if failed else "CASE_STEP_SKIPPED" if skipped else None
                        )
                        if skipped and not failed:
                            cr.skip_reason = "STEP_SKIPPED"

                            # 需要说明整条用例为何跳过时，优先查到最先出现的跳过原因，
                            # 避免只展示后续连带跳过的信息。
                            first_skip = db.session.scalar(
                                db.select(StepResult)
                                .where(StepResult.case_result_id == cr_id, StepResult.status == "SKIPPED")
                                .order_by(StepResult.step_no)
                            )
                            cr.message = (
                                f"第 {first_skip.step_no} 步跳过（{first_skip.error_code}），后续步骤未执行"
                                if first_skip
                                else "有步骤被跳过"
                            )
                        if failed:
                            # 找第一个失败步骤作为用例的失败分类依据，
                            # 详细异常仍保留在对应的步骤结果中。
                            first_bad = db.session.scalar(
                                db.select(StepResult)
                                .where(StepResult.case_result_id == cr_id, StepResult.status == "FAIL")
                                .order_by(StepResult.step_no)
                            )
                            cr.failure_category = (
                                failure_category(first_bad.error_code) if first_bad else "SCRIPT"
                            )
                        log(task_id, "CASE_" + cr.status, "用例已按实际步骤结果收尾", case_result_id=cr_id)
                        db.session.commit()
                        if diagnostic:
                            self.record_probe(task_id, engine, page, case_snapshot, failed, cr_id)
                    except Fault as fault:
                        if fault.code == "TASK_CANCELLED":
                            db.session.rollback()
                            task = owned(task_id, self.worker_id)
                            result = db.session.scalar(
                                db.select(StepResult).where(
                                    StepResult.task_id == task_id, StepResult.status == "RUNNING"
                                )
                            )
                            if result:
                                result.current_url = current_url(active_page(engine, page))
                                result.evidence = engine.evidence
                                result.screenshot_status, result.screenshot_reason, result.artifact_id = (
                                    capture(active_page(engine, page), task, result, case_snapshot)
                                )
                                db.session.commit()
                        raise
                    except Exception:
                        # 用例级兜底：单条用例的数据或执行异常只让它自己 FAIL，不拖垮整批。
                        # 没有 traceback 时这种中断根本查不出来，所以先落日志再收尾。
                        db.session.rollback()
                        self.app.logger.exception(
                            "worker=%s task=%s case_result=%s case_exception", self.worker_id, task_id, cr_id
                        )
                        if cr_id is None:
                            raise
                        self.fail_case(
                            task_id,
                            cr_id,
                            step_ids,
                            "CASE_EXECUTION_ERROR",
                            "该用例执行时发生未预期异常，已标记失败并继续后续用例",
                        )
                    finally:
                        try:
                            # engine 可能已经为本条用例额外开了会话（跨角色链路），
                            # 统一由它收尾；只关默认 context 会漏掉其余上下文。
                            if engine is not None:
                                engine.close_sessions()
                            elif context is not None:
                                context.close()
                        except Exception:
                            pass

                # 执行任务 · 关闭浏览器并设置任务终态
                # 浏览器正常关闭后再写入完成状态。异常退出时由 finally 释放租约和残留资源。
                for name, instance in list(engines.items()):
                    try:
                        instance.close()
                    except Exception:
                        pass
                    engines.pop(name, None)
            # COMPLETED 表示调度流程走完，里面仍可能有失败用例，业务结论需另行汇总。
            self.finalize(task_id, "COMPLETED")
        # 正常完成与主动取消、执行中断走不同收尾路径。外层 finally 仍会尝试释放环境。
        except Fault as e:
            db.session.rollback()
            try:
                self.finalize(
                    task_id,
                    "INTERRUPTED"
                    if e.interrupted
                    else "CANCELLED"
                    if e.code == "TASK_CANCELLED"
                    else "FAILED",
                    e.code,
                    e.message,
                )
            except Exception:
                db.session.rollback()
                self.app.logger.error("worker=%s task=%s finalization_unavailable", self.worker_id, task_id)
        except Exception:
            db.session.rollback()
            self.app.logger.exception("worker=%s task=%s task_level_exception", self.worker_id, task_id)
            try:
                self.finalize(task_id, "INTERRUPTED", "WORKER_ERROR", "Worker 执行异常中断；未自动重跑")
            except Exception:
                db.session.rollback()
        finally:
            with self.active_lock:
                # 从心跳跟踪集合移除任务。这里只停止报告执行心跳，
                # 真正释放环境要看下面的 release。
                self.active_tasks.discard(task_id)
            # 执行任务 · 归还环境与记录恢复结果
            # 先记录任务终态，再归还环境。恢复结果写入租约，报告可区分测试失败与环境恢复失败。
            if lease_id is not None:
                try:
                    env_service.release(lease_id)
                except Exception:
                    db.session.rollback()
                    self.app.logger.error("worker=%s task=%s env_release_failed", self.worker_id, task_id)
            if browser and not engines:
                try:
                    browser.close()
                except Exception:
                    pass
            for name, instance in list(engines.items()):
                try:
                    instance.close()
                except Exception:
                    pass
                engines.pop(name, None)
    # endregion

    # region 界面元素 · 定位诊断、定时调度与环境维护
    # 定位诊断只报告匹配情况，不应把诊断观察当成正式业务断言。
    def record_probe(self, task_id, engine, page, case_snapshot, preparation_failed, case_result_id):
        self.guard(task_id)
        started = None
        diagnostic = db.session.get(Task, task_id).snapshot["diagnostic"]
        if preparation_failed:
            probe = unexecuted_probe("PREPARATION_FAILED", "准备流程失败，未观察目标；请查看准备步骤")
            failed_step = db.session.scalar(
                db.select(StepResult)
                .where(StepResult.case_result_id == case_result_id, StepResult.status == "FAIL")
                .order_by(StepResult.step_no)
            )
            if failed_step:
                for key in ["screenshot_status", "screenshot_reason", "artifact_id", "current_url"]:
                    probe[key] = getattr(failed_step, key)
        else:
            if time.monotonic() >= engine.task_deadline:
                raise Fault("TASK_TIMEOUT", "诊断总预算已耗尽，未开始目标观察", task_level=True)
            started = db_now()
            db.session.commit()
            target = db.session.get(Task, task_id).snapshot["diagnostic"]["target"]
            db.session.commit()
            expected_path = (
                urlsplit(urljoin(engine.env["base_url"], diagnostic["page"]["path"])).path
                if diagnostic["preparation_case_id"] is None
                else None
            )
            probe = engine.probe(target, expected_path)
            self.guard(task_id)
        task = owned(task_id, self.worker_id)
        finished = db_now()
        if not preparation_failed:
            probe.update(
                {
                    "started_at": started.isoformat() + "Z" if probe["executed"] else None,
                    "finished_at": finished.isoformat() + "Z" if probe["executed"] else None,
                    "duration_ms": max(0, int((finished - started).total_seconds() * 1000))
                    if probe["executed"]
                    else None,
                    "current_url": current_url(active_page(engine, page)),
                    "screenshot_status": "NOT_REQUIRED",
                    "screenshot_reason": None,
                    "artifact_id": None,
                }
            )
            if not probe["success"] or task.snapshot["execution"]["screenshot_policy"] == "all":
                probe["screenshot_status"], probe["screenshot_reason"], probe["artifact_id"] = capture(
                    active_page(engine, page), task, None, case_snapshot
                )
        task.probe_result = probe
        log(
            task_id,
            "PROBE_PASS" if probe["success"] else "PROBE_FAIL",
            probe["message"],
            case_result_id=case_result_id,
            level="INFO" if probe["success"] else "ERROR",
            details=probe,
        )
        db.session.commit()

    def tick_schedules(self):
        """空闲时看一眼定时回归。节流到每秒一次，避免空转打库。"""
        now = time.monotonic()
        if now - self._last_tick < 1.0:
            return
        self._last_tick = now
        try:
            fired = schedules.tick()
            for run in fired:
                log(
                    run.task_id,
                    "REGRESSION_FIRED",
                    "定时回归已排队",
                    details={"schedule_id": run.schedule_id, "trigger": run.trigger},
                )
        except Exception:
            db.session.rollback()
            self.app.logger.exception("worker=%s schedule_tick_failed", self.worker_id)

    def tick_environment(self):
        """空闲时自愈：把 BROKEN 且无租约的环境拉回 FREE。30 秒最多看一次。

        环境坏掉之后没有任何自动路径会碰它（sweep 只看未释放租约、acquire 只挑 FREE），
        所以修复只能挂在这条"手上没活"的路径上。冷却在 env_service 里，同一个环境
        5 分钟只自动试一次，失败留 RunLog 记录。
        """
        now = time.monotonic()
        if now - self._last_env_tick < 30.0:
            return
        self._last_env_tick = now
        try:
            result = env_service.auto_repair(limit=1)
            for item in result["repaired"]:
                log(None, "ENV_AUTO_REPAIRED", f"环境 {item['code']} 已自动恢复", details=item)
            for item in result["failed"]:
                log(
                    None,
                    "ENV_AUTO_REPAIR_FAILED",
                    f"环境 {item['environment']} 自动恢复失败：{item['message']}",
                    level="ERROR",
                    details=item,
                )
        except Exception:
            db.session.rollback()
            self.app.logger.exception("worker=%s environment_tick_failed", self.worker_id)
    # endregion

    # region 执行任务 · Worker 调度循环与并发控制
    def _execute_claimed(self, task_id):
        # 每个线程拥有独立 Flask 会话及 Playwright 实例，禁止共享 page/context。
        with self.app.app_context():
            try:
                self.execute_task(task_id)
            except (Exception, SystemExit):
                db.session.rollback()
                self.app.logger.exception("worker=%s task=%s execution aborted", self.worker_id, task_id)
                self.finalize(task_id, "INTERRUPTED", "WORKER_ERROR", "执行线程异常终止")

    # 执行任务 · 分派已领取的任务
    # 提交测试任务后，调度线程通过 claim 领取排队记录。执行线程收尾前，reserved 仍保留该任务的环境。
    def _dispatch(self, once):
        # pending 按任务编号跟踪执行线程，reserved 记录对应环境。线程完成收尾后同时删除两项。
        pending = {}
        reserved = {}
        with ThreadPoolExecutor(max_workers=2, thread_name_prefix="ui-task") as executor:
            while not self.stop.is_set() and not self.lost.is_set():
                if (Path(self.app.config["STORAGE_ROOT"]) / "worker.stop").exists():
                    break

                # 遍历副本，允许就地移除已结束的任务。
                for task_id, future in list(pending.items()):
                    if future.done():
                        # done 只说明线程结束。调用 result 才能让没有被线程内部捕获的异常在这里显现，然后再删除两处登记。
                        future.result()
                        del pending[task_id], reserved[task_id]
                if len(pending) < 2:
                    try:
                        # 保留仍在收尾的任务所占环境，避免上一条已经写入完成状态但环境尚未归还。
                        task_id = claim(self.worker_id, reserved)
                        if task_id:
                            matrix = db.session.scalar(db.select(Task.matrix).where(Task.id == task_id))
                            reserved[task_id] = (matrix or {}).get("environment_code")

                            # submit 把任务交给线程池后立即返回。外层循环不必等它跑完，
                            # 可以寻找另一条符合并发条件的任务。
                            pending[task_id] = executor.submit(self._execute_claimed, task_id)
                            continue

                        # 当前没有可领取的任务，也没有线程在运行时，
                        # 常驻模式顺便处理定时计划和环境巡检。
                        if not pending:
                            if once:
                                break
                            self.tick_schedules()
                            self.tick_environment()
                    finally:
                        db.session.remove()
                self.stop.wait(0.5)

    # 进程锁保证只有一个调度进程。内部是否并行由调度器决定，不能用进程数量推断并发数。
    def run(self, once=False):
        lock_path = Path(self.app.config["STORAGE_ROOT"]) / "worker.lock"
        with ProcessLock(lock_path), self.app.app_context():
            self.engine = db.engine
            db.session.merge(
                WorkerStatus(id=1, worker_id=self.worker_id, pid=os.getpid(), last_heartbeat=db_now())
            )
            log(
                None,
                "WORKER_STARTED",
                "独立 Worker 启动",
                details={"worker_id": self.worker_id, "pid": os.getpid()},
            )
            db.session.commit()
            recover_stale()
            self.thread = threading.Thread(target=self.heartbeat, name="worker-heartbeat", daemon=True)
            self.thread.start()
            print("Worker started; independent heartbeat; environment-aware queue", flush=True)
            try:
                self._dispatch(once)
            finally:
                self.stop.set()
                self.thread.join(timeout=5)
                try:
                    db.session.execute(
                        db.delete(WorkerStatus).where(
                            WorkerStatus.id == 1, WorkerStatus.worker_id == self.worker_id
                        )
                    )
                    log(
                        None,
                        "WORKER_STOPPED",
                        "Worker已关闭执行资源并停止",
                        details={"worker_id": self.worker_id},
                    )
                    db.session.commit()
                except Exception:
                    db.session.rollback()
    # endregion
