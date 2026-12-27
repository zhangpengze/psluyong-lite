"""主管工作区跨页口径与明细回查。"""
from datetime import timedelta
from xml.etree import ElementTree

from server.app.db import db
from server.app.models import Record
from server.app.timeutil import business_today


def seed(app):
    end = business_today()
    with app.app_context():
        for i, (age, partner, template, status) in enumerate([
            (0, "甲&乙", "通知 A", "success"), (1, "甲&乙", "通知 A", "failed"),
            (0, "", "通知 B", "success"), (7, "甲&乙", "通知 A", "success"),
            (80, "旧社", "旧模板", "success"), (0, "删除", "删除", "success"),
        ]):
            db.session.add(Record(work_date=end-timedelta(days=age), employee_name="编辑",
                           template_name=template, journal_name=template, partner_name=partner, title=str(i), status=status,
                           error_message="模板占位文字 私密路径", processing_ms=(i+1)*1000,
                           is_deleted=partner=="删除"))
        db.session.commit()
    return end


def test_template_views(app, admin_client, client, clean_db):
    today = seed(app)
    assert client.get("/template-analysis").status_code == 302
    listing = admin_client.get("/template-analysis").text
    assert "通知 A" in listing and "1.0 / 1.0" in listing and "私密路径" not in listing
    idle = admin_client.get("/template-analysis?view=idle").text
    assert "旧模板" in idle and "通知 A" not in idle
    journal_list = admin_client.get("/template-analysis?view=matrix").text
    assert "通知 B" in journal_list and "代理热力表" not in journal_list
    assert "status=success" in journal_list
    profile = admin_client.get("/template-analysis", query_string={"name": "通知 A"}).text
    assert "仅统计成功投稿" in profile and str(today) in profile
    assert "含失败" not in listing and "本期无失败" not in profile
    assert "<th>投稿总量</th>" in listing and "<th>录用记录</th>" not in listing
    assert "<th>失败</th>" not in listing and "生成稳定性" in profile
    assert "私密路径" not in profile and "合作代理" in profile


def test_series_and_partner_views(app, clean_db, admin_client):
    end = seed(app)
    args = dict(range="custom", start=end-timedelta(days=1), end=end,
                baseline="custom", prior=end-timedelta(days=7), until=end-timedelta(days=7))
    profile = admin_client.get("/partners",query_string=dict(args,name="甲&乙")).text
    assert "近 12 个月" in profile and "近 180 天" in profile
    assert "对照期 " + str(args["prior"]) in profile
    assert "含失败" not in profile and "本期无失败" not in profile and "生成失败" not in profile
    assert "期刊数量" in profile and "50.0%" in profile
    listing = admin_client.get("/partners", query_string=args).text
    assert "<th>投稿总量</th>" in listing and "<th>本期记录</th>" not in listing
    assert "<th>失败</th>" not in listing and "status=success" in listing
    compare = admin_client.get("/partners", query_string=dict(args, compare=["甲&乙", "旧社"])).text
    assert "投稿总量" in compare and "失败记录" not in compare and "含失败" not in compare
    home = admin_client.get("/dashboard", query_string=dict(
        range="custom", start=end-timedelta(days=1), end=end)).text
    assert "甲&amp;乙" in home and "投稿总量" in home


def test_report_journal_counts_and_diagnostics_access(app, clean_db, admin_client, client):
    from server.app.models import AdminUser
    from tests.conftest import post_login

    end = seed(app)
    url = f"/reports?day={end}&live=1"
    report = admin_client.get(url).text
    section = report.split('id="templates">', 1)[1].split("</section>", 1)[0]
    table = ElementTree.fromstring("<table>" + section.split("<table>", 1)[1].split("</table>", 1)[0] + "</table>")
    assert len(table.find("thead/tr")) == 2
    rows = table.findall("tbody/tr")
    assert len(rows) == 2
    for row in rows:
        assert len(row) == 2
        link = row.find("td[2]/a")
        assert link.text == "1" and "status=success" in link.get("href")

    with app.app_context():
        viewer = AdminUser(username="analysis_viewer", role="viewer")
        viewer.set_password("test-viewer-123")
        db.session.add(viewer)
        db.session.commit()
    try:
        assert post_login(client, "analysis_viewer", "test-viewer-123").status_code == 302
        for path in [url, "/records"]:
            assert "查看生成异常" in admin_client.get(path).text
            response = client.get(path)
            assert response.status_code == 200
            assert "/generation-issues" not in response.text
    finally:
        with app.app_context():
            AdminUser.query.filter_by(username="analysis_viewer").delete()
            db.session.commit()


