# proclock.py　进程互斥锁。
# 利用操作系统的文件锁协调同一台机器上的进程。

"""跨进程单实例锁：Windows 用 msvcrt 的字节锁，POSIX 用 flock。

从 worker/runtime.py 抽出来的：看护进程（supervisor）也需要"唯一实例"这个能力，
而 runtime 会把 playwright 一起拉进来——看护进程不该为了一个文件锁去加载浏览器。
"""

import os
from pathlib import Path


class ProcessLock:
    def __init__(self, path, message="已有进程持有锁，第二实例退出"):
        self.path, self.handle, self.message = Path(path), None, message

    # 进入 with 时尝试取得独占权，无法取得时不能继续运行受保护的工作。
    def __enter__(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.handle = self.path.open("a+b")
        self.handle.seek(0)
        if self.path.stat().st_size == 0:
            self.handle.write(b"0")
            self.handle.flush()
        self.handle.seek(0)
        try:
            if os.name == "nt":
                import msvcrt

                msvcrt.locking(self.handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(self.handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            self.handle.close()
            self.handle = None
            raise RuntimeError(self.message) from None
        return self

    # 离开 with 时释放资源，即使被保护的操作抛出异常也会走到这里。
    def __exit__(self, *args):
        if self.handle:
            self.handle.close()
            self.handle = None
