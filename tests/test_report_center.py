"""主管报表的统计、隐私、版本选择与权限。"""

from datetime import date, timedelta
from io import BytesIO
from zipfile import ZipFile

import pytest

from bot import report
from server.app.db import db
from server.app.models import AdminUser, PartnerAlias, PartnerProfile, Record, ReportRevision
from server.app.services.report_metrics import interval, previous, snapshot, submission_table
from server.app.timeutil import business_today
from tests.conftest import post_login

DAY = date(2024, 3, 1)


@pytest.fixture(autouse=True)
def isolated(app, clean_db, tmp_path, monkeypatch):
    monkeypatch.setattr("server.app.config.DATA_DIR", tmp_path)
    def reset():
        with app.app_context():
            for cls in (ReportRevision, PartnerAlias, PartnerProfile):
                cls.query.delete()
            AdminUser.query.filter_by(username="report_viewer").delete()
            db.session.commit()

    reset()
    yield
    reset()


def record(i, day=DAY, name="甲社", template="期刊甲", error=None, deleted=False):
    return Record(
        work_date=day,
        employee_name="隐私操作人",
        template_name=template,
        journal_name=template,
        partner_name=name,
        author="隐私作者",
        title=f"隐私标题{i}",
        is_deleted=deleted,
        status="failed" if error else "success",
        error_message=error,
    )


def test_calendar_edges():
    assert previous("day", DAY, DAY) == (date(2024, 2, 29),) * 2
    assert interval("week", DAY, DAY) == (date(2024, 2, 26), DAY)
    assert previous("week", date(2024, 2, 26), DAY) == (date(2024, 2, 19), date(2024, 2, 23))
    assert previous("month", DAY, date(2024, 3, 31)) == (date(2024, 2, 1), date(2024, 2, 29))
    assert previous("month", DAY, date(2024, 3, 10)) == (date(2024, 2, 1), date(2024, 2, 10))
    assert previous("month", DAY, date(2024, 3, 30))[1] == date(2024, 2, 29)
    assert previous("custom", DAY, DAY + timedelta(days=2)) == (date(2024, 2, 27), date(2024, 2, 29))


def test_empty_and_invalid_periods(admin_client, admin_csrf):
    page = admin_client.get("/reports").text
    assert "暂无可对比数据" in page and "生成并存档" in page and "进行中" in page
    assert "0.0%" not in page
    for path in [
        "/reports/custom?start=2021-03-01&end=2021-02-01",
        "/reports/custom?start=2020-01-01&end=2022-12-31",
        "/reports?day=0001-01-01",
        "/reports/month?month=9999-02",
    ]:
        assert admin_client.get(path).status_code == 400
    assert (
        admin_client.post(
            "/api/v1/reports/run", headers=admin_csrf, json={"date": "invalid"}
        ).status_code
        == 400
    )


def test_matrix_private_exports_and_detail_filters(app, admin_client, monkeypatch):
    with app.app_context():
        db.session.add_all(
            [
                PartnerAlias(alias="原名称", canonical="甲社"),
                record(0),
                record(1, name="原名称", error="占位文字不存在 隐私路径"),
                record(2, error="Photoshop 未启动 隐私路径"),
                record(3, name=None, template=""),
                record(4, deleted=True),
                record(5, template="期刊甲加急"),
            ]
        )
        db.session.commit()
        data = snapshot(DAY, DAY, "day")
        assert data["daily"][0]["success"] == 3
        assert data["total"] == 3 and data["failed"] == 0
        assert data["matrix"] == {"甲社": {"期刊甲": 1, "期刊甲加急": 1}, "": {"": 1}}
        assert data["unassigned"] == 1 and data["reasons"] == []
        assert "隐私" not in str(data)
    revision = report.run_daily(app, DAY)
    with app.app_context():
        archived = db.session.get(ReportRevision, revision["revision"]).snapshot
        assert archived["failed"] == 0 and archived["unassigned"] == 1
        assert "隐私" not in str(archived)
    for path in [
        f"/reports?day={DAY}",
        "/reports/week?start=2024-02-26",
        "/reports/month?month=2024-03",
        f"/reports/custom?start={DAY}&end={DAY}",
    ]:
        html = admin_client.get(path).text
        assert "合作代理与期刊交叉统计" in html and "隐私" not in html
        assert "员工" not in html and "failure_group=" not in html
        csv = admin_client.get(path + "&download=csv").data.decode("utf-8-sig")
        assert "隐私" not in csv and "员工" not in csv and "3,1,2,1" in csv
        assert "合作代理,所属期刊,投稿总量" in csv and "甲社,期刊甲,1" in csv
        assert "本期有效投稿共 3 个" in html and "期刊数量 2 种" in html
        with ZipFile(BytesIO(admin_client.get(path + "&download=xlsx").data)) as z:
            assert z.testzip() is None
            assert "代理与期刊" in z.read("xl/workbook.xml").decode()
            assert "隐私" not in z.read("xl/sharedStrings.xml").decode()
    args = dict(
        start=DAY,
        end=DAY,
        journal_name="期刊甲",
        partner="甲社",
        status="success",
    )
    page = admin_client.get("/records", query_string=args).text
    assert "共 1 条" in page and "隐私标题0" in page and "隐私标题1" not in page
    exported = admin_client.get("/api/v1/records/export", query_string=args).data.decode("utf-8-sig")
    assert "隐私标题0" in exported and "隐私标题1" not in exported
    blank = admin_client.get(f"/records?start={DAY}&end={DAY}&missing_template=1&unassigned=1").text
    assert "共 1 条" in blank and "隐私标题3" in blank


