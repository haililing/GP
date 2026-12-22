"""P12 验收：平台 Worker 数据源绑定「按租用环境」——同一条真实写用例在三个环境各跑一次。

要证明的事（契约 §8 + 任务书 B 段）：

1. 步骤证据里的 ``database()`` = 本次租用环境的 ``db_name``，``asset_env_probe.marker``
   = ``AREDESIGN-<ENV_CODE>`` —— 也就是说 Worker 连的是**当前环境**的库，不是固定 env_a；
2. 终局业务状态正确，``clean`` 之后目标库里没有本轮 ``run_key`` 的残留；
3. 另外两个库**没有**本轮标记行 —— 写入与清理都只作用于目标库；
4. 任务租约恢复/释放成功（``restore_ms`` / ``released_at`` / 快照指纹）。

**必须单独运行**：本文件会租用环境并在结束时整库恢复；与其它验收 pytest 同会话并跑会
把 env_a 的夹具清空。全量回归统一加 `--ignore=scripts/verify/sut_a_redesign/test_p12_env_binding.py`。

**release 与任务完成不是同一时刻**：任何「恢复后查库」的断言都必须先 `wait_released()`，
拿到 `released_at + restore_ms>0 + result=OK` 的租约证据后再查。

运行方式（必须先由 Lead 排程，Worker 串行、环境池空闲）：

    .venv\\Scripts\\python.exe -m pytest scripts/verify/sut_a_redesign/test_p12_env_binding.py -q -k env_a
    ... -k env_b ; ... -k env_variant

实现说明：
- 「代表性用例」= ``scripts/seed/create_worker_cases_a19.py`` 里的跨院页面闭环
  （真实业务写 + ``PICK_DATA`` + ``ASSERT_DB``），用例由构建器建，本文件只**选**它；
- 平台若尚未提供「按环境执行」入口（PF-DB 未完成），本文件按契约**失败**并给出缺什么，
  不静默跳过、不改成「随便挑一个环境跑」；
- 不直接写平台库造任务：任务只经 ``POST /tasks`` + ``POST /tasks/{id}/submit`` 产生；
  平台库与三个环境库只做**只读**查询（证据与残留核对）。
"""

from __future__ import annotations

import importlib.util
import json
import os
import time
from pathlib import Path
from urllib.parse import unquote, urlsplit

import pymysql
import pytest
import requests

ROOT = Path(__file__).resolve().parents[3]
LOCAL = ROOT / ".local"
PLATFORM = "http://127.0.0.1:5100/api/v1"
PROJECT_ID = 17
EVIDENCE = LOCAL / "aredesign" / "evidence"

ENV_CODES = ("env_a", "env_b", "env_variant")
POLL_TIMEOUT_S = int(os.environ.get("A19_BIND_TIMEOUT", "1800"))

pytestmark = pytest.mark.p12


