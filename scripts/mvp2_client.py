"""Authenticated local acceptance client. Secrets and tokens stay in memory."""

import json
import time
import uuid

import requests

from platform_app.factory import ROOT

BASE = "http://127.0.0.1:5100/api/v1"


class Client:
    def __init__(self, role="tester"):
        self.session = requests.Session()
        credentials = json.loads((ROOT / ".local/credentials.json").read_text(encoding="utf-8"))[role]
        response = self.session.post(BASE + "/auth/login", json=credentials, timeout=10)
        response.raise_for_status()
        self.session.headers["Authorization"] = "Bearer " + response.json()["data"]["access_token"]

    def call(self, method, path, body=None, key=None):
        response = self.session.request(
            method, BASE + path, json=body, headers={"Idempotency-Key": key} if key else {}, timeout=20
        )
        if response.status_code >= 400:
            data = response.json()
            raise RuntimeError(
                f"{method} {path}: HTTP {response.status_code} {data['code']} {data['message']}"
            )
        return response.json()["data"]

    def task(self, project_id, case_ids, screenshots=True):
        admin = Client("admin") if screenshots else None
        original = admin.call("GET", "/settings/execution") if admin else None
        try:
            if admin:
                admin.call("PUT", "/settings/execution", {**original, "screenshot_policy": "all"})
            task = self.call(
                "POST", "/tasks", {"project_id": project_id, "case_ids": case_ids}, str(uuid.uuid4())
            )
            return self.call("POST", f"/tasks/{task['id']}/submit", {})
        finally:
            if admin:
                admin.call("PUT", "/settings/execution", original)

    def wait(self, task_id, seconds=150):
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            report = self.call("GET", f"/tasks/{task_id}/results")
            if report["task"]["status"] in {"COMPLETED", "FAILED", "INTERRUPTED", "CANCELLED"}:
                return report
            time.sleep(0.5)
        raise RuntimeError(f"Task {task_id} did not finish within acceptance budget")

    def all(self, path):
        rows, page = [], 1
        while True:
            data = self.call("GET", f"{path}?page={page}&page_size=100")
            rows.extend(data["items"])
            if len(rows) >= data["total"]:
                return rows
            page += 1
