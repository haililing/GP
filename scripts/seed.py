import json

from argon2 import PasswordHasher

from platform_app.contracts import DESCRIPTIONS, ExecutionInput
from platform_app.factory import ROOT, create_app
from platform_app.models import Keyword, PlatformExecutionConfig, Role, User, db


def main():
    app = create_app()
    with app.app_context():
        for code, name in [("admin", "管理员"), ("tester", "测试人员")]:
            if not db.session.get(Role, code):
                db.session.add(Role(code=code, name=name))
        db.session.flush()
        creds = json.loads((ROOT / ".local/credentials.json").read_text(encoding="utf-8"))
        for role, data in creds.items():
            if not db.session.scalar(db.select(User).where(User.username == data["username"])):
                db.session.add(
                    User(
                        username=data["username"],
                        password_hash=PasswordHasher().hash(data["password"]),
                        role=role,
                    )
                )
        for code, desc in DESCRIPTIONS.items():
            if not db.session.get(Keyword, code):
                db.session.add(Keyword(code=code, description=desc, version=1))
        if not db.session.get(PlatformExecutionConfig, 1):
            db.session.add(PlatformExecutionConfig(id=1, config=ExecutionInput().model_dump()))
        db.session.commit()
        print(
            "Initialized two roles, accounts, six keywords and execution defaults; existing records preserved"
        )


if __name__ == "__main__":
    main()
