"""概览缓存：轮询 30 秒一次，有效期要跨过两个轮询周期才谈得上"多数轮询撞缓存"
（原来是 15 秒：每次轮询到来时缓存早已过期，等于每次都全量重算，缓存形同虚设）。

记录写入（新增/删除/恢复）会主动 invalidate，主管看着页面也能近实时；
没被 invalidate 覆盖的只有"最近记录 X 分钟前"这类随时间走的文案，
晚一分钟无伤大雅。

waitress 是 8 线程：边读边写同一个 dict 可能读到"一半旧一半新"，
临界区一律加锁；但**不在锁内 build**——算一次概览是几百毫秒，
锁住会把并发请求全排队。
"""

from __future__ import annotations

import threading
import time
from datetime import date

from .build import build_overview

_CACHE: dict[tuple[date, date, str], tuple[float, dict]] = {}
# 必须大于 dashboard.js 的 POLL_MS（30 秒）：tests/test_web.py 盯着这条关系
_CACHE_TTL = 65.0
_CACHE_MAX = 32
_LOCK = threading.Lock()


def invalidate() -> None:
    """records 发生变化后调用：清掉概览缓存，下次请求现算"""
    with _LOCK:
        _CACHE.clear()


def get_overview(start: date, end: date, label: str, preset: str) -> dict:
    """带缓存的概览入口。返回的 dict 只读，调用方不要改。"""
    key = (start, end, preset)
    now = time.monotonic()
    with _LOCK:
        hit = _CACHE.get(key)
        if hit and now - hit[0] < _CACHE_TTL:
            return hit[1]

    data = build_overview(start, end, label, preset)

    with _LOCK:
        if len(_CACHE) >= _CACHE_MAX:
            _CACHE.pop(next(iter(_CACHE)))  # 键空间很小，粗暴淘汰最老一个
        _CACHE[key] = (now, data)
    return data
