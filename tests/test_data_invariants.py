"""跨表数据不变量：真实旧库升级、编号不复用、后台派生口径。"""

from __future__ import annotations

import sqlite3
from datetime import date
from pathlib import Path

from server.app import create_app
from server.app.config import Config
from server.app.db import db
from server.app.models import ArchiveItem, Record


def _legacy_database(path: Path) -> None:
    conn = sqlite3.connect(path)
    try:
        conn.executescript(
            """
            CREATE TABLE records (
                id INTEGER PRIMARY KEY,
                work_date DATE NOT NULL,
                employee_name VARCHAR(100) NOT NULL,
                template_name VARCHAR(200) NOT NULL,
                partner_name VARCHAR(100) NOT NULL,
                author VARCHAR(200) NOT NULL,
                title VARCHAR(200) NOT NULL,
                status VARCHAR(16) NOT NULL,
                is_deleted BOOLEAN NOT NULL
            );
            CREATE UNIQUE INDEX uq_records_dedup_success
              ON records(work_date, employee_name, template_name, author, title)
              WHERE is_deleted = 0 AND status = 'success';
            INSERT INTO records VALUES
              (1, '2026-01-02', '张三', '教育研究2026年第1期', '甲文化',
               '李四', '旧稿', 'success', 0);
            """
        )
        conn.commit()
    finally:
        conn.close()


def test_startup_migrates_legacy_database_without_losing_records(tmp_path):
    db_path = tmp_path / "legacy.db"
    _legacy_database(db_path)

    class TemporaryConfig(Config):
        SQLALCHEMY_DATABASE_URI = "sqlite:///" + db_path.as_posix()

    migrated = create_app(TemporaryConfig)
    with migrated.app_context():
        record = Record.query.one()
        assert record.title == "旧稿"
        assert record.journal_id and record.partner_id
        assert record.journal_name == "教育研究2026年第1期"
        assert record.source_template_name == record.template_name
        assert record.source_partner_name == record.partner_name
        indexes = {
            row[0] for row in db.session.execute(db.text(
                "SELECT name FROM sqlite_master WHERE type='index' AND tbl_name='records'"
            ))
        }
        assert "uq_records_dedup_success" not in indexes
        assert "uq_records_journal_partner_success" in indexes
        db.session.remove()
        db.engine.dispose()


def test_startup_adds_archive_and_attempt_columns_to_existing_database(tmp_path):
    """新增列必须先能用 SQL 默认值落到旧表，不能等 ORM 首次保存才暴露非空错误。"""
    db_path = tmp_path / "old-extra.db"
    conn = sqlite3.connect(db_path)
    try:
        conn.executescript(
            """
            CREATE TABLE archive_items (
                id INTEGER PRIMARY KEY,
                run_id INTEGER NOT NULL,
                record_id INTEGER NOT NULL,
                work_date DATE,
                employee_name VARCHAR(100) NOT NULL DEFAULT '',
                template_name VARCHAR(200) NOT NULL DEFAULT '',
                partner_name VARCHAR(100) NOT NULL DEFAULT '',
                author VARCHAR(200) NOT NULL DEFAULT '',
                title VARCHAR(200) NOT NULL DEFAULT '',
                status VARCHAR(20) NOT NULL DEFAULT 'archived',
                size_bytes INTEGER NOT NULL DEFAULT 0,
                created_at DATETIME NOT NULL
            );
            CREATE TABLE generation_attempts (
                id INTEGER PRIMARY KEY,
                record_id INTEGER NOT NULL,
                task_key VARCHAR(32),
                started DATETIME NOT NULL,
                received DATETIME NOT NULL,
                version VARCHAR(64),
                status VARCHAR(16) NOT NULL,
                processing_ms INTEGER NOT NULL DEFAULT 0
            );
            INSERT INTO archive_items
              (id,run_id,record_id,work_date,employee_name,template_name,partner_name,
               author,title,status,size_bytes,created_at)
              VALUES (1,1,1,'2025-01-01','张三','模板','代理','作者','标题',
                      'archived',0,'2025-01-01 00:00:00');
            INSERT INTO generation_attempts
              (id,record_id,task_key,started,received,status,processing_ms)
              VALUES (1,1,NULL,'2025-01-01 00:00:00','2025-01-01 00:00:00','success',0);
            """
        )
        conn.commit()
    finally:
        conn.close()

    class TemporaryConfig(Config):
        SQLALCHEMY_DATABASE_URI = "sqlite:///" + db_path.as_posix()

    migrated = create_app(TemporaryConfig)
    with migrated.app_context():
        columns = {
            row[1] for row in db.session.execute(db.text("PRAGMA table_info(archive_items)"))
        }
        assert "journal_name" in columns
        columns = {
            row[1] for row in db.session.execute(db.text("PRAGMA table_info(generation_attempts)"))
        }
        assert "job_key" in columns
        db.session.remove()
        db.engine.dispose()


