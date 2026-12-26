"""日报接口：手动生成数据库存档。"""

from __future__ import annotations

import logging
from datetime import date

from flask import Blueprint, current_app, jsonify, request

from ..audit import log_action
from ..auth import admin_required, csrf_protect
from ..timeutil import business_today

bp = Blueprint("reports_api", __name__, url_prefix="/api/v1/reports")
logger = logging.getLogger(__name__)


def _parse_day(value: str | None) -> date | None:
    if value is None:
        return business_today()
    try:
        day = date.fromisoformat(value)
        return day if date(1900, 1, 1) <= day <= business_today() else None
    except (TypeError, ValueError):
        return None


@bp.post("/run")
@admin_required
@csrf_protect
def run():
    """手动生成并写入数据库存档。"""
    from bot.report import run_daily
    from bot.report_store import ReportBusy

    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return jsonify(ok=False, error="请提供日报日期和操作"), 400
    day = _parse_day(payload.get("date", business_today().isoformat()))
    if day is None or ("date" in payload and payload["date"] is None):
        return jsonify(ok=False, error="请选择有效的日报日期"), 400
    try:
        result = run_daily(current_app, day, wait=False)
    except ReportBusy as exc:
        return jsonify(ok=False, error=str(exc)), 409
    logger.info("手动存档日报 date=%s result=%s", day, result["message"])
    log_action(
        "run_report",
        target=day.isoformat(),
        detail=result["message"],
    )
    return jsonify({"ok": True, **result})
