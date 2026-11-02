"""Offline MySQL + storage backup/restore. Refuse overwrite; secrets stay in private files."""

import argparse
import base64
import ctypes
import hashlib
import json
import os
import shutil
import subprocess
import tempfile
from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path, PurePosixPath

import pymysql
from sqlalchemy.engine import make_url

from platform_app.factory import ROOT, create_app
from platform_app.worker.runtime import ProcessLock


def private_directory(path):
    path.mkdir(parents=True, exist_ok=True)
    if os.name == "nt":
        sid = (
            subprocess.run(
                ["whoami", "/user", "/fo", "csv", "/nh"], capture_output=True, text=True, check=True
            )
            .stdout.strip()
            .split(",")[-1]
            .strip('"')
        )
        result = subprocess.run(
            ["icacls", str(path), "/inheritance:r", "/grant:r", f"*{sid}:(OI)(CI)F", "*S-1-5-18:(OI)(CI)F"],
            capture_output=True,
            check=False,
        )
        if result.returncode:
            raise RuntimeError("无法限制备份目录访问权限")
    else:
        path.chmod(0o700)


def file_hash(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def check_offline():
    record = ROOT / ".local/processes.json"
    if record.exists():
        for item in json.loads(record.read_text(encoding="utf-8-sig")):
            if os.name == "nt":
                kernel = ctypes.WinDLL("kernel32", use_last_error=True)
                kernel.OpenProcess.restype = ctypes.c_void_p
                kernel.CloseHandle.argtypes = [ctypes.c_void_p]
                handle = kernel.OpenProcess(0x1000, False, item["pid"])
                if handle:
                    kernel.CloseHandle(handle)
                    raise RuntimeError("请先运行 Stop.ps1；项目进程记录中仍有活动进程")
            else:
                try:
                    os.kill(item["pid"], 0)
                except ProcessLookupError:
                    continue
                raise RuntimeError("请先停止本项目服务")


def connect(url):
    parsed = make_url(url)
    if parsed.drivername != "mysql+pymysql":
        raise RuntimeError("恢复工具仅支持项目MySQL驱动")
    return pymysql.connect(
        host=parsed.host,
        port=parsed.port or 3306,
        user=parsed.username,
        password=parsed.password,
        database=parsed.database,
        charset="utf8mb4",
        connect_timeout=5,
        read_timeout=30,
        write_timeout=30,
        cursorclass=pymysql.cursors.DictCursor,
    )


def normalized(value):
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, bytes):
        return {"base64": base64.b64encode(value).decode()}
    raise TypeError("Unsupported backup value")


def inventory(connection):
    result = {}
    with connection.cursor() as cursor:
        cursor.execute("SHOW TABLES")
        names = [next(iter(row.values())) for row in cursor.fetchall()]
        for name in names:
            quoted = "`" + name.replace("`", "``") + "`"
            cursor.execute(f"SHOW KEYS FROM {quoted} WHERE Key_name = 'PRIMARY'")
            primary = [r["Column_name"] for r in cursor.fetchall()]
            order = (
                " ORDER BY " + ",".join("`" + p.replace("`", "``") + "`" for p in primary) if primary else ""
            )
            cursor.execute("SELECT * FROM " + quoted + order)
            rows = cursor.fetchall()
            encoded = json.dumps(
                rows, sort_keys=True, ensure_ascii=False, default=normalized, separators=(",", ":")
            ).encode()
            result[name] = {"rows": len(rows), "sha256": hashlib.sha256(encoded).hexdigest()}
    return result


