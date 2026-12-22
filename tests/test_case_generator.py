"""用例生成器的纯算法测试。

这些测试只喂数据和规则：不建 Flask 应用、不连数据库、不写任何表。
生成器的价值就是"资源读完以后剩下的全是纯计算"，所以这里连 Catalog 都自己拼，
一旦有人把读库逻辑塞进规则层，这些测试会先失败。
"""

from dataclasses import replace

import pytest
from pydantic import ValidationError

from platform_app import case_generator as gen
from platform_app.case_generator import Catalog, ElementInfo, PageInfo, RoleInfo
from platform_app.contracts import KEYWORD_SCHEMAS, GeneratedCaseResult, StepInput
from platform_app.errors import AppError

PROJECT = 7
DEVICE = 10
LOAN = 11
PLAIN = 13

LOGIN_STRATEGY = {
    "page": "login",
    "username": "user",
    "password": "pass",
    "submit": "submit",
    "success": "welcome",
}


def catalog():
    pages = {
        DEVICE: PageInfo(DEVICE, "设备台账", "device", "/asset/device", True),
        LOAN: PageInfo(LOAN, "借用管理", "loan", "/asset/loan", True),
        PLAIN: PageInfo(PLAIN, "其它页面", None, "/asset/plain", True),
    }
    elements = {
        100: ElementInfo(
            100, DEVICE, "资产编号", "input",
            ("INPUT", "CLICK", "WAIT", "ASSERT"),
            {"min_length": 2, "max_length": 8}, False, True,
        ),
        101: ElementInfo(101, DEVICE, "搜索", "button", ("CLICK", "WAIT", "ASSERT"), {}, False, True),
        102: ElementInfo(102, DEVICE, "结果行", "text", ("ASSERT", "WAIT", "CLICK"), {}, False, True),
        103: ElementInfo(103, DEVICE, "类别", "native_select", ("SELECT", "WAIT", "ASSERT"), {}, False, True),
        104: ElementInfo(104, DEVICE, "登录密码", "input", ("INPUT",), {}, True, True),
        105: ElementInfo(105, DEVICE, "删除", "button", ("CLICK",), {}, False, True),
        106: ElementInfo(106, LOAN, "借用人", "input", ("INPUT", "WAIT", "ASSERT"), {}, False, True),
        107: ElementInfo(107, DEVICE, "停用按钮", "button", ("CLICK",), {}, False, False),
        108: ElementInfo(108, DEVICE, "类别下拉", "element_select", ("SELECT", "WAIT", "ASSERT"), {}, False, True),
        110: ElementInfo(110, PLAIN, "其它按钮", "button", ("CLICK",), {}, False, True),
        109: ElementInfo(109, DEVICE, "新增", "button", ("CLICK",), {}, False, True),
        111: ElementInfo(111, DEVICE, "保存", "button", ("CLICK",), {}, False, True),
        112: ElementInfo(112, DEVICE, "确认删除", "button", ("CLICK",), {}, False, True),
    }
    return Catalog(
        project_id=PROJECT,
        pages=pages,
        elements=elements,
        roles={"asset": RoleInfo("asset", "login.asset")},
        secrets=frozenset({"login.asset.username", "login.asset.password"}),
        keywords={code: True for code in KEYWORD_SCHEMAS},
        terms={"asset_code": "A-0001"},
        login_strategy=dict(LOGIN_STRATEGY),
    )


def request_data(**overrides):
    data = {
        "project_id": PROJECT,
        "scenario": "CUSTOM",
        "name": "生成的用例",
        "description": "",
        "auto_login": False,
        "auto_navigate": False,
        "auto_wait": True,
    }
    data.update(overrides)
    return data


def run(cat=None, **overrides):
    return gen.generate(request_data(**overrides), cat or catalog())


def codes(result):
    return [step["keyword_code"] for step in result["steps"]]


def origins(result):
    return [item["origin"] for item in result["step_meta"]]


def user_codes(result):
    return [
        step["keyword_code"]
        for step, meta in zip(result["steps"], result["step_meta"])
        if meta["origin"] == "USER"
    ]


def message(exc):
    return exc.value.message


# ------------------------------------------------------------------ 七种场景


def test_login_scenario_emits_one_login_step():
    result = run(
        scenario="LOGIN",
        role_key="asset",
        page_id=DEVICE,
        assertions=[{"kind": "visible", "target_element_id": 102}],
    )
    assert codes(result) == ["LOGIN", "ASSERT"]
    assert result["steps"][0]["params"] == {"role": "asset"}
    assert origins(result)[0] == "AUTO_LOGIN"
    assert result["mutates"] is False


def test_login_scenario_rejects_operations():
    with pytest.raises(AppError) as exc:
        run(scenario="LOGIN", role_key="asset", operations=[{"keyword_code": "CLICK", "element_id": 101}])
    assert "CUSTOM" in message(exc)


