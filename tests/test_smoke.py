"""端到端冒烟：录用记录 → 落库 → 后台可见 → 统计 → 日报"""

from __future__ import annotations

from tests.conftest import API_KEY, post_login

AUTH = {"X-API-Key": API_KEY}


def _submit(client, make_image, **overrides):
    payload = {
        "employee_name": "张三",
        "template_name": "教育研究",
        "journal_name": "教育研究",
        "partner_name": "示例合作代理",
        "author": "李四",
        "title": "基于深度学习的图像分割研究",
        "client_machine": "DESKTOP-001",
        "ps_version": "25.0",
        "status": "success",
        "processing_ms": "8200",
        "warnings": '["图层「标题」字体不可用，请检查替代字体"]',
        "image": (make_image(), "result.png"),
    }
    payload.update(overrides)
    return client.post("/api/v1/records", data=payload, headers=AUTH, content_type="multipart/form-data")


def test_health(client):
    assert client.get("/health").status_code == 200
    resp = client.get("/health/ready")
    assert resp.status_code == 200 and resp.get_json()["db"] == "ok"


def test_login_required_redirects(client):
    resp = client.get("/dashboard")
    assert resp.status_code == 302 and "/login" in resp.headers["Location"]


def test_wrong_password_rejected(client):
    resp = post_login(client, "admin", "wrong")
    assert resp.status_code == 401


def test_submit_requires_api_key(client):
    resp = client.post("/api/v1/records", data={"employee_name": "张三"})
    assert resp.status_code == 401


def test_new_record_requires_journal_name_not_template_fallback(client, clean_db, sample_image):
    resp = _submit(client, sample_image, journal_name="")
    assert resp.status_code == 400
    assert "缺少所属期刊" in resp.get_json()["error"]
    assert client.get("/api/v1/records", headers=AUTH).get_json()["total"] == 0


def test_author_and_title_limits_enforced_at_server(client, clean_db, sample_image):
    """服务端是信任边界，必须自己守住 50/100 的产品规则（与员工手册、
    前端 useRecordValidation、sidecar routes_export 一致），不能只靠客户端校验。"""
    resp = _submit(client, sample_image, author="作" * 51)
    assert resp.status_code == 400
    assert "作者不能超过 50 字" in resp.get_json()["error"]

    resp = _submit(client, sample_image, title="标" * 101)
    assert resp.status_code == 400
    assert "标题不能超过 100 字" in resp.get_json()["error"]

    assert client.get("/api/v1/records", headers=AUTH).get_json()["total"] == 0


def test_truncated_record_fields_are_logged(client, clean_db, sample_image, caplog):
    """截断是设计意图，但存储值会偏离提交值，必须留下可检索的日志。"""
    with caplog.at_level("WARNING", logger="server.app.routes.records"):
        resp = _submit(
            client, sample_image,
            error_message="错" * 600,
            client_machine="机" * 120,
            warnings='["' + "告" * 600 + '"]',
        )
    assert resp.status_code == 201, resp.get_data(as_text=True)
    assert "投稿字段超长已截断" in caplog.text
    assert "error_message" in caplog.text
    assert "投稿告警超长已截断" in caplog.text


def test_submit_record_with_image(client, clean_db, sample_image):
    resp = _submit(client, sample_image)
    assert resp.status_code == 201, resp.get_data(as_text=True)
    data = resp.get_json()["data"]

    assert data["employee_name"] == "张三"
    assert data["author"] == "李四"
    assert data["has_image"] is True
    assert data["warnings"] == ["图层「标题」字体不可用，请检查替代字体"]

    # 图片能取回来，缩略图也生成了
    img = client.get(f"/api/v1/records/{data['id']}/image", headers=AUTH)
    assert img.status_code == 200 and len(img.data) > 0
    thumb = client.get(f"/api/v1/records/{data['id']}/image?thumb=1", headers=AUTH)
    assert thumb.status_code == 200 and len(thumb.data) > 0


def test_detail_exposes_filename_not_server_path(client, clean_db, sample_image):
    """详情/列表响应只给原始文件名，绝不回传服务器绝对路径。

    硬约束（与 CSV 删「图片路径」列同一来源，审计 B3/D1）：浏览器与
    导出链路都不该拿到服务器文件系统路径；详情抽屉据此渲染「图片文件名」。
    to_dict() 一旦加回 image_path，这条用例必须红。
    """
    created = _submit(client, sample_image)
    assert created.status_code == 201
    record_id = created.get_json()["data"]["id"]

    detail = client.get(f"/api/v1/records/{record_id}", headers=AUTH).get_json()["data"]
    assert "image_path" not in detail
    assert detail["has_image"] is True
    assert detail["image_filename"] == "result.png"

    listed = client.get("/api/v1/records", headers=AUTH).get_json()["items"][0]
    assert "image_path" not in listed
    assert listed["image_filename"] == "result.png"


