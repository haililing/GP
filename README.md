# GP-WebAutoTest · 自动化测试平台 + 被测系统 A

毕业设计工程：一个**自动化测试平台**，以及它要测的**一套真实业务系统**，同一台 Windows 本机跑。
B 系统已于 2026-12-06 整体退役，现在只有 A + 测试平台两个仓库角色。

```text
D:\GP-WebAutoTest   测试平台：项目/页面/元素/用例 → 单 Worker 用 Chromium 执行 → 报告与证据
D:\RuoYi-Vue        被测系统后端：Spring Boot + MyBatis + MySQL + Redis（ruoyi-asset）
D:\RuoYi-Vue3       被测系统前端：Vue3 + Element Plus（src/views/asset、maintenance）
```

被测产品：A = 高校实验室设备资产与维修管理平台。

## 技术栈

| 层 | 平台 | 被测系统 |
|---|---|---|
| 前端 | Vue 3 + TS + Vite + Element Plus | Vue 3 + Element Plus（RuoYi-Vue3） |
| 后端 | Flask + SQLAlchemy + Alembic | Spring Boot + MyBatis（RuoYi 3.9.2） |
| 数据库 | MySQL 8 `gp_webautotest` / `_test` | MySQL 8 `ry_asset_*` |
| 执行 | Playwright Python + Chromium，单 Worker 串行 | — |

## 现状（2026-12-10）

- **A**：P0–P13 业务改造完成，2026-12-10 真人式验收通过。D1–D17 全部修复并复测；
  逐行覆盖见 [docs/sut-a-redesign/acceptance-coverage.md](docs/sut-a-redesign/acceptance-coverage.md)。
- **验收回归**：常规 pytest **185 passed**，环境绑定 pytest **3 passed**，两个独立进程先常规后绑定串行；三环境均 FREE。
- **平台**：3 个主舞台（用例 / 执行 / 环境与凭据）+ 资源抽屉 + 板块进度条 + 提交前预检；
  20 个关键字、元素扫描与拾取、状态枚举探测、按谓词清理、六维质量、缺陷闭环、Word 报告、三级权限、
  环境池自愈、证据保留。质量看板 / 缺陷 / 视觉基线默认隐藏（`?advanced=1` 出现）。
- **环境池**：`env_a` / `env_b` / `env_variant` 三台，全部是 A 的库
  （`ry_asset_env_a` / `ry_asset_env_b` / `ry_asset_variant`）。

详细口径、验证命令与坑表见 [HANDOVER.md](HANDOVER.md)。

## 启动与验证

根目录四个 `.bat`（双击即可）：

| 双击 | 起什么 | 打开 |
|---|---|---|
| `0-启动全部.bat` | A 后端 18092 → A 前端 18090 → 平台（API + Worker + 看护） | http://127.0.0.1:18090 |
| `1-启动测试平台.bat` | 平台三件套 | http://127.0.0.1:5100 |
| `2-启动被测平台A.bat` | A 后端 → A 前端 | http://127.0.0.1:18090 |
| `9-停止全部.bat` | 平台 + 三套 A + 三个前端（保留 MySQL / Redis） | — |

四个 `.bat` 都是幂等的：已在监听就跳过，重复双击不会起第二套。

```powershell
pwsh -NoProfile -File scripts\dev\start_stack.ps1   # 补起 env_b / env_variant（3 后端 + 3 前端 + 平台）
pwsh -NoProfile -File scripts\dev\check_stack.ps1   # 逐端口 + 中文编码体检
pwsh -NoProfile -File scripts\dev\stop_stack.ps1    # 只停应用，保留 MySQL/Redis
pwsh -NoProfile -File scripts\dev\port_status.ps1   # 只看端口是监听还是已停

pwsh -NoProfile -File scripts\Verify.ps1            # 平台交付门禁
.venv\Scripts\python.exe scripts\dev\audit_capabilities.py   # 14 项能力盘点（需平台 + SUT-A）

# A 验收（两拨必须分进程、先常规后绑定；详见 HANDOVER §1）
.venv\Scripts\python.exe -m pytest scripts/verify/sut_a_redesign -q --ignore=scripts/verify/sut_a_redesign/test_p12_env_binding.py
.venv\Scripts\python.exe -m pytest scripts/verify/sut_a_redesign/test_p12_env_binding.py
```

平台入口：`http://127.0.0.1:5100`；SUT-A `http://127.0.0.1:18090`（env_a）。端口表见 [docs/start-guide.md](docs/start-guide.md)。

写链路探针会改数据：A 跑完 `bootstrap_env.py --all snapshot_v1` 重建并恢复。

## 目录

```text
platform_app/        平台后端：api / models / security / capabilities / validation / task_service /
                     worker(engine,runtime,adapters,evidence,inspectors) / supervisor / retention / versioning
frontend/            平台前端：workspace / results / history / step editor / users / monitor / logs
migrations/          平台数据库迁移（Alembic）
scripts/             启停(dev) / 环境快照(env) / 种子(seed) / 验收(verify) / 体检探针(audit) / A 运维(a)
tests/               后端与 Worker 测试（真实 MySQL + Chromium）
docs/                设计文档与契约（索引见 docs/README.md）
storage/             截图、日志、Worker/看护锁
.local/              凭据、配置、快照数据源（Git 忽略，别挪 snapshots/）
```

## 凭据与限制

- 平台密钥 `.local/credentials.json`、`.local/config.json`；被测账号 `.local/ruoyi-domain-runtime/credentials.json`。
  **不进 Git，也不打印**。
- 平台库、平台测试库、被测库三者分离，互不写入。
- 单机、单 Worker 串行、Chromium；不做多浏览器 / 并发 / 分布式；只绑 127.0.0.1。

## 文档

| 文件 | 作用 |
|---|---|
| [HANDOVER.md](HANDOVER.md) | **唯一入口**：现状、怎么验、会白干一天的坑 |
| [DECISIONS.md](DECISIONS.md) | 仍然生效的技术决策（会推翻既有做法的那种） |
| [CHANGELOG.md](CHANGELOG.md) | 2026-12-09 起的变更；更早条目见 `git log` 与 `.local/archive/` |
| [docs/README.md](docs/README.md) | 设计文档索引 |
