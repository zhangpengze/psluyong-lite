"""年度归档引擎。

归档的目标不是搬走运行图片，而是为每一年的成功投稿留下一份不依赖
当前数据库、可单独校验和恢复的成果包。正常图片继续留在 IMAGES_DIR，
归档目录只追加副本；只有管理员将来明确启用清理时才允许动运行副本。
"""

from __future__ import annotations

import csv
import gzip
import hashlib
import json
import logging
import os
import shutil
import sqlite3
import uuid
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path, PurePosixPath

from ..config import ARCHIVE_DIR, IMAGES_DIR, Config
from ..db import db, utcnow
from ..models import ArchiveItem, ArchiveRun, Record, STATUS_SUCCESS
from ..storage import resolve_image_path
from ..timeutil import business_now

logger = logging.getLogger(__name__)

RUN_PENDING = "pending"
RUN_RUNNING = "running"
RUN_VERIFIED = "verified"
RUN_REVIEW = "needs_review"
RUN_FAILED = "failed"

ITEM_ARCHIVED = "archived"
ITEM_MISSING = "missing"

ACTIVE_STATUSES = (RUN_PENDING, RUN_RUNNING, RUN_REVIEW, RUN_FAILED)


class ArchiveError(RuntimeError):
    """归档任务无法开始或不能完成。"""


@dataclass(frozen=True)
class ArchivePaths:
    root: Path
    images: Path
    manifest: Path
    csv: Path
    checksums: Path
    readme: Path
    snapshot: Path


def _safe_part(value: object, limit: int) -> str:
    """生成跨 Windows/Linux 都安全的单层目录或文件名片。"""
    text = str(value or "").strip()
    text = "".join("_" if ch in '<>:"/\\|?*' or ord(ch) < 32 else ch for ch in text)
    text = "_".join(text.split())
    text = text.strip(" .")[:limit].rstrip(" .")
    if not text:
        return "未填写"
    stem = text.split(".", 1)[0].upper()
    reserved = {"CON", "PRN", "AUX", "NUL"} | {f"COM{i}" for i in range(1, 10)} | {
        f"LPT{i}" for i in range(1, 10)
    }
    return f"_{text}" if stem in reserved else text


def archive_paths(year: int, archive_dir: Path | None = None) -> ArchivePaths:
    root = (archive_dir or ARCHIVE_DIR) / str(year)
    return ArchivePaths(
        root=root,
        images=root / "images",
        manifest=root / "manifest.jsonl",
        csv=root / "submissions.csv",
        checksums=root / "checksums.sha256",
        readme=root / "README.txt",
        snapshot=root / f"database-{year}.db.gz",
    )


def _target_relative_path(record: Record) -> PurePosixPath:
    day = record.work_date
    if not day:
        raise ArchiveError(f"记录 #{record.id} 缺少工作日期")
    suffix = Path(record.image_path or "image.jpg").suffix.lower() or ".jpg"
    if suffix not in {".jpg", ".jpeg", ".png", ".tif", ".tiff"}:
        suffix = ".jpg"
    digest = hashlib.sha256(
        f"{record.id}:{record.image_path or ''}".encode("utf-8")
    ).hexdigest()[:8]
    stem = "__".join(
        (
            _safe_part(record.employee_name, 30),
            _safe_part(record.author, 30),
            _safe_part(record.title, 70),
            f"r{record.id}",
            digest,
        )
    )
    return (
        PurePosixPath("images")
        / f"{day.month:02d}月"
        / f"{day.day:02d}日"
        / _safe_part(record.partner_name, 40)
        / _safe_part(record.template_name, 50)
        / f"{stem}{suffix}"
    )


def _inside(base: Path, candidate: Path) -> bool:
    try:
        candidate.resolve().relative_to(base.resolve())
        return True
    except (OSError, ValueError):
        return False


