# -*- coding: utf-8 -*-
"""验证 039 修完后的越权面：借用人拿到 asset:loan:return 后，只能看自己的归还验收记录。

用法： .venv\\Scripts\\python.exe -B .local\probe_a_return_scope.py [--port 18092]
"""
import argparse
import json
import urllib.error
import urllib.request
from pathlib import Path

import pymysql

ROOT = Path(r"D:\GP-WebAutoTest")
E = json.loads((ROOT / ".local" / "env.json").read_text(encoding="utf-8"))
CREDS = json.loads((ROOT / ".local" / "ruoyi-domain-runtime" / "credentials.json").read_text(encoding="utf-8"))
M = E["mysql"]
DB = "ry_asset_env_a"
FALLBACK = CREDS["lab_manager01"]["password"]
RESULTS = []


def db():
    return pymysql.connect(host=M["host"], port=M["port"], user=M["root_user"],
                           password=M["root_password"], database=DB,
                           charset="utf8mb4", autocommit=True)


def call(base, path, token=None, method="GET", payload=None):
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(base + path, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", "Bearer " + token)
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", "ignore")
        try:
            return exc.code, json.loads(body)
        except Exception:
            return exc.code, {"raw": body[:200]}


def login(base, name):
    pwd = CREDS[name]["password"] if name in CREDS else FALLBACK
    st, body = call(base, "/login", token=None, method="POST",
                    payload={"username": name, "password": pwd})
    return body.get("token")


def check(name, ok, detail=""):
    RESULTS.append((name, bool(ok), detail))
    print(f"  {'OK ' if ok else 'BAD'} {name:<44}{detail}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=18092)
    a = ap.parse_args()
    base = f"http://127.0.0.1:{a.port}"

    c = db()
    cur = c.cursor()
    # student01 的 user_id 是 8；找别人的、已登记归还的单（有 inspection 行）
    cur.execute("""SELECT l.loan_id, l.loan_code, l.borrower_user_id, i.inspection_status
                   FROM asset_loan l JOIN asset_loan_return_inspection i ON i.loan_id=l.loan_id
                   WHERE l.borrower_user_id <> 8 AND l.del_flag='0'
                   ORDER BY l.loan_id DESC LIMIT 3""")
    others = cur.fetchall()
    cur.execute("""SELECT l.loan_id, l.loan_code FROM asset_loan l
                   WHERE l.borrower_user_id = 8 AND l.del_flag='0'
                   ORDER BY l.loan_id DESC LIMIT 3""")
    mine = cur.fetchall()
    print(f"别人的单：{others}\n自己的单：{mine}\n")
    cur.close()
    c.close()

    stu = login(base, "student01")
    mgr = login(base, "lab_manager01")
    if not stu or not mgr:
        print("登录失败")
        return 2

    # ① 越权：学生读别人的归还验收记录，必须被拒
    for loan_id, code, owner, status in others:
        st, body = call(base, f"/asset/loan/{loan_id}/return-inspection", token=stu)
        check(f"学生读他人单 {code} 的验收记录被拒", body.get("code") == 403,
              f"code={body.get('code')} {str(body.get('msg'))[:28]}")

    # ② 对照：管理员读同一张，应当能读到
    if others:
        loan_id, code, _, _ = others[0]
        st, body = call(base, f"/asset/loan/{loan_id}/return-inspection", token=mgr)
        check(f"负责人读 {code} 的验收记录成功", body.get("code") == 200,
              f"code={body.get('code')}")

    # ③ 学生读自己的，应当允许（拿不到就算 200+null，也是放行）
    for loan_id, code in mine:
        st, body = call(base, f"/asset/loan/{loan_id}/return-inspection", token=stu)
        check(f"学生读自己单 {code} 放行", body.get("code") == 200,
              f"code={body.get('code')}")

    # ④ 学生不能验收（return:inspection 没给他，且控制器还有 isManager 兜底）
    if others:
        loan_id = others[0][0]
        st, body = call(base, f"/asset/loan/{loan_id}/return-inspection/pass", token=stu,
                        method="POST", payload={"conditionNote": "x"})
        check("学生调验收通过被拒", body.get("code") != 200,
              f"code={body.get('code')} {str(body.get('msg'))[:28]}")

    bad = [r for r in RESULTS if not r[1]]
    print(f"\n===== {len(RESULTS) - len(bad)}/{len(RESULTS)} 通过 =====")
    for name, _, detail in bad:
        print(f"  FAIL {name} :: {detail}")
    return 0 if not bad else 1


if __name__ == "__main__":
    raise SystemExit(main())
