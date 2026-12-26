"""操作日志筛选、导出与统一错误页。"""

from __future__ import annotations

import csv
import io
from datetime import datetime, timedelta

import pytest

from server.app.db import db
from server.app.models import AuditLog
from server.app.timeutil import business_today


@pytest.fixture(autouse=True)
def _clean_audit(app, clean_db):
    with app.app_context():
        AuditLog.query.delete()
        db.session.commit()
    yield
    with app.app_context():
        AuditLog.query.delete()
        db.session.commit()


def _seed_audit(app):
    with app.app_context():
        db.session.add_all([
            AuditLog(
                at=datetime(2026, 1, 9, 15, 59, 59),
                actor="bob",
                action="review_before",
                target="record:1",
                detail="本地时间 1 月 9 日",
                ip="10.0.0.1",
            ),
            AuditLog(
                at=datetime(2026, 1, 9, 16, 0, 0),
                actor="alice",
                action="review_inside",
                target="record:42",
                detail="=HYPERLINK(\"bad\")",
                ip="10.0.0.2",
            ),
            AuditLog(
                at=datetime(2026, 1, 10, 16, 0, 0),
                actor="carol",
                action="review_after",
                target="record:99",
                detail="本地时间 1 月 11 日",
                ip="10.0.0.3",
            ),
            AuditLog(
                at=datetime(2026, 1, 9, 17, 0, 0),
                actor="+formula",
                action="review_formula",
                target="@target",
                detail="-detail",
                ip="=1+1",
            ),
        ])
        db.session.commit()


def test_audit_filters_by_local_date_actor_and_target(admin_client, app, clean_db):
    _seed_audit(app)
    response = admin_client.get(
        "/audit",
        query_string={
            "start": "2026-01-10",
            "end": "2026-01-10",
            "actor": "ali",
            "target": "record:42",
        },
    )
    html = response.get_data(as_text=True)
    assert response.status_code == 200
    assert "共 1 条" in html
    assert "alice" in html and "review_inside" in html
    assert "bob" not in html and "carol" not in html
    assert 'name="actor"' in html and 'name="target"' in html
    assert 'name="start"' in html and 'name="end"' in html


def test_audit_target_filter_escapes_like_wildcards(admin_client, app, clean_db):
    with app.app_context():
        db.session.add_all([
            AuditLog(actor="a", action="literal", target="record:100%"),
            AuditLog(actor="b", action="wild", target="record:100X"),
        ])
        db.session.commit()
    html = admin_client.get("/audit?target=100%25").get_data(as_text=True)
    assert "共 1 条" in html and "record:100%" in html
    assert "record:100X" not in html


def test_invalid_or_reversed_audit_dates_are_ignored_with_message(
    admin_client, app, clean_db
):
    _seed_audit(app)
    bad_format = admin_client.get("/audit?start=2026-99-01")
    assert "开始日期格式无效" in bad_format.get_data(as_text=True)
    reversed_range = admin_client.get(
        "/audit?start=2026-01-11&end=2026-01-10"
    )
    html = reversed_range.get_data(as_text=True)
    assert "开始日期不能晚于结束日期" in html
    assert "bob" in html and "carol" in html


def test_audit_csv_export_matches_filters_and_blocks_formulas(
    admin_client, app, clean_db
):
    _seed_audit(app)
    response = admin_client.get(
        "/audit/export.csv",
        query_string={"start": "2026-01-10", "end": "2026-01-10", "actor": "ali"},
    )
    assert response.status_code == 200
    assert response.mimetype == "text/csv"
    assert "attachment" in response.headers["Content-Disposition"]
    assert response.data.startswith(b"\xef\xbb\xbf")

    rows = list(csv.reader(io.StringIO(response.data.decode("utf-8-sig"))))
    assert rows[0] == ["时间", "操作者", "操作类型", "对象", "详情", "IP"]
    assert len(rows) == 2
    assert rows[1][1] == "alice"
    assert rows[1][2] == "review_inside"
    assert rows[1][4].startswith("\t=HYPERLINK")

    formula = admin_client.get(
        "/audit/export.csv", query_string={"actor": "+formula"}
    )
    formula_rows = list(
        csv.reader(io.StringIO(formula.data.decode("utf-8-sig")))
    )
    assert formula_rows[1][1] == "\t+formula"
    assert formula_rows[1][3] == "\t@target"
    assert formula_rows[1][4] == "\t-detail"
    assert formula_rows[1][5] == "\t=1+1"

    with app.app_context():
        export_logs = AuditLog.query.filter_by(
            action="export_csv", target="audit"
        ).order_by(AuditLog.id).all()
        assert len(export_logs) == 2
        assert all("操作日志 1 条" in entry.detail for entry in export_logs)


def test_audit_pagination_keeps_extended_filters(admin_client, app, clean_db):
    with app.app_context():
        db.session.add_all([
            AuditLog(actor="paged", action="review_paged", target=f"record:{i}")
            for i in range(25)
        ])
        db.session.commit()
    html = admin_client.get(
        "/audit?actor=paged&target=record:&size=20"
    ).get_data(as_text=True)
    assert "1 / 2" in html
    assert "page=2" in html
    assert "actor=paged" in html and "target=record" in html


def test_bad_request_uses_chinese_error_page(admin_client):
    today = business_today()
    response = admin_client.get(
        "/reports/custom",
        query_string={"start": str(today), "end": str(today - timedelta(days=1))},
    )
    assert response.status_code == 400
    html = response.get_data(as_text=True)
    assert '<h1 class="err-code" id="err-code">400</h1>' in html
    assert "日期顺序有误" in html
    assert "login-wrap" in html
