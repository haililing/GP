#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""C24 探针：按谓词清理，只数不删（dry-run）。

要证明的三件事：

1. 声明了清理范围之后，平台能连上被测库并**数出**会被删多少行（真跑，不是单测）
2. 不安全的谓词在到达数据库之前就被拒（`1=1`、`like '%'`、多语句）
3. 默认 `dry_run` 不写就是 true —— 探针本身不删任何数据

用法：
    .venv\\Scripts\\python.exe -B scripts\\dev\\probe_cleanup.py
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parents[2]
BASE = "http://127.0.0.1:5100/api/v1"
PROJECT_ID = 17
TABLE = "asset_device"
# PH2_ 是平台验收夹具的可判定前缀（见 AGENTS.md 第 5 条）
PREDICATE = "asset_code like 'PH2_%'"


def platform_credentials():
    data = json.loads((ROOT / ".local" / "credentials.json").read_text(encoding="utf-8"))
    return data["admin"]["username"], data["admin"]["password"]


def api(session, method, path, **kwargs):
    response = session.request(method, BASE + path, timeout=60, **kwargs)
    if response.status_code >= 400:
        raise SystemExit(f"{method} {path} -> {response.status_code} {response.text[:400]}")
    payload = response.json() if response.content else {}
    return payload.get("data", payload)


def main():
    session = requests.Session()
    username, password = platform_credentials()
    data = api(session, "POST", "/auth/login", json={"username": username, "password": password})
    session.headers["Authorization"] = f"Bearer {data['access_token']}"

    # 先读全量再合并：profile 的 PUT 是整体替换，只传 cleanup 会把 datasource 清空
    profile = api(session, "GET", f"/projects/{PROJECT_ID}/profile") or {}
    merged = {
        key: profile.get(key)
        for key in (
            "variant_code",
            "org_depth",
            "login_strategy",
            "locator_strategy",
            "capabilities",
            "variables",
            "datasource",
            "invariants",
            "inspector_cfg",
            "quality_gate",
        )
        if profile.get(key) is not None
    }
    merged.setdefault("variant_code", "DEFAULT")
    merged.setdefault("org_depth", 2)
    merged["cleanup"] = {"tables": [TABLE], "max_rows": 50}
    api(session, "PUT", f"/projects/{PROJECT_ID}/profile", json=merged)
    print(f"项目 {PROJECT_ID} 已声明清理范围：{TABLE}")

    checks = {}

    res = api(
        session,
        "POST",
        f"/projects/{PROJECT_ID}/cleanup",
        json={"rules": [{"table": TABLE, "where": PREDICATE}]},
    )
    print(f"\n[1] dry-run  {PREDICATE}")
    for item in res["results"]:
        print(f"    {item['table']}: 命中 {item['matched']} 行，删除 {item['deleted']} 行")
    checks["dry_run 默认不删"] = res.get("dry_run") is True and all(
        item["deleted"] == 0 for item in res["results"]
    )
    checks["真连上库并数出行数"] = bool(res["results"]) and res["results"][0]["matched"] >= 0

    unsafe = [
        ("1=1", "没有任何可判定标识"),
        ("asset_code like '%'", "前缀通配等于全表"),
        ("asset_code like 'PH2_%'; drop table asset_device", "多语句"),
    ]
    print("\n[2] 不安全谓词必须被拒")
    for index, (where, why) in enumerate(unsafe, start=1):
        response = session.post(
            BASE + f"/projects/{PROJECT_ID}/cleanup",
            json={"rules": [{"table": TABLE, "where": where}]},
            timeout=60,
        )
        payload = response.json() if response.content else {}
        code = payload.get("code")
        message = (payload.get("message") or "")[:60]
        ok = response.status_code == 400
        checks[f"拒绝 {why}"] = ok
        print(f"    {'✅' if ok else '❌'} {index}. {where[:46]:48} → {response.status_code} {code} {message}")

    response = session.post(
        BASE + f"/projects/{PROJECT_ID}/cleanup",
        json={"rules": [{"table": "sys_user", "where": "user_name like 'PH2_%'"}]},
        timeout=60,
    )
    ok = response.status_code == 400
    checks["拒绝未声明的表"] = ok
    print(f"    {'✅' if ok else '❌'} 4. 未声明的表 sys_user → {response.status_code} {(response.json().get('code'))}")

    for name, ok in checks.items():
        print(f"  {'✅' if ok else '❌'} {name}")
    return 0 if all(checks.values()) else 1


if __name__ == "__main__":
    sys.exit(main())
