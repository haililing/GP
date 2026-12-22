"""六维 UI 质量发现去重、三态归并与质量门禁判定模块（findings.py）。

职责概述：
1. 稳定指纹计算（digest_text / fingerprint）：剔除 UUID、时间戳与动态数值等易变片段，按 `dimension|rule_id|target_key` 生成唯一 SHA-256 指纹。
2. 三态写入与回归结算（record / finalize_quality）：将检查器产出的视觉、布局、无障碍、性能、运行时问题与项目 30 天历史基线对比，划分新增（NEW）、存量（EXISTING）与已修复（FIXED，仅对本次实际执行过的用例结算），并按新增严重级别独立计算任务质量结论（task.quality_status），不篡改用例功能通过率。
"""

import hashlib
import re
from datetime import timedelta

from sqlalchemy import func

from .models import CaseResult, Finding, ProjectProfile, Task, TaskCase, db

DIMENSIONS = ("FUNCTIONAL", "VISUAL", "LAYOUT", "A11Y", "PERF", "RUNTIME")
SEVERITIES = ("BLOCKER", "MAJOR", "MINOR", "INFO")

# 存量判定的时间窗：超过这个窗口没再出现的问题不再被当成"存量"，也不再被追认为 FIXED。
BASELINE_WINDOW_DAYS = 30

DEFAULT_GATE = {"blocker_fail": 0, "major_fail": 0, "minor_warn": 10}

DEFAULT_INSPECTOR_CFG = {
    "runtime": {
        "enabled": True,
        "severity": {
            "console_error": "MINOR",
            "pageerror": "MAJOR",
            "http_5xx": "MAJOR",
            "request_failed": "MINOR",
        },
        "ignore": [],
        "max_items": 20,
    },
}

# 会随机变化、但不构成"不同问题"的片段：UUID、十六进制、时间、普通数字。
VOLATILE = (
    (re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.I), "<uuid>"),
    (re.compile(r"\b0x[0-9a-f]+\b", re.I), "<hex>"),
    (re.compile(r"\b[0-9a-f]{16,}\b", re.I), "<hex>"),
    (re.compile(r"\b\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:\.\d+)?\b"), "<time>"),
    (re.compile(r"\b\d+(?:\.\d+)?\b"), "<n>"),
)


def db_now():
    """与其它模块一致：取数据库时间，避免应用时钟与库时钟漂移。"""
    return db.session.scalar(db.select(func.utc_timestamp(6)))


def digest_text(text, size=8):
    """把一段会变的文本压成稳定的短摘要：先抹掉易变片段，再取 sha1 前缀。"""
    value = (text or "").strip()
    for pattern, token in VOLATILE:
        value = pattern.sub(token, value)
    value = " ".join(value.split())[:400]
    return hashlib.sha1(value.encode("utf-8")).hexdigest()[:size]


# 用维度、规则和目标表示同一问题，便于跨任务比较。
def fingerprint(dimension, rule_id, target_key):
    raw = f"{dimension}|{rule_id}|{target_key}".encode("utf-8")
    return hashlib.sha256(raw).hexdigest()[:32]


def _window_start(now):
    return now - timedelta(days=BASELINE_WINDOW_DAYS)


def _latest_by_fingerprint(query):
    """同一指纹按时间取最新一行。

    这是三态正确性的关键：一条旧行不会因为后来被标记 FIXED 就失效，
    所以"这个指纹现在的状态"必须看它最近一次记录，而不是看任意一行。
    """
    latest = {}
    for row in db.session.scalars(query.order_by(Finding.created_at.desc(), Finding.id.desc())):
        latest.setdefault(row.fingerprint, row)
    return latest


# --------------------------------------------------------------------------- 写入


