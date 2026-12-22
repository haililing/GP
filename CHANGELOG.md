# 变更记录

> 只写 **2026-12-09 起**的变更；更早的条目归档在 `.local/archive/20261210/`，完整历史见 `git log`。
> 新增条目写在最上面，一条讲清「现象 / 根因 / 改法 / 怎么验证」。

- 2026-12-22　统一关键字管理、界面元素、测试用例、执行任务及结果查看的分段注释，补充步骤校验、快照冻结、动作分发与结果关联说明。18 个 Python 文件语法树及 15 个前端文件编译结果与修改前一致，后端专项测试 130 项、前端测试 90 项通过。

- 2026-12-21　调整内置关键字的参数定义注释，按中文名称可直接定位到 KEYWORD_SCHEMAS。已核对全项目 Python 搜索结果唯一，语法树不变。

- 2026-12-21　统一平台九项功能的接口分区，补充表单、校验、执行与报告之间的数据流说明。逐项核对 Python 分区搜索与入口，修改前后 Python 语法树和 Vue 编译结果一致，后端专项测试 122 项、前端测试 90 项通过。

- 2026-12-21　平台[核心 ER 图与关系模式](docs/er/core/测试平台ER图与关系模式.pdf)聚焦用例设计和执行，合并任务用例与用例结果，省略数据集、套件及权限。已核对 9 个实体与 9 个关系模式、连线和主外键标注。仅调整评审材料。

- 2026-12-21　平台核心 ER 图与关系模式统一使用“测试数据集”“测试数据”，仅保留测试套件与测试用例之间的“收录”联系，标明对应的 suite_case 表。已核对图中连线与两页 Word 排版。

- 2026-12-17　收拢后端与前端共 36 个模块文件的顶部职责概述，清理导读式长序言与基础语法解释，将核心链路（关键字契约与步骤校验、规则式用例生成、任务快照冻结与 Worker 执行引擎、隔离环境池恢复、质量归并与报告导出）的工程注释落实到具体函数和分支。68 个 Python 文件剥离文档字符串后 AST 零差异，Ruff、前端构建、90 项前端测试与 114 项后端核心测试通过。

- 2026-12-14　环境页按访问地址自动生成默认允许来源，可选额外来源。凭据页合并角色绑定与 RuoYi 登录路径保存，默认 /login 和 /index，旧项目可单独切换。隔离项目未导入资源时 Worker 登录通过，复制的 11 步学生报修用例在新旧模式下均通过。前端构建、90 项前端测试、155 项后端专项测试通过。

- 2026-12-14　原启动入口只启动 env_a。新增「3-启动隔离测试环境env_b.bat」，复用独立环境启动器，检查 18093 前端、18094 后端和前端接口代理。实测已运行时重复启动通过，未中断现有服务。

- 2026-12-14　自动生成用例按角色显示实际菜单和页面控件，按唯一编号核对表格同一行，避免整页搜字误判。迁移 084 支持菜单和控件配置，空项目可选导入设备资产系统页面。重置保留关联任务的审计事件及历史编号。前端构建和 90 项测试、后端专项 151 项通过。Worker 实测学生报修 7 步和带筛选 11 步通过，跨行反例按预期失败。内置备份重置后核对项目、资源、用例、任务、环境及快照均为零。

- 2026-12-14　工作台原来只能停用，误建资源无法清理。增加项目和用例归档、恢复、所有者永久删除预检及确认，保留原停用接口。平台库迁移 083 增加用例归档时间。后端专项 147 项、前端 90 项和构建通过。隔离库浏览器验证归档、恢复、取消和删除，本机 #19 只读核对项目及元素引用拦截。

- 2026-12-14　用例生成器按整页、目标页面和其他页面分组检查元素。CSS body 原名容易让人误解检查范围，选择后和步骤预览改显示「当前页全部内容」，保留元素编号。项目 #19 学生查看已完成报修预览共 5 步，三条断言均引用原元素 1133，未保存或执行。

- 2026-12-14　设置页原来只列参数，缺少使用场景和通过条件。20 个关键字改用场景、元素选择、填法、通过条件和可展开示例，单列管理员限制，支持按用途搜索。36 段示例通过参数格式校验，本机浏览器核对设置页、帮助页及搜索展开操作。

- 2026-12-13　第二轮中文注释与排版覆盖 14 个 Python 文件和 10 个前端文件。按生成、保存、提交、调度、执行与报告解释函数内变量、判断分支及事务边界。对比本轮备份，Python 与 TypeScript 语法结构、Vue 模板编译结果和样式等价。后端专项 113 项、前端 85 项、构建、Ruff、改动文件 ESLint 通过。浏览器只读检查 #19 生成器、7 步编排、任务 #328 详情及管理员执行配置，未新建执行任务。

- 2026-12-13　为运行入口、后端和前端共 103 个文件补充中文文件说明与局部注释，沿用此前整理的 engine.py。重点说明用例生成、步骤保存、任务快照、调度、执行证据与报告的调用关系。对比本轮工作区备份，Python 语法树一致，前端脚本、模板和样式内容等价。后端专项 113 项、前端 85 项、构建及 Ruff 通过。ESLint 仍报告 RequirementMatrix.vue 原有的未使用函数 percent。

- 2026-12-13　执行引擎教学整理下篇。补充会话、状态检查、选择、断言、提取和登录等中文注释，修正单 Worker 并发和 OPEN_PAGE 等待范围的说明。以工作台 #19「生成 09」核对七步教学示例。与本轮开始时的 engine.py 比较，去除文档字符串后 AST 一致，修改前后各 24 项隔离测试通过。

- 2026-12-13　平台：`platform_app/worker/engine.py` 前段教学级中文注释（纯注释与排版，不动执行逻辑）。范围：文件头 / import 分组 / `Fault` / `Budget` / `Engine` 类说明与 `__init__` / 元素定位 `locator`、`candidates`、`find`、`unique` /`OPEN` `CLICK` `INPUT` `WAIT` 四个关键字 / `EXECUTORS` 映射表 / `execute()`。改法：只加注释、空行、分节横幅与长参数列表换行；原有中文注释逐字保留；`EXECUTORS` 的键顺序与所有语句顺序一律不变（第一版曾为排版挪过键顺序，AST 对比报差异后已还原）。验证：`py_compile`、`ruff check`（E4/E7/E9/F，line-length 110）、`git diff --check` 全干净；剥离 docstring 后 AST 与改动前完全相同（节点 9750、dump 12133 行，函数 68 个不变）；`pytest --noconftest -p no:cacheprovider -q tests/test_engine.py` → 24 项通过。文件 1650 → 2478 行，注释行 58 → 276，有 docstring 的函数 29 → 40。未整理：`open`/`click`/`input`/`wait` 之外的关键字方法，以及 `probe`、`state_sample`、`check_state`、`assertion` 等。

- 2026-12-13　项目 #19 全量复核。#324 借还 09 在页面预检时误判按钮禁用，CLICK 改为在原步骤预算内等待可用，仅点击一次。普通结果页显示质量判定依据，修正元素越界被描述为「1440 > 1440」的提示。通过工作台分批提交 #322、#323、#325、#326、#327，真实 Worker 覆盖 44 条用例，280/280 步通过，均已恢复。#328 再次单独验证申请和审批 27/27 步。#322、#324 各有 5、2 项新增视觉差异，保留质量失败记录。需求最近通过 22/22，环境池 2/2 空闲。后端专项 113 项、前端 85 项通过。Word 实查及覆盖证据见 `.local/acceptance/review-326.docx`、`review-coverage.png`。

- 2026-12-13　平台补齐七场景自动生成用例的配置、预览调整、校验和事务保存，支持管理关键字分类与参数限制、选择 Chromium 或 Firefox，以及单 Worker 进程内按环境调度（默认 1，最多 2）。项目 #19 通过界面新增 9 条用例和 6 条需求，合计 44 条用例，需求覆盖、执行、最近通过均为 22/22。#307 定位多匹配、#311 Firefox 不支持 CDP，修正后 #308、#312 业务通过。#313、#314 验证运行中及排队取消，#316 验证有头模式。#318 与 #320 在 env_b、env_variant 重叠 17 秒，同环境 #319 等 #318 恢复后执行，三项均通过并恢复，已调回串行。#317 和 #321 按生成编号 01、02、09、03、04、05、06、07、08 同批执行，均 61/61 步通过并恢复。#317 质量未通过，#321 无新增问题，仍有 52 条质量发现。已用 Word 打开核对 `.local/acceptance/generator-321.docx`。后端专项 89 条、前端 84 条通过。

- 2026-12-12　平台：步骤生成器补齐七场景专属规则（02A-1，接上条）。上条只做了「统一循环 + 场景名」，CREATE/UPDATE/FORM 仅凭最后一条 CLICK 猜语义，UPDATE 只有 INPUT 加一条任意断言就能过。改法：`GeneratedOperation` 增加 `purpose`（entry/edit/trigger/submit/confirm/delete）与 `expects_navigation`，`GenerateCaseInput` 增加 `entry_element_id`/`trigger_element_id`/`submit_element_id`/`delete_element_id`/`confirm_element_id`/`result_element_id`、`query_trigger`（button/auto）、`confirm_scope`(main/dialog/drawer)+标题+序号；`build()` 按场景分发到 `_build_query`/`_build_entry`/`_build_form`/`_build_delete`，自动补齐的入口、查询触发、保存、确认步骤统一标 `SCENARIO` 并在 `step_meta.note` 给中文说明。必填规则：CREATE/UPDATE 必须有填写或选择操作、必须有提交且提交晚于最后一次填写、断言必须落在提交之后，UPDATE 还要 `target_element_id` 或编辑入口；QUERY 必须有触发方式（按钮或显式 auto）且断言落在结果元素上（不能是条件或按钮元素）；FORM 正常/异常校验都必须有提交动作和对应断言，异常校验允许全字段留空；DELETE 用 `delete_element_id` 或 `purpose=delete` 定位，确认按钮独立配置，作用域可进弹窗并在完成后恢复主作用域，删除前已有的 hidden 断言不再顶替删除后验证；CUSTOM 原样保留。横切：用户已配同元素 WAIT 不再补 AUTO_WAIT、`expects_navigation` 只更新页面上下文不插 OPEN_PAGE、用户显式操作不因去重被删、自动步骤与用户步骤不重复。验证：`tests/test_case_generator.py` 77 条通过（新增 23 条覆盖上述正反例），`ruff check` 与三个改动文件 `git diff --check` 干净。仍未验证：真实库 catalog、真实端点鉴权、真实 `validate_steps`、前端与保存链路；未接前端、未改 Worker/模型/环境恢复。

- 2026-12-12　平台：按配置规则生成测试步骤（后端预览，未落库）。新增 `platform_app/case_generator.py` 与 `POST /api/v1/steps/generate-case`：LOGIN、QUERY、CREATE、UPDATE、DELETE、FORM、CUSTOM 七种场景把业务操作配置展开成严格 `StepInput` 序列，登录、导航、作用域、等待、断言由规则补齐，`steps` 之外另给 `step_meta`（区分用户配置/自动登录/自动导航/自动等待/自动断言/场景补充）与 `warnings`。生成只读项目配置、不读凭据明文、不建用例、不写步骤、不提交任务；元素归属与启用、`allowed_actions`、参数 Schema、敏感元素 `secret_ref`、Element Plus 下拉按 label、板块与序号连续都按保存时同一套判定，预览末尾仍跑一遍 `validate_steps`。`validation.py` 只把 `permitted_actions`、`keyword_needs_element` 抽成函数供生成器复用，原校验行为不变。验证：`tests/test_case_generator.py` 54 条纯算法用例（自建 Catalog，不连库）通过，`ruff check` 与改动文件的 `git diff --check` 干净；真实端点、保存与前端验收留给后续任务。

- 2026-12-12　按 A 系统新数据重建协作验收项目 #19。补齐管理员备份清空、隔离基线登记、工作台登录角色配置及页面导航预检。通过界面归档旧项目和任务（含 #293、#295），从 `env_a` 保存基线，仅向 `env_b` 派发任务。管理员、负责人及三名协作者通过工作台完成 16 条需求、35 条用例。真实 Worker 分组验收 #299、#300、#301、#304、#305、#306 共 219 步全部通过并恢复。#299 新增类别后跨用例检索，#304 复核恢复，#305 学生提交借用后负责人跨用例批准，Word 显示「数据恢复：已恢复」。#299 至 #301 质量检查未通过，保留全部诊断任务及证据。借还 09、10 需在当月 21 日前按序同批运行，资产 09、10 同批，资产 11 另批。证据见 `.local/acceptance/`。