# ---------------------------------------------------------------- 构建器里的用例名
def _builder_module():
    spec = importlib.util.spec_from_file_location(
        "a19_worker_cases", ROOT / "scripts" / "seed" / "create_worker_cases_a19.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# ---------------------------------------------------------------- 平台 / 数据库
@pytest.fixture(scope="session")
def platform() -> requests.Session:
    creds = json.loads((LOCAL / "credentials.json").read_text(encoding="utf-8"))["tester"]
    session = requests.Session()
    resp = session.post(f"{PLATFORM}/auth/login",
                        json={"username": creds["username"], "password": creds["password"]},
                        timeout=20)
    assert resp.status_code == 200, f"平台登录失败：HTTP {resp.status_code}"
    session.headers["Authorization"] = f"Bearer {resp.json()['data']['access_token']}"
    return session


def call(platform: requests.Session, method: str, path: str, **kwargs):
    resp = platform.request(method, PLATFORM + path, timeout=180, **kwargs)
    body = resp.json() if resp.content else {}
    if resp.status_code >= 400:
        raise AssertionError(f"{method} {path} -> HTTP {resp.status_code} "
                             f"{json.dumps(body, ensure_ascii=False)[:600]}")
    return body.get("data", body)


def env_config() -> dict:
    return json.loads((LOCAL / "env.json").read_text(encoding="utf-8"))


def env_rows(platform: requests.Session) -> dict[str, dict]:
    data = call(platform, "GET", "/environments")
    return {row["code"]: row for row in (data.get("items") or [])}


def platform_db():
    cfg = json.loads((LOCAL / "config.json").read_text(encoding="utf-8"))
    url = urlsplit(cfg["database_url"])
    user, pwd = unquote(url.username), unquote(url.password)
    host, port = url.hostname, url.port or 3306
    return pymysql.connect(host=host, port=int(port), user=user, password=pwd,
                           database=url.path.lstrip("/").split("?")[0], charset="utf8mb4",
                           cursorclass=pymysql.cursors.DictCursor, autocommit=True)


def env_db(env_code: str):
    """直连被测环境库（只读/确定性清理核对用）。凭据只在进程内，不打印。"""
    cfg = env_config()
    mysql = cfg["mysql"]
    name = cfg["environments"][env_code]["db"]
    return pymysql.connect(host=mysql["host"], port=int(mysql["port"]),
                           user=mysql["env_user"], password=mysql["env_password"],
                           database=name, charset="utf8mb4",
                           cursorclass=pymysql.cursors.DictCursor, autocommit=True)


def env_scalar(env_code: str, sql: str, params: tuple | list | None = None) -> int:
    conn = env_db(env_code)
    try:
        with conn.cursor() as cur:
            cur.execute(sql, params)
            row = cur.fetchone()
            return int(next(iter(row.values())) or 0) if row else 0
    finally:
        conn.close()


def env_exec(env_code: str, sql: str, params: tuple | list | None = None) -> int:
    """清理目标库里的本轮标记行（与 clean_worker_a19.py 同一套谓词）。"""
    conn = env_db(env_code)
    try:
        with conn.cursor() as cur:
            return cur.execute(sql, params)
    finally:
        conn.close()


# ---------------------------------------------------------------- 用例与任务
def find_case(platform: requests.Session, name: str) -> dict:
    items = call(platform, "GET", f"/test-cases?project_id={PROJECT_ID}&page_size=100").get("items") or []
    found = next((item for item in items if item.get("name") == name), None)
    assert found, (
        f"平台上没有代表性用例「{name}」。先跑 "
        "`python scripts/seed/create_worker_cases_a19.py --no-submit` 建用例与元素。")
    return found


def case_steps(platform: requests.Session, case_id: int) -> list[dict]:
    return call(platform, "GET", f"/test-cases/{case_id}/steps").get("steps") or []


def assert_case_is_representative(platform: requests.Session, case: dict) -> dict:
    steps = case_steps(platform, int(case["id"]))
    codes = [step["keyword_code"] for step in steps]
    assert case.get("mutates") is True, f"代表性用例必须声明 mutates=True：{case.get('name')}"
    assert "PICK_DATA" in codes, "代表性用例缺少 PICK_DATA"
    assert "ASSERT_DB" in codes, "代表性用例缺少 ASSERT_DB"
    ui = sum(1 for code in codes if code in ("CLICK", "INPUT", "OPEN", "SELECT", "SCOPE"))
    assert ui >= 6, f"代表性用例应是页面闭环，实际界面动作只有 {ui} 步"
    db_steps = [s for s in steps if s["keyword_code"] == "ASSERT_DB"]
    assert any("asset_env_probe" in (s.get("params") or {}).get("sql", "") for s in db_steps), \
        "代表性用例至少要有一条断言 asset_env_probe.marker 的 ASSERT_DB"
    return {"caseId": int(case["id"]), "caseName": case["name"], "steps": len(steps),
            "keywords": {code: codes.count(code) for code in sorted(set(codes))},
            "uiSteps": ui, "assertDb": len(db_steps)}


def create_task(platform: requests.Session, case_id: int, env_code: str) -> dict:
    idem = f"p12-bind-{env_code}-{int(time.time())}"
    task = call(platform, "POST", "/tasks", json={
        "project_id": PROJECT_ID, "case_ids": [case_id], "repeat": 1,
        "environment_code": env_code,
    }, headers={"Idempotency-Key": idem})
    if not any(key in task for key in ("environment_code", "environment", "env_code")):
        pytest.fail(
            "PF-DB 未提供按环境执行入口：POST /tasks 没有回显 environment_code。"
            f"响应字段={sorted(task.keys())}。按契约 §8，平台必须在租用环境后把 "
            "runtime_env/db_name 绑定到本次任务；在此之前三环境绑定无法验收。")
    return task


def poll_task(platform: requests.Session, task_id: int) -> dict:
    deadline = time.time() + POLL_TIMEOUT_S
    last: dict = {}
    while time.time() < deadline:
        last = call(platform, "GET", f"/tasks/{task_id}")
        status = str(last.get("status") or "").upper()
        if status in ("PASSED", "FAILED", "ERROR", "CANCELLED", "COMPLETED"):
            return last
        time.sleep(5)
    pytest.fail(f"任务 {task_id} 在 {POLL_TIMEOUT_S}s 内没有终态（最后 {last.get('status')}）")


def task_results(platform: requests.Session, task_id: int) -> dict:
    return call(platform, "GET", f"/tasks/{task_id}/results")


def mark_of_task(task_id: int) -> str | None:
    conn = platform_db()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT snapshot FROM task_case WHERE task_id=%s ORDER BY case_no LIMIT 1",
                        (task_id,))
            row = cur.fetchone()
    finally:
        conn.close()
    if not row:
        return None
    raw = row["snapshot"]
    text = raw if isinstance(raw, str) else json.dumps(raw, ensure_ascii=False)
    return _mark_in_text(text)


