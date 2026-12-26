"""首页按代理和期刊汇总最终成功的录用图。页面与 CSV 共用筛选结果。"""

import csv
import hashlib
import io
import json
from collections import Counter, defaultdict
from datetime import timedelta, timezone
from math import ceil
from urllib.parse import quote

from flask import Response, flash, make_response, redirect, render_template, request, url_for
from sqlalchemy.exc import IntegrityError

from ..audit import log_action
from ..auth import current_user
from ..db import db, utcnow
from ..models import OverviewPin, PartnerAlias, Record
from ..services.overview_focus import briefing, favorites, sync_notice, watched_partners
from ..services.partner_names import canonical_name, partner_column
from ..services.journal_names import journal_column
from ..services.time_range import PRESET_LABELS, RangeError, parse_range
from ..routes.records_csv import _csv_safe
from ..services.acceptance_counts import acceptance_counts, acceptance_overview
from ..services.overview_comparison import comparison
from ..timeutil import business_today, display_tz

PAGE_SIZE = 40

# 对照期的人话名字：主管不用理解"对照期"这个统计词，
# 页面直接说「和昨天比」「和上周比」。自定义区间没有口语名，退回日期。
_BASELINE_NAMES = {
    "today": "昨天",
    "yesterday": "前天",
    "7d": "前 7 天",
    "30d": "前 30 天",
    "week": "上周同期",
    "month": "上月同期",
    "last_month": "上上月",
}

# 自定义单日没有预设口语名，但"昨天/前天"人人秒懂。键是对照日相对今天的偏移。
_DAY_NAMES = {-1: "昨天", -2: "前天", -3: "大前天"}


def _baseline_name(preset: str, insight: dict, start=None, end=None) -> str:
    if preset in _BASELINE_NAMES:
        return _BASELINE_NAMES[preset]
    if start is not None and start == end:
        # 单日的对照期是它的前一天：名字按对照日算，不是按本期日算。
        offset = (start - business_today()).days - 1
        if offset in _DAY_NAMES:
            return _DAY_NAMES[offset]
    first, last = insight.get("first"), insight.get("last")
    if not first:
        return "上一周期"
    return str(first) if first == last else f"{first} 至 {last}"


def set_pin():
    kind = request.form.get("kind")
    name = request.form.get("name", "")
    on = request.form.get("on")
    if (kind not in ("partner", "journal") or on not in ("0", "1") or not name.strip()
            or len(name) > (100 if kind == "partner" else 200)):
        return {"error": "请选择有效的代理或期刊"}, 400
    account = current_user().id
    names = [name]
    if kind == "partner":
        name = canonical_name(name)
        names = [name, *(a.alias for a in PartnerAlias.query.filter_by(canonical=name))]
    if on == "1":
        key = partner_column() if kind == "partner" else journal_column()
        if not Record.query.filter_by(is_deleted=False, status="success").filter(key == name).first():
            return {"error": "投稿数据已变化，请刷新"}, 409
        db.session.merge(OverviewPin(account=account, kind=kind, name=name))
    else:
        OverviewPin.query.filter_by(account=account, kind=kind).filter(OverviewPin.name.in_(names)).delete(
            synchronize_session=False)
    try:
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        if on != "1" or not db.session.get(OverviewPin, (account, kind, name)):
            raise
    return {"ok": True}


def _by_journal(pairs):
    # 只转置实际入库的组合，在分页前汇齐同一本期刊的所有代理。
    result = defaultdict(Counter)
    for partner, counts in pairs.items():
        for title, count in counts.items():
            result[title][partner] = count
    return result


def _leaders(ordered, keyword, limit):
    # 两个榜单都按投稿次数并列排名，缺失名称只参与总量，不占榜位。
    leaders = []
    for name, count in ordered:
        if not name or count <= 0:
            continue
        if not leaders or leaders[-1]["total"] != count:
            rank = len(leaders) + 1
        leaders.append(dict(name=name, total=count, rank=rank,
                            scoped=keyword.casefold() not in name.casefold()))
        if len(leaders) == limit:
            break
    return leaders


