"""ER 图生成器（Chen 记法）。

样式对齐老师给的样例：
  背景浅米 / 实体白底深蓝框 / 属性白底椭圆（主键下划线）/
  联系浅橙红菱形橙红描边 / 基数橙红粗体 / 连线浅灰。

用法：
  .venv\\Scripts\\python.exe docs\\er\\build_er.py            # 只出 SVG
  .venv\\Scripts\\python.exe docs\\er\\build_er.py --png      # 再转 PNG
"""

from __future__ import annotations

import os
import sys

BG = "#F2F0E4"
INK = "#1F3864"
ACC = "#C0501E"
ACC_FILL = "#FBE4DC"
LINE = "#BDBDB8"
FONT = "Microsoft YaHei, Segoe UI, sans-serif"

HERE = os.path.dirname(os.path.abspath(__file__))
SVG_DIR = os.path.join(HERE, "svg")


class Canvas:
    def __init__(self, w: int, h: int) -> None:
        self.w = w
        self.h = h
        self.parts: list[str] = []

    # ---- 基础图元 ----
    def line(self, x1, y1, x2, y2, width=1.6, color=LINE) -> None:
        self.parts.append(
            f'<line x1="{x1:.1f}" y1="{y1:.1f}" x2="{x2:.1f}" y2="{y2:.1f}" '
            f'stroke="{color}" stroke-width="{width}"/>'
        )

    def text(self, x, y, s, size=26, color=INK, weight="400", anchor="middle",
             underline=False) -> None:
        deco = ' text-decoration="underline"' if underline else ""
        self.parts.append(
            f'<text x="{x:.1f}" y="{y:.1f}" font-family="{FONT}" font-size="{size}" '
            f'font-weight="{weight}" fill="{color}" text-anchor="{anchor}"{deco}>{s}</text>'
        )

    def entity(self, cx, cy, label, w=210, h=90, fs=31):
        x, y = cx - w / 2, cy - h / 2
        self.parts.append(
            f'<rect x="{x:.1f}" y="{y:.1f}" width="{w}" height="{h}" rx="3" '
            f'fill="#FFFFFF" stroke="{INK}" stroke-width="2.6"/>'
        )
        self.text(cx, cy + fs * 0.35, label, fs, INK, "700")
        return (cx, cy)

    def attr(self, cx, cy, label, pk=False, rx=104, ry=41, fs=23):
        self.parts.append(
            f'<ellipse cx="{cx}" cy="{cy}" rx="{rx}" ry="{ry}" '
            f'fill="#FFFFFF" stroke="{INK}" stroke-width="2.2"/>'
        )
        self.text(cx, cy + fs * 0.35, label, fs, INK, "400", underline=pk)
        return (cx, cy)

    def rel(self, cx, cy, label, rx=118, ry=64, fs=27):
        pts = f"{cx},{cy - ry} {cx + rx},{cy} {cx},{cy + ry} {cx - rx},{cy}"
        self.parts.append(
            f'<polygon points="{pts}" fill="{ACC_FILL}" stroke="{ACC}" stroke-width="2.6"/>'
        )
        self.text(cx, cy + fs * 0.35, label, fs, ACC, "600")
        return (cx, cy)

    def card(self, x, y, s, fs=31):
        self.text(x, y, s, fs, ACC, "700")

    # ---- 组合：实体 + 若干属性（自动连线，形状盖住线头）----
    def entity_with_attrs(self, cx, cy, label, attrs, w=210, h=90):
        for a in attrs:
            self.line(cx, cy, a[0], a[1])
        self.entity(cx, cy, label, w, h)
        for a in attrs:
            self.attr(a[0], a[1], a[2], pk=(len(a) > 3 and a[3]))

    def link(self, p, q, rel_pos, rel_label, cardinal=None, rel_size=(78, 94)):
        """p→q 之间放一个菱形联系，rel_pos 为菱形中心，cardinal 为 (p侧, q侧)。"""
        self.line(p[0], p[1], q[0], q[1])
        self.rel(rel_pos[0], rel_pos[1], rel_label)
        if cardinal:
            # 基数放在实体与菱形之间的连线上方
            mx1, my1 = (p[0] + rel_pos[0]) / 2, (p[1] + rel_pos[1]) / 2
            mx2, my2 = (rel_pos[0] + q[0]) / 2, (rel_pos[1] + q[1]) / 2
            self.card(mx1, my1 - 12, cardinal[0])
            self.card(mx2, my2 - 12, cardinal[1])

    def to_svg(self) -> str:
        head = (
            f'<svg xmlns="http://www.w3.org/2000/svg" width="{self.w}" height="{self.h}" '
            f'viewBox="0 0 {self.w} {self.h}">'
            f'<rect width="{self.w}" height="{self.h}" fill="{BG}"/>'
        )
        return head + "".join(self.parts) + "</svg>"


