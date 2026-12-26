"""主管首页按成功录用图核对代理、模板、跳转与 CSV。"""
import csv
import io
import json
from datetime import timedelta
from html import unescape
from re import findall
from xml.etree import ElementTree

from server.app.db import db
from server.app.models import PartnerAlias, Record
from server.app.services.records_service import create_record
from server.app.timeutil import business_today


def add(i, name, template, status="success", age=0, deleted=False):
    db.session.add(Record(employee_name="示例", author="作者", title=str(i), partner_name=name,
                          template_name=template, journal_name=template, status=status,
                          work_date=business_today()-timedelta(days=age),
                          is_deleted=deleted))


def overview_metrics(html):
    start = html.index('<section class="ac-metrics"')
    return ElementTree.fromstring(html[start:html.index("</section>", start) + len("</section>")])


def test_overview_rankings_use_all_matching_submissions(app, clean_db, admin_client, admin_csrf):
    with app.app_context():
        for i, (name, title) in enumerate([
            ("A", "J1"), ("A", "J1"), ("A", "J2"), ("B", "J2"), ("B", "J3"),
            ("C", "J1"), ("C", "J3"), ("D", "J4"),
        ]):
            add(i, name, title)
        for i in range(5):
            add(20+i, "", "")
            add(30+i, "上期", "上期刊", age=1)
            add(40+i, "失败", "失败刊", status="failed")
            add(50+i, "已删", "已删刊", deleted=True)
        db.session.commit()

    pins = [dict(kind="partner", name="D"), dict(kind="journal", name="J4")]
    try:
        for pin in pins:
            assert admin_client.post("/dashboard/pins", data={**pin, "on": "1"}, headers=admin_csrf).json["ok"]
        for path in ("/dashboard", "/dashboard?partial=1&layout=list&dir=asc&measure=delta",
                     "/dashboard?layout=matrix&by=J4&measure=share"):
            metrics = overview_metrics(admin_client.get(path).text)
            assert [m.get("data-value") for m in metrics] == ["13", "4", "4"]
            assert len(metrics.findall('.//svg[@data-metric="success"]')) == 1
            for label, names in (("合作代理排名", ["A", "B", "C"]), ("热门期刊", ["J1", "J2", "J3"])):
                links = metrics.findall(f'./article[@aria-label="{label}"]//a')
                assert [a.findtext('span[@class="ac-rank-name"]') for a in links] == names
                assert [a.findtext('span[@class="ac-place"]') for a in links] == ["1", "2", "2"]
                assert [a.findtext("b") for a in links] == ["3 个", "2 个", "2 个"]
                assert all(a.get("aria-haspopup") == "dialog" for a in links)
    finally:
        for pin in pins:
            admin_client.post("/dashboard/pins", data={**pin, "on": "0"}, headers=admin_csrf)


def test_overview_empty_and_missing_names_never_create_rankings(app, clean_db, admin_client):
    path = "/dashboard?partial=1"
    empty = admin_client.get(path)
    assert "合作代理排名" in empty.text and "热门期刊" in empty.text
    assert not overview_metrics(empty.text).findall(".//li/a")
    assert not overview_metrics(empty.text).findall('.//a[@class="ac-spark-link"]')
    with app.app_context():
        add(1, "昨天", "历史刊", age=1)
        add(2, "", "")
        db.session.commit()
    current = admin_client.get(path, headers={"If-None-Match": empty.headers["ETag"]})
    metrics = overview_metrics(current.text)
    assert [m.get("data-value") for m in metrics] == ["1", "0", "0"]
    assert not metrics.findall(".//li/a")
    assert "昨日全天 1 个" in "".join(metrics.itertext())
    filtered = overview_metrics(admin_client.get(path + "&q=昨天").text)
    assert [m.get("data-value") for m in filtered] == ["0", "0", "0"]
    assert not filtered.findall(".//li/a")
    assert "昨天" not in "".join(filtered.itertext())
    assert "近 7 天趋势" in filtered.find('.//a[@class="ac-spark-link"]').text
    unmatched = overview_metrics(admin_client.get(path + "&q=无匹配").text)
    assert not unmatched.findall(".//a")


def test_home_defaults_to_business_today_and_accepts_explicit_dates(app, clean_db, admin_client):
    today = business_today()
    yesterday = today - timedelta(days=1)
    with app.app_context():
        add(1, "今日代理", "通知")
        add(2, "昨日代理", "通知", age=1)
        add(3, "更早代理", "通知", age=2)
        db.session.commit()
    page = admin_client.get("/", follow_redirects=True).text
    assert f'data-range="today" data-start="{today}" data-end="{today}"' in page
    assert "今日代理" in page and "昨日代理" not in page
    assert '<h1 id="ac-heading">数据总览</h1>' in page
    assert '<title>数据总览' in page
    assert 'id="ac-custom"' in page and "回到今天" in page
    for path in ("/dashboard?partial=1", "/dashboard?download=csv", "/dashboard?layout=list&q=代理"):
        result = admin_client.get(path).text
        assert "今日代理" in result and "昨日代理" not in result
    custom = dict(range="custom", start=yesterday, end=yesterday)
    single = admin_client.get("/dashboard", query_string=custom).text
    assert "昨日代理" in single and "今日代理" not in single and "更早代理" not in single
    custom["end"] = today
    period = admin_client.get("/dashboard", query_string=custom).text
    assert "投稿总量 <strong>2</strong>" in period and "更早代理" not in period
    assert "投稿总量 <strong>3</strong>" in admin_client.get("/dashboard?range=7d").text