def test_report_csv_and_excel_keep_the_same_stability_fields(app, admin_client):
    """旧模型没有按条计失败；报表导出不能把固定 0 当成失败数。"""
    with app.app_context():
        db.session.add(record(1))
        db.session.commit()

    # 无尝试历史时不输出稳定性块；有尝试历史时 CSV/Excel 字段一致且不含假“仍失败”。
    csv_text = admin_client.get(f"/reports?day={DAY}&download=csv").data.decode("utf-8-sig")
    assert "仍失败" not in csv_text and "首次成功率" not in csv_text
    from server.app.services.report_excel import attempt_rows
    assert attempt_rows({"attempts": {"covered": 0}}) == []


def test_report_page_actually_shows_attempt_stability(app, admin_client):
    """计算结果和宏都必须到达页面，不能只存在于快照和导出里。"""
    with app.app_context():
        db.session.add(record(1))
        db.session.commit()
    page = admin_client.get(f"/reports?day={DAY}&live=1").text
    assert "生成稳定性" in page and "本期暂无尝试历史" in page


def test_report_counts_use_one_unit_for_submissions(app, admin_client):
    """成功投稿一律论「个」：上下文行、KPI、摘要与版本差异不能各说一套。

    「条」留给明细列表、操作日志、归档文件这类按记录计数的地方；
    同一个 success 数值在报表里换单位，主管会以为是两个口径。
    """
    with app.app_context():
        db.session.add_all([record(1), record(2, name="")])
        db.session.commit()
    page = admin_client.get(f"/reports?day={DAY}&live=1").text
    assert "含未填代理 1 个" in page
    assert "含未填代理 1 条" not in page
    assert "本期有效投稿共 2 个。" in page
    assert "未填合作代理的有效投稿共 1 个。" in page
    # 摘要里描述代理涨跌也按个，不再出现「由 N 条变为 M 条」。
    assert "条变为" not in page and "条降至" not in page


def test_day_version_survives_business_change_and_repeated_save(app, admin_client):
    with app.app_context():
        db.session.add(record(1))
        db.session.commit()
    v1 = report.run_daily(app, DAY)["revision"]
    with app.app_context():
        db.session.add(record(2, template="另一期刊"))
        db.session.commit()
    page = admin_client.get(f"/reports?day={DAY}").text
    assert "归档 1 个" in page and "1 → 2" in page
    history = admin_client.get("/reports/history").text
    assert "归档 1 个" in history and "实时 2 个" in history
    v2 = report.run_daily(app, DAY)["revision"]
    assert v2 != v1
    assert report.run_daily(app, DAY)["revision"] == v2
    assert "2 个版本" in admin_client.get("/reports/history?month=2024-03&kind=day").text
    assert "2 个版本" not in admin_client.get("/reports/history?month=2024-02").text
    path = f"/reports?day={DAY}&version={v1}"
    assert "有效投稿" in admin_client.get(path).text
    assert "1,1,1,0" in admin_client.get(path + "&download=csv").data.decode("utf-8-sig")
    assert "2,1,2,0" in admin_client.get(path + "&live=1&download=csv").data.decode("utf-8-sig")
    assert admin_client.get(f"/reports/week?start={DAY}&version={v1}").status_code == 404


def test_closed_month_archives_and_permissions(app, client, admin_client, admin_csrf):
    with app.app_context():
        viewer = AdminUser(username="report_viewer", role="viewer")
        viewer.set_password("test-access")
        db.session.add_all([viewer, record(1), PartnerProfile(name="甲社", tier="核心")])
        db.session.add_all([record(i, date(2024, 2, 1)) for i in range(10)])
        db.session.commit()
    path = "/reports/month/archive"
    form = {"start": DAY.isoformat()}
    assert admin_client.post(path, data=form).status_code == 403
    assert (
        admin_client.post(path, data={"start": str(business_today())}, headers=admin_csrf).status_code == 400
    )
    page = admin_client.post(path, data=form, headers=admin_csrf, follow_redirects=True).text
    assert "归档于" in page and "核心代理 甲社 从 10 个降至 1 个" in page and "近 12 个月" in page
    assert post_login(client, "report_viewer", "test-access").status_code == 302
    assert "按实时数据存档" not in client.get("/reports/month?month=2024-03").text
    with client.session_transaction() as sess:
        form["_csrf"] = sess["csrf_token"]
    assert client.post(path, data=form).status_code == 403
    assert "data-save-day" not in client.get("/reports").text