def test_generated_time_is_not_upload_time(client, clean_db, sample_image):
    stamp = "2026-01-02T09:07:11+08:00"
    assert _submit(client, sample_image, generated_at="2026-01-02T09:07:11").status_code == 400
    submitted = _submit(client, sample_image, generated_at=stamp)
    assert submitted.status_code == 201
    repeated = _submit(client, sample_image, generated_at="2026-01-03T12:00:00Z")
    assert repeated.status_code == 409
    assert repeated.json["data"]["generated_at"].startswith("2026-01-02T01:07:11")


def test_duplicate_record_rejected(client, clean_db, sample_image):
    assert _submit(client, sample_image).status_code == 201
    second = _submit(client, sample_image)
    assert second.status_code == 409
    assert second.get_json()["duplicate"] is True


def test_same_paper_by_two_employees_allowed(client, clean_db, sample_image):
    """两个员工同一天做同一篇稿子不该互相挡：去重键含 employee_name。

    旧键 (work_date, author, title) 下，第二个人会被判"重复提交"，
    白跑一次 PS 还拿不到记录。
    """
    first = _submit(client, sample_image)
    assert first.status_code == 201

    second = _submit(client, sample_image, employee_name="李四")
    assert second.status_code == 201, second.get_data(as_text=True)
    assert second.get_json()["data"]["employee_name"] == "李四"

    # 同一个人重复提交仍然要拦
    dup = _submit(client, sample_image)
    assert dup.status_code == 409 and dup.get_json()["duplicate"] is True


def test_same_employee_two_templates_allowed(client, clean_db, sample_image):
    """同一员工同一天同一篇稿出两个期刊模板是合理业务，不能拦"""
    assert _submit(client, sample_image, template_name="期刊A模板", journal_name="期刊A").status_code == 201
    assert _submit(client, sample_image, template_name="期刊B模板", journal_name="期刊B").status_code == 201


def test_missing_author_or_title(client, clean_db, sample_image):
    resp = _submit(client, sample_image, author="")
    assert resp.status_code == 400


def test_list_and_filter(client, clean_db, sample_image):
    _submit(client, sample_image)
    _submit(client, sample_image, author="王五", title="另一篇稿件", partner_name="另一个代理")

    all_rows = client.get("/api/v1/records", headers=AUTH).get_json()
    assert all_rows["total"] == 2

    filtered = client.get("/api/v1/records?partner=另一个代理", headers=AUTH).get_json()
    assert filtered["total"] == 1
    assert filtered["items"][0]["author"] == "王五"

    searched = client.get("/api/v1/records?q=深度", headers=AUTH).get_json()
    assert searched["total"] == 1


def test_search_escapes_like_wildcards(client, clean_db, sample_image):
    """搜 % 和 _ 必须按字面匹配，不能当通配符命中全表（旧 bug）"""
    _submit(client, sample_image, author="王五", title="占比50%的样本")
    _submit(client, sample_image, author="赵六", title="带下划线的_标题")
    _submit(client, sample_image, author="孙七", title="普通标题A")
    _submit(client, sample_image, author="周八", title="普通标题B")

    # 只命中字面含 % 的那条，而不是全部 4 条
    assert client.get("/api/v1/records?q=%25", headers=AUTH).get_json()["total"] == 1
    assert client.get("/api/v1/records?q=50%25", headers=AUTH).get_json()["total"] == 1
    # 字面下划线同理
    assert client.get("/api/v1/records?q=的_", headers=AUTH).get_json()["total"] == 1
    # 普通关键词不受影响
    assert client.get("/api/v1/records?q=普通标题", headers=AUTH).get_json()["total"] == 2


def test_viewer_cannot_write(app, clean_db, sample_image, admin_client, admin_csrf):
    """只读账号不能删记录、不能手动跑日报"""
    from server.app.db import db
    from server.app.models import AdminUser

    record_id = _submit(admin_client, sample_image).get_json()["data"]["id"]

    with app.app_context():
        viewer = AdminUser(username="viewer1", role="viewer")
        viewer.set_password("viewer-pass")
        db.session.add(viewer)
        db.session.commit()

    c = app.test_client()
    assert post_login(c, "viewer1", "viewer-pass").status_code == 302

    assert c.delete(f"/api/v1/records/{record_id}").status_code == 403
    assert c.post("/api/v1/reports/run", json={}).status_code == 403

    # 读还是可以的
    assert c.get("/api/v1/records").status_code == 200


