# 项目协作与权限划分（已实现）

> 状态：**2026-12-04 已实现结构版**（三层判定、能力表、成员端点、前端显隐、语义用例、真机演示）。
> 实现与本文的三处差异见文末「实现差异」。
> 决策来源：2026-12-04 与 YG 确认的三条——① 做项目协作；② 凭据按"owner/editor 可写、editor 不可读值"；
> ③ 定时回归限定 owner。

## 1. 现状（实现前的事实，别凭印象改）

| 项 | 现状 |
|---|---|
| 平台角色 | `User.role` ∈ `{admin, tester}`，FK 到 `role` 表 |
| 项目归属 | `Project.owner_id`（单一所有者） |
| 访问判定 | `security.project_access(project_id)`：admin 全通；否则 `owner_id == 自己`，不满足一律 **404** |
| 项目列表 | `GET /projects`：非 admin 强制 `owner_id == g.user.id` |
| admin 专属 | 仅 4 组：`/users*`、`/settings/execution`、`PATCH /keywords/<code>`、`/system-logs` |
| 结论 | **项目所有者 = 项目内的管理员**，项目内没有任何分级 |

**注意**：`RoleBinding` 不是用户角色绑定，它绑的是「被测系统业务角色 → 凭据名」（如 `student → b2_student`）。
用户权限与它无关，改造时**不要动它**。

## 2. 目标模型

### 2.1 两层角色

- **平台角色**（已有，不改）：`admin` / `tester`
- **项目角色**（新增）：`owner` / `editor` / `viewer`

### 2.2 归属规则

```
Project.owner_id            —— 唯一所有者，隐式拥有 owner 角色
project_member(project_id, user_id, role)  —— 额外协作者，role ∈ {editor, viewer}
```

**不把 owner 写进 member 表**。理由：两个地方都能表达"谁是 owner"，就一定会出现两处不一致；
`owner_id` 是既有的、被 19 个项目引用的字段，保留它做唯一真相，member 表只存"额外的人"。

成员可被设为 `editor` 或 `viewer`；**不允许**通过 member 表把某人提升为 owner——转移所有者是单独动作
（`PATCH /projects/{id}` 里的 `owner_id`，仅 admin 或当前 owner 可操作）。

### 2.3 表结构

```sql
CREATE TABLE project_member (
  id          INT AUTO_INCREMENT PRIMARY KEY,
  created_at  DATETIME(6) NOT NULL,
  project_id  INT NOT NULL,
  user_id     INT NOT NULL,
  role        VARCHAR(16) NOT NULL,   -- editor | viewer
  added_by    INT NULL,
  UNIQUE KEY uq_member_project_user (project_id, user_id),
  KEY ix_member_user (user_id),
  CONSTRAINT fk_member_project FOREIGN KEY (project_id) REFERENCES project(id),
  CONSTRAINT fk_member_user    FOREIGN KEY (user_id)    REFERENCES user(id)
);
```

迁移：`u20261204_project_member`，`down_revision = "t20261204_keyword_width"`。
**不回填历史数据**——19 个项目的 owner 都已由 `owner_id` 表达，回填只会制造两份真相。

## 3. 判定逻辑（唯一改动点）

```python
# platform_app/security.py
LEVELS = {"read": 1, "write": 2, "admin": 3}

def project_access(project_id, need="read"):
    project = db.session.get(Project, project_id)
    level = role_of(project, g.user)          # 0 无权限 / 1 viewer / 2 editor / 3 owner
    if g.user.role == "admin":
        level = 3
    if not project or level == 0:
        raise AppError("NOT_FOUND", "资源不存在", 404)      # 不泄露存在性
    if level < LEVELS[need]:
        raise AppError("FORBIDDEN", f"需要 {need} 权限", 403)  # 项目内明确告知
    return project

def role_of(project, user):
    if project is None:
        return 0
    if project.owner_id == user.id:
        return 3
    member = db.session.scalar(
        select(ProjectMember).where(
            ProjectMember.project_id == project.id, ProjectMember.user_id == user.id
        )
    )
    return {"editor": 2, "viewer": 1}.get(member.role, 0) if member else 0
```

