"""扫描 → 导入 → 真执行：证明"扫出来的元素执行器真的点得动"。

扫描器最容易自欺的地方是"能扫不能跑"：候选看着漂亮，落到元素库后执行器找不到或点不动。
所以这条链路必须自己跑一遍：同一个 API 走 scan → import → 建一条临时用例 → 单步试运行。

临时用例带 `AUTO_PROBE_CAPTURE_` 前缀，跑完按前缀删干净（`AGENTS.md` 第 5 条）。

用法：`.venv\\Scripts\\python.exe scripts\\dev\\probe_capture_exec.py --project 17`
"""

from __future__ import annotations

import argparse
import json
import secrets
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from platform_app.factory import ROOT as APP_ROOT, create_app  # noqa: E402

MARK = "AUTO_PROBE_CAPTURE_"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--project", type=int, default=17)
    parser.add_argument("--page", type=int, default=33)
    parser.add_argument("--role", default="administrator")
    args = parser.parse_args()

    cfg = json.loads((APP_ROOT / ".local/config.json").read_text(encoding="utf-8"))
    creds = json.loads((APP_ROOT / ".local/credentials.json").read_text(encoding="utf-8"))["admin"]
    app = create_app(
        {
            "SQLALCHEMY_DATABASE_URI": cfg["database_url"],
            "STORAGE_ROOT": str(APP_ROOT / ".local/storage"),
        }
    )
    from platform_app import element_capture, probe
    from platform_app.models import Element, TestCase, TestCaseStep, db
    from platform_app.validation import validate_steps

    client = app.test_client()
    login = client.post("/api/v1/auth/login", json=creds)
    assert login.status_code == 200, login.json
    headers = {"Authorization": "Bearer " + login.json["data"]["access_token"]}
    pid, page_id = args.project, args.page
    case_name = MARK + secrets.token_hex(4)
    verdict = []
    try:
        with app.app_context():
            scan = element_capture.scan(pid, page_id, args.role)
        wanted = {"device-search", "device-table", "device-filter-asset-code"}
        picked = [c for c in scan["candidates"] if c["name"] in wanted and c["selectable"]]
        verdict.append(("扫描出目标候选", len(picked), len(picked) == len(wanted)))

        res = client.post(
            f"/api/v1/projects/{pid}/elements/import",
            json={"page_id": page_id, "items": picked},
            headers=headers,
        )
        assert res.status_code == 200, res.json
        verdict.append(("导入（新增+更新）", res.json["data"]["created"] + res.json["data"]["updated"],
                        res.json["data"]["created"] + res.json["data"]["updated"] == len(picked)))

        with app.app_context():
            rows = db.session.scalars(
                db.select(Element).where(Element.page_id == page_id, Element.name.in_(wanted))
            ).all()
            ids = {row.name: row.id for row in rows}
        verdict.append(("元素库能按名取到", sorted(ids), set(ids) == wanted))

        case = client.post(
            "/api/v1/test-cases", json={"project_id": pid, "name": case_name}, headers=headers
        )
        assert case.status_code == 201, case.json
        case_id = case.json["data"]["id"]
        steps = [
            {"step_no": 1, "keyword_code": "LOGIN", "params": {"role": args.role}},
            {"step_no": 2, "keyword_code": "OPEN_PAGE", "params": {"page": "device.list"}},
            {"step_no": 3, "keyword_code": "CLICK", "element_id": ids["device-search"], "params": {}},
            {
                "step_no": 4,
                "keyword_code": "ASSERT",
                "element_id": ids["device-table"],
                "params": {"kind": "visible"},
            },
        ]
        saved = client.put(f"/api/v1/test-cases/{case_id}/steps", json={"steps": steps}, headers=headers)
        assert saved.status_code == 200, saved.json
        with app.app_context():
            # 走 submit 前的同一道校验：能过校验才说明快照是完整的
            validate_steps(steps, pid)
        with app.app_context():
            report = probe.run(case_id)
        codes = [step["status"] for step in report["steps"]]
        verdict.append(("单步试运行全部 PASS", codes, codes == ["PASS"] * len(steps)))
        verdict.append(("失败信息", report["failure"], report["failure"] is None))
        locator_level = [
            step["evidence"].get("locator", {}).get("level")
            for step in report["steps"]
            if step.get("evidence") and step["evidence"].get("locator")
        ]
        verdict.append(("定位命中层级（1=主定位）", locator_level, all(x == 1 for x in locator_level)))
    finally:
        # 临时用例按前缀清干净；导入的元素保留（那是这一轮要的产物）。
        # 顺序：先删引用它的子行（版本/依赖/步骤），否则外键会挡住——第一次就是这么失败的。
        with app.app_context():
            from platform_app.models import CaseDependency, CaseVersion

            for row in db.session.scalars(db.select(TestCase).where(TestCase.name.like(MARK + "%"))).all():
                db.session.execute(db.delete(CaseVersion).where(CaseVersion.case_id == row.id))
                db.session.execute(
                    db.delete(CaseDependency).where(
                        (CaseDependency.case_id == row.id) | (CaseDependency.depends_on == row.id)
                    )
                )
                db.session.execute(db.delete(TestCaseStep).where(TestCaseStep.case_id == row.id))
                db.session.delete(row)
            db.session.commit()

    print("\n=== 扫描 → 导入 → 执行 链路 ===")
    for name, value, ok in verdict:
        print(f"  [{'OK ' if ok else 'FAIL'}] {name}: {value}")
    return 0 if all(ok for _, _, ok in verdict) else 1

if __name__ == "__main__":
    raise SystemExit(main())
