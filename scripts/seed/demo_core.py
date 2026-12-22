"""P12 演示数据集 —— 公共核心（连接、表结构校验、时间基准、主数据、校验和）。

这个模块只做四件事，业务生成全部在 `demo_purchase.py` / `demo_assets.py` / `demo_ops.py`：

1. **只读地**加载 `.local/env.json`（root 账号，进程内使用，任何日志都不打印口令）；
2. 从 `information_schema` 读取真实列定义，`Context.add()` 在内存阶段就校验
   「列名存在 + NOT NULL 无默认值的列必须给值」，避免凭想象写列名（AGENTS.md 规则 1）；
3. 提供固定时间基准 `2026-12-01 09:00`，**禁止 now()/date.today()**——两次生成必须逐字节一致；
4. 提供逐表内容校验和（按主键排序、逐行 JSON 规范化后 SHA-256），供幂等对比使用。

设计口径（与 task-3 / business-spec §10 对齐）：

* 目标库只有一个：`ry_asset_verify_20261122`（source_db）。其它 3 个环境库由快照派生，
  本模块任何函数都不会连接它们。
* 业务行全部使用**固定主键**（见各 domain 模块的 ID 段），因此重复执行不会漂移；
  自增列也显式赋值，`AUTO_INCREMENT` 会随最大 ID 前进，但内容不受影响。
* 清空只针对 `WIPE_ORDER` 白名单；`PRESERVE` 里的主数据一律不动。
"""

from __future__ import annotations

import hashlib
import json
import pathlib
from datetime import date, datetime
from decimal import Decimal

import pymysql

# --------------------------------------------------------------------------- 路径与常量

PKG_DIR = pathlib.Path(__file__).resolve().parent
PROJECT_ROOT = PKG_DIR.parents[1]
DEFAULT_ENV = PROJECT_ROOT / ".local" / "env.json"
DEFAULT_UPLOADS = PROJECT_ROOT / ".local" / "aredesign" / "demo-uploads"
EVIDENCE_DIR = PROJECT_ROOT / ".local" / "aredesign" / "evidence"

SOURCE_DB = "ry_asset_verify_20261122"

#: 固定时间基准。所有业务时间都用 `D()/DD()` 从这里推，不允许 now()。
BASE = datetime(2026, 12, 1, 9, 0, 0)


def D(year: int, month: int, day: int, hour: int = 9, minute: int = 0, second: int = 0) -> datetime:
    """绝对业务时间（不带时区），用于所有 datetime 列。"""
    return datetime(year, month, day, hour, minute, second)


def DD(year: int, month: int, day: int) -> date:
    """绝对业务日期，用于所有 date 列。"""
    return date(year, month, day)


def money(value) -> Decimal:
    return Decimal(str(value)).quantize(Decimal("0.01"))


#: 演示经费项目 1 的核准额度。**常量写入，不从旧库读**：
#: 验收用例会反复建 1—3 万级购置/合同，演示项目必须留出可验收额度；
#: 业务占用仍按预占行绝对重算（reserved 224999.99 + committed 180000.00）。
FUND_APPROVED = money("2000000.00")


# --------------------------------------------------------------------------- 表白名单

