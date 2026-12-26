"""代理详情使用的每日/月度趋势图。"""

from __future__ import annotations

import math
from html import escape

from ._format import _num


def _short_date(iso: str) -> str:
    """2026-10-24 → 10-24。完整区间（带年份）在卡片标题里，不怕跨年认错。"""
    return iso[5:] if len(iso) >= 10 else iso


def _nice_axis_max(v: int) -> int:
    """向上取整到整数的漂亮刻度：10 以内取偶数，10 以上取 1/2/5×10^k，
    保证中间刻度线也落在整数上（计数图不该出现 3.5 这种小数）。"""
    if v <= 1:
        return 2
    if v <= 10:
        return v + (v % 2)  # 3→4、5→6、7→8、9→10
    exp = 10 ** int(math.log10(v))
    for m in (1, 2, 5, 10):
        candidate = m * exp
        if v <= candidate:
            return candidate
    return v


def _trend_svg(series: list[dict], peak_count: int, avg_per_day: float, prev: list[dict] | None) -> str:
    n = len(series)
    x0, x1 = 36.0, 540.0
    y0, y1 = 14.0, 154.0
    vmax = _nice_axis_max(max([peak_count] + [p["count"] for p in (prev or [])]))
    span = y1 - y0
    mid = (x0 + x1) / 2

    parts = [
        '<svg class="trend-svg" viewBox="0 0 560 180" role="img" preserveAspectRatio="xMidYMid meet"',
        f' aria-label="每日投稿趋势，{series[0]["date"]} 至 {series[-1]["date"]}，峰值 {_num(peak_count)} 个">',
        '<defs><linearGradient id="trendFade" x1="0" y1="0" x2="0" y2="1">'
        '<stop offset="0%" stop-color="var(--bar-from)" stop-opacity="0.30"/>'
        '<stop offset="100%" stop-color="var(--bar-from)" stop-opacity="0.02"/>'
        "</linearGradient></defs>",
    ]

    for v in (vmax, vmax / 2, 0):
        y = y1 - (v / vmax) * span
        parts.append(f'<line class="trend-grid" x1="{x0}" y1="{y:.1f}" x2="{x1}" y2="{y:.1f}"/>')
        parts.append(
            f'<text class="trend-ylbl" x="{x0 - 8}" y="{y + 3:.0f}" text-anchor="end">{v:g}</text>'
        )

    if n == 1:
        bars = [(mid, series[0], "bar-to")]
        if prev:
            bars = [(mid - 80, prev[0], "muted"), (mid + 80, series[0], "bar-to")]
        for x, point, color in bars:
            v = point["count"]
            h = v / vmax * span
            parts.append(
                f'<rect x="{x-25}" y="{y1-h:.1f}" width="50" height="{h:.1f}" rx="4" fill="var(--{color})"/>'
                f'<text class="trend-val" x="{x}" y="{y1-h-5:.0f}" text-anchor="middle">{_num(v)}</text>'
                f'<text class="trend-lbl" x="{x}" y="{y1+18}" text-anchor="middle">{_short_date(point["date"])}</text>'
            )
        parts.append("</svg>")
        return "".join(parts)

    pts = []
    for i, p in enumerate(series):
        x = x0 + (x1 - x0) * i / (n - 1)
        y = y1 - (p["count"] / vmax) * span
        pts.append((x, y))
    line = "M" + " L".join(f"{x:.1f},{y:.1f}" for x, y in pts)
    parts.append(f'<path d="{line} L{x1},{y1} L{x0},{y1} Z" fill="url(#trendFade)"/>')

    # 上期同长度区间：虚线对照，一眼看出"比上期好还是差"
    if prev and len(prev) == n and any(p["count"] for p in prev):
        ppts = [
            (x0 + (x1 - x0) * i / (n - 1), y1 - (p["count"] / vmax) * span)
            for i, p in enumerate(prev)
        ]
        pline = "M" + " L".join(f"{x:.1f},{y:.1f}" for x, y in ppts)
        parts.append(f'<path class="trend-prev" d="{pline}"/>')

    parts.append(
        f'<path d="{line}" fill="none" stroke="var(--bar-to)" stroke-width="2" stroke-linejoin="round" stroke-linecap="round"/>'
    )

    # 日均参考虚线：标题里写了"日均"，图上也要有这条线才对得上
    if avg_per_day and 0 < avg_per_day < vmax:
        ay = y1 - (avg_per_day / vmax) * span
        parts.append(f'<line class="trend-avg" x1="{x0}" y1="{ay:.1f}" x2="{x1}" y2="{ay:.1f}"/>')

    # 最新一天加一圈描边：主管扫一眼就知道数据到哪一天为止
    lx, ly = pts[-1]
    parts.append(
        f'<circle cx="{lx:.1f}" cy="{ly:.1f}" r="6" fill="none" stroke="var(--bar-to)" stroke-width="2" opacity="0.35"/>'
    )
    parts.append(f'<circle cx="{lx:.1f}" cy="{ly:.1f}" r="3" fill="var(--bar-to)"/>')

    # x 轴标签抽稀到 7 个以内、首尾必有，挤成一排就什么都看不清
    idxs = list(range(n)) if n <= 7 else sorted({round(i * (n - 1) / 6) for i in range(7)})
    for i in idxs:
        parts.append(
            f'<text class="trend-lbl" x="{pts[i][0]:.1f}" y="{y1 + 18:.0f}" text-anchor="middle">{_short_date(series[i]["date"])}</text>'
        )
    # 保留单日坐标，鼠标和触屏按最近横坐标读取两期数据。
    for i, (x, y) in enumerate(pts):
        label = f'{series[i]["date"]} · {_num(series[i]["count"])} 个'
        if prev and len(prev) == n:
            label += f' / {prev[i]["date"]} · {_num(prev[i]["count"])} 个'
        parts.append(
            f'<circle data-readout="{escape(label)}" cx="{x:.1f}" cy="{y:.1f}" r="4" fill="transparent"/>'
        )
    parts.append("</svg>")
    return "".join(parts)


def trend_html(ov: dict) -> str:
    """代理详情的每日或月度录用图，沿用原图例与空态。"""
    kpi = ov["kpi"]
    span = ov["range"]
    has_previous = any(point["count"] for point in ov.get("trend_prev", []))
    legend = (
        '<span class="legend"><span class="legend-line cur"></span>本期'
        '<span class="legend-line prev"></span>上期</span>'
        if span["days"] > 1 and has_previous
        else ""
    )
    heading = (
        f'<h2>每日投稿量 <span class="card-meta">日均 {kpi["avg_per_day"]:g} 个 · '
        f'峰值 {_num(kpi["peak_count"])} 个</span>{legend}</h2>'
    )
    if kpi["calls"] == 0 and not has_previous:
        return heading + '<div class="trend-empty">本区间暂无录用记录</div>'
    return heading + _trend_svg(
        ov["trend"], kpi["peak_count"], kpi["avg_per_day"], ov.get("trend_prev")
    )
