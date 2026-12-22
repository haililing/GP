# 一次性测试环境 + 状态快照：夹具与隔离设计

> 状态：**已实施**（P5.1/P5.2，2026-11-29；落地细节见 §17）。本文保留设计原理与取舍。
> 定位：替代「逐对象造数 + 逐对象清理」的夹具模型，把隔离从**对象级**提升到**环境级**
> 关联：`docs/platform-v2-portability-design.md`（平台 v2）、`docs/fixture-options-brief.md`（三条路线的讨论）
> 适用范围：本机单实例部署的 RuoYi 类被测系统（当前：`ry_asset_verify_20261122`，6.7 MB / 约 1.1 万行）

---

## 1. 问题与目标

### 1.1 现在的问题

写链路用例需要"自己的对象"（一台在用设备、一张待审批借用单），当前由外部脚本 `scripts/seed/fixtures_batch2.py` 准备与清理。这条路上有四个无界风险：

| 风险 | 说明 |
|---|---|
| 残留 | Worker 崩在 setup 与 cleanup 之间，对象留在库里 |
| 不可逆 | 报废是终态、盘点差异只能由流程产生，"删干净"做不到 |
| 绕过服务层 | 直接写库造出来的数据缺单号、状态流转、日志 |
| 与可移植冲突 | SQL 夹具绑死表结构，换变体即失效 |

### 1.2 目标

1. **结构上保证零残留**：不依赖"删得干净"，而是"下一个用例拿到的世界是全新的"；
2. **状态可复现**：同一用例重复执行，起始状态逐字节一致（含自增 id）；
3. **粒度可选**：默认按任务恢复，可标记到按用例恢复；
4. **可度量**：恢复耗时、快照一致性、环境可用率进报告；
5. **不绑表结构**：快照由"迁移 + 种子"构建，换变体只换构建参数。

### 1.3 非目标

- 不追求多机并行（单 Worker 串行，环境池上限 2–3）；
- 不做跨库分布式事务；
- 不承诺 PB 级数据量（种子规模设上限，超过 200 MB 改用文件系统快照）。

---

## 2. 核心思路

```
               ┌──────────── 快照（构建产物，可重建）────────────┐
               │  migrations 024–033 + 种子 → snapshot_v7        │
               └──────────────────────┬─────────────────────────┘
                                      │ restore（不重建库，只换数据）
                                      ▼
   用例/task ──租约──▶ 环境 A（库 env_a / Redis db1 / 后端 18082 / 上传目录 uploads_a）
                                      │ 用完归还
                                      ▼
                              恢复为快照状态（下一位租客直接可用）
```

三条关键取舍：

1. **恢复的是数据，不是数据库实例**。库名不变、只做 `TRUNCATE + INSERT`，正在运行的后端连接池不会失效，避免每次重启 Spring Boot。
2. **快照是构建产物**，不是手工文件。由迁移与种子一键生成，带版本号与校验和；种子改了就重建，不允许手改。
3. **场景即快照**。需要"待审批借用单"这类状态时，不再现场造，而是选择一份包含它的快照（`scenario_loan_pending`）。

---

## 3. 总体架构

### 3.1 组件

| 组件 | 职责 | 形态 |
|---|---|---|
| 快照构建器 | `migrations + seed → snapshot_vN`，产出 dump + 元数据 + 校验和 | `scripts/env/build_snapshot.py` |
| 环境注册表 | 记录每个环境的库名、Redis db、端口、上传目录、健康状态 | 平台库 `environment` 表 |
| 环境管理器 | 租约、恢复、切换、健康检查、故障隔离 | `platform_app/env_service.py` |
| 恢复执行器 | 禁用外键 → 清表 → 灌数据 → 恢复自增 → 清 Redis → 清上传目录 | `scripts/env/restore.py` |
| 租约记录 | 每次租用的时间线、耗时、结果 | 平台库 `environment_lease` 表 |
| 用例侧接入 | 用例声明 `mutates`，任务提交时决定恢复点 | `task_service` + `runtime` |

### 3.2 环境定义

一个环境 = 五元组：

```
environment = (db_name, redis_db_index, backend_port, frontend_port, upload_dir)
```

当前规划两个环境（双缓冲）：

