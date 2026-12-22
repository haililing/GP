"""P8 平台 Worker 正式验收：正常盘点闭环 / 位置差异→P7 位置纠错 / 盘亏转待损失认定。

这条任务在验什么
--------------
P8 契约（`.local/aredesign/evidence/p8-contract.md`，实施期冻结）要求：

* 「下达基准」在一个事务里把**当时**台账写成不可变 `baseline_*` 快照，并给每台登记
  `asset_device_restriction(source_type='INVENTORY', code='INVENTORY_FROZEN')`；
* 自盘只由**下达时指定的 checker** 做；复核只由**下达时指定的 verifier** 做，且不能复核自己那一行；
* `complete` 的前置是「每一行都复核过」（`ASSET_INVENTORY_UNVERIFIED`），完成只释放本次
  `INVENTORY` 冻结，`INVENTORY_LOSS` 与已转后续单据的差异继续是未结；
* 差异必须走 `submit → decide（独立审批，申请人不得自批）→ apply-handling → resolve`；
  `LOCATION_FIX` 由 P7 位置纠错落地（改 `asset_device.location` + 追加保管历史），
  `LOSS_DISPOSAL` 只形成 `asset_inventory_pending_loss` + `INVENTORY_LOSS` 限制，P8 不核销，
  因此 `resolve` 必须 409；校级以下审批人不得认定损失（403）；
* 在借/在修/在途设备不能直接记盘亏（`ASSET_INVENTORY_BUSINESS_ACTIVE` 409）。

所以这里不是接口单元测试，而是三条**经平台 Worker 真实执行**的用例（同一任务、按 case_no 串行）：

    用例 A（P8-01 正常闭环）：clerk101 在页面建任务(lab2, checker=lab_manager02, verifier=clerk101)
        → 页面下达基准（列表/详情都刷新为 IN_PROGRESS、冻结行数 = 明细行数）
        → lab_manager02 在详情页「批量自盘」第一页 min(20, 台数) 行（勾表头全选 → 批量自盘弹窗 → 提交）
        → 其余行用一次 `batch-self-check` 请求补齐（台数 ≤ 一页时本段自动跳过，数量断言照旧）
        → clerk101 在页面逐行「复核」前 3 行（确认），其余行用 `verify-line` 补齐
        → 页面「完成任务」→ 断言 COMPLETED / releasedFreezeCount>0（按 INVENTORY 限制 released 计）/ 冻结清零 / 设备数不变。

    用例 B（P8-02 位置差异闭环）：同一实验室再建任务并下达基准
        → lab_manager02 勾选 3 行批量自盘 → 对目标设备单独自盘并填实测位置 `<MARK>-LOC-1`
        → clerk101 复核目标行「提出差异」（落 LOCATION 差异）
        → 页面提交 `LOCATION_FIX` → appr101 页面审批通过（审批前后设备位置不变）
        → clerk101 页面「衔接后续」填 `<MARK>-LOC-2` → 页面「办结」
        → 断言差异 RESOLVED、`asset_device.location` 已改、`asset_device_custody` 多一条
          `source_type='LOCATION_FIX'`、任务仍 IN_PROGRESS（差异办结 ≠ 任务完成）。

    用例 C（P8-03 盘亏转 LOSS）：同一实验室再建任务并下达基准
        → lab_manager02 对**在借**设备（运行期解析：lab 内在借 LOAN/physical=1 的那台）页面自盘「盘亏」→ 409 业务占用被拒（页面红字 + 库值不变）
        → 批量自盘补齐其余行 → 对无占用夹具设备（运行期解析）页面自盘 MISSING
        → clerk101 复核 3 行（目标行提出差异，其余确认）+ 其余行 verify-line
        → 提交 `LOSS_DISPOSAL` → appr101（学院）审批**403**（不得认定损失）→ schappr（校级）审批通过
        → clerk101 衔接后续（不带参数）→ 生成 PENDING_LOSS + INVENTORY_LOSS，设备 service_status=STOPPED
        → `resolve` 请求 409（P8 不能冒充核销）→ 页面「完成任务」
        → 断言 INVENTORY_FROZEN 全清、INVENTORY_LOSS 仍在、差异 RESOLVING + PENDING_LOSS、借用占用未被释放。

为什么 id 全在运行期取
--------------------
Worker 租 env_a 时 `env_service.acquire()` 会把库恢复成 baseline；三条用例都是 `mutates=True`
（`task_service.py`：纯写用例逐条恢复），**每条用例开始前库都会重新恢复**。所以三条用例必须各自独立：
每条自己建任务、自己下达基准、自己收尾；运行期 id（taskId / itemId / discrepancyId / lossId）
一律 `PICK_DATA` 拿变量后以 `${VAR}` 注入，绝不跨用例引用。

界面与接口的分工
--------------
* **页面动作**（这才是 P8 的新东西，也是 Worker 截图必须来自真实页面的原因）：
  建任务、下达基准、批量自盘、单行自盘（含实测位置）、复核（确认/提差异）、
  差异提交/审批/衔接/办结、完成任务，全部走页面：
  `OPEN 列表 → 按 testid 锁行 → 点行动作 → SCOPE dialog(标题) → INPUT/CLICK → SCOPE main → 等弹窗关闭 → ASSERT_DB`。
  页面上没有可见文本兜底：一律按 `data-testid` 定位（P8 testid 清单见下方「P8 现场事实」）。
* **接口**（REQUEST）：`batch-self-check` 补齐第一页之外的自盘行、`verify-line` 补齐待复核行
  （逐行复核没有批量接口，43~51 行的实验室全走 UI 会让步骤数与耗时爆掉）、
  以及 `resolve` 的 409 负向（页面在 PENDING_LOSS 时会隐藏「办结」按钮，只能走接口验）。
  `ASSERT_RESPONSE` 只配 REQUEST 用：页面 axios 的 POST 收不到（P5 实测）。

三条平台已知行为（照 P5/P6/P7 的写法绕开）
------------------------------------
1) `ASSERT_RESPONSE` 收不到页面 axios 发出的 POST → 页面写操作只用「弹窗关闭 + 状态文案 + ASSERT_DB」三重证据。
2) DB 类步骤（PICK_DATA / ASSERT_DB）必须挂在**已登录并导航过站内页面**的会话上（步骤收尾校验
   `origin(page.url) in allowed_origins`）。本用例统一用 `DB_SESSION = clerk101`（每条用例第一个登录）。
3) 引擎的 `SCOPE` 链是**全局**的（不按会话隔离）：新会话第一次 LOGIN 之前、每次 OPEN 之前都要补
   `SCOPE main`，否则登录框/列表元素会解析成 0 个（P6 task 74 的根因）。Builder 里已封装。

P8 现场事实（2026-12-08 01:0x 核实，写进用例是为了下次别再猜）
----------------------------------------------------------
* 库侧（061/062 已应用 4 库）：`asset_inventory_task` 增 college_id/checker_user_id/verifier_user_id/
  baseline_version/baseline_locked_at/version/completed_by；`asset_inventory_item` 增 baseline_* 13 列 +
  actual_*/check_note/verify_status/verifier_user_id/verified_at/verify_note/frozen/restriction_id/version，
  唯一键 `(task_id, device_id)`；新表 `asset_inventory_item_drift` / `asset_inventory_pending_loss` /
  `asset_inventory_evidence` / `asset_inventory_event`。
  **`asset_inventory_discrepancy` 有两列要分清**：`proposed_resolution`（提交时的处置方式，
  接口里叫 `resolution`）与 `resolution`（P8 未被任何 SQL 写入）→ 断言一律用 `proposed_resolution`。
* 后端 P8（`AssetInventoryController/ServiceImpl`）实测语义：
  - `create-baseline` 取 `del_flag='0' and device_status<>'SCRAPPED' and lifecycle_status='REGISTERED'` 的设备，
    每台写一行 item + 一条 `INVENTORY_FROZEN` 限制，任务 DRAFT→IN_PROGRESS、baseline_version=1。
  - `verify-line` 的 `updateVerify` 带 `verify_status='PENDING'` 条件：**同一行只能复核一次**（重复 409），
    所以页面复核过的行不能再走接口。
  - `version` 省略时 `versionOf(null,row)` 取行当前版本 → 接口补齐时可以不带 version（省一堆 PICK）。
  - `decide` 对 `LOSS_DISPOSAL` 且 `hasSchoolScope(INVENTORY_APPROVE)=false` → 403
    （`errorCode=ASSET_FORBIDDEN`，HTTP 403，见 `AssetExceptionHandler`：领域异常按真实 HTTP 状态返回）。
  - `resolve` 在 `handling_ref_type='PENDING_LOSS'` 时直接 409 `ASSET_INVENTORY_STATE`。
  - `applyHandling(LOCATION_FIX)` 调 P7 `custodyService.locationFix`：**总是**追加一条
    `asset_device_custody(source_type='LOCATION_FIX')`；设备有保管人时才额外写 `asset_custody_change`
    （无保管人 → `handling_ref_type='LOCATION_DIRECT'`）。所以位置纠错场景要挑**有保管人**的设备。
  - 自盘 MISSING 时若 `selectPhysicalActive` 命中（`physical=1 and occupancy_status='ACTIVE'`）→ 409。
    lab2 里处于在借（`LOAN` 且 `physical=1`）的那台设备就是这条负向的现成夹具（`resolve_fixtures()` 运行期解析）。
* 前端 P8（`RuoYi-Vue3/src/views/asset/inventory/{index,detail}.vue`）真实 data-testid：
  列表 `inventory-page`/`inventory-create`/`inventory-list`/`inventory-open`/`inventory-baseline`/
  `inventory-complete`/`inventory-cancel`/`inventory-export`，行级 `inventory-row-{taskId}`（渲染后补 attributes）、
  状态 `inventory-status-{taskId}`；建任务弹窗 `inventory-create-{lab,name,date,checker,verifier,remark,submit}`；
  详情 `div[data-testid="inventory-detail"]` + `inventory-task-status`/`inventory-baseline-version`/
  `inventory-frozen-count`/`inventory-progress`/`inventory-open-discrepancy`/`inventory-pending-loss-count`/
  `inventory-next-owner`/`inventory-actions-text`；明细表 `inventory-item-table` + 行内
  `inventory-item-baseline-{itemId}`/`inventory-item-actual-{itemId}`/`inventory-item-verify-{itemId}`/
  `inventory-selfcheck`/`inventory-verify`；`inventory-selfcheck-batch`（需先勾选行）；
  自盘弹窗 `inventory-selfcheck-{status,location,note,submit}` + `inventory-selfcheck-error`；
  批量自盘 `inventory-selfcheck-batch-{form,note,submit}`；复核 `inventory-verify-{decision,note,submit}`；
  差异分组 `inventory-discrepancy-group-{STATUS}` + 组内 `inventory-discrepancy-{submit,decide,handling,resolve}`，
  各弹窗 `inventory-discrepancy-{resolution,basis,submit-confirm,comment,decide-confirm,decide-error}` /
  `inventory-handling-{to-location,note}` / `inventory-discrepancy-handling-confirm` /
  `inventory-discrepancy-resolve-{note,confirm}`。
* 行级作用域：el-table 不给 `<tr>` 挂属性的入口，列表页用 `syncRowTestIds()` 补 `inventory-row-{taskId}`，
  明细表没有行级 testid → 用 `tr:has([data-testid="inventory-item-actual-{itemId}"])` 作为 SCOPE css
  （Playwright 支持 `:has()`；`SCOPE` 的 css 值支持 `${}` 运行期替换，元素定位值不支持）。
* 明细分页 `pageSize=20`（`el-pagination :page-sizes="[20,50,100]"`）：第一页恰好 20 行，
  所以「勾表头全选 → 批量自盘」= 前 20 行；其余行必须走接口补齐。
* `actualStatus` 单选组默认 `FOUND`、`verifyForm.decision` 默认 `CONFIRM`、
  `discDecideForm.decision` 默认 `APPROVE` → 正向路径不用点单选，只有「盘亏」「提出差异」要点。

标识与清理（AGENTS.md 规则 5）
---------------------------
`MARK_PREFIX = AI_AUTO_TEST_AREDESIGN_P8_W`，`MARK = 前缀 + 6 位随机数`，贯穿：任务名 / 备注 /
自盘实测位置 / 复核意见 / 差异依据与备注 / 幂等键 / 结论说明。一条确定性谓词就能清干净：
`scripts/verify/sut_a_redesign/clean_worker_p8.py` 先落证据 JSON，再按 MARK 删
（item_drift / event / pending_loss / discrepancy / item / task → restriction → custody → custody_change →
command_receipt），并把被本任务改过的 `asset_device.location` / `service_status` 从 item 的 `baseline_*` 还原，
最后断言 remaining 全 0。

用法：
    # 只建/更新用例与任务，不提交（然后打开页面核对，或先跑 --audit-ui）
    .venv\\Scripts\\python.exe scripts\\seed\\create_worker_cases_p8.py --no-submit
    # 探针：列出前端页面上真实存在的 data-testid（不作为任务证据）
    .venv\\Scripts\\python.exe scripts\\seed\\create_worker_cases_p8.py --audit-ui
    # 提交并轮询到终态，证据落 .local/aredesign/evidence/worker-p8-task<ID>.json
    .venv\\Scripts\\python.exe scripts\\seed\\create_worker_cases_p8.py
    # 串行提交两个任务：三场景在同一个任务里跑（restore_policy=case，逐条恢复，互不依赖）
    .venv\\Scripts\\python.exe scripts\\seed\\create_worker_cases_p8.py --submit-task 93
    # 复用上一轮 MARK 重跑用例（不新建）
    .venv\\Scripts\\python.exe scripts\\seed\\create_worker_cases_p8.py --mark AI_AUTO_TEST_AREDESIGN_P8_W123456
"""

from __future__ import annotations

import argparse
import json
import secrets
import time
from datetime import datetime
from pathlib import Path
from urllib.parse import unquote, urlsplit

import pymysql
import requests

PF_ROOT = Path(__file__).resolve().parents[2]
LOCAL = PF_ROOT / ".local"
EVIDENCE = LOCAL / "aredesign" / "evidence"
PLATFORM = "http://127.0.0.1:5100/api/v1"
PROJECT_ID = 17

MARK_PREFIX = "AI_AUTO_TEST_AREDESIGN_P8_W"
DB_SESSION = "clerk101"
BUILTIN_VARS = {"TASK_ID", "RUN_ID", "CASE_RUN_ID"}

# ---------------------------------------------------------------- 被测环境事实
# 下面这一组**全部在生成步骤前从 A 库解析**（`resolve_fixtures()`），不再写死
# 「lab2 = 2 / 设备 57,58,59,68,69 / JY20261104001 / 51 台」：
# P12 重生演示数据后设备 id、资产编号、借用编号、实验室台数都会变，写死的值只会
# 让用例在环境正确时变红。断言文本与数量口径不变，变的只是「值从哪来」。
LAB2 = None                    # lab_manager02 名下实验室（college 1）
LAB2_NAME = None
COLLEGE1 = None
CHECKER_ALIAS = "lab_manager02"   # INVENTORY_CHECK
VERIFIER_ALIAS = "clerk101"       # INVENTORY_VERIFY（college 1）
APPR_ALIAS = "appr101"            # 学院审批（college 1）
SCHAPPR_ALIAS = "schappr"         # 校级审批
CHECKER_LABEL = None           # 人员下拉文案 = displayName（#userId）
VERIFIER_LABEL = None

ITEM_TOTAL = None              # lab2 可盘点设备数（运行期）
PAGE_ROWS = 20                 # 明细表默认 pageSize
PAGE_EFF = None                # 第一页实际行数 = min(PAGE_ROWS, ITEM_TOTAL)
REST_OFFSETS: list[int] = []   # 第一页之外、需要接口补齐的自盘行
VERIFY_ROWS: tuple[int, ...] = ()   # 页面复核的 3 行（无占用、有保管人优先）
VERIFY_OFFSETS: list[int] = []      # 页面复核之外的待复核行（A/B 用）
C_VERIFY_OFFSETS: list[int] = []    # 用例 C 专用：页面复核的是 target + DEV_LOC_OTHER 两行

# 夹具设备（lab2 内，按 device_id 定位；行序 = item_id 升序 = device_id 升序）
DEV_LOC = None                 # 用例 B：位置差异目标（有保管人、无占用）
DEV_LOC_OTHER: tuple[int, ...] = ()   # 用例 B：与目标一起批量自盘的另外 2 行
DEV_MISSING = None             # 用例 C：记盘亏的设备（无任何 ACTIVE 占用）
DEV_ON_LOAN = None             # 用例 C：在借设备（LOAN 占用 physical=1）→ 记盘亏必须 409
LOAN_CODE = None               # 该借用的业务编号（占用行的 source_code）


def _label(name: str, uid: int) -> str:
    return f"{name}（#{uid}）"


def _sql_free_devices() -> str:
    """lab2 内「可盘点 + 无 ACTIVE 实物占用」的设备，按 device_id 升序。"""
    return ("select d.device_id, d.keeper_user_id from asset_device d "
            "where d.lab_id = " + str(LAB2) + " and d.del_flag = '0' "
            "and d.device_status <> 'SCRAPPED' and d.lifecycle_status = 'REGISTERED' "
            "and not exists (select 1 from asset_device_occupancy o where o.device_id = d.device_id "
            "and o.occupancy_status = 'ACTIVE' and o.release_seq = 0) "
            "order by d.device_id")


def resolve_fixtures(lab_hint: int | None = None) -> dict:
    """从 A 库解析实验室、人员文案、夹具设备与借用编号（只读）。

    硬前置（不满足直接报错，绝不把错的环境事实冻进用例）：
      * lab_manager02 名下有启用实验室；
      * 该实验室可盘点设备 ≥ 4 台且其中 ≥ 3 台无 ACTIVE 占用（3 行页面复核 + 位置差异目标）；
      * 实验室里有一台在借（LOAN, physical=1）设备 —— 用例 C 的 409 负向需要它。
    """
    global LAB2, LAB2_NAME, COLLEGE1, CHECKER_LABEL, VERIFIER_LABEL, VERIFY_ROWS
    global DEV_LOC, DEV_LOC_OTHER, DEV_MISSING, DEV_ON_LOAN, LOAN_CODE
    conn = sut_db()
    try:
        with conn.cursor() as cur:
            cur.execute("select l.lab_id, l.lab_name, l.college_id from asset_lab l "
                        "join sys_user u on u.user_id = l.manager_user_id "
                        "where u.user_name = %s and l.status = '0' and l.del_flag = '0' "
                        "order by l.lab_id limit 1",
                        (runtime_users([CHECKER_ALIAS])[CHECKER_ALIAS],))
            lab = cur.fetchone()
            if not lab:
                raise SystemExit("lab_manager02 名下没有启用实验室：P8 无法选自盘实验室")
            if lab_hint and int(lab["lab_id"]) != int(lab_hint):
                print(f"[warn] --lab {lab_hint} 与 lab_manager02 的实验室 {lab['lab_id']} 不同，按后者生成")
            LAB2 = int(lab["lab_id"])
            LAB2_NAME = str(lab["lab_name"])
            COLLEGE1 = int(lab["college_id"])

            for alias, target in ((CHECKER_ALIAS, "CHECKER"), (VERIFIER_ALIAS, "VERIFIER")):
                cur.execute("select user_id, coalesce(nullif(trim(nick_name), ''), user_name) as name "
                            "from sys_user where user_name = %s",
                            (runtime_users([alias])[alias],))
                row = cur.fetchone()
                if not row:
                    raise SystemExit(f"账号 {alias} 不存在于 sys_user")
                if target == "CHECKER":
                    CHECKER_LABEL = _label(str(row["name"]), int(row["user_id"]))
                else:
                    VERIFIER_LABEL = _label(str(row["name"]), int(row["user_id"]))

            # 在借设备（LOAN 实物占用仍有效）：用例 C 的「记盘亏必须 409」
            cur.execute("select o.device_id, o.source_code from asset_device_occupancy o "
                        "join asset_device d on d.device_id = o.device_id "
                        "where d.lab_id = %s and d.del_flag = '0' "
                        "and o.source_type = 'LOAN' and o.occupancy_status = 'ACTIVE' "
                        "and o.release_seq = 0 and o.physical = 1 "
                        "order by o.device_id limit 1", (LAB2,))
            loan = cur.fetchone()
            if not loan:
                raise SystemExit(
                    f"lab{LAB2} 里没有在借（LOAN/physical=1）设备：用例 C 的 409 负向无法构造。"
                    "请先恢复含借用的演示数据（P12 demo_ops）或换一个有在借设备的实验室。")
            DEV_ON_LOAN = int(loan["device_id"])
            LOAN_CODE = str(loan["source_code"])

            cur.execute(_sql_free_devices())
            free = [dict(row) for row in cur.fetchall()]
            if len(free) < 4:
                raise SystemExit(
                    f"lab{LAB2} 可盘点且无占用的设备只有 {len(free)} 台（需 ≥ 4）："
                    "P8 的「3 行页面复核 + 位置差异目标」编排不适用。")
            ids = [int(row["device_id"]) for row in free]
            with_keeper = [int(row["device_id"]) for row in free if row.get("keeper_user_id")]
            # 分配口径（互不重复，避免同一行被两次自盘/复核）：
            #   DEV_MISSING  = 第 1 台（用例 C 记盘亏）
            #   VERIFY_ROWS  = 第 2—4 台（用例 A 页面复核 3 行）
            #   DEV_LOC      = 第一台有保管人的（用例 B 位置差异目标）
            #   DEV_LOC_OTHER= 排除 DEV_LOC / DEV_MISSING 后的两台（用例 B/C 的另两行）
            DEV_MISSING = ids[0]
            VERIFY_ROWS = tuple(ids[1:4]) if len(ids) >= 4 else tuple(ids[:3])
            DEV_LOC = with_keeper[0] if with_keeper else ids[-1]
            rest = [value for value in ids if value not in (DEV_LOC, DEV_MISSING)]
            if len(rest) < 2:
                raise SystemExit(
                    f"lab{LAB2} 可用夹具设备不足（pool={ids}, loc={DEV_LOC}, missing={DEV_MISSING}）："
                    "用例 B/C 需要目标行之外的 2 行。")
            DEV_LOC_OTHER = tuple(rest[:2])
    finally:
        conn.close()
    return {"lab": LAB2, "labName": LAB2_NAME, "college": COLLEGE1,
            "checkerLabel": CHECKER_LABEL, "verifierLabel": VERIFIER_LABEL,
            "devMissing": DEV_MISSING, "devLoc": DEV_LOC, "devLocOther": list(DEV_LOC_OTHER),
            "devOnLoan": DEV_ON_LOAN, "loanCode": LOAN_CODE, "verifyRows": list(VERIFY_ROWS)}