def test_open_day_defers_volume_alert_until_closed(app, admin_client, monkeypatch):
    monkeypatch.setattr("server.app.web.periods.business_today", lambda: DAY)
    with app.app_context():
        db.session.add(PartnerProfile(name="甲社", tier="核心"))
        # 对照期是紧邻的前一天（见 report_metrics.previous 的 day 分支），
        # 上期数据必须落在该窗口内，跌幅告警才成立。
        db.session.add_all(record(i, day=DAY - timedelta(days=1)) for i in range(10))
        db.session.add(record(10))
        db.session.commit()
    url = f"/reports?day={DAY}&live=1"
    assert "核心代理 甲社 从 10 个降至 1 个" not in admin_client.get(url).text
    monkeypatch.setattr("server.app.web.periods.business_today", lambda: DAY + timedelta(days=1))
    assert "核心代理 甲社 从 10 个降至 1 个" in admin_client.get(url).text


def test_custom_chart_dates_and_all_print_guide(app, admin_client):
    with app.app_context():
        db.session.add_all(record(i, template=f"模板{i:02d}") for i in range(14))
        db.session.commit()
    url = "/reports/custom?start=2024-02-20&end=2024-03-02&block=2"
    page = admin_client.get(url).text
    assert "<small>02-29</small>" in page and "<small>03-01</small>" in page
    table = page.split('<div class="rp-print-matrix">')[1].split("</table>")[0]
    assert all(f"模板{i:02d}" in table for i in range(14))
    assert "隐私操作人" not in page and "隐私标题" not in page


def test_report_trend_classes_and_empty_share_actions(app, admin_client):
    empty = admin_client.get("/reports?day=2020-01-01&live=1").get_data(as_text=True)
    for button_id in ("copy-report", "rp-image", "rp-pdf", "rp-print"):
        assert f'id="{button_id}" disabled' in empty
    assert "尚未归档" not in empty

    with app.app_context():
        db.session.add_all(record(i) for i in range(2))
        db.session.commit()
    page = admin_client.get("/reports/month?start=2024-03-01&live=1").get_data(as_text=True)
    assert 'class="rp-bars is-daily"' in page
    assert 'class="rp-bars is-monthly"' in page
    assert "每日投稿量" in page and "每月投稿量" in page and "2024-03 · 2 个" in page


def test_history_today_count_uses_all_matching_pages(app, admin_client, monkeypatch):
    monkeypatch.setattr("server.app.routes.records.business_today", lambda: DAY)
    with app.app_context():
        db.session.add_all([record(1), record(2), record(4, day=date(2024, 2, 27))])
        db.session.commit()
    result = admin_client.get("/api/v1/records", query_string={
        "employee": "隐私操作人", "facets": "1", "size": 1, "status": "success",
        "start": "2024-02-27", "end": str(DAY),
    }).get_json()
    assert len(result["items"]) == 1 and result["total"] == 3
    assert result["today_count"] == 2 and result["today"] == str(DAY)


def test_records_period_collision_and_missing_facets(admin_client, monkeypatch):
    # 周日的近七天和本周指向同一组起止日期。
    sunday = date(2024, 3, 3)
    monkeypatch.setattr("server.app.web.record_pages.business_today", lambda: sunday)
    args = dict(start="2024-02-26", end=str(sunday), employee="旧账号", partner="旧代理")
    for key, label in (("week", "本周"), ("7d", "近 7 天")):
        page = admin_client.get("/records", query_string=dict(args, period=key)).text
        dates = page.split('<div class="quick-ranges">')[1].split("</div>")[0]
        assert dates.count('aria-current="page"') == 1
        assert f'aria-current="page">{label}</a>' in dates
        assert 'value="旧代理" selected' in page
        assert 'value="旧账号" selected' in page


def test_submission_matrix_and_failed_only_journals(app, admin_client):
    with app.app_context():
        db.session.add_all([
            record(1), record(2, template="仅失败期刊", error="超时"),
            record(3, name="仅失败代理", error="超时"), record(4, name="", template=""),
        ])
        db.session.commit()
        data = snapshot(DAY, DAY)
    table = submission_table(data)
    assert table["total"] == 2 and table["cells"] == {"甲社": {"期刊甲": 1}, "": {"": 1}}
    assert table["columns"] == [("", 1), ("期刊甲", 1)]
    for path in ["/dashboard", "/reports", "/records", "/template-analysis", "/partners"]:
        page = admin_client.get(path).text
        assert "期刊数据分析系统" in page and "录用记录" in page
        assert not any(word in page for word in ("录用图", "期刊录用", "使用模板", "生成成功率", "模板名称"))
    args = dict(range="custom", start=DAY, end=DAY)
    home = admin_client.get("/dashboard", query_string=args).text
    assert "投稿总量 <strong>2</strong>" in home and "甲社" in home
    matrix_page = admin_client.get("/dashboard", query_string=args).text
    assert "unassigned=1" in matrix_page and "missing_template=1" in matrix_page
    journal_page = admin_client.get("/template-analysis", query_string=dict(args, view="matrix")).text
    assert "仅失败期刊" not in journal_page