# =====================================================================
# A-01 设备台账：实验室 — 设备 — 设备类别
# =====================================================================
def build_a01() -> Canvas:
    c = Canvas(1800, 680)

    lab = (320, 340)
    dev = (950, 340)
    cat = (1560, 340)

    # 联系
    c.link(lab, dev, (650, 340), "存放", ("1", "N"))
    c.link(dev, cat, (1270, 340), "归类", ("N", "1"))

    # 实体与属性
    for a in [(180, 165), (450, 165)]:
        c.line(lab[0], lab[1], a[0], a[1])
    c.entity(*lab, "实验室")
    c.attr(180, 165, "实验室ID", pk=True)
    c.attr(450, 165, "实验室名称")

    for a in [(790, 165), (1110, 165), (790, 515), (1110, 515)]:
        c.line(dev[0], dev[1], a[0], a[1])
    c.entity(*dev, "设备")
    c.attr(790, 165, "设备ID", pk=True)
    c.attr(1110, 165, "设备名称")
    c.attr(790, 515, "资产编码")
    c.attr(1110, 515, "设备状态")

    for a in [(1430, 165), (1690, 165)]:
        c.line(cat[0], cat[1], a[0], a[1])
    c.entity(*cat, "设备类别")
    c.attr(1430, 165, "类别ID", pk=True)
    c.attr(1690, 165, "类别名称")

    return c


# =====================================================================
# A-02 借用闭环：用户 — 借用单 — 设备，下挂交接 / 归还验收
# =====================================================================
def build_a02() -> Canvas:
    c = Canvas(1800, 950)

    usr = (250, 360)
    loan = (900, 360)
    dev = (1560, 360)
    hand = (760, 700)
    insp = (1180, 700)

    # 联系
    c.line(*usr, *loan)
    c.rel(560, 360, "申请")
    c.card(430, 335, "1")
    c.card(690, 335, "N")

    c.line(*loan, *dev)
    c.rel(1240, 360, "借用")
    c.card(1080, 335, "N")
    c.card(1400, 335, "1")

    c.line(*loan, *hand)
    c.rel(790, 545, "交付")
    c.card(855, 445, "1")
    c.card(772, 640, "1")

    c.line(*loan, *insp)
    c.rel(1105, 545, "验收")
    c.card(1005, 445, "1")
    c.card(1135, 640, "1")

    # 实体与属性
    for a in [(140, 200), (350, 200)]:
        c.line(usr[0], usr[1], a[0], a[1])
    c.entity(*usr, "用户")
    c.attr(140, 200, "用户ID", pk=True)
    c.attr(350, 200, "姓名")

    for a in [(780, 200), (1020, 200)]:
        c.line(loan[0], loan[1], a[0], a[1])
    c.entity(*loan, "借用单")
    c.attr(780, 200, "借用单号", pk=True)
    c.attr(1020, 200, "借用状态")

    for a in [(1470, 200), (1680, 200)]:
        c.line(dev[0], dev[1], a[0], a[1])
    c.entity(*dev, "设备")
    c.attr(1470, 200, "设备ID", pk=True)
    c.attr(1680, 200, "设备名称")

    for a in [(620, 830), (880, 830)]:
        c.line(hand[0], hand[1], a[0], a[1])
    c.entity(*hand, "交接记录")
    c.attr(620, 830, "交接ID", pk=True)
    c.attr(880, 830, "交付时间")

    for a in [(1120, 835), (1380, 835)]:
        c.line(insp[0], insp[1], a[0], a[1])
    c.entity(*insp, "归还验收")
    c.attr(1120, 835, "验收ID", pk=True)
    c.attr(1380, 835, "验收结果")

    return c


