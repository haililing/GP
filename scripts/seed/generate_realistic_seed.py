# -*- coding: utf-8 -*-
"""生成「高校实验室资产」真实感种子数据（031 主数据 / 032 设备台账）。

    python generate_realistic_seed.py           # 只打印统计与校验
    python generate_realistic_seed.py --write    # 写入 D:\\RuoYi-Vue\\sql\\domain

规则：
- 资产编号 {购置年}-{类别码}-{4 位流水}，同类同年连续
- 实验室编号 {楼栋码}-{房间}
- 型号/厂商/价格只从 sql/seed/device_models.csv 取
- 800 台设备按实验室规模分配
"""
import csv
import random
import re
import sys
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(r"D:\RuoYi-Vue")
SEED = ROOT / "sql" / "seed"
OUT = ROOT / "sql" / "domain"
RNG = random.Random(20261129)

CATEGORIES = [
    ("DZ", "电子测量仪器"), ("JS", "计算机与网络设备"), ("GX", "光学与成像设备"),
    ("LX", "力学与材料测试设备"), ("HJ", "环境监测仪器"), ("FX", "分析化学仪器"),
    ("FZ", "实验辅助与安全设备"), ("JD", "机电与动力设备"),
]
CAT_ID = {code: i + 1 for i, (code, _) in enumerate(CATEGORIES)}

# code, name, building, floor, room, dept_id, manager_no, primary cats, count
LABS = [
    ("EL-A301", "电路实验室", "信息楼", "3", "A301", 103, 1, ["DZ"], 56),
    ("EL-A302", "模拟电子实验室", "信息楼", "3", "A302", 103, 2, ["DZ"], 52),
    ("EL-A303", "数字系统实验室", "信息楼", "3", "A303", 103, 3, ["DZ", "JS"], 48),
    ("CS-B401", "计算机基础实验室", "信息楼", "4", "B401", 104, 4, ["JS"], 56),
    ("CS-B402", "网络工程实验室", "信息楼", "4", "B402", 104, 5, ["JS"], 52),
    ("MT-C201", "材料力学实验室", "材料楼", "2", "C201", 105, 6, ["LX"], 52),
    ("MT-C202", "金相实验室", "材料楼", "2", "C202", 105, 7, ["GX", "LX"], 46),
    ("ME-D101", "机电一体化实验室", "工程实训楼", "1", "D101", 106, 8, ["JD"], 52),
    ("ME-D102", "液压气动实验室", "工程实训楼", "1", "D102", 106, 9, ["JD"], 44),
    ("EN-E105", "环境监测实验室", "环境楼", "1", "E105", 108, 10, ["HJ"], 50),
    ("EN-E106", "水质分析实验室", "环境楼", "1", "E106", 108, 11, ["HJ", "FX"], 48),
    ("EN-E107", "大气分析实验室", "环境楼", "1", "E107", 108, 12, ["HJ"], 44),
    ("AC-F501", "光谱分析室", "分析测试楼", "5", "F501", 110, 13, ["FX", "GX"], 46),
    ("AC-F502", "色谱分析室", "分析测试楼", "5", "F502", 110, 14, ["FX", "HJ"], 44),
    ("PB-G001", "物理基础实验室", "基础实验楼", "1", "G001", 111, 15, ["DZ", "FZ"], 54),
    ("PB-G002", "化学基础实验室", "基础实验楼", "1", "G002", 111, 16, ["FX", "FZ"], 56),
]

# username, nick_name, dept_id, role_id, sex, user_id
EXISTING = [
    ("admin", "周启明", 109, 1, "0", 1),
    ("asset_mgr", "赵宏博", 109, 3, "0", 3),
    ("lab_user01", "孙雅雯", 104, 4, "1", 4),
    ("lab_manager01", "陈立群", 103, 5, "0", 5),
    ("technician01", "刘建国", 106, 6, "0", 6),
    ("teacher01", "王思远", 101, 7, "0", 7),
    ("student01", "李梦琪", 101, 8, "1", 8),
    ("auditor01", "郑文华", 109, 9, "0", 9),
]
EXISTING_NAMES = {u for u, *_ in EXISTING}
STOCK_HASH = "$2a$10$7JB720yubVSZvUI0rEqK/.VqGOZTH.ulu33dHOiBE8ByOhJIrdAu2"  # admin123

