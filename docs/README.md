# 文档索引

仓库只留**还在约束实现**的文档。已完成的方案与历史讨论移出仓库（`.local/archive/`），完整历史用 `git log -- docs/`。

| 文件 | 内容 | 什么时候看 |
|---|---|---|
| [../HANDOVER.md](../HANDOVER.md) | **唯一入口**：现状、验证命令、坑表 | 每次开场先读 |
| [sut-a-redesign/README.md](sut-a-redesign/README.md) | **A 业务改造索引**：业务规格、实施计划、逐行验收证据 | 查 A 的业务规则或验收结论 |
| [sut-a-redesign/business-spec.md](sut-a-redesign/business-spec.md) | A 的业务与权限规格（购置至退出、审批、范围、职责分离） | 改动 A 的业务规则前 |
| [sut-a-redesign/implementation-plan.md](sut-a-redesign/implementation-plan.md) | A 的实施计划与 §13 唯一阶段进度表 | 查某个阶段做了什么 |
| [sut-a-redesign/acceptance-coverage.md](sut-a-redesign/acceptance-coverage.md) | **A 的验收覆盖表**：56 个功能行、D1–D17 缺陷、证据路径、范围限制 | 验收或复测前 |
| [../DECISIONS.md](../DECISIONS.md) | 仍然生效的技术决策（会推翻既有做法的那种） | 动手改设计前 |
| [../CHANGELOG.md](../CHANGELOG.md) | 2026-12-09 起的变更；更早条目在 `.local/archive/` 与 `git log` | 想知道这一轮改了什么 |
| [platform-rework/design-v1.md](platform-rework/design-v1.md) | 平台五层改造总体设计：L0 项目治理 / L1 业务链路 / L2 需求矩阵 / L3 编排 / L4 执行 / L5 报告 | 决定产品形态怎么做之前 |
| [platform-rework/design-v3-ui-ia.md](platform-rework/design-v3-ui-ia.md) | **前端信息架构（现行）**：3 主舞台 + 资源抽屉 + 高级隐藏；板块进度条；提交前预检 | 改导航或演示前 |
| [test-strategy/README.md](test-strategy/README.md) | 这类系统的通用测试方案：七条本质特征、风险地图、十三个域、六类横切 | 讨论"要测什么"之前 |
| [test-strategy/a-blueprint.md](test-strategy/a-blueprint.md) | A 的测试蓝图：范围分档、四类 oracle、越权三组、并发四组、需求编号 | 写 A 的用例之前 |
| [start-guide.md](start-guide.md) | 端口表、手动启动、常见故障 | 起不来的时候 |
| [testing-conventions.md](testing-conventions.md) | 用例与夹具编写规范：元素定义、断言分层、数据独立性、清理顺序、失败判断顺序 | 写用例前必读 |
| [ephemeral-env-design.md](ephemeral-env-design.md) | 一次性测试环境 + 状态快照：构建、环境池与租约、原地恢复、Redis/上传目录切换 | 改环境池或快照机制时 |
| [platform-v2-portability-design.md](platform-v2-portability-design.md) | 平台 v2 可移植化：Profile / 逻辑键 / 定位器链 / 能力声明与 SKIP / 度量 | 想让平台接第三套 SUT 时 |
| [ui-quality-platform-design.md](ui-quality-platform-design.md) | 平台 v3：执行结论与质量结论分离、六维 UI 质量、finding 统一模型 | 决定下一阶段做什么之前 |
| [permissions-design.md](permissions-design.md) | **项目协作与权限分级（已实现）**：member 表、`project_access` 判定、能力矩阵、验收清单 | 动权限之前，这是唯一依据 |
| [api/](api/) | 平台 HTTP 契约：`openapi.yaml`、`keyword-schemas.json`（由 `scripts/export_contract.py` 生成） | 改平台接口前 |

当前事实以源码、SQL 迁移、运行中的页面和数据库为准——文档只写"现在"，不写"曾经"。
