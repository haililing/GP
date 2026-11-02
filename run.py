from platform_app.factory import create_app

app = create_app()

if __name__ == "__main__":
    import os
    from waitress import serve

    from platform_app.audit import record
    from platform_app.models import db

    with app.app_context():
        record("API_STARTED", "本机Waitress API启动", source="PLATFORM", details={"pid": os.getpid()})
        db.session.commit()
    serve(app, host="127.0.0.1", port=5100)