def _row(name, counts, search, prior, journals, journal_view):
    if journal_view:
        ordered = sorted(counts, key=lambda p: (not p, -counts[p], p))
    else:
        ordered = sorted(counts, key=lambda t: (t not in journals, -counts[t], t))
    total = sum(counts.values())
    label = name or ("未填期刊" if journal_view else "未填合作代理")
    return dict(name=name, total=total, counts=counts, ordered=ordered, prior=prior,
                scoped=search.casefold() not in label.casefold(),
                previous=sum(prior.values()), more=not journal_view and len(ordered) > 2,
                named=len(counts) - int("" in counts),
                ranks={t: i for i, t in enumerate(ordered)},
                remainder=total - sum(counts[t] for t in ordered[:2]))


def _attach_history(rows, history, journal_view):
    visible = {row["name"]: row for row in rows}
    for row in rows:
        row["history"] = {}
        row["other"] = Counter()
    for partner, titles in history.items():
        for title, points in titles.items():
            name, item = (title, partner) if journal_view else (partner, title)
            row = visible.get(name)
            if row is None:
                continue
            if item in row["counts"]:
                row["history"][item] = points
            else:
                # 趋势保留完整历史，但不把本期未投稿的名称带到页面。
                for index, count in points:
                    row["other"][index] += count
    for row in rows:
        row["other"] = sorted(row["other"].items())


def _snapshot(start, end, matches):
    # 导出前检查所有页的每个组合，防止补传或删除使文件与屏幕数字悄悄不同。
    data = json.dumps([str(start), str(end), matches], sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(data.encode()).hexdigest()


def _export(rows, start, end, total, journal_view):
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(["开始日期", "结束日期", "合作代理", "所属期刊", "投稿总量"])
    for row in rows:
        for item in row["ordered"]:
            partner, title = (item, row["name"]) if journal_view else (row["name"], item)
            writer.writerow([start, end, _csv_safe(partner or "未填合作代理"),
                             _csv_safe(title or "未填期刊"), row["counts"][item]])
    log_action("export_csv", detail=f"代理期刊投稿总量 {start}~{end} · {total} 个")
    name = f"数据总览_{start:%Y%m%d}_{end:%Y%m%d}.csv"
    return Response("\ufeff" + out.getvalue(), content_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f"attachment; filename=submissions_{start}_{end}.csv; filename*=UTF-8''{quote(name)}"})


