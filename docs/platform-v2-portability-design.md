# 测试平台 v2 · 可移植化改造设计

> 状态：**P0 / P1 已实施（2026-11-29）**，夹具方案待定向，P2 待做；实施清单见第 11、12 章
> 目标读者：本人 / 导师 / 答辩评审
> 适用范围：**高校实验室资产管理类中后台系统**（RuoYi 系及同类），不承诺任意 Web 系统
> 关联文档：`docs/testing-conventions.md`（用例编写规范）、`DECISIONS.md`（仍然生效的决策）

---

## 1. 背景与目标

### 1.1 为什么现在要改

平台当前已经跑通「元素库 → 关键字 → 任务 → 证据 → 用例隔离」这条链路，14 条用例全绿。但这套资产**只对当前这一套 SUT 有效**：

- 侧边栏一改（例如去掉「设备附件档案」、新增「校区管理」），步骤里的路由直接失效；
- 组织层级一变（学校 → 校区 → 系 → 实验室），部门树相关用例全部不匹配；
- 状态文案一换（「已批准」→「审批通过」），断言误报；
- 角色命名一换（`asset_manager` → `dept_admin`），登录步骤找不到账号。

### 1.2 目标（可验证）

1. **一套用例集，多个变体运行**：同一批用例可在「本校变体」与未来的「校区制变体」上执行，输出 PASS / FAIL / **SKIP(缺能力)** 三列。
2. **变体差异只落在配置**：换一套 SUT 时，理想情况下只改 Profile + 元素库，**不改用例步骤**。
3. **可度量**：每次运行都能回答「多少用例直接复用、多少需要换元素、多少因缺模块跳过」。

### 1.3 非目标（本期不做，写进局限）

- 任意 Web 系统通用（适配层只覆盖同类中后台的共性）；
- 跨浏览器（仅 Chromium）；
- 并行分片、定时调度、CI 触发；
- 视觉回归、视频录制、DOM 快照全量留存；
- 性能压测。

---

## 2. 现状诊断

### 2.1 用例里的硬编码（实测）

| 类别 | 现在的写法（实例） | 换变体后的结果 |
|---|---|---|
| 路由 | `OPEN {path:"/asset/loan"}`，`page.path` 未被步骤引用 | 路由移动即失效 |
| 定位器 | `[data-testid="loan-approve"]` | 对方无 `data-testid` 全废 |
| 状态文案 | `ASSERT text_contains "已批准"` | 文案不同即误报 |
| 角色 | `login("manager")` → secret 名 `manager.username` | 角色体系不同则找不到账号 |
| 组织层级 | 隐含两级「学校→系」，部门树按两层点击 | 三级树点不到叶子 |
| 模块存在性 | 默认「附件档案/安全检查/盘点」都存在 | 缺模块直接 FAIL（应为 SKIP） |

### 2.2 平台能力缺口

| 维度 | 现状 |
|---|---|
| 关键字 | 6 个，全 UI：`OPEN / CLICK / INPUT / SELECT / WAIT / ASSERT` |
| 变量 | 仅 `TASK_ID / RUN_ID / CASE_RUN_ID`，无「从页面/响应提取」 |
| 断言 | visible / hidden / text_equals / text_contains / value_equals / url_contains |
| 参数化 | 无（一条用例一套数据） |
| 套件/依赖 | 无（依赖关系靠 `case_ids` 顺序隐式表达） |
| 夹具 | 无（靠外部 Python 脚本，平台不感知） |
| 重试/flaky | 无 |
| 报告 | 任务详情页内视图，无导出 |

### 2.3 结论

**模型可复用，用例不可移植。** 项目 → 页面 → 元素 → 用例 → 任务这套六层模型是对的，缺的是「用例与具体系统之间的那一层适配」。

---

## 3. 目标架构

### 3.1 分层

