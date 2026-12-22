"""视觉回归基线管理与截图差异入库服务（visual.py）。

职责概述：
按（项目、页面、镜头标识、视口、浏览器）五元组绑定视觉基线，在页面稳定后截取画面并与最新有效基线比对（结合全局像素差异比例与最大连通块面积双阈值），超阈值时保存实拍与差异高亮图并生成 VISUAL 维度发现。
"""

import hashlib

from flask import current_app
from sqlalchemy import func

from .models import Artifact, VisualBaseline, VisualDiff, db
from .worker.adapters import EvidenceStorage

DEFAULT_CFG = {
    "enabled": True,
    "color_threshold": 0.1,
    "ratio_threshold": 0.001,
    "max_region_px": 400,
    "min_region_px": 12,
    "settle_ms": 800,
    # 冷启动保护：机器刚重启时后端要 JIT、前端要重新编译，数据可能晚到几百毫秒。
    # 不在这里等一次"网络安静"，第一次取镜就会拍到空表格（实测差异 18.5%）。
    "network_idle_ms": 1200,
    "wait_gone": [".el-loading-mask"],
    "mask": [],
}

# 这些关键字结束后页面已经稳定，可以取一次镜头。
SHOT_KEYWORDS = {"OPEN_PAGE"}


def config(inspector_cfg):
    merged = dict(DEFAULT_CFG)
    merged.update({k: v for k, v in ((inspector_cfg or {}).get("visual") or {}).items() if k in DEFAULT_CFG})
    return merged


# 决定哪些截图可以互相比较，防止把不同页面或视口混在一起。
def baseline_key(page_key, shot_name, viewport, browser):
    return f"{page_key}|{shot_name}|{viewport}|{browser}"


def target_key(page_key, viewport, browser):
    return f"visual:{page_key}@{viewport}|{browser}"


def storage():
    return EvidenceStorage(current_app.config["STORAGE_ROOT"])


def _digest(data):
    return hashlib.sha256(data).hexdigest()


def _safe_name(value):
    return hashlib.sha1(value.encode("utf-8")).hexdigest()[:16]


# 尽量减少动画等瞬时变化对比较的干扰，不能替代业务断言。
def stabilize(page, cfg, guard=None):
    """截图前把页面按到静止：等网络安静、回顶、等字体、等两次重绘、等遮罩消失。

    这些不是洁癖：动画没结束会截到半透明态，字体没就绪会用回退字体导致宽度全变，
    加载遮罩没消失会把整页截成灰的，数据晚到会拍到空表格。每一条都对应一次真实的误报。
    """
    idle_ms = int(cfg.get("network_idle_ms") or 0)
    if idle_ms:
        try:
            page.wait_for_load_state("networkidle", timeout=idle_ms)
        except Exception:
            pass
    try:
        page.evaluate("() => { try { window.scrollTo(0, 0); } catch (e) {} }")
        page.evaluate(
            "async () => { await document.fonts.ready;"
            " await new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r))); }"
        )
    except Exception:
        pass
    remaining = int(cfg.get("settle_ms") or 0)
    for selector in cfg.get("wait_gone") or []:
        deadline_ms = remaining
        while deadline_ms > 0:
            if guard:
                guard()
            try:
                if page.locator(selector).filter(visible=True).count() == 0:
                    break
            except Exception:
                break
            page.wait_for_timeout(50)
            deadline_ms -= 50


def _mask_locators(page, cfg):
    masks = [page.locator('input[type="password"]')]
    for selector in cfg.get("mask") or []:
        try:
            masks.append(page.locator(selector))
        except Exception:
            continue
    return masks


def shoot(page, cfg, timeout_ms=5000, shot_name="page", guard=None):
    """取一张稳定截图的字节。不落 Artifact——是否留档由比对结果决定。"""
    stabilize(page, cfg, guard)
    return page.screenshot(
        animations="disabled",
        caret="hide",
        scale="css",
        full_page=False,
        mask=_mask_locators(page, cfg),
        timeout=timeout_ms,
    )


