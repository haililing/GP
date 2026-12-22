"""业务角色接口越权测试批量生成与结果比对模块（authz.py）。

职责概述：
维护项目登记的被测后端接口清单（AuthzEndpoint），按指定低权限角色自动为每条变更类接口生成独立的登录加同源请求探测用例（路径参数统一填充无害高编号 999999），并汇总各接口最近一次运行的实测权限拦截状态码差异表。
"""

from __future__ import annotations

import json
import re

from sqlalchemy import select

from .management import replace_steps
from .models import AuthzEndpoint, CaseResult, StepResult, TaskCase, TestCase, db

PLACEHOLDER = re.compile(r"\{[^}]+\}")
ABSENT_ID = "999999"
CASE_PREFIX = "AUTHZ_"


def concrete_path(path: str) -> str:
    """把 `/asset/loan/{loanId}/approve` 变成可执行的具体路径。

    末尾斜杠要去掉：`@PostMapping` 无参时真实路由是 `/asset/calibrations`，
    而接口清单里常被拼成 `/asset/calibrations/`——带着斜杠请求会被 Spring
    当成静态资源，回 "No static resource ..."，看起来像 500，其实连路由都没进。
    """
    cleaned = (path or "").strip()
    if not cleaned.startswith("/"):
        cleaned = "/" + cleaned
    cleaned = cleaned.rstrip("/") or "/"
    return PLACEHOLDER.sub(ABSENT_ID, cleaned)


def slug(method: str, path: str) -> str:
    """用例名后缀：稳定、可读、不依赖 id。"""
    cleaned = re.sub(r"[^a-zA-Z0-9]+", "_", path).strip("_")
    return f"{method.lower()}_{cleaned[:60]}"


def import_endpoints(project_id: int, items: list[dict]) -> dict:
    """整体替换项目清单。已存在的接口更新，消失的停用而不是删除——
        用例可能还引用着它们，删了会留一堆悬空引用。"""
    seen = set()
    created, updated = 0, 0
    for item in items:
        method = (item.get("method") or "").upper()
        path = item.get("path") or ""
        if not method or not path:
            continue
        seen.add((method, path))
        row = db.session.scalar(
            select(AuthzEndpoint).where(
                AuthzEndpoint.project_id == project_id,
                AuthzEndpoint.method == method,
                AuthzEndpoint.path == path,
            )
        )
        if row is None:
            row = AuthzEndpoint(project_id=project_id, method=method, path=path)
            db.session.add(row)
            created += 1
        else:
            updated += 1
        row.perm = item.get("perm") or ""
        row.mutating = bool(item.get("mutating"))
        row.enabled = True
    disabled = 0
    for row in db.session.scalars(
        select(AuthzEndpoint).where(AuthzEndpoint.project_id == project_id, AuthzEndpoint.enabled.is_(True))
    ):
        if (row.method, row.path) not in seen:
            row.enabled = False
            disabled += 1
    return {"created": created, "updated": updated, "disabled": disabled, "total": len(seen)}


# 同一访问目标在不同角色下可能有不同期望，生成时保留角色与目标的对应关系。
def generate_cases(
    project_id: int,
    role: str,
    api_prefix: str = "/dev-api",
    expect_code: int = 403,
    only_mutating: bool = True,
) -> dict:
    """为一个角色生成"逐接口"的越权用例。

    每条用例两步：以该角色登录 → 打这个接口。不在这里断言：
    期望值随角色和接口而变，写在用例里就得为每种组合重建一套用例。
    """
    rows = list(
        db.session.scalars(
            select(AuthzEndpoint)
            .where(AuthzEndpoint.project_id == project_id, AuthzEndpoint.enabled.is_(True))
            .order_by(AuthzEndpoint.id)
        )
    )
    if only_mutating:
        rows = [row for row in rows if row.mutating]
    if not rows:
        return {"created": 0, "updated": 0, "disabled": 0, "case_ids": []}

    prefix = f"{CASE_PREFIX}{role}_"
    created, updated, case_ids = 0, 0, []
    for row in rows:
        name = f"{prefix}{slug(row.method, row.path)}"
        # 期望值写进 description（JSON），不能写进 requires——
        # requires 的语义是"本项目声明了哪些能力"，没声明就该 SKIP，
        # 拿它当自由标签会让整批用例被判成跳过。
        meta = json.dumps(
            {"role": role, "endpoint": f"{row.method} {row.path}", "expect": expect_code},
            ensure_ascii=False,
        )
        case = db.session.scalar(
            select(TestCase).where(TestCase.project_id == project_id, TestCase.name == name)
        )
        if case is None:
            case = TestCase(project_id=project_id, name=name, enabled=True)
            db.session.add(case)
            db.session.flush()
            created += 1
        else:
            updated += 1
        case.description = meta
        case.requires = []
        case.enabled = True
        case_ids.append(case.id)
        replace_steps(
            case,
            [
                {"step_no": 1, "keyword_code": "LOGIN", "params": {"role": role}},
                {
                    "step_no": 2,
                    "keyword_code": "REQUEST",
                    "params": {
                        "method": row.method,
                        "url": api_prefix + concrete_path(row.path),
                        "var": "RESP",
                        # 空对象而不是无 body：Spring 的 @RequestBody 必需时，
                        # 无 body 会在参数解析阶段就 400/500，测不到权限层
                        "body": "{}" if row.method in {"POST", "PUT", "PATCH"} else "",
                    },
                },
            ],
        )

    # 清单里已经消失的接口，其用例停用而不是删除：删了会带走历史执行记录
    stale = 0
    for case in db.session.scalars(
        select(TestCase).where(TestCase.project_id == project_id, TestCase.name.like(f"{prefix}%"))
    ):
        if case.id not in case_ids and case.enabled:
            case.enabled = False
            stale += 1
    return {"created": created, "updated": updated, "disabled": stale, "case_ids": case_ids}


