# -*- coding: utf-8 -*-
"""把 A 区（项目 17/18）里"只断言可见"的步骤换成精确断言。

三条替换：
  角色标题 visible  → text_matches ^(管理工作台|我的工作台|待办与快捷入口)$   （源码里就这三个取值）
  刷新按钮 visible  → text_equals 刷新统计                                  （按钮文案）
  设备总数 visible  → number_between 1..5000                               （项目 17 早已如此，18 补齐）

hidden 那三条（无新增设备入口 / 无借用审批入口）保留：权限边界用"不出现"表达是对的。
"""
import json
import sys

sys.path.insert(0, r"D:\GP-WebAutoTest")
from scripts.env import env_common as ec

UPGRADES = [
    # (case_id, step_no, 新 params)
    (87, 4, {"kind": "text_matches", "pattern": "^(管理工作台|我的工作台|待办与快捷入口)$"}),
    (87, 6, {"kind": "text_equals", "expected": "刷新统计"}),
    (107, 4, {"kind": "text_matches", "pattern": "^(管理工作台|我的工作台|待办与快捷入口)$"}),
    (107, 5, {"kind": "number_between", "min": 1, "max": 5000}),
    (107, 6, {"kind": "text_equals", "expected": "刷新统计"}),
]

conn = ec.connect("gp_webautotest", ec.load_config())
cur = conn.cursor()
for case_id, step_no, params in UPGRADES:
    cur.execute("select params from test_case_step where case_id=%s and step_no=%s", (case_id, step_no))
    row = cur.fetchone()
    if not row:
        print(f"  跳过 用例{case_id} #{step_no}（不存在）")
        continue
    before = row[0]
    cur.execute("update test_case_step set params=%s where case_id=%s and step_no=%s",
                (json.dumps(params, ensure_ascii=False), case_id, step_no))
    print(f"  用例{case_id} #{step_no}: {before} -> {json.dumps(params, ensure_ascii=False)}")
conn.commit()

cur.execute("""select count(*) from test_case_step s join test_case c on c.id = s.case_id
               where c.enabled = 1 and s.keyword_code='ASSERT'
                 and json_extract(s.params,'$.kind') in ('visible','hidden')""")
print("\n剩余纯可见性断言:", cur.fetchone()[0], "（全部是权限边界的 hidden，属正确表达）")
cur.close()
conn.close()
