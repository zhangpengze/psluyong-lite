"""汇总周期、合作代理与期刊的有效投稿。运行异常独立记录，不进入此快照。"""

from collections import Counter, defaultdict
from datetime import date, timedelta

from sqlalchemy import case, func

from ..db import db
from ..models import STATUS_SUCCESS, PartnerProfile, Record
from .attempts import stability
from .partner_names import partner_column
from .journal_names import journal_label

DAY = timedelta(days=1)
LABELS = {"day": "日报", "week": "周报", "month": "月报", "custom": "区间报表"}


def interval(kind, anchor, today):
    if kind == "week":
        start = anchor - timedelta(days=anchor.weekday())
        return start, min(today, start + 6 * DAY)
    if kind == "month":
        start = anchor.replace(day=1)
        return start, min(today, (start + 32 * DAY).replace(day=1) - DAY)
    return anchor, anchor


def previous(kind, start, end):
    if kind == "day":
        # 单日对照取紧邻的前一天，与数据总览、合作代理、期刊分析的自定义单日
        # 同一口径——同一天在任何页面都应给出相同的上期与净变化。
        return start - DAY, start - DAY
    if kind == "week":
        return start - 7 * DAY, end - 7 * DAY
    if kind == "month":
        last = start - DAY
        full = (end + DAY).day == 1
        return last.replace(day=1), last if full else last.replace(day=min(last.day, end.day))
    return start - (end - start) - DAY, start - DAY


def failure_category():
    # 业务报表不再从自由文本猜错误类别；结构化错误码在 generation_issues。
    return ""


def _partner_rows(start, end, prior, cutoff):
    key, day = partner_column(), Record.work_date
    now = day.between(start, end)
    before = day.between(prior, cutoff)
    rows = (
        db.session.query(
            key,
            func.min(day),
            func.count(case((now, 1))),
            func.count(case((before, 1))),
            0,
            func.count(func.distinct(case((now, day)))),
        )
        .filter(
            Record.is_deleted.is_(False), Record.status == STATUS_SUCCESS,
            day <= end,
        )
        .group_by(key)
    )
    tiers = dict(db.session.query(PartnerProfile.name, PartnerProfile.tier).all())
    result = []
    for name, first, calls, prev, failed, active in rows:
        if not (calls or prev):
            continue
        # 统计归属以标准实体为准；历史行即使 partner_id 为空，只要名称能经
        # 别名落到实体，也不应被空文本判断挡在目录之外。真正的未填名称
        # (None / 空串) 才排除。
        if not name or not str(name).strip():
            continue
        state = (
            "本期无记录"
            if not calls
            else "首次出现"
            if first >= start
            else "两期均有记录"
            if prev
            else "本期回流"
            if first < prior
            else "上期无记录"
        )
        result.append(
            dict(
                name=name,
                calls=calls,
                prev=prev,
                delta=calls - prev,
                active=active,
                failed=failed,
                state=state,
                tier=tiers.get(name, "普通"),
            )
        )
    return sorted(result, key=lambda p: (-p["calls"], p["name"]))


def _months(end):
    cursor = end.replace(day=1)
    dates = [cursor]
    for _ in range(11):
        cursor = (cursor - DAY).replace(day=1)
        dates.append(cursor)
    vals, successes = Counter(), Counter()
    day = Record.work_date
    for d, n, submitted in (
        db.session.query(day, func.count(), func.count())
        .filter(Record.is_deleted.is_(False), Record.status == STATUS_SUCCESS, day.between(cursor, end))
        .group_by(day)
    ):
        vals[d.replace(day=1)] += n
        successes[d.replace(day=1)] += submitted
    return [{"date": d.isoformat()[:7], "count": vals[d], "success": successes[d]} for d in reversed(dates)]


