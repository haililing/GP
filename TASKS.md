# 实施任务与追踪

## 阶段 F（2026-11-02，已完成工程实现与代理自测）

负责人明确授权全部P1与最终交付，覆盖此前暂不开展F的历史边界。起点b7516a5，起始Git干净，分支codex/phase-f；没有覆盖旧提交或删除原证据。负责人最终验收和论文提交未代办。

| 任务 | 需求/阶段 | 依赖 | 修改、实际验证命令与结果 | 未完成项/下一步 |
| --- | --- | --- | --- | --- |
| F01 | 盘点与详细设计/F | E | 完整读README/AGENTS/两基线/交付记录；实际Health三组件正常，起始Verify69后端/5前端；PHASE_F_DESIGN及39路径OpenAPI | 已完成；新部署须重新核实 |
| F02 | M04/M07/M10/M12/M55/F | F01 | 用户/完整帮助/全局监控/安全审计/组合筛选；pytest test_p1及全量通过；实际用户界面/权限；补齐诊断最终失败异常筛选 | 已完成；管理验证仅新建平台账号 |
| F03 | M11/M46/F | F01 | 取消/进度，MySQL领取与完成竞争、失联保留请求、真实Chromium清理；scripts.verify_p1的12项通过，任务44/45取消、46后续成功；UI55/56通过 | 已完成；取消不撤销业务副作用 |
| F04 | M30/M32/M41/F | F01 | 独立复制/模板展开、目标变量、500步回滚、跨项目拒绝；LocatorAdapter/EvidenceStorage真实隔离测试；副本18三次真实业务回归 | 已完成；无动态模板调用/P2适配 |
| F05 | 最终部署/备份恢复/F | F02–F04、单独恢复授权 | Stop/Backup/validate/Restore/Start/Health实际通过；pre-F21表/196文件，最终22表/335文件；授权恢复库22表/331storage文件/4凭据与登录报告PNG读取一致；恢复Worker未启动 | 已完成；恢复现场保留，不清理、不覆盖原库 |
| F06 | 最终验证与资料/F | F02–F05 | Verify.ps1：83后端/9前端、39路径、静态/类型/构建/审计/秘密扫描通过；真实47–49各36PASS且清理；新UI Dev/Demo各13、旧报告Demo8通过；两基线/所有记录/操作/论文映射同步；Git阶段提交 | 工程交付完成；负责人最终验收与论文提交待负责人办理 |

完整时间、覆盖率、限制和证据索引见docs/TEST_REPORT.md、docs/evidence/p1-summary.json。全项目行覆盖约69.42%，不宣称80%；P2/OUT未纳入。记录中的MVP-2安排属于当轮历史，不再约束本轮已追加授权。

## MVP-2 历史记录

本轮从既有 MVP-1 连续完成 E / MVP-2。起始未提交实现已完整保存到 ce37b33；原始基线提交为 6ece386。详细设计与本轮自主实施由负责人直接授权，无重复阶段审批。P1/P2 暂不开展。

| 任务 | 需求 / 阶段 | 依赖 | 修改与实际验证命令、结果 | 未完成项 / 下一步 |
| --- | --- | --- | --- | --- |
| A01 | 环境复核 / A | 原仓库与既有配置 | git status/log、读取 README/AGENTS/两基线/现有记录；核对实际监听端口、被测源码、MySQL 与账号引用；记录 ENVIRONMENT | 已完成；新机器仍需重新盘点 |
| A02 | 设计与契约 / A→E | A01、用户自主授权 | DESIGN、ER/字段字典、状态机、OpenAPI；`python -m scripts.export_contract` 解析 30 条路径通过；两基线同步 v2.2 | 已完成；最终 F 设计按原矩阵推进 |
| B01 | M01–M03 / B 回归 | MVP-1 | 认证、CSRF/轮换/退出、两角色与项目/文件权限；`pytest tests/test_auth_assets.py tests/test_queue.py` 及全量 Verify 通过；报告深链接登录后恢复 | 已完成 |
| C01 | M06/M08/M13–M15/M17–M21/M25–M29 / C 回归 | B01 | 资产 Schema、引用、步骤生成排序与原子保存；`pytest tests/test_auth_assets.py tests/test_boundaries.py tests/test_snapshot_validation.py` 与前端测试通过 | 已完成；复制/模板属 P1 |
| D01 | M33–M40/M42–M45 / D 回归 | C01 | 队列、六执行器、前后状态、变量、不可变快照、MySQL 幂等/行锁/独立心跳；`pytest tests/test_engine.py tests/test_queue.py tests/test_runtime.py tests/test_boundaries.py` 及全量检查通过 | 已完成；人工取消仍属 P1 |
| D02 | M49–M53 / D 回归 | D01 | 结果、日志、URL、截图/缺失原因与权限；真实 #9 原证据保留；本次真实截图经授权接口取回并目视核对遮罩 | 已完成 |
| E01 | M22 / E | D01、已授权设计 | 请求响应先更新；新增 e20261102_probe 迁移、事务诊断快照、准备流程、同队列 Worker、只读观察、准备/异步跳转失败保护；`pytest tests/test_mvp2.py` 18 项通过，真实 #38–#42 及界面提交通过 | 已完成；不扩展备用定位或自动修复 |
| E02 | M54 / E | D02 | 用例/步骤分列统计、最终/进行中、结论优先级、零分母、比率、排队/墙钟/实际步骤耗时及分布图；`pytest tests/test_mvp2.py`、OpenAPI 响应校验和 ResultsPanel 测试通过 | 已完成 |
| E03 | M56 / E | E01/E02 | 报告冻结用例与步骤、断言/状态、日志关联、认证图片、task/case/step 深链接与重载恢复；`worker --verify-ui-mvp2` 实际界面检查通过 | 已完成；独立报告导出属 P2 |
| E04 | 规定故障 / E | E01/E03 | `pytest tests/test_worker_faults.py` 4 项通过：真实浏览器启动失败、实际关闭、独立 Worker 硬退出/数据库时钟恢复、截图失败保留原始断言错误；预算、定位、继续独立用例、旧所有者与心跳竞争由测试集回归 | 已完成；人工取消竞争留 F |
| E05 | 六类业务与三次重复 / E | 专用公告数据明确授权、E04 | `scripts.verify_mvp2 --runs 3`：#23/#24/#25 各 36 步 PASS、108 张截图、每次 77 条日志、独立运行标识、精确删除与再查询通过；早期 #12/#15 定位失败及修复保留 | 已完成；无遗留专用记录 |
| E06 | 交付一致性 / E | E01–E05 | Verify.ps1：69 后端/Worker、5 前端测试通过、构建/审计通过；Postman 本机健康 5 条断言、Dev/Demo UI 各 8 项和启动停止复核；同步 README/DECISIONS/CHANGELOG/TEST_PLAN/TEST_REPORT/TRACEABILITY 与两基线 | 已完成；负责人验收尚未代办 |
| F/G | P1/P2 | 用户后续安排 | 本轮未实现用户管理、全局监控/取消、系统日志、复制/模板、完整备份恢复、可选扩展 | 暂不开展，不能宣称毕业设计最终完成 |

完整命令、计数、边界和保留证据见 docs/TEST_REPORT.md；这里记录实施事实，不覆盖基线需求。关键失败曾暂停依赖集成，修复并通过相关复验后才继续。
