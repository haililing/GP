"""测试平台（gp_webautotest）全量 ER 图 —— Chen 记法，单图。

39 个实体、59 条联系，全部落在一张图上：
  · 实线 = 物理外键（86 条外键里去掉质量模块后的 55 条，合并同源同宿）
  · 虚线 = 逻辑关联（快照 / Worker 心跳 / 全局执行参数，库里没有外键）

布局：Fruchterman-Reingold 力导向 + 矩形分离，联系菱形沿线滑动避让。
坐标不手摆，39 个实体没有手摆的可能。

用法：
  .venv\\Scripts\\python.exe docs\\er\\build_platform_er.py
  .venv\\Scripts\\python.exe docs\\er\\build_platform_er.py --png
"""

from __future__ import annotations

import math
import os
import random
import sys
from dataclasses import dataclass, field

BG = "#F2F0E4"
INK = "#1F3864"
ACC = "#C0501E"
ACC_FILL = "#FBE4DC"
LINE = "#9C9C93"
DASH = "#8C8C84"
FONT = "Microsoft YaHei, Segoe UI, sans-serif"

HERE = os.path.dirname(os.path.abspath(__file__))

# ---------------------------------------------------------------------
# 实体：name, 中文名, 表名, 主键属性
# ---------------------------------------------------------------------
UNITS: list[tuple[str, str, str, str]] = [
    # 身份与权限
    ("role", "角色", "role", "角色编码"),
    ("user", "用户", "user", "用户ID"),
    ("auth_session", "登录会话", "auth_session", "会话ID"),
    ("project_member", "项目成员", "project_member", "成员ID"),
    # 项目与配置
    ("project", "项目", "project", "项目ID"),
    ("environment_config", "环境配置", "environment_config", "配置ID"),
    ("project_profile", "项目档案", "project_profile", "档案ID"),
    ("term", "术语", "term", "术语ID"),
    ("role_binding", "角色绑定", "role_binding", "绑定ID"),
    ("secret_config", "凭据", "secret_config", "凭据ID"),
    ("fixture", "准备模板", "fixture", "模板ID"),
    ("platform_execution_config", "执行参数", "platform_execution_config", "参数ID"),
    # 被测对象建模
    ("page", "页面", "page", "页面ID"),
    ("page_state", "页面状态", "page_state", "状态ID"),
    ("element", "元素", "element", "元素ID"),
    ("element_locator", "元素定位器", "element_locator", "定位ID"),
    # 用例
    ("keyword", "关键字", "keyword", "关键字编码"),
    ("test_case", "用例", "test_case", "用例ID"),
    ("test_case_step", "用例步骤", "test_case_step", "步骤ID"),
    ("case_version", "用例版本", "case_version", "版本ID"),
    ("case_dependency", "用例依赖", "case_dependency", "依赖ID"),
    ("dataset", "数据集", "dataset", "数据集ID"),
    ("dataset_row", "数据行", "dataset_row", "数据行ID"),
    ("suite", "套件", "suite", "套件ID"),
    ("suite_case", "套件成员", "suite_case", "成员ID"),
    ("step_template", "步骤模板", "step_template", "模板ID"),
    # 执行
    ("task", "任务", "task", "任务ID"),
    ("task_case", "任务用例", "task_case", "任务用例ID"),
    ("case_result", "用例结果", "case_result", "结果ID"),
    ("step_result", "步骤结果", "step_result", "步骤结果ID"),
    ("artifact", "证据", "artifact", "证据ID"),
    # 环境
    ("environment", "环境", "environment", "环境ID"),
    ("environment_lease", "环境租约", "environment_lease", "租约ID"),
    ("snapshot", "快照", "snapshot", "快照ID"),
    # 治理与运维
    ("authz_endpoint", "越权端点", "authz_endpoint", "端点ID"),
    ("regression_schedule", "回归计划", "regression_schedule", "计划ID"),
    ("regression_run", "回归运行", "regression_run", "运行ID"),
    ("worker_status", "Worker状态", "worker_status", "状态ID"),
    ("run_log", "运行日志", "run_log", "日志ID"),
]