def test_natural_month_distinct_counts(app, clean_db, admin_client):
    from datetime import date
    from server.app.services.time_series import buckets
    with app.app_context():
        for i in range(3):
            db.session.add(Record(work_date=date(2024,2,28+i%2),employee_name="员工",template_name="A",
                                  journal_name="A",
                                  partner_name="机构", title=str(i), status="failed" if i==1 else "success"))
        db.session.commit()
    with app.app_context():
        series = buckets(date(2024, 2, 1), date(2024, 3, 1), "month", "机构")
    feb, march = series
    assert feb["templates"] == feb["partners"] == 1 and feb["rate"] == 100.0
    assert march["rate"] is None


def test_attempts_versions_and_replay(app, admin_client, client, clean_db):
    from server.app.services.report_metrics import snapshot
    from tests.conftest import API_KEY
    today = business_today()

    def submit(key, status, hour, version="a", title="文章"):
        return client.post("/api/v1/records",headers={"X-API-Key":API_KEY},data=dict(
            employee_name="编辑", author="作者", title=title, template_name="通知", journal_name="通知", partner_name="期刊",
            status=status, attempt_key=key*32, template_version=version*64,
            attempt_at=f"{today}T{hour:02}:00:00+08:00"))

    assert submit("x", "failed", 8).status_code == 422
    failed = submit("a", "failed", 8)
    assert failed.status_code == 422
    assert submit("b", "failed", 9).status_code == 422
    success = submit("c", "success", 10, "b")
    assert success.status_code == 201
    rid = success.json["data"]["id"]
    assert submit("c", "success", 10, "b").status_code == 409
    attempts = admin_client.get(f"/api/v1/records/{rid}").json["data"]["attempts"]
    assert [r["status"] for r in attempts] == ["success"]
    with app.app_context():
        report = snapshot(today,today,"day")
        assert report["total"] == report["success"] == 1
    page = admin_client.get("/template-analysis",query_string=dict(name="通知")).text
    assert "b"*12 in page


def test_new_failure_events_count_as_real_attempts_and_filter_matches_summary(
    app, admin_client, client, clean_db, sample_image
):
    """新客户端失败走诊断表；稳定性、详情与快捷筛选不能各自算出不同结果。"""
    from server.app.services.attempts import stability
    from server.app.services.records_service import build_filtered_query
    from server.app.models import GenerationEvent
    from tests.conftest import API_KEY

    day = business_today()
    job = "1" * 64
    failed_id = "a" * 32
    success_id = "b" * 32
    event = {
        "event_id": failed_id, "job_key": job, "outcome": "faulted", "phase": "render",
        "error_code": "RENDER.OUTPUT_INVALID", "employee_name": "编辑",
        "template_name": "通知", "partner_name": "期刊",
        "started_at": f"{day}T08:00:00+08:00",
    }
    assert client.post("/api/v1/generation-events", json=event, headers={"X-API-Key": API_KEY}).status_code == 201
    record = client.post("/api/v1/records", headers={"X-API-Key": API_KEY}, data={
        "employee_name": "编辑", "author": "作者", "title": "重试稿",
        "template_name": "通知", "journal_name": "通知", "partner_name": "期刊", "status": "success",
        "attempt_key": success_id, "attempt_at": f"{day}T10:00:00+08:00",
        "job_key": job,
        "work_date": str(day),
    }, content_type="multipart/form-data")
    assert record.status_code == 201, record.get_data(as_text=True)
    rid = record.json["data"]["id"]

    with app.app_context():
        report = stability(day, day)
        assert report["covered"] == report["recovered"] == 1
        assert report["first_success"] == 0 and report["first_rate"] == 0.0
        assert report["retries"] == 1
        query, _ = build_filtered_query(day, day, recovered=True)
        assert [row.id for row in query.all()] == [rid]
        assert db.session.query(GenerationEvent).count() == 1
        assert GenerationEvent.query.filter_by(event_id=failed_id).one().record_id == rid
        assert db.session.get(Record, rid).status == "success"
    history = admin_client.get(f"/api/v1/records/{rid}").json["data"]["attempts"]
    assert [row["status"] for row in history] == ["failed", "success"]
    detail_page = admin_client.get(f"/records?record_id={rid}").text
    assert f'id="record-{rid}"' in detail_page
    assert "生成尝试（" in admin_client.get("/static/records-detail.js").text
    assert admin_client.get("/dashboard", query_string={
        "range": "custom", "start": day.isoformat(), "end": day.isoformat(),
    }).status_code == 200
    csv_text = admin_client.get("/api/v1/records/export", query_string={
        "start": day.isoformat(), "end": day.isoformat(), "recovered": "1",
    }).data.decode("utf-8-sig")
    assert "重试稿" in csv_text and csv_text.count("\n") == 2
    page = admin_client.get("/template-analysis", query_string={"name": "通知"}).text
    assert "首次成功 0 条" in page and "重试回填 1 条" in page