- 2026-12-12　平台核心 ER 图与关系模式。原全库图连线密集，改用同一份定义生成[单张连通图](docs/er/core/核心ER图.svg)和[关系模式](docs/er/core/核心关系模式.docx)。核对 15 个实体、17 个联系和 16 个关系模式，检查连线无交叉、无重叠，逐页检查主外键标注。

- 2026-12-12　测试平台单张 ER 图与关系模式。原图缺少质量相关表。按平台库元数据在 [docs/er/chen](docs/er/chen/交互式ER图.html) 补齐 46 个实体（含迁移保留的 fixture）、89 条外键和 4 条业务联系，验证全图连通、逐表高亮与 471 个字段。运行 `.venv\Scripts\python docs/er/chen/draw.py --png` 可从同目录 schema.json 重新生成。

- 2026-12-12　082 清洗 A 四库与两份快照中的测试文案，保留 18 间实验室、500 台设备和原有主键。P9/P10 的 5 条在用用例同步 38 处编码和选项引用，历史结果不变。独立库验证重复执行、回滚及恢复，浏览器查验 EL-A304、EL-A305 和 5 台设备。重建旧版用例或种子数据时须复核旧编码，回滚 080 前先回滚 082。

- 2026-12-12　被测 A 四库执行 080，按库向 55 张表新增 23,294 行模拟数据，设备 53 → 500 台，保留原有记录与变体策略。更新 snapshot_v1、variant_v1 及快照登记，独立库验证恢复、重复执行与回滚。081 校验及 18 项关联检查通过，另用 7 个角色直接浏览 18 个页面场景，未作为 Worker 任务结果。

## 2026-12-12 / 平台：执行前检查步骤、跨用例恢复验收与 Word 报告

- 执行页依据用例的启用步骤数标记「待编排」。空用例和步骤全部停用的用例会提示先点「编排步骤」，并阻止提交。返回、切换工作台页签和项目时，有未保存修改会先确认。保存已有步骤时只提交接口接受的字段，保存后可直接离开，执行页立即更新启用步骤状态。真实浏览器验证了提交拦截、返回、切页签和保存后直接离开，切项目由组件测试覆盖。
- 补记任务 #293。测试人员从执行页新建用例 #71，用下拉选择登录角色、页面和目标元素，保存后显示「步骤已保存」。真实 Worker 完成 1 条用例、3/3 步，结果页显示「已恢复」。保存和结果证据在 `.local/acceptance/temp-case-20261212-saved.png` 和 `.local/acceptance/task-293-results.json`。
- 从工作台按 #72、#73 顺序提交任务 #295，真实 Worker 在 `env_a` 跑完 2 条用例、43/43 步。第一条用例第 18 步和第二条第 3 步都取到带标识 `AI_AUTO_TEST_CROSS_1212133357` 的借用单 `LN20261212133910418PFQT`，状态均为 `SUBMITTED`。第二条第 20 步确认同一单已由负责人审批为 `APPROVED`。任务于 13:39:20 完成，租约 #251 于 13:39:25 恢复并释放。结果状态为 `RESTORED`，按标识、单号和主键核对借用、占用和事件残留均为 0。保留任务和截图，仅停用 #72、#73。首次任务 #294 的验收步骤在登录前触发空白页校验，原结果保留。核对证据见 `.local/acceptance/task-295-evidence/verification.json`。
- Word 报告沿用结果页的 `data_restore` 和四种中文状态，单独显示数据恢复。分别从结果页导出 #295 和旧任务 #287，用 Microsoft Word 打开并检查两份报告的全部页面。#295 显示「数据恢复：已恢复」，#287 无恢复记录，省略该行。

## 2026-12-12 / 平台：步骤手动保存后显示已保存状态

- 现象：手动点击「校验并保存步骤」后只有一闪而过的成功提示，稍后再看不知道刚才有没有保存；保存失败和保存成功也没有可在页面上停留的区分。
- 根因：`StepEditor.vue` 保存成功只调用 `ElMessage.success("已保存")`，没有按钮旁的状态；而加载和重新编号会替换或改写 `steps`，不能简单用一次性的提示。
- 改法：新增 `savedHint`，手动保存成功后在按钮旁显示「步骤已保存」，并去掉这次手动保存重复的成功 toast；深度监听 `steps`，用户再次修改步骤时清除状态，切换用例、应用模板时显式清除，`load()` / `renumber()` 用 `quietCount` 避免把程序性写入误判成用户修改。试运行仍调用原 `save()` 并保留原成功提示，模板保存仍走模板分支和原提示。
- 验证：`StepEditor.test.ts` 新增 4 条（成功显示且不弹重复 toast、再次编辑清除、写入失败保留错误且不显示、切换用例清除）；23 条通过，`eslint` 干净，`npm run build` 通过。

## 2026-12-12 / 平台：登录步骤的角色改为项目角色下拉

- 现象：编排「登录」步骤时角色只能手填 `role_key`，容易拼错；工作台已有项目角色绑定，却没有用在步骤编辑器里。
- 根因：`StepEditor.vue` 对所有参数字段一视同仁用文本框，工作台也没有把 `GET /projects/{id}/roles` 的结果传进去。
- 改法：`Workspace.vue` 在加载项目时并行取角色，只提取 `role_key` 放到 `loginRoles`，通过 `roles` prop 交给 `StepEditor.vue`；切项目先清空再按版本号赋值，旧项目的返回不会覆盖新项目。登录步骤的 `role` 字段在候选非空时改为可搜索下拉，保存仍写 `params.role`；历史值不在候选时补一个同名选项，无候选或角色接口失败时保持文本框，其他字段/动作不变。凭据引用 `secret_name` 不进入编辑器。
- 验证：`StepEditor.test.ts` 三条——选择 reviewer 保存后 `params.role` 仍是 reviewer 且候选里没有 secret/credential；历史 `legacy_reviewer` 回显并原样保存；无候选时仍是文本框并手填。`Workspace.test.ts` 两条——工作台传给编辑器的只有当前项目的 `["reviewer","lab_manager"]`，切到 B 后变为 `["auditor"]` 且旧候选不残留；角色接口失败时编辑器仍打开、角色退回文本框。两文件 33 条通过，全量 13 文件 74 条通过，eslint 干净，`npm run build` 通过。

## 2026-12-11 / 平台：结果页显示数据恢复并通过任务 291 验收

- 现象：任务结束后结果页只有功能结论和步骤明细，看不出测试数据有没有恢复；本次用 tester 从工作台「执行」页选「P5-01 设备预约/借用/交出/归还闭环（Worker 写入）」提交，结果页需要单独显示恢复状态，并从实际租到的环境核对恢复结果。
- 根因：结果接口已有恢复结论，但前端没有位置显示；轮询只跟任务状态，任务刚结束时恢复可能仍是 `PENDING`，只看一次会停在等待态。
- 改法：`ResultsPanel.vue` 在顶部单独渲染「数据恢复」（等待恢复完成/已恢复/恢复失败/未执行恢复），与测试结论分开；任务到终态但恢复仍 `PENDING` 时继续用现有轮询刷新，进入 `RESTORED`/`FAILED`/`NOT_RUN` 后停止。验收从工作台「执行」页选现有用例 41 提交，固定带 `restore_after_task: true`，由 Worker 在 `env_a` 跑完并归还。
- 验证：任务 291 由工作台按钮提交（23:36:06），23:37:28 完成，1 个用例 / 203 步全部通过，203 张逐步截图均落盘；步骤 95 从本次运行的标识数据中取到借用单 11015（`LN20261211233651965D72V`），步骤 108/109 在负责人工作台找到同一单号，步骤 122 断言该单已 `APPROVED` 且审批人为 `lab_manager01`，步骤 203 断言 LOAN occupancy 已释放。结果页实际显示「数据恢复：已恢复」（`data_restore.status=RESTORED`）。租约 247 于 23:37:33 释放，`result=OK`、恢复耗时 5391 ms，`env_a` 回到 `FREE` 且无未释放租约；只读核对 `ry_asset_env_a`，`AI_AUTO_TEST_AREDESIGN_P5W990347%` 的设备/借用/预约计数均为 0，借用单 11015、其 occupancy 与 use_event、以及借用单号均已不存在；`asset_device` 53、`asset_loan` 14。此前任务 290 是同一用例的接口路径验证，本条以 291 的工作台 UI 提交为准。`ResultsPanel.test.ts` 4 条通过，`npm run build` 通过。

## 2026-12-11 / 后端：任务结果返回整任务恢复状态

- 现象：开启「任务结束后自动恢复测试数据」的任务，结果页只有功能结论和步骤明细，看不出数据恢复到底做完没有；直接看租约又会被误导——租用成功时 `result` 就已经是 `OK`，分不清「正在跑」和「已归还且恢复成功」。
- 根因：`GET /tasks/{id}/results` 没暴露恢复结果；`EnvironmentLease.result` 记的是租约最近一次动作，不是归还后的结论，必须结合 `released_at` 判断。
- 改法：结果新增 `data_restore`：旧任务（冻结策略里没有 `restore_after_task`）为 `null`；其余取该任务最新租约，返回 `{"status": ..., "error_code"?: ...}`。任务未结束且还没租约、或租约已建但 `released_at` 为空 → `PENDING`；`released_at` 已写、`ready_at` 为空或结果为 `HEALTH_FAILED`（租用在恢复/健康检查阶段就失败，没真正拿到环境）→ `NOT_RUN`；结果为 `OK` / `ORPHAN_RECOVERED` → `RESTORED`；其余归还失败 → `FAILED`，`error_code` 取租约 `detail.code`（兜底 `RESTORE_FAILED`）。任务已结束又没有租约（未租到环境、排队时取消）同样是 `NOT_RUN`。步骤、截图、功能/质量结论原样不动；`docs/api/openapi.yaml` 的 `ResultsResponse` 手补 `DataRestore` 并列入 required。
- 验证：`tests/test_p5_policy.py` 新增 6 条并扩展现有 1 条——任务已结束但租约未归还仍 `PENDING`；`release` 成功后 `RESTORED`；归还恢复抛错后 `FAILED/RELEASE_RESTORE_FAILED`；`acquire` 恢复阶段失败（`ready_at` 空）与健康检查失败都为 `NOT_RUN`；未开启策略的旧任务为 `null`；无环境的任务断言 `NOT_RUN`。临时去掉 `released_at` 判断可复现 `PENDING → RESTORED` 的误判，恢复后通过。`pytest tests -q` **470 passed**（309.20s），`ruff check` 干净。

## 2026-12-11 / 平台：工作台提交执行固定走「受管环境 + 结束恢复」

- 现象：工作台「提交执行」建任务时还没带后端新加的 `restore_after_task`，走的仍是按用例 `mutates` / `snapshot_code` 推出来的旧策略；环境池为空时还可能退回快照里冻结的地址继续跑。
- 根因：新策略要求创建任务时显式传 true，前端的新任务入口没接。
- 改法：`Workspace.vue` 的 `createTask()` 在 `POST /tasks` 请求体里固定加 `restore_after_task: true`；执行区标题下加一行「任务结束后自动恢复测试数据」，不做开关（这条入口没有「沿用上一状态」的合法场景）。用例选择顺序、视口、`Idempotency-Key`、创建后立即 `submit` 再跳任务详情、`canWrite` 权限判断都没动；历史重跑、试运行、任务详情本轮不接。
- 验证：`Workspace.test.ts` 新增一条——选两条用例（故意按 12、11 的逆序）和两个视口后点「提交执行」，断言创建载荷是 `{project_id, case_ids: [12, 11], viewports, restore_after_task: true}`、`Idempotency-Key` 仍是 UUID、随后照常 `POST /tasks/77/submit` 并跳到 `/tasks/77`，run-box 里有那行说明且没有开关。临时删掉 `restore_after_task` 可复现失败，恢复后通过。13 个测试文件 64 条全过，eslint 干净，`npm run build` 通过。

## 2026-12-11 / 后端：任务可选「必须用受管环境并在结束后恢复」