def test_query_scenario_builds_login_navigation_and_assertion():
    result = run(
        scenario="QUERY",
        role_key="asset",
        page_id=DEVICE,
        trigger_element_id=101,
        result_element_id=102,
        auto_login=True,
        auto_navigate=True,
        operations=[
            {"keyword_code": "INPUT", "element_id": 100, "params": {"value": "A-0001"}},
            {"keyword_code": "SELECT", "element_id": 103, "params": {"option": "计算机"}},
            {"keyword_code": "CLICK", "element_id": 101},
        ],
        assertions=[{"kind": "text_contains", "value": "A-0001", "target_element_id": 102}],
    )
    assert codes(result) == ["LOGIN", "OPEN_PAGE", "WAIT", "INPUT", "SELECT", "CLICK", "ASSERT"]
    assert result["steps"][2]["params"] == {"kind": "visible"}
    assert result["steps"][-1]["params"] == {"kind": "text_contains", "expected": "A-0001"}
    assert result["steps"][-1]["element_id"] == 102
    assert result["summary"] == {
        "total": 7,
        "auto_steps": 3,
        "user_steps": 4,
        "by_keyword": {"LOGIN": 1, "OPEN_PAGE": 1, "WAIT": 1, "INPUT": 1, "SELECT": 1, "CLICK": 1, "ASSERT": 1},
    }


def test_query_scenario_requires_a_result_assertion():
    with pytest.raises(AppError) as exc:
        run(
            scenario="QUERY",
            page_id=DEVICE,
            trigger_element_id=101,
            operations=[{"keyword_code": "CLICK", "element_id": 101}],
        )
    assert "查询结果" in message(exc)


def test_query_rejects_assertion_on_condition_element_only():
    """断言落在查询条件上，不能证明查询生效。"""
    with pytest.raises(AppError) as exc:
        run(
            scenario="QUERY",
            page_id=DEVICE,
            trigger_element_id=101,
            operations=[{"keyword_code": "INPUT", "element_id": 100, "params": {"value": "A-0001"}}],
            assertions=[{"kind": "visible", "target_element_id": 100}],
        )
    assert "查询结果" in message(exc)


def test_query_checks_registered_columns_and_role():
    from dataclasses import replace

    cat = catalog()
    cat.pages[DEVICE] = replace(cat.pages[DEVICE], menu_labels={"asset": "我的设备"})
    cat.elements[102] = replace(cat.elements[102], business={"columns": ["编号", "状态"]})
    check = dict(kind="cell_equals", key_field="编号", key_value="A", column="状态",
                 value="已完成", target_element_id=102)
    args = dict(scenario="QUERY", auto_login=True, role_key="asset", auto_navigate=True,
                page_id=DEVICE, query_trigger="auto", assertions=[check])
    result = run(cat, **args)
    assert codes(result) == ["LOGIN", "OPEN_PAGE", "WAIT", "ASSERT"]
    assert result["steps"][-1]["params"]["expected"] == "已完成"
    check["column"] = "另一张表的字段"
    with pytest.raises(AppError, match="未登记字段"):
        run(cat, **args)
    check["column"] = "状态"
    cat.pages[DEVICE] = replace(cat.pages[DEVICE], menu_labels={"teacher": "我的设备"})
    with pytest.raises(AppError):
        run(cat, **args)


def test_query_without_condition_still_generates_and_asserts():
    result = run(
        scenario="QUERY",
        page_id=DEVICE,
        auto_navigate=True,
        trigger_element_id=101,
        operations=[{"keyword_code": "CLICK", "element_id": 101}],
        assertions=[{"kind": "visible", "target_element_id": 102}],
    )
    assert codes(result) == ["OPEN_PAGE", "WAIT", "CLICK", "ASSERT"]


def test_create_defaults_to_mutates_and_allows_form_page_directly():
    result = run(
        scenario="CREATE",
        page_id=DEVICE,
        auto_navigate=True,
        submit_element_id=101,
        operations=[
            {"keyword_code": "INPUT", "element_id": 100, "params": {"value": "A-0002"}},
            {"keyword_code": "CLICK", "element_id": 101},
        ],
        assertions=[{"kind": "text_contains", "value": "A-0002", "target_element_id": 102}],
    )
    assert result["mutates"] is True
    assert codes(result).count("OPEN_PAGE") == 1
    # 用户已经点了提交按钮，规则不再补第二条 CLICK
    assert codes(result).count("CLICK") == 1


def test_update_defaults_to_mutates_and_accepts_new_value():
    result = run(
        scenario="UPDATE",
        page_id=DEVICE,
        target_element_id=102,
        submit_element_id=111,
        operations=[{"keyword_code": "INPUT", "element_id": 100, "params": {"value": "A-0003"}}],
        assertions=[{"kind": "visible", "target_element_id": 102}],
    )
    assert result["mutates"] is True
    input_steps = [s for s in result["steps"] if s["keyword_code"] == "INPUT"]
    assert [s["params"] for s in input_steps] == [{"value": "A-0003"}]


