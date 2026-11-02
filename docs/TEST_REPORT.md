# MVP-2 实施与自测报告

日期：2026-11-02；环境时区 Asia/Shanghai，数据库和证据时间使用 UTC。范围为阶段 A–E / MVP-2，需求依据两份 v2.2 基线；负责人已授权自主实施，并追加专用公告数据的页面操作授权。本报告记录代理自测，尚未代办负责人验收。

## 结论与环境

M22 单元素诊断、M54 统计和 M56 报告追溯已实现。最终全量检查 **69 项后端/Worker 测试、5 项前端测试通过，零失败、零跳过**；OpenAPI 30 条路径、Python/前端静态检查、类型检查和生产构建通过，npm audit 为 0。真实 RuoYi 六类业务链三次独立重复全部通过；每次只操作并删除本次记录，无专用数据残留。完整计数与任务索引见[验证摘要](evidence/verification-summary.json)。

环境为 Windows 11、Python 3.12.15、Node 24.22.1 LTS、MySQL 8.0.46、Playwright Python 1.64.1 / Chromium 156.0.8078.4。被测系统为实际本机 RuoYi-Vue / RuoYi-Vue3 3.9.2；部署、提交号、端口和既有验证码授权见[环境盘点](ENVIRONMENT.md)。平台与测试库隔离，不直接操作被测业务库。

迁移 `e20261102_probe` 已应用至平台库及验证库，新增可空 `task.probe_result`，保留历史数据。MVP-1 起始 47 项测试通过，其未提交实现与证据已完整保存至 `ce37b33`；本次在 `codex/mvp2` 分支继续。

## 自动检查

最终执行：

```powershell
pwsh -NoProfile -File scripts/Verify.ps1
```

后端于 2026-11-02 16:36:41 +08:00 开始，耗时 72.699 秒。JUnit 与覆盖率原件在被 Git 忽略的 `.local/pytest-final.xml`、`.local/coverage.json`；摘要已纳入仓库。

| 测试文件 / 检查 | 实际结果 | 证明的范围 |
| --- | --- | --- |
| `test_auth_assets.py` | 6 通过 | 认证、轮换与重放、退出、角色、归属、资产/引用/步骤原子保存 |
| `test_boundaries.py` | 9 通过 | 非法状态分支、部分提交回滚、MySQL 并发幂等与心跳恢复竞争 |
| `test_contract.py` | 1 通过 | 权威 OpenAPI 和实际响应结构 |
| `test_engine.py` | 22 通过 | 六关键字正反、七类状态、all/any、唯一定位、预算、来源限制和非法快照 |
| `test_mvp2.py` | 18 通过 | 诊断权限、并发幂等、事务回滚、目标/准备快照、准备失败、总预算、零/一/多/不可见、立即/延迟跳转、统计与追溯 |
| `test_queue.py` | 6 通过 | 真实 MySQL 行锁、提交、领取、恢复、旧所有者、文件权限与变量转义 |
| `test_runtime.py` | 2 通过 | 单实例、实际串行执行、长步骤独立心跳、失败用例停止且独立用例继续、结果及证据 |
| `test_snapshot_validation.py` | 1 通过 | Worker 执行前重新校验冻结 Schema |
| `test_worker_faults.py` | 4 通过 | 浏览器启动/关闭、Worker 硬退出及截图故障，详见下节 |
| ESLint / Vitest / TypeScript / Vite | 4 个测试文件、5 项测试通过；静态/类型/构建通过 | 步骤编辑、刷新队列、诊断重试幂等键、冻结步骤与日志导航 |
| OpenAPI / Ruff / npm audit | 全部通过；审计 0 项漏洞 | 30 条 API 路径、代码静态检查及当前锁文件审计 |

覆盖率实际为 **1534 / 2162 行，70.95%**。API 82%、task_service 94%、reporting 95%、security 80%；validation 79%、engine 78%、runtime 59%。独立进程和实际 UI 检查不在该 pytest 进程的行覆盖统计中，不能因此推定其全部已覆盖，也不能宣称全项目达到 80%。后续可补充分支覆盖，当前完成判断同时依据真实业务与故障证据。

## 规定故障及证据边界

