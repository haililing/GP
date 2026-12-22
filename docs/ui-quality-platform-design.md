# 平台 v3 · 多维 UI 质量评估平台设计

> **阅读提示（2026-12-06）**：本文提到的「质量看板 / 缺陷 / 视觉基线」三个页面，在前端信息架构
> 改造（`platform-rework/design-v3-ui-ia.md`）之后**默认隐藏**——老师不看，但数据照写、报告照查。
> 要在界面上打开：地址加 `?advanced=1`，或点「更多 → 显示高级视图」。数据模型、接口与判定逻辑仍然有效。

> 状态：**P0 已落地（2026-12-03，finding 管道打通）**，P1 视觉回归待开工
> 定位：把"关键字驱动的 UI 自动化执行器"升级为"以 UI 为中心的前端质量评估平台"
> 适用范围：RuoYi 类中后台 Web 系统（现为 SUT-A 资产维修；原文并列的 SUT-B 仪器共享 **已于 2026-12-06 退役**）
> 关联：`platform-v2-portability-design.md`（可移植化 P0–P2 已落地）、`ephemeral-env-design.md`（P5 已落地）、
> `testing-conventions.md`（用例规范）

---

## 1. 定位：这件事要往哪儿立

### 1.1 现在平台是什么（2026-12-03 实测）

| 项 | 实测 |
|---|---|
| 六层模型 | 项目 19 / 页面 124 / 元素 1275 / 元素定位 16 / 用例 58 / 任务 141 |
| 执行结果 | `case_result` 1203、`step_result` 7181 |
| 关键字 | 9 个：`OPEN OPEN_PAGE LOGIN CLICK INPUT WAIT SELECT ASSERT EXTRACT` |
| 断言种类 | 12 种：可见/隐藏、文本三种、值、URL、正则、数值二种、计数二种 |
| 执行隔离 | 每用例独立 `browser.new_context`，viewport 写死 1440×900，Chromium |
| 数据隔离 | 环境池 + 快照，恢复 1.6–2.2 秒，指纹校验 |
| 证据 | 失败截图（+ 策略 all 时全截），敏感元素遮罩 |
| 度量 | flaky 报表、失败归因五分类、证据包 ZIP |
| 代码体量 | `platform_app/` 5746 行；`engine.py` 716 行、`runtime.py` 696 行、`api.py` 1007 行 |

一句话：**执行流水线是完整的，质量模型是缺失的。**

### 1.2 答辩视角下的四个短板

| 短板 | 具体表现 | 后果 |
|---|---|---|
| **能力单一** | 9 个关键字全是"动作 + 断言"，产出只有 PASS/FAIL。视觉差异、布局溢出、可访问性违规、性能退化、运行时报错在系统里**没有位置** | 平台的结论只能回答"按钮点得动吗"，回答不了"这个页面好不好" |
| **证据弱** | 只有失败截图。没有视频、没有 Playwright trace、没有 console、没有 network、没有 DOM 快照 | 失败之后只能靠截图猜；"为什么失败"这一章写不出来 |
| **度量浅** | 有 flaky 与归因，但没有趋势、没有质量分、没有覆盖率、没有基线三态 | 报告中"测试有效性"无法量化，实验章只能写"跑通了" |
| **闭环断在报告** | 没有缺陷实体。测试结论进不了缺陷生命周期，回归验证靠人记 | "测试—缺陷—修复—回归"这条链说不完整 |

### 1.3 论文命题与三个可验证的模型

**命题**：中后台 Web 系统的 UI 质量不能被"用例通过率"完整表达。以关键字驱动的功能执行保证**业务正确性**，以旁路检查器采集**非功能性 UI 事实**，两者统一为带指纹的发现流，才能给出可比较、可追踪、可归因的质量结论。

三个模型，各配一个实验：

| # | 模型 | 要证明什么 | 实验 |
|---|---|---|---|
| M1 | **多维 UI 质量评估模型**：执行结论与质量结论分离，六维发现 + 指纹三态（新增/存量/已修复） | 同一批功能全绿的版本之间，仍存在可被量化的质量差异；且差异能被稳定识别、不重复计数 | E2 缺陷注入矩阵、E3 误报与稳定性 |
| M2 | **可移植测试资产模型**：逻辑键 + 语义定位链 + 能力声明 SKIP | 一套用例可跨系统变体复用，差异只落配置；复用率/降级率/跳过率可度量 | E1 三变体移植实验 |
| M3 | **环境级隔离与场景快照**：租约 + 原地恢复 + 指纹校验 | 零残留由结构保证，重复执行逐次一致 | E4 效率与一致性 |

**措辞纪律**：不宣称学术新颖性，只宣称"三个可验证的工程模型 + 在真实系统上的量化结果"。这是本科毕业设计能站住的最大口径。

### 1.4 一条贯穿全系统的约束：可解释性

**凡是在答辩席上讲不清实现原理的组件，不许进系统。**

这不是洁癖，是防线。评审只需要问一句"这个数字怎么来的"，答不上来的时候，整个系统的可信度一起塌。
所以每个算法都必须能在一张纸上讲完四件事：输入是什么、步骤是什么、判据是什么、边界在哪。

| 组件 | 一句话解释 | 通过 |
|---|---|---|
| 视觉比对 | 逐像素算颜色距离，抑制抗锯齿边缘，再看差异连通块的面积 | ✅ |
| 指纹三态 | 把稳定字段拼起来做 sha256，拿它跟历史比 | ✅ |
| axe-core | 按 WCAG 规则遍历 DOM，返回带节点的违规列表 | ⚠️ 规则是别人的，但输出可逐条核对，接受 |
| LLM 失败归因 | 输出是一个概率性判断，同一输入可能给不同结论 | ❌ 不可复现，不做 |

明确不做 AI 组件就是这条约束的直接结果：不是不想要，是它过不了这一关。

---

## 2. 核心模型：执行结论与质量结论分离

### 2.1 为什么现在的 PASS/FAIL 装不下 UI 质量

现有 `CaseResult.status ∈ {PASS, FAIL, SKIPPED}` 是一个**功能性判定**：步骤都过了就是 PASS。
但一个 PASS 的用例背后可能有：

- 表格列宽溢出，操作列被挤出视口（功能还能点，但用户看不到）；
- 主按钮对比度 2.8:1（WCAG 要求 4.5:1）；
- 首屏 LCP 从 1.2s 涨到 3.4s；
- console 里 14 条 `Cannot read property 'x' of undefined`；
- 视觉上金额列左对齐了（应该是右对齐，但断言只查文本）。

这些都是**真实的 UI 缺陷**，却全部落在 `PASS` 里，被"通过率 100%"抹掉。把它们塞进 `CaseResult.FAIL` 又是错的——它们不是步骤失败，不该让用例红。

**结论**：需要第二个结论维度。

### 2.2 finding：统一发现模型

一条 finding = 一个可去重、可追踪、可归因的质量事实。

| 字段 | 含义 | 例 |
|---|---|---|
| `dimension` | 维度 | `VISUAL / LAYOUT / A11Y / PERF / RUNTIME / FUNCTIONAL` |
| `rule_id` | 规则标识（稳定字符串） | `visual.pixel`、`a11y.color-contrast`、`layout.overflow-x`、`perf.lcp_budget` |
| `severity` | 严重级 | `BLOCKER / MAJOR / MINOR / INFO` |
| `target_key` | 稳定的被检对象键 | `device.list`（页面）/ `device.list.approveButton`（元素）/ `visual:device.list|1440x900|chromium` |
| `fingerprint` | `sha256(dimension|rule_id|target_key)[:32]` | 跨运行去重的主键 |
| `status` | 生命周期三态 | `NEW / EXISTING / FIXED`（另有 `ACCEPTED / IGNORED` 人工态） |
| `detail` | 证据 JSON | 像素比、diff 区域、axe 节点、性能指标、console 摘要 |
| `first_seen_at / last_seen_at / occurrences` | 追踪 | 用于"存在 23 天、出现 41 次" |

**三态判定规则**（这是模型的核心，不是附属品）：

```
本次运行出现、上次运行没有         → NEW      （本次引入，门禁的判定对象）
本次出现、上次也出现              → EXISTING （存量，不阻断）
上次出现、本次没有                → FIXED    （已消除，可挂缺陷验证）
```

有了三态，"这次改动引入了 3 个新问题"这句话才在系统里有依据。没有三态，报告永远只是"今天有 87 个问题"——而 87 这个数字第二次就没有意义了。

### 2.3 质量门禁

`Task` 增加 `quality_status ∈ {PASS, WARN, FAIL}`，收尾时按项目配置计算：

