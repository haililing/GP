# -*- coding: utf-8 -*-
"""建立/刷新验收套件（通过平台 API，不重启服务）。

为什么要有套件：项目里存在"设计上就该红"的用例（124 故意失败的前置）和它的依赖（125 必然 SKIP），
用 `--all` 跑永远不是全绿，每次都得人工解释分母。验收基线应该是一个明确列出来的集合。

套件：
  accept_034     项目 17  全部启用用例
  accept_variant 项目 18  启用用例，排除 124/125（演示依赖机制的那对）
  demo_dependency 项目 18 只放 124 + 125，用来演示"前置失败 → 后者 SKIP"

（项目 19 的 accept_share 套件随 SUT-B 退役移除，2026-12-06。）

用法： .venv\\Scripts\\python.exe -B scripts/cases/setup_accept_suites.py
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from mvp2_client import Client  # noqa: E402

DEMO_CASES = {124, 125}

SUITES = [
    ("accept_034", 17, "项目 17 验收基线", None),
    ("accept_variant", 18, "项目 18 验收基线（排除依赖演示对 124/125）", DEMO_CASES),
]

DEMO_SUITE = ("demo_dependency", 18, "依赖机制演示：124 故意失败、125 应被 SKIP", DEMO_CASES)


def enabled_cases(api: Client, project_id: int) -> list[int]:
    rows, page = [], 1
    while True:
        data = api.call("GET", f"/test-cases?project_id={project_id}&page={page}&page_size=100")
        rows.extend(data["items"])
        if len(rows) >= data["total"]:
            break
        page += 1
    return sorted(row["id"] for row in rows
                  if row.get("enabled", True) and row.get("project_id") == project_id)


def upsert_suite(api: Client, code: str, project_id: int, name: str, description: str,
                 case_ids: list[int]) -> int:
    data = api.call("GET", f"/projects/{project_id}/suites?page=1&page_size=100")
    existing = next((row for row in data["items"] if row["code"] == code), None)
    if existing:
        suite_id = existing["id"]
        print(f"~ 套件 {code} 已存在 -> {suite_id}")
    else:
        created = api.call("POST", f"/projects/{project_id}/suites",
                           {"code": code, "name": name, "description": description, "enabled": True})
        suite_id = created["id"]
        print(f"+ 套件 {code} -> {suite_id}")
    api.call("PUT", f"/suites/{suite_id}/cases", {"case_ids": case_ids})
    print(f"  用例 {len(case_ids)} 条：{case_ids}")
    return suite_id


def main() -> int:
    api = Client("admin")
    for code, project_id, description, exclude in SUITES:
        cases = enabled_cases(api, project_id)
        if exclude:
            cases = [c for c in cases if c not in exclude]
        upsert_suite(api, code, project_id, f"验收基线 · 项目 {project_id}", description, cases)

    code, project_id, description, only = DEMO_SUITE
    upsert_suite(api, code, project_id, "依赖机制演示", description,
                 [c for c in enabled_cases(api, project_id) if c in only])
    print("\n套件就绪。跑法：")
    print("  .venv\\Scripts\\python.exe -B scripts\\run_cases.py --suite accept_034")
    return 0


if __name__ == "__main__":
    sys.exit(main())
