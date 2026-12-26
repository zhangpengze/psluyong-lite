"""后台页面与最近补的稳健性改动

覆盖这些「不测就不知道哪天坏」的点：
  - 分页越界要夹回最后一页（否则大 offset 白扫表，页头还显示 999999/2）
  - 只读账号在页面上看不到删除按钮
  - 缩略图要带长缓存头，翻页不用重复下载
  - 客户端时钟错乱提交的未来日期要被拒
  - 登录失败次数超限要限流
  - 删除要落审计流水，后台能查到
"""

from __future__ import annotations

import json
import re
from datetime import date, timedelta
from pathlib import Path

from tests.conftest import API_KEY, post_login

AUTH = {"X-API-Key": API_KEY}


def test_login_redirect_only_accepts_local_paths(app):
    for path in ("/records?page=2", "//", "/\\", "/\t/"):
        client = app.test_client()
        client.get("/login")
        with client.session_transaction() as session:
            token = session["csrf_token"]
        response = client.post("/login", query_string={"next": path}, data={
            "username": "admin", "password": "admin-pass-123", "_csrf": token,
        })
        assert response.location == (path if path.startswith("/records") else "/dashboard")


def test_branding_on_login_and_in_workspace(client, admin_client):
    client_dir = Path(__file__).resolve().parents[1] / "client"
    tauri = client_dir / "src-tauri"
    bundle = json.loads((tauri / "tauri.conf.json").read_text(encoding="utf-8"))["bundle"]
    company = bundle["publisher"]
    developer = json.loads((client_dir / "package.json").read_text(encoding="utf-8"))["author"]
    hooks = tauri / bundle["windows"]["nsis"]["installerHooks"]
    assert f'VIAddVersionKey "CompanyName" "{company}"' in hooks.read_text(encoding="utf-8-sig")
    login = client.get("/login").get_data(as_text=True)
    workspace = admin_client.get("/dashboard").get_data(as_text=True)
    for html in (login, workspace):
        assert "期刊数据分析系统" in html
        assert company in html
        assert 'src="/static/favicon.svg?v=' in html
    assert developer not in login
    assert '<span>期刊数据分析系统</span>' in workspace
    assert '<h1>主管登录</h1>' in login
    assert 'aria-controls="about-system"' in workspace
    assert '<dialog id="about-system"' in workspace
    assert "软件开发者" in workspace and developer in workspace


def _seed(app, count: int = 25, **overrides) -> None:
    from server.app.db import db
    from server.app.models import Record

    with app.app_context():
        for i in range(count):
            payload = {
                "work_date": date.today(),
                "employee_name": "张三",
                "template_name": "录制模板",
                "journal_name": "录制模板",
                "partner_name": "示例代理",
                "author": f"作者{i}",
                "title": f"标题{i}",
                "status": "success",
                "processing_ms": 5000,
            }
            payload.update(overrides)
            db.session.add(Record(**payload))
        db.session.commit()


def test_records_page_clamps_out_of_range_page(admin_client, clean_db, app):
    """?page=999 应夹到最后一页，而不是渲染空表 + 999/2"""
    _seed(app, 30)
    html = admin_client.get("/records?page=999").get_data(as_text=True)
    assert "2 / 2" in html, "越界页码没有被夹回最后一页"
    # 不能直接搜 "999"：静态资源版本号是文件 mtime（?v=1794499930），
    # 位数里完全可能撞上 999，这种断言会在别人改前端时无故变红。
    assert "999 / 2" not in html and "page=999" not in html, "越界页码仍出现在页头/链接里"


def test_api_list_clamps_out_of_range_page(client, clean_db, app):
    _seed(app, 30)
    data = client.get("/api/v1/records?page=999", headers=AUTH).get_json()
    assert data["page"] == 2 and data["pages"] == 2


def test_viewer_sees_no_delete_button(app, clean_db):
    """只读账号进记录页：能看，但不该出现删除入口"""
    from server.app.db import db
    from server.app.models import AdminUser

    _seed(app, 2)
    with app.app_context():
        if not AdminUser.query.filter_by(username="viewer_page").first():
            viewer = AdminUser(username="viewer_page", role="viewer")
            viewer.set_password("viewer-pass-1")
            db.session.add(viewer)
            db.session.commit()

    c = app.test_client()
    assert post_login(c, "viewer_page", "viewer-pass-1").status_code == 302
    html = c.get("/records").get_data(as_text=True)
    assert "data-delete=" not in html
    assert "作者0" in html