| 环境 | 库 | Redis db | 后端 | 前端 | 上传目录 |
|---|---|---|---|---|---|
| env_a | `ry_asset_env_a` | 1 | 18092 | 18090 | `D:\RuoYi-Vue\uploads_a` |
| env_b | `ry_asset_env_b` | 2 | 18094 | 18093 | `D:\RuoYi-Vue\uploads_b` |

> 端口沿用历史上用过的 18090/18092，避免与现有服务冲突。Redis 用同一个实例（6379）的不同 db index，切换时 `FLUSHDB`。

### 3.3 生命周期时序

```
submit(task)
   │
   ├─ 选恢复点：任务级（默认）/ 用例级（含 mutates 用例时）
   │
   ├─ acquire(): 从池里取 FREE 环境 → 置 RESTORING
   │     ├─ restore(snapshot_vN)     ← 1–3 秒
   │     ├─ FLUSHDB(redis_index)
   │     ├─ 清空 upload_dir
   │     └─ healthcheck(base_url)    ← /login 可达 + 一条业务查询
   │  置 READY → LEASED
   │
   ├─ 执行用例（浏览器指向该环境的前端/后端）
   │     └─ 若用例标记 mutates 且策略为 case：执行前再 restore 一次
   │
   ├─ release(): 置 RELEASING → 恢复快照 → 置 FREE
   │
   └─ 写 environment_lease（耗时、快照版本、结果、残留检查）
```

失败语义：

| 失败点 | 任务状态 | 用例状态 | 错误码 |
|---|---|---|---|
| 无空闲环境（超时） | INTERRUPTED | SKIPPED | `ENV_UNAVAILABLE` |
| 快照版本不匹配 | FAILED（提交前拒绝） | — | `SNAPSHOT_MISMATCH` |
| 恢复失败 | INTERRUPTED | SKIPPED | `ENV_RESTORE_FAILED` |
| 健康检查失败 | INTERRUPTED | SKIPPED | `ENV_UNHEALTHY` |
| 用例自身失败 | COMPLETED | FAIL | 原有语义不变 |

---

## 4. 快照

### 4.1 构建

```
输入：迁移目录 D:\RuoYi-Vue\sql\domain（024–033）+ 种子生成器
步骤：
  1. 建临时库 snapshot_build
  2. 依次执行迁移与种子（与生产同一条路径，绝不手工补数据）
  3. 校验：设备 800 / 实验室 16 / 借用 304 / 工单 140 / 报废 44 / 盘点 3 轮
  4. mysqldump --no-create-info --complete-insert --skip-extended-insert
  5. 记录自增基线：每张表的 AUTO_INCREMENT
  6. 产出 snapshot_vN.sql + snapshot_vN.json（版本、校验和、行数、自增基线、构建时间）
```

**快照必须可重建**：任何手工修改都会让"可复现"这个前提失效。

### 4.2 版本与匹配

- 快照带 `schema_version`（迁移链末端）与 `seed_version`（种子生成器版本）；
- 环境注册表记录当前快照版本；
- 提交任务时校验 `project.expected_snapshot == env.snapshot`，不一致直接拒绝（`SNAPSHOT_MISMATCH`），不允许"凑合跑"。

### 4.3 场景快照

除 baseline 外，允许少量场景快照，每个都是"baseline + 一段确定性增量"：

| 场景 | 内容 | 覆盖用例 |
|---|---|---|
| `baseline` | 800 设备、全部业务流水 | 只读用例、大部分写链路 |
| `scenario_loan_pending` | baseline + `PH2_LOAN_034` 待审批 + 对应在用设备 | 借用审批 |
| `scenario_scrapped` | baseline（已含 44 台报废） | 报废相关 |
| `scenario_overdue` | baseline + 一张逾期 30 天借用单 | 逾期/催还 |

> 关键判断：**baseline 已经覆盖了绝大多数状态**（5 种设备状态、5 种借用状态、44 台报废、20 条隐患、11 条差异）。场景快照只补"当前种子没有的组合"，控制在 3–4 份。

---

## 5. 恢复流程（核心实现）

### 5.1 为什么不 DROP DATABASE

`DROP/CREATE DATABASE` 会让运行中的 Spring Boot 连接池持有失效句柄，必须重启后端（10–20 秒）。
改为**同名库内换数据**：连接池的 schema 名不变，连接继续可用。

### 5.2 步骤