def latest_baseline(project_id, key):
    return db.session.scalar(
        db.select(VisualBaseline)
        .where(
            VisualBaseline.project_id == project_id,
            VisualBaseline.baseline_key == key,
            VisualBaseline.enabled.is_(True),
        )
        .order_by(VisualBaseline.version.desc())
    )


def _save_artifact(task, step_result, relative, data):
    target = storage().target(relative)
    target.write_bytes(data)
    artifact = Artifact(
        project_id=task.project_id,
        task_id=task.id,
        step_result_id=step_result.id if step_result else None,
        relative_path=relative,
        media_type="image/png",
        size_bytes=len(data),
    )
    db.session.add(artifact)
    db.session.flush()
    return artifact


def create_baseline(project_id, task_id, key, data, page_key, viewport, browser, shot_name, approved_by=None):
    from . import visual_diff

    previous = latest_baseline(project_id, key)
    version = (previous.version + 1) if previous else 1
    width, height = visual_diff.image_size(data)
    relative = f"visual/baseline/{project_id}/{_safe_name(key)}-v{version}.png"
    target = storage().target(relative)
    target.write_bytes(data)
    artifact = Artifact(
        project_id=project_id,
        task_id=task_id,
        step_result_id=None,
        relative_path=relative,
        media_type="image/png",
        size_bytes=len(data),
    )
    db.session.add(artifact)
    db.session.flush()
    row = VisualBaseline(
        project_id=project_id,
        baseline_key=key,
        shot_name=shot_name,
        page_key=page_key,
        viewport=viewport,
        browser=browser,
        artifact_id=artifact.id,
        checksum=_digest(data),
        width=width,
        height=height,
        version=version,
        enabled=True,
        approved_by=approved_by,
        approved_at=db.session.scalar(db.select(func.utc_timestamp(6))),
    )
    db.session.add(row)
    db.session.flush()
    return row


def artifact_bytes(artifact_id):
    row = db.session.get(Artifact, artifact_id)
    if row is None:
        return None
    path = storage().resolve(row.relative_path)
    return path.read_bytes() if path.is_file() else None