- 现象：工作台接下来要加的新提交入口需要一种更硬的约定——这次任务一定跑在受管环境上、跑完恢复默认数据；而现有提交只能沿用用例的 `mutates` / `snapshot_code` 推策略，环境池为空时 Worker 还会退回快照里冻结的地址继续跑，结果说不清跑在哪份数据上。
- 根因：恢复策略只在提交时按用例计算，没有「任务级强制」的入口；「没租到环境」在 Worker 里是一条合法降级路径。
- 改法：`POST /tasks` 增加可选布尔 `restore_after_task`（默认 false）。建任务时把意图记进 `task.matrix`，提交时冻结进 `restore_policy`：`mode=task`、`baseline`/`scenario` 为空、带 `restore_after_task=true`；用例的 `mutates`/`snapshot_code` 仍记进 `mutating_case_ids`，但既不换起点也不触发用例间恢复。Worker 读到该策略时先要求环境池里有可租环境（没有就在任何步骤前以 `ENV_UNAVAILABLE` 结束），`acquire` 不传 `scenario`，起点就是实际租到那台环境的 `snapshot_code`；结束仍走原来的 `release` → 默认恢复。`false`/不传时分支完全不动旧逻辑。幂等方面：`task_service.idempotent_body()` 在指纹里剔除默认 false 的键，`create_task` 与 `api.py` 的冲突兜底都用它，历史任务同键重放不会变成 `IDEMPOTENCY_CONFLICT`。库结构、用例配置、已冻结的旧任务快照都没动。
- 验证：`tests/test_p5_policy.py` 新增 3 条——`restore_after_task` 下带 `mutates=true`、`snapshot_code=snapshot_after_login` 的用例仍冻结成 `task` 且 `scenario/baseline` 为空；默认 false 的请求体与六键旧请求体哈希一致、同键重放同 id，改成 true 才 409；清空 `Environment`/`EnvironmentLease` 后任务直接 `FAILED/ENV_UNAVAILABLE`，所有步骤 `SKIPPED` 且没开始执行。原 3 条策略测试照过，`pytest tests -q` **464 passed**（277.62s），`ruff check` 干净。`docs/api/openapi.yaml` 手改补字段（重新生成会带出两万多行格式漂移），`docs/ephemeral-env-design.md` §6.2 补了这条策略的说明。

## 2026-12-11 / 平台：步骤里能直接打开元素库

- 现象：编步骤时要选一个项目里还没有的元素，只能先离开编辑器去资源库新建，再回到用例重新进来。
- 根因：「目标元素」只有下拉，没有通往资源库的入口；资源库本身是个浮层抽屉，跟步骤编辑器并不冲突。
- 改法：`StepEditor.vue` 在「目标元素」旁边加「打开元素库」按钮，点了向工作台抛 `library` 事件；`Workspace.vue` 收到后复用现有 `openResource('elements')` 开资源库抽屉并落在元素页。按钮由 `can-open-library`（工作台传 `canEditCases`）控制，模板编辑器没有资源库所以不出现，只读时也不出现。抽屉是浮层、步骤编辑器不卸载，所以当前步骤、尚未保存的输入、页面筛选都保留；抽屉里新增/导入元素仍走原来的 `save()` / `ElementScan` 成功回调去 `load()`，关掉抽屉后元素下拉直接能看到新元素，不用刷新页面。
- 验证：`StepEditor.test.ts` 两条——可编辑时按钮挂在「目标元素」这一项里，点击只发 `library`、已选元素与页面筛选不变；不传 `can-open-library` 时不出现。`Workspace.test.ts` 一条端到端——从执行页进「编排步骤」，点按钮后抽屉落在元素页（显示「＋ 新建元素」），在抽屉里新建元素走 `POST /pages/1/elements`，关闭抽屉后步骤详情仍是原步骤、`timeout_ms` 未保存值仍在、页面筛选仍是「申请页」，且元素下拉出现新定位 `#approve`。把事件改接 `openResource('pages')` 可复现失败（抽屉停在页面页），恢复后通过。13 个测试文件 63 条全过，eslint 干净，前端构建通过。

## 2026-12-11 / 平台：步骤编辑器按所属页面缩小目标元素范围

- 现象：项目里同名按钮一多（每个页面都有「提交」），选目标元素时下拉是一长串同名项，只能靠 locator 值辨认。
- 根因：「目标元素」下拉直接铺开整个项目的元素，没有按页面收窄的入口。
- 改法：需要选元素时在「目标元素」上方加「所属页面」下拉（用现有页面数据、默认「全部页面」），按元素 `page_id` 过滤候选；打开已有步骤时页面筛选跟着已选元素所属页走，新步骤回到「全部页面」。切筛选只是换查找范围——已选元素仍留在候选里且照常显示，直到明确改选或清空。页面数据为空时页面下拉不出现，元素选择与原来一致；保存仍只写 `element_id`，接口和执行逻辑未改。
- 验证：`StepEditor.test.ts` 两条——两个页面各有一个「提交」时，编辑选中申请页那个的步骤默认显示「申请页」且候选只有 `#apply-submit`；切到「审核页」后选中项仍显示 `#apply-submit`、候选同时给出 `#review-submit`，点它保存后 PUT 载荷 `element_id` 是 9 且不带 `page_id`；新增步骤页面筛选回到「全部页面」；不传 pages 时不出现「所属页面」、两个 `#` 元素都可见。把"保留已选元素"那行临时关掉可复现失败，恢复后通过。13 个测试文件 60 条全过，eslint 干净，前端构建通过。

## 2026-12-11 / 平台：步骤动作下拉显示中文名

- 现象：步骤编辑器选动作时下拉只有 `OPEN_PAGE`/`CLICK`/`ASSERT` 这类编码，测试人员得先背一张对照表。
- 根因：选项直接拿 `item.code` 当显示文本，字段名也写着「操作关键字」。
- 改法：字段改叫「操作」，选项加一层中文显示映射（打开页面/登录/点击/输入文本/选择选项/等待/检查结果）；没有映射的动作继续显示编码，仍可选。只动显示，选项的值、已有步骤、保存载荷、动作校验一律还是原编码；分组、说明、帮助、页面选择、元素筛选都没碰。
- 验证：`StepEditor.test.ts` 新增一条——下拉里出现「打开页面」「检查结果」而不再出现 `CLICK`，没映射的 `HOVER` 照旧显示且能选；选「点击」后详情顶栏标签是 `CLICK`、选「检查结果」是 `ASSERT`；切换前先保存一次，确认 PUT 载荷里仍是 `OPEN_PAGE`。把 :label 改回编码可复现失败（`expected [ 'OPEN_PAGE', 'CLICK', 'HOVER', …(2) ] to include '打开页面'`），恢复后通过。13 个测试文件 58 条全过，eslint 干净，前端构建通过。

## 2026-12-11 / 平台：执行页可直接进用例的步骤编排

- 现象：执行页选好用例后想改步骤，只能切回「用例」页再点「编排步骤」，回来已选和视口都要重设。
- 根因：步骤编辑器固定嵌在「用例」页分支里，返回按钮写死「返回用例」，从别处打开没有落点。
- 改法：编辑器提到舞台同级，用一个来源标记区分入口——用例列表进来返回标题仍是「返回用例」，执行页已选列表每行加「编排步骤」进来则显示「返回执行」，返回前不动已选与视口（列表只做展示，顺序仍由 selectedCases 决定）；切项目、切舞台都顺手关掉编辑器，避免停在上一个项目的用例上。
- 验证：`Workspace.test.ts` 三条——已选甲、乙点乙进编辑器（标题「乙 · 步骤编排」、请求 /test-cases/12/steps）返回后仍「甲、乙」且视口 `["1440x900","390x844"]` 不变；用例列表进入返回仍是用例列表；切到 B 项目后编辑器消失、执行页恢复。13 个测试文件 57 条全过，eslint 干净，前端构建通过。

## 2026-12-11 / 平台：执行页新建用例跨项目不串选择

- 现象：执行页新建用例时保存请求或列表刷新还没完成就切到另一个项目，A 的新用例会追加进 B 的待执行选择。
- 根因：保存续接只按响应里的用例判断，追加时读的是"当前选中项目"，切过去之后就变成 B，于是把 A 的用例 id 塞进了 B 的列表。
- 改法：发请求前先记下用例所属项目 id（取表单里的 project_id），响应回来和列表刷新结束后各核对一次当前项目；只有仍在原项目且新用例启用才追加到末尾，否则只让它留在自己的项目里，也不拿 A 的列表刷 B 的界面。
- 验证：`Workspace.test.ts` 加一条回归（延迟 A 的保存响应、切到 B 并选用 B 的用例、再放行 A 的响应，断言 B 的已选仍只有 B 那一条）；把守卫临时去掉可复现 `[21, 13]` 泄漏、恢复后通过；13 个测试文件 54 条全过，前端构建通过。

## 2026-12-11 / 平台：执行页可直接新建用例

- 执行页的选用例选择框旁加「＋ 新建用例」，复用工作台的用例弹窗，权限沿用执行区（测试人员才看得到）。保存成功后停在执行页，已选顺序和视口原样保留：新用例启用就排到已选末尾，未启用只落库；取消或保存失败不动原选择。
- 前端构建通过；`Workspace.test.ts` 新增三条：已选两条后新建并启用得到「甲、乙、新用例」且视口不变、未启用只落库不入选、取消后选择不变；13 个测试文件 53 条全过。

## 2026-12-11 / 平台：用例弹窗只留名称、说明、启用

- 用例弹窗去掉「会写数据」「场景快照」「能力要求」，改名不必再确认恢复策略。三项仍随用例保存：编辑按原行原样带回 PATCH（该接口整体替换，缺省会填回默认值），新建沿用旧默认值；只为该下拉存在的快照请求一并撤掉。
- 前端构建通过；`Workspace.test.ts` 新增两条用例，编辑不丢三项配置、新建仍提交默认值，13 个测试文件 50 条全过。

## 2026-12-11 / 平台：模板复制与执行报告保留步骤会话

- 准备模板从用例复制步骤时保留会话和板块。任务结果记录冻结时的会话，旧报告从原快照恢复会话标签。
- 从工作台创建并展开模板后，Worker 任务 289 在两个会话和三个板块中通过 7 步，环境已归还，临时模板和用例已停用。开题报告背景同步把「购置申请」调整为「设备档案维护」。

## 2026-12-11 / 平台：重构测试工作台和任务详情

- 项目切换移到顶部，用例支持搜索、状态筛选和最近执行跳转。步骤编排改为左侧折叠板块、右侧编辑步骤，打开资源库保留当前选择。切换项目后仅在新配置加载成功时显示环境表单。
- 执行页显示手选顺序，提交和历史统一打开独立任务详情，首个失败步骤显示预期与实测。管理员监控把排队、运行和异常任务放在首屏，环境池可展开维护。旧报告链接仍可直接打开。
- 浏览器验证测试人员和管理员的页面、失败证据及 Word 导出。从新执行页提交的 Worker 任务 287 共 2 条用例、15 步通过，环境已归还。

## 2026-12-11 / 平台：执行页改为手选启用用例

- 移除执行页的「提交前预检」和「从套件选用例」，只通过启用用例多选框组装任务。提交时保留后端校验和依赖顺序。通过本机界面按 43、1 的顺序提交任务 286，两条用例、15 步均通过，环境已归还。

## 2026-12-11 / 平台：收起低频入口，补上借还页面验收和逐轮报告

- 前端收起域包、定时回归与批量接口越权入口，保留项目成员和后端接口。旧界面也同步收起。
- 任务结果与 Word 导出按冻结轮次列出用例、结果和耗时，网页可打开指定轮次的步骤证据。
- 借还验收补上学生在页面提交预约与借用、空用途校验，以及负责人从工作台审批和待办流转。独立 Worker 任务 284 通过 203 步，完整任务 285 连跑两轮，6/6 用例、1450/1450 步通过。Word 逐轮明细已和执行结果核对，环境归还成功，标记夹具残留为 0。

## 2026-12-11 / 平台：管理员监控、测试人员执行，打通答辩验收

- 管理员默认进入全局任务监控，跨项目只读查阅用例、结果和证据，保留任务终止与平台配置。项目测试写入在后端统一拒绝，前端同步收起试跑、提交和配置入口。遗留的 A 项目已交接给现有测试人员。
- 协作项目的任务可从历史找回，新增「我提交的」。Word 与网页读取同一执行统计，报告附失败步骤、日志和原始截图。真实任务 187 用于核对失败报告。
- 答辩套件包含预约借还、维修到独立验收、技术档案必填校验和增删改，已挂接三条需求。任务 281 在同一冻结配置下执行两轮，6/6 用例、1336/1336 步通过，环境归还成功，本轮标识化夹具残留为 0。过程中修正了本机 MySQL 路由，以及 A 的技术资料更新语句缺少表名的问题。

## 2026-12-11 / 平台：Domain Pack 导出/导入（把一个项目的域知识整包搬走）

**一句话。** 任一项目可导出成 `gp-domain-pack` JSON，再导入成一个新项目：页面、页面状态、元素与定位器链、数据集、步骤模板、用例与步骤/依赖、套件、需求与关联、术语、接口契约一次搬完；环境地址、密钥引用、成员、任务结果与版本历史不搬。

