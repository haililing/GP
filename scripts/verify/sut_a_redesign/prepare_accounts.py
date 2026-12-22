"""P1 测试岗位准备：本地生成秘密，用真实接口建账号与业务授权。

**设计要点（一次跑完，可重复执行）**

1. 账号走 RuoYi ``POST /system/user``，口令由服务端 BCrypt，脚本只在内存里生成；
2. 口令只写 ``.local/a-redesign-runtime.json``（不进 Git、不打印）；
3. **新建/重置之后必须刷新进程内的运行时凭据**：``RuntimeConfig`` 是进程启动时读进来的
   快照，只写文件不刷新，本次运行后面调 ``login_as("schclerk")`` 用的还是旧口令，
   服务端回 HTTP 200 + ``code=500``（RuoYi 登录失败就是这个形状），
   于是第一遍只能建账号、业务授权要等第二遍 —— 这是 2026-12-06「必须跑两遍」的真实根因；
4. 账号已存在但本地口令对不上（例如快照里带的是上一轮生成的 BCrypt）时，走真实
   ``PUT /system/user/resetPwd`` 重置并回写 §3，因此不再需要先跑
   ``reset_fixture_passwords.py``；
5. 业务授权：除两个引导岗位外全部走真实 ``/asset/business-grant/apply|approve``，
   撤权样例最后走 ``/revoke``；已批准的授权跳过，所以重复执行不产生新行。

用法：
    .venv\\Scripts\\python.exe scripts/verify/sut_a_redesign/prepare_accounts.py
    .venv\\Scripts\\python.exe scripts/verify/sut_a_redesign/bootstrap_env.py --all <快照码>
"""

from __future__ import annotations

import json
import os
import secrets
import sys
from dataclasses import replace
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from scripts.verify.sut_a_redesign.client import SutClient  # noqa: E402
from scripts.verify.sut_a_redesign.config import RuntimeConfigMissing, load_runtime  # noqa: E402

MARKER = "AI_AUTO_TEST_AREDESIGN_FIXTURE"
RUNTIME = Path(r"D:\GP-WebAutoTest\.local\a-redesign-runtime.json")

# 别名 -> (账号前缀, 昵称, 部门, [角色键], [(角色键, 范围类型, 范围引用)])
# 范围引用：COLLEGE 用学院所在 dept（101/102），SCHOOL 用 0。
ACCOUNTS = {
    "clerk101": ("ai_are_clerk101", "学院资产员·信息", 103, ["asset_college_clerk"],
                 [("asset_college_clerk", "COLLEGE", 1)]),
    "clerk102": ("ai_are_clerk102", "学院资产员·机械", 105, ["asset_college_clerk"],
                 [("asset_college_clerk", "COLLEGE", 2)]),
    "appr101": ("ai_are_appr101", "学院审批·信息", 103, ["asset_college_approver"],
                [("asset_college_approver", "COLLEGE", 1)]),
    "appr102": ("ai_are_appr102", "学院审批·机械", 105, ["asset_college_approver"],
                [("asset_college_approver", "COLLEGE", 2)]),
    "schclerk": ("ai_are_schclerk", "学校资产经办", 109, ["asset_school_clerk"],
                 [("asset_school_clerk", "SCHOOL", 0)]),
    "schappr": ("ai_are_schappr", "校级审批负责人", 109, ["asset_school_approver"],
                [("asset_school_approver", "SCHOOL", 0)]),
    "procure": ("ai_are_procure", "采购经办", 109, ["asset_procurement"],
                [("asset_procurement", "SCHOOL", 0)]),
    "finance": ("ai_are_finance", "财务人员", 109, ["asset_finance"],
                [("asset_finance", "SCHOOL", 0)]),
    "inspector": ("ai_are_inspector", "安全检查", 110, ["asset_safety_inspector"],
                  [("asset_safety_inspector", "SCHOOL", 0)]),
    # P10：同时具备「检查/复查」与「整改」能力的多角色账号。
    # 用来证明职责分离按**人**判定：即使账号既有 SAFETY_RECHECK 又有 SAFETY_RECTIFY，
    # 也不能复查自己整改（或自己提交整改）的隐患。
    "safetydual": ("ai_are_safetydual", "安全检查兼整改（自复查应被拒）", 110,
                   ["asset_safety_inspector", "technician"],
                   [("asset_safety_inspector", "SCHOOL", 0)]),
    "noscope": ("ai_are_noscope", "无范围岗位（应被拒）", 103, ["asset_college_clerk"], []),
    # P7 调拨：调出/调入实验室负责人是两个必须真实登录的身份（审批节点与实物接收都按本人判定）。
    # 直接复用既有演示账号（lab2/lab6 负责人），不新建重复账号；口令在准备时由脚本修复。
    "lab_manager02": ("lab_manager02", "实验室负责人·模拟电路（P7 调入方）", 103, ["lab_manager"], []),
    "lab_manager06": ("lab_manager06", "实验室负责人·机械设计（P7 跨院调入方）", 105, ["lab_manager"], []),
    # 教师/学生是默认角色（sys_user_role），不进授权表；双岗样例只授审批岗位，
    # 这样「申请人 + 审批人」同账号的自审限制才测得到。
    "dual": ("ai_are_dual", "申请人兼学院审批（应自审被拒）", 103,
             ["teacher", "asset_college_approver"],
             [("asset_college_approver", "COLLEGE", 1)]),
    "teacher102": ("ai_are_teacher102", "教师·机械学院", 105, ["teacher"], []),
    # 同岗位第二人：用来证明「被指派人才看得到设备」，同角色的另一个人不能冒充。
    # technician 是默认角色（进 sys_user_role），不需要业务授权行。
    "technician02": ("ai_are_technician02", "维修技术员·同岗位第二人", 103, ["technician"], []),
    # 撤权样例必须是「有对象范围」的岗位：撤权后同 token 访问对象要变 404，
    # 校级岗位撤权后本来就该还能读自己的历史，验证不出越权是否被封。
    "revokee": ("ai_are_revokee", "待撤权学院资产员（应失效）", 103, ["asset_college_clerk"],
                [("asset_college_clerk", "COLLEGE", 1)]),
}

