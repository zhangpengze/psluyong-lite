from datetime import datetime, timedelta, timezone

from server.app.db import db
from server.app.models import Record
from server.app.services import overview_comparison as oc
from server.app.timeutil import business_tz


def test_generated_cutoff(app, clean_db, monkeypatch):
    now = datetime(2026, 12, 24, 10, 30, tzinfo=business_tz())
    monkeypatch.setattr(oc, "business_now", lambda: now)
    today = now.date()
    with app.app_context():
        for i, (age, hour, name) in enumerate([(0, 9, "甲"), (1, 9, "乙"), (1, 11, "丙")]):
            stamp = (now - timedelta(days=age)).replace(hour=hour)
            db.session.add(Record(work_date=stamp.date(), employee_name="测试", author="作者",
                                  title=str(i), template_name="刊", journal_name="刊", partner_name=name,
                                  generated_at=stamp.astimezone(timezone.utc).replace(tzinfo=None)))
        db.session.commit()
        args = today, today, "today", "", {"甲": {"刊": 1}}, today
        result = oc.comparison(*args)
        assert result["old"] == 1 and result["new"] == ["甲"]
        assert result["series"][9]["success"] == result["series"][9]["prior"] == 1
        assert {r["name"]: r["delta"] for r in result["partners"]} == {"甲": 1, "乙": -1}
        Record.query.filter_by(partner_name="乙").one().generated_at = None
        db.session.commit()
        assert "缺失" in oc.comparison(*args)["reason"]


def test_calendar_alignment():
    end = datetime(2026, 12, 24).date()
    assert oc._baseline(end.replace(day=21), end, "week") == end.replace(day=14)
    assert oc._baseline(end.replace(day=1), end, "month") == end.replace(month=11, day=1)
    march = datetime(2026, 3, 31).date()
    assert "没有对应日期" in oc.comparison(march.replace(day=1), march, "month", "", {}, march)["reason"]


def test_closed_periods_compare_without_generated_at(app, clean_db, monkeypatch):
    """已结束区间的两期都是完整工作日：缺 generated_at 不该让对照整体失效。

    旧记录/未上报生成时间的数据在多日区间与“昨天”里必须仍能对照；
    只有含今天的区间才按生成时间截取同一进度。
    """
    now = datetime(2026, 12, 24, 10, 30, tzinfo=business_tz())
    monkeypatch.setattr(oc, "business_now", lambda: now)
    today = now.date()
    with app.app_context():
        # 本期近 7 天（不含今天）与上周同期各 1 条，全部没有生成时间。
        for age, name in ((1, "甲"), (8, "乙")):
            db.session.add(Record(
                work_date=today - timedelta(days=age), employee_name="测试", author="作者",
                title=name, template_name="刊", journal_name="刊", partner_name=name,
                generated_at=None,
            ))
        db.session.commit()
        start, end = today - timedelta(days=7), today - timedelta(days=1)
        result = oc.comparison(start, end, "custom", "", {"甲": {"刊": 1}}, today)
        assert result["reason"] == "" and result["old"] == 1
        assert result["full_day"] and not result["hourly"]
        assert {r["name"]: r["delta"] for r in result["partners"]} == {"甲": 1, "乙": -1}
        assert sum(p["success"] for p in result["series"]) == 1

        # 昨天单日：同样不依赖生成时间，画两期各自的全天合计。
        day = today - timedelta(days=1)
        single = oc.comparison(day, day, "yesterday", "", {"甲": {"刊": 1}}, today)
        assert single["reason"] == "" and single["old"] == 0
        assert single["full_day"] and len(single["series"]) == 1
        assert single["series"][0]["success"] == 1