```
┌─────────────────────────────────────────────┐
│ 用例（业务语义，不含任何 SUT 专有字符串）        │
│  OPEN_PAGE device.list                       │
│  LOGIN reviewer                              │
│  CLICK device.list.approveButton             │
│  ASSERT device.list.firstRow.status = status.approved │
└───────────────────┬─────────────────────────┘
                    │ 绑定（按 project）
┌───────────────────▼─────────────────────────┐
│ Profile（变体配置，一个 SUT 变体一份）           │
│  base_url / login_strategy / org_depth       │
│  capabilities[] / terms{} / role_bindings{}  │
└───────────────────┬─────────────────────────┘
                    │ 解析
┌───────────────────▼─────────────────────────┐
│ 实现层（每变体一份）                            │
│  页面路由表 / 元素定位链 / 数据集 / 夹具提供者    │
└─────────────────────────────────────────────┘
```

### 3.2 逻辑键规范

| 键 | 形态 | 示例 |
|---|---|---|
| `page.key` | `域.对象` 小写点分 | `device.list`、`loan.detail`、`inventory.task` |
| `element.key` | `page.key.语义名` | `device.list.approveButton`、`device.list.firstRow` |
| `term.key` | `域.字段.取值` | `status.loan.approved`、`status.maintenance.processing` |
| `capability` | `模块.动作` | `module.archive`、`module.transfer`、`org.multi_campus` |
| 逻辑角色 | 业务角色，非账号 | `reviewer`、`applicant`、`auditor`、`technician` |

规则：

- 用例步骤只允许出现 key，**不允许出现 `/asset/...`、`data-testid`、中文状态词**；
- key 由元素库维护界面的「逻辑键」字段承载，不写进步骤快照；
- key 一旦发布不可改名，只能新增别名（避免历史任务解析失败）。

### 3.3 Profile 结构（草案，YAML 便于阅读，落库为 JSON）

```yaml
project: 17
variant_code: CAMPUS_A            # 变体标识
base_url: http://127.0.0.1:18080
login_strategy:
  kind: form                      # form | form_captcha | token
  page: login.form
  fields:
    username: login.form.account
    password: login.form.password
  submit: login.form.submitButton
  success: app.workspace
org_depth: 2                      # 学校→系；3 表示学校→校区→系
locator_strategy:                 # 元素解析顺序
  - testid
  - role_text
  - xpath
capabilities:
  - module.loan
  - module.maintenance
  - module.reservation
  - module.transfer
  - module.scrap
  - module.safety
  - module.inventory
  - module.archive
terms:
  status.loan.approved: 已批准
  status.loan.rejected: 已拒绝
  status.maintenance.processing: 处理中
role_bindings:
  reviewer:   { secret: manager }      # → manager.username / manager.password
  applicant:  { secret: teacher }
  auditor:    { secret: auditor }
  technician: { secret: technician }
```

### 3.4 能力声明与 SKIP 语义

- 用例声明 `requires: [module.archive]`；
- 执行前比对 `profile.capabilities`：
  - 全部满足 → 正常执行；
  - 缺少任一 → 用例结果记 `SKIPPED`，`error_code = CAPABILITY_MISSING`，`message` 写明缺哪个能力；
- **SKIP 不算失败**，但必须在报告里单独成列，且计入「可移植性」统计；
- 任务状态仍为 `COMPLETED`（只要没有 FAIL）。

这条机制是「别的学校没有附件档案」的正解：不写两套用例，也不用 `if 存在才跑` 的脚本判断。

### 3.5 定位器链与降级

元素改为「一个 key，多条定位器」：

| 优先级 | 类型 | 示例 | 命中后记录 |
|---|---|---|---|
| 1 | `testid` | `[data-testid="loan-approve"]` | `locator_level=1` |
| 2 | `role_text` | `button:has-text("批准")` | `locator_level=2` |
| 3 | `xpath` | `//button[contains(.,"批准")]` | `locator_level=3` |

规则：

- 逐级尝试，命中即用；命中级别写入 `step_result`；
- 第 2、3 级命中时仍然执行，但打「降级」标记，用于度量**元素库稳定性**（降级率高 = 该元素该修了）；
- 唯一性要求不变：任一级多匹配即失败（`LOCATOR_NOT_UNIQUE`），不回退。

### 3.6 登录抽象

`LOGIN` 关键字，参数只有**逻辑角色**，具体怎么登由 Profile 决定：

```
LOGIN { role: reviewer }
```

