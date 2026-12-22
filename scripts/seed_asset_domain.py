"""生成高校实验室资产领域的真实感种子数据（幂等，可 --clean / --verify）。

设计目标
- 每个业务页面点进去都有内容，状态覆盖完整，时间分散在最近 10 个月
- 设备状态与单据自洽：ON_LOAN 有借出单、IN_MAINTENANCE 有维修单、SCRAPPED 有报废单
- 022 入库验收与 023 隐患现场照片同样要有真数据：到货单可先于台账存在，照片是真落盘的 PNG
- 全部记录带 SEED2_ 前缀，--clean 精确清理（含磁盘文件）

P11 存储契约（本次整改）
- 业务文件统一写 `${RUOYI_PROFILE}/secure/{asset,safety,inventory}/...`；
  `/profile/**` 是静态目录 + permitAll，只有 secure/ 下的文件只能经业务接口鉴权读取。
- DB 仍保存相对键 `asset/<deviceId>/<uuid>.pdf`、`safety/<issueId>/<uuid>.png`，
  后端 `AssetFileStorage` 解析到 `${ruoyi.profile}/secure/<key>`。
- `--verify`：secure 内文件数 = DB 行数；`${RUOYI_PROFILE}/{asset,safety,inventory}`
  公开命名空间下 0 个业务文件；抽样 5 个键核对真实存在且 SHA-256 一致。

用法
  python scripts/seed_asset_domain.py           # 清理旧的 SEED2_ 数据后重新生成
  python scripts/seed_asset_domain.py --clean   # 只清理
  python scripts/seed_asset_domain.py --verify  # 只核对受控目录与 DB 行是否一致
  python scripts/seed_asset_domain.py --profile D:\\RuoYi-Vue\\uploads   # 指定 ruoyi.profile
"""

import argparse
import hashlib
import json
import os
import random
import struct
import sys
import uuid
import zlib
from datetime import date, datetime, timedelta
from pathlib import Path

import pymysql

sys.stdout.reconfigure(encoding='utf-8', errors='replace')
ROOT = Path(__file__).resolve().parents[1]
DB_CREDS = json.loads((ROOT / '.local/ruoyi-db-credentials.json').read_text(encoding='utf-8'))
DB = 'ry_asset_verify_20261122'
PREFIX = 'SEED2_'
# 被测系统的上传根目录：prepare_ruoyi_verification_db.py 把 ruoyi.profile 指向 <ruoyi-root>/uploads。
# P11 起业务文件必须落在 ${ruoyi.profile}/secure 下，DB 只存相对键（asset/... / safety/...）。
PROFILE = Path(os.environ.get('RUOYI_PROFILE', r'D:\RuoYi-Vue\uploads'))
SECURE = PROFILE / 'secure'
NAMESPACES = ('asset', 'safety', 'inventory')
rng = random.Random(20261123)

DEVICE_NAMES = [
    ('数字示波器', 'Tektronix', 34000), ('频谱分析仪', 'Keysight', 88000), ('直流稳压电源', 'ITECH', 6800),
    ('电子天平', 'Mettler', 15600), ('马弗炉', 'Thermo', 42000), ('离心机', 'Eppendorf', 26500),
    ('超纯水机', 'Milli-Q', 38000), ('恒温培养箱', 'Memmert', 18900), ('分光光度计', 'Shimadzu', 47000),
    ('万能材料试验机', 'Instron', 156000), ('盐雾试验箱', 'Q-LAB', 72000), ('紫外老化箱', 'Q-LAB', 86000),
    ('逻辑分析仪', 'Saleae', 11800), ('可编程信号发生器', 'R&S', 56000), ('红外热像仪', 'FLIR', 32000),
    ('激光粒度仪', 'Malvern', 128000), ('真空泵', 'Edwards', 14200), ('振荡培养摇床', 'IKA', 9600),
]

LOAN_PURPOSES = ['本科实验教学', '研究生课题实验', '毕业设计测试', '科研项目阶段性验证',
                 '实验室间设备共享', '课程设计', '对外检测服务', '设备功能验证']

FAULT_DESCS = ['开机无显示，风扇不转', '测量值漂移超出允差', '按键失灵', '接口接触不良，数据无法导出',
               '运行时有异常噪声', '温控不稳定，无法达到设定值', '屏幕花屏', '电源模块发热严重']


def db():
    return pymysql.connect(host='127.0.0.1', port=3306, user=DB_CREDS['user'], password=DB_CREDS['password'],
                           database=DB, charset='utf8mb4', autocommit=True)


def days_ago(n):
    return datetime.now() - timedelta(days=n)


def dstr(n):
    return (date.today() - timedelta(days=n)).strftime('%Y-%m-%d')


def dtstr(n, hour=9):
    return (days_ago(n).replace(hour=hour, minute=rng.randint(0, 59), second=0)).strftime('%Y-%m-%d %H:%M:%S')


def _png(width, height, rows):
    """把逐行 RGB 字节打包成 PNG。自己编码是为了不依赖 Pillow。"""
    raw = bytearray()
    for row in rows:
        raw.append(0)          # 每行 filter type 固定为 0（None）
        raw.extend(row)

    def chunk(tag, payload):
        return (struct.pack('>I', len(payload)) + tag + payload
                + struct.pack('>I', zlib.crc32(tag + payload) & 0xffffffff))

    header = struct.pack('>IIBBBBB', width, height, 8, 2, 0, 0, 0)  # 8bit truecolor
    return (b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', header)
            + chunk(b'IDAT', zlib.compress(bytes(raw), 6)) + chunk(b'IEND', b''))


def photo_png(seed, width=480, height=360):
    """生成一张「现场照片」质感的示例图：地面/墙面、设备机身、铭牌、破损点与颗粒噪点。"""
    rnd = random.Random(seed)
    left, top = rnd.randint(40, 110), rnd.randint(30, 80)
    right = min(width - 30, left + rnd.randint(150, 250))
    bottom = min(height - 20, top + rnd.randint(120, 200))
    plate_top = top + 26
    defect_x = rnd.randint(left + 15, max(left + 16, right - 40))
    defect_y = rnd.randint(top + 70, max(top + 71, bottom - 20))
    rows = []
    for y in range(height):
        row = bytearray()
        wall = 26 + int(38 * y / height)
        for x in range(width):
            if left <= x <= right and top <= y <= bottom:
                base = 150 if y < top + 18 else 118          # 顶面比正面亮一点
                if (x - left) % 46 < 3:
                    base += 12                               # 机身竖向拉丝
                if right - 62 <= x <= right - 12 and plate_top <= y <= plate_top + 26:
                    base = 232                               # 铭牌
                if abs(x - defect_x) < 11 and abs(y - defect_y) < 7:
                    base = 74                                # 破损/渗漏点
            elif x < left or x > right:
                base = wall
            else:
                base = wall + 6
            grain = rnd.randint(-7, 7)
            row += bytes((max(0, min(255, base + grain + 4)),
                          max(0, min(255, base + grain)),
                          max(0, min(255, base + grain - 5))))
        rows.append(row)
    return _png(width, height, rows)