def test_delete_requires_csrf_token(admin_client, admin_csrf, clean_db, sample_image):
    """会话写操作必须带 CSRF token，防止跨站冒用管理员会话"""
    record_id = _submit(admin_client, sample_image).get_json()["data"]["id"]

    # 不带 token：403，记录还在
    assert admin_client.delete(f"/api/v1/records/{record_id}").status_code == 403
    assert admin_client.get("/api/v1/records", headers=AUTH).get_json()["total"] == 1

    # 带对 token：200
    assert admin_client.delete(f"/api/v1/records/{record_id}", headers=admin_csrf).status_code == 200

    # 带错 token：403
    bad = _submit(admin_client, sample_image, author="王五", title="另一篇").get_json()["data"]["id"]
    assert admin_client.delete(f"/api/v1/records/{bad}", headers={"X-CSRF-Token": "wrong"}).status_code == 403


def test_soft_delete_hides_from_list(admin_client, admin_csrf, clean_db, sample_image):
    record_id = _submit(admin_client, sample_image).get_json()["data"]["id"]
    assert admin_client.delete(f"/api/v1/records/{record_id}", headers=admin_csrf).status_code == 200

    listing = admin_client.get("/api/v1/records", headers=AUTH).get_json()
    assert listing["total"] == 0


def test_recycle_bin_restore(admin_client, admin_csrf, clean_db, sample_image):
    """删除 → 回收站可见 → 恢复 → 重回列表；重复恢复 404"""
    record_id = _submit(admin_client, sample_image).get_json()["data"]["id"]
    assert admin_client.delete(f"/api/v1/records/{record_id}", headers=admin_csrf).status_code == 200

    # 软删除记录仍可取详情与图片（回收站预览用）
    assert admin_client.get(f"/api/v1/records/{record_id}").get_json()["ok"] is True

    # 记录页渲染回收站
    page = admin_client.get("/records").get_data(as_text=True)
    assert "回收站" in page

    # 恢复
    resp = admin_client.post(f"/api/v1/records/{record_id}/restore", headers=admin_csrf)
    assert resp.status_code == 200, resp.get_data(as_text=True)
    assert admin_client.get("/api/v1/records", headers=AUTH).get_json()["total"] == 1

    # 重复恢复：404
    assert admin_client.post(f"/api/v1/records/{record_id}/restore", headers=admin_csrf).status_code == 404


def test_restore_rejects_duplicate(admin_client, admin_csrf, clean_db, sample_image):
    """恢复时若已存在同一天+同作者+同标题的未删除记录，409 不恢复"""
    first = _submit(admin_client, sample_image).get_json()["data"]["id"]
    assert admin_client.delete(f"/api/v1/records/{first}", headers=admin_csrf).status_code == 200
    # 同一天同作者同标题再提交一条（走并发冲突之外的正常路径：先删后提）
    second = _submit(admin_client, sample_image).get_json()["data"]["id"]
    assert second != first

    resp = admin_client.post(f"/api/v1/records/{first}/restore", headers=admin_csrf)
    assert resp.status_code == 409
    assert "无法恢复" in resp.get_json()["error"]


def test_report_run_requires_csrf(admin_client, admin_csrf, monkeypatch, tmp_path):
    """手动跑日报同样受 CSRF 保护（落盘目录隔离到 tmp，不污染共享 reports/）"""
    import server.app.config as config_mod

    monkeypatch.setattr(config_mod, "DATA_DIR", tmp_path)
    assert admin_client.post("/api/v1/reports/run", json={}).status_code == 403
    resp = admin_client.post("/api/v1/reports/run", headers=admin_csrf, json={})
    assert resp.status_code == 200, resp.get_data(as_text=True)


def test_pages_render(admin_client, clean_db, sample_image):
    _submit(admin_client, sample_image)
    for path in ("/dashboard", "/records", "/reports"):
        resp = admin_client.get(path)
        assert resp.status_code == 200, f"{path} 渲染失败"
        assert "投稿" in resp.get_data(as_text=True)


def test_removed_pages_are_gone(admin_client):
    """模板与字典已移交员工客户端，后台不该再留入口"""
    for path in ("/templates", "/dicts"):
        assert admin_client.get(path).status_code == 404

    nav = admin_client.get("/dashboard").get_data(as_text=True)
    assert "模板管理" not in nav and "字典维护" not in nav