- `form`：按 `login_strategy.fields` 填账号密码 → 提交 → 等 `success` 元素；
- `form_captcha`：预留（验证码识别不纳入本期，遇到则 SKIP 并记录 `CAPTCHA_REQUIRED`）；
- `token`：预留（直接注入 localStorage / Cookie）。

好处：登录这类「每变体都不同」的步骤，从每条用例 6 步压缩成 1 步，且换系统只改 Profile。

### 3.7 术语字典

- 只覆盖**状态、结果、提示**这类会被断言或输入的固定文案；
- 断言写法：`ASSERT element.statusText { text_equals: {term: status.loan.approved} }`；
- 未登记 term 视为配置错误（`TERM_MISSING`），不允许退化成中文字面量；
- 字典由 Profile 维护，变更需记录（术语变更往往意味着业务改版）。

### 3.8 变量与提取

新增运行变量表（一次 task 一份，case 之间可选择共享或隔离）：

| 来源 | 写法 | 用途 |
|---|---|---|
| 内置 | `{{TASK_ID}}` `{{RUN_ID}}` `{{CASE_RUN_ID}}` | 造数标记、证据命名 |
| 提取 | `EXTRACT { element: loan.list.firstRow.code, var: LOAN_CODE, pattern: "JY\\d{11}" }` | 拿到新建单号，供后续步骤/接口复用 |
| 数据集 | `{{dataset.assetCode}}` | 数据驱动注入 |
| 常量 | Profile 里的 `vars` | 环境相关常量（实验室名等） |

有了提取，链路用例不必再依赖「预置固定编号」，这是可重复性的前提。

### 3.9 数据驱动

- `dataset` 定义一组行（列名即变量名）；
- 用例可绑定一个 dataset：执行时 **一行 = 一次 case_run**；
- 报告按「用例 × 数据集行」展开，失败定位到具体行；
- 适用于：筛选条件组合、异常输入、多角色登录、不同实验室。

### 3.10 套件与依赖

- `suite`：可复用的用例组合（冒烟集 / 全量集 / 权限集 / 移植性验证集）；
- `case_dependency`：显式声明「B 依赖 A 产出的变量」，执行器据此排序；缺依赖直接 SKIP 并说明，不靠 `case_ids` 顺序。

### 3.11 夹具生命周期

用例声明 `fixture: loan_pending`，平台负责：

1. 执行前调用该变体的 fixture provider 的 `setup()`（返回本次对象标识，写入变量）；
2. 用例执行；
3. 无论成败调用 `cleanup()`，并做**残留检查**（按前缀查询，残留则记 `FIXTURE_RESIDUE` 并告警）；
4. 清理结果进入证据包。

Provider 由变体实现（当前这套 SUT 是一个 Python 模块，第二套可以是另一个模块或 SQL 模板）。

### 3.12 度量与证据

每次运行记录：

| 指标 | 来源 |
|---|---|
| 通过率 / 失败率 / 跳过率 | `case_result` |
| 定位降级率 | `step_result.locator_level > 1` 占比 |
| 失败归因 | 分类：`LOCATOR / ASSERTION / TIMEOUT / ENV / SCRIPT / CAPABILITY` |
| flaky 率 | 同批重复执行 N 轮，同用例状态不一致的比例 |
| 单用例耗时分布 | `case_result.duration_ms` |
| 证据包 | zip：截图 + 步骤 JSON + 运行日志 + 结论 |

---

## 4. 数据模型变更（MySQL DDL 草案）

> 平台库 `gp_webautotest`，走 Flask-Migrate 迁移；下面只列新增与变更，不含回滚语句（迁移文件里补）。

