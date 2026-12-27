"""后台账号管理：权限、末位管理员保护、密码规则与审计。"""

from __future__ import annotations

import pytest

from server.app.db import db
from server.app.models import AdminUser, AuditLog
from tests.conftest import post_login


@pytest.fixture(autouse=True)
def _clean_accounts(app, clean_db):
    def remove():
        with app.app_context():
            AdminUser.query.filter(AdminUser.username.like("acct_%")).delete(
                synchronize_session=False
            )
            db.session.commit()

    remove()
    yield
    remove()


def _add_account(app, username: str, password: str, role: str = "viewer") -> int:
    with app.app_context():
        account = AdminUser(username=username, role=role)
        account.set_password(password)
        db.session.add(account)
        db.session.commit()
        return account.id


def _csrf_from_page(client, path: str) -> str:
    import re

    html = client.get(path).get_data(as_text=True)
    match = re.search(r'<meta name="csrf-token" content="([^"]+)"', html)
    assert match
    return match.group(1)


def test_accounts_are_admin_only_and_password_page_is_self_service(app, client):
    response = client.get("/accounts")
    assert response.status_code == 302
    assert "/login" in response.location

    _add_account(app, "acct_viewer", "viewer-pass-1")
    assert post_login(client, "acct_viewer", "viewer-pass-1").status_code == 302
    assert client.get("/accounts").status_code == 403
    dashboard = client.get("/dashboard").get_data(as_text=True)
    assert "/accounts" not in dashboard
    assert "/audit" not in dashboard
    assert "/account/password" in dashboard
    assert client.get("/account/password").status_code == 200
    assert client.get("/audit").status_code == 403
    assert client.get("/audit/export.csv").status_code == 403


def test_viewer_does_not_receive_system_status(app, client):
    """只读角色只做业务读取，不接收管理员专属的系统/备份状态。"""
    _add_account(app, "acct_viewer_status", "viewer-pass-1")
    assert post_login(client, "acct_viewer_status", "viewer-pass-1").status_code == 302
    page = client.get("/dashboard").get_data(as_text=True)
    assert "系统状态与备份" not in page
    assert "查看系统状态" not in page
    assert client.get("/dashboard/analysis").status_code == 404
    assert client.get("/api/v1/stats/overview").status_code == 404


def test_password_forms_expose_username_to_password_managers(admin_client, app):
    _add_account(app, "acct_password_manager", "manager-pass-1")
    accounts = admin_client.get("/accounts").get_data(as_text=True)
    assert 'name="username" value="acct_password_manager" autocomplete="username"' in accounts
    page = admin_client.get("/account/password").get_data(as_text=True)
    assert 'name="username" value="admin" autocomplete="username"' in page


def test_dangerous_account_actions_require_confirmation(admin_client, app):
    _add_account(app, "acct_confirm", "confirm-pass-1")
    page = admin_client.get("/accounts").get_data(as_text=True)
    assert "data-confirm=\"停用账号\"" in page
    assert "旧会话立即失效" in page
    assert 'data-confirm="重置 acct_confirm 的密码"' in page


def test_admin_keeps_system_status(admin_client):
    """权限收敛不能误伤管理员：健康入口与概览状态仍保留。"""
    response = admin_client.get("/data-health")
    assert response.status_code == 200
    assert "系统状态" in response.get_data(as_text=True)


def test_create_account_writes_audit_and_never_renders_secret(admin_client, admin_csrf, app):
    password = "strong-pass-123"
    response = admin_client.post(
        "/accounts",
        headers=admin_csrf,
        data={
            "username": "acct_created",
            "password": password,
            "password_confirm": password,
            "role": "viewer",
        },
    )
    assert response.status_code == 302

    with app.app_context():
        account = AdminUser.query.filter_by(username="acct_created").one()
        assert account.role == "viewer" and account.is_active
        assert account.check_password(password)
        entry = AuditLog.query.filter_by(action="account_create", target="acct_created").one()
        assert "只读" in entry.detail

    page = admin_client.get("/accounts").get_data(as_text=True)
    assert "acct_created" in page and password not in page
    assert "password_hash" not in page
    audit = admin_client.get("/audit?action=account_create").get_data(as_text=True)
    assert "新建后台账号" in audit and "acct_created" in audit


