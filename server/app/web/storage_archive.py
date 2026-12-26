"""存储与年度归档后台页（服务端渲染）。"""

from __future__ import annotations

import shutil
from datetime import datetime
from pathlib import Path

from flask import Response, flash, redirect, render_template, request, send_file, url_for

from ..audit import log_action
from ..config import ARCHIVE_DIR, BACKUP_DIR, IMAGES_DIR, Config
from ..db import db
from ..dir_usage import dir_usage
from ..models import ArchiveItem, ArchiveRun, Record, STATUS_SUCCESS
from ..services import archive_service
from ..timeutil import business_today


def _bytes_text(value: int | None) -> str:
    if value is None:
        return "-"
    size = float(value)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if size < 1024 or unit == "TB":
            return f"{size:.0f} {unit}" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024
    return "-"


def _database_path() -> Path | None:
    prefix = "sqlite:///"
    uri = Config.SQLALCHEMY_DATABASE_URI
    return Path(uri[len(prefix):]) if uri.startswith(prefix) else None


def _storage_context() -> dict:
    image_count, image_size = dir_usage(IMAGES_DIR)
    archive_count, archive_size = dir_usage(ARCHIVE_DIR)
    db_path = _database_path()
    try:
        disk = shutil.disk_usage(ARCHIVE_DIR)
        free_bytes, total_bytes = disk.free, disk.total
    except OSError:
        free_bytes = total_bytes = 0
    backups = (
        sorted(
            BACKUP_DIR.glob("*.db.gz"),
            key=lambda path: path.stat().st_mtime_ns,
            reverse=True,
        )
        if BACKUP_DIR.exists()
        else []
    )
    last_backup_at = (
        datetime.fromtimestamp(backups[0].stat().st_mtime)
        if backups
        else None
    )
    return {
        "image_count": image_count,
        "image_size": _bytes_text(image_size),
        "archive_count": archive_count,
        "archive_size": _bytes_text(archive_size),
        "database_size": _bytes_text(db_path.stat().st_size) if db_path and db_path.exists() else "-",
        "free_space": _bytes_text(free_bytes),
        "total_space": _bytes_text(total_bytes),
        "last_backup_at": last_backup_at,
        "backup_count": len(backups),
        "mirror_configured": bool(Config.IMAGES_MIRROR_DIR),
        "archive_dir": str(ARCHIVE_DIR),
        "image_dir": str(IMAGES_DIR),
        "backup_dir": str(BACKUP_DIR),
    }


def _available_years() -> list[int]:
    years = {
        row[0].year
        for row in (
            db.session.query(Record.work_date)
            .filter(Record.is_deleted.is_(False), Record.status == STATUS_SUCCESS)
            .distinct()
            .all()
        )
        if row[0] is not None and row[0].year < business_today().year
    }
    years.update(run.year for run in ArchiveRun.query.all())
    return sorted(years, reverse=True)


def page():
    from ..services.ops_state import get as get_ops_state

    runs = archive_service.list_runs()
    missing = {
        run.year: archive_service.missing_items(run.year)
        for run in runs
        if run.missing_records
    }
    recent_items = (
        ArchiveItem.query.filter_by(status=archive_service.ITEM_ARCHIVED)
        .order_by(ArchiveItem.id.desc())
        .limit(20)
        .all()
    )
    archive_files = [
        {"year": run.year, "kind": kind, "label": label}
        for run in runs
        for kind, label in (
            ("manifest", "manifest.jsonl"),
            ("snapshot", "数据库快照"),
            ("csv", "成果清单 CSV"),
            ("checksums", "SHA-256 校验值"),
        )
    ]
    return render_template(
        "storage_archive.html",
        runs=runs,
        years=_available_years(),
        storage=_storage_context(),
        archive_status={run.year: run.status for run in runs},
        missing=missing,
        recent_items=recent_items,
        archive_files=archive_files,
        archive_task_state=get_ops_state("archive"),
    )