def test_record_ids_do_not_reuse_ids_kept_by_archive(
    app, clean_db, admin_client, admin_csrf, client, sample_image
):
    """归档表按 record_id 回退图片，因此删行后的新投稿不能接手该编号。"""
    from tests.conftest import API_KEY

    fields = {
        "employee_name": "张三", "template_name": "通知", "journal_name": "通知",
        "partner_name": "甲文化", "author": "李四", "status": "success",
    }
    original = client.post("/api/v1/records", headers={"X-API-Key": API_KEY}, data={
        **fields, "title": "原始投稿", "image": (sample_image(), "a.png"),
    }).get_json()["data"]
    with app.app_context():
        db.session.add(ArchiveItem(run_id=1, record_id=original["id"], status="archived"))
        db.session.commit()
    assert admin_client.delete(
        f'/api/v1/records/{original["id"]}', headers=admin_csrf
    ).status_code == 200
    replacement = client.post("/api/v1/records", headers={"X-API-Key": API_KEY}, data={
        **fields, "title": "删除后的新投稿", "image": (sample_image(), "b.png"),
    }).get_json()["data"]
    assert replacement["id"] > original["id"]


def test_health_ignores_retired_failed_rows_for_latest_device_record(app, clean_db):
    """旧库可能残留 failed 行；设备“最近记录入库”必须只认成功成果。"""
    from server.app.db import utcnow
    from server.app.models import ClientSync
    from server.app.services.data_health import health_panel

    now = utcnow()
    with app.app_context():
        db.session.add(ClientSync(
            device="a" * 32, employee="张三", machine="PC", pending=0,
            dead=0, unsynced=0, seen=now,
        ))
        db.session.add_all([
            Record(
                work_date=date(2026, 1, 1), employee_name="张三", client_machine="PC",
                template_name="通知", journal_name="通知", partner_name="甲",
                author="作者", title="旧失败", status="failed", created_at=now,
            ),
            Record(
                work_date=date(2026, 1, 1), employee_name="张三", client_machine="PC",
                template_name="通知", journal_name="通知", partner_name="甲",
                author="作者", title="真实成果", status="success", created_at=now,
            ),
        ])
        db.session.commit()
        panel = health_panel(7)
    assert panel["latest"][("张三", "PC")] == now


def test_same_attempt_replay_returns_original_record_and_rejects_changed_payload(
    app, client, clean_db
):
    from tests.conftest import API_KEY

    fields = {
        "work_date": "2026-02-01",
        "employee_name": "张三",
        "template_name": "期刊时间",
        "journal_name": "所属期刊",
        "partner_name": "甲文化",
        "author": "作者",
        "title": "原标题",
        "status": "success",
        "attempt_key": "a" * 32,
    }
    headers = {"X-API-Key": API_KEY}
    first = client.post("/api/v1/records", data=fields, headers=headers)
    assert first.status_code == 201
    original = first.get_json()["data"]
    replay = client.post("/api/v1/records", data=fields, headers=headers)
    assert replay.status_code == 409
    body = replay.get_json()
    assert body["same_attempt"] is True and body["data"]["id"] == original["id"]

    # 同一幂等键不能把一个新任务“确认”成已有别篇投稿。
    changed = client.post(
        "/api/v1/records", data={**fields, "title": "另一篇"}, headers=headers
    )
    assert changed.status_code == 409
    assert changed.get_json()["duplicate"] is True
    assert changed.get_json().get("code") == "RECORD.IDEMPOTENCY_CONFLICT"
    with app.app_context():
        assert Record.query.count() == 1
        assert Record.query.one().title == "原标题"


