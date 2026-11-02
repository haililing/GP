import yaml
from jsonschema import Draft202012Validator
from openapi_spec_validator import validate

from platform_app.factory import ROOT


def test_authoritative_openapi_and_response_contracts(client, assets, auth):
    spec = yaml.safe_load((ROOT / "docs/api/openapi.yaml").read_text(encoding="utf-8"))
    validate(spec)
    call = assets["call"]
    case = assets["case"]["id"]
    call(
        "PUT",
        f"/test-cases/{case}/steps",
        {"steps": [{"step_no": 1, "keyword_code": "OPEN", "params": {"path": "/"}}]},
    )
    for actual, contract, headers in [
        ("/health", "/health", {}),
        ("/projects", "/projects", assets["headers"]),
        (f"/projects/{assets['project']['id']}/environment", "/projects/{id}/environment", assets["headers"]),
        (f"/test-cases/{case}/steps", "/test-cases/{id}/steps", assets["headers"]),
        ("/keywords", "/keywords", assets["headers"]),
        ("/settings/execution", "/settings/execution", auth("admin")),
        ("/users", "/users", auth("admin")),
        ("/system-logs", "/system-logs", auth("admin")),
        (f"/step-templates?project_id={assets['project']['id']}", "/step-templates", assets["headers"]),
    ]:
        result = client.get("/api/v1" + actual, headers=headers)
        assert result.status_code == 200
        schema = spec["paths"][contract]["get"]["responses"]["200"]["content"]["application/json"]["schema"]
        Draft202012Validator({**schema, "components": spec["components"]}).validate(result.json)
    for schema in spec["components"]["schemas"].values():
        for example in schema.get("examples", []):
            Draft202012Validator({**schema, "components": spec["components"]}).validate(example)
