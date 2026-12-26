"""图片落盘与缩略图"""

from __future__ import annotations

import logging
import uuid
from datetime import date
from pathlib import Path

from .config import IMAGES_DIR

logger = logging.getLogger(__name__)

ALLOWED_EXT = {"jpg", "jpeg", "png", "tif", "tiff"}
THUMB_MAX_WIDTH = 480


class ImageValidationError(Exception):
    """上传内容不是有效图片（扩展名对但内容是别的）"""


def _ext_of(filename: str) -> str:
    suffix = Path(filename).suffix.lower().lstrip(".")
    if suffix not in ALLOWED_EXT:
        raise ImageValidationError("仅支持 JPG、PNG、TIFF 图片")
    return suffix


def _to_stored(path: Path) -> str:
    """落库时存相对 IMAGES_DIR 的路径。

    存绝对路径会把部署位置写死进数据库：库从 Windows 迁到 NAS（或反过来）之后，
    所有图片都会因为路径对不上而 404。
    """
    try:
        return path.relative_to(IMAGES_DIR).as_posix()
    except ValueError:
        return path.as_posix()


def resolve_image_path(stored: str | None, root: Path | None = None) -> Path | None:
    """把库里存的路径还原成当前机器上的实际路径。

    兼容三种历史写法：
      1. 相对路径（新数据）：`2026/10/21/xxx.jpg` → IMAGES_DIR 下
      2. 旧版绝对路径（同机）：`/app/data/images/...` 或 `E:\\...\\images\\...`
      3. 迁移过来的绝对路径（换机）：截取 `images` 之后的部分再拼当前 IMAGES_DIR

    注意不能用 Path.is_absolute() 判断：在 Windows 上 `/app/data/...` 不是绝对路径，
    但它是另一台 Linux 机器上的路径，必须按「含 images 段」来处理。

    root 只给测试与巡检脚本用（让它们能指向临时目录），生产调用一律走默认值，
    这样"应用看到的图片"和"巡检看到的图片"是同一套解析规则。

    纵深防御：解析结果必须落在 base（默认 IMAGES_DIR）之内——库里存的路径
    理论上可被篡改（改库/注入），否则 /image 接口会把任意本地文件当图片发出去，
    delete_image 也会照单删。越界返回 None，调用方按「文件不存在」处理。
    """
    if not stored:
        return None
    base = root or IMAGES_DIR
    # Windows 的反斜杠在 Linux 上不是分隔符，统一成正斜杠再处理
    s = stored.replace("\\", "/").strip()

    if "images/" in s:
        tail = s.split("images/", 1)[1]
        candidate = base.joinpath(*[p for p in tail.split("/") if p])
    else:
        is_rooted = s.startswith("/") or (len(s) > 1 and s[1] == ":")
        candidate = Path(s) if is_rooted else base / s

    # resolve 后校验仍在 base 内：挡住 `images/../..` 穿越与指向
    # C:\Windows\win.ini 这类库内绝对路径。返回未 resolve 的原路径，
    # 保证既有合法路径的解析结果与改动前逐字节一致。
    try:
        candidate.resolve().relative_to(base.resolve())
    except (OSError, ValueError):
        logger.warning("图片路径越界，拒绝解析: stored=%s", stored)
        return None
    return candidate