**两条语义必须分开**：
- 跨项目 → **404**（不让人探到"这个项目存在"）
- 项目内权限不足 → **403**（明确告诉他还缺什么）

`GET /projects` 的过滤同步改成"owner 或成员"：

```sql
WHERE project.owner_id = :uid OR project.id IN (SELECT project_id FROM project_member WHERE user_id = :uid)
```

## 4. 能力矩阵（实现时按这张表标注端点）

| 能力 | 端点 | admin | owner | editor | viewer |
|---|---|---|---|---|---|
| 用户管理 | `/users*` | ✓ | — | — | — |
| 执行配置 | `/settings/execution` | ✓ | — | — | — |
| 关键字启停 | `PATCH /keywords/<code>` | ✓ | — | — | — |
| 系统日志 | `/system-logs` | ✓ | — | — | — |
| 建项目 | `POST /projects` | ✓ | — | — | — |
| 项目详情/改名/停用 | `GET/PATCH /projects/{id}` | ✓ | ✓ | 只读 | 只读 |
| **转移所有者** | `PATCH /projects/{id}` (owner_id) | ✓ | ✓ | — | — |
| **成员管理** | 新增 `GET/PUT/DELETE /projects/{id}/members` | ✓ | ✓ | — | — |
| **环境与 origin** | `GET/PUT /projects/{id}/environment` | ✓ | ✓ | *只读* | — |
| 凭据 | `GET/POST /projects/{id}/secrets`、`DELETE /secrets/{id}` | ✓ | ✓ | 写，**值不可读** | — |
| Profile / 术语 / 业务角色 | `/projects/{id}/profile`、`/terms*`、`/roles*` | ✓ | ✓ | ✓ | 只读 |
| 页面 / 元素 / 状态 | `/projects/{id}/pages`、`/pages/{id}/elements`、`/pages/{id}/states` | ✓ | ✓ | ✓ | 只读 |
| 用例 / 步骤 / 模板 / 数据集 / 套件 / 依赖 | `/test-cases*`、`/step-templates*`、`/datasets*`、`/suites*` | ✓ | ✓ | ✓ | 只读 |
| 单步试运行 | `POST /test-cases/{id}/probe` | ✓ | ✓ | ✓ | — |
| 元素定位自检 | `POST /elements/{id}/validate` | ✓ | ✓ | ✓ | — |
| 提交任务 | `POST /tasks`、`POST /tasks/{id}/submit` | ✓ | ✓ | ✓ | — |
| 取消任务 | `POST /tasks/{id}/cancel` | 任意 | 项目内 | **仅自己提交的** | — |
| 结果 / 发现 / 看板 / 视觉 / 报告 | `GET /tasks/*`、`/projects/{id}/findings|dashboard|visual/*`、`report.docx` | ✓ | ✓ | ✓ | ✓（只读） |
| 接受视觉基线 | `POST /visual-diffs/{id}/accept` | ✓ | ✓ | ✓ | — |
| 缺陷立项与流转 | `/projects/{id}/defects`、`/defects/{id}` | ✓ | ✓ | ✓ | 只读 |
| **定时回归** | `/projects/{id}/schedules`、`/schedules/*` | ✓ | ✓ | **—** | — |
| 证据 / 运行日志 | `/tasks/{id}/evidence`、`/tasks/{id}/logs`、`/artifacts/{id}` | ✓ | ✓ | ✓ | ✓ |

### 三条刻意不给 editor 的能力

1. **环境与 `allowed_origins`**：它是平台的网络边界。能改它就能让 Worker 的浏览器访问任意地址，
   配合 `OPEN` 关键字等于"任意出网"。这是整个设计里唯一不能妥协的一条。
2. **定时回归**：它持续占资源（调度循环），属于项目级策略而非编辑动作。
3. **成员管理**：能加人就能把自己不认识的人拉进来，属于 owner 职责。

## 5. 实现顺序（下一轮照这个走）