#: 清空顺序：先子后父，全部是 A 业务表。
#: 不在这里的表一律不动 —— sys_*、asset_college/lab/category/supplier/fund_project/
#: approval_policy/business_grant*/role_migration、实验室 17/18、ai_are_* 账号都保留。
WIPE_ORDER = (
    "asset_command_receipt",
    "asset_use_event",
    "asset_usage_record",
    "asset_device_occupancy",
    "asset_loan_extension",
    "asset_loan_document",
    "asset_loan_return_inspection",
    "asset_loan_handover",
    "asset_loan",
    "asset_device_reservation",
    "asset_maintenance_task_review",
    "asset_maintenance_task",
    "asset_maintenance_execution",
    "asset_maintenance_budget_version",
    "asset_maintenance_record",
    "asset_maintenance_order",
    "asset_maintenance_plan",
    "asset_calibration_record",
    "asset_calibration_plan",
    "asset_device_transfer",
    "asset_custody_change",
    "asset_device_custody",
    "asset_inventory_evidence",
    "asset_inventory_pending_loss",
    "asset_inventory_discrepancy",
    "asset_inventory_item_drift",
    "asset_inventory_item",
    "asset_inventory_event",
    "asset_inventory_task",
    "asset_disposal_handover",
    "asset_disposal_event",
    "asset_disposal",
    "asset_safety_issue_attachment",
    "asset_safety_impact",
    "asset_safety_issue_event",
    "asset_safety_issue",
    "asset_safety_check",
    "asset_device_document",
    "asset_accessory_event",
    "asset_device_accessory",
    "asset_device_access_grant",
    "asset_device_restriction",
    "asset_device_hold",
    "asset_acceptance_opinion",
    "asset_acceptance_member",
    "asset_device_acceptance",
    "asset_registration_event",
    "asset_registration",
    "asset_registration_candidate",
    "asset_finance_record",
    "asset_receipt_unit",
    "asset_receipt",
    "asset_contract_line",
    "asset_contract",
    "asset_procurement_event",
    "asset_procurement",
    "asset_argument_member",
    "asset_purchase_argument",
    "asset_approval_event",
    "asset_approval_task",
    "asset_approval_instance",
    "asset_approval_delegate",
    "asset_purchase_line",
    "asset_purchase_version",
    "asset_purchase",
    "asset_fund_reservation",
    "asset_device_scrap",      # P9 之前的旧报废表：旧演示行留着只会变成孤儿
    "asset_device",
    "asset_lab_member",
)

#: 必须保留、且在生成前后要做「未变化」断言的主数据表。
PRESERVE = (
    "sys_user",
    "sys_role",
    "sys_user_role",
    "sys_dept",
    "asset_college",
    "asset_lab",
    "asset_category",
    "asset_supplier",
    "asset_fund_project",
    "asset_approval_policy",
    "asset_business_grant",
    "asset_business_grant_role",
    "asset_safety_item",
)

#: 生成后要算校验和的表（= WIPE_ORDER ∪ 我们改写的 asset_fund_project）。
SIGNATURE_TABLES = tuple(sorted(set(WIPE_ORDER) | {"asset_fund_project"}))

#: 业务表主键列（校验和排序用）。
PK = {
    "asset_command_receipt": "receipt_id",
    "asset_use_event": "event_id",
    "asset_usage_record": "usage_id",
    "asset_device_occupancy": "occupancy_id",
    "asset_loan_extension": "extension_id",
    "asset_loan_return_inspection": "inspection_id",
    "asset_loan_handover": "handover_id",
    "asset_loan_document": "document_id",
    "asset_loan": "loan_id",
    "asset_device_reservation": "reservation_id",
    "asset_maintenance_task_review": "review_id",
    "asset_maintenance_task": "task_id",
    "asset_maintenance_execution": "execution_id",
    "asset_maintenance_budget_version": "budget_id",
    "asset_maintenance_record": "record_id",
    "asset_maintenance_order": "order_id",
    "asset_maintenance_plan": "plan_id",
    "asset_calibration_record": "record_id",
    "asset_calibration_plan": "plan_id",
    "asset_device_transfer": "transfer_id",
    "asset_custody_change": "change_id",
    "asset_device_custody": "custody_id",
    "asset_inventory_evidence": "evidence_id",
    "asset_inventory_pending_loss": "loss_id",
    "asset_inventory_discrepancy": "discrepancy_id",
    "asset_inventory_item_drift": "drift_id",
    "asset_inventory_item": "item_id",
    "asset_inventory_event": "event_id",
    "asset_inventory_task": "task_id",
    "asset_disposal_handover": "handover_id",
    "asset_disposal_event": "event_id",
    "asset_disposal": "disposal_id",
    "asset_safety_issue_attachment": "attachment_id",
    "asset_safety_impact": "impact_id",
    "asset_safety_issue_event": "event_id",
    "asset_safety_issue": "issue_id",
    "asset_safety_check": "check_id",
    "asset_device_document": "document_id",
    "asset_accessory_event": "event_id",
    "asset_device_accessory": "accessory_id",
    "asset_device_access_grant": "grant_id",
    "asset_device_restriction": "restriction_id",
    "asset_device_hold": "hold_id",
    "asset_acceptance_opinion": "opinion_id",
    "asset_acceptance_member": "member_id",
    "asset_device_acceptance": "acceptance_id",
    "asset_registration_event": "event_id",
    "asset_registration": "registration_id",
    "asset_registration_candidate": "candidate_id",
    "asset_finance_record": "record_id",
    "asset_receipt_unit": "unit_id",
    "asset_receipt": "receipt_id",
    "asset_contract_line": "line_id",
    "asset_contract": "contract_id",
    "asset_procurement_event": "event_id",
    "asset_procurement": "procurement_id",
    "asset_argument_member": "member_id",
    "asset_purchase_argument": "argument_id",
    "asset_approval_event": "event_id",
    "asset_approval_task": "task_id",
    "asset_approval_instance": "instance_id",
    "asset_approval_delegate": "delegate_id",
    "asset_purchase_line": "line_id",
    "asset_purchase_version": "version_id",
    "asset_purchase": "purchase_id",
    "asset_fund_reservation": "reservation_id",
    "asset_device_scrap": "scrap_id",
    "asset_device": "device_id",
    "asset_lab_member": "member_id",
    "asset_fund_project": "project_id",
}