def test_success_then_failure_is_not_reported_as_recovered(app, client, clean_db, sample_image):
    from server.app.services.generation_diagnostics import recovery_summary
    from tests.conftest import API_KEY

    day = business_today()
    with app.app_context():
        for event_id, outcome, hour in (
            ("c" * 32, "faulted", 8), ("d" * 32, "succeeded", 9),
            ("e" * 32, "faulted", 10),
        ):
            assert client.post("/api/v1/generation-events", json={
                "event_id": event_id, "job_key": "2" * 64, "outcome": outcome,
                "phase": "render", "error_code": "RENDER.OUTPUT_INVALID",
                "employee_name": "编辑", "started_at": f"{day}T{hour:02}:00:00+08:00",
            }, headers={"X-API-Key": API_KEY}).status_code == 201
        assert recovery_summary() == {"jobs": 1, "recovered": 0, "unresolved": 1}


def test_same_journal_with_distinct_client_templates_is_not_a_duplicate(
    app, client, clean_db, sample_image
):
    """模板名是客户端投稿身份；后台合并为同一期刊不能吞掉两次真实投稿。"""
    fields = dict(employee_name="编辑", author="作者", title="同稿", journal_name="通知",
                  partner_name="期刊", status="success")
    first = client.post("/api/v1/records", data={**fields, "template_name": "通知A"},
                        headers={"X-API-Key": "test-api-key-1234567890"})
    second = client.post("/api/v1/records", data={**fields, "template_name": "通知B"},
                         headers={"X-API-Key": "test-api-key-1234567890"})
    assert first.status_code == second.status_code == 201, second.get_data(as_text=True)
    assert first.json["data"]["journal_id"] == second.json["data"]["journal_id"]


def test_journal_analysis_total_drilldown_uses_standard_journal(
    app, admin_client, client, clean_db
):
    """列表按标准期刊汇总，点击总数也必须按标准期刊回查，不能丢掉别名模板。"""
    from tests.conftest import API_KEY

    day = business_today()
    base = dict(
        employee_name="编辑", author="作者", partner_name="期刊", status="success",
        work_date=str(day),
    )
    for title, template in (("第一篇", "通知-夏"), ("第二篇", "通知-秋")):
        response = client.post(
            "/api/v1/records", headers={"X-API-Key": API_KEY}, data={
                **base, "title": title, "template_name": template,
                "journal_name": "统一期刊",
            },
        )
        assert response.status_code == 201, response.get_data(as_text=True)
    page = admin_client.get("/template-analysis", query_string={
        "range": "custom", "start": str(day), "end": str(day),
    }).text
    assert "统一期刊" in page
    assert "journal_name=" in page
    assert "journal_time=" not in page
    detail = admin_client.get("/records", query_string={
        "start": str(day), "end": str(day), "journal_name": "统一期刊",
        "status": "success",
    })
    assert "共 2 条成功投稿" in detail.text


