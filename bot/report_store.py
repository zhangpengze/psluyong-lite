"""周期归档的进程内文件锁。"""

from __future__ import annotations

import logging
import time
from contextlib import contextmanager
from datetime import date

logger = logging.getLogger(__name__)


class ReportBusy(RuntimeError):
    pass


@contextmanager
def report_lock(day: date, *, wait: bool):
    from server.app.config import DATA_DIR

    from .single_instance import _try_lock

    directory = DATA_DIR / "run"
    directory.mkdir(parents=True, exist_ok=True)
    deadline = time.monotonic() + 60
    lock_file = directory / f"report-{day.isoformat()}.lock"
    # Windows 上另一句柄锁住首字节时，并发 open 偶发 PermissionError；
    # 不能把它直接抛给调用方，按同一次抢锁失败处理。
    while True:
        try:
            handle = lock_file.open("a+b")
            break
        except PermissionError:
            if not wait or time.monotonic() >= deadline:
                raise ReportBusy(f"{day.isoformat()} 的日报正在处理，请稍后刷新") from None
            time.sleep(0.02)
    with handle:
        while not _try_lock(handle.fileno()):
            if not wait or time.monotonic() >= deadline:
                raise ReportBusy(f"{day.isoformat()} 的日报正在处理，请稍后刷新")
            time.sleep(0.1)
        yield