def test_failed_event_joins_success_attempt_even_without_success_event(
    app, client, clean_db
):
    from server.app.models import GenerationAttempt, GenerationEvent
    from server.app.services.attempts import stability
    from tests.conftest import API_KEY

    job = "b" * 64
    headers = {"X-API-Key": API_KEY}
    failed = {
        "event_id": "1" * 32,
        "employee_name": "编辑",
        "job_key": job,
        "outcome": "faulted",
        "phase": "render",
        "error_code": "RENDER.FAILED",
        "started_at": "2026-02-01T08:00:00+08:00",
    }
    assert client.post("/api/v1/generation-events", json=failed, headers=headers).status_code == 201
    success = client.post(
        "/api/v1/records",
        data={
            "work_date": "2026-02-01",
            "employee_name": "编辑",
            "template_name": "模板",
            "journal_name": "期刊",
            "partner_name": "代理",
            "author": "作者",
            "title": "稿件",
            "status": "success",
            "attempt_key": "2" * 32,
            "job_key": job,
            "attempt_at": "2026-02-01T09:00:00+08:00",
        },
        headers=headers,
    )
    assert success.status_code == 201
    with app.app_context():
        assert GenerationAttempt.query.one().job_key == job
        linked = GenerationEvent.query.filter_by(event_id=failed["event_id"]).one()
        assert linked.record_id == success.get_json()["data"]["id"]
        assert stability(
            __import__("datetime").date(2026, 2, 1),
            __import__("datetime").date(2026, 2, 1),
        )["recovered"] == 1


def test_diagnostic_record_link_cannot_cross_employee_and_keeps_latest_message(
    client, clean_db
):
    from server.app.models import GenerationIssue
    from tests.conftest import API_KEY

    headers = {"X-API-Key": API_KEY}
    first = client.post(
        "/api/v1/records",
        data={
            "work_date": "2026-02-01", "employee_name": "甲",
            "template_name": "模板", "journal_name": "期刊",
            "partner_name": "", "author": "作者", "title": "稿件", "status": "success",
        },
        headers=headers,
    ).get_json()["data"]
    event = {
        "event_id": "3" * 32, "employee_name": "乙", "record_id": first["id"],
        "outcome": "faulted", "phase": "render",
        "error_code": "RENDER.LATE", "message": "迟到旧事件",
        "started_at": "2026-02-01T08:00:00+08:00",
    }
    assert client.post("/api/v1/generation-events", json=event, headers=headers).status_code == 201
    newer = {**event, "event_id": "4" * 32, "message": "最新问题", "started_at": "2026-02-01T09:00:00+08:00"}
    assert client.post("/api/v1/generation-events", json=newer, headers=headers).status_code == 201
    # 再补一个更早的旧事件：last_seen/message 不能被它改写。
    older = {**event, "event_id": "5" * 32, "message": "更早旧事件", "started_at": "2026-02-01T07:00:00+08:00"}
    assert client.post("/api/v1/generation-events", json=older, headers=headers).status_code == 201
    with client.application.app_context():
        row = GenerationIssue.query.one()
        assert row.occurrences == 3 and row.message == "最新问题"
        linked = __import__("server.app.models", fromlist=["GenerationEvent"]).GenerationEvent.query.filter_by(
            event_id=event["event_id"]
        ).one()
        assert linked.record_id is None
