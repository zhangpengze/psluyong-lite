"""数据库备份 / 恢复测试（不依赖 Flask app，直接操作临时 SQLite 文件）"""

from __future__ import annotations

import gzip
import sqlite3
from pathlib import Path

import pytest

from server.backup import (
    REQUIRED_TABLES,
    create_backup,
    list_backups,
    restore_backup,
)

_SCHEMA = "\n".join(f"CREATE TABLE {t} (id TEXT);" for t in REQUIRED_TABLES)


def _make_db(path: Path, rows: int = 3) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    try:
        conn.executescript(_SCHEMA)
        for i in range(rows):
            conn.execute("INSERT INTO records (id) VALUES (?)", (f"r{i}",))
        conn.commit()
    finally:
        conn.close()


def _table_count(db_path: Path, table: str) -> int:
    conn = sqlite3.connect(db_path)
    try:
        return conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
    finally:
        conn.close()


@pytest.fixture()
def env(tmp_path: Path):
    src = tmp_path / "data" / "app.db"
    backups = tmp_path / "data" / "backups"
    _make_db(src)
    return src, backups


def test_create_backup_and_roundtrip(env, tmp_path: Path):
    src, backups = env
    archive = create_backup(src, backups, keep=10)
    assert archive.exists() and archive.suffix == ".gz"

    target = tmp_path / "restored" / "app.db"
    target.parent.mkdir(parents=True)
    target.touch()  # 恢复要求目标库已存在
    restore_backup(archive, target)

    assert _table_count(target, "records") == 3
    # 目标库里应包含全部核心表
    conn = sqlite3.connect(target)
    try:
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    finally:
        conn.close()
    assert set(REQUIRED_TABLES) <= tables


def test_backup_keeps_recent_n(env):
    src, backups = env
    for _ in range(3):
        create_backup(src, backups, keep=2)
    assert len(list_backups(backups)) == 2


def test_failed_verification_leaves_no_archive(env, monkeypatch):
    """校验不过的备份必须删掉，不能留在备份目录里冒充"最新的一份"。

    以前 gzip 直接写最终文件名，校验抛错只清掉了中间文件——坏档按 mtime
    排在最前，仪表盘拿它显示"最后备份时间"并亮绿点。
    """
    import server.backup.store as store_mod

    src, backups = env
    good = create_backup(src, backups, keep=3)
    monkeypatch.setattr(store_mod, "_verify_archive", lambda _p: (_ for _ in ()).throw(RuntimeError("坏档")))

    with pytest.raises(RuntimeError):
        create_backup(src, backups, keep=3)

    assert list(backups.glob("*.db.gz")) == [good], "坏档没被清掉"
    assert list(backups.glob("*.tmp")) == [], "中间文件也不该留下"


def test_rehearse_does_not_touch_target(env, tmp_path: Path):
    src, backups = env
    archive = create_backup(src, backups, keep=1)

    target = tmp_path / "app.db"
    target.write_bytes(b"original")  # 非法 sqlite，若真被覆盖后续会炸
    restore_backup(archive, target, rehearse=True)
    assert target.read_bytes() == b"original"


def test_restore_rejects_corrupt_archive(env, tmp_path: Path):
    src, backups = env
    bad = backups / "bad.db.gz"
    backups.mkdir(parents=True, exist_ok=True)
    bad.write_bytes(b"this is not gzip")

    target = tmp_path / "app.db"
    _make_db(target, rows=1)
    with pytest.raises(Exception):
        restore_backup(bad, target)
    # 原库必须原封不动
    assert _table_count(target, "records") == 1


def test_verify_rejects_db_missing_core_tables(env, tmp_path: Path):
    """缺核心表的备份必须在校验时拦下——留个坏库当保险等于没有保险"""
    src, backups = env
    incomplete = tmp_path / "incomplete.db"
    conn = sqlite3.connect(incomplete)
    try:
        conn.execute("CREATE TABLE records (id TEXT)")
        conn.commit()
    finally:
        conn.close()

    # 直接 gzip 一个不完整的库，绕过 create_backup 的校验，验证恢复路径会拦
    backups.mkdir(parents=True, exist_ok=True)
    archives = backups / "incomplete.db.gz"
    with open(incomplete, "rb") as raw, gzip.open(archives, "wb") as gz:
        gz.write(raw.read())

    target = tmp_path / "target.db"
    _make_db(target)
    with pytest.raises(RuntimeError, match="核心表"):
        restore_backup(archives, target)


# ==================== 成品图镜像 ====================


