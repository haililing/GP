# -*- coding: utf-8 -*-
"""ASSERT 新增断言种类的契约与解析测试。

对应 CHANGELOG「PL-02 断言加固」：只断言元素存在，会漏掉"金额算错、统计为 0、显示 NaN"
这类数据错误；数值/条数断言是补这块的能力。
"""
import pytest
from jsonschema import validate

from platform_app.contracts import KEYWORD_SCHEMAS
from platform_app.worker.engine import to_number

ASSERT = KEYWORD_SCHEMAS["ASSERT"]


def accepted(params):
    validate(instance=params, schema=ASSERT)


def rejected(params):
    with pytest.raises(Exception):
        validate(instance=params, schema=ASSERT)


@pytest.mark.parametrize(
    "params",
    [
        {"kind": "number_equals", "expected": 290},
        {"kind": "number_equals", "expected": 1234.56, "tolerance": 0.01},
        {"kind": "number_between", "min": 0, "max": 1000000},
        {"kind": "count_equals", "expected": 0},
        {"kind": "count_between", "min": 1, "max": 500},
        {"kind": "text_matches", "pattern": r"^\d+(\.\d{1,2})?$"},
    ],
)
def test_new_kinds_are_accepted(params):
    accepted(params)


@pytest.mark.parametrize(
    "params",
    [
        {"kind": "number_equals"},                                  # 缺 expected
        {"kind": "number_equals", "expected": "290"},               # 字符串不是数值
        {"kind": "count_equals", "expected": -1},                   # 条数不能为负
        {"kind": "count_between", "min": 5},                        # 缺 max
        {"kind": "text_matches"},                                   # 缺 pattern
        {"kind": "text_matches", "pattern": ""},                    # 空正则
    ],
)
def test_malformed_kinds_are_rejected(params):
    rejected(params)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("290", 290.0),
        ("1,234.56", 1234.56),
        ("¥80", 80.0),
        ("共 66 条", 66.0),
        ("-3", -3.0),
        ("金额：290.00 元", 290.0),
        ("暂无数据", None),
        ("", None),
        (None, None),
    ],
)
def test_to_number(text, expected):
    assert to_number(text) == expected