```sql
SET FOREIGN_KEY_CHECKS = 0;
TRUNCATE TABLE asset_loan;
TRUNCATE TABLE asset_device;
...                -- 按快照元数据列出的业务表与系统表
SET FOREIGN_KEY_CHECKS = 1;
-- 导入 dump（只含 INSERT）
ALTER TABLE asset_device AUTO_INCREMENT = <基线值>;
...
```

顺序约束：

1. 关闭外键检查后再 TRUNCATE（MySQL 8 下父表被引用时仍需关闭）；
2. 导入完成后逐表恢复 `AUTO_INCREMENT`，保证 id 与快照一致；
3. 恢复 `sys_dict_data`、`sys_menu` 等系统表后，必须 `FLUSHDB`，否则 RuoYi 仍在用旧字典缓存；
4. 清空上传目录（或从快照的 `uploads.tar` 解压），避免文件残留。

### 5.3 一致性校验

恢复后计算一次"业务指纹"：对固定的 8 张表做 `COUNT(*)` 与 `SUM(CRC32(...))` 的组合哈希，与快照元数据比对。不一致即 `ENV_RESTORE_FAILED`，不允许带病执行。

### 5.4 耗时预算

| 数据量 | 逻辑恢复预计 | 说明 |
|---|---|---|
| 6.7 MB（当前） | 1–3 秒 | 含 TRUNCATE、导入、自增、FLUSHDB |
| 50 MB | 5–15 秒 | 仍可用于任务级 |
| 200 MB+ | 30 秒以上 | 改用文件系统快照或退回任务级 |


---

## 6. 与用例模型的衔接

### 6.1 用例声明

```yaml
case:
  name: 034·写链路·借用审批通过
  mutates: true              # 会改数据
  requires: [module.loan]    # 原有能力声明
  snapshot: scenario_loan_pending   # 可选：指定场景快照，缺省 baseline
```

### 6.2 恢复策略

| 策略 | 何时使用 | 成本 |
|---|---|---|
| `task`（默认） | 用例只读，或写链路之间有明确依赖 | 每任务 1 次恢复 |
| `case` | 存在 `mutates` 且用例之间无依赖 | 每条写用例 1 次 |
| `none` | 显式要求"沿用上一状态"（慎用，需在用例描述里写明理由） | 0 |

判定规则（提交时计算）：

```
if 全部用例 mutates == false        → task
elif 存在 depends_on 链             → task（顺序由依赖保证）
else                                → case
```

> 2026-12-11：`POST /tasks` 新增可选布尔 `restore_after_task`。传 `true` 时上面三条判定都不参与：
> 策略固定为 `task`（`scenario`/`baseline` 为空），Worker 必须先租到受管环境——池里没有任何可租环境
> 就在执行步骤前以 `ENV_UNAVAILABLE` 结束，不再退回快照自带的地址继续跑；起点是实际租到那台环境的
> `snapshot_code`。用例的 `mutates`/`snapshot_code` 只留在策略里记录，不换起点、不触发用例间恢复；
> 任务结束仍走原来的归还 + 默认恢复。不传或传 `false` 完全按上表旧规则。

### 6.3 与数据集、套件、依赖的关系

- **数据集**：一行 = 一次执行；若策略为 `case`，每行前各恢复一次（3 行 × 2 秒，可接受）；
- **套件**：套件本身不改变恢复策略，只提供顺序；
- **依赖**：依赖链要求"前一条的产物还在"，因此**依赖链内必须用 `task` 策略**，不允许 `case`（否则依赖对象被恢复掉）。

### 6.4 夹具表的处置

`fixture` 表保留但降级为"场景快照的注册表"：

| 旧语义 | 新语义 |
|---|---|
| `fixture.code` + setup/cleanup SQL | `fixture.code` + `snapshot_code` + 一行说明 |
| 用例 `fixture_code` | 用例 `snapshot` |
| 外部脚本准备 PH2 对象 | PH2 对象进 `scenario_loan_pending` 快照 |

`scripts/seed/fixtures_batch2.py` 退役，改为 `scripts/env/build_scenario.py`（在 baseline 上追加确定性增量后另存快照）。

---

## 7. 数据模型（平台库）

