"""能力表的结构守卫：每个端点都必须被归类，改错表就要红。

这组用例的价值不在"覆盖了哪些端点"，而在**新增端点时必然被问一次**：
是项目级还是平台级？什么级别？没回答就红。
"""

from platform_app import capabilities


def api_pairs(app):
    pairs = set()
    for rule in app.url_map.iter_rules():
        if not rule.rule.startswith("/api/v1"):
            continue
        for method in rule.methods - {"HEAD", "OPTIONS"}:
            pairs.add((method, rule.rule))
    return pairs


def test_every_route_is_classified(app):
    unknown = sorted({(m, rule) for m, rule in api_pairs(app) if not capabilities.is_classified(rule)})
    assert not unknown, f"这些路由既不属于项目也不属于平台，先做决定再合并：{unknown}"


def test_no_stale_overrides(app):
    """表里指向不存在的路由 = 有人改了路径没改表，这条能抓住。"""
    routes = api_pairs(app)
    stale = sorted(
        {key for key in set(capabilities.MANAGE) | set(capabilities.WRITE) if key not in routes}
    )
    assert not stale, f"这些能力声明已经没有对应路由：{stale}"


def test_manage_is_owner_only_and_everything_else_never_reads_on_write(app):
    for method, rule in capabilities.MANAGE:
        assert capabilities.need_for(method, rule) == "manage", (method, rule)
    for method, rule in api_pairs(app):
        if not capabilities.is_project_scoped(rule):
            continue
        need = capabilities.need_for(method, rule)
        assert need in capabilities.LEVELS, (method, rule, need)
        if method != "GET" and (method, rule) not in capabilities.MANAGE:
            assert need in {"write", "manage"}, f"写端点却只要 {need}：{method} {rule}"


def test_admin_project_actions_point_at_real_routes(app):
    assert capabilities.ADMIN_PROJECT_ACTIONS <= api_pairs(app)


def test_admin_project_writes_default_to_denied(app):
    allowed = {
        ("POST", "/api/v1/tasks/<int:row_id>/cancel"),
        ("PATCH", "/api/v1/projects/<int:row_id>"),
    }
    for method, rule in api_pairs(app):
        if not capabilities.is_project_scoped(rule):
            continue
        expected = method != "GET" and (method, rule) not in allowed
        assert capabilities.admin_forbidden_write(method, rule) == expected, (method, rule)


def test_the_three_deliberate_denials_are_declared(app):
    """三条刻意不给 editor 的能力：环境写、定时回归、成员管理。"""
    for key in [
        ("PUT", "/api/v1/projects/<int:row_id>/environment"),
        ("POST", "/api/v1/projects/<int:row_id>/schedules"),
        ("PATCH", "/api/v1/schedules/<int:row_id>"),
        ("POST", "/api/v1/schedules/<int:row_id>/run-now"),
        ("POST", "/api/v1/projects/<int:row_id>/members"),
        ("DELETE", "/api/v1/projects/<int:row_id>/members/<int:user_id>"),
    ]:
        assert key in capabilities.MANAGE, key
    # 环境只读降到 write：editor 能看（跑任务要它），但不能改
    assert capabilities.need_for("GET", "/api/v1/projects/<int:row_id>/environment") == "write"
