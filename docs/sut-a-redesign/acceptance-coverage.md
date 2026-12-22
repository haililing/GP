# A 系统：逐功能页面验收覆盖表（P13 本轮）

> 维护规则：**只记实际在浏览器里点过的**。每个功能行必须能追到「哪个账号、哪条页面路径、点了什么、
> 看到什么、证据文件」。未测、受阻、失败都写明，不用通过条数代替覆盖。
> 证据分两类：`probe:*` 是直接浏览器取证（AGENTS.md 规则 8，不是平台任务证据）；
> `worker:*` 才是平台 Worker 任务证据。本轮重跑/新增的都是 probe 类。

## 0. 本轮基本信息

| 项 | 值 |
|---|---|
| 日期 | 2026-12-09 ~ 2026-12-10（第三批：12-10 00:30–04:30，产品缺陷修复 + 未测分支补测 + Worker 复跑；第四批：12-10 14:00–15:40，审批待办池判据收口 + 校准计划停用/到期筛选 Worker 用例 + 分进程全量回归） |
| 环境 | env_a `http://127.0.0.1:18090`（API 18092，库 `ry_asset_env_a`）；env_b/env_variant（18093→18094、18095→18096）后端同步重建并在线；三套库在恢复/探针写入时经 `GET_LOCK('gp_sut_env')` 串行 |
| 账号来源 | `.local/a-redesign-runtime.json`（25 个别名；口令不落文档/截图/日志） |
| 浏览器 | Playwright Chromium headless，每岗位独立 context，1440–1500×950 |
| 事故起点 | 用户登录系统管理员 `admin` 后，侧边栏业务入口点开即 403 |

## 1. 本轮已修缺陷（含复测）