def mini_pdf(lines):
    """生成一页最小合法 PDF（Helvetica，纯 ASCII），用于档案/证书等演示附件。"""
    def esc(text):
        return text.replace('\\', r'\\').replace('(', r'\(').replace(')', r'\)')

    ops = ['BT']
    for idx, line in enumerate(lines):
        size = 16 if idx == 0 else 11
        ops.append(f'/F1 {size} Tf')
        ops.append('1 0 0 1 60 {} Tm'.format(800 - idx * 22))
        ops.append(f'({esc(line)}) Tj')
    ops.append('ET')
    stream = '\n'.join(ops).encode('latin-1')

    objects = [
        b'<< /Type /Catalog /Pages 2 0 R >>',
        b'<< /Type /Pages /Kids [3 0 R] /Count 1 >>',
        b'<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] '
        b'/Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>',
        b'<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>',
        b'<< /Length ' + str(len(stream)).encode() + b' >>\nstream\n' + stream + b'\nendstream',
    ]
    out = bytearray(b'%PDF-1.4\n')
    offsets = []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += f'{number} 0 obj\n'.encode() + body + b'\nendobj\n'
    xref_at = len(out)
    out += f'xref\n0 {len(objects) + 1}\n'.encode() + b'0000000000 65535 f \n'
    for offset in offsets:
        out += f'{offset:010d} 00000 n \n'.encode()
    out += (f'trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\n'
            f'startxref\n{xref_at}\n%%EOF\n').encode()
    return bytes(out)


def page_png(seed, width=620, height=860):
    """画一张「扫描件」质感的文档页：标题条、正文行、表格线、印章。"""
    rnd = random.Random(seed)
    paper = (250, 249, 245)
    ink = (58, 58, 62)
    frame = (188, 188, 194)
    stamp = (176, 62, 58)

    text_lines = []
    cursor = 190
    while cursor < height - 170:
        width_ratio = rnd.uniform(0.35, 0.95)
        text_lines.append((cursor, int(width * width_ratio)))
        cursor += rnd.choice([22, 26, 30])
        if rnd.random() < 0.18:
            cursor += 14                          # 段落间距
    table_top, table_bottom = cursor + 20, min(cursor + 190, height - 70)
    table_rows = [table_top, table_top + 40, table_top + 80, table_top + 120, table_bottom]
    stamp_cx, stamp_cy, stamp_r = width - 110, table_bottom + 46, 44

    rows = []
    for y in range(height):
        line = bytearray()
        for x in range(width):
            color = paper
            if 96 <= y < 150:
                color = ink
            else:
                for line_y, line_w in text_lines:
                    if line_y <= y < line_y + 7 and 60 <= x < 60 + line_w:
                        color = (120, 120, 126)
                if table_top <= y <= table_bottom and 60 <= x <= width - 60:
                    if y in table_rows or x in (60, 230, 400, width - 60):
                        color = frame
                    if y in (table_top, table_bottom):
                        color = ink
            distance = ((x - stamp_cx) ** 2 + (y - stamp_cy) ** 2) ** 0.5
            if abs(distance - stamp_r) < 3:      # 印章只画外圈
                color = stamp
            line += bytes(color)
        rows.append(line)
    return _png(width, height, rows)


def write_document_file(device, index, doc_type, uploaded_days_ago):
    """为技术档案生成一份真文件（PDF 或扫描页 PNG），返回落库字段。"""
    ext = 'png' if index % 3 == 0 else 'pdf'
    rel_dir = Path('asset') / str(device['id'])
    if ext == 'pdf':
        payload = mini_pdf([
            f'SEED2 Demo Document - {doc_type}',
            f'Asset code : {device["code"]}',
            f'Model      : {device["model"]}',
            f'Manufacturer: {device["maker"]}',
            f'Document type: {doc_type}',
            f'Issued days ago: {uploaded_days_ago}',
            'This file is generated seed data for the lab asset platform demo.',
            'It exists so the archive download button works on real bytes.',
        ])
        content_type = 'application/pdf'
    else:
        payload = page_png(hashlib.sha256(f'{device["code"]}-{index}'.encode()).hexdigest())
        content_type = 'image/png'
    target = SECURE / rel_dir / f'{uuid.uuid4().hex}.{ext}'
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(payload)
    return {
        'document_name': f'{PREFIX}档案_{device["name"]}_{index:02d}.{ext}',
        'storage_path': f'{rel_dir.as_posix()}/{target.name}',
        'file_size': len(payload),
        'file_hash': hashlib.sha256(payload).hexdigest(),
        'content_type': content_type,
    }


def write_photo(issue_id, index, uploaded_by, taken_days_ago):
    """把一张真 PNG 落到上传目录，返回可直接写进附件表的字段。"""
    seed = hashlib.sha256(f'{PREFIX}{issue_id}-{index}'.encode()).hexdigest()
    payload = photo_png(seed)
    rel_dir = Path('safety') / str(issue_id)
    target = SECURE / rel_dir / f'{uuid.uuid4().hex}.png'
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(payload)
    labels = ['设备铭牌与接线处', '消防通道现场', '防护罩缺失位置', '接地线断点', '周边积尘与渗漏']
    return {
        'file_name': f'{PREFIX}现场照片_{index:02d}_{labels[index % len(labels)]}.png',
        'storage_path': f'{rel_dir.as_posix()}/{target.name}',
        'file_size': len(payload),
        'file_hash': hashlib.sha256(payload).hexdigest(),
        'content_type': 'image/png',
        'uploaded_by': uploaded_by,
        'uploaded_at': dtstr(taken_days_ago, hour=rng.randint(9, 17)),
    }


def remove_photo_files(relative_paths):
    """删除种子产生的文件（照片、档案）与随之变空的目录；越界路径跳过。"""
    root = SECURE.resolve()
    removed = 0
    parents = set()
    for rel in relative_paths:
        if not rel:
            continue
        target = (root / rel).resolve()
        if target == root or not str(target).startswith(str(root)):
            continue
        try:
            if target.is_file():
                target.unlink()
                removed += 1
            parents.add(target.parent)
        except OSError:
            continue
    for folder in parents:
        try:
            if folder.is_dir() and not any(folder.iterdir()):
                folder.rmdir()
        except OSError:
            pass
    return removed


