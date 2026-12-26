"""周期归档与唯一数据库版本测试。"""

from __future__ import annotations

from datetime import date

import pytest

from bot import report as report_mod


@pytest.fixture()
def isolated_data_dir(monkeypatch, tmp_path):
    """把锁目录隔离到 tmp，避免并发用例互相占用。"""
    import server.app.config as config_mod

    monkeypatch.setattr(config_mod, "DATA_DIR", tmp_path)
    return tmp_path


def test_manual_run_creates_one_database_revision(admin_client, admin_csrf, isolated_data_dir):
    from server.app.models import ReportRevision

    day = date(2026, 10, 18)
    response = admin_client.post(
        "/api/v1/reports/run", json={"date": day.isoformat()}, headers=admin_csrf
    )
    assert response.status_code == 200
    with admin_client.application.app_context():
        assert ReportRevision.query.filter_by(kind="day", start=day).count() == 1
    assert not (isolated_data_dir / "reports").exists()


def test_concurrent_archive_rejected_until_lock_released(admin_client, admin_csrf, isolated_data_dir):
    from bot.report_store import report_lock

    day = date(2026, 10, 18)
    with report_lock(day, wait=False):
        response = admin_client.post(
            "/api/v1/reports/run", json={"date": day.isoformat()}, headers=admin_csrf
        )
        assert response.status_code == 409
        assert "正在处理" in response.get_json()["error"]


def test_concurrent_archives_preserve_one_revision(app, clean_db, isolated_data_dir):
    from concurrent.futures import ThreadPoolExecutor

    day = date(2026, 10, 20)
    with ThreadPoolExecutor(max_workers=3) as pool:
        jobs = [pool.submit(report_mod.run_daily, app, day) for _ in range(3)]
        results = [job.result(timeout=10) for job in jobs]
    assert len({item["revision"] for item in results}) == 1
    assert not (isolated_data_dir / "reports").exists()


def test_manual_only_archives(admin_client, admin_csrf, isolated_data_dir):
    response = admin_client.post("/api/v1/reports/run", headers=admin_csrf,
                                 json={"date": "2026-10-18"})
    assert response.status_code == 200
    result = response.get_json()
    assert result["ok"]
    assert result["revision"] and "已存档" in result["message"]


def test_run_daily_writes_database_only(app, isolated_data_dir):
    result = report_mod.run_daily(app, date(2026, 10, 24))
    assert result["message"] == "日报已存档"
    assert not (isolated_data_dir / "reports").exists()
