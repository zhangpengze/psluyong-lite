"""日报生成与数据库归档。只在网站后台展示，不做任何出站推送。"""

from __future__ import annotations

from datetime import date, timedelta

from server.app.timeutil import business_today

from .report_stats import _collect_stats
from .report_store import report_lock

def run_daily(
    app,
    day: date | None = None,
    final: bool = False,
    *,
    wait: bool = True,
) -> dict:
    """把当日统计写入唯一的报表版本表，不生成旁路文件。"""
    from server.app.services.period_reports import save_version

    day = day or business_today()
    with report_lock(day, wait=wait):
        stats = _collect_stats(app, day, day)
        with app.app_context():
            revision = save_version("day", day, day, stats["snapshot"])
    return {
        "date": day.isoformat(),
        "revision": revision,
        "message": "日报已存档",
        "final": final,
    }


def yesterday() -> date:
    return business_today() - timedelta(days=1)


__all__ = [
    "run_daily",
    "yesterday",
]
