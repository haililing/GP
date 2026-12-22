# A 系统业务改造 Implementation Plan

> **状态（2026-12-10）**：P0–P13 已完成并通过真人式验收。本文件保留为实施记录与业务规则来源；
> 阶段状态只看 §13，验收结论只看 [acceptance-coverage.md](acceptance-coverage.md)。
> 正文里的复选框是施工期清单，不再逐项维护。

> 执行方式：用户指定 DeepSeek Harness 新对话实施。逐项执行、逐项验证；不要求安装 Codex 技能，不假定 Harness 有多代理。若执行环境提供 superpowers 技能，可用 executing-plans 协助执行；本文件的普通文本步骤本身就是可执行要求。

**Goal：** 按购置至退出的业务链改造 A，完成后端真实权限、前端工作流、数据迁移及验收。

**Architecture：** 复用 RuoYi 分层和既有 A 业务表；增加统一业务授权、小型审批任务组件与设备可用性服务。每条链纵向交付 SQL、服务、接口、页面和实际验证；所有新旧入口进入同一受控业务服务。

**Tech Stack：** 既有 Java/Spring Boot/MyBatis/MySQL/Redis + Vue3/Element Plus；验收使用既有 Python/pytest、Playwright 和单 Worker 测试平台。不升级基础框架解决本次业务问题。

**Spec：** [business-spec.md](business-spec.md)。本计划承接其全部要求；不得以本计划未重复某条业务规则为由省略。

## 范围变更（2026-12-06，用户指令，覆盖本文件与 business-spec 的旧表述）

- **只建设被测 A 系统**：高校实验室设备资产与维修管理平台。**B 系统（大型仪器共享与实验室安全）整体退役**，不进 A、不保留兼容；其功能是否纳入 A 只按 A 的业务需要判断。
- **已执行的退役范围**（详见 §13 P1 行与三仓提交）：BE 删 `ruoyi-share` 模块与 `sql/share/`；FE 删 `src/views/share`、`src/views/safety`、`src/api/share`；库 `ry_share_env`、`ry_share_verify` 已 DROP；平台删 `env_share` 环境、`share_v1` 快照与全部 B 专属脚本。
- **数据策略**：A 的既有模拟业务数据与 B 的全部数据都可直接删除，无需备份、无需保留旧编号与历史，也不为兼容旧数据增加复杂度。开发期用少量专用数据验证流程；功能稳定后统一生成关联正确、业务履历合理、可重复初始化的演示数据，再做整体验收。
- **测试平台保留**，作为 A 的验收工具；平台内仅服务 B 的配置与用例已删除。
- 本文件以下出现的「保留 B」「B 冒烟」「`managed_in_b`」「B 管理设备」等要求一律作废，按 A 自身业务重新判断。

## 全局约束

- 三仓库路径固定为 `D:\GP-WebAutoTest`、`D:\RuoYi-Vue`、`D:\RuoYi-Vue3`，优先遵守适用 AGENTS.md。
- 业务默认阈值为人民币 `100000.00`，是可版本化的本校演示策略，不能称国家规定。
- 真实角色 + 有效业务授权和范围 + 当前指派/对象关系 + 状态 + 职责分离共同决定授权；admin 无自动业务通权。
- 不引入工作流引擎、不以测试方便降低业务条件；直接 API 检查不冒充 Worker 任务。
- 凭据仅 `.local`；自动写数据标记 `AI_AUTO_TEST_AREDESIGN_<runKey>`；保留证据后确定性清理（清理谓词必须精确到 runKey，不得用整前缀误删夹具授权）。
- SQL 只新增编号迁移，执行前核实编号/目标库/备份。修改结构/既有业务数据和删除操作配回滚，新 SQL 立即显式路径加入 Git。
- 事务、版本、幂等、设备行锁覆盖关键状态变化；不得靠前端或 `@RepeatSubmit` 代替。
- 开发期允许删除既有模拟业务数据（用户已授权）；演示数据在功能稳定后统一重生，旧编号/旧历史不作为兼容负担。可 commit，不 push、不改历史、不 `git add -A`。
- 文档按下方唯一进度表接续，实际变更仅写已有 CHANGELOG 顶部，不新增第二份任务日志。

## 审查重点及负责阶段

1. 自审、兼职和无审批人时不能落入管理员兜底：P1/P2，A03/A04/A34。
2. 分批到货、部分失败和重复建账不能多生成资产/额度：P2/P3/P4，A08—A13。
3. 跨借用/预约/报修/调拨的并发与实物占用不能脱节：P5/P6/P7，A16/A18/A20/A35。
4. 调拨后的历史、文件裸路径、导出不能越范围：P1/P7/P11，A05/A24/A30/A32。
5. 存量记录、环境库及旧快照不能悄悄恢复旧规则：P0/P12，A13/A33/A36/A37。

## 0. 共同文件落点、接口和验证约定

### 0.1 路径缩写（不是需要创建的目录）

| 缩写 | 实际绝对路径 |
|---|---|
| `BE` | `D:\RuoYi-Vue` |
| `J` | `D:\RuoYi-Vue\ruoyi-asset\src\main\java\com\ruoyi\asset` |
| `X` | `D:\RuoYi-Vue\ruoyi-asset\src\main\resources\mapper\asset` |
| `FE` | `D:\RuoYi-Vue3` |
| `PF` | `D:\GP-WebAutoTest` |
| `VT` | `D:\GP-WebAutoTest\scripts\verify\sut_a_redesign`（新建验证目录） |

Java 新业务遵循现有 Controller → I*Service/Impl → Mapper/XML → domain，DTO 放 `J/dto`，业务授权放 `J/security`，审批放 `J/workflow`。下面点名的 XxxServiceImpl 同时意味着对应接口、Mapper、XML、domain 的配套变更；不能只建 Controller 返回模拟结果。XML 使用显式 resultMap，不能依赖未配置的下划线自动转驼峰。

每阶段新 SQL 使用 `BE/sql/domain/<现场下一个未使用编号>_aredesign_<阶段主题>.sql`；需要时同前缀 `_rollback.sql`。编号由 P0 的实际文件/执行记录决定，不把示例占位符原样提交。旧 SQL 已执行过就不回头编辑来替代新迁移。

### 0.2 统一接口约定（P1/P2 先建立，后续复用）

- `AssetAuthorization.require(AssetAction action, AssetObjectRef ref): void`；失败抛领域异常。`ref` 对已有对象只带受控业务类型和 ID，内部查数据库归属与关系；创建动作使用服务端校验过的目标实验室/项目引用，不信任客户端附带 scope/applicant 信息。
- `AssetAuthorization.can(AssetAction action, AssetObjectRef ref): boolean` 只判断、不写数据；用于响应 `allowedActions`，不能代替真正执行时再次 require。
- `AssetAuthorization.resolveScope(AssetResource resource, AssetAction action): AssetQueryScope`；含 `denyAll`、用户 ID、按角色绑定的学院/实验室/任务范围条件。每个角色的能力和范围成对求并集，不能把“学院审批角色”与“校级只读角色”的范围交叉相乘。
- `AssetActorProvider.current(): AssetActor`；读取真实身份、有效 sys_user_role 和业务授权，撤权/账号停用实时有效，避免沿用 token 中过期的全部权限。事务内关键操作再次核验。
- `AssetObjectRef`、`AssetAction`、`AssetResource`、`AssetQueryScope`、`AssetActor` 均在 `J/security` 定义。Action 按本计划端点动作枚举，默认未知即拒绝；不接受前端传入角色或任意 SQL 范围片段。
- `AssetApprovalService.submit(ApprovalSubmission command): Long` 返回实例 ID；command 为受控业务类型、业务 ID/版本、已发布策略键，内容和路由从服务端读取。
- `AssetApprovalService.decide(Long taskId, ApprovalDecision command): ApprovalOutcome`；command 只含 `decision=APPROVE|RETURN|REJECT`、`comment`、`version`、`idempotencyKey`，不接收 approverId/targetStatus。`ApprovalOutcome` 含实例 ID、任务 ID、业务 ID/版本、业务当前状态。
- `AssetApprovalHandler` 接口：`businessType(): String`、`onApproved(Long businessId, Long businessVersion): void`、`onReturned(...)`、`onRejected(...)`。采用后端注册的处理器白名单；回调与最后审批同事务，不允许前端选择处理器。
- `AssetAvailabilityService.requireAvailable(Long deviceId, Instant start, Instant end, AssetUseKind kind, Long excludedBusinessId): void`；调用者须处于事务并先锁设备行。`kind` 固定 `USAGE/RESERVATION/LOAN/MAINTENANCE/CARE/TRANSFER/DISPOSAL`；实际占有与时间区间共同检查，维修/处置不能因设备 FAULT 就被通用 READY 条件拒绝。需要的占用登记/释放也经本服务，业务 ID 绑定来源，不能任意排除别人的记录。
- 详情统一返回 `version`、`status`、`allowedActions`、`currentTask`、`timeline`、`relatedObjects`；没有读取权限先拒绝，不靠清空按钮实现隐私保护。
- 所有新写操作 DTO 白名单，时间/操作者服务端生成。命令带 `version` 与 `idempotencyKey`；同用户、同动作、同键返回原结果，键相同但请求摘要不同报 409。拒绝后不留下成功审计或部分业务更新。
- 分页沿用 `TableDataInfo(rows,total)`，详情/命令沿用 `AjaxResult(code,msg,data)`。错误码至少 `ASSET_FORBIDDEN/ASSET_NOT_FOUND/ASSET_STATE_CONFLICT/ASSET_VERSION_CONFLICT/ASSET_SELF_APPROVAL/ASSET_REVIEWER_MISSING/ASSET_BUDGET_EXCEEDED/ASSET_OCCUPIED/ASSET_SOURCE_DUPLICATE/ASSET_WORKFLOW_UPGRADE_REQUIRED`；参数错误另用 `ASSET_INVALID_ARGUMENT`。补充场景码可增加，不可用 500“测试通过”。

HTTP 路由约定（逐阶段落地）：

| 阶段 | 新增/改造资源前缀与命令 |
|---|---|
| P1 | `/asset/business-grants` 申请/独立批准/撤销授权；`/asset/context` 返回当前岗位与受控候选上下文 |
| P2 | `/asset/purchases` CRUD 草稿、`/{id}/submit|withdraw|cancel-request`；`/asset/funds`；`/asset/approval-tasks` 及 `/{id}/decision|reassign` |
| P3 | `/asset/procurements` 及 `/{id}/assign|submit-contract|amend|terminate`；`/asset/receipts`；扩展原 `/asset/device-acceptances` 的指派/检查/结论命令 |
| P4 | `/asset/registrations` 及 `/{id}/submit|confirm`；`/asset/custody-changes` 及 `/{id}/submit|handover|receive`；`/asset/finance-records` 确认 |
| P5 | 保留实际存在的预约/借用 URL，旧 borrow/handover 合并业务语义；新增接收确认、续借命令，不盲改所有老路径 |
| P6—P10 | 延续维修/调拨/盘点/处置/安全既有资源前缀，补完整动作，禁止直接 targetStatus 更新终态 |
| P11 | `/asset/workbench`；档案、附件、报表沿用现有前缀并补受控服务 |

所有 `submit/decision/confirm/handover/receive/amend/terminate/reassign` 使用 POST；草稿更新 PUT；读取 GET。完成一个阶段即固定其具体契约并更新该阶段进度中的契约位置，后续不凭记忆改名字。

### 0.3 测试基础设施与阶段通过条件

建立 `VT/conftest.py`、`VT/client.py`、`VT/assertions.py`。使用已有 `.venv` 的 pytest、HTTP 客户端和 pymysql；HTTP 可用标准库，不为此强装框架。连接配置/账号只从 `.local/a-redesign-runtime.json` 或既有 `.local` 配置读取，输出只含角色别名、场景 ID、已脱敏结果。不得沿用旧脚本硬编码库名/端口/统一口令假设。

`client.py` 产出 `login_as(alias)`、`api_as(alias,method,path,json=None)`、`db_read(sql,params)`；`assertions.py` 产出 `assert_denied_without_change(...)`、`assert_single_effect(...)`。fixture 根据实际业务接口创建必要的已授权测试对象，少量基准夹具通过编号 SQL 创建，不直接改状态假装走了业务。

测试别名至少覆盖两个学院、每院两个实验室，申请教师/学生、实验室负责人、学院资产员/审批人、学校经办/审批人、采购、财务、维修、检查、审计、纯 admin；另有无范围角色、兼职冲突、失效代理。用户/口令本地生成，不写在 SQL/报告中。测试角色/范围的业务授权也必须真实存在。

每阶段固定循环：

1. 写本阶段命名检查，先运行，确认因为目标行为缺失失败（不是连错库/无凭据/语法错误）。
2. 实施最小完整纵向改造，新增 SQL 显式 Git 跟踪，先隔离环境验证迁移/回滚。
3. 跑命名检查，必要的界面流程、错误后库不变与并发检查；记录命令、exit code 和证据路径，未跑写未跑。
4. BE 执行 `mvn -q -DskipTests -pl ruoyi-admin -am package` 验证编译；FE 执行 `npm run build:prod` 验证构建。跳过 Maven 测试的编译命令**不等于业务测试通过**。
5. 改了哪个层就复核哪个层及直接影响链，阶段通过后不无故重跑全部旧测试。新关切/失败才扩大回归；最终 P12 完整验收。
6. 审阅 `git diff`、凭据泄漏和 B 影响；各仓库按本阶段明确文件提交，记录对应 commit；更新唯一进度表和 CHANGELOG 顶部一条。

HTTP/数据库验证命令统一在 PF：`.\.venv\Scripts\python.exe -m pytest scripts/verify/sut_a_redesign/test_<主题>.py -q`。测试缺配置须清晰失败/阻塞，不能全部 SKIP 后宣称通过。直接浏览器证据另存 `.local/aredesign/evidence/<runKey>`；正式 Worker 证据使用平台 storage，不人工写结果。

## P0：核实基线与实施前保护

**修改：** 仅本文件进度表、必要的 HANDOVER/CHANGELOG 接续信息；临时清单、备份、凭据在 `.local/aredesign/`。不改业务代码/库。

**输入/产出：** 输入三个实际仓库；产出真实分支/HEAD/脏文件、进程→端口→数据库→前端实例对应、备份/快照清单、可用角色与基线证据，记录于本文件 P0 结果，敏感明细仅 `.local`。

- [ ] 逐仓库运行 `git status --short`、`git diff --stat`、`git diff --cached --stat`、`git log -3 --oneline`；查适用 AGENTS.md。不得 reset/clean/stash 用户既有工作。
- [ ] 用 `Get-NetTCPConnection`、进程命令行及启动脚本核实实例；进程参数含秘密时只输出脱敏字段。数据库连接在进程内读 .local，查实际 schema/table/约束/行数/已应用迁移，不只看文档。
- [ ] `rg --files BE/sql/domain` 核实最高编号和 tracked 状态。本设计时最高 046 且两文件未跟踪，只是历史线索；不得覆盖它们或重放全部旧 seed。
- [ ] 读取下面点名服务及对应 Controller/XML，记录真实入口与旧旁路：AssetScope、Device、Acceptance、Custody、Loan、Maintenance、Transfer、Scrap、Inventory、Safety、Document。
- [ ] 用实际账号/实例跑一条现有只读查询和一条受控旧业务闭环，保存代码/库版本与结果，不把旧通过记录当新验收。现有旧测试宽松接受 500 的部分列为需替换，不能照抄判据。
- [ ] 建立受影响 A 库与上传目录备份，验证可在隔离目标恢复；枚举全部 A 快照/变体/场景（B 的已随退役删除），暂停会被迁移影响的环境租用。
- [ ] 在唯一表写 P0 核实结果和首个迁移编号，保护原脏文件。常规开发无需再问用户“是否开始”。

**门槛：** 能证明将改哪个实例、怎样恢复、哪些文件不能覆盖；缺少运行条件明确阻塞，仍可继续源码检查，但不执行盲目写库。

### P0 核实结果（2026-12-06 实施，以现场命令为准）

| 项 | 实际结果 |
|---|---|
| 分支/HEAD | 三仓均 `domain-real`：PF `8f82700`、BE `19226636`、FE `f07d482` |
| 脏文件 | PF 16、BE 32、FE 6（含 `sql/domain/046_*` 两个 untracked）。清单+sha256：`.local/aredesign/baseline/`。未 reset/clean/stash，未覆盖 |
| 监听端口 | 5100 平台 API、18090 A 前端(vite)、18092 A 后端(jar)、3306 MySQL、6379 Redis（B 退役后 18103/18104 已停用并删除启动脚本） |
| 与文档差异 | ① Redis 实际 6379（AGENTS 里 6389 已不存在）；② A 运行实例用 `ry_asset_env_a`，不是 `source_db=ry_asset_verify_20261122`；③ `asset_lab` 原本没有学院字段，新增映射确有必要；④ `ruoyi-asset/src/test` 不存在，后端没有 Java 测试底子 |
| A 库拓扑 | `ry_asset_env_a/env_b/variant` + `ry_asset_verify_20261122`（迁移后 62 表）；另有 `ry_asset_verify_20261121`、`ry_asset_verify_20261121_demo`（37 表历史库，本轮不迁移）。B 的 `ry_share_env`/`ry_share_verify` 已于 2026-12-06 DROP |
| 数据规模（env_a） | asset_device 800、asset_loan 736、asset_device_reservation 200、asset_maintenance_order 140、asset_inventory_item 162、asset_lab 16 |
| SQL 编号 | 现场最大 `046`（`046_ph3_b45_seed.sql` + rollback，均 untracked）；本次迁移从 `047` 起 |
| 备份 | `.local/aredesign/backup/{env_a,env_b,variant,verify_20261122}-20261206-180413.sql`；已恢复到 `ry_asset_p1_rehearsal` 验证可用（B 退役按要求不留 B 备份） |
| 迁移演练 | `047_aredesign_p1_authz.sql` 在演练库 apply → re-apply（幂等）→ rollback 全部 exit 0，之后才应用到 4 个 A 库 |
| 构建/测试入口 | BE `mvn -o -DskipTests -pl ruoyi-admin -am compile` 通过；`package` 会因运行中的 `ruoyi-admin.jar` 被占用而 repackage 失败（先停 A 后端再打包）；PF `.venv`（pytest 9.2 / pymysql / requests）可用；验收脚本在 `scripts/verify/sut_a_redesign/` |
| 旧旁路（P1 逐个封堵） | 验收 pass 直接建资产、报废 approve/complete 直改 SCRAPPED、调拨 complete 直改归属、借出/归还直改实物占用、维修 complete 直回 IN_USE、隐患 close 无独立复查、盘点 complete/差异审批直改账、设备 status/deactivate 直改 SCRAPPED、custody append 跨室改归属 |

## P1：组织、真实权限和旧旁路隔离

**创建：** `J/security/{AssetActor,AssetActorProvider,AssetAction,AssetResource,AssetObjectRef,AssetQueryScope,AssetAuthorization}.java`；`J/service/impl/AssetBusinessGrantServiceImpl.java`；`J/controller/AssetBusinessGrantController.java`、`AssetContextController.java`；相应 Mapper/XML/domain；`FE/src/api/asset/context.js`、`businessGrant.js`；`FE/src/views/asset/business-grant/index.vue`；`VT/{conftest,client,assertions}.py`、`test_authz.py`。

**修改：** `J/service/AssetScope.java`，全部 A Controller/服务的授权与读范围；`AssetExceptionHandler.java`、`AssetBizException.java`；`FE/src/api/asset/people.js` 的候选使用方。**不全局删除** `ruoyi-framework/.../PermissionService.java` 和 `ruoyi-common/.../SecurityUtils.java` 的 admin 机制，A 服务额外检查真实角色与业务授权。

**SQL：** `asset_business_grant`（申请/批准/撤销及范围，批准人与受益人不同）、`asset_business_grant_event`（追加审计）、`asset_college`（sys_dept 唯一映射）、`asset_lab_member`（成员类型/有效期）；给 `asset_lab` 补学院引用；需要兼管时加负责人关系。role_key 固定按规格表；新角色 ID 现场分配，不硬编码 1/3/5。一个已批准 grant 包含一组角色+范围+有效期，不再另造相互漂移的授权源。

**接口：** 产出 0.2 的所有 security 类型和 `require/can/resolveScope/current`；授权管理申请/批准/撤销接口。首次业务授权从受控迁移建立指定校级业务负责人，依据和操作者留痕；不从纯 admin 推断资格。

- [ ] 建 `test_authz.py`：`test_pure_admin_cannot_approve_or_self_grant`、`test_college_role_and_school_read_scope_do_not_mix`、`test_cross_college_all_read_channels_denied`、`test_revocation_invalidates_existing_token`、`test_empty_scope_denies`。对应 A04/A05/A34/A35，先运行确认暴露旧通权问题。
- [ ] 实现组织映射、角色范围/业务授权、错误语义和统一候选过滤；角色维护绕过 grant 无效；组织/实验室归属修改同样受业务审核约束。
- [ ] 扫描 A 的 `hasRole/admin/isManager/managedLabIds`、批量/导出/历史/文件入口，全部接统一策略。为旧高风险写口建立明确拒绝 `ASSET_WORKFLOW_UPGRADE_REQUIRED`：直接报废、直接跨室改保管、旧验收直接建账、未改造的借出/调拨终态接口不能继续无审操作。
- [ ] 新流程尚未完成的动作暂不可用并在页面说明升级状态；允许的旧只读/基础资料动作保持受控。记录暂时禁用动作清单，后续阶段逐项替换，最终不能遗留占位禁用。
- [ ] 配置每种测试岗位及对应范围并真实登录，至少验证一条同院合法读、一条跨院非法详情/导出/批量及纯 admin 拒绝；失败库不变。审计、维修人员不得被“兼有普通角色”放大到全校。
- [ ] 运行 `test_authz.py`、BE/FE 构建；变更影响共用授权/账号接口时做 B 登录/菜单/一条只读业务冒烟。显式文件提交并记录。

**门槛：** A 不再依赖 admin 短路获得业务权；数据范围全入口生效，旧高风险旁路已封；尚未重做的业务不能冒充阶段交付。