# --------------------------------------------------------------------------- 数据库


def load_env(path: pathlib.Path = DEFAULT_ENV) -> dict:
    if not path.is_file():
        raise SystemExit(f"找不到数据库配置：{path}")
    return json.loads(path.read_text(encoding="utf-8"))


class Db:
    """极小的 pymysql 包装：列定义缓存 + 插入校验 + 只读查询。"""

    def __init__(self, env: dict):
        mysql = env["mysql"]
        self._conn = pymysql.connect(
            host=mysql["host"],
            port=int(mysql["port"]),
            user=mysql["root_user"],
            password=mysql["root_password"],
            database=env.get("source_db", SOURCE_DB),
            charset="utf8mb4",
            autocommit=False,
            cursorclass=pymysql.cursors.DictCursor,
        )
        self.dbname = env.get("source_db", SOURCE_DB)
        self._cols: dict[str, dict[str, dict]] = {}

    def close(self) -> None:
        try:
            self._conn.close()
        except Exception:  # pragma: no cover - 关闭失败不该掩盖主流程
            pass

    # ---------------------------------------------------------------- 结构

    def columns(self, table: str) -> dict[str, dict]:
        if table in self._cols:
            return self._cols[table]
        cur = self._conn.cursor()
        cur.execute(
            """select column_name name, column_type type, is_nullable nullable,
                      column_default dflt, extra extra, column_key ckey
                 from information_schema.columns
                where table_schema=%s and table_name=%s
                order by ordinal_position""",
            (self.dbname, table),
        )
        rows = cur.fetchall()
        cur.close()
        if not rows:
            raise SystemExit(f"表不存在：{self.dbname}.{table}（先确认 049—072 已应用）")
        self._cols[table] = {r["name"]: r for r in rows}
        return self._cols[table]

    def table_exists(self, table: str) -> bool:
        cur = self._conn.cursor()
        cur.execute(
            "select count(*) n from information_schema.tables where table_schema=%s and table_name=%s",
            (self.dbname, table),
        )
        ok = cur.fetchone()["n"] > 0
        cur.close()
        return ok

    # ---------------------------------------------------------------- 读写

    def select(self, sql: str, params=()) -> list[dict]:
        cur = self._conn.cursor()
        cur.execute(sql, params)
        rows = cur.fetchall()
        cur.close()
        return list(rows)

    def one(self, sql: str, params=()):
        rows = self.select(sql, params)
        return rows[0] if rows else None

    def exec(self, sql: str, params=()) -> int:
        cur = self._conn.cursor()
        n = cur.execute(sql, params)
        cur.close()
        return n

    def insert(self, table: str, row: dict) -> None:
        cols = self.columns(table)
        unknown = sorted(set(row) - set(cols))
        if unknown:
            raise SystemExit(f"{table} 不存在列 {unknown}；真实列={sorted(cols)}")
        generated = sorted(
            name for name in row
            if "GENERATED" in (cols[name]["extra"] or "").upper()
            and "DEFAULT_GENERATED" not in (cols[name]["extra"] or "").upper())
        if generated:
            raise SystemExit(f"{table} 不允许写入生成列 {generated}")
        missing = [
            name
            for name, meta in cols.items()
            if meta["nullable"] == "NO"
            and meta["dflt"] is None
            and "auto_increment" not in (meta["extra"] or "")
            and name not in row
        ]
        if missing:
            raise SystemExit(f"{table} 缺少 NOT NULL 且无默认值的列 {missing}")
        names = list(row)
        sql = "insert into `{}` ({}) values ({})".format(
            table, ",".join(f"`{n}`" for n in names), ",".join(["%s"] * len(names))
        )
        self.exec(sql, [row[n] for n in names])

    def commit(self) -> None:
        self._conn.commit()

    def rollback(self) -> None:
        self._conn.rollback()

    def count(self, table: str) -> int:
        return int(self.one(f"select count(*) n from `{table}`")["n"])

    def signature(self, table: str) -> tuple[int, str]:
        """按主键排序逐行规范化后 SHA-256；与 MySQL 版本/字符集无关。"""
        pk = PK.get(table)
        if not pk:
            raise SystemExit(f"没有为 {table} 配置主键")
        rows = self.select(f"select * from `{table}` order by `{pk}`")
        digest = hashlib.sha256()
        for row in rows:
            payload = json.dumps(row, ensure_ascii=False, sort_keys=True, default=_json_default)
            digest.update(payload.encode("utf-8"))
            digest.update(b"\n")
        return len(rows), digest.hexdigest()