# ---------------------------------------------------------------------
# 联系：源, 目标, 源端基数, 目标端基数, 联系名, 是否虚线
# ---------------------------------------------------------------------
EDGES: list[tuple[str, str, str, str, str, bool]] = [
    # 身份与项目
    ("role", "user", "1", "N", "拥有", False),
    ("user", "auth_session", "1", "N", "登录", False),
    ("user", "project", "1", "N", "拥有", False),
    ("project", "project_member", "1", "N", "参与", False),
    ("user", "project_member", "1", "N", "加入", False),
    # 项目配置
    ("project", "environment_config", "1", "1", "配置", False),
    ("project", "project_profile", "1", "1", "建档", False),
    ("project", "term", "1", "N", "定义", False),
    ("project", "role_binding", "1", "N", "绑定", False),
    ("project", "secret_config", "1", "N", "保管", False),
    ("project", "fixture", "1", "N", "准备", False),
    # 建模
    ("project", "page", "1", "N", "包含", False),
    ("page", "element", "1", "N", "包含", False),
    ("element", "element_locator", "1", "N", "定位", False),
    ("project", "page_state", "1", "N", "包含", False),
    ("page", "page_state", "1", "N", "具有", False),
    # 用例
    ("project", "test_case", "1", "N", "包含", False),
    ("test_case", "test_case_step", "1", "N", "包含", False),
    ("keyword", "test_case_step", "1", "N", "使用", False),
    ("element", "test_case_step", "1", "N", "引用", False),
    ("page_state", "test_case_step", "1", "N", "校验", False),
    ("test_case", "case_version", "1", "N", "版本", False),
    ("user", "case_version", "1", "N", "编辑", False),
    ("test_case", "case_dependency", "1", "N", "依赖", False),
    ("project", "dataset", "1", "N", "包含", False),
    ("dataset", "dataset_row", "1", "N", "包含", False),
    ("dataset", "test_case", "1", "N", "驱动", False),
    ("project", "suite", "1", "N", "包含", False),
    ("suite", "suite_case", "1", "N", "包含", False),
    ("test_case", "suite_case", "1", "N", "入套", False),
    ("project", "step_template", "1", "N", "复用", False),
    # 执行
    ("project", "task", "1", "N", "提交", False),
    ("user", "task", "1", "N", "发起", False),
    ("task", "task_case", "1", "N", "选取", False),
    ("test_case", "task_case", "1", "N", "冻结", False),
    ("task_case", "case_result", "1", "1", "产出", False),
    ("task", "case_result", "1", "N", "汇总", False),
    ("case_result", "step_result", "1", "N", "包含", False),
    ("task", "step_result", "1", "N", "记录", False),
    ("step_result", "artifact", "1", "1", "留证", False),
    ("task", "artifact", "1", "N", "产出", False),
    ("project", "artifact", "1", "N", "归档", False),
    # 环境
    ("project", "environment", "1", "N", "配置", False),
    ("environment", "environment_lease", "1", "N", "出租", False),
    ("task", "environment_lease", "1", "N", "占用", False),
    ("snapshot", "environment", "1", "N", "供给", True),
    ("snapshot", "environment_lease", "1", "N", "供给", True),
    # 治理运维
    ("project", "authz_endpoint", "1", "N", "扫描", False),
    ("project", "regression_schedule", "1", "N", "排程", False),
    ("user", "regression_schedule", "1", "N", "创建", False),
    ("task", "regression_schedule", "1", "N", "回指", True),
    ("regression_schedule", "regression_run", "1", "N", "触发", False),
    ("task", "regression_run", "1", "N", "执行", False),
    ("user", "run_log", "1", "N", "操作", False),
    ("task", "run_log", "1", "N", "记录", False),
    ("case_result", "run_log", "1", "N", "记录", False),
    ("step_result", "run_log", "1", "N", "记录", False),
    ("worker_status", "task", "1", "N", "领取", True),
    ("platform_execution_config", "task", "1", "N", "约束", True),
]

BOX_W, BOX_H = 300, 108
ATTR_RX, ATTR_RY = 104, 40
ATTR_DY = -142          # 主键椭圆相对实体中心
CELL_W, CELL_H = 372, 268


@dataclass
class Node:
    key: str
    label: str
    table: str
    pk: str
    x: float = 0.0
    y: float = 0.0

    @property
    def rect(self):
        return (self.x - CELL_W / 2 + 20, self.y + ATTR_DY - ATTR_RY,
                self.x + CELL_W / 2 - 20, self.y + BOX_H / 2 + 10)