def test_sidebar_keeps_the_visible_date_range(admin_client):
    page = admin_client.get(
        "/dashboard?range=custom&start=2026-12-01&end=2026-12-10"
    ).get_data(as_text=True)
    assert "start=2026-12-01&amp;end=2026-12-10" in page
    assert "/partners?start=2026-12-01&amp;end=2026-12-10" in page
    assert "/template-analysis?range=custom&amp;start=2026-12-01&amp;end=2026-12-10" in page
    assert "/records?start=2026-12-01&amp;end=2026-12-10" in page
    assert "/reports/custom?start=2026-12-01&amp;end=2026-12-10" in page
    single = admin_client.get(
        "/dashboard",
        query_string={"range": "custom", "start": "2026-12-10", "end": "2026-12-10"},
    ).get_data(as_text=True)
    assert "/reports?day=2026-12-10" in single


def test_sidebar_uses_exact_record_date_for_generation_event_link(app, clean_db, admin_client):
    from server.app.models import Record

    day = business_today() - timedelta(days=20)
    with app.app_context():
        record = Record(
            work_date=day, employee_name="编辑", author="作者", title="早日期稿件",
            template_name="通知", partner_name="期刊", status="success",
        )
        db.session.add(record)
        db.session.commit()
        record_id = record.id

    page = admin_client.get(f"/records?record_id={record_id}").get_data(as_text=True)
    assert f"/partners?start={day}&amp;end={day}" in page
    assert f"/template-analysis?range=custom&amp;start={day}&amp;end={day}" in page
    assert f"/reports?day={day}" in page


def test_default_period_reports_share_their_actual_dates(admin_client):
    for path in ("/reports/week", "/reports/month"):
        page = admin_client.get(path).get_data(as_text=True)
        assert "?range=custom&amp;start=" in page
        assert "?start=" in page
        assert "/records?start=" in page


def test_navigation_offers_a_mobile_more_menu(admin_client):
    page = admin_client.get("/dashboard").get_data(as_text=True)
    assert 'class="nav-more"' in page
    assert 'id="nav-health-more"' in page


def test_login_only_claims_https_when_the_request_is_secure(client):
    plain = client.get("/login").get_data(as_text=True)
    assert "已加密" not in plain and "当前设备使用安全会话" not in plain and "安全登录" not in plain
    secure = client.get("/login", base_url="https://localhost").get_data(as_text=True)
    assert "通过 HTTPS 加密连接" in secure


def test_home_pairs_and_search(app, clean_db, admin_client):
    with app.app_context():
        add(1,"甲社","通知&书")
        add(2,"甲旧称","通知&书")
        add(3,"甲社","其他")
        add(4,"甲社","通知&书","failed")
        add(5,"乙社","通知&书",deleted=True)
        add(6,"乙社","通知&书",age=7)
        add(7,"","未署名")
        db.session.add(PartnerAlias(alias="甲旧称",canonical="甲社"))
        db.session.commit()
    try:
        page = admin_client.get("/dashboard").text
        assert "通知&amp;书 合计 2 个" in page and "投稿总量 <strong>4</strong>" in page
        assert "甲社 合计 3 个" in admin_client.get("/dashboard?layout=list").text
        assert "甲社 · 通知&amp;书 2 个" in page and "乙社" not in page
        assert "未填合作代理 · 未署名 1 个" in page
        records = [unescape(link) for link in findall('href="(/records[?][^"]+)"', page)]
        link = next(s for s in records if "partner=" in s and "journal_name=" in s)
        assert "status=success" in link and "共 2 条" in admin_client.get(link).text
        missing = next(s for s in records if "unassigned=1" in s and "journal_name=" in s)
        assert "共 1 条" in admin_client.get(missing).text
        result = admin_client.get("/dashboard",query_string={"q":"通知"}).text
        assert "投稿总量 <strong>2</strong>" in result and "未署名" not in result
        args = dict(q="通知",download="csv",range="30d")
        export = admin_client.get("/dashboard",query_string=args)
        rows = list(csv.reader(io.StringIO(export.data.decode("utf-8-sig"))))
        assert [r[2:] for r in rows[1:]] == [["甲社","通知&书","2"],["乙社","通知&书","1"]]
    finally:
        with app.app_context():
            PartnerAlias.query.filter_by(alias="甲旧称").delete()
            db.session.commit()


