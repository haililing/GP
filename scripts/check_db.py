#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""启动前自检：3306 上到底是谁的 MySQL。

为什么需要它：这台机器上装了两个 MySQL —— 项目的 `MySQL80`
（`C:\\Program Files\\MySQL\\MySQL Server 8.0`，库 `gp_webautotest` 与各环境库）
和禅道自带的 `mysqlzt`（`D:\\chandao\\ZenTao\\bin\\mysql`，只有 `zentao` 库）。
两个 `my.ini` 都写着 `port=3306`，谁先起来谁占用 IPv4 的 3306。

电脑重启后禅道先起，于是它的 mysqld 拿到 `127.0.0.1:3306`，而项目的 MySQL80
只剩 `[::]:3306`（IPv6）。所有客户端都连 `127.0.0.1`，于是全部打到禅道那个实例上，
报的却是 `Access denied for user 'gp_webauto'` —— 看起来像密码错了，实际是连错实例。

退出码：0 可连；1 不可连（已打印人话诊断）。
"""
from __future__ import annotations

import json
import pathlib
import sys
from urllib.parse import urlparse

import pymysql

ROOT = pathlib.Path(__file__).resolve().parents[1]


def main() -> int:
    cfg = json.loads((ROOT / ".local" / "config.json").read_text(encoding="utf-8"))
    u = urlparse(cfg["database_url"])
    host, port = u.hostname, u.port or 3306
    db, user, pwd = u.path.lstrip("/"), u.username, u.password

    try:
        conn = pymysql.connect(host=host, port=port, user=user, password=pwd,
                               database=db, connect_timeout=5)
        conn.close()
        return 0
    except Exception as exc:  # noqa: BLE001
        print(f"  [数据库] 连不上 {user}@{host}:{port}/{db}")
        print(f"           {type(exc).__name__}: {str(exc)[:160]}")

    # 换个角度：用 root 问这个实例是谁
    env = json.loads((ROOT / ".local" / "env.json").read_text(encoding="utf-8"))["mysql"]
    try:
        conn = pymysql.connect(host=env["host"], port=env["port"], user=env["root_user"],
                               password=env["root_password"], connect_timeout=5)
        with conn.cursor() as cur:
            cur.execute("select @@basedir, @@port")
            basedir, real_port = cur.fetchone()
            cur.execute("show databases")
            dbs = [r[0] for r in cur.fetchall()]
        conn.close()
    except Exception:  # noqa: BLE001
        print("  [数据库] 连 root 也进不去，MySQL 可能没启动。")
        return 1

    print(f"  [数据库] {port} 上跑的是：{basedir}（port={real_port}）")
    print(f"           库：{', '.join(dbs)}")
    if "zen" in str(basedir).lower() or db not in dbs:
        print()
        print("  这是禅道自带的 MySQL，不是项目的 MySQL80 —— 两个 my.ini 都写着 port=3306，")
        print("  重启后禅道先启动，抢到了 127.0.0.1:3306，项目的实例只剩 IPv6。")
        print()
        print("  处理（需要管理员 PowerShell，两条命令）：")
        print("      Stop-Service mysqlzt")
        print("      Restart-Service MySQL80")
        print()
        print("  这样禅道会让出 3306，项目就能连上；要用禅道时再 Start-Service mysqlzt，")
        print("  但它会再次抢端口 —— 长期办法是把禅道 my.ini 的 port 改成 3307。")
    return 1


if __name__ == "__main__":
    sys.exit(main())