```sql
CREATE TABLE environment (
  id            INT PRIMARY KEY AUTO_INCREMENT,
  created_at    DATETIME(6) NOT NULL,
  code          VARCHAR(32) NOT NULL UNIQUE,     -- env_a / env_b
  db_name       VARCHAR(64) NOT NULL,
  redis_db      TINYINT NOT NULL,
  backend_url   VARCHAR(255) NOT NULL,
  frontend_url  VARCHAR(255) NOT NULL,
  upload_dir    VARCHAR(255) NOT NULL,
  snapshot_code VARCHAR(64) NOT NULL,
  status        VARCHAR(16) NOT NULL,            -- FREE/RESTORING/READY/LEASED/BROKEN
  last_ready_at DATETIME(6),
  note          VARCHAR(255) NOT NULL DEFAULT ''
);

CREATE TABLE environment_lease (
  id            INT PRIMARY KEY AUTO_INCREMENT,
  created_at    DATETIME(6) NOT NULL,
  environment_id INT NOT NULL,
  task_id       INT NULL,
  purpose       VARCHAR(32) NOT NULL,            -- TASK / CASE
  snapshot_code VARCHAR(64) NOT NULL,
  started_at    DATETIME(6) NOT NULL,
  ready_at      DATETIME(6),
  released_at   DATETIME(6),
  restore_ms    INT,
  result        VARCHAR(16) NOT NULL,            -- OK / RESTORE_FAILED / HEALTH_FAILED / TIMEOUT
  fingerprint   VARCHAR(64),
  detail        JSON NOT NULL DEFAULT (JSON_OBJECT())
);

CREATE TABLE snapshot (
  id            INT PRIMARY KEY AUTO_INCREMENT,
  created_at    DATETIME(6) NOT NULL,
  code          VARCHAR(64) NOT NULL UNIQUE,
  schema_version VARCHAR(64) NOT NULL,
  seed_version  VARCHAR(64) NOT NULL,
  dump_path     VARCHAR(500) NOT NULL,
  checksum      VARCHAR(64) NOT NULL,
  row_counts    JSON NOT NULL,
  auto_increment JSON NOT NULL,
  enabled       TINYINT NOT NULL DEFAULT 1
);
```

用例扩展：

```sql
ALTER TABLE test_case ADD COLUMN mutates TINYINT NOT NULL DEFAULT 0,
                      ADD COLUMN snapshot_code VARCHAR(64) NULL;
```

---

## 8. 环境管理器接口

```python
class EnvironmentManager:
    def acquire(self, task_id: int, snapshot: str, purpose: str, timeout_s: int = 30) -> Lease
    def restore(self, env: Environment, snapshot: str) -> Restoration   # 返回指纹与耗时
    def healthcheck(self, env: Environment) -> bool
    def release(self, lease: Lease) -> None                            # 恢复为 baseline 后置 FREE
    def sweep(self) -> None                                            # Worker 启动时把 LEASED 孤儿置 FREE
```

约束：

- 单 Worker 串行，但 `acquire` 仍要加数据库行锁（防止未来并行时重复租）；
- `sweep()` 在 Worker 启动时执行：任何 `LEASED` 但任务已终结的租约，直接恢复并释放；
- 环境恢复期间该环境标记 `RESTORING`，健康检查失败连续 2 次置 `BROKEN` 并告警，不再分配。

---

## 9. 失败模式与兜底

| 场景 | 处理 |
|---|---|
| Worker 在用例中途被杀 | 租约仍在 `LEASED`；下次启动 `sweep()` 恢复该环境，残留天然清零 |
| 恢复中途失败 | 环境置 `BROKEN`；任务 `INTERRUPTED(ENV_RESTORE_FAILED)`，用例全部 SKIPPED。**BROKEN 的复活见 §17.9** |
| 快照文件缺失/校验和不符 | 提交前拒绝（`SNAPSHOT_MISMATCH`），不进入执行 |
| Redis 未清导致断言用到旧字典 | 恢复后强制 `FLUSHDB` + 校验关键字典条数 |
| 上传文件残留 | 每环境独立目录，恢复时清空；快照可选带 `uploads.tar` |
| 时间漂移 | 断言只用相对时间；快照每周重建一次，重建即刷新"现在" |
| 数据量增长 | 监控 `restore_ms`，超过 15 秒告警，超过 30 秒禁用 `case` 策略 |
| SUT 进程没起（端口未监听） | 恢复只能救数据库，救不了没起的进程：`repair()` 先探端口，未监听直接 `ENV_NOT_RUNNING`，**不做恢复**——否则会变成"恢复成功→健康失败→BROKEN"每五分钟一次的循环（实测踩过 env_b） |

