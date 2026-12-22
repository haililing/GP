"""清空平台业务数据：用例 / 步骤 / 任务 / 结果 / 证据 / 缺陷 / 质量 / 项目 / 页面 / 元素。

保留的是**平台底座**——没有它们平台连登录和租环境都做不到：
`role` / `user` / `keyword` / `platform_execution_config` / `snapshot` / `environment` /
`worker_status` / `alembic_version`。凭据（`secret_config`）与 Profile 必须挂在项目上，
所以清完之后要么重建一个空项目把凭据挂回去（默认），要么让它们跟着项目一起消失（`--no-rebuild`）。

先停平台再跑：`scripts\\Stop.ps1`。运行中的 Worker 会一边被删一边写回心跳与租约。

用法：
    .venv\\Scripts\\python.exe scripts\\dev\\reset_platform_content.py              # 只报告，不动库
    .venv\\Scripts\\python.exe scripts\\dev\\reset_platform_content.py --apply      # 真清 + 重建空项目
    .venv\\Scripts\\python.exe scripts\\dev\\reset_platform_content.py --apply --no-rebuild
    .venv\\Scripts\\python.exe scripts\\dev\\reset_platform_content.py --apply --purge-storage

回滚：清之前会把平台库整库备份到 `.local/backups/<时间戳>/`（`scripts\\recovery.py backup` 的产物），
数据库与 storage 都在里面；`.local/backup/reset-<时间戳>/keep.json` 是这次要保留的配置原文。
"""

from __future__ import annotations

import argparse
import ctypes
import json
import os
import shutil
import sys
from datetime import datetime
from pathlib import Path

from sqlalchemy import create_engine, inspect, text

ROOT = Path(__file__).resolve().parents[2]
# 本脚本放在 scripts/dev/ 下，直接执行时 sys.path[0] 是那个目录；导入 platform_app 要项目根
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# 平台底座：清完之后平台还得能登录、能跑、能租环境、能按快照恢复
KEEP = {
    "alembic_version",
    "environment",
    "keyword",
    "platform_execution_config",
    "role",
    "snapshot",
    "user",
    "worker_status",
}

# 只要还有这些状态的任务，说明有人正在跑；这时清库等于在别人脚下抽地板
ACTIVE_TASK_STATES = ("CREATED", "QUEUED", "RUNNING", "CANCELING")

STORAGE_SUBDIRS = ("screenshots", "evidence", "visual", "logs", "uploads")


