# 交接文档（2026-12-10）

> **唯一入口**。只写「现在是什么样」「怎么验」「哪里会白干一天」。
> 历史在 `git log` 与 `.local/archive/`，不在这里复述。

## 0. 现在是什么样

**A 系统 P0–P13 业务改造完成，2026-12-10 真人式验收通过。**

- **通过范围**：登录/首屏/菜单能力一致性、业务授权、购置与审批（必要性独立替代、兼岗与指派排他）、
  采购/验收/建账/财务/保管、预约/借还（同院/跨院/校外矩阵）、维修/保养/校准（指派技师 + 独立复核）、
  调拨/盘点/处置（含附件）/安全整改、技术档案/配件/报表/工作台。
- **缺陷**：D1–D17 全部修复并复测，无遗留失败、受阻或无依据跳过。逐行证据见
  `docs/sut-a-redesign/acceptance-coverage.md`。
- **Worker 证据**：task 201（P9 2/2，378 步）、204（A19 2/2，314 步）、213（菜单 344 步）、
  255（P2-02 440/440 步）、252（P6-02 256/256 步，technician02 执行 + technician03 复核）、
  **265（P12-05 46/46 步：校准计划停用 + 工作台到期筛选）**。
- **页面探针**：P11 24/24、P9 81/81、A19 29/29、P2 门槛 93/93、P3 54 PASS/0 FAIL/1 WARN
  （3 条有数据前提的 skip，见 §0.6）、借用矩阵 58/58、处置附件 11/11、必要性独立替代页面通过。
- **回归**：常规 **185 passed / 271.00s** + 环境绑定 **3 passed / 245.36s**，两个独立进程串行。
- **基线**：`snapshot_v1` 25 个别名登录 OK；运行期夹具按标识清理 0 残留；三环境 FREE。

### 0.1 一分钟启动

| 双击 | 起什么 | 打开 |
|---|---|---|
| `0-启动全部.bat` | env_a 前后端 + 平台（演示最常用，幂等） | `http://127.0.0.1:18090` |
| `1-启动测试平台.bat` | 平台 API(5100) + Worker + 看护 | `http://127.0.0.1:5100` |
| `2-启动被测平台A.bat` | env_a 后端 18092 → 前端 18090 | `http://127.0.0.1:18090` |
| `9-停止全部.bat` | 平台 + 三套 A + 三个前端（保留 MySQL/Redis） | — |

### 0.2 环境

| 环境 | 前端 | 后端 | 库 | 快照 |
|---|---|---|---|---|
| env_a | http://127.0.0.1:18090 | 18092 | `ry_asset_env_a` | `snapshot_v1` |
| env_b | http://127.0.0.1:18093 | 18094 | `ry_asset_env_b` | `snapshot_v1` |
| env_variant | http://127.0.0.1:18095 | 18096 | `ry_asset_variant` | `variant_v1`（多一层「东校区」、隐藏附件菜单、实验室改名） |

**重建（数据 + 快照 + 恢复）**：

```powershell
pwsh -NoProfile -File scripts\a\init_demo_env.ps1              # 复用现有演示数据，只重建快照/恢复
pwsh -NoProfile -File scripts\a\init_demo_env.ps1 -WithSeed    # 先重生成演示数据（默认两遍，幂等）
.venv\Scripts\python.exe scripts\verify\sut_a_redesign\bootstrap_env.py --all snapshot_v1   # 重建+恢复+自检
```

**启动**：`scripts\Start.ps1`（平台三件套）；`scripts\env\start_sut.py --env env_a|env_b|env_variant`。
三套 SUT 同时在线时给 512m 堆（脚本支持 `--xmx 512m`）。

### 0.3 账号与凭据

- 平台账号 `.local/credentials.json`；被测账号 `.local/ruoyi-domain-runtime/credentials.json`；
  P1 夹具岗位别名 `.local/a-redesign-runtime.json`；演示统一口令值只在 `.local/demo-password.json`。
- 别名：`teacher01`、`student01`、`lab_manager01/02/06`、`technician01/02/03`、
  `clerk101/102`、`appr101/102`、`schclerk`、`schappr`、`procure`、`finance`、`inspector`、
  `auditor01`、`admin`、`noscope/dual/revokee/safetydual`。