def set_item_total(total: int) -> int:
    """把「lab2 可盘点设备数」改成运行期基线，并重算依赖它的 offset 列表。

    P12 会重生演示数据：设备总数变化后，Worker 用例的 51 条硬编码会让整条链路
    在 `create-baseline` 之后全红。这里在生成步骤前从库里数一次，用例里的
    基准/冻结/复核断言与 offset 全部跟着走。少于 4 行时明确报错（没有足够行做
    3 行复核 + 位置差异），而不是生成一条注定红的用例。
    """
    global ITEM_TOTAL, PAGE_EFF, REST_OFFSETS, VERIFY_OFFSETS, C_VERIFY_OFFSETS
    if total < 4:
        raise SystemExit(
            f"lab2 可盘点设备只有 {total} 台（需 ≥ 4）：P8 的复核/差异编排不适用。"
            "请先恢复演示数据（P12 demo_assets）或换一个有设备的实验室。"
        )
    ITEM_TOTAL = int(total)
    PAGE_EFF = min(PAGE_ROWS, ITEM_TOTAL)
    REST_OFFSETS = list(range(PAGE_EFF, ITEM_TOTAL))
    # 行序 = device_id 升序（selectInventoryDeviceIds）。页面复核的 3 行不一定排在最前，
    # 所以「接口补齐」必须按真实 offset 排除它们；否则会对已复核行再发 verify-line → 409。
    _conn = sut_db()
    try:
        with _conn.cursor() as _cur:
            _cur.execute("SELECT device_id FROM asset_device WHERE lab_id = %s AND del_flag = '0' "
                         "AND device_status <> 'SCRAPPED' AND lifecycle_status = 'REGISTERED' "
                         "ORDER BY device_id ASC", (LAB2,))
            _ids = [int(r["device_id"]) for r in _cur.fetchall()]
    finally:
        _conn.close()
    _targets = {int(x) for x in (VERIFY_ROWS or tuple(_ids[:3]))}
    VERIFY_OFFSETS = [idx for idx, dev in enumerate(_ids) if dev not in _targets]
    _c_targets = {int(DEV_MISSING)} | {int(x) for x in DEV_LOC_OTHER} if DEV_MISSING else set()
    C_VERIFY_OFFSETS = [idx for idx, dev in enumerate(_ids) if dev not in _c_targets]
    return ITEM_TOTAL


def load_item_total() -> int:
    conn = sut_db()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "select count(*) as c from asset_device where lab_id = %s and del_flag = '0' "
                "and device_status <> 'SCRAPPED' and lifecycle_status = 'REGISTERED'",
                (LAB2,)
            )
            row = cur.fetchone()
    finally:
        conn.close()
    return int(row["c"] if row else 0)

# 夹具设备不再写死（原 57/58/59/68/61/77/69 + JY20261104001）：由 `resolve_fixtures()`
# 从 lab2 的可盘点设备里按「无占用 / 有保管人 / 在借」三组条件解析，见模块顶部常量注释。

CASE_A = "P8-01 盘点正常闭环（批量自盘 → 逐行复核 → 完成，Worker 写入）"
CASE_B = "P8-02 位置差异 → P7 位置纠错 → 办结（Worker 写入）"
CASE_C = "P8-03 盘亏转待损失认定（学院 403 / 校级通过 / resolve 409，Worker 写入）"
CASE_D = "P8-04 真翻页：专用夹具实验室 25 台（第一页 20 / 第二页 5，跨页不重不漏）"
PAGE_MARK_PREFIX = "AI_AUTO_TEST_AREDESIGN_P12PAGE_"

CASE_DESC_A = (
    "含真实写操作：clerk101 在【资产盘点】页面建任务（lab_manager02 名下实验室，checker=lab_manager02、"
    "verifier=clerk101）→ 详情页下达基准（全部行 + 等量 INVENTORY_FROZEN，任务 IN_PROGRESS）→ "
    "lab_manager02 勾表头全选后批量自盘第一页（min(20, 总数) 行）、其余行走一次 batch-self-check → "
    "clerk101 页面逐行复核 3 行、其余行（总数−3）走 verify-line → 页面完成任务 → 断言 COMPLETED、"
    "INVENTORY 冻结全释放（releasedFreezeCount>0）、item.frozen 全 0、设备总数不变、INVENTORY_LOSS 为 0。"
    "带 AI_AUTO_TEST_AREDESIGN_P8_W<6 位> 标识。"
)
CASE_DESC_B = (
    "含真实写操作：同一实验室建任务并下达基准 → lab_manager02 批量自盘 3 行、对位置差异目标设备单独自盘并填实测位置 "
    "<MARK>-LOC-1 → clerk101 页面复核该行「提出差异」（落 LOCATION 差异）→ 页面提交 LOCATION_FIX 处置 → "
    "appr101 页面审批通过（审批前后 asset_device.location 不变、无保管历史）→ clerk101 页面「衔接后续」填 "
    "<MARK>-LOC-2（服务端调 P7 位置纠错）→ 页面「办结」→ 断言差异 RESOLVED、设备位置已改、"
    "asset_device_custody 恰 +1 且 source_type=LOCATION_FIX、任务仍 IN_PROGRESS（差异办结≠任务完成）。"
    "带 AI_AUTO_TEST_AREDESIGN_P8_W<6 位> 标识。"
)
CASE_DESC_C = (
    "含真实写操作：同一实验室建任务并下达基准 → lab_manager02 对在借（LOAN, physical=1）设备自盘「盘亏」被 409 "
    "ASSET_INVENTORY_BUSINESS_ACTIVE 拒绝（页面红字 + 库值不变，另用接口复核同一 409）→ 批量自盘补齐 → "
    "对无占用的设备自盘 MISSING → clerk101 复核 3 行（目标行提差异）+ verify-line 补齐其余行 → 页面提交 "
    "LOSS_DISPOSAL → appr101（学院）审批 403（不得认定损失）、状态不变 → schappr（校级）审批通过 → "
    "clerk101 页面衔接后续（不带参数）→ 生成 asset_inventory_pending_loss(PENDING_LOSS) + INVENTORY_LOSS 限制、"
    "设备 service_status=STOPPED → resolve 请求 409 ASSET_INVENTORY_STATE → 页面完成任务 → 断言 INVENTORY_FROZEN "
    "全清、INVENTORY_LOSS 仍在、差异仍 RESOLVING+PENDING_LOSS、该借用的 LOAN 占用未被释放。"
    "带 AI_AUTO_TEST_AREDESIGN_P8_W<6 位> 标识。"
)

# ---------------------------------------------------------------- 页面与元素
# 元素全部按前端 P8 实现里**真实存在**的 data-testid 登记（2026-12-08 01:0x 的
# `RuoYi-Vue3/src/views/asset/inventory/{index,detail}.vue`），不按可见文本点按钮。
PAGES = [
    ("asset.inventory", "资产盘点", "/asset/inventory",
     "P8：盘点列表（建任务/行状态/行内详情入口）+ 盘点详情（基准/明细/差异/待损失/附件/时间线）"),
]


def _element(key, name, control, locator, actions, fallbacks=(), constraints=None,
             page="asset.inventory"):
    return {
        "page": page, "key": key, "name": name, "control": control,
        "locator_type": "css", "locator_value": locator,
        "fallbacks": list(fallbacks), "actions": list(actions),
        "constraints": dict(constraints or {}),
    }


ELEMENTS = [
    # ---- 列表页（asset/inventory/index.vue）----
    _element("p8.inv.page", "盘点列表根节点", "text",
             '[data-testid="inventory-page"]', ["WAIT", "ASSERT"]),
    _element("p8.inv.list", "盘点任务表格", "text",
             '[data-testid="inventory-list"]', ["WAIT", "ASSERT"]),
    _element("p8.inv.create", "新建盘点任务按钮", "button",
             '[data-testid="inventory-create"]', ["CLICK", "WAIT", "ASSERT"]),
    _element("p8.inv.row_status", "列表行状态标签（行作用域内）", "text",
             '[data-testid^="inventory-status-"]', ["WAIT", "ASSERT"],
             fallbacks=[".el-tag"]),
    _element("p8.inv.row_open", "行内详情入口（行作用域内）", "button",
             '[data-testid="inventory-open"]', ["CLICK", "WAIT", "ASSERT"]),
    # ---- 建任务弹窗（index.vue 180-230）----
    _element("p8.inv.create_form", "新建盘点任务弹窗表单", "text",
             '[data-testid="inventory-create-form"]', ["WAIT", "ASSERT"]),
    _element("p8.inv.create_lab", "盘点实验室下拉", "element_select",
             '[data-testid="inventory-create-lab"]', ["SELECT", "WAIT", "ASSERT"]),
    _element("p8.inv.create_name", "任务名称", "input",
             '[data-testid="inventory-create-name"]', ["INPUT", "WAIT", "ASSERT"],
             constraints={"max_length": 200}),
    _element("p8.inv.create_checker", "自盘执行人下拉", "element_select",
             '[data-testid="inventory-create-checker"]', ["SELECT", "WAIT"]),
    _element("p8.inv.create_verifier_value", "复核人选中值", "text",
         '[data-testid="inventory-create-verifier"] .el-select__selected-item:not(.is-placeholder)',
         ["ASSERT", "WAIT"]),
_element("p8.inv.create_verifier", "复核人下拉", "element_select",
             '[data-testid="inventory-create-verifier"]', ["SELECT", "WAIT"]),
    _element("p8.inv.create_remark", "任务说明", "textarea",
             '[data-testid="inventory-create-remark"]', ["INPUT", "WAIT"],
             constraints={"max_length": 500}),
    _element("p8.inv.create_submit", "提交建任务", "button",
             '[data-testid="inventory-create-submit"]', ["CLICK", "WAIT"]),
    # ---- 详情页（detail.vue）----
    # 根节点和建任务弹窗同页，用标签收窄（div）避免与任何 button 同名
    _element("p8.inv.detail_root", "盘点详情页根节点", "text",
             'div[data-testid="inventory-detail"]', ["WAIT", "ASSERT"]),
    _element("p8.inv.task_status", "任务状态标签", "text",
             '[data-testid="inventory-task-status"]', ["WAIT", "ASSERT"]),
    _element("p8.inv.baseline_version", "基准版本", "text",
             '[data-testid="inventory-baseline-version"]', ["ASSERT"]),
    _element("p8.inv.frozen_count", "冻结行数", "text",
             '[data-testid="inventory-frozen-count"]', ["WAIT", "ASSERT"]),
    _element("p8.inv.progress", "自盘/复核进度", "text",
             '[data-testid="inventory-progress"]', ["WAIT", "ASSERT"]),
    _element("p8.inv.open_disc", "未结差异数", "text",
             '[data-testid="inventory-open-discrepancy"]', ["ASSERT"]),
    _element("p8.inv.pending_loss", "待损失认定数", "text",
             '[data-testid="inventory-pending-loss-count"]', ["ASSERT"]),
    _element("p8.inv.actions_text", "当前允许的动作文案", "text",
             '[data-testid="inventory-actions-text"]', ["WAIT", "ASSERT"]),
    _element("p8.inv.baseline_btn", "下达盘点基准按钮", "button",
             '[data-testid="inventory-baseline"]', ["CLICK", "WAIT", "ASSERT"]),
    _element("p8.inv.baseline_form", "下达基准弹窗表单", "text",
             '[data-testid="inventory-baseline-form"]', ["WAIT", "ASSERT"]),
    _element("p8.inv.baseline_submit", "下达并冻结", "button",
             '[data-testid="inventory-baseline-submit"]', ["CLICK", "WAIT"]),
    _element("p8.inv.complete_btn", "完成任务按钮", "button",
             '[data-testid="inventory-complete"]', ["CLICK", "WAIT", "ASSERT"]),
    _element("p8.inv.complete_form", "完成任务弹窗表单", "text",
             '[data-testid="inventory-complete-form"]', ["WAIT", "ASSERT"]),
    _element("p8.inv.complete_unverified", "未复核行数", "text",
             '[data-testid="inventory-unverified-count"]', ["ASSERT"]),
    _element("p8.inv.complete_note", "完成说明", "textarea",
             '[data-testid="inventory-complete-note"]', ["INPUT", "WAIT"],
             constraints={"max_length": 200}),
    _element("p8.inv.complete_submit", "确认完成", "button",
             '[data-testid="inventory-complete-submit"]', ["CLICK", "WAIT"]),
    # ---- 明细表（detail.vue 130-208）----
    _element("p8.inv.item_table", "明细表格根节点", "text",
             '[data-testid="inventory-item-table"]', ["WAIT", "ASSERT"]),
    # el-table 表头全选：Element Plus 把 checkbox 渲染成 label>span.el-checkbox__inner，
    # 点这个 span 与点表头复选框等价（label 的隐式关联会转发到 input）。
    _element("p8.inv.select_all", "明细表头全选复选框", "text",
             '[data-testid="inventory-item-table"] .el-table__header-wrapper .el-checkbox__inner',
             ["CLICK", "WAIT"],
             fallbacks=[".el-table__header-wrapper .el-checkbox__inner"]),
    _element("p8.inv.row_checkbox", "明细行复选框（行作用域内）", "text",
             '.el-checkbox__inner', ["CLICK", "WAIT"]),
    _element("p8.inv.selfcheck_btn", "行内自盘按钮（行作用域内）", "button",
             '[data-testid="inventory-selfcheck"]', ["CLICK", "WAIT", "ASSERT"]),
    _element("p8.inv.verify_btn", "行内复核按钮（行作用域内）", "button",
             '[data-testid="inventory-verify"]', ["CLICK", "WAIT", "ASSERT"]),
    _element("p8.inv.batch_btn", "批量自盘按钮", "button",
             '[data-testid="inventory-selfcheck-batch"]', ["CLICK", "WAIT", "ASSERT"]),
    _element("p8.inv.item_actual_tag", "行内自盘结果标签（行作用域内）", "text",
             '[data-testid^="inventory-item-actual-"]', ["ASSERT"]),
    _element("p8.inv.item_verify_tag", "行内复核状态标签（行作用域内）", "text",
             '[data-testid^="inventory-item-verify-"]', ["ASSERT"]),
    _element("p8.inv.item_baseline_tag", "行内基准快照摘要（行作用域内）", "text",
             '[data-testid^="inventory-item-baseline-"]', ["ASSERT"]),
    # ---- 自盘弹窗 ----
    _element("p8.inv.selfcheck_form", "自盘弹窗表单", "text",
             '[data-testid="inventory-selfcheck-form"]', ["WAIT", "ASSERT"]),
    _element("p8.inv.selfcheck_status", "实际状态单选组", "text",
             '[data-testid="inventory-selfcheck-status"]', ["WAIT", "ASSERT"]),
    # 单选组没有独立 testid，按「第几个 el-radio」定位：平台用 cssselect2 校验元素定位，
    # Playwright 的 `:has-text()` / `:has()` 在**元素定位**里会被判「CSS 语法不合法」
    # （`SCOPE` 的 css 值不走这条校验，所以行级 `tr:has(...)` 仍可用）。
    # 顺序由 `actualStatusOptions = [FOUND, MISSING, DAMAGED]` 固定：1=在库 2=盘亏 3=损坏。
    _element("p8.inv.selfcheck_missing", "实际状态=盘亏（第 2 个选项）", "text",
             '[data-testid="inventory-selfcheck-status"] .el-radio:nth-child(2)',
             ["CLICK", "WAIT"]),
    _element("p8.inv.selfcheck_found", "实际状态=在库（第 1 个选项）", "text",
             '[data-testid="inventory-selfcheck-status"] .el-radio:nth-child(1)',
             ["CLICK", "WAIT"]),
    _element("p8.inv.selfcheck_location", "实际位置", "input",
             '[data-testid="inventory-selfcheck-location"]', ["INPUT", "WAIT", "ASSERT"],
             constraints={"max_length": 200}),
    _element("p8.inv.selfcheck_note", "自盘备注", "textarea",
             '[data-testid="inventory-selfcheck-note"]', ["INPUT", "WAIT"],
             constraints={"max_length": 500}),
    _element("p8.inv.selfcheck_submit", "提交自盘", "button",
             '[data-testid="inventory-selfcheck-submit"]', ["CLICK", "WAIT"]),
    _element("p8.inv.selfcheck_error", "自盘弹窗错误提示", "text",
             '[data-testid="inventory-selfcheck-error"]', ["WAIT", "ASSERT"]),
    # ---- 批量自盘弹窗 ----
    _element("p8.inv.batch_form", "批量自盘弹窗表单", "text",
             '[data-testid="inventory-selfcheck-batch-form"]', ["WAIT", "ASSERT"]),
    _element("p8.inv.batch_note", "批量自盘备注", "textarea",
             '[data-testid="inventory-selfcheck-batch-note"]', ["INPUT", "WAIT"],
             constraints={"max_length": 500}),
    _element("p8.inv.batch_submit", "提交批量自盘", "button",
             '[data-testid="inventory-selfcheck-batch-submit"]', ["CLICK", "WAIT"]),
    # ---- 复核弹窗 ----
    _element("p8.inv.verify_form", "复核弹窗表单", "text",
             '[data-testid="inventory-verify-form"]', ["WAIT", "ASSERT"]),
    _element("p8.inv.verify_discrepancy", "复核结论=提出差异（第 2 个选项）", "text",
             '[data-testid="inventory-verify-decision"] .el-radio:nth-child(2)',
             ["CLICK", "WAIT"]),
    _element("p8.inv.verify_note", "复核意见", "textarea",
             '[data-testid="inventory-verify-note"]', ["INPUT", "WAIT", "ASSERT"],
             constraints={"max_length": 500}),
    _element("p8.inv.verify_submit", "提交复核", "button",
             '[data-testid="inventory-verify-submit"]', ["CLICK", "WAIT"]),
    # ---- 差异：提交 ----
    _element("p8.inv.disc_submit_btn", "差异提交处置（组内）", "button",
             '[data-testid="inventory-discrepancy-submit"]', ["CLICK", "WAIT", "ASSERT"]),
    _element("p8.inv.disc_submit_form", "提交差异处置弹窗表单", "text",
             '[data-testid="inventory-discrepancy-submit-form"]', ["WAIT", "ASSERT"]),
    _element("p8.inv.disc_resolution", "处置方式下拉", "element_select",
             '[data-testid="inventory-discrepancy-resolution"]', ["SELECT", "WAIT", "ASSERT"]),
    _element("p8.inv.disc_basis", "差异依据", "textarea",
             '[data-testid="inventory-discrepancy-basis"]', ["INPUT", "WAIT", "ASSERT"],
             constraints={"max_length": 500}),
    _element("p8.inv.disc_submit_note", "差异备注", "textarea",
             '[data-testid="inventory-discrepancy-submit-note"]', ["INPUT", "WAIT"],
             constraints={"max_length": 500}),
    _element("p8.inv.disc_submit_confirm", "提交审批", "button",
             '[data-testid="inventory-discrepancy-submit-confirm"]', ["CLICK", "WAIT"]),
    # ---- 差异：审批 ----
    _element("p8.inv.disc_decide_btn", "差异审批（组内）", "button",
             '[data-testid="inventory-discrepancy-decide"]', ["CLICK", "WAIT", "ASSERT"]),
    _element("p8.inv.disc_decide_form", "差异审批弹窗表单", "text",
             '[data-testid="inventory-discrepancy-decide-form"]', ["WAIT", "ASSERT"]),
    _element("p8.inv.disc_comment", "审批意见", "textarea",
             '[data-testid="inventory-discrepancy-comment"]', ["INPUT", "WAIT"],
             constraints={"max_length": 500}),
    _element("p8.inv.disc_decide_confirm", "提交审批决定", "button",
             '[data-testid="inventory-discrepancy-decide-confirm"]', ["CLICK", "WAIT"]),
    _element("p8.inv.disc_decide_error", "审批弹窗错误提示", "text",
             '[data-testid="inventory-discrepancy-decide-error"]', ["WAIT", "ASSERT"]),
    # ---- 差异：衔接后续 ----
    _element("p8.inv.disc_handling_btn", "衔接后续（组内）", "button",
             '[data-testid="inventory-discrepancy-handling"]', ["CLICK", "WAIT", "ASSERT"]),
    _element("p8.inv.disc_handling_form", "衔接后续弹窗表单", "text",
             '[data-testid="inventory-discrepancy-handling-form"]', ["WAIT", "ASSERT"]),
    _element("p8.inv.handling_to_location", "纠正后位置", "input",
             '[data-testid="inventory-handling-to-location"]', ["INPUT", "WAIT"],
             constraints={"max_length": 200}),
    _element("p8.inv.handling_note", "衔接说明", "textarea",
             '[data-testid="inventory-handling-note"]', ["INPUT", "WAIT"],
             constraints={"max_length": 500}),
    _element("p8.inv.handling_confirm", "衔接并转处理中", "button",
             '[data-testid="inventory-discrepancy-handling-confirm"]', ["CLICK", "WAIT"]),
    # ---- 差异：办结 ----
    _element("p8.inv.disc_resolve_btn", "办结差异（组内）", "button",
             '[data-testid="inventory-discrepancy-resolve"]', ["CLICK", "WAIT", "ASSERT"]),
    _element("p8.inv.disc_resolve_form", "办结差异弹窗表单", "text",
             '[data-testid="inventory-discrepancy-resolve-form"]', ["WAIT", "ASSERT"]),
    _element("p8.inv.disc_resolve_note", "办结说明", "textarea",
             '[data-testid="inventory-discrepancy-resolve-note"]', ["INPUT", "WAIT"],
             constraints={"max_length": 500}),
    _element("p8.inv.disc_resolve_confirm", "确认办结", "button",
             '[data-testid="inventory-discrepancy-resolve-confirm"]', ["CLICK", "WAIT"]),
    # ---- 真翻页（P8-04）----
    _element("p8.inv.pagination", "明细分页组件", "text",
             '[data-testid="inventory-item-pagination"]', ["WAIT", "ASSERT"]),
    _element("p8.inv.item_rows", "明细行集合（当前页，一页一行一个基线快照）", "text",
             '[data-testid^="inventory-item-baseline-"]', ["ASSERT"]),
    _element("p8.inv.pager_next", "分页下一页", "button",
             '[data-testid="inventory-item-pagination"] .btn-next', ["CLICK", "WAIT"]),
    _element("p8.inv.row_device", "行内设备编号（行作用域内）", "text",
             '[data-testid="inventory-item-device"]', ["ASSERT"]),
    # ---- 弹窗关闭（负向留在弹窗里时用，避免整页重载）----
    _element("p8.inv.dialog_close", "当前弹窗右上角关闭（弹窗作用域内）", "button",
             ".el-dialog__headerbtn", ["CLICK", "WAIT"]),
]


