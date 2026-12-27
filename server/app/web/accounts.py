"""后台账号管理：账号维护与本人改密。"""

from __future__ import annotations

import re

from flask import Blueprint, abort, flash, redirect, render_template, request, url_for
from sqlalchemy.exc import IntegrityError

from ..audit import log_action
from ..auth import (
    admin_required,
    bind_session,
    csrf_protect,
    current_user,
    login_required,
    validate_csrf_token,
)
from ..db import db
from ..models import AdminUser
from .audit_labels import ROLE_LABELS, role_label

bp = Blueprint("accounts", __name__)

MIN_PASSWORD_LENGTH = 8
MAX_PASSWORD_LENGTH = 128
_USERNAME_RE = re.compile(r"^\S{2,64}$")
_ROLES = {"admin", "viewer"}


def _clean_username(raw: str | None) -> str | None:
    username = (raw or "").strip()
    return username if _USERNAME_RE.fullmatch(username) else None


def _password_error(password: str, confirmation: str) -> str | None:
    if len(password) < MIN_PASSWORD_LENGTH:
        return f"密码至少需要 {MIN_PASSWORD_LENGTH} 位"
    if len(password) > MAX_PASSWORD_LENGTH:
        return f"密码不能超过 {MAX_PASSWORD_LENGTH} 位"
    if password != confirmation:
        return "两次输入的密码不一致"
    return None


def _get_account(user_id: int) -> AdminUser:
    account = db.session.get(AdminUser, user_id)
    if account is None:
        abort(404)
    return account


def _active_admin_count() -> int:
    return AdminUser.query.filter_by(role="admin", is_active=True).count()


def _is_last_active_admin(account: AdminUser) -> bool:
    return (
        account.role == "admin"
        and account.is_active
        and _active_admin_count() <= 1
    )


@bp.get("/accounts")
@admin_required
def index():
    users = AdminUser.query.order_by(
        AdminUser.is_active.desc(),
        AdminUser.username.asc(),
    ).all()
    return render_template(
        "accounts.html",
        users=users,
        role_labels=ROLE_LABELS,
        active_admin_count=_active_admin_count(),
        min_password_length=MIN_PASSWORD_LENGTH,
        max_password_length=MAX_PASSWORD_LENGTH,
    )


@bp.post("/accounts")
@admin_required
@csrf_protect
def create():
    username = _clean_username(request.form.get("username"))
    if username is None:
        flash("账号需为 2 至 64 位且不能包含空白字符", "error")
        return redirect(url_for("accounts.index"))
    if AdminUser.query.filter_by(username=username).first():
        flash(f"账号 {username} 已存在", "error")
        return redirect(url_for("accounts.index"))

    role = request.form.get("role", "viewer")
    if role not in _ROLES:
        flash("请选择有效的账号角色", "error")
        return redirect(url_for("accounts.index"))

    password = request.form.get("password") or ""
    error = _password_error(password, request.form.get("password_confirm") or "")
    if error:
        flash(error, "error")
        return redirect(url_for("accounts.index"))

    account = AdminUser(username=username, role=role)
    account.set_password(password)
    db.session.add(account)
    try:
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        flash(f"账号 {username} 已存在", "error")
        return redirect(url_for("accounts.index"))

    log_action(
        "account_create",
        target=username,
        detail=f"创建账号 · 角色 {role_label(role)}",
    )
    flash(f"已创建账号 {username}", "success")
    return redirect(url_for("accounts.index"))


@bp.post("/accounts/<int:user_id>/role")
@admin_required
@csrf_protect
def update_role(user_id: int):
    account = _get_account(user_id)
    role = request.form.get("role")
    if role not in _ROLES:
        flash("请选择有效的账号角色", "error")
        return redirect(url_for("accounts.index"))
    if role == account.role:
        flash("账号角色没有变化", "info")
        return redirect(url_for("accounts.index"))
    if role != "admin" and _is_last_active_admin(account):
        flash("至少需要保留一个有效管理员，不能取消最后一个管理员", "error")
        return redirect(url_for("accounts.index"))

    previous = account.role
    account.role = role
    db.session.commit()
    log_action(
        "account_role",
        target=account.username,
        detail=f"角色 {role_label(previous)} → {role_label(role)}",
    )
    flash(f"已更新 {account.username} 的角色", "success")
    if account.id == current_user().id and role != "admin":
        return redirect(url_for("web.dashboard"))
    return redirect(url_for("accounts.index"))


@bp.post("/accounts/<int:user_id>/status")
@admin_required
@csrf_protect
def update_status(user_id: int):
    account = _get_account(user_id)
    action = request.form.get("action")
    if action not in {"enable", "disable"}:
        flash("请选择有效的账号状态", "error")
        return redirect(url_for("accounts.index"))

    activate = action == "enable"
    if account.is_active == activate:
        flash("账号状态没有变化", "info")
        return redirect(url_for("accounts.index"))
    if not activate and account.id == current_user().id:
        flash("不能停用当前登录账号", "error")
        return redirect(url_for("accounts.index"))
    if not activate and _is_last_active_admin(account):
        flash("至少需要保留一个有效管理员，不能停用最后一个管理员", "error")
        return redirect(url_for("accounts.index"))

    account.is_active = activate
    db.session.commit()
    label = "恢复账号" if activate else "停用账号"
    log_action("account_status", target=account.username, detail=label)
    flash(f"{label}成功", "success")
    return redirect(url_for("accounts.index"))


@bp.post("/accounts/<int:user_id>/password")
@admin_required
@csrf_protect
def reset_password(user_id: int):
    account = _get_account(user_id)
    password = request.form.get("password") or ""
    error = _password_error(password, request.form.get("password_confirm") or "")
    if error:
        flash(error, "error")
        return redirect(url_for("accounts.index"))

    account.set_password(password)
    db.session.commit()
    if account.id == current_user().id:
        bind_session(account)
    log_action(
        "account_password",
        target=account.username,
        detail="管理员重置登录密码",
    )
    flash(f"已重置 {account.username} 的密码", "success")
    return redirect(url_for("accounts.index"))


@bp.route("/account/password", methods=["GET", "POST"])
@login_required
def password():
    account = current_user()
    if request.method == "POST":
        if not validate_csrf_token():
            flash("安全校验失败，请刷新页面后重试", "error")
            return (
                render_template(
                    "account_password.html",
                    min_password_length=MIN_PASSWORD_LENGTH,
                    max_password_length=MAX_PASSWORD_LENGTH,
                ),
                403,
            )
        if not account.check_password(request.form.get("current_password") or ""):
            flash("当前密码不正确", "error")
            return redirect(url_for("accounts.password"))

        password = request.form.get("password") or ""
        error = _password_error(password, request.form.get("password_confirm") or "")
        if error:
            flash(error, "error")
            return redirect(url_for("accounts.password"))
        if account.check_password(password):
            flash("新密码不能与当前密码相同", "error")
            return redirect(url_for("accounts.password"))

        account.set_password(password)
        db.session.commit()
        bind_session(account)
        log_action(
            "account_password",
            target=account.username,
            detail="本人修改登录密码",
        )
        flash("登录密码已修改", "success")
        return redirect(url_for("accounts.password"))

    return render_template(
        "account_password.html",
        min_password_length=MIN_PASSWORD_LENGTH,
        max_password_length=MAX_PASSWORD_LENGTH,
    )

