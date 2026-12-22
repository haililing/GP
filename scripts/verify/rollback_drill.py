"""迁移回滚演练：在隔离库里重放「回滚 → 重新应用」，验证 016/017/018/021/022 可回退。

做法
- 把统一验证库整表克隆成 `ry_asset_drill_<时间戳>`（CREATE TABLE LIKE + INSERT ... SELECT，RuoYi 表之间没有外键，顺序无关）。
- 在克隆库上按依赖倒序执行回滚脚本：022 → 017 → 016 → 021 → 018；逐条断言结构/数据/菜单/授权的变化。
- 再按正序重新应用：016 → 017 → 018 → 021 → 022，断言恢复。
- 最后删掉克隆库；源库一个字节都不动。

用法
  python scripts/verify/rollback_drill.py                # 全部演练
  python scripts/verify/rollback_drill.py --keep         # 演练后保留克隆库（排障用）
"""

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pymysql

sys.stdout.reconfigure(encoding='utf-8', errors='replace')
ROOT = Path(__file__).resolve().parents[2]
CREDS = json.loads((ROOT / '.local/ruoyi-db-credentials.json').read_text(encoding='utf-8'))
SOURCE_DB = 'ry_asset_verify_20261122'
MYSQL = r'C:\Program Files\MySQL\MySQL Server 8.0\bin\mysql.exe'
SQL_DIR = Path(r'D:\RuoYi-Vue\sql\domain')

# 回滚顺序（依赖倒序）与重新应用顺序（正序）
ROLLBACK_ORDER = ['022', '017', '016', '021', '018']
APPLY_ORDER = ['016', '017', '018', '021', '022']

FILES = {
    '016': ('016_inventory_discrepancy.sql', '016_inventory_discrepancy_rollback.sql'),
    '017': ('017_discrepancy_approval.sql', '017_discrepancy_approval_rollback.sql'),
    '018': ('018_permission_align.sql', '018_permission_align_rollback.sql'),
    '021': ('021_asset_reminder_job.sql', '021_asset_reminder_job_rollback.sql'),
    '022': ('022_acceptance_arrival.sql', '022_acceptance_arrival_rollback.sql'),
}


def connect(database=None):
    return pymysql.connect(host='127.0.0.1', port=3306, user=CREDS['user'], password=CREDS['password'],
                           database=database, charset='utf8mb4', autocommit=True)


def run_sql_file(path, database):
    env = dict(os.environ)
    env['MYSQL_PWD'] = CREDS['password']
    cmd = [MYSQL, f'--user={CREDS["user"]}', '--host=127.0.0.1', '--port=3306',
           '--default-character-set=utf8mb4', database]
    completed = subprocess.run(cmd, input=Path(path).read_text(encoding='utf-8'), capture_output=True,
                               env=env, text=True, encoding='utf-8', errors='replace')
    return completed.returncode, (completed.stdout + completed.stderr).strip()[:400]


def clone_database(target):
    with connect() as conn:
        cur = conn.cursor()
        cur.execute(f'DROP DATABASE IF EXISTS `{target}`')
        cur.execute(f'CREATE DATABASE `{target}` CHARACTER SET utf8mb4 COLLATE utf8mb4_general_ci')
        cur.execute('SELECT TABLE_NAME FROM information_schema.TABLES WHERE TABLE_SCHEMA=%s '
                    "AND TABLE_TYPE='BASE TABLE' ORDER BY TABLE_NAME", (SOURCE_DB,))
        tables = [row[0] for row in cur.fetchall()]
        for table in tables:
            cur.execute(f'CREATE TABLE `{target}`.`{table}` LIKE `{SOURCE_DB}`.`{table}`')
            cur.execute(f'INSERT INTO `{target}`.`{table}` SELECT * FROM `{SOURCE_DB}`.`{table}`')
    return tables


def scalar(conn, sql, args=None):
    with conn.cursor() as cur:
        if args:
            cur.execute(sql, args)
        else:
            cur.execute(sql)          # 不带参数时别走 % 格式化，SQL 里可能有 LIKE 'x\_%'
        return cur.fetchone()[0]


def columns(conn, table):
    return {row[0] for row in _query(conn, 'SELECT COLUMN_NAME FROM information_schema.COLUMNS '
                                          'WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME=%s', (table,))}