```sql
-- 4.1 变体配置（与 project 1:1）
CREATE TABLE project_profile (
  id            INT PRIMARY KEY AUTO_INCREMENT,
  project_id    INT NOT NULL UNIQUE,
  variant_code  VARCHAR(64)  NOT NULL,
  org_depth     TINYINT      NOT NULL DEFAULT 2,
  login_strategy JSON        NOT NULL,
  locator_strategy JSON      NOT NULL,
  capabilities  JSON         NOT NULL,
  vars          JSON         NULL,
  created_at    DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at    DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  CONSTRAINT fk_profile_project FOREIGN KEY (project_id) REFERENCES project(id)
);

-- 4.2 术语字典
CREATE TABLE term (
  id         INT PRIMARY KEY AUTO_INCREMENT,
  project_id INT NOT NULL,
  term_key   VARCHAR(96)  NOT NULL,
  term_value VARCHAR(190) NOT NULL,
  remark     VARCHAR(255) NULL,
  UNIQUE KEY uk_term (project_id, term_key),
  CONSTRAINT fk_term_project FOREIGN KEY (project_id) REFERENCES project(id)
);

-- 4.3 逻辑角色绑定
CREATE TABLE role_binding (
  id         INT PRIMARY KEY AUTO_INCREMENT,
  project_id INT NOT NULL,
  role_key   VARCHAR(64) NOT NULL,   -- reviewer / applicant / auditor ...
  secret_name VARCHAR(96) NOT NULL,  -- 已存在的 secret_config.name 前缀
  UNIQUE KEY uk_role (project_id, role_key),
  CONSTRAINT fk_role_project FOREIGN KEY (project_id) REFERENCES project(id)
);

-- 4.4 页面/元素逻辑键
ALTER TABLE page    ADD COLUMN page_key    VARCHAR(96) NULL AFTER name,
                    ADD UNIQUE KEY uk_page_key (project_id, page_key);
ALTER TABLE element ADD COLUMN element_key VARCHAR(128) NULL AFTER name,
                    ADD UNIQUE KEY uk_element_key (page_id, element_key),
                    ADD COLUMN locator_level TINYINT NOT NULL DEFAULT 1;

-- 4.5 定位器链（一个元素多条）
CREATE TABLE element_locator (
  id         INT PRIMARY KEY AUTO_INCREMENT,
  element_id INT NOT NULL,
  priority   TINYINT NOT NULL,          -- 1 最高
  kind       VARCHAR(16) NOT NULL,      -- testid | role_text | xpath | css
  value      VARCHAR(1024) NOT NULL,
  UNIQUE KEY uk_locator (element_id, priority),
  CONSTRAINT fk_locator_element FOREIGN KEY (element_id) REFERENCES element(id)
);

-- 4.6 数据集
CREATE TABLE dataset (
  id         INT PRIMARY KEY AUTO_INCREMENT,
  project_id INT NOT NULL,
  code       VARCHAR(64) NOT NULL,
  columns    JSON NOT NULL,
  UNIQUE KEY uk_dataset (project_id, code)
);
CREATE TABLE dataset_row (
  id         INT PRIMARY KEY AUTO_INCREMENT,
  dataset_id INT NOT NULL,
  row_no     INT NOT NULL,
  values_json JSON NOT NULL,
  enabled    TINYINT NOT NULL DEFAULT 1,
  UNIQUE KEY uk_row (dataset_id, row_no),
  CONSTRAINT fk_row_dataset FOREIGN KEY (dataset_id) REFERENCES dataset(id)
);
ALTER TABLE test_case ADD COLUMN dataset_id INT NULL,
                      ADD COLUMN requires_json JSON NULL,
                      ADD COLUMN fixture_code VARCHAR(64) NULL;

-- 4.7 套件与依赖
CREATE TABLE suite (
  id INT PRIMARY KEY AUTO_INCREMENT,
  project_id INT NOT NULL,
  code VARCHAR(64) NOT NULL,
  name VARCHAR(128) NOT NULL,
  UNIQUE KEY uk_suite (project_id, code)
);
CREATE TABLE suite_case (
  suite_id INT NOT NULL, case_id INT NOT NULL, sort_no INT NOT NULL DEFAULT 0,
  PRIMARY KEY (suite_id, case_id)
);
CREATE TABLE case_dependency (
  case_id     INT NOT NULL,
  depends_on  INT NOT NULL,
  var_name    VARCHAR(64) NULL,
  PRIMARY KEY (case_id, depends_on)
);

-- 4.8 运行结果扩展
ALTER TABLE case_result ADD COLUMN skip_reason VARCHAR(190) NULL,
                        ADD COLUMN dataset_row_no INT NULL,
                        ADD COLUMN failure_category VARCHAR(24) NULL;
ALTER TABLE step_result ADD COLUMN locator_level TINYINT NULL,
                        ADD COLUMN resolved_locator VARCHAR(512) NULL;
```