def cleanup(cur):
    removed = {}
    cur.execute("select device_id from asset_device where asset_code like %s", (PREFIX + '%',))
    device_ids = [row[0] for row in cur.fetchall()]
    removed['devices'] = len(device_ids)

    # 023 隐患现场照片：先删磁盘文件，再删记录（DROP/delete 带不走文件）
    cur.execute("select storage_path from asset_safety_issue_attachment where file_name like %s", (PREFIX + '%',))
    photo_paths = [row[0] for row in cur.fetchall()]
    removed['safety_photo_files'] = remove_photo_files(photo_paths)
    cur.execute("delete from asset_safety_issue_attachment where file_name like %s", (PREFIX + '%',))
    removed['safety_photos'] = len(photo_paths)

    # 013 安全检查与隐患：隐患引用检查，先删隐患
    cur.execute("select check_id from asset_safety_check where check_code like %s", (PREFIX + '%',))
    check_ids = [row[0] for row in cur.fetchall()]
    if check_ids:
        ph = ','.join(['%s'] * len(check_ids))
        cur.execute(f'delete from asset_safety_issue where check_id in ({ph})', check_ids)
        cur.execute(f'delete from asset_safety_check where check_id in ({ph})', check_ids)
    removed['safety_checks'] = len(check_ids)

    # 022 入库验收单
    cur.execute("delete from asset_device_acceptance where acceptance_code like %s", (PREFIX + '%',))
    removed['acceptances'] = cur.rowcount

    cur.execute("select task_id from asset_inventory_task where task_name like %s", (PREFIX + '%',))
    task_ids = [row[0] for row in cur.fetchall()]
    if task_ids:
        ph = ','.join(['%s'] * len(task_ids))
        cur.execute(f'delete from asset_inventory_discrepancy where task_id in ({ph})', task_ids)
        cur.execute(f'delete from asset_inventory_item where task_id in ({ph})', task_ids)
        cur.execute(f'delete from asset_inventory_task where task_id in ({ph})', task_ids)
    removed['inventory_tasks'] = len(task_ids)

    cur.execute("select plan_id from asset_maintenance_plan where plan_code like %s", (PREFIX + '%',))
    plan_ids = [row[0] for row in cur.fetchall()]
    if plan_ids:
        ph = ','.join(['%s'] * len(plan_ids))
        cur.execute(f'delete from asset_maintenance_execution where plan_id in ({ph})', plan_ids)
        cur.execute(f'delete from asset_maintenance_plan where plan_id in ({ph})', plan_ids)
    removed['maintenance_plans'] = len(plan_ids)

    cur.execute("select plan_id from asset_calibration_plan where plan_code like %s", (PREFIX + '%',))
    cal_ids = [row[0] for row in cur.fetchall()]
    if cal_ids:
        ph = ','.join(['%s'] * len(cal_ids))
        cur.execute(f'delete from asset_calibration_record where plan_id in ({ph})', cal_ids)
        cur.execute(f'delete from asset_calibration_plan where plan_id in ({ph})', cal_ids)
    removed['calibration_plans'] = len(cal_ids)

    cur.execute("select order_id from asset_maintenance_order where order_code like %s", (PREFIX + '%',))
    order_ids = [row[0] for row in cur.fetchall()]
    if order_ids:
        ph = ','.join(['%s'] * len(order_ids))
        cur.execute(f'delete from asset_maintenance_record where order_id in ({ph})', order_ids)
        cur.execute(f'delete from asset_maintenance_order where order_id in ({ph})', order_ids)
    removed['maintenance_orders'] = len(order_ids)

    for table, col in (('asset_loan', 'loan_code'), ('asset_device_reservation', 'reservation_code'),
                       ('asset_device_transfer', 'transfer_code'), ('asset_device_scrap', 'scrap_code')):
        cur.execute(f'delete from {table} where {col} like %s', (PREFIX + '%',))
        removed[table] = cur.rowcount

    if device_ids:
        ph = ','.join(['%s'] * len(device_ids))
        # 档案带真文件：先取 storage_path 删磁盘文件，再删记录（DELETE 带不走文件）
        cur.execute(f'select storage_path from asset_device_document where device_id in ({ph})', device_ids)
        doc_paths = [row[0] for row in cur.fetchall()]
        removed['document_files'] = remove_photo_files(doc_paths)
        cur.execute(f'delete from asset_device_document where device_id in ({ph})', device_ids)
        cur.execute(f'delete from asset_device_custody where device_id in ({ph})', device_ids)
        cur.execute(f'delete from asset_device_reservation where device_id in ({ph})', device_ids)
        cur.execute(f'delete from asset_loan where device_id in ({ph})', device_ids)
        cur.execute(f'delete from asset_device where device_id in ({ph})', device_ids)
    return removed


def load_refs(cur):
    cur.execute('select category_id from asset_category where del_flag=%s order by category_id', ('0',))
    categories = [row[0] for row in cur.fetchall()]
    cur.execute('select lab_id from asset_lab where del_flag=%s order by lab_id', ('0',))
    labs = [row[0] for row in cur.fetchall()]
    cur.execute('select dept_id from sys_dept order by dept_id limit 1')
    dept = cur.fetchone()[0]
    return categories, labs, dept