# 沿这里区分首次建基线、与已有基线比较以及保存差异证据。
def evaluate(page, task, case_result, step_result, page_key, cfg, viewport="1440x900", browser="chromium", guard=None):
    """取镜头、跟基线比对、必要时写 visual_diff 与实拍。

    返回 (findings, stats)。stats.result 说明这一次走的是哪条路：
    HASH_HIT（字节完全一致）/ PIXEL_PASS（逐像素比过但没超阈值）/ DIFF /
    SIZE_CHANGED / BASELINE_CREATED / ERROR。
    没有这组计数，"0 误报"到底是真稳还是根本没比，谁也说不清。
    """
    from . import visual_diff

    shot_name = "page"
    key = baseline_key(page_key, shot_name, viewport, browser)
    data = shoot(
        page,
        cfg,
        timeout_ms=task.snapshot["execution"]["screenshot_timeout_ms"],
        shot_name=shot_name,
        guard=guard,
    )
    checksum = _digest(data)
    baseline = latest_baseline(task.project_id, key)

    if baseline is None:
        create_baseline(task.project_id, task.id, key, data, page_key, viewport, browser, shot_name)
        return [], {"result": "BASELINE_CREATED", "page_key": page_key}

    if baseline.checksum == checksum:
        return [], {"result": "HASH_HIT", "page_key": page_key}

    actual = _save_artifact(
        task, step_result, f"visual/actual/{task.id}/{step_result.id if step_result else 'probe'}.png", data
    )
    width, height = visual_diff.image_size(data)
    if (width, height) != (baseline.width, baseline.height):
        _record(task, case_result, step_result, baseline, actual, None, 0, 0, 0, 0, [], cfg, False, "SIZE_CHANGED")
        return [
            _finding(
                page_key,
                viewport,
                browser,
                "visual.size_changed",
                f"页面尺寸变化：{baseline.width}×{baseline.height} → {width}×{height}",
                {
                    "page_key": page_key,
                    "viewport": viewport,
                    "browser": browser,
                    "baseline_id": baseline.id,
                    "baseline_size": [baseline.width, baseline.height],
                    "actual_size": [width, height],
                    "actual_artifact_id": actual.id,
                },
            )
        ], {"result": "SIZE_CHANGED", "page_key": page_key}

    baseline_pixels = artifact_bytes(baseline.artifact_id)
    if baseline_pixels is None:
        _record(
            task, case_result, step_result, baseline, actual, None, 0, 0, 0, 0, [], cfg, False, "BASELINE_MISSING"
        )
        return [], {"result": "ERROR", "page_key": page_key, "reason": "BASELINE_MISSING"}

    try:
        a = visual_diff.load_rgb_bytes(data)
        b = visual_diff.load_rgb_bytes(baseline_pixels)
    except Exception:
        _record(
            task, case_result, step_result, baseline, actual, None, 0, 0, 0, 0, [], cfg, False, "DECODE_FAILED"
        )
        return [], {"result": "ERROR", "page_key": page_key, "reason": "DECODE_FAILED"}

    result = visual_diff.compare(a, b, float(cfg["color_threshold"]), int(cfg["min_region_px"]))
    ratio = float(result["diff_ratio"])
    if ratio <= float(cfg["ratio_threshold"]) and int(result["max_region_px"]) <= int(cfg["max_region_px"]):
        # 通过：把刚存下的实拍与记录撤掉，不留垃圾。
        _discard(actual)
        return [], {"result": "PIXEL_PASS", "page_key": page_key, "ratio": ratio}

    diff_relative = f"visual/diff/{task.id}/{step_result.id if step_result else 'probe'}.png"
    diff_artifact = _save_artifact(task, step_result, diff_relative, visual_diff.render_png(a, result["mask"]))
    row = _record(
        task,
        case_result,
        step_result,
        baseline,
        actual,
        diff_artifact,
        result["pixel_total"],
        result["pixel_diff"],
        ratio,
        result["max_region_px"],
        result["regions"],
        cfg,
        False,
        "OVER_THRESHOLD",
    )
    return [
        _finding(
            page_key,
            viewport,
            browser,
            "visual.pixel_diff",
            f"{page_key} 视觉变化 {ratio:.3%}，{len(result['regions'])} 处差异",
            {
                "page_key": page_key,
                "viewport": viewport,
                "browser": browser,
                "visual_diff_id": row.id,
                "baseline_id": baseline.id,
                "actual_artifact_id": actual.id,
                "diff_artifact_id": diff_artifact.id,
                "diff_ratio": ratio,
                "pixel_diff": result["pixel_diff"],
                "regions": result["regions"][:10],
            },
        )
    ], {"result": "DIFF", "page_key": page_key, "ratio": ratio}


def _finding(page_key, viewport, browser, rule_id, title, detail):
    return {
        "dimension": "VISUAL",
        "rule_id": rule_id,
        "severity": "MAJOR",
        "target_key": target_key(page_key, viewport, browser),
        "title": title,
        "detail": detail,
    }


def _record(
    task, case_result, step_result, baseline, actual, diff_artifact,
    total, changed, ratio, max_region, regions, cfg, passed, reason,
):
    row = VisualDiff(
        project_id=task.project_id,
        task_id=task.id,
        case_result_id=case_result.id if case_result else None,
        step_result_id=step_result.id if step_result else None,
        baseline_id=baseline.id if baseline else None,
        actual_artifact_id=actual.id,
        diff_artifact_id=diff_artifact.id if diff_artifact else None,
        pixel_total=total,
        pixel_diff=changed,
        diff_ratio=ratio,
        max_region_px=max_region,
        regions=regions[:20],
        threshold=float(cfg["ratio_threshold"]),
        passed=passed,
        reason=reason,
    )
    db.session.add(row)
    db.session.flush()
    return row


def _discard(artifact):
    """撤回一次已写入但最终不需要的实拍：文件与记录一起删，不留孤儿。"""
    try:
        path = storage().resolve(artifact.relative_path)
        path.unlink(missing_ok=True)
    except Exception:
        pass
    db.session.delete(artifact)
    db.session.flush()
