# -*- coding: utf-8 -*-
"""P12-05 官方 Worker 用例：校准计划「停用」+「仅看已到期」筛选 + 工作台待办同步。

为什么夹具必须在运行期建
------------------------
Worker 一租到环境就按 snapshot 整库恢复（`create_worker_cases_p8.py:1963` 同一结论）：
提交前写进库的 CALGATE 计划会在用例开始前被清掉——第一版就是这样在 step 4 卡在
「工作台没有 calibration-execute 组」。所以本用例的全部写入都发生在运行期：
  1. 以 lab_manager01 登录，PICK 出本人实验室与一台可用设备、算出「昨天/七天前」两个到期日；
  2. REQUEST `POST /asset/calibrations` 建两条计划（DUE = 今天-1，FUTURE = 今天+7，都指派本人，
     blockOnExpire=false，不动设备可用性）；
  3. PICK 回两条计划的 plan_id，供末尾 ASSERT_DB 用。

断言链（全部真实页面操作，不用 REQUEST 代替写动作）
----------------------------------------------------
  - `/workbench`「待我执行校准」组出现本计划的待办项（按 testid 前缀定位，planId 运行期才知道）；
  - 点待办项 → 校准页深链 `dueOnly=true`：到期行 `[data-due=1]` 可见，未到期行 `[data-due=0]` 不在返回范围；
  - 取消「仅看已到期」+ 查询 → 未到期行出现；重新勾选 + 查询 → 未到期行再次消失
    （证明筛选真的在过滤，而不是默认就不显示）；
  - 在到期行内点「停用」→ 列表重载后该行出现「启用」；
  - 回 `/workbench` → 该计划待办项消失；
  - 库内：DUE=DISABLED、FUTURE=ENABLED、本用例没有产生校准记录。

校准执行/复核链不在这里重复：`create_worker_cases_p6_care.py` 的 P6-02 已用被指派 technician
提交记录、换 lab_manager01 复核，本用例只覆盖「计划状态 + 到期筛选 + 待办」。

用法：
    # 只建/更新用例与草稿步骤（不提交，不写库）
    .venv\\Scripts\\python.exe scripts/seed/create_worker_cases_calgate.py
    # 提交并轮询（先确认 env_a FREE；写库互斥：没有别的 Worker/探针在跑）
    .venv\\Scripts\\python.exe scripts/seed/create_worker_cases_calgate.py --submit
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import secrets
import sys
import traceback
from pathlib import Path

PF_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PF_ROOT / "scripts" / "seed"))

import create_worker_cases_p6_care as p6  # noqa: E402
import create_worker_cases_p8 as p8  # noqa: E402

PROJECT_ID = p6.PROJECT_ID
EVIDENCE = p6.EVIDENCE
MARK_PREFIX = "AI_AUTO_TEST_AREDESIGN_CALGATE_W"
CASE_NAME = "P12-05 校准计划停用与到期筛选（Worker 页面）"
CASE_DESC = (
    "lab_manager01 运行期建两条校准计划（DUE=今天-1、FUTURE=今天+7，均指派本人）→ "
    "工作台「待我执行校准」出现 DUE 待办项（FUTURE 不出现）→ 点待办项进入校准页 dueOnly=true："
    "DUE 行可见、FUTURE 行不在返回范围 → 取消「仅看已到期」并查询，FUTURE 行出现 → "
    "重新勾选并查询，FUTURE 行再次消失 → DUE 行内点「停用」，行内出现「启用」→ 回工作台，"
    "DUE 待办项消失 → 库内断言 DUE=DISABLED、FUTURE=ENABLED、本用例没有产生校准记录。"
    "校准执行/复核链由 P6-02 用被指派 technician + 另一人复核覆盖，不在本用例重复。"
    "运行期夹具由 snapshot 整库恢复自动清除。"
)
PAGE_KEY = "asset.maintenance.calibration"
PAGE_PATH = "/maintenance/calibration"


def ensure_page() -> int:
    pages = {p["page_key"]: p for p in
             (p6.call("GET", f"/projects/{PROJECT_ID}/pages?page_size=100").get("items") or [])}
    if PAGE_KEY in pages:
        return int(pages[PAGE_KEY]["id"])
    created = p6.call("POST", f"/projects/{PROJECT_ID}/pages",
                      json={"page_key": PAGE_KEY, "name": "校准计划", "path": PAGE_PATH,
                            "purpose": "P12：校准计划停用 / 仅看已到期筛选（Worker 页面）", "enabled": True})
    return int(created["id"])


def element_specs() -> list[dict]:
    """行锚点带 `data-due=1/0`（Vue 里按 isDue(row) 算），不依赖运行期才知道的 planId。"""
    return [
        ("calgate.workbench_page", "工作台页根", "text",
         '[data-testid="workbench-page"]', ["WAIT", "ASSERT"]),
        ("calgate.workbench_group", "工作台·待我执行校准组", "text",
         '[data-testid="workbench-todo-calibration-execute"]', ["WAIT", "ASSERT"]),
        ("calgate.workbench_item", "工作台·校准执行待办项（按前缀）", "button",
         '[data-testid^="workbench-item-calibration-execute-"]', ["WAIT", "ASSERT", "CLICK"]),
        ("calgate.list", "校准计划列表", "text",
         '[data-testid="calibration-list"]', ["WAIT", "ASSERT"]),
        ("calgate.due_row", "计划行·已到期", "text",
         '[data-testid^="row-"][data-due="1"]', ["WAIT", "ASSERT"]),
        ("calgate.future_row", "计划行·未到期", "text",
         '[data-testid^="row-"][data-due="0"]', ["WAIT", "ASSERT"]),
        ("calgate.due_only", "筛选·仅看已到期", "text",
         '[data-testid="calibration-due-only"]', ["CLICK", "WAIT", "ASSERT"]),
        ("calgate.query", "筛选·查询", "button",
         '[data-testid="calibration-query"]', ["CLICK", "WAIT"]),
        ("calgate.disable", "计划行·停用", "button",
         '[data-testid="action-CAL_DISABLE"]', ["CLICK", "WAIT", "ASSERT"]),
        ("calgate.enable", "计划行·启用", "button",
         '[data-testid="action-CAL_ENABLE"]', ["WAIT", "ASSERT"]),
    ]


def ensure_elements(page_id: int) -> dict[str, int]:
    out: dict[str, int] = {}
    existing = p6.call("GET", f"/pages/{page_id}/elements?page_size=100").get("items") or []
    index = {e.get("element_key"): e for e in existing}
    for key, name, control, locator, actions in element_specs():
        payload = {
            "element_key": key, "name": name,
            "purpose": "P12 验收：校准计划停用 / 到期筛选 / 工作台待办同步（真实页面）",
            "control_type": control, "locator_type": "css", "locator_value": locator,
            "allowed_actions": actions, "input_constraints": {}, "locators": [],
            "required": False, "sensitive": False, "enabled": True,
        }
        found = index.get(key)
        if found:
            current = {k: found.get(k) for k in
                       ("locator_value", "locator_type", "allowed_actions", "input_constraints", "control_type")}
            wanted = {k: payload[k] for k in
                      ("locator_value", "locator_type", "allowed_actions", "input_constraints", "control_type")}
            if current != wanted:
                p6.call("PATCH", f"/elements/{found['id']}", json=payload)
            out[key] = int(found["id"])
            continue
        created = p6.call("POST", f"/pages/{page_id}/elements", json=payload)
        out[key] = int(created["id"])
    return out


def ensure_case(requires: list[str]) -> int:
    items = p6.call("GET", f"/test-cases?project_id={PROJECT_ID}&page_size=100").get("items") or []
    existing = next((item for item in items if item["name"] == CASE_NAME), None)
    body = {"project_id": PROJECT_ID, "name": CASE_NAME, "description": CASE_DESC,
            "requires": requires, "mutates": True, "enabled": True}
    if existing:
        wanted = (existing.get("description"), existing.get("requires") or [],
                  bool(existing.get("mutates")), bool(existing.get("enabled")))
        if wanted != (CASE_DESC, requires, True, True):
            p6.call("PATCH", f"/test-cases/{existing['id']}", json=body)
        return int(existing["id"])
    return int(p6.call("POST", "/test-cases", json=body)["id"])


def plan_body(plan_code_suffix: str, due_var: str) -> str:
    # 冻结期保留 ${...}，执行期由 engine.substitute 换成真实值。
    return json.dumps({
        "deviceId": "${DEV_ID}",
        "calibrationType": "INTERNAL",
        "organization": "CALGATE-${CASE_RUN_ID} 计量室",
        "assigneeUserId": "${MGR_UID}",
        "cycleDays": 180,
        "nextDueDate": f"${{{due_var}}}",
        "blockOnExpire": False,
        "remark": f"CALGATE-${{CASE_RUN_ID}}-{plan_code_suffix} P12-05 运行期夹具",
    }, ensure_ascii=False)


def build_case(elements: dict[str, int]) -> p6.Builder:
    b = p6.Builder("CALGATE", elements)
    sec = "P12-05 运行期夹具（到期 / 未到期各一条）"
    b.login(sec, p6.DB_SESSION)
    b.open(sec, p6.DB_SESSION, "/maintenance/calibration")
    b.pick(sec, "select user_id from sys_user where user_name = '" + GOODS_USER + "'",
           ["MGR_UID=user_id"], name="pick_manager_uid")
    b.pick(sec, "select l.lab_id from asset_lab l join sys_user u on u.user_id = l.manager_user_id "
                "where u.user_name = '" + GOODS_USER + "' and l.status = '0' and l.del_flag = '0' "
                "order by l.lab_id limit 1",
           ["LAB_ID=lab_id"], name="pick_manager_lab")
    b.pick(sec, "select device_id from asset_device where lab_id = :LAB and del_flag = '0' "
                "and device_status = 'IN_USE' and lifecycle_status = 'REGISTERED' "
                "and custody_status = 'RECEIVED' and calibration_required = 0 "
                "and service_status = 'READY' and not exists (select 1 from asset_device_occupancy o "
                "  where o.device_id = asset_device.device_id and o.occupancy_status = 'ACTIVE' "
                "  and o.release_seq = 0) order by device_id limit 1",
           ["DEV_ID=device_id"], ["LAB=LAB_ID"], name="pick_device")
    b.pick(sec, "select date_format(date_sub(curdate(), interval 1 day), '%Y-%m-%d') as d",
           ["DUE_DATE=d"], name="pick_due_date")
    b.pick(sec, "select date_format(date_add(curdate(), interval 7 day), '%Y-%m-%d') as d",
           ["FUT_DATE=d"], name="pick_future_date")

    b.login(sec, "lab_manager01")
    # REQUEST 走 fetch 而非 axios，不会拼 baseURL，必须自己带 /dev-api 前缀
    b.req("lab_manager01", sec, "POST", "/dev-api/asset/calibrations",
          plan_body("DUE", "DUE_DATE"), var="R_DUE")
    b.expect_path("lab_manager01", sec, "/asset/calibrations", "code", "200", "POST", status=200)
    b.req("lab_manager01", sec, "POST", "/dev-api/asset/calibrations",
          plan_body("FUT", "FUT_DATE"), var="R_FUT")
    b.expect_path("lab_manager01", sec, "/asset/calibrations", "code", "200", "POST", status=200)
    b.pick(sec, "select plan_id from asset_calibration_plan where device_id = :DEV "
                "and next_due_date = :D and organization like concat('CALGATE-', :RUN, '%') "
                "order by plan_id desc limit 1",
           ["DUE_ID=plan_id"], ["DEV=DEV_ID", "D=DUE_DATE", "RUN=CASE_RUN_ID"], name="pick_due_plan")
    b.pick(sec, "select plan_id from asset_calibration_plan where device_id = :DEV "
                "and next_due_date = :D and organization like concat('CALGATE-', :RUN, '%') "
                "order by plan_id desc limit 1",
           ["FUT_ID=plan_id"], ["DEV=DEV_ID", "D=FUT_DATE", "RUN=CASE_RUN_ID"], name="pick_future_plan")

    sec = "P12-05 工作台待办 → 到期筛选 → 停用 → 待办消失"
    b.open(sec, "lab_manager01", "/workbench")
    b.wait(sec, "lab_manager01", "calgate.workbench_page")
    b.wait(sec, "lab_manager01", "calgate.workbench_group")
    b.wait(sec, "lab_manager01", "calgate.workbench_item")
    b.click(sec, "lab_manager01", "calgate.workbench_item")
    b.wait(sec, "lab_manager01", "calgate.list")
    b.wait(sec, "lab_manager01", "calgate.due_row")
    # 深链 dueOnly=true：未到期计划此时不应在返回范围里
    b.wait(sec, "lab_manager01", "calgate.future_row", kind="hidden")

    # 取消勾选 + 查询：未到期计划进入返回范围（证明筛选真的在过滤，而不是默认就不显示）
    b.click(sec, "lab_manager01", "calgate.due_only")
    b.click(sec, "lab_manager01", "calgate.query")
    b.wait(sec, "lab_manager01", "calgate.future_row")
    b.wait(sec, "lab_manager01", "calgate.due_row")

    # 重新勾选 + 查询：未到期计划再次退出返回范围
    b.click(sec, "lab_manager01", "calgate.due_only")
    b.click(sec, "lab_manager01", "calgate.query")
    b.wait(sec, "lab_manager01", "calgate.future_row", kind="hidden")

    # dueOnly 的 SQL 带 plan_status='ENABLED'，停用后该行会整体退出返回范围；
    # 所以先取消到期筛选，再在完整列表里点「停用」，改看启用按钮出现。
    b.click(sec, "lab_manager01", "calgate.due_only")
    b.click(sec, "lab_manager01", "calgate.query")
    b.wait(sec, "lab_manager01", "calgate.future_row")
    b.wait(sec, "lab_manager01", "calgate.due_row")

    # 真实点击行内「停用」。停用后 isDue() 变 false，行锚点的 data-due 从 1 翻成 0，
    # 原来那个作用域根自己就消失了——所以点完立刻回主作用域，改看网络响应、启用按钮
    # 和到期标记三者，而不是继续在旧行作用域里找。
    b.scope_css(sec, "lab_manager01", '[data-testid^="row-"][data-due="1"]')
    b.wait(sec, "lab_manager01", "calgate.disable")
    b.click(sec, "lab_manager01", "calgate.disable")
    b.scope_main(sec, "lab_manager01")
    b.add(b.step("lab_manager01", sec, "ASSERT_RESPONSE",
                 {"url_contains": "/status/DISABLED", "method": "POST", "status": 200,
                  "within_ms": 15000}))
    b.wait(sec, "lab_manager01", "calgate.enable", timeout=30000)
    # 该行已不再是「已到期」：到期标记应消失（行锚点 data-due 翻成 0）。
    # 不再等 future_row 可见——它按 data-due=0 匹配，停用行此刻也算未到期，会命中两个。
    b.wait(sec, "lab_manager01", "calgate.due_row", kind="hidden")

    # 回工作台：该计划待办项消失
    b.open(sec, "lab_manager01", "/workbench")
    b.wait(sec, "lab_manager01", "calgate.workbench_page")
    b.wait_fixed(sec, "lab_manager01", 1500)
    b.wait(sec, "lab_manager01", "calgate.workbench_item", kind="hidden")

    sec = "P12-05 库内状态与范围"
    b.db(sec, "select plan_status from asset_calibration_plan where plan_id = :P",
         ["plan_status=DISABLED"], ["P=DUE_ID"], name="due_plan_disabled")
    b.db(sec, "select plan_status from asset_calibration_plan where plan_id = :P",
         ["plan_status=ENABLED"], ["P=FUT_ID"], name="future_plan_untouched")
    b.db(sec, "select count(*) as c from asset_calibration_record where plan_id in (:A, :B)",
         ["c=0"], ["A=DUE_ID", "B=FUT_ID"], name="no_record_written")
    return b


def submit_and_report(task_id: int, case_id: int) -> dict:
    p8.ensure_env_free()
    p8.do_submit(task_id)
    frozen = p8.verify_frozen(task_id)
    if frozen["problems"]:
        raise SystemExit("冻结快照自检失败：" + "；".join(frozen["problems"]))
    result = p8.poll_task(task_id, timeout_s=1800)
    task = result["task"]
    results = result["results"]
    steps = [s for c in (results.get("cases") or []) for s in (c.get("steps") or [])]
    summary = {
        "kind": "worker-calgate-run",
        "generatedAt": dt.datetime.now().isoformat(timespec="seconds"),
        "caseId": case_id, "taskId": task_id,
        "taskStatus": task.get("status"),
        "counts": {
            "total": len(steps),
            "passed": sum(1 for s in steps if s.get("status") == "PASS"),
            "failed": sum(1 for s in steps if s.get("status") == "FAIL"),
            "skipped": sum(1 for s in steps if s.get("status") == "SKIPPED"),
        },
        "failures": [{"stepNo": s.get("step_no"), "keyword": s.get("keyword_code"),
                      "section": s.get("section"), "errorCode": s.get("error_code"),
                      "message": s.get("message")}
                     for s in steps if s.get("status") in ("FAIL", "SKIPPED")],
        "confirmed": [{"stepNo": s.get("step_no"), "keyword": s.get("keyword_code"),
                       "section": s.get("section"), "message": s.get("message")}
                      for s in steps if s.get("status") == "PASS"],
        "frozen": frozen,
    }
    EVIDENCE.mkdir(parents=True, exist_ok=True)
    out = EVIDENCE / f"worker-calgate-case{case_id}-task{task_id}.json"
    out.write_text(json.dumps(summary, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    print("evidence", str(out))
    return summary


GOODS_USER = "lab_manager01"


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--submit", action="store_true", help="提交并轮询（先确认 env_a FREE）")
    args = parser.parse_args()

    creds = p6.resolve_credentials([GOODS_USER])
    p6.ensure_identities(creds)
    page_id = ensure_page()
    elements = ensure_elements(page_id)
    requires = [c for c in ("module.calibration",) if c in p6.project_capabilities()]
    case_id = ensure_case(requires)
    builder = build_case(elements)
    p6.put_steps(case_id, builder.steps)
    info = p6.preflight(case_id)
    print(f"case {case_id} steps={info['stepCount']} ui={info['uiSteps']} "
          f"keywords={json.dumps(info['keywordCounts'], ensure_ascii=False)}")
    print("sections", json.dumps(info["sections"], ensure_ascii=False))
    print("preflight", json.dumps(info, ensure_ascii=False))

    EVIDENCE.mkdir(parents=True, exist_ok=True)
    pre_out = EVIDENCE / f"worker-calgate-case{case_id}-preflight.json"
    pre_out.write_text(json.dumps({"caseId": case_id, "caseName": CASE_NAME, "requires": requires,
                                   "preflight": info}, ensure_ascii=False, indent=2, default=str),
                       encoding="utf-8")
    print("preflight-evidence", str(pre_out))

    if not args.submit:
        print("已建/更新用例（未建任务）。要跑请加 --submit（会建任务、冻结、提交、轮询）。")
        return

    task_id = p6.create_task(case_id)
    print("task", task_id)
    summary = submit_and_report(task_id, case_id)
    print(json.dumps({k: summary[k] for k in ("taskStatus", "counts", "failures")},
                     ensure_ascii=False, indent=2))


if __name__ == "__main__":
    try:
        main()
    except Exception:  # noqa: BLE001
        traceback.print_exc()
        sys.exit(1)