| 门禁规则（项目级 JSON） | 默认 |
|---|---|
| 新增 `BLOCKER` 数 > 0 | → `FAIL` |
| 新增 `MAJOR` 数 > N（默认 0） | → `FAIL` |
| 新增 `MINOR` 数 > M（默认 10） | → `WARN` |
| 仅 `EXISTING` / `FIXED` | → `PASS` |

**用例状态不改**：功能全绿就还是 COMPLETED / PASS。质量门禁是第二个维度，两者并列出现在报告顶部：

```
功能结论：58/58 PASS        质量结论：FAIL（新增 2 个 MAJOR：1 视觉、1 可访问）
```

这句话就是论文的核心图。

---

## 3. 能力矩阵：六维

| 维度 | 检什么 | 技术手段 | 默认开关 | 演示冲击 |
|---|---|---|---|---|
| **FUNCTIONAL** 功能 | 业务动作与结果 | 关键字引擎（现有）+ 关键字扩容 | 开 | 中 |
| **VISUAL** 视觉 | 渲染是否与基线一致 | 截图 + pixelmatch + 连通域 + 基线管理 | 开 | **高** |
| **LAYOUT** 布局 | 溢出/遮挡/触控尺寸/截断/字号 | 页面内 JS 几何审计 × 视口矩阵 | 开 | 高 |
| **A11Y** 可访问 | WCAG 2.1 AA 违规 | axe-core 离线注入 + 存量基线 | 开 | 中 |
| **PERF** 性能 | FCP/LCP/CLS/TBT/传输量 | PerformanceObserver 注入 | 开（相对预算） | 中 |
| **RUNTIME** 运行时 | console error / pageerror / 4xx-5xx / 请求失败 | CDP 事件旁路采集 | 开 | 中 |

**为什么是这六个**：前五个是被测页面的"质量面"，第六个是"页面运行的健康度"。它们全部发生在浏览器里、全部由 UI 驱动、全部以 UI 为观察对象——没有一条离开"前端测试"这个中心。数据库不变量、接口探针这些**不进平台**，继续留在 `scripts/audit/` 里当外部脚本（他们已经在跑 42 条不变量、13 项 B 复核）。

这条边界要在论文里写清楚：**平台测 UI，脚本测接口与数据，两者互补而不重叠。**

---

## 4. 架构与扩展点

### 4.1 分层

```
提交层  TaskInput{browsers[], viewports[], repeat, dataset}
           │
           ▼
规划层  TaskPlanner → TaskCase 展开（case × dataset_row × repeat × browser × viewport）
           │            × 恢复策略（task / case / scenario）
           ▼
执行层  Worker（单进程串行）
           ├─ BrowserHost       每个 browser 引擎启动一次，任务内复用
           │    └─ CaseSession  每 (case, viewport) 一个 context
           │         ├─ Recorder         console/network/pageerror/video/trace
           │         ├─ KeywordEngine    功能动作（现有 Engine + 新关键字）
           │         └─ Inspector[]      旁路检查器，不改变控件执行
           │              ├ VisualInspector / LayoutInspector / A11yInspector
           │              └ PerfInspector / RuntimeGuard
           ▼
结论层  CaseResult（功能判定）  ‖  finding[]（质量事实）
           │
           ▼
呈现层  运行报告 / 项目看板 / 趋势 / 缺陷闭环 / 导出
```

三条设计纪律：

1. **Inspector 是旁路**：它读页面、不改页面、不改执行流程。任何一个 Inspector 抛异常只记 `INSPECTOR_ERROR`，绝不让用例失败——否则"检查器坏了"会被读成"产品坏了"。
2. **执行结论与质量结论永不互相覆盖**：`CaseResult` 只由步骤结果决定；`finding` 只由检查器与门禁决定。
3. **每个 Inspector 必须能单独关闭**：靠 `execution.profile.inspectors` 配置。E4 实验要靠"关掉检查器"来测平台自身开销。

### 4.2 Inspector 接口

```python
class Inspector:
    code: str                      # "visual" / "a11y" / ...
    dimension: str                 # finding.dimension

    def on_case_start(self, session, case_ctx) -> None: ...
    def on_page_ready(self, session, page_ctx) -> list[Finding]: ...   # OPEN_PAGE 之后
    def on_step_done(self, session, step_ctx) -> list[Finding]: ...    # 可选，多数不实现
    def on_case_end(self, session, case_ctx) -> list[Finding]: ...
```

`page_ctx` 携带 `page_key`、`url`、`viewport`、`browser`、`case_snapshot`。
Inspector 只允许调用只读 API：`page.screenshot()`、`page.evaluate()`、`page.url`。
**不允许** `goto` / `click` / `route`——这条要写进代码审查清单。

### 4.3 执行矩阵

`TaskCase` 增加三列：`browser`、`viewport`、`engine_profile`。展开在提交时完成（复用现有 dataset × repeat 的展开机制，改动最小）。

| 模式 | 矩阵 | 用途 | 规模 |
|---|---|---|---|
| 单点（默认） | 1 用例 × 1 视口 × 1 浏览器 | 日常回归 | 与现在一致 |
| 视口矩阵 | 5 视口 | 响应式验收 | 58 × 5 = 290 |
| 浏览器矩阵 | 3 引擎 | 兼容性验收（子集） | 12 × 3 = 36 |
| 全矩阵 | 3 × 5 | 里程碑 | 只在发布前跑一次 |

默认单点，矩阵是显式选项——否则本地单 Worker 跑不动。

### 4.4 定位器模型升级（必须先做）

现在的 `locator_type ∈ {id, css, xpath, text}` 全是**脆弱定位**。多条兜底只是"多个 CSS 猜测"，不是真正的可恢复定位。

新增三种语义定位（Playwright 官方推荐）：

| 新类型 | 实现 | 稳定性 |
|---|---|---|
| `role` | `page.get_by_role(role, name=...)` | 高（跟随可访问名） |
| `label` | `page.get_by_label(text)` | 高（表单字段） |
| `placeholder` | `page.get_by_placeholder(text)` | 中高 |
| `testid` | `page.get_by_test_id(...)`（等价现有 css，但语义明确） | 最高（契约字段） |

`element_locator.kind` 同步扩展。已有 1275 条元素**不动**（旧类型仍合法），新采集的元素优先语义定位。
唯一性要求不变：任一级多匹配即 `LOCATOR_NOT_UNIQUE`。

这一步是"定位器链"这个创新点能否成立的前提——只有一级 testid、一级 role、一级 label、一级 css 的链才叫降级；四级 css 只是"猜大一点"。

---

## 5. 数据模型（平台库 `gp_webautotest`）

