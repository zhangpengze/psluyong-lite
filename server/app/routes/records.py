"""录用记录接口。筛选、判重与事务编排由 records_service 负责。"""

from __future__ import annotations

import json
import logging
from datetime import date, datetime, timedelta, timezone
from urllib.parse import quote

from flask import Blueprint, Response, jsonify, request

from ..audit import log_action
from ..auth import admin_required, api_key_required, api_or_session, csrf_protect, current_user
from ..models import STATUS_SUCCESS, Record
from ..services.attempts import event_history, parse_attempt, parse_job_key
from ..services import records_lifecycle, records_read, records_service
from ..storage import ImageValidationError
from ..timeutil import business_today
from ..upload_guard import upload_guard
from . import record_image, records_csv

bp = Blueprint("records", __name__, url_prefix="/api/v1/records")
logger = logging.getLogger(__name__)

# 与员工手册、前端 useRecordValidation、sidecar routes_export 同一产品规则；
# 服务端是信任边界，必须自己守住，不能只靠客户端校验。
MAX_AUTHOR = 50
MAX_TITLE = 100
MAX_PARTNER = 100
MAX_JOURNAL = 200
MAX_TEMPLATE = 200
MAX_EMPLOYEE = 100

# 导出上限：内网小团队够用；真触顶时行数会说话，不至于把内存吃穿
EXPORT_MAX_ROWS = 20000


def _clean(value: str | None, limit: int, field: str = "") -> str:
    text = (value or "").strip()
    if len(text) > limit:
        # 有界存储是设计意图，但截断后存储值就不等于客户端提交值，
        # 不留痕就无法回答"为什么记录里少了一截"。
        logger.warning("投稿字段超长已截断 field=%s got=%s limit=%s", field or "?", len(text), limit)
    return text[:limit]


def _read_filters() -> dict:
    """从 query string 取筛选参数（只取值，语义交给 service 统一裁剪/匹配）"""
    return {
        "employee": request.args.get("employee", ""),
        "partner": request.args.get("partner", ""),
        "unassigned": request.args.get("unassigned") == "1",
        "journal_name": request.args.get("journal_name", ""),
        "template_id": request.args.get("template_id", ""),
        "journal_time": request.args.get("journal_time", ""),
        "overview_q": request.args.get("overview_q", ""),
        "missing_template": request.args.get("missing_template") == "1",
        "failure_group": request.args.get("failure_group", ""),
        "recovered": request.args.get("recovered") == "1",
        "record_id": request.args.get("record_id", type=int),
        "status": request.args.get("status", ""),
        "keyword": request.args.get("q", ""),
    }


