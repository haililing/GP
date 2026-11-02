# 阶段 F 实施与自测报告

日期 2026-11-02，时区 Asia/Shanghai，数据库及证据时间为 UTC。依据两份 v2.3 基线，从 MVP-2 提交 b7516a5 开始，在 codex/phase-f 自主完成全部十项 P1 与最终工程资料。历史报告独立保留于 [MVP2_TEST_REPORT.md](MVP2_TEST_REPORT.md)，原失败及任务证据保留。本报告是代理自测，不代替负责人验收。

## 已实现与总体结果

M04 用户管理、M07 完整帮助、M10 全局监控、M11 取消、M12 系统日志、M30 复制、M32 准备模板、M41 适配隔离、M46 进度、M55 历史筛选均已实现并测试。新增 f20261102_p1 迁移已应用平台及专用测试库；21 张业务表加 Alembic 表。新功能复用原认证、权限、快照、队列、六关键字和报告，不创建第二浏览器执行通道。

全量 **83 项后端/Worker、9 项前端测试通过，零失败、零跳过**；39 条 OpenAPI 路径、Ruff、ESLint、TypeScript、生产构建、npm audit 通过。实际 P1 脚本 12 项、新 UI Dev/Demo 各 13 项、既有报告 Demo 回归 8 项通过。真实业务 #47/#48/#49 各 36 PASS，全部精确清理；诊断 #50–#54 五分支符合预期。隔离恢复演练通过。机器可读索引见 [p1-summary.json](evidence/p1-summary.json)。

## 自动化与真实环境的区分

全量命令 `pwsh -NoProfile -File scripts/Verify.ps1`，包括实际 MySQL、Chromium 固定页面及专用测试进程，不是 SQLite 或纯模拟结果。原始 JUnit/coverage 在 `.local/pytest-final.xml`、`.local/coverage.json`；交付摘要纳入 Git。测试累计数据保留，不清库。本轮最终后端开始时间为2026-11-02T17:54:14.711544+08:00，耗时90.722秒；前端9项于17:55:48 +08:00通过。

| 测试文件 | 数量 | 覆盖 |
| --- | --- | --- |
| test_auth_assets | 6 | 登录、refresh、退出、权限与资产 |
| test_boundaries | 9 | Schema、原子回滚、并发幂等与恢复 |
| test_contract | 1 | 权威契约及实际响应 |
| test_engine | 22 | 六关键字正反、状态、预算、定位与来源 |
| test_mvp2 | 18 | 定位诊断、快照、报告、汇总 |
| test_p1 | 10 | 用户/会话、复制/模板、取消竞争、进度、筛选、帮助、日志 |
| test_p1_adapters_recovery | 4 | 四种真实定位及替换隔离、文件边界/失败、恢复校验与禁止覆盖 |
| test_queue | 6 | MySQL领取、冻结、所有权与证据权限 |
| test_runtime | 2 | 单实例、串行、长步骤心跳与收尾 |
| test_snapshot_validation | 1 | 执行前重验冻结 Schema |
| test_worker_faults | 4 | 实际启动失败、关闭浏览器、硬退出/恢复、截图故障 |
| 前端 6 文件 | 9 | 请求刷新/匿名恢复、编辑器、报告、诊断、历史过滤、安全登录跳转 |

关键新增断言：停用/重置/身份修改撤销会话；并发旧密码登录与重置不得产生可用旧会话；禁止自停用/自降权；测试人员管理 API 拒绝；用例复制不带结果，模板跨项目及超过500步原子回滚、使用目标 CASE_RUN_ID；MySQL 实际领取/取消与完成/取消竞争；已提交取消不被 COMPLETED 覆盖，失联保留原因且为 INTERRUPTED；运行取消阻止后续 INPUT，关闭浏览器并保存真实截图；完成数和取消中；API日志只保留安全元数据；定位诊断最终失败也属于异常筛选。

总行覆盖 **1877/2704 = 69.42%**（最终摘要以 p1-summary.json 为准）。API 86%、management 93%、queries 98%、task_service 93%、audit 100%、security 82%、adapters 96%。Worker 独立进程与界面脚本的真实运行不进入 pytest 主进程的行统计，且部分分支未覆盖；不能宣称全项目80%。

## P1 实际运行

执行 `.venv\Scripts\python.exe -m scripts.verify_p1`，12 项检查全部通过，证据 [p1-live.json](evidence/p1-live.json)。

| 任务/对象 | 实际观察 |
| --- | --- |
| #44 RUNNING 取消 | 真实独立登录并导航 RuoYi，只读；前6步 PASS，当前 WAIT 和后续断言 SKIPPED/TASK_CANCELLED；原因保留，现场PNG由鉴权接口核验 |
| #45 QUEUED 取消 | 未执行即 CANCELLED，无业务动作 |
| #46 后续任务 | 原 Worker 继续执行独立只读用例成功，未被取消资源污染 |
| 项目8/副本18/模板1 | 从业务用例12复制、模板复制展开；源和目标独立 |
| 平台专用验证用户 | 仅新建验证账号的维护、重置、旧访问/旧密码失效、新密码成功；最终停用 |
| 筛选和日志 | 组合过滤命中原任务，管理审计与实际 Worker 事件可追踪；测试人员越权拒绝 |

运行取消需等待当前有界浏览器调用结束；步骤/启动上限120秒、独立截图预算最大10秒，加资源关闭与数据库调用，不承诺瞬时停止。不会撤销已发生的业务操作。没有页面或采集失败时记录真实原因，不制造截图。

## 六类真实业务复验