def mysql_command(executable, url, extra, *, stdin=None):
    parsed = make_url(url)
    command = shutil.which(executable)
    if not command:
        raise RuntimeError(f"找不到 {executable}，请安装匹配的MySQL客户端")

    # The password never appears in process arguments or stdout. MySQL option-file escaping.
    def quote(value):
        return (
            '"'
            + str(value).replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n").replace("\r", "\\r")
            + '"'
        )

    private_directory(ROOT / ".local/recovery-private")
    with tempfile.TemporaryDirectory(dir=ROOT / ".local/recovery-private") as temp:
        defaults = Path(temp) / "mysql.cnf"
        defaults.write_text(
            "[client]\n"
            + "\n".join(
                f"{k}={quote(v)}"
                for k, v in {
                    "host": parsed.host,
                    "port": parsed.port or 3306,
                    "user": parsed.username,
                    "password": parsed.password,
                }.items()
            ),
            encoding="utf-8",
        )
        result = subprocess.run(
            [command, f"--defaults-extra-file={defaults}", *extra, parsed.database],
            stdin=stdin,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            timeout=180,
        )
        if result.returncode:
            raise RuntimeError(
                f"{executable}失败（退出码{result.returncode}）；连接与错误原文不输出以保护秘密"
            )


def backup(destination):
    check_offline()
    destination = Path(destination).resolve()
    if destination.exists():
        raise RuntimeError("备份目标必须是尚不存在的新目录")
    private_directory(destination)
    app = create_app()
    with app.app_context(), ProcessLock(Path(app.config["STORAGE_ROOT"]) / "worker.lock"):
        url, storage = app.config["SQLALCHEMY_DATABASE_URI"], Path(app.config["STORAGE_ROOT"]).resolve()
        if destination.is_relative_to(storage):
            raise RuntimeError("备份目录不能位于storage内")
        with connect(url) as connection:
            before = inventory(connection)
        if "alembic_version" not in before:
            raise RuntimeError("未找到平台迁移，不备份未知数据库")
        mysql_command(
            "mysqldump",
            url,
            [
                "--single-transaction",
                "--no-tablespaces",
                "--set-gtid-purged=OFF",
                "--skip-comments",
                "--hex-blob",
                f"--result-file={destination / 'database.sql'}",
            ],
        )
        for path in storage.rglob("*"):
            if path.is_symlink() or not path.resolve().is_relative_to(storage):
                raise RuntimeError("storage包含越界链接，备份停止")
            if path.is_file() and path.name not in {"worker.lock", "worker.stop"}:
                target = destination / "storage" / path.relative_to(storage)
                target.parent.mkdir(parents=True, exist_ok=True)
                prior = file_hash(path)
                shutil.copy2(path, target)
                if file_hash(target) != prior or file_hash(path) != prior:
                    raise RuntimeError("备份期间文件发生变化，请确保平台已停止")
        with connect(url) as connection:
            after = inventory(connection)
            with connection.cursor() as cursor:
                cursor.execute("SELECT version_num FROM alembic_version")
                migration = cursor.fetchone()["version_num"]
        if before != after:
            raise RuntimeError("备份期间数据库发生变化，不产生完成清单")
        local_cfg = json.loads(
            Path(os.environ.get("GP_CONFIG", ROOT / ".local/config.json")).read_text(encoding="utf-8")
        )
        config = {
            **local_cfg,
            "database_url": url,
            "storage_root": str(storage),
            "jwt_secret": app.config["JWT_SECRET_KEY"],
            "encryption_key": base64.b64encode(app.config["SECRET_KEY_BYTES"]).decode(),
            "allowed_origins": app.config["ALLOWED_ORIGINS"],
        }
        (destination / "private-config.json").write_text(json.dumps(config, indent=2), encoding="utf-8")
        for name in ["credentials.json", "ruoyi-captcha-original.json"]:
            source = ROOT / ".local" / name
            if source.exists():
                shutil.copy2(source, destination / name)
        manifest = {
            "version": 1,
            "created_at": datetime.now(timezone.utc).isoformat(),
            "migration": migration,
            "source_database": make_url(url).database,
            "tables": before,
            "files": {
                p.relative_to(destination).as_posix(): {"sha256": file_hash(p), "bytes": p.stat().st_size}
                for p in destination.rglob("*")
                if p.is_file()
            },
        }
        (destination / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    print(
        f"备份完成：{destination}；{len(before)}张表，{len(manifest['files'])}个文件；目录含受保护秘密，不提交Git。"
    )


def validate_backup(source):
    source = Path(source).resolve()
    manifest = json.loads((source / "manifest.json").read_text(encoding="utf-8"))
    if manifest.get("version") != 1 or not {"database.sql", "private-config.json"} <= set(manifest["files"]):
        raise RuntimeError("不支持或不完整的备份")
    for name, expected in manifest["files"].items():
        relative = PurePosixPath(name)
        candidate = source / name
        path = candidate.resolve()
        if (
            relative.is_absolute()
            or ".." in relative.parts
            or not path.is_relative_to(source)
            or not path.is_file()
            or candidate.is_symlink()
        ):
            raise RuntimeError("备份文件路径非法或缺失")
        if file_hash(path) != expected["sha256"] or path.stat().st_size != expected["bytes"]:
            raise RuntimeError("备份文件校验失败，未进行恢复")
    return manifest


def restore(source, target_config, storage):
    check_offline()
    source, storage = Path(source).resolve(), Path(storage).resolve()
    manifest = validate_backup(source)
    cfg = json.loads(Path(target_config).read_text(encoding="utf-8"))
    url = cfg["database_url"]
    original = json.loads((source / "private-config.json").read_text(encoding="utf-8"))
    source_url, target_url = make_url(original["database_url"]), make_url(url)
    # Fail closed even when the source server is unreachable. Targets must be a separately named recovery DB.
    if target_url.database == source_url.database or not target_url.database.startswith(
        "gp_webautotest_restore_"
    ):
        raise RuntimeError("仅允许独立 gp_webautotest_restore_ 开头的授权恢复库，禁止平台库和现有测试库")
    if (
        storage.exists()
        or storage.parent.exists()
        or storage.is_relative_to(source)
        or source.is_relative_to(storage)
    ):
        raise RuntimeError("恢复storage及其直接父目录必须为独立且不存在的新目录")
    with connect(url) as connection:
        if inventory(connection):
            raise RuntimeError("恢复库非空，拒绝覆盖；不会删除数据或重试清空")
    # All checks above precede the first mutation. Never delete a partial recovery after an error.
    private_directory(storage.parent)
    with (source / "database.sql").open("rb") as stream:
        mysql_command("mysql", url, ["--binary-mode=1", "--default-character-set=utf8mb4"], stdin=stream)
    shutil.copytree(source / "storage", storage)
    with connect(url) as connection:
        observed = inventory(connection)
    if observed != manifest["tables"]:
        raise RuntimeError("恢复后的表数量、记录数或内容哈希与备份不一致；保留现场")
    for name, expected in manifest["files"].items():
        if (
            name.startswith("storage/")
            and file_hash(storage / name.removeprefix("storage/")) != expected["sha256"]
        ):
            raise RuntimeError("恢复的文件哈希不一致；保留现场")
    restored_cfg = {**original, "database_url": url, "storage_root": str(storage)}
    config_path = storage.parent / "restored-config.json"
    config_path.write_text(json.dumps(restored_cfg, indent=2), encoding="utf-8")
    # Validate encrypted credentials with the backed-up key; no plaintext ever leaves this process.
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    decrypted = 0
    with connect(url) as connection, connection.cursor() as cursor:
        cursor.execute("SELECT project_id,name,ciphertext FROM secret_config")
        for row in cursor.fetchall():
            raw = base64.b64decode(row["ciphertext"])
            AESGCM(base64.b64decode(original["encryption_key"])).decrypt(
                raw[:12], raw[12:], f"{row['project_id']}:{row['name']}".encode()
            )
            decrypted += 1
    evidence = {
        "verified_at": datetime.now(timezone.utc).isoformat(),
        "source_manifest_sha256": file_hash(source / "manifest.json"),
        "target_database": target_url.database,
        "migration": manifest["migration"],
        "tables": observed,
        "storage_files_verified": sum(k.startswith("storage/") for k in manifest["files"]),
        "encrypted_credentials_verified": decrypted,
        "worker_started": False,
        "status": "PASS",
    }
    evidence["application_checks"] = verify_restored_application(url, storage, original, source)
    (storage.parent / "recovery-evidence.json").write_text(json.dumps(evidence, indent=2), encoding="utf-8")
    print(
        f"独立恢复验证通过：{len(observed)}张表，{decrypted}个凭据验证，storage哈希一致；未启动Worker或重跑任务。"
    )


def verify_restored_application(url, storage, original, source):
    from platform_app.models import Artifact, Task, db

    application = create_app(
        {
            "TESTING": True,
            "SQLALCHEMY_DATABASE_URI": url,
            "STORAGE_ROOT": str(storage),
            "JWT_SECRET_KEY": original["jwt_secret"],
            "SECRET_KEY_BYTES": base64.b64decode(original["encryption_key"]),
        }
    )
    credentials = json.loads((source / "credentials.json").read_text(encoding="utf-8"))["admin"]
    with application.test_client() as client:
        login = client.post("/api/v1/auth/login", json=credentials)
        if login.status_code != 200:
            raise RuntimeError("恢复后的应用管理员登录验证失败；未启动服务，保留恢复现场")
        headers = {"Authorization": "Bearer " + login.json["data"]["access_token"]}
        projects = client.get("/api/v1/projects", headers=headers)
        if projects.status_code != 200:
            raise RuntimeError("恢复后的项目读取失败")
        with application.app_context():
            task_id = db.session.scalar(
                db.select(Task.id).where(Task.snapshot.is_not(None)).order_by(Task.id.desc()).limit(1)
            )
            artifact_id = db.session.scalar(db.select(Artifact.id).order_by(Artifact.id.desc()).limit(1))
        report_ok, artifact_ok = None, None
        if task_id:
            report_ok = client.get(f"/api/v1/tasks/{task_id}/results", headers=headers).status_code == 200
            if not report_ok:
                raise RuntimeError("恢复后的冻结报告读取失败")
        if artifact_id:
            response = client.get(f"/api/v1/artifacts/{artifact_id}", headers=headers)
            artifact_ok = response.status_code == 200 and response.data.startswith(b"\x89PNG")
            if not artifact_ok:
                raise RuntimeError("恢复后的鉴权截图读取失败")
    return {
        "admin_login": True,
        "projects_read": True,
        "frozen_report_read": report_ok,
        "authenticated_artifact_read": artifact_ok,
        "task_id": task_id,
        "artifact_id": artifact_id,
        "note": "表内容哈希先校验一致，之后应用验证仅在恢复库新增会话与审计；未启动Worker",
    }


def main():
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="action", required=True)
    b = sub.add_parser("backup")
    b.add_argument("--destination", required=True)
    r = sub.add_parser("restore")
    r.add_argument("--source", required=True)
    r.add_argument("--target-config", required=True)
    r.add_argument("--storage", required=True)
    v = sub.add_parser("validate")
    v.add_argument("--source", required=True)
    args = parser.parse_args()
    try:
        if args.action == "backup":
            backup(args.destination)
        elif args.action == "restore":
            restore(args.source, args.target_config, args.storage)
        else:
            validate_backup(args.source)
            print("备份文件完整性校验通过，未修改数据库。")
    except Exception as error:
        # Exceptions from drivers/config parsing can include secrets. Only our curated RuntimeError is printable.
        print(
            str(error)
            if type(error) is RuntimeError
            else f"恢复工具失败：{type(error).__name__}；连接与秘密原文已隐藏，保留现场。"
        )
        raise SystemExit(1) from None


if __name__ == "__main__":
    main()
