# 平台数据库表说明

库：`gp_webautotest`（平台自身）。**不是**被测系统的库（那是 `ry_asset_env_a`）。
共 45 张表。行数是 2026-12-06 的实际值，会随使用变化。

一句话结构：

```text
谁能用（身份权限） → 测哪个系统、怎么连（项目/配置/环境/快照）
   → 拿什么测（关键字/页面/元素/用例/步骤）
      → 怎么跑（任务/租约/结果/证据/日志）
         → 跑出什么结论（质量发现/缺陷/性能/视觉）
```

---

## 1. 身份与权限（6 张）

| 表 | 行 | 作用 |
|---|---|---|
| `user` | 2 | 平台账号：`username / password_hash / role / enabled` |
| `role` | 2 | 只有两档：`admin`（管理员）、`tester`（测试人员），`code` 是主键 |
| `auth_session` | 236 | 登录会话，存 refresh token 的**哈希**（`refresh_jti_hash`）与吊销标记 |
| `project_member` | 0 | 项目成员：`project_id / user_id / role`（owner/editor/viewer）。**目前空** |
| `role_binding` | 8 | 被测系统的角色 → 凭据引用名。如 `asset_mgr` → `secret:asset_mgr_password` |
| `secret_config` | 17 | 加密保存的凭据：`name / ciphertext / key_version`。明文永不落库 |

要点：平台级 `user.role` 与项目级 `project_member.role` 是**两层**。
`access_level()` 里 admin 直接短路成 owner，所以项目级三档目前只对 tester 生效。

## 2. 项目、配置与环境（9 张）

| 表 | 行 | 作用 |
|---|---|---|
| `project` | 2 | 被测项目：`name / sut_key(A|B) / env_code / owner_id / archived_at` |
| `project_profile` | 1 | 项目级配置，**几乎全是 JSON 列**（见下） |
| `environment` | 4 | 环境池：`code / db_name / backend_url / frontend_url / snapshot_code / status` |
| `environment_config` | 1 | 前端地址与允许来源 `allowed_origins`（安全边界） |
| `environment_lease` | 46 | 任务租用环境的记录：`task_id / purpose / started_at / released_at / fingerprint` |
| `snapshot` | 5 | 场景快照登记：`code / dump_path / checksum / row_counts / auto_increment` |
| `platform_execution_config` | 1 | 平台级执行参数（单行）：`step_timeout_ms / task_timeout_ms / headless / screenshot_policy` |
| `term` | 9 | 项目术语表：`term_key → term_value`，给用例参数做可读替换 |
| `authz_endpoint` | 0 | 接口越权探测的目标清单。**目前空** |

`project_profile` 的 JSON 列（这是全库最"重"的一行）：

```text
variant_code / org_depth         被测系统的形态与组织层级
login_strategy                   登录方式
locator_strategy                 定位优先级
capabilities                     项目具备哪些能力（决定用例跳过与否）
variables                        变量表（TASK_ID / RUN_ID 等内置变量也在这）
quality_gate                     质量门禁阈值
inspector_cfg                    界面检查配置
datasource                       只读库连接（ASSERT_DB 用）
invariants                       项目级不变量（6 条）
cleanup                          清理白名单与规则
```

**为什么塞 JSON 而不拆表**：这些配置几乎总是一起读写，且结构随项目演进频繁变化。
拆成 11 张表，改一个字段就要一次迁移，收益不抵成本。代价是**只能整份取整份回写**，
所以 PATCH 时必须先读后合并，否则会把没传的字段清空。

## 3. 测试资产（14 张）

| 表 | 行 | 作用 |
|---|---|---|
| `keyword` | 20 | 关键字字典：`code` 主键、`description`、`version`、`enabled` |
| `page` | 34 | 页面：`project_id / page_key / path`（page_key 是用例引用的稳定标识） |
| `page_state` | 0 | 页面状态（前置/后置条件）。**未启用** |
| `element` | 450 | 元素：`page_id / element_key / control_type / locator_type / locator_value / allowed_actions / sensitive` |
| `element_locator` | 204 | 同一元素的**备用定位**：`element_id / priority / kind / value` |
| `test_case` | 37 | 用例本体：`mutates / snapshot_code / dataset_id / requires` |
| `test_case_step` | 612 | 步骤：`case_id / step_no / section / session / keyword_code / element_id / params(JSON) / timeout_ms` |
| `case_version` | 79 | 每次改步骤留一份 `payload`（整条用例的 JSON）+ `reason` |
| `case_dependency` | 0 | 用例依赖（A 过才跑 B）。**未用** |
| `step_template` | 0 | 步骤模板（"准备模板"抽屉背后的表）。**未用** |
| `dataset` / `dataset_row` | 0 / 0 | 参数化数据集。**未用** |
| `suite` / `suite_case` | 0 / 0 | 用例集打包。**未用** |
| `fixture` | 0 | 夹具（setup/cleanup 脚本）。**未用** |

三条关键关系：

```text
page ──< element ──< element_locator        一个页面多个元素，一个元素多个备用定位
test_case ──< test_case_step ──> element    步骤只存 element_id，不抄定位值
test_case ──< case_version                  改一次留一份历史
```

