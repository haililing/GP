# 基于 Python 的 Web 应用自动化测试平台

当前交付为 **阶段 A–F：MVP-1、MVP-2、全部 P1 与最终工程交付资料**。2026-11-02 已完成代理自动化及真实环境自测、隔离备份恢复演练；负责人最终验收和论文提交仍由负责人完成。P2、OUT 未开展。

功能与执行行为以两份 v2.3 基线为准：[范围基线](docs/baseline/01_项目范围与验收基线.md)、[技术契约](docs/baseline/02_技术架构与执行契约.md)。交付入口：[测试报告](docs/TEST_REPORT.md)、[需求追踪](docs/TRACEABILITY.md)、[操作维护](docs/OPERATIONS.md)、[论文对应说明](docs/THESIS_MAPPING.md)、[实施规则](AGENTS.md)。

## 已交付与已验证

Vue 3 + TypeScript、Flask/MySQL、独立串行 Playwright Python Worker、本地证据存储。已具备两角色认证和后端权限、项目及测试资产管理、六关键字、状态检查、白名单运行变量、不可变快照、持久队列、独立心跳和失联恢复、定位诊断、统计和冻结报告追溯。

阶段 F 增加用户新增/编辑/启停/重置、完整关键字帮助、管理员跨项目监控/取消/系统日志、项目历史组合筛选、用例独立复制、准备模板复制展开、当前步骤与完成进度，并验证定位和存储适配隔离。取消保留已完成结果和原因，停止后续操作、采集可用现场并关闭资源；已发生的业务动作不会回滚。

全量检查为 **83 项后端/Worker、9 项前端测试通过**，零失败、零跳过；39 条 OpenAPI 路径校验、静态/类型检查、构建、依赖审计通过。真实 RuoYi 六类业务三次回归 #47/#48/#49 各 36 步 PASS 并精确清理；实际 P1 验证 12 项、Dev/Demo 新界面各 13 项通过。隔离恢复 22 张表和 331 个 storage 文件校验一致，4 个凭据及恢复后的登录/报告/截图读取通过。详见[证据摘要](docs/evidence/p1-summary.json)。

## 本机安装与启动

实际验证：Windows 11、Python 3.12.15、Node 24.22.1 LTS / npm 11.20.0、MySQL 8.0.46、Playwright 1.64.1 / Chromium 156.0.8078.4。依赖版本由 `requirements.lock`、`frontend/package-lock.json` 锁定；完整盘点见[环境记录](docs/ENVIRONMENT.md)。

在项目根目录的 PowerShell 中执行：

```powershell
pwsh -NoProfile -File scripts/Check-Environment.ps1
pwsh -NoProfile -File scripts/Install.ps1
pwsh -NoProfile -File scripts/Start.ps1 -Mode Demo
pwsh -NoProfile -File scripts/Health.ps1
```

演示地址 `http://127.0.0.1:5100`。初始化账号在受保护的 `.local/credentials.json`，没有公开默认密码。开发使用 `Start.ps1 -Mode Dev`，前端 `http://127.0.0.1:5180`，Vite 代理 API。仅绑定本机，重复启动拒绝，切换模式前先 Stop。

安装保留现有 `.local/config.json`。首次无配置的 bootstrap 仅适用于这台已授权电脑：从实际核实的 `D:/RuoYi-Vue/.../application-druid.yml` 读取本机连接，创建独立平台/测试库和专用数据库用户。移机须先核实部署和建库授权；已有数据库却缺配置时停止，不能删库重试。

配置可由 `GP_CONFIG` 指定私密文件，或以 `GP_DATABASE_URL`、`GP_JWT_SECRET`、`GP_ENCRYPTION_KEY`、`GP_STORAGE_ROOT` 注入。测试使用独立 `test_database_url`。启动/停止遵守配置中的 storage；秘密、备份、登录态及 `.local` 不进入 Git。不要在截图或对外材料中展示秘密配置。

## 使用流程

1. 登录后创建项目，保存默认环境和明确的来源白名单，以安全引用配置被测凭据。
2. 管理页面、元素、状态、用例及有序步骤。六关键字帮助解释参数、适用控件、成功条件和异常；保存时后端校验全部引用。
3. 需要复用时复制用例，或从普通步骤建立准备模板后插入目标用例。模板展开为独立步骤，修改源不改变目标；变量按目标 CASE_RUN_ID 取值，不继承其他用例会话。
4. 选择同项目用例并提交任务，由独立 Worker 串行执行。历史列表可按任务/用例/生命周期/用例结果/时间/异常筛选，显示当前步骤及完成数。
5. 在报告中依次选择用例、步骤，查看冻结定义、断言/状态实测、关联日志及鉴权截图。task/case/step 地址可重载，未登录时先登录再恢复。
6. 在元素列表提交定位诊断，必要时选择已授权的准备用例。准备失败不观察目标；无准备跳到登录页提示 PREPARATION_REQUIRED；唯一可见仅说明定位观察成功。
7. 管理员在用户管理维护平台账号，在全局监控查询所有项目并填写原因取消任务，在系统日志按来源/事件/任务/请求/操作者/时间追踪。测试人员无这些管理 API 权限。

