"""生成诊断原始事件保留期清理。

业务记录和年度归档不在这里清理。只压缩原始运行事件：先把每个问题
按日的次数并入 generation_issue_daily，再删除超过窗口的明细，长期趋势
不会随着技术日志一起消失。
"""

from __future__ import annotations

import logging
from collections import Counter
from datetime import date, datetime, timedelta, timezone

from ..config import Config
from ..db import db, utcnow
from ..models import GenerationEvent, GenerationIssueDaily
from ..timeutil import business_tz

logger = logging.getLogger(__name__)


def _business_day(stamp: datetime) -> date:
    """UTC 入库时间归到业务日期。

    不能用 SQL 的 func.date()：它按 UTC 切日，00:00–08:00 的事件会落到
    前一天，与 business_today() 的日界线差 8 小时，同一天的次数会被拆到
    两个 day 上。日期边界全项目只认 BUSINESS_TIMEZONE，这里也一样。
    """
    if stamp.tzinfo:
        stamp = stamp.astimezone(timezone.utc).replace(tzinfo=None)
    return stamp.replace(tzinfo=timezone.utc).astimezone(business_tz()).date()


def purge_expired(retention_days: int | None = None) -> dict:
    days = Config.GENERATION_EVENT_RETENTION_DAYS if retention_days is None else retention_days
    if days <= 0:
        return {"enabled": False, "days": days, "events": 0}
    cutoff = utcnow() - timedelta(days=days)
    rows = (
        db.session.query(
            GenerationEvent.issue_key,
            GenerationEvent.started_at,
            GenerationEvent.error_code,
            GenerationEvent.phase,
        )
        .filter(GenerationEvent.started_at < cutoff, GenerationEvent.issue_key.isnot(None))
        .all()
    )
    # 过期行本来就是要删掉的明细，读出来按业务日汇总不会比原来的 GROUP BY
    # 多留任何东西；SQL 侧切日拿不到业务时区，只能在 Python 里分桶。
    counts = Counter(
        (issue_key, _business_day(stamp), error_code, phase)
        for issue_key, stamp, error_code, phase in rows
        if stamp is not None
    )
    for (issue_key, day, error_code, phase), count in counts.items():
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
