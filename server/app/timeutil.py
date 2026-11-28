"""统一的"业务日期"来源。

为什么不用 `date.today()`：
- 容器 TZ 可能是 UTC（Dockerfile 设了 Asia/Shanghai，但换镜像/编排时容易漏），
  00:00–08:00 之间会把"昨天"算成"今天"，日报和今日统计整体错一天；
- 客户端在员工机器上，系统时间被手动改过/时区不对时，客户端自己算的
  "今天"和服务端不一致，会出现"今天录的记录查不到"。

所以日期边界只认 `BUSINESS_TIMEZONE`（默认 Asia/Shanghai），与进程 TZ 无关；
客户端拿服务端 `/health` 返回的 `today`，不再自己算。
"""

from __future__ import annotations

from datetime import date, datetime
from zoneinfo import ZoneInfo

from .config import Config


def business_tz() -> ZoneInfo:
    return ZoneInfo(Config.BUSINESS_TIMEZONE)


def business_now() -> datetime:
    """带业务时区的当前时间（用于日期边界与展示时间）。"""
    return datetime.now(business_tz())


def business_today() -> date:
    """业务日期：所有"今日统计/默认区间/记录归属日"的唯一来源。"""
    return business_now().date()


def display_tz() -> ZoneInfo | None:
    """展示用时区（Config.TZ）。拿不到时返回 None，调用方退回系统本地时区。

    不能依赖进程本地时区：Windows 上 Python 会读 TZ 环境变量，而 .env 里的
    "Asia/Shanghai" 在缺少 tzdata 时会静默退化成 UTC，页面时间就整体偏 8 小时。
    页面过滤器与概览取数共用这一份（原来各写一份）。
    """
    try:
        return ZoneInfo(Config.TZ)
    except Exception:  # noqa: BLE001 - 缺 tzdata 时退回系统时区
        return None


__all__ = ["business_now", "business_today", "business_tz", "display_tz"]
