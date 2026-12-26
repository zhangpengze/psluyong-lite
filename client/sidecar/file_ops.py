"""本机文件操作（拆自 server.py）：模板名清洗/列表/定位、输出目录预检。

模板归员工本机管（不再从服务器下载），所以"哪些文件算模板、同名怎么处理、
路径能不能用"这些判断都收口在这里，路由层只做编排。
"""

from __future__ import annotations

import ctypes
import logging
import os
import re
import shutil
import struct
import threading
import uuid
from pathlib import Path
from typing import BinaryIO

from .api_client import ServerError
from .config import ClientConfig, template_dir_of

logger = logging.getLogger(__name__)

TEMPLATE_SUFFIX = ".psd"
# PSD 文件头魔数，用来挡掉改了扩展名的假文件（PS 打不开会在 COM 里报一堆错）
PSD_MAGIC = b"8BPS"
MAX_TEMPLATE_BYTES = 200 * 1024 * 1024
_ILLEGAL_NAME_CHARS = re.compile(r'[\\/:*?"<>|\r\n\t]+')


def validate_psd(stream: BinaryIO) -> None:
    """只读文件头和各段长度，不解码大图；文字图层仍由 Photoshop 检查。"""
    size = stream.seek(0, 2)
    stream.seek(0)
    header = stream.read(26)
    if header[:4] != PSD_MAGIC:
        raise ServerError("文件内容不是 PSD（可能只是改了扩展名）")
    if len(header) < 26:
        raise ServerError("PSD 文件头不完整，请重新复制模板")
    version, channels, height, width, depth = struct.unpack_from(">H6xHIIH", header, 4)
    if version != 1:
        raise ServerError("请在 Photoshop 中另存为标准 PSD 文件")
    if not (1 <= channels <= 56 and 1 <= height <= 30000 and 1 <= width <= 30000 and depth in (1, 8, 16, 32)):
        raise ServerError("PSD 图像参数异常，请检查模板")
    for _ in range(3):  # 色彩模式、图像资源、图层与蒙版
        length = stream.read(4)
        if len(length) != 4 or stream.tell() + int.from_bytes(length, "big") + 2 > size:
            raise ServerError("PSD 数据不完整，请重新复制模板")
        stream.seek(int.from_bytes(length, "big"), 1)
    stream.seek(0)


def sanitize_psd_name(raw: str) -> str:
    """保留中文的 PSD 文件名清洗。

    不能用 secure_filename：「中国收藏.psd」会被清成「psd」，
    模板名直接变成下拉框里的标签，必须保住中文。
    """
    stem = Path(raw or "").stem
    stem = _ILLEGAL_NAME_CHARS.sub("_", stem).strip().strip(". ")
    return f"{stem or '模板'}{TEMPLATE_SUFFIX}"


def _unique_target(base: Path, filename: str) -> Path:
    """同名模板不覆盖，自动加序号——员工重复上传不会悄悄顶掉旧模板"""
    target = base / filename
    if not target.exists():
        return target
    stem = Path(filename).stem
    for i in range(2, 1000):
        candidate = base / f"{stem}({i}){TEMPLATE_SUFFIX}"
        if not candidate.exists():
            return candidate
    raise OSError("同名模板太多，请先整理模板目录")


def list_local_templates(cfg: ClientConfig) -> list[dict]:
    """扫本机模板目录，列出可用 PSD。

    id 直接用文件名：同一目录内唯一，且能唯一定位到磁盘上的文件，
    不需要再下载或维护额外的 id 映射。
    """
    base = template_dir_of(cfg)
    if not base.is_dir():
        return []

    items: list[dict] = []
    catalog = cfg.template_catalog
    for path in sorted(base.glob(f"*{TEMPLATE_SUFFIX}"), key=lambda p: p.name.lower()):
        try:
            if not path.is_file():
                continue
            size = path.stat().st_size
        except OSError as e:  # 权限不足/文件被占用，跳过而不是整个列表报错
            logger.warning("模板文件读取失败 %s: %s", path.name, e)
            continue
        saved = catalog.get(path.name)
        # 升级前已有的 PSD 保持原行为；新上传的 PSD 由上传接口登记为待归属。
        journal = str(saved.get("journal") or "") if saved is not None else path.stem
        show = bool(saved.get("show", False)) if saved is not None else True
        items.append({
            "id": path.name,
            "name": path.stem,
            "filename": path.name,
            "size": size,
            "journal": journal,
            "show": show,
        })
    return items