@bp.post("")
@api_key_required
@upload_guard
def create_record():
    """客户端提交一条录用记录（multipart，图片可选）

    限流在 `upload_guard` 里、先于本函数执行——请求体最大 64MB，等解析完
    再拒绝等于替对方把内存和磁盘都用掉一遍。
    """
    form = request.form

    def raw_text(name: str) -> str:
        value = form.get(name, "")
        return value.strip() if isinstance(value, str) else ""

    def bounded(name: str, label: str, limit: int, *, preserve: bool = True):
        value = raw_text(name)
        if len(value) > limit:
            message = f"{label}不能超过 {limit} 字"
            logger.warning("投稿参数超长 field=%s got=%s limit=%s", name, len(value), limit)
            return None, (jsonify(ok=False, error=message, preserve=preserve), 400)
        return value, None

    employee_name, error = bounded("employee_name", "员工姓名", MAX_EMPLOYEE)
    if error:
        return error
    author, error = bounded("author", "作者", MAX_AUTHOR)
    if error:
        return error
    title, error = bounded("title", "标题", MAX_TITLE)
    if error:
        return error
    if not employee_name:
        return jsonify({"ok": False, "error": "缺少 employee_name"}), 400
    if not author or not title:
        return jsonify({"ok": False, "error": "作者和标题不能为空"}), 400
    # 旧版在这里静默截断到 200 字。截断会同时改变稿件文字和去重身份，
    # 员工毫不知情地把删节稿入库；超长应明确拒绝并由客户端保留原文。

    # 业务日期只认服务端时区（BUSINESS_TIMEZONE），不认客户端时钟
    today = business_today()
    raw_day = form.get("work_date", "").strip()
    try:
        work_date = date.fromisoformat(raw_day) if raw_day else today
    except ValueError:
        return jsonify(ok=False, error="工作日期无效，请使用 YYYY-MM-DD", preserve=True), 400
    if raw_day and work_date.isoformat() != raw_day:
        return jsonify(ok=False, error="工作日期格式应为 YYYY-MM-DD", preserve=True), 400
    partner_name, error = bounded("partner_name", "合作代理名称", MAX_PARTNER)
    if error:
        return error
    # 客户端时钟错乱 / 手工调用会把 2099 年的记录塞进统计，让"今日投稿"
    # 之类的口径永久失真。留 +1 天给跨时区的凌晨提交，往回留一年。
    if work_date > today + timedelta(days=1) or work_date < today - timedelta(days=365):
        return jsonify(ok=False, error="工作日期超出允许范围（近一年内）", preserve=True), 400
    status = form.get("status", STATUS_SUCCESS)
    if form.get("require_image") == "1" and not request.files.get("image"):
        return jsonify(ok=False, error="成品图片缺失，记录未保存", preserve=True), 400
    # 新客户端把非成功尝试提交到 /api/v1/generation-events；投稿接口只收
    # 可验证的成品。保留这个拒绝响应，防止旧版客户端继续制造失败业务记录。
    if status != STATUS_SUCCESS:
        return jsonify(
            ok=False, error="投稿接口只接收成功成果；生成异常请上报到诊断接口",
            code="VALIDATION.RECORD_STATUS_UNSUPPORTED", preserve=False,
        ), 422

    # template_name 是客户端 PSD 名，在页面和统计中叫“期刊时间”；
    # journal_name 是所属期刊。两者属于独立维度，不能用 PSD 名替所属期刊。
    template_id_raw = form.get("template_id", "")
    template_id = template_id_raw.strip() if isinstance(template_id_raw, str) else ""
    if len(template_id) > 255:
        return jsonify(ok=False, error="模板标识不能超过 255 字", preserve=True), 400
    template_id = template_id or None
    template_name, error = bounded("template_name", "期刊时间", MAX_TEMPLATE)
    if error:
        return error
    journal_name, error = bounded("journal_name", "所属期刊", MAX_JOURNAL)
    if error:
        return error
    if not template_name:
        return jsonify({"ok": False, "error": "缺少期刊时间"}), 400
    if not journal_name:
        return jsonify({"ok": False, "error": "缺少所属期刊"}), 400

    warnings_raw = form.get("warnings", "")
    try:
        parsed_warnings = json.loads(warnings_raw) if warnings_raw else []
    except (TypeError, ValueError):
        parsed_warnings = []
    if not isinstance(parsed_warnings, list):
        parsed_warnings = []
    items = [item for item in parsed_warnings if isinstance(item, str)]
    clipped = sum(len(item) > 500 for item in items)
    if len(items) > 50 or clipped:
        logger.warning(
            "投稿告警超长已截断 items=%s kept=%s clipped=%s",
            len(items), min(len(items), 50), clipped,
        )
    parsed_warnings = [item[:500] for item in items][:50]

    try:
        processing_ms = max(0, int(form.get("processing_ms") or 0))
        if processing_ms > 2_147_483_647:
            processing_ms = 0
    except ValueError:
        processing_ms = 0

    generated_at = None
    stamp = form.get("generated_at", "").strip()
    if stamp:
        try:
            parsed = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
            if parsed.tzinfo is None:
                raise ValueError
            generated_at = parsed.astimezone(timezone.utc).replace(tzinfo=None)
            if not 1900 <= generated_at.year < 9999:
                raise ValueError
        except (ValueError, OverflowError):
            return jsonify(ok=False, error="生成时间须包含有效时区", preserve=True), 400
    try:
        attempt = parse_attempt(form)
        job_key = parse_job_key(form)
    except ValueError as exc:
        return jsonify(ok=False, error=str(exc), preserve=True), 400
    try:
        record = records_service.create_record(
            attempt=attempt,
            generated_at=generated_at,
            work_date=work_date,
            employee_name=employee_name,
            template_id=template_id,
            template_name=template_name,
            journal_name=journal_name,
            partner_name=partner_name,
            author=author,
            title=title,
            status=status,
            error_message=_clean(form.get("error_message"), 500, "error_message") or None,
            client_machine=_clean(form.get("client_machine"), 100, "client_machine") or None,
            ps_version=_clean(form.get("ps_version"), 64, "ps_version") or None,
            processing_ms=processing_ms,
            warnings=parsed_warnings,
            upload=request.files.get("image"),
            job_key=job_key,
        )
    except records_service.DuplicateRecord as e:
        # 同一任务是可确认的幂等重放；普通重复投稿保留原提示。两条都继续
        # 使用既有 409 契约，但必须带回原记录，客户端才能补写正确编号。
        response = {
                "ok": False,
                "error": str(e),
                "duplicate": True,
                "same_attempt": bool(getattr(e, "same_attempt", False)),
                "data": e.record.to_dict(),
        }
        if e.record.is_deleted:
            response["deleted"] = True
        return jsonify(response), 409
    except records_service.ConcurrentDuplicate as e:
        payload = {"ok": False, "error": str(e), "duplicate": True}
        if getattr(e, "same_attempt", None) is False:
            payload["code"] = "RECORD.IDEMPOTENCY_CONFLICT"
            payload["same_attempt"] = e.same_attempt
        return jsonify(payload), 409
    except ImageValidationError as e:
        # 400 而不是 500：这是客户端送错了东西，重试也不会成功。
        # 带上 retryable=False 是为了让客户端不要把它当成"可重试的网络错误"
        # 塞进离线队列——那会变成永远补不成功的一条毒记录。
        return jsonify({"ok": False, "error": str(e), "retryable": False}), 400

    return jsonify({"ok": True, "data": record.to_dict(with_warnings=True)}), 201


