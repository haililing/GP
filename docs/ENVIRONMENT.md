# 环境盘点

盘点及复核日期：2026-11-02。以下均来自本地读取或实际请求，不是基线目标的复述。下表中的“初始/本轮”描述前次 MVP-1 盘点；本次 MVP-2 更新见末节。

| 项目 | 核实结果 |
| --- | --- |
| 工作目录 | D:\\GP-WebAutoTest；初始仅 README、AGENTS 与两份 baseline，无代码、无 Git |
| 原始版本 | 已初始化 Git 并保存原始四份文件，提交 6ece386 |
| Python | 现有默认 3.15；选用本机已安装 CPython 3.12.15，新建项目 .venv |
| Node / npm | 系统 Node v26.12.1 非 LTS，未用于最终构建；项目脚本使用现有 Node v24.22.1 LTS Krypton / npm 11.20.0，安装、检查、测试和构建通过 |
| MySQL | Community Server 8.0.46，MySQL80 服务运行；被测库 ry-vue 与平台库隔离 |
| Redis | 现有 RuoYi 使用；平台不新增或依赖 Redis |
| 被测后端 | D:\\RuoYi-Vue，master，13db1fcef36bee9ce45d2d636a1d4e8f5ed5bbc3；POM 3.9.2 |
| 被测前端 | D:\\RuoYi-Vue3，master，838965c5a18d2c61b73ec30c6e288057aaa08b63；package.json 3.9.2，Vue3 / Element Plus |
| 原仓库修改 | 后端 application-druid.yml 已有本地修改，保留；前端初始干净 |
| 地址 | 实际 GET http://127.0.0.1/ 返回 200、标题“若依管理系统”；8080/captchaImage 返回 200 |
| 验证码 | 初始 captchaEnabled=true；获负责人明确批准后仅在本机专用部署关闭，接口已验证 false |
| 账号授权 | 负责人本轮确认使用两个上述目录中的默认测试账号；仅从实际源码核实，不猜密码，不在文档保存明文 |
| 菜单 | Worker 真实登录后核实 /system/notice；Element Plus 类型选项“通知”“公告”；实际选择“通知”后查询通过 |
| 数据权限 | 本轮优先登录和只读查询，不修改未知业务数据；真实业务数据写入未授权 |

平台实际只绑定 127.0.0.1:5100（演示/API）和 127.0.0.1:5180（开发前端），启动时验证占用；不更改被测服务监听边界。真实密码、数据库连接、加密密钥和初始化账号保存在被 Git 忽略的 .local，ACL 限当前 Windows 用户和 SYSTEM。

负责人已批准关闭本机验证码。scripts/configure_ruoyi.py 精确修改 sys.account.captchaEnabled 一项，保留原 config_id 与原值至 .local/ruoyi-captcha-original.json，失效现有 Redis 的这一项缓存；实际 captchaImage 已验证关闭。不修改用户、密码、角色或其他配置。恢复：`.venv\Scripts\python.exe -m scripts.configure_ruoyi --restore`。Redis Python 客户端仅用于现有 RuoYi 配置维护，平台 API/Worker 均不依赖 Redis。

实际 Worker 浏览器盘点通过：默认账号可登录，等待 .app-wrapper 后导航到 /system/notice；页面存在公告标题查询输入，类型下拉以 aria-controls 关联唯一面板，选项为“通知”和“公告”。盘点和真实任务均只读，未写业务记录。独立 Worker 最新任务 #9 已完成登录与公告查询及状态正反检查，见 TEST_REPORT.md 和 evidence/ruoyi-mvp1.json。

平台独立库为 gp_webautotest，验证库为 gp_webautotest_test；新建平台专用数据库用户，仅授权这两库。共 20 张平台业务表（另有 Alembic 版本表），迁移 head 376aead8d174；未使用 SQLite 推断 MySQL 行锁行为。

Playwright Python 1.64.1；实际 Chromium 156.0.8078.4（revision 1248）。Windows 11 Pro 10.0.26300。项目 Node 来自 `C:\Users\Akiha\.cache\codex-runtimes\codex-primary-runtime\dependencies\node\bin\node.exe`；Toolchain.ps1 优先使用此现有 LTS，未覆盖系统 Node。

实际执行：Check-Environment.ps1、Install.ps1（已有环境下再次安装）、Start.ps1 -Mode Dev / Demo、Stop.ps1、Health.ps1 均通过。启动等待 API、MySQL 和 Worker 心跳就绪；开发模式额外等待 Vite。平台停止脚本只管理本项目进程；原有 RuoYi/MySQL/Redis 保持原有管理方式。

## MVP-2 本次复核

当前仓库延续原始提交 6ece386，既有未提交实现完整保存至 ce37b33，再在 codex/mvp2 分支实施；没有覆盖旧修改或删除原证据。起始 47 项测试在实际 MySQL/Chromium 上全部通过。原 README 与交付记录滞后、TEST_REPORT/TRACEABILITY 缺失，已按本次实际结果补齐。

负责人明确批准仅通过通知公告页面操作本次 AI_AUTO_TEST_ 前缀及独立运行标识的专用记录。未修改已有公告、被测账号、权限或数据库。验证码配置继续沿用已批准状态，不再次更改。

从本地 notice/index.vue、AppMain.vue 和真实截图核实内容容器为 section.app-main，公告新增弹窗使用 .el-dialog，类型为 Element Plus，内容为 Quill 可编辑区域；必填提示为“公告标题不能为空”。两处初始定位配置错误在真实任务 #12/#15 暴露，均在业务写入前停止，原结果保留；修正共享元素后用例和状态引用同时生效，历史快照保持原值。

本次平台库与验证库迁移 head 为 e20261102_probe，新增 task.probe_result；仍为独立 gp_webautotest / gp_webautotest_test，无新增基础设施或依赖升级。真实任务 #23/#24/#25 各 36 步通过、108 张步骤截图均由授权接口验证，单次任务墙钟均约 12 秒，独立运行标识且清理成功。API/Worker 均只使用既有本机端口；健康检查、诊断与报告界面实测见 TEST_REPORT.md。

## F 最终复核（2026-11-02）

从b7516a5干净工作区、codex/phase-f开始。前述A–E账号/数据授权按当轮历史理解；本轮沿用只操作本次专用公告的明确页面授权，未重置被测账号、调整其权限或写被测数据库。P1管理界面仅维护本次新建平台验证用户，最终停用。

Check-Environment再次核实项目Python3.12.15、Node24.22.1 LTS/npm11.20.0、MySQL/mysql/mysqldump8.0.46、Playwright1.64.1及已安装Chromium；未升级锁文件依赖。Start/Stop按有效STORAGE_ROOT管理Worker标记与进程，Dev/Demo及最终重启健康；仅本机5100/5180。

平台/原测试库head均f20261102_p1，21业务表加Alembic，保留此前数据。实际P1只读取消44/45及后续46成功，业务副本18的47–49各36PASS并精确清理，50–54诊断符合预期；真实页面与控件沿用已核实配置。

用户单独明确批准本机空恢复库gp_webautotest_restore_20261102_f和仅该库给现有gp_webauto@localhost的权限；没有增加其他授权。先停平台备份22表/335文件（331storage），导入独立.local/recovery-f/storage后逐表/文件一致、4凭据及应用登录/报告/PNG读取通过。恢复现场保留且未启动Worker；原平台和原测试库未覆盖，原平台再次Demo启动后API/DB/Worker全健康。未验证跨机器恢复、局域网/公网、共享MySQL停服或长期负载。