def _json_default(value):
    if isinstance(value, Decimal):
        return format(value, "f")
    if isinstance(value, (datetime, date)):
        return value.isoformat(sep=" ") if isinstance(value, datetime) else value.isoformat()
    if isinstance(value, (bytes, bytearray)):
        return hashlib.sha256(bytes(value)).hexdigest()
    return str(value)


# --------------------------------------------------------------------------- 主数据


REQUIRED_USERS = (
    "admin",
    "teacher01", "teacher02", "teacher03", "teacher04", "teacher09", "teacher10",
    "teacher18", "teacher20", "teacher11", "teacher13",
    "student01", "student02", "student03", "student04", "student05", "student06",
    "lab_manager01", "lab_manager02", "lab_manager03", "lab_manager04", "lab_manager05",
    "lab_manager06", "lab_manager07", "lab_manager13", "lab_manager14", "lab_manager15", "lab_manager16",
    "technician01", "technician02", "technician03",
    "ai_are_clerk101", "ai_are_clerk102", "ai_are_appr101", "ai_are_appr102",
    "ai_are_schclerk", "ai_are_schappr", "ai_are_procure", "ai_are_finance",
    "ai_are_inspector", "ai_are_teacher102", "ai_are_technician02",
)


class Master:
    """只读主数据。所有引用都用真实行，不硬编码会被快照重排的 ID。"""

    def __init__(self, db: Db):
        self.db = db
        self.users = {r["user_name"]: int(r["user_id"]) for r in db.select("select user_id, user_name from sys_user")}
        missing = [u for u in REQUIRED_USERS if u not in self.users]
        if missing:
            raise SystemExit(f"缺少演示所需账号：{missing}")
        self.labs = {
            int(r["lab_id"]): r
            for r in db.select(
                "select lab_id, lab_code, lab_name, college_id, manager_user_id, building from asset_lab where del_flag='0'"
            )
        }
        self.colleges = {
            int(r["college_id"]): r
            for r in db.select("select college_id, dept_id, college_code, college_name from asset_college")
        }
        self.lab_college = {lab: int(row["college_id"]) for lab, row in self.labs.items()}
        self.college_dept = {cid: int(row["dept_id"]) for cid, row in self.colleges.items()}
        self.categories = [int(r["category_id"]) for r in db.select(
            "select category_id from asset_category where del_flag='0' order by category_id")]
        self.suppliers = [int(r["supplier_id"]) for r in db.select(
            "select supplier_id from asset_supplier where del_flag='0' order by supplier_id")]
        fund = db.one("select * from asset_fund_project where project_id=1")
        if not fund:
            raise SystemExit("缺少 asset_fund_project.project_id=1")
        self.fund = fund
        self.policies = {r["policy_key"]: r for r in db.select(
            "select * from asset_approval_policy where status='0'")}
        for key in ("PURCHASE_DEFAULT_V1", "TRANSFER_DEFAULT_V1", "DISPOSAL_DEFAULT_V1"):
            if key not in self.policies:
                raise SystemExit(f"缺少审批策略 {key}")

    def u(self, name: str) -> int:
        return int(self.users[name])

    def lab(self, lab_id: int) -> dict:
        return self.labs[int(lab_id)]

    def manager_of(self, lab_id: int) -> int:
        return int(self.labs[int(lab_id)]["manager_user_id"])

    def college_of_lab(self, lab_id: int) -> int:
        return int(self.lab_college[int(lab_id)])

    def dept_of_lab(self, lab_id: int) -> int:
        return int(self.college_dept[self.college_of_lab(lab_id)])


