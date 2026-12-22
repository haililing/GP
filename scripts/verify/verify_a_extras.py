# -*- coding: utf-8 -*-
"""SUT-A 借用附加动作 + 报表对账（会写库，跑完 restore）。

覆盖 interface 层没验过的四件事：
  1. 续借（BORROWED → 预计归还日期 +N 天，renew_count+1）
  2. 催还（逾期单 remind_count+1）
  3. 撤销（借用人自己撤销 SUBMITTED）
  4. 拒绝（负责人拒绝 SUBMITTED，带理由）
  5. 报表对账：/asset/reports/summary 的数字 vs 直接 SQL 统计

用法： .venv\\Scripts\\python.exe -B .local\verify_a_extras.py [--port 18092]
"""
import argparse
import json
import sys
import urllib.error
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path

import pymysql

ROOT = Path(r"D:\GP-WebAutoTest")
E = json.loads((ROOT / ".local" / "env.json").read_text(encoding="utf-8"))
CREDS = json.loads((ROOT / ".local" / "ruoyi-domain-runtime" / "credentials.json").read_text(encoding="utf-8"))
M = E["mysql"]
DB = "ry_asset_env_a"
PWD = CREDS["lab_manager01"]["password"]
RESULTS = []


def conn():
    return pymysql.connect(host=M["host"], port=M["port"], user=M["root_user"],
                           password=M["root_password"], database=DB,
                           charset="utf8mb4", autocommit=True)


