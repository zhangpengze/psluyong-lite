"""日报、周报、月报和自选区间共用一个报表视图。"""

from datetime import date, timedelta

from flask import Blueprint, abort, flash, redirect, render_template, request, send_file, url_for

from ..audit import log_action
from ..auth import admin_required, csrf_protect, current_user, login_required
from ..config import Config
from ..db import db
from ..models import ReportRevision
from ..services.report_excel import csv_report
from ..services.period_reports import bounds, excel, history_totals, save_version
from ..services.report_metrics import LABELS, interval, overview_text, snapshot, submission_counts, submission_table
from ..timeutil import business_now, business_today

bp = Blueprint("periods", __name__)


def _parse_day(raw, today):
    try:
        value = date.fromisoformat(raw)
        if date(1900, 1, 1) <= value <= today:
            return value
    except (ValueError, TypeError):
        pass
    raise ValueError("日期无效或晚于今天")


def selected_period(kind, args, today):
    """解析页面实际使用的周期，不通过 abort 污染错误页上下文。"""
    if kind == "day":
        raw = args.get("day")
        start = _parse_day(raw, today) if raw else today
        return start, start
    if kind == "custom":
        start = _parse_day(args.get("start", str(today - timedelta(days=6))), today)
        end = _parse_day(args.get("end", str(today)), today)
        if start > end or (end - start).days >= 366:
            raise ValueError("日期顺序有误或区间超过 366 天")
        return start, end
    if kind == "month" and "month" in args:
        return interval(kind, _parse_day(args["month"] + "-01", today), today)
    if "start" in args:
        return interval(kind, _parse_day(args["start"], today), today)
    latest = bounds(kind, today)
    if ReportRevision.query.filter_by(kind=kind, start=latest[0]).first():
        return latest
    return interval(kind, today, today)


def _selection(kind, today):
    try:
        return selected_period(kind, request.args, today)
    except ValueError as exc:
        abort(400, str(exc))


def _date(raw, today):
    try:
        return _parse_day(raw, today)
    except ValueError as exc:
        abort(400, str(exc))


def period_url(kind, start, end=None, **args):
    if kind == "day":
        return url_for("web.reports", day=start, **args)
    return url_for("periods.view", kind=kind, start=start, end=end if kind == "custom" else None, **args)


def _day_info(start, revision):
    return dict(
        saved=bool(revision),
        scheduled=Config.ENABLE_SCHEDULER,
        schedule=f"{Config.DAILY_REPORT_HOUR:02d}:{Config.DAILY_REPORT_MINUTE:02d}",
        final=f"{Config.REPORT_FINAL_HOUR:02d}:{Config.REPORT_FINAL_MINUTE:02d}",
    )


def _alerts(data, *, ongoing=False):
    items = []
    prev = data.get("prev_total")
    for p in data["partners"]:
        if (
            not ongoing
            and p.get("tier") == "核心"
            and p["prev"] >= 10
            and -p["delta"] * 100 >= Config.REPORT_DROP_PERCENT * p["prev"]
        ):
            items.append((f"核心代理 {p['name']} 从 {p['prev']} 个降至 {p['calls']} 个", "#partners"))
    if prev and data["total"]:
        # diff 是“未填代理占比”的上升幅度；填写率 = 1 - 未填占比，
        # 两者变化量恰好互为相反数，文案按填写率下降表述同一数值。
        diff = 100 * (data["unassigned"] / data["total"] - data["prev_missing"] / prev)
        if round(diff, 1) >= Config.REPORT_QUALITY_DROP:
            items.append((f"代理填写率下降 {diff:.1f} 个百分点", "#partners"))
    return items


@bp.get("/reports/<kind>")
@login_required
def view(kind):
    if kind not in ("week", "month", "custom"):
        abort(404)
    return render_period(kind)


