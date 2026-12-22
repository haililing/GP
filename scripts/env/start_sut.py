# -*- coding: utf-8 -*-
"""给 A 区环境起一套最小后端 + 前端（供项目 17/18 验收用）。

只启动一个后端和一个前端，避免内存被吃掉：
  backend:  ruoyi-admin.jar --server.port=PORT + 指定库/Redis/上传目录
  frontend: Vite --port FRONT_PORT，VITE_PROXY_TARGET 指向该后端

用法：
  .venv\\Scripts\\python.exe -B scripts\\env\\start_sut.py --env env_a
  .venv\\Scripts\\python.exe -B scripts\\env\\start_sut.py --env env_variant --stop
  .venv\\Scripts\\python.exe -B scripts\\env\\start_sut.py --env env_variant --xmx 512m

`--xmx` 是给"多个环境同时在线"准备的：本机 15 GB 内存，多套 SUT 会把现有 JVM 压到
30-46 MB 的驻留（其余在 pagefile 里）。不限堆时 JVM 默认按物理内存 1/4 设上限，
再起两套就会互相把对方换出去 —— 表现是"所有环境都变慢"，而不是某一条报错。
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
JAVA = Path(r"C:\Program Files\Java\jdk-21.0.12.1\bin\java.exe")
JAR = Path(r"D:\RuoYi-Vue\ruoyi-admin\target\ruoyi-admin.jar")
FRONTEND = Path(r"D:\RuoYi-Vue3")
NODE = Path(r"D:\RuoYi-Vue3\node_modules")


def port_open(port: int) -> bool:
    import socket

    with socket.socket() as sock:
        sock.settimeout(0.6)
        return sock.connect_ex(("127.0.0.1", port)) == 0


def http_ok(url: str) -> bool:
    try:
        with urllib.request.urlopen(url, timeout=3) as resp:
            return resp.status < 500
    except urllib.error.HTTPError:
        return True
    except Exception:
        return False


def stop(env_code: str, cfg: dict) -> None:
    info = cfg["environments"][env_code]
    backend, front = info["backend_port"], info["frontend_port"]
    script = (
        "Get-CimInstance Win32_Process | Where-Object { "
        f"($_.CommandLine -like '*server.port={backend}*') -or "
        f"($_.CommandLine -like '*--port {front}*') -or "
        f"($_.CommandLine -like '*--port={front}*') "
        "} | ForEach-Object { Stop-Process -Id $_.ProcessId -Force }"
    )
    subprocess.run(["powershell", "-NoProfile", "-Command", script], check=False)
    print(f"[{env_code}] 已停止（后端 {backend} / 前端 {front}）")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--env", default="env_a")
    parser.add_argument("--stop", action="store_true")
    parser.add_argument("--xmx", default=None, help="JVM 堆上限，如 512m；四个环境同时在线时必须给")
    args = parser.parse_args()

    cfg = json.loads((ROOT / ".local" / "env.json").read_text(encoding="utf-8"))
    info = cfg["environments"][args.env]
    if args.stop:
        stop(args.env, cfg)
        return 0

    backend_port, front_port = info["backend_port"], info["frontend_port"]

    if not port_open(backend_port):
        host = cfg["mysql"]["host"]
        if ":" in host:
            host = f"[{host}]"
        jdbc = (
            f"jdbc:mysql://{host}:{cfg['mysql']['port']}/{info['db']}?useUnicode=true&characterEncoding=utf8"
            "&zeroDateTimeBehavior=convertToNull&useSSL=false&serverTimezone=Asia/Shanghai"
            "&allowPublicKeyRetrieval=true"
        )
        args_list = [
            str(JAVA), *([f"-Xmx{args.xmx}"] if args.xmx else []),
            "-jar", str(JAR), f"--server.port={backend_port}",
            f"--spring.datasource.druid.master.url={jdbc}",
            f"--spring.datasource.druid.master.username={cfg['mysql']['env_user']}",
            f"--spring.datasource.druid.master.password={cfg['mysql']['env_password']}",
            "--spring.redis.host=127.0.0.1", "--spring.redis.port=6379",
            f"--spring.redis.database={info['redis_db']}",
            "--spring.data.redis.host=127.0.0.1", "--spring.data.redis.port=6379",
            f"--spring.data.redis.database={info['redis_db']}",
            f"--ruoyi.profile={info['upload_dir'].replace(chr(92), '/')}",
        ]
        subprocess.Popen(args_list, cwd=str(JAR.parent), close_fds=True,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         creationflags=subprocess.CREATE_NO_WINDOW)
        print(f"[{args.env}] 后端启动中 -> {backend_port}（库 {info['db']} / redis {info['redis_db']}）")
        for _ in range(30):
            time.sleep(2)
            if port_open(backend_port) and http_ok(f"http://127.0.0.1:{backend_port}/captchaImage"):
                print(f"[{args.env}] 后端就绪")
                break
        else:
            print(f"[{args.env}] 后端 60 秒未就绪")
            return 2
    else:
        print(f"[{args.env}] 后端已在 {backend_port}")

    if not port_open(front_port):
        env_vars = dict(os.environ)
        env_vars.update({
            "VITE_PROXY_TARGET": f"http://127.0.0.1:{backend_port}",
            "BROWSER": "none",
            "NODE_OPTIONS": "--max-old-space-size=1024",
        })
        subprocess.Popen(
            ["cmd", "/c", "npx", "vite", "--port", str(front_port), "--strictPort"],
            cwd=str(FRONTEND), env=env_vars, close_fds=True,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        print(f"[{args.env}] 前端启动中 -> {front_port}（代理到 {backend_port}）")
        for _ in range(40):
            time.sleep(2)
            if http_ok(f"http://127.0.0.1:{front_port}/"):
                print(f"[{args.env}] 前端就绪")
                break
        else:
            print(f"[{args.env}] 前端 80 秒未就绪")
            return 2
    else:
        print(f"[{args.env}] 前端已在 {front_port}")

    print(f"[{args.env}] 可用：http://127.0.0.1:{front_port}/  (API {backend_port})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