# =====================================================================
# A-03 维修与保养：设备向下分维修线 / 保养线
# =====================================================================
def build_a03() -> Canvas:
    c = Canvas(1800, 900)

    dev = (250, 450)
    order = (820, 190)
    record = (1400, 190)
    plan = (820, 710)
    execu = (1400, 710)

    c.link(dev, order, (540, 320), "报修", ("1", "N"))
    c.link(order, record, (1110, 190), "处理", ("1", "N"))
    c.link(dev, plan, (540, 580), "制定", ("1", "N"))
    c.link(plan, execu, (1110, 710), "执行", ("1", "N"))

    for a in [(200, 300), (200, 610)]:
        c.line(dev[0], dev[1], a[0], a[1])
    c.entity(*dev, "设备")
    c.attr(200, 300, "设备ID", pk=True)
    c.attr(200, 610, "设备名称")

    for a in [(720, 80), (960, 80)]:
        c.line(order[0], order[1], a[0], a[1])
    c.entity(*order, "维修工单")
    c.attr(720, 80, "工单编号", pk=True)
    c.attr(960, 80, "维修状态")

    for a in [(1330, 80), (1570, 80)]:
        c.line(record[0], record[1], a[0], a[1])
    c.entity(*record, "维修记录")
    c.attr(1330, 80, "记录ID", pk=True)
    c.attr(1570, 80, "处理内容")

    for a in [(720, 820), (960, 820)]:
        c.line(plan[0], plan[1], a[0], a[1])
    c.entity(*plan, "保养计划")
    c.attr(720, 820, "计划编号", pk=True)
    c.attr(960, 820, "保养周期")

    for a in [(1330, 825), (1570, 825)]:
        c.line(execu[0], execu[1], a[0], a[1])
    c.entity(*execu, "保养执行")
    c.attr(1330, 825, "执行ID", pk=True)
    c.attr(1570, 825, "执行结果")

    return c


# =====================================================================
# A-04 资产盘点：任务 — 明细 — 设备，明细下挂差异处置
# =====================================================================
def build_a04() -> Canvas:
    c = Canvas(1800, 950)

    dev = (250, 310)
    item = (830, 310)
    task = (1450, 310)
    diff = (830, 680)

    c.link(dev, item, (545, 310), "纳入", ("1", "N"))
    c.link(item, task, (1140, 310), "归属", ("N", "1"))

    c.line(*item, *diff)
    c.rel(830, 500, "发现")
    c.card(862, 405, "1")
    c.card(862, 590, "N")

    for a in [(200, 160), (200, 480)]:
        c.line(dev[0], dev[1], a[0], a[1])
    c.entity(*dev, "设备")
    c.attr(200, 160, "设备ID", pk=True)
    c.attr(200, 480, "设备名称")

    for a in [(730, 160), (960, 160)]:
        c.line(item[0], item[1], a[0], a[1])
    c.entity(*item, "盘点明细")
    c.attr(730, 160, "明细ID", pk=True)
    c.attr(960, 160, "盘点状态")

    for a in [(1370, 160), (1600, 160)]:
        c.line(task[0], task[1], a[0], a[1])
    c.entity(*task, "盘点任务")
    c.attr(1370, 160, "任务编号", pk=True)
    c.attr(1600, 160, "任务状态")

    for a in [(730, 790), (980, 790)]:
        c.line(diff[0], diff[1], a[0], a[1])
    c.entity(*diff, "差异处置")
    c.attr(730, 790, "差异ID", pk=True)
    c.attr(980, 790, "处置结果")

    return c


# =====================================================================
# A-05 设备处置：报废 / 调拨（调拨落地为保管变更）
# =====================================================================
def build_a05() -> Canvas:
    c = Canvas(1800, 900)

    dev = (300, 450)
    scrap = (900, 200)
    transfer = (900, 700)
    custody = (1500, 700)

    c.link(dev, scrap, (600, 320), "报废", ("1", "N"))
    c.link(dev, transfer, (600, 580), "调拨", ("1", "N"))
    c.link(transfer, custody, (1200, 700), "变更", ("1", "N"))

    for a in [(250, 300), (250, 620)]:
        c.line(dev[0], dev[1], a[0], a[1])
    c.entity(*dev, "设备")
    c.attr(250, 300, "设备ID", pk=True)
    c.attr(250, 620, "设备名称")

    for a in [(810, 90), (1050, 90)]:
        c.line(scrap[0], scrap[1], a[0], a[1])
    c.entity(*scrap, "报废单")
    c.attr(810, 90, "报废单号", pk=True)
    c.attr(1050, 90, "报废状态")

    for a in [(810, 810), (1050, 810)]:
        c.line(transfer[0], transfer[1], a[0], a[1])
    c.entity(*transfer, "调拨单")
    c.attr(810, 810, "调拨单号", pk=True)
    c.attr(1050, 810, "调拨状态")

    for a in [(1430, 810), (1660, 810)]:
        c.line(custody[0], custody[1], a[0], a[1])
    c.entity(*custody, "保管变更")
    c.attr(1430, 810, "变更ID", pk=True)
    c.attr(1660, 810, "变更原因")

    return c