步骤存 `element_id` 而不是定位字符串，是为了**改一次定位，所有引用它的用例一起生效**。

## 4. 执行与结果（7 张）

| 表 | 行 | 作用 |
|---|---|---|
| `task` | 47 | 任务：`status / case_ids / snapshot(JSON) / repeat_count / matrix / quality_status / cleanup` |
| `task_case` | 166 | 任务 ↔ 用例展开：`case_no / dataset_row_no / repeat_no / browser / viewport / snapshot(JSON)` |
| `case_result` | 166 | 每条用例的结论：`status / error_code / failure_category / duration_ms` |
| `step_result` | 2682 | 每一步：`step_no / keyword_code / status / error_code / current_url / evidence(JSON) / artifact_id` |
| `artifact` | 2617 | 证据文件索引：`relative_path / media_type / size_bytes`（文件在 `storage/` 下） |
| `run_log` | 12137 | 运行日志与审计：`level / event / message / details(JSON) / source / actor_id` |
| `worker_status` | 1 | 单 Worker 心跳：`worker_id / pid / last_heartbeat` |

状态词表（分三套，别混）：

```text
task.status            CREATED / QUEUED / RUNNING / COMPLETED / FAILED / CANCELLED / INTERRUPTED
case_result.status     PASS / FAIL / SKIPPED / INTERRUPTED
task.quality_status    PASS / FAIL        ← 与功能结论分开
```

`task.snapshot` 与 `task_case.snapshot` 各存一份冻结副本：**任务提交那一刻**的用例定义。
之后改动用例，已提交的任务照旧跑老定义——这是结果可复现的前提。

## 5. 质量、性能与视觉（5 张）

| 表 | 行 | 作用 |
|---|---|---|
| `finding` | 569 | 质量发现：`dimension(A11Y/LAYOUT/PERF/VISUAL/CONSOLE) / rule_id / severity / fingerprint / status / defect_id` |
| `defect` | 1 | 缺陷单：`code / fingerprint / status / assignee_id / verified_task_id`，生命周期带四个时间戳 |
| `perf_sample` | 64 | 性能采样：`ttfb / dom / fcp / lcp / cls / tbt / long_tasks` |
| `visual_baseline` | 11 | 视觉基线：`baseline_key / artifact_id / checksum`，带审批人 |
| `visual_diff` | 11 | 一次比对的差异：`pixel_diff / diff_ratio / regions(JSON) / passed` |

`finding` 与 `defect` 是**两级**：发现是自动产生的（去重靠 `fingerprint`，状态 NEW/EXISTING/FIXED），
缺陷是人工立的（要指派人、走确认/修复/验证/关闭）。所以 `finding.defect_id` 可以为空。

## 6. 自动化与治理（4 张）

| 表 | 行 | 作用 |
|---|---|---|
| `regression_schedule` | 0 | 定时回归计划：`case_ids / interval_seconds / next_run_at`。**未启用** |
| `regression_run` | 0 | 每次触发的记录与槽位。**未启用** |
| `authz_endpoint` | 0 | 越权探测目标。**未启用** |
| `alembic_version` | 1 | 迁移版本号（`018` 之类），结构变更的锚点 |

---

## 7. 一张图看清一次执行落了哪些表

```text
task 提交
 ├─ task.snapshot         冻结用例定义
 ├─ environment_lease     租一个环境并恢复快照
 └─ 逐个 case:
      ├─ task_case         展开（数据集行 / 重复轮次 / 浏览器 / 视口）
      ├─ case_result       结论
      ├─ step_result       每步状态与证据
      │    └─ artifact     截图 / 页面快照文件索引
      ├─ finding           界面质量发现（可去重累积）
      ├─ perf_sample       性能采样
      └─ visual_diff       与视觉基线的差异
 run_log 全程记录（含谁在什么时候做了什么）
```

## 8. 空表与未启用（如实记录）

12 张表目前 0 行，分三类：

| 类别 | 表 | 说明 |
|---|---|---|
| 功能做了一半 | `project_member` | 项目级三档权限已实现，但没人被加进项目；tester 登录后看不到项目 |
| 有代码没入口 | `regression_schedule` / `regression_run` / `authz_endpoint` | 定时回归与越权矩阵的调度/目标清单还没启用（界面在高级视图里） |
| 预留但未做 | `dataset` / `dataset_row` / `suite` / `suite_case` / `step_template` / `fixture` / `case_dependency` / `page_state` | 参数化、用例集、模板、夹具、依赖、页面状态——模型留了，逻辑没写 |

## 9. 三条设计取舍

1. **定位值与步骤分离**（`element` ↔ `test_case_step.element_id`）
   改一次定位，所有用例一起生效，这是能维护下去的关键。

2. **冻结副本冗余存**（`task.snapshot` / `task_case.snapshot`）
   用空间换"结果可复现"：用例改了，历史任务的结论仍然对得上当时的定义。

3. **发现与缺陷分表**
   自动产生的质量发现量大、要去重、会反复出现（`occurrences`、`first_seen_at`）；
   缺陷是需要人负责的工单，有指派与验收流程。混一张表会让两边都别扭。
