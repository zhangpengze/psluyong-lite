"""合作代理目录、详情及统计别名维护。"""

import re
from datetime import timedelta

from flask import Blueprint, flash, redirect, render_template, request, url_for
from sqlalchemy.exc import IntegrityError

from ..audit import log_action
from ..auth import admin_required, csrf_protect, login_required
from ..db import db
from ..models import PartnerAlias, PartnerProfile, Record, STATUS_SUCCESS
from ..services.time_range import RangeError, parse_range
from ..services.time_range import comparison as resolve_comparison
from ..panels.sparkline import trend_html
from ..services.partner_names import canonical_name, change_alias, partner_column
from ..services.partner_analysis import partner_analysis
from ..services.partners import TIERS, directory, enrich, profile_trend
from ..services.time_series import partner_daily, spark_html, totals
from ..timeutil import business_today

bp = Blueprint("partners", __name__)
PERIODS = (7, 30, 90, 180, 365)


@bp.get("/partners")
@login_required
def index():
    days = request.args.get("days", 7, type=int)
    if days not in PERIODS:
        days = 7
    today = end = business_today()
    start = end - timedelta(days=days - 1)
    name = canonical_name(request.args.get("name", "").strip())
    fixed = "start" in request.args or "end" in request.args
    if fixed:
        try:
            start, end, _, _ = parse_range(dict(range="custom", start=request.args.get("start"), end=request.args.get("end")))
        except RangeError as exc:
            flash(str(exc), "error")
            return redirect(url_for("partners.index"))
        days = (end - start).days + 1
    try:
        mode, prev_start, prev_end = resolve_comparison(request.args, start, end, "custom")
    except RangeError as exc:
        flash(str(exc), "error")
        return redirect(url_for("partners.index"))
    dates = prev_start, prev_end
    baseline_args = {k: request.args[k] for k in ("baseline", "prior", "until") if k in request.args}
    rows = enrich(directory(start, end, end, dates), end)
    period_args = dict(start=start, end=end) if fixed else dict(days=days)
    period_args.update(baseline_args)
    aliases = PartnerAlias.query.order_by(PartnerAlias.alias).all()
    keys = {"calls": "记录数最多", "delta": "增加条数最多", "loss": "减少条数最多", "gap": "最久无记录"}
    if mode == "none":
        keys = {k: v for k, v in keys.items() if k not in ("delta", "loss")}
    order = request.args.get("sort", "calls")
    if order not in keys:
        order = "calls"
    query = request.args.get("q", "").strip()
    tier = request.args.get("tier", "")
    watch = end == today and request.args.get("watch") == "1"
    movements = dict(new="本期新增", back="本期回流", paused="本期无记录", up="两期增长", down="两期下降")
    if mode == "none":
        movements = {"new": "本期新增"}
    segment = request.args.get("segment", "")
    if segment not in movements:
        segment = ""
    filters = {k: v for k, v in (
        ("segment", segment), ("q", query), ("sort", order if order != "calls" else ""),
        ("tier", tier), ("watch", 1 if watch else None)
    ) if v}
    common = dict(
        baseline_args=baseline_args, comparing=mode != "none", filters=filters, directory_args={**period_args, **filters}, days=days, periods=PERIODS,
        start=start, end=end, tiers=TIERS, today=today, fixed=fixed, prev_start=prev_start,
        prev_end=prev_end, name=name, period_args=period_args,
    )
    if name:
        profile = next((p for p in rows if p["name"] == name), None)
        if not profile:
            flash("未找到该代理的有效记录", "error")
            return redirect(url_for("partners.index", **period_args))
        chart = profile_trend(name, start, end, dates, mode != "none")
        return render_template(
            "partners.html", **common, p=profile, analysis=partner_analysis(name, start, end), back_compare=request.args.getlist("compare")[:4], trend=trend_html(chart),
            profile=db.session.get(PartnerProfile, name),
            aliases=[a.alias for a in aliases if a.canonical == name],
            total=totals(start, end)["total"],
        )

    chosen = request.args.getlist("compare")
    if chosen:
        chosen = list(dict.fromkeys(chosen))
        by_name = {p["name"]: p for p in rows}
        if not 2 <= len(chosen) <= 4 or any(n not in by_name for n in chosen):
            flash("请选择 2 至 4 家不同的有效代理", "error")
            return redirect(url_for("partners.index", **period_args))
        comparison = [by_name[n] for n in chosen]
        for p in comparison:
            p["points"] = profile_trend(p["name"], start, end)["trend"]
        peak = max(point["count"] for p in comparison for point in p["points"]) or 1
        return render_template("compare.html", **common, comparison=comparison, chosen=chosen, peak=peak)

    matches = {a.canonical for a in aliases if query.casefold() in a.alias.casefold()}
    selected = [p for p in rows if (not tier or tier == p["tier"]) and (not watch or p["warning"])
                and (query.casefold() in (p["name"] + " " + p["tags"]).casefold() or p["name"] in matches)]
    def belongs(p):
        if not segment:
            return True
        return dict(new=p["first"] >= start, back=p["calls"] and not p["prev"] and p["first"] < prev_start,
                    paused=p["prev"] and not p["calls"], up=p["prev"] and p["delta"] > 0,
                    down=p["calls"] and p["delta"] < 0)[segment]

    selected = [p for p in selected if belongs(p)]
    selected.sort(key=lambda p: (p["delta"] if order == "loss" else -p[order], p["name"]))
    groups = {a.canonical for a in aliases}
    names = sorted(p["name"] for p in rows)
    series = partner_daily(start, end)
    for row in selected:
        row["spark"] = spark_html(series.get(row["name"], []))
    return render_template(
        "partners.html", **common, rows=selected, movements=movements, segment=segment, total=totals(start, end)["total"], names=names, aliases=aliases, tier=tier, watch=watch,
        warning_count=sum(bool(p["warning"]) for p in rows),
        sources=[n for n in names if n not in groups], q=query, sort=order, keys=keys,
    )