---

## 5. 关键字变更

| 关键字 | 状态 | 说明 |
|---|---|---|
| `OPEN_PAGE` | 新增 | 参数 `{page: "device.list"}`，路由由 page 表解析 |
| `LOGIN` | 新增 | 参数 `{role: "reviewer"}`，策略走 Profile |
| `EXTRACT` | 新增 | 从元素文本/属性/URL 提取，写入运行变量 |
| `ASSERT` | 扩展 | 新增 `count`、`text_matches`(正则)、`attr_equals`、`table_cell`、`term` 取值 |
| `WAIT` | 扩展 | 新增 `url_change`、`loading_gone` |
| `OPEN` | 保留 | 仅用于非业务页（如直接打开登录页），业务导航一律走 `OPEN_PAGE` |
| `CLICK/INPUT/SELECT` | 不变 | 元素解析改走定位器链 |

参数解析顺序：`字面量 → {{var}} → {term:key} → {page:key} → {element:key}`。

---

## 6. 引擎改动点

1. **变量上下文**：Task 级字典 + Case 级字典；`EXTRACT` 写入 Case 级，可选提升到 Task 级。
2. **解析器**：元素/页面/术语三类引用统一解析，解析失败给明确错误码（`ELEMENT_KEY_UNKNOWN` / `PAGE_KEY_UNKNOWN` / `TERM_MISSING`）。
3. **定位器链**：逐级尝试 + 命中级别记录 + 唯一性校验保持不变。
4. **SKIP 传播**：能力不足 / 依赖缺失 / 验证码 → 用例 SKIP，任务继续。
5. **失败归因**：异常分类映射到 `failure_category`，供度量与报告分组。
6. **夹具钩子**：用例执行前后调用 provider，记录返回值与清理结果。

---

## 7. 现有资产迁移计划

| 步骤 | 动作 | 产出 |
|---|---|---|
| 1 | 给 40 个页面补 `page_key`（脚本按名称映射） | page_key 覆盖率 100% |
| 2 | 给 607 个元素补 `element_key`，关键元素配 2~3 级定位器 | 定位链覆盖核心 60 个元素 |
| 3 | 14 条用例的 `OPEN path` → `OPEN_PAGE` | 路由不再出现在步骤里 |
| 4 | 20 处中文状态断言 → `{term: ...}` | 断言零中文字面量 |
| 5 | 登录 6 步 → `LOGIN` 1 步 | 每条用例少 5 步 |
| 6 | 用例打 `requires`（附件/盘点/调拨/安全…） | SKIP 机制生效 |
| 7 | 回归：同一任务迁移前后 PASS 数一致 | 14/14 |

---

## 8. 实施阶段与验收

### P0（地基，必须先做）

- Profile 表 + 解析器 + `OPEN_PAGE` / `LOGIN` / 术语字典 + 定位器链 + SKIP 机制
- 验收：
  1. 14 条用例迁移后仍 14/14；
  2. 步骤中 0 处 `/asset/...`、0 处 `data-testid`、0 处中文状态词；
  3. 人为删掉 `module.archive` 能力 → 相关用例 SKIP 而非 FAIL；
  4. 人为改一条定位器主键 → 降级到第 2 级仍通过，且 `locator_level=2` 有记录。

### P1（可用性）

- `EXTRACT` + 变量 + 数据集 + 套件/依赖 + 夹具生命周期
- 验收：
  1. 一条用例 × 5 行数据集全部执行，报告按行展开；
  2. 链路用例通过 `EXTRACT` 拿单号，不再依赖预置编号；
  3. 夹具自动 setup/cleanup，残留检查为 0；
  4. 套件可保存并重复执行。

### P2（度量与交付）

- 重复执行 N 轮 + flaky 统计 + 失败归因 + 证据包导出 + 菜单扫描器（工具）
- 验收：
  1. 同一批用例跑 5 轮，输出 flaky 表（含 0 flaky 的结论也算结果）；
  2. 证据包 zip 可下载并包含截图/步骤/日志/结论；
  3. 菜单扫描器能对当前 SUT 生成 40 个页面候选，人工确认后入库。

