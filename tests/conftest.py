import json
import secrets

import pytest
from argon2 import PasswordHasher
from flask_migrate import upgrade

from platform_app.contracts import DESCRIPTIONS, ExecutionInput
from platform_app.factory import ROOT, create_app
from platform_app.models import Keyword, PlatformExecutionConfig, Role, User, db


@pytest.fixture(scope="session")
def app():
    cfg = json.loads((ROOT / ".local/config.json").read_text(encoding="utf-8"))
    assert "/gp_webautotest_test?" in cfg["test_database_url"]
    app = create_app(
        {
            "TESTING": True,
            "SQLALCHEMY_DATABASE_URI": cfg["test_database_url"],
            "STORAGE_ROOT": str(ROOT / ".local/test-storage"),
        }
    )
    with app.app_context():
        upgrade()
        for code in ["admin", "tester"]:
            if not db.session.get(Role, code):
                db.session.add(Role(code=code, name=code))
        db.session.flush()
        for code, desc in DESCRIPTIONS.items():
            if not db.session.get(Keyword, code):
                db.session.add(Keyword(code=code, description=desc))
        if not db.session.get(PlatformExecutionConfig, 1):
            db.session.add(PlatformExecutionConfig(id=1, config=ExecutionInput().model_dump()))
        # 测试库是沙箱：每轮开始清掉环境池与租约，避免上一轮残留把执行导到不存在的实例。
        from platform_app.models import Environment, EnvironmentLease

        db.session.execute(db.delete(EnvironmentLease))
        db.session.execute(db.delete(Environment))
        db.session.commit()
    yield app


@pytest.fixture
def client(app):
    return app.test_client()


@pytest.fixture
def actors(app):
    credentials = {}
    with app.app_context():
        for role in ["admin", "tester", "other"]:
            username, password = "verify_" + secrets.token_hex(8), secrets.token_urlsafe(24)
            user = User(
                username=username,
                password_hash=PasswordHasher().hash(password),
                role="tester" if role == "other" else role,
            )
            db.session.add(user)
            db.session.flush()
            credentials[role] = {"username": username, "password": password, "id": user.id}
        db.session.commit()
    return credentials


@pytest.fixture
def auth(client, actors):
    def login(role="tester"):
        res = client.post(
            "/api/v1/auth/login",
            json={k: v for k, v in actors[role].items() if k in {"username", "password"}},
        )
        assert res.status_code == 200
        return {"Authorization": "Bearer " + res.json["data"]["access_token"]}

    return login


@pytest.fixture
def assets(client, auth):
    headers = auth()

    def call(method, path, data=None, status=200, extra=None):
        res = client.open("/api/v1" + path, method=method, json=data, headers={**headers, **(extra or {})})
        assert res.status_code == status, res.json
        return res.json["data"]

    project = call("POST", "/projects", {"name": "isolated verification"}, 201)
    pid = project["id"]
    call(
        "PUT",
        f"/projects/{pid}/environment",
        {"base_url": "http://127.0.0.1:5199", "allowed_origins": ["http://127.0.0.1:5199"]},
    )
    page = call("POST", f"/projects/{pid}/pages", {"name": "Fixture", "path": "/"}, 201)
    element = call(
        "POST",
        f"/pages/{page['id']}/elements",
        {
            "name": "Input",
            "control_type": "input",
            "locator_type": "id",
            "locator_value": "name",
            "allowed_actions": ["INPUT", "WAIT", "ASSERT", "CLICK"],
        },
        201,
    )
    case = call("POST", "/test-cases", {"project_id": pid, "name": "Verification case"}, 201)
    yield {
        "call": call,
        "headers": headers,
        "project": project,
        "page": page,
        "element": element,
        "case": case,
    }
    # Release only this verification project's queue reservations, retaining all evidence.
    from platform_app.models import Task
    from platform_app.task_service import close_unfinished, db_now

    with client.application.app_context():
        for task in db.session.scalars(
            db.select(Task).where(Task.project_id == pid, Task.status.in_(["CREATED", "QUEUED", "RUNNING"]))
        ):
            task.status, task.error_code, task.finished_at = "FAILED", "VERIFICATION_FINISHED", db_now()
            close_unfinished(task, "FAIL", "VERIFICATION_FINISHED")
        db.session.commit()
