"""B4 按谓词清理（`cleanup`）：这一层测的是"删不掉"，不是"能删"。

删数据是平台唯一不可逆的动作，所以测试的重心放在**拒绝路径**上：
一条不安全的谓词只要有一条能穿过校验，`1=1` 就有机会真的被执行。
"能删对"由 `DELETE ... WHERE` 本身保证；"删不错"才是这里要证明的。

两层校验各测一遍：
- `cleanup.validate_rule`：谓词与表名的纯逻辑（不需要数据库）
- `POST /projects/{id}/cleanup`：项目没声明清理范围时，连库都不连
"""

import pytest

from platform_app import cleanup

ALLOWED = ["asset_device"]


@pytest.mark.parametrize(
    "where",
    [
        "1=1",  # 没有任何字面量
        "asset_code is not null",  # 同上
        "asset_code like '%'",  # 字面量以 % 开头 = 全表
        "asset_code like '%测试%'",  # 隐藏在前缀后面的全表匹配
        "",  # 空条件
        "asset_code like 'PH2_%'; drop table asset_device",  # 多语句
        "asset_code like 'PH2_%' -- 注释",  # 注释符
        "asset_code like 'PH2\\_%'",  # 反斜杠转义绕过
    ],
)
def test_unsafe_predicates_are_rejected(where):
    with pytest.raises(cleanup.CleanupError) as exc:
        cleanup.validate_rule({"table": "asset_device", "where": where}, ALLOWED, 200)
    assert exc.value.code.startswith("CLEANUP_")


def test_a_deterministic_predicate_passes():
    table, where = cleanup.validate_rule(
        {"table": "asset_device", "where": "asset_code like 'PH2_%'"}, ALLOWED, 200
    )
    assert table == "asset_device"
    assert "PH2_" in where


def test_tables_outside_the_declared_scope_are_rejected():
    with pytest.raises(cleanup.CleanupError) as exc:
        cleanup.validate_rule({"table": "sys_user", "where": "user_name like 'PH2_%'"}, ALLOWED, 200)
    assert exc.value.code == "CLEANUP_TABLE_NOT_ALLOWED"
    # 表名本身合法但没声明，与"表名写错"要分开报
    with pytest.raises(cleanup.CleanupError) as bad:
        cleanup.validate_rule({"table": "asset-device", "where": "a like 'X%'"}, ALLOWED, 200)
    assert bad.value.code == "CLEANUP_TABLE_INVALID"


def test_no_declared_scope_means_no_cleanup_at_all(assets, client):
    """没声明过 `cleanup.tables` 的项目，任何清理请求都不该连上被测库。"""
    pid = assets["project"]["id"]
    res = client.post(
        f"/api/v1/projects/{pid}/cleanup",
        json={"rules": [{"table": "asset_device", "where": "asset_code like 'PH2_%'"}]},
        headers=assets["headers"],
    )
    assert res.status_code == 400
    assert "清理范围" in res.json["message"]


def test_declared_scope_still_requires_a_datasource(assets, client):
    """表声明了但数据源没启：报"没有数据源"，不能报成"条件不合法"。"""
    pid = assets["project"]["id"]
    assets["call"](
        "PUT",
        f"/projects/{pid}/profile",
        {
            "variant_code": "DEFAULT",
            "org_depth": 2,
            "capabilities": [],
            "cleanup": {"tables": ["asset_device"], "max_rows": 50},
        },
    )
    res = client.post(
        f"/api/v1/projects/{pid}/cleanup",
        json={"rules": [{"table": "asset_device", "where": "asset_code like 'PH2_%'"}]},
        headers=assets["headers"],
    )
    assert res.status_code == 400
    assert "数据源" in res.json["message"]


def test_dry_run_is_the_default():
    """不写 dry_run 时必须是只报数——默认值写反，一次误点就是删库。"""
    from platform_app.contracts import CleanupInput

    parsed = CleanupInput.model_validate(
        {"rules": [{"table": "asset_device", "where": "asset_code like 'PH2_%'"}]}
    )
    assert parsed.dry_run is True
    assert parsed.max_rows is None  # 上限交给项目声明，请求不传就用项目的