### P1 临时禁用清单（封堵在服务层，前端显示升级提示；逐项被后续阶段替换）

| 旧动作 | 封堵位置 | 替代流程 | 替换阶段 |
|---|---|---|---|
| 验收通过/不通过（旧 pass/fail 直接建资产） | `AssetDeviceAcceptanceServiceImpl.pass/fail` | 验收结论 + 建账复核 | P3/P4 |
| 报废审批 / 报废执行 | `AssetDeviceScrapServiceImpl.approve/complete` | 处置审批（学院+学校）+ 实物交接 + 核销 | P9 |
| 调拨审批 / 调拨完成 | `AssetDeviceTransferServiceImpl.approve/complete` | 双方学院/学校审批 + 交出 + 接收 | P7 |
| 设备借出 / 归还 / 归还验收 | `AssetLoanServiceImpl.borrow/return/decideReturn` | 经办交出 + 本人确认 + 独立接收检查 | P5 |
| 维修提交验收 / 完成 | `AssetMaintenanceServiceImpl.submitAcceptance/complete` | 独立验收人确认 + 返工 | P6 |
| 隐患关闭 | `AssetSafetyServiceImpl.closeIssue` | 整改提交 + 独立复查 | P10 |
| 盘点完成 / 差异处置 | `AssetInventoryServiceImpl.complete/approveDiscrepancy` | 明细核对 + 独立复核/批准 | P8 |
| 设备状态修改 / 停用报废 | `AssetDeviceServiceImpl.changeDeviceStatus/deactivate` | `stop-use/resume-use` + 处置链 | P9 |
| 跨实验室保管变更 | `AssetDeviceCustodyServiceImpl.append` | 调拨 | P7 |

仍在用但已加授权判据（不再靠 admin 短路）：设备台账读/写/编辑/导出、借出与预约审批、实验室维护、人员候选。

## P2：购置申请、审批任务和经费核验

**创建：** `J/workflow/{AssetApprovalService,AssetApprovalHandler,ApprovalSubmission,ApprovalDecision,ApprovalOutcome}.java` 及实现；`J/service/impl/AssetPurchaseServiceImpl.java`、`AssetFundServiceImpl.java`；`J/controller/AssetPurchaseController.java`、`AssetFundController.java`、`AssetApprovalTaskController.java`；相应实体/Mapper/XML；`FE/src/api/asset/{purchase,fund,approval}.js`；`FE/src/views/asset/purchase/{index,detail}.vue`、`asset/fund/index.vue`、`asset/approval/index.vue`；`VT/test_purchase.py`。

**SQL：** `asset_purchase`、`asset_purchase_version`、`asset_purchase_line`、`asset_fund_project`、`asset_fund_reservation`、`asset_approval_policy`、`asset_approval_instance`、`asset_approval_task`、`asset_approval_event`。业务版本快照冻结，明细绑定 version_id；资金占用唯一绑定申请版本；策略只支持类型化字段/阈值和定义好的节点，不支持任意表达式。幂等记录可用 `asset_command_receipt`，存请求摘要和结果引用，不存 token/敏感正文。

**接口：** 产出 0.2 审批契约；`IAssetPurchaseService.submit(Long id, Long version, String idempotencyKey): Long` 返回审批实例 ID。购置状态固定 `DRAFT/IN_REVIEW/RETURNED/APPROVED/REJECTED/WITHDRAWN/CANCEL_PENDING/CANCELLED`；申请的新版本独立记录，不能覆盖旧 approved 内容。模块后续执行进度单独字段，不将采购关闭强塞进审批状态。

- [ ] 建检查：`test_teacher_purchase_normal_route`、`test_student_or_impersonation_denied`、`test_self_review_routes_to_independent_reviewer`、`test_missing_reviewer_fails_closed`、`test_threshold_and_control_flags`、`test_return_resubmit_keeps_history`、`test_material_change_requires_new_version`、`test_concurrent_final_approval_does_not_overreserve_fund`。覆盖 A01—A08、A34/A35。
- [ ] 实现申请表明细与服务端金额汇总、代填本人确认、项目使用范围、缺失数据拒绝；本校默认策略按规格，不由表单指定审批路径。
- [ ] 实现任务顺序/转派/代理、独立节点约束、冻结路由/内容版本、撤回/撤销。最后批准和额度预占同事务；额度不足不留下“已批准但未占用”的单据。
- [ ] 页面走完整申请→多身份待办→批准；明确下一责任人和退回原因；100000.00 元边界和预算外/进口/受控触发可见。
- [ ] 真实并发两笔总额超过剩余额度的最终批准：至多一笔生效；另测同单重复/旧 version，校验任务、额度、审计一致，不能由串行 Worker 代替此检查。
- [ ] 运行 `test_purchase.py` 与授权检查，BE/FE 构建，显式提交；已交付角色在页面真实执行，不使用 admin 替所有人点击。

**门槛：** 购置申请能批准/退回/拒绝/撤回，资金和职责分离成立；无合法审批人明确阻断；采购只能读批准版本。

## P3：采购、合同、分批到货及独立验收

**创建：** `J/service/impl/AssetProcurementServiceImpl.java`、`AssetReceiptServiceImpl.java`；对应 Controller/Mapper/XML/domain；`FE/src/api/asset/{procurement,receipt}.js`；`FE/src/views/asset/procurement/{index,detail}.vue`、`asset/receipt/index.vue`；`VT/test_procurement.py`。

**修改：** `J/service/impl/AssetDeviceAcceptanceServiceImpl.java`、对应 Controller/Mapper/XML/domain；`FE/src/views/asset/acceptance/index.vue` 和实际使用的 `src/api/asset/phase1.js`。旧 pass/fail 接口共用新授权/验收服务，pass 不再直接新增 asset_device。

**SQL：** 新 `asset_supplier`、`asset_procurement`、`asset_contract`、`asset_contract_line`、`asset_receipt`、`asset_receipt_unit`、`asset_acceptance_member`、`asset_acceptance_opinion`；既有 acceptance 表扩展 source_unit/round/version/指派/结论。合同版本可同表 version + predecessor_id 保存，禁止覆盖已执行版本。实物退换用 receipt_unit 的 replacement_of_id/return_at/供应商接收引用，保留所有原记录。

**接口：** `IAssetProcurementService.createFromApprovedPurchase(Long purchaseId, Long approvedVersion, String key): Long`；`IAssetReceiptService.registerReceipt(ReceiptCommand command): Long`；验收 `assign/record-check/submit-conclusion`，最终合格只产生建账候选资格。合同状态 `DRAFT/IN_REVIEW/APPROVED/ACTIVE/TERMINATED/CLOSED`，变更是新版本；实物进度 `RECEIVED/INSTALLING/READY_FOR_ACCEPTANCE/RECTIFYING/RETURN_PENDING/RETURNED/ACCEPTED`，验收每轮 `PENDING/PASSED/FAILED`。

- [ ] 建检查：`test_unapproved_purchase_cannot_procure`、`test_executor_cannot_review_own_contract_or_accept_alone`、`test_cumulative_contract_quantity_and_amount_limits`、`test_three_units_partial_acceptance_and_reinspection`、`test_exchange_preserves_history_and_quantity`、`test_termination_releases_only_verified_unperformed_part`。覆盖 A09/A10/A12/A35。
- [ ] 实现经办指派、受控供应商、合同独立复核；合同金额/数量累计锁批准行，批准后才生效占用转承诺；重大变更走 P2 新版本，已执行部分不可改写。
- [ ] 分批登记逐台实物，验证超到货/重复序列号/替换关系；不同设备可独立验收，失败整改/退换后保留多轮结论。
- [ ] 实现验收负责人/成员关系及独立结论，明确安装/技术资料/实物配件证据；不能用采购人自己点击 pass 完成。
- [ ] 页面由真实采购、验收身份完成“一合同三台，先两台合格、一台失败后复验”；此时资产表仍未自动新增，合格候选恰好对应已验合格实物。
- [ ] 运行 `test_procurement.py` 和其直接依赖检查，BE/FE 构建；显式提交。

**门槛：** 多明细/分批/部分失败真实可走，无数量金额绕过、无验收直接建账旁路。

### P3 契约（2026-12-06 实施时固定，后续阶段不得凭记忆改名）

迁移：`052_aredesign_p3_procurement.sql`（含回滚）。状态机：

```text
采购 asset_procurement.status : CREATED → ASSIGNED → CONTRACT_REVIEW → ACTIVE → COMPLETED
                                                  ↘ TERMINATED（只从 ASSIGNED/CONTRACT_REVIEW/ACTIVE）
合同 asset_contract.status     : DRAFT → IN_REVIEW → APPROVED(=生效) → CLOSED
                                 IN_REVIEW → RETURNED（回到 DRAFT 修改）  → TERMINATED
单元 asset_receipt_unit.status : RECEIVED → INSTALLING → READY_FOR_ACCEPTANCE → ACCEPTED
                                 READY_FOR_ACCEPTANCE/RECTIFYING → RETURN_PENDING → RETURNED
验收 asset_device_acceptance   : acceptance_status PENDING → PASSED/FAILED；conclusion 记本轮 PASS/FAIL
候选 asset_registration_candidate: PENDING（P4 建账后 REGISTERED）
```

| 动作 | 方法/路径 | 请求要点 | 响应 `data` |
|---|---|---|---|
| 供应商列表 | `GET /asset/suppliers` | `status,pageNum,pageSize` | `TableDataInfo` 行含 supplierId/Code/Name/contact/status |
| 建供应商 | `POST /asset/suppliers` | code,name,creditCode,contactName,contactPhone,address,qualification | supplierId,supplierCode,status |
| 采购列表 | `GET /asset/procurements` | `status,purchaseId,pageNum,pageSize` | 行含 procurementId/procurementCode/purchaseId/title/collegeName/executorName/totalAmount/status/contractId/contractNo/contractStatus/receivedQuantity/acceptedQuantity/allowedActions |
| 采购详情 | `GET /asset/procurements/{id}` | — | procurement,contract,lines[],receipts[],units[],candidates[],timeline[],allowedActions,version |
| 由已批准申请建采购 | `POST /asset/procurements` | purchaseId,purchaseVersionId,idempotencyKey | procurementId,procurementCode,status,version |
| 指派经办 | `POST /asset/procurements/{id}/assign` | executorUserId,reason,version,idempotencyKey | procurementId,executorUserId,status |
| 保存合同草稿 | `PUT /asset/procurements/{id}/contract` | supplierId,contractNo,signDate,startDate,endDate,terms,lines[{purchaseLineId,itemName,specRequirement,model,unit,quantity,unitPrice,note}],version,idempotencyKey | contractId,contractNo,versionNo,amountTotal,status |
| 合同送审 | `POST /asset/procurements/{id}/submit-contract` | reviewerUserId,version,idempotencyKey | contractId,status=IN_REVIEW,reviewerUserId |
| 合同独立复核 | `POST /asset/contracts/{contractId}/review` | decision=APPROVE/RETURN/REJECT,comment,version,idempotencyKey | contractId,status,procurementStatus,fundReservedAmount,fundCommittedAmount |
| 合同变更（新版本） | `POST /asset/procurements/{id}/amend` | reason,lines[…同保存],version,idempotencyKey | contractId,versionNo,predecessorId,status |
| 采购终止 | `POST /asset/procurements/{id}/terminate` | reason,version,idempotencyKey | procurementId,status=TERMINATED,releasedQuantity,releasedAmount |
| 到货列表 | `GET /asset/receipts` | procurementId,contractId,pageNum,pageSize | 行含 receiptId/Code/contractNo/receivedAt/quantity/registeredBy/lineItemName |
| 登记到货 | `POST /asset/receipts` | procurementId,contractId,contractLineId,receivedAt,deliveryNo,remark,units[{serialNo,model,remark}],replacementOfUnitId?,idempotencyKey | receiptId,receiptCode,unitIds[],lineReceivedQuantity,lineQuantity |
| 单元进展/报问题 | `POST /asset/receipts/{id}/unit-status` | unitId,status=INSTALLING/READY_FOR_ACCEPTANCE/RECTIFYING/RETURN_PENDING,remark,idempotencyKey | unitId,status |
| 确认退货 | `POST /asset/receipts/{id}/confirm-return` | unitId,supplierReturnRef,idempotencyKey | unitId,status=RETURNED,lineReceivedQuantity |
| 发起验收 | `POST /asset/device-acceptances/from-units` | unitIds[],reviewerUserId,memberUserIds[],idempotencyKey | acceptanceIds[],roundNos[] |
| 验收指派 | `POST /asset/device-acceptances/{id}/assign` | reviewerUserId,memberUserIds[],reason,version,idempotencyKey | acceptanceId,reviewerUserId,memberUserIds |
| 验收检查 | `POST /asset/device-acceptances/{id}/check` | itemCode=INSTALLATION/TECH_DOC/ACCESSORY/FUNCTION/SAFETY,result=PASS/FAIL,remark,idempotencyKey | acceptanceId,itemCode,result,allChecked |
| 验收结论 | `POST /asset/device-acceptances/{id}/conclude` | conclusion=PASS/FAIL,remark,version,idempotencyKey | acceptanceId,conclusion,candidateId,unitStatus |
| 建账候选 | `GET /asset/registration-candidates` | status,collegeId,pageNum,pageSize | 行含 candidateId/unitId/acceptanceId/itemName/serialNo/amount/status |

规则（服务端强制，页面只做展示）：

1. **只有 APPROVED 申请能采购**：`purchaseVersionId` 必须等于 `asset_purchase.approved_version` 对应版本；未批准/已取消/已终止一律 409；同一版本重复建采购 409（唯一键）。
2. **累计不超批**：合同行 `quantity ≤` 批准行 `quantity`、`unit_price ≤` 批准行 `unit_price`、合同 `amount_total ≤` 批准版本 `total_amount`；跨合同版本累计（含已变更版本）同样受批准行约束。
3. **职责分离**：采购经办（executor）必须持 `asset_procurement` 岗且 SCHOOL 范围；合同复核人必须持 `asset_school_approver` 且 ≠ 经办、≠ 申请人、≠ 到货登记人；验收负责人/成员 ≠ 采购经办、≠ 到货登记人、≠ 申请人。
4. **经费联动**：合同 APPROVED 时同一事务把预占 `RESERVED→COMMITTED`（项目 `reserved_amount -= 金额; committed_amount += 金额`，预占行 `committed_amount = amount`）；终止时按释放额回退 `committed_amount`，全额释放才置 `RELEASED`。
5. **终止只释放未履行**：`unperformed = 合同数量 - received_quantity`（`received_quantity` 是「已到货且未退货」），释放额 = Σ `unperformed × unit_price`；已到的货、已验收的单元、已收的数量一律不动；有在途验收（PENDING）时拒绝终止（先给结论）。
6. **申请取消/改版的联动**：申请已生成采购且采购已有到货或履行记录时，`cancel`/`update`（改版）一律 409；没有任何履行记录时取消才释放预占。
7. **验收只产生候选**：`conclude=PASS` 写 `asset_registration_candidate`（`unit_id` 唯一、`acceptance_id` 唯一），**不建 asset_device**；`conclude=FAIL` 把单元置 `RECTIFYING`，再次验收是新 `round_no`。旧 `/pass`、`/fail` 保持 `ASSET_WORKFLOW_UPGRADE_REQUIRED`。
8. **并发/重复**：到货累计用条件更新（`where quantity - received_quantity >= n`），验收结论用 `version` + `PENDING` 条件更新，候选用唯一键兜底；同键同参重试返回原结果，不同参 409。
9. 统一错误码沿用 §0.2，另加 `ASSET_PROCUREMENT_SOURCE_INVALID`（申请不可采购/无批准版本）、`ASSET_CONTRACT_LIMIT_EXCEEDED`（数量/金额超批）、`ASSET_CONTRACT_EXECUTED`（已有履行记录不可改版/终止）、`ASSET_RECEIPT_OVER_QUANTITY`、`ASSET_ACCEPTANCE_NOT_INDEPENDENT`、`ASSET_ACCEPTANCE_PENDING`。

### P3 交付物与验收脚本

- 后端：`AssetSupplierController/Service`、`AssetProcurementController/Service`、`AssetContractController(并入 procurement)`、`AssetReceiptController/Service`、`AssetRegistrationCandidateController`；扩展 `AssetDeviceAcceptanceController/Service`。
- 前端：`asset/procurement/{index,detail}.vue`、`asset/receipt/index.vue`、`asset/supplier/index.vue`、`api/asset/{procurement,receipt,supplier}.js`，验收页改接新命令。
- 验收：`scripts/verify/sut_a_redesign/test_procurement.py`（pytest）+ `probe_p3_ui.py`（真浏览器：一合同三台、两台合格一台失败后复验）+ 平台 Worker 正式用例（含写操作，专用标记数据，验后清理）。

## P4：资产建账、财务记录、初始保管和历史接续

**创建：** `J/service/impl/AssetRegistrationServiceImpl.java`、`AssetCustodyChangeServiceImpl.java`、`AssetFinanceRecordServiceImpl.java` 及 Controller/Mapper/XML/domain；`FE/src/api/asset/{registration,custodyChange,financeRecord}.js`；`FE/src/views/asset/registration/{index,detail}.vue`、`asset/finance/index.vue`；`VT/test_registration.py`。

**修改：** `AssetDeviceServiceImpl.java`、`AssetDeviceCustodyServiceImpl.java` 及关联 Controller/XML/domain；`FE/src/views/asset/device/{index,detail}.vue`、`asset/custody/index.vue`、`src/api/asset/device.js`。

**SQL：** `asset_registration`、`asset_custody_change`、`asset_finance_record`、`asset_device_accessory`；asset_device 加 source_type/source_unit_id/lifecycle_status/service_status/version，source_unit_id 有唯一约束（B 退役后不再有 managed_in_b 概念）。原 asset_device_custody 作为已生效的追加历史。新资产保管关系只有初始交接实际确认后才写入。

**接口：** `IAssetRegistrationService.confirm(Long id, Long version, String key): Long` 返回同一资产 ID；`IAssetCustodyChangeService.receive(Long id, Long version, String key): void` 由实际接收人确认。建账 `DRAFT/SUBMITTED/RETURNED/CONFIRMED`；保管交接 `DRAFT/SUBMITTED/APPROVED/HANDOVER_PENDING/RECEIVE_PENDING/COMPLETED/CANCELLED`。财务记录种类 `PREPAYMENT/PAYMENT/ASSET_POSTING/REFUND/WRITEOFF`，确认人必须财务；WRITEOFF 的业务条件在 P9 落地。

- [ ] 建检查：`test_one_accepted_unit_one_asset_even_concurrently`、`test_failed_unit_cannot_register`、`test_legacy_registration_does_not_invent_purchase`、`test_keeper_must_receive_before_use`、`test_clerk_cannot_confirm_finance`、`test_generic_device_edit_cannot_change_responsibility_or_retire`。覆盖 A01/A11—A14/A27/A33。
- [ ] 将验收合格转建账候选，学院草拟、学校复核生效；唯一编号/来源用数据库和事务保证；金额使用确认合同分配值及批准费用。
- [ ] 历史补录与现有资产接续保留 ID/编号；状态映射先 dry-run 查冲突并列待核，不为每台旧设备生成虚构采购/验收。
- [ ] 初始保管真实交出/接收；同室后续变更先可共用该服务，跨实验室明确拒绝等待 P7 调拨，不能走旧 append 直接改 lab。
- [ ] 财务可确认预付款/付款/资产入账的外部证据；外部凭证重复引用按业务校验，非财务拒绝。财务待确认设备是否可用按业务规格条件判断。
- [ ] 页面从验收候选进入资产卡和责任交接，资产详情能追溯批准申请、合同、验收、建账和保管历史；纯 admin/申请人不可替财务或学校经办确认。
- [ ] 运行 `test_registration.py`，并发重复建账检查来源唯一/日志唯一；BE/FE 构建并提交。

**门槛：** A01 主链已经能从购置实际走到一台可用资产，未确认保管不能借，旧直接新增/停用/跨室保管旁路均受控。

### P4 契约（2026-12-07 实施时固定，后续阶段不得凭记忆改名）

迁移：`054_aredesign_p4_registration.sql`（含回滚）。状态机：

```text
建账 asset_registration.status    : DRAFT → SUBMITTED → CONFIRMED
                                    SUBMITTED → RETURNED →（改版再提交）
候选 asset_registration_candidate  : PENDING → REGISTERED（一个候选只建一次账）
保管 asset_custody_change.status  : DRAFT → SUBMITTED → HANDOVER_PENDING → COMPLETED
                                    SUBMITTED/HANDOVER_PENDING → CANCELLED（拒收/撤销）
                                    APPROVED、RECEIVE_PENDING 保留给 P7 调拨的分段节点
财务 asset_finance_record.status  : PENDING → CONFIRMED / REJECTED
资产 asset_device.lifecycle_status: REGISTERED（P9 才 RETIRED）
     asset_device.service_status  : READY/STOPPED/FAULT/MAINTENANCE/RETURN_CHECK
     asset_device.custody_status  : PENDING（未接收，不可借用）/ RECEIVED
```