def test_journal_rows_only_show_current_client_submissions(app, clean_db, client, admin_client):
    from tests.conftest import API_KEY

    for i, (name, title) in enumerate([("甲社", "教育研究"), ("乙社", "教育研究"),
                                       ("乙社", "教育研究"), ("甲社", "科技"), ("", "教育研究")]):
        response = client.post("/api/v1/records", headers={"X-API-Key": API_KEY}, data={
            "employee_name": "编辑", "author": "作者", "title": f"稿件{i}",
            "template_name": title, "journal_name": title, "partner_name": name,
        })
        assert response.status_code == 201
    with app.app_context():
        add(20, "上期社", "教育研究", age=1)
        add(21, "乙社", "科技", age=1)
        add(22, "未成功", "科技", status="failed")
        add(23, "已删除", "教育研究", deleted=True)
        db.session.commit()

    page = admin_client.get("/dashboard").text
    assert page.count('name="q"') == 1
    assert findall(r'<tr data-journal="([^"]*)"', page) == ["教育研究", "科技"]
    first, second = findall(r'(?s)<tr data-journal="[^"]*".*?</tr>', page)
    assert '教育研究 合计 4 个' in first and '2 家' in first
    assert first.index("乙社 · 教育研究 2 个") < first.index("甲社 · 教育研究 1 个")
    assert "未填合作代理 · 教育研究 1 个" in first and '未填代理 1 个' in page
    assert "甲社 · 科技 1 个" in second and "乙社" not in second
    assert not any(name in page for name in ("上期社", "未成功", "已删除"))
    assert "教育研究 合计 4 个，占比 80.0%" in admin_client.get("/dashboard?measure=share").text
    assert "科技 合计 1 个，增减量 0" in admin_client.get("/dashboard?measure=delta").text
    assert findall(r'<tr data-journal="([^"]*)"', admin_client.get("/dashboard?dir=asc").text) == ["科技", "教育研究"]
    for path in findall('href="(/(?:template-analysis|partners)[?][^"]*name=[^"]+)"', first):
        assert admin_client.get(unescape(path)).status_code == 200


def test_journal_drilldown_preserves_search_alias_and_date(app, clean_db, admin_client):
    with app.app_context():
        db.session.add(PartnerAlias(alias="前身", canonical="甲%_社"))
        add(1, "前身", "A&B")
        add(2, "甲%_社", "A&B", age=2)
        add(3, "乙%_社", "A&B")
        add(4, "甲XY社", "A&B")
        add(5, "甲%_社", "另一刊")
        add(6, "甲%_社", "A&B", age=7)
        add(7, "甲XY社", "A&B", age=7)
        db.session.commit()
    try:
        page = admin_client.get("/dashboard", query_string={"range": "7d", "q": "%_"}).text
        assert "甲%_社 · A&amp;B 2 个" in page and "前身" not in page
        ranked = overview_metrics(page).findall(".//li/a")
        # 匹配代理的全部期刊都应入榜，但整刊回查只限这两个代理。
        assert [a.findtext('span[@class="ac-rank-name"]') for a in ranked] == ["甲%_社", "乙%_社", "A&B", "另一刊"]
        for link, count in zip(ranked, [3, 1, 3, 1]):
            assert link.findtext("b") == f"{count} 个"
            preview = admin_client.get(link.get("href") + "&preview=1")
            assert f"显示 {count} / {count} 条" in preview.text and "数据已变化" not in preview.text
        links = [unescape(link) for link in findall('href="(/records[?][^"]+)"', page)]
        path = ranked[2].get("href")
        assert links.count(path) == 2
        assert "overview_q=" in path and "journal_name=" in path and "unassigned" not in path
        detail = admin_client.get(path).text
        assert "共 3 条" in detail and "每日投稿次数" in detail
        preview = admin_client.get(path + "&preview=1")
        assert preview.status_code == 200 and preview.cache_control.no_store
        assert "显示 3 / 3 条" in preview.text and "甲XY社" not in preview.text
        assert "<strong>1 个" in preview.text and "未填合作代理" not in preview.text
        assert admin_client.get(path.replace("status=success", "status=failed") + "&preview=1").status_code == 400
        no_scope = dict(start=business_today(), end=business_today(), status="success", expected=4, preview=1)
        assert admin_client.get("/records", query_string=no_scope).status_code == 400
    finally:
        with app.app_context():
            PartnerAlias.query.filter_by(alias="前身").delete()
            db.session.commit()


