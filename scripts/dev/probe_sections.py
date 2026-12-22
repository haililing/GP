"""板块（section）在界面上真的成立：编辑分组 → 跑一次 → 结果按板块聚合。

**为什么必须跑一次真任务**：板块最容易被做成"编辑器里的装饰"——
编辑时分了组，快照里没带，报告又变回"第 23 步失败"。所以要一路验到结果页：
谁在哪个阶段失败，是这一页要回答的问题。

跑完按 `AUTO_PROBE_SECTION_` 前缀清干净（任务链路 + 用例）。

用法：`.venv\\Scripts\\python.exe scripts\\dev\\probe_sections.py`
"""

from __future__ import annotations

import argparse
import json
import secrets
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from playwright.sync_api import sync_playwright  # noqa: E402

PLATFORM = "http://127.0.0.1:5100"
SHOTS = ROOT / ".local/shots"
MARK = "AUTO_PROBE_SECTION_"
PLAN = [("① 准备", 2), ("② 提交", 2), ("③ 收尾", 2)]


def build_case(client, headers, project_id):
    """三个板块、每个板块 2 步：结构清楚，失败也能定位到阶段。"""
    name = MARK + secrets.token_hex(3)
    case = client.post(
        "/api/v1/test-cases", json={"project_id": project_id, "name": name}, headers=headers
    ).json["data"]
    steps = []
    no = 1
    for section, count in PLAN:
        for _ in range(count):
            steps.append(
                {
                    "step_no": no,
                    "keyword_code": "OPEN",
                    "params": {"path": "/"},
                    "section": section,
                }
            )
            no += 1
    saved = client.put(f"/api/v1/test-cases/{case['id']}/steps", json={"steps": steps}, headers=headers)
    assert saved.status_code == 200, saved.json
    return case


def run_task(client, headers, project_id, case_id):
    task = client.post(
        "/api/v1/tasks",
        json={"project_id": project_id, "case_ids": [case_id]},
        headers={**headers, "Idempotency-Key": secrets.token_hex(16)},
    ).json["data"]
    client.post(f"/api/v1/tasks/{task['id']}/submit", json={}, headers=headers)
    deadline = time.time() + 240
    while time.time() < deadline:
        detail = client.get(f"/api/v1/tasks/{task['id']}", headers=headers).json["data"]
        if detail["status"] in {"COMPLETED", "FAILED", "CANCELLED", "INTERRUPTED"}:
            return detail
        time.sleep(3)
    raise SystemExit("任务 240 秒没跑完（看 storage/logs/worker-*.log）")


