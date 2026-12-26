"""按工作日期归集；仅当区间包含今天时，用成功生成时间截取两期末日的相同进度。

已结束的区间（昨天/上周/上月等）两期都是完整工作日，直接按 work_date
对照，不依赖 generated_at——旧记录缺生成时间不该让同期变化整体失效。
"""
from collections import Counter
from datetime import timedelta, timezone

from ..db import db
from ..models import Record, STATUS_SUCCESS
from ..timeutil import business_now, business_tz
from .acceptance_counts import _groups
from .partner_names import partner_column


def _baseline(start, end, preset):
    span = end - start
    if preset == "week":
        return start - timedelta(days=7)
    if preset in ("month", "last_month"):
        return (start - timedelta(days=1)).replace(day=1)
    return start - span - timedelta(days=1)


def _period(start, end, keyword, cutoff, hourly):
    partners, journals, points = Counter(), Counter(), Counter()
    tz = business_tz()
    # 只有“末日=今天且要按同一进度截取”时才依赖 generated_at：
    # 单日今天看小时进度、多日含今天截到当前时刻。其余（昨天/上周/上月/
    # 已结束的自定义区间）两期都是完整工作日，按 work_date 归集即可——
    # 旧记录没有生成时间也不该让同期对照整体失效。
    timed_end = cutoff is not None
    whole_end = end if not timed_end else end - timedelta(days=1)
    if start <= whole_end:
        for partner, title, day, n, _ in _groups(start, whole_end, keyword, daily=True):
            partners[partner] += n
            journals[title] += n
            # 单日全天对照没有小时进度，整日计入第 0 桶（与对照期同一口径）。
            points[0 if hourly else (day - start).days] += n
    unknown = 0
    if timed_end:
        for partner, title, stamp, n, _ in _groups(end, end, keyword, timed=True):
            local = stamp.replace(tzinfo=timezone.utc).astimezone(tz) if stamp else None
            if not local or local.date() != end:
                unknown += n
                continue
            if local.time() > cutoff:
                continue
            partners[partner] += n
            journals[title] += n
            points[local.hour if hourly else (end - start).days] += n
    return partners, journals, points, unknown


def _changes(current, previous):
    rows = [dict(name=name, value=current[name], old=previous[name], delta=current[name]-previous[name])
            for name in current.keys() | previous.keys()]
    return sorted(rows, key=lambda r: (-abs(r["delta"]), r["name"]))


def comparison(start, end, preset, keyword, matches, today):
    names = set(matches) - {""}
    if names:
        partner = partner_column()
        seen = db.session.query(partner).filter(
            Record.status == STATUS_SUCCESS, Record.is_deleted.is_(False), Record.work_date < start,
        ).distinct()
        names.difference_update(name for name, in seen)
    result = dict(new=sorted(names), reason="")
    first = _baseline(start, end, preset)
    last = first + (end - start)
    if preset == "last_month":
        last = start - timedelta(days=1)
    if last >= start:
        return dict(result, reason="上月没有对应日期，暂不计算同期变化")
    now = business_now()
    cutoff = now.time() if end == today else None
    hourly = start == end
    partners, journals, points, missing = _period(start, end, keyword, cutoff, hourly)
    old_p, old_j, old_points, old_missing = _period(first, last, keyword, cutoff, hourly)
    if missing or old_missing or sum(points.values()) != sum(sum(c.values()) for c in matches.values()):
        return dict(result, reason="存在生成时间缺失、跨日或时钟异常的记录，仅展示工作日统计")
    if hourly:
        # 单日全天对照画两期各自的一天（第 0 桶），不伪造 24 小时曲线。
        size = cutoff.hour + 1 if cutoff else 1
    else:
        size = max((end-start).days, (last-first).days) + 1
    series = []
    for i in range(size):
        day, prior = start + timedelta(days=i), first + timedelta(days=i)
        series.append(dict(
            day=(f"{start} {i:02}:00" if cutoff else str(start)) if hourly else str(day) if day <= end else "无对应日",
            prior_day=(f"{first} {i:02}:00" if cutoff else str(first)) if hourly else str(prior) if prior <= last else "无对应日",
            success=points[i], prior=old_points[i],
        ))
    return dict(result, first=first, last=last, cutoff=cutoff.strftime("%H:%M:%S") if cutoff else "",
                full_day=cutoff is None,
                hourly=hourly, series=series, old=sum(old_points.values()),
                partners=_changes(partners, old_p), journals=_changes(journals, old_j))
