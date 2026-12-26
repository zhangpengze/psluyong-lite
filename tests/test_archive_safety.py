"""归档边界与并发：空库、锁、补录、备份核心表。"""

from __future__ import annotations

from datetime import date, datetime

import pytest

from server.app import storage
from server.app.db import db
from server.app.models import ArchiveRun, Record
from server.app.services import archive_service


def test_empty_year_does_not_create_a_false_archive_batch(app, clean_db, tmp_path, monkeypatch):
    images = tmp_path / "images"
    archive = tmp_path / "archive"
    monkeypatch.setattr(storage, "IMAGES_DIR", images)
    monkeypatch.setattr(archive_service, "IMAGES_DIR", images)
    monkeypatch.setattr(archive_service, "ARCHIVE_DIR", archive)
    with app.app_context():
        result = archive_service.run_due(datetime(2026, 1, 3, 3, 0))
        assert result == {"year": 2025, "ran": False, "status": "no_data"}
        assert ArchiveRun.query.count() == 0


def test_archive_lock_rejects_second_writer(app, clean_db, tmp_path, monkeypatch):
    images = tmp_path / "images"
    archive = tmp_path / "archive"
    monkeypatch.setattr(storage, "IMAGES_DIR", images)
    monkeypatch.setattr(archive_service, "IMAGES_DIR", images)
    monkeypatch.setattr(archive_service, "ARCHIVE_DIR", archive)
    # 同一文件锁打开两次：第二次应立刻得到可读错误，而不是写入半截批次。
    with archive_service._archive_lock(archive.resolve()):
        with pytest.raises(archive_service.ArchiveError, match="正在运行"):
            archive_service.archive_year(2025)


def test_new_year_records_after_verified_are_archived_on_resume(
    app, clean_db, tmp_path, monkeypatch
):
    images = tmp_path / "images"
    archive = tmp_path / "archive"
    monkeypatch.setattr(storage, "IMAGES_DIR", images)
    monkeypatch.setattr(archive_service, "IMAGES_DIR", images)
    monkeypatch.setattr(archive_service, "ARCHIVE_DIR", archive)
    for name in ("one.jpg", "two.jpg"):
        path = images / "2025" / "12" / "20" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(name.encode())
    with app.app_context():
        db.session.add(Record(
            work_date=date(2025, 12, 20),
            employee_name="张三", template_name="期刊", journal_name="期刊", partner_name="代理",
            author="作者", title="之前", status="success",
            image_path="2025/12/20/one.jpg",
        ))
        db.session.commit()
        first = archive_service.archive_year(2025)
        db.session.add(Record(
            work_date=date(2025, 12, 25),
            employee_name="张三", template_name="期刊", journal_name="期刊", partner_name="代理",
            author="作者", title="之后的补录", status="success",
            image_path="2025/12/20/two.jpg",
        ))
        db.session.commit()
        second = archive_service.archive_year(2025)
        assert first.id == second.id
        assert second.expected_records == 2
        assert second.archived_records == 2
        assert second.missing_records == 0


def test_verify_rejects_manifest_path_escape(app, clean_db, tmp_path, monkeypatch):
    images = tmp_path / "images"
    archive = tmp_path / "archive"
    monkeypatch.setattr(storage, "IMAGES_DIR", images)
    monkeypatch.setattr(archive_service, "IMAGES_DIR", images)
    monkeypatch.setattr(archive_service, "ARCHIVE_DIR", archive)
    path = images / "2025" / "12" / "23" / "a.jpg"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"image")
    with app.app_context():
        db.session.add(Record(
            work_date=date(2025, 12, 23),
            employee_name="张三", template_name="期刊", journal_name="期刊", partner_name="代理",
            author="作者", title="稿件", status="success",
            image_path="2025/12/23/a.jpg",
        ))
        db.session.commit()
        run = archive_service.archive_year(2025)
        escaped = tmp_path / "outside.txt"
        escaped.write_text("not archive", encoding="utf-8")
        checksums = archive / "2025" / "checksums.sha256"
        checksums.write_text(
            f"{'0' * 64}  ../../outside.txt\n", encoding="utf-8"
        )
        result = archive_service.verify_year(2025)
        assert result["failed"] == 1
        assert result["status"] == "needs_review"