def record(task_id, project_id, case_id, case_result_id, items, now=None, step_result_id=None):
    """写入一批原始发现，返回落库条数。

    - 同一批内同指纹合并（occurrences 累加）；
    - 同一任务内同指纹累加，不重复插入；
    - NEW / EXISTING 在写入时按项目历史判定。
    """
    items = [item for item in (items or []) if item.get("dimension") in DIMENSIONS]
    if not items:
        return 0
    now = now or db_now()

    merged = {}
    for item in items:
        rule_id = str(item.get("rule_id") or "")[:96]
        target_key = str(item.get("target_key") or "")[:190]
        if not rule_id or not target_key:
            continue
        code = fingerprint(item["dimension"], rule_id, target_key)
        bucket = merged.get(code)
        if bucket:
            bucket["occurrences"] += int(item.get("occurrences") or 1)
            continue
        merged[code] = {
            "dimension": item["dimension"],
            "rule_id": rule_id,
            "severity": item.get("severity") if item.get("severity") in SEVERITIES else "INFO",
            "target_key": target_key,
            "title": str(item.get("title") or rule_id)[:200],
            "detail": item.get("detail") or {},
            "occurrences": int(item.get("occurrences") or 1),
        }
    if not merged:
        return 0

    codes = list(merged)
    existing = {
        row.fingerprint: row
        for row in db.session.scalars(
            db.select(Finding).where(Finding.task_id == task_id, Finding.fingerprint.in_(codes))
        )
    }
    baseline = {
        code: row
        for code, row in _latest_by_fingerprint(
            db.select(Finding).where(
                Finding.project_id == project_id,
                Finding.fingerprint.in_(codes),
                Finding.task_id != task_id,
                Finding.created_at >= _window_start(now),
            )
        ).items()
        if row.status != "FIXED"
    }

    written = 0
    for code, item in merged.items():
        if code in existing:
            row = existing[code]
            row.occurrences += item["occurrences"]
            row.last_seen_at = now
            written += 1
            continue
        seen = baseline.get(code)
        db.session.add(
            Finding(
                created_at=now,
                project_id=project_id,
                task_id=task_id,
                case_id=case_id,
                case_result_id=case_result_id,
                step_result_id=step_result_id,
                dimension=item["dimension"],
                rule_id=item["rule_id"],
                severity=item["severity"],
                target_key=item["target_key"],
                fingerprint=code,
                status="EXISTING" if seen else "NEW",
                title=item["title"],
                detail=item["detail"],
                occurrences=item["occurrences"],
                first_seen_at=seen.first_seen_at if seen else now,
                last_seen_at=now,
            )
        )
        written += 1
    db.session.flush()
    return written


# --------------------------------------------------------------------------- 配置


def _profile(project_id):
    return db.session.scalar(db.select(ProjectProfile).where(ProjectProfile.project_id == project_id))


def gate_for(project_id):
    profile = _profile(project_id)
    configured = (profile.quality_gate or {}) if profile else {}
    return {**DEFAULT_GATE, **{k: int(v) for k, v in configured.items() if k in DEFAULT_GATE}}


def inspector_config(project_id):
    profile = _profile(project_id)
    configured = (profile.inspector_cfg or {}) if profile else {}
    result = {}
    for code, defaults in DEFAULT_INSPECTOR_CFG.items():
        override = configured.get(code) or {}
        merged = {**defaults, **{k: v for k, v in override.items() if k in defaults}}
        if "enabled" in override:
            merged["enabled"] = bool(override["enabled"])
        result[code] = merged
    return result


# --------------------------------------------------------------------------- 收尾


def ran_case_ids(task_id):
    return {
        row
        for row in db.session.scalars(
            db.select(TaskCase.case_id)
            .join(CaseResult, CaseResult.task_case_id == TaskCase.id)
            .where(
                TaskCase.task_id == task_id,
                TaskCase.case_id.isnot(None),
                CaseResult.status.in_(["PASS", "FAIL"]),
            )
        )
    }


# 上次出现的问题本次没有出现时，还要确认对应检查确实执行，避免把未覆盖误判成修复。
def _fixed_rows(project_id, task_id, now):
    """历史存在、本次没有、且该指纹所属用例本次真的跑过——才允许判 FIXED。"""
    current = set(
        db.session.scalars(db.select(Finding.fingerprint).where(Finding.task_id == task_id))
    )
    cases = ran_case_ids(task_id)
    if not cases:
        return []
    # 取项目在窗口内的全部记录后按指纹收敛到"最新一行"：只有最新状态仍不是 FIXED 的，
    # 才能被判为"这次修好了"。否则同一条问题会在之后每次运行里反复生成 FIXED。
    latest = _latest_by_fingerprint(
        db.select(Finding).where(
            Finding.project_id == project_id,
            Finding.task_id != task_id,
            Finding.created_at >= _window_start(now),
        )
    )
    return [
        row
        for code, row in latest.items()
        if row.status != "FIXED"
        and code not in current
        and row.case_id in cases
    ]