---

## 10. 安全与权限

1. 环境库只允许专用账号 `gp_env`（权限限定 `ry_asset_env_a/b`），不允许触碰 `ry_asset_verify_20261122`；
2. 恢复脚本内置库名白名单，任何不在 `environment` 表里的库名直接拒绝；
3. 快照文件只读、带校验和，构建后不允许手工编辑；
4. 上传目录按环境隔离，路径必须落在允许根目录下；
5. 所有恢复动作写 `run_log`（`ENV_RESTORED`），含耗时与指纹，便于事后追溯。

---

## 11. 度量

| 指标 | 采集点 | 目标 |
|---|---|---|
| `restore_ms` | `environment_lease` | 中位数 < 3 秒（当前数据量） |
| 环境可用率 | lease result | > 99% |
| 指纹一致率 | restore 后校验 | 100% |
| 残留对象 | 恢复后按 `PH2_%` 抽查 | 恒为 0 |
| 可复现性 | 同一任务跑两遍，比对业务指纹 | 完全一致 |
| 用例耗时增量 | 对比关闭环境隔离时的基线 | < 20% |

---

## 12. 实施阶段与验收

| 期 | 内容 | 验收 |
|---|---|---|
| P5.1 | 快照构建器 + 元数据 + 指纹 | 一键重建 `snapshot_v1`；行数与分布校验通过；重建 < 2 分钟 |
| P5.2 | 恢复执行器（TRUNCATE + 导入 + 自增 + Redis + 上传目录） | 单次恢复 < 3 秒；恢复前后指纹一致；Redis 字典为快照版本 |
| P5.3 | 环境注册表 + 租约 + 健康检查 + sweep | 两个环境可轮流租用；杀掉 Worker 后重启能自动回收 |
| P5.4 | 接入任务执行（先任务级） | 16 条用例全量回归 PASS，且跑完后库里无新增测试对象 |
| P5.5 | 用例级策略（`mutates`） | 写链路用例连跑两遍结果一致；数据集 3 行各恢复一次仍 PASS |
| P5.6 | 场景快照 + 退役外部夹具脚本 | PH2 对象来自 `scenario_loan_pending`；`fixtures_batch2.py` 删除 |

---

## 13. 风险与取舍

| 风险 | 影响 | 对策 |
|---|---|---|
| 数据量增长导致恢复变慢 | 用例级策略不可用 | 设 200 MB 上限；超限改文件系统快照 |
| 快照与迁移漂移 | 断言基于过期数据 | 快照版本与迁移绑定；构建即校验 |
| 非数据库状态未覆盖 | Redis/Quartz/文件残留 | 每环境独立 Redis index、独立上传目录；测试环境关闭定时任务 |
| 恢复期间的连接池异常 | 后端报错 | 不做 DROP DATABASE；恢复前后各做一次健康检查 |
| 过度依赖"恢复" | 忘了快照里没有的状态 | 场景快照登记表 + 提交时校验 `snapshot_code` 存在 |
| 单实例串行被环境恢复拖慢 | 任务排队变长 | 双缓冲：一个跑、一个恢复 |

---

## 14. 与契约工厂的关系（最终取舍）

| 方案 | 定位 | 本项目取舍 |
|---|---|---|
| 契约工厂（Test Data Factory） | 对象级造数，擅参数化组合 | **降级为场景选择器**，仅在需要"同一场景 × N 组参数"时使用 |
| 环境快照 | 环境级隔离，擅确定性与零残留 | **作为主干** |

一句话：**用快照解决"干净"，用契约解决"组合"；当前 16 条用例里需要组合的只有 2–3 条，所以主干是快照。**

---

## 15. 附录 A：环境切换配置样例

```yaml
# 环境 A
backend:
  port: 18082
  datasource:
    url: jdbc:mysql://127.0.0.1:3306/ry_asset_env_a?useUnicode=true&characterEncoding=utf8
    username: gp_env
    password: <secret>
  redis:
    host: 127.0.0.1
    port: 6379
    database: 1
  upload: D:\RuoYi-Vue\uploads_a
```

