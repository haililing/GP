"""扫描 / 清理上传目录里的孤儿文件：数据库里没有任何记录引用的文件。

为什么需要
- 记录删了、文件还在：`DELETE` / `DROP TABLE` 都带不走磁盘文件，回滚演练与手工清库尤其容易留。
  2026-11-24 实测 `uploads/asset` 里有 3 个 125 字节的 PDF，对应的档案记录早已不存在。
- 夹具与种子只按自己的前缀/设备清文件，管不到「别人删了记录、没删文件」这种漂移。

用法
  python scripts/scan_orphan_files.py            # 只报告（不删）
  python scripts/scan_orphan_files.py --apply    # 删除孤儿文件与空目录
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
# 被测系统的上传根目录（prepare_ruoyi_verification_db.py 把 ruoyi.profile 指到这里）
UPLOAD_ROOT = Path(r'D:\RuoYi-Vue\uploads')
# 会引用磁盘文件的表：技术档案、隐患现场照片
REF_TABLES = (('asset_device_document', 'storage_path'), ('asset_safety_issue_attachment', 'storage_path'))


def connect():
    return pymysql.connect(host='127.0.0.1', port=3306, user=CREDS['user'], password=CREDS['password'],
                           database=DB, charset='utf8mb4', autocommit=True)


def normalize(relative):
    return str(relative or '').replace('\\', '/').strip('/').lower()


def referenced_paths(conn):
    refs = set()
    cur = conn.cursor()
    for table, column in REF_TABLES:
        cur.execute(f"select {column} from {table} where {column} is not null and {column} <> ''")
        for (value,) in cur.fetchall():
            refs.add(normalize(value))
    return refs


def scan(conn):
    """返回 (孤儿文件路径列表, 字节数)。软删除的记录仍算引用，避免误删刚软删的行。"""
    root = UPLOAD_ROOT.resolve()
    refs = referenced_paths(conn)
    orphans = []
    total = 0
    if not root.is_dir():
        return orphans, total
    for path in sorted(root.rglob('*')):
        if not path.is_file():
            continue
        relative = normalize(path.resolve().relative_to(root).as_posix())
        if relative not in refs:
            orphans.append(path)
            total += path.stat().st_size
    return orphans, total


def delete(orphans):
    root = UPLOAD_ROOT.resolve()
    removed = 0
    parents = set()
    for path in orphans:
        try:
            if path.is_file():
                path.unlink()
                removed += 1
            parents.add(path.parent)
        except OSError as exc:
            print(f'删除失败 {path}: {exc}', file=sys.stderr)
    for folder in sorted(parents, key=lambda item: len(item.parts), reverse=True):
        try:
            if folder.is_dir() and folder != root and not any(folder.iterdir()):
                folder.rmdir()
        except OSError:
            pass
    return removed


def sweep_orphan_files(conn=None, apply=True):
    """给夹具/运维复用的入口；apply=False 只统计。"""
    own_conn = conn is None
    if own_conn:
        conn = connect()
    try:
        orphans, total = scan(conn)
        removed = delete(orphans) if apply else 0
    finally:
        if own_conn:
            conn.close()
    return {
        'orphans': len(orphans),
        'bytes': total,
        'deleted': removed,
        'samples': [str(path.relative_to(UPLOAD_ROOT.resolve())) for path in orphans[:10]],
    }


def main():
    parser = argparse.ArgumentParser(description='扫描/清理上传目录里的孤儿文件')
    parser.add_argument('--apply', action='store_true', help='真的删除（默认只报告）')
    args = parser.parse_args()
    result = sweep_orphan_files(apply=args.apply)
    print(json.dumps({'mode': 'apply' if args.apply else 'dry-run', **result}, ensure_ascii=False, indent=2))
    if not args.apply:
        print('未做任何修改；加 --apply 执行删除。')
    return 0


if __name__ == '__main__':
    sys.exit(main())