def test_journals_group_before_pagination_and_export_all(app, clean_db, admin_client):
    with app.app_context():
        for i in range(45):
            add(i, f"编辑部{i:02}", "合刊")
            add(100+i, "单刊社", f"杂志{i:02}")
        db.session.commit()
    page = admin_client.get("/dashboard?partial=1").text
    assert 'aria-label="期刊分页"' in page
    assert page.count('<tr data-journal=') == 40 and "合刊 合计 45 个" in page
    assert "编辑部44 · 合刊 1 个" in page and "杂志39 合计" not in page
    second = admin_client.get("/dashboard?page=2").text
    assert second.count('<tr data-journal=') == 6 and "杂志39 合计" in second
    assert "合刊 合计" not in second and "投稿总量 <strong>90</strong>" in second
    assert [ElementTree.tostring(m) for m in overview_metrics(page)[1:]] == [
        ElementTree.tostring(m) for m in overview_metrics(second)[1:]]
    assert [m.findtext(".//a/b") for m in overview_metrics(second)[1:]] == ["45 个", "45 个"]
    export = unescape(findall('data-export="([^"]+)"', second)[0])
    assert len(admin_client.get(export).text.splitlines()) == 91
    assert "ac-list" in admin_client.get("/dashboard?layout=list").text


def test_home_refresh_layout_and_pages(app, clean_db, client, admin_client):
    assert client.get("/dashboard?download=csv").status_code == 302
    assert client.get("/dashboard?partial=1").status_code == 302
    path = "/dashboard?partial=1"
    first = admin_client.get(path)
    assert "等待首条录用记录" in first.text
    headers = {"If-None-Match":first.headers["ETag"]}
    assert admin_client.get(path,headers=headers).status_code == 304
    with app.app_context():
        for i in range(43):
            add(i,f"编辑部{i:02}",f"模板{i%9}")
        db.session.commit()
    updated = admin_client.get(path,headers=headers)
    assert updated.status_code == 200 and updated.text.count('<tr data-journal=') == 9
    assert "编辑部42" in updated.text and "下一页" not in updated.text
    listing = admin_client.get("/dashboard?layout=list").text
    assert "ac-list" in listing and "下一页" in listing and "编辑部42" not in listing
    assert "编辑部42" in admin_client.get("/dashboard?layout=list&page=2").text
    assert "ac-matrix" in admin_client.get("/dashboard?layout=matrix").text
    assert len(admin_client.get("/dashboard?download=csv").text.splitlines()) == 44


def test_only_failures_have_no_acceptance(app, clean_db, admin_client):
    with app.app_context():
        add(1,"失败代理","失败模板","failed")
        db.session.commit()
    page = admin_client.get("/dashboard").text
    assert "本期暂无生成成功的录用记录" in page and "失败模板" not in page
    assert "等待首条录用记录" not in page


def test_all_pages_sort_and_csv_use_the_same_totals(app, clean_db, admin_client):
    with app.app_context():
        for i in range(45):
            add(i, f"代理{i:02}", "常规")
        for i in range(4):
            add(100+i, "代理44", "专刊")
        add(200, "代理01", "专刊")
        add(201, "", "专刊")
        add(202, "代理01", "专刊", "failed")
        add(203, "代理01", "专刊", deleted=True)
        add(204, "代理01", "专刊", age=7)
        db.session.commit()
    args = {"layout": "matrix", "by": "专刊", "dir": "asc"}
    first = admin_client.get("/dashboard", query_string=args).text
    assert 'aria-sort="ascending"' in first
    assert findall('data-partner="([^"]*)"', first)[0] == "代理00"
    second = admin_client.get("/dashboard", query_string={**args, "page": 2}).text
    assert findall('data-partner="([^"]*)"', second)[-3:] == ["代理01", "代理44", ""]
    for html in [first, second]:
        assert "投稿总量 <strong>51</strong>" in html
        assert "合作代理 <b>45</b>" in html and "未填代理 1 个" in html
        assert "<span>专刊</span><b" in html and "<small>6 个</small>" in html
        assert "<small>45 个</small>" in html
    desc = admin_client.get("/dashboard", query_string={"layout": "matrix", "by": "专刊"}).text
    assert findall('data-partner="([^"]*)"', desc)[:2] == ["代理44", "代理01"]
    export = unescape(findall('id="export-overview" href="([^"]+)"', second)[0])
    data = list(csv.reader(io.StringIO(admin_client.get(export).data.decode("utf-8-sig"))))[1:]
    assert len(data) == 48
    assert sum(int(row[-1]) for row in data) == 51
    assert sum(int(row[-1]) for row in data if row[3] == "专刊") == 6


def test_csv_rechecks_pair_changes_even_when_total_unchanged(app, clean_db, admin_client):
    with app.app_context():
        add(1, "分社", "初版")
        db.session.commit()
    page = admin_client.get("/dashboard").text
    path = unescape(findall('id="export-overview" href="([^"]+)"', page)[0])
    with app.app_context():
        # 首页按“所属期刊”汇总；只改 PSD 名（期刊时间）不应改变整刊统计。
        Record.query.one().journal_name = "新版"
        db.session.commit()
    changed = admin_client.get(path, follow_redirects=True)
    assert changed.mimetype == "text/html" and "请核对更新后的数字再导出" in changed.text
    assert "分社 · 新版 1 个" in changed.text
    path = unescape(findall('id="export-overview" href="([^"]+)"', changed.text)[0])
    assert "分社,新版,1" in admin_client.get(path).text


