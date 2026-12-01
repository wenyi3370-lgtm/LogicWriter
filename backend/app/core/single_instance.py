"""单实例锁：同一数据目录同一时刻只允许一个应用进程。

限流窗口、任务执行器与 LLM 并发信号量都是进程内存态，两个进程共用
一个 SQLite 库会静默绕开这些约束（2026-10-24 部署文档约束升级为强制）。
锁文件位于数据目录 .runtime/logicwriter.lock，进程退出由 OS 释放。
"""

import logging
import os
import sys
from pathlib import Path

logger = logging.getLogger("logicwriter.startup")


class SingleInstanceError(RuntimeError):
    """已有实例在运行。"""


class SingleInstanceLock:
    """跨平台互斥：Windows 用 msvcrt.locking，POSIX 用 fcntl.flock。

    锁目录在 acquire 时传入并解析（而非导入期绑定）——测试切换临时库后，
    锁跟随当前数据库目录。
    """

    def __init__(self):
        self._handle = None

    def acquire(self, data_dir: Path) -> None:
        if self._handle:
            return  # 本进程已持有
        path = Path(data_dir) / ".runtime" / "logicwriter.lock"
        path.parent.mkdir(parents=True, exist_ok=True)
        handle = open(path, "a+b")
        try:
            if sys.platform == "win32":
                import msvcrt

                handle.seek(0)
                handle.write(f"{os.getpid()}\n".encode())
                handle.flush()
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                handle.write(f"{os.getpid()}\n".encode())
                handle.flush()
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except (OSError, ValueError) as exc:
            handle.close()
            raise SingleInstanceError(
                f"已有 LogicWriter 实例在运行（锁：{path}）。"
                "限流、任务与模型并发约束要求单进程；"
                "如确认旧进程已退出，请删除该锁文件后重试。"
            ) from exc
        self._handle = handle

    def release(self) -> None:
        if not self._handle:
            return
        try:
            if sys.platform == "win32":
                import msvcrt

                self._handle.seek(0)
                msvcrt.locking(self._handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl

                fcntl.flock(self._handle.fileno(), fcntl.LOCK_UN)
        except OSError:
            pass  # 进程退出时 OS 会释放
        finally:
            self._handle.close()
            self._handle = None
