"""Run python build.py with python-docx, then python build.py --png with Playwright.
Input: ../chen/schema.json (platform metadata only)."""

from docx import Document
from docx.shared import Pt, Inches, RGBColor
from docx.oxml.ns import qn
from docx.enum.text import WD_UNDERLINE

import json
import sys
from pathlib import Path
from itertools import combinations

P = Path(__file__).resolve().parent
D = json.loads((P.parent / "chen/schema.json").read_text("utf8"))
# The review model folds a task item and its optional result into a single
# execution. Keep the task item ID, which exists even before results arrive.
assert D["case_result"]["fk"]["task_case_id"] == ["task_case", "id", True]
assert D["step_result"]["fk"]["case_result_id"][:2] == ["case_result", "id"]
D["task_case"]["name"] = "用例执行记录"
D["task_case"]["columns"].update(id="执行编号", case_no="执行序号", status="执行状态", duration_ms="执行耗时")
D["step_result"]["columns"].update(execution_id="执行编号", status="步骤状态")
D["step_result"]["fk"]["execution_id"] = ["task_case", "id", False]
D["task"]["columns"]["status"] = "任务状态"
D["test_case_step"]["columns"]["params"] = "操作参数"
D["keyword"]["columns"]["description"] = "功能说明"
spec = """page id name path
element id name locator_type locator_value
keyword code description version
project id name description
test_case id name description enabled
test_case_step id step_no params
task id kind status submitted_at
task_case id case_no status duration_ms
step_result id step_no status error_code"""
cols = {r.split()[0]: r.split()[1:] for r in spec.splitlines()}
pos = {k: (210 + i % 3 * 560, 142 + i // 3 * 410) for i, k in enumerate(cols)}
width, height = 1540, 1104
scale = 4
fk = {k: {} for k in cols}
bg, ink, red = "#f6f2e9", "#193648", "#c74928"
svg = [
    f'<svg xmlns="http://www.w3.org/2000/svg" width="{width * scale}" height="{height * scale}" viewBox="0 0 {width} {height}" font-family="Microsoft YaHei, Noto Sans CJK SC, sans-serif" text-anchor="middle"><rect width="100%" height="100%" fill="{bg}"/>'
]
wires = []
shapes = []
boxes = []
graph = []


def label(x, y, s, size, color=ink, weight=400, under=False):
    shapes.append(
        f'<text x="{x}" y="{y + size * 0.35}" fill="{color}" font-size="{size}" font-weight="{weight}">{s}</text>'
    )
    if under:
        h = size * len(s) * 0.5
        shapes.append(f'<path d="M{x - h} {y + size * 0.54}h{2 * h}" stroke="{color}" stroke-width="1.6"/>')


def line(a, b, color="#9fa9a7"):
    wires.append((a, b, color))


def oval(n, k, x, y, src):
    color = ink
    line(src, (x, y), "#a3adaa")
    boxes.append((x, y, 75, 25))
    fill = "#fffcf6"
    shapes.append(
        f'<ellipse cx="{x}" cy="{y}" rx="75" ry="25" fill="{fill}" stroke="{color}" stroke-width="2.4"/>'
    )
    s = D[n]["columns"][k]
    label(x, y, s, min(21, 126 / len(s)), color, 400, k == cols[n][0])


for n, (x, y) in pos.items():
    boxes.append((x, y, 88, 32))
    shapes.append(
        f'<rect x="{x - 88}" y="{y - 32}" width="176" height="64" rx="2" fill="#fffcf6" stroke="{ink}" stroke-width="2.7"/>'
    )
    label(x, y, D[n]["name"], 24 if n == "task_case" else 26, ink, 700)
    for i, k in enumerate(cols[n]):
        dx = 1 if i % 2 else -1
        dy = -1 if i < 2 else 1
        oval(n, k, x + dx * 105, y + dy * 92, (x + dx * 52, y + dy * 32))


def link(child, key):
    parent, pk, unique = D[child]["fk"][key]
    assert pk == cols[parent][0] and key not in fk[child]
    fk[child][key] = parent
    return parent, "1" if unique else "N"


def relation(child, key, verb, points=None, where=0):
    a, count = link(child, key)
    b = child
    counts = "1" + count
    graph.append((a, b))
    x, y = pos[a]
    u, v = pos[b]
    if points is None:
        assert x == u or y == v
        dx = (u > x) - (u < x)
        dy = (v > y) - (v < y)
        points = [(x + dx * 88, y + dy * 32), (u - dx * 88, v - dy * 32)]
    for p, (cx, cy) in [(points[0], (x, y)), (points[-1], (u, v))]:
        assert max(abs(p[0] - cx) / 88, abs(p[1] - cy) / 32) == 1
    for p, q in zip(points, points[1:]):
        line(p, q)
    (x, y), (u, v) = points[where : where + 2]
    cx = (x + u) / 2
    cy = (y + v) / 2
    dx = (u > x) - (u < x)
    dy = (v > y) - (v < y)
    boxes.append((cx, cy, 68, 39))
    shapes.append(
        f'<polygon points="{cx - 68},{cy} {cx},{cy - 39} {cx + 68},{cy} {cx},{cy + 39}" fill="#fbe9df" stroke="{red}" stroke-width="2.6"/>'
    )
    label(cx, cy, verb, 22, red, 700)
    for sign, c in zip([-1, 1], counts):
        X = cx + sign * dx * 105 + abs(dy) * 20
        Y = cy + sign * dy * 72 - abs(dx) * 22
        label(X, Y, c, 24, red, 700)
        boxes.append((X, Y, 10, 12))


relation("page", "project_id", "管理")
relation("element", "page_id", "包含")
relation("test_case", "project_id", "组织")
relation("test_case_step", "case_id", "包含")
relation("test_case_step", "keyword_code", "使用", [(1350, 174), (1350, 520)])
relation("test_case_step", "element_id", "操作", [(770, 174), (770, 411), (1310, 411), (1310, 520)], 1)
relation("task", "project_id", "创建")
relation("task_case", "task_id", "生成")
relation("task_case", "case_id", "产生")
relation("step_result", "execution_id", "包含")


# Reject wire crossings, shared segments and overlaps between unrelated shapes.
def cross(a, b, c):
    return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])


