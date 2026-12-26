"""跨页面名称、统计口径和有副作用的操作必须一致。"""

from datetime import date, datetime
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import unquote

from flask import Flask

from bot import report
from client.sidecar import config, routes_history
from server.app.db import db
from server.app.models import AuditLog, Record
from server.app.models import ReportRevision
from server.app.timeutil import business_today


def _record(i, *, deleted=False, failed=False):
    return Record(
        work_date=business_today(), employee_name="员工甲", partner_name="示例期刊",
        template_name="模板", journal_name="模板", title=f"稿件{i}", is_deleted=deleted,
        status="failed" if failed else "success",
    )


def test_recycle_pages_and_export_notice(app, clean_db, admin_client, monkeypatch):
    monkeypatch.setattr("server.app.routes.records.EXPORT_MAX_ROWS", 2)
    with app.app_context():
        db.session.add_all([_record(i, deleted=i >= 3) for i in range(54)])
        db.session.commit()
    html = admin_client.get("/records").text
    assert "匹配 3 条，本次仅导出最近 2 条" in html
    assert "当前区间 51 条，全库 51 条" in html
    assert html.count("data-restore=") == 50
    assert "deleted_page=2" in html
    older = admin_client.get("/records?deleted_page=2&q=无匹配").text
    assert older.count("data-restore=") == 1 and "第 2 / 2 页" in older
    assert "稿件3" in older
    assert "仅导出最近 2 条" in admin_client.get("/partners?name=示例期刊").text
    result = admin_client.get("/api/v1/records/export", query_string={
        "employee": "员工甲", "status": "success", "q": "稿件",
    })
    assert "录用记录明细" in unquote(result.headers["Content-Disposition"])
    assert result.headers["X-Export-Total"] == "3"
    with app.app_context():
        log = AuditLog.query.filter_by(action="export_csv").order_by(AuditLog.id.desc()).first()
        assert "匹配 3 条，已导出 2 条" in log.detail and "未导出 1 条" in log.detail
        assert "员工 员工甲 · 投稿状态 成功投稿 · 关键词 稿件" in log.detail


def test_first_login_does_not_show_current_time_as_previous(admin_client):
    with admin_client.session_transaction() as session:
        session["prev_login_at"] = ""
    assert "上次登录" not in admin_client.get("/dashboard").text


def test_local_exports_never_replace_an_earlier_file(tmp_path, monkeypatch):
    app = Flask(__name__)
    fake = SimpleNamespace(
        business_today=lambda: date(2026, 12, 20),
        export_records=lambda employee, **params: (params["keyword"].encode(), {}),
    )
    monkeypatch.setattr(routes_history, "load_config", lambda: SimpleNamespace(employee_name="员工甲"))
    monkeypatch.setattr(routes_history, "datetime", SimpleNamespace(now=lambda: datetime(2026, 12, 20, 8)))
    monkeypatch.setattr(config, "app_data_dir", lambda: tmp_path)
    routes_history.register_history_routes(app, lambda cfg: fake)
    c = app.test_client()
    paths = [Path(c.get("/history/export?range=today&q=" + q).json["path"]) for q in ["甲", "乙"]]
    assert paths[0] != paths[1]
    assert [p.read_text(encoding="utf8") for p in paths] == ["甲", "乙"]
    assert all("已筛选" in p.name and "甲" not in p.name and "乙" not in p.name for p in paths)


def test_daily_archive_and_rebuild(app, admin_client, clean_db, monkeypatch):
    monkeypatch.setattr("server.app.config.Config.DAILY_REPORT_HOUR", 17)
    monkeypatch.setattr("server.app.config.Config.DAILY_REPORT_MINUTE", 45)
    with app.app_context():
        db.session.add_all([_record(1), _record(2, failed=True), _record(3, deleted=True)])
        db.session.commit()
    day = business_today()
    first = report.run_daily(app, day)
    with app.app_context():
        assert ReportRevision.query.filter_by(kind="day", start=day).count() == 1
    assert "已存档" in admin_client.get("/reports").text
    checked = report.run_daily(app, day, final=True)
    assert checked["final"]
    with app.app_context():
        db.session.add(_record(4))
        db.session.commit()
    result = report.run_daily(app, day)
    with app.app_context():
        assert db.session.get(ReportRevision, result["revision"]).snapshot["total"] == 2
    html = admin_client.get("/reports").text
    assert "仅生成数据库存档" in html
    assert "重新生成并存档" in html and "生成并推送" not in html