def save_image(file_storage, work_date: date) -> tuple[str, str, str]:
    """
    保存上传的成品图，返回 (原图路径, 缩略图路径或空串, 原始文件名)。

    目录按 年/月/日 分层：单目录堆几万张图时，资源管理器打开都会卡。
    返回的两个路径都是相对 IMAGES_DIR 的，换机器迁移不会失效。

    内容校验：扩展名只是个说法，谁都能把 exe 改名成 .jpg。落盘后用 Pillow
    真的解一次，解不开就删文件并抛 ImageValidationError —— 否则 images/
    目录会慢慢混进一堆打不开的"图片"，后台点开全是裂图，而备份还在忠实地
    把这些垃圾每天镜像一遍。
    """
    original_name = Path((file_storage.filename or "image.jpg").strip()).name[:255] or "image.jpg"
    ext = _ext_of(original_name)
    day_dir = IMAGES_DIR / f"{work_date:%Y}" / f"{work_date:%m}" / f"{work_date:%d}"
    day_dir.mkdir(parents=True, exist_ok=True)

    stem = uuid.uuid4().hex
    image_path = day_dir / f"{stem}.{ext}"
    try:
        file_storage.save(image_path)
    except Exception:
        image_path.unlink(missing_ok=True)
        raise

    try:
        from PIL import Image

        with Image.open(image_path) as probe:
            # verify() 不一定触发像素解码；load() 才能识别被截断的 JPEG/PNG。
            probe.load()
            if probe.width < 1 or probe.height < 1:
                raise ValueError("图片尺寸无效")
            actual = (probe.format or "").upper()
            allowed_formats = {
                "jpg": {"JPEG"}, "jpeg": {"JPEG"},
                "png": {"PNG"}, "tif": {"TIFF"}, "tiff": {"TIFF"},
            }
            if actual not in allowed_formats.get(ext, set()):
                raise ValueError("图片内容与扩展名不一致")
    except ImportError:
        # 生产依赖包含 Pillow。缺组件时不能把任意字节存入交付目录——那会让
        # “上传成功”与图片实际不可读同时成立，且之后的备份会永久复制它。
        try:
            image_path.unlink(missing_ok=True)
        except OSError:
            logger.warning("清理无效上传失败 %s", image_path)
        raise ImageValidationError("服务器缺少图片校验组件，不能接收图片，请联系管理员") from None
    except Exception as e:  # noqa: BLE001 - 任何解码失败都算无效图片
        try:
            image_path.unlink(missing_ok=True)
        except OSError:
            logger.warning("清理无效上传失败 %s", image_path)
        raise ImageValidationError("上传的文件不是有效图片") from e

    thumb_path = ""
    if ext in ("jpg", "jpeg", "png", "tif", "tiff"):
        try:
            from PIL import Image

            with Image.open(image_path) as img:
                img = img.convert("RGB")
                if img.width > THUMB_MAX_WIDTH:
                    ratio = THUMB_MAX_WIDTH / img.width
                    img = img.resize((THUMB_MAX_WIDTH, int(img.height * ratio)))
                thumb_file = day_dir / f"{stem}_thumb.jpg"
                img.save(thumb_file, "JPEG", quality=82, optimize=True)
                thumb_path = _to_stored(thumb_file)
        except Exception as e:  # noqa: BLE001 - 缩略图失败不影响主流程
            try:
                (day_dir / f"{stem}_thumb.jpg").unlink(missing_ok=True)
            except OSError:
                pass
            logger.warning("生成缩略图失败（回退用原图）: %s", e)

    return _to_stored(image_path), thumb_path, original_name


def is_browser_native_image(path: Path) -> bool:
    """JPEG/PNG 浏览器可直接显示；TIFF 等格式需要先转码。"""
    return path.suffix.lower().lstrip(".") in {"jpg", "jpeg", "png"}


def image_preview_bytes(path: Path) -> bytes:
    """返回浏览器可显示的原图预览。

    JPEG/PNG 保持原字节，避免二次压缩与额外 CPU；TIFF 转成 RGB JPEG。
    转换失败时抛出让路由返回 404/422，而不是把无法解码的原图当预览发出去。
    """
    if is_browser_native_image(path):
        return path.read_bytes()

    from io import BytesIO

    from PIL import Image, ImageOps

    with Image.open(path) as img:
        # 尊重 EXIF 方向，否则手机/扫描件预览可能横着
        img = ImageOps.exif_transpose(img)
        if img.mode in ("RGBA", "LA") or (img.mode == "P" and "transparency" in img.info):
            rgba = img.convert("RGBA")
            background = Image.new("RGB", rgba.size, (255, 255, 255))
            background.paste(rgba, mask=rgba.getchannel("A"))
            img = background
        else:
            img = img.convert("RGB")
        out = BytesIO()
        img.save(out, "JPEG", quality=92, optimize=True)
        return out.getvalue()


def delete_image(image_path: str | None, thumb_path: str | None) -> int:
    """删除原图与缩略图，返回本次实际删掉的文件数。

    路径越界/文件本就不在/被占用删不掉都不计数：调用方（回收站清理）
    拿它统计“清理了多少图片”，不能把尝试次数当成功次数。
    """
    removed = 0
    for stored in (image_path, thumb_path):
        path = resolve_image_path(stored)
        if path is None:
            continue
        try:
            existed = path.exists()
            path.unlink(missing_ok=True)
            removed += int(existed)
        except OSError as e:
            logger.warning("删除图片失败 %s: %s", path, e)
    return removed