| 动作 | 方法/路径 | 请求要点 | 响应 `data` |
|---|---|---|---|
| 建账列表 | `GET /asset/registrations` | `status,collegeId,labId,pageNum,pageSize` | 行含 registrationId/Code/candidateId/unitId/assetCode/deviceName/collegeName/labName/amount/status/keeperName/allowedActions |
| 建账详情 | `GET /asset/registrations/{id}` | — | registration、candidate、unit、acceptance、contract、procurement、purchase（含批准版本）、financeRecords[]、custodyChanges[]、timeline[]、device、allowedActions、version |
| 由候选草拟 | `POST /asset/registrations` | candidateId,deviceName,categoryId,model,serialNo,manufacturer,supplierId,departmentId,labId,location,keeperUserId,extraAmount,extraReason,accessoryNote,warrantyUntil,purchaseDate,idempotencyKey | registrationId,registrationCode,status,amount |
| 修改草稿 | `PUT /asset/registrations/{id}` | 同上（去 candidateId）+ version,idempotencyKey | registrationId,version,amount |
| 提交复核 | `POST /asset/registrations/{id}/submit` | version,idempotencyKey | registrationId,status |
| 复核生效 | `POST /asset/registrations/{id}/confirm` | decision=CONFIRM/RETURN,comment,version,idempotencyKey | registrationId,status,deviceId,assetCode,candidateId |
| 财务记录列表 | `GET /asset/finance-records` | `status,recordKind,registrationId,deviceId,pageNum,pageSize` | 行含 recordId/Code/recordKind/amount/status/registrationId/deviceId/preparedBy/confirmedBy |
| 登记财务记录 | `POST /asset/finance-records` | recordKind,registrationId|deviceId,amount,occurredAt,externalRef,evidenceNote,idempotencyKey | recordId,recordCode,status=PENDING |
| 财务确认 | `POST /asset/finance-records/{id}/confirm` | decision=CONFIRM/REJECT,comment,version,idempotencyKey | recordId,status,deviceId |
| 保管列表 | `GET /asset/custody-changes` | `status,deviceId,pageNum,pageSize` | 行含 changeId/Code/deviceId/assetCode/fromKeeper/toKeeper/status/receivedAt |
| 保管详情 | `GET /asset/custody-changes/{id}` | — | change、device、registration、timeline[]、allowedActions、version |
| 发起交接 | `POST /asset/custody-changes` | deviceId,toLabId,toLocation,toKeeperUserId,reason,correctedFromId,idempotencyKey | changeId,changeCode,status=DRAFT |
| 提交交接 | `POST /asset/custody-changes/{id}/submit` | version,idempotencyKey | changeId,status=SUBMITTED |
| 确认安排并交出 | `POST /asset/custody-changes/{id}/handover` | version,handoverNote,idempotencyKey | changeId,status=HANDOVER_PENDING,handedOverBy |
| 本人接收/拒收 | `POST /asset/custody-changes/{id}/receive` | decision=RECEIVE/REJECT,comment,version,idempotencyKey | changeId,status,deviceCustodyStatus |
| 历史补录（唯一直接建档入口） | `POST /asset/device/legacy-intake` | AssetDevice 字段 + sourceNote,idempotencyKey | deviceId,assetCode,sourceType=LEGACY |
| 旧直接新增（停用） | `POST /asset/device` | — | 409 `ASSET_WORKFLOW_UPGRADE_REQUIRED` |

规则（服务端强制，页面只做展示）：

1. **只有合格候选能建账**：候选必须 `PENDING`、其验收结论 `PASS`、单元 `ACCEPTED`、验收轮次为该单元最新一轮；不满足 409 `ASSET_STATE_CONFLICT`，且不产生任何资产/事件。
2. **一台实物单元一台资产**：`asset_device.source_unit_id` 唯一索引 + `asset_registration.unit_id/candidate_id/device_id` 唯一键 + 事务内 `select ... for update` 锁建账行；并发只有一条成功，其余 409 `ASSET_SOURCE_DUPLICATE`；失败整体回滚，不留半成品。
3. **可追溯**：资产落 `source_type/source_unit_id/source_acceptance_id/source_procurement_id/source_contract_id/source_purchase_id/purchase_version_id/registration_id`；入账价值 = 候选金额（= 合同行单价分配）+ 经复核的附加费用，草稿改金额必须写原因并留 `asset_registration_event` 前后值。
4. **职责分离**：草拟/提交=学院资产员（REGISTRATION_DRAFT/SUBMIT，学院范围）；复核生效=学校资产经办（REGISTRATION_CONFIRM，校级范围）；财务记录登记/确认=财务（FINANCE_PREPARE/FINANCE_CONFIRM，校级范围），资产员/审批人/纯 admin 一律 403；保管发起=学院资产员（CUSTODY_INITIATE），确认安排并交出=设备所属实验室负责人（CUSTODY_HANDOVER），接收/拒收=被指定的实际保管人本人（CUSTODY_RECEIVE 且 `to_keeper_user_id = 当前用户`），他人 403。
5. **保管未接收不可用**：建账资产 `custody_status=PENDING`、`device_status=IN_STOCK`；只有接收成功才写 `custody_status=RECEIVED`、`device_status=IN_USE` 并追加 `asset_device_custody` 历史。借用创建/批准/交出在服务层校验 `custody_status`，未接收一律 409（P5 之前的临时闸门，P5 由可用性服务替换）。
6. **拒收与纠正**：`receive(REJECT)` → `CANCELLED`，必须写原因，设备保持 PENDING；纠正后重新发起用 `correctedFromId` 指向被拒那条，历史全部保留。
7. **旧入口**：`POST /asset/device` 停用（409 + 替代路径）；历史补录只接受 `REGISTRATION_CONFIRM` 且必须写 `sourceNote`，落 `source_type=LEGACY`，不编造采购/验收；`PUT /asset/device` 继续冻结 lab/department/keeper，并新增冻结 source_*/金额字段。
8. **幂等/版本**：命令带 `version` + `idempotencyKey`，同键同参返回原结果、不同参 409；并发结论用条件更新（status+version）。
9. 统一错误码沿用 §0.2，另加 `ASSET_REGISTRATION_SOURCE_INVALID`（候选/单元不可建账）、`ASSET_SOURCE_DUPLICATE`（重复建账）、`ASSET_FINANCE_NOT_AUTHORIZED`（非财务确认）、`ASSET_CUSTODY_NOT_RECEIVED`（保管未接收）、`ASSET_CUSTODY_WRONG_RECEIVER`（非本人接收）。

### P4 交付物与验收脚本

- 后端：`AssetRegistrationController/Service`、`AssetFinanceRecordController/Service`、`AssetCustodyChangeController/Service`、`AssetDeviceController`（旧新增停用 + 历史补录）、`AssetLoanServiceImpl`（保管门禁）、`AssetApprovalServiceImpl`（代理事件留痕）。
- 前端：`asset/registration/{index,detail}.vue`、`asset/finance/index.vue`、`asset/custody/index.vue`（改造）、`api/asset/{registration,financeRecord,custodyChange}.js`。
- 验收：`scripts/verify/sut_a_redesign/test_registration.py`（正常/失败单元/跨范围/并发/非财务/接收与拒收/未接收不可借用）+ 平台 Worker 正式写作用例。

## P5：统一设备可用性、预约、实际使用和借还

**创建：** `J/service/AssetAvailabilityService.java` 及实现、`AssetUseKind.java`；`VT/test_usage_loan.py`；需要时新增实际使用的专用 Controller/Service/Mapper/XML，禁止继续用“借用记录数量”冒充使用记录。

**修改：** `AssetDeviceReservationServiceImpl.java`、`AssetLoanServiceImpl.java`、对应 Controller/Mapper/XML/domain；`FE/src/views/asset/reservation/{index,page}.vue`、`asset/usage/records.vue`、`asset/loan/{index,detail,handover,return,return-inspection}.vue`；`FE/src/api/asset/{reservation,loan}.js`。

**SQL：** 既有 reservation/loan/handover/return_inspection 加版本、申请范围快照、接收确认和费用/异常关联；新 `asset_usage_record`、`asset_device_occupancy`、`asset_loan_extension`、`asset_device_access_grant`；按实际现有使用表情况复用，不能重复建同义表。occupancy 统一保存来源类型/ID、计划区间、实际占有、ACTIVE/RELEASED；有效来源唯一，借出实际占有直到实物接收才释放。

**接口：** 产出 0.2 的可用性服务。`IAssetLoanService.confirmReceipt(Long loanId, Long version, String key): void`、`requestExtension(LoanExtensionCommand): Long`；原 borrow/handover 统一为一次“经办交出”、本人 confirmReceipt 才成为借用中。借用状态 `DRAFT/SUBMITTED/APPROVED/HANDOVER_PENDING/BORROWED/RETURN_PENDING/RETURN_EXCEPTION/RETURNED/CLOSED_LOSS/REJECTED/CANCELLED`，交出到确认之间保持实物占用；取消交出须双方确认实物仍在原方，不能因超时自动释放。CLOSED_LOSS 的合法终结动作在 P9 接通，P5 不提供手工状态修改口。

- [x] 建检查：`test_reservation_adjacent_vs_overlapping`、`test_parallel_loan_and_reservation_one_winner`、`test_full_multi_actor_loan_return`、`test_borrower_cannot_accept_own_return`、`test_overdue_stays_physically_occupied`、`test_extension_conflict_keeps_original_due_date`、`test_cross_college_and_external_policy`、`test_device_access_grant_required_for_restricted`。覆盖 A14—A20/A31/A35。
- [x] 可用性检查统一生命周期、技术状态、保管、准入、校准、计划时段和真实占有；所有创建/批准/取消占用在同设备行锁内进行，不在各服务复制不同冲突算法。
- [x] A 的普通开放范围保存 `LAB/COLLEGE/UNIVERSITY/RESTRICTED`；LAB 依有效实验室成员关系，COLLEGE 依学院归属，RESTRICTED 依有效设备 access_grant。实验室负责人只能授予本人负责设备的使用资格，不能因此跨院管理。有效期/撤销由后端判断，B 管理设备仍统一禁止 A 预约。
- [x] 预约批准占用、到场开始/结束实际使用、无预约日常使用均有真实接口和记录；必需资格缺失时拒绝，不用“前端看到了设备”代替授权。
- [x] 实现多身份借出/确认、本人归还申请、独立检查、实物已收到/未收到区分、实物配件核对、损坏转工单关联；跨院追加批准、校外默认关闭，代理领取必须先授权。
- [x] 并发测试使用两个独立身份/连接和 barrier 触发竞争，断言胜出数及占用数据，不仅断言“一次请求报错”。接收和失败重试不产生双交接。
- [x] 运行 `test_usage_loan.py`，用真实页面按“学生→负责人→发放人员→学生→验收人员”走完；BE/FE 构建，更新旧深链和提交。

**门槛：** 普通使用和借用分清；借出/归还均真实确认；各类时间和实物占用一致；B 设备没有第二使用渠道。

### P5 契约（2026-12-07 实施时固定，后续阶段不得凭记忆改名）

迁移：`055_aredesign_p5_usage.sql`（含回滚）。统一占用一条表，冲突只在一个服务里算。

```text
预约 asset_device_reservation.reservation_status
      SUBMITTED → APPROVED → COMPLETED ；SUBMITTED → REJECTED ；SUBMITTED|APPROVED → CANCELLED
      改期：SUBMITTED 直接改；APPROVED 先验冲突再释放旧占用→建新占用，冲突整体回滚保留原时段
使用 asset_usage_record.status        : IN_PROGRESS → COMPLETED / CANCELLED（异常中断必须写原因）
借用 asset_loan.loan_status
      SUBMITTED → APPROVED → HANDOVER_PENDING → BORROWED → RETURN_PENDING
      RETURN_PENDING → RETURNED       正常接收：释放实物占用，设备按可用性服务重算为 READY
      RETURN_PENDING → RETURN_EXCEPTION 已收实物但损坏/缺件：释放实物占用，设备置 FAULT，不得直接恢复可用
      RETURN_PENDING → BORROWED       未收到实物：保持借出与占用，验收行留痕后可重新申请
      SUBMITTED → REJECTED / CANCELLED ；BORROWED → CLOSED_LOSS 只由 P9 损失认定调用，P5 无入口
续借 asset_loan_extension.status      : SUBMITTED → APPROVED / REJECTED（批准才改到期日）
占用 asset_device_occupancy.status    : ACTIVE → RELEASED（release_seq：0=有效，>0=已释放，唯一键兜「有效来源唯一」）
```

| 动作 | 方法/路径 | 请求要点 | 响应 `data` |
|---|---|---|---|
| 可用性查询 | `GET /asset/availability/{deviceId}` | `start,end,kind` | available/reason/device 三维状态/openScope/qualification/conflicts[] |
| 我的可预约设备 | `GET /asset/reservations/available-devices` | `keyword,startTime,endTime` | 只返回按开放策略 + 三维状态 + 时间占用真正可用的设备 |
| 预约列表 | `GET /asset/reservations` | `status,deviceId,mine,pending` | 行含 allowedActions/nextOwner/当前状态 |
| 预约详情 | `GET /asset/reservations/{id}` | — | reservation/device/occupancy/timeline[]/allowedActions/nextOwner/version |
| 创建预约 | `POST /asset/reservations` | deviceId,purpose,startTime,endTime,remark,idempotencyKey | reservationId,status,openScope |
| 改期改用途 | `PATCH /asset/reservations/{id}` | purpose,startTime,endTime,version,idempotencyKey | reservationId,status,version |
| 审批 | `POST /asset/reservations/{id}/approve` | decision=APPROVE/REJECT,comment,version,idempotencyKey | status,occupancyId |
| 取消 | `POST /asset/reservations/{id}/cancel` | reason,version,idempotencyKey | status |
| 完成 | `POST /asset/reservations/{id}/complete` | note,version,idempotencyKey | status |
| 使用列表 | `GET /asset/usages` | `status,deviceId,mine` | 行含 allowedActions |
| 开始使用 | `POST /asset/usages` | deviceId,reservationId?,purpose,checkNote,idempotencyKey | usageId,status,occupancyId |
| 结束使用 | `POST /asset/usages/{id}/end` | endNote,version,idempotencyKey | status,actualEnd |
| 借用列表 | `GET /asset/loans` | `status,deviceId,mine,overdue` | 行含 allowedActions/nextOwner/overdue |
| 借用详情 | `GET /asset/loans/{id}` | — | loan/device/occupancy/handovers[]/inspections[]/extensions[]/timeline[]/allowedActions/nextOwner/version |
| 申请借用 | `POST /asset/loans` | deviceId,purpose,borrowTime,expectedReturnTime,idempotencyKey | loanId,status,openScope |
| 审批 | `POST /asset/loans/{id}/approve` | decision=APPROVE/REJECT,comment,version,idempotencyKey | status,occupancyId |
| 经办交出 | `POST /asset/loans/{id}/handover` | recipientUserId,accessoryCheck,handoverNote,version,idempotencyKey | status=HANDOVER_PENDING,handoverBy,recipientUserId |
| 借用人确认收到 | `POST /asset/loans/{id}/receive` | decision=RECEIVE/REJECT,comment,version,idempotencyKey | status,receiveTime |
| 借用人申请归还 | `POST /asset/loans/{id}/return-request` | returnNote,version,idempotencyKey | status=RETURN_PENDING,returnReceiverUserId |
| 实际接收人核验 | `POST /asset/loans/{id}/return-receive` | decision=PASS/ISSUE/NOT_RECEIVED,physicalReceived,accessoryStatus,conditionNote,issueDescription,responsibilityUserId,followUpOrderId,version,idempotencyKey | status,occupancyReleased,deviceServiceStatus |
| 申请续借 | `POST /asset/loans/{id}/extensions` | days,reason,idempotencyKey | extensionId,status |
| 续借决定 | `POST /asset/loans/{id}/extensions/{extensionId}/decision` | decision=APPROVE/REJECT,comment,version,idempotencyKey | extensionId,status,expectedReturnTime |
| 设备准入授权列表 | `GET /asset/access-grants` | `deviceId,userId,status` | 行含 allowedActions |
| 授予使用资格 | `POST /asset/access-grants` | deviceId,userId,validFrom,validTo,reason,idempotencyKey | grantId,status |
| 撤销使用资格 | `POST /asset/access-grants/{id}/revoke` | reason,version,idempotencyKey | status |

规则（服务端强制，页面只做展示）：

1. **统一可用性服务**：`IAssetAvailabilityService.requireAvailable(deviceId,start,end,kind,excludedSourceId)` 是预约/使用/借用唯一的冲突与可用性判据；调用方必须已 `select ... for update` 锁设备行。判据 = 生命周期 ∧ 保管接收 ∧ 服务状态（按 kind 分档）∧ 开放策略/准入资格 ∧ 时间占用。`MAINTENANCE/CARE/TRANSFER/DISPOSAL` 走同一服务但按动作分档放行（维修可对 FAULT/STOPPED，处置允许故障但要求无未还借用），P6—P9 直接调用。
2. **开放策略**（`asset_device.open_scope`）：`LAB` 有效实验室成员关系（`asset_lab_member` 有效期内，或设备保管人，或该室负责人）；`COLLEGE` 设备所属学院归属（`sys_dept` 向上命中 `asset_college`）；`UNIVERSITY` 全校在职师生；`RESTRICTED` 需 `asset_device_access_grant` 有效授权，仅设备所属实验室负责人可授予/撤销。**资格不附带任何台账管理或审批能力**：审批仍要 `RESERVATION_APPROVE/LOAN_APPROVE` + 该实验室范围 + 非本人单据。
3. **时间区间半开 `[start,end)`**：冲突条件 `existing.plan_start < end AND existing.plan_end > start`；相邻（结束=下一个开始）不冲突。占用只有 `ACTIVE` 才参与冲突；`physical=1`（借出/使用/维修/调拨/处置）一旦 ACTIVE 即无条件独占，与时间窗无关。逾期不释放：`plan_end` 已过的 ACTIVE 借出占用继续挡住新使用，`overdue` 只是计算属性。
4. **占用生命周期**：预约批准建 ACTIVE 占用、取消/拒绝/完成释放；使用开始复用预约占用（同一 `occupancy_id`）或新建，结束释放；借出在**批准**时建占用并保持到实物接收核验，归还申请不释放。并发由「设备行锁 + `(device_id,source_type,source_id,release_seq)` 唯一键」双重兜底，失败整体回滚。
5. **双人确认与职责分离**：交出人写 `handover_by_user_id`，借用人本人（或经授权的代领人）`receive` 才转 `BORROWED`；`handover_by_user_id ≠ recipient_user_id`，他人 403 `ASSET_CUSTODY_WRONG_RECEIVER`。归还只能借用人本人申请；`return_receiver_user_id` 由服务端取设备所属实验室负责人，且必须 ≠ 借用人；核验只能该人执行。admin 无业务能力、不能绕过指派。
6. **损坏缺件进待处理**：`RETURN_EXCEPTION` 记录责任人与后续维修单关联，设备 `service_status=FAULT`，可用性服务据此阻断新使用，不得直接回 READY；只有后续维修/处置流程（P6/P9）能重算。
7. **幂等/版本**：所有写命令带 `idempotencyKey`（同用户同动作同键同参返回原结果，不同参 409 `ASSET_COMMAND_KEY_REUSED`），有状态机的带 `version` 条件更新；**新写接口不挂 `@RepeatSubmit`**（它会挡住同键幂等重放）。
8. 统一错误码沿用 §0.2，另加 `ASSET_OCCUPIED`（时段/实物被占）、`ASSET_QUALIFICATION_MISSING`（开放策略/准入不满足）、`ASSET_SELF_REVIEW`（申请人自审）、`ASSET_CUSTODY_WRONG_RECEIVER`（非本人接收）、`ASSET_RETURN_NOT_RECEIVED`（未被实际接收人确认）、`ASSET_LOAN_OVERDUE`（逾期不续借）。

### P5 补充契约（A19 跨院/校外借用，2026-12-09 实施时固定，后续阶段不得凭记忆改名）

迁移：`073_aredesign_a19_loan_scope.sql`（+rollback）、`074_aredesign_a19_menu_perms.sql`（+rollback）。**不新建第二套借还流程**：仍挂在 `asset_loan` / `asset_device_occupancy` / `asset_use_event` / `asset_approval_instance` 上。

```text
asset_loan.borrow_scope        INTERNAL_SAME_COLLEGE / INTERNAL_CROSS_COLLEGE / EXTERNAL（服务端判定，前端不可传）
asset_loan.borrower_kind       INTERNAL / EXTERNAL（校外不建 sys_user，borrower_user_id=校内经办）
担保                            sponsor_user_id + sponsor_confirmed_at；只有担保人本人能确认，申请人代确认 403
审批路由                        asset_approval_instance(business_type=LOAN)
                                同院 [FROM_LAB]；跨院 [FROM_LAB, FROM_COLLEGE]；校外 [FROM_LAB, FROM_COLLEGE, SCHOOL]
状态机扩展                      SPONSOR_PENDING（校外待担保）→ SUBMITTED → PENDING_COLLEGE → PENDING_SCHOOL → APPROVED
                                APPROVED 才建 LOAN 占用；PENDING_* 不占；任一节点 REJECT → REJECTED
校外交接                        externalReceiverName/receiptType/receiptNo 必填；operator_user_id=当前登录人；
                                recipient_user_id=NULL；直接 BORROWED；不生成 receive，不伪造校外登录
续借                            asset_loan_extension.route_stage：LAB → COLLEGE → SCHOOL → APPROVED/REJECTED
                                只有最后一级 APPROVE 才改 expected_return_time
策略                            asset_loan_scope_policy(EXTERNAL, enabled=0)；关闭只拦新建，不影响已存在校外单
附件                            asset_loan_document（LOAN_SPONSORSHIP/LOAN_EXTERNAL_PROOF/LOAN_RECEIPT）
                                参与人可读（404 不泄露存在性），响应不含 storagePath
环境探针                        asset_env_probe（平台 Worker 数据源绑定自证；不进业务指纹）
```

历史行：`borrow_scope` 按 `borrower_department_id <> asset_device.department_id` 回填跨院（只执行一次、幂等）；
历史 `SUBMITTED` 单不补编审批实例，首次 `decide` 时惰性建实例、节点从 `FROM_LAB` 起。

接口：`GET /asset/loans`（+borrowScope/borrowerKind 筛选）、`GET /asset/loans/{id}`（+approval/sponsor/external/receipt/documents）、
`POST /asset/loans`（+校外字段/sponsorUserId）、`POST /asset/loans/{id}/sponsor-confirm`、`POST /asset/loans/{id}/approve`（按当前节点）、
`POST /asset/loans/{id}/handover`（+签收依据）、`POST /asset/loans/{id}/extensions`/`/extensions/{eid}/decision`（按 route_stage）、
`GET|POST /asset/loans/policy/external`、`GET|POST /asset/loans/{id}/documents*`。错误码新增
`ASSET_EXTERNAL_LOAN_DISABLED` / `ASSET_EXTERNAL_INFO_MISSING` / `ASSET_SPONSOR_INVALID` / `ASSET_SPONSOR_NOT_CONFIRMED` /
`ASSET_APPROVAL_NODE_MISMATCH` / `ASSET_APPROVAL_ORDER_VIOLATION` / `ASSET_SCOPE_POLICY_FORBIDDEN` / `ASSET_APPROVAL_ENTRY_MISMATCH`。

