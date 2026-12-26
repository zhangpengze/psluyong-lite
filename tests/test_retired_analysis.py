"""旧详细分析页和独立统计 API 已移除，保留页面与共享区间的回归。"""

from datetime import date

from server.app.db import db
from server.app.models import Record
from server.app.services.time_range import parse_range, quick_ranges
from server.app.services.time_series import buckets


def test_calendar_shortcuts_and_bad_ranges():
    periods = quick_ranges(date(2025, 1, 1))
    assert periods["week"] == (date(2024, 12, 30), date(2025, 1, 1))
    assert periods["month"] == (date(2025, 1, 1), date(2025, 1, 1))
    assert periods["last_month"] == (date(2024, 12, 1), date(2024, 12, 31))
    assert quick_ranges(date(2024, 3, 9))["last_month"] == (date(2024, 2, 1), date(2024, 2, 29))


def test_time_buckets_keep_month_boundaries(app, clean_db):
    with app.app_context():
        db.session.add_all([
            Record(work_date=date(2024, 2, 28), employee_name="员工", template_name="A", journal_name="A", partner_name="机构", title="1", status="failed"),
            Record(work_date=date(2024, 2, 29), employee_name="员工", template_name="A", journal_name="A", partner_name="机构", title="2", status="success"),
            Record(work_date=date(2024, 3, 1), employee_name="员工", template_name="A", journal_name="A", partner_name="机构", title="3", status="success"),
        ])
        db.session.commit()
        series = buckets(date(2024, 2, 1), date(2024, 3, 1), "month", "机构")
        assert [point["calls"] for point in series] == [1, 1]
        assert series[0]["partners"] == series[0]["templates"] == 1
        assert series[0]["rate"] == 100.0 and series[1]["rate"] == 100.0


def test_shared_range_parser_rejects_invalid_custom_range():
    for args in ({"range":"custom","start":"2026-01-02","end":"2026-01-01"},
                 {"range":"custom","start":"2020-01-01","end":"2026-01-01"},
                 {"range":"decade"}):
        try:
            parse_range(args)
        except Exception as exc:
            assert any(word in str(exc) for word in ("日期", "时间范围", "366"))
        else:
            raise AssertionError(args)
