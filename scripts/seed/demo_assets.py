"""P12 演示数据集 —— 历史接续资产（LEGACY）、档案、实物配件、使用资格、实验室成员。

这一层只描述“已经存在的资产”，不编造采购/验收/财务凭证（business-spec §5.4 历史补录口径）：

* `source_type=LEGACY`，`source_unit_id` 为 NULL（唯一索引允许多个 NULL），
  来源链字段全部为空 —— 与 P4「历史补录不编造采购」一致；
* 仍写真实 `asset_device_custody` 历史（来源 `LEGACY`），保证“保管责任可追溯”；
* 技术状态/生命周期/保管/限制投影自洽：
  * `RETIRED` → `device_status=SCRAPPED`、`service_status=STOPPED`；
  * `DISPOSAL_PENDING` → 仍 `REGISTERED` 台账行，但服务状态被处置/盘亏阻断；
  * 有未结借用 → `device_status=ON_LOAN`；有实物维修占用 → `IN_MAINTENANCE`。

文件（P11）：每台设备至少 1 份 MANUAL（TECH，借用者可读）；新购资产另有
CONTRACT / INVOICE / FINANCE（SENSITIVE），处置资产另有 DISPOSAL 凭证。
配件独立成行（`asset_device_accessory` + `asset_accessory_event`），不用
`document.accessory_quantity` 冒充实物台账。
"""

from __future__ import annotations

from demo_core import Context, DD, D, money
from demo_files import manual_document, sensitive_document

DEV_BASE = 8010
DOC = 19001
ACC = 20001
ACCE = 20101
GRANT = 21001
MEMBER = 22001
CUSTODY_HIST = 15201