---

## 9. 风险与取舍

| 风险 | 影响 | 对策 |
|---|---|---|
| 适配层膨胀 | 每个变体都要维护 Profile + 元素库，成本随变体数线性上升 | 变体数控制在 2~3 个；元素库用扫描器半自动生成 |
| 术语字典维护 | 字典与真实文案漂移，断言假通过 | 字典变更需提交 diff；断言失败信息里输出实际文案 |
| SKIP 滥用 | 用 SKIP 掩盖真实故障 | SKIP 只允许由 `capabilities` 与 `captcha` 触发，代码层白名单 |
| 定位器链掩盖脆弱 | 降级命中悄悄通过，元素库长期不修 | 降级率进报告，超过阈值（如 30%）标记「元素待修」 |
| 迁移期双轨 | 新旧写法混用，规范失效 | P0 完成后加静态检查：步骤里出现 `/` 开头路径直接拒绝保存 |

---

## 10. 附录：两个变体的 Profile 对照

| 项 | 变体 A（当前 SUT） | 变体 B（校区制，未来） |
|---|---|---|
| base_url | `http://127.0.0.1:18080` | `http://127.0.0.1:18090` |
| org_depth | 2（学校→系） | 3（学校→校区→系） |
| capabilities | 含 `module.archive`、`module.safety` | 无 `module.archive`，有 `org.multi_campus` |
| `status.loan.approved` | 已批准 | 审批通过 |
| `device.list` 路由 | `/asset/device` | `/lab/assets/device` |
| 登录页 | `.login-form` 账号密码 | 账号密码 + 验证码（本期 SKIP） |

同一批用例在这两个变体上的预期输出：

```
变体 A：PASS 12 / FAIL 0 / SKIP 2（依赖 module.archive 的用例跳过）
变体 B：PASS 10 / FAIL 0 / SKIP 4（缺 archive、验证码相关）
```

这张表就是论文「可移植性」章节的核心实验结果。

---

## 11. P0 实施清单（2026-11-29）

### 11.1 已落地

| 项 | 实现 | 位置 |
|---|---|---|
| 表结构 | `project_profile` / `term` / `role_binding` / `element_locator`；`page.page_key`、`element.element_key`、`test_case.requires`、`case_result.skip_reason/failure_category`、`step_result.locator_level/resolved_locator` | 迁移 `a20261129_p0` |
| 关键字 | `OPEN_PAGE {page}`、`LOGIN {role}`；`ASSERT`/`INPUT` 的 `expected`/`value` 支持 `{term: key}` | `contracts.py`、`engine.py` |
| 解析与冻结 | 提交任务时把页面键冻结成路由、把角色冻结成账号/密码凭据与四个元素、把术语冻结成实际文案，快照仍然自包含 | `validation.py` |
| 定位器链 | 主定位器为第 1 级，`element_locator` 按 priority 依次降级（最多 4 条）；命中级别写入 `step_result.locator_level`，命中值写入 `resolved_locator` | `engine.py` `find()/unique()` |
| SKIP | 用例 `requires` 与 `profile.capabilities` 比对，缺失则用例与步骤整体 `SKIPPED`，`skip_reason=CAPABILITY_MISSING:<能力>`，任务仍 `COMPLETED` | `task_service.py`、`runtime.py` |
| 失败归因 | `LOCATOR / ASSERTION / TIMEOUT / ENV / SCRIPT` 五类写入 `case_result.failure_category` | `runtime.py` |
| API | `GET/PUT /projects/{id}/profile`、`POST /projects/{id}/terms`、`DELETE /terms/{id}`、`POST /projects/{id}/roles`、`DELETE /roles/{id}`；页面/元素支持 `page_key`/`element_key`，元素支持 `locators` | `api.py` |
| 契约 | `docs/api/openapi.yaml`、`keyword-schemas.json` 重新导出（39 条路径 / 8 个关键字） | `scripts/export_contract.py` |

### 11.2 数据迁移结果（项目 17）