| 条件 | 触发方式与观察 | 结果 |
| --- | --- | --- |
| 不存在 / 多匹配 / 不可操作 | 实际 Chromium 固定夹具及真实公告定位；多匹配拒绝任取；禁用/只读控件拒绝操作 | 分类、失败停止及后续跳过通过 |
| 六关键字失败 | OPEN 非授权来源、CLICK 禁用、INPUT 只读、WAIT 不出现、SELECT 选项不存在、ASSERT 错误值 | 每关键字均有正反测试通过 |
| 状态/等待/断言超时 | 真实浏览器条件轮询与有界剩余预算；前后状态失败保存实测 | 预算及分类通过 |
| 诊断准备失败 | 实际准备步骤失败，目标观察未执行 | `executed=false`、匹配数/可见性 null，保存准备失败证据 |
| 无准备跳转 | 立即 HTTP 重定向和延迟页面重定向夹具；真实 RuoYi SPA 跳登录页 | `PREPARATION_REQUIRED`，未把错误页面观察当作定位成功 |
| Chromium 启动失败 | 设置独立空浏览器安装路径，让 Playwright 实际启动失败 | 任务 FAILED / BROWSER_START_FAILED；未开始步骤 SKIPPED，说明尚无页面 |
| 运行中浏览器关闭 | 测试钩子在第 2 步前实际关闭 Chromium | 任务 INTERRUPTED / BROWSER_DISCONNECTED；当前中断、后续跳过，截图 UNAVAILABLE |
| Worker 硬退出 | 仅强制结束测试新建的独立 Worker 及其浏览器子进程；等待实际数据库时钟过期后查询 | INTERRUPTED / WORKER_HEARTBEAT_LOST；结果收尾、旧 owner 写入拒绝、重复 submit 不重跑 |
| 截图采集失败 | 在实际浏览器断言失败后注入 `Page.screenshot` 的 OSError | 保留 ASSERTION_FAILED；截图 FAILED/原因，后续步骤 SKIPPED |
| 恢复竞争 / 长步骤心跳 | 实际 MySQL 并发事务、独立心跳线程、旧所有者条件写入 | 新心跳不被错误恢复、旧 Worker 不覆盖终态、不重复领取 |
| 快照与脱敏 | 冻结后修改当前元素/用例/状态；检查历史报告、授权文件读取和密码遮罩 | 报告保留原定义；文件越权/越界拒绝；原始业务异常不被证据错误覆盖 |

这些故障均在专用平台测试数据或固定页面上验证，不冒充真实 RuoYi 业务故障。硬退出测试只将验证配置的失联阈值改为 1 秒，生产仍为 60 秒且须发生检测。截图 OSError 为注入故障，未声称实际磁盘已损坏。未停止共享 MySQL 服务，不声称验证过真实数据库服务中断。人工取消/正常完成竞争属于 P1，本轮未做。

## 真实六类业务与三次重复

执行命令：

```powershell
.venv\Scripts\python.exe -m scripts.seed_mvp2
.venv\Scripts\python.exe -m scripts.verify_mvp2 --runs 3
```

通过平台 API 配置项目 #8、业务用例 #12；所有目标浏览器动作均由独立 Worker 运行。仅使用授权账号及本次 `AI_AUTO_TEST_${CASE_RUN_ID}` 公告，原标题与修改后 `_EDIT` 标题均为本次专用数据。每次独立登录、创建、查询、修改、精确删除并重复查询确认不存在，不继承上次登录态或成功前提。第 10–11 步的空表单拒绝是期望行为，正确断言后步骤 PASS。

| 任务 | RUN_ID | CASE_RUN_ID | 步骤结果 | 任务墙钟 ms | 排队 ms | 步骤合计 ms | 授权截图 / 日志 | 清理 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| #23 | 52f6dc93b6a4 | c48ed734013679a0 | 36 PASS | 12273 | 368 | 6572 | 36 / 77 | 精确删除、两次空结果验证通过 |
| #24 | 5d3d1b914506 | 5d7a5fb66df3a427 | 36 PASS | 12747 | 173 | 6636 | 36 / 77 | 精确删除、两次空结果验证通过 |
| #25 | 02a0b79d2a90 | 4500fa8a646d2eb3 | 36 PASS | 12325 | 182 | 6728 | 36 / 77 | 精确删除、两次空结果验证通过 |

三次共 108 个成功步骤、108 张授权接口验证的 PNG；每个文件记录实际大小、SHA-256 和 HTTP 200。平均任务墙钟为 **12448.33 ms**，不包含排队；步骤耗时合计单列，不能代替任务墙钟。三次重复 submit 均返回同一任务且快照不变，不创建第二次业务执行。

六类步骤/断言逐项映射见[需求追踪](TRACEABILITY.md)：登录 1–6，表单校验及提交 9–16，新增 9–16，查询 17–20，修改 21–29，删除与重复查无 30–36。全部原始执行结果、冻结定义、实测、日志、清理和截图哈希保存在 [ruoyi-mvp2.json](evidence/ruoyi-mvp2.json)。

## 真实诊断和界面

修复后复验命令：

```powershell
.venv\Scripts\python.exe -m scripts.verify_mvp2 --runs 0
.venv\Scripts\python.exe -m platform_app.worker --verify-ui-mvp2
```

