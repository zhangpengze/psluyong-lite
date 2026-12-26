"""按期刊名称汇总成功投稿。运行异常在独立的生成异常页查看。"""
from collections import Counter, defaultdict
from math import ceil

from sqlalchemy import func

from ..db import db
from ..models import Record, STATUS_SUCCESS
from .attempts import stability
from .partner_analysis import year_start
from .partner_names import partner_column
from .journal_names import journal_label
from .time_series import buckets


def catalog(start, end, first, last, name=None):
    # journal_name 允许为 NULL（早期导入与外部写库），journal_column() 因此可能
    # 返回 NULL。排序键与页面搜索都直接对名称取序/取值，混入 None 会抛
    # TypeError 让整页 500。统一在读取处折成空串，与「未填期刊」口径一致。
    day, title, key = Record.work_date, journal_label(), partner_column()
    valid = (Record.is_deleted.is_(False), Record.status == STATUS_SUCCESS, day <= end)
    history = dict(db.session.query(title, func.max(day)).filter(*valid).group_by(title).all())
    before = dict(db.session.query(title, func.count()).filter(
        *valid, day.between(first, last)).group_by(title).all())
    counts, _failed, times = Counter(), Counter(), defaultdict(list)
    partners = defaultdict(set)
    issues = Counter()
    query = db.session.query(title, key, Record.status, Record.processing_ms).filter(
        *valid, day >= start)
    if name:
        query = query.filter(title == name)
    for template, partner, status, ms in query:
        counts[template] += 1
        if partner and status == STATUS_SUCCESS:
            partners[template].add(partner)
        if ms and ms > 0:
            times[template].append(ms)
    rows = []
    for template, seen in history.items():
        if name and name != template:
            continue
        samples = sorted(times[template])
        n = len(samples)
        total = counts[template]
        prev = before.get(template, 0)
        rows.append(dict(name=template, total=total, prev=prev, delta=total-prev,
                         partners=len(partners[template]), failed=0, samples=n,
                         rate=100.0 if total else None,
                         avg=sum(samples)/n/1000 if n else None,
                         p95=samples[ceil(n*.95)-1]/1000 if n else None,
                         last=seen, gap=(end-seen).days))
    return dict(rows=sorted(rows,key=lambda r: (-r["total"], r["name"])),
                issues=issues.most_common())


def detail(start, end, name):
    """标准期刊详情：模板按投稿时保存的 PSD 名称分账，不再按当前模板设置重算。"""
    from .partner_names import partner_column
    from .journal_names import journal_column
    from ..models import STATUS_SUCCESS

    journal = journal_column()
    valid = (
        Record.is_deleted.is_(False), Record.status == STATUS_SUCCESS,
        journal == name, Record.work_date.between(start, end),
    )
    template_rows = (
        db.session.query(Record.template_name, func.count(Record.id),
                         func.count(func.distinct(partner_column())))
        .filter(*valid).group_by(Record.template_name)
        .order_by(func.count(Record.id).desc(), Record.template_name).all()
    )
    dates = (
        db.session.query(Record.work_date, Record.template_name, func.count(Record.id))
        .filter(*valid).group_by(Record.work_date, Record.template_name)
        .order_by(Record.work_date.desc(), Record.template_name).all()
    )
    partner_rows = (
        db.session.query(partner_column(), Record.template_name, func.count(Record.id))
        .filter(*valid).group_by(partner_column(), Record.template_name)
        .order_by(func.count(Record.id).desc(), partner_column(), Record.template_name).all()
    )
    return dict(attempts=stability(start, end, name), yearly=stability(year_start(end), end, name),
                months=buckets(year_start(end), end, "month", "", name),
                daily=buckets(start, end, "day", "", name), templates=template_rows,
                dates=dates, partner_rows=partner_rows)
