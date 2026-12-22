"""Prepare a fresh loopback-only RuoYi verification clone; default is read-only."""

import argparse
import datetime as dt
import http.client
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from collections import Counter
from pathlib import Path
from urllib.parse import urlsplit

import pymysql
import yaml

SOURCE = "ry-vue"
LOOPBACK = "127.0.0.1"
TARGET_PATTERN = re.compile(r"ry_asset_verify_([0-9]{8})(?:_[a-z0-9][a-z0-9_]{0,38})?\Z")
IDENT = r"[A-Za-z0-9_]+"
CREATE = re.compile(rf"^CREATE TABLE `({IDENT})` \($")
INSERT = re.compile(rf"^INSERT INTO `({IDENT})` \(`{IDENT}`(?:, `{IDENT}`)*\) VALUES \(.+\);$")
SQL_LITERAL = re.compile(r"'(?:[^'\\]|\\.|'')*'")
# Do not inherit caller MySQL, Spring, Java, Vite, Node, or proxy overrides.
SYSTEM_ENV = {"SYSTEMROOT", "WINDIR", "COMSPEC", "PATHEXT", "PATH", "TEMP", "TMP", "SYSTEMDRIVE", "LANG"}


class VerificationError(Exception):
    pass


def validate_target(value):
    match = TARGET_PATTERN.fullmatch(value)
    if match is None:
        raise VerificationError("Target must match ry_asset_verify_YYYYMMDD[_suffix] (lowercase ASCII).")
    try:
        dt.date(int(match[1][:4]), int(match[1][4:6]), int(match[1][6:]))
    except ValueError:
        raise VerificationError("Target name contains an invalid calendar date.") from None
    return value


def quote_identifier(value):
    if not re.fullmatch(IDENT, value):
        raise VerificationError("Unexpected SQL identifier.")
    return f"`{value}`"


def config(ruoyi_root):
    # Same in-memory source as bootstrap.py; never serialize or log its credentials.
    config_file = ruoyi_root / "ruoyi-admin/src/main/resources/application-druid.yml"
    master = yaml.safe_load(config_file.read_text(encoding="utf-8-sig"))["spring"]["datasource"]["druid"][
        "master"
    ]
    jdbc = master["url"]
    if not jdbc.startswith("jdbc:mysql://") or any(c.isspace() for c in jdbc):
        raise VerificationError("Configured datasource is not a supported MySQL JDBC URL.")
    url = urlsplit(jdbc.removeprefix("jdbc:"))
    if (
        not re.fullmatch(r"(?:localhost|127\.0\.0\.1)(?::[0-9]{1,5})?", url.netloc, re.I)
        or url.path != f"/{SOURCE}"
        or url.fragment
    ):
        raise VerificationError("Configured datasource must be the exact ry-vue schema on IPv4 loopback.")
    user = master["username"]
    if not isinstance(user, str) or not user:
        raise VerificationError("Configured MySQL username is missing.")
    password = local_db_password(user) or master["password"]
    if password is None:
        raise VerificationError("Configured MySQL username or password is missing.")
    return {"host": LOOPBACK, "port": url.port or 3306, "user": user, "password": str(password)}


def local_db_password(user):
    """Local credentials live in .local (Git ignored) so the checked-in YAML keeps a placeholder."""
    path = Path(__file__).resolve().parents[1] / ".local" / "ruoyi-db-credentials.json"
    if not path.exists():
        return None
    data = json.loads(path.read_text(encoding="utf-8"))
    if data.get("user") != user:
        return None
    value = data.get("password")
    return value if isinstance(value, str) and value else None


