"""回收站保留期清理：只动"过期的软删除数据"，图片跟着一起删。

`deleted_at` 的注释一直写着"日后自动清理用"，这个任务就是那句承诺的实现。
这里重点盯三件容易写错的事：
  1. 边界只按 `deleted_at` 判，不能顺手把正常记录删了；
  2. 图片文件必须跟着删，否则库里没记录、盘上永远堆着孤儿文件；
  3. 图片删失败不能回滚记录——一张被占用的图会让任务每晚卡在同一条上。
"""

from __future__ import annotations

import uuid
from datetime import timedelta

from server.app.db import db
from server.app.models import Record, utcnow
from server.app.services import retention_service


def _make_record(
    app, *, deleted_days_ago=None, soft_deleted=False, image_path=None, thumb_path=None
):
    """造一条记录。deleted_days_ago=None 表示未删除。

    标题带唯一后缀：库上有"同一天 + 员工 + 模板 + 作者 + 标题"的去重索引，
    多条记录用同一个标题会直接撞 UNIQUE。
    """
    with app.app_context():
        record = Record(
            work_date=utcnow().date(),
            employee_name="张三",
            template_name="模板A", journal_name="模板A",
            partner_name="客户A",
            author="作者",
            title=f"标题-{uuid.uuid4().hex[:8]}",
            image_path=image_path,
            thumb_path=thumb_path,
        )
        if deleted_days_ago is not None:
            record.is_deleted = True
            record.deleted_at = utcnow() - timedelta(days=deleted_days_ago)
        elif soft_deleted:
            # 历史脏数据：标记了软删除却没有 deleted_at，没有时间基准
            record.is_deleted = True
        db.session.add(record)
        db.session.commit()
        return record.id


def _ids(app):
    with app.app_context():
        return [r.id for r in Record.query.order_by(Record.id).all()]


def _image_tree(images_dir, name: str):
    """在临时图片目录里落一个文件，返回相对 IMAGES_DIR 的路径（与库内写法一致）。"""
    path = images_dir / "2026" / "01" / "01" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"fake-image-bytes")
    return f"2026/01/01/{name}"


def test_purge_deletes_expired_records_and_images(app, clean_db, tmp_path, monkeypatch):
    monkeypatch.setattr("server.app.storage.IMAGES_DIR", tmp_path)
    image = _image_tree(tmp_path, "old.jpg")
    thumb = _image_tree(tmp_path, "old_thumb.jpg")
    old_id = _make_record(app, deleted_days_ago=40, image_path=image, thumb_path=thumb)

    with app.app_context():
        result = retention_service.purge_expired(retention_days=30)

    assert result == {"enabled": True, "days": 30, "records": 1, "images": 2}
    assert _ids(app) == []
    assert not (tmp_path / image).exists(), "原图必须跟着记录一起删"
    assert not (tmp_path / thumb).exists(), "缩略图同样要删"
    assert old_id not in _ids(app)


def test_purge_counts_only_files_actually_removed(app, clean_db, tmp_path, monkeypatch):
    """图片本就不在/删不掉时，清理统计不能把尝试次数当成功次数。"""
    monkeypatch.setattr("server.app.storage.IMAGES_DIR", tmp_path)
    image = _image_tree(tmp_path, "gone.jpg")
    (tmp_path / image).unlink()  # 记录还引用着，但文件已被外部删掉
    _make_record(app, deleted_days_ago=40, image_path=image, thumb_path="2026/01/01/never.jpg")

    with app.app_context():
        result = retention_service.purge_expired(retention_days=30)

    assert result["records"] == 1 and result["images"] == 0


def test_purge_keeps_records_inside_retention_window(app, clean_db, tmp_path, monkeypatch):
    monkeypatch.setattr("server.app.storage.IMAGES_DIR", tmp_path)
    image = _image_tree(tmp_path, "recent.jpg")
    recent_id = _make_record(app, deleted_days_ago=3, image_path=image)

    with app.app_context():
        result = retention_service.purge_expired(retention_days=30)

    assert result["records"] == 0
    assert _ids(app) == [recent_id]
    assert (tmp_path / image).exists(), "没到期的回收站不能被清"


def test_purge_never_touches_active_records(app, clean_db, tmp_path, monkeypatch):
    monkeypatch.setattr("server.app.storage.IMAGES_DIR", tmp_path)
    image = _image_tree(tmp_path, "active.jpg")
    active_id = _make_record(app, image_path=image)
    # 一条没设 deleted_at 的软删除记录（历史脏数据）：没有时间基准，不能猜着删
    dirty_id = _make_record(app, soft_deleted=True, image_path=None)

    with app.app_context():
        result = retention_service.purge_expired(retention_days=1)

    assert result["records"] == 0
    assert sorted(_ids(app)) == sorted([active_id, dirty_id])
    assert (tmp_path / image).exists()


def test_purge_disabled_when_days_not_positive(app, clean_db, tmp_path, monkeypatch):
    monkeypatch.setattr("server.app.storage.IMAGES_DIR", tmp_path)
    image = _image_tree(tmp_path, "ancient.jpg")
    _make_record(app, deleted_days_ago=9999, image_path=image)

    with app.app_context():
        for days in (0, -1):
            result = retention_service.purge_expired(retention_days=days)
            assert result["enabled"] is False and result["records"] == 0

    assert _ids(app), "关闭自动清理时一条都不能删"
    assert (tmp_path / image).exists()


def test_purge_uses_config_default(app, clean_db, tmp_path, monkeypatch):
    monkeypatch.setattr("server.app.storage.IMAGES_DIR", tmp_path)
    monkeypatch.setattr("server.app.services.retention_service.Config.RETENTION_DAYS", 7)
    _make_record(app, deleted_days_ago=30)

    with app.app_context():
        result = retention_service.purge_expired()

    assert result["enabled"] is True and result["days"] == 7 and result["records"] == 1


def test_image_delete_failure_does_not_block_record_removal(app, clean_db, tmp_path, monkeypatch):
    """文件删失败只记日志：记录该删还是删，否则任务每晚重试同一批。"""
    monkeypatch.setattr("server.app.storage.IMAGES_DIR", tmp_path)
    image = _image_tree(tmp_path, "locked.jpg")
    _make_record(app, deleted_days_ago=40, image_path=image)

    def boom(*_args, **_kwargs):
        raise OSError(13, "Permission denied")

    monkeypatch.setattr("pathlib.Path.unlink", boom)

    with app.app_context():
        result = retention_service.purge_expired(retention_days=30)

    assert result["records"] == 1
    assert _ids(app) == [], "图片删不掉也不能把记录留在库里反复重试"
