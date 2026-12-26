"""年度归档：目录、副本、校验、续跑、缺图和图片回落。"""

from __future__ import annotations

import gzip
import json
import sqlite3
from datetime import date, datetime, timedelta

from server.app import storage
from server.app.db import db
from server.app.models import ArchiveItem, ArchiveRun, GenerationEvent, Record
from server.app.services import archive_service, diagnostics_retention


def _record(app, *, day=date(2025, 12, 23), title="论文标题", image=None, thumb=None, deleted=False):
    with app.app_context():
        row = Record(
            work_date=day,
            employee_name="张三",
            template_name="目标期刊",
            journal_name="目标期刊",
            partner_name="合作方A",
            author="李四",
            title=title,
            image_path=image,
            thumb_path=thumb,
            status="success",
            is_deleted=deleted,
            deleted_at=datetime(2026, 4, 1) if deleted else None,
        )
        db.session.add(row)
        db.session.commit()
        return row.id


def _image(tmp_path, name, payload=b"jpeg-bytes"):
    path = tmp_path / "2025" / "12" / "23" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(payload)
    return f"2025/12/23/{name}", path


def test_archive_year_copies_tree_builds_manifest_and_snapshot(app, clean_db, tmp_path, monkeypatch):
    images = tmp_path / "images"
    archive = tmp_path / "archive"
    monkeypatch.setattr(storage, "IMAGES_DIR", images)
    monkeypatch.setattr(archive_service, "IMAGES_DIR", images)
    monkeypatch.setattr(archive_service, "ARCHIVE_DIR", archive)
    image_rel, image_path = _image(images, "a.jpg", b"original")
    thumb_rel, thumb_path = _image(images, "a_thumb.jpg", b"Thumb")
    record_id = _record(app, image=image_rel, thumb=thumb_rel)

    with app.app_context():
        run = archive_service.archive_year(2025)
        result = archive_service.verify_year(2025)

        assert run.status == "verified"
        assert run.expected_records == run.archived_records == 1
        assert run.missing_records == 0
        assert result["errors"] == []
        assert run.manifest_path == "2025/manifest.jsonl"
        assert run.db_snapshot_path == "2025/database-2025.db.gz"
        root = archive / "2025"
        assert (root / "images" / "12月" / "23日" / "合作方A" / "目标期刊").is_dir()
        manifest = [json.loads(line) for line in (root / "manifest.jsonl").read_text("utf-8").splitlines()]
        assert manifest[0]["record_id"] == record_id
        assert manifest[0]["archive_year"] == 2025
        assert manifest[0]["item_status"] == "archived"
        assert manifest[0]["archive_image_path"].startswith("2025/images/12月/23日/")
        archived_image = archive / manifest[0]["archive_image_path"]
        assert archived_image.read_bytes() == b"original"
        assert image_path.exists(), "非破坏性归档必须保留运行图片"
        assert thumb_path.exists()
        assert (root / "submissions.csv").read_text("utf-8-sig").startswith("记录ID,工作日期")
        snapshot = root / "database-2025.db.gz"
        restored = tmp_path / "restored.db"
        with gzip.open(snapshot, "rb") as source, restored.open("wb") as target:
            target.write(source.read())
        conn = sqlite3.connect(restored)
        try:
            assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
            assert conn.execute("SELECT COUNT(*) FROM records").fetchone()[0] == 1
        finally:
            conn.close()


def test_archive_repeat_is_idempotent_and_keeps_old_evidence(app, clean_db, tmp_path, monkeypatch):
    images = tmp_path / "images"
    archive = tmp_path / "archive"
    monkeypatch.setattr(storage, "IMAGES_DIR", images)
    monkeypatch.setattr(archive_service, "IMAGES_DIR", images)
    monkeypatch.setattr(archive_service, "ARCHIVE_DIR", archive)
    rel, _ = _image(images, "a.jpg")
    record_id = _record(app, image=rel)

    with app.app_context():
        first = archive_service.archive_year(2025)
        again = archive_service.archive_year(2025)
        assert again.id == first.id
        assert archive_service.verify_year(2025)["errors"] == []
        # after archive has formed, deleting the live record should not erase history
        rec = db.session.get(Record, record_id)
        rec.is_deleted = True
        rec.deleted_at = datetime.utcnow() - timedelta(days=999)
        db.session.commit()
        db.session.expire_all()
        from server.app.services.retention_service import purge_expired
        purge_expired(1)
        db.session.expire_all()
        assert db.session.get(Record, record_id) is None
        assert ArchiveItem.query.filter_by(record_id=record_id).one().record_snapshot
        resumed = archive_service.archive_year(2025)
        assert resumed.status == "verified"
        assert resumed.expected_records == 1
        assert resumed.archived_records == 1


def test_missing_image_marks_review_and_resume_fills_gap(app, clean_db, tmp_path, monkeypatch):
    images = tmp_path / "images"
    archive = tmp_path / "archive"
    monkeypatch.setattr(storage, "IMAGES_DIR", images)
    monkeypatch.setattr(archive_service, "IMAGES_DIR", images)
    monkeypatch.setattr(archive_service, "ARCHIVE_DIR", archive)
    rel, path = _image(images, "missing.jpg")
    record_id = _record(app, image=rel)
    path.unlink()

    with app.app_context():
        first = archive_service.archive_year(2025)
        assert first.status == "needs_review"
        assert first.missing_records == 1
        assert archive_service.missing_items(2025)[0].record_id == record_id
        path.write_bytes(b"recovered")
        second = archive_service.archive_year(2025)
        assert second.status == "verified"
        assert second.missing_records == 0
        assert second.archived_records == 1
        assert archive_service.verify_year(2025)["errors"] == []