- 格式：`{format, version:1, exported_at, source, project, profile, terms, authz, pages, states, elements, datasets, templates, cases, suites, requirements}`。包内引用一律用局部编号 `local_id`（1 起），不出现数据库 id；步骤的 `element`/`expected_state` 写局部编号或 `null`。
- 接口：`GET /projects/<id>/pack` 导出（项目成员可读）；`POST /projects/import-pack` 导入，body `{pack, name?}`，返回 `201 {project, counts}`，`counts` 逐类报新增行数。导入是一个事务：任一引用坏掉（`PACK_INVALID_REF`）、关键字不认识（`PACK_UNKNOWN_KEYWORD`）、格式不对（`PACK_FORMAT`）、项目编码冲突（`PACK_CONFLICT` 409）都整包回滚，不留半个项目。
- 权限：管理员可导出、不能导入（`POST /projects/import-pack` 进 `ADMIN_FORBIDDEN_WRITE`，403 `ADMIN_READONLY_CASES`）——导入会生成用例，和新建用例同性质。
- 前端：项目头部新增「导出域包」（直接下载 `domain-pack-<sut_key>.json`）；页头新增「导入域包」（选 JSON → 建项目 → 自动切到新项目，管理员看不到该入口）。
- 明确不搬：环境地址与允许源、密钥引用与角色绑定、项目成员、任务/结果/证据、用例版本历史——这些属于这台机器上这份安装的状态，跟着包走会把别人的凭据与历史带过去。
- 验证：`tests/test_domain_pack.py` 4 条（往返一致、坏引用整包回滚且项目数不变、未知关键字/错版本、管理员可导出不可导入）；真实 5100 上以项目 17 导出 61 页/1040 元素/67 用例，admin 导入 403。
## 2026-12-11 / 平台：需求覆盖矩阵（需求 → 用例 → 最近一次结果）

**一句话。** 新增需求台账与需求-用例关联，看板能把"这个项目 12 条需求，几条有用例、几条跑过、几条通过"分开报；矩阵结论按每条需求下所有启用用例的最近一次完成结果聚合，历史通过、当前失败记失败。

- 数据：`requirement`（项目内编码唯一、域、角色、前置/操作/界面/接口/数据预期、P0–P2、可停用）与 `case_requirement`（只存关联）。迁移 `migrations/versions/zc20261211_requirement.py`，`down_revision=ae20261205_section`（原写成 `z20261205_authz_endpoint` 造成 alembic 双 head，测试 fixture 在 `flask db upgrade` 处直接失败）。
- 口径：`platform_app/requirements.py` 分三个覆盖——需求覆盖（有无启用用例认领）、执行覆盖（跑过没有）、通过覆盖（最近一次是否通过）；`case_requirement` 不存结果，结论每次从 `case_result` 现算，避免同步漏一次矩阵说谎。原页面/元素覆盖保留，降级为"资产完整度"。
- 接口：`GET/POST /projects/<id>/requirements`、`GET/PATCH/DELETE /requirements/<id>`（DELETE=停用）、`PUT /requirements/<id>/cases`、`GET /projects/<id>/requirements/matrix`；编码重复 409 `REQUIREMENT_CODE_TAKEN`，跨项目用例 404。
- 权限：需求是输入，管理员可维护；**挂哪些用例去证明需求是裁决面**，管理员 `PUT /requirements/<id>/cases` 403 `ADMIN_READONLY_CASES`（并入 `ADMIN_FORBIDDEN_WRITE` 与用例面扫描守卫）。
- 前端：`RequirementMatrix.vue` 新增"需求覆盖"入口（更多 → 策略），四张口径卡 + 状态矩阵 + 需求 CRUD + 用例多选关联；只读成员看不到新建/关联/停用入口。
- 验证：`pytest -q` 全量见下条；`tests/test_requirements.py` 7 条覆盖 UNTESTED/NOT_RUN/PASS/更晚 FAIL 覆盖/停用用例不算覆盖/跨项目 404/重复编码；`RequirementMatrix.test.ts` 2 条。真实 5100 上以项目 17 实测：建需求 201、矩阵 total 0→1、admin 关联 403、停用后 total 回 0，冒烟行按 `AI_AUTO_TEST_REQ_%` 一条谓词清干净。

## 2026-12-11 / 平台：用例列表显示最后改动人

**一句话。** 用例列表和详情新增"最后改动"列：谁、什么时候、因为什么改的（改属性/改步骤/批量换元素/套用模板/回滚前备份），没有版本记录时显示"尚无改动"。

- 口径：不给 `test_case` 加 `created_by`，改动人从最新 `case_version` 反推——`versioning.snapshot()` 在写库前调用、`actor_id` 即改动人，所以最新一版就是最后一次改动；无版本 = 建好后没改过，返回 `null`，不拿创建人冒充改动人（创建人仍不可考，是已知限制）。
- 后端：`versioning.last_edits(case_ids)` 一次聚合取每用例最大版本号再取整行；`GET /test-cases` 每行带 `last_edit: {by, by_id, at, reason} | null`，详情端点同口径。
- 前端：`AssetTable.vue` 用例表新增"最后改动"列并翻译 reason。
- 验证：`tests/test_case_last_edit.py` 5 条（新建无改动、改属性、改步骤、换人、建用例不写版本）；全量 pytest 438 passed；`npm run test` 25 passed。

## 2026-12-11 / 平台：管理员对用例只读，用例改为项目内共享

**一句话。** 管理员不再能生成/修改用例与套件（新建、改、停用、删、复制、回滚、批量替换元素、套用模板、authz 生成一律 403 `ADMIN_READONLY_CASES`），读、审与配置类操作不变；测试人员不受影响。

- 后端：`platform_app/capabilities.py` 新增 `ADMIN_FORBIDDEN_WRITE`（14 条精确 (方法, 路由规则)）与 `admin_forbidden_write()`；`platform_app/api.py` 的 `require_project` 先算项目权限再判禁令，抛 `AppError("ADMIN_READONLY_CASES", "管理员不能编辑用例，用例由测试人员维护", 403)`。行级资源端点都经 `resource()` → `require_project`，故单点生效。
- 前端：`Workspace.vue` 新增 `isAdmin`/`canEditCases`（`canWrite && !isAdmin`，不把 `canWrite` 一降到底——管理员仍要改元素、页面、模板定义）；用例页提示按角色分文案；步骤编辑器常显但传 `readonly`；套件与复制/回滚/授权生成入口禁用。`StepEditor.vue` 新增 `readonly` 与 `blocked()` 早退（试运行保留），`AssetTable.vue`、`AuthzPanel.vue` 同步。
- 测试：新增 `tests/test_admin_readonly_cases.py`（14 条写路径 403 + 只读仍可读 + 测试人员照常 + 拒绝后用例名与数量未变）；`tests/test_capabilities.py` 加两条结构守卫（表项必须指向真实路由；用例面非 GET 路由必须归类或进白名单）。
- 验证：`pytest -q` 433 passed（238.69s）；`vue-tsc --noEmit && vite build` exit 0（1724 modules）、`npm run test` 25 passed；真实 5100 上 admin 实测 7 条写路径全 403、GET 全 200、`POST /steps/validate` 200，用例数 67→67 未变。
- 环境：本机 IPv4 3306 被禅道 MariaDB 占用，`.local/config.json` 的 `database_url`/`test_database_url` 已指向 `[::1]:3306`（MySQL 8.0.46）；修复前全量 pytest 是 180 passed / 247 errors，与代码无关。

## 2026-12-10 / A 前端界面清理：移除常驻说明与开发术语

**一句话。** 业务页保留状态、权限、风险、逾期和不可逆确认，删除顶部流程长文、旧入口升级横幅及面向开发的阶段/令牌提示；自动化改用真实业务控件验证。

- FE（D:\RuoYi-Vue3）：清理设备验收、借用、预约、盘点、调拨、建账、财务、维修/保养/校准等业务页常驻说明；删除 `AssetUpgradeNotice` 公共组件；保留 403/409、设备不可用、逾期、安全限制、审批进度和下一步责任人。
- 自动化：`probe_p1_ui.py` 改查处置/验收真实控件，`probe_b1_grant_ui.py` 改查业务授权页与权限结果，不依赖已删除文案。
- 新增 `probe_ui_copy_cleanup.py`：真实 Chromium 逐页登录 A 业务菜单，校验最终落点、说明/开发术语残留、首屏偏移、JS 错误与截图。
- 验证：FE `npm run build:prod` exit 0；30/30 业务页 PASS、0 JS 错误、首屏偏移 20–24px；`probe_p1_ui.py` 10/10、`probe_b1_grant_ui.py` 6/6。临时数据库连接配置已删除。

## 2026-12-10 / 文档清理：删历史遗留说明

**一句话。** 只动文档，不动代码与验收结论：README/HANDOVER 去掉已退役 B 系统与旧快照数字，CHANGELOG 拆分归档，A 的三份文档（README/规格/计划）改为「已验收」口径。

- `README.md`、`HANDOVER.md`、`docs/README.md`、`docs/start-guide.md`、`docs/sut-a-redesign/README.md` 重写/精简：删除 B 退役长说明、P12/P11/P10 逐阶段历史块、旧「382 pytest / 22 vitest」「pages=0」「下一步三件」等过期口径；端口与启动统一到 env_a/env_b/env_variant + 平台 5100。
- `CHANGELOG.md` 以 2026-12-08 为界拆分：更早 1400 行移到 `.local/archive/20261210/CHANGELOG-2026-12-08-and-earlier.md`，仓内只留 12-09 起（215KB → 47KB）。
- `docs/test-strategy/a-coverage-plan.md`（未跟踪）移到 `.local/archive/20261210/`，不再作为现行覆盖依据。
- 修正过期状态：`business-spec` 改为「已实现并通过 P13 验收」；`implementation-plan` 顶部标注 P0–P13 完成、复选框不再维护；`design-v1` 删除已退役 B 的 §5.2 长表、§5.3 改为 A 单系统估算；`design-v3` 的 382/22 改为以 `Verify.ps1` 为准；`ui-quality` 的 11 月真机数字标注为历史快照；`ephemeral-env-design` 状态改为「已实施」。
- 验证：所有被改文档的相对链接 0 断链；HANDOVER 现场数字与库一致（2 项目 / 62 页面 / 1040 元素 / 67 用例 / 268 任务，三环境 FREE）。

## 2026-12-10 / 第四批：必要性判据收口 + 校准停用/到期筛选 Worker 用例 + 逐行覆盖核对

**一句话。** 按「实验室负责人关系优先、学院审批人只做独立替代」重写必要性资格判据，列表/工作台/`allowedActions`/`decide` 统一；补一条校准计划停用 + 工作台到期筛选的 Worker 页面用例；两个 pytest 进程串行全量回归；覆盖表逐行核对并收尾交接。

**产品修复（D:\RuoYi-Vue，未 push）**
- **D17 必要性判据**：`ApprovalEligibility.matchesNecessity` 不再给 `ROLE_COLLEGE_APPROVER` 无条件加 `NECESSITY`。
  负责人存在且可用时只认「实验室负责人 + 本人」；负责人为空、是申请人或代填人时才允许同学院学院审批人独立替代。
  候选 SQL 的 `necessitySubstitute` 同步加「负责人为空/等于申请人/等于代填人」条件；待办 SQL 保留「有指派只认指派」；
  `allowedActions` 与 `decide` 共用同一 `matches` + 独立/自批闸。改派后原审批人无待办、`decide` 404。
- **校准计划停用**：确认 `POST /asset/calibrations/plans/{id}/status/DISABLED` 与工作台到期筛选（`dueOnly`）行为一致，
  停用后到期待办消失、计划行出现「启用」；仅运行期夹具验证，不改产品代码。

**测试与 Worker**
- 新增 `test_purchase.py` 用例：负责人独占、跨院 404、兼岗 dual 在 COLLEGE 未指派可见并通过、改派后原审批人失去待办且 decide 404；
  `test_p2_closeout.py` 补转派/独立/原审批人失去待办断言。
- 新增页面探针 `probe_necessity_substitute_ui.py`：负责人=申请人时 NECESSITY 路由指派学院审批人替代，appr101 页面 1 行并通过、
  dual/appr102 0 行；末尾按 `NECSUB` 标识清理经费预占。
- **P12-05（用例 67，任务 265）46/46 步 PASS**：运行期 `PICK_DATA` 建到期/未到期计划 → 工作台待办 → 到期筛选 →
  行内停用（HTTP 200）→ 待办消失、启用按钮出现 → 切回全部；终局 3 条 `ASSERT_DB`；释放后 `CALGATE%` 0 残留。
- 覆盖表 `docs/sut-a-redesign/acceptance-coverage.md` 逐行核对：D10 关闭「待验证」、D17 新增、S01 改 81/81、
  U05 合并并新增 U06、§2.8/§3 更新到本轮数字、§4 区分「已修」与「范围限制/有依据 skip」。