# 引导岗位：这两个账号的授权无法由彼此审批（还没有人具备能力），
# 因此按 P1 受控迁移写入，approver 记 migration（等价于 047 的引导行），随后所有
# 其他账号的授权都真实走申请/批准接口。
BOOTSTRAP = {"schclerk", "schappr"}

FIXTURE_PREFIX = "ai_are_"


def _unified_password() -> str | None:
    """演示统一口令（``scripts/a/unify_demo_password.py`` 写进 runtime 的那个）。

    没有就当没配过。读文件失败也不能让准备流程崩 —— 它只影响"用哪个口令"，
    不影响账号与授权是否齐。
    """
    try:
        value = json.loads(RUNTIME.read_text(encoding="utf-8")).get("unified_password")
    except (OSError, ValueError):
        return None
    return value or None


def rand_password() -> str:
    # 演示统一口令优先：否则 bootstrap 每次「本地口令对不上」都会生成新随机口令并回写，
    # 演示前跑一次 bootstrap 就把统一口令废掉（P12 之后才有的固定口令诉求）。
    fixed = os.environ.get("SUT_DEMO_PASSWORD") or _unified_password()
    if fixed:
        return fixed
    # RuoYi 登录体口令长度上限 20，超长会被判成「用户不存在/密码错误」
    alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz23456789"
    return "A9" + "".join(secrets.choice(alphabet) for _ in range(16))


# ------------------------------------------------------------------ 凭据回写
def _read_runtime_file() -> dict:
    return json.loads(RUNTIME.read_text(encoding="utf-8"))


def _apply_creds(client: SutClient, creds: dict[str, dict[str, str]]) -> None:
    """把口令写进 ``.local`` 文件，**并同步刷新进程内凭据**。

    只写文件不刷新内存是本脚本以前必须跑两遍的直接原因：``RuntimeConfig`` 在进程启动时
    读入，之后 ``client.login_as(alias)`` 一直用这份快照。第一遍新建的账号口令只在磁盘上，
    内存里还是上一轮的旧口令（或根本没有该别名），于是第一个授权申请就以
    ``HTTP 200 / code=500`` 失败，账号建好了、授权没建。
    """
    if not creds:
        return
    raw = _read_runtime_file()
    for alias, item in creds.items():
        raw.setdefault("users", {})[alias] = item
    RUNTIME.write_text(json.dumps(raw, ensure_ascii=False, indent=2), encoding="utf-8")
    users = dict(client.runtime.users)
    users.update(creds)
    client.runtime = replace(client.runtime, users=users)
    for alias in creds:
        client.forget(alias)  # 丢掉可能存在的旧 token