def test_mirror_images_copies_once_then_skips(tmp_path):
    """首次全量复制，第二次只补新增；已存在的同大小文件不重拷"""
    from server.backup import mirror_images

    src = tmp_path / "images"
    dst = tmp_path / "mirror"
    (src / "2026" / "10" / "23").mkdir(parents=True)
    (src / "2026" / "10" / "23" / "a.jpg").write_bytes(b"x" * 100)
    (src / "2026" / "10" / "23" / "b.jpg").write_bytes(b"y" * 50)

    first = mirror_images(src, dst)
    assert first["copied"] == 2 and first["failed"] == 0
    assert (dst / "2026" / "10" / "23" / "a.jpg").read_bytes() == b"x" * 100

    # 再跑一次：全部跳过，不重复写
    second = mirror_images(src, dst)
    assert second["copied"] == 0 and second["skipped"] == 2

    # 新增一张：只补这一张
    (src / "2026" / "10" / "23" / "c.jpg").write_bytes(b"z" * 10)
    third = mirror_images(src, dst)
    assert third["copied"] == 1
    assert (dst / "2026" / "10" / "23" / "c.jpg").exists()


def test_mirror_images_overwrites_changed_size(tmp_path):
    """同文件名但大小变了（重出图）要覆盖，不能因为"目标已存在"就跳过"""
    from server.backup import mirror_images

    src = tmp_path / "images"
    dst = tmp_path / "mirror"
    src.mkdir()
    (src / "a.jpg").write_bytes(b"1" * 10)
    mirror_images(src, dst)

    (src / "a.jpg").write_bytes(b"2" * 99)
    result = mirror_images(src, dst)
    assert result["copied"] == 1
    assert (dst / "a.jpg").read_bytes() == b"2" * 99


def test_mirror_images_repairs_same_size_corruption(tmp_path):
    """大小一样不等于内容一致；损坏副本必须能被下一轮修复。"""
    from server.backup import mirror_images

    src = tmp_path / "images"
    dst = tmp_path / "mirror"
    src.mkdir()
    (src / "a.jpg").write_bytes(b"good")
    mirror_images(src, dst)
    (dst / "a.jpg").write_bytes(b"evil")
    result = mirror_images(src, dst)
    assert result["copied"] == 1
    assert (dst / "a.jpg").read_bytes() == b"good"


def test_mirror_images_missing_source_raises(tmp_path):
    from server.backup import mirror_images

    with pytest.raises(FileNotFoundError):
        mirror_images(tmp_path / "nope", tmp_path / "mirror")


@pytest.mark.parametrize("fail", [True, False])
def test_restore_target_volume_and_snapshot(env, tmp_path, monkeypatch, fail):
    from server.backup import store

    source, backups = env
    archive = create_backup(source, backups, keep=2)
    target = tmp_path / "other-volume" / "app.db"
    _make_db(target, rows=7)
    replace = store.os.replace

    def same_volume_only(old, new):
        assert target.parent in Path(old).parents and target.parent in Path(new).parents
        if fail and new == target:
            raise PermissionError("in use")
        replace(old, new)

    monkeypatch.setattr(store.os, "replace", same_volume_only)
    restore_backup(archive, target, rehearse=True)
    assert _table_count(target, "records") == 7
    if fail:
        with pytest.raises(PermissionError):
            restore_backup(archive, target)
    else:
        restore_backup(archive, target)
    assert _table_count(target, "records") == (7 if fail else 3)
    assert _table_count(next(target.parent.glob("*.pre-restore-*")), "records") == 7
    assert not list(target.parent.glob(".restore-*"))


def test_restore_refuses_live_service_and_preserves_wal(env):
    from server.backup.store import maintenance_lock

    source, backups = env
    archive = create_backup(source, backups, keep=2)
    conn = sqlite3.connect(source)
    try:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("INSERT INTO records VALUES ('new')")
        conn.commit()
        with maintenance_lock(source), pytest.raises(RuntimeError, match="停止服务"):
            restore_backup(archive, source)
        assert Path(str(source) + "-wal").exists()
        assert _table_count(source, "records") == 4
    finally:
        conn.close()


def test_mirror_rejects_recursive_destination(tmp_path):
    from server.backup import mirror_images

    images = tmp_path / "images"
    images.mkdir()
    for target in (images, images / "mirror", tmp_path):
        with pytest.raises(RuntimeError, match="嵌套"):
            mirror_images(images, target)


def test_required_tables_match_current_models():
    """模型新增业务表却忘了登记备份校验清单，会在恢复后才暴露缺表。"""
    from server.app import create_app
    from server.app.config import Config
    from server.app.db import db

    app = create_app(Config)
    with app.app_context():
        actual = set(db.metadata.tables)
    assert set(REQUIRED_TABLES) == actual