**验证**
- 常规：`pytest scripts/verify/sut_a_redesign -q --ignore=.../test_p12_env_binding.py` → **185 passed / 271.00s**（15:23–15:27）。
- 绑定：`pytest .../test_p12_env_binding.py` 单独进程 → **3 passed / 245.36s**（15:28–15:31）。
- 三环境 `env_a/env_b/env_variant` 均 FREE；`CALGATE`、`NECSUB`、`P2UI`、`P9` 夹具按标识清零。


## 2026-12-10 / 第三批：technician 指派模型 + D12 逐项释放 + 借用矩阵/处置附件补测 + P6-02、P2-02 真跑通

**一句话。** 产品侧四处行为修正（校准指派、校准证书专用入口、D12 按项目释放、P6 任务列表扇出），
测试侧补齐借用矩阵与处置附件的页面探针，Worker 两条核心用例重建后全绿，182 条常规回归 + 3 条环境绑定分进程全过。

**产品修复（D:\RuoYi-Vue / D:\RuoYi-Vue3，均未 push）**
- **校准指派模型（C4a）**：计划新增 `assignee_user_id`/`assigned_at`/`assigned_by`；`POST /asset/calibrations/{planId}/assignee`
  指派（`asset:calibration:assign`），列表按「负责人或当前被指派人」过滤，未指派同岗位人员列表 0 行、记录接口 404；
  页面加「执行技师」列与 `action-CAL_ASSIGN`。不给 technician 扩全实验室权限，指派范围仍是本实验室。
- **D12 释放语义**：校准 PASS 不再按类型清空，改由 `releasedByCalibrationProject` 只解除「本次校准项目/来源 + 证书有效期覆盖」
  的限制；维修/安全等其它来源与尚未满足的独立校准要求保持。`probe_p6_calibration_split_ui.py` 14/14 证明 990101 被释放、
  990001（维修）与 990102（另一条校准要求）仍在，设备仍 BLOCKED。
- **校准证书上传**：技术员无设备写权限，新增 `POST /asset/calibrations/{planId}/certificate`（`asset:calibration:record`，
  按计划解析设备/实验室后落 `asset_device_document`），记录弹窗「证书附件」直接上传回填。
- **P6 任务列表扇出**：`selectTaskList` 左连执行表导致复核轮次 >1 的任务出现两行；改按 `max(execution_id)` 相关子查询取当前执行，
  页面/接口断言回到「恰 1 行」。
- **P9 / A19 / P3 收口**（上批已改、本批复测）：终态卡与学院驳回节点字段、续借提示只出现一次、到货与验收按钮各按
  `allowedActions` 收口。

**测试与夹具**
- `probe_loan_matrix_ui.py` **58/58**：担保人拒绝 → SPONSOR_REJECTED；催还只对逾期且 `remind_count` +1；借用人页面提交归还 →
  RETURN_PENDING；核验收「未收到实物」→ 回 BORROWED 且占用不释放；报失只 `LOSS_REPORTED`（借用人无 LOSS 认定权限，下一步责任转
  DISPOSAL）；受限设备 8035/8019/8014/8015/8030/8037 对 student01/teacher01/student02 候选列表全部不可选。