def query_metadata(connection, target, *, reject_existing):
    with connection.cursor() as cursor:
        cursor.execute("START TRANSACTION READ ONLY")
        cursor.execute(
            "SELECT SCHEMA_NAME,DEFAULT_CHARACTER_SET_NAME,DEFAULT_COLLATION_NAME "
            "FROM information_schema.SCHEMATA WHERE SCHEMA_NAME IN (%s, %s)",
            (SOURCE, target),
        )
        schemas = {name.casefold(): (charset, collation) for name, charset, collation in cursor.fetchall()}
        if SOURCE not in schemas:
            raise VerificationError("Source ry-vue is absent or inaccessible.")
        if reject_existing and target in schemas:
            raise VerificationError("Target schema already exists; preserved without changes.")
        cursor.execute(
            "SELECT TABLE_NAME, TABLE_TYPE, ENGINE FROM information_schema.TABLES WHERE TABLE_SCHEMA=%s",
            (SOURCE,),
        )
        tables = cursor.fetchall()
        if not tables or any(kind != "BASE TABLE" or engine != "InnoDB" for _, kind, engine in tables):
            raise VerificationError(
                "Only nonempty schemas containing solely InnoDB base tables can be cloned."
            )
        for table, schema_column in (
            ("TRIGGERS", "TRIGGER_SCHEMA"),
            ("ROUTINES", "ROUTINE_SCHEMA"),
            ("EVENTS", "EVENT_SCHEMA"),
        ):
            cursor.execute(
                f"SELECT 1 FROM information_schema.{table} WHERE {schema_column}=%s LIMIT 1", (SOURCE,)
            )
            if cursor.fetchone():
                raise VerificationError(
                    f"Source contains unsupported {table.lower()}; no partial clone is made."
                )
        cursor.execute(
            "SELECT 1 FROM information_schema.KEY_COLUMN_USAGE WHERE TABLE_SCHEMA=%s "
            "AND REFERENCED_TABLE_SCHEMA<>TABLE_SCHEMA LIMIT 1",
            (SOURCE,),
        )
        if cursor.fetchone():
            raise VerificationError("Source has cross-schema foreign keys; clone stopped.")
        return {name for name, _, _ in tables}, schemas[SOURCE]


def child_env():
    return {key: value for key, value in os.environ.items() if key.upper() in SYSTEM_ENV}


def executable(value):
    result = shutil.which(str(value))
    if result is None:
        raise VerificationError(f"Required executable not found: {Path(value).name}.")
    return str(Path(result).resolve())


def load_dump(connection_args):
    command = [
        executable("mysqldump"),
        "--no-defaults",
        "--protocol=TCP",
        f"--host={LOOPBACK}",
        f"--port={connection_args['port']}",
        f"--user={connection_args['user']}",
        "--default-character-set=utf8mb4",
        "--single-transaction",
        "--quick",
        "--skip-lock-tables",
        "--skip-add-locks",
        "--skip-add-drop-table",
        "--skip-disable-keys",
        "--skip-triggers",
        "--skip-routines",
        "--skip-events",
        "--no-tablespaces",
        "--set-gtid-purged=OFF",
        "--skip-column-statistics",
        "--skip-comments",
        "--skip-extended-insert",
        "--hex-blob",
        "--complete-insert",
        SOURCE,
    ]
    env = child_env()
    # MySQL 8.0.46 mysqldump ignores ordinary defaults but accepts a login file even
    # with --no-defaults. Point that lookup at the null device and pass no secret on argv.
    env.update(MYSQL_TEST_LOGIN_FILE=os.devnull, MYSQL_PWD=connection_args["password"])
    result = subprocess.run(
        command,
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        timeout=180,
        check=False,
    )
    if result.returncode:
        raise VerificationError(
            f"Read-only mysqldump failed (exit {result.returncode}); diagnostics withheld."
        )
    return result.stdout.decode("utf-8")


def validated_dump(text, expected):
    """Only allow native single-schema CREATE TABLE and one-row INSERT output.

    Omit all dump session directives; the target connection sets its own. Keep
    literal data unchanged and reject unknown format before creating anything.
    """
    ddl, rows, counts = {}, [], Counter()
    pending = []
    for raw in text.split("\n"):
        line = raw.rstrip("\r")
        if not line.strip() and not pending:
            continue
        if pending:
            pending.append(line)
            if not re.match(r"^\) ENGINE=InnoDB\b.*;\Z", line):
                continue
            statement = "\n".join(pending)
            body = SQL_LITERAL.sub("''", statement[:-1])
            if re.search(
                r";|/\*|--\s|#|\b(?:TABLESPACE|CONNECTION)\b|\b(?:DATA|INDEX)\s+DIRECTORY\b", body, re.I
            ) or re.search(r"`\s*\.\s*`|\bREFERENCES\s+(?!`[A-Za-z0-9_]+`\s*\()", body, re.I):
                raise VerificationError("Dump contains unsupported table DDL; nothing imported.")
            ddl[CREATE.fullmatch(pending[0])[1]] = statement
            pending = []
            continue
        if re.fullmatch(r"/\*!\d{5,6} SET [^\r\n]* \*/;", line):
            continue
        if match := CREATE.fullmatch(line):
            if match[1] not in expected or match[1] in ddl:
                raise VerificationError("Unexpected or repeated table in dump.")
            pending.append(line)
            continue
        if match := INSERT.fullmatch(line):
            if match[1] not in ddl:
                raise VerificationError("Unexpected insert target in dump.")
            values = SQL_LITERAL.sub("''", line.partition(" VALUES ")[2][:-1])
            # Native single-row data: quoted literals, hex, numeric values, and NULL.
            if not re.fullmatch(
                r"\((?:(?:''|0x[0-9a-f]*|NULL|[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:e[+-]?\d+)?)(?:,|(?=\))))+\)",
                values,
                re.I,
            ):
                raise VerificationError("Unsupported row format in dump; nothing imported.")
            rows.append(line)
            counts[match[1]] += 1
            continue
        raise VerificationError("Unexpected statement in dump; nothing imported.")
    if pending or ddl.keys() != expected:
        raise VerificationError("Dump table list does not match the source metadata.")
    return ddl, rows, counts


