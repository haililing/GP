"""历史执行截图产物保留与磁盘回收策略模块（retention.py）。

职责概述：
按保留天数（keep_days）与磁盘容量上限（keep_gb）双重阈值清理已终结任务的历史 PNG 截图文件及 Artifact 索引记录，完整保留 StepResult / CaseResult / Finding 测试结论数据。
"""

import argparse
import json
from datetime import timedelta

from . import audit
from .models import Artifact, Task, db, now
from .worker.adapters import EvidenceStorage

TERMINAL = {"COMPLETED", "FAILED", "INTERRUPTED", "CANCELLED"}
DEFAULT_KEEP_DAYS = 30
DEFAULT_KEEP_GB = 2.0


# 计划阶段用于确认范围，看到候选文件不代表它们已经被删除。
def plan(keep_days=DEFAULT_KEEP_DAYS, keep_gb=DEFAULT_KEEP_GB, project_id=None):
    """列出该删的 Artifact。不碰磁盘、不写库。

    `project_id` 可选：给"只清一个项目"用。不传就是全平台。
    """
    cutoff = now() - timedelta(days=keep_days)
    query = (
        db.select(Artifact, Task.status)
        .join(Task, Task.id == Artifact.task_id)
        .order_by(Artifact.created_at.desc(), Artifact.id.desc())
    )
    if project_id is not None:
        query = query.where(Artifact.project_id == project_id)
    rows = db.session.execute(query).all()

    doomed, in_window = [], []

    def record(artifact, reason):
        doomed.append(
            {
                "id": artifact.id,
                "task_id": artifact.task_id,
                "project_id": artifact.project_id,
                "relative_path": artifact.relative_path,
                "size_bytes": artifact.size_bytes,
                "created_at": artifact.created_at.isoformat(),
                "reason": reason,
            }
        )

    for artifact, status in rows:
        if status not in TERMINAL:
            continue  # 跑着的任务：它可能还要往这个目录里追加
        if artifact.created_at < cutoff:
            record(artifact, "AGE")
        else:
            in_window.append(artifact)

    budget = int(float(keep_gb) * 1024**3)
    kept_bytes = sum(item.size_bytes for item in in_window)
    for artifact in reversed(in_window):  # 旧 → 新
        if kept_bytes <= budget:
            break
        record(artifact, "QUOTA")
        kept_bytes -= artifact.size_bytes

    return doomed


# 执行阶段才会影响实际存储，阅读时先核对路径边界和保留条件。
def apply(keep_days=DEFAULT_KEEP_DAYS, keep_gb=DEFAULT_KEEP_GB, root=None, dry_run=False, project_id=None):
    """执行清理。默认 dry-run：真要删必须显式说。"""
    storage = EvidenceStorage(root or _root())
    rows = plan(keep_days=keep_days, keep_gb=keep_gb, project_id=project_id)
    summary = {
        "candidates": len(rows),
        "deleted": 0,
        "freed_bytes": 0,
        "missing_files": 0,
        "skipped_invalid_path": 0,
        "dry_run": dry_run,
        "keep_days": keep_days,
        "keep_gb": keep_gb,
        "project_id": project_id,
    }
    if dry_run:
        summary["freed_bytes"] = sum(item["size_bytes"] for item in rows)
        return summary

    for item in rows:
        try:
            path = storage.resolve(item["relative_path"])
        except ValueError:
            summary["skipped_invalid_path"] += 1
            continue  # 越界路径绝不删，行也留着——那是数据结构出了问题，要人看
        if path.exists():
            try:
                path.unlink()
            except OSError:
                summary["missing_files"] += 1
                continue
            summary["deleted"] += 1
            summary["freed_bytes"] += item["size_bytes"]
        else:
            summary["missing_files"] += 1
        db.session.delete(db.session.get(Artifact, item["id"]))

    if rows:
        audit.record(
            "EVIDENCE_PRUNED",
            "按保留策略清理截图",
            source="RETENTION",
            details=summary,
        )
        db.session.commit()
    return summary


def _root():
    from flask import current_app

    return current_app.config["STORAGE_ROOT"]


def main(argv=None):
    from .factory import create_app

    parser = argparse.ArgumentParser(description="证据保留：删截图，留结论")
    parser.add_argument("--keep-days", type=int, default=DEFAULT_KEEP_DAYS)
    parser.add_argument("--keep-gb", type=float, default=DEFAULT_KEEP_GB)
    parser.add_argument("--apply", action="store_true", help="真的删；默认只报告")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)

    app = create_app()
    with app.app_context():
        if args.json:
            rows = plan(args.keep_days, args.keep_gb)
            print(json.dumps(rows, ensure_ascii=False, indent=2))
            return 0
        summary = apply(args.keep_days, args.keep_gb, dry_run=not args.apply)
        shown = summary["candidates"] if summary["dry_run"] else summary["deleted"]
        verb = "可删" if summary["dry_run"] else "已删"
        print(
            f"候选 {summary['candidates']} 张，{verb} {shown} 张，"
            f"释放 {summary['freed_bytes'] / 1024 / 1024:.1f} MB，"
            f"磁盘缺失 {summary['missing_files']}，路径非法 {summary['skipped_invalid_path']}"
        )
        if summary["dry_run"]:
            print("这是预演；加 --apply 才会真的删。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
