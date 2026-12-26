"""周期报表只追加数据库版本，页面与导出始终读取同一份快照。"""

from datetime import timedelta

from ..db import db
from ..models import STATUS_SUCCESS, Record, ReportRevision
from ..timeutil import business_today
from .report_excel import excel  # noqa: F401 - 对外再由 web.periods 导入
from .report_metrics import interval, snapshot


def bounds(kind, today):
    start, _ = interval(kind, today, today)
    return interval(kind, start - timedelta(days=1), today)


def save_version(kind, start, end, data):
    if db.engine.dialect.name == "sqlite":
        # 先取得写锁，防止手动存档和调度任务同时分配同一周期的版本。
        db.session.execute(db.update(ReportRevision).where(db.false()).values(kind=kind))
    latest = ReportRevision.query.filter_by(kind=kind, start=start).order_by(ReportRevision.id.desc()).first()
    if not latest or latest.snapshot != data:
        latest = ReportRevision(kind=kind, start=start, end=end, snapshot=data)
        db.session.add(latest)
    db.session.flush()
    number = latest.id
    db.session.commit()
    return number


def archive_latest():
    today = business_today()
    for kind in ("week", "month"):
        start, end = bounds(kind, today)
        save_version(kind, start, end, snapshot(start, end, kind))


def history_totals(items):
    """只比对当前页的成功投稿总数，按天汇总，避免重复计算整份报表。"""
    from sqlalchemy import func, or_

    if not items:
        return
    # 一次分组取全区间再在内存中分桶，避免几十个历史报表拼出过长的 OR
    # 条件；不同周期的重叠日期也不能被重复计入某一行以外的统计错误。
    in_scope = [Record.work_date.between(r["start"], r["end"]) for r in items]
    current_rows = (
        db.session.query(Record.work_date, func.count(Record.id))
        .filter(
            Record.is_deleted.is_(False), Record.status == STATUS_SUCCESS,
            or_(*in_scope),
        )
        .group_by(Record.work_date)
        .all()
    )
    ids = [r["latest"] for r in items if r.get("latest")]
    versions = (
        db.session.query(
            ReportRevision.id,
            ReportRevision.snapshot["total"].as_integer(),
            ReportRevision.snapshot["failed"].as_integer(),
        )
        .filter(ReportRevision.id.in_(ids))
        .all()
    )
    previous = {key: (total, failed) for key, total, failed in versions}
    for row in items:
        total = sum(n for day, n in current_rows if row["start"] <= day <= row["end"])
        row["current"] = (total, 0)
        row["saved"] = previous.get(row.get("latest"))
