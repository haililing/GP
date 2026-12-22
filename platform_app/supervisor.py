"""Worker 独立看护进程模块（supervisor.py）。

职责概述：
作为独立于 Web API 与 Worker 的守护进程周期性轮询 WorkerStatus 心跳与操作系统 PID 存活状态：
区分正常在线（ALIVE）、刚启动预热（STARTING）、进程存活但耗时阻塞（HUNG，仅记告警绝不强杀执行中任务）与进程已退出（DEAD，达到连续阈值并满足冷却窗口后自动拉起新 Worker）。
"""

import subprocess
import sys
import time
from pathlib import Path

from . import audit
from .models import WorkerStatus, db, now
from .proclock import ProcessLock

DEFAULT_INTERVAL = 15.0
DEFAULT_STRIKES = 2
DEFAULT_COOLDOWN = 60.0


def _pid_alive(pid):
    """进程还在不在。Windows 上不能用 os.kill(pid, 0)——那会 TerminateProcess，直接把人杀了。"""
    if not pid:
        return False
    if sys.platform == "win32":
        import ctypes
        from ctypes import wintypes

        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        STILL_ACTIVE = 259
        kernel32 = ctypes.windll.kernel32
        handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
        if not handle:
            return False
        try:
            code = wintypes.DWORD()
            if not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
                return False
            return code.value == STILL_ACTIVE
        finally:
            kernel32.CloseHandle(handle)
    try:
        import os

        os.kill(int(pid), 0)
    except (OSError, ValueError):
        return False
    return True