# ---------------------------------------------------------------- 平台客户端
SESSION: requests.Session | None = None


def session() -> requests.Session:
    global SESSION
    if SESSION is not None:
        return SESSION
    creds = json.loads((LOCAL / "credentials.json").read_text(encoding="utf-8"))["tester"]
    client = requests.Session()
    resp = client.post(f"{PLATFORM}/auth/login",
                       json={"username": creds["username"], "password": creds["password"]},
                       timeout=15)
    resp.raise_for_status()
    client.headers["Authorization"] = f"Bearer {resp.json()['data']['access_token']}"
    SESSION = client
    return client


def _token_expired(resp: requests.Response, body: dict) -> bool:
    if resp.status_code != 401:
        return False
    # 平台对「令牌过期」返回 TOKEN_EXPIRED；无/坏令牌返回 UNAUTHENTICATED。
    # 两者都表示当前 SESSION 不能再用，GET 轮询应重登一次而不是整轮失败。
    return str((body or {}).get("code") or "") in ("TOKEN_EXPIRED", "UNAUTHENTICATED")


def call(method: str, path: str, **kwargs):
    global SESSION
    resp = session().request(method, PLATFORM + path, timeout=180, **kwargs)
    body = resp.json() if resp.content else {}
    if _token_expired(resp, body):
        # 平台 access_token 会过期：长任务轮询（GET /tasks/{id}）不能因为一次 401 就整轮失败。
        # 只对安全方法自动重登并重试一次；POST/PUT 不重放，避免同一操作被执行两次（宁可明确报错）。
        if method.upper() in ("GET", "HEAD"):
            SESSION = None
            resp = session().request(method, PLATFORM + path, timeout=180, **kwargs)
            body = resp.json() if resp.content else {}
        else:
            raise RuntimeError(
                f"平台登录令牌已过期（{method} {path}）：非 GET 请求不自动重放，请重新执行本脚本"
            )
    if resp.status_code >= 400:
        raise RuntimeError(f"{method} {path} -> HTTP {resp.status_code} "
                           f"{json.dumps(body, ensure_ascii=False)[:800]}")
    return body.get("data", body)


def platform_db():
    cfg = json.loads((LOCAL / "config.json").read_text(encoding="utf-8"))
    url = urlsplit(cfg["database_url"])
    user, pwd = unquote(url.username), unquote(url.password)
    host, port = url.hostname, url.port or 3306
    dbname = url.path.lstrip("/").split("?")[0]
    return pymysql.connect(host=host, port=int(port), user=user, password=pwd, database=dbname,
                           charset="utf8mb4", autocommit=True, cursorclass=pymysql.cursors.DictCursor)


def sut_db():
    db = runtime_config()["db"]
    return pymysql.connect(host=db["host"], port=int(db["port"]), user=db["user"],
                           password=db["password"], database=db["database"], charset="utf8mb4",
                           autocommit=True, cursorclass=pymysql.cursors.DictCursor)


def runtime_config() -> dict:
    return json.loads((LOCAL / "a-redesign-runtime.json").read_text(encoding="utf-8"))


def sut_base() -> str:
    return str(runtime_config()["base_url"]).rstrip("/")


def frontend_origin() -> str:
    env = json.loads((LOCAL / "env.json").read_text(encoding="utf-8"))
    port = (env.get("environments") or {}).get("env_a", {}).get("frontend_port") or 18090
    return f"http://127.0.0.1:{int(port)}"


# ---------------------------------------------------------------- 账号解析
def resolve_credentials(aliases: list[str]) -> dict[str, dict[str, str]]:
    """别名 → {username, password, source}：只从 `.local/a-redesign-runtime.json` 取，口令不外露。"""
    runtime_users = (runtime_config().get("users") or {})
    resolved: dict[str, dict[str, str]] = {}
    missing: list[str] = []
    for alias in aliases:
        item = runtime_users.get(alias)
        if item and item.get("username") and item.get("password"):
            resolved[alias] = {"username": item["username"], "password": item["password"],
                               "source": "a-redesign-runtime.json"}
        else:
            missing.append(alias)
    if missing:
        raise RuntimeError(
            "缺少账号别名凭据（.local/a-redesign-runtime.json）：" + "、".join(sorted(missing)))
    return resolved


_VERIFIER_UID: int | None = None


def verifier_uid() -> int:
    """复核人（clerk101）的 user_id。候选接口只返回实验室成员，不含学院资产员；
    建任务只校验 INVENTORY_VERIFY 能力，所以这里直接输入 userId（allow-create）。"""
    global _VERIFIER_UID
    if _VERIFIER_UID is None:
        login = runtime_users([VERIFIER_ALIAS])[VERIFIER_ALIAS]
        conn = sut_db()
        try:
            with conn.cursor() as cur:
                cur.execute("select user_id from sys_user where user_name = %s", (login,))
                row = cur.fetchone()
        finally:
            conn.close()
        if not row:
            raise SystemExit(f"账号 {VERIFIER_ALIAS}({login}) 不在 sys_user")
        _VERIFIER_UID = int(row["user_id"])
    return _VERIFIER_UID


def runtime_users(aliases: list[str]) -> dict[str, str]:
    """别名 → 真实登录名（供 SQL 查 user_id；口令不进 SQL、不进证据）。"""
    return {alias: item["username"] for alias, item in resolve_credentials(aliases).items()}


# ---------------------------------------------------------------- 资产登记（幂等）
def ensure_pages() -> dict[str, int]:
    pages = {p["page_key"]: p["id"] for p in
             (call("GET", f"/projects/{PROJECT_ID}/pages?page_size=100").get("items") or [])}
    for key, name, path, purpose in PAGES:
        if key in pages:
            continue
        created = call("POST", f"/projects/{PROJECT_ID}/pages",
                       json={"page_key": key, "name": name, "path": path,
                             "purpose": purpose, "enabled": True})
        pages[key] = int(created["id"])
    return pages


def ensure_elements(pages: dict[str, int]) -> dict[str, int]:
    """建元素；已存在但定位/允许操作/约束与脚本不一致时就地 PATCH（元素表自愈）。"""
    out: dict[str, int] = {}
    for spec in ELEMENTS:
        page_id = pages[spec["page"]]
        existing = call("GET", f"/pages/{page_id}/elements?page_size=100").get("items") or []
        found = next((e for e in existing if e.get("element_key") == spec["key"]), None)
        locators = [{"priority": index, "kind": "css", "value": value}
                    for index, value in enumerate(spec["fallbacks"], start=2)]
        payload = {
            "element_key": spec["key"], "name": spec["name"],
            "purpose": "P8 Worker 验收：真实页面盘点闭环 / 位置纠错 / 盘亏转待损失",
            "control_type": spec["control"], "locator_type": spec["locator_type"],
            "locator_value": spec["locator_value"], "allowed_actions": spec["actions"],
            "input_constraints": spec["constraints"], "locators": locators,
            "required": False, "sensitive": False, "enabled": True,
        }
        if found:
            current = {
                "locator_value": found.get("locator_value"),
                "locator_type": found.get("locator_type"),
                "allowed_actions": found.get("allowed_actions") or [],
                "input_constraints": found.get("input_constraints") or {},
                "control_type": found.get("control_type"),
            }
            wanted = {
                "locator_value": payload["locator_value"],
                "locator_type": payload["locator_type"],
                "allowed_actions": payload["allowed_actions"],
                "input_constraints": payload["input_constraints"],
                "control_type": payload["control_type"],
            }
            if current != wanted:
                call("PATCH", f"/elements/{found['id']}", json=payload)
            out[spec["key"]] = int(found["id"])
            continue
        created = call("POST", f"/pages/{page_id}/elements", json=payload)
        out[spec["key"]] = int(created["id"])
    return out


def ensure_identities(creds: dict[str, dict[str, str]]) -> list[str]:
    """给 A 侧账号建平台凭据 + 逻辑角色绑定（口令只在进程内从 .local 读出，绝不出现在 stdout）。"""
    secrets_ = {s["name"] for s in
                (call("GET", f"/projects/{PROJECT_ID}/secrets?page_size=100").get("items") or [])}
    bindings = {r["role_key"] for r in
                (call("GET", f"/projects/{PROJECT_ID}/roles?page_size=100").get("items") or [])}
    for alias, item in creds.items():
        for suffix in ("username", "password"):
            name = f"{alias}.{suffix}"
            if name in secrets_:
                continue
            call("POST", f"/projects/{PROJECT_ID}/secrets",
                 json={"name": name, "value": item[suffix], "enabled": True})
            secrets_.add(name)
        if alias not in bindings:
            call("POST", f"/projects/{PROJECT_ID}/roles",
                 json={"role_key": alias, "secret_name": alias})
            bindings.add(alias)
    return sorted(creds)


def ensure_cases() -> dict[str, int]:
    items = call("GET", f"/test-cases?project_id={PROJECT_ID}&page_size=100").get("items") or []
    by_name = {item["name"]: item for item in items}
    out: dict[str, int] = {}
    for spec in CASE_SPECS:
        existing = by_name.get(spec["name"])
        body = {"project_id": PROJECT_ID, "name": spec["name"], "description": spec["desc"],
                "requires": ["module.inventory"], "mutates": True, "enabled": True}
        if existing:
            wanted = (existing.get("description"), existing.get("requires") or [],
                      bool(existing.get("mutates")), bool(existing.get("enabled")))
            if wanted != (spec["desc"], ["module.inventory"], True, True):
                call("PATCH", f"/test-cases/{existing['id']}", json=body)
            out[spec["key"]] = int(existing["id"])
            continue
        created = call("POST", "/test-cases", json=body)
        out[spec["key"]] = int(created["id"])
    return out


# ---------------------------------------------------------------- 步骤构造
class Builder:
    """收步骤 + 给关键断言起名字（证据里按名字回查实取值）。"""

    def __init__(self, mark: str, elements: dict[str, int], db_session: str = DB_SESSION) -> None:
        self.steps: list[dict] = []
        self.named: dict[str, int] = {}
        self.mark = mark
        self.elements = elements
        self.db_session = db_session
        self.logged: set[str] = set()
        # 引擎的 SCOPE 链是**全局**的（不按会话隔离）：链停在行/弹窗里时，下一个新会话的登录框
        # 会解析成 0 个（P6 task 74 的根因）。这里记录「链是否脏」，新会话第一次 LOGIN / 每次 OPEN 前清链。
        self.scope_dirty = False

    # ---- 基础 ----
    def add(self, item: dict, name: str | None = None) -> int:
        self.steps.append(item)
        index = len(self.steps)
        if name:
            self.named[name] = index
        return index

    def step(self, session_name: str, section: str, keyword: str, params: dict,
             timeout: int | None = None, element: str | None = None) -> dict:
        item = {"session": session_name, "section": section, "keyword_code": keyword,
                "params": params, "element_id": self.element_id(element) if element else None}
        if timeout:
            item["timeout_ms"] = timeout
        return item

    def element_id(self, key: str) -> int:
        if key not in self.elements:
            raise KeyError(f"元素 {key} 未在 ELEMENTS/ensure_elements 中登记")
        return self.elements[key]

    def login(self, section: str, alias: str) -> None:
        if alias in self.logged:
            return
        if self.scope_dirty:
            # 清链必须在**已经导航过站内页面**的会话上执行：新会话此刻是 about:blank，
            # 步骤收尾的 origin() 校验会直接抛「仅允许明确的 http/https 地址」。
            self.add(self.step(self.db_session, section, "SCOPE", {"mode": "main"}))
            self.scope_dirty = False
        self.add(self.step(alias, section, "LOGIN", {"role": alias}, timeout=45000))
        self.logged.add(alias)

    # ---- 页面动作 ----
    def open(self, section: str, session_name: str, path: str, timeout: int = 30000) -> int:
        self.scope_dirty = False
        return self.add(self.step(session_name, section, "OPEN", {"path": path}, timeout))

    def wait(self, section: str, session_name: str, element: str, kind: str = "visible",
             timeout: int = 20000) -> int:
        return self.add(self.step(session_name, section, "WAIT", {"kind": kind},
                                  timeout, element))

    def wait_fixed(self, section: str, session_name: str, duration_ms: int) -> int:
        return self.add(self.step(session_name, section, "WAIT",
                                  {"kind": "fixed", "duration_ms": duration_ms},
                                  duration_ms + 5000))

    def click(self, section: str, session_name: str, element: str,
              timeout: int = 20000) -> int:
        return self.add(self.step(session_name, section, "CLICK", {}, timeout, element))

    def input(self, section: str, session_name: str, element: str, value: str,
              timeout: int = 15000) -> int:
        return self.add(self.step(session_name, section, "INPUT", {"value": value},
                                  timeout, element))

    def select(self, section: str, session_name: str, element: str, option: str,
               timeout: int = 20000, query: str | None = None) -> int:
        params = {"by": "label", "option": option}
        if query:
            # 远程/allow-create 下拉：先键入 query，再点文本等于 option 的项
            params["query"] = query
        return self.add(self.step(session_name, section, "SELECT", params, timeout, element))

    def scope_main(self, section: str, session_name: str) -> int:
        self.scope_dirty = False
        return self.add(self.step(session_name, section, "SCOPE", {"mode": "main"}))

    def scope_css(self, section: str, session_name: str, selector: str,
                  timeout: int = 20000) -> int:
        self.scope_dirty = True
        return self.add(self.step(session_name, section, "SCOPE",
                                  {"mode": "css", "value": selector}, timeout))

    def scope_dialog(self, section: str, session_name: str, title: str,
                     timeout: int = 20000) -> int:
        # 进弹窗同样把链改脏：弹窗作用域也是全局的，下一个新会话的登录框会解析成 0 个
        self.scope_dirty = True
        return self.add(self.step(session_name, section, "SCOPE",
                                  {"mode": "dialog", "title_contains": title}, timeout))

    def assert_text(self, section: str, session_name: str, element: str, expected: str,
                    timeout: int = 15000) -> int:
        return self.add(self.step(session_name, section, "ASSERT",
                                  {"kind": "text_contains", "expected": expected},
                                  timeout, element))

    # ---- 接口 ----
    def req(self, session_name: str, section: str, method: str, url: str, body: str | None,
            var: str, name: str | None = None) -> int:
        params: dict = {"method": method, "url": url, "var": var}
        if body:
            params["body"] = body
        return self.add(self.step(session_name, section, "REQUEST", params), name)

    def ok(self, session_name: str, section: str, needle: str,
           method: str | None = None) -> int:
        params = {"url_contains": needle, "body_path": "code", "equals": "200", "within_ms": 5000}
        if method:
            params["method"] = method
        return self.add(self.step(session_name, section, "ASSERT_RESPONSE", params))

    def expect_path(self, session_name: str, section: str, needle: str, body_path: str,
                    equals: str, method: str | None = None,
                    status: int | None = None) -> int:
        """负向/字段断言：body_path 取到的值必须逐字相等（RuoYi 的 403/409 藏在 body.code/data.errorCode）。"""
        params = {"url_contains": needle, "body_path": body_path, "equals": equals,
                  "within_ms": 5000}
        if method:
            params["method"] = method
        if status is not None:
            params["status"] = status
        return self.add(self.step(session_name, section, "ASSERT_RESPONSE", params))

    # ---- 数据库 ----
    def pick(self, section: str, sql: str, into: list[str],
             params: list[str] | None = None, name: str | None = None) -> int:
        body: dict = {"sql": sql, "into": into}
        if params:
            body["params"] = params
        return self.add(self.step(self.db_session, section, "PICK_DATA", body), name)

    def db(self, section: str, sql: str, expect: list[str] | None = None,
           params: list[str] | None = None, rows: int | None = None,
           name: str | None = None) -> int:
        body: dict = {"sql": sql, "within_ms": 8000}
        if params:
            body["params"] = params
        if expect:
            body["expect"] = expect
        if rows is not None:
            body["expect_rows"] = rows
        return self.add(self.step(self.db_session, section, "ASSERT_DB", body), name)


# ---------------------------------------------------------------- SQL 片段
def sql_user_id(alias: str, users: dict[str, str]) -> str:
    return f"select user_id from sys_user where user_name = '{users[alias]}'"


def sql_has_mark(column: str, mark: str) -> str:
    """`%MARK%` 的等价写法：用 locate() 而不是 LIKE，SQL 里不出现 % 就不必担心 pymysql 的 % 格式化。"""
    return f"locate('{mark}', {column}) > 0"


def item_pivot(offsets: list[int]) -> tuple[str, list[str]]:
    """把「第 N 行 itemId」摊成一行多列：一次 PICK_DATA 就能取 10 个 id（into 上限 10）。

    明细按 item_id 升序，等于 create-baseline 的 device_id 升序，所以 offset 与页面行序一致。
    """
    columns = []
    into = []
    for index, offset in enumerate(offsets):
        columns.append(
            f"(select item_id from asset_inventory_item where task_id = :T "
            f"order by item_id asc limit 1 offset {offset}) as i{index}")
        into.append(f"I{offset}=i{index}")
    return "select " + ",\n       ".join(columns), into


def batch_body(offsets: list[int], key: str) -> str:
    rows = ", ".join(f'{{"itemId": ${{I{offset}}}, "actualStatus": "FOUND"}}' for offset in offsets)
    return ('{"items": [' + rows + '],'
            ' "idempotencyKey": "' + key + '"}')


# ---------------------------------------------------------------- 页面动作组合
def ui_open_list(b: Builder, sec: str, sess: str) -> None:
    """列表页永远从 SCOPE main 开始：SCOPE 链是全局的，残留在行/弹窗里会命中 0 个。"""
    b.scope_main(sec, sess)
    b.open(sec, sess, "/asset/inventory")
    b.wait(sec, sess, "p8.inv.page")
    b.wait(sec, sess, "p8.inv.list")


def ui_open_detail(b: Builder, sec: str, sess: str) -> None:
    """列表 →（按 taskId 锁行）→ 行状态 → 行内详情入口 → 详情页根节点。

    OPEN 不能带查询串（平台 400），所以深链一律「打开列表页再点行内入口」。
    """
    ui_open_list(b, sec, sess)
    b.scope_css(sec, sess, '[data-testid="inventory-row-${INV_TASK_ID}"]', timeout=25000)
    b.wait(sec, sess, "p8.inv.row_status")
    b.click(sec, sess, "p8.inv.row_open")
    b.scope_main(sec, sess)
    b.wait(sec, sess, "p8.inv.detail_root", timeout=25000)
    b.wait(sec, sess, "p8.inv.item_table", timeout=25000)
    # el-table 的 loading 遮罩会拦点击，等它消失：这里用固定等待兜住「已渲染但遮罩还在」的窗口
    b.wait_fixed(sec, sess, 600)


def ui_open_item_row(b: Builder, sec: str, sess: str, item_var: str) -> None:
    """按 itemId 锁定明细行：明细表没有行级 testid，用 :has() 从行内自盘标签反推 <tr>。

    SCOPE css 是**叠加**语义（相对当前根再进一层），所以每次都要先回 main，
    否则第二次会变成「在上一行里找这一行」→ 0 个匹配。
    """
    b.scope_main(sec, sess)
    b.scope_css(sec, sess,
                'tr:has([data-testid="inventory-item-actual-${' + item_var + '}"])',
                timeout=25000)


def ui_dialog(b: Builder, sec: str, sess: str, title: str, form: str) -> None:
    b.scope_dialog(sec, sess, title)
    b.wait(sec, sess, form)


def ui_dialog_done(b: Builder, sec: str, sess: str, form: str, settle_ms: int = 800) -> None:
    b.scope_main(sec, sess)
    b.wait(sec, sess, form, kind="hidden")
    b.wait_fixed(sec, sess, settle_ms)


def ui_create_task(b: Builder, sec: str, sess: str, mark: str, task_name: str,
                   remark: str) -> None:
    """页面建任务：实验室 / 名称 / 自盘执行人 / 复核人（计划日期非必填，故意不碰 date-picker）。"""
    b.click(sec, sess, "p8.inv.create")
    ui_dialog(b, sec, sess, "新建盘点任务", "p8.inv.create_form")
    b.select(sec, sess, "p8.inv.create_lab", LAB2_NAME)
    b.input(sec, sess, "p8.inv.create_name", task_name)
    # 候选随实验室变化异步加载（listLabMemberOptions → 退 listPeopleOptions），SELECT 自带重试
    b.select(sec, sess, "p8.inv.create_checker", CHECKER_LABEL, timeout=30000)
    uid = verifier_uid()
    b.select(sec, sess, "p8.inv.create_verifier", str(uid), timeout=30000, query=str(uid))
    # 选中结果由建任务后的 db_task_gate（checker_user_id/verifier_user_id）断言，避免
    # Element Plus 的 selected-item 节点多匹配（LOCATOR_NOT_UNIQUE）
    b.input(sec, sess, "p8.inv.create_remark", remark)
    b.click(sec, sess, "p8.inv.create_submit")
    ui_dialog_done(b, sec, sess, "p8.inv.create_form", settle_ms=1200)


