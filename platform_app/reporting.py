"""单任务执行结果与数据恢复状态统一聚合模块（reporting.py）。

职责概述：
为工作台任务详情页（ResultsPanel.vue）与 Word 验收报告导出（report_docx.py）提供同源统计结果：
汇总任务运行进度（task_view）、功能结论（conclusion）、环境租约归还后的数据恢复状态（data_restore_state）以及按冻结快照组装用例与步骤证据明细（task_report）。
"""

from .findings import task_counts
from .models import CaseResult, EnvironmentLease, StepResult, TaskCase, Task, db, public
from .task_service import TERMINAL, db_now


# region 结果查看 · 执行统计与业务结论
# 查看测试结果与报告时，用例和步骤分别统计。通过率和失败率都以各自的计划总数为分母，包含跳过和中断项。
def counts(rows):
    # 这里的 rows 可以是一组用例结果，也可以是一组步骤结果。每次只统计同一种对象，
    # 避免把 7 步算成 7 条用例。
    values = {
        s.lower(): sum(r.status == s for r in rows)
        for s in ["PASS", "FAIL", "SKIPPED", "INTERRUPTED", "PENDING", "RUNNING"]
    }

    # 通过率以计划总数为分母，跳过也留在分母里。总数为零返回 None，
    # 此时没有可计算的比率。
    total = len(rows)
    return {
        "total": total,
        **values,
        "completed": total - values["pending"] - values["running"],
        "pass_rate": values["pass"] / total if total else None,
        "fail_rate": values["fail"] / total if total else None,
    }


# 这里把一组状态计数转成业务结论，遇到中断、跳过或尚未执行完的情况要和全部通过区别开。
# 完成表示任务已经结束。只有检查用例状态才知道业务验证是否通过。
# 还有待运行/运行中时暂不确定；中断或跳过不能算全通过，有失败则失败，全部通过才 PASS。与任务是否完整跑完的 COMPLETED 状态不同。
def conclusion(values):
    # 按顺序匹配，命中后立即返回。例如已有失败但还有动作正在运行时先显示 PENDING，
    # 全部收尾后再给最终结论。
    if values["pending"] or values["running"]:
        return "PENDING"
    if values["interrupted"]:
        return "INCOMPLETE"
    if values["fail"]:
        return "FAIL"
    if values["skipped"]:
        return "INCOMPLETE"
    return "PASS" if values["total"] else "NO_RESULT"


def milliseconds(start, end):
    return max(0, int((end - start).total_seconds() * 1000)) if start and end else None
# endregion


# region 结果查看 · 任务进度与环境恢复状态
# 任务监控读取当前用例、步骤和执行进度。完整的断言证据只在展开报告时由 task_report 查询。
def task_view(task):
    task = db.session.scalar(
        db.select(Task).where(Task.id == task.id).with_for_update().execution_options(populate_existing=True)
    )
    cases = db.session.scalars(
        db.select(CaseResult).where(CaseResult.task_id == task.id).order_by(CaseResult.id)
    ).all()
    steps = db.session.scalars(
        db.select(StepResult).where(StepResult.task_id == task.id).order_by(StepResult.id)
    ).all()
    current_case = next((r for r in cases if r.status == "RUNNING"), None)

    # 监控列表只需指出当前正在运行的动作。找不到 RUNNING 步骤时，
    # 可能正在准备环境或执行收尾。
    current_step = next((r for r in steps if r.status == "RUNNING"), None)
    return {
        **public(task),
        # 指定环境：任务建的时候定下"跑在哪台环境"（写在 matrix 里，和视口同一层）。
        # 回显它是为了让证据能直接引用"这条任务定的是 env_b"，而不是事后去翻冻结快照。
        "environment_code": (task.matrix or {}).get("environment_code"),
        "progress": {
            "cases_completed": sum(r.status not in {"PENDING", "RUNNING"} for r in cases),
            "cases_total": len(cases) if task.snapshot else len(task.case_ids),
            "steps_completed": sum(r.status not in {"PENDING", "RUNNING"} for r in steps),
            "steps_total": len(steps),
            "current_case": {"id": current_case.id, "name": current_case.case_name} if current_case else None,
            "current_step": {
                "id": current_step.id,
                "step_no": current_step.step_no,
                "keyword_code": current_step.keyword_code,
            }
            if current_step
            else None,
            "cancel_pending": task.status == "RUNNING" and task.cancel_requested_at is not None,
        },
    }


# 结果查看 · 区分任务终态与数据恢复状态
# 根据环境租约判断恢复情况。没有租约记录的旧任务不能直接当作恢复成功。
def data_restore_state(task):
    """整任务恢复的"结束后状态"；旧策略的任务返回 None。

    租约的 result 在租用成功时就是 OK，所以不能只看它——必须结合 released_at：
    只有归还（release）或孤儿回收（sweep）才会写 released_at。反过来，租用在
    "恢复环境"阶段就失败时也会写 released_at，但 ready_at 仍为空，那属于没租到，
    不是归还后的恢复失败。
    """

    # 从历史快照读取恢复约定，不能拿项目今天的默认配置倒推旧任务当时的行为。
    policy = (task.snapshot or {}).get("restore_policy") or {}
    # 旧任务可能没有启用任务结束恢复策略，此时不生成恢复信息。
    if not policy.get("restore_after_task"):
        return None
    lease = db.session.scalar(
        db.select(EnvironmentLease)
        .where(EnvironmentLease.task_id == task.id)
        .order_by(EnvironmentLease.id.desc())
    )
    if lease is None:
        return {"status": "NOT_RUN" if task.status in TERMINAL else "PENDING"}
    # 业务步骤已完成但租约仍未释放时，前端应继续等恢复结果。
    if lease.released_at is None:
        return {"status": "PENDING"}
    if lease.ready_at is None or lease.result == "HEALTH_FAILED":
        # 租用在"恢复环境"或健康检查阶段就失败：任务从未真正拿到环境，也没走归还。
        return {"status": "NOT_RUN"}
    # 用租约结果判断是否恢复成功。业务断言失败的任务也可能正常归还环境。
    if lease.result in {"OK", "ORPHAN_RECOVERED"}:
        return {"status": "RESTORED"}
    return {"status": "FAILED", "error_code": (lease.detail or {}).get("code") or "RESTORE_FAILED"}