def call(base, path, method="GET", payload=None, token=None):
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(base + path, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", "Bearer " + token)
    try:
        with urllib.request.urlopen(req, timeout=25) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", "ignore")
        try:
            return exc.code, json.loads(body)
        except Exception:
            return exc.code, {"raw": body[:200]}


def login(base, user):
    pwd = CREDS[user]["password"] if user in CREDS else PWD
    st, body = call(base, "/login", "POST", {"username": user, "password": pwd})
    return body.get("token")


def check(name, ok, detail=""):
    RESULTS.append((name, bool(ok), detail))
    print(f"  {'OK ' if ok else 'BAD'} {name:<32}{detail}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=18092)
    a = ap.parse_args()
    base = f"http://127.0.0.1:{a.port}"

    c = conn()
    cur = c.cursor()
    now = datetime.now()

    # 准备：借用人 student01(user 8)、负责人用设备所属实验室的 manager
    cur.execute("""SELECT d.device_id, d.asset_code, u.user_name, d.lab_id
                   FROM asset_device d
                   JOIN asset_lab l ON l.lab_id=d.lab_id AND l.del_flag='0'
                   JOIN sys_user u ON u.user_id=l.manager_user_id
                   WHERE d.device_status='IN_USE' AND d.del_flag='0' AND d.device_id>=523
                     AND NOT EXISTS (SELECT 1 FROM asset_loan x WHERE x.device_id=d.device_id AND x.del_flag='0'
                                     AND x.loan_status IN ('SUBMITTED','APPROVED','BORROWED','RETURN_PENDING'))
                   ORDER BY d.device_id DESC LIMIT 1""")
    dev, code, mgr_user, lab_id = cur.fetchone()
    print(f"测试设备 {code}（id={dev}），负责人 {mgr_user}\n")

    stu = login(base, "student01")
    mgr = login(base, mgr_user)
    if not stu or not mgr:
        print("登录失败")
        return 2

    stamp = datetime.now().strftime("%H%M%S")

    # ---------- 1. 续借：造一张 BORROWED 单，再续借
    cur.execute("""INSERT INTO asset_loan(loan_code, device_id, borrower_user_id, borrower_department_id, purpose,
                    borrow_time, expected_return_time, loan_status, approver_user_id, approve_time, approve_remark,
                    create_by, create_time, del_flag, renew_count, max_renew_times)
                   VALUES(%s,%s,8,101,%s,%s,%s,'BORROWED',5,NOW(),%s,'auto',NOW(),'0',0,3)""",
                (f"TST_RENEW_{stamp}", dev, f"EXTRA 续借 {stamp}",
                 now.strftime("%Y-%m-%d %H:%M:%S"), (now + timedelta(days=2)).strftime("%Y-%m-%d %H:%M:%S"),
                 "EXTRA 夹具"))
    loan_id = cur.lastrowid
    st, body = call(base, f"/asset/loan/{loan_id}/renew", "POST", {"days": 7, "renewRemark": "EXTRA 续借"},
                    token=stu)
    cur.execute("SELECT renew_count, expected_return_time FROM asset_loan WHERE loan_id=%s", (loan_id,))
    r = cur.fetchone()
    check("续借(借用人本人)", body.get("code") == 200 and r[0] == 1, f"code={body.get('code')} renew={r[0]} 新到期={r[1]}")

    # 超上限再续借应被拒（@RepeatSubmit 默认 5 秒窗口，所以每次要等过窗口才验得到业务守卫）
    import time as _t
    for _ in range(3):
        _t.sleep(6.0)
        call(base, f"/asset/loan/{loan_id}/renew", "POST", {"days": 7}, token=stu)
    _t.sleep(6.0)
    st, body = call(base, f"/asset/loan/{loan_id}/renew", "POST", {"days": 7}, token=stu)
    cur.execute("SELECT renew_count, max_renew_times FROM asset_loan WHERE loan_id=%s", (loan_id,))
    r = cur.fetchone()
    check("达到 max_renew_times 后被业务拒绝",
          body.get("code") != 200 and "重复提交" not in str(body.get("msg")),
          f"code={body.get('code')} {str(body.get('msg'))[:44]} renew={r[0]}/{r[1]}")

    # ---------- 2. 催还：把到期日改到过去，再催
    cur.execute("UPDATE asset_loan SET expected_return_time=%s WHERE loan_id=%s",
                ((now - timedelta(days=3)).strftime("%Y-%m-%d %H:%M:%S"), loan_id))
    st, body = call(base, f"/asset/loan/{loan_id}/remind", "POST", {}, token=mgr)
    cur.execute("SELECT remind_count FROM asset_loan WHERE loan_id=%s", (loan_id,))
    rc = cur.fetchone()[0]
    check("催还(负责人)", body.get("code") == 200 and rc >= 1, f"code={body.get('code')} remind={rc}")

    # 借用人自己催还应当没权限（remind 只给管理员角色）
    st, body = call(base, f"/asset/loan/{loan_id}/remind", "POST", {}, token=stu)
    check("借用人催还被拒（角色守卫）", body.get("code") != 200, f"code={body.get('code')} {str(body.get('msg'))[:36]}")

    # ---------- 3. 撤销：造 SUBMITTED 单，借用人自己撤销
    cur.execute("""INSERT INTO asset_loan(loan_code, device_id, borrower_user_id, borrower_department_id, purpose,
                    borrow_time, expected_return_time, loan_status, create_by, create_time, del_flag)
                   VALUES(%s,%s,8,101,%s,%s,%s,'SUBMITTED','auto',NOW(),'0')""",
                (f"TST_CANCEL_{stamp}", dev, f"EXTRA 撤销 {stamp}",
                 now.strftime("%Y-%m-%d %H:%M:%S"), (now + timedelta(days=5)).strftime("%Y-%m-%d %H:%M:%S")))
    cancel_id = cur.lastrowid
    st, body = call(base, f"/asset/loan/{cancel_id}/cancel", "POST", {}, token=stu)
    cur.execute("SELECT loan_status FROM asset_loan WHERE loan_id=%s", (cancel_id,))
    s = cur.fetchone()[0]
    check("撤销(借用人本人)", body.get("code") == 200 and s == "CANCELLED", f"code={body.get('code')} 状态={s}")

    # ---------- 4. 拒绝：造 SUBMITTED 单，负责人拒绝
    cur.execute("""INSERT INTO asset_loan(loan_code, device_id, borrower_user_id, borrower_department_id, purpose,
                    borrow_time, expected_return_time, loan_status, create_by, create_time, del_flag)
                   VALUES(%s,%s,8,101,%s,%s,%s,'SUBMITTED','auto',NOW(),'0')""",
                (f"TST_REJECT_{stamp}", dev, f"EXTRA 拒绝 {stamp}",
                 now.strftime("%Y-%m-%d %H:%M:%S"), (now + timedelta(days=5)).strftime("%Y-%m-%d %H:%M:%S")))
    rej_id = cur.lastrowid
    st, body = call(base, f"/asset/loan/{rej_id}/reject", "POST", {"approveRemark": "EXTRA 拒绝理由"}, token=mgr)
    cur.execute("SELECT loan_status, approve_remark FROM asset_loan WHERE loan_id=%s", (rej_id,))
    s, remark = cur.fetchone()
    check("拒绝(负责人)", body.get("code") == 200 and s == "REJECTED", f"code={body.get('code')} 状态={s} 意见={remark}")

    # 拒绝必须带理由（后端要求）
    cur.execute("""INSERT INTO asset_loan(loan_code, device_id, borrower_user_id, borrower_department_id, purpose,
                    borrow_time, expected_return_time, loan_status, create_by, create_time, del_flag)
                   VALUES(%s,%s,8,101,%s,%s,%s,'SUBMITTED','auto',NOW(),'0')""",
                (f"TST_REJECT2_{stamp}", dev, f"EXTRA 拒绝2 {stamp}",
                 now.strftime("%Y-%m-%d %H:%M:%S"), (now + timedelta(days=5)).strftime("%Y-%m-%d %H:%M:%S")))
    rej2 = cur.lastrowid
    st, body = call(base, f"/asset/loan/{rej2}/reject", "POST", {}, token=mgr)
    check("拒绝不带理由被拒", body.get("code") != 200, f"code={body.get('code')} {str(body.get('msg'))[:36]}")

    # ---------- 5. 报表对账（负责人视角，报表按 AssetScope 收窄到本实验室）
    print()
    cur.execute("SELECT lab_id FROM asset_lab WHERE manager_user_id=("
                "  SELECT user_id FROM sys_user WHERE user_name=%s) AND del_flag='0'", (mgr_user,))
    labs = [r[0] for r in cur.fetchall()]
    in_clause = ",".join(str(x) for x in labs) if labs else "-1"
    print(f"  负责人管理的实验室：{labs}")

    st, body = call(base, "/asset/reports/summary", token=mgr)
    data = body.get("data") or {}
    cur.execute(f"SELECT device_status, COUNT(*) FROM asset_device WHERE del_flag='0' "
                f"AND lab_id IN ({in_clause}) GROUP BY device_status")
    sql_status = dict(cur.fetchall())
    sql_total = sum(sql_status.values())
    print(f"  SQL 该范围设备状态：{sql_status}")

    rep_dev = data.get("devices") or {}
    check("报表 devices.total", rep_dev.get("total") == sql_total,
          f"报表={rep_dev.get('total')} SQL={sql_total}")
    for k in ("IN_USE", "IN_STOCK", "ON_LOAN", "SCRAPPED"):
        got = (rep_dev.get("byStatus") or {}).get(k)
        check(f"报表 devices.byStatus.{k}", got == sql_status.get(k, 0),
              f"报表={got} SQL={sql_status.get(k, 0)}")

    cur.execute(f"SELECT COUNT(*) FROM asset_loan WHERE del_flag='0' AND device_id IN "
                f"(SELECT device_id FROM asset_device WHERE lab_id IN ({in_clause}))")
    sql_loans = cur.fetchone()[0]
    check("报表 loans.total", (data.get("loans") or {}).get("total") == sql_loans,
          f"报表={(data.get('loans') or {}).get('total')} SQL={sql_loans}")

    cur.execute("SELECT COUNT(*) FROM asset_safety_issue s "
                "JOIN asset_device d ON d.device_id=s.device_id "
                f"WHERE s.status='OPEN' AND d.lab_id IN ({in_clause})")
    sql_issue = cur.fetchone()[0]
    check("报表 safety.openIssues", (data.get("safety") or {}).get("openIssues") == sql_issue,
          f"报表={(data.get('safety') or {}).get('openIssues')} SQL={sql_issue}")

    cur.close()
    c.close()
    bad = [r for r in RESULTS if not r[1]]
    print(f"\n===== {len(RESULTS) - len(bad)}/{len(RESULTS)} 通过 =====")
    for name, _, detail in bad:
        print(f"  FAIL {name} :: {detail}")
    return 0 if not bad else 1


if __name__ == "__main__":
    sys.exit(main())