def render_period(kind):
    today = business_today()
    start, end = _selection(kind, today)
    query = ReportRevision.query.filter_by(kind=kind, start=start).order_by(ReportRevision.id.desc())
    revisions = query.with_entities(ReportRevision.id, ReportRevision.updated).all()
    rev_id = revisions[0].id if revisions else None
    if "version" in request.args:
        rev_id = request.args.get("version", type=int)
        if rev_id not in {r.id for r in revisions}:
            abort(404)
    report = db.session.get(ReportRevision, rev_id) if rev_id else None
    live = not report or request.args.get("live") == "1"
    download = request.args.get("download")
    if download not in (None, "xlsx", "csv"):
        abort(400)
    current = snapshot(start, end, kind) if live or not download else None
    data = current if live else report.snapshot
    source = "实时" if live else "归档"
    if download:
        tag = f"_v{rev_id}" if not live and rev_id else ""
        export = excel if download == "xlsx" else csv_report
        stream = export(kind, start, end, data, source)
        log_action(
            "export_excel" if download == "xlsx" else "export_csv",
            LABELS[kind],
            f"{start} 至 {end} · {source}{tag}",
        )
        return send_file(
            stream, download_name=f"{LABELS[kind]}_{start}_{end}_{source}{tag}.{download}", as_attachment=True
        )
    changes = []
    if report and report.snapshot != current:
        old = report.snapshot
        changes = [f"归档 {old['total']} 个，实时 {current['total']} 个"]
        for k, label in [("success", "投稿总量"), ("failed", "失败"), ("unassigned", "未填代理")]:
            if old[k] != current[k]:
                changes.append(f"{label} {old[k]} → {current[k]}")
        if len(changes) == 1 and old["total"] == current["total"]:
            changes.append("分组明细、对比数据或统计范围有变化")
    links = dict(live=int(live), version=rev_id if not live else None)
    previous_end = data.get("previous_end", start - timedelta(days=1))
    summary = overview_text(data, start, end)
    reminders = []
    sync_count = 0
    if end == today:
        from ..services.partners import watchlist
        from ..models import ClientSync

        reminders = [p for p in watchlist(today) if p["gap"] >= p["limit"]]
        if current_user().is_admin:
            sync_count = (
                ClientSync.query.filter_by(retired=False)
                .filter((ClientSync.pending > 0) | (ClientSync.dead > 0) | (ClientSync.unsynced > 0))
                .count()
            )
    cross = submission_table(data)
    template_count = len(cross["columns"])
    blocks = max(1, (template_count + 11) // 12)
    block = max(1, min(blocks, request.args.get("block", 1, type=int)))
    return render_template(
        "reports.html",
        block=block,
        blocks=blocks,
        links=links,
        label=LABELS[kind],
        kind=kind,
        start=start,
        end=end,
        today=today,
        now=business_now(),
        data=data,
        live=live,
        source=source,
        summary=summary,
        changes=changes,
        report=report,
        revisions=revisions,
        selected_id=rev_id,
        previous_end=previous_end,
        url=period_url,
        labels=LABELS,
        alerts=_alerts(data, ongoing=end == today),
        reminders=reminders,
        sync_count=sync_count,
        download=period_url(kind, start, end, download="xlsx", **links),
        last=bounds(kind, today) if kind in ("week", "month") else (today - timedelta(days=1),) * 2,
        cross=cross,
        counts=submission_counts(data),
        day=_day_info(start, report) if kind == "day" else None,
    )


@bp.post("/reports/<kind>/archive")
@admin_required
@csrf_protect
def archive(kind):
    today = business_today()
    if kind not in ("week", "month"):
        abort(404)
    start, end = interval(kind, _date(request.form.get("start"), today), today)
    if end >= today:
        abort(400, "该周期尚未结束")
    rev = save_version(kind, start, end, snapshot(start, end, kind))
    log_action("archive_report", LABELS[kind], f"{start} 至 {end} · 版本 {rev}")
    flash("报表已存档，统计未变时沿用原版本。", "success")
    return redirect(period_url(kind, start, version=rev))


@bp.get("/reports/history")
@login_required
def history():
    months = request.args.get("month", "")
    group = request.args.get("kind", "")
    if group not in ("", "day", "week", "month"):
        abort(400)
    if months:
        try:
            if str(date.fromisoformat(months + "-01"))[:7] != months:
                abort(400)
        except ValueError:
            abort(400)
    index = {}
    query = ReportRevision.query.with_entities(
        ReportRevision.kind, ReportRevision.start, ReportRevision.end,
        ReportRevision.updated, ReportRevision.id,
    )
    if group:
        query = query.filter(ReportRevision.kind == group)
    for key, start, end, updated, revision_id in query.order_by(ReportRevision.id.desc()):
        row = index.setdefault(
            (start, key), dict(kind=key, start=start, end=end, updated=updated, versions=0)
        )
        row["versions"] += 1
        row["latest"] = max(row.get("latest", 0), revision_id)
    rows = [index[key] for key in sorted(index, reverse=True) if str(key[0]).startswith(months)]
    pages = max(1, (len(rows) + 24) // 25)
    page = min(pages, max(1, request.args.get("page", 1, type=int)))
    items = rows[25 * (page - 1) : 25 * page]
    history_totals(items)

    return render_template(
        "report_history.html",
        kind="history",
        rows=items,
        total=len(rows),
        page=page,
        pages=pages,
        group=group,
        month=months,
        labels=LABELS,
        url=period_url,
    )
