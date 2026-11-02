"""Generate the authoritative MVP-2 HTTP contract from explicit schemas."""

import json
from pathlib import Path

import yaml
from openapi_spec_validator import validate

from platform_app import contracts as c

ROOT = Path(__file__).resolve().parents[1]


def build():
    schemas = {}
    for cls in [
        c.Login,
        c.ProjectInput,
        c.EnvironmentInput,
        c.PageInput,
        c.ElementInput,
        c.StateInput,
        c.CaseInput,
        c.StepInput,
        c.StepsInput,
        c.KeywordInput,
        c.ExecutionInput,
        c.TaskInput,
        c.LocatorCheckInput,
        c.SecretInput,
        c.UserCreate,
        c.UserEdit,
        c.PasswordReset,
        c.CancelInput,
        c.CopyInput,
        c.TemplateInput,
        c.ApplyTemplate,
    ]:
        schema = cls.model_json_schema(ref_template="#/components/schemas/{model}")
        schemas.update(schema.pop("$defs", {}))
        schemas[cls.__name__] = schema
    schemas["StateInput"]["properties"]["rule"] = c.RULE_SCHEMA
    schemas["StepInput"]["description"] = (
        "params 按 keyword_code 遵循 docs/api/keyword-schemas.json；引用均限同项目，启用时才能提交。"
    )
    schemas["Envelope"] = c.obj(
        {"code": c.STR, "message": c.STR, "data": {}, "request_id": c.STR},
        ["code", "message", "data", "request_id"],
    )
    schemas["Error"] = {
        **schemas["Envelope"],
        "example": {
            "code": "VALIDATION_ERROR",
            "message": "请求参数不合法",
            "data": {"fields": {}},
            "request_id": "example",
        },
    }
    # Output resource shapes are explicit and never contain password hashes or ciphertext.
    output_fields = {
        "User": {"id": "integer", "username": "string", "role": "string", "enabled": "boolean"},
        "Project": {
            "id": "integer",
            "owner_id": "integer",
            "name": "string",
            "description": "string",
            "enabled": "boolean",
        },
        "Environment": {
            "id": "integer",
            "project_id": "integer",
            "base_url": "string",
            "allowed_origins": "array",
            "description": "string",
        },
        "Page": {
            "id": "integer",
            "project_id": "integer",
            "name": "string",
            "purpose": "string",
            "path": "string",
            "enabled": "boolean",
        },
        "Element": {
            "id": "integer",
            "page_id": "integer",
            "project_id": "integer",
            "name": "string",
            "purpose": "string",
            "control_type": "string",
            "locator_type": "string",
            "locator_value": "string",
            "allowed_actions": "array",
            "input_constraints": "object",
            "sensitive": "boolean",
            "required": "boolean",
            "enabled": "boolean",
        },
        "State": {
            "id": "integer",
            "page_id": "integer",
            "project_id": "integer",
            "code": "string",
            "name": "string",
            "purpose": "string",
            "rule": "object",
            "enabled": "boolean",
        },
        "Case": {
            "id": "integer",
            "project_id": "integer",
            "name": "string",
            "description": "string",
            "enabled": "boolean",
        },
        "Task": {
            "id": "integer",
            "project_id": "integer",
            "created_by": "integer",
            "kind": "string",
            "status": "string",
            "case_ids": "array",
            "run_id": "string",
            "snapshot": "object",
            "worker_id": "string",
            "last_heartbeat": "string",
            "submitted_at": "string",
            "started_at": "string",
            "finished_at": "string",
            "interrupted_at": "string",
            "interrupted_reason": "string",
            "cancel_requested_at": "string",
            "cancel_reason": "string",
            "error_code": "string",
            "message": "string",
        },
        "Secret": {
            "id": "integer",
            "project_id": "integer",
            "name": "string",
            "enabled": "boolean",
            "configured": "boolean",
            "key_version": "string",
        },
        "Keyword": {
            "code": "string",
            "description": "string",
            "enabled": "boolean",
            "version": "integer",
            "schema": "object",
        },
        "StepResult": {
            "id": "integer",
            "task_id": "integer",
            "case_result_id": "integer",
            "step_no": "integer",
            "status": "string",
            "keyword_code": "string",
            "started_at": "string",
            "finished_at": "string",
            "duration_ms": "integer",
            "error_code": "string",
            "message": "string",
            "current_url": "string",
            "evidence": "object",
            "screenshot_status": "string",
            "screenshot_reason": "string",
            "artifact_id": "integer",
        },
        "CaseResult": {
            "id": "integer",
            "task_id": "integer",
            "task_case_id": "integer",
            "case_name": "string",
            "status": "string",
            "started_at": "string",
            "finished_at": "string",
            "duration_ms": "integer",
            "error_code": "string",
            "message": "string",
            "steps": "array",
        },
        "RunLog": {
            "id": "integer",
            "task_id": "integer",
            "case_result_id": "integer",
            "step_result_id": "integer",
            "request_id": "string",
            "level": "string",
            "event": "string",
            "message": "string",
            "details": "object",
            "created_at": "string",
            "source": "string",
            "actor_id": "integer",
        },
        "StepTemplate": {
            "id": "integer",
            "project_id": "integer",
            "name": "string",
            "description": "string",
            "enabled": "boolean",
            "steps": "array",
        },
    }
    for name, fields in output_fields.items():
        schemas[name] = {
            "type": "object",
            "properties": {
                k: {"type": [t, "null"], **({"items": {}} if t == "array" else {})} for k, t in fields.items()
            },
            "required": list(fields),
        }
    schemas["Task"]["properties"]["status"] = {
        "enum": ["CREATED", "QUEUED", "RUNNING", "COMPLETED", "FAILED", "INTERRUPTED", "CANCELLED"]
    }
    schemas["ProbeResult"] = c.obj(
        {
            "executed": {"type": "boolean"},
            "success": {"type": "boolean"},
            "match_count": {"type": ["integer", "null"], "minimum": 0},
            "visible": {"type": ["boolean", "null"]},
            "error_code": {"type": ["string", "null"]},
            "message": c.STR,
            "screenshot_status": {"enum": ["CAPTURED", "FAILED", "UNAVAILABLE", "NOT_REQUIRED"]},
            "screenshot_reason": {"type": ["string", "null"]},
            "artifact_id": {"type": ["integer", "null"]},
            "current_url": {"type": ["string", "null"]},
            "started_at": {"type": ["string", "null"], "format": "date-time"},
            "finished_at": {"type": ["string", "null"], "format": "date-time"},
            "duration_ms": {"type": ["integer", "null"], "minimum": 0},
        }
    )
    schemas["ProbeResult"]["required"] = list(schemas["ProbeResult"]["properties"])
    schemas["Task"]["properties"]["probe_result"] = {
        "anyOf": [{"$ref": "#/components/schemas/ProbeResult"}, {"type": "null"}]
    }
    schemas["Task"]["required"].append("probe_result")
    schemas["Progress"] = c.obj(
        {
            "cases_completed": {"type": "integer", "minimum": 0},
            "cases_total": {"type": "integer", "minimum": 0},
            "steps_completed": {"type": "integer", "minimum": 0},
            "steps_total": {"type": "integer", "minimum": 0},
            "current_case": {"type": ["object", "null"]},
            "current_step": {"type": ["object", "null"]},
            "cancel_pending": {"type": "boolean"},
        }
    )
    schemas["Progress"]["required"] = list(schemas["Progress"]["properties"])
    schemas["Task"]["properties"]["progress"] = {"$ref": "#/components/schemas/Progress"}
    schemas["Task"]["required"].append("progress")
    schemas["ResultCounts"] = c.obj(
        {
            k: {"type": "integer", "minimum": 0}
            for k in ["total", "pass", "fail", "skipped", "interrupted", "pending", "running", "completed"]
        }
        | {k: {"type": ["number", "null"], "minimum": 0, "maximum": 1} for k in ["pass_rate", "fail_rate"]}
    )
    schemas["ResultCounts"]["required"] = list(schemas["ResultCounts"]["properties"])
    schemas["ResultSummary"] = c.obj(
        {
            "cases": {"$ref": "#/components/schemas/ResultCounts"},
            "steps": {"$ref": "#/components/schemas/ResultCounts"},
            "conclusion": {"enum": ["PENDING", "INCOMPLETE", "FAIL", "PASS", "NO_RESULT"]},
            "case_conclusion": {"enum": ["PENDING", "INCOMPLETE", "FAIL", "PASS", "NO_RESULT"]},
            "case_scope": {"enum": ["BUSINESS", "PREPARATION"]},
            "final": {"type": "boolean"},
            "observed_at": {"type": "string", "format": "date-time"},
            "queue_wait_ms": {"type": ["integer", "null"], "minimum": 0},
            "queue_wait_final": {"type": "boolean"},
            "task_duration_ms": {"type": ["integer", "null"], "minimum": 0},
            "task_elapsed_ms": {"type": ["integer", "null"], "minimum": 0},
            "total_elapsed_ms": {"type": ["integer", "null"], "minimum": 0},
            "step_duration_ms": {"type": "integer", "minimum": 0},
            "finished_time_basis": {"enum": ["DETECTION", "CONFIRMATION", "NOT_FINISHED"]},
        }
    )
    schemas["ResultSummary"]["required"] = list(schemas["ResultSummary"]["properties"])
    paths = {}

    def operation(
        path, method, title, body=None, output=None, status="200", paginated=False, auth=True, idem=False
    ):
        data = {"$ref": f"#/components/schemas/{output}"} if output else {"type": "object"}
        if paginated:
            data = c.obj(
                {
                    "items": {"type": "array", "items": data},
                    "total": {"type": "integer"},
                    "page": {"type": "integer"},
                    "page_size": {"type": "integer"},
                },
                ["items", "total", "page", "page_size"],
            )
        envelope = {"allOf": [{"$ref": "#/components/schemas/Envelope"}, {"properties": {"data": data}}]}
        op = {
            "summary": title,
            "operationId": method + path.replace("/", "_").replace("{", "").replace("}", ""),
            "security": [{"bearerAuth": []}] if auth else [],
            "responses": {
                status: {"description": "success", "content": {"application/json": {"schema": envelope}}}
            },
        }
        op["parameters"] = []
        for part in path.split("/"):
            if part.startswith("{"):
                op["parameters"].append(
                    {
                        "in": "path",
                        "name": part[1:-1],
                        "required": True,
                        "schema": {"type": "string"}
                        if part == "{code}"
                        else {"type": "integer", "minimum": 1},
                    }
                )
        if paginated:
            op["parameters"] += [
                {
                    "in": "query",
                    "name": n,
                    "schema": {
                        "type": "integer",
                        "default": d,
                        "minimum": 1,
                        **({"maximum": 100} if n == "page_size" else {}),
                    },
                }
                for n, d in [("page", 1), ("page_size", 20)]
            ]
        if path in ["/test-cases", "/tasks"] and method == "get":
            op["parameters"].append(
                {
                    "in": "query",
                    "name": "project_id",
                    "required": path == "/test-cases",
                    "schema": {"type": "integer", "minimum": 1},
                }
            )
        if idem:
            op["parameters"].append(
                {
                    "in": "header",
                    "name": "Idempotency-Key",
                    "required": True,
                    "schema": {"type": "string", "minLength": 1, "maxLength": 100},
                }
            )
        if body:
            op["requestBody"] = {
                "required": True,
                "content": {"application/json": {"schema": {"$ref": f"#/components/schemas/{body}"}}},
            }
        for error, meaning in [
            ("400", "格式、Schema、引用或参数错误"),
            ("401", "未认证或会话过期/撤销"),
            ("403", "角色/CSRF/来源不允许"),
            ("404", "资源不存在或越权隐藏"),
            ("409", "引用、状态或幂等冲突"),
            ("500", "脱敏平台异常"),
        ]:
            op["responses"][error] = {
                "description": meaning,
                "content": {"application/json": {"schema": {"$ref": "#/components/schemas/Error"}}},
            }
        paths.setdefault(path, {})[method] = op

    operation(
        "/auth/login",
        "post",
        "两类账号登录；设置 HttpOnly refresh Cookie 和可读 CSRF Cookie",
        "Login",
        auth=False,
    )
    for action in ["refresh", "logout"]:
        operation(
            "/auth/" + action,
            "post",
            "仅 refresh Cookie + X-CSRF-TOKEN，校验 Origin；refresh 轮换，logout 撤销整会话",
            auth=False,
        )
        paths["/auth/" + action]["post"]["parameters"] = [
            {"in": "header", "name": "X-CSRF-TOKEN", "required": True, "schema": c.NONEMPTY}
        ]
    operation("/auth/me", "get", "当前启用且会话有效用户", output="User")
    operation("/users", "get", "仅管理员；分页用户管理", output="User", paginated=True)
    operation(
        "/users", "post", "仅管理员新增平台用户；密码12至256字符且永不返回", "UserCreate", "User", "201"
    )
    operation(
        "/users/{id}",
        "patch",
        "仅管理员完整编辑；保护自己和最后管理员，身份/启停变化撤销会话",
        "UserEdit",
        "User",
    )
    operation(
        "/users/{id}/reset-password",
        "post",
        "仅管理员重置并撤销全部会话；不返回密码",
        "PasswordReset",
        "User",
    )
    operation(
        "/elements/{id}/validate",
        "post",
        "同项目权限及准备流程校验；事务冻结目标/页面/步骤/环境后排入同一 Worker；重试复用幂等键",
        "LocatorCheckInput",
        "Task",
        "202",
        idem=True,
    )
    operation("/health", "get", "分别报告 API、MySQL 和 Worker 心跳；200 不代表全部健康", auth=False)
    operation("/projects", "get", "分页列出本人项目；管理员可查看全部", output="Project", paginated=True)
    operation("/projects", "post", "创建归属于当前用户的项目", "ProjectInput", "Project", "201")
    for resource, model, output in [
        ("projects", "ProjectInput", "Project"),
        ("pages", "PageInput", "Page"),
        ("elements", "ElementInput", "Element"),
        ("states", "StateInput", "State"),
        ("test-cases", "CaseInput", "Case"),
    ]:
        for method in ["get", "patch", "delete"]:
            operation(
                f"/{resource}/{{id}}",
                method,
                "项目归属检查；PATCH 为完整编辑表单，DELETE 停用并保留历史；当前引用阻止删除",
                model if method == "patch" else None,
                output,
            )
    for path, model, output in [
        ("/projects/{id}/pages", "PageInput", "Page"),
        ("/pages/{id}/elements", "ElementInput", "Element"),
        ("/pages/{id}/states", "StateInput", "State"),
        ("/test-cases", "CaseInput", "Case"),
        ("/projects/{id}/secrets", "SecretInput", "Secret"),
    ]:
        operation(path, "get", "项目隔离分页查询", output=output, paginated=True)
        operation(path, "post", "显式 Schema 与引用校验后创建", model, output, "201")
    for method in ["get", "put"]:
        operation(
            "/projects/{id}/environment",
            method,
            "唯一默认环境；精确 origin 白名单，限本机",
            "EnvironmentInput" if method == "put" else None,
            "Environment",
        )
        operation(
            "/settings/execution",
            method,
            "仅管理员；有限超时，失败截图不可禁用",
            "ExecutionInput" if method == "put" else None,
        )
    operation("/keywords", "get", "内置六关键字及代码 Schema", output="Keyword", paginated=True)
    schemas["Keyword"]["properties"]["help"] = {
        "type": "object",
        "description": "参数分支、适用控件、成功条件、异常与示例；代码维护",
    }
    schemas["Keyword"]["required"].append("help")
    operation("/keywords/{code}", "patch", "仅管理员修改说明和启停", "KeywordInput", "Keyword")
    operation("/test-cases/{id}/steps", "get", "返回有序步骤", output=None)
    operation(
        "/test-cases/{id}/steps", "put", "整组原子替换；step_no 必须连续且唯一，所有引用同项目", "StepsInput"
    )
    operation("/steps/generate", "post", "校验结构化步骤并返回可编辑结果，不执行浏览器", "StepsInput")
    paths["/steps/generate"]["post"]["parameters"] = [
        {"in": "query", "name": "project_id", "required": True, "schema": {"type": "integer", "minimum": 1}}
    ]
    operation("/secrets/{id}", "delete", "撤销凭据，保留加密历史记录", output="Secret")
    operation(
        "/test-cases/{id}/copy",
        "post",
        "同项目独立复制全部步骤，不复制结果；原子校验",
        "CopyInput",
        "Case",
        "201",
    )
    operation(
        "/step-templates",
        "get",
        "必须project_id；项目内准备模板分页查询",
        output="StepTemplate",
        paginated=True,
    )
    operation(
        "/step-templates",
        "post",
        "同普通步骤Schema及引用校验的独立模板",
        "TemplateInput",
        "StepTemplate",
        "201",
    )
    for method in ["get", "patch", "delete"]:
        operation(
            "/step-templates/{id}",
            method,
            "项目隔离；PATCH完整表单；DELETE停用，已展开用例不改变",
            "TemplateInput" if method == "patch" else None,
            "StepTemplate",
        )
    operation(
        "/step-templates/{id}/apply",
        "post",
        "原子复制展开到同项目用例；省略insert_after为追加，0为开头；最多500步",
        "ApplyTemplate",
        "StepsResponse",
    )
    operation("/tasks", "get", "查看本人项目任务；查询触发过期心跳恢复", output="Task", paginated=True)
    operation(
        "/tasks",
        "post",
        "CREATED；幂等键与规范化体同事务持久化，异体409",
        "TaskInput",
        "Task",
        "201",
        idem=True,
    )
    operation("/tasks/{id}", "get", "任务详情及不可变快照；触发过期心跳恢复", output="Task")
    operation(
        "/tasks/{id}/cancel",
        "post",
        "仅管理员且原因非空；等待直接取消，运行保存请求；同请求幂等，终态409；不回滚业务动作",
        "CancelInput",
        "Task",
    )
    operation(
        "/system-logs",
        "get",
        "仅管理员；平台/API/Worker与关键管理审计，不存请求秘密",
        output="RunLog",
        paginated=True,
    )
    operation(
        "/tasks/{id}/submit",
        "post",
        "锁行原子校验、冻结、初始化结果并 QUEUED；重复提交返回原任务",
        output="Task",
        status="202",
    )
    operation("/tasks/{id}/results", "get", "冻结报告、真实统计、进度、用例/步骤/日志/证据追溯")
    operation("/tasks/{id}/logs", "get", "按创建时间分页查询真实执行日志", output="RunLog", paginated=True)
    operation("/artifacts/{id}", "get", "鉴权、项目归属、根目录检查后读取截图")
    paths["/artifacts/{id}"]["get"]["responses"]["200"] = {
        "description": "授权图片二进制；无 JSON 包装",
        "content": {"image/png": {"schema": {"type": "string", "format": "binary"}}},
    }
    paths["/auth/login"]["post"]["responses"]["200"]["content"]["application/json"]["schema"] = {
        "allOf": [
            {"$ref": "#/components/schemas/Envelope"},
            {
                "properties": {
                    "data": c.obj(
                        {"access_token": c.STR, "user": {"$ref": "#/components/schemas/User"}},
                        ["access_token", "user"],
                    )
                }
            },
        ]
    }
    paths["/auth/refresh"]["post"]["responses"]["200"] = paths["/auth/login"]["post"]["responses"]["200"]

    def data_schema(path, method, schema, code="200"):
        paths[path][method]["responses"][code]["content"]["application/json"]["schema"] = {
            "allOf": [{"$ref": "#/components/schemas/Envelope"}, {"properties": {"data": schema}}]
        }

    schemas["AuthTokens"] = c.obj(
        {"access_token": c.STR, "user": {"$ref": "#/components/schemas/User"}}, ["access_token", "user"]
    )
    schemas["Health"] = c.obj(
        {k: {"type": "boolean"} for k in ["api", "database", "worker"]}, ["api", "database", "worker"]
    )
    schemas["StepDefinition"] = {
        **schemas["StepInput"],
        "properties": {
            **schemas["StepInput"]["properties"],
            "id": {"type": "integer"},
            "case_id": {"type": "integer"},
            "created_at": {"type": "string", "format": "date-time"},
        },
        "description": "GET 包含 id、case_id、created_at；保存请求只发送 StepInput 字段。",
    }
    schemas["StepsResponse"] = c.obj(
        {"steps": {"type": "array", "items": {"$ref": "#/components/schemas/StepDefinition"}}}, ["steps"]
    )
    schemas["CaseResult"]["properties"]["steps"] = {
        "type": "array",
        "items": {"$ref": "#/components/schemas/StepResult"},
    }
    schemas["StepResult"]["properties"]["snapshot"] = {
        "type": "object",
        "description": "提交时冻结的步骤、定位和规则；不包含秘密明文。",
    }
    schemas["ResultsResponse"] = c.obj(
        {
            "task": {"$ref": "#/components/schemas/Task"},
            "summary": {"$ref": "#/components/schemas/ResultSummary"},
            "probe_result": {"anyOf": [{"$ref": "#/components/schemas/ProbeResult"}, {"type": "null"}]},
            "cases": {"type": "array", "items": {"$ref": "#/components/schemas/CaseResult"}},
        },
        ["task", "summary", "probe_result", "cases"],
    )
    schemas["CaseResult"]["properties"].update(
        {
            "case_no": {"type": "integer"},
            "case_run_id": c.STR,
            "snapshot": {"type": "object", "description": "提交时用例定义，历史报告不读取当前资产"},
        }
    )
    schemas["ResultSummary"]["description"] = (
        "用例分母为计划 TaskCase，步骤另计；率为0–1，零分母为null。final仅在任务终态且结果全部收尾为true。"
        "诊断的cases是准备流程；总conclusion取probe，不将准备成功误报为定位成功。"
        "排队、任务墙钟、步骤实际耗时分别返回；中断结束时间为检测/确认时间。"
    )
    data_schema("/health", "get", {"$ref": "#/components/schemas/Health"})
    data_schema(
        "/projects/{id}/environment",
        "get",
        {"anyOf": [{"$ref": "#/components/schemas/Environment"}, {"type": "null"}]},
    )
    for method in ["get", "put"]:
        data_schema("/settings/execution", method, {"$ref": "#/components/schemas/ExecutionInput"})
        data_schema("/test-cases/{id}/steps", method, {"$ref": "#/components/schemas/StepsResponse"})
    data_schema("/steps/generate", "post", {"$ref": "#/components/schemas/StepsInput"})
    data_schema("/tasks/{id}/results", "get", {"$ref": "#/components/schemas/ResultsResponse"})
    # Explicit examples include a branch request and useful failure, without credentials.
    schemas["StepsInput"]["examples"] = [
        {"steps": [{"step_no": 1, "keyword_code": "OPEN", "params": {"path": "/login"}, "enabled": True}]}
    ]
    schemas["EnvironmentInput"]["examples"] = [
        {
            "base_url": "http://127.0.0.1",
            "allowed_origins": ["http://127.0.0.1"],
            "description": "授权本机环境",
        }
    ]
    schemas["TaskInput"]["examples"] = [{"project_id": 1, "case_ids": [1]}]
    schemas["LocatorCheckInput"]["examples"] = [
        {"preparation_case_id": 1, "timeout_ms": 120000},
        {"preparation_case_id": None, "timeout_ms": 3000},
    ]
    schemas["ProbeResult"]["description"] = (
        "准备失败为PREPARATION_FAILED且executed=false；无准备发生页面跳转为PREPARATION_REQUIRED。"
        "目标观察结果：零匹配ELEMENT_NOT_FOUND，多匹配LOCATOR_NOT_UNIQUE且visible=null，"
        "唯一不可见ELEMENT_NOT_VISIBLE；唯一可见success=true，只观察不操作目标。"
    )
    for path, params in {
        "/tasks": {
            "task_id": {"type": "integer", "minimum": 1},
            "case_id": {"type": "integer", "minimum": 1},
            "status": schemas["Task"]["properties"]["status"],
            "result_status": {"enum": ["PENDING", "RUNNING", "PASS", "FAIL", "SKIPPED", "INTERRUPTED"]},
            "exceptional": {"type": "boolean"},
        },
        "/system-logs": {
            "source": {"enum": ["API", "PLATFORM", "WORKER", "AUDIT"]},
            "level": {"enum": ["INFO", "WARNING", "ERROR"]},
            "event": {"type": "string", "maxLength": 80},
            "task_id": {"type": "integer", "minimum": 1},
            "actor_id": {"type": "integer", "minimum": 1},
            "request_id": {"type": "string", "maxLength": 36},
        },
        "/users": {"username": {"type": "string", "maxLength": 80}},
        "/step-templates": {"project_id": {"type": "integer", "minimum": 1}},
    }.items():
        if path in ["/tasks", "/system-logs"]:
            params |= {
                key: {"type": "string", "format": "date-time"} for key in ["created_from", "created_to"]
            }
        paths[path]["get"]["parameters"] += [
            {
                "in": "query",
                "name": key,
                "schema": value,
                **({"required": True} if path == "/step-templates" else {}),
            }
            for key, value in params.items()
        ]
    paths["/tasks"]["get"]["description"] = (
        "所有过滤AND，创建时间边界含端点且必须含时区；起点不得晚于终点。"
        "result_status为用例结果，存在匹配即可；exceptional=true含任务故障、取消、失败/中断用例或定位诊断目标失败。"
        "先后端项目授权再过滤，管理员省略project_id可跨项目。列表/详情/报告均含progress。"
    )
    schemas["CancelInput"]["examples"] = [{"reason": "专用验证任务停止后续步骤"}]
    schemas["ApplyTemplate"]["examples"] = [{"case_id": 1, "insert_after": 0}]
    spec = {
        "openapi": "3.1.0",
        "info": {
            "title": "GP WebAutoTest",
            "version": "0.3.0",
            "description": "A–F / MVP-1+MVP-2+P1；P2/OUT未纳入。PATCH完整表单；UTC ISO8601；秘密永不返回。",
        },
        "servers": [{"url": "http://127.0.0.1:5100/api/v1"}],
        "paths": paths,
        "components": {
            "securitySchemes": {"bearerAuth": {"type": "http", "scheme": "bearer", "bearerFormat": "JWT"}},
            "schemas": schemas,
        },
    }
    validate(spec)
    dest = ROOT / "docs/api"
    dest.mkdir(parents=True, exist_ok=True)
    (dest / "openapi.yaml").write_text(
        yaml.safe_dump(spec, allow_unicode=True, sort_keys=False), encoding="utf-8"
    )
    (dest / "keyword-schemas.json").write_text(
        json.dumps(
            {
                "version": 1,
                "params": c.KEYWORD_SCHEMAS,
                "state_rule": c.RULE_SCHEMA,
                "variables": ["TASK_ID", "RUN_ID", "CASE_RUN_ID"],
                "literal_escape": "$${NAME}",
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    print(f"Validated OpenAPI: {len(paths)} paths; keyword and state schemas exported")


if __name__ == "__main__":
    build()