```sql
-- 4.1 执行矩阵
ALTER TABLE task_case
  ADD COLUMN browser           VARCHAR(16) NOT NULL DEFAULT 'chromium',
  ADD COLUMN viewport          VARCHAR(16) NOT NULL DEFAULT '1440x900',
  ADD COLUMN engine_profile    VARCHAR(32) NOT NULL DEFAULT 'default';
ALTER TABLE case_result
  ADD COLUMN browser           VARCHAR(16) NOT NULL DEFAULT 'chromium',
  ADD COLUMN viewport          VARCHAR(16) NOT NULL DEFAULT '1440x900';
ALTER TABLE task
  ADD COLUMN quality_status    VARCHAR(8)  NULL,       -- PASS / WARN / FAIL
  ADD COLUMN quality_summary   JSON        NULL;       -- 按维度计数 + 门禁明细

-- 4.2 统一发现
CREATE TABLE finding (
  id            INT PRIMARY KEY AUTO_INCREMENT,
  created_at    DATETIME(6) NOT NULL,
  project_id    INT NOT NULL,
  task_id       INT NULL,
  case_result_id INT NULL,
  step_result_id INT NULL,
  dimension     VARCHAR(16)  NOT NULL,      -- VISUAL/LAYOUT/A11Y/PERF/RUNTIME/FUNCTIONAL
  rule_id       VARCHAR(96)  NOT NULL,
  severity      VARCHAR(8)   NOT NULL,      -- BLOCKER/MAJOR/MINOR/INFO
  target_key    VARCHAR(190) NOT NULL,
  fingerprint   CHAR(32)     NOT NULL,      -- sha256(dimension|rule_id|target_key)[:32]
  status        VARCHAR(10)  NOT NULL,      -- NEW/EXISTING/FIXED/ACCEPTED/IGNORED
  title         VARCHAR(200) NOT NULL,
  detail        JSON         NOT NULL,
  occurrences   INT          NOT NULL DEFAULT 1,
  first_seen_at DATETIME(6)  NOT NULL,
  last_seen_at  DATETIME(6)  NOT NULL,
  defect_id     INT NULL,
  INDEX ix_finding_fp (project_id, fingerprint, last_seen_at),
  INDEX ix_finding_task (task_id, dimension, severity)
);

-- 4.3 视觉基线与比对
CREATE TABLE visual_baseline (
  id          INT PRIMARY KEY AUTO_INCREMENT,
  created_at  DATETIME(6) NOT NULL,
  project_id  INT NOT NULL,
  baseline_key VARCHAR(190) NOT NULL,   -- page_key|viewport|browser|shot_name
  shot_name   VARCHAR(64) NOT NULL DEFAULT 'page',
  page_key    VARCHAR(96) NULL,
  viewport    VARCHAR(16) NOT NULL,
  browser     VARCHAR(16) NOT NULL,
  artifact_id INT NOT NULL,
  checksum    CHAR(64) NOT NULL,
  width       INT NOT NULL,
  height      INT NOT NULL,
  version     INT  NOT NULL DEFAULT 1,
  enabled     TINYINT NOT NULL DEFAULT 1,
  approved_by INT NULL,
  approved_at DATETIME(6) NULL,
  note        VARCHAR(255) NOT NULL DEFAULT '',
  UNIQUE KEY uq_baseline (project_id, baseline_key, version)
);

CREATE TABLE visual_diff (
  id            INT PRIMARY KEY AUTO_INCREMENT,
  created_at    DATETIME(6) NOT NULL,
  task_id       INT NOT NULL,
  case_result_id INT NOT NULL,
  step_result_id INT NULL,
  baseline_id   INT NULL,
  actual_artifact_id INT NOT NULL,
  diff_artifact_id   INT NULL,
  pixel_total   INT NOT NULL,
  pixel_diff    INT NOT NULL,
  diff_ratio    DECIMAL(10,6) NOT NULL,
  max_region_px INT NOT NULL DEFAULT 0,
  regions       JSON NOT NULL,          -- [{x,y,w,h,px}]
  threshold     DECIMAL(10,6) NOT NULL,
  passed        TINYINT NOT NULL,
  reason        VARCHAR(64) NOT NULL DEFAULT ''  -- SIZE_CHANGED / OVER_THRESHOLD / NO_BASELINE / PASS
);

-- 4.4 可访问性
CREATE TABLE a11y_scan (
  id            INT PRIMARY KEY AUTO_INCREMENT,
  created_at    DATETIME(6) NOT NULL,
  task_id       INT NOT NULL,
  case_result_id INT NOT NULL,
  url_path      VARCHAR(500) NOT NULL,
  standard      VARCHAR(24) NOT NULL,   -- wcag2a / wcag2aa / wcag21aa
  violation_count INT NOT NULL,
  by_impact     JSON NOT NULL,          -- {critical:0,serious:2,moderate:5,minor:9}
  raw           JSON NOT NULL
);

-- 4.5 布局审计
CREATE TABLE layout_audit (
  id            INT PRIMARY KEY AUTO_INCREMENT,
  created_at    DATETIME(6) NOT NULL,
  task_id       INT NOT NULL,
  case_result_id INT NOT NULL,
  viewport      VARCHAR(16) NOT NULL,
  url_path      VARCHAR(500) NOT NULL,
  overflow_x    TINYINT NOT NULL DEFAULT 0,
  scroll_width  INT NOT NULL DEFAULT 0,
  viewport_width INT NOT NULL DEFAULT 0,
  issue_count   INT NOT NULL DEFAULT 0,
  issues        JSON NOT NULL           -- [{kind,selector,rect,detail}]
);

-- 4.6 性能采样
CREATE TABLE perf_sample (
  id            INT PRIMARY KEY AUTO_INCREMENT,
  created_at    DATETIME(6) NOT NULL,
  task_id       INT NOT NULL,
  case_result_id INT NOT NULL,
  url_path      VARCHAR(500) NOT NULL,
  viewport      VARCHAR(16) NOT NULL,
  browser       VARCHAR(16) NOT NULL,
  ttfb_ms INT NULL, fcp_ms INT NULL, lcp_ms INT NULL,
  cls DECIMAL(8,5) NULL, tbt_ms INT NULL,
  dom_ready_ms INT NULL, load_ms INT NULL,
  request_count INT NULL, transfer_bytes INT NULL, long_tasks INT NULL,
  resources     JSON NULL
);

-- 4.7 缺陷闭环
CREATE TABLE defect (
  id            INT PRIMARY KEY AUTO_INCREMENT,
  created_at    DATETIME(6) NOT NULL,
  project_id    INT NOT NULL,
  code          VARCHAR(32) NOT NULL,   -- DEF-0001
  title         VARCHAR(200) NOT NULL,
  description   TEXT NOT NULL,
  dimension     VARCHAR(16) NOT NULL,
  severity      VARCHAR(8)  NOT NULL,
  status        VARCHAR(12) NOT NULL DEFAULT 'NEW',
                -- NEW/CONFIRMED/FIXING/FIXED/VERIFIED/REJECTED/CLOSED
  source_finding_id INT NULL,
  case_id       INT NULL,
  assignee_id   INT NULL,
  created_by    INT NOT NULL,
  confirmed_at  DATETIME(6), fixed_at DATETIME(6), verified_at DATETIME(6), closed_at DATETIME(6),
  UNIQUE KEY uq_defect_code (project_id, code)
);

-- 4.8 引用与配置扩展
ALTER TABLE project_profile
  ADD COLUMN quality_gate  JSON NOT NULL,   -- 门禁阈值
  ADD COLUMN inspector_cfg JSON NOT NULL,   -- 各检查器阈值/开关
  ADD COLUMN perf_budget   JSON NOT NULL;   -- 性能预算
```

**保留策略**：finding / a11y_scan / layout_audit / perf_sample 按 `task.created_at` 保留 180 天或最近 200 个任务；清理脚本用确定性谓词（`task_id IN (SELECT id FROM task WHERE finished_at < ?)`），不靠时间窗猜。

---

## 6. 各维度的技术方案与坑

### 6.1 视觉比对（最重的技术点）

**算法链**：

```
截图(bytes)
  → sha256 快路径（命中即 PASS，占日常 90% 以上，不解码）
  → 解码 RGBA → 尺寸一致性检查（不一致直接判 SIZE_CHANGED，不进入像素比对）
  → pixelmatch(YIQ, threshold=0.1) + 抗锯齿检测（AA 像素不计入差异）
  → 差异掩码 → 8-连通域标记 → 过滤 area<12px → 合并间距<8px 的近邻框
  → 双阈值判定：
        diff_ratio <= 0.001  且  max_region_px <= 400
  → 产出 diff.png（灰底 + 红色差异叠加）+ 每区域裁剪图
```

**为什么必须做抗锯齿检测**：Windows 上 Chromium 的次像素渲染对位置极敏感，一个 1px 的布局位移会让整段文字边缘全部"变红"，diff_ratio 直接飙到 3%。不做 AA 抑制，视觉回归在第一周就会被当成"不能用"。
实现参考 pixelmatch 的判据：某像素在两张图里相对邻居的方向相反，且两图该像素与各自邻居的差都超过阈值，则视为 AA 边缘。

**双阈值的必要性**：只看全局比例时，"一个 800×600 的白块"（4.8% ）和"整页文字轻微位移"（3%）会被同等对待；只看区域时，几十个小点会漏。两个条件同时约束，才能既抓住"一处明显变化"，又忽略"全局抖动"。

**采集前的稳定化**（每条都是踩过的坑）：

| 处理 | 做法 | 不做的后果 |
|---|---|---|
| 动画/过渡 | `screenshot(animations="disabled")` | Element Plus 的 fade 尚未结束，截到半透明态 |
| 光标 | `caret="hide"` | 输入框光标闪烁造成随机差异 |
| 字体 | `await document.fonts.ready` + 两次 rAF | 首帧用回退字体，宽度全变 |
| 加载遮罩 | 等 `.el-loading-mask` 消失 | 截到遮罩（`testing-conventions` 已记这条） |
| 滚动位置 | 截图前 `scrollTo(0,0)`，记录滚动容器状态 | 懒加载列表高度不同 |
| 动态内容 | 按页面配置的 CSS 选择器区域遮罩（时间、随机 ID、图表） | 每次都是"变化" |
| 缩放 | `scale="css"`（1 CSS px = 1 设备 px） | 换 DPI 的机器上一片红 |

**基线的四个维度**必须一起做键：`project + page_key + shot_name + viewport + browser`。
跨浏览器共用基线是视觉回归最常见的死法——Firefox 与 Chromium 的字体度量不同，共用基线等于每次必红。

**基线审批**：新增/变更基线必须显式"接收"（`approved_by`），不允许自动覆盖。
报告里对无基线的截图给 `reason=NO_BASELINE` 并列出，第一次跑完可以一键"全部接收为 v1"。

### 6.2 可访问性

