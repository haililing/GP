# 数据字段字典与 ER

由 SQLAlchemy 元数据生成，与 Alembic 迁移 head f20261102_p1 一致。MySQL InnoDB/utf8mb4；DATETIME(6) 保存 UTC 微秒时间；外键不级联删除历史。JSON 字段结构由 API 和关键字 Schema 约束。

```mermaid
erDiagram
  role ||--o{ user : role
  user ||--o{ auth_session : user_id
  user ||--o{ project : owner_id
  project ||--o{ environment_config : project_id
  project ||--o{ page : project_id
  page ||--o{ page_state : page_id
  project ||--o{ page_state : project_id
  page ||--o{ element : page_id
  project ||--o{ element : project_id
  project ||--o{ test_case : project_id
  element ||--o{ test_case_step : element_id
  keyword ||--o{ test_case_step : keyword_code
  page_state ||--o{ test_case_step : expected_state_id
  page_state ||--o{ test_case_step : precondition_state_id
  test_case ||--o{ test_case_step : case_id
  project ||--o{ step_template : project_id
  project ||--o{ secret_config : project_id
  project ||--o{ task : project_id
  user ||--o{ task : created_by
  task ||--o{ task_case : task_id
  test_case ||--o{ task_case : case_id
  task ||--o{ case_result : task_id
  task_case ||--o{ case_result : task_case_id
  artifact ||--o{ step_result : artifact_id
  case_result ||--o{ step_result : case_result_id
  task ||--o{ step_result : task_id
  project ||--o{ artifact : project_id
  step_result ||--o{ artifact : step_result_id
  task ||--o{ artifact : task_id
  case_result ||--o{ run_log : case_result_id
  step_result ||--o{ run_log : step_result_id
  task ||--o{ run_log : task_id
  user ||--o{ run_log : actor_id
```

## role

| 字段 | 类型 | 可空 | 主键/外键/唯一 | 默认 |
| --- | --- | --- | --- | --- |
| code | VARCHAR(20) | 否 | PK | — |
| name | VARCHAR(60) | 否 | — | — |

索引：

复合唯一：

## user

| 字段 | 类型 | 可空 | 主键/外键/唯一 | 默认 |
| --- | --- | --- | --- | --- |
| username | VARCHAR(80) | 否 | UNIQUE | — |
| password_hash | VARCHAR(255) | 否 | — | — |
| role | VARCHAR(20) | 否 | FK role.code | — |
| enabled | BOOL | 否 | — | True |
| id | INTEGER | 否 | PK | — |
| created_at | DATETIME(6) | 否 | — | 应用 UTC/JSON 默认 |

索引：ix_user_created_at(created_at)

复合唯一：username

## auth_session

| 字段 | 类型 | 可空 | 主键/外键/唯一 | 默认 |
| --- | --- | --- | --- | --- |
| id | VARCHAR(36) | 否 | PK | — |
| user_id | INTEGER | 否 | FK user.id | — |
| refresh_jti_hash | VARCHAR(64) | 否 | — | — |
| revoked | BOOL | 否 | — | False |
| created_at | DATETIME(6) | 否 | — | 应用 UTC/JSON 默认 |
| expires_at | DATETIME(6) | 否 | — | — |

索引：ix_auth_session_user_id(user_id)

复合唯一：

## project

| 字段 | 类型 | 可空 | 主键/外键/唯一 | 默认 |
| --- | --- | --- | --- | --- |
| owner_id | INTEGER | 否 | FK user.id | — |
| name | VARCHAR(120) | 否 | — | — |
| description | TEXT | 否 | — |  |
| enabled | BOOL | 否 | — | True |
| id | INTEGER | 否 | PK | — |
| created_at | DATETIME(6) | 否 | — | 应用 UTC/JSON 默认 |

索引：ix_project_created_at(created_at); ix_project_owner_id(owner_id)

复合唯一：

## environment_config

| 字段 | 类型 | 可空 | 主键/外键/唯一 | 默认 |
| --- | --- | --- | --- | --- |
| project_id | INTEGER | 否 | UNIQUE, FK project.id | — |
| base_url | VARCHAR(2048) | 否 | — | — |
| allowed_origins | JSON | 否 | — | — |
| description | TEXT | 否 | — |  |
| id | INTEGER | 否 | PK | — |
| created_at | DATETIME(6) | 否 | — | 应用 UTC/JSON 默认 |

索引：ix_environment_config_created_at(created_at)

复合唯一：project_id

## platform_execution_config

| 字段 | 类型 | 可空 | 主键/外键/唯一 | 默认 |
| --- | --- | --- | --- | --- |
| id | INTEGER | 否 | PK | — |
| config | JSON | 否 | — | — |