def test_thumb_has_cache_header(client, clean_db, sample_image):
    resp = client.post(
        "/api/v1/records",
        data={
            "employee_name": "张三",
            "template_name": "录制模板",
                "journal_name": "录制模板",
            "author": "李四",
            "title": "带图的稿子",
            "image": (sample_image(), "a.png"),
        },
        headers=AUTH,
        content_type="multipart/form-data",
    )
    assert resp.status_code == 201
    record_id = resp.get_json()["data"]["id"]

    thumb = client.get(f"/api/v1/records/{record_id}/image?thumb=1", headers=AUTH)
    assert thumb.status_code == 200
    assert "max-age=604800" in thumb.headers.get("Cache-Control", "")

    # 原图不该被长缓存（内容可能被替换，缓存久了会看到旧图）
    full = client.get(f"/api/v1/records/{record_id}/image", headers=AUTH)
    assert "604800" not in full.headers.get("Cache-Control", "")


def test_tiff_preview_route_returns_browser_decodable_jpeg(client, clean_db):
    from io import BytesIO
    from PIL import Image

    buf = BytesIO()
    Image.new("RGB", (800, 500), (10, 90, 160)).save(buf, "TIFF")
    buf.seek(0)
    resp = client.post(
        "/api/v1/records",
        data={
            "employee_name": "张三",
            "template_name": "扫描模板",
            "journal_name": "扫描模板",
            "author": "李四",
            "title": "TIFF 预览",
            "image": (buf, "scan.tiff"),
        },
        headers=AUTH,
        content_type="multipart/form-data",
    )
    assert resp.status_code == 201, resp.get_data(as_text=True)
    rid = resp.get_json()["data"]["id"]

    preview = client.get(f"/api/v1/records/{rid}/image?preview=1", headers=AUTH)
    assert preview.status_code == 200
    assert preview.mimetype == "image/jpeg"
    assert preview.data[:2] == b"\xff\xd8"

    original = client.get(f"/api/v1/records/{rid}/image", headers=AUTH)
    assert original.mimetype == "image/tiff"


def test_future_work_date_rejected(client, clean_db, sample_image):
    future = (date.today() + timedelta(days=30)).isoformat()
    resp = client.post(
        "/api/v1/records",
        data={
            "employee_name": "张三",
            "template_name": "录制模板",
                "journal_name": "录制模板",
            "author": "李四",
            "title": "未来日期的稿子",
            "work_date": future,
        },
        headers=AUTH,
    )
    assert resp.status_code == 400
    assert "日期" in resp.get_json()["error"]


def test_login_rate_limited(app):
    """同一来源连续失败 5 次后应返回 429（用独立 IP，别污染其他用例）"""
    from server.app import ratelimit

    ip = {"REMOTE_ADDR": "10.99.99.99"}
    ratelimit.reset(f"login:{ip['REMOTE_ADDR']}")

    c = app.test_client()

    def attempt():
        # 带 CSRF token 提交：本用例断言的是凭据/限流结果（401/429），不是 CSRF
        return post_login(c, "admin", "wrong", environ_base=ip)

    for _ in range(5):
        assert attempt().status_code == 401

    resp = attempt()
    assert resp.status_code == 429
    assert "Retry-After" in resp.headers
    assert "尝试次数过多" in resp.get_data(as_text=True)

    ratelimit.reset(f"login:{ip['REMOTE_ADDR']}")


def test_delete_writes_audit_log(admin_client, admin_csrf, clean_db, app):
    _seed(app, 1)
    with app.app_context():
        from server.app.models import Record

        record_id = Record.query.first().id

    assert admin_client.delete(f"/api/v1/records/{record_id}", headers=admin_csrf).status_code == 200

    page = admin_client.get("/audit").get_data(as_text=True)
    assert "删除记录" in page
    assert f"record:{record_id}" in page


def test_audit_mutes_login_success_rows_only(admin_client, admin_csrf, clean_db, app):
    """登录成功行整行弱化（row-mute）。

    模板原来判断的动作名是 login_success，而登录时写进流水的是 login——
    两边对不上，弱化从上线起就没生效过。
    """
    _seed(app, 1)
    with app.app_context():
        from server.app.models import Record

        record_id = Record.query.first().id
    assert admin_client.delete(f"/api/v1/records/{record_id}", headers=admin_csrf).status_code == 200

    html = admin_client.get("/audit").get_data(as_text=True)
    muted = re.findall(r'<tr class="row-mute">(.*?)</tr>', html, re.S)
    assert any("audit-actor\">admin</td>" in block for block in muted), "登录成功行没有被弱化"
    # 删除这类关键操作绝不能被一起弱化
    assert not any(f"record:{record_id}" in block for block in muted)
    assert f"record:{record_id}" in html
    matched = admin_client.get(f"/audit?q=record:{record_id}&action=delete_record").get_data(as_text=True)
    assert f">record:{record_id}</td>" in matched and 'class="row-mute"' not in matched
    empty = admin_client.get("/audit?q=record:%25&action=delete_record").get_data(as_text=True)
    assert "当前筛选下共 0 条" in empty


def test_audit_page_filters_by_action(admin_client, clean_db):
    resp = admin_client.get("/audit?action=delete_record")
    assert resp.status_code == 200
    assert "全部操作类型" in resp.get_data(as_text=True)