def _login_ok(client: SutClient, alias: str) -> bool:
    """别名还没进运行时配置时视为不可登录（不是脚本错误）。

    P7 起要复用既有演示账号（lab_manager02/lab_manager06）：它们在库里存在但不是 ai_are_* 夹具，
    第一次准备时 runtime 里没有口令，这里要返回 False 让调用方走「重置口令 + 写入 runtime」，
    不能因为 RuntimeConfigMissing 直接崩掉整轮准备。
    """
    client.forget(alias)
    try:
        client.login_as(alias)
        return True
    except AssertionError:
        return False
    except RuntimeConfigMissing:
        return False


# ------------------------------------------------------------------ 账号
def _reset_password(client: SutClient, alias: str, uid: int) -> str:
    password = rand_password()
    status, body = client.api_as("admin", "PUT", "/system/user/resetPwd",
                                 json_body={"userId": uid, "password": password})
    if status != 200 or body.get("code") != 200:
        raise SystemExit(f"重置 {alias} 口令失败: HTTP {status} {body.get('msg')}")
    return password


def _ensure_user_state(client: SutClient, alias: str, uid: int, expected_role_ids: list[int]) -> str:
    """确认账号可用：启用状态 + 角色齐 + 口令能登录。返回需要的动作描述。"""
    status, body = client.api_as("admin", "GET", f"/system/user/{uid}")
    if status != 200 or body.get("code") != 200:
        raise SystemExit(f"读取 {alias} 详情失败: HTTP {status} {body.get('msg')}")
    detail = body.get("data") or {}
    actions = []
    if str(detail.get("status")) != "0":
        status, body = client.api_as("admin", "PUT", "/system/user/changeStatus",
                                     json_body={"userId": uid, "status": "0"})
        if status != 200 or body.get("code") != 200:
            raise SystemExit(f"启用 {alias} 失败: HTTP {status} {body.get('msg')}")
        actions.append("enabled")
    have = {int(r["roleId"]) for r in (detail.get("roles") or [])}
    missing = [rid for rid in expected_role_ids if rid not in have]
    if missing:
        # 只补角色：字段全部用详情原值回填，避免把昵称/部门改掉
        payload = {key: detail.get(key) for key in
                   ("userId", "userName", "nickName", "deptId", "email", "phonenumber",
                    "sex", "status", "remark")}
        payload["roleIds"] = sorted(have | set(missing))
        status, body = client.api_as("admin", "PUT", "/system/user", payload)
        if status != 200 or body.get("code") != 200:
            raise SystemExit(f"补 {alias} 角色失败: HTTP {status} {body.get('msg')}")
        actions.append(f"roles+{len(missing)}")
    return ",".join(actions)