索引：

复合唯一：

## page

| 字段 | 类型 | 可空 | 主键/外键/唯一 | 默认 |
| --- | --- | --- | --- | --- |
| project_id | INTEGER | 否 | FK project.id | — |
| name | VARCHAR(120) | 否 | — | — |
| purpose | TEXT | 否 | — |  |
| path | VARCHAR(2048) | 否 | — | / |
| enabled | BOOL | 否 | — | True |
| id | INTEGER | 否 | PK | — |
| created_at | DATETIME(6) | 否 | — | 应用 UTC/JSON 默认 |

索引：ix_page_created_at(created_at); ix_page_project_id(project_id)

复合唯一：

## page_state

| 字段 | 类型 | 可空 | 主键/外键/唯一 | 默认 |
| --- | --- | --- | --- | --- |
| project_id | INTEGER | 否 | FK project.id | — |
| page_id | INTEGER | 否 | FK page.id | — |
| code | VARCHAR(80) | 否 | — | — |
| name | VARCHAR(120) | 否 | — | — |
| purpose | TEXT | 否 | — |  |
| rule | JSON | 否 | — | — |
| enabled | BOOL | 否 | — | True |
| id | INTEGER | 否 | PK | — |
| created_at | DATETIME(6) | 否 | — | 应用 UTC/JSON 默认 |

索引：ix_page_state_created_at(created_at); ix_page_state_project_id(project_id)

复合唯一：project_id, code

## element

| 字段 | 类型 | 可空 | 主键/外键/唯一 | 默认 |
| --- | --- | --- | --- | --- |
| project_id | INTEGER | 否 | FK project.id | — |
| page_id | INTEGER | 否 | FK page.id | — |
| name | VARCHAR(120) | 否 | — | — |
| purpose | TEXT | 否 | — |  |
| control_type | VARCHAR(30) | 否 | — | — |
| locator_type | VARCHAR(10) | 否 | — | — |
| locator_value | VARCHAR(2000) | 否 | — | — |
| allowed_actions | JSON | 否 | — | — |
| input_constraints | JSON | 否 | — | 应用 UTC/JSON 默认 |
| sensitive | BOOL | 否 | — | False |
| required | BOOL | 否 | — | False |
| enabled | BOOL | 否 | — | True |
| id | INTEGER | 否 | PK | — |
| created_at | DATETIME(6) | 否 | — | 应用 UTC/JSON 默认 |

索引：ix_element_created_at(created_at); ix_element_project_id(project_id)

复合唯一：

## keyword

| 字段 | 类型 | 可空 | 主键/外键/唯一 | 默认 |
| --- | --- | --- | --- | --- |
| code | VARCHAR(10) | 否 | PK | — |
| description | TEXT | 否 | — | — |
| version | INTEGER | 否 | — | 1 |
| enabled | BOOL | 否 | — | True |

索引：

复合唯一：

## test_case

| 字段 | 类型 | 可空 | 主键/外键/唯一 | 默认 |
| --- | --- | --- | --- | --- |
| project_id | INTEGER | 否 | FK project.id | — |
| name | VARCHAR(120) | 否 | — | — |
| description | TEXT | 否 | — |  |
| enabled | BOOL | 否 | — | True |
| id | INTEGER | 否 | PK | — |
| created_at | DATETIME(6) | 否 | — | 应用 UTC/JSON 默认 |

索引：ix_test_case_created_at(created_at); ix_test_case_project_id(project_id)

复合唯一：

## test_case_step

| 字段 | 类型 | 可空 | 主键/外键/唯一 | 默认 |
| --- | --- | --- | --- | --- |
| case_id | INTEGER | 否 | FK test_case.id | — |
| step_no | INTEGER | 否 | — | — |
| keyword_code | VARCHAR(10) | 否 | FK keyword.code | — |
| element_id | INTEGER | 是 | FK element.id | — |
| params | JSON | 否 | — | — |
| precondition_state_id | INTEGER | 是 | FK page_state.id | — |
| expected_state_id | INTEGER | 是 | FK page_state.id | — |
| timeout_ms | INTEGER | 是 | — | — |
| enabled | BOOL | 否 | — | True |
| id | INTEGER | 否 | PK | — |
| created_at | DATETIME(6) | 否 | — | 应用 UTC/JSON 默认 |

索引：ix_test_case_step_case_id(case_id); ix_test_case_step_created_at(created_at)

复合唯一：case_id, step_no

## step_template