COMPLETED 表示处理完成，业务结论另看 PASS/FAIL。运行取消先显示“取消中”，有界浏览器调用结束后收尾；失联仍记 INTERRUPTED，不冒报取消成功。

## 自动检查与真实复验

```powershell
pwsh -NoProfile -File scripts/Verify.ps1
.venv\Scripts\python.exe -m scripts.verify_p1
.venv\Scripts\python.exe -m platform_app.worker --verify-ui-p1
.venv\Scripts\python.exe -m platform_app.worker --verify-ui-mvp2
```

Verify 包含权威契约、Ruff、真实 MySQL/Chromium 测试、前端 lint/test/build、npm audit、交付候选文本秘密扫描。真实验收需要既有 RuoYi、专用账号与独立 Worker 健康；所有浏览器执行由 Worker 承担。

已有业务配置可重复执行 `.venv\Scripts\python.exe -m scripts.verify_mvp2 --runs 3`；`verify_p1`自动使用独立P1配置和证据文件执行三次业务回归，保留MVP-2证据；具体见[操作文档](docs/OPERATIONS.md)。只授权通过本机通知公告页面操作本次 `AI_AUTO_TEST_${CASE_RUN_ID}` 专用记录；不修改已有公告、被测账号、权限或数据库。失败先保存证据，再精确查询和清理；清理失败使验收失败，不扩大删除范围。

## 停止、备份与恢复

```powershell
pwsh -NoProfile -File scripts/Stop.ps1
pwsh -NoProfile -File scripts/Backup.ps1 -Destination D:\GP-WebAutoTest\.local\backups\新的备份目录
.venv\Scripts\python.exe -m scripts.recovery validate --source D:\GP-WebAutoTest\.local\backups\新的备份目录
pwsh -NoProfile -File scripts/Start.ps1 -Mode Demo
```

Stop 仅核实并管理本项目进程，通知 Worker 清理浏览器。备份要求 API/Worker 已停止，使用进程锁、mysqldump、前后表哈希和文件哈希；目录含数据库、storage、解密密钥、私密配置及初始化凭据，ACL 限本机用户和 SYSTEM，必须整体妥善保管。

本次获明确批准，创建 `gp_webautotest_restore_20261102_f`，仅给现有 `gp_webauto@localhost` 增加该库权限，导入 `.local/backups/phase-f-final` 至 `.local/recovery-f/storage`，22 表/331 文件及应用读取验证通过；未启动恢复 Worker，恢复现场保留。恢复命令与条件见[操作维护](docs/OPERATIONS.md)。Restore 拒绝平台库、原测试库、非空库及已存在目标目录，不清空失败现场。再次演练必须获得新的独立目标授权，不能复用非空目标。

异常退出后，确认旧 Worker 停止并释放锁再 Start。超过 60 秒心跳失联且查询/Worker 检测后转 INTERRUPTED，保留取消原因，不自动重跑；先检查业务残留再新建任务。

启动自动迁移，当前 head `f20261102_p1`。需要手动升级时执行 `.venv\Scripts\python.exe -m flask --app run db upgrade`。F 回退会删除模板/审计字段，E 回退会删除诊断结论；保留降级脚本，但未执行破坏性回退。需先停机备份并明确批准具体数据损失，不能以清库解决普通故障。

既有本机验证码原值在 `.local/ruoyi-captcha-original.json`；按原授权执行 `.venv\Scripts\python.exe -m scripts.configure_ruoyi --restore` 可恢复。此操作不重置账号或权限。

## 限制与交付边界

单机、单 Worker 串行、Chromium、本地文件系统和两角色/项目所有者模型。全项目 pytest 行覆盖率约 69.42%，独立 UI 不计入此数；未验证共享 MySQL 实际停服、跨机器恢复或局域网/公网部署。生产主 JS 约 842.70 kB，仍有 Vite 体积提示，构建和本机界面已通过。取消不能撤销已提交业务动作。

P2 多浏览器/并发/数据集/备用定位/高级授权/独立报告导出以及 OUT 能力未纳入。工程交付完成及自测通过，不替代负责人最终验收和毕业设计论文提交。