def test_journal_time_link_keeps_standard_journal_context(app, admin_client, client, clean_db):
    """同名 PSD 在其他期刊也存在时，期刊详情里的期刊时间不能跳出当前期刊。"""
    from tests.conftest import API_KEY

    day = business_today()
    for journal_name, author in (("甲期刊", "作者一"), ("乙期刊", "作者二")):
        response = client.post("/api/v1/records", data={
            "employee_name": "编辑", "author": author, "title": "文章",
            "template_name": "同名模板", "journal_name": journal_name,
            "partner_name": "代理", "status": "success", "work_date": str(day),
        }, headers={"X-API-Key": API_KEY})
        assert response.status_code == 201
    page = admin_client.get("/template-analysis", query_string={
        "range": "custom", "start": str(day), "end": str(day), "name": "甲期刊",
    }).text
    assert "journal_time=%E5%90%8C%E5%90%8D%E6%A8%A1%E6%9D%BF" in page
    # 详情页的时间统计回查必须同时带标准期刊与原始模板名。
    assert "journal_name=%E7%94%B2%E6%9C%9F%E5%88%8A" in page
    scoped = admin_client.get("/records", query_string={
        "start": str(day), "end": str(day), "journal_name": "甲期刊",
        "journal_time": "同名模板", "status": "success",
    })
    assert "共 1 条成功投稿" in scoped.text
    assert "甲期刊" in scoped.text and "乙期刊" not in scoped.text


def test_worker_version_and_fields(tmp_path):
    import json
    from types import SimpleNamespace
    from client.sidecar.reporter import record_fields
    from client.sidecar.worker import template_version
    template = tmp_path / "same.psd"
    template.write_bytes(b"one")
    first = template_version(template)
    assert len(first)==64 and first==template_version(template)
    template.write_bytes(b"two")
    assert first != template_version(template)
    (tmp_path/"params.json").write_text(json.dumps({"attempt_key":"a"*32}),encoding="utf8")
    fields = record_fields(SimpleNamespace(employee_name="测试"),tmp_path,
                           dict(success=True,template_version=first),"")
    assert fields["attempt_key"]=="a"*32 and fields["template_version"]==first


def test_template_version_rate_and_low_sample_hint(app, admin_client, client, clean_db):
    """模板版本成功率按成功尝试数/全部尝试数计算，少于 5 次提示样本少。"""
    from server.app.services.attempts import stability
    from tests.conftest import API_KEY

    day = business_today()
    low_ver = "c" * 64
    high_ver = "d" * 64

    # 低样本版本：2 次成功（< 5，应标 low_sample=True）
    for i in range(2):
        resp = client.post("/api/v1/records", headers={"X-API-Key": API_KEY}, data={
            "employee_name": "编辑", "author": f"作者{i}", "title": f"低样本{i}",
            "template_name": "测试模板", "journal_name": "版本期刊", "partner_name": "代理",
            "status": "success", "attempt_key": f"{i:032x}",
            "template_version": low_ver, "attempt_at": f"{day}T09:0{i}:00+08:00",
        })
        assert resp.status_code == 201

    # 充足样本版本：4 次成功 + 1 次关联失败事件 = 5 次尝试，成功率 80.0%，low_sample=False
    retry_job = "2" * 64
    assert client.post("/api/v1/generation-events", headers={"X-API-Key": API_KEY}, json={
        "event_id": "f" * 32, "job_key": retry_job, "outcome": "faulted", "phase": "render",
        "error_code": "RENDER.OUTPUT_INVALID", "employee_name": "编辑",
        "template_name": "测试模板", "partner_name": "代理",
        "template_version": high_ver, "started_at": f"{day}T10:00:00+08:00",
    }).status_code == 201
    for i in range(4):
        data = {
            "employee_name": "编辑", "author": f"高作者{i}", "title": f"高样本{i}",
            "template_name": "测试模板", "journal_name": "版本期刊", "partner_name": "代理",
            "status": "success", "attempt_key": f"{(100 + i):032x}",
            "template_version": high_ver, "attempt_at": f"{day}T10:1{i}:00+08:00",
        }
        if i == 0:
            data["job_key"] = retry_job
        assert client.post("/api/v1/records", headers={"X-API-Key": API_KEY}, data=data).status_code == 201

    with app.app_context():
        versions = stability(day, day, "版本期刊")["versions"]
    assert versions[low_ver]["attempts"] == 2
    assert versions[low_ver]["success"] == 2
    assert versions[low_ver]["rate"] == 100.0
    assert versions[low_ver]["low_sample"] is True
    assert versions[high_ver]["attempts"] == 5
    assert versions[high_ver]["success"] == 4
    assert versions[high_ver]["failed"] == 1
    assert versions[high_ver]["rate"] == 80.0
    assert versions[high_ver]["low_sample"] is False

    page = admin_client.get("/template-analysis", query_string={"name": "版本期刊"}).text
    assert "成功率 100.0%（样本少）" in page
    assert "成功率 80.0%" in page
    assert "成功率 80.0%（样本少）" not in page
