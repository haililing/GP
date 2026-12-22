# -*- coding: utf-8 -*-
"""给 119「教师提交维修报修」补上"故障级别"必填项。

平台侧数据修正：新建报修表单 rules 里 deviceId / faultLevel / faultDescription 三条都必填，
119 只填了设备和描述，提交被拦在对话框里（表现为下一步点查询超时）。补一步 SELECT（label='低'）。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pymysql

ROOT = Path(__file__).resolve().parents[2]
PROJECT = 18
CASE_NAME = "034·写链路·教师提交维修报修"
PAGE_KEY = "ph1.maintenance_action_fresh"


def main() -> int:
    env = json.loads((ROOT / ".local" / "env.json").read_text(encoding="utf-8"))
    conn = pymysql.connect(host=env["mysql"]["host"], port=env["mysql"]["port"],
                           user=env["mysql"]["root_user"], password=env["mysql"]["root_password"],
                           database="gp_webautotest", charset="utf8mb4",
                           cursorclass=pymysql.cursors.DictCursor, autocommit=True)
    cur = conn.cursor()

    cur.execute("select id from page where project_id=%s and page_key=%s", (PROJECT, PAGE_KEY))
    page_id = cur.fetchone()["id"]

    name = "维修故障级别"
    cur.execute("select id from element where page_id=%s and name=%s", (page_id, name))
    row = cur.fetchone()
    if row:
        element_id = row["id"]
        cur.execute("update element set control_type='element_select', locator_type='css', locator_value=%s, "
                    "allowed_actions=%s, enabled=1 where id=%s",
                    ('[data-testid="maintenance-create-fault-level"]', json.dumps(["SELECT", "WAIT"]), element_id))
        print(f"~ 元素 {name} -> {element_id}")
    else:
        cur.execute("insert into element (project_id, page_id, name, purpose, control_type, locator_type, "
                    "locator_value, allowed_actions, input_constraints, `sensitive`, required, enabled, created_at) "
                    "values (%s,%s,%s,%s,'element_select','css',%s,%s,'{}',0,1,1,now())",
                    (PROJECT, page_id, name, f"A 区元素：{name}",
                     '[data-testid="maintenance-create-fault-level"]', json.dumps(["SELECT", "WAIT"])))
        element_id = cur.lastrowid
        print(f"+ 元素 {name} -> {element_id}")

    cur.execute("select id from test_case where project_id=%s and name=%s", (PROJECT, CASE_NAME))
    case_id = cur.fetchone()["id"]
    cur.execute("select step_no, element_id, keyword_code from test_case_step where case_id=%s order by step_no",
                (case_id,))
    steps = cur.fetchall()
    if any(s["element_id"] == element_id for s in steps):
        print("已有故障级别选择，无需改动")
    else:
        submit_step = next(s["step_no"] for s in steps
                           if s["element_id"] == 862 and s["keyword_code"] == "CLICK")
        cur.execute("update test_case_step set step_no = step_no + 1 where case_id=%s and step_no >= %s "
                    "order by step_no desc", (case_id, submit_step))
        cur.execute("insert into test_case_step (case_id, step_no, keyword_code, element_id, params, enabled, "
                    "created_at) values (%s,%s,'SELECT',%s,%s,1,now())",
                    (case_id, submit_step, element_id, json.dumps({"by": "label", "option": "低"}, ensure_ascii=False)))
        print(f"已在第 {submit_step} 步插入 SELECT 故障级别=低，提交步骤后移")

    cur.execute("select step_no, keyword_code, element_id, params from test_case_step where case_id=%s "
                "order by step_no", (case_id,))
    print("\n现步骤：")
    for s in cur.fetchall():
        print("  ", s)
    cur.close()
    conn.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
