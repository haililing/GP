# 环境盘点

盘点日期：2026-11-02。以下均来自本地读取或实际请求，不是基线目标的复述。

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