def _query(conn, sql, args=()):
    with conn.cursor() as cur:
        if args:
            cur.execute(sql, args)
        else:
            cur.execute(sql)
        return cur.fetchall()


def snapshot(conn):
    return {
        'asset_tables': scalar(conn, "SELECT COUNT(*) FROM information_schema.TABLES WHERE TABLE_SCHEMA=DATABASE() "
                                     "AND TABLE_NAME LIKE 'asset\\_%'"),
        'asset_devices': scalar(conn, 'SELECT COUNT(*) FROM asset_device'),
        'loans': scalar(conn, 'SELECT COUNT(*) FROM asset_loan'),
        'menus': scalar(conn, 'SELECT COUNT(*) FROM sys_menu'),
        'role_menus': scalar(conn, 'SELECT COUNT(*) FROM sys_role_menu'),
        'jobs': scalar(conn, 'SELECT COUNT(*) FROM sys_job'),
        'acceptance_rows': scalar(conn, 'SELECT COUNT(*) FROM asset_device_acceptance'),
    }


def drill(target):
    conn = connect(target)
    steps = []
    base = snapshot(conn)
    steps.append({'step': '克隆库基线', **base,
                  'menu_3005': scalar(conn, 'SELECT COUNT(*) FROM sys_menu WHERE menu_id=3005'),
                  'menu_3007': scalar(conn, 'SELECT COUNT(*) FROM sys_menu WHERE menu_id=3007'),
                  'job_21': scalar(conn, 'SELECT COUNT(*) FROM sys_job WHERE job_id=21'),
                  'dead_grants': scalar(conn, """
                      SELECT COUNT(*) FROM sys_role_menu rm JOIN sys_role r ON r.role_id=rm.role_id
                      JOIN sys_menu m ON m.menu_id=rm.menu_id
                      WHERE (r.role_key='lab_manager' AND m.perms='asset:device:scrap:approve')
                         OR (r.role_key='technician' AND m.perms IN ('asset:calibration:add','asset:inventory:add',
                            'asset:maintenance:plan:add','asset:safety:close'))"""),
                  'discrepancy_table': scalar(conn, "SELECT COUNT(*) FROM information_schema.TABLES "
                                                    "WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME='asset_inventory_discrepancy'")})
    assert steps[0]['menu_3005'] == 1 and steps[0]['menu_3007'] == 1, '基线缺少 016/017 菜单，前置条件不成立'
    assert steps[0]['job_21'] == 1, '基线缺少 021 定时任务'
    assert steps[0]['dead_grants'] == 0, '基线仍有 018 该清掉的死授权'

    rollbacks = {}
    for key in ROLLBACK_ORDER:
        code, out = run_sql_file(SQL_DIR / FILES[key][1], target)
        rollbacks[key] = {'exit': code, 'out': out}
        assert code == 0, f'回滚 {key} 失败：{out}'

    after_rollback = {
        'discrepancy_table': scalar(conn, "SELECT COUNT(*) FROM information_schema.TABLES "
                                          "WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME='asset_inventory_discrepancy'"),
        'menu_3005': scalar(conn, 'SELECT COUNT(*) FROM sys_menu WHERE menu_id=3005'),
        'menu_3007': scalar(conn, 'SELECT COUNT(*) FROM sys_menu WHERE menu_id=3007'),
        'job_21': scalar(conn, 'SELECT COUNT(*) FROM sys_job WHERE job_id=21'),
        'acceptance_columns': sorted(columns(conn, 'asset_device_acceptance')),
        'acceptance_rows': scalar(conn, 'SELECT COUNT(*) FROM asset_device_acceptance'),
        'dead_grants': scalar(conn, """
            SELECT COUNT(*) FROM sys_role_menu rm JOIN sys_role r ON r.role_id=rm.role_id
            JOIN sys_menu m ON m.menu_id=rm.menu_id
            WHERE (r.role_key='lab_manager' AND m.perms='asset:device:scrap:approve')
               OR (r.role_key='technician' AND m.perms IN ('asset:calibration:add','asset:inventory:add',
                  'asset:maintenance:plan:add','asset:safety:close'))"""),
        'devices_kept': scalar(conn, 'SELECT COUNT(*) FROM asset_device'),
        'loans_kept': scalar(conn, 'SELECT COUNT(*) FROM asset_loan'),
    }
    steps.append({'step': '执行 022→017→016→021→018 回滚', 'rollbacks': rollbacks, **after_rollback})

    checks_rollback = {
        '016 差异表已删': after_rollback['discrepancy_table'] == 0,
        '016/017 菜单已删': after_rollback['menu_3005'] == 0 and after_rollback['menu_3007'] == 0,
        '021 定时任务已删': after_rollback['job_21'] == 0,
        '022 编目字段已删': 'asset_code' not in after_rollback['acceptance_columns']
                            and 'manufacturer' not in after_rollback['acceptance_columns'],
        '018 死授权已恢复 5 条': after_rollback['dead_grants'] == 5,
        '设备与借用未受影响': (after_rollback['devices_kept'], after_rollback['loans_kept']) ==
                              (base['asset_devices'], base['loans']),
    }

    for key in APPLY_ORDER:
        code, out = run_sql_file(SQL_DIR / FILES[key][0], target)
        assert code == 0, f'重新应用 {key} 失败：{out}'

    reapply = {
        'discrepancy_table': scalar(conn, "SELECT COUNT(*) FROM information_schema.TABLES "
                                          "WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME='asset_inventory_discrepancy'"),
        'menu_3005': scalar(conn, 'SELECT COUNT(*) FROM sys_menu WHERE menu_id=3005'),
        'menu_3007': scalar(conn, 'SELECT COUNT(*) FROM sys_menu WHERE menu_id=3007'),
        'job_21': scalar(conn, 'SELECT COUNT(*) FROM sys_job WHERE job_id=21'),
        'acceptance_columns': sorted(columns(conn, 'asset_device_acceptance')),
        'dead_grants': scalar(conn, """
            SELECT COUNT(*) FROM sys_role_menu rm JOIN sys_role r ON r.role_id=rm.role_id
            JOIN sys_menu m ON m.menu_id=rm.menu_id
            WHERE (r.role_key='lab_manager' AND m.perms='asset:device:scrap:approve')
               OR (r.role_key='technician' AND m.perms IN ('asset:calibration:add','asset:inventory:add',
                  'asset:maintenance:plan:add','asset:safety:close'))"""),
        'devices_kept': scalar(conn, 'SELECT COUNT(*) FROM asset_device'),
        'loans_kept': scalar(conn, 'SELECT COUNT(*) FROM asset_loan'),
    }
    steps.append({'step': '重新应用 016→017→018→021→022', **reapply})

    checks_reapply = {
        '016 差异表已重建': reapply['discrepancy_table'] == 1,
        '016/017 菜单已恢复': reapply['menu_3005'] == 1 and reapply['menu_3007'] == 1,
        '021 定时任务已恢复': reapply['job_21'] == 1,
        '022 编目字段已恢复': 'asset_code' in reapply['acceptance_columns']
                              and 'manufacturer' in reapply['acceptance_columns'],
        '018 死授权再次清空': reapply['dead_grants'] == 0,
        '设备与借用仍然不变': (reapply['devices_kept'], reapply['loans_kept']) ==
                              (base['asset_devices'], base['loans']),
    }
    conn.close()
    return steps, checks_rollback, checks_reapply


def main():
    parser = argparse.ArgumentParser(description='016/017/018/021/022 回滚演练（隔离库）')
    parser.add_argument('--keep', action='store_true', help='保留克隆库')
    args = parser.parse_args()

    target = f'ry_asset_drill_{time.strftime("%Y%m%d%H%M%S")}'
    tables = clone_database(target)
    try:
        steps, checks_rollback, checks_reapply = drill(target)
    finally:
        # 演练失败也要把克隆库删掉，否则下次跑会留下孤立库
        if not args.keep:
            with connect() as conn:
                with conn.cursor() as cur:
                    cur.execute(f'DROP DATABASE IF EXISTS `{target}`')

    source = connect(SOURCE_DB)
    source_snapshot = snapshot(source)
    source.close()

    passed = all(checks_rollback.values()) and all(checks_reapply.values())
    result = {
        'drill_db': target,
        'cloned_tables': len(tables),
        'checks_rollback': checks_rollback,
        'checks_reapply': checks_reapply,
        'source_untouched': source_snapshot,
        'passed': passed,
        'dropped': not args.keep,
    }
    print(json.dumps({'steps': steps, 'result': result}, ensure_ascii=False, indent=2))
    return 0 if passed else 1


if __name__ == '__main__':
    sys.exit(main())
