"""生成异常与投稿业务隔离的关键契约。"""

from __future__ import annotations

from uuid import uuid4

from server.app.models import GenerationEvent, GenerationIssue, Record
from tests.conftest import API_KEY

AUTH = {"X-API-Key": API_KEY}


def payload(**overrides):
    base = {
        "event_id": uuid4().hex,
        "outcome": "faulted",
        "phase": "render",
        "error_code": "RENDER.OUTPUT_INVALID",
        "message": "成品检验失败",
        "employee_name": "张三",
        "machine": "PC-1",
        "template_name": "现代教育",
    }
    base.update(overrides)
    return base


def test_issue_event_is_idempotent_and_not_a_record(client, clean_db):
    event = payload()
    first = client.post("/api/v1/generation-events", json=event, headers=AUTH)
    second = client.post("/api/v1/generation-events", json=event, headers=AUTH)
    assert first.status_code == 201 and second.status_code == 200
    assert first.get_json()["created"] is True
    assert second.get_json()["created"] is False
    with client.application.app_context():
        assert GenerationEvent.query.count() == 1
        assert GenerationIssue.query.one().occurrences == 1
        assert Record.query.count() == 0


def test_fault_text_does_not_split_issue_group(client, clean_db):
    first = payload(message="模板 C:/a/作品.psd 不存在")
    second = payload(message="模板 D:/b/另一份.psd 不存在")
    first["event_id"], second["event_id"] = uuid4().hex, uuid4().hex
    for event in (first, second):
        assert client.post("/api/v1/generation-events", json=event, headers=AUTH).status_code == 201
    with client.application.app_context():
        issue = GenerationIssue.query.one()
        assert issue.issue_key == "RENDER.OUTPUT_INVALID:render"
        assert issue.occurrences == 2


def test_unknown_payload_and_large_event_are_rejected(client, clean_db):
    bad = payload(outcome="made-up")
    assert client.post("/api/v1/generation-events", json=bad, headers=AUTH).status_code == 400
    bad = payload(error_code="not a code")
    response = client.post("/api/v1/generation-events", json=bad, headers=AUTH)
    assert response.status_code == 201
    assert response.get_json()["data"]["error_code"] == "UNKNOWN"


def test_unsuccessful_record_is_rejected_as_business_data(client, clean_db):
    response = client.post(
        "/api/v1/records", headers=AUTH,
        data={"employee_name": "张三", "template_name": "现代教育", "title": "标题",
              "author": "作者", "status": "failed"},
    )
    assert response.status_code == 422
    with client.application.app_context():
        assert Record.query.count() == 0


def test_diagnostic_page_works_without_business_rows(app, admin_client, clean_db, client):
    event = payload(phase="open", error_code="TEMPLATE.OPEN_FAILED", message="模板无法打开",
                    partner_name="媒体代理")
    assert client.post("/api/v1/generation-events", json=event, headers=AUTH).status_code == 201
    with app.app_context():
        assert Record.query.count() == 0
    page = admin_client.get("/generation-issues").text
    assert "生成异常" in page and "TEMPLATE.OPEN_FAILED" in page and "媒体代理" in page
    assert "不计入投稿成果统计" in page


def test_issue_status_requires_admin_and_csrf(app, admin_client, admin_csrf, clean_db, client):
    event = payload(phase="open", error_code="TEMPLATE.OPEN_FAILED")
    client.post("/api/v1/generation-events", json=event, headers=AUTH)
    key = "TEMPLATE.OPEN_FAILED:open"
    assert admin_client.post(f"/generation-issues/{key}/status", data={"status": "fixed"}).status_code == 403
    assert admin_client.post(
        f"/generation-issues/{key}/status", data={"status": "fixed"}, headers=admin_csrf
    ).status_code == 302
    with app.app_context():
        assert GenerationIssue.query.filter_by(issue_key=key).one().status == "fixed"


def test_replayed_event_can_attach_record_and_fixed_issue_reopens(client, clean_db):
    event = payload()
    assert client.post("/api/v1/generation-events", json=event, headers=AUTH).status_code == 201
    # 先标为已修复，再模拟同一错误发生：状态应回到待分析。
    key = "RENDER.OUTPUT_INVALID:render"
    with client.application.app_context():
        issue = GenerationIssue.query.filter_by(issue_key=key).one()
        issue.status = "fixed"
        from server.app.db import db
        db.session.commit()
    again = payload()
    assert client.post("/api/v1/generation-events", json=again, headers=AUTH).status_code == 201
    with client.application.app_context():
        assert GenerationIssue.query.filter_by(issue_key=key).one().status == "open"

    # 首次送达没有 record_id，后面重送补出编号时只补关联，不重复计异常。
    record = client.post("/api/v1/records", data={
        "employee_name": "张三", "author": "作者", "title": "标题",
        "template_name": event["template_name"], "journal_name": event["template_name"], "partner_name": "", "status": "success",
    }, headers=AUTH)
    assert record.status_code == 201
    record_id = record.json["data"]["id"]
    assert client.post("/api/v1/generation-events", json={**event, "record_id": record_id}, headers=AUTH).status_code == 200
    with client.application.app_context():
        assert GenerationEvent.query.filter_by(event_id=event["event_id"]).one().record_id == record_id