## 16. 附录 B：恢复脚本骨架

```python
def restore(dsn, snapshot):
    with connect(dsn) as conn:
        cur = conn.cursor()
        cur.execute("SET FOREIGN_KEY_CHECKS=0")
        for table in snapshot.tables:
            cur.execute(f"TRUNCATE TABLE `{table}`")
        cur.execute("SET FOREIGN_KEY_CHECKS=1")
        run_import(conn, snapshot.dump_path)          # mysql client 导入
        for table, value in snapshot.auto_increment.items():
            cur.execute(f"ALTER TABLE `{table}` AUTO_INCREMENT={value}")
        conn.commit()
    redis_client.select(snapshot.redis_db).flushdb()
    clear_directory(snapshot.upload_dir)
    return fingerprint(dsn, snapshot.fingerprint_tables)
```


---

## 17. 实施进展（P5.1 / P5.2 已完成，2026-11-29）

### 17.1 已落地

| 期 | 产物 | 说明 |
|---|---|---|
| P5.1 | `scripts/env/setup_envs.py`、`scripts/env/build_snapshot.py`、`scripts/env/env_common.py` | 建两个环境库与 `gp_env` 账号（仅两库、无全局权限）；快照 = `schema.sql + data.sql + meta.json`（行数 / 自增基线 / 每表校验和 / 全库指纹） |
| P5.2 | `scripts/env/restore.py`、`scripts/env/verify_restore.py` | 单事务 `DELETE` 清表 → 单事务批量导入 → 恢复自增 → `FLUSHDB` → 清上传目录 → 指纹校验 |

环境实际端口（避开基准实例 18080/18082）：

| 环境 | 库 | Redis db | 后端 | 前端 | 上传目录 |
|---|---|---|---|---|---|
| env_a | `ry_asset_env_a` | 1 | 18092 | 18090 | `D:\RuoYi-Vue\uploads_a` |
| env_b | `ry_asset_env_b` | 2 | 18094 | 18093 | `D:\RuoYi-Vue\uploads_b` |

### 17.2 实测数据

| 项 | 结果 |
|---|---|
| 快照规模 | 56 张表 / 800 设备 / 304 借用 / 140 工单 |
| 快照指纹 | `e2d56f8e…`（构建时生成，恢复后逐次比对） |
| 单次恢复总耗时 | **1.60 / 1.66 / 1.75 秒**（清表 187–218 ms / 导入 828–906 ms / 自增 467–515 ms / Redis+目录 0–125 ms / 校验 47–78 ms） |
| 恢复确定性 | 连续两次恢复指纹与快照完全一致 |
| 残留清除 | 脏行 0、被改字段还原、被删借用单恢复（304 → 303 → 304） |
| Redis | 恢复前写入的 `dirty:key` 恢复后不存在 |
| 上传目录 | 恢复前放入的文件恢复后不存在 |

### 17.3 用法

```powershell
python scripts/env/setup_envs.py                 # 建库/建号/建目录（幂等）
python scripts/env/build_snapshot.py --code snapshot_v1 --env env_a
python scripts/env/restore.py --env env_a --snapshot snapshot_v1
python scripts/env/verify_restore.py             # 脏数据 → 恢复 → 残留检查
```

### 17.4 P5.3 已落地（2026-11-29）

| 项 | 实现 |
|---|---|
| 表 | 迁移 `d20261129_p5`：`snapshot`、`environment`、`environment_lease` |
| 服务 | `platform_app/env_service.py`：`register_environment` / `register_snapshot` / `acquire` / `release` / `sweep` / `status` |
| 租约语义 | 行锁 + `skip_locked` 选 FREE 环境；`FREE → RESTORING → LEASED`；恢复失败或健康检查失败置 `BROKEN` 并把结果写进租约 |
| 孤儿回收 | `sweep()` 扫描未释放租约，任务已终结（或无任务）即恢复并置 FREE，结果记 `ORPHAN_RECOVERED` |
| CLI | `scripts/env/env_cli.py register / status / acquire / release / sweep` |

实测（真实恢复，非 mock）：

```
注册：env_a / env_b 均 FREE
acquire → 恢复 1.70 s，env_a=LEASED，lease#1 result=OK
release → 恢复 1.69 s，env_a=FREE，lease#1 released_at 写入
acquire → lease#2；sweep → recovered [2]，lease#2 result=ORPHAN_RECOVERED，env_a=FREE
env_b 初始化后恢复 1.84 s，指纹一致
```

