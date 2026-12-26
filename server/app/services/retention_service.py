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
from ..models import GenerationAttempt, Record, utcnow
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
    # 同一次批次不能留下“记录已物理删、但关联事件还挂着旧编号”的窗口；
    # SQLite 取得写锁后再读，避免并发补传在提交前插进同一事务。
    if db.engine.dialect.name == "sqlite":
        db.session.execute(db.update(Record).where(db.false()).values(is_deleted=True))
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

    images = []
    for record in rows:
        # 归档副本、备份里已保留内容；清理只删运行文件。文件实际删除在
        # 数据库提交后执行，避免回滚后记录还在、图片先没了。
        images.append((record.image_path, record.thumb_path))
        GenerationAttempt.query.filter_by(record_id=record.id).delete(synchronize_session=False)
        # GenerationEvent 采用 SET NULL 外键；主动置空不依赖 SQLite 外键开关，
        # 同时保留问题聚合及长期事件关联。归档条目本身就是独立快照。
        from ..models import GenerationEvent

        GenerationEvent.query.filter_by(record_id=record.id).update(
            {"record_id": None}, synchronize_session=False
        )
        db.session.delete(record)
    db.session.commit()

    deleted_images = 0
    for image_path, thumb_path in images:
        # 只数真正删掉的文件：路径失效或被占用时不再虚报清理数量。
        deleted_images += delete_image(image_path, thumb_path)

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
