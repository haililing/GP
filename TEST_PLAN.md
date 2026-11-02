# MVP-2 验证计划与实际覆盖

范围为 A–E / MVP-2，暂不开展 P1/P2。实际结果、命令和限制见 docs/TEST_REPORT.md；测试夹具、真实 RuoYi 和平台 UI 证据分开记录。

| 组 | 需求 | 必须验证及实际入口 |
| --- | --- | --- |
| 认证 | M01–M03 | 两角色、错误密码、CSRF/refresh 轮换与重放、退出、恢复、后端权限与未登录拦截；test_auth_assets、api.test、实际 UI |
| 资产 | M06/M08/M13–M15/M17–M21/M25–M29 | CRUD、参数分支、归属、启停、引用、排序、原子保存；test_auth_assets/test_boundaries、StepEditor.test |
| 状态 | M17/M27/M34/M50 | 七类规则、all/any、非法空规则、重复定位不得被 any 掩盖、正则边界、前后正反检查；test_engine、真实状态步骤 |
| 队列 | M42–M45 | 真实 MySQL 幂等、并发提交与领取、失败回滚、快照不变、单实例、串行、长步骤独立心跳、恢复竞争与旧所有者拒绝；test_queue/test_boundaries/test_runtime |
| 执行 | M33–M40 | 六关键字正反、预算、变量/安全引用、当前失败后跳过且继续独立用例；test_engine/test_runtime、真实 36 步链 |
| 定位诊断 | M22 | 准备与无准备、权限、跨项目拒绝、并发幂等、目标与页面快照、准备失败不观察、总预算、零/多/不可见/唯一、重定向保护；test_mvp2、真实诊断、LocatorCheck.test |
| 汇总 | M54 | 计划用例分母、终态合计、pending/running、零分母、结论优先级、步骤独立、时间分列、诊断目标不被准备通过误报；test_mvp2、OpenAPI 及 UI |
| 追溯 | M56 | task→case→step→冻结定义/状态实测/日志/截图、历史资产修改不影响报告、链接及重载恢复；ResultsPanel.test、实际 UI |
| 故障 | M39/M40/M45/M52 | 不存在、多匹配、不可操作、WAIT/ASSERT/状态超时；真实启动失败、浏览器关闭、Worker 硬退出和实际数据库 UTC 恢复；test_engine/test_worker_faults |
| 证据 | M49–M53/M56 | 原始错误保留、CAPTURED/FAILED/UNAVAILABLE/NOT_REQUIRED、文件访问权限/路径安全、当前 URL 脱敏、截图遮罩；真实授权截图与目视核对、文件测试 |
| 真实业务 | E 六类 | 同一独立登录/数据准备/精确清理链覆盖登录、查询、新增、修改、删除与表单必填校验；相同配置独立执行至少三次，记录每次变量/耗时/结果/证据/清理 |
| 发布前检查 | E | Verify.ps1：契约、Ruff、pytest/coverage、ESLint、Vitest、TypeScript/Vite、npm audit；本机 Postman 健康 5 断言；Dev 与 Demo UI |

测试库必须为独立 gp_webautotest_test，迁移建表，不清空数据库。硬退出测试只终止测试启动的独立 Worker 及其浏览器子进程；失联阈值仅在验证配置缩短为 1 秒，生产默认仍为 60 秒且按数据库时钟判断。不得用人工修改真实任务或跳过失败测试来证明恢复。

真实数据授权仅限本机专用公告，通过 UI 操作本次创建的精确标识。失败优先保存证据，再通过独立登录/精确查询清理；不可确认唯一目标则停止删除并记录原因。P1 的人工取消/完成竞争和完整备份恢复留阶段 F，不以本轮测试代替。