# =====================================================================
# B-01 共享预约：机组 — 仪器 — 预约单 — 上机记录
# =====================================================================
def build_b01() -> Canvas:
    c = Canvas(1800, 900)

    group = (250, 280)
    equip = (850, 280)
    resv = (1450, 280)
    usage = (1450, 640)

    c.link(group, equip, (550, 280), "配备", ("1", "N"))
    c.link(equip, resv, (1150, 280), "预约", ("1", "N"))

    c.line(*resv, *usage)
    c.rel(1450, 460, "上机")
    c.card(1482, 375, "1")
    c.card(1482, 545, "1")

    for a in [(150, 130), (390, 130)]:
        c.line(group[0], group[1], a[0], a[1])
    c.entity(*group, "机组")
    c.attr(150, 130, "机组编号", pk=True)
    c.attr(390, 130, "机组名称")

    for a in [(770, 130), (1010, 130)]:
        c.line(equip[0], equip[1], a[0], a[1])
    c.entity(*equip, "仪器")
    c.attr(770, 130, "仪器ID", pk=True)
    c.attr(1010, 130, "仪器名称")

    for a in [(1370, 130), (1600, 130)]:
        c.line(resv[0], resv[1], a[0], a[1])
    c.entity(*resv, "预约单")
    c.attr(1370, 130, "预约单号", pk=True)
    c.attr(1600, 130, "预约状态")

    for a in [(1370, 790), (1600, 790)]:
        c.line(usage[0], usage[1], a[0], a[1])
    c.entity(*usage, "上机记录")
    c.attr(1370, 790, "上机ID", pk=True)
    c.attr(1600, 790, "使用时长")

    return c


# =====================================================================
# B-02 送样与计费：仪器 — 送样单 — 结算单；仪器向下挂计费规则
# =====================================================================
def build_b02() -> Canvas:
    c = Canvas(1800, 1050)

    equip = (250, 350)
    sample = (850, 350)
    settle = (1450, 350)
    price = (250, 780)

    c.link(equip, sample, (550, 350), "送样", ("1", "N"))
    c.link(sample, settle, (1150, 350), "结算", ("1", "1"))

    c.line(*equip, *price)
    c.rel(250, 565, "适用")
    c.card(282, 470, "1")
    c.card(282, 660, "N")

    for a in [(160, 200), (410, 200)]:
        c.line(equip[0], equip[1], a[0], a[1])
    c.entity(*equip, "仪器")
    c.attr(160, 200, "仪器ID", pk=True)
    c.attr(410, 200, "仪器名称")

    for a in [(770, 200), (1000, 200)]:
        c.line(sample[0], sample[1], a[0], a[1])
    c.entity(*sample, "送样单")
    c.attr(770, 200, "送样单号", pk=True)
    c.attr(1000, 200, "样品数量")

    for a in [(1370, 200), (1600, 200)]:
        c.line(settle[0], settle[1], a[0], a[1])
    c.entity(*settle, "结算单")
    c.attr(1370, 200, "结算单号", pk=True)
    c.attr(1600, 200, "结算金额")

    for a in [(160, 940), (390, 940)]:
        c.line(price[0], price[1], a[0], a[1])
    c.entity(*price, "计费规则")
    c.attr(160, 940, "规则ID", pk=True)
    c.attr(390, 940, "机时单价")

    return c


# =====================================================================
# B-03 安全准入：课程 — 考试 — 成绩 — 准入证
# =====================================================================
def build_b03() -> Canvas:
    c = Canvas(1800, 1050)

    course = (250, 350)
    exam = (850, 350)
    record = (1450, 350)
    cert = (1450, 780)

    c.link(course, exam, (550, 350), "开设", ("1", "N"))
    c.link(exam, record, (1150, 350), "考核", ("1", "N"))

    c.line(*record, *cert)
    c.rel(1450, 565, "发证")
    c.card(1482, 470, "1")
    c.card(1482, 660, "1")

    for a in [(140, 200), (380, 200)]:
        c.line(course[0], course[1], a[0], a[1])
    c.entity(*course, "培训课程")
    c.attr(140, 200, "课程ID", pk=True)
    c.attr(380, 200, "课程名称")

    for a in [(770, 200), (1000, 200)]:
        c.line(exam[0], exam[1], a[0], a[1])
    c.entity(*exam, "考试")
    c.attr(770, 200, "考试ID", pk=True)
    c.attr(1000, 200, "及格分")

    for a in [(1370, 200), (1600, 200)]:
        c.line(record[0], record[1], a[0], a[1])
    c.entity(*record, "成绩")
    c.attr(1370, 200, "成绩ID", pk=True)
    c.attr(1600, 200, "考试分数")

    for a in [(1370, 940), (1600, 940)]:
        c.line(cert[0], cert[1], a[0], a[1])
    c.entity(*cert, "准入证")
    c.attr(1370, 940, "证书编号", pk=True)
    c.attr(1600, 940, "有效状态")

    return c