# --------------------------------------------------------------------------- 计划容器


class Context:
    """收集所有待写入行与文件，`--confirm` 时才落库/落盘。"""

    def __init__(self, db: Db, master: Master):
        self.db = db
        self.master = master
        self.ops: list[tuple[str, dict]] = []
        self.updates: list[tuple[str, tuple]] = []   # 生成期需要回填的确定性 UPDATE
        self.files: list = []            # demo_files.FileSpec
        self.scenarios: dict[str, dict] = {}
        self.notes: list[str] = []
        self.counters: dict[str, int] = {}
        #: 所有会被写进 asset_device 的设备（新购 + 历史），供档案/配件/盘点等模块引用。
        self.devices: list[dict] = []
        #: 单据编号登记（报告用）：purchase/contract/receipt/registration/device/loan/...
        self.refs: dict[str, dict] = {}

    def add_device(self, info: dict) -> dict:
        self.devices.append(info)
        return info

    def device(self, device_id: int) -> dict:
        for item in self.devices:
            if item["device_id"] == int(device_id):
                return item
        raise SystemExit(f"设备 {device_id} 尚未登记")

    def ref(self, group: str, name: str, value) -> None:
        self.refs.setdefault(group, {})[name] = value

    def add(self, table: str, **row) -> None:
        # 立即做一次列校验（内存阶段），失败时能指到具体表/列
        cols = self.db.columns(table)
        unknown = sorted(set(row) - set(cols))
        if unknown:
            raise SystemExit(f"{table} 不存在列 {unknown}")
        self.ops.append((table, row))

    def bump(self, key: str, n: int = 1) -> None:
        self.counters[key] = self.counters.get(key, 0) + n

    def update(self, sql: str, params=()) -> None:
        self.updates.append((sql, tuple(params)))

    def scenario(self, key: str, title: str, **refs) -> None:
        self.scenarios[key] = {"title": title, **refs}

    def plan_counts(self) -> dict[str, int]:
        out: dict[str, int] = {}
        for table, _ in self.ops:
            out[table] = out.get(table, 0) + 1
        return dict(sorted(out.items()))


def apply_ops(ctx: Context) -> None:
    for table, row in ctx.ops:
        ctx.db.insert(table, row)
    for sql, params in ctx.updates:
        ctx.db.exec(sql, params)


def wipe(db: Db) -> dict[str, int]:
    """按白名单清空业务表；保留主数据。返回每表删除行数。"""
    removed: dict[str, int] = {}
    for table in WIPE_ORDER:
        if not db.table_exists(table):
            raise SystemExit(f"清空失败：表 {table} 不存在（结构未到位）")
        removed[table] = db.exec(f"delete from `{table}`")
    # 旧演示经费占用一并归零；生成结束会按 fund_reservation 绝对重算。
    db.exec("update asset_fund_project set reserved_amount=0, committed_amount=0 where project_id=1")
    return removed


def run_signatures(db: Db) -> dict[str, dict]:
    out = {}
    for table in SIGNATURE_TABLES:
        n, digest = db.signature(table)
        out[table] = {"rows": n, "sha256": digest}
    return out


def fund_totals(db: Db) -> dict:
    project = db.one(
        "select approved_amount, reserved_amount, committed_amount from asset_fund_project where project_id=1"
    )
    sums = db.one(
        """select
             coalesce(sum(case when status='RESERVED' then amount else 0 end),0) reserved,
             coalesce(sum(case when status='COMMITTED' then committed_amount else 0 end),0) committed,
             coalesce(sum(amount),0) planned
           from asset_fund_reservation"""
    )
    return {
        "approved": str(project["approved_amount"]),
        "reserved": str(project["reserved_amount"]),
        "committed": str(project["committed_amount"]),
        "reservation_reserved": str(sums["reserved"]),
        "reservation_committed": str(sums["committed"]),
        "reservation_planned": str(sums["planned"]),
    }
