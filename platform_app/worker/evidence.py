from flask import current_app

from platform_app.models import Artifact, db
from platform_app.security import safe_url
from .adapters import EvidenceStorage, LocatorAdapter


def capture(page, task, step_result, case_snapshot):
    if page is None or page.is_closed() or not page.context.browser.is_connected():
        return "UNAVAILABLE", "没有可用页面或浏览器已关闭", None
    relative = f"screenshots/{task.id}/{step_result.id if step_result else 'probe'}.png"
    target = None
    masks = [page.locator('input[type="password"]')]
    try:
        adapter = LocatorAdapter(page)
        for element in task.snapshot.get("sensitive_elements", []):
            locator = adapter.locate(element)
            locator.count()
            masks.append(locator)
        for step in case_snapshot["steps"]:
            elements = [step.get("element")]
            for state in [step.get("precondition"), step.get("expected_state")]:
                if state:
                    elements.extend(cond.get("element") for cond in state["rule"]["conditions"])
            for el in elements:
                if el and el.get("sensitive"):
                    locator = adapter.locate(el)
                    locator.count()  # Invalid masking locators prevent saving.
                    masks.append(locator)
        # Screenshot text never includes a URL with query credentials from a browser chrome bar.
    except Exception:
        return "UNAVAILABLE", "敏感元素无法安全遮罩，未保存截图", None
    try:
        target = EvidenceStorage(current_app.config["STORAGE_ROOT"]).target(relative)
        page.screenshot(
            path=str(target),
            mask=masks,
            timeout=task.snapshot["execution"]["screenshot_timeout_ms"],
            full_page=False,
        )
        artifact = Artifact(
            project_id=task.project_id,
            task_id=task.id,
            step_result_id=step_result.id if step_result else None,
            relative_path=relative,
            size_bytes=target.stat().st_size,
        )
        db.session.add(artifact)
        db.session.flush()
        return "CAPTURED", None, artifact.id
    except Exception:
        if target:
            try:
                target.unlink(missing_ok=True)
            except OSError:
                pass
        return "FAILED", "截图采集失败，原始业务异常已保留", None


def current_url(page):
    try:
        return safe_url(page.url)
    except Exception:
        return None