- **凭据只在进程内读，不打印、不进截图与文档。**

### 0.4 演示路径

```text
平台 http://127.0.0.1:5100 → 项目 #1「高校实验室设备资产与维修管理平台」
执行 → 最近验收任务：265（校准停用/到期筛选）、255（购置全链）、252（校准执行+换人复核）、
201/204（P9/A19）、213（菜单）
SUT-A http://127.0.0.1:18090：按岗位登录看首屏、待办、业务页
```

`.local/aredesign/evidence/` 存页面探针截图与 JSON；任务结果在「执行 → 历史」按 task 号查。

### 0.5 现场数字

```text
内容（2026-12-10 15:55）：2 个项目 / 62 页面 / 1040 元素 / 67 用例 / 268 任务
环境池：env_a、env_b、env_variant 三套 FREE（快照 snapshot_v1）
pytest：A 验收 185 passed + 环境绑定 3 passed（两个独立进程）
```

### 0.6 真实范围限制（不影响本次验收）

1. `/basic/*` 与 `/system/*` 只做 admin 首屏只读巡检（覆盖表 §4.11），对应 B01/B02 标 ⚠️ 部分。
2. P3 `C01` 的 3 条 skip 有数据前提（当前无可到货行/待验收单，覆盖表 §4.12）。
3. 盘点候选人接口未区分 checker/verifier（verifier 用 allow-create + DB 断言）；
   借用 `PENDING_*` 列表有 N+1；`amend` 对已建实例的 SUBMITTED 单不重开审批；
   借用附件无内容类型白名单/杀毒。
4. 单机、单 Worker 串行、Chromium；不做多浏览器/并发/分布式；只绑 127.0.0.1。

---

## 1. 怎么验证

```powershell
# A 验收：两拨必须分进程、先常规后绑定；Worker 租环境期间不要跑
.venv\Scripts\python.exe -m pytest scripts/verify/sut_a_redesign -q --ignore=scripts/verify/sut_a_redesign/test_p12_env_binding.py
.venv\Scripts\python.exe -m pytest scripts/verify/sut_a_redesign/test_p12_env_binding.py

# 基线重建 + 恢复自检
.venv\Scripts\python.exe scripts\verify\sut_a_redesign\bootstrap_env.py --all snapshot_v1

# 平台交付门禁
pwsh -NoProfile -File scripts\Verify.ps1
.venv\Scripts\python.exe scripts\dev\audit_capabilities.py     # 14 项能力盘点（需平台 + SUT-A）

# 关键页面探针（真浏览器；先确认 env_a FREE）
.venv\Scripts\python.exe scripts\verify\sut_a_redesign\probe_a19_flow_ui.py
.venv\Scripts\python.exe scripts\verify\sut_a_redesign\probe_p9_ui.py
.venv\Scripts\python.exe scripts\verify\sut_a_redesign\probe_p11_ui.py
.venv\Scripts\python.exe scripts\verify\sut_a_redesign\probe_p2_threshold_ui.py
.venv\Scripts\python.exe scripts\verify\sut_a_redesign\probe_p3_ui.py
.venv\Scripts\python.exe scripts\verify\sut_a_redesign\probe_necessity_substitute_ui.py
.venv\Scripts\python.exe scripts\verify\sut_a_redesign\probe_calibration_disable_due.py

# Worker 用例（按需重建；--submit 才跑）
.venv\Scripts\python.exe scripts\seed\create_worker_cases_calgate.py --submit       # 用例 67 / task 265
.venv\Scripts\python.exe scripts\seed\create_worker_cases_p6_care.py --submit       # 校准执行/复核
.venv\Scripts\python.exe scripts\seed\create_worker_cases_p2_threshold.py --submit  # 购置全链
.venv\Scripts\python.exe scripts\seed\create_worker_cases_a19.py --submit           # A19 借还
.venv\Scripts\python.exe scripts\seed\create_worker_cases_p13_menu.py --submit      # 菜单矩阵

# A 库迁移与后端构建（脚本在 scripts/a/，受 Git 管理）
.venv\Scripts\python.exe scripts\a\apply_sql.py 057_xxx.sql ry_asset_env_a ry_asset_verify_20261122
pwsh -NoProfile -File scripts\a\build_be.ps1 -Help          # 只打印 mvn 命令
pwsh -NoProfile -File scripts\a\redeploy_be.ps1             # 停 18092 → 打包 → 起 18092
```

