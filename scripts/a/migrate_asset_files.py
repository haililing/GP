"""migrate_asset_files.py — 把 A 业务文件从 ${profile}/{asset,inventory,safety} 搬进受控存储根 ${profile}/secure。

P11 的存储契约（后端 `com.ruoyi.asset.security.AssetFileStorage` 与此脚本必须一致）：

```text
物理根： ${ruoyi.profile}/secure            （本机默认 D:\\RuoYi-Vue\\uploads_a\\secure）
DB 值： 仍然只存相对键 asset/<deviceId>/<uuid>.<ext>
        safety/<issueId>/...、inventory/<taskId>/...
解析：  root.resolve(key).normalize() 且必须 startsWith(root)；越界/../ 一律拒绝
```

为什么要搬：`ResourcesConfig` 把 `/profile/**` 映射成静态目录、`SecurityConfig` 曾经对
`/profile/**` permitAll，所以只要文件还在 `{profile}/asset/...`，拿到相对键就能匿名直出。
搬进 `secure/` 后 `/profile/{asset,inventory,safety,secure}/**` 被最前置 Filter + denyAll 关掉，
读取只能走业务接口（先对象+分类鉴权，再读盘）。

行为：
* **默认 dry-run**：只统计与计划，不动任何文件；`--apply` 才真正移动。
* 目标已存在 → 记为冲突并**跳过**（绝不覆盖，两边的 sha256 都写进证据）。
* 不跟随符号链接；只处理上述三个命名空间目录。
* 证据 JSON 落到 `.local/aredesign/evidence/`；不连接数据库、不读凭据、不打印任何口令。

用法：
    .venv\\Scripts\\python.exe scripts/a/migrate_asset_files.py                # dry-run
    .venv\\Scripts\\python.exe scripts/a/migrate_asset_files.py --apply        # 真移动
    .venv\\Scripts\\python.exe scripts/a/migrate_asset_files.py --profile D:\\RuoYi-Vue\\uploads_a --apply
    .venv\\Scripts\\python.exe scripts/a/migrate_asset_files.py --keep-empty-dirs --apply
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import pathlib
import shutil
import sys
from datetime import datetime, timezone

_here = pathlib.Path(__file__).resolve()
PF = _here.parents[2] if _here.parent.name == "a" else _here.parents[3]

DEFAULT_PROFILE = pathlib.Path(os.environ.get("A_REDESIGN_PROFILE", r"D:\RuoYi-Vue\uploads_a"))
EVIDENCE_DIR = PF / ".local" / "aredesign" / "evidence"
SECURE_DIR = "secure"
NAMESPACES = ("asset", "inventory", "safety")


def sha256_of(path: pathlib.Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 256), b""):
            digest.update(chunk)
    return digest.hexdigest()


def iter_files(root: pathlib.Path) -> list[pathlib.Path]:
    """命名空间下的普通文件（不跟随符号链接），按相对路径排序保证证据稳定。"""
    if not root.is_dir():
        return []
    out: list[pathlib.Path] = []
    for path in root.rglob("*"):
        try:
            if path.is_symlink():
                continue
            if path.is_file():
                out.append(path)
        except OSError:
            continue
    return sorted(out, key=lambda p: p.as_posix())


def move_file(source: pathlib.Path, target: pathlib.Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        source.rename(target)
    except OSError:
        # 跨卷/占用时退回到 copy+symlink 语义之外的普通移动；目标已确认不存在
        shutil.move(str(source), str(target))


def prune_empty_dirs(root: pathlib.Path) -> list[str]:
    """删掉搬迁后剩下的空目录（自底向上，root 本身保留）。"""
    removed: list[str] = []
    if not root.is_dir():
        return removed
    for path in sorted(root.rglob("*"), key=lambda p: len(p.parts), reverse=True):
        if not path.is_dir() or path.is_symlink():
            continue
        try:
            next(path.iterdir())
        except StopIteration:
            try:
                path.rmdir()
                removed.append(str(path))
            except OSError:
                pass
        except OSError:
            continue
    return removed


def migrate(profile: pathlib.Path, apply: bool, prune: bool) -> dict:
    secure_root = profile / SECURE_DIR
    report: dict = {
        "generatedAt": datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds"),
        "mode": "apply" if apply else "dry-run",
        "profile": str(profile),
        "secureRoot": str(secure_root),
        "namespaces": {},
        "summary": {},
    }
    totals = {"files": 0, "planned": 0, "moved": 0, "conflicts": 0, "errors": 0, "bytes": 0}

    for namespace in NAMESPACES:
        source_root = profile / namespace
        entry: dict = {
            "sourceRoot": str(source_root),
            "exists": source_root.is_dir(),
            "files": 0,
            "planned": [],
            "moved": [],
            "conflicts": [],
            "errors": [],
            "prunedDirs": [],
        }
        files = iter_files(source_root)
        entry["files"] = len(files)
        totals["files"] += len(files)

        for source in files:
            rel = source.relative_to(profile).as_posix()
            target = secure_root / rel
            size = source.stat().st_size
            totals["bytes"] += size
            if target.exists():
                # 目标已有文件：不覆盖，报告两侧指纹供人工核对
                entry["conflicts"].append(
                    {
                        "key": rel,
                        "sourceSize": size,
                        "sourceSha256": sha256_of(source),
                        "targetSize": target.stat().st_size,
                        "targetSha256": sha256_of(target),
                    }
                )
                totals["conflicts"] += 1
                continue
            if not apply:
                entry["planned"].append({"key": rel, "size": size, "sha256": sha256_of(source)})
                totals["planned"] += 1
                continue
            try:
                digest = sha256_of(source)
                move_file(source, target)
                entry["moved"].append({"key": rel, "size": size, "sha256": digest})
                totals["moved"] += 1
            except OSError as exc:
                entry["errors"].append({"key": rel, "error": f"{type(exc).__name__}: {exc}"})
                totals["errors"] += 1

        if apply and prune:
            entry["prunedDirs"] = prune_empty_dirs(source_root)
        report["namespaces"][namespace] = entry

    report["summary"] = totals
    report["verdict"] = (
        "OK" if totals["errors"] == 0 and totals["conflicts"] == 0
        else ("CONFLICTS" if totals["errors"] == 0 else "ERRORS")
    )
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description="把 A 业务文件搬进 ${profile}/secure（默认 dry-run）")
    parser.add_argument("--profile", default=str(DEFAULT_PROFILE), help="ruoyi.profile 目录，默认 uploads_a")
    parser.add_argument("--apply", action="store_true", help="真正移动文件（不加只做计划）")
    parser.add_argument("--keep-empty-dirs", action="store_true", help="保留搬迁后留下的空目录（默认清理）")
    parser.add_argument("--evidence-dir", default=str(EVIDENCE_DIR), help="证据 JSON 目录")
    args = parser.parse_args()

    profile = pathlib.Path(args.profile).expanduser().resolve()
    if not profile.is_dir():
        print(f"profile 目录不存在：{profile}")
        return 2

    report = migrate(profile, apply=args.apply, prune=not args.keep_empty_dirs)
    evidence_dir = pathlib.Path(args.evidence_dir)
    evidence_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d%H%M%S")
    evidence_path = evidence_dir / f"p11-file-migration-{report['mode']}-{stamp}.json"
    evidence_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    summary = report["summary"]
    print(
        f"[{report['mode']}] profile={report['profile']} files={summary['files']} "
        f"planned={summary['planned']} moved={summary['moved']} "
        f"conflicts={summary['conflicts']} errors={summary['errors']} verdict={report['verdict']}"
    )
    for namespace, entry in report["namespaces"].items():
        if entry["conflicts"]:
            print(f"  冲突 {namespace}: {len(entry['conflicts'])} 个（目标已存在，已跳过）")
        for err in entry["errors"]:
            print(f"  失败 {namespace} {err['key']}: {err['error']}")
    print(f"证据：{evidence_path}")
    if not args.apply and summary["planned"]:
        print("这是 dry-run：确认无误后加 --apply 再执行一次。")
    return 0 if summary["errors"] == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
