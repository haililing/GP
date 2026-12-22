# worker.py　后台执行进程入口。
# 网页提交任务后，真正领取任务的是这里启动的 Worker。

from platform_app.worker.__main__ import main

# 仅在直接运行此文件时调用包内的 main，导入模块不会启动任务循环。
if __name__ == "__main__":
    main()
