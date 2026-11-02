"""Authoritative request schemas; exported to OpenAPI before implementation."""

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Login(Strict):
    username: str = Field(min_length=1, max_length=80)
    password: str = Field(min_length=1, max_length=256, repr=False, json_schema_extra={"writeOnly": True})


class ProjectInput(Strict):
    name: str = Field(min_length=1, max_length=120)
    description: str = Field(default="", max_length=2000)
    enabled: bool = True


class EnvironmentInput(Strict):
    base_url: str = Field(min_length=1, max_length=2048)
    allowed_origins: list[str] = Field(min_length=1, max_length=10)
    description: str = Field(default="", max_length=2000)


class PageInput(Strict):
    name: str = Field(min_length=1, max_length=120)
    purpose: str = Field(default="", max_length=2000)
    path: str = Field(default="/", max_length=2048)
    enabled: bool = True


class ElementInput(Strict):
    name: str = Field(min_length=1, max_length=120)
    purpose: str = Field(default="", max_length=2000)
    control_type: Literal["input", "textarea", "button", "link", "text", "native_select", "element_select"]
    locator_type: Literal["id", "css", "xpath", "text"]
    locator_value: str = Field(min_length=1, max_length=2000)
    allowed_actions: list[Literal["CLICK", "INPUT", "WAIT", "SELECT", "ASSERT"]] = Field(min_length=1)
    input_constraints: dict[str, Any] = Field(default_factory=dict)
    sensitive: bool = False
    required: bool = False
    enabled: bool = True


class StateInput(Strict):
    code: str = Field(min_length=1, max_length=80, pattern=r"^[A-Za-z][A-Za-z0-9_]*$")
    name: str = Field(min_length=1, max_length=120)
    purpose: str = Field(default="", max_length=2000)
    rule: dict[str, Any]
    enabled: bool = True


class CaseInput(Strict):
    project_id: int = Field(gt=0)
    name: str = Field(min_length=1, max_length=120)
    description: str = Field(default="", max_length=2000)
    enabled: bool = True


class StepInput(Strict):
    step_no: int = Field(gt=0, le=500)
    keyword_code: Literal["OPEN", "CLICK", "INPUT", "WAIT", "SELECT", "ASSERT"]
    element_id: int | None = Field(default=None, gt=0)
    params: dict[str, Any]
    precondition_state_id: int | None = Field(default=None, gt=0)
    expected_state_id: int | None = Field(default=None, gt=0)
    timeout_ms: int | None = Field(default=None, ge=100, le=120000)
    enabled: bool = True


class StepsInput(Strict):
    steps: list[StepInput] = Field(max_length=500)


class KeywordInput(Strict):
    description: str = Field(max_length=2000)
    enabled: bool


class ExecutionInput(Strict):
    browser: Literal["chromium"] = "chromium"
    headless: bool = True
    step_timeout_ms: int = Field(default=10000, ge=100, le=120000)
    browser_start_timeout_ms: int = Field(default=30000, ge=1000, le=120000)
    task_timeout_ms: int = Field(default=1800000, ge=1000, le=3600000)
    screenshot_timeout_ms: int = Field(default=5000, ge=100, le=10000)
    screenshot_policy: Literal["failure", "all"] = "failure"


class TaskInput(Strict):
    project_id: int = Field(gt=0)
    case_ids: list[int] = Field(min_length=1, max_length=100)


class LocatorCheckInput(Strict):
    preparation_case_id: int | None = Field(default=None, gt=0)
    timeout_ms: int = Field(default=120000, ge=1000, le=120000)


class UserCreate(Strict):
    username: str = Field(min_length=1, max_length=80, pattern=r"^[A-Za-z0-9_.-]+$")
    password: str = Field(min_length=12, max_length=256, repr=False, json_schema_extra={"writeOnly": True})
    role: Literal["admin", "tester"] = "tester"
    enabled: bool = True


class UserEdit(Strict):
    username: str = Field(min_length=1, max_length=80, pattern=r"^[A-Za-z0-9_.-]+$")
    role: Literal["admin", "tester"]
    enabled: bool