1. `project_member` 表 + 迁移 `u20261204_project_member`（不回填）
2. `security.project_access(project_id, need)` + `role_of()`；**先改这一处，再改端点**
3. `GET /projects` 过滤改成 owner 或成员
4. 端点逐个标注 need 级别（按 §4 表，共 12 组）
5. 新增成员管理三端点：`GET/POST /projects/{id}/members`、`DELETE /projects/{id}/members/{user_id}`
6. 前端：
   - `Users.vue` 不变（平台角色仍是两档）
   - 工作台「环境与凭据」页签按能力隐藏编辑按钮
   - 新增「成员」区块（仅 owner/admin 可见）
   - 顶栏显示当前项目角色（owner/editor/viewer），viewer 隐藏所有写按钮
7. 测试：**每个端点一组"越权必须失败"的用例**（见 §6）
8. 真机双账号演示（见 §7）

## 6. 验收标准（缺一条都不算做完）

- [ ] tester 访问别人项目 → **404**（不是 403）
- [ ] viewer 读报告 200、提交任务 **403**、改用例 **403**
- [ ] editor 能改用例、能跑、**不能改环境**（403）、**不能管成员**（403）、**不能建定时回归**（403）
- [ ] editor 取消别人提交的任务 → 403；取消自己的 → 202
- [ ] admin 跨项目全部 200
- [ ] `GET /projects` 对 tester 返回 owner + 成员项目，不含无关项目
- [ ] 移除成员后立即失去访问（同一事务内生效，不需重登）
- [ ] 以上每条都有对应 pytest，且**改坏判定逻辑时至少 3 条会红**

## 7. 真机演示脚本（答辩 30 秒版）

1. `tester` 登录 → 项目列表只有自己的项目 A
2. 直接访问 admin 的项目 B 的 URL → **404**
3. `admin` 把 tester 加进 B，角色 `viewer`
4. `tester` 刷新 → B 出现在列表，能看报告、能导出 Word
5. `tester` 点「提交执行」→ **403 需要 write 权限**
6. `admin` 把角色改成 `editor` → `tester` 能跑任务，但「环境与凭据」页签的保存按钮消失（后端也 403）

## 8. 明确不做

- 权限点表（permission/role 两张表 + 细粒度 key）：毕设规模下只增加解释成本
- 自定义角色、字段级权限、组织/团队层级
- 跨项目的资源分享（基线、用例模板跨项目复用）

## 9. 实现差异（2026-12-04）

三处与本文原方案的差异，都是为了"名不撒谎"或"少一次重复劳动"：

1. **级别叫 `manage` 而不是 `admin`**：`LEVELS = {read:1, write:2, manage:3}`。§3 原文写的是
   `{"read","write","admin"}`，但项目内最高级不是平台管理员，叫 `admin` 会让人以为"项目管理员"；
   而环境 GET 又要 `write`（editor 能读）、PUT 要 `manage`，用 `admin` 表达"环境写"更莫名其妙。
   语义不变：`manage` = owner/admin。
2. **能力表是显式的，不是逐个 handler 手写**：`platform_app/capabilities.py` 用"读取默认 + 显式覆盖"
   表达 §4 的矩阵，`api.require_project()` 按 `request.url_rule` 查表。好处是
   `tests/test_capabilities.py` 能强制"新端点必须归类"，`tests/test_permissions.py` 只留语义断言
   （§6 八条 + 三条刻意不给 editor 的能力），不必为 53 个端点各写一条越权用例。
3. **成员端点支持 `username`**：`POST /projects/{id}/members` 接受 `user_id` 或 `username`。
   平台只对 admin 开放用户列表，owner 若只能填数字 ID，等于没有可用的添加方式。

另外一处**行为变更**：`POST /tasks/{id}/cancel` 原来 `@protected(admin=True)`，现在按 §4 矩阵走
项目内判定——owner/admin 可取消任何一条，editor 只能取消 `Task.created_by == 自己` 的（`created_by` 本来就在库里，
不需要新规则）。

