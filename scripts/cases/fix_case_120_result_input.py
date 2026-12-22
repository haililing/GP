# -*- coding: utf-8 -*-
"""给 120 补上"处理结果"必填项。

平台侧数据修正：maintenance/order 的 actionRules 里 handlingResult 是必填（actionKind='start' 时
表单里有该输入），而 120 只点了提交没填，后端校验会挡下，断言永远等不到"处理中"。
121 早就填了，120 是照着漏的。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pymysql

ROOT = Path(__file__).resolve().parents[2]


def main() -> int:
    env = json.loads((ROOT / ".local" / "env.json").read_text(encoding="utf-8"))
    conn = pymysql.connect(host=env["mysql"]["host"], port=env["mysql"]["port"],
                           user=env["mysql"]["root_user"], password=env["mysql"]["root_password"],
                           database="gp_webautotest", charset="utf8mb4",
                           cursorclass=pymysql.cursors.DictCursor, autocommit=True)
    cur = conn.cursor()

    cur.execute("select id from test_case where project_id=18 and name='034·写链路·维修人员开始维修'")
    case_id = cur.fetchone()["id"]
    cur.execute("""select id, name from element where project_id=18 and name='维修处理结果'""")
    row = cur.fetchone()
    if not row:
        raise SystemExit("找不到元素 维修处理结果")
    result_element = row["id"]

    cur.execute("select step_no, keyword_code, element_id, params from test_case_step "
                "where case_id=%s order by step_no", (case_id,))
    steps = cur.fetchall()
    print("原步骤：")
    for s in steps:
        print("  ", s)

    # 在"维修动作提交"之前插入一步 INPUT 处理结果；已有则跳过
    if any(s["element_id"] == result_element for s in steps):
        print("已有处理结果输入，无需改动")
    else:
        # 8 号步骤腾位：把 8 之后的步骤整体后移一位，再插入新的 8
        # 步骤号有 (case_id, step_no) 唯一键：逐行 +1 必须从后往前，否则中途撞键
        cur.execute("update test_case_step set step_no = step_no + 1 "
                    "where case_id=%s and step_no >= 8 order by step_no desc",
                    (case_id,))
        cur.execute("insert into test_case_step (case_id, step_no, keyword_code, element_id, params, "
                    "enabled, created_at) values (%s, 8, 'INPUT', %s, %s, 1, now())",
                    (case_id, result_element,
                     json.dumps({"value": "PH2 用例：已更换电源模块，设备恢复"}, ensure_ascii=False)))
        print(f"已插入第 8 步 INPUT 处理结果（元素 {result_element}），原 8 号起后移")

    cur.execute("select step_no, keyword_code, element_id, params from test_case_step "
                "where case_id=%s order by step_no", (case_id,))
    print("\n现步骤：")
    for s in cur.fetchall():
        print("  ", s)
    cur.close()
    conn.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