def prepare(database, credentials, *, apply):
    with pymysql.connect(
        **credentials, charset="utf8mb4", connect_timeout=5, read_timeout=30, write_timeout=30
    ) as reader:
        tables, (charset, collation) = query_metadata(reader, database, reject_existing=True)
    ddl, rows, counts = validated_dump(load_dump(credentials), tables)
    if not apply:
        print(
            f"Read-only check passed: {SOURCE} -> {database}; {len(ddl)} tables, {len(rows)} rows; no schema created."
        )
        return
    # CREATE without IF NOT EXISTS is also the race-safe reservation. A failed
    # import is kept for inspection; rerun only against a different fresh name.
    created = False
    try:
        with pymysql.connect(
            **credentials, charset="utf8mb4", connect_timeout=5, read_timeout=60, write_timeout=60
        ) as writer:
            with writer.cursor() as cursor:
                cursor.execute(
                    f"CREATE DATABASE {quote_identifier(database)} CHARACTER SET {quote_identifier(charset)} "
                    f"COLLATE {quote_identifier(collation)}"
                )
                created = True
                writer.select_db(database)
                cursor.execute("SELECT DATABASE()")
                if cursor.fetchone() != (database,):
                    raise VerificationError("Connection failed to select the exact verification schema.")
                cursor.execute(
                    "SET SESSION FOREIGN_KEY_CHECKS=0, UNIQUE_CHECKS=0, SQL_MODE='NO_AUTO_VALUE_ON_ZERO'"
                )
                cursor.execute("SET SESSION TIME_ZONE='+00:00'")
                for statement in ddl.values():
                    cursor.execute(statement)
                for statement in rows:
                    cursor.execute(statement)
                for table in ddl:
                    cursor.execute(
                        f"SELECT COUNT(*) FROM {quote_identifier(database)}.{quote_identifier(table)}"
                    )
                    if cursor.fetchone() != (counts[table],):
                        raise VerificationError("Target row count differs from the snapshot.")
                writer.commit()
    except (pymysql.MySQLError, VerificationError, KeyboardInterrupt):
        if created:
            print(
                f"Target {database} was allocated and retained after interruption or failure; do not launch it.",
                file=sys.stderr,
            )
        raise
    print(f"Created and verified {database}: {len(ddl)} tables, {len(rows)} rows; source preserved.")


VITE_BOOT = """
import { createServer, loadConfigFromFile } from 'vite';
const [frontArg, backArg, cacheDir] = process.argv.slice(1);
const [front, back] = [Number(frontArg), Number(backArg)];
const env = {command:'serve', mode:'development', isSsrBuild:false, isPreview:false};
const {config} = await loadConfigFromFile(env, './vite.config.js');
const target = `http://127.0.0.1:${back}`;
const server = await createServer({...config, configFile:false, mode:env.mode, cacheDir,
  server:{...config.server, host:'127.0.0.1', port:front, strictPort:true, open:false,
    proxy:{'/dev-api':{target, changeOrigin:true, rewrite:p=>p.replace(/^\\/dev-api/,'')},
           '^/v3/api-docs/(.*)':{target, changeOrigin:true}}}});
await server.listen();
"""


