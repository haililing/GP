# 安装、使用、停止与恢复手册

适用2026-11-02本机交付，目录 `D:\GP-WebAutoTest`，仅127.0.0.1。先阅读 README、环境盘点、两份v2.3基线；依赖和被测系统不能按其他机器猜定。账号与密钥不写入本手册。

## 安装与运行

PowerShell在项目根执行：

```powershell
pwsh -NoProfile -File scripts/Check-Environment.ps1
pwsh -NoProfile -File scripts/Install.ps1
pwsh -NoProfile -File scripts/Start.ps1 -Mode Demo
pwsh -NoProfile -File scripts/Health.ps1
```

Check核实Python3.12、实际Node LTS、MySQL/mysql/mysqldump和安装的Chromium。Install复用受保护配置、安装锁文件依赖、迁移/安全初始化和构建。迁移失败应保留现场修复，不能删除已有库。当前Alembic head `f20261102_p1`。已有记录不被初始化覆盖。

Demo同源提供前端/API于5100。Dev用 `Start.ps1 -Mode Dev`，5180前端代理5100 API。两者都启独立Worker并等待心跳；端口占用、重复启动或锁冲突会拒绝，不能终止未知进程解决占用。`Health.ps1`应分别显示api/database/worker=true。初始化两角色凭据在 `.local/credentials.json`；用管理员用户管理建立后续专用账号。

配置实际从 `.local/config.json`（或GP_CONFIG）读取。支持GP_DATABASE_URL、GP_JWT_SECRET、GP_ENCRYPTION_KEY、GP_STORAGE_ROOT覆盖；存储根必须与启停记录一致。新机器先核实本机MySQL、建库授权和被测部署；现有bootstrap中RuoYi源码路径仅对本机成立，不可照搬。备份原密钥，否则历史SecretConfig不能解密。

## 操作与验收顺序

1. 测试人员创建项目、默认环境/来源白名单、安全引用；录入页面/元素/状态。只使用已授权的目标地址与测试数据。
2. 用步骤编辑器配置六关键字和前后状态，保存后查看结构。模板从普通步骤建立并展开到当前用例，编辑后与源独立；每用例独立浏览器上下文。
3. 创建任务并提交，在历史查看进度和报告。task/case/step链接定位冻结记录。不要把生命周期COMPLETED视为通过，也不要将诊断准备通过当作目标定位通过。
4. 管理员可跨项目筛选；用户停用/改名/角色修改/重置撤销其会话。全局监控取消必须填原因；等待任务直接结束，运行任务先显示取消中。系统日志可按request_id/task_id追踪，内容不包含请求体/密码/令牌。
5. 真实业务仅限授权通知公告记录完整 `AI_AUTO_TEST_${CASE_RUN_ID}`。不能操作已有业务记录或账号权限。失败先查证据，再精确查询与清理本次数据；无法唯一确认时停止删除。

自动回归：

```powershell
pwsh -NoProfile -File scripts/Verify.ps1
.venv\Scripts\python.exe -m scripts.verify_p1
.venv\Scripts\python.exe -m platform_app.worker --verify-ui-p1
.venv\Scripts\python.exe -m platform_app.worker --verify-ui-mvp2
```

`seed_mvp2`可通过HTTP创建授权配置；已有manifest时保留。P1真实脚本会创建新的平台专用验证用户并最终停用。verify_p1会在12项检查后，使用独立P1配置运行三次36步业务及五类诊断，保存ruoyi-p1-regression.json；单独复验原MVP-2可执行scripts.verify_mvp2 --runs 3。重复真实验收生成新任务和运行标识；不要用重新提交旧任务期待重跑。所有浏览器验证均通过Worker模块。Dev界面检查先以 `$env:GP_UI_BASE='http://127.0.0.1:5180'` 指定，完成后 `Remove-Item Env:GP_UI_BASE`。

## 停止和异常排查

执行 `pwsh -NoProfile -File scripts/Stop.ps1`。仅管理 `.local/processes.json` 中核实属于本项目的进程，通知Worker停止、关闭资源后再停API/Vite，使用启动时记录的storage。长有界调用未结束时停止可能提示稍后重试，不宽泛杀进程。不能因此认为业务已回滚。

| 现象 | 检查与恢复 |
| --- | --- |
| API不可达 | 查看本项目 `.local` 进程记录/启动输出及storage/logs/platform.log，核实5100；不输出秘密配置 |
| 数据库不健康 | 确认既有MySQL服务、专用连接和迁移；失败保留原库，修复后重新Health，不清库 |
| Worker不健康/锁冲突 | 确认旧Worker真实停止并释放锁，不并行启动第二个；再Start |
| RUNNING失联 | 独立心跳默认10秒，超过60秒且查询/Worker检测后转INTERRUPTED。原所有者不能覆盖；检查报告及专用数据残留后新建任务，不自动重跑 |
| 取消中 | 等待当前有界调用结束和资源关闭；失联结果为INTERRUPTED并保留原因，不能强改为CANCELLED |
| 失败无截图 | 查看FAILED/UNAVAILABLE及原因；浏览器尚未建立、关闭或遮罩不安全时可无图，以原异常为准 |
| 定位失败 | 根据count/visible/错误维护同项目主定位；修改仅影响新快照，历史报告不变。无自动备用定位 |

