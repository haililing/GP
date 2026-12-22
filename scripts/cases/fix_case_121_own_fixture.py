# -*- coding: utf-8 -*-
"""把 121「设备管理员开始维修」改为操作自有夹具 PH2_DEV_ADMIN。

原因：开始维修按钮只在 maintenanceStatus='PENDING' 时出现。120 把 PH2_DEV_REPAIR 的工单改成
PROCESSING 之后，121 再点同一行必然找不到按钮——这不是权限问题，是两条用例共用了一张单。
现在 121 用 PH2_DEV_ADMIN（037 种子里带一张 PENDING 工单），120 保持 119→120 的报修链路。

幂等：元素按名判重，步骤按 case_id + step_no 更新。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pymysql

ROOT = Path(__file__).resolve().parents[2]
PROJECT = 18
PAGE_KEY = "ph1.maintenance_action_fresh"
CASE_NAME = "034·写链路·设备管理员开始维修"

NEW_ELEMENTS = [
    ("PH2维修行B", "xpath",
     '(//*[@data-testid="maintenance-table"]//tbody/tr[contains(., "PH2_DEV_ADMIN")])[1]',
     ["WAIT", "ASSERT"]),
    ("PH2开始维修按钮B", "xpath",
     '(//*[@data-testid="maintenance-table"]//tbody/tr[contains(., "PH2_DEV_ADMIN")]'
     '//*[@data-testid="maintenance-start"])[1]',
     ["CLICK", "WAIT"]),
]


def main() -> int:
    env = json.loads((ROOT / ".local" / "env.json").read_text(encoding="utf-8"))
    conn = pymysql.connect(host=env["mysql"]["host"], port=env["mysql"]["port"],
                           user=env["mysql"]["root_user"], password=env["mysql"]["root_password"],
                           database="gp_webautotest", charset="utf8mb4",
                           cursorclass=pymysql.cursors.DictCursor, autocommit=True)
    cur = conn.cursor()

    cur.execute("select id from page where project_id=%s and page_key=%s", (PROJECT, PAGE_KEY))
    page_id = cur.fetchone()["id"]

    ids: dict[str, int] = {}
    for name, kind, value, actions in NEW_ELEMENTS:
        cur.execute("select id from element where page_id=%s and name=%s", (page_id, name))
        row = cur.fetchone()
        if row:
            cur.execute("update element set locator_type=%s, locator_value=%s, allowed_actions=%s, "
                        "control_type=%s, enabled=1 where id=%s",
                        (kind, value, json.dumps(actions),
                         "button" if "CLICK" in actions else "text", row["id"]))
            ids[name] = row["id"]
            print(f"~ 元素 {name} -> {row['id']}")
        else:
            cur.execute("insert into element (project_id, page_id, name, purpose, control_type, "
                        "locator_type, locator_value, allowed_actions, input_constraints, "
                        "`sensitive`, required, enabled, created_at) "
                        "values (%s,%s,%s,%s,%s,%s,%s,%s,'{}',0,0,1,now())",
                        (PROJECT, page_id, name, f"A 区元素：{name}",
                         "button" if "CLICK" in actions else "text", kind, value,
                         json.dumps(actions)))
            ids[name] = cur.lastrowid
            print(f"+ 元素 {name} -> {cur.lastrowid}")

    cur.execute("select id from test_case where project_id=%s and name=%s", (PROJECT, CASE_NAME))
    case_id = cur.fetchone()["id"]

    # 步骤 4：筛选值改成 PH2_DEV_ADMIN；步骤 6/7/10：换到新元素
    cur.execute("update test_case_step set params=%s where case_id=%s and step_no=4",
                (json.dumps({"value": "PH2_DEV_ADMIN"}, ensure_ascii=False), case_id))
    for step_no, element_name in ((6, "PH2维修行B"), (7, "PH2开始维修按钮B"), (10, "PH2维修行B")):
        cur.execute("update test_case_step set element_id=%s where case_id=%s and step_no=%s",
                    (ids[element_name], case_id, step_no))

    cur.execute("""select step_no, keyword_code, element_id, params from test_case_step
                   where case_id=%s order by step_no""", (case_id,))
    print(f"\n用例 {case_id} 现在的步骤：")
    for row in cur.fetchall():
        print("  ", row)
    cur.close()
    conn.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