def test_failure_does_not_become_business_data_and_success_counts_once(app, clean_db, admin_client):
    args = dict(work_date=business_today(), employee_name="编辑", template_id="x", template_name="模板",
                journal_name="模板",
                partner_name="期刊", author="作者", title="同一篇", client_machine="电脑", ps_version=None,
                processing_ms=300, warnings=[], upload=None)
    with app.app_context():
        try:
            create_record(**args, status="failed", error_message="超时")
        except ValueError:
            pass
        else:
            raise AssertionError("业务记录服务不应接受失败状态")
    first = admin_client.get("/dashboard?partial=1")
    assert "ac-failed" not in first.text and "生成失败" not in first.text
    with app.app_context():
        assert create_record(**args, status="success", error_message=None).id > 0
    result = admin_client.get("/dashboard?partial=1", headers={"If-None-Match": first.headers["ETag"]})
    assert "期刊 · 模板 1 个" in result.text
    unchanged = admin_client.get("/dashboard?partial=1", headers={"If-None-Match": result.headers["ETag"]})
    assert unchanged.status_code == 304 and unchanged.headers.get("X-Overview-Checked")


def test_filtered_rows_and_missing_fields_have_precise_links(app, clean_db, admin_client):
    with app.app_context():
        add(1, "", "")
        add(2, "甲", "A%_")
        add(3, "甲", "A2")
        add(4, "甲", "B")
        add(5, "乙", "A%_", age=6)
        db.session.commit()
    page = admin_client.get("/dashboard", query_string={"by": ""}).text
    empty = next(unescape(link) for link in findall('href="(/records[?][^"]+)"', page)
                 if "unassigned=1" in link and "missing_template=1" in link)
    assert "共 1 条" in admin_client.get(empty).text
    single = admin_client.get("/dashboard", query_string={"layout": "list", "q": "%_", "range": "7d"}).text
    assert "匹配投稿总量 <strong>2</strong>" in single
    links = [link for link in findall('href="(/records[?][^"]+)"', single) if "start=" in link]
    # 两个代理榜入口、一个期刊榜入口、四个表格入口，外加侧栏的记录入口。
    assert len(links) == 8 and links[0] == "/records?start=" + str(business_today() - timedelta(days=6)) + "&amp;end=" + str(business_today())
    for link in links:
        if "expected=" in link:
            expected = 2 if "journal_name=" in link and "partner=" not in link else 1
            assert f"expected={expected}" in link and f"共 {expected} 条" in admin_client.get(unescape(link)).text
    partial = admin_client.get("/dashboard?layout=list&range=7d&q=a").text
    assert "匹配投稿总量 <strong>3</strong>" in partial
    links = [unescape(link) for link in findall('href="(/records[?][^"]+)"', partial) if "expected=" in link]
    assert all("journal_name=" in link or "overview_q=" in link for link in links)
    group = next(link for link in links if "overview_q=" in link)
    assert "共 2 条" in admin_client.get(group).text


def test_health_reconciles_each_cell_even_if_both_margins_match(app, clean_db, monkeypatch):
    from server.app.services import data_health

    with app.app_context():
        day = business_today()
        add(1, "甲社旧称", "模板甲")
        add(2, "乙社", "模板乙")
        add(3, "", "模板乙")
        add(4, "甲社", "模板甲", "failed")
        add(5, "甲社", "模板乙", deleted=True)
        db.session.add(PartnerAlias(alias="甲社旧称", canonical="甲社"))
        db.session.commit()
        try:
            assert not data_health.reconcile(day, day)["differences"]
            matrix, totals, latest = data_health.acceptance_counts(day, day)
            # 互换等量的两份投稿，行合计、列合计、总计全部不变。
            matrix["甲社"], matrix["乙社"] = matrix["乙社"], matrix["甲社"]
            monkeypatch.setattr(data_health, "acceptance_counts", lambda a, b: (matrix, totals, latest))
            assert data_health.reconcile(day, day)["differences"] == ["首页代理与期刊投稿次数"]
        finally:
            PartnerAlias.query.filter_by(alias="甲社旧称").delete()
            db.session.commit()