| 编号 | 现象 | 判定 | 修复 | 复测证据 |
|---|---|---|---|---|
| D1 | `admin` 侧边栏能看到全部 A 业务菜单，点开 24/49 个页面返回 `403 ASSET_FORBIDDEN`（设备台账、借用、验收、建账、调拨、报表、维修等） | 缺陷：菜单入口与真实业务能力不一致（admin 是 RuoYi 超管，`*:*:*` 通过菜单层，但没有 A 业务角色）。**不是**合法越权拒绝——页面没有「无业务权限」空态，只弹红条 + 空表 | 前端 `assetMenuAccess.js` + `permission.js`：注册路由与渲染侧边栏前按 `/asset/context.capabilities` 收口 A 业务菜单；深链兜底回首页并提示。后端逐接口鉴权一条不动 | `probe_menu_matrix.py`：admin 菜单 49→17 项、bad 24→0；25 个账号全部 bad=0（`menu-matrix/20261209-162127-summary.json`） |
| D2 | 设备台账页对「有 DEVICE_READ、无基础资料菜单」的岗位（appr101/inspector）弹 `Access Denied`：`/asset/category/list`、`/asset/department/options` 403 | 缺陷：业务页对共用字典调了受菜单权限保护的接口 | 新增 `GET /asset/category/options`（登录可读，只回 id/名称/编码）；`/asset/department/options` 放宽为登录可读；台账/验收/建账/建账详情改用 `categoryOptions()` | 门禁证据：appr101/inspector 设备台账 bad=0；接口实测 200 |
| D3 | 业务授权页：admin 与无申请能力账号看到「发起授权申请」「通过」「撤销」按钮，点击必 403 | 缺陷：按钮只看菜单权限（`v-hasPermi`），admin 超管恒真 | 页面按钮改按 `/asset/context.capabilities`（GRANT_APPLY/APPROVE/REVOKE）收口，保留 `v-hasPermi` 双重条件 | `probe_b1_grant_ui.py` 第 6 步：teacher01/admin 的 create/approve/revoke 计数全 0；`probe_p1_ui.py` 10/10（含 admin 无审批按钮） |
| D4 | 业务授权可给「未持有该角色」的账号申请并批准，批准后不生效（`selectActiveGrantScopes` 要 join `sys_user_role`），留下永远不生效的哑单 | 缺陷：缺提交前校验；页面让用户选任意角色 | 后端 `apply` 增加 `countUserRole` 校验（409 说明先配角色）；`/beneficiaries` 返回受益人已持有角色；前端角色下拉只列已持有角色，切换受益人自动清理 | `probe_b1_grant_ui.py` 6/6（给已有 `asset_college_clerk` 的 noscope 补学院范围 → scopes 变化 → 撤销后恢复） |
| D5 | finance 等岗位侧边栏残留「基础资料」空目录，点开空白 | 缺陷（体验）：空目录未收口 | `filterAssetRoutes` 对 `Layout/ParentView` 且无子项的路由一并移除 | 门禁证据：finance 菜单 15→8 项 |
| D6 | 所有学院单据提交时 409「节点『财务额度核验』没有合格的审批人」，即使财务账号有有效 SCHOOL 授权 | 缺陷：`ApprovalRoutePlanner` 的 FINANCE 节点只查 COLLEGE 范围，忽略 business-spec §3.2 允许的「显式 SCHOOL」财务 | FINANCE 的 `hasCandidate`/`canHandleNode` 同时接受 college 与 school 范围的财务 | `probe_p2_ui.py` 5/5、`probe_p2_closeout_ui.py` 11/11（修复前均在提交处 409） |
| D7 | 学生打开技术档案页，设备下拉 20s 无候选、页面无「没有可查看设备」空态 | **缺陷（读取）**：不是单纯缺空态——学生与门禁实验室有有效成员关系、单台设备/档案接口 200 可读，但设备候选走 `/asset/device/list`（台账范围为空），成员关系被漏掉；页面又把「空候选」显示成「请选择设备」，掩盖了候选关系遗漏 | 后端新增 `GET /asset/device/options`（管理范围 ∪ 有效实验室成员关系，scope=NONE/LAB/MEMBER/SCHOOL）；前端技术档案改用它，`scope=NONE` 显示明确空态并禁用下拉，读取失败仍走错误提示；`searchDeviceOptions` 的台账语义不动 | `probe_p11_ui.py` 复跑 **24/24 PASS**：S05 学生 8067 选中并见 MANUAL（接口只回 19065）；S05B teacher102 无合法设备 → 空态「当前账号没有可查看技术档案的设备（设备档案按管理范围或实验室成员关系开放）」且下拉禁用。证据 `P11UI181628-probe.json` |
| D8 | `test_p12_env_binding.py` 在 env_variant 报「快照标识 …_XD86797012635351 ≠ 用例标识 …_695199」 | **测试缺陷（抖动）**：运行期把随机 runKey 拼在标识后；`MARK_PATTERN` 贪婪匹配，runKey 恰好数字开头时把后缀算进标识（env_a/env_b 的 runKey 含小写字母，所以此前没暴露） | `_mark_in_text` 统一剥掉 `_XD<hex>` 后缀再取最长匹配；产品与快照数据无关 | 12-10 分进程复跑 `test_p12_env_binding.py` **3/3 PASS**（与常规回归分开跑，见 §2.8） |
| D9 | 角色矩阵：7 个菜单 / 22 个（角色,菜单）组合「持有菜单权限、后端接口 200、侧边栏却没有」，深链也被守卫回首页 | **缺陷**：`AssetRoleCapabilities` 比 `sys_role_menu` 窄；后端这些列表接口的 `@PreAuthorize` 就是菜单 perms，导致「持有菜单=后端放行」，前端按能力整条收掉 → 用隐藏合法入口掩盖能力表缺项 | 按业务职责补齐只读/岗位能力：lab_manager PURCHASE_*/FUND_READ；teacher/clerk/appr FUND_READ；school clerk/approver PLAN_READ/CALIBRATION_READ/SAFETY_READ；technician INVENTORY_READ；lab_manager CALIBRATION_EXECUTE；finance 审批菜单按 FUND_VERIFY；另补 `/asset/approval` 对 PURCHASE_READ 的 hidden 兜底路由与审批按钮（D10）。technician 盘点页 403 改调 `/asset/lab/options`（不授 2301） | `probe_role_menu_matrix.py` **post3 矩阵**：25 角色「隐藏但接口 200 = 0、可见但 403 = 0、期望可见但隐藏 = 0」；Admin 13 项（9 系统 + 3 基础资料 + 业务授权）。证据 `role-menu/20261209-post3/`；Worker task 213 PASS |
| D10 | A06/A07：`FUND_OWNER`（经费负责人确认，teacher01）页面不可达，打开 `/asset/approval` 被守卫退回 `/index` | **缺陷**：菜单 3111 未授 teacher，后端 `AssetApprovalTaskController` 注释明确「经费负责人/论证组长的责任人可能没有审批菜单」，但前端没有兜底路由、按钮按 `asset:approval:decide` 收口 → 有任务无入口 | 权限 store 对有 PURCHASE_READ/FUND_VERIFY/审批能力的账号补 hidden `/asset/approval` 路由；审批页通过/退回/驳回不再按菜单权限收口（list 只返回本人可批任务，decide 服务层仍校验） | teacher01 实测能打开审批页（空列表正常）；P2THR B1/B2 的 FUND_OWNER 页面通过，Worker 255 全链通过——先前的「待验证」已关闭 |
| D11 | P9 处置：DRAFT 阶段页面同时给「申请撤销」「提交审批」，点击必 409（`ASSET_DISPOSAL_STATE` / `ASSET_DISPOSAL_APPRAISAL_REQUIRED`） | **缺陷（UI）**：`allowedActions` 的 DRAFT 分支无前置判断 | DRAFT 不再给 CANCEL_REQUEST；SUBMIT 要求 `appraisalAt` 非空 | `probe_p9_ui.py` 复跑 step68 转 PASS；另补终态卡（CANCELLED/REJECTED）与学院驳回节点写入（见 D15） |
| D12 | 保养/校准 6 条：负责人候选空、REVIEW 按钮缺（保养/校准，ref 无 labId）、technician 校准列表恒空、FAIL 限制不被后续 PASS 解除、保养 IN_PROGRESS 不阻断预约 | **缺陷（读取/状态）**：候选按 DEVICE_EDIT 解范围；`canAs` 的 ref 丢 labId；`release` 按 record_id 精确匹配；startTask 未建限制；PASS 释放曾按「设备类型」无差别清空 | people options 改 PLAN_MANAGE；decorate 补 labId；**校准 PASS 只解除该次校准项目/来源覆盖、且证书有效期覆盖到期的 CALIBRATION 限制**（`releasedByCalibrationProject`），不动维修/安全等其它来源限制；startTask 建 MAINTENANCE_PLAN 限制、复核 PASS 释放并参与 STOPPED；lab_manager 增加 CALIBRATION_EXECUTE | `probe_p6_calibration_split_ui.py` **14/14 PASS**：设备 8035 同时挂 FAULT_REPORTED（维修）与 CALIBRATION_FAILED（校准），完成一项校准并复审后只有 990101（本次 PLAN 来源）被释放，990001 与另一条独立校准要求 990102 仍在，`asset_use_control` 仍 BLOCKED；`probe_p6_care_ui.py` 保养侧 12 项全绿 |
| D13 | 校准证书：技术员在「提交校准记录」里选不到任何证书附件，上传也 403 | **缺陷（职责错位）**：证书原来走设备档案文档接口 `asset:device:document:add` + 设备写范围，技术员只有被指派计划的执行权，没有设备写权限 | 新增专用入口 `POST /asset/calibrations/{planId}/certificate`（`asset:calibration:record`），按计划解析设备与实验室、按实验室/指派人鉴权后落 `asset_device_document`（`insertForAuthorizedSource`）；前端记录弹窗「证书附件」改为直接上传并回填路径 | `probe_p6_calibration_split_ui.py`：tech02 上传 200、plan 记录写入 `certificate_path`、`asset_device_document` 1 行（dispose 时同路径清理）；兼容旧路径仍可用 |
| D14 | P6-02 工单列表同一张任务出现两行（`[data-testid=plan-task-row-{id}]` 命中 2 元素，SCOPE_AMBIGUOUS） | **缺陷（后端查询扇出）**：`AssetMaintenanceMapper.selectTaskList` 左连 `asset_maintenance_execution` 且复核轮次 >1 时一行变多行 | 改为按 `max(execution_id)` 的相关子查询取「当前执行」，列表恒一行；页面/接口双重复核 | 接口 `GET /asset/maintenance/plans/{id}/tasks` 返回 1 行；`probe_p6_calibration_split_ui.py` 中该断言同步回到 `== 1`（不再用 `>=1` 兜底） |
| D15 | 借用矩阵（担保/催还/归还/报失/受限设备拒绝）只有接口，没有页面操作证据 | **未测→已补**：设备占用/资格/担保/归还核验都没有页面级覆盖 | 新增夹具 `sql/fixtures/ai_auto_test/080_aredesign_ai_auto_test_loan_matrix.sql`（设备 8097、逾期借用 `AI_AUTO_TEST-LOAN-1`、占用行）+ 探针 `probe_loan_matrix_ui.py` | **58/58 PASS**：担保人拒绝→SPONSOR_REJECTED、催还只对逾期且 `remind_count` +1、借用人页面提交归还申请→RETURN_PENDING、核验选「未收到实物」→回 BORROWED 且占用不释放、报失只 `LOSS_REPORTED` 且下一步责任转 DISPOSAL（借用人无 LOSS 认定权限）、受限设备 8035/8019/8014/8015/8030/8037 在候选列表中对 student01/teacher01/student02 全部不可选 |
| D16 | 处置附件（鉴定报告/损失说明/交接凭证）页面无上传/下载 | **未测→已补**：缺页面入口 | 处置详情页新增附件卡片（类型/文件/名称/上传人/上传/下载），接口 `GET|POST /asset/disposals/{id}/documents[/upload]`、`GET …/{documentId}/download`，按处置单对象鉴权（query 权限即可读，`DOCUMENT_UPLOAD` 才可传） | `probe_disposal_document_ui.py` **11/11 PASS**：上传 PDF 后列表 0→1、库 `asset_disposal_document` 1 行、磁盘 `uploads_a/secure/asset/17002/*.pdf` 字节一致、页面下载与接口下载内容一致、无 `DOCUMENT_UPLOAD` 的 `dual` 只见表格无上传区；探针自清 0 残留 |
| D17 | 学院审批人只要持有 `COLLEGE` 角色就无条件进入 NECESSITY 待办池；待办/工作台/`allowedActions`/`decide` 判据不一致 | **缺陷（越权候选）**：`ApprovalEligibility` 给 `ROLE_COLLEGE_APPROVER` 无条件加 `NECESSITY` 规格，待办查询按规格匹配而不管实验室负责人关系；学院审批人因此既批必要性又批学院批准 | `ApprovalEligibility.matchesNecessity`：负责人存在且可用时**只认**「实验室负责人 + 本人」；负责人为空、是申请人或代填人时才允许同学院 `ROLE_COLLEGE_APPROVER` 独立替代。候选 SQL 的 `necessitySubstitute` 同步加负责人/申请人条件；待办 SQL 保留「有指派只认指派」；`allowedActions` 与 `decide` 共用同一 `matches` + 独立/自批闸 | `test_purchase.py` **12 passed**（新增：正常负责人独占、跨院 404、兼岗 dual 在 COLLEGE 未指派可见并通过、改派后原审批人无待办且 decide 404）；`test_p2_closeout.py` **9 passed**（转派/独立/原审批人失去待办）；页面 `NECSUB20261210_1536`：负责人=申请人时路由把 NECESSITY 指派给 appr101，appr101 页面见「实验室必要性」并通过 200→FUND_OWNER，同学院合资格但未指派的 dual **0 行**、跨院 appr102 **0 行**，清理 0 |