自动化测试：`tests/test_p5_env.py` 4 条（租用/归还、恢复失败→BROKEN、健康检查失败→BROKEN、孤儿回收），全量 `pytest` **97 passed**。

### 17.5 P5.4 已落地（2026-11-29）

**两套常驻实例**（都指向各自环境库与 Redis db）：

| 环境 | 后端 | 前端（Vite dev，proxy 指向对应后端） | 库 | Redis |
|---|---|---|---|---|
| env_a | 18092 | 18090 | `ry_asset_env_a` | db1 |
| env_b | 18094 | 18093 | `ry_asset_env_b` | db2 |

后端通过启动参数覆盖 `server.port`、`spring.datasource.druid.master.*`（`gp_env`）、`spring.redis.database`、`ruoyi.profile`；
前端 `vite.config.js` 的 `baseUrl` 改为读取 `VITE_PROXY_TARGET`，两个 dev server 各指向自己的后端。

**平台接线**

1. 提交任务时把环境池里所有环境的来源并进快照 `environment.allowed_origins`（运行期只换 `base_url`，快照其余部分不变）；
2. Worker 在启动浏览器前 `env_service.acquire(task_id, purpose="TASK")`，把 `base_url` 替换为租到环境的前端地址；
3. 任务收尾（`finally`）`env_service.release(lease_id)`，恢复 baseline 后置 FREE；
4. 尚未注册任何环境时退回快照自带地址，保证单元测试与首次部署可用；
5. 租不到环境 → 任务 `INTERRUPTED(ENV_UNAVAILABLE)`，用例按既有逻辑 SKIP。

**实测**

| 任务 | 内容 | 结果 |
|---|---|---|
| 226 | 3 条只读用例 | 3/3 PASS，浏览器 URL 全部为 `http://127.0.0.1:18090/...`，租约 #3 恢复 1655 ms 后释放 |
| 227 | 13 条非夹具用例（含数据集 3 行） | 15 条结果全 PASS，租约 #4 恢复 1733 ms 后释放 |
| 228 | 2 条只读用例 | 2/2 PASS，租约 #5 恢复 1702 ms 后释放；任务结束后 env_a 指纹与快照一致 |

全量 `pytest` **97 passed**（测试库每轮开始清空环境池与租约，避免上一轮残留把执行导到不存在的实例）。

已知细节：

- 任务的 `COMPLETED` 早于环境释放约 1.7 秒（释放是收尾动作），下一个任务 `acquire` 会等环境变 FREE；
- 单 Worker 串行时 env_b 基本不会被用到，它只在 env_a 不可用时接管；双缓冲要到并行执行才真正发挥。

### 17.6 P5.5 已落地（2026-11-29）

| 项 | 实现 |
|---|---|
| 用例字段 | 迁移 `e20261129_p5b`：`test_case.mutates`、`test_case.snapshot_code`；`CaseInput` 同步 |
| 策略判定 | 提交任务时计算 `restore_policy`：有写用例 → `case`；存在依赖链 → 退回 `task` 并标 `blocked_by_dependencies` |
| 运行期 | 每个 `mutates` 用例执行前调 `env_service.restore_for_case()`，把库恢复到该用例的 `snapshot_code`（缺省 baseline） |
| 观测 | 租约 `detail` 累计 `case_restores`、`last_restore_ms`、`last_snapshot` |

实测：

| 任务 | 组成 | 策略 | 结果 |
|---|---|---|---|
| 230 | 只读 + 写用例(106) + 只读 | `case` | 3/3 PASS；租约 `case_restores=1`，单次用例恢复 1750 ms，释放 1640 ms |
| 231 | 两条只读 | `task` | 全 PASS；租约 `detail={}`，无逐条恢复 |

三条写链路用例（98/99/101）已标记 `mutates=true`。自动化测试：`tests/test_p5_policy.py` 3 条（写用例切 case、依赖链强制 task、只读保持 task），全量 `pytest` **100 passed**。

> 说明：写链路用例目前仍缺 PH2 夹具数据，进入环境池后会按 case 策略恢复再失败——这属于 P5.6 的范围（把 PH2 对象固化进场景快照）。