def test_daily_detail_counts_all_pages_and_warns_on_new_upload(app, clean_db, admin_client):
    with app.app_context():
        for i in range(23):
            add(i, "甲社", "教育", age=i % 2)
        add(30, "甲社", "教育", "failed")
        add(31, "乙社", "教育")
        add(32, "甲社", "其他")
        db.session.commit()
    page = admin_client.get("/dashboard?range=7d").text
    detail = next(unescape(link) for link in findall('href="(/records[?][^"]+)"', page)
                  if "expected=23" in link and "journal_name=" in link)
    first = admin_client.get(detail).text
    assert "共 23 条" in first and "第 1 / 2 页" in first
    assert f'{business_today()} 投稿 12 个' in first
    assert f'{business_today()-timedelta(days=1)} 投稿 11 个' in first
    assert "请刷新首页核对" not in first
    with app.app_context():
        add(33, "甲社", "教育")
        db.session.commit()
    updated = admin_client.get(detail).text
    assert "首页的 23 个与当前的 24 个有差异" in updated
    assert f'{business_today()} 投稿 13 个' in updated


def test_journal_trends_match_partner_totals_and_csv(app, clean_db, admin_client):
    journal = "科技 & 教育'刊"
    with app.app_context():
        db.session.add(PartnerAlias(alias="东社旧称", canonical="东社"))
        add(1, "东社", journal)
        add(2, "东社旧称", journal, age=1)
        add(3, "东社", "经济", age=6)
        add(4, "东社", "经济", age=7)
        add(5, "东社", journal, age=13)
        add(6, "东社", journal, age=14)
        add(7, "东社", journal, status="failed")
        add(8, "东社", journal, deleted=True)
        add(9, "西社", journal)
        add(10, "", "")
        db.session.commit()
    try:
        page = admin_client.get("/dashboard?range=7d&layout=list").text
        assert "生成成功率" not in page and "录用合计" not in page and "使用模板" not in page
        assert "<details class=\"ac-board ac-analysis\"" in page
        assert "ac-mobile-tools" in page and "日期与搜索" in page
        assert "展开分析" in page and "投稿趋势" in page and "期刊投稿分布" in page
        assert "东社 合计 3 个" in page and "东社旧称" not in page
        assert "投稿总量 <strong>5</strong>" in page
        assert findall(r'ac-value">\s*([\d,]+)<small>', page) == ["5", "2", "2"]
        history = json.loads(findall(r"""data-partner="东社" data-history='([^']+)'""", page)[0])
        assert sorted(history[journal]) == [[-7, 1], [5, 1], [6, 1]]
        assert sorted(history["经济"]) == [[-1, 1], [0, 1]]
        points = json.loads(unescape(findall(r'data-series="([^"]+)"', page)[0]))
        assert [p["success"] for p in points] == [1, 0, 0, 0, 0, 1, 3]
        assert [p["prior"] for p in points] == [1, 0, 0, 0, 0, 0, 1]
        assert "failed" not in points[-1]
        filtered = admin_client.get("/dashboard?range=7d&layout=list&q=科技&partial=1").text
        assert "经济" not in filtered and "东社 合计 2 个" in filtered
        assert "匹配投稿总量 <strong>3</strong>" in filtered
        export = unescape(findall('data-export="([^"]+)"', filtered)[0])
        data = list(csv.reader(io.StringIO(admin_client.get(export).data.decode("utf-8-sig"))))
        assert data[0][2:] == ["合作代理", "所属期刊", "投稿总量"]
        assert [r[2:] for r in data[1:]] == [["东社", journal, "2"], ["西社", journal, "1"]]
    finally:
        with app.app_context():
            PartnerAlias.query.filter_by(alias="东社旧称").delete()
            db.session.commit()


def test_daily_trend_window_does_not_inflate_selected_day(app, clean_db, admin_client):
    with app.app_context():
        for i in range(14):
            add(i, "东社", "教育", age=i)
        add(15, "东社", "教育", age=1)
        db.session.commit()
    path = "/dashboard?partial=1"
    response = admin_client.get(path)
    assert "投稿总量 <strong>1</strong>" in response.text
    assert "昨日全天 2 个" in response.text and "↓ 1 个" not in response.text
    closed = admin_client.get("/dashboard?range=yesterday&partial=1").text
    assert "较前天" in closed and "↑ 1 个" in closed
    series = json.loads(unescape(findall(r'data-series="([^"]+)"', response.text)[0]))
    assert len(series) == 7 and series[-1]["day"] == str(business_today())
    assert series[-1]["success"] == 1 and series[-2]["success"] == 2
    with app.app_context():
        add(16, "东社", "教育", age=7)
        db.session.commit()
    updated = admin_client.get(path, headers={"If-None-Match": response.headers["ETag"]})
    assert updated.status_code == 200
    assert "投稿总量 <strong>1</strong>" in updated.text
    assert json.loads(unescape(findall(r'data-series="([^"]+)"', updated.text)[0]))[-1]["prior"] == 2


