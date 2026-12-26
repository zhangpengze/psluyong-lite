"""总览辅助信息。期间摘要跟随筛选，关注代理与设备状态单独按当前业务日期展示。"""
from collections import Counter
from datetime import timedelta

from sqlalchemy import func

from ..db import db, utcnow
from ..models import ClientSync, OverviewPin, PartnerAlias, Record, STATUS_SUCCESS
from .data_health import device_state, sync_level
from .partner_names import partner_column
from .journal_names import journal_column


def favorites(account):
    rows = OverviewPin.query.filter_by(account=account).all()
    names = {p.name for p in rows if p.kind == "partner"}
    aliases = dict(db.session.query(PartnerAlias.alias, PartnerAlias.canonical)
                   .filter(PartnerAlias.alias.in_(names)).all()) if names else {}
    return {aliases.get(n, n) for n in names}, {p.name for p in rows if p.kind == "journal"}


def watched_partners(names, today):
    if not names:
        return []
    monday = today - timedelta(days=today.weekday())
    partner = partner_column()
    query = db.session.query(partner).filter(
        partner.in_(names), Record.is_deleted.is_(False), Record.status == STATUS_SUCCESS,
        Record.work_date <= today)
    last = dict(query.add_columns(func.max(Record.work_date)).group_by(partner).all())
    result = {n: dict(name=n, latest=last.get(n), gap=(today-last[n]).days if n in last else None,
                      today=0, week=0, changes=Counter()) for n in sorted(names)}
    # 周一至今天，与上周相同的工作日期范围比较，包含本周已降为零的期刊。
    day, journal = Record.work_date, journal_column()
    groups = query.add_columns(day, journal, func.count(Record.id)).filter(
        db.or_(day >= monday, day.between(monday - timedelta(days=7), today - timedelta(days=7)))
    ).group_by(partner, day, journal)
    for name, date, title, count in groups:
        item = result[name]
        if date == today:
            item["today"] += count
        if date >= monday:
            item["week"] += count
        item["changes"][title or ""] += count if date >= monday else -count
    for item in result.values():
        item["changes"] = sorted(((t, n) for t, n in item["changes"].items() if n),
                                 key=lambda pair: (-abs(pair[1]), pair[0]))
    return list(result.values())


def sync_notice():
    now = utcnow()
    devices = ClientSync.query.filter_by(retired=False).filter(db.or_(
        ClientSync.pending > 0, ClientSync.unsynced > 0, ClientSync.dead > 0))
    active = waiting = attention = 0
    for device in devices:
        attention += bool(sync_level(device))
        if device_state(device, now) == "在线":
            active += 1
        else:
            waiting += 1
    notes = []
    if active:
        notes.append(f"{active} 台设备有待传或异常任务")
    if waiting:
        notes.append(f"{waiting} 台离线或暂离设备待核实")
    return " · ".join(notes), attention


def briefing(start, end, today, keyword, stats, matches, totals):
    current = stats["current"]
    total = current["success"]
    period = str(start) if start == end else f"{start} 至 {end}"
    scope = f" · 仅匹配「{keyword}」的代理和期刊组合" if keyword else ""
    lines = [f"{period} 投稿摘要{scope}" + (" · 今日进行中" if end == today else ""),
             f"已入库的成功投稿共 {total:,} 个，涉及 {current['partners']:,} 家合作代理、{current['templates']:,} 种期刊。"]
    for label, values in (("合作代理", {p: sum(counts.values()) for p, counts in matches.items()}),
                          ("期刊", totals)):
        peak = max((n for name, n in values.items() if name), default=0)
        if peak:
            names = sorted(n for n in values if n and values[n] == peak)
            unit = "家" if label == "合作代理" else "种"
            top = "、".join(names[:3]) + (f"等 {len(names)} {unit}" if len(names) > 3 else "")
            rank = "并列第一，各" if len(names) > 1 else "第一，"
            lines.append(f"{label}中，{top} 投稿量{rank} {peak:,} 个（占总量 {peak/total:.1%}）。")
    issues = [f"{name} {n:,} {unit}" for name, n, unit in (
        ("未填代理", sum(matches.get("", {}).values()), "个"),
        ("未填期刊", totals.get("", 0), "个")) if n]
    if issues:
        lines.append("待核对：" + "，".join(issues) + "。")
    return "\n".join(lines)
