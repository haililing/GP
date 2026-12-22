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
        c.MemberInput,
        c.EnvironmentInput,
        c.LoginPaths,
        c.LoginAccount,
        c.BusinessControl,
        c.PageInput,
        c.ElementInput,
        c.StateInput,
        c.CaseInput,
        c.BulkElementInput,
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
        c.ProfileInput,
        c.TermInput,
        c.RoleBindingInput,
        c.DatasetInput,
        c.DatasetRowInput,
        c.DatasetRowsInput,
        c.SuiteInput,
        c.SuiteCasesInput,
        c.CaseDependenciesInput,
        # B4 之后新增的输入类型：漏了它们，契约里就没有对应端点，而端点确实在跑——
        # "契约不含"比"没有契约"更糟，因为前者看起来是全的。
        c.CleanupInput,
        c.AuthzEndpointsInput,
        c.AuthzGenerateInput,
        # 元素采集（扫描 / 点选拾取 / 导入）与状态枚举探测：新端点必须同时进契约，
        # 否则"契约不含"比"没有契约"更糟——前者看起来是全的。
        c.ElementScanInput,
        c.ElementImportInput,
        c.ElementPickStartInput,
        c.ElementPickCommandInput,
        c.StateProbeInput,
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
            "page_key": "string",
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
            "element_key": "string",
            "locator_type": "string",
            "locator_value": "string",
            "locators": "array",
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
            "archived_at": "string",
            "project_id": "integer",
            "name": "string",
            "description": "string",
            "requires": "array",
            "enabled": "boolean",
            # 列表上直接看出结构：几个板块、多少步（板块是这一轮新加的分组）
            "step_count": "integer",
            "sections": "array",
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
            "matrix": "object",
            "quality_status": "string",
            "quality_summary": "object",
            # 收尾时自动清理的结果；失败不改任务结论，所以它必须单列而不是塞进 message
            "cleanup": "object",
        },
        "Secret": {
            "id": "integer",
            "project_id": "integer",
            "name": "string",
            "enabled": "boolean",
            "configured": "boolean",
            "key_version": "string",
        },
        "Profile": {
            "id": "integer",
            "project_id": "integer",
            "variant_code": "string",
            "org_depth": "integer",
            "login_strategy": "object",
            "locator_strategy": "array",
            "capabilities": "array",
            "variables": "object",
            "quality_gate": "object",
            "inspector_cfg": "object",
        },
        "Term": {
            "id": "integer",
            "project_id": "integer",
            "term_key": "string",
            "term_value": "string",
            "remark": "string",
        },
        "RoleBinding": {
            "id": "integer",
            "project_id": "integer",
            "role_key": "string",
            "secret_name": "string",
        },
        "Dataset": {
            "id": "integer",
            "project_id": "integer",
            "code": "string",
            "name": "string",
            "columns": "array",
            "enabled": "boolean",
        },
        "DatasetRow": {
            "id": "integer",
            "dataset_id": "integer",
            "row_no": "integer",
            "values_json": "object",
            "enabled": "boolean",
        },
        "Suite": {
            "id": "integer",
            "project_id": "integer",
            "code": "string",
            "name": "string",
            "description": "string",
            "enabled": "boolean",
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
            "locator_level": "integer",
            "resolved_locator": "string",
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
            "browser": "string",
            "viewport": "string",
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
        "Finding": {
            "id": "integer",
            "created_at": "string",
            "project_id": "integer",
            "task_id": "integer",
            "case_id": "integer",
            "case_result_id": "integer",
            "step_result_id": "integer",
            "dimension": "string",
            "rule_id": "string",
            "severity": "string",
            "target_key": "string",
            "fingerprint": "string",
            "status": "string",
            "title": "string",
            "detail": "object",
            "occurrences": "integer",
            "first_seen_at": "string",
            "last_seen_at": "string",
            "defect_id": "integer",
        },
        "VisualBaseline": {
            "id": "integer",
            "created_at": "string",
            "project_id": "integer",
            "baseline_key": "string",
            "shot_name": "string",
            "page_key": "string",
            "viewport": "string",
            "browser": "string",
            "artifact_id": "integer",
            "checksum": "string",
            "width": "integer",
            "height": "integer",
            "version": "integer",
            "enabled": "boolean",
            "approved_by": "integer",
            "approved_at": "string",
            "note": "string",
        },
        "VisualDiff": {
            "id": "integer",
            "created_at": "string",
            "project_id": "integer",
            "task_id": "integer",
            "case_result_id": "integer",
            "step_result_id": "integer",
            "baseline_id": "integer",
            "actual_artifact_id": "integer",
            "diff_artifact_id": "integer",
            "pixel_total": "integer",
            "pixel_diff": "integer",
            "diff_ratio": "number",
            "max_region_px": "integer",
            "regions": "array",
            "threshold": "number",
            "passed": "boolean",
            "reason": "string",
        },
        "Defect": {
            "id": "integer",
            "created_at": "string",
            "project_id": "integer",
            "code": "string",
            "title": "string",
            "description": "string",
            "dimension": "string",
            "severity": "string",
            "status": "string",
            "fingerprint": "string",
            "source_finding_id": "integer",
            "case_id": "integer",
            "assignee_id": "integer",
            "created_by": "integer",
            "confirmed_at": "string",
            "fixed_at": "string",
            "verified_at": "string",
            "closed_at": "string",
            "verified_task_id": "integer",
        },
        "Schedule": {
            "id": "integer",
            "created_at": "string",
            "project_id": "integer",
            "name": "string",
            "case_ids": "array",
            "viewports": "array",
            "repeat": "integer",
            "interval_seconds": "integer",
            "enabled": "boolean",
            "next_run_at": "string",
            "last_task_id": "integer",
            "last_fired_at": "string",
            "last_status": "string",
            "skipped_count": "integer",
            "running": "object",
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
    schemas["DefectDetail"] = {
        "type": "object",
        "properties": {
            **schemas["Defect"]["properties"],
            "source_finding": {
                "anyOf": [{"$ref": "#/components/schemas/Finding"}, {"type": "null"}],
                "description": "来源发现；发现被清理后为 null",
            },
            "allowed": {
                "type": "array",
                "items": {"type": "string"},
                "description": "当前状态允许跳转到的状态",
            },
        },
        "required": [*schemas["Defect"]["required"], "source_finding", "allowed"],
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
                        if part in {"{code}", "{session_id}", "{kind}"}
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
    operation(
        "/environments",
        "get",
        "仅管理员；环境池现状：状态、未释放租约、stuck 判定（BROKEN 且无租约即无人会再碰它）",
    )
    operation(
        "/environments/{code}/repair",
        "post",
        "仅管理员；把 BROKEN 或恢复残骸拉回 FREE，同步执行；有未释放租约返回 409",
    )
    operation("/projects", "get", "分页列出本人项目；管理员可查看全部", output="Project", paginated=True)
    operation("/projects", "post", "创建归属于当前用户的项目", "ProjectInput", "Project", "201")
    operation(
        "/projects/{id}/members",
        "get",
        "仅 owner/admin；成员列表：owner 单列，items 只含 editor/viewer",
    )
    operation(
        "/projects/{id}/members",
        "post",
        "仅 owner/admin；按 user_id upsert，role 只允许 editor/viewer；owner 不进成员表",
        "MemberInput",
        "Member",
        "201",
    )
    operation(
        "/projects/{id}/members/{user_id}",
        "delete",
        "仅 owner/admin；移除成员，下一个请求立即失效（无需重登）",
    )
    operation(
        "/test-cases/{id}/versions",
        "get",
        "用例历史版本（编辑前的冻结快照，最多 20 版）；只读",
    )
    operation(
        "/test-cases/{id}/versions/{version_id}/restore",
        "post",
        "回滚到某版；回滚前先把当前状态存一版，撤销本身也能撤销",
    )
    operation(
        "/projects/{id}/cases/bulk-replace-element",
        "post",
        "把步骤上的元素引用批量换掉；每条被改动的用例各存一版，可逐条回滚",
        "BulkElementInput",
    )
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
    operation("/projects/{id}/asset-catalog", "post", "所有者向空项目导入设备资产系统页面配置", status="201")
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
    operation("/keywords", "get", "内置八关键字及代码 Schema", output="Keyword", paginated=True)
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
    for method in ["get", "put"]:
        operation(
            "/projects/{id}/profile",
            method,
            "唯一变体配置：登录策略、定位策略、能力清单、组织深度、项目变量",
            "ProfileInput" if method == "put" else None,
            "Profile",
        )
    # B4：按谓词清理。默认 dry_run —— 删数据是平台唯一不可逆的动作。
    operation(
        "/projects/{id}/cleanup",
        "post",
        "按谓词清理自动化数据；默认 dry_run 只报数不删，条件必须锚定可判定标识",
        "CleanupInput",
    )
    # B3：接口清单与批量越权。清单跟着项目走，判定在报告里而不写死在用例里。
    operation("/projects/{id}/authz/endpoints", "get", "接口清单（导入一次，跟着项目走）")
    operation(
        "/projects/{id}/authz/endpoints",
        "post",
        "整体替换接口清单；消失的接口停用而不是删除（用例可能还引用着）",
        "AuthzEndpointsInput",
    )
    operation(
        "/projects/{id}/authz/generate",
        "post",
        "按角色生成逐接口越权用例，一个接口一条，失败互相隔离",
        "AuthzGenerateInput",
    )
    operation(
        "/projects/{id}/authz/report",
        "get",
        "把一次任务摊成差异表：OK / BYPASS / REACHED / EXPIRED / UNKNOWN",
    )
    # 元素采集：批量扫描（无窗口）与点选拾取（真窗口）共用同一套采集脚本，
    # 差别只在"什么时候停下来取结果"。role 不是可选项——不同角色看到的 DOM 不同。
    operation(
        "/projects/{id}/snapshots",
        "get",
        "可用快照清单；用例表单的「场景快照」从这里选，写错名字不会在保存时报错",
    )
    operation(
        "/projects/{id}/preflight",
        "get",
        "提交前预检：一次列出所有会让人跑到一半才炸的前提，每条带「去哪儿改」",
    )
    operation(
        "/projects/{id}/elements/scan",
        "post",
        "带登录态按角色扫描一个页面；返回候选（不落库），每条主定位已在真实页面上验证唯一",
        "ElementScanInput",
    )
    operation(
        "/projects/{id}/elements/import",
        "post",
        "把勾选的候选落库；同页同名视为更新（扫描本身可重复），非法候选逐条跳过",
        "ElementImportInput",
    )
    operation(
        "/projects/{id}/elements/pick/start",
        "post",
        "开窗口模式的拾取会话（真的弹出一个 Chromium）：滚动、翻页、进弹窗后再采集",
        "ElementPickStartInput",
    )
    operation(
        "/projects/{id}/elements/pick/{session_id}",
        "get",
        "轮询拾取会话：状态、窗口地址、用户在窗口里点了哪个元素",
    )
    operation(
        "/projects/{id}/elements/pick/{session_id}/collect",
        "get",
        "把会话里已验证唯一的候选收成一份可直接导入的清单",
    )
    operation(
        "/projects/{id}/elements/pick/{session_id}/command",
        "post",
        "给窗口发命令：capture_all 一次收走当前窗口（含已打开的弹窗），或重挂采集脚本",
        "ElementPickCommandInput",
    )
    operation(
        "/projects/{id}/elements/pick/{session_id}/stop",
        "post",
        "结束拾取会话并关闭那个窗口",
    )
    operation(
        "/projects/{id}/state-probe",
        "post",
        "状态枚举探测：一次只读 GROUP BY，出死状态（定义过库里没有）与幽灵状态（库里有没定义）",
        "StateProbeInput",
    )
    operation("/projects/{id}/terms", "get", "术语字典分页", output="Term", paginated=True)
    operation("/projects/{id}/terms", "post", "按 term_key 幂等登记或更新", "TermInput", "Term", "201")
    operation("/terms/{id}", "patch", "只允许改值与备注；键不可改名", "TermInput", "Term")
    operation("/terms/{id}", "delete", "删除术语；历史快照保留已解析文案", output="Term")
    operation("/projects/{id}/login-accounts", "post", "绑定登录角色并保存登录路径", "LoginAccount", status="201")
    operation("/projects/{id}/login-paths", "put", "更新项目登录路径", "LoginPaths")
    operation("/projects/{id}/roles", "get", "逻辑角色与凭据绑定分页", output="RoleBinding", paginated=True)
    operation("/projects/{id}/roles", "post", "按 role_key 幂等绑定", "RoleBindingInput", "RoleBinding", "201")
    operation("/roles/{id}", "delete", "解除逻辑角色绑定", output="RoleBinding")
    operation("/projects/{id}/datasets", "get", "数据集分页", output="Dataset", paginated=True)
    operation("/projects/{id}/datasets", "post", "按 code 建立数据集，列名即变量名", "DatasetInput", "Dataset", "201")
    operation("/datasets/{id}", "get", "数据集与全部行", output="Dataset")
    operation("/datasets/{id}", "patch", "列集合已定且存在行时不允许改列", "DatasetInput", "Dataset")
    operation("/datasets/{id}", "delete", "被启用用例引用时拒绝停用", output="Dataset")
    operation("/datasets/{id}/rows", "get", "按行号返回数据行", output="DatasetRow")
    operation("/datasets/{id}/rows", "put", "整组替换数据行；行号从 1 连续", "DatasetRowsInput")
    operation("/projects/{id}/suites", "get", "套件分页", output="Suite", paginated=True)
    operation("/projects/{id}/suites", "post", "按 code 建立套件", "SuiteInput", "Suite", "201")
    operation("/suites/{id}", "get", "套件与有序用例", output="Suite")
    operation("/suites/{id}", "patch", "更新套件元数据", "SuiteInput", "Suite")
    operation("/suites/{id}", "delete", "停用套件", output="Suite")
    operation("/suites/{id}/cases", "get", "套件内有序用例", output=None)
    operation("/suites/{id}/cases", "put", "整组替换套件用例并保持顺序", "SuiteCasesInput")
    operation("/test-cases/{id}/dependencies", "get", "用例依赖", output=None)
    operation("/test-cases/{id}/dependencies", "put", "整组替换依赖；自依赖与成环直接拒绝", "CaseDependenciesInput")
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
        "项目内 owner/admin 可取消任意任务，editor 仅限自己提交的（created_by）；原因非空；同请求幂等，终态409；不回滚业务动作",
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
    operation(
        "/tasks/{id}/findings",
        "get",
        "该任务的质量发现；按维度/严重级/状态/规则筛选。功能结论在 results，本接口只回答质量",
        output="Finding",
        paginated=True,
    )
    operation(
        "/projects/{id}/findings",
        "get",
        "项目级质量发现历史；可按任务、时间与维度筛选，用于趋势与三态追踪",
        output="Finding",
        paginated=True,
    )
    operation(
        "/tasks/{id}/visual",
        "get",
        "该任务的视觉比对记录；通过比对的实拍不落档，只留失败与基线创建",
        output="VisualDiff",
        paginated=True,
    )
    operation(
        "/projects/{id}/visual/baselines",
        "get",
        "项目视觉基线版本链；键为 页面+镜头+视口+浏览器，跨浏览器不共用",
        output="VisualBaseline",
        paginated=True,
    )
    operation(
        "/projects/{id}/visual/diffs",
        "get",
        "项目视觉比对记录；reason=OVER_THRESHOLD 即待审，ACCEPTED 表示已被接收为新基线",
        output="VisualDiff",
        paginated=True,
    )
    operation(
        "/projects/{id}/dashboard",
        "get",
        "项目质量看板：运行与门禁分布、按维度的发现计数、维度干净率、按天趋势、页面与元素覆盖、"
        "缺陷趋势（未关闭/中位闭环时长）、回归稳定性（连续通过、通过率、重叠次数）",
    )
    operation(
        "/projects/{id}/defects",
        "get",
        "项目缺陷工单；可按状态与维度筛选，用于闭环统计",
        output="Defect",
        paginated=True,
    )
    operation(
        "/projects/{id}/defects",
        "post",
        "从一条发现立项；指纹由服务端复制，同一指纹只允许一个未关闭缺陷",
        "DefectCreate",
        "Defect",
        "201",
    )
    operation(
        "/defects/{id}",
        "get",
        "缺陷详情，附带来源发现与当前允许的下一步状态",
        output="DefectDetail",
    )
    operation(
        "/defects/{id}",
        "patch",
        "状态流转；非法跳转返回 409，进入 VERIFIED 一般由回归自动完成",
        "DefectEdit",
        "Defect",
    )
    operation(
        "/projects/{id}/schedules",
        "get",
        "项目的定时回归计划；running 非空表示这一轮还没跑完",
        output="Schedule",
        paginated=True,
    )
    operation(
        "/projects/{id}/schedules",
        "post",
        "创建定时回归；间隔按秒存（10 秒 ~ 30 天），到点但上一轮没跑完会跳过而不是排队",
        "ScheduleInput",
        "Schedule",
        "201",
    )
    operation(
        "/schedules/{id}",
        "patch",
        "调整间隔/开关/用例；改间隔以当前时刻为基准重算下次运行",
        "ScheduleEdit",
        "Schedule",
    )
    operation("/schedules/{id}", "delete", "删除计划；已排队或正在跑的那一轮不受影响")
    operation(
        "/schedules/{id}/run-now",
        "post",
        "立即触发一次；上一轮没跑完时返回 409 REGRESSION_BUSY，不排队",
        None,
        None,
        "202",
    )
    operation(
        "/visual-diffs/{id}/accept",
        "post",
        "把该次运行的实拍接收为新基线版本；视觉回归中唯一需要人判断的动作",
        output="VisualBaseline",
    )
    operation("/tasks/{id}/logs", "get", "按创建时间分页查询真实执行日志", output="RunLog", paginated=True)
    operation("/tasks/{id}/evidence", "get", "导出该任务的证据包（results.json + 全部截图 + manifest）")
    paths["/tasks/{id}/evidence"]["get"]["responses"]["200"] = {
        "description": "ZIP 二进制；内含 results.json、evidence/*.png、manifest.json",
        "content": {"application/zip": {"schema": {"type": "string", "format": "binary"}}},
    }
    operation("/reports/flaky", "get", "按用例聚合重复执行结果，标出 flaky（PASS 与 FAIL/INTERRUPTED 并存）")
    operation("/reports/attribution", "get", "失败归因：总数、按失败分类、按关键字与错误码、按用例")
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
    schemas["QualitySummary"] = c.obj(
        {
            "status": {"enum": ["PASS", "WARN", "FAIL", None]},
            "counts": {
                "type": "object",
                "description": "total/new/existing/fixed 与 new_by_severity、by_dimension；未产生结论时为空计数。",
            },
            "summary": {
                "anyOf": [
                    {
                        "type": "object",
                        "description": "门禁阈值、按维度/规则聚合与可读理由；任务收尾时写入。",
                    },
                    {"type": "null"},
                ]
            },
        },
        ["status", "counts", "summary"],
    )
    schemas["ResultsResponse"] = c.obj(
        {
            "task": {"$ref": "#/components/schemas/Task"},
            "summary": {"$ref": "#/components/schemas/ResultSummary"},
            "probe_result": {"anyOf": [{"$ref": "#/components/schemas/ProbeResult"}, {"type": "null"}]},
            "cases": {"type": "array", "items": {"$ref": "#/components/schemas/CaseResult"}},
            "quality": {"$ref": "#/components/schemas/QualitySummary"},
        },
        ["task", "summary", "probe_result", "cases", "quality"],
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
    schemas["EnvironmentStatus"] = c.obj(
        {
            "code": c.STR,
            "status": {"enum": ["FREE", "RESTORING", "LEASED", "BROKEN"]},
            "project_id": {"type": ["integer", "null"]},
            "snapshot": c.STR,
            "backend_url": c.STR,
            "frontend_url": c.STR,
            "upload_dir": c.STR,
            "db_name": c.STR,
            "redis_db": {"type": "integer"},
            "note": c.STR,
            "last_ready_at": {"type": ["string", "null"]},
            "open_lease": {"type": ["object", "null"]},
            "stuck": {"type": "boolean"},
        },
        ["code", "status", "snapshot", "backend_url", "frontend_url", "stuck"],
    )
    schemas["EnvironmentPool"] = c.obj(
        {
            "items": {"type": "array", "items": {"$ref": "#/components/schemas/EnvironmentStatus"}},
            "total": {"type": "integer"},
            "stuck": {"type": "array", "items": c.STR},
            "free": {"type": "array", "items": c.STR},
        },
        ["items", "total", "stuck", "free"],
    )
    schemas["EnvironmentRepair"] = c.obj(
        {
            "code": c.STR,
            "status": {"enum": ["FREE", "RESTORING", "LEASED", "BROKEN"]},
            "previous": {"enum": ["FREE", "RESTORING", "LEASED", "BROKEN"]},
            "restored": {"type": "boolean"},
            "restore_ms": {"type": ["integer", "null"]},
        },
        ["code", "status", "previous", "restored"],
    )
    data_schema("/environments", "get", {"$ref": "#/components/schemas/EnvironmentPool"})
    data_schema(
        "/environments/{code}/repair", "post", {"$ref": "#/components/schemas/EnvironmentRepair"}
    )
    schemas["Member"] = c.obj(
        {"user_id": {"type": "integer", "minimum": 1}, "role": {"enum": ["editor", "viewer"]}},
        ["user_id", "role"],
    )
    schemas["MemberRow"] = c.obj(
        {
            "user_id": {"type": "integer"},
            "username": c.STR,
            "role": {"enum": ["editor", "viewer"]},
            "enabled": {"type": "boolean"},
            "added_by": {"type": ["integer", "null"]},
            "created_at": c.STR,
        },
        ["user_id", "username", "role"],
    )
    schemas["MemberList"] = c.obj(
        {
            "owner": c.obj(
                {"user_id": {"type": "integer"}, "username": c.STR}, ["user_id", "username"]
            ),
            "items": {"type": "array", "items": {"$ref": "#/components/schemas/MemberRow"}},
            "total": {"type": "integer"},
        },
        ["owner", "items", "total"],
    )
    data_schema("/projects/{id}/members", "get", {"$ref": "#/components/schemas/MemberList"})
    data_schema("/projects/{id}/members", "post", {"$ref": "#/components/schemas/Member"}, "201")
    data_schema(
        "/projects/{id}/members/{user_id}",
        "delete",
        c.obj({"user_id": {"type": "integer"}}, ["user_id"]),
    )
    schemas["VersionSummary"] = c.obj(
        {
            "id": {"type": "integer"},
            "case_id": {"type": "integer"},
            "reason": c.STR,
            "created_at": c.STR,
            "created_by": {"type": ["integer", "null"]},
            "steps": {"type": "integer"},
            "name": {"type": ["string", "null"]},
        },
        ["id", "case_id", "reason", "created_at", "steps"],
    )
    data_schema(
        "/test-cases/{id}/versions",
        "get",
        c.obj(
            {
                "items": {"type": "array", "items": {"$ref": "#/components/schemas/VersionSummary"}},
                "total": {"type": "integer"},
            },
            ["items", "total"],
        ),
    )
    data_schema(
        "/projects/{id}/cases/bulk-replace-element",
        "post",
        c.obj(
            {
                "cases": {"type": "integer"},
                "steps": {"type": "integer"},
                "case_ids": {"type": "array", "items": {"type": "integer"}},
            },
            ["cases", "steps", "case_ids"],
        ),
    )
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
    lifecycle = "/projects/{id}/lifecycle/{kind}/{target_id}"
    schemas["LifecycleAction"] = c.obj({"action":{"enum":["archive","restore","enable"]}},["action"])
    schemas["LifecycleDelete"] = c.obj({"confirmation":{"type":"string"}},["confirmation"])
    operation(lifecycle, "get", "项目所有者检查永久删除的引用、附带明细及确认指纹")
    operation(lifecycle, "patch", "项目所有者归档、恢复或启用资源", "LifecycleAction")
    operation(lifecycle, "delete", "项目所有者永久删除无引用资源", "LifecycleDelete")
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


