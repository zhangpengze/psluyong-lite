from datetime import date, timedelta
from io import BytesIO
from xml.etree import ElementTree
from zipfile import ZipFile

import pytest

from server.app.db import db
from server.app.models import PartnerProfile, Record, ReportRevision
from server.app.services import period_reports
from server.app.services.partners import watchlist
from server.app.timeutil import business_today


@pytest.fixture(autouse=True)
def isolated(app, clean_db):
    yield
    with app.app_context():
        PartnerProfile.query.delete()
        ReportRevision.query.delete()
        db.session.commit()


def seed(name, day, count=1):
    for i in range(count):
        db.session.add(Record(employee_name="甲", author=name, template_name="测试", journal_name="测试", partner_name=name,
                              work_date=day, title=f"{name}-{i}", status="success"))
    db.session.commit()


def test_watch_boundaries(app):
    today = date(2026, 12, 19)
    with app.app_context():
        seed("核心甲", date(2026, 12, 6), 10)
        seed("核心甲", date(2026, 12, 13), 7)
        seed("核心乙", today - timedelta(days=7))
        seed("普通甲", today - timedelta(days=15))
        seed("普通乙", today - timedelta(days=14))
        db.session.add_all([PartnerProfile(name=n, tier="核心") for n in ["核心甲", "核心乙"]])
        db.session.commit()
        warnings = {p["name"]: p["warning"] for p in watchlist(today)}
        assert len(warnings) == 3 and "30.0%" in warnings["核心甲"]
        assert "7 天无记录" in warnings["核心乙"] and "15 天无记录" in warnings["普通甲"]


def test_editor_and_compare(app, admin_client, admin_csrf):
    with app.app_context():
        seed("甲社", business_today() - timedelta(days=8))
        seed("乙社", business_today())
    form = dict(name="甲社", tier="核心", tags="医学,医学，教育", note="<主管备注>")
    assert admin_client.post("/partners/profile", data=form).status_code == 403
    response = admin_client.post("/partners/profile", data=form, headers=admin_csrf, follow_redirects=True)
    assert "医学、教育" in response.text and "&lt;主管备注&gt;" in response.text
    assert "甲社" in admin_client.get("/partners?watch=1&q=医学").text
    assert "8 天无记录" in admin_client.get("/partners?name=甲社&days=30").text
    assert admin_client.get("/partners?compare=甲社&compare=甲社").status_code == 302
    assert admin_client.get("/partners?compare=甲社&compare=乙社").text.count("<polyline") == 2


def test_follow_state(app, admin_client, admin_csrf):
    today = business_today()
    with app.app_context():
        seed("甲社", today - timedelta(days=20))
        event = watchlist(today)[0]["event"]
    for action, expected in [("done", False), ("resume", True), ("snooze", False)]:
        data = dict(action=action, name="甲社", event=event)
        assert admin_client.post("/partners/follow", data=data, headers=admin_csrf).status_code == 302
        with app.app_context():
            assert bool(watchlist(today)) == expected
    with app.app_context():
        assert watchlist(today + timedelta(days=7))


def test_low_sample_and_cadence(app):
    today = date(2026, 12, 19)
    with app.app_context():
        for n, weights in [("小样本", (5, 3, 1)), ("连续下降", (20, 16, 13))]:
            db.session.add(PartnerProfile(name=n, tier="核心"))
            for i, count in enumerate(weights):
                seed(n, today - timedelta(days=20-7*i), count)
        for age in (80, 60, 40, 20):
            seed("定期", today - timedelta(days=age))
        warnings = {p["name"]: p["warning"] for p in watchlist(today)}
        assert list(warnings) == ["连续下降"] and "连续两周" in warnings["连续下降"]


def test_archive_and_excel(app, admin_client):
    assert period_reports.bounds("month", date(2024, 3, 1)) == (date(2024, 2, 1), date(2024, 2, 29))
    assert period_reports.bounds("week", date(2025, 1, 6)) == (date(2024, 12, 30), date(2025, 1, 5))
    with app.app_context():
        start, end = period_reports.bounds("week", business_today())
        seed("=甲社", start)
        period_reports.archive_latest()
        seed("乙社", end)
        period_reports.archive_latest()
        revisions = ReportRevision.query.filter_by(kind="week", start=start).order_by(ReportRevision.id).all()
        assert [row.snapshot["total"] for row in revisions] == [1, 2]
    assert "归档于" in admin_client.get("/reports/month").text
    with app.app_context():
        seed("补录", start)
    assert "归档 2 个，实时 3 个" in admin_client.get("/reports/week").text
    assert "补录" in admin_client.get("/reports/week?live=1").text
    assert "补录" not in admin_client.get("/reports/week").text
    response = admin_client.get("/reports/week?download=xlsx")
    assert response.status_code == 200
    with ZipFile(BytesIO(response.data)) as archive:
        assert archive.testzip() is None
        assert "每日投稿" in archive.read("xl/workbook.xml").decode()
        root = ElementTree.fromstring(archive.read("xl/worksheets/sheet2.xml"))
        assert root.find(".//{*}c[@r='A3']").get("t") == "s"
        assert root.find(".//{*}c[@r='B3']") is not None
        assert len(root.findall(".//{*}row")) == 4


def test_comparison_preserves_directory_filters_and_two_day_ticks(app, admin_client, admin_csrf):
    today = business_today()
    with app.app_context():
        seed("甲社", today)
        seed("乙社", today)
    args = dict(start=today - timedelta(days=1), end=today, q="社", sort="delta", compare=["甲社", "乙社"])
    page = admin_client.get("/partners", query_string=args).text
    assert page.count('y="174"') == 2
    assert "sort=delta" in page
    profile = admin_client.get("/partners", query_string=dict(args, name="甲社")).text
    assert "返回代理对比" in profile and "返回筛选结果" in profile
    form = dict(name="甲社", tier="核心", back_q="社", back_sort="delta", back_compare=args["compare"])
    saved = admin_client.post("/partners/profile", data=form, headers=admin_csrf, follow_redirects=True)
    assert "返回代理对比" in saved.text and "sort=delta" in saved.text
