from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

from client.sidecar import sync_status
from server.app.db import db, utcnow
from server.app.models import AdminUser, ClientSync, DailyCheck, Record
from server.app.services import data_health
from server.app.timeutil import business_today
from tests.conftest import API_KEY, post_login


@pytest.fixture(autouse=True)
def reset(app, clean_db):
    yield
    with app.app_context():
        ClientSync.query.delete()
        DailyCheck.query.delete()
        db.session.commit()


def test_admin_only(app, client, admin_client):
    assert client.get("/data-health").status_code == 302
    with app.app_context():
        viewer = AdminUser(username="health_viewer", role="viewer")
        viewer.set_password("viewer-pass-1")
        db.session.add(viewer)
        db.session.commit()
    post_login(client, "health_viewer", "viewer-pass-1")
    assert client.get("/data-health").status_code == 403
    assert "/data-health" not in client.get("/dashboard").text
    page = admin_client.get("/data-health?days=invalid")
    assert page.cache_control.no_store and "尚未收到队列上报" in page.text
    assert "未知" in page.text and "暂无数据" in page.text


def test_client_updates(app, client, admin_client, monkeypatch, tmp_path):
    cfg = SimpleNamespace(server_url="http://demo", api_key=API_KEY, employee_name="张三")
    monkeypatch.setattr(sync_status.config, "CONFIG_PATH", tmp_path / "config.json")
    monkeypatch.setattr(sync_status.config, "load_config", lambda: cfg)
    monkeypatch.setattr(sync_status.queue, "pending", lambda: [1, 2])
    created = datetime.now() - timedelta(minutes=35)
    monkeypatch.setattr(sync_status.queue, "load", lambda _: {
        "created_at": created.isoformat(), "server_url": cfg.server_url, "fields": {"employee_name": cfg.employee_name}})
    monkeypatch.setattr(sync_status.time, "time", lambda: created.timestamp() + 2100)
    monkeypatch.setattr(sync_status.queue, "dead_letters", lambda: [1])
    monkeypatch.setattr(sync_status.settler, "unsettled_task_ids", lambda **kw: [])
    sent = []
    for _ in range(2):
        sync_status.send(lambda cfg: SimpleNamespace(report_sync=sent.append))
    assert sent[0] == sent[1]
    assert sent[0]["pending_age"] == 2100
    monkeypatch.undo()
    path = "/api/v1/sync-status"
    body = sent[0]
    assert client.post(path, json=body).status_code == 401
    headers = {"X-API-Key": API_KEY}
    for value in (-1, False, "2", None):
        assert client.post(path, headers=headers, json=dict(body, pending=value)).status_code == 400
        if value is not None:
            assert client.post(path, headers=headers, json=dict(body, pending_age=value)).status_code == 400
    for payload in [body, dict(body, pending=3)]:
        assert client.post(path, headers=headers, json=payload).json["ok"]
    assert "张三" in admin_client.get("/data-health").text
    assert 'class="nav-issues"' in admin_client.get("/dashboard").text
    assert 'data-issue="1"' in admin_client.get("/data-health").text
    with app.app_context():
        assert data_health.health_panel(1)["counts"] == dict(pending=3, dead=1, unsynced=0)
        ClientSync.query.one().seen = utcnow() - timedelta(minutes=4)
        db.session.commit()
        panel = data_health.health_panel(1)
        assert panel["online"] == 1 and panel["counts"]["pending"] == 3
    assert "最久 35 分钟" in admin_client.get("/data-health").text
    body.pop("pending_age")
    assert client.post(path, headers=headers, json=dict(body, dead=0)).json["ok"]
    assert "时长未知" in admin_client.get("/data-health").text
    assert 'class="nav-issues"' not in admin_client.get("/dashboard").text


@pytest.mark.parametrize("minutes,state", [
    (4, "在线"), (5, "暂离"), (29, "暂离"), (30, "离线"), (7 * 1440, "长期未连接")
])
def test_connection_is_not_an_alert(minutes, state):
    now = utcnow()
    d = ClientSync(seen=now - timedelta(minutes=minutes), pending=0, dead=0, unsynced=0)
    assert data_health.device_state(d, now) == state and data_health.sync_level(d) == 0


