# 用例与夹具编写规范

这份文档只记**已经踩过的坑**和对应的约定，不重复架构说明。新增用例前先扫一遍。

每条都来自一次真实的失败，反例里注明当时的现象。

---

## 1. 元素定义

### 1.1 `control_type` 必须匹配真实交互

| 控件 | `control_type` | 说明 |
|---|---|---|
| Element Plus 下拉 | `element_select` | 配合 `SELECT` + `{by: label, option: 文本}`，engine 会点 wrapper、读 `aria-controls`、校验选中项 |
| 原生 `<select>` | `native_select` | 配合 `SET_VALUE` |
| 文本/多行 | `input` / `textarea` | 可 `INPUT` |
| 可点击元素 | `button` | 可 `CLICK` |
| 只读断言目标 | `text` | 只能 `WAIT` / `ASSERT` |

**反例**：隐患页签按 `text` 建，用例却要 `CLICK` → 提交时报 `HTTP 400 VALIDATION_ERROR 元素不允许该操作`。

判断方法：这个元素在真实用户手里能不能点？能点就 `button`，纯展示才用 `text`。

### 1.2 RuoYi 的 `data-testid` 落点不一样

组件会把没被 `props` 消费的属性透传到内部原生标签上：

```css
/* el-input：testid 落在内部 <input> 上 */
input[data-testid="device-acceptance-asset-code"]

/* el-select：testid 落在外层容器（placeholder 文本在容器里） */
[data-testid="device-acceptance-lab"]        /* control_type=element_select */
```

**反例**：写成 `[data-testid="…"] input` → 步骤 `WAIT_TIMEOUT`，元素根本不存在。

验证方法：浏览器里 `document.querySelector('input[data-testid="X"]')` 能取到值，说明 testid 在 input 上。

### 1.3 XPath 必须唯一

引擎要求唯一匹配，多行命中直接报 `LOCATOR_NOT_UNIQUE`。

```xpath
/* 错：列表中所有含该实验室的行 */
//*[@data-testid="device-table"]//tbody/tr[contains(., "环境分析实验室")]

/* 对：取第一条 */
(//*[@data-testid="device-table"]//tbody/tr[contains(., "环境分析实验室")])[1]
```

---

## 2. 断言分层：UI 管结构，接口管数字

| 层 | 能断言 | 不该断言 |
|---|---|---|
| UI（Worker 用例） | 元素可见/隐藏、文本包含、页面可达性 | 精确条数、金额合计、哈希、字节数 |
| 接口（脚本验收） | 规模、分布、字段值、文件字节与哈希 | 按钮显隐、页面渲染 |

**反例一**：断言 admin 设备台账「某实验室行可见」。列表按 `device_id` 倒序分页，重新 seed 后首屏可能不含该实验室 → 用例时过时不过。

**反例二**：改用断言分页总数文本「共 60 条」。受组件文本格式影响，同样没命中。

**正解**：UI 只断言「台账首行可见」（证明列表有数据），把「全库 60 台」放进接口验收。

---

## 3. 用例必须持有自己的业务对象

多条用例消费同一个可变对象，**单跑会过、连跑就断**。

**反例**：70/71（差异申请→驳回）和 65/66（差异申请→审批通过）共用同一条差异 `PH2_DISC_FIX`。66 把它处置成 `HANDLED` 之后，70/71 找不到可操作的 `OPEN` 行 → 步骤 10 断言失败。

**正解**：夹具为 70/71 单独造一条差异（独立设备 `PH2_DISC_REJ` + 独立盘点任务），两条链路互不干扰。

**自检**：新增用例后必须跑一次**全量回归**，不能只跑自己那条。

---

## 4. 夹具清理

### 4.1 跑前跑后都要清

用例依赖固定资产编号（如 `PH2_SCRAP_CASE83`），不清就无法重复跑。清理写在夹具脚本的 `cleanup()` 里，`--clean` 和「重建前清理」都会执行。

### 4.2 删除顺序：先引用方，后被引用方

**反例**：孤儿单据扫描写在「删设备」之前。扫描时设备还在，不匹配；删完设备，当轮就造出新孤儿 → 清理完仍残留 2 条 PH2 借用单。