def test_delete_confirms_existence_then_absence():
    result = run(
        scenario="DELETE",
        page_id=DEVICE,
        auto_navigate=True,
        target_element_id=102,
        delete_element_id=105,
        operations=[{"keyword_code": "CLICK", "element_id": 105}],
    )
    assert codes(result) == ["OPEN_PAGE", "ASSERT", "CLICK", "ASSERT"]
    assert result["steps"][1]["params"] == {"kind": "visible"}
    assert result["steps"][1]["element_id"] == 102
    assert result["steps"][-1]["params"] == {"kind": "hidden"}
    assert result["steps"][-1]["element_id"] == 102
    assert "DELETE_ASSERT_ADDED" in [w["code"] for w in result["warnings"]]
    assert result["mutates"] is True


def test_delete_requires_target_element():
    with pytest.raises(AppError) as exc:
        run(scenario="DELETE", page_id=DEVICE, operations=[{"keyword_code": "CLICK", "element_id": 105}])
    assert "target_element_id" in message(exc)


def test_delete_does_not_duplicate_configured_hidden_assertion():
    result = run(
        scenario="DELETE",
        page_id=DEVICE,
        auto_navigate=True,
        target_element_id=102,
        delete_element_id=105,
        operations=[{"keyword_code": "CLICK", "element_id": 105}],
        assertions=[{"kind": "hidden", "target_element_id": 102}],
    )
    assert codes(result).count("ASSERT") == 2
    assert "DELETE_ASSERT_ADDED" not in [w["code"] for w in result["warnings"]]


def test_form_validation_requires_error_assertion():
    with pytest.raises(AppError) as exc:
        run(
            scenario="FORM",
            mode="validation",
            page_id=DEVICE,
            operations=[{"keyword_code": "CLICK", "element_id": 101}],
        )
    assert "错误提示断言" in message(exc)


def test_form_validation_keeps_mutates_true():
    result = run(
        scenario="FORM",
        mode="validation",
        page_id=DEVICE,
        submit_element_id=101,
        operations=[{"keyword_code": "CLICK", "element_id": 101}],
        assertions=[{"kind": "text_contains", "value": "必填", "target_element_id": 102}],
    )
    assert result["mutates"] is True
    assert codes(result)[-1] == "ASSERT"


def test_form_submit_mutates_true():
    result = run(
        scenario="FORM",
        page_id=DEVICE,
        submit_element_id=101,
        operations=[
            {"keyword_code": "INPUT", "element_id": 100, "params": {"value": "A-0004"}},
            {"keyword_code": "CLICK", "element_id": 101},
        ],
        assertions=[{"kind": "visible", "target_element_id": 102}],
    )
    assert result["mutates"] is True


def test_custom_preserves_user_operation_order():
    result = run(
        page_id=DEVICE,
        auto_navigate=True,
        operations=[
            {"keyword_code": "INPUT", "element_id": 100, "params": {"value": "A-0001"}},
            {"keyword_code": "CLICK", "element_id": 101},
            {"keyword_code": "INPUT", "element_id": 100, "params": {"value": "A-0002"}},
        ],
    )
    assert user_codes(result) == ["INPUT", "CLICK", "INPUT"]


# ------------------------------------------------------------------ 去重与等待


def test_login_emitted_only_once_across_pages():
    result = run(
        role_key="asset",
        page_id=DEVICE,
        auto_login=True,
        auto_navigate=True,
        operations=[
            {"keyword_code": "CLICK", "element_id": 101},
            {"keyword_code": "INPUT", "element_id": 106, "params": {"value": "张三"}, "navigate": True},
        ],
    )
    assert codes(result).count("LOGIN") == 1
    assert codes(result).count("OPEN_PAGE") == 2


def test_navigation_not_repeated_on_same_page():
    result = run(
        page_id=DEVICE,
        auto_navigate=True,
        operations=[
            {"keyword_code": "CLICK", "element_id": 101},
            {"keyword_code": "CLICK", "element_id": 102},
        ],
    )
    assert codes(result).count("OPEN_PAGE") == 1


def test_only_one_automatic_wait_for_many_operations():
    result = run(
        page_id=DEVICE,
        auto_navigate=True,
        operations=[
            {"keyword_code": "CLICK", "element_id": 101},
            {"keyword_code": "CLICK", "element_id": 102},
            {"keyword_code": "CLICK", "element_id": 101},
        ],
    )
    assert codes(result).count("WAIT") == 1
    assert origins(result).count("AUTO_WAIT") == 1


def test_hidden_assertion_gets_no_visible_wait():
    result = run(assertions=[{"kind": "hidden", "target_element_id": 102}])
    assert codes(result) == ["ASSERT"]
    assert result["steps"][0]["params"] == {"kind": "hidden"}