MARK_PATTERN = r"AI_AUTO_TEST_AREDESIGN_[A-Z0-9_]*[0-9A-F]{6}"


def _mark_in_text(text: str) -> str | None:
    import re

    # 资产编码模板是 `assetCode = MARK + "_XD" + ${CASE_RUN_ID}`：快照里可能还留着占位符，
    # 也可能已经被运行期 runKey 替换。MARK_PATTERN 的 `[A-Z0-9_]*[0-9A-F]{6}` 会把 `_XD` 连同
    # runKey 的前几位一起吞进来（2026-12-10 env_variant 踩到 `..._971387_XD17851` 与
    # 用例侧 `..._971387` 不相等）。所以先把占位符抹掉，再剥掉任意长度的 `_XD<hex>` 后缀，
    # 最后取最长匹配——标识的比较对象是「用例标识」，不是「资产编码」。
    text = text.replace("${CASE_RUN_ID}", "")
    matches = re.findall(MARK_PATTERN, text)
    if not matches:
        return None
    cleaned = [re.sub(r"_XD[0-9A-Fa-f]*$", "", item) for item in matches]
    return max(cleaned, key=len)


def lease_of_task(task_id: int) -> dict:
    conn = platform_db()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT l.id, l.purpose, l.result, l.restore_ms, l.started_at, l.ready_at, "
                "       l.released_at, l.fingerprint, e.code, e.db_name "
                "  FROM environment_lease l JOIN environment e ON e.id = l.environment_id "
                " WHERE l.task_id=%s ORDER BY l.id DESC LIMIT 1", (task_id,))
            row = cur.fetchone()
    finally:
        conn.close()
    assert row, f"任务 {task_id} 没有环境租约记录：Worker 没有租用环境就跑完了？"
    return row


# ---------------------------------------------------------------- 证据解析
def step_rows(results: dict) -> list[dict]:
    return [step for case in (results.get("cases") or []) for step in (case.get("steps") or [])]


