#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""前端依赖审计的分类报告（只报告，不改版本）。

为什么单独一个脚本：`npm audit` 只会说"有 N 个漏洞"，而这句话没告诉人**该做什么**。
它会因为一个新 CVE 突然变红（日期漂移），红完之后要么有人去钉 `overrides`，要么门禁被
习惯性忽略 —— 两种都不好。这里把结果拆成"直接依赖 / 传递依赖 / 能不能自动修"，
写进 `.local/audit/npm-audit-<日期>.json`，于是"哪天开始红的、红了多久、修过几次"可查。

用法：
    .venv\\Scripts\\python.exe -B scripts\\audit\\npm_audit.py
    ... --json-only        # 不打印，只落盘（月度任务用）
"""
from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
FRONTEND = ROOT / "frontend"
OUT_DIR = ROOT / ".local" / "audit"
NPM_CLI_REL = Path("node_modules") / "npm" / "bin" / "npm-cli.js"
SEVERITIES = ("critical", "high", "moderate", "low", "info")


def node_binary() -> str:
    """与 scripts/Toolchain.ps1 同一套优先序：缓存运行时优先，其次 PATH。"""
    cached = Path.home() / ".cache" / "codex-runtimes" / "codex-primary-runtime" / "dependencies" / "node" / "bin" / "node.exe"
    if cached.exists():
        return str(cached)
    found = shutil.which("node")
    if not found:
        raise SystemExit("找不到 node：先跑一次 pwsh -File scripts/Verify.ps1 让 Toolchain 就位")
    return found


def npm_cli(node: str) -> str:
    npm_cmd = shutil.which("npm.cmd") or shutil.which("npm")
    if not npm_cmd:
        raise SystemExit("找不到 npm")
    cli = Path(npm_cmd).parent / NPM_CLI_REL
    if not cli.exists():
        raise SystemExit(f"找不到 {cli}")
    return str(cli)


def run_audit(node: str, cli: str) -> dict:
    result = subprocess.run(
        [node, cli, "audit", "--json"],
        cwd=str(FRONTEND),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    # npm audit 有漏洞时退出码非 0，但 JSON 仍然完整 —— 不能按 returncode 判断成败
    payload = (result.stdout or "").strip()
    if not payload:
        raise SystemExit(f"npm audit 没有输出：{(result.stderr or '')[:400]}")
    try:
        return json.loads(payload)
    except json.JSONDecodeError as error:
        raise SystemExit(f"npm audit 输出不是 JSON：{error}；头部={payload[:200]}")


def classify(report: dict) -> dict:
    vulns = report.get("vulnerabilities") or {}
    meta = (report.get("metadata") or {}).get("vulnerabilities") or {}
    rows = []
    for name, info in sorted(vulns.items()):
        fix = info.get("fixAvailable")
        rows.append(
            {
                "package": name,
                "severity": info.get("severity"),
                "direct": bool(info.get("isDirect")),
                "range": info.get("range"),
                "via": [v if isinstance(v, str) else v.get("title") for v in (info.get("via") or [])][:5],
                "fix": bool(fix),
                "fix_kind": ("auto" if fix is True else "override" if isinstance(fix, dict) else "none"),
                "fix_to": (fix.get("version") if isinstance(fix, dict) else None),
            }
        )
    counts = {sev: int(meta.get(sev, 0) or 0) for sev in SEVERITIES}
    total = sum(counts.values())
    blocking = [row for row in rows if row["severity"] in ("critical", "high")]
    return {
        "total": total,
        "counts": counts,
        "dependencies": (report.get("metadata") or {}).get("dependencies") or {},
        "blocking": blocking,
        "rows": rows,
    }


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="npm audit 分类报告")
    parser.add_argument("--json-only", action="store_true", help="只落盘，不打印摘要")
    args = parser.parse_args(argv)

    node = node_binary()
    data = classify(run_audit(node, npm_cli(node)))

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    path = OUT_DIR / f"npm-audit-{stamp}.json"
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")

    if not args.json_only:
        counts = " ".join(f"{sev}={data['counts'][sev]}" for sev in SEVERITIES if data["counts"][sev])
        print(f"npm audit：{data['total']} 项{('（' + counts + '）') if counts else ''}")
        if not data["rows"]:
            print("  干净。基线已记入 " + str(path.relative_to(ROOT)))
        for row in data["rows"]:
            print(
                f"  {row['severity']:<9} {row['package']:<28} direct={str(row['direct']):<5} "
                f"fix={row['fix_kind']:<8} {('-> ' + row['fix_to']) if row['fix_to'] else ''}"
            )
            if row["via"]:
                print(f"      via {row['via']}")
        if data["blocking"]:
            print("\n高/严重项怎么处理：")
            print("  auto     -> npm audit fix（在 frontend/ 下跑）")
            print("  override -> 在 frontend/package.json 的 overrides 里把该传递依赖钉到修复版")
            print("  none     -> 没有修复版：要么换掉直接依赖，要么在报告里写明接受理由")
    return 0


if __name__ == "__main__":
    sys.exit(main())
