"""后台页面（服务端渲染）

只做三件事：解析请求参数 → 调 service 取数 → 组装模板/跳转。
业务逻辑（口令校验、审计查询、报表快照）全部在 services/。
"""

from __future__ import annotations

import csv
import io
import logging
import re
from datetime import date, datetime, timedelta, timezone
from urllib.parse import quote

from flask import (
    Blueprint,
    Response,
    flash,
    make_response,
    redirect,
    render_template,
    request,
    session,
    url_for,
)

from ..audit import ACTION_LABELS, log_action
from ..auth import (
    admin_required,
    bind_session,
    current_user,
    csrf_protect,
    generate_csrf_token,
    login_required,
    validate_csrf_token,
)
from ..db import db, utcnow
from ..models import AdminUser, ClientSync
from ..routes.records_csv import _csv_safe
from ..ratelimit import hit as rate_hit
from ..ratelimit import reset as rate_reset
from ..services import audit_service, auth_admin
from ..timeutil import business_today, display_tz
from . import record_pages
from .audit_labels import normalize_detail, role_label

bp = Blueprint("web", __name__)
logger = logging.getLogger(__name__)

# 登录失败限流：同一来源 5 分钟内最多 5 次失败尝试
LOGIN_MAX_FAILS = 5
LOGIN_WINDOW_S = 300


def _navigation_dates() -> tuple[str, str] | tuple[None, None]:
    """把当前页面实际使用的起止日带给侧栏中的其他数据页面。"""
    from flask import request

    from ..services.records_service import resolve_range
    from ..services.time_range import RangeError, parse_range

    endpoint = request.endpoint or ""
    today = business_today()
    try:
        if endpoint == "web.dashboard":
            start, end, *_ = parse_range(request.args if request.args.get("range") else {"range": "today"})
        elif endpoint == "templates.index":
            start, end, *_ = parse_range(request.args if request.args.get("range") else {"range": "7d"})
        elif endpoint == "partners.index":
            if request.args.get("start") or request.args.get("end"):
                start, end = resolve_range(request.args.get("start"), request.args.get("end"))
            else:
                days = request.args.get("days", 7, type=int)
                if days not in (7, 30, 90, 180, 365):
                    days = 7
                start, end = today - timedelta(days=days - 1), today
        elif endpoint == "web.records":
            record_id = request.args.get("record_id", type=int)
            exact = None
            if record_id:
                from ..services.records_read import get_record

                exact = get_record(record_id, is_deleted=False)
            if exact:
                start = end = exact.work_date
            else:
                start, end = resolve_range(request.args.get("start"), request.args.get("end"))
        elif endpoint == "web.reports":
            raw = request.args.get("day")
            start = date.fromisoformat(raw) if raw else today
            end = start
        elif endpoint == "periods.view":
            kind = (request.view_args or {}).get("kind")
            if kind not in ("week", "month", "custom"):
                return None, None
            from .periods import selected_period

            try:
                start, end = selected_period(kind, request.args, today)
            except ValueError:
                return None, None
        else:
            return None, None
    except (RangeError, ValueError, TypeError):
        return None, None
    return start.isoformat(), end.isoformat()


@bp.app_context_processor
def inject_current_user():
    """所有模板都能拿到当前账号，用于控制"删除"这类仅管理员可见的按钮。

    prev_login：侧栏「上次登录」的真值。authenticate 在登录瞬间就把
    last_login_at 刷成本次时间，直接显示它的话"上次登录"永远等于"刚刚"，
    看出账号被谁用过就成了空话。登录成功时把刷新前的旧值存进 session，
    首次登录时不显示历史时间。
    """
    me = current_user()
    prev = None
    raw = session.get("prev_login_at", "")
    if me and raw:
        try:
            prev = datetime.fromisoformat(raw)
        except ValueError:
            prev = None
    from ..services.data_health import attention_count
    from ..status import attention_summary

    from ..routes.records import EXPORT_MAX_ROWS

    system_attention = (
        attention_summary()
        if me and me.is_admin
        else {"count": 0, "tone": ""}
    )
    nav_start, nav_end = _navigation_dates()
    return {
        "me": me,
        "prev_login": prev,
        "attention_count": attention_count,
        "export_limit": EXPORT_MAX_ROWS,
        "system_alerts": system_attention["count"],
        "system_alert_tone": system_attention["tone"],
        "nav_start": nav_start,
        "nav_end": nav_end,
    }


@bp.app_context_processor
def inject_csrf_token():
    """所有模板都能拿到 CSRF token，渲染进 <meta> 供 fetch 带上"""
    return {"csrf_token": generate_csrf_token}


@bp.get("/")
def index():
    return redirect(url_for("web.dashboard"))


