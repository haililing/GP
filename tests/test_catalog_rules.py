import pytest

from platform_app.contracts import ExecutionInput, KeywordPolicy
from platform_app.errors import AppError
from platform_app.keyword_policy import choices, enforce
from platform_app.task_service import can_run_together, check_matrix


@pytest.mark.parametrize("target, in_use, limit, expected", [
    ("b", [], 1, True), ("b", ["b"], 2, False), ("c", ["b"], 1, False),
    ("c", ["b"], 2, True), (None, ["b"], 2, False), ("b", [None], 2, False),
    ("c", ["a", "b"], 2, False),
])
def test_queue_respects_slots_and_environment(target, in_use, limit, expected):
    assert can_run_together(target, in_use, limit) is expected


def test_browser_is_selected_from_platform_settings():
    for name in ("chromium", "firefox"):
        config = ExecutionInput(browser=name)
        assert check_matrix({}, config.browser)[0] == [name]


def test_keyword_policy_is_additive():
    field, options = choices("ASSERT")
    assert field == "kind" and "hidden" in options
    rule = KeywordPolicy(category="检查", excluded=["hidden"], max_literal_length=8,
                         max_timeout_ms=500).model_dump()
    step = dict(step_no=1, keyword_code="ASSERT", params={"kind":"visible"}, enabled=True)
    enforce(step, rule)
    for changed in ({"params":{"kind":"hidden"}}, {"timeout_ms":600},
                    {"params":{"kind":"text_contains","expected":"123456789"}}):
        with pytest.raises(AppError):
            enforce({**step, **changed}, rule)
    enforce({**step, "enabled": False, "timeout_ms":600}, rule)