def prepare(runtime_path: Path | None = None) -> dict:
    """建齐全部夹具账号与业务授权；返回可判定的计数（不打印口令）。"""
    runtime = load_runtime(runtime_path)
    client = SutClient(runtime)

    role_ids = {row["role_key"]: int(row["role_id"])
                for row in client.db_read("SELECT role_id, role_key FROM sys_role")}
    needed = {key for _u, _n, _d, keys, _s in ACCOUNTS.values() for key in keys}
    absent = sorted(needed - set(role_ids))
    if absent:
        raise SystemExit(f"sys_role 缺少角色键 {absent}，先应用 047 迁移")

    report = {"created": [], "existing": [], "passwords_repaired": [], "roles_fixed": [],
              "grants_created": [], "bootstrap_created": [], "revoked": []}

    # 1) 账号：建齐 + 口令可用（就地写回 .local，逐个落盘，中途崩也不丢）
    for alias, (username, nick, dept_id, role_keys, _scopes) in ACCOUNTS.items():
        row = client.db_read("SELECT user_id FROM sys_user WHERE user_name=%s", (username,))
        creds: dict[str, dict[str, str]] = {}
        if row:
            uid = int(row[0]["user_id"])
            report["existing"].append(alias)
            fixed = _ensure_user_state(client, alias, uid, [role_ids[k] for k in role_keys])
            if fixed:
                report["roles_fixed"].append(f"{alias}:{fixed}")
            if not _login_ok(client, alias):
                creds[alias] = {"username": username,
                                "password": _reset_password(client, alias, uid)}
                report["passwords_repaired"].append(alias)
        else:
            password = rand_password()
            status, body = client.api_as("admin", "POST", "/system/user", {
                "userName": username,
                "nickName": nick,
                "password": password,
                "deptId": dept_id,
                "status": "0",
                "roleIds": [role_ids[key] for key in role_keys],
                "remark": f"{MARKER} P1 测试岗位，按 user_name LIKE 'ai_are_%' 可清理",
            })
            if status != 200 or body.get("code") != 200:
                raise SystemExit(f"创建 {username} 失败: HTTP {status} {body.get('msg')}")
            uid = client.user_id(username)
            creds[alias] = {"username": username, "password": password}
            report["created"].append(alias)
        if creds:
            _apply_creds(client, creds)
        if not _login_ok(client, alias):
            raise SystemExit(f"别名 {alias} 建好了但登录仍失败（口令与库内不一致）")
        print(f"[{'new ' if alias in report['created'] else 'seen'}] {alias} user_id={uid}")

    # 2) 引导授权（校级岗位还没有合格审批人，等价于 047 的引导行）
    for alias in sorted(BOOTSTRAP):
        uid = client.user_id(ACCOUNTS[alias][0])
        if _ensure_bootstrap_grant(client, uid, ACCOUNTS[alias][4]):
            report["bootstrap_created"].append(alias)

    # 3) 其余授权走真实申请/批准
    for alias, (_u, _n, _d, _r, scopes) in ACCOUNTS.items():
        if alias in BOOTSTRAP or not scopes:
            continue
        uid = client.user_id(ACCOUNTS[alias][0])
        if alias == "revokee" and client.db_scalar(
            "SELECT COUNT(*) FROM asset_business_grant WHERE user_id=%s AND status='REVOKED'",
            (uid,),
        ):
            # 撤权样例只在「还没有被撤过的授权」时建立一次，否则每跑一遍就多一条 REVOKED，
            # 快照基线会一直漂。
            print(f"[skip] 撤权样例已建立 user_id={uid}")
            continue
        if _ensure_grant(client, uid, scopes, applicant="schclerk", approver="schappr"):
            report["grants_created"].append(alias)

    # 4) 撤权样例：有已批准授权才撤，撤过就跳过
    uid = client.user_id(ACCOUNTS["revokee"][0])
    if client.db_scalar(
        "SELECT COUNT(*) FROM asset_business_grant WHERE user_id=%s AND status='APPROVED'", (uid,)
    ):
        _revoke(client, uid)
        report["revoked"].append("revokee")

    # 5) 口令更新时间：RuoYi 的 /getInfo 用 pwd_update_date IS NULL 判「初始密码」，
    #    登录后会弹「安全提示」模态框，挡住页面所有点击（P7 Worker 第一次跑就死在这）。
    #    夹具账号是脚本建/重置的，不改这一列就永远弹窗；这里统一写一次，弹窗从根上不再出现。
    names = [item[0] for item in ACCOUNTS.values()]
    placeholders = ",".join(["%s"] * len(names))
    report["pwd_update_marked"] = client.db_exec(
        f"UPDATE sys_user SET pwd_update_date = NOW() WHERE user_name IN ({placeholders})", names)

    report["aliases"] = sorted(ACCOUNTS)
    report["aliases_total"] = len(ACCOUNTS)
    report["approved_grants"] = int(client.db_scalar(
        "SELECT COUNT(*) FROM asset_business_grant g JOIN sys_user u ON u.user_id=g.user_id "
        "WHERE u.user_name LIKE 'ai\\_are\\_%' AND g.status='APPROVED'") or 0)
    report["grants_total"] = int(client.db_scalar(
        "SELECT COUNT(*) FROM asset_business_grant g JOIN sys_user u ON u.user_id=g.user_id "
        "WHERE u.user_name LIKE 'ai\\_are\\_%'") or 0)
    report["users_in_db"] = int(client.db_scalar(
        "SELECT COUNT(*) FROM sys_user WHERE user_name LIKE 'ai\\_are\\_%'") or 0)
    return report


def repair_passwords(runtime_path: Path | None = None) -> dict:
    """只做「本地口令 ↔ 库内 BCrypt 对齐」，不动授权。

    保留这个入口是为了让老的 ``reset_fixture_passwords.py`` 仍然可用；
    正常流程不需要它——``prepare()`` 自己会对不上口令的账号做 resetPwd。
    """
    runtime = load_runtime(runtime_path)
    client = SutClient(runtime)
    raw = _read_runtime_file()
    repaired, missing = [], []
    for alias in sorted(raw.get("users") or {}):
        item = raw["users"][alias]
        username = item.get("username", "")
        if not username.startswith(FIXTURE_PREFIX):
            continue
        uid = client.db_scalar("SELECT user_id FROM sys_user WHERE user_name=%s", (username,))
        if uid is None:
            missing.append(alias)
            continue
        if _login_ok(client, alias):
            continue
        _apply_creds(client, {alias: {"username": username,
                                      "password": _reset_password(client, alias, int(uid))}})
        if not _login_ok(client, alias):
            raise SystemExit(f"别名 {alias} 重置口令后仍登录失败")
        repaired.append(alias)
    return {"repaired": repaired, "missing": missing}


