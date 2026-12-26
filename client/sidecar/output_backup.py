"""本机成品备份。

备份只复制已经生成的主成品，不参与服务器上传和离线补传。目录固定按
年 / 月 / 日 / 合作代理 / 期刊整理，便于用户用资源管理器查找。
"""

from __future__ import annotations

import logging
import os
import re
import shutil
import tempfile
from itertools import count
from datetime import date, datetime
from pathlib import Path, PureWindowsPath

logger = logging.getLogger(__name__)
_ILLEGAL = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


def _segment(value: object, fallback: str) -> str:
    text = _ILLEGAL.sub("_", str(value or "").strip()).strip(". ")
    text = text[:100].rstrip(". ") or fallback
    return "_" + text if PureWindowsPath(text).is_reserved() else text


def _work_date(value: object) -> date:
    try:
        return date.fromisoformat(str(value)[:10])
    except (TypeError, ValueError):
        return datetime.now().date()


def _publish_copy(directory: Path, source: Path) -> Path:
    """每次使用独立临时文件，发布时若同名已被占用，继续尝试下一编号。"""
    with tempfile.NamedTemporaryFile(dir=directory, suffix=".tmp", delete=False) as handle:
        temporary = Path(handle.name)
    try:
        shutil.copy2(source, temporary)
        for i in count(1):
            target = directory / (source.name if i == 1 else f"{source.stem}({i}){source.suffix}")
            try:
                if os.name == "nt":
                    temporary.rename(target)  # Windows 的 rename 不覆盖已有文件
                else:
                    os.link(temporary, target)
                return target
            except FileExistsError:
                continue
    finally:
        temporary.unlink(missing_ok=True)


def copy_to_backup(
    source: Path,
    backup_dir: str,
    work_date: object,
    partner_name: object,
    template_name: object,
) -> tuple[Path | None, str | None]:
    """复制成品到归档目录，失败不会阻断出图或上报。"""
    raw_dir = str(backup_dir or "").strip()
    if not raw_dir:
        return None, "自动备份已开启，但未设置备份目录"
    try:
        if not source.is_file() or not source.stat().st_size:
            return None, f"自动备份失败：成品文件不存在或为空（{source}）"
        root = Path(raw_dir)
        if not root.is_absolute():
            return None, f"自动备份失败：备份目录不是完整路径（{raw_dir}）"
        if root.resolve() == source.parent.resolve():
            return None, "自动备份失败：备份目录不能与成品保存目录相同"

        day = _work_date(work_date)
        directory = root / f"{day:%Y}年" / f"{day:%m}月" / f"{day:%d}日"
        directory /= _segment(partner_name, "未填写合作代理")
        directory /= _segment(template_name, "未填写期刊")
        if not directory.resolve().is_relative_to(root.resolve()):
            return None, "自动备份失败：分类目录超出备份目录"
        directory.mkdir(parents=True, exist_ok=True)
        return _publish_copy(directory, source), None
    except (OSError, ValueError) as exc:
        logger.warning("自动备份成品失败（不影响上传）: %s", exc)
        return None, f"自动备份失败：{exc}"
