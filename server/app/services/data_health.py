"""以未删除的原始明细为基准，核对同一业务区间内的展示口径。"""

import unicodedata
from collections import Counter, defaultdict
from datetime import timedelta

from sqlalchemy import func

from ..db import db, utcnow
from ..models import ClientSync, DailyCheck, Record, STATUS_SUCCESS
from ..timeutil import business_now, business_today
from .acceptance_counts import acceptance_counts
from .template_analysis import catalog
from .partner_analysis import partner_analysis
from .partner_names import partner_column
from .journal_names import journal_column
from .period_reports import snapshot


def reconcile(start, end):
    # SQLite 的普通 SELECT 不自动开启读事务，多次查询期间可能恰好收到补传。
    with db.session.begin_nested():
        partner = partner_column()
        journal = journal_column()
        records = db.session.query(
            Record.work_date, partner, Record.employee_name,
            journal, Record.author, Record.title,
        ).filter(Record.is_deleted.is_(False), Record.status == STATUS_SUCCESS,
                 Record.work_date.between(start, end)).all()
        matrix, columns, _ = acceptance_counts(start, end)
        report = snapshot(start, end)
        journal_rows = catalog(start, end, start, start - timedelta(days=1))
        journal_counts = Counter((row["name"] or "", row["total"]) for row in journal_rows["rows"]
                                 if row["total"])
        # 在同一读事务内取代理明细，避免补传恰好发生在两次查询之间。
        partner_counts = Counter(
            (name, title or "", count)
            for name in {r[1] for r in records if r[1] and r[1].strip()}
            for title, count, _ in partner_analysis(name, start, end)["templates"]
        )

    daily, partners = Counter(), Counter()
    expected_pairs, expected_columns = Counter(), Counter()
    spellings = defaultdict(set)
    incomplete = missing = 0
    for day, name, employee, template, author, title in records:
        # 用标准实体逐条核对每个格子，避免总数相同但归属有误。
        name = name or ""
        expected_pairs[name, template or ""] += 1
        expected_columns[template or ""] += 1
        daily[day.isoformat()] += 1
        if not all(s and s.strip() for s in (name, employee, template, author, title)):
            incomplete += 1
        if not name.strip():
            missing += 1
            continue
        partners[name] += 1
        key = "".join(unicodedata.normalize("NFKC", name).casefold().split())
        spellings[key].add(name)

    total = len(records)
    expected = {name: (count, 0) for name, count in partners.items()}

    def matches(rows):
        return {r["name"]: (r["calls"], r["failed"]) for r in rows if r["calls"]} == expected

    def trend_matches(rows):
        return Counter({r["date"]: r["count"] for r in rows}) == daily

    actual_pairs = {(name, title): n for name, counts in matrix.items() for title, n in counts.items()}
    expected_details = Counter((name, title, count) for (name, title), count in expected_pairs.items()
                               if name.strip())
    checks = {
        "首页代理与期刊投稿次数": actual_pairs == expected_pairs and columns == expected_columns,
        "实时报表": report["total"] == total and report["success"] == total
                    and report["failed"] == 0 and report["unassigned"] == missing
                    and matches(report["partners"]) and trend_matches(report["daily"]),
        "期刊分析": journal_counts == Counter(expected_columns.items()),
        "代理分析": partner_counts == expected_details,
    }
    return dict(total=total, failed=0, missing=missing, incomplete=incomplete,
                score=round(100 * (total - incomplete) / total, 1) if total else None,
                similar=sorted(sorted(group) for group in spellings.values() if len(group) > 1),
                checks=checks, differences=[k for k, ok in checks.items() if not ok])


def check_yesterday():
    day = business_today() - timedelta(days=1)
    try:
        result = reconcile(day, day)
    except Exception:
        db.session.rollback()
        db.session.merge(DailyCheck(day=day, checked=utcnow(), result={"execution_error": True}))
        db.session.commit()
        raise
    db.session.merge(DailyCheck(day=day, checked=utcnow(), result=result))
    db.session.commit()