## 2. 覆盖表

状态：`✅ 已页面操作` / `⚠️ 部分` / `❌ 未测` / `⛔ 受阻`。

### 2.1 入口、身份与首屏

| ID | 功能 | 角色 | 页面路径 | 实际操作 | 实际结果 | 证据 |
|---|---|---|---|---|---|---|
| E01 | 登录与首页 | 25 个别名 | `/index` | 真实登录 → 首页渲染 → 侧边栏树 | ✅ 全部通过，无 403/白屏 | `menu-matrix/20261209-162127-summary.json` |
| E02 | 菜单入口与能力一致 | 25 个别名 | 全部侧边栏叶子 | 逐项导航 + 抓 4xx/5xx + `body.code` + 持有菜单/能力/接口三方比对 | ✅ 25/25：隐藏但接口 200=0、可见但 403=0；463 次导航仅修复前 2 次 4xx（technician 盘点页，已修） | `role-menu/20261209-post3/role-menu-matrix.md` + 25 张侧边栏截图 |
| E03 | 深链收口 | admin | 被收口的业务 URL | 直接访问 | ✅ 回首页并提示「当前账号没有该业务入口」 | `P7UI…-probe.json`（admin 深链步） |
| E04 | 业务授权入口对 admin | admin | `/business-grant` | 打开页面 | ✅ 可读、空列表、说明文案；无发起/审批/撤销按钮 | `b1-grant-*.json` 第 6 步 |

