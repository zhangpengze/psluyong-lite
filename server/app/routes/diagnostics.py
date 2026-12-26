"""客户端生成诊断接口。

和投稿接口拆开有两个硬原因：
1. 失败时没有图片、也没有业务投稿，不能为了留日志先伪造一条失败记录；
2. 诊断服务器故障不能影响出图和投稿主链路。
"""

from __future__ import annotations

from flask import Blueprint, jsonify, request

from ..auth import api_key_required
from ..services import generation_diagnostics

bp = Blueprint("diagnostics", __name__, url_prefix="/api/v1/generation-events")


@bp.post("")
@api_key_required
def create_event():
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return jsonify(ok=False, error="诊断数据格式错误"), 400
    try:
        event, created = generation_diagnostics.record_event(payload)
    except ValueError as exc:
        return jsonify(ok=False, error=str(exc)), 400
    return jsonify(ok=True, created=created, data=event), (201 if created else 200)


@bp.get("")
@api_key_required
def list_events():
    try:
        limit = max(1, min(int(request.args.get("limit", 100)), 200))
        offset = max(0, int(request.args.get("offset", 0)))
    except ValueError:
        return jsonify(ok=False, error="分页参数无效"), 400
    return jsonify(ok=True, items=generation_diagnostics.list_events(limit, offset))


@bp.get("/issues")
@api_key_required
def list_issues():
    return jsonify(ok=True, items=generation_diagnostics.list_issues())
