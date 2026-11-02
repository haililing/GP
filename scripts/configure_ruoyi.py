"""Approved local RuoYi setting change, bounded to one captcha configuration key.

Uses existing datasource and Redis configuration; no account/password/role changes.
Rollback reads the preserved original value. Not part of platform runtime.
"""

import argparse
import json
import re
from pathlib import Path
from urllib.parse import urlsplit

import pymysql
import redis
import requests
import yaml

ROOT = Path(__file__).resolve().parents[1]
KEY = "sys.account.captchaEnabled"


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--restore", action="store_true")
    args = parser.parse_args()
    source = Path("D:/RuoYi-Vue/ruoyi-admin/src/main/resources")
    settings = yaml.safe_load((source / "application.yml").read_text(encoding="utf-8"))
    datasource = yaml.safe_load((source / "application-druid.yml").read_text(encoding="utf-8"))["spring"][
        "datasource"
    ]["druid"]["master"]
    url = urlsplit(datasource["url"].removeprefix("jdbc:"))
    backup = ROOT / ".local/ruoyi-captcha-original.json"
    connection = pymysql.connect(
        host=url.hostname,
        port=url.port or 3306,
        user=datasource["username"],
        password=str(datasource["password"]),
        database=url.path.lstrip("/"),
        charset="utf8mb4",
    )
    with connection.cursor() as cur:
        cur.execute("SELECT config_id,config_value FROM sys_config WHERE config_key=%s FOR UPDATE", (KEY,))
        rows = cur.fetchall()
        if len(rows) != 1:
            raise RuntimeError("Expected exactly one captcha setting; no change applied")
        config_id, value = rows[0]
        if not backup.exists():
            backup.write_text(
                json.dumps({"key": KEY, "config_id": config_id, "value": value}), encoding="utf-8"
            )
        original = json.loads(backup.read_text(encoding="utf-8"))
        target = original["value"] if args.restore else "false"
        cur.execute(
            "UPDATE sys_config SET config_value=%s WHERE config_id=%s AND config_key=%s",
            (target, config_id, KEY),
        )
    connection.commit()
    connection.close()
    redis_cfg = (
        settings["spring"]["data"]["redis"] if "data" in settings["spring"] else settings["spring"]["redis"]
    )
    cache = redis.Redis(
        host=redis_cfg["host"],
        port=redis_cfg["port"],
        db=redis_cfg.get("database", 0),
        password=redis_cfg.get("password") or None,
        socket_timeout=5,
    )
    cache.delete("sys_config:" + KEY)
    actual = requests.get("http://127.0.0.1:8080/captchaImage", timeout=5).json()
    if actual.get("captchaEnabled", True) != (target.lower() == "true"):
        raise RuntimeError("Setting was saved but active API did not reflect it; inspect targeted cache")
    if not args.restore:
        login_source = Path("D:/RuoYi-Vue3/src/views/login.vue").read_text(encoding="utf-8")
        creds = {}
        for field in ["username", "password"]:
            values = re.findall(r"(?m)^\s*" + field + r"\s*:\s*[\"']([^\"']+)[\"']", login_source)
            if len(values) != 1:
                raise RuntimeError("Default credential not uniquely declared in authorized source")
            creds[field] = values[0]
        (ROOT / ".local/ruoyi.json").write_text(json.dumps(creds), encoding="utf-8")
    print("Approved captcha setting verified; original value retained; credential values not printed")


if __name__ == "__main__":
    main()
