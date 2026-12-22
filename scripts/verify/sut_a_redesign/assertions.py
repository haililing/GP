"""A 系统改造：验收断言工具。

判据一律来自 business-spec.md，不读当前 ``sys_role_menu`` 反推「期望权限」。
「拒绝」必须同时满足：状态/错误码正确 **且** 数据库没有副作用。
"""

from __future__ import annotations

from typing import Any, Callable, Iterable, Sequence

FORBIDDEN_CODES = {
    "ASSET_FORBIDDEN",
    "ASSET_NOT_FOUND",
    "ASSET_STATE_CONFLICT",
    "ASSET_VERSION_CONFLICT",
    "ASSET_SELF_APPROVAL",
    "ASSET_REVIEWER_MISSING",
    "ASSET_BUDGET_EXCEEDED",
    "ASSET_OCCUPIED",
    "ASSET_SOURCE_DUPLICATE",
    "ASSET_WORKFLOW_UPGRADE_REQUIRED",
    "ASSET_INVALID_ARGUMENT",
}


def assert_biz_ok(status: int, body: Any) -> Any:
    assert status == 200, f"期望 HTTP 200，实际 {status}: {_brief(body)}"
    code = body.get("code") if isinstance(body, dict) else None
    assert code == 200, f"期望业务 code=200，实际 {code}: {_brief(body)}"
    return body.get("data")


def assert_denied(
    status: int,
    body: Any,
    *,
    http_status: Sequence[int] = (403, 404),
    error_codes: Iterable[str] | None = None,
) -> str:
    """断言「被拒绝」：HTTP 状态必须落在允许集合，且带稳定 errorCode。

    500 一律不接受——它既可能是越权未拦住（跑到一半抛错），也可能是代码缺陷，
    两者都不能当作「已拦截」的证据。
    """
    assert status in http_status, (
        f"期望被拒绝 HTTP∈{tuple(http_status)}，实际 {status}: {_brief(body)}"
    )
    code = body.get("code") if isinstance(body, dict) else None
    data = body.get("data") if isinstance(body, dict) else None
    ec = data.get("errorCode") if isinstance(data, dict) else None
    assert ec, f"缺少 data.errorCode，无法区分越权与服务端故障: {_brief(body)}"
    assert ec in FORBIDDEN_CODES or (error_codes and ec in set(error_codes)), f"未知错误码 {ec}"
    if error_codes:
        assert ec in set(error_codes), f"期望错误码 {sorted(error_codes)}，实际 {ec}"
    assert code == status, f"业务 code 应与 HTTP 状态一致，实际 code={code} status={status}"
    return ec


def snapshot(client, sql: str, params: Sequence[Any] | None = None) -> Any:
    return client.db_read(sql, params)


def assert_denied_without_change(
    client,
    action: Callable[[], tuple[int, Any]],
    probe_sql: str,
    probe_params: Sequence[Any] | None = None,
    **kwargs: Any,
) -> str:
    """执行一次应被拒绝的动作，并断言前后数据库快照完全一致。"""
    before = snapshot(client, probe_sql, probe_params)
    status, body = action()
    ec = assert_denied(status, body, **kwargs)
    after = snapshot(client, probe_sql, probe_params)
    assert before == after, f"被拒绝的动作仍改了库：before={before} after={after}"
    return ec


def assert_single_effect(client, sql: str, params: Sequence[Any] | None = None, expect: int = 1) -> int:
    n = client.db_scalar(sql, params)
    assert int(n or 0) == expect, f"期望 {expect} 条副作用，实际 {n}（{sql}）"
    return int(n or 0)


def _brief(body: Any) -> str:
    text = repr(body)
    return text if len(text) <= 400 else text[:400] + "…"