@bp.get("")
@api_or_session
def list_records():
    """记录列表：日期区间 + 员工/合作代理/模板/状态筛选 + 关键词 + 分页"""
    try:
        start, end = records_service.resolve_range_strict(request.args.get("start"), request.args.get("end"))
    except ValueError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400
    query, _params = records_service.build_filtered_query(start, end, **_read_filters())

    try:
        page = max(1, int(request.args.get("page", 1)))
        size = min(200, max(1, int(request.args.get("size", 20))))
    except ValueError:
        page, size = 1, 20

    rows, total, page, pages = records_read.paginate(query, page, size)
    extra = {}
    if page == 1 and request.args.get("facets") == "1" and _params.get("employee"):
        scope, _ = records_service.build_filtered_query(start, end, employee=_params["employee"])
        extra["facets"] = records_service.facet_values(
            "partners", "journals", "templates", scope=scope
        )
        today = business_today()
        extra["today"] = today.isoformat()
        extra["today_count"] = total if start == end == today else query.filter(Record.work_date == today).count()
    return jsonify(
        {
            "ok": True,
            "items": [r.to_dict() for r in rows],
            **extra,
            "total": total,
            "export_limit": EXPORT_MAX_ROWS,
            "page": page,
            "size": size,
            "pages": pages,
        }
    )


