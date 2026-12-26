"""开发假 sidecar 必须覆盖界面会用到的模板和配置路由。"""

from scripts import fake_sidecar


def test_fake_sidecar_serves_the_template_contract_the_client_uses():
    client = fake_sidecar.app.test_client()
    for path in ("/templates", "/templates/visible", "/status", "/config", "/dicts"):
        response = client.get(path)
        assert response.status_code == 200, path
    assert client.get("/templates/visible").get_json()["items"]


def test_fake_sidecar_accepts_export_and_template_setting_actions():
    client = fake_sidecar.app.test_client()
    assert client.post("/export", json={"author": "演示"}).status_code == 200
    status = client.get("/export/status?task_id=demo").get_json()
    assert {
        "image_path",
        "image_name",
        "warnings",
        "duration_ms",
        "upload_message",
        "record_id",
        "snapshot",
    } <= status.keys()
    assert status["snapshot"]["template_id"] == "t1"
    assert client.post("/templates/settings", json={"filename": "a.psd"}).status_code == 200
    assert client.post("/config/partners", json={"name": "测试代理"}).status_code == 200