def test_alert_thresholds(app, admin_client):
    with app.app_context():
        for i, (age, level) in enumerate([(None, 0), (1799, 0), (1800, 1), (86399, 1), (86400, 2)]):
            d = ClientSync(device=str(i)*32, employee="张", machine=str(i), pending=1, pending_age=age,
                           dead=0, unsynced=0, seen=utcnow() - timedelta(days=31))
            assert data_health.sync_level(d) == level
            db.session.add(d)
        for i, days in enumerate((1, 30), start=5):
            db.session.add(ClientSync(device=str(i)*32, employee="陈", machine=str(i), pending=0,
                                      dead=0, unsynced=0, seen=utcnow() - timedelta(days=days)))
        db.session.commit()
        panel = data_health.health_panel(7)
        assert panel["attention"] == data_health.attention_count() == 3
        assert not panel["critical"] and panel["online"] == 0
        assert panel["counts"]["pending"] is None and panel["unconfirmed"]["pending"] == 5
        assert [len(panel["groups"][g]) for g in ("main", "offline", "history")] == [5, 1, 1]
        assert panel["groups"]["main"][0]["level"] == 2
    html = admin_client.get("/data-health").text
    assert "历史设备" in html and "最久 24 小时" in html
    with app.app_context():
        ClientSync.query.update(dict(pending=0, pending_age=None))
        db.session.commit()
        assert data_health.attention_count() == 0
        assert not data_health.health_panel(7)["groups"]["main"]
    assert 'class="nav-issues"' not in admin_client.get("/dashboard").text


def test_device_retirement(app, client, admin_client, admin_csrf):
    body = dict(device="a"*32, employee="张", machine="PC", pending=0, dead=0, unsynced=0)
    form = dict(device=body["device"], action="retire")
    path = "/data-health/device"
    with app.app_context():
        db.session.add(ClientSync(**body, seen=utcnow() - timedelta(days=2)))
        db.session.commit()
    assert admin_client.post(path, data=form).status_code == 403
    assert "归档设备条目成功" in admin_client.post(path, data=form, headers=admin_csrf, follow_redirects=True).text
    with app.app_context():
        assert data_health.health_panel(7)["enrolled"] == 0
    assert client.post("/api/v1/sync-status", json=body, headers={"X-API-Key": API_KEY}).json["ok"]
    with app.app_context():
        assert not ClientSync.query.one().retired
        ClientSync.query.update(dict(seen=utcnow() - timedelta(days=2), pending=1))
        db.session.commit()
    assert "设备状态已变化" in admin_client.post(path, data=form, headers=admin_csrf, follow_redirects=True).text


def test_retired_device_with_backlog_does_not_alert(app, admin_client):
    """归档设备即使残留积压读数，也不进入侧栏红点与健康面板预警。

    与总览 sync_notice 同一口径：retired 一律不参与 attention 统计，
    否则侧栏提示 1 组待核查而总览提示为 0，主管无从判断哪个是真的。
    """
    with app.app_context():
        db.session.add(ClientSync(device="b"*32, employee="张", machine="旧PC", pending=5,
                                  pending_age=90000, dead=1, unsynced=0, retired=True,
                                  seen=utcnow() - timedelta(days=2)))
        db.session.commit()
        assert data_health.attention_count() == 0
        panel = data_health.health_panel(7)
        assert panel["attention"] == 0 and not panel["critical"]
        assert not panel["groups"]["main"] and len(panel["groups"]["retired"]) == 1
    assert 'class="nav-issues"' not in admin_client.get("/dashboard").text


def test_reconcile(app, admin_client, monkeypatch):
    with app.app_context():
        day = business_today() - timedelta(days=1)
        for i, name in enumerate(("A B", "ＡＢ", "", "已删除")):
            db.session.add(Record(work_date=day, employee_name="李", template_name="模板", journal_name="模板", title=str(i),
                                  author="王", partner_name=name, is_deleted=i == 3,
                                  status="failed" if i == 1 else "success"))
        db.session.commit()
        data_health.check_yesterday()
        result = DailyCheck.query.one().result
        assert result["score"] == 50.0 and result["missing"] == 1 and result["failed"] == 0
        assert not result["differences"] and result["similar"] == []
        snapshot = data_health.snapshot
        monkeypatch.setattr(data_health, "snapshot", lambda a, b: dict(snapshot(a, b), total=9))
        data_health.check_yesterday()
        assert DailyCheck.query.one().result["differences"] == ["实时报表"]
    assert "实时报表有差异" in admin_client.get("/data-health").text