def wait_for(probe, processes, name, seconds):
    until = time.monotonic() + seconds
    while time.monotonic() < until:
        for label, process in processes:
            if process.poll() is not None:
                raise VerificationError(f"{label} exited during startup (exit {process.returncode}).")
        try:
            if probe():
                return
        except (OSError, http.client.HTTPException, ValueError):
            pass
        time.sleep(0.25)
    raise VerificationError(f"{name} did not become ready within {seconds} seconds.")


def http_ready(port, path):
    conn = http.client.HTTPConnection(LOOPBACK, port, timeout=2)
    try:
        conn.request("GET", path)
        response = conn.getresponse()
        if response.status != 200:
            return False
        result = json.loads(response.read(65536))
        return isinstance(result, dict) and result.get("code") == 200 and "captchaEnabled" in result
    finally:
        conn.close()


def redis_ready(port):
    with socket.create_connection((LOOPBACK, port), timeout=1) as conn:
        conn.sendall(b"*1\r\n$4\r\nPING\r\n")
        return conn.recv(32) == b"+PONG\r\n"


def check_ports(*ports):
    if len(set(ports)) != len(ports) or any(not 1 <= p <= 65535 for p in ports):
        raise VerificationError("MySQL, Java, Vite, and dedicated Redis must have distinct valid ports.")
    for port in ports[:-1]:
        with socket.socket() as probe:
            if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
                probe.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            try:
                probe.bind((LOOPBACK, port))
            except OSError:
                raise VerificationError(
                    f"Loopback port {port} is busy; no existing process will be touched."
                ) from None


def default_java():
    confirmed = Path("C:/Program Files/Java/jdk-21.0.12.1/bin/java.exe")
    if confirmed.is_file():
        return confirmed
    if java_home := os.environ.get("JAVA_HOME"):
        return Path(java_home) / ("bin/java.exe" if os.name == "nt" else "bin/java")
    return "java"


def start_process(processes, label, argv, *, cwd, env):
    process = subprocess.Popen(
        argv,
        cwd=cwd,
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0,
    )
    processes.append((label, process))


def stop_processes(processes):
    for _, process in reversed(processes):
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=8)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()


def keep_running(processes):
    while True:
        for label, process in processes:
            if process.poll() is not None:
                raise VerificationError(f"{label} stopped (exit {process.returncode}).")
        time.sleep(1)


def start_vite(args, processes, scratch, env):
    frontend = args.frontend_root.resolve(strict=True)
    if (
        not (frontend / "vite.config.js").is_file()
        or not (frontend / "node_modules/vite/package.json").is_file()
    ):
        raise VerificationError("Vite config and installed frontend dependencies are required.")
    start_process(
        processes,
        "Vite",
        [
            executable(args.node),
            "--input-type=module",
            "-e",
            VITE_BOOT,
            str(args.frontend_port),
            str(args.backend_port),
            str(scratch / "vite-cache"),
        ],
        cwd=frontend,
        env=env,
    )
    wait_for(lambda: http_ready(args.frontend_port, "/dev-api/captchaImage"), processes, "Vite proxy", 45)
    url = f"http://{LOOPBACK}:{args.frontend_port}/"
    print(f"Frontend ready: {url} -> {LOOPBACK}:{args.backend_port}. Ctrl+C to stop.", flush=True)
    if args.open_browser and os.name == "nt":
        try:
            os.startfile(url)
        except OSError:
            print(f"Open this address manually: {url}", flush=True)


def launch_frontend(args):
    with socket.socket() as probe:
        try:
            probe.bind((LOOPBACK, args.frontend_port))
        except OSError:
            raise VerificationError(
                f"Loopback port {args.frontend_port} is busy; no existing process will be touched."
            ) from None
    print(f"Waiting for RuoYi backend on {LOOPBACK}:{args.backend_port} (up to 45 seconds) ...", flush=True)
    wait_for(
        lambda: http_ready(args.backend_port, "/captchaImage"), [], "RuoYi backend (start backend first)", 45
    )
    processes = []
    with tempfile.TemporaryDirectory(prefix="ruoyi-frontend-") as directory:
        try:
            start_vite(args, processes, Path(directory), child_env())
            keep_running(processes)
        finally:
            stop_processes(processes)


