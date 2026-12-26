"""
一次生成的完整编排

调用方（客户端 sidecar）只需要构造 ExportRequest，拿到 ExportResult：
打开模板 → 替换两组文字 → 导生成片 → 关闭文档。
任何一步失败都返回结构化结果，不抛异常到上层。
"""

from __future__ import annotations

import logging
import os
import re
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Callable, List

from .export_check import ImageCheck, inspect_image, sweep_stale_temps, temp_output_path
from .ps_preflight import psd_pixel_size
from .ps_service import get_ps_service

logger = logging.getLogger(__name__)

# 模板里约定的两个占位符。用固定占位符而不是"图层名"，员工改模板时
# 只要占位符还在，生成就不会错位——这是这套方案能跑稳的关键。
DEFAULT_AUTHOR_PLACEHOLDER = "{{作者}}"
DEFAULT_TITLE_PLACEHOLDER = "{{标题}}"

# 成品图命名规则（员工在客户端设置里选）
#   author       李四.jpg
#   author_title 李四_基于深度学习的图像分割方法研究.jpg
FILENAME_RULE_AUTHOR = "author"
FILENAME_RULE_AUTHOR_TITLE = "author_title"
FILENAME_RULES = (FILENAME_RULE_AUTHOR, FILENAME_RULE_AUTHOR_TITLE)
DEFAULT_FILENAME_RULE = FILENAME_RULE_AUTHOR_TITLE

# Windows 文件名非法字符
_ILLEGAL_CHARS = re.compile(r'[\\/:*?"<>|\r\n\t]+')


@dataclass
class ExportRequest:
    """一次生成请求"""

    template_path: Path
    author: str  # 替换1：作者
    title: str  # 替换2：标题
    output_dir: Path
    output_format: str = "JPG"
    jpg_quality: int = 10
    author_placeholder: str = DEFAULT_AUTHOR_PLACEHOLDER
    title_placeholder: str = DEFAULT_TITLE_PLACEHOLDER
    ps_path: str = ""
    # 版本专属 COM ProgID（员工在设置里钉住的版本）；空 = 版本无关 ProgID
    ps_progid: str = ""
    # 成品图命名规则：author / author_title
    filename_rule: str = DEFAULT_FILENAME_RULE
    # 两处占位符是否为必填。默认都必填；某些模板本就没有 {{标题}} 这一处时，
    # 调用方可以把 title_required 关掉，避免"合法模板永远生成失败"。
    author_required: bool = True
    title_required: bool = True


@dataclass
class ExportResult:
    """生成结果"""

    success: bool
    image_path: Path | None = None
    message: str = ""
    warnings: List[str] = field(default_factory=list)
    duration_ms: int = 0
    # 稳定错误码与服务端诊断一致；只由程序决定，界面不要反向解析中文文案。
    error_code: str = ""


def safe_filename(text: str, max_len: int = 40) -> str:
    """把用户输入变成可用的文件名片段"""
    cleaned = _ILLEGAL_CHARS.sub("_", (text or "").strip()).strip("._ ")
    return cleaned[:max_len] or "未命名"


def build_output_path(req: ExportRequest) -> Path:
    """输出路径，按设置的命名规则生成。

    不再默认带时间戳：员工要的是"一眼能在文件夹里找到某个人的图"，
    `李四_20261021_183343.jpg` 找起来反而费劲。重名由 _unique_path 兜底加序号，
    绝不覆盖已有文件（覆盖等于悄悄丢掉上一次的成品）。
    """
    suffix = "jpg" if req.output_format.upper() in ("JPG", "JPEG") else req.output_format.lower()
    rule = (req.filename_rule or DEFAULT_FILENAME_RULE).strip().lower()
    if rule not in FILENAME_RULES:
        rule = DEFAULT_FILENAME_RULE

    parts = [safe_filename(req.author)]
    if rule == FILENAME_RULE_AUTHOR_TITLE:
        parts.append(safe_filename(req.title))
    stem = "_".join(p for p in parts if p)
    return _unique_path(Path(req.output_dir), stem, suffix)


def _unique_path(base: Path, stem: str, suffix: str) -> Path:
    """同名不覆盖：已存在就加 (2)、(3)……

    极端情况（同一作者上千张）退回时间戳，仍然不覆盖。
    """
    target = base / f"{stem}.{suffix}"
    if not target.exists():
        return target
    for i in range(2, 1000):
        candidate = base / f"{stem}({i}).{suffix}"
        if not candidate.exists():
            return candidate
    return base / f"{stem}_{datetime.now():%Y%m%d_%H%M%S}.{suffix}"


