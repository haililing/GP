"""HTTP 路由权限级别映射与管理员用例禁写清单（capabilities.py）。

职责概述：
集中声明全平台 API 路由所需的项目权限等级（read / write / manage）与无需项目上下文的平台级路由前缀，
并通过 ADMIN_FORBIDDEN_WRITE 明确约束平台管理员不可创建或修改测试用例与套件（统一在 api.require_project 拦截）。
"""

LEVELS = {"read": 1, "write": 2, "manage": 3}
READ_METHODS = {"GET", "HEAD"}

# 这些路径不属于任何项目：判定靠自己（admin 专属或按项目过滤）
NO_PROJECT_PREFIXES = (
    "/api/v1/auth",
    "/api/v1/health",
    "/api/v1/users",
    "/api/v1/settings",
    "/api/v1/keywords",
    "/api/v1/system-logs",
    "/api/v1/reports",
    "/api/v1/environments",
)

# 这些路径按前缀归属某个项目
PROJECT_PREFIXES = (
    "/api/v1/projects",
    "/api/v1/pages",
    "/api/v1/states",
    "/api/v1/elements",
    "/api/v1/test-cases",
    "/api/v1/step-templates",
    "/api/v1/steps",
    "/api/v1/datasets",
    "/api/v1/suites",
    "/api/v1/terms",
    "/api/v1/roles",
    "/api/v1/secrets",
    "/api/v1/tasks",
    "/api/v1/artifacts",
    "/api/v1/defects",
    "/api/v1/requirements",
    "/api/v1/visual-diffs",
    "/api/v1/schedules",
)

# 项目所有者负责项目成员、执行策略和被测目标。
MANAGE = {
    ("POST", "/api/v1/projects/<int:row_id>/asset-catalog"),
    *((method, "/api/v1/projects/<int:row_id>/lifecycle/<string:kind>/<int:target_id>")
      for method in ("GET", "PATCH", "DELETE")),
    ("PUT", "/api/v1/projects/<int:row_id>/login-paths"),
    ("POST", "/api/v1/projects/<int:row_id>/login-accounts"),
    ("PATCH", "/api/v1/projects/<int:row_id>"),  # 改名 / 停用 / 转移所有者
    ("DELETE", "/api/v1/projects/<int:row_id>"),
    ("PUT", "/api/v1/projects/<int:row_id>/environment"),  # 网络边界：能改就能让浏览器访问任意地址
    ("GET", "/api/v1/projects/<int:row_id>/schedules"),  # 定时回归属于项目级策略
    ("POST", "/api/v1/projects/<int:row_id>/schedules"),
    ("PATCH", "/api/v1/schedules/<int:row_id>"),
    ("DELETE", "/api/v1/schedules/<int:row_id>"),
    ("POST", "/api/v1/schedules/<int:row_id>/run-now"),
    ("GET", "/api/v1/projects/<int:row_id>/members"),
    ("POST", "/api/v1/projects/<int:row_id>/members"),
    ("DELETE", "/api/v1/projects/<int:row_id>/members/<int:user_id>"),
}

# 项目 PATCH 对管理员进一步限制为只接受 owner_id。
ADMIN_PROJECT_ACTIONS = {
    ("POST", "/api/v1/tasks/<int:row_id>/cancel"),
    ("PATCH", "/api/v1/projects/<int:row_id>"),
}

# 比 GET 默认的 read 更高的读：能读环境才能跑任务，但只有 owner 能改
WRITE = {
    ("GET", "/api/v1/projects/<int:row_id>/environment"),
}


def is_project_scoped(rule):
    return any(rule == prefix or rule.startswith(prefix + "/") for prefix in PROJECT_PREFIXES)


def is_classified(rule):
    return is_project_scoped(rule) or any(
        rule == prefix or rule.startswith(prefix + "/") for prefix in NO_PROJECT_PREFIXES
    )


# 相同路径上的读取和写入可能需要不同权限，所以要连同 HTTP 方法一起判断。
def need_for(method, rule):
    method = method.upper()
    key = ("GET" if method in READ_METHODS else method, rule)
    if key in MANAGE:
        return "manage"
    if key in WRITE:
        return "write"
    return "read" if method in READ_METHODS else "write"


# 用户与权限管理区分平台维护权和项目写权限。管理员可跨项目查看，写操作仅放行 ADMIN_PROJECT_ACTIONS 中的例外。
def admin_forbidden_write(method, rule):
    """项目写操作默认由测试人员承担，管理员拥有明确的处置权限。"""
    key = (method.upper(), rule)
    return is_project_scoped(rule) and key[0] not in READ_METHODS | {"OPTIONS"} and key not in ADMIN_PROJECT_ACTIONS