def _return_filters():
    args = {key: request.form["back_" + key] for key in ("q", "tier", "watch", "sort", "segment") if request.form.get("back_" + key)}
    args.update({k: request.form[k] for k in ("baseline", "prior", "until") if k in request.form})
    if request.form.getlist("back_compare"):
        args["compare"] = request.form.getlist("back_compare")[:4]
    return args


@bp.post("/partners/follow")
@admin_required
@csrf_protect
def follow():
    name = request.form.get("name", "").strip()
    action = request.form.get("action")
    today = business_today()
    rows = enrich(directory(today, today, today), today)
    row = next((r for r in rows if r["name"] == name), None)
    labels = {"done": "已处理", "snooze": "暂停 7 天", "resume": "恢复提醒"}
    if (not row or action not in labels or request.form.get("event") != row["event"]
            or (action != "resume" and not row["event"])):
        flash("提醒已变化，请刷新后重试", "error")
    else:
        profile = db.session.get(PartnerProfile, name) or PartnerProfile(name=name)
        profile.handled = row["event"] if action == "done" else None
        profile.snooze_until = today + timedelta(days=7) if action == "snooze" else None
        db.session.add(profile)
        log_action("partner_follow", name, labels[action] + " · " + row["reason"], commit=False)
        db.session.commit()
        flash(labels[action], "success")
    return redirect(url_for("partners.index", name=name, days=request.form.get("days", 7, type=int),
                            start=request.form.get("start"), end=request.form.get("end"), **_return_filters()))


@bp.post("/partners/profile")
@admin_required
@csrf_protect
def save_profile():
    name = request.form.get("name", "").strip()
    tier = request.form.get("tier", "")
    tags = list(dict.fromkeys(filter(None, re.split(r"[,，、\s]+", request.form.get("tags", "")))))
    note = request.form.get("note", "").strip()
    if not name or not Record.query.filter(
        Record.is_deleted.is_(False), Record.status == STATUS_SUCCESS, partner_column() == name,
    ).first():
        flash("代理已合并或没有有效记录，请重新选择", "error")
        return redirect(url_for("partners.index"))
    if tier not in TIERS or len(tags) > 8 or any(len(t) > 20 for t in tags) or len(note) > 1000:
        flash("请选择有效等级，标签最多 8 个、每个 20 字，备注最多 1000 字", "error")
    else:
        profile = db.session.get(PartnerProfile, name) or PartnerProfile(name=name)
        profile.tier, profile.tags, profile.note = tier, "、".join(tags), note
        db.session.add(profile)
        log_action("partner_profile", "合作代理", f"{name} · {tier} · {len(tags)} 个标签", commit=False)
        db.session.commit()
        flash("代理档案已保存", "success")
    if request.form.get("start"):
        return redirect(url_for("partners.index", name=name, start=request.form["start"], end=request.form.get("end"), **_return_filters()))
    return redirect(url_for("partners.index", name=name, days=request.form.get("days", 7, type=int), **_return_filters()))


@bp.post("/partners/aliases")
@admin_required
@csrf_protect
def aliases():
    alias = request.form.get("alias", "").strip()
    target = request.form.get("canonical", "").strip()
    remove = request.form.get("action") == "remove"
    try:
        change_alias(alias, target, remove)
        log_action("split_partner" if remove else "merge_partner", "合作代理",
                   f"原名：{alias} · 统计名称：{target}", commit=False)
        db.session.commit()
    except (ValueError, IntegrityError) as exc:
        db.session.rollback()
        flash(str(exc) if isinstance(exc, ValueError) else "合并关系已变化，请刷新重试", "error")
    else:
        flash("已解除合并统计" if remove else "已合并统计，原始记录未修改", "success")
    return redirect(url_for("partners.index", days=request.form.get("days", 7, type=int), manage=1,
                            start=request.form.get("start"), end=request.form.get("end"), **_return_filters()))