def ui_baseline(b: Builder, sec: str, sess: str) -> None:
    b.click(sec, sess, "p8.inv.baseline_btn")
    ui_dialog(b, sec, sess, "下达盘点基准", "p8.inv.baseline_form")
    b.click(sec, sess, "p8.inv.baseline_submit")
    ui_dialog_done(b, sec, sess, "p8.inv.baseline_form", settle_ms=1500)


def ui_self_check(b: Builder, sec: str, sess: str, item_var: str, note: str,
                  location: str | None = None, missing: bool = False) -> None:
    """单行自盘：锁行 → 自盘 → 弹窗（默认 FOUND，盘亏要点单选）→ 位置/备注 → 提交 → 等弹窗关闭。"""
    ui_open_item_row(b, sec, sess, item_var)
    b.click(sec, sess, "p8.inv.selfcheck_btn")
    ui_dialog(b, sec, sess, "自盘 · ", "p8.inv.selfcheck_form")
    if missing:
        b.click(sec, sess, "p8.inv.selfcheck_missing")
    b.input(sec, sess, "p8.inv.selfcheck_note", note)
    if location:
        b.input(sec, sess, "p8.inv.selfcheck_location", location)
    b.click(sec, sess, "p8.inv.selfcheck_submit")
    ui_dialog_done(b, sec, sess, "p8.inv.selfcheck_form", settle_ms=900)


def ui_batch_self_check_page1(b: Builder, sec: str, sess: str, note: str) -> None:
    """批量自盘第一页：勾表头全选（20 行）→ 批量自盘弹窗（默认 FOUND）→ 提交。"""
    b.scope_main(sec, sess)
    b.click(sec, sess, "p8.inv.select_all")
    b.wait_fixed(sec, sess, 400)
    b.click(sec, sess, "p8.inv.batch_btn")
    ui_dialog(b, sec, sess, "批量自盘", "p8.inv.batch_form")
    b.input(sec, sess, "p8.inv.batch_note", note)
    b.click(sec, sess, "p8.inv.batch_submit")
    ui_dialog_done(b, sec, sess, "p8.inv.batch_form", settle_ms=1200)


def ui_verify(b: Builder, sec: str, sess: str, item_var: str, note: str,
              discrepancy: bool = False) -> None:
    """单行复核：锁行 → 复核 → 弹窗（默认 CONFIRM，提差异要点单选 + 必填意见）→ 提交 → 等弹窗关闭。

    `ui_open_item_row` 自己会先 `SCOPE main`，这里不再重复（SCOPE css 是叠加语义，多一层就 0 个匹配）。
    """
    ui_open_item_row(b, sec, sess, item_var)
    b.click(sec, sess, "p8.inv.verify_btn")
    ui_dialog(b, sec, sess, "复核 · ", "p8.inv.verify_form")
    if discrepancy:
        b.click(sec, sess, "p8.inv.verify_discrepancy")
    b.input(sec, sess, "p8.inv.verify_note", note)
    b.click(sec, sess, "p8.inv.verify_submit")
    ui_dialog_done(b, sec, sess, "p8.inv.verify_form", settle_ms=900)


def ui_complete(b: Builder, sec: str, sess: str, note: str) -> None:
    b.scope_main(sec, sess)
    b.click(sec, sess, "p8.inv.complete_btn")
    ui_dialog(b, sec, sess, "完成任务", "p8.inv.complete_form")
    b.assert_text(sec, sess, "p8.inv.complete_unverified", "0")
    b.input(sec, sess, "p8.inv.complete_note", note)
    b.click(sec, sess, "p8.inv.complete_submit")
    ui_dialog_done(b, sec, sess, "p8.inv.complete_form", settle_ms=1800)


def ui_discrepancy_group(b: Builder, sec: str, sess: str, status: str) -> None:
    b.scope_main(sec, sess)
    b.scope_css(sec, sess, f'[data-testid="inventory-discrepancy-group-{status}"]', timeout=25000)


def api_verify_rest(b: Builder, sec: str, sess: str, mark: str, offsets: list[int],
                    note: str) -> None:
    """逐行复核没有批量接口：先按 10 行一组把 itemId 摊进变量，再逐行 verify-line。

    `version` 省略 → 服务端 `versionOf(null,row)` 取行当前版本，省掉每行两个变量。
    幂等键带 itemId（同一用户+动作的键重复但摘要不同会 409）。
    """
    chunks = [offsets[index:index + 10] for index in range(0, len(offsets), 10)]
    for chunk in chunks:
        sql, into = item_pivot(chunk)
        b.pick(sec, sql, into, ["T=INV_TASK_ID"], name=f"pick_verify_{chunk[0]}")
    first = offsets[0]
    last = offsets[-1]
    for offset in offsets:
        body = ('{"decision": "CONFIRM", "note": "' + note + '",'
                ' "idempotencyKey": "' + mark + '-v${I' + str(offset) + '}-${CASE_RUN_ID}"}')
        b.req(sess, sec, "POST",
              '/dev-api/asset/inventory/tasks/${INV_TASK_ID}/items/${I' + str(offset) + '}/verify-line',
              body, f"V{offset}")
    b.expect_path(sess, sec, f"/items/${{I{first}}}/verify-line", "code", "200", "POST", status=200)
    b.expect_path(sess, sec, f"/items/${{I{last}}}/verify-line", "code", "200", "POST", status=200)


def api_batch_self_check(b: Builder, sec: str, sess: str, mark: str, offsets: list[int],
                         note: str, tag: str) -> None:
    """一次 batch-self-check 补齐第一页之外的自盘行（同一业务命令，逐行点会爆步骤数）。"""
    chunks = [offsets[index:index + 10] for index in range(0, len(offsets), 10)]
    for chunk in chunks:
        sql, into = item_pivot(chunk)
        b.pick(sec, sql, into, ["T=INV_TASK_ID"], name=f"pick_{tag}_{chunk[0]}")
    body = batch_body(offsets, f"{mark}-{tag}-${{CASE_RUN_ID}}")
    b.req(sess, sec, "POST",
          '/dev-api/asset/inventory/tasks/${INV_TASK_ID}/batch-self-check', body, "BATCH2")
    b.expect_path(sess, sec, "/batch-self-check", "code", "200", "POST", status=200)


def db_task_gate(b: Builder, sec: str, mark: str, task_name: str, tag: str) -> None:
    """建任务后的公共断言 + 取 taskId（三条用例都用它，避免复制粘贴走样）。"""
    b.pick(sec, "select task_id from asset_inventory_task where task_name = '" + task_name
                + "' order by task_id desc limit 1", ["INV_TASK_ID=task_id"], name=f"pick_task_{tag}")
    b.db(sec, "select case when t.task_status = 'DRAFT' and t.lab_id = " + str(LAB2)
              + " and t.college_id = " + str(COLLEGE1) + " and t.checker_user_id = :LM2"
              " and t.verifier_user_id = :CLERK and t.baseline_version = 0 then 1 else 0 end as c "
              "from asset_inventory_task t where t.task_id = :T",
         ["c=1"], ["T=INV_TASK_ID", "LM2=LM2_UID", "CLERK=CLERK_UID"],
         name=f"task_draft_{tag}")
    b.db(sec, "select count(*) as c from asset_inventory_item where task_id = :T",
         ["c=0"], ["T=INV_TASK_ID"], name=f"no_item_before_baseline_{tag}")
    b.db(sec, "select count(*) as c from asset_inventory_task where "
              + sql_has_mark("task_name", mark), ["c=1"], name=f"mark_task_once_{tag}")


def db_baseline_gate(b: Builder, sec: str, mark: str, tag: str) -> None:
    """下达基准后的公共断言：全部行基准 + 等量 INVENTORY_FROZEN + 任务 IN_PROGRESS。"""
    b.db(sec, "select case when task_status = 'IN_PROGRESS' and baseline_version = 1 "
              "and baseline_locked_at is not null then 1 else 0 end as c "
              "from asset_inventory_task where task_id = :T",
         ["c=1"], ["T=INV_TASK_ID"], name=f"task_in_progress_{tag}")
    b.db(sec, "select count(*) as c from asset_inventory_item where task_id = :T",
         ["c=" + str(ITEM_TOTAL)], ["T=INV_TASK_ID"], name=f"item_rows_{tag}")
    b.db(sec, "select count(*) as c from asset_inventory_item where task_id = :T "
              "and frozen = 1 and restriction_id is not null",
         ["c=" + str(ITEM_TOTAL)], ["T=INV_TASK_ID"], name=f"item_frozen_{tag}")
    b.db(sec, "select count(*) as c from asset_inventory_item where task_id = :T "
              "and baseline_location is not null and baseline_asset_code is not null",
         ["c=" + str(ITEM_TOTAL)], ["T=INV_TASK_ID"], name=f"baseline_snapshot_{tag}")
    b.db(sec, "select count(*) as c from asset_device_restriction where source_type = 'INVENTORY' "
              "and source_id = :T and restriction_code = 'INVENTORY_FROZEN' and active_marker = 0",
         ["c=" + str(ITEM_TOTAL)], ["T=INV_TASK_ID"], name=f"freeze_restrictions_{tag}")
    b.db(sec, "select count(*) as c from asset_inventory_event where task_id = :T "
              "and action = 'BASELINE_LOCKED'", ["c=1"], ["T=INV_TASK_ID"],
         name=f"baseline_event_{tag}")
    b.db(sec, "select case when count(*) = 1 then 1 else 0 end as c from asset_inventory_task "
              "where task_id = :T and " + sql_has_mark("task_name", mark),
         ["c=1"], ["T=INV_TASK_ID"], name=f"task_marked_{tag}")


# ---------------------------------------------------------------- 用例 A
def build_case_a(mark: str, elements: dict[str, int], users: dict[str, str]) -> Builder:
    b = Builder(mark, elements)
    task_name = f"{mark} 正常盘点闭环"

    # ================================================================ 板块 0
    sec = "0 基线（库值哨兵 + 账号 id）"
    b.login(sec, DB_SESSION)
    ui_open_list(b, sec, DB_SESSION)
    b.assert_text(sec, DB_SESSION, "p8.inv.page", "盘点任务")
    b.pick(sec, "select count(*) as total from asset_device", ["DEV_BASE=total"])
    b.db(sec, "select case when count(*) = :BASE then 1 else 0 end as c from asset_device",
         ["c=1"], ["BASE=DEV_BASE"], name="baseline_device_sentinel")
    b.db(sec, "select count(*) as c from asset_inventory_task where "
              + sql_has_mark("task_name", mark), ["c=0"], name="baseline_no_mark_task")
    b.db(sec, "select count(*) as c from asset_inventory_task where task_name = '" + task_name + "'",
         ["c=0"], name="baseline_no_same_name_task")
    # 基线不假设「全库没有 INVENTORY 冻结」：别人（qa-inventory / 探针）正在同一个库上跑 P8 时，
    # 那样的断言会把别人的在跑任务算成本用例失败。本用例只对自己的 task_id 负责。
    b.pick(sec, sql_user_id(CHECKER_ALIAS, users), ["LM2_UID=user_id"])
    b.pick(sec, sql_user_id(VERIFIER_ALIAS, users), ["CLERK_UID=user_id"])
    b.pick(sec, sql_user_id(APPR_ALIAS, users), ["APPR_UID=user_id"])
    b.pick(sec, sql_user_id(SCHAPPR_ALIAS, users), ["SCHAPPR_UID=user_id"])
    b.db(sec, "select case when college_id = " + str(COLLEGE1) + " and manager_user_id = :LM2 "
              "and status = '0' and del_flag = '0' then 1 else 0 end as c from asset_lab "
              "where lab_id = " + str(LAB2),
         ["c=1"], ["LM2=LM2_UID"], name="lab2_manager_checker")
    # 实验室可盘点设备数从运行期读取：行级编排（第一页 20 行 + 其余 offset）跟着总数走
    b.db(sec, "select case when count(*) = " + str(ITEM_TOTAL) + " then 1 else 0 end as c "
              "from asset_device where lab_id = " + str(LAB2) + " and del_flag = '0' "
              "and device_status <> 'SCRAPPED' and lifecycle_status = 'REGISTERED'",
         ["c=1"], name="lab2_device_count_runtime")

    # ================================================================ 板块 1
    sec = "1 页面建任务（clerk101，lab2）"
    ui_create_task(b, sec, DB_SESSION, mark, task_name,
                   f"{mark} P8-W A 正常盘点：批量自盘全部行、逐行复核后完成任务")
    db_task_gate(b, sec, mark, task_name, "a")
    b.wait_fixed(sec, DB_SESSION, 600)

    # ================================================================ 板块 2
    sec = "2 页面下达基准（冻结 + 基准快照）"
    ui_open_detail(b, sec, DB_SESSION)
    b.assert_text(sec, DB_SESSION, "p8.inv.task_status", "草稿")
    b.assert_text(sec, DB_SESSION, "p8.inv.baseline_version", "0")
    b.assert_text(sec, DB_SESSION, "p8.inv.actions_text", "下达基准")
    ui_baseline(b, sec, DB_SESSION)
    db_baseline_gate(b, sec, mark, "a")
    b.assert_text(sec, DB_SESSION, "p8.inv.task_status", "盘点中")
    b.assert_text(sec, DB_SESSION, "p8.inv.baseline_version", "1")
    b.assert_text(sec, DB_SESSION, "p8.inv.frozen_count", str(ITEM_TOTAL))
    b.assert_text(sec, DB_SESSION, "p8.inv.progress", f"自盘 0/{ITEM_TOTAL}")
    b.assert_text(sec, DB_SESSION, "p8.inv.actions_text", "复核")

    # ================================================================ 板块 3
    sec = "3 页面批量自盘第一页（lab_manager02）"
    b.login(sec, CHECKER_ALIAS)
    ui_open_detail(b, sec, CHECKER_ALIAS)
    b.assert_text(sec, CHECKER_ALIAS, "p8.inv.actions_text", "自盘")
    ui_batch_self_check_page1(b, sec, CHECKER_ALIAS,
                             f"{mark} 整柜核对：第一页设备全部在位")
    b.db(sec, "select count(*) as c from asset_inventory_item where task_id = :T "
              "and actual_status is not null and checker_user_id = :LM2",
         ["c=" + str(PAGE_EFF)], ["T=INV_TASK_ID", "LM2=LM2_UID"], name="page1_checked_rows")
    b.db(sec, "select count(*) as c from asset_inventory_item where task_id = :T "
              "and verify_status = 'PENDING'", ["c=" + str(ITEM_TOTAL)], ["T=INV_TASK_ID"],
         name="selfcheck_resets_verify")

    # ================================================================ 板块 4
    sec = "4 接口补齐其余自盘行（第一页之外，一次 batch-self-check）"
    if REST_OFFSETS:
        api_batch_self_check(b, sec, CHECKER_ALIAS, mark, REST_OFFSETS,
                             f"{mark} 整柜核对：其余设备全部在位", "a-batch")
    # 实验室台数 ≤ 页面一页（P12 演示数据单室 10 台上下）时第一页全选已经覆盖全部行，
    # 不再发一次 items 为空的 batch 调用；下面两条「全部 FOUND」的数量断言口径不变。
    b.db(sec, "select count(*) as c from asset_inventory_item where task_id = :T "
              "and actual_status = 'FOUND'", ["c=" + str(ITEM_TOTAL)], ["T=INV_TASK_ID"],
         name="all_checked_found")
    b.db(sec, "select count(*) as c from asset_inventory_item where task_id = :T "
              "and actual_status = 'FOUND' and checker_user_id = :LM2",
         ["c=" + str(ITEM_TOTAL)], ["T=INV_TASK_ID", "LM2=LM2_UID"], name="checked_by_checker")

    # ================================================================ 板块 5
    sec = "5 页面复核 3 行（clerk101 确认）"
    b.login(sec, VERIFIER_ALIAS)
    ui_open_detail(b, sec, VERIFIER_ALIAS)
    b.assert_text(sec, VERIFIER_ALIAS, "p8.inv.actions_text", "复核")
    b.assert_text(sec, VERIFIER_ALIAS, "p8.inv.progress", f"自盘 {ITEM_TOTAL}/{ITEM_TOTAL}")
    for index, device_id in enumerate(VERIFY_ROWS, start=1):
        b.pick(sec, "select item_id from asset_inventory_item where task_id = :T and device_id = "
                    + str(device_id), [f"A_ITEM{index}=item_id"], ["T=INV_TASK_ID"],
               name=f"pick_row_{index}")
    for index in range(1, len(VERIFY_ROWS) + 1):
        ui_verify(b, sec, VERIFIER_ALIAS, f"A_ITEM{index}",
                  f"{mark} 复核确认：实物在位，与小标签一致")
        b.db(sec, "select case when verify_status = 'CONFIRMED' and verifier_user_id = :CLERK "
                  "then 1 else 0 end as c from asset_inventory_item where task_id = :T "
                  "and item_id = :I",
             ["c=1"], ["T=INV_TASK_ID", "I=A_ITEM" + str(index), "CLERK=CLERK_UID"],
             name=f"row_verified_page_{index}")
    b.assert_text(sec, VERIFIER_ALIAS, "p8.inv.progress",
                  f"复核 {len(VERIFY_ROWS)}/{ITEM_TOTAL}")

    # ================================================================ 板块 6
    sec = "6 接口补齐其余复核行（offset 3..50，逐行 verify-line）"
    api_verify_rest(b, sec, VERIFIER_ALIAS, mark, VERIFY_OFFSETS,
                    f"{mark} 复核确认：台账与实物一致")
    b.db(sec, "select count(*) as c from asset_inventory_item where task_id = :T "
              "and verify_status <> 'PENDING'", ["c=" + str(ITEM_TOTAL)], ["T=INV_TASK_ID"],
         name="all_verified")
    b.db(sec, "select count(*) as c from asset_inventory_item where task_id = :T "
              "and verify_status = 'DISCREPANCY'", ["c=0"], ["T=INV_TASK_ID"],
         name="no_discrepancy_in_normal_close")
    b.db(sec, "select count(*) as c from asset_inventory_discrepancy where task_id = :T",
         ["c=0"], ["T=INV_TASK_ID"], name="no_discrepancy_row")

    # ================================================================ 板块 7
    sec = "7 页面完成任务 + 终局对账"
    ui_open_detail(b, sec, VERIFIER_ALIAS)
    b.assert_text(sec, VERIFIER_ALIAS, "p8.inv.progress",
                  f"自盘 {ITEM_TOTAL}/{ITEM_TOTAL} · 复核 {ITEM_TOTAL}/{ITEM_TOTAL}")
    ui_complete(b, sec, VERIFIER_ALIAS, f"{mark} 全部行已复核，本页盘点完成")
    b.assert_text(sec, VERIFIER_ALIAS, "p8.inv.task_status", "已完成")
    b.assert_text(sec, VERIFIER_ALIAS, "p8.inv.frozen_count", "0")
    b.db(sec, "select case when task_status = 'COMPLETED' and completed_at is not null "
              "and completed_by = :CLERK then 1 else 0 end as c from asset_inventory_task "
              "where task_id = :T", ["c=1"], ["T=INV_TASK_ID", "CLERK=CLERK_UID"],
         name="task_completed")
    # releasedFreezeCount > 0：按「本次 INVENTORY 限制全部 released」等价表达（页面 POST 收不到响应体）
    b.db(sec, "select count(*) as c from asset_device_restriction where source_type = 'INVENTORY' "
              "and source_id = :T and released_at is not null", ["c=" + str(ITEM_TOTAL)],
         ["T=INV_TASK_ID"], name="released_freeze_positive")
    b.db(sec, "select count(*) as c from asset_device_restriction where source_type = 'INVENTORY' "
              "and source_id = :T and active_marker = 0", ["c=0"], ["T=INV_TASK_ID"],
         name="no_active_freeze")
    b.db(sec, "select count(*) as c from asset_inventory_item where task_id = :T and frozen = 1",
         ["c=0"], ["T=INV_TASK_ID"], name="item_frozen_cleared")
    b.db(sec, "select count(*) as c from asset_device_restriction where source_type = 'INVENTORY_LOSS' "
              "and source_id in (select task_id from asset_inventory_task where task_id = :T)",
         ["c=0"], ["T=INV_TASK_ID"], name="no_loss_in_normal_close")
    b.db(sec, "select case when count(*) = :BASE then 1 else 0 end as c from asset_device",
         ["c=1"], ["BASE=DEV_BASE"], name="device_count_unchanged")
    b.db(sec, "select count(*) as c from asset_inventory_task where task_id = :T "
              "and " + sql_has_mark("task_name", mark), ["c=1"], ["T=INV_TASK_ID"],
         name="task_mark_present")
    b.assert_text(sec, VERIFIER_ALIAS, "p8.inv.progress",
                  f"自盘 {ITEM_TOTAL}/{ITEM_TOTAL} · 复核 {ITEM_TOTAL}/{ITEM_TOTAL}")
    return b