def _case_expectation(case: TestCase | None) -> tuple[str, str, int | None]:
    """从用例 description 里取出 角色 / 接口 / 期望业务码。

    不用 `requires`：那是"项目声明的能力"，没声明会被整条 SKIP。
    """
    if case is None or not case.description:
        return "", "", None
    try:
        meta = json.loads(case.description)
    except (ValueError, TypeError):
        return "", "", None
    if not isinstance(meta, dict):
        return "", "", None
    expect = meta.get("expect")
    return (
        str(meta.get("role") or ""),
        str(meta.get("endpoint") or ""),
        int(expect) if isinstance(expect, int) else None,
    )


# 汇总实际执行记录，生成用例本身不代表权限已经验证通过。
def report(task_id: int) -> dict:
    """把一次任务的结果摊成差异表。

    判定口径：
      · 期望 403 且实际 403          → OK
      · 期望 403 但实际 200/其它     → BYPASS（越权，最高危）
      · 实际 401                     → EXPIRED（会话失效，不是越权结论，必须重跑）
      · 其它                          → OTHER
    把 401 单独拎出来：token 过期会让整份清单变成假阳性，不区分就等于没测。
    """
    task_cases = list(db.session.scalars(select(TaskCase).where(TaskCase.task_id == task_id)))
    rows = []
    for task_case in task_cases:
        case = db.session.get(TestCase, task_case.case_id) if task_case.case_id else None
        result = db.session.scalar(
            select(CaseResult).where(CaseResult.task_case_id == task_case.id)
        )
        role, endpoint, expect = _case_expectation(case)
        status = None
        body = ""
        if result is not None:
            step = db.session.scalar(
                select(StepResult)
                .where(StepResult.case_result_id == result.id, StepResult.keyword_code == "REQUEST")
                .order_by(StepResult.step_no)
            )
            evidence = (step.evidence if step else None) or {}
            request_evidence = evidence.get("request") or {}
            status = request_evidence.get("status")
            body = request_evidence.get("body") or ""
        code = None
        if '"code"' in body:
            matched = re.search(r'"code"\s*:\s*(\d+)', body)
            code = int(matched.group(1)) if matched else None
        if status == 401 or code == 401:
            verdict = "EXPIRED"
        elif expect is not None and code == expect:
            verdict = "OK"
        elif expect == 403 and code == 200:
            # 业务成功：权限层确实没拦
            verdict = "BYPASS"
        elif expect == 403 and code is not None:
            # 500/400 之类：请求到达了业务层，但没有被权限拦下。
            # 不能直接判越权（可能是参数校验先失败），但必须人工看一眼。
            verdict = "REACHED"
        else:
            verdict = "UNKNOWN"
        rows.append(
            {
                "case_id": case.id if case else None,
                "case_name": result.case_name if result else (case.name if case else ""),
                "role": role,
                "endpoint": endpoint,
                "expected": expect,
                "http_status": status,
                "body_code": code,
                "case_status": result.status if result else "NOT_RUN",
                "verdict": verdict,
                "body": body[:200],
            }
        )
    summary: dict[str, int] = {}
    for row in rows:
        summary[row["verdict"]] = summary.get(row["verdict"], 0) + 1
    return {"task_id": task_id, "total": len(rows), "summary": summary, "rows": rows}