运行日志在数据库RunLog和受限本地轮转日志；普通API只管理任务，不启动浏览器。排查导出只提供脱敏事件/请求号/任务号，不共享Token/Cookie/密钥/可恢复登录态。

## 一致备份

先Stop并确认没有本项目活动进程。Backup持Worker锁，mysqldump单事务，复制storage并逐文件SHA-256；前后核对全部表内容与记录数，最后才写完成manifest。失败目标保留，不自动清除。

```powershell
pwsh -NoProfile -File scripts/Stop.ps1
pwsh -NoProfile -File scripts/Backup.ps1 -Destination D:\GP-WebAutoTest\.local\backups\新的唯一目录
.venv\Scripts\python.exe -m scripts.recovery validate --source D:\GP-WebAutoTest\.local\backups\新的唯一目录
pwsh -NoProfile -File scripts/Start.ps1 -Mode Demo
pwsh -NoProfile -File scripts/Health.ps1
```

目标目录必须不存在且不在storage内。备份包括SQL、storage（不含运行锁/停止标记）、有效私密配置、解密密钥及存在的初始化凭据/验证码原值；目录ACL限当前Windows用户和SYSTEM。MySQL临时option文件受保护，密码不在进程参数，错误原文不输出。备份含可恢复秘密，不提交Git、不公开分享。当前只验证同机保护和恢复；异机安全保管需另行核实。

实际备份：`.local/backups/pre-phase-f`（MVP-2，21表/196文件）；`.local/backups/phase-f-final`（F，22表/335文件，含331个storage文件）。它们保留本轮当时状态，不是持续备份。

## 独立恢复

新增库/权限必须先获得明确授权。本次已批准并完成的目标是 `gp_webautotest_restore_20261102_f`，现有平台专用用户仅增加该库权限，恢复连接存 `.local/recovery-target.json`；该库已非空，以下为实际执行记录，不能再次覆盖执行：

```powershell
pwsh -NoProfile -File scripts/Stop.ps1
.venv\Scripts\python.exe -m scripts.provision_recovery
pwsh -NoProfile -File scripts/Restore.ps1 -Source D:\GP-WebAutoTest\.local\backups\phase-f-final -TargetConfig D:\GP-WebAutoTest\.local\recovery-target.json -Storage D:\GP-WebAutoTest\.local\recovery-f\storage
pwsh -NoProfile -File scripts/Start.ps1 -Mode Demo
pwsh -NoProfile -File scripts/Health.ps1
```

Restore首先校验manifest和全部文件，目标只能是另行授权、`gp_webautotest_restore_`开头的空库；禁止平台库/现有测试库，storage及直接父目录都必须不存在。只导入该库和新目录，不删除原数据或失败现场。

恢复后逐表核对记录数/内容哈希、逐文件哈希，验证备份密钥可解密凭据；再在恢复库的进程内应用校验管理员登录、项目、冻结报告和鉴权PNG，写 `recovery-evidence.json`。应用检查在初始精确比对后才添加恢复库会话/审计；不启动Worker、不自动重放任务。证据中status=PASS及application_checks均通过才说明该次演练完成。本次22表/331文件/4凭据及应用检查通过，恢复现场与授权均保留。

以后再次演练需要新空库及独立新目录的具体授权，不能清空本次恢复库或原测试库。生产原地替换、跨机器恢复、恢复库清理和撤权不在本次执行范围，须先说明影响并获批。恢复库默认保持离线；不要将原启动配置随意指向恢复库运行历史任务。

## 版本回退和资料交付

升级可用 `.venv\Scripts\python.exe -m flask --app run db upgrade`。F迁移降级删除模板及日志来源/操作者字段，E降级删除诊断JSON，均可能损失已有数据。本轮没有执行破坏性降级；如需回退，先停止、完整备份并验证，在明确批准具体数据损失后按迁移链操作，不清库。代码回退也必须与schema匹配。

源码、锁文件、迁移、契约、报告、追踪及论文对应说明在Git；真实截图/安全证据在docs/evidence；数据库、SQL、密钥和登录态仅在受保护本机目录。负责人验收建议先核对证据摘要，再现场演示配置→执行→报告→取消/管理→备份校验，最后签署验收意见。