def _year() -> int | None:
    try:
        return int(request_form_year())
    except (TypeError, ValueError):
        return None


def request_form_year():
    return request.form.get("year")


def run():
    year = _year()
    if year is None:
        flash("请选择有效的归档年份", "error")
        return redirect(url_for("web.storage_archive"))
    try:
        result = archive_service.archive_year(year)
    except archive_service.ArchiveError as exc:
        flash(str(exc), "error")
    except Exception as exc:  # noqa: BLE001 - 后台操作转成可读结果
        flash(f"年度归档失败：{type(exc).__name__}: {exc}", "error")
    else:
        label = "已完成" if result.status == archive_service.RUN_VERIFIED else "需要核对"
        flash(f"{year} 年归档{label}，缺失图片 {result.missing_records} 条", "success")
        log_action(
            "archive_year",
            target=str(year),
            detail=f"{result.status} · 归档 {result.archived_records}/{result.expected_records}",
        )
    return redirect(url_for("web.storage_archive"))


def verify():
    year = _year()
    if year is None:
        flash("请选择有效的归档年份", "error")
        return redirect(url_for("web.storage_archive"))
    try:
        result = archive_service.verify_year(year)
    except archive_service.ArchiveError as exc:
        flash(str(exc), "error")
    else:
        if result["errors"]:
            flash(f"{year} 年归档校验发现 {len(result['errors'])} 项问题", "error")
        elif result["status"] == archive_service.RUN_REVIEW:
            flash(f"{year} 年归档待核对：仍有缺失图片", "error")
        else:
            flash(f"{year} 年归档校验通过（{result['checked']} 个文件）", "success")
        log_action(
            "verify_archive",
            target=str(year),
            detail=f"{result['status']} · 检查 {result['checked']} · 失败 {result['failed']}",
        )
    return redirect(url_for("web.storage_archive"))


def _run_file(year: int, attr: str) -> tuple[ArchiveRun, Path] | None:
    run = ArchiveRun.query.filter_by(year=year).first()
    if run is None:
        return None
    rel = getattr(run, attr, None)
    path = archive_service.safe_archive_path(rel or "")
    if path is None or not path.is_file():
        return None
    return run, path


def manifest(year: int):
    found = _run_file(year, "manifest_path")
    if found is None:
        return Response("manifest 不存在", status=404)
    _run, path = found
    return send_file(path, as_attachment=True, download_name=f"archive-{year}-manifest.jsonl")


def snapshot(year: int):
    found = _run_file(year, "db_snapshot_path")
    if found is None:
        return Response("数据库快照不存在", status=404)
    _run, path = found
    return send_file(path, as_attachment=True, download_name=path.name)


def archive_file(year: int, kind: str):
    mapping = {
        "manifest": "manifest.jsonl",
        "snapshot": f"database-{year}.db.gz",
        "csv": "submissions.csv",
        "checksums": "checksums.sha256",
    }
    if kind not in mapping:
        return Response("归档文件类型无效", status=404)
    root = archive_service.validate_target(create=False)
    path = archive_service.archive_paths(year, root).root / mapping[kind]
    if not path.is_file():
        return Response("归档文件不存在", status=404)
    return send_file(path, as_attachment=True, download_name=mapping[kind])


def archived_item(item_id: int):
    item = db.session.get(ArchiveItem, item_id)
    if item is None or item.status != archive_service.ITEM_ARCHIVED:
        return Response("归档图片不存在", status=404)
    want_thumb = request.args.get("thumb") == "1"
    rel = item.archive_thumb_path if want_thumb and item.archive_thumb_path else item.archive_image_path
    path = archive_service.safe_archive_path(rel or "")
    if path is None or not path.is_file():
        return Response("归档图片文件缺失", status=404)
    expected = item.thumb_sha256 if want_thumb and item.archive_thumb_path else item.sha256
    if not expected or archive_service._sha256(path) != expected:
        return Response("归档图片校验失败，文件可能已损坏", status=409)
    return send_file(path)