def _ensure_template(cfg: ClientConfig, template_id: str) -> tuple[Path, dict]:
    """把模板 id（文件名）解析成本机可用的 PSD 路径"""
    template = next((t for t in list_local_templates(cfg) if t["id"] == template_id), None)
    if template is None:
        raise ServerError("模板文件找不到了，请到设置里检查模板目录")
    path = template_dir_of(cfg) / template["filename"]
    try:
        with path.open("rb") as stream:
            validate_psd(stream)
    except OSError as e:
        raise ServerError(f"无法读取模板「{path.name}」：{e}") from None
    return path, template


def _ensure_output_dir(cfg: ClientConfig) -> Path:
    """生成前预检输出目录：相对路径/不可写在这里就拦下来。

    不预检的代价：PS 白跑一轮 COM，最后报一句「文件不存在」，
    员工根本想不到是设置里的输出目录填错了（真实踩坑：填了「姓名」）。
    """
    raw = (cfg.output_dir or "").strip()
    if not raw:
        raise ServerError("成品保存目录未设置，请到设置里填写")
    target = Path(raw)
    if not target.is_absolute():
        raise ServerError(
            f"成品保存目录「{raw}」不是完整路径（应以盘符如 D:\\ 开头），请在设置里修正"
        )
    check_writable_dir(target, "成品保存目录")
    return target


# 目录写探针的时间预算：安全软件的文件过滤驱动可能让单次 CreateFile
# 在内核里挂住（真实踩坑：tempfile.TemporaryFile 卡死请求线程，连
# Python 异常都抛不出来）。探针放进可丢弃的线程里跑，超时就明确报错，
# 绝不把 /export、/config 这些请求线程无限期押给一个文件系统调用。
WRITE_PROBE_TIMEOUT_S = 8.0


def _probe_create_delete(path: Path, result: dict) -> None:
    """在目标目录创建并删除一个探针文件。只经手这一个自建路径。"""
    handle = None
    try:
        if os.name == "nt":
            # FILE_FLAG_DELETE_ON_CLOSE：句柄一关文件即删，
            # 与 tempfile.TemporaryFile 同语义，但整个过程可被预算约束。
            # use_last_error=True：错误码在调用返回时就被捕获，
            # windll + GetLastError() 可能读到中间其他调用留下的残值。
            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            kernel32.CreateFileW.restype = ctypes.c_void_p
            kernel32.CreateFileW.argtypes = [
                ctypes.c_wchar_p, ctypes.c_uint32, ctypes.c_uint32,
                ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p,
            ]
            handle = kernel32.CreateFileW(
                str(path), 0x40000000, 0, None, 1, 0x04000000 | 0x80, None
            )
            if handle == ctypes.c_void_p(-1).value:
                result["error"] = ctypes.get_last_error()
                return
        else:
            fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_EXCL, 0o600)
            os.write(fd, b"ok")
            os.close(fd)
            handle = None
            path.unlink(missing_ok=True)
    except OSError as e:
        result["error"] = e.errno or -1
    finally:
        if os.name == "nt" and handle not in (None, ctypes.c_void_p(-1).value):
            kernel32.CloseHandle(ctypes.c_void_p(handle))
    result["done"] = True


def check_writable_dir(target: Path, label: str, *, timeout_s: float = WRITE_PROBE_TIMEOUT_S) -> None:
    try:
        target.mkdir(parents=True, exist_ok=True)
        if shutil.disk_usage(target).free < 10 * 1024 * 1024:
            raise ServerError(f"{label}所在盘可用空间不足 10 MB，请清理空间后再生成")
    except OSError as e:
        raise ServerError(f"{label}「{target}」不可用：{e}，请检查空间和写入权限") from None

    probe_path = target / f".psluyong-write-probe-{uuid.uuid4().hex[:12]}.tmp"
    result: dict = {}
    worker = threading.Thread(
        target=_probe_create_delete, args=(probe_path, result),
        name="write-probe", daemon=True,
    )
    worker.start()
    worker.join(timeout_s)
    if worker.is_alive():
        # 线程还卡在内核调用里：daemon 线程随进程退出，不会拖住关闭。
        raise ServerError(
            f"{label}「{target}」写入检测超过 {int(timeout_s)} 秒没有响应，"
            "多半被安全软件拦截。请把客户端与 Python 加入安全软件信任区后重试"
        )
    if not result.get("done"):
        code = result.get("error")
        raise ServerError(
            f"{label}「{target}」不可用（错误码 {code}），请检查空间和写入权限；"
            "若确认目录正常，请检查安全软件是否拦截了客户端写入"
        )