- `probe_disposal_document_ui.py` **11/11**：上传/列表/计数/落库/磁盘字节/下载一致性/无权限只见表格。
- 夹具迁移：078/079/080 是 `AI_AUTO_TEST_*` 夹具数据，从 `sql/domain` 移到 `D:\RuoYi-Vue\sql\fixtures\ai_auto_test\`
  （含 080 rollback），`sql/domain` 最大号回到 077——否则 P12「前向迁移不得改业务数据」必然判红。
- P12 迁移演练改为**行级指纹**（`COUNT + SUM(CRC32(行)) + BIT_XOR`，按基线列计算）：加可空列不算改业务数据，
  但任何一行增删改都会变。原实现用 `CHECKSUM TABLE`，对列集合敏感，等于禁止「给已有表加列」的合法迁移。

**Worker 正式验收**
- P6-02（用例 66，任务 252）**256/256 步 PASS**，16 板块：lab_manager 建计划并指派 technician02、technician02 页面执行、
  technician03 换人复核、证书上传、D12 逐项释放。
- P2-02（用例 65，任务 255）**440/440 步 PASS**：五笔阈值笔 B1–B5 逐节点页面审批，边界位 `argument_required`/`school_required` 库值断言。
- 两条都是真实业务步骤，无 `ENV_UNAVAILABLE`、无全步 SKIPPED、无降级断言。

**验证**
- `pytest scripts/verify/sut_a_redesign -q --ignore=test_p12_env_binding.py` → **182 passed / 238.79s**。
- `pytest test_p12_env_binding.py` 单独进程 → **3 passed / 249.23s**（env_a/env_b/env_variant 真跑）。
- 串行保护：`scripts/env/dblock.py` 用 MySQL `GET_LOCK('gp_sut_env')` 串行化「恢复/初始化 + 探针/用例/脚本写库」，
  恢复窗口内不再有并发写（此前 207/208/212 的 `ENV_UNAVAILABLE` 根因）。
- 快照：`bootstrap_env.py --all snapshot_v1 --with-uploads D:\RuoYi-Vue\uploads_a --seed-version demo-a19-v1
  --profile a-common --no-pytest` 重建后回跑上述两条回归；证据 `.local/aredesign/evidence/init-flow-20261210-041102.json`。

**仍未做/已知项**：学院审批人可能同时进入 NECESSITY 与学院批准待办池（预置行为，动作侧有两道闸，待产品确认后收窄）；
`probe_calibration_disable_due.py`（计划停用 + 到期筛选）已跑通但仅 env_a 单环境，未进 Worker 用例。

## 2026-12-09 / P6 复验（后端 19:11 重启后）：6 条缺陷 5 条转 PASS，页面复核改回真实点击

**复验结论（env_b，`probe_p6_care_ui.py`，37 步：36 PASS / 0 ASSERT_FAIL / 1 DEFECT / CLEANUP_OK）**
证据 `.local/aredesign/evidence/P6CARE192314-probe.json`（19 张截图）。

| 原缺陷 | 复验 | 说明 |
|---|---|---|
| M2b 负责人候选为空 | ✅ PASS | `purpose=plan` 改按 `PLAN_MANAGE` 解范围后候选 42 人；页面可直接选负责人（执行人换成本学院 technician02：technician01 属机械学院，按学院收口本就不该出现在 lab1 候选里） |
| M12a 保养 REVIEW 缺按钮 | ✅ PASS | `decorateTask` 补 `labId` 后任务行出现「独立复核」，REWORK/PASS 两次都是页面点击 |
| C6b 校准 REVIEW 缺按钮 | ✅ PASS | `decorate` 补 `labId` 后记录行出现「复核」，APPROVE 为页面点击 |
| C10 合格记录不解除限制 | ✅ PASS | 复核 APPROVE 会释放该设备全部 `CALIBRATION` 限制，设备回 READY、可用性恢复 |
| M7 保养进行中仍可预约 | ✅ PASS | `startTask` 建 `MAINTENANCE_PLAN` 限制 → `service_status=STOPPED` → 教师页面候选为空、预约提交被拦；复核 PASS 后限制释放（新增 M16b 断言） |
| C4a technician 校准列表为空 | ❌ 仍在 | `labFilter(CALIBRATION_READ)` 对无组织范围的 technician 仍返回 `[-1]`；本轮由 lab_manager 执行校准（新增 C4c：负责人页面能看到「提交记录」），记录提交仍走接口兜底 |

**改法。** 探针新增 `page_review_calibration()` 与 C4c/M16b；Worker 用例
`create_worker_cases_p6_care.py` 改为「页面选负责人 + 页面点复核」（172 步，UI 115，REQUEST 降到 9 条只剩自审/跨室负例、可用性预检与 technician 的记录提交），
`--no-submit` 重建 case 66、preflight `validate=OK`，task 200（未提交）。

## 2026-12-09 / P13 第二批：D7/D9/D10/D11/D12 修复 + 基线快照重建（SUT 后端已重建重启，复跑中）

**基线。** 先清运行期漂移再重建：`B1GRANT*` 手工临时授权删除（`reason LIKE '%B1GRANT%'`=0）、
`P2UI` 探针残留 0（`title LIKE '%P2UI%'`）、`bootstrap_env.py --all snapshot_v1 --with-uploads D:\RuoYi-Vue\uploads_a
--seed-version demo-a19-v1 --profile a-common --no-pytest` → 快照 `0090e2c9b3d2146c`（82 文件），
恢复后 15 夹具别名 + 11 条 APPROVED 授权，25 个 runtime 别名全部登录 OK；证据 `init-flow-p13b-20261209-180422.json`。
`prepare_accounts` 现在就是演示授权的初始化来源（真实申请/批准、FIXTURE 前缀、2026-01-01~2027-12-31），
不再依赖手工 grant id；`probe_b1_grant_ui.py` 的撤销只认本轮 `B1GRANT<MMDD-HHMMSS>` 反查出的单号，没有单号直接拒绝。

**SUT 修复（D:\RuoYi-Vue / D:\RuoYi-Vue3，均未 push）：**
- D7 学生技术档案候选遗漏：`GET /asset/device/options`（管理范围 ∪ 实验室成员关系，scope=NONE/LAB/MEMBER/SCHOOL）；
  前端 `technical/index.vue` 改用它，`scope=NONE` 明确空态 + 下拉禁用，读取失败仍走错误条。P11 探针 24/24（S05/S05B/S03）。
- D9 菜单收口藏合法入口：按角色补能力（lab_manager PURCHASE_*/FUND_READ/CALIBRATION_EXECUTE；teacher/clerk/appr FUND_READ；
  school clerk/approver PLAN_READ/CALIBRATION_READ/SAFETY_READ；technician INVENTORY_READ；finance 审批菜单按 FUND_VERIFY）。
- D10 经费负责人确认页面不可达：权限 store 对持有 PURCHASE_READ/FUND_VERIFY/审批能力的账号补 hidden `/asset/approval` 路由；
  审批页通过/退回/驳回不再按菜单权限收口（list 只返回本人可批任务，decide 服务层仍校验）。
- D11 处置 DRAFT 死按钮：`allowedActions` 不再给 CANCEL_REQUEST，SUBMIT 要求 `appraisalAt` 非空。
- D12 保养/校准：people options 改 PLAN_MANAGE；保养/校准 `decorate` 的 `AssetObjectRef` 补 labId（REVIEW 按钮）；
  校准 PASS 复核释放该设备全部 CALIBRATION 限制；startTask 建 `MAINTENANCE_PLAN` 限制、复核 PASS 释放并参与 STOPPED；
  lab_manager 增加 CALIBRATION_EXECUTE（technician 校准列表恒空仍是剩余缺陷）。

**D8 测试缺陷。** `test_p12_env_binding.py` 的标识正则会把运行期 `_XD<runKey>` 后缀并进 mark（env_variant 首次踩到）；
`_mark_in_text` 统一剥离后缀后再取最长匹配。

**已验证（最终）。** 常规 pytest **182 passed**、`test_p12_env_binding` **3 passed**（两个独立进程）；P11 **24/24**；
P9 **77/79（0 FAIL，2 条明确 SKIP）**、D11 复跑 step68 PASS；A19 **29/29**（2 minor 观察）；保养/校准 **36/37**
（M2b/M12a/C6b/C10/M7 转 PASS，仅 C4a 产品缺陷保留）；购置门槛 **93/93**（FUND_OWNER 页面通过）；P3 历史 3 个 SKIP
全部转 PASS（54/0/1 WARN）；角色矩阵 post3 **隐藏但接口 200 = 0、可见但 403 = 0**（inventory 改调 `/asset/lab/options` 后归零）。
**Worker**：P9 task **201** 2/2 PASS、A19 task **204** 2/2 PASS、P13 菜单 task **213** PASS（344 步）。
P2-02/P6-02 的 Worker case 仍未绿（P2：Decimal 写 evidence / PICK 变量 / 漏必要性节点，修后 214 又遇恢复窗口并发写全 SKIPPED；
P6：`plan-generate-dialog` 行作用域不可见，已加 SCOPE dialog 修 case，复跑受环境恢复失败影响）；两条页面探针已覆盖，
Worker case 待环境干净后重跑——不拿 pytest/探针通过替代 Worker。

## 2026-12-09 / P6 保养与校准：U05 从「首屏」补到「执行→独立复核→退回重做→阻断/释放」（只加取证与用例，未改 SUT）

**现象。** 补做完整页面链路后，抓到 4 处页面入口缺失 + 2 处状态机/占用缺陷，全部真浏览器取证：

| # | 缺陷 | 取证 |
|---|---|---|
| 1 | 保养计划「负责人」候选为空（`/asset/people/options?purpose=plan` → `data: []`）：`AssetPeopleService.selectOptions` 用 `DEVICE_EDIT` 解范围，lab_manager 无该能力 → denyAll | `probe_p6_care_ui.py` M2b |
| 2 | 保养任务列表 `allowedActions` 缺 `REVIEW`（`decorateTask` 的 `AssetObjectRef` 未带 `labId`，`covered()` 判不到实验室）→ 页面没有「独立复核」按钮，直接调接口却能过 | M12a |
| 3 | 校准计划列表对 technician 恒空（`labFilter(CALIBRATION_READ)` 返回哨兵 `[-1]`）→ 执行人无法从页面提交校准记录 | C4a |
| 4 | 校准记录列表同样缺 `REVIEW` → 页面没有「复核」按钮 | C6b |
| 5 | FAIL 记录建立的 `CALIBRATION` 限制不会被后续 PASS 记录解除（`release` 按 `record_id` 精确匹配，永远匹配不到 FAIL 那条）→ 设备停在 `STOPPED` | C10 |
| 6 | 保养 `IN_PROGRESS` 不产生占用、不改技术状态：页面确认文案说「开始后会建立保养占用」，实际 `occupancy=0`、`service_status=READY`，教师页面照样提交预约成功 | M7 |

**改法。** 新增 `scripts/verify/sut_a_redesign/probe_p6_care_ui.py`（env_b，40 步，每身份独立 context）、
`scripts/seed/create_worker_cases_p6_care.py`（P6-02 官方用例，131 步）与
`scripts/verify/sut_a_redesign/clean_worker_p6_care.py`（按 MARK 清理，默认 dry-run）。
页面无入口的两类写动作在 Worker 用例里走 `REQUEST`（同源、当前登录态），步骤说明标注「修复后应改回页面点击」。

**怎么验证。** `.venv\Scripts\python.exe scripts/verify/sut_a_redesign/probe_p6_care_ui.py`
→ 34/40 PASS、ASSERT_FAIL=0、DEFECT=6、CLEANUP_OK；证据 `.local/aredesign/evidence/P6CARE190509-probe.json`（19 张截图）。
Worker 用例：`create_worker_cases_p6_care.py --no-submit` → case 66 / 131 步 / preflight `validate=OK`（未提交，等统一排程）。

## 2026-12-09 / P13 复核：菜单收口**藏掉了 7 个仍可用的业务入口**（未改 SUT，只加探针与回归用例）

**现象。**
逐角色把「`sys_role_menu` 持有的菜单」与「`/asset/context.capabilities`」和「后端真实 200」三方对齐后，
25 个演示账号里有 **18 个账号、22 个 (角色,菜单) 组合**出现「**侧边栏没有该入口，但用该角色 token 直连其列表接口是 200**」：

| 菜单 | perms | 能力表缺的 action | 受影响账号（接口均 200） |
|---|---|---|---|
| 3111 待办审批 `/asset/approval` | `asset:approval:list` | 任一 `*_APPROVE` | finance |
| 3109 购置申请 `/asset/purchase` | `asset:purchase:list` | `PURCHASE_READ` | lab_manager01/02/06 |
| 3110 经费项目 `/asset/fund` | `asset:fund:list` | `FUND_READ` | lab_manager01/02/06、teacher01/102、clerk101/102、appr101/102、noscope、dual、revokee |
| 3000 资产盘点 `/asset/inventory` | `asset:inventory:list` | `INVENTORY_READ` | technician01/02、safetydual |
| 2900 安全检查 `/asset/safety` | `asset:safety:list` | `SAFETY_READ` | schappr |
| 2700 保养计划 `/maintenance/plan` | `asset:maintenance:plan:list` | `PLAN_READ` | asset_mgr |
| 2800 校准检定 `/maintenance/calibration` | `asset:calibration:list` | `CALIBRATION_READ` | asset_mgr |

深链也被同一守卫挡回首页（`OPEN /asset/fund` → `当前账号没有该业务入口` → `/index`），
即「功能不是降级成 403，而是从界面上彻底消失」。

**根因。**
`AssetRoleCapabilities` 是**比菜单授权窄**的一张表：后端这些接口的 `@PreAuthorize` 就是菜单 perms
（`asset:fund:list` 等，`AssetApprovalTaskController` 更是 `isAuthenticated()`），
所以「持有菜单 = 后端放行 = 200」；前端 `filterAssetRoutes` 却按能力表判定，缺一个 read action 就整条收掉。
P13 的过滤代码本身按表执行、没有实现错误——错在**能力表与菜单授权不一致**，且没有反向核对。

**改法（本轮只取证，不改被测系统）。**
- 新增 `scripts/verify/sut_a_redesign/probe_role_menu_matrix.py`：DB 菜单基准 + `/getRouters` + 侧边栏实渲染
  + 逐菜单直连接口，输出「持有 ∧ 能力 ∧ 可见 ∧ 接口」四元组与五类结论；`--report-only` / `--reclassify` 可复用已落盘结果。
- 新增 `scripts/seed/create_worker_cases_p13_menu.py`：把「入口在 + 页面开 + 接口 200」固化成平台用例
  `P13-01 角色菜单与能力一致性回归（Worker 只读）`，修复后 10 角色 44 页，`mutates=False`。
- 未改 `assetMenuAccess.js` / `sys_role_menu` / `AssetRoleCapabilities`：补能力还是收回菜单属业务定性，等 Lead 定。

**怎么验证。**
- `probe_role_menu_matrix.py --aliases all`（env_variant 18095/18096、库 `ry_asset_variant`）：25 账号、
  441 次逐页导航 **0 次 4xx/5xx**（D1 的 403 确实归零），同时暴露上表 7 个「藏掉但 200」；
  证据 `.local/aredesign/evidence/role-menu/20261209-full/`（含 25 张侧边栏截图 + 4 张深链被挡截图）。
- `create_worker_cases_p13_menu.py`：case 64、**344 步 / 10 会话 / 44 页**、preflight `validate=OK`。
- **Worker 证据：task 213 PASS**（case 64，344/344 步，151 s，`quality_status=PASS`；case_result 377）。
  同一 case 的前两次（task 202 / 206）都红在 `ASSERT_RESPONSE`，根因是平台侧限制，见下条「平台坑」。

**平台坑（写进用例时踩到的）。** `engine._body_of` 把响应体截断在 **4000 字符**，超过就 `json.loads`
失败并报 `RESPONSE_NOT_JSON`——列表接口只要行数一多必中（105 个用户的 `/system/user/list`、7 条借用的
`/asset/loans` 都超）。解法：REQUEST 统一带 `pageSize=1`（单行 ≤2.6 KB），并对 5 个不分页/必然超长的接口
（`/system/user/list`、`/asset/registrations`、`/asset/finance-records`、`/asset/device/options`、
`/asset/reports/summary`）只断言 HTTP 200、不解析 body。引擎侧是否放开截断另议，不在本轮范围。

**19:12 后置复测（`.local/aredesign/evidence/role-menu/20261209-post/`，25 账号 463 次导航）。**
- 「隐藏但接口 200」**22 组 → 0**：3109/3110/3111/3000/2900/2700/2800 全部恢复可见；finance 3111、
  lab_manager 3109 均"可见 + 接口 200"。19:10 重建后的能力表按角色生效，无新的「藏合法」。
- 新增「可见但 403」1 项（2 个账号）：technician01/02 的 3000 资产盘点，页面加载时
  `/dev-api/asset/lab/list?pageNum=1&pageSize=500` 返回 403 `ASSET_FORBIDDEN`，页面弹「系统接口403异常」
  （主列表 `/asset/inventory/tasks` 是 200，所以只看接口会漏）。
- 根因**不是**能力表而是菜单权限：`/asset/lab/list` 的 `@PreAuthorize` 是 `asset:lab:list`（菜单 2301），
  2301 只授给 asset_manager/lab_user/lab_manager/auditor/clerk/appr/schclerk/schappr/procure/safety_inspector，
  technician 没有——所以 19:26 补的 `LAB_READ` 不解决问题（safetydual 因持 `asset_safety_inspector` 而正常）。
- 已验证的修法：inventory 页 `loadLabOptions()` 改调 `/asset/lab/options`
  （`@PreAuthorize('asset:device:list')`，technician 实测 200/18 条），与 D2 修 category/department 同一手法；
  不建议给 technician 授 2301（会连带放出实验场所 CRUD 入口）。修好前 3000 不写进用例。

**19:40 二次后置复测（`.local/aredesign/evidence/role-menu/20261209-post2/`，25 账号 463 次导航）。**
后端 19:28 重打包（含 technician `LAB_READ`）后结论不变：`/asset/context` 已返回 `LAB_READ`，
但 `/asset/lab/list` 仍 403——**该接口的闸门是菜单 perms `asset:lab:list`，能力表补了也没用**。
「隐藏但接口 200」仍是 0；「可见但 403」仍是 technician01/02 的 3000 这一项。

## 2026-12-09 / P13 模仿真人验收：菜单入口与业务能力对齐 + 授权哑单 + 财务审批人

**现象。**
- 用户登录系统管理员 `admin` 后，侧边栏业务入口点开就是 403；实测 49 个菜单里 24 个返回 `403 ASSET_FORBIDDEN`。
  同类问题不止 admin：clerk101 打开财务记录/维修工单、schclerk 打开经费项目/设备预约/使用资格/维修工单都 403；
  appr101/inspector 打开设备台账时「设备类别/使用部门」下拉 403 `Access Denied`。
- 业务授权页允许给「未持有该角色」的账号申请，批准后状态是 APPROVED 但用户 `scopes` 不变——一张永远不生效的哑单。
- 所有学院购置单提交时报 409「节点『财务额度核验』没有合格的审批人」，即使财务账号有有效 SCHOOL 授权。

**根因。**
- 菜单权限（`sys_menu.perms`）与 A 业务能力（`AssetAuthorization` 的 `AssetAction`）是两套判据。admin 是 RuoYi 超管，
  `*:*:*` 让菜单层全通过，但 A 业务角色为空，于是入口可见、接口全拒；页面又没有「无业务权限」空态，只剩红条。
- 授权生效查询 `selectActiveGrantScopes` 会 join `sys_user_role`——业务授权只补数据范围、不授予角色；申请时没有前置校验。
- `ApprovalRoutePlanner` 的 FINANCE 节点只查 `selectCollegeScopedUserIds`，而 business-spec §3.2 允许财务是「显式 SCHOOL」范围。

**改法。**
- 前端新增 `src/utils/assetMenuAccess.js`：按「路径 → 任一能力」表过滤 A 业务路由；`permission.js` 在注册路由/渲染侧边栏前
  用 `/asset/context.capabilities` 收口，空目录一并移除；深链被守卫拦回首页并提示。后端逐接口鉴权一条不减。
- 后端新增 `GET /asset/category/options`（登录可读、只回 id/名称/编码），`/asset/department/options` 放宽为登录可读；
  台账/验收/建账/建账详情改用只读选项接口。
- 业务授权：`AssetBusinessGrantMapper.countUserRole` + `apply` 前置 409；`/beneficiaries` 带 `roleKeys`；
  页面角色下拉只列受益人已持有角色，按钮按 `GRANT_APPLY/APPROVE/REVOKE` 能力收口（admin 不再看到必然 403 的按钮）。
- 财务审批人：`ApprovalRoutePlanner` 的 FINANCE `hasCandidate`/`canHandleNode` 同时接受 college 与 school 范围。

**怎么验证（全部真实浏览器、每岗位独立 context）。**
- `probe_menu_matrix.py`：25 个账号 × 全部侧边栏叶子，`bad` 由 24（admin）降到 **0/25 账号**；admin 菜单 49→17。
- `probe_b1_grant_ui.py` 6/6：申请→批准→生效（scopes 变化）→撤销→失效；负例：学院审批人/无能力账号按钮 0。
- `probe_p1_ui.py` 10/10（受益人改为「已持有角色、缺范围」的 noscope，符合新语义）。
- `probe_p2_ui.py` 5/5、`probe_p2_closeout_ui.py` 11/11（修复前都卡在财务审批人 409）。
- `probe_p3_ui.py` 43 pass/0 fail/3 skip；`probe_p4_ui.py` 11/11；`probe_p5_ui.py` 41/41；`probe_p6_ui.py` 23/23；
  `probe_p7_ui.py` 17/17；`probe_p8_ui.py` 17/17；`probe_p11_ui.py` 21/23（2 项见下）。
- 已知未修：学生技术档案无设备时空态缺失（P11 S05）；学生工作台探针断言口径需改为「不含管理类待办」。
- 数据：B1 探针早期版本误撤销 5 条演示授权，已按业务路径重建（grant 53–57）并清理 5 条临时授权；
  覆盖表见 `docs/sut-a-redesign/acceptance-coverage.md`。

## 2026-12-09 / 启动脚本收口（根目录四个 bat + 三处旧端口）

**现象。**
- 想让演示「双击一次就全起来」，但根目录只有 `1-`（平台）和 `2-`（A 前后端）两个；没有一键全部，也没有停止入口。照着写出来的 bat 用 LF 换行，cmd 把带中文的 `echo` 行拆成命令执行（`'��' 不是内部或外部命令`），脚本半途崩。
- `9-停止全部.bat` 原来只调 `stop_stack.ps1`，而它匹配的是 `platform_app.worker`；Worker 的真实命令行是 `python.exe -u D:\GP-WebAutoTest\worker.py`，于是「停完了」但 Worker 还活着，接着 `Start.ps1` 见 `.local/processes.json` 里活着的 pid 就抛「项目服务仍在运行，请先运行 scripts/Stop.ps1」——平台永远起不来。
- `check_stack.ps1` / `start_stack.ps1` 里还留着 B 时代的 `18080/18082` 那套旧实例：体检会多报一条与 18090 重复的 FAIL 项，启动会白起一个连 `ry_asset_verify_20261122` 的后端。

**根因。**
- bat 必须 CRLF（cmd 逐行按当前代码页解析，LF 让多字节行错位）；`.bat` 里给 `pwsh -Command` 传 `` `$ `` 也是错的 —— cmd 不展开 `$`，反引号会被当字面量交给 PowerShell。
- 「停止」有两条路径：官方 `scripts/Stop.ps1`（按 `.local/processes.json` 的 pid + 启动时间精确停，先看护后 Worker，最后删记录）与 `scripts/dev/stop_stack.ps1`（按命令行模式匹配）。后者漏了 `worker.py` 这个形状，前者只在记录完整时可用。