def test_reconcile_uses_standard_entities_after_directory_rename(app, clean_db):
    """改名不能把同一批数据误报成差异，也不能改成拿原始名称重建口径。"""
    from server.app.models import Journal, Partner
    from server.app.services.directories import rename_journal, rename_partner

    day = business_today()
    with app.app_context():
        partner = Partner(name="甲文化")
        journal = Journal(name="教育研究")
        db.session.add_all([partner, journal])
        db.session.flush()
        db.session.add(Record(
            work_date=day, employee_name="李", author="王", title="标准实体",
            template_name="教育研究", journal_name="教育研究", partner_name="甲文化", status="success",
            partner_id=partner.id, journal_id=journal.id,
        ))
        db.session.commit()
        rename_partner(partner, "甲文化集团")
        rename_journal(journal, "教育研究新版")
        db.session.commit()
        result = data_health.reconcile(day, day)
    assert result["differences"] == []


def test_reconcile_reports_journal_and_partner_page_drift(app, clean_db, monkeypatch):
    from server.app.services import data_health as health

    day = business_today()
    with app.app_context():
        db.session.add(Record(
            work_date=day, employee_name="李", author="王", title="对账",
            template_name="教育研究", journal_name="教育研究", partner_name="甲文化", status="success",
        ))
        db.session.commit()
        monkeypatch.setattr(health, "partner_analysis", lambda *_: {"templates": []})
        result = health.reconcile(day, day)
    assert "代理分析" in result["differences"]


def test_equal_totals_do_not_hide_wrong_journals(app, monkeypatch):
    day = business_today()
    with app.app_context():
        for i, title in enumerate(("甲刊", "甲刊", "乙刊")):
            db.session.add(Record(work_date=day, employee_name="李", author="王", title=str(i),
                                  template_name=title, journal_name=title, partner_name="甲社", status="success"))
        db.session.commit()
        monkeypatch.setattr(data_health, "catalog", lambda *_: {"rows": [
            {"name": "甲刊", "total": 1}, {"name": "乙刊", "total": 2}]})
        monkeypatch.setattr(data_health, "partner_analysis", lambda *_: {
            "templates": [("甲刊", 1, 0), ("乙刊", 2, 0)]})
        assert data_health.reconcile(day, day)["differences"] == ["期刊分析", "代理分析"]


def test_daily_check_failure_and_retry(app, admin_client, monkeypatch):
    def broken(*args):
        raise RuntimeError("private details")

    with app.app_context(), monkeypatch.context() as patch:
        patch.setattr(data_health, "reconcile", broken)
        with pytest.raises(RuntimeError):
            data_health.check_yesterday()
    page = admin_client.get("/data-health").text
    assert "核对失败" in page and "private details" not in page
    with app.app_context():
        data_health.check_yesterday()
        assert DailyCheck.query.one().result["total"] == 0
    assert "核对失败" not in admin_client.get("/data-health").text


@pytest.mark.parametrize("hour,label", [(8, "等待定时核对"), (9, "尚未返回结果"), (10, "核对已逾期")])
def test_daily_check_schedule(admin_client, monkeypatch, hour, label):
    monkeypatch.setattr("server.app.config.Config.ENABLE_SCHEDULER", True)
    monkeypatch.setattr(data_health, "business_now", lambda: datetime.combine(business_today(), datetime.min.time()).replace(hour=hour))
    assert label in admin_client.get("/data-health").text


def test_daily_check_disabled_is_not_reported_as_overdue(admin_client, monkeypatch):
    monkeypatch.setattr("server.app.config.Config.ENABLE_SCHEDULER", False)
    monkeypatch.setattr(
        data_health,
        "business_now",
        lambda: datetime.combine(business_today(), datetime.min.time()).replace(hour=10),
    )
    page = admin_client.get("/data-health").text
    assert "定时核对未启用" in page
    assert "当前统计仍可手动检查" in page
    assert "核对已逾期" not in page


def test_same_machine_different_employees_keep_independent_backlogs(client, app, monkeypatch, tmp_path):
    cfg = SimpleNamespace(server_url="http://demo", api_key=API_KEY, employee_name="张三")
    monkeypatch.setattr(sync_status.config, "CONFIG_PATH", tmp_path / "config.json")
    monkeypatch.setattr(sync_status.config, "load_config", lambda: cfg)
    sent = []
    for employee in ("张三", "李四", "张三"):
        cfg.employee_name = employee
        sync_status.send(lambda cfg: SimpleNamespace(report_sync=sent.append))
    assert sent[0]["device"] == sent[2]["device"] != sent[1]["device"]
    for index, body in enumerate(sent[:2]):
        result = client.post("/api/v1/sync-status", headers={"X-API-Key": API_KEY}, json=dict(body, pending=index))
        assert result.status_code == 200
    with app.app_context():
        assert {row.employee: row.pending for row in ClientSync.query.all()} == {"张三": 0, "李四": 1}