@bp.get("/export")
@api_or_session
def export_records():
    """按当前筛选条件导出 CSV（UTF-8 BOM，Excel 直接双击打开不乱码）"""
    try:
        start, end = records_service.resolve_range_strict(request.args.get("start"), request.args.get("end"))
    except ValueError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400
    # 截断上限是路由模块的全局量（测试会 monkeypatch EXPORT_MAX_ROWS），必须在此读取
    rows, total, params = records_read.list_for_export(
        start, end, limit=EXPORT_MAX_ROWS, **_read_filters()
    )
    truncated = total > len(rows)
    note = (
        f"注意：当前筛选共 {total} 条，受单次导出上限限制只导出了前 {len(rows)} 条，"
        "较旧的记录未包含。请缩小日期区间后分批导出。"
        if truncated
        else ""
    )
    body = records_csv.write_records_csv(rows, note)

    filename = f"records_{params['start']:%Y%m%d}_{params['end']:%Y%m%d}.csv"
    logger.info(
        "导出 CSV rows=%s total=%s truncated=%s by=%s filters=%s",
        len(rows),
        total,
        truncated,
        current_user().username if current_user() else "api_key",
        {k: v for k, v in params.items() if k not in ("start", "end")} or "无",
    )
    filters_text = records_csv.export_filters_text(params)
    log_action(
        "export_csv",
        detail=f"匹配 {total} 条，已导出 {len(rows)} 条 · {params['start']}~{params['end']}"
        + (f" · 未导出 {total - len(rows)} 条" if truncated else "")
        + (f" · {filters_text}" if filters_text else ""),
    )
    suffix = "_已筛选" if filters_text else ""
    name = f"录用记录明细_{start:%Y%m%d}_{end:%Y%m%d}{suffix}.csv"
    headers = {"Content-Disposition": f"""attachment; filename="{filename}"; filename*=UTF-8''{quote(name)}"""}
    if truncated:
        # 说明已写进 CSV 末尾；这个头留给程序调用方判断
        headers["X-Export-Truncated"] = "1"
        headers["X-Export-Total"] = str(total)
        headers["X-Export-Limit"] = str(EXPORT_MAX_ROWS)
    return Response(
        body,
        # charset 只写一处：mimetype 再带 charset 会拼成重复的
        # "text/csv; charset=utf-8; charset=utf-8"
        mimetype="text/csv",
        headers={**headers, "Content-Type": "text/csv; charset=utf-8"},
    )


@bp.get("/<int:record_id>")
@api_or_session
def get_record(record_id: int):
    record = records_read.get_record(record_id)
    if not record:
        return jsonify({"ok": False, "error": "记录不存在"}), 404
    data = record.to_dict(with_warnings=True)
    data["attempts"] = event_history(record.id)
    return jsonify(ok=True, data=data)


@bp.get("/<int:record_id>/image")
@api_or_session
def get_record_image(record_id: int):
    return record_image.get_record_image(record_id)


@bp.delete("/<int:record_id>")
@admin_required
@csrf_protect
def delete_record(record_id: int):
    """软删除。图片保留，避免误删后无法恢复。"""
    record = records_read.get_record(record_id, is_deleted=False)
    if not record:
        return jsonify({"ok": False, "error": "记录不存在"}), 404
    records_lifecycle.soft_delete(record)
    logger.info("记录软删除 id=%s by=%s", record_id, current_user().username if current_user() else "-")
    log_action(
        "delete_record",
        f"record:{record_id}",
        f"{record.employee_name} {record.author}/{record.title}（{record.work_date}）",
    )
    return jsonify({"ok": True})


@bp.post("/<int:record_id>/restore")
@admin_required
@csrf_protect
def restore_record(record_id: int):
    """从回收站恢复一条软删除的记录"""
    record = records_read.get_record(record_id, is_deleted=True)
    if not record:
        return jsonify({"ok": False, "error": "记录不存在或未被删除"}), 404

    try:
        records_lifecycle.restore(record)
    except records_service.RestoreConflict as e:
        return jsonify({"ok": False, "error": str(e)}), 409

    logger.info("记录恢复 id=%s by=%s", record_id, current_user().username if current_user() else "-")
    log_action(
        "restore_record",
        f"record:{record_id}",
        f"{record.employee_name} {record.author}/{record.title}（{record.work_date}）",
    )
    return jsonify({"ok": True, "data": record.to_dict()})


@bp.get("/meta/options")
@api_or_session
def filter_options():
    """筛选下拉的可选值（只取未删除记录里出现过的）"""
    return jsonify({"ok": True, **records_service.facet_values()})