def env_probe_rows(results: dict) -> list[dict]:
    rows: list[dict] = []
    for step in step_rows(results):
        evidence = step.get("evidence") or {}
        db = evidence.get("db") or {}
        for row in (db.get("rows") or []):
            if isinstance(row, dict) and ("marker" in row or "database()" in row):
                rows.append(dict(row, **{"stepNo": step.get("step_no")}))
    return rows


def wait_released(task_id: int, timeout_s: int = 180) -> dict:
    """等租约真正写完 released_at/restore_ms（任务 COMPLETED 只是业务侧收尾）。"""
    deadline = time.time() + timeout_s
    lease: dict = {}
    while time.time() < deadline:
        lease = lease_of_task(task_id)
        if lease.get("released_at") and int(lease.get("restore_ms") or 0) > 0 \
                and lease.get("result") == "OK":
            return lease
        time.sleep(2)
    return lease


def terminal_loan_rows(results: dict) -> list[dict]:
    """运行期 ASSERT_DB 证据里出现过的业务终局行（release 会整库恢复，事后查库必为空）。"""
    rows: list[dict] = []
    for step in step_rows(results):
        db = (step.get("evidence") or {}).get("db") or {}
        for row in (db.get("rows") or []):
            if isinstance(row, dict) and row.get("loan_status"):
                rows.append(dict(row, **{"stepNo": step.get("step_no"),
                                         "database": db.get("database"),
                                         "envCode": db.get("env_code")}))
    return rows


def db_names_in_evidence(results: dict) -> set[str]:
    names: set[str] = set()
    for step in step_rows(results):
        db = (step.get("evidence") or {}).get("db") or {}
        for row in (db.get("rows") or []):
            if isinstance(row, dict):
                for key in ("database()", "database", "db", "DB"):
                    if row.get(key):
                        names.add(str(row[key]))
    return names


# ---------------------------------------------------------------- 清理（与 clean_worker_a19.py 同谓词）
def cleanup_mark(env_code: str, mark: str) -> dict:
    like = mark + "%"
    counts: dict[str, int] = {}
    steps = [
        ("approval_event",
         "DELETE FROM asset_approval_event WHERE instance_id IN (SELECT instance_id "
         "FROM asset_approval_instance WHERE business_type='LOAN' AND business_id IN "
         "(SELECT loan_id FROM asset_loan WHERE purpose LIKE %s))", (like,)),
        ("approval_task",
         "DELETE FROM asset_approval_task WHERE instance_id IN (SELECT instance_id "
         "FROM asset_approval_instance WHERE business_type='LOAN' AND business_id IN "
         "(SELECT loan_id FROM asset_loan WHERE purpose LIKE %s))", (like,)),
        ("approval_instance",
         "DELETE FROM asset_approval_instance WHERE business_type='LOAN' AND business_id IN "
         "(SELECT loan_id FROM asset_loan WHERE purpose LIKE %s)", (like,)),
        ("use_event",
         "DELETE FROM asset_use_event WHERE biz_type='LOAN' AND biz_id IN "
         "(SELECT loan_id FROM asset_loan WHERE purpose LIKE %s)", (like,)),
        ("extension", "DELETE FROM asset_loan_extension WHERE loan_id IN "
                      "(SELECT loan_id FROM asset_loan WHERE purpose LIKE %s)", (like,)),
        ("inspection", "DELETE FROM asset_loan_return_inspection WHERE loan_id IN "
                       "(SELECT loan_id FROM asset_loan WHERE purpose LIKE %s)", (like,)),
        ("handover", "DELETE FROM asset_loan_handover WHERE loan_id IN "
                     "(SELECT loan_id FROM asset_loan WHERE purpose LIKE %s)", (like,)),
        ("loan", "DELETE FROM asset_loan WHERE purpose LIKE %s", (like,)),
        ("occupancy", "DELETE FROM asset_device_occupancy WHERE device_id IN "
                      "(SELECT device_id FROM asset_device WHERE asset_code LIKE %s)", (like,)),
        ("device_document", "DELETE FROM asset_device_document WHERE device_id IN "
                            "(SELECT device_id FROM asset_device WHERE asset_code LIKE %s)", (like,)),
        ("device", "DELETE FROM asset_device WHERE asset_code LIKE %s", (like,)),
        ("receipt", "DELETE FROM asset_command_receipt WHERE idempotency_key LIKE %s",
         ("%" + mark + "%",)),
    ]
    for label, sql, params in steps:
        try:
            counts[label] = env_exec(env_code, sql, params)
        except Exception as error:  # noqa: BLE001 - 缺表/缺列要记录，不能中断清理
            counts[label] = -1
            counts.setdefault("errors", [])  # type: ignore[assignment]
            counts["errors"].append(f"{label}: {error}")  # type: ignore[attr-defined]
    return counts


