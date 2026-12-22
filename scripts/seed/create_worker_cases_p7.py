"""P7 平台 Worker 正式验收：同院跨室调拨 / 跨院调拨 + 拒收退回 / 越权与代确认拒绝。

这条任务在验什么
--------------
P7 契约（`docs/sut-a-redesign/implementation-plan.md`「P7 契约」）要求：
「调拨必须双方学院（跨院还要学校）批准、**审批不改归属**、交出后设备在途不可用、由**新责任人本人接收**
之后才在一个事务里改实验室/使用部门/保管人/位置并追加保管历史；拒收→RETURN_PENDING（仍不可用）→
调出方本人确认收回才恢复；管理员与旁人都不能代批/代交/代收；旧单级 `/approve` `/complete` 一律 409」。

所以这里不是接口单元测试，而是三条**经平台 Worker 真实执行**的用例（同一任务、按 case_no 串行）：

    用例 A（P7-01 同院跨室）：schclerk 补录夹具设备(lab1，无保管人) → lab_manager01 建单提交(lab1→lab2/keeper lab_manager02)
        → lab_manager02 批 TO_LAB → appr101 批 COLLEGE（此处审批前后库值不变）
        → lab_manager01 在【调拨列表→详情】点「交出」填核对清单 → lab_manager02 在页面点「接收」填清单
        → 终局：lab_id=2 / department_id=101 / keeper=lab_manager02 / location=目标值 / custody RECEIVED，
          custody 恰 +1 且 source_type=TRANSFER、source_id=transfer_id，TRANSFER 占用 release_seq>0，
          来源链（source_type/source_unit_id/registration_id）不变，审批三节点齐全。

    用例 B（P7-02 跨院 + 拒收退回）：lab1→lab6，节点 [FROM_LAB(SKIPPED), FROM_COLLEGE, TO_LAB, TO_COLLEGE, SCHOOL]；
        appr101→lab_manager06→appr102→schappr 逐节点批准 → lab_manager01 交出
        → lab_manager06 在页面「拒收」并写原因（RETURN_PENDING，占用仍 ACTIVE、available=false）
        → 在途期间 student01 预约/借用被拒（409）
        → lab_manager01 确认收回（RETURNED，占用释放、设备可用、归属未变、拒收原因仍可查）。

    用例 C（P7-03 越权与代确认）：同一调拨单上 admin/teacher01/student01 分别尝试 decide/handover/receive，
        以及调入负责人 lab_manager02 抢着交出、调出负责人 lab_manager01 代接收 —— 全部被拒且 errorCode 可区分；
        旧 /approve /complete 409 且指向新流程；设备编辑直改 labId/keeperUserId 后库值不变；
        终局：归属零变化、无多余保管历史、无第二条在途、无多余审批任务。

为什么每个 id 都在运行期取
------------------------
Worker 租用 env_a 时 `env_service.acquire()` 会把库恢复成 baseline；而且**三条用例都 mutates=True**，
`restore_policy.mode == "case"`（task_service.py 的规则：纯写用例逐条恢复），所以**每条用例开始前库都会被
重新恢复**。于是三条用例必须各自独立：每条自己建设备、自己建单、自己收尾，全部 id 一律 `PICK_DATA`
（按 MARK 谓词回查）拿变量后以 `${VAR}` 注入，绝不跨用例引用运行期 id。

界面与接口的分工
--------------
* **页面动作**（这才是 P7 的新东西，也是 Worker 截图必须来自真实页面的原因）：
  审批决定（A 两节点、B 四节点都在页面点「审批决定」并填意见）、交出（备注+清单）、接收（备注+清单）、
  拒收（原因）、确认收回（说明）全部走页面：OPEN 列表 → SCOPE 行 → 行状态 → CLICK 详情入口 →
  等详情根节点/时间线 → CLICK 动作 → SCOPE 弹窗 → INPUT → CLICK 提交 → 等输入框消失（弹窗关闭）→
  ASSERT_DB。每条用例另有「详情节点数 / 允许的动作文案 / 交接清单 / 拒收原因」的只读页面断言。
  页面里没有可见文本兜底：**一律按 data-testid 定位**（见下方「P7 现场事实」的清单）。
* **接口**（REQUEST）：夹具建档与开放范围、建单/提交、以及在途期间的负向（预约/借用被拒）、
  越权负向（admin/teacher01/student01 打开业务页会被拦，页面上根本点不到按钮）、旧入口与设备编辑负向。

三条平台已知行为（照 P5/P6 的写法绕开）
------------------------------------
1) `ASSERT_RESPONSE` 收不到页面 axios 发出的 POST（P5 实测：请求已落库，等待却超时）。所以**页面写操作**
   只用「弹窗关闭 + ASSERT_DB」双证据；接口写操作（REQUEST 走 fetch）才配 ASSERT_RESPONSE。
2) DB 类步骤（PICK_DATA / ASSERT_DB）必须挂在**已登录并导航过站内页面**的会话上：步骤收尾会校验
   `origin(page.url) in allowed_origins`，`about:blank` 直接 ORIGIN_NOT_ALLOWED。本用例统一用
   `DB_SESSION = lab_manager01`（每条用例第一个登录、且一定会打开调拨列表）。
3) 引擎的 SCOPE 链是**全局**的（不按会话隔离）。所以每个新会话第一次 LOGIN 之前、每次 OPEN 之前都补
   `SCOPE main`；否则新会话的登录框会解析成 0 个（P6 的 task 74 就是这么炸的）。

P7 现场事实（2026-12-07 23:0x 核实，写进用例是为了下次别再猜）
----------------------------------------------------------
* 迁移 `059_aredesign_p7_transfer.sql` 已应用，**库侧契约**如下（本脚本的 ASSERT_DB 就按它写）：
  `asset_device_transfer` 增 version / from_college_id / to_college_id / from_department_id /
  to_department_id / approval_instance_id / handover_by|at|note|checklist / receive_by|at|note /
  reject_reason|rejected_by|rejected_at / return_confirmed_by|at|note / device_version_snapshot /
  生成列 active_marker + 唯一键 (device_id, active_marker)；`asset_device_custody` 增
  source_type / source_id / source_code；`asset_approval_policy` 增 `TRANSFER_DEFAULT_V1`
  （同院裁成 FROM_LAB,TO_LAB,COLLEGE；跨院用全序）。
* 后端 P7（`AssetDeviceTransferController/ServiceImpl`，23:07 落地）实测语义（`.local/probe_p7_negative.py`）：
  - `POST /{id}/decide`：非当前节点候选人 → **HTTP 403 `ASSET_FORBIDDEN`**（admin/teacher01/student01 都如此）；
    已过审批再调用 → 409 `ASSET_TRANSFER_STATE`。
  - `POST /{id}/handover`、`/receive`：不是指定交出人/接收人 → **HTTP 403 `ASSET_TRANSFER_ACTOR`**
    （admin/teacher01/lab_manager02 交出、admin/teacher01/lab_manager01 接收都是这个码）；
    没有该权限的角色（student01 接收）→ 403 `ASSET_FORBIDDEN`。
  - `/approve` `/complete`（旧单级）→ **409 `ASSET_WORKFLOW_UPGRADE_REQUIRED`**。
  - 接收时 `department_id` = `selectCollegeDeptIdByLab(toLabId)`：进 lab2（学院 1）→ dept **101**。
  - 调入方负责人**能看到**该行并读到详情（列表按参与关系过滤，不按申请人）。
  - 设备编辑 `PUT /asset/device` 必须先过参数校验（`assetCode` 必填），否则 code=500「资产编码不能为空」——
    那样的负向证明不了「责任字段被守卫」，所以用例带全量必填再试。
* 前端 P7（`RuoYi-Vue3/src/views/asset/transfer/{index,detail}.vue`）真实 data-testid：
  列表 `transfer-list` / 行（运行时写入）`transfer-row-{transferId}` / `transfer-status-{id}` /
  行内详情入口 **`transfer-open`**（2026-12-08 00:0x 由 `transfer-detail` 改名）/ 详情页根节点
  `div[data-testid="transfer-detail"]`（与行内按钮同名，用标签收窄）/ 节点 `transfer-node-{CODE}` /
  时间线 `transfer-timeline`（无事件时是 `transfer-timeline-empty`）/ 允许动作文案 `transfer-actions-text` /
  清单回显 `transfer-checklist`（交出/接收两块）/ 拒收回显 `transfer-reject-reason` /
  动作按钮 `transfer-action-{decide|handover|receive|reject-receive|confirm-return|submit|edit|cancel}` /
  各弹窗独立：`transfer-decide-comment|submit`、`transfer-handover-note|submit`、
  `transfer-receive-note|submit`、`transfer-reject-reason-input|submit`、`transfer-return-note|submit`。
  清单是 checkbox-group（默认全勾），所以用例只填备注并断言库里清单**不含「未勾选」**。
* P7 期间修掉的两处（都在本用例里留了断言防回归）：
  1) `markCompleted` 原先把接收清单写进 `handover_checklist`（059 没有 `receive_checklist` 列）→ 23:45
     be-p7 加列后 **交出/接收清单各存各的**，本用例断言 `receive_checklist` 只含接收项、
     `handover_checklist` 不被覆盖，页面也断言接收块能渲染出接收项。
  2) `ai_are_*` 夹具账号 `pwd_update_date IS NULL` 会在每次硬导航弹「初始密码」模态框，遮罩压住表格使
     行内按钮点不动（task 88 的 `ACTION_TIMEOUT`）→ 23:50 `prepare_accounts.py` 写 `pwd_update_date=NOW()`
     并在重建快照里生效；`SECURITY_HINT_SESSIONS` 现在是空集合，helper 与元素保留备用。
* `--audit-ui` 仍保留：FE 再改 testid 时先跑它（探针，不是任务证据）把真实 testid 打出来，
  改元素表比提交后烧一次租约快。提交前 `contract_readiness()` 也会先探后端契约。

标识与清理（AGENTS.md 规则 5）
-----------------------------
`MARK = AI_AUTO_TEST_AREDESIGN_P7W + 6 位随机数`，贯穿：设备 asset_code / deviceName / 备注 /
调拨 reason / 交出与接收备注 / 拒收原因 / 收回说明 / 开放范围说明 / 幂等键 / 负向用例说明。
三条用例的 asset_code 再带 `-C1/-C2/-C3`，一条确定性谓词就能清干净：
`scripts/verify/sut_a_redesign/clean_worker_p7.py` 先落证据 JSON 再按 MARK 删
（approval_event/task/instance → occupancy → custody → custody_change → transfer →
restriction/loan/reservation/use_event → device → receipt），最后断言 remaining 全 0。
幂等键额外带 `${CASE_RUN_ID}`，同一 MARK 重复提交不会撞旧回执。

用法：
    # 只建/更新用例与任务，不提交（然后打开页面核对，或先跑 --audit-ui）
    .venv\\Scripts\\python.exe scripts\\seed\\create_worker_cases_p7.py --no-submit
    # 探针：列出前端页面上真实存在的 data-testid（不作为任务证据）
    .venv\\Scripts\\python.exe scripts\\seed\\create_worker_cases_p7.py --audit-ui
    # 提交并轮询到终态，证据落 .local/aredesign/evidence/worker-p7-task<ID>.json
    .venv\\Scripts\\python.exe scripts\\seed\\create_worker_cases_p7.py
    # 提交一个已建好的任务（例如 --no-submit 之后）
    .venv\\Scripts\\python.exe scripts\\seed\\create_worker_cases_p7.py --submit-task 91
    # 复用上一轮 MARK 重跑用例（不新建）
    .venv\\Scripts\\python.exe scripts\\seed\\create_worker_cases_p7.py --mark AI_AUTO_TEST_AREDESIGN_P7W123456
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

MARK_PREFIX = "AI_AUTO_TEST_AREDESIGN_P7W"
DB_SESSION = "lab_manager01"
BUILTIN_VARS = {"TASK_ID", "RUN_ID", "CASE_RUN_ID"}

# ---------------------------------------------------------------- 被测环境事实
# 实验室/部门/学院编号不再写死（原来固定 1/2/6/103/101）：`resolve_env()` 在生成步骤前
# 从 A 库读一遍真实主数据（asset_lab / asset_college / sys_dept），把结果写回这些全局量。
# 断言文本不变，变的只是「值从哪来」。P12 重生演示数据只换业务行，主数据仍可解析。
LAB1 = None              # lab_manager01 名下实验室（用例 A/C 的调出方）
LAB2 = None              # lab_manager02 名下实验室（同院跨室接收方）
LAB6 = None              # lab_manager06 名下实验室（跨院接收方）
COLLEGE1 = None
COLLEGE2 = None
DEPT_OF_LAB1 = None      # lab1 的既有使用部门（取该学院下一个子部门，≠ 学院 dept）
DEPT_AFTER_LAB2 = None   # 接收进 lab2 后设备使用部门 = 调入实验室所属学院 dept（059 迁移 §to_department_id）
CATEGORY_ID = 1
DEVICE_LOCATION = "AI-P7W-FIXTURE"
TARGET_LOCATION_A = "AI-P7W-C1-LAB2-SHELF"
TARGET_LOCATION_B = "AI-P7W-C2-LAB6-SHELF"

CASE_A = "P7-01 同院跨室调拨（Worker 写入）"
CASE_B = "P7-02 跨院调拨 + 拒收退回（Worker 写入）"
CASE_C = "P7-03 越权与代确认拒绝（Worker 写入）"

CASE_DESC_A = (
    "含真实写操作：schclerk 补录夹具设备(lab1，无保管人) → lab_manager01 建单调拨到 lab2/keeper lab_manager02 并提交"
    "（节点 FROM_LAB=SKIPPED / TO_LAB / COLLEGE）→ lab_manager02 批 TO_LAB → appr101 批 COLLEGE（审批通过前后"
    "asset_device.lab_id/keeper/location 一律不变、无保管历史、无占用）→ lab_manager01 在【调拨列表→详情】点确认交出"
    "并填核对清单（HANDOVER_PENDING，建 TRANSFER 实物占用，设备不可用）→ lab_manager02 在页面点确认接收并填清单"
    "（COMPLETED）→ 终局断言 lab_id=2 / department_id=101 / keeper=lab_manager02 / location 目标值 / custody RECEIVED、"
    "asset_device_custody 恰 +1 且 source_type=TRANSFER、source_id=transfer_id、TRANSFER 占用 release_seq>0、"
    "来源链 source_type/source_unit_id/registration_id 不变、审批三节点齐全。带 AI_AUTO_TEST_AREDESIGN_P7W<6 位> 标识。"
)
CASE_DESC_B = (
    "含真实写操作：夹具设备 lab1 → 建单跨院调拨到 lab6/keeper lab_manager06 → 节点 "
    "[FROM_LAB(SKIPPED), FROM_COLLEGE, TO_LAB, TO_COLLEGE, SCHOOL] → appr101 → lab_manager06 → appr102 → schappr"
    "逐节点批准（每一步断言当前节点与归属不变）→ lab_manager01 交出 → lab_manager06 在页面拒收并写原因"
    "（RETURN_PENDING：占用仍 ACTIVE、available=false、设备仍在 lab1）→ 在途期间 student01 预约/借用被拒(409)"
    "→ lab_manager01 确认收回（RETURNED：占用释放、设备恢复可用、归属未变、拒收原因仍可查）。"
    "带 AI_AUTO_TEST_AREDESIGN_P7W<6 位> 标识。"
)
CASE_DESC_C = (
    "含真实写操作：夹具设备 lab1 → 建单 lab1→lab2 → 提交后 admin/teacher01/student01 分别尝试 decide（403 "
    "ASSET_FORBIDDEN，状态与节点不变）→ 合法批到 APPROVED → 三方与调入负责人分别尝试 handover/receive"
    "（403 ASSET_TRANSFER_ACTOR；无权限角色 403 ASSET_FORBIDDEN，两类码可区分）→ 旧 /approve /complete 409 "
    "ASSET_WORKFLOW_UPGRADE_REQUIRED → 设备编辑直改 labId/keeperUserId 后库值不变 → 终局：归属零变化、"
    "无保管历史、无第二条在途、审批任务恰好 3 条且无多余决定。带 AI_AUTO_TEST_AREDESIGN_P7W<6 位> 标识。"
)

# ---------------------------------------------------------------- 页面与元素
# 元素全部按前端 P7 实现里**真实存在**的 data-testid 登记（2026-12-07 23:08 的
# `RuoYi-Vue3/src/views/asset/transfer/{index,detail}.vue`），不按可见文本点按钮。
# 只有三处保底：列表根节点、行状态标签用前缀匹配（id 在 testid 里），时间线在"无事件"时会渲染
# `transfer-timeline-empty`，所以给它一级 fallback。
PAGES = [
    ("asset.transfer", "设备调拨", "/asset/transfer",
     "P7：调拨列表（行状态/详情入口/动作按钮）、详情（审批节点/时间线/交接清单/三个实物动作弹窗）"),
]


def _element(key, name, control, locator, actions, fallbacks=(), constraints=None, page="asset.transfer"):
    return {
        "page": page, "key": key, "name": name, "control": control,
        "locator_type": "css", "locator_value": locator,
        "fallbacks": list(fallbacks), "actions": list(actions),
        "constraints": dict(constraints or {}),
    }


ELEMENTS = [
    # ---- 列表页（asset/transfer/index.vue）----
    _element("p7.transfer.list", "调拨列表根节点", "text",
             '[data-testid="transfer-list"]', ["WAIT", "ASSERT"],
             fallbacks=['[data-testid="transfer-page"]']),
    _element("p7.transfer.row_status", "列表行状态标签（行作用域内）", "text",
             '[data-testid^="transfer-status-"]', ["WAIT", "ASSERT"],
             fallbacks=[".el-tag"]),
    _element("p7.transfer.row_detail", "行内详情入口（行作用域内）", "button",
             '[data-testid="transfer-open"]', ["CLICK", "WAIT", "ASSERT"],
             fallbacks=['[data-testid="transfer-detail"]']),
    # ---- 详情页（asset/transfer/detail.vue）----
    # 根节点和行内详情按钮**同名**（都是 transfer-detail）：列表行还留在 DOM 里时裸选择器会匹配 3 个
    # （task 88 case 3 实测 LOCATOR_NOT_UNIQUE）。根节点是 div、行内按钮是 button，用标签收窄即唯一。
    _element("p7.transfer.detail_root", "调拨详情页根节点", "text",
             'div[data-testid="transfer-detail"]', ["WAIT", "ASSERT"]),
    # ---- 安全提示遮罩（ai_are_* 账号 pwd_update_date 为空，每次硬导航都会弹，不点掉点不动按钮）----
    _element("p7.ui.security_overlay", "安全提示遮罩", "text",
             ".el-message-box", ["WAIT", "ASSERT"]),
    _element("p7.ui.security_close", "安全提示关闭按钮", "button",
             ".el-message-box__headerbtn", ["CLICK", "WAIT"],
             fallbacks=[".el-message-box__btns button.el-button--default:not(.el-button--primary)",
                        ".el-message-box__btns button:not(.el-button--primary)"]),
    _element("p7.transfer.timeline", "全过程时间线（无事件时是空态）", "text",
             '[data-testid="transfer-timeline"]', ["WAIT", "ASSERT"],
             fallbacks=['[data-testid="transfer-timeline-empty"]']),
    _element("p7.transfer.node", "审批节点（用于计数）", "text",
             '[data-testid^="transfer-node-"]', ["WAIT", "ASSERT"]),
    _element("p7.transfer.actions_text", "允许的动作（来自后端 allowedActions）", "text",
             '[data-testid="transfer-actions-text"]', ["WAIT", "ASSERT"]),
    _element("p7.transfer.checklist", "交接清单（只读回显）", "text",
             '[data-testid="transfer-checklist"]', ["WAIT", "ASSERT"]),
    _element("p7.transfer.reject_reason_text", "拒收原因（只读回显）", "text",
             '[data-testid="transfer-reject-reason"]', ["WAIT", "ASSERT"]),
    # ---- 动作按钮 ----
    _element("p7.transfer.action_decide", "审批决定按钮", "button",
             '[data-testid="transfer-action-decide"]', ["CLICK", "WAIT", "ASSERT"]),
    _element("p7.transfer.action_handover", "确认交出按钮", "button",
             '[data-testid="transfer-action-handover"]', ["CLICK", "WAIT", "ASSERT"]),
    _element("p7.transfer.action_receive", "确认接收按钮", "button",
             '[data-testid="transfer-action-receive"]', ["CLICK", "WAIT", "ASSERT"]),
    _element("p7.transfer.action_reject", "拒收退回按钮", "button",
             '[data-testid="transfer-action-reject-receive"]', ["CLICK", "WAIT", "ASSERT"]),
    _element("p7.transfer.action_return", "确认收回按钮", "button",
             '[data-testid="transfer-action-confirm-return"]', ["CLICK", "WAIT", "ASSERT"]),
    # ---- 弹窗输入与提交（每个弹窗各自一套 testid，不共用）----
    _element("p7.transfer.decide_comment", "审批意见", "textarea",
             '[data-testid="transfer-decide-comment"]', ["INPUT", "WAIT", "ASSERT"],
             constraints={"max_length": 500}),
    _element("p7.transfer.decide_submit", "提交审批决定", "button",
             '[data-testid="transfer-decide-submit"]', ["CLICK", "WAIT"]),
    _element("p7.transfer.handover_note", "交出备注", "textarea",
             '[data-testid="transfer-handover-note"]', ["INPUT", "WAIT"],
             constraints={"max_length": 500}),
    _element("p7.transfer.handover_submit", "确认交出", "button",
             '[data-testid="transfer-handover-submit"]', ["CLICK", "WAIT"]),
    _element("p7.transfer.receive_note", "接收备注", "textarea",
             '[data-testid="transfer-receive-note"]', ["INPUT", "WAIT"],
             constraints={"max_length": 500}),
    _element("p7.transfer.receive_submit", "确认接收", "button",
             '[data-testid="transfer-receive-submit"]', ["CLICK", "WAIT"]),
    _element("p7.transfer.reject_reason", "拒收原因（输入）", "textarea",
             '[data-testid="transfer-reject-reason-input"]', ["INPUT", "WAIT", "ASSERT"],
             constraints={"max_length": 500}),
    _element("p7.transfer.reject_submit", "确认拒收", "button",
             '[data-testid="transfer-reject-submit"]', ["CLICK", "WAIT"]),
    _element("p7.transfer.return_note", "收回说明", "textarea",
             '[data-testid="transfer-return-note"]', ["INPUT", "WAIT"],
             constraints={"max_length": 500}),
    _element("p7.transfer.return_submit", "确认收回", "button",
             '[data-testid="transfer-return-submit"]', ["CLICK", "WAIT"]),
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


def call(method: str, path: str, **kwargs):
    resp = session().request(method, PLATFORM + path, timeout=180, **kwargs)
    body = resp.json() if resp.content else {}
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
    raw = json.loads((LOCAL / "a-redesign-runtime.json").read_text(encoding="utf-8"))
    db = raw["db"]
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


def resolve_env() -> dict:
    """把 LAB1/LAB2/LAB6/COLLEGE*/DEPT* 解析成**当前库里的真实值**。

    只读主数据（asset_lab / asset_college / sys_dept），不改任何一行。三条硬前置：
    lab1 与 lab2 必须同学院（用例 A 是「同院跨室」）、lab6 必须换学院（用例 B 是「跨院」）。
    解析失败直接报错——宁可生成时报错，也不要把错的环境事实冻进用例。
    """
    global LAB1, LAB2, LAB6, COLLEGE1, COLLEGE2, DEPT_OF_LAB1, DEPT_AFTER_LAB2
    users = runtime_config().get("users") or {}
    names = {alias: users[alias]["username"] for alias in
             ("lab_manager01", "lab_manager02", "lab_manager06") if alias in users}
    if len(names) < 3:
        raise RuntimeError("运行时配置缺少 lab_manager01/02/06，无法解析实验室")
    conn = sut_db()
    try:
        with conn.cursor() as cur:
            labs: dict[str, dict] = {}
            for alias, username in names.items():
                cur.execute("select l.lab_id, l.college_id from asset_lab l "
                            "join sys_user u on u.user_id = l.manager_user_id "
                            "where u.user_name = %s and l.status = '0' and l.del_flag = '0' "
                            "order by l.lab_id limit 1", (username,))
                row = cur.fetchone()
                if not row:
                    raise RuntimeError(f"{alias}({username}) 名下没有启用实验室")
                labs[alias] = {"lab": int(row["lab_id"]), "college": int(row["college_id"])}
            LAB1, LAB2, LAB6 = (labs["lab_manager01"]["lab"], labs["lab_manager02"]["lab"],
                                labs["lab_manager06"]["lab"])
            COLLEGE1, COLLEGE2 = (labs["lab_manager01"]["college"],
                                  labs["lab_manager06"]["college"])
            if labs["lab_manager02"]["college"] != COLLEGE1:
                raise RuntimeError(f"lab{LAB2} 不在学院 {COLLEGE1}（{labs}）：用例 A 的「同院跨室」前提不成立")
            if COLLEGE2 == COLLEGE1:
                raise RuntimeError(f"lab{LAB6} 与 lab{LAB1} 同学院：用例 B 的「跨院」前提不成立")
            cur.execute("select dept_id from asset_college where college_id = %s and del_flag = '0'",
                        (COLLEGE1,))
            college_dept = cur.fetchone()
            if not college_dept:
                raise RuntimeError(f"学院 {COLLEGE1} 没有配 asset_college.dept_id")
            college_dept = int(college_dept["dept_id"])
            # lab1 的既有使用部门：学院 dept 下的一个子部门（与服务端 selectCollegeDeptIdByLab
            # 返回的学院 dept 不同，这样「接收后按学院真值落部门」才有可观测变化）
            cur.execute("select dept_id from sys_dept where status = '0' and del_flag = '0' "
                        "and dept_id <> %s and ancestors like concat(char(37), ',', %s) "
                        "order by dept_id limit 1", (college_dept, college_dept))
            sub = cur.fetchone()
            if not sub:
                raise RuntimeError(f"学院 dept {college_dept} 下没有可用的子部门")
            DEPT_OF_LAB1 = int(sub["dept_id"])
            cur.execute("select dept_id from asset_college where college_id = %s and del_flag = '0'",
                        (labs["lab_manager02"]["college"],))
            DEPT_AFTER_LAB2 = int(cur.fetchone()["dept_id"])
    finally:
        conn.close()
    if DEPT_OF_LAB1 == DEPT_AFTER_LAB2:
        raise RuntimeError("lab1 的既有部门与学院 dept 相同：调拨前后部门不会有可观测变化")
    return {"lab1": LAB1, "lab2": LAB2, "lab6": LAB6, "college1": COLLEGE1,
            "college2": COLLEGE2, "deptOfLab1": DEPT_OF_LAB1, "deptAfterLab2": DEPT_AFTER_LAB2}


# ---------------------------------------------------------------- 账号解析
def resolve_credentials(aliases: list[str]) -> dict[str, dict[str, str]]:
    """别名 → {username, password, source}（进程内用，绝不打印口令）。

    正常情况全部命中 `.local/a-redesign-runtime.json`。P7 用到两个**P1 就有的种子账号**
    （`lab_manager02` / `lab_manager06`：lab2 / lab6 的负责人），它们不在运行时配置里，
    但库里有账号、口令与同族 `lab_manager01` 相同。这里按「同族已验证口令」兜底：
    只接受**真登录返回 200** 的那一个候选，并把来源写进证据，避免"猜口令"变成静默错误。
    """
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
        anchors = [a for a in runtime_users
                   if a.startswith("lab_manager") and runtime_users[a].get("password")]
        for alias in missing:
            if not alias.startswith("lab_manager"):
                raise RuntimeError(f"缺少账号别名 {alias} 的凭据（.local/a-redesign-runtime.json）")
            verified = None
            for anchor in anchors:
                candidate = runtime_users[anchor]["password"]
                if _login_ok(alias, candidate):
                    verified = (candidate, anchor)
                    break
            if verified is None:
                raise RuntimeError(
                    f"账号 {alias} 不在 .local/a-redesign-runtime.json，且同族口令验证均失败；"
                    "请把该别名补进运行时配置（形如 {\"username\": \"...\", \"password\": \"...\"}）")
            resolved[alias] = {"username": alias, "password": verified[0],
                               "source": f"same-as-{verified[1]}(login-verified)"}
    return resolved


def _login_ok(username: str, password: str) -> bool:
    try:
        resp = requests.post(f"{sut_base()}/login",
                             json={"username": username, "password": password}, timeout=20)
        return resp.status_code == 200 and resp.json().get("code") == 200
    except Exception:  # noqa: BLE001 - 探活失败就是没命中，不在这里抛
        return False


def runtime_users() -> dict[str, str]:
    """别名 → 真实登录名（供 SQL 查 user_id；口令不进 SQL、不进证据）。"""
    aliases = sorted({alias for spec in CASE_SPECS for alias in spec["aliases"]})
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
            "purpose": "P7 Worker 验收：真实页面交出/接收/拒收",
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
    """给 A 侧账号建平台凭据（<alias>.username/.password）+ 逻辑角色绑定。

    口令只在进程内从 .local 读出来写进平台凭据，绝不出现在 stdout / 证据里。
    """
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
                "requires": [], "mutates": True, "enabled": True}
        if existing:
            if (not existing.get("mutates")
                    or existing.get("description") != spec["desc"]
                    or not existing.get("enabled")):
                # 资产编辑走 PATCH（api.py 的通用路由是 GET/PATCH/DELETE，PUT 会 405）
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

    def scope_main(self, section: str, session_name: str) -> int:
        self.scope_dirty = False
        return self.add(self.step(session_name, section, "SCOPE", {"mode": "main"}))

    def scope_css(self, section: str, session_name: str, selector: str,
                  timeout: int = 15000) -> int:
        self.scope_dirty = True
        return self.add(self.step(session_name, section, "SCOPE",
                                  {"mode": "css", "value": selector}, timeout))

    def assert_text(self, section: str, session_name: str, element: str, expected: str,
                    timeout: int = 15000) -> int:
        return self.add(self.step(session_name, section, "ASSERT",
                                  {"kind": "text_contains", "expected": expected},
                                  timeout, element))

    def assert_count(self, section: str, session_name: str, element: str, expected: int,
                     timeout: int = 15000) -> int:
        return self.add(self.step(session_name, section, "ASSERT",
                                  {"kind": "count_equals", "expected": expected},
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
        """负向/字段断言：body_path 取到的值必须逐字相等（RuoYi 的 403 藏在 body.code）。"""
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


def sql_like(mark: str) -> str:
    """LIKE 通配符用 char(37)：SQL 文本里的字面 % 会被 pymysql 的 % 格式化吃掉。"""
    return f"concat('{mark}', char(37))"


def sql_contains(mark: str) -> str:
    return f"concat(char(37), '{mark}', char(37))"


# ---------------------------------------------------------------- 页面动作组合
# 三个动作在详情页各有一套弹窗 testid（transfer-handover-note / transfer-receive-note /
# transfer-reject-reason-input），提交按钮也各一个；清单是 checkbox-group，默认全勾，
# 所以只填备注、只断言"提交后清单里没有未勾选项"。
#
# 「安全提示」遮罩：`ai_are_*` 这批夹具账号原先 `pwd_update_date IS NULL`，每次**硬导航**都会弹一个
# `.el-message-box`，压住表格 → 行内按钮收不到指针事件 → CLICK 直接 ACTION_TIMEOUT
# （task 88 case 1/2 就是这么挂的）。2026-12-07 23:50 夹具已在根上修掉（`prepare_accounts.py` 写
# `pwd_update_date=NOW()`，快照重建），所以这个集合现在是**空的**；哪天真又出现，把会话名加回来即可
# ——helper 与两个元素都还在，不删步骤、不放宽断言。
SECURITY_HINT_SESSIONS: set[str] = set()


def ui_dismiss_security_hint(b: Builder, sec: str, sess: str) -> None:
    b.wait(sec, sess, "p7.ui.security_overlay")
    b.scope_css(sec, sess, ".el-message-box", timeout=15000)
    b.click(sec, sess, "p7.ui.security_close")
    b.scope_main(sec, sess)
    b.wait(sec, sess, "p7.ui.security_overlay", kind="hidden")


def ui_open_list(b: Builder, sec: str, sess: str) -> None:
    b.scope_main(sec, sess)
    b.open(sec, sess, "/asset/transfer")
    b.wait(sec, sess, "p7.transfer.list")
    if sess in SECURITY_HINT_SESSIONS:
        ui_dismiss_security_hint(b, sec, sess)


def ui_open_detail(b: Builder, sec: str, sess: str) -> None:
    """列表 →（按 transferId 锁行）→ 行状态 → 详情入口 → 详情页根节点 → 时间线/空态。"""
    ui_open_list(b, sec, sess)
    b.scope_css(sec, sess, '[data-testid="transfer-row-${TR_ID}"]', timeout=25000)
    b.wait(sec, sess, "p7.transfer.row_status")
    b.assert_count(sec, sess, "p7.transfer.row_status", 1)
    b.click(sec, sess, "p7.transfer.row_detail")
    b.scope_main(sec, sess)
    b.wait(sec, sess, "p7.transfer.detail_root", timeout=25000)
    b.wait(sec, sess, "p7.transfer.timeline")


def ui_decide(b: Builder, sec: str, sess: str, comment: str) -> None:
    """详情页「审批决定」：弹窗默认 APPROVE，填意见后提交；弹窗关闭即成功。"""
    b.click(sec, sess, "p7.transfer.action_decide")
    b.scope_css(sec, sess, ".el-dialog", timeout=20000)
    b.wait(sec, sess, "p7.transfer.decide_comment")
    b.input(sec, sess, "p7.transfer.decide_comment", comment)
    b.click(sec, sess, "p7.transfer.decide_submit")
    b.scope_main(sec, sess)
    b.wait(sec, sess, "p7.transfer.decide_comment", kind="hidden")


def ui_dialog_action(b: Builder, sec: str, sess: str, action: str, note: str,
                     note_value: str, submit: str) -> None:
    """交出/接收/拒收/收回共用：点动作 → 弹窗 → 填备注/原因 → 提交 → 弹窗关闭。"""
    b.click(sec, sess, action)
    b.scope_css(sec, sess, ".el-dialog", timeout=20000)
    b.wait(sec, sess, note)
    b.input(sec, sess, note, note_value)
    b.click(sec, sess, submit)
    b.scope_main(sec, sess)
    b.wait(sec, sess, note, kind="hidden")



def build_case_a(mark: str, elements: dict[str, int], users: dict[str, str]) -> Builder:
    b = Builder(mark, elements)
    like = sql_like(mark)
    contains = sql_contains(mark)
    code = f"{mark}-C1-DEV"

    def key(name: str) -> str:
        return f'{mark}-c1-{name}-${{CASE_RUN_ID}}'

    # ================================================================ 板块 0
    sec = "0 基线"
    b.login(sec, DB_SESSION)
    b.pick(sec, "select count(*) as total from asset_device", ["DEV_BASE=total"])
    b.db(sec, "select case when count(*) = :BASE then 1 else 0 end as c from asset_device",
         ["c=1"], ["BASE=DEV_BASE"], name="baseline_device_sentinel")
    b.db(sec, "select count(*) as c from asset_device where asset_code like " + like,
         ["c=0"], name="baseline_no_mark_device")
    b.db(sec, "select count(*) as c from asset_device_transfer where reason like " + like,
         ["c=0"], name="baseline_no_mark_transfer")
    b.pick(sec, sql_user_id("lab_manager01", users), ["LM1_UID=user_id"])
    b.pick(sec, sql_user_id("lab_manager02", users), ["LM2_UID=user_id"])
    b.pick(sec, sql_user_id("appr101", users), ["APPR_UID=user_id"])
    b.pick(sec, sql_user_id("schclerk", users), ["SCHCLERK_UID=user_id"])
    b.pick(sec, sql_user_id("admin", users), ["ADMIN_UID=user_id"])
    b.db(sec, "select case when college_id = 1 and manager_user_id = :LM and status = '0' "
              "then 1 else 0 end as c from asset_lab where lab_id = 1",
         ["c=1"], ["LM=LM1_UID"], name="lab1_manager_college1")
    b.db(sec, "select case when college_id = 1 and manager_user_id = :LM and status = '0' "
              "then 1 else 0 end as c from asset_lab where lab_id = 2",
         ["c=1"], ["LM=LM2_UID"], name="lab2_manager_college1")
    b.db(sec, "select case when count(*) = 1 then 1 else 0 end as c from sys_dept "
              "where dept_id = " + str(DEPT_AFTER_LAB2) + " and status = '0' and del_flag = '0'",
         ["c=1"], name="college1_dept_enabled")
    b.db(sec, "select case when count(*) = 1 then 1 else 0 end as c from asset_approval_policy "
              "where policy_key = 'TRANSFER_DEFAULT_V1' and business_type = 'TRANSFER' and status = '0'",
         ["c=1"], name="transfer_policy_059")

    # ================================================================ 板块 1
    sec = "1 夹具设备（lab1，无保管人）"
    b.login(sec, "schclerk")
    b.req("schclerk", sec, "POST", "/dev-api/asset/device/legacy-intake",
          '{"assetCode": "' + code + '",'
          ' "deviceName": "' + mark + ' P7 同院调拨夹具 频谱分析仪",'
          ' "categoryId": ' + str(CATEGORY_ID) + ','
          ' "labId": ' + str(LAB1) + ','
          ' "departmentId": ' + str(DEPT_OF_LAB1) + ','
          ' "location": "' + DEVICE_LOCATION + '",'
          ' "purchasePrice": 3000.00,'
          ' "statusReason": "IN_STOCK",'
          ' "sourceNote": "' + mark + ' P7-W A 夹具历史卡片",'
          ' "remark": "' + mark + ' P7-W A 夹具，可整批清理"}',
          "LEGACY_CREATE")
    b.ok("schclerk", sec, "/asset/device/legacy-intake", "POST")
    b.pick(sec, "select device_id, version, source_type, source_unit_id, registration_id "
                "from asset_device where asset_code = '" + code + "'",
           ["DEVICE_ID=device_id", "DEV_VER=version", "SRC_TYPE=source_type",
            "SRC_UNIT=source_unit_id", "REG_ID=registration_id"], name="pick_device")
    b.db(sec, "select case when source_type = 'LEGACY' and lifecycle_status = 'REGISTERED' "
              "and service_status = 'READY' and custody_status = 'RECEIVED' "
              "and device_status = 'IN_STOCK' then 1 else 0 end as c "
              "from asset_device where device_id = :DEV",
         ["c=1"], ["DEV=DEVICE_ID"], name="device_legacy_ready")
    b.db(sec, "select case when lab_id = " + str(LAB1) + " and department_id = "
              + str(DEPT_OF_LAB1) + " and keeper_user_id is null and location = '"
              + DEVICE_LOCATION + "' then 1 else 0 end as c "
              "from asset_device where device_id = :DEV",
         ["c=1"], ["DEV=DEVICE_ID"], name="device_lab1_no_keeper")
    b.pick(sec, "select count(*) as c from asset_device_custody where device_id = :DEV",
           ["CUSTODY_BASE=c"], ["DEV=DEVICE_ID"], name="custody_before")
    b.pick(sec, "select count(*) as c from asset_device_occupancy where device_id = :DEV",
           ["OCC_BASE=c"], ["DEV=DEVICE_ID"], name="occupancy_before")
    b.login(sec, "lab_manager01")
    b.req("lab_manager01", sec, "GET", "/dev-api/asset/availability/${DEVICE_ID}", None, "AVAIL0")
    b.expect_path("lab_manager01", sec, "/asset/availability/${DEVICE_ID}",
                  "data.available", "True", "GET", status=200)

    # ================================================================ 板块 2
    sec = "2 建单提交（lab_manager01）"
    b.req("lab_manager01", sec, "POST", "/dev-api/asset/transfers",
          '{"deviceId": ${DEVICE_ID},'
          ' "toLabId": ' + str(LAB2) + ','
          ' "toKeeperUserId": ${LM2_UID},'
          ' "toLocation": "' + TARGET_LOCATION_A + '",'
          ' "reason": "' + mark + ' P7-W A 同院跨室调拨：A 组课题转移到模拟电子实验室",'
          ' "idempotencyKey": "' + key("create") + '"}',
          "TR_CREATE")
    b.ok("lab_manager01", sec, "/asset/transfers", "POST")
    b.pick(sec, "select transfer_id, version, transfer_code, device_version_snapshot "
                "from asset_device_transfer where device_id = :DEV and reason like " + like +
                " order by transfer_id desc limit 1",
           ["TR_ID=transfer_id", "TR_VER=version", "TR_CODE=transfer_code",
            "DEV_VER_SNAPSHOT=device_version_snapshot"], ["DEV=DEVICE_ID"], name="pick_transfer")
    b.db(sec, "select case when transfer_status = 'DRAFT' and from_lab_id = " + str(LAB1)
              + " and to_lab_id = " + str(LAB2) + " and applicant_user_id = :LM1 "
              "and from_keeper_user_id is null and to_keeper_user_id = :LM2 "
              "and from_college_id = " + str(COLLEGE1) + " and to_college_id = " + str(COLLEGE1)
              + " then 1 else 0 end as c from asset_device_transfer where transfer_id = :TR",
         ["c=1"], ["TR=TR_ID", "LM1=LM1_UID", "LM2=LM2_UID"], name="transfer_draft_snapshot")
    b.req("lab_manager01", sec, "POST", "/dev-api/asset/transfers/${TR_ID}/submit",
          '{"version": ${TR_VER}, "idempotencyKey": "' + key("submit") + '"}',
          "TR_SUBMIT")
    b.ok("lab_manager01", sec, "/asset/transfers/${TR_ID}/submit", "POST")
    b.db(sec, "select case when transfer_status = 'IN_REVIEW' and active_marker = 1 "
              "and device_version_snapshot is not null then 1 else 0 end as c "
              "from asset_device_transfer where transfer_id = :TR",
         ["c=1"], ["TR=TR_ID"], name="transfer_in_review")
    b.db(sec, "select case when count(*) = 1 then 1 else 0 end as c "
              "from asset_approval_instance where business_type = 'TRANSFER' and business_id = :TR",
         ["c=1"], ["TR=TR_ID"], name="approval_instance_created")
    b.db(sec, "select count(*) as c from asset_approval_task t "
              "join asset_approval_instance i on i.instance_id = t.instance_id "
              "where i.business_type = 'TRANSFER' and i.business_id = :TR",
         ["c=3"], ["TR=TR_ID"], name="same_college_three_nodes")
    b.db(sec, "select case when count(*) = 1 then 1 else 0 end as c from asset_approval_task t "
              "join asset_approval_instance i on i.instance_id = t.instance_id "
              "where i.business_type = 'TRANSFER' and i.business_id = :TR "
              "and t.node_code = 'FROM_LAB' and t.status = 'SKIPPED'",
         ["c=1"], ["TR=TR_ID"], name="from_lab_skipped_self")
    b.db(sec, "select case when count(*) = 2 then 1 else 0 end as c from asset_approval_task t "
              "join asset_approval_instance i on i.instance_id = t.instance_id "
              "where i.business_type = 'TRANSFER' and i.business_id = :TR and t.status = 'PENDING'",
         ["c=1"], ["TR=TR_ID"], name="two_nodes_pending")
    b.db(sec, "select case when lab_id = " + str(LAB1) + " and keeper_user_id is null "
              "and location = '" + DEVICE_LOCATION + "' then 1 else 0 end as c "
              "from asset_device where device_id = :DEV",
         ["c=1"], ["DEV=DEVICE_ID"], name="submit_keeps_ownership")

    # ================================================================ 板块 3
    sec = "3 页面审批 TO_LAB（lab_manager02，不改归属）"
    b.login(sec, "lab_manager02")
    ui_open_detail(b, sec, "lab_manager02")
    b.assert_count(sec, "lab_manager02", "p7.transfer.node", 3)
    b.assert_text(sec, "lab_manager02", "p7.transfer.actions_text", "审批决定")
    ui_decide(b, sec, "lab_manager02",
              mark + " 调入实验室负责人：接收条件与存放位置已落实")
    b.db(sec, "select case when transfer_status = 'IN_REVIEW' and lab_id = " + str(LAB1)
              + " and keeper_user_id is null then 1 else 0 end as c "
              "from asset_device_transfer t join asset_device d on d.device_id = t.device_id "
              "where t.transfer_id = :TR",
         ["c=1"], ["TR=TR_ID"], name="to_lab_approve_keeps_ownership")
    b.db(sec, "select case when count(*) = 1 then 1 else 0 end as c from asset_approval_task t "
              "join asset_approval_instance i on i.instance_id = t.instance_id "
              "where i.business_type = 'TRANSFER' and i.business_id = :TR "
              "and t.node_code = 'TO_LAB' and t.status = 'APPROVED' and t.decided_by = :LM2",
         ["c=1"], ["TR=TR_ID", "LM2=LM2_UID"], name="to_lab_node_approved")

    # ================================================================ 板块 4
    sec = "4 页面审批 COLLEGE（appr101，审批不改归属）"
    b.login(sec, "appr101")
    ui_open_detail(b, sec, "appr101")
    b.assert_text(sec, "appr101", "p7.transfer.actions_text", "审批决定")
    ui_decide(b, sec, "appr101", mark + " 学院审批：同院跨室调拨手续齐全，同意")
    b.db(sec, "select case when transfer_status = 'APPROVED' then 1 else 0 end as c "
              "from asset_device_transfer where transfer_id = :TR",
         ["c=1"], ["TR=TR_ID"], name="transfer_approved")
    b.db(sec, "select case when count(*) = 1 then 1 else 0 end as c from asset_approval_task t "
              "join asset_approval_instance i on i.instance_id = t.instance_id "
              "where i.business_type = 'TRANSFER' and i.business_id = :TR "
              "and t.node_code = 'COLLEGE' and t.status = 'APPROVED' and t.decided_by = :APPR",
         ["c=1"], ["TR=TR_ID", "APPR=APPR_UID"], name="college_node_approved")
    b.db(sec, "select case when lab_id = " + str(LAB1) + " and department_id = "
              + str(DEPT_OF_LAB1) + " and keeper_user_id is null and location = '"
              + DEVICE_LOCATION + "' then 1 else 0 end as c "
              "from asset_device where device_id = :DEV",
         ["c=1"], ["DEV=DEVICE_ID"], name="approval_does_not_move_asset")
    b.db(sec, "select case when count(*) = :BASE then 1 else 0 end as c "
              "from asset_device_custody where device_id = :DEV",
         ["c=1"], ["DEV=DEVICE_ID", "BASE=CUSTODY_BASE"], name="approval_writes_no_custody")
    b.db(sec, "select case when count(*) = :BASE then 1 else 0 end as c "
              "from asset_device_occupancy where device_id = :DEV",
         ["c=1"], ["DEV=DEVICE_ID", "BASE=OCC_BASE"], name="approval_writes_no_occupancy")

    # ================================================================ 板块 5
    sec = "5 页面确认交出（lab_manager01）"
    b.login(sec, "lab_manager01")
    ui_open_detail(b, sec, "lab_manager01")
    b.assert_text(sec, "lab_manager01", "p7.transfer.actions_text", "确认交出")
    ui_dialog_action(b, sec, "lab_manager01", "p7.transfer.action_handover",
                     "p7.transfer.handover_note",
                     mark + " 当面交付给调入方运输人员，外观无磕碰", "p7.transfer.handover_submit")
    b.db(sec, "select case when transfer_status = 'HANDOVER_PENDING' and handover_by = :LM1 "
              "and handover_at is not null and handover_note like " + contains
              + " and handover_checklist is not null then 1 else 0 end as c "
              "from asset_device_transfer where transfer_id = :TR",
         ["c=1"], ["TR=TR_ID", "LM1=LM1_UID"], name="handover_pending")
    b.db(sec, "select case when count(*) = 1 then 1 else 0 end as c "
              "from asset_device_transfer where transfer_id = :TR "
              "and handover_checklist is not null and handover_checklist like concat(char(37), '设备外观与资产编号一致', char(37)) "
              "and handover_checklist not like concat(char(37), '未勾选', char(37))",
         ["c=1"], ["TR=TR_ID"], name="handover_checklist_saved")
    b.db(sec, "select case when count(*) = 1 and sum(physical = 1) = 1 then 1 else 0 end as c "
              "from asset_device_occupancy where device_id = :DEV and source_type = 'TRANSFER' "
              "and source_id = :TR and occupancy_status = 'ACTIVE' and release_seq = 0",
         ["c=1"], ["DEV=DEVICE_ID", "TR=TR_ID"], name="transfer_occupancy_active")
    b.req("lab_manager01", sec, "GET", "/dev-api/asset/availability/${DEVICE_ID}", None, "AVAIL1")
    b.expect_path("lab_manager01", sec, "/asset/availability/${DEVICE_ID}",
                  "data.available", "False", "GET", status=200)
    b.db(sec, "select case when lab_id = " + str(LAB1) + " and keeper_user_id is null then 1 else 0 end as c "
              "from asset_device where device_id = :DEV",
         ["c=1"], ["DEV=DEVICE_ID"], name="handover_keeps_ownership")
    b.db(sec, "select case when count(*) = :BASE then 1 else 0 end as c "
              "from asset_device_custody where device_id = :DEV",
         ["c=1"], ["DEV=DEVICE_ID", "BASE=CUSTODY_BASE"], name="handover_writes_no_custody")

    # ================================================================ 板块 6
    sec = "6 页面确认接收（lab_manager02）"
    b.login(sec, "lab_manager02")
    ui_open_detail(b, sec, "lab_manager02")
    b.assert_text(sec, "lab_manager02", "p7.transfer.actions_text", "确认接收")
    ui_dialog_action(b, sec, "lab_manager02", "p7.transfer.action_receive",
                     "p7.transfer.receive_note",
                     mark + " 本人已收到实物，序列号与台账一致，开机自检通过",
                     "p7.transfer.receive_submit")
    b.db(sec, "select case when transfer_status = 'COMPLETED' and receive_by = :LM2 "
              "and receive_at is not null and active_marker is null and receive_note like "
              + contains + " then 1 else 0 end as c "
              "from asset_device_transfer where transfer_id = :TR",
         ["c=1"], ["TR=TR_ID", "LM2=LM2_UID"], name="transfer_completed")
    # 接收清单独立成列（2026-12-07 23:45 be-p7 修）：交出清单只含交出项、接收清单只含接收项
    b.db(sec, "select case when receive_checklist is not null "
              "and receive_checklist like concat(char(37), '实物与调拨单一致', char(37)) "
              "and receive_checklist not like concat(char(37), '未勾选', char(37)) "
              "and receive_checklist not like concat(char(37), '设备外观与资产编号一致', char(37)) "
              "then 1 else 0 end as c from asset_device_transfer where transfer_id = :TR",
         ["c=1"], ["TR=TR_ID"], name="receive_checklist_saved_separately")
    b.db(sec, "select case when handover_checklist like concat(char(37), '设备外观与资产编号一致', char(37)) "
              "and handover_checklist not like concat(char(37), '实物与调拨单一致', char(37)) "
              "then 1 else 0 end as c from asset_device_transfer where transfer_id = :TR",
         ["c=1"], ["TR=TR_ID"], name="handover_checklist_not_overwritten")
    b.db(sec, "select case when lab_id = " + str(LAB2) + " and department_id = "
              + str(DEPT_AFTER_LAB2) + " and keeper_user_id = :LM2 and location = '"
              + TARGET_LOCATION_A + "' and custody_status = 'RECEIVED' then 1 else 0 end as c "
              "from asset_device where device_id = :DEV",
         ["c=1"], ["DEV=DEVICE_ID", "LM2=LM2_UID"], name="device_moved_to_lab2")
    b.db(sec, "select case when count(*) = :BASE + 1 then 1 else 0 end as c "
              "from asset_device_custody where device_id = :DEV",
         ["c=1"], ["DEV=DEVICE_ID", "BASE=CUSTODY_BASE"], name="custody_rows_plus_one")
    b.db(sec, "select case when from_lab_id = " + str(LAB1) + " and to_lab_id = " + str(LAB2)
              + " and to_keeper_user_id = :LM2 and source_type = 'TRANSFER' "
              "and source_id = :TR then 1 else 0 end as c "
              "from asset_device_custody where device_id = :DEV "
              "order by custody_id desc limit 1",
         ["c=1"], ["DEV=DEVICE_ID", "TR=TR_ID", "LM2=LM2_UID"], name="custody_latest_source_transfer")
    b.db(sec, "select case when count(*) = 1 then 1 else 0 end as c "
              "from asset_device_occupancy where device_id = :DEV and source_type = 'TRANSFER' "
              "and source_id = :TR and occupancy_status = 'RELEASED' and release_seq > 0",
         ["c=1"], ["DEV=DEVICE_ID", "TR=TR_ID"], name="transfer_occupancy_released")
    b.db(sec, "select case when source_type = :SRC and source_unit_id <=> :UNIT "
              "and registration_id <=> :REG then 1 else 0 end as c "
              "from asset_device where device_id = :DEV",
         ["c=1"], ["DEV=DEVICE_ID", "SRC=SRC_TYPE", "UNIT=SRC_UNIT", "REG=REG_ID"],
         name="source_chain_preserved")
    b.req("lab_manager02", sec, "GET", "/dev-api/asset/availability/${DEVICE_ID}", None, "AVAIL2")
    b.expect_path("lab_manager02", sec, "/asset/availability/${DEVICE_ID}",
                  "data.available", "True", "GET", status=200)

    # ================================================================ 板块 7
    sec = "7 终局对账（页面复核 + 库值）"
    ui_open_detail(b, sec, "lab_manager02")
    b.assert_count(sec, "lab_manager02", "p7.transfer.node", 3)
    # 终态没有后续动作：allowedActions 为空时页面就渲染这句（不依赖任何业务文案）
    b.assert_text(sec, "lab_manager02", "p7.transfer.actions_text", "无后续动作")
    # 接收清单现在独立成列并且页面会渲染（交出块显示交出项、接收块显示接收项）
    b.assert_text(sec, "lab_manager02", "p7.transfer.checklist", "实物与调拨单一致")
    b.db(sec, "select transfer_status from asset_device_transfer where transfer_id = :TR",
         ["transfer_status=COMPLETED"], ["TR=TR_ID"], name="final_transfer_status")
    b.db(sec, "select case when count(*) = 2 then 1 else 0 end as c from asset_approval_task t "
              "join asset_approval_instance i on i.instance_id = t.instance_id "
              "where i.business_type = 'TRANSFER' and i.business_id = :TR and t.status = 'APPROVED'",
         ["c=1"], ["TR=TR_ID"], name="final_two_nodes_approved")
    b.db(sec, "select count(*) as c from asset_device where asset_code like " + like,
         ["c=1"], name="final_mark_device_count")
    b.pick(sec, "select d.lab_id, d.department_id, d.keeper_user_id, d.location, d.custody_status, "
                "t.transfer_status, t.handover_by, t.receive_by, "
                "(select count(*) from asset_device_custody c where c.device_id = d.device_id) as custody_rows, "
                "(select count(*) from asset_device_occupancy o where o.device_id = d.device_id "
                " and o.source_type = 'TRANSFER' and o.occupancy_status = 'RELEASED') as occ_released "
                "from asset_device d join asset_device_transfer t on t.device_id = d.device_id "
                "where t.transfer_id = :TR",
           ["F_LAB=lab_id", "F_DEPT=department_id", "F_KEEPER=keeper_user_id",
            "F_LOCATION=location", "F_CUSTODY=custody_status", "F_STATUS=transfer_status",
            "F_HANDOVER_BY=handover_by", "F_RECEIVE_BY=receive_by",
            "F_CUSTODY_ROWS=custody_rows", "F_OCC_RELEASED=occ_released"],
           ["TR=TR_ID"], name="final_state")
    return b


def build_case_b(mark: str, elements: dict[str, int], users: dict[str, str]) -> Builder:
    b = Builder(mark, elements)
    like = sql_like(mark)
    contains = sql_contains(mark)
    code = f"{mark}-C2-DEV"

    def key(name: str) -> str:
        return f'{mark}-c2-{name}-${{CASE_RUN_ID}}'

    # ================================================================ 板块 0
    sec = "0 基线"
    b.login(sec, DB_SESSION)
    b.pick(sec, "select count(*) as total from asset_device", ["DEV_BASE=total"])
    b.db(sec, "select case when count(*) = :BASE then 1 else 0 end as c from asset_device",
         ["c=1"], ["BASE=DEV_BASE"], name="baseline_device_sentinel")
    b.db(sec, "select count(*) as c from asset_device where asset_code like " + like,
         ["c=0"], name="baseline_no_mark_device")
    b.db(sec, "select count(*) as c from asset_device_transfer where reason like " + like,
         ["c=0"], name="baseline_no_mark_transfer")
    b.pick(sec, sql_user_id("lab_manager01", users), ["LM1_UID=user_id"])
    b.pick(sec, sql_user_id("lab_manager06", users), ["LM6_UID=user_id"])
    b.pick(sec, sql_user_id("appr101", users), ["APPR1_UID=user_id"])
    b.pick(sec, sql_user_id("appr102", users), ["APPR2_UID=user_id"])
    b.pick(sec, sql_user_id("schappr", users), ["SCHAPPR_UID=user_id"])
    b.pick(sec, sql_user_id("schclerk", users), ["SCHCLERK_UID=user_id"])
    b.pick(sec, sql_user_id("student01", users), ["STUDENT_UID=user_id"])
    b.db(sec, "select case when college_id = 2 and manager_user_id = :LM and status = '0' "
              "then 1 else 0 end as c from asset_lab where lab_id = 6",
         ["c=1"], ["LM=LM6_UID"], name="lab6_manager_college2")
    b.db(sec, "select case when college_id = 1 and manager_user_id = :LM and status = '0' "
              "then 1 else 0 end as c from asset_lab where lab_id = 1",
         ["c=1"], ["LM=LM1_UID"], name="lab1_manager_college1")
    b.db(sec, "select case when count(*) = 1 then 1 else 0 end as c from asset_approval_policy "
              "where policy_key = 'TRANSFER_DEFAULT_V1' and status = '0'",
         ["c=1"], name="transfer_policy_059")

    # ================================================================ 板块 1
    sec = "1 夹具设备（lab1，无保管人）"
    b.login(sec, "schclerk")
    b.req("schclerk", sec, "POST", "/dev-api/asset/device/legacy-intake",
          '{"assetCode": "' + code + '",'
          ' "deviceName": "' + mark + ' P7 跨院调拨夹具 材料试验机",'
          ' "categoryId": ' + str(CATEGORY_ID) + ','
          ' "labId": ' + str(LAB1) + ','
          ' "departmentId": ' + str(DEPT_OF_LAB1) + ','
          ' "location": "' + DEVICE_LOCATION + '",'
          ' "purchasePrice": 5000.00,'
          ' "statusReason": "IN_STOCK",'
          ' "sourceNote": "' + mark + ' P7-W B 夹具历史卡片",'
          ' "remark": "' + mark + ' P7-W B 夹具，可整批清理"}',
          "LEGACY_CREATE")
    b.ok("schclerk", sec, "/asset/device/legacy-intake", "POST")
    b.pick(sec, "select device_id, version, source_type, source_unit_id, registration_id "
                "from asset_device where asset_code = '" + code + "'",
           ["DEVICE_ID=device_id", "DEV_VER=version", "SRC_TYPE=source_type",
            "SRC_UNIT=source_unit_id", "REG_ID=registration_id"], name="pick_device")
    b.db(sec, "select case when lab_id = " + str(LAB1) + " and department_id = "
              + str(DEPT_OF_LAB1) + " and keeper_user_id is null and custody_status = 'RECEIVED' "
              "then 1 else 0 end as c from asset_device where device_id = :DEV",
         ["c=1"], ["DEV=DEVICE_ID"], name="device_lab1_no_keeper")
    b.pick(sec, "select count(*) as c from asset_device_custody where device_id = :DEV",
           ["CUSTODY_BASE=c"], ["DEV=DEVICE_ID"], name="custody_before")
    # 让 student01 在「在途被拒」那一步只被 TRANSFER 占用挡住：LAB 开放范围会先撞「不是本实验室成员」，
    # 那样测的就不是在途语义了（P5/P6 同样先调成 UNIVERSITY）。
    b.login(sec, "lab_manager01")
    b.req("lab_manager01", sec, "POST",
          "/dev-api/asset/availability/${DEVICE_ID}/open-scope",
          '{"openScope": "UNIVERSITY",'
          ' "note": "' + mark + ' P7-W B 夹具开放范围：全校可申请（用于在途占用负向）",'
          ' "idempotencyKey": "' + key("open-scope") + '"}',
          "OPEN_SCOPE")
    b.ok("lab_manager01", sec, "/open-scope", "POST")
    b.db(sec, "select case when open_scope = 'UNIVERSITY' then 1 else 0 end as c "
              "from asset_device where device_id = :DEV",
         ["c=1"], ["DEV=DEVICE_ID"], name="device_scope_university")

    # ================================================================ 板块 2
    sec = "2 建单提交（跨院路由）"
    b.login(sec, "lab_manager01")
    b.req("lab_manager01", sec, "POST", "/dev-api/asset/transfers",
          '{"deviceId": ${DEVICE_ID},'
          ' "toLabId": ' + str(LAB6) + ','
          ' "toKeeperUserId": ${LM6_UID},'
          ' "toLocation": "' + TARGET_LOCATION_B + '",'
          ' "reason": "' + mark + ' P7-W B 跨院调拨：材料力学实验室共建共享",'
          ' "idempotencyKey": "' + key("create") + '"}',
          "TR_CREATE")
    b.ok("lab_manager01", sec, "/asset/transfers", "POST")
    b.pick(sec, "select transfer_id, version, transfer_code from asset_device_transfer "
                "where device_id = :DEV and reason like " + like +
                " order by transfer_id desc limit 1",
           ["TR_ID=transfer_id", "TR_VER=version", "TR_CODE=transfer_code"],
           ["DEV=DEVICE_ID"], name="pick_transfer")
    b.db(sec, "select case when transfer_status = 'DRAFT' and from_college_id = " + str(COLLEGE1)
              + " and to_college_id = " + str(COLLEGE2) + " and from_keeper_user_id is null "
              "and to_keeper_user_id = :LM6 then 1 else 0 end as c "
              "from asset_device_transfer where transfer_id = :TR",
         ["c=1"], ["TR=TR_ID", "LM6=LM6_UID"], name="cross_college_snapshot")
    b.req("lab_manager01", sec, "POST", "/dev-api/asset/transfers/${TR_ID}/submit",
          '{"version": ${TR_VER}, "idempotencyKey": "' + key("submit") + '"}', "TR_SUBMIT")
    b.ok("lab_manager01", sec, "/asset/transfers/${TR_ID}/submit", "POST")
    b.db(sec, "select case when transfer_status = 'IN_REVIEW' and active_marker = 1 then 1 else 0 end as c "
              "from asset_device_transfer where transfer_id = :TR",
         ["c=1"], ["TR=TR_ID"], name="transfer_in_review")
    b.db(sec, "select case when count(*) = 5 then 1 else 0 end as c from asset_approval_task t "
              "join asset_approval_instance i on i.instance_id = t.instance_id "
              "where i.business_type = 'TRANSFER' and i.business_id = :TR",
         ["c=1"], ["TR=TR_ID"], name="cross_college_five_nodes")
    b.db(sec, "select count(*) as c from asset_approval_task t "
              "join asset_approval_instance i on i.instance_id = t.instance_id "
              "where i.business_type = 'TRANSFER' and i.business_id = :TR "
              "and t.node_code in ('FROM_LAB','FROM_COLLEGE','TO_LAB','TO_COLLEGE','SCHOOL')",
         ["c=5"], ["TR=TR_ID"], name="cross_college_node_codes")
    b.db(sec, "select case when count(*) = 1 then 1 else 0 end as c from asset_approval_task t "
              "join asset_approval_instance i on i.instance_id = t.instance_id "
              "where i.business_type = 'TRANSFER' and i.business_id = :TR "
              "and t.node_code = 'FROM_LAB' and t.status = 'SKIPPED'",
         ["c=1"], ["TR=TR_ID"], name="from_lab_skipped_self")
    b.db(sec, "select case when count(*) = 1 then 1 else 0 end as c from asset_approval_task t "
              "join asset_approval_instance i on i.instance_id = t.instance_id "
              "where i.business_type = 'TRANSFER' and i.business_id = :TR "
              "and t.node_code = 'FROM_COLLEGE' and t.status = 'PENDING'",
         ["c=1"], ["TR=TR_ID"], name="current_node_from_college")

    # ================================================================ 板块 3
    sec = "3 页面审批 FROM_COLLEGE（appr101）"
    b.login(sec, "appr101")
    ui_open_detail(b, sec, "appr101")
    b.assert_count(sec, "appr101", "p7.transfer.node", 5)
    b.assert_text(sec, "appr101", "p7.transfer.actions_text", "审批决定")
    ui_decide(b, sec, "appr101", mark + " 调出学院审批：资产跨院共享必要且账实相符")
    b.db(sec, "select case when count(*) = 1 then 1 else 0 end as c from asset_approval_task t "
              "join asset_approval_instance i on i.instance_id = t.instance_id "
              "where i.business_type = 'TRANSFER' and i.business_id = :TR "
              "and t.node_code = 'FROM_COLLEGE' and t.status = 'APPROVED' and t.decided_by = :A1",
         ["c=1"], ["TR=TR_ID", "A1=APPR1_UID"], name="from_college_approved")

    # ================================================================ 板块 4
    sec = "4 页面审批 TO_LAB（lab_manager06）"
    b.login(sec, "lab_manager06")
    ui_open_detail(b, sec, "lab_manager06")
    b.assert_text(sec, "lab_manager06", "p7.transfer.actions_text", "审批决定")
    ui_decide(b, sec, "lab_manager06", mark + " 调入实验室负责人：接收场地与人员已安排")
    b.db(sec, "select case when count(*) = 1 then 1 else 0 end as c from asset_approval_task t "
              "join asset_approval_instance i on i.instance_id = t.instance_id "
              "where i.business_type = 'TRANSFER' and i.business_id = :TR "
              "and t.node_code = 'TO_LAB' and t.status = 'APPROVED' and t.decided_by = :LM6",
         ["c=1"], ["TR=TR_ID", "LM6=LM6_UID"], name="to_lab_approved")

    # ================================================================ 板块 5
    sec = "5 页面审批 TO_COLLEGE（appr102）"
    b.login(sec, "appr102")
    ui_open_detail(b, sec, "appr102")
    ui_decide(b, sec, "appr102", mark + " 调入学院审批：同意接收并纳入本院资产台账")
    b.db(sec, "select case when count(*) = 1 and sum(t.status = 'APPROVED') = 1 then 1 else 0 end as c "
              "from asset_approval_task t join asset_approval_instance i "
              "on i.instance_id = t.instance_id "
              "where i.business_type = 'TRANSFER' and i.business_id = :TR and t.node_code = 'TO_COLLEGE'",
         ["c=1"], ["TR=TR_ID"], name="to_college_approved")
    b.db(sec, "select case when transfer_status = 'IN_REVIEW' then 1 else 0 end as c "
              "from asset_device_transfer where transfer_id = :TR",
         ["c=1"], ["TR=TR_ID"], name="school_pending_keeps_in_review")

    # ================================================================ 板块 6
    sec = "6 页面审批 SCHOOL（schappr）"
    b.login(sec, "schappr")
    ui_open_detail(b, sec, "schappr")
    ui_decide(b, sec, "schappr", mark + " 校级审批：跨院调拨在校内共享范围，批准")
    b.db(sec, "select case when transfer_status = 'APPROVED' then 1 else 0 end as c "
              "from asset_device_transfer where transfer_id = :TR",
         ["c=1"], ["TR=TR_ID"], name="transfer_approved_after_school")
    b.db(sec, "select case when lab_id = " + str(LAB1) + " and department_id = "
              + str(DEPT_OF_LAB1) + " and keeper_user_id is null then 1 else 0 end as c "
              "from asset_device where device_id = :DEV",
         ["c=1"], ["DEV=DEVICE_ID"], name="approval_does_not_move_asset")

    # ================================================================ 板块 7
    sec = "7 页面确认交出（lab_manager01）"
    b.login(sec, "lab_manager01")
    ui_open_detail(b, sec, "lab_manager01")
    b.assert_text(sec, "lab_manager01", "p7.transfer.actions_text", "确认交出")
    ui_dialog_action(b, sec, "lab_manager01", "p7.transfer.action_handover",
                     "p7.transfer.handover_note",
                     mark + " 实物交给调入方安排的运输人员，砝码箱已上锁",
                     "p7.transfer.handover_submit")
    b.db(sec, "select case when transfer_status = 'HANDOVER_PENDING' and handover_by = :LM1 "
              "and handover_at is not null and handover_note like " + contains
              + " and handover_checklist is not null then 1 else 0 end as c "
              "from asset_device_transfer where transfer_id = :TR",
         ["c=1"], ["TR=TR_ID", "LM1=LM1_UID"], name="handover_pending")
    b.db(sec, "select case when count(*) = 1 then 1 else 0 end as c from asset_device_occupancy "
              "where device_id = :DEV and source_type = 'TRANSFER' and source_id = :TR "
              "and occupancy_status = 'ACTIVE' and release_seq = 0 and physical = 1",
         ["c=1"], ["DEV=DEVICE_ID", "TR=TR_ID"], name="transfer_occupancy_active")
    b.db(sec, "select case when lab_id = " + str(LAB1) + " and keeper_user_id is null then 1 else 0 end as c "
              "from asset_device where device_id = :DEV",
         ["c=1"], ["DEV=DEVICE_ID"], name="handover_keeps_ownership")

    # ================================================================ 板块 8
    sec = "8 页面拒收（lab_manager06）"
    b.login(sec, "lab_manager06")
    ui_open_detail(b, sec, "lab_manager06")
    b.assert_count(sec, "lab_manager06", "p7.transfer.node", 5)
    b.assert_text(sec, "lab_manager06", "p7.transfer.actions_text", "拒收退回")
    ui_dialog_action(b, sec, "lab_manager06", "p7.transfer.action_reject",
                     "p7.transfer.reject_reason",
                     mark + " 拒收：外壳运输磕碰变形，砝码箱锁扣断裂，需调出方修复后重新办理",
                     "p7.transfer.reject_submit")
    b.db(sec, "select case when transfer_status = 'RETURN_PENDING' and rejected_by = :LM6 "
              "and rejected_at is not null and reject_reason like " + contains + " then 1 else 0 end as c "
              "from asset_device_transfer where transfer_id = :TR",
         ["c=1"], ["TR=TR_ID", "LM6=LM6_UID"], name="return_pending_with_reason")
    b.db(sec, "select case when count(*) = 1 then 1 else 0 end as c from asset_device_occupancy "
              "where device_id = :DEV and source_type = 'TRANSFER' and source_id = :TR "
              "and occupancy_status = 'ACTIVE' and release_seq = 0",
         ["c=1"], ["DEV=DEVICE_ID", "TR=TR_ID"], name="reject_keeps_occupancy")
    b.db(sec, "select case when lab_id = " + str(LAB1) + " and keeper_user_id is null then 1 else 0 end as c "
              "from asset_device where device_id = :DEV",
         ["c=1"], ["DEV=DEVICE_ID"], name="reject_keeps_ownership")
    b.req("lab_manager06", sec, "GET", "/dev-api/asset/availability/${DEVICE_ID}", None, "AVAIL_B1")
    b.expect_path("lab_manager06", sec, "/asset/availability/${DEVICE_ID}",
                  "data.available", "False", "GET", status=200)

    # ================================================================ 板块 9
    sec = "9 在途设备不可用（预约/借用被拒）"
    b.login(sec, "student01")
    b.req("student01", sec, "POST", "/dev-api/asset/reservations",
          '{"deviceId": ${DEVICE_ID},'
          ' "purpose": "' + mark + ' 在途设备预约应被拒",'
          ' "startTime": "2030-01-02 09:00:00", "endTime": "2030-01-02 11:00:00",'
          ' "idempotencyKey": "' + key("inflight-reserve") + '"}',
          "INFLIGHT_RESERVE")
    b.expect_path("student01", sec, "/asset/reservations", "code", "409", "POST", status=409)
    b.req("student01", sec, "POST", "/dev-api/asset/loans",
          '{"deviceId": ${DEVICE_ID},'
          ' "purpose": "' + mark + ' 在途设备借用应被拒",'
          ' "borrowTime": "2030-01-03 09:00:00", "expectedReturnTime": "2030-01-05 18:00:00",'
          ' "idempotencyKey": "' + key("inflight-loan") + '"}',
          "INFLIGHT_LOAN")
    b.expect_path("student01", sec, "/asset/loans", "code", "409", "POST", status=409)
    b.db(sec, "select case when count(*) = 0 then 1 else 0 end as c from asset_device_reservation "
              "where device_id = :DEV and purpose like " + like,
         ["c=1"], ["DEV=DEVICE_ID"], name="no_reservation_created")
    b.db(sec, "select case when count(*) = 0 then 1 else 0 end as c from asset_loan "
              "where device_id = :DEV and purpose like " + like,
         ["c=1"], ["DEV=DEVICE_ID"], name="no_loan_created")

    # ================================================================ 板块 10
    sec = "10 页面确认收回（lab_manager01）"
    b.login(sec, "lab_manager01")
    ui_open_detail(b, sec, "lab_manager01")
    b.assert_text(sec, "lab_manager01", "p7.transfer.actions_text", "确认收回")
    b.assert_text(sec, "lab_manager01", "p7.transfer.reject_reason_text", "外壳运输磕碰变形")
    ui_dialog_action(b, sec, "lab_manager01", "p7.transfer.action_return",
                     "p7.transfer.return_note",
                     mark + " 设备已收回原实验室，磕碰部位拍照留档待维修",
                     "p7.transfer.return_submit")
    b.db(sec, "select case when transfer_status = 'RETURNED' and return_confirmed_by = :LM1 "
              "and return_confirmed_at is not null and return_note like " + contains
              + " then 1 else 0 end as c from asset_device_transfer where transfer_id = :TR",
         ["c=1"], ["TR=TR_ID", "LM1=LM1_UID"], name="returned_by_from_keeper")
    b.db(sec, "select case when count(*) = 1 then 1 else 0 end as c from asset_device_occupancy "
              "where device_id = :DEV and source_type = 'TRANSFER' and source_id = :TR "
              "and occupancy_status = 'RELEASED' and release_seq > 0",
         ["c=1"], ["DEV=DEVICE_ID", "TR=TR_ID"], name="return_released_occupancy")
    b.db(sec, "select case when lab_id = " + str(LAB1) + " and department_id = " + str(DEPT_OF_LAB1)
              + " and keeper_user_id is null and location = '" + DEVICE_LOCATION
              + "' then 1 else 0 end as c from asset_device where device_id = :DEV",
         ["c=1"], ["DEV=DEVICE_ID"], name="return_keeps_ownership")
    b.db(sec, "select case when count(*) = :BASE then 1 else 0 end as c "
              "from asset_device_custody where device_id = :DEV",
         ["c=1"], ["DEV=DEVICE_ID", "BASE=CUSTODY_BASE"], name="return_writes_no_custody")
    b.db(sec, "select case when reject_reason like " + contains + " then 1 else 0 end as c "
              "from asset_device_transfer where transfer_id = :TR",
         ["c=1"], ["TR=TR_ID"], name="reject_reason_retained")
    b.req("lab_manager01", sec, "GET", "/dev-api/asset/availability/${DEVICE_ID}", None, "AVAIL_B2")
    b.expect_path("lab_manager01", sec, "/asset/availability/${DEVICE_ID}",
                  "data.available", "True", "GET", status=200)

    # ================================================================ 板块 11
    sec = "11 终局对账（页面复核 + 库值）"
    ui_open_detail(b, sec, "lab_manager01")
    b.assert_count(sec, "lab_manager01", "p7.transfer.node", 5)
    b.assert_text(sec, "lab_manager01", "p7.transfer.checklist", "设备外观与资产编号一致")
    b.assert_text(sec, "lab_manager01", "p7.transfer.reject_reason_text", "外壳运输磕碰变形")
    b.db(sec, "select transfer_status from asset_device_transfer where transfer_id = :TR",
         ["transfer_status=RETURNED"], ["TR=TR_ID"], name="final_transfer_status")
    b.db(sec, "select case when count(*) = 4 then 1 else 0 end as c from asset_approval_task t "
              "join asset_approval_instance i on i.instance_id = t.instance_id "
              "where i.business_type = 'TRANSFER' and i.business_id = :TR and t.status = 'APPROVED'",
         ["c=1"], ["TR=TR_ID"], name="final_four_nodes_approved")
    b.pick(sec, "select t.transfer_status, t.rejected_by, t.return_confirmed_by, t.handover_by, "
                "d.lab_id, d.keeper_user_id, d.location, d.custody_status, "
                "(select count(*) from asset_device_occupancy o where o.device_id = d.device_id "
                " and o.source_type = 'TRANSFER' and o.occupancy_status = 'RELEASED') as occ_released, "
                "(select count(*) from asset_device_custody c where c.device_id = d.device_id) as custody_rows "
                "from asset_device_transfer t join asset_device d on d.device_id = t.device_id "
                "where t.transfer_id = :TR",
           ["F_STATUS=transfer_status", "F_REJECTED_BY=rejected_by",
            "F_RETURN_BY=return_confirmed_by", "F_HANDOVER_BY=handover_by",
            "F_LAB=lab_id", "F_KEEPER=keeper_user_id", "F_LOCATION=location",
            "F_CUSTODY=custody_status", "F_OCC_RELEASED=occ_released",
            "F_CUSTODY_ROWS=custody_rows"],
           ["TR=TR_ID"], name="final_state")
    return b


def build_case_c(mark: str, elements: dict[str, int], users: dict[str, str]) -> Builder:
    b = Builder(mark, elements)
    like = sql_like(mark)
    code = f"{mark}-C3-DEV"

    def key(name: str) -> str:
        return f'{mark}-c3-{name}-${{CASE_RUN_ID}}'

    # ================================================================ 板块 0
    sec = "0 基线"
    b.login(sec, DB_SESSION)
    b.pick(sec, "select count(*) as total from asset_device", ["DEV_BASE=total"])
    b.db(sec, "select case when count(*) = :BASE then 1 else 0 end as c from asset_device",
         ["c=1"], ["BASE=DEV_BASE"], name="baseline_device_sentinel")
    b.db(sec, "select count(*) as c from asset_device where asset_code like " + like,
         ["c=0"], name="baseline_no_mark_device")
    b.pick(sec, sql_user_id("lab_manager01", users), ["LM1_UID=user_id"])
    b.pick(sec, sql_user_id("lab_manager02", users), ["LM2_UID=user_id"])
    b.pick(sec, sql_user_id("appr101", users), ["APPR_UID=user_id"])
    b.pick(sec, sql_user_id("schclerk", users), ["SCHCLERK_UID=user_id"])
    b.pick(sec, sql_user_id("admin", users), ["ADMIN_UID=user_id"])
    b.pick(sec, sql_user_id("teacher01", users), ["TEACHER_UID=user_id"])
    b.pick(sec, sql_user_id("student01", users), ["STUDENT_UID=user_id"])
    b.db(sec, "select case when college_id = 1 and manager_user_id = :LM then 1 else 0 end as c "
              "from asset_lab where lab_id = 1", ["c=1"], ["LM=LM1_UID"], name="lab1_manager")
    # admin 不持有任何业务岗位（P7 契约：所有审批/交出/接收都不得以其身份通过）
    b.db(sec, "select case when count(*) = 0 then 1 else 0 end as c from sys_user_role ur "
              "join sys_role r on r.role_id = ur.role_id "
              "where ur.user_id = :ADMIN and r.role_key in "
              "('lab_manager','asset_college_clerk','asset_college_approver','asset_school_approver',"
              "'asset_manager','technician')",
         ["c=1"], ["ADMIN=ADMIN_UID"], name="admin_has_no_business_role")
    b.db(sec, "select case when count(*) = 1 then 1 else 0 end as c from asset_approval_policy "
              "where policy_key = 'TRANSFER_DEFAULT_V1' and status = '0'",
         ["c=1"], name="transfer_policy_059")

    # ================================================================ 板块 1
    sec = "1 夹具设备（lab1，无保管人）"
    b.login(sec, "schclerk")
    b.req("schclerk", sec, "POST", "/dev-api/asset/device/legacy-intake",
          '{"assetCode": "' + code + '",'
          ' "deviceName": "' + mark + ' P7 越权用例夹具 信号发生器",'
          ' "categoryId": ' + str(CATEGORY_ID) + ','
          ' "labId": ' + str(LAB1) + ','
          ' "departmentId": ' + str(DEPT_OF_LAB1) + ','
          ' "location": "' + DEVICE_LOCATION + '",'
          ' "purchasePrice": 2000.00,'
          ' "statusReason": "IN_STOCK",'
          ' "sourceNote": "' + mark + ' P7-W C 夹具历史卡片",'
          ' "remark": "' + mark + ' P7-W C 夹具，可整批清理"}',
          "LEGACY_CREATE")
    b.ok("schclerk", sec, "/asset/device/legacy-intake", "POST")
    b.pick(sec, "select device_id, version from asset_device where asset_code = '" + code + "'",
           ["DEVICE_ID=device_id", "DEV_VER=version"], name="pick_device")
    b.pick(sec, "select count(*) as c from asset_device_custody where device_id = :DEV",
           ["CUSTODY_BASE=c"], ["DEV=DEVICE_ID"], name="custody_before")

    # ================================================================ 板块 2
    sec = "2 建单提交（lab1→lab2）"
    b.login(sec, "lab_manager01")
    b.req("lab_manager01", sec, "POST", "/dev-api/asset/transfers",
          '{"deviceId": ${DEVICE_ID},'
          ' "toLabId": ' + str(LAB2) + ','
          ' "toKeeperUserId": ${LM2_UID},'
          ' "toLocation": "' + TARGET_LOCATION_A + '",'
          ' "reason": "' + mark + ' P7-W C 越权用例调拨：实验课程调整",'
          ' "idempotencyKey": "' + key("create") + '"}',
          "TR_CREATE")
    b.ok("lab_manager01", sec, "/asset/transfers", "POST")
    b.pick(sec, "select transfer_id, version from asset_device_transfer "
                "where device_id = :DEV and reason like " + like +
                " order by transfer_id desc limit 1",
           ["TR_ID=transfer_id", "TR_VER=version"], ["DEV=DEVICE_ID"], name="pick_transfer")
    b.req("lab_manager01", sec, "POST", "/dev-api/asset/transfers/${TR_ID}/submit",
          '{"version": ${TR_VER}, "idempotencyKey": "' + key("submit") + '"}', "TR_SUBMIT")
    b.ok("lab_manager01", sec, "/asset/transfers/${TR_ID}/submit", "POST")
    b.db(sec, "select case when transfer_status = 'IN_REVIEW' then 1 else 0 end as c "
              "from asset_device_transfer where transfer_id = :TR",
         ["c=1"], ["TR=TR_ID"], name="transfer_in_review")
    # 提交后版本 +1；后面的 decide 会**先校验版本再校验候选人**（AssetDeviceTransferServiceImpl.decide），
    # 用提交前的 0 会把「越权」测成「版本冲突」。所以这里必须重取。
    b.pick(sec, "select version from asset_device_transfer where transfer_id = :TR",
           ["TR_VER=version"], ["TR=TR_ID"], name="pick_version_after_submit")

    # ================================================================ 板块 3
    sec = "3 越权审批（admin/teacher01/student01）"
    for alias, uid_var in (("admin", "ADMIN_UID"), ("teacher01", "TEACHER_UID"),
                           ("student01", "STUDENT_UID")):
        b.login(sec, alias)
        b.req(alias, sec, "POST", "/dev-api/asset/transfers/${TR_ID}/decide",
              '{"decision": "APPROVE", "comment": "' + mark + ' ' + alias
              + ' 负向：无审批岗位，不应能推进节点",'
              ' "version": ${TR_VER}, "idempotencyKey": "' + key("bad-decide-" + alias) + '"}',
              "BAD_DECIDE_" + alias.upper())
        b.expect_path(alias, sec, "/asset/transfers/${TR_ID}/decide",
                      "data.errorCode", "ASSET_FORBIDDEN", "POST", status=403)
        b.db(sec, "select case when transfer_status = 'IN_REVIEW' then 1 else 0 end as c "
                  "from asset_device_transfer where transfer_id = :TR",
             ["c=1"], ["TR=TR_ID"], name="bad_decide_" + alias + "_state_unchanged")
        b.db(sec, "select case when count(*) = 2 then 1 else 0 end as c from asset_approval_task t "
                  "join asset_approval_instance i on i.instance_id = t.instance_id "
                  "where i.business_type = 'TRANSFER' and i.business_id = :TR and t.status = 'PENDING'",
             ["c=1"], ["TR=TR_ID"], name="bad_decide_" + alias + "_nodes_unchanged")
        b.db(sec, "select case when count(*) = 0 then 1 else 0 end as c from asset_approval_task t "
                  "join asset_approval_instance i on i.instance_id = t.instance_id "
                  "where i.business_type = 'TRANSFER' and i.business_id = :TR "
                  "and t.decided_by = :UID", ["c=1"], ["TR=TR_ID", "UID=" + uid_var],
             name="bad_decide_" + alias + "_no_decision_row")

    # ================================================================ 板块 4
    sec = "4 合法审批到 APPROVED"
    b.login(sec, "lab_manager02")
    b.req("lab_manager02", sec, "POST", "/dev-api/asset/transfers/${TR_ID}/decide",
          '{"decision": "APPROVE", "comment": "' + mark + ' 调入负责人：同意接收（越权用例正向前置）",'
          ' "version": ${TR_VER}, "idempotencyKey": "' + key("decide-to-lab") + '"}',
          "DECIDE_TO_LAB")
    b.ok("lab_manager02", sec, "/asset/transfers/${TR_ID}/decide", "POST")
    b.pick(sec, "select version from asset_device_transfer where transfer_id = :TR",
           ["TR_VER=version"], ["TR=TR_ID"], name="pick_version_1")
    b.login(sec, "appr101")
    b.req("appr101", sec, "POST", "/dev-api/asset/transfers/${TR_ID}/decide",
          '{"decision": "APPROVE", "comment": "' + mark + ' 学院审批：同意（越权用例正向前置）",'
          ' "version": ${TR_VER}, "idempotencyKey": "' + key("decide-college") + '"}',
          "DECIDE_COLLEGE")
    b.ok("appr101", sec, "/asset/transfers/${TR_ID}/decide", "POST")
    # 末节点通过才 markApproved → 单据 version 在这里 +1；不重取的话后面的 handover 会撞版本冲突
    b.pick(sec, "select version from asset_device_transfer where transfer_id = :TR",
           ["TR_VER=version"], ["TR=TR_ID"], name="pick_version_approved")
    b.db(sec, "select case when transfer_status = 'APPROVED' then 1 else 0 end as c "
              "from asset_device_transfer where transfer_id = :TR",
         ["c=1"], ["TR=TR_ID"], name="transfer_approved")
    b.db(sec, "select case when lab_id = " + str(LAB1) + " and keeper_user_id is null then 1 else 0 end as c "
              "from asset_device where device_id = :DEV",
         ["c=1"], ["DEV=DEVICE_ID"], name="approve_keeps_ownership")

    # ================================================================ 板块 5
    sec = "5 页面复核（lab_manager01 看单，不做写操作）"
    b.login(sec, "lab_manager01")
    ui_open_detail(b, sec, "lab_manager01")
    b.assert_count(sec, "lab_manager01", "p7.transfer.node", 3)
    b.assert_text(sec, "lab_manager01", "p7.transfer.actions_text", "确认交出")

    # ================================================================ 板块 6
    sec = "6 越权交出与代接收"
    # 现场实测（2026-12-07 23:2x，.local/probe_p7_negative.py）：
    #   admin / teacher01 有 handover 权限但不是指定交出人 → 403 ASSET_TRANSFER_ACTOR；
    #   student01 没有 handover 权限 → 403 ASSET_FORBIDDEN；
    #   拒收/接收同理（lab_manager01 代接收 → 403 ASSET_TRANSFER_ACTOR）。
    for alias, expected in (("admin", "ASSET_TRANSFER_ACTOR"),
                            ("teacher01", "ASSET_TRANSFER_ACTOR"),
                            ("lab_manager02", "ASSET_TRANSFER_ACTOR")):
        b.login(sec, alias)
        b.req(alias, sec, "POST", "/dev-api/asset/transfers/${TR_ID}/handover",
              '{"checklist": "' + mark + ' ' + alias + ' 负向交出",'
              ' "note": "' + mark + ' ' + alias + ' 不是申请时快照里的交出人",'
              ' "version": ${TR_VER}, "idempotencyKey": "' + key("bad-handover-" + alias) + '"}',
              "BAD_HANDOVER_" + alias.upper())
        b.expect_path(alias, sec, "/asset/transfers/${TR_ID}/handover",
                      "data.errorCode", expected, "POST", status=403)
        b.db(sec, "select case when transfer_status = 'APPROVED' and handover_by is null "
                  "and handover_at is null then 1 else 0 end as c "
                  "from asset_device_transfer where transfer_id = :TR",
             ["c=1"], ["TR=TR_ID"], name="bad_handover_" + alias + "_state_unchanged")
        b.db(sec, "select case when count(*) = 0 then 1 else 0 end as c from asset_device_occupancy "
                  "where device_id = :DEV and source_type = 'TRANSFER'",
             ["c=1"], ["DEV=DEVICE_ID"], name="bad_handover_" + alias + "_no_occupancy")

    b.login(sec, "lab_manager01")
    b.req("lab_manager01", sec, "POST", "/dev-api/asset/transfers/${TR_ID}/handover",
          '{"checklist": "' + mark + ' 设备与配件已核对",'
          ' "note": "' + mark + ' 指定交出人真实交出（越权用例正向前置）",'
          ' "version": ${TR_VER}, "idempotencyKey": "' + key("handover") + '"}',
          "TR_HANDOVER")
    b.ok("lab_manager01", sec, "/asset/transfers/${TR_ID}/handover", "POST")
    b.pick(sec, "select version from asset_device_transfer where transfer_id = :TR",
           ["TR_VER=version"], ["TR=TR_ID"], name="pick_version_handover")
    b.db(sec, "select case when transfer_status = 'HANDOVER_PENDING' and handover_by = :LM1 "
              "then 1 else 0 end as c from asset_device_transfer where transfer_id = :TR",
         ["c=1"], ["TR=TR_ID", "LM1=LM1_UID"], name="handover_pending")

    for alias, expected, http in (("admin", "ASSET_TRANSFER_ACTOR", 403),
                                  ("teacher01", "ASSET_TRANSFER_ACTOR", 403),
                                  ("student01", "ASSET_FORBIDDEN", 403),
                                  ("lab_manager01", "ASSET_TRANSFER_ACTOR", 403)):
        b.login(sec, alias)
        b.req(alias, sec, "POST", "/dev-api/asset/transfers/${TR_ID}/receive",
              '{"checklist": "' + mark + ' ' + alias + ' 负向接收",'
              ' "note": "' + mark + ' ' + alias + ' 不是申请时指定的接收人",'
              ' "version": ${TR_VER}, "idempotencyKey": "' + key("bad-receive-" + alias) + '"}',
              "BAD_RECEIVE_" + alias.upper())
        b.expect_path(alias, sec, "/asset/transfers/${TR_ID}/receive",
                      "data.errorCode", expected, "POST", status=http)
        b.db(sec, "select case when transfer_status = 'HANDOVER_PENDING' and receive_by is null "
                  "then 1 else 0 end as c from asset_device_transfer where transfer_id = :TR",
             ["c=1"], ["TR=TR_ID"], name="bad_receive_" + alias + "_state_unchanged")
        b.db(sec, "select case when lab_id = " + str(LAB1) + " and keeper_user_id is null "
                  "and department_id = " + str(DEPT_OF_LAB1) + " then 1 else 0 end as c "
                  "from asset_device where device_id = :DEV",
             ["c=1"], ["DEV=DEVICE_ID"], name="bad_receive_" + alias + "_ownership_unchanged")
        b.db(sec, "select case when count(*) = :BASE then 1 else 0 end as c "
                  "from asset_device_custody where device_id = :DEV",
             ["c=1"], ["DEV=DEVICE_ID", "BASE=CUSTODY_BASE"],
             name="bad_receive_" + alias + "_no_custody")

    # ================================================================ 板块 7
    sec = "7 旧入口与设备编辑不能绕过"
    b.login(sec, "lab_manager01")
    for path_suffix, label in (("approve", "legacy_approve"), ("complete", "legacy_complete")):
        b.req("lab_manager01", sec, "POST", "/dev-api/asset/transfers/${TR_ID}/" + path_suffix,
              '{"remark": "' + mark + ' 旧单级入口应被拒绝", "version": ${TR_VER}}',
              "LEGACY_" + path_suffix.upper())
        b.expect_path("lab_manager01", sec, "/asset/transfers/${TR_ID}/" + path_suffix,
                      "data.errorCode", "ASSET_WORKFLOW_UPGRADE_REQUIRED", "POST", status=409)
        b.db(sec, "select case when transfer_status = 'HANDOVER_PENDING' then 1 else 0 end as c "
                  "from asset_device_transfer where transfer_id = :TR",
             ["c=1"], ["TR=TR_ID"], name=label + "_state_unchanged")

    # 设备编辑直改责任字段：必须带全量必填（assetCode 等），否则会先撞「资产编码不能为空」的
    # 参数校验（.local/probe_p7_negative.py 实测 code=500），那样证明不了「责任字段被守卫」。
    b.login(sec, "clerk101")
    b.req("clerk101", sec, "PUT", "/dev-api/asset/device",
          '{"deviceId": ${DEVICE_ID},'
          ' "assetCode": "' + code + '",'
          ' "deviceName": "' + mark + ' 越权改名应不生效",'
          ' "categoryId": ' + str(CATEGORY_ID) + ','
          ' "labId": ' + str(LAB6) + ','
          ' "departmentId": 102,'
          ' "keeperUserId": ${LM2_UID},'
          ' "location": "AI-P7W-HACK-LOCATION",'
          ' "remark": "' + mark + ' 设备编辑直改责任字段负向"}',
          "BAD_DEVICE_EDIT")
    b.db(sec, "select case when lab_id = " + str(LAB1) + " and department_id = "
              + str(DEPT_OF_LAB1) + " and keeper_user_id is null and location = '" + DEVICE_LOCATION
              + "' then 1 else 0 end as c "
              "from asset_device where device_id = :DEV",
         ["c=1"], ["DEV=DEVICE_ID"], name="device_edit_cannot_change_ownership")

    # ================================================================ 板块 8
    sec = "8 终局对账（无归属变化、无多余历史）"
    b.db(sec, "select transfer_status from asset_device_transfer where transfer_id = :TR",
         ["transfer_status=HANDOVER_PENDING"], ["TR=TR_ID"], name="final_transfer_status")
    b.db(sec, "select case when lab_id = " + str(LAB1) + " and department_id = " + str(DEPT_OF_LAB1)
              + " and keeper_user_id is null and location = '" + DEVICE_LOCATION
              + "' then 1 else 0 end as c from asset_device where device_id = :DEV",
         ["c=1"], ["DEV=DEVICE_ID"], name="final_ownership_unchanged")
    b.db(sec, "select case when count(*) = :BASE then 1 else 0 end as c "
              "from asset_device_custody where device_id = :DEV",
         ["c=1"], ["DEV=DEVICE_ID", "BASE=CUSTODY_BASE"], name="final_no_custody_rows")
    b.db(sec, "select case when count(*) = 1 and sum(occupancy_status = 'ACTIVE') = 1 then 1 else 0 end as c "
              "from asset_device_occupancy where device_id = :DEV and source_type = 'TRANSFER' "
              "and source_id = :TR",
         ["c=1"], ["DEV=DEVICE_ID", "TR=TR_ID"], name="final_single_active_occupancy")
    b.db(sec, "select case when count(*) = 3 then 1 else 0 end as c from asset_approval_task t "
              "join asset_approval_instance i on i.instance_id = t.instance_id "
              "where i.business_type = 'TRANSFER' and i.business_id = :TR",
         ["c=1"], ["TR=TR_ID"], name="final_three_approval_tasks")
    b.db(sec, "select case when count(*) = 2 then 1 else 0 end as c from asset_approval_task t "
              "join asset_approval_instance i on i.instance_id = t.instance_id "
              "where i.business_type = 'TRANSFER' and i.business_id = :TR and t.status = 'APPROVED'",
         ["c=1"], ["TR=TR_ID"], name="final_two_approved_nodes")
    b.db(sec, "select case when count(*) = 0 then 1 else 0 end as c from asset_device_transfer "
              "where device_id = :DEV and transfer_id <> :TR and active_marker = 1",
         ["c=1"], ["DEV=DEVICE_ID", "TR=TR_ID"], name="final_no_second_inflight")
    b.pick(sec, "select t.transfer_status, t.handover_by, t.receive_by, d.lab_id, d.department_id, "
                "d.keeper_user_id, d.location, d.custody_status, "
                "(select count(*) from asset_device_custody c where c.device_id = d.device_id) as custody_rows, "
                "(select count(*) from asset_device_occupancy o where o.device_id = d.device_id "
                " and o.source_type = 'TRANSFER') as transfer_occ "
                "from asset_device_transfer t join asset_device d on d.device_id = t.device_id "
                "where t.transfer_id = :TR",
           ["F_STATUS=transfer_status", "F_HANDOVER_BY=handover_by", "F_RECEIVE_BY=receive_by",
            "F_LAB=lab_id", "F_DEPT=department_id", "F_KEEPER=keeper_user_id",
            "F_LOCATION=location", "F_CUSTODY=custody_status", "F_CUSTODY_ROWS=custody_rows",
            "F_TRANSFER_OCC=transfer_occ"],
           ["TR=TR_ID"], name="final_state")
    return b


CASE_SPECS = [
    {"key": "A", "name": CASE_A, "desc": CASE_DESC_A, "build": build_case_a,
     "aliases": ["lab_manager01", "lab_manager02", "appr101", "schclerk", "admin",
                 "teacher01", "student01"]},
    {"key": "B", "name": CASE_B, "desc": CASE_DESC_B, "build": build_case_b,
     "aliases": ["lab_manager01", "lab_manager02", "lab_manager06", "appr101", "appr102",
                 "schappr", "schclerk", "student01"]},
    {"key": "C", "name": CASE_C, "desc": CASE_DESC_C, "build": build_case_c,
     "aliases": ["lab_manager01", "lab_manager02", "lab_manager06", "appr101", "schclerk",
                 "clerk101", "admin", "teacher01", "student01"]},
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
                       ("OPEN", "WAIT", "CLICK", "INPUT", "SCOPE", "ASSERT")),
        "validate": "OK",
    }


def create_task(case_ids: list[int]) -> int:
    idem = "p7-worker-" + str(int(time.time()))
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
        if status in ("PASSED", "FAILED", "ERROR", "CANCELLED", "COMPLETED"):
            break
        time.sleep(5)
    return {"task": last, "results": task_results_payload(task_id)}


def results_from_db(task_id: int) -> dict:
    """从平台库直接拼 `GET /tasks/{id}/results` 的等价结构。

    为什么需要：`reporting.task_report()` 用 `case_result JOIN task_case ORDER BY case_no`
    取结果，会把 `task_case.snapshot`（长用例几百 KB 的冻结 JSON）一起带进排序缓冲区，
    用例一长就撞 MySQL `1038 Out of sort memory`（P6 task 67 实测）。这里只读
    `case_result` / `task_case`（**不取 snapshot**）/ `step_result` —— 每行都是 Worker 自己写进去的
    结果，不改平台代码、不伪造结论。
    """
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
                        "FROM step_result WHERE task_id=%s ORDER BY case_result_id, step_no", (task_id,))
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


def lease_timing(task_id: int) -> dict:
    conn = platform_db()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT id, environment_id, snapshot_code, started_at, ready_at, "
                        "released_at, restore_ms, result, detail FROM environment_lease "
                        "WHERE task_id=%s ORDER BY id", (task_id,))
            rows = cur.fetchall()
    finally:
        conn.close()
    out = []
    for row in rows:
        detail = row.get("detail")
        if isinstance(detail, (str, bytes, bytearray)):
            try:
                detail = json.loads(detail)
            except ValueError:
                detail = {"raw": str(detail)}
        started, ready, released = row["started_at"], row["ready_at"], row["released_at"]
        out.append({
            "leaseId": row["id"],
            "environmentId": row["environment_id"],
            "snapshot": row["snapshot_code"],
            "result": row["result"],
            "startedAt": str(started),
            "readyAt": str(ready),
            "releasedAt": str(released),
            "acquireRestoreMs": int((ready - started).total_seconds() * 1000) if ready else None,
            "releaseRestoreMs": row["restore_ms"],
            "leaseHoldMs": int((released - started).total_seconds() * 1000) if released else None,
            "caseRestores": (detail or {}).get("case_restores"),
            "lastCaseRestoreMs": (detail or {}).get("last_restore_ms"),
        })
    return {"leases": out}


def _blank_stats(path: Path) -> tuple[str | None, float | None, float | None]:
    """纯白判定 + 灰度统计：1440x900 页面截图若均值 ≥250 且方差 ≤1，就是"什么都没画出来"。

    平台自己在 `worker/evidence.py` 里也是这么判的（P6 曾整批拍成纯白）；这里不 import 它，
    免得为了一个判据把 Flask/SQLAlchemy 拉进来。Pillow 不在必经依赖里，缺了就退回"只看大小"。
    """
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
    """截图抽样：产物真的落在执行这一步的那张页面上（P6 曾整批拍成纯白）。

    判据三条：文件存在且非纯白（记灰度均值/方差）、该步 `current_url` 属于 A 前端来源
    （127.0.0.1:18090）、优先抽真正做了页面动作的步骤（CLICK/INPUT）。
    每条用例各抽 `per_case` 张，免得抽样只落在第一条用例上。
    """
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
                "path": str(path) if path else None, "bytes": row.get("size_bytes"),
                "sizeOnDisk": path.stat().st_size if path and path.exists() else None}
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
        sections = []
        planned = builders.get(key)
        planned_sections = ([planned.steps[i - 1]["section"] for i in range(1, len(planned.steps) + 1)]
                            if planned else [s.get("section") for s in case_steps])
        for name in dict.fromkeys(planned_sections):
            items = [s for s in case_steps if s.get("section") == name]
            sections.append({
                "section": name, "steps": len(items),
                "passed": sum(1 for s in items if s.get("status") == "PASS"),
                "failed": sum(1 for s in items if s.get("status") in ("FAIL", "SKIPPED")),
                "assertDb": sum(1 for s in items if s.get("keyword_code") == "ASSERT_DB"),
                "pageActions": sum(1 for s in items
                                   if s.get("keyword_code") in ("CLICK", "INPUT", "OPEN")),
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
    path = EVIDENCE / f"worker-p7-task{task_id}.json"
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, default=str),
                    encoding="utf-8")
    return path


def slim_task(task: dict) -> dict:
    """只留任务结论字段：`GET /tasks/{id}` 的 snapshot 会把冻结元素（含登录框定义）整份抄进
    证据，既冗余又容易被误读成"存了口令"。凭据只应在平台 secrets 里。"""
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
    # 冻结快照里的 case_no 是 1..N（按 CASE_SPECS 顺序），builders 也按同一顺序排；
    # 用序号而不是 key 关联，才不会因为某条用例被移除而错位。
    ordered = [spec["key"] for spec in CASE_SPECS if spec["key"] in builders]
    named_by_case = {str(index): builders[key].named for index, key in enumerate(ordered, start=1)}
    summary = summarize(out["results"], named_by_case, builders)
    return {
        "kind": "worker-p7-run",
        "generatedAt": datetime.now().isoformat(timespec="seconds"),
        "mark": mark,
        "caseIds": case_ids,
        "frozen": frozen,
        "task": slim_task(out["task"]),
        "lease": lease_timing(task_id),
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
        "steps": counts, "lease": payload.get("lease"),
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
    """探后端 P7 契约是否已落地（探针，不当证据）。

    判据两条：
      1) 库侧：059 迁移的 version / active_marker 列在不在；
      2) 服务侧：`POST /asset/transfers/{id}/decide` 是否还是 Spring 的
         `No static resource ...`（旧包根本没有这个路由）。
    """
    problems = []
    detail = {}
    try:
        conn = sut_db()
        try:
            with conn.cursor() as cur:
                cur.execute("select column_name as c from information_schema.columns "
                            "where table_schema = database() and table_name = 'asset_device_transfer' "
                            "and column_name in ('version','active_marker','handover_checklist',"
                            "'reject_reason','device_version_snapshot')")
                cols = sorted(r["c"] for r in cur.fetchall())
                detail["transferColumns"] = cols
                if len(cols) < 5:
                    problems.append("迁移 059 未应用：asset_device_transfer 缺列 " + str(cols))
                cur.execute("select count(*) as n from asset_approval_policy "
                            "where policy_key = 'TRANSFER_DEFAULT_V1'")
                detail["transferPolicy"] = int(cur.fetchone()["n"])
                if not detail["transferPolicy"]:
                    problems.append("迁移 059 未应用：缺 TRANSFER_DEFAULT_V1 审批策略行")
                cur.execute("select column_name as c from information_schema.columns "
                            "where table_schema = database() and table_name = 'asset_device_custody' "
                            "and column_name in ('source_type','source_id','source_code')")
                custody_cols = sorted(r["c"] for r in cur.fetchall())
                detail["custodyColumns"] = custody_cols
                if len(custody_cols) < 3:
                    problems.append("迁移 059 未应用：asset_device_custody 缺来源列 " + str(custody_cols))
        finally:
            conn.close()
    except Exception as error:  # noqa: BLE001 - 连不上库就是没就绪
        problems.append(f"A 库连接失败：{error}")

    try:
        creds = resolve_credentials(["lab_manager01"])["lab_manager01"]
        resp = requests.post(f"{sut_base()}/login",
                             json={"username": creds["username"], "password": creds["password"]},
                             timeout=20)
        token = resp.json().get("token")
        if token:
            probe = requests.post(f"{sut_base()}/asset/transfers/0/decide",
                                  headers={"Authorization": f"Bearer {token}"},
                                  json={"decision": "APPROVE"}, timeout=20)
            body = probe.json() if probe.content else {}
            detail["decideProbe"] = {"http": probe.status_code, "code": body.get("code"),
                                     "msg": str(body.get("msg"))[:160]}
            if "No static resource" in str(body.get("msg")):
                problems.append("后端 P7 接口未落地：POST /asset/transfers/{id}/decide 仍是 404 静态资源")
        else:
            problems.append("后端登录探活失败，无法判断 P7 接口")
    except Exception as error:  # noqa: BLE001
        problems.append(f"后端探活异常：{error}")
    detail["problems"] = problems
    detail["ready"] = not problems
    return detail


def audit_ui() -> dict:
    """探针（**不是任务证据**）：把前端页面上真实存在的 data-testid 打出来。

    FE 落地后先跑这个，再看元素表里哪几个 testid 对不上：`--no-submit` 生成用例之前
    把元素那一行改掉，比提交后烧一次租约要快得多。
    """
    from playwright.sync_api import sync_playwright

    creds = resolve_credentials(["lab_manager01"])["lab_manager01"]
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
            page.goto(origin + "/asset/transfer", wait_until="domcontentloaded", timeout=45000)
            page.wait_for_timeout(2500)
            found["url"] = page.url
            found["list"] = collect(page)
            rows = page.locator('[data-testid^="transfer-row-"]')
            if rows.count():
                entry = rows.first.locator('[data-testid="transfer-detail"]')
                try:
                    if entry.count():
                        entry.first.click(timeout=8000)
                    else:
                        rows.first.click(timeout=8000)
                    page.wait_for_timeout(2000)
                    found["detail"] = collect(page)
                except Exception as error:  # noqa: BLE001 - 探针只记录，不抛
                    found["notes"].append(f"打开详情失败：{error}"[:200])
            else:
                found["notes"].append("列表里没有 transfer-row-* 行（数据为空或 testid 未实现）")
            context.close()
        finally:
            browser.close()

    present = set(found.get("list") or []) | set(found.get("detail") or [])
    expected: dict[str, list[str]] = {}
    for spec in ELEMENTS:
        values = [spec["locator_value"]]
        values += [item for item in spec["fallbacks"] if item.startswith("[")]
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
                        help="复用上一轮的 MARK（默认 AI_AUTO_TEST_AREDESIGN_P7W + 6 位随机）")
    parser.add_argument("--timeout", type=int, default=3600)
    parser.add_argument("--no-submit", action="store_true", help="只建/更新用例与任务，不提交")
    parser.add_argument("--submit-task", type=int, default=None, help="提交一个已建好的任务")
    parser.add_argument("--rebuild-evidence", type=int, default=None, metavar="TASK_ID",
                        help="不重跑，只用平台记录重写证据 JSON")
    parser.add_argument("--audit-ui", action="store_true",
                        help="探针：列出页面真实存在的 data-testid（不作为任务证据）")
    parser.add_argument("--force", action="store_true", help="契约没就绪也照样提交（会得到一堆假失败）")
    args = parser.parse_args()

    if args.audit_ui:
        print(json.dumps(audit_ui(), ensure_ascii=False, indent=2))
        return

    # 实验室/部门/学院一律以当前库主数据为准（写死的 1/2/6/103/101 会被 P12 演示数据变更打脸）
    print("env", json.dumps(resolve_env(), ensure_ascii=False))
    readiness = contract_readiness()
    print("readiness", json.dumps(readiness, ensure_ascii=False))

    if args.rebuild_evidence:
        frozen = verify_frozen(args.rebuild_evidence)
        mark = args.mark or mark_of_task(args.rebuild_evidence)
        elements = ensure_elements(ensure_pages())
        users = runtime_users()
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
        users = runtime_users()
        builders = {spec["key"]: spec["build"](mark, elements, users) for spec in CASE_SPECS}
        case_ids = {str(b.get("caseNo")): b.get("caseId") for b in frozen["cases"]}
        payload = assemble(args.submit_task, mark, frozen, builders, case_ids)
        path = write_evidence(args.submit_task, payload)
        print_report(payload, path)
        return

    mark = args.mark or (MARK_PREFIX + f"{secrets.randbelow(10 ** 6):06d}")
    creds = resolve_credentials(sorted({alias for spec in CASE_SPECS for alias in spec["aliases"]}))
    aliases = ensure_identities(creds)
    pages = ensure_pages()
    elements = ensure_elements(pages)
    print("pages", len(pages), "elements", len(elements), "identities", len(aliases))
    derived = {alias: item["source"] for alias, item in creds.items()
               if item["source"] != "a-redesign-runtime.json"}
    if derived:
        print("credentials-derived", json.dumps(derived, ensure_ascii=False),
              "（这些别名不在运行时配置里；请补进 .local/a-redesign-runtime.json）")

    users = runtime_users()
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
    summary_path = EVIDENCE / f"worker-p7-task{task_id}-preflight.json"
    EVIDENCE.mkdir(parents=True, exist_ok=True)
    summary_path.write_text(json.dumps({"mark": mark, "taskId": task_id, "caseIds": case_ids,
                                        "preflight": preflights, "readiness": readiness,
                                        "credentialSources": derived},
                                       ensure_ascii=False, indent=2, default=str),
                            encoding="utf-8")
    print("preflight-evidence", str(summary_path))
    if args.no_submit:
        return

    if not readiness["ready"] and not args.force:
        raise SystemExit(
            "后端 P7 契约未就绪，拒绝提交（避免用一次租约换一堆假失败）："
            + "；".join(readiness["problems"])
            + "。就绪后重跑本脚本，或先 --no-submit 生成用例。")

    ensure_env_free()
    do_submit(task_id)
    frozen = verify_frozen(task_id)
    print("frozen", json.dumps({k: frozen[k] for k in ("taskId", "problems")}, ensure_ascii=False))
    if frozen["problems"]:
        raise SystemExit("冻结快照自检失败：" + "；".join(frozen["problems"]))

    poll_task(task_id, args.timeout)
    payload = assemble(task_id, mark, frozen, builders, {k: v for k, v in case_ids.items()})
    path = write_evidence(task_id, payload)
    print_report(payload, path)


if __name__ == "__main__":
    main()
