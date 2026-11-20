"""健康检查"""

from __future__ import annotations

from flask import Blueprint, current_app, jsonify

from ..services import health_service
from ..timeutil import business_today

bp = Blueprint("health", __name__)


@bp.get("/health")
def health():
    """存活探针：只证明进程还在。

    同时回传服务端允许的上传上限（客户端上传前预检）和**业务日期**
    （客户端不再用本机时钟算"今天"，避免时钟漂移导致今日统计对不上）。
    """
    limit_mb = max(1, int(current_app.config["MAX_CONTENT_LENGTH"] / 1024 / 1024))
    return jsonify(
        {
            "ok": True,
            "status": "alive",
            "max_upload_mb": limit_mb,
            "today": business_today().isoformat(),
        }
    )


@bp.get("/health/ready")
def ready():
    """就绪探针：数据库能连、数据目录能写，才算真的能用。

    失败原因（路径、SQL、异常对象）只进日志，不回给调用方。
    """
    report = health_service.collect_readiness()
    return jsonify(report), (200 if report["ok"] else 503)