SURNAMES = "王李张刘陈杨赵黄周吴徐孙胡朱高林何郭马罗梁宋郑谢韩唐冯于董萧程曹袁邓许傅沈曾彭吕苏卢蒋蔡贾丁魏薛叶余潘杜戴夏钟汪田任姜范方石姚谭廖"
GIVEN = [
    "伟", "芳", "娜", "敏", "静", "丽", "强", "磊", "军", "洋", "勇", "艳", "杰", "娟", "涛", "明",
    "超", "霞", "平", "刚", "桂英", "建国", "志强", "晓明", "晓东", "文博", "思远", "子涵", "雨欣",
    "欣然", "佳怡", "雅静", "浩然", "俊杰", "晨曦", "梦琪", "家豪", "梓涵", "宇航", "若曦", "嘉懿",
]

WEIGHTS = [56, 52, 48, 56, 52, 52, 46, 52, 44, 50, 48, 44, 46, 44, 54, 56]
WEIGHTS[-1] = 800 - sum(WEIGHTS[:-1])
assert sum(WEIGHTS) == 800


def load_models():
    by_cat = {}
    with (SEED / "device_models.csv").open(encoding="utf-8") as fh:
        for r in csv.DictReader(fh):
            m = {
                "cat": r["category_code"].strip(), "name": r["device_name"].strip(),
                "manufacturer": r["manufacturer"].strip(), "model": r["model"].strip(),
                "pmin": float(r["price_min"]), "pmax": float(r["price_max"]),
                "prefix": r["serial_prefix"].strip(),
            }
            by_cat.setdefault(m["cat"], []).append(m)
    return by_cat


def build_users():
    people, used, next_id = [], {n for _, n, *_ in EXISTING}, 100

    def name():
        while True:
            nick = RNG.choice(SURNAMES) + RNG.choice(GIVEN)
            if nick not in used:
                used.add(nick)
                return nick

    plan = [
        ("lab_manager", 16, 5, lambda n: LABS[n - 1][5]),
        ("teacher", 20, 7, lambda n: RNG.choice([101, 102, 107, 103, 104, 105, 106, 108])),
        ("student", 40, 8, lambda n: RNG.choice([101, 101, 102, 107])),
        ("technician", 5, 6, lambda n: RNG.choice([106, 109, 110])),
        ("lab_user", 6, 4, lambda n: RNG.choice([103, 104, 105, 106, 108, 110, 111])),
    ]
    for prefix, total, role_id, dept_of in plan:
        for n in range(1, total + 1):
            username = f"{prefix}{n:02d}"
            if username in EXISTING_NAMES:
                continue
            people.append({
                "user_id": next_id, "dept_id": dept_of(n), "user_name": username,
                "nick_name": name(), "role_id": role_id, "sex": "1" if RNG.random() < 0.42 else "0",
            })
            next_id += 1
    return people