## P6：报修、费用审批、返工、保养和校准

**修改：** `AssetMaintenanceServiceImpl.java`、`AssetMaintenancePlanServiceImpl.java`、`AssetCalibrationServiceImpl.java`、对应 Controller/Mapper/XML/domain；`FE/src/views/maintenance/order/{index,detail}.vue`、`acceptance/index.vue`、`record/index.vue`、`plan/index.vue`、`calibration/index.vue`；`FE/src/api/asset/{maintenance,plan,calibration}.js`；可用性服务。

**创建：** 维修费用批准/变更 DTO 与审批 handler；`VT/test_maintenance.py`。SQL 扩展现有维修、执行和校准表，必要新增 `asset_maintenance_budget_version`，复用 P2 任务/额度服务，不另写一套“费用确认按钮”。

**接口：** 维修动作 `report/triage/submit-budget/assign/start/submit-completion/accept/rework/propose-disposal`；内部状态 `PENDING/DIAGNOSING/WAIT_BUDGET/WAIT_ASSIGN/IN_PROGRESS/WAIT_ACCEPTANCE/REWORK/COMPLETED/UNREPAIRABLE/CANCELLED`，保留旧状态兼容映射。`accept` 的操作者由指派和服务端身份确定。校准/保养的完成接口不得直接接 targetStatus 或下次有效日期来跳过复核。

- [x] 建检查：`test_borrowed_device_can_report_fault_without_losing_custody`、`test_assigned_technician_only`、`test_paid_repair_requires_budget_approval_and_delta_change`、`test_executor_cannot_accept_own_repair`、`test_failed_acceptance_returns_to_rework`、`test_unrepairable_only_proposes_disposal`、`test_expired_calibration_blocks_new_use`。覆盖 A20—A22/A34/A35。
- [x] 清除旧“有借用不可报修”的前置条件；登记故障即阻断新使用，当前借用保持真实责任并安排实物交接或现场维修记录。
- [x] 实现初诊、保内/内部/外修、预算和增额重批；无费用安排仍需合法负责人确认；费用和执行范围不由维修人任意扩张。
- [x] 完成记录、独立验收和返工；验收合格后调用统一可用性重新求状态，不无条件写 IN_USE。无法修复只形成处置建议。
- [x] 计划产生执行任务、证据和独立复核；校准有效期来自已确认记录，过期任务/定时器不能伪造证书或结束借用。
- [x] 运行 `test_maintenance.py`，页面走一次“借出报修→交接维修→退回返工→独立验收”，再走保养/校准正反例；构建并提交。

**门槛：** 报修不丢失实物责任，预算可追溯，维修/保养/校准都能独立复核；旧维修完结直改报废或随意恢复可用已封。

### P6 契约（2026-12-07 实施时固定，后续阶段不得凭记忆改名）

迁移：`057_aredesign_p6_maintenance.sql`（含回滚）、`058_aredesign_p6_menu_perms.sql`（含回滚）。

```text
维修工单 asset_maintenance_order.maintenance_status
  PENDING → DIAGNOSING → WAIT_BUDGET → WAIT_ASSIGN → ASSIGNED → IN_PROGRESS
          → WAIT_ACCEPTANCE → COMPLETED
          WAIT_ACCEPTANCE → REWORK → IN_PROGRESS（返工，acceptance_round+1）
          WAIT_ACCEPTANCE → UNREPAIRABLE（只形成处置建议，不改资产生命周期）
  PENDING/DIAGNOSING/WAIT_* → CANCELLED（实验室负责人；faultCleared=true 才解除本次故障限制）
  旧状态兼容：PROCESSING→IN_PROGRESS、ACCEPTANCE→WAIT_ACCEPTANCE（057 回填）
费用 asset_maintenance_budget_version.status
  SUBMITTED → COLLEGE_APPROVED → APPROVED ；SUBMITTED → REJECTED ；旧版本 → SUPERSEDED
  规则：estimated_cost=0 → 不需要费用审批（triage 直接进 WAIT_ASSIGN）；
        0<金额<100000 → 学院审批人一级批准；
        ≥100000.00 或超过上一次批准金额 → 学院 + 校级两级批准（school_required=1）
保养任务 asset_maintenance_task.status
  PENDING/ASSIGNED → IN_PROGRESS → WAIT_REVIEW → COMPLETED ；WAIT_REVIEW → REWORK → IN_PROGRESS
  唯一键 (plan_id, due_date)：同一周期只能生成一条任务，重复生成返回原任务（不产生第二行）
校准记录 asset_calibration_record.review_status
  SUBMITTED → APPROVED / REWORK ；只有 APPROVED 才更新 plan 的下次到期日与设备有效期
设备限制 asset_device_restriction（新表，按来源分别保留与解除）
  source_type：MAINTENANCE / CALIBRATION / SAFETY / INVENTORY / LOAN_EXCEPTION / MANUAL_STOP
  active_marker：0=有效；解除时写自身 restriction_id（唯一键兜「同一来源最多一条有效」）
  service_status 只是投影：有未结限制时不允许回到 READY
```

| 动作 | 方法/路径 | 请求要点 | 响应 `data` |
|---|---|---|---|
| 工单列表 | `GET /asset/maintenance/orders` | `status,deviceId,mine,pending` | 行含 allowedActions/nextOwner/currentStatus |
| 工单详情 | `GET /asset/maintenance/orders/{id}` | — | order/device/restrictions[]/budgetVersions[]/executions[]/timeline[]/allowedActions/nextOwner/version |
| 报修 | `POST /asset/maintenance/orders` | deviceId,faultLevel,faultDescription,contactNote,idempotencyKey | orderId,status,restrictionId,custodyHolderUserId |
| 初诊受理 | `POST /asset/maintenance/orders/{id}/triage` | repairMode,diagnosis,estimatedCost,assigneeUserId,physicalHandover,planNote,version,idempotencyKey | status,budgetStatus |
| 费用变更 | `POST /asset/maintenance/orders/{id}/budget/change` | estimatedCost,reason,version,idempotencyKey | budgetId,budgetVersionNo,status |
| 费用批准 | `POST /asset/maintenance/orders/{id}/budget/decide` | decision=APPROVE/REJECT,comment,version,idempotencyKey | budgetId,status,approvedCost |
| 指派 | `POST /asset/maintenance/orders/{id}/assign` | assigneeUserId,physicalHandover,note,version,idempotencyKey | status,assignedUserId |
| 开始维修 | `POST /asset/maintenance/orders/{id}/start` | physicalHandover,startNote,version,idempotencyKey | status,occupancyId,serviceStatus |
| 提交完成 | `POST /asset/maintenance/orders/{id}/submit-completion` | repairMeasures,partsUsed,laborHours,actualCost,resolution=REPAIRED/UNREPAIRABLE,evidenceNote,version,idempotencyKey | status |
| 独立验收 | `POST /asset/maintenance/orders/{id}/accept` | decision=PASS/REWORK,comment,version,idempotencyKey | status,acceptanceRound,restrictionReleased,serviceStatus |
| 处置建议 | `POST /asset/maintenance/orders/{id}/propose-disposal` | reason,version,idempotencyKey | status,proposalNote |
| 取消 | `POST /asset/maintenance/orders/{id}/cancel` | reason,faultCleared,version,idempotencyKey | status,restrictionReleased |
| 保养任务列表 | `GET /asset/maintenance/tasks` | `status,planId,deviceId,mine` | 行含 allowedActions/nextOwner |
| 生成任务 | `POST /asset/maintenance-plans/{id}/tasks` | dueDate?,idempotencyKey | taskId,status,existing |
| 开始保养 | `POST /asset/maintenance/tasks/{id}/start` | version,idempotencyKey | status,occupancyId |
| 提交记录 | `POST /asset/maintenance/tasks/{id}/submit` | result,cost,evidenceNote,version,idempotencyKey | status,executionId |
| 独立复核 | `POST /asset/maintenance/tasks/{id}/review` | decision=PASS/REWORK,comment,version,idempotencyKey | status,nextDueDate |
| 校准记录 | `POST /asset/calibrations/{planId}/records` | calibratedAt,result,certificateNo,certificateDocumentId,organization,cost,validUntil,remark,idempotencyKey | recordId,reviewStatus,validUntil |
| 校准复核 | `POST /asset/calibrations/records/{recordId}/review` | decision=APPROVE/REWORK,comment,version,idempotencyKey | reviewStatus,deviceCalibrationValidUntil,restrictionActive |

规则（服务端强制）：

1. **报修不改变实物责任**：任何有合法使用/保管/借用关系的账号都能报修（**取消旧「设备必须 IN_USE 且无借用」的前置条件**）。
   报修只登记限制（`device_restriction`，来源 MAINTENANCE、代码 FAULT_REPORTED）并阻断新预约/新借出/新使用；
   不写 device_status、不结束借用、不释放占用、不伪造归还。同一设备同时只允许一张未结工单（重复报修 409 并给出现有单号）。
2. **执行与验收分离**：`start`/`submit-completion` 只能由**当前指派人**执行（他人 403 `ASSET_NOT_ASSIGNEE`）；
   `accept` 需要 `MAINTENANCE_ACCEPT` + 设备实验室/学院范围，且 **验收人 ≠ 指派人 ≠ 交单人 ≠ 报修人**，否则 403 `ASSET_SELF_REVIEW`。
3. **费用可追溯**：有费用必须先有批准版本才能 `start`；实际费用超过批准金额时 `submit-completion` 拒绝（409 `ASSET_BUDGET_EXCEEDED`），
   必须先走 `budget/change` 重批；金额门槛 100000.00 元触发校级批准。维修人不能自行扩大费用或执行范围。
4. **实物与占用**：`physicalHandover=true` 时 `start` 先 `requireInHand`（设备必须已经回到保管方），再建 `MAINTENANCE` 实物占用；
   `false`（现场维修）不建实物占用，只保留故障限制。验收 PASS 释放本次维修占用与本次维修限制，
   随后 `recomputeServiceStatus` 按**其余未结限制**重算 —— 校准/安全/盘点限制不会被维修验收顺手清掉。
5. **无法修复**：`resolution=UNREPAIRABLE` 只能形成处置建议（工单 UNREPAIRABLE + 处置建议记录），不得改生命周期、不得直接报废。
6. **保养**：计划 → 生成任务（唯一键 plan_id+due_date）→ 被指派人执行 → 提交执行记录 → 独立复核；
   只有复核 PASS 才更新计划的下次到期日（人工改日期不能绕过复核）。计划与执行记录、复核结论分表存放。
7. **校准**：记录包含机构、证书、有效期、结果、执行人、附件；提交后是 SUBMITTED，复核 APPROVE 才生效。
   设备 `calibration_required=1` 时，`calibration_valid_until` 为空或已过期即阻断新预约/借出/使用（`ASSET_CALIBRATION_EXPIRED`）；
   复核 PASS 才写有效期并解除 CALIBRATION 限制；复核 FAIL 建立限制（CALIBRATION_FAILED），不能通过改日期绕过。
8. **旧入口**：`POST /asset/maintenance/{id}/start|submit-acceptance|return-to-process|complete|cancel` 与
   `POST /asset/calibrations/{planId}/calibrate`、`POST /asset/maintenance-plans/{planId}/execute` 全部**接进新流程**
   （参数不足时报明确 400/409，不再走 `AssetLegacyGate` 的硬封堵）；`AssetLegacyGate.maintenanceComplete/maintenanceAccept` 移除。
9. **幂等/版本**：写命令带 `idempotencyKey`（`CommandReceipts`），状态机命令带 `version`；新写接口不挂 `@RepeatSubmit`。
10. 新增错误码：`ASSET_NOT_ASSIGNEE`（非当前指派人）、`ASSET_BUDGET_REQUIRED`（未批准费用就开工）、
    `ASSET_TASK_EXISTS`（同周期任务已存在）、`ASSET_CALIBRATION_EXPIRED`（校准过期/不合格阻断）、
    `ASSET_RESTRICTED`（存在未结限制，按来源列出）。

## P7：同室保管变更和跨实验室/学院调拨

**修改：** P4 `AssetCustodyChangeServiceImpl`、既有 `AssetDeviceTransferServiceImpl.java`、`AssetDeviceCustodyServiceImpl.java`、对应 Controller/Mapper/XML/domain；`FE/src/views/asset/custody/index.vue`、`transfer/{index,detail,history}.vue`；`FE/src/api/asset/transfer.js`；`VT/test_transfer.py`。

**SQL：** 既有 transfer 补双方批准/交出/接收、组织快照、version、审批实例和原归属版本，保管历史补来源单据；不另建一份同义“资产流转记录”覆盖历史。

**接口：** `IAssetDeviceTransferService.handover(Long id, Long version, String key): void`、`receive(...)`；调拨 `DRAFT/IN_REVIEW/APPROVED/HANDOVER_PENDING/RECEIVE_PENDING/COMPLETED/REJECTED/CANCELLED`。COMPLETED 更新资产责任与追加保管历史同事务；跨院路由复用 P2。

- [x] 建检查：`test_same_lab_keeper_change_requires_receiver`、`test_cross_college_requires_both_colleges_and_school`、`test_approval_does_not_move_asset_before_receipt`、`test_stale_origin_or_active_loan_blocks_transfer`、`test_old_custody_and_device_edit_cannot_bypass`、`test_outgoing_party_history_without_new_college_access`。覆盖 A23/A24/A33/A35。
- [x] 同室换人/位置按规格交接，单独的文字纠错只允许位置文字、不改变院室/责任人；所有候选受目标实验室/学院范围约束。
- [x] 跨室/跨院按双方+学校条件批准，交出后由新责任人实际接收；检查借用/维修/盘点冻结/预约和旧归属版本，竞争失败无部分变更。
- [x] 旧 history 接口改为基于参与关系和提交时快照读本次交接，不能因设备已调走让历史消失，也不能放开新单位全部档案。
- [x] 运行 `test_transfer.py`、同设备与借出竞争的检查，页面双身份接收；BE/FE 构建并提交。

**门槛：** 没有直接覆盖 lab/keeper 的旁路；审批、实物交出、接收三个时点清楚，旧方权限随生效收缩。

### P7 契约（2026-12-07 实施时固定，后续阶段不得凭记忆改名）

迁移：`059_aredesign_p7_transfer.sql`（含回滚）、`060_aredesign_p7_menu_perms.sql`（含回滚）。

**范围划分（复用而非重写）**

```text
同实验室换保管人 / 换位置 → 继续走 P4 asset_custody_change（学院资产员发起 → 实验室负责人交出 → 本人接收）
                             P7 只补：change_type=KEEPER_CHANGE、位置文字纠错（LOCATION_FIX，非审批）与历史来源单据
跨实验室（同院/跨院）      → asset_device_transfer（本合同），实物动作复用同一套「指定人交出 + 本人接收」判据
同一时刻：一台设备只允许一条在途单据（custody_change.active_marker 唯一 或 transfer 在途唯一键）
交出即进入在途：同室换人的 handover 把 device.custody_status 置 PENDING，接收/退回/取消各自恢复；
           跨室调拨由 TRANSFER 实物占用表达在途，接收/确认收回才释放。两者都不允许「在途却已可用」。
```

**调拨状态机**

```text
DRAFT → IN_REVIEW → APPROVED → HANDOVER_PENDING → COMPLETED
IN_REVIEW → REJECTED（任一节点驳回，归属不变）
DRAFT/IN_REVIEW/APPROVED → CANCELLED（未交出前；取消未结审批任务）
HANDOVER_PENDING → RETURN_PENDING（接收方拒收，设备在途）→ RETURNED（调出方确认收回，归属与限制回到原状）
说明：计划里列出的 RECEIVE_PENDING 合并进 HANDOVER_PENDING —— 交出后到接收前只有一个责任方（接收方），
      多一个空状态会让页面出现两段「待接收」。此合并已在本合同登记，后续阶段按本表实现。
```

**审批节点（服务端路由，前端不可选）**

```text
同学院跨实验室：FROM_LAB（调出实验室负责人） → TO_LAB（调入实验室负责人） → COLLEGE（学院审批人）
跨学院：        FROM_LAB → FROM_COLLEGE → TO_LAB → TO_COLLEGE → SCHOOL（校级审批人）
申请人本身是该节点负责人时，该节点以 SKIPPED 记录（申请即本人同意），其余节点必须真实有人可批；
找不到候选人 → 409 ASSET_REVIEWER_MISSING，单据留在 DRAFT，不落管理员兜底。
复用 asset_approval_instance/task/event（business_type='TRANSFER'，version_id=0）与 P2 的角色+范围+独立性判据；
转派、代理不新增实现。
```

**实物动作判据（服务端强制）**

```text
handover：仅 from_keeper_user_id（申请时快照的实物保管人）本人；为空时仅调出实验室负责人。
          交出前 requireAvailable(TRANSFER) + 无未还借用/维修/保养实物占用 + 无盘点冻结 + 快照未漂移；
          交出成功建 TRANSFER 实物占用（physical=1），设备进入在途，任何新预约/借出/使用被占用挡住。
receive ：仅 to_keeper_user_id 本人。事务内：改 lab_id/department_id/keeper_user_id/location、
          custody_status=RECEIVED、追加 asset_device_custody（source_type=TRANSFER/source_id/source_code）、
          释放 TRANSFER 占用、recomputeServiceStatus、单据 COMPLETED。
拒收/退回：reject-receive 只改状态为 RETURN_PENDING（占用不释放）；confirm-return 由交出方本人确认后才释放占用、
          单据 RETURNED、归属不变。任何时刻都不允许「设备在途但已恢复可用」。
取消/驳回：未交出前终止，释放无占用、不改归属；审批任务置 CANCELLED。
管理员（admin）不持有任何业务岗位，所有审批/交出/接收均不得以其身份通过（403）。
```

| 动作 | 方法/路径 | 请求要点 | 响应 `data` |
|---|---|---|---|
| 列表 | `GET /asset/transfers` | `status,deviceId,mine,pending` | 行含 allowedActions/nextOwner/currentStatus/version |
| 详情 | `GET /asset/transfers/{id}` | — | transfer/device/org 快照/approval(节点进度)/timeline/allowedActions/nextOwner/version/restrictions |
| 创建草稿 | `POST /asset/transfers` | deviceId,toLabId,toKeeperUserId,toLocation,reason,idempotencyKey | transferId,status,version |
| 修改草稿 | `PATCH /asset/transfers/{id}` | 同上 + version | status,version |
| 提交 | `POST /asset/transfers/{id}/submit` | version,idempotencyKey | status,route[],version |
| 审批决定 | `POST /asset/transfers/{id}/decide` | decision=APPROVE/REJECT,comment,version,idempotencyKey | status,nextNode,version |
| 确认交出 | `POST /asset/transfers/{id}/handover` | checklist,note,version,idempotencyKey | status,occupancyId,version |
| 确认接收 | `POST /asset/transfers/{id}/receive` | checklist,note,version,idempotencyKey | status,device{labId,departmentId,keeperUserId,location},version |
| 拒收 | `POST /asset/transfers/{id}/reject-receive` | reason,version,idempotencyKey | status=RETURN_PENDING,version |
| 确认收回 | `POST /asset/transfers/{id}/confirm-return` | note,version,idempotencyKey | status=RETURNED,version |
| 取消 | `POST /asset/transfers/{id}/cancel` | reason,version,idempotencyKey | status=CANCELLED,version |
| 设备历史 | `GET /asset/transfers/device/{deviceId}/history` | — | 按参与关系 + 提交时快照过滤的 transfer/custody 事件 |
| 同室换人 | `POST /asset/custody-changes` | 既有 P4 参数（toKeeperUserId 必须同室） | changeId,status |
| 位置纠错 | `POST /asset/custody-changes/location-fix` | deviceId,toLocation,reason | changeId |

**新错误码**：`ASSET_TRANSFER_STATE`（状态不允许）、`ASSET_TRANSFER_ACTOR`（非当前指定交出/接收人）、
`ASSET_TRANSFER_SNAPSHOT`（原归属/版本漂移）、`ASSET_TRANSFER_INFLIGHT`（已有在途单据）、
`ASSET_REVIEWER_MISSING`（审批人缺失）。

**旧入口**：`POST /asset/transfers/{id}/approve|reject|complete` 不再单级改归属，统一返回 409
`ASSET_WORKFLOW_UPGRADE_REQUIRED` 并指向 submit/decide/handover/receive；设备编辑与保管接口禁止直改 lab/keeper/department。

## P8：盘点基准、复核和差异处理

**修改：** `AssetInventoryServiceImpl.java`、对应 Controller/Mapper/XML/domain；`FE/src/views/asset/inventory/index.vue`、`src/api/asset/inventory.js`；`VT/test_inventory.py`。

**SQL：** 在现有 task/item/discrepancy 表补冻结基准版本、实盘/复核身份与时间、行冻结/释放、差异处理关联单据；盘点前查询现有列再新增，不按文档猜结构。

**接口：** `create-baseline/self-check/verify-line/submit-discrepancy/decide-discrepancy/complete`；差异状态 `OPEN/IN_REVIEW/APPROVED/REJECTED/RESOLVING/RESOLVED`。差异批准只产生具体后续处理资格，不能通用 PATCH 改资产终态；盘亏核销关联 P9 退出链。

- [x] 建检查：`test_inventory_baseline_immutable_and_unchecked_cannot_close`、`test_frozen_item_blocks_transfer_but_not_normal_use`、`test_self_count_cannot_approve_own_discrepancy`、`test_surplus_loss_damage_have_distinct_routes`、`test_new_asset_does_not_rewrite_baseline`。覆盖 A25/A26/A35。
- [x] 形成固定范围/卡片版本快照，完成明细才关闭；行冻结与统一可用性/调拨服务对齐；紧急移动有异常记录并要求复核。
- [x] 自盘、独立复盘、差异证据与审批；盘盈走 P4 补录，位置/责任走 P7，损坏走 P6，盘亏需校级损失认定与财务核销，不能直接删除。
- [x] 运行 `test_inventory.py`、冻结期间的调拨冲突检查，真实页面核对与差异闭环；构建并提交。