# ---------------------------------------------------------------- 用例 B
def build_case_b(mark: str, elements: dict[str, int], users: dict[str, str]) -> Builder:
    b = Builder(mark, elements)
    task_name = f"{mark} 位置差异闭环"
    loc_in = f"{mark}-LOC-1"
    loc_out = f"{mark}-LOC-2"

    # ================================================================ 板块 0
    sec = "0 基线（库值哨兵 + 账号 id）"
    b.login(sec, DB_SESSION)
    ui_open_list(b, sec, DB_SESSION)
    b.assert_text(sec, DB_SESSION, "p8.inv.page", "盘点任务")
    b.db(sec, "select count(*) as c from asset_inventory_task where "
              + sql_has_mark("task_name", mark), ["c=0"], name="baseline_no_mark_task")
    b.pick(sec, sql_user_id(CHECKER_ALIAS, users), ["LM2_UID=user_id"])
    b.pick(sec, sql_user_id(VERIFIER_ALIAS, users), ["CLERK_UID=user_id"])
    b.pick(sec, sql_user_id(APPR_ALIAS, users), ["APPR_UID=user_id"])
    b.db(sec, "select case when count(*) = " + str(ITEM_TOTAL) + " then 1 else 0 end as c "
              "from asset_device where lab_id = " + str(LAB2) + " and del_flag = '0' "
              "and device_status <> 'SCRAPPED' and lifecycle_status = 'REGISTERED'",
         ["c=1"], name="lab2_device_count_runtime")
    # 目标设备必须是「有保管人 + 无 ACTIVE 实物占用」：无保管人时位置纠错只落文本（LOCATION_DIRECT），
    # 就不会有 asset_custody_change（契约要求能衔接 P7 位置纠错）。
    # 不再要求保管人 = lab2 负责人（旧演示数据恰好如此）：P12 演示数据里单室设备的保管人是
    # 实验室成员，要求「负责人本人」会把一批合法环境判红；这里断言「有保管人 + 在本实验室 +
    # 生命周期可盘点」，语义（能走 P7 位置纠错）不变。
    b.db(sec, "select case when d.keeper_user_id is not null and d.lab_id = " + str(LAB2)
              + " and d.del_flag = '0' and d.lifecycle_status = 'REGISTERED' "
              "then 1 else 0 end as c from asset_device d where d.device_id = " + str(DEV_LOC),
         ["c=1"], name="target_device_has_keeper")
    b.db(sec, "select count(*) as c from asset_device_occupancy where device_id = "
              + str(DEV_LOC) + " and occupancy_status = 'ACTIVE' and release_seq = 0",
         ["c=0"], name="target_device_no_occupancy")

    # ================================================================ 板块 1
    sec = "1 页面建任务 + 下达基准"
    ui_create_task(b, sec, DB_SESSION, mark, task_name,
                   f"{mark} P8-W B 位置差异：实测位置与基准不同 → P7 位置纠错 → 办结")
    db_task_gate(b, sec, mark, task_name, "b")
    b.wait_fixed(sec, DB_SESSION, 600)
    ui_open_detail(b, sec, DB_SESSION)
    b.assert_text(sec, DB_SESSION, "p8.inv.actions_text", "下达基准")
    ui_baseline(b, sec, DB_SESSION)
    db_baseline_gate(b, sec, mark, "b")
    b.pick(sec, "select location, keeper_user_id, custody_status from asset_device "
                "where device_id = " + str(DEV_LOC),
           ["LOC_BEFORE=location", "KEEPER_BEFORE=keeper_user_id",
            "CUSTODY_STATUS=custody_status"], name="location_before")
    b.pick(sec, "select count(*) as c from asset_device_custody where device_id = "
                + str(DEV_LOC), ["CUSTODY_BASE=c"], name="custody_before")

    # ================================================================ 板块 2
    sec = "2 页面自盘 3 行（lab_manager02，目标行填实测位置）"
    b.login(sec, CHECKER_ALIAS)
    ui_open_detail(b, sec, CHECKER_ALIAS)
    b.assert_text(sec, CHECKER_ALIAS, "p8.inv.actions_text", "自盘")
    b.pick(sec, "select item_id from asset_inventory_item where task_id = :T and device_id = "
                + str(DEV_LOC), ["B_ITEM=item_id"], ["T=INV_TASK_ID"], name="pick_target_item")
    b.pick(sec, "select item_id from asset_inventory_item where task_id = :T and device_id = "
                + str(DEV_LOC_OTHER[0]), ["B_ITEM2=item_id"], ["T=INV_TASK_ID"], name="pick_row2")
    b.pick(sec, "select item_id from asset_inventory_item where task_id = :T and device_id = "
                + str(DEV_LOC_OTHER[1]), ["B_ITEM3=item_id"], ["T=INV_TASK_ID"], name="pick_row3")
    # 先勾这 3 行再批量自盘（同一结果写 3 行），然后对目标行单独重写实测位置
    b.scope_main(sec, CHECKER_ALIAS)
    for var in ("B_ITEM", "B_ITEM2", "B_ITEM3"):
        ui_open_item_row(b, sec, CHECKER_ALIAS, var)
        b.click(sec, CHECKER_ALIAS, "p8.inv.row_checkbox")
    b.scope_main(sec, CHECKER_ALIAS)
    b.click(sec, CHECKER_ALIAS, "p8.inv.batch_btn")
    ui_dialog(b, sec, CHECKER_ALIAS, "批量自盘", "p8.inv.batch_form")
    b.input(sec, CHECKER_ALIAS, "p8.inv.batch_note", f"{mark} 三台设备现场核对全部在位")
    b.click(sec, CHECKER_ALIAS, "p8.inv.batch_submit")
    ui_dialog_done(b, sec, CHECKER_ALIAS, "p8.inv.batch_form", settle_ms=1200)
    b.db(sec, "select count(*) as c from asset_inventory_item where task_id = :T "
              "and actual_status = 'FOUND'", ["c=3"], ["T=INV_TASK_ID"], name="three_rows_checked")
    ui_self_check(b, sec, CHECKER_ALIAS, "B_ITEM",
                  f"{mark} 现场实测：设备在该实验台，但位置与基准台账不同",
                  location=loc_in)
    b.db(sec, "select case when actual_status = 'FOUND' and actual_location = '" + loc_in
              + "' and verify_status = 'PENDING' then 1 else 0 end as c "
              "from asset_inventory_item where task_id = :T and item_id = :I",
         ["c=1"], ["T=INV_TASK_ID", "I=B_ITEM"], name="target_selfcheck_location")
    b.assert_text(sec, CHECKER_ALIAS, "p8.inv.progress", f"自盘 3/{ITEM_TOTAL}")

    # ================================================================ 板块 3
    sec = "3 页面复核提出差异（clerk101，落 LOCATION）"
    b.login(sec, VERIFIER_ALIAS)
    ui_open_detail(b, sec, VERIFIER_ALIAS)
    b.assert_text(sec, VERIFIER_ALIAS, "p8.inv.actions_text", "复核")
    ui_verify(b, sec, VERIFIER_ALIAS, "B_ITEM",
              f"{mark} 实测位置与基准不一致：现场在 {loc_in}，需要位置纠错", discrepancy=True)
    b.db(sec, "select case when verify_status = 'DISCREPANCY' and verifier_user_id = :CLERK "
              "then 1 else 0 end as c from asset_inventory_item where task_id = :T and item_id = :I",
         ["c=1"], ["T=INV_TASK_ID", "I=B_ITEM", "CLERK=CLERK_UID"], name="target_row_discrepancy")
    b.pick(sec, "select discrepancy_id, discrepancy_type, status from asset_inventory_discrepancy "
                "where task_id = :T and device_id = " + str(DEV_LOC) + " order by discrepancy_id desc "
                "limit 1", ["DISC_ID=discrepancy_id", "DISC_TYPE=discrepancy_type",
                            "DISC_STATUS=status"], ["T=INV_TASK_ID"], name="pick_discrepancy")
    b.db(sec, "select case when discrepancy_type = 'LOCATION' and status = 'OPEN' "
              "and proposed_by is null then 1 else 0 end as c from asset_inventory_discrepancy "
              "where discrepancy_id = :D", ["c=1"], ["D=DISC_ID"], name="discrepancy_location_open")
    # 另外两行确认为「无差异」，避免留下待复核行干扰后面对账
    ui_verify(b, sec, VERIFIER_ALIAS, "B_ITEM2", f"{mark} 复核确认：实物在位")
    ui_verify(b, sec, VERIFIER_ALIAS, "B_ITEM3", f"{mark} 复核确认：实物在位")

    # ================================================================ 板块 4
    sec = "4 页面提交处置（LOCATION_FIX）"
    ui_open_detail(b, sec, VERIFIER_ALIAS)
    b.assert_text(sec, VERIFIER_ALIAS, "p8.inv.open_disc", "1")
    ui_discrepancy_group(b, sec, VERIFIER_ALIAS, "OPEN")
    b.click(sec, VERIFIER_ALIAS, "p8.inv.disc_submit_btn")
    ui_dialog(b, sec, VERIFIER_ALIAS, "提交差异处置", "p8.inv.disc_submit_form")
    b.select(sec, VERIFIER_ALIAS, "p8.inv.disc_resolution", "位置纠错")
    b.input(sec, VERIFIER_ALIAS, "p8.inv.disc_basis",
            f"{mark} 现场实测位置 {loc_in} 与基准台账不同，按位置纠错处理")
    b.input(sec, VERIFIER_ALIAS, "p8.inv.disc_submit_note", f"{mark} 已与实验员当面确认")
    b.click(sec, VERIFIER_ALIAS, "p8.inv.disc_submit_confirm")
    ui_dialog_done(b, sec, VERIFIER_ALIAS, "p8.inv.disc_submit_form", settle_ms=1200)
    b.db(sec, "select case when status = 'IN_REVIEW' and proposed_resolution = 'LOCATION_FIX' "
              "and proposed_by = :CLERK and basis is not null then 1 else 0 end as c "
              "from asset_inventory_discrepancy where discrepancy_id = :D",
         ["c=1"], ["D=DISC_ID", "CLERK=CLERK_UID"], name="discrepancy_in_review")

    # ================================================================ 板块 5
    sec = "5 页面学院审批（appr101，审批不改设备档案）"
    b.login(sec, APPR_ALIAS)
    ui_open_detail(b, sec, APPR_ALIAS)
    b.assert_text(sec, APPR_ALIAS, "p8.inv.open_disc", "1")
    ui_discrepancy_group(b, sec, APPR_ALIAS, "IN_REVIEW")
    b.click(sec, APPR_ALIAS, "p8.inv.disc_decide_btn")
    ui_dialog(b, sec, APPR_ALIAS, "差异审批", "p8.inv.disc_decide_form")
    b.input(sec, APPR_ALIAS, "p8.inv.disc_comment", f"{mark} 学院审批：位置差异属实，同意纠错")
    b.click(sec, APPR_ALIAS, "p8.inv.disc_decide_confirm")
    ui_dialog_done(b, sec, APPR_ALIAS, "p8.inv.disc_decide_form", settle_ms=1200)
    b.db(sec, "select case when status = 'APPROVED' and handled_by = :APPR "
              "and handled_at is not null then 1 else 0 end as c "
              "from asset_inventory_discrepancy where discrepancy_id = :D",
         ["c=1"], ["D=DISC_ID", "APPR=APPR_UID"], name="discrepancy_approved")
    b.db(sec, "select case when location = :LOC and keeper_user_id = :KEEPER then 1 else 0 end as c "
              "from asset_device where device_id = " + str(DEV_LOC),
         ["c=1"], ["LOC=LOC_BEFORE", "KEEPER=KEEPER_BEFORE"],
         name="approval_does_not_move_asset")
    b.db(sec, "select case when count(*) = :BASE then 1 else 0 end as c "
              "from asset_device_custody where device_id = " + str(DEV_LOC),
         ["c=1"], ["BASE=CUSTODY_BASE"], name="approval_writes_no_custody")

    # ================================================================ 板块 6
    sec = "6 页面衔接 P7 位置纠错（clerk101，toLocation=LOC-2）"
    b.login(sec, VERIFIER_ALIAS)
    ui_open_detail(b, sec, VERIFIER_ALIAS)
    ui_discrepancy_group(b, sec, VERIFIER_ALIAS, "APPROVED")
    b.click(sec, VERIFIER_ALIAS, "p8.inv.disc_handling_btn")
    ui_dialog(b, sec, VERIFIER_ALIAS, "衔接后续单据", "p8.inv.disc_handling_form")
    b.input(sec, VERIFIER_ALIAS, "p8.inv.handling_to_location", loc_out)
    b.input(sec, VERIFIER_ALIAS, "p8.inv.handling_note", f"{mark} 按现场实测位置纠正台账")
    b.click(sec, VERIFIER_ALIAS, "p8.inv.handling_confirm")
    ui_dialog_done(b, sec, VERIFIER_ALIAS, "p8.inv.disc_handling_form", settle_ms=1500)
    b.db(sec, "select case when status = 'RESOLVING' and handling_ref_type in "
              "('CUSTODY_CHANGE', 'LOCATION_DIRECT') and handling_ref_id is not null then 1 else 0 end as c "
              "from asset_inventory_discrepancy where discrepancy_id = :D",
         ["c=1"], ["D=DISC_ID"], name="discrepancy_resolving")
    b.db(sec, "select case when location = '" + loc_out + "' then 1 else 0 end as c "
              "from asset_device where device_id = " + str(DEV_LOC),
         ["c=1"], name="device_location_fixed")
    b.db(sec, "select count(*) as c from asset_device_custody where device_id = "
              + str(DEV_LOC) + " and source_type = 'LOCATION_FIX' and to_location = '" + loc_out + "'",
         ["c=1"], name="custody_location_fix_row")
    b.db(sec, "select case when count(*) = :BASE + 1 then 1 else 0 end as c "
              "from asset_device_custody where device_id = " + str(DEV_LOC),
         ["c=1"], ["BASE=CUSTODY_BASE"], name="custody_rows_plus_one")

    # ================================================================ 板块 7
    sec = "7 页面办结 + 终局对账（任务仍 IN_PROGRESS）"
    ui_open_detail(b, sec, VERIFIER_ALIAS)
    ui_discrepancy_group(b, sec, VERIFIER_ALIAS, "RESOLVING")
    b.click(sec, VERIFIER_ALIAS, "p8.inv.disc_resolve_btn")
    ui_dialog(b, sec, VERIFIER_ALIAS, "办结差异", "p8.inv.disc_resolve_form")
    b.input(sec, VERIFIER_ALIAS, "p8.inv.disc_resolve_note",
            f"{mark} 实物在 {loc_out}，台账已纠正，位置一致")
    b.click(sec, VERIFIER_ALIAS, "p8.inv.disc_resolve_confirm")
    ui_dialog_done(b, sec, VERIFIER_ALIAS, "p8.inv.disc_resolve_form", settle_ms=1500)
    b.assert_text(sec, VERIFIER_ALIAS, "p8.inv.open_disc", "0")
    b.assert_text(sec, VERIFIER_ALIAS, "p8.inv.task_status", "盘点中")
    b.assert_text(sec, VERIFIER_ALIAS, "p8.inv.actions_text", "完成任务")
    b.db(sec, "select case when status = 'RESOLVED' and resolved_by = :CLERK "
              "and resolved_at is not null then 1 else 0 end as c "
              "from asset_inventory_discrepancy where discrepancy_id = :D",
         ["c=1"], ["D=DISC_ID", "CLERK=CLERK_UID"], name="discrepancy_resolved")
    b.db(sec, "select case when task_status = 'IN_PROGRESS' then 1 else 0 end as c "
              "from asset_inventory_task where task_id = :T",
         ["c=1"], ["T=INV_TASK_ID"], name="task_still_in_progress")
    b.db(sec, "select case when location = '" + loc_out + "' then 1 else 0 end as c "
              "from asset_device where device_id = " + str(DEV_LOC),
         ["c=1"], name="final_device_location")
    # 不按 source_type 数总条数（历史 P7 可能已有 LOCATION_FIX 行），只认「到目标位置的那一条」
    b.db(sec, "select count(*) as c from asset_device_custody where device_id = "
              + str(DEV_LOC) + " and source_type = 'LOCATION_FIX' and to_location = '" + loc_out + "'",
         ["c=1"], name="final_custody_source_location_fix")
    b.db(sec, "select count(*) as c from asset_inventory_discrepancy where task_id = :T "
              "and status not in ('RESOLVED', 'REJECTED')", ["c=0"], ["T=INV_TASK_ID"],
         name="no_open_discrepancy")
    b.db(sec, "select case when count(*) = " + str(ITEM_TOTAL) + " then 1 else 0 end as c "
              "from asset_device_restriction where source_type = 'INVENTORY' and source_id = :T "
              "and active_marker = 0", ["c=1"], ["T=INV_TASK_ID"], name="freeze_still_held")
    return b


