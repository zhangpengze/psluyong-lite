"""归档只来自数据库版本表；不存在 Markdown/推送 sidecar 旁路。"""

from datetime import date

from bot import report
from server.app.models import ReportRevision
from server.app.services import period_reports


def test_daily_archives_have_one_database_source(app, clean_db):
    day = date(2026, 10, 21)
    first = report.run_daily(app, day)
    second = report.run_daily(app, day)
    assert first["revision"] == second["revision"]
    with app.app_context():
        rows = ReportRevision.query.filter_by(kind="day", start=day).all()
        assert len(rows) == 1 and rows[0].snapshot["total"] == 0


def test_changed_snapshot_appends_revision(app, clean_db):
    day = date(2026, 10, 21)
    with app.app_context():
        old = period_reports.save_version("day", day, day, {"total": 0, "failed": 0})
        new = period_reports.save_version("day", day, day, {"total": 1, "failed": 0})
        assert new != old
        assert ReportRevision.query.filter_by(kind="day", start=day).count() == 2