# ---------------------------------------------------------------------
# 布局
# ---------------------------------------------------------------------
# ---------------------------------------------------------------------
# 主父关系：每个实体挂在谁下面（决定纵向层次与垂直连线）
# ---------------------------------------------------------------------
PARENT: dict[str, str | None] = {
    "role": None,
    "user": "role",
    "auth_session": "user",
    "project": "user",
    "project_member": "project",
    "environment_config": "project",
    "project_profile": "project",
    "term": "project",
    "role_binding": "project",
    "secret_config": "project",
    "fixture": "project",
    "platform_execution_config": None,
    "page": "project",
    "element": "page",
    "element_locator": "element",
    "page_state": "page",
    "keyword": None,
    "test_case": "project",
    "test_case_step": "test_case",
    "case_version": "test_case",
    "case_dependency": "test_case",
    "dataset": "project",
    "dataset_row": "dataset",
    "suite": "project",
    "suite_case": "suite",
    "step_template": "project",
    "task": "project",
    "task_case": "task",
    "case_result": "task_case",
    "step_result": "case_result",
    "artifact": "task",
    "environment": "project",
    "environment_lease": "environment",
    "snapshot": None,
    "authz_endpoint": "project",
    "regression_schedule": "project",
    "regression_run": "regression_schedule",
    "worker_status": None,
    "run_log": "task",
}

ROOTS = ["role"]

# 这四张是全局配置表：库里没有父外键，挂到 project 那一层、贴着各自的目标实体，
# 免得作为独立子树被推到画布边上、连线横穿全图。
FLOATING: dict[str, tuple[str, int]] = {
    "keyword": ("test_case_step", 1),
    "snapshot": ("environment", -1),
    "worker_status": ("task", 1),
    "platform_execution_config": ("task", -1),
}

NODE_W = 400.0
LEVEL_H = 1320.0


def layout_tree(nodes: list[Node]) -> None:
    """树形层次布局：父在子正上方，同层等距，连线垂直。"""
    children: dict[str, list[str]] = {nd.key: [] for nd in nodes}
    for key, parent in PARENT.items():
        if parent:
            children[parent].append(key)

    width_cache: dict[str, float] = {}

    def subtree_w(key: str) -> float:
        if key in width_cache:
            return width_cache[key]
        kids = children.get(key, [])
        w = NODE_W if not kids else max(NODE_W, sum(subtree_w(k) for k in kids))
        width_cache[key] = w
        return w

    pos: dict[str, tuple[float, float]] = {}

    def place(key: str, left: float, depth: int) -> None:
        w = subtree_w(key)
        pos[key] = (left + w / 2, depth * LEVEL_H)
        cx = left
        for kid in children.get(key, []):
            kw = subtree_w(kid)
            place(kid, cx, depth + 1)
            cx += kw

    cursor = 0.0
    for root in ROOTS:
        place(root, cursor, 0)
        cursor += subtree_w(root) + 460

    for nd in nodes:
        nd.x, nd.y = pos.get(nd.key, (0.0, 0.0))

    # 全局配置表贴到 project 那一层
    idx = {nd.key: nd for nd in nodes}
    for key, (anchor, sign) in FLOATING.items():
        nd = idx[key]
        anc = idx[anchor]
        nd.x = anc.x + sign * 470
        nd.y = LEVEL_H * 2


def spread(nodes: list[Node], min_x: float = 430.0) -> None:
    """同层内若 x 过近，横向推开（次父关系造成的拥挤）。"""
    layers: dict[int, list[Node]] = {}
    for nd in nodes:
        layers.setdefault(int(round(nd.y / LEVEL_H)), []).append(nd)
    for row in layers.values():
        row.sort(key=lambda n: n.x)
        for i in range(1, len(row)):
            gap = row[i].x - row[i - 1].x
            if gap < min_x:
                row[i].x = row[i - 1].x + min_x