- 40 个页面全部有 `page_key`（`login.form`、`device.list`、`loan.list`、`inventory.list` …）；
- 登录四件套有 `element_key`：`login.form.account`、`login.form.password`、`login.form.submit`、`app.workspace`；
- Profile：`RUOYI_LAB_A`，`org_depth=2`，10 项能力，登录策略指向上述四个元素键；
- 8 个逻辑角色绑定：`reviewer→manager`、`applicant→teacher`、`auditor→auditor`、`technician→technician` 等；
- 9 条术语：`status.loan.approved=已批准`、`status.maintenance.processing=处理中` 等；
- 15 条用例改写：**15 个 `LOGIN` + 15 个 `OPEN_PAGE`，步骤里 0 处字面路由**，原 6 步登录压成 1 步，总步数 168 → 96。

### 11.3 验收证据

| 验收项 | 结果 |
|---|---|
| 迁移后全量回归 | 任务 216：14/14 PASS |
| 能力缺失 | 移除 `module.inventory` 后跑盘点用例 → `SKIPPED`，`CAPABILITY_MISSING:module.inventory` |
| 主定位器失效 | 把 `device-page` 主定位器改成不存在的 testid，加第 2 级兜底 → 用例 PASS，`locator_level=2`，`resolved_locator=css=[data-testid="device-page"]` |
| 自动化测试 | `pytest` 89 passed（新增 `tests/test_p0_portability.py` 4 条） |
| 数据清理 | 夹具 `--clean` 后 `PH2` 残留：设备 0 / 借用 0 |

### 11.4 已知边界（P1 处理）

- 元素键目前只覆盖登录四件套；其余元素仍以 `element_id` 引用，元素键全量回填放到 P1（与 UI 编辑一起做）。
- `LOGIN` 只实现表单策略；验证码与 Token 策略保留枚举但会以 `CAPTCHA_REQUIRED` 跳过。
- `EXTRACT`、数据集、套件、夹具生命周期、flaky 统计仍在 P1/P2。

---

## 12. P1 实施清单（2026-11-29）

### 12.1 运行变量与 EXTRACT

| 项 | 实现 |
|---|---|
| `EXTRACT {var, source, attr?, pattern?, group?}` | `source` 支持 `text / value / attr / url`；`pattern` 为正则 search，`group` 取捕获组 |
| 变量作用域 | 本次用例运行，初始为 `TASK_ID / RUN_ID / CASE_RUN_ID`（数据集行会再注入列值） |
| 冻结策略 | 提交时只替换内置变量；`EXTRACT` 产出的变量以 `${NAME}` 原样留在快照里，执行时由引擎替换 |
| 校验 | 保存步骤时按「先声明后使用」校验占位符；未声明直接 400 |
| 健壮性 | 带 `pattern` 的提取在步骤预算内轮询，避免列表异步渲染导致空文本误判 |

验收：任务 224 `034·变量·台账编号提取并回填筛选` 12 步全绿，证据里记录 `DEVICE_CODE=2017-FX-0004`。

### 12.2 数据集

| 项 | 实现 |
|---|---|
| 表 | `dataset(project_id, code, name, columns)` + `dataset_row(dataset_id, row_no, values_json, enabled)` |
| 绑定 | `test_case.dataset_id`；保存步骤时把列名纳入允许变量 |
| 展开 | 提交任务时「一行 = 一个 TaskCase + 一个 CaseResult」，`case_name` 追加「· 第 N 行」，`dataset_row_no` 落库 |
| API | `GET/POST /projects/{id}/datasets`、`GET/PATCH/DELETE /datasets/{id}`、`GET/PUT /datasets/{id}/rows`（行号必须从 1 连续） |

验收：任务 218 一条用例 × 3 行 → 3 条结果全 PASS；全量回归任务 225 共 18 条结果（16 用例，其中数据集用例占 3 条）全 PASS。

### 12.3 套件

- `suite(project_id, code, name)` + `suite_case(suite_id, case_id, sort_no)`；
- `TaskInput` 新增可选 `suite_id`，提交时按 `sort_no` 展开为 `case_ids`；
- API：`GET/POST /projects/{id}/suites`、`GET/PATCH/DELETE /suites/{id}`、`GET/PUT /suites/{id}/cases`。
- 验收：套件 `smoke_034`（工作台/台账/借用）→ 任务 221 按序 3/3 PASS。