def _aggregate(rows):
    new_by_severity = {severity: 0 for severity in SEVERITIES}
    by_dimension = {}
    by_rule = {}
    for row in rows:
        bucket = by_dimension.setdefault(
            row.dimension, {"total": 0, "NEW": 0, "EXISTING": 0, "FIXED": 0, "by_severity": {}}
        )
        bucket["total"] += 1
        bucket[row.status] = bucket.get(row.status, 0) + 1
        bucket["by_severity"][row.severity] = bucket["by_severity"].get(row.severity, 0) + 1
        if row.status == "NEW":
            new_by_severity[row.severity] = new_by_severity.get(row.severity, 0) + 1
            key = f"{row.dimension}/{row.rule_id}"
            by_rule[key] = by_rule.get(key, 0) + 1
    counts = {
        "total": len(rows),
        "new": sum(1 for r in rows if r.status == "NEW"),
        "existing": sum(1 for r in rows if r.status == "EXISTING"),
        "fixed": sum(1 for r in rows if r.status == "FIXED"),
        "new_by_severity": new_by_severity,
    }
    return counts, by_dimension, new_by_severity, by_rule


def task_counts(task_id):
    """一次运行的发现计数（不含门禁判定），报告与看板共用。"""
    rows = db.session.scalars(db.select(Finding).where(Finding.task_id == task_id)).all()
    counts, by_dimension, _new, _rule = _aggregate(rows)
    return {**counts, "by_dimension": by_dimension}


# 先区分新增和存量，再按阈值判定。因此有历史问题的任务仍可能获得质量通过。
def build_summary(rows, gate):
    """把一次运行的发现汇总成结论。理由写成句子，报告里直接可读。"""
    counts, by_dimension, new_by_severity, by_rule = _aggregate(rows)

    reasons = []
    status = "PASS"
    if new_by_severity["BLOCKER"] > gate["blocker_fail"]:
        status = "FAIL"
        reasons.append(f"新增 {new_by_severity['BLOCKER']} 个 BLOCKER，门禁允许 {gate['blocker_fail']}")
    elif new_by_severity["MAJOR"] > gate["major_fail"]:
        status = "FAIL"
        reasons.append(f"新增 {new_by_severity['MAJOR']} 个 MAJOR，门禁允许 {gate['major_fail']}")
    elif new_by_severity["MINOR"] > gate["minor_warn"]:
        status = "WARN"
        reasons.append(f"新增 {new_by_severity['MINOR']} 个 MINOR，超过提醒阈值 {gate['minor_warn']}")
    elif counts["total"]:
        reasons.append("没有新增问题" if counts["new"] == 0 else "新增问题均在门禁阈值内")
    else:
        reasons.append("本次运行没有产生任何质量发现")

    return {
        "status": status,
        "gate": gate,
        "counts": counts,
        "by_dimension": by_dimension,
        "new_by_rule": dict(sorted(by_rule.items(), key=lambda item: item[1], reverse=True)[:10]),
        "reasons": reasons,
    }


def finalize_quality(task_id, allow_fixed=True):
    """任务收尾时算出质量结论，写回 task.quality_status / quality_summary。"""
    task = db.session.get(Task, task_id, populate_existing=True)
    if task is None:
        return None
    now = db_now()
    if allow_fixed:
        for source in _fixed_rows(task.project_id, task_id, now):
            db.session.add(
                Finding(
                    created_at=now,
                    project_id=task.project_id,
                    task_id=task_id,
                    case_id=source.case_id,
                    case_result_id=None,
                    step_result_id=None,
                    dimension=source.dimension,
                    rule_id=source.rule_id,
                    severity=source.severity,
                    target_key=source.target_key,
                    fingerprint=source.fingerprint,
                    status="FIXED",
                    title=source.title,
                    detail={"fixed_from_task": source.task_id},
                    occurrences=0,
                    first_seen_at=source.first_seen_at,
                    last_seen_at=now,
                )
            )
        db.session.flush()
    rows = db.session.scalars(db.select(Finding).where(Finding.task_id == task_id)).all()
    summary = build_summary(rows, gate_for(task.project_id))
    task.quality_status = summary["status"]
    task.quality_summary = summary
    db.session.flush()
    return summary
