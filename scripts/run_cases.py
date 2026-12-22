"""提交并等待一批 Worker 用例，打印逐条结果。

用法：
  python scripts/run_cases.py 53 54 55              # 跑指定用例
  python scripts/run_cases.py --all                 # 跑项目 17 已启用的全部用例
  python scripts/run_cases.py 53 --project 17       # 指定项目（默认 17）
  python scripts/run_cases.py --suite accept_asset  # 跑验收套件（按套件清单执行）
  python scripts/run_cases.py --suite demo_dependency --project 18

为什么要有 --suite：项目里存在"设计上就该红"的用例（124 故意失败的前置）和它的依赖（125 必然 SKIP），
`--all` 的分母里永远有它们。套件把验收基线写成明确清单，报告里的数字才不用每次人工解释。

前置：平台已启动（Start-Platform.ps1），被测系统已启动（RuoYi-Vue\Start-Backend-A.ps1 +
RuoYi-Vue3\Start-Frontend-A.ps1），依赖夹具的用例需先跑 scripts/verify/phase2_fixtures.py。

失败时的现场：平台任务详情的 step_result 与 storage/screenshots/<task>/<step>.png。
"""

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from mvp2_client import Client  # noqa: E402


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("case_ids", nargs="*", type=int, help="用例编号，留空则需 --all 或 --suite")
    parser.add_argument("--all", action="store_true", help="跑该项目全部启用用例")
    parser.add_argument("--suite", help="跑套件（按 code），例如 accept_asset")
    parser.add_argument("--project", type=int, help="项目编号（默认 17；用 --suite 时可省略，会自动查找）")
    parser.add_argument("--wait", type=int, default=900, help="等待秒数")
    args = parser.parse_args()

    api = Client("admin")
    project = args.project or 17
    suite_id = None

    if args.suite:
        found_project, suite = api.find_suite(args.suite, args.project)
        if not suite:
            scope = f"项目 {args.project}" if args.project else "全部项目"
            parser.error(f"{scope} 里找不到套件 {args.suite}")
        project, suite_id = found_project, suite["id"]
        case_ids = api.suite_cases(suite_id)
        print(f"套件 {suite['code']}（{suite.get('name', '')}）· 项目 {project} · {len(case_ids)} 条用例")
        print(f"  {case_ids}")
    else:
        case_ids = args.case_ids
        if args.all:
            # Client.all() 只会追加 ?page=，这里要带 project_id，所以自己翻页
            rows, page = [], 1
            while True:
                data = api.call("GET", f"/test-cases?project_id={project}&page={page}&page_size=100")
                rows.extend(data["items"])
                if len(rows) >= data["total"]:
                    break
                page += 1
            case_ids = sorted(row["id"] for row in rows
                              if row.get("enabled", True) and row.get("project_id") == project)
        if not case_ids:
            parser.error("请提供用例编号，或使用 --all / --suite")

    if not args.suite:
        print(f"project {project}: {len(case_ids)} 条用例 {case_ids}")

    task = api.task(project, case_ids=case_ids or None, suite_id=suite_id, screenshots=True)
    report = api.wait(task["id"], seconds=args.wait)
    print("task", task["id"], report["task"]["status"])

    failed = 0
    skipped = 0
    for case in report["cases"]:
        print("  ", case["case_no"], case["status"], case.get("name", ""))
        if case["status"] == "SKIPPED":
            skipped += 1
            continue
        if case["status"] != "PASS":
            failed += 1
        for step in case["steps"]:
            if step["status"] not in ("PASS", "SKIPPED"):
                print("     step", step["step_no"], step["keyword_code"], step["status"],
                      step["error_code"], str(step["message"])[:140])
                print("     url:", step.get("current_url"))

    total = len(report["cases"])
    # SKIPPED 是因果而非缺陷（前置红了），不计进分母；否则"依赖被跳过"看起来像失败
    judged = total - skipped
    tail = f"，另有 {skipped} 条 SKIPPED（依赖前置）" if skipped else ""
    print(f"\n{judged - failed}/{judged} passed{tail}")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
