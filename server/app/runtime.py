"""当前服务进程的运行身份与源码变更检测。

这里的身份在进程导入时固定下来，不能在每次请求时重新计算：已有进程不会
因为磁盘源码发生变化而自动加载新代码。页面、健康接口和启动器共享这一份
身份，用来明确回答“现在访问的是哪个版本”。
"""

from __future__ import annotations

import hashlib
import logging
import os
import subprocess
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SOURCE_ROOTS = ("server", "bot", "core")


def _source_files(roots: tuple[str, ...] = SOURCE_ROOTS) -> list[Path]:
    files: list[Path] = []
    for name in roots:
        directory = ROOT / name
        if directory.exists():
            files.extend(p for p in directory.rglob("*") if p.is_file() and p.suffix in {".py", ".html", ".css", ".js", ".svg"})
    return sorted(files, key=lambda path: str(path.relative_to(ROOT)).casefold())


def source_fingerprint(roots: tuple[str, ...] = SOURCE_ROOTS) -> str:
    """整个后台源码树的内容指纹，不受文件时间戳精度影响。"""
    digest = hashlib.sha256()
    for path in _source_files(roots):
        digest.update(str(path.relative_to(ROOT)).replace("\\", "/").encode("utf-8"))
        digest.update(b"\0")
        try:
            digest.update(path.read_bytes())
        except OSError:
            digest.update(b"<unreadable>")
        digest.update(b"\0")
    return digest.hexdigest()


def _git_snapshot() -> str:
    try:
        return subprocess.check_output(
            ["git", "rev-parse", "--short=12", "HEAD"],
            cwd=ROOT, text=True, stderr=subprocess.DEVNULL, timeout=2,
        ).strip()
    except (OSError, subprocess.SubprocessError):
        return "未知"


@dataclass(frozen=True)
class Runtime:
    fingerprint: str
    git: str
    started_at: datetime
    mode: str
    pid: int

    @property
    def short(self) -> str:
        return self.fingerprint[:12]

    def as_dict(self) -> dict:
        started = self.started_at.astimezone().isoformat(timespec="seconds")
        return {
            "fingerprint": self.fingerprint,
            "short": self.short,
            "git": self.git,
            "started_at": started,
            "mode": self.mode,
            "pid": self.pid,
        }


def current() -> Runtime:
    """返回本进程启动时的身份；模块导入后保持稳定。"""
    global _RUNTIME
    if _RUNTIME is None:
        started = os.getenv("PSLUYONG_STARTED_AT", "").strip()
        try:
            started_at = datetime.fromisoformat(started) if started else datetime.now(timezone.utc)
        except ValueError:
            started_at = datetime.now(timezone.utc)
        _RUNTIME = Runtime(
            fingerprint=os.getenv("PSLUYONG_SOURCE_FINGERPRINT", "").strip() or source_fingerprint(),
            git=os.getenv("PSLUYONG_GIT_SHA", "").strip() or _git_snapshot(),
            started_at=started_at,
            mode=os.getenv("PSLUYONG_RUN_MODE", "development").strip() or "development",
            pid=os.getpid(),
        )
    return _RUNTIME


_SOURCE_CACHE: dict[str, object] = {"at": 0.0, "folder": "", "value": ""}


def _watched_fingerprint() -> str:
    """健康探针每 30 秒才跑一次，给目录扫描加一个很短的缓存。"""
    now = time.monotonic()
    now_folder = str(ROOT)
    if _SOURCE_CACHE["folder"] == now_folder and now - float(_SOURCE_CACHE["at"]) < 2:
        return str(_SOURCE_CACHE["value"])
    value = source_fingerprint(SOURCE_ROOTS)
    _SOURCE_CACHE.update(at=now, folder=now_folder, value=value)
    return value


def current_source_matches() -> bool:
    """开发模式磁盘源码是否已偏离当前进程加载时的版本。"""
    runtime = current()
    if runtime.mode != "development":
        return True
    # 只盯后台源码目录：页面与 API 实际加载这些文件；应用启动后每个请求
    # 都遍历整个仓库既慢也容易把无关的验证文档误判成代码变更。
    return _watched_fingerprint() == runtime.fingerprint


def runtime_info(*, check_source: bool = True) -> dict:
    """供健康接口和页面使用的公开运行信息，不泄露服务器路径。"""
    data = current().as_dict()
    if check_source:
        data["source_changed"] = not current_source_matches()
    return data


def log_startup(logger: logging.Logger | None = None) -> Runtime:
    runtime = current()
    (logger or logging.getLogger(__name__)).info(
        "runtime source=%s git=%s started=%s mode=%s pid=%s",
        runtime.short,
        runtime.git,
        runtime.started_at.astimezone().isoformat(timespec="seconds"),
        runtime.mode,
        runtime.pid,
    )
    return runtime


_RUNTIME: Runtime | None = None