# endregion


# region 结果查看 · 汇总用例、步骤与证据
# 结果接口和 Word 导出共用 task_report。先把执行计划与实测结果配对，再按执行实例组织步骤，最后生成 summary 和明细。
# 查看测试结果与报告时，按 TaskCase 还原执行计划，按 CaseResult 和 StepResult 汇总状态、断言证据与执行耗时。
def task_report(task):
    # 用同一事务读取任务及下属结果，避免刷新时混入不同执行时刻的状态。
    task = db.session.scalar(
        db.select(type(task))
        .where(type(task).id == task.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )

    # pairs 中每一项把本次用例结果 cr 和执行计划 tc 对齐，前者记录实际结果，
    # 后者保留轮次、视口和输入条件。
    pairs = db.session.execute(
        db.select(CaseResult, TaskCase)
        .join(TaskCase, TaskCase.id == CaseResult.task_case_id)
        .where(CaseResult.task_id == task.id)
    ).all()
    # 排序在 Python 里做：task_case.snapshot 是 LONGTEXT（长用例 300KB+），
    # 放进 SQL 的 ORDER BY 会撞 MySQL 1038 Out of sort memory（sort_buffer 256KB 装不下）。
    pairs.sort(key=lambda pair: (pair[1].case_no or 0, pair[1].id))

    # 一次查询本任务的所有步骤结果，稍后按所属用例结果编号分组，避免每条用例再查询一次。
    steps = db.session.scalars(
        db.select(StepResult)
        .where(StepResult.task_id == task.id)
        .order_by(StepResult.case_result_id, StepResult.step_no)
    ).all()

    # observed 是这次生成报告时的统一时间点。尚未结束的任务可以用它估算已耗时。
    observed = db_now()
    # 用例和步骤独立统计。一条含多步操作的用例在用例通过率中只占一个执行实例。
    case_counts, step_counts = counts([cr for cr, _ in pairs]), counts(steps)
    case_verdict = conclusion(case_counts)
    verdict = case_verdict

    # 定位诊断中的普通步骤只负责准备网页。即使登录成功，
    # 仍要看目标定位是否通过才有最终诊断结论。
    if task.kind == "LOCATOR_CHECK":
        probe = task.probe_result
        if task.status not in TERMINAL:
            verdict = "PENDING"
        elif task.status in {"INTERRUPTED", "CANCELLED"}:
            verdict = "INCOMPLETE"
        elif probe and probe["executed"]:
            verdict = "PASS" if probe["success"] else "FAIL"
        else:
            verdict = "FAIL"

    # 结果查看 · 生成任务摘要
    # summary 用于页面顶部的统计。final 还要检查未开始和执行中的数量，
    # 避免把临时进度当作最终结果。
    summary = {
        "cases": case_counts,
        "steps": step_counts,
        "conclusion": verdict,
        "case_conclusion": case_verdict,
        "case_scope": "PREPARATION" if task.kind == "LOCATOR_CHECK" else "BUSINESS",
        "final": task.status in TERMINAL and not case_counts["pending"] and not case_counts["running"],
        "observed_at": observed.isoformat() + "Z",
        "queue_wait_ms": milliseconds(task.submitted_at, task.started_at or task.finished_at or observed),
        "queue_wait_final": bool(task.started_at or task.finished_at),
        "task_duration_ms": milliseconds(task.started_at, task.finished_at),
        "task_elapsed_ms": milliseconds(task.started_at, task.finished_at or observed),
        "total_elapsed_ms": milliseconds(task.submitted_at, task.finished_at or observed),
        "step_duration_ms": sum(step.duration_ms or 0 for step in steps),
        "finished_time_basis": "DETECTION"
        if task.status == "INTERRUPTED"
        else "CONFIRMATION"
        if task.finished_at
        else "NOT_FINISHED",
    }
    # 结果查看 · 组织报告明细
    # 每组 cr 和 tc 对应一次执行。用 case_result_id 筛出该次运行的步骤，保留同一用例在不同轮次的独立结果。
    report = {
        "task": task_view(task),
        "summary": summary,
        # 两个并列结论：summary.conclusion 是功能结论，quality.status 是质量结论。
        # 未产生质量结论的任务（改造前创建的）返回 None，不能用 PASS 冒充。
        "quality": {
            "status": task.quality_status,
            "counts": task_counts(task.id),
            "summary": task.quality_summary,
        },
        "probe_result": task.probe_result,
        # 只回状态和必要错误码：指纹、耗时、快照名留在租约里，不铺进结果。
        "data_restore": data_restore_state(task),
        "cases": [
            {
                **public(cr),
                "case_no": tc.case_no,
                "repeat_no": tc.repeat_no if tc.repeat_no is not None else cr.repeat_no,
                "case_run_id": tc.case_run_id,
                "snapshot": tc.snapshot,
                # 将每一步放回所属的用例执行实例。相同的原始用例在不同轮次中各有自己的步骤明细。
                "steps": [
                    {**public(step), "session": (step.snapshot or {}).get("session") or step.session}
                    for step in steps
                    if step.case_result_id == cr.id
                ],
            }
            for cr, tc in pairs
        ],
    }
    db.session.commit()
    return report
# endregion
