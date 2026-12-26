"""健康检查"""

from __future__ import annotations

import re

from flask import Blueprint, current_app, jsonify, request
from sqlalchemy.dialects.sqlite import insert

from ..auth import api_key_required
from ..db import db, utcnow
from ..models import ClientSync
from ..services import health_service
from ..timeutil import business_now

bp = Blueprint("health", __name__)


@bp.post("/api/v1/sync-status")
@api_key_required
def sync_status():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify(ok=False, error="状态格式错误"), 400
    device = data.get("device")
    fields = {k: data.get(k) for k in ("employee", "machine")}
    counts = {k: data.get(k) for k in ("pending", "dead", "unsynced")}
    age = data.get("pending_age")
    if (
        not isinstance(device, str) or not re.fullmatch("[0-9a-f]{32}", device)
        or not all(isinstance(v, str) and 0 < len(v.strip()) <= len(v) <= 100 for v in fields.values())
        or not all(type(v) is int and 0 <= v <= 2147483647 for v in counts.values())
        or (age is not None and (type(age) is not int or not 0 <= age <= 2147483647))
    ):
        return jsonify(ok=False, error="设备或队列数据无效"), 400
    values = {**fields, **counts, "seen": utcnow(), "pending_age": age if counts["pending"] else None,
              "retired": False}
    stmt = insert(ClientSync).values(device=device, **values)
    db.session.execute(stmt.on_conflict_do_update(
        index_elements=["device"], set_=values, where=ClientSync.seen < stmt.excluded.seen
    ))
    db.session.commit()
    return jsonify(ok=True)


@bp.get("/health")
def health():
    """存活探针：只证明进程还在。

    同时回传服务端允许的上传上限（客户端上传前预检）和**业务日期**
    （客户端不再用本机时钟算"今天"，避免时钟漂移导致今日统计对不上）。
    """
    limit_mb = max(1, int(current_app.config["MAX_CONTENT_LENGTH"] / 1024 / 1024))
    now = business_now()
    from ..runtime import runtime_info

    return jsonify(
        {
            "ok": True,
            "status": "alive",
            "max_upload_mb": limit_mb,
            "today": now.date().isoformat(),
            "date_ttl": min(60, 86400 - now.hour * 3600 - now.minute * 60 - now.second - 1),
            "runtime": runtime_info(),
        }
    )


@bp.get("/health/ready")
def ready():
    """就绪探针：数据库能连、数据目录能写，才算真的能用。

    失败原因（路径、SQL、异常对象）只进日志，不回给调用方。
    """
    from ..runtime import runtime_info

    report = health_service.collect_readiness()
    report["runtime"] = runtime_info()
    return jsonify(report), (200 if report["ok"] else 503)