`scripts.verify_p1`完成P1检查后，调用`verify_mvp2.main(.local/p1.json)`执行三次回归，并保存到独立的`ruoyi-p1-regression.json`。使用模板展开后的独立业务副本18，独立 Context、RUN_ID、CASE_RUN_ID，不复用上次状态。全部浏览器动作由正常独立 Worker 执行；只通过通知公告页面维护本次专用记录。

| 任务 | RUN_ID / CASE_RUN_ID | 结果 | 墙钟 ms | 排队 ms | 步骤合计 ms | 截图/日志 |
| --- | --- | --- | --- | --- | --- | --- |
| #47 | c99867e9e550 / 413ef1b71be72299 | 36 PASS，清理成功 | 12037 | 366 | 6390 | 36 / 77 |
| #48 | c994d5a64623 / dbcf327e285a326b | 36 PASS，清理成功 | 12068 | 568 | 6478 | 36 / 77 |
| #49 | 3684a26b557c / 3c76ea85dbb27a94 | 36 PASS，清理成功 | 11963 | 91 | 6509 | 36 / 77 |

平均墙钟 **12022.67 ms**，不含排队。108 张 PNG 经鉴权接口读取并核对文件标识；每次精确删除、再次查询为空。登录1–6、准备7–8、空提交/必填和新增9–16、查询17–20、修改21–29、删除与再次查无30–36。原始报告、快照、状态实测、日志、清理与文件哈希见 [ruoyi-p1-regression.json](evidence/ruoyi-p1-regression.json)。

同脚本定位诊断 #50 唯一可见、#51 多匹配、#52 不存在、#53 准备失败、#54 无准备跳登录页均符合预期；错误分别为 LOCATOR_NOT_UNIQUE、ELEMENT_NOT_FOUND、PREPARATION_FAILED、PREPARATION_REQUIRED。失败结论不因准备 PASS 或截图 CAPTURED 变成通过。历史真实失败/定位修复见 MVP2_TEST_REPORT，不改写旧结果。

## 实际界面及修复

`.venv\Scripts\python.exe -m platform_app.worker --verify-ui-p1`：Dev 5180 和 Demo 5100 各 **13 项通过，零 pageerror**。实际界面新增/编辑/启停/重置本次平台用户，六帮助、复制、模板编辑和12步独立展开，全局当前步骤、带原因取消、报告和日志、测试人员路由限制。Dev 任务55、Demo任务56；新用户最终停用。证据 [Dev](evidence/platform-p1-ui-dev.json)、[Demo](evidence/platform-p1-ui.json) 及 platform-p1-*.png，已目视检查主要布局。

首次 Dev 复验发现匿名恢复回调与导航竞争、/users 登录跳转丢失。修复为初始化静默恢复和内部路由白名单，补充回归；原始失败图保留，修复后两模式均通过。模板编辑输入宽度随后调整并在 Demo 实测。旧报告、深链接、状态/截图/日志导航和诊断表单再次由 `--verify-ui-mvp2` 检查，Demo **8项通过**，报告25、诊断57，无浏览器错误；本次结果单独保存在[evidence/platform-mvp2-ui-p1.json](evidence/platform-mvp2-ui-p1.json)，图片加-p1后缀，旧版原证据保留。

## 停机备份、隔离恢复及部署

实际运行 Check-Environment、Dev/Demo Start/Stop、Health、Postman 本机健康5断言通过；没有升级锁定依赖或新增基础设施。新增审计和全局管理不开放新监听端口。

先停机备份 pre-phase-f：21表/196文件，保存原MVP-2；最终停机备份 phase-f-final：**22表/335文件（含331个storage文件及私密恢复文件）**。mysqldump、前后表记录数和内容哈希及所有文件SHA-256校验通过，备份目录不进入Git。

负责人明确批准新增 `gp_webautotest_restore_20261102_f` 及仅该库给 `gp_webauto@localhost` 的权限。实际执行 provision_recovery、Restore 至 `.local/recovery-f/storage`。22表记录和内容哈希一致，331文件一致，4个AES-GCM凭据验证通过；恢复应用登录、项目、冻结报告57、鉴权PNG324读取通过。先校验精确表哈希，再应用验证仅在恢复库新增会话与审计。没有启动恢复Worker或重跑任务，原库/原测试库/若依库未被覆盖。恢复证据 [recovery-p1.json](evidence/recovery-p1.json)。随后重启原平台，API/DB/Worker健康。最终代码重启后，实际51–54失败诊断均被exceptional=true命中并被false排除，50唯一成功诊断不列异常；QUEUED/RUNNING均为0，Postman健康5断言再次通过。

恢复工具还通过篡改、越界和禁止原库覆盖测试；完整命令、安全停止、凭据备份与恢复条件见 [OPERATIONS](OPERATIONS.md)。破坏性 downgrade 未执行，保留迁移脚本及风险说明。

## 未验证、限制与未纳入

已实现和测试结论只覆盖本机授权部署与明确列出的受控故障。未做共享MySQL实际停服、跨机器恢复、LAN/公网部署或长期负载测试。截图OSError为注入，真实Worker硬退出为专用验证进程，不声称损坏过实际磁盘或服务。

单机串行Chromium，不承诺任意控件和页面适配、业务副作用恰好一次或自动重跑。路由懒加载后主JS约842.70kB，仍有构建体积提示；构建和本机UI通过。秘密扫描仅覆盖候选文本与本机已知秘密/JWT，图片遮罩另以真实截图检查，不能宣称穷尽所有泄露模式。

P2（多浏览器、并发、数据集、备用定位/影响分析、高级权限、多环境、独立报告导出）与OUT均未纳入。A–F工程交付和自测完成；负责人最终验收、论文写作审核及学校提交尚未由代理代办。
