"""记录导出的 CSV 组装（纯函数：rows → CSV 文本）。

归属表现层而非 service：service 只负责取数（records_read.list_for_export），
这里拼的是响应体格式。单独成文件是为了让路由文件只留"取参数 → 取数 → 回响应"
三步，且表头清单有独立审计记录（B3 / D1 方案 A），不该埋在端点函数中间。
"""

from __future__ import annotations

import csv
import io
from datetime import datetime
from zoneinfo import ZoneInfo

from ..config import Config
from ..models import STATUS_SUCCESS

# CSV 导出列（顺序即表头）。中文表头给 Excel 用户看，列名保持与模型字段一致
_EXPORT_HEADERS = [
    ("work_date", "工作日期"),
    ("created_at", "入库时间"),
    ("employee_name", "员工"),
    ("journal_name", "所属期刊"),
    ("template_name", "期刊时间"),
    ("partner_name", "合作代理"),
    ("author", "作者"),
    ("title", "标题"),
    ("processing_ms", "生成耗时（秒）"),
    ("client_machine", "提交设备"),
    ("ps_version", "Photoshop 版本"),
    # 曾有「图片路径」列：Record.to_dict() 不含该键，列头有、数据恒空（审计 B3）。
    # 按 D1 方案 A 删列——导出文件也不该外泄服务器文件系统路径。
]


def _csv_safe(value) -> str:
    """防 CSV 公式注入：Excel 会把 =/+/-/@ 开头的单元格当公式执行。

    前置一个制表符（不可见），单元格按文本处理。数据源有客户端上报内容，
    这条不是洁癖——员工名/标题里真可能出现 = 开头的字符串。
    """
    text = "" if value is None else str(value)
    if text[:1] in ("=", "+", "-", "@"):
        return "\t" + text
    return text


def _local_time(iso: str | None) -> str:
    """入库时间与页面同一口径：库里是 UTC ISO，导出按配置时区显示。

    直接导原始 ISO 的话，主管拿 CSV 和页面对账时所有时间差 8 小时——
    页面（localtime 过滤器）与导出必须看到同一个钟点。
    """
    if not iso:
        return ""
    try:
        dt = datetime.fromisoformat(iso)
    except ValueError:
        return iso
    try:
        tz = ZoneInfo(Config.TZ)
    except Exception:  # noqa: BLE001 - 缺 tzdata 时退回系统时区（与页面 localtime 同策略）
        tz = None
    local = dt.astimezone(tz) if tz is not None else dt.astimezone()
    return local.strftime("%Y-%m-%d %H:%M:%S")


def write_records_csv(rows, truncated_note: str = "") -> str:
    """整表 CSV 文本：UTF-8 BOM + 表头 + 数据行（CRLF，Excel 友好）。

    truncated_note：导出被行数上限截断时附在文件末尾的说明行。
    响应头 X-Export-Truncated 只有程序读得到，主管点的是普通链接、
    直接在 Excel 里打开——不写进文件，拿着半张表去对账都不会发现。
    """
    buf = io.StringIO()
    # utf-8-sig 即带 BOM 的 UTF-8：Excel 靠 BOM 识别中文编码，不加必乱码
    buf.write("\ufeff")
    writer = csv.writer(buf, lineterminator="\r\n")
    writer.writerow([header for _col, header in _EXPORT_HEADERS])

    for r in rows:
        data = r.to_dict()
        row = []
        for col, _header in _EXPORT_HEADERS:
            value = data.get(col)
            if col == "processing_ms" and value:
                value = round(value / 1000, 1)  # 列头已注明单位是秒
            elif col == "created_at":
                value = _local_time(value)
            row.append(_csv_safe(value))
        writer.writerow(row)
    if truncated_note:
        writer.writerow([])
        writer.writerow([truncated_note])
    return buf.getvalue()


def export_filters_text(params: dict) -> str:
    """用主管界面上的名称记录实际生效的导出条件。"""
    labels = {
        "overview_q": "总览代理或所属期刊",
        "employee": "员工", "partner": "合作代理", "template_id": "模板文件名",
        "journal_time": "期刊时间",
        "journal_name": "所属期刊", "failure_group": "失败原因分类", "missing_template": "未填所属期刊",
        "status": "投稿状态", "q": "关键词", "recovered": "重试后成功", "record_id": "记录编号",
    }
    parts = []
    for key, value in params.items():
        if key in ("start", "end"):
            continue
        if key == "unassigned":
            parts.append("未填合作代理")
            continue
        if key in ("recovered", "missing_template"):
            parts.append(labels[key])
            continue
        if key == "status":
            value = "成功投稿" if value == STATUS_SUCCESS else value
        parts.append(f"{labels.get(key, key)} {value}")
    return " · ".join(parts)
