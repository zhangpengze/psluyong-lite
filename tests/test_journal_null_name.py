"""期刊名缺失时的读取口径。

Record.journal_name 允许 NULL（早期库与外部直接写库），journal_column() 因此
可能返回 NULL。名称一旦当成排序键、字典键或 Counter 键，None 会让 sorted()
抛 TypeError 直接 500；即使不崩，首页记为「未填期刊」而报表记成 null 也会对不上账。
这里从真实存储造出 NULL，再走一遍所有把期刊名当键的页面与归档。
"""

import json
from datetime import timedelta

from server.app.db import db
from server.app.models import Record
from server.app.timeutil import business_today


def seed_with_null_journal(app):
    """一条正常期刊 + 一条期刊名为 NULL；NULL 必须绕过 ORM 默认值直接写库。"""
    today = business_today()
    with app.app_context():
        rows = [
            Record(work_date=today - timedelta(days=age), employee_name="编辑",
                   template_name="通知", journal_name=journal, partner_name="甲社",
                   author="作者", title=title, status="success")
            for age, journal, title in ((0, "甲期刊", "有期刊"), (1, None, "缺期刊"),
                                        (2, None, "也缺期刊"))
        ]
        db.session.add_all(rows)
        db.session.commit()
        blank = [row.id for row in rows if row.title != "有期刊"]
        db.session.execute(
            db.text("UPDATE records SET journal_name = NULL WHERE id IN :ids")
            .bindparams(db.bindparam("ids", expanding=True)),
            {"ids": blank},
        )
        db.session.commit()
        db.session.expire_all()
        assert db.session.get(Record, blank[0]).journal_name is None
    return today


def test_pages_with_null_journal_name_stay_readable(app, admin_client, clean_db):
    today = seed_with_null_journal(app)
    args = {"range": "custom", "start": str(today - timedelta(days=2)), "end": str(today)}
    for path, extra in (
        ("/template-analysis", {}),
        ("/template-analysis", {"q": "甲"}),
        ("/template-analysis", {"view": "idle"}),
        ("/template-analysis", {"view": "matrix"}),
        ("/dashboard", {}),
        ("/partners", {}),
        ("/partners", {"name": "甲社"}),
        ("/reports/week", {}),
        ("/records", {}),
        ("/data-health", {}),
    ):
        response = admin_client.get(path, query_string={**args, **extra})
        assert response.status_code == 200, (path, extra, response.status_code)
    # NULL 归到「未填期刊」，两条缺名记录不能各自成组，也不能变成字符串 "None"。
    listing = admin_client.get("/template-analysis", query_string=args).text
    assert "None" not in listing and "null" not in listing
    assert "未填期刊" in listing


def test_report_snapshot_and_series_use_empty_label(app, clean_db):
    """归档快照的期刊键必须是空串，不能出现 None（JSON 往返后与 "" 不等价）。"""
    from server.app.services.report_metrics import snapshot

    today = seed_with_null_journal(app)
    start = today - timedelta(days=2)
    with app.app_context():
        report = snapshot(start, today)
        assert all(isinstance(row["name"], str) for row in report["templates"])
        assert report["matrix"]["甲社"][""] == 2
        assert report["matrix"]["甲社"]["甲期刊"] == 1
        assert report["unassigned"] == 0  # 代理名齐全，未归属只按代理算
        assert sum(row["count"] for row in report["daily"]) == 3
        assert json.loads(json.dumps(report["matrix"])) == report["matrix"]


def test_journal_drilldown_matches_unfilled_bucket(app, admin_client, clean_db):
    """空期刊格子的回查要与列表口径一致：NULL 与空串都算未填。"""
    today = seed_with_null_journal(app)
    args = {"range": "custom", "start": str(today - timedelta(days=2)), "end": str(today)}
    listing = admin_client.get("/template-analysis", query_string={**args, "view": "matrix"}).text
    assert "missing_template=1" in listing
    detail = admin_client.get("/records", query_string={
        "start": str(today - timedelta(days=2)), "end": str(today),
        "missing_template": "1", "status": "success",
    })
    assert detail.status_code == 200
    assert "共 2 条成功投稿" in detail.text