- **离线**：`axe.min.js`（4.14.1，MPL-2.0，约 570 KB）内置到 `platform_app/worker/vendor/`，`page.add_script_tag(path=...)` 注入。不依赖网络，答辩现场不怕断网。
- **扫描范围**：`runOnly: {type: "tag", values: ["wcag2a","wcag2aa","wcag21aa"]}`；`rules` 可按项目配置禁用。
- **严重级映射**：`critical→BLOCKER`、`serious→MAJOR`、`moderate→MINOR`、`minor→INFO`。
- **存量基线**（关键）：Element Plus 组件库本身就会贡献大量 `color-contrast` 与 `aria-*` 违规。第一次扫描的结论当作**存量**写入 finding 的 `EXISTING`，之后只报**新增**。没有这一步，报告首屏就是 300 条违规，没人会看第二眼。
- **增量对比**：两次扫描的 `rule_id + 归一化选择器` 做差集 → "本次新增 3 条 serious"。

### 6.3 布局审计

页面内一次 `evaluate` 完成，返回结构化问题列表，不做截图：

| 检查 | 判据 | 严重级 |
|---|---|---|
| 横向溢出 | `documentElement.scrollWidth > innerWidth + 1`；列出 `right > innerWidth` 的元素 | MAJOR |
| 元素被遮挡 | 对交互元素取中心点 `elementsFromPoint`，栈顶不是自身或后代 | MAJOR |
| 触控目标过小 | button/a/input 的 `rect.width < 44 或 height < 44` | MINOR |
| 文本截断 | `scrollWidth > clientWidth + 1` 且 `overflow ∈ {hidden, ellipsis}` | MINOR |
| 字号过小 | `fontSize < 12px` 的可见文本节点 | MINOR |
| 固定层遮挡 | `position:fixed` 且面积 > 视口 20% | INFO |

视口矩阵：`1920x1080 / 1440x900 / 1024x768 / 768x1024 / 390x844`。
中后台系统在 768 与 390 下必然出问题——这正是可被发现的真实缺陷来源。

### 6.4 性能

注入时机必须是 **context 级 init script**（`page.add_init_script`），否则 PerformanceObserver 拿不到早于注入的条目：

```js
// 采集：navigation timing、paint、LCP、CLS、longtask
window.__GP_PERF__ = { lcp: 0, cls: 0, longtask: [], ... };
new PerformanceObserver(list => { for (const e of list.getEntries()) window.__GP_PERF__.lcp = Math.max(...) })
  .observe({type: 'largest-contentful-paint', buffered: true});
```

**一个必须说清楚的诚实边界**：SUT-A 的前端跑在 Vite dev server 上，指标含 HMR 与未压缩模块的开销，**绝对值没有参考意义**。
所以性能维度按两种口径呈现：

1. **相对预算**（默认，用于门禁）：与同环境上一次运行的基线比，`LCP` 涨幅 > 20% 或 `TBT` 增加 > 100ms 即报 `perf.regression`；
2. **绝对值**（附录，用于论文数据）：单独起一份 `vite build` + 静态服务的实例（新端口，不进日常链路），在那里测一次真实数值。

把"dev server 不能测绝对性能"写进局限，比假装测出来更可信。

### 6.5 运行时守卫（性价比最高的一项）

`page.on("console" / "pageerror" / "requestfailed" / "response")` 收集，先进环形缓冲，用例结束时归并：

| 事件 | 处理 |
|---|---|
| `console.error` | 去重后计入 `runtime.console_error`，detail 存 `{text, location, count}` |
| `pageerror` | 一律 `MAJOR`（未捕获异常在真实用户那里就是白屏） |
| `requestfailed` | 排除 `net::ERR_ABORTED`（正常取消）与 HMR/WS |
| `response.status >= 500` | `MAJOR`；4xx 只统计不上报（RuoYi 的 403 走 body，已在外部脚本覆盖） |

**噪音白名单**必须是项目级配置（`inspector_cfg.runtime.ignore`），按正则匹配 URL 与 message。
这条功能的实际价值：RuoYi 的 `vue-router` 重复导航、`Element Plus` 的弃用警告、缺失图标 404 会立刻暴露；而它们不会让任何断言失败。

### 6.6 视频与 trace

| 证据 | 开关 | 成本 | 用途 |
|---|---|---|---|
| 视频（webm） | 失败用例必录 / 可全量 | 运行 +20% | 答辩演示、复现"闪一下"的问题 |
| trace.zip | 失败用例 | 运行 +10%、体积大 | DOM 快照时间线，`npx playwright show-trace` 打开 |

视频存 `storage/videos/<task>/<case_result>.webm`，通过 `Artifact` 登记；报告页用 `<video>` 直接播。
trace 只存失败用例，作为可下载附件——它需要 Playwright 自带查看器，不强行内嵌。

### 6.7 录制器

目标：在真实系统上点几下，生成一条能跑绿的用例。

**形态**：独立进程 `scripts/recorder/agent.py`（headed Chromium），事件写 JSONL；平台侧轮询读取并实时生成草稿。

**事件 → 关键字映射**：

| 事件 | 关键字 | 备注 |
|---|---|---|
| 导航 | `OPEN_PAGE` | 按 URL path 匹配页面库 `page_key`，匹配不到则建草稿页面 |
| click | `CLICK` | 若目标在 `select` 内则记 `SELECT` |
| input/change | `INPUT` | 只记 `change` 后的最终值，不记每次键入 |
| select 变更 | `SELECT` | 从 `aria-controls` 面板取 label |
| 表单提交/按钮点击后 URL 变化 | 追加 `WAIT {kind:url_contains}` | 自动补等待，避免录制用例必红 |

**定位器推断（按优先级，逐条在页面内做唯一性校验，只保留唯一的）**：

```
data-testid → id → role + accessible name → label → name 属性 → placeholder
→ 文本精确匹配（button/a 且长度 < 30）→ 带 nth-of-type 的 CSS 路径（最后手段）
```

校验函数：`document.querySelectorAll(sel).length === 1`（文本类用 `getByText` 计数）。
**推断不出唯一候选就不生成元素**，让用户补——生成一条"看起来有元素、实际跑不通"的用例比不生成更糟。

### 6.8 元素健康度与用例体检

| 指标 | 数据来源 | 用途 |
|---|---|---|
| 降级率 | `step_result.locator_level > 1` 占比 | > 30% 标"建议修主定位器" |
| 失败率 | 该元素的步骤 FAIL 占比 | > 20% 标"定位器可能已失效" |
| 最后成功时间 | `max(finished_at) where PASS` | 超过 30 天未成功 → 待复核 |
| 用例断言密度 | 每用例 `ASSERT` 步骤数 | 0 断言 = 空转用例；只看 `visible` = 弱断言 |
| 硬等待 | `WAIT{kind:fixed}` 的用例 | 列出并建议改状态等待 |
| 共享元素 | 同一 element 被 N 条用例使用且会变异 | 提醒夹具耦合风险 |

这组指标几乎不需要新增采集——`step_result` 里已经有了，只是没人读。**用已有数据做出新结论，是成本最低的加分项。**

### 6.9 覆盖率

| 覆盖率 | 定义 | 现有数据够不够 |
|---|---|---|
| 页面覆盖 | 有 `OPEN_PAGE` 的 `page_key` / 全部启用页面 | 够（`step_result.snapshot` 里有 page 键） |
| 元素覆盖 | 被任一用例引用的 `element_key` / 全部启用元素 | 够（`test_case_step.element_id`） |
| 关键路径覆盖 | 人工标注的关键路径（如"借用全链路"）是否都有一条通过用例 | 需新增一张 `critical_path` 表 |

---

## 7. 界面：四张页面

现在的工作区是 6 个 Tab 的 CRUD（页面/元素/状态/用例/模板/任务/环境），信息架构是"编辑资产"。
需要补的是"读结论"——四张页面：

| 页面 | 内容 | 为什么要 |
|---|---|---|
| **运行报告** `/runs/:id` | 顶部双结论条 → 维度分栏（功能/视觉/布局/可访问/性能/运行时）→ 失败步骤时间线（截图+console+network+视频）→ 证据导出 | 一次运行到底怎么样，一屏说完 |
| **项目看板** `/projects/:id/dashboard` | 五维雷达 + 30 天趋势（通过率/耗时/新增 finding/视觉变更/a11y 新增/性能预算达成）+ 覆盖率 + 缺陷漏斗 | 答辩主视觉 |
| **视觉审阅** `/projects/:id/visual` | 基线列表（缩略图）+ 待审变更（三图对照 + 区域框）+ 批量接收 | 视觉回归的日常操作面 |
| **缺陷** `/projects/:id/defects` | 列表 + 详情（关联 finding/用例/运行/证据）+ 状态流转 + 回归验证 | 闭环的载体 |

**图表选型**：引入 `echarts`（`~1MB` gzip 后约 350KB）。雷达、趋势、热力图三种图手写 SVG 需要 2–3 天且难看，用现成库是对的。
前端新增 4 个视图 + 3 个组件（`FindingList` / `VisualCompare` / `TrendChart`），复用现有 Element Plus 风格。