def test_auto_wait_off_generates_no_wait():
    result = run(
        page_id=DEVICE,
        auto_navigate=True,
        auto_wait=False,
        operations=[{"keyword_code": "CLICK", "element_id": 101}],
    )
    assert "WAIT" not in codes(result)


# ------------------------------------------------------------------ 页面与作用域


def test_cross_page_element_requires_explicit_navigate():
    with pytest.raises(AppError) as exc:
        run(
            page_id=DEVICE,
            auto_navigate=True,
            operations=[{"keyword_code": "INPUT", "element_id": 106, "params": {"value": "张三"}}],
        )
    assert "navigate=true" in message(exc)


def test_explicit_navigate_switches_page():
    result = run(
        page_id=DEVICE,
        auto_navigate=True,
        operations=[
            {"keyword_code": "INPUT", "element_id": 106, "params": {"value": "张三"}, "navigate": True}
        ],
    )
    assert codes(result) == ["OPEN_PAGE", "OPEN_PAGE", "WAIT", "INPUT"]
    assert result["steps"][-2]["params"] == {"kind": "visible"}


def test_page_without_key_falls_back_to_open_with_warning():
    result = run(page_id=PLAIN, auto_navigate=True, operations=[{"keyword_code": "CLICK", "element_id": 110}])
    assert codes(result)[0] == "OPEN"
    assert result["steps"][0]["params"] == {"path": "/asset/plain"}
    assert [w["code"] for w in result["warnings"]] == ["PAGE_KEY_MISSING"]


def test_scope_dialog_closed_with_main_scope():
    result = run(
        page_id=DEVICE,
        auto_navigate=True,
        operations=[
            {
                "keyword_code": "CLICK",
                "element_id": 101,
                "scope": "dialog",
                "scope_title": "确认删除",
                "scope_index": 0,
            }
        ],
    )
    scopes = [step["params"] for step in result["steps"] if step["keyword_code"] == "SCOPE"]
    assert scopes[0] == {"mode": "dialog", "title_contains": "确认删除", "index": 0}
    assert scopes[-1] == {"mode": "main"}


# ------------------------------------------------------------------ 元素与参数规则


def test_keyword_must_be_enabled():
    cat = replace(catalog(), keywords={**catalog().keywords, "CLICK": False})
    with pytest.raises(AppError) as exc:
        gen.generate(request_data(operations=[{"keyword_code": "CLICK", "element_id": 101}]), cat)
    assert "不存在或已停用" in message(exc)


def test_element_action_must_be_allowed():
    with pytest.raises(AppError) as exc:
        run(operations=[{"keyword_code": "HOVER", "element_id": 102}])
    assert "不允许 HOVER" in message(exc)


def test_element_must_belong_to_project():
    with pytest.raises(AppError) as exc:
        run(operations=[{"keyword_code": "CLICK", "element_id": 999}])
    assert "不属于当前项目" in message(exc)


def test_disabled_element_rejected():
    with pytest.raises(AppError) as exc:
        run(operations=[{"keyword_code": "CLICK", "element_id": 107}])
    assert "已停用" in message(exc)


def test_sensitive_element_rejects_plaintext():
    with pytest.raises(AppError) as exc:
        run(operations=[{"keyword_code": "INPUT", "element_id": 104, "params": {"value": "secret"}}])
    assert "敏感元素" in message(exc)


def test_secret_ref_must_target_sensitive_element():
    with pytest.raises(AppError) as exc:
        run(
            operations=[
                {
                    "keyword_code": "INPUT",
                    "element_id": 100,
                    "params": {"value": {"secret_ref": "login.asset.username"}},
                }
            ]
        )
    assert "敏感元素" in message(exc)


def test_unknown_secret_rejected():
    with pytest.raises(AppError) as exc:
        run(
            operations=[
                {"keyword_code": "INPUT", "element_id": 104, "params": {"value": {"secret_ref": "login.none"}}}
            ]
        )
    assert "凭据未配置" in message(exc)


def test_secret_ref_accepted_on_sensitive_element():
    result = run(
        operations=[
            {
                "keyword_code": "INPUT",
                "element_id": 104,
                "params": {"value": {"secret_ref": "login.asset.password"}},
            }
        ]
    )
    assert result["steps"][-1]["params"] == {"value": {"secret_ref": "login.asset.password"}}


def test_input_value_must_satisfy_constraints():
    with pytest.raises(AppError) as exc:
        run(operations=[{"keyword_code": "INPUT", "element_id": 100, "params": {"value": "A"}}])
    assert "长度不符合" in message(exc)


def test_input_requires_value():
    with pytest.raises(AppError) as exc:
        run(operations=[{"keyword_code": "INPUT", "element_id": 100}])
    assert "测试数据" in message(exc)


def test_select_requires_option():
    with pytest.raises(AppError) as exc:
        run(operations=[{"keyword_code": "SELECT", "element_id": 103}])
    assert "option" in message(exc)