def seed(cur):
    categories, labs, dept = load_refs(cur)
    stamp = datetime.now().strftime('%Y%m%d%H%M%S')
    stats = {}

    # ---------- 设备：40 台，状态覆盖完整 ----------
    status_plan = (['IN_STOCK'] * 10 + ['IN_USE'] * 22 + ['ON_LOAN'] * 3
                   + ['IN_MAINTENANCE'] * 3 + ['SCRAPPED'] * 2)
    rng.shuffle(status_plan)
    devices = []
    for idx, status in enumerate(status_plan, start=1):
        name, maker, price = DEVICE_NAMES[(idx - 1) % len(DEVICE_NAMES)]
        lab = labs[(idx - 1) % len(labs)]
        purchased = days_ago(rng.randint(90, 1200))
        cur.execute(
            "insert into asset_device(asset_code,device_name,category_id,model,serial_no,lab_id,department_id,"
            "keeper_user_id,location,purchase_date,purchase_price,device_status,status_reason,manufacturer,"
            "warranty_until,create_by,create_time,del_flag) "
            "values(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'seed2',%s,'0')",
            (f'{PREFIX}DEV_{idx:03d}', f'{name}{idx:02d}', categories[(idx - 1) % len(categories)],
             f'{maker[:6]}-{1000 + idx}', f'SN{stamp[-6:]}{idx:04d}', lab, dept, 3,
             f'{chr(65 + (idx % 5))}{200 + idx} · 工位{idx % 6 + 1}', purchased.date(), price, status,
             '正常运行' if status != 'SCRAPPED' else '已达报废年限', maker,
             (purchased + timedelta(days=1095)).date(), dtstr(rng.randint(1, 400)),
             ),
        )
        devices.append({'id': cur.lastrowid, 'lab': lab, 'status': status, 'name': name,
                        'code': f'{PREFIX}DEV_{idx:03d}', 'category': categories[(idx - 1) % len(categories)],
                        'price': price, 'model': f'{maker[:6]}-{1000 + idx}', 'maker': maker})
    stats['devices'] = len(devices)

    in_stock = [d for d in devices if d['status'] == 'IN_STOCK']
    in_use = [d for d in devices if d['status'] == 'IN_USE']
    scrapped = [d for d in devices if d['status'] == 'SCRAPPED']
    borrowers = [4, 7, 8]

    # 全库口径：把已有种子设备也算进来，保证「设备状态 ↔ 单据」一一对得上
    cur.execute("select device_id, lab_id from asset_device where del_flag='0' and device_status='ON_LOAN' "
                "and not exists (select 1 from asset_loan l where l.device_id=asset_device.device_id "
                "and l.loan_status='BORROWED' and l.del_flag='0')")
    need_borrow = [row[0] for row in cur.fetchall()]
    cur.execute("select device_id from asset_device where del_flag='0' and device_status='IN_MAINTENANCE' "
                "and not exists (select 1 from asset_maintenance_order o where o.device_id=asset_device.device_id "
                "and o.maintenance_status in ('PENDING','PROCESSING','ACCEPTANCE') and o.del_flag='0')")
    need_maint = [row[0] for row in cur.fetchall()]
    cur.execute("select device_id from asset_device where del_flag='0' and device_status='SCRAPPED' "
                "and not exists (select 1 from asset_device_scrap s where s.device_id=asset_device.device_id "
                "and s.scrap_status='COMPLETED' and s.del_flag='0')")
    need_scrap = [row[0] for row in cur.fetchall()]

    # ---------- 借用：24 单，跨 10 个月；BORROWED 严格绑定 ON_LOAN 设备 ----------
    active_loan_targets = [{'id': device_id} for device_id in need_borrow]
    settled = in_use + in_stock
    loan_plan = ([('BORROWED', device) for device in active_loan_targets]
                 + [('RETURNED', None)] * 14 + [('SUBMITTED', None)] * 3 + [('APPROVED', None)] * 2
                 + [('REJECTED', None)] * 2 + [('CANCELLED', None)] * 2)
    loans = []
    for idx, (status, fixed) in enumerate(loan_plan, start=1):
        device = fixed if fixed else settled[idx % len(settled)]
        start = rng.randint(5, 300) if status != 'BORROWED' else rng.randint(5, 40)
        borrow = days_ago(start)
        expected = borrow + timedelta(days=rng.choice([7, 14, 30, 45]))
        actual = expected + timedelta(days=rng.randint(-3, 6)) if status == 'RETURNED' else None
        cur.execute(
            "insert into asset_loan(loan_code,device_id,borrower_user_id,borrower_department_id,purpose,borrow_time,"
            "expected_return_time,actual_return_time,loan_status,approver_user_id,approve_time,approve_remark,"
            "return_remark,create_by,create_time,del_flag) "
            "values(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'seed2',%s,'0')",
            (f'{PREFIX}LOAN_{idx:03d}', device['id'], borrowers[idx % len(borrowers)], dept,
             LOAN_PURPOSES[idx % len(LOAN_PURPOSES)],
             borrow.strftime('%Y-%m-%d %H:%M:%S'), expected.strftime('%Y-%m-%d %H:%M:%S'),
             actual.strftime('%Y-%m-%d %H:%M:%S') if actual else None, status,
             3 if status in ('RETURNED', 'BORROWED', 'APPROVED') else None,
             (borrow + timedelta(hours=6)).strftime('%Y-%m-%d %H:%M:%S') if status in ('RETURNED', 'BORROWED', 'APPROVED') else None,
             '同意借出' if status in ('RETURNED', 'BORROWED', 'APPROVED') else ('库存不足' if status == 'REJECTED' else None),
             '设备完好归还' if status == 'RETURNED' else None,
             borrow.strftime('%Y-%m-%d %H:%M:%S')))
        loans.append({'id': cur.lastrowid, 'status': status, 'device': device['id']})
    stats['loans'] = len(loans)

    # 借出交接与归还验收：为 RETURNED 补记录，让借用详情有时间线
    for loan in [row for row in loans if row['status'] == 'RETURNED'][:8]:
        cur.execute(
            "insert into asset_loan_handover(loan_id,handover_status,handover_at,handover_by,recipient_user_id,"
            "accessory_check,condition_note,create_by,create_time,del_flag) "
            "values(%s,'CONFIRMED',%s,6,4,'电源线、说明书齐全','外观完好','seed2',%s,'0')",
            (loan['id'], dtstr(rng.randint(5, 290)), dtstr(rng.randint(5, 290))))
        cur.execute(
            "insert into asset_loan_return_inspection(loan_id,inspection_status,returned_at,inspected_by,inspected_at,"
            "accessory_status,condition_note,create_by,create_time,del_flag) "
            "values(%s,'PASSED',%s,3,%s,'齐全','功能正常','seed2',%s,'0')",
            (loan['id'], dtstr(rng.randint(2, 280)), dtstr(rng.randint(2, 280)), dtstr(rng.randint(2, 280))))

    # ---------- 维修：进行中单据严格绑定 IN_MAINTENANCE 设备 ----------
    active_maint_targets = [{'id': device_id} for device_id in need_maint]
    inprogress = []
    for pos, device in enumerate(active_maint_targets):
        inprogress.append((('PENDING', 'PROCESSING', 'ACCEPTANCE')[pos % 3], device))
    maint_plan = inprogress + [('COMPLETED', None)] * max(6, 16 - len(inprogress))
    fault_pool = in_use + scrapped
    orders = []
    for idx, (status, fixed) in enumerate(maint_plan, start=1):
        device = fixed if fixed else fault_pool[idx % len(fault_pool)]
        reported = days_ago(rng.randint(3, 330))
        started = reported + timedelta(days=rng.randint(0, 3)) if status != 'PENDING' else None
        completed = started + timedelta(days=rng.randint(1, 10)) if status in ('COMPLETED', 'ACCEPTANCE') else None
        cost = round(rng.uniform(200, 4800), 2) if status in ('COMPLETED', 'ACCEPTANCE') else None
        cur.execute(
            "insert into asset_maintenance_order(order_code,device_id,reporter_user_id,fault_level,fault_description,"
            "assigned_user_id,maintenance_status,reported_time,started_time,completed_time,handling_result,"
            "maintenance_cost,acceptance_remark,create_by,create_time,del_flag) "
            "values(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'seed2',%s,'0')",
            (f'{PREFIX}MO_{idx:03d}', device['id'], 7, rng.choice(['LOW', 'MEDIUM', 'HIGH', 'URGENT']),
             FAULT_DESCS[idx % len(FAULT_DESCS)], 6, status,
             reported.strftime('%Y-%m-%d %H:%M:%S'),
             started.strftime('%Y-%m-%d %H:%M:%S') if started else None,
             completed.strftime('%Y-%m-%d %H:%M:%S') if completed else None,
             '更换损坏元件并完成校准' if status in ('COMPLETED', 'ACCEPTANCE') else None,
             cost, '验收通过' if status == 'COMPLETED' else None,
             reported.strftime('%Y-%m-%d %H:%M:%S')))
        orders.append({'id': cur.lastrowid, 'status': status})
        if status in ('COMPLETED', 'ACCEPTANCE', 'PROCESSING'):
            for rtype, content in (('REPORT', '提交报修'), ('START', '已派工并开始处理'),
                                   ('PROCESS', '更换元件、清洁保养')):
                cur.execute(
                    "insert into asset_maintenance_record(order_id,record_type,record_content,operator_user_id,"
                    "record_time) values(%s,%s,%s,%s,%s)",
                    (orders[-1]['id'], rtype, content, 6, dtstr(rng.randint(2, 320))))
    stats['maintenance_orders'] = len(orders)

    # ---------- 预约：14 条 ----------
    res_plan = (['COMPLETED'] * 5 + ['APPROVED'] * 3 + ['SUBMITTED'] * 3 + ['REJECTED'] * 2 + ['CANCELLED'] * 1)
    for idx, status in enumerate(res_plan, start=1):
        device = in_use[idx % len(in_use)]
        start_day = rng.randint(3, 240)
        start = days_ago(start_day)
        end = start + timedelta(hours=rng.choice([2, 3, 4, 8]))
        cur.execute(
            "insert into asset_device_reservation(reservation_code,device_id,applicant_user_id,applicant_department_id,"
            "purpose,start_time,end_time,reservation_status,reviewer_user_id,reviewed_at,review_remark,"
            "actual_start_time,actual_end_time,completed_at,create_by,create_time,del_flag) "
            "values(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'seed2',%s,'0')",
            (f'{PREFIX}RES_{idx:03d}', device['id'], borrowers[idx % len(borrowers)], dept,
             f'预约使用：{LOAN_PURPOSES[idx % len(LOAN_PURPOSES)]}',
             start.strftime('%Y-%m-%d %H:%M:%S'), end.strftime('%Y-%m-%d %H:%M:%S'), status,
             3 if status in ('COMPLETED', 'APPROVED') else None,
             (start - timedelta(hours=12)).strftime('%Y-%m-%d %H:%M:%S') if status in ('COMPLETED', 'APPROVED') else None,
             '同意使用' if status in ('COMPLETED', 'APPROVED') else ('时段冲突' if status == 'REJECTED' else None),
             start.strftime('%Y-%m-%d %H:%M:%S') if status == 'COMPLETED' else None,
             end.strftime('%Y-%m-%d %H:%M:%S') if status == 'COMPLETED' else None,
             end.strftime('%Y-%m-%d %H:%M:%S') if status == 'COMPLETED' else None,
             start.strftime('%Y-%m-%d %H:%M:%S')))
    stats['reservations'] = len(res_plan)

    # ---------- 调拨：10 条（6 条完成并写保管历史）----------
    tr_plan = ['COMPLETED'] * 6 + ['APPROVED'] * 2 + ['SUBMITTED'] * 2
    for idx, status in enumerate(tr_plan, start=1):
        device = in_stock[idx % len(in_stock)]
        from_lab = device['lab']
        to_lab = next(lab for lab in labs if lab != from_lab)
        when = days_ago(rng.randint(5, 260))
        cur.execute(
            "insert into asset_device_transfer(transfer_code,device_id,from_lab_id,to_lab_id,from_location,"
            "to_location,from_keeper_user_id,to_keeper_user_id,applicant_user_id,reviewer_user_id,reviewed_at,"
            "transfer_status,reason,review_remark,completed_at,create_by,create_time,del_flag) "
            "values(%s,%s,%s,%s,%s,%s,3,3,4,%s,%s,%s,%s,%s,%s,'seed2',%s,'0')",
            (f'{PREFIX}TR_{idx:03d}', device['id'], from_lab, to_lab,
             f'{chr(65 + (idx % 5))}{200 + idx} · 原工位', f'{chr(65 + (idx % 4))}{300 + idx} · 新工位',
             3 if status in ('COMPLETED', 'APPROVED') else None,
             (when - timedelta(days=1)).strftime('%Y-%m-%d %H:%M:%S') if status != 'SUBMITTED' else None,
             status, '实验室间设备共享调配',
             '同意调拨' if status != 'SUBMITTED' else None,
             when.strftime('%Y-%m-%d %H:%M:%S') if status == 'COMPLETED' else None,
             (when - timedelta(days=2)).strftime('%Y-%m-%d %H:%M:%S')))
        if status == 'COMPLETED':
            cur.execute(
                "insert into asset_device_custody(device_id,from_lab_id,to_lab_id,from_location,to_location,"
                "from_keeper_user_id,to_keeper_user_id,change_reason,changed_by,changed_at) "
                "values(%s,%s,%s,%s,%s,3,3,'调拨执行完成',3,%s)",
                (device['id'], from_lab, to_lab, f'{chr(65 + (idx % 5))}{200 + idx} · 原工位',
                 f'{chr(65 + (idx % 4))}{300 + idx} · 新工位',
                 when.strftime('%Y-%m-%d %H:%M:%S')))
    stats['transfers'] = len(tr_plan)

    # ---------- 档案：24 份，每份都带真文件（PDF 或扫描页 PNG）----------
    # 原先只有元数据，页面上「下载」按钮根本不出现（v-if="row.storagePath"），档案是空壳。
    doc_types = ['MANUAL', 'CERTIFICATE', 'MAINTENANCE', 'ACCEPTANCE', 'OTHER']
    doc_count = 0
    for idx in range(24):
        device = devices[idx % len(devices)]
        doc_type = doc_types[idx % len(doc_types)]
        uploaded_ago = rng.randint(20, 800)
        meta = write_document_file(device, idx, doc_type, uploaded_ago)
        cur.execute(
            "insert into asset_device_document(device_id,document_type,document_name,storage_path,file_size,"
            "file_hash,description,uploaded_by,uploaded_at,enabled,create_by,create_time,del_flag) "
            "values(%s,%s,%s,%s,%s,%s,%s,3,%s,'0','seed2',%s,'0')",
            (device['id'], doc_type, meta['document_name'], meta['storage_path'], meta['file_size'],
             meta['file_hash'], f'随设备到货资料（{meta["content_type"]}，可下载）',
             dtstr(uploaded_ago), dtstr(uploaded_ago)))
        doc_count += 1
    stats['documents'] = doc_count

    # ---------- 保养计划：7 个（3 个已到期）+ 执行记录 ----------
    # 下次到期日按 execute() 的算法推：上次执行 + 周期；从没执行过的计划才按登记日给一个到期日
    plan_devices = in_use[:7]
    # (计划名, 周期, 上次执行几天前 or None, 从未执行时的到期日偏移)
    plan_plan = [
        ('季度精度校准', 90, 130, None),
        ('半年清洁保养', 180, None, 20),
        ('年度计量检定', 365, 400, None),
        ('耗材更换', 30, None, -6),
        ('润滑与紧固检查', 180, 60, None),
        ('半年清洁保养', 90, None, 60),
        ('年度计量检定', 365, 30, None),
    ]
    exec_results = ['清洁除尘并更换滤网，运行参数正常', '润滑传动部件，空载试运行 30 分钟无异常',
                    '更换老化密封圈，校准温控偏差', '紧固松动螺栓，补充导热硅脂']
    plans = []
    for idx, (name, cycle, executed_ago, due_offset) in enumerate(plan_plan, start=1):
        device = plan_devices[idx - 1]
        executed_at = days_ago(executed_ago) if executed_ago is not None else None
        due = ((executed_at.date() + timedelta(days=cycle)) if executed_at
               else days_ago(-due_offset).date())
        cur.execute(
            "insert into asset_maintenance_plan(plan_code,device_id,plan_name,cycle_days,last_executed_at,"
            "next_due_date,assignee_user_id,plan_status,remark,create_by,create_time,del_flag) "
            "values(%s,%s,%s,%s,%s,%s,6,%s,%s,'seed2',%s,'0')",
            (f'{PREFIX}MP_{idx:03d}', device['id'], name, cycle,
             executed_at.strftime('%Y-%m-%d %H:%M:%S') if executed_at else None,
             due, 'ENABLED' if idx <= 5 else 'DISABLED', '按周期执行', dtstr(rng.randint(30, 400))))
        plans.append({'id': cur.lastrowid, 'device': device['id'], 'cycle': cycle,
                      'executed_at': executed_at, 'due': due})
    stats['maintenance_plans'] = len(plans)

    # 执行记录：已执行过的计划各一条；03 号多一条上上轮，用来演示历史
    executions = 0
    for pos, plan in enumerate(plans, start=1):
        if plan['executed_at'] is None:
            continue
        rounds = [(plan['executed_at'], plan['due'])]
        if pos == 3:
            rounds.append((plan['executed_at'] - timedelta(days=plan['cycle']),
                           plan['executed_at'].date()))
        for when, next_due in rounds:
            cur.execute(
                "insert into asset_maintenance_execution(plan_id,device_id,executed_at,executor_user_id,result,"
                "cost,next_due_date,remark,create_by,create_time) values(%s,%s,%s,6,%s,%s,%s,%s,'seed2',%s)",
                (plan['id'], plan['device'], when.strftime('%Y-%m-%d %H:%M:%S'),
                 exec_results[(pos - 1) % len(exec_results)], round(rng.uniform(60, 1800), 2), next_due,
                 '按保养计划执行', when.strftime('%Y-%m-%d %H:%M:%S')))
            executions += 1
    stats['maintenance_executions'] = executions

    # ---------- 校准计划：5 个（2 个已到期）+ 记录 ----------
    cal_devices = in_use[7:12]
    for idx, device in enumerate(cal_devices, start=1):
        due = days_ago(rng.choice([-30, -4, 40, 150, 300])).date()
        cur.execute(
            "insert into asset_calibration_plan(plan_code,device_id,calibration_type,organization,cycle_days,"
            "last_calibrated_at,next_due_date,plan_status,remark,create_by,create_time,del_flag) "
            "values(%s,%s,%s,%s,%s,%s,%s,'ENABLED',%s,'seed2',%s,'0')",
            (f'{PREFIX}CAL_{idx:03d}', device['id'], 'EXTERNAL' if idx % 2 else 'INTERNAL',
             '省计量科学研究院' if idx % 2 else '校内部计量室', 365,
             (days_ago(365 + rng.randint(-10, 10))).strftime('%Y-%m-%d %H:%M:%S'), due,
             '法定计量器具年检', dtstr(rng.randint(30, 400))))
        plan_id = cur.lastrowid
        if idx <= 3:
            cur.execute(
                "insert into asset_calibration_record(plan_id,device_id,calibrated_at,result,certificate_no,cost,"
                "remark,executor_user_id,create_by,create_time) "
                "values(%s,%s,%s,%s,%s,%s,%s,6,'seed2',%s)",
                (plan_id, device['id'], dtstr(365 + rng.randint(-10, 10)),
                 'PASS' if idx != 3 else 'FAIL', f'CERT-2026-{1000 + idx}', round(rng.uniform(300, 2600), 2),
                 '结果满足允差要求' if idx != 3 else '超差，已送修', dtstr(365 + rng.randint(-10, 10))))
    stats['calibration_plans'] = len(cal_devices)

    # ---------- 盘点：6 个任务（3 完成 / 2 进行中 / 1 有差异）----------
    inv_plan = [('完成-全在库', 'COMPLETED', 0), ('完成-含缺失', 'COMPLETED', 1),
                ('完成-含损坏', 'COMPLETED', 1), ('进行中', 'IN_PROGRESS', 0),
                ('进行中', 'IN_PROGRESS', 0), ('已取消', 'CANCELLED', 0)]
    for idx, (label, status, has_diff) in enumerate(inv_plan, start=1):
        lab = labs[idx % len(labs)]
        planned = days_ago(rng.randint(10, 260)).date()
        cur.execute(
            "insert into asset_inventory_task(task_code,task_name,lab_id,task_status,planned_date,started_at,"
            "completed_at,remark,create_by,create_time,del_flag) "
            "values(%s,%s,%s,%s,%s,%s,%s,%s,'seed2',%s,'0')",
            (f'{PREFIX}INV_{idx:03d}', f'{PREFIX}盘点任务-{label}-{idx}', lab, status, planned,
             dtstr(rng.randint(10, 260)) if status != 'CANCELLED' else None,
             dtstr(rng.randint(5, 250)) if status == 'COMPLETED' else None,
             '按实验室实物核对', dtstr(rng.randint(10, 260))))
        task_id = cur.lastrowid
        cur.execute("select device_id, asset_code from asset_device where lab_id=%s and del_flag='0'", (lab,))
        lab_devices = cur.fetchall()
        for pos, (device_id, asset_code) in enumerate(lab_devices):
            if status == 'IN_PROGRESS':
                actual, checked = ('FOUND', dtstr(rng.randint(1, 5))) if pos % 3 else (None, None)
            elif status == 'CANCELLED':
                actual, checked = None, None
            else:
                actual = 'FOUND'
                if has_diff and pos == 0:
                    actual = 'MISSING'
                elif has_diff and pos == 1:
                    actual = 'DAMAGED'
                checked = dtstr(rng.randint(5, 250))
            cur.execute(
                "insert into asset_inventory_item(task_id,device_id,expected_lab_id,actual_status,checked_at,"
                "checker_user_id,remark) values(%s,%s,%s,%s,%s,%s,%s)",
                (task_id, device_id, lab, actual, checked, 6 if checked else None,
                 '现场未找到' if actual == 'MISSING' else ('外观损坏' if actual == 'DAMAGED' else '')))
        if has_diff and status == 'COMPLETED':
            cur.execute("select item_id, device_id, actual_status from asset_inventory_item where task_id=%s and actual_status<>'FOUND'", (task_id,))
            for item_id, device_id, actual in cur.fetchall():
                cur.execute(
                    "insert into asset_inventory_discrepancy(task_id,item_id,device_id,discrepancy_type,status,"
                    "create_by,create_time) values(%s,%s,%s,%s,'OPEN','seed2',%s)",
                    (task_id, item_id, device_id, 'MISSING' if actual == 'MISSING' else 'DAMAGED',
                     dtstr(rng.randint(5, 200))))
    stats['inventory_tasks'] = len(inv_plan)

    # ---------- 报废：已完成单据严格绑定 SCRAPPED 设备，其余为在途申请 ----------
    scrap_completed = [{'id': device_id} for device_id in need_scrap]
    scrap_plan = ([('COMPLETED', device) for device in scrap_completed]
                  + [('APPROVED', None)] * 2 + [('SUBMITTED', None)] * 2)
    scrap_pool = in_stock[:8] or in_use[:8]
    for idx, (status, fixed) in enumerate(scrap_plan, start=1):
        device = fixed if fixed else scrap_pool[idx % len(scrap_pool)]
        when = days_ago(rng.randint(10, 300))
        cur.execute(
            "insert into asset_device_scrap(scrap_code,device_id,applicant_user_id,reason,scrap_status,"
            "reviewer_user_id,reviewed_at,review_remark,completed_at,create_by,create_time,del_flag) "
            "values(%s,%s,4,%s,%s,%s,%s,%s,%s,'seed2',%s,'0')",
            (f'{PREFIX}SCRAP_{idx:03d}', device['id'], '使用年限到期、维修成本过高',
             status, 1 if status != 'SUBMITTED' else None,
             (when - timedelta(days=1)).strftime('%Y-%m-%d %H:%M:%S') if status != 'SUBMITTED' else None,
             '同意报废' if status != 'SUBMITTED' else None,
             when.strftime('%Y-%m-%d %H:%M:%S') if status == 'COMPLETED' else None,
             (when - timedelta(days=2)).strftime('%Y-%m-%d %H:%M:%S')))
    stats['scraps'] = len(scrap_plan)

    # ---------- 入库验收：6 单（3 待验收 / 2 通过 / 1 不通过）----------
    # 022 的要点是到货单可以先于台账存在：待验收的三单只有编目信息，device_id 为空
    arrival_plan = [
        ('PENDING', None, 1, None, None),
        ('PENDING', None, 5, None, None),
        ('PENDING', None, 19, None, None),
        ('PASSED', in_use[0], 42, '外观完好、通电自检通过，附件齐全，符合合同技术指标', None),
        ('PASSED', in_use[1], 78, '随机附件齐全，计量初检在允差范围内', None),
        # 不通过的结论文本按 fail() 的真实行为固定为「不通过」，原因进 issue_description
        ('FAILED', in_use[2], 56, '不通过',
         '实测输出功率仅为标称值的 88%，已要求供应商换货并重检'),
    ]
    arrival_names = ['便携式频谱分析仪', '恒温恒湿试验箱', '高精度数字万用表',
                     '红外气体分析模块', '多通道数据采集卡', '激光位移传感器']
    arrival_makers = ['Keysight', 'ESPEC', 'Fluke', 'Siemens', 'NI', 'Keyence']
    for idx, (status, device, ago, result, issue_note) in enumerate(arrival_plan, start=1):
        if device is None:
            catalog = {
                'asset_code': f'{PREFIX}ARRIVAL_{idx:03d}',
                'device_name': arrival_names[idx - 1],
                'category_id': categories[(idx - 1) % len(categories)],
                'lab_id': labs[(idx - 1) % len(labs)],
                'location': f'{chr(65 + idx % 5)}{400 + idx} · 待验收区',
                'purchase_price': round(rng.uniform(8000, 96000), 2),
                'model': f'NEW-{2000 + idx}',
                'serial_no': f'SNARR{stamp[-6:]}{idx:04d}',
                'manufacturer': arrival_makers[idx - 1],
            }
            device_id = None
        else:
            catalog = {'asset_code': device['code'], 'device_name': device['name'],
                       'category_id': device['category'], 'lab_id': device['lab'],
                       'location': f'{chr(65 + idx % 5)}{200 + idx} · 工位{idx % 6 + 1}',
                       'purchase_price': device['price'], 'model': device['model'],
                       'serial_no': f'SN{stamp[-6:]}{idx:04d}', 'manufacturer': device['maker']}
            device_id = device['id']
        cur.execute(
            "insert into asset_device_acceptance(device_id,acceptance_code,acceptance_status,arrival_date,"
            "accepted_by,accepted_at,result,issue_description,create_by,create_time,remark,del_flag,"
            "asset_code,device_name,category_id,lab_id,location,purchase_price,model,serial_no,manufacturer) "
            "values(%s,%s,%s,%s,%s,%s,%s,%s,'seed2',%s,%s,'0',%s,%s,%s,%s,%s,%s,%s,%s,%s)",
            (device_id, f'{PREFIX}ACC_{idx:03d}', status, dstr(ago),
             3 if status != 'PENDING' else None,
             dtstr(ago - 1, hour=rng.randint(9, 16)) if status != 'PENDING' else None,
             result, issue_note, dtstr(ago, hour=rng.randint(8, 11)),
             '到货验收登记' if device_id is None else '对已入账设备补验收',
             catalog['asset_code'], catalog['device_name'], catalog['category_id'], catalog['lab_id'],
             catalog['location'], catalog['purchase_price'], catalog['model'], catalog['serial_no'],
             catalog['manufacturer']))
    stats['acceptances'] = len(arrival_plan)

    # ---------- 安全检查与隐患：4 条检查记录（3 条不合格 → 3 条隐患）----------
    cur.execute("select item_id, item_name, severity from asset_safety_item where enabled='0' "
                "order by sort_no, item_id")
    templates = cur.fetchall()
    severity_rank = {'LOW': 0, 'MEDIUM': 1, 'HIGH': 2, 'URGENT': 3}
    rank_name = {0: 'LOW', 1: 'MEDIUM', 2: 'HIGH', 3: 'URGENT'}
    # 检查对象取自「在用」设备 → 不合格项 {item_id: 现场说明}；最后一条全部合格，用来对照 PASS 记录
    check_plan = [
        (in_use[3], {1: '电源线外皮脆化，插头有黑色烧蚀痕迹', 5: '周边消防通道被周转箱占用'}, 3),
        (in_use[4], {2: '接地线脱焊，接地标识被油漆覆盖'}, 12),
        (in_use[5], {4: '安全警示标识褪色，操作规程难以辨识'}, 26),
        (in_use[6], {}, 40),
    ]
    safety_issues = []
    for idx, (device, fails, ago) in enumerate(check_plan, start=1):
        items = [{'itemId': item_id, 'itemName': item_name, 'passed': item_id not in fails,
                  'remark': fails.get(item_id, '')} for item_id, item_name, _ in templates]
        cur.execute(
            "insert into asset_safety_check(check_code,device_id,check_date,checker_user_id,result,items_json,"
            "remark,create_by,create_time,del_flag) values(%s,%s,%s,%s,%s,%s,%s,'seed2',%s,'0')",
            (f'{PREFIX}CHK_{idx:03d}', device['id'], dstr(ago), 6, 'ISSUE' if fails else 'PASS',
             json.dumps(items, ensure_ascii=False), '季度例行安全检查', dtstr(ago, hour=10)))
        check_id = cur.lastrowid
        if not fails:
            continue
        severity = rank_name[max(severity_rank.get(sev, 1) for item_id, _, sev in templates if item_id in fails)]
        closed = idx == 3          # 第三条演示「已整改关闭」，其余留在待整改
        desc = '现场检查发现：' + '；'.join(fails[item_id] for item_id, _, _ in templates if item_id in fails)
        cur.execute(
            "insert into asset_safety_issue(check_id,device_id,description,severity,status,owner_user_id,due_date,"
            "closed_at,close_remark,create_by,create_time,del_flag) "
            "values(%s,%s,%s,%s,%s,%s,%s,%s,%s,'seed2',%s,'0')",
            (check_id, device['id'], desc, severity, 'CLOSED' if closed else 'OPEN',
             3 if closed else 6, dstr(ago - 7),
             dtstr(ago - 5, hour=15) if closed else None,
             '已更换标识并重新张贴操作规程，复检合格' if closed else None,
             dtstr(ago, hour=11)))
        safety_issues.append({'id': cur.lastrowid, 'status': 'CLOSED' if closed else 'OPEN', 'ago': ago})
    stats['safety_checks'] = len(check_plan)
    stats['safety_issues'] = len(safety_issues)

    # ---------- 隐患现场照片：待整改各 2 张、已关闭 1 张，共 5 张真 PNG ----------
    photo_total = 0
    for issue in safety_issues:
        for n in range(1 if issue['status'] == 'CLOSED' else 2):
            photo_total += 1
            meta = write_photo(issue['id'], photo_total, uploaded_by=6,
                               taken_days_ago=max(0, issue['ago'] - n))
            cur.execute(
                "insert into asset_safety_issue_attachment(issue_id,file_name,storage_path,file_size,file_hash,"
                "content_type,uploaded_by,uploaded_at,del_flag,create_by,create_time) "
                "values(%s,%s,%s,%s,%s,%s,%s,%s,'0','seed2',%s)",
                (issue['id'], meta['file_name'], meta['storage_path'], meta['file_size'], meta['file_hash'],
                 meta['content_type'], meta['uploaded_by'], meta['uploaded_at'], meta['uploaded_at']))
    stats['safety_photos'] = photo_total
    return stats