#: (device_id, 资产编号, 名称, 分类, 实验室, 保管人账号, 位置, 原值, 购置日, 服务状态, 兼容状态,
#:  开放范围, 是否需校准, 校准有效期, 生命周期)
LEGACY = [
    (8010, "JY2024-0010", "数字示波器", 1, 1, "teacher04", "A1-01 台位", "32000.00", DD(2024, 3, 12), "READY", "ON_LOAN", "LAB", 0, None, "REGISTERED"),
    (8011, "JY2024-0011", "频谱分析仪", 1, 2, "teacher10", "A2-02 台位", "86000.00", DD(2024, 4, 8), "READY", "ON_LOAN", "COLLEGE", 0, None, "REGISTERED"),
    (8012, "JY2024-0012", "直流稳压电源", 1, 1, "teacher18", "A1-03 台位", "6800.00", DD(2024, 5, 20), "READY", "ON_LOAN", "LAB", 0, None, "REGISTERED"),
    (8013, "JY2024-0013", "逻辑分析仪", 1, 1, "teacher20", "A1-04 台位", "11800.00", DD(2024, 6, 2), "READY", "ON_LOAN", "LAB", 0, None, "REGISTERED"),
    (8014, "JY2024-0014", "恒温培养箱", 7, 1, "teacher04", "A1-05 台位", "18900.00", DD(2024, 7, 15), "FAULT", "FAULT", "LAB", 0, None, "REGISTERED"),
    (8015, "JY2024-0015", "高速离心机", 7, 1, "teacher09", "A1-06 台位", "26500.00", DD(2024, 8, 6), "FAULT", "IN_MAINTENANCE", "LAB", 0, None, "REGISTERED"),
    (8016, "JY2024-0016", "电子天平", 7, 1, "teacher18", "A1-07 台位", "15600.00", DD(2024, 9, 1), "READY", "IN_USE", "LAB", 0, None, "REGISTERED"),
    (8017, "JY2024-0017", "数字万用表", 1, 1, "teacher20", "A1-08 台位", "4600.00", DD(2024, 9, 18), "READY", "IN_USE", "LAB", 0, None, "REGISTERED"),
    (8018, "JY2024-0018", "紫外可见分光光度计", 5, 2, "teacher10", "A2-03 台位", "47000.00", DD(2024, 2, 20), "READY", "IN_USE", "COLLEGE", 0, None, "REGISTERED"),
    (8019, "JY2024-0019", "马弗炉", 7, 2, "teacher10", "A2-04 台位", "42000.00", DD(2024, 3, 5), "FAULT", "IN_USE", "COLLEGE", 0, None, "REGISTERED"),
    (8020, "JY2024-0020", "超纯水机", 7, 2, "teacher10", "A2-05 台位", "38000.00", DD(2024, 4, 11), "STOPPED", "IN_USE", "COLLEGE", 0, None, "DISPOSAL_PENDING"),
    (8021, "JY2024-0021", "便携式气体检测仪", 5, 2, "teacher10", "A2-06 台位", "9200.00", DD(2024, 5, 6), "STOPPED", "IN_USE", "COLLEGE", 0, None, "DISPOSAL_PENDING"),
    (8022, "JY2024-0022", "噪声剂量计", 5, 2, "teacher10", "A2-07 台位", "7600.00", DD(2024, 6, 19), "READY", "IN_USE", "COLLEGE", 0, None, "REGISTERED"),
    (8023, "JY2024-0023", "温湿度记录仪", 5, 2, "teacher10", "A2-08 台位", "3200.00", DD(2024, 7, 1), "READY", "IN_USE", "COLLEGE", 0, None, "REGISTERED"),
    (8024, "JY2025-0024", "矢量网络分析仪", 2, 3, "teacher02", "A3-01 台位", "128000.00", DD(2025, 1, 9), "READY", "IN_USE", "UNIVERSITY", 0, None, "REGISTERED"),
    (8025, "JY2025-0025", "可编程信号发生器", 1, 3, "teacher02", "A3-02 台位", "56000.00", DD(2025, 2, 14), "READY", "IN_USE", "UNIVERSITY", 0, None, "REGISTERED"),
    (8026, "JY2025-0026", "光谱辐射计", 3, 3, "teacher11", "A3-03 台位", "74000.00", DD(2025, 3, 3), "READY", "IN_USE", "UNIVERSITY", 0, None, "REGISTERED"),
    (8027, "JY2025-0027", "红外热像仪", 3, 3, "teacher11", "A3-04 台位", "32000.00", DD(2025, 4, 7), "READY", "IN_USE", "UNIVERSITY", 0, None, "REGISTERED"),
    (8028, "JY2025-0028", "激光功率计", 3, 3, "teacher13", "A3-05 台位", "18600.00", DD(2025, 5, 12), "STOPPED", "IN_USE", "UNIVERSITY", 0, None, "REGISTERED"),
    (8029, "JY2025-0029", "GPU 计算服务器", 2, 4, "teacher18", "A4-01 机柜", "96000.00", DD(2025, 6, 1), "READY", "IN_USE", "LAB", 0, None, "REGISTERED"),
    (8030, "JY2025-0030", "万能材料试验机", 4, 4, "teacher18", "A4-02 台位", "156000.00", DD(2025, 7, 8), "MAINTENANCE", "IN_MAINTENANCE", "LAB", 0, None, "REGISTERED"),
    (8031, "JY2025-0031", "盐雾试验箱", 4, 4, "teacher18", "A4-03 台位", "72000.00", DD(2025, 8, 15), "READY", "IN_USE", "LAB", 0, None, "REGISTERED"),
    (8032, "JY2025-0032", "洛氏硬度计", 4, 4, "teacher18", "A4-04 台位", "28600.00", DD(2025, 9, 2), "READY", "IN_USE", "LAB", 0, None, "REGISTERED"),
    (8033, "JY2025-0033", "动态扭矩传感器", 4, 4, "teacher18", "A4-05 台位", "19800.00", DD(2025, 10, 10), "READY", "IN_USE", "LAB", 0, None, "REGISTERED"),
    (8034, "JY2025-0034", "金相显微镜", 3, 5, "teacher20", "A5-01 台位", "63000.00", DD(2025, 1, 20), "READY", "IN_USE", "COLLEGE", 0, None, "REGISTERED"),
    (8035, "JY2025-0035", "原子吸收分光光度计", 6, 5, "teacher20", "A5-02 台位", "128000.00", DD(2025, 2, 25), "READY", "IN_USE", "COLLEGE", 1, DD(2026, 11, 15), "REGISTERED"),
    (8036, "JY2025-0036", "气相色谱仪", 6, 5, "teacher20", "A5-03 台位", "142000.00", DD(2025, 3, 30), "READY", "IN_USE", "COLLEGE", 1, DD(2026, 12, 20), "REGISTERED"),
    (8037, "JY2025-0037", "液相色谱仪", 6, 5, "teacher20", "A5-04 台位", "156000.00", DD(2025, 4, 22), "STOPPED", "IN_USE", "COLLEGE", 1, DD(2026, 10, 1), "REGISTERED"),
    (8038, "JY2025-0038", "示波器校准仪", 1, 6, "teacher03", "B6-01 台位", "88000.00", DD(2025, 5, 18), "READY", "IN_USE", "COLLEGE", 0, None, "REGISTERED"),
    (8039, "JY2025-0039", "多功能信号分析仪", 1, 6, "teacher03", "B6-02 台位", "76000.00", DD(2025, 6, 24), "READY", "IN_USE", "COLLEGE", 0, None, "REGISTERED"),
    (8040, "JY2025-0040", "高速数据采集卡", 2, 6, "teacher03", "B6-03 台位", "24500.00", DD(2025, 7, 30), "READY", "IN_USE", "COLLEGE", 0, None, "REGISTERED"),
    (8041, "JY2025-0041", "工业控制计算机", 2, 8, "teacher17", "B8-03 台位", "31000.00", DD(2025, 8, 12), "READY", "IN_USE", "COLLEGE", 0, None, "REGISTERED"),
    (8042, "JY2023-0042", "老旧频谱分析仪", 1, 7, "teacher08", "B7-02 台位", "42000.00", DD(2023, 5, 9), "STOPPED", "SCRAPPED", "COLLEGE", 0, None, "RETIRED"),
    (8043, "JY2023-0043", "老旧信号发生器", 1, 8, "teacher17", "B8-01 台位", "28000.00", DD(2023, 9, 1), "STOPPED", "IN_USE", "COLLEGE", 0, None, "DISPOSAL_PENDING"),
    (8044, "JY2025-0044", "可编程电子负载", 1, 8, "teacher17", "B8-02 台位", "16800.00", DD(2025, 9, 9), "STOPPED", "IN_USE", "COLLEGE", 0, None, "REGISTERED"),
    (8045, "JY2025-0045", "直流电子负载", 1, 9, "teacher17", "B9-01 台位", "14200.00", DD(2025, 10, 15), "READY", "IN_USE", "COLLEGE", 0, None, "REGISTERED"),
    (8046, "JY2025-0046", "高低温环境试验箱", 5, 10, "teacher02", "E10-01 台位", "88000.00", DD(2025, 11, 3), "READY", "IN_USE", "UNIVERSITY", 0, None, "REGISTERED"),
    (8047, "JY2025-0047", "便携式气体分析仪", 5, 10, "teacher11", "E10-02 台位", "26000.00", DD(2025, 12, 1), "READY", "IN_USE", "UNIVERSITY", 0, None, "REGISTERED"),
    (8048, "JY2026-0048", "水质多参数分析仪", 5, 11, "teacher13", "E11-01 台位", "34000.00", DD(2026, 1, 12), "READY", "IN_USE", "UNIVERSITY", 0, None, "REGISTERED"),
    (8049, "JY2026-0049", "大气采样器", 5, 12, "teacher14", "E12-01 台位", "12800.00", DD(2026, 2, 20), "READY", "IN_USE", "UNIVERSITY", 0, None, "REGISTERED"),
    (8050, "JY2026-0050", "精密光学平台", 3, 13, "technician02", "F13-01 台位", "58000.00", DD(2026, 3, 8), "READY", "IN_USE", "RESTRICTED", 0, None, "REGISTERED"),
    (8051, "JY2026-0051", "半导体激光器", 3, 14, "lab_manager14", "F14-01 台位", "45000.00", DD(2026, 4, 16), "READY", "IN_USE", "LAB", 0, None, "REGISTERED"),
    (8052, "JY2026-0052", "物理实验套件", 7, 15, "lab_manager15", "G15-01 台位", "9800.00", DD(2026, 5, 6), "READY", "IN_USE", "LAB", 0, None, "REGISTERED"),
    (8053, "JY2026-0053", "化学通风柜", 7, 16, "lab_manager16", "G16-01 台位", "22000.00", DD(2026, 6, 11), "READY", "IN_USE", "LAB", 0, None, "REGISTERED"),
]


