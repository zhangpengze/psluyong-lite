"""文本匹配 / 替换 / 替换后检查的纯逻辑（ps_service 与 ps_connector 共用）

从两个模块拆出：匹配与替换算法完全一致（换行归一、字面量反向引用），
复制两份迟早漂移——收拢到一处。无 PS 状态、无 I/O。
"""

from __future__ import annotations

import logging
import re
from typing import Any, List

logger = logging.getLogger(__name__)


def _normalize_newlines(text: str) -> str:
    return text.replace("\r\n", "\n").replace("\r", "\n")


def restore_newlines(source: str, replaced: str) -> str:
    """把替换结果里的 \\n 按原文顺序还原成原有的换行符。

    PS 文本图层里的手动换行是 \\r（回车），不是 \\n。旧实现把整段 \\r 归一成
    \\n 后整段写回 Contents，PS 会把每个 \\n 当成新的段落回车重排文本——
    员工只换了两处占位文字，整篇的分行/段落却全变了。这里按原文里换行符
    出现的顺序逐个还原（\\r 还原成 \\r，\\r\\n 还原成 \\r\\n），替换文本
    新引入、原文没有对应位的换行保持 \\n 不动。
    """
    original_breaks = re.findall(r"\r\n|\r|\n", source)
    if not original_breaks:
        return replaced
    parts = replaced.split("\n")
    if len(parts) == 1:
        return replaced
    pieces = [parts[0]]
    for index, part in enumerate(parts[1:]):
        pieces.append(original_breaks[index] if index < len(original_breaks) else "\n")
        pieces.append(part)
    return "".join(pieces)


def match_text(source: str, pattern: str, regex: bool, match_mode: str) -> bool:
    """判断文本是否命中规则。PS 的换行常是 \\r，统一成 \\n 再比对，
    否则「精确」永远匹配不上。"""
    source_norm = _normalize_newlines(source)
    pattern_norm = _normalize_newlines(pattern)
    if regex:
        return re.search(pattern_norm, source_norm) is not None
    if match_mode == "精确":
        return source_norm == pattern_norm
    return pattern_norm in source_norm


def replace_text(
    source: str, pattern: str, replacement: str, regex: bool, match_mode: str
) -> str:
    """按规则替换文本；匹配用归一化结果，写回时还原原有换行符（见 restore_newlines），
    保证只改占位文字、不动整段的分行排版。"""
    source_norm = _normalize_newlines(source)
    pattern_norm = _normalize_newlines(pattern)
    if regex:
        # 用 lambda 返回字面量：用户输入里的 \1、\g<name> 不会被 re.sub 当成反向引用
        replaced = re.sub(pattern_norm, lambda m: replacement, source_norm)
    elif match_mode == "精确":
        replaced = replacement
    else:
        replaced = source_norm.replace(pattern_norm, replacement)
    return restore_newlines(source, replaced)


def safe_layer_name(layer: Any) -> str:
    """取图层名做告警文案；属性读不出时兜底「未知图层」，不让告警自身炸掉"""
    try:
        return str(getattr(layer, "Name", "未知图层"))
    except Exception:  # noqa: BLE001
        return "未知图层"


def check_text_overflow(
    document: Any,
    layer: Any,
    text_item: Any,
    available_fonts: "set[str] | None",
    warnings: List[str],
) -> None:
    """仅提示已检测到的缺失字体和画布越界。画布边界无法判断段落框内部溢出。"""
    layer_name = safe_layer_name(layer)
    try:
        if available_fonts is not None and str(text_item.Font) not in available_fonts:
            warnings.append(f"图层「{layer_name}」字体不可用，请检查替代字体")
    except Exception:  # noqa: BLE001
        logger.debug("无法读取文本图层字体", exc_info=True)

    try:
        bounds = [float(v) for v in layer.Bounds]
        width = float(document.Width)
        height = float(document.Height)
        if bounds[0] < 0 or bounds[1] < 0 or bounds[2] > width or bounds[3] > height:
            warnings.append(f"图层「{layer_name}」文本超出画布")
    except Exception:  # noqa: BLE001
        logger.debug("无法读取文本图层或画布边界", exc_info=True)