**门槛：** 基准不随台账变化悄悄改写；盘点不成为直接修账/报废的通道。P8 盘亏验收到“独立确认差异、关联待办理 LOSS、该行冻结合法释放、差异持续追踪”，任务不能在未解决前冒称全部结束；完整退出核销在 P9 接通并于 P12 补验 A26。其他已可实现差异走完实际闭环，不能为等 P9 卡住整个阶段，也不能把盘亏标成已解决。

### P8 契约（2026-12-08 实施时固定，后续阶段不得凭记忆改名）

迁移：`061_aredesign_p8_inventory.sql`（+rollback）、`062_aredesign_p8_menu_perms.sql`（+rollback）。
演练库 `ry_asset_p8_rehearsal` apply → re-apply → rollback → re-apply 全 exit 0，然后应用 4 个 A 库。

**状态机（服务端强制）**

```text
任务：DRAFT ──create-baseline──> IN_PROGRESS ──complete──> COMPLETED
      DRAFT/IN_PROGRESS ──cancel──> CANCELLED
      complete 前置：每一行 verify_status != PENDING（未复核行不能被跳过）
      任务 COMPLETED ≠ 差异办结：已转 P7/P6/P4/待办理 LOSS 的差异继续以 openDiscrepancyCount 追踪
明细：actual_status ∈ FOUND/MISSING/DAMAGED；verify_status ∈ PENDING/CONFIRMED/DISCREPANCY
差异：OPEN → submit → IN_REVIEW → decide → APPROVED/REJECTED → apply-handling → RESOLVING → resolve → RESOLVED
      LOSS_DISPOSAL 批准后只建待办理 LOSS + INVENTORY_LOSS 限制，P8 不核销、不结清借用占用
```

**基准不可变**

```text
create-baseline 在一个事务里：取该实验室 del_flag='0' 且 device_status<>'SCRAPPED' 且 lifecycle=REGISTERED 的设备
→ 每台写 item（baseline_asset_code/device_name/lab/department/keeper/location/device_status/custody_status/
  lifecycle_status/service_status/open_scope/captured_at）→ 每台登记 INVENTORY_FROZEN（source_type=INVENTORY,
  source_id=task_id）→ 任务 baseline_version=1/task_status=IN_PROGRESS。
baseline_* 只由这一条 SQL 写入，本阶段没有任何 update 会碰它们；基准之后的变动只进
asset_inventory_item_drift（field/label/baseline_value/current_value/detect_stage=SELF_CHECK|VERIFY），
唯一键 (item_id, field_name, detect_stage) 保证每阶段一行，detail 同时给 baseline 与 current。
```

**冻结与统一可用性（与 P5/P6/P7 的协调规则）**

```text
INVENTORY_FROZEN（source INVENTORY / source_id task_id）：只拦「把设备挪走」——
  调拨在**发起**即 409（不让人建一张永远提交不了的草稿），处置（P9）同样要过这条；
  不拦预约/借出/使用/维修/归还，也不改 service_status（READY 仍是 READY）。
INVENTORY_LOSS（source INVENTORY_LOSS / source_id loss_id）：盘亏待处理，拦使用与调拨，service_status=STOPPED。
解除只按来源：complete/cancel 只释放 source_type=INVENTORY AND source_id=task_id 那一批，
维修/校准/安全/盘亏的限制一律不动。
在借/在修/在途：自盘回 businessContext（physical 占用）；此时记 MISSING → 409
  ASSET_INVENTORY_BUSINESS_ACTIVE，必须先核验业务关系（归还/结束维修/接收调拨）再记盘亏。
```

**指派与职责分离**

```text
下达时固定 checker_user_id / verifier_user_id，同一人 → 400；两人各自需具备 INVENTORY_CHECK / INVENTORY_VERIFY。
自盘：actor == checker_user_id，否则 403 ASSET_NOT_ASSIGNEE。
复核：actor == verifier_user_id，否则 403 ASSET_NOT_ASSIGNEE；行级 INVENTORY_SELF_VERIFY 为防御分支
     （任务级指派已保证两人不同，且 P8 不提供改派）。
差异 submit：INVENTORY_DISCREPANCY_SUBMIT + 范围；decide：INVENTORY_APPROVE + 范围，且 actor != 申请人；
     LOSS_DISPOSAL 需校级范围。矩阵里没有角色同时具备 submit 与 approve，所以 ASSET_SELF_APPROVAL 是防御分支。
列表/详情/附件/导出/批量：resolveScope(INVENTORY_READ) + requireInventoryTask，跨范围一律 404。
```

**差异分类与后续衔接（批准只产生「处理资格」，不改资产终态）**

```text
LOCATION  → LOCATION_FIX     衔接 P7：无 custodyChangeId 时由服务端调 location-fix（需 CUSTODY_LOCATION_FIX）；
                              设备无保管人时 handlingRefType=LOCATION_DIRECT
CUSTODIAN → CUSTODY_CHANGE   衔接 P4 同室换人，必须传 custodyChangeId
DAMAGED   → REPAIR           衔接 P6：无 maintenanceOrderId 时由服务端 report（需 MAINTENANCE_REPORT）
SURPLUS   → SURPLUS_REGISTER 查重（asset_code/serial_no 命中 → 409 ASSET_INVENTORY_SURPLUS_DUPLICATE）；
                              批准后必须由学校经办走历史补录，再登记真实 deviceId → LEGACY_DEVICE，禁止直接建资产
MISSING   → LOSS_DISPOSAL    校级批准后建 asset_inventory_pending_loss + INVENTORY_LOSS；↔ MARK_FOUND（找回后撤销待办理）
resolve 校验下游真实完成：CUSTODY_CHANGE 需 COMPLETED；MAINTENANCE 需 COMPLETED；PENDING_LOSS 一律 409（P9 办结）
```

| 动作 | 方法/路径 | 请求要点 | 响应 `data` |
|---|---|---|---|
| 列表 | `GET /asset/inventory/tasks` | `status,labId,mine` | 行含 totalCount/checkedCount/verifiedCount/openDiscrepancyCount/pendingLossCount/version/allowedActions |
| 建任务 | `POST /asset/inventory/tasks` | labId,taskName,plannedDate,remark,checkerUserId,verifierUserId,idempotencyKey | taskId,taskCode,taskStatus=DRAFT,version |
| 详情 | `GET /asset/inventory/tasks/{id}` | — | task/items（baseline+current+drifts+businessContext）/discrepancies/pendingLosses/evidence/timeline/allowedActions/nextOwner/version |
| 下达基准 | `POST .../create-baseline` | version,idempotencyKey | taskStatus,baselineVersion,totalCount,frozenCount,version |
| 自盘 | `POST .../items/{itemId}/self-check` | actualStatus,actualLocation,actualKeeperUserId,note,version,idempotencyKey | itemId,actualStatus,drifts[],taskVersion |
| 批量自盘 | `POST .../batch-self-check` | items[],version,idempotencyKey | applied[],taskVersion |
| 复核 | `POST .../items/{itemId}/verify-line` | decision=CONFIRM\|DISCREPANCY,actualStatus,note,version,idempotencyKey | itemId,verifyStatus,discrepancyId,taskVersion |
| 完成 | `POST .../complete` | note,version,idempotencyKey | taskStatus,releasedFreezeCount,keptLossCount,openDiscrepancyCount,version |
| 取消 | `POST .../cancel` | reason,version,idempotencyKey | taskStatus,releasedFreezeCount,version |
| 盘盈登记 | `POST .../surplus` | assetCode,deviceName,model,serialNo,location,note,version,idempotencyKey | discrepancyId,status |
| 导出 | `GET .../export` | — | text/csv（基准/实测/复核/差异/责任方 19 列） |
| 附件 | `POST .../evidence`、`GET /evidence/{id}/download` | multipart file（png/jpg/jpeg/pdf ≤10MB） | evidenceId/文件流（先校验任务范围） |
| 差异 | `GET /discrepancies`、`GET /discrepancies/{id}` | status,taskId,type | 行含 discrepancyType/status/resolution/applicant/approver/handlingRef/ownerHint/open/allowedActions |
| 提交差异 | `POST /discrepancies/{id}/submit` | resolution,basis,note,version,idempotencyKey | status=IN_REVIEW,version |
| 审批差异 | `POST /discrepancies/{id}/decide` | decision=APPROVE\|REJECT,comment,version,idempotencyKey | status,nextAction,version |
| 衔接后续 | `POST /discrepancies/{id}/apply-handling` | toLocation/custodyChangeId/maintenanceOrderId/deviceId,note,version,idempotencyKey | status=RESOLVING,handlingRefType/Id/Code,version |
| 办结 | `POST /discrepancies/{id}/resolve` | note,version,idempotencyKey | status=RESOLVED,version |

**新错误码**：`ASSET_INVENTORY_UNVERIFIED`、`ASSET_INVENTORY_SELF_VERIFY`（防御分支）、
`ASSET_INVENTORY_BUSINESS_ACTIVE`、`ASSET_INVENTORY_SURPLUS_DUPLICATE`、`ASSET_INVENTORY_STATE`；
复用 `ASSET_NOT_ASSIGNEE` / `ASSET_SELF_APPROVAL`（防御分支）/ `ASSET_RESTRICTED` / `ASSET_VERSION_CONFLICT` /
`ASSET_STATE_CONFLICT` / `ASSET_FORBIDDEN` / `ASSET_NOT_FOUND` / `ASSET_COMMAND_KEY_REUSED`。

**命令版本语义**：item 命令的 `version` = 该行 `items[].version`；`create-baseline/complete/cancel` = `task.version`。
自盘成功会复位 `verify_status=PENDING`（重数等于撤回上次复核，必须重新复核）。
所有写接口不挂 `@RepeatSubmit`；同键重放返回原结果，同键不同参 409 `ASSET_COMMAND_KEY_REUSED`。

**旧入口**：`POST /tasks/{id}/items/{itemId}`（旧核对）、`/discrepancies/{id}/apply`、`/discrepancies/{id}/approve`
统一 409 `ASSET_WORKFLOW_UPGRADE_REQUIRED` 并指向新路径；设备状态不再由盘点接口直接改写。


## P9：停止使用、处置、实物退出和财务核销

**修改：** `AssetDeviceServiceImpl.java`、`AssetDeviceScrapServiceImpl.java`、对应 Controller/Mapper/XML/domain；P4 财务记录服务；`FE/src/views/asset/scrap/index.vue`、`asset/device/{index,detail}.vue`、`src/api/asset/scrap.js`；`VT/test_disposal.py`。

**SQL：** 原 scrap 扩展鉴定/方案、学院/学校审批、实物处置和财务核销独立字段或明细；新 `asset_disposal_handover` 记录实物退出证据，核销用 finance_record 关联。loan 补 loss_disposal_id、liability_status/说明/外部凭证引用；必要新增按来源保留的 `asset_device_hold` 存普通停用及其关闭依据，风险来源本身仍以工单/隐患/校准记录为准。保留旧报废记录，缺少依据列待核，不自动填确认人。

**接口：** `stop-use/resume-use` 是有理由的技术状态动作：前者限本实验室负责人/本学院资产管理员，后者限有有效责任范围的实验室负责人，不能解除未结安全/故障/校准阻断。处置 `submit/appraise/approve/handover/confirm-writeoff/cancel-request`，正式批准用 P2 task decision。处置单 `DRAFT/IN_REVIEW/APPROVED/PHYSICAL_EXITED/LOSS_CONFIRMED/WRITTEN_OFF/CANCEL_PENDING/CANCELLED/REJECTED`；WRITTEN_OFF 对应资产 RETIRED，其他已批准阶段对应 DISPOSAL_PENDING。SCRAP 核销要求 PHYSICAL_EXITED，LOSS 核销要求 LOSS_CONFIRMED，无借用的盘亏也在学校损失认定后进入 LOSS_CONFIRMED。增加内部 `IAssetLoanService.closeByApprovedLoss(Long loanId, Long disposalId, Long version, String key): void`：由最终学校 LOSS 批准事务调用，校验已批准的同设备损失认定和独立职责后终结实物占有，不能直接开放成任意用户改状态接口。借用赔偿责任另存 `NOT_APPLICABLE/OPEN/RESOLVED`，不因 CLOSED_LOSS/核销自动 RESOLVED。

- [x] 建检查：`test_stop_is_not_retire_and_resume_only_clears_ordinary_hold`、`test_scrap_full_chain_and_writeoff`、`test_scrap_requires_exit_and_school_approval`、`test_loss_from_pending_inventory_keeps_limit_until_writeoff`、`test_loss_on_borrowed_device_closes_loan_without_fake_return`、`test_self_approval_blocked_for_real_multi_role_account`、`test_scope_and_role_violations_are_rejected`、`test_cancel_reject_and_terminal_edits_are_bounded`、`test_concurrent_writeoff_and_repeated_confirmation_single_effect`、`test_repeated_submit_and_create_are_idempotent`（10 条）。覆盖 A20/A26—A28/A33/A35。
- [x] 彻底替换 `deactivateAssetDevice` 的“直接 SCRAPPED”语义；旧 status/deactivate 路由作为受控停止使用别名或明确拒绝，不能再触发报废。
- [x] 正式处置由鉴定与各级批准驱动，执行前清理前序责任；分别记录实物交接和财务核销，顺序校验，保留凭证和所有资产历史。
- [x] 盘亏用合法损失认定链进入同一退出/核销服务，不把不存在的实物伪造为已交给回收人；处置方式明确 `SCRAP/LOSS`，LOSS 用获批损失事实代替实物回收凭证，仍独立财务核销。借出后遗失经学校 LOSS 批准原子终结关联借用占有为 CLOSED_LOSS、保持赔偿责任状态，重复调用不释放其他占用；未批准不能终结，普通 SCRAP 仍禁止未还。回填 P8 差异与任务的实际完成状态并补验 A26。
- [x] 运行 `test_disposal.py`，页面走完整处置并用非财务身份验证核销失败；构建、提交。

**门槛：** 停用可正确恢复但不可绕开风险；批准、物理退出和财务核销均有独立真实证据，旧直改 SCRAPPED 被封。

### P9 契约（2026-12-08 实施时固定，后续阶段不得凭记忆改名）

迁移：`063_aredesign_p9_disposal.sql`（+rollback）、`064_aredesign_p9_menu_perms.sql`（+rollback）。
演练库 `ry_asset_p9_rehearsal` apply → re-apply → rollback → re-apply 全 exit 0，然后应用 4 个 A 库。

**P8 → P9 的衔接（不可违反）**

```text
asset_inventory_pending_loss.status = PENDING_LOSS 是「待办理损失认定」的**来源**，不是已批准损失。
P9 只能由 LOSS 处置单的校级批准把它推进到 LOSS_CONFIRMED，再由财务核销推进到 WRITTEN_OFF；
迁移、创建处置单、学院批准都不得改这个状态，更不得把 PENDING_LOSS 直接改名 LOSS_CONFIRMED。
P8 已登记的 INVENTORY_LOSS 限制在 LOSS_CONFIRMED 之后仍保留，核销完成才按来源释放。
```

**普通停用 / 恢复（与处置彻底分开）**

```text
asset_device_hold（source=STOP_USE，唯一键 (device_id, active_marker)，0=有效）只表示普通停用。
stop-use：该设备实验室负责人 / 本学院资产管理员 / 有范围的检查员；必须填原因；写 hold + 事件 + 重算 service_status=STOPPED。
resume-use：**只限该实验室现任负责人**（其他人一律 403 ASSET_NOT_ASSIGNEE/ASSET_FORBIDDEN），
  只释放普通 hold（active_marker=hold_id），维修/安全/校准/盘亏/借用异常等限制一条都不动；
  释放后按未结来源重算：还有别的限制就仍是 STOPPED/FAULT，不能直接 READY。
停用 != 报废：不写 lifecycle_status，不建处置单，不进 SCRAPPED；处置也不能靠改 hold 绕过审批。
```

**处置单状态机（服务端强制）**

```text
DRAFT ──appraise──> DRAFT（记录鉴定依据/结论/残值，鉴定人=当前指派且≠发起人）
DRAFT ──submit（需已鉴定）──> IN_REVIEW
DRAFT ──cancel（发起人）──> CANCELLED
IN_REVIEW ──decide“approve”（还有后续节点）──> IN_REVIEW
IN_REVIEW ──decide“approve”（最后 SCHOOL 节点）──> APPROVED（SCRAP）/ LOSS_CONFIRMED（LOSS）
IN_REVIEW ──decide“reject”──> REJECTED
APPROVED ──handover（学校经办，设备在手上）──> APPROVED + handover=PENDING（实物已交出，待独立确认）
PHYSICAL_EXITED 只能由 ──confirm-exit（非交出人，独立确认）──> 得到
APPROVED ──cancel-request（未交出，发起人/提交人）──> CANCEL_PENDING
CANCEL_PENDING ──cancel-decide（校级审批人）──> CANCELLED / 回到 APPROVED
PHYSICAL_EXITED（SCRAP）或 LOSS_CONFIRMED（LOSS）──confirm-writeoff（财务）──> WRITTEN_OFF
LOSS 不生成任何 handover 行；SCRAP 的核销前置必须是 PHYSICAL_EXITED 且 handover=CONFIRMED。
WRITTEN_OFF ↔ asset_device.lifecycle_status=RETIRED、device_status=SCRAPPED（兼容投影）、service_status=STOPPED。
APPROVED/LOSS_CONFIRMED/PHYSICAL_EXITED 期间 lifecycle_status=DISPOSAL_PENDING（统一可用性阻断新使用）。
```

**前置责任与实物在手的判定**

```text
create/submit/appraise/approval 每个时点重新校验，不只看提交那一刻：
  生命周期 REGISTERED；无在途调拨；无未结维修（SCRAP 与 LOSS 都不许带着维修单退出）；
  无 INVENTORY_FROZEN（盘点冻结期间不许处置）；无该设备其他有效处置单（唯一键兜底）。
SCRAP：必须已经实物在手 —— requireInHand 拒绝任何未结借用/维修/保养/调拨实物占用。
LOSS：只允许「本单关联的那一笔借用」继续存在（source_type=LOAN/source_id=loan_id 且设备一致）；
  其他实物占用（维修/调拨/别笔借用）一律 409。盘亏来源（source_type=INVENTORY）不许伪造实物交接。
审批最后由 SCHOOL 节点在同一事务内再校验一次；期间被借出/进维修/被冻结 → 409，不许带病核销。
```

**职责分离与当前指派**

```text
创建时固定 applicant_user_id（发起/建议人）与 appraiser_user_id（鉴定人，≠发起人，需 DISPOSAL_APPRAISE + 设备范围）；
appraise 只认 appraiser_user_id 本人；submit 由发起人或本实验室负责人/本学院资产员完成，并记录 submitted_by_user_id。
审批节点固定 COLLEGE → SCHOOL（策略 DISPOSAL_DEFAULT_V1；缺 SCHOOL 节点即拒绝提交，不存在免校级）。
审批人不得等于 applicant_user_id 或 submitted_by_user_id（含多角色账号：同一个人换角色也不能自批）。
COLLEGE：asset_college_approver + 该学院范围；SCHOOL：asset_school_approver + SCHOOL 范围；admin 无任何节点。
核销只认 asset_finance + SCHOOL 范围 + DISPOSAL_WRITEOFF；其他岗位（含学校资产经办/审批人）一律 403。
```

**校外凭证与金额**

```text
confirm-writeoff 记录 amount（0 ≤ amount ≤ 资产原值）、voucherNo、occurredAt、note，写 finance_record(kind=WRITEOFF,status=CONFIRMED,
disposal_id)，凭证号同种类唯一；只记录/确认金额与凭证，不对接银行或财政。
核销不改资产原值、不删任何审批/交接/证据/历史；台账、来源链、责任与证据全部保留。
```

**取消/驳回/重复**

```text
DRAFT 可取消；IN_REVIEW 只能走审批驳回，不提供撤回；APPROVED 且未交出可 cancel-request → 校级 cancel-decide；
已交出（handover 存在）/PHYSICAL_EXITED/LOSS_CONFIRMED/WRITTEN_OFF 的取消一律 409，不允许普通编辑回退。
取消只释放本单造成的限制/状态（lifecycle 回 REGISTERED），不动维修/安全/校准/盘亏等其他来源。
所有写动作带 version + idempotencyKey；同键同参返回原结果，同键不同参 409 ASSET_COMMAND_KEY_REUSED；
同一设备并发建单由 (device_id, active_marker) 唯一键兜底；重复核销/重复 closeByApprovedLoss 不重复结清。
```