| 字段 | 类型 | 可空 | 主键/外键/唯一 | 默认 |
| --- | --- | --- | --- | --- |
| project_id | INTEGER | 否 | FK project.id | — |
| name | VARCHAR(120) | 否 | — | — |
| description | TEXT | 否 | — |  |
| steps | JSON | 否 | — | — |
| enabled | BOOL | 否 | — | True |
| id | INTEGER | 否 | PK | — |
| created_at | DATETIME(6) | 否 | — | 应用 UTC/JSON 默认 |

索引：ix_step_template_created_at(created_at); ix_step_template_project_id(project_id)

复合唯一：

## secret_config

| 字段 | 类型 | 可空 | 主键/外键/唯一 | 默认 |
| --- | --- | --- | --- | --- |
| project_id | INTEGER | 否 | FK project.id | — |
| name | VARCHAR(100) | 否 | — | — |
| ciphertext | TEXT | 否 | — | — |
| key_version | VARCHAR(30) | 否 | — | local-v1 |
| enabled | BOOL | 否 | — | True |
| id | INTEGER | 否 | PK | — |
| created_at | DATETIME(6) | 否 | — | 应用 UTC/JSON 默认 |

索引：ix_secret_config_created_at(created_at); ix_secret_config_project_id(project_id)

复合唯一：project_id, name

## task

| 字段 | 类型 | 可空 | 主键/外键/唯一 | 默认 |
| --- | --- | --- | --- | --- |
| project_id | INTEGER | 否 | FK project.id | — |
| created_by | INTEGER | 否 | FK user.id | — |
| operation | VARCHAR(30) | 否 | — | CREATE_TEST_RUN |
| idempotency_key | VARCHAR(100) | 否 | — | — |
| request_hash | VARCHAR(64) | 否 | — | — |
| kind | VARCHAR(20) | 否 | — | TEST_RUN |
| status | VARCHAR(20) | 否 | — | CREATED |
| case_ids | JSON | 否 | — | — |
| run_id | VARCHAR(12) | 是 | UNIQUE | — |
| snapshot | JSON | 是 | — | — |
| probe_result | JSON | 是 | — | — |
| worker_id | VARCHAR(36) | 是 | — | — |
| last_heartbeat | DATETIME(6) | 是 | — | — |
| submitted_at | DATETIME(6) | 是 | — | — |
| started_at | DATETIME(6) | 是 | — | — |
| finished_at | DATETIME(6) | 是 | — | — |
| interrupted_at | DATETIME(6) | 是 | — | — |
| interrupted_reason | TEXT | 是 | — | — |
| cancel_requested_at | DATETIME(6) | 是 | — | — |
| cancel_reason | TEXT | 是 | — | — |
| error_code | VARCHAR(60) | 是 | — | — |
| message | TEXT | 是 | — | — |
| id | INTEGER | 否 | PK | — |
| created_at | DATETIME(6) | 否 | — | 应用 UTC/JSON 默认 |

索引：ix_task_created_at(created_at); ix_task_project_id(project_id); ix_task_status(status); ix_task_status_created(status, created_at); ix_task_submitted_at(submitted_at); ix_task_worker_id(worker_id)

复合唯一：run_id; created_by, operation, idempotency_key

## task_case

| 字段 | 类型 | 可空 | 主键/外键/唯一 | 默认 |
| --- | --- | --- | --- | --- |
| task_id | INTEGER | 否 | FK task.id | — |
| case_id | INTEGER | 是 | FK test_case.id | — |
| case_no | INTEGER | 否 | — | — |
| case_run_id | VARCHAR(16) | 否 | UNIQUE | — |
| snapshot | JSON | 否 | — | — |
| id | INTEGER | 否 | PK | — |
| created_at | DATETIME(6) | 否 | — | 应用 UTC/JSON 默认 |

索引：ix_task_case_case_id(case_id); ix_task_case_created_at(created_at); ix_task_case_task_id(task_id)

复合唯一：case_run_id; task_id, case_no

## case_result

| 字段 | 类型 | 可空 | 主键/外键/唯一 | 默认 |
| --- | --- | --- | --- | --- |
| task_id | INTEGER | 否 | FK task.id | — |
| task_case_id | INTEGER | 否 | UNIQUE, FK task_case.id | — |
| case_name | VARCHAR(120) | 否 | — | — |
| status | VARCHAR(20) | 否 | — | PENDING |
| started_at | DATETIME(6) | 是 | — | — |
| finished_at | DATETIME(6) | 是 | — | — |
| duration_ms | INTEGER | 是 | — | — |
| error_code | VARCHAR(60) | 是 | — | — |
| message | TEXT | 是 | — | — |
| id | INTEGER | 否 | PK | — |
| created_at | DATETIME(6) | 否 | — | 应用 UTC/JSON 默认 |

