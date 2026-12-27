from datetime import date, datetime, timedelta

from flask import make_response, render_template, request

from ..auth import login_required
from ..db import db
from ..services.time_range import PRESET_LABELS, quick_ranges
from ..services import records_read, records_service
from ..timeutil import business_today


# ========== 记录列表 ==========
@login_required
def records():
    """记录列表：筛选 / 分页 / 回收站数据全部下沉 services，与 API 同一套语义。

    筛选关键词的 LIKE 转义、页码夹取等规则只在 services 有一份实现，
    后台页面与 /api/v1/records 不会再各写一遍然后漂移。
    """
    today = business_today()
    record_id = request.args.get("record_id", type=int)
    exact = records_read.get_record(record_id, is_deleted=False) if record_id else None
    date_error = ""
    raw_start, raw_end = request.args.get("start"), request.args.get("end")
    if exact:
        start = end = exact.work_date
    else:
        def ui_date(raw: str | None, default: date) -> date:
            if not raw:
                return default
            text = raw.strip()
            parsed = datetime.strptime(text, "%Y-%m-%d").date()
            if text != parsed.isoformat():
                raise ValueError("日期须为 YYYY-MM-DD 格式")
            return parsed

        try:
            start = ui_date(raw_start, today - timedelta(days=6))
            end = ui_date(raw_end, today)
        except (TypeError, ValueError):
            start = today - timedelta(days=6)
            end = today
            date_error = "日期格式不正确，请重新选择开始和结束日期"
        else:
            if start > end:
                # 记录页不能像 API 一样悄悄对调：主管提交了反区间时应看到
                # 原输入和解释。
                date_error = "开始日期不能晚于结束日期"
    employee = request.args.get("employee", "")
    partner = request.args.get("partner", "")
    unassigned = request.args.get("unassigned") == "1" and not partner.strip()
    status = request.args.get("status", "")
    keyword = (request.args.get("q") or "").strip()

    journal_name = request.args.get("journal_name", "")
    query, _params = records_service.build_filtered_query(
        start, end, employee=employee, partner=partner, status=status, keyword=keyword, unassigned=unassigned,
        journal_name=journal_name, journal_time=request.args.get("journal_time", ""),
        missing_template=request.args.get("missing_template") == "1",
        recovered=request.args.get("recovered") == "1", overview_q=request.args.get("overview_q", ""),
        failure_group=request.args.get("failure_group", ""),
        record_id=record_id,
    )
    employee = _params.get("employee", "")
    partner = _params.get("partner", "")
    try:
        page = max(1, int(request.args.get("page", 1)))
    except ValueError:
        page = 1
    expected = request.args.get("expected", type=int)
    scoped = (partner or unassigned or _params.get("journal_name")
              or _params.get("missing_template"))
    if request.args.get("preview") == "1":
        if (status != "success" or not scoped or expected is None or expected < 0
                or request.args.get("start") != str(start) or request.args.get("end") != str(end)
                or start.year < 1900 or end > today or (end - start).days >= 366):
            return "请从数据总览选择有效的明细", 400
        filters = {key: value for key, value in _params.items() if key not in ("start", "end")}
        if filters.keys() - {"partner", "unassigned", "status", "journal_name", "journal_time", "missing_template", "overview_q"}:
            return "明细筛选条件无效", 400
        prior_start = start - timedelta(days=(end - start).days + 1)
        prior_end = start - timedelta(days=1)
        with db.session.begin_nested():
            rows, total, _, _ = records_read.paginate(query, 1, 10)
            previous = records_service.build_filtered_query(prior_start, prior_end, **filters)[0].count()
        response = make_response(render_template(
            "acceptance_preview.html", start=start, end=end, today=today, rows=rows, total=total,
            expected=expected, previous=previous, prior_start=prior_start, prior_end=prior_end,
            partner=partner, filters=filters,
        ))
        response.cache_control.no_store = True
        return response
    daily = {}
    if expected is not None and status == "success" and scoped and (end - start).days < 366:
        # 同一读事务内汇总和分页，补传不能造成明细与每日合计不一致。
        with db.session.begin_nested():
            counts = records_read.work_day_counts(query)
            rows, total, page, pages = records_read.paginate(query, page, 20, total=sum(counts.values()))
        for i in range((end - start).days + 1):
            day = start + timedelta(days=i)
            daily[day] = counts.get(day, 0)
    else:
        rows, total, page, pages = records_read.paginate(query, page, 20)

    facets = records_service.facet_values("employees", "partners")
    # 删除筛选结果的最后一条记录后，仍要看得到当前筛选值。
    for key, value in (("employees", employee), ("partners", partner)):
        if value and value not in facets[key]:
            facets[key] = [value, *facets[key]]
    # 回收站：与主表同一日期区间内的软删除记录（恢复入口）
    deleted_rows, deleted_count, deleted_page, deleted_pages = records_read.deleted_page(
        start, end, request.args.get("deleted_page", 1, type=int)
    )
    deleted_total = records_read.count_deleted()

    periods = quick_ranges(today)
    shortcuts = [
        {"key": key, "label": label, "start": periods[key][0], "end": periods[key][1]}
        for key, label in PRESET_LABELS.items() if key in periods
    ]
    shortcuts.append({"key": "all", "label": "全部", "start": date(2000, 1, 1), "end": today})
    # 周日等日期可能同时匹配多个区间。优先保留用户点击的快捷项。
    matches = [item["key"] for item in shortcuts if start == item["start"] and end == item["end"]]
    chosen = request.args.get("period")
    if chosen not in matches:
        chosen = next(iter(matches), None)
    for item in shortcuts:
        item["active"] = item["key"] == chosen

    # 只收非空筛选值：分页链接、快捷日期、导出链接都复用，避免 URL 里挂一堆 employee=&q=
    filter_args = {key: value for key, value in _params.items() if key not in ("start", "end")}
    return render_template(
        "records.html",
        unassigned=unassigned,
        rows=rows, daily=daily, expected=expected,
        total=total,
        page=page,
        pages=pages,
        start=start,
        end=end,
        date_error=date_error,
        employee=employee,
        partner=partner,
        status=status,
        q=keyword,
        employees=facets["employees"],
        partners=facets["partners"],
        deleted_rows=deleted_rows,
        deleted_total=deleted_total,
        deleted_count=deleted_count,
        deleted_page=deleted_page,
        deleted_pages=deleted_pages,
        quick_ranges=shortcuts,
        chosen_period=chosen,
        filter_args=filter_args,
        removable={key: {k: v for k, v in filter_args.items() if k != key} for key in filter_args},
        today=today,
    )


@login_required
def reports():
    from .periods import render_period

    return render_period("day")
