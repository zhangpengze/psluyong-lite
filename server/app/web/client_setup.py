"""客户端接入信息：主管维护服务器地址，连同连接密钥一键复制发给员工。

密钥不在这里维护：唯一来源是 .env 的 API_KEY（Config.API_KEY），
页面只读展示 + 复制。两处可写必然漂移——员工拿着旧密钥连不上时，
没人说得清哪份才是对的。换密钥仍走改 .env + 重启的既有流程。
"""

from __future__ import annotations

import re

from flask import Blueprint, current_app, flash, redirect, render_template, request, url_for

from ..audit import log_action
from ..auth import admin_required, csrf_protect, current_user
from ..db import db, utcnow
from ..models import ClientConnectInfo

bp = Blueprint("client_setup", __name__)

# http(s)://主机[:端口][/路径]。员工客户端按完整 URL 直连，放宽到内网 IP/域名。
_URL_RE = re.compile(r"^https?://[^\s/?#]+(:\d{1,5})?(/[^\s]*)?$")


def _info() -> ClientConnectInfo:
    row = db.session.get(ClientConnectInfo, 1)
    if row is None:
        row = ClientConnectInfo(id=1)
        db.session.add(row)
        db.session.commit()
    return row


def _mask(key: str) -> str:
    """打码展示：保留前 4 后 4，中间等长圆点，用于「连接密钥」展示位。

    注意：上方「发给员工」预览区按设计明文展示完整密钥（便于复制后发给员工，
    页面已提示勿发到公开群），因此本函数并不保证"截屏看不到全密钥"。
    """
    if len(key) <= 8:
        return "•" * len(key)
    return key[:4] + "•" * (len(key) - 8) + key[-4:]


@bp.get("/client-setup")
@admin_required
def index():
    info = _info()
    key = current_app.config.get("API_KEY", "")
    return render_template(
        "client_setup.html",
        info=info,
        api_key=key,
        masked_key=_mask(key),
    )


@bp.post("/client-setup")
@admin_required
@csrf_protect
def save():
    server_url = (request.form.get("server_url") or "").strip().rstrip("/")
    note = (request.form.get("note") or "").strip()
    if not server_url or not _URL_RE.fullmatch(server_url):
        flash("服务器地址需为完整 URL，如 http://192.168.1.10:8080", "error")
        return redirect(url_for("client_setup.index"))
    if len(server_url) > 200 or len(note) > 200:
        flash("内容过长，请精简后重试", "error")
        return redirect(url_for("client_setup.index"))

    info = _info()
    old = info.server_url
    info.server_url = server_url
    info.note = note[:200]
    info.updated_at = utcnow()
    info.updated_by = (current_user().username if current_user() else "")[:64]
    db.session.commit()
    # 审计只记地址变化，密钥永不入审计明细。
    log_action("client_setup", target=server_url, detail=f"原地址：{old or '（未设置）'}")
    flash("客户端接入信息已保存", "success")
    return redirect(url_for("client_setup.index"))
