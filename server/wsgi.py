"""WSGI 入口：waitress-serve --port=8080 server.wsgi:app"""

from __future__ import annotations

from server.run import app, maybe_start_scheduler
from server.app.runtime import log_startup

log_startup()
maybe_start_scheduler()

__all__ = ["app"]