| 动作 | 方法/路径 | 请求要点 | 响应 `data` |
|---|---|---|---|
| 列表 | `GET /asset/disposals` | `status,mode,deviceId,mine` | 行含 disposalCode/mode/status/applicant/appraiser/currentNode/asset/version/allowedActions |
| 详情 | `GET /asset/disposals/{id}` | — | disposal/device/approval(tasks+events)/handover/financeRecord/pendingLoss/loan/events/allowedActions/nextOwner/version |
| 创建 | `POST /asset/disposals` | deviceId,mode,reason,sourceType,sourceId,appraiserUserId,applicantNote,idempotencyKey | disposalId,disposalCode,status=DRAFT,version |
| 改草稿 | `PUT /asset/disposals/{id}` | reason,sourceType,sourceId,appraiserUserId,applicantNote,version,idempotencyKey | status,version |
| 鉴定 | `POST /asset/disposals/{id}/appraise` | appraisalBasis,appraisalConclusion,residualAmount,liabilityBasis,version,idempotencyKey | status,appraisalAt,version |
| 提交 | `POST /asset/disposals/{id}/submit` | comment,version,idempotencyKey | status=IN_REVIEW,route,currentNodeCode,approvalInstanceId,version |
| 审批 | `POST /asset/disposals/{id}/decide` | decision=APPROVE\|REJECT,comment,version,idempotencyKey | status,nextNode,version |
| 实物交出 | `POST /asset/disposals/{id}/handover` | method（RECYCLE/TRANSFER/SALE/DESTROY/OTHER）,receiverName,receiverType（UNIT/PERSON，页面分类 RECYCLER/ASSET_LIB/COLLEGE/OTHER 也接受）,receiverContact,quantity,residualAmount,voucherNo,evidenceNote,version,idempotencyKey | status,handoverId,handoverStatus=PENDING,version |
| 独立确认退出 | `POST /asset/disposals/{id}/confirm-exit` | note,version,idempotencyKey | status=PHYSICAL_EXITED,handoverStatus=CONFIRMED,version |
| 财务核销 | `POST /asset/disposals/{id}/confirm-writeoff` | amount,voucherNo,occurredAt,note,version,idempotencyKey | status=WRITTEN_OFF,recordId,lifecycleStatus=RETIRED,version |
| 取消草稿 | `POST /asset/disposals/{id}/cancel` | reason,version,idempotencyKey | status=CANCELLED,version |
| 申请撤销 | `POST /asset/disposals/{id}/cancel-request` | reason,version,idempotencyKey | status=CANCEL_PENDING,version |
| 撤销决定 | `POST /asset/disposals/{id}/cancel-decide` | decision=APPROVE\|REJECT,comment,version,idempotencyKey | status=CANCELLED\|APPROVED,version |
| 停用 | `POST /asset/devices/{id}/stop-use` | reason,idempotencyKey | holdId,serviceStatus=STOPPED |
| 恢复 | `POST /asset/devices/{id}/resume-use` | holdId,basis,idempotencyKey | holdId,serviceStatus,remainingRestrictions |
| 设备使用控制 | `GET /asset/devices/{id}/use-control` | — | device/holds/restrictions/disposal/availability/allowedActions |
| 借用责任 | `POST /asset/loans/{id}/liability` | status=OPEN\|RESOLVED,note,externalRef,version,idempotencyKey | loanId,liabilityStatus,version |
| 旧报废入口 | `POST /asset/scrap/**` | — | 一律 409 `ASSET_WORKFLOW_UPGRADE_REQUIRED`（列表/详情保留只读） |

**新错误码**：`ASSET_DISPOSAL_STATE`、`ASSET_DISPOSAL_ACTOR`、`ASSET_DISPOSAL_SNAPSHOT`、`ASSET_DISPOSAL_INFLIGHT`、
`ASSET_DISPOSAL_HANDOVER`、`ASSET_DISPOSAL_APPRAISAL_REQUIRED`、`ASSET_HOLD_NOT_FOUND`、`ASSET_HOLD_STATE`；
复用 `ASSET_SELF_APPROVAL` / `ASSET_NOT_ASSIGNEE` / `ASSET_REVIEWER_MISSING` / `ASSET_RESTRICTED` /
`ASSET_OCCUPIED` / `ASSET_INVENTORY_BUSINESS_ACTIVE` / `ASSET_VERSION_CONFLICT` / `ASSET_STATE_CONFLICT`。

**旧入口**：`POST /asset/scrap`、`/asset/scrap/{id}/approve|reject|complete|cancel`、
`/asset/device/deactivate`、`/asset/device/{id}/status` 统一 409 并指向新路径；`asset_device_scrap` 旧行保留只读，不自动补鉴定/审批/核销人。

## P10：设备安全检查、整改与独立复查

**修改：** `AssetSafetyServiceImpl.java`、`AssetSafetyController.java`、`AssetSafetyIssuePhotoController.java`、对应 Mapper/XML/domain；`AssetRoleCapabilities`/`AssetAuthorization`/`AssetPeopleService`；`FE/src/views/asset/safety/{index,check-drawer,issue-drawer}.vue`、`src/api/asset/safety.js`；`VT/test_safety.py`。

**SQL：** `066_aredesign_p10_safety.sql`（检查任务状态/版本、隐患指派/整改/复查/暂停/作废/维修关联、照片阶段、事件表、受影响业务表）、`067_aredesign_p10_menu_perms.sql`（`asset:safety:{assign,rectify,recheck}`）、`068_aredesign_p10_fixtures.sql`（三台设备夹具实验室）。

**接口：** 检查 `POST /asset/safety/checks`、`/checks/{id}/record`、`/checks/{id}/findings`；隐患 `assign`、`batch-assign`、`grading`、`start`、`submit`、`recheck`、`pause`、`void`、`impacts/{id}/ack`、`maintenance-link`；照片四件套。旧 `close` 一律 409（指向 recheck）。

**实现要点（与初版设计的差异）。**
- **紧急暂停不建 hold，建 SAFETY_ISSUE 限制**：初版写「紧急暂停调用统一停止使用服务」，但那会被 P9 的 `resume-use` 释放（负责人一点恢复就解除了安全暂停）。实际做法：暂停写 `asset_device_restriction(source_type=SAFETY_ISSUE, source_id=issue_id, restriction_code=SAFETY_ISSUE_<SEVERITY>|SAFETY_URGENT)`，由既有 `recomputeServiceStatus` 投影成 `STOPPED`、由统一可用性拦新预约/借出/使用；`resume-use` 只释放 hold，碰不到它。**接入的是同一套限制机制与同一套可用性，不是第二套暂停。**
- **close 折进 recheck PASS**：保留 `POST /issues/{id}/close` 只为给旧客户端一个明确 409，避免出现第二条关闭通道（P1「旧入口必须同步封堵绕过路径」）。
- **降级/作废不能解禁**：作废在有有效安全限制时 409 `ASSET_SAFETY_RESTRICTED`；降级只改等级、保留限制（`restrictionRetained=true`），解禁唯一路径是独立复查通过。
- **受影响业务只记录不代办**：暂停时把当时的预约/借用/使用（含责任人、状态快照、计划结束）写进 `asset_safety_impact`，不改单据、不伪造归还、不释放占用、不删记录；处理责任由人 `ack`。
- **候选人接口同轮修复**：`GET /asset/people/options?purpose=assignee` 原来按 `DEVICE_EDIT` 解析范围 + 旧角色门禁，导致负责人候选为空、检查人员 403；改为按 `SAFETY_ASSIGN` 解析 + 只列具备 `SAFETY_RECTIFY` 的岗位。

### P10 契约

| 动作 | 接口 | 关键入参 | 返回/规则 |
|---|---|---|---|
| 建检查任务 | `POST /asset/safety/checks` | deviceId,checkDate,planNote,idempotencyKey | checkId,checkCode,status=PLANNED,version=0 |
| 提交检查记录 | `POST /asset/safety/checks/{id}/record` | items[{itemId,passed,remark}],remark,version | result=PASS/ISSUE, issueIds[]（每个不合格项一条隐患） |
| 登记隐患 | `POST /asset/safety/checks/{id}/findings` | description,severity,dueDate?,pause? | issueId,paused,restrictionId,impacts[] |
| 读列表/详情 | `GET /asset/safety/{checks,issues}`、`/checks/{id}`、`/issues/{id}` | status,severity,deviceId,mine,overdue,keyword | 行含 overdue/nextOwner/allowedActions；详情含 device/check/restriction/maintenance/photos/impacts/events/steps |
| 指派整改 | `POST /asset/safety/issues/{id}/assign` | ownerUserId,dueDate,note,version | 目标必须启用且有 SAFETY_RECTIFY，否则 409 `ASSET_SAFETY_RECTIFIER_INVALID` |
| 批量指派 | `POST /asset/safety/issues/batch-assign` | issueIds[],ownerUserId,dueDate | 逐条对象级校验，全有或全无 |
| 分级 | `POST /asset/safety/issues/{id}/grading` | severity,reason,version | 升级到 HIGH/CRITICAL 自动暂停；降级保留限制 |
| 开工/提交整改 | `POST /asset/safety/issues/{id}/{start,submit}` | note/rectificationNote,evidenceNote,version | 仅当前被指派人；提交必须有 RECTIFY 照片或 ≥10 字证据说明 |
| 独立复查 | `POST /asset/safety/issues/{id}/recheck` | decision=PASS\|REJECT,basis,version | PASS→CLOSED + 只释放本条限制；REJECT→REWORK + rework_count+1；复查人≠整改人/整改提交人（403 `ASSET_SELF_REVIEW`） |
| 紧急暂停 | `POST /asset/safety/issues/{id}/pause` | reason,version | 写 SAFETY_ISSUE 限制 + 抓受影响业务；已暂停幂等 |
| 作废 | `POST /asset/safety/issues/{id}/void` | reason,version | 有有效安全限制 409 `ASSET_SAFETY_RESTRICTED` |
| 受影响业务 | `POST /asset/safety/issues/{id}/impacts/{impactId}/ack` | note | 只登记处理责任，不改原单 |
| 关联维修 | `POST /asset/safety/issues/{id}/maintenance-link` | orderId,version | 必须同一设备；只登记关联，不改维修状态 |
| 照片 | `GET/POST /issues/{id}/photos`、`GET /{attachmentId}/download`、`DELETE /{attachmentId}` | phase=FINDING\|RECTIFY\|RECHECK | 对象级授权；响应不含 storagePath；上限 5 张 |
| 旧关闭 | `POST /asset/safety/issues/{id}/close` | — | 409 `ASSET_WORKFLOW_UPGRADE_REQUIRED` |

**新错误码**：`ASSET_SAFETY_STATE`、`ASSET_SAFETY_ACTOR`、`ASSET_SAFETY_RESTRICTED`、
`ASSET_SAFETY_EVIDENCE_REQUIRED`、`ASSET_SAFETY_RECTIFIER_INVALID`；复用 `ASSET_SELF_REVIEW`、
`ASSET_NOT_FOUND`、`ASSET_VERSION_CONFLICT`、`ASSET_RESTRICTED`、`ASSET_WORKFLOW_UPGRADE_REQUIRED`。

- [x] 建检查：`test_normal_loop_closes_and_releases_only_its_restriction`、`test_failed_recheck_returns_to_rectification`、
      `test_urgent_pause_blocks_new_use_without_fake_return`、`test_photo_object_access_and_no_path_leak`。覆盖 A20/A29/A30/A35。
- [x] 检查、负责人安排、整改提交、独立复查逐身份完成；整改完成不自动 close；检查员读不到其他学院照片/隐患（404）。
- [x] 高风险设备暂停与维修/借用一致：`test_maintenance_restriction_survives_safety_recheck` 证明安全复查不覆盖维修状态；
      `test_normal_resume_use_cannot_clear_safety_pause` 证明 P9 普通恢复解不了安全暂停。
- [x] 运行 `test_safety.py`（12 条，含并发/幂等/批指派/候选人范围），真实页面走一次退回复改和正常关闭（Worker 用例）。

**门槛：** A 设备隐患闭环与独立性成立，照片无裸路径泄漏，不侵入 B 人员安全业务。


## P11：统一工作入口、档案、配件、报表和菜单收口

**创建：** `AssetWorkbenchController.java` 及查询服务，`FE/src/api/asset/workbench.js`；`VT/test_documents_reports_ui.py`。

**修改：** `AssetDeviceDocumentServiceImpl.java`、`AssetReportServiceImpl.java`、`AssetDashboardServiceImpl.java`、提醒任务/Controller、对应 Mapper/XML；`FE/src/views/asset/{dashboard,technical,documents,reports}` 相关页面、设备详情和各业务详情；`FE/src/api/asset/{document,report,dashboard}.js`。旧文件实际下载可能经过 `ruoyi-admin/.../CommonController.java`，必须追踪上传响应到实际访问端点，不能只在 asset/document GET 上加权限。

**SQL：** document 补对象引用/访问分类，必要新增受控文件关联；配件用 P4 accessory，不将 document.accessoryQuantity 当物理真相；菜单按本阶段编号迁移收口，记录旧菜单/role_menu 变化与回滚。

**接口：** `/asset/workbench` 汇总当前用户合法待办，不能把他人任务摘要泄露；下载/预览接口按引用对象和文件类别授权，储存键不等同可公开 URL；报表/导出接受白名单筛选并复用同一范围算法。

- [x] 建检查：`test_manual_visible_but_contract_invoice_hidden_for_borrower`、`test_original_upload_path_preview_zip_all_enforce_access`、`test_report_export_scope_and_totals`、`test_csv_formula_inputs_escaped`、`test_role_workbench_and_deep_links_have_no_duplicate_workflows`。覆盖 A05/A24/A30—A34。
- [x] 处理历史裸文件地址：迁移受控文件位置/引用，并关闭其公共直出；只新增安全下载 API 而旧 /profile 路径仍能访问不算完成。若公共下载服务也供 B 使用，限定 A 文件命名空间，保留 B 行为并验证。
- [x] 技术档案与设备详情合并内容，配件独立核对；业务文件按分类/字段授权，不把合同发票随设备详情全量返回。
- [x] 工作台呈现当前责任人、逾期、待办和下一步；通知去重，只提醒不替人批准。报表统计范围/口径和导出审计正确。
- [x] 菜单按规格 §9 收口，旧深链可兼容/重定向；遍历已记录旧高风险入口，确认全部共用新服务或拒绝，清掉 P1 临时禁用清单中的已替代项。
- [x] 运行 `test_documents_reports_ui.py`，各岗位浏览页面和下载/导出，A/B 侧栏冒烟；构建并提交。

**门槛：** 无重复主流程入口，无遗留未说明的升级占位；档案/文件/统计和业务权限一致，A 敏感文件没有第二条公开访问通道。

## P12：存量迁移、环境/快照一致性与平台最终验收

**修改：** 新编号迁移/明确标识测试种子；`PF/scripts/env/{build_snapshot,restore,verify_restore,update_snapshot_row}.py` 中确需支持新表/版本的部分；`scripts/env/env_common.py` 的相关表指纹；平台 profile/清理白名单/不变式配置和 A 页面元素/用例。不要为了一次验收重写平台调度、项目权限或关键字体系。

**创建：** `VT/test_migration_restore.py`、`test_concurrency.py`；`PF/scripts/seed/create_worker_cases_aredesign.py`（通过正常平台 API 建可重复识别的新验收用例，不直接伪造 task/result 行）。

**接口：** 快照带 A schema/业务策略版本标识、适用 profile、上传目录；恢复前校验当前运行服务兼容版本，不兼容明确拒绝并提示重建。只保留快照本体 metadata 而 Worker 恢复不检查版本不算完成。

- [x] 建检查：`test_migration_preserves_ids_history_and_flags_conflicts`、`test_all_a_databases_have_matching_schema`、`test_restore_preserves_new_rules_roles_files_and_sequences`、`test_old_snapshot_rejected_before_destructive_restore`、`test_shared_infra_login_menu_regression` 全部落地（+ `test_restore_detects_fingerprint_mismatch`、`test_referenced_snapshots_carry_version_profile_and_uploads`）；并发文件 `test_concurrency.py` 覆盖 A08/A11/A16/A23/A35，并加库级不变量（一物多主/经费明细一致/限制唯一/负额度）。`pytest scripts/verify/sut_a_redesign -q` → **166 passed**（2026-12-08，`.local/tmp/p12-final-pytest.log`）。
- [x] 隔离副本演练前向迁移与回滚：072（工作台入口补授 104/106）在临时库 apply → rollback → re-apply，业务表 checksum 不变、配置表按预期 +2 行、重复执行幂等；唯一键冲突检查（asset_code / source_unit_id / candidate.unit_id）全程 0。4 个 A 库与平台库已整库备份：`.local/aredesign/backup/p12-20261208-215716/`。
- [x] 拓扑核实：现场只有 **4 个 A 库**（`ry_asset_verify_20261122` 主库 + `ry_asset_env_a` / `env_b` / `ry_asset_variant`）和平台库 `gp_webautotest`；历史「7 库」是 B 退役前口径。072 自检四库均 `workbench_roles=14`，结构指纹四库一致（`3a739f75…`），策略指纹一致（`80eb81aa…`）。
- [x] 快照枚举与重建：`snapshot_v1` = `3efe44ed…`（seed `demo-p12-v2`；71 文件/1,455,490 B，manifest `8f5c4f41…`）；`variant_v1` = `abfc74e3…`（继承结构/策略/上传，组织树+菜单变体；两次重建指纹一致）；`ph3_b45`、`scenario_loan_pending` 已停用，25 条 B4/B5/B7/B8 旧用例改为 `enabled=0` 并指回 `snapshot_v1`（`.local/aredesign/evidence/p12-retire-snapshots-20261208-231527.json`）。
- [x] Worker 租用→恢复→执行业务→留存结果→释放：env_a **task 142**（3 用例 / 413 步 / 3 PASS，恢复 3312ms，fingerprint `3efe44ed…`）；env_b **task 144**（B1-01 八角色登录 8/8 PASS，恢复 3359ms）；env_variant **task 146**（B1-01 8/8 PASS，恢复 3625ms，fingerprint `abfc74e3…`）。三环境恢复后另行核对：DB 指纹与各自快照 meta 一致、上传 71 文件清单 sha256 一致、5 岗位真实登录 5/5。证据 `.local/aredesign/evidence/worker-p12-enva-task142-result.json` 等。
- [x] A01—A37 覆盖映射见下。界面主链用真实角色和正常接口；并发由直接测试承担，不冒充 Worker 能力。
- [x] 正式链路：购置→采购→验收→建账→保管→领用→借还→归还（case 58）；维修返工+盘点差异+处置核销（case 59）；安全检查/整改/独立复查+跨院越权+旧文件 404+工作台深链（case 60）。失败边界（额度/自审/旧 API/文件/幂等/越权）另有 pytest 与 case 内 403/404/409 断言。
- [x] 检查：`pytest scripts/verify/sut_a_redesign -q` **166 passed**；`scripts/Verify.ps1` exit 0（ruff 0 / 平台 391 passed / 前端 25 passed / secret 0 / 构建 exit 0）；BE `build_be.ps1` BUILD SUCCESS 8/8；FE `npm run build:prod` exit 0；页面探针 `probe_p12_ui.py` **8/8 PASS**（`P12UI231431-probe.json`）。
- [x] B 冒烟按 2026-12-06 范围变更不再要求；共用 `sys_*`/登录/菜单/文件命名空间用 `test_shared_infra.py`（13 岗位真实登录、菜单去重、B 入口消失、`/profile` 受控命名空间匿名不可读）回归。
- [x] 证据与清理：任务/用例/业务编号与脱敏证据已落 `.local/aredesign/evidence/`；`clean_worker_p12.py` 默认 dry-run、先留证据再删；本次正式任务结束后环境已恢复快照并 FREE，无未释放租约。
- [x] 文档：HANDOVER 已更新 P12 摘要、演示账号/角色路径、可重复初始化与启动入口、真实遗留；CHANGELOG 顶部一条覆盖本轮。

**A01—A37 证据映射（2026-12-08）**