def overview():
    args = request.args
    try:
        start, end, label, preset = parse_range(args if args.get("range") else {"range": "today"})
    except RangeError as exc:
        if args.get("download") or args.get("partial"):
            return str(exc), 400, {"Content-Type": "text/plain; charset=utf-8"}
        flash("所选日期范围已失效，已显示今天", "error")
        start, end, label, preset = parse_range({"range": "today"})
    keyword = args.get("q", "").strip()
    download = args.get("download") == "csv"
    user = current_user()
    today = business_today()
    # 在一次读取中取得关注列表、各期聚合和设备状态，避免上传恰好落在两次查询之间。
    with db.session.begin_nested():
        partners, journals = favorites(user.id)
        if download:
            matches, totals, latest = acceptance_counts(start, end, keyword)
        else:
            matches, totals, latest, stats = acceptance_overview(start, end, keyword)
            insight = comparison(start, end, preset, keyword, matches, today)
            watch = watched_partners(partners, today)
            notice, attention = sync_notice() if user.is_admin else ("", 0)
    measure = args.get("measure")
    if measure not in ("share", "delta") or download:
        measure = "count"
    prior = stats["prior_pairs"] if not download else {}
    prior_totals = Counter()
    for counts in prior.values():
        prior_totals.update(counts)
    layout = args.get("layout")
    if layout not in ("list", "matrix"):
        layout = "journal"
    if layout == "matrix" and len(totals) > 12:
        layout = "list"
    journal_view = layout == "journal"
    columns = sorted(totals, key=lambda t: (t not in journals, -totals[t], t))
    total = sum(totals.values())
    snapshot = _snapshot(start, end, matches)
    by = args.get("by")
    if journal_view or by not in totals:
        by = None
    direction = "asc" if args.get("dir") == "asc" and (by is not None or "by" not in args) else "desc"
    current = _by_journal(matches) if journal_view else matches
    previous = _by_journal(prior) if journal_view else prior
    fixed = journals if journal_view else partners
    rows = [_row(name, counts, keyword, previous.get(name, Counter()), journals, journal_view)
            for name, counts in current.items()]

    def order(row):
        n = row["counts"][by] if by is not None else row["total"]
        if measure == "delta":
            n -= row["prior"][by] if by is not None else row["previous"]
        return (not row["name"], row["name"] not in fixed, n if direction == "asc" else -n,
                -row["total"], row["name"])

    dates = dict(range=preset, start=start if preset == "custom" else None,
                 end=end if preset == "custom" else None)
    view = dict(layout=None if journal_view else layout, by=by, dir=direction if direction == "asc" else None,
                measure=measure if measure != "count" else None)

    def home(**changes):
        return url_for("web.dashboard", **{**dates, **view, "q": keyword or None, **changes})

    if download:
        if "snapshot" in args and snapshot != args["snapshot"]:
            flash("投稿数据或工作日期已变化，请核对更新后的数字再导出。", "error")
            return redirect(home())
        return _export(sorted(rows, key=order), start, end, total, journal_view)

    def rank_order(item):
        return -item[1], item[0]

    partner_totals = ((name, sum(counts.values())) for name, counts in matches.items())
    leaders = _leaders(sorted(partner_totals, key=rank_order), keyword, 5)
    ranked = sorted(totals.items(), key=rank_order)
    hot_journals = _leaders(ranked, keyword, 5)
    distribution = ranked[:5] if len(ranked) > 6 else ranked
    if len(ranked) > 6:
        distribution.append((None, sum(count for _, count in ranked[5:])))
    rows.sort(key=order)
    pages = max(1, ceil(len(rows) / PAGE_SIZE))
    page = min(pages, max(1, args.get("page", 1, type=int)))
    offset = (page - 1) * PAGE_SIZE
    rows = rows[offset:offset+PAGE_SIZE]
    _attach_history(rows, stats["history"], journal_view)
    # “首次使用”表示从未有记录，历史失败也说明系统已投用；
    # 它和“本期没有成功投稿”是两种提示，不能混为一谈。
    first_use = not rows and not keyword and db.session.query(Record.id).first() is None
    checked = utcnow().replace(tzinfo=timezone.utc).astimezone(display_tz()).strftime("%m-%d %H:%M:%S")
    brief = briefing(start, end, today, keyword, stats, matches, totals)
    if not insight["reason"]:
        scope = str(insight["first"])
        if insight["first"] != insight["last"]:
            scope += f" 至 {insight['last']}"
        if insight["cutoff"]:
            scope += f"（两期末日均截至 {insight['cutoff']}）"
        elif insight.get("full_day"):
            scope += "（两期均含全天）"
        insight["scope"] = scope
        brief += f"\n对照期 {scope} 共 {insight['old']} 个，净变化 {total-insight['old']:+} 个。"
    baseline = _baseline_name(preset, insight if not insight["reason"] else {}, start, end)
    context = dict(
        acceptance_home=True, start=start, end=end, preset=preset, label=label, latest=latest,
        today=today, week_start=today-timedelta(days=today.weekday()), presets=PRESET_LABELS, dates=dates, keyword=keyword,
        ongoing=end == today, measure=measure, prior_totals=prior_totals,
        pinned=partners, journals=journals, watch=watch, notice=notice, attention=attention,
        brief=brief, insight=insight,
        baseline=baseline,
        layout=layout, journal_view=journal_view, matrix=layout == "matrix", page=page, pages=pages,
        rows=rows, columns=columns, total=total, first_use=first_use,
        stats=stats, leaders=leaders, hot_journals=hot_journals, distribution=distribution,
        partners=stats["current"]["partners"], missing=sum(matches.get("", {}).values()),
        peak=max((max(counts.values()) for counts in matches.values()), default=1),
        totals=totals,
        home=home, view=view, by=by, direction=direction, checked=checked,
        export_url=home(download="csv", snapshot=snapshot),
        analysis_open=args.get("analysis") == "1" and not first_use,
    )
    if args.get("partial") == "1":
        response = make_response(render_template("acceptance_rows.html", **context))
        response.cache_control.private = True
        response.cache_control.no_cache = True
        response.add_etag()
        response.headers["X-Overview-Checked"] = checked
        return response.make_conditional(request)
    return render_template("acceptance.html", **context)