def leftover(env_code: str, mark: str) -> dict:
    like = mark + "%"
    return {
        "loan": env_scalar(env_code, "SELECT COUNT(*) FROM asset_loan WHERE purpose LIKE %s", (like,)),
        "device": env_scalar(env_code,
                             "SELECT COUNT(*) FROM asset_device WHERE asset_code LIKE %s", (like,)),
        "occupancy": env_scalar(
            env_code,
            "SELECT COUNT(*) FROM asset_device_occupancy WHERE device_id IN "
            "(SELECT device_id FROM asset_device WHERE asset_code LIKE %s)", (like,)),
    }


# ---------------------------------------------------------------- 主验收
@pytest.mark.parametrize("env_code", ENV_CODES)
def test_worker_business_run_binds_target_env(env_code: str, platform: requests.Session,
                                              run_key: str) -> None:
    cfg = env_config()
    expected_db = cfg["environments"][env_code]["db"]
    rows = env_rows(platform)
    row = rows.get(env_code)
    assert row, f"环境池里没有 {env_code}：{sorted(rows)}"
    assert row.get("db_name") == expected_db, \
        f"{env_code} 在平台登记为 {row.get('db_name')}，与 .local/env.json 的 {expected_db} 不一致"
    assert row.get("status") == "FREE" and not row.get("open_lease"), \
        f"{env_code} 不是空闲状态（status={row.get('status')} open_lease={row.get('open_lease')}）：先等 Worker 结束再跑"

    built = _builder_module()
    case = find_case(platform, built.CASE_CROSS)
    representative = assert_case_is_representative(platform, case)
    mark = _mark_in_text(json.dumps(case_steps(platform, int(case["id"])), ensure_ascii=False))
    assert mark, f"代表性用例的步骤里没有 AI_AUTO_TEST_AREDESIGN 标识：{representative}"
    assert mark.startswith(built.MARK_PREFIX), f"用例标识 {mark} 不是 {built.MARK_PREFIX} 前缀"
    representative["mark"] = mark

    others = [code for code in ENV_CODES if code != env_code]
    # 前置：另外两个库在跑之前就必须干净，否则「只写目标库」无从证明
    before_others = {code: leftover(code, mark) for code in others}
    for code, state in before_others.items():
        assert not any(state.values()), f"跑之前 {code} 就有本轮标记行：{state}"

    task = create_task(platform, int(case["id"]), env_code)
    task_id = int(task["id"])
    call(platform, "POST", f"/tasks/{task_id}/submit", json={})
    snapshot_mark = mark_of_task(task_id)
    assert snapshot_mark == mark, f"冻结快照里的标识 {snapshot_mark} 与用例 {mark} 不一致"
    final = poll_task(platform, task_id)
    results = task_results(platform, task_id)

    EVIDENCE.mkdir(parents=True, exist_ok=True)
    evidence_path = EVIDENCE / f"p12-env-binding-{env_code}-task{task_id}-{run_key}.json"
    evidence_path.write_text(json.dumps({
        "env": env_code, "expectedDb": expected_db, "mark": mark, "task": final,
        "lease": lease_of_task(task_id), "representative": representative,
        "results": results,
    }, ensure_ascii=False, indent=2, default=str), encoding="utf-8")

    assert str(final.get("status")).upper() in ("PASSED", "COMPLETED"), \
        f"{env_code} 上任务没有通过：{final.get('status')} {final.get('message')}（证据 {evidence_path}）"
    cases = results.get("cases") or []
    assert cases and all(str(c.get("status")) == "PASS" for c in cases), \
        f"用例不是全 PASS：{[(c.get('case_no'), c.get('status'), c.get('message')) for c in cases]}"

    probes = env_probe_rows(results)
    assert probes, "步骤证据里没有 asset_env_probe 行：环境探针没有执行"
    for probe in probes:
        assert probe.get("marker") == f"AREDESIGN-{env_code.upper()}", \
            f"探针 marker 不是当前环境：{probe}"
    names = db_names_in_evidence(results)
    assert names, "步骤证据的 DB 行里没有 database() 字段：无法证明连的是哪个库"
    assert names <= {expected_db}, f"证据里出现了非目标库：{sorted(names)}（期望 {expected_db}）"

    # release 时平台会把环境整库恢复，所以「目标库有本轮业务行」只能看运行期证据：
    # 每条 ASSERT_DB 的 evidence.db.database/env_code + rows 都来自租到的那台环境。
    terminal = terminal_loan_rows(results)
    returned = [row for row in terminal if row.get("loan_status") == "RETURNED"]
    assert returned, f"运行期证据里没有 RETURNED 的借用行（写入没落到 {env_code}）：{terminal[:3]}"
    assert any(row.get("borrow_scope") == "INTERNAL_CROSS_COLLEGE" for row in returned), \
        f"运行期终局行不是跨院借用：{[r.get('borrow_scope') for r in returned]}"
    for row in terminal:
        assert row.get("database") in (None, expected_db), \
            f"业务行来自非目标库：{row.get('database')}（期望 {expected_db}）"
        assert row.get("envCode") in (None, env_code), \
            f"业务行环境码不是 {env_code}：{row.get('envCode')}"
    # 任务 COMPLETED 与「环境释放完成」不是同一时刻：release 在任务收尾后异步恢复整库。
    # **必须先 wait_released 再查库**：否则 leftover 会在恢复完成前看到运行期 mark 行
    # （env_a/env_variant 就这么误报过，env_b 只是恰好恢复得快）。
    lease = wait_released(task_id)
    assert lease.get("code") == env_code, f"租约环境是 {lease.get('code')}，不是 {env_code}"
    assert lease.get("db_name") == expected_db, f"租约 db_name={lease.get('db_name')}"
    assert lease.get("result") == "OK", f"租约恢复结果不是 OK：{lease}"
    assert int(lease.get("restore_ms") or 0) > 0, f"租约没有记录恢复耗时：{lease}"
    assert lease.get("released_at"), f"租约没有释放：{lease}"
    assert lease.get("fingerprint"), f"租约没有快照指纹：{lease}"

    # 此时恢复已完成（有租约证据），再验证目标库回到 baseline：无该 mark 行。
    state = leftover(env_code, mark)
    assert not any(state.values()), f"释放后目标库仍有本轮残留（恢复没生效？）：{state}"

    for code, state_before in before_others.items():
        assert leftover(code, mark) == state_before, \
            f"任务只该写 {env_code}，但 {code} 出现了本轮标记行：{leftover(code, mark)}"

    cleanup = cleanup_mark(env_code, mark)
    assert not cleanup.get("errors"), f"清理目标库失败：{cleanup.get('errors')}"
    after = leftover(env_code, mark)
    assert not any(after.values()), f"清理后目标库仍有残留：{after}"
    for code in others:
        assert not any(leftover(code, mark).values()), f"{code} 不应被清理动作写入/残留"

    evidence_path.write_text(json.dumps({
        "env": env_code, "expectedDb": expected_db, "mark": mark, "taskId": task_id,
        "finalStatus": final.get("status"), "representative": representative,
        "probes": probes, "databases": sorted(names), "lease": lease,
        "terminalLoanRows": terminal, "cleanup": cleanup, "leftoverAfter": after,
    }, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