# ------------------------------------------------------------------ 授权
def _grant_body(uid: int, scopes) -> dict:
    return {
        "userId": uid,
        "reason": f"{MARKER} P1 验收岗位授权",
        "basis": "P1 验收夹具：岗位能力与范围按 business-spec §3.2",
        "validFrom": "2026-01-01",
        "validTo": "2027-12-31",
        "roles": [
            {"roleKey": key, "scopeType": scope_type, "scopeId": scope_id}
            for key, scope_type, scope_id in scopes
        ],
    }


def _ensure_bootstrap_grant(client: SutClient, uid: int, scopes) -> bool:
    existing = client.db_scalar(
        "SELECT COUNT(*) FROM asset_business_grant WHERE user_id=%s AND status='APPROVED'", (uid,))
    if existing:
        print(f"[skip] 引导授权已存在 user_id={uid}")
        return False
    rows = client.db_read("SELECT COALESCE(MAX(grant_id),0) AS max_id FROM asset_business_grant")
    next_no = int(rows[0]["max_id"]) + 1
    client.db_exec(
        """INSERT INTO asset_business_grant
           (grant_code,user_id,reason,basis,source_type,status,applicant_user_id,approver_user_id,
            approved_at,valid_from,valid_to,version,create_by,create_time)
           VALUES (%s,%s,%s,%s,'MIGRATION','APPROVED',NULL,3,NOW(),'2026-01-01','2027-12-31',1,'fixture',NOW())""",
        (f"GRANT-FIX-{next_no}", uid, f"{MARKER} P1 引导授权",
         "P1 受控迁移引导：首批校级岗位，尚无合格审批人"))
    gid = client.db_scalar(
        "SELECT grant_id FROM asset_business_grant WHERE user_id=%s AND status='APPROVED'", (uid,))
    for key, scope_type, scope_id in scopes:
        client.db_exec(
            "INSERT INTO asset_business_grant_role (grant_id,role_key,scope_type,scope_id) VALUES (%s,%s,%s,%s)",
            (gid, key, scope_type, scope_id))
    print(f"[boot] 引导授权 user_id={uid} grant={gid}")
    return True


def _ensure_grant(client: SutClient, uid: int, scopes, applicant: str, approver: str) -> bool:
    existing = client.db_scalar(
        "SELECT COUNT(*) FROM asset_business_grant WHERE user_id=%s AND status='APPROVED'", (uid,))
    if existing:
        print(f"[skip] 授权已存在 user_id={uid}")
        return False
    status, body = client.api_as(applicant, "POST", "/asset/business-grant/apply",
                                 json_body=_grant_body(uid, scopes))
    if status != 200 or body.get("code") != 200:
        raise SystemExit(f"申请授权失败 uid={uid}: HTTP {status} {body.get('msg')}")
    gid = body["data"]["grantId"]
    status, body = client.api_as(approver, "POST", f"/asset/business-grant/{gid}/approve",
                                 json_body={"decision": "APPROVE", "comment": "P1 验收岗位",
                                            "version": 0, "idempotencyKey": f"p1-{gid}"})
    if status != 200 or body.get("code") != 200:
        raise SystemExit(f"批准授权失败 uid={uid}: HTTP {status} {body.get('msg')}")
    print(f"[grant] user_id={uid} grant={gid} -> APPROVED")
    return True


def _revoke(client: SutClient, uid: int) -> None:
    gid = client.db_scalar(
        "SELECT grant_id FROM asset_business_grant WHERE user_id=%s AND status='APPROVED'", (uid,))
    ver = client.db_scalar("SELECT version FROM asset_business_grant WHERE grant_id=%s", (gid,))
    status, body = client.api_as("schappr", "POST", f"/asset/business-grant/{gid}/revoke",
                                 json_body={"decision": "REVOKE", "comment": "P1 撤权样例",
                                            "version": ver, "idempotencyKey": f"p1-rev-{gid}"})
    if status != 200 or body.get("code") != 200:
        raise SystemExit(f"撤销授权失败 grant={gid}: HTTP {status} {body.get('msg')}")
    print(f"[revoke] grant={gid} -> REVOKED")


def main() -> int:
    report = prepare()
    print(json.dumps({k: v for k, v in report.items() if k != "aliases"},
                     ensure_ascii=False, indent=2))
    print(f"done: {report['aliases_total']} 个别名 / 已批准授权 {report['approved_grants']} 条")
    return 0


if __name__ == "__main__":
    sys.exit(main())