def test_failed_record_is_rejected(app, clean_db, sample_image, client):
    """运行异常不能写入投稿；技术故障不进业务库。"""
    resp = _submit(client, sample_image, status="failed", error_message="Photoshop 未响应")
    assert resp.status_code == 422


def test_success_record_is_accepted(app, clean_db, sample_image, client):
    resp = _submit(client, sample_image)
    assert resp.status_code == 201


def test_windows_keeps_display_timezone(monkeypatch):
    import os
    import runpy
    import sys

    from server.app import config

    monkeypatch.setenv("TZ", "UTC")
    monkeypatch.setattr(sys, "platform", "win32")
    settings = runpy.run_path(config.__file__)
    assert settings["Config"].TZ == "UTC"
    assert "TZ" not in os.environ


def test_localtime_filter_converts_utc_to_config_tz(app):
    """回归：Windows 上 TZ 环境变量会让 astimezone() 退化成 UTC，
    页面时间曾整体偏 8 小时。现在显式用 zoneinfo。"""
    from datetime import datetime

    with app.app_context():
        fmt = app.jinja_env.filters["localtime"]
        assert fmt(datetime(2026, 10, 20, 11, 23)) == "10-20 19:23"  # UTC 11:23 -> +08
        assert fmt(None) == "-"


def test_failed_attempt_does_not_block_or_create_a_submission(client, clean_db, sample_image):
    """失败尝试不占业务表；修好环境后第一次成功才形成唯一投稿。"""
    failed = _submit(client, sample_image, status="failed", error_message="PS 未运行")
    assert failed.status_code == 422

    retry = _submit(client, sample_image)
    assert retry.status_code == 201, retry.get_data(as_text=True)
    data = retry.get_json()["data"]
    assert data["status"] == "success"
    listing = client.get("/api/v1/records", headers=AUTH).get_json()
    assert listing["total"] == 1
    assert listing["items"][0]["status"] == "success"


def test_failed_submission_creates_no_record_or_diagnostic_image(app, client, clean_db, sample_image):
    """运行异常没有业务成果，不能在业务表留下无图或占位记录。"""
    from server.app.models import Record

    failed = _submit(client, sample_image, status="failed", error_message="PS 未运行")
    assert failed.status_code == 422
    with app.app_context():
        assert Record.query.count() == 0


def test_repeated_failure_creates_no_business_rows(client, clean_db, sample_image):
    for i in range(3):
        resp = _submit(client, sample_image, status="failed", error_message=f"第{i + 1}次失败")
        assert resp.status_code == 422

    listing = client.get("/api/v1/records", headers=AUTH).get_json()
    assert listing["total"] == 0


def test_success_then_duplicate_still_rejected(client, clean_db, sample_image):
    """成功记录之间仍然要判重——修复失败重试不能把真正的重复录入也放过去"""
    assert _submit(client, sample_image).status_code == 201
    dup = _submit(client, sample_image)
    assert dup.status_code == 409 and dup.get_json()["duplicate"] is True


def test_export_reports_truncation(client, clean_db, sample_image, monkeypatch):
    """导出被行数上限截断时要明说，不能让人拿半张表去对账"""
    monkeypatch.setattr("server.app.routes.records.EXPORT_MAX_ROWS", 1)
    _submit(client, sample_image)
    _submit(client, sample_image, author="王五", title="另一篇稿件")

    resp = client.get("/api/v1/records/export", headers=AUTH)
    assert resp.status_code == 200
    assert resp.headers["X-Export-Truncated"] == "1"
    assert resp.headers["X-Export-Total"] == "2"
    assert resp.headers["X-Export-Limit"] == "1"


def test_export_without_truncation_has_no_header(client, clean_db, sample_image):
    _submit(client, sample_image)
    resp = client.get("/api/v1/records/export", headers=AUTH)
    assert resp.status_code == 200
    assert "X-Export-Truncated" not in resp.headers


def test_concurrent_success_and_failure_never_downgrade_business_status(app, client, clean_db, sample_image):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    from server.app.models import Record

    barrier = Barrier(2)

    def retry(status):
        with app.test_client() as worker:
            barrier.wait(timeout=5)
            return _submit(worker, sample_image, status=status).status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        success, failure = pool.map(retry, ["success", "failed"])
    assert success in (201, 409) and failure == 422
    with app.app_context():
        assert Record.query.one().status == "success"
