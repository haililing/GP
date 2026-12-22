"""Run with the platform venv. Input is a metadata snapshot, no database connection."""

from pathlib import Path
from heapq import heappush, heappop
import json
import sys
from collections import defaultdict

P = Path(__file__).resolve().parent
D = json.loads((P / "schema.json").read_text("utf8"))
(P / "关系模式.txt").write_text(
    "\n".join(t["name"] + "(" + ",".join(t["columns"].values()) + ")" for t in D.values()) + "\n",
    encoding="utf-8-sig",
)
rows = """
element_locator keyword step_template fixture secret_config role_binding role auth_session
element page_state page term project_profile project_member user regression_schedule
test_case_step dataset suite project environment_config authz_endpoint run_log regression_run
case_dependency test_case case_version environment task worker_status platform_execution_config -
case_requirement suite_case requirement environment_lease task_case case_result step_result artifact
dataset_row - snapshot defect finding perf_sample visual_diff visual_baseline
""".strip().splitlines()
pos = {
    n: (32 + 60 * i, 24 + 44 * j) for j, row in enumerate(rows) for i, n in enumerate(row.split()) if n != "-"
}
assert set(pos) == set(D)
labels = """
user 授予
auth_session 登录
project 拥有
project_member 吸纳 加入 添加
environment_config 配置
page 收录
project_profile 建档
term 定义
role_binding 绑定
element_locator 定位
page_state 呈现 管理
element 包含 登记
test_case 驱动 编制
case_version 留存 形成 编辑
dataset 维护
dataset_row 包含
suite 组织
suite_case 编排 入选
case_dependency 后置 前置
test_case_step 包含 操作目标 预期状态 指定动作 前置状态
step_template 定义
secret_config 保存
task 发起 创建
task_case 实例化 编排
case_result 产出 汇总
step_result 截图引用 包含 记录
artifact 归档 留证 生成
finding 收集 检出 关联 定位 追溯
visual_baseline 维护 作为基准 审批
visual_diff 保存 检测 关联 产生 对照 提供实图 提供差图
perf_sample 收集 采集 关联 记录
defect 跟踪 转为 涉及 经办 创建 验证
regression_schedule 制订 最近执行 创建
regression_run 触发 执行
run_log 操作 记录 留痕 写入
environment 分配
environment_lease 出租 占用
authz_endpoint 登记
requirement 定义
case_requirement 覆盖 关联
fixture 预置
""".strip()
rels = {r.split()[0]: r.split()[1:] for r in labels.splitlines()}
edges = [
    (v[0], n, label, "1" if v[2] else "N", k)
    for n, t in D.items()
    for (k, v), label in zip(t["fk"].items(), rels.get(n, []), strict=True)
]
edges.extend(
    [
        ("snapshot", "environment", "默认快照", "N", ""),
        ("snapshot", "environment_lease", "恢复依据", "N", ""),
        ("worker_status", "task", "认领", "N", ""),
        ("platform_execution_config", "task", "提供参数", "N", ""),
    ]
)
seen = {"project"}
for _ in D:
    for a, b, *_ in edges:
        if a in seen or b in seen:
            seen.update([a, b])
assert seen == set(D)
W, H = 484, 268
blocked = set()
tracks = {}
ports = defaultdict(list)


def box(x, y, w, h):
    return {(i, j) for i in range(x - w, x + w + 1) for j in range(y - h, y + h + 1)}


for n, (x, y) in pos.items():
    blocked.update(box(x, y, 17, 10))
    for d in [-1, 1]:
        for k in range(-3, 4):
            ports[n].append([(x + i * d, y + k) for i in range(8, 19)])
            ports[n].append([(x + k, y + i * d) for i in range(4, 12)])


def delta(p, q):
    return q[0] - p[0], q[1] - p[1]


