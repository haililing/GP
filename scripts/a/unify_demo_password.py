"""A 演示口令统一：四个 A 库 ``sys_user`` + ``.local`` 凭据 + 平台 ``secret_config``。

**为什么不能只跑一条 UPDATE**

1. BCrypt 哈希本地算不出来（venv 里没有 ``bcrypt``）。借后端真实的
   ``PUT /system/user/resetPwd`` 生成一次，再把同一串复制到四个库：BCrypt 校验只看
   ``(hash, 明文)`` 对不对，同一明文 + 同一 salt 得到同一串，所以四库共用一份哈希
   就等价于「全部账号同一个口令」。
2. Worker 的 ``LOGIN`` 不读 ``.local``，它读平台库 ``secret_config``（AES-GCM 密文）。
   只改 A 库不改密文，现象是 pytest 全绿、界面手点也能进，但平台用例全红在登录。
3. Worker 租环境时会**整库恢复**：只改库不重建 ``snapshot_v1`` / ``variant_v1``，
   下一次任务就把口令恢复回旧的。快照重建与恢复走既有脚本
   （``bootstrap_env.py --all snapshot_v1``、``build_variant.py``），本脚本不碰。

**口令从哪儿来**：``.local/demo-password.json`` 的 ``password`` 字段，或 ``--password`` 传入；
代码里不写明文（凭据只落 ``.local`` 是硬约束）。口令只写进 ``.local`` 与平台密文，
不打印、不进日志、不进 Git。原哈希先备份到 ``.local/backup/unify-demo-password-*.json``，
要退回旧口令就以那份备份为准（备份里是 BCrypt 串，本身不能反推明文）。

用法：
    .venv\\Scripts\\python.exe scripts/a/unify_demo_password.py            # dry-run
    .venv\\Scripts\\python.exe scripts/a/unify_demo_password.py --apply
    .venv\\Scripts\\python.exe scripts/a/unify_demo_password.py --apply --password '<新口令>'
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from scripts.env.env_common import connect, flush_redis, load_config  # noqa: E402
from scripts.verify.sut_a_redesign.client import SutClient  # noqa: E402
from scripts.verify.sut_a_redesign.config import load_runtime  # noqa: E402

RUNTIME = ROOT / ".local" / "a-redesign-runtime.json"
LEGACY_CREDS = ROOT / ".local" / "ruoyi-domain-runtime" / "credentials.json"
BACKUP_DIR = ROOT / ".local" / "backup"
# 口令本身不写进代码（规则 3：凭据只落 .local）。这里只约定文件位置。
PASSWORD_FILE = ROOT / ".local" / "demo-password.json"

# source_db 必须在列表里：build_snapshot 从它 dump，快照里的口令就是它里面的那一份。
DBS = ["ry_asset_verify_20261122", "ry_asset_env_a", "ry_asset_env_b", "ry_asset_variant"]
# 拿它试 resetPwd 生成哈希：负例账号，演示时没人会用它的口令做别的事。
PROBE_NAMES = ("ai_are_revokee", "ai_are_noscope")


def _password_from_file() -> str | None:
    try:
        return json.loads(PASSWORD_FILE.read_text(encoding="utf-8")).get("password") or None
    except (OSError, ValueError):
        return None


def _say(msg: str) -> None:
    print(msg, flush=True)


def _accounts(config) -> list[dict]:
    conn = connect("ry_asset_env_a", config)
    try:
        with conn.cursor() as cur:
            cur.execute(
                "select user_id, user_name, left(password, 7) as algo from sys_user"
                " where del_flag='0' order by user_id"
            )
            return [{"user_id": r[0], "user_name": r[1], "algo": r[2]} for r in cur.fetchall()]
    finally:
        conn.close()


def _backup(config, rows: list[dict]) -> Path:
    """四库现有哈希落盘，出问题能逐行还原（BCrypt 串，不含明文）。"""
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    path = BACKUP_DIR / f"unify-demo-password-{stamp}.json"
    dump: dict[str, list[dict]] = {}
    for db in DBS:
        conn = connect(db, config)
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "select user_id, user_name, password, pwd_update_date from sys_user"
                    " where del_flag='0' order by user_id"
                )
                dump[db] = [
                    {"user_id": r[0], "user_name": r[1], "password": r[2],
                     "pwd_update_date": str(r[3]) if r[3] else None}
                    for r in cur.fetchall()
                ]
        finally:
            conn.close()
    path.write_text(json.dumps({"created_at": stamp, "databases": dump},
                               ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def _make_hash(client: SutClient, rows: list[dict], password: str) -> tuple[str, str]:
    """用后端 resetPwd 生成一份 BCrypt 串，并证明这个口令真能登录。

    返回 (账户名, 哈希)。哈希不打印。
    """
    target = next((r for r in rows if r["user_name"] in PROBE_NAMES), None) or next(
        r for r in rows if r["user_name"] != "admin"
    )
    client.login_as("admin")
    status, body = client.api_as(
        "admin", "PUT", "/system/user/resetPwd",
        json_body={"userId": target["user_id"], "password": password},
    )
    if status != 200 or body.get("code") != 200:
        raise SystemExit(f"resetPwd 失败：HTTP {status} {body.get('msg')}（admin 能登录吗？）")
    row = client.db_scalar("select password from sys_user where user_id=%s",
                           (target["user_id"],))
    if not row or not str(row).startswith("$2"):
        raise SystemExit("resetPwd 之后 sys_user.password 不是 BCrypt 串，中止")
    status, body = client.raw_post("/login", {"username": target["user_name"],
                                              "password": password})
    if body.get("code") != 200:
        raise SystemExit(f"新口令登录自检失败：{target['user_name']} -> code={body.get('code')}")
    return target["user_name"], str(row)


def _apply_dbs(config, password_hash: str) -> dict[str, int]:
    counts: dict[str, int] = {}
    for db in DBS:
        conn = connect(db, config)
        try:
            with conn.cursor() as cur:
                # pwd_update_date 必须写：RuoYi 前端拿它判断「是不是初始口令」，
                # 为空会在登录后弹「初始密码」模态框，挡住演示时所有点击（坑表第 ⑦ 条）。
                cur.execute(
                    "update sys_user set password=%s, pwd_update_date=now(),"
                    " update_by='unify-demo-password', update_time=now()"
                    " where del_flag='0'",
                    (password_hash,),
                )
                counts[db] = cur.rowcount
            conn.commit()
        finally:
            conn.close()
    return counts


def _apply_local(password: str) -> tuple[int, int]:
    raw = json.loads(RUNTIME.read_text(encoding="utf-8"))
    users = raw.setdefault("users", {})
    for item in users.values():
        item["password"] = password
    raw["unified_password"] = password
    raw["unified_password_at"] = datetime.now().isoformat(timespec="seconds")
    RUNTIME.write_text(json.dumps(raw, ensure_ascii=False, indent=2), encoding="utf-8")

    legacy = json.loads(LEGACY_CREDS.read_text(encoding="utf-8"))
    for item in legacy.values():
        item["password"] = password
    LEGACY_CREDS.write_text(json.dumps(legacy, ensure_ascii=False, indent=2), encoding="utf-8")
    return len(users), len(legacy)


def _apply_platform(password: str) -> int:
    """平台库 secret_config 里所有 *.password 重新加密。Worker 的 LOGIN 只认这里。"""
    from platform_app.factory import create_app
    from platform_app.models import SecretConfig, db
    from platform_app.security import encrypt_secret

    app = create_app()
    changed = 0
    with app.app_context():
        rows = db.session.execute(
            db.select(SecretConfig).where(SecretConfig.name.like("%.password"))
        ).scalars().all()
        for row in rows:
            row.ciphertext = encrypt_secret(row.project_id, row.name, password)
            changed += 1
        db.session.commit()
    return changed


def _verify_logins(client: SutClient, rows: list[dict], password: str) -> list[str]:
    bad: list[str] = []
    for row in rows:
        status, body = client.raw_post("/login", {"username": row["user_name"],
                                                  "password": password})
        if body.get("code") != 200:
            bad.append(f"{row['user_name']}(code={body.get('code')})")
    return bad


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--password", default=None,
                    help="不给就读 .local/demo-password.json 的 password 字段")
    ap.add_argument("--apply", action="store_true", help="不带就是 dry-run")
    ap.add_argument("--skip-platform", action="store_true", help="不改平台 secret_config")
    ap.add_argument("--skip-local", action="store_true", help="不改 .local 凭据文件")
    ap.add_argument("--keep-tokens", action="store_true", help="不清 Redis 登录态")
    args = ap.parse_args()

    password = args.password or _password_from_file()
    if not password:
        raise SystemExit(
            "缺口令：用 --password 传入，或先写 .local/demo-password.json "
            '（{"password": "..."}）。明文不落代码是硬约束。'
        )
    if len(password) > 20:
        raise SystemExit("RuoYi 登录体口令上限 20，超长会表现成「用户不存在/密码错误」")

    config = load_config()
    rows = _accounts(config)
    _say(f"accounts(env_a, del_flag=0) = {len(rows)}")
    algos = sorted({r["algo"] for r in rows})
    _say(f"password algorithms = {algos}")
    if any(not a.startswith("$2") for a in algos):
        _say("WARN: 存在非 BCrypt 口令列，脚本按原值覆盖")

    if not args.apply:
        conn = connect("ry_asset_env_a", config)
        with conn.cursor() as cur:
            cur.execute("select count(*) from sys_user where del_flag='0'")
            total = cur.fetchone()[0]
        conn.close()
        _say(f"dry-run: 将覆盖 {len(DBS)} 个库 × {total} 行；"
             f"字节长度上限按 RuoYi 20 字符核对 -> {len(password)}")
        _say("dry-run: 不改任何东西。加 --apply 才写。")
        return 0

    backup = _backup(config, rows)
    _say(f"backup -> {backup.relative_to(ROOT)}")

    client = SutClient(load_runtime())
    probe, pwd_hash = _make_hash(client, rows, password)
    _say(f"hash generated via resetPwd on {probe} (BCrypt, 不打印)")

    counts = _apply_dbs(config, pwd_hash)
    for db, n in counts.items():
        _say(f"  {db:28s} updated={n}")

    if args.skip_local:
        _say("local creds: skipped")
    else:
        users, legacy = _apply_local(password)
        _say(f"local creds: a-redesign-runtime users={users}, legacy={legacy}")

    if args.skip_platform:
        _say("platform secrets: skipped")
    else:
        n = _apply_platform(password)
        _say(f"platform secrets: re-encrypted={n}")

    if not args.keep_tokens:
        for index in (1, 2, 3):
            flush_redis(index, config)
        _say("redis login tokens flushed (db 1/2/3)")

    bad = _verify_logins(client, rows, password)
    _say(f"login verify: {len(rows) - len(bad)}/{len(rows)} ok")
    if bad:
        _say("FAILED: " + ", ".join(bad[:20]))
        return 1
    _say("next: bootstrap_env.py --all snapshot_v1（重建快照并恢复 env_a/env_b）")
    _say("      build_variant.py --base snapshot_v1 --db ry_asset_variant --code variant_v1")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