**正解**：设备删完后，再扫一遍 `LEFT JOIN ... WHERE d.device_id IS NULL`。

### 4.3 文件与记录分开清

`DROP TABLE` 带不走磁盘文件。023 回滚演练后 `uploads/safety/34/` 留下了孤儿 png —— 那是前一轮软删除失败时创建的。

清记录的同时要删文件，并在回滚脚本里注明手工清理路径。

---

## 5. 用例失败时的判断顺序

1. **看截图**（`storage/screenshots/<task>/<step>.png`）
2. **查数据库**：请求到底有没有落库
3. **直连接口**复现一次
4. 再决定改测试还是改产品

### 判断标准：这个行为对真实用户合理吗？

| 现象 | 判断 | 处置 |
|---|---|---|
| 报废单批准后状态不变，接口返回 `SCRAP_SELF_REVIEW` | 申请人不能审批自己的单 —— **合理** | 改用例：拆成 manager 申请 + admin 审批 |
| 登记到货单必须填「验收结论」 | 货刚到就要下结论 —— **不合理** | 改前端：`rules` 按 `decisionMode` 动态生成 |
| 同一隐患传第二张照片报「不允许重复提交」 | 与「最多 5 张」的设计冲突 —— **不合理** | 改后端：去掉 upload 上的 `@RepeatSubmit` |

前两个是最近的实例：一个证明规则正确、一个证明产品有缺陷。**先分清是哪种，再动手**。

---

## 6. 定位与命名

- 用业务编号定位，不用自增 id：`tr[contains(., "PH2_SCRAP_CASE83")]`
- 测试数据统一 `PH2_` / `SEED2_` 前缀，便于精确清理
- 用例名写清「角色 + 动作 + 预期」：`权限矩阵·teacher 可申请借用但无审批入口`

---

## 7. 跑长任务时别接 PowerShell 管道

**现象**：`python scripts\run_cases.py 53 ... 85 | Select-Object -Last 8` 跑出 `1/25 passed`，任务状态是 `INTERRUPTED`，message 写着「执行浏览器异常关闭」。同样一批用例去掉管道后 25/25 PASS。

**原因**：`Select-Object` / `Out-String` 这类聚合管道会提前关闭上游的 stdout，Python 进程收到终止信号退出，Worker 持有的浏览器随之关闭，正在跑的任务被判为中断。

**正解**：

```powershell
# 错：长任务接聚合管道
python scripts\run_cases.py 53 54 ... 85 | Select-Object -Last 8

# 对：写文件再读
python scripts\run_cases.py 53 54 ... 85 2>&1 | Out-File .local\regress.txt -Encoding utf8
Get-Content .local\regress.txt -Tail 8
```

判断依据：任务状态是 `INTERRUPTED` 而不是 `FAILED`，且失败集中在第一条之后——先怀疑进程被外部终止，再看用例本身。

---

## 8. 验收标准

一条用例算数，要同时满足：

1. 单跑 PASS
2. **全量连跑 PASS**（顺序无关）
3. 跑完 `--clean` 后无残留（设备/单据/文件三项都查）
4. 有证据：`step_result` 记录 + 关键结论写入 `docs/evidence/*.json`

只做到第 1 条的，不算完成。

---

## 9. 任务状态怎么读

`run_cases.py` 退出码非 0 时，先看任务状态，不同状态指向完全不同的方向：

| 任务状态 | 含义 | 该往哪查 |
|---|---|---|
| `COMPLETED` | 全部用例跑完，个别 FAIL 是业务断言没过 | 看具体用例的失败步骤 |
| `INTERRUPTED` + `WORKER_ERROR` | Worker 自身抛出未捕获异常 | 平台问题，查 `logger.exception` 落下的 traceback |
| `INTERRUPTED` + `WORKER_HEARTBEAT_LOST` | 心跳超时，进程可能被外部终止 | 查是不是被管道、Stop.ps1 或手动 kill 打断 |
| `CANCELLED` | 有人点了取消 | — |

