"""客户端调用：员工维护期刊预设时同步标准期刊身份。"""

from __future__ import annotations

from flask import Blueprint, jsonify, request
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError

from ..auth import api_key_required
from ..db import db
from ..models import Journal, JournalAlias
from ..services.directories import rename_journal as rename_journal_record

bp = Blueprint("journal_api", __name__, url_prefix="/api/v1/journals")


def _name(value) -> str:
    return str(value or "").strip()[:200]


@bp.post("/rename")
@api_key_required
def rename_journal():
    payload = request.get_json(silent=True) or {}
    old, name = _name(payload.get("old")), _name(payload.get("name"))
    if not old or not name:
        return jsonify(ok=False, error="请填写原期刊名称和新名称"), 400
    if old.casefold() == name.casefold():
        return jsonify(ok=True, renamed=False)
    item = Journal.query.filter(func.lower(Journal.name) == old.casefold()).first()
    if item is None:
        alias = JournalAlias.query.filter(func.lower(JournalAlias.alias) == old.casefold()).first()
        item = db.session.get(Journal, alias.journal_id) if alias else None
    if item is None:
        return jsonify(ok=True, renamed=False)
    conflict = Journal.query.filter(func.lower(Journal.name) == name.casefold(), Journal.id != item.id).first()
    if conflict is not None:
        return jsonify(ok=False, error="目标期刊名称已存在"), 409
    try:
        rename_journal_record(item, name)
        db.session.commit()
    except ValueError as exc:
        db.session.rollback()
        return jsonify(ok=False, error=str(exc)), 409
    except IntegrityError:
        db.session.rollback()
        return jsonify(ok=False, error="目标期刊名称已存在"), 409
    return jsonify(ok=True, renamed=True, id=item.id, name=item.name)
