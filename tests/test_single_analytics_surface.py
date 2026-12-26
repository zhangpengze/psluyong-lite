"""单一分析入口的结构回归：旧页面/API 不存在，新页面保持同一统计口径。"""

from datetime import date

from server.app.db import db
from server.app.models import Record
from server.app.services.time_series import totals
from server.app.timeutil import business_today


def seed(app):
    today = business_today()
    with app.app_context():
        db.session.add_all([
            Record(work_date=today, employee_name="甲", template_name="期刊A", journal_name="期刊A",
                   partner_name="代理A", author="作者1", title="标题1", status="success"),
            Record(work_date=today, employee_name="乙", template_name="期刊B", journal_name="期刊B",
                   partner_name="代理A", author="作者2", title="标题2", status="failed"),
        ])
        db.session.commit()
        return totals(today, today)


def test_retired_analytics_routes_return_404(client, clean_db):
    for path in (
        "/dashboard/analysis",
        "/api/v1/stats/daily",
        "/api/v1/stats/trend",
        "/api/v1/stats/overview",
        "/api/v1/stats/overview/partner",
        "/api/v1/stats/series",
    ):
        assert client.get(path).status_code == 404


def test_single_surface_keeps_business_counts_stable(app, admin_client, clean_db):
    counts = seed(app)
    home = admin_client.get("/dashboard?range=today").text
    report = admin_client.get("/reports?day=" + business_today().isoformat()).text
    records = admin_client.get("/records").text
    assert counts["total"] == 1 and counts["success"] == 1 and counts["failed"] == 0
    assert "数据总览" in home and "投稿总量 <strong>1</strong>" in home
    assert "生成失败" not in report and "代理A" in report
    assert "共 1 条" in records


def test_shared_time_series_uses_calendar_months(app, clean_db):
    from server.app.services.time_series import buckets

    with app.app_context():
        db.session.add_all([
            Record(work_date=date(2024, 2, 28), employee_name="甲", template_name="A", journal_name="A",
                   partner_name="机构", author="作者1", title="标题1", status="failed"),
            Record(work_date=date(2024, 2, 29), employee_name="甲", template_name="A", journal_name="A",
                   partner_name="机构", author="作者2", title="标题2", status="success"),
            Record(work_date=date(2024, 3, 1), employee_name="甲", template_name="A", journal_name="A",
                   partner_name="机构", author="作者3", title="标题3", status="success"),
        ])
        db.session.commit()
        points = buckets(date(2024, 2, 1), date(2024, 3, 1), "month", "机构")
        assert [(p["calls"], p["partial"]) for p in points] == [(1, False), (1, True)]