改了 API 要重新导出契约：

```powershell
.venv\Scripts\python.exe scripts\export_contract.py
```

---

## 2. 坑（会白干一天的那种）

| 坑 | 说明 |
|---|---|
| **`test_p12_env_binding.py` 不能与其它 pytest 同会话** | 它会租三套环境并整库恢复；与常规验收并跑会清空 env_a 夹具（曾出 61 failed）。固定 `--ignore`，单独进程跑。 |
| **任务 COMPLETED ≠ 环境已恢复** | release 异步整库恢复，`released_at/lease.result=OK` 写入才算完成。跑后查库先 `wait_released(task_id)`。 |
| **`ensure_elements` 不 diff 兜底定位器** | 只比较主定位，改兜底对已存在元素静默无效。换定位必须改主 `locator_value` 或删元素重建。 |
| **别在后端 18092 旁边起 Vite** | 端口被占会 +1 到 18092 把后端挤掉（`/login` 404）。要一次性校验用 `vite build`，不要常驻 dev server。 |
| **`SCOPE css` 是叠加的** | 连写两个 SCOPE 等于「在第一行里找第二行」。跨层定位合成一条 CSS 或只用一次。 |
| **`ASSERT_DB`/`PICK_DATA` 的 SQL 不能出现裸 `%` 与 `${}`** | `%` 被当参数占位符；`${VAR}` 会被平台提前替换。用 `concat('%', :K, '%')` + `:NAME` 占位。 |
| **`el-date-picker` 的 testid 在外层容器，浮层会挡按钮** | 定位 `[data-testid=x] input`；点提交前先 `Escape` 或点标题。 |
| **日期列出网格式** | MyBatis 取 `java.sql.Date` 被序列化成 `yyyy-MM-dd HH:mm:ss`，详情回填再提交会 400。SQL 侧 `date_format` 并兼容 datetime。 |
| **Worker 与探针不能同时写同一个库** | 池只锁租约，挡不住直连脚本；恢复后自增回退会让两边拿到同一 device_id。探针先确认 FREE，清理按 MARK 反查并校验 `asset_code`。 |
| **探针别用池子的 `acquire()`** | 会挑到未起后端的 env_b/env_variant 并把环境置 BROKEN。探针只查 env_a 是否 FREE，不自己租。 |
| **改了库/菜单必须重建快照再跑 Worker** | 否则 Worker 恢复回升级前。顺序：迁移 → 4 库应用 → `bootstrap_env.py` → 再提交 Worker。 |
| **A 后端重启后要重新登录** | 旧 token 权限快照过期，页面 403；探针/Worker 都要重新登录。 |
| **新路由要重启 api 进程** | 代码改了、pytest 绿了，界面仍 404——跑的是旧进程。 |
| **打包前必须停后端** | jar 被占用时 repackage 失败。JDK21 + Maven 3.9.11，`scripts/a/redeploy_be.ps1` 已封装。 |
| **SFC 模板的 `><template` 链式收尾** | 按行切片插入会生成正文文本节点，编译器不一定报错；切片后用 `@vue/compiler-sfc` 的 `parse()` 复核。 |
| **一个 `python.exe` 在进程表里是两条** | 启动器 + uv CPython 子进程，杀掉"多余那个"等于砍掉正在用的那个。 |
| **`OPEN` 步骤的 path 不能带查询串** | 平台提交校验 400 `VALIDATION_ERROR`。深链先开列表页再点行内按钮。 |
| **`ASSERT_RESPONSE` 收不到页面 axios 的 POST 响应** | 界面写操作用「弹窗关闭 + 状态文案 + `ASSERT_DB`」三重证据。 |
| **`xpath=//...` 在 SCOPE 里解析成 0 个** | 作用域内写 `xpath=.//...`；安全提示取消用 `.el-message-box__btns button.el-button--default:not(.el-button--primary)`。 |
| **Worker 领取任务不能直接 `select(Task).order_by(...)`** | 大任务读整行排序报 `1038`，任务永远 QUEUED；先锁 id 再读整行。 |
| **探针按新导航定位** | 资源在抽屉里；切视图前先 `Escape` 关抽屉，否则列表拦指针事件。 |
| **`requires` 不是自由标签** | 它是项目声明了哪些 capability，没声明整条 SKIP；存元数据用 `description`。 |
| **RuoYi 失败是 HTTP 200 + `body.code`** | 只看 status 等于没看；`code=401` 是会话失效，必须与 403 分开。 |
| **尾斜杠会被 Spring 当静态资源** | `/asset/calibrations/` 回 500 `No static resource`，像越权其实没进路由。 |
| **`data-testid` 落点不一样** | `el-input` 落在内部 `<input>`；`el-select` / `el-date-picker` 落在外层容器。 |
| **远程下拉必须逐字键入** | `fill()` 不触发 `remote-method`，用 `SELECT` 的 `query`。 |
| **上传的 input 天生隐藏** | `el-upload` 的 `input[type=file]` 是 `display:none`，解析元素要忽略可见性。 |
| **表格 loading 遮罩拦点击** | 要等 `.el-loading-mask` 消失，只 `wait_for_timeout` 不够。 |
| **长任务别接 PowerShell 聚合管道** | `\| Select-Object -Last 8` 会提前关 stdout，Python 收终止信号。 |
| **停服务先停看护** | `Stop.ps1` 已按这个顺序写，反过来会被立刻拉起。 |
| **清库要连 storage 一起清** | 只删行不删文件会留下无主 PNG；任务证据在 `storage/screenshots/<task_id>/`。 |