# ---------------------------------------------------------------- 用例 C
def build_case_c(mark: str, elements: dict[str, int], users: dict[str, str]) -> Builder:
    b = Builder(mark, elements)
    task_name = f"{mark} 盘亏转待损失"

    # ================================================================ 板块 0
    sec = "0 基线（库值哨兵 + 账号 id）"
    b.login(sec, DB_SESSION)
    ui_open_list(b, sec, DB_SESSION)
    b.assert_text(sec, DB_SESSION, "p8.inv.page", "盘点任务")
    b.db(sec, "select count(*) as c from asset_inventory_task where "
              + sql_has_mark("task_name", mark), ["c=0"], name="baseline_no_mark_task")
    # 同上：不假设「全库没有待损失认定」，只对自己 task_id 的产物负责
    b.pick(sec, sql_user_id(CHECKER_ALIAS, users), ["LM2_UID=user_id"])
    b.pick(sec, sql_user_id(VERIFIER_ALIAS, users), ["CLERK_UID=user_id"])
    b.pick(sec, sql_user_id(APPR_ALIAS, users), ["APPR_UID=user_id"])
    b.pick(sec, sql_user_id(SCHAPPR_ALIAS, users), ["SCHAPPR_UID=user_id"])
    b.db(sec, "select case when count(*) = " + str(ITEM_TOTAL) + " then 1 else 0 end as c "
              "from asset_device where lab_id = " + str(LAB2) + " and del_flag = '0' "
              "and device_status <> 'SCRAPPED' and lifecycle_status = 'REGISTERED'",
         ["c=1"], name="lab2_device_count_runtime")
    b.db(sec, "select count(*) as c from asset_device_occupancy where device_id = "
              + str(DEV_MISSING) + " and occupancy_status = 'ACTIVE' and release_seq = 0",
         ["c=0"], name="missing_target_no_occupancy")
    b.db(sec, "select case when count(*) = 1 then 1 else 0 end as c from asset_device_occupancy "
              "where device_id = " + str(DEV_ON_LOAN) + " and source_type = 'LOAN' "
              "and source_code = '" + LOAN_CODE + "' and occupancy_status = 'ACTIVE' "
              "and release_seq = 0 and physical = 1", ["c=1"], name="loan_occupancy_active")
    b.pick(sec, "select service_status, location from asset_device where device_id = "
                + str(DEV_MISSING), ["DEV_SVC_BEFORE=service_status", "DEV_LOC_BEFORE=location"],
           name="missing_device_before")

    # ================================================================ 板块 1
    sec = "1 页面建任务 + 下达基准"
    ui_create_task(b, sec, DB_SESSION, mark, task_name,
                   f"{mark} P8-W C 盘亏：在借设备拒记盘亏、盘亏转待损失认定（P8 不核销）")
    db_task_gate(b, sec, mark, task_name, "c")
    b.wait_fixed(sec, DB_SESSION, 600)
    ui_open_detail(b, sec, DB_SESSION)
    b.assert_text(sec, DB_SESSION, "p8.inv.actions_text", "下达基准")
    ui_baseline(b, sec, DB_SESSION)
    db_baseline_gate(b, sec, mark, "c")
    b.pick(sec, "select item_id from asset_inventory_item where task_id = :T and device_id = "
                + str(DEV_ON_LOAN), ["LOAN_ITEM=item_id"], ["T=INV_TASK_ID"], name="pick_loan_item")
    b.pick(sec, "select item_id from asset_inventory_item where task_id = :T and device_id = "
                + str(DEV_MISSING), ["C_ITEM=item_id"], ["T=INV_TASK_ID"], name="pick_missing_item")
    b.pick(sec, "select item_id from asset_inventory_item where task_id = :T and device_id = "
                + str(DEV_LOC_OTHER[0]), ["C_ITEM2=item_id"], ["T=INV_TASK_ID"], name="pick_row2")
    b.pick(sec, "select item_id from asset_inventory_item where task_id = :T and device_id = "
                + str(DEV_LOC_OTHER[1]), ["C_ITEM3=item_id"], ["T=INV_TASK_ID"], name="pick_row3")

    # ================================================================ 板块 2
    sec = "2 页面在借设备记盘亏必须 409（lab_manager02）"
    b.login(sec, CHECKER_ALIAS)
    ui_open_detail(b, sec, CHECKER_ALIAS)
    ui_open_item_row(b, sec, CHECKER_ALIAS, "LOAN_ITEM")
    b.click(sec, CHECKER_ALIAS, "p8.inv.selfcheck_btn")
    ui_dialog(b, sec, CHECKER_ALIAS, "自盘 · ", "p8.inv.selfcheck_form")
    b.click(sec, CHECKER_ALIAS, "p8.inv.selfcheck_missing")
    b.input(sec, CHECKER_ALIAS, "p8.inv.selfcheck_note",
            f"{mark} 现场没看到，但系统显示在借，先按业务核验")
    b.click(sec, CHECKER_ALIAS, "p8.inv.selfcheck_submit")
    # 失败时弹窗不关（submitSelfCheck 只在 ok 时关）：先断言红字，再用红字当证据
    b.wait(sec, CHECKER_ALIAS, "p8.inv.selfcheck_error", timeout=25000)
    b.assert_text(sec, CHECKER_ALIAS, "p8.inv.selfcheck_error", "借用")
    b.assert_text(sec, CHECKER_ALIAS, "p8.inv.selfcheck_error", "不能直接认定盘亏")
    b.scope_dialog(sec, CHECKER_ALIAS, "自盘 · ")
    b.click(sec, CHECKER_ALIAS, "p8.inv.dialog_close")
    b.scope_main(sec, CHECKER_ALIAS)
    b.wait(sec, CHECKER_ALIAS, "p8.inv.selfcheck_form", kind="hidden")
    b.db(sec, "select count(*) as c from asset_inventory_item where task_id = :T and item_id = :I "
              "and actual_status is null", ["c=1"], ["T=INV_TASK_ID", "I=LOAN_ITEM"],
         name="business_active_blocked_no_write")
    # 同一拒绝再走一次接口：页面红字收不到响应体，错误码要单独证一次
    b.req(CHECKER_ALIAS, sec, "POST",
          '/dev-api/asset/inventory/tasks/${INV_TASK_ID}/items/${LOAN_ITEM}/self-check',
          '{"actualStatus": "MISSING", "note": "' + mark + ' 接口复核同一拒绝",'
          ' "idempotencyKey": "' + f"{mark}-c3-loan-${{CASE_RUN_ID}}" + '"}', "LOANCHK")
    b.expect_path(CHECKER_ALIAS, sec, "/self-check", "data.errorCode",
                  "ASSET_INVENTORY_BUSINESS_ACTIVE", "POST", status=409)

    # ================================================================ 板块 3
    sec = "3 页面批量自盘第一页 + 接口补齐其余行"
    ui_open_detail(b, sec, CHECKER_ALIAS)
    ui_batch_self_check_page1(b, sec, CHECKER_ALIAS, f"{mark} 整柜核对：第一页设备全部在位")
    b.db(sec, "select count(*) as c from asset_inventory_item where task_id = :T "
              "and actual_status = 'FOUND'", ["c=" + str(PAGE_EFF)], ["T=INV_TASK_ID"],
         name="page1_checked_rows")
    if REST_OFFSETS:
        api_batch_self_check(b, sec, CHECKER_ALIAS, mark, REST_OFFSETS,
                             f"{mark} 整柜核对：其余设备全部在位", "c-batch")
    b.db(sec, "select count(*) as c from asset_inventory_item where task_id = :T "
              "and actual_status = 'FOUND'", ["c=" + str(ITEM_TOTAL)], ["T=INV_TASK_ID"],
         name="all_checked_found")

    # ================================================================ 板块 4
    sec = "4 页面自盘 MISSING（无占用的夹具设备）"
    ui_open_detail(b, sec, CHECKER_ALIAS)
    ui_self_check(b, sec, CHECKER_ALIAS, "C_ITEM",
                  f"{mark} 柜内未见该设备，问过实验员与值班记录，均未借出",
                  missing=True)
    b.db(sec, "select case when actual_status = 'MISSING' and verify_status = 'PENDING' "
              "and checker_user_id = :LM2 then 1 else 0 end as c from asset_inventory_item "
              "where task_id = :T and item_id = :I",
         ["c=1"], ["T=INV_TASK_ID", "I=C_ITEM", "LM2=LM2_UID"], name="missing_row_checked")
    b.assert_text(sec, CHECKER_ALIAS, "p8.inv.progress", f"自盘 {ITEM_TOTAL}/{ITEM_TOTAL}")

    # ================================================================ 板块 5
    sec = "5 页面复核 3 行（clerk101：目标行提差异，另两行确认）"
    b.login(sec, VERIFIER_ALIAS)
    ui_open_detail(b, sec, VERIFIER_ALIAS)
    b.assert_text(sec, VERIFIER_ALIAS, "p8.inv.actions_text", "复核")
    ui_verify(b, sec, VERIFIER_ALIAS, "C_ITEM",
              f"{mark} 复核盘亏属实：柜内无实物、无借出记录，按盘亏处置", discrepancy=True)
    b.db(sec, "select case when verify_status = 'DISCREPANCY' then 1 else 0 end as c "
              "from asset_inventory_item where task_id = :T and item_id = :I",
         ["c=1"], ["T=INV_TASK_ID", "I=C_ITEM"], name="missing_row_discrepancy")
    b.pick(sec, "select discrepancy_id, discrepancy_type, status from asset_inventory_discrepancy "
                "where task_id = :T and device_id = " + str(DEV_MISSING)
                + " order by discrepancy_id desc limit 1",
           ["DISC_ID=discrepancy_id", "DISC_TYPE=discrepancy_type"],
           ["T=INV_TASK_ID"], name="pick_missing_discrepancy")
    b.db(sec, "select case when discrepancy_type = 'MISSING' and status = 'OPEN' then 1 else 0 end as c "
              "from asset_inventory_discrepancy where discrepancy_id = :D",
         ["c=1"], ["D=DISC_ID"], name="discrepancy_missing_open")
    ui_verify(b, sec, VERIFIER_ALIAS, "C_ITEM2", f"{mark} 复核确认：实物在位")
    ui_verify(b, sec, VERIFIER_ALIAS, "C_ITEM3", f"{mark} 复核确认：实物在位")

    # ================================================================ 板块 6
    sec = "6 接口补齐其余复核行（offset 3..50）"
    api_verify_rest(b, sec, VERIFIER_ALIAS, mark, C_VERIFY_OFFSETS,
                    f"{mark} 复核确认：台账与实物一致")
    b.db(sec, "select count(*) as c from asset_inventory_item where task_id = :T "
              "and verify_status <> 'PENDING'", ["c=" + str(ITEM_TOTAL)], ["T=INV_TASK_ID"],
         name="all_verified")
    # 上面其余行是接口写库：页面还停在「复核 3/总数」，断言进度前必须重新进一次详情页
    # （用例 A 在同一位置已有这段刷新；C 少了它 → 会红在「复核 总数/总数」）
    ui_open_detail(b, sec, VERIFIER_ALIAS)
    b.assert_text(sec, VERIFIER_ALIAS, "p8.inv.progress",
                  f"自盘 {ITEM_TOTAL}/{ITEM_TOTAL} · 复核 {ITEM_TOTAL}/{ITEM_TOTAL}")

    # ================================================================ 板块 7
    sec = "7 页面提交 LOSS_DISPOSAL（clerk101）"
    ui_open_detail(b, sec, VERIFIER_ALIAS)
    ui_discrepancy_group(b, sec, VERIFIER_ALIAS, "OPEN")
    b.click(sec, VERIFIER_ALIAS, "p8.inv.disc_submit_btn")
    ui_dialog(b, sec, VERIFIER_ALIAS, "提交差异处置", "p8.inv.disc_submit_form")
    b.select(sec, VERIFIER_ALIAS, "p8.inv.disc_resolution", "盘亏待损失认定（P9）")
    b.input(sec, VERIFIER_ALIAS, "p8.inv.disc_basis",
            f"{mark} 柜内无实物、无借出记录、无维修在途，按盘亏申报待损失认定")
    b.input(sec, VERIFIER_ALIAS, "p8.inv.disc_submit_note", f"{mark} 已通知实验室负责人复核现场")
    b.click(sec, VERIFIER_ALIAS, "p8.inv.disc_submit_confirm")
    ui_dialog_done(b, sec, VERIFIER_ALIAS, "p8.inv.disc_submit_form", settle_ms=1200)
    b.db(sec, "select case when status = 'IN_REVIEW' and proposed_resolution = 'LOSS_DISPOSAL' "
              "and proposed_by = :CLERK then 1 else 0 end as c "
              "from asset_inventory_discrepancy where discrepancy_id = :D",
         ["c=1"], ["D=DISC_ID", "CLERK=CLERK_UID"], name="loss_discrepancy_in_review")

    # ================================================================ 板块 8
    sec = "8 学院审批必须 403（appr101 无校级范围）"
    b.login(sec, APPR_ALIAS)
    ui_open_detail(b, sec, APPR_ALIAS)
    ui_discrepancy_group(b, sec, APPR_ALIAS, "IN_REVIEW")
    b.click(sec, APPR_ALIAS, "p8.inv.disc_decide_btn")
    ui_dialog(b, sec, APPR_ALIAS, "差异审批", "p8.inv.disc_decide_form")
    b.input(sec, APPR_ALIAS, "p8.inv.disc_comment", f"{mark} 学院审批：同意")
    b.click(sec, APPR_ALIAS, "p8.inv.disc_decide_confirm")
    b.wait(sec, APPR_ALIAS, "p8.inv.disc_decide_error", timeout=25000)
    b.assert_text(sec, APPR_ALIAS, "p8.inv.disc_decide_error", "没有权限")
    b.scope_dialog(sec, APPR_ALIAS, "差异审批")
    b.click(sec, APPR_ALIAS, "p8.inv.dialog_close")
    b.scope_main(sec, APPR_ALIAS)
    b.wait(sec, APPR_ALIAS, "p8.inv.disc_decide_form", kind="hidden")
    b.db(sec, "select case when status = 'IN_REVIEW' and handled_by is null then 1 else 0 end as c "
              "from asset_inventory_discrepancy where discrepancy_id = :D",
         ["c=1"], ["D=DISC_ID"], name="college_approve_blocked_no_write")
    b.req(APPR_ALIAS, sec, "POST",
          '/dev-api/asset/inventory/discrepancies/${DISC_ID}/decide',
          '{"decision": "APPROVE", "comment": "' + mark + ' 接口复核学院越权",'
          ' "idempotencyKey": "' + f"{mark}-c3-college-${{CASE_RUN_ID}}" + '"}', "COLLEGEDECIDE")
    b.expect_path(APPR_ALIAS, sec, "/discrepancies/${DISC_ID}/decide", "data.errorCode",
                  "ASSET_FORBIDDEN", "POST", status=403)

    # ================================================================ 板块 9
    sec = "9 校级审批通过（schappr）"
    b.login(sec, SCHAPPR_ALIAS)
    ui_open_detail(b, sec, SCHAPPR_ALIAS)
    ui_discrepancy_group(b, sec, SCHAPPR_ALIAS, "IN_REVIEW")
    b.click(sec, SCHAPPR_ALIAS, "p8.inv.disc_decide_btn")
    ui_dialog(b, sec, SCHAPPR_ALIAS, "差异审批", "p8.inv.disc_decide_form")
    b.input(sec, SCHAPPR_ALIAS, "p8.inv.disc_comment",
            f"{mark} 校级审批：损失认定手续齐全，同意进入待损失认定（核销在 P9）")
    b.click(sec, SCHAPPR_ALIAS, "p8.inv.disc_decide_confirm")
    ui_dialog_done(b, sec, SCHAPPR_ALIAS, "p8.inv.disc_decide_form", settle_ms=1500)
    b.db(sec, "select case when status = 'APPROVED' and handled_by = :SA then 1 else 0 end as c "
              "from asset_inventory_discrepancy where discrepancy_id = :D",
         ["c=1"], ["D=DISC_ID", "SA=SCHAPPR_UID"], name="school_approved")

    # ================================================================ 板块 10
    sec = "10 页面衔接后续（clerk101，不带参数 → 生成待损失认定）"
    b.login(sec, VERIFIER_ALIAS)
    ui_open_detail(b, sec, VERIFIER_ALIAS)
    ui_discrepancy_group(b, sec, VERIFIER_ALIAS, "APPROVED")
    b.click(sec, VERIFIER_ALIAS, "p8.inv.disc_handling_btn")
    ui_dialog(b, sec, VERIFIER_ALIAS, "衔接后续单据", "p8.inv.disc_handling_form")
    b.input(sec, VERIFIER_ALIAS, "p8.inv.handling_note",
            f"{mark} 盘亏无后续单据：只生成待损失认定，核销在 P9")
    b.click(sec, VERIFIER_ALIAS, "p8.inv.handling_confirm")
    ui_dialog_done(b, sec, VERIFIER_ALIAS, "p8.inv.disc_handling_form", settle_ms=1500)
    b.db(sec, "select case when status = 'RESOLVING' and handling_ref_type = 'PENDING_LOSS' "
              "and handling_ref_id is not null then 1 else 0 end as c "
              "from asset_inventory_discrepancy where discrepancy_id = :D",
         ["c=1"], ["D=DISC_ID"], name="discrepancy_pending_loss")
    b.pick(sec, "select loss_id, loss_code, status from asset_inventory_pending_loss "
                "where discrepancy_id = :D", ["LOSS_ID=loss_id", "LOSS_CODE=loss_code",
                                              "LOSS_STATUS=status"], ["D=DISC_ID"],
           name="pick_pending_loss")
    b.db(sec, "select count(*) as c from asset_inventory_pending_loss where task_id = :T "
              "and status = 'PENDING_LOSS'", ["c=1"], ["T=INV_TASK_ID"], name="pending_loss_row")
    b.db(sec, "select count(*) as c from asset_device_restriction where device_id = "
              + str(DEV_MISSING) + " and source_type = 'INVENTORY_LOSS' and restriction_code = "
              "'INVENTORY_LOSS' and active_marker = 0", ["c=1"], name="inventory_loss_restriction")
    b.db(sec, "select case when service_status = 'STOPPED' then 1 else 0 end as c "
              "from asset_device where device_id = " + str(DEV_MISSING),
         ["c=1"], name="loss_device_stopped")
    b.assert_text(sec, VERIFIER_ALIAS, "p8.inv.pending_loss", "1")

    # ================================================================ 板块 11
    sec = "11 resolve 必须 409（P8 不能把盘亏标成已解决）"
    b.req(VERIFIER_ALIAS, sec, "POST",
          '/dev-api/asset/inventory/discrepancies/${DISC_ID}/resolve',
          '{"note": "' + mark + ' 试图在 P8 办结盘亏（应被拒）",'
          ' "idempotencyKey": "' + f"{mark}-c3-resolve-${{CASE_RUN_ID}}" + '"}', "RESOLVE")
    b.expect_path(VERIFIER_ALIAS, sec, "/discrepancies/${DISC_ID}/resolve", "data.errorCode",
                  "ASSET_INVENTORY_STATE", "POST", status=409)
    b.db(sec, "select case when status = 'RESOLVING' and resolved_at is null then 1 else 0 end as c "
              "from asset_inventory_discrepancy where discrepancy_id = :D",
         ["c=1"], ["D=DISC_ID"], name="resolve_blocked_no_write")

    # ================================================================ 板块 12
    sec = "12 页面完成任务 + 终局对账"
    ui_open_detail(b, sec, VERIFIER_ALIAS)
    b.assert_text(sec, VERIFIER_ALIAS, "p8.inv.actions_text", "完成任务")
    ui_complete(b, sec, VERIFIER_ALIAS,
                f"{mark} 全部行已复核，盘亏转待损失认定（P9 核销）")
    b.assert_text(sec, VERIFIER_ALIAS, "p8.inv.task_status", "已完成")
    b.assert_text(sec, VERIFIER_ALIAS, "p8.inv.frozen_count", "0")
    b.assert_text(sec, VERIFIER_ALIAS, "p8.inv.pending_loss", "1")
    b.assert_text(sec, VERIFIER_ALIAS, "p8.inv.open_disc", "1")
    b.db(sec, "select case when task_status = 'COMPLETED' then 1 else 0 end as c "
              "from asset_inventory_task where task_id = :T",
         ["c=1"], ["T=INV_TASK_ID"], name="task_completed")
    b.db(sec, "select count(*) as c from asset_device_restriction where source_type = 'INVENTORY' "
              "and source_id = :T and active_marker = 0", ["c=0"], ["T=INV_TASK_ID"],
         name="inventory_frozen_cleared")
    b.db(sec, "select count(*) as c from asset_inventory_item where task_id = :T and frozen = 1",
         ["c=0"], ["T=INV_TASK_ID"], name="item_frozen_cleared")
    b.db(sec, "select count(*) as c from asset_device_restriction where device_id = "
              + str(DEV_MISSING) + " and source_type = 'INVENTORY_LOSS' and active_marker = 0",
         ["c=1"], name="loss_restriction_survives_complete")
    b.db(sec, "select case when service_status = 'STOPPED' then 1 else 0 end as c "
              "from asset_device where device_id = " + str(DEV_MISSING),
         ["c=1"], name="loss_device_stays_stopped")
    b.db(sec, "select case when status = 'RESOLVING' and handling_ref_type = 'PENDING_LOSS' "
              "then 1 else 0 end as c from asset_inventory_discrepancy where discrepancy_id = :D",
         ["c=1"], ["D=DISC_ID"], name="discrepancy_still_resolving")
    b.db(sec, "select case when count(*) = 1 then 1 else 0 end as c "
              "from asset_inventory_pending_loss where task_id = :T and status = 'PENDING_LOSS'",
         ["c=1"], ["T=INV_TASK_ID"], name="pending_loss_untouched")
    b.db(sec, "select case when count(*) = 1 then 1 else 0 end as c from asset_device_occupancy "
              "where device_id = " + str(DEV_ON_LOAN) + " and source_type = 'LOAN' "
              "and source_code = '" + LOAN_CODE + "' and occupancy_status = 'ACTIVE' "
              "and release_seq = 0", ["c=1"], name="loan_occupancy_not_released")
    b.db(sec, "select case when count(*) = " + str(ITEM_TOTAL) + " then 1 else 0 end as c "
              "from asset_device_restriction where source_type = 'INVENTORY' and source_id = :T "
              "and released_at is not null", ["c=1"], ["T=INV_TASK_ID"],
         name="released_freeze_positive")
    return b


# ---------------------------------------------------------------- P8-04 真翻页（专用夹具实验室）
PAGE_DEVICE_TOTAL = 25          # 夹具设备数：一页 20 + 一页 5
PAGE_ROWS_UI = 20              # 明细表默认 pageSize（detail.vue: pageSize = ref(20)）


def ensure_page_fixture(suffix: str) -> dict:
    """专用夹具实验室 + 25 台 P12PAGE 设备（不动演示实验室）。

    * 建实验室要校级 LAB_MANAGE：用 asset_mgr（asset_manager 菜单权 + SCHOOL 授权）建，
      负责人指定 lab_manager02（自盘执行人），学院与演示实验室同院（college 1）。
    * 设备走真实「历史补录」入口（schclerk），asset_code = <P12PAGE mark>D01..D25。
    * 幂等：lab_code / asset_code 已存在就复用，不重复建。
    """
    import sys

    if str(PF_ROOT) not in sys.path:
        sys.path.insert(0, str(PF_ROOT))
    from scripts.verify.sut_a_redesign.client import SutClient
    from scripts.verify.sut_a_redesign.config import load_runtime

    sut = SutClient(load_runtime())
    page_mark = PAGE_MARK_PREFIX + suffix
    lab_code = f"P12PAGE_{suffix}"
    lab_name = f"P12 翻页夹具实验室 {suffix}"
    task_name = f"{page_mark} 真翻页验收"

    manager_alias = CHECKER_ALIAS
    manager_login = runtime_users([manager_alias])[manager_alias]
    rows = sut.db_read("select user_id, coalesce(nullif(trim(nick_name), ''), user_name) as name, "
                       "dept_id from sys_user where user_name = %s", (manager_login,))
    if not rows:
        raise SystemExit(f"账号 {manager_alias} 不在 sys_user，无法指定夹具实验室负责人")
    manager_uid = int(rows[0]["user_id"])
    checker_label = _label(str(rows[0]["name"]), manager_uid)

    verifier_login = runtime_users([VERIFIER_ALIAS])[VERIFIER_ALIAS]
    vrow = sut.db_read("select user_id, coalesce(nullif(trim(nick_name), ''), user_name) as name "
                       "from sys_user where user_name = %s", (verifier_login,))
    if not vrow:
        raise SystemExit(f"账号 {VERIFIER_ALIAS} 不在 sys_user，无法指定复核人")
    verifier_label = _label(str(vrow[0]["name"]), int(vrow[0]["user_id"]))

    existing = sut.db_read("select lab_id, lab_name from asset_lab where lab_code = %s", (lab_code,))
    if not existing:
        status, body = sut.api_as("asset_mgr", "POST", "/asset/lab", {
            "labCode": lab_code,
            "labName": lab_name,
            "collegeId": 1,
            "managerUserId": manager_uid,
            "building": "AI-P12PAGE",
            "floorNo": "1",
            "contactPhone": "13800000000",
            "status": "0",
            "remark": f"{page_mark} P8-04 翻页夹具（可整批清理）",
        })
        if status != 200 or body.get("code") != 200:
            raise SystemExit(f"建翻页夹具实验室失败：HTTP {status} {body.get('msg')}")
        existing = sut.db_read("select lab_id, lab_name from asset_lab where lab_code = %s",
                               (lab_code,))
    lab_id = int(existing[0]["lab_id"])
    lab_name = str(existing[0]["lab_name"])

    codes: list[str] = []
    for index in range(1, PAGE_DEVICE_TOTAL + 1):
        code = f"{page_mark}D{index:02d}"
        codes.append(code)
        hit = sut.db_read("select device_id from asset_device where asset_code = %s", (code,))
        if hit:
            continue
        status, body = sut.api_as("schclerk", "POST", "/asset/device/legacy-intake", {
            "assetCode": code,
            "deviceName": f"P12 翻页夹具 {index:02d}",
            "categoryId": 1,
            "labId": lab_id,
            "departmentId": 103,
            "location": f"AI-P12PAGE-{index:02d}",
            "purchasePrice": 1000.00,
            "statusReason": "IN_STOCK",
            "sourceNote": f"{code} P8-04 翻页夹具历史卡片",
            "remark": f"{page_mark} 可整批清理",
        })
        if status != 200 or body.get("code") != 200:
            raise SystemExit(f"建翻页夹具设备 {code} 失败：HTTP {status} {body.get('msg')}")

    total = int(sut.db_scalar("select count(*) from asset_device where asset_code like %s",
                              (page_mark + "%",)) or 0)
    if total != PAGE_DEVICE_TOTAL:
        raise SystemExit(f"夹具实验室设备数 {total} ≠ {PAGE_DEVICE_TOTAL}：翻页断言无法成立")
    return {"mark": page_mark, "labId": lab_id, "labName": lab_name, "taskName": task_name,
            "checkerLabel": checker_label, "verifierLabel": verifier_label, "codes": codes}


def _assert_page_rows(b: Builder, sec: str, sess: str, expected: int) -> None:
    b.add(b.step(sess, sec, "ASSERT", {"kind": "count_equals", "expected": expected}, 25000,
                 "p8.inv.item_rows"))


def _assert_row_code(b: Builder, sec: str, sess: str, row_index: int, code_var: str) -> None:
    """锁第 N 行，断言行内设备编号等于变量里的资产编号（变量由 PICK_DATA 从库里取）。"""
    b.scope_main(sec, sess)
    b.scope_css(sec, sess,
                '[data-testid="inventory-item-table"] .el-table__body tbody '
                f'tr:nth-child({row_index})')
    b.assert_text(sec, sess, "p8.inv.row_device", "${" + code_var + "}")


SQL_PAGE_CODES = ("select "
                  " (select baseline_asset_code from asset_inventory_item where task_id = :T "
                  "  order by item_id limit 1) as c0, "
                  " (select baseline_asset_code from asset_inventory_item where task_id = :T "
                  "  order by item_id limit 1 offset 19) as c19, "
                  " (select baseline_asset_code from asset_inventory_item where task_id = :T "
                  "  order by item_id limit 1 offset 20) as c20, "
                  " (select baseline_asset_code from asset_inventory_item where task_id = :T "
                  "  order by item_id limit 1 offset 24) as c24")