---

## 8. 路线图

> 每个阶段结束必须满足：**全量回归与改造前一致**（功能结论不回退）+ **本阶段验收项可复现**。

### Phase 0 · 地基（5–7 天）

| 内容 | 产物 |
|---|---|
| `finding` 模型 + 迁移 + 三态计算 | `m20261203_finding` |
| `Recorder`（console/network/pageerror） | `worker/recorder.py` |
| `BrowserSession` 抽取（现在内联在 `runtime.execute_task` 里） | `worker/session.py` |
| `Inspector` 基类 + 注册表 + 异常隔离 | `worker/inspectors/base.py` |
| 执行矩阵骨架（browser/viewport 列 + 展开） | `task_case` 迁移 |
| 双结论条 + 维度分栏骨架 | `RunReport.vue` |

验收：58 用例全量回归 **结果与改造前逐条一致**；每个用例多出 console/network 记录；关闭全部 Inspector 时运行耗时不高于改造前 10%。

### Phase 1 · 视觉回归（10–14 天）

基线管理（表 + API + 审阅页）→ 采集稳定化 → pixelmatch + 连通域 → 双阈值 → 三图报告 → 批量接收。

验收：
1. 人为把某页按钮改色 → 报 1 条 `VISUAL / MAJOR`，区域框命中按钮；
2. 不做任何改动连跑 3 次 → **0 条视觉 finding**（这是硬指标）；
3. 现有 58 用例全绿不变，仅多出视觉结论。

### Phase 2 · 可访问性 + 布局（6–8 天）

axe 离线内置 → `A11Y_SCAN` 关键字 + 自动扫描 → 存量基线 → 规则×页面矩阵；
布局审计脚本 → 视口矩阵执行 → 问题列表。

验收：SUT-A 的 5 个页面扫出违规且首轮即建立存量基线；把窗口改到 768 宽度能稳定报出溢出元素。

### Phase 3 · 功能关键字扩容（8–10 天）

新关键字：`SCROLL / HOVER / DBLCLICK / KEY / UPLOAD / DOWNLOAD / FRAME / WAIT_NETWORK / MOCK / SOFT_ASSERT`
新断言：`attr_equals / css_equals / checked / enabled / focused / table_cell / count_at_least`
语义定位：`role / label / placeholder / testid`
控制台与网络守卫断言：`JOURNEY_CLEAN`

验收：用新关键字把 B 的**送样、危化品、准入**三条链写成界面闭环（补上现在只有接口探针的空白）。

### Phase 4 · 录制与资产健康（10–14 天）

录制器 → 定位器推断与唯一性校验 → 草稿用例；
元素健康度页；用例体检（断言密度/硬等待/共享元素）；覆盖率三张表。

验收：在 SUT-A 上录一条"登录→台账筛选→导出"，**不手改**直接跑绿；平台给出元素健康度 Top10 与 3 条可执行的修复建议。

### Phase 5 · 缺陷闭环 + 趋势 + 看板（10–12 天）

`defect` 表 + 状态机 + 从 finding 一键提缺陷；回归验证自动挂接；
定时回归（Worker 内置调度）；趋势与看板；单文件 HTML 报告导出。

验收：提 3 个缺陷并走完 `NEW→FIXED→VERIFIED`；看板能画出 14 天趋势（需先积累数据，从 Phase 1 起就每天跑一次夜跑）。

### Phase 6 · 实验与论文素材（10 天，与 P1 并行开始）

见第 9 章。每个实验的原始数据、脚本、结论表都要落 `docs/evidence/`。

### Phase 7 · 可选（8–12 天）

- 跨浏览器矩阵（Firefox 157 / WebKit 27.2，需 `playwright install`，约 +400MB）
- 视觉基线按浏览器分开存（Firefox 与 Chromium 的字体度量不同，共用基线必红）

> 原计划的"失败归因助手"已删除，理由见 §1.4 与 §10。

**总计核心 60–70 人日，含 P7 约 80 人日。**

---

## 9. 实验设计（论文第六、七章的骨架）

| 编号 | 实验 | 方法 | 产出表/图 |
|---|---|---|---|
| **E1** | 可移植性 | 同一套 15 条用例跑 A / 校区制变体 / B 三套 Profile | 复用率、换元素率、SKIP 率、降级率；三变体 PASS/FAIL/SKIP 三列表 |
| **E2** | 检出能力 | 向 SUT 注入 20 个缺陷（功能 8 / 视觉 4 / 布局 3 / a11y 3 / 性能 2），逐维度注入、单维度开启 | 检出率矩阵（维度 × 缺陷类别）、漏检清单 |
| **E3** | 误报与稳定性 | 无改动连跑 10 轮 | 各维度误报数、flaky 率、finding 三态分布（应全为 EXISTING） |
| **E4** | 效率 | 环境恢复耗时、单用例耗时、检查器开关对比 | 恢复 ms 分布、平台开销占比 |
| **E5** | 平台自身质量 | `pytest` 覆盖、前端 vitest、契约校验、ruff | 覆盖率、用例数、契约一致性 |
| **E6** | 跨浏览器一致性 | 12 条冒烟用例 × Chromium/Firefox/WebKit | 三维结果矩阵、渲染差异分布、定位器失效清单 |

**E2 是整篇论文最有力的一张表**。它直接回答"你的平台有没有用"：
注入 20 个缺陷，各维度按设计检出对应类别，且**交叉检出**（a11y 的对比度缺陷也被视觉差分区捕捉）本身就是可以讨论的发现。

**缺陷注入必须可复现**：每个缺陷一个 `patch` 文件 + 一键注入/回滚脚本，落在 `scripts/experiment/mutants/`。这也顺带证明了测试平台的可重复性。

---

## 10. 明确不做（写进局限章节）

| 不做 | 理由 |
|---|---|
| 接口/数据库/性能压测进平台 | 与"以 UI 为中心"冲突；这些已由 `scripts/audit/` 的 42 条不变量与 13 项 B 复核覆盖，两套互补 |
| 多 Worker 并行与分布式 | 单 Worker 串行是明确边界；硬加会引入大量不稳定，答辩时是减分项 |
| 任意 Web 系统通用化 | 适配层只承诺 RuoYi 类中后台；写清边界比吹通用更可信 |
| **任何不可解释的智能组件** | 见 §1.4：LLM 归因、AI 生成用例、黑盒打分一律不做。答辩时被问"这个结论怎么来的"答不上来，代价远大于收益 |
| 移动端原生/小程序 | 离题 |
| 视觉回归的跨机器一致性 | 基线绑定"本机渲染"，跨机器必然漂移；写进局限，并用 `viewport+browser` 键约束 |

---

## 11. 风险与对策

| 风险 | 影响 | 对策 |
|---|---|---|
| 视觉比对误报 | 一周内被弃用 | 同机同渲染 + 动画/光标/字体/遮罩四件套 + AA 抑制 + 双阈值 + **连跑 3 次 0 误报**作为验收门槛 |
| axe 噪音淹没报告 | 无人看 | 首轮建立存量基线，只报新增；规则集按项目裁剪 |
| dev server 性能不可比 | 数据被质疑 | 只用"相对预算"进门禁，绝对值单列附录并标注环境 |
| 矩阵组合爆炸 | 单 Worker 跑不动 | 矩阵默认 1×1，全矩阵只在里程碑跑 |
| 检查器拖慢执行 | 回归变慢 | 每个 Inspector 可关；E4 量化开销；截图走 hash 快路径 |
| 录制器生成跑不通的用例 | 反噬信任 | 页面内即时唯一性校验，推不出唯一候选就不生成 |
| 数据量增长 | 报表变慢 | 保留策略 + 复合索引，见 §5 |
| 论文工作量看起来不够 | 评审扣分 | M1/M2/M3 三模型各配实验；六维 × 四页面 × 七阶段本身就是工作量 |

---

## 12. 附录：新增依赖与离线资源

| 依赖 | 版本 | 用途 | 安装方式 |
|---|---|---|---|
| `pillow` | 13.0.0 | PNG 解码、裁剪、diff 图合成 | `pip --python .venv install` |
| `numpy` | 2.5.5 | 像素矩阵运算（diff/连通域） | 同上 |
| `axe-core` | 4.14.1（MPL-2.0） | 可访问性规则引擎，**离线内置** 570KB | 下载后放 `worker/vendor/axe.min.js` |
| `echarts` | 5.x | 看板图表 | `npm i echarts` |
| Playwright Firefox / WebKit | 157.0 / 27.2 | 跨浏览器矩阵（P7） | `python -m playwright install firefox webkit` |