def build_devices(models_by_cat, users):
    by_name = {u["user_name"]: u for u in users}
    teachers = [u for u in users if u["role_id"] == 7]
    lab_users = [u for u in users if u["role_id"] == 4]
    devices, seq, serial_seen = [], {}, set()

    for idx, (code, name, building, floor, room, dept_id, mgr_no, prim, count) in enumerate(LABS, start=1):
        lab_id = idx
        for _ in range(count):
            cat = prim[0] if RNG.random() < 0.72 else RNG.choice(prim + ["FZ"])
            model = RNG.choice(models_by_cat[cat])
            year = RNG.choices(
                [2014, 2015, 2016, 2017, 2018, 2019, 2020, 2021, 2022, 2023, 2024, 2025],
                weights=[3, 3, 4, 5, 6, 7, 8, 9, 10, 11, 11, 10])[0]
            purchase = date(year, RNG.randint(1, 12), RNG.randint(1, 28))
            key = (year, cat)
            seq[key] = seq.get(key, 0) + 1
            serial = None
            while serial is None or serial in serial_seen:
                serial = f"{model['prefix']}{RNG.randint(10_000_000, 99_999_999)}"
            serial_seen.add(serial)
            slot = RNG.choices(
                [f"实验台{RNG.randint(1, 8)}", f"仪器柜{RNG.randint(1, 6)}", f"工位{RNG.randint(1, 20)}"],
                weights=[60, 25, 15])[0]
            r = RNG.random()
            if r < 0.60:
                keeper = by_name[f"lab_manager{mgr_no:02d}"]["user_id"]
            elif r < 0.85:
                keeper = RNG.choice(teachers)["user_id"]
            else:
                keeper = RNG.choice(lab_users)["user_id"]
            devices.append({
                "asset_code": f"{year}-{cat}-{seq[key]:04d}", "device_name": model["name"],
                "category_id": CAT_ID[cat], "model": model["model"], "serial_no": serial,
                "lab_id": lab_id, "department_id": dept_id, "keeper_user_id": keeper,
                "location": f"{building}{room} · {slot}", "purchase_date": purchase.isoformat(),
                "purchase_price": round(RNG.uniform(model["pmin"], model["pmax"]), 2),
                "manufacturer": model["manufacturer"],
                "warranty_until": (purchase + timedelta(days=1095)).isoformat(),
                "year": year,
            })
    return devices


def assign_status(devices):
    # 报废优先落在最老的设备上：按购置年升序取 44 台
    order = sorted(range(len(devices)), key=lambda i: (devices[i]["year"], RNG.random()))
    scrap = set(order[:44])
    rest = [d for i, d in enumerate(devices) if i not in scrap]
    pool = (["IN_USE"] * 556 + ["IN_STOCK"] * 96 + ["ON_LOAN"] * 64 + ["IN_MAINTENANCE"] * 40)
    assert len(pool) == len(rest)
    RNG.shuffle(pool)
    for d, st in zip(rest, pool):
        d["device_status"] = st
        d["status_reason"] = "故障停机待维修" if st == "IN_MAINTENANCE" else None
        d["remark"] = RNG.choice([
            "2023 年教学设备更新项目", "中央财政支持地方高校发展专项资金",
            "省级实验教学示范中心建设配套", "校企共建联合实验室设备",
        ]) if RNG.random() < 0.18 else None
    for i in scrap:
        d = devices[i]
        d["device_status"] = "SCRAPPED"
        d["status_reason"] = "使用年限届满，性能不满足教学要求"
        d["remark"] = d.get("remark")


def validate(devices, users):
    errs = []
    codes, serials = [d["asset_code"] for d in devices], [d["serial_no"] for d in devices]
    if len(devices) != 800:
        errs.append(f"设备数 {len(devices)} != 800")
    if len(set(codes)) != len(codes):
        errs.append("asset_code 重复")
    if len(set(serials)) != len(serials):
        errs.append("serial_no 重复")
    for d in devices:
        if not re.fullmatch(r"20\d{2}-[A-Z]{2}-\d{4}", d["asset_code"]):
            errs.append(f"编号格式异常 {d['asset_code']}")
            break
        if not (2014 <= d["year"] <= 2025) or d["purchase_price"] <= 0:
            errs.append("年份或价格异常")
            break
    per_lab = {}
    for d in devices:
        per_lab[d["lab_id"]] = per_lab.get(d["lab_id"], 0) + 1
    if set(per_lab) != set(range(1, 17)):
        errs.append("实验室未全覆盖")
    if min(per_lab.values()) < 40:
        errs.append(f"实验室设备过少: {per_lab}")
    uids = {u["user_id"] for u in users}
    if any(d["keeper_user_id"] not in uids for d in devices):
        errs.append("保管人不存在")
    dist = {}
    for d in devices:
        dist[d["device_status"]] = dist.get(d["device_status"], 0) + 1
    return errs, dist, per_lab