# ========== 登录 ==========
@bp.route("/login", methods=["GET", "POST"])
def login():
    if current_user() is not None:
        return redirect(url_for("web.dashboard"))

    # 两个维度都计数：来源 IP（同一出口后面坐一整层楼）+ 账号（同一账号被多 IP 撞库）。
    # 旧实现只看 IP：NAT 后一人乱试就把整层楼锁死，而换个 IP 又能绕过。
    ip_key = f"login_ip:{request.remote_addr or 'unknown'}"

    if request.method == "POST":
        username = (request.form.get("username") or "").strip()
        password = request.form.get("password") or ""

        # 登录同样是写操作（写 session），也要过 CSRF：
        # 与后台写接口同一套实现——session 里的 csrf_token，表单 _csrf 或 X-CSRF-Token。
        # 放在限流计数之前：没过安全校验的请求不该消耗正常用户的登录额度。
        if not validate_csrf_token():
            logger.warning("登录 CSRF 校验失败 ip=%s", request.remote_addr)
            flash("安全校验失败，请刷新页面后重试", "error")
            return render_template("login.html", username=username, locked_message=None), 403

        acct_key = f"login_acct:{(username or '').lower()}" if username else ""
        allowed, retry_after = rate_hit(ip_key, LOGIN_MAX_FAILS, LOGIN_WINDOW_S)
        if allowed and acct_key:
            allowed, retry_after = rate_hit(acct_key, LOGIN_MAX_FAILS, LOGIN_WINDOW_S)
        if not allowed:
            logger.warning("登录尝试过于频繁 ip=%s username=%s", request.remote_addr, username)
            log_action("login_blocked", detail=f"账号 {username or '未知'} 登录尝试过多，请 {retry_after} 秒后再试", actor=username or "-")
            resp = make_response(
                render_template(
                    "login.html",
                    username=username,
                    locked_message=f"尝试次数过多，请 {retry_after} 秒后再试",
                ),
                429,
            )
            resp.headers["Retry-After"] = str(retry_after)
            return resp

        # 先取出刷新前的 last_login_at（= 真正的"上次登录"），authenticate
        # 成功后就会把它覆盖成本次时间，之后再也读不到旧值
        prev_login_at = None
        candidate = AdminUser.query.filter_by(username=username, is_active=True).first()
        if candidate is not None:
            prev_login_at = candidate.last_login_at

        user = auth_admin.authenticate(username, password)
        if user is None:
            logger.warning("登录失败 username=%s ip=%s", username, request.remote_addr)
            log_action("login_failed", detail=f"账号 {username or '未知'} 密码错误", actor=username or "-")
            flash("用户名或密码错误", "error")
            return render_template("login.html", username=username), 401

        session.clear()
        session["uid"] = user.id
        session["prev_login_at"] = prev_login_at.isoformat() if prev_login_at else ""
        bind_session(user)
        session.permanent = True
        rate_reset(ip_key)
        if acct_key:
            rate_reset(acct_key)
        logger.info("登录成功 username=%s ip=%s", username, request.remote_addr)
        log_action("login", detail=f"账号 {username} · 角色 {role_label(user.role)}", actor=username)

        next_url = request.args.get("next") or ""
        # 只允许站内相对路径跳转，防开放重定向
        if re.fullmatch(r"/(?!/)[^\\\x00-\x1f\x7f]*", next_url):
            return redirect(next_url)
        return redirect(url_for("web.dashboard"))

    return render_template("login.html", username="", locked_message=None)


# 登出是写操作（清 session）：GET 会被 <img src="/logout"> 这类跨站标签强制触发，
# 所以只收 POST 并挂 csrf_protect，与其它会话写接口同一套防护。
@bp.post("/logout")
@csrf_protect
def logout():
    session.clear()
    return redirect(url_for("web.login"))


# ========== 仪表盘 ==========
@bp.get("/dashboard")
@login_required
def dashboard():
    from .acceptance import overview

    return overview()


@bp.post("/dashboard/pins")
@login_required
@csrf_protect
def overview_pin():
    from .acceptance import set_pin

    return set_pin()


@bp.get("/data-health")
@admin_required
def data_health():
    from ..config import Config
    from ..panels.status_card import status_html
    from ..services.data_health import health_panel
    from ..status import attention_summary, system_status

    days = request.args.get("days", 7, type=int)
    context = health_panel(days if days in (1, 7, 30) else 7)
    system = system_status()
    checked = utcnow().replace(tzinfo=timezone.utc).astimezone(display_tz())
    context.update(
        system_html=status_html(system, checked.strftime("%m-%d %H:%M:%S")),
        system_summary=attention_summary(system),
        daily_check_scheduled=Config.ENABLE_SCHEDULER,
    )
    response = make_response(render_template("data_health.html", **context))
    response.cache_control.no_store = True
    return response