| ID | 实现（阶段/落点） | 真实证据 |
|---|---|---|
| A01 | P2/P3/P4/P5 服务；case 58 主链 | `test_purchase::test_teacher_purchase_normal_route`、`test_procurement::test_three_units_partial_acceptance_and_reinspection`、`test_registration::test_normal_registration_creates_one_traceable_asset`、Worker task 142 case 58 |
| A02 | 学生无 PURCHASE_CREATE；代填需本人确认 | `test_purchase::test_student_or_impersonation_denied`、`test_p2_closeout::test_proxy_fill_requires_applicant_confirm` |
| A03 | 审批路由+职责分离 | `test_purchase::test_self_review_routes_to_independent_reviewer`、`test_p2_closeout::test_argument_members_must_be_independent` |
| A04 | 无审批人 fail-closed / 撤权 / 代理过期 | `test_purchase::test_missing_reviewer_fails_closed`、`test_authz::test_revocation_invalidates_existing_token`、`test_p2_leftover::test_delegation_expiry_blocks_old_token` |
| A05 | 列表/详情/附件/导出/候选统一范围 | `test_authz::test_cross_college_all_read_channels_denied`、`test_authz_scope`、`test_inventory::test_scope_denied_for_other_college_and_export`、`test_documents_reports_ui::test_report_export_scope_and_totals` |
| A06 | 阈值/进口/受控/预算外策略 | `test_purchase::test_threshold_and_control_flags`、`test_p2_closeout::test_argument_and_school_triggers_are_independent` |
| A07 | 退回/撤回/撤销/改版保留历史 | `test_purchase::test_return_resubmit_keeps_history`、`test_purchase::test_material_change_requires_new_version`、`test_p2_closeout::test_change_after_approval_releases_old_reservation` |
| A08 | 经费并发批准不超占 | `test_purchase::test_concurrent_final_approval_does_not_overreserve_fund`、`test_concurrency::test_fund_project_totals_equal_active_reservations` |
| A09 | 多合同/分批/累计/终止 | `test_procurement::test_cumulative_contract_quantity_and_amount_limits`、`test_termination_releases_only_verified_unperformed_part` |
| A10 | 三台两合格一失败复验 | `test_procurement::test_three_units_partial_acceptance_and_reinspection`、`test_exchange_preserves_history_and_quantity` |
| A11 | 重复验收/建账幂等 | `test_registration::test_concurrent_duplicate_registration_single_asset`、`test_registration::test_failed_unit_cannot_register_and_failure_rolls_back` |
| A12 | 采购人/申请人不能独自验收；资产员不代财务 | `test_procurement::test_executor_cannot_review_own_contract_or_accept_alone`、`test_registration::test_finance_only_finance_can_confirm` |
| A13 | 历史补录受控、不编造来源 | `test_registration::test_legacy_entries_are_controlled`；演示 44 台 LEGACY 设备（无采购/验收/财务行） |
| A14 | 未确认保管不可借；学生非默认保管 | `test_registration::test_unreceived_device_cannot_be_borrowed`、`test_custody_reject_then_corrected_reinitiate` |
| A15 | 使用与预约占用一致；B 管理设备不另开通道 | `test_usage_loan::test_usage_reuses_reservation_occupancy`、`test_concurrency::test_no_device_has_two_active_physical_holders`；B 已退役（2026-12-06），不适用 |
| A16 | 相邻/重叠/并发抢设备 | `test_usage_loan::test_reservation_adjacent_vs_overlapping`、`test_parallel_loan_and_reservation_one_winner` |
| A17 | 借还多角色确认与占用释放 | `test_usage_loan::test_full_multi_actor_loan_return`、`test_handover_and_receiver_must_be_two_people` |
| A18 | 超期/续借/后续预约冲突 | `test_loan_reservation_rules::test_extension_checks_later_reservation_conflict`、`test_overdue_loan_blocks_new_usage_but_not_occupancy_release` |
| A19 | 跨院/校外借用：服务端判范围、担保本人确认、实验室→学院→学校三级审批、校外交接签收依据、续借分级（P5 补充契约） | `test_a19_loan_scope.py` 16 条（跨院 PENDING_COLLEGE 无占用、学院审批人按设备学院、自批/越权、校外默认关闭、材料/担保校验、担保门、三级审批、校外无 sys_user、校外交接 operator/签收、担保人归还、续借 LAB→COLLEGE、幂等/版本、附件参与人鉴权）；Worker **task 155** case 61（127/127 步）+ case 62（187/187 步）；`.local/aredesign/evidence/worker-a19-task155.json` |
| A20 | 借出报修/损坏/遗失不伪造归还 | `test_maintenance::test_borrowed_device_can_report_fault_without_losing_custody`、`test_disposal::test_loss_on_borrowed_device_closes_loan_without_fake_return` |
| A21 | 内修/费用/返工/无法修复 | `test_maintenance::test_failed_acceptance_returns_to_rework`、`test_executor_cannot_accept_own_repair`、`test_budget_threshold_requires_school_approval` |
| A22 | 保养/校准计划、过期阻断 | `test_maintenance::test_expired_calibration_blocks_new_use`、`test_care_plan_generates_single_task_per_cycle`；演示 JD2026-0001 过期 |
| A23 | 同室保管变更/跨院调拨 | `test_transfer_custody::test_same_lab_keeper_change_requires_receiver`、`test_cross_college_requires_both_colleges_and_school`、`test_concurrent_receive_and_idempotent_replay` |
| A24 | 调拨后历史可见、旧负责人权限收敛 | `test_transfer_custody::test_scope_shrinks_and_history_stays_visible_to_participants` |
| A25 | 盘点基准/冻结/未核不能结束 | `test_inventory::test_inventory_baseline_immutable_and_unchecked_cannot_close`、`test_frozen_item_blocks_transfer_but_not_normal_use` |
| A26 | 盘盈/盘亏/损坏分流、自批被拒 | `test_inventory::test_difference_routes_are_distinct`、`test_discrepancy_requires_independent_approval`、`test_disposal::test_loss_from_pending_inventory_keeps_limit_until_writeoff` |
| A27 | 停用≠报废；三时点退出；核销后才 RETIRED | `test_disposal::test_stop_is_not_retire_and_resume_only_clears_ordinary_hold`、`test_scrap_full_chain_and_writeoff` |
| A28 | 待处置不可借、已退出不可取消 | `test_disposal::test_cancel_reject_and_terminal_edits_are_bounded`、Worker case 59 |
| A29 | 隐患闭环/返工/独立复查 | `test_safety::test_normal_loop_closes_and_releases_only_its_restriction`、`test_failed_recheck_returns_to_rectification`、`test_rectifier_cannot_recheck_own_and_scope_is_object_level`、Worker case 60 |
| A30 | 文件按对象/分类鉴权、无裸路径 | `test_documents_reports_ui::test_manual_visible_but_contract_invoice_hidden_for_borrower`、`test_original_upload_path_preview_zip_all_enforce_access`、`test_anonymous_legacy_asset_paths_closed`、`test_shared_infra_profile_namespace_not_public` |
| A31 | 实物配件有独立记录与来源 | 演示 9 条配件 + 事件（REGISTRATION/MAINTENANCE/LOAN/DISPOSAL，OK/MISSING/DAMAGED）；`test_p12_workbench_contract::test_accessory_source_catalog_is_the_only_option_source`；P11 Worker case C 页面/履历 |
| A32 | 报表金额口径/范围/CSV 安全 | `test_documents_reports_ui::test_report_export_scope_and_totals`、`test_csv_formula_inputs_escaped`；演示 WRITEOFF 42,000.00 = 原值 |
| A33 | 旧 API/批量/深链/菜单无绕过 | `test_authz::test_legacy_write_endpoints_are_blocked_without_side_effects`、`test_transfer_custody::test_legacy_transfer_and_device_edit_cannot_bypass`、`test_documents_reports_ui::test_role_workbench_and_deep_links_have_no_duplicate_workflows`、probe 8/8 |
| A34 | admin/审计/维修/角色变更无隐式通权 | `test_authz::test_pure_admin_cannot_approve_or_self_grant`、`test_admin_has_no_business_read`、`test_authz_scope::test_technician_reads_only_assigned_task_device`、`test_authz_scope::test_grant_scope_requires_role_still_held` |
| A35 | 重试/版本/并发/失败无半状态 | `test_concurrency.py` 全部、`test_usage_loan::test_idempotent_replay_and_version_guard`、`test_disposal::test_concurrent_writeoff_and_repeated_confirmation_single_effect`、`test_inventory::test_concurrent_complete_is_idempotent` |
| A36 | 各环境/全部快照一致、恢复后仍是新规则 | `test_migration_restore.py` 6 条 + `test_shared_infra.py`；**`test_p12_env_binding.py` 3 条：env_a/env_b/env_variant 各自 `POST /tasks{environment_code}` → 租约对台 → `database()`/`asset_env_probe.marker` 一一对应 → 另两库零该 mark 行 → 清理零残留 → 终局一致（task 161/160/162）**；task 142/144/146 历史证据；B 冒烟按范围变更不适用 |
| A37 | Worker 证据可追溯、数据带标识、先存证据再清理 | task 142（413 步）、144、146；**A19 task 155（314/314 步）、三环境 task 160/161/162、P8 翻页 task 170（917/917 步）**；`clean_worker_p12.py`/`clean_worker_a19.py` dry-run 证据（按 env 目标库、先证据后删）；演示/夹具标识 `AI_AUTO_TEST_AREDESIGN_*` |

**遗留（不粉饰，见 HANDOVER）**：A19 跨院/校外借用未实现；平台 `ASSERT_DB/PICK_DATA` 的 datasource 冻结为项目 profile（`ry_asset_env_a`），因此 env_b/env_variant 的 Worker 证据使用无 DB 断言的 B1-01 登录用例，业务 DB 断言在 env_a 上完成——这是平台的真实限制，不是环境通过。

**门槛：** 新规则在真实运行和恢复后的 A 环境一致；A01—A37 可追溯且业务闭环真实；B 受影响范围回归有证据，无法验证项明确未完成。


## 13. 唯一阶段进度表（执行者只在此处记阶段状态）

状态只能填：`未开始/进行中/阻塞/待验收/完成`。P0–P13 均已「完成」；本表保留施工时的 commit、命令与证据，用于追溯。正文复选框不再逐项维护，以本表为准。