### 2.2 业务授权

| ID | 功能 | 角色 | 页面路径 | 实际操作 | 实际结果 | 证据 |
|---|---|---|---|---|---|---|
| G01 | 发起授权申请 | clerk101 | `/business-grant` → 发起 | 选受益人（远程搜索）、角色、范围、日期、理由 → 提交 | ✅ 提交成功、列表 PENDING | `b1-grant-*.json` |
| G02 | 授权审批 | schappr | 同上 → 通过 | 筛选待审批 → 通过 + 意见 | ✅ APPROVED | 同上 |
| G03 | 授权生效 | noscope | `/asset/context` | 批准后读 scopes | ✅ 新增 COLLEGE 范围 | 同上 |
| G04 | 撤销授权 | schappr | 已批准行 → 撤销 | ✅ REVOKED | 同上 |
| G05 | 撤销即时失效 | noscope | `/asset/context` | 撤销后读 scopes | ✅ 回到原状 | 同上 |
| G06 | 学院审批人不能批授权 | appr101 | `/business-grant` | 打开页面 | ✅ 审批按钮 0 | `p1-ui-acceptance-P1UI2C2990.json` |
| G07 | 跨院不可见 | clerk102 | `/business-grant` | 打开列表 | ✅ 看不到学院 1 的单据 | 同上 |
| G08 | 未持有角色不能申请 | lab_user01 | 页面角色下拉 | 选受益人 | ✅ 角色下拉为空（后端 409 兜底） | `b1` 负例 |
| G09 | 校级代申请（SCHOOL 范围） | schclerk → schappr | `/business-grant` | 给 finance/procure/inspector/safetydual/dual 申请并批准 | ✅ 5 条全部 APPROVED，scopes 生效 | `b1-grant-*-keep.json` ×4 + finance |

### 2.3 购置与审批

| ID | 功能 | 角色 | 页面路径 | 实际操作 | 实际结果 | 证据 |
|---|---|---|---|---|---|---|
| P01 | 购置申请创建/保存草稿 | teacher01 | `/asset/purchase` → 新建 | 填标题/实验室/经费/用途/明细 → 保存 | ✅ 列表出现草稿 | `p2-ui-acceptance-P2UI70CA1A.json` |
| P02 | 提交审批 | teacher01 | 列表行「提交」+ 确认 | ✅ IN_REVIEW | 同上 |
| P03 | 必要性审批 | lab_manager01 | `/asset/approval` → 通过 | ✅ 节点推进 | 同上 |
| P04 | 财务经费页 | finance | `/asset/fund` | 打开 | ✅ 页面渲染（该探针 5/5） | 同上 |
| P05 | 代填本人确认 | teacher01 | `/asset/purchase` | 打开代填单 → 确认 | ✅ canConfirm 变 false | `p2-closeout-ui-P2UIEBD2D4.json` |
| P06 | 确认后提交 | teacher01 | 同上 | 提交 | ✅ IN_REVIEW | 同上 |
| P07 | 论证组队/成员表态 | clerk101 | 购置详情 | 组队 2 人 + 表态 | ✅ READY、已表态 1 人 | 同上 |
| P08 | 任务转派 | appr101 | 审批详情 | 转派 | ✅ 指派 184、转派次数 1 | 同上 |
| P09 | 已批准单取消 | teacher01 | 列表「取消申请」 | ✅ CANCELLED、预占 RELEASED | 同上 |
| P10 | 门槛/论证/校级 | teacher01/lab_manager01/dual/finance/appr101/schappr | `/asset/purchase`、`/asset/purchase/detail/:id`、`/asset/approval` | 按现行策略 5 笔：99999.98 / 100000.00 / 100000.02 / 5000+进口 / 5000+受控；逐节点页面通过；B2 论证三段（未组队/提前结论 409/全员表态后结论）；校级出现/不出现 | ✅ 93/93 PASS（B1/B2 全链页面，FUND_OWNER 页面通过）；策略 `PURCHASE_DEFAULT_V1 v1` 运行期读库；清理 0 | `p2-threshold-ui-P2THR20261209_191632.json` + 9 张截图 |
| P11 | 采购验收 3 个历史 skip | procure/schclerk | `/asset/receipt`、`/asset/acceptance` | 可到货 3 → 序列号行加/删 → 登记 2 台；推进 READY 单元 → 勾选发起验收；PENDING 单旧 pass/fail 停用提示 | ✅ 3 条全部转 PASS（54 PASS/0 FAIL/1 WARN）；WARN 是 D2 到货按钮未按 `acceptance:assign` 置灰 | `p3-ui-P3UI4ECC4F.json` + `p3-ui-P3UI3D3DAC.json` |
| P12 | 必要性独立替代与指派排他 | lab_manager01/appr101/dual/appr102 | `/asset/purchase`、`/asset/approval` | 负责人本人申请 → 提交（路由把 NECESSITY 指派给学院审批人替代）→ appr101 页面通过；同学院 dual 与跨院 appr102 打开待办 | ✅ appr101 1 行「实验室必要性」、通过 200→FUND_OWNER；dual 0 行、appr102 0 行（显式指派排他）；工作台待办复用 `approvalService.selectTasks`，与列表/`allowedActions`/`decide` 同一判据；清理 0 | `NECSUB20261210_1536.json` + `test_purchase.py` 12 passed |

### 2.4 采购、验收、建账、财务、保管