def safe_archive_path(relative: str, archive_dir: Path | None = None) -> Path | None:
    """把数据库中的归档相对路径收敛到 ARCHIVE_DIR 内。"""
    text = (relative or "").replace("\\", "/").strip()
    if not text or text.startswith("/") or ".." in PurePosixPath(text).parts:
        return None
    base = archive_dir or ARCHIVE_DIR
    candidate = base.joinpath(*PurePosixPath(text).parts)
    return candidate if _inside(base, candidate) else None


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _copy_atomic(source: Path, target: Path, expected_sha: str | None = None) -> tuple[str, int]:
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(f".{target.name}.{uuid.uuid4().hex[:8]}.tmp")
    try:
        shutil.copy2(source, tmp)
        digest = _sha256(tmp)
        if expected_sha and digest != expected_sha:
            raise ArchiveError(f"归档副本哈希不一致: {target.name}")
        os.replace(tmp, target)
        return digest, target.stat().st_size
    finally:
        tmp.unlink(missing_ok=True)


def _record_row(record: Record) -> dict:
    return {
        "record_id": record.id,
        "work_date": record.work_date.isoformat() if record.work_date else None,
        "employee_name": record.employee_name,
        # 所属期刊与期刊时间是两个维度。历史归档若只留 PSD 时间，主管
        # 清理记录后无法判断同模板名的真实业务归属。
        "journal_name": record.journal_name or (record.journal.name if record.journal else ""),
        "template_id": record.template_id or "",
        "source_template_name": record.source_template_name or record.template_name,
        "source_partner_name": record.source_partner_name or record.partner_name,
        "generated_at": record.generated_at.isoformat() + "Z" if record.generated_at else None,
        "warnings": record.warnings or "",
        "partner_name": record.partner_name,
        "template_name": record.template_name,
        "author": record.author,
        "title": record.title,
        "image_filename": record.image_filename,
        "status": record.status,
        "created_at": record.created_at.replace(tzinfo=None).isoformat() + "Z" if record.created_at else None,
        "processing_ms": record.processing_ms or 0,
        "client_machine": record.client_machine or "",
        "ps_version": record.ps_version or "",
    }


def _write_jsonl(path: Path, rows: list[dict]) -> None:
    tmp = path.with_name(f".{path.name}.{uuid.uuid4().hex[:8]}.tmp")
    try:
        with tmp.open("w", encoding="utf-8", newline="\n") as stream:
            for row in rows:
                stream.write(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n")
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def _write_csv(path: Path, rows: list[dict]) -> None:
    headers = [
        ("record_id", "记录ID"), ("work_date", "工作日期"), ("employee_name", "员工"),
        ("journal_name", "所属期刊"), ("partner_name", "合作代理"),
        ("template_name", "期刊时间"), ("author", "作者"),
        ("title", "标题"), ("image_filename", "原始文件名"), ("status", "状态"),
        ("created_at", "入库时间"), ("processing_ms", "生成耗时（毫秒）"),
        ("client_machine", "提交设备"), ("ps_version", "Photoshop 版本"),
    ]
    tmp = path.with_name(f".{path.name}.{uuid.uuid4().hex[:8]}.tmp")
    try:
        with tmp.open("w", encoding="utf-8-sig", newline="") as stream:
            writer = csv.writer(stream)
            writer.writerow([label for _key, label in headers])
            for row in rows:
                values = []
                for key, _label in headers:
                    value = row.get(key)
                    value = "" if value is None else str(value)
                    if value.startswith(("=", "+", "-", "@")):
                        value = "\t" + value
                    values.append(value)
                writer.writerow(values)
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def _write_readme(path: Path, year: int, archived: int, missing: int) -> None:
    content = f"""年度投稿归档 {year}

本目录由服务端年度归档任务生成，正常录用记录和运行图片不会被自动删除。

内容：
- images/：按工作日期、合作代理、期刊分层保存的图片副本
- manifest.jsonl：每条成功投稿的一行 JSON 索引，含来源和归档相对路径
- submissions.csv：便于人工核对的年度成果清单
- checksums.sha256：本年度数据和归档文件的标准 SHA-256
- database-{year}.db.gz：归档完成时的 SQLite 压缩快照

本次归档记录：{archived} 条
缺失图片记录：{missing} 条
生成时间：{business_now().isoformat(timespec='seconds')}

校验：
python -m server.archive verify {year}

注意：单盘阶段归档和运行数据在同一存储上，只能防逻辑误删；
整盘损坏的防护需要在第二块盘或外部存储上保留第二份副本。
"""
    path.write_text(content, encoding="utf-8", newline="\n")


def _write_archive_index(path: Path, run: ArchiveRun) -> None:
    """机器可读的批次入口；任何文件缺失都能在读取前先发现。"""
    payload = {
        "format_version": 1,
        "year": run.year,
        "sealed": True,
        "expected_records": run.expected_records,
        "archived_records": run.archived_records,
        "missing_records": run.missing_records,
        "manifest": run.manifest_path,
        "database_snapshot": run.db_snapshot_path,
    }
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
        newline="\n",
    )


