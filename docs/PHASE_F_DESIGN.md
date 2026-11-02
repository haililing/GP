# 阶段 F 详细设计与验收安排

2026-11-02。负责人本轮授权在 MVP-2 上自主完成全部 P1 与最终交付；P2/OUT 不纳入。起点 b7516a5，工作分支 codex/phase-f。现有实现、历史快照、证据及专用公告数据授权保留。

| 需求 | 设计与契约 | 验收 |
| --- | --- | --- |
| M04 | 管理员用户列表/新增/完整编辑/重置密码；仅 admin/tester。Argon2id；停用、角色变化、改名及重置撤销会话。锁 admin Role 行保护最后启用管理员，禁止自停用或自降权。操作仅针对本次新建平台验证账号 | HTTP 越权、唯一名、非法角色、会话撤销、最后管理员并发保护；真实管理界面 |
| M07 | GET keywords 追加代码维护的帮助：参数分支、适用元素、成功条件、异常、示例；两角色可查看，说明启停仍仅管理员 | 六类帮助及 Schema 一致；前端目录与步骤编辑器帮助入口 |
| M10/M55 | GET tasks 保留项目所有者过滤，管理员可全局查询；task_id/project_id/case_id/status/result_status/created_from/created_to/exceptional，多条件 AND，UTC 含时区边界、分页。用例关联来自 TaskCase，未提交时来自 case_ids | 组合、非法值/时间、分页、历史引用及权限；真实界面筛选 |
| M11 | POST tasks/{id}/cancel {reason}，仅管理员。锁任务行与领取/完成竞争。CREATED/QUEUED 直接 CANCELLED；RUNNING 仅保存请求。Worker guard 发现后停止后续动作，保存可用现场、关闭 Context/Browser，再终结。相同待处理请求幂等；终态 409 | 等待取消、运行取消、完成竞争、失联保留请求、旧所有者拒绝、真实 Worker 清理 |
| M12 | 复用 RunLog，追加 source/actor_id；API 请求仅存方法、路由模板、状态和请求号，不存请求体、头、查询串。管理审计与修改同事务；Worker 事件区分来源。数据库故障写脱敏轮转文件；GET system-logs 仅管理员，含来源/级别/事件/任务/请求/操作者/时间筛选 | 密码/Token 不泄露、授权、筛选、真实 API 与 Worker 日志 |
| M30 | POST test-cases/{id}/copy {name}，同项目深拷贝元数据与全部步骤，不复制任何结果；原子校验，生成不同主键 | 源/副本独立编辑，旧任务快照不变，跨项目拒绝 |
| M32 | 新增 StepTemplate(project_id/name/description/steps JSON/enabled)。项目内 CRUD；steps 与普通步骤同 Schema/引用校验。POST step-templates/{id}/apply {case_id,insert_after?} 原子展开、重排后保存；省略位置为末尾，0 为开头。锁目标用例，最多500步；无运行时模板依赖 | 源模板变更不影响用例/历史，变量取目标 CASE_RUN_ID，跨项目/禁用/超量回滚 |
| M41 | 已有 Engine、Budget、证据模块复用；抽取唯一 LocatorAdapter 与本地 EvidenceStorage 边界，普通执行/状态/诊断/遮罩共用。以实际 Chromium 与独立目录验证，不增加浏览器或存储服务 | 四定位、严格唯一性、适配替换、路径穿越/写失败、原错误保留 |
| M46 | 任务列表/详情返回 progress：当前用例/步骤、完成数量/计划总数、cancel_pending。结果报告保持原有冻结追溯；3秒轮询并在卸载清理定时器 | 运行长步骤、取消中与终态计数；真实界面 |

取消边界：现有步骤总预算最大120秒，浏览器启动最大120秒；阻塞调用结束后 guard 立即检查。固定/条件轮询约80ms检查。承诺在未发生基础设施故障时，当前有界调用的剩余预算 + 独立截图预算（最大10秒）+ 资源关闭/数据库有界调用时间内响应；不是瞬时撤销。取消与正常完成以同一任务行锁排序，先提交者决定终态；取消请求先提交则 finalize 不得写 COMPLETED。已落库 PASS/FAIL 保留，未完成结果 SKIPPED/TASK_CANCELLED；取消现场保留真实 URL/截图状态。失联仍为 INTERRUPTED。

最终部署：保留本机 Windows/Waitress/Vite/独立 Worker/MySQL。提供 Backup.ps1、Restore.ps1 和恢复验证入口；备份只在本项目 Worker/API 停止时获得一致 DB+storage，保存迁移版本、文件校验和，密钥与账号配置另行受保护保存。恢复仅允许既有授权独立验证库且要求空库及新目录，绝不覆盖平台库；校验迁移、表记录、快照、证据哈希和凭据解密。已有非空验证库不清空，使用迁移建立独立恢复命名空间的方案需先核实授权；不能为演练直接删除原数据。

验证依次进行：MVP-2 起始全量检查 → P1 API/MySQL/Worker测试 → 前端检查 → 本机 Dev/Demo UI → 真实 RuoYi 三次回归与取消只读流程 → 停止/备份/独立恢复/重启/健康 → 契约、字段字典、两基线、追踪、报告、操作与论文对应说明 → Git阶段提交。关键失败先修复再继续。

## 实施收口

十项P1与最终工程资料现已实现、自测并完成隔离恢复。明确追加授权目标为gp_webautotest_restore_20261102_f，仅该库增加现有平台专用用户权限；22表/331storage文件/4凭据及应用读取实际通过。验证结果与限制以TEST_REPORT、TRACEABILITY、OPERATIONS及p1-summary.json为准，不将上表计划条件自动当成实际证据。既有未测破坏性降级、跨机器/共享DB停服边界保留；负责人最终验收与论文提交不由代理代办。