def build_case_d(mark: str, elements: dict[str, int], users: dict[str, str]) -> Builder:
    """P8-04：运行期建「P12PAGE_<runKey>」专用实验室 + 25 台设备 → 页面建任务 → 下达基准 →
    第一页 20 行 / 第二页 5 行 → 跨页不重不漏 → 任务仍 IN_PROGRESS。

    为什么全部改成运行期 REQUEST：Worker 一租到环境就按 snapshot 整库恢复，建库期
    （--no-submit）造的实验室/设备会在用例开始前被清掉。A/B/C 早就是运行期夹具，这里对齐。
    """
    # DB/PICK 步骤落在 schclerk 会话（本用例第一个 LOGIN），避免 about:blank 的 origin 校验
    b = Builder(mark, elements, db_session="schclerk")
    lab_code = "P12PAGE_${CASE_RUN_ID}"
    lab_name = "P12 翻页夹具实验室 ${CASE_RUN_ID}"
    task_name = "P12PAGE_${CASE_RUN_ID} 真翻页验收"

    runner = users["lab_manager02"]
    checker = users["clerk101"]
    conn = sut_db()
    try:
        with conn.cursor() as cur:
            cur.execute("select user_id, coalesce(nullif(trim(nick_name), ''), user_name) as name "
                        "from sys_user where user_name = %s", (runner,))
            row = cur.fetchone()
            if not row:
                raise SystemExit(f"账号 lab_manager02({runner}) 不在 sys_user")
            manager_uid, manager_name = int(row["user_id"]), str(row["name"])
            cur.execute("select user_id, coalesce(nullif(trim(nick_name), ''), user_name) as name "
                        "from sys_user where user_name = %s", (checker,))
            row = cur.fetchone()
            if not row:
                raise SystemExit(f"账号 clerk101({checker}) 不在 sys_user")
            verifier_uid, verifier_name = int(row["user_id"]), str(row["name"])
    finally:
        conn.close()
    checker_label = _label(manager_name, manager_uid)
    _label(verifier_name, verifier_uid)

    sec = "P8-D0 运行期夹具：专用实验室 + 25 台设备（业务接口建，不写库）"
    b.login(sec, "schclerk")
    b.login(sec, "asset_mgr")
    b.pick(sec, "select user_id as manager_id from sys_user where user_name = "
               f"'{runner}'", ["MANAGER_ID=manager_id"], name="pick_manager")
    b.req("asset_mgr", sec, "POST", "/dev-api/asset/lab",
          '{"labCode": "' + lab_code + '", "labName": "' + lab_name + '", '
          '"collegeId": 1, "managerUserId": "${MANAGER_ID}", "building": "AI-P12PAGE", '
          '"floorNo": "1", "contactPhone": "13800000000", "status": "0", '
          '"remark": "P12PAGE 真翻页夹具（运行期建档，可整批清理）"}',
          "LAB_CREATED")
    b.ok("asset_mgr", sec, "/asset/lab", "POST")
    # PICK_DATA 的 SQL 不允许 ${} 拼接：运行期值一律走 :NAME 占位符 + params 映射
    b.pick(sec, "select lab_id, lab_name from asset_lab where lab_code = "
               "concat('P12PAGE_', :ID)", ["LAB_ID=lab_id", "LAB_NAME=lab_name"],
           ["ID=CASE_RUN_ID"], name="pick_lab")
    # expect 右值的运行期引用是 $VAR；PICK 变量名就是 MANAGER_ID，写成 ${} 会在执行前被替换
    b.db(sec, "select college_id, manager_user_id from asset_lab where lab_id = :LAB",
         ["college_id=1", "manager_user_id=${MANAGER_ID}"], ["LAB=LAB_ID"],
         name="fixture_lab_scope")

    for index in range(1, PAGE_DEVICE_TOTAL + 1):
        code = f"P12PAGE_${{CASE_RUN_ID}}D{index:02d}"
        b.req("schclerk", sec, "POST", "/dev-api/asset/device/legacy-intake",
              json.dumps({
                  "assetCode": code,
                  "deviceName": f"P12 翻页夹具 {index:02d}",
                  "categoryId": 1,
                  "labId": "${LAB_ID}",
                  "departmentId": 103,
                  "location": f"AI-P12PAGE-{index:02d}",
                  "purchasePrice": 1000.00,
                  "statusReason": "IN_STOCK",
                  "sourceNote": f"{code} P8-04 翻页夹具历史卡片",
                  "remark": "P12PAGE 真翻页夹具（运行期建档，可整批清理）",
              }, ensure_ascii=False), f"DEV_CREATED_{index}", name=f"create_device_{index}")
        b.ok("schclerk", sec, "/legacy-intake", "POST")

    b.db(sec, "select count(*) as n from asset_device where lab_id = :LAB "
              "and asset_code like concat('P12PAGE_', char(37))",
         [f"n={PAGE_DEVICE_TOTAL}"], ["LAB=LAB_ID"], name="fixture_devices_total")
    b.pick(sec, "select min(device_id) as dev_min, max(device_id) as dev_max, "
               "count(*) as dev_cnt from asset_device where lab_id = :LAB",
           ["DEV_MIN=dev_min", "DEV_MAX=dev_max", "DEV_CNT=dev_cnt"],
           ["LAB=LAB_ID"], name="pick_fixture_device_ids")

    sec = "P8-D1 专用夹具实验室建任务并下达基准"
    # 建任务用 admin（校级、不受学院范围限制）；下达基准仍用 clerk101（设备学院 1 的资产员）
    b.login(sec, "clerk101")
    ui_open_list(b, sec, "clerk101")
    b.click(sec, "clerk101", "p8.inv.create")
    ui_dialog(b, sec, "clerk101", "新建盘点任务", "p8.inv.create_form")
    b.select(sec, "clerk101", "p8.inv.create_lab", "${LAB_NAME}", timeout=30000)
    b.input(sec, "clerk101", "p8.inv.create_name", task_name)
    # 候选人接口修好后，实验室负责人会出现在候选里：按标签选（更接近真实操作）；
    # 若 be 修完仍选不到，再退回 allow-create 直接输入 userId（报告里会注明）。
    b.select(sec, "clerk101", "p8.inv.create_checker", checker_label, timeout=30000)
    b.select(sec, "clerk101", "p8.inv.create_verifier", str(verifier_uid),
             timeout=30000, query=str(verifier_uid))
    b.input(sec, "clerk101", "p8.inv.create_remark", "P12PAGE 真翻页：25 台运行期夹具")
    b.click(sec, "clerk101", "p8.inv.create_submit")
    ui_dialog_done(b, sec, "clerk101", "p8.inv.create_form", settle_ms=1200)
    b.pick(sec, "select task_id from asset_inventory_task where task_name like "
               "concat('P12PAGE_', :ID, char(37)) order by task_id desc limit 1",
           ["INV_TASK_ID=task_id"], ["ID=CASE_RUN_ID"], name="pick_page_task")
    b.db(sec, "select lab_id, task_status from asset_inventory_task where task_id = :T",
         ["lab_id=${LAB_ID}", "task_status=DRAFT"], ["T=INV_TASK_ID"],
         name="page_task_draft")

    b.login(sec, "clerk101")
    ui_open_detail(b, sec, "clerk101")
    ui_baseline(b, sec, "clerk101")
    b.scope_main(sec, "clerk101")
    b.wait(sec, "clerk101", "p8.inv.item_table", timeout=30000)
    b.wait_fixed(sec, "clerk101", 1000)
    b.db(sec, "select count(*) as n from asset_inventory_item where task_id = :T",
         [f"n={PAGE_DEVICE_TOTAL}"], ["T=INV_TASK_ID"], name="page_items_total")
    b.db(sec, "select count(*) as n from asset_inventory_item where task_id = :T and frozen = 1",
         [f"n={PAGE_DEVICE_TOTAL}"], ["T=INV_TASK_ID"], name="page_items_frozen")
    b.db(sec, "select count(distinct device_id) as n from asset_inventory_item where task_id = :T",
         [f"n={PAGE_DEVICE_TOTAL}"], ["T=INV_TASK_ID"], name="page_items_distinct")
    b.db(sec, "select count(*) as n from asset_inventory_item i "
              "join asset_device d on d.device_id = i.device_id "
              "where i.task_id = :T and d.lab_id = :LAB",
         [f"n={PAGE_DEVICE_TOTAL}"], ["T=INV_TASK_ID", "LAB=LAB_ID"],
         name="page_items_in_fixture_lab")
    b.db(sec, "select count(*) as n from asset_inventory_item i "
              "join asset_device d on d.device_id = i.device_id "
              "where i.task_id = :T and d.lab_id <> :LAB",
         ["n=0"], ["T=INV_TASK_ID", "LAB=LAB_ID"], name="page_no_foreign_items")
    b.pick(sec, SQL_PAGE_CODES, ["C0=c0", "C19=c19", "C20=c20", "C24=c24"],
           ["T=INV_TASK_ID"], name="pick_page_codes")

    sec = "P8-D2 第一页 20 行：首行=第 1 台、末行=第 20 台"
    b.scope_main(sec, "clerk101")
    b.wait(sec, "clerk101", "p8.inv.pagination")
    b.assert_text(sec, "clerk101", "p8.inv.pagination", "25")
    _assert_page_rows(b, sec, "clerk101", PAGE_ROWS_UI)
    _assert_row_code(b, sec, "clerk101", 1, "C0")
    _assert_row_code(b, sec, "clerk101", PAGE_ROWS_UI, "C19")

    sec = "P8-D3 翻到第二页：5 行、首行=第 21 台、末行=第 25 台"
    b.scope_main(sec, "clerk101")
    b.click(sec, "clerk101", "p8.inv.pager_next")
    b.wait_fixed(sec, "clerk101", 900)
    _assert_page_rows(b, sec, "clerk101", PAGE_DEVICE_TOTAL - PAGE_ROWS_UI)
    _assert_row_code(b, sec, "clerk101", 1, "C20")
    _assert_row_code(b, sec, "clerk101", PAGE_DEVICE_TOTAL - PAGE_ROWS_UI, "C24")

    sec = "P8-D4 终局：范围只含本实验室/本任务，任务仍 IN_PROGRESS（不自动完成）"
    b.db(sec, "select count(*) as n from asset_inventory_item i "
              "join asset_device d on d.device_id = i.device_id "
              "where i.task_id = :T and d.lab_id = :LAB and i.expected_lab_id = :LAB",
         [f"n={PAGE_DEVICE_TOTAL}"], ["T=INV_TASK_ID", "LAB=LAB_ID"],
         name="page_scope_final")
    b.db(sec, "select count(*) as n from asset_inventory_task where task_id = :T "
              "and task_status = 'IN_PROGRESS'", ["n=1"], ["T=INV_TASK_ID"],
         name="page_task_in_progress")
    return b


CASE_SPECS = [
    {"key": "A", "name": CASE_A, "desc": CASE_DESC_A, "build": build_case_a,
     "aliases": [VERIFIER_ALIAS, CHECKER_ALIAS, APPR_ALIAS, SCHAPPR_ALIAS]},
    {"key": "B", "name": CASE_B, "desc": CASE_DESC_B, "build": build_case_b,
     "aliases": [VERIFIER_ALIAS, CHECKER_ALIAS, APPR_ALIAS, SCHAPPR_ALIAS]},
    {"key": "C", "name": CASE_C, "desc": CASE_DESC_C, "build": build_case_c,
     "aliases": [VERIFIER_ALIAS, CHECKER_ALIAS, APPR_ALIAS, SCHAPPR_ALIAS]},
    {"key": "D", "name": CASE_D,
     "desc": "含真实页面写操作（专用夹具实验室，不碰演示实验室）：asset_mgr 建 "
             "P12PAGE_<runKey> 实验室 + schclerk 建 25 台带 AI_AUTO_TEST_AREDESIGN_P12PAGE_<runKey> "
             "标识的设备 → clerk101 页面建盘点任务（lab=夹具实验室，checker=lab_manager02，"
             "verifier=clerk101）→ 详情页下达基准（25 行全冻结）→ 明细表第一页 20 行（首行=第 1 台、"
             "末行=第 20 台）→ 点分页下一页 → 第二页 5 行（首行=第 21 台、末行=第 25 台）→ "
             "终局断言 25 行/25 台唯一设备/全部属于夹具实验室/无外实验室行/任务仍 IN_PROGRESS。"
             "清理走 clean_worker_a19.py（P12PAGE 谓词，默认 dry-run）。",
     "build": build_case_d,
     "aliases": [VERIFIER_ALIAS, CHECKER_ALIAS, "asset_mgr", "schclerk", "admin"]},
]


# ---------------------------------------------------------------- 提交与自检
def put_steps(case_id: int, steps: list[dict]) -> None:
    payload = [{
        "step_no": index,
        "keyword_code": item["keyword_code"],
        "session": item["session"],
        "section": item["section"],
        "element_id": item.get("element_id"),
        "params": item["params"],
        "timeout_ms": item.get("timeout_ms"),
        "enabled": True,
    } for index, item in enumerate(steps, start=1)]
    call("PUT", f"/test-cases/{case_id}/steps", json={"steps": payload})


def preflight(case_id: int) -> dict:
    """提交前自检：服务端 validate_steps 能过、占位符与内置变量不冲突。"""
    stored = call("GET", f"/test-cases/{case_id}/steps").get("steps") or []
    payload = [{
        "step_no": item["step_no"], "keyword_code": item["keyword_code"],
        "session": item["session"], "section": item.get("section"),
        "element_id": item.get("element_id"), "params": item["params"],
        "timeout_ms": item.get("timeout_ms"), "enabled": item.get("enabled", True),
    } for item in stored]
    call("POST", f"/steps/validate?project_id={PROJECT_ID}", json={"steps": payload})
    collisions = [
        name.partition("=")[0].strip()
        for step in stored if step["keyword_code"] == "PICK_DATA"
        for name in (step["params"].get("into") or [])
        if name.partition("=")[0].strip() in BUILTIN_VARS
    ]
    if collisions:
        raise SystemExit(f"PICK_DATA 变量名与平台内置变量冲突：{sorted(set(collisions))}")
    return {
        "caseId": case_id,
        "stepCount": len(stored),
        "placeholders": sum(json.dumps(s.get("params") or {}, ensure_ascii=False).count("${")
                            for s in stored),
        "keywordCounts": {code: sum(1 for s in stored if s["keyword_code"] == code)
                          for code in sorted({s["keyword_code"] for s in stored})},
        "sections": list(dict.fromkeys(s.get("section") for s in stored if s.get("section"))),
        "sessions": sorted({s.get("session") for s in stored}),
        "uiSteps": sum(1 for s in stored if s["keyword_code"] in
                       ("OPEN", "WAIT", "CLICK", "INPUT", "SCOPE", "ASSERT", "SELECT")),
        "validate": "OK",
    }


def create_task(case_ids: list[int]) -> int:
    idem = "p8-worker-" + str(int(time.time()))
    task = call("POST", "/tasks",
                json={"project_id": PROJECT_ID, "case_ids": case_ids, "repeat": 1},
                headers={"Idempotency-Key": idem})
    return int(task["id"])


def do_submit(task_id: int) -> None:
    """提交任务：平台在这一步才把步骤冻结成 task_case.snapshot。"""
    call("POST", f"/tasks/{task_id}/submit", json={})


def verify_frozen(task_id: int) -> dict:
    conn = platform_db()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT case_no, snapshot FROM task_case WHERE task_id=%s ORDER BY case_no",
                        (task_id,))
            rows = cur.fetchall()
    finally:
        conn.close()
    if not rows:
        raise RuntimeError(f"任务 {task_id} 没有冻结用例快照")
    cases, problems = [], []
    for row in rows:
        raw = row["snapshot"]
        case = json.loads(raw) if isinstance(raw, (str, bytes, bytearray)) else raw
        steps = case["steps"]
        if [s["step_no"] for s in steps] != list(range(1, len(steps) + 1)):
            problems.append(f"用例 {case.get('name')} 步骤号不连续")
        logins = [s for s in steps if s["keyword_code"] == "LOGIN"]
        for item in logins:
            cfg = item.get("login") or {}
            for field in ("username", "password", "submit", "success"):
                if not cfg.get(field) or not cfg[field].get("locator_value"):
                    problems.append(f"LOGIN 第 {item['step_no']} 步缺少 {field} 冻结元素")
        if any("${" in json.dumps(s.get("params") or {}, ensure_ascii=False) for s in logins):
            problems.append("LOGIN 步骤不该含占位符")

        def needs_element(item: dict) -> bool:
            code = item["keyword_code"]
            if code in ("CLICK", "INPUT", "SELECT"):
                return True
            if code in ("WAIT", "ASSERT"):
                return (item.get("params") or {}).get("kind") not in (
                    "fixed", "url_contains", "load_state")
            return False

        missing = [s["step_no"] for s in steps if needs_element(s) and not s.get("element")]
        if missing:
            problems.append(f"用例 {case.get('name')} 界面步骤缺少冻结元素：{missing[:8]}")
        cases.append({
            "caseNo": row["case_no"],
            "caseId": case.get("id"),
            "caseName": case.get("name"),
            "caseRunId": case.get("case_run_id"),
            "stepCount": len(steps),
            "loginCount": len(logins),
            "loginRoles": [s["login"]["role"] for s in logins],
            "sessions": sorted({s.get("session") for s in steps}),
            "sections": list(dict.fromkeys(s["section"] for s in steps if s["section"])),
            "keywordCounts": {code: sum(1 for s in steps if s["keyword_code"] == code)
                              for code in sorted({s["keyword_code"] for s in steps})},
        })
    return {"taskId": task_id, "cases": cases, "problems": problems}


def poll_task(task_id: int, timeout_s: int = 3600) -> dict:
    deadline = time.time() + timeout_s
    last: dict = {}
    while time.time() < deadline:
        last = call("GET", f"/tasks/{task_id}")
        status = (last.get("status") or "").upper()
        if status in ("PASSED", "FAILED", "ERROR", "CANCELLED", "INTERRUPTED", "COMPLETED"):
            break
        time.sleep(5)
    return {"task": last, "results": task_results_payload(task_id)}


def results_from_db(task_id: int) -> dict:
    """从平台库直接拼 `GET /tasks/{id}/results` 的等价结构（reasoning 见 P7 同名函数）。"""
    conn = platform_db()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT id, case_no, case_run_id, case_id FROM task_case "
                        "WHERE task_id=%s ORDER BY case_no", (task_id,))
            cases_meta = {int(r["id"]): r for r in cur.fetchall()}
            cur.execute("SELECT id, task_case_id, case_name, status, error_code, message, "
                        "duration_ms FROM case_result WHERE task_id=%s ORDER BY id", (task_id,))
            case_rows = cur.fetchall()
            cur.execute("SELECT case_result_id, step_no, keyword_code, session, section, status, "
                        "error_code, message, duration_ms, current_url, artifact_id, evidence "
                        "FROM step_result WHERE task_id=%s ORDER BY case_result_id, step_no",
                        (task_id,))
            step_rows = cur.fetchall()
    finally:
        conn.close()
    by_case: dict[int, list[dict]] = {}
    for row in step_rows:
        evidence = row.get("evidence")
        if isinstance(evidence, (str, bytes, bytearray)):
            try:
                evidence = json.loads(evidence)
            except ValueError:
                evidence = {"raw": str(evidence)}
        by_case.setdefault(int(row["case_result_id"]), []).append({
            "step_no": row["step_no"],
            "keyword_code": row["keyword_code"],
            "session": row["session"],
            "section": row["section"],
            "status": row["status"],
            "error_code": row["error_code"],
            "message": row["message"],
            "duration_ms": row["duration_ms"],
            "current_url": row["current_url"],
            "artifact_id": row.get("artifact_id"),
            "evidence": evidence or {},
        })
    cases = []
    for row in case_rows:
        meta = cases_meta.get(int(row["task_case_id"])) or {}
        cases.append({
            "case_no": meta.get("case_no"),
            "case_name": row["case_name"],
            "case_run_id": meta.get("case_run_id"),
            "status": row["status"],
            "error_code": row["error_code"],
            "message": row["message"],
            "duration_ms": row["duration_ms"],
            "steps": by_case.get(int(row["id"]), []),
        })
    return {"cases": cases, "summary": None, "quality": None, "source": "platform-db"}


def task_results_payload(task_id: int) -> dict:
    """优先走平台报表接口；撞 1038 时退回库内结果行（并在证据里留痕）。"""
    try:
        return call("GET", f"/tasks/{task_id}/results")
    except RuntimeError as error:
        payload = results_from_db(task_id)
        payload["fallback"] = f"{error}"[:300]
        return payload


def _blank_stats(path: Path) -> tuple[str | None, float | None, float | None]:
    """纯白判定 + 灰度统计：1440x900 页面截图若均值 ≥250 且方差 ≤1，就是"什么都没画出来"。"""
    try:
        from PIL import Image, ImageStat
    except Exception:  # noqa: BLE001 - 可选能力
        return (None if path.stat().st_size > 2048 else "文件过小，疑似空白"), None, None
    try:
        with Image.open(path) as image:
            grey = image.convert("L")
            stat = ImageStat.Stat(grey)
            mean, var = float(stat.mean[0]), float(stat.var[0])
        if mean >= 250 and var <= 1:
            return f"纯白（mean={mean:.1f} var={var:.2f}）", mean, var
        return None, mean, var
    except Exception as error:  # noqa: BLE001
        return f"无法判定（{error}）"[:120], None, None


