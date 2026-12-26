"""统计口径与周期归档共用的无个人明细快照。"""

from datetime import date

from server.app.services.report_metrics import snapshot


def _collect_stats(app, start: date, end: date) -> dict:
    with app.app_context():
        data = snapshot(start, end, "day" if start == end else "custom")
    return {
        "start": start,
        "end": end,
        "total": data["total"],
        "failed": data["failed"],
        "snapshot": data,
    }