def sync_level(device):
    age = device.pending_age or 0
    if device.dead or (device.pending and age >= 86400):
        return 2
    if device.unsynced or (device.pending and age >= 1800):
        return 1
    return 0


def attention_count():
    # 已归档设备不参与预警：与总览 sync_notice、健康面板同一口径，
    # 否则侧栏红点会把已归档设备算进去，而总览提示为 0。
    rows = db.session.query(
        ClientSync.pending, ClientSync.pending_age, ClientSync.dead, ClientSync.unsynced
    ).filter(ClientSync.retired.is_(False))
    return sum(bool(sync_level(d)) for d in rows)


def device_state(device, now):
    elapsed = now - device.seen
    if elapsed < timedelta(minutes=5):
        return "在线"
    if elapsed < timedelta(minutes=30):
        return "暂离"
    return "长期未连接" if elapsed >= timedelta(days=7) else "离线"


def health_panel(days):
    if days not in (1, 7, 30):
        days = 7
    local_now = business_now()
    today = local_now.date()
    start = today - timedelta(days=days - 1)
    result = reconcile(start, today)
    now = utcnow()
    devices = ClientSync.query.order_by(ClientSync.seen.desc()).all()
    devices.sort(key=sync_level, reverse=True)
    groups = {"main": [], "quiet": [], "offline": [], "history": [], "retired": []}
    identities = Counter((d.employee, d.machine) for d in devices if not d.retired)
    for d in devices:
        state = device_state(d, now)
        group = "main"
        if d.retired:
            # 归档设备即便残留积压也归入 retired 组（表格仍展示数字），
            # 不进入 main 的 attention 统计，保持与 attention_count 一致。
            group = "retired"
        elif not (d.pending or d.dead or d.unsynced):
            if state in ("离线", "长期未连接"):
                group = "history" if now - d.seen >= timedelta(days=30) else "offline"
            else:
                group = "quiet"
        groups[group].append(dict(device=d, state=state, level=sync_level(d),
                                  duplicate=identities[d.employee, d.machine] > 1 and not d.retired))
    latest = {(emp, machine): stamp for emp, machine, stamp in db.session.query(
        Record.employee_name, Record.client_machine, func.max(Record.created_at)
    ).filter(
        Record.is_deleted.is_(False), Record.status == STATUS_SUCCESS,
        Record.client_machine.isnot(None), Record.client_machine != "",
    ).group_by(Record.employee_name, Record.client_machine)}
    known = {(d.employee, d.machine) for d in devices}
    unseen = sorted((emp, machine or "未记录") for (emp, machine), stamp in latest.items()
                    if (emp, machine) not in known and stamp >= now - timedelta(days=7))
    current = [d for d in devices if device_state(d, now) == "在线" and not d.retired]
    waiting = [r["device"] for r in groups["main"] if r["state"] != "在线"]
    levels = Counter(row["level"] for row in groups["main"])
    keys = ("pending", "dead", "unsynced")
    counts = {key: sum(getattr(d, key) for d in current) if current else None for key in keys}
    unconfirmed = {key: sum(getattr(d, key) for d in waiting) for key in keys}
    result["coverage"] = round(100 * (result["total"] - result["missing"]) / result["total"], 1) if result["total"] else None
    return dict(start=start, end=today, days=days, result=result, now=now, groups=groups,
                devices=devices, online=len(current), counts=counts, latest=latest, unseen=unseen,
                enrolled=len(devices) - len(groups["retired"]) - len(groups["history"]),
                unconfirmed=unconfirmed, waiting=len(waiting),
                attention=levels[1] + levels[2], critical=any(sync_level(d) == 2 for d in current),
                history=DailyCheck.query.order_by(DailyCheck.day.desc()).limit(7).all(),
                yesterday=today - timedelta(days=1), business_hour=local_now.hour)
