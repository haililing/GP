"""Run only after explicit approval of the single recovery database and grant described in PHASE_F_DESIGN."""

import json
import re

import pymysql
import yaml
from sqlalchemy.engine import make_url

from platform_app.factory import ROOT
from .recovery import connect, private_directory

DATABASE = "gp_webautotest_restore_20261102_f"


def main():
    target = ROOT / ".local/recovery-target.json"
    if target.exists():
        raise RuntimeError("恢复目标配置已存在，保留且停止，不能重复建库")
    cfg = json.loads((ROOT / ".local/config.json").read_text(encoding="utf-8"))
    platform_url = make_url(cfg["database_url"])
    with connect(cfg["database_url"]) as connection, connection.cursor() as cursor:
        cursor.execute("SELECT CURRENT_USER() AS account")
        account = cursor.fetchone()["account"]
    username, host = account.rsplit("@", 1)
    if username != "gp_webauto" or host != "localhost":
        raise RuntimeError("实际平台数据库账号不符合已请求授权的gp_webauto@localhost，停止")
    source = ROOT.parent / "RuoYi-Vue/ruoyi-admin/src/main/resources/application-druid.yml"
    master = yaml.safe_load(source.read_text(encoding="utf-8"))["spring"]["datasource"]["druid"]["master"]
    address = re.search(r"jdbc:mysql://([^:/]+)(?::(\d+))?/", master["url"])
    if not address or address[1] not in {"localhost", "127.0.0.1"}:
        raise RuntimeError("只允许既有本机MySQL恢复演练")
    with (
        pymysql.connect(
            host=address[1],
            port=int(address[2] or 3306),
            user=master["username"],
            password=str(master["password"]),
            charset="utf8mb4",
            autocommit=True,
        ) as connection,
        connection.cursor() as cursor,
    ):
        cursor.execute(
            "SELECT SCHEMA_NAME FROM INFORMATION_SCHEMA.SCHEMATA WHERE SCHEMA_NAME=%s", (DATABASE,)
        )
        if cursor.fetchone():
            raise RuntimeError("恢复库已存在，停止，不覆盖不清空")
        cursor.execute(f"CREATE DATABASE `{DATABASE}` CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci")
        cursor.execute(f"GRANT ALL PRIVILEGES ON `{DATABASE}`.* TO 'gp_webauto'@'localhost'")
    private_directory(ROOT / ".local")
    target.write_text(
        json.dumps(
            {"database_url": platform_url.set(database=DATABASE).render_as_string(hide_password=False)},
            indent=2,
        ),
        encoding="utf-8",
    )
    print("已创建获授权的单个本机恢复库与仅该库权限；连接保存在受保护配置，未输出秘密。")


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        print(
            str(error)
            if type(error) is RuntimeError
            else f"恢复目标准备失败：{type(error).__name__}；秘密已隐藏。"
        )
        raise SystemExit(1) from None