def launch(args, credentials):
    database = args.target
    launch_credentials = {**credentials, "database": database}
    with pymysql.connect(
        **launch_credentials, charset="utf8mb4", connect_timeout=5, read_timeout=10
    ) as reader:
        tables, _ = query_metadata(reader, database, reject_existing=False)
        with reader.cursor() as cursor:
            cursor.execute("SELECT DATABASE()")
            if cursor.fetchone() != (database,):
                raise VerificationError("Launch connection did not select the exact verification schema.")
            cursor.execute(
                "SELECT TABLE_NAME FROM information_schema.TABLES WHERE TABLE_SCHEMA=%s AND TABLE_TYPE='BASE TABLE'",
                (database,),
            )
            if not tables.issubset({name for (name,) in cursor.fetchall()}):
                raise VerificationError("Verification clone is missing one or more base tables.")
            cursor.execute("SELECT 1 FROM sys_user LIMIT 1")
            if not cursor.fetchone():
                raise VerificationError("Verification clone has no RuoYi users; launch stopped.")
    if args.launch_backend:
        check_ports(args.backend_port, args.redis_port, credentials["port"])
    else:
        check_ports(args.backend_port, args.frontend_port, args.redis_port, credentials["port"])
    jar = args.jar or args.ruoyi_root / "ruoyi-admin/target/ruoyi-admin.jar"
    if not jar.is_file():
        raise VerificationError("RuoYi jar is missing; build ruoyi-admin first.")
    jar = jar.resolve()
    java = executable(args.java or default_java())
    redis = executable(args.redis_server)
    env = child_env()
    version = subprocess.run(
        [java, "-version"],
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        timeout=10,
        check=False,
    )
    major = re.search(rb'version "([0-9]+)', version.stdout)
    if version.returncode or not major or int(major[1]) < 17:
        raise VerificationError("The RuoYi Spring Boot 4 jar requires JDK 17 or newer; pass --java.")
    processes = []
    with tempfile.TemporaryDirectory(prefix="ruoyi-verify-") as temporary:
        scratch = Path(temporary)
        # The bundled logback.xml hardcodes a shared directory. Override it before
        # any logger initializes, including before Spring processes its properties.
        logback = scratch / "logback-verification.xml"
        logback.write_text('<configuration><root level="OFF"/></configuration>', encoding="utf-8")

        def start(label, argv, *, process_env=env):
            start_process(processes, label, argv, cwd=temporary, env=process_env)

        app = {
            "server": {"address": LOOPBACK, "port": args.backend_port},
            "ruoyi": {"profile": str((args.ruoyi_root / "uploads").resolve()), "address-enabled": False},
            "spring": {
                "datasource": {
                    "druid": {
                        "master": {
                            "url": f"jdbc:mysql://{LOOPBACK}:{credentials['port']}/{database}?serverTimezone=UTC&allowPublicKeyRetrieval=true&useSSL=false",
                            "username": credentials["user"],
                            "password": credentials["password"],
                        },
                        "slave": {"enabled": False},
                    }
                },
                "data": {
                    "redis": {
                        "host": LOOPBACK,
                        "port": args.redis_port,
                        "database": 0,
                        "password": "",
                        "ssl": {"enabled": False},
                    }
                },
                "quartz": {"auto-startup": bool(getattr(args, "enable_quartz", False)), "job-store-type": "memory"},
                "sql": {"init": {"mode": "never"}},
            },
            "servlet": {"multipart": {"max-file-size": "20MB", "max-request-size": "25MB"}},
            "logging": {"config": logback.as_uri(), "file": {"path": str(scratch / "logs")}},
        }
        # Isolate the jar from additional config files and keep credential values off argv.
        java_env = {**env, "SPRING_APPLICATION_JSON": json.dumps(app)}
        try:
            start(
                "Dedicated Redis",
                [
                    redis,
                    "--bind",
                    LOOPBACK,
                    "--protected-mode",
                    "yes",
                    "--port",
                    str(args.redis_port),
                    "--save",
                    "",
                    "--appendonly",
                    "no",
                    "--dir",
                    temporary,
                ],
            )
            wait_for(lambda: redis_ready(args.redis_port), processes, "Dedicated Redis", 10)
            start(
                "RuoYi jar",
                [
                    java,
                    f"-Dlogback.configurationFile={logback}",
                    "-jar",
                    str(jar),
                    "--spring.config.location=classpath:/",
                ],
                process_env=java_env,
            )
            del java_env, app
            wait_for(lambda: http_ready(args.backend_port, "/captchaImage"), processes, "RuoYi backend", 120)
            print(
                f"Backend ready: http://{LOOPBACK}:{args.backend_port}; "
                f"database={database}, dedicated Redis={LOOPBACK}:{args.redis_port}. Ctrl+C to stop.",
                flush=True,
            )
            if not args.launch_backend:
                start_vite(args, processes, scratch, env)
            keep_running(processes)
        finally:
            stop_processes(processes)