| ID | 功能 | 角色 | 页面路径 | 实际操作 | 实际结果 | 证据 |
|---|---|---|---|---|---|---|
| C01 | 采购列表/详情/合同复核对话框 | schclerk/schappr | `/asset/procurement` | 打开列表、详情、复核对话框 | ✅ 43 pass / 0 fail / 3 skip（skip 因当前无「可到货>0」行与待验收单） | `p3-ui-P3UI6E2248.json` |
| C02 | 到货登记页 | procure | `/asset/receipt?procurementId=…` | 打开、看合同行/单元/到货单 | ✅ 页面正常；当采购在 procure 范围外时 404（范围拒绝） | 同上 |
| C03 | 供应商页 | schclerk | `/asset/supplier` | 打开、新增对话框 | ✅ | 同上 |
| C04 | 验收页与候选面板 | schclerk/clerk101 | `/asset/acceptance` | 打开、发起验收对话框 | ✅ 候选面板在、按钮按 perms 收口 | 同上 |
| C05 | 建账/财务/保管 | clerk101/finance/lab_manager01 | `/asset/registration`、`/asset/finance-record`、`/asset/custody` | 打开页面、财务登记对话框、发起点按权限出现 | ✅ 11/11 | `P4UI170537-probe.json` |
| C06 | 建账候选与设备台账维度 | clerk101 | `/asset/device` | 打开台账看保管/来源/生命周期列 | ✅ | 同上 |

### 2.5 使用、借还与维修

| ID | 功能 | 角色 | 页面路径 | 实际操作 | 实际结果 | 证据 |
|---|---|---|---|---|---|---|
| U01 | 预约与使用记录 | teacher01/student01/lab_manager01 | `/asset/reservations`、`/asset/usage` | 打开、开始使用入口 | ✅ 41/41 全链 | `P5UI170613-probe.json` |
| U02 | 同院借用闭环 | teacher01/lab_manager01/clerk101 | `/asset/loan`、`/asset/handover`、`/asset/return`、`/asset/loan-return-receive/:id` | 申请→审批→交出→本人接收→归还申请→核验 | ✅ RETURNED、占用 RELEASED、三方落对 | 同上 |
| U03 | 跨院/校外借用 | teacher01/clerk101/lab_manager01/appr101/schappr/finance | `/asset/loan`、`/asset/loan-detail/:id`、归还/续借页 | 跨院申请→担保确认→实验室→学院审批→交出→本人领取→续借（LAB→COLLEGE→SCHOOL）→归还申请→核验；校外开关→校外申请（担保人/单位/证件）→实验室→学院→学校→校外交出签收→担保归还→核验；驳回/取消/越权负例 | ✅ 29/29 PASS；清理 loans/devices/reservations/policy 全 0；0 条观察项（D5/弹窗节点与续借重开已复测） | `a19-flow-ui-20261210-154525/a19-flow-ui.json` + 49 张截图 |
| U04 | 维修闭环 | student01/technician01/lab_manager01 | `/maintenance/order`、`/maintenance/acceptance` | 报修→初诊→费用→开工→提交→退回→返工→验收 | ✅ 23/23，COMPLETED、限制解除 | `P6UI170749-probe.json` |
| U05 | 保养/校准（含指派技师与独立复核） | lab_manager01/lab_manager02/technician02/technician03 | `/maintenance/plan`、`/maintenance/calibration` | 建计划（负责人下拉）→指派执行技师→到期任务→技师开始/提交→另一人页面复核退回→重做→页面复核 PASS；校准建计划→指派→提交 PASS/FAIL→独立复核；设备可用性阻断/释放 | ✅ 保养 12/12、校准拆分 14/14、指派与 C4a 21/21：C4a 已修（新增「校准计划指派执行技师」接口 + 计划列表按负责人或被指派人过滤；未指派同岗位人员列表 0 行、记录 404），M2b/M12a/C6b/C10/M7 全转 PASS | `P6CARE192314-probe.json`、`probe_calibration_assign_ui.py` 输出、`worker-p6-care-task252.json`、task 252（256/256 步） |
| U06 | 校准计划停用与到期筛选（Worker 页面用例） | lab_manager01 | `/maintenance/plan`、`/workbench` | 运行期建到期/未到期两条计划 → 工作台待办 → 切「到期」筛选核对只剩到期行 → 行内点停用 → `POST …/status/DISABLED` 200 → 待办消失、行内「启用」出现 → 切回全部核对两条都在 | ✅ case 67 / task 265 **46/46 步 PASS**（0 fail/0 skip）；停用后 `plan_status=DISABLED`、到期待办 0、未到期行保留；清理后 `CALGATE%` 0 残留 | `.local/aredesign/evidence/worker-calgate-case67-task265.json` |

### 2.6 调拨、盘点、处置、安全