def _write_checksums(
    path: Path, rows: list[dict], extra_paths: list[Path], archive_root: Path
) -> None:
    lines: list[str] = []
    for row in rows:
        for key, digest_key in (
            ("archive_image_path", "sha256"),
            ("archive_thumb_path", "thumb_sha256"),
        ):
            rel = row.get(key)
            digest = row.get(digest_key)
            if rel and digest:
                lines.append(f"{digest}  {rel}")
    for extra in extra_paths:
        if extra.exists() and extra.is_file():
            lines.append(
                f"{_sha256(extra)}  {extra.relative_to(archive_root).as_posix()}"
            )
    tmp = path.with_name(f".{path.name}.{uuid.uuid4().hex[:8]}.tmp")
    try:
        tmp.write_text("\n".join(sorted(set(lines))) + ("\n" if lines else ""), encoding="utf-8")
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def _snapshot_database(target: Path, db_path: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp_db = target.with_name(f".{target.name}.{uuid.uuid4().hex[:8]}.db")
    tmp_gz = target.with_name(f".{target.name}.{uuid.uuid4().hex[:8]}.gz")
    try:
        src = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
        try:
            dst = sqlite3.connect(tmp_db)
            try:
                src.backup(dst)
                result = dst.execute("PRAGMA integrity_check").fetchone()
                if not result or result[0] != "ok":
                    raise ArchiveError("年度数据库快照完整性校验失败")
                from server.backup.store import _check_db

                _check_db(tmp_db)
            finally:
                dst.close()
        finally:
            src.close()
        with tmp_db.open("rb") as raw, gzip.open(tmp_gz, "wb", compresslevel=6) as gz:
            shutil.copyfileobj(raw, gz, length=1024 * 1024)
        os.replace(tmp_gz, target)
    finally:
        tmp_db.unlink(missing_ok=True)
        tmp_gz.unlink(missing_ok=True)


def _database_file() -> Path:
    uri = Config.SQLALCHEMY_DATABASE_URI
    prefix = "sqlite:///"
    if not uri.startswith(prefix):
        raise ArchiveError("年度归档只支持 SQLite")
    return Path(uri[len(prefix):])


def _inside_any(path: Path, parents: tuple[Path, ...]) -> bool:
    return any(_inside(parent, path) for parent in parents)


def validate_target(archive_dir: Path | None = None, *, create: bool = True) -> Path:
    target = (archive_dir or ARCHIVE_DIR).resolve()
    if create:
        target.mkdir(parents=True, exist_ok=True)
    if not os.access(target, os.W_OK):
        raise ArchiveError(f"归档目录不可写: {target}")
    if _inside_any(target, (IMAGES_DIR.resolve(),)) or _inside_any(IMAGES_DIR.resolve(), (target,)):
        raise ArchiveError("归档目录与运行图片目录不能相同或互相嵌套")
    return target


def ensure_space(path: Path, required_bytes: int) -> None:
    parent = path
    while not parent.exists() and parent.parent != parent:
        parent = parent.parent
    usage = shutil.disk_usage(parent)
    if required_bytes and usage.free < required_bytes:
        raise ArchiveError(
            f"归档目录空间不足，需要约 {required_bytes / 1024**3:.2f} GB，"
            f"可用 {usage.free / 1024**3:.2f} GB"
        )
    after_percent = (usage.free - required_bytes) * 100 / usage.total if usage.total else 0
    if after_percent < Config.ARCHIVE_MIN_FREE_PERCENT:
        raise ArchiveError(
            f"归档后剩余空间将低于 {Config.ARCHIVE_MIN_FREE_PERCENT:g}%"
            f"（预计 {after_percent:.1f}%）"
        )


def _source_files(record: Record) -> tuple[Path | None, Path | None]:
    original = resolve_image_path(record.image_path) if record.image_path else None
    thumb = resolve_image_path(record.thumb_path) if record.thumb_path else None
    if original is not None and not original.is_file():
        original = None
    if thumb is not None and not thumb.is_file():
        thumb = None
    return original, thumb


def _archive_one(year_root: Path, archive_root: Path, record: Record) -> ArchiveItem:
    source, thumb = _source_files(record)
    rel = _target_relative_path(record)
    item = ArchiveItem(
        record_id=record.id,
        work_date=record.work_date,
        employee_name=record.employee_name,
        journal_name=record.journal_name or (record.journal.name if record.journal else ""),
        template_name=record.template_name,
        partner_name=record.partner_name,
        author=record.author,
        title=record.title,
        image_filename=record.image_filename,
        # 非 UTF-8 文件名在部分 Linux 挂载上会变成 surrogateescape，不能直接
        # 写 archive.json / manifest.jsonl；转义形式仍保留原始中文语义。
        record_snapshot=json.dumps(_record_row(record), ensure_ascii=True),
        source_image_path=record.image_path,
        source_thumb_path=record.thumb_path,
        status=ITEM_MISSING,
        size_bytes=0,
    )
    if source is None:
        return item
    image_target = year_root / rel
    image_sha, image_size = _copy_atomic(source, image_target)
    item.archive_image_path = image_target.relative_to(archive_root).as_posix()
    item.sha256 = image_sha
    item.size_bytes = image_size
    item.status = ITEM_ARCHIVED
    if thumb is not None:
        thumb_target = (
            year_root
            / rel.parent
            / f"{Path(rel.name).stem}_thumb.jpg"
        )
        thumb_sha, thumb_size = _copy_atomic(thumb, thumb_target)
        item.archive_thumb_path = thumb_target.relative_to(archive_root).as_posix()
        item.thumb_sha256 = thumb_sha
        item.size_bytes += thumb_size
    return item


def _manifest_row(item: ArchiveItem, record: Record | None, year: int) -> dict:
    live = _record_row(record) if record is not None else {}
    try:
        snapshot = json.loads(item.record_snapshot) if item.record_snapshot else {}
    except (TypeError, ValueError):
        snapshot = {}
    base = {
        "record_id": item.record_id,
        "work_date": item.work_date.isoformat() if item.work_date else None,
        "employee_name": item.employee_name,
        "journal_name": item.journal_name or "",
        "partner_name": item.partner_name,
        "template_name": item.template_name,
        "author": item.author,
        "title": item.title,
        "image_filename": item.image_filename,
        "status": "archived",
        "created_at": None,
        "processing_ms": 0,
        "client_machine": "",
        "ps_version": "",
    }
    base.update(live)
    # 已封存的批次以归档条目里的快照为准；当前 records 后来怎样变化都不能
    # 悄悄改写已经交付的历史清单。
    base.update(snapshot if isinstance(snapshot, dict) else {})
    base["record_id"] = item.record_id
    base["image_filename"] = item.image_filename
    row = base
    row.update({
        "archive_year": year,
        "source_image_path": item.source_image_path,
        "source_thumb_path": item.source_thumb_path,
        "archive_image_path": item.archive_image_path,
        "archive_thumb_path": item.archive_thumb_path,
        "size_bytes": item.size_bytes,
        "sha256": item.sha256,
        "thumb_sha256": item.thumb_sha256,
        "archived_at": item.created_at.isoformat() + "Z" if item.created_at else None,
        "item_status": item.status,
    })
    return row


def _finalize(root: Path, run: ArchiveRun) -> dict:
    items = (
        ArchiveItem.query.filter_by(run_id=run.id)
        .order_by(ArchiveItem.record_id)
        .all()
    )
    record_ids = [item.record_id for item in items]
    records = (
        {record.id: record for record in Record.query.filter(Record.id.in_(record_ids)).all()}
        if record_ids
        else {}
    )
    rows = [_manifest_row(item, records.get(item.record_id), run.year) for item in items]
    paths = archive_paths(run.year, root)
    paths.root.mkdir(parents=True, exist_ok=True)
    run.manifest_path = paths.manifest.relative_to(root).as_posix()
    run.db_snapshot_path = paths.snapshot.relative_to(root).as_posix()
    _write_jsonl(paths.manifest, rows)
    _write_csv(paths.csv, rows)
    _snapshot_database(paths.snapshot, _database_file())
    _write_readme(paths.readme, run.year, run.archived_records, run.missing_records)
    _write_archive_index(paths.root / "archive.json", run)
    _write_checksums(
        paths.checksums,
        rows,
        [paths.manifest, paths.csv, paths.snapshot, paths.readme, paths.root / "archive.json"],
        root,
    )
    return {"items": items, "rows": rows, "paths": paths}


def _valid_archived_item(item: ArchiveItem, root: Path) -> bool:
    """归档副本存在且原图/已有缩略图哈希仍一致。"""
    if item.status != ITEM_ARCHIVED:
        return False
    image = safe_archive_path(item.archive_image_path or "", root)
    if (
        image is None
        or not image.is_file()
        or not item.sha256
        or _sha256(image) != item.sha256
    ):
        return False
    if item.archive_thumb_path:
        thumb = safe_archive_path(item.archive_thumb_path, root)
        if (
            thumb is None
            or not thumb.is_file()
            or not item.thumb_sha256
            or _sha256(thumb) != item.thumb_sha256
        ):
            return False
    return True


def _archive_year(year: int) -> ArchiveRun:
    """归档一个已关闭年度；重复调用继续同一年度批次。"""
    if year < 2000 or year > business_now().year - 1:
        raise ArchiveError("只能归档已经结束的年度")
    root = validate_target()
    run = ArchiveRun.query.filter_by(year=year).first()
    records = (
        Record.query.filter(
            Record.work_date >= date(year, 1, 1),
            Record.work_date <= date(year, 12, 31),
            Record.is_deleted.is_(False),
            Record.status == STATUS_SUCCESS,
        )
        .order_by(Record.work_date, Record.id)
        .all()
    )
    if run is None and not records:
        raise ArchiveError(f"{year} 年没有可归档的成功投稿")
    if run is None:
        run = ArchiveRun(year=year, status=RUN_PENDING)
        db.session.add(run)
        db.session.commit()

    paths = archive_paths(year, root)
    active_ids = {record.id for record in records}
    existing = {
        item.record_id: item
        for item in ArchiveItem.query.filter_by(run_id=run.id).all()
    }
    if run.status == RUN_VERIFIED and active_ids <= set(existing):
        if all(
            _valid_archived_item(existing[record_id], root)
            for record_id in active_ids
            if existing[record_id].status == ITEM_ARCHIVED
        ):
            return run
    # 批次一旦形成就是历史证据：后来进入回收站或已从业务表消失的记录，
    # 不因管理员修复缺图而“续跑”一次就被从归档清单抹掉。
    expected_ids = active_ids | set(existing)
    run.status = RUN_RUNNING
    run.expected_records = len(expected_ids)
    run.archived_records = 0
    run.missing_records = 0
    run.total_bytes = 0
    run.manifest_path = None
    run.db_snapshot_path = None
    run.started_at = utcnow()
    run.completed_at = None
    run.error_message = None
    db.session.commit()

    try:
        estimated = 0
        for record in records:
            prior = existing.get(record.id)
            if prior is not None and _valid_archived_item(prior, root):
                continue
            estimated += sum(
                path.stat().st_size
                for path in _source_files(record)
                if path is not None
            )
        ensure_space(root, estimated)
        for record_id, prior in existing.items():
            if record_id not in active_ids:
                if prior.status == ITEM_ARCHIVED:
                    run.archived_records += 1
                    run.total_bytes += prior.size_bytes
                else:
                    run.missing_records += 1
        for offset in range(0, len(records), max(1, Config.ARCHIVE_BATCH_SIZE)):
            batch = records[offset:offset + max(1, Config.ARCHIVE_BATCH_SIZE)]
            for record in batch:
                prior = existing.get(record.id)
                reusable = prior is not None and _valid_archived_item(prior, root)
                if reusable:
                    run.archived_records += 1
                    run.total_bytes += prior.size_bytes
                    continue
                if prior is not None and prior.status == ITEM_ARCHIVED:
                    # 归档文件损坏时，只有运行目录仍有源图才重做副本；
                    # 源图也不在时保留原条目，让校验明确报损坏。
                    source, _thumb = _source_files(record)
                    if source is None:
                        run.archived_records += 1
                        run.total_bytes += prior.size_bytes
                        continue
                if prior is not None:
                    # 对同一记录重做时先撤掉旧清单条目，避免 run_id + record_id
                    # 唯一索引与本次新增撞车；旧文件由原子替换原位覆盖，不另造新冗余。
                    db.session.delete(prior)
                    db.session.flush()
                item = _archive_one(paths.root, root, record)
                item.run_id = run.id
                db.session.add(item)
                if item.status == ITEM_ARCHIVED:
                    run.archived_records += 1
                else:
                    run.missing_records += 1
                run.total_bytes += item.size_bytes
            db.session.commit()

        result = _finalize(root, run)
        run.manifest_path = result["paths"].manifest.relative_to(root).as_posix()
        run.db_snapshot_path = result["paths"].snapshot.relative_to(root).as_posix()
        run.completed_at = utcnow()
        db.session.commit()
        verification = _verify_run(run, root)
        if verification["errors"]:
            run.status = RUN_REVIEW
        run.error_message = "；".join(verification["errors"])[:2000]
        db.session.commit()
        logger.info(
            "年度归档完成 year=%s records=%s archived=%s missing=%s bytes=%s status=%s",
            year, run.expected_records, run.archived_records, run.missing_records,
            run.total_bytes, run.status,
        )
        return run
    except Exception as exc:
        db.session.rollback()
        run = ArchiveRun.query.filter_by(year=year).first()
        if run is not None:
            run.status = RUN_FAILED
            run.error_message = f"{type(exc).__name__}: {exc}"[:2000]
            run.completed_at = utcnow()
            db.session.commit()
        raise


@contextmanager
def _archive_lock(root: Path):
    from server.backup.store import _exclusive_lock

    try:
        with _exclusive_lock(root / "archive.lock", timeout_s=0):
            yield
    except ArchiveError:
        raise
    except RuntimeError as exc:
        if "正在使用" in str(exc) or "维护任务" in str(exc):
            raise ArchiveError("另一个年度归档任务正在运行，请稍后重试") from exc
        raise


def archive_year(year: int) -> ArchiveRun:
    """公开入口保留单一函数名，便于 CLI、后台和调度器共用。"""
    from . import ops_state

    try:
        root = validate_target()
        with _archive_lock(root):
            run = _archive_year(year)
    except Exception as exc:
        ops_state.mark("archive", ok=False, detail=f"{year}: {type(exc).__name__}: {exc}")
        raise
    ops_state.mark(
        "archive",
        ok=run.status in (RUN_VERIFIED, RUN_REVIEW),
        detail=f"{year}: {run.status} · 缺失 {run.missing_records}",
    )
    return run


def resume_incomplete() -> dict:
    """启动时恢复确实中断的最近年度批次；待人工核对的批次不自动反复重跑。"""
    run = (
        ArchiveRun.query.filter(
            ArchiveRun.status.in_((RUN_PENDING, RUN_RUNNING, RUN_FAILED))
        )
        .order_by(ArchiveRun.year.desc())
        .first()
    )
    if run is None:
        return {"ran": False, "year": None, "status": "off"}
    result = archive_year(run.year)
    return {"ran": True, "year": result.year, "status": result.status}


def verify_year(year: int) -> dict:
    """核对 manifest、检查哈希和数据库快照，并返回可读结果。"""
    run = ArchiveRun.query.filter_by(year=year).first()
    if run is None:
        raise ArchiveError(f"没有 {year} 年归档批次")
    root = validate_target(create=False)
    result = _verify_run(run, root)
    db.session.commit()
    return result


def _verify_run(run: ArchiveRun, root: Path) -> dict:
    paths = archive_paths(run.year, root)
    checked = failed = 0
    errors: list[str] = []
    if not paths.checksums.is_file():
        errors.append("缺少 checksums.sha256")
    else:
        checksum_lines = [
            line.strip() for line in paths.checksums.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        if not checksum_lines:
            errors.append("checksums.sha256 为空")
        for line in checksum_lines:
            parts = line.split(None, 1)
            if len(parts) != 2:
                failed += 1
                errors.append("checksums.sha256 格式错误")
                continue
            wanted, rel = parts[0].lower(), parts[1].strip()
            path = safe_archive_path(rel, root)
            checked += 1
            if path is None or not path.is_file():
                failed += 1
                errors.append(f"缺少文件：{rel}")
            elif _sha256(path) != wanted:
                failed += 1
                errors.append(f"哈希不一致：{rel}")
    if not paths.manifest.is_file():
        errors.append("缺少 manifest.jsonl")
    else:
        try:
            parsed = [
                json.loads(line)
                for line in paths.manifest.read_text(encoding="utf-8").splitlines()
                if line.strip()
            ]
            if not all(isinstance(row, dict) for row in parsed):
                errors.append("manifest.jsonl 含非对象行")
                rows = []
            else:
                rows = parsed
        except (OSError, UnicodeError, json.JSONDecodeError) as exc:
            rows = []
            errors.append(f"manifest.jsonl 无法读取：{exc}")
        if len(rows) != run.expected_records:
            errors.append(f"manifest 数量不一致：{len(rows)} / {run.expected_records}")
        archived_rows = sum(row.get("item_status") == ITEM_ARCHIVED for row in rows)
        missing_rows = sum(row.get("item_status") == ITEM_MISSING for row in rows)
        if archived_rows != run.archived_records or missing_rows != run.missing_records:
            errors.append(
                f"manifest 状态数量不一致：归档 {archived_rows}/{run.archived_records}，"
                f"缺失 {missing_rows}/{run.missing_records}"
            )
    if not paths.snapshot.is_file():
        errors.append("缺少年度数据库快照")
    else:
        tmp = paths.snapshot.with_name(f".verify.{uuid.uuid4().hex[:8]}.db")
        try:
            with gzip.open(paths.snapshot, "rb") as gz, tmp.open("wb") as out:
                shutil.copyfileobj(gz, out, length=1024 * 1024)
            conn = sqlite3.connect(tmp)
            try:
                result = conn.execute("PRAGMA integrity_check").fetchone()
                if not result or result[0] != "ok":
                    errors.append("年度数据库快照完整性校验失败")
            finally:
                conn.close()
        except (OSError, EOFError, sqlite3.Error) as exc:
            errors.append(f"年度数据库快照无法读取：{exc}")
        finally:
            tmp.unlink(missing_ok=True)
    run.status = RUN_REVIEW if errors or run.missing_records else RUN_VERIFIED
    run.error_message = "；".join(errors)[:2000] if errors else None
    return {
        "year": run.year,
        "checked": checked,
        "failed": failed,
        "errors": errors,
        "status": run.status,
    }


def due_year(now: datetime | None = None) -> int | None:
    now = now or business_now()
    if (now.month, now.day, now.hour, now.minute) < (
        Config.ARCHIVE_MONTH, Config.ARCHIVE_DAY, Config.ARCHIVE_HOUR, Config.ARCHIVE_MINUTE
    ):
        return None
    year = now.year - 1
    if year < 2000:
        return None
    return year


def run_due(now=None) -> dict:
    """调度器入口：只有到期且尚无已完成批次时才真正执行。"""
    resume = resume_incomplete()
    if resume["ran"]:
        return resume
    year = due_year(now)
    if year is None:
        return {"year": None, "ran": False, "status": "off"}
    run = ArchiveRun.query.filter_by(year=year).first()
    if run is not None and run.status == RUN_VERIFIED:
        return {"year": year, "ran": False, "status": run.status}
    if not Record.query.filter(
        Record.work_date >= date(year, 1, 1),
        Record.work_date <= date(year, 12, 31),
        Record.is_deleted.is_(False),
        Record.status == STATUS_SUCCESS,
    ).first():
        return {"year": year, "ran": False, "status": "no_data"}
    started = archive_year(year)
    return {"year": year, "ran": True, "status": started.status}


def due_summary(now=None) -> dict:
    """给无人值守场景补充当前到期/遗留批次的摘要。"""
    year = due_year(now)
    run = (
        ArchiveRun.query.filter(
            ArchiveRun.status.in_((RUN_PENDING, RUN_RUNNING, RUN_FAILED))
        )
        .order_by(ArchiveRun.year.desc())
        .first()
    )
    return {
        "due_year": year,
        "unfinished_year": run.year if run else None,
        "unfinished_status": run.status if run else None,
    }


def has_archive_work(now=None) -> bool:
    """到期但尚无可归档成功记录时不安排启动补跑。"""
    year = due_year(now)
    if year is None:
        return False
    run = ArchiveRun.query.filter_by(year=year).first()
    if run is not None and run.status == RUN_VERIFIED:
        return False
    return Record.query.filter(
        Record.work_date >= date(year, 1, 1),
        Record.work_date <= date(year, 12, 31),
        Record.is_deleted.is_(False),
        Record.status == STATUS_SUCCESS,
    ).first() is not None


def list_runs() -> list[ArchiveRun]:
    return ArchiveRun.query.order_by(ArchiveRun.year.desc()).all()


def find_archived_image(record_id: int, *, thumb: bool = False) -> Path | None:
    item = (
        ArchiveItem.query.filter_by(record_id=record_id, status=ITEM_ARCHIVED)
        .order_by(ArchiveItem.id.desc())
        .first()
    )
    if item is None:
        return None
    rel = item.archive_thumb_path if thumb and item.archive_thumb_path else item.archive_image_path
    path = safe_archive_path(rel or "")
    if path is None or not path.is_file():
        return None
    expected = item.thumb_sha256 if thumb and item.archive_thumb_path else item.sha256
    if not expected or _sha256(path) != expected:
        logger.warning("归档图片哈希不一致，拒绝作为历史成品返回: record=%s path=%s", record_id, path)
        return None
    return path


def missing_items(year: int) -> list[ArchiveItem]:
    run = ArchiveRun.query.filter_by(year=year).first()
    if run is None:
        return []
    return (
        ArchiveItem.query.filter_by(run_id=run.id, status=ITEM_MISSING)
        .order_by(ArchiveItem.work_date, ArchiveItem.record_id)
        .all()
    )