### 17.7 P5.6 已落地（2026-11-29）

| 项 | 实现 |
|---|---|
| 场景快照 | `scripts/env/build_scenario.py`：基线恢复 → 执行增量脚本 → 导出 `scenario_loan_pending`（含 `PH2_DEV_LOAN`、`PH2_DEV_REPAIR`、`PH2_LOAN_034`） |
| 增量定义 | 原 `scripts/seed/fixtures_batch2.py` 退役为 `scripts/env/scenario_increment.py`，只在构快照时执行一次，运行期不再调用 |
| 用例绑定 | 98/99/101 设 `snapshot_code=scenario_loan_pending`；101 依赖 99（维修单由 99 生成） |
| 策略扩展 | `restore_policy` 增加 `scenario` 与 `scenario_conflict`；任务级恢复时 `acquire(snapshot=scenario)`，整批共用一个场景；多个场景冲突则退回 baseline 并在策略里标记 |
| 注册 | 场景快照登记进 `snapshot` 表（指纹 `5b8269b8…`） |

实测：

| 任务 | 组成 | 策略 | 结果 |
|---|---|---|---|
| 233 | 98 单条 | `case`（场景恢复 1656 ms） | 10/10 PASS |
| 235 | 99 + 101（有依赖） | `task`，scenario=scenario_loan_pending，`blocked_by_dependencies=true` | 2/2 PASS |
| 236 | 全部 16 条用例 | `task` + 场景 | **18 条结果全 PASS**；任务结束后 env_a 指纹回到基线 |

> 过程中出现 1 次 `BROWSER_DISCONNECTED`（任务 232，第 7 步点击时浏览器异常关闭），原样重跑通过——单次现象，记入 P2 的 flaky 观察清单，暂不归因。

### 17.8 至此 P5 全部完成

夹具从"逐对象造数/清理"切换为"环境级隔离 + 场景快照"，运行期不再有清理模板，也没有外部夹具脚本；残留由结构保证（恢复即清零）。下一步回到平台侧：P2 的重复执行/flaky 统计、失败归因报表、证据包导出。

### 17.9 BROKEN 的复活（2026-12-04）

P5 完成时留了一个洞：环境置 BROKEN 之后没有任何路径能把它救回来。`sweep()` 只扫
`released_at IS NULL` 的租约，而所有失败路径都会先把租约关掉；`acquire()` 只挑 `FREE`。
于是"BROKEN + 无租约"的环境在库里看起来完全正常，任务却全部 `ENV_UNAVAILABLE`。

现在有三层：

| 层 | 入口 | 语义 |
|---|---|---|
| 看 | `GET /api/v1/environments`（admin） | 每条带 `open_lease` 与 `stuck`（BROKEN 且无租约 = 没人会再碰它） |
| 修 | `POST /api/v1/environments/{code}/repair`（admin，同步） | RESTORING → restore → 健康检查 → FREE；失败留 `RunLog(ENV_REPAIR_FAILED)`；有租约 409 `ENV_BUSY` |
| 自愈 | Worker 空闲路径 `tick_environment()` | 30 秒最多看一眼，`auto_repair(limit=1)`；同环境 5 分钟冷却（拿 `RunLog` 当冷却账本，不建新表） |

两条关键判断：

1. **先问被测系统在不在**。恢复只动数据库。SUT 没起时恢复照样成功、健康检查必然失败，
   结果是 BROKEN→恢复→BROKEN 每五分钟循环，白跑一次 mysqldump。所以 `sut_reachable()`
   探两个端口，未监听时直接 `ENV_NOT_RUNNING` 且**不执行恢复**；这条不计冷却、不占名额，
   进程一起来下一个 tick 就能修。
2. **冷却只记"真尝试过"的**。`ENV_NOT_RUNNING` 不写 `RunLog`，否则冷却会把"环境后来起来了"
   挡在五分钟之外。

实测（2026-12-04）：`env_a` 手动置 BROKEN → Worker 15 秒内跑完真实 restore，
指纹 `505d1263f4240513…` 与快照一致、回 FREE，`RunLog` 记 `ENV_REPAIRED origin=AUTO`；
`env_b`（18093/18094 未起）点恢复返回 `ENV_NOT_RUNNING` 且没有发生 restore。
用例见 `tests/test_env_health.py`（10 条）。