def verify(cur):
    """核对 P11 受控存储：secure 文件数 = DB 行数；公开命名空间 0 文件；抽样 hash 一致。"""
    rows = []
    cur.execute("select storage_path, file_hash, file_size from asset_device_document "
                "where storage_path is not null and storage_path <> ''")
    rows += list(cur.fetchall())
    cur.execute("select storage_path, file_hash, file_size from asset_safety_issue_attachment "
                "where storage_path is not null and storage_path <> ''")
    rows += list(cur.fetchall())
    cur.execute("select storage_path, file_hash, file_size from asset_inventory_evidence "
                "where storage_path is not null and storage_path <> ''")
    rows += list(cur.fetchall())

    root = SECURE.resolve()
    files = []
    if root.is_dir():
        files = [p for p in root.rglob('*') if p.is_file()]

    missing, mismatch = [], []
    checked = 0
    for rel, expected_hash, expected_size in sorted(rows, key=lambda r: r[0]):
        target = (root / rel).resolve()
        if not str(target).startswith(str(root)) or not target.is_file():
            missing.append(rel)
            checked += 1
            continue
        payload = target.read_bytes()
        if expected_size is not None and len(payload) != int(expected_size):
            mismatch.append({'key': rel, 'reason': 'size', 'expected': int(expected_size), 'actual': len(payload)})
        elif expected_hash and hashlib.sha256(payload).hexdigest() != expected_hash:
            mismatch.append({'key': rel, 'reason': 'sha256'})
        checked += 1

    sample = [r[0] for r in sorted(rows, key=lambda r: r[0])[:5]]
    public_files = []
    for ns in NAMESPACES:
        folder = PROFILE / ns
        if folder.is_dir():
            public_files += [str(p.relative_to(PROFILE)) for p in folder.rglob('*') if p.is_file()]

    result = {
        'profile': str(PROFILE),
        'secureRoot': str(root),
        'dbRows': len(rows),
        'secureFiles': len(files),
        'countMatch': len(rows) == len(files),
        'publicNamespaceFiles': sorted(public_files),
        'missing': missing,
        'mismatch': mismatch,
        'sampleChecked': sample,
    }
    result['ok'] = (result['countMatch'] and not missing and not mismatch and not public_files)
    return result