class PasswordReset(Strict):
    password: str = Field(min_length=12, max_length=256, repr=False, json_schema_extra={"writeOnly": True})


class CancelInput(Strict):
    reason: str = Field(min_length=1, max_length=500)


class CopyInput(Strict):
    name: str = Field(min_length=1, max_length=120)


class TemplateInput(CaseInput):
    steps: list[StepInput] = Field(min_length=1, max_length=500)


class ApplyTemplate(Strict):
    case_id: int = Field(gt=0)
    insert_after: int | None = Field(default=None, ge=0, le=500)


class SecretInput(Strict):
    name: str = Field(min_length=1, max_length=100, pattern=r"^[A-Za-z][A-Za-z0-9_.-]*$")
    value: str = Field(min_length=1, max_length=4096, repr=False, json_schema_extra={"writeOnly": True})
    enabled: bool = True


def obj(properties=None, required=None):
    return {
        "type": "object",
        "properties": properties or {},
        "required": required or [],
        "additionalProperties": False,
    }


STR = {"type": "string"}
NONEMPTY = {"type": "string", "minLength": 1, "maxLength": 4096}
SECRET = obj({"secret_ref": {"type": "string", "pattern": "^[A-Za-z][A-Za-z0-9_.-]*$"}}, ["secret_ref"])
KEYWORD_SCHEMAS = {
    "OPEN": obj({"path": {"type": "string", "maxLength": 2048}}),
    "CLICK": obj(),
    "INPUT": obj({"value": {"oneOf": [STR, SECRET]}}, ["value"]),
    "SELECT": obj({"by": {"enum": ["label", "value"]}, "option": NONEMPTY}, ["by", "option"]),
    "WAIT": {
        "oneOf": [
            obj(
                {
                    "kind": {"const": "fixed"},
                    "duration_ms": {"type": "integer", "minimum": 0, "maximum": 10000},
                },
                ["kind", "duration_ms"],
            ),
            obj({"kind": {"enum": ["visible", "hidden"]}}, ["kind"]),
            obj({"kind": {"const": "url_contains"}, "expected": NONEMPTY}, ["kind", "expected"]),
            obj(
                {"kind": {"const": "load_state"}, "state": {"enum": ["domcontentloaded", "load"]}},
                ["kind", "state"],
            ),
        ]
    },
    "ASSERT": {
        "oneOf": [
            obj({"kind": {"enum": ["visible", "hidden"]}}, ["kind"]),
            obj(
                {
                    "kind": {"enum": ["text_equals", "text_contains", "value_equals", "url_contains"]},
                    "expected": STR,
                },
                ["kind", "expected"],
            ),
        ]
    },
}

RULE_SCHEMA = obj(
    {
        "match": {"enum": ["all", "any"]},
        "conditions": {
            "type": "array",
            "minItems": 1,
            "maxItems": 30,
            "items": {
                "oneOf": [
                    obj(
                        {"type": {"enum": ["url_contains", "url_equals", "url_regex"]}, "value": NONEMPTY},
                        ["type", "value"],
                    ),
                    obj(
                        {
                            "type": {"enum": ["element_visible", "element_hidden"]},
                            "element_id": {"type": "integer", "minimum": 1},
                        },
                        ["type", "element_id"],
                    ),
                    obj(
                        {
                            "type": {"enum": ["text_present", "text_absent"]},
                            "element_id": {"type": "integer", "minimum": 1},
                            "expected_text": STR,
                        },
                        ["type", "element_id", "expected_text"],
                    ),
                ]
            },
        },
    },
    ["match", "conditions"],
)

DESCRIPTIONS = {
    "OPEN": "打开项目允许来源内路径；导航成功不等于登录成功。",
    "CLICK": "等待唯一可见可操作元素并点击；不自动选择多匹配项。",
    "INPUT": "清空后输入；敏感元素必须使用项目凭据 secret_ref。",
    "WAIT": "在本步骤总预算内固定或条件等待；固定等待不超过 10 秒。",
    "SELECT": "原生下拉 label/value；Element Plus 仅 label，限定当前控件面板。",
    "ASSERT": "重试检查可见、隐藏、文本、值或 URL；保存实际与期望。",
}
