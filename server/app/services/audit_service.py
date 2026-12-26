"""审计流水读侧查询：分页列表与筛选用动作维度。

纯查询、无写入（写入在 audit.log_action）、无 HTTP 概念。
动作中文名映射（ACTION_LABELS）留在 audit 模块由视图层组装——
那是展示文案，不是取数。
"""

from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone

from ..db import db
from ..models import AuditLog
from ..timeutil import display_tz


def _day_start_utc(day: date) -> datetime:
    """把页面展示时区的自然日零点换算成库里的 UTC naive 时间。"""
    zone = display_tz()
    local = (
        datetime.combine(day, time.min, tzinfo=zone)
        if zone is not None
        else datetime.combine(day, time.min).astimezone()
    )
    return local.astimezone(timezone.utc).replace(tzinfo=None)


def _filtered_query(
    action: str = "",
    *,
    keyword: str = "",
    actor: str = "",
    target: str = "",
    start_date: date | None = None,
    end_date: date | None = None,
):
    """按动作筛选的分页流水。越界页码夹回最后一页，别让大 offset 白扫表。"""
    query = AuditLog.query
    if action:
        query = query.filter(AuditLog.action == action)
    if actor:
        query = query.filter(AuditLog.actor.contains(actor, autoescape=True))
    if target:
        query = query.filter(AuditLog.target.contains(target, autoescape=True))
    if keyword:
        query = query.filter(
            AuditLog.actor.contains(keyword, autoescape=True)
            | AuditLog.target.contains(keyword, autoescape=True)
            | AuditLog.detail.contains(keyword, autoescape=True)
            | AuditLog.ip.contains(keyword, autoescape=True)
        )
    if start_date is not None:
        query = query.filter(AuditLog.at >= _day_start_utc(start_date))
    if end_date is not None:
        query = query.filter(AuditLog.at < _day_start_utc(end_date + timedelta(days=1)))
    return query


def list_entries(
    action: str,
    page: int,
    size: int = 20,
    *,
    keyword: str = "",
    actor: str = "",
    target: str = "",
    start_date: date | None = None,
    end_date: date | None = None,
):
    """按动作、操作者、对象与日期范围筛选的分页流水。"""
    query = _filtered_query(
        action,
        keyword=keyword,
        actor=actor,
        target=target,
        start_date=start_date,
        end_date=end_date,
    )

    total = query.count()
    pages = max(1, (total + size - 1) // size)
    page = min(page, pages)
    rows = (
        query.order_by(AuditLog.id.desc())
        .limit(size)
        .offset((page - 1) * size)
        .all()
    )
    return rows, total, page, pages


def export_entries(
    action: str = "",
    *,
    keyword: str = "",
    actor: str = "",
    target: str = "",
    start_date: date | None = None,
    end_date: date | None = None,
) -> list[AuditLog]:
    """导出与当前筛选一致的完整流水，不分页。"""
    return (
        _filtered_query(
            action,
            keyword=keyword,
            actor=actor,
            target=target,
            start_date=start_date,
            end_date=end_date,
        )
        .order_by(AuditLog.id.desc())
        .all()
    )


def action_values() -> list[str]:
    """库中出现过的动作值（升序），供筛选下拉与标签映射。"""
    return [
        value
        for (value,) in db.session.query(AuditLog.action)
        .distinct()
        .order_by(AuditLog.action)
        .all()
    ]