---

## 3. 文件地图

```text
platform_app/          api.py（路由）/ models.py / validation.py（冻结与校验）/ task_service.py（提交）
                      preflight.py（提交前预检）/ element_capture.py（扫描+拾取）/ state_probe.py
                      cleanup.py / worker/（engine 执行器、runtime 结果落库）
frontend/src/
  views/Workspace.vue        主工作台：3 主舞台 + 资源抽屉 + 各页内容
  components/StepEditor.vue  步骤编排：板块分组、关键字分组、SectionBar
  components/ResultsPanel.vue 结果页：板块结论条、证据
  components/AssetTable.vue  资产表：主舞台用例表 + 抽屉资源表共用
  components/SectionBar.vue  板块进度条（编辑器与结果页共用）
migrations/versions/   编号迁移（alembic upgrade head 由测试与应用启动时执行）
scripts/export_contract.py    契约导出（手写路径列表）
scripts/dev/           audit_capabilities.py + probe_*.py（全部真开浏览器）
scripts/verify/sut_a_redesign/  A 改造 pytest 验收 + 页面探针 + bootstrap_env.py + 清理脚本
scripts/seed/         Worker 用例构建器（P2/P6/P9/P12/P13/A19）
scripts/a/            apply_sql.py（4 库迁移）/ build_be.ps1 / redeploy_be.ps1 / verify_task_http.py
docs/                 README.md 索引；sut-a-redesign/ 是 A 的规格/计划/验收
.local/               凭据、配置、快照、证据、归档——**不进 Git**
```

---

## 4. 接手顺序（新对话照这个走）

```text
1. 读 AGENTS.md → 读本文件 §0 → docs/sut-a-redesign/acceptance-coverage.md
2. git log --oneline -8；git status 确认工作区状态
3. 核实现场：http://127.0.0.1:5100/api/v1/health、环境池是否 FREE、SUT-A 是否在跑
4. 要复验就按 §1 两拨分进程跑；动过界面再跑对应 probe
5. 改完：pytest + vitest + Verify.ps1；动过库/菜单先重建快照
6. 提交按路径 add，不 push
```

**最近提交**：平台 `5166185`（覆盖表补记）、`541f612`、`123ab8a`、`d424968`；BE `8465c8bd`（NECESSITY 判据）。
三个仓都在 `domain-real`，**均未 push**；更早用 `git log` 查。

**最该记住的一句**：平台的验收价值不在能力清单多长，而在「**有一条完整业务链路能在界面上跑绿，
并且说得清每一步为什么通过**」。A 的这条链路现在是 task 255（购置）、252（校准含换人复核）、
265（页面停用与到期筛选）；每一步都有终局 DB 断言与真实页面截图。