def separate(nodes: list[Node], rounds: int = 600) -> None:
    """矩形分离：把重叠的单元推开。"""
    for _ in range(rounds):
        moved = False
        for i in range(len(nodes)):
            a = nodes[i]
            ax0, ay0, ax1, ay1 = a.rect
            for j in range(i + 1, len(nodes)):
                b = nodes[j]
                bx0, by0, bx1, by1 = b.rect
                ox = min(ax1, bx1) - max(ax0, bx0)
                oy = min(ay1, by1) - max(ay0, by0)
                if ox <= 0 or oy <= 0:
                    continue
                moved = True
                pad = 26
                if ox < oy:
                    push = (ox + pad) / 2
                    sign = 1 if a.x >= b.x else -1
                    a.x += sign * push
                    b.x -= sign * push
                else:
                    push = (oy + pad) / 2
                    sign = 1 if a.y >= b.y else -1
                    a.y += sign * push
                    b.y -= sign * push
                ax0, ay0, ax1, ay1 = a.rect
        if not moved:
            break


def normalize(nodes: list[Node], margin: float) -> tuple[float, float]:
    xs0 = min(nd.rect[0] for nd in nodes)
    ys0 = min(nd.rect[1] for nd in nodes)
    xs1 = max(nd.rect[2] for nd in nodes)
    ys1 = max(nd.rect[3] for nd in nodes)
    for nd in nodes:
        nd.x += margin - xs0
        nd.y += margin - ys0
    return (xs1 - xs0 + margin * 2, ys1 - ys0 + margin * 2)


# ---------------------------------------------------------------------
# 联系菱形定位：沿连线滑动，避开实体与已放置的菱形
# ---------------------------------------------------------------------
REL_RX, REL_RY = 118, 62


def rects_overlap(a, b, pad=0.0):
    return not (a[2] + pad < b[0] or b[2] + pad < a[0]
                or a[3] + pad < b[1] or b[3] + pad < a[1])


def place_relations(nodes, edges):
    """每条联系一个菱形，沿线滑动避让实体与已放菱形（直线连接）。"""
    idx = {nd.key: nd for nd in nodes}
    node_rects = [nd.rect for nd in nodes]
    placed = []
    out = []
    for a_key, b_key, ca, cb, label, dashed in edges:
        a, b = idx[a_key], idx[b_key]
        is_tree = PARENT.get(b_key) == a_key
        best = None
        for t in (0.5, 0.44, 0.56, 0.38, 0.62, 0.32, 0.68):
            px = a.x + (b.x - a.x) * t
            py = a.y + (b.y - a.y) * t
            r = (px - REL_RX, py - REL_RY, px + REL_RX, py + REL_RY)
            if any(rects_overlap(r, nr, 10) for nr in node_rects):
                continue
            if any(rects_overlap(r, pr, 8) for pr in placed):
                continue
            best = (px, py, r)
            break
        if best is None:
            px = a.x + (b.x - a.x) * 0.5
            py = a.y + (b.y - a.y) * 0.5
            best = (px, py, (px - REL_RX, py - REL_RY, px + REL_RX, py + REL_RY))
        placed.append(best[2])
        out.append((a, b, ca, cb, label, dashed, is_tree, best[0], best[1]))
    return out


