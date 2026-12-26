"""客户端接入页：主管维护服务器地址，密钥只读展示 + 一键复制。

密钥的唯一来源是 Config.API_KEY（.env），页面不允许改写密钥；
复制内容必须与员工客户端「设置 → 连接」的字段一一对应。
"""

from tests.conftest import API_KEY, post_login


def test_client_setup_requires_admin(app, client, clean_db):
    resp = client.get("/client-setup")
    assert resp.status_code in (302, 401)


def test_client_setup_page_shows_masked_key_and_copy(app, admin_client, clean_db):
    # 未设置地址时先给引导，保存后才出现复制区（与真实使用顺序一致）
    admin_client.get("/client-setup")
    from server.app.db import db
    from server.app.models import ClientConnectInfo

    with app.app_context():
        row = db.session.get(ClientConnectInfo, 1)
        row.server_url = "http://192.168.1.10:8080"
        db.session.commit()
    page = admin_client.get("/client-setup").get_data(as_text=True)
    assert "客户端接入" in page
    assert "copy-connect-all" in page and "copy-connect-key" in page
    # 打码展示：完整密钥不出现在可见文本节点，只在 data 属性供复制
    masked = API_KEY[:4] + "•" * (len(API_KEY) - 8) + API_KEY[-4:]
    assert masked in page
    assert f'data-api-key="{API_KEY}"' in page


def test_client_setup_save_and_copy_payload(app, admin_client, admin_csrf, clean_db):
    resp = admin_client.post(
        "/client-setup",
        data={"server_url": "http://192.168.1.10:8080/", "note": "连接后先检测环境", "_csrf": admin_csrf.get("X-CSRF-Token", "")},
        headers=admin_csrf,
        follow_redirects=True,
    )
    page = resp.get_data(as_text=True)
    # 尾斜杠归一，员工照抄不会拼出双斜杠
    assert 'data-server-url="http://192.168.1.10:8080"' in page
    assert "服务器地址：http://192.168.1.10:8080" in page
    assert f"连接密钥：{API_KEY}" in page
    assert "备注：连接后先检测环境" in page
    assert "已保存" in page


def test_client_setup_rejects_bad_url(app, admin_client, admin_csrf, clean_db):
    for bad in ("", "192.168.1.10:8080", "ftp://x", "http://", "javascript:alert(1)"):
        resp = admin_client.post(
            "/client-setup",
            data={"server_url": bad, "_csrf": admin_csrf.get("X-CSRF-Token", "")},
            headers=admin_csrf,
            follow_redirects=True,
        )
        assert "完整 URL" in resp.get_data(as_text=True)


def test_client_setup_write_needs_csrf(app, admin_client, clean_db):
    resp = admin_client.post("/client-setup", data={"server_url": "http://10.0.0.1:8080"})
    assert resp.status_code == 403


def test_client_setup_change_is_audited(app, admin_client, admin_csrf, clean_db):
    admin_client.post(
        "/client-setup",
        data={"server_url": "http://10.0.0.2:8080", "_csrf": admin_csrf.get("X-CSRF-Token", "")},
        headers=admin_csrf,
    )
    audit = admin_client.get("/audit").get_data(as_text=True)
    assert "修改客户端接入信息" in audit
    # 密钥永不进审计
    assert API_KEY not in audit


def test_viewer_cannot_open_client_setup(app, client, clean_db):
    from server.app.db import db
    from server.app.models import AdminUser
    from werkzeug.security import generate_password_hash

    with app.app_context():
        db.session.add(AdminUser(username="viewer-x", password_hash=generate_password_hash("viewer-pass-123"), role="viewer", is_active=True))
        db.session.commit()
    resp = post_login(client, username="viewer-x", password="viewer-pass-123")
    assert resp.status_code == 302
    assert client.get("/client-setup").status_code == 403