def route(a, b):
    starts = [s for s in ports[a] if s[-1] not in tracks]
    ends = {s[-1]: s for s in ports[b] if s[-1] not in tracks}
    tx, ty = pos[b]
    queue = []
    dist = {}
    prev = {}

    def put(p, d, c, last):
        key = p, d
        if dist.get(key, 10**8) <= c:
            return
        dist[key] = c
        prev[key] = last
        x, y = p
        h = max(0, abs(x - tx) - 18) + max(0, abs(y - ty) - 11)
        heappush(queue, (c + 1.16 * h, c, key))

    for s in starts:
        put(s[-1], delta(*s[-2:]), abs(s[-1][0] - pos[a][0]) + abs(s[-1][1] - pos[a][1]), None)
    while queue:
        _, c, key = heappop(queue)
        if c != dist[key]:
            continue
        p, d = key
        if p in ends:
            path = []
            while key:
                path.append(key[0])
                key = prev[key]
            start = next(s for s in starts if s[-1] == path[-1])
            end = ends[p]
            ports[a].remove(start)
            ports[b].remove(end)
            return start[:-1] + path[::-1] + end[-2::-1]
        x, y = p
        for v in [(1, 0), (-1, 0), (0, 1), (0, -1)]:
            q = x + v[0], y + v[1]
            if not (2 < q[0] < W - 2 and 2 < q[1] < H - 2) or q in blocked:
                continue
            if p in tracks and v != d:
                continue
            if q in tracks and (tracks[q] == abs(v[0]) or tracks[q] == 2):
                continue
            put(q, v, c + 1 + (v != d) * 6 + (q in tracks) * 16, key)
    raise ValueError((a, b, len(starts), len(ends)))


def diamond(path):
    for i in sorted(range(5, len(path) - 5), key=lambda i: abs(i - len(path) / 2)):
        x, y = path[i]
        hor = path[i + 1][1] == y
        length = 7 if hor else 5
        if i < length or i + length >= len(path):
            continue
        if delta(path[i - length], path[i + length]) not in [(14, 0), (-14, 0), (0, 10), (0, -10)]:
            continue
        area = box(x, y, 7 if hor else 5, 3 if hor else 5)
        if area.isdisjoint(blocked) and area.isdisjoint(tracks):
            blocked.update(area)
            return x, y, delta(path[i], path[i + 1])


def length(e):
    x, y = delta(pos[e[0]], pos[e[1]])
    return abs(x) + abs(y)


routes = []
for e in sorted(edges, key=length):
    a, b = e[:2]
    saved = ports[a][:], ports[b][:]
    extra = set()
    for attempt in range(12):
        path = route(a, b)
        blocked.difference_update(extra)
        mark = diamond(path)
        if mark:
            break
        ports[a], ports[b] = saved[0][:], saved[1][:]
        extra.update(set(path[13:-13]) - blocked)
        blocked.update(extra)
    assert mark, e
    for i, p in enumerate(path[1:-1], 1):
        v = delta(path[i - 1], p)
        tracks[p] = 2 if p in tracks or v != delta(p, path[i + 1]) else abs(v[0])
    routes.append((e, path, mark))
segments = set()
for (a, b, *_), path, mark in routes:
    for p, q in zip(path, path[1:]):
        seg = tuple(sorted((p, q)))
        assert seg not in segments, (a, b, seg)
        segments.add(seg)
print(len(seen), len(routes), len(tracks))
BG = "#f6f2ea"
INK = "#17354a"
RED = "#bf4525"
LIGHT = "#fce9df"
scale = 20
out = [
    f'<svg xmlns="http://www.w3.org/2000/svg" width="{W * scale}" height="{H * scale}" viewBox="0 0 {W} {H}" font-family="Microsoft YaHei, Noto Sans CJK SC, sans-serif" text-anchor="middle">',
    f'<rect width="100%" height="100%" fill="{BG}"/>',
]
add = out.append


def text(x, y, s, size=1.28, color=INK, bold=400):
    add(
        f'<text x="{x}" y="{y + size * 0.35:.3f}" font-size="{size}" font-weight="{bold}" fill="{color}">{s}</text>'
    )


def line(x, y, X, Y, color="#a6aca9", width=0.16):
    add(f'<path d="M{x} {y}L{X} {Y}" stroke="{color}" stroke-width="{width}"/>')


def rect(x, y, w, h):
    add(
        f'<rect x="{x - w}" y="{y - h}" width="{w * 2}" height="{h * 2}" rx=".22" stroke="{INK}" stroke-width=".23" fill="#fffcf6"/>'
    )


