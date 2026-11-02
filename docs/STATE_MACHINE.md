# 任务和结果状态机

当前A–F实现支持TEST_RUN、LOCATOR_CHECK，共用独立串行Worker；管理员可取消，两类结果与生命周期分开。

| 原状态 | 目标 | 触发与事务 |
| --- | --- | --- |
| CREATED、QUEUED | CANCELLED | 管理员带原因取消，锁任务行；无浏览器动作；已有未开始结果SKIPPED/TASK_CANCELLED |
| CREATED | QUEUED | API 锁任务行，当前配置全部校验，快照/TaskCase/初始结果同事务；失败回滚 |
| QUEUED | RUNNING | 单实例 Worker，按 submitted_at/id 行锁领取，设置随机 worker_id 和 DB UTC 首次心跳后提交 |
| QUEUED | FAILED | 安全撤销、凭据不可用等明确不能开始，未开始结果跳过 |
| RUNNING | COMPLETED | 所有用例已收尾且无先提交的取消请求，可包含业务 FAIL，不等同于通过 |
| RUNNING | CANCELLED | API先保存请求/原因，Worker停止后续动作、保存可用现场并关闭资源，锁行确认所有权后收尾 |
| RUNNING | FAILED | 启动失败、总预算耗尽或明确任务级错误；当前 FAIL、未开始 SKIPPED |
| RUNNING | INTERRUPTED | 浏览器丢失、Worker/数据库状态不可靠；当前 INTERRUPTED、未开始 SKIPPED |

终态均不可回退。CREATED 的重复 submit 只有第一次冻结；其余返回已有任务，重跑必须新建。Idempotency-Key 按创建者/操作/键唯一，同体返回原任务，异体409。任务并非 UI 业务副作用“恰好一次”保证；中断不自动重跑。

心跳线程使用独立 Session，10 秒周期；查询任务或 Worker 启动/领取时以 DB UTC 检测超过60秒。恢复用 SELECT FOR UPDATE 再确认状态和过期心跳，设置 INTERRUPTED 及检测时间，补齐结果与无法截图原因。新心跳和恢复竞争由同一任务行锁排序；旧所有者的任何执行写入必须满足 RUNNING + worker_id，失效后停止。

CaseResult/StepResult：PENDING → RUNNING → PASS/FAIL/INTERRUPTED；未执行为 SKIPPED，禁用步骤为 SKIPPED/STEP_DISABLED。普通业务失败跳过当前用例后续步骤，继续下个独立 Context；基础设施故障终结任务。前置/动作/后置共享步骤预算，任务预算取更早截止时间；证据最多独立5秒默认预算，绝不覆盖原始错误。
## MVP-2 诊断与报告

LOCATOR_CHECK 复用普通 CREATED → QUEUED → RUNNING → 终态路径，一次事务直接创建并排队，无第二 Worker 或浏览器 API 入口。TaskCase 记录准备结果；无准备用例时仅生成 OPEN 冻结页面路径的流程，case_id 为空。

准备失败：任务可 COMPLETED，准备用例 FAIL，probe executed=false / PREPARATION_FAILED，总结论 FAIL。无准备却重定向其他页面：probe executed=false / PREPARATION_REQUIRED，不能根据登录页匹配误报成功。最终观察不匹配、多匹配或不可见：任务可 COMPLETED，probe success=false，总结论 FAIL；唯一可见才 PASS。基础设施失败、所有权丢失和失联恢复沿用普通 FAILED/INTERRUPTED 收尾，未完成 probe 也明确记录为未观察。

GET results 单独返回生命周期、用例结论、最终定位结论和 final。final 要求生命周期终态且用例结果全部收尾。前端报告不把 COMPLETED、准备通过或截图采集成功解释成业务通过。统计与时间字段的权威定义见 OpenAPI ResultSummary。

## F 取消、竞争与进度

POST /tasks/{id}/cancel仅管理员，非空reason。CREATED/QUEUED直接CANCELLED，冻结快照不改；CREATED无结果时不伪造执行。RUNNING保存cancel_requested_at/cancel_reason，返回progress.cancel_pending=true。相同待处理原因幂等；终态409。所有权、领取、取消与完成以同一任务行锁排序。

Worker在下一动作/轮询/有界调用返回后检查请求，阻止后续操作，当前可用页面采集真实URL/截图状态，关闭Context/Browser后终结；已落库PASS/FAIL保留，未完成case/step为SKIPPED/TASK_CANCELLED。没有页面记录UNAVAILABLE原因。结束竞争中取消先提交则不得写COMPLETED；完成先提交则取消409。心跳失联仍INTERRUPTED并保留取消请求，旧owner拒绝写入，不误报成功取消。

步骤及启动各最大120秒，截图独立最大10秒，另有关闭/数据库时间；不能承诺瞬时停止或回滚已提交业务。任务列表、详情和报告progress包含当前case/step、完成/总数和cancel_pending；CREATED总用例来自计划IDs，已提交来自冻结结果，SKIPPED为已收尾。界面3秒轮询，卸载后清理计时器。
