# 任务和结果状态机

MVP-1 仅 TEST_RUN 入口，保留 LOCATOR_CHECK/CANCELLED 数据语义，无诊断或人工取消 API。

| 原状态 | 目标 | 触发与事务 |
| --- | --- | --- |
| CREATED | QUEUED | API 锁任务行，当前配置全部校验，快照/TaskCase/初始结果同事务；失败回滚 |
| QUEUED | RUNNING | 单实例 Worker，按 submitted_at/id 行锁领取，设置随机 worker_id 和 DB UTC 首次心跳后提交 |
| QUEUED | FAILED | 安全撤销、凭据不可用等明确不能开始，未开始结果跳过 |
| RUNNING | COMPLETED | 所有用例已收尾，可包含业务 FAIL，不等同于通过 |
| RUNNING | FAILED | 启动失败、总预算耗尽或明确任务级错误；当前 FAIL、未开始 SKIPPED |
| RUNNING | INTERRUPTED | 浏览器丢失、Worker/数据库状态不可靠；当前 INTERRUPTED、未开始 SKIPPED |

终态均不可回退。CREATED 的重复 submit 只有第一次冻结；其余返回已有任务，重跑必须新建。Idempotency-Key 按创建者/操作/键唯一，同体返回原任务，异体409。任务并非 UI 业务副作用“恰好一次”保证；中断不自动重跑。

心跳线程使用独立 Session，10 秒周期；查询任务或 Worker 启动/领取时以 DB UTC 检测超过60秒。恢复用 SELECT FOR UPDATE 再确认状态和过期心跳，设置 INTERRUPTED 及检测时间，补齐结果与无法截图原因。新心跳和恢复竞争由同一任务行锁排序；旧所有者的任何执行写入必须满足 RUNNING + worker_id，失效后停止。

CaseResult/StepResult：PENDING → RUNNING → PASS/FAIL/INTERRUPTED；未执行为 SKIPPED，禁用步骤为 SKIPPED/STEP_DISABLED。普通业务失败跳过当前用例后续步骤，继续下个独立 Context；基础设施故障终结任务。前置/动作/后置共享步骤预算，任务预算取更早截止时间；证据最多独立5秒默认预算，绝不覆盖原始错误。