> 本机 `venv` 由 uv 创建且**没有 pip**；已核实可用 `C:\Python315\python.exe -m pip --python D:\GP-WebAutoTest\.venv install ...` 定向安装（cp312 win_amd64 wheel 存在）。
> `requirements.lock` 需同步更新，避免下一台机器装不出来。

---

## 13. 决策记录（2026-12-03）

| 问题 | 决定 | 影响 |
|---|---|---|
| 答辩周期 | 时间充裕，不设截止压力 | P7（跨浏览器）保留在范围里，排在 P6 之后 |
| "UI 测试"的界定 | 卡得很松，以 UI 为中心即可 | 六维叙事合法，不需要改口成"测试"措辞；论文可直接用"质量评估" |
| 是否要 AI 组件 | **不做** | P7 的归因助手删除；改为 §1.4 的可解释性硬约束 |

---

## 14. P0 落地记录（2026-12-03）

| 项 | 状态 | 证据 |
|---|---|---|
| `finding` 表 + 三态 | ✅ | 迁移 `m20261203_finding`；`tests/test_findings.py` 12 条 |
| 指纹与归一化 | ✅ | 数字/UUID/时间抹平后同指纹；`test_digest_ignores_volatile_parts` |
| 质量门禁 | ✅ | 新增 BLOCKER/MAJOR → FAIL；11 条 MINOR → WARN；存量→PASS |
| Recorder（console/pageerror/5xx/失败请求） | ✅ | 真实 Chromium：`tests/test_recorder.py` |
| Inspector 注册表与异常隔离 | ✅ | `worker/inspectors/`；未实现维度不装配 |
| 任务收尾写质量结论 | ✅ | `findings.finalize_quality`，FIXED 只在正常完成任务里判 |
| API + 契约 | ✅ | `GET /tasks/{id}/findings`、`GET /projects/{id}/findings`；OpenAPI 56 路径 |
| 整链验收 | ✅ | `test_worker_produces_quality_failure_while_function_stays_green`：功能 PASS + 质量 FAIL |
| 真实系统采集 | ✅ | 运行日志 `CASE_RUNTIME`：单页 309 / 316 个请求，0 控制台错误（Vite dev 按模块发请求） |

**未做（P0 剩余）**：`BrowserSession` 抽取、执行矩阵列、报告页前端骨架。
**已知边界**：`FUNCTIONAL` 维度暂不产出 finding（功能性失败已由 `CaseResult` 表达，
重复记录只会让人分不清该看哪个）；矩形尺寸类问题（视觉位移）要等 P1 的像素比对。

### 14.1 两个必须记住的实现细节

1. **三态必须按"每个指纹的最新一行"判定**。旧行不会因为后来被判 FIXED 而失效，
   按"任意行"取基线会让同一个问题每次运行都生成一条 FIXED，形成自我循环。
2. **采集前要泵事件**。`Budget.pause()` 用 `time.sleep`，而 Playwright 同步 API 只在
   调用它时派发事件；收尾前不 `wait_for_timeout(50)`，最后几百毫秒的错误会凭空消失。
   这条已被 `runtime.settle()` 固化。

---

## 15. P1 落地记录（2026-12-03）

| 项 | 状态 | 证据 |
|---|---|---|
| 像素比对算法 | ✅ | `visual_diff.py`；9 条合成图测试（同图、色块、双块、噪声、近色、尺寸不符、渲染） |
| 截图稳定化 | ✅ | `visual.stabilize`：回顶 / 字体就绪 / 两次 rAF / 等 `.el-loading-mask` 消失 |
| 基线版本链 | ✅ | `visual_baseline`；键 = 页面+镜头+视口+浏览器 |
| 视觉发现 | ✅ | `visual.pixel_diff` / `visual.size_changed`，MAJOR，detail 带区域与产物 |
| 接收为新基线 | ✅ | `POST /visual-diffs/{id}/accept` → 版本 +1，历史保留 |
| 真实系统零误报 | ✅ | 同一页连跑两次：0 视觉发现、0 visual_diff；日志 `哈希一致 1 / 像素比对 0` |
| 改动可检出 | ✅ | 夹具用例改 420×200 色块 → 差异区域 w≥300 h≥150，功能仍 PASS 而质量 FAIL |

**P1 的已知边界**：

- 真实 RuoYi 页面两次截图**逐字节一致**，所以日常走的是哈希快路径；像素比对由"内容确实变了"
  的用例覆盖。这不是缺陷，反而说明这台机器上的渲染是确定的。
- 未做：按视口/浏览器分列的矩阵报告（等 Phase 7 的矩阵执行）。
- 未测：单页取镜的实际耗时开销（`settle_ms` 上限 800ms），需要在 E4 里量化。

### 15.1 界面落地（2026-12-03）

| 页面 | 内容 |
|---|---|
| 工作台 →「视觉基线」 | 基线 6 条 / 待审 / 已接收统计；待审变更表（多选 + 批量接收）；基线版本列表（缩略图）；三图对照（基线 \| 实拍 \| 差异）；基线大图 |
| 运行报告 | 双结论条（功能 / 质量）、门禁理由、按维度列发现、视觉比对区（实拍 + 差异图 + 接收） |

### 15.2 真机检出实验（E2 的第一次预演）

人为往 SUT-A 的 `index.scss` 追加 `.app-main{background:#f0c8c8}`，跑两条用例：

| 页面 | 差异比例 | 像素 | 判定 |
|---|---|---|---|
| `device.list` | 13.968% | 181029 | MAJOR |
| `dashboard.member` | 45.442% | 588928 | MAJOR |

任务 356：**功能 PASS + 质量 FAIL**；三图对照的区域 `x=200 y=84 w=1234 h=816` 与实拍吻合。
接收 → 还原 → 再接收，最终基线 v3 与原样一致，下一轮 2 条 FIXED、0 条新增。

**灵敏度边界（必须写进论文的局限）**：`#fff2f2` 的背景改动**没有被检出**。
YIQ 距离 61 < 阈值 352（`35215 × 0.1²`），属于设计上要忽略的细微色差。
调灵敏度调 `color_threshold`；`ratio_threshold` 管的是"多少像素变了"，两者不可互换。

---

## 16. P2 落地记录：执行矩阵 + 布局审计 + 无障碍（2026-12-03）

| 项 | 状态 | 证据 |
|---|---|---|
| 执行矩阵 | ✅ | `o20261203_matrix`；`TaskInput.viewports/browsers`；提交时展开；`tests/test_matrix.py` 9 条 |
| 浏览器预检 | ✅ | 未安装的引擎在提交阶段就 400，不让整批任务在 Worker 里失败 |
| 布局审计 | ✅ | `layout.py` 六条判据；`tests/test_layout.py` 3 条 |
| 无障碍 | ✅ | axe-core 4.14.1 离线内置；`tests/test_a11y.py` 5 条 |
| 界面 | ✅ | 「执行任务」页签增加视口多选 |

### 16.1 真机结果（任务 359）

SUT-A 项目 17、用例 87、视口 1440x900 + 768x1024：

```
功能结论 PASS（2/2）        质量结论 FAIL（新增 19）
A11Y   15：6 BLOCKER / 7 MAJOR / 2 MINOR
LAYOUT  4：1 MAJOR（768 横向溢出）/ 3 MINOR（触控目标 17 处、固定层 1 处）
```

检出的都是真实缺陷：`aria-required-children`、`aria-required-parent`、`image-alt`、
`color-contrast`、`html-has-lang`、`meta-viewport`，以及**只在 768 宽出现的横向溢出**。
最后这条是矩阵存在的全部意义：只跑 1440 永远看不见。

### 16.2 两条口径

1. **矩阵在提交时展开**。每条 TaskCase 的冻结快照自包含（名字带视口、变量带视口），
   否则"这条结果属于哪个视口"只能靠外部推断。
2. **无障碍按视口分别记录**。代价是同一规则在两个视口各出一条；收益是区分"只在窄屏失败"的问题。
   默认矩阵是单视口，日常不会翻倍。

### 16.3 已知边界

- 只有横向溢出是 MAJOR。触控目标、截断、字号、遮挡在真实中后台里噪音较大（图标按钮、
  表格省略号都是设计如此），定 MINOR 只提醒不阻断。要收紧就改 `inspector_cfg.layout`。
- 跨浏览器矩阵未启用：Firefox / WebKit 尚未 `playwright install`。

---

## 17. P2 收尾：性能维度 + 项目看板（2026-12-03）

### 17.1 性能（第六维）

context 级 init script 装 PerformanceObserver，`OPEN_PAGE` 后采一次：
TTFB / DOM / load / FP / FCP / LCP / CLS / TBT / 请求数 / 传输字节，落 `perf_sample`。

| 规则 | 判据 | 级别 |
|---|---|---|
| `perf.lcp_regressed` | LCP > 上次 × 1.5 **且** 多 300ms | MAJOR |
| `perf.tbt_regressed` | TBT 比上次多 150ms | MINOR |
| `perf.transfer_regressed` | 传输 > 上次 × 1.5 **且** 多 500KB | MINOR |