def seed_demo(args, credentials):
    """Install checked-in 006 on the chosen isolated schema only."""
    seed = (args.ruoyi_root / "sql/domain/006_asset_demo_seed.sql").read_bytes()
    env = child_env()
    env.update(MYSQL_TEST_LOGIN_FILE=os.devnull, MYSQL_PWD=credentials["password"])
    cmd = [
        executable(args.mysql),
        "--no-defaults",
        "--protocol=TCP",
        f"--host={LOOPBACK}",
        f"--port={credentials['port']}",
        f"--user={credentials['user']}",
        f"--database={args.target}",
        "--default-character-set=utf8mb4",
        "--batch",
    ]
    result = subprocess.run(cmd, input=seed, capture_output=True, env=env, timeout=60, check=False)
    status = result.stdout.decode("utf-8").split()
    if result.returncode or len(status) != 2 or status[0] != "demo_seed_result":
        raise VerificationError(f"Demo SQL failed (client exit {result.returncode}); no statements printed.")
    if status[1] not in {"INSTALLED", "SKIPPED_NAMESPACE_PRESENT"}:
        raise VerificationError(f"Demo SQL did not install: {status[1]}")
    print(f"{args.target}: {status[1]}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--target", default=f"ry_asset_verify_{dt.date.today():%Y%m%d}")
    parser.add_argument("--ruoyi-root", type=Path, default=Path("D:/RuoYi-Vue"))
    actions = parser.add_mutually_exclusive_group()
    actions.add_argument("--apply", action="store_true", help="Create/import the fresh verification schema.")
    actions.add_argument(
        "--seed-demo",
        action="store_true",
        help="Install the independent 006 demo data on the selected clone.",
    )
    actions.add_argument(
        "--launch", action="store_true", help="Run isolated Redis, Java and Vite in the foreground."
    )
    actions.add_argument("--launch-backend", action="store_true", help="Run only isolated Redis and Java.")
    actions.add_argument(
        "--launch-frontend", action="store_true", help="Run only Vite against the local Java port."
    )
    parser.add_argument(
        "--open-browser", action="store_true", help="Open the ready frontend in the default browser."
    )
    parser.add_argument(
        "--enable-quartz",
        action="store_true",
        help="Start the Quartz scheduler in the launched backend (off by default so acceptance runs "
        "are not disturbed by scheduled jobs).",
    )
    parser.add_argument("--mysql", default="mysql", help="MySQL client executable used by --seed-demo.")
    parser.add_argument("--frontend-root", type=Path, default=Path("D:/RuoYi-Vue3"))
    parser.add_argument("--jar", type=Path)
    parser.add_argument("--java")
    parser.add_argument("--node", default="node")
    parser.add_argument(
        "--redis-server",
        default=str(Path("C:/Redis/redis-server.exe")) if os.name == "nt" else "redis-server",
    )
    parser.add_argument("--backend-port", type=int, default=8080)
    parser.add_argument("--frontend-port", type=int, default=80)
    parser.add_argument("--redis-port", type=int, default=6389)
    args = parser.parse_args()
    try:
        if args.launch_frontend:
            launch_frontend(args)
        else:
            args.target = validate_target(args.target)
            credentials = config(args.ruoyi_root)
            if args.launch or args.launch_backend:
                launch(args, credentials)
            elif args.seed_demo:
                seed_demo(args, credentials)
            else:
                prepare(args.target, credentials, apply=args.apply)
    except VerificationError as exc:
        print(f"Verification stopped: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("Verification stopped by operator.", file=sys.stderr)
        return 130
    except (
        pymysql.MySQLError,
        yaml.YAMLError,
        OSError,
        KeyError,
        TypeError,
        ValueError,
        subprocess.SubprocessError,
    ) as exc:
        # Exception details can include statement contents or credentials.
        print(f"Verification stopped ({type(exc).__name__}); details withheld.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