**改法。**
- 新增 `0-启动全部.bat`（A 后端 → A 前端 → 平台，逐段就绪等待，末行提示三环境命令）与 `9-停止全部.bat`（`Stop.ps1` → `stop_stack.ps1` → `port_status.ps1`）；两个文件按 CRLF + UTF-8 无 BOM 写入。
- 新增 `scripts/dev/port_status.ps1`：5100/18090/18092/18093/18094/18095/18096 逐个打印监听/已停，避免 bat 里拼 PowerShell。
- `stop_stack.ps1`：补 `GP-WebAutoTest\worker.py` 匹配；顺序改成 看护 → Worker/API → java → node（与 `Stop.ps1` 一致）；平台确实停干净时删 `.local/processes.json`，否则明确列出仍活着的 pid 并保留记录。
- `start_stack.ps1`：同样补 `worker.py` 匹配（否则每次都判定「没起」再拉一个，那个随即因 `worker.lock` 退出，纯噪声）；删 `18082` 后端与 `18080` 前端两条；头部注释从「4 后端 4 前端」改成「3 套」；删掉不再使用的 `$rootPwd`。
- `check_stack.ps1`：删 `18082/18080` 两条旧目标；最后一行地址 `18080` → `18090`。

**怎么验证。**
- 停 → 起全链路：`9-停止全部.bat` 停掉 5100/18090~18096 与三个 java、三个 node、看护、Worker，`.local/processes.json` 被清理；`0-启动全部.bat` 三段依次就绪（A 后端 18092、A 前端 18090、平台迁移+种子+API/Worker/DB 全 true）。
- `start_stack.ps1` 补 env_b/env_variant 后再 `check_stack.ps1`：MySQL/Redis + 7 个端口 + 中文编码 **9/9 OK**，末行 `A http://127.0.0.1:18090`。
- 三环境各 5 个代表账号登录 **5/5**；前端同源代理 `POST /dev-api/login` 200 且拿到 token；`/api/v1/health` 的 api/database/worker 三项全 true。

## 2026-12-09 / 演示口令统一（四库 + 平台密文 + 快照）

**现象。**
- 演示要用的账号口令各不相同：演示账号 8 位随机、`ai_are_*` 夹具 18 位、`admin` 20 位，而且只存在 `.local` 里；换个人演示就得先去翻文件。
- 想手动统一时三条路各自断在不同地方：只改 `sys_user` → Worker 仍用平台 `secret_config` 里的旧密文（pytest 绿、界面手点能进、平台用例全红在登录）；只改 `.local` → 库里对不上；改了库但没重建快照 → Worker 一租环境整库恢复，口令回到旧的。

**根因。**
- 口令真相分散在三处：A 库 `sys_user.password`（BCrypt）、平台 `secret_config`（AES-GCM 密文，Worker 的 `LOGIN` 只认这里）、`.local/a-redesign-runtime.json`（pytest/probe）；快照 `snapshot_v1`/`variant_v1` 是第一处整库 dump 出来的第四份副本。
- 本地 venv 没有 `bcrypt`，哈希不能自造；`pwd_update_date` 为空会在登录后弹「初始密码」模态框挡住所有点击（坑表 ⑦）。

**改法。**
- 新增 `scripts/a/unify_demo_password.py`（默认 dry-run，`--apply` 才写）：借后端真实 `PUT /system/user/resetPwd` 生成一份 BCrypt（同一明文 + 同一 salt 得到同一串），复制到四个库；`pwd_update_date=now()` 一并写；`.local` 两个凭据文件全部指向同一口令并写 `unified_password`；平台 `secret_config` 的 25 条 `*.password` 用平台自己的 `encrypt_secret` 重新加密；清 Redis 登录态（db 1/2/3）；最后逐账号真登录自检。原哈希先备份到 `.local/backup/unify-demo-password-*.json`（要退回旧口令以它为准）。
- `prepare_accounts.py::rand_password()` 优先取 `unified_password`（或 `SUT_DEMO_PASSWORD`）：否则任意一次 `bootstrap_env.py --all` 在「本地口令对不上」时都会生成新的随机口令并回写，把统一口令废掉。
- 快照：`bootstrap_env.py --all snapshot_v1 --with-uploads D:\RuoYi-Vue\uploads_a --seed-version demo-a19-v1 --no-pytest` PASS；`build_variant.py --base snapshot_v1 --db ry_asset_variant --code variant_v1`；再恢复 env_b / env_variant。新指纹 `snapshot_v1=a6472c2f12adbd4a`（82 文件 / 1,459,374B）、`variant_v1=fad5bbe0c0622ea2`。

**顺带修的两条陈旧断言（与口令无关，A19 遗留）。**
- `P12-01`（case 58）与 `P5-01`（case 41）的终局断言把同院借用审批事件写成 `APPROVE`；A19 起同院也走审批实例，节点事件是 `APPROVE_FROM_LAB`，于是 `count(distinct action)` 恒为 5 而不是 6。改成 `(left(action, 7) = 'APPROVE' or action in (...))`——不用 `like`，`ASSERT_DB` 的 SQL 里裸 `%` 会被 pymysql 当占位符（坑表 ⑱）。seed 脚本 `create_worker_cases_p5.py` / `create_worker_cases_p12.py` 同步。
- `P5-01` 仍在 step 84 红：等「安全提示遮罩 `.el-overlay-message-box`」20s 超时。那是 P5 时期的前端行为，A19/P11 之后 clerk101 打开 `/asset/handover` 不再弹这个框；要修得先定「该弹还是不该弹」（功能退化 or 设计变更），不在本轮范围。

**怎么验证。**
- 四库各 105 行更新（`ry_asset_verify_20261122` / `ry_asset_env_a` / `ry_asset_env_b` / `ry_asset_variant`），脚本内逐账号登录 **105/105 ok**；三环境 25 别名 × 3 台真登录 **25/25 ok**。
- `pytest scripts/verify/sut_a_redesign -q --ignore=...test_p12_env_binding.py` → **182 passed**（173.51s）。
- Worker：task **184**（B1-01 八角色登录）PASS；task **185**（P12-01，176 步）修断言前 FAIL 于 step 173 `c 期望 6 实际 5`，修后 task **186** **176/176 PASS**；task **187**（P5-01）红在 step 84 遮罩超时（见上）。
- `pwsh -NoProfile -File scripts\Verify.ps1` → exit 0（ruff / 平台 426 / 前端 / audit / 秘密扫描）。

## 2026-12-09 / A19 跨院/校外借用闭环 + P8 真翻页（P12 收尾）

**现象。**
- P12 验收遗留三条：①A19「跨院/校外借用」根本没实现——`asset_loan` 没有范围/校外身份/担保字段，服务没有「实验室批准后再学院批准」的第二节点，也没有校级批准与校外交接依据；②平台 `ASSERT_DB/PICK_DATA` 的数据源冻结为项目 profile（`ry_asset_env_a`），env_b/env_variant 上只能跑无 DB 断言的登录用例；③P8 Worker 的翻页分支因 lab2 只有 6 台设备（<20）从未触发。
- 另有一条真实能力缺陷：`POST /asset/lab` 必然 500（`Field 'college_id' doesn't have a default value`），导致任何「运行期新建实验室」的盘点夹具都建不出来。
- 借用列表里「担保人」这类无实验室成员关系的账号看不到自己担保的单（详情可见、列表为空）。

**根因。**
- A19 只做了校内同院一条直线：`decide()` 假定只有设备实验室负责人，没有审批实例/节点概念；`asset_loan` 没有范围维度，服务端无从判定，也没有校外策略开关。
- 平台把「库名」当成用例资产冻结，而不是运行期事实；环境租约只替换了 `base_url`。
- 组织模块的 `AssetLab` 领域对象漏了 `collegeId`，insert 不写 `college_id`（NOT NULL）。
- 列表可见性把「参与人」放在实验室范围条件内部（`范围 AND (本人 OR 参与人)`），对 denyAll 账号又被强制 `borrower_user_id=我`，参与人 OR 被整体 AND 掉。

**改法（三仓）。**
- **BE（D:\RuoYi-Vue，5 个 commit）**：`5711dab6` A19 主体（`borrow_scope/borrower_kind/担保/各级审批留痕/校外交接/续借 route_stage/asset_loan_document/asset_loan_scope_policy`，复用 `AssetApprovalInstance` 的 `[FROM_LAB] / [FROM_LAB,FROM_COLLEGE] / [FROM_LAB,FROM_COLLEGE,SCHOOL]` 三级路由，APPROVED 才建占用；校外交接登记签收依据+实物签收人+`operator_user_id`，不伪造校外登录；附件按参与人鉴权、404 不泄露存在性）、`7900958b` 工作台「待审批借用」只给真实管实验室的人、`71014478` 首跑 5 条修复（列表参与人可见、归还验收唯一键复用、续借层级、`KEY_REUSED`、`EXTERNAL_INFO_MISSING`）、`b1a54571` denyAll 账号列表不再强制本人、`080bc8ca` 实验室 `college_id` 写入与校验、`f8ebbab2` 实验室负责人并入盘点 checker 候选（去重+能力校验）。
- **迁移**：`073_aredesign_a19_loan_scope.sql`（+rollback）与 `074_aredesign_a19_menu_perms.sql`（+rollback），已应用四库；073 另建 `asset_env_probe`（平台环境自证）与 `asset_loan_document`，两处 NOT NULL→NULL（校外借用人无部门、校外交接无账号）。
- **FE（D:\RuoYi-Vue3，2 个 commit `11d62d9`/`42c6e72`）**：借用列表范围筛选/徽标/校内外两套新建表单（策略关闭禁用）、详情审批进度（code/name 真实形状）/担保卡（`SPONSOR_CONFIRM`/`SPONSOR_REJECT` 单一口径）/校外信息（证件脱敏）/签收依据/时间线/`allowedActions`、handover 校外签收字段、续借按 `route_stage`、18+ testid。
- **PF（平台，见下一条目）**：Worker 按租用环境绑定业务库 + `ENV_CODE/ENV_DB/ENV_MARKER` + `asset_env_probe` 探针 + `POST /tasks{environment_code}` + 清理脚本 `--env`。
- **演示数据**：`demo_ops.py` 增加 11013（跨院已归还）/11014（校外已归还，含担保/三级审批/签收单/无 sys_user），事件名与后端对齐（`APPROVE_FROM_LAB` 等）；`build_demo_dataset.py` 支持 `LOAN` 审批实例的申请人校验、`demo_core.py` 增加 `asset_loan_document` 清空与主键。种子 `--confirm` 两遍 `contentDigest` 相同（`40eee529…`）。
- **P8 翻页**：`create_worker_cases_p8.py` 新增 P8-04（运行期建 `P12PAGE_<runKey>` 专用实验室 + 25 台 legacy-intake 设备，第一页 20/第二页 5，跨页无重复/无漏项/范围只含夹具实验室），`clean_worker_a19.py` 同时认 A19 与 P12PAGE 三路谓词。