**双条件是必须的**：单看比例，`80ms → 130ms` 会被判成 62% 退化；
单看增量，`3000ms → 3300ms` 又不该报警。两个条件同时成立才报。

第一次采样只入库不判定——没有基线就没有"退化"。

### 17.2 看板

`GET /projects/{id}/dashboard?days=30` 返回四类聚合：运行与门禁、按维度 × 状态的发现、
维度干净率、页面与元素覆盖。前端 `ProjectDashboard.vue` 用手写 SVG 画雷达与折线
（不引入图表库：两个图形各三十行，比 1MB 的依赖更好解释也更好维护）。

**维度干净率**的定义：`100 × (1 − 该维度出现过新增的运行数 / 有质量结论的运行数)`。
一句话——这个维度有多少比例的运行是干净的。功能维度改用用例通过率。

历史真机快照（2026-11，项目 17；该内容后来已清空重建，数字仅作实验记录）：73 次运行、576 条用例、通过率 90.1%、
新增 25 / 已修复 17、门禁 PASS 14 / FAIL 6、覆盖 10/40 页面、45/518 元素；
六维得分 90.1 / 98.6 / 98.6 / 93.2 / 100 / 100。

### 17.3 又两个真问题

1. **随机 id 打散了三态**。Element Plus 渲染出的 `#el-id-1234-2` 每次不同，
   axe 的指纹跟着变，于是每轮都"新增 1 条、修复 1 条"。归一化里抹掉 `#el-id-*` 后消失。
2. **审计跑在页面稳定之前**。异步渲染的进度条让同一条规则时有时无。
   审计前统一 `wait_for_stable`（字体就绪 + 两次重绘 + 250ms 静默），
   连跑三次后 A11Y 稳定为 7 条存量、0 新增、0 修复。

这两条的共性：**误报几乎从来不是算法错，而是"观察的时刻不对"或"比较的键不稳定"。**

---

## 18. 缺陷闭环（2026-12-04）

### 18.1 一个缺陷是一条带指纹的断言

工单不是一段文字，它在立项时把来源发现的 `fingerprint` 复制过来：

```
DEF-0001  a11y.image-alt  BLOCKER  da96223c139713d2bc37fb8e1fb6f3ee
```

于是"修好了没有"不需要人判断——**下一次运行里这个指纹有没有再出现**，就是答案。

状态机：

```
NEW ──▶ CONFIRMED ──▶ FIXING ──▶ FIXED ──▶ VERIFIED ──▶ CLOSED
 │           │            │          │           │
 └──▶ REJECTED ◀──────────┴──────────┴───────────┘
                                       FIXED / VERIFIED 可退回 FIXING
```

同一指纹只允许一个未关闭的工单；问题在后续运行里已经消失的发现会被拒绝立项——
否则同一处问题被提三次，看板永远对不上数。

### 18.2 自动验证的三条证据

`auto_verify(task_id)` 只认同时满足三条的工单：

1. 任务是 `COMPLETED`（中断的任务没跑完，不能当证据）；
2. 这次运行**跑到过**该缺陷对应的用例（别的用例跑绿了不算）；
3. 该指纹在这次运行里**没有以 NEW/EXISTING 出现**。

第 3 条有两个坑，都踩过：

- **FIXED 只会产出一次**。三态模型对同一个问题只在"消失的那一次"写一行 FIXED，
  所以"又出现了 FIXED 行"这个判据永远等不到第二回。判据必须是**缺席**。
- **本次的 FIXED 行表示问题消失**。第一版把它算进"指纹仍存在"，于是每次都被自己挡住。

### 18.3 闭环必须挂在状态落库之后

`auto_verify` 读的是 `Task.status`。挂在状态更新之前，它读到旧值（RUNNING），
永远不触发。第一次实测就是这样：缺陷停在「待验证」，跑完了也不动。

### 18.4 端到端实测

```
发现 a11y.image-alt（sidebar-logo）  →  DEF-0001  →  确认 → 修复中 → 待验证
改 SUT：Sidebar/Logo.vue 的两处 <img> 补 alt
跑任务 373：COMPLETED，指纹未再出现  →  自动 VERIFIED（验证任务 373）
还原 SUT：SHA256 一致，git status 干净
```

这是"测试—缺陷—回归"闭环的全部证据：**改代码 → 跑一次 → 工单自己变成已验证**。

### 18.5 范围调整：跨浏览器裁掉

只承诺 Chromium。`TaskInput.browsers` 已移除，传了就 400。
数据库保留 `browser` 列，因为视觉基线与性能采样都按它分键，将来要开不用改结构。
理由只有一条：**一个"看起来支持 Firefox"的字段，会让人以为兼容性被测过了。**

---

## 19. 定时回归：任意间隔，且绝不重叠（2026-12-04）

### 19.1 两条硬约束

1. 间隔任意——演示不可能等到第二天，20 秒也得能跑。
2. **第一次没跑完，第二次绝对不许开始**。

第 2 条如果靠"查一下有没有在跑，没有就排"来实现，就有竞态：两个调度器同时查到"没在跑"，
然后各排一个。所以这里用了两层，一层结构、一层数据库。

### 19.2 第一层：调度器住在 Worker 里

Worker 是串行的。它的循环是 `claim → 执行 → claim`，而 tick 只在 **claim 返回空**
（手上真的没活）的那一步执行：

```python
task_id = claim(self.worker_id)
if task_id:      self.execute_task(task_id)
elif once:       break
else:            self.tick_schedules(); self.stop.wait(0.5)
```

排出来的任务下一轮立刻被自己 claim 走。**跑完之前，进程根本回不到 tick 那一步。**
重叠不是"被禁止"，而是"没有代码路径能做到"。

### 19.3 第二层：唯一索引当锁

```sql
regression_run.open_slot    -- 跑着时 = 计划 id，跑完置 NULL
UNIQUE (open_slot)          -- MySQL 允许多个 NULL，所以关闭后不占槽位
```

两个调度器同时插入，第二个直接撞约束。`fire()` 捕获 `IntegrityError` 后返回 `None`，
本轮放弃——调度本该宽容。

### 19.4 手动触发同样受约束

`POST /schedules/{id}/run-now` 在上一轮没结束时返回 **409 REGRESSION_BUSY**，
不排队、不等待。演示时可以随时点，但绝不会插出第二轮并发。

### 19.5 静默死亡与自愈

Worker 如果崩在"任务收尾"和"释放槽位"之间，槽位会永久残留：
计划在、开关是开的、下次运行时间也正常，就是再也不跑。
`tick()` 每次先调 `recover_stale()`——把所有终态任务对应的 open 行收回。

这类"看起来一切正常却不动"的故障，比报错难查得多，所以必须自愈而不是靠人发现。

### 19.6 实测

间隔 25 秒，连续 16 轮：

```
t+  0s 立即执行 → #374
t+  0s 再点一次 → 409 REGRESSION_BUSY
t+ 44s #375 起 → 52s 完成
t+ 72s #376 起 → 80s 完成
...
任意时刻 open_slot 非空的行最多一行
```

**一个被实测纠正的预期**：原以为"间隔比单轮耗时短就会跳过"，实测不会——
慢轮次结束时下一次的到点时间早过了、槽位也释放了，于是**立刻接着跑**（间隔成了下限，不是节拍）。
"跳过"只发生在残留槽位这种异常情形，这也正是要补 `recover_stale` 的原因。
UI 文案据此改成了："上一轮没结束就不会开第二轮；单轮比间隔还慢时会连着跑，不会排队堆积。"

---

## 20. Word 验收报告（2026-12-04）

### 20.1 为什么是 docx

网页报告适合排查，不适合归档。答辩、评审、交付要的是能打印、能贴进附录、能签字的文档。
用 python-docx 生成而不是"生成 HTML 让人自己另存"：docx 的分页与表格断行可控，
评审还能直接在上面改。

### 20.2 一条硬规则：只读库，不重算

报告复用 `task_report()` 的同一份数据（执行结论、质量结论、六维计数）。
**页面上写 A、文档里写 B** 是最难查的一类错误，归档件尤其不能出这种问题。

### 20.3 六节结构

| 节 | 内容 |
|---|---|
| 一、结论 | 执行结论 / 质量结论 / 各自依据 |
| 二、六维质量 | 每维的新增 / 存量 / 已修复 / 合计 |
| 三、发现明细 | 维度、规则、严重级、状态、次数、现象 |
| 四、视觉比对 | 基线号、差异比例、差异像素、最大区域、结论 |
| 五、缺陷关联 | 编号、标题、严重级、状态、**验证任务号** |
| 六、性能与环境 | 每页 FCP/LCP/DOM/请求数/传输量 + 任务起止时间 |

