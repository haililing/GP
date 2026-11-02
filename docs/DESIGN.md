# A–F 架构与实施设计

当前完成F；下文MVP-1/MVP-2段落保留当轮设计，新增F设计见末节及PHASE_F_DESIGN.md。架构仍适用，取消/管理能力按最新F段和STATE_MACHINE/OpenAPI解释。

2026-11-02。依据两份基线（实施前 v2.0，交付时同步为 v2.1）；负责人本轮明确授权自主详细设计、编码与验证，范围到阶段 D。这里细化实现，不改变最终 E/F 必交付范围。

```mermaid
flowchart LR
  U[用户浏览器 Vue3/TypeScript] -->|同源 /api/v1| A[Flask / Waitress]
  A -->|资产、JWT会话、快照、队列| D[(MySQL 平台独立库)]
  W[独立 Python Worker / Windows进程锁] -->|原子领取、所有权写入| D
  H[Worker 独立心跳线程] -->|独立会话 / DB UTC| D
  W --> B[Playwright Chromium]
  B --> R[RuoYi 本机部署]
  W --> F[本地 storage 截图和轮转日志]
  A -->|授权后文件读取| F
```

Flask 请求不启动 Playwright。Worker 才执行浏览器操作；本机盘点浏览器也通过 Worker 入口。每用例独立 Context；六个内置执行函数和定位、状态、证据适配模块分离。进程生命周期锁用 Windows msvcrt 字节锁，原子领取再用 MySQL 行锁。心跳每 10 秒独立更新，超过 60 秒且触发检测后收尾，无危险自动重跑。

状态：CREATED → QUEUED → RUNNING → COMPLETED / FAILED / INTERRUPTED。保留 CANCELLED 数据枚举但本轮无人工取消入口。COMPLETED 不等于通过。运行写入需 RUNNING + worker_id，所有权丢失立即停止后续动作。任务超时为 FAILED；进程或浏览器失联为 INTERRUPTED。未开始结果 SKIPPED；禁用步骤 SKIPPED/STEP_DISABLED。

配置与校验：Pydantic 显式请求 Schema 拒绝未知字段，JSON Schema 描述六类参数；状态七种规则逐分支校验。Schema 和 OpenAPI 先于对应实现保存。状态正则限 256 字符、输入 URL 限 4096 字符、regex 单次 20ms；文本折叠连续空白。占位符只替换 TASK_ID、RUN_ID、CASE_RUN_ID；字面量以 `$${...}` 转义一次，未知占位符拒绝，无表达式求值。

Element 支持 input、textarea、button、link、text、native_select、element_select；后者从实际控件 input 的 aria-controls 定位当前打开面板，限定唯一可见 option 并检查选中值。SELECT by=value 对 Element Plus 不支持，保存时拒绝；native_select 支持 label/value。定位字符串不插值。

认证：Argon2id；JWT access 15 分钟仅前端内存；refresh 7 天 HttpOnly SameSite=Strict Cookie；单独 CSRF Cookie 与请求头双提交。刷新锁定会话行后轮换 jti，旧 refresh 作废。退出可仅用 refresh + CSRF；access 每次检查用户启用和会话撤销。两类平台账号由本地安全初始化随机生成，绝无公开默认密码。

SecretConfig 用 AES-256-GCM；每项目引用名唯一，API 只返回元数据，不返回密文/明文；敏感元素必须以 secret_ref 输入，断言不得使用秘密。快照保存引用和非敏感模板及变量，Worker 才解密。异常采用稳定安全消息，不输出第三方调用堆栈、SQL 或密码。URL 去查询参数与片段；截图遮罩敏感元素和 password 输入，不可安全遮罩时不保存。

环境 origin 仅明确的 http/https origin，MVP 默认本机；OPEN、所有导航请求及最终页面地址均校验允许列表，点击导致的外站重定向被阻止。文件路径解析后需仍在 storage 根目录，通过权限接口读文件，不映射静态路径。

历史保留：资产删除为停用并保留记录；状态/元素存在当前引用时禁止删除。任务提交时事务冻结所有步骤、状态展开、元素、关键字版本、环境和全局配置；后续普通资产修改不影响历史。项目/提交者/凭据撤销为安全例外，领取与步骤前重新检查。

API 权威文件 docs/api/openapi.yaml；字段字典由迁移和 SQLAlchemy 实体同步生成至 docs/DATA_DICTIONARY.md。页面以项目工作区为中心：项目及默认环境 → 页面/元素/状态 → 用例和有序步骤 → 提交任务 → 最小结果与执行日志。管理员仅增加本轮已有关键字和执行配置入口，不出现未实现的用户管理或诊断按钮。

## MVP-2 实施设计（2026-11-02）

