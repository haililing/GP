# 基于 Python 的 Web 应用自动化测试平台

当前交付为 **MVP-2（阶段 A–E）**。Vue 3 + TypeScript、Flask、MySQL 与独立 Playwright Python Worker 已在本机运行和自测。P1（阶段 F）与 P2 暂未开展；本交付不代表整个毕业设计完成，也不代替负责人验收。

范围和执行语义分别以两份 v2.2 基线为准：

- [项目范围与验收基线](docs/baseline/01_项目范围与验收基线.md)
- [技术架构与执行契约](docs/baseline/02_技术架构与执行契约.md)
- [实施规则](AGENTS.md)、[测试报告](docs/TEST_REPORT.md)、[需求追踪](docs/TRACEABILITY.md)

## 已交付

平台两角色登录、刷新与退出，项目归属与后端权限，项目环境、页面、状态、元素、凭据及有序用例编辑；六个关键字、运行变量、不可变快照、MySQL 串行队列、独立心跳与失联恢复；定位诊断、用例/步骤汇总、完整报告导航、执行日志与授权截图。

真实被测对象为本机 RuoYi-Vue / RuoYi-Vue3 3.9.2。任务 #23、#24、#25 各 36 步通过，覆盖登录、查询、新增、修改、删除及必填校验，使用独立运行标识并清理本次记录。原始失败、修复和复验记录也保留，见 [真实验收证据](docs/evidence/ruoyi-mvp2.json)。

## 本机安装与启动

已验证环境：Windows 11、Python 3.12.15、Node 24.22.1 LTS、MySQL 8.0.46、Playwright 1.64.1 / Chromium 156.0.8078.4。版本与目录见 [环境记录](docs/ENVIRONMENT.md)。依赖由 `requirements.lock` 和 `frontend/package-lock.json` 锁定。

在项目根目录的 PowerShell 中执行：

```powershell
pwsh -NoProfile -File scripts/Check-Environment.ps1
pwsh -NoProfile -File scripts/Install.ps1
pwsh -NoProfile -File scripts/Start.ps1 -Mode Demo
pwsh -NoProfile -File scripts/Health.ps1
```

演示访问 `http://127.0.0.1:5100`，平台初始化账号在本机 `.local/credentials.json`，无公开默认密码。开发模式使用 `Start.ps1 -Mode Dev`，前端访问 `http://127.0.0.1:5180`，通过 Vite 代理调用 API。两个模式均只监听本机。重复启动会拒绝；切换模式前先停止。

现有 `.local/config.json` 会保留。首次无配置时，安装脚本中的 bootstrap 是针对这台已授权电脑的初始化流程：读取已核实的 `D:/RuoYi-Vue/.../application-druid.yml`，仅创建独立平台/验证库及平台专用数据库用户。移到其他机器前必须先核实目标配置与建库授权，不能沿用此路径猜测环境。数据库已存在但缺配置时会停止，禁止删除库来重试。

敏感配置可由 `GP_CONFIG` 指定私密配置文件，或用 `GP_DATABASE_URL`、`GP_JWT_SECRET`、`GP_ENCRYPTION_KEY`、`GP_STORAGE_ROOT` 注入；测试需要配置中的独立 `test_database_url`。被测凭据在项目内以安全引用录入，API 不返回解密值。`.local`、storage、登录态及秘密均不进入 Git。

## 使用流程

1. 登录后选择或创建项目，在“环境与凭据”保存本机地址、明确来源白名单和安全凭据引用。
2. 配置页面、元素、状态；在用例中排序步骤，选择关键字参数与前后状态并保存。
3. 在“执行任务”依次选择用例并提交；独立 Worker 串行执行，每用例新建浏览器上下文。
4. 打开报告，区分生命周期和测试结论。查看分类、比率、耗时与分布图，选择用例和步骤追溯冻结配置、状态实测、关联日志与截图。地址中的 task/case/step 可用于返回同一报告；未登录时登录后恢复。
5. 在元素列表选择“定位诊断”。需要登录或打开弹窗时选择准备用例；提交前核对其业务动作授权。诊断与普通任务共用 Worker；只观察最终目标，不操作目标。准备失败不继续观察，无准备跳转到其他页面时提示 PREPARATION_REQUIRED。

诊断的“准备流程通过率”不等于目标定位成功；唯一可见也不保证控件可点击。COMPLETED 仅表示处理完成。

## 自动检查与真实复验

```powershell
pwsh -NoProfile -File scripts/Verify.ps1
.venv\Scripts\python.exe -m scripts.seed_mvp2
.venv\Scripts\python.exe -m scripts.verify_mvp2 --runs 3
.venv\Scripts\python.exe -m platform_app.worker --verify-ui-mvp2
```

Verify 包括权威 OpenAPI 校验、Ruff、实际 MySQL/Chromium 测试、前端 lint/test/build 与依赖审计。真实脚本需要 RuoYi 已运行、专用账号/验证码授权有效及独立 Worker 健康。`seed_mvp2` 通过平台 HTTP 配置资产，已有 manifest 时保留；真实浏览器行为均经 Worker。`--runs 0` 只复验定位诊断。

当前用户已明确授权：只通过通知公告页面新增、查询、修改和删除本次创建的 `AI_AUTO_TEST_` 加独立运行标识记录，不操作已有公告、账号、权限或被测数据库。此授权不能推广到其他部署或数据。验证脚本保存证据后精确清理；失败只按本次完整标识查询和清理，不扩大删除条件，清理失败会保留明确记录并使验收失败。证据存储缺失时报告明确错误，不生成假截图。

## 停止、故障恢复与迁移

```powershell
pwsh -NoProfile -File scripts/Stop.ps1
```

停止脚本核实本项目记录的进程，先通知 Worker 收尾并关闭浏览器，再停 API/Vite；不会宽泛终止其他 Python/Node 或被测系统进程。Worker 正在有界调用时可能提示稍后再停，保留进程记录。停止不撤销已发生的业务动作。

异常退出后先确认旧 Worker 已停止并释放锁，再重新运行 Start。数据库心跳超过 60 秒且被任务查询或新 Worker 检测到后，任务转 INTERRUPTED 并收尾未结束结果，旧所有者无法继续写入，不自动重跑。检查原始报告及本次残留数据，再创建新任务。健康检查分别验证 API、MySQL 和 Worker，不能只看 HTTP 200。

启动时自动执行 Alembic 迁移；当前 head 为 `e20261102_probe`，新增可空 `task.probe_result`，保留历史资产和结果。手动升级：

```powershell
.venv\Scripts\python.exe -m flask --app run db upgrade
```

回退到 `376aead8d174` 会删除新增诊断结论列，因此需先停止服务并备份平台库和 storage，再由负责人批准执行回退；回退脚本已保留，本轮未执行会丢失现有结论的回退。不能清空数据库解决迁移失败。完整数据库/storage 备份恢复脚本及独立恢复演练属于阶段 F，本轮尚未交付。

本机验证码原值与恢复方法仍保留于 `.local/ruoyi-captcha-original.json`：在既有批准范围内执行 `.venv\Scripts\python.exe -m scripts.configure_ruoyi --restore`。不重置账号，不改变权限，不重装被测系统。

## 后续边界

P1 的用户管理、管理员全局监控/取消/系统日志、复制、准备模板、完整关键字帮助、历史筛选、适配隔离完善及最终部署/备份恢复交付未开展。P2 和 OUT 不纳入。前端完整打包仍有单包体积提示；当前本机使用已验证，后续可按阶段 F 优化。实际验证范围和限制以 [测试报告](docs/TEST_REPORT.md) 为准。