def load_config(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def port_listening(port):
    import socket

    with socket.socket() as probe:
        probe.settimeout(0.5)
        return probe.connect_ex(("127.0.0.1", port)) == 0


def live_processes():
    """`.local/processes.json` 里还活着的平台进程（API / Worker / 看护）。"""
    record = ROOT / ".local" / "processes.json"
    if not record.exists():
        # 由别的脚本（start_stack.ps1 / bat）起的平台不写这个文件，所以还要看端口
        return [{"name": "api?5100", "pid": "-"}] if port_listening(5100) else []
    alive = []
    for item in json.loads(record.read_text(encoding="utf-8-sig")):
        pid = item.get("pid")
        if not pid:
            continue
        running = False
        if os.name == "nt":
            kernel = ctypes.WinDLL("kernel32", use_last_error=True)
            kernel.OpenProcess.restype = ctypes.c_void_p
            kernel.CloseHandle.argtypes = [ctypes.c_void_p]
            handle = kernel.OpenProcess(0x1000, False, int(pid))
            if handle:
                kernel.CloseHandle(handle)
                running = True
        else:
            try:
                os.kill(int(pid), 0)
                running = True
            except ProcessLookupError:
                running = False
        if running:
            alive.append(item)
    return alive


def table_counts(connection, names):
    out = {}
    for name in names:
        out[name] = connection.execute(text(f"SELECT COUNT(*) FROM `{name}`")).scalar()
    return out


def active_tasks(connection):
    placeholders = ",".join(f":s{i}" for i in range(len(ACTIVE_TASK_STATES)))
    params = {f"s{i}": state for i, state in enumerate(ACTIVE_TASK_STATES)}
    return connection.execute(
        text(f"SELECT id, kind, status FROM task WHERE status IN ({placeholders}) ORDER BY id"),
        params,
    ).all()


def export_keep(connection, destination, source_project_id):
    """把要保留的配置原文落成 JSON（凭据是密文，不进 Git，.local 忽略）。"""
    destination.mkdir(parents=True, exist_ok=True)
    payload = {}

    def rows(sql, params=None):
        result = connection.execute(text(sql), params or {})
        return [dict(row._mapping) for row in result]

    payload["project"] = rows("SELECT * FROM project WHERE id = :pid", {"pid": source_project_id})
    payload["environment"] = rows("SELECT * FROM environment ORDER BY id")
    payload["snapshot"] = rows("SELECT code, dump_path, checksum, enabled FROM snapshot ORDER BY id")
    payload["user"] = rows("SELECT id, username, role, enabled FROM user ORDER BY id")
    if payload["project"]:
        for table, extra in (
            ("environment_config", ""),
            ("project_profile", ""),
            ("secret_config", ""),
            ("role_binding", ""),
            ("term", ""),
        ):
            payload[table] = rows(
                f"SELECT * FROM `{table}` WHERE project_id = :pid {extra}", {"pid": source_project_id}
            )
    path = destination / "keep.json"
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    return path, payload


def wipe(engine, keep):
    names = set(inspect(engine).get_table_names())
    targets = sorted(names - keep)
    with engine.begin() as connection:
        connection.execute(text("SET FOREIGN_KEY_CHECKS=0"))
        # project 被删之前先把 environment 的引用断开：checks 关着也不该留悬空外键语义
        connection.execute(text("UPDATE environment SET project_id = NULL"))
        for name in targets:
            connection.execute(text(f"TRUNCATE TABLE `{name}`"))
        # 停用的测试账号是跑用例留下的残渣，admin / tester 不动
        disabled = connection.execute(text("DELETE FROM user WHERE enabled = 0")).rowcount
        connection.execute(text("SET FOREIGN_KEY_CHECKS=1"))
    return targets, disabled


def as_json(value, default=None):
    """`export_keep` 用 text() 读出来的 JSON 列是字符串，直接塞回 JSON 列会被再包一层。

    MySQL 的 JSON 列经 SQLAlchemy `text()` 返回 str；写回 `db.JSON` 时 SQLAlchemy 会
    `json.dumps` 这个 str，于是库里变成 `"{\\"page\\": ...}"` 这种双重编码——
    读出来是字符串而不是 dict，`strategy.get(...)` 直接 AttributeError。
    """
    if value is None:
        return default
    if isinstance(value, str):
        try:
            return json.loads(value)
        except json.JSONDecodeError:
            return default
    return value


def rebuild(source, name, owner="admin", project_id=None):
    """建一个空的 A 项目，把环境、凭据、Profile、术语挂回去；页面/元素/用例一律不建。

    **project_id 必须沿用原项目的 id**：`security.encrypt_secret` 把 `f"{project_id}:{name}"`
    作为 AES-GCM 的 AAD，换一个 id 就等于换了一把锁——密文还在，但一条都解不开
    （表现为 `CREDENTIAL_UNAVAILABLE 凭据已撤销或无法解密`，而账号密码本身没问题）。
    """
    from platform_app.factory import create_app
    from platform_app.models import (
        Environment,
        EnvironmentConfig,
        Project,
        ProjectProfile,
        RoleBinding,
        SecretConfig,
        Term,
        User,
        db,
    )

    original = (source.get("project") or [{}])[0].get("id")
    project_id = project_id or original
    app = create_app()
    with app.app_context():
        user = db.session.scalar(db.select(User).where(User.username == owner))
        if user is None:
            raise RuntimeError(f"找不到账号 {owner}，无法确定项目所有者")

        env_a = db.session.scalar(db.select(Environment).where(Environment.code == "env_a"))
        frontend = env_a.frontend_url if env_a else "http://127.0.0.1:18090"

        project = Project(
            id=project_id,
            owner_id=user.id,
            name=name,
            description="SUT-A · 高校实验室设备资产与维修管理平台。平台已清空，用例从零开始写。",
            enabled=True,
            sut_key="A",
            env_code="env_a" if env_a else "",
        )
        db.session.add(project)
        db.session.flush()

        config = source.get("environment_config") or [{}]
        base_url = config[0].get("base_url") if config[0].get("base_url") else frontend
        # 历史配置里写着 18080（早已废弃的端口）：环境池的 frontend_url 才是现场事实
        if "18080" in str(base_url):
            base_url = frontend
        db.session.add(
            EnvironmentConfig(
                project_id=project.id,
                base_url=base_url,
                allowed_origins=[frontend],
                description="环境池 env_a 对应前端；地址以实际租到的环境为准",
            )
        )

        profile = (source.get("project_profile") or [None])[0]
        if profile:
            db.session.add(
                ProjectProfile(
                    project_id=project.id,
                    variant_code=profile.get("variant_code") or "RUOYI_LAB_A",
                    org_depth=profile.get("org_depth") or 2,
                    login_strategy=as_json(profile.get("login_strategy"), {}),
                    locator_strategy=as_json(profile.get("locator_strategy"), []),
                    capabilities=as_json(profile.get("capabilities"), []),
                    variables=as_json(profile.get("variables"), {}),
                    quality_gate=as_json(profile.get("quality_gate")),
                    inspector_cfg=as_json(profile.get("inspector_cfg")),
                    datasource=as_json(profile.get("datasource")),
                    invariants=as_json(profile.get("invariants")),
                    cleanup=as_json(profile.get("cleanup")),
                )
            )
        else:
            db.session.add(
                ProjectProfile(
                    project_id=project.id,
                    variant_code="RUOYI_LAB_A",
                    org_depth=2,
                    login_strategy={
                        "page": "login.form",
                        "submit": "login.form.submit",
                        "success": "app.workspace",
                        "password": "login.form.password",
                        "username": "login.form.account",
                    },
                    locator_strategy=["testid", "role_text", "xpath"],
                    capabilities=[],
                    variables={},
                )
            )

        for row in source.get("secret_config") or []:
            db.session.add(
                SecretConfig(
                    project_id=project.id,
                    name=row["name"],
                    ciphertext=row["ciphertext"],
                    key_version=row.get("key_version") or "local-v1",
                    enabled=bool(row.get("enabled", 1)),
                )
            )
        for row in source.get("role_binding") or []:
            db.session.add(
                RoleBinding(
                    project_id=project.id,
                    role_key=row["role_key"],
                    secret_name=row["secret_name"],
                )
            )
        for row in source.get("term") or []:
            db.session.add(
                Term(
                    project_id=project.id,
                    term_key=row["term_key"],
                    term_value=row["term_value"],
                    remark=row.get("remark") or "",
                )
            )

        if env_a is not None:
            env_a.project_id = project.id
            env_a.status = "FREE"
        db.session.commit()
        return project.id


def purge_storage():
    root = ROOT / "storage"
    freed = 0
    for name in STORAGE_SUBDIRS:
        target = root / name
        if not target.exists():
            continue
        for child in target.iterdir():
            if child.is_dir():
                freed += sum(f.stat().st_size for f in child.rglob("*") if f.is_file())
                shutil.rmtree(child, ignore_errors=True)
            else:
                freed += child.stat().st_size
                child.unlink(missing_ok=True)
    return freed


def main():
    parser = argparse.ArgumentParser(description="清空平台业务数据（默认只报告）")
    parser.add_argument("--apply", action="store_true", help="真的删；不加只打印计划")
    parser.add_argument("--no-rebuild", action="store_true", help="不重建空项目（凭据与 Profile 一并消失）")
    parser.add_argument("--project-name", default="高校实验室设备资产与维修管理平台")
    parser.add_argument("--owner", default="admin")
    parser.add_argument("--source-project", type=int, default=17, help="从这里取要保留的凭据/Profile")
    parser.add_argument("--project-id", type=int, default=None,
                        help="重建项目的 id；默认沿用原项目 id（换 id 会让 AES-GCM 的 AAD 失配）")
    parser.add_argument("--config", default=str(ROOT / ".local" / "config.json"))
    parser.add_argument("--purge-storage", action="store_true", help="同时清 storage 下的截图/证据/视觉/日志")
    parser.add_argument("--force", action="store_true", help="有活进程或运行中任务也继续（不建议）")
    parser.add_argument("--only-rebuild", action="store_true", help="不清库，只用 keep.json 重建空项目")
    parser.add_argument("--keep-json", help="配合 --only-rebuild：上一次导出的 keep.json 路径")
    args = parser.parse_args()

    config = load_config(args.config)
    engine = create_engine(config["database_url"])

    if args.only_rebuild:
        if not args.keep_json:
            print("[中止] --only-rebuild 需要 --keep-json <path>")
            return 2
        payload = json.loads(Path(args.keep_json).read_text(encoding="utf-8"))
        # 幂等：先清掉现有项目骨架（环境引用先断开），再按原 id 建回来
        with engine.begin() as connection:
            connection.execute(text("SET FOREIGN_KEY_CHECKS=0"))
            connection.execute(text("UPDATE environment SET project_id = NULL"))
            for table in ("term", "role_binding", "secret_config", "project_profile",
                          "environment_config", "project_member", "project"):
                connection.execute(text(f"TRUNCATE TABLE `{table}`"))
            connection.execute(text("SET FOREIGN_KEY_CHECKS=1"))
        new_id = rebuild(payload, args.project_name, args.owner, args.project_id)
        print(f"已用 {args.keep_json} 重建空项目 #{new_id}「{args.project_name}」")
        print(f"  凭据 {len(payload.get('secret_config', []))} 条 / 角色绑定 {len(payload.get('role_binding', []))} 条"
              f" / 术语 {len(payload.get('term', []))} 条")
        engine.dispose()
        return 0

    names = sorted(inspect(engine).get_table_names())
    targets = sorted(set(names) - KEEP)

    alive = live_processes()
    with engine.connect() as connection:
        running = active_tasks(connection)
        before = table_counts(connection, names)

    print(f"库：{engine.url.database}   表：{len(names)}   将清空：{len(targets)}")
    print("\n=== 现在有多少 ===")
    for name in sorted(before, key=lambda n: (-before[n], n)):
        if before[name]:
            flag = "  保留" if name in KEEP else ""
            print(f"  {name:<28} {before[name]:>7}{flag}")

    if alive:
        print("\n[警告] 平台进程还活着：" + ", ".join(f"{i['name']}#{i['pid']}" for i in alive))
    if running:
        print("[警告] 还有未结束的任务：" + ", ".join(f"#{r.id} {r.status}" for r in running))
        if not alive:
            # 平台已经停了：这些 CREATED 永远不会再被领取，是提交过但没跑起来的残渣
            print("       平台已停，它们不会被任何人领取，按残渣一并清掉")

    if not args.apply:
        print("\n只报告，没有改库。确认无误后加 --apply。")
        return 0

    if alive and not args.force:
        print("\n[中止] 先运行 scripts\\Stop.ps1 停掉平台，再回来跑 --apply（或加 --force 自担风险）。")
        return 2

    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    destination = ROOT / ".local" / "backup" / f"reset-{stamp}"
    with engine.connect() as connection:
        path, payload = export_keep(connection, destination, args.source_project)
    print(f"\n[1/4] 配置原文已导出：{path.relative_to(ROOT)}"
          f"（凭据 {len(payload.get('secret_config', []))} 条 / 术语 {len(payload.get('term', []))} 条）")

    removed, disabled_users = wipe(engine, KEEP)
    print(f"[2/4] 已清空 {len(removed)} 张表；顺带删掉 {disabled_users} 个停用的测试账号")
    print("       保留下来的表：" + ", ".join(sorted(KEEP)))

    if args.no_rebuild:
        print("[3/4] 按 --no-rebuild 跳过重建；库里现在 0 个项目")
        new_id = None
    else:
        new_id = rebuild(payload, args.project_name, args.owner)
        print(f"[3/4] 已重建空项目 #{new_id}「{args.project_name}」，env_a / 凭据 / Profile 已挂回")

    if args.purge_storage:
        freed = purge_storage()
        print(f"[4/4] storage 已清（截图/证据/视觉/日志/上传）：回收 {freed / 1024 / 1024:.1f} MB")
    else:
        print("[4/4] storage 未动（加 --purge-storage 才清截图）")

    with engine.connect() as connection:
        after = table_counts(connection, names)
    print("\n=== 清完之后 ===")
    for name in sorted(after, key=lambda n: (-after[n], n)):
        if after[name]:
            print(f"  {name:<28} {after[name]:>7}")
    engine.dispose()
    print("\n完成。启动平台：pwsh -NoProfile -File scripts\\Start-Platform.ps1")
    return 0


if __name__ == "__main__":
    sys.exit(main())
