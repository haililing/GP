"""步骤编排单步试运行服务（probe.py）。

职责概述：
在步骤编辑器中提供即时调试能力：不进入任务队列、不占用环境池租约、不写入正式任务报告，
直接在 API 进程内启动临时无头浏览器，从第 1 步串行执行至目标步骤（step_no），实时返回每步耗时、定位证据与当前页面截图。
"""

import base64
import time

from .errors import AppError
from .models import EnvironmentConfig, TestCase, db
from .validation import validate_steps
from .worker.engine import Engine, Fault
from .worker.verification import browser_page

MAX_STEPS = 50
MAX_SECONDS = 90
DEFAULT_TIMEOUT_MS = 8000


def _environment(project_id):
    """按"正式运行会怎么解析"来解析，而不是只看项目配置。

    正式运行时 base_url 来自租到的环境行（环境池），配置里的 base_url 只是兜底；
    只读配置会让 probe 打到一个早就没人监听的端口上（实测：配置写 18080，
    实际环境在 18090）。这里优先用环境池里 FREE 的那一个，并且**不租**——
    所以如果池里都在忙，返回里会带 `busy`，提醒这次试运行可能和正式运行抢数据。
    """
    from .models import Environment
    from .validation import origin

    config = db.session.scalar(
        db.select(EnvironmentConfig).where(EnvironmentConfig.project_id == project_id)
    )
    if config is None:
        raise AppError("VALIDATION_ERROR", "项目还没有配置默认环境", 409)

    origins = set(config.allowed_origins or [config.base_url])
    rows = db.session.scalars(
        db.select(Environment).where(Environment.project_id == project_id).order_by(Environment.id)
    ).all()
    for row in rows:
        if row.status == "BROKEN":
            continue
        origins.add(origin(row.frontend_url))
        origins.add(origin(row.backend_url))

    free = [row for row in rows if row.status == "FREE"]
    chosen = (free or [row for row in rows if row.status != "BROKEN"] or [None])[0]
    if chosen is None:
        return {
            "base_url": config.base_url,
            "allowed_origins": sorted(origins),
            "source": "config",
            "busy": False,
        }
    return {
        "base_url": chosen.frontend_url,
        "allowed_origins": sorted(origins),
        "source": f"pool:{chosen.code}",
        "busy": chosen.status != "FREE",
    }


def _secret_resolver(secret_id):
    from .models import SecretConfig
    from .security import decrypt_secret

    return decrypt_secret(db.session.get(SecretConfig, secret_id))


# 单步试运行主入口：校验并冻结当前用例步骤，启动临时浏览器调用 Engine 逐步执行至 step_no，遇错即停并截取末帧画面。
def run(case_id, step_no=None, timeout_ms=None):
    """执行指定用例的前 step_no 步（为空则执行全部步骤），返回调试证据与 Base64 截图。"""
    from .management import raw_steps

    case = db.session.get(TestCase, case_id)
    if case is None:
        raise AppError("NOT_FOUND", "用例不存在", 404)
    items = raw_steps(case.id)
    if not items:
        raise AppError("VALIDATION_ERROR", "用例还没有步骤", 409)
    if len(items) > MAX_STEPS:
        raise AppError("VALIDATION_ERROR", f"试运行最多 {MAX_STEPS} 步", 400)
    snapshots = validate_steps(items, case.project_id)
    limit = int(step_no or len(snapshots))
    if not 1 <= limit <= len(snapshots):
        raise AppError("VALIDATION_ERROR", "步骤序号超出范围", 400)

    env = _environment(case.project_id)
    per_step_timeout = int(timeout_ms or DEFAULT_TIMEOUT_MS)
    started = time.monotonic()
    deadline = started + MAX_SECONDS
    results = []
    failure = None
    screenshot = None

    with browser_page() as page:
        engine = Engine(
            page,
            env,
            lambda: None,
            deadline,
            _secret_resolver,
            upload_root=None,
        )
        for snapshot in snapshots[:limit]:
            step_started = time.monotonic()
            if step_started > deadline:
                failure = {"step_no": snapshot["step_no"], "code": "PROBE_TIMEOUT", "message": "试运行超时"}
                results.append(
                    {
                        "step_no": snapshot["step_no"],
                        "keyword_code": snapshot["keyword_code"],
                        "status": "SKIPPED",
                        "message": "试运行超时",
                        "duration_ms": 0,
                    }
                )
                break
            entry = {
                "step_no": snapshot["step_no"],
                "keyword_code": snapshot["keyword_code"],
                "status": "PASS",
                "message": None,
                "evidence": None,
                "duration_ms": 0,
            }
            try:
                evidence = engine.execute(snapshot, per_step_timeout)
                entry["evidence"] = _trim(evidence)
            except Fault as fault:
                entry["status"] = "FAIL"
                entry["message"] = fault.message
                entry["code"] = fault.code
                entry["evidence"] = _trim(fault.evidence or {})
                failure = {
                    "step_no": snapshot["step_no"],
                    "code": fault.code,
                    "message": fault.message,
                }
            entry["duration_ms"] = int((time.monotonic() - step_started) * 1000)
            results.append(entry)
            if failure:
                break
        try:
            screenshot = base64.b64encode(page.screenshot(type="png", full_page=False)).decode()
        except Exception:
            screenshot = None

    return {
        "case_id": case.id,
        "case_name": case.name,
        "ran_steps": len(results),
        "total_steps": len(snapshots),
        "duration_ms": int((time.monotonic() - started) * 1000),
        "failure": failure,
        "steps": results,
        "screenshot": screenshot,
        "environment": {
            "base_url": env["base_url"],
            "source": env.get("source"),
            "busy": env.get("busy", False),
            "in_snapshot": False,
        },
        "note": "试运行跑在当前数据状态上，不占环境池、不进任务记录；结论以正式运行为准。",
    }


# 限制返回给页面的诊断内容，避免把完整运行数据塞进弹窗。
def _trim(evidence):
    """证据只留对写用例有用的部分，避免把整个请求体塞进响应。"""
    if not isinstance(evidence, dict):
        return None
    keep = {}
    for key in ("locator", "assertion", "state", "network", "frame", "upload", "extract"):
        if key in evidence:
            keep[key] = evidence[key]
    return keep or None
