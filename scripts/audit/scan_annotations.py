# -*- coding: utf-8 -*-
"""注解尺子：跑 A 区的"接口注解"体检。

回答的问题是"接口该带的注解带了吗"：117 个写接口的 `@RepeatSubmit`（豁免要带理由）。
（B 区那半已随 SUT-B 退役删除，2026-12-06；对应的 `scan_b_authz.py` 不再存在。）

用法：
  .venv\\Scripts\\python.exe -B scripts\\audit\\scan_annotations.py
  .venv\\Scripts\\python.exe -B scripts\\audit\\scan_annotations.py --quiet   # 只打印结论
"""
from __future__ import annotations

import argparse
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PY = str(ROOT / ".venv" / "Scripts" / "python.exe")
OUT = ROOT / ".local" / "audit" / "annotations.md"


def run(script: str, args: list[str]) -> tuple[int, str]:
    result = subprocess.run([PY, "-B", script, *args], cwd=str(ROOT), capture_output=True,
                            text=True, encoding="utf-8", errors="replace")
    return result.returncode, (result.stdout or "") + (result.stderr or "")


def a_summary(output: str) -> dict:
    match = re.search(r"写接口共 (\d+) 个：已带 @RepeatSubmit (\d+) 个，缺 (\d+) 个，豁免 (\d+) 个", output)
    if not match:
        return {"ok": False, "detail": "未能解析 A 区结论"}
    total, annotated, missing, exempt = (int(x) for x in match.groups())
    return {"ok": missing == 0, "total": total, "annotated": annotated,
            "missing": missing, "exempt": exempt}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--quiet", action="store_true")
    args = parser.parse_args()

    print("=== A 区：写接口 @RepeatSubmit ===")
    a_code, a_out = run("scripts/audit/scan_a_repeat.py", [])
    a = a_summary(a_out)
    if not args.quiet:
        for line in a_out.strip().splitlines():
            print("   ", line)
    else:
        print("   ", a)

    ok = bool(a.get("ok")) and a_code == 0
    lines = [
        "# 注解尺子 · A 区报告", "",
        f"- A 区写接口：{a.get('annotated', '?')}/{a.get('total', '?')} 带 `@RepeatSubmit`，"
        f"缺 {a.get('missing', '?')}，豁免 {a.get('exempt', '?')}",
        "", f"结论：{'通过' if ok else '不通过'}",
        "", "## A 区原始输出", "```", a_out.strip(), "```",
    ]
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text("\n".join(lines), encoding="utf-8")

    print(f"\n结论：{'通过' if ok else '不通过'}；报告 -> {OUT}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