# =====================================================================
# B-04 危化品与安全检查：危化品—领用；检查计划—隐患—整改
# =====================================================================
def build_b04() -> Canvas:
    c = Canvas(1800, 900)

    chem = (250, 260)
    use = (850, 260)
    plan = (250, 620)
    hazard = (850, 620)
    rectify = (1450, 620)

    c.link(chem, use, (550, 260), "领用", ("1", "N"))
    c.link(plan, hazard, (550, 620), "发现", ("1", "N"))
    c.link(hazard, rectify, (1150, 620), "整改", ("1", "N"))

    for a in [(160, 120), (410, 120)]:
        c.line(chem[0], chem[1], a[0], a[1])
    c.entity(*chem, "危化品")
    c.attr(160, 120, "危化品ID", pk=True)
    c.attr(410, 120, "库存量")

    for a in [(770, 120), (1000, 120)]:
        c.line(use[0], use[1], a[0], a[1])
    c.entity(*use, "领用单")
    c.attr(770, 120, "领用单号", pk=True)
    c.attr(1000, 120, "领用数量")

    for a in [(160, 790), (410, 790)]:
        c.line(plan[0], plan[1], a[0], a[1])
    c.entity(*plan, "检查计划")
    c.attr(160, 790, "计划ID", pk=True)
    c.attr(410, 790, "检查周期")

    for a in [(770, 790), (1000, 790)]:
        c.line(hazard[0], hazard[1], a[0], a[1])
    c.entity(*hazard, "隐患")
    c.attr(770, 790, "隐患编号", pk=True)
    c.attr(1000, 790, "隐患等级")

    for a in [(1370, 790), (1600, 790)]:
        c.line(rectify[0], rectify[1], a[0], a[1])
    c.entity(*rectify, "整改记录")
    c.attr(1370, 790, "整改ID", pk=True)
    c.attr(1600, 790, "复核结果")

    return c


# =====================================================================
# A-00 总体 ER：只画实体与联系（属性见各分图）
# =====================================================================
def build_a00() -> Canvas:
    c = Canvas(1600, 1000)

    dev = (790, 480)
    lab = (240, 240)
    cat = (1350, 240)
    usr = (170, 800)
    loan = (700, 920)
    order = (1350, 820)

    c.link(lab, dev, (490, 350), "存放", ("1", "N"))
    c.link(dev, cat, (1070, 360), "归类", ("N", "1"))
    c.link(dev, loan, (745, 690), "借用", ("1", "N"))
    c.link(usr, loan, (440, 862), "申请", ("1", "N"))
    c.link(dev, order, (1065, 645), "报修", ("1", "N"))

    c.entity(*lab, "实验室")
    c.entity(*cat, "设备类别")
    c.entity(*dev, "设备")
    c.entity(*usr, "用户")
    c.entity(*loan, "借用单")
    c.entity(*order, "维修工单")

    return c


FIGS = {
    "a-00-overview": build_a00,
    "a-01-equipment-ledger": build_a01,
    "a-02-loan-loop": build_a02,
    "a-03-maintenance": build_a03,
    "a-04-inventory": build_a04,
    "a-05-disposal": build_a05,
    "b-01-share-reservation": build_b01,
    "b-02-sample-settlement": build_b02,
    "b-03-safety-cert": build_b03,
    "b-04-chemical-check": build_b04,
}


def main() -> int:
    os.makedirs(SVG_DIR, exist_ok=True)
    written = []
    for name, fn in FIGS.items():
        canvas = fn()
        path = os.path.join(SVG_DIR, name + ".svg")
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(canvas.to_svg())
        written.append((path, canvas))
        print("wrote", path)

    if "--png" in sys.argv:
        from playwright.sync_api import sync_playwright

        with sync_playwright() as p:
            browser = p.chromium.launch()
            for path, canvas in written:
                page = browser.new_page(viewport={"width": canvas.w, "height": canvas.h},
                                        device_scale_factor=1.6)
                with open(path, encoding="utf-8") as fh:
                    svg = fh.read()
                page.set_content(
                    '<html><body style="margin:0;padding:0">' + svg + "</body></html>",
                    wait_until="load",
                )
                page.wait_for_timeout(200)
                out = path.replace(".svg", ".png").replace("\\svg\\", "\\")
                page.screenshot(path=out, clip={"x": 0, "y": 0,
                                               "width": canvas.w, "height": canvas.h})
                print("png  ", out)
                page.close()
            browser.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())