@pytest.mark.parametrize(
    "payload,message",
    [
        ({"username": "x", "password": "12345678", "password_confirm": "12345678", "role": "viewer"}, "2 至 64"),
        ({"username": "acct bad", "password": "12345678", "password_confirm": "12345678", "role": "viewer"}, "不能包含空白"),
        ({"username": "acct_short", "password": "1234567", "password_confirm": "1234567", "role": "viewer"}, "至少需要 8 位"),
        ({"username": "acct_mismatch", "password": "12345678", "password_confirm": "12345679", "role": "viewer"}, "不一致"),
        ({"username": "acct_badrole", "password": "12345678", "password_confirm": "12345678", "role": "owner"}, "有效的账号角色"),
    ],
)
def test_create_account_validates_input(admin_client, admin_csrf, payload, message):
    response = admin_client.post(
        "/accounts", headers=admin_csrf, data=payload, follow_redirects=True
    )
    assert response.status_code == 200
    assert message in response.get_data(as_text=True)


def test_admin_role_and_status_guards(admin_client, admin_csrf, app):
    with app.app_context():
        admin_id = AdminUser.query.filter_by(username="admin").one().id

    last_role = admin_client.post(
        f"/accounts/{admin_id}/role",
        headers=admin_csrf,
        data={"role": "viewer"},
        follow_redirects=True,
    )
    assert "至少需要保留一个有效管理员" in last_role.get_data(as_text=True)

    self_disable = admin_client.post(
        f"/accounts/{admin_id}/status",
        headers=admin_csrf,
        data={"action": "disable"},
        follow_redirects=True,
    )
    assert "不能停用当前登录账号" in self_disable.get_data(as_text=True)

    user_id = _add_account(app, "acct_managed", "managed-pass-1")
    assert admin_client.post(
        f"/accounts/{user_id}/role",
        headers=admin_csrf,
        data={"role": "admin"},
    ).status_code == 302
    assert admin_client.post(
        f"/accounts/{user_id}/status",
        headers=admin_csrf,
        data={"action": "disable"},
    ).status_code == 302

    with app.app_context():
        account = db.session.get(AdminUser, user_id)
        assert account.role == "admin" and not account.is_active
        actions = [
            row.action
            for row in AuditLog.query.filter_by(target="acct_managed")
            .order_by(AuditLog.id)
            .all()
        ]
        assert actions == ["account_role", "account_status"]

    assert admin_client.post(
        f"/accounts/{user_id}/status",
        headers=admin_csrf,
        data={"action": "enable"},
        follow_redirects=True,
    ).status_code == 200
    with app.app_context():
        assert db.session.get(AdminUser, user_id).is_active


def test_user_can_change_own_password_after_verifying_current(
    app, client, clean_db
):
    _add_account(app, "acct_self", "old-pass-123")
    assert post_login(client, "acct_self", "old-pass-123").status_code == 302
    other_session = app.test_client()
    assert post_login(other_session, "acct_self", "old-pass-123").status_code == 302
    token = _csrf_from_page(client, "/account/password")

    wrong = client.post(
        "/account/password",
        data={
            "current_password": "wrong-pass",
            "password": "new-pass-456",
            "password_confirm": "new-pass-456",
            "_csrf": token,
        },
        follow_redirects=True,
    )
    assert "当前密码不正确" in wrong.get_data(as_text=True)

    same = client.post(
        "/account/password",
        data={
            "current_password": "old-pass-123",
            "password": "old-pass-123",
            "password_confirm": "old-pass-123",
            "_csrf": token,
        },
        follow_redirects=True,
    )
    assert "不能与当前密码相同" in same.get_data(as_text=True)

    changed = client.post(
        "/account/password",
        data={
            "current_password": "old-pass-123",
            "password": "new-pass-456",
            "password_confirm": "new-pass-456",
            "_csrf": token,
        },
        follow_redirects=True,
    )
    assert "登录密码已修改" in changed.get_data(as_text=True)
    assert client.get("/dashboard").status_code == 200
    assert other_session.get("/dashboard").status_code == 302
    with app.app_context():
        account = AdminUser.query.filter_by(username="acct_self").one()
        assert account.check_password("new-pass-456")
        entry = AuditLog.query.filter_by(
            action="account_password", target="acct_self"
        ).one()
        assert entry.detail == "本人修改登录密码"

    fresh = app.test_client()
    assert post_login(fresh, "acct_self", "old-pass-123").status_code == 401
    assert post_login(fresh, "acct_self", "new-pass-456").status_code == 302


