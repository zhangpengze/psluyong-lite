"""单代理详情按区间末日回看，跟进日志只显示管理员已实际执行的操作。"""
from datetime import timedelta

from sqlalchemy import func

from ..db import db
from ..models import AuditLog, Record, STATUS_SUCCESS
from .partner_names import partner_column
from .journal_names import journal_label
from .time_series import buckets


def year_start(end):
    return end.replace(year=end.year - int(end.month != 12), month=end.month % 12 + 1, day=1)


def partner_analysis(name, start, end):
    day = Record.work_date
    match = (partner_column() == name, Record.is_deleted.is_(False), Record.status == STATUS_SUCCESS)
    # 与期刊目录同口径：journal_name 可为 NULL，折成空串后排序与核对才不会
    # 把 None 混进名称集合（数据核对按 (name, title) 比对，None 与 "" 不等价）。
    journal = journal_label()
    counts = [(name, count, 0) for name, count in db.session.query(
        journal, func.count()).filter(*match, day.between(start, end)).group_by(
            journal).order_by(func.count().desc(), journal).all()
        ]
    issues = []
    history = dict(db.session.query(day, func.count()).filter(
        *match, day.between(end - timedelta(days=359), end)).group_by(day).all())
    windows = []
    for n in (30, 90, 180):
        now, prev = (sum(history.get(end - timedelta(days=i), 0) for i in range(lo, lo+n)) for lo in (0,n))
        windows.append((n, now, prev))
    events = AuditLog.query.filter_by(action="partner_follow", target=name).order_by(
        AuditLog.at.desc()).limit(10).all()
    return dict(months=buckets(year_start(end), end, "month", name), windows=windows,
                templates=counts, issues=issues, events=events)