def test_element_select_rejects_value_mode():
    with pytest.raises(AppError) as exc:
        run(operations=[{"keyword_code": "SELECT", "element_id": 108, "params": {"by": "value", "option": "1"}}])
    assert "label" in message(exc)


def test_fixed_sleep_rejected():
    with pytest.raises(AppError) as exc:
        run(operations=[{"keyword_code": "WAIT", "element_id": 101, "params": {"kind": "fixed", "duration_ms": 1000}}])
    assert "固定 sleep" in message(exc)


def test_assert_operation_row_uses_expectation():
    result = run(
        operations=[
            {"keyword_code": "CLICK", "element_id": 101},
            {
                "keyword_code": "ASSERT",
                "element_id": 102,
                "expectation": {"kind": "count_equals", "value": 3},
            },
        ],
        auto_wait=False,
    )
    assert result["steps"][-1]["params"] == {"kind": "count_equals", "expected": 3}


def test_assert_operation_row_requires_expectation():
    with pytest.raises(AppError) as exc:
        run(operations=[{"keyword_code": "ASSERT", "element_id": 102}])
    assert "期望结果" in message(exc)


def test_expectation_target_overrides_operation_element():
    result = run(
        operations=[
            {
                "keyword_code": "ASSERT",
                "expectation": {"kind": "visible", "target_element_id": 102},
            }
        ],
        auto_wait=False,
    )
    assert result["steps"][0]["element_id"] == 102


def test_conflicting_assert_targets_rejected():
    with pytest.raises(AppError) as exc:
        run(
            operations=[
                {
                    "keyword_code": "ASSERT",
                    "element_id": 101,
                    "expectation": {"kind": "visible", "target_element_id": 102},
                }
            ]
        )
    assert "不一致" in message(exc)


def test_error_message_points_at_operation_row():
    with pytest.raises(AppError) as exc:
        run(
            operations=[
                {"keyword_code": "CLICK", "element_id": 101},
                {"keyword_code": "HOVER", "element_id": 102},
            ]
        )
    assert message(exc).startswith("第 2 行操作")


# ------------------------------------------------------------------ 收尾不变量


def test_steps_are_strict_step_input():
    result = run(
        scenario="QUERY",
        role_key="asset",
        page_id=DEVICE,
        auto_login=True,
        auto_navigate=True,
        trigger_element_id=101,
        operations=[{"keyword_code": "CLICK", "element_id": 101}],
        assertions=[{"kind": "visible", "target_element_id": 102}],
    )
    fields = set(StepInput.model_fields)
    for step in result["steps"]:
        StepInput.model_validate(step)
        assert set(step) == fields


def test_step_meta_is_separate_from_steps():
    result = run(
        page_id=DEVICE,
        auto_navigate=True,
        operations=[{"keyword_code": "CLICK", "element_id": 101}],
    )
    assert "origin" not in result["steps"][0]
    assert "note" not in result["steps"][0]
    assert len(result["step_meta"]) == len(result["steps"])
    assert set(origins(result)) <= {
        "USER", "AUTO_LOGIN", "AUTO_NAV", "AUTO_WAIT", "AUTO_ASSERT", "SCENARIO",
    }


def test_step_numbers_are_contiguous():
    result = run(
        role_key="asset",
        page_id=DEVICE,
        auto_login=True,
        auto_navigate=True,
        operations=[{"keyword_code": "CLICK", "element_id": 101}],
        assertions=[{"kind": "visible", "target_element_id": 102}],
    )
    assert [step["step_no"] for step in result["steps"]] == list(range(1, len(result["steps"]) + 1))
    assert [item["step_no"] for item in result["step_meta"]] == list(range(1, len(result["steps"]) + 1))


def test_section_and_session_applied_to_every_step():
    result = run(
        page_id=DEVICE,
        auto_navigate=True,
        section="查询设备",
        session="asset",
        operations=[{"keyword_code": "CLICK", "element_id": 101}],
    )
    assert {step["section"] for step in result["steps"]} == {"查询设备"}
    assert {step["session"] for step in result["steps"]} == {"asset"}


def test_summary_counts_match_steps():
    result = run(
        role_key="asset",
        page_id=DEVICE,
        auto_login=True,
        auto_navigate=True,
        operations=[{"keyword_code": "CLICK", "element_id": 101}],
        assertions=[{"kind": "visible", "target_element_id": 102}],
    )
    summary = result["summary"]
    assert summary["total"] == len(result["steps"])
    assert summary["auto_steps"] + summary["user_steps"] == summary["total"]
    assert sum(summary["by_keyword"].values()) == summary["total"]


def test_result_matches_generated_case_contract():
    result = run(operations=[{"keyword_code": "CLICK", "element_id": 101}])
    assert set(result) == set(GeneratedCaseResult.model_fields)