def snapshot(start, end, kind="custom"):
    """在同一读事务内汇总。交叉数据按非空组合存储，避免归档一整张空矩阵。"""
    prior, cutoff = previous(kind, start, end)
    # journal_name 可为 NULL，折成空串后矩阵键才与首页/期刊目录一致，
    # 归档快照里也不会出现 null 键（JSON 往返后与 "" 不再等价）。
    day, key, template = Record.work_date, partner_column(), journal_label()
    daily = {
        str(start + i * DAY): dict(date=str(start + i * DAY), count=0)
        for i in range((end - start).days + 1)
    }
    matrix = defaultdict(Counter)
    templates = Counter()
    with db.session.begin_nested():
        attempts = stability(start, end)
        partners = _partner_rows(start, end, prior, cutoff)
        conditions = (Record.is_deleted.is_(False), Record.status == STATUS_SUCCESS, day.between(prior, cutoff))
        (prev,) = (
            db.session.query(func.count(Record.id))
            .filter(*conditions)
            .one()
        )
        months = _months(end) if kind == "month" else []
        records = (
            db.session.query(day, key, template, func.count(Record.id))
            .filter(Record.is_deleted.is_(False), Record.status == STATUS_SUCCESS, day.between(start, end))
            .group_by(day, key, template)
        )
        for d, name, title, count in records:
            title = title or ""
            daily[str(d)]["count"] += count
            matrix[name or ""][title] += count
            templates[title] += count
    total = sum(templates.values())
    return dict(
        attempts=attempts,
        total=total,
        success=total,
        failed=0,
        success_rate=100.0 if total else None,
        unassigned=sum(matrix.get("", {}).values()),
        partners=partners,
        previous=str(prior),
        previous_end=str(cutoff),
        prev_total=prev,
        prev_failed=0,
        prev_missing=prev - sum(p["prev"] for p in partners),
        daily=[dict(row, success=row["count"]) for row in daily.values()],
        months=months,
        matrix=dict(matrix),
        templates=[
            dict(name=t, calls=n, failed=0)
            for t, n in sorted(templates.items(), key=lambda x: (-x[1], x[0]))
        ],
        reasons=[],
    )


def submission_counts(data):
    """成功投稿快照中，非空且计数大于零的合作代理和期刊。"""
    partners = sum(p["calls"] > 0 for p in data["partners"])
    journals = sum(bool(t["name"]) and t["calls"] > 0 for t in data["templates"])
    return partners, journals


def submission_table(data):
    """从结构化快照计算成功投稿交叉表，所有版本使用同一口径。"""
    cells = {}
    totals = Counter()
    for name, row in data["matrix"].items():
        values = {t: n for t, n in row.items() if n > 0}
        if values:
            cells[name] = values
            totals.update(values)
    rows = sorted(((k, sum(v.values())) for k, v in cells.items()), key=lambda x: (not x[0], -x[1], x[0]))
    columns = sorted(totals.items(), key=lambda x: (-x[1], x[0]))
    return dict(
        label="投稿总量",
        unit="个",
        total=data["success"],
        cells=cells,
        rows=rows,
        columns=columns,
        peak=max((max(row.values()) for row in cells.values()), default=0),
    )


def overview_text(data, start, end):
    total, prev, missing = data["total"], data["prev_total"], data["unassigned"]
    if not total:
        return [
            "本期暂无录用记录。",
            f"上期共有 {prev} 个投稿。" if prev else "暂无可对比数据。",
        ]
    lines = [f"本期有效投稿共 {data['success']} 个。"]
    if prev:
        previous_success = prev
        delta = data['success'] - previous_success
        change = (
            f"投稿量比上期{'增加' if delta > 0 else '减少'} {abs(delta)} 个"
            if delta
            else "投稿量与上期持平"
        )
        if delta and previous_success:
            change += f"（{abs(delta) * 100 / previous_success:.1f}%）"
        days = (end - start).days + 1
        prior_days = (
            date.fromisoformat(data["previous_end"]) - date.fromisoformat(data["previous"])
        ).days + 1
        if days > 1:
            change += f"，日均 {data['success'] / days:.1f} 个，上期日均 {previous_success / prior_days:.1f} 个"
        lines.append(change + "。")
    else:
        lines.append("暂无可对比数据。")
    rows = data["partners"]
    partners, journals = submission_counts(data)
    lines.append(f"合作代理 {partners} 家，期刊数量 {journals} 种。未填合作代理的有效投稿共 {missing} 个。")
    if prev and rows:
        largest = max(rows, key=lambda p: abs(p["delta"]))
        if largest["delta"]:
            lines.append(
                f"投稿量变化最大的是{largest['name']}，由 {largest['prev']} 个变为 {largest['calls']} 个。"
            )
    return lines