@bp.get("/storage-archive")
@admin_required
def storage_archive():
    """年度归档状态与受控操作；物理路径只展示，不提供网页修改。"""
    from .storage_archive import page

    return page()


@bp.post("/storage-archive/run")
@admin_required
@csrf_protect
def storage_archive_run():
    from .storage_archive import run

    return run()


@bp.post("/storage-archive/verify")
@admin_required
@csrf_protect
def storage_archive_verify():
    from .storage_archive import verify

    return verify()


@bp.get("/storage-archive/<int:year>/manifest")
@admin_required
def storage_archive_manifest(year: int):
    from .storage_archive import manifest

    return manifest(year)


@bp.get("/storage-archive/<int:year>/snapshot")
@admin_required
def storage_archive_snapshot(year: int):
    from .storage_archive import snapshot

    return snapshot(year)


@bp.get("/storage-archive/item/<int:item_id>")
@admin_required
def storage_archive_item(item_id: int):
    from .storage_archive import archived_item

    return archived_item(item_id)


@bp.get("/storage-archive/<int:year>/file/<kind>")
@admin_required
def storage_archive_file(year: int, kind: str):
    from .storage_archive import archive_file

    return archive_file(year, kind)


@bp.post("/data-health/device")
@admin_required
@csrf_protect
def device_status():
    device = request.form.get("device", "")
    action = request.form.get("action")
    target = db.session.get(ClientSync, device)
    changed = 0
    if target and action in ("retire", "restore"):
        retire = action == "retire"
        query = ClientSync.query.filter_by(device=device, retired=not retire)
        if retire:
            query = query.filter_by(pending=0, dead=0, unsynced=0).filter(
                ClientSync.seen <= utcnow() - timedelta(minutes=30))
        changed = query.update({"retired": retire}, synchronize_session=False)
    if changed:
        label = "归档设备条目" if retire else "恢复监测"
        log_action("sync_device", target.machine, f"{label} · {target.employee} · {device[:6]}", commit=False)
        db.session.commit()
        flash(label + "成功", "success")
    else:
        db.session.rollback()
        flash("设备状态已变化，只有已离线且无积压的设备可归档", "error")
    return redirect(url_for("web.data_health", days=request.form.get("days", 7, type=int)))


bp.add_url_rule("/records", view_func=record_pages.records)
bp.add_url_rule("/reports", view_func=record_pages.reports)


@bp.get("/audit")
@admin_required
def audit():
    """后台写操作的审计流水（删除/恢复/导出/归档/登录）。取数在 audit_service。"""
    try:
        page = max(1, int(request.args.get("page", 1)))
    except ValueError:
        page = 1
    filters, start_day, end_day, filter_error = _audit_filters()
    if filter_error:
        flash(filter_error, "error")
    size = request.args.get("size", 20, type=int)
    if size not in (20, 50, 100):
        size = 20
    rows, total, page, pages = audit_service.list_entries(
        filters["action"],
        page,
        size=size,
        keyword=filters["q"],
        actor=filters["actor"],
        target=filters["target"],
        start_date=start_day,
        end_date=end_day,
    )
    # 历史记录里还留着 `username=x role=y` 的旧写法（那时还没考虑展示问题）。
    # 在渲染层统一转成「账号 x · 角色 y」，与新增记录一致。
    #
    # 注意：必须复制成普通 dict，不能就地改 r.detail —— rows 是 ORM 对象，
    # 后面 action_values() 一查库就会 autoflush，把展示层的转换写回数据库。
    # 审计记录是事实凭证，回写它比两种风格共存更糟。
    rows = [
        {
            "action": r.action,
            "actor": r.actor,
            "at": r.at,
            "target": r.target,
            "detail": normalize_detail(r.detail),
            "ip": r.ip,
        }
        for r in rows
    ]
    actions = [
        {"value": value, "label": ACTION_LABELS.get(value, value)}
        for value in audit_service.action_values()
    ]
    query = {key: value for key, value in filters.items() if value}
    page_args = dict(query, size=size)

    def page_url(number: int) -> str:
        return url_for("web.audit", page=number, **page_args)

    return render_template(
        "audit.html",
        filters=filters,
        rows=rows,
        total=total,
        page=page,
        pages=pages,
        size=size,
        has_filters=bool(query),
        actions=actions,
        labels=ACTION_LABELS,
        export_url=url_for("web.audit_export", **query),
        prev_url=page_url(page - 1) if page > 1 else None,
        next_url=page_url(page + 1) if page < pages else None,
    )