def hit(a, b, c, d):
    return (
        all(max(min(a[i], b[i]), min(c[i], d[i])) <= min(max(a[i], b[i]), max(c[i], d[i])) for i in [0, 1])
        and cross(a, b, c) * cross(a, b, d) <= 0
        and cross(c, d, a) * cross(c, d, b) <= 0
    )


for (a, b, _), (c, d, _) in combinations(wires, 2):
    if hit(a, b, c, d):
        assert {a, b} & {c, d} and (cross(a, b, c) or cross(a, b, d)), (a, b, c, d)
for (x, y, w, h), (u, v, r, s) in combinations(boxes, 2):
    assert abs(x - u) > w + r or abs(y - v) > h + s, (x, y, u, v)
# Reject any wire through an unrelated ellipse, rectangle, diamond or cardinality.
for a, b, _ in wires:
    for x, y, w, h in boxes:
        if any(abs(k - x) <= w and abs(py - y) <= h for k, py in (a, b)):
            continue
        if (x, y) in [((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)] and w == 68:
            continue
        corners = [(x - w, y - h), (x + w, y - h), (x + w, y + h), (x - w, y + h)]
        assert not any(hit(a, b, c, d) for c, d in zip(corners, corners[1:] + corners[:1])), (a, b, x, y)
seen = {"project"}
for _ in pos:
    for a, b in graph:
        if a in seen or b in seen:
            seen.update([a, b])
assert seen == set(pos)
for (x, y), (u, v), c in wires:
    svg.append(f'<path d="M{x} {y}L{u} {v}" stroke="{c}" stroke-width="2.2" fill="none"/>')
(P / "核心ER图.svg").write_text("\n".join(svg + shapes + ["</svg>"]), encoding="utf8")
print(len(pos), len(graph), len(wires), len(cols), sum(map(len, fk.values())))
if "--png" in sys.argv:
    from playwright.sync_api import sync_playwright

    with sync_playwright() as pw:
        b = pw.chromium.launch()
        page = b.new_page(viewport={"width": width * scale, "height": height * scale})
        page.goto((P / "核心ER图.svg").as_uri())
        page.screenshot(path=str(P / "核心ER图.png"))
        b.close()
    sys.exit()
fk["test_case_step"] = {k: fk["test_case_step"][k] for k in ["case_id", "keyword_code", "element_id"]}
doc = Document()
section = doc.sections[0]
section.page_width = Inches(8.27)
section.page_height = Inches(11.69)
section.left_margin = section.right_margin = section.top_margin = section.bottom_margin = Inches(0.87)
for name, size, face in [
    ("Normal", 12, "宋体"),
    ("Title", 18, "微软雅黑"),
    ("Heading 1", 15, "微软雅黑"),
    ("Caption", 10.5, "宋体"),
]:
    st = doc.styles[name]
    st.font.name = "Times New Roman"
    st.font.size = Pt(size)
    st.font.bold = name in ["Title", "Heading 1"]
    st.font.italic = False
    st.font.color.rgb = RGBColor.from_string("000000" if name != "Caption" else "3B4D58")
    fonts = st.element.rPr.rFonts
    for att in list(fonts.attrib):
        if "theme" in att.lower():
            del fonts.attrib[att]
    fonts.set(qn("w:eastAsia"), face)
    fmt = st.paragraph_format
    fmt.space_after = Pt(6)
    fmt.space_before = Pt(0)
    fmt.line_spacing = 1.15
    for border in st.element.xpath("./w:pPr/w:pBdr/w:bottom"):
        border.set(qn("w:val"), "nil")
doc.core_properties.title = "Web 自动化测试平台核心关系模式"
doc.core_properties.author = "GP-WebAutoTest"


def para(style="Normal"):
    p = doc.add_paragraph(style=style)
    p.paragraph_format.keep_together = True
    return p


def entry(n, note):
    t = D[n]
    p = para()
    p.paragraph_format.space_before = Pt(11)
    p.paragraph_format.space_after = Pt(3)
    p.paragraph_format.keep_with_next = True
    p.add_run(t["name"]).bold = True
    p.add_run("（")
    for i, k in enumerate(cols[n][:1] + list(fk[n]) + cols[n][1:]):
        if i:
            p.add_run("，")
        r = p.add_run(t["columns"][k])
        if i == 0:
            r.underline = WD_UNDERLINE.SINGLE
        if k in fk[n]:
            r.underline = WD_UNDERLINE.WAVY
    p.add_run("）")
    for r in p.runs:
        r.font.size = Pt(11.5)
    q = para("Caption")
    q.add_run(note)


groups = [
    (
        "关键字定义",
        [
            ("keyword", "关键字定义可复用的操作，例如点击、输入和断言。"),
        ],
    ),
    (
        "页面元素定位",
        [
            ("project", "测试项目统一管理页面、测试用例和执行任务。"),
            ("page", "项目编号参照测试项目。页面路径用于访问目标页面。"),
            ("element", "页面编号参照页面。定位类型和定位值共同指明如何找到元素。"),
        ],
    ),
    (
        "测试用例与步骤",
        [
            ("test_case", "项目编号参照测试项目。一个用例描述一个可重复执行的测试场景。"),
            ("test_case_step", "步骤按序号执行，每步使用一个关键字。无需定位元素时，元素编号可为空。"),
        ],
    ),
    (
        "执行任务与结果",
        [
            ("task", "项目编号参照测试项目。任务状态反映整次任务的执行进度。"),
            ("task_case", "一条记录对应任务中某条用例的一次执行。执行序号在任务内唯一，耗时以毫秒计。"),
            ("step_result", "执行编号参照用例执行记录。结合步骤序号和错误码，可定位本次执行失败的步骤。"),
        ],
    ),
]
assert sorted(n for _, items in groups for n, _ in items) == sorted(cols)
doc.add_heading("Web 自动化测试平台核心关系模式", 0)
p = para("Caption")
p.add_run("实下划线").underline = WD_UNDERLINE.SINGLE
p.add_run("表示主键，")
p.add_run("波浪下划线").underline = WD_UNDERLINE.WAVY
p.add_run("表示外键。图中每个实体对应一个关系模式，联系由外键表示。")
for title, items in groups:
    h = doc.add_heading(title, 1)
    h.paragraph_format.space_before = Pt(14)
    h.paragraph_format.space_after = Pt(0)
    for n, note in items:
        entry(n, note)

doc.save(P / "核心关系模式.docx")
check = Document(P / "核心关系模式.docx")
for n, attrs in cols.items():
    name = D[n]["name"]
    (paragraph,) = [p for p in check.paragraphs if p.text.startswith(name + "（")]
    fields = attrs[:1] + list(fk[n]) + attrs[1:]
    assert paragraph.text == name + "（" + "，".join(D[n]["columns"][k] for k in fields) + "）"
    for i, k in enumerate(fields):
        r = paragraph.runs[2 + 2 * i]
        assert r.underline == (WD_UNDERLINE.SINGLE if i == 0 else WD_UNDERLINE.WAVY if k in fk[n] else None)