text(50, 4.7, "Web 自动化测试平台  ·  实体联系图", 2.65, INK, 700)
text(239, 4.7, "46 个实体     /     89 条外键联系     /     4 条逻辑联系", 1.65)
text(416, 4.7, "下划线表示主键     实线表示外键     虚线表示业务联系     1 和 N 表示最大基数", 1.48)
for j, ((a, b, name, num, key), path, (x, y, (dx, dy))) in enumerate(routes):
    add(
        f'<g class="edge {a} {b}" data-a="{a}" data-b="{b}"><title>{D[a]["name"]} · {name} · {D[b]["name"]}  {b + "." + key if key else "业务联系"}</title>'
    )
    bends = [
        p
        for i, p in enumerate(path)
        if i in (0, len(path) - 1) or delta(path[i - 1], p) != delta(p, path[i + 1])
    ]
    points = " ".join(f"{u},{v}" for u, v in bends)
    dash = "" if key else 'stroke-dasharray=".7 .48"'
    add(f'<polyline points="{points}" stroke="{BG}" stroke-width=".64" fill="none"/>')
    add(
        f'<polyline class="wire" points="{points}" stroke="{"#778c96" if key else "#b46542"}" stroke-width=".155" fill="none" {dash}/>'
    )
    add(
        f'<polygon points="{x - 4.7},{y} {x},{y - 2.46} {x + 4.7},{y} {x},{y + 2.46}" stroke="{RED}" stroke-width=".2" fill="{LIGHT}"/>'
    )
    text(x, y, name, 1.49, RED, 700)
    for sign, c in [(-1, "1"), (1, num)]:
        text(x + dx * sign * 5.8 + abs(dy) * 1.3, y + dy * sign * 3.65 - abs(dx) * 1.28, c, 1.65, RED, 700)
    add("</g>")
prefer = """user username role enabled
project name sut_key env_code
auth_session expires_at revoked
project_member role added_by
environment_config base_url description
page name path purpose
project_profile variant_code login_strategy locator_strategy
term term_key term_value
role_binding role_key secret_name
element_locator priority kind value
page_state name code rule
element name control_type locator_value
test_case name requires enabled
case_version reason created_by
dataset name code columns
dataset_row row_no values_json
suite name code enabled
suite_case sort_no case_id
case_dependency var_name depends_on
test_case_step step_no keyword_code params
step_template name steps
secret_config name key_version
task run_id kind status
task_case case_no repeat_no browser
case_result case_name status duration_ms
step_result step_no status screenshot_status
artifact relative_path media_type size_bytes
finding title severity status
visual_baseline baseline_key version viewport
visual_diff diff_ratio threshold passed
perf_sample page_key load_ms request_count
defect title status severity
regression_schedule name interval_seconds enabled
regression_run status fired_at trigger
run_log event level source
snapshot code schema_version seed_version
environment code status snapshot_code
environment_lease purpose started_at result
authz_endpoint method path perm
requirement code title priority
fixture code kind enabled"""
attrs = {r.split()[0]: r.split()[1:] for r in prefer.splitlines()}
for n, (x, y) in pos.items():
    t = D[n]
    cols = t["columns"]
    pk = next(iter(cols))
    add(f'<g class="node {n}" id="{n}"><title>{n} · {t["name"]}({",".join(cols.values())})</title>')
    for i, k in enumerate([pk] + attrs.get(n, list(cols)[1:4])):
        sx = 1 if i % 2 else -1
        sy = 1 if i > 1 else -1
        u, v = x + sx * 11, y + sy * 8
        line(x + sx * 6, y + sy * 4, u, v)
        add(
            f'<ellipse cx="{u}" cy="{v}" rx="5.68" ry="1.92" fill="#fffdf8" stroke="{INK}" stroke-width=".19"/>'
        )
        label = cols[k]
        size = min(1.46, 9.3 / len(label))
        text(u, v, label, size)
        if not i:
            line(u - len(label) * size / 2, v + 0.95, u + len(label) * size / 2, v + 0.95, INK, 0.1)
    rect(x, y, 8, 4)
    text(x, y, t["name"], 2.04, INK, 700)
    add("</g>")
add("</svg>")
svg = "\n".join(out)
(P / "测试平台ER图.svg").write_text(svg, encoding="utf8")
if "--png" in sys.argv:
    from playwright.sync_api import sync_playwright

    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        page = browser.new_page(viewport={"width": W * scale, "height": H * scale})
        page.goto((P / "测试平台ER图.svg").as_uri())
        assert page.locator("g.node").count() == 46 and page.locator("g.edge").count() == 93
        page.screenshot(path=str(P / "测试平台ER图.png"), timeout=90000)
        browser.close()
