"""截图逐像素 YIQ 色差比对与分块连通域聚类算法模块（visual_diff.py）。

职责概述：
计算基线图与实拍图的 YIQ 加权色彩空间距离掩码，基于网格连通域广度优先搜索（BFS）聚合差异外接矩形区域，返回全局差异像素占比、最大连通块面积及差异高亮 PNG 图像。
"""

import io

import numpy as np
from PIL import Image

MAX_YIQ_DELTA = 35215.0
DEFAULT_THRESHOLD = 0.1
DEFAULT_MIN_REGION_PX = 12


def load_rgb(path):
    with Image.open(path) as image:
        return np.asarray(image.convert("RGB"), dtype=np.int16)


def load_rgb_bytes(data):
    with Image.open(io.BytesIO(data)) as image:
        return np.asarray(image.convert("RGB"), dtype=np.int16)


def _yiq(pixels):
    r, g, b = pixels[..., 0], pixels[..., 1], pixels[..., 2]
    y = 0.29889531 * r + 0.58662247 * g + 0.11448223 * b
    i = 0.59597799 * r - 0.27417610 * g - 0.32180189 * b
    q = 0.21147017 * r - 0.52261711 * g + 0.31114694 * b
    return y, i, q


def delta(a, b):
    ay, ai, aq = _yiq(a)
    by, bi, bq = _yiq(b)
    return 0.5053 * (ay - by) ** 2 + 0.299 * (ai - bi) ** 2 + 0.1957 * (aq - bq) ** 2


# 输出逐像素差异标记，后续区域统计和差异图都使用这些标记。
def diff_mask(a, b, threshold=DEFAULT_THRESHOLD):
    """返回布尔掩码；两张图尺寸必须一致（不一致由调用方先判 size_changed）。"""
    if a.shape != b.shape:
        raise ValueError("size mismatch")
    return delta(a, b) > MAX_YIQ_DELTA * threshold * threshold


def _block_any(mask, block):
    height, width = mask.shape
    rows, cols = (height + block - 1) // block, (width + block - 1) // block
    coarse = np.zeros((rows, cols), dtype=bool)
    for dy in range(block):
        for dx in range(block):
            piece = mask[dy::block, dx::block]
            if piece.size:
                coarse[: piece.shape[0], : piece.shape[1]] |= piece
    return coarse


# 把零散像素聚合成区域，让报告可以指出变化集中在哪里。
def regions(mask, block=4, min_px=DEFAULT_MIN_REGION_PX, limit=20):
    """连通域：先缩小到网格找块，再回到原图精确计数与定位。"""
    coarse = _block_any(mask, block)
    rows, cols = coarse.shape
    seen = np.zeros_like(coarse)
    found = []
    for start_y in range(rows):
        for start_x in range(cols):
            if not coarse[start_y, start_x] or seen[start_y, start_x]:
                continue
            stack = [(start_y, start_x)]
            seen[start_y, start_x] = True
            box = [start_y, start_x, start_y, start_x]
            while stack:
                y, x = stack.pop()
                box[0], box[1] = min(box[0], y), min(box[1], x)
                box[2], box[3] = max(box[2], y), max(box[3], x)
                for ny, nx in ((y - 1, x), (y + 1, x), (y, x - 1), (y, x + 1)):
                    if 0 <= ny < rows and 0 <= nx < cols and coarse[ny, nx] and not seen[ny, nx]:
                        seen[ny, nx] = True
                        stack.append((ny, nx))
            y0, x0 = box[0] * block, box[1] * block
            y1 = min(mask.shape[0], (box[2] + 1) * block)
            x1 = min(mask.shape[1], (box[3] + 1) * block)
            patch = mask[y0:y1, x0:x1]
            count = int(patch.sum())
            if count < min_px:
                continue
            ys, xs = np.nonzero(patch)
            found.append(
                {
                    "x": int(x0 + xs.min()),
                    "y": int(y0 + ys.min()),
                    "w": int(xs.max() - xs.min() + 1),
                    "h": int(ys.max() - ys.min() + 1),
                    "px": count,
                }
            )
    found.sort(key=lambda item: item["px"], reverse=True)
    return found[:limit]


def compare(a, b, threshold=DEFAULT_THRESHOLD, min_region_px=DEFAULT_MIN_REGION_PX):
    """比对两张同尺寸图。返回可直接入库的统计与区域列表。"""
    mask = diff_mask(a, b, threshold)
    total = int(mask.size)
    changed = int(mask.sum())
    found = regions(mask, min_px=min_region_px)
    return {
        "pixel_total": total,
        "pixel_diff": changed,
        "diff_ratio": round(changed / total, 6) if total else 0.0,
        "regions": found,
        "max_region_px": max((item["px"] for item in found), default=0),
        "mask": mask,
    }


def render_diff(actual, mask, dim=0.55):
    """灰底实拍图 + 红色差异：报告里一眼能看出哪里变了。"""
    base = (actual.astype(np.float32) * dim).astype(np.uint8)
    overlay = base.copy()
    overlay[mask] = [255, 0, 0]
    return overlay


def render_png(actual, mask):
    """直接产出 PNG 字节，避免在磁盘上留中间文件。"""
    pixels = render_diff(actual, mask)
    buffer = io.BytesIO()
    Image.fromarray(pixels.astype(np.uint8), mode="RGB").save(buffer, format="PNG")
    return buffer.getvalue()


def image_size(data):
    with Image.open(io.BytesIO(data)) as image:
        return image.size


def save_rgb(path, pixels):
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.fromarray(pixels.astype(np.uint8), mode="RGB").save(path, format="PNG")