def run_export(req: ExportRequest, *, on_phase: Callable[[str], None] | None = None) -> ExportResult:
    """执行一次生成。不抛异常，失败通过 ExportResult.message 返回。"""
    started = time.monotonic()
    # 关文档失败要把警告挂到**这次**的结果上。done() 一被调用就 return 了，
    # finally 里改不到返回值，所以留个引用：员工看到"生成成功"却不知道
    # PS 里还开着一个模板，攒够十几张就变成"暂存盘不足"。
    outcome: list[ExportResult] = []

    def done(success: bool, **kwargs) -> ExportResult:
        kwargs.setdefault("duration_ms", int((time.monotonic() - started) * 1000))
        result = ExportResult(success=success, **kwargs)
        outcome.append(result)
        return result

    template_path = Path(req.template_path)
    if not template_path.exists():
        return done(False, message=f"模板文件不存在: {template_path}", error_code="TEMPLATE.FILE_MISSING")

    author = (req.author or "").strip()
    title = (req.title or "").strip()
    if not author or not title:
        return done(False, message="作者和标题都必须填写", error_code="INPUT.REQUIRED_FIELD_MISSING")

    output_dir = Path(req.output_dir)
    try:
        output_dir.mkdir(parents=True, exist_ok=True)
    except OSError as e:
        return done(False, message=f"无法创建成品保存目录 {output_dir}: {e}", error_code="ENVIRONMENT.OUTPUT_DIR_UNAVAILABLE")

    # 上次被取消/崩溃留下的半成品（临时名）先清掉，别越积越多
    sweep_stale_temps(output_dir)

    def report(phase: str) -> None:
        if on_phase:
            try:
                on_phase(phase)
            except OSError:
                logger.warning("生成阶段写入失败: %s", phase)

    report("connect")
    service = get_ps_service()

    # 已连接就不重复连——PS 冷启动要十几秒，每次重连体验会很差
    if not service.is_connected():
        ok, error = service.connect(req.ps_path, req.ps_progid)
        if not ok:
            return done(False, message=error, error_code="PHOTOSHOP.CONNECT_FAILED")

    service.set_display_dialogs(3)  # 不弹任何对话框，否则批处理会卡在弹窗上

    report("open")
    ok, error = service.open_document(template_path)
    if not ok:
        return done(False, message=error, error_code="TEMPLATE.OPEN_FAILED")

    try:
        # 导出前体检：尺寸拿来做成品比对；CMYK/16bit 会导出偏色，先转过来
        expect_size = psd_pixel_size(template_path)
        if expect_size is None and hasattr(service, "document_info"):
            info = service.document_info()
            if info.get("width") and info.get("height"):
                expect_size = (info["width"], info["height"])
        ok, prep_warnings = service.prepare_for_export() if hasattr(service, "prepare_for_export") else (True, [])
        if not ok:
            return done(False, message="没有打开的文档", error_code="TEMPLATE.NO_OPEN_DOCUMENT")

        # 真实模板（录用图 PSD）里占位符是嵌在整段文字中的，例如：
        #   "姓名同志：您（你们）撰写的文章《草莓种植》经专家指导委员会……"
        # 必须用「包含」替换（文字替换文字）。用「精确」全等匹配永远命中不了，
        # 会直接踩零匹配治理判失败——员工侧表现是"一点生成就报错"。
        # {{作者}} 这类独立占位符在包含模式下同样生效，两种模板写法都兼容。
        # required 默认 True：这两处是表单必填项，少一处成品就缺内容，必须判失败。
        # 但模板本就没有某处占位符时，调用方可通过 author_required/title_required 关掉。
        replacements = [
            {
                "find": req.author_placeholder,
                "replace": author,
                "regex": False,
                "match_mode": "包含",
                "required": bool(req.author_required),
            },
            {
                "find": req.title_placeholder,
                "replace": title,
                "regex": False,
                "match_mode": "包含",
                "required": bool(req.title_required),
            },
        ]
        report("replace")
        ok, _, error = service.apply_text_replacements(replacements)
        warnings = list(getattr(service, "last_replacement_warnings", []) or [])
        if not ok:
            return done(False, message=error, warnings=warnings, error_code="TEMPLATE.PLACEHOLDER_MISMATCH")
        warnings = list(prep_warnings) + warnings
        # 读不到模板尺寸时，"尺寸与模板不一致"这一整类校验就失效了——显式说出来，
        # 别让一次降级悄悄发生（真机上 COM 的 Width/Height 可能是 UnitValue/不可读）。
        if expect_size is None:
            warnings.append("未能读取模板尺寸，本次跳过成品尺寸比对；请人工确认成品尺寸是否与模板一致")

        final_path = build_output_path(req)
        temp_path = temp_output_path(final_path)
        report("export")
        ok, error = service.export_document(temp_path, req.output_format, req.jpg_quality)
        if not ok:
            # 导出失败时临时名也不该留着（员工看到 .psluyong-tmp 会来问）
            _discard(temp_path)
            return done(False, message=error, warnings=warnings, error_code="PHOTOSHOP.EXPORT_FAILED")

        # 金标准校验：尺寸/空白/色域/半截文件。**验过了才用交付名**，
        # 所以"目录里有个名字合规但内容是半截的图"在结构上不可能发生
        report("check")
        fmt = (req.output_format or "JPG").upper()
        if fmt in ("JPG", "JPEG", "PNG", "TIFF", "TIF"):
            check = inspect_image(temp_path, expect_size=expect_size)
        else:
            # PSD/GIF 等 PIL 无法可靠解码的格式：只做"文件存在且非空"的弱校验，
            # 绝不要把"解不开"误判成"图坏了"而删掉正常成品；同时明确告警降级。
            try:
                ok_size = temp_path.exists() and temp_path.stat().st_size > 0
            except OSError:
                ok_size = False
            check = (
                ImageCheck(True, detail=f"{fmt}+weak")
                if ok_size
                else ImageCheck(False, "导出文件未生成或不完整（保存被中断）", keep=False)
            )
            warnings.append(f"输出格式 {fmt} 无法做内容校验，仅确认文件已生成；请打开成品人工确认")
        if not check.ok:
            kept = _reject(temp_path, final_path, keep=check.keep)
            message = check.reason
            if kept is not None:
                message += f"。这张图已另存为「{kept.name}」，可打开核对"
            logger.error("成品校验未通过（%s）: %s", check.detail, message)
            return done(False, message=message, warnings=warnings, error_code="RENDER.OUTPUT_INVALID")

        try:
            os.replace(temp_path, final_path)
        except OSError as e:
            _discard(temp_path)
            return done(False, message=f"成品发布失败（{final_path}）: {e}", warnings=warnings, error_code="ENVIRONMENT.OUTPUT_UNAVAILABLE")

        logger.info("成品已发布 %s（%s）", final_path, check.detail)
        return done(True, image_path=final_path, warnings=warnings)

    finally:
        # 无论成功失败都要关掉文档，否则下次打开会叠文档、PS 内存越用越大。
        # 关不掉要说出来：这是"暂存盘不足"的唯一成因，而它看起来跟生成毫无关系
        close_error = service.close_document(save_changes=False)
        if close_error:
            note = (
                f"{close_error}。它不会影响这张图，但请手动关掉 PS 里那个模板，"
                "否则文档会越叠越多，最后报暂存盘不足"
            )
            if outcome:
                outcome[-1].warnings.append(note)
            else:
                # 意外异常导致没有结果可挂：至少留一条日志，别让"关不掉"彻底消失
                logger.warning("关文档失败（本次未产出结果）: %s", note)


def _discard(path: Path) -> None:
    """删掉本次没用的产物（临时文件/残缺文件），删不掉也不影响返回给员工的结果"""
    try:
        Path(path).unlink(missing_ok=True)
    except OSError as e:
        logger.warning("清理临时文件失败 %s: %s", path, e)


def _reject(temp_path: Path, final_path: Path, keep: bool) -> Path | None:
    """校验未通过：成型但可疑的图改名留档（给员工看），垃圾直接删。"""
    if not keep:
        _discard(temp_path)
        return None
    try:
        target = _unique_path(final_path.parent, f"{final_path.stem}.校验未通过", final_path.suffix.lstrip("."))
        os.replace(temp_path, target)
        return target
    except OSError as e:
        logger.warning("留档校验失败的成品时出错 %s: %s", temp_path, e)
        _discard(temp_path)
        return None