**怎么验证。**
- `pytest scripts/verify/sut_a_redesign -q --ignore=scripts/verify/sut_a_redesign/test_p12_env_binding.py` → **182 passed**（166 基线 + A19 16）；`test_p12_env_binding.py` 单独跑 **3 passed**（Worker 会整库恢复，不能与常规 pytest 同会话）。
- **A19 pytest 16 条**：同院回归、跨院 PENDING_COLLEGE 无占用、学院审批人按设备学院、越序 409、自批/越权、校外默认关闭+开关、材料/担保校验、担保门、三级审批链与占用、校外无 sys_user/不可见、校外交接 operator/签收/无 RECEIVE、担保人归还、续借 LAB→COLLEGE、幂等/版本、附件参与人鉴权。
- **Worker A19 task 155**：case 61 跨院 **127/127**、case 62 校外 **187/187**，314/314 步全绿；终局 `RETURNED`、占用 RELEASED、`operator_user_id=182`、`external_receiver_name/receipt_no`、`sys_user` 无联系人、`db=ry_asset_env_a`/`marker=AREDESIGN-ENV_A`。
- **三环境绑定**：task 161/160/162（env_a/env_b/env_variant）各 PASS，`environment_code` 回显与租约对台，`database()`/`marker` 一一对应，另两库零该 mark 行，清理零残留。
- **P8 task 170**：4/4 PASS，**917/917 步**；D 翻页实测「共 25 条 20 条/页」第一页 20（D01→D20）、第二页 5（D21→D25）、DB 25 行/25 台唯一/全属夹具实验室/外实验室 0/任务仍 IN_PROGRESS。
- **平台**：`pytest tests -q` **426 passed**；`ruff` 全绿；快照 `snapshot_v1=a1c24973…`（seed `demo-a19-v1`，71 文件）、`variant_v1=cd18a29c…`；`bootstrap_env.py --all snapshot_v1 --with-uploads … --seed-version demo-a19-v1 --no-pytest` PASS（`env_probe.seeded=true`）。
- **数据事故与恢复（记录）**：BE 在 env_b 用原生 JDBC DML 造负向状态时 `rollback()` 未生效，改了 `sys_user_role`；已恢复并与 env_a 逐行比对（109 行、集合无差异），四库 `probe` 残留 0。后续负向验证改用桩+只读。

**遗留 / 已知限制（不粉饰）。**
- `GET /asset/lab/{id}/members` 未区分 checker/verifier 两种候选；本轮 verifier 走 allow-create + DB 断言，接口拆分留后续。
- 借用 `PENDING_*` 列表行的 `allowedActions` 会多 1–2 次查询（N+1，仅在审批阶段行触发）；`amend` 仍允许已建实例的 SUBMITTED 单改时段（`business_version` 会落后，不影响决定）。
- 借用附件只校验扩展名 + 20MB，无内容类型白名单/杀毒；校外经办未限角色（任何有 `asset:loan:add` 的账号可经办，担保人须 teacher/lab_manager）。
- `asset_env_probe` 不进数据指纹，但改变结构指纹：**迁移后必须重建快照**，否则 preflight 拒绝恢复。
- A15 仍按 B 退役不适用；旧 `asset_device_scrap` 历史行只读保留。

## 2026-12-09 / Worker 按租用环境绑定业务库（A19 §8 / PF-DB）

**现象。**
- `PICK_DATA` / `ASSERT_DB`（含 `invariants`）里的数据源是**保存用例时冻结**的，`database` 恒为项目 profile 里的 `ry_asset_env_a`。Worker 租到 env_b / env_variant 时整库恢复的是那台环境，库断言却还连 env_a：**断言通过看的是别的库**，写夹具也写错了地方。P12 遗留里写的就是这条「平台 DB 断言数据源冻结」。
- 同一任务收尾的自动清理（`cleanup.auto`）走 `profile.datasource`，同样指 env_a：在 env_b 上跑出来的夹具，按谓词去 env_a 删——删不到是轻的，删到别处同名标识才是事故。
- 三个环境库之间没有任何"我在哪"的自证手段：`SELECT database()` 只能证明连了哪台 MySQL，证明不了这份数据属于哪个环境。
- 清理脚本一律写死 `ry_asset_env_a`（`.local/a-redesign-runtime.json → db.database`），env_b/env_variant 上的夹具清不到。

**根因。**
- 环境租约只覆盖「浏览器访问哪个前端 / 恢复哪个库」，**没有覆盖"业务断言连哪个库"**：`runtime_env` 只替换了 `base_url`，Engine 拿不到 `db_name`，于是 DB 步骤只能沿用快照里的冻结值。
- "库名"被当成用例资产冻结，而不是运行期事实；缺失时又没有任何失败路径，于是错误表现为"断言总是通过/偶尔失败"，而不是"接错了库"。

**改法。**
- **绑定解析（唯一入口）**：`env_service.binding(env, lease, project_id)` + `binding_for_task(task_id)`（按 `released_at IS NULL` 取当前租约）产出 `env_code/db_name/backend_url/frontend_url/upload_dir/environment_id/lease_id/env_project_id/project_id`；不补任何默认库名。
- **Engine**：新增 `Engine(..., env_binding=)`；`_datasource(step)` 统一走 `_bind_env_database()`，返回 `{**冻结配置, database: env.db_name, env_code, db_name}`（host/port/user/secret_id/timeout/charset/max_rows 原样，且**返回副本、不改 `step["datasource"]`**）。`assert_db`、`_assert_invariants`、`pick_data` 三条路径全部经它；evidence 增记 `database`/`env_code`（`db_env`/`db`/`pick`/`invariants`）。
- **失败面（全部 `DATASOURCE_ENV_UNMAPPED`，task-level）**：无租约 / 绑定为空 / 缺 `env_code` / `db_name` 为空 / 环境 `project_id` 与任务项目不一致（`NULL`=共享池放行）。错误信息只带 env_code 与 project_id，**不含 host/user/口令**；**不存在 `or "ry_asset_env_a"` 任何形式的兜底**。
- **内置变量**：构造 Engine 时按绑定注入 `ENV_CODE` / `ENV_DB` / `ENV_MARKER=AREDESIGN-<env_code>`（覆盖同名，平台事实优先；无租约时不注入）。**用法固定两条，别写 `${ENV_DB}`**——`${}` 是冻结期字符串插值（SQL 里出现会被提交时替换，坑表第 18 条），运行期事实只能这样取：
  - SQL 参数：`where env_code = :ENV_CODE` + `params: ["ENV_CODE=ENV_CODE"]`（走现有 `_bindings`）；
  - 断言右值：`expect: ["db=$ENV_DB", "marker=$ENV_MARKER"]`，只认 `$NAME` 一种插值，`$$` 转义成字面 `$`，未知变量报 `VARIABLE_MISSING`（不静默留空）。`validation.VARIABLES` 未改动。
- **任务级清理**：`runtime.auto_cleanup` 用 `binding_for_task` 覆盖 `config["database"]`；无租约 → `DATASOURCE_ENV_UNMAPPED`（任务仍绿，只记 `CLEANUP_FAILED`）。`cleanup.run()` 增加 `database_before`/`database_after`（`SELECT DATABASE()`，**同一连接、提交前后各一次**），`task.cleanup` 增记 `env_code/db_name/database_before/database_after`。
- **指定环境（新建任务时选环境）**：`POST /tasks` 接受可选 `environment_code`（`TaskInput` 校验 `^[a-z][a-z0-9_]{0,31}$`），存在 `task.matrix.environment_code`，`task_view` 回显。建任务时就校验（`env_service.pinned`：不存在 400 `ENVIRONMENT_UNKNOWN`、跨项目 400 `ENVIRONMENT_NOT_IN_PROJECT`、BROKEN 409 `ENVIRONMENT_BROKEN`）。`env_service.acquire(env_code=…)` 只认指定那一台：**不空闲就 `ENV_UNAVAILABLE`，绝不改租别的环境**。为什么必须加：没有它，"env_b/env_variant 上的绑定证据"只能靠"恰好 env_a 被占着"凑出来，等于没证据。
- **marker 大小写定死为大写**：`env_service.env_marker()` → `AREDESIGN-ENV_A`，`restore.py` 写同一个字符串（两处都有交叉注释）。A19 验收 `test_p12_env_binding.py` 按 `env_code.upper()` 比对，契约里的 `<ENV_CODE>` 从本次起**一律按大写求值**；用例侧断言写 `expect: ["marker=$ENV_MARKER"]`，不要自己拼小写。
- **环境探针**：`scripts/env/restore.py` 新增 `seed_env_probe()`，在**恢复数据与自增之后、指纹校验之前**按 `env_code` upsert `asset_env_probe(marker='AREDESIGN-<ENV_CODE 大写>')`；`--target-db` 演练也写（`env_code` 用被演练环境）。三分支分开：写成功 `seeded=True`；表不存在 → `seeded=False, table_missing=True`（迁移 073 未应用，恢复继续但证据里明写）；**表存在但写入失败 → 抛 `SnapshotError` 让恢复失败**。`scripts/env/env_common.py` 增 `PROBE_TABLE` 与 `FINGERPRINT_EXCLUDED`，`fingerprint()` 排除探针表（与审计表同机制，表不存在时是 no-op，历史快照指纹不变）。`bootstrap_env.step_restore` 摘要带 `env_probe`。
- **清理脚本去固定库名**：`clean_worker_p12.py` 与 `p3/p4/p5/p6/p7/p8/p10/p11.py` 统一加 `--env env_a|env_b|env_variant`（默认 `env_a`），库名/上传目录取 `.local/env.json` 的 `environments[env]`（未知环境→明确 SystemExit，不猜）；输出打印目标库名与上传目录，**不打印账号口令**；p11 的 `upload_dir()`/`delete_files()` 与 p10 的 `--files-root`（默认值）都跟着 env 走——只清库行不清文件会留孤儿文件。**未改任何删除谓词与表白名单。**

**怎么验证。**
- `pytest tests -q` → **426 passed**（基线 391 + 新增 35：`tests/test_env_db_binding.py` 34 条覆盖"env_b 绑定后 database=ry_asset_env_b / 无租约与缺 db_name 与跨项目都报 `DATASOURCE_ENV_UNMAPPED` / 错误信息不含账号与口令 / 冻结步骤不被就地改 / 三路径同绑定 / 内置变量注入与覆盖 / `$VAR` 正误与 `$$` 转义 / `ENV_MARKER=AREDESIGN-ENV_B` / `POST /tasks` 指定环境回显与三类拒绝 / `acquire(env_code=)` 只租指定那台、不传时仍按 id 取第一台 FREE / 平台库 URI 与 profile datasource 前后一致"；`tests/test_auto_cleanup.py` 增"无租约必须显式失败、任务仍 COMPLETED"）。日志 `.local/tmp/pfdb-tests-4.log`。
- `ruff check platform_app tests scripts/env scripts/verify/sut_a_redesign` → All checks passed（本包文件）。
- 探针三分支实测：表不存在 → `seeded=False/table_missing=True` 且无写入；假连接模拟 INSERT 失败 → 抛 `SnapshotError`；`env_code` 空白 → 抛 `SnapshotError`。
- 清理脚本逐个 `--help` + dry-run 全 exit 0，默认仍打到 `ry_asset_env_a`；`--env env_b` → `ry_asset_env_b`、`--env env_variant` → `ry_asset_variant`，`--env env_zzz` 明确拒绝。dry-run 前后 `env_a/env_b/env_variant` 的 `asset_device=53 / asset_loan=12 / 带标记行=0` 不变。

**遗留 / 依赖。**
- `asset_env_probe` 由 A19 迁移 `073` 创建（be-a19）。073 落到四个 A 库后**必须重建 `snapshot_v1`/`variant_v1`**：探针表不进数据指纹，但会改变**结构指纹**，不重建时 `preflight` 会以结构不一致拒绝恢复。
- 本次改动要**重启平台（5100）**才在 Worker 侧生效（`platform_app/**`），重启由 Lead 统一安排；重启后需在三环境各跑一次带 `ASSERT_DB`（`select marker, database() from asset_env_probe`）的用例做真数据来源证据。
- 尚未参数化：`scripts/verify/sut_a_redesign/clean_worker_a19.py`（QA 新建，不在本包范围）仍需确认是否也要 `--env`。


---

2026-12-08 及更早的条目已归档到 `.local/archive/20261210/CHANGELOG-2026-12-08-and-earlier.md`；完整历史见 `git log`。

