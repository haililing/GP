"""清理被测库里的「孤儿」领域数据：所有者（设备/计划/隐患/任务）已被删、记录还留着。

为什么需要它
- 夹具与种子都按前缀清数据，但服务端会用 UUID 改写业务编号（保养计划 `plan_code` 就是 `M<uuid>`），
  按前缀清不到；安全检查/隐患/照片三张表此前根本不在夹具清理范围内。结果是设备删了、记录留着，
  页面上显示成「设备 /」的孤儿行，而且每跑一轮回归还会继续增加。
- 夹具脚本已补上设备维度的清理；这个脚本负责一次性清存量，也留给以后运维复查。

用法
  python scripts/cleanup_orphan_domain_rows.py            # 只报告，不删
  python scripts/cleanup_orphan_domain_rows.py --apply    # 真删（含磁盘文件）
"""

import argparse
import json
import sys
from pathlib import Path

import pymysql

sys.stdout.reconfigure(encoding='utf-8', errors='replace')
ROOT = Path(__file__).resolve().parents[1]
CREDS = json.loads((ROOT / '.local/ruoyi-db-credentials.json').read_text(encoding='utf-8'))
DB = 'ry_asset_verify_20261122'
UPLOAD_ROOT = Path(r'D:\RuoYi-Vue\uploads')

# (标签, 统计/删除 SQL 的 WHERE 片段来自哪个子查询, 表名, 条件)
# 条件里的 `d` 是被引用的父表别名，见下方 ORPHAN_RULES
ORPHAN_RULES = [
    ('隐患照片（隐患已删）', 'asset_safety_issue_attachment', 'issue_id', 'asset_safety_issue', 'issue_id'),
    ('安全隐患（设备已删）', 'asset_safety_issue', 'device_id', 'asset_device', 'device_id'),
    ('安全检查（设备已删）', 'asset_safety_check', 'device_id', 'asset_device', 'device_id'),
    ('验收单（设备已删）', 'asset_device_acceptance', 'device_id', 'asset_device', 'device_id'),
    ('保养执行（计划已删）', 'asset_maintenance_execution', 'plan_id', 'asset_maintenance_plan', 'plan_id'),
    ('保养计划（设备已删）', 'asset_maintenance_plan', 'device_id', 'asset_device', 'device_id'),
    ('校准记录（计划已删）', 'asset_calibration_record', 'plan_id', 'asset_calibration_plan', 'plan_id'),
    ('校准计划（设备已删）', 'asset_calibration_plan', 'device_id', 'asset_device', 'device_id'),
    ('保管历史（设备已删）', 'asset_device_custody', 'device_id', 'asset_device', 'device_id'),
    ('技术档案（设备已删）', 'asset_device_document', 'device_id', 'asset_device', 'device_id'),
    ('预约（设备已删）', 'asset_device_reservation', 'device_id', 'asset_device', 'device_id'),
    ('调拨（设备已删）', 'asset_device_transfer', 'device_id', 'asset_device', 'device_id'),
    ('报废（设备已删）', 'asset_device_scrap', 'device_id', 'asset_device', 'device_id'),
    ('借用（设备已删）', 'asset_loan', 'device_id', 'asset_device', 'device_id'),
    ('交接（借用已删）', 'asset_loan_handover', 'loan_id', 'asset_loan', 'loan_id'),
    ('归还验收（借用已删）', 'asset_loan_return_inspection', 'loan_id', 'asset_loan', 'loan_id'),
    ('盘点差异（明细已删）', 'asset_inventory_discrepancy', 'item_id', 'asset_inventory_item', 'item_id'),
    ('盘点明细（任务已删）', 'asset_inventory_item', 'task_id', 'asset_inventory_task', 'task_id'),
]

FILE_RULES = [
    ('asset_safety_issue_attachment', 'storage_path'),
    ('asset_device_document', 'storage_path'),
]