def test_tamper_detected_and_archive_refuses_corrupt_fallback(app, clean_db, tmp_path, monkeypatch):
    images = tmp_path / "images"
    archive = tmp_path / "archive"
    monkeypatch.setattr(storage, "IMAGES_DIR", images)
    monkeypatch.setattr(archive_service, "IMAGES_DIR", images)
    monkeypatch.setattr(archive_service, "ARCHIVE_DIR", archive)
    rel, image_path = _image(images, "a.jpg", b"true-content")
    record_id = _record(app, image=rel)

    with app.app_context():
        archive_service.archive_year(2025)
        item = ArchiveItem.query.filter_by(record_id=record_id).one()
        archived = archive / item.archive_image_path
        archived.write_bytes(b"tampered")
        result = archive_service.verify_year(2025)
        assert result["failed"] == 1
        assert any("哈希不一致" in e for e in result["errors"])
        image_path.unlink(missing_ok=True)
        # 归档副本已经被篡改时宁可 404，也不能把坏文件冒充历史成品返回。
        assert archive_service.find_archived_image(record_id) is None


def test_http_image_endpoint_falls_back_to_archive(client, app, clean_db, tmp_path, monkeypatch):
    """运行图删掉以后，历史记录仍通过原图片接口读归档副本。"""
    images = tmp_path / "images"
    archive = tmp_path / "archive"
    monkeypatch.setattr(storage, "IMAGES_DIR", images)
    monkeypatch.setattr(archive_service, "IMAGES_DIR", images)
    monkeypatch.setattr(archive_service, "ARCHIVE_DIR", archive)
    rel, image_path = _image(images, "a.jpg", b"image-content")
    record_id = _record(app, image=rel)

    with app.app_context():
        archive_service.archive_year(2025)
        image_path.unlink(missing_ok=True)
    response = client.get(
        f"/api/v1/records/{record_id}/image", headers={"X-API-Key": "test-api-key-1234567890"}
    )
    assert response.status_code == 200
    assert response.data == b"image-content"


def test_storage_page_and_manual_archive_permissions(admin_client, app, clean_db, tmp_path, monkeypatch):
    images = tmp_path / "images"
    archive = tmp_path / "archive"
    monkeypatch.setattr(storage, "IMAGES_DIR", images)
    monkeypatch.setattr(archive_service, "IMAGES_DIR", images)
    monkeypatch.setattr(archive_service, "ARCHIVE_DIR", archive)
    monkeypatch.setattr("server.app.web.storage_archive.ARCHIVE_DIR", archive)
    rel, _ = _image(images, "a.jpg")
    _record(app, image=rel)

    page = admin_client.get("/storage-archive")
    assert page.status_code == 200
    html = page.get_data(as_text=True)
    assert "存储与归档" in html
    assert "执行或续跑归档" in html
    assert "ARCHIVE_DIR" in html
    assert 'name="archive_dir"' not in html

    import re
    token = re.search(r'<meta name="csrf-token" content="([^"]+)"', html).group(1)
    response = admin_client.post(
        "/storage-archive/run",
        data={"year": "2025", "_csrf": token},
        follow_redirects=True,
    )
    assert response.status_code == 200
    with app.app_context():
        run = ArchiveRun.query.filter_by(year=2025).one()
        assert run.status == "verified"
    files = admin_client.get("/storage-archive/2025/file/manifest")
    assert files.status_code == 200
    assert b"record_id" in files.data


def test_archive_rejects_image_directory_nesting(tmp_path, monkeypatch):
    images = tmp_path / "images"
    images.mkdir()
    monkeypatch.setattr(archive_service, "IMAGES_DIR", images)
    monkeypatch.setattr(archive_service, "ARCHIVE_DIR", images / "archive")
    try:
        archive_service.validate_target()
    except archive_service.ArchiveError as exc:
        assert "嵌套" in str(exc)
    else:
        raise AssertionError("归档目录不能嵌套在运行图片目录中")


def test_manifest_is_not_rewritten_when_live_record_changes(app, clean_db, tmp_path, monkeypatch):
    images = tmp_path / "images"
    archive = tmp_path / "archive"
    monkeypatch.setattr(storage, "IMAGES_DIR", images)
    monkeypatch.setattr(archive_service, "IMAGES_DIR", images)
    monkeypatch.setattr(archive_service, "ARCHIVE_DIR", archive)
    rel, _ = _image(images, "a.jpg")
    record_id = _record(app, image=rel, title="原始标题")
    with app.app_context():
        archive_service.archive_year(2025)
        root = archive / "2025"
        before = (root / "manifest.jsonl").read_bytes()
        rec = db.session.get(Record, record_id)
        rec.title = "改变后的标题"
        db.session.commit()
        # 记录变化后再次显式归档：历史条仍保留封存时快照，不能改写成新标题。
        archive_service.archive_year(2025)
        assert (root / "manifest.jsonl").read_bytes() == before


def test_diagnostics_retention_compresses_daily_counts(app, clean_db, tmp_path):
    from server.app.models import GenerationIssueDaily

    with app.app_context():
        db.session.add(GenerationEvent(
            event_id="a" * 32,
            outcome="faulted",
            phase="render",
            error_code="E1",
            issue_key="E1:render",
            started_at=datetime.utcnow() - timedelta(days=120),
        ))
        db.session.add(GenerationEvent(
            event_id="b" * 32,
            outcome="faulted",
            phase="render",
            error_code="E1",
            issue_key="E1:render",
            started_at=datetime.utcnow() - timedelta(days=1),
        ))
        db.session.commit()
        result = diagnostics_retention.purge_expired(90)
        assert result["events"] == 1
        assert GenerationEvent.query.count() == 1
        assert GenerationIssueDaily.query.one().occurrences == 1