| 阶段 | 状态 | 各仓库 commit 或未提交文件 | 实际验证/证据位置 | 下一步/阻塞 |
|---|---|---|---|---|
| P0 基线 | 完成 | PF 313335b（本文件+验收脚本）；BE 7cb1684（SQL 同批） | .local/aredesign/baseline/baseline.json（三仓脏文件 sha256）、.local/aredesign/backup/*-20261206-180413.sql、演练库 ry_asset_p1_rehearsal 恢复+回滚 | 无 |
| P1 权限 | 完成（2026-12-06 收口） | BE `5f226709`(B 退役)、`5c26e590`(空范围 fail-closed/@PreAuthorize 真实 403/被指派人判据)、`3ffff7ae`(候选 camelCase/范围带学院名)；FE `0c52e6b`+`4f6c16e`(B 退役/单系统首页侧栏)、`a06c272`(范围下拉真实学院名)；PF `6d936fc`、`18d2b79`(验收脚本)、`c8fbc1b`(平台 B 退役) | ①`pytest scripts/verify/sut_a_redesign -q` → **16 passed**（原 12 passed/4 failed/1 error，全部为真实缺陷修复，未降断言）；②`probe_p1_ui.py` 真浏览器 **10/10 步**：申请→学院审批人无按钮→校级批准→撤销→跨院不可见→admin 无业务审批按钮→报废/验收页升级提示，证据 `.local/aredesign/evidence/p1-ui-acceptance-P1UI*.json` + 截图；③`ruff check scripts platform_app tests` All checks passed | 残余（不阻塞 P2）：①维修/安全/档案等少量旧写口仍只有菜单层放行，随 P6/P10/P11 收口；②设备开放范围 LAB/COLLEGE/UNIVERSITY/RESTRICTED 暂按本院收敛，P5 替换；③正式平台 Worker 任务证据未产出（页面取证≠Worker 证据）；④A 的既有模拟数据待 P12 统一重生演示数据 |
| P2 购置经费 | 完成（2026-12-06，含收尾） | BE `2813242a`(049)、`2c49b142`(P2)、`27785e1b`(P2 收尾)、`ed349eb6`(页面所需接口)；FE `c0b4f45`、`fc593d2`；PF `78f686c`、`49f71d4`；050 迁移已应用 4 库 | ①`pytest scripts/verify/sut_a_redesign -q` → **34 passed**（连跑两遍，`test_p2_closeout` 9 + `test_purchase` 9 + P1 16）；②收尾 9 条覆盖：待办只给当前节点、越序 409、论证组队/逐人表态/组长结论、转派（原负责人失去待办）、代理（未批准不生效→确认后生效）、代填本人确认、取消/改版释放预占（条件更新不重复释放）、论证与校级阈值独立；③`probe_p2_closeout_ui.py` 真浏览器 **11/11**（确认→提交→组队→表态→转派→取消，截图 8 张）；④**平台 Worker 正式证据**：task `51` COMPLETED、case_result `PASS`、8 个步骤全 PASS、10 个 artifact（`.local/aredesign/evidence/worker-p2-case38.json`）；⑤数据卫生 `hygiene_snapshot.py` 残留全 0 | 遗留：①ARGUMENT 节点不接受任务转派（改走重新组队）；②**已修**：代理撤销入口见下一条；③取消对 DRAFT/RETURNED 亦放行（无预占，仅改状态）；④**已修**：长取消原因回执见下一条；⑤P2 阶段 Worker 用例只覆盖页面能否打开与列表接口 200，未覆盖写操作 —— **由 P3 task 60（132 步写入）补齐** |
| P2 遗留收口 | 完成（2026-12-07） | BE `b57e1577`：`051_aredesign_p2_leftover.sql` + `CommandReceipts`(投影降级/不写 NULL)、`DelegationRevokeCommand`/`revokeDelegation`/`AssetDelegateMapper.revokeDelegate`、`DELEGABLE_ROLES` 收紧到三个审批岗；PF `400c3e3`：`bootstrap_env.py`(新)、`prepare_accounts.py`(单遍幂等)、`reset_fixture_passwords.py`(降级为壳)、`env_common.fingerprint`(排除登录审计表与 login 列) | ①`test_p2_leftover.py` 6 条：480 字取消原因同键重放（原样返回、不重复释放、审批中取消只 1 条事件）、短原因回归、撤权后旧 token 立即失效（待办同时消失）、过期代理不生效、代理人不能撤销自己的代理、非审批岗位不可代理；②`bootstrap_env.py --all snapshot_v1`：空基线→prepare(14 账号/11 授权)→promote→rebuild→restore→自检 `login_ok=14`、`approved_match=true`、pytest 全绿；restore 后 `--prepare` 严格 no-op（不再需要跑两遍）；③`verify_fingerprint_race.py`：恢复窗口内 10 次并发登录，`restore` 仍 exit 0 且指纹一致（修复前必报「恢复后指纹不一致」→ 环境 BROKEN） | 残余：①`result_ref` 历史 NULL 回执只回 `resultUnavailable` 标记、不再二次执行（旧行可清）；②代理商未记「代批」事件级留痕（撤销与有效期已留痕）；③`lab_manager` 不在可代理岗位内（代理只补审批事项） |
| P3 采购验收 | 完成（2026-12-07） | BE `b57e1577`：`052_aredesign_p3_procurement.sql`、`053_aredesign_p3_perms_fix.sql` + `AssetProcurementServiceImpl`/`AssetReceiptServiceImpl`/`AssetAcceptanceServiceImpl`/`AssetSupplierServiceImpl`、4 个 Controller、5 套 Mapper+XML、`P3Command`/`P3Support`；基金联动在 `AssetFundMapper`；申请侧取消/改版闸门在 `AssetPurchaseServiceImpl.requireNoProcurement`；FE `a78f57d`（采购/详情/到货/供应商/验收页 + 3 个 api）；PF `400c3e3`：`test_procurement.py`(11)、`seed_p3_probe_fixtures.py`、`probe_p3_ui.py`、`create_worker_cases_p3.py`、`clean_worker_p3.py` | ①`pytest scripts/verify/sut_a_redesign -q` → **51 passed**（P1 16 + purchase 9 + P2 收尾 9 + P2 遗留 6 + P3 11）；②P3 11 条：未批准不能采购（409 `ASSET_PROCUREMENT_SOURCE_INVALID`）、经办不能复核自己合同且不能独自验收、数量/单价/金额三向超批 409 且边界 3×10000 通过、一合同三台两台合格一台失败复验（round2 才进候选）、换货保留原单元且数量不变、终止只释放未履行（releasedQuantity=2/releasedAmount=20000、承诺回退、候选不动）、4 线程并发建采购只 1 条、4 线程抢 2 台到货只成功 2、4 线程同 version 结论只 1 候选、旧 pass/fail 封堵、有到货后申请 cancel/改版 409；③**平台 Worker 正式证据**：task `60` COMPLETED、case_result `177` PASS、**132/132 步 PASS**、132 artifact、租约 57 restore(2832ms)+release(2655ms) 正常；终局 ASSERT_DB 实取「候选 3、单元 ACCEPTED 3、`asset_device`=800 与基线一致、采购 COMPLETED、合同 CLOSED、行 accepted_quantity=3、`committed_amount=amount 且 released=0`、项目 committed=合同金额 30000.00」（`.local/aredesign/evidence/worker-p3-task60-summary.json`）；④`probe_p3_ui.py` 真浏览器取证见 `.local/aredesign/evidence/p3-ui-*.json` 与 `p3ui-*.png`（与 Worker 证据分开记）；⑤数据卫生：夹具清理 `remaining_total=0`、设备恒 800、经费复原 500000/0/0；⑥`snapshot_v1`/`variant_v1` 用新指纹口径重建，env_a/env_b/env_variant 均 FREE | 遗留：①`from-units` 需 `ACCEPTANCE_ASSIGN`（clerk 岗），lab_manager 只有 read/check/conclude —— 能力矩阵既有分工，非缺陷；②平台四处缺口（用例侧已绕开、平台未改）：纯 DB 步在 `about:blank` 会话撞 origin 校验、`PICK_DATA` 取 Decimal 破证据序列化、SQL `'%'` 字面量破 pymysql 参数绑定、`PICK_DATA` 变量名撞内置 `TASK_ID/ RUN_ID`；③合同变更只允许生效前（已有到货只能终止）；④采购终止后不自动重建申请（需新申请）；⑤`scenario_loan_pending`/`ph3_b45` 两条旧快照未按新口径重建（当前无环境引用，P12 统一处理） |
| P4 建账保管 | 完成（2026-12-07） | BE `d9d48924`+`697ad2e2`：`054_aredesign_p4_registration.sql`(+rollback，含字典授权清理) + `AssetRegistration/FinanceRecord/CustodyChange` 三套 Service/Controller/Mapper/XML、`P4Command`、`AssetDeviceController`（旧新增停用+历史补录）、`AssetLoanServiceImpl`（保管门禁）、`AssetApprovalServiceImpl`（代批留痕）；FE `849b75a`（建账/财务/保管 3 页 + 3 个 api + 设备页）；PF `7dcb4cd`（`test_registration.py` 9 条、代批留痕 1 条、`probe_p4_ui.py`） | ①`pytest scripts/verify/sut_a_redesign -q` → **61 passed**（P1 16 + purchase 9 + P2 收尾 9 + P2 遗留 7 + P3 11 + P4 9）；恢复快照后重跑仍 61 passed（`bootstrap_env.py --all snapshot_v1` 自检）；②P4 9 条覆盖：正常建账（来源链/批准版本/入账价值/配件/时间线全部可回查）、失败单元拒绝建账且失败零残留（无资产/无 CONFIRM 事件/候选仍 PENDING）、跨学院越权（草拟 403/404、列表不泄露、详情 404、学院资产员与 admin 都不能复核）、4 线程并发重复建账只 1 台资产（失败原因只允许 VERSION/STATE/SOURCE_DUPLICATE）、同键同参幂等重放返回同一台资产、非财务登记与确认 403 + 入账金额必须等于资产价值 + 外部凭证重复 409、未接收不可借用（提交/交出前后各一次 409 `ASSET_CUSTODY_NOT_RECEIVED`，接收后才可申请）、拒收→纠正重提（`corrected_from_id`，两条历史都保留）、旧直接新增 409 + 历史补录需来源依据/学校经办 + 台账编辑不能改原值/来源/责任；③`probe_p4_ui.py` 真浏览器 **11/11 步**（4 个独立身份的上下文：建账页/财务登记对话框/保管发起按钮按权限出现、设备台账显示新维度、无前端异常）；④**平台 Worker 正式证据**：case `40`、task `61` COMPLETED、167/167 步 PASS、`quality_status=PASS`；终局 ASSERT_DB 实取「设备 800→801（恰 +1）、`source_unit_id` 命中、`lifecycle=REGISTERED`、`custody=PENDING→RECEIVED`、`device_status=IN_STOCK→IN_USE`、`purchase_price=9000.00`、候选 REGISTERED 并回填 device_id、财务 CONFIRMED 且 confirmed_by=finance、保管单 COMPLETED 且保管历史恰 +1、旧入口未建行」；租约 58 恢复 2693ms/release 2312ms（`.local/aredesign/evidence/worker-p4-task61.json`）；⑤迁移：054 已应用 4 个 A 库（演练库 apply→rollback→re-apply 全 exit 0），`snapshot_v1`/`variant_v1` 按新表集重建，env_a/env_b/env_variant 均 FREE | 遗留：①`asset_registration` 与 `asset_device` 的资产名落 `item_name/device_name` 两列（API 同时给 `itemName` 与 `deviceName`），未合并成一列；②财务记录目前只有「登记/确认」，预付款与实付的银行流水对接不在本轮（无外部系统）；③保管页的同室换人/位置纠正共用同一服务，跨实验室仍走 P7 调拨（054 已拒绝）；④`clean_worker_p4.py` 的「数据还在」删除路径用同标识合成链路验证，真跑数据在 release 时被整库恢复清掉（机制见证据）；⑤平台两处已知行为未改：DB 步骤须挂已登录会话、`PICK_DATA` 取 decimal 会破证据序列化 |

| P5 使用借还 | 完成（2026-12-07） | BE：`055_aredesign_p5_usage.sql`(+rollback)、`056_aredesign_p5_menu_perms.sql`(+rollback)、`IAssetAvailabilityService`/`AssetAvailabilityServiceImpl`、`AssetUseKind`/`AssetOpenScope`、`AssetDeviceOccupancy`/`AssetUsageRecord`/`AssetLoanExtension`/`AssetDeviceAccessGrant`/`AssetLabMember` 五套 Mapper+XML、`AssetUseEventMapper`、`AssetUsageService`/`AssetDeviceAccessGrantService`/`AssetLabMemberService`、`P5Command`、重写 `AssetDeviceReservationServiceImpl`/`AssetLoanServiceImpl`/`AssetDeviceReservationController`/`AssetLoanController`、新增 `AssetAvailabilityController`/`AssetUsageController`/`AssetDeviceAccessGrantController`/`AssetLabMemberController`、`AssetAuthorization.canAs`/`hasCapabilityAs`、`P3Support.asDate`、删除 `IAssetRegistrationService.assertUsable`；FE：预约 4 页 + 借还 9 页 + 使用 1 页 + 准入 1 页 + 5 个 api + 4 条隐藏路由；PF：`test_usage_loan.py`(16)、`probe_p5_ui.py` | ①`pytest scripts/verify/sut_a_redesign -q` → **77 passed**（61 基线 + P5 16）；②P5 16 条见 CHANGELOG；③`probe_p5_ui.py` 真浏览器 **41/41 步**，五身份页面点通整链，终局 DB 实测 `handover_by_user_id=182`/`recipient_user_id=8`/`return_receiver_user_id=5`/占用 `RELEASED, release_seq=299`/设备 `READY,IN_USE`（`.local/aredesign/evidence/P5UI174913-probe.json`）；④`bootstrap_env.py --all snapshot_v1` 重建+恢复+自检 PASS，恢复后仍 77 passed（`init-flow-20261207-175242.json`）；⑤迁移：055/056 已应用 4 个 A 库，演练库 apply→rollback→re-apply 全 exit 0 | 遗留：①`asset_college_clerk` 借用列表首屏 ~4.7s（未超时，P12 前需压）；②「后续预约冲突导致续借被拒」在物理借出期间不可达，只覆盖「原到期日冻结到批准」与「重复续借 409」；③`CLOSED_LOSS` 留给 P9；④（已修）借用人/领取人/归还接收人补齐 `VIEW`，借用人 `APPROVED` 也能撤销（页面实测 200，见 CHANGELOG）；⑤**页面新建借用选不到设备**：候选走 `GET /asset/device/list`（读范围），学生 `total=0`，借还侧缺一个与 `available-devices` 同口径的候选接口；⑤Worker 正式证据：task `66` / case `41` COMPLETED、**148/148 步 PASS**、`quality_status=PASS`、租约 61 restore(2751ms)+release(2656ms) 正常，终局 ASSERT_DB 实取「预约 APPROVED 且 RESERVATION 占用 ACTIVE、借用 RETURNED、handover_by=182(clerk101)、recipient=8(student01)、return_receiver=5(lab_manager01)、`receive_time`/`actual_return_time`/`return_received_at` 均非空、LOAN 占用 RELEASED 且 release_seq=occupancy_id、设备 READY/IN_USE、use_event 六种动作齐全、4 条 admin 负向全部 403 且状态与占用不变」（`.local/aredesign/evidence/worker-p5-task66.json`）；清理 dry-run `remaining_total=0`、设备回到 800 |
| P6 维修养护 | 完成（2026-12-07） | BE：`057_aredesign_p6_maintenance.sql`(+rollback)、`058_aredesign_p6_menu_perms.sql`(+rollback)、`IAssetDeviceRestrictionService`/`AssetDeviceRestrictionServiceImpl`、`AssetDeviceRestriction`/`AssetMaintenanceBudgetVersion`/`AssetMaintenanceTask`/`AssetMaintenanceTaskReview` 四套 domain+Mapper+XML、`P6Command`、重写 `AssetMaintenanceServiceImpl`（含 legacy 包一层）、`AssetMaintenancePlanServiceImpl`、`AssetCalibrationServiceImpl`、`AssetAvailabilityServiceImpl.recomputeServiceStatus`、`AssetAuthorization`（CALIBRATION_EXECUTE 不参与严格指派）、`AssetPeopleService`（维修候选按维修范围解析）、`AssetLoanServiceImpl`（异常归还落 `LOAN_RETURN_ISSUE` 限制）；FE：维修工单列表/详情 + `action-dialog.vue` + 待验收/记录/保养计划/校准 6 页、报修候选改 `reportable-devices`；PF：`test_maintenance.py`(12)、`test_loan_reservation_rules.py`(6)、`probe_p6_ui.py`、`create_worker_cases_p6.py`、`clean_worker_p6.py`、`platform_app/reporting.py` 修 1038 | ①`pytest scripts/verify/sut_a_redesign -q` → **96 passed**（P4 61 + P5 16 + P5 复核 6 + P6 13）；②P6 13 条见 CHANGELOG（正常流/非指派人 403/预算门槛/验收退回返工/占用冲突/限制只解除自己/并发验收单赢）；③`probe_p6_ui.py` 真浏览器 **23/23 步**，五身份页面点通「报修→初诊→费用审批→开工→提交完成→验收退回→返工→独立验收通过」，终局 `COMPLETED`/`acceptance_round=2`/`acceptance_by_user_id=5`/限制归零/设备 READY（`.local/aredesign/evidence/P6UI212748-probe.json`）；④`bootstrap_env.py --all snapshot_v1` 重建+恢复+自检 PASS（快照已含 P6 表/列/菜单，`init-flow-20261207-200526.json`）；⑤迁移 057/058 已应用 4 个 A 库，演练库 apply→rollback→re-apply 全 exit 0；⑥Worker 正式证据：task 84 / case 42 COMPLETED，**483/483 步 PASS**（22 板块 / 9 身份 / 79 条 ASSERT_DB，lease 80 acquire 3421ms + release 3421ms；链路与任务书零偏差——报修人 student01、验收人 lab_manager01、费用变更在开工之后，缺口由 step 287 行内按钮 + 293 抽屉按钮 + 308 DB 三步锁死），终局 12 条 ASSERT_DB 实取「COMPLETED / acceptance_round=2 / rework_count=1 / acceptance_by_user_id=5 / assigned_user_id=6 / v1 SUPERSEDED + v2 APPROVED / 该来源限制 active_marker=0 计数 0 / MAINTENANCE 占用 RELEASED(release_seq>0) / 设备 READY / 借用 RETURNED / 时间线 9 种动作」，清理 remaining_total=0、设备数回到 800（.local/aredesign/evidence/worker-p6-task83.json） | 遗留：①维修列表对 technician 仍能翻到他人历史工单（服务端 allowedActions 不漏，按钮点了 403），列表层待收死；②前端动作按钮未完全按 allowedActions 收敛（非指派人行里仍渲染「开始维修」）；③保养/校准页缺 `data-testid`，平台用例只能按文案定位（易碎）；④`UNREPAIRABLE` 只到处置建议，报废/核销留 P9；⑤平台 `GET /tasks/{id}/results` 的 1038 修复需重启平台进程生效 |
| P7 保管调拨 | 完成（2026-12-07） | BE：`059_aredesign_p7_transfer.sql`(+rollback)、`060_aredesign_p7_menu_perms.sql`(+rollback)、重写 `AssetDeviceTransferServiceImpl`/Controller/Mapper/XML/domain、`P7Command`、`AssetCustodyChangeServiceImpl`（change_type/location-fix/交出置 PENDING）、`AssetApprovalServiceImpl`（TRANSFER 待办并入）、`AssetAvailabilityServiceImpl`（TRANSFER 占用/空 planEnd 修复）、`AssetDeviceServiceImpl`（台账编辑责任字段保留）、`AssetErrorCodes`/`AssetAction`/`AssetRoleCapabilities`/`AssetLegacyGate`；FE：`asset/transfer/{index,detail,history}.vue`、`asset/custody/index.vue`、`api/asset/{transfer,custodyChange,registration}.js`；PF：`test_transfer_custody.py`(12)、`probe_p7_ui.py`、`create_worker_cases_p7.py`、`clean_worker_p7.py`、`prepare_accounts.py`（lab_manager02/06 + pwd_update_date）、`bootstrap_env.py`（promote 同步调拨审批人口令 + 夹具口径） | ①`pytest scripts/verify/sut_a_redesign -q` → **109 passed**（96 基线 + P7 12 + 维修反向验证 1），快照重建+恢复后重跑仍 109；②`probe_p7_ui.py` 真浏览器 **17/17**（审批进度/责任人/清单、指定人交出与接收、拒收退回、admin 无动作、终局 DB 归属/占用/历史）；③Worker **task 92 / case 44+45+46 COMPLETED，3/3 用例 PASS，481/481 步 PASS**（单 Worker 串行，case 级恢复 3 次；同院终局 lab2/dept101/keeper100/custody+1/占用释放/来源链不变；跨院 RETURNED 且归属不变、在途预约与借用 409；越权 403 码可区分），9/9 抽样截图非纯白且 URL 属 18090（`.local/aredesign/evidence/worker-p7-task92.json`）；④迁移 059/060 已应用 4 个 A 库（演练库 apply→rollback→re-apply exit 0），`snapshot_v1` 重建+恢复自检 PASS（16 账号登录全通）；⑤白图回归 task 89 7/7（URL 全属 18090、方差~6000），登录链路 HTTP 复验 21/21+23/23；⑥`probe_maintenance_testids.py` 14/14 | 遗留：①`asset:device:edit` 菜单未授 college_clerk（P1 口径）；②`TRANSFER_EDIT` 未在 DRAFT 返回；③无 keeper 设备的位置纠错不建交接单（change_id=null）；④演示数据待 P12 统一重生 |
| P8 盘点差异 | 完成（2026-12-08） | BE：`061_aredesign_p8_inventory.sql`(+rollback)、`062_aredesign_p8_menu_perms.sql`(+rollback)、`AssetInventoryServiceImpl`/Controller/Mapper/XML 重写、`P8Command`、四个新 domain（drift/pending_loss/evidence/event）、`AssetAction`(+`TRANSFER_EDIT`/`INVENTORY_DISCREPANCY_SUBMIT`)、`AssetRoleCapabilities`、`AssetErrorCodes`、`AssetAvailabilityServiceImpl`（冻结不投影 STOPPED）、`AssetDeviceTransferServiceImpl`（发起即拦冻结 + `TRANSFER_EDIT`）、`AssetCustodyChangeMapper.xml`（去掉散参数 insert 的 useGeneratedKeys）；FE：`asset/inventory/{index,detail}.vue` 重写 + `api/asset/inventory.js`、`asset/transfer/{index,detail}.vue` 草稿编辑、`router` 深链；PF：`test_inventory.py`(10)、`probe_p8_ui.py`、`create_worker_cases_p8.py`、`clean_worker_p8.py` | ①`pytest scripts/verify/sut_a_redesign -q` → **119 passed**（94s），Worker 释放后整库恢复再跑仍 119；②`probe_p8_ui.py` **17/17**（四身份：建任务/基准/在借 409/台账漂移/自盘/复核/自批 403/审批/衔接/办结/admin 只读/导出），证据 `.local/aredesign/evidence/P8UI011839-probe.json`；③Worker **task 100 / case 47+48+49 COMPLETED，3/3 PASS，900/900 步 PASS**（240+260+400），终局：A 完成且冻结清零；B 差异 RESOLVED、设备位置已改、50 条冻结仍在、任务仍 IN_PROGRESS；C 学院批 LOSS 403→校级通过→pending_loss+`INVENTORY_LOSS` 保留→`resolve` 409→完成后冻结清零但设备 STOPPED、`JY20261104001` 占用仍 ACTIVE（`.local/aredesign/evidence/worker-p8-task100.json`）；④`bootstrap_env.py --all snapshot_v1` PASS（快照含 061/062，恢复后 119 passed）；⑤迁移演练库 apply→re-apply→rollback→re-apply exit 0，已应用 4 个 A 库；⑥数据卫生：设备 800、带标记行 0、`INVENTORY*` 活动限制 0、孤儿 0、环境池 3 台 FREE；⑦**P7 两处缺口 14/14**（`.local/aredesign/evidence/p7gap-verify.json`）：学院资产员合法台账字段 200 真落库、责任字段/原值/来源不可直改（409/保留）、跨学院 404；草稿 `TRANSFER_EDIT` 可见可改、旧版本 409、teacher 403、同学院资产员 200 | 遗留：①`env_variant` 端到端恢复仍未验证（只重建 `variant_v1`）；②盘亏核销/`closeByApprovedLoss` 属 P9，P8 只到待办理 LOSS + 持续追踪；③`ASSET_SELF_APPROVAL`/行级 `INVENTORY_SELF_VERIFY` 为防御分支（能力矩阵不可同时具备 submit+approve，且 P8 不改派）；④附件未接 P11 受控文件分类，导出仅 CSV；⑤Worker 用例 `lab2=51` 为构建期常量，P12 重生演示数据需同步；⑥`create_worker_cases_p8.py` 轮询未处理 `TOKEN_EXPIRED`（任务照跑，脚本 exit 1） |
| P9 处置核销 | 完成（2026-12-08） | BE：`063_aredesign_p9_disposal.sql`(+rollback)、`064_aredesign_p9_menu_perms.sql`(+rollback)、`065_aredesign_p9_fixtures.sql`(+rollback)、`AssetDisposalServiceImpl/Controller`、`AssetDeviceHoldServiceImpl/AssetDeviceUseController`、`IAssetLoanService.closeByApprovedLoss/recordLiability`、`AssetFinanceRecord` WRITEOFF 关联、P8 pending_loss 回填与差异 RESOLVED、`AssetDeviceMapper.markDisposalPending/restoreLifecycleRegistered/markDisposed`、可用性排除普通 hold 且 RETIRED→STOPPED；FE：`asset/scrap/{index,detail}.vue`（两条路线/当前责任人/鉴定依据/审批进度/退出证据/核销记录/`allowedActions`）、设备详情使用控制、借用责任卡、`api/asset/disposal.js`；PF：`test_disposal.py`(10)、`create_worker_cases_p9.py`、快照重建 | ①`pytest scripts/verify/sut_a_redesign -q` → **129 passed**；②Worker **task 109 / case 50+51 PASS，378/378 步**（SCRAP 全链 134 步；盘亏→LOSS→核销 + 借出遗失→CLOSED_LOSS→核销 244 步），终局：D01/D02 RETIRED、WRITEOFF 各 1 条 CONFIRMED、pending_loss WRITTEN_OFF、INVENTORY_LOSS 释放、差异 RESOLVED、借用 CLOSED_LOSS 且 `actual_return_time=NULL`/责任 OPEN→RESOLVED、LOSS 无 handover 行，6/6 截图非空白（`.local/aredesign/evidence/worker-p9-task109.json`）；③迁移演练库 apply→re-apply→rollback→re-apply exit 0，已应用 4 个 A 库与 `snapshot_v1`；④P8 的 PENDING_LOSS 在创建/学院批准后仍为 PENDING_LOSS（测试断言），只有校级 LOSS 批准推进 | 残余（不阻塞 P10）：①旧 `asset_device_scrap` 历史行只读保留，未补鉴定/审批/核销人（按契约不编造）；②“学校资产经办组织实物交接”当前允许学校经办或该室负责人登记交出，独立确认必须换人；③设备停用/恢复未进 Worker（pytest 已覆盖），P10 安全暂停接入后再补页面链路；④完整演示数据仍留 P12 |
| P10 设备安全 | 完成（2026-12-08） | BE：`066_aredesign_p10_safety.sql`(+rollback)、`067_aredesign_p10_menu_perms.sql`(+rollback)、`068_aredesign_p10_fixtures.sql`(+rollback)、`AssetSafetyServiceImpl/Controller` 重写、`AssetSafetyIssuePhotoController`（phase + 去裸路径 + 对象级授权）、`P10Command`、`AssetSafetyMapper`/XML、`AssetSafetyIssueAttachmentMapper`(+phase)、`AssetRoleCapabilities`(SAFETY_READ/RECTIFY/ASSIGN/RECHECK)、`AssetAuthorization`(SAFETY_READ 进 ASSIGNEE、SAFETY_RECTIFY 进 STRICT)、`AssetPeopleService/Controller`（purpose=assignee 按 SAFETY_ASSIGN + SAFETY_RECTIFY）、`AssetAvailabilityServiceImpl`（安全来源在 STOPPED 时报 RESTRICTED 并带出隐患）、`AssetErrorCodes`/`AssetBizException`/`CommandReceipts`；FE：`asset/safety/{index,check-drawer,issue-drawer}.vue` 重写/新增、`api/asset/safety.js`；PF：`test_safety.py`(12)、`create_worker_cases_p10.py`、`clean_worker_p10.py`、`prepare_accounts.py`(safetydual)、快照重建 | ①`pytest scripts/verify/sut_a_redesign -q` → **141 passed**（P9 基线 129 + P10 12），`bootstrap_env.py --all snapshot_v1` 恢复后自检再跑仍 141；②**Worker task 119 / case 52+53+54 PASS，834/834 步**（339+263+232，354s，单 Worker 串行），终局 A：三口隐患全 CLOSED、复查人全为 inspector、`recheck_by=rectification_by` 计数 0、活动安全限制 0、设备 READY 且 lifecycle 未动、事件 ≥12 且 H 隐患 ASSIGN/START/SUBMIT/RECHECK_PASS/PAUSE 各 1；B：`CLOSED`+`rework_count=1`、独立复查、本条限制释放、**借用仍 BORROWED/`actual_return_time` 空/无 LOSS 关联、LOAN 占用仍 ACTIVE(release_seq=0)**、影响快照 2 条（借用 BORROWED + 暂停前已批准预约 APPROVED）、二次 SUBMIT+一次 REJECT+一次 PASS（pytest 另覆盖预约快照）；C：活动 hold 0、安全限制在暂停期间有效、普通恢复后仍 STOPPED、复查通过后 READY、两条 hold 都留释放记录、restriction 行唯一；834/834 截图 URL 属 18090 且非空白（`.local/aredesign/evidence/worker-p10-task119.json`）；③迁移演练库 apply→rollback→re-apply 全 exit 0，已应用 4 个 A 库与 `snapshot_v1`；④清理 `remaining_total=0`，三台夹具 READY、活动 restriction/hold/占用 0 | 残余（不阻塞 P11）：①历史 OPEN 隐患 95—99 是 P10 之前的演示遗留，未补指派/整改人，页面按新状态机处理（可指派可整改），P12 重生演示数据时统一清；②`asset_people` 的整改候选人角色集合是 SQL 常量（technician/lab_manager），能力表再调整时要同步（`test_rectifier_options_*` 会先红）；③受影响业务只登记预约/借用/使用三类，未含「已批准未交出的预约冲突」自动改期（要求里没有）；④完整演示数据仍留 P12 |
| P11 界面档案 | 完成（2026-12-08） | BE `6e2423dd`（069/070/071 + 文件受控根/档案预览/ZIP/配件履历/报表金额/工作台 + 菜单收口）；FE `60e19b5`（工作台/技术档案两页签/受控预览/配件履历/报表四卡/旧深链/P10 `safety-action-error`）；PF `049ed74`（`test_documents_reports_ui.py`、`create_worker_cases_p11.py`、`clean_worker_p11.py`、`probe_p11_ui.py`、`migrate_asset_files.py`、`probe_p11_profile_exposure.py`、文档） | ①`pytest scripts/verify/sut_a_redesign -q` → **147 passed**（P10 基线 141 + P11 6），`bootstrap_env.py --all snapshot_v1` 重建→恢复→自检 PASS；②关闭前匿名 `/profile/asset/1/...`=200（`p11-profile-exposure.json`），关闭后 `/profile/{asset,inventory,safety,secure}/**`=404、`/profile/upload/**`=200、`/common/download/resource` 旁路拒绝；文件迁移 dry-run→apply 证据 `p11-file-migration-*.json`；③`test_documents_reports_ui.py` 6 条：借用者只见 MANUAL、合同/发票/财务/未知类型 元数据·预览·缩略图·下载全拒、ZIP 混入越权整批拒绝且全合法返回真 zip、clerk101 正向下载字节一致、跨院/设备不匹配/撤权后旧 token 拒绝、报表金额增量与维修费用不翻倍、CSV 公式 `'=` 转义、auditor/admin 导出 403、finance 200、admin 工作台空、深链进真列表、重复菜单 0；④**Worker task 123 / case 55+56+57 COMPLETED，3/3 PASS，231/231 步 PASS**（88+89+54，2m4s）：A 学生工作台→技术档案→合同预览 403 `ASSET_FORBIDDEN`、MANUAL 200 `%PDF`、列表无 `storagePath`、撤权后同 token 404；B clerk101 工作台→真实购置四节点审批 1111.00→上传 MANUAL+CONTRACT→下载/预览 `%PDF`→报表四卡=summary 接口→CSV 含「非银行/1111.00」；C finance 工作台→报表四卡+CSV→配件页→WRITEOFF 0/0 与 4 个不同审批人；9/9 抽样截图非白且 URL 属 18090，证据 `.local/aredesign/evidence/worker-p11-task123.json`；⑤`probe_p11_ui.py` **23/23**（`P11UI202934-probe.json`）：403 `[ASSET_FORBIDDEN] 该动作只能由当前被指派人员执行`、409 `[ASSET_VERSION_CONFLICT] 该隐患已被他人处理`，失败后面板/按钮按 `allowedActions` 收口（403 收、409 保留），刷新后已闭环无动作；学生合同 403/技术资料 200 PDF、clerk101 下载真实字节、finance CSV 三处 sha256 一致、旧深链重定向、配件页可见；20 张截图非白；⑥迁移演练库 `ry_asset_p11_rehearsal` 069/070/071 apply→rollback→re-apply 全 exit 0，已应用 4 个 A 库与 `snapshot_v1`；FE `npm run build:prod` exit 0 | 遗留：①P10 动作失败后面板收口依赖 `syncPanelWithActions()`（本轮补，probe 已验证 403 收/409 保留）；②配件来源仅校验 REGISTRATION/DISPOSAL/MAINTENANCE/LOAN/PURCHASE/PROCUREMENT，RECEIPT/ACCEPTANCE/INVENTORY 白名单内但无可验证落点（带 ID 409 提示）；③`/asset/workbench` 菜单 2000 未授 auditor/inspector（两岗位工作台本就为空）；④维修页/安全页不自动读 `route.query` 预填筛选（深链接口有效，页面需手点）；⑤`seed_asset_domain.py` 仍写旧 `{profile}/asset|safety`，P12 重生数据时改 `secure/` 或重跑迁移；⑥`asset_device_document.accessory_quantity` 保留兼容，页面已不再当实物真相；⑦审计只读敏感档案已授 `DOCUMENT_READ_SENSITIVE`，但导出仍 403（A32） |

| P12 迁移验收 | 完成（2026-12-09，A19 收尾后） | BE `5711dab6`+`7900958b`+`71014478`+`b1a54571`+`080bc8ca`+`f8ebbab2`（A19 主体/工作台收口/首跑修复/参与人可见性/实验室 college_id/盘点候选人）；FE `11d62d9`+`42c6e72`（借用校内外两套表单/审批进度/担保/签收卡）；PF 本轮 commit（Worker 按租用环境绑定/探针/清理 --env）；`073/074` 迁移 | ①`pytest scripts/verify/sut_a_redesign -q --ignore=...test_p12_env_binding.py` → **182 passed**（166 基线 + A19 16）；`test_p12_env_binding.py` 单独 **3 passed**（task 180/181/182）；②`scripts/Verify.ps1` exit 0（ruff/平台 426/前端 25/secret/构建）；③演示数据两遍 `--confirm` contentDigest 相同（`40eee529…`，含 11013 跨院/11014 校外）；④四库结构 `50978d15…` 一致；`snapshot_v1=a1c24973…`（seed `demo-a19-v1`，71 文件）、`variant_v1=cd18a29c…`；⑤Worker **task 155**（case 61 127/127 + case 62 187/187）、**task 170**（P8 4/4，917/917 步，真翻页 20/5）、三环境绑定 3/3；⑥A19 pytest 16 条；⑦`clean_worker_a19.py` 三环境 dry-run `marks=[]` | 遗留：盘点候选人接口未区分 checker/verifier（verifier allow-create + DB 断言）；借用 PENDING_* 列表 N+1；`amend` 不重开审批；借用附件无内容类型白名单；A15 仍不适用 |

接续摘要最多保留当前一个阶段：当前工作目标、实际修改文件、最近真实命令及结果、下一条命令、未解决问题。敏感配置/备份/大段日志只给 `.local` 路径。普通实现决定在对应阶段或规格原处修订并注明理由，不堆一份平行设计和第二份流水日志。

## 14. 执行者的完成报告模板

```text
当前阶段：P?，状态：完成/待验收/阻塞。
已实现的用户行为：谁在什么条件下能完成什么操作。
权限与数据：增加/收紧了哪些规则；迁移编号、适用库和回滚/备份位置。
验证：实际命令、exit code、业务/角色/并发结果；Worker 任务 ID；证据路径。
未验/遗留：明确列出，不能把编译通过写成业务通过。
Git：三个仓库各自的提交或未提交文件，不夹带原有无关修改。
下一步：下个阶段及第一条具体动作。
```

全部完成时附 A01—A37 的简表映射到证据，不用粘贴大量日志。不要报告“功能基本齐了”或用总通过率掩盖未实现的必需业务。








