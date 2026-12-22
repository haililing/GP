"""One-time local provisioning; never prints credential values."""

import base64
import json
import re
import secrets
from pathlib import Path
from urllib.parse import quote

import pymysql
import yaml

ROOT = Path(__file__).resolve().parents[1]


def main():
    local = ROOT / ".local"
    local.mkdir(exist_ok=True)
    config_path = local / "config.json"
    if config_path.exists():
        print("Local configuration already exists; preserved")
        return
    source = Path("D:/RuoYi-Vue/ruoyi-admin/src/main/resources/application-druid.yml")
    data = yaml.safe_load(source.read_text(encoding="utf-8"))
    master = data["spring"]["datasource"]["druid"]["master"]
    address = re.search(r"jdbc:mysql://([^:/]+)(?::(\d+))?/", master["url"])
    patch_password = None
    patch_creds = local / "ruoyi-db-credentials.json"
    if patch_creds.exists():
        patch_data = json.loads(patch_creds.read_text(encoding="utf-8"))
        if patch_data.get("user") == master["username"]:
            patch_password = patch_data.get("password")
    connection = pymysql.connect(
        host=address[1],
        port=int(address[2] or 3306),
        user=master["username"],
        password=str(patch_password or master["password"]),
        charset="utf8mb4",
        autocommit=True,
    )
    db_password = secrets.token_urlsafe(32)
    with connection.cursor() as cur:
        cur.execute(
            "SELECT SCHEMA_NAME FROM INFORMATION_SCHEMA.SCHEMATA WHERE SCHEMA_NAME IN ('gp_webautotest','gp_webautotest_test')"
        )
        if cur.fetchall():
            raise RuntimeError("平台目标库已存在但无本地配置，停止以免覆盖，请检查来源")
        cur.execute("CREATE DATABASE gp_webautotest CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci")
        cur.execute("CREATE DATABASE gp_webautotest_test CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci")
        cur.execute("CREATE USER 'gp_webauto'@'localhost' IDENTIFIED BY %s", (db_password,))
        cur.execute("GRANT ALL PRIVILEGES ON gp_webautotest.* TO 'gp_webauto'@'localhost'")
        cur.execute("GRANT ALL PRIVILEGES ON gp_webautotest_test.* TO 'gp_webauto'@'localhost'")
    connection.close()
    database_url = (
        f"mysql+pymysql://gp_webauto:{quote(db_password)}@127.0.0.1:3306/gp_webautotest?charset=utf8mb4"
    )
    cfg = {
        "database_url": database_url,
        "test_database_url": database_url.replace("/gp_webautotest?", "/gp_webautotest_test?"),
        "jwt_secret": secrets.token_urlsafe(64),
        "encryption_key": base64.b64encode(secrets.token_bytes(32)).decode(),
        "allowed_origins": ["http://127.0.0.1:5100", "http://127.0.0.1:5180"],
    }
    config_path.write_text(json.dumps(cfg, indent=2), encoding="utf-8")
    creds = {
        "admin": {"username": "admin", "password": secrets.token_urlsafe(18)},
        "tester": {"username": "tester", "password": secrets.token_urlsafe(18)},
    }
    (local / "credentials.json").write_text(json.dumps(creds, indent=2), encoding="utf-8")
    print(
        "Created isolated platform/test databases and new platform-only DB account; local secrets saved without output"
    )


if __name__ == "__main__":
    main()
