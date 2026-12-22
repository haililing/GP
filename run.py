# run.py　测试平台的 Web 服务入口。
# 先创建 Flask 应用，再由 Waitress 接收浏览器请求。任务执行另见根目录 worker.py。

from platform_app.factory import create_app

app = create_app()

# 直接启动时才进入服务启动流程。其他模块导入 app 时不会重复开启监听。
if __name__ == "__main__":
    import os
    from waitress import serve

    from platform_app.audit import record
    from platform_app.models import db

    with app.app_context():
        record("API_STARTED", "本机Waitress API启动", source="PLATFORM", details={"pid": os.getpid()})
        db.session.commit()
    serve(app, host="127.0.0.1", port=5100)