def q(v):
    if v is None:
        return "NULL"
    if isinstance(v, (int, float)):
        return str(v)
    return "'" + str(v).replace("\\", "\\\\").replace("'", "''") + "'"


def main():
    write = "--write" in sys.argv
    models_by_cat = load_models()
    new_users = build_users()
    users = [{"user_id": i, "user_name": u, "role_id": r} for u, _n, _d, r, _s, i in EXISTING] + new_users
    devices = build_devices(models_by_cat, users)
    assign_status(devices)
    errs, dist, per_lab = validate(devices, users)

    print(f"用户 {len(users)}（新增 {len(new_users)}）  实验室 {len(LABS)}  类别 {len(CATEGORIES)}  设备 {len(devices)}")
    print(f"状态 {dist}")
    print(f"每室 min={min(per_lab.values())} max={max(per_lab.values())}  型号 {len({d['model'] for d in devices})} 种")
    print("校验:", "通过" if not errs else errs)
    if errs:
        sys.exit(1)
    for d in devices[:8]:
        print("样例:", d["asset_code"], d["device_name"], d["model"], d["manufacturer"],
              d["purchase_price"], d["purchase_date"], d["location"], d["device_status"])
    if not write:
        return

    asset_tables = [
        "asset_safety_issue_attachment", "asset_safety_issue", "asset_safety_item", "asset_safety_check",
        "asset_inventory_discrepancy", "asset_inventory_item", "asset_inventory_task",
        "asset_calibration_record", "asset_calibration_plan",
        "asset_maintenance_record", "asset_maintenance_execution", "asset_maintenance_plan", "asset_maintenance_order",
        "asset_loan_return_inspection", "asset_loan_handover", "asset_loan",
        "asset_device_reservation", "asset_device_transfer", "asset_device_scrap", "asset_device_acceptance",
        "asset_device_custody", "asset_device_document", "asset_device", "asset_lab", "asset_category",
    ]

    s = ["-- 031 真实感主数据：清空旧种子，重建类别 / 实验室 / 人员",
         "-- 用途：为 800 台设备与后续业务流水提供真实感主数据；旧 60 台种子数据全部清空。",
         f"-- 影响表：{len(asset_tables)} 张 asset_* 表 + sys_user / sys_user_role",
         "-- 回滚：031_realistic_masterdata_rollback.sql（只回到空表；完整恢复请用 031 前的整库备份）",
         "-- 说明：一次性脚本，需在 SUT 停机时执行。", "SET NAMES utf8mb4;", "", "-- 1) 清空旧业务与主数据"]
    s += [f"DELETE FROM `{t}`;" for t in asset_tables]
    s += ["", "-- 2) 设备类别"]
    s += [("INSERT INTO `asset_category` (`category_id`,`category_code`,`category_name`,`parent_id`,`status`,`create_by`,`create_time`) "
           f"VALUES ({i},'{c}','{n}',0,'0','seed-031',NOW());") for i, (c, n) in enumerate(CATEGORIES, start=1)]
    s += ["", "-- 3) 既有账号改为真实姓名/部门"]
    s += [f"UPDATE `sys_user` SET `nick_name`='{n}', `dept_id`={d}, `sex`='{x}', `update_by`='seed-031', `update_time`=NOW() "
          f"WHERE `user_name`='{u}';" for u, n, d, _r, x, _i in EXISTING]
    s += ["", "-- 4) 新增人员（先建账号，实验室负责人才有 user_id）"]
    for p in new_users:
        phone = "1" + RNG.choice("3589") + f"{RNG.randint(0, 999999999):09d}"
        s.append("INSERT INTO `sys_user` (`user_id`,`dept_id`,`user_name`,`nick_name`,`user_type`,`email`,`phonenumber`,"
                 "`sex`,`avatar`,`password`,`status`,`del_flag`,`create_by`,`create_time`,`remark`) "
                 f"VALUES ({p['user_id']},{p['dept_id']},'{p['user_name']}','{p['nick_name']}','00',"
                 f"'{p['user_name']}@sxhs.edu.cn','{phone}','{p['sex']}','','{STOCK_HASH}','0','0','seed-031',NOW(),'seed');")
        s.append(f"INSERT INTO `sys_user_role` (`user_id`,`role_id`) VALUES ({p['user_id']},{p['role_id']});")
    s += ["", "-- 5) 实验室（负责人变量在此处解析）"]
    s += [f"SET @mgr_{m:02d} = (SELECT user_id FROM sys_user WHERE user_name='lab_manager{m:02d}');"
          for m in range(1, 17)]
    for i, (code, name, building, floor, room, dept, mgr, _p, _c) in enumerate(LABS, start=1):
        phone = "1" + RNG.choice("3589") + f"{RNG.randint(0, 999999999):09d}"
        s.append("INSERT INTO `asset_lab` (`lab_id`,`lab_code`,`lab_name`,`building`,`floor_no`,`manager_user_id`,"
                 "`contact_phone`,`status`,`create_by`,`create_time`) "
                 f"VALUES ({i},'{code}','{name}','{building}','{floor}',@mgr_{mgr:02d},'{phone}','0','seed-031',NOW());")
    (OUT / "031_realistic_masterdata.sql").write_text("\n".join(s) + "\n", encoding="utf-8", newline="\n")

    d = ["-- 032 真实感设备台账：800 台",
         "-- 用途：覆盖 16 个实验室、8 个类别、65 种真实仪器型号；编号/价格/日期/位置按规则生成。",
         "-- 影响表：asset_device", "-- 回滚：032_realistic_devices_rollback.sql",
         "SET NAMES utf8mb4;", ""]
    cols = ("`device_id`,`asset_code`,`device_name`,`category_id`,`model`,`serial_no`,`lab_id`,`department_id`,"
            "`keeper_user_id`,`location`,`purchase_date`,`purchase_price`,`device_status`,`status_reason`,"
            "`manufacturer`,`warranty_until`,`remark`,`create_by`,`create_time`")
    for i, x in enumerate(devices, start=1):
        d.append(f"INSERT INTO `asset_device` ({cols}) VALUES ({i},{q(x['asset_code'])},{q(x['device_name'])},"
                 f"{x['category_id']},{q(x['model'])},{q(x['serial_no'])},{x['lab_id']},{x['department_id']},"
                 f"{x['keeper_user_id']},{q(x['location'])},{q(x['purchase_date'])},{x['purchase_price']},"
                 f"{q(x['device_status'])},{q(x['status_reason'])},{q(x['manufacturer'])},"
                 f"{q(x['warranty_until'])},{q(x['remark'])},'seed-032',NOW());")
    (OUT / "032_realistic_devices.sql").write_text("\n".join(d) + "\n", encoding="utf-8", newline="\n")

    (OUT / "031_realistic_masterdata_rollback.sql").write_text(
        "-- 031-R 回滚：清空资产表并删除 031 新增人员（旧种子需用整库备份恢复）\nSET NAMES utf8mb4;\n"
        + "".join(f"DELETE FROM `{t}`;\n" for t in asset_tables)
        + "".join(f"DELETE FROM `sys_user_role` WHERE `user_id`={p['user_id']};\n" for p in new_users)
        + "".join(f"DELETE FROM `sys_user` WHERE `user_id`={p['user_id']};\n" for p in new_users),
        encoding="utf-8", newline="\n")
    (OUT / "032_realistic_devices_rollback.sql").write_text(
        "-- 032-R 回滚：清空设备台账\nSET NAMES utf8mb4;\nDELETE FROM `asset_device`;\n",
        encoding="utf-8", newline="\n")
    print("已写入 031 / 032 及回滚脚本")


if __name__ == "__main__":
    main()

