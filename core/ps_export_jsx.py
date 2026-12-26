"""JSX 导出通道：不依赖辅助 COM 类、不改动文档的成品导出

为什么需要这条通道（真机 Photoshop 2024 + 安全软件环境实测）：
  - Dispatch("Photoshop.JPEGSaveOptions") 等辅助类要经 LocalServer32 再次
    拉起 Photoshop.exe /Automation，安全软件/精简安装环境下会 0x80080005
    服务器运行失败；而 DoJavaScript 走的是已连接的 Application 对象，稳定可用。
  - SaveAs 不带 options 时 PS 会忽略扩展名、按原生 PSD 存盘（假 JPG）。
  - Document.Export 的枚举只有 psIllustratorPaths/psSaveForWeb（EPS/GIF），
    拿它导 .jpg 会得到改了名的 GIF。

JSX 里只做 exportDocument（Save for Web）：不改色彩模式、不降位深、不拼合
图层、不动文本——成品由 PS 内部按显示效果渲染，模板本身零改动。
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any, List, Tuple

logger = logging.getLogger(__name__)

# Save for Web 支持的格式 → JSX 的 SaveDocumentType 枚举名
JSX_FORMATS = {
    "JPG": "JPEG",
    "JPEG": "JPEG",
    "PNG": "PNG-24",
    "GIF": "COMPUSERVEGIF",
}


def _jsx_path(path: Path) -> str:
    """JSX 字符串字面量：反斜杠转正斜杠，转义引号，杜绝路径注入代码。"""
    return str(path).replace("\\", "/").replace('"', '\\"')


def build_export_jsx(output_path: Path, output_format: str, quality_percent: int) -> "str | None":
    fmt = (output_format or "").upper()
    doc_type = JSX_FORMATS.get(fmt)
    if doc_type is None:
        return None
    quality = max(0, min(100, int(quality_percent)))
    lines = [
        "var doc = app.activeDocument;",
        "var opts = new ExportOptionsSaveForWeb();",
        f"opts.format = SaveDocumentType.{doc_type};",
    ]
    if doc_type == "JPEG":
        lines.append(f"opts.quality = {quality};")
        lines.append("opts.optimized = true;")
    elif doc_type == "PNG-24":
        lines.append("opts.transparency = false;")
    lines.append(
        f'doc.exportDocument(new File("{_jsx_path(output_path)}"), '
        "ExportType.SAVEFORWEB, opts);"
    )
    lines.append('"psluyong-export-ok";')
    return "\n".join(lines)


def export_via_jsx(
    app: Any,
    output_path: Path,
    output_format: str = "JPG",
    quality: int = 12,
) -> Tuple[bool, str, List[str]]:
    """用 DoJavaScript 导出当前活动文档。返回 (是否成功, 错误信息, 告警)。

    quality 沿用 PS 原生 0~12 档（12 最高），换算成 Save for Web 的 0~100。
    """
    code = build_export_jsx(output_path, output_format, int(quality / 12 * 100))
    if code is None:
        return False, f"不支持的输出格式: {output_format}", []
    warnings: List[str] = []
    doc = getattr(app, "ActiveDocument", None)
    for attr, normal, message in (
        ("Mode", 2, "模板色彩模式不是 RGB，成品由 PS 按显示效果渲染，颜色可能与专业转换略有差异"),
        ("BitsPerChannel", 8, "模板位深不是 8 bit/通道，成品已按 8 bit 渲染导出"),
    ):
        try:
            value = int(getattr(doc, attr))
        except Exception:  # noqa: BLE001 - 读不到就跳过告警，不挡导出
            continue
        if value != normal:
            warnings.append(message)
    try:
        result = app.DoJavaScript(code)
        if str(result) != "psluyong-export-ok":
            return False, f"Photoshop 导出脚本返回异常结果: {result}", warnings
        return True, "", warnings
    except Exception as e:  # noqa: BLE001 - 统一交上层翻译成 COM 人话
        logger.error("JSX 导出失败: %s", e)
        raise
