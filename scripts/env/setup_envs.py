# -*- coding: utf-8 -*-
"""创建两个环境库、专用账号、上传目录，并写入 .local/env.json（幂等）。"""
import secrets
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from scripts.env.env_common import load_config, save_config, connect  # noqa: E402

SOURCE_DB = "ry_asset_verify_20261122"
ENVIRONMENTS = {
    "env_a": {"db": "ry_asset_env_a", "redis_db": 1, "backend_port": 18092,
              "frontend_port": 18090, "upload_dir": r"D:\RuoYi-Vue\uploads_a"},
    "env_b": {"db": "ry_asset_env_b", "redis_db": 2, "backend_port": 18094,
              "frontend_port": 18093, "upload_dir": r"D:\RuoYi-Vue\uploads_b"},
}


def main():
    config = load_config(create=True)
    if config is None:
        config = {
            "source_db": SOURCE_DB,
            "mysql": {"host": "127.0.0.1", "port": 3306, "root_user": "root",
                      "root_password": json.loads((Path(__file__).resolve().parents[2] / ".local" / "ruoyi-db-credentials.json").read_text(encoding="utf-8-sig"))["password"], "env_user": "gp_env",
                      "env_password": secrets.token_urlsafe(24)},
            "redis": {"host": "127.0.0.1", "port": 6389},
            "environments": ENVIRONMENTS,
            "snapshot_dir": r"D:\GP-WebAutoTest\.local\snapshots",
        }
        save_config(config)
        print("写入 .local/env.json")

    mysql = config["mysql"]
    conn = connect("mysql", config)
    cur = conn.cursor()
    for code, env in config["environments"].items():
        cur.execute(f"CREATE DATABASE IF NOT EXISTS `{env['db']}` "
                    "DEFAULT CHARACTER SET utf8mb4 COLLATE utf8mb4_general_ci")
        Path(env["upload_dir"]).mkdir(parents=True, exist_ok=True)
        print(f"环境 {code}: 库 {env['db']} / Redis db{env['redis_db']} / "
              f"后端 {env['backend_port']} / 前端 {env['frontend_port']} / 上传 {env['upload_dir']}")

    user, password = mysql["env_user"], mysql["env_password"]
    cur.execute("CREATE USER IF NOT EXISTS %s@'127.0.0.1' IDENTIFIED BY %s", (user, password))
    cur.execute("CREATE USER IF NOT EXISTS %s@'localhost' IDENTIFIED BY %s", (user, password))
    for host in ("127.0.0.1", "localhost"):
        cur.execute(f"ALTER USER %s@'{host}' IDENTIFIED BY %s", (user, password))
        for env in config["environments"].values():
            cur.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE, CREATE, DROP, ALTER, INDEX, "
                        f"REFERENCES, LOCK TABLES ON `{env['db']}`.* TO %s@'{host}'", (user,))
    cur.execute("FLUSH PRIVILEGES")
    cur.close()
    conn.close()
    print("账号 gp_env 已就绪（仅两个环境库）")


if __name__ == "__main__":
    main()