def test_recovery_uses_chronological_order(client, clean_db):
    from server.app.services.generation_diagnostics import recovery_summary

    base = payload(job_key="f" * 64, employee_name="订单")
    for index, outcome in enumerate(("succeeded", "faulted")):
        event = payload(
            event_id=f"{index + 1:032x}", job_key=base["job_key"], outcome=outcome,
            started_at=f"2026-02-0{index + 1}T08:00:00+08:00",
        )
        assert client.post("/api/v1/generation-events", json=event, headers=AUTH).status_code == 201
    with client.application.app_context():
        assert recovery_summary()["recovered"] == 0


def test_late_failed_event_inherits_unique_linked_record(client, clean_db):
    success = payload(job_key="c" * 64, employee_name="晚到", outcome="succeeded")
    assert client.post("/api/v1/generation-events", json=success, headers=AUTH).status_code == 201
    record = client.post("/api/v1/records", data={
        "employee_name": "晚到", "author": "作者", "title": "晚到失败",
        "template_name": "通知", "journal_name": "通知", "partner_name": "", "status": "success",
    }, headers=AUTH)
    assert record.status_code == 201
    record_id = record.json["data"]["id"]
    assert client.post("/api/v1/generation-events", json={
        **success, "record_id": record_id,
    }, headers=AUTH).status_code == 200
    late = payload(job_key="c" * 64, employee_name="晚到", outcome="faulted")
    assert client.post("/api/v1/generation-events", json=late, headers=AUTH).status_code == 201
    with client.application.app_context():
        row = GenerationEvent.query.filter_by(event_id=late["event_id"]).one()
        assert row.record_id == record_id


def test_journal_name_is_persisted_and_returned(client, clean_db):
    """客户端上报的所属期刊必须落库并可回读。

    曾被 parse_event 白名单静默丢弃，而生成异常页「期刊 / 代理」列渲染的是
    template_name（PSD 文件名）——两者恰好同名时才没暴露这个缺口。
    """
    event = payload(journal_name="今日农业", template_name="今日农业.psd")
    assert client.post("/api/v1/generation-events", json=event, headers=AUTH).status_code == 201
    listed = client.get("/api/v1/generation-events", headers=AUTH).get_json()["items"][0]
    assert listed["journal_name"] == "今日农业"
    assert listed["template_name"] == "今日农业.psd"
    with client.application.app_context():
        assert GenerationEvent.query.one().journal_name == "今日农业"


def test_invalid_job_key_is_blanked_with_warning(client, clean_db, caplog):
    """非 64 位十六进制的 job_key 会被置空并退出恢复分组，必须留下日志。"""
    event = payload(job_key="abc123")
    with caplog.at_level("WARNING", logger="server.app.services.generation_diagnostics"):
        assert client.post("/api/v1/generation-events", json=event, headers=AUTH).status_code == 201
    assert "job_key 非 64 位十六进制已置空" in caplog.text
    with client.application.app_context():
        assert GenerationEvent.query.one().job_key == ""


def test_issue_daily_rollup_uses_business_day_not_utc_day(app, clean_db):
    """清理前的按日归集按业务日切，不能用 SQL 的 func.date() 按 UTC 日切。

    UTC 20:00 在业务时区（Asia/Shanghai）已是次日 04:00，按 UTC 日会把
    同一天的次数拆到两个 day 上，与 business_today() 的日界线差 8 小时。
    """
    from datetime import date, datetime

    from server.app.db import db
    from server.app.models import GenerationIssueDaily
    from server.app.services.diagnostics_retention import purge_expired

    with app.app_context():
        db.session.add(GenerationEvent(
            event_id="p" * 32,
            outcome="faulted",
            phase="render",
            error_code="PS.TIMEOUT",
            issue_key="PS.TIMEOUT:render",
            employee_name="夜班",
            machine="PC-NIGHT",
            started_at=datetime(2020, 1, 1, 20, 0),
        ))
        db.session.commit()

        result = purge_expired(retention_days=1)

        assert result == {"enabled": True, "days": 1, "events": 1}
        daily = GenerationIssueDaily.query.one()
        assert daily.day == date(2020, 1, 2), "UTC 日是 01-01，业务日已是 01-02"
        assert daily.occurrences == 1
        assert GenerationEvent.query.count() == 0


def test_recovery_scope_filter_counts_jobs_not_events(client, clean_db):
    """按错误码筛只决定看哪些任务，任务内部仍按完整历史判定恢复。

    成功那次的错误码不是失败码，若直接筛事件，已恢复会被误判成未恢复。
    """
    from server.app.services.generation_diagnostics import recovery_summary

    job = "9" * 64
    fault = payload(
        job_key=job, employee_name="筛选", outcome="faulted",
        error_code="PS.TIMEOUT", phase="render",
        started_at="2026-02-01T08:00:00+08:00",
    )
    ok = payload(
        event_id="b" * 32, job_key=job, employee_name="筛选", outcome="succeeded",
        phase="save", started_at="2026-02-01T09:00:00+08:00",
    )
    for event in (fault, ok):
        assert client.post("/api/v1/generation-events", json=event, headers=AUTH).status_code == 201

    with client.application.app_context():
        assert recovery_summary()["recovered"] == 1
        assert recovery_summary(code="PS.TIMEOUT") == {
            "jobs": 1, "recovered": 1, "unresolved": 0,
        }
        assert recovery_summary(code="NO.SUCH.CODE")["jobs"] == 0
        assert recovery_summary(outcome="succeeded")["recovered"] == 1
