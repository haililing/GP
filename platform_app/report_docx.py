"""Word（.docx）自动化测试验收报告排版与导出模块（report_docx.py）。

职责概述：
直接复用 reporting.task_report() 的持久化统计数据（只读不重算，确保与网页结果页完全一致），
利用 python-docx 生成包含任务执行摘要、隔离环境数据恢复结论、轮次用例明细表、失败步骤实测对比与原始截图证据、六维 UI 质量发现及性能采样汇总的可打印 Word 报告。
"""

import io
from collections import defaultdict
from datetime import datetime, timezone

from docx import Document
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.image.exceptions import InvalidImageStreamError, UnexpectedEndOfFileError, UnrecognizedImageError
from docx.oxml.ns import qn
from docx.shared import Inches, Pt, RGBColor

from .errors import AppError
from .models import Artifact, Defect, Finding, PerfSample, Project, RunLog, Task, VisualDiff, db
from .security import safe_file

FONT = "微软雅黑"
DIMENSION_NAME = {
    "FUNCTIONAL": "功能",
    "VISUAL": "视觉",
    "LAYOUT": "布局",
    "A11Y": "可访问性",
    "PERF": "性能",
    "RUNTIME": "运行时",
}
STATUS_NAME = {"NEW": "新增", "EXISTING": "存量", "FIXED": "已修复"}
CASE_STATUS_NAME = {
    "PASS": "通过",
    "FAIL": "失败",
    "SKIPPED": "跳过",
    "INTERRUPTED": "中断",
    "PENDING": "待完成",
    "RUNNING": "执行中",
}
SEVERITY_NAME = {"BLOCKER": "阻断", "MAJOR": "严重", "MINOR": "次要", "INFO": "提示"}
DEFECT_STATE = {
    "NEW": "待确认",
    "CONFIRMED": "已确认",
    "FIXING": "修复中",
    "FIXED": "待验证",
    "VERIFIED": "已验证",
    "CLOSED": "已关闭",
    "REJECTED": "已驳回",
}
QUALITY_NAME = {"PASS": "通过", "WARN": "警告", "FAIL": "不通过", "SKIPPING": "跳过"}
DATA_RESTORE_NAME = {
    "PENDING": "等待恢复完成",
    "RESTORED": "已恢复",
    "FAILED": "恢复失败",
    "NOT_RUN": "未执行恢复",
}


# region Word 样式、表格与统计格式
def _font(run, size=None, bold=None, color=None):
    run.font.name = FONT
    rPr = run._element.get_or_add_rPr()
    rFonts = rPr.get_or_add_rFonts()
    rFonts.set(qn("w:eastAsia"), FONT)
    if size:
        run.font.size = Pt(size)
    if bold is not None:
        run.font.bold = bold
    if color:
        run.font.color.rgb = RGBColor.from_string(color)


def _para(doc, text, size=10, bold=False, color=None, align=None, space_after=4):
    paragraph = doc.add_paragraph()
    if align:
        paragraph.alignment = align
    paragraph.paragraph_format.space_after = Pt(space_after)
    _font(paragraph.add_run(text), size, bold, color)
    return paragraph


def _heading(doc, text, level=1):
    heading = doc.add_heading(level=level)
    _font(heading.add_run(text), 14 if level == 1 else 11.5, True, "1F1B33")
    return heading


# 标题与数据行分开传入，多个章节可以复用相同的列布局和字体处理。
def _table(doc, headers, rows, widths=None):
    table = doc.add_table(rows=1, cols=len(headers))
    table.style = "Table Grid"
    table.alignment = WD_TABLE_ALIGNMENT.CENTER
    for index, title in enumerate(headers):
        cell = table.rows[0].cells[index]
        cell.text = ""
        _font(cell.paragraphs[0].add_run(title), 9.5, True)
    for row in rows:
        cells = table.add_row().cells
        for index, value in enumerate(row):
            cells[index].text = ""
            _font(cells[index].paragraphs[0].add_run(str(value)), 9)
    if widths:
        for row in table.rows:
            for index, width in enumerate(widths):
                row.cells[index].width = width
    return table


def _time(value):
    if value is None:
        return "—"
    if isinstance(value, str):
        return value.replace("T", " ")[:19]
    return value.strftime("%Y-%m-%d %H:%M:%S")


def _duration(value):
    return f"{value} ms" if value is not None else "—"


def _rate(value):
    return f"{value:.1%}" if value is not None else "—"