def purge_task(task_id):
    """删掉一条探测任务的整条链路。

    **顺序不是随手写的**：`artifact.step_result_id` 与 `step_result.artifact_id` 互相引用，
    先删任何一边都会撞外键；`run_log` / `finding` / `visual_diff` / `perf_sample` 都挂着
    `step_result` 或 `task`。少删一层，下一次探测就会在后面某个 delete 上炸——
    而且报的是看起来毫不相干的那张表。
    """
    from sqlalchemy import update

    from platform_app.models import (
        Artifact,
        CaseResult,
        Finding,
        PerfSample,
        RunLog,
        StepResult,
        Task,
        TaskCase,
        VisualDiff,
        EnvironmentLease,
        db,
    )

    db.session.execute(db.delete(EnvironmentLease).where(EnvironmentLease.task_id == task_id))
    db.session.execute(db.delete(RunLog).where(RunLog.task_id == task_id))
    db.session.execute(db.delete(Finding).where(Finding.task_id == task_id))
    db.session.execute(db.delete(VisualDiff).where(VisualDiff.task_id == task_id))
    db.session.execute(db.delete(PerfSample).where(PerfSample.task_id == task_id))
    db.session.execute(update(StepResult).where(StepResult.task_id == task_id).values(artifact_id=None))
    db.session.execute(db.delete(Artifact).where(Artifact.task_id == task_id))
    db.session.execute(db.delete(StepResult).where(StepResult.task_id == task_id))
    db.session.execute(db.delete(CaseResult).where(CaseResult.task_id == task_id))
    db.session.execute(db.delete(TaskCase).where(TaskCase.task_id == task_id))
    db.session.execute(db.delete(Task).where(Task.id == task_id))


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--project", type=int, default=17)
    parser.add_argument("--skip-run", action="store_true")
    args = parser.parse_args()

    cfg = json.loads((ROOT / ".local/config.json").read_text(encoding="utf-8"))
    creds = json.loads((ROOT / ".local/credentials.json").read_text(encoding="utf-8"))["admin"]
    from platform_app.factory import ROOT as APP_ROOT, create_app
    from platform_app.models import (
        CaseVersion,
        Task,
        TestCase,
        TestCaseStep,
        db,
    )
    from platform_app.validation import validate_steps

    app = create_app(
        {"SQLALCHEMY_DATABASE_URI": cfg["database_url"], "STORAGE_ROOT": str(APP_ROOT / ".local/storage")}
    )
    client = app.test_client()
    token = client.post("/api/v1/auth/login", json=creds).json["data"]["access_token"]
    headers = {"Authorization": "Bearer " + token}
    verdict = []
    SHOTS.mkdir(parents=True, exist_ok=True)
    case, task = None, None
    try:
        case = build_case(client, headers, args.project)
        with app.app_context():
            rows = db.session.scalars(
                db.select(TestCaseStep)
                .where(TestCaseStep.case_id == case["id"])
                .order_by(TestCaseStep.step_no)
            ).all()
            got = [row.section for row in rows]
            # validate_steps 会把 section 归一化并写回；这里再确认一次口径
            validate_steps(
                [
                    {
                        "step_no": row.step_no,
                        "keyword_code": row.keyword_code,
                        "params": row.params,
                        "section": row.section,
                    }
                    for row in rows
                ],
                args.project,
            )
        expected = [name for name, count in PLAN for _ in range(count)]
        verdict.append(("三个板块按顺序落库", got, got == expected))

        # 项目里已有 100+ 条用例，按 id 升序新建的这条在最后一页——逐页找，别只看第一页。
        row = None
        for page_no in range(1, 20):
            listing = client.get(
                f"/api/v1/test-cases?project_id={args.project}&page_size=100&page={page_no}",
                headers=headers,
            ).json["data"]
            row = next((item for item in listing["items"] if item["id"] == case["id"]), None)
            if row or len(listing["items"]) < 100:
                break
        assert row is not None, "新建的用例在列表里找不到"
        verdict.append(
            (
                "列表显示结构",
                f'{row["step_count"]} 步 / {len(row["sections"])} 板块',
                row["step_count"] == 6 and len(row["sections"]) == 3,
            )
        )

        if not args.skip_run:
            task = run_task(client, headers, args.project, case["id"])
            verdict.append(("任务跑完", task["status"], task["status"] == "COMPLETED"))

        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            page = browser.new_page(viewport={"width": 1600, "height": 1000})
            try:
                page.goto(PLATFORM, wait_until="domcontentloaded", timeout=30000)
                page.fill('input[placeholder="请输入平台账号"]', creds["username"])
                page.fill('input[placeholder="请输入平台密码"]', creds["password"])
                page.click('button[type="submit"]:has-text("登录")')
                page.wait_for_selector(".project-rail", timeout=30000)
                page.locator('input[placeholder*="搜索项目"]').first.fill(f"#{args.project}")
                page.wait_for_timeout(600)
                page.locator(f'.project-item:has-text("#{args.project}")').first.click()
                page.wait_for_timeout(1500)

                # ① 步骤编辑器：板块头是这一轮的主视图
                page.locator('nav.stage-nav .stage-pill:has-text("用例")').first.click()
                page.wait_for_timeout(800)
                page.screenshot(path=str(SHOTS / "section-00-list.png"))
                case_row = page.locator(f'.el-table__row:has-text("{case["name"]}")').first
                case_row.locator('button:has-text("编排步骤")').first.click()
                page.wait_for_timeout(2000)
                heads = page.locator(".block-head").count()
                verdict.append(("编辑器出现板块头", heads, heads >= 3))
                page.screenshot(path=str(SHOTS / "section-01-editor.png"))

                if task:
                    # 前端是 history 模式，结果靠 query 深链：/?task=<id>
                    page.goto(f"{PLATFORM}/?task={task['id']}", wait_until="domcontentloaded")
                    page.wait_for_timeout(5000)
                    # 用例是折叠的：先展开，否则板块头在 DOM 里但截图上什么也看不到
                    page.locator(".el-collapse-item__header").first.click()
                    page.wait_for_timeout(1200)
                    blocks = page.locator(".result-block").count()
                    verdict.append(("结果页出现板块头", blocks, blocks >= 3))
                    chips = page.locator(".section-bar .section-chip")
                    labels = [chips.nth(i).inner_text().replace("\\n", " ").strip() for i in range(chips.count())]
                    verdict.append(("结果页板块结论条", labels, len(labels) >= 3))
                    # 结论条在折叠体里、常常落在视口外：截图上要看得见才有用
                    page.locator(".section-bar").first.scroll_into_view_if_needed()
                    page.wait_for_timeout(600)
                    page.screenshot(path=str(SHOTS / "section-02-results.png"))
            finally:
                browser.close()
    finally:
        with app.app_context():
            # 先按"名字前缀"把所有探测用例的任务链路清掉：上一次探测崩在清理中途，
            # 会留下挂着 task_case 的孤儿，那会让这一次的 DELETE 撞在外键上。
            marked = {
                row.id
                for row in db.session.scalars(db.select(TestCase).where(TestCase.name.like(MARK + "%"))).all()
            }
            for task_row in db.session.scalars(db.select(Task)).all():
                if marked & set(task_row.case_ids or []):
                    purge_task(task_row.id)
            db.session.flush()
            for row in db.session.scalars(db.select(TestCase).where(TestCase.name.like(MARK + "%"))).all():
                db.session.execute(db.delete(CaseVersion).where(CaseVersion.case_id == row.id))
                db.session.execute(db.delete(TestCaseStep).where(TestCaseStep.case_id == row.id))
                db.session.delete(row)
            db.session.commit()

    print("\n=== 板块能力 ===")
    for name, value, ok in verdict:
        print(f"  [{'OK ' if ok else 'FAIL'}] {name}: {value}")
    return 0 if all(ok for _, _, ok in verdict) else 1


if __name__ == "__main__":
    raise SystemExit(main())






