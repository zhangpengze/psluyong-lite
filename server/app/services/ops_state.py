"""运维任务结果摘要：任务失败时后台能直接看到，不必只翻容器日志。"""

from __future__ import annotations

import logging

from ..db import db, utcnow
from ..models import OpsTaskState

logger = logging.getLogger(__name__)


def mark(task: str, *, ok: bool, detail: str = "") -> None:
    def write() -> None:
        row = db.session.get(OpsTaskState, task)
        if row is None:
            row = OpsTaskState(task=task)
            db.session.add(row)
        now = utcnow()
        row.status = "ok" if ok else "failed"
        row.detail = detail[:500]
        if ok:
            row.last_success_at = now
        else:
            row.last_failure_at = now
        db.session.commit()

    try:
        write()
    except Exception:  # noqa: BLE001 - 记录运维结果不应反过来拖垮任务
        try:
            db.session.rollback()
        except Exception:  # noqa: BLE001 - 典型场景是无 Flask app context
            pass
        # 常规调用发生在 app_context 内（调度器也包了上下文）。回滚后
        # 重试一次纯状态写入，避免业务失败恰好回滚掉唯一一条运维留痕。
        if db is not None:
            try:
                write()
            except Exception:  # noqa: BLE001
                logger.warning("写入运维任务状态失败 task=%s", task, exc_info=True)
                try:
                    db.session.rollback()
                except Exception:  # noqa: BLE001
                    pass


def get(task: str) -> OpsTaskState | None:
    return db.session.get(OpsTaskState, task)


def archive_snapshot() -> OpsTaskState | None:
    """读取归档最近一次结果；后台状态卡任何时刻都调用此函数。"""
    return get("archive")
