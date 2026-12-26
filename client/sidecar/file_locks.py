"""worker 与 sidecar 共用的跨进程文件锁。

Windows 上另一句柄锁住文件首字节时，并发 open 偶发 PermissionError；
锁路径必须按“暂未拿到”重试，而不是把打开失败当成程序错误抛给调用方。
"""

from __future__ import annotations

import os
import time
from contextlib import contextmanager
from pathlib import Path


def _open_with_retry(path: Path, deadline: float, mode: str = "a+") -> object:
    while True:
        try:
            return open(path, mode)
        except PermissionError:
            if time.monotonic() >= deadline:
                raise
            time.sleep(0.02)


@contextmanager
def terminal_lock(lock_path: Path, timeout_s: float = 5.0):
    """只包住一次极短的“查有无终态 + 原子替换”。"""
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    deadline = time.monotonic() + timeout_s
    try:
        fh = _open_with_retry(lock_path, deadline, "a+b")
    except PermissionError:
        raise TimeoutError(f"等待终态锁超时: {lock_path}") from None
    locked = False
    try:
        while True:
            try:
                fh.seek(0)
                if os.name == "nt":
                    import msvcrt  # type: ignore

                    msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl

                    fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                locked = True
                break
            except OSError:
                if time.monotonic() >= deadline:
                    raise TimeoutError(f"等待终态锁超时: {lock_path}") from None
                time.sleep(0.02)
        yield
    finally:
        if locked:
            try:
                fh.seek(0)
                if os.name == "nt":
                    import msvcrt  # type: ignore

                    msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    import fcntl

                    fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
            except OSError:
                pass
        fh.close()


def acquire_ps_lock(lock_path: Path, timeout_s: float = 10.0) -> object:
    """跨进程互斥锁。返回持有句柄（供释放），拿不到抛 RuntimeError。"""
    import msvcrt  # type: ignore  # 本客户端只跑 Windows

    lock_path.parent.mkdir(parents=True, exist_ok=True)
    deadline = time.monotonic() + timeout_s
    fh = None
    while True:
        try:
            if fh is None:
                fh = _open_with_retry(lock_path, deadline)
            fh.seek(0)
            msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
            return fh
        except OSError:
            if time.monotonic() >= deadline:
                if fh is not None:
                    fh.close()
                raise RuntimeError(
                    "Photoshop 正被另一个任务占用，请等它结束后再试"
                ) from None
            time.sleep(0.3)


def release_ps_lock(fh) -> None:
    import msvcrt  # type: ignore

    try:
        fh.seek(0)
        msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
    except OSError:
        pass  # 进程退出也会释放，这里尽力而为
    finally:
        fh.close()