| ID | 功能 | 角色 | 页面路径 | 实际操作 | 实际结果 | 证据 |
|---|---|---|---|---|---|---|
| T01 | 同院调拨 | lab_manager01/lab_manager02 | `/asset/transfer`、详情 | 发起→审批→交出→接收 | ✅ 归属/保管人/位置更新，保管历史带来源 | `P7UI…-probe.json` 17/17 |
| T02 | 跨院调拨拒收退回 | lab_manager06 | 同上 | 拒收→退回→确认收回 | ✅ 归属不变、占用释放 | 同上 |
| T03 | admin 无调拨入口 | admin | 深链 | 直接访问详情 | ✅ 回首页 + 提示 | 同上 |
| I01 | 盘点闭环 | clerk101/lab_manager02/appr101 | `/asset/inventory` | 建任务→基准→自盘→复核→差异→审批→衔接→办结 | ✅ 17/17 | `P8UI171527-probe.json` |
| I02 | 盘点点位负例 | clerk101/lab_manager02 | 同上 | 同人 checker/verifier、在借记盘亏、自批 | ✅ 全部被拦（409/403） | 同上 |
| I03 | 盘点导出 | clerk101 | 同上 | 导出 CSV | ✅ 200 + 内容非空 | 同上 |
| S01 | 处置（SCRAP/LOSS/核销） | lab_manager01/clerk101/appr101/schappr/schclerk/finance | `/asset/scrap`、`/asset/disposal-detail/:id` | 建 SCRAP→鉴定→提交→学院→学校→实物交出→独立确认→财务核销；建 LOSS（盘亏）→鉴定→学院→学校→核销；建 LOSS（借出遗失）→CLOSED_LOSS→核销后责任仍 OPEN；越范围/非鉴定人/未核销/已交出/驳回/取消负例 | ✅ **81/81 PASS**（D11 死按钮修复后复跑，0 FAIL/0 SKIP）：DRAFT 无「申请撤销」、SUBMIT 需鉴定时间；终局 RETIRED/CLOSED_LOSS/责任 OPEN/差异 RESOLVED/限制释放均 DB 断言 | `P9UIP9UI001207-probe.json` + 23 张 `p9ui-*` |
| S02 | 借用人报失（异常上报） | student01 | `/asset/loan-detail/:id` | 页面点「报失」→填写原因→提交；再以同岗位他人/非借用人访问 | ✅ 报失按钮只对借用人本人∧借出中∧未上报下发；提交后 `loss_reported` 置位、事件 `LOSS_REPORT`、`nextOwner=DISPOSAL`，**状态仍是 BORROWED、占用不释放**（不认定损失、不核销）；非借用人看不到按钮且接口 403 | `P9UI185123-probe.json` step 15 + `loan-loss-report` 页面用例 |
| F01 | 安全检查→整改→复查 | inspector/safetydual | `/asset/safety` | 检查→隐患→指派→整改→复查→闭环；403/409 收口；自复查被拒 | ✅ P11 S18–S23 通过 | `P11UI171653-probe.json` |
| S03 | 处置附件（上传/下载/鉴权） | clerk101/dual | `/asset/disposal-detail/:id` | 页面上传 PDF→列表与计数→下载比对字节→换无上传权身份看 | ✅ 11/11：落库 `asset_disposal_document`（分类/名称/1.8KB/上传人 182/相对路径）、磁盘 `uploads_a/secure/asset/17002/*.pdf` 字节一致、下载 200 且内容一致、`dual` 只见表格无上传区；探针自清 1 行 | `probe_disposal_document_ui.py` 输出 + `disposal-document-upload` 页面 |

### 2.7 档案、配件、报表、基础资料、工作台

| ID | 功能 | 角色 | 页面路径 | 实际操作 | 实际结果 | 证据 |
|---|---|---|---|---|---|---|
| D01 | 技术档案上传/预览/下载 | clerk101 | `/asset/technical` | 档案 3 行、合同敏感标记、预览 blob、下载字节 sha256 | ✅ | `P11UI171653-probe.json` S10–S13 |
| D02 | 对象级鉴权 | student01 | 合同/发票/混合 ZIP | 直连 meta/preview/download/ZIP | ✅ 全部 403，ZIP 整批拒绝 | 同上 S09 |
| D03 | 配件页 | clerk101 | `/asset/accessories?deviceId=` | 打开、看表 | ✅ | 同上 S17 |
| D04 | 旧深链重定向 | clerk101 | `/asset/documents?deviceId=` | 打开 | ✅ 重定向到技术档案，不白屏 | 同上 S16 |
| R01 | 报表四卡 + 口径 | finance | `/asset/reports` | 打开、读四卡、导出 CSV | ✅ 四卡有值、含「非银行」、范围一致 | 同上 S14–S15 |
| R02 | 学生工作台/档案 | student01 | `/workbench`、`/asset/technical` | 打开工作台 → 进本人借用 → 技术档案选设备 → 看资料 | ✅ 工作台 1 组 `loan-mine`（本人 BORROWED，nextOwner=我）是合法个人待办，探针改为按归属/分组性质断言；技术档案 8067 可读 MANUAL、合同/发票不可见；teacher102 无合法设备空态+D7 修复 | `P11UI181628-probe.json` S03–S05B |
| B01 | 基础资料 | admin | `/basic/lab`、`/basic/category`、`/basic/dept` | 打开 | ⚠️ 部分：只读巡检，渲染正常，未做写操作（范围限制见 §4.11） | `menu-matrix` |
| B02 | 系统管理 | admin | `/system/*` 10 页 | 打开 | ⚠️ 部分：只读巡检，渲染正常，未做写操作（范围限制见 §4.11） | `menu-matrix` |

### 2.8 平台 Worker 证据

本轮 Worker 证据（全部串行提交，探针结束后才开 Worker）：

| 用例 | 任务 | 结果 | 证据 |
|---|---|---|---|
| P9-01 SCRAP + P9-02 盘亏/借出遗失 | 201 | ✅ PASS（2/2 case，378 步；SCRAP 全链、LOSS 盘亏/CLOSED_LOSS、核销后责任 OPEN） | 平台任务 201 |
| A19-01 跨院 + A19-02 校外借用 | 204 | ✅ PASS（2/2 case，314 步；含续借、担保、三级审批、签收、归还） | 平台任务 204 |
| P13-01 角色菜单与能力一致性 | 213 | ✅ PASS（344 步，10 会话/44 页；四重断言：侧栏文本+页面根 testid+无错误横幅+主接口 200） | 平台任务 213 |
| P2-02 购置门槛/论证/校级边界 | 255 | ✅ PASS（440/440 步全绿；五笔阈值笔 B1–B5 含必要性/经费负责人/财务/学院/论证/校级逐节点页面审批；边界位 `argument_required`/`school_required` 库值断言） | 平台任务 255 |
| P6-02 保养/校准执行与独立复核 | 252 | ✅ PASS（256/256 步，16 板块；被指派 technician02 页面执行、technician03 独立复核、设备 8035+/devices/990101 附件、D12 逐项释放） | 平台任务 252；`.local/aredesign/evidence/task252-result.json` |
| P12-05 校准计划停用与到期筛选 | 265 | ✅ PASS（46/46 步，0 fail/0 skip；运行期夹具建到期/未到期计划 → 工作台待办 → 到期筛选 → 行内停用 200 → 待办消失 → 启用按钮出现 → 全部范围复核；终局 3 条 ASSERT_DB） | 平台任务 265；`.local/aredesign/evidence/worker-calgate-case67-task265.json` |

