import os
import threading
import time
import uuid
from pathlib import Path
from urllib.parse import urljoin, urlsplit

from playwright.sync_api import sync_playwright
from sqlalchemy import func, update
from sqlalchemy.orm import Session

from platform_app.errors import AppError
from platform_app.models import CaseResult, SecretConfig, StepResult, Task, TaskCase, WorkerStatus, db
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


class ProcessLock:
    def __init__(self, path):
        self.path, self.handle = Path(path), None

    def __enter__(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.handle = self.path.open("a+b")
        self.handle.seek(0)
        if self.path.stat().st_size == 0:
            self.handle.write(b"0")
            self.handle.flush()
        self.handle.seek(0)
        try:
            if os.name == "nt":
                import msvcrt

                msvcrt.locking(self.handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(self.handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            self.handle.close()
            raise RuntimeError("已有 Worker 持有进程锁，第二实例退出") from None
        return self

    def __exit__(self, *args):
        if self.handle:
            self.handle.close()


class Worker:
    def __init__(self, app):
        self.app = app
        self.worker_id = str(uuid.uuid4())
        self.current_task_id = None
        self.stop = threading.Event()
        self.lost = threading.Event()
        self.thread = None
        self.active_lock = threading.Lock()

    def heartbeat(self):
        engine = self.engine
        interval = self.app.config["HEARTBEAT_INTERVAL"]
        while not self.stop.is_set():
            try:
                with Session(engine) as session:
                    session.execute(
                        update(WorkerStatus)
                        .where(WorkerStatus.id == 1, WorkerStatus.worker_id == self.worker_id)
                        .values(last_heartbeat=func.utc_timestamp())
                    )
                    with self.active_lock:
                        task_id = self.current_task_id
                        if task_id is not None:
                            count = session.execute(
                                update(Task)
                                .where(
                                    Task.id == task_id,
                                    Task.status == "RUNNING",
                                    Task.worker_id == self.worker_id,
                                )
                                .values(last_heartbeat=func.utc_timestamp(6))
                            ).rowcount
                            if count == 0:
                                self.lost.set()
                        session.commit()
            except Exception:
                self.lost.set()
                self.app.logger.error("worker=%s heartbeat_database_failure", self.worker_id)
            self.stop.wait(interval)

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

    def finalize(self, task_id, status, code=None, message=None):
        with self.active_lock:
            self.current_task_id = None
        task = owned(task_id, self.worker_id)
        if status == "COMPLETED" and task.cancel_requested_at:
            status, code, message = "CANCELLED", "TASK_CANCELLED", "取消请求先于完成提交，资源已关闭"
        task.status, task.error_code, task.message = status, code, message
        task.finished_at = db_now()
        if status == "INTERRUPTED":
            task.interrupted_at, task.interrupted_reason = task.finished_at, message
        if status != "COMPLETED":
            close_unfinished(
                task,
                "INTERRUPTED" if status == "INTERRUPTED" else "SKIPPED" if status == "CANCELLED" else "FAIL",
                "TASK_INTERRUPTED"
                if status == "INTERRUPTED"
                else "TASK_CANCELLED"
                if status == "CANCELLED"
                else "TASK_FAILED",
            )
        log(
            task_id,
            "TASK_" + status,
            message or "任务执行完成；业务通过与否见用例结果",
            level="INFO" if status in {"COMPLETED", "CANCELLED"} else "ERROR",
        )
        db.session.commit()

    def execute_task(self, task_id):
        self.current_task_id = task_id
        browser = None
        try:
            self.guard(task_id)
            task = db.session.get(Task, task_id)
            snap = task.snapshot
            if snap.get("version") != 1:
                raise Fault("UNSUPPORTED_SNAPSHOT_VERSION", "不支持该任务快照版本", task_level=True)
            from platform_app.validation import validate_frozen_snapshot

            try:
                validate_frozen_snapshot(snap, task.project_id)
            except Exception:
                raise Fault("INVALID_SNAPSHOT", "执行前快照 Schema 或归属校验失败", task_level=True) from None
            config = snap["execution"]
            diagnostic = snap.get("diagnostic")
            if (task.kind == "LOCATOR_CHECK") != (diagnostic is not None):
                raise Fault("INVALID_SNAPSHOT", "任务类型与快照不一致", task_level=True)
            timeout_ms = (
                min(config["task_timeout_ms"], diagnostic["timeout_ms"])
                if diagnostic
                else config["task_timeout_ms"]
            )
            deadline = time.monotonic() + timeout_ms / 1000
            case_rows = db.session.scalars(
                db.select(TaskCase).where(TaskCase.task_id == task_id).order_by(TaskCase.case_no)
            ).all()
            case_ids = [row.id for row in case_rows]
            db.session.commit()
            with sync_playwright() as p:
                try:
                    browser = p.chromium.launch(
                        headless=config["headless"],
                        timeout=min(config["browser_start_timeout_ms"], timeout_ms),
                    )
                except Exception:
                    raise Fault(
                        "BROWSER_START_FAILED", "Chromium 启动失败；尚无页面，无法截图", task_level=True
                    ) from None
                for tc_id in case_ids:
                    self.guard(task_id)
                    tc = db.session.get(TaskCase, tc_id)
                    cr = db.session.scalar(db.select(CaseResult).where(CaseResult.task_case_id == tc_id))
                    cr_id = cr.id
                    case_snapshot = tc.snapshot
                    owned(task_id, self.worker_id)
                    cr.status, cr.started_at = "RUNNING", db_now()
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
                    context = browser.new_context(
                        viewport={"width": 1440, "height": 900}, accept_downloads=False
                    )
                    context.set_default_timeout(config["step_timeout_ms"])
                    page = context.new_page()
                    engine = Engine(
                        page, snap["environment"], lambda: self.guard(task_id), deadline, self.resolve
                    )
                    failed = False
                    try:
                        for step_id in step_ids:
                            self.guard(task_id)
                            result = db.session.get(StepResult, step_id, populate_existing=True)
                            if result.status == "SKIPPED":
                                continue
                            owned(task_id, self.worker_id)
                            if failed:
                                result.status, result.error_code = "SKIPPED", "PREVIOUS_STEP_FAILED"
                                result.message, result.finished_at = "当前用例前序步骤失败，未执行", db_now()
                                db.session.commit()
                                continue
                            result.status, result.started_at = "RUNNING", db_now()
                            step = result.snapshot
                            log(
                                task_id,
                                "STEP_STARTED",
                                f"开始步骤 {result.step_no} {result.keyword_code}",
                                cr_id,
                                step_id,
                                details={"params": step["params"], "element": step.get("element")},
                            )
                            db.session.commit()
                            fault = None
                            try:
                                engine.execute(step, config["step_timeout_ms"])
                            except Fault as e:
                                fault = e
                                if e.task_level:
                                    raise
                            except AppError as e:
                                fault = Fault(e.code, e.message, engine.evidence)
                            except Exception:
                                fault = Fault("EXECUTION_ERROR", "执行器无法完成该步骤", engine.evidence)
                            self.guard(task_id)
                            task = owned(task_id, self.worker_id)
                            result = db.session.get(StepResult, step_id, populate_existing=True)
                            result.status = "FAIL" if fault else "PASS"
                            result.error_code = fault.code if fault else None
                            result.message = fault.message if fault else "步骤执行成功"
                            result.finished_at = db_now()
                            result.duration_ms = max(
                                0, int((result.finished_at - result.started_at).total_seconds() * 1000)
                            )
                            result.current_url = current_url(page)
                            result.evidence = fault.evidence or engine.evidence if fault else engine.evidence
                            if fault or config["screenshot_policy"] == "all":
                                result.screenshot_status, result.screenshot_reason, result.artifact_id = (
                                    capture(page, task, result, case_snapshot)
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
                            failed = failed or fault is not None
                        owned(task_id, self.worker_id)
                        cr = db.session.get(CaseResult, cr_id, populate_existing=True)
                        cr.status, cr.finished_at = "FAIL" if failed else "PASS", db_now()
                        cr.duration_ms = max(0, int((cr.finished_at - cr.started_at).total_seconds() * 1000))
                        cr.error_code = "CASE_STEP_FAILED" if failed else None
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
                                result.current_url = current_url(page)
                                result.evidence = engine.evidence
                                result.screenshot_status, result.screenshot_reason, result.artifact_id = (
                                    capture(page, task, result, case_snapshot)
                                )
                                db.session.commit()
                        raise
                    finally:
                        try:
                            context.close()
                        except Exception:
                            pass
                browser.close()
                browser = None
            self.finalize(task_id, "COMPLETED")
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
            try:
                self.finalize(task_id, "INTERRUPTED", "WORKER_ERROR", "Worker 执行异常中断；未自动重跑")
            except Exception:
                db.session.rollback()
        finally:
            self.current_task_id = None
            if browser:
                try:
                    browser.close()
                except Exception:
                    pass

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
                    "current_url": current_url(page),
                    "screenshot_status": "NOT_REQUIRED",
                    "screenshot_reason": None,
                    "artifact_id": None,
                }
            )
            if not probe["success"] or task.snapshot["execution"]["screenshot_policy"] == "all":
                probe["screenshot_status"], probe["screenshot_reason"], probe["artifact_id"] = capture(
                    page, task, None, case_snapshot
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
                "独立串行Worker启动",
                details={"worker_id": self.worker_id, "pid": os.getpid()},
            )
            db.session.commit()
            recover_stale()
            self.thread = threading.Thread(target=self.heartbeat, name="worker-heartbeat", daemon=True)
            self.thread.start()
            print("Worker started; independent heartbeat; serial MySQL queue", flush=True)
            try:
                while not self.stop.is_set() and not self.lost.is_set():
                    if (Path(self.app.config["STORAGE_ROOT"]) / "worker.stop").exists():
                        break
                    task_id = claim(self.worker_id)
                    if task_id:
                        self.execute_task(task_id)
                    elif once:
                        break
                    else:
                        self.stop.wait(0.5)
                    db.session.remove()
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