def test_overview_modes_exclude_prior_only_pairs_even_for_delta(app, clean_db, admin_client):
    with app.app_context():
        add(1, "甲", "教育")
        add(2, "甲", "科学")
        add(3, "乙", "教育")
        add(4, "", "教育")
        add(5, "甲", "教育", age=1)
        add(6, "甲", "已停刊", age=1)
        add(7, "旧代理", "已停刊", age=1)
        add(8, "乙", "教育", age=2)
        add(9, "甲", "科学", status="failed")
        add(10, "甲", "科学", deleted=True)
        db.session.commit()
    share = admin_client.get("/dashboard?measure=share").text
    assert "教育 合计 3 个，占比 75.0%" in share
    assert "甲 合计 2 个，占比 50.0%" in admin_client.get("/dashboard?layout=list&measure=share").text
    assert "甲 · 教育 1 个，占比 25.0%" in share
    assert "甲 · 教育 1 个，占比 33.3%" in admin_client.get("/dashboard?measure=share&q=教育").text
    delta = admin_client.get("/dashboard?measure=delta").text
    for layout in ("journal", "list", "matrix"):
        result = admin_client.get(f"/dashboard?layout={layout}&measure=delta").text
        assert "旧代理" not in result and "已停刊" not in result and "expected=0" not in result
    assert "甲 · 教育 1 个，增减量 0" in delta
    assert "甲 · 科学 1 个，增减量 +1" in delta
    assert "教育 合计 3 个，增减量 +2" in delta
    assert "昨日全天 3 个" in delta and "成功投稿共 4 个" in delta
    assert "合作代理 <b>2</b>" in delta and "期刊数量" in delta
    path = unescape(findall('data-export="([^"]+)"', delta)[0])
    result = admin_client.get(path).data.decode("utf-8-sig")
    assert "已停刊" not in result and "旧代理" not in result
    assert sum(int(r[-1]) for r in list(csv.reader(io.StringIO(result)))[1:]) == 4
    empty = admin_client.get("/dashboard?measure=delta&q=已停刊").text
    assert "没有匹配的代理或期刊" in empty and "成功投稿共 0 个" in empty
    assert 'data-received=""' in empty


def test_drawer_filtered_scope_aliases_and_updates(app, clean_db, admin_client, client):
    with app.app_context():
        db.session.add(PartnerAlias(alias="旧出版社", canonical="新出版社"))
        for i in range(13):
            add(i, "旧出版社" if i % 2 else "新出版社", "A%_&" + str(i % 2))
        add("A%_&", "新出版社", "无关期刊")
        add(14, "新出版社", "A%_&3", age=1)
        add(15, "新出版社", "AXY&3", age=1)
        add(16, "新出版社", "A%_&4", deleted=True)
        add(17, "新出版社", "A%_&4", status="failed")
        add(18, "新出版社", "其他", status="failed")
        db.session.commit()
    try:
        page = admin_client.get("/dashboard", query_string={"layout": "list", "q": "a%_&"}).text
        links = [unescape(s) for s in findall('href="(/records[?][^"]+)"', page)]
        assert not any("status=failed" in s for s in links)
        path = next(s for s in links if "expected=13" in s)
        assert path == overview_metrics(page).find(".//li/a").get("href")
        assert "overview_q=" in path and "共 13 条" in admin_client.get(path).text
        preview = path + "&preview=1"
        assert client.get(preview).status_code == 302
        response = admin_client.get(preview)
        assert response.cache_control.no_store
        assert "显示 10 / 13 条" in response.text and "<strong>1 个" in response.text
        assert "无关期刊" not in response.text and "数据已变化" not in response.text
        assert admin_client.get(preview.replace("status=success","status=failed")).status_code == 400
        with app.app_context():
            add(19, "旧出版社", "A%_&")
            db.session.commit()
        assert "首页为 13 个，当前为 14 个" in admin_client.get(preview).text
        export = admin_client.get(path.replace("/records?", "/api/v1/records/export?"))
        assert export.status_code == 200 and "无关期刊" not in export.text
        assert len(list(csv.reader(io.StringIO(export.text)))) == 15
    finally:
        with app.app_context():
            PartnerAlias.query.filter_by(alias="旧出版社").delete()
            db.session.commit()


