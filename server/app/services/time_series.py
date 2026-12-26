"""服务端统计共享的区间与时间分桶。"""

from __future__ import annotations

from datetime import date, timedelta

from sqlalchemy import func

from ..db import db
from ..models import STATUS_SUCCESS, Record
from .partner_names import partner_column
from .journal_names import journal_label


def totals(start: date, end: date) -> dict:
    """返回区间有效投稿总数；运行异常不进入业务统计。"""
    base = db.session.query(func.count(Record.id)).filter(
        Record.is_deleted.is_(False),
        Record.work_date >= start,
        Record.work_date <= end,
    )
    total = base.filter(Record.status == STATUS_SUCCESS).scalar() or 0
    return {
        "total": total,
        "success": total,
        "failed": 0,
        "success_rate": 100.0 if total else 0.0,
    }


def spark_html(values: list[int]) -> str:
    """代理目录行内迷你走势。空区间或单点不伪造曲线。"""
    if len(values) < 2:
        return '<span class="spark-empty">—</span>'
    maximum = max(values) or 1
    width, height, pad = 64.0, 18.0, 2.0
    points = [
        (
            pad + (width - pad * 2) * i / (len(values) - 1),
            height - pad - value / maximum * (height - pad * 2),
        )
        for i, value in enumerate(values)
    ]
    serialized = " ".join(f"{x:.1f},{y:.1f}" for x, y in points)
    return (
        f'<svg class="spark" viewBox="0 0 {width:.0f} {height:.0f}" '
        f'preserveAspectRatio="none" aria-hidden="true">'
        f'<polyline points="{serialized}"/></svg>'
    )



def buckets(first, last, grain, partner, template=None):
    key = partner_column()
    day = Record.work_date
    # 名称可为 NULL；折成空串后与期刊目录、首页明细同口径。
    journal = journal_label()
    query = db.session.query(day, key, journal, Record.status, func.count()).filter(
        Record.is_deleted.is_(False), Record.status == STATUS_SUCCESS, day.between(first, last))
    if partner:
        query = query.filter(key == partner)
    if template is not None:
        query = query.filter(journal == template)
    result = []
    index = {}
    while first <= last:
        stop = first
        if grain == "week":
            stop = min(last, first + timedelta(days=6 - first.weekday()))
        elif grain == "month":
            stop = min(last, (first.replace(day=1) + timedelta(days=32)).replace(day=1) - timedelta(days=1))
        point = dict(date=str(first)[:7] if grain == "month" else str(first), start=str(first), end=str(stop), calls=0, failed=0, partners=set(), templates=set())
        point["days"] = (stop - first).days + 1
        point["partial"] = (grain == "week" and point["days"] < 7) or (
            grain == "month" and (first.day != 1 or (stop + timedelta(days=1)).day != 1))
        result.append(point)
        while first <= stop:
            index[first] = point
            first += timedelta(days=1)
    for work_date, name, template, status, count in query.group_by(day, key, journal, Record.status):
        p = index[work_date]
        p["calls"] += count
        if name:
            p["partners"].add(name)
        if template and status == STATUS_SUCCESS:
            p["templates"].add(template)
    for p in result:
        p["partners"], p["templates"] = len(p["partners"]), len(p["templates"])
        p["count"] = p["calls"]
        p["success"] = p["calls"]
        p["rate"] = 100.0 if p["calls"] else None
    return result


def partner_daily(start: date, end: date) -> dict[str, list[int]]:
    """代理 → 区间内逐日生成量（缺失日补 0），供代理目录迷你走势。"""
    partner = partner_column()
    rows = (
        db.session.query(partner, Record.work_date, func.count(Record.id))
        .filter(
            Record.is_deleted.is_(False),
            Record.status == STATUS_SUCCESS,
            Record.work_date >= start,
            Record.work_date <= end,
            partner.isnot(None),
            partner != "",
        )
        .group_by(partner, Record.work_date)
        .all()
    )
    days = (end - start).days + 1
    series: dict[str, list[int]] = {}
    for name, work_date, count in rows:
        series.setdefault(name, [0] * days)[(work_date - start).days] += count
    return series


def prev_window(start: date, end: date) -> tuple[date, date]:
    days = (end - start).days + 1
    prev_end = start - timedelta(days=1)
    return prev_end - timedelta(days=days - 1), prev_end
