"""首页图表与明细来自同一批聚合结果，导出和入库核对只需本期成功记录。"""

from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import timedelta

from sqlalchemy import func

from ..db import db
from ..models import STATUS_SUCCESS, Record
from .partner_names import partner_column
from .journal_names import journal_column


def _groups(start, end, keyword, *, daily=False, timed=False):
    partner = func.coalesce(partner_column(), "")
    template = func.coalesce(journal_column(), "")
    keys = [partner, template]
    if daily:
        keys.append(Record.work_date)
    if timed:
        keys.append(Record.generated_at)
    groups = db.session.query(*keys, func.count(Record.id), func.max(Record.created_at)).filter(
        Record.work_date.between(start, end), Record.is_deleted.is_(False),
        Record.status == STATUS_SUCCESS,
    )
    search = keyword.casefold()
    for row in groups.group_by(*keys).yield_per(1000):
        name, title = row[:2]
        if search and search not in (name or "未填合作代理").casefold() and search not in (title or "未填期刊").casefold():
            continue
        yield row


def acceptance_counts(start, end, keyword=""):
    matches = defaultdict(Counter)
    totals = Counter()
    latest = None
    for name, title, count, received in _groups(start, end, keyword):
        if latest is None or received > latest:
            latest = received
        matches[name][title] += count
        totals[title] += count
    return matches, totals, latest


@dataclass
class _Metrics:
    success: int = 0
    partners: set = field(default_factory=set)
    templates: set = field(default_factory=set)

    def add(self, name, title, count):
        self.success += count
        if name:
            self.partners.add(name)
        if title:
            self.templates.add(title)

    def values(self):
        return dict(success=self.success,
                    partners=len(self.partners), templates=len(self.templates))


def acceptance_overview(start, end, keyword=""):
    # 单日的指标与前一日比较，折线扩展为截止当天的七天，避免只画一个点。
    span = (end - start).days + 1
    length = 7 if span == 1 else span
    first = end - timedelta(days=2 * length - 1)
    previous = start - timedelta(days=span)
    days = [first + timedelta(days=i) for i in range(2 * length)]
    daily = {day: _Metrics() for day in days}
    # 仅记录有投稿的日期。负下标对应上期，避免给每一格都填满两期的零。
    history = defaultdict(lambda: defaultdict(list))
    current, prior = _Metrics(), _Metrics()
    prior_pairs = defaultdict(Counter)
    matches = defaultdict(Counter)
    totals = Counter()
    latest = None
    for name, title, day, count, received in _groups(first, end, keyword, daily=True):
        daily[day].add(name, title, count)
        history[name][title].append(((day - first).days - length, count))
        if day < start:
            if day >= previous:
                prior.add(name, title, count)
                prior_pairs[name][title] += count
            continue
        current.add(name, title, count)
        matches[name][title] += count
        totals[title] += count
        if latest is None or received > latest:
            latest = received

    series = [
        dict(day=str(day), prior_day=str(old), prior=daily[old].success, **daily[day].values())
        for day, old in zip(days[length:], days[:length])
    ]
    return matches, totals, latest, dict(
        current=current.values(), prior=prior.values(), series=series, history=history,
        prior_start=previous, prior_end=start - timedelta(days=1), prior_pairs=prior_pairs,
    )
