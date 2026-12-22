# -*- coding: utf-8 -*-
"""验「资产到期提醒」能否被 Quartz 自然触发（正确姿势：走 /monitor/job 接口改 cron）。

为什么不能直接 UPDATE sys_job：cron 只在 SysJobServiceImpl.init()（启动时）与
updateJob()（走接口）时注册到 Quartz，直接改库不会重新调度 —— 那样测出来的"没触发"
是测试方法的问题，不是调度器的问题。

用法： .venv\\Scripts\\python.exe -B .local\\probe_a_scheduled_job2.py [--wait 130]
"""
import argparse
import json
import time
from pathlib import Path

import pymysql
import requests

ROOT = Path(r"D:\GP-WebAutoTest")
E = json.loads((ROOT / ".local" / "env.json").read_text(encoding="utf-8"))
CREDS = json.loads((ROOT / ".local" / "ruoyi-domain-runtime" / "credentials.json").read_text(encoding="utf-8"))
M = E["mysql"]
DB = "ry_asset_env_a"
BASE = "http://127.0.0.1:18092"
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append((name, bool(ok), detail))
    print(f"  {'OK ' if ok else 'BAD'} {name:<40}{detail}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--wait", type=int, default=130)
    a = ap.parse_args()

    u = CREDS["admin"]
    s = requests.Session()
    tok = s.post(BASE + "/login", json={"username": u["userName"], "password": u["password"]},
                 timeout=20).json().get("token")
    s.headers.update({"Authorization": "Bearer " + tok})

    c = pymysql.connect(host=M["host"], port=M["port"], user=M["root_user"],
                        password=M["root_password"], database=DB, charset="utf8mb4", autocommit=True)
    cur = c.cursor()
    cur.execute("SELECT job_id, job_name, cron_expression, status, invoke_target FROM sys_job")
    job_id, job_name, old_cron, status, target = cur.fetchone()
    print(f"任务 {job_id} {job_name} cron={old_cron} status={status} target={target}")

    def log_count():
        cur.execute("SELECT COUNT(*) FROM sys_job_log WHERE job_name=%s", (job_name,))
        return cur.fetchone()[0]

    def notice_count():
        cur.execute("SELECT COUNT(*) FROM sys_notice")
        return cur.fetchone()[0]

    before_log, before_notice = log_count(), notice_count()
    print(f"改造前：job_log {before_log} 条，sys_notice {before_notice} 条")

    body = s.get(f"{BASE}/monitor/job/{job_id}", timeout=20).json().get("data") or {}
    if not body:
        print("拿不到任务详情")
        return 2

    try:
        # 走接口改 cron（会触发 Quartz 重新调度）
        body["cronExpression"] = "0 0/1 * * * ?"
        r = s.put(f"{BASE}/monitor/job", json=body, timeout=20).json()
        check("接口改 cron 为每分钟", r.get("code") == 200, f"code={r.get('code')} {str(r.get('msg'))[:30]}")

        print(f"等待 {a.wait} 秒看调度器是否自己跑…")
        time.sleep(a.wait)

        after_log = log_count()
        check("Quartz 自然触发了任务", after_log > before_log, f"job_log {before_log} -> {after_log}")

        cur.execute("SELECT job_log_id, status, job_message, create_time FROM sys_job_log "
                    "WHERE job_name=%s ORDER BY job_log_id DESC LIMIT 2", (job_name,))
        for r in cur.fetchall():
            print(f"     log id={r[0]} status={r[1]} {str(r[2])[:46]} at={r[3]}")

        after_notice = notice_count()
        check("任务写出了系统通知", after_notice > before_notice,
              f"sys_notice {before_notice} -> {after_notice}")
        if after_notice > before_notice:
            cur.execute("SELECT notice_title, LEFT(notice_content, 90), create_by FROM sys_notice "
                        "ORDER BY notice_id DESC LIMIT 1")
            print(f"     最新公告：{cur.fetchone()}")
    finally:
        body2 = s.get(f"{BASE}/monitor/job/{job_id}", timeout=20).json().get("data") or {}
        body2["cronExpression"] = old_cron
        r = s.put(f"{BASE}/monitor/job", json=body2, timeout=20).json()
        cur.execute("SELECT cron_expression FROM sys_job WHERE job_id=%s", (job_id,))
        now_cron = cur.fetchone()[0]
        print(f"\n恢复 cron：接口 code={r.get('code')}，库里现在是 {now_cron}"
              + ("" if now_cron == old_cron else "  << 恢复失败！"))
        cur.close()
        c.close()

    bad = [r for r in RESULTS if not r[1]]
    print(f"\n===== {len(RESULTS) - len(bad)}/{len(RESULTS)} 通过 =====")
    for name, _, detail in bad:
        print(f"  FAIL {name} :: {detail}")
    return 0 if not bad else 1


if __name__ == "__main__":
    raise SystemExit(main())