html = """<!DOCTYPE html><html lang="zh-CN"><meta charset="utf-8">
<title>Web 自动化测试平台 · ER 图</title>
<style>
body{margin:0;color:#17354a;background:#f6f2ea;font:15px/1.6 "Microsoft YaHei",sans-serif}
header{padding:10px 16px;display:flex;align-items:center;gap:10px;background:#fffdf7;flex-wrap:wrap}
select,button{background:white;color:inherit;font:inherit;padding:4px 10px;border:1px solid #bbc4c7;border-radius:5px;cursor:pointer}
main{overflow:hidden;touch-action:none;cursor:grab;flex:1}body{display:flex;flex-direction:column;height:100vh}
svg{display:block;transform-origin:0 0;user-select:none}
.node,.edge{cursor:pointer}.muted{opacity:.11}.active .wire{stroke:#b73514;stroke-width:.32}
.active rect{fill:#ffe4cd}footer{padding:10px 18px;background:#fffdf7;max-height:22vh;overflow:auto;overflow-wrap:anywhere}
</style>
<header><b>测试平台 ER 图</b><select id="pick"><option value="">选择实体</option></select>
<button id="reset">全图</button><button id="plus">放大</button><button id="minus">缩小</button>
<span>滚轮缩放，拖动平移。点击实体或联系可高亮，点击空白处取消。</span></header>
<main>SVG_CONTENT</main><footer></footer>
<script>
const D=DATA_CONTENT, main=document.querySelector('main'),svg=document.querySelector('svg'),foot=document.querySelector('footer'),pick=document.querySelector('select');
for(const [id,t] of Object.entries(D))pick.add(new Option(t.name,id));
let x=0,y=0,z=1,start;
function paint(){svg.style.transform='translate('+x+'px,'+y+'px) scale('+z+')'}
function fit(){z=Math.min(main.clientWidth/svg.width.baseVal.value,main.clientHeight/svg.height.baseVal.value);
x=(main.clientWidth-svg.width.baseVal.value*z)/2;y=(main.clientHeight-svg.height.baseVal.value*z)/2;paint()}
function zoom(f,a=main.clientWidth/2,b=main.clientHeight/2){let v=Math.min(3,Math.max(.025,z*f));x=a+(x-a)*v/z;y=b+(y-b)*v/z;z=v;paint()}
function focusOn(g){
 let id=g?.id||'', ids=new Set([id]);pick.value=id;
 for(let e of svg.querySelectorAll('.edge')){
 let {a,b}=e.dataset, on=e===g||id===a||id===b;
 if(on){ids.add(a);ids.add(b)}
 e.classList.toggle('muted',!!g&&!on);e.classList.toggle('active',on)}
 for(let n of svg.querySelectorAll('.node')){
 n.classList.toggle('muted',!!g&&!ids.has(n.id));n.classList.toggle('active',n===g)}
 foot.textContent=g?g.querySelector('title').textContent:'图中显示主键及部分常用属性。选择实体可查看完整关系模式。'
}
pick.onchange=()=>{let n=document.getElementById(pick.value);focusOn(n);if(!n)return fit();
let b=n.getBBox();z=.64;x=main.clientWidth/2-(b.x+b.width/2)*20*z;y=main.clientHeight/2-(b.y+b.height/2)*20*z;paint()}
main.onwheel=e=>{e.preventDefault();zoom(Math.exp(-e.deltaY*.0015),e.clientX,e.clientY-main.getBoundingClientRect().top)}
main.onpointerdown=e=>{start=[e.clientX,e.clientY,x,y,e.target.closest('g')];main.setPointerCapture(e.pointerId)}
main.onpointermove=e=>{if(start){x=start[2]+e.clientX-start[0];y=start[3]+e.clientY-start[1];paint()}}
main.onpointerup=e=>{if(start&&Math.hypot(x-start[2],y-start[3])<4)focusOn(start[4]);start=null}
main.onpointercancel=()=>start=null;
document.querySelector('#plus').onclick=()=>zoom(1.5);
document.querySelector('#minus').onclick=()=>zoom(1/1.5);
document.querySelector('#reset').onclick=()=>{focusOn(null);fit()};
focusOn(null);fit();
</script></html>"""
(P / "交互式ER图.html").write_text(
    html.replace("SVG_CONTENT", svg).replace("DATA_CONTENT", json.dumps(D, ensure_ascii=False)),
    encoding="utf8",
)
