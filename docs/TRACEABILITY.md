# 需求、实现与验证追踪

记录日期：2026-11-02。需求编号及阶段仅引用[范围基线 v2.3](baseline/01_项目范围与验收基线.md)，执行语义引用[技术契约 v2.3](baseline/02_技术架构与执行契约.md)。本轮完成 F 全部P1与最终工程资料，并回归A–E；下列“通过”均为代理自测，不代替负责人验收。详细结果见[测试报告](TEST_REPORT.md)。

## A–E 实施映射

| 需求 / 阶段 | 实现入口与交付 | 实际验证入口 / 证据 | 状态 |
| --- | --- | --- | --- |
| 阶段 A | [环境](ENVIRONMENT.md)、[架构与 ER](DESIGN.md)、[字段字典](DATA_DICTIONARY.md)、[请求响应契约](api/openapi.yaml)、[关键字 Schema](api/keyword-schemas.json)、[状态机](STATE_MACHINE.md) | 实际配置/源码/端口盘点；OpenAPI 39 路径解析；MySQL 迁移 | 完成 |
| M01–M03 / B | `platform_app/auth.py`、`security.py`、`api.py`；前端登录、路由与刷新队列 | `test_auth_assets.py`、`frontend/src/api.test.ts`；Dev/Demo UI 登录、重载与深链接；未登录及跨项目拒绝 | 通过 |
| M06/M08 / C | `contracts.py` 六关键字 Schema；目录和执行参数管理；安全初始化 | `test_auth_assets.py`、`test_boundaries.py`、`test_snapshot_validation.py`；实际管理员参数 API | 通过 |
| M13–M15 / C | 项目、单默认环境与所有者检查 | `test_auth_assets.py::test_crud_ownership_http`、跨项目引用及结果/文件访问测试 | 通过 |
| M17 / C | 页面与七类状态规则，业务用途及可观察条件 | `test_engine.py::test_seven_state_rules`、`test_state_failures_any_uniqueness_and_budget`；真实链前后状态检查 | 通过 |
| M18–M21 / C | 元素语义、控件、敏感/必填、启停及主定位；引用校验 | `test_auth_assets.py`、`test_boundaries.py`；真实共享定位维护及历史快照对照 | 通过 |
| M25–M29 / C | 普通用例与有序步骤编辑、生成、排序、删除；后端原子校验 | `test_schema_rule_steps_atomic`、`test_cross_project_references_and_secrets`、`StepEditor.test.ts`；真实用例 #12 的 36 步 | 通过 |
| M33–M36 / D | 读取冻结启用步骤；提交/执行前复验；固定函数分派和定位转换 | `test_snapshot_validation.py`、`test_queue.py`、`test_engine.py`；真实 Worker | 通过 |
| M37 / D | OPEN、CLICK、INPUT、WAIT、SELECT、ASSERT | 每关键字正反参数化测试；真实 RuoYi 链含 Element Plus SELECT | 通过 |
| M38–M40 / D | 分类、停止失败用例、后续跳过，继续其他独立用例 | `test_engine.py`、`test_runtime.py::test_worker_heartbeat_serial_results_and_evidence`；真实早期定位失败报告保留 | 通过 |
| M42/M43 / D | 多用例任务、原子冻结、幂等键及重复提交 | `test_queue.py`、`test_boundaries.py`；实际 MySQL 并发/回滚；真实 #23/#24/#25 重复 submit 返回原任务 | 通过 |
| M44/M45 / D | 独立串行 Worker、进程锁、行锁、独立心跳、条件写入和失联收尾 | `test_queue.py`、`test_runtime.py`、`test_boundaries.py`、`test_worker_faults.py`；硬退出测试、旧所有者拒绝与竞争 | 通过 |
| M49–M51 / D | 用例/步骤结果、顺序、时间、断言/前后状态实测 | `test_runtime.py`、`test_mvp2.py`；真实报告 #23/#24/#25 | 通过 |
| M52/M53 / D | 异常、脱敏 URL、截图状态/原因、结构化关联日志、授权文件接口 | `test_queue.py::test_file_permissions_and_path`、`test_worker_faults.py`；108 张真实截图鉴权读取/哈希、登录截图遮罩目视核对 | 通过 |
| M22 / E | `create_locator_check`、同队列 `LOCATOR_CHECK`、准备流程与目标快照、只读 probe、表单入口 | `test_mvp2.py` 的 18 项诊断/报告测试；真实 #38–#42；实际 UI #37/#43 | 通过 |
| M54 / E | `reporting.py`、`ResultsPanel.vue`；用例/步骤分列、零分母、结论优先级、时间分列、分布图 | `test_mvp2.py`、OpenAPI 响应校验、`ResultsPanel.test.ts`；Dev/Demo UI 汇总图 | 通过 |
| M56 / E | 任务→用例→步骤导航；冻结定义、状态/断言、关联日志、鉴权图片、重载链接 | `ResultsPanel.test.ts`、真实 UI 各 8 项；报告定位至 #25 第 11 步及 2 条关联日志 | 通过 |
| 六类真实业务 / E | 专用公告 36 步业务链；仅页面操作本次运行标识 | 三次独立 #23/#24/#25 各 36 PASS；每次精确删除和重复空查询；[原始证据](evidence/ruoyi-mvp2.json) | 通过 |
| 规定故障 / E | 预算、分类、恢复、证据收尾及脱敏 | 执行器、队列、诊断及 4 项浏览器/Worker/截图故障测试；[测试报告](TEST_REPORT.md) 分类说明 | 通过 |

