# MVP-1 详细设计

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
