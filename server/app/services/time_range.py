"""共享的业务日期范围与对照期解析。

页面只接受明确的时间范围；这里把查询参数变成可验证的日期，
不访问数据库，也不负责展示。
"""

from __future__ import annotations

from datetime import date, datetime, timedelta

from ..timeutil import business_today

PRESET_LABELS = {
    "today": "今天",
    "yesterday": "昨天",
    "7d": "近 7 天",
    "30d": "近 30 天",
    "week": "本周",
    "month": "本月",
    "last_month": "上月",
    "custom": "自定义",
}
MAX_CUSTOM_DAYS = 366
BASELINES = {
    "auto": "跟随周期",
    "previous": "上一周期",
    "week": "上周同期",
    "month": "上月同期",
    "custom": "自定义对比",
    "none": "不对比",
}


class RangeError(ValueError):
    """时间区间不合法，消息可直接给用户看。"""


def _parse_date(value: str | None) -> date | None:
    if not value:
        return None
    try:
        value = value.strip()
        parsed = datetime.strptime(value, "%Y-%m-%d").date()
    except (TypeError, ValueError):
        return None
    return parsed if value == parsed.isoformat() else None


def quick_ranges(today: date) -> dict[str, tuple[date, date]]:
    first = today.replace(day=1)
    last = first - timedelta(days=1)
    return {
        "today": (today, today),
        "yesterday": (today - timedelta(days=1),) * 2,
        "7d": (today - timedelta(days=6), today),
        "30d": (today - timedelta(days=29), today),
        "week": (today - timedelta(days=today.weekday()), today),
        "month": (first, today),
        "last_month": (last.replace(day=1), last),
    }


def parse_range(args) -> tuple[date, date, str, str]:
    """返回 `(开始日期, 结束日期, 显示名称, 预设键)`。"""
    preset = (args.get("range") or "7d").strip()
    today = business_today()
    if preset == "custom":
        start = _parse_date(args.get("start"))
        end = _parse_date(args.get("end"))
        if start is None or end is None:
            raise RangeError("自定义区间需要完整的开始和结束日期（格式 YYYY-MM-DD）")
        if start > end:
            raise RangeError("开始日期不能晚于结束日期，请检查后重试")
        if end > today:
            raise RangeError("结束日期不能晚于今天")
        # previous() 需要从 start 回退一个等长周期，回退后的日期仍须有效。
        if start.year < 1900 or start.toordinal() <= (end - start).days + 1:
            raise RangeError("开始日期过早，无法计算上期")
        if (end - start).days + 1 > MAX_CUSTOM_DAYS:
            raise RangeError(f"自定义区间最长 {MAX_CUSTOM_DAYS} 天")
        return start, end, PRESET_LABELS["custom"], preset

    periods = quick_ranges(today)
    if preset not in periods:
        raise RangeError("不支持的时间范围，请用页面上的快捷区间")
    return *periods[preset], PRESET_LABELS[preset], preset


def comparison(args, start: date, end: date, preset: str):
    """与报表共用自然周期；自选对照必须早于本期。"""
    from .report_metrics import previous

    mode = args.get("baseline", "auto")
    kind = {
        "today": "day",
        "yesterday": "day",
        "week": "week",
        "month": "month",
        "last_month": "month",
    }.get(preset, "custom")
    if mode not in BASELINES:
        raise RangeError("不支持的对比方式")
    try:
        if mode == "custom":
            first, last = _parse_date(args.get("prior")), _parse_date(args.get("until"))
            if not first or not last or first > last or (last - first).days >= MAX_CUSTOM_DAYS:
                raise RangeError("对照日期无效，最多 366 天")
        elif mode == "month":
            def shift(day: date) -> date:
                last = day.replace(day=1) - timedelta(days=1)
                return last.replace(day=min(day.day, last.day))

            first, last = (
                previous("month", start, end)
                if start.day == 1 and start.month == end.month and start.year == end.year
                else (shift(start), shift(end))
            )
        else:
            first, last = previous({"week": "week", "auto": kind}.get(mode, "custom"), start, end)
    except OverflowError as exc:
        raise RangeError("日期过早，无法计算对照期") from exc
    if last >= start:
        raise RangeError("对照期须早于本期，请选择上一周期或调整日期")
    return mode, first, last


def period_options(args):
    start, end, label, preset = parse_range(args)
    return start, end, label, preset, comparison(args, start, end, preset)
