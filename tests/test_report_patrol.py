"""次日终版归档保留晚到数据。"""

from __future__ import annotations

from datetime import date, timedelta

import pytest

from bot import report as report_mod
from bot import report_patrol as patrol_mod
from server.app.config import Config
from server.app.db import db
from server.app.models import ReportRevision

DAY = date(2026, 10, 21)


@pytest.fixture()
def data_dir(monkeypatch, tmp_path):
    """日报与状态文件都落在本用例的 tmp 里"""
    import server.app.config as config_mod

    monkeypatch.setattr(config_mod, "DATA_DIR", tmp_path)
    return tmp_path


def _add_record(app, day: date, author: str = "作者1", title: str = "标题1") -> None:
    from server.app.db import db
    from server.app.models import Record

    with app.app_context():
        db.session.add(
            Record(
                work_date=day,
                employee_name="测试员",
                template_name="农业加急", journal_name="农业加急",
                partner_name="农技推广中心",
                author=author,
                title=title,
                status="success",
                processing_ms=1000,
            )
        )
        db.session.commit()


def test_archive_only_writes_database(app, clean_db, data_dir):
    _add_record(app, DAY)
    result = report_mod.run_daily(app, DAY)
    assert result["message"] == "日报已存档"
    with app.app_context():
        assert ReportRevision.query.filter_by(kind="day", start=DAY).one()
    assert not (data_dir / "reports").exists()


@pytest.mark.parametrize("late", [True, False])
def test_final_archive_includes_late_records(app, clean_db, data_dir, late):
    _add_record(app, DAY)
    first = report_mod.run_daily(app, DAY)
    if late:
        _add_record(app, DAY, "作者2", "标题2")
    result = patrol_mod.patrol(app, today=DAY + timedelta(days=1))
    with app.app_context():
        revision = db.session.get(ReportRevision, result["revision"])
        assert revision.snapshot["total"] == (2 if late else 1)
    assert (result["revision"] != first["revision"]) is late


def test_patrol_recovers_missed_archive(app, clean_db, data_dir):
    _add_record(app, DAY)
    _add_record(app, DAY - timedelta(days=1))
    result = patrol_mod.patrol(app, today=DAY + timedelta(days=1))
    assert result["final"]
    with app.app_context():
        assert ReportRevision.query.filter_by(kind="day", start=DAY).first()
    assert not (data_dir / "reports").exists()


def test_config_exposes_patrol_keys():
    for name in ("REPORT_FINAL_HOUR", "REPORT_FINAL_MINUTE"):
        assert isinstance(getattr(Config, name), int), name