@bp.get("/generation-issues")
@admin_required
def generation_issues():
    """运行质量：只展示生成过程异常，不混入投稿业务统计。"""
    from ..services.generation_diagnostics import (
        OUTCOME_LABELS,
        PHASE_LABELS,
        list_events,
        list_issues,
        recovery_summary,
    )
    outcome = (request.args.get("outcome") or "").strip()
    code = (request.args.get("code") or "").strip()
    return render_template(
        "generation_issues.html",
        fault_groups=list_issues(100, datetimes=True, code=code, outcome=outcome),
        events=list_events(100, datetimes=True, outcome=outcome, code=code),
        recovery=recovery_summary(code=code, outcome=outcome),
        outcome=outcome,
        code=code,
        outcome_labels=OUTCOME_LABELS,
        phase_labels=PHASE_LABELS,
    )


@bp.post("/generation-issues/<path:issue_key>/status")
@admin_required
@csrf_protect
def generation_issue_status(issue_key: str):
    from ..services.generation_diagnostics import set_issue_status

    status = request.form.get("status", "")
    try:
        changed = set_issue_status(issue_key, status)
    except ValueError:
        changed = False
    if changed:
        log_action(
            "generation_issue_status",
            target=issue_key,
            detail=f"问题状态调整为 {status}",
        )
        flash("问题状态已更新", "success")
    else:
        flash("问题不存在或状态无效", "error")
    # 主管往往正按结果/错误码筛着一批同类问题逐个定性。丢掉筛选会把他
    # 弹回全量列表，每更新一条都要重新筛一次。
    return redirect(url_for(
        "web.generation_issues",
        outcome=(request.form.get("outcome") or "").strip() or None,
        code=(request.form.get("code") or "").strip() or None,
    ))


def _audit_filter_date(raw: str | None, label: str) -> tuple[date | None, str, str]:
    value = (raw or "").strip()
    if not value:
        return None, "", ""
    try:
        return date.fromisoformat(value), value, ""
    except ValueError:
        return None, "", f"{label}格式无效，已忽略"


def _audit_filters():
    action = (request.args.get("action") or "").strip()
    actor = (request.args.get("actor") or "").strip()
    target = (request.args.get("target") or "").strip()
    keyword = (request.args.get("q") or "").strip()
    start_day, start_raw, start_error = _audit_filter_date(request.args.get("start"), "开始日期")
    end_day, end_raw, end_error = _audit_filter_date(request.args.get("end"), "结束日期")
    error = "；".join(part for part in (start_error, end_error) if part)
    if start_day and end_day and start_day > end_day:
        error = "开始日期不能晚于结束日期，已忽略日期范围"
        start_day = end_day = None
        start_raw = end_raw = ""
    filters = {
        "action": action,
        "actor": actor,
        "target": target,
        "q": keyword,
        "start": start_raw,
        "end": end_raw,
    }
    return filters, start_day, end_day, error


def _local_time(value: datetime, zone) -> str:
    aware = value.replace(tzinfo=timezone.utc)
    local = aware.astimezone(zone) if zone is not None else aware.astimezone()
    return local.strftime("%Y-%m-%d %H:%M:%S")


@bp.get("/audit/export.csv")
@admin_required
def audit_export():
    filters, start_day, end_day, error = _audit_filters()
    if error:
        flash(error, "error")
        query = {key: value for key, value in filters.items() if value}
        return redirect(url_for("web.audit", **query))

    rows = audit_service.export_entries(
        filters["action"],
        keyword=filters["q"],
        actor=filters["actor"],
        target=filters["target"],
        start_date=start_day,
        end_date=end_day,
    )
    zone = display_tz()
    out = io.StringIO()
    out.write("\ufeff")
    writer = csv.writer(out, lineterminator="\r\n")
    writer.writerow(["时间", "操作者", "操作类型", "对象", "详情", "IP"])
    for row in rows:
        writer.writerow([
            _local_time(row.at, zone),
            _csv_safe(row.actor),
            _csv_safe(ACTION_LABELS.get(row.action, row.action)),
            _csv_safe(row.target or ""),
            _csv_safe(normalize_detail(row.detail) or ""),
            _csv_safe(row.ip or ""),
        ])

    detail = f"操作日志 {len(rows)} 条"
    active = [filters[key] for key in ("action", "actor", "target", "q", "start", "end") if filters[key]]
    if active:
        detail += " · " + " / ".join(active)
    log_action("export_csv", target="audit", detail=detail)
    filename = f"操作日志_{business_today():%Y%m%d}.csv"
    return Response(
        out.getvalue(),
        content_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": (
                "attachment; filename=audit_logs.csv; "
                f"filename*=UTF-8''{quote(filename)}"
            )
        },
    )