def _round_label(case):
    repeat = case.get("repeat_no")
    return f"第 {repeat} 轮" if repeat is not None else "—"
# endregion


# region 结果查看 · 失败步骤与历史截图
# 报告只引用本次任务的历史产物。缺图时仍应保留失败原因和文字证据。
# 失败步骤引用产物编号，需要先取得对应的图片才能插入文档。
def _screenshot(doc, result, task_id):
    artifact_id = result.get("artifact_id")
    if artifact_id:
        artifact = db.session.get(Artifact, artifact_id)
        _para(doc, f"截图证据 #{artifact_id}", 9)
        if artifact is not None and artifact.task_id == task_id:
            try:
                doc.add_picture(str(safe_file(artifact.relative_path)), width=Inches(5.7))
                return
            except (
                AppError,
                OSError,
                InvalidImageStreamError,
                UnexpectedEndOfFileError,
                UnrecognizedImageError,
            ):
                pass
        _para(doc, "当前无法读取截图文件，请按任务与证据编号核对。", 9)
    elif result.get("screenshot_status"):
        _para(doc, f"截图 {result['screenshot_status']}　{result.get('screenshot_reason') or ''}", 9)


# 按失败步骤组织异常原因与证据，帮助读者从总体结论追溯到具体动作。
def _failed_steps(doc, report):
    _heading(doc, "二、功能失败与证据")
    task = report["task"]
    failed = [
        (case, step)
        for case in report["cases"]
        for step in case["steps"]
        if step["status"] in ("FAIL", "INTERRUPTED")
    ]
    with_failed_steps = {case["id"] for case, _ in failed}
    failures = [
        case
        for case in report["cases"]
        if case["status"] in ("FAIL", "INTERRUPTED") and case["id"] not in with_failed_steps
    ]
    for case in failures:
        _para(
            doc,
            f"{_round_label(case)} · {case['case_name']}　{case.get('error_code') or case['status']}　{case.get('message') or '—'}",
            9,
        )

    probe = report.get("probe_result")
    if probe and not probe.get("success"):
        _para(doc, f"定位诊断　{probe.get('message') or '未通过'}　{probe.get('current_url') or ''}", 9)
        _screenshot(doc, probe, task["id"])
    elif not failed and not failures:
        _para(doc, task.get("message") or task.get("error_code") or "本次没有记录到失败或中断步骤。", 9)

    step_ids = [step["id"] for _, step in failed]
    logs = defaultdict(list)
    if step_ids:
        for log in db.session.scalars(
            db.select(RunLog)
            .where(RunLog.task_id == task["id"], RunLog.step_result_id.in_(step_ids))
            .order_by(RunLog.id)
        ):
            logs[log.step_result_id].append(log)
    for case, step in failed:
        _para(
            doc,
            f"{_round_label(case)} · {case['case_name']} · 第 {step['step_no']} 步 {step['keyword_code']}",
            10,
            True,
        )
        _para(doc, f"{step.get('error_code') or step['status']}　{step.get('message') or '—'}", 9)
        evidence = step.get("evidence") or {}
        comparison = evidence.get("assertion") or evidence.get("wait") or {}
        if comparison:
            _para(doc, f"预期 {comparison.get('expected')}　实测 {comparison.get('actual')}", 9)
        step_logs = logs[step["id"]]
        _para(
            doc,
            f"URL {step.get('current_url') or '—'}　步骤结果 #{step['id']} · 日志 {len(step_logs)} 条",
            9,
        )
        for log in step_logs[-3:]:
            _para(doc, f"{log.level} {log.event}：{log.message[:240]}", 8)
        _screenshot(doc, step, task["id"])
# endregion


