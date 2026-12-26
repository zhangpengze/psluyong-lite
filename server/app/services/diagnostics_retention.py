"""生成诊断原始事件保留期清理。

业务记录和年度归档不在这里清理。只压缩原始运行事件：先把每个问题
按日的次数并入 generation_issue_daily，再删除超过窗口的明细，长期趋势
不会随着技术日志一起消失。
"""

from __future__ import annotations

import logging
from datetime import date, timedelta

from sqlalchemy import func

from ..config import Config
from ..db import db, utcnow
from ..models import GenerationEvent, GenerationIssueDaily

logger = logging.getLogger(__name__)


def purge_expired(retention_days: int | None = None) -> dict:
    days = Config.GENERATION_EVENT_RETENTION_DAYS if retention_days is None else retention_days
    if days <= 0:
        return {"enabled": False, "days": days, "events": 0}
    cutoff = utcnow() - timedelta(days=days)
    rows = (
        db.session.query(
            GenerationEvent.issue_key,
            func.date(GenerationEvent.started_at),
            GenerationEvent.error_code,
            GenerationEvent.phase,
            func.count(GenerationEvent.id),
        )
        .filter(GenerationEvent.started_at < cutoff, GenerationEvent.issue_key.isnot(None))
        .group_by(
            GenerationEvent.issue_key,
            func.date(GenerationEvent.started_at),
            GenerationEvent.error_code,
            GenerationEvent.phase,
        )
        .all()
    )
    for issue_key, raw_day, error_code, phase, count in rows:
        day = date.fromisoformat(str(raw_day))
        daily = db.session.get(GenerationIssueDaily, (issue_key, day))
        if daily is None:
            daily = GenerationIssueDaily(
                issue_key=issue_key, day=day,
                error_code=error_code, phase=phase, occurrences=0,
            )
            db.session.add(daily)
        daily.occurrences += int(count)
        daily.updated_at = utcnow()
    deleted = GenerationEvent.query.filter(GenerationEvent.started_at < cutoff).delete(
        synchronize_session=False
    )
    db.session.commit()
    if deleted:
        logger.info("清理生成诊断事件 %s 条（保留 %s 天）", deleted, days)
    return {"enabled": True, "days": days, "events": int(deleted)}
