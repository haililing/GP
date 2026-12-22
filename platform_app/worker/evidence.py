"""测试步骤页面截图证据采集与敏感区域遮罩模块（worker/evidence.py）。

职责概述：
1. 采集前有效性守卫（why_not_capturable）：针对当前活动会话页核验浏览器连接状态、排除未导航空白地址（about:blank）与零可见内容帧。
2. 敏感输入自动遮罩（_masks）：在截图前自动定位密码框、登录表单及标记为 sensitive 的业务控件并施加遮罩。
3. 落盘校验与登记（capture）：保存 PNG 文件后可选利用灰度均值与方差过滤纯白异常帧，合格产物写入 Artifact 表并返回凭证编号。
"""

from flask import current_app

from platform_app.models import Artifact, db
from platform_app.security import safe_url
from .adapters import EvidenceStorage, LocatorAdapter

#: 「这一页画出来了吗」。只读，不改页面状态；返回文本长度与可见元素数。
CONTENT_JS = """
() => {
  const body = document.body;
  if (!body) return { text: 0, visible: 0, elements: 0 };
  const text = (body.innerText || '').trim();
  const all = body.getElementsByTagName('*');
  let visible = 0;
  for (const el of all) {
    const rect = el.getBoundingClientRect();
    if (rect.width > 1 && rect.height > 1) visible += 1;
  }
  return { text: text.length, visible: visible, elements: all.length };
}
"""

#: 这些地址说明"页面还没导航"，不是被测系统的样子。
BLANK_URLS = {"", "about:blank", "chrome://newtab/", "chrome://new-tab-page/", "data:,"}

#: 采样越密越慢；1440x900 的整页 1/6 采样足够区分纯白与真实页面。
SAMPLE_LIMIT = 160


# region 结果查看 · 页面就绪与空白截图检测
def settle(page, budget_ms=500):
    """截图前把渲染推一把。

    上限 500ms：被测系统里全是轮询（A 的看护、Vite HMR），等 networkidle 等不到是常态，
    等不到就照拍——这里要的是"别在首帧之前拍"，不是"等网络彻底安静"。
    """
    try:
        page.wait_for_load_state("networkidle", timeout=budget_ms)
    except Exception:
        pass


def page_content(page):
    """读活动页的可见内容判据；页面正在导航时返回 None（读不到 ≠ 空白）。"""
    try:
        return page.evaluate(CONTENT_JS)
    except Exception:
        return None


def why_not_capturable(page):
    """返回"为什么这张页不该拍"，可以拍就返回 None。

    判据只看**执行这一步的那张页**：调用方必须把 Engine 的活动会话页传进来，
    传默认页会把"会话页正常、默认页空白"变成一次静默的白图。
    """
    if page is None:
        return "没有可用页面（步骤没有活动页）"
    try:
        if page.is_closed():
            return "活动页面已关闭，未保存截图"
    except Exception:
        return "活动页面不可读，未保存截图"
    try:
        if not page.context.browser.is_connected():
            return "浏览器已断开，未保存截图"
    except Exception:
        return "浏览器状态不可读，未保存截图"
    url = safe_url(page.url)
    if not url or url.strip().lower() in BLANK_URLS:
        return f"活动页面尚未导航（current_url={url or '空'}），不落空白产物"
    content = page_content(page)
    if content is None:
        return "活动页面正在导航，读不到文档内容，不落空白产物"
    if int(content.get("text") or 0) == 0 and int(content.get("visible") or 0) <= 1:
        return (
            "活动页面没有可见内容（文本 0 字、可见元素 "
            f"{int(content.get('visible') or 0)} 个），不落空白产物"
        )
    return None


def image_stats(path):
    """产物灰度均值/方差。Pillow 缺失或读不出来时返回 None（不阻塞截图）。"""
    try:
        from PIL import Image, ImageStat
    except Exception:
        return None
    try:
        with Image.open(path) as image:
            grey = image.convert("L")
            width, height = grey.size
            factor = max(1, max(width, height) // SAMPLE_LIMIT)
            sample = grey.resize((max(1, width // factor), max(1, height // factor)))
            stat = ImageStat.Stat(sample)
            return {"mean": round(float(stat.mean[0]), 2), "variance": round(float(stat.var[0]), 2)}
    except Exception:
        return None


def blank_product(path):
    """产物是不是"纯白一帧"。返回原因字符串或 None。"""
    stats = image_stats(path)
    if stats is None:
        return None
    if stats["mean"] >= 250.0 and stats["variance"] <= 1.0:
        return f"截图产物为空白帧（均值 {stats['mean']}、方差 {stats['variance']}），已删除未落库"
    return None
# endregion


# region 结果查看 · 敏感字段遮罩、截图与产物登记
# 基于页面与步骤信息找出需要遮盖的区域，避免登录输入进入截图。
def _masks(page, task, case_snapshot):
    # 路径登录可早于资源导入，不能依赖资源库提供账号、密码遮罩。
    masks = [page.locator('input[type="password"]'), page.locator(".login-form input")]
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
    return masks


# 结果查看 · 保存本次截图
# 查看测试结果与报告时，失败截图通过步骤的 artifact_id 关联。采集前先检查活动页并遮罩敏感字段。
# 无法取证和采集失败分别记录，均保留原步骤的断言结论。
def capture(page, task, step_result, case_snapshot):
    """给这一步拍一张证据截图。

    返回 (status, reason, artifact_id)；status 只有四种（契约见 scripts/export_contract.py）：
    CAPTURED 落库成功 / UNAVAILABLE 这张页不该拍或没拍成 / FAILED 写盘或落库失败。
    """
    settle(page)
    reason = why_not_capturable(page)
    if reason:
        return "UNAVAILABLE", reason, None
    relative = f"screenshots/{task.id}/{step_result.id if step_result else 'probe'}.png"
    target = None
    try:
        masks = _masks(page, task, case_snapshot)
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
        blank = blank_product(target)
        if blank:
            target.unlink(missing_ok=True)
            return "UNAVAILABLE", blank, None
        # 只有通过空白图检查的文件才登记产物。文件按相对路径存储，结果记录通过产物编号关联。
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
    """当前地址（去掉查询串与 userinfo）。页面不可读时返回 None，不抛。"""
    try:
        return safe_url(page.url) if page is not None else None
    except Exception:
        return None
# endregion