# region 结果查看 · 组装 Word 测试报告
# 导出复用结果页的统计逻辑，格式化阶段只负责组织章节、表格和截图。
# 从任务报告数据生成可下载的文档。业务结论、质量门禁和数据恢复回答三个不同问题。
def build(task_id):
    """返回 docx 的字节串。调用方负责设置 Content-Type 与文件名。"""
    from .reporting import task_report

    task = db.session.get(Task, task_id)
    project = db.session.get(Project, task.project_id)

    # task_report 与网页结果页共用同一个统计入口。报告只负责排版，
    # 不能另写一套不同的通过率公式。
    report = task_report(task)
    summary = report.get("summary") or {}
    quality = report.get("quality") or {}
    counts = quality.get("counts") or {}

    doc = Document()
    style = doc.styles["Normal"]
    style.font.name = FONT
    style.font.size = Pt(10)
    style.element.rPr.rFonts.set(qn("w:eastAsia"), FONT)

    _para(doc, f"{project.name} · UI 自动化验收报告", 20, True, "1F1B33", WD_ALIGN_PARAGRAPH.CENTER, 6)
    _para(
        doc,
        f"任务 #{task.id}　运行标识 {task.run_id or '—'}　生成时间 {_time(datetime.now(timezone.utc))} (UTC)",
        9,
        False,
        "6A6277",
        WD_ALIGN_PARAGRAPH.CENTER,
        14,
    )

    # 从任务快照读取当时的浏览器策略。
    # 今天切换为 Firefox 不应把昨天的 Chromium 报告也改掉。
    execution_config = (task.snapshot or {}).get("execution") or {}
    if execution_config.get("browser"):
        mode = "无头" if execution_config.get("headless", True) else "有头"
        target = (task.matrix or {}).get("environment_code")
        environment = f"　执行环境：{target}" if target else ""
        _para(doc, f"执行浏览器：{execution_config['browser']}（{mode}）{environment}", 10)

    # functional 来自用例执行结果，quality_status 来自质量门禁。
    # 用两行分别展示可以解释为什么两者会不同。
    functional = summary.get("conclusion") or "—"
    quality_status = quality.get("status") or "—"
    _heading(doc, "一、结论")
    _table(
        doc,
        ["结论类型", "判定", "依据"],
        [
            [
                "执行结论",
                functional,
                f"用例 {summary.get('cases', {}).get('pass', 0)}/{summary.get('cases', {}).get('total', 0)} 通过",
            ],
            [
                "质量结论",
                QUALITY_NAME.get(quality_status, quality_status),
                "；".join((quality.get("summary") or {}).get("reasons") or [])
                or ("无阻断项" if quality.get("status") else "本次未记录质量结论"),
            ],
        ],
    )
    _para(
        doc,
        "执行结论依据用例和步骤结果，质量结论依据同一任务的质量检查。",
        8.5,
        False,
        "6A6277",
        space_after=8,
    )

    # data_restore 指向环境恢复记录。历史任务可能没有这段信息，
    # 所以先兼容缺失值再查中文文案。
    restore_status = (report.get("data_restore") or {}).get("status")
    # 只在识别到恢复状态时显示该项，历史任务缺少记录时不推测结果。
    if restore_status in DATA_RESTORE_NAME:
        _para(doc, f"数据恢复：{DATA_RESTORE_NAME[restore_status]}", 9, bold=True)

    case_stats = summary["cases"]

    # planned 反映计划执行的规模。遇到取消、失败或跳过时，不能只统计通过的用例。
    planned = report["task"]["progress"]["cases_total"] if task.status == "CREATED" else case_stats["total"]
    _para(
        doc,
        f"计划 {planned}　通过 {case_stats['pass']}　失败 {case_stats['fail']}　"
        f"跳过 {case_stats['skipped']}　中断 {case_stats['interrupted']}　"
        f"通过率 {_rate(case_stats['pass_rate'])}　失败率 {_rate(case_stats['fail_rate'])}",
        9,
    )
    queue_wait = _duration(summary["queue_wait_ms"])
    # 等待 Worker 的排队时间和真正执行任务的时间分别展示，避免把排队慢归因于浏览器动作。
    if summary["queue_wait_ms"] is not None and not summary["queue_wait_final"]:
        queue_wait += "（累计）"

    # 排队时间、任务经过的实际时间、所有步骤时长之和分别计算。启动浏览器和收尾也会占用时间。
    execution = _duration(summary["task_duration_ms"])
    if summary["task_duration_ms"] is None and summary["task_elapsed_ms"] is not None:
        execution = _duration(summary["task_elapsed_ms"]) + "（进行中）"
    _para(
        doc,
        f"排队 {queue_wait}　任务执行 {execution}　步骤累计 {_duration(summary['step_duration_ms'])}",
        9,
    )
    if report["cases"] and task.kind != "LOCATOR_CHECK":
        _heading(doc, "用例执行明细", level=2)

        # 同一用例可能重复多轮，先按轮次组织，才能让读者看出失败发生在哪一次执行。
        cases_by_round = sorted(
            report["cases"],
            key=lambda case: (case["repeat_no"] is None, case["repeat_no"] or 0, case["case_no"]),
        )
        _table(
            doc,
            ["轮次", "用例", "结果", "耗时"],
            [
                (
                    _round_label(case),
                    case["case_name"],
                    CASE_STATUS_NAME.get(case["status"], case["status"]),
                    _duration(case.get("duration_ms")),
                )
                for case in cases_by_round
            ],
        )
    _failed_steps(doc, report)

    _heading(doc, "三、六维质量")

    # 按质量维度拆分数量，帮助区分历史存量和本次新增，不能把问题总数直接解释成新增数。
    dimension_rows = []
    for name, bucket in (counts.get("by_dimension") or {}).items():
        dimension_rows.append(
            [
                DIMENSION_NAME.get(name, name),
                bucket.get("NEW", 0),
                bucket.get("EXISTING", 0),
                bucket.get("FIXED", 0),
                bucket.get("total", 0),
            ]
        )
    if dimension_rows:
        _table(doc, ["维度", "新增", "存量", "已修复", "合计"], dimension_rows)
    else:
        _para(doc, "本次运行没有产出质量发现。", 9)

    _heading(doc, "四、发现明细")
    findings = db.session.scalars(
        db.select(Finding).where(Finding.task_id == task_id).order_by(Finding.dimension, Finding.id)
    ).all()
    if findings:
        rows = [
            [
                DIMENSION_NAME.get(row.dimension, row.dimension),
                row.rule_id,
                SEVERITY_NAME.get(row.severity, row.severity),
                STATUS_NAME.get(row.status, row.status),
                row.occurrences or 1,
                row.title[:60],
            ]
            for row in findings
        ]
        _table(doc, ["维度", "规则", "严重级", "状态", "次数", "现象"], rows)
    else:
        _para(doc, "无。", 9)

    _heading(doc, "五、视觉比对")
    diffs = db.session.scalars(
        db.select(VisualDiff).where(VisualDiff.task_id == task_id).order_by(VisualDiff.id)
    ).all()
    if diffs:
        _table(
            doc,
            ["基线", "差异比例", "差异像素", "最大区域(px)", "结论"],
            [
                [
                    f"#{row.baseline_id}",
                    f"{round((row.diff_ratio or 0) * 100, 3)}%",
                    row.pixel_diff,
                    row.max_region_px,
                    "超过阈值" if row.reason == "OVER_THRESHOLD" else row.reason,
                ]
                for row in diffs
            ],
        )
    else:
        _para(doc, "本次没有视觉差异记录。", 9)

    _heading(doc, "六、缺陷关联")
    linked = db.session.scalars(
        db.select(Defect)
        .join(Finding, Finding.defect_id == Defect.id)
        .where(Finding.task_id == task_id)
        .order_by(Defect.id)
    ).all()
    if linked:
        _table(
            doc,
            ["编号", "标题", "严重级", "状态", "验证任务"],
            [
                [
                    row.code,
                    row.title[:50],
                    SEVERITY_NAME.get(row.severity, row.severity),
                    DEFECT_STATE.get(row.status, row.status),
                    f"#{row.verified_task_id}" if row.verified_task_id else "—",
                ]
                for row in linked
            ],
        )
    else:
        _para(doc, "本次发现尚未立项为缺陷。", 9)

    _heading(doc, "七、性能与环境")
    samples = db.session.scalars(
        db.select(PerfSample).where(PerfSample.task_id == task_id).order_by(PerfSample.id)
    ).all()
    if samples:
        _table(
            doc,
            ["页面", "视口", "FCP(ms)", "LCP(ms)", "DOM(ms)", "请求数", "传输(KB)"],
            [
                [
                    row.page_key,
                    row.viewport,
                    round(row.fcp_ms or 0),
                    round(row.lcp_ms or 0),
                    round(row.dom_ms or 0),
                    row.request_count or 0,
                    round((row.transfer_bytes or 0) / 1024),
                ]
                for row in samples
            ],
        )
    else:
        _para(doc, "本次运行没有采集到性能样本。", 9)
    end_label = "中断检测时间" if summary["finished_time_basis"] == "DETECTION" else "结束"
    _para(
        doc,
        f"任务开始 {_time(task.started_at)}，{end_label} {_time(task.finished_at)}。",
        8.5,
        False,
        "6A6277",
        space_after=10,
    )

    _para(
        doc,
        "本报告由序测（GP-WebAutoTest）自动生成。数字与平台页面同源，未做任何人工修改。",
        8,
        False,
        "8A8199",
        WD_ALIGN_PARAGRAPH.CENTER,
    )

    buffer = io.BytesIO()
    doc.save(buffer)
    return buffer.getvalue()
# endregion