def screenshot_sample(task_id: int, per_case: int = 3) -> dict:
    """截图抽样：产物真的落在执行这一步的那张页面上（P6 曾整批拍成纯白）。"""
    origin = frontend_origin()
    conn = platform_db()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT s.step_no, s.keyword_code, s.current_url, s.artifact_id, s.status, "
                "       tc.case_no, a.relative_path, a.size_bytes "
                "  FROM step_result s "
                "  JOIN case_result c ON c.id = s.case_result_id "
                "  JOIN task_case tc ON tc.id = c.task_case_id "
                "  LEFT JOIN artifact a ON a.id = s.artifact_id "
                " WHERE s.task_id=%s AND s.artifact_id IS NOT NULL "
                "   AND s.keyword_code IN ('OPEN','WAIT','CLICK','INPUT','ASSERT','SCOPE') "
                " ORDER BY (s.keyword_code IN ('CLICK','INPUT')) DESC, tc.case_no, s.step_no",
                (task_id,),
            )
            rows = cur.fetchall()
    finally:
        conn.close()
    storage = PF_ROOT / "storage"
    picked: dict[int, int] = {}
    samples = []
    for row in rows:
        case_no = int(row.get("case_no") or 0)
        if picked.get(case_no, 0) >= per_case:
            continue
        picked[case_no] = picked.get(case_no, 0) + 1
        path = storage / row["relative_path"] if row.get("relative_path") else None
        item = {"artifactId": row.get("artifact_id"), "caseNo": row.get("case_no"),
                "stepNo": row.get("step_no"), "keyword": row.get("keyword_code"),
                "stepStatus": row.get("status"), "currentUrl": row.get("current_url"),
                "path": str(path) if path else None, "bytes": row.get("size_bytes")}
        item["urlOk"] = bool((row.get("current_url") or "").startswith(origin))
        if path and path.exists():
            reason, mean, var = _blank_stats(path)
            item["nonBlank"] = reason is None
            item["blankCheck"] = reason or "OK（非纯白）"
            item["greyMean"] = round(mean, 2) if mean is not None else None
            item["greyVar"] = round(var, 2) if var is not None else None
        else:
            item["nonBlank"] = False
            item["blankCheck"] = "产物文件不存在"
        samples.append(item)
    return {"frontendOrigin": origin, "candidateCount": len(rows), "sampled": len(samples),
            "perCase": picked,
            "nonBlankCount": sum(1 for s in samples if s.get("nonBlank")),
            "urlOkCount": sum(1 for s in samples if s.get("urlOk")),
            "samples": samples}


def summarize(results: dict, named_by_case: dict[str, dict[str, int]],
              builders: dict[str, Builder]) -> dict:
    cases = results.get("cases") or []
    steps = [s for c in cases for s in (c.get("steps") or [])]
    counts = {"total": len(steps),
              "passed": sum(1 for s in steps if s.get("status") == "PASS"),
              "failed": sum(1 for s in steps if s.get("status") == "FAIL"),
              "skipped": sum(1 for s in steps if s.get("status") == "SKIPPED")}
    failures = [{"caseNo": c.get("case_no"), "stepNo": s.get("step_no"),
                 "keyword": s.get("keyword_code"), "section": s.get("section"),
                 "errorCode": s.get("error_code"), "message": s.get("message")}
                for c in cases for s in (c.get("steps") or [])
                if s.get("status") in ("FAIL", "SKIPPED")]
    per_case = []
    finals: dict[str, dict] = {}
    for case in cases:
        key = str(case.get("case_no"))
        case_steps = case.get("steps") or []
        by_no = {s.get("step_no"): s for s in case_steps}
        planned = builders.get(key)
        planned_sections = ([planned.steps[i - 1]["section"] for i in range(1, len(planned.steps) + 1)]
                            if planned else [s.get("section") for s in case_steps])
        sections = []
        for name in dict.fromkeys(planned_sections):
            items = [s for s in case_steps if s.get("section") == name]
            sections.append({
                "section": name, "steps": len(items),
                "passed": sum(1 for s in items if s.get("status") == "PASS"),
                "failed": sum(1 for s in items if s.get("status") in ("FAIL", "SKIPPED")),
                "assertDb": sum(1 for s in items if s.get("keyword_code") == "ASSERT_DB"),
                "pageActions": sum(1 for s in items
                                   if s.get("keyword_code") in ("CLICK", "INPUT", "OPEN", "SELECT")),
            })
        per_case.append({
            "caseNo": case.get("case_no"), "caseName": case.get("case_name"),
            "status": case.get("status"), "errorCode": case.get("error_code"),
            "message": case.get("message"), "durationMs": case.get("duration_ms"),
            "steps": len(case_steps),
            "passed": sum(1 for s in case_steps if s.get("status") == "PASS"),
            "assertDb": sum(1 for s in case_steps if s.get("keyword_code") == "ASSERT_DB"),
            "sections": sections,
        })
        for label, no in (named_by_case.get(key) or {}).items():
            step = by_no.get(no)
            planned_step = planned.steps[no - 1] if planned and no <= len(planned.steps) else {}
            evidence = (step or {}).get("evidence") or {}
            db = evidence.get("db") or {}
            pick = evidence.get("pick") or {}
            finals[f"{key}:{label}"] = {
                "caseNo": case.get("case_no"), "stepNo": no,
                "kind": (step or {}).get("keyword_code"),
                "section": (step or {}).get("section"),
                "status": (step or {}).get("status"),
                "sql": db.get("sql") or pick.get("sql") or (planned_step.get("params") or {}).get("sql"),
                "rows": db.get("rows") if db else pick.get("picked"),
                "expect": (planned_step.get("params") or {}).get("expect"),
                "expectRows": (planned_step.get("params") or {}).get("expect_rows"),
            }
    return {"counts": counts, "failures": failures, "cases": per_case, "finalAssertions": finals}


def slim_results(results: dict) -> dict:
    cases = []
    for case in results.get("cases") or []:
        steps = []
        for step in case.get("steps") or []:
            steps.append({
                "step_no": step.get("step_no"),
                "keyword_code": step.get("keyword_code"),
                "section": step.get("section"),
                "session": (step.get("evidence") or {}).get("session"),
                "status": step.get("status"),
                "error_code": step.get("error_code"),
                "message": step.get("message"),
                "duration_ms": step.get("duration_ms"),
                "current_url": step.get("current_url"),
                "artifact_id": step.get("artifact_id"),
                "evidence": step.get("evidence"),
            })
        cases.append({
            "case_no": case.get("case_no"), "case_name": case.get("case_name"),
            "case_run_id": case.get("case_run_id"), "status": case.get("status"),
            "error_code": case.get("error_code"), "message": case.get("message"),
            "duration_ms": case.get("duration_ms"), "steps": steps,
        })
    return {"cases": cases, "summary": results.get("summary"),
            "quality": results.get("quality"), "source": results.get("source"),
            "fallback": results.get("fallback")}


def write_evidence(task_id: int, payload: dict) -> Path:
    EVIDENCE.mkdir(parents=True, exist_ok=True)
    path = EVIDENCE / f"worker-p8-task{task_id}.json"
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, default=str),
                    encoding="utf-8")
    return path


def slim_task(task: dict) -> dict:
    """只留任务结论字段（snapshot 会把冻结元素整份抄进证据，既冗余又容易被误读成"存了口令"）。"""
    keep = ("id", "status", "project_id", "run_id", "case_ids", "repeat_count",
            "created_at", "started_at", "finished_at", "error_code", "message",
            "quality_status", "progress")
    return {k: task.get(k) for k in keep}


def mark_of_task(task_id: int) -> str | None:
    conn = platform_db()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT snapshot FROM task_case WHERE task_id=%s ORDER BY case_no",
                        (task_id,))
            row = cur.fetchone()
    finally:
        conn.close()
    if not row:
        return None
    raw = row["snapshot"]
    text = raw if isinstance(raw, str) else json.dumps(raw, ensure_ascii=False)
    start = text.find(MARK_PREFIX)
    return text[start:start + len(MARK_PREFIX) + 6] if start >= 0 else None


def assemble(task_id: int, mark: str | None, frozen: dict | None,
             builders: dict[str, Builder], case_ids: dict[str, int]) -> dict:
    out = {"task": call("GET", f"/tasks/{task_id}"), "results": task_results_payload(task_id)}
    ordered = [spec["key"] for spec in CASE_SPECS if spec["key"] in builders]
    named_by_case = {str(index): builders[key].named for index, key in enumerate(ordered, start=1)}
    summary = summarize(out["results"], named_by_case, builders)
    return {
        "kind": "worker-p8-run",
        "generatedAt": datetime.now().isoformat(timespec="seconds"),
        "mark": mark,
        "caseIds": case_ids,
        "frozen": frozen,
        "task": slim_task(out["task"]),
        "screenshots": screenshot_sample(task_id),
        "summary": summary,
        "results": slim_results(out["results"]),
    }


def print_report(payload: dict, path: Path) -> None:
    task = payload["task"]
    summary = payload["summary"]
    counts = summary["counts"]
    print(json.dumps({
        "taskId": task.get("id"), "status": task.get("status"),
        "startedAt": task.get("started_at"), "finishedAt": task.get("finished_at"),
        "caseIds": payload.get("caseIds"), "mark": payload.get("mark"),
        "steps": counts,
        "screenshots": {k: payload["screenshots"][k]
                        for k in ("sampled", "nonBlankCount", "urlOkCount")},
        "evidence": str(path),
    }, ensure_ascii=False, indent=2, default=str))
    for case in summary["cases"]:
        print(f"  [case {case['caseNo']} {case['caseName']}] status={case['status']} "
              f"steps={case['steps']} pass={case['passed']} assertDb={case['assertDb']}")
        for item in case["sections"]:
            print(f"      · {item['section']}: steps={item['steps']} pass={item['passed']} "
                  f"fail={item['failed']} assertDb={item['assertDb']} "
                  f"pageActions={item['pageActions']}")
    for item in summary["failures"][:40]:
        print(f"  FAIL case {item['caseNo']} step {item['stepNo']} {item['keyword']} "
              f"{item['section']} {item['errorCode']} {str(item['message'])[:220]}")
    if summary["finalAssertions"]:
        print("  -- 终局断言实取值 --")
    for label, item in summary["finalAssertions"].items():
        print(f"  · {label} expect={item['expect']} "
              f"rows={json.dumps(item['rows'], ensure_ascii=False, default=str)[:260]}")


# ---------------------------------------------------------------- 环境与契约就绪度
def ensure_env_free(code: str = "env_a") -> dict:
    envs = call("GET", "/environments")
    items = envs.get("items") or []
    row = next((r for r in items if r.get("code") == code), None)
    if row is None:
        raise SystemExit(f"环境池里没有 {code}")
    if row.get("status") != "FREE" or row.get("open_lease"):
        raise SystemExit(f"{code} 当前不是空闲：status={row.get('status')} "
                         f"open_lease={row.get('open_lease')}；先等它回 FREE 再提交")
    return row


def contract_readiness() -> dict:
    """探 P8 契约是否已落地（探针，不当证据）：库侧新表/新列在不在 + 后端新路由在不在。"""
    problems = []
    detail = {}
    try:
        conn = sut_db()
        try:
            with conn.cursor() as cur:
                cur.execute("select column_name as c from information_schema.columns "
                            "where table_schema = database() and table_name = 'asset_inventory_task' "
                            "and column_name in ('checker_user_id','verifier_user_id',"
                            "'baseline_version','college_id','completed_by')")
                cols = sorted(r["c"] for r in cur.fetchall())
                detail["taskColumns"] = cols
                if len(cols) < 5:
                    problems.append("迁移 061 未应用：asset_inventory_task 缺列 " + str(cols))
                cur.execute("select column_name as c from information_schema.columns "
                            "where table_schema = database() and table_name = 'asset_inventory_item' "
                            "and column_name in ('baseline_location','frozen','verify_status','version')")
                item_cols = sorted(r["c"] for r in cur.fetchall())
                detail["itemColumns"] = item_cols
                if len(item_cols) < 4:
                    problems.append("迁移 061 未应用：asset_inventory_item 缺列 " + str(item_cols))
                cur.execute("select table_name as t from information_schema.tables "
                            "where table_schema = database() and table_name in "
                            "('asset_inventory_pending_loss','asset_inventory_event',"
                            "'asset_inventory_item_drift','asset_inventory_evidence')")
                tables = sorted(r["t"] for r in cur.fetchall())
                detail["tables"] = tables
                if len(tables) < 4:
                    problems.append("迁移 061 未应用：缺表 " + str(tables))
                cur.execute("select count(*) as n from asset_lab l join sys_user u "
                            "on u.user_id = l.manager_user_id "
                            "where l.lab_id = %s and u.user_name = %s and l.del_flag = '0'",
                            (LAB2, runtime_users([CHECKER_ALIAS])[CHECKER_ALIAS]))
                detail["lab2Manager"] = int(cur.fetchone()["n"])
                if not detail["lab2Manager"]:
                    problems.append(f"lab{LAB2} 的负责人不是 {CHECKER_ALIAS}，用例无法指派 checker")
        finally:
            conn.close()
    except Exception as error:  # noqa: BLE001 - 连不上库就是没就绪
        problems.append(f"A 库连接失败：{error}")

    try:
        creds = resolve_credentials([VERIFIER_ALIAS])[VERIFIER_ALIAS]
        resp = requests.post(f"{sut_base()}/login",
                             json={"username": creds["username"], "password": creds["password"]},
                             timeout=20)
        token = resp.json().get("token")
        if token:
            probe = requests.post(f"{sut_base()}/asset/inventory/tasks/0/create-baseline",
                                  headers={"Authorization": f"Bearer {token}"},
                                  json={"version": 0}, timeout=20)
            body = probe.json() if probe.content else {}
            detail["baselineProbe"] = {"http": probe.status_code, "code": body.get("code"),
                                       "msg": str(body.get("msg"))[:160]}
            if "No static resource" in str(body.get("msg")):
                problems.append("后端 P8 接口未落地：POST /asset/inventory/tasks/{id}/create-baseline 仍是 404 静态资源")
        else:
            problems.append("后端登录探活失败，无法判断 P8 接口")
    except Exception as error:  # noqa: BLE001
        problems.append(f"后端探活异常：{error}")
    detail["problems"] = problems
    detail["ready"] = not problems
    return detail


def audit_ui() -> dict:
    """探针（**不是任务证据**）：把前端页面上真实存在的 data-testid 打出来。

    FE 再改 testid 时先跑这个，再看元素表里哪几个对不上：`--no-submit` 生成用例之前
    把元素那一行改掉，比提交后烧一次租约要快得多。
    """
    from playwright.sync_api import sync_playwright

    creds = resolve_credentials([VERIFIER_ALIAS])[VERIFIER_ALIAS]
    resp = requests.post(f"{sut_base()}/login",
                         json={"username": creds["username"], "password": creds["password"]},
                         timeout=20)
    token = resp.json().get("token")
    origin = frontend_origin()
    found: dict[str, object] = {"list": [], "detail": [], "url": None, "notes": []}

    def collect(page) -> list[str]:
        return sorted(set(page.evaluate(
            "() => Array.from(document.querySelectorAll('[data-testid]'))"
            ".map(e => e.getAttribute('data-testid'))")))

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        try:
            context = browser.new_context(viewport={"width": 1440, "height": 900})
            context.add_cookies([{"name": "Admin-Token", "value": token, "url": origin}])
            page = context.new_page()
            page.goto(origin + "/asset/inventory", wait_until="domcontentloaded", timeout=45000)
            page.wait_for_timeout(2500)
            found["url"] = page.url
            found["list"] = collect(page)
            rows = page.locator('[data-testid^="inventory-row-"]')
            if rows.count():
                entry = rows.first.locator('[data-testid="inventory-open"]')
                try:
                    entry.first.click(timeout=8000)
                    page.wait_for_timeout(2500)
                    found["detail"] = collect(page)
                except Exception as error:  # noqa: BLE001 - 探针只记录，不抛
                    found["notes"].append(f"打开详情失败：{error}"[:200])
            else:
                found["notes"].append("列表里没有 inventory-row-* 行（还没有盘点任务）")
            context.close()
        finally:
            browser.close()

    present = set(found.get("list") or []) | set(found.get("detail") or [])
    expected: dict[str, list[str]] = {}
    for spec in ELEMENTS:
        values = [spec["locator_value"]] + [item for item in spec["fallbacks"] if item.startswith("[")]
        expected[spec["key"]] = [value.split('"')[1] if '"' in value else value for value in values]
    return {
        "probe": True,
        "note": "探针链路，不作为任务证据（AGENTS.md 规则 8）",
        "url": found["url"],
        "notes": found["notes"],
        "expectedTestIds": expected,
        "presentTestIds": sorted(present),
        "missingTestIds": sorted({tid for values in expected.values() for tid in values} - present),
    }


# ---------------------------------------------------------------- main
def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--mark", default=None,
                        help="复用上一轮的 MARK（默认 AI_AUTO_TEST_AREDESIGN_P8_W + 6 位随机）")
    parser.add_argument("--timeout", type=int, default=5400)
    parser.add_argument("--no-submit", action="store_true", help="只建/更新用例与任务，不提交")
    parser.add_argument("--submit-task", type=int, default=None, help="提交一个已建好的任务")
    parser.add_argument("--rebuild-evidence", type=int, default=None, metavar="TASK_ID",
                        help="不重跑，只用平台记录重写证据 JSON")
    parser.add_argument("--audit-ui", action="store_true",
                        help="探针：列出页面真实存在的 data-testid（不作为任务证据）")
    parser.add_argument("--force", action="store_true", help="契约没就绪也照样提交（会得到一堆假失败）")
    parser.add_argument("--lab", type=int, default=None,
                        help="可选：指定实验室 id（默认取 lab_manager02 名下第一个启用实验室）")
    args = parser.parse_args()

    if args.audit_ui:
        print(json.dumps(audit_ui(), ensure_ascii=False, indent=2))
        return

    # 运行期基线：P12 重生演示数据后实验室台数、设备 id、借用编号都会变，
    # 先在库里解析一次（实验室/人员文案/夹具设备/在借编号），再算行数基线。
    print("fixtures", json.dumps(resolve_fixtures(args.lab), ensure_ascii=False))
    print("itemTotal", set_item_total(load_item_total()))

    readiness = contract_readiness()
    print("readiness", json.dumps(readiness, ensure_ascii=False))

    if args.rebuild_evidence:
        frozen = verify_frozen(args.rebuild_evidence)
        mark = args.mark or mark_of_task(args.rebuild_evidence)
        elements = ensure_elements(ensure_pages())
        users = runtime_users(sorted({a for s in CASE_SPECS for a in s["aliases"]}))
        builders = {spec["key"]: spec["build"](mark, elements, users) for spec in CASE_SPECS}
        case_ids = {str(b.get("caseNo")): b.get("caseId") for b in frozen["cases"]}
        payload = assemble(args.rebuild_evidence, mark, frozen, builders, case_ids)
        path = write_evidence(args.rebuild_evidence, payload)
        print_report(payload, path)
        return

    if args.submit_task:
        ensure_env_free()
        do_submit(args.submit_task)
        frozen = verify_frozen(args.submit_task)
        if frozen["problems"]:
            raise SystemExit("冻结快照自检失败：" + "；".join(frozen["problems"]))
        poll_task(args.submit_task, args.timeout)
        mark = args.mark or mark_of_task(args.submit_task)
        elements = ensure_elements(ensure_pages())
        users = runtime_users(sorted({a for s in CASE_SPECS for a in s["aliases"]}))
        builders = {spec["key"]: spec["build"](mark, elements, users) for spec in CASE_SPECS}
        case_ids = {str(b.get("caseNo")): b.get("caseId") for b in frozen["cases"]}
        payload = assemble(args.submit_task, mark, frozen, builders, case_ids)
        path = write_evidence(args.submit_task, payload)
        print_report(payload, path)
        return

    mark = args.mark or (MARK_PREFIX + f"{secrets.randbelow(10 ** 6):06d}")
    aliases = sorted({alias for spec in CASE_SPECS for alias in spec["aliases"]})
    creds = resolve_credentials(aliases)
    ensured = ensure_identities(creds)
    pages = ensure_pages()
    elements = ensure_elements(pages)
    print("pages", len(pages), "elements", len(elements), "identities", len(ensured))

    users = runtime_users(aliases)
    case_ids = ensure_cases()
    builders: dict[str, Builder] = {}
    preflights: dict[str, dict] = {}
    for spec in CASE_SPECS:
        builder = spec["build"](mark, elements, users)
        put_steps(case_ids[spec["key"]], builder.steps)
        builders[spec["key"]] = builder
        preflights[spec["key"]] = preflight(case_ids[spec["key"]])
        print(f"case {spec['key']} id={case_ids[spec['key']]} steps={len(builder.steps)} "
              f"ui={preflights[spec['key']]['uiSteps']} "
              f"keywords={json.dumps(preflights[spec['key']]['keywordCounts'], ensure_ascii=False)}")
    print("mark", mark)
    print("preflight", json.dumps(preflights, ensure_ascii=False))

    task_id = create_task([case_ids[spec["key"]] for spec in CASE_SPECS])
    print("task", task_id, "case_ids", [case_ids[s["key"]] for s in CASE_SPECS],
          "(已建，未提交；冻结发生在 submit)")
    summary_path = EVIDENCE / f"worker-p8-task{task_id}-preflight.json"
    EVIDENCE.mkdir(parents=True, exist_ok=True)
    summary_path.write_text(json.dumps({"mark": mark, "taskId": task_id, "caseIds": case_ids,
                                        "preflight": preflights, "readiness": readiness},
                                       ensure_ascii=False, indent=2, default=str),
                            encoding="utf-8")
    print("preflight-evidence", str(summary_path))
    if args.no_submit:
        return

    if not readiness["ready"] and not args.force:
        raise SystemExit(
            "后端 P8 契约未就绪，拒绝提交（避免用一次租约换一堆假失败）："
            + "；".join(readiness["problems"])
            + "。就绪后重跑本脚本，或先 --no-submit 生成用例。")

    ensure_env_free()
    do_submit(task_id)
    frozen = verify_frozen(task_id)
    print("frozen", json.dumps({k: frozen[k] for k in ("taskId", "problems")}, ensure_ascii=False))
    if frozen["problems"]:
        raise SystemExit("冻结快照自检失败：" + "；".join(frozen["problems"]))

    poll_task(task_id, args.timeout)
    payload = assemble(task_id, mark, frozen, builders, case_ids)
    path = write_evidence(task_id, payload)
    print_report(payload, path)


if __name__ == "__main__":
    main()