### 12.4 用例依赖

- `case_dependency(case_id, depends_on)`；保存时拒绝自依赖与成环；
- 提交时按依赖做拓扑排序；
- 依赖不在本批次 → 用例 `SKIPPED`，`skip_reason=CASE_DEPENDENCY_MISSING:<id>`；
- 依赖在本批次但未 PASS → 执行前 `SKIPPED`，`skip_reason=CASE_DEPENDENCY_FAILED`。
- 验收：任务 219（前置故意失败）→ 依赖方 SKIPPED(CASE_DEPENDENCY_FAILED)；任务 220（只提交依赖方）→ SKIPPED(CASE_DEPENDENCY_MISSING:104)。

### 12.5 度量与契约

- `pytest` 93 passed（新增 `tests/test_p1_variables.py` 4 条：未声明变量拒绝、EXTRACT 声明、数据集展开、套件与依赖跳过）；
- OpenAPI 重新导出：**51 条路径**，新增 datasets / suites / dependencies 全部登记。

### 12.6 未完成：夹具生命周期（需要先定方案）

原计划 P1 收尾做「用例声明 `fixture_code`，平台负责 setup/cleanup 与残留检查」。三种实现路线各有代价，需先定向：

| 方案 | 做法 | 代价 | 风险 |
|---|---|---|---|
| A. 平台直连被测算据库 | 在项目凭据里加一条 `sut.dsn`，夹具用 SQL 模板 setup/cleanup | 实现最快，一次 1–2 天 | 平台持有被测库口令，安全边界变宽 |
| B. 平台调被测系统 HTTP 接口 | 夹具 = 一组 `{method, path, body}`，用角色凭据换 token 后执行 | 不碰数据库，边界干净 | 需要被测系统提供足够的造数接口，部分对象造不出来 |
| C. 夹具 = 隐藏的「准备用例」 | 用现有 UI 步骤组成 setup/teardown 两步任务，平台只负责排序与残留检查 | 复用现有引擎，零新概念 | 造数慢，废弃对象清理仍需脚本 |

当前 034 的写链路仍由 `scripts/seed/fixtures_batch2.py` 外部脚本准备与清理（跑前 `python scripts/seed/fixtures_batch2.py`，跑后 `--clean`），验证过残留为 0。

---

## 13. P2 实施（2026-11-29）

| 能力 | 实现 |
|---|---|
| 重复执行 | `TaskInput.repeat`（1–10）；提交时每个用例展开为 N 条 `TaskCase`，`case_name` 追加「第 N 轮」，`task.repeat_count`、`task_case.repeat_no`、`case_result.repeat_no` 落库 |
| flaky 统计 | `GET /reports/flaky?project_id=&days=`：按（用例，数据行）聚合多轮结果；同一用例同时出现 PASS 与 FAIL/INTERRUPTED 即标记 flaky |
| 失败归因 | `GET /reports/attribution?project_id=&days=`：结果总数/失败数、按 `failure_category`、按关键字+错误码、按用例 Top20 |
| 证据包 | `GET /tasks/{id}/evidence`：ZIP 内含 `results.json`（完整冻结报告）、`evidence/*.png`、`manifest.json`（总数/缺失/已打包） |

实测：

- 任务 238：`repeat=2` → 两条结果 `第 1 轮 / 第 2 轮`，均 PASS；
- flaky 报表：30 天窗口 196 条结果、22 组用例、4 组 flaky（均为早期调试遗留的失败）；
- 归因报表：13 条失败，`TIMEOUT 5 / SCRIPT 2 / LOCATOR 2 / ASSERTION 1`，关键字维度 `WAIT_TIMEOUT 4`、`ASSERTION_FAILED 3`；
- 证据包：任务 236 导出 9.1 MB / 114 张截图 + results.json，`missing=0`；任务 238 导出 12 张。

接口契约重新导出：**54 条路径**。自动化测试 `tests/test_p2_reports.py` 3 条，全量 `pytest` **103 passed**。
