"""端到端验证：提交一次真实任务，检查 finding 是否按预期落库。

用法（在仓库根跑）：
    .venv\\Scripts\\python.exe -B scripts\\audit\\probe_findings.py --case 87 88

凭证从 .local 读入进程，不打印、不落盘。
"""

import argparse
import json
import pathlib
import sys
import time
import urllib.error
import urllib.request
import uuid


def call(token, method, path, payload=None, base="http://127.0.0.1:5100/api/v1", idempotency=None):
    data = json.dumps(payload).encode() if payload is not None else None
    request = urllib.request.Request(base + path, data=data, method=method)
    request.add_header("Content-Type", "application/json")
    if token:
        request.add_header("Authorization", "Bearer " + token)
    if idempotency:
        request.add_header("Idempotency-Key", idempotency)
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return json.loads(response.read())
    except urllib.error.HTTPError as error:
        return {"status": error.code, "body": error.read().decode("utf-8", "replace")}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--project", type=int, default=17)
    parser.add_argument("--case", type=int, nargs="+", required=True)
    parser.add_argument("--timeout", type=int, default=300, help="秒")
    args = parser.parse_args()

    root = pathlib.Path(__file__).resolve().parents[2]
    credentials = json.loads((root / ".local/credentials.json").read_text(encoding="utf-8"))["admin"]

    login = call(None, "POST", "/auth/login", credentials)
    token = login["data"]["access_token"]

    created = call(
        token,
        "POST",
        "/tasks",
        {"project_id": args.project, "case_ids": args.case, "repeat": 1},
        idempotency=uuid.uuid4().hex,
    )
    if "data" not in created:
        print("create failed:", json.dumps(created, ensure_ascii=False)[:600])
        return 1
    task = created["data"]
    print(f"task={task['id']} status={task['status']}")
    submitted = call(token, "POST", f"/tasks/{task['id']}/submit", {})
    print(f"submit -> {submitted['data']['status']}")

    deadline = time.time() + args.timeout
    while time.time() < deadline:
        detail = call(token, "GET", f"/tasks/{task['id']}")["data"]
        if detail["status"] in {"COMPLETED", "FAILED", "INTERRUPTED", "CANCELLED"}:
            break
        time.sleep(3)
    print(f"final status={detail['status']} error={detail.get('error_code')} message={detail.get('message')}")

    report = call(token, "GET", f"/tasks/{task['id']}/results")["data"]
    print("functional:", report["summary"]["conclusion"], report["summary"]["cases"])
    print("quality:", json.dumps(report["quality"], ensure_ascii=False, indent=1)[:1200])

    findings = call(token, "GET", f"/tasks/{task['id']}/findings?page_size=50")["data"]
    print(f"findings total={findings['total']}")
    for row in findings["items"][:12]:
        print(
            f"  [{row['dimension']}/{row['severity']}/{row['status']}] {row['rule_id']} "
            f"x{row['occurrences']} {row['title'][:70]}"
        )
    return 0 if detail["status"] == "COMPLETED" else 1


if __name__ == "__main__":
    sys.exit(main())