def test_step_limit_enforced(monkeypatch):
    monkeypatch.setattr(gen, "MAX_STEPS", 2)
    with pytest.raises(AppError) as exc:
        run(operations=[{"keyword_code": "CLICK", "element_id": 101}, {"keyword_code": "CLICK", "element_id": 102}])
    assert "超过" in message(exc)


def test_operations_are_only_browser_keywords():
    # REQUEST 这类绕过前端的步骤在契约层就进不来，不需要等到规则层再拦。
    with pytest.raises(ValidationError):
        run(operations=[{"keyword_code": "REQUEST", "element_id": 101}])


def test_missing_login_strategy_rejected():
    cat = replace(catalog(), login_strategy=None)
    with pytest.raises(AppError) as exc:
        gen.generate(
            request_data(
                role_key="asset",
                auto_login=True,
                operations=[{"keyword_code": "CLICK", "element_id": 101}],
            ),
            cat,
        )
    assert "Profile" in message(exc)


def test_unbound_role_rejected():
    cat = replace(catalog(), roles={})
    with pytest.raises(AppError) as exc:
        gen.generate(
            request_data(
                role_key="asset",
                auto_login=True,
                operations=[{"keyword_code": "CLICK", "element_id": 101}],
            ),
            cat,
        )
    assert "未绑定凭据" in message(exc)


def test_missing_role_secret_rejected():
    cat = replace(catalog(), secrets=frozenset())
    with pytest.raises(AppError) as exc:
        gen.generate(
            request_data(
                role_key="asset",
                auto_login=True,
                operations=[{"keyword_code": "CLICK", "element_id": 101}],
            ),
            cat,
        )
    assert "凭据未配置" in message(exc)


def test_login_strategy_missing_field_reported():
    cat = replace(catalog(), login_strategy={"page": "login", "username": "user"})
    with pytest.raises(AppError) as exc:
        gen.generate(
            request_data(
                role_key="asset",
                auto_login=True,
                operations=[{"keyword_code": "CLICK", "element_id": 101}],
            ),
            cat,
        )
    assert "password" in message(exc)


def test_user_assertion_marked_user_and_scenario_assertion_marked_scenario():
    result = gen.generate(
        request_data(
            scenario="DELETE",
            page_id=10,
            target_element_id=102,
            delete_element_id=105,
            operations=[{"keyword_code": "CLICK", "element_id": 105}],
            assertions=[{"kind": "text_contains", "value": "已删除", "target_element_id": 102}],
        ),
        catalog(),
    )
    pairs = [
        (meta["origin"], step["keyword_code"])
        for step, meta in zip(result["steps"], result["step_meta"])
    ]
    # 测试人员填的期望结果算用户配置，规则补的「目标消失」算场景补充
    assert ("USER", "ASSERT") in pairs
    assert ("SCENARIO", "ASSERT") in pairs
    assert result["summary"]["user_steps"] == 2

# ------------------------------------------------- 02A-1 场景专属生成规则


def test_create_generates_entry_and_submit_steps():
    result = run(
        scenario="CREATE",
        page_id=DEVICE,
        entry_element_id=109,
        submit_element_id=111,
        operations=[{"keyword_code": "INPUT", "element_id": 100, "params": {"value": "A-0002"}}],
        assertions=[{"kind": "text_contains", "value": "A-0002", "target_element_id": 102}],
    )
    assert codes(result) == ["CLICK", "WAIT", "INPUT", "CLICK", "ASSERT"]
    assert origins(result) == ["SCENARIO", "AUTO_WAIT", "USER", "SCENARIO", "USER"]
    notes = [m["note"] for m in result["step_meta"]]
    assert "新增入口：点击进入新增表单" in notes
    assert "提交：点击提交按钮" in notes


def test_create_requires_submit_action():
    with pytest.raises(AppError) as exc:
        run(
            scenario="CREATE",
            page_id=DEVICE,
            operations=[{"keyword_code": "INPUT", "element_id": 100, "params": {"value": "A-0002"}}],
            assertions=[{"kind": "visible", "target_element_id": 102}],
        )
    assert "提交" in message(exc)


def test_create_requires_result_assertion():
    with pytest.raises(AppError) as exc:
        run(
            scenario="CREATE",
            page_id=DEVICE,
            submit_element_id=111,
            operations=[{"keyword_code": "INPUT", "element_id": 100, "params": {"value": "A-0002"}}],
        )
    assert "验证结果" in message(exc)


def test_create_rejects_assertion_before_submit():
    """提交前的断言不能算新增成功。"""
    with pytest.raises(AppError):
        run(
            scenario="CREATE",
            page_id=DEVICE,
            submit_element_id=111,
            operations=[
                {"keyword_code": "INPUT", "element_id": 100, "params": {"value": "A-0002"}},
                {"keyword_code": "ASSERT", "element_id": 102, "expectation": {"kind": "visible"}},
            ],
        )