索引：ix_case_result_created_at(created_at); ix_case_result_status(status); ix_case_result_task_id(task_id)

复合唯一：task_case_id

## step_result

| 字段 | 类型 | 可空 | 主键/外键/唯一 | 默认 |
| --- | --- | --- | --- | --- |
| task_id | INTEGER | 否 | FK task.id | — |
| case_result_id | INTEGER | 否 | FK case_result.id | — |
| step_no | INTEGER | 否 | — | — |
| keyword_code | VARCHAR(10) | 否 | — | — |
| snapshot | JSON | 否 | — | — |
| status | VARCHAR(20) | 否 | — | PENDING |
| started_at | DATETIME(6) | 是 | — | — |
| finished_at | DATETIME(6) | 是 | — | — |
| duration_ms | INTEGER | 是 | — | — |
| error_code | VARCHAR(60) | 是 | — | — |
| message | TEXT | 是 | — | — |
| current_url | VARCHAR(2048) | 是 | — | — |
| evidence | JSON | 否 | — | 应用 UTC/JSON 默认 |
| screenshot_status | VARCHAR(20) | 否 | — | NOT_REQUIRED |
| screenshot_reason | TEXT | 是 | — | — |
| artifact_id | INTEGER | 是 | FK artifact.id | — |
| id | INTEGER | 否 | PK | — |
| created_at | DATETIME(6) | 否 | — | 应用 UTC/JSON 默认 |

索引：ix_step_result_case_result_id(case_result_id); ix_step_result_created_at(created_at); ix_step_result_status(status); ix_step_result_task_id(task_id)

复合唯一：case_result_id, step_no

## artifact

| 字段 | 类型 | 可空 | 主键/外键/唯一 | 默认 |
| --- | --- | --- | --- | --- |
| project_id | INTEGER | 否 | FK project.id | — |
| task_id | INTEGER | 否 | FK task.id | — |
| step_result_id | INTEGER | 是 | FK step_result.id | — |
| relative_path | VARCHAR(500) | 否 | — | — |
| media_type | VARCHAR(80) | 否 | — | image/png |
| size_bytes | INTEGER | 否 | — | — |
| id | INTEGER | 否 | PK | — |
| created_at | DATETIME(6) | 否 | — | 应用 UTC/JSON 默认 |

索引：ix_artifact_created_at(created_at); ix_artifact_project_id(project_id); ix_artifact_task_id(task_id)

复合唯一：

## run_log

| 字段 | 类型 | 可空 | 主键/外键/唯一 | 默认 |
| --- | --- | --- | --- | --- |
| source | VARCHAR(20) | 否 | — | WORKER |
| actor_id | INTEGER | 是 | FK user.id | — |
| task_id | INTEGER | 是 | FK task.id | — |
| case_result_id | INTEGER | 是 | FK case_result.id | — |
| step_result_id | INTEGER | 是 | FK step_result.id | — |
| request_id | VARCHAR(36) | 是 | — | — |
| level | VARCHAR(10) | 否 | — | — |
| event | VARCHAR(80) | 否 | — | — |
| message | TEXT | 否 | — | — |
| details | JSON | 否 | — | 应用 UTC/JSON 默认 |
| id | INTEGER | 否 | PK | — |
| created_at | DATETIME(6) | 否 | — | 应用 UTC/JSON 默认 |

索引：ix_run_log_actor_id(actor_id); ix_run_log_created_at(created_at); ix_run_log_source(source); ix_run_log_task_id(task_id)

复合唯一：

## worker_status

| 字段 | 类型 | 可空 | 主键/外键/唯一 | 默认 |
| --- | --- | --- | --- | --- |
| id | INTEGER | 否 | PK | — |
| worker_id | VARCHAR(36) | 否 | — | — |
| pid | INTEGER | 否 | — | — |
| last_heartbeat | DATETIME(6) | 否 | — | — |

索引：

复合唯一：

秘密字段：user.password_hash 仅 Argon2id；auth_session.refresh_jti_hash 仅令牌标识哈希；secret_config.ciphertext 为 AES-256-GCM 密文且不出 API。task.snapshot/task_case.snapshot/step_result.snapshot 不保存秘密明文。

软删除：project/page/page_state/element/test_case/step_template 使用 enabled=false；当前引用阻止删除。模板展开为目标用例独立步骤。历史结果通过不可变快照显示，不从当前资产表回建。RunLog按source、actor_id、task_id和request_id追溯，不存请求密码/Token/头/查询串。