任务 207/208/212 是恢复窗口内并发写导致的 `ENV_UNAVAILABLE`/`WORKER_ERROR`，不是产品结论；环境已 repair 回 FREE。
第三批（12-10）按修复后的代码重建了两条用例并重跑：P6-02（用例 66，任务 252，**256/256 步 PASS**，16 板块）与 P2-02（用例 65，任务 255，**440/440 步 PASS**）；两条都含真实业务步骤，没有 `ENV_UNAVAILABLE` / 全步 SKIPPED。第四批又补了 P12-05（用例 67，任务 265，**46/46 步 PASS**），覆盖校准计划的页面停用与到期筛选。
常规回归（`scripts/verify/sut_a_redesign`，排除 env-binding）**185 passed in 271.00s**（15:23–15:27，日志 `.local/tmp/pytest-reg-20261210-1523.log`）；`test_p12_env_binding.py` 单独进程 **3 passed in 245.36s**（15:28–15:32，日志 `.local/tmp/pytest-binding-20261210-1528.log`）。两条按「先常规、后绑定」串行执行，均在快照恢复后的 env_a 上跑，没有并发写库。
P13 case 曾因平台把响应体截断到 4000 字符误报 `RESPONSE_NOT_JSON`，已改为小分页 + 长接口只断言 HTTP 200（task 213 转绿）。

## 3. 本轮数据操作（可追溯）

| 操作 | 原因 | 结果 |
|---|---|---|
| `probe_b1_grant_ui.py` 早期版本在「已批准」列表点第一行撤销 | 探针未按单号定位（脚本缺陷） | 误撤销 5 条演示授权（procure/finance/inspector/dual/safetydual） |
| 修复 `probe_b1_grant_ui.py`：单号改由 `reason LIKE 本轮 run_tag` 反查数据库；撤销只认该行；默认按 run_tag 清理本轮授权 | 不能再用「补一条固定 grant」冒充演示授权，也不能撤销列表第一行 | run_tag 精确到时分秒 `B1GRANT<MMDD-HHMMSS>`；无单号直接拒绝撤销；演示授权（FIXTURE 前缀）不参与清理 |
| 撤销早期手工补的 `B1GRANT1209` 临时授权（grant 53–57） | 它们 `valid_to=2026-12-10`、reason 是验收用授权，不是演示基线；保留会让「演示授权」实际依赖手工 grant ID | 已清理（reason LIKE `%B1GRANT%` 计数 0） |
| `bootstrap_env.py --all snapshot_v1 --with-uploads D:\RuoYi-Vue\uploads_a --seed-version demo-a19-v1 --profile a-common --no-pytest` | 重建正确基线：授权来自 `prepare_accounts` 真实申请/批准（FIXTURE 前缀、2026-01-01~2027-12-31），不是手工固定 ID | PASS：快照指纹 `0090e2c9b3d2146c`、82 文件；15 夹具别名 + 11 条 APPROVED 授权（含 procure/finance/inspector/dual/safetydual 各 1）；25 个 runtime 别名全部登录 OK；P2UI 残留 0、B1 残留 0。证据 `init-flow-p13b-20261209-180422.json` |
| 按标识清理 P2UI 残留（1008/1009/1010 DRAFT、1011 IN_REVIEW + approval 23803） | 探针不自带清理；审批中单据必须先取消释放经费 | **已被基线恢复覆盖**：env_a 从 `snapshot_v1` 整库恢复后 `title LIKE '%P2UI%'` 计数 0，经费项目 `approved 2,000,000 / reserved 224,999.99 / committed 180,000.00` 与快照一致；后续 `probe_p2_ui.py` 需加同标识清理（见 §4） |
| P3/P4/P5/P6/P7/P8/P11 探针写入的夹具 | 探针自带按标识清理 | 各探针清理输出 0 残留（P11 复跑：devices/documents/purchases/purchase_versions/safety 全 0） |
| 075–080 号 SQL（校准指派、处置驳回节点、报失/处置文档、三条夹具） | 本轮三处后端行为改动 + 页面验收夹具 | 075–077 为结构/行为迁移（带 rollback）；078/079/080 为夹具，已移到 `sql/fixtures/ai_auto_test/`；`ry_asset_env_a` 应用后 080 自清 0 残留（设备 8097 仅在探针期间存在） |
| 常规回归 + 环境绑定回归（分进程） | 修复后必须整轮回归，且不得与恢复窗口并发写库 | `pytest scripts/verify/sut_a_redesign -q --ignore=test_p12_env_binding.py` → **185 passed / 271.00s**（`.local/tmp/pytest-reg-20261210-1523.log`）；随后 `pytest test_p12_env_binding.py` → **3 passed / 245.36s**（`.local/tmp/pytest-binding-20261210-1528.log`）；两条都在快照恢复后执行，先常规后绑定，串行无并发写库 |
| CALGATE 运行期夹具计划 13001/13003/13004 与停用调试计划 | Worker 用例用运行期 `PICK_DATA` 建计划，任务释放时整库恢复；调试探针另建过 13004 | Worker task 265 释放后 `CALGATE%` 计划 **0 残留**（3 条 ENABLED 为演示/夹具基线）；调试计划 13004 已手工删除，无 DISABLED 残留 |
| NECSUB 独立替代探针单据 | 页面探针建单后需还原经费预占与审批实例 | 探针末尾调用 `clean_purchase_run.py NECSUB20261210_1536`：purchases `[1011]` → `remaining 0`、`leftover 0`；三次重跑均按同一谓词清理 |