def test_update_generates_edit_entry_and_save():
    result = run(
        scenario="UPDATE",
        page_id=DEVICE,
        target_element_id=102,
        entry_element_id=109,
        submit_element_id=111,
        operations=[{"keyword_code": "INPUT", "element_id": 100, "params": {"value": "A-0009"}}],
        assertions=[{"kind": "text_contains", "value": "A-0009", "target_element_id": 102}],
    )
    assert codes(result) == ["CLICK", "WAIT", "INPUT", "CLICK", "ASSERT"]
    assert origins(result) == ["SCENARIO", "AUTO_WAIT", "USER", "SCENARIO", "USER"]
    assert "编辑入口：点击进入编辑表单" in [m["note"] for m in result["step_meta"]]


def test_update_without_save_is_rejected():
    with pytest.raises(AppError) as exc:
        run(
            scenario="UPDATE",
            page_id=DEVICE,
            target_element_id=102,
            operations=[{"keyword_code": "INPUT", "element_id": 100, "params": {"value": "A-0009"}}],
            assertions=[{"kind": "visible", "target_element_id": 102}],
        )
    assert "提交" in message(exc)


def test_update_without_actual_change_is_rejected():
    with pytest.raises(AppError) as exc:
        run(
            scenario="UPDATE",
            page_id=DEVICE,
            target_element_id=102,
            submit_element_id=111,
            operations=[{"keyword_code": "CLICK", "element_id": 101}],
            assertions=[{"kind": "visible", "target_element_id": 102}],
        )
    assert "填写" in message(exc)


def test_update_requires_target_or_entry():
    with pytest.raises(AppError) as exc:
        run(
            scenario="UPDATE",
            page_id=DEVICE,
            submit_element_id=111,
            operations=[{"keyword_code": "INPUT", "element_id": 100, "params": {"value": "A-0009"}}],
            assertions=[{"kind": "visible", "target_element_id": 102}],
        )
    assert "target_element_id" in message(exc)


def test_query_generates_trigger_click():
    result = run(
        scenario="QUERY",
        page_id=DEVICE,
        trigger_element_id=101,
        result_element_id=102,
        operations=[{"keyword_code": "INPUT", "element_id": 100, "params": {"value": "A-0001"}}],
        assertions=[{"kind": "visible", "target_element_id": 102}],
    )
    assert codes(result) == ["WAIT", "INPUT", "CLICK", "ASSERT"]
    assert origins(result)[-2:] == ["SCENARIO", "USER"]
    assert result["step_meta"][2]["note"] == "查询触发：点击查询按钮"


def test_query_without_trigger_configuration_is_rejected():
    with pytest.raises(AppError) as exc:
        run(
            scenario="QUERY",
            page_id=DEVICE,
            result_element_id=102,
            operations=[{"keyword_code": "INPUT", "element_id": 100, "params": {"value": "A-0001"}}],
            assertions=[{"kind": "visible", "target_element_id": 102}],
        )
    assert "trigger_element_id" in message(exc)


def test_query_auto_trigger_needs_no_click():
    result = run(
        scenario="QUERY",
        page_id=DEVICE,
        query_trigger="auto",
        result_element_id=102,
        operations=[{"keyword_code": "INPUT", "element_id": 100, "params": {"value": "A-0001"}}],
        assertions=[{"kind": "visible", "target_element_id": 102}],
    )
    assert "CLICK" not in codes(result)
    assert "QUERY_AUTO_TRIGGER" in [w["code"] for w in result["warnings"]]


def test_query_auto_trigger_conflicts_with_trigger_row():
    with pytest.raises(AppError) as exc:
        run(
            scenario="QUERY",
            page_id=DEVICE,
            query_trigger="auto",
            result_element_id=102,
            operations=[{"keyword_code": "CLICK", "element_id": 101, "purpose": "trigger"}],
            assertions=[{"kind": "visible", "target_element_id": 102}],
        )
    assert "自动查询" in message(exc)


def test_delete_separates_entry_from_confirm():
    result = run(
        scenario="DELETE",
        page_id=DEVICE,
        target_element_id=102,
        delete_element_id=105,
        confirm_element_id=112,
        confirm_scope="main",
        operations=[{"keyword_code": "CLICK", "element_id": 105}],
    )
    assert codes(result) == ["ASSERT", "CLICK", "CLICK", "ASSERT"]
    assert origins(result) == ["SCENARIO", "USER", "SCENARIO", "SCENARIO"]
    assert [m["note"] for m in result["step_meta"]][2] == "确认删除：点击确认按钮"
    # 删除入口只点一次：用户点的那次就是入口，规则不再补
    assert codes(result).count("CLICK") == 2


