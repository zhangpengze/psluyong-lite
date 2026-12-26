"""仅主管会话可查期刊分析。"""
from flask import Blueprint, flash, redirect, render_template, request, url_for

from ..auth import login_required
from ..services.time_range import PRESET_LABELS, RangeError, period_options
from ..services.template_analysis import catalog, detail
from ..timeutil import business_today

bp = Blueprint("templates", __name__)


@bp.get("/template-analysis")
@login_required
def index():
    args = request.args
    try:
        start, end, _, preset, (mode, first, last) = period_options(args)
    except RangeError as exc:
        flash(str(exc), "error")
        return redirect(url_for("templates.index"))
    name = args.get("name", "").strip()
    report = catalog(start, end, first, last, name)
    if name and not report["rows"]:
        flash("该期刊截至区间末日暂无记录", "error")
        return redirect(url_for("templates.index", range=preset, start=start, end=end))
    query = args.get("q", "").strip()
    view = args.get("view", "list")
    # 旧链接里的 matrix 一律落回期刊列表；交叉矩阵只在数据总览与报表维护。
    choices = {"list": "期刊统计", "idle": "30 天无记录"}
    if view not in choices:
        view = "idle" if view == "idle" else "list"
    rows = report["rows"]
    if not name:
        rows = [r for r in rows if query.casefold() in r["name"].casefold()
                and (r["gap"] >= 30 if view == "idle" else r["total"] or (mode != "none" and r["prev"]))]
    size = 50
    pages = max(1, (len(rows)+size-1)//size)
    page = min(pages, max(1,args.get("page",1,type=int)))
    state = dict(range=preset, start=start, end=end, baseline=mode, prior=first, until=last)
    return render_template("template_analysis.html", state=state, start=start, end=end, choices=choices,
                           first=first, last=last, presets=PRESET_LABELS, today=business_today(),
                           name=name, q=query, view=view, page=page, pages=pages, count=len(rows),
                           entries=rows[(page-1)*size:page*size], report=report,
                           analysis=detail(start,end,name) if name else None)