`test_mvp2.py` 含诊断和汇总测试，不应把 18 项全部表述为真实 RuoYi 场景。实际浏览器故障由受控夹具和专用测试进程触发；真实业务证据另列。

## 六类场景的确切步骤

三次均执行平台用例 #12 的同一冻结结构，TaskCase 具有独立 CASE_RUN_ID 和独立浏览器上下文，无跨任务登录态或数据依赖。步骤序号为报告中的 `step_no`。

| 类别 | 步骤 | 行为及断言 |
| --- | --- | --- |
| 登录 | 1–6 | 打开登录页，填写授权账号及安全密码引用，提交；前后状态及导航证明已登录并进入公告模块 |
| 表单提交 | 9–16 | 打开新增，空提交后第 11 步断言“公告标题不能为空”；填写标题、类型、内容，提交并检查成功状态 |
| 新增 | 9–16 | 创建 `AI_AUTO_TEST_${CASE_RUN_ID}`，第 15 步检查弹窗关闭，第 16 步断言新增行的完整标题 |
| 查询 | 17–20 | 按本次完整标题查询，断言唯一行标题与独立运行变量一致 |
| 修改 | 21–29 | 仅编辑本次记录，保存为完整原标题加 `_EDIT`，重新查询并断言新值 |
| 删除 | 30–36 | 精确本次记录、核对确认框后删除；断言“暂无数据”，再次查询并重复断言不存在 |

第 7–8 步为导航后初始查询准备。清理包含在每次业务链内，证据保存后验证删除结果；失败分支另建独立登录和精确查询/清理任务，不扩大选择条件。

## F / P1 实施映射

| 需求 | 实现入口 | 实际验证与证据 | 状态 |
| --- | --- | --- | --- |
| M04 | management.edit_user、auth登录锁、/users、Users.vue | test_p1用户/会话/并发密码重置、实际新用户管理界面Dev/Demo | 通过 |
| M07 | keyword_help.py、代码Schema、KeywordHelp/Help | 六Schema示例校验、两角色实际帮助界面 | 通过 |
| M10/M55 | queries.task_filters、API授权、TaskHistory/Monitor | AND/UTC/分页/非法值/归属、CREATED/冻结关联、诊断目标失败异常筛选；实际全局及项目界面 | 通过 |
| M11 | task_service取消行锁、Worker guard/收尾、监控原因输入 | MySQL领取/完成竞争、失联保持请求、实际Chromium清理、真实44/45取消及46后续成功 | 通过 |
| M12 | audit.record、API请求日志、RunLog来源/actor、SystemLogs | API安全元数据、管理事务、Worker实际事件/关联与越权、UI日志及秘密扫描 | 通过 |
| M30 | management.copy_case、/test-cases/{id}/copy、工作区 | 副本与源独立且无结果；业务副本18真实47–49，各36PASS | 通过 |
| M32 | StepTemplate、apply_template、TemplateManager/StepEditor | 原子复制/重排、500步/跨项目回滚、目标变量、UI12步及真实业务 | 通过 |
| M41 | worker/adapters的LocatorAdapter/EvidenceStorage及Engine注入 | 实际四定位和替换隔离、目录边界/写失败、原异常保留回归 | 通过 |
| M46 | reporting.task_progress、列表/报告/详情、3秒轮询 | 当前case/step、完成/总数、取消中、卸载清理；真实UI任务55/56 | 通过 |
| F 备份恢复 | Backup/Restore/recovery、操作手册 | 获授权的独立库22表/331文件/4凭据及登录/报告/PNG校验、原平台重启健康 | 通过 |
| F 最终资料 | README、OPERATIONS、THESIS_MAPPING及完整设计/记录 | Verify83后端/9前端、真实12、Dev/Demo13、旧报告Demo8、三次36步清理、两基线同步和Git提交 | 工程交付完成，待负责人最终验收 |

任务47/48/49执行模板展开后的业务副本18，同原36步结构；早期任务23–25及原用例12保留。脚本/夹具不向用户提供任意代码执行。M47是M11历史别名，不重复计数。

## 未纳入及未验证

G/P2的M05、M09、M16、M23、M24、M31、M48、M57未开展；OUT不实现、不计入验收。未验证共享MySQL实际停服、跨机器恢复、LAN/公网或长期负载。代理完成工程交付与自测，不代办负责人最终验收和论文提交。
