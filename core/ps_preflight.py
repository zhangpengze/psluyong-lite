"""导出前体检：读文档尺寸/色彩模式/位深，只提示、不改文档

从 ps_service 拆出来的原因：这几步只跟 COM 文档对象的属性打交道，和
"连接/打开/替换/导出"的生命周期无关，单独放一处才好读。PSService 保留同名
方法做转发，调用方（runner）不需要知道实现搬过家。

为什么必须先体检：
  - 尺寸是成品校验的基准（拿不到就没法判断"图是不是被裁了"）
  - CMYK / 16bit 模板的成品由 Save for Web 按显示效果渲染（8bit RGB），
    模板文档保持原样；体检只把这一点说给员工听
"""

from __future__ import annotations

import logging
import struct
from pathlib import Path
from typing import Any, Dict, List, Tuple

logger = logging.getLogger(__name__)

# Photoshop COM 对象库中 PsDocumentMode.psRGB 为 2。
# PSD 文件头的 RGB 编号 3 在 COM 中代表 CMYK。
PS_MODE_RGB = 2


def psd_pixel_size(path: Path) -> tuple[int, int] | None:
    """PSD 文件头以像素记录高、宽。COM 的 Width 和 Height 会随用户标尺单位变化。"""
    try:
        with path.open("rb") as stream:
            header = stream.read(26)
    except OSError:
        return None
    if len(header) != 26 or header[:6] != b"8BPS\x00\x01":
        return None
    height, width = struct.unpack_from(">II", header, 14)
    if 1 <= width <= 30000 and 1 <= height <= 30000:
        return width, height
    return None


def _as_number(value: Any) -> int | None:
    """把 COM 读回来的属性值归一成整数，读不成返回 None（绝不抛）。

    Width/Height 在真实 Photoshop COM 上并不总是纯 float：部分版本返回
    UnitValue（带单位、可取 .value），pywin32 也可能包成别的对象。旧实现
    只认 int/float，遇到 UnitValue 直接丢弃 → 尺寸基准变成 None → "尺寸不符"
    这类假成功被静默放过。这里把能拿到的数值尽量取出来。
    """
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return int(value)
    # UnitValue：优先取 .value / .Value（显式 None 判断，避免 0 被当假值跳过）
    for attr in ("value", "Value"):
        inner = getattr(value, attr, None)
        if isinstance(inner, (int, float)):
            return int(inner)
    # 退路：字符串形式的数字（"800 px" 之类，取前导数字）
    try:
        return int(float(str(value).strip().split()[0]))
    except (TypeError, ValueError, IndexError):
        return None


def document_info(doc: Any) -> Dict[str, int]:
    """当前文档的尺寸 / 色彩模式 / 位深。

    COM 属性读不到就留空，绝不抛——体检是"多一道保险"，不能变成新的失败源。
    """
    if doc is None:
        return {}
    info: Dict[str, int] = {}
    for key, attr in (
        ("width", "Width"),
        ("height", "Height"),
        ("mode", "Mode"),
        ("bits", "BitsPerChannel"),
    ):
        try:
            value = getattr(doc, attr, None)
        except Exception:  # noqa: BLE001 - 某个属性读不到不该影响别的
            value = None
        num = _as_number(value)
        if num is not None:
            info[key] = num
    return info


def prepare_for_export(doc: Any) -> Tuple[bool, List[str]]:
    """只体检、不改文档，返回 (是否可继续, 告警)。

    以前这里会把 CMYK 转 RGB、16bit 降 8bit——这属于"动模板"：转换会改
    图层混合/文本渲染，员工看到打开的 PSD 排版布局变了。现在导出走
    Save for Web（JSX），PS 内部按显示效果渲染成 8bit RGB 成品，文档
    本身保持原样；非 RGB/非 8bit 只提示一句，不再转换。
    """
    if doc is None:
        return False, []
    info = document_info(doc)
    warnings: List[str] = []

    mode = info.get("mode")
    if mode is not None and mode != PS_MODE_RGB:
        warnings.append(f"模板色彩模式不是 RGB（{mode}），成品按显示效果渲染导出，颜色可能与专业转换略有差异")

    bits = info.get("bits")
    if bits is not None and bits != 8:
        warnings.append(f"模板是 {bits} bit/通道，成品已按 8 bit 渲染导出")

    return True, warnings