def test_home_removes_duplicate_checklist_and_keeps_exception_links(admin_client, clean_db, app):
    """有异常时首页只保留上方提醒，下方重复的核对卡不再渲染。"""
    from datetime import date
    from server.app.db import db
    from server.app.models import Record

    with app.app_context():
        db.session.add(Record(
            work_date=date.today(),
            employee_name="张三",
            template_name="通知", journal_name="通知",
            author="作者",
            title="失败样例",
            status="failed",
        ))
        db.session.commit()
    html = admin_client.get("/dashboard?range=7d").get_data(as_text=True)
    assert "异常与核对" not in html
    assert "ac-checks" not in html
    assert "ac-alerts" not in html


def test_retired_detail_route_is_gone_and_health_keeps_system_status(admin_client, clean_db):
    assert admin_client.get("/dashboard/analysis").status_code == 404
    html = admin_client.get("/data-health").get_data(as_text=True)
    assert "最后备份" in html or "还没有数据库备份" in html
    assert "图片" in html


def test_security_headers_present(admin_client):
    resp = admin_client.get("/dashboard")
    assert resp.headers["X-Content-Type-Options"] == "nosniff"
    assert resp.headers["X-Frame-Options"] == "SAMEORIGIN"
    assert resp.headers["Referrer-Policy"] == "same-origin"


def test_csrf_meta_and_asset_version(admin_client):
    html = admin_client.get("/dashboard").get_data(as_text=True)
    assert re.search(r'<meta name="csrf-token" content="[^"]+"', html)
    assert re.search(r"app\.css\?v=\d+", html), "静态资源缺少版本号，改样式后用户会看到旧缓存"


def _seed_records(app, rows) -> None:
    """直接落库：这些用例只关心后台页面的筛选 SQL，不需要走一遍上传"""
    from datetime import date

    from server.app.db import db
    from server.app.models import Record

    with app.app_context():
        for author, title in rows:
            db.session.add(
                Record(
                    work_date=date.today(),
                    employee_name="张三",
                    template_name="农业", journal_name="农业",
                    author=author,
                    title=title,
                    status="success",
                )
            )
        db.session.commit()


def test_records_page_escapes_like_wildcards(admin_client, clean_db, app):
    """搜 % 不能把全表捞出来。

    原来 views.py 直接拼 f"%{q}%"，SQLite 把 % 和 _ 当通配符：
    主管搜「50%」看到的是"全部记录"，会拿着错的结果去对账。
    """
    _seed_records(app, [("王五", "占比50%的样本"), ("李四", "普通标题"), ("赵六", "另有其一")])

    total = admin_client.get("/records").get_data(as_text=True)
    assert "共 3 条" in total

    # 只有一个标题里真的含字面 % —— 未转义时这里会返回 3
    assert "共 1 条" in admin_client.get("/records", query_string={"q": "%"}).get_data(as_text=True)
    # 没有标题含下划线 —— 未转义时 _ 能匹配任意单字符，会返回 3
    assert "共 0 条" in admin_client.get("/records", query_string={"q": "_"}).get_data(as_text=True)
    # 「50%样本」不是任何标题的子串 —— 未转义时 % 当通配符会误命中「50%的样本」
    assert "共 0 条" in admin_client.get(
        "/records", query_string={"q": "50%样本"}
    ).get_data(as_text=True)


def test_records_page_keyword_matches_employee_name(admin_client, clean_db, app):
    """后台搜索要能搜到员工名：API 侧一直支持，页面漏了会让两边结果不一致"""
    _seed_records(app, [("王五", "标题一")])

    assert "共 1 条" in admin_client.get(
        "/records", query_string={"q": "张三"}
    ).get_data(as_text=True)


def test_about_dialog_version_matches_client_and_404_semantics(admin_client, client):
    version = json.loads(
        (Path(__file__).resolve().parents[1] / "client" / "package.json").read_text(encoding="utf-8")
    )["version"]
    workspace = admin_client.get("/dashboard").get_data(as_text=True)
    assert f'版本 {version}' in workspace

    resp = client.get("/definitely-missing-page")
    assert resp.status_code == 404
    html = resp.get_data(as_text=True)
    assert '<main class="login-wrap" aria-labelledby="err-code">' in html
    assert '<h1 class="err-code" id="err-code">404</h1>' in html


def test_audit_page_size_defaults_to_twenty(admin_client, clean_db, app):
    from server.app.db import db
    from server.app.models import AuditLog

    with app.app_context():
        db.session.add_all(
            AuditLog(actor="tester", action="review_test", target=f"item:{i}", detail="分页验证")
            for i in range(25)
        )
        db.session.commit()

    default_page = admin_client.get("/audit?action=review_test").get_data(as_text=True)
    assert default_page.count('class="audit-actor"') == 20
    big_page = admin_client.get("/audit?action=review_test&size=50").get_data(as_text=True)
    assert big_page.count('class="audit-actor"') == 25