def test_delete_confirm_in_dialog_restores_main_scope():
    result = run(
        scenario="DELETE",
        page_id=DEVICE,
        target_element_id=102,
        delete_element_id=105,
        confirm_element_id=112,
        operations=[{"keyword_code": "CLICK", "element_id": 105}],
    )
    assert codes(result) == ["ASSERT", "CLICK", "SCOPE", "CLICK", "SCOPE", "ASSERT"]
    assert result["steps"][2]["params"] == {"mode": "dialog"}
    assert result["steps"][4]["params"] == {"mode": "main"}


def test_delete_requires_explicit_entry():
    with pytest.raises(AppError) as exc:
        run(
            scenario="DELETE",
            page_id=DEVICE,
            target_element_id=102,
            operations=[{"keyword_code": "CLICK", "element_id": 101}],
        )
    assert "delete_element_id" in message(exc)


def test_delete_hidden_assertion_before_delete_does_not_count():
    result = run(
        scenario="DELETE",
        page_id=DEVICE,
        target_element_id=102,
        delete_element_id=105,
        operations=[
            {"keyword_code": "ASSERT", "element_id": 102, "expectation": {"kind": "hidden"}},
            {"keyword_code": "CLICK", "element_id": 105},
        ],
    )
    kinds = [(step["keyword_code"], step["params"].get("kind")) for step in result["steps"]]
    assert kinds[-1] == ("ASSERT", "hidden")
    assert kinds.count(("ASSERT", "hidden")) == 2
    assert "DELETE_ASSERT_ADDED" in [w["code"] for w in result["warnings"]]


def test_delete_from_buttons_only():
    result = run(scenario="DELETE", page_id=DEVICE, target_element_id=102, delete_element_id=105)
    assert codes(result) == ["ASSERT", "CLICK", "ASSERT"]


def test_hidden_before_confirmation_is_not_final():
    result = run(scenario="DELETE", page_id=DEVICE, target_element_id=102, delete_element_id=105,
                 confirm_element_id=112, operations=[
                     {"keyword_code": "CLICK", "element_id": 105},
                     {"keyword_code": "ASSERT", "element_id": 102, "expectation": {"kind": "hidden"}},
                 ])
    assert result["steps"][-1]["params"] == {"kind": "hidden"}


def test_query_uses_result_target():
    result = run(scenario="QUERY", page_id=DEVICE, trigger_element_id=101, result_element_id=102,
                 assertions=[{"kind": "visible"}])
    assert result["steps"][-1]["element_id"] == 102


def test_delete_trigger_by_purpose_row():
    result = run(
        scenario="DELETE",
        page_id=DEVICE,
        target_element_id=102,
        operations=[
            {"keyword_code": "CLICK", "element_id": 105, "purpose": "delete"},
            {"keyword_code": "CLICK", "element_id": 112, "purpose": "confirm", "scope": "dialog"},
        ],
    )
    clicks = [step["element_id"] for step in result["steps"] if step["keyword_code"] == "CLICK"]
    assert clicks == [105, 112]
    assert result["steps"][-1]["params"] == {"kind": "hidden"}


def test_form_validation_allows_all_fields_empty():
    result = run(
        scenario="FORM",
        mode="validation",
        page_id=DEVICE,
        submit_element_id=111,
        assertions=[{"kind": "text_contains", "value": "必填", "target_element_id": 102}],
    )
    assert codes(result) == ["CLICK", "ASSERT"]
    assert origins(result) == ["SCENARIO", "USER"]


def test_form_requires_submit_action():
    with pytest.raises(AppError) as exc:
        run(
            scenario="FORM",
            page_id=DEVICE,
            operations=[{"keyword_code": "INPUT", "element_id": 100, "params": {"value": "A-0004"}}],
            assertions=[{"kind": "visible", "target_element_id": 102}],
        )
    assert "提交" in message(exc)


def test_user_configured_wait_is_not_duplicated():
    result = run(
        page_id=DEVICE,
        operations=[
            {"keyword_code": "WAIT", "element_id": 100, "params": {"kind": "visible"}},
            {"keyword_code": "INPUT", "element_id": 100, "params": {"value": "A-0001"}},
        ],
    )
    assert codes(result) == ["WAIT", "INPUT"]
    assert origins(result)[0] == "USER"


def test_natural_page_jump_needs_no_navigation():
    result = run(
        page_id=DEVICE,
        operations=[
            {"keyword_code": "CLICK", "element_id": 101},
            {
                "keyword_code": "INPUT",
                "element_id": 106,
                "params": {"value": "张三"},
                "expects_navigation": True,
            },
        ],
    )
    assert "OPEN_PAGE" not in codes(result)
    assert "PAGE_JUMP_ACCEPTED" in [w["code"] for w in result["warnings"]]


def test_purpose_only_allowed_on_click_rows():
    with pytest.raises(AppError) as exc:
        run(
            page_id=DEVICE,
            operations=[
                {
                    "keyword_code": "INPUT",
                    "element_id": 100,
                    "params": {"value": "A-0001"},
                    "purpose": "submit",
                }
            ],
        )
    assert "CLICK" in message(exc)