## 4. 遗留项与范围限制

1. ~~C4a（technician 校准流程不可用）~~ **已修（页面复测 21/21）**：新增「校准计划指派执行技师」——
   `POST /asset/calibrations/plans/{planId}/assignee`（`asset:calibration:assign`）+ 计划列表按「负责人或当前被指派人」
   过滤（`AssetCalibrationServiceImpl.listPlans` 的 assignee 旁路），未指派同岗位人员既看不到计划也提交不了记录
   （probe 实测 technician01 列表 0 行、记录接口 404）。页面新增 `action-CAL_ASSIGN` 与「执行技师」列。
2. ~~A19-UI-01/02~~ **已修并页面复测（2026-12-10 15:45，29/29 PASS）**：行内审批弹窗改由 `getLoan(id)` 回填真实当前节点
   （X2/X3 实测 `调出实验室负责人` / `调出学院审批`，0 条观察项）；续借深链消费一次即清 `route.query.action`，
   decision 后 `watch` 复位（X7 `dialogReopened=false`，状态 LAB→COLLEGE）。证据 `a19-flow-ui-20261210-154525/`。
3. ~~P9 观察~~ **已修**：CANCELLED/REJECTED 用 `result-status` 终态卡、步骤条按 `instanceStatus` 判终态；
   学院驳回写 `college_approved_by` 与 `COLLEGE` 任务事件，不再污染 `school_approved_*`。
4. ~~P3 到货/验收按钮越权~~ **已修**：到货页与验收页分别按 `acceptance:receive` / `acceptance:assign` 计算
   `canReceive` / `canAssign`，按钮各自跟随 `allowedActions`，不再互借权限。
5. ~~Worker 未闭环（P6-02 / P2-02）~~ **已闭环**：P6-02 task 252 PASS（256 步，16 板块），P2-02 task 255 PASS（440 步）；
   两条都由指定岗位真实页面执行，被指派人执行 + 另一人复核，无降级断言。
6. ~~探针文件未提交~~ **已按路径提交**（不 push）：`probe_p9_ui.py`、`probe_a19_flow_ui.py`、`probe_p2_threshold_ui.py`、
   `probe_p6_care_ui.py`、`probe_p6_calibration_split_ui.py`、`probe_loan_matrix_ui.py`、`probe_disposal_document_ui.py`、
   `probe_role_menu_matrix.py`、`probe_calibration_assign_ui.py`、`seed_p3_ui_fixtures.py` 与 Worker 构建器/清理脚本。
7. ~~环境恢复与并发写~~ **已修**：`scripts/env/dblock.py` 用 MySQL 命名锁 `GET_LOCK('gp_sut_env')` 串行化
   「恢复/初始化 + 探针/用例/bootstrap 的写库」，并加了唯一约束 `uk_formal_301_100(parameter_tag, parameter_value)`。
   本轮按「常规回归 → 环境绑定」两个独立进程串行跑：185 passed / 271.00s + 3 passed / 245.36s，三环境租约全部 FREE。
8. **快照**：`snapshot_v1` 已在初始化来源与附件目录 `uploads_a` 上重建并回写（恢复后 25 别名登录一致），
   `/devices/990101` 校准附件来源已改为随快照携带的样例文件，不再依赖提交记录里的临时路径。
9. ~~学院审批人无条件出现在 NECESSITY 待办池（预置行为）~~ **已修（D17）**：`ApprovalEligibility.matchesNecessity`
   改为负责人关系优先——负责人可用时只认「实验室负责人 + 本人」；负责人为空/是申请人或代填人时才允许同学院
   `ROLE_COLLEGE_APPROVER` 独立替代。候选 SQL 同步；待办查询保留「有指派只认指派」；`allowedActions` 与 `decide`
   共用同一判据。页面证据 `NECSUB20261210_1536`（appr101 作为被指派替代通过、dual 未指派 0 行、appr102 跨院 0 行），
   接口证据 `test_purchase.py` 12 passed + `test_p2_closeout.py` 9 passed。
10. **夹具 SQL 不再混进迁移目录**：078/079/080 是 `AI_AUTO_TEST_*` 夹具数据，放在 `sql/domain` 会被 P12
    「前向迁移不得改业务数据」判红；已移到 `D:\RuoYi-Vue\sql\fixtures\ai_auto_test\`（含 080 的 rollback），
    `sql/domain` 最大号回到 077。P12 迁移演练恢复绿（见 §3）。
11. **范围限制（只读巡检）**：`/basic/lab`、`/basic/category`、`/basic/dept` 与 `/system/*` 10 页本轮只做
    admin 首屏渲染巡检，未做写操作；A 业务链（购置→采购→验收→建账→借还→维修→调拨→盘点→处置→安全）的写路径均由
    对应章节的页面探针覆盖，基础资料的增删改属于平台初始化范围，不在本轮业务验收内。
12. **有依据的 skip**：P3 `C01` 的 3 条 skip 判定条件是「当前无『可到货 > 0』的采购行、无待验收单」，
    与 D2 修复无关；P11 把可造数据的 3 条历史 skip 已转 PASS。其余探针/用例均 0 skip（P9、P12-05、P6-02、P2-02 实跑）。
