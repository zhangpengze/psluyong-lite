"""回收站保留期清理。

只清理"已经软删除且超过保留期"的记录，不动正常数据。图片与缩略图在
数据库提交后逐个删除；文件删失败只记日志，不回滚记录——否则一张被占用的
图片会让清理任务每晚都卡在同一条记录上。
"""

from __future__ import annotations

import logging
from datetime import timedelta

from ..config import Config
from ..db import db
from ..models import Record, utcnow
from ..storage import delete_image

logger = logging.getLogger(__name__)


def purge_expired(retention_days: int | None = None) -> dict:
    """清理过期回收站数据，返回统计信息。

    retention_days=0 表示关闭自动清理；负数按 0 处理。
    """
    days = Config.RETENTION_DAYS if retention_days is None else retention_days
    if days <= 0:
        return {"enabled": False, "days": days, "records": 0, "images": 0}

    cutoff = utcnow() - timedelta(days=days)
    rows = (
        Record.query.filter(
            Record.is_deleted.is_(True),
            Record.deleted_at.isnot(None),
            Record.deleted_at < cutoff,
        )
        .order_by(Record.deleted_at.asc())
        .all()
    )
    if not rows:
        return {"enabled": True, "days": days, "records": 0, "images": 0}

    images = [(r.image_path, r.thumb_path) for r in rows]
    for record in rows:
        db.session.delete(record)
    db.session.commit()

    deleted_images = 0
    for image_path, thumb_path in images:
        deleted_images += int(bool(image_path)) + int(bool(thumb_path))
        delete_image(image_path, thumb_path)

    result = {
        "enabled": True,
        "days": days,
        "records": len(rows),
        "images": deleted_images,
    }
    logger.info(
        "回收站清理完成：删除 %d 条记录、%d 个图片文件（保留期 %d 天）",
        result["records"],
        result["images"],
        days,
    )
    return result