第五节的验证任务号是关键：那份文档里直接写着"这个缺陷是哪一个任务验证过的"，
闭环证据可以整段贴进论文附录，不需要再补一句说明。

### 20.4 实现细节

- 字体必须同时设 `run.font.name` 与 `w:eastAsia`，否则中文在 Word 里会掉字体。
- 前端下载走同一个 axios 实例（`responseType: "blob"`），自动带 Bearer 与 401 刷新逻辑；
  用 `<a download>` 触发保存，不用 `window.open`（后者带不上 Authorization 头）。

---

## 21. 看板升级：缺陷趋势与回归稳定性（2026-12-04）

### 21.1 缺陷趋势

| 指标 | 口径 |
|---|---|
| 未关闭 | 状态属于 NEW / CONFIRMED / FIXING / FIXED 的工单数 |
| 累计 | 项目内全部工单数 |
| 中位闭环时长 | 从 `created_at` 到 `verified_at` 的中位数，只统计真的走完验证的工单 |
| 每日折线 | 当天立项数 / 当天验证数 |

中位而不是平均：工单数量少的时候，一条搁置很久的工单会把平均值拉得毫无意义。

### 21.2 回归稳定性

| 指标 | 口径 |
|---|---|
| 连续通过 | 从最近一轮往前数，连续 `quality_status = PASS` 的轮次 |
| 通过率 | PASS / (PASS + WARN + FAIL)，只算有质量结论的轮次 |
| 单轮均耗时 | `finished_at − fired_at` 的均值 |
| **重叠次数** | 任一轮的开始时间早于同一计划上一轮的结束时间，就算 1 次 |

**`overlaps` 是 §19 那套调度方案的验收指标。** 设计上它恒为 0；
一旦不是 0，说明"结构上不可能重叠 + 唯一索引兜底"这两层至少坏了一层。
这比在论文里写一句"我们保证了不重叠"有力得多——它是一个每个项目都能自己验的数。

真机：37 轮、完成 36、失败 1、通过率 94.6%、连续通过 19 轮、单轮均耗时 16.0s、**overlaps = 0**。
那 1 条失败是环境恢复期间的那一轮，没有被洗掉。

### 21.3 两个渲染细节

- **单日数据时折线画不出东西**。三条趋势线都补了数据点圆点，
  否则"有卡片、没内容"最容易被当成 bug（截图里就能看到这个差别）。
- **状态标签按固定顺序渲染**，不跟 JSON 键序走。否则会出现
  "已关闭 0 已确认 0 待验证 0 修复中 0"这种读不下去的顺序。

---

## 22. 关键字扩容（2026-12-04）

从 9 个扩到 14 个。每个关键字要落地**四处**：参数 Schema、执行器、`keyword` 表里的一行、帮助文本。
缺一处，它在界面上要么点不出来，要么点了报错——这类"半个功能"比没有更糟。

| 关键字 | 参数 | 关键约束 |
|---|---|---|
| `HOVER` | 无 | 元素必须声明 HOVER 动作 |
| `SCROLL` | element / top / bottom / delta | 只有 element 模式引用元素 |
| `UPLOAD` | files[]、clear | 路径只能是 `uploads/` 下的相对路径 |
| `FRAME` | main / enter，by=url/name | 必须拿到真实的 Frame |
| `WAIT_NETWORK` | idle / response | idle 超时不算失败 |

### 22.1 作用域靠换根

`Engine.scope`：主文档返回 `page`，进了 iframe 返回 `frame`。所有基于定位器的动作
（click / input / select / assert / hover / upload）都从 `scope` 解析，
于是**没有给任何一个动作写两套实现**。

### 22.2 上传必须有根

放开绝对路径，等于给平台加了一个"任意读本机文件"的入口。所以：
相对路径 → 拼到 `storage/uploads` 下 → resolve 后必须仍在根内 → 文件必须存在。
越界 / 绝对路径 / 文件缺失各有独立错误码，测试也各覆盖一条。

### 22.3 等网络要先看缓冲

典型用法是"点一下 → 等那个请求回来"，而 `WAIT_NETWORK` 执行时响应往往已经到达。
只监听未来事件就得靠时序碰运气，所以 Engine 常驻一个 200 条的响应缓冲：
先找最近 30 秒内的匹配项，找不到再等新事件。证据里用 `reused` 标出这次是复用还是新等到的。

### 22.4 三个坑

1. **`keyword.code` 是 varchar(10)**，`WAIT_NETWORK` 放不下。更关键的是
   `test_case_step.keyword_code` 和 `step_result.keyword_code` 也是 10——
   只改主表，写步骤时直接 DataError。三处必须一起改。
2. **`StepInput.keyword_code` 是 Literal 枚举**。Schema 里加了、执行器加了，
   但请求入口的枚举没加，结果 API 直接 400。这是"四处缺一处"的典型。
3. **Worker 是长驻进程**。改了 Schema 不重启 Worker，新关键字在提交时通过校验、
   到执行时 KeyError，被兜底成 `INVALID_SNAPSHOT`——看起来像"快照坏了"，
   实际是"进程还是旧的"。重启后才正常。

### 22.5 真机验证

项目 17 新增用例「关键字验证 · 滚动与等网络」，四步全 PASS：

```
step 1 OPEN_PAGE   PASS
step 2 SCROLL      PASS   mode=bottom
step 3 SCROLL      PASS   mode=top
step 4 WAIT_NETWORK PASS  {"kind":"idle","settled":true}
```

`WAIT_NETWORK` 的证据里带着 `settled`，说明它真的等到了网络安静，而不是空跑一步。

---

## 23. 用例编写体验（2026-12-04）

### 23.1 起点是一个硬伤

编辑器里写死 6 个关键字（`StepEditor.vue:26`），而平台有 14 个。
`OPEN_PAGE`、`LOGIN`、`EXTRACT` 和 §22 新增的 5 个，在下拉里根本选不到。
这类"扩了后端忘了前端"的错，只要还允许前端硬编码就会再犯。

### 23.2 表单由 Schema 投影

`frontend/src/schema.ts` 把关键字的 JSON Schema 投影成表单字段：

| 形状 | 渲染 |
|---|---|
| `boolean` / `integer` / `string` | 开关 / 数字框 / 文本框 |
| `enum` | 下拉 |
| `array` | 可输入多个的标签框 |
| `oneOf`（对象分支） | 先选分支（中文名），再渲染该分支字段 |
| `oneOf`（文本 / 凭据 / 术语） | "来源"下拉 + 值输入 |

配一条**遍历所有关键字**的测试：断言每个分支的每个字段都落进六种形状之一。
认不出的形状直接红——静默渲染成空输入框，是这类"Schema 驱动"最常见的失败方式。

### 23.3 编辑体验

- 行内展开编辑，不再一步一个弹窗
- 拖拽排序（HTML5 原生，零依赖），保留上移/下移做键盘可达
- 每步一行人话摘要：`打开页面「普通用户工作台」`、`断言「登录按钮」文本等于「成功」`
- 元素选择器带搜索，选项里直接显示定位器与允许操作
- 选了元素就只列它允许的关键字——选错了跑不起来
- 客户端预校验：缺元素 / 缺必填 / 元素不允许该操作，当场红字

### 23.4 单步试运行

`POST /test-cases/{id}/probe`：跑到第 N 步，返回每步证据 + 一张截图。

| 维度 | 任务 | 试运行 |
|---|---|---|
| 排队 | 要 | 不要 |
| 占环境 | 要租约 | 不租（只读池里 FREE 的环境地址） |
| 记录 | 进任务与证据 | 不进任务记录，产出不进任务证据 |
| 反馈 | 分钟级 | **约 1.3 秒** |

**环境解析必须与正式运行一致**：只读 `EnvironmentConfig.base_url` 会打到过期端口
（实测配置 18080、实际 18090）。所以 probe 用和任务同一套规则——优先取环境池里
FREE 的那个，不租；池里全忙时返回 `busy: true`。

### 23.5 一个真实发现

那条用例没写登录步骤。`OPEN_PAGE` 返回 PASS，但截图停在登录页——
导航本身没错，只是没登录。这种"步骤绿了、页面不对"的问题，
以前要等整条用例跑完看报告才发现；现在点一下"试运行到此"就看见了。

### 23.6 两个被真机打回来的判断

1. **行级校验必须是纯函数**。第一版复用"当前编辑步"的 `oneOf` 判据去校验**每一行**，
   列表里其它行调用时判据是 null，整页白屏（`Cannot read properties of null`）。
   改成 `(keyword, params) → 分支` 现算。
2. **模板保存要用服务端的元信息**。用 `props` 里的旧 name 会把用户刚改的标题覆盖回去，
   所以加载时记住服务端返回的模板对象，保存时用它。