def build(ctx: Context) -> dict:
    m = ctx.master
    u = m.u
    doc_id, acc_id, acc_event, grant_id, member_id, hist_id = DOC, ACC, ACCE, GRANT, MEMBER, CUSTODY_HIST
    out = {"documents": 0, "accessories": 0, "grants": 0, "members": 0}

    # ---------------------------------------------------------------- 历史资产
    for (dev, code, name, cat, lab, keeper_name, loc, price, pdate, service, dev_status,
         scope, cal_req, cal_until, lifecycle) in LEGACY:
        keeper = u(keeper_name)
        created = D(2024, 1, 5, 9, 0) if pdate.year == 2024 else D(pdate.year, 1, 5, 9, 0)
        ctx.add("asset_device",
                device_id=dev, asset_code=code, device_name=name, category_id=cat,
                model="%s-%d" % (name[:4], dev), serial_no="LEG-SN-%d" % dev, lab_id=lab,
                department_id=m.dept_of_lab(lab), keeper_user_id=keeper, location=loc,
                purchase_date=pdate, purchase_price=money(price), device_status=dev_status,
                source_type="LEGACY", source_unit_id=None, source_acceptance_id=None,
                source_procurement_id=None, source_contract_id=None, source_purchase_id=None,
                purchase_version_id=None, registration_id=None, lifecycle_status=lifecycle,
                service_status=service, custody_status="RECEIVED", open_scope=scope,
                open_scope_note=("专项授权使用（RESTRICTED，仅设备所属实验室负责人可授予）"
                                 if scope == "RESTRICTED" else "历史接续资产的默认开放范围"),
                calibration_required=cal_req, calibration_valid_until=cal_until, version=1,
                status_reason=("历史接续；当前状态按台账与未结业务投影"
                               if lifecycle == "REGISTERED" else
                               ("已处置核销退出" if lifecycle == "RETIRED" else "处置/盘亏进行中，暂停使用")),
                manufacturer="历史供应商（未登记）", warranty_until=None,
                remark="历史补录，不编造采购/验收/财务凭证",
                create_by="demo-legacy", create_time=created,
                update_by="demo-legacy", update_time=created, del_flag="0")
        ctx.add_device(dict(device_id=dev, asset_code=code, name=name,
                            model="%s-%d" % (name[:4], dev), category=cat, lab=lab,
                            keeper=keeper, location=loc, source="LEGACY",
                            purchase_date=str(pdate), price=price,
                            manufacturer="历史供应商（未登记）", lifecycle=lifecycle,
                            service=service, custody="RECEIVED"))
        # 历史保管：一条 LEGACY 来源的已有生效记录
        ctx.add("asset_device_custody",
                custody_id=hist_id, device_id=dev, from_lab_id=None, to_lab_id=lab,
                from_location=None, to_location=loc, from_keeper_user_id=None,
                to_keeper_user_id=keeper, source_type="LEGACY", source_id=None,
                source_code=None, change_reason="历史接续：既有保管关系",
                changed_by=keeper, changed_at=created, remark="迁移保留")
        hist_id += 1

    # ---------------------------------------------------------------- 档案（每台 ≥1 MANUAL）
    for info in ctx.devices:
        spec = manual_document(info["device_id"], info["asset_code"], info["name"], info["model"])
        ctx.files.append(spec)
        ctx.add("asset_device_document",
                document_id=doc_id, device_id=info["device_id"], document_type="MANUAL",
                access_level="TECH", document_name="使用说明书_%s.pdf" % info["asset_code"],
                storage_path=spec.key, file_size=spec.size, file_hash=spec.sha256,
                content_type=spec.content_type, accessory_quantity=None,
                description="随机技术说明书（TECH：获准使用者可读）",
                uploaded_by=info["keeper"], uploaded_at=D(2026, 1, 10, 10, 0),
                enabled="0", del_flag="0", create_by="demo-doc", create_time=D(2026, 1, 10, 10, 0),
                update_by="demo-doc", update_time=D(2026, 1, 10, 10, 0), remark=None)
        doc_id += 1
        out["documents"] += 1

    # 新购资产：合同/发票/财务凭证（SENSITIVE）
    for dev in (8001, 8002, 8003, 8004):
        info = ctx.device(dev)
        for kind, dtype, label in (("CONTRACT", "CONTRACT", "采购合同"),
                                   ("INVOICE", "INVOICE", "供应商发票"),
                                   ("FINANCE", "FINANCE", "财务入账凭证")):
            spec = sensitive_document(dev, info["asset_code"], kind)
            ctx.files.append(spec)
            ctx.add("asset_device_document",
                    document_id=doc_id, device_id=dev, document_type=dtype,
                    access_level="SENSITIVE", document_name="%s_%s.%s" % (
                        label, info["asset_code"], "png" if spec.key.endswith(".png") else "pdf"),
                    storage_path=spec.key, file_size=spec.size, file_hash=spec.sha256,
                    content_type=spec.content_type, accessory_quantity=None,
                    description="敏感档案：合同/发票/财务凭证（仅授权岗位）",
                    uploaded_by=u("ai_are_clerk101"), uploaded_at=D(2026, 9, 30, 10, 0),
                    enabled="0", del_flag="0", create_by="demo-doc",
                    create_time=D(2026, 9, 30, 10, 0), update_by="demo-doc",
                    update_time=D(2026, 9, 30, 10, 0), remark=None)
            doc_id += 1
            out["documents"] += 1

    # 已退出资产：处置凭证
    info = ctx.device(8042)
    spec = sensitive_document(8042, info["asset_code"], "DISPOSAL")
    ctx.files.append(spec)
    ctx.add("asset_device_document",
            document_id=doc_id, device_id=8042, document_type="DISPOSAL",
            access_level="SENSITIVE", document_name="处置交接凭证_%s.pdf" % info["asset_code"],
            storage_path=spec.key, file_size=spec.size, file_hash=spec.sha256,
            content_type=spec.content_type, accessory_quantity=None,
            description="实物交接与核销凭证（敏感档案）", uploaded_by=u("ai_are_schclerk"),
            uploaded_at=D(2026, 9, 28, 10, 0), enabled="0", del_flag="0",
            create_by="demo-doc", create_time=D(2026, 9, 28, 10, 0),
            update_by="demo-doc", update_time=D(2026, 9, 28, 10, 0), remark=None)
    doc_id += 1
    out["documents"] += 1

    # ---------------------------------------------------------------- 实物配件（独立台账 + 事件）
    accessory_plan = [
        # device, name, spec, qty, status, source_type, source_id, source_code, note
        (8001, "无源探头", "500MHz 10:1", 2, "OK", "REGISTRATION", 5101, "JZ2026-1001", "建账配件清单"),
        (8001, "电源线", "国标 16A", 1, "OK", "REGISTRATION", 5101, "JZ2026-1001", "建账配件清单"),
        (8002, "无源探头", "500MHz 10:1", 2, "OK", "REGISTRATION", 5102, "JZ2026-1002", "建账配件清单"),
        (8003, "便携包", "原厂", 1, "OK", "REGISTRATION", 5103, "JZ2026-1003", "建账配件清单"),
        (8004, "USB 数据线", "Type-C", 1, "OK", "REGISTRATION", 5105, "JZ2026-1005", "建账配件清单"),
        (8010, "电源适配器", "12V/3A", 1, "OK", "LOAN", 11001, "JJ2026-0001", "借出交接核对"),
        (8015, "防护罩", "原厂", 1, "MISSING", "MAINTENANCE", 12002, "WX2026-0002", "维修交回时缺件"),
        (8019, "密封圈", "耐高温", 2, "DAMAGED", "LOAN", 11008, "JJ2026-0008", "异常归还，转维修"),
        (8042, "高频电缆", "SMA 1m", 1, "OK", "DISPOSAL", 17001, "CZ2026-0001", "随设备交回", D(2026, 9, 28, 15, 0)),
    ]
    for item in accessory_plan:
        dev, name, spec_text, qty, status, stype, sid, scode, note = item[:9]
        disposed_at = item[9] if len(item) > 9 else None
        ctx.add("asset_device_accessory",
                accessory_id=acc_id, device_id=dev, accessory_name=name, spec=spec_text,
                quantity=qty, unit="件", status=status, checked_at=D(2026, 9, 30, 15, 0),
                checked_by=u("ai_are_clerk101"), remark=note, source_type=stype,
                source_id=sid, source_code=scode, version=1, update_by="demo-asset",
                update_time=D(2026, 9, 30, 15, 0),
                disposed_at=disposed_at,
                disposed_reason="随设备处置交回" if disposed_at else None,
                del_flag="0", create_time=D(2026, 9, 24, 9, 0))
        action = "DISPOSE" if disposed_at else ("CHECK" if status != "OK" else "REGISTER")
        ctx.add("asset_accessory_event",
                event_id=acc_event, accessory_id=acc_id, device_id=dev, action=action,
                before_quantity=qty, after_quantity=0 if action == "DISPOSE" else qty,
                source_type=stype, source_id=sid, source_code=scode,
                operator_user_id=u("ai_are_clerk101"), operator_name="学院资产管理员（信息）",
                note=note, occurred_at=D(2026, 9, 30, 15, 0),
                create_time=D(2026, 9, 30, 15, 0))
        acc_id += 1
        acc_event += 1
        out["accessories"] += 1

    # ---------------------------------------------------------------- 使用资格（RESTRICTED）
    ctx.add("asset_device_access_grant",
            grant_id=grant_id, device_id=8050, user_id=u("teacher02"),
            valid_from=DD(2026, 1, 1), valid_to=DD(2027, 12, 31), status="ACTIVE", seq=0,
            granted_by=m.manager_of(13), granted_at=D(2026, 3, 9, 10, 0), revoked_by=None,
            revoked_at=None, reason="跨学院合作课题需要使用精密光学平台",
            version=1, create_by="lab_manager13", create_time=D(2026, 3, 9, 10, 0),
            update_by="lab_manager13", update_time=D(2026, 3, 9, 10, 0))
    out["grants"] += 1
    grant_id += 1
    ctx.add("asset_device_access_grant",
            grant_id=grant_id, device_id=8050, user_id=u("student01"),
            valid_from=DD(2026, 3, 1), valid_to=DD(2026, 6, 30), status="REVOKED",
            seq=grant_id, granted_by=m.manager_of(13), granted_at=D(2026, 3, 1, 9, 0),
            revoked_by=m.manager_of(13), revoked_at=D(2026, 7, 1, 9, 0),
            reason="课程结束，授权到期撤销", version=2, create_by="lab_manager13",
            create_time=D(2026, 3, 1, 9, 0), update_by="lab_manager13",
            update_time=D(2026, 7, 1, 9, 0))
    out["grants"] += 1
    grant_id += 1

    # ---------------------------------------------------------------- 实验室成员关系
    member_plan = [
        (1, "student01", "STUDENT"), (1, "student03", "STUDENT"), (1, "student04", "STUDENT"),
        (1, "teacher04", "MEMBER"), (1, "teacher09", "MEMBER"),
        (2, "student02", "STUDENT"), (2, "student06", "STUDENT"), (2, "teacher10", "MEMBER"),
        (3, "student05", "STUDENT"), (3, "teacher02", "MEMBER"),
        (4, "student07", "STUDENT"), (4, "teacher18", "MEMBER"),
        (5, "student08", "STUDENT"), (5, "teacher20", "MEMBER"),
        (6, "student12", "STUDENT"), (6, "teacher03", "MEMBER"),
        (7, "student14", "STUDENT"), (7, "teacher08", "MEMBER"),
        (8, "student16", "STUDENT"), (8, "teacher17", "MEMBER"),
        (9, "student18", "STUDENT"), (10, "student20", "STUDENT"),
        (11, "student22", "STUDENT"), (12, "student24", "STUDENT"),
        (13, "student26", "STUDENT"), (13, "teacher02", "MEMBER"),
        (14, "student28", "STUDENT"), (15, "student30", "STUDENT"),
        (16, "student32", "STUDENT"),
    ]
    for lab, user_name, mtype in member_plan:
        ctx.add("asset_lab_member",
                member_id=member_id, lab_id=lab, user_id=u(user_name), member_type=mtype,
                valid_from=DD(2025, 9, 1), valid_to=None, status="0",
                source_grant_id=None, remark="演示用实验室成员关系", create_by="demo-member",
                create_time=D(2025, 9, 1, 9, 0), update_by="demo-member",
                update_time=D(2025, 9, 1, 9, 0), del_flag="0")
        member_id += 1
        out["members"] += 1

    ctx.scenario("A09", "预约：SUBMITTED / APPROVED 占位 / 相邻半开区间 / 重叠被拒（设备 8024/8023/8025）",
                 reservation="YY2026-0001..0007")
    ctx.scenario("A10", "借用：SUBMITTED/APPROVED/HANDOVER_PENDING/BORROWED/RETURN_PENDING/"
                        "RETURNED/RETURN_EXCEPTION/逾期/CLOSED_LOSS", loan="JJ2026-0001..0012")
    ctx.scenario("A11", "档案：每台 MANUAL(TECH) + 新购资产 CONTRACT/INVOICE/FINANCE(SENSITIVE)",
                 documents="documents=%d" % out["documents"])
    ctx.scenario("A12", "配件：REGISTRATION/MAINTENANCE/LOAN/DISPOSAL 来源事件 + OK/MISSING/DAMAGED",
                 accessories="accessories=%d" % out["accessories"])
    ctx.scenario("A13", "受限设备：8050 RESTRICTED 仅 teacher02 有效授权；student01 曾授权已撤销",
                 device="JY2026-0050")
    ctx.ref("device", "retired", "JY2023-0042")
    return out
