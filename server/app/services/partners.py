"""主管代理目录及详情。累计指标截至业务日，比较区间与概览等长。"""

from datetime import timedelta
from statistics import median

from sqlalchemy import case, func

from ..db import db
from ..models import STATUS_SUCCESS, PartnerProfile, Record
from .partner_names import partner_column
from .journal_names import journal_column

TIERS = ("核心", "重点", "普通")


def enrich(rows, today):
    """周降幅只比较两个已结束的自然周，不用未完成的本周。"""
    profiles = {p.name: p for p in PartnerProfile.query.all()}
    monday = today - timedelta(days=today.weekday())
    last_week = monday - timedelta(days=7)
    key = partner_column()
    # 最近半年按活跃日期估算典型间隔；周趋势只用三个完整自然周。
    activity = {}
    for name, day, count in db.session.query(key, Record.work_date, func.count(Record.id)).filter(
        Record.is_deleted.is_(False), Record.status == STATUS_SUCCESS,
        Record.work_date.between(today - timedelta(days=180), today)
    ).group_by(key, Record.work_date).order_by(Record.work_date):
        activity.setdefault(name, []).append((day, count))
    for row in rows:
        profile = profiles.get(row["name"])
        tier = profile.tier if profile else "普通"
        days = activity.get(row["name"], [])
        weekly = [0, 0, 0]
        for day, count in days:
            offset = (last_week - day).days
            if -6 <= offset <= 14:
                weekly[(offset + 6) // 7] += count
        recent, before, earlier = weekly
        limit = 7 if tier == "核心" else 15
        if len(days) >= 4:
            intervals = [(b[0] - a[0]).days for a, b in zip(days, days[1:])]
            limit = max(limit, min(90, int(median(intervals) * 2)))
        warnings = []
        reasons = []
        if row["gap"] >= limit:
            warnings.append(f'{row["gap"]} 天无记录')
            reasons.append(f'gap:{row["last"]}')
        if tier == "核心" and before >= 10 and before - recent >= 3 and recent * 10 <= before * 7:
            warnings.append(f"上周下降 {(before - recent) / before:.1%}（{before} → {recent}）")
            reasons.append(f"week:{monday}")
        elif tier == "核心" and earlier >= 10 and earlier > before > recent and recent * 10 <= earlier * 7:
            warnings.append(f"连续两周下降（{earlier} → {before} → {recent}）")
            reasons.append(f"trend:{monday}")
        event = "|".join(reasons)
        disposition = ""
        if profile and profile.snooze_until and profile.snooze_until > today:
            disposition = f"{profile.snooze_until} 恢复提醒"
        elif event and profile and profile.handled == event:
            disposition = "本次已处理"
        row.update(tier=tier, tags=profile.tags if profile else "", event=event, disposition=disposition,
                   interval=median(intervals) if len(days) >= 4 else None, limit=limit, reason=" · ".join(warnings), warning="" if disposition else " · ".join(warnings))
    return rows


def watchlist(today):
    rows = enrich(directory(today - timedelta(days=6), today, today), today)
    return sorted((p for p in rows if p["warning"]),
                  key=lambda p: (p["tier"] != "核心", -p["gap"], p["name"]))


def directory(start, end, today, dates=None):
    name = partner_column()
    day = Record.work_date
    current = day.between(start, end)
    previous = day.between(*(dates or (start - (end - start) - timedelta(days=1), start - timedelta(days=1))))
    rows = (
        db.session.query(
            name, func.min(day), func.max(day), func.count(Record.id),
            func.count(case((current, 1))), func.count(case((previous, 1))),
            0,
            func.count(func.distinct(case((current, day)))),
            func.count(func.distinct(case((current & (Record.status == STATUS_SUCCESS), func.nullif(journal_column(), ""))))),
        )
        .filter(
            Record.is_deleted.is_(False), Record.status == STATUS_SUCCESS,
            name.isnot(None), name != "", day <= today,
        )
        .group_by(name)
        .all()
    )
    return [
        dict(name=key, first=first, last=last, total=total, calls=calls, prev=prev,
             delta=calls - prev, failed=failed, active=active, templates=templates, gap=(today - last).days)
        for key, first, last, total, calls, prev, failed, active, templates in rows
    ]


def profile_trend(name, start, end, dates=None, compare=True):
    days = (end - start).days + 1
    previous, last = dates or (start - timedelta(days=days), start - timedelta(days=1))
    counts = dict(db.session.query(Record.work_date, func.count(Record.id)).filter(
        Record.is_deleted.is_(False), Record.status == STATUS_SUCCESS,
        partner_column() == name, Record.work_date.between(previous, end)
    ).group_by(Record.work_date).all())

    def series(first, length=days):
        dates = (first + timedelta(days=i) for i in range(length))
        return [{"date": d.isoformat(), "count": counts.get(d, 0)} for d in dates]

    current = series(start)
    total = sum(p["count"] for p in current)
    return {
        "trend": current, "trend_prev": series(previous, (last - previous).days + 1) if compare else [], "range": {"days": days},
        "kpi": {"calls": total, "peak_count": max(p["count"] for p in current),
                "avg_per_day": round(total / days, 1)},
    }