def db():
    return pymysql.connect(host='127.0.0.1', port=3306, user=CREDS['user'], password=CREDS['password'],
                           database=DB, charset='utf8mb4', autocommit=True)


def orphan_where(child_key, parent_table, parent_key):
    return f"{child_key} IS NOT NULL AND {child_key} NOT IN (SELECT {parent_key} FROM {parent_table})"


def collect_files(conn, rules):
    """挑出孤儿记录引用的磁盘文件，返回 (相对路径, 是否物理存在)。"""
    found = []
    cur = conn.cursor()
    for table, column in FILE_RULES:
        rule = next((r for r in rules if r[1] == table), None)
        if rule is None:
            continue
        where = orphan_where(rule[2], rule[3], rule[4])
        cur.execute(f"SELECT {column} FROM {table} WHERE {where}")
        for (relative,) in cur.fetchall():
            if not relative:
                continue
            path = (UPLOAD_ROOT / relative).resolve()
            if str(path).startswith(str(UPLOAD_ROOT.resolve())):
                found.append((relative, path.is_file()))
    return found


def main():
    parser = argparse.ArgumentParser(description='清理孤儿领域数据')
    parser.add_argument('--apply', action='store_true', help='真的删除（默认只报告）')
    args = parser.parse_args()

    conn = db()
    cur = conn.cursor()
    report = []
    total = 0
    for label, table, child_key, parent_table, parent_key in ORPHAN_RULES:
        where = orphan_where(child_key, parent_table, parent_key)
        cur.execute(f"SELECT COUNT(*) FROM {table} WHERE {where}")
        count = cur.fetchone()[0]
        report.append({'label': label, 'table': table, 'orphans': count})
        total += count

    files = collect_files(conn, ORPHAN_RULES)
    present = [rel for rel, exists in files if exists]

    print(json.dumps({'mode': 'apply' if args.apply else 'dry-run',
                      'orphan_rows': total,
                      'tables': [r for r in report if r['orphans']],
                      'orphan_files': {'referenced': len(files), 'on_disk': len(present),
                                       'samples': present[:5]}},
                     ensure_ascii=False, indent=2))

    if not args.apply:
        print('未做任何修改；加 --apply 执行删除。')
        conn.close()
        return 0

    # 先删文件：DROP/DELETE 之后就拿不到 storage_path 了
    removed_files = 0
    for relative, exists in files:
        if not exists:
            continue
        path = (UPLOAD_ROOT / relative).resolve()
        try:
            path.unlink()
            removed_files += 1
            parent = path.parent
            if parent.is_dir() and not any(parent.iterdir()):
                parent.rmdir()
        except OSError as exc:
            print(f'文件删除失败 {relative}: {exc}', file=sys.stderr)

    deleted = {}
    # 删父行会让子行变成新的孤儿（删计划后执行记录才变孤儿），所以多扫几轮直到稳定
    for _ in range(3):
        changed = 0
        for label, table, child_key, parent_table, parent_key in ORPHAN_RULES:
            where = orphan_where(child_key, parent_table, parent_key)
            cur.execute(f"DELETE FROM {table} WHERE {where}")
            if cur.rowcount:
                deleted[table] = deleted.get(table, 0) + cur.rowcount
                changed += cur.rowcount
        if not changed:
            break
    conn.close()

    remaining = 0
    conn = db()
    cur = conn.cursor()
    for label, table, child_key, parent_table, parent_key in ORPHAN_RULES:
        where = orphan_where(child_key, parent_table, parent_key)
        cur.execute(f"SELECT COUNT(*) FROM {table} WHERE {where}")
        remaining += cur.fetchone()[0]
    conn.close()

    print(json.dumps({'deleted': deleted, 'files_removed': removed_files, 'orphans_after': remaining},
                     ensure_ascii=False, indent=2))
    return 0 if remaining == 0 else 1


if __name__ == '__main__':
    sys.exit(main())
