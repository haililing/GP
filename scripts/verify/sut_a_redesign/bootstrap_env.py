# -*- coding: utf-8 -*-
"""一条幂等命令跑完「准备 → 提升 → 重建快照 → 恢复 → 自检」。

为什么需要它：夹具账号（``ai_are_*``）与它们的 ``asset_business_grant`` 以前只在
``ry_asset_env_a`` 里，快照来自 ``source_db``，于是 Worker 每跑完一次（归还环境整库恢复）
夹具就消失，回归从 34 passed 掉到一片红；补救办法是「先 reset 口令、再 prepare 跑两遍」。
现在把夹具并入快照基线，并且 prepare 单遍幂等，这条链子不再需要人工补救。

各步骤（都可单独跑，都可重复跑）：

    --prepare              建齐夹具账号 + 业务授权（真实 API，单遍幂等）
    --verify-logins        只验证 .local/a-redesign-runtime.json 里的口令能登录全部别名
    --promote              把 env_a 的夹具行提升进 source_db（同机跨库 INSERT..SELECT）
    --rebuild-snapshot C   用 source_db 重建快照 C，并把 env_a 灌成同一份数据
    --restore C            用快照 C 恢复 env_a
    --verify-restore       恢复后自检：登录 / 已批准授权数 / pytest 回归全绿
    --all C                上面六步按序跑一遍

判据与退出码：每一步打印 ``PASS``/``FAIL`` 与可判定的数字，任何一步失败即 exit 1。

用法示例：

    .venv\\Scripts\\python.exe scripts/verify/sut_a_redesign/bootstrap_env.py --prepare
    .venv\\Scripts\\python.exe scripts/verify/sut_a_redesign/bootstrap_env.py --all snapshot_v1

边界：只动 ``user_name LIKE 'ai\\_are\\_%'`` 的 ``sys_user``/``sys_user_role`` 与它们名下的
``asset_business_grant``/``_role``/``_event``；env_a 的业务数据（设备/借用/预约）不写进 source_db。
凭据只落 ``.local``，本脚本不打印口令与 token。
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))

from scripts.env.env_common import connect, load_config  # noqa: E402
from scripts.env.restore import restore as restore_env  # noqa: E402
from scripts.verify.sut_a_redesign.client import SutClient  # noqa: E402
from scripts.verify.sut_a_redesign.config import load_runtime  # noqa: E402
from scripts.verify.sut_a_redesign.prepare_accounts import (  # noqa: E402
    ACCOUNTS, FIXTURE_PREFIX, MARKER,
)

BASELINE = ROOT / ".local" / "aredesign" / "fixture-baseline.json"
EVIDENCE_DIR = ROOT / ".local" / "aredesign" / "evidence"
PYTEST_TARGET = "scripts/verify/sut_a_redesign"

FIXTURE_LIKE = "ai\\_are\\_%"

# 提升的表：顺序即依赖顺序（先账号，后授权，再授权明细）
PROMOTE_TABLES = [
    "sys_user",
    "sys_user_role",
    "asset_business_grant",
    "asset_business_grant_role",
    "asset_business_grant_event",
]

# P7 调拨审批人必须是「真的能登录」的既有演示账号（lab2/lab6 负责人），它们不是 ai_are_ 夹具行，
# promote 只搬夹具会让快照重建后口令回到 source_db 旧值 → 平台保存的凭据失效、Worker LOGIN 失败。
# 只同步这几行的口令/状态，不复制任何业务数据。
PROMOTE_LOGIN_USERS = ("lab_manager02", "lab_manager06")

FIXTURE_PREDICATE = {
    # 表 -> 该表里「属于夹具」的 SQL 谓词（用 {db} 占位另一个库）
    "sys_user": "user_name LIKE '{like}'",
    "sys_user_role": ("user_id IN (SELECT user_id FROM `{db}`.`sys_user` "
                      "WHERE user_name LIKE '{like}')"),
    "asset_business_grant": ("user_id IN (SELECT user_id FROM `{db}`.`sys_user` "
                             "WHERE user_name LIKE '{like}')"),
    "asset_business_grant_role": ("grant_id IN (SELECT grant_id FROM `{db}`.`asset_business_grant` g "
                                  "JOIN `{db}`.`sys_user` u ON u.user_id=g.user_id "
                                  "WHERE u.user_name LIKE '{like}')"),
    "asset_business_grant_event": ("grant_id IN (SELECT grant_id FROM `{db}`.`asset_business_grant` g "
                                   "JOIN `{db}`.`sys_user` u ON u.user_id=g.user_id "
                                   "WHERE u.user_name LIKE '{like}')"),
}


# ---------------------------------------------------------------- 通用小工具
def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _columns(conn, db: str, table: str) -> list[tuple[str, str]]:
    """列名 + 类型；用于确认两个库结构一致（提升前必须一致，否则列错位）。"""
    cur = conn.cursor()
    cur.execute(
        "SELECT column_name, column_type FROM information_schema.columns "
        "WHERE table_schema=%s AND table_name=%s ORDER BY ordinal_position", (db, table))
    cols = [(row[0], row[1]) for row in cur.fetchall()]
    cur.close()
    return cols


def _insertable(conn, db: str, table: str) -> list[str]:
    """可写入的列：生成列（如 asset_business_grant.active_user）不能出现在 INSERT 列表里。"""
    cur = conn.cursor()
    cur.execute(
        "SELECT column_name, extra, COALESCE(generation_expression, '') "
        "FROM information_schema.columns WHERE table_schema=%s AND table_name=%s "
        "ORDER BY ordinal_position", (db, table))
    names = []
    for name, extra, expr in cur.fetchall():
        if "GENERATED" in (extra or "").upper() or (expr or "").strip():
            continue
        names.append(name)
    cur.close()
    return names


def _predicate(table: str, db: str) -> str:
    return FIXTURE_PREDICATE[table].format(db=db, like=FIXTURE_LIKE)


def fixture_state(db: str, cfg) -> dict:
    """夹具状态的单一口径：别名集合 + 各项计数（供提升前后对比）。"""
    conn = connect(db, cfg)
    cur = conn.cursor()
    state: dict = {}
    cur.execute(f"SELECT user_name FROM sys_user WHERE user_name LIKE '{FIXTURE_LIKE}' "
                "ORDER BY user_name")
    state["aliases"] = [row[0] for row in cur.fetchall()]
    for table in PROMOTE_TABLES:
        cur.execute(f"SELECT COUNT(*) FROM `{table}` WHERE {_predicate(table, db)}")
        state[f"{table}_rows"] = int(cur.fetchone()[0])
    cur.execute(
        "SELECT COUNT(*) FROM asset_business_grant g JOIN sys_user u ON u.user_id=g.user_id "
        f"WHERE u.user_name LIKE '{FIXTURE_LIKE}' AND g.status='APPROVED'")
    state["approved_grants"] = int(cur.fetchone()[0])
    cur.execute("SELECT COUNT(*) FROM sys_user")
    state["sys_user_total"] = int(cur.fetchone()[0])
    cur.execute("SELECT COUNT(*) FROM asset_business_grant")
    state["grant_total"] = int(cur.fetchone()[0])
    cur.close()
    conn.close()
    return state


# ---------------------------------------------------------------- 各步骤
def step_prepare(cfg) -> tuple[bool, dict]:
    from scripts.verify.sut_a_redesign.prepare_accounts import prepare

    report = prepare()
    state = fixture_state(cfg["environments"]["env_a"]["db"], cfg)
    # 夹具表只记 ai_are_% 账号；P7 起 lab_manager02/06 是既有演示账号（调拨审批人），
    # 不进夹具表，但必须在 ACCOUNTS 里且能登录，所以按「前缀」拆开比对。
    fixture_usernames = sorted(a[0] for a in ACCOUNTS.values() if a[0].startswith("ai_are_"))
    ok = (report["aliases_total"] == len(ACCOUNTS)
          and state["aliases"] == fixture_usernames
          and state["approved_grants"] > 0)
    detail = {
        "created": report["created"],
        "existing": report["existing"],
        "passwords_repaired": report["passwords_repaired"],
        "roles_fixed": report["roles_fixed"],
        "grants_created": report["grants_created"],
        "bootstrap_created": report["bootstrap_created"],
        "revoked": report["revoked"],
        "aliases_total": len(state["aliases"]) + (len(ACCOUNTS) - len(fixture_usernames)),
        "fixture_aliases": len(state["aliases"]),
        "approved_grants": state["approved_grants"],
        "grants_total": state["asset_business_grant_rows"],
        "criterion": f"{len(ACCOUNTS)} 个别名齐全（{len(fixture_usernames)} 个 ai_are_ 夹具 + "
                     f"{len(ACCOUNTS) - len(fixture_usernames)} 个既有演示账号） + 已批准授权 > 0",
    }
    return ok, detail


def step_verify_logins(cfg, env: str) -> tuple[bool, dict]:
    client = SutClient(load_runtime())
    ok_aliases, failed = [], []
    for alias in sorted(ACCOUNTS):
        client.forget(alias)
        try:
            client.login_as(alias)
            ok_aliases.append(alias)
        except AssertionError:
            failed.append(alias)
    return not failed, {"login_ok": len(ok_aliases), "login_failed": failed,
                        "aliases": ok_aliases,
                        "criterion": "全部夹具别名能用 .local 口令登录"}


def _grant_id_collisions(conn, source: str, env_db: str) -> int:
    """夹具 grant_id 在 source_db 里是否被非夹具用户占用（有就是危险，必须停）。"""
    cur = conn.cursor()
    cur.execute(
        "SELECT COUNT(*) FROM `%s`.`asset_business_grant` "
        "WHERE grant_id IN (SELECT g.grant_id FROM `%s`.`asset_business_grant` g "
        "JOIN `%s`.`sys_user` u ON u.user_id=g.user_id WHERE u.user_name LIKE '%s') "
        "AND user_id NOT IN (SELECT user_id FROM `%s`.`sys_user` WHERE user_name LIKE '%s')"
        % (source, env_db, env_db, FIXTURE_LIKE, env_db, FIXTURE_LIKE))
    count = int(cur.fetchone()[0])
    cur.close()
    return count


def _delete_fixtures(conn, db: str) -> None:
    """按固定顺序删掉某库里的夹具行（明细 → 主表 → 角色 → 账号）。"""
    cur = conn.cursor()
    try:
        for table in reversed(PROMOTE_TABLES):
            cur.execute(f"DELETE FROM `{table}` WHERE {_predicate(table, db)}")
    finally:
        cur.close()


def step_purge_source(cfg, env: str) -> tuple[bool, dict]:
    """把 source_db 的夹具行清空，回到「基线不含夹具」的干净起点（只动 ai_are_%）。"""
    source = cfg["source_db"]
    conn = connect(source, cfg)
    try:
        before = fixture_state(source, cfg)
        conn.autocommit(False)
        try:
            _delete_fixtures(conn, source)
            conn.commit()
        except Exception:
            conn.rollback()
            raise
    finally:
        conn.close()
    after = fixture_state(source, cfg)
    ok = not after["aliases"] and after["asset_business_grant_rows"] == 0
    return ok, {"before": {k: before[k] for k in ("aliases", "approved_grants")},
                "after": {k: after[k] for k in ("aliases", "approved_grants")},
                "source_db": source,
                "criterion": "source_db 里 ai_are_% 账号与其授权已清空"}


def step_promote(cfg, env: str) -> tuple[bool, dict]:
    source = cfg["source_db"]
    env_db = cfg["environments"][env]["db"]
    conn = connect(source, cfg)
    try:
        for table in PROMOTE_TABLES:
            src_cols = _columns(conn, source, table)
            env_cols = _columns(conn, env_db, table)
            if src_cols != env_cols:
                return False, {"error": f"{table} 列不同：source={src_cols} env={env_cols}"}

        before = fixture_state(source, cfg)
        env_state = fixture_state(env_db, cfg)
        collisions = _grant_id_collisions(conn, source, env_db)
        if collisions:
            return False, {"error": f"夹具 grant_id 在 {source} 被非夹具用户占用 {collisions} 行，拒绝覆盖"}
        if not env_state["aliases"]:
            return False, {"error": f"{env_db} 里没有夹具账号，先跑 --prepare"}

        # 必须一个事务：DELETE 已提交、INSERT 失败会留下「半个夹具」，下次还得人工收拾
        conn.autocommit(False)
        cur = conn.cursor()
        try:
            cur.execute("SET FOREIGN_KEY_CHECKS=0")
            # 先删夹具旧行（顺序：明细 → 主表 → 角色 → 账号），再整块搬过来：幂等
            _delete_fixtures(conn, source)
            for table in PROMOTE_TABLES:
                cols = ", ".join(f"`{c}`" for c in _insertable(conn, source, table))
                cur.execute(
                    f"INSERT INTO `{table}` ({cols}) SELECT {cols} FROM `{env_db}`.`{table}` "
                    f"WHERE {_predicate(table, env_db)}")
            # 调拨审批人是既有演示账号（不是夹具行），promote 只搬夹具会漏掉它们；
            # 不把这行口令带进 source_db，快照重建后平台保存的凭据立刻失效。
            for username in PROMOTE_LOGIN_USERS:
                cur.execute(
                    f"UPDATE `{source}`.`sys_user` s JOIN `{env_db}`.`sys_user` e "
                    "ON e.user_name = s.user_name "
                    "SET s.password = e.password, s.pwd_update_date = e.pwd_update_date, "
                    "    s.status = e.status "
                    "WHERE s.user_name = %s", (username,))
            cur.execute("SET FOREIGN_KEY_CHECKS=1")
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            cur.close()
    finally:
        conn.close()

    after = fixture_state(source, cfg)
    env_state = fixture_state(env_db, cfg)
    same = all(after[key] == env_state[key] for key in
               ("aliases", "approved_grants", "grant_total",
                *[f"{t}_rows" for t in PROMOTE_TABLES]))
    baseline = {
        "created_at": _now(),
        "env": env,
        "env_db": env_db,
        "source_db": source,
        "aliases": env_state["aliases"],
        "approved_grants": env_state["approved_grants"],
        "counts": {key: env_state[key] for key in
                   ("approved_grants", "grant_total", *[f"{t}_rows" for t in PROMOTE_TABLES])},
        "marker": MARKER,
    }
    BASELINE.parent.mkdir(parents=True, exist_ok=True)
    BASELINE.write_text(json.dumps(baseline, ensure_ascii=False, indent=2), encoding="utf-8")
    detail = {
        "before": {k: before[k] for k in before if k in ("aliases", "approved_grants", "sys_user_total")},
        "after": {k: after[k] for k in after if k in ("aliases", "approved_grants", "sys_user_total")},
        "env": {k: env_state[k] for k in env_state if k != "aliases"},
        "counts_match": same,
        "baseline_file": str(BASELINE.relative_to(ROOT)),
        "criterion": "source_db 与 env_a 的夹具行数/已批准授权数一致（业务表未进 source_db）",
    }
    return same, detail


def _snapshot_row_exists(code: str) -> bool | None:
    """平台库里有没有这个快照行；平台库不可达返回 None（不阻塞）。"""
    try:
        cfg = json.loads((ROOT / ".local" / "config.json").read_text(encoding="utf-8"))
        m = re.match(r"mysql\+pymysql://([^:]+):([^@]+)@([^:]+):(\d+)/(\w+)",
                     cfg["database_url"])
        if not m:
            return None
        import pymysql

        user, pwd, host, port, db = m.groups()
        conn = pymysql.connect(host=host, port=int(port), user=user, password=pwd,
                               database=db, charset="utf8mb4", autocommit=True)
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT COUNT(*) FROM snapshot WHERE code=%s", (code,))
                return bool(cur.fetchone()[0])
        finally:
            conn.close()
    except Exception:  # noqa: BLE001 - 平台库不可达不该拦住快照重建
        return None


def _run(argv: list[str]) -> tuple[int, str]:
    proc = subprocess.run(argv, cwd=str(ROOT), capture_output=True)
    out = (proc.stdout or b"").decode("utf-8", "replace") + \
          (proc.stderr or b"").decode("utf-8", "replace")
    return proc.returncode, out


def step_rebuild_snapshot(cfg, env: str, code: str, with_uploads: str | None,
                          register_row: bool, seed_version: str = "",
                          profile: str | None = None) -> tuple[bool, dict]:
    argv = [sys.executable, "-B", "scripts/env/build_snapshot.py", "--code", code, "--env", env]
    if with_uploads:
        argv += ["--uploads", with_uploads]
    if seed_version:
        argv += ["--seed-version", seed_version]
    if profile:
        argv += ["--profile", profile]
    rc, out = _run(argv)
    tail = [line for line in out.strip().splitlines() if line.strip()][-4:]
    if rc != 0:
        return False, {"error": out.strip()[-800:], "commands": [argv], "exit": rc}

    registered = None
    if _snapshot_row_exists(code) or register_row:
        rc2, out2 = _run([sys.executable, "-B", "scripts/env/update_snapshot_row.py", "--code", code])
        registered = rc2 == 0
        if rc2 != 0:
            return False, {"error": out2.strip()[-800:], "exit": rc2,
                           "commands": [argv, ["scripts/env/update_snapshot_row.py", code]]}

    meta = json.loads((Path(cfg["snapshot_dir"]) / code / "meta.json").read_text(encoding="utf-8"))
    detail = {
        "commands": [argv],
        "fingerprint": meta["fingerprint"][:16],
        "schema_version": meta.get("schema_version"),
        "schema_fingerprint": (meta.get("schema_fingerprint") or "")[:16],
        "policy_fingerprint": (meta.get("policy_fingerprint") or "")[:16],
        "seed_version": meta.get("seed_version"),
        "profile": meta.get("profile"),
        "uploads": {k: v for k, v in (meta.get("uploads") or {}).items() if k != "manifest"},
        "row_counts": meta["row_counts"],
        "auto_increment": meta["auto_increment"],
        "registered_row": registered,
        "tail": tail,
        "criterion": "快照指纹与目标环境一致（build_snapshot 自己会校验结构+数据）",
    }
    return True, detail


def step_restore(cfg, env: str, code: str) -> tuple[bool, dict]:
    try:
        result = restore_env(env, code, verbose=False)
    except Exception as exc:  # noqa: BLE001 - SnapshotError 也要变成可判定的失败
        return False, {"error": f"{type(exc).__name__}: {exc}"}
    return bool(result.get("ok")), {
        "fingerprint": result["fingerprint"][:16],
        "schema_fingerprint": (result.get("schema_fingerprint") or "")[:16],
        "uploads": result.get("uploads"),
        # 环境探针：`marker=AREDESIGN-<env>` 写进目标库，Worker 的库断言靠它自证数据来源。
        # `table_missing=True` 只该出现在「迁移未应用到该库」，验收时要当依赖未满足看，
        # 不能因为恢复本身 ok 就当成"来源可证"。
        "env_probe": result.get("env_probe"),
        "preflight": result.get("preflight"),
        "total_ms": result["total_ms"],
        "snapshot": code,
        "criterion": ("restore 指纹/结构/上传清单三项一致（且在删除前通过兼容性预检）；"
                      "env_probe.seeded=True 才算环境来源可证"),
    }


def _pytest_summary(output: str) -> dict:
    summary = {"passed": 0, "failed": 0, "error": 0, "skipped": 0, "last_line": ""}
    lines = [line.strip() for line in output.splitlines() if line.strip()]
    for line in reversed(lines):
        if "passed" in line or "failed" in line or "error" in line:
            summary["last_line"] = line
            for key in ("passed", "failed", "error", "skipped"):
                m = re.search(rf"(\d+) {key}", line)
                if m:
                    summary[key] = int(m.group(1))
            break
    return summary


def step_verify_restore(cfg, env: str, run_pytest: bool,
                        pytest_ignore: list[str] | None = None,
                        pytest_paths: list[str] | None = None) -> tuple[bool, dict]:
    env_db = cfg["environments"][env]["db"]
    detail: dict = {}
    ok = True

    state = fixture_state(env_db, cfg)
    baseline = json.loads(BASELINE.read_text(encoding="utf-8")) if BASELINE.exists() else None
    detail["fixture"] = {"aliases": len(state["aliases"]), "approved_grants": state["approved_grants"],
                         "counts": {k: v for k, v in state.items() if k.endswith("_rows")}}
    if baseline:
        detail["baseline"] = {"aliases": len(baseline["aliases"]),
                              "approved_grants": baseline["approved_grants"]}
        same_aliases = state["aliases"] == baseline["aliases"]
        same_approved = state["approved_grants"] == baseline["approved_grants"]
        detail["aliases_match"] = same_aliases
        detail["approved_match"] = same_approved
        ok = ok and same_aliases and same_approved
    else:
        detail["baseline"] = None
        ok = ok and bool(state["aliases"]) and state["approved_grants"] > 0

    login_ok, login_detail = step_verify_logins(cfg, env)
    detail["logins"] = login_detail
    ok = ok and login_ok

    if run_pytest:
        targets = list(pytest_paths or [PYTEST_TARGET])
        argv = [sys.executable, "-m", "pytest", *targets, "-q"]
        for path in pytest_ignore or []:
            argv += ["--ignore", path]
        rc, out = _run(argv)
        summary = _pytest_summary(out)
        detail["pytest"] = {"commands": [argv], "exit": rc, **summary,
                            "targets": targets, "ignored": list(pytest_ignore or [])}
        log = EVIDENCE_DIR / "init-flow-logs" / f"pytest-{datetime.now():%Y%m%d-%H%M%S}.log"
        log.parent.mkdir(parents=True, exist_ok=True)
        log.write_text(out, encoding="utf-8")
        detail["pytest"]["log"] = str(log.relative_to(ROOT))
        ok = ok and rc == 0 and summary["failed"] == 0 and summary["error"] == 0
    detail["criterion"] = ("恢复后未跑任何补救脚本：登录全通 + 已批准授权数与提升时一致"
                           + (" + pytest 全绿" if run_pytest else ""))
    return ok, detail


# ---------------------------------------------------------------- 编排
def run_step(name: str, func, *args, steps: list) -> bool:
    print(f"\n=== {name} ===", flush=True)
    started = time.monotonic()
    try:
        ok, detail = func(*args)
    except SystemExit as exc:  # 子脚本用 SystemExit 报错
        ok, detail = False, {"error": str(exc)}
    except Exception as exc:  # noqa: BLE001
        ok, detail = False, {"error": f"{type(exc).__name__}: {exc}"}
    took = int((time.monotonic() - started) * 1000)
    print(f"[{'PASS' if ok else 'FAIL'}] {name} ({took} ms)", flush=True)
    print(json.dumps(detail, ensure_ascii=False, indent=2, default=str), flush=True)
    steps.append({"step": name, "ok": bool(ok), "ms": took, "detail": detail})
    return bool(ok)


def write_evidence(path: Path | None, meta: dict, steps: list, ok: bool) -> Path:
    target = path or EVIDENCE_DIR / f"init-flow-{datetime.now():%Y%m%d-%H%M%S}.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "kind": "init-flow",
        "generated_at": _now(),
        "ok": ok,
        "meta": meta,
        "steps": steps,
    }
    target.write_text(json.dumps(payload, ensure_ascii=False, indent=2, default=str),
                      encoding="utf-8")
    print(f"\n证据：{target}", flush=True)
    return target


def main() -> int:
    global BASELINE
    ap = argparse.ArgumentParser(description="夹具基线化 + 快照恢复一条链（幂等）")
    ap.add_argument("--env", default="env_a")
    ap.add_argument("--source", default=None, help="默认取 .local/env.json 的 source_db")
    ap.add_argument("--prepare", action="store_true", help="建齐夹具账号与授权")
    ap.add_argument("--verify-logins", action="store_true", help="只验证别名能登录")
    ap.add_argument("--promote", action="store_true", help="夹具行提升进 source_db")
    ap.add_argument("--purge-fixtures", action="store_true",
                    help="清空 source_db 里的 ai_are_%% 夹具行（回到「基线不含夹具」的起点）")
    ap.add_argument("--rebuild-snapshot", metavar="CODE", help="用 source_db 重建快照 CODE")
    ap.add_argument("--restore", metavar="CODE", help="用快照 CODE 恢复环境")
    ap.add_argument("--verify-restore", action="store_true", help="恢复后自检（含 pytest）")
    ap.add_argument("--all", metavar="CODE", help="prepare→promote→rebuild→restore→verify")
    ap.add_argument("--with-uploads", default=None, help="重建快照时把该上传目录带进快照")
    ap.add_argument("--seed-version", default="", help="写入快照 meta 的种子/演示数据版本")
    ap.add_argument("--profile", default=None, help="快照适用 profile（默认取环境 code）")
    ap.add_argument("--register-row", action="store_true",
                    help="即使平台里没有该快照行也写入/更新（临时快照码不要开）")
    ap.add_argument("--no-pytest", action="store_true", help="自检跳过 pytest")
    ap.add_argument("--pytest-ignore", action="append", default=[], metavar="PATH",
                    help="自检 pytest 跳过的文件（可重复；用于已知等待后续迁移的用例）")
    ap.add_argument("--pytest-path", action="append", default=[], metavar="PATH",
                    help="自检 pytest 只跑这些文件（可重复；默认整目录）")
    ap.add_argument("--gap", action="append", default=[], metavar="TEXT",
                    help="写进证据的已知缺口说明（可重复，不含凭据）")
    ap.add_argument("--evidence", default=None, help="证据 JSON 路径（默认自动命名）")
    ap.add_argument("--baseline", default=None, help="夹具基线文件（默认 .local/aredesign/fixture-baseline.json）")
    args = ap.parse_args()

    # Windows 控制台默认 GBK：证据里出现非 GBK 字符（库里残留的乱码名称等）会把
    # print 变成 UnicodeEncodeError，让一个已经 PASS 的步骤以 exit 1 结束、误导验收。
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")

    global BASELINE
    if args.promote or args.all:
        if args.baseline:
            BASELINE = Path(args.baseline)

    cfg = load_config()
    if args.source:
        cfg = dict(cfg, source_db=args.source)
    run_pytest = not args.no_pytest

    steps: list[dict] = []
    if not any([args.prepare, args.verify_logins, args.promote, args.purge_fixtures,
                args.rebuild_snapshot, args.restore, args.verify_restore, args.all]):
        ap.print_help()
        return 2

    ok = True
    if args.all:
        sequence = [
            ("prepare", step_prepare, (cfg,)),
            ("verify-logins", step_verify_logins, (cfg, args.env)),
            ("promote", step_promote, (cfg, args.env)),
            ("rebuild-snapshot", step_rebuild_snapshot,
             (cfg, args.env, args.all, args.with_uploads, args.register_row,
              args.seed_version, args.profile)),
            ("restore", step_restore, (cfg, args.env, args.all)),
            ("verify-restore", step_verify_restore, (cfg, args.env, run_pytest,
                                                     args.pytest_ignore, args.pytest_path)),
        ]
        for name, func, fargs in sequence:
            ok = run_step(name, func, *fargs, steps=steps) and ok
            if not ok:
                print(f"\n提前停止：{name} 失败，后面的步骤不再执行"
                      "（避免用半成品基线和快照去恢复环境）", flush=True)
                break
    else:
        if args.prepare:
            ok = run_step("prepare", step_prepare, cfg, steps=steps) and ok
        if args.verify_logins:
            ok = run_step("verify-logins", step_verify_logins, cfg, args.env, steps=steps) and ok
        if args.promote:
            ok = run_step("promote", step_promote, cfg, args.env, steps=steps) and ok
        if args.purge_fixtures:
            ok = run_step("purge-fixtures", step_purge_source, cfg, args.env, steps=steps) and ok
        if args.rebuild_snapshot:
            ok = run_step("rebuild-snapshot", step_rebuild_snapshot, cfg, args.env,
                          args.rebuild_snapshot, args.with_uploads, args.register_row,
                          args.seed_version, args.profile, steps=steps) and ok
        if args.restore:
            ok = run_step("restore", step_restore, cfg, args.env, args.restore, steps=steps) and ok
        if args.verify_restore:
            ok = run_step("verify-restore", step_verify_restore, cfg, args.env,
                          run_pytest, args.pytest_ignore, args.pytest_path, steps=steps) and ok

    meta = {
        "env": args.env,
        "env_db": cfg["environments"][args.env]["db"],
        "source_db": cfg["source_db"],
        "snapshot": args.all or args.rebuild_snapshot or args.restore,
        "seed_version": args.seed_version,
        "profile": args.profile or args.env,
        "marker": MARKER,
        "fixture_prefix": FIXTURE_PREFIX,
        "baseline_file": str(BASELINE.relative_to(ROOT)),
        "known_gaps": args.gap,
    }
    write_evidence(Path(args.evidence) if args.evidence else None, meta, steps, ok)
    print(f"\n总体：{'PASS' if ok else 'FAIL'}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