# ---------------------------------------------------------------------
# 渲染
# ---------------------------------------------------------------------
class Svg:
    def __init__(self, w, h):
        self.w, self.h = w, h
        self.parts = []

    def add(self, s):
        self.parts.append(s)

    def line(self, x1, y1, x2, y2, dashed=False, color=LINE, width=1.7):
        d = ' stroke-dasharray="9 7"' if dashed else ""
        self.add(f'<line x1="{x1:.1f}" y1="{y1:.1f}" x2="{x2:.1f}" y2="{y2:.1f}" '
                 f'stroke="{color}" stroke-width="{width}"{d}/>')

    def text(self, x, y, s, size=26, color=INK, weight="400", anchor="middle"):
        self.add(f'<text x="{x:.1f}" y="{y:.1f}" font-family="{FONT}" font-size="{size}" '
                 f'font-weight="{weight}" fill="{color}" text-anchor="{anchor}">{s}</text>')

    def entity(self, nd: Node):
        x, y = nd.x - BOX_W / 2, nd.y - BOX_H / 2
        self.add(f'<rect x="{x:.1f}" y="{y:.1f}" width="{BOX_W}" height="{BOX_H}" rx="4" '
                 f'fill="#FFFFFF" stroke="{INK}" stroke-width="2.6"/>')
        self.text(nd.x, nd.y - 6, nd.label, 30, INK, "700")
        self.text(nd.x, nd.y + 32, nd.table, 16, "#6E6E66")

    def attr(self, nd: Node):
        cy = nd.y + ATTR_DY
        self.add(f'<ellipse cx="{nd.x:.1f}" cy="{cy:.1f}" rx="{ATTR_RX}" ry="{ATTR_RY}" '
                 f'fill="#FFFFFF" stroke="{INK}" stroke-width="2.2"/>')
        self.add(f'<text x="{nd.x:.1f}" y="{cy + 8:.1f}" font-family="{FONT}" font-size="22" '
                 f'fill="{INK}" text-anchor="middle" text-decoration="underline">{nd.pk}</text>')
        self.line(nd.x, cy + ATTR_RY, nd.x, nd.y - BOX_H / 2)

    def rel(self, x, y, label, dashed=False):
        stroke = DASH if dashed else ACC
        pts = f"{x:.1f},{y - REL_RY} {x + REL_RX:.1f},{y} {x:.1f},{y + REL_RY} {x - REL_RX:.1f},{y}"
        fill = "#F4F2EA" if dashed else ACC_FILL
        self.add(f'<polygon points="{pts}" fill="{fill}" stroke="{stroke}" stroke-width="2.4"'
                 f'{" stroke-dasharray=\"7 5\"" if dashed else ""}/>')
        self.text(x, y + 9, label, 24, DASH if dashed else ACC, "600")

    def cardinal(self, x, y, s, dashed=False):
        self.text(x, y, s, 26, DASH if dashed else ACC, "700")

    def svg(self):
        return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{self.w:.0f}" height="{self.h:.0f}" '
                f'viewBox="0 0 {self.w:.0f} {self.h:.0f}">'
                f'<rect width="{self.w:.0f}" height="{self.h:.0f}" fill="{BG}"/>'
                + "".join(self.parts) + "</svg>")


def build():
    nodes = [Node(*u) for u in UNITS]
    layout_tree(nodes)
    spread(nodes)
    normalize(nodes, 300)
    rels = place_relations(nodes, EDGES)

    xs1 = max(nd.rect[2] for nd in nodes)
    ys1 = max(nd.rect[3] for nd in nodes)
    rx1 = max(r[7] + REL_RX for r in rels)
    ry1 = max(r[8] + REL_RY for r in rels)
    w = max(xs1, rx1) + 240
    h = max(ys1, ry1) + 240

    svg = Svg(w, h)
    # 先线：主父深、次父浅（视觉上主干清晰，交叉引用退后）
    for a, b, ca, cb, label, dashed, is_tree, mx, my in rels:
        if dashed:
            color, width = DASH, 1.6
        elif is_tree:
            color, width = LINE, 1.8
        else:
            color, width = "#C6C6BE", 1.2
        svg.line(a.x, a.y, b.x, b.y, dashed=dashed, color=color, width=width)
    # 基数贴在菱形两侧
    for a, b, ca, cb, label, dashed, is_tree, mx, my in rels:
        ddx, ddy = b.x - a.x, b.y - a.y
        dd = math.hypot(ddx, ddy) or 1
        nx, ny = -ddy / dd, ddx / dd
        off = REL_RX + 4
        svg.cardinal(mx + nx * off, my + ny * off + 9, ca, dashed)
        svg.cardinal(mx - nx * off, my - ny * off + 9, cb, dashed)
    for a, b, ca, cb, label, dashed, is_tree, mx, my in rels:
        svg.rel(mx, my, label, dashed)
    for nd in nodes:
        svg.entity(nd)
        svg.attr(nd)
    return svg


def main() -> int:
    svg = build()
    out = os.path.join(HERE, "platform-er.svg")
    with open(out, "w", encoding="utf-8") as fh:
        fh.write(svg.svg())
    print(f"wrote {out}  {svg.w:.0f}x{svg.h:.0f}")

    if "--png" in sys.argv:
        from playwright.sync_api import sync_playwright
        with sync_playwright() as p:
            browser = p.chromium.launch()
            page = browser.new_page(viewport={"width": int(svg.w), "height": int(svg.h)},
                                    device_scale_factor=1)
            with open(out, encoding="utf-8") as fh:
                content = fh.read()
            page.set_content('<html><body style="margin:0">' + content + "</body></html>",
                             wait_until="load")
            page.wait_for_timeout(400)
            png = out.replace(".svg", ".png")
            page.screenshot(path=png, clip={"x": 0, "y": 0, "width": svg.w, "height": svg.h})
            print("png  ", png)
            browser.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