def main():
    global PROFILE, SECURE
    parser = argparse.ArgumentParser()
    parser.add_argument('--clean', action='store_true', help='only remove SEED2_ data')
    parser.add_argument('--verify', action='store_true',
                        help='verify secure/ file count vs DB rows, public namespace empty, sample hashes')
    parser.add_argument('--profile', default=None,
                        help='ruoyi.profile directory (default: RUOYI_PROFILE or D:\\RuoYi-Vue\\uploads)')
    args = parser.parse_args()
    if args.profile:
        PROFILE = Path(args.profile).expanduser()
        SECURE = PROFILE / 'secure'
    conn = db()
    cur = conn.cursor()
    if args.verify:
        result = verify(cur)
        print(json.dumps({'verify': result}, ensure_ascii=False, indent=2))
        conn.close()
        raise SystemExit(0 if result['ok'] else 1)
    removed = cleanup(cur)
    print(json.dumps({'removed': removed}, ensure_ascii=False))
    if args.clean:
        conn.close()
        return
    stats = seed(cur)
    print(json.dumps({'seeded': stats}, ensure_ascii=False))
    cur.execute("select count(*) from asset_device where del_flag='0'")
    print('设备总数:', cur.fetchone()[0])
    conn.close()


if __name__ == '__main__':
    main()

