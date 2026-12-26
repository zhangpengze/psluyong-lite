"""启动入口（从仓库根目录运行）

开发：python -m server.run
生产：python -m server.run  或  waitress-serve --port=8080 server.wsgi:app
"""

from __future__ import annotations

import atexit
import logging
import os
from contextlib import ExitStack
from pathlib import Path

from server.app import create_app
from server.app.config import Config
from server.app.runtime import current as current_runtime
from server.app.runtime import log_startup
from server.backup.store import db_file_path, maintenance_lock

_service = ExitStack()
if Config.SQLALCHEMY_DATABASE_URI.startswith("sqlite:///") and not Config.SQLALCHEMY_DATABASE_URI.endswith(":memory:"):
    _service.enter_context(maintenance_lock(db_file_path().resolve()))
atexit.register(_service.close)
app = create_app()
logger = logging.getLogger(__name__)


def maybe_start_scheduler() -> None:
    if not Config.ENABLE_SCHEDULER:
        logger.info("日报调度器已禁用（ENABLE_SCHEDULER=0）")
        return
    from bot.scheduler import start_scheduler

    start_scheduler(app)


if __name__ == "__main__":
    runtime = current_runtime()
    log_startup()
    print(
        f"运行版本 {runtime.short} · {runtime.mode} · 启动于 "
        f"{runtime.started_at.astimezone().isoformat(timespec='seconds')}",
        flush=True,
    )
    pid_file = os.getenv("PSLUYONG_PID_FILE", "").strip()
    if pid_file:
        path = Path(pid_file)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(str(os.getpid()), encoding="ascii")
    maybe_start_scheduler()

    host = os.getenv("HOST", "0.0.0.0")
    port = int(os.getenv("PORT", "8080"))

    if os.getenv("FLASK_DEBUG", "0") == "1":
        app.run(host=host, port=port, debug=True, use_reloader=False)
    else:
        from waitress import serve

        logger.info("服务启动 http://%s:%s", host, port)
        serve(app, host=host, port=port, threads=8)