def test_admin_can_reset_password_and_csrf_is_required(
    admin_client, admin_csrf, app
):
    user_id = _add_account(app, "acct_reset", "before-pass-1")
    user_session = app.test_client()
    assert post_login(user_session, "acct_reset", "before-pass-1").status_code == 302
    missing_csrf = admin_client.post(
        f"/accounts/{user_id}/password",
        data={"password": "after-pass-2", "password_confirm": "after-pass-2"},
    )
    assert missing_csrf.status_code == 403

    response = admin_client.post(
        f"/accounts/{user_id}/password",
        headers=admin_csrf,
        data={"password": "after-pass-2", "password_confirm": "after-pass-2"},
    )
    assert response.status_code == 302
    assert admin_client.get("/accounts").status_code == 200
    assert user_session.get("/dashboard").status_code == 302
    with app.app_context():
        account = db.session.get(AdminUser, user_id)
        assert account.check_password("after-pass-2")
        assert not account.check_password("before-pass-1")
        entry = AuditLog.query.filter_by(
            action="account_password", target="acct_reset"
        ).one()
        assert entry.detail == "管理员重置登录密码"


def test_existing_session_without_marker_is_upgraded(app, client, clean_db):
    _add_account(app, "acct_legacy", "legacy-pass-1")
    assert post_login(client, "acct_legacy", "legacy-pass-1").status_code == 302
    with client.session_transaction() as sess:
        sess.pop("auth_marker", None)
    assert client.get("/dashboard").status_code == 200
    with client.session_transaction() as sess:
        assert sess.get("auth_marker")


def test_cli_style_password_change_invalidates_existing_session(app, client, clean_db):
    _add_account(app, "acct_cli_reset", "before-cli-pass")
    assert post_login(client, "acct_cli_reset", "before-cli-pass").status_code == 302
    with app.app_context():
        account = AdminUser.query.filter_by(username="acct_cli_reset").one()
        account.set_password("after-cli-pass")
        db.session.commit()
    assert client.get("/dashboard").status_code == 302


def test_self_password_change_requires_csrf(app, client, clean_db):
    _add_account(app, "acct_csrf", "old-pass-123")
    assert post_login(client, "acct_csrf", "old-pass-123").status_code == 302

    missing = client.post(
        "/account/password",
        data={
            "current_password": "old-pass-123",
            "password": "new-pass-456",
            "password_confirm": "new-pass-456",
        },
    )
    assert missing.status_code == 403
    assert 'role="alert"' in missing.get_data(as_text=True)
    with app.app_context():
        account = AdminUser.query.filter_by(username="acct_csrf").one()
        assert account.check_password("old-pass-123")
        assert not account.check_password("new-pass-456")


def test_restore_account_confirm_is_not_marked_danger(admin_client, app, clean_db):
    user_id = _add_account(app, "acct_disabled", "pass-disabled-1")
    with app.app_context():
        user = db.session.get(AdminUser, user_id)
        user.is_active = False
        db.session.commit()

    page = admin_client.get("/accounts").get_data(as_text=True)
    assert 'data-confirm="恢复账号"' in page
    assert 'data-confirm-danger="false"' in page
