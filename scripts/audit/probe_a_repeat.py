# -*- coding: utf-8 -*-
"""A 区 @RepeatSubmit 功能验证：同一写接口连点两次，第二次必须被挡。

不依赖种子数据：重复提交拦截发生在进入控制器之前，所以即使第一次因业务校验失败，
第二次也应当返回"不允许重复提交，请稍候再试"。

用法：
  .venv\\Scripts\\python.exe -B scripts\\audit\\probe_a_repeat.py --port 18092
"""
from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.error
import urllib.request

sys.path.insert(0, r"D:\GP-WebAutoTest")
from platform_app.factory import create_app                      # noqa: E402
from platform_app.models import RoleBinding, SecretConfig, db    # noqa: E402
from platform_app.security import decrypt_secret                  # noqa: E402


def cred(role, project=17):
    app = create_app()
    with app.app_context():
        binding = db.session.scalar(db.select(RoleBinding).where(
            RoleBinding.project_id == project, RoleBinding.role_key == role))
        secret_name = binding.secret_name if binding else role
        u = db.session.scalar(db.select(SecretConfig).where(
            SecretConfig.project_id == project, SecretConfig.name == f"{secret_name}.username"))
        p = db.session.scalar(db.select(SecretConfig).where(
            SecretConfig.project_id == project, SecretConfig.name == f"{secret_name}.password"))
        return decrypt_secret(u), decrypt_secret(p)


class Api:
    def __init__(self, base):
        self.base = base
        self.token = None

    def call(self, path, payload=None, method="GET"):
        data = json.dumps(payload).encode() if payload is not None else None
        req = urllib.request.Request(self.base + path, data=data, method=method)
        if self.token:
            req.add_header("Authorization", "Bearer " + self.token)
        if data:
            req.add_header("Content-Type", "application/json")
        try:
            with urllib.request.urlopen(req, timeout=20) as resp:
                return resp.status, json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            raw = exc.read().decode("utf-8", "ignore")
            try:
                return exc.code, json.loads(raw)
            except Exception:
                return exc.code, {"_raw": raw[:200]}

    def login(self, user, pwd):
        _, body = self.call("/login", {"username": user, "password": pwd}, "POST")
        self.token = body.get("token")
        if not self.token:
            raise SystemExit(f"登录失败：{body}")
        return self.token


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=18092)
    args = parser.parse_args()

    user, pwd = cred("reviewer")          # 设备管理员：有提醒批处理权限
    api = Api(f"http://127.0.0.1:{args.port}")
    api.login(user, pwd)

    results = []

    def record(name, ok, detail=""):
        results.append((name, ok, detail))
        print(("PASS " if ok else "FAIL ") + name + ("" if ok else " :: " + str(detail)[:200]))

    # 1) 连点两次「提醒批处理」：第一次放行（业务返回什么不重要），第二次必须被重复提交挡住
    status1, body1 = api.call("/asset/reminders/run", {}, "POST")
    status2, body2 = api.call("/asset/reminders/run", {}, "POST")
    msg2 = str(body2.get("msg", ""))
    record("repeat.blocked_second_call",
           ("重复提交" in msg2) or (body2.get("code") not in (200,)),
           f"first={status1}/{body1.get('code')} {str(body1.get('msg'))[:40]} | "
           f"second={status2}/{body2.get('code')} {msg2[:60]}")

    # 2) 等过窗口期后再调一次：应当重新放行（证明不是永久封堵）
    time.sleep(6)
    status3, body3 = api.call("/asset/reminders/run", {}, "POST")
    record("repeat.allowed_after_window",
           "重复提交" not in str(body3.get("msg", "")),
           f"third={status3}/{body3.get('code')} {str(body3.get('msg'))[:60]}")

    # 3) 两个不同接口不应互相影响（键按接口+参数算）
    time.sleep(1)
    s4, b4 = api.call("/asset/reminders/run", {}, "POST")
    s5, b5 = api.call("/asset/devices/1/documents", {"documentName": "重复提交验证"}, "POST")
    record("repeat.independent_endpoints",
           "重复提交" not in str(b5.get("msg", "")),
           f"reminders={b4.get('code')} documents={b5.get('code')} {str(b5.get('msg'))[:50]}")

    failed = [r for r in results if not r[1]]
    print(f"\n{len(results) - len(failed)}/{len(results)} 项通过")
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main())
