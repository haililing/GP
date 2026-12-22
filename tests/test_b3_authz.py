# -*- coding: utf-8 -*-
"""B3 接口清单：路径整形与差异表判定。

生成用例与跑任务需要真实项目（角色绑定、元素、环境），那部分由
`scripts/dev/probe_authz_matrix.py` 在 A 上端到端验证；这里只钉住最容易出错的纯逻辑。
"""

from __future__ import annotations

from platform_app.authz import _case_expectation, concrete_path, slug


def test_placeholder_becomes_an_absent_id():
    # 用不存在的 id：即使权限被绕过，业务层也只返回"单据不存在"，不改数据
    assert concrete_path("/asset/loan/{loanId}/approve") == "/asset/loan/999999/approve"
    assert concrete_path("/asset/devices/{deviceId}/documents/{documentId}") == (
        "/asset/devices/999999/documents/999999"
    )
    assert concrete_path("/asset/loan/list") == "/asset/loan/list"
    # 尾斜杠会让 Spring 走静态资源，回 500 "No static resource"，看起来像越权其实是路由没命中
    assert concrete_path("/asset/calibrations/") == "/asset/calibrations"


def test_slug_is_stable_and_readable():
    assert slug("POST", "/asset/loan/{loanId}/approve") == "post_asset_loan_loanId_approve"
    assert slug("GET", "/asset/loan/list") == "get_asset_loan_list"
    # 同一条路径反复生成必须得到同一个名字，否则每跑一次就多一批用例
    assert slug("POST", "/asset/loan/{loanId}/approve") == slug("POST", "/asset/loan/{loanId}/approve")


def test_expectation_is_read_from_description():
    class Row:
        description = (
            '{"role": "student", "endpoint": "POST /asset/loan/{loanId}/approve", "expect": 403}'
        )

    role, endpoint, expect = _case_expectation(Row())
    assert role == "student"
    assert endpoint == "POST /asset/loan/{loanId}/approve"
    assert expect == 403


def test_expectation_tolerates_old_cases():
    class Row:
        description = "老用例的普通说明文字"

    role, endpoint, expect = _case_expectation(Row())
    assert (role, endpoint, expect) == ("", "", None)
    assert _case_expectation(None) == ("", "", None)