class Supervisor:
    def __init__(
        self,
        app,
        interval=DEFAULT_INTERVAL,
        strikes=DEFAULT_STRIKES,
        cooldown_s=DEFAULT_COOLDOWN,
        spawn=None,
        pid_alive=None,
    ):
        self.app = app
        self.interval = interval
        self.strikes = strikes
        self.cooldown_s = cooldown_s
        self.spawn = spawn or self.default_spawn
        self.pid_alive = pid_alive or _pid_alive
        heartbeat = app.config.get("HEARTBEAT_INTERVAL", 10)
        self.stale_after = max(3 * heartbeat, 30)
        self.hung_after = max(6 * heartbeat, 90)

        self.misses = 0
        self.outage_since = None
        self.last_restart_at = None
        self.restarts = 0
        self.hung_logged = False
        self.last_action = "INIT"

    # ---------- 事实 ----------

    # 区分进程是否存在与心跳是否及时，两者反映的问题不同。
    def status(self):
        row = db.session.scalar(db.select(WorkerStatus).where(WorkerStatus.id == 1))
        if row is None:
            return {"present": False, "age_s": None, "pid": None, "worker_id": None}
        age = (now() - row.last_heartbeat).total_seconds()
        return {"present": True, "age_s": age, "pid": row.pid, "worker_id": row.worker_id}

    def default_spawn(self):
        root = Path(__file__).resolve().parents[1]
        storage = Path(self.app.config["STORAGE_ROOT"])
        logs = storage / "logs"
        logs.mkdir(parents=True, exist_ok=True)
        out = (logs / "worker.log").open("ab")
        err = (logs / "worker.err.log").open("ab")
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        try:
            process = subprocess.Popen(  # noqa: S603 - 固定命令行，不接受外部输入
                [sys.executable, "-B", "-u", "-m", "platform_app.worker"],
                cwd=str(root),
                stdout=out,
                stderr=err,
                creationflags=flags,
            )
        finally:
            # 子进程已拿到自己的句柄副本；父进程留着只会攒句柄
            out.close()
            err.close()
        return process

    # ---------- 判断 ----------

    # 一次轮询只做本轮判断。连续异常和重启频率需要跨轮次记录，避免无限快速拉起。
    def tick(self):
        state = self.status()
        if state["present"] and state["age_s"] is not None and state["age_s"] <= self.stale_after:
            result = {"action": "ALIVE", "age_s": round(state["age_s"], 1)}
            if self.outage_since is not None:
                downtime = max(0.0, (now() - self.outage_since).total_seconds())
                audit.record(
                    "WORKER_RECOVERED",
                    "Worker 心跳恢复",
                    source="SUPERVISOR",
                    details={
                        "downtime_s": round(downtime, 1),
                        "restarts": self.restarts,
                        "worker_id": state["worker_id"],
                    },
                )
                db.session.commit()
                result["downtime_s"] = round(downtime, 1)
            self._reset_episode()
            return result

        self.misses += 1
        if self.outage_since is None:
            self.outage_since = now()

        if state["present"] and self.pid_alive(state["pid"]):
            age = state["age_s"] or 0
            if age > self.hung_after:
                if not self.hung_logged:
                    audit.record(
                        "WORKER_HUNG",
                        "Worker 进程还在但心跳停了，可能是任务卡住；看护不杀它，等人工决定",
                        source="SUPERVISOR",
                        level="ERROR",
                        details={
                            "pid": state["pid"],
                            "age_s": round(age, 1),
                            "worker_id": state["worker_id"],
                        },
                    )
                    db.session.commit()
                    self.hung_logged = True
                return {"action": "HUNG", "age_s": round(age, 1), "pid": state["pid"]}
            return {"action": "STARTING", "age_s": round(age, 1)}

        if self.misses < self.strikes:
            return {"action": "MISS", "misses": self.misses}

        if self.last_restart_at is not None and (now() - self.last_restart_at).total_seconds() < self.cooldown_s:
            return {
                "action": "COOLDOWN",
                "wait_s": round(self.cooldown_s - (now() - self.last_restart_at).total_seconds(), 1),
            }

        audit.record(
            "WORKER_LOST",
            "Worker 心跳与进程都不在了，看护接手",
            source="SUPERVISOR",
            level="ERROR",
            details={
                "misses": self.misses,
                "age_s": None if state["age_s"] is None else round(state["age_s"], 1),
                "pid": state["pid"],
                "worker_id": state["worker_id"],
            },
        )
        process = self.spawn()
        self.last_restart_at = now()
        self.restarts += 1
        audit.record(
            "WORKER_RESTARTED",
            "看护已拉起新的 Worker",
            source="SUPERVISOR",
            details={"restarts": self.restarts, "pid": getattr(process, "pid", None)},
        )
        db.session.commit()
        self.misses = 0
        return {"action": "RESTART", "restarts": self.restarts, "pid": getattr(process, "pid", None)}

    def _reset_episode(self):
        self.misses = 0
        self.outage_since = None
        self.hung_logged = False

    # ---------- 循环 ----------

    # 这里负责周期性看护，领取测试任务的循环在 worker/runtime.py。
    def run_forever(self):
        lock_path = Path(self.app.config["STORAGE_ROOT"]) / "supervisor.lock"
        with ProcessLock(lock_path, "已有看护进程在跑，第二实例退出"), self.app.app_context():
            audit.record(
                "SUPERVISOR_STARTED",
                "Worker 看护启动",
                source="SUPERVISOR",
                details={"interval_s": self.interval, "strikes": self.strikes},
            )
            db.session.commit()
            print(
                f"Supervisor started: interval={self.interval}s strikes={self.strikes} "
                f"stale_after={self.stale_after}s",
                flush=True,
            )
            try:
                while True:
                    try:
                        result = self.tick()
                        db.session.commit()
                        if result["action"] not in {"ALIVE", "STARTING"}:
                            print(f"supervisor: {result}", flush=True)
                    except Exception as error:  # noqa: BLE001 - 看护不能因为一次判断失败就退出
                        db.session.rollback()
                        print(f"supervisor tick failed: {error}", flush=True)
                    time.sleep(self.interval)
            except KeyboardInterrupt:
                print("supervisor stopped", flush=True)


def main():
    from .factory import create_app

    Supervisor(create_app()).run_forever()


if __name__ == "__main__":
    main()