| 任务 | 真实观察 | 结果 |
| --- | --- | --- |
| #38 | 独立登录并导航后的查询输入 | 1 个、可见、success=true |
| #39 | 有准备，多匹配控件 | 3 个，visible=null，LOCATOR_NOT_UNIQUE |
| #40 | 有准备，不存在控件 | 0 个，ELEMENT_NOT_FOUND，预算截止 |
| #41 | 准备断言故意失败 | 未观察目标，PREPARATION_FAILED，count/visible=null |
| #42 | 无准备，目标路径异步跳到登录页 | 未观察目标，PREPARATION_REQUIRED，count/visible=null，实际 URL `/login` |

五类提交重试均返回相同 task_id；四类失败均 CAPTURED，并通过鉴权文件接口核验 PNG 和哈希。不可见分支由实际 Chromium 夹具覆盖，不捏造 RuoYi 不可见业务场景。

实际 Dev 和 Demo UI 各 **8 项检查通过，无 pageerror**：未登录深链接恢复、统计与分布、冻结步骤与对应 2 条日志、鉴权截图显示、重载保持报告位置、切换全部 77 条任务日志、界面选择准备用例提交、Worker 真实返回唯一可见。Dev 诊断任务 #37，最终 Demo #43。结果见 [Dev](evidence/platform-mvp2-ui-dev.json) / [Demo](evidence/platform-mvp2-ui.json)；[汇总图](evidence/platform-mvp2-summary.png)、[步骤追溯](evidence/platform-mvp2-report.png)、[必填证据](evidence/platform-mvp2-evidence.png)、[定位结果](evidence/platform-mvp2-diagnostic.png)均为实际页面截图。已目视检查汇总和[密码遮罩](evidence/ruoyi-mvp2-masked-login.png)。

## 失败、定位维护和修复保留

- 真实 #12：内容区域误写为 `main`，第 6 步状态定位超时，尚未创建业务记录。初次清理查询 #13 也受该定位影响，明确记录 cleanup=false，未扩大删除。改为源码和页面确认的 `section.app-main` 后，独立查询 #14 确认本次记录已不存在，保存 `cleanup_recheck`。
- 真实 #15：弹窗误要求额外的 role 属性，第 9 步失败，尚未提交业务数据；精确查询 #16 确认无残留。共享元素修为 `.el-dialog` 后，引用该元素的用例及状态识别同时获得新配置；旧任务快照仍保留原定位。随后 #17 首次完整通过，再执行 #23–#25 三次重复。
- 真实诊断 #36：OPEN 已返回目标 URL，随后 RuoYi SPA 才跳转 `/login`，初版错误分类为 ELEMENT_NOT_FOUND。增加延迟重定向回归后发现 Playwright 调用会派发导航事件，进一步在定位调用后复核路径；修复后 18 项相关测试及真实 #42 通过。原失败记录仍保留，没有重写历史结果。

上述失败均先修复并通过相关测试，再继续依赖集成。历史诊断 #18–#35 和早期 UI 证据也保留，最终结论采用明确列出的修复后任务，不能把早期全部尝试表述为通过。

## 启停、健康与交付限制

实际执行 Dev 停止→Demo 启动、迁移检查、`Health.ps1`、`Check-Environment.ps1` 均通过。最终 API/数据库/Worker 均为 true，仅本机访问。Postman 验证沿用本地 OpenAPI，不建立外部工作区：

```powershell
postman request http://127.0.0.1:5100/api/v1/health --script-post-request '@scripts/postman-health.js' --output .local/postman-mvp2-health.json --report-events=false
```

实际 HTTP 200，5 条断言通过（响应、信封、API、MySQL、Worker）；该健康检查不替代上面的业务、权限和故障测试。服务已保持 Demo 运行，安装、停止和恢复步骤见 [README](../README.md)。

已知限制与未验证项：

- 单机串行 Chromium，唯一可见不保证可点击，不承诺任意网站/控件适配。
- Vite 生产 JS 单包 1126.21 kB（gzip 364.98 kB），存在体积提示；构建成功且本机 UI 已测。
- 不承诺业务副作用恰好一次；已发出的点击/提交不能因平台失败撤销，不自动重跑。
- Alembic downgrade 脚本已保留，但删除诊断列会丢失已有结论，本轮未执行破坏性回退；完整数据库/storage 备份恢复及独立演练留 F。
- 未进行真实共享 MySQL 停服、跨机器迁移或局域网/公网部署验证。
- P1 用户管理、全局监控/人工取消/系统日志、复制与准备模板、完整帮助、历史筛选、适配隔离完善，以及阶段 F 最终验收/论文对应材料尚未完成；P2 与 OUT 未纳入。

完成本轮 MVP-2 自测不代表完成阶段 F 或整个毕业设计。后续需求与阶段不得由本报告缩减。