**用例自身的数据坏了，不该让整批变 INTERRUPTED**。从 2026-11-24 起 Worker 已按用例隔离：单条异常收成 `CASE_EXECUTION_ERROR` 的 FAIL，后续用例继续跑。如果还看到整批中断，说明是平台级故障，要修平台而不是改用例。

---

## 10. 逻辑键与可移植写法（P0 起强制）

从 `a20261129_p0` 起，用例不允许把被测系统的具体实现写进步骤。

### 10.1 三不写

| 不写 | 改写为 | 依据 |
|---|---|---|
| 字面路由 `OPEN {path:"/asset/loan"}` | `OPEN_PAGE {page:"loan.list"}` | 页面库的 `page_key` 与 `path` |
| 六步登录（账号/密码/按钮/工作区） | `LOGIN {role:"reviewer"}` | Profile 的 `login_strategy` 与角色绑定 |
| 中文状态字面量 `expected:"已批准"` | `expected:{term:"status.loan.approved"}` | 术语字典 `term` |

保存步骤时服务端会直接拒绝未登记的页面键/术语键（`PAGE_KEY_UNKNOWN` / `TERM_MISSING`），不要试图绕过。

### 10.2 元素定位器链

- 每个元素可有 1 条主定位器 + 最多 4 条兜底，按 `priority` 依次尝试；
- 任一级命中多个元素立即失败（`LOCATOR_NOT_UNIQUE`），不允许"挑第一个"；
- 第 2 级及以后命中会记 `locator_level>1`，报告中降级率高说明主干定位器该修了，不是"能跑就行"。

### 10.3 能力声明与 SKIP

- 用例按需声明 `requires: ["module.archive"]`；
- 项目 Profile 未声明该能力时，用例整体 `SKIPPED`，`skip_reason=CAPABILITY_MISSING:<能力>`，任务仍算 `COMPLETED`；
- **SKIP 不是失败，也不能当挡箭牌**：只有"这套 SUT 确实没有这个模块"才允许声明能力缺失，产品缺陷必须让用例 FAIL。

### 10.4 新增字段的读写

- `PATCH /pages/{id}` 可写 `page_key`；`PATCH /elements/{id}` 可写 `element_key` 与 `locators`；
- `PATCH /test-cases/{id}` 可写 `requires`；
- 每个项目一份 Profile：`GET/PUT /projects/{id}/profile`，术语 `POST /projects/{id}/terms`，角色 `POST /projects/{id}/roles`。

---

## 11. 变量、数据集、套件与依赖（P1 起）

### 11.1 变量必须先声明后使用

- 保存步骤时服务端按顺序校验占位符：内置 `TASK_ID / RUN_ID / CASE_RUN_ID`、数据集列名、以及**前面步骤** `EXTRACT` 出来的变量；
- 未声明的 `${X}` 直接 400，不要靠运行时才发现；
- `EXTRACT` 是唯一写变量的关键字：`{var, source: text|value|attr|url, pattern?, group?}`；
- 带 `pattern` 的提取会在步骤预算内重试，读到空文本不算失败；没有 `pattern` 则读一次即返回。

### 11.2 数据集：一行 = 一次执行

- 用例绑定 `dataset_id` 后，提交任务会为每个启用行各生成一条 `TaskCase`，`case_name` 追加「· 第 N 行」；
- 列名必须是大写标识（`ASSET_CODE`），保存步骤时自动纳入可用变量；
- 行号必须从 1 连续；不要在一条用例里混用「数据集列」和「同名的 EXTRACT 变量」，否则取值来源不清。

### 11.3 套件与依赖

- 套件只负责**顺序**，不负责造数；`task` 可以用 `suite_id` 或显式 `case_ids` 提交；
- 依赖表达「B 必须等 A 通过」：依赖不在本批次 → `CASE_DEPENDENCY_MISSING`；依赖执行失败 → `CASE_DEPENDENCY_FAILED`，两者都是 `SKIPPED` 而不是 FAIL；
- 保存依赖时拒绝自依赖与成环；
- 写链路用例依赖夹具时，先把夹具准备放进运行前置（当前是 `scripts/seed/fixtures_batch2.py`），不要用「上一条用例顺手造的」对象。
