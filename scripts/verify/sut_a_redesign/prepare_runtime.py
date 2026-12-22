"""生成 ``.local/a-redesign-runtime.json``（P1 之后新增角色由 SQL/脚本续写）。

只从既有 ``.local`` 文件读取，不出现在 Git、不打印任何口令。
"""

from __future__ import annotations

import json
from pathlib import Path

PF = Path(__file__).resolve().parents[3]
LOCAL = PF / ".local"
OUT = LOCAL / "a-redesign-runtime.json"

# 账号别名 -> (账号文件里的用户名, 语义)
BASE_ALIASES = {
    "admin": "admin",
    "asset_mgr": "asset_mgr",
    "lab_manager01": "lab_manager01",
    "lab_user01": "lab_user01",
    "technician01": "technician01",
    "teacher01": "teacher01",
    "student01": "student01",
    "auditor01": "auditor01",
}


def parse_accounts(text: str) -> dict[str, str]:
    """``.local/sut-a-accounts.txt``：分节标题 + ``用户名\\t口令\\t说明``。"""
    out: dict[str, str] = {}
    section = None
    for raw in text.splitlines():
        line = raw.rstrip()
        if not line.strip():
            continue
        parts = line.split("\t")
        if len(parts) == 1:
            section = parts[0].strip()
            continue
        if section == "A" and len(parts) >= 2 and parts[1]:
            out[parts[0].strip()] = parts[1]
    return out


def main() -> None:
    env = json.loads((LOCAL / "env.json").read_text(encoding="utf-8"))
    cred = json.loads((LOCAL / "ruoyi-db-credentials.json").read_text(encoding="utf-8"))
    accounts = parse_accounts((LOCAL / "sut-a-accounts.txt").read_text(encoding="utf-8"))

    env_a = env["environments"]["env_a"]
    users = {}
    for alias, username in BASE_ALIASES.items():
        pwd = accounts.get(username)
        if not pwd:
            raise SystemExit(f"账号文件缺少 {username}，无法生成运行时配置")
        users[alias] = {"username": username, "password": pwd}

    preserved_run_key = "default"
    if OUT.exists():
        old = json.loads(OUT.read_text(encoding="utf-8"))
        preserved_run_key = old.get("run_key", "default")
        # 保留 P1 之后追加的别名（新角色账号）
        for alias, item in (old.get("users") or {}).items():
            users.setdefault(alias, item)

    payload = {
        "base_url": f"http://127.0.0.1:{env_a['backend_port']}",
        "db": {
            "host": env["mysql"]["host"],
            "port": env["mysql"]["port"],
            "user": cred["user"],
            "password": cred["password"],
            "database": env_a["db"],
        },
        "run_key": preserved_run_key,
        "users": users,
    }
    OUT.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"written {OUT} ({len(users)} aliases, db={env_a['db']})")


if __name__ == "__main__":
    main()