本轮授权扩展至阶段 E，P1/P2 不纳入。先重跑 MVP-1：实际 MySQL 与 Chromium 的 47 项测试全部通过，保留起始实现到 ce37b33。既有 README、TASKS 等状态滞后及缺少 TEST_REPORT/TRACEABILITY 是文档缺口，本轮同步补齐，不把引用当成证据。

M22：新增严格 LocatorCheckInput；Idempotency-Key 在创建者 + CREATE_LOCATOR_CHECK + 键下唯一，请求摘要包括目标元素 ID。一个事务创建任务、冻结目标及其 Page、准备步骤、状态、变量、环境和全局配置、结果行并排队。无准备时生成 OPEN Page.path 的 TaskCase，原用例引用为空。准备失败后 probe_result.executed=false / PREPARATION_FAILED，不继续观察。总诊断预算包括启动、准备和观察；Worker 在同一上下文观察目标数量与可见性，不点击目标。观察成功仅表示唯一可见。基础设施错误沿用普通终结及所有权规则。Task 新增可空 probe_result JSON；证据文件沿用 Artifact，诊断最终截图关联 Task，step_result_id 可空。迁移可回退该新增列，回退会丢失诊断结论，需先备份。

M54/M56：GET results 同时返回 task、summary、probe_result 和按 TaskCase 顺序的 cases，附冻结用例快照及原始步骤定义。汇总以计划用例为分母，区分 pending/running 与终结结果，禁用步骤只进入步骤统计；比例为 0–1，零分母 null。final 要求任务终态且无未结束结果。诊断 cases 标为准备流程，conclusion 根据 probe；不将准备通过或 COMPLETED 显示为定位通过。排队时间、任务墙钟时间、步骤实际耗时分别显示；中断时间标记为检测或确认时间。

前端从任务报告选择用例、步骤，在同页查看冻结配置、断言/状态实测、对应日志和已认证截图，支持 URL 中的 task/case/step 深链接及重载恢复。元素列表增加定位诊断表单，明确目标、准备流程及有副作用的准备步骤提示。诊断创建重试复用幂等键；用户修改目标/参数后生成新键。不增加管理员监控、人工取消、复制、模板、导出或高级筛选。

验证：补齐诊断的权限/幂等竞争/事务回滚/准备失败/无准备/预算/多匹配/不可见/快照测试；统计边界与报告契约测试；Worker 真实启动失败、异常关闭与硬退出恢复。真实公告业务链每次独立登录、准备并清理本次记录，覆盖登录、查询、新增、修改、删除、必填校验；相同场景独立运行至少三次，保留运行标识、步骤映射、耗时与清理结果。

无准备流程时额外比较实际路径与冻结目标 Page.path；发生同源跳转（例如登录页）返回 PREPARATION_REQUIRED，不在错误页面观察目标。这是第 11 节“缺少准备不能假称到达业务页”的实现细化，已同步基线和契约。

## 阶段 F 当前设计与验证（2026-11-02）

详细方案见PHASE_F_DESIGN；负责人已授权自主实施，十项P1现已实现并自测。Vue增加用户/监控/系统日志/帮助，工作区复用TaskHistory、复制和TemplateManager；请求仍仅经Flask提交/查询/管理，浏览器始终经原独立Worker。

User修改锁Role与User，登录也锁User；身份/启停/重置撤销AuthSession。RunLog增加source/actor_id，审计与管理修改同事务；请求日志仅安全方法/路由模板/状态，不含body/header/query。API/Worker异常用稳定脱敏消息与受限轮转文件。完整39路径请求响应以OpenAPI为准。

StepTemplate是同项目步骤JSON，使用普通Schema/引用校验；锁目标用例后复制插入、重排并限制500步。不保存运行时模板链接。副本不复制结果，目标CASE_RUN_ID独立；模板更新不改变当前用例/历史快照。

Engine通过LocatorAdapter完成普通执行/状态/诊断/遮罩定位，EvidenceStorage约束文件解析和写入；实际四定位及替换隔离/写失败通过。Worker取消以guard、行锁、真实现场和资源关闭收尾；终态与竞争详见STATE_MACHINE。列表/详情/报告以同一progress定义返回当前case/step及完成数量，后端先授权再筛选。

f20261102_p1已应用，新增模板表、日志来源/actor及查询索引；21业务表加Alembic。Backup持单实例锁，在API/Worker停止下导出DB、核对前后表哈希、复制文件及秘密；Restore禁止原库/非空目标，仅向获批独立恢复库导入并精确验证，应用检查后仍不启Worker。22表/331文件/4凭据及登录/报告/截图读取实际通过，原平台重启健康，证据见recovery-p1.json。无新基础设施或部署边界变更，P2/OUT未纳入。