def test_pins_are_personal_across_pages_and_watch_is_current(app, clean_db, admin_client, admin_csrf, client):
    from server.app.models import AdminUser, ClientSync, OverviewPin
    from tests.conftest import post_login

    with app.app_context():
        viewer = AdminUser(username="overview_viewer", role="viewer")
        viewer.set_password("test-viewer-123")
        db.session.add(viewer)
        db.session.add(ClientSync(device="pin-test", employee="甲", machine="设备", pending=1, dead=0, unsynced=0))
        for i in range(42):
            add(i, f"编辑部{i:02}", "主刊")
        add(100, "编辑部41", "前周刊", age=7)
        add(101, "编辑部41", "主刊", age=7)
        add(102, "编辑部41", "主刊", age=7, deleted=True)
        add(103, "编辑部41", "主刊", status="failed")
        add(104, "编辑部01", "专刊")
        db.session.commit()
    path = "/dashboard/pins"
    pin = dict(kind="partner", name="编辑部41", on="1")
    try:
        assert client.post(path, data=pin).status_code == 302
        assert admin_client.post(path, data=pin).status_code == 403
        for _ in range(2):
            assert admin_client.post(path, data=pin, headers=admin_csrf).json["ok"]
        assert admin_client.post(path, data=dict(kind="journal", name="专刊", on="1"), headers=admin_csrf).json["ok"]
        assert admin_client.post(path, data={**pin, "name":"不存在"}, headers=admin_csrf).status_code == 409
        assert findall('<tr data-journal="([^"]+)"', admin_client.get("/dashboard").text)[0] == "专刊"
        page = admin_client.get("/dashboard?layout=list").text
        assert findall('data-partner="([^"]*)"', page)[0] == "编辑部41"
        assert 'data-fixed="1"' in page and "设备有待传" in page
        assert "期刊中，主刊 投稿量第一" in page
        detail = admin_client.get("/dashboard?range=yesterday&q=无匹配").text
        assert "今日 <b>1</b> 个 · 本周 <b>1</b> 个" in detail
        assert "前周刊 -1 个" in detail and "主刊 -1 个" not in detail
        assert "成功投稿共 0 个" in detail
        assert post_login(client, "overview_viewer", "test-viewer-123").status_code == 302
        other = client.get("/dashboard?layout=list").text
        assert 'data-fixed="0"' in other and "设备有待传" not in other and 'id="ac-sync"' not in other
        assert "编辑部41" not in other
        assert admin_client.post(path, data={**pin,"on":"0"}, headers=admin_csrf).json["ok"]
        assert "编辑部41" not in admin_client.get("/dashboard?layout=list").text
    finally:
        with app.app_context():
            OverviewPin.query.delete()
            ClientSync.query.filter_by(device="pin-test").delete()
            AdminUser.query.filter_by(username="overview_viewer").delete()
            db.session.commit()


def test_overview_multiday_and_retired_analysis_route(app, clean_db, admin_client):
    today = business_today()
    with app.app_context():
        for i in (0, 6, 7, 13, 14):
            add(i, "合作社", "期刊", age=i)
        db.session.commit()
    page = admin_client.get("/dashboard?range=7d&measure=delta").text
    assert "上期完整区间 2 个" in page and "期刊 合计 2 个，增减量 0" in page
    assert f"{today-timedelta(days=13)} 至 {today-timedelta(days=7)}" in page
    assert admin_client.get("/dashboard/analysis?range=today").status_code == 404
    assert admin_client.get("/api/v1/stats/overview").status_code == 404


def test_preview_image_and_missing_names(app, clean_db, admin_client, client, sample_image):
    from tests.conftest import API_KEY
    res = client.post("/api/v1/records", headers={"X-API-Key": API_KEY}, data={
        "employee_name":"编辑", "template_name":"学术", "journal_name":"学术", "title":"录用图片", "author":"作者",
        "image":(sample_image(), "cover.png"),
    })
    assert res.status_code == 201
    with app.app_context():
        add(9, "", "", age=1)
        db.session.commit()
    page = admin_client.get("/dashboard").text
    links = [unescape(link) for link in findall('href="(/records[?][^"]+)"', page)]
    single = next(link for link in links if "unassigned=1" in link and "journal_name=" in link)
    response = admin_client.get(single + "&preview=1")
    assert "未填合作代理 · 学术" in response.text and "录用图片" in response.text
    assert "<strong>0 个" in response.text
    thumb = findall('src="([^"]+)"',response.text)[0]
    assert "thumb=1" in thumb and admin_client.get(thumb).mimetype.startswith("image/")
    assert client.get(thumb).status_code == 401


def test_midnight_custom_period_becomes_closed(app, clean_db, admin_client, monkeypatch):
    from server.app.web import acceptance
    from server.app.services import time_range as ranges

    today = business_today()
    with app.app_context():
        add(1, "明日社", "学术")
        add(2, "明日社", "学术", age=1)
        add(3, "明日社", "学术", age=1)
        db.session.commit()
    custom = dict(start=today, end=today, range="custom", partial="1")
    response = admin_client.get("/dashboard", query_string=custom)
    assert "昨日全天 2 个" in response.text
    next_day = today + timedelta(days=1)
    for module in (acceptance, ranges):
        monkeypatch.setattr(module, "business_today", lambda: next_day)
    after = admin_client.get("/dashboard", query_string=custom, headers={"If-None-Match":response.headers["ETag"]})
    assert after.status_code == 200 and "↓ 1 个" in after.text
    assert "昨日全天" not in after.text and f'data-today="{next_day}"' in after.text
    assert "昨日全天 1 个" in admin_client.get("/dashboard?partial=1").text